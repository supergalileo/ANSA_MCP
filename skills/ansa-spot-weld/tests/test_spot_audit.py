"""Offline tests for spot_audit.py - no ANSA, no license.

    python skills/ansa-spot-weld/tests/test_spot_audit.py

The point of the audit is the *plate count per spot*, so the tests build decks
whose z positions are known and assert the count, the radius behaviour, and the
two traps that would otherwise pass silently: node ids restarting per file, and
the 8-column vs comma-separated field layouts.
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

import spot_audit as SA  # noqa: E402


def fixed(entries):
    """Build an 8-column deck body from (card, fields) pairs."""
    out = []
    for card, fields in entries:
        out.append(card.ljust(8) + "".join(str(f).rjust(8) for f in fields))
    return "\n".join(out) + "\n"


def comma(entries):
    return "\n".join("%s,%s" % (c, ",".join(str(f) for f in fs)) for c, fs in entries) + "\n"


def plate(path, z, n=4, node_base=1, layout="fixed", pid=1):
    """A square of 4 nodes at height z, one CQUAD4, one PSHELL."""
    pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
    grids = [("GRID", [node_base + i, 0, x, y, z]) for i, (x, y) in enumerate(pts)]
    entries = grids + [
        ("CQUAD4", [1, pid, node_base, node_base + 1, node_base + 2, node_base + 3]),
        ("PSHELL", [pid, 1, 1.0]),
    ]
    text = fixed(entries) if layout == "fixed" else comma(entries)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def spot(x, z, dia=8.0, pid=1):
    """Nugget at a plate corner, so the only distance is the z offset."""
    return {"pid": pid, "center": [float(x), 0.0, float(z)], "diameter": dia,
            "shape": "spot", "source": "R_X_WELD.CATPart", "tag": "WELD"}


class TestParser(unittest.TestCase):
    def test_fixed_and_free_field_both_parse(self):
        for layout in ("fixed", "comma"):
            d = tempfile.mkdtemp()
            try:
                p = os.path.join(d, "A.nas")
                plate(p, 0.0, layout=layout)
                nodes, pids = SA.read_deck(p)
                self.assertEqual(len(nodes), 4, layout)
                self.assertEqual(nodes[0][1:], (0.0, 0.0, 0.0), layout)
                self.assertEqual(pids, {1}, layout)
            finally:
                import shutil
                shutil.rmtree(d)


class TestLayerCount(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def run_audit(self, spots, radius, zs=(0.0, 2.0, 4.0)):
        nas = os.path.join(self.dir, "decks")
        os.makedirs(nas, exist_ok=True)
        for i, z in enumerate(zs):
            plate(os.path.join(nas, "P%d.nas" % (i + 1)), z, node_base=1)
        conn = os.path.join(self.dir, "conn.json")
        with open(conn, "w", encoding="utf-8") as fh:
            json.dump({"bodies": spots}, fh)
        out = os.path.join(self.dir, "out.json")
        rc = SA.main(["--conn", conn, "--nas-dir", nas, "--radius", str(radius),
                      "--out", out, "--kinds", "spot"])
        with open(out, encoding="utf-8") as fh:
            return rc, json.load(fh)

    def test_three_stacked_plates_are_three_layers(self):
        rc, d = self.run_audit([spot(0, 2.0)], radius=6.0)
        self.assertEqual(rc, 0)
        self.assertEqual(d["spots"][0]["layer_count"], 3)
        self.assertEqual(d["spots"][0]["verdict"], "weldable")

    def test_small_radius_misses_the_middle_plate(self):
        # plates at z = 0 / 2 / 4, spot at z = 0 -> only 0 is within 1.5 mm
        rc, d = self.run_audit([spot(0, 0.0)], radius=1.5)
        self.assertEqual(d["spots"][0]["layer_count"], 1)
        self.assertEqual(d["spots"][0]["verdict"], "self")

    def test_one_plate_is_self_and_none_is_floating(self):
        rc, d = self.run_audit([spot(0, 0.0, pid=1), spot(500.0, 0.0, pid=2)],
                               radius=1.5)
        verdicts = {s["pid"]: s["verdict"] for s in d["spots"]}
        self.assertEqual(verdicts[1], "self")
        self.assertEqual(verdicts[2], "floating")

    def test_per_file_node_ids_do_not_collapse(self):
        # every deck numbers its nodes from 1; a key on id alone sees one part
        rc, d = self.run_audit([spot(0, 2.0)], radius=6.0)
        plates = {p["part"] for p in d["spots"][0]["nearest"]}
        self.assertEqual(plates, {"P1", "P2", "P3"})
        self.assertEqual(d["summary"]["parts_loaded"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
