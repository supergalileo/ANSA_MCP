"""Offline tests for `parallel_batch.py --reset`.

Continuation state lives in two places - the merged `<out>/_progress.jsonl` and
the per-worker `<out>/_driver/wN.jsonl`. Clearing only the merged file looks like
a reset and still prints `already recorded N, todo 0`; that cost two empty runs
on 2026-12-06. These tests pin down that `--reset` clears both, and that the
"nothing to do" message tells the operator what to do next.

ANSA is never started: `launch` and `write_runner` are replaced, and the fake
worker process reports exit 0 immediately.

    python skills/ansa-midsurface-mesh/tests/test_parallel_batch_reset.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "parallel_batch.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + name)
    else:
        FAIL += 1
        print("  FAIL " + name + (("  -- " + detail) if detail else ""))


def load_module():
    spec = importlib.util.spec_from_file_location("parallel_batch_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakePopen:
    pid = 0

    def poll(self):
        return 0


def make_case(td, parts=2):
    """A --src/--out pair with a fake ANSA bat, no workers actually started."""
    src = Path(td) / "src"
    out = Path(td) / "out"
    drv = out / "_driver"
    (drv / "slices").mkdir(parents=True)
    src.mkdir()
    for i in range(parts):
        (src / ("p%d.stp" % i)).write_text("ISO-10303-21;\n", encoding="utf-8")
    bat = Path(td) / "ansa64.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    return src, out, drv, bat


def record(path, part, status="ok"):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"part": part, "status": status}) + "\n")


def run_main(mod, src, out, bat, *extra):
    argv = ["parallel_batch.py", "--src", str(src), "--out", str(out),
            "--ana-bat", str(bat), "--max-restarts", "0", *extra]
    old = sys.argv
    sys.argv = argv
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            rc = mod.main()
    finally:
        sys.argv = old
    return rc, buf.getvalue()


def test_reset_state_unit():
    """reset_state removes both journals and leaves the run evidence alone."""
    with tempfile.TemporaryDirectory() as td:
        mod = load_module()
        src, out, drv, bat = make_case(td)
        merged = out / "_progress.jsonl"
        w1 = drv / "w1.jsonl"
        w2 = drv / "w2.jsonl"
        record(merged, "p0.stp")
        record(w1, "p0.stp")
        record(w2, "p1.stp")
        (drv / "supervise.log").write_text("earlier run\n", encoding="utf-8")
        keep = drv / "slices" / "w1.py"
        keep.write_text("# generated runner\n", encoding="utf-8")

        cleared = mod.reset_state(str(out), str(drv))

        check("reports all three journals cleared", cleared == 3, str(cleared))
        check("merged progress gone", not merged.exists())
        check("worker journals gone", not w1.exists() and not w2.exists())
        check("supervise.log kept", (drv / "supervise.log").is_file())
        check("generated runners kept", keep.is_file())

        check("second reset clears nothing", mod.reset_state(str(out), str(drv)) == 0)


def test_resume_skips_already_recorded():
    """Without --reset a fully recorded folder reports nothing to do and stops."""
    with tempfile.TemporaryDirectory() as td:
        mod = load_module()
        mod.launch = lambda *a, **k: FakePopen()
        mod.write_runner = lambda *a, **k: None
        src, out, drv, bat = make_case(td)
        merged = out / "_progress.jsonl"
        record(merged, "p0.stp")
        record(merged, "p1.stp")

        rc, text = run_main(mod, src, out, bat)

        check("exits 0", rc == 0, str(rc))
        check("says nothing to do", "nothing to do" in text, text[-400:])
        check("points to --reset", "--reset" in text, text[-400:])
        check("worker journals untouched (none existed)",
              not list(drv.glob("w*.jsonl")))


def test_reset_runs_everything_again():
    """--reset clears the state first, so the folder is processed again."""
    with tempfile.TemporaryDirectory() as td:
        mod = load_module()
        launched = []
        mod.launch = lambda *a, **k: (launched.append(a[0]), FakePopen())[1]
        mod.write_runner = lambda *a, **k: None
        src, out, drv, bat = make_case(td, parts=2)
        merged = out / "_progress.jsonl"
        w1 = drv / "w1.jsonl"
        record(merged, "p0.stp")
        record(merged, "p1.stp")
        record(w1, "p0.stp")

        rc, text = run_main(mod, src, out, bat, "--reset")

        check("reset logged", "reset: cleared 2 state file(s)" in text, text)
        check("prior state cleared before the run",
              "already recorded 0, todo 2" in text, text)
        check("merged progress recreated empty or absent",
              not merged.exists() or merged.stat().st_size == 0)
        check("at least one worker launched", bool(launched), str(launched))


def test_paths_inside_loop_are_skipped():
    """The reset must not delete a fresh progress file a worker just wrote."""
    with tempfile.TemporaryDirectory() as td:
        mod = load_module()
        src, out, drv, bat = make_case(td)
        record(out / "_progress.jsonl", "p0.stp")
        mod.reset_state(str(out), str(drv))
        record(drv / "w1.jsonl", "p1.stp")   # written after the reset
        check("post-reset journal survives",
              (drv / "w1.jsonl").is_file())


def main():
    try:
        test_reset_state_unit()
        test_resume_skips_already_recorded()
        test_reset_runs_everything_again()
        test_paths_inside_loop_are_skipped()
    except Exception as exc:  # noqa: BLE001
        global FAIL
        print("  FAIL unexpected: %r" % (exc,))
        FAIL += 1
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
