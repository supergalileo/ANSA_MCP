"""Geometric volume of a closed thin-walled body, for the mid-surface check.

Runs INSIDE ANSA (needs the geometry kernel and a mesher).

    PARAMS = {"src": r"D:/parts", "out_json": r"D:/out/_volume_geom.json",
              "mpar": r"D:/proj/2P5MM.ansa_mpar"}
    exec(open(r"<this file>", encoding="utf-8").read(), globals())
    RESULT = run(PARAMS)

Why a mesh: ANSA answers `CalcSolidVolume` only for a VOLUME or SOLID entity,
and a STEP import produces FACE (NURBS) - there is no CAD volume to read, and
`DefineVolumeFrom` does not accept a face list. So the body is meshed once and
the volume is integrated with the divergence theorem:

    V = sum over triangles of  dot(p0, (p1-p0) x (p2-p0)) / 6

which is exact for a closed polyhedron and converges to the true volume as the
facets get smaller. On a 306-face, 2.2 mm stamping a 2.5 mm facet mesh gave
366 691 mm3 against 373 918 mm3 from area/2 x t - 1.9% low, which is the
polygonal deficit on the fillets, not an error in the body.

`mpar` decides the facet size: write `target_element_length` into the mesh
params file first. There is deliberately no `target` argument here -
`mesh.SetMeshParamTargetLength` takes an ANSA defaults *label*, not a number,
and a numeric one is silently ignored. `process_part.mpar_with_target()` shows
the reliable way to produce such a file.

The result is the reference the mid-surface mesh is measured against:
`A_mesh x T` has to land within a few percent of it, or the middle surface lost
a feature, the wall thickness is wrong, or the mesh is too coarse.
"""
import glob
import json
import os


def _tri_vol(p0, p1, p2):
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = ay * bz - az * by
    cy = az * bx - ax * bz
    cz = ax * by - ay * bx
    return (p0[0] * cx + p0[1] * cy + p0[2] * cz) / 6.0


def shell_volume(deck, shells):
    """Divergence-theorem volume of a closed shell set.

    `shells` may contain any object with `get_entity_values(deck, [...])`; the
    offline tests pass fakes, so this half needs no license.
    """
    v_tot = 0.0
    n_bad = 0
    for sh in shells:
        try:
            v = sh.get_entity_values(deck, ["G1", "G2", "G3", "G4"])
        except Exception:  # noqa: BLE001
            n_bad += 1
            continue
        pts = []
        for k in ("G1", "G2", "G3", "G4"):
            e = v.get(k)
            if e is not None and hasattr(e, "position"):
                pts.append(tuple(e.position))
        if len(pts) == 3:
            v_tot += _tri_vol(pts[0], pts[1], pts[2])
        elif len(pts) == 4:
            v_tot += _tri_vol(pts[0], pts[1], pts[2])
            v_tot += _tri_vol(pts[0], pts[2], pts[3])
        else:
            n_bad += 1
    return v_tot, n_bad


def run(params):
    src = params["src"]
    out_json = params["out_json"]
    pattern = params.get("pattern", "*.stp")
    mpar = params.get("mpar")
    limit = int(params.get("limit", 0) or 0)

    files = sorted(glob.glob(os.path.join(src, pattern)))
    if limit:
        files = files[:limit]
    print("bodies: %d in %s" % (len(files), src))

    rows = []
    for i, f in enumerate(files, 1):
        name = os.path.basename(f)
        session.New("discard")
        try:
            base.Open(f)
        except Exception as exc:  # noqa: BLE001
            rows.append({"file": name, "ok": False, "why": "open: %s" % exc})
            continue
        deck = constants.NASTRAN
        faces = base.CollectEntities(deck, None, "FACE")
        if not faces:
            rows.append({"file": name, "ok": False, "why": "no faces imported"})
            continue
        a_cad = sum(base.GetFaceArea(x) for x in faces)
        try:
            if mpar:
                mesh.ReadMeshParams(mpar)
            mesh.Mesh(faces)
        except Exception as exc:  # noqa: BLE001
            rows.append({"file": name, "ok": False, "why": "mesh: %s" % exc,
                         "A_cad": round(a_cad, 1)})
            continue
        shells = base.CollectEntities(deck, None, "SHELL")
        vol, n_bad = shell_volume(deck, shells)
        rows.append({"file": name, "ok": True,
                     "V_geom": round(vol, 1), "A_cad": round(a_cad, 1),
                     "n_face": len(faces), "n_shell": len(shells),
                     "bad_shells": n_bad})
        print("%3d/%d %-28s V=%12.1f A_cad=%10.1f shells=%5d"
              % (i, len(files), name[:28], vol, a_cad, len(shells)))

    ok = [r for r in rows if r.get("ok")]
    print("meshed %d/%d bodies" % (len(ok), len(rows)))
    if out_json:
        parent = os.path.dirname(out_json)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=1)
        print("wrote " + out_json)
    return {"bodies": len(rows), "ok": len(ok), "path": out_json}


PARAMS = {
    "src": r"D:/parts",
    "out_json": r"D:/out/_volume_geom.json",
    "mpar": r"D:/proj/2P5MM.ansa_mpar",
}
if globals().get("_VOLUME_AUTORUN", False):
    RESULT = run(PARAMS)
