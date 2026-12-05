"""Offline audit: which two plates does each adhesive body bond, and how far apart?

    python scripts/adh_audit.py --conn _connections.json --nas-dir 07_网格 \
        --radius 6 --out _adh_audit.json

No ANSA, no license. The connection manager bonds **two** plates for an adhesive
face - passing three connectivity strings silently keeps the first two - so the
pair has to be chosen here, not by the manager.

Per body:

    plates       the two nearest parts, with the nearest node and distance
    gap_mm       d1 + d2, the distance across the joint through the body centre.
                 This is the shell gap the brick thickness must follow; the
                 reference model's adhesive ribbons sit *between* the two
                 mid-surfaces, so the two distances add up to the joint gap.
    extra_parts  further plates within the radius - reported, never bonded
    verdict      bonded (2 plates) / one_side / floating

Facts come from the plate decks, so the result is only as good as the meshed
set: an adhesive whose partner plate was never meshed reads `one_side` here and
is not a modelling error.
"""

import argparse
import collections
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _fields(line):
    body = line.rstrip("\r\n")
    if "," in body:
        return [f.strip() for f in body.split(",")]
    if len(body) > 8 and body[8:16].strip().replace(".", "").replace("-", "").replace("+", "").isdigit():
        return [body[i:i + 8].strip() for i in range(0, len(body), 8)]
    return body.split()


def _head(line):
    h = line[:8].strip()
    return (h.split(",")[0] if "," in h else h).upper()


def read_deck(path):
    nodes = []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if _head(line) != "GRID":
                continue
            f = _fields(line)
            try:
                nodes.append((int(f[1]), float(f[3]), float(f[4]), float(f[5])))
            except (IndexError, ValueError):
                continue
    return nodes


class Grid(object):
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


def _angle(v1, v2):
    n1 = math.sqrt(sum(c * c for c in v1))
    n2 = math.sqrt(sum(c * c for c in v2))
    if not n1 or not n2:
        return 0.0
    cosang = sum(a * b for a, b in zip(v1, v2)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosang))))


def pick_pair(hits, want=2):
    """Choose one plate on each side of the body, not simply the two nearest.

    An adhesive ribbon sits **between** two surfaces, so the two partners lie on
    opposite sides of it. Ranking by distance alone happily picks two plates on
    the same side (a stiffener 2 mm away beats the real partner 4 mm away), and
    the brick is then built into nothing. Pair search prefers an opening angle
    above `min_angle` and only then minimises the distance sum.
    """
    ranked = sorted(hits.items(), key=lambda kv: kv[1][0])
    if len(ranked) < want:
        return ranked, []
    best, best_score = None, None
    centre = hits["__centre__"] if "__centre__" in hits else None
    for i in range(len(ranked)):
        for j in range(i + 1, len(ranked)):
            pa, va = ranked[i]
            pb, vb = ranked[j]
            ang = _angle(va[2], vb[2])
            cost = va[0] + vb[0] + (0.0 if ang >= 120.0 else 10.0 * (120.0 - ang) / 120.0)
            if best_score is None or cost < best_score:
                best_score, best = cost, (i, j, ang)
    i, j, ang = best
    chosen = [ranked[i], ranked[j]]
    rest = [r for k, r in enumerate(ranked) if k not in (i, j)]
    order = sorted(range(want), key=lambda k: -chosen[k][1][0])
    chosen = [chosen[k] for k in order]
    return chosen, rest


def classify(body):
    """struct / patch / foam from the measured body, never from a label.

    The library carries no adhesive type: bodies are named `SHELL52` or `MSBR1`,
    and the CATPart nomenclature is just "胶接连接参考源_xxx". What is measurable:

        foam    name contains FOAM (42 bodies: 56 mm wide, 24 600 mm^2 average)
        struct  narrow and long - a bead along a flange (<=15 mm wide, >=100 mm)
        patch   everything else - short or wide blocks
    """
    name = (body.get("name") or "").upper()
    if "FOAM" in name:
        return "foam"
    w = body.get("min_dim") or 0
    l = body.get("diameter") or 0
    if l >= 100 and w <= 15:
        return "struct"
    if w <= 15 and l >= 30:
        return "struct"
    return "patch"


def audit_one(body, grid, radius, want=2):
    hits = {}
    centre = body["center"]
    for part, nid, x, y, z in grid.near(*centre):
        d = math.dist(centre, (x, y, z))
        if d > radius:
            continue
        cur = hits.get(part)
        if cur is None or d < cur[0]:
            hits[part] = (d, nid, (x - centre[0], y - centre[1], z - centre[2]))
    chosen, extra = pick_pair(hits, want)
    gap = None
    if len(chosen) == want:
        gap = chosen[0][1][0] + chosen[1][1][0]
    return {
        "plates": [{"part": p, "node": v[1], "dist": round(v[0], 3)}
                   for p, v in chosen],
        "gap_mm": None if gap is None else round(gap, 3),
        "angle_deg": None if len(chosen) < 2 else round(_angle(chosen[0][1][2], chosen[1][1][2]), 1),
        "extra_parts": [{"part": p, "dist": round(v[0], 3)} for p, v in extra],
        "n_plates_near": len(hits),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--conn", required=True)
    ap.add_argument("--nas-dir", required=True)
    ap.add_argument("--radius", type=float, default=6.0)
    ap.add_argument("--out", default="")
    ap.add_argument("--tag", default="ADHESIVE")
    a = ap.parse_args(argv)

    with open(a.conn, encoding="utf-8") as fh:
        data = json.load(fh)
    bodies = [b for b in data["bodies"]
              if (b.get("tag") or "").upper() == a.tag.upper() and "center" in b]

    files = sorted(f for f in os.listdir(a.nas_dir) if f.lower().endswith((".nas", ".bdf")))
    grid = Grid(a.radius)
    for f in files:
        part = os.path.splitext(f)[0]
        for nid, x, y, z in read_deck(os.path.join(a.nas_dir, f)):
            grid.add(part, nid, x, y, z)
    if not files:
        print("no decks in %s" % a.nas_dir, file=sys.stderr)
        return 2

    out, verdicts, gaps = [], collections.Counter(), []
    classes = collections.Counter()
    for b in bodies:
        r = audit_one(b, grid, a.radius)
        r.update({k: b.get(k) for k in ("source", "pid", "name", "center",
                                        "diameter", "min_dim", "area")})
        r["adh_class"] = classify(b)
        if len(r["plates"]) == 2:
            r["verdict"] = "bonded"
            gaps.append(r["gap_mm"])
        elif len(r["plates"]) == 1:
            r["verdict"] = "one_side"
        else:
            r["verdict"] = "floating"
        verdicts[r["verdict"]] += 1
        classes[r["adh_class"]] += 1
        out.append(r)

    gaps.sort()
    summary = {
        "decks": len(files),
        "bodies": len(bodies),
        "radius": a.radius,
        "by_verdict": dict(verdicts),
        "by_class": dict(classes),
        "gap_mm": None if not gaps else {
            "n": len(gaps), "min": gaps[0], "p10": gaps[len(gaps) // 10],
            "median": gaps[len(gaps) // 2], "p90": gaps[len(gaps) * 9 // 10],
            "max": gaps[-1]},
        "extra_plates": sum(1 for r in out if r["extra_parts"]),
    }
    payload = {"summary": summary, "bodies": out}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
