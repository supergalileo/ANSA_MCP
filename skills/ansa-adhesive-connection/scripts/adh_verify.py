"""Offline gate on an adhesive deck: solvable, and is the brick thickness the gap?

    python scripts/adh_verify.py adh_bond.nas --out _verify.json \
        --map BIW_adh_bond.connections.csv

Checks, all read from the exported file:

| check | why it fails in practice |
|---|---|
| `PSOLID` -> `MAT1` closure | ANSA creates the adhesive material while realising and leaves it out of the export |
| solid elements present | a pass that silently built nothing still reports a success count |
| every solid has distinct nodes | a degenerate brick is a zero-volume element |
| `RBE3` present, no free grid | the spider ties the brick to the plates; a floating node is a singular DOF |
| brick thickness | the pattern follows the shell gap, so the measured value IS the adhesive thickness - report min/median/max, and flag zero-thickness bricks |
| `--map` round trip | the sidecar is the only thing that ties an element back to its bond; if it disagrees with the deck it is worse than nothing |

**`CPENTA` counts as a solid.** ANSA writes a brick whose two faces coincide as a
6-node wedge, so the deck's brick count is `CHEXA + CPENTA`. In the 553-part run
that is 4 168 + 2 313 - reading only CHEXA makes the deck look like it lost a
third of its bricks, and leaves every wedge outside the gates. A wedge is not a
defect: it has volume (median 24.8 mm3 there). What is checked instead is volume,
because the across-the-brick node-pair distance is 0 by construction on the edge
where the wedge closes.

Thickness is measured on bricks as the shortest of the four node pairs that face
each other across the brick, which is the direction through the joint.
`--min-thickness` (default 0.01 mm) decides when a brick counts as collapsed.
"""

import argparse
import collections
import csv
import json
import math
import os
import sys

CARD = ("GRID", "CQUAD4", "CTRIA3", "CHEXA", "CPENTA", "CTETRA", "RBE2", "RBE3",
        "PSHELL", "PSOLID", "MAT1")
SOLID_NODES = {"CHEXA": 8, "CPENTA": 6, "CTETRA": 4}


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
    sol = []                      # [(card, eid, [node ids])]
    hexa = []                     # node lists of the bricks, for thickness
    rigid = {"RBE3": set(), "RBE2": set()}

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
        elif head in SOLID_NODES:
            f = card_fields(lines)
            want = SOLID_NODES[head]
            ids = []
            for x in f[3:3 + want]:
                try:
                    ids.append(int(x))
                except ValueError:
                    pass
            used.update(ids)
            try:
                eid = int(f[1])
            except (IndexError, ValueError):
                eid = None
            sol.append((head, eid, ids))
            if head == "CHEXA":
                hexa.append(ids)
        elif head in ("CQUAD4", "CTRIA3"):
            for x in card_fields(lines)[3:7]:
                try:
                    used.add(int(x))
                except ValueError:
                    pass
        elif head in ("RBE3", "RBE2"):
            f = card_fields(lines)
            try:
                rigid[head].add(int(f[1]))
            except (IndexError, ValueError):
                pass
            for x in f[2:]:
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
    return counts, mats, solids, nodes, used, hexa, sol, rigid


def brick_thickness(brick, nodes):
    """Shortest of the four across-the-brick pairs (n, n+4)."""
    pts = [nodes.get(n) for n in brick]
    if len(pts) != 8 or any(p is None for p in pts):
        return None
    return min(math.dist(pts[i], pts[i + 4]) for i in range(4))


def _tet_volume(a, b, c, d):
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    w = [d[i] - a[i] for i in range(3)]
    return abs(u[0] * (v[1] * w[2] - v[2] * w[1])
               - u[1] * (v[0] * w[2] - v[2] * w[0])
               + u[2] * (v[0] * w[1] - v[1] * w[0])) / 6.0


HEXA_TETS = ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6),
             (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6))
PENTA_TETS = ((0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5))


def solid_volume(kind, ids, nodes):
    """Tetrahedron sum. The honest degeneracy test for a wedge, whose node-pair
    distance is 0 on the closing edge no matter how thick the bond is."""
    want = SOLID_NODES.get(kind)
    if want is None or len(ids) != want:
        return None
    pts = [nodes.get(n) for n in ids]
    if any(p is None for p in pts):
        return None
    tets = HEXA_TETS if kind == "CHEXA" else PENTA_TETS
    return sum(_tet_volume(*(pts[i] for i in t)) for t in tets)


def eid_ranges(ids):
    """`"12-15;20"` - sorted EIDs as inclusive ranges, `;` separated."""
    out, ids = [], sorted(int(i) for i in ids)
    if not ids:
        return ""
    start = prev = ids[0]
    for i in ids[1:]:
        if i == prev + 1:
            prev = i
            continue
        out.append("%d-%d" % (start, prev) if start != prev else "%d" % start)
        start = prev = i
    out.append("%d-%d" % (start, prev) if start != prev else "%d" % start)
    return ";".join(out)


def parse_eid_ranges(text):
    """Inverse of `eid_ranges`; tolerates a trailing `;` and stray blanks."""
    out = set()
    for chunk in (text or "").replace(",", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk[1:]:
            a, b = chunk.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(chunk))
    return out


def read_conn_map(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def map_gate(rows, solid_eids, rbe3_eids, rbe2_eids):
    """Does the sidecar describe exactly the elements the deck carries?"""
    seen, dup = {}, []
    got = {"brick": set(), "rbe3": set(), "rbe2": set()}
    for r in rows:
        for field, kind in (("brick_eids", "brick"), ("rbe3_eids", "rbe3"),
                            ("rbe2_eids", "rbe2")):
            ids = parse_eid_ranges(r.get(field))
            for eid in ids:
                if eid in seen and seen[eid] != r.get("conn_id"):
                    dup.append([eid, seen[eid], r.get("conn_id")])
                seen[eid] = r.get("conn_id")
            got[kind] |= ids
    out = {"rows": len(rows),
           "bricks_in_deck": len(solid_eids), "bricks_in_map": len(got["brick"]),
           "bricks_only_in_deck": len(solid_eids - got["brick"]),
           "bricks_only_in_map": len(got["brick"] - solid_eids),
           "rbe3_only_in_deck": len(rbe3_eids - got["rbe3"]),
           "rbe3_only_in_map": len(got["rbe3"] - rbe3_eids),
           "rbe2_only_in_deck": len(rbe2_eids - got["rbe2"]),
           "rbe2_only_in_map": len(got["rbe2"] - rbe2_eids),
           "shared_eids": len(dup), "shared_sample": dup[:5],
           "orphan_bricks_sample": sorted(solid_eids - got["brick"])[:5]}
    out["match"] = not any(out[k] for k in
                           ("bricks_only_in_deck", "bricks_only_in_map",
                            "rbe3_only_in_deck", "rbe3_only_in_map",
                            "rbe2_only_in_deck", "rbe2_only_in_map", "shared_eids"))
    return out


def verify(path, min_thickness=0.01, conn_map=""):
    (counts, mats, solids, nodes, used, hexa, sol, rigid) = read_deck(path)
    mids = sorted({int(v) for v in solids.values() if v.isdigit()})
    missing = [m for m in mids if m not in mats]
    bad = [eid for kind, eid, ids in sol
           if len(ids) != SOLID_NODES[kind] or len(set(ids)) != len(ids)]
    bad_hexa = [eid for kind, eid, ids in sol
                if kind == "CHEXA" and (len(ids) != 8 or len(set(ids)) != 8)]
    ts, collapsed = [], 0
    for b in hexa:
        t = brick_thickness(b, nodes)
        if t is None:
            continue
        ts.append(t)
        if t < min_thickness:
            collapsed += 1
    ts.sort()
    vols, zero_vol = [], 0
    for kind, _eid, ids in sol:
        v = solid_volume(kind, ids, nodes)
        if v is None:
            continue
        vols.append(v)
        if v < 1e-6:
            zero_vol += 1
    vols.sort()
    free = sorted(set(nodes) - used)
    report = {
        "deck": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "cards": {k: counts.get(k, 0) for k in CARD},
        "psolid": len(solids),
        "psolid_mids": mids,
        "psolid_missing_mat1": missing,
        "solids_total": len(sol),
        "chexa_degenerate": len(bad_hexa),
        "solid_degenerate": len(bad),
        "GRID_free": len(free),
        "bricks_measured": len(ts),
        "thickness_mm": None if not ts else {
            "min": round(ts[0], 4), "p10": round(ts[len(ts) // 10], 4),
            "median": round(ts[len(ts) // 2], 4),
            "p90": round(ts[len(ts) * 9 // 10], 4), "max": round(ts[-1], 4)},
        "bricks_collapsed": collapsed,
        "solid_volume_mm3": None if not vols else {
            "min": round(vols[0], 6), "median": round(vols[len(vols) // 2], 4),
            "max": round(vols[-1], 4)},
        "zero_volume_solids": zero_vol,
        "gates": {},
    }
    g = report["gates"]
    g["psolid_material_closure"] = not missing
    g["has_solid_elements"] = len(sol) > 0
    g["solids_well_formed"] = not bad
    g["chexa_well_formed"] = not bad_hexa      # kept for older reports
    g["no_zero_volume"] = zero_vol == 0
    g["no_free_grid"] = not free
    g["has_spider"] = counts.get("RBE3", 0) + counts.get("RBE2", 0) > 0
    g["thickness_not_collapsed"] = collapsed == 0
    blocking = ("psolid_material_closure", "has_solid_elements", "solids_well_formed",
                "no_zero_volume", "no_free_grid")
    if conn_map:
        solid_eids = {eid for _k, eid, _i in sol if eid is not None}
        report["conn_map"] = map_gate(read_conn_map(conn_map), solid_eids,
                                      rigid["RBE3"], rigid["RBE2"])
        g["map_matches_deck"] = report["conn_map"]["match"]
        blocking = blocking + ("map_matches_deck",)
    report["ok"] = all(g[k] for k in blocking)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--out", default="")
    ap.add_argument("--map", default="", help="connections.csv sidecar to cross-check")
    ap.add_argument("--min-thickness", type=float, default=0.01)
    a = ap.parse_args(argv)
    if not os.path.isfile(a.deck):
        print("no such deck: %s" % a.deck, file=sys.stderr)
        return 2
    if a.map and not os.path.isfile(a.map):
        print("no such map: %s" % a.map, file=sys.stderr)
        return 2
    report = verify(a.deck, a.min_thickness, conn_map=a.map)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: report[k] for k in
                      ("cards", "solids_total", "psolid_missing_mat1",
                       "chexa_degenerate", "solid_degenerate", "zero_volume_solids",
                       "GRID_free", "thickness_mm", "bricks_collapsed",
                       "conn_map", "gates", "ok")},
                     ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
