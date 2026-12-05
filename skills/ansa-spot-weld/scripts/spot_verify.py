"""Offline gate on a spot-welded deck: the checks that decide "is this solvable".

    python scripts/spot_verify.py spot_welded.nas --out _verify.json

Every check is read from the exported file, not from the model that produced it -
the two can disagree, and only the deck reaches the solver.

| check | why it fails in practice |
|---|---|
| `PSOLID` -> `MAT1` closure | ANSA creates the weld material while realising and leaves it out of the export; the property then dangles |
| CHEXA present | an ACM pass that silently produced nothing still reports a success count |
| every CHEXA has 8 distinct nodes | a degenerate brick (repeated node) is a zero-volume element |
| RBE3 present, `GN` independent | the spider is what ties the brick to the plates; without it the brick floats |
| no grid used by nothing | a floating node makes the stiffness matrix singular |
| shell count | the RBE2 fallback re-meshes locally, so it grows; ACM alone does not |

Exit code 1 when any *blocking* check fails (material closure, zero elements,
free grids). Element counts are reported as facts, not pass/fail: how many bricks
a model needs is a property of the model, not of this script.
"""

import argparse
import collections
import json
import os
import sys

CARD_FIELDS = {"GRID": 4, "CHEXA": 11, "CTETRA": 7, "CQUAD4": 5, "RBE3": 0}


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
    chexa_nodes = []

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
        elif head in ("CHEXA", "CTETRA"):
            f = card_fields(lines)
            ids = []
            for x in f[3:11]:
                try:
                    ids.append(int(x))
                except ValueError:
                    pass
            used.update(ids)
            if head == "CHEXA":
                chexa_nodes.append(ids)
        elif head in ("CQUAD4", "CTRIA3"):
            f = card_fields(lines)
            for x in f[3:7]:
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
    return counts, mats, solids, shells, nodes, used, chexa_nodes


def verify(path, strict=True):
    counts, mats, solids, shells, nodes, used, chexa = read_deck(path)
    mids = sorted({int(v) for v in solids.values() if v.isdigit()})
    missing = [m for m in mids if m not in mats]
    bad_hexa = [i for i, ids in enumerate(chexa) if len(ids) != 8 or len(set(ids)) != 8]
    free = sorted(nodes - used)
    report = {
        "deck": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "cards": {k: counts.get(k, 0) for k in
                  ("GRID", "CQUAD4", "CTRIA3", "CHEXA", "CTETRA", "RBE2", "RBE3",
                   "PSHELL", "PSOLID", "MAT1")},
        "psolid": len(solids),
        "psolid_mids": mids,
        "mat1_ids": sorted(mats),
        "psolid_missing_mat1": missing,
        "chexa_degenerate": len(bad_hexa),
        "GRID_free": len(free),
        "GRID_free_sample": free[:20],
        "gates": {},
    }
    g = report["gates"]
    g["psolid_material_closure"] = not missing
    g["has_solid_elements"] = counts.get("CHEXA", 0) + counts.get("CTETRA", 0) > 0
    g["chexa_well_formed"] = not bad_hexa
    g["no_free_grid"] = not free
    g["has_spider"] = counts.get("RBE3", 0) + counts.get("RBE2", 0) > 0
    blocking = ("psolid_material_closure", "has_solid_elements", "chexa_well_formed",
                "no_free_grid")
    report["ok"] = all(g[k] for k in blocking)
    if strict:
        report["ok"] = report["ok"] and g["has_spider"]
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--out", default="")
    ap.add_argument("--no-spider-required", action="store_true")
    a = ap.parse_args(argv)
    if not os.path.isfile(a.deck):
        print("no such deck: %s" % a.deck, file=sys.stderr)
        return 2
    report = verify(a.deck, strict=not a.no_spider_required)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: report[k] for k in
                      ("cards", "psolid", "psolid_missing_mat1", "chexa_degenerate",
                       "GRID_free", "gates", "ok")},
                     ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
