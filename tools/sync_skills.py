"""Mirror this repo's `skills/` into an agent skill folder.

Why: on 2026-12-08 a whole class5 run went through `~/.workbuddy/skills/`, which
held snapshots copied at different times (seam-weld from 11-21, midsurface from
12-05). Two bugs that the repo had already fixed were re-discovered and "fixed"
again, and one of them cost a day. The installed copy must never be older than
the repo without somebody noticing.

    python tools/sync_skills.py             # copy repo -> installed, prune stale files
    python tools/sync_skills.py --check     # compare only; exit 1 if they differ
    python tools/sync_skills.py --dest DIR  # another agent's skill folder
    python tools/sync_skills.py --install-hook   # sync automatically before every push

Only the folders that exist in `skills/` are touched: anything else the user
installed stays exactly where it is. The list is globbed, not hardcoded, so a new
skill is picked up without editing this file (`biw-thickness-sensitivity`, 12-10).
"""
from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "skills"
# Last resort only. `--dest` or `ANSA_SKILLS_DIR` wins, so other agents (Claude
# Code, Cursor) and other machines do not need to edit this file.
DEFAULT_DEST = Path(os.path.expanduser(
    os.environ.get("ANSA_SKILLS_DIR") or "~/.workbuddy/skills"))
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}


def want(path: Path) -> bool:
    parts = set(path.parts)
    return not (parts & SKIP_DIRS) and path.suffix not in SKIP_SUFFIX


def files_under(root: Path) -> dict[str, Path]:
    out = {}
    if not root.is_dir():
        return out
    for p in root.rglob("*"):
        if p.is_file() and want(p.relative_to(root)):
            out[str(p.relative_to(root)).replace("\\", "/")] = p
    return out


def plan(src: Path, dst: Path) -> dict:
    a, b = files_under(src), files_under(dst)
    added = sorted(set(a) - set(b))
    missing = sorted(set(b) - set(a))
    changed = sorted(k for k in set(a) & set(b) if not filecmp.cmp(a[k], b[k], shallow=False))
    return {"src": a, "dst": b, "added": added, "stale": missing,
            "changed": changed, "same": len(set(a) & set(b)) - len(changed)}


def apply(src: Path, dst: Path, diff: dict, prune: bool) -> None:
    for rel in diff["added"] + diff["changed"]:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, target)
    if prune:
        for rel in diff["stale"]:
            try:
                (dst / rel).unlink()
            except OSError:
                pass
        # drop folders left empty by the prune, deepest first
        for d in sorted((p for p in dst.rglob("*") if p.is_dir()),
                        key=lambda p: len(p.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass


def hook_text() -> str:
    return (
        "#!/bin/sh\n"
        "# installed by tools/sync_skills.py - keeps the agent's skill copies in\n"
        "# step with the repo at push time. Speaks only when it changed something\n"
        "# or failed; never blocks the push (always exits 0).\n"
        "SYNC=\"$(git rev-parse --show-toplevel)/tools/sync_skills.py\"\n"
        "[ -f \"$SYNC\" ] || exit 0\n"
        "for PY in python3 python \"$(git rev-parse --show-toplevel)/.venv/Scripts/python.exe\"; do\n"
        "  command -v \"$PY\" >/dev/null 2>&1 || continue\n"
        "  OUT=$(\"$PY\" \"$SYNC\" --quiet 2>&1); RC=$?\n"
        "  if [ $RC -ne 0 ]; then\n"
        "    echo \"pre-push: skill sync FAILED (exit $RC) - installed copies are stale\" >&2\n"
        "    echo \"$OUT\" >&2\n"
        "    echo \"pre-push: run: python tools/sync_skills.py\" >&2\n"
        "  else\n"
        "    case \"$OUT\" in *updated*) echo \"pre-push: $OUT\" ;; esac\n"
        "  fi\n"
        "  break\n"
        "done\n"
        "exit 0\n"
    )


MARKER = "installed by tools/sync_skills.py"


def install_hook() -> int:
    try:
        root = Path(os.popen("git rev-parse --show-toplevel").read().strip())
    except OSError:
        root = REPO
    hook = root / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.exists():
        old = hook.read_text(encoding="utf-8", errors="replace")
        if MARKER in old:
            hook.write_text(hook_text(), encoding="utf-8", newline="\n")
            print("pre-push hook refreshed: %s" % hook)
            return 0
        print("pre-push hook exists and was not written by this tool:\n  %s" % hook)
        print("add this line to it by hand:\n  "
              "python \"$(git rev-parse --show-toplevel)/tools/sync_skills.py\" "
              "--quiet || true")
        return 1
    hook.write_text(hook_text(), encoding="utf-8", newline="\n")
    try:
        hook.chmod(0o755)
    except OSError:
        pass
    print("installed pre-push hook: %s" % hook)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="sync repo skills into an agent skill folder")
    ap.add_argument("--dest", default="",
                    help="target skill folder; default: $ANSA_SKILLS_DIR, "
                         "else the WorkBuddy skill folder")
    ap.add_argument("--check", action="store_true",
                    help="compare only; exit 1 when the copies differ")
    ap.add_argument("--no-prune", action="store_true",
                    help="keep files the repo no longer has")
    ap.add_argument("--install-hook", action="store_true",
                    help="write a pre-push hook that runs this sync")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    if args.install_hook:
        return install_hook()

    dest = Path(os.path.expanduser(args.dest)) if args.dest else DEFAULT_DEST
    if not SRC.is_dir():
        print("no skills/ folder under %s" % REPO)
        return 2
    names = sorted(p.name for p in SRC.iterdir() if p.is_dir())
    if not names:
        print("skills/ is empty")
        return 2

    drifted = []
    rows = []
    for name in names:
        d = plan(SRC / name, dest / name)
        rows.append((name, d))
        if d["added"] or d["stale"] or d["changed"]:
            drifted.append(name)
        if not args.check and (d["added"] or d["changed"] or (d["stale"] and not args.no_prune)):
            apply(SRC / name, dest / name, d, prune=not args.no_prune)

    installed = sum(1 for n in names if (dest / n).is_dir())

    if not args.quiet:
        print("repo %s\n  -> %s\n" % (SRC, dest))
        print("%-30s %6s %6s %7s %6s %6s" % ("skill", "files", "added", "updated", "stale", "same"))
        for name, d in rows:
            print("%-30s %6d %6d %7d %6d %6d"
                  % (name, len(d["src"]), len(d["added"]), len(d["changed"]),
                     len(d["stale"]), d["same"]))
        print("\n%d/%d skills present in the target folder" % (installed, len(names)))

    if args.check:
        if drifted:
            print("\nDRIFT: " + ", ".join(drifted))
            print("run: python tools/sync_skills.py")
            return 1
        print("\nin sync")
        return 0

    print("synced" if not drifted else "synced (%d skill(s) updated)" % len(drifted))
    return 0


if __name__ == "__main__":
    sys.exit(main())
