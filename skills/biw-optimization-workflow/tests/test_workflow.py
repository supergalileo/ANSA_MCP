"""Offline tests for biw-optimization-workflow (no ANSA, no OptiStruct, no licence).

The orchestration layer owns no physics. What is pinned here is the part that can
rot silently if it is wrong:

  * G0 must read the *same* baseline the two skills will use — compliance
    (`K = T²/(2C)`) and the `KTOR` equation must agree, and a disagreement is a
    failed gate, not a warning;
  * G1 must refuse a candidate list whose DSA baseline is more than 1 % away from
    G0 (different clamps/measure points/torque), and must drop parts whose dK is
    not positive unless explicitly forced;
  * G2's config may only carry the `kg` budget — the volume-fraction conversion
    belongs to build_overlay.py, which knows the area and the density;
  * the report must never claim a stiffness gain when G2 is not converged: the
    overlay model is面内偏高 / 面外偏低, so the direction of the error is unknown.

    python skills/biw-optimization-workflow/tests/test_workflow.py
"""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills" / "biw-optimization-workflow" / "scripts"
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


def run(fn, argv):
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            rc = fn(argv)
        return rc, buf.getvalue(), None
    except SystemExit as e:
        return None, buf.getvalue(), str(e)


OUT_COMPLIANCE = """\
  Total # of Degrees of Freedom        :   8583608
 Subcase   Compliance     Epsilon
       1  3.452497E+03 -3.228330E-10
"""

OUT_KTOR = """\
      20 EQATN KTOR              1       --    --   5.792900E+08  >  5.700000E+08  0.0 A
"""


def write_sens(tmp, k0=10111.0, tag=""):
    p = Path(tmp) / ("sens%s.csv" % tag)
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["desvar", "pid", "t", "dK_Nmdeg_per_mm", "dK_per_kg"])
        w.writerow([1, 10, 1.2, 100.0, 10.0])
        w.writerow([2, 20, 1.5, 50.0, 40.0])
        w.writerow([3, 30, 1.0, -30.0, -5.0])
    m = Path(tmp) / ("meta%s.json" % tag)
    m.write_text(json.dumps({"k0": k0, "n_dv": 3, "comp_sign": 1.0}), encoding="utf-8")
    return p, m


def init_plan(tmp, plan=None):
    pl = load("plan.py")
    path = Path(tmp) / "plan.json"
    rc, out, err = run(pl.main, ["init", "--out", str(path),
                                 "--model", str(Path(tmp) / "BIW.nas"),
                                 "--project", "fixture",
                                 "--moment", "2000",
                                 "--seats", "11,12,13,14",
                                 "--front-mid", "15",
                                 "--budget-kg", "3.0"])
    return pl, path, rc, err


def test_init(tmp):
    pl, path, rc, err = init_plan(tmp)
    check("init 退出码 0", rc == 0, (rc, err))
    p = json.loads(path.read_text(encoding="utf-8"))
    check("plan schema=1", p["schema"] == 1, p.get("schema"))
    check("四个座点写进去了", p["case"]["seats"] == [11, 12, 13, 14], p["case"]["seats"])
    check("预算与扭矩写进去了", p["budget_kg"] == 3.0 and p["case"]["moment_Nm"] == 2000.0)
    check("provenance 记了时间与 git",
          bool(p["provenance"]["created"]) and "git" in p["provenance"], p["provenance"])
    check("两个阶段初始 pending",
          p["stages"]["g1"]["status"] == "pending" and p["stages"]["g2"]["status"] == "pending")

    rc2, _o, err2 = run(pl.main, ["init", "--out", str(Path(tmp) / "p2.json"),
                                  "--model", "x.nas", "--seats", "1,2", "--front-mid", "3",
                                  "--budget-kg", "1"])
    check("座点不足 4 个时拒绝", rc2 is None and "4 个" in (err2 or ""), err2)


def test_baseline(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "torsion.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    rc, out, err = run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    p = json.loads(path.read_text(encoding="utf-8"))
    check("compliance 基线可读", rc == 0, (rc, err))
    check("K = T²/(2C) ≈ 10111 N·m/deg", abs(p["baseline"]["k_t0"] - 10111) < 5,
          p["baseline"]["k_t0"])
    check("来源记为 compliance", p["baseline"]["source"] == "compliance")
    check("DOF 一并记下", p["baseline"]["dof"] == 8583608, p["baseline"]["dof"])

    pl2, path2, _rc2, _e2 = init_plan(tmp, None) if False else (pl, Path(tmp) / "plan2.json", 0, None)
    run(pl.main, ["init", "--out", str(path2), "--model", str(Path(tmp) / "B.nas"),
                  "--seats", "1,2,3,4", "--front-mid", "5", "--budget-kg", "2"])
    outk = Path(tmp) / "sens.out"
    outk.write_text(OUT_KTOR, encoding="utf-8")
    rc3, _o3, err3 = run(pl.main, ["baseline", "--plan", str(path2), "--out-file", str(outk)])
    p2 = json.loads(path2.read_text(encoding="utf-8"))
    check("KTOR 基线可读且换算一致", rc3 == 0 and abs(p2["baseline"]["k_t0"] - 10111) < 5,
          (rc3, err3, p2["baseline"].get("k_t0")))

    bad = Path(tmp) / "empty.out"
    bad.write_text("no results here\n", encoding="utf-8")
    rc4, _o4, err4 = run(pl.main, ["baseline", "--plan", str(path2), "--out-file", str(bad)])
    check("读不到 K 时报错", rc4 is None and "没读到" in (err4 or ""), err4)


def test_candidates(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    rc, out, err = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                                 "--meta", str(meta), "--top", "2"])
    p = json.loads(path.read_text(encoding="utf-8"))
    g1 = p["stages"]["g1"]
    check("候选件选择成功", rc == 0, (rc, err))
    check("按 |dK|/kg 排序且只取 2 件", [c["pid"] for c in g1["candidates"]] == [20, 10],
          g1["candidates"])
    check("dK<=0 的件被过滤并计数", g1["negative_filtered"] == 1, g1["negative_filtered"])

    # 基线对不上（5%）→ 拒绝而不是"继续选"
    sens2, meta2 = write_sens(tmp, k0=10111 * 1.05, tag="2")
    rc2, _o2, err2 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens2),
                                   "--meta", str(meta2), "--top", "2"])
    check("DSA 基线偏离 G0 >1% 时拒绝", rc2 is None and "相差" in (err2 or ""), err2)

    # 全部 dK<=0 → 默认拒绝（符号问题），--allow-negative 才继续
    sens3 = Path(tmp) / "neg.csv"
    with open(sens3, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["desvar", "pid", "t", "dK_Nmdeg_per_mm", "dK_per_kg"])
        w.writerow([1, 10, 1.2, -100.0, -10.0])
        w.writerow([2, 20, 1.5, -50.0, -5.0])
    rc3, _o3, err3 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens3),
                                   "--meta", str(meta), "--top", "2"])
    check("全负 dK 默认拒绝", rc3 is None and "dK>0" in (err3 or ""), err3)


def test_overlay_config(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                  "--meta", str(meta), "--top", "2"])
    occ = Path(tmp) / "overlay.json"
    rc, _o, err = run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ),
                                "--mode", "final"])
    cfg = json.loads(occ.read_text(encoding="utf-8"))
    check("overlay config 生成", rc == 0 and occ.exists(), (rc, err))
    check("selection=pids 且只带候选件", cfg["selection"] == "pids" and cfg["pids"] == [20, 10],
          cfg.get("pids"))
    check("预算以 kg 传递（体积分数由 overlay 自己折算）",
          cfg["budget"]["mass_kg_target"] == 3.0 and "volume_fraction" not in cfg["budget"],
          cfg["budget"])
    check("模式传下去", cfg["mode"] == "final")
    p = json.loads(path.read_text(encoding="utf-8"))
    check("plan 记下 G2 config", p["stages"]["g2"]["status"] == "config_ready"
          and p["stages"]["g2"]["config"].endswith("overlay.json"), p["stages"]["g2"])


def test_gate_and_report(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                  "--meta", str(meta), "--top", "2"])
    occ = Path(tmp) / "overlay.json"
    run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ)])

    rc, out, _e = run(pl.main, ["gate", "--plan", str(path), "--stage", "g1"])
    check("G1 门禁通过", rc == 0, (rc, out))
    rc2, out2, _e2 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g2"])
    check("G2 未收敛时门禁失败", rc2 == 1 and "不能写刚度提升" in out2, (rc2, out2))

    p = json.loads(path.read_text(encoding="utf-8"))
    p["baseline"]["conflict"] = True
    path.write_text(json.dumps(p), encoding="utf-8")
    rc3, out3, _e3 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g0"])
    check("基线冲突时 G0 失败", rc3 == 1 and "FAIL" in out3, out3)

    rep = Path(tmp) / "report.md"
    run(pl.main, ["report", "--plan", str(path), "--out", str(rep)])
    md = rep.read_text(encoding="utf-8")
    check("报告列出候选件", "| 20 |" in md and "| 10 |" in md, md[:400])
    check("未收敛时不写刚度提升", "不得" in md and "提升 X%" in md, md[-400:])
    import re as _re
    m = _re.search(r"\| 基线 K \| ([0-9]+)", md)
    check("报告记录基线 K（与 G0 一致）", m and abs(int(m.group(1)) - 10111) <= 5,
          m.group(1) if m else md[:200])


def main():
    print("== test_workflow")
    tests = (test_init, test_baseline, test_candidates, test_overlay_config,
             test_gate_and_report)
    for fn in tests:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                fn(tmp)
            except Exception as e:
                check("%s 未抛异常" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))
    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
