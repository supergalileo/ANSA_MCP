"""Offline tests for how the server picks ANSA_HOME - no ANSA, no licence.

The bug this locks down: with `ANSA_HOME` unset the server fell back to a
hard-coded `C:\\Program Files\\BETA_CAE_Systems\\ansa_v23.0.0`. On a machine
that had upgraded to 24.1.2 / 25.0.0 every `ansa_launch` failed with
"ansa64.bat not found", even though two usable installs were sitting on the
disk. A stale *environment variable* had the same effect: it won without ever
being checked.

    python tests/test_launch_home.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ansa_doctor as doc  # noqa: E402
import ansa_mcp_server as S  # noqa: E402

FAIL: list[str] = []
TOTAL = [0]


def check(name, condition, detail=""):
    TOTAL[0] += 1
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAIL.append(name)


def make_install(root, name, bat=True):
    folder = os.path.join(root, name)
    os.makedirs(folder, exist_ok=True)
    if bat:
        with open(os.path.join(folder, "ansa64.bat"), "w", encoding="utf-8") as fh:
            fh.write("@echo off\n")
    return folder


def main():
    print("ansa_mcp_server.ANSA_HOME resolution")
    root = tempfile.mkdtemp(prefix="ansa_home_")
    saved_env = os.environ.get("ANSA_HOME")
    saved_collect = doc.collect_installations
    try:
        good = make_install(root, "ansa_v25.0.0")
        bare = make_install(root, "ansa_v24.1.2", bat=False)

        check("_has_bat true on a real install", S._has_bat(good))
        check("_has_bat false without ansa64.bat", not S._has_bat(bare))
        check("_has_bat false on a missing folder",
              not S._has_bat(os.path.join(root, "nope")))

        # 1. A usable env var wins outright - no discovery needed.
        def _must_not_run(*_a, **_k):
            raise AssertionError("discovery ran although ANSA_HOME was usable")

        doc.collect_installations = _must_not_run
        os.environ["ANSA_HOME"] = good
        check("usable ANSA_HOME wins", S.resolve_ansa_home() == Path(good))

        # 2. A stale env var must not shadow a good install found on disk.
        os.environ["ANSA_HOME"] = os.path.join(root, "gone_v23.0.0")
        doc.collect_installations = lambda *a, **k: [
            {"home": bare, "usable": False, "version": "24.1.2"},
            {"home": good, "usable": True, "version": "25.0.0"},
        ]
        check("stale ANSA_HOME falls through to discovery",
              S.resolve_ansa_home() == Path(good))

        # 3. Nothing usable anywhere: the old default is still the last resort,
        #    but it must be a *documented* last resort, not a silent success.
        doc.collect_installations = lambda *a, **k: []
        os.environ.pop("ANSA_HOME", None)
        check("falls back to DEFAULT_ANSA_HOME when nothing is found",
              S.resolve_ansa_home() == S.DEFAULT_ANSA_HOME)

        # 4. Discovery exploding must not take the server down.
        def _boom(*_a, **_k):
            raise RuntimeError("registry unreadable")

        doc.collect_installations = _boom
        check("broken discovery is not fatal",
              S.resolve_ansa_home() == S.DEFAULT_ANSA_HOME)

        # 5. The error the user sees must point at the doctor, not just fail.
        doc.collect_installations = lambda *a, **k: []
        session = S.AnsaSession()
        try:
            session.ansa_bat
        except FileNotFoundError as exc:
            text = str(exc)
        else:
            text = ""
        check("missing bat error names ansa_doctor", "ansa_doctor" in text, text)
        check("missing bat error names ANSA_HOME", "ANSA_HOME" in text, text)
    finally:
        doc.collect_installations = saved_collect
        if saved_env is None:
            os.environ.pop("ANSA_HOME", None)
        else:
            os.environ["ANSA_HOME"] = saved_env
        import shutil
        shutil.rmtree(root, ignore_errors=True)

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
