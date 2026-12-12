#!/usr/bin/env python
"""把 <job>.0.sens 解析成 CSV：原始偏导 + 派生的刚度/质量指标。

.sens 没有表头 —— 响应名优先从同名 .slk（`"NAME - TYPE"`）里取；对不上就用 config
推断（块序 = 目标 MASS + 各工况的合成响应 KTOR/KBEND，2026-12-10 实测就是这个顺序）。
**两者都对不上、或块长度与设计变量数不等时直接失败**：按量级猜名字会让 dK/dM 串位，
排序看着正常却全错。块序 = 响应顺序；行序 = DESVAR 顺序（= PSHELL 在 deck 里出现的顺序）。

符号不自动翻转：`NEGKTOR` 前缀已经自解释；fl/fr 配反只打印提示，要翻转就写
config 的 `response_sign=-1`（真实负灵敏度不能被统计规则洗成正的）。

踩过的坑（2026-12-10）：
  * `.slk` 里会列出**全部**响应，但 `.sens` 只写「目标 + 约束」那些（实测：4 个位移响应
    一个块都没有，只有 MASS 和 KTOR）。所以块名要用 config 里"实际会成块"的那份来对，
    按条数硬对齐会把 dK 当成 dM。
  * 曾经按"90% 为负就整体取正"归一：这会把真实的负灵敏度（加厚反而变柔）洗成正的。
    2026-12-12 起只提示不改符号，翻转必须显式 `response_sign`。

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
    bad = [len(b) for b in blocks if len(b) != n_dv]
    if bad:
        raise SystemExit(
            ".sens 块长度 %s 与设计变量数 %d 不一致：按行号对 PID 的映射会整体错位，"
            "不输出排序。检查被过滤掉的 PSHELL(T<=0)、design_vars.pids，或 deck 与 model 是否同一次"
            % (bad, n_dv))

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
            raise SystemExit(
                ".sens 有 %d 块，但 .slk 给出 %s、config 推断 %s —— 两者都对不上，"
                "无法确认块与响应的映射。按量级猜名字会让 dK/dM 串位，不输出排序。"
                "检查 .slk 是否上一次求解的残留（run_optistruct.py 应清理）、"
                "或 config 的 cases 与 deck 是否一致" % (len(blocks), names, cand))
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
    # 符号只来自两处：显式配置 response_sign，或响应名里的 NEG 前缀
    # （NEGKTOR = 目标取负刚度，块内符号与 dK 相反）。不再按统计结果翻转：
    # 真实的负灵敏度（加厚反而变柔）会被那种写法洗成正的。
    cfg_sign = cfg.get("response_sign")
    if cfg_sign is not None and float(cfg_sign) not in (1.0, -1.0):
        raise SystemExit("response_sign 只能是 +1 或 -1，收到 %r" % cfg_sign)
    name_sign = -1.0 if (comp_name or "").upper().startswith("NEG") else 1.0
    comp_sign = float(cfg_sign) if cfg_sign is not None else name_sign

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

    # 只提示、不改符号：90% 为负可能是 fl/fr 与载荷方向配反，也可能是真实的负灵敏度。
    # 让用户用 response_sign 显式决定，别让工具替物理做决定。
    if comp_key:
        nz = [v for v in (r[comp_key] for r in rows) if abs(v) > 1e-12]
        neg = sum(1 for v in nz if v < 0)
        if nz and neg >= 0.9 * len(nz):
            print("!! %d/%d 项 dK 为负：要么 fl/fr 与载荷方向配反（改测量点），要么这就是"
                  "真实的负灵敏度。确认后可用 config 的 response_sign=-1 显式翻转；"
                  "本工具不自动改符号。" % (neg, len(nz)))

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
            raw0 = float(m.group(1))
            k0 = abs(raw0) * (math.pi / 180.0) / 1000.0
            if raw0 < 0:
                print("!! .out 里 KTOR 为负：检查 fl/fr 与载荷方向；排序仍按 |K| 给出")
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
