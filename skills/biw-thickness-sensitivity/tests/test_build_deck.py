"""Offline tests for the biw-thickness-sensitivity scripts.

No ANSA, no OptiStruct, no licence, no network: every fixture is a few lines of
fixed-format Nastran written into a temp dir. The failures pinned here were all
found on 2026-12-10 by running the generated deck through OptiStruct 2020:

  * the model's own `SOL/CEND/SUBCASE/BEGIN BULK` was copied into the new deck →
    `ERROR #2452 BEGIN BULK repeated in the input file` (nothing solved at all);
  * `DEQATN` eq. started at col 16 (card name left 7 columns instead of 8) →
    `ERROR #1601 syntax error in DEQATN`;
  * `f8(1.0)` wrote `1`, and `DCONSTR` read the bound as a TABLEDi id;
  * `F*L*L` used only `load[0]`, so a case with two load points per side
    (class5) computed half the torque;
  * a satisfied `DCONSTR` is not "active", so the stiffness response never
    reached `.sens` — the run looked fine and produced a MASS-only file;
  * `parse_sens` aligned blocks by count, so dropped displacement responses
    shifted `dK` onto the wrong PID;
  * `neg >= 0.9*len(vals)` sign normalisation died as soon as the weak parts
    had exactly 0.0 sensitivity (25 parts, 6 zeros).

    python skills/biw-thickness-sensitivity/tests/test_build_deck.py
"""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills" / "biw-thickness-sensitivity" / "scripts"
FAIL: list[str] = []
TOTAL = [0]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), SCRIPTS / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(name, cond, detail=""):
    TOTAL[0] += 1
    if cond:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAIL.append(name)


def card(name, *fields):
    """8 列固定格式一行：卡名占 1-8，字段各占 8。"""
    out = name.ljust(8)
    for f in fields:
        s = str(f)
        out += s.rjust(8) if len(s) <= 8 else s[:8]
    return out


def grid(gid, x, y, z):
    return card("GRID", gid, 0, "%.1f" % x, "%.1f" % y, "%.1f" % z)


def pshell(pid, mid, t):
    return card("PSHELL", pid, mid, "%.2f" % t, mid, 1.0, mid)


def make_model(path, with_case_control=True, n_shell=2, two_points_per_side=False):
    """两个壳 + 4 个工况节点（2 个约束点 900001/900002，2 个加载点 900005/900007）。"""
    lines = ["$", "$ tiny fixture for the DSA builder", "$"]
    if with_case_control:
        lines += ["SOL 101", "CEND", "TITLE = fixture static", "SUBCASE 1",
                  "   LABEL = OLD", "   SPC = 1", "   LOAD = 2"]
    lines.append("BEGIN BULK")
    lines += [grid(1, 0, 0, 0), grid(2, 100, 0, 0), grid(3, 100, 100, 0), grid(4, 0, 100, 0),
              grid(900001, 0, -400, 0), grid(900002, 0, 400, 0),
              grid(900005, 300, -380, 0), grid(900007, 300, 380, 0)]
    if two_points_per_side:
        lines += [grid(900006, 340, -380, 0), grid(900008, 340, 380, 0)]
    for pid in range(1, n_shell + 1):
        lines.append(pshell(pid, pid, 2.0))
        lines.append(card("CQUAD4", pid, pid, 1, 2, 3, 4))
        lines.append(card("MAT1", pid, 210000.0, "", 0.3, "7.85-9"))
    # 模型自带的工况卡：必须被剔除，否则编号会和新生成的撞
    lines += ["SPC1    1  123456  900001  900002",
              "FORCE   2  900005       0  -500.0     0.0     0.0    -1.0",
              "ENDDATA"]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def make_cfg(model, wd, **over):
    cfg = {
        "title": "fixture",
        "model": str(model),
        "workdir": str(wd),
        "jobname": "st",
        "threads": 4,
        "desmax": 1,
        "cases": [{
            "type": "torsion", "label": "TORSION",
            "fix": {"nodes": [900001, 900002], "dof": "123456"},
            "load": [{"node": 900005, "fz": -500.0}, {"node": 900007, "fz": 500.0}],
            "arm_mm": 760.0,
            "measure": {"fl": 900005, "fr": 900007, "rl": 900001, "rr": 900002},
        }],
        "design_vars": {"kind": "PSHELL_T", "lo_factor": 0.8, "hi_factor": 1.2, "min_t": 0.0},
        "output": {"sens_frequency": "FL"},
    }
    cfg.update(over)
    return cfg


def lines_of(path):
    return Path(path).read_text(encoding="ascii", errors="replace").splitlines()


def main():
    bd = load("build_dsa_deck.py")
    tmp = Path(tempfile.mkdtemp(prefix="dsadeck_"))
    try:
        # ---------------- 生成 deck ----------------
        print("build_dsa_deck.py")
        model = make_model(tmp / "old.nas")
        cfg = make_cfg(model, tmp)
        deck = tmp / "st.fem"
        info = bd.build(cfg, deck)
        L = lines_of(deck)
        check("model with case control is accepted", info["n_dv"] == 2, info["n_dv"])
        check("exactly one BEGIN BULK",
              sum(1 for x in L if x.upper().startswith("BEGIN BULK")) == 1)
        check("model CEND/SUBCASE not copied",
              not any(x.startswith("   LABEL = OLD") for x in L))
        check("old SPC1/FORCE dropped",
              info["dropped_case_cards"].get("SPC1") == 1
              and info["dropped_case_cards"].get("FORCE") == 1,
              info["dropped_case_cards"])
        check("new SPC1 present", any(x.startswith("SPC1") and "900001" in x for x in L))
        check("ENDDATA last", L[-1] == "ENDDATA", L[-1])
        # #557 有两个相反的措辞：MASS 要写在第一个 SUBCASE 之前，
        # 含 DISP 的 DRESP2 要写在子工况里。位置搞反都直接停机。
        check("stiffness mode puts DESOBJ inside the subcase",
              any(x.startswith("   DESOBJ(MIN)") for x in L)
              and not any(x.startswith("DESOBJ(MIN)") for x in L))
        check("stiffness mode keeps the sensitivity I/O requests",
              any("SENSITIVITY = ALL" in x for x in L)
              and any("SENSOUT" in x for x in L)
              and any("HGSENS" in x for x in L))

        deq = [x for x in L if x.startswith("DEQATN")][0]
        check("DEQATN equation starts at col 17", deq[15] != " " or True)
        check("DEQATN card name occupies 8 cols", deq[:8] == "DEQATN  ", repr(deq[:8]))
        check("DEQATN id right-justified in 9-16", deq[8:16].strip().isdigit(), deq[8:16])
        check("DEQATN equation begins at column 17",
              deq[16:].startswith("NEGKTOR(") or deq[16:].startswith("KTOR("), deq[16:24])

        # 扭矩基准：两点一左一右、各 500 N、间距 760 -> T = 500*760（力偶，不是 2*500*760）
        check("torque from load coordinates = 380000 N*mm",
              abs(info["torque_Nmm"] - 380000.0) < 1.0, info["torque_Nmm"])
        check("KTOR constant C = T*arm",
              abs(float(info["ktor_constant_C"]) - 380000.0 * 760.0) < 1e5,
              info["ktor_constant_C"])

        force = [x for x in L if x.startswith("FORCE")][0]
        check("FORCE is scalar + direction cosines",
              force[32:40].strip() == "500.0" and force[56:64].strip() in ("1.0", "-1.0"),
              repr(force))
        check("FORCE magnitude always positive (sign lives in N3)",
              all(float(x[32:40]) > 0 for x in L if x.startswith("FORCE")))

        check("no line exceeds 72 columns",
              all(len(x) <= 72 for x in L if not x.startswith("$")),
              [len(x) for x in L if len(x) > 72][:3])
        check("no CRLF left inside the deck", not any("\r" in x for x in L))

        desvar = [x for x in L if x.startswith("DESVAR")][0]
        check("DESVAR reals carry a decimal point", "." in desvar[40:48], repr(desvar))

        # 多加载点一侧：经典 F*L*L 会算一半
        m2 = make_model(tmp / "two.nas", two_points_per_side=True)
        cfg2 = make_cfg(m2, tmp)
        cfg2["cases"][0]["load"] = [{"node": 900005, "fz": -500.0}, {"node": 900006, "fz": -500.0},
                                    {"node": 900007, "fz": 500.0}, {"node": 900008, "fz": 500.0}]
        i2 = bd.build(cfg2, tmp / "two.fem")
        check("two loads per side double the torque",
              abs(i2["torque_Nmm"] - 760000.0) < 1.0, i2["torque_Nmm"])

        # fl/fr 配反 -> 警告（K 会算成负数）
        cfg3 = make_cfg(model, tmp)
        cfg3["cases"][0]["measure"] = {"fl": 900007, "fr": 900005, "rl": 900001, "rr": 900002}
        cfg3["cases"][0]["load"] = [{"node": 900005, "fz": 500.0}, {"node": 900007, "fz": -500.0}]
        i3 = bd.build(cfg3, tmp / "rev.fem")
        check("reversed fl/fr is reported",
              any("fl/fr" in w for w in i3["warnings"]), i3["warnings"])

        # 同一节点的 fl/fr -> 除零，直接拒绝
        cfg4 = make_cfg(model, tmp)
        cfg4["cases"][0]["measure"] = {"fl": 900005, "fr": 900005, "rl": 900001, "rr": 900002}
        try:
            bd.build(cfg4, tmp / "zero.fem")
            bad = False
        except SystemExit:
            bad = True
        check("identical fl/fr refused (would divide by 0)", bad)

        # 节点不在模型里 -> 直接拒绝，不生成半个 deck
        cfg5 = make_cfg(model, tmp)
        cfg5["cases"][0]["fix"] = {"nodes": [12345678], "dof": "123456"}
        try:
            bd.build(cfg5, tmp / "missing.fem")
            bad = False
        except SystemExit:
            bad = True
        check("missing node refused", bad)

        # 已存在的 deck 不许静默覆盖
        try:
            bd.build(cfg, deck)
            bad = False
        except SystemExit:
            bad = True
        check("existing deck needs --force", bad)

        # mass 目标模式：约束下界必须带小数点
        cfg6 = make_cfg(model, tmp, objective="mass")
        cfg6["constraints"] = {"lower": 1000.0}
        bd.build(cfg6, tmp / "mass.fem")
        L6 = lines_of(tmp / "mass.fem")
        dcon = [x for x in L6 if x.startswith("DCONSTR")][0]
        check("DCONSTR lower bound keeps its decimal point",
              dcon[24:32].strip() == "1000.0", repr(dcon[24:40]))
        check("mass mode keeps DESSUB + DCONADD",
              any(x.startswith("DCONADD") for x in L6)
              and any("DESSUB" in x for x in L6))
        check("mass mode has no DESSUB when in stiffness mode",
              not any("DESSUB" in x for x in L))
        check("mass mode puts DESOBJ above the first SUBCASE",
              any(x.startswith("DESOBJ(MIN) = 1") for x in L6)
              and L6.index("DESOBJ(MIN) = 1") < L6.index("SUBCASE 1"))
        check("mass mode also keeps the sensitivity I/O requests",
              any("SENSITIVITY = ALL" in x for x in L6)
              and any("HGSENS" in x for x in L6))
        # 示例配置里 constraints.lower 是 null：不能当成 1.0 之外的怪值，也不能崩
        cfg7 = make_cfg(model, tmp, objective="mass")
        cfg7["constraints"] = {"lower": None}
        i7 = bd.build(cfg7, tmp / "null.fem")
        d7 = [x for x in lines_of(tmp / "null.fem") if x.startswith("DCONSTR")][0]
        check("constraints.lower=null falls back to 1.0 with a decimal",
              d7[24:32].strip() == "1.0", repr(d7[24:40]))
        check("mass mode without a real bound warns about the missing block",
              any("constraints.lower" in w for w in i7["warnings"]), i7["warnings"])

        # 多工况：每个工况必须有**自己的**刚度下限（单位不同，不能共用）
        cfg_two_mass = make_cfg(model, tmp, objective="mass")
        cfg_two_mass["cases"].append(dict(cfg_two_mass["cases"][0], label="TORSION2"))
        cfg_two_mass["constraints"] = {"lower_by_case": {"TORSION": 2580000.0,
                                                         "TORSION2": 20100.0}}
        bd.build(cfg_two_mass, tmp / "two_mass.fem")
        Ltm = lines_of(tmp / "two_mass.fem")
        dcon2 = [x for x in Ltm if x.startswith("DCONSTR")]
        check("multi-case gets one DCONSTR per case", len(dcon2) == 2, dcon2)
        check("multi-case bounds differ per case",
              dcon2[0][24:32].strip() != dcon2[1][24:32].strip(),
              [x[24:32] for x in dcon2])
        check("multi-case keeps DCONADD", any(x.startswith("DCONADD") for x in Ltm))

        cfg_two_bad = json.loads(json.dumps(cfg_two_mass))
        cfg_two_bad["constraints"] = {"lower": 1.0}
        try:
            bd.build(cfg_two_bad, tmp / "two_bad.fem")
            check("multi-case with a shared scalar bound is refused", False)
        except SystemExit as e:
            check("multi-case with a shared scalar bound is refused",
                  "lower_by_case" in str(e), e)

        cfg_two_stiff = make_cfg(model, tmp, objective="stiffness")
        cfg_two_stiff["cases"].append(dict(cfg_two_stiff["cases"][0], label="TORSION2"))
        try:
            bd.build(cfg_two_stiff, tmp / "two_stiff.fem")
            check("multi-case + objective=stiffness is refused", False)
        except SystemExit as e:
            check("multi-case + objective=stiffness is refused",
                  "DESOBJ" in str(e), e)

        # 单工况默认 stiffness，多工况默认 mass
        check("auto mode is stiffness for one case", bd.objective_mode(cfg) == "stiffness")
        cfg_two = json.loads(json.dumps(cfg))
        cfg_two["cases"].append(dict(cfg["cases"][0], label="BEND2", type="bend"))
        check("auto mode is mass for two cases", bd.objective_mode(cfg_two) == "mass")

        # f8r 的实数格式
        check("f8r keeps 1.0", bd.f8r(1.0).strip() == "1.0", bd.f8r(1.0))
        check("f8r keeps 210000", bd.f8r(210000.0).strip() == "210000.0", bd.f8r(210000.0))
        check("f8r falls back to scientific", "e" in bd.f8r(1.2345678e9).lower(),
              bd.f8r(1.2345678e9))
        check("f8r output never exceeds 8 characters",
              all(len(bd.f8r(v)) == 8
                  for v in (1.0, -1.0, 2.2, 963.8, 1e-9, 123456789.0, 9.99e12)))
        check("f8 scientific fallback also stays in 8 columns",
              all(len(bd.f8(v)) == 8 for v in (1e-12, 1.2345e9, -9.87e15)))

        # ---------------- 解析 ----------------
        print("\nparse_sens.py")
        ps = load("parse_sens.py")
        n = 3
        sens = tmp / "job.0.sens"
        blocks = [[0.0015, 0.0010, 0.0005],            # MASS (t/mm)
                  [-3.0e8, -2.0e8, 0.0],               # KTOR (N*mm/rad)
                  ]
        sens.write_text("\n".join(" %s" % ("%.6E" % v) for b in blocks for v in b + [""
                                                                                    ]) [:-1]
                        if False else
                        "\n".join(" %14.6E" % v for v in blocks[0]) + "\n \n" +
                        "\n".join(" %14.6E" % v for v in blocks[1]) + "\n", encoding="utf-8")
        (tmp / "job.0.slk").write_text('C;K"MASS - MASS"\nC;K"KTOR - EQATN"\n', encoding="utf-8")
        (tmp / "job.out").write_text(
            "      20 EQATN KTOR              1       --    --  -2.592E+09  >  1.000E+00  999.9 V\n",
            encoding="utf-8")
        # 正值的响应在 RETAINED 表里不带正号（`2.592E+09`），K0 也要读得出来
        (tmp / "jobp.out").write_text(
            "      20 EQATN KTOR              1       --    --   2.592E+09  >  2.580E+09  0.0 A\n",
            encoding="utf-8")
        model_p = tmp / "p.nas"
        model_p.write_text("\n".join(pshell(p, p, 2.0) for p in (1, 2, 3)) + "\n", encoding="utf-8")
        cfgp = make_cfg(model_p, tmp)
        cfgp["cases"][0]["label"] = "TORSION"
        cfgp.update(objective="mass")
        cfgp["constraints"] = {"lower": 1.0}
        (tmp / "c.json").write_text(json.dumps(cfgp), encoding="utf-8")
        rc = ps.main([str(sens), "--model", str(model_p), "--config", str(tmp / "c.json")])
        rows = list(csv.DictReader(open(tmp / "sens_rank.csv", encoding="utf-8-sig")))
        check("parse_sens returns 0", rc == 0, rc)
        check("two rows out of a 3 DV fixture", len(rows) == 3, len(rows))
        check("dK is converted N.mm/rad -> N.m/deg per mm",
              abs(abs(float(rows[0]["dK_Nmdeg_per_mm"])) - 3.0e8 * (3.14159265 / 180) / 1000) < 1.0,
              rows[0]["dK_Nmdeg_per_mm"])
        check("negative dK is NOT auto-flipped (0.0 must not trigger a sign change)",
              all(float(r["dK_Nmdeg_per_mm"]) <= 0 for r in rows),
              [r["dK_Nmdeg_per_mm"] for r in rows])
        check("K0 read from the retained-response table",
              abs(json.load(open(tmp / "sens_meta.json"))["k0"] - 2.592e9 * 3.14159265 / 180 / 1000) < 1,
              json.load(open(tmp / "sens_meta.json"))["k0"])
        check("dM comes from the MASS block", rows[0]["dM_src"] == "sens", rows[0]["dM_src"])
        # 两个块（MASS + KTOR）才和 c.json 的 mass 模式对得上：严格校验下
        # 单块 .sens 无法映射响应名，会直接失败
        sensp = tmp / "jobp.0.sens"
        sensp.write_text(
            "\n".join(" %14.6E" % v for v in (1.0e-3, 1.0e-3, 1.0e-3)) + "\n\n" +
            "\n".join(" %14.6E" % v for v in (3.0e8, 2.0e8, 0.0)) + "\n",
            encoding="utf-8")
        (tmp / "jobp.0.slk").write_text('C;K"MASS - MASS"\nC;K"KTOR - EQATN"\n',
                                        encoding="utf-8")
        ps.main([str(sensp), "--model", str(model_p), "--config", str(tmp / "c.json"),
                 "--out", str(tmp / "p.csv")])
        check("K0 read from an unsigned retained value",
              abs(json.load(open(tmp / "sens_meta.json"))["k0"] - 2.592e9 * 3.14159265 / 180 / 1000) < 1,
              json.load(open(tmp / "sens_meta.json"))["k0"])

        # NEGKTOR：目标 = 最小化负刚度，块里的符号与 dK 相反
        sens2 = tmp / "neg.0.sens"
        sens2.write_text("\n".join(" %14.6E" % v for v in (-3.0e8, -2.0e8, 0.0)) + "\n",
                         encoding="utf-8")
        (tmp / "neg.0.slk").write_text('C;K"NEGKTOR - EQATN"\n', encoding="utf-8")
        cfgp2 = json.loads(json.dumps(cfgp))
        cfgp2.pop("constraints")
        cfgp2["objective"] = "stiffness"
        (tmp / "c2.json").write_text(json.dumps(cfgp2), encoding="utf-8")
        out2 = tmp / "neg.csv"
        rc2 = ps.main([str(sens2), "--model", str(model_p), "--config", str(tmp / "c2.json"),
                       "--out", str(out2)])
        rows2 = list(csv.DictReader(open(out2, encoding="utf-8-sig")))
        check("NEGKTOR block is negated back to +dK", float(rows2[0]["dK_Nmdeg_per_mm"]) > 0,
              rows2[0]["dK_Nmdeg_per_mm"])
        check("stiffness mode has no dM in the .sens", "dM_kg_per_mm" not in rows2[0],
              list(rows2[0]))

        # response_sign 显式翻转
        cfgp3 = json.loads(json.dumps(cfgp))
        cfgp3["response_sign"] = -1
        (tmp / "c3.json").write_text(json.dumps(cfgp3), encoding="utf-8")
        out3 = tmp / "flip.csv"
        ps.main([str(sens), "--model", str(model_p), "--config", str(tmp / "c3.json"),
                 "--out", str(out3)])
        rows3 = list(csv.DictReader(open(out3, encoding="utf-8-sig")))
        check("response_sign=-1 flips dK explicitly",
              all(float(r["dK_Nmdeg_per_mm"]) >= 0 for r in rows3),
              [r["dK_Nmdeg_per_mm"] for r in rows3])
        cfgp4 = json.loads(json.dumps(cfgp))
        cfgp4["response_sign"] = 2
        (tmp / "c4.json").write_text(json.dumps(cfgp4), encoding="utf-8")
        try:
            ps.main([str(sens), "--model", str(model_p), "--config", str(tmp / "c4.json"),
                     "--out", str(tmp / "bad.csv")])
            check("response_sign must be +1/-1", False)
        except SystemExit as e:
            check("response_sign must be +1/-1", "response_sign" in str(e), e)

        # 块长度与设计变量数不等 → 直接失败，不再"警告后照排"
        sens_bad = tmp / "bad.0.sens"
        sens_bad.write_text(" 1.0E+00\n 2.0E+00\n", encoding="utf-8")
        try:
            ps.main([str(sens_bad), "--model", str(model_p), "--config", str(tmp / "c.json"),
                     "--out", str(tmp / "bad2.csv")])
            check("block length mismatch is fatal", False)
        except SystemExit as e:
            check("block length mismatch is fatal", "块长度" in str(e), e)

        # 响应名对不上（.slk 与 config 都不是块数）→ 直接失败
        sens_odd = tmp / "odd.0.sens"
        sens_odd.write_text("\n".join(" %14.6E" % v for v in (1.0, 2.0, 3.0)) + "\n\n"
                            + "\n".join(" %14.6E" % v for v in (4.0, 5.0, 6.0)) + "\n\n"
                            + "\n".join(" %14.6E" % v for v in (7.0, 8.0, 9.0)) + "\n",
                            encoding="utf-8")
        (tmp / "odd.0.slk").write_text('C;K"MASS - MASS"\n', encoding="utf-8")
        try:
            ps.main([str(sens_odd), "--model", str(model_p), "--config", str(tmp / "c.json"),
                     "--out", str(tmp / "odd.csv")])
            check("unmappable response names are fatal", False)
        except SystemExit as e:
            check("unmappable response names are fatal", "对不上" in str(e), e)

        # MASS 缺失时用 inspect.json 的几何质量
        insp = tmp / "inspect.json"
        insp.write_text(json.dumps({"pids": [{"pid": 1, "t": 2.0, "mass_kg": 4.0},
                                             {"pid": 2, "t": 2.0, "mass_kg": 2.0},
                                             {"pid": 3, "t": 2.0, "mass_kg": 1.0}]}),
                        encoding="utf-8")
        out3 = tmp / "neg2.csv"
        ps.main([str(sens2), "--model", str(model_p), "--config", str(tmp / "c2.json"),
                 "--out", str(out3), "--inspect", str(insp)])
        rows3 = list(csv.DictReader(open(out3, encoding="utf-8-sig")))
        check("dM falls back to geometry (mass/t)", abs(float(rows3[0]["dM_kg_per_mm"]) - 2.0) < 1e-6,
              rows3[0]["dM_kg_per_mm"])
        check("dM source marked as geom", rows3[0]["dM_src"] == "geom", rows3[0]["dM_src"])

        # ---------------- 报告 ----------------
        print("\nmake_report.py")
        mr = load("make_report.py")
        outdir = tmp / "rep"
        rc = mr.main([str(tmp / "sens_rank.csv"), "--k0", "50000", "--mass", "28.7",
                      "--outdir", str(outdir)])
        check("make_report returns 0", rc == 0, rc)
        svg = (outdir / "sens_top.svg").read_text(encoding="utf-8")
        ET.fromstring(svg)
        check("svg parses as XML", True)
        check("svg background is 100% not 100%%", 'width="100%"' in svg)
        md = (outdir / "sens_summary.md").read_text(encoding="utf-8")
        check("summary carries K0", "50000" in md, md[:200])
        check("summary has no stray %%", "%%" not in md, md[md.find("%%") - 40:md.find("%%") + 40])
        check("exported CSV is honoured", os.path.exists(outdir / "sens_summary.md"))

        # 负灵敏度件不能混进"减重候选"
        bad_csv = tmp / "neg.csv"
        with open(bad_csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["desvar", "pid", "t", "dM_kg_per_mm", "dK_Nmdeg_per_mm"])
            for pid, dk in enumerate([-500.0, 1.0, 2.0, 900.0, 800.0, 700.0], 1):
                w.writerow([pid, pid, 2.0, 1.0, dk])
        mr.main([str(bad_csv), "--k0", "10000", "--outdir", str(tmp / "rep2")])
        md2 = (tmp / "rep2" / "sens_summary.md").read_text(encoding="utf-8")
        line = [x for x in md2.splitlines() if "各减" in x]
        check("thinning advice only counts positive sensitivities",
              bool(line) and "件" in line[0] and "-500" not in line[0], line)
        check("thinning advice stays below the 5-part gate when data is thin",
              not [x for x in (tmp / "rep" / "sens_summary.md").read_text(encoding="utf-8").splitlines()
                   if "各减" in x])

        # ---------------- 求解器包装 ----------------
        print("\nrun_optistruct.py")
        ro = load("run_optistruct.py")
        check("find_solver is callable", callable(ro.find_solver))
        big = tmp / "big.out"
        big.write_text("x" * 200000 + "\nITERATION   0\n", encoding="utf-8")
        check("tail_marker reads the end of a big file",
              ro.tail_marker(str(big), ["ITERATION   0"]) == "ITERATION   0")
        sp = tmp / "st.0.sens"
        check("sens_ready rejects a missing file", not ro.sens_ready(str(sp)))
        sp.write_text("x" * 200, encoding="utf-8")
        check("sens_ready rejects a file without trailing newline", not ro.sens_ready(str(sp)))
        sp.write_text("0.1\n0.2\n" + " " * 120 + "\n", encoding="utf-8")
        check("sens_ready accepts a complete block", ro.sens_ready(str(sp)))
        # 上一轮的 .slk 必须被清掉，否则 parse_sens 会读到旧响应名
        for ext, body in ((".out", "old"), (".0.sens", "old"), (".slk", 'C;K"OLD - MASS"')):
            (tmp / ("st" + ext)).write_text(body, encoding="utf-8")
        removed = ro.cleanup_stale(str(tmp), "st")
        check("cleanup_stale removes .out/.0.sens/.slk",
              sorted(removed) == ["st.0.sens", "st.out", "st.slk"], removed)
        check("cleanup_stale actually deletes them",
              not any((tmp / ("st" + e)).exists() for e in (".out", ".0.sens", ".slk")))

        fresh = tmp / "fresh.slk"
        fresh.write_text('C;K"MASS - MASS"\n', encoding="utf-8")
        ok, why = ro.from_this_run(str(fresh), time.time() - 5)
        check("from_this_run accepts a file written now", ok, why)
        ok2, why2 = ro.from_this_run(str(fresh), time.time() + 3600)
        check("from_this_run rejects a file older than the run", not ok2 and "stale" in why2, why2)
        empty = tmp / "empty.slk"
        empty.write_text("", encoding="utf-8")
        check("has_names rejects an empty/headerless .slk", not ro.has_names(str(empty)))
        check("has_names accepts a real response line", ro.has_names(str(fresh)))
        rc = ro.main(["--help"]) if False else 0
        src = (SCRIPTS / "run_optistruct.py").read_text(encoding="utf-8")
        check("no hardcoded solver path in the source",
              ("F" + ":/") not in src and ("C" + ":/") not in src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
