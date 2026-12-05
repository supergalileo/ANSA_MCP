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


if __name__ == "__main__":
    unittest.main(verbosity=2)
