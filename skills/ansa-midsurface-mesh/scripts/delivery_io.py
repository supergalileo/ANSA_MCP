"""Publish model files only after they are complete, and never lose a failure.

Why this exists
---------------
`process_part.py` used to call `base.SaveAs(final)` and `base.OutputNastran(final)`
directly. Two ways that loses data:

1. The export throws after the save: a half-finished model sits at the delivery
   path, and the next run deletes it before anyone looks at it.
2. Two parts resolve to the same output name: the later writer silently replaces
   the earlier file, while both rows in the summary look complete.

So every write goes to a sibling staging name first. `publish()` moves it into
place with `os.replace` (atomic on the same volume), and only after the caller
has decided the artifact is good. Anything that fails goes to `<out>/_failed/`
with a unique suffix instead of being overwritten.

    stage = staging_path(r"D:/out/A001.nas")   # D:/out/A001.__stage_1712.nas
    base.OutputNastran(filename=stage)
    publish(stage, r"D:/out/A001.nas")
    # on failure:
    preserve([stage], r"D:/out", "export returned 0")
"""

from __future__ import annotations

import json
import os
import shutil
import time

FAILED_DIR = "_failed"


def run_id():
    """Short, monotonic, and unique enough for one machine."""
    return "%s_%d" % (time.strftime("%Y%m%d%H%M%S"), os.getpid())


def staging_path(final_path, rid=None):
    """`A001.nas` -> `A001.__stage_<rid>.nas`, same folder, same extension.

    The extension has to stay last: ANSA picks the writer from it.
    """
    if not final_path:
        raise ValueError("staging_path needs a target path")
    root, ext = os.path.splitext(final_path)
    return "%s.__stage_%s%s" % (root, rid or run_id(), ext)


def is_staging(path):
    return ".__stage_" in os.path.basename(path or "")


def publish(staged, final_path):
    """Move a finished staging file into place; return the final size.

    Refuses to publish an empty file - `SaveAs` can return without writing when
    the model is empty, and a zero-byte `.ansa` at the delivery path is worse
    than no file at all.
    """
    if not os.path.isfile(staged):
        raise FileNotFoundError("staging file missing: %s" % staged)
    size = os.path.getsize(staged)
    if size == 0:
        raise ValueError("refusing to publish an empty file: %s" % staged)
    parent = os.path.dirname(final_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    os.replace(staged, final_path)
    return os.path.getsize(final_path)


def failed_dir(root):
    path = os.path.join(root, FAILED_DIR)
    os.makedirs(path, exist_ok=True)
    return path


def _failed_name(path, rid):
    """`A001.__stage_1712.nas` -> `A001__<rid>.nas`."""
    stem, ext = os.path.splitext(os.path.basename(path))
    if ".__stage_" in stem:
        stem = stem.split(".__stage_")[0]
    return "%s__%s%s" % (stem, rid, ext)


def preserve(paths, root, reason="", rid=None):
    """Move failed artifacts into `<root>/_failed/` under unique names.

    Returns [{"from", "to", "bytes"}]. Missing paths are skipped: the point is to
    keep whatever exists, not to fail the caller again.
    """
    rid = rid or run_id()
    kept = []
    existing = [p for p in paths if p and os.path.isfile(p)]
    if not existing:
        return kept
    target_dir = failed_dir(root)
    for path in existing:
        name = _failed_name(path, rid)
        dest = os.path.join(target_dir, name)
        stem, ext = os.path.splitext(name)
        suffix = 1
        while os.path.exists(dest):
            dest = os.path.join(target_dir, "%s_%d%s" % (stem, suffix, ext))
            suffix += 1
        shutil.move(path, dest)
        kept.append({"from": path, "to": dest,
                     "bytes": os.path.getsize(dest)})
    if reason:
        note = os.path.join(target_dir, "_failed.jsonl")
        with open(note, "a", encoding="utf-8") as fh:
            for item in kept:
                fh.write(json.dumps({"reason": reason, "kept": item["to"]},
                                    ensure_ascii=False) + "\n")
    return kept


def write_json(path, payload):
    """Atomic JSON write - a truncated gate report is worse than none."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    temp = staging_path(path)
    with open(temp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(temp, path)
    return path
