#!/usr/bin/env python
"""Deck 体检：卡片统计、PSHELL 表、质量、自由度、是否已带工况、安装节点校验。

用法:
    python inspect_model.py <model.nas|bdf> [--json out.json] [--nodes 1,2,3]

只读、不求解。8.6 M 网格的 BIW 约 10 s 跑完。
"""
import argparse, array, json, math, os, re, sys
from collections import Counter, defaultdict

NEXP = re.compile(r"^([-+]?[0-9.]+)([-+][0-9]+)$")
CARDS = ("GRID", "CQUAD4", "CTRIA3", "CTRIA6", "CHEXA", "CPENTA", "CTETRA",
         "PSHELL", "PSOLID", "MAT1", "RBE2", "RBE3", "PLOTEL", "SPC", "SPC1", "SPCADD",
         "LOAD", "FORCE", "MOMENT", "SUBCASE", "CEND", "EIGRL", "EIGB", "DESVAR")


def fl(s):
    """Nastran 8 列数字，兼容 7.85-9 / -1.08-12 这种无 E 指数。"""
    s = s.strip()
    if not s:
        return 0.0
    s = s.replace("D", "E").replace("d", "e")
    if "E" not in s and "e" not in s:
        m = NEXP.match(s)
        if m:
            s = m.group(1) + "E" + m.group(2)
    v = float(s)
    return 0.0 if abs(v) < 1e-12 else v


def tri_area(a, b, c):
    ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
    vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
    cx, cy, cz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
    return 0.5*math.sqrt(cx*cx+cy*cy+cz*cz)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--json")
    ap.add_argument("--nodes", default="", help="逗号分隔的节点号，校验是否存在")
    a = ap.parse_args()

    coord = {}
    pshell, mat = {}, {}
    pid_n = Counter()
    pid_area = defaultdict(float)
    pid_bb = {}
    cards = Counter()
    has_case = []

    def bb(pid, p):
        b = pid_bb.get(pid)
        if b is None:
            pid_bb[pid] = [p[0], p[1], p[2], p[0], p[1], p[2]]
        else:
            b[0] = min(b[0], p[0]); b[1] = min(b[1], p[1]); b[2] = min(b[2], p[2])
            b[3] = max(b[3], p[0]); b[4] = max(b[4], p[1]); b[5] = max(b[5], p[2])

    with open(a.model, "r", errors="replace") as fh:
        for line in fh:
            if not line or line[0] in "$ \n\r":
                continue
            c = line[:8].rstrip()
            cards[c] += 1
            if c in CARDS and c not in ("GRID", "PSHELL", "MAT1", "CQUAD4", "CTRIA3") and c not in has_case:
                if c in ("SPC", "SPC1", "LOAD", "FORCE", "MOMENT", "SUBCASE", "CEND", "EIGRL"):
                    has_case.append(c)
            if c == "GRID":
                coord[int(line[8:16])] = (fl(line[24:32]), fl(line[32:40]), fl(line[40:48]))
            elif c == "PSHELL":
                pshell[int(line[8:16])] = dict(mid=int(line[16:24]), t=fl(line[24:32]))
            elif c == "MAT1":
                # MAT1: MID, E, G, NU, RHO  —— G 常为空，但列位不挪；RHO 在 40-48
                mat[int(line[8:16])] = dict(E=fl(line[16:24]), rho=fl(line[40:48]))
            elif c in ("CQUAD4", "CTRIA3"):
                pid = int(line[16:24])
                pid_n[pid] += 1
                nn = 4 if c == "CQUAD4" else 3
                pts = [coord.get(int(line[24+8*k:32+8*k])) for k in range(nn)]
                if any(p is None for p in pts):
                    continue
                for p in pts:
                    bb(pid, p)
                ar = tri_area(pts[0], pts[1], pts[2])
                if nn == 4:
                    ar += tri_area(pts[0], pts[2], pts[3])
                pid_area[pid] += ar
            elif c in ("CHEXA", "CPENTA", "CTETRA"):
                pid_n[int(line[16:24])] += 1

    rows = []
    for pid in sorted(pshell):
        if pid_n.get(pid, 0) == 0:
            continue
        t = pshell[pid]["t"]
        rho = mat.get(pshell[pid]["mid"], {}).get("rho", 0.0)
        A = pid_area.get(pid, 0.0)
        b = pid_bb.get(pid, [0]*6)
        rows.append(dict(pid=pid, t=t, mid=pshell[pid]["mid"], mid_rho=rho,
                         n=pid_n[pid], area_mm2=round(A, 1),
                         mass_kg=round(A * t * rho * 1000.0, 3),
                         x=[round(b[0], 1), round(b[3], 1)], y=[round(b[1], 1), round(b[4], 1)],
                         z=[round(b[2], 1), round(b[5], 1)]))
    rows.sort(key=lambda r: -r["mass_kg"])
    n_solid = sum(v for k, v in cards.items() if k in ("CHEXA", "CPENTA", "CTETRA"))

    if not rows or not coord:
        print("模型 %s" % a.model)
        print("  **没有可统计的内容**：GRID %d、带单元的 PSHELL %d。" % (len(coord), len(rows)))
        print("  常见原因：文件不是 bulk deck、卡片在续行里、或 --model 指错了。")
        return 1

    tot_m = sum(r["mass_kg"] for r in rows)
    tot_a = sum(r["area_mm2"] for r in rows)
    n_grid = len(coord)
    xs = [p[0] for p in coord.values()]
    zs = [p[2] for p in coord.values()]
    ys = [p[1] for p in coord.values()]

    check = {}
    if a.nodes:
        for s in a.nodes.split(","):
            nid = int(s.strip())
            check[nid] = list(coord[nid]) if nid in coord else None

    res = dict(model=a.model, n_grid=n_grid, dof_est=6 * n_grid, n_solid_elem=n_solid,
               n_pshell=len(pshell), n_pshell_with_elem=len(rows),
               total_area_m2=round(tot_a / 1e6, 3), total_mass_kg=round(tot_m, 3),
               bbox_mm=dict(x=[round(min(xs), 1), round(max(xs), 1)],
                            y=[round(min(ys), 1), round(max(ys), 1)],
                            z=[round(min(zs), 1), round(max(zs), 1)]),
               thickness=dict(min=min(r["t"] for r in rows), max=max(r["t"] for r in rows),
                              median=sorted(r["t"] for r in rows)[len(rows)//2]),
               cards={k: v for k, v in cards.items() if k in CARDS},
               existing_case_cards=has_case,
               node_check=check,
               pids=rows)

    print("模型 %s" % a.model)
    print("  GRID %d   单元 %d   自由度(估) %d" % (n_grid, sum(r["n"] for r in rows), 6 * n_grid))
    print("  PSHELL %d（有单元 %d）  面积 %.2f m2  质量 %.1f kg" % (len(pshell), len(rows), tot_a/1e6, tot_m))
    print("  包络 x %.0f..%.0f  y %.0f..%.0f  z %.0f..%.0f"
          % (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)))
    print("  厚度 %.2f..%.2f mm（中位 %.2f）" % (res["thickness"]["min"], res["thickness"]["max"], res["thickness"]["median"]))
    print("  已有工况卡片: %s" % (", ".join(has_case) if has_case else "无（需要自建 SPC/LOAD）"))
    print("  卡片:", dict(sorted(cards.items(), key=lambda kv: -kv[1])[:12]))
    if n_solid:
        print("  !! 有 %d 个实体单元（CHEXA/CPENTA/CTETRA）：上面的质量/面积只算 PSHELL，"
              "实体件质量不含在内" % n_solid)
    if check:
        print("  节点校验:")
        for nid, v in check.items():
            print("    %d -> %s" % (nid, "(%.1f, %.1f, %.1f)" % tuple(v) if v else "**不存在**"))
    print("\n  质量前 10 的件:")
    for r in rows[:10]:
        print("    PID %4d t=%.2f %7.2f kg  x %.0f..%.0f" % (r["pid"], r["t"], r["mass_kg"], r["x"][0], r["x"][1]))

    if a.json:
        json.dump(res, open(a.json, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        print("\nwrote", a.json)


if __name__ == "__main__":
    sys.exit(main())
