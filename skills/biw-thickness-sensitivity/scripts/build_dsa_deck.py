#!/usr/bin/env python
"""按 config.json 生成 OptiStruct SOL 200 灵敏度(DSA) deck，并做卡片自检。

用法:
    python build_dsa_deck.py config.json [--out st.fem] [--force] [--check-only]

生成的卡片全部按 Nastran 8 列固定格式对齐，并在写盘前逐行校验（列宽 ≤72）。

关于输入模型（踩过的坑，2026-12-10 实测）：
    以前把模型整段抄进 BEGIN BULK，模型自带 case control 时（`SOL 101 / CEND /
    SUBCASE / BEGIN BULK`）会得到**两个** BEGIN BULK，OptiStruct 直接
    `ERROR #2452 BEGIN BULK repeated in the input file` 停机。现在只取
    BEGIN BULK 之后的 bulk 段，并丢掉会与本工具生成的编号撞车的工况卡
    （SPC/SPC1/SPCADD/FORCE/MOMENT/LOAD/PLOAD*），丢掉的都记进 `dropped_case_cards`。
"""
import argparse, json, os, re, sys

NEXP = re.compile(r"^([-+]?[0-9.]+)([-+][0-9]+)$")

# 会被本工具重新生成、必须从模型里剔掉的工况卡
DROP_CARDS = ("SPC", "SPC1", "SPCADD", "FORCE", "MOMENT", "LOAD", "PLOAD",
              "PLOAD1", "PLOAD2", "PLOAD4", "TEMPD", "TEMPERATURE")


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


def sci8(v):
    """8 字符科学计数，精度逐级降到装得下（`%.3e` 写出来是 9 字符，会串位）。"""
    for p in (3, 2, 1, 0):
        s = "%.*e" % (p, v)
        if len(s) <= 8:
            return s.rjust(8)
    return ("%.0e" % v).rjust(8)[-8:]


def f8(v):
    """8 字符实数字段：逐级降精度直到装得下；否则转科学计数。"""
    for p in (6, 5, 4, 3, 2, 1):
        s = "%.*g" % (p, v)
        if len(s) <= 8:
            return s.rjust(8)
    return sci8(v)


def f8r(v):
    """8 字符实数字段，**保证带小数点**。

    踩过的坑：`f8(1.0)` 写出 `"       1"`，DCONSTR 的下界就成了整数，OptiStruct 拿它
    当 TABLEDi 编号（`ERROR 14 Missing TABLEDi #1`）。实数字段一律走这里。
    """
    for p in (6, 5, 4, 3, 2, 1):
        s = "%.*g" % (p, v)
        if "e" in s or "E" in s:
            return s.rjust(8) if len(s) <= 8 else sci8(v)
        if "." not in s:
            s += ".0"
        if len(s) <= 8:
            return s.rjust(8)
    return sci8(v)


def f8i(v):
    return str(int(v)).rjust(8)


def f8s(s):
    return s.ljust(8)[:8]


def card_name(line):
    return line[:8].strip()


def is_begin_bulk(line):
    # "BEGIN BULK" 的前 8 列是 "BEGIN BU"，不能按 8 列字段名判
    return line.upper().startswith("BEGIN BULK")


def is_case_control(line):
    up = line.upper().lstrip()
    return (up.startswith("SOL ") or up.startswith("SOL\t") or up.startswith("CEND")
            or up.startswith("SUBCASE") or up.startswith("TITLE") or up.startswith("LABEL")
            or up.startswith("SUBTITLE") or up.startswith("DESOBJ") or up.startswith("DESSUB")
            or up.startswith("SENSITIVITY") or up.startswith("SENSOUT") or up.startswith("OUTPUT")
            or up.startswith("SPC =") or up.startswith("LOAD =") or up.startswith("MPC =")
            or up.startswith("METHOD") or up.startswith("ANALYSIS"))


def _scan(path, need_nodes):
    """扫一遍模型：PSHELL 表、需要的 GRID 坐标、bulk 段起点、被剔除的卡统计。

    返回 (pshell, coords, has_case_control, skip_to_bulk, dropped)
    `skip_to_bulk` 是 BEGIN BULK 首行的 1-based 行号；没有就是 0（纯 bulk deck）。
    """
    pshell = []
    coords = {}
    dropped = {}
    skip_to_bulk = 0
    has_case_control = False
    with open(path, "r", errors="replace", newline="") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.rstrip("\r\n")
            if not line:
                continue
            c = card_name(line)
            if is_begin_bulk(line):
                if not skip_to_bulk:
                    skip_to_bulk = n
                    has_case_control = True
                continue
            if is_case_control(line):
                has_case_control = True
            if c == "PSHELL":
                try:
                    pid = int(line[8:16])
                    t = fl(line[24:32])
                except ValueError:
                    continue
                if t > 0:
                    pshell.append((pid, t))
            elif c == "GRID" and need_nodes:
                try:
                    gid = int(line[8:16])
                except ValueError:
                    continue
                if gid in need_nodes:
                    coords[gid] = (fl(line[24:32]), fl(line[32:40]), fl(line[40:48]))
            elif c in DROP_CARDS:
                dropped[c] = dropped.get(c, 0) + 1
    return pshell, coords, has_case_control, skip_to_bulk, dropped


def read_pshell(model):
    return _scan(model, None)[0]


def node_ids(cfg):
    need = set()
    for case in cfg["cases"]:
        for nid in (case.get("measure") or {}).values():
            need.add(int(nid))
        fixes = case.get("fix")
        fixes = [fixes] if isinstance(fixes, dict) else (fixes or [])
        for fx in fixes:
            for nid in fx.get("nodes", []):
                need.add(int(nid))
        for ld in case.get("load", []):
            need.add(int(ld["node"]))
    return need


def torque_from_loads(case, coords):
    """绕 x 轴的力矩 Mx = Σ (y·Fz − z·Fy)，单位 N·mm。

    不能再用 `F·L²`：一个工况里每侧可能有 2 个加载点（class5 副车架就是），
    取 load[0] 的力会把扭矩算成一半。这里按真实坐标求和，任意布点都对。
    """
    mx = 0.0
    for ld in case["load"]:
        nid = int(ld["node"])
        if nid not in coords:
            raise SystemExit("load 节点 %s 不在 GRID 里" % nid)
        _x, y, z = coords[nid]
        mx += y * float(ld.get("fz", 0.0)) - z * float(ld.get("fy", 0.0))
    return mx


def total_load(case):
    return sum(abs(float(ld.get("fz", 0.0))) + abs(float(ld.get("fy", 0.0)))
               + abs(float(ld.get("fx", 0.0))) for ld in case["load"])


def objective_mode(cfg):
    """auto: 单工况 → stiffness（自足，不要基线）；多工况 → mass（只能一个目标）。"""
    mode = cfg.get("objective", "auto")
    if mode == "auto":
        return "stiffness" if len(cfg["cases"]) == 1 else "mass"
    if mode not in ("stiffness", "mass"):
        raise SystemExit("objective 只能是 auto/stiffness/mass，收到 %s" % mode)
    return mode


def qname(base, label, mode):
    """合成响应的标签：stiffness 模式下带 NEG 前缀，.sens 的符号可以自解释。"""
    return ("NEG" + base) if mode == "stiffness" else base


def qsgn(mode):
    return -1.0 if mode == "stiffness" else 1.0


def spc_dof(case):
    """工况里被约束的节点 → 自由度集合，用来预判哪些位移响应不会单独成块。"""
    out = {}
    fixes = case.get("fix")
    fixes = [fixes] if isinstance(fixes, dict) else (fixes or [])
    for fx in fixes:
        dof = str(fx.get("dof", "123456"))
        for nid in fx.get("nodes", []):
            out.setdefault(int(nid), set()).update(dof)
    return out


def emit_case_cards(cfg, grid_ids, rid, lines, torsion_C, mode):
    """位移响应 + 刚度 DRESP2 + 约束。返回 (next_rid, dsid, warnings)。

    mode="stiffness"：合成响应取负号（NEGKTOR）并作为目标——不需要基线 K 就能被 .sens 保留；
    mode="mass"     ：目标是最小化 MASS，合成响应靠 DCONSTR 保留，约束必须贴近基线才 active。
    """
    disp_ids = {}
    rid2 = {}
    eqid = {}
    warnings = []

    lines.append("DRESP1  " + f8i(1) + f8s("MASS") + f8s("MASS"))

    for case in cfg["cases"]:
        blocked = spc_dof(case)
        for key in case.get("measure", {}):
            nid = int(case["measure"][key])
            if nid not in grid_ids:
                raise SystemExit("measure 节点 %s=%s 不在 GRID 里" % (key, nid))
            if "3" in blocked.get(nid, ()):
                warnings.append(
                    "measure %s=%d 的 TZ 被 SPC 约束，这个位移响应不会出现在 .sens 里"
                    "（刚度仍由 KTOR 合成）" % (key, nid))
            disp_ids[(case["label"], key)] = rid
            lines.append("DRESP1  " + f8i(rid) + f8s(key.upper()) + f8s("DISP")
                         + " " * 8 + " " * 8 + f8i(3) + " " * 8 + f8i(nid))
            rid += 1

    for i, case in enumerate(cfg["cases"]):
        t = case["type"]
        lab = case["label"]
        eqid[lab] = i + 1
        rid2[lab] = 20 + i
        if t == "torsion":
            if torsion_C is None:
                raise SystemExit("torsion 工况缺力矩基准（load 节点坐标读不到）")
            # DEQATN: 卡名占 8 列，ID 占 9-16 列，方程从第 17 列起
            lines.append(f8s("DEQATN") + f8i(eqid[lab])
                         + "%s(FL,FR,RL,RR)=%.5E/((FR-FL)-(RR-RL))"
                         % (qname("KTOR", lab, mode), qsgn(mode) * torsion_C))
            lines.append("DRESP2  " + f8i(rid2[lab])
                         + f8s(qname("KTOR", lab, mode)) + f8i(eqid[lab]))
            lines.append("+" + " " * 7 + f8s("DRESP1")
                         + f8i(disp_ids[(lab, "fl")]) + f8i(disp_ids[(lab, "fr")])
                         + f8i(disp_ids[(lab, "rl")]) + f8i(disp_ids[(lab, "rr")]))
        elif t == "bend":
            f = total_load(case)
            if f <= 0:
                raise SystemExit("bend 工况的载荷为 0")
            lines.append(f8s("DEQATN") + f8i(eqid[lab])
                         + "%s(ML,MR)=%.5E/((ML+MR)/2)"
                         % (qname("KBEND", lab, mode), qsgn(mode) * (-f)))
            lines.append("DRESP2  " + f8i(rid2[lab])
                         + f8s(qname("KBEND", lab, mode)) + f8i(eqid[lab]))
            lines.append("+" + " " * 7 + f8s("DRESP1")
                         + f8i(disp_ids[(lab, "ml")]) + f8i(disp_ids[(lab, "mr")]))
        else:
            raise SystemExit("未知工况类型 %s" % t)

    # 约束：只在 mass 目标模式下给。下界必须落在 8 字符字段内且带小数点。
    # KTOR(N·m/deg) 与 KBEND(N/mm) 单位不同、量级差几个数量级，**不能共用一个下限**：
    # 多工况时每个工况的下界从 constraints.lower_by_case.<LABEL> 取，缺一个就报错。
    dcon = []
    if mode == "mass":
        cons = cfg.get("constraints", {})
        per_case = cons.get("lower_by_case") or {}
        scalar = cons.get("lower")
        dcid = 31
        for case in cfg["cases"]:
            lab = case["label"]
            if lab in per_case:
                bound = float(per_case[lab])
            elif len(cfg["cases"]) == 1:
                # 单工况保留旧行为：没给就用 1.0（等于约束永不 active，上面已警告）
                bound = float(scalar) if scalar is not None else 1.0
            else:
                raise SystemExit(
                    "工况 %s 没有刚度下限：多工况必须用 constraints.lower_by_case.%s "
                    "（各工况单位不同，不能共用一个标量）。参考值取该工况基线刚度×0.995"
                    % (lab, lab))
            lines.append("DCONSTR " + f8i(dcid) + f8i(rid2[lab]) + f8r(bound))
            dcon.append(dcid)
            dcid += 1
        lines.append("DCONADD " + f8i(30) + "".join(f8i(i) for i in dcon))
    return rid, 30, warnings


def build(cfg, out, force=False):
    model = cfg["model"]
    if not os.path.exists(model):
        raise SystemExit("模型不存在: %s" % model)
    if os.path.exists(out) and not force:
        raise SystemExit("输出已存在（用 --force 覆盖）: %s" % out)

    need = node_ids(cfg)
    ps, coords, has_ctrl, skip_to_bulk, dropped = _scan(model, need)
    grid_ids = set(coords)
    missing = sorted(need - grid_ids)
    if missing:
        raise SystemExit("这些节点不在模型 GRID 里: %s" % missing[:10])

    dv = cfg.get("design_vars", {})
    lo_f = dv.get("lo_factor", 0.8)
    hi_f = dv.get("hi_factor", 1.2)
    min_t = dv.get("min_t", 0.0)
    pids_filter = dv.get("pids")
    if pids_filter:
        keep = set(int(x) for x in pids_filter)
        ps = [(p, t) for p, t in ps if p in keep]
    if not ps:
        raise SystemExit("模型里没有可用的 PSHELL（T>0）")
    bounds = {}
    for pid, t in ps:
        lo = max(lo_f * t, min_t if min_t else 0.0)
        bounds[pid] = (lo, hi_f * t)

    # ---- 扭矩基准：由载荷与坐标算出
    tors = next((c for c in cfg["cases"] if c["type"] == "torsion"), None)
    torsion_C = None
    torque = None
    warnings = []
    if tors is not None:
        mx = torque_from_loads(tors, coords)
        torque = abs(mx)
        if torque <= 0:
            raise SystemExit("扭转工况的力矩为 0（检查 load 方向与节点 y/z 坐标）")
        torsion_C = torque * float(tors["arm_mm"])
        # 符号自检：位移方向≈与所加力同号，所以 sign(FR−FL) ≈ sign(fz_fr − fz_fl)。
        # 配反了 K 会算成负数（.sens 里一整块负值），parse_sens 虽然会自动取正，
        # 但那是在"猜"，这里先提醒一句更省事。
        meas = tors.get("measure", {})
        fz = {int(ld["node"]): float(ld.get("fz", 0.0)) for ld in tors["load"]}
        fl, fr = int(meas.get("fl", 0)), int(meas.get("fr", 0))
        if fl in fz and fr in fz:
            d_fz = fz[fr] - fz[fl]
            if abs(d_fz) < 1e-9:
                raise SystemExit("fl 与 fr 的载荷一样（%s/%s）：两点的相对位移≈0，"
                                 "KTOR 会被 0 除。请换成一左一右、方向相反的两个点"
                                 % (fl, fr))
            if d_fz * mx < 0:
                warnings.append(
                    "fl/fr 与载荷方向配反：KTOR 会算成负数（|K| 不受影响）。"
                    "建议把 measure 的 fl/fr 对调")

    mode = objective_mode(cfg)
    if mode == "stiffness" and len(cfg["cases"]) > 1:
        raise SystemExit(
            "多工况 + objective=stiffness 未支持：DESOBJ 只能指向一个响应，其余工况的刚度"
            "不会写进 .sens（只有目标+约束才成块），等于静默只优化第一个工况。"
            "改用 objective=mass 并给 constraints.lower_by_case（各工况各自的下限），"
            "或拆成单工况分别跑。")
    if mode == "mass":
        cons = cfg.get("constraints", {})
        missing = [c["label"] for c in cfg["cases"]
                   if c["label"] not in (cons.get("lower_by_case") or {})]
        if missing and len(cfg["cases"]) > 1:
            raise SystemExit(
                "多工况缺约束下限：%s。用 constraints.lower_by_case.<LABEL> 分别给"
                "（各工况单位不同，不能共用一个标量）" % missing)
        if missing:
            warnings.append(
                "objective=mass 且没给 constraints.lower：下界默认远低于基线，"
                "KTOR 多半不会被 .sens 输出（实测如此）。给 constraints.lower，"
                "或改用默认的 objective=stiffness")
    obj_id = 1 if mode == "mass" else 20


    L = []
    L.append("$")
    L.append("$ %s - thickness DSA (SOL 200), generated by biw-thickness-sensitivity"
             % cfg.get("title", "BIW sensitivity"))
    L.append("$ units: mm, N, t, s")
    L.append("$")
    L.append("SOL 200")
    L.append("CEND")
    if mode == "mass":
        # MASS 是"整模型"响应，实测必须写在第一个 SUBCASE **之前**；
        # 反过来，指向含 DISP 的 DRESP2 的目标必须写进子工况。两者都报 #557，
        # 但措辞相反："not referenced above the first SUBCASE" / "not referenced
        # from within a static SUBCASE"。
        L.append("DESOBJ(MIN) = %d" % obj_id)
    L.append("TITLE = %s" % cfg.get("title", "BIW DSA"))
    dsub = 30
    for i, case in enumerate(cfg["cases"], start=1):
        L.append("SUBCASE %d" % i)
        L.append("   LABEL = %s" % case["label"])
        L.append("   ANALYSIS = STATICS")
        L.append("   SPC = %d" % (10 + i))
        L.append("   LOAD = %d" % (20 + i))
        if mode == "mass":
            L.append("   DESSUB = %d" % dsub)     # 只有 mass 模式才建了 DCONADD 30
        if i == 1 and mode == "stiffness":
            # 指向含 DISP 响应的 DRESP2，必须写在子工况里（#557 实测）
            L.append("   DESOBJ(MIN) = %d" % obj_id)
        if i == 1:
            L.append("   SENSITIVITY = ALL")
            L.append("   SENSOUT = %s" % cfg.get("output", {}).get("sens_frequency", "FL"))
            L.append("   OUTPUT  HGSENS  FL      ALL")
    L.append("BEGIN BULK")
    L.append("PARAM   CHECKEL NO")
    L.append("PARAM   AUTOSPC YES")
    L.append("DOPTPRM " + f8s("DESMAX") + f8i(cfg.get("desmax", 1)))

    # ---- 设计变量
    L.append("$ ---- design variables: %d PSHELL thickness, bounds %.2f-%.2f t0"
             % (len(ps), lo_f, hi_f))
    for i, (pid, t) in enumerate(ps, start=1):
        L.append("DESVAR  " + f8i(i) + f8s("DV%d" % i) + f8r(t)
                 + f8r(bounds[pid][0]) + f8r(bounds[pid][1]))
    for i, (pid, t) in enumerate(ps, start=1):
        L.append("DVPREL1 " + f8i(i) + f8s("PSHELL") + f8i(pid) + f8i(4) + f8r(0.0))
        L.append("+" + " " * 7 + f8i(i) + f8r(1.0))

    # ---- 响应 / 公式 / 约束
    _, dsub, w2 = emit_case_cards(cfg, grid_ids, 2, L, torsion_C, mode)
    warnings.extend(w2)

    # ---- 边界与载荷
    spc_id = 41
    for i, case in enumerate(cfg["cases"], start=1):
        fixes = case.get("fix")
        if isinstance(fixes, dict):
            fixes = [fixes]
        if not fixes:
            raise SystemExit("case %s 缺 fix" % case["label"])
        members = []
        for fx in fixes:
            nodes = [int(n) for n in fx.get("nodes", [])]
            dof = str(fx.get("dof", "123456"))
            if not nodes:
                raise SystemExit("case %s 的 fix.nodes 为空" % case["label"])
            for nid in nodes:
                if nid not in grid_ids:
                    raise SystemExit("fix 节点 %s 不在 GRID 里" % nid)
            L.append("SPC1    " + f8i(spc_id) + dof.rjust(8) + "".join(f8i(n) for n in nodes))
            members.append(spc_id)
            spc_id += 1
        L.append("SPCADD " + f8i(10 + i) + "".join(f8i(m) for m in members))
        for ld in case["load"]:
            nid = int(ld["node"])
            if nid not in grid_ids:
                raise SystemExit("load 节点 %s 不在 GRID 里" % nid)
            fx = float(ld.get("fx", 0.0))
            fy = float(ld.get("fy", 0.0))
            fz = float(ld.get("fz", 0.0))
            mag = (fx * fx + fy * fy + fz * fz) ** 0.5
            if mag == 0.0:
                raise SystemExit("load 节点 %s 的力为 0" % nid)
            L.append("FORCE   " + f8i(20 + i) + f8i(nid) + f8i(ld.get("cid", 0))
                     + f8r(mag) + f8r(fx / mag) + f8r(fy / mag) + f8r(fz / mag))

    # ---- 自检（只查本工具生成的行；模型行是它自己的账）
    bad = []
    for k, line in enumerate(L):
        if len(line) > 72 and not line.startswith("$"):
            bad.append((k, len(line), line[:70]))
    if bad:
        print("!! 超过 72 列的行：")
        for b in bad[:10]:
            print("   line %d len %d: %s" % b)
        raise SystemExit("列宽自检失败")

    # ---- 写盘：头 + 模型 bulk 段 + 生成卡
    wrote_model = 0
    with open(out, "w", encoding="ascii", errors="replace", newline="\n") as fh:
        for line in L:
            fh.write(line + "\n")
        with open(model, "r", errors="replace", newline="") as src:
            started = not skip_to_bulk
            for raw in src:
                line = raw.rstrip("\r\n")
                if not started:
                    if is_begin_bulk(line):
                        started = True
                    continue
                if not line:
                    continue
                up = line.upper()
                if up.startswith("$ENDDATA") or card_name(line) == "ENDDATA":
                    continue
                if card_name(line) in DROP_CARDS:
                    continue
                if is_case_control(line):
                    continue
                fh.write(line + "\n")
                wrote_model += 1
        fh.write("ENDDATA\n")

    return dict(out=out, n_dv=len(ps), n_lines=len(L) + wrote_model + 1, dsub=dsub,
                cases=[c["label"] for c in cfg["cases"]],
                model_bulk_lines=wrote_model,
                model_had_case_control=has_ctrl,
                dropped_case_cards=dropped,
                torque_Nmm=round(torque, 1) if torque is not None else None,
                arm_mm=(tors or {}).get("arm_mm"),
                ktor_constant_C=("%.5E" % torsion_C) if torsion_C is not None else None,
                warnings=warnings,
                size_mb=round(os.path.getsize(out) / 1048576, 1))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--out", default=None)
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 deck")
    ap.add_argument("--check-only", dest="check_only", action="store_true")
    a = ap.parse_args(argv)
    cfg = json.load(open(a.config, encoding="utf-8"))
    out = a.out or os.path.join(cfg.get("workdir", "."), "%s.fem" % cfg.get("jobname", "dsa"))
    if os.path.dirname(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
    info = build(cfg, out, force=a.force)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    if info["model_had_case_control"] or info["dropped_case_cards"]:
        print("注意：模型自带的 case control / 工况卡已剔除，只沿用几何与属性")
    if a.check_only:
        print("自检通过（未求解）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
