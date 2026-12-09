"""Offline tests for ansa_doctor.py - no ANSA, no registry assumptions.

    python tests/test_doctor.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ansa_doctor as doc  # noqa: E402

FAIL = []
TOTAL = [0]


def check(name, condition, detail=""):
    TOTAL[0] += 1
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAIL.append(name)


def make_install(root, name, bat=True, in_bin=False):
    folder = os.path.join(root, name)
    os.makedirs(folder, exist_ok=True)
    if bat:
        target = os.path.join(folder, "bin") if in_bin else folder
        os.makedirs(target, exist_ok=True)
        with open(os.path.join(target, doc.BAT_NAME), "w", encoding="utf-8") as fh:
            fh.write("@echo off\n")
    return folder


def write_config(path, payload):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return path


def main():
    print("ansa_doctor")
    root = tempfile.mkdtemp()
    try:
        old = make_install(root, "ansa_v23.0.0", in_bin=True)
        new = make_install(root, "ansa_v24.1.2")
        broken = make_install(root, "ansa_v25.0.0", bat=False)

        installs = doc.collect_installations([root], include_system=False)
        check("finds three folders", len(installs) == 3, [i["home"] for i in installs])
        check("newest first", installs[0]["home"] == new,
              [i["version"] for i in installs])
        check("bin layout is usable", any(i["home"] == old and i["usable"] for i in installs))
        check("folder without bat is flagged",
              any(i["home"] == broken and not i["usable"] for i in installs))
        check("version parsed", doc.version_of(new) == "24.1.2", doc.version_of(new))
        check("bat_path finds bin", doc.bat_path(old).endswith(doc.BAT_NAME))

        chosen = doc.pick_home(installs)
        check("picks newest usable", chosen["home"] == new)
        preferred = doc.pick_home(installs, old)
        check("preferred wins", preferred["home"] == old)

        config = write_config(os.path.join(root, "mcp.json"), {"mcpServers": {}})
        facts = doc.read_config(config)[0]
        entry = doc.inspect_entry(facts)
        check("missing entry reported", entry["present"] is False)

        good = {"mcpServers": {"ansa": {
            "command": sys.executable,
            "args": [os.path.join(root, "ansa_mcp_server.py")],
            "env": {"ANSA_HOME": new}}}}
        open(os.path.join(root, "ansa_mcp_server.py"), "w").close()
        entry = doc.inspect_entry(good)
        check("coherent entry", entry["ok"] is True, entry["problems"])

        stale = {"mcpServers": {"ansa": {
            "command": sys.executable,
            "args": [os.path.join(root, "gone.py")],
            "env": {"ANSA_HOME": broken}}}}
        entry = doc.inspect_entry(stale)
        check("missing script caught", any("server script" in p for p in entry["problems"]))
        check("bad home caught", any("ansa64.bat" in p for p in entry["problems"]))

        result = doc.diagnose(os.path.join(root, "mcp.json"), [root],
                              include_system=False)
        check("status config_needs_fix", result["status"] == "config_needs_fix",
              result["status"])
        payload = json.loads(result["snippet"])
        check("snippet shape", payload["mcpServers"]["ansa"]["env"]["ANSA_HOME"] == result["recommended_home"])

        empty = os.path.join(root, "empty")
        os.makedirs(empty, exist_ok=True)

        # The install is outside every scanned root - exactly the real machine,
        # where ANSA sits on a non-system drive that discovery does not scan.
        # ANSA_HOME in mcp.json must be enough on its own; before this, the
        # doctor printed "no_ansa" and exited 2 while the config was perfect.
        elsewhere = tempfile.mkdtemp(prefix="ansa_far_")
        try:
            far = make_install(elsewhere, "ansa_v26.0.0")
            cfg = write_config(os.path.join(root, "cfg_home.json"),
                              {"mcpServers": {"ansa": {
                                  "command": sys.executable,
                                  "args": [os.path.join(root, "ansa_mcp_server.py")],
                                  "env": {"ANSA_HOME": far}}}})
            res = doc.diagnose(cfg, [empty], include_system=False)
            check("config ANSA_HOME appears in the install list",
                  any(i["home"] == os.path.abspath(far) for i in res["installations"]),
                  [i["home"] for i in res["installations"]])
            check("config ANSA_HOME is usable",
                  any(i["home"] == os.path.abspath(far) and i["usable"]
                      for i in res["installations"]))
            check("status ok when only the config knows ANSA",
                  res["status"] == "ok", res["status"])
            check("exit code 0 for a config-only install",
                  doc.main(["--root", empty, "--local-only", "--config", cfg]) == 0)
        finally:
            import shutil
            shutil.rmtree(elsewhere, ignore_errors=True)

        none = doc.diagnose("", [empty], include_system=False)
        check("status no_ansa", none["status"] == "no_ansa", none["status"])
        import contextlib
        import io
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink):
            code = doc.main(["--root", empty, "--local-only",
                             "--config", os.path.join(empty, "none.json")])
        check("doctor exit code for no_ansa", code == 2, code)
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
