"""Offline gate on an adhesive deck: solvable, and is the brick thickness the gap?

    python scripts/adh_verify.py adh_ACM.nas --out _verify.json

Checks, all read from the exported file:

| check | why it fails in practice |
|---|---|
| `PSOLID` -> `MAT1` closure | ANSA creates the adhesive material while realising and leaves it out of the export |
| `CHEXA` present | a pass that silently built nothing still reports a success count |
| every `CHEXA` has 8 distinct nodes | a degenerate brick is a zero-volume element |
| `RBE3` present, no free grid | the spider ties the brick to the plates; a floating node is a singular DOF |
| brick thickness | the pattern follows the shell gap, so the measured value IS the adhesive thickness - report min/median/max, and flag zero-thickness bricks |

Thickness is measured as the shortest of the four node pairs that face each other
across the brick, which is the direction through the joint. `--min-thickness`
(default 0.01 mm) decides when a brick counts as collapsed.
"""

import argparse
import collections
import json
import math
import os
import sys

CARD = ("GRID", "CQUAD4", "CTRIA3", "CHEXA", "CTETRA", "RBE2", "RBE3",
        "PSHELL", "PSOLID", "MAT1")


def card_name(line):
    h = line[:8].strip()
    return (h.split(",")[0] if "," in h else h).upper()


def fields(line):
    body = line.rstrip("\r\n")
    if "," in body:
        return [f.strip() for f in body.split(",")]
    if len(body) > 8:
        return [body[i:i + 8].strip() for i in range(0, len(body), 8)]
    return body.split()


def card_fields(lines):
    out = fields(lines[0])
    for extra in lines[1:]:
        cont = fields(extra)
        out.extend(cont[1:] if cont and cont[0][:1] in "+*" else cont)
    return out


def read_deck(path):
    counts = collections.Counter()
    mats, solids, nodes, used = set(), {}, {}, set()
    bricks = []

    def flush(head, lines):
        if head == "MAT1":
            try:
                mats.add(int(lines[0][8:16]))
            except ValueError:
                pass
        elif head == "PSOLID":
            f = card_fields(lines)
            if len(f) > 2:
                solids[f[1]] = f[2]
        elif head == "GRID":
            f = card_fields(lines)
            try:
                nodes[int(f[1])] = (float(f[3]), float(f[4]), float(f[5]))
            except (IndexError, ValueError):
                pass
        elif head == "CHEXA":
            f = card_fields(lines)
            ids = []
            for x in f[3:11]:
                try:
                    ids.append(int(x))
                except ValueError:
                    pass
            used.update(ids)
            bricks.append(ids)
        elif head in ("CQUAD4", "CTRIA3"):
            for x in card_fields(lines)[3:7]:
                try:
                    used.add(int(x))
                except ValueError:
                    pass
        elif head in ("RBE3", "RBE2"):
            for x in card_fields(lines)[2:]:
                try:
                    used.add(int(x))
                except ValueError:
                    pass

    head, lines = "", []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if line[:1] in "+*" and head:
                lines.append(line)
                continue
            if head:
                flush(head, lines)
            h = card_name(line)
            if not h:
                head, lines = "", []
                continue
            counts[h] += 1
            head, lines = h, [line]
    if head:
        flush(head, lines)
    return counts, mats, solids, nodes, used, bricks


def brick_thickness(brick, nodes):
    """Shortest of the four across-the-brick pairs (n, n+4)."""
    pts = [nodes.get(n) for n in brick]
    if len(pts) != 8 or any(p is None for p in pts):
        return None
    return min(math.dist(pts[i], pts[i + 4]) for i in range(4))


def verify(path, min_thickness=0.01):
    counts, mats, solids, nodes, used, bricks = read_deck(path)
    mids = sorted({int(v) for v in solids.values() if v.isdigit()})
    missing = [m for m in mids if m not in mats]
    bad = [i for i, b in enumerate(bricks) if len(b) != 8 or len(set(b)) != 8]
    ts, collapsed = [], 0
    for b in bricks:
        t = brick_thickness(b, nodes)
        if t is None:
            continue
        ts.append(t)
        if t < min_thickness:
            collapsed += 1
    ts.sort()
    free = sorted(set(nodes) - used)
    report = {
        "deck": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "cards": {k: counts.get(k, 0) for k in CARD},
        "psolid": len(solids),
        "psolid_mids": mids,
        "psolid_missing_mat1": missing,
        "chexa_degenerate": len(bad),
        "GRID_free": len(free),
        "bricks_measured": len(ts),
        "thickness_mm": None if not ts else {
            "min": round(ts[0], 4), "p10": round(ts[len(ts) // 10], 4),
            "median": round(ts[len(ts) // 2], 4),
            "p90": round(ts[len(ts) * 9 // 10], 4), "max": round(ts[-1], 4)},
        "bricks_collapsed": collapsed,
        "gates": {},
    }
    g = report["gates"]
    g["psolid_material_closure"] = not missing
    g["has_solid_elements"] = len(bricks) > 0
    g["chexa_well_formed"] = not bad
    g["no_free_grid"] = not free
    g["has_spider"] = counts.get("RBE3", 0) + counts.get("RBE2", 0) > 0
    g["thickness_not_collapsed"] = collapsed == 0
    blocking = ("psolid_material_closure", "has_solid_elements", "chexa_well_formed",
                "no_free_grid")
    report["ok"] = all(g[k] for k in blocking)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--out", default="")
    ap.add_argument("--min-thickness", type=float, default=0.01)
    a = ap.parse_args(argv)
    if not os.path.isfile(a.deck):
        print("no such deck: %s" % a.deck, file=sys.stderr)
        return 2
    report = verify(a.deck, a.min_thickness)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: report[k] for k in
                      ("cards", "psolid_missing_mat1", "chexa_degenerate", "GRID_free",
                       "thickness_mm", "bricks_collapsed", "gates", "ok")},
                     ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
