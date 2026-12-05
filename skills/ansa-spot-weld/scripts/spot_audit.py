"""Offline audit: how many plates does each spot weld actually cross?

    python scripts/spot_audit.py --conn _connections.json --nas-dir 07_网格 \
        --radius 4 --out _spot_audit.json

No ANSA, no license. Reads the connection list from `spot_extract.py` and one
`.nas` per meshed part, then answers per spot:

    parts_at_r      distinct parts with a node within `radius`
    layer_count     = len(parts_at_r) - the number ANSA's connection manager has
                      to satisfy with `find_exactly`
    nearest         part / node / distance per plate, sorted by distance
    verdict         weldable (>=2 plates), self (1), floating (0)

Why this exists: the spot nuggets in the CAD library are 8x8x8 mm cubes, one
body per weld, and the stack never appears in the geometry (nearest nugget
centres are 15 mm apart). So the layer count is a property of the *plates*, not
of the nugget, and the only way to get it before spending license time is to
measure it against the decks. Reading it here also gives the audit trail the
build stage needs: every spot carries the plates it was welded to and the
distance that justified the choice.

Node ids in a `.nas` restart at 1 per file, so every record is keyed by
(file, id) and never by id alone - otherwise 400 parts collapse into one and
every spot looks single-plate.
"""

import argparse
import collections
import json
import math
import os
import sys


def _fields(line):
    """Split one Nastran card into fields, small/large/free field all accepted."""
    body = line.rstrip("\r\n")
    if "," in body:
        return [f.strip() for f in body.split(",")]
    if len(body) > 8 and body[8:16].strip().replace(".", "").replace("-", "").replace("+", "").isdigit():
        out = []
        for i in range(0, len(body), 8):
            out.append(body[i:i + 8].strip())
        return out
    return body.split()


def _head(line):
    """Card name, whether the deck is fixed-8 or free-field (`GRID,1,...`)."""
    h = line[:8].strip()
    if "," in h:
        h = h.split(",")[0]
    return h.upper()


def read_deck(path, want="GRID"):
    """Return [(id, x, y, z)] from one deck, plus the property ids seen."""
    nodes = []
    pids = set()
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            head = _head(line)
            if head == "GRID" or head == "GRID*":
                f = _fields(line)
                try:
                    if head == "GRID*":                     # long field: 2 lines
                        nid = int(f[1])
                        xyz = [float(f[3]), float(f[4]), float(f[5])]
                    else:
                        nid = int(f[1])
                        xyz = [float(f[3]), float(f[4]), float(f[5])]
                    nodes.append((nid, xyz[0], xyz[1], xyz[2]))
                except (IndexError, ValueError):
                    continue
            elif head == "PSHELL":
                f = _fields(line)
                if len(f) > 1:
                    try:
                        pids.add(int(f[1]))
                    except ValueError:
                        pass
    return nodes, pids


class Grid(object):
    """Uniform cell hash. Cell size = search radius, so 27 cells per query."""

    def __init__(self, cell):
        self.cell = float(cell)
        self.cells = collections.defaultdict(list)

    def key(self, x, y, z):
        c = self.cell
        return (int(math.floor(x / c)), int(math.floor(y / c)), int(math.floor(z / c)))

    def add(self, part, nid, x, y, z):
        self.cells[self.key(x, y, z)].append((part, nid, x, y, z))

    def near(self, x, y, z):
        i, j, k = self.key(x, y, z)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for dk in (-1, 0, 1):
                    for rec in self.cells.get((i + di, j + dj, k + dk), ()):
                        yield rec


def load_decks(nas_dir, grid):
    files = sorted(f for f in os.listdir(nas_dir) if f.lower().endswith((".nas", ".bdf", ".dat")))
    parts = {}
    for f in files:
        path = os.path.join(nas_dir, f)
        nodes, pids = read_deck(path)
        if not nodes:
            continue
        part = os.path.splitext(f)[0]
        parts[part] = {"file": f, "nodes": len(nodes), "pids": sorted(pids)}
        for nid, x, y, z in nodes:
            grid.add(part, nid, x, y, z)
    return parts


def audit_spot(spot, grid, radius):
    hits = collections.defaultdict(lambda: (1e9, None))
    for part, nid, x, y, z in grid.near(*spot["center"]):
        d = math.dist(spot["center"], (x, y, z))
        if d > radius:
            continue
        cur = hits[part]
        if d < cur[0]:
            hits[part] = (d, nid)
    plates = sorted(hits.items(), key=lambda kv: kv[1][0])
    return {
        "parts_at_r": len(plates),
        "layer_count": len(plates),
        "nearest": [{"part": p, "node": v[1], "dist": round(v[0], 3)} for p, v in plates],
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--conn", required=True, help="JSON from spot_extract.py")
    ap.add_argument("--nas-dir", required=True)
    ap.add_argument("--radius", type=float, default=4.0)
    ap.add_argument("--out", default="")
    ap.add_argument("--kinds", default="spot", help="comma list, default spot only")
    a = ap.parse_args(argv)

    with open(a.conn, encoding="utf-8") as fh:
        data = json.load(fh)
    kinds = {k.strip() for k in a.kinds.split(",") if k.strip()}
    spots = [b for b in data["bodies"] if b.get("shape") in kinds and "center" in b]

    grid = Grid(a.radius)
    parts = load_decks(a.nas_dir, grid)
    if not parts:
        print("no decks in %s" % a.nas_dir, file=sys.stderr)
        return 2

    out = []
    dist = collections.Counter()
    for s in spots:
        r = audit_spot(s, grid, a.radius)
        r.update({k: s.get(k) for k in ("source", "pid", "name", "center", "diameter", "tag")})
        if r["layer_count"] >= 2:
            r["verdict"] = "weldable"
        elif r["layer_count"] == 1:
            r["verdict"] = "self"
        else:
            r["verdict"] = "floating"
        dist[r["layer_count"]] += 1
        out.append(r)

    by_verdict = collections.Counter(r["verdict"] for r in out)
    summary = {
        "parts_loaded": len(parts),
        "spots": len(spots),
        "radius": a.radius,
        "by_layer_count": dict(sorted(dist.items())),
        "by_verdict": dict(by_verdict),
        "weldable_pct": round(100.0 * by_verdict["weldable"] / max(1, len(out)), 1),
    }
    payload = {"summary": summary, "spots": out}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
