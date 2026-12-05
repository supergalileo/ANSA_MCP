"""Glue tests for process_part.py: sibling loading and staged saves, no ANSA.

`process_part.py` is normally exec'd inside ANSA, so this test exec's it the same
way with a fake `base` module and `ANSA_MIDSURF_IMPORT_ONLY` set. That exercises
the real `save_model()` path without launching anything.

    python skills/ansa-midsurface-mesh/tests/test_process_part_glue.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


class FakeBase:
    """Writes a non-empty file, like a save of a real model would."""

    def __init__(self):
        self.saved = []
        self.fail = False

    def SaveAs(self, path):
        if self.fail:
            raise RuntimeError("SaveAs failed")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("fake model")
        self.saved.append(path)


def load_module(base):
    namespace = {"base": base, "ANSA_MIDSURF_IMPORT_ONLY": True, "__name__": "process_part"}
    sys.path.insert(0, SCRIPTS)
    with open(os.path.join(SCRIPTS, "process_part.py"), encoding="utf-8") as fh:
        exec(compile(fh.read(), "process_part.py", "exec"), namespace)
    return namespace


class TestGlue(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.base = FakeBase()
        self.mod = load_module(self.base)

    def tearDown(self):
        for root, dirs, files in os.walk(self.dir, topdown=False):
            for name in files:
                os.remove(os.path.join(root, name))
            for name in dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(self.dir)

    def test_siblings_load_by_path(self):
        for name in ("delivery_io", "nas_checks", "material_binding"):
            self.assertIsNotNone(
                self.mod["sibling"](name, {"scripts_dir": SCRIPTS}), name)

    def test_scripts_dir_honours_the_param(self):
        self.assertEqual(os.path.abspath(self.mod["scripts_dir"]({"scripts_dir": SCRIPTS})),
                         os.path.abspath(SCRIPTS))

    def test_scripts_dir_walks_up_from_the_working_directory(self):
        previous = os.getcwd()
        os.chdir(os.path.dirname(SCRIPTS))
        try:
            self.assertEqual(os.path.abspath(self.mod["scripts_dir"]({})),
                             os.path.abspath(SCRIPTS))
        finally:
            os.chdir(previous)

    def test_save_model_publishes_without_staging_leftovers(self):
        final = os.path.join(self.dir, "A001.ansa")
        log = {}
        self.mod["save_model"](final, log, {"scripts_dir": SCRIPTS})
        self.assertTrue(os.path.isfile(final))
        self.assertEqual(log["saved"], final)
        self.assertEqual([f for f in os.listdir(self.dir) if ".__stage_" in f], [])

    def test_failed_save_is_preserved_not_published(self):
        self.base.fail = True
        final = os.path.join(self.dir, "A001.ansa")
        with self.assertRaises(RuntimeError):
            self.mod["save_model"](final, {}, {"scripts_dir": SCRIPTS})
        self.assertFalse(os.path.exists(final))


class TestMaterialPlumbing(unittest.TestCase):
    def test_spec_is_required_when_map_has_no_entry(self):
        mod = load_module(FakeBase())
        mapping = {"A001": {"name": "X", "E": 1.0, "NU": 0.3, "RHO": 1.0}}
        binding = mod["sibling"]("material_binding", {"scripts_dir": SCRIPTS})
        self.assertIsNone(binding.spec_for(mapping, "A002"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
