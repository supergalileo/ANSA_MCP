#!/usr/bin/env python
"""叠层拓扑优化的结果后处理：`.dens` 密度 + `.out` 迭代史 → 布局与刚度。

输入
    --dens   OptiStruct `DENSITY(OPTI,DES,TOPO)` 生成的 ASCII `.dens`
    --out    同一次求解的 `.out`（取每轮 Objective Function / 体积分数）
    --deck   生成的拓扑 deck（用来算每个设计单元的面积、材料密度）
    --summary build_overlay.py 产出的 `*_summary.json`（知道 overlay 单元号区间）

输出
    CSV（eid,density,area_mm2,rho_t_mm3）、按阈值的保留面积/等效厚度/增重、
    每轮 compliance 折算的 K = T² / (2C)。

为什么是 K = T²/(2C)：纯扭工况下 OptiStruct 的 Compliance = ½F·u = ½Tθ，
所以 θ = 2C/T，K = T/θ = T²/(2C)。T 用 N·mm、结果换到 N·m/deg。
"""
import argparse
import json
import math
import os
import re
import sys

DEG_PER_RAD = math.pi / 180.0
ITER_RE = re.compile(r"^\s*ITERATION\s+(\d+)")
OBJ_RE = re.compile(r"Objective Function\s*\([^)]*\)\s*=\s*([-+0-9.Ee]+)")
VF_RE = re.compile(r"Design Volume Fraction\s*=\s*([-+0-9.Ee]+)\s+Mass\s*=\s*([-+0-9.Ee]+)")


def f8fields(s, n):
    return [s[i:i + 8] for i in range(0, 8 * n, 8)]


def num(tok):
    tok = tok.strip().replace("D", "E").replace("d", "e")
    if not tok:
        raise ValueError
    if "e" in tok or "E" in tok:
        return float(tok)
    m = re.search(r"(?<=[0-9])([+-][0-9]+)$", tok)
    return float(tok[:m.start()] + "e" + tok[m.start():]) if m else float(tok)


def tri_area(a, b, c):
    ux = [b[i] - a[i] for i in range(3)]
    vx = [c[i] - a[i] for i in range(3)]
    nz = (ux[1] * vx[2] - ux[2] * vx[1],
          ux[2] * vx[0] - ux[0] * vx[2],
          ux[0] * vx[1] - ux[1] * vx[0])
    return 0.5 * math.sqrt(sum(v * v for v in nz))


def scan_deck(path):
    """overlay 设计单元的 (eid -> (area_mm2, rho_t_mm3))。"""
    coords, pshell, mats = {}, {}, {}
    elems = {}
    for s in open(path, errors="ignore"):
        k = s[:8].strip().upper()
        if k == "GRID":
            f = f8fields(s, 6)
            try:
                coords[int(f[1])] = (num(f[3]), num(f[4]), num(f[5]))
            except Exception:
                pass
        elif k == "PSHELL":
            f = f8fields(s, 6)
            try:
                pshell[int(f[1])] = (int(f[2]), num(f[3]))
            except Exception:
                pass
        elif k == "MAT1":
            f = f8fields(s, 6)
            try:
                # MAT1: MID,E,G,NU,RHO — G 常留空，RHO 在第 6 字段
                mats[int(f[1])] = num(f[5])
            except Exception:
                pass
        elif k in ("CQUAD4", "CTRIA3"):
            f = f8fields(s, 7)
            try:
                eid, pid = int(f[1]), int(f[2])
                ns = [int(v) for v in f[3:7] if v.strip()]
            except Exception:
                continue
            if k == "CTRIA3":
                ns = ns[:3]
            pts = [coords.get(n) for n in ns]
            if any(p is None for p in pts):
                continue
            a = tri_area(pts[0], pts[1], pts[2])
            if len(pts) == 4:
                a += tri_area(pts[0], pts[2], pts[3])
            t = pshell.get(pid, (0, 0.0))[1]
            mid = pshell.get(pid, (0, 0.0))[0]
            elems[eid] = (a, mats.get(mid, 0.0), t, pid)
    return elems


def read_dens(path):
    """返回 {iteration: {eid: density}}，只留出现过的轮次。"""
    iters, cur = {}, None
    with open(path, errors="ignore") as fh:
        for s in fh:
            t = s.strip()
            if not t:
                continue
            if t.lower().startswith("iter"):
                parts = t.split()
                try:
                    cur = int(parts[1])
                except Exception:
                    cur = len(iters)
                iters.setdefault(cur, {})
                continue
            p = t.split()
            if len(p) < 2:
                continue
            try:
                eid = int(p[0])
                d = float(p[1])
            except Exception:
                continue
            iters.setdefault(cur if cur is not None else 0, {})[eid] = d
    return iters


def read_history(path):
    """每轮的 (iteration, compliance, volume_fraction, mass_tonne)。"""
    rows, cur = [], None
    with open(path, errors="ignore") as fh:
        for s in fh:
            m = ITER_RE.match(s)
            if m:
                cur = dict(iter=int(m.group(1)), compliance=None, volfrac=None, mass=None)
                rows.append(cur)
                continue
            if cur is None:
                continue
            m = OBJ_RE.search(s)
            if m:
                cur["compliance"] = float(m.group(1))
                continue
            m = VF_RE.search(s)
            if m:
                cur["volfrac"] = float(m.group(1))
                cur["mass"] = float(m.group(2))
    return [r for r in rows if r["compliance"] is not None]


def k_from_compliance(c_nmm, moment_nmm):
    return (moment_nmm ** 2) / (2.0 * c_nmm) * 1e-3 * DEG_PER_RAD  # N·mm/rad -> N·m/deg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dens", required=True)
    ap.add_argument("--deck", required=True)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--out", default=None, help="OptiStruct .out，取迭代史")
    ap.add_argument("--moment-nm", type=float, default=None,
                    help="纯扭扭矩（N·m）；不给则从 --summary 的 moment_Nm 取，仍没有就报错")
    ap.add_argument("--thresholds", default="0.3,0.5,0.7")
    ap.add_argument("--csv", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)

    iters = read_dens(a.dens)
    if not iters:
        raise SystemExit("没读到 .dens（确认 DENSITY(OPTI,...,TOPO) 已开）")
    last = max(iters)
    dens = iters[last]

    summary = json.load(open(a.summary, encoding="utf-8")) if a.summary else {}
    moment_nm = a.moment_nm if a.moment_nm is not None else summary.get("moment_Nm")
    if moment_nm is None:
        raise SystemExit("缺扭矩：加 --moment-nm，或让 --summary 来自 build_overlay.py"
                         "（它会记录 moment_Nm）。扭转刚度不能靠隐式默认值算")
    pid_of_mid = {int(k): v for k, v in (summary.get("overlay_pids") or {}).items()}
    overlay_pids = set(pid_of_mid.values())
    eid_from = int(summary.get("max_eid_old", 0)) + 1

    elems = scan_deck(a.deck)
    design = {e: v for e, v in elems.items() if (e >= eid_from) or (v[3] in overlay_pids)}
    if not design:
        raise SystemExit("deck 里找不到 overlay 单元（--deck 与 --summary 是否同一次生成）")

    total_area = sum(v[0] for v in design.values())
    t_layer = next(iter(design.values()))[2]
    print("设计单元 %d 个，面积 %.2f m2，加强层 t=%.2f mm，读到第 %d 轮密度"
          % (len(design), total_area / 1e6, t_layer, last))

    thr = [float(x) for x in a.thresholds.split(",") if x.strip()]
    rows = []
    for th in thr:
        keep = [e for e in design if dens.get(e, 0.0) >= th]
        area = sum(design[e][0] for e in keep)
        mass = sum(design[e][0] * t_layer * design[e][1] * 1e3 for e in keep)
        rows.append(dict(threshold=th, elements=len(keep), area_m2=area / 1e6,
                         mass_kg=mass, t_equiv_mm=area * t_layer / total_area))
    print("\n%-8s %9s %10s %10s %10s" % ("阈值", "单元数", "面积 m2", "平均厚度", "增重 kg"))
    for r in rows:
        print("%-8.1f %9d %10.2f %10.3f %10.2f" %
              (r["threshold"], r["elements"], r["area_m2"], r["t_equiv_mm"], r["mass_kg"]))

    hist = read_history(a.out) if a.out else []
    if hist:
        moment = moment_nm * 1e3
        for r in hist:
            r["K_Nm_per_deg"] = k_from_compliance(r["compliance"], moment)
        print("\n%-6s %12s %8s %14s" % ("轮次", "Compliance", "体积分数", "K [N·m/deg]"))
        for r in hist:
            print("%-6d %12.4E %8.3f %14.0f" %
                  (r["iter"], r["compliance"], r["volfrac"] or 0.0, r["K_Nm_per_deg"]))
        k0, kn = hist[0]["K_Nm_per_deg"], hist[-1]["K_Nm_per_deg"]
        print("\nK 变化：%.0f -> %.0f N·m/deg（%+.1f%%）" % (k0, kn, 100 * (kn / k0 - 1)))

    if a.csv:
        with open(a.csv, "w", encoding="utf-8") as fh:
            fh.write("eid,density,area_mm2,rho_t_mm3\n")
            for e in sorted(design):
                fh.write("%d,%.4f,%.3f,%.3e\n" % (e, dens.get(e, 0.0), design[e][0], design[e][1]))
        print("CSV -> %s" % a.csv)
    if a.json:
        json.dump(dict(iteration=last, design_elements=len(design),
                       total_area_m2=total_area / 1e6, layer_thickness=t_layer,
                       thresholds=rows, history=hist),
                  open(a.json, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        print("JSON -> %s" % a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
