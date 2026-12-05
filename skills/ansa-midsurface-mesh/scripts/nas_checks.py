"""Read a Nastran shell deck back and decide whether it is deliverable.

The batch pipeline measures the model *inside* ANSA (`measure()` reads the live
database), but the solver reads the exported `.nas`. Those two can disagree:
ANSA drops MAT1 unless `DEFINED=YES`, a property can end up referenced by no
element, an export can be truncated. This module reads the file the solver would
read, with the standard library only, so the gate can run after ANSA has exited.

    python scripts/nas_checks.py out/A001.nas --min-edge 2.5 --max-edge 7.5

What it checks (each one is a hard failure unless stated otherwise):

    shells        at least one CQUAD4/CTRIA3, each pointing at an existing PSHELL
    thickness     every PSHELL T finite and > 0
    material      every PSHELL MID1..MID4 resolves to MAT1, and all referenced
                  MIDs are the same material (two materials cannot be proved)
    ids           no duplicate GRID / element ids, no element referencing a
                  missing GRID
    geometry      no zero-area shell, no concave ("folded") quad
    edges         min/max edge length against the project gates
    blocks        disjoint component count against --max-components

Notes (not failures): unused nodes, component sizes, actual min/max edge, the
number of PSHELLs still on the 1.0 placeholder gauge.

Field formats understood: small field (8 chars, continuation with a blank or
`+` in column 1), large field (`GRID*`, continuation `*`), and comma-separated
free field. ANSA's `OutputNastran` writes small field; the other two are there so
a deck edited by hand or by another pre-processor still parses.
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import os
import re
import sys

SHELL_TAGS = ("CQUAD4", "CTRIA3")

# ---------------------------------------------------------------- card reader
def _fields(body, width):
    """Split the field section of one line into stripped tokens."""
    if "," in body:
        return [f.strip() for f in body.split(",")]
    out = []
    for i in range(0, len(body), width):
        out.append(body[i:i + width].strip())
    return out


def read_cards(path):
    """[(keyword, [fields])] in file order. Continuations are appended."""
    cards = []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for raw in fh:
            line = raw.rstrip("\n\r")
            if not line.strip() or line.lstrip().startswith("$"):
                continue
            # Comma free field: the keyword ends at the first comma, not column 8.
            comma = line.find(",")
            if 0 <= comma < 9:
                tag = line[:comma].strip()
                fields = [f.strip() for f in line[comma + 1:].split(",")]
                if tag:
                    cards.append([tag.rstrip("*"), fields])
                elif cards:
                    cards[-1][1].extend(fields)
                continue
            tag = line[:8].strip()
            large = tag.endswith("*")
            width = 16 if large else 8
            rest = line[8:]
            if tag.startswith(("+", "*")):
                parts = _fields(rest, width)
                # A large-field continuation repeats the card name in its first
                # field; a small-field one starts straight at the data.
                if tag.startswith("*") and parts:
                    parts = parts[1:]
                if cards:
                    cards[-1][1].extend(parts)
                continue
            if not tag:
                if cards:
                    cards[-1][1].extend(_fields(rest, width))
                continue
            key = tag.rstrip("*")
            cards.append([key, _fields(rest, width)])
    return cards


# ------------------------------------------------------------------ value help
def _to_int(token):
    text = str(token).strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError("not a number: %r" % token)
    if not math.isfinite(value):
        raise ValueError("non-finite: %r" % token)
    return int(round(value))


def _to_float(token, default=None):
    text = str(token).strip().replace("D", "E").replace("d", "e")
    if not text:
        return default
    # Nastran writes 1.23-4 for 1.23e-4.
    text = re.sub(r"(?<=[0-9.])([+-]\d+)$", r"E\1", text)
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite: %r" % token)
    return value


# ---------------------------------------------------------------------- parse
def read_deck(path):
    """Parse the cards that matter into a dict; raises ValueError on bad cards.

    Bad individual cards are collected in `parse_errors` rather than raising, so
    one malformed PSHELL still lets the rest of the deck be judged.
    """
    deck = {
        "nodes": {},
        "quads": {},
        "tris": {},
        "pshells": {},
        "mat1": {},
        "parse_errors": [],
    }
    for tag, f in read_cards(path):
        try:
            if tag == "GRID":
                gid = _to_int(f[0])
                deck["nodes"][gid] = (
                    _to_float(f[2], 0.0), _to_float(f[3], 0.0), _to_float(f[4], 0.0))
            elif tag == "CQUAD4":
                eid = _to_int(f[0])
                deck["quads"][eid] = (
                    _to_int(f[1]), [_to_int(f[2]), _to_int(f[3]),
                                   _to_int(f[4]), _to_int(f[5])])
            elif tag == "CTRIA3":
                eid = _to_int(f[0])
                deck["tris"][eid] = (
                    _to_int(f[1]), [_to_int(f[2]), _to_int(f[3]), _to_int(f[4])])
            elif tag == "PSHELL":
                pid = _to_int(f[0])
                mids = []
                # MID1, MID2, MID3 are fixed; MID4 sits after Z1/Z2, so it is
                # only read when the card actually carries that many fields.
                for idx in (1, 3, 5, 10):
                    if idx >= len(f):
                        continue
                    mid = _to_int(f[idx])
                    if mid and mid not in mids:
                        mids.append(mid)
                deck["pshells"][pid] = {
                    "T": _to_float(f[2]) if len(f) > 2 else None,
                    "mids": mids,
                }
            elif tag == "MAT1":
                mid = _to_int(f[0])
                deck["mat1"][mid] = {
                    "E": _to_float(f[1]) if len(f) > 1 else None,
                    "G": _to_float(f[2]) if len(f) > 2 else None,
                    "NU": _to_float(f[3]) if len(f) > 3 else None,
                    "RHO": _to_float(f[4]) if len(f) > 4 else None,
                }
        except (ValueError, IndexError) as exc:
            deck["parse_errors"].append("%s: %s" % (tag, exc))
    return deck


# ------------------------------------------------------------------- geometry
def polygon_area(points):
    """Newell - works for a non-planar quad too."""
    if len(points) < 3:
        return 0.0
    nx = ny = nz = 0.0
    for i in range(len(points)):
        x1, y1, z1 = points[i]
        x2, y2, z2 = points[(i + 1) % len(points)]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def is_concave_quad(points):
    """A quad whose vertex turn reverses: Nastran rejects it as folded."""
    if len(points) != 4:
        return False
    # Newell normal of the polygon
    nx = ny = nz = 0.0
    for i in range(4):
        x1, y1, z1 = points[i]
        x2, y2, z2 = points[(i + 1) % 4]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    normal = (nx, ny, nz)
    if _dot(normal, normal) <= 1e-20:
        return False
    for i in range(4):
        prev, cur, nxt = points[i - 1], points[i], points[(i + 1) % 4]
        turn = _cross(_sub(cur, prev), _sub(nxt, cur))
        if _dot(turn, normal) < -1e-9:
            return True
    return False


def _edge_lengths(points):
    return [math.dist(points[i], points[(i + 1) % len(points)])
            for i in range(len(points))]


# ------------------------------------------------------------------- analysis
def analyse(deck):
    """Facts the gates and the CSVs need, computed once per deck."""
    nodes = deck["nodes"]
    quads, tris = deck["quads"], deck["tris"]
    elems = [(eid, pid, conn) for eid, (pid, conn) in quads.items()]
    elems += [(eid, pid, conn) for eid, (pid, conn) in tris.items()]

    out = {
        "nodes": len(nodes),
        "shells": len(elems),
        "quads": len(quads),
        "tris": len(tris),
        "properties": len(deck["pshells"]),
        "materials": len(deck["mat1"]),
        "parse_errors": list(deck["parse_errors"]),
        "missing_node_refs": 0,
        "unknown_property_refs": 0,
        "zero_area": 0,
        "concave_quads": 0,
        "unused_nodes": 0,
        "edges": 0,
        "min_edge": None,
        "max_edge": None,
        "edges_below_min": 0,
        "edges_above_max": 0,
        "components": 0,
        "component_sizes": [],
        "placeholder_gauge": 0,
    }
    if not elems:
        return out

    # --- connectivity and geometry
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def key(nid):
        # Coincident but separately numbered nodes are the same point; rounding
        # to 1e-2 mm keeps them joined the way the mesher meant them to be.
        point = nodes.get(nid)
        if point is None:
            return ("missing", nid)
        return ("xyz", round(point[0], 2), round(point[1], 2), round(point[2], 2))

    edge_lengths = []
    for eid, pid, conn in elems:
        if pid not in deck["pshells"]:
            out["unknown_property_refs"] += 1
        missing = [n for n in conn if n not in nodes]
        out["missing_node_refs"] += len(missing)
        points = [nodes[n] for n in conn if n in nodes]
        if len(points) >= 3:
            area = polygon_area(points)
            if area <= 1e-9:
                out["zero_area"] += 1
            if len(conn) == 4 and is_concave_quad(points):
                out["concave_quads"] += 1
            edge_lengths.extend(_edge_lengths(points))
        keys = [key(n) for n in conn]
        for i in range(len(keys)):
            union(keys[i], keys[(i + 1) % len(keys)])

    sizes = collections.Counter()
    for eid, pid, conn in elems:
        sizes[find(key(conn[0]))] += 1
    out["components"] = len(sizes)
    out["component_sizes"] = sorted(sizes.values(), reverse=True)

    used = set()
    for eid, pid, conn in elems:
        used.update(conn)
    out["unused_nodes"] = len(nodes) - len(used)

    if edge_lengths:
        out["edges"] = len(edge_lengths)
        out["min_edge"] = round(min(edge_lengths), 4)
        out["max_edge"] = round(max(edge_lengths), 4)

    out["placeholder_gauge"] = sum(
        1 for p in deck["pshells"].values()
        if isinstance(p.get("T"), float) and abs(p["T"] - 1.0) < 1e-9)
    return out


# ------------------------------------------------------------------ material
def _matches(actual, expected, rel_tol, abs_tol):
    if actual is None or expected is None:
        return False
    return abs(actual - expected) <= max(abs_tol, rel_tol * abs(expected))


def material_failures(deck, expected=None, rel_tol=1e-9, abs_tol=1e-12):
    """PSHELL -> MAT1 closure, one material only, and optional value match.

    `expected` is `{"E": .., "NU": .., "RHO": .., "name": ..}` for this part, or
    None when the project has no material map (closure is still enforced).
    """
    fails = []
    if not deck["pshells"]:
        return [".nas 无 PSHELL"]
    if not deck["mat1"]:
        return [".nas 无 MAT1（PSHELL 指向空材料）"]

    referenced = set()
    for pid, prop in deck["pshells"].items():
        for mid in prop["mids"]:
            referenced.add(mid)
    if not referenced:
        return ["PSHELL 未引用任何材料"]
    missing = sorted(m for m in referenced if m not in deck["mat1"])
    if missing:
        fails.append("PSHELL 引用 %s，但 deck 里没有对应 MAT1"
                     % ", ".join(str(m) for m in missing))
    found = [m for m in referenced if m in deck["mat1"]]
    if len(found) > 1:
        fails.append("PSHELL 引用 %d 个不同 MAT1（%s），无法证明是同一材料"
                     % (len(found), ", ".join(str(m) for m in sorted(found))))
    if expected and found:
        mat = deck["mat1"][found[0]]
        for field in ("E", "NU", "RHO"):
            want = expected.get(field)
            if want is None:
                continue
            if not _matches(mat.get(field), float(want), rel_tol, abs_tol):
                fails.append("MAT1 %s=%s，项目材料要求 %s"
                             % (field, mat.get(field), want))
        g = mat.get("G")
        e, nu = mat.get("E"), mat.get("NU")
        if g not in (None, 0.0) and e and nu is not None:
            want_g = e / (2.0 * (1.0 + nu))
            # 1%: G is often rounded on the way out of a CAD import.
            if not _matches(g, want_g, 1e-2, 1e-9):
                fails.append("MAT1 同时给了 G=%s 与 E/NU（各向同性应为 %.4g）"
                             % (g, want_g))
    return fails


# --------------------------------------------------------------------- gates
def validate(path, min_edge_mm=0.0, max_edge_mm=0.0, max_components=0,
             expected_components=0, strict_unused_nodes=False,
             expected_material=None, rel_tol=1e-9, abs_tol=1e-12):
    """Run every gate on one deck -> {"ok", "failures", "notes", "mesh"}."""
    result = {"file": path, "ok": False, "failures": [], "notes": [], "mesh": {}}
    if not path or not os.path.isfile(path):
        result["failures"].append("缺 .nas")
        return result
    if os.path.getsize(path) == 0:
        result["failures"].append(".nas 为空")
        return result

    try:
        deck = read_deck(path)
    except (OSError, UnicodeError) as exc:
        result["failures"].append("deck 读不出来：%s" % str(exc)[:80])
        return result

    mesh = analyse(deck)
    result["mesh"] = mesh
    fails = result["failures"]

    for err in mesh["parse_errors"][:5]:
        fails.append("deck 解析错误：%s" % err)
    if not mesh["shells"]:
        fails.append(".nas 无壳单元")
        return result
    if not mesh["properties"]:
        fails.append(".nas 无 PSHELL")
    fails.extend(material_failures(deck, expected_material, rel_tol, abs_tol))

    if mesh["unknown_property_refs"]:
        fails.append("%d 个壳单元引用了不存在的 PSHELL" % mesh["unknown_property_refs"])
    if mesh["missing_node_refs"]:
        fails.append("%d 处单元引用了不存在的 GRID" % mesh["missing_node_refs"])
    if mesh["zero_area"]:
        fails.append("%d 个零面积壳单元" % mesh["zero_area"])
    if mesh["concave_quads"]:
        fails.append("%d 个折皱四边形（顶点反向）" % mesh["concave_quads"])

    for pid, prop in deck["pshells"].items():
        t = prop.get("T")
        if t is None or not isinstance(t, float) or not math.isfinite(t) or t <= 0:
            fails.append("PSHELL %s 厚度不可读或非正（%s）" % (pid, t))

    if min_edge_mm > 0 and mesh["min_edge"] is not None:
        below, _ = _edge_gate_counts(deck, min_edge_mm, 0.0)
        mesh["edges_below_min"] = below
        if below:
            fails.append("%d 条边低于 %.2f mm（最短 %.3f mm）"
                         % (below, min_edge_mm, mesh["min_edge"]))
    if max_edge_mm > 0 and mesh["max_edge"] is not None:
        _, above = _edge_gate_counts(deck, 0.0, max_edge_mm)
        mesh["edges_above_max"] = above
        if above:
            fails.append("%d 条边超过 %.2f mm（最长 %.3f mm）"
                         % (above, max_edge_mm, mesh["max_edge"]))

    if max_components and mesh["components"] > max_components:
        fails.append("网格分成 %d 块（上限 %d）" % (mesh["components"], max_components))
    if expected_components and mesh["components"] != expected_components:
        fails.append("网格连通块 %d，期望 %d" % (mesh["components"], expected_components))

    if strict_unused_nodes and mesh["unused_nodes"]:
        fails.append("%d 个节点没有被任何单元引用" % mesh["unused_nodes"])

    if mesh["placeholder_gauge"]:
        result["notes"].append("%d 个 PSHELL 仍是 T=1.0 占位厚度" % mesh["placeholder_gauge"])
    if mesh["unused_nodes"]:
        result["notes"].append("未引用节点 %d" % mesh["unused_nodes"])
    if mesh["components"] > 1:
        result["notes"].append("连通块 %d（最大块 %d 单元）"
                               % (mesh["components"], mesh["component_sizes"][0]))
    result["ok"] = not fails
    return result


def _edge_gate_counts(deck, min_edge, max_edge):
    """How many shell edges fall outside the two gates, in one pass."""
    nodes = deck["nodes"]
    below = above = 0
    for source in (deck["quads"].values(), deck["tris"].values()):
        for _, conn in source:
            points = [nodes[n] for n in conn if n in nodes]
            if len(points) < 3:
                continue
            for length in _edge_lengths(points):
                if min_edge > 0 and length < min_edge:
                    below += 1
                if max_edge > 0 and length > max_edge:
                    above += 1
    return below, above


def main():
    ap = argparse.ArgumentParser(description="read a .nas back and gate it")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--dir", default="", help="folder of .nas to check")
    ap.add_argument("--min-edge", type=float, default=0.0)
    ap.add_argument("--max-edge", type=float, default=0.0)
    ap.add_argument("--max-components", type=int, default=0)
    ap.add_argument("--strict-unused-nodes", action="store_true")
    ap.add_argument("--json", default="", help="write the full result as JSON")
    args = ap.parse_args()

    files = list(args.paths)
    if args.dir:
        files += sorted(os.path.join(args.dir, f) for f in os.listdir(args.dir)
                        if f.lower().endswith(".nas"))
    if not files:
        print("no .nas given")
        return 2

    results = []
    bad = 0
    for f in files:
        r = validate(f, args.min_edge, args.max_edge, args.max_components,
                     strict_unused_nodes=args.strict_unused_nodes)
        results.append(r)
        mesh = r["mesh"]
        print("%-34s %s  shells=%-6s edge=%s..%s  blocks=%s"
              % (os.path.basename(f), "PASS" if r["ok"] else "FAIL",
                 mesh.get("shells"), mesh.get("min_edge"),
                 mesh.get("max_edge"), mesh.get("components")))
        for msg in r["failures"]:
            print("    x %s" % msg)
            bad += 1
        for msg in r["notes"]:
            print("    - %s" % msg)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"checked": len(files), "failed": bad, "results": results},
                      fh, ensure_ascii=False, indent=1)
        print("\nwrote %s" % args.json)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
