#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Locate the RBE2 master nodes a BIW stiffness / mode run needs, and draw them.

Why this exists
---------------
VTD-DS-071 puts the torsion load on the front damper seats, the torsion support
on the rear spring seats, the bending load on the sill at the H-point, and the
bending support on the front damper + rear spring seats.  All four of those are
usually modelled as RBE2 spiders.  Picking the wrong four nodes silently gives
a plausible but wrong stiffness, so the picks are presented for confirmation
instead of being assumed.

Two families of candidates are produced:

* ``tower``  — highest RBE2 master inside the wheelhouse window (the real
               damper / spring seat).  This is the default for VTD-DS-071.
* ``frame``  — RBE2 masters at the extreme front / rear of the body (bumper
               beam or subframe mounts).  Some models put the load path here
               instead; use ``--use frame`` in the config if that is your case.

Usage
-----
    python scan_rbe2.py <model.nas> [--json out/rbe2.json] [--svg out/rbe2.svg]
                        [--use tower|frame] [--ymin 400] [--topn 6]

Output: console table, JSON for build_cases.py, and a top-view SVG that marks
every pick with its id so the user can confirm by eye.
"""
import argparse
import json
import os
import re
import sys

_NEXP = re.compile(r"^([-+]?[0-9.]+)([-+][0-9]+)$")


def fl(s):
    s = s.strip()
    if not s:
        return 0.0
    s = s.replace("D", "E").replace("d", "e")
    if "E" not in s and "e" not in s:
        m = _NEXP.match(s)
        if m:
            s = m.group(1) + "E" + m.group(2)
    return float(s)


def read_rbe2(path):
    """(spiders, ncards) from RBE2 cards (handles '+' continuations).

    `spiders` is keyed by master node: two RBE2 sharing one master collapse into
    one entry, which is why the card count is returned separately instead of
    being guessed from the dict length.
    """
    spiders = {}
    ncards = 0
    cur = None
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.decode("latin-1")
            key = line[:8].rstrip()
            if key == "RBE2":
                ncards += 1
                try:
                    eid = int(line[8:16])
                    gn = int(line[16:24])
                except ValueError:
                    cur = None
                    continue
                cur = {"eid": eid, "cm": line[24:32].strip() or "123456", "nslave": 0}
                spiders[gn] = cur
                for k in range(9):
                    v = line[32 + 8 * k:40 + 8 * k].strip()
                    if v:
                        cur["nslave"] += 1
            elif line[:1] == "+" and cur is not None:
                for k in range(9):
                    if line[8 + 8 * k:16 + 8 * k].strip():
                        cur["nslave"] += 1
            else:
                cur = None
    return spiders, ncards


def read_grids(path, wanted):
    out = {}
    n = 0
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.decode("latin-1")
            if line[:8].rstrip() != "GRID":
                continue
            n += 1
            try:
                nid = int(line[8:16])
            except ValueError:
                continue
            if nid in wanted:
                out[nid] = (fl(line[24:32]), fl(line[32:40]), fl(line[40:48]))
    return out, n


def pick(pts, quads, topn):
    """Highest-z master in each quadrant, plus a ranked alternative list."""
    picks, alts = {}, {}
    for tag, (xa, xb, ya, yb) in quads.items():
        sel = [p for p in pts if xa <= p["x"] <= xb and ya <= p["y"] <= yb]
        sel.sort(key=lambda p: (-p["z"], abs(p["y"])))
        alts[tag] = sel[:topn]
        if sel:
            picks[tag] = sel[0]
    return picks, alts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--json", default="out/rbe2.json")
    ap.add_argument("--svg", default=None)
    ap.add_argument("--use", choices=("tower", "frame"), default="tower",
                    help="tower = 轮罩塔顶（推荐）；frame = 车身前后端安装点")
    ap.add_argument("--ymin", type=float, default=400.0,
                    help="|y| 小于此值的 RBE2 视为纵梁/中通道件，不进候选")
    ap.add_argument("--topn", type=int, default=6)
    a = ap.parse_args()

    print("[1/3] 扫 RBE2 卡 ...")
    spiders, ncards = read_rbe2(a.model)
    print("      %d 张 RBE2，%d 个主节点" % (ncards, len(spiders)))

    print("[2/3] 取主节点坐标 ...")
    coords, ngrid = read_grids(a.model, set(spiders))
    print("      GRID %d 个，命中 %d 个" % (ngrid, len(coords)))

    allpts = [dict(id=g, x=c[0], y=c[1], z=c[2],
                   n=spiders[g]["nslave"], cm=spiders[g]["cm"])
              for g, c in coords.items()]
    pts = [p for p in allpts if abs(p["y"]) >= a.ymin]

    xs = [p["x"] for p in pts]
    x0, x1 = min(xs), max(xs)
    span = x1 - x0
    print("      车身 x 范围 %.0f .. %.0f（长 %.0f mm），参与筛选 %d 个主节点"
          % (x0, x1, span, len(pts)))

    print("[3/3] 分象限挑候选（--use %s）..." % a.use)
    if a.use == "tower":
        # 轮罩窗口：车长 15–45 % 为前塔，65–95 % 为后塔
        xf0, xf1 = x0 + 0.15 * span, x0 + 0.45 * span
        xr0, xr1 = x0 + 0.65 * span, x0 + 0.95 * span
    else:
        xf0, xf1 = x0, x0 + 0.12 * span
        xr0, xr1 = x1 - 0.12 * span, x1
    quads = {"F_L": (xf0, xf1, -1e9, 0), "F_R": (xf0, xf1, 0, 1e9),
             "R_L": (xr0, xr1, -1e9, 0), "R_R": (xr0, xr1, 0, 1e9)}
    picks, alts = pick(pts, quads, a.topn)

    # 兜底：某个窗口没点，退回该象限全部
    for tag, q in quads.items():
        if tag not in picks:
            loose = {"F_L": (-1e9, (xf0 + xf1) / 2, -1e9, 0),
                     "F_R": (-1e9, (xf0 + xf1) / 2, 0, 1e9),
                     "R_L": ((xf0 + xf1) / 2, 1e9, -1e9, 0),
                     "R_R": ((xf0 + xf1) / 2, 1e9, 0, 1e9)}[tag]
            p2, a2 = pick(pts, {tag: loose}, a.topn)
            picks.update(p2)
            alts[tag] = a2.get(tag, [])

    # 前后中点（扭转工况的"前保险杠中点"约束可用）
    mids = {}
    for tag, rev in (("front", False), ("rear", True)):
        cand = [p for p in allpts if abs(p["y"]) < 150]
        cand.sort(key=lambda p: (-p["x"] if rev else p["x"]))
        mids[tag] = cand[0] if cand else None

    result = dict(model=os.path.abspath(a.model), mode=a.use,
                  x_range=[x0, x1], picks=picks, alts=alts, mids=mids)
    os.makedirs(os.path.dirname(a.json) or ".", exist_ok=True)
    with open(a.json, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, ensure_ascii=False)

    lab = {"F_L": "前左", "F_R": "前右", "R_L": "后左", "R_R": "后右"}
    print("\n== 建议 4 点（%s）==" % ("轮罩塔顶" if a.use == "tower" else "车身前后端"))
    print("%-5s %-4s %-10s %9s %9s %9s %7s" % ("关键字", "方位", "节点", "x", "y", "z", "从节点"))
    for tag in ("F_L", "F_R", "R_L", "R_R"):
        p = picks.get(tag)
        if p:
            print("%-5s %-4s %-10d %9.1f %9.1f %9.1f %7d"
                  % (tag, lab[tag], p["id"], p["x"], p["y"], p["z"], p["n"]))
        else:
            print("%-5s %-4s  —  该窗口无候选，试 --ymin 调小或 --use frame" % (tag, lab[tag]))

    print("\n== 每象限备选（按 z 降序，前 %d）==" % a.topn)
    for tag in ("F_L", "F_R", "R_L", "R_R"):
        row = ["%d(z=%.0f)" % (p["id"], p["z"]) for p in alts.get(tag, [])]
        print("  %-3s %s" % (tag, "  ".join(row) or "—"))

    print("\n== 前后中点（|y|<150）==")
    for tag in ("front", "rear"):
        p = mids[tag]
        print("  %-5s %s" % (tag, ("id=%d (%.1f, %.1f, %.1f)" % (p["id"], p["x"], p["y"], p["z"]))
                             if p else "无"))

    if a.svg:
        write_svg(a.svg, allpts, result)
        print("\n图: %s" % a.svg)
    print("JSON: %s" % a.json)


def write_svg(path, pts, res):
    """Top view scatter (thinned) with every pick ringed + labelled."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    xs = [p["x"] for p in pts]
    ys = [p["y"] for p in pts]
    x0, x1 = res["x_range"]
    ymax = max(abs(min(ys)), abs(max(ys))) * 1.08 or 1.0

    W, H = 1120, 520
    L, R, T, B = 64, 250, 42, 46
    sx = lambda v: L + (v - x0) / ((x1 - x0) or 1) * (W - L - R)
    sy = lambda v: H - B - (v + ymax) / (2 * ymax) * (H - T - B)

    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
           '<rect width="100%" height="100%" fill="#ffffff"/>',
           '<text x="18" y="24" font-family="Segoe UI,Arial" font-size="13" font-weight="600" fill="#1f2937">'
           'RBE2 主节点俯视图（x 车长 / y 车宽）— 圈中为建议 4 点</text>']
    # 点云全画：RBE2 主节点通常两千量级，抽稀反而会漏掉塔顶点
    for p in pts:
        out.append('<circle cx="%.1f" cy="%.1f" r="1.4" fill="#c3ccd6" opacity="0.75"/>'
                   % (sx(p["x"]), sy(p["y"])))
    # 象限分界
    mid = (x0 + x1) / 2
    out.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#e2e8f0" stroke-width="1"/>'
               % (sx(mid), T, sx(mid), H - B))
    out.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e2e8f0" stroke-width="1"/>'
               % (L, sy(0), W - R, sy(0)))

    colors = {"F_L": "#1d4ed8", "F_R": "#0e7490", "R_L": "#b45309", "R_R": "#7c3aed"}
    # 只用 y 符号标注，回避"y 正到底是左还是右"的坐标系歧义
    lab = {"F_L": "前·y 负", "F_R": "前·y 正", "R_L": "后·y 负", "R_R": "后·y 正"}
    dy = 0
    for tag in ("F_L", "F_R", "R_L", "R_R"):
        p = res["picks"].get(tag)
        if not p:
            continue
        cx, cy = sx(p["x"]), sy(p["y"])
        out.append('<circle cx="%.1f" cy="%.1f" r="16" fill="none" stroke="%s" stroke-width="1.6" opacity="0.85"/>'
                   % (cx, cy, colors[tag]))
        out.append('<circle cx="%.1f" cy="%.1f" r="3.6" fill="%s"/>' % (cx, cy, colors[tag]))
        out.append('<text x="%.1f" y="%.1f" font-family="Segoe UI,Arial" font-size="10.5" fill="%s" text-anchor="middle">'
                   '%s %d</text>' % (cx, cy - 21, colors[tag], lab[tag], p["id"]))
        # 右侧清单
        out.append('<text x="%d" y="%d" font-family="Segoe UI,Arial" font-size="11" fill="%s">'
                   '● %s  id=%d   (%.0f, %.0f, %.0f)</text>'
                   % (W - R + 12, T + 24 + dy, colors[tag], lab[tag], p["id"], p["x"], p["y"], p["z"]))
        dy += 20
    for tag in ("front", "rear"):
        p = res["mids"].get(tag)
        if p:
            out.append('<rect x="%.1f" y="%.1f" width="6" height="6" fill="#334155"/>' % (sx(p["x"]) - 3, sy(p["y"]) - 3))
            out.append('<text x="%.1f" y="%.1f" font-family="Segoe UI,Arial" font-size="9.5" fill="#334155" text-anchor="middle">'
                       '%s中点 %d</text>' % (sx(p["x"]), sy(p["y"]) + 16, "前" if tag == "front" else "后", p["id"]))

    out.append('<text x="%.1f" y="%d" font-family="Segoe UI,Arial" font-size="10" fill="#64748b">'
               '橙色边框点 = 每象限 z 最高的 RBE2 主节点；右侧清单给出节点号与坐标，便于回填 config.json</text>'
               % (L, H - 16))
    out.append('</svg>')
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))


if __name__ == "__main__":
    main()
