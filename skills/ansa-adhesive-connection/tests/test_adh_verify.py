"""Offline tests for adh_verify.py - deck gates and brick thickness, no ANSA.

    python skills/ansa-adhesive-connection/tests/test_adh_verify.py

Thickness is the point: the brick follows the shell gap, so the measured height
IS the adhesive thickness. A collapsed brick (coincident mid-surfaces) must be
counted, not averaged away.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)

import adh_verify as AV  # noqa: E402


def line(*values):
    return "".join(str(v).ljust(8) for v in values)


def brick_deck(thickness=1.3, mid=9, mat_ids=(1, 9), extra_grid=False):
    """A real 1x1xT brick on 8 nodes, one two-line CHEXA, one RBE3, closed materials."""
    rows = ["$ adhesive test"]
    rows += [line("GRID", 1, 0, 0, 0, 0), line("GRID", 2, 0, 1, 0, 0),
             line("GRID", 3, 0, 1, 1, 0), line("GRID", 4, 0, 0, 1, 0)]
    rows += [line("GRID", i, 0, (0, 1, 1, 0)[i - 5], (0, 0, 1, 1)[i - 5], thickness)
             for i in range(5, 9)]
    rows += [line("CQUAD4", 1, 1, 1, 2, 4, 3), line("PSHELL", 1, 1, 1.0)]
    rows += ["CHEXA   2       1       1       2       3       4       5       6",
             "+       7       8"]
    rows += [line("PSOLID", 1, mid)]
    rows += [line("RBE3", 7, 1, 1, 5, 6)]
    rows += [line("MAT1", m, 2000.0) for m in mat_ids]
    if extra_grid:
        rows += [line("GRID", 99, 0, 9, 9, 9)]
    rows += ["ENDDATA"]
    return "\n".join(rows) + "\n"


def penta_deck(repeat=False, collapse=False):
    """A wedge: 6 nodes, real volume unless `collapse` flattens it onto itself."""
    rows = ["$ wedge"]
    if collapse:
        rows += [line("GRID", i, 0, 0, 0, 0) for i in range(1, 7)]
    else:
        rows += [line("GRID", 1, 0, 0, 0, 0), line("GRID", 2, 0, 1, 0, 0),
                 line("GRID", 3, 0, 0, 1, 0), line("GRID", 4, 0, 0, 0, 1.0),
                 line("GRID", 5, 0, 1, 0, 1.0), line("GRID", 6, 0, 0, 1, 1.0)]
    rows += [line("CQUAD4", 1, 1, 1, 2, 3, 3), line("PSHELL", 1, 1, 1.0)]
    rows += [line("CPENTA", 2, 1, 1, 2, 3, 4, 5, 5 if repeat else 6)]
    rows += [line("PSOLID", 1, 9), line("RBE3", 7, 1, 1, 4, 5)]
    rows += [line("MAT1", 9, 2000.0), "ENDDATA"]
    return "\n".join(rows) + "\n"


class TestAdhesiveDeck(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def verify(self, text, **kw):
        p = os.path.join(self.dir, "d.nas")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return AV.verify(p, **kw)

    def test_clean_deck_passes_and_reports_the_gap(self):
        r = self.verify(brick_deck(1.3))
        self.assertTrue(r["ok"], r["gates"])
        self.assertEqual(r["cards"]["CHEXA"], 1)
        self.assertAlmostEqual(r["thickness_mm"]["median"], 1.3, places=2)
        self.assertEqual(r["bricks_collapsed"], 0)

    def test_collapsed_brick_is_counted(self):
        r = self.verify(brick_deck(0.0))
        self.assertEqual(r["bricks_collapsed"], 1)
        self.assertFalse(r["gates"]["thickness_not_collapsed"])
        # a zero-volume brick is not a detail: it blocks, since the solver gets a
        # degenerate element. The build pass forces 0.3 mm instead of exporting it.
        self.assertEqual(r["zero_volume_solids"], 1)
        self.assertFalse(r["ok"])

    def test_dangling_material_blocks(self):
        r = self.verify(brick_deck(mid=10))
        self.assertEqual(r["psolid_missing_mat1"], [10])
        self.assertFalse(r["ok"])

    def test_free_grid_blocks(self):
        r = self.verify(brick_deck(extra_grid=True))
        self.assertEqual(r["GRID_free"], 1)
        self.assertFalse(r["ok"])

    def test_thickness_threshold_is_configurable(self):
        r = self.verify(brick_deck(0.05), min_thickness=0.01)
        self.assertEqual(r["bricks_collapsed"], 0)
        r2 = self.verify(brick_deck(0.05), min_thickness=0.1)
        self.assertEqual(r2["bricks_collapsed"], 1)

    def test_wedge_counts_as_a_solid(self):
        # ANSA writes a brick whose faces coincide as CPENTA; it is not a lost brick
        r = self.verify(penta_deck())
        self.assertEqual(r["cards"]["CPENTA"], 1)
        self.assertEqual(r["solids_total"], 1)
        self.assertEqual(r["bricks_measured"], 0)      # thickness is a brick metric
        self.assertGreater(r["solid_volume_mm3"]["min"], 0.01)
        self.assertTrue(r["gates"]["no_zero_volume"])
        self.assertTrue(r["ok"], r["gates"])

    def test_wedge_with_repeated_node_blocks(self):
        r = self.verify(penta_deck(repeat=True))
        self.assertEqual(r["solid_degenerate"], 1)
        self.assertFalse(r["gates"]["solids_well_formed"])
        self.assertFalse(r["ok"])

    def test_zero_volume_solid_blocks(self):
        r = self.verify(penta_deck(collapse=True))
        self.assertEqual(r["zero_volume_solids"], 1)
        self.assertFalse(r["gates"]["no_zero_volume"])
        self.assertFalse(r["ok"])


class TestConnMap(unittest.TestCase):
    """The sidecar ties a deck element back to the bond that produced it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def csv(self, bricks="2", rbe3="7"):
        head = ("conn_id,conn_type,source,body,plates,x,y,z,group,layers,dia,rep,"
                "bricks,rbe3,rbe2,brick_eids,rbe3_eids,rbe2_eids\n")
        row = ("100005,AdhesiveFace_Type,R001_ADHESIVE.CATPart,SHELL52,61|166,"
               ",,,ADH_STRUCT,,,adhesive,1,1,0,%s,%s,\n" % (bricks, rbe3))
        return self.write("m.csv", head + row)

    def test_matching_map_passes(self):
        deck = self.write("d.nas", brick_deck())
        r = AV.verify(deck, conn_map=self.csv())
        self.assertTrue(r["conn_map"]["match"], r["conn_map"])
        self.assertTrue(r["gates"]["map_matches_deck"])
        self.assertTrue(r["ok"])

    def test_orphan_element_fails(self):
        deck = self.write("d.nas", brick_deck())
        r = AV.verify(deck, conn_map=self.csv(rbe3=""))
        self.assertEqual(r["conn_map"]["rbe3_only_in_deck"], 1)
        self.assertFalse(r["ok"])

    def test_stale_id_fails(self):
        deck = self.write("d.nas", brick_deck())
        r = AV.verify(deck, conn_map=self.csv(bricks="2;12345"))
        self.assertEqual(r["conn_map"]["bricks_only_in_map"], 1)
        self.assertFalse(r["gates"]["map_matches_deck"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
