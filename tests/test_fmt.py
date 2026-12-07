"""Offline tests for the result formatter - no ANSA, no licence.

`_fmt()` is the only thing the caller ever reads, so the rules it encodes are
contract, not cosmetics: a note must not vanish, "census failed" must not read
like "nothing changed", and a refusal must not claim the model was touched.

Regression this locks down: `ansa_get_entity_values` was rewritten to answer
"not found" instead of raising, and the generated script ended with an `if`, so
the template's trailing-expression rule returned nothing - the tool answered
`ok` with an empty result. The last check asserts that every script this repo
generates for that tool ends in an expression.

    python tests/test_fmt.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


def main():
    print("ansa_mcp_server._fmt")

    ok = {"ok": True, "status": "OK", "elapsed": "0.02", "operation_id": "op_x",
          "mutating": False, "result": '{"a": 1}', "delta": {}}
    text = S._fmt(ok)
    check("success head keeps the op id", "op `op_x`" in text, text)
    check("read-only call says the model was not tracked",
          "model=not tracked" in text, text)
    check("no note, no note line", "> " not in text, text)

    noted = dict(ok, note="ANSA was not connected; this call started a fresh "
                          "gui instance on port 1 - the model is EMPTY")
    check("note is rendered", "> ANSA was not connected" in S._fmt(noted))

    failed = {"ok": False, "status": "OK", "mutating": True, "measured": True,
              "delta": {}, "error": "boom", "operation_id": "op_y",
              "note": "no elements were created"}
    text = S._fmt(failed)
    check("failure keeps the traceback block", "**ANSA script raised an error**" in text)
    check("failure still shows the note", "> no elements were created" in text)

    unknown = {"ok": False, "status": "TRANSPORT_FAILED", "mutating": True,
               "error": "pid 42 is gone", "operation_id": "op_z"}
    text = S._fmt(unknown)
    check("transport failure is retryable-as-is", "retryable as-is" in text)
    check("transport failure does not claim a model change",
          "may already" not in text, text)

    census = {"ok": True, "status": "OK", "mutating": True, "measured": True,
              "delta": None, "result": "{}", "operation_id": "op_n"}
    text = S._fmt(census)
    check("failed census is not printed as 'unchanged'",
          "unchanged" not in text and "could not measure" not in text, text)
    check("failed census is reported as unknown",
          "not measured" in text or "failed" in text, text)

    # The formatter itself must not choke on a minimal dict.
    check("minimal result does not raise", isinstance(S._fmt({"ok": False}), str))

    # get_entity_values: its script must end in an expression or the reply is
    # empty. Build the same source the tool builds, by calling it against a
    # session whose run() only inspects the code.
    captured = {}

    class _NoSession:
        def run(self, code, **kw):
            captured["code"] = code
            return {"ok": True, "status": "OK", "mutating": False,
                    "result": "{}", "elapsed": "0"}

    real = S.SESSION
    S.SESSION = _NoSession()
    try:
        S.ansa_get_entity_values("PSHELL", 7, "T,MID1")
    finally:
        S.SESSION = real
    code = captured.get("code", "")
    body = [ln for ln in code.strip().splitlines() if ln.strip()]
    check("get_entity_values script ends in an expression",
          bool(body) and not body[-1].strip().startswith(("if ", "for ", "else:")),
          body[-1] if body else "<empty>")
    check("get_entity_values answers 'found' instead of raising",
          "found" in code and "raise ValueError" not in code, code[:120])

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
