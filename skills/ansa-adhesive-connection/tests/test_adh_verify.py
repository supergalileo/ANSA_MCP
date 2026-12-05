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
    """8 nodes, one two-line CHEXA, one RBE3, closed materials."""
    rows = ["$ adhesive test"]
    rows += [line("GRID", i, 0, 0, 0, 0) for i in range(1, 5)]
    rows += [line("GRID", i, 0, 0, 0, thickness) for i in range(5, 9)]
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
        # a collapsed brick does not block the deck, it is reported
        self.assertTrue(r["ok"])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
