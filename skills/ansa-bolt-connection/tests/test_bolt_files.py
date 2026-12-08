"""Offline tests for the bolt-input fixes. No ANSA, no licence.

A directory of STEP bolts used to yield an empty list (only `.catpart` was
recognised) and stage 1 then reported `bolts: 0` without an error. Files that
import with no faces, or with no tube axis, were dropped silently. Both are
pinned here.

    python skills/ansa-bolt-connection/tests/test_bolt_files.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
SCRIPT = SCRIPTS / "bolt_connection.py"


class FakeBase:
    def __init__(self):
        self.current = ""
        self.opened = []

    def Open(self, path):
        self.current = os.path.basename(path)
        self.opened.append(self.current)
        return 1

    def CollectEntities(self, deck, container, name):
        if name == "FACE":
            return [] if self.current.startswith("b.") else ["f1", "f2"]
        return []

    def CreateCurvesAtTubesCenterLine(self, faces):
        if self.current.startswith("c."):
            return {}
        return {"curve1": {"diameter": 8.0}}

    def GetCurveLength(self, curve):
        return 25.0

    def EvaluateCurvePoint(self, curve, t):
        return (0.0, 0.0, 25.0 * t)


class Constants:
    NASTRAN = 705


def load():
    fake_ansa = types.ModuleType("ansa")
    fake_ansa.base = FakeBase()
    fake_ansa.constants = Constants
    fake_ansa.connections = None
    sys.modules["ansa"] = fake_ansa
    ns = {"__name__": "bolt_connection", "__file__": str(SCRIPT),
          "_BOLT_AUTORUN": False, "PARAMS": {}}
    sys.path.insert(0, str(SCRIPTS))
    exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), ns)
    ns["base"] = fake_ansa.base
    return ns


class TestBoltFiles(unittest.TestCase):
    def test_all_cad_suffixes_are_accepted(self):
        ns = load()
        self.assertEqual(len(ns["BOLT_EXT"]), 8)
        with tempfile.TemporaryDirectory() as td:
            names = ["a.catpart", "b.stp", "c.step", "d.igs", "e.iges",
                     "f.x_t", "g.x_b", "h.jt", "readme.txt", "notes.csv"]
            for n in names:
                (Path(td) / n).write_text("x", encoding="utf-8")
            got = [os.path.basename(p) for p in ns["_bolt_files"]([td])]
            self.assertEqual(got, names[:8])

    def test_explicit_file_and_missing_path(self):
        ns = load()
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "one.stp"
            good.write_text("x", encoding="utf-8")
            missing = str(Path(td) / "gone.stp")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                got = ns["_bolt_files"]([str(good), missing])
            self.assertEqual(got, [str(good)])
            self.assertIn("WARNING", buf.getvalue())
            self.assertIn("gone.stp", buf.getvalue())


class TestSkippedReport(unittest.TestCase):
    def test_no_faces_and_no_axis_are_written_out(self):
        ns = load()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bolts = root / "bolts"
            bolts.mkdir()
            for n in ("a.stp", "b.step", "c.igs", "readme.txt"):
                (bolts / n).write_text("x", encoding="utf-8")
            work = root / "work"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                result = ns["extract_axes"]({"work_dir": str(work),
                                             "bolts": [str(bolts)]})
            self.assertEqual(result["bolts"], 1)
            self.assertEqual(result["skipped"], 2)
            self.assertIn("WARNING", buf.getvalue())
            skipped = json.loads((work / "bolt_skipped.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(s["file"] for s in skipped), ["b.step", "c.igs"])
            self.assertEqual(sorted(s["why"] for s in skipped),
                             ["no faces imported", "no tube axis"])
            geo = json.loads((work / "bolt_geo.json").read_text(encoding="utf-8"))
            self.assertEqual(geo[0]["file"], "a.stp")
            self.assertEqual(geo[0]["d"], 8.0)
            self.assertEqual(ns["base"].opened, ["a.stp", "b.step", "c.igs"])

    def test_nothing_skipped_writes_no_report(self):
        ns = load()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bolts = root / "bolts"
            bolts.mkdir()
            (bolts / "a.stp").write_text("x", encoding="utf-8")
            work = root / "work"
            result = ns["extract_axes"]({"work_dir": str(work),
                                         "bolts": [str(bolts / "a.stp")]})
            self.assertEqual(result["skipped"], 0)
            self.assertFalse((work / "bolt_skipped.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
