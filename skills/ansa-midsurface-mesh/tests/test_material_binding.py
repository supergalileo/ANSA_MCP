"""Offline tests for material binding: map parsing, spec checks, read-back.

The ANSA half is exercised through a fake `base` module - the calls are the same
ones the real server injects, so a signature mistake still fails here.

    python skills/ansa-midsurface-mesh/tests/test_material_binding.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import material_binding as mb  # noqa: E402

E, NU, RHO = 210000.0, 0.29, 7.85e-9
SPEC = {"name": "DP780", "E": E, "NU": NU, "RHO": RHO}


def line(keyword, *fields):
    out = "%-8s" % keyword
    for field in fields:
        text = ("%.6g" % field) if isinstance(field, float) else str(field)
        out += "%8s" % text
    return out


def deck_text(mid_e=E, mid_nu=NU, mid_rho=RHO, thickness=2.0, with_mat=True):
    nodes = [line("GRID", i, 0, xy[0], xy[1], 0.0) for i, xy in
             enumerate([(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)], 1)]
    cards = ["BEGIN BULK"] + nodes + [line("CQUAD4", 1, 1, 1, 2, 3, 4),
                                      line("PSHELL", 1, 1, float(thickness), 1)]
    if with_mat:
        cards.append(line("MAT1", 1, float(mid_e), 0.0, float(mid_nu), float(mid_rho)))
    cards.append("ENDDATA")
    return "\n".join(cards) + "\n"


class FakeBase:
    """Just enough of `ansa.base` to test bind() without ANSA."""

    def __init__(self, cards):
        self.cards = cards

    def GetEntity(self, deck, kind, eid):
        key = (kind, int(eid))
        return key if key in self.cards else None

    def GetEntityCardValues(self, deck, entity, fields):
        return {f: self.cards[entity].get(f) for f in fields}

    def SetEntityCardValues(self, deck, entity, values):
        self.cards[entity].update(values)


class TestMap(unittest.TestCase):
    def test_inline_flat_map(self):
        mapping = mb.load_map({"materials": {"A001": SPEC}})
        self.assertIn("A001", mapping)

    def test_inline_by_part_code(self):
        mapping = mb.load_map({"materials": {"by_part_code": {"A001": SPEC}}})
        self.assertIn("A001", mapping)

    def test_file_map(self):
        handle, path = tempfile.mkstemp(suffix=".json")
        os.close(handle)
        self.addCleanup(lambda: os.path.isfile(path) and os.remove(path))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"by_part_code": {"A002": SPEC}}, fh)
        mapping = mb.load_map({"material_map": path})
        self.assertEqual(mapping["A002"]["NU"], NU)

    def test_missing_file_is_an_error(self):
        with self.assertRaises(mb.MaterialBindingError):
            mb.load_map({"material_map": "no_such_map.json"})

    def test_no_map_is_empty_not_an_error(self):
        self.assertEqual(mb.load_map({}), {})

    def test_empty_map_is_rejected(self):
        with self.assertRaises(mb.MaterialBindingError):
            mb.load_map({"materials": {}})

    def test_spec_for_is_exact(self):
        mapping = {"A001": SPEC}
        self.assertIs(mb.spec_for(mapping, "A001"), SPEC)
        self.assertIsNone(mb.spec_for(mapping, "A001_2"))
        self.assertIsNone(mb.spec_for(mapping, "a001"))


class TestSpec(unittest.TestCase):
    def test_valid(self):
        values = mb.validate_spec(SPEC, "A001")
        self.assertEqual(values["E"], E)
        self.assertEqual(values["name"], "DP780")

    def test_rejects_missing_field(self):
        with self.assertRaises(mb.MaterialBindingError):
            mb.validate_spec({"E": E, "NU": NU}, "A001")

    def test_rejects_bool_and_nan(self):
        for field, value in (("E", True), ("NU", float("nan"))):
            bad = dict(SPEC)
            bad[field] = value
            with self.assertRaises(mb.MaterialBindingError):
                mb.validate_spec(bad, "A001")

    def test_rejects_nonphysical(self):
        for field, value in (("E", -1.0), ("RHO", 0.0), ("NU", 0.6)):
            bad = dict(SPEC)
            bad[field] = value
            with self.assertRaises(mb.MaterialBindingError):
                mb.validate_spec(bad, "A001")


class TestBind(unittest.TestCase):
    def setUp(self):
        self.base = FakeBase({
            ("PSHELL", 1): {"MID1": 1, "MID2": 0, "MID3": 0, "MID4": 0,
                            "T": 2.0},
            ("MAT1", 1): {"E": 210000.0, "NU": 0.30, "RHO": RHO,
                          "G": 81000.0, "Name": "placeholder"},
        })

    def test_bind_writes_and_reads_back(self):
        result = mb.bind(None, [1], SPEC, self.base)
        self.assertEqual(result["mid"], 1)
        card = self.base.cards[("MAT1", 1)]
        self.assertEqual(card["E"], E)
        self.assertEqual(card["NU"], NU)
        self.assertEqual(card["Name"], "DP780")
        self.assertEqual(card["G"], 0.0)

    def test_no_mat1_raises(self):
        base = FakeBase({("PSHELL", 1): {"MID1": 0, "MID2": 0, "MID3": 0, "MID4": 0}})
        with self.assertRaises(mb.MaterialBindingError):
            mb.bind(None, [1], SPEC, base)

    def test_two_materials_raise(self):
        base = FakeBase({
            ("PSHELL", 1): {"MID1": 1, "MID2": 2, "MID3": 0, "MID4": 0},
            ("PSHELL", 2): {"MID1": 2, "MID2": 0, "MID3": 0, "MID4": 0},
            ("MAT1", 1): {"E": E}, ("MAT1", 2): {"E": E},
        })
        with self.assertRaises(mb.MaterialBindingError) as raised:
            mb.bind(None, [1, 2], SPEC, base)
        self.assertIn("2 个 MAT1", str(raised.exception))


class TestVerify(unittest.TestCase):
    def write(self, text):
        handle, path = tempfile.mkstemp(suffix=".nas")
        os.close(handle)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(lambda: os.path.isfile(path) and os.remove(path))
        return path

    def test_matching_material_passes(self):
        ok, fails, mesh = mb.verify(self.write(deck_text()), SPEC)
        self.assertTrue(ok, fails)
        self.assertEqual(mesh["materials"], 1)

    def test_wrong_nu_fails(self):
        ok, fails, _ = mb.verify(self.write(deck_text(mid_nu=0.30)), SPEC)
        self.assertFalse(ok)
        self.assertTrue(any("NU" in f for f in fails))

    def test_missing_material_fails(self):
        ok, fails, _ = mb.verify(self.write(deck_text(with_mat=False)), SPEC)
        self.assertFalse(ok)
        self.assertTrue(any("MAT1" in f for f in fails))


if __name__ == "__main__":
    unittest.main(verbosity=2)
