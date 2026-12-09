"""Offline tests for staging / publish / preserve.

    python skills/ansa-midsurface-mesh/tests/test_delivery_io.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import delivery_io as dio  # noqa: E402


class TestStaging(unittest.TestCase):
    def test_keeps_folder_and_extension(self):
        # Absolute at runtime, but built here: no machine path is written down.
        src = os.path.join(tempfile.gettempdir(), "out", "A001.nas")
        staged = dio.staging_path(src, "R1")
        self.assertEqual(staged, src[:-len(".nas")] + ".__stage_R1.nas")
        self.assertEqual(os.path.splitext(staged)[1], ".nas")

    def test_requires_a_path(self):
        with self.assertRaises(ValueError):
            dio.staging_path("")


class TestPublish(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.final = os.path.join(self.dir, "A001.nas")

    def tearDown(self):
        for root, _dirs, files in os.walk(self.dir, topdown=False):
            for name in files:
                os.remove(os.path.join(root, name))
            for name in _dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(self.dir)

    def test_publish_moves_and_reports_size(self):
        staged = dio.staging_path(self.final)
        with open(staged, "w", encoding="utf-8") as fh:
            fh.write("hello")
        self.assertEqual(dio.publish(staged, self.final), 5)
        self.assertFalse(os.path.exists(staged))
        self.assertTrue(os.path.isfile(self.final))

    def test_publish_replaces_previous_atomically(self):
        with open(self.final, "w", encoding="utf-8") as fh:
            fh.write("old")
        staged = dio.staging_path(self.final)
        with open(staged, "w", encoding="utf-8") as fh:
            fh.write("new content")
        dio.publish(staged, self.final)
        with open(self.final, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "new content")

    def test_refuses_empty_file(self):
        staged = dio.staging_path(self.final)
        open(staged, "w").close()
        with self.assertRaises(ValueError):
            dio.publish(staged, self.final)
        self.assertFalse(os.path.exists(self.final))

    def test_refuses_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            dio.publish(os.path.join(self.dir, "nope.nas"), self.final)


class TestPreserve(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        for current, _dirs, files in os.walk(self.root, topdown=False):
            for name in files:
                os.remove(os.path.join(current, name))
            for name in _dirs:
                os.rmdir(os.path.join(current, name))
        os.rmdir(self.root)

    def test_moves_staged_file_out_of_the_way(self):
        final = os.path.join(self.root, "A001.nas")
        staged = dio.staging_path(final, "R1")
        with open(staged, "w", encoding="utf-8") as fh:
            fh.write("partial")
        kept = dio.preserve([staged], self.root, "export failed", "R1")
        self.assertEqual(len(kept), 1)
        self.assertFalse(os.path.exists(staged))
        self.assertTrue(os.path.isfile(kept[0]["to"]))
        self.assertEqual(os.path.basename(kept[0]["to"]), "A001__R1.nas")
        self.assertIn(dio.FAILED_DIR, kept[0]["to"])

    def test_same_rid_collides_onto_second_name(self):
        final = os.path.join(self.root, "A001.nas")
        names = []
        for i in range(2):
            staged = dio.staging_path(final, "R%d" % i)
            with open(staged, "w", encoding="utf-8") as fh:
                fh.write(str(i))
            names.append(dio.preserve([staged], self.root, "", "R1")[0]["to"])
        self.assertNotEqual(names[0], names[1])
        self.assertTrue(names[1].endswith("A001__R1_1.nas"))

    def test_missing_paths_are_skipped(self):
        self.assertEqual(dio.preserve([os.path.join(self.root, "x.nas")],
                                      self.root, "nothing"), [])

    def test_reason_is_logged(self):
        final = os.path.join(self.root, "A001.nas")
        staged = dio.staging_path(final, "R1")
        with open(staged, "w", encoding="utf-8") as fh:
            fh.write("partial")
        dio.preserve([staged], self.root, "export returned 0", "R1")
        log = os.path.join(self.root, dio.FAILED_DIR, "_failed.jsonl")
        self.assertTrue(os.path.isfile(log))
        with open(log, encoding="utf-8") as fh:
            record = json.loads(fh.readline())
        self.assertEqual(record["reason"], "export returned 0")


class TestWriteJson(unittest.TestCase):
    def test_atomic_write_leaves_valid_json(self):
        root = tempfile.mkdtemp()
        path = os.path.join(root, "gate.json")
        dio.write_json(path, {"ok": True, "n": 1})
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["n"], 1)
        self.assertEqual([f for f in os.listdir(root) if ".__stage_" in f], [])
        os.remove(path)
        os.rmdir(root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
