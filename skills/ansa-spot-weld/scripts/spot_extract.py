"""Scan a folder of connection-reference CATParts and list every connection.

    PARAMS = {"folder": r"D:/case/refs",                 # *.CATPart (connection library)
              "out_json": r"D:/case/_connections.json",
              "spot_max_dim": 15.0,                      # equiaxed body <= this = spot
              "min_face_area": 0.0}
    exec(open(r"<skill>/scripts/spot_extract.py", encoding="utf-8").read(), globals())
    RESULT

Every connection in the library arrives as one CAD body. On import ANSA turns
each body into one PSHELL group owning that body's faces, so the body list is
`CollectEntities(deck, None, "PSHELL")` - not the part list, which collapses the
whole CATPart into a single `ANSAPART`.

Facts recorded per body, all measured, none guessed:

    center      bbox centre (mm)             - the weld position
    dims        bbox extent (mm)             - gives the nugget size and the shape
    diameter    max dimension                - nugget diameter for a spot
    length      max dimension for a strip    - separation of spot vs seam
    area        summed face area (mm^2)      - sanity: a solid block has 6 sides
    faces       face count                   - 4 or 6 for a hexa-like block
    tag         WELD / ADHESIVE / FOAM / ... - from the file name
    shape       spot / strip / unknown       - from `spot_max_dim`

A spot weld nugget in this library measures 8x8x8 mm or 6x6x6 mm with 4 faces,
so a cube, not a sphere - the Chinese "小球" is what the CAD looks like on
screen, not what the body is. Layer count is NOT in the geometry (no stacked
bodies, nearest neighbours are 15 mm apart); it can only come from how many
plates the nugget crosses, which is what `spot_build.py` measures.

`base.Open` replaces the database, so each file is opened, measured and dropped;
only the JSON survives. Nothing is written to the model.
"""

import json
import os
import re

try:
    base  # noqa: F821 - injected by ansa_run_python
except NameError:  # pragma: no cover - only when run outside ANSA
    from ansa import base, constants  # noqa: F401

PARAMS = globals().get("PARAMS", {}) or {}
SPOT_MAX_DIM = float(PARAMS.get("spot_max_dim", 15.0))
MIN_AREA = float(PARAMS.get("min_face_area", 0.0))
TAG_RE = re.compile(r"_(WELD|ADHESIVE|FOAM|SEAL|RIVET|BOLT|CLINCH)", re.I)


def tag_of(path):
    m = TAG_RE.search(os.path.basename(path).upper())
    return m.group(1).upper() if m else ""


def shape_of(dims):
    big = max(dims)
    small = min(dims)
    if big <= SPOT_MAX_DIM and big > 0:
        return "spot"
    # a strip is long in one direction and thin in the other two
    if big > SPOT_MAX_DIM and small <= max(6.0, SPOT_MAX_DIM):
        return "strip"
    return "unknown"


def scan_file(path):
    """Open one CATPart and return its bodies. The model is replaced each call."""
    ret = base.Open(path)
    deck = base.CurrentDeck()
    groups = base.CollectEntities(deck, None, "PSHELL")
    bodies = []
    for pr in groups:
        faces = base.CollectEntities(deck, pr, "FACE")
        if not faces:
            continue
        try:
            bb = base.BoundBox(faces)
            area = sum(base.GetFaceArea(f) for f in faces)
        except Exception as exc:                      # a body we cannot measure
            bodies.append({"pid": pr._id, "name": pr._name,
                           "faces": len(faces), "measure_err": str(exc)})
            continue
        dims = [round(bb[3] - bb[0], 3), round(bb[4] - bb[1], 3), round(bb[5] - bb[2], 3)]
        if area < MIN_AREA:
            continue
        bodies.append({
            "pid": pr._id,
            "name": pr._name,
            "faces": len(faces),
            "center": [round((bb[0] + bb[3]) / 2.0, 3),
                       round((bb[1] + bb[4]) / 2.0, 3),
                       round((bb[2] + bb[5]) / 2.0, 3)],
            "dims": dims,
            "diameter": round(max(dims), 3),
            "min_dim": round(min(dims), 3),
            "area": round(area, 2),
            "shape": shape_of(dims),
        })
    return {"file": os.path.basename(path), "open_return": ret,
            "pshell_groups": len(groups), "bodies": bodies}


def extract(params):
    folder = params.get("folder")
    out_json = params.get("out_json")
    if not folder or not out_json:
        raise RuntimeError("MCP_PRECONDITION: spot_extract: PARAMS needs folder and out_json")
    if not os.path.isdir(folder):
        raise RuntimeError("MCP_PRECONDITION: spot_extract: folder not found: %s" % folder)

    names = sorted(n for n in os.listdir(folder)
                   if n.lower().endswith((".catpart", ".catproduct")))
    pattern = params.get("pattern") or ""
    if pattern:
        rx = re.compile(pattern)
        names = [n for n in names if rx.search(n)]
    if not names:
        raise RuntimeError("MCP_PRECONDITION: spot_extract: no CATPart in %s%s"
                           % (folder, " matching %r" % pattern if pattern else ""))

    files = []
    for name in names:
        path = os.path.join(folder, name)
        rec = scan_file(path)
        rec["tag"] = tag_of(path)
        files.append(rec)
        print("%-46s groups %4d  bodies %4d  %s"
              % (name, rec["pshell_groups"], len(rec["bodies"]), rec["tag"]))
        try:
            base.New()
        except Exception:
            pass

    all_bodies = []
    for rec in files:
        for b in rec["bodies"]:
            b = dict(b)
            b["source"] = rec["file"]
            b["tag"] = rec["tag"]
            all_bodies.append(b)

    by_shape = {}
    for b in all_bodies:
        by_shape[b.get("shape", "unmeasured")] = by_shape.get(b.get("shape", "unmeasured"), 0) + 1
    summary = {
        "files": len(files),
        "bodies": len(all_bodies),
        "by_shape": by_shape,
        "by_tag": {t: sum(1 for b in all_bodies if b.get("tag") == t)
                   for t in sorted({b.get("tag", "") for b in all_bodies})},
        "unmeasured": sum(1 for b in all_bodies if "measure_err" in b),
    }
    out = {"summary": summary, "files": files, "bodies": all_bodies,
           "spot_max_dim": SPOT_MAX_DIM, "pattern": params.get("pattern") or ""}
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return {"summary": summary, "out_json": out_json}


def _autorun():
    return globals().get("_SPOT_AUTORUN", True)


RESULT = extract(PARAMS) if (_autorun() and PARAMS) else None
