"""Offline tests for adh_audit.py - plate pairing, class rules, no ANSA.

    python skills/ansa-adhesive-connection/tests/test_adh_audit.py

The two things that decide a bond are tested directly: which two plates are
picked (an adhesive sits *between* two surfaces, so the pair must straddle the
body) and which measured class a body belongs to (the library carries no type
labels at all).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)

import adh_audit as AA  # noqa: E402


def fixed(entries):
    return "\n".join("%s%s" % (card.ljust(8), "".join(str(f).rjust(8) for f in fs))
                     for card, fs in entries) + "\n"


def plate(path, z, node_base=1, pid=1):
    grids = [("GRID", [node_base + i, 0, x, y, z])
             for i, (x, y) in enumerate([(0, 0), (10, 0), (10, 10), (0, 10)])]
    entries = grids + [("CQUAD4", [1, pid, node_base, node_base + 1,
                                   node_base + 2, node_base + 3]),
                       ("PSHELL", [pid, 1, 1.0])]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(fixed(entries))


def body(pid, z=0.0, w=8.0, l=120.0, name="   SHELL1"):
    return {"pid": pid, "center": [0.0, 0.0, float(z)], "min_dim": w, "diameter": l,
            "name": name, "source": "R001_ADHESIVE.CATPart", "tag": "ADHESIVE",
            "shape": "strip", "area": 960.0}


class TestClass(unittest.TestCase):
    def test_foam_by_name(self):
        self.assertEqual(AA.classify(body(1, w=56, l=110, name="A007_FOAM.1\\X")), "foam")

    def test_narrow_long_is_struct(self):
        self.assertEqual(AA.classify(body(2, w=8, l=150)), "struct")

    def test_wide_block_is_patch(self):
        self.assertEqual(AA.classify(body(3, w=40, l=60)), "patch")

    def test_short_narrow_is_patch(self):
        self.assertEqual(AA.classify(body(4, w=6, l=20)), "patch")

    def test_fractions_are_still_struct(self):
        # 1.5 mm wide beads exist in the library
        self.assertEqual(AA.classify(body(5, w=1.5, l=114)), "struct")


class TestPairing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.nas = os.path.join(self.dir, "decks")
        os.makedirs(self.nas)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def run_audit(self, bodies, radius=6.0, plates=(("P1", -2.0), ("P2", 2.0))):
        for i, (name, z) in enumerate(plates):
            plate(os.path.join(self.nas, name + ".nas"), z, node_base=1)
        conn = os.path.join(self.dir, "conn.json")
        with open(conn, "w", encoding="utf-8") as fh:
            json.dump({"bodies": bodies}, fh)
        out = os.path.join(self.dir, "out.json")
        AA.main(["--conn", conn, "--nas-dir", self.nas, "--radius", str(radius), "--out", out])
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)

    def test_two_sided_pair_is_bonded(self):
        d = self.run_audit([body(1)])
        r = d["bodies"][0]
        self.assertEqual(r["verdict"], "bonded")
        self.assertEqual({p["part"] for p in r["plates"]}, {"P1", "P2"})
        self.assertAlmostEqual(r["gap_mm"], 4.0, places=3)
        self.assertGreater(r["angle_deg"], 170.0)

    def test_pair_must_straddle_the_body(self):
        # three plates: -2, +2 and +1. Distance alone would pair the two nearest
        # (+1, +2) - same side, no joint. Whatever pair is chosen must straddle.
        d = self.run_audit([body(1)], radius=6.0,
                           plates=(("P1", -2.0), ("P2", 2.0), ("P3", 1.0)))
        r = d["bodies"][0]
        self.assertEqual(r["verdict"], "bonded")
        self.assertGreater(r["angle_deg"], 170.0)
        self.assertEqual(len(r["plates"]), 2)
        self.assertEqual(len(r["extra_parts"]), 1)

    def test_one_plate_is_reported_not_invented(self):
        d = self.run_audit([body(1)], plates=(("P1", 1.0),))
        self.assertEqual(d["bodies"][0]["verdict"], "one_side")
        self.assertIsNone(d["bodies"][0]["gap_mm"])

    def test_far_body_is_floating(self):
        d = self.run_audit([body(9, z=200.0)], radius=3.0)
        self.assertEqual(d["bodies"][0]["verdict"], "floating")


if __name__ == "__main__":
    unittest.main(verbosity=2)
