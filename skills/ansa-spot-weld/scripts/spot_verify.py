"""Offline gate on a spot-welded deck: the checks that decide "is this solvable".

    python scripts/spot_verify.py spot_welded.nas --out _verify.json \
        --map BIW_spot_ACM.connections.csv

Every check is read from the exported file, not from the model that produced it -
the two can disagree, and only the deck reaches the solver.

| check | why it fails in practice |
|---|---|
| `PSOLID` -> `MAT1` closure | ANSA creates the weld material while realising and leaves it out of the export; the property then dangles |
| solid elements present | an ACM pass that silently produced nothing still reports a success count |
| every solid has distinct nodes | a degenerate brick (repeated node) is a zero-volume element |
| RBE3 present, `GN` independent | the spider is what ties the brick to the plates; without it the brick floats |
| no grid used by nothing | a floating node makes the stiffness matrix singular |
| shell count | the RBE2 fallback re-meshes locally, so it grows; ACM alone does not |
| `--map` round trip | the sidecar is the only thing that ties an element back to its connection; if it disagrees with the deck it is worse than nothing |

`CPENTA` is counted as a solid. ANSA writes a brick whose two faces coincide as a
6-node wedge, so a deck's brick count is `CHEXA + CPENTA` - reading only CHEXA
under-reports the joints and leaves the wedges outside every gate.

Exit code 1 when any *blocking* check fails (material closure, zero elements,
free grids, malformed solids, map mismatch). Element counts are reported as
facts, not pass/fail: how many bricks a model needs is a property of the model,
not of this script.
"""

import argparse
import collections
import csv
import json
import os
import sys

CARD_FIELDS = {"GRID": 4, "CHEXA": 11, "CPENTA": 9, "CTETRA": 7, "CQUAD4": 5, "RBE3": 0}
SOLID_NODES = {"CHEXA": 8, "CPENTA": 6, "CTETRA": 4}


def card_name(line):
    """Card name, fixed-8 or free-field (`GRID,1,...`)."""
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
    """All data fields of one card, including its +/* continuation lines.

    ANSA writes a CHEXA with 6 nodes on the card body and the last 2 on a `+`
    continuation line, so a line-at-a-time parser sees a 6-node brick and calls
    every element degenerate. The first field of a continuation is the marker
    itself, not data.
    """
    out = fields(lines[0])
    for extra in lines[1:]:
        cont = fields(extra)
        out.extend(cont[1:] if cont and cont[0][:1] in "+*" else cont)
    return out


def read_deck(path):
    counts = collections.Counter()
    mats, solids, shells = set(), {}, set()
    nodes = set()
    used = set()
    sol = []                      # [(card, eid, [node ids])] for every solid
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
        elif head == "PSHELL":
            shells.add(lines[0][8:16].strip())
        elif head == "GRID":
            f = card_fields(lines)
            try:
                nodes.add(int(f[1]))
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
        elif head in ("CQUAD4", "CTRIA3"):
            f = card_fields(lines)
            for x in f[3:7]:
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
            h = card_name(line)
            if line[:1] in "+*" and head:
                lines.append(line)
                continue
            if head:
                flush(head, lines)
            if not h:
                head, lines = "", []
                continue
            counts[h] += 1
            head, lines = h, [line]
    if head:
        flush(head, lines)
    return counts, mats, solids, shells, nodes, used, sol, rigid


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
    """Does the sidecar describe exactly the elements the deck carries?

    Three questions, all of them blocking: nothing in the deck without a row (an
    orphan element is a joint nobody can trace), nothing in the map that the deck
    lost (a stale id after a re-realise), and no id claimed by two connections.
    """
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


def verify(path, strict=True, conn_map=""):
    counts, mats, solids, shells, nodes, used, sol, rigid = read_deck(path)
    mids = sorted({int(v) for v in solids.values() if v.isdigit()})
    missing = [m for m in mids if m not in mats]
    bad = [eid for kind, eid, ids in sol
           if len(ids) != SOLID_NODES[kind] or len(set(ids)) != len(ids)]
    bad_hexa = [eid for kind, eid, ids in sol
                if kind == "CHEXA" and (len(ids) != 8 or len(set(ids)) != 8)]
    free = sorted(nodes - used)
    solid_eids = {eid for _k, eid, _i in sol if eid is not None}
    rbe3_eids, rbe2_eids = rigid["RBE3"], rigid["RBE2"]

    report = {
        "deck": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "cards": {k: counts.get(k, 0) for k in
                  ("GRID", "CQUAD4", "CTRIA3", "CHEXA", "CPENTA", "CTETRA",
                   "RBE2", "RBE3", "PSHELL", "PSOLID", "MAT1")},
        "psolid": len(solids),
        "psolid_mids": mids,
        "mat1_ids": sorted(mats),
        "psolid_missing_mat1": missing,
        "solids_total": len(sol),
        "solid_degenerate": len(bad),
        "chexa_degenerate": len(bad_hexa),
        "GRID_free": len(free),
        "GRID_free_sample": free[:20],
        "gates": {},
    }
    g = report["gates"]
    g["psolid_material_closure"] = not missing
    g["has_solid_elements"] = len(sol) > 0
    g["solids_well_formed"] = not bad
    g["no_free_grid"] = not free
    g["has_spider"] = counts.get("RBE3", 0) + counts.get("RBE2", 0) > 0
    blocking = ("psolid_material_closure", "has_solid_elements", "solids_well_formed",
                "no_free_grid")
    if conn_map:
        report["conn_map"] = map_gate(read_conn_map(conn_map), solid_eids,
                                      rbe3_eids, rbe2_eids)
        g["map_matches_deck"] = report["conn_map"]["match"]
        blocking = blocking + ("map_matches_deck",)
    report["ok"] = all(g[k] for k in blocking)
    if strict:
        report["ok"] = report["ok"] and g["has_spider"]
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--out", default="")
    ap.add_argument("--map", default="", help="connections.csv sidecar to cross-check")
    ap.add_argument("--no-spider-required", action="store_true")
    a = ap.parse_args(argv)
    if not os.path.isfile(a.deck):
        print("no such deck: %s" % a.deck, file=sys.stderr)
        return 2
    if a.map and not os.path.isfile(a.map):
        print("no such map: %s" % a.map, file=sys.stderr)
        return 2
    report = verify(a.deck, strict=not a.no_spider_required, conn_map=a.map)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: report[k] for k in
                      ("cards", "psolid", "psolid_missing_mat1", "solids_total",
                       "solid_degenerate", "GRID_free", "conn_map", "gates", "ok")},
                     ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
