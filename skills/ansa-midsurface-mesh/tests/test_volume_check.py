"""Offline tests for the volume gate. No ANSA, no licence, no network.

The Nastran reader is the sharp edge here: ANSA writes fixed 8-column fields,
so a pair of full-width numbers has no separator between them. `split()` drops
the line; a regex fuses two positives into one number. Both failure modes are
pinned below.

    python skills/ansa-midsurface-mesh/tests/test_volume_check.py
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import volume_check as VC  # noqa: E402
import volume_geom as VG  # noqa: E402


def card(keyword, *fields):
    """Small-field fixed 8-column card, the way ANSA's OutputNastran writes."""
    out = "%-8s" % keyword
    for f in fields:
        text = ("%.6g" % f) if isinstance(f, float) else str(f)
        out += "%8s" % text
    return out


SQUARE = "\n".join([
    card("GRID", 1, 0, 0.0, 0.0, 0.0),
    card("GRID", 2, 0, 10.0, 0.0, 0.0),
    card("GRID", 3, 0, 10.0, 10.0, 0.0),
    card("GRID", 4, 0, 0.0, 10.0, 0.0),
    card("CQUAD4", 1, 1, 1, 2, 3, 4),
    card("PSHELL", 1, 1, 2.0),
    "",
])


class TestNasColumns(unittest.TestCase):
    def test_packed_negatives_are_separate_fields(self):
        line = "GRID    " + "%8s" % 1 + "%8s" % "" + "-495.048" + "-402.845" + "-120.024"
        self.assertEqual(VC._col(line, 2), "-495.048")
        self.assertEqual(VC._col(line, 3), "-402.845")
        self.assertEqual(VC._col(line, 4), "-120.024")
        self.assertEqual(VC._col(line, 0), "1")

    def test_packed_positives_do_not_fuse(self):
        line = "GRID    " + "%8s" % 7 + "%8s" % "" + "12345678" + "87654321" + "11112222"
        self.assertEqual(VC._col(line, 2), "12345678")
        self.assertEqual(VC._col(line, 3), "87654321")

    def test_read_nas_counts_bad_lines(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.nas"
            p.write_text(SQUARE + "CQUAD4  broken\n$ comment\n", encoding="utf-8")
            nodes, tris, quads, thick, bad = VC.read_nas(str(p))
            self.assertEqual(len(nodes), 4)
            self.assertEqual(len(quads), 1)
            self.assertEqual(thick, {1: 2.0})
            self.assertEqual(bad, 1)

    def test_deck_stats_area_and_thickness(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.nas"
            p.write_text(SQUARE, encoding="utf-8")
            st = VC.deck_stats(str(p))
            self.assertAlmostEqual(st["A_mesh"], 100.0, places=6)
            self.assertEqual(st["T"], 2.0)
            self.assertEqual(st["n_quad"], 1)
            self.assertEqual(st["orphan_elem"], 0)

    def test_orphan_element_does_not_invent_area(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.nas"
            p.write_text(SQUARE + card("CQUAD4", 2, 1, 1, 2, 99, 4) + "\n",
                         encoding="utf-8")
            st = VC.deck_stats(str(p))
            self.assertEqual(st["orphan_elem"], 1)
            self.assertAlmostEqual(st["A_mesh"], 100.0, places=6)


class TestCompare(unittest.TestCase):
    def setUp(self):
        self.st = {"A_mesh": 100.0, "T": 2.0, "n_quad": 1, "n_tria": 0}

    def test_exact_match_is_ok(self):
        rows, missing = VC.compare({"a": {"ok": True, "V_geom": 200.0}}, {"a": self.st})
        self.assertEqual(rows[0]["status"], "ok")
        self.assertAlmostEqual(rows[0]["dev"], 0.0)
        self.assertEqual(missing, [])

    def test_thresholds(self):
        geom = {"a": {"ok": True, "V_geom": 200.0}}
        st = dict(self.st, A_mesh=94.0)              # V_mesh 188 -> -6%
        rows, _ = VC.compare(geom, {"a": st}, tol=10, warn=5)
        self.assertEqual(rows[0]["status"], "warn")
        st = dict(self.st, A_mesh=70.0)              # V_mesh 140 -> -30%
        rows, _ = VC.compare(geom, {"a": st}, tol=10, warn=5)
        self.assertEqual(rows[0]["status"], "FAIL")

    def test_missing_reference_and_missing_thickness_are_listed(self):
        rows, missing = VC.compare({}, {"a": self.st})
        self.assertEqual(rows, [])
        self.assertEqual(missing[0][1], "无几何体积")
        rows, missing = VC.compare({"b": {"ok": False, "why": "mesh: boom"}},
                                   {"b": self.st})
        self.assertEqual(missing[0][1], "mesh: boom")
        rows, missing = VC.compare({"a": {"ok": True, "V_geom": 200.0}},
                                   {"a": dict(self.st, T=None)})
        self.assertEqual(missing[0][1], "deck 无 PSHELL 厚度")

    def test_zero_volume_does_not_divide_by_zero(self):
        rows, _ = VC.compare({"a": {"ok": True, "V_geom": 0.0}}, {"a": self.st})
        self.assertEqual(rows[0]["dev"], 0.0)


class TestCli(unittest.TestCase):
    def _run(self, parts, geom, out):
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "volume_check.py"),
             "--parts", str(parts), "--geom", str(geom), "--out", str(out)],
            capture_output=True, text=True)

    def test_ok_writes_detail_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "parts").mkdir()
            (root / "parts" / "a.nas").write_text(SQUARE, encoding="utf-8")
            (root / "geom.json").write_text(json.dumps(
                [{"file": "a.stp", "ok": True, "V_geom": 200.0, "A_cad": 200.0}]),
                encoding="utf-8")
            r = self._run(root / "parts", root / "geom.json", root / "out")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            with (root / "out" / "体积校验.csv").open(encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(rows[0]["判定"], "ok")
            self.assertFalse((root / "out" / "体积无法校验清单.csv").exists())

    def test_fail_exits_one_and_lists_missing_reference(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "parts").mkdir()
            (root / "parts" / "a.nas").write_text(SQUARE, encoding="utf-8")
            (root / "parts" / "b.nas").write_text(SQUARE, encoding="utf-8")
            (root / "geom.json").write_text(json.dumps(
                [{"file": "a.stp", "ok": True, "V_geom": 400.0}]), encoding="utf-8")
            r = self._run(root / "parts", root / "geom.json", root / "out")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            with (root / "out" / "体积超差清单.csv").open(encoding="utf-8-sig") as fh:
                bad = list(csv.DictReader(fh))
            self.assertEqual(len(bad), 1)
            self.assertEqual(bad[0]["件号"], "a")
            with (root / "out" / "体积无法校验清单.csv").open(encoding="utf-8-sig") as fh:
                miss = list(csv.DictReader(fh))
            self.assertEqual(miss[0]["件号"], "b")


class TestDivergenceTheorem(unittest.TestCase):
    def test_unit_tetrahedron(self):
        class P:
            def __init__(self, xyz):
                self.position = xyz

        class Shell:
            def __init__(self, pts):
                self.pts = pts

            def get_entity_values(self, deck, fields):
                d = {k: None for k in ("G1", "G2", "G3", "G4")}
                for i, p in enumerate(self.pts):
                    d["G%d" % (i + 1)] = P(p)
                return d

        O, A, B, C = (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)
        faces = [Shell([O, B, A]), Shell([O, A, C]),
                 Shell([O, C, B]), Shell([A, B, C])]
        vol, bad = VG.shell_volume(None, faces)
        self.assertEqual(bad, 0)
        self.assertAlmostEqual(abs(vol), 1.0 / 6.0, places=9)

    def test_bad_shell_is_counted_not_crashed(self):
        vol, bad = VG.shell_volume(None, [object()])
        self.assertEqual(vol, 0.0)
        self.assertEqual(bad, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
