#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Build VTD-DS-071 case-control headers (and optionally full decks) for a BIW.

Three cases, each in its own file, exactly as the spec requires ("扭转和弯曲刚度
两个工况需要分别作为一个单独的计算文件进行计算"):

    torsion  前后减振器座/弹簧座  ±F 于 Z，F = 2.0e6 / (左右加载点 y 距)
             约束：前保险杠中点 Z；后左右弹簧座 123456
    bending  门槛加载点左右各 -1500 N（合计 3000 N）
             约束：前左右减振器座 23；后左右弹簧座 123456
    mode     SOL 103 + EIGRL，自由模态（无 SPC）或约束模态（--constrain-mode）

Two output flavours:

    --format optistruct   SOL 101/103 + OUTPUT 段（OptiStruct 原生）
    --format nastran      SOL 101 + PARAM,POST,-1 / SEALL / SUPER / ECHO（规范 3.1）

Two ways to emit:

    --emit header   只输出 *.inc 片段 + 说明（拼到已有 deck 上）
    --emit deck     输出完整 *.fem/*.bdf（原模型 bulk + 头，可直接求解）

Usage
-----
    python build_cases.py config.json [--emit header|deck] [--format optistruct|nastran]
                          [--cases torsion,bending,mode] [--outdir out/cases]

config.json 字段见 assets/config.example.json。最少需要 model + 四个座点。
"""
import argparse
import json
import os
import re
import sys

_NEXP = re.compile(r"^([-+]?[0-9.]+)([-+][0-9]+)$")

CASE_CARDS = {"SPC", "SPC1", "SPCADD", "FORCE", "FORCE1", "FORCE2",
              "LOAD", "PLOAD", "PLOAD2", "PLOAD4", "MOMENT"}
# 本 skill 自己会写出的编号：SPC1 1/2、SPCADD 10、FORCE 2/3、加载点 RBE2 900/901
CASE_IDS = {1, 2, 3, 10, 900, 901}


def find_card_collisions(body):
    """Case-control cards already in the model bulk that would share our ids.

    Nastran unions two `SPC1` with the same SID instead of complaining, so a
    model that still carries its old constraints silently merges with the ones
    this skill adds: the run looks fine and the boundary is wrong. Warn rather
    than guess which side is right.
    """
    hits = []
    for line in body:
        key = line[:8].rstrip()
        if key not in CASE_CARDS:
            continue
        try:
            sid = int(line[8:16])
        except ValueError:
            continue
        if sid in CASE_IDS:
            hits.append("%s %d" % (key, sid))
    return sorted(set(hits))


def fl(s):
    s = s.strip()
    if not s:
        return 0.0
    s = s.replace("D", "E").replace("d", "e")
    if "E" not in s and "e" not in s:
        m = _NEXP.match(s)
        if m:
            s = m.group(1) + "E" + m.group(2)
    return float(s)


def c(name):
    return name.ljust(8)[:8]


def fi(v):
    return str(int(v)).rjust(8)


def rf(v):
    t = "%g" % float(v)
    if not any(ch in t for ch in ".eE"):
        t += ".0"
    return t.rjust(8)


def read_bbox_grids(path, ids=None, bbox=None):
    """Stream GRID cards; keep `ids` and/or everything inside `bbox`."""
    out = {}
    ng = 0
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.decode("latin-1")
            if line[:8].rstrip() != "GRID":
                continue
            ng += 1
            try:
                nid = int(line[8:16])
            except ValueError:
                continue
            if ids is not None and nid not in ids:
                continue
            x, y, z = fl(line[24:32]), fl(line[32:40]), fl(line[40:48])
            if bbox is not None:
                (xa, xb, ya, yb, za, zb) = bbox
                if not (xa <= x <= xb and ya <= y <= yb and za <= z <= zb):
                    continue
            out[nid] = (x, y, z)
    return out, ng


def load_model_body(path):
    """Split a deck into (head, body) at BEGIN BULK / ENDDATA.

    A bare `.nas` from HyperMesh often has no BEGIN BULK / ENDDATA at all — then
    everything is bulk, and the generated header supplies those two cards.

    `key` cannot be used to find BEGIN BULK: fixed-format cards are 8 columns
    wide, so `line[:8]` of "BEGIN BULK" is "BEGIN BU", and comparing it to
    "BEGIN" never matches. Before 2026-12-12 that made every model with its own
    case control look like a bare bulk: `SOL`, `CEND`, `SUBCASE` and a second
    `BEGIN BULK` were copied into the generated deck, which OptiStruct rejects
    with `ERROR #2452 BEGIN BULK repeated in the input file` — nothing solved.
    """
    head, body = [], []
    state = 0
    has_bulk = False
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.decode("latin-1").rstrip("\r\n")
            key = line[:8].rstrip()
            if line.upper().lstrip().startswith("BEGIN BULK"):
                has_bulk = True
                state = 1
                continue
            if key == "ENDDATA":
                state = 2
                continue
            if state == 0:
                head.append(line)
            elif state == 1:
                body.append(line)
    if not has_bulk:                     # 裸 bulk 文件：全部都是 body
        body, head = head, []
    return head, body


def pick_bending_node(grids, x_target, y_sign, z_hint):
    """Sill node nearest to (x_target, y_sign*ymax, z_hint) — the H-point section."""
    ymax = max(abs(y) for _, y, _ in grids.values()) if grids else 1.0
    best = None
    for nid, (x, y, z) in grids.items():
        if (y > 0) != (y_sign > 0):
            continue
        d = abs(x - x_target) + abs(abs(y) - 0.96 * ymax) * 1.5 + abs(z - z_hint) * 1.5
        if best is None or d < best[0]:
            best = (d, nid, x, y, z)
    return best


def rbe2_card(rid, master, slaves):
    """RBE2 with 8 slaves on the first line, then '+' continuations."""
    out = []
    sl = list(slaves)
    head = c("RBE2") + fi(rid) + fi(master) + fi(123456)
    first = sl[:8]
    out.append(head + "".join(fi(n) for n in first))
    rest = sl[8:]
    for k in range(0, len(rest), 8):
        out.append("+" + " " * 7 + "".join(fi(n) for n in rest[k:k + 8]))
    return out


def case_torsion(cfg, pts, fmt):
    fl_, fr, rl, rr = pts["F_L"], pts["F_R"], pts["R_L"], pts["R_R"]
    b = abs(pts["F_R"]["y"] - pts["F_L"]["y"])
    T = cfg.get("torsion_moment_Nm", 2000.0)
    F = T * 1000.0 / b                      # N per side
    front_mid = pts.get("front_mid")
    lines = ["$ ---- 扭转刚度（VTD-DS-071 §2.4-1，承载式）",
             "$   约束：前保险杠中点 Z；后左右弹簧座 123456",
             "$   加载：前左右减振器座 ±F*Z，F = %.1f N·m / %.1f mm = %.1f N" % (T, b, F),
             "$   CM=12 用于两侧安装点：放开绕 Y 自由转动，避免过约束"]
    # 后座：123456；若两侧点在同一 RBE2 上会被重复约束，分开写
    lines.append(c("SPC1") + fi(1) + fi(123456) + fi(rl["id"]) + fi(rr["id"]))
    if front_mid:
        lines.append(c("SPC1") + fi(2) + fi(3) + fi(front_mid["id"]))
        lines.append(c("SPCADD") + fi(10) + fi(1) + fi(2))
        spc_id = 10
    else:
        lines.append("$ !! 未找到前保险杠中点节点：在 config 里给 torsion.front_mid，或用 SPC1 2 3 <节点>")
        spc_id = 1
    # 两侧反号，形成力偶
    lines.append(c("FORCE") + fi(2) + fi(fl_["id"]) + fi(0) + rf(-F) + rf(0.0) + rf(0.0) + rf(1.0))
    lines.append(c("FORCE") + fi(2) + fi(fr["id"]) + fi(0) + rf(F) + rf(0.0) + rf(0.0) + rf(1.0))
    case = ["SUBCASE 1", "   LABEL = TORSION_%gNm" % T, "   ANALYSIS = STATICS",
            "   SPC = %d" % spc_id, "   LOAD = 2"]
    meta = dict(kind="torsion", moment_Nm=T, lever_mm=b, force_N=F,
                spc_nodes=[rl["id"], rr["id"]] + ([front_mid["id"]] if front_mid else []),
                load_nodes=[fl_["id"], fr["id"]])
    return case, lines, meta


def case_bending(cfg, pts, fmt, grids_for_load):
    fl_, fr, rl, rr = pts["F_L"], pts["F_R"], pts["R_L"], pts["R_R"]
    P = cfg.get("bending_total_N", 3000.0)
    half = P / 2.0
    bl = cfg.get("bending_load_nodes") or {}
    auto = cfg.get("bending_auto_load", True)
    lines = ["$ ---- 弯曲刚度（VTD-DS-071 §2.4-2，承载式）",
             "$   约束：前左右减振器座 YZ；后左右弹簧座 123456",
             "$   加载：门槛上 H 点截面左右各 -%.0f N（合计 %.0f N），加载点建 RBE2" % (half, P)]
    lines.append(c("SPC1") + fi(1) + fi(23) + fi(fl_["id"]) + fi(fr["id"]))
    lines.append(c("SPC1") + fi(2) + fi(123456) + fi(rl["id"]) + fi(rr["id"]))
    lines.append(c("SPCADD") + fi(10) + fi(1) + fi(2))

    loads = []
    for tag, sign in (("L", -1), ("R", 1)):
        nid = (bl.get(tag) or {}).get("node")
        if nid is None and auto and grids_for_load:
            xs = [v[0] for v in grids_for_load.values()]
            xm = cfg.get("bending_load_x") or (min(xs) + 0.42 * (max(xs) - min(xs)))
            zh = cfg.get("bending_load_z", 300.0)
            hit = pick_bending_node(grids_for_load, xm, sign, zh)
            nid = hit[1] if hit else None
        if nid is None:
            lines.append("$ !! 缺弯曲加载点（%s 侧）：在 config 的 bending_load_nodes 里给节点号" % tag)
            continue
        loads.append(dict(side=tag, node=nid))
        lines.append(c("FORCE") + fi(3) + fi(nid) + fi(0) + rf(-half) + rf(0.0) + rf(0.0) + rf(1.0))

    # 加载点 RBE2：主节点=加载节点，从节点=50 mm 内门槛/侧围节点
    rid = 900
    for ld in loads:
        nid = ld["node"]
        box = None
        if grids_for_load and nid in grids_for_load:
            x, y, z = grids_for_load[nid]
            box = (x - 60, x + 60, y - 60, y + 60, z - 60, z + 60)
        slaves = []
        if box and cfg.get("bending_auto_rbe2", True):
            near, _ = read_bbox_grids(cfg["model"], bbox=box)
            slaves = sorted(n for n in near if n != nid)[:16]
        if slaves:
            lines.extend(rbe2_card(rid, nid, slaves))
            ld["rbe2"] = rid
            rid += 1
        else:
            lines.append("$ !! 加载点 %d 的 50 mm 内没抓到从节点，未建 RBE2（会偏刚）" % nid)

    case = ["SUBCASE 1", "   LABEL = BENDING_%gN" % P, "   ANALYSIS = STATICS",
            "   SPC = 10", "   LOAD = 3"]
    meta = dict(kind="bending", total_N=P, per_side_N=half,
                spc_nodes=[fl_["id"], fr["id"], rl["id"], rr["id"]],
                load_nodes=[d["node"] for d in loads],
                rbe2=[d.get("rbe2") for d in loads if d.get("rbe2")])
    return case, lines, meta


def case_mode(cfg, pts, fmt):
    nmod = int(cfg.get("mode_count", 10))
    f2 = float(cfg.get("mode_fmax", 60.0))
    constrained = bool(cfg.get("constrain_mode", False))
    # EIGRL 字段顺序 = SID, V1, V2, ND；ND 必须是整数，写实数会报 ERROR 1000
    lines = ["$ ---- 模态（规范未定义，按工程惯例：自由模态 / 可选约束模态）",
             "$  EIGRL 字段顺序 = SID, V1, V2, ND；ND 必须是整数",
             c("EIGRL") + fi(1) + rf(0.0) + rf(f2) + fi(nmod)]
    case = ["SUBCASE 1", "   LABEL = MODE_FREE" if not constrained else "   LABEL = MODE_CONSTRAINED",
            "   ANALYSIS = MODES", "   METHOD = 1"]
    if constrained:
        lines.append("$ 约束模态：沿用扭转工况的约束")
        lines.append(c("SPC1") + fi(1) + fi(123456) + fi(pts["R_L"]["id"]) + fi(pts["R_R"]["id"]))
        lines.append(c("SPC1") + fi(2) + fi(3) + fi(pts["F_L"]["id"]))
        lines.append(c("SPCADD") + fi(10) + fi(1) + fi(2))
        case.append("   SPC = 10")
    meta = dict(kind="mode", nmod=nmod, fmax=f2, constrained=constrained)
    return case, lines, meta


def outputs_for(fmt, kind="static"):
    if kind == "mode":
        return (["   DISPLACEMENT(PLOT) = ALL"] if fmt == "nastran"
                else ["   DISPLACEMENT(MODAL) = ALL"])
    if fmt == "nastran":
        return ["   DISPLACEMENT(PLOT) = ALL", "   STRESS(PLOT) = ALL",
                "$ 规范 3.1 控制参数（Nastran）：POST -1 / SEALL / SUPER / ECHO"]
    return ["   DISPLACEMENT = ALL", "   STRESS = ALL"]


def params_for(fmt):
    if fmt == "nastran":
        return [c("PARAM") + c("POST") + fi(-1),
                c("PARAM") + c("SEALL") + c("ALL"),
                c("PARAM") + c("SUPER") + c("ALL"),
                c("PARAM") + c("ECHO") + c("NONE")]
    return [c("PARAM") + c("POST") + fi(-1)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--emit", choices=("header", "deck"), default="header")
    ap.add_argument("--format", choices=("optistruct", "nastran"), default="optistruct")
    ap.add_argument("--cases", default="torsion,bending,mode")
    ap.add_argument("--outdir", default=None)
    a = ap.parse_args()

    cfg = json.load(open(a.config, encoding="utf-8"))
    model = cfg["model"]
    outdir = a.outdir or cfg.get("outdir") or os.path.join(os.path.dirname(os.path.abspath(a.config)), "cases")
    os.makedirs(outdir, exist_ok=True)

    rbe = cfg["seats"]
    pts = {}
    need = [rbe["F_L"], rbe["F_R"], rbe["R_L"], rbe["R_R"]]
    grids, ngrid = read_bbox_grids(model, ids=set(need))
    for key in ("F_L", "F_R", "R_L", "R_R"):
        nid = rbe[key]
        if nid not in grids:
            sys.exit("座点 %s = %d 在模型 GRID 里不存在" % (key, nid))
        pts[key] = dict(id=nid, x=grids[nid][0], y=grids[nid][1], z=grids[nid][2])
    fm = cfg.get("torsion", {}).get("front_mid")
    if fm:
        g2, _ = read_bbox_grids(model, ids={fm})
        if fm not in g2:
            sys.exit("torsion.front_mid = %d 不存在" % fm)
        pts["front_mid"] = dict(id=fm, x=g2[fm][0], y=g2[fm][1], z=g2[fm][2])
    print("模型 %s：GRID %d 个，四个座点已定位" % (os.path.basename(model), ngrid))
    for k in ("F_L", "F_R", "R_L", "R_R"):
        p = pts[k]
        print("  %-3s %-8d (%.1f, %.1f, %.1f)" % (k, p["id"], p["x"], p["y"], p["z"]))

    want = [s.strip() for s in a.cases.split(",") if s.strip()]
    summary = {}
    head, body = load_model_body(model)
    if head:
        print("  输入模型自带工况段 %d 行，新 deck 用本次生成的 header 取代" % len(head))
    collisions = find_card_collisions(body)
    if collisions:
        print("  !! 模型 bulk 里已有同号工况卡：%s —— 会和生成的合并，边界可能不对"
              % ", ".join(collisions))

    for kind in want:
        if kind == "torsion":
            case, cards, meta = case_torsion(cfg, pts, a.format)
        elif kind == "bending":
            # 加载点搜索范围：前后座之间、|y| 外侧
            xm0 = min(pts["F_L"]["x"], pts["R_L"]["x"])
            xm1 = max(pts["F_L"]["x"], pts["R_L"]["x"])
            scan, _ = read_bbox_grids(model, bbox=(xm0, xm1, -1200, 1200, -400, 800))
            case, cards, meta = case_bending(cfg, pts, a.format, scan)
        elif kind == "mode":
            case, cards, meta = case_mode(cfg, pts, a.format)
        else:
            continue

        sol = "SOL 103" if kind == "mode" else "SOL 101"
        hdr = ["$ " + "=" * 74,
               "$  %s  —  VTD-DS-071  %s" % (kind.upper(), a.format),
               "$  由 biw-stiffness-header 生成；座点来自 config 的 seats 段",
               "$ " + "=" * 74,
               sol, "CEND",
               "TITLE = BIW %s - %s" % (kind, a.format)]
        hdr += case + outputs_for(a.format, kind)
        hdr += ["BEGIN BULK"] + params_for(a.format)

        if a.emit == "deck":
            fn = os.path.join(outdir, "%s.%s" % (kind, "bdf" if a.format == "nastran" else "fem"))
            with open(fn, "w", encoding="utf-8", errors="replace") as fh:
                fh.write("\n".join(hdr) + "\n")
                fh.write("\n".join(body) + "\n")
                fh.write("\n".join(cards) + "\nENDDATA\n")
            print("  deck  -> %s" % fn)
        else:
            fn = os.path.join(outdir, "%s_%s.inc" % (kind, a.format))
            with open(fn, "w", encoding="utf-8", errors="replace") as fh:
                fh.write("\n".join(hdr) + "\n")
                fh.write("$\n$ ---- 以下卡片加到原 deck 的 ENDDATA 之前 ----\n")
                fh.write("\n".join(cards) + "\n")
            print("  片段  -> %s" % fn)
        summary[kind] = dict(meta=meta, file=os.path.basename(fn), format=a.format)

    with open(os.path.join(outdir, "cases_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(dict(model=os.path.abspath(model), seats=pts, cases=summary,
                       card_collisions=collisions),
                  fh, indent=2, ensure_ascii=False)
    print("\n摘要 -> %s" % os.path.join(outdir, "cases_summary.json"))


if __name__ == "__main__":
    main()
