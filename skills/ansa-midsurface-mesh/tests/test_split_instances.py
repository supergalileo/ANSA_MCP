"""Offline tests for `split_step.py` and multi-instance export.

The defect this pins down: a product used at N assembly positions has **one**
BREP representation in the source STEP. `split_step` used to write that
representation once, with one baked transform, so every other position lost its
geometry with no error at all. On class5 that cost the mirrored half of 16 weld
beads and 26 of 31 fasteners (`grep -c "=MANIFOLD_SOLID_BREP" out/03_weld_seam/
JA10-34-8P8.stp` returned 1 while the CSV said 装配实例=2).

The fixture below is generated, not copied from a customer model: one 60 mm box,
one product, two `CONTEXT_DEPENDENT_SHAPE_REPRESENTATION` entries that place it
at (0,0,0) and (100,0,0).

**Do not feed this file to ANSA.** Measured 2026-12-07: importing it hard-crashes
both 24.1.2 and 25.0.0 at ~25 % of the translator progress
(`ANSA stopped working due to an unhandled error(-1073741819)`, dump written next
to the install). The unit checks here read the file as text and never start ANSA,
which is why they are unaffected; a manual import check needs a real CAD file.
The earlier note that it was "valid enough for ANSA to import" was not
reproducible with this fixture.

    python skills/ansa-midsurface-mesh/tests/test_split_instances.py
"""
from __future__ import annotations

import ast
import importlib.util
import io
import re
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "split_step.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + name)
    else:
        FAIL += 1
        print("  FAIL " + name + (("  -- " + detail) if detail else ""))


# --------------------------------------------------------------------- fixture

CORNERS = [(0.0, 0.0, 0.0), (60.0, 0.0, 0.0), (60.0, 60.0, 0.0), (0.0, 60.0, 0.0),
           (0.0, 0.0, 60.0), (60.0, 0.0, 60.0), (60.0, 60.0, 60.0), (0.0, 60.0, 60.0)]
EDGE_VERTS = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
              (0, 4), (1, 5), (2, 6), (3, 7)]
# (edge index, forward?) per face; the order closes each loop
FACE_EDGES = [
    [(0, True), (1, True), (2, True), (3, True)],                       # bottom
    [(4, False), (5, False), (6, False), (7, False)],                   # top
    [(0, True), (9, True), (4, False), (8, False)],                     # front y=0
    [(1, True), (10, True), (5, False), (9, False)],                    # right x=60
    [(2, True), (11, True), (6, False), (10, False)],                   # back y=60
    [(3, True), (8, True), (7, False), (11, False)],                    # left x=0
]
FACE_ORIGINS = [(30.0, 30.0, 0.0), (30.0, 30.0, 60.0), (30.0, 0.0, 30.0),
                (60.0, 30.0, 30.0), (30.0, 60.0, 30.0), (0.0, 30.0, 30.0)]
FACE_AXES = [(0.0, 0.0, -1.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0),
             (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)]


def build_step(shift=100.0):
    """One product, one solid box, two assembly placements."""
    out = []

    def e(i, body):
        out.append("#%d=%s;" % (i, body))

    # --- context
    e(1, "APPLICATION_CONTEXT('automotive design')")
    e(2, "APPLICATION_PROTOCOL_DEFINITION('international standard',"
         "'config control design',1994,#1)")
    e(3, "PRODUCT_CONTEXT('',#1,'mechanical')")
    e(4, "PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design')")
    e(5, "GEOMETRIC_REPRESENTATION_CONTEXT(3)")

    # --- the part (owns the geometry)
    e(10, "PRODUCT('BEAD','BEAD','',(#3))")
    e(11, "PRODUCT_DEFINITION_FORMATION('','',#10)")
    e(12, "PRODUCT_DEFINITION('design','',#11,#4)")
    e(13, "PRODUCT_DEFINITION_SHAPE('','',#12)")
    e(14, "SHAPE_DEFINITION_REPRESENTATION(#13,#15)")
    # CATIA puts the placement in `items` ahead of the BREP representation.
    # Reproducing that matters: with only the BREP rep in the list, ANSA imports
    # a copy that has no SHAPE_REPRESENTATION_RELATIONSHIP anyway (see
    # `test_copied_rep_has_relationship`), so the fixture would give a false
    # green on the defect that class5 exposed.
    e(15, "SHAPE_REPRESENTATION('BEAD',(#56,#16),#5)")
    e(16, "ADVANCED_BREP_SHAPE_REPRESENTATION('',(#17),#5)")
    e(17, "MANIFOLD_SOLID_BREP('BEAD_SOLID',#18)")

    # --- the assembly (no geometry)
    e(50, "PRODUCT('ASM','ASM','',(#3))")
    e(51, "PRODUCT_DEFINITION_FORMATION('','',#50)")
    e(52, "PRODUCT_DEFINITION('design','',#51,#4)")
    e(53, "PRODUCT_DEFINITION_SHAPE('','',#52)")
    e(54, "SHAPE_DEFINITION_REPRESENTATION(#53,#55)")
    e(55, "SHAPE_REPRESENTATION('ASM',(#56),#5)")

    nid = 100

    def point(x, y, z):
        nonlocal nid
        e(nid, "CARTESIAN_POINT('',(%.6f,%.6f,%.6f))" % (x, y, z))
        nid += 1
        return nid - 1

    def direction(x, y, z):
        nonlocal nid
        e(nid, "DIRECTION('',(%.6f,%.6f,%.6f))" % (x, y, z))
        nid += 1
        return nid - 1

    def placement(x, y, z, ax, ay, az):
        origin = point(x, y, z)
        zdir = direction(ax, ay, az)
        xdir = direction(1.0, 0.0, 0.0) if abs(ax) > 0.5 else direction(1.0, 0.0, 0.0)
        nonlocal nid
        e(nid, "AXIS2_PLACEMENT_3D('',#%d,#%d,#%d)" % (origin, zdir, xdir))
        nid += 1
        return nid - 1

    # --- geometry
    pts = [point(*c) for c in CORNERS]
    verts = []
    for p in pts:
        e(nid, "VERTEX_POINT('',#%d)" % p)
        nid += 1
        verts.append(nid - 1)

    edges = []
    for a, b in EDGE_VERTS:
        d = direction(1.0, 0.0, 0.0)
        vec = nid
        e(nid, "VECTOR('',#%d,1.)" % d)
        nid += 1
        line = nid
        e(nid, "LINE('',#%d,#%d)" % (pts[a], vec))
        nid += 1
        ec = nid
        e(nid, "EDGE_CURVE('',#%d,#%d,#%d,.T.)" % (verts[a], verts[b], line))
        nid += 1
        edges.append(ec)

    faces = []
    for k, loop in enumerate(FACE_EDGES):
        plane = placement(*FACE_ORIGINS[k], *FACE_AXES[k])
        e(nid, "PLANE('',#%d)" % plane)
        nid += 1
        plane_id = nid - 1
        oriented = []
        for ei, forward in loop:
            e(nid, "ORIENTED_EDGE('',*,*,#%d,%s)" % (edges[ei], ".T." if forward else ".F."))
            nid += 1
            oriented.append(nid - 1)
        e(nid, "EDGE_LOOP('',(%s))" % ",".join("#%d" % o for o in oriented))
        nid += 1
        loop_id = nid - 1
        e(nid, "FACE_OUTER_BOUND('',#%d,.T.)" % loop_id)
        nid += 1
        bound_id = nid - 1
        e(nid, "ADVANCED_FACE('',(#%d),#%d,.T.)" % (bound_id, plane_id))
        nid += 1
        faces.append(nid - 1)

    e(18, "CLOSED_SHELL('',(%s))" % ",".join("#%d" % f for f in faces))
    e(19, "SHAPE_REPRESENTATION_RELATIONSHIP('','',#15,#16)")

    # --- placements: instance 1 at the origin, instance 2 shifted
    e(56, "AXIS2_PLACEMENT_3D('',#%d,#%d,#%d)"
      % (point(0.0, 0.0, 0.0), direction(0.0, 0.0, 1.0), direction(1.0, 0.0, 0.0)))

    local_a = placement(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)      # identity
    host_a = placement(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)       # identity
    local_b = placement(0.0, 0.0, 0.0, 0.0, 0.0, 1.0)      # same part, same local frame
    host_b = placement(shift, 0.0, 0.0, 0.0, 0.0, 1.0)     # second assembly position

    for idx, (lo, ho) in enumerate(((local_a, host_a), (local_b, host_b)), 1):
        t = 60 + idx * 10
        e(t, "ITEM_DEFINED_TRANSFORMATION('','',#%d,#%d)" % (lo, ho))
        e(t + 1, "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION('','',"
                 "#15,#55,#%d)" % t)
        e(t + 2, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#%d,#%d)" % (t + 1, t + 3))
        e(t + 3, "PRODUCT_DEFINITION_SHAPE('','',#12)")
        e(t + 4, "NEXT_ASSEMBLY_USAGE_OCCURRENCE('%d','','',#52,#12,'')" % idx)

    head = ["ISO-10303-21;", "HEADER;",
            "FILE_DESCRIPTION(('two instances'),'2;1');",
            "FILE_NAME('two_instance.stp','2026-12-07T00:00:00',(''),(''),'','','');",
            "FILE_SCHEMA(('CONFIG_CONTROL_DESIGN'));",
            "ENDSEC;", "DATA;"]
    return "\n".join(head + sorted(out, key=_id_of) + ["ENDSEC;", "END-ISO-10303-21;", ""])


def _id_of(line):
    return int(line[1:line.find("=")])


# ----------------------------------------------------------------------- tests

def load_module():
    spec = importlib.util.spec_from_file_location("split_step_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cards(path):
    text = Path(path).read_text(encoding="latin-1")
    return len(re.findall(r"=MANIFOLD_SOLID_BREP\(", text)), text


def test_placements_detects_both():
    """Two CDSR entries on one rep must yield two matrices, not one."""
    mod = load_module()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "two.stp"
        src.write_text(build_step(), encoding="latin-1")
        ents, _ = mod.read_step(str(src))
        idx = mod.index_model(ents)
        one = mod.instance_transforms(ents, idx)
        many = mod.instance_placements(ents, idx)
        shell = 15
        check("old helper keeps a single placement",
              len(one.get(shell) and [one[shell]]) == 1)
        got = many.get(shell) or []
        check("new helper keeps both placements", len(got) == 2, str(len(got)))
        if len(got) == 2:
            check("first placement is the identity",
                  abs(got[0][0][3]) < 1e-9 and abs(got[0][1][3]) < 1e-9,
                  str(got[0]))
            check("second placement carries the shift",
                  abs(got[1][0][3] - 100.0) < 1e-6, str(got[1]))


def test_split_writes_two_bodies():
    """The exported single-part file must hold one body per placement."""
    mod = load_module()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "two.stp"
        src.write_text(build_step(), encoding="latin-1")
        out = Path(td) / "out"
        buf = io.StringIO()
        with redirect_stdout(buf):
            mod.split(str(src), str(out), verbose=True)

        steps = sorted(out.rglob("*.stp"))
        check("one part file written", len(steps) == 1,
              str([s.name for s in steps]))
        if not steps:
            return
        n, text = cards(steps[0])
        check("two MANIFOLD_SOLID_BREP in the file", n == 2, str(n))
        points = [float(m.group(1)) for m in
                  re.finditer(r"CARTESIAN_POINT\('',\((-?[0-9.]+),", text)]
        check("first body stays at x=0", any(abs(x) < 1e-6 for x in points),
              str(sorted(set(points))[:5]))
        check("second body sits at x=100",
              any(abs(x - 100.0) < 1e-6 for x in points),
              str(sorted(set(points))[:5]))

        csv_text = (out / "_parts.csv").read_text(encoding="utf-8-sig")
        header = csv_text.splitlines()[0].split(",")
        check("CSV has 导出实例 column", "导出实例" in header, str(header[:8]))
        row = csv_text.splitlines()[1].split(",")
        idx_asm = header.index("装配实例")
        idx_out = header.index("导出实例")
        check("CSV reports 2 assembly instances", row[idx_asm] == "2", row[idx_asm])
        check("CSV reports 2 exported instances", row[idx_out] == "2", row[idx_out])


def test_rep_items_point_at_both_bodies():
    """The product's SHAPE_REPRESENTATION must list two BREP representations."""
    mod = load_module()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "two.stp"
        src.write_text(build_step(), encoding="latin-1")
        out = Path(td) / "out"
        with redirect_stdout(io.StringIO()):
            mod.split(str(src), str(out), verbose=False)
        step = sorted(out.rglob("*.stp"))[0]
        text = step.read_text(encoding="latin-1")
        ents = {}
        for line in text.splitlines():
            if line.startswith("#") and "=" in line:
                ents[int(line[1:line.find("=")])] = line[line.find("=") + 1:].rstrip(";")
        reps = {i: v for i, v in ents.items()
                if v.startswith("ADVANCED_BREP_SHAPE_REPRESENTATION")}
        check("two BREP representations exist", len(reps) == 2, str(len(reps)))
        shells = [v for v in ents.values() if v.startswith("SHAPE_REPRESENTATION(")]
        listed = 0
        for s in shells:
            listed += sum(1 for r in reps if "#%d" % r in s)
        check("the shape representation lists both", listed == 2, str(listed))


def test_copied_rep_has_relationship():
    """Every BREP representation must be bridged to the product representation.

    Measured on class5 / ANSA 24.1.2: a copied BREP rep that is listed in
    `items` but has no SHAPE_REPRESENTATION_RELATIONSHIP imports as nothing -
    two MANIFOLD_SOLID_BREP in the file, one body in ANSA (6 faces instead of
    12). The relationship is what the importer follows.
    """
    mod = load_module()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "two.stp"
        src.write_text(build_step(), encoding="latin-1")
        out = Path(td) / "out"
        with redirect_stdout(io.StringIO()):
            mod.split(str(src), str(out), verbose=False)
        step = sorted(out.rglob("*.stp"))[0]
        text = step.read_text(encoding="latin-1")
        reps = [int(m.group(1)) for m in
                re.finditer(r"#(\d+)=ADVANCED_BREP_SHAPE_REPRESENTATION", text)]
        srr = [line for line in text.splitlines()
               if "SHAPE_REPRESENTATION_RELATIONSHIP(" in line]
        check("two BREP reps in the file", len(reps) == 2, str(reps))
        bridged = [r for r in reps if any("#%d)" % r in s for s in srr)]
        check("both BREP reps have a relationship", len(bridged) == 2,
              "reps=%s srr=%d" % (reps, len(srr)))
        check("relationship count is not inflated", len(srr) == 2, str(len(srr)))


def test_single_instance_is_untouched():
    """A part used once must still be written once, with its original ids."""
    mod = load_module()
    text = build_step()
    # drop the second placement: remove its CDSR/NAUO block
    keep = [line for line in text.splitlines()
            if not any(x in line for x in ("#72=", "#73=", "#74=", "#75=", "#76="))]
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "one.stp"
        src.write_text("\n".join(keep), encoding="latin-1")
        out = Path(td) / "out"
        with redirect_stdout(io.StringIO()):
            mod.split(str(src), str(out), verbose=False)
        step = sorted(out.rglob("*.stp"))[0]
        n, _ = cards(step)
        check("single body for a single placement", n == 1, str(n))


def test_clone_rewrites_only_internal_refs():
    """A copied entity may point outside the copy, but never at a stale id."""
    mod = load_module()
    ents = {1: "CARTESIAN_POINT('',(1.,2.,3.))", 2: "VERTEX_POINT('',#1)",
            3: "DIRECTION('',(1.,0.,0.))"}
    copy, mapping, next_id = mod.clone_geometry(ents, {1, 2}, 10)
    check("copy gets fresh ids", sorted(copy) == [10, 11], str(sorted(copy)))
    check("mapping is complete", mapping == {1: 10, 2: 11}, str(mapping))
    check("internal ref rewritten", "#10" in copy[11], copy[11])
    check("next id advances", next_id == 12, str(next_id))


def test_bake_ids_skips_vector():
    """VECTOR arguments are not coordinates; baking one corrupts the file."""
    mod = load_module()
    table = {1: "CARTESIAN_POINT('',(0.,0.,0.))", 2: "VECTOR('',#9,1.)"}
    m = [[1.0, 0, 0, 50.0], [0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1.0]]
    mod.bake_ids(table, {1, 2}, m)
    check("point moved", "50" in table[1], table[1])
    check("vector untouched", table[2] == "VECTOR('',#9,1.)", table[2])


def main():
    try:
        test_placements_detects_both()
        test_split_writes_two_bodies()
        test_rep_items_point_at_both_bodies()
        test_copied_rep_has_relationship()
        test_single_instance_is_untouched()
        test_clone_rewrites_only_internal_refs()
        test_bake_ids_skips_vector()
    except Exception as exc:  # noqa: BLE001
        global FAIL
        import traceback
        traceback.print_exc()
        print("  FAIL unexpected: %r" % (exc,))
        FAIL += 1
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
