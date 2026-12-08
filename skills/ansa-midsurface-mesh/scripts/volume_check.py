"""Volume gate: does the mid-surface mesh still represent the part?

Compares, per part:

    V_mesh = A_mesh * T          A_mesh from the shell elements in the .nas,
                                 T from the PSHELL the deck carries
    V_geom                       the closed CAD body, integrated by
                                 volume_geom.py inside ANSA

A middle surface that lost a feature, a wall thickness measured on the wrong
pair of faces, or a mesh far too coarse all show up here and nowhere else: the
element count and the edge length look fine in every one of those cases.

    python volume_check.py --parts parts_inst --geom _volume_geom.json \
        --out out [--tol 10] [--warn 5]

Exit code is 1 when any part is outside tolerance, so a batch driver can stop
on it. Parts with no usable volume reference are written to
体积无法校验清单.csv instead of being silently dropped.
"""
import argparse
import csv
import glob
import json
import math
import os
import sys


def _col(line, i, width=8):
    """One Nastran short-format field, 8 columns, starting after the card name."""
    return line[8 + i * width:16 + i * width].strip()


def read_nas(path):
    """Nodes, element connectivity and the PSHELL thickness of one deck.

    ANSA writes Nastran *fixed-width* fields, and a negative coordinate fills
    its eight columns exactly:

        GRID           1        -495.048-402.845-120.024

    No whitespace separates -495.048 from -402.845, so `line.split()` yields one
    unparsable token and every element is dropped (first run of this script
    reported A_mesh = 0 on a 6 963-shell part). A regex is no better: two
    *positive* values that each fill their eight columns run together into one
    number (A_mesh came out 6x too large). The only reliable read is by column.
    """
    nodes = {}
    tris = []
    quads = []
    thick = {}
    bad = 0
    with open(path, "r", errors="ignore") as fh:
        for line in fh:
            if not line or line[0] in "$#":
                continue
            head = line[:8].strip().upper()
            if not head:
                continue
            try:
                if head == "GRID":
                    nodes[int(_col(line, 0))] = (float(_col(line, 2)),
                                                 float(_col(line, 3)),
                                                 float(_col(line, 4)))
                elif head == "CQUAD4":
                    quads.append((int(_col(line, 1)), int(_col(line, 2)),
                                  int(_col(line, 3)), int(_col(line, 4)),
                                  int(_col(line, 5))))
                elif head == "CTRIA3":
                    tris.append((int(_col(line, 1)), int(_col(line, 2)),
                                 int(_col(line, 3)), int(_col(line, 4))))
                elif head == "PSHELL":
                    thick[int(_col(line, 0))] = float(_col(line, 2))
            except (IndexError, ValueError):
                bad += 1
    return nodes, tris, quads, thick, bad


def _tri_area(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    cx = uy * vz - uz * vy
    cy = uz * vx - ux * vz
    cz = ux * vy - uy * vx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def deck_stats(path):
    """A_mesh, the governing PSHELL thickness, and what could not be parsed."""
    nodes, tris, quads, thick, bad = read_nas(path)
    area = 0.0
    n_area_bad = 0
    pids = {}
    for pid, g1, g2, g3, g4 in quads:
        try:
            a = nodes[g1], nodes[g2], nodes[g3], nodes[g4]
        except KeyError:
            n_area_bad += 1
            continue
        area += _tri_area(a[0], a[1], a[2]) + _tri_area(a[0], a[2], a[3])
        pids[pid] = pids.get(pid, 0) + 1
    for pid, g1, g2, g3 in tris:
        try:
            a = nodes[g1], nodes[g2], nodes[g3]
        except KeyError:
            n_area_bad += 1
            continue
        area += _tri_area(a[0], a[1], a[2])
        pids[pid] = pids.get(pid, 0) + 1
    # The deck carries one PSHELL per part; take the one that owns the elements.
    t = None
    if pids:
        main = max(pids, key=pids.get)
        t = thick.get(main)
    if t is None and len(thick) == 1:
        t = list(thick.values())[0]
    return {"A_mesh": area, "T": t, "n_quad": len(quads), "n_tria": len(tris),
            "n_node": len(nodes), "bad_lines": bad, "orphan_elem": n_area_bad,
            "props": len(thick)}


def compare(geom, decks, tol=10.0, warn=5.0):
    """Pure comparison: no files, no ANSA. Returns (rows, missing).

    `geom` maps part stem -> {"ok": bool, "V_geom": float, ...}.
    `decks` maps part stem -> deck_stats() result.
    Exposed so the offline tests can exercise the gate without writing CSVs.
    """
    rows, missing = [], []
    for stem in sorted(decks):
        st = decks[stem]
        g = geom.get(stem)
        if not g or not g.get("ok"):
            missing.append([stem, "无几何体积" if not g else g.get("why", "几何网格失败"),
                            round(st["A_mesh"], 1), st["T"]])
            continue
        if not st["T"]:
            missing.append([stem, "deck 无 PSHELL 厚度", round(st["A_mesh"], 1), ""])
            continue
        v_mesh = st["A_mesh"] * st["T"]
        v_geom = g["V_geom"]
        dev = (v_mesh - v_geom) / v_geom * 100.0 if v_geom else 0.0
        status = "FAIL" if abs(dev) > tol else ("warn" if abs(dev) > warn else "ok")
        rows.append({
            "part": stem, "V_geom": v_geom, "A_mesh": st["A_mesh"], "T": st["T"],
            "V_mesh": v_mesh, "dev": dev, "status": status,
            "n_shell": st["n_quad"] + st["n_tria"], "A_cad": g.get("A_cad"),
        })
    return rows, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", required=True, help="folder of one .nas per part")
    ap.add_argument("--geom", required=True, help="_volume_geom.json from volume_geom.py")
    ap.add_argument("--out", required=True, help="folder for the CSV reports")
    ap.add_argument("--tol", type=float, default=10.0,
                    help="percent deviation that counts as a failure (default 10)")
    ap.add_argument("--warn", type=float, default=5.0,
                    help="percent deviation that is reported as a warning (default 5)")
    args = ap.parse_args()

    geom = {}
    for r in json.load(open(args.geom, encoding="utf-8")):
        geom[os.path.splitext(r["file"])[0]] = r
    decks = {os.path.splitext(os.path.basename(f))[0]: deck_stats(f)
             for f in sorted(glob.glob(os.path.join(args.parts, "*.nas")))}
    rows, missing = compare(geom, decks, args.tol, args.warn)

    os.makedirs(args.out, exist_ok=True)
    detail = os.path.join(args.out, "体积校验.csv")
    with open(detail, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["件号", "几何体积mm3", "网格面积mm2", "厚度mm",
                    "网格体积mm3", "偏差%", "判定", "壳单元", "CAD面面积mm2"])
        for r in sorted(rows, key=lambda x: -abs(x["dev"])):
            w.writerow([r["part"], round(r["V_geom"], 1), round(r["A_mesh"], 1),
                        r["T"], round(r["V_mesh"], 1), round(r["dev"], 2),
                        r["status"], r["n_shell"],
                        round(r["A_cad"], 1) if r["A_cad"] else ""])

    bad = [r for r in rows if r["status"] == "FAIL"]
    warn = [r for r in rows if r["status"] == "warn"]
    bad_path = os.path.join(args.out, "体积超差清单.csv")
    with open(bad_path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["件号", "几何体积mm3", "网格体积mm3", "偏差%", "判定", "可能原因"])
        for r in sorted(bad + warn, key=lambda x: -abs(x["dev"])):
            if r["dev"] < -args.tol:
                why = "网格体积偏小：中面丢面、厚度偏薄或网格过粗"
            elif r["dev"] > args.tol:
                why = "网格体积偏大：厚度偏厚、中面外扩或重复单元"
            elif r["dev"] < 0:
                why = "偏小，接近阈值"
            else:
                why = "偏大，接近阈值"
            w.writerow([r["part"], round(r["V_geom"], 1), round(r["V_mesh"], 1),
                        round(r["dev"], 2), r["status"], why])

    miss_path = ""
    if missing:
        miss_path = os.path.join(args.out, "体积无法校验清单.csv")
        with open(miss_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["件号", "原因", "网格面积mm2", "厚度mm"])
            w.writerows(missing)

    print("checked %d parts: %d ok, %d warn, %d FAIL"
          % (len(rows), len(rows) - len(bad) - len(warn), len(warn), len(bad)))
    if rows:
        worst = max(rows, key=lambda x: abs(x["dev"]))
        print("worst: %s %+.2f%% (V_geom %.0f, V_mesh %.0f)"
              % (worst["part"], worst["dev"], worst["V_geom"], worst["V_mesh"]))
    if missing:
        print("no volume reference for %d parts -> %s" % (len(missing), miss_path))
    for r in sorted(bad, key=lambda x: -abs(x["dev"])):
        print("  FAIL %-26s %+7.2f%%  T=%s" % (r["part"], r["dev"], r["T"]))
    print("wrote %s" % detail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
