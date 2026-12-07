"""Offline tests for `tools/check_shadowing.py`.

The whole point of that tool is to catch the `mesh = gate.get("mesh")` class of
bug - a function rebinding a module it already read - which cost 22 parts on
2026-12-05 and looked like a geometry problem. These tests feed it both shapes:
the real bug (read before first assignment) must be reported, the legal one
(assign then read) must not.

    python tests/test_shadowing_check.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "check_shadowing.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + name)
    else:
        FAIL += 1
        print("  FAIL " + name + (("  -- " + detail) if detail else ""))


def load_tool():
    spec = importlib.util.spec_from_file_location("check_shadowing_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def hits_for(mod, source):
    import ast
    tree = ast.parse(textwrap.dedent(source))
    return mod.check_tree(tree, "<string>")


def test_real_bug_is_caught():
    """The 2026-12-05 shape: read `mesh.Mesh` first, assign `mesh` later."""
    mod = load_tool()
    src = """
        def run(params):
            _s = mesh.Mesh()
            _s.mesh()
            gate = params.get("gate") or {}
            mesh = gate.get("mesh")
            return mesh
    """
    found = hits_for(mod, src)
    check("reports the process_part shape", len(found) == 1, str(found))
    if found:
        h = found[0]
        check("names the variable", h["name"] == "mesh", str(h))
        check("names the function", h["function"] == "run", str(h))
        check("points at the read line", h["line"] == 3, str(h["line"]))
        check("explains UnboundLocalError",
              "UnboundLocalError" in h["reason"], h["reason"])


def test_assign_then_read_is_legal():
    """`deck = _EXT_TO_DECK.get(ext)` then `use(deck)` is fine - no report."""
    mod = load_tool()
    src = """
        deck = {"stp": "InputStep"}

        def route(ext):
            deck = deck.get(ext)
            return deck
    """
    # The module-level `deck` is not an ANSA module here; seed the injection set
    # via a module-level import of a same-named module instead.
    src = """
        import base

        def route(ext):
            name = base.CollectEntities(None, None, "GRID")
            return name

        def assign_then_read(values):
            base = values.get("base")
            return base
    """
    found = hits_for(mod, src)
    check("assign-then-read is not reported", found == [], str(found))


def test_parameters_are_not_shadowing():
    mod = load_tool()
    src = """
        import mesh

        def build(mesh, count):
            return mesh + count
    """
    check("parameter named like a module is fine", hits_for(mod, src) == [])


def test_global_declaration_is_intentional():
    mod = load_tool()
    src = """
        import base

        def reset():
            global base
            base = None
            return base
    """
    check("`global base` is honoured", hits_for(mod, src) == [])


def test_local_variable_of_other_name_is_ignored():
    mod = load_tool()
    src = """
        import base

        def tidy():
            parts = base.CollectEntities(None, None, "GRID")
            parts = [p for p in parts]
            return parts
    """
    check("non-module names are ignored", hits_for(mod, src) == [])


def test_assignment_only_is_not_a_bug():
    mod = load_tool()
    src = """
        import session

        def cache():
            session = {"a": 1}
            return session
    """
    check("assign-only (never read) is not reported", hits_for(mod, src) == [])


def test_nested_function_scopes():
    """A nested def has its own scope; the outer function must stay clean."""
    mod = load_tool()
    src = """
        import mesh

        def outer(mesh_obj):
            def inner():
                mesh = 1          # local to `inner`, never read before
                return mesh
            return mesh.Mesh(mesh_obj)
    """
    found = hits_for(mod, src)
    check("nested binding does not infect the outer scope", found == [], str(found))


def test_repository_is_clean():
    """The real repository must have zero hits - this is the regression gate."""
    mod = load_tool()
    hits = []
    parsed = 0
    import ast
    for path in mod.iter_py([str(ROOT)]):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
        except (SyntaxError, UnicodeDecodeError):
            continue
        parsed += 1
        hits.extend(mod.check_tree(tree, path))
    check("parsed a realistic number of files", parsed > 30, str(parsed))
    check("repository has no shadowing hits", hits == [],
          "\n".join(h["file"] + ":" + str(h["line"]) + " " + h["reason"] for h in hits[:5]))


def main():
    try:
        test_real_bug_is_caught()
        test_assign_then_read_is_legal()
        test_parameters_are_not_shadowing()
        test_global_declaration_is_intentional()
        test_local_variable_of_other_name_is_ignored()
        test_assignment_only_is_not_a_bug()
        test_nested_function_scopes()
        test_repository_is_clean()
    except Exception as exc:  # noqa: BLE001
        global FAIL
        print("  FAIL unexpected: %r" % (exc,))
        FAIL += 1
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
