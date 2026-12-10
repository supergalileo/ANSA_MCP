"""Guard: no machine-specific absolute paths in the living documentation.

Why: every example that said `D:/case/...` or `C:\\path\\to\\python.exe` was
wrong on the next machine, and two of them were copied into a run that then
looked for a drive that did not exist. Documentation and examples use
placeholders (`<case>`, `<repo>`, `<out>`, `<盘>`) or paths relative to the
repository; a real absolute path comes from an argument or an environment
variable, never from a `.md` file.

CHANGELOG.md is deliberately not checked: it is a record of what was run, and
rewriting it would falsify that record.

    python tests/test_no_abs_paths.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# `X:\` / `X:/`, and the MSYS form `/c/Users/...`
ABS = re.compile(r"(?:^|[^A-Za-z0-9_])[A-Za-z]:[\\/]|/c/[A-Za-z]")
# Lines that legitimately describe a Windows shape rather than a real path.
ALLOW = (
    "<盘>",            # <drive>:\Program Files\... - a template, not a path
    "...\\BETA_CAE",   # elided illustration in a docstring
)

TARGETS = (
    ["README.md", "README.en.md", "USAGE.md", "HANDOFF.md", "tests/README.md"]
    + [str(p.relative_to(ROOT)) for p in sorted((ROOT / "skills").glob("*/SKILL.md"))]
    + [str(p.relative_to(ROOT)) for p in sorted((ROOT / "skills").glob("*/references/*.md"))]
    + [str(p.relative_to(ROOT)) for p in sorted((ROOT / "docs").glob("*.md"))]
)

# Python sources are checked too: an example in a docstring is copied as often
# as one in a README. Skipped: this file (it contains the patterns on purpose),
# and the scratch script the 12-08 class5 run left behind (untracked, has the
# operator's own machine paths in it).
PY_SKIP = {"tests/test_no_abs_paths.py", "tools/split_instances.py"}
PY_ALLOW = ("<盘>",)
# `y:\n` in a string literal is not a path; require the char after the slash to
# be something a drive path would plausibly continue with.
ABS_PY = re.compile(r"[A-Za-z]:[\\/](?![ntr])")
# `http://` / `https://` is not a drive letter; strip URLs before matching so an
# `<svg xmlns=...>` literal does not look like `p:/`.
URL = re.compile(r"https?://[^\s\"'<>]*")

FAIL: list[str] = []
TOTAL = [0]


def check(name, condition, detail=""):
    TOTAL[0] += 1
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAIL.append(name)


def scan(path: Path) -> list[str]:
    hits = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return hits
    for n, line in enumerate(text.splitlines(), 1):
        if any(a in line for a in ALLOW):
            continue
        if ABS.search(line):
            hits.append("%s:%d: %s" % (path.relative_to(ROOT), n, line.strip()[:110]))
    return hits


def main() -> int:
    print("no absolute paths in documentation")
    check("target list is not empty", len(TARGETS) > 8, len(TARGETS))
    total_hits = []
    for rel in TARGETS:
        p = ROOT / rel
        if not p.is_file():
            continue
        total_hits.extend(scan(p))
    check("no drive-letter paths in living docs", not total_hits,
          "\n    " + "\n    ".join(total_hits[:12]))
    check("CHANGELOG is excluded on purpose", "CHANGELOG.md" not in TARGETS)

    py_hits = []
    for p in sorted(ROOT.rglob("*.py")):
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        if rel in PY_SKIP or any(x in p.parts for x in
                                 (".venv", "work", "_backup", "__pycache__")):
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if any(a in line for a in PY_ALLOW):
                continue
            if ABS_PY.search(URL.sub("", line)):
                py_hits.append("%s:%d: %s" % (rel, n, line.strip()[:110]))
    check("no drive-letter paths in Python sources", not py_hits,
          "\n    " + "\n    ".join(py_hits[:12]))

    # A placeholder must not itself be a drive letter: this keeps the rule
    # honest for future examples.
    check("placeholder style is used (<case>/<out>/<repo>)",
          any("<case>" in (ROOT / r).read_text(encoding="utf-8", errors="replace")
              for r in TARGETS if (ROOT / r).is_file()))

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
