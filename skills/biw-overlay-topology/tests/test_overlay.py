"""Offline tests for biw-overlay-topology (no ANSA, no OptiStruct, no licence).

Every fixture is a dozen lines of Nastran (8-column or 16-column large field)
written to a temp dir. The behaviours pinned here were all found on 2026-12-12 by
running the generated deck through OptiStruct 2020, or by review:

  * free-format bulk caps at 9 fields → `ERROR #1993`, so DTPL must be fixed-field;
  * DTPL takes at most 6 PIDs and **no** PID continuation line
    (`#1485 field 2 unrecognized label`, `#1490 unexpected continuation card`);
  * `MEMBSIZ` has to sit on a `+` continuation line, otherwise `#1000 field #9`;
  * the overlay PSHELL must stop after PID/MID/T (any T0/MID2 there and the
    design layer keeps a minimum thickness instead of vanishing);
  * new element ids have to clear **every** C-card: a deck with CHEXA above the
    shell max produced `ERROR 13 Element repeated`;
  * DESOBJ must go into the *target* subcase, not "wherever an output request
    is": a model with only SPC/LOAD would silently get no objective at all;
  * INCLUDE, large-field cards and unsupported shells used to be skipped
    silently — a partial design domain looks exactly like a valid run;
  * mass comes from `MAT1` RHO in field 6 (G is blank), in t/mm³.

    python skills/biw-overlay-topology/tests/test_overlay.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills" / "biw-overlay-topology" / "scripts"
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
        print("  FAIL %s%s" % (name, ("  [" + str(detail) + "]") if detail else ""))
        FAIL.append(name)


def f8(v):
    if isinstance(v, str):
        return "%-8s" % v
    if isinstance(v, int):
        return "%8d" % v
    for p in (6, 5, 4, 3, 2, 1):
        s = "%.*g" % (p, v)
        if len(s) <= 8:
            return s.rjust(8)
    return ("%.0e" % v).rjust(8)[-8:]


def f16(v):
    if isinstance(v, str):
        return "%-16s" % v
    if isinstance(v, int):
        return "%16d" % v
    return "%16.9g" % v


def grid(nid, x, y, z, large=False):
    if large:
        return "GRID*   " + f16(nid) + f16(0) + f16(x) + f16(y) + f16(z)
    return f8("GRID") + f8(nid) + f8("") + f8(x) + f8(y) + f8(z)


def quad(eid, pid, ns, large=False):
    if large:
        return "CQUAD4* " + f16(eid) + f16(pid) + "".join(f16(n) for n in ns)
    return f8("CQUAD4") + f8(eid) + f8(pid) + "".join(f8(n) for n in ns)


def bulk_body(large=False, extra_elems=True):
    """3 shells (2 steel + 1 aluminium) + one CHEXA whose id is the model max."""
    L = [grid(1, 0, 0, 0, large), grid(2, 100, 0, 0, large), grid(3, 100, 100, 0, large),
         grid(4, 0, 100, 0, large), grid(5, 0, 200, 0, large), grid(6, 100, 200, 0, large)]
    L += [f8("PSHELL") + f8(10) + f8(5) + f8(1.2),
          f8("PSHELL") + f8(20) + f8(6) + f8(1.5),
          f8("MAT1") + f8(5) + f8(210000.0) + f8("") + f8(0.3) + f8(7.85e-9),
          f8("MAT1") + f8(6) + f8(69000.0) + f8("") + f8(0.3) + f8(2.7e-9)]
    L += [quad(100, 10, [1, 2, 3, 4], large), quad(101, 10, [2, 5, 6, 3], large),
          quad(102, 20, [1, 2, 6, 5], large)]
    if extra_elems:
        L += [f8("CHEXA") + f8(500000) + f8(10)
              + "".join(f8(n) for n in (1, 2, 3, 4, 5, 6, 1, 2))]
    return L


def deck_lines(body=None, outputs=True, subcases=1):
    L = ["SOL 101", "CEND", "TITLE = fixture"]
    for i in range(1, subcases + 1):
        L += ["SUBCASE %d" % i, "   SPC = 1", "   LOAD = 2"]
        if outputs:
            L += ["   DISPLACEMENT = ALL", "   STRESS = ALL"]
    L += ["BEGIN BULK"] + (body or bulk_body())
    L += [f8("SPC1") + f8(1) + f8("123456") + f8(5) + f8(6),
          f8("FORCE") + f8(2) + f8(1) + f8(0) + f8(100.0) + f8(0.0) + f8(0.0) + f8(1.0),
          "ENDDATA"]
    return L


def make_case(tmp, over=None, deck=None, files=None):
    model = Path(tmp) / "model.nas"
    model.write_text("\n".join(deck or deck_lines()) + "\n")
    for name, lines in (files or {}).items():
        Path(tmp, name).write_text("\n".join(lines) + "\n")
    cfg = {
        "model": str(model),
        "out": str(Path(tmp) / "topo.fem"),
        "units": "mm-tonne",
        "moment_Nm": 2000.0,
        "target_subcase": 1,
        "mode": "quick",
        "overlay_thickness": 0.8,
        "budget": {"mode": "volume", "volume_fraction": 0.3},
        "mindim": 20.0,
        "first_overlay_pid": 9001,
        "region": {"x": [-10.0, 200.0], "abs_y_max": 1000.0, "z": [-10.0, 10.0],
                   "nz_min": 0.0},
    }
    cfg.update(over or {})
    path = Path(tmp) / "cfg.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path, cfg


def run(bo, cfgp):
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            rc = bo.main([str(cfgp)])
        return rc, buf.getvalue(), None
    except SystemExit as e:
        return None, buf.getvalue(), str(e)


def read(path):
    return Path(path).read_text(errors="ignore").splitlines()


def test_build(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp)
    rc, _out, err = run(bo, cfgp)
    check("build 退出码 0", rc == 0, (rc, err))
    lines = read(cfg["out"])
    body = "\n".join(lines)

    check("SOL 101 换成 SOL 200", "SOL 200" in body and "SOL 101" not in body)
    check("DENSITY(OPTI) 已注入", "DENSITY, OPTI, DES, TOPO, YES" in body)
    check("DESGLB 已注入", "DESGLB = 2" in body)
    check("DESOBJ 只在目标工况里且仅一处",
          [s.strip() for s in lines if s.strip().upper().startswith("DESOBJ")] == ["DESOBJ = 1"])

    overlay = [s for s in lines if s[:8].strip().upper() == "CQUAD4" and int(s[16:24]) >= 9001]
    check("overlay 单元数 = 3", len(overlay) == 3, len(overlay))
    check("新单元号都 > 500000（越过 CHEXA）", all(int(s[8:16]) > 500000 for s in overlay))

    orig = {tuple(int(s[i:i + 8]) for i in range(24, 56, 8))
            for s in lines if s[:8].strip().upper() == "CQUAD4" and int(s[16:24]) < 9001}
    check("每个 overlay 单元都有同节点的原单元",
          all(tuple(int(s[i:i + 8]) for i in range(24, 56, 8)) in orig for s in overlay))

    pshell = {}
    for s in lines:
        if s[:8].strip().upper() == "PSHELL" and int(s[8:16]) >= 9001:
            pshell[int(s[8:16])] = (int(s[16:24]), s[24:32].strip(), s[32:].strip())
    check("按材料分成 2 个 PSHELL", len(pshell) == 2, pshell)
    check("PSHELL 厚度 0.8", all(abs(float(v[1]) - 0.8) < 1e-9 for v in pshell.values()))
    check("PSHELL 不写 T0/MID2", all(v[2] == "" for v in pshell.values()), pshell)

    dtpl = [s for s in lines if s[:8].strip().upper() == "DTPL"]
    check("DTPL 一张卡", len(dtpl) == 1, dtpl)
    check("DTPL ≤ 80 列", all(len(s) <= 80 for s in dtpl), [len(s) for s in dtpl])
    check("MEMBSIZ 在续行", sum(1 for s in lines if s.startswith("+") and "MEMBSIZ" in s) == 1)

    summary = json.loads(Path(cfg["out"]).with_name("topo_summary.json").read_text(encoding="utf-8"))
    check("摘要记录 3 个设计单元", summary["selected"] == 3, summary["selected"])
    check("质量按 MAT1 RHO 第 6 字段（钢 0.1256 + 铝 0.0432 kg）",
          abs(summary["mass_full_kg"] - 0.169) < 0.01, summary["mass_full_kg"])
    check("摘要记录扭矩与单位",
          summary["moment_Nm"] == 2000.0 and summary["units"] == "mm-tonne")
    check("摘要记录平均单元尺寸与 MINDIM 比值",
          summary["element_size_mm"] > 0 and summary["mindim_ratio"] > 0, summary)
    check("自检无问题", summary["problems"] == [], summary["problems"])


def test_desobj_without_output_requests(tmp):
    """只有 SPC/LOAD、没有 DISPLACEMENT/STRESS 的模型也必须拿到 DESOBJ。"""
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, deck=deck_lines(outputs=False))
    rc, _out, err = run(bo, cfgp)
    check("无输出请求也能生成", rc == 0, (rc, err))
    hits = [s.strip() for s in read(cfg["out"]) if s.strip().upper().startswith("DESOBJ")]
    check("无输出请求时 DESOBJ 仍注入", hits == ["DESOBJ = 1"], hits)


def test_multiple_subcases(tmp):
    bo = load("build_overlay.py")
    cfgp, _cfg = make_case(tmp, {"target_subcase": None}, deck=deck_lines(subcases=2))
    rc, _o, err = run(bo, cfgp)
    check("多工况不指定 target_subcase → 报错",
          rc is None and "target_subcase" in (err or ""), err)

    cfgp2, cfg2 = make_case(tmp, {"target_subcase": 2}, deck=deck_lines(subcases=2))
    rc2, _o2, err2 = run(bo, cfgp2)
    check("指定 target_subcase=2 能生成", rc2 == 0, (rc2, err2))
    lines = read(cfg2["out"])
    i_sub1 = next(i for i, s in enumerate(lines) if s.strip().upper().startswith("SUBCASE 1"))
    i_sub2 = next(i for i, s in enumerate(lines) if s.strip().upper().startswith("SUBCASE 2"))
    i_jobj = next(i for i, s in enumerate(lines) if s.strip().upper().startswith("DESOBJ"))
    check("DESOBJ 落在 SUBCASE 2 块内", i_sub2 < i_jobj < len(lines) and i_jobj > i_sub2,
          (i_sub1, i_sub2, i_jobj))


def test_include(tmp):
    bo = load("build_overlay.py")
    deck = ["SOL 101", "CEND", "TITLE = include", "SUBCASE 1", "   SPC = 1", "   LOAD = 2",
            "BEGIN BULK", "INCLUDE 'bulk.inc'",
            f8("SPC1") + f8(1) + f8("123456") + f8(5) + f8(6),
            f8("FORCE") + f8(2) + f8(1) + f8(0) + f8(100.0) + f8(0.0) + f8(0.0) + f8(1.0),
            "ENDDATA"]
    cfgp, cfg = make_case(tmp, deck=deck, files={"bulk.inc": bulk_body()})
    rc, _out, err = run(bo, cfgp)
    check("INCLUDE 递归展开后能生成", rc == 0, (rc, err))
    summary = json.loads(
        Path(cfg["out"]).with_name("topo_summary.json").read_text(encoding="utf-8"))
    check("摘要记录展开的 INCLUDE", "bulk.inc" in summary["includes"], summary["includes"])
    n = len([s for s in read(cfg["out"])
             if s[:8].strip().upper() == "CQUAD4" and int(s[16:24]) >= 9001])
    check("INCLUDE 里的单元也被复制", n == 3, n)

    model2 = Path(tmp) / "bad.nas"
    model2.write_text("\n".join(["SOL 101", "CEND", "SUBCASE 1", "   SPC = 1", "   LOAD = 2",
                                 "BEGIN BULK", "INCLUDE 'nope.inc'", "ENDDATA"]) + "\n")
    cfgp3, _c3 = make_case(tmp, {"model": str(model2)})
    rc3, _o3, err3 = run(bo, cfgp3)
    check("缺 INCLUDE 文件 → 报错", rc3 is None and "INCLUDE" in (err3 or ""), err3)


def test_large_field(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, deck=deck_lines(body=bulk_body(large=True)))
    rc, _out, err = run(bo, cfgp)
    check("大字段 GRID*/CQUAD4* 能解析并生成", rc == 0, (rc, err))
    summary = json.loads(
        Path(cfg["out"]).with_name("topo_summary.json").read_text(encoding="utf-8"))
    check("摘要记录大字段行数", summary["large_field_lines"] > 0, summary["large_field_lines"])


def test_unsupported(tmp):
    bo = load("build_overlay.py")
    body = bulk_body()
    body.append(f8("CQUAD8") + f8(200) + f8(10)
                + "".join(f8(n) for n in (1, 2, 3, 5, 6, 4, 2, 1)))
    cfgp, _cfg = make_case(tmp, deck=deck_lines(body=body))
    rc, _o, err = run(bo, cfgp)
    check("区域内有 CQUAD8 → 报错而不是少选", rc is None and "未支持" in (err or ""), err)

    body2 = [s for s in bulk_body() if not s.startswith("PSHELL")]
    body2 += [f8("PCOMP") + f8(30) + f8("") + f8(1.0)]
    body2 += [quad(300, 30, [1, 2, 3, 4])]
    cfgp2, _c2 = make_case(tmp, deck=deck_lines(body=body2))
    rc2, _o2, err2 = run(bo, cfgp2)
    check("引用未解析属性 PID → 报错", rc2 is None and "PID" in (err2 or ""), err2)


def test_config_guards(tmp):
    bo = load("build_overlay.py")
    cfgp, _c = make_case(tmp, {"selection": None, "pids": [10]})
    rc, _o, err = run(bo, cfgp)
    check("region 与 pids 同时给但没写 selection → 报错",
          rc is None and "selection" in (err or ""), err)

    cfgp2, _c2 = make_case(tmp, {"moment_Nm": None})
    rc2, _o2, err2 = run(bo, cfgp2)
    check("缺 moment_Nm → 报错", rc2 is None and "moment_Nm" in (err2 or ""), err2)

    cfgp3, _c3 = make_case(tmp, {"units": "m-kg-s"})
    rc3, _o3, err3 = run(bo, cfgp3)
    check("非 mm-tonne 单位 → 报错", rc3 is None and "units" in (err3 or ""), err3)

    body = [s for s in bulk_body() if not s.startswith("MAT1")]
    body += [f8("MAT1") + f8(5) + f8(210000.0) + f8("") + f8(0.3) + f8(7.85e-12),
             f8("MAT1") + f8(6) + f8(69000.0) + f8("") + f8(0.3) + f8(2.7e-12)]
    cfgp4, _c4 = make_case(tmp, deck=deck_lines(body=body))
    rc4, _o4, err4 = run(bo, cfgp4)
    check("RHO 量级不对 → 报错", rc4 is None and "RHO" in (err4 or ""), err4)


def test_modes_and_ids(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, {"mode": "final"})
    run(bo, cfgp)
    check("mode=final → DESMAX 80", "DOPTPRM,DESMAX,80" in "\n".join(read(cfg["out"])))

    cfgp2, cfg2 = make_case(tmp, {"mode": "final", "desmax": 12})
    run(bo, cfgp2)
    check("显式 desmax 覆盖 mode", "DOPTPRM,DESMAX,12" in "\n".join(read(cfg2["out"])))

    body = bulk_body() + ["DRESP1,1,oldcomp,COMP", "DCONSTR,2,1,,999.0"]
    cfgp3, cfg3 = make_case(tmp, deck=deck_lines(body=body))
    rc3, _o3, err3 = run(bo, cfgp3)
    check("已有响应/约束编号时自动让号", rc3 == 0, (rc3, err3))
    txt = "\n".join(read(cfg3["out"]))
    check("新目标响应避开 1 号", "DRESP1,1,comp,COMP" not in txt
          and "DRESP1,2,comp,COMP" in txt, txt[-300:])


def test_mass_budget(tmp):
    """编排层只给 kg 预算；换算体积分数必须由本技能自己做并留痕。"""
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, {"budget": {"mode": "volume", "mass_kg_target": 0.05}})
    rc, _o, err = run(bo, cfgp)
    check("质量预算模式能生成", rc == 0, (rc, err))
    summ = json.loads(Path(cfg["out"]).with_name("topo_summary.json").read_text(encoding="utf-8"))
    # 摘要里的 mass_full 是四舍五入过的，所以用乘积回验而不是拿它反除
    check("kg -> 体积分数换算正确",
          abs(summ["budget"]["volume_fraction"] * summ["mass_full_kg"] - 0.05) < 2e-3,
          (summ["budget"], summ["mass_full_kg"]))
    check("预算质量落在 0.05 kg", abs(summ["mass_budget_kg"] - 0.05) < 2e-3,
          summ["mass_budget_kg"])

    cfgp2, _c2 = make_case(tmp, {"budget": {"mode": "volume", "mass_kg_target": 9.0}})
    rc2, _o2, err2 = run(bo, cfgp2)
    check("预算超过全保留质量时报错", rc2 is None and "超过" in (err2 or ""), err2)


def test_postprocess(tmp):
    pp = load("postprocess.py")
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp)
    bo.main([str(cfgp)])
    deck = Path(cfg["out"])
    summ_path = deck.with_name("topo_summary.json")
    summary = json.loads(summ_path.read_text(encoding="utf-8"))

    dens = Path(tmp) / "x.dens"
    dens.write_text(
        "iter 0 numel 4\n100 1.0\n101 1.0\n102 1.0\n%d 0.1\n%d 0.1\n%d 0.1\n"
        "iter 1 numel 4\n100 1.0\n101 1.0\n102 1.0\n%d 0.95\n%d 0.55\n%d 0.05\n"
        % (summary["max_eid_new"] - 2, summary["max_eid_new"] - 1, summary["max_eid_new"],
           summary["max_eid_new"] - 2, summary["max_eid_new"] - 1, summary["max_eid_new"]),
        encoding="utf-8")
    out = Path(tmp) / "x.out"
    out.write_text(
        "ITERATION   0\n"
        "Objective Function (Minimize COMPL) =  3.45250E+03\n"
        "Design Volume Fraction              =  3.00000E-01   Mass     =  4.0E-01\n"
        "ITERATION   1\n"
        "Objective Function (Minimize COMPL) =  3.10500E+03\n"
        "Design Volume Fraction              =  3.00000E-01   Mass     =  4.0E-01\n"
        "ITERATION   2\n", encoding="utf-8")

    hist = pp.read_history(str(out))
    check("迭代史读到 2 轮", len(hist) == 2, len(hist))
    k0 = pp.k_from_compliance(3452.497, 2.0e6)
    check("C=3452.497 → K≈10111 N·m/deg", abs(k0 - 10111) < 5, k0)

    iters = pp.read_dens(str(dens))
    check("dens 读到 2 轮", sorted(iters) == [0, 1], sorted(iters))
    check("取最后一轮", iters[max(iters)].get(summary["max_eid_new"]) == 0.05)

    try:
        pp.main(["--dens", str(dens), "--deck", str(deck), "--out", str(out)])
        check("没有扭矩来源 → 报错", False)
    except SystemExit as e:
        check("没有扭矩来源 → 报错", "扭矩" in str(e), e)

    rc = pp.main(["--dens", str(dens), "--deck", str(deck), "--summary", str(summ_path),
                  "--out", str(out), "--thresholds", "0.5,0.9",
                  "--json", str(Path(tmp) / "r.json")])
    check("postprocess 退出码 0", rc == 0, rc)
    rep = json.loads((Path(tmp) / "r.json").read_text(encoding="utf-8"))
    rows = {round(r["threshold"], 1): r for r in rep["thresholds"]}
    check("阈值 0.5 保留 2 个单元", rows[0.5]["elements"] == 2, rows[0.5])
    check("阈值 0.9 只保留 1 个单元", rows[0.9]["elements"] == 1, rows[0.9])
    check("K 变化 +11.2%", abs((rep["history"][-1]["K_Nm_per_deg"] /
                                rep["history"][0]["K_Nm_per_deg"] - 1) - 0.1119) < 0.005,
          rep["history"])


def main():
    print("== test_overlay")
    tests = (test_build, test_desobj_without_output_requests, test_multiple_subcases, test_mass_budget,
             test_include, test_large_field, test_unsupported, test_config_guards,
             test_modes_and_ids, test_postprocess)
    for fn in tests:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                fn(tmp)
            except Exception as e:      # 测试自己崩了也要计数
                check("%s 未抛异常" % fn.__name__, False,
                      "%s: %s" % (type(e).__name__, e))
    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
