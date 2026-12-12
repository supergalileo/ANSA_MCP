"""Offline tests for the biw-stiffness-header scripts.

No ANSA, no OptiStruct, no licence, no network: every fixture is a few lines of
fixed-format Nastran written into a temp dir. What is pinned here:

  * `F = 2.0e6 / b` uses the left-right y distance of the two front seats. The
    12-10 sibling skill had the same class of bug (`F*L*L` off `load[0]`), where
    a two-point-per-side model computed half the torque and the ranking still
    looked right — so the force magnitude is asserted numerically, not just the
    card layout.
  * `EIGRL` field order is `SID, V1, V2, ND` and ND must be an integer;
    `SID, ND, V1, V2` is what OptiStruct rejects with `ERROR #1000`.
  * a bare HyperMesh `.nas` (no `BEGIN BULK` / `ENDDATA`) has to be treated as
    all-bulk, otherwise the emitted deck is ~1 KB and the model is gone.
  * the model's own `SOL / CEND / SUBCASE` block must not be copied into the new
    deck — the header this skill writes replaces it (`#2452` in the sibling).
  * a model that still carries `SPC1` / `FORCE` with our ids is reported, since
    Nastran unions same-SID constraints silently and the boundary ends up wrong.
  * `scan_rbe2` picks one master per quadrant by highest z, and the picks reach
    the SVG so the user can confirm them by eye.

    python skills/biw-stiffness-header/tests/test_build_cases.py
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills" / "biw-stiffness-header" / "scripts"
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


def field(name):
    return name.ljust(8)


def grid(nid, x, y, z):
    return "GRID    %8d%8s%8.1f%8.1f%8.1f" % (nid, "", x, y, z)


def rbe2(eid, master, cm, slaves):
    """RBE2 with 8 slaves on the card, the rest on '+' continuations."""
    out = ["RBE2    %8d%8d%8s%s" % (eid, master, cm, "".join("%8d" % s for s in slaves[:8]))]
    rest = slaves[8:]
    for k in range(0, len(rest), 8):
        out.append("+" + " " * 7 + "".join("%8d" % s for s in rest[k:k + 8]))
    return out


# --- fixture geometry -------------------------------------------------------
# x 0 .. 4000 (车长), y ±800 (车宽), 座位在 x=800 / 3200。b = 1200 mm。
SEAT = {"F_L": 101, "F_R": 102, "R_L": 103, "R_R": 104}
SEAT_XYZ = {"F_L": (800.0, -600.0, 700.0), "F_R": (800.0, 600.0, 700.0),
            "R_L": (3200.0, -600.0, 660.0), "R_R": (3200.0, 600.0, 660.0)}
FRONT_MID = 1
SILL = {"L": 201, "R": 202}            # 门槛 H 点截面候选（x 在 42 % 处、z=300）
SILL_XYZ = {"L": (1808.0, -780.0, 300.0), "R": (1808.0, 780.0, 300.0)}


def body_lines():
    lines = [grid(FRONT_MID, 0.0, 0.0, 500.0)]
    for key, nid in SEAT.items():
        lines.append(grid(nid, *SEAT_XYZ[key]))
    for key, nid in SILL.items():
        lines.append(grid(nid, *SILL_XYZ[key]))
    # 门槛加载点 RBE2 的从节点（±60 mm 盒内），另加几个干扰点
    lines += [grid(211, 1830.0, -790.0, 305.0), grid(212, 1790.0, -800.0, 295.0),
              grid(213, 1840.0, -770.0, 310.0),
              grid(221, 1830.0, 790.0, 305.0), grid(222, 1790.0, 800.0, 295.0),
              grid(223, 1840.0, 770.0, 310.0),
              grid(301, 1808.0, -700.0, 300.0), grid(302, 1808.0, 700.0, 300.0)]
    lines += rbe2(1001, SEAT["F_L"], "123456", [10001, 10002, 10003])
    lines += rbe2(1002, SEAT["F_R"], "123456", [10011])
    lines += rbe2(1003, SEAT["R_L"], "123456", [10021, 10022])
    lines += rbe2(1004, SEAT["R_R"], "123456", list(range(10031, 10045)))  # 14 -> 续行
    return lines


def write_bare(path):
    """HyperMesh 导出的裸 bulk：没有 BEGIN BULK / ENDDATA。"""
    path.write_text("\n".join(body_lines()) + "\n", encoding="utf-8")


def write_with_case_control(path):
    """带自己 SOL/CEND/SUBCASE 的模型，顺便带一张会撞号的 SPC1 1。"""
    head = ["SOL 101", "CEND", "SUBCASE 99", "  LABEL = OLD_RUN", "  SPC = 1",
            "BEGIN BULK", "SPC1    1       123456  103     104"]
    path.write_text("\n".join(head + body_lines() + ["ENDDATA"]) + "\n", encoding="utf-8")


def write_config(path, model, seats=None, **extra):
    cfg = {
        "model": str(model),
        "seats": seats or dict(SEAT),
        "torsion": {"front_mid": FRONT_MID},
        "torsion_moment_Nm": 2000.0,
        "bending_total_N": 3000.0,
        "bending_auto_load": True,
        "bending_load_nodes": {"L": {}, "R": {}},
        "bending_auto_rbe2": True,
        "mode_count": 10,
        "mode_fmax": 60.0,
        "constrain_mode": False,
    }
    cfg.update(extra)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def run(script, args):
    return subprocess.run([sys.executable, str(SCRIPTS / script)] + [str(a) for a in args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def cards_of(text, key):
    return [ln for ln in text.splitlines() if ln[:8].rstrip() == key]


def main():
    print("skills/biw-stiffness-header")
    bc = load("build_cases.py")
    sr = load("scan_rbe2.py")
    tmp = Path(tempfile.mkdtemp(prefix="biwhdr_"))
    try:
        # --- 1. 数字解析 ----------------------------------------------------
        check("D 指数被当成 E", bc.fl("1.5D+03") == 1500.0)
        check("Nastran 的 2.0-3 写法", abs(bc.fl("2.0-3") - 0.002) < 1e-12)
        check("空字段是 0.0", bc.fl("   ") == 0.0)

        # --- 2. 读模型 ------------------------------------------------------
        bare = tmp / "bare.nas"
        write_bare(bare)
        g, ng = bc.read_bbox_grids(bare, ids={103, 104})
        check("按 id 取 GRID", set(g) == {103, 104}, g)
        check("GRID 计数走全文件", ng == 15, ng)          # 15 张 GRID、5 行 RBE2
        check("座点坐标正确", g[103] == (3200.0, -600.0, 660.0), g[103])
        g2, _ = bc.read_bbox_grids(bare, bbox=(1800, 1820, -900, -750, 280, 320))
        check("bbox 过滤", sorted(g2) == [201], sorted(g2))

        head, body = bc.load_model_body(bare)
        check("裸 bulk：没有头部", head == [], head[:3])
        check("裸 bulk：整文件都是 body", len(body) == 20, len(body))

        ctl = tmp / "with_cases.nas"
        write_with_case_control(ctl)
        head, body = bc.load_model_body(ctl)
        check("有 BEGIN BULK 时头部被分出来",
              "SOL" in head[0] and "SUBCASE" in " ".join(head), head[:3])
        check("body 不含 BEGIN BULK", all(ln[:8].rstrip() != "BEGIN" for ln in body))
        check("body 不含 ENDDATA", all(ln[:8].rstrip() != "ENDDATA" for ln in body))

        # --- 3. 撞号检测 ----------------------------------------------------
        check("检出同号 SPC1", bc.find_card_collisions(body) == ["SPC1 1"],
              bc.find_card_collisions(body))
        check("裸 bulk 不误报", bc.find_card_collisions(bc.load_model_body(bare)[1]) == [])

        # --- 4. 扭转 --------------------------------------------------------
        pts = {}
        g, _ = bc.read_bbox_grids(bare, ids=set(SEAT.values()) | {FRONT_MID})
        for key, nid in SEAT.items():
            pts[key] = dict(id=nid, x=g[nid][0], y=g[nid][1], z=g[nid][2])
        pts["front_mid"] = dict(id=FRONT_MID, x=g[FRONT_MID][0],
                                y=g[FRONT_MID][1], z=g[FRONT_MID][2])
        case, cards, meta = bc.case_torsion({"torsion_moment_Nm": 2000.0}, pts, "optistruct")
        f = cards_of("\n".join(cards), "FORCE")
        check("扭转是两个 FORCE", len(f) == 2, f)
        check("b = 前后左右 y 距 1200", meta["lever_mm"] == 1200.0, meta["lever_mm"])
        check("F = 2000 N·m / 1200 mm = 1666.7 N", abs(meta["force_N"] - 1666.6667) < 1e-3,
              meta["force_N"])
        check("两侧力反号", abs(float(f[0][32:40]) + float(f[1][32:40])) < 1e-3,
              (f[0][32:40], f[1][32:40]))
        check("力值落在 Z 分量上（第二个三分量）", f[0][32:40].strip() == "-1666.67", f[0])
        spc = cards_of("\n".join(cards), "SPC1")
        check("扭转约束两张 SPC1", len(spc) == 2, spc)
        check("后座 123456", spc[0][8:16].strip() == "1" and spc[0][16:24].strip() == "123456",
              spc[0])
        check("前中点只约束 Z", spc[1][16:24].strip() == "3", spc[1])
        check("SPCADD 合成 10", any(ln[:8].rstrip() == "SPCADD" and ln[8:16].strip() == "10"
                                    for ln in cards), cards)
        check("LOAD 指向 2", "   LOAD = 2" in case, case)

        _, cards2, meta2 = bc.case_torsion({"torsion_moment_Nm": 2000.0},
                                           {k: v for k, v in pts.items() if k != "front_mid"},
                                           "optistruct")
        check("缺前中点时退回 SPC1 1", "   SPC = 1" in bc.case_torsion(
            {}, {k: v for k, v in pts.items() if k != "front_mid"}, "optistruct")[0])
        check("缺前中点要留警告", any("未找到前保险杠中点" in ln for ln in cards2), cards2)

        # --- 5. 弯曲 --------------------------------------------------------
        xm0 = min(pts["F_L"]["x"], pts["R_L"]["x"])
        xm1 = max(pts["F_L"]["x"], pts["R_L"]["x"])
        scan, _ = bc.read_bbox_grids(bare, bbox=(xm0, xm1, -1200, 1200, -400, 800))
        cfg = {"bending_total_N": 3000.0, "model": str(bare), "bending_auto_rbe2": True}
        case, cards, meta = bc.case_bending(cfg, pts, "optistruct", scan)
        f = cards_of("\n".join(cards), "FORCE")
        check("弯曲两个加载点", len(f) == 2, f)
        check("每侧 -1500 N", all(abs(float(ln[32:40]) + 1500.0) < 1e-6 for ln in f), f)
        check("自动抓点落在门槛候选上", meta["load_nodes"] == [201, 202], meta["load_nodes"])
        check("前减约束 23", any(ln[:8].rstrip() == "SPC1" and ln[16:24].strip() == "23"
                                 for ln in cards))
        rb = cards_of("\n".join(cards), "RBE2")
        check("加载点建了 RBE2", len(rb) == 2 and meta["rbe2"] == [900, 901], meta["rbe2"])
        check("RBE2 主节点就是加载点", rb[0][16:24].strip() == "201", rb[0])

        # --- 6. 模态 --------------------------------------------------------
        case, cards, meta = bc.case_mode({"mode_count": 10, "mode_fmax": 60.0}, pts, "optistruct")
        eig = cards_of("\n".join(cards), "EIGRL")[0]
        check("EIGRL 字段序 SID,V1,V2,ND",
              [eig[8:16].strip(), eig[16:24].strip(), eig[24:32].strip(), eig[32:40].strip()]
              == ["1", "0.0", "60.0", "10"], eig)
        check("ND 是整数不是实数", "." not in eig[32:40], eig)
        check("模态 SOL 103", "   ANALYSIS = MODES" in case, case)
        check("缺省是自由模态", "MODE_FREE" in case[1] and not any(
            "SPC = 10" in ln for ln in case), case)
        case2, cards2, _ = bc.case_mode({"constrain_mode": True}, pts, "optistruct")
        check("约束模态沿用扭转约束", any("SPC = 10" in ln for ln in case2)
              and len(cards_of("\n".join(cards2), "SPC1")) == 2, cards2)

        # --- 7. 格式差异 ----------------------------------------------------
        check("optistruct 静力输出", bc.outputs_for("optistruct", "static") ==
              ["   DISPLACEMENT = ALL", "   STRESS = ALL"])
        check("nastran 静力输出用 PLOT", bc.outputs_for("nastran", "static")[0].endswith("(PLOT) = ALL"))
        check("两个格式的模态位移限定不同",
              bc.outputs_for("optistruct", "mode")[0].endswith("(MODAL) = ALL")
              and bc.outputs_for("nastran", "mode")[0].endswith("(PLOT) = ALL"))
        check("nastran 四张 PARAM", len(bc.params_for("nastran")) == 4)
        check("optistruct 只留 POST", bc.params_for("optistruct") == [
            field("PARAM") + field("POST") + "%8d" % -1])

        # --- 8. 端到端：header 与 deck --------------------------------------
        cfg_path = tmp / "cfg.json"
        write_config(cfg_path, bare)
        out = tmp / "out_header"
        r = run("build_cases.py", [cfg_path, "--emit", "header", "--outdir", out])
        check("header 模式退出 0", r.returncode == 0, r.stderr[-300:])
        inc = (out / "torsion_optistruct.inc").read_text(encoding="utf-8")
        check("header 里没有模型 bulk", "GRID" not in inc)
        check("header 带 SOL 与 CEND", inc.startswith("$") and "\nCEND\n" in inc)
        check("三个工况都出了片段",
              all((out / ("%s_optistruct.inc" % k)).is_file() for k in ("torsion", "bending", "mode")))
        check("摘要 json 有四个座点",
              {"F_L", "F_R", "R_L", "R_R"} <= set(
                  json.loads((out / "cases_summary.json").read_text(encoding="utf-8"))["seats"]))

        out2 = tmp / "out_deck"
        r = run("build_cases.py", [ctl, "--emit", "deck", "--format", "nastran",
                                   "--cases", "torsion,mode", "--outdir", out2])
        # 上面故意把 ctl 当成 config 传，应报错；下面用真 config 再跑
        check("config 传错文件不静默成功", r.returncode != 0)
        r = run("build_cases.py", [cfg_path, "--emit", "deck", "--format", "nastran",
                                   "--cases", "torsion,mode", "--outdir", out2])
        check("deck 模式退出 0", r.returncode == 0, r.stderr[-300:])
        deck = (out2 / "torsion.bdf").read_text(encoding="utf-8")
        check("deck 只有一个 BEGIN BULK", deck.count("BEGIN BULK") == 1, deck.count("BEGIN BULK"))
        check("deck 只有一个 ENDDATA", deck.count("ENDDATA") == 1)
        check("deck 带上了模型 bulk", "GRID           1" in deck, deck[:400])
        check("deck 用 PARAM,POST,-1", "PARAM   POST          -1" in deck, cards_of(deck, "PARAM"))
        check("只出指定工况", (out2 / "mode.bdf").is_file()
              and not (out2 / "bending.bdf").exists())

        out3 = tmp / "out_ctl"
        write_config(tmp / "cfg_ctl.json", ctl)
        r = run("build_cases.py", [tmp / "cfg_ctl.json", "--emit", "deck",
                                   "--cases", "torsion", "--outdir", out3])
        deck = (out3 / "torsion.fem").read_text(encoding="utf-8")
        check("模型自带的 SUBCASE 不进新 deck", "SUBCASE 99" not in deck, deck[:200])
        check("撞号卡被报出来", "SPC1 1" in r.stdout, r.stdout[-400:])
        summ = json.loads((out3 / "cases_summary.json").read_text(encoding="utf-8"))
        check("撞号也写进摘要", summ["card_collisions"] == ["SPC1 1"], summ["card_collisions"])

        # 座点号不存在时不能继续
        bad = tmp / "cfg_bad.json"
        write_config(bad, bare, seats={"F_L": 999, "F_R": SEAT["F_R"],
                                       "R_L": SEAT["R_L"], "R_R": SEAT["R_R"]})
        r = run("build_cases.py", [bad, "--outdir", tmp / "out_bad"])
        check("座点不存在就退出", r.returncode != 0 and "不存在" in (r.stdout + r.stderr),
              (r.returncode, r.stderr[-200:]))

        # --- 9. scan_rbe2 ---------------------------------------------------
        spiders, ncards = sr.read_rbe2(bare)
        check("扫到四张 RBE2", ncards == 4, ncards)
        check("四个主节点", set(spiders) == set(SEAT.values()), set(spiders))
        check("续行的从节点也数进去", spiders[SEAT["R_R"]]["nslave"] == 14,
              spiders[SEAT["R_R"]]["nslave"])
        check("CM 读出来", spiders[SEAT["F_L"]]["cm"] == "123456")

        coords, ngrid = sr.read_grids(bare, set(spiders))
        check("主节点坐标齐全", len(coords) == 4, len(coords))
        allpts = [dict(id=g, x=c[0], y=c[1], z=c[2], n=spiders[g]["nslave"],
                       cm=spiders[g]["cm"]) for g, c in coords.items()]
        quads = {"F_L": (0, 2000, -1e9, 0), "F_R": (0, 2000, 0, 1e9),
                 "R_L": (2000, 4000, -1e9, 0), "R_R": (2000, 4000, 0, 1e9)}
        picks, alts = sr.pick(allpts, quads, 6)
        check("四个象限都挑到点", set(picks) == {"F_L", "F_R", "R_L", "R_R"}, picks)
        check("每象限取 z 最高的", picks["F_L"]["id"] == SEAT["F_L"], picks.get("F_L"))
        check("备选清单非空", all(alts[k] for k in quads))

        svg = tmp / "rbe2.svg"
        sr.write_svg(svg, allpts, dict(x_range=[0, 4000], picks=picks,
                                       mids={"front": None, "rear": None}))
        root = ET.parse(svg).getroot()
        check("SVG 根节点正确", root.tag.endswith("svg"), root.tag)
        text = svg.read_text(encoding="utf-8")
        check("SVG 标出四个节点号", all((" %d<" % p["id"]) in text or ("id=%d" % p["id"]) in text
                                   for p in picks.values()))

        # CLI 全程
        outj = tmp / "rbe2.json"
        r = run("scan_rbe2.py", [bare, "--json", str(outj), "--svg", str(tmp / "cli.svg")])
        check("scan_rbe2 退出 0", r.returncode == 0, r.stderr[-300:])
        res = json.loads(outj.read_text(encoding="utf-8"))
        check("json 里有 picks/mids/x_range",
              set(("picks", "mids", "x_range")) <= set(res), sorted(res))
        check("控制台给出四行建议", r.stdout.count("F_L") + r.stdout.count("前左") >= 1)
        check("SVG 落盘", (tmp / "cli.svg").is_file())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
