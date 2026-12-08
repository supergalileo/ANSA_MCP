"""Offline tests for the target-element-length plumbing. No ANSA, no licence.

`mesh.SetMeshParamTargetLength` takes an ANSA defaults *label*, not a number, so
the only way to set a size is to rewrite `target_element_length` in the mesh
params file. These tests pin that rewrite and the three hops that carry
`--target` down to `process_part.py`.

    python skills/ansa-midsurface-mesh/tests/test_target_length.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


class FakeBase:
    """Only needed so process_part's module-level import guard is satisfied."""

    def CollectEntities(self, *a, **k):
        return []


def load(name, extra=None):
    path = SCRIPTS / (name + ".py")
    ns = {"__name__": name, "__file__": str(path), "base": FakeBase(),
          "ANSA_MIDSURF_IMPORT_ONLY": True,
          "_MODULE_CACHE": {}}
    ns.update(extra or {})
    sys.path.insert(0, str(SCRIPTS))
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    return ns


class TestMparRewrite(unittest.TestCase):
    def setUp(self):
        self.ns = load("process_part")
        self.fn = self.ns["mpar_with_target"]

    def test_rewrites_target_line(self):
        with tempfile.TemporaryDirectory() as td:
            mpar = Path(td) / "5MM.ansa_mpar"
            mpar.write_text("header\n    target_element_length = average\n"
                            "    other = 1\n", encoding="utf-8")
            out = self.fn(str(mpar), 8)
            self.assertNotEqual(out, str(mpar))
            txt = Path(out).read_text(encoding="utf-8")
            self.assertIn("target_element_length = 8", txt)
            self.assertIn("other = 1", txt)

    def test_float_target_and_missing_line_are_safe(self):
        with tempfile.TemporaryDirectory() as td:
            mpar = Path(td) / "a.ansa_mpar"
            mpar.write_text("header\n    target_element_length = average\n", encoding="utf-8")
            out = self.fn(str(mpar), 2.5)
            self.assertIn("= 2.5", Path(out).read_text(encoding="utf-8"))
            mpar.write_text("header\n    no_such_key = 1\n", encoding="utf-8")
            self.assertEqual(self.fn(str(mpar), 2.5), str(mpar))
            self.assertEqual(self.fn(str(mpar), None), str(mpar))
            self.assertEqual(self.fn(str(Path(td) / "missing.ansa_mpar"), 2.5),
                             str(Path(td) / "missing.ansa_mpar"))


class TestPlumbing(unittest.TestCase):
    def test_process_part_applies_the_rewrite(self):
        ns = load("process_part")
        import inspect
        self.assertIn("mpar_with_target", inspect.getsource(ns["run"]))

    def test_process_folder_passes_target_length(self):
        src = (SCRIPTS / "process_folder.py").read_text(encoding="utf-8")
        self.assertIn('"target_length", "scripts_dir"', src)

    def test_parallel_batch_exposes_flag_and_warns_on_missing_mpar(self):
        src = (SCRIPTS / "parallel_batch.py").read_text(encoding="utf-8")
        self.assertIn('"--target"', src)
        self.assertIn('WARNING: %s not found', src)
        self.assertIn('"target_length": target', src)

    def test_write_runner_injects_target_into_worker_params(self):
        ns = load("parallel_batch")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "w1.py"
            ns["write_runner"](str(out), {"progress": "p.jsonl"}, "m.mpar", "q.qual",
                               "mesh", True, str(SCRIPTS), 8.0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("'target_length': 8.0", text)
            self.assertIn("'mpar': 'm.mpar'", text)

    def test_write_runner_defaults_target_to_none(self):
        ns = load("parallel_batch")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "w2.py"
            ns["write_runner"](str(out), {}, "", "", "mesh", False, str(SCRIPTS))
            self.assertIn("'target_length': None", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
