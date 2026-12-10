#!/usr/bin/env python
"""把 <job>.0.sens 解析成 CSV：原始偏导 + 派生的刚度/质量指标。

.sens 没有表头 —— 响应名优先从同名 .slk（`"NAME - TYPE"`）里取；取不到再用 config
推断（块序 = 目标 MASS + 各工况的合成响应 KTOR/KBEND，2026-12-10 实测就是这个顺序），
最后才按量级猜。块序 = 响应顺序；行序 = DESVAR 顺序（= PSHELL 在 deck 里出现的顺序）。

踩过的坑（2026-12-10）：
  * `.slk` 里会列出**全部**响应，但 `.sens` 只写「目标 + 约束」那些（实测：4 个位移响应
    一个块都没有，只有 MASS 和 KTOR）。所以块名要用 config 里"实际会成块"的那份来对，
    按条数硬对齐会把 dK 当成 dM。
  * 符号归一以前用 `neg >= 0.9*len(vals)`，可薄弱件灵敏度常常**正好为 0.0**，
    25 件里 6 个 0 就让归一失效、报告整篇变负数。改成按非零项统计。

用法:
    python parse_sens.py <job.0.sens> --model model.nas --config config.json [--out res.csv]
"""
import argparse, csv, json, math, os, re, sys

NEXP = re.compile(r"^([-+]?[0-9.]+)([-+][0-9]+)$")
SLK_NAME = re.compile(r'C;K"([A-Za-z0-9_]+) - [A-Z]+"')


def fl(s):
    s = s.strip()
    if not s:
        return 0.0
    s = s.replace("D", "E").replace("d", "e")
    if "E" not in s and "e" not in s:
        m = NEXP.match(s)
        if m:
            s = m.group(1) + "E" + m.group(2)
    return float(s)


def parse_blocks(path):
    blocks, cur = [], []
    for line in open(path, "r", errors="replace"):
        s = line.strip()
        if not s:
            if cur:
                blocks.append(cur)
                cur = []
            continue
        cur.append(float(s))
    if cur:
        blocks.append(cur)
    return blocks


def names_from_slk(slk):
    """从 SYLK 里按列顺序取 'NAME - TYPE' 形式的响应名。"""
    if not os.path.exists(slk):
        return []
    raw = open(slk, encoding="latin-1", errors="replace").read()
    return [m.group(1) for m in SLK_NAME.finditer(raw)]


def expected_names(cfg):
    """deck 里真正会写进 .sens 的响应顺序。

    stiffness 目标模式（默认单工况）：合成响应带 NEG 前缀，并且是**唯一**的块
    （目标只有 MASS 时才额外有一块 MASS；实测目标 + 约束才成块）。
    """
    mode = cfg.get("objective", "auto")
    if mode == "auto":
        mode = "stiffness" if len(cfg.get("cases", [])) == 1 else "mass"
    out = ["MASS"] if mode == "mass" else []
    for case in cfg.get("cases", []):
        base = "KTOR" if case.get("type") == "torsion" else "KBEND"
        out.append(("NEG" + base) if mode == "stiffness" else base)
    return out


def guess_names(blocks):
    out = []
    for b in blocks:
        m = max(abs(v) for v in b)
        if m < 0.2:
            out.append("MASS")
        elif m > 1e4:
            out.append("STIFF")
        else:
            out.append("DISP")
    seen, res = {}, []
    for n in out:
        seen[n] = seen.get(n, 0) + 1
        res.append(n if seen[n] == 1 else "%s%d" % (n, seen[n]))
    return res


def read_pshell(model):
    out = []
    with open(model, "r", errors="replace", newline="") as fh:
        for raw in fh:
            line = raw.rstrip("\r\n")
            if line[:8].rstrip() == "PSHELL":
                try:
                    pid = int(line[8:16])
                    t = fl(line[24:32])
                except ValueError:
                    continue
                if t > 0:
                    out.append((pid, t))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("sens")
    ap.add_argument("--model", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--inspect", default=None,
                    help="inspect_model.py 的 --json 产出；.sens 里没有 MASS 块时用它算 dM")
    a = ap.parse_args(argv)

    cfg = json.load(open(a.config, encoding="utf-8"))
    ps = read_pshell(a.model)
    pids_filter = cfg.get("design_vars", {}).get("pids")
    if pids_filter:
        keep = set(int(x) for x in pids_filter)
        ps = [(p, t) for p, t in ps if p in keep]
    n_dv = len(ps)

    blocks = parse_blocks(a.sens)
    if any(len(b) != n_dv for b in blocks):
        print("!! 块尺寸 %s 与设计变量数 %d 不一致" % ([len(b) for b in blocks], n_dv))
        print("   检查：是否存在被过滤掉的 PSHELL（T<=0）、或 deck 与 model 不匹配")

    slk = os.path.splitext(a.sens)[0] + ".slk"
    names = names_from_slk(slk)
    if len(names) != len(blocks):
        cand = expected_names(cfg)
        if len(cand) == len(blocks):
            if names:
                print("   .slk 列了 %d 个响应、.sens 只有 %d 块（只有目标+约束会成块）"
                      % (len(names), len(blocks)))
                print("   按 config 推断：%s" % cand)
            names = cand
        else:
            print("   响应名对不上（.slk %s / config %s / 块数 %d）→ 按量级推断"
                  % (names, cand, len(blocks)))
            names = guess_names(blocks)
    print("响应块：%s" % names)

    comp_key = None
    comp_name = None
    for nm in names:
        if nm.upper().replace("NEG", "") == "KTOR":
            comp_key, comp_name = "dK_Nmdeg_per_mm", nm
            break
        if nm.upper().replace("NEG", "") == "KBEND":
            comp_key, comp_name = "dKB_N_per_mm", nm
            break
    # NEGKTOR 是"目标 = 最小化负刚度"，块里的符号与 dK 相反
    comp_sign = -1.0 if (comp_name or "").upper().startswith("NEG") else 1.0

    # 质量灵敏度：MASS 块优先；没有就用 --inspect 的几何质量（mass ∝ t，dM = m/t 是精确值）
    mass_by_pid = {}
    if a.inspect and os.path.exists(a.inspect):
        ins = json.load(open(a.inspect, encoding="utf-8"))
        for r in ins.get("pids", []):
            mass_by_pid[int(r["pid"])] = (float(r["mass_kg"]), float(r["t"]))
    total_mass = sum(v[0] for v in mass_by_pid.values()) if mass_by_pid else None

    rows = []
    for k, (pid, t) in enumerate(ps):
        rec = dict(desvar=k + 1, pid=pid, t=t)
        for nm, blk in zip(names, blocks):
            if k < len(blk):
                rec["d_%s" % nm] = blk[k]
        dm = None
        for nm, blk in zip(names, blocks):
            if nm.upper().startswith("MASS") and k < len(blk):
                dm = blk[k] * 1000.0                     # t/mm -> kg/mm
                rec["dM_src"] = "sens"
        if dm is None and pid in mass_by_pid:
            m, t = mass_by_pid[pid]
            dm = m / t if t else 0.0                     # 精确：mass = A·t·ρ
            rec["dM_src"] = "geom"
        if dm:
            rec["dM_kg_per_mm"] = round(dm, 6)
        if comp_key == "dK_Nmdeg_per_mm" and comp_name:
            dk = comp_sign * blocks[names.index(comp_name)][k]
            conv = (math.pi / 180.0) / 1000.0            # N.mm/rad -> N.m/deg
            rec["dK_Nmdeg_per_mm"] = round(dk * conv, 3)
            if dm:
                rec["dK_per_kg"] = round(dk * conv / dm, 1)
        elif comp_key == "dKB_N_per_mm" and comp_name:
            dk = comp_sign * blocks[names.index(comp_name)][k]
            rec["dKB_N_per_mm"] = round(dk, 4)           # N/mm per mm
            if dm:
                rec["dKB_per_kg"] = round(dk / dm, 1)
        rows.append(rec)

    # 符号归一：若非零项几乎全部同号为负（载荷方向所致），统一取正，使"正 = 加厚变刚"。
    # 注意：弱件灵敏度常常正好为 0.0，统计时必须排除零项，否则归一被 0 稀释掉。
    if comp_key:
        vals = [r[comp_key] for r in rows]
        nz = [v for v in vals if abs(v) > 1e-12]
        neg = sum(1 for v in nz if v < 0)
        if nz and neg >= 0.9 * len(nz):
            for r in rows:
                r[comp_key] = round(-r[comp_key], 6)
                if "dK_per_kg" in r:
                    r["dK_per_kg"] = -r["dK_per_kg"]
                if "dKB_per_kg" in r:
                    r["dKB_per_kg"] = -r["dKB_per_kg"]
            print("!! .sens 里 %d/%d 项 dK 为负（fl/fr 与载荷方向配反所致），已统一取正："
                  "正 = 加厚变刚" % (neg, len(nz)))

    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.sens)), "sens_rank.csv")
    keys = list(rows[0])
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)

    # 基线刚度（从 .out 的 RETAINED RESPONSES 表里读，KTOR 的单位是 N·mm/rad）
    k0 = None
    job = re.sub(r"\.\d+\.sens$", "", os.path.basename(a.sens))
    outf = os.path.join(os.path.dirname(a.sens), job + ".out")
    if os.path.exists(outf):
        txt = open(outf, errors="replace").read()
        m = re.search(r"EQATN\s+(?:(?:NEG)?)KTOR\s+\d+\s+--\s+--\s+([-+]?[0-9.]+E[-+][0-9]+)", txt)
        if m:
            k0 = abs(float(m.group(1))) * (math.pi / 180.0) / 1000.0
    print("基线刚度 K0 = %s N·m/deg" % ("%.0f" % k0 if k0 else "未读到（看 .out）"))

    meta = dict(sens=os.path.abspath(a.sens), csv=os.path.abspath(out), k0=k0,
                mass_kg=total_mass,
                n_dv=n_dv, responses=names, comp_key=comp_key,
                comp_sign=comp_sign,
                cases=[c.get("label") for c in cfg.get("cases", [])])
    meta_path = os.path.join(os.path.dirname(os.path.abspath(out)), "sens_meta.json")
    json.dump(meta, open(meta_path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("wrote", meta_path)

    key = comp_key or keys[-1]
    rows.sort(key=lambda r: -abs(r[key]))
    print("\nTop 10（按 %s）:" % key)
    for r in rows[:10]:
        print("  PID %5d t=%.2f  %s=%+10.2f  dM=%s kg/mm" %
              (r["pid"], r["t"], key, r[key], r.get("dM_kg_per_mm")))
    print("\nwrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
