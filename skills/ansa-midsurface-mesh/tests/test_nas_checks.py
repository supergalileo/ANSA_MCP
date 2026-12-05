"""Offline tests for the Nastran read-back gates. No ANSA, no licence.

Run from the repository root:

    python skills/ansa-midsurface-mesh/tests/test_nas_checks.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import nas_checks  # noqa: E402

E, NU, RHO = 210000.0, 0.29, 7.85e-9
SPEC = {"E": E, "NU": NU, "RHO": RHO, "name": "DP780"}


def line(keyword, *fields):
    """Small-field fixed 8-column card, the way ANSA's OutputNastran writes."""
    out = "%-8s" % keyword
    for field in fields:
        text = ("%.6g" % field) if isinstance(field, float) else str(field)
        out += "%8s" % text
    return out


def grid(gid, x, y, z=0.0):
    return line("GRID", gid, 0, float(x), float(y), float(z))


def quad(eid, pid, *nodes):
    return line("CQUAD4", eid, pid, *nodes)


def pshell(pid, mid, t, mid2=0):
    return line("PSHELL", pid, mid, float(t), mid2)


def mat1(mid, e=E, nu=NU, rho=RHO, g=0.0):
    return line("MAT1", mid, float(e), float(g), float(nu), float(rho))


def deck_text(nodes, elements, properties=None, materials=None):
    body = ["BEGIN BULK"]
    body += nodes
    body += elements
    body += properties or []
    body += materials or []
    body += ["ENDDATA"]
    return "\n".join(body) + "\n"


SQUARE = [
    grid(1, 0, 0), grid(2, 5, 0), grid(3, 5, 5), grid(4, 0, 5),
]


class DeckCase(unittest.TestCase):
    def write(self, text):
        handle, path = tempfile.mkstemp(suffix=".nas")
        os.close(handle)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(lambda: os.path.isfile(path) and os.remove(path))
        return path

    def good_deck(self):
        return deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4)],
                         [pshell(1, 1, 2.0)], [mat1(1)])


class TestParse(DeckCase):
    def test_small_field_round_trip(self):
        path = self.write(self.good_deck())
        deck = nas_checks.read_deck(path)
        self.assertEqual(list(deck["nodes"]), [1, 2, 3, 4])
        self.assertEqual(deck["nodes"][3], (5.0, 5.0, 0.0))
        self.assertEqual(deck["quads"][1], (1, [1, 2, 3, 4]))
        self.assertEqual(deck["pshells"][1]["T"], 2.0)
        self.assertAlmostEqual(deck["mat1"][1]["RHO"], RHO)

    def test_comma_free_field(self):
        text = ("GRID,1,0,0,0,0\nGRID,2,0,5,0,0\nGRID,3,0,5,5,0\nGRID,4,0,0,5,0\n"
                "CQUAD4,1,1,1,2,3,4\nPSHELL,1,1,2.0\nMAT1,1,210000.,0.,0.29,7.85-9\n")
        path = self.write(text)
        deck = nas_checks.read_deck(path)
        self.assertEqual(len(deck["quads"]), 1)
        self.assertEqual(deck["nodes"][2], (5.0, 0.0, 0.0))

    def test_small_field_continuation(self):
        # Full PSHELL card: 8 fields on the first line, Z1/Z2/MID4 continue.
        first = line("PSHELL", 1, 1, 2.0, 1, 0, 0, 0, 0)
        second = " " * 8 + "%8s" % 0 + "%8s" % 0 + "%8s" % 7
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4)], [first + "\n" + second],
                         [mat1(1), mat1(7, e=70000.0)])
        path = self.write(text)
        deck = nas_checks.read_deck(path)
        self.assertEqual(deck["pshells"][1]["mids"], [1, 7])

    def test_bad_card_is_reported_not_fatal(self):
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4)],
                         [line("PSHELL", 1, 1, "abc")], [mat1(1)])
        path = self.write(text)
        result = nas_checks.validate(path)
        self.assertTrue(any("解析错误" in f for f in result["failures"]))


class TestGates(DeckCase):
    def test_clean_deck_passes_with_material(self):
        path = self.write(self.good_deck())
        result = nas_checks.validate(path, min_edge_mm=2.0, max_edge_mm=8.0,
                                     expected_material=SPEC)
        self.assertTrue(result["ok"], result["failures"])
        self.assertEqual(result["mesh"]["shells"], 1)
        self.assertAlmostEqual(result["mesh"]["min_edge"], 5.0)

    def test_missing_mat1_fails(self):
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4)], [pshell(1, 1, 2.0)])
        result = nas_checks.validate(self.write(text))
        self.assertFalse(result["ok"])
        self.assertTrue(any("MAT1" in f for f in result["failures"]))

    def test_wrong_nu_fails(self):
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4)],
                         [pshell(1, 1, 2.0)], [mat1(1, nu=0.30)])
        result = nas_checks.validate(self.write(text), expected_material=SPEC)
        self.assertFalse(result["ok"])
        self.assertTrue(any("NU" in f for f in result["failures"]),
                        result["failures"])

    def test_two_materials_cannot_be_proved(self):
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 4), quad(2, 2, 1, 2, 3, 4)],
                         [pshell(1, 1, 2.0), pshell(2, 2, 2.0)],
                         [mat1(1), mat1(2)])
        result = nas_checks.validate(self.write(text))
        self.assertFalse(result["ok"])
        self.assertTrue(any("不同 MAT1" in f for f in result["failures"]))

    def test_edge_gates_count_both_sides(self):
        tight = [grid(1, 0, 0), grid(2, 1, 0), grid(3, 1, 1), grid(4, 0, 1)]
        text = deck_text(tight, [quad(1, 1, 1, 2, 3, 4)],
                         [pshell(1, 1, 2.0)], [mat1(1)])
        result = nas_checks.validate(self.write(text), min_edge_mm=2.5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["mesh"]["edges_below_min"], 4)

    def test_components_gate(self):
        nodes = SQUARE + [grid(11, 100, 0), grid(12, 105, 0),
                          grid(13, 105, 5), grid(14, 100, 5)]
        text = deck_text(nodes, [quad(1, 1, 1, 2, 3, 4),
                                 quad(2, 1, 11, 12, 13, 14)],
                         [pshell(1, 1, 2.0)], [mat1(1)])
        loose = nas_checks.validate(self.write(text))
        self.assertTrue(loose["ok"], loose["failures"])
        self.assertEqual(loose["mesh"]["components"], 2)
        gated = nas_checks.validate(self.write(text), max_components=1)
        self.assertFalse(gated["ok"])
        exact = nas_checks.validate(self.write(text), expected_components=2)
        self.assertTrue(exact["ok"], exact["failures"])

    def test_zero_area_shell_fails(self):
        degenerate = [grid(1, 0, 0), grid(2, 5, 0), grid(3, 10, 0)]
        text = deck_text(degenerate, [quad(1, 1, 1, 2, 3, 1)],
                         [pshell(1, 1, 2.0)], [mat1(1)])
        result = nas_checks.validate(self.write(text))
        self.assertFalse(result["ok"])
        self.assertTrue(any("零面积" in f for f in result["failures"]))

    def test_missing_node_reference_fails(self):
        text = deck_text(SQUARE, [quad(1, 1, 1, 2, 3, 99)],
                         [pshell(1, 1, 2.0)], [mat1(1)])
        result = nas_checks.validate(self.write(text))
        self.assertFalse(result["ok"])
        self.assertTrue(any("不存在" in f for f in result["failures"]))

    def test_unused_node_is_a_note_unless_strict(self):
        nodes = SQUARE + [grid(5, 50, 50)]
        text = deck_text(nodes, [quad(1, 1, 1, 2, 3, 4)],
                         [pshell(1, 1, 2.0)], [mat1(1)])
        self.assertTrue(nas_checks.validate(self.write(text))["ok"])
        strict = nas_checks.validate(self.write(text), strict_unused_nodes=True)
        self.assertFalse(strict["ok"])
        self.assertTrue(any("没有被任何单元引用" in f for f in strict["failures"]))

    def test_concave_quad_is_detected(self):
        points = [(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (2.0, 2.0, 0.0), (0.0, 5.0, 0.0)]
        self.assertTrue(nas_checks.is_concave_quad(points))
        self.assertFalse(nas_checks.is_concave_quad(
            [(0, 0, 0), (5, 0, 0), (5, 5, 0), (0, 5, 0)]))

    def test_empty_and_missing_files(self):
        empty = self.write("")
        self.assertFalse(nas_checks.validate(empty)["ok"])
        missing = os.path.join(tempfile.gettempdir(), "no_such_deck_12345.nas")
        self.assertFalse(nas_checks.validate(missing)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
