#!/usr/bin/env python
"""BIW 刚度优化的编排层：G0 基线 → G1 候选件 → G2 叠层布局（G3 真实板+焊点不在本技能）。

它自己不建模、不算力学：只负责
  1. 把「同一套口径」（扭矩、座点、测量点、单位、基线 K）钉在一份 plan.json 里；
  2. 在两次交接处设卡：DSA 读回的 K0 与 G0 对不上就停；候选件不足就停；
  3. 生成下一阶段真正要跑的 config，并把每个阶段的产物路径与判据写回去。

子命令：
    init            写 plan.json（模型/扭矩/座点/预算 + 时间、git 版本）
    baseline        从 OptiStruct .out 读基线 K（compliance 或 KTOR），G0 门禁
    candidates      读 sens_rank.csv + sens_meta.json，选 Top-N（G1 门禁）
    overlay-config  按候选 PID 与 kg 预算生成叠层拓扑 config
    gate            复核某个阶段的门禁并给出通过/失败
    report          四阶段汇总 markdown（未收敛就明确写"不能当结论"）

单位约定：K 一律 N·m/deg；扭矩 N·m；模型 mm-tonne（密度 t/mm³）。
"""
import argparse
import csv
import datetime
import json
import math
import os
import re
import subprocess
import sys

SCHEMA = 1
DEG_PER_RAD = math.pi / 180.0

COMPLIANCE_RE = re.compile(r"Subcase\s+Compliance\s+Epsilon\s*\n\s*\d+\s+([-+0-9.Ee]+)")
COMPLIANCE_ANY = re.compile(r"^\s*1\s+([-+0-9.Ee]+)\s+[-+0-9.Ee]+\s*$", re.M)
KTOR_RE = re.compile(r"EQATN\s+(?:(?:NEG)?)KTOR\s+\d+\s+--\s+--\s+([-+0-9.Ee]+)")
DOF_RE = re.compile(r"Total # of Degrees of Freedom\s*:\s*([0-9]+)")


def die(msg):
    raise SystemExit(msg)


def k_from_compliance(c_nmm, t_nmm):
    """纯扭：C = ½Fᵀu = ½Tθ → K = T²/(2C)。"""
    if c_nmm <= 0:
        die("Compliance 非正（%.6g）：载荷或约束没生效" % c_nmm)
    k_nmm_rad = (t_nmm ** 2) / (2.0 * c_nmm)
    return k_nmm_rad * 1e-3 * DEG_PER_RAD


def k_from_ktor(v_nmm_rad):
    return abs(v_nmm_rad) * 1e-3 * DEG_PER_RAD


def load_plan(path):
    if not os.path.exists(path):
        die("plan 不存在：%s（先跑 plan.py init）" % path)
    plan = json.load(open(path, encoding="utf-8"))
    if plan.get("schema") != SCHEMA:
        die("plan schema=%r，本脚本只认 %d（旧 plan 请重新 init）" % (plan.get("schema"), SCHEMA))
    return plan


def save_plan(path, plan):
    plan["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    json.dump(plan, open(path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)


def repo_root():
    here = os.path.abspath(__file__)
    for up in (3, 2, 1):
        cand = os.path.dirname(here)
        for _ in range(up - 1):
            cand = os.path.dirname(cand)
        if os.path.isdir(os.path.join(cand, "skills")):
            return cand
    return os.environ.get("CAEWEAVE_ROOT", "")


def git_rev():
    root = repo_root()
    if not root:
        return None
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except Exception:
        return None


def cmd_init(a):
    seats = [int(x) for x in a.seats.split(",") if x.strip()]
    if len(seats) != 4:
        die("--seats 需要 4 个节点号（前左,前右,后左,后右）")
    plan = dict(
        schema=SCHEMA, project=a.project, model=os.path.abspath(a.model),
        units="mm-tonne",
        case=dict(type="torsion", moment_Nm=float(a.moment), seats=seats,
                  front_mid=int(a.front_mid), measure_mode=a.measure_mode),
        budget_kg=float(a.budget_kg), target_subcase=1,
        baseline=dict(k_t0=None, source=None, dof=None),
        stages=dict(g1=dict(status="pending"), g2=dict(status="pending")),
        provenance=dict(created=datetime.datetime.now().isoformat(timespec="seconds"),
                        git=git_rev(), solver=a.solver),
    )
    save_plan(a.out, plan)
    print("plan -> %s" % a.out)
    print("口径：扭矩 %.1f N·m，座点 %s，预算 %.2f kg" % (float(a.moment), seats, float(a.budget_kg)))
    return 0


def cmd_baseline(a):
    plan = load_plan(a.plan)
    txt = open(a.out_file, errors="replace").read()
    t_nmm = plan["case"]["moment_Nm"] * 1e3
    comp = COMPLIANCE_RE.search(txt)
    if not comp:
        cand = [float(x) for x in COMPLIANCE_ANY.findall(txt)]
        comp_v = cand[-1] if cand else None
    else:
        comp_v = float(comp.group(1))
    ktor = KTOR_RE.search(txt)
    dof = DOF_RE.search(txt)

    k_comp = k_from_compliance(comp_v, t_nmm) if comp_v else None
    k_ktor = k_from_ktor(float(ktor.group(1))) if ktor else None

    src = a.k_source
    if src == "auto":
        src = "compliance" if k_comp else ("ktor" if k_ktor else None)
    if src is None:
        die("在 %s 里既没读到 Compliance 也没读到 KTOR——确认这是扭转静力/灵敏度的 .out" % a.out_file)
    k = {"compliance": k_comp, "ktor": k_ktor}[src]
    if k is None:
        die("要求 k_source=%s，但 .out 里没有对应数值" % src)

    plan["baseline"].update(k_t0=round(k, 2), source=src,
                            dof=int(dof.group(1)) if dof else None,
                            out_file=os.path.abspath(a.out_file))
    checks = []
    if k_comp and k_ktor:
        diff = abs(k_comp - k_ktor) / max(k_comp, k_ktor)
        checks.append("compliance 与 KTOR 相差 %.2f%%" % (100 * diff))
        if diff > 0.01:
            plan["baseline"]["conflict"] = True
            checks.append("!! 两种算法差 >1%：口径（约束点/测量点/扭矩）不一致")
    plan["baseline"]["checks"] = checks
    save_plan(a.plan, plan)

    print("基线 K = %.0f N·m/deg（来源 %s）%s"
          % (k, src, "" if not dof else "，DOF %s" % dof.group(1)))
    for c in checks:
        print("  " + c)
    if plan["baseline"].get("conflict"):
        return 1
    return 0


def cmd_candidates(a):
    plan = load_plan(a.plan)
    meta = json.load(open(a.meta, encoding="utf-8")) if a.meta else {}
    rows = list(csv.DictReader(open(a.sens, encoding="utf-8-sig")))
    if not rows:
        die("sens_rank.csv 是空的：parse_sens 没跑或模型没有 PSHELL")

    k0 = meta.get("k0")
    base = plan["baseline"].get("k_t0")
    if k0 is not None and base:
        diff = abs(k0 - base) / max(k0, base)
        if diff > 0.01:
            die("DSA 读回的 K0=%.0f 与 G0 基线 %.0f 相差 %.1f%%：两边口径不一致"
                "（约束点/测量点/扭矩/单位），先对齐再选件" % (k0, base, 100 * diff))
    col = "dK_per_kg" if "dK_per_kg" in rows[0] else None
    if col is None:
        die("sens_rank.csv 没有 dK_per_kg 列：缺质量灵敏度（--inspect 没给？）")

    scored = []
    for r in rows:
        try:
            dk = float(r.get("dK_Nmdeg_per_mm") or 0.0)
            per = float(r[col])
            t = float(r.get("t") or 0.0)
            pid = int(r["pid"])
        except Exception:
            continue
        scored.append(dict(pid=pid, t=t, dK=dk, dK_per_kg=per))
    pos = [s for s in scored if s["dK"] > 0]
    if not pos and not a.allow_negative:
        die("没有一件的 dK>0（加厚不变刚）。这通常是符号/载荷方向问题：先确认 response_sign，"
            "或用 --allow-negative 强制按 |dK| 排序（不建议）")
    pool = pos or [dict(s, dK=abs(s["dK"]), dK_per_kg=abs(s["dK_per_kg"])) for s in scored]
    pool.sort(key=lambda s: -abs(s["dK_per_kg"]))
    picked = pool[: a.top]

    plan["stages"]["g1"] = dict(
        status="done", sens=os.path.abspath(a.sens),
        meta=os.path.abspath(a.meta) if a.meta else None,
        k0=k0, n_dv=meta.get("n_dv"), top=a.top,
        candidates=picked, negative_filtered=len(scored) - len(pos))
    save_plan(a.plan, plan)

    print("候选件（按 |dK|/kg 排序，取前 %d）：" % a.top)
    for s in picked:
        print("  PID %5d t=%.2f  dK=%+9.1f N·m/deg/mm  %+8.1f per kg"
              % (s["pid"], s["t"], s["dK"], s["dK_per_kg"]))
    print("（过滤掉 dK<=0 的 %d 件）" % (len(scored) - len(pos)))
    return 0


def cmd_overlay_config(a):
    plan = load_plan(a.plan)
    g1 = plan["stages"].get("g1") or {}
    if g1.get("status") != "done" or not g1.get("candidates"):
        die("G1 还没选完候选件：先跑 plan.py candidates")
    cfg = dict(
        model=plan["model"], out=a.out_config.replace(".json", "_topo.fem"),
        units=plan["units"], moment_Nm=plan["case"]["moment_Nm"],
        target_subcase=plan.get("target_subcase", 1), mode=a.mode,
        overlay_thickness=float(a.thickness), mindim=float(a.mindim),
        first_overlay_pid=9001, selection="pids",
        pids=[c["pid"] for c in g1["candidates"]],
        budget=dict(mode="volume", mass_kg_target=float(plan["budget_kg"])),
    )
    json.dump(cfg, open(a.out_config, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    plan["stages"]["g2"] = dict(status="config_ready", config=os.path.abspath(a.out_config),
                                mode=a.mode, pids=cfg["pids"],
                                budget_kg=float(plan["budget_kg"]))
    save_plan(a.plan, plan)
    print("overlay config -> %s" % a.out_config)
    print("  pids=%s  预算=%.2f kg  mode=%s" % (cfg["pids"], float(plan["budget_kg"]), a.mode))
    print("  下一步：build_overlay.py %s（体积分数由它按 kg 折算）" % a.out_config)
    return 0


def cmd_gate(a):
    plan = load_plan(a.plan)
    rows, bad = [], 0
    b = plan["baseline"]
    if a.stage in ("g0", "all"):
        ok = bool(b.get("k_t0")) and not b.get("conflict")
        rows.append(("G0 基线", ok, "K=%.0f %s%s" % (b.get("k_t0") or 0, b.get("source") or "-",
                                                  "（compliance/KTOR 冲突）" if b.get("conflict") else "")))
        bad += 0 if ok else 1
    if a.stage in ("g1", "all"):
        g1 = plan["stages"].get("g1") or {}
        ok = g1.get("status") == "done" and len(g1.get("candidates") or []) > 0
        rows.append(("G1 候选件", ok, "%d 件，k0=%s" % (len(g1.get("candidates") or []),
                                                     g1.get("k0"))))
        bad += 0 if ok else 1
    if a.stage in ("g2", "all"):
        g2 = plan["stages"].get("g2") or {}
        ok = g2.get("status") in ("config_ready", "done")
        converged = bool(g2.get("converged"))
        rows.append(("G2 叠层布局", ok,
                     "config=%s mode=%s 收敛=%s" % (g2.get("config"), g2.get("mode"), converged)))
        if ok and not converged:
            rows.append(("G2 结论可用性", False,
                         "未收敛/未复算：只能用于筛选，不能写刚度提升"))
            bad += 1
        bad += 0 if ok else 1

    print("%-14s %-4s %s" % ("阶段", "", "说明"))
    for name, ok, note in rows:
        print("%-14s %-4s %s" % (name, "PASS" if ok else "FAIL", note))
    return 1 if any(not ok for _n, ok, _x in rows) else 0


def cmd_report(a):
    plan = load_plan(a.plan)
    b, g1, g2 = plan["baseline"], plan["stages"].get("g1") or {}, plan["stages"].get("g2") or {}
    L = ["# BIW 刚度优化流程报告", "",
         "| 项 | 值 |", "|---|---|",
         "| 项目 | %s |" % plan.get("project"),
         "| 模型 | `%s` |" % os.path.basename(plan["model"]),
         "| 扭矩 | %.0f N·m |" % plan["case"]["moment_Nm"],
         "| 座点 | %s |" % ", ".join(str(s) for s in plan["case"]["seats"]),
         "| 质量预算 | %.2f kg |" % plan["budget_kg"],
         "| 基线 K | %.0f N·m/deg（%s） |" % (b.get("k_t0") or 0, b.get("source") or "未测"),
         "| 版本 | %s |" % (plan.get("provenance", {}).get("git") or "未记录"),
         "", "## G1 候选件", ""]
    cands = g1.get("candidates") or []
    if cands:
        L += ["| PID | 料厚 | dK (N·m/deg/mm) | ΔK%/kg |", "|---|---|---|---|"]
        L += ["| %d | %.2f | %+.1f | %+.1f |" % (c["pid"], c["t"], c["dK"], c["dK_per_kg"])
              for c in cands]
    else:
        L.append("_未完成_")

    L += ["", "## G2 叠层布局", ""]
    if g2.get("status") in (None, "pending"):
        L.append("_未开始_")
    else:
        L += ["- config：`%s`" % os.path.basename(g2.get("config") or "-"),
              "- 模式：%s，预算 %.2f kg" % (g2.get("mode"), g2.get("budget_kg") or plan["budget_kg"]),
              "- 收敛：%s" % ("是" if g2.get("converged") else "**否**")]

    L += ["", "## 结论可用性", ""]
    if not cands:
        L.append("候选件都没选出来，不构成任何结论。")
    elif not g2.get("converged"):
        L.append("本流程只完成到「候选件 + 布局（未收敛/未复算）」。"
                 "**不得**据此写「扭转刚度提升 X%」：叠层模型面内高估、面外缺平行轴，"
                 "方向不确定，增益必须做 G3（真实加强板 + 厚度偏置 + 焊点）复算。")
    else:
        L.append("G2 已收敛；K 仍为叠层模型估计值，正式结论以 G3 复算为准。")
    L += ["", "G3（真实加强板 + 焊点建模）不在本技能范围内。", ""]
    open(a.out, "w", encoding="utf-8").write("\n".join(L))
    print("report -> %s" % a.out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="写 plan.json（G0 口径）")
    p.add_argument("--out", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--project", default="BIW")
    p.add_argument("--moment", type=float, default=2000.0)
    p.add_argument("--seats", required=True, help="前左,前右,后左,后右")
    p.add_argument("--front-mid", type=int, required=True)
    p.add_argument("--budget-kg", type=float, required=True)
    p.add_argument("--measure-mode", default="master_node", choices=("master_node", "spec_100mm"))
    p.add_argument("--solver", default="optistruct")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("baseline", help="从 .out 读基线 K（G0 门禁）")
    p.add_argument("--plan", required=True)
    p.add_argument("--out-file", required=True)
    p.add_argument("--k-source", default="auto", choices=("auto", "compliance", "ktor"))
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("candidates", help="从 sens_rank.csv 选候选件（G1 门禁）")
    p.add_argument("--plan", required=True)
    p.add_argument("--sens", required=True)
    p.add_argument("--meta", default=None)
    p.add_argument("--top", type=int, default=6)
    p.add_argument("--allow-negative", action="store_true")
    p.set_defaults(func=cmd_candidates)

    p = sub.add_parser("overlay-config", help="按候选 PID + kg 预算生成叠层 config")
    p.add_argument("--plan", required=True)
    p.add_argument("--out-config", required=True)
    p.add_argument("--mode", default="quick", choices=("quick", "final"))
    p.add_argument("--thickness", type=float, default=0.8)
    p.add_argument("--mindim", type=float, default=20.0)
    p.set_defaults(func=cmd_overlay_config)

    p = sub.add_parser("gate", help="复核阶段门禁")
    p.add_argument("--plan", required=True)
    p.add_argument("--stage", default="all", choices=("g0", "g1", "g2", "all"))
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("report", help="汇总 markdown")
    p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_report)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
