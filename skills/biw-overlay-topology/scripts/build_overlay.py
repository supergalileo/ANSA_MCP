#!/usr/bin/env python
"""按 config 生成「叠层壳」拓扑优化 deck（Overlay Shell Topology Optimization）。

做法（VTD-DS-071 扭转基线 + 附加材料设计域）：
    在**已有工况控制段**的 deck 上，把指定区域的壳单元原样复制一层：
    节点编号**完全复用**（不新建节点、不加 RBE2），单元号全新，每个底层材料
    对应一个独立 PSHELL（T = 加强层厚度，T0 = 0）。
    这样 K = K0 + Σρ^p·Ke，优化器只决定这层材料留在哪里。

用法：
    python build_overlay.py config.json [--out <deck>] [--dry-run] [--no-check]

选域两种方式（region 优先，pids 兜底）：
    "region": {"x": [x0, x1], "abs_y_max": 820, "z": [-120, 420],
               "horizontal_only": true, "nz_min": 0.5, "rocker_y": 550}
    "pids": [101, 102]          # 直接按原 PID 白名单选

自检（默认开）：写盘后回读，核对「节点共用、编号唯一、DTPL 列宽与 PID 数、
PSHELL T0=0/T=厚度」。任一条不过就非 0 退出——别把错 deck 交给求解器。

踩过的坑（2026-12-12 本机实测，OptiStruct 2020）：
    * 自由格式 bulk 一条最多 9 个字段 → `ERROR #1993`；DTPL 一律用 8 列定列。
    * DTPL **不接受 PID 续行**（续行上出现 PID 报 `#1485/#1490`）；
      `MEMBSIZ` 必须单独一条续行，PID 每卡最多 6 个。
    * PSHELL 上没有 T0 字段时，DTPL 的最小厚度默认就是 0.0，不用再写 `T,0.0`。
    * 新单元号要从**全部 C 卡**（含 CHEXA/CTETRA）里取最大值，只看壳单元会撞号。
    * `.pch` 在 OptiStruct 2020 上不生成；密度用 `DENSITY(OPTI,...,TOPO)` 出 `.dens`。
"""
import argparse
import json
import math
import os
import re
import sys

SHELL_CARDS = ("CQUAD4", "CTRIA3")
NEXP = re.compile(r"^(?<![0-9.])([0-9.]+)([+-][0-9]+)$")


def f8(v):
    """8 列定列字段；实数逐级降精度，整数右对齐。"""
    if isinstance(v, str):
        return "%-8s" % v[:8]
    if isinstance(v, int):
        return "%8d" % v
    for p in (6, 5, 4, 3, 2, 1):
        s = "%.*g" % (p, v)
        if len(s) <= 8:
            return s.rjust(8)
    return ("%.0e" % v).rjust(8)[-8:]


def num(tok):
    tok = tok.strip().replace("D", "E").replace("d", "e")
    if not tok:
        raise ValueError("empty field")
    if "e" in tok or "E" in tok:
        return float(tok)
    m = re.search(r"(?<=[0-9])([+-][0-9]+)$", tok)
    return float(tok[:m.start()] + "e" + tok[m.start():]) if m else float(tok)


def fields8(s, n):
    return [s[i:i + 8] for i in range(0, 8 * n, 8)]


def read_deck(path):
    with open(path, "r", errors="ignore") as fh:
        return fh.read().splitlines()


def scan(lines):
    """收集节点坐标、PSHELL、MAT1、壳单元与全部 C 卡的最大编号。"""
    coords, pshell, mats = {}, {}, {}
    shells = []
    max_eid = 0
    for s in lines:
        k = s[:8].strip().upper()
        if not k:
            continue
        if k == "GRID":
            f = fields8(s, 6)
            try:
                coords[int(f[1])] = (num(f[3]), num(f[4]), num(f[5]))
            except Exception:
                pass
        elif k == "PSHELL":
            f = fields8(s, 6)
            try:
                pshell[int(f[1])] = (int(f[2]), num(f[3]))
            except Exception:
                pass
        elif k == "MAT1":
            f = fields8(s, 6)
            try:
                # MAT1: MID,E,G,NU,RHO — G 常留空，所以 RHO 是第 6 字段
                mats[int(f[1])] = num(f[5])
            except Exception:
                pass
        elif k in SHELL_CARDS:
            f = fields8(s, 7)
            try:
                pid = int(f[2])
                ns = [int(v) for v in f[3:7] if v.strip()]
            except Exception:
                continue
            if k == "CTRIA3":
                ns = ns[:3]
            if len(ns) >= 3:
                shells.append((k, ns, pid))
        if k.startswith("C") and k not in ("CEND", "CASE", "CMETHOD", "CSET"):
            try:
                max_eid = max(max_eid, int(s[8:16]))
            except Exception:
                pass
    return coords, pshell, mats, shells, max_eid


def area_of(pts):
    def tri(a, b, c):
        ux = [b[i] - a[i] for i in range(3)]
        vx = [c[i] - a[i] for i in range(3)]
        cx = (ux[1] * vx[2] - ux[2] * vx[1],
              ux[2] * vx[0] - ux[0] * vx[2],
              ux[0] * vx[1] - ux[1] * vx[0])
        return 0.5 * math.sqrt(sum(v * v for v in cx))

    a = tri(pts[0], pts[1], pts[2])
    if len(pts) == 4:
        a += tri(pts[0], pts[2], pts[3])
    return a


def normal_z_abs(pts):
    ux = [pts[1][i] - pts[0][i] for i in range(3)]
    vx = [pts[2][i] - pts[0][i] for i in range(3)]
    nz = ux[0] * vx[1] - ux[1] * vx[0]
    nx = ux[1] * vx[2] - ux[2] * vx[1]
    ny = ux[2] * vx[0] - ux[0] * vx[2]
    n = math.sqrt(nx * nx + ny * ny + nz * nz)
    return 0.0 if n == 0 else abs(nz) / n


def select_shells(shells, coords, cfg):
    """按 region 盒选单元；给了 pids 就按 PID 白名单。返回 [(kind, ns, pid, area, rho_mid)]。"""
    pids = set(cfg.get("pids") or [])
    box = cfg.get("region") or {}
    x0, x1 = box.get("x", [-1e9, 1e9])
    z0, z1 = box.get("z", [-1e9, 1e9])
    ymax = box.get("abs_y_max", 1e9)
    nz_min = box.get("nz_min", 0.0)
    rocker_y = box.get("rocker_y", 550.0)
    horiz_only = bool(box.get("horizontal_only", nz_min > 0))

    picked = []
    for kind, ns, pid in shells:
        if pids and pid not in pids:
            continue
        pts = [coords.get(n) for n in ns]
        if any(p is None for p in pts):
            continue
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        cz = sum(p[2] for p in pts) / len(pts)
        if pids:
            picked.append((kind, ns, pid, area_of(pts)))
            continue
        if not (x0 <= cx <= x1 and abs(cy) <= ymax and z0 <= cz <= z1):
            continue
        if horiz_only and abs(cy) < rocker_y and nz_min > 0:
            if normal_z_abs(pts) < nz_min:
                continue
        picked.append((kind, ns, pid, area_of(pts)))
    return picked


def material_groups(picked, pshell):
    """按底层 MAT1 分组（钢/铝不能混用同一层材料）。"""
    groups = {}
    for kind, ns, pid, a in picked:
        mid = pshell.get(pid, (1, 0.0))[0]
        groups.setdefault(mid, []).append((kind, ns, a))
    return groups


def inject_control(lines, cfg):
    """SOL 101 → SOL 200，加 I/O 段与 DESOBJ/DESGLB。返回 (行列表, 提示列表)。"""
    out, notes = [], []
    has_desobj = any(s.strip().upper().startswith("DESOBJ") for s in lines)
    for s in lines:
        u = s.strip().upper()
        if u in ("SOL 101", "SOL 200"):
            out.append("SOL 200")
            continue
        if u.startswith("CEND"):
            out.append("OUTPUT, H3D, LAST")
            out.append("OUTPUT, OPTI, LAST")
            out.append("DENSITY, OPTI, DES, TOPO, YES")
            out.append("DESGLB = 2")
            out.append("$")
            out.append(s)
            continue
        if (not has_desobj) and (u.startswith("STRESS") or u.startswith("DISPLACEMENT")):
            out.append(s)
            out.append("   DESOBJ = 1")
            has_desobj = True
            notes.append("DESOBJ 注入在第一个 OUTPUT 请求之后")
            continue
        out.append(s)
    if not has_desobj:
        notes.append("!! 没找到 SUBCASE 内的输出请求，DESOBJ 未注入，需手工补")
    return out, notes


def build(cfg, lines, coords, pshell, mats, shells, max_eid):
    picked = select_shells(shells, coords, cfg)
    if not picked:
        raise SystemExit("选定区域为空：检查 region/pids，或确认节点坐标是否读到了")
    groups = material_groups(picked, pshell)

    pid0 = int(cfg.get("first_overlay_pid", 9001))
    pid_of_mid = {mid: pid0 + i for i, mid in enumerate(sorted(groups))}
    clash = set(pid_of_mid.values()) & set(pshell)
    if clash:
        raise SystemExit("overlay PSHELL 与原模型撞号：%s（改 first_overlay_pid）" % sorted(clash))

    t = float(cfg.get("overlay_thickness", 0.8))
    volfrac = float(cfg.get("volume_fraction", 0.1))
    mindim = float(cfg.get("mindim", 20.0))
    desmax = int(cfg.get("desmax", 8))

    body, notes = inject_control(lines, cfg)
    out, eid = [], max_eid
    for s in body:
        if s.strip().upper() == "ENDDATA":
            for mid in sorted(groups):
                out.append(f8("PSHELL") + f8(pid_of_mid[mid]) + f8(int(mid)) + f8(t))
            for mid in sorted(groups):
                for kind, ns, _a in groups[mid]:
                    eid += 1
                    out.append(f8(kind) + f8(eid) + f8(pid_of_mid[mid])
                               + "".join(f8(n) for n in ns))
            out.append("$ ---- overlay topology design domain ----")
            plist = [pid_of_mid[m] for m in sorted(groups)]
            for i in range(0, len(plist), 6):
                out.append(f8("DTPL") + f8(i // 6 + 1) + f8("PSHELL")
                           + "".join(f8(p) for p in plist[i:i + 6]))
                out.append(f8("+") + f8("MEMBSIZ") + f8(mindim))
            out.append("DRESP1,1,comp,COMP")
            out.append("DRESP1,2,volfrac,VOLFRAC")
            out.append("DCONSTR,2,2,,%s" % volfrac)
            out.append("DOPTPRM,DESMAX,%d" % desmax)
            out.append(s)
            continue
        out.append(s)
    return out, dict(picked=picked, groups=groups, pid_of_mid=pid_of_mid,
                     max_eid_old=max_eid, max_eid_new=eid, notes=notes,
                     thickness=t, volfrac=volfrac, mindim=mindim, desmax=desmax)


def self_check(path, info, shell_node_map):
    """回读生成的 deck，核对共节点/编号/卡片宽度。返回问题列表。"""
    problems = []
    lines = read_deck(path)
    overlay_pids = set(info["pid_of_mid"].values())
    seen, dup = set(), set()
    n_new = 0
    dtpl = []
    for s in lines:
        k = s[:8].strip().upper()
        if k in SHELL_CARDS:
            try:
                eid, pid = int(s[8:16]), int(s[16:24])
            except Exception:
                continue
            if pid in overlay_pids:
                n_new += 1
                if eid in seen:
                    dup.add(eid)
                seen.add(eid)
                ns = tuple(int(s[i:i + 8]) for i in range(24, 56, 8))
                ns = tuple(x for x in ns if x)
                if shell_node_map.get(eid) and shell_node_map[eid] != ns:
                    problems.append("单元 %d 的节点变了（不是复用原节点）" % eid)
        elif k == "DTPL":
            dtpl.append(s)
            if len(s) > 80:
                problems.append("DTPL 超过 80 列：%r" % s)
            pids = [v for v in (s[i:i + 8].strip() for i in range(24, 80, 8)) if v]
            if len(pids) > 6:
                problems.append("DTPL 单卡 PID 超过 6 个：%d" % len(pids))
        elif k == "PSHELL" and len(s) > 24:
            try:
                pid = int(s[8:16])
            except Exception:
                continue
            if pid in overlay_pids:
                # PID/MID/T 之后必须全空：一旦有 MID2 或 T0，最小厚度就不一定是 0
                if s[32:].strip():
                    problems.append("PSHELL %d 第 4 字段之后还有内容：%r" % (pid, s[32:].strip()))

    if dup:
        problems.append("overlay 单元号重复：%s" % sorted(dup)[:5])
    if n_new != len(info["picked"]):
        problems.append("回读 overlay 单元 %d 个，预期 %d 个" % (n_new, len(info["picked"])))
    if not dtpl:
        problems.append("没有 DTPL 卡片")
    return problems, dict(n_new=n_new, dtpl=len(dtpl))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--out", default=None)
    ap.add_argument("--dry-run", action="store_true", help="只打印选域统计，不写盘")
    ap.add_argument("--no-check", action="store_true", help="跳过写盘后的自检")
    a = ap.parse_args(argv)

    cfg = json.load(open(a.config, encoding="utf-8"))
    model = cfg["model"]
    dst = a.out or cfg.get("out")
    if not dst:
        raise SystemExit("没有输出路径：加 --out 或在 config 里写 out")
    lines = read_deck(model)
    coords, pshell, mats, shells, max_eid = scan(lines)

    picked = select_shells(shells, coords, cfg)
    if not picked:
        raise SystemExit("选定区域为空：检查 region/pids")
    groups = material_groups(picked, pshell)
    area = sum(x[3] for x in picked)
    t = float(cfg.get("overlay_thickness", 0.8))
    mass_kg = 0.0
    for mid, rows in groups.items():
        a_mm2 = sum(r[2] for r in rows)
        rho = mats.get(mid, 0.0)              # tonne/mm^3
        mass_kg += a_mm2 * t * rho * 1e3
    print("模型 %s：GRID %d，壳单元 %d，最大单元号 %d" %
          (os.path.basename(model), len(coords), len(shells), max_eid))
    print("选定 %d 个单元（%.2f m2），按材料分 %d 组%s" %
          (len(picked), area / 1e6, len(groups),
           "" if mats else "（没读到 MAT1 密度，质量不计）"))
    print("加强层 t=%.2f mm，全保留时约 %.1f kg；体积分数 %.2f -> 约 %.1f kg" %
          (t, mass_kg, float(cfg.get("volume_fraction", 0.1)),
           mass_kg * float(cfg.get("volume_fraction", 0.1))))

    if a.dry_run:
        print("dry-run：不写盘")
        return 0

    out, info = build(cfg, lines, coords, pshell, mats, shells, max_eid)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "w", encoding="ascii", errors="ignore") as fh:
        fh.write("\n".join(out) + "\n")
    for n in info["notes"]:
        print("  note: " + n)
    print("deck -> %s（%.1f MB，+%d 单元）" %
          (dst, os.path.getsize(dst) / 1e6, len(info["picked"])))

    node_map = {}
    for mid, rows in info["groups"].items():
        for kind, ns, _a in rows:
            node_map.setdefault(mid, None)
    # 单元号 -> 节点，供自检比对
    eid_map = {}
    next_eid = info["max_eid_old"]
    for mid in sorted(info["groups"]):
        for kind, ns, _a in info["groups"][mid]:
            next_eid += 1
            eid_map[next_eid] = tuple(ns)

    problems, stats = ([], {}) if a.no_check else self_check(dst, info, eid_map)

    summary = dict(model=model, out=dst, selected=len(info["picked"]),
                   area_m2=round(area / 1e6, 4), mass_full_kg=round(mass_kg, 2),
                   thickness=t, volume_fraction=float(cfg.get("volume_fraction", 0.1)),
                   mass_budget_kg=round(mass_kg * float(cfg.get("volume_fraction", 0.1)), 2),
                   mindim=float(cfg.get("mindim", 20.0)), desmax=int(cfg.get("desmax", 8)),
                   overlay_pids={str(m): p for m, p in info["pid_of_mid"].items()},
                   max_eid_old=info["max_eid_old"], max_eid_new=info["max_eid_new"],
                   region=cfg.get("region"), pids=cfg.get("pids"),
                   self_check=stats, problems=problems)
    side = os.path.splitext(dst)[0] + "_summary.json"
    json.dump(summary, open(side, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print("摘要 -> %s" % side)

    if problems:
        for p in problems:
            print("!! " + p, file=sys.stderr)
        return 2
    if not a.no_check:
        print("自检通过：%d 个 overlay 单元共用原节点，%d 张 DTPL，T0=0" %
              (stats["n_new"], stats["dtpl"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
