"""Static check: a function must not rebind a module name it also reads.

On 2026-12-05 `process_part.py` shipped `mesh = gate.get("mesh")` inside `run()`.
Python decides at compile time that `mesh` is local to that function, so every
earlier `mesh.Mesh(...)` became `UnboundLocalError` - on all 22 parts, each one
"cleanly" failing after 0.7-5 s, which reads exactly like "this geometry cannot be
meshed". Nothing in the test suite could see it: the function was never imported
in a context where `mesh` was needed.

pyflakes does not catch it (it needs to know which names are modules), pylint's
W0621 does but pulls a full lint stack. This is 120 lines and no dependencies:
for every function scope, if a name is *assigned* and also *read*, and that name
is either imported at module level or injected by ANSA, report it.

    python tools/check_shadowing.py            # whole repo, exit 1 on any hit
    python tools/check_shadowing.py --json     # machine readable
    python tools/check_shadowing.py path1 path2

The check is deliberately conservative in one direction only: a name that is
assigned and never read is not reported (harmless), and `global name` /
`nonlocal name` are honoured (that is an intentional rebind, not shadowing).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys

# Modules ANSA injects into the exec() namespace. They are never imported, so the
# module-level import scan below cannot see them.
ANSA_MODULES = {
    "base", "mesh", "batchmesh", "connections", "connection", "session",
    "constants", "deck", "ansa", "compose", "draw", "graphics", "printout",
    "simulation", "utils",
}

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "build", "dist",
             "node_modules", "_driver", "_archive", ".workbuddy"}


def _bound_names(node, out):
    """Names assigned anywhere directly in this node's body (no nested funcs).

    Walks every statement except nested `def` / `class` bodies, because those
    form their own scope and get their own check.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            out.add(child.id)
        elif isinstance(child, (ast.Import, ast.ImportFrom)):
            for alias in child.names:
                out.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(child, ast.ExceptHandler) and child.name:
            out.add(child.name)
        elif isinstance(child, ast.arg):
            out.add(child.arg)
        elif isinstance(child, (ast.Global, ast.Nonlocal)):
            out.update(child.names)
        _bound_names(child, out)
    return out


def _first_store_line(node):
    """Line of the first assignment in this scope, per name."""
    first = {}

    def walk(n):
        for child in ast.iter_child_nodes(n):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                if child.id not in first or child.lineno < first[child.id]:
                    first[child.id] = child.lineno
            walk(child)

    walk(node)
    return first


def _declared_global(node):
    """`global x` / `nonlocal x` inside this function body (not nested ones)."""
    names = set()
    for child in ast.walk(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and child is not node:
            continue
        if isinstance(child, (ast.Global, ast.Nonlocal)):
            names.update(child.names)
    return names


def _loads(node):
    """(name, lineno) for every read in this scope, nested scopes excluded."""
    found = []

    def walk(n):
        for child in ast.iter_child_nodes(n):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                found.append((child.id, child.lineno))
            walk(child)

    walk(node)
    return found


def module_scope_names(tree):
    """Names the module itself provides: imports plus the ANSA injection set."""
    names = set(ANSA_MODULES)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
    return names


def check_tree(tree, path):
    """Return one dict per shadowing hit.

    The bug is *read before the first assignment of a module name*: Python has
    already decided the name is local, so that read is an UnboundLocalError.
    `deck = _EXT_TO_DECK.get(ext)` followed by `use(deck)` is legal and must not
    be reported - that ordering rule is what keeps this check usable.
    """
    outer = module_scope_names(tree)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        params = {a.arg for a in node.args.args}
        params |= {a.arg for a in node.args.kwonlyargs}
        for extra in (node.args.vararg, node.args.kwarg):
            if extra is not None:
                params.add(extra.arg)
        local = _bound_names(node, set()) - _declared_global(node) - params
        first_store = _first_store_line(node)
        seen = set()
        for name, lineno in sorted(_loads(node), key=lambda pair: pair[1]):
            if name not in local or name not in outer or name in seen:
                continue
            store_at = first_store.get(name)
            if store_at is None or lineno <= store_at:
                seen.add(name)
                hits.append({
                    "file": path,
                    "line": lineno,
                    "function": node.name,
                    "name": name,
                    "reason": "`%s` is read at line %d but first assigned at line %s "
                              "in %s(); Python makes it local, so the read raises "
                              "UnboundLocalError"
                              % (name, lineno, store_at, node.name),
                })
    return hits


def iter_py(paths):
    for root_path in paths:
        if os.path.isfile(root_path):
            if root_path.endswith(".py"):
                yield root_path
            continue
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in sorted(filenames):
                if fn.endswith(".py"):
                    yield os.path.join(dirpath, fn)


def default_paths():
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(here)
    out = [repo]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*", help="files or folders (default: this repo)")
    ap.add_argument("--json", action="store_true", help="print a JSON array")
    args = ap.parse_args()

    paths = args.paths or default_paths()
    hits, parsed = [], 0
    for path in iter_py(paths):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
        except (SyntaxError, UnicodeDecodeError) as exc:
            hits.append({"file": path, "line": 0, "function": "", "name": "",
                         "reason": "cannot parse: %s" % exc})
            continue
        parsed += 1
        hits.extend(check_tree(tree, path))

    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1))
    else:
        for h in hits:
            print("%s:%s: %s" % (h["file"], h["line"], h["reason"]))
        print("%d file(s) parsed, %d hit(s)" % (parsed, len(hits)))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
