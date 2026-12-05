"""Offline tests for spot_verify.py - deck gates without ANSA.

    python skills/ansa-spot-weld/tests/test_spot_verify.py

Each case is a defect that has actually reached a solver: a dangling PSOLID
material, a brick written across two lines, a floating grid, a repeated node.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)

import spot_verify as SV  # noqa: E402


def line(*fields):
    return "".join(str(f).ljust(8) for f in fields)


def good_deck(extra=(), psolid_mid=9, mat_ids=(1, 9)):
    """8 nodes, one 2-line CHEXA, one RBE3 spider, closed materials."""
    rows = ["$ test deck"]
    rows += [line("GRID", i, 0, 0, 0, 0) for i in range(1, 9)]
    rows += [line("GRID", 9, 0, 1, 0, 0), line("GRID", 10, 0, 2, 0, 0)]
    rows += [line("CQUAD4", 1, 1, 1, 2, 4, 3)]
    rows += [line("PSHELL", 1, 1, 1.0)]
    rows += ["CHEXA   2       1       1       2       3       4       5       6",
             "+       7       8"]
    rows += [line("PSOLID", 1, psolid_mid)]
    rows += [line("RBE3", 5, 9, 1, 2, 3, 6, 10)]
    rows += [line("MAT1", m, 210000.0) for m in mat_ids]
    rows += ["ENDDATA"]
    return "\n".join(rows) + "\n"


def penta_deck(repeat=False):
    """One 6-node CPENTA - the card ANSA writes for a brick whose faces coincide."""
    rows = ["$ penta"]
    rows += [line("GRID", i, 0, 0, 0, 0) for i in range(1, 7)]
    rows += [line("CQUAD4", 1, 1, 1, 2, 3, 3), line("PSHELL", 1, 1, 1.0)]
    last = 5 if repeat else 6
    rows += [line("CPENTA", 2, 1, 1, 2, 3, 4, 5, last)]
    rows += [line("PSOLID", 1, 9)]
    rows += [line("RBE3", 7, 1, 1, 4, 5)]
    rows += [line("MAT1", 9, 2000.0)]
    rows += ["ENDDATA"]
    return "\n".join(rows) + "\n"


class TestGates(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def verify(self, text, strict=True):
        p = os.path.join(self.dir, "deck.nas")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return SV.verify(p, strict=strict)

    def test_clean_deck_passes(self):
        r = self.verify(good_deck())
        self.assertTrue(r["ok"], r["gates"])
        self.assertEqual(r["chexa_degenerate"], 0)
        self.assertEqual(r["psolid_missing_mat1"], [])

    def test_two_line_chexa_is_not_degenerate(self):
        # the trap: reading only the card body sees 6 nodes and calls it broken
        r = self.verify(good_deck())
        self.assertEqual(r["cards"]["CHEXA"], 1)
        self.assertEqual(r["chexa_degenerate"], 0)

    def test_dangling_psolid_material_blocks(self):
        r = self.verify(good_deck(psolid_mid=10))
        self.assertEqual(r["psolid_missing_mat1"], [10])
        self.assertFalse(r["gates"]["psolid_material_closure"])
        self.assertFalse(r["ok"])

    def test_free_grid_blocks(self):
        rows = good_deck().replace("ENDDATA", line("GRID", 99, 0, 9, 0, 0) + "\nENDDATA")
        r = self.verify(rows)
        self.assertEqual(r["GRID_free"], 1)
        self.assertFalse(r["gates"]["no_free_grid"])
        self.assertFalse(r["ok"])

    def test_repeated_node_in_brick_blocks(self):
        rows = good_deck().replace(
            "CHEXA   2       1       1       2       3       4       5       6",
            "CHEXA   2       1       1       2       3       4       5       5")
        r = self.verify(rows)
        self.assertEqual(r["chexa_degenerate"], 1)
        self.assertFalse(r["ok"])

    def test_free_field_deck_is_understood(self):
        text = ("GRID,1,0,0,0,0\nGRID,2,0,1,0,0\nGRID,3,0,1,1,0\n"
                "CQUAD4,1,1,1,2,3,3\nPSHELL,1,1,1.0\nMAT1,1,210000.0\nENDDATA\n")
        r = self.verify(text, strict=False)
        self.assertEqual(r["cards"]["GRID"], 3)
        self.assertTrue(r["gates"]["no_free_grid"])

    def test_penta_counts_as_a_solid(self):
        # the wedge ANSA writes on export must not look like "no weld built"
        r = self.verify(penta_deck())
        self.assertEqual(r["cards"]["CPENTA"], 1)
        self.assertEqual(r["solids_total"], 1)
        self.assertEqual(r["gates"]["has_solid_elements"], True)
        self.assertEqual(r["solid_degenerate"], 0)
        self.assertTrue(r["ok"], r["gates"])

    def test_penta_with_repeated_node_blocks(self):
        r = self.verify(penta_deck(repeat=True))
        self.assertEqual(r["solid_degenerate"], 1)
        self.assertFalse(r["gates"]["solids_well_formed"])
        self.assertFalse(r["ok"])


class TestConnMap(unittest.TestCase):
    """The sidecar is the only link from a deck element back to its connection."""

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

    def deck(self):
        return self.write("d.nas", good_deck())

    def csv(self, bricks="2", rbe3="5", rbe2=""):
        head = ("conn_id,conn_type,source,body,plates,x,y,z,group,layers,dia,rep,"
                "bricks,rbe3,rbe2,brick_eids,rbe3_eids,rbe2_eids\n")
        row = ("100201,SpotweldPoint_Type,R013_WELD.CATPart,,4|6,,,,SPOT_WELD_2T,2,"
               "6.0,ACM,1,1,0,%s,%s,%s\n" % (bricks, rbe3, rbe2))
        return self.write("m.csv", head + row)

    def test_matching_map_passes(self):
        r = SV.verify(self.deck(), conn_map=self.csv())
        self.assertTrue(r["conn_map"]["match"], r["conn_map"])
        self.assertTrue(r["gates"]["map_matches_deck"])
        self.assertTrue(r["ok"])

    def test_orphan_element_in_deck_fails(self):
        r = SV.verify(self.deck(), conn_map=self.csv(rbe3=""))
        self.assertEqual(r["conn_map"]["rbe3_only_in_deck"], 1)
        self.assertFalse(r["ok"])

    def test_stale_id_in_map_fails(self):
        r = SV.verify(self.deck(), conn_map=self.csv(bricks="2;999"))
        self.assertEqual(r["conn_map"]["bricks_only_in_map"], 1)
        self.assertFalse(r["gates"]["map_matches_deck"])

    def test_two_connections_claiming_one_element_fails(self):
        p = self.csv()
        with open(p, encoding="utf-8") as fh:
            text = fh.read()
        text += ("100202,SpotweldPoint_Type,R013_WELD.CATPart,,4|6,,,,SPOT_WELD_2T,2,"
                 "6.0,ACM,1,1,0,2,,0\n")
        r = SV.verify(self.deck(), conn_map=self.write("m2.csv", text))
        self.assertEqual(r["conn_map"]["shared_eids"], 1)
        self.assertFalse(r["ok"])

    def test_eid_range_round_trip(self):
        ids = [3, 1, 2, 7, 9, 10, 11]
        text = SV.eid_ranges(ids)
        self.assertEqual(text, "1-3;7;9-11")
        self.assertEqual(SV.parse_eid_ranges(text), set(ids))


if __name__ == "__main__":
    unittest.main(verbosity=2)
