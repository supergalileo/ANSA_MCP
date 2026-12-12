"""Offline tests for biw-overlay-topology (no ANSA, no OptiStruct, no licence).

Every fixture is a dozen lines of 8-column fixed-format Nastran written to a
temp dir. The behaviours pinned here were all found on 2026-12-12 by running the
generated deck through OptiStruct 2020:

  * free-format bulk caps at 9 fields → `ERROR #1993`, so DTPL must be fixed-field;
  * DTPL takes at most 6 PIDs and **no** PID continuation line
    (`#1485 field 2 unrecognized label`, `#1490 unexpected continuation card`);
  * `MEMBSIZ` has to sit on a `+` continuation line, otherwise `#1000 field #9`;
  * the overlay PSHELL must stop after PID/MID/T (any T0/MID2 there and the
    design layer keeps a minimum thickness instead of vanishing);
  * new element ids have to clear **every** C-card, not just the shells: a deck
    with CHEXA above the shell max produced `ERROR 13 Element repeated`.

    python skills/biw-overlay-topology/tests/test_overlay.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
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


def grid(nid, x, y, z):
    return f8("GRID") + f8(nid) + f8("") + f8(x) + f8(y) + f8(z)


def quad(eid, pid, ns):
    return f8("CQUAD4") + f8(eid) + f8(pid) + "".join(f8(n) for n in ns)


def deck_lines():
    """3 shells (2 steel + 1 aluminium) + one CHEXA whose id is the model max."""
    L = ["SOL 101", "CEND", "TITLE = fixture", "SUBCASE 1",
         "   SPC = 1", "   LOAD = 2", "   DISPLACEMENT = ALL", "   STRESS = ALL",
         "BEGIN BULK"]
    L += [grid(1, 0, 0, 0), grid(2, 100, 0, 0), grid(3, 100, 100, 0),
          grid(4, 0, 100, 0), grid(5, 0, 200, 0), grid(6, 100, 200, 0)]
    L += [f8("PSHELL") + f8(10) + f8(5) + f8(1.2),
          f8("PSHELL") + f8(20) + f8(6) + f8(1.5),
          f8("MAT1") + f8(5) + f8(210000.0) + f8("") + f8(0.3) + f8(7.85e-9),
          f8("MAT1") + f8(6) + f8(69000.0) + f8("") + f8(0.3) + f8(2.7e-9)]
    L += [quad(100, 10, [1, 2, 3, 4]), quad(101, 10, [2, 5, 6, 3]), quad(102, 20, [1, 2, 6, 5])]
    L += [f8("CHEXA") + f8(500000) + f8(10) + "".join(f8(n) for n in (1, 2, 3, 4, 5, 6, 1, 2))]
    L += [f8("SPC1") + f8(1) + f8("123456") + f8(5) + f8(6),
          f8("FORCE") + f8(2) + f8(1) + f8(0) + f8(100.0) + f8(0.0) + f8(0.0) + f8(1.0),
          "ENDDATA"]
    return L


def make_case(tmp, cfg_over=None, deck=None):
    model = Path(tmp) / "model.nas"
    model.write_text("\n".join(deck or deck_lines()) + "\n")
    cfg = {
        "model": str(model),
        "out": str(Path(tmp) / "topo.fem"),
        "overlay_thickness": 0.8,
        "volume_fraction": 0.3,
        "mindim": 20.0,
        "desmax": 6,
        "first_overlay_pid": 9001,
        "region": {"x": [-10.0, 200.0], "abs_y_max": 1000.0, "z": [-10.0, 10.0],
                   "horizontal_only": False},
    }
    cfg.update(cfg_over or {})
    path = Path(tmp) / "cfg.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path, cfg


def read_out(path):
    return Path(path).read_text(errors="ignore").splitlines()


def test_build(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp)
    rc = bo.main([str(cfgp)])
    check("build 退出码 0", rc == 0, rc)
    out = Path(cfg["out"])
    check("deck 写出来了", out.exists())
    lines = read_out(out)
    body = "\n".join(lines)

    check("SOL 101 换成 SOL 200", "SOL 200" in body and "SOL 101" not in body)
    check("DENSITY(OPTI) 已注入", "DENSITY, OPTI, DES, TOPO, YES" in body)
    check("DESGLB 已注入", "DESGLB = 2" in body)
    check("DESOBJ 只注入一次", [s for s in lines if s.strip().upper().startswith("DESOBJ")] == ["   DESOBJ = 1"],
          [s for s in lines if "DESOBJ" in s.upper()])

    # 单元号必须越过 CHEXA 500000，不能只看壳单元
    overlay = []
    for s in lines:
        if s[:8].strip().upper() == "CQUAD4":
            if int(s[16:24]) >= 9001:
                overlay.append(s)
    check("overlay 单元数 = 3", len(overlay) == 3, len(overlay))
    check("新单元号都 > 500000", all(int(s[8:16]) > 500000 for s in overlay),
          [int(s[8:16]) for s in overlay])

    # 共用节点：每个 overlay 单元的节点串必须与原单元完全一致
    orig = {}
    for s in lines:
        if s[:8].strip().upper() == "CQUAD4" and int(s[16:24]) < 9001:
            orig[tuple(int(s[i:i + 8]) for i in range(24, 56, 8))] = int(s[8:16])
    shared = all(tuple(int(s[i:i + 8]) for i in range(24, 56, 8)) in orig for s in overlay)
    check("每个 overlay 单元都有同节点的原单元", shared)

    # 材料分组：钢 9001 / 铝 9002
    pshell = {}
    for s in lines:
        if s[:8].strip().upper() == "PSHELL" and int(s[8:16]) >= 9001:
            pshell[int(s[8:16])] = (int(s[16:24]), s[24:32].strip(), s[32:].strip())
    check("按材料分成 2 个 PSHELL", len(pshell) == 2, pshell)
    check("PSHELL 厚度 0.8", all(abs(float(v[1]) - 0.8) < 1e-9 for v in pshell.values()), pshell)
    check("PSHELL 不写 T0/MID2（最小厚度才能到 0）",
          all(v[2] == "" for v in pshell.values()), pshell)

    dtpl = [s for s in lines if s[:8].strip().upper() == "DTPL"]
    cont = [s for s in lines if s.startswith("+") and "MEMBSIZ" in s]
    check("DTPL 一张卡", len(dtpl) == 1, dtpl)
    check("DTPL ≤ 80 列", all(len(s) <= 80 for s in dtpl), [len(s) for s in dtpl])
    check("MEMBSIZ 在续行", len(cont) == 1, cont)
    check("objective/constraint 成对", "DRESP1,1,comp,COMP" in body and "DCONSTR,2,2,,0.3" in body)

    summary = json.loads((out.with_name(out.stem + "_summary.json")).read_text(encoding="utf-8"))
    check("摘要记录 3 个设计单元", summary["selected"] == 3, summary["selected"])
    check("质量按 MAT1 密度算（钢 2×0.0628 + 铝 0.0432 kg）",
          abs(summary["mass_full_kg"] - 0.169) < 0.01, summary["mass_full_kg"])
    check("自检无问题", summary["problems"] == [], summary["problems"])


def test_pid_mode(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, {"pids": [20], "region": {"x": [-1e9, 1e9]}})
    rc = bo.main([str(cfgp)])
    check("pids 白名单模式退出码 0", rc == 0, rc)
    lines = read_out(cfg["out"])
    pshell = [s for s in lines if s[:8].strip().upper() == "PSHELL" and int(s[8:16]) >= 9001]
    check("pids 模式只生成 1 个 PSHELL", len(pshell) == 1, pshell)
    check("pids 模式 MID 是 6", int(pshell[0][16:24]) == 6, pshell[0])


def test_guards(tmp):
    bo = load("build_overlay.py")
    cfgp, cfg = make_case(tmp, {"region": {"x": [9000.0, 9100.0]}, "pids": None})
    try:
        bo.main([str(cfgp)])
        check("空选域应当报错", False)
    except SystemExit:
        check("空选域应当报错", True)

    cfgp2, cfg2 = make_case(tmp, {"first_overlay_pid": 10})
    try:
        bo.main([str(cfgp2)])
        check("overlay PID 撞号应当报错", False)
    except SystemExit:
        check("overlay PID 撞号应当报错", True)


def test_postprocess(tmp):
    pp = load("postprocess.py")
    cfgp, cfg = make_case(tmp)
    pp_build = load("build_overlay.py")
    pp_build.main([str(cfgp)])
    deck = Path(cfg["out"])
    summary = json.loads(deck.with_name(deck.stem + "_summary.json").read_text(encoding="utf-8"))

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
    check("取最后一轮", iters[max(iters)].get(summary["max_eid_new"]) == 0.05,
          iters[max(iters)])

    rc = pp.main(["--dens", str(dens), "--deck", str(deck), "--summary",
                  str(deck.with_name(deck.stem + "_summary.json")),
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
    with tempfile.TemporaryDirectory() as tmp:
        test_build(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_pid_mode(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_guards(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_postprocess(tmp)
    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
