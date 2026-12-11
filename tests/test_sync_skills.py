"""Offline tests for tools/sync_skills.py - no ANSA, no network, temp dirs only.

The failure this exists for: the 2026-12-08 class5 run used the INSTALLED skill
copies, which were snapshots from 11-21 / 11-28 / 12-05. Two bugs the repo had
already fixed were "discovered" again. A drift check that nobody runs is the same
as no drift check, so the tool has to prove three things cheaply: it copies, it
notices a changed file, and it notices a stale one.

    python tests/test_sync_skills.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("sync_skills", ROOT / "tools" / "sync_skills.py")
SK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SK)

FAIL: list[str] = []
TOTAL = [0]


def check(name, condition, detail=""):
    TOTAL[0] += 1
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAIL.append(name)


def main():
    print("tools/sync_skills.py")
    tmp = Path(tempfile.mkdtemp(prefix="syncskills_"))
    try:
        src = tmp / "repo" / "skills"
        dst = tmp / "installed"
        # a tiny fake skill tree, so the test does not depend on the real six
        (src / "demo" / "scripts").mkdir(parents=True)
        (src / "demo" / "SKILL.md").write_text("v1\n", encoding="utf-8")
        (src / "demo" / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
        (src / "demo" / "__pycache__").mkdir()
        (src / "demo" / "__pycache__" / "x.pyc").write_bytes(b"\x00")

        d = SK.plan(src / "demo", dst / "demo")
        check("missing target is all 'added'", len(d["added"]) == 2, d["added"])
        check("__pycache__ is skipped", all("__pycache__" not in a for a in d["added"]))

        SK.apply(src / "demo", dst / "demo", d, prune=True)
        check("files land in the target",
              (dst / "demo" / "SKILL.md").read_text(encoding="utf-8") == "v1\n")
        d = SK.plan(src / "demo", dst / "demo")
        check("after copy there is no drift",
              not (d["added"] or d["changed"] or d["stale"]), d)

        # changed content must be seen, not just new files
        (dst / "demo" / "SKILL.md").write_text("old\n", encoding="utf-8")
        d = SK.plan(src / "demo", dst / "demo")
        check("changed file is detected", d["changed"] == ["SKILL.md"], d["changed"])

        # stale file must be seen and pruned
        (dst / "demo" / "gone.md").write_text("x", encoding="utf-8")
        d = SK.plan(src / "demo", dst / "demo")
        check("stale file is detected", d["stale"] == ["gone.md"], d["stale"])
        SK.apply(src / "demo", dst / "demo", d, prune=True)
        check("stale file is pruned", not (dst / "demo" / "gone.md").exists())
        check("changed file is rewritten",
              (dst / "demo" / "SKILL.md").read_text(encoding="utf-8") == "v1\n")
        d = SK.plan(src / "demo", dst / "demo")
        check("clean after sync", not (d["added"] or d["changed"] or d["stale"]))

        # --no-prune keeps what the repo dropped
        (dst / "demo" / "keep.md").write_text("x", encoding="utf-8")
        d = SK.plan(src / "demo", dst / "demo")
        SK.apply(src / "demo", dst / "demo", d, prune=False)
        check("--no-prune keeps stale files", (dst / "demo" / "keep.md").exists())

        # the pre-push hook must be loud on failure and still let the push go
        hook = SK.hook_text()
        check("hook reports a failed sync", "skill sync FAILED" in hook)
        check("hook never blocks the push", hook.rstrip().endswith("exit 0"))
        check("hook does not swallow the tool's output", "2>&1" in hook
              and ">/dev/null 2>&1" not in hook.replace("command -v \"$PY\" >/dev/null 2>&1", ""))
        check("hook is marked so --install-hook can refresh it", SK.MARKER in hook)

        # the CLI must report drift with exit 1 and repair with 0
        repo_skills = SK.SRC
        if repo_skills.is_dir():
            code = SK.main(["--dest", str(dst), "--quiet"])
            check("first sync exits 0", code == 0, code)
            code = SK.main(["--dest", str(dst), "--check", "--quiet"])
            check("--check on a synced tree exits 0", code == 0, code)
            target = dst / sorted(p.name for p in repo_skills.iterdir() if p.is_dir())[0]
            extra = target / "zz_stale.md"
            extra.write_text("x", encoding="utf-8")
            code = SK.main(["--dest", str(dst), "--check", "--quiet"])
            check("--check reports drift with exit 1", code == 1, code)
            code = SK.main(["--dest", str(dst), "--quiet"])
            check("sync repairs the drift", code == 0)
            check("stale file gone after sync", not extra.exists())
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
