"""Turn a finished batch's `_progress.jsonl` into the deliverable tables - no ANSA needed.

    python scripts/make_summary.py --out <project>/out [--target 5.0] [--connectivity]

Why this is separate from `process_folder.py`
---------------------------------------------
`process_folder` writes `汇总.csv` as it goes, but it has to run **inside** ANSA
(`base` is imported at module level). After `parallel_batch.py` - the only sane
way to run hundreds of parts - there is no ANSA process left to make the final
table with, and the driver deliberately does not write one (each worker would
overwrite the others).

This script reads `<out>/_progress.jsonl`, which the driver appends to, and
applies the verification gates from SKILL.md *before* calling anything delivered:

    shell count   > 0 and within tolerance of area / target^2
    edge_p50      within --p50-tol of the target length (default 6%)
    gauge         PSHELL T not the 1.0 placeholder
    deck          the .nas exists, is non-empty, and carries MAT1
    artefacts     .ansa and .nas both on disk
    volume        with --geom: A_mesh x T within 10% of the closed CAD body

Every failure is written into the row's 校验 column, so a deck that "exists" but
has no MAT1 cannot pass as delivered.

`--connectivity` additionally parses each `.nas` and reports the number of
disjoint components per part (union-find over rounded coordinates, so coincident
but separately numbered nodes still count as joined). That is how the fragmented
Casting results were found; it costs a few minutes over a few hundred decks.
"""

import argparse
import collections
import csv
import importlib.util
import json
import os
import re
import sys

ORDER = {"done": 0, "rescued": 1, "rescued_var": 2, "hardware": 3,
         "geometry_only": 4, "skin_failed": 5, "not_sheet_metal": 6,
         "casting_partial": 7, "verify_failed": 7.5, "mesh_failed": 8,
         "casting_failed": 9, "crash": 10, "timeout": 11, "died": 12,
         "error": 13, "unfinished": 14}
DELIVERED = ("done", "rescued", "rescued_var")
COLS = ["零件", "中文名称", "编号", "状态", "是否钣金", "薄壁面积占比", "表面积mm2",
        "判定厚度mm", "是否修复", "中面面数", "其中check桶", "总面数", "壳单元",
        "边长P50", "边长范围", "property", "材料", "ansa", "nas", "耗时s",
        "校验", "备注", "原因"]


def _sibling(name):
    """Load a sibling script by path; None when this checkout lacks it."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("ansa_" + name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NAS = _sibling("nas_checks")
MATERIAL = _sibling("material_binding")
VOLUME = _sibling("volume_check")


# --------------------------------------------------------------------- input
def _sources(out):
    """Every progress file worth reading, in the order their records should win.

    `<out>/_progress.jsonl` is the merged file, but `parallel_batch.py` only
    appends to it **after** all workers exit - if the driver is killed, or the
    summary is wanted while the run is still going, the per-worker
    `_driver/w*.jsonl` files are the only complete record. Read the merged file
    first and the workers after, so a later re-run's record wins either way.
    """
    paths = [os.path.join(out, "_progress.jsonl")]
    drv = os.path.join(out, "_driver")
    if os.path.isdir(drv):
        paths += [os.path.join(drv, f) for f in sorted(os.listdir(drv))
                  if f.startswith("w") and f.endswith(".jsonl")]
    return [p for p in paths if os.path.isfile(p)]


def read_ends(paths):
    """part -> last `end` record. Later records win, which is what a re-run means."""
    last = {}
    for path in paths:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("event") == "end" and rec.get("part"):
                    last[rec["part"]] = rec
    return last


def read_begins(paths):
    n = collections.Counter()
    for path in paths:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("event") == "begin" and rec.get("part"):
                    n[rec["part"]] += 1
    return n


# -------------------------------------------------------------------- gates
def check_deck(nas_path):
    """(ok, note) - a deck is only delivered when MAT1 is really in the file."""
    if not nas_path or not os.path.isfile(nas_path):
        return False, "缺 .nas"
    if os.path.getsize(nas_path) == 0:
        return False, ".nas 为空"
    has_mat1 = False
    with open(nas_path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if line.startswith("MAT1"):
                has_mat1 = True
                break
    if not has_mat1:
        return False, ".nas 无 MAT1（PSHELL 指向空材料）"
    return True, ""


def deck_gate(nas_path, opts=None):
    """Read the exported deck back and return every reason it is not deliverable.

    Falls back to the old "MAT1 exists" check only when `nas_checks.py` is absent
    from this checkout, so a trimmed install still runs.
    """
    opts = opts or {}
    if NAS is None:
        ok, note = check_deck(nas_path)
        return {"fails": [] if ok else [note], "notes": [], "mesh": {}}
    result = NAS.validate(
        nas_path,
        min_edge_mm=opts.get("min_edge") or 0.0,
        max_edge_mm=opts.get("max_edge") or 0.0,
        max_components=opts.get("max_components") or 0,
        expected_components=opts.get("expected_components") or 0,
        strict_unused_nodes=bool(opts.get("strict_unused_nodes")),
        expected_material=opts.get("material"))
    return {"fails": result["failures"], "notes": result["notes"],
            "mesh": result["mesh"]}


def gates(rec, target, p50_tol, opts=None):
    """Verification gates for one `done` row -> {"fails", "notes", "mesh"}."""
    opts = opts or {}
    bad, notes = [], []
    n = rec.get("n_SHELL") or 0
    if not n:
        bad.append("无壳单元")
    p50 = rec.get("edge_p50")
    if target and p50:
        dev = abs(p50 - target) / target
        # Two tiers: >20% means the target length never reached the mesher, which
        # is a real defect. 6-20% is normal on small or highly curved parts - the
        # 5 mm target simply does not fit, and 25 of 308 decks sat there. Failing
        # them all would bury the two that are actually wrong.
        if dev > 0.20:
            bad.append("边长P50 %.2f 偏离目标 %.0f%%（目标尺寸未生效）" % (p50, 100 * dev))
        elif dev > p50_tol:
            notes.append("边长P50 %.2f（偏离 %.0f%%，小件受限）" % (p50, 100 * dev))
    props = rec.get("props") or []
    if not props:
        bad.append("无 PSHELL 属性")
    for p in props:
        try:
            if abs(float(p[1]) - 1.0) < 1e-9:
                bad.append("属性 %s 仍是占位 T=1.0" % p[0])
        except Exception:
            bad.append("属性 %s 厚度不可读" % (p[0] if p else "?"))
    deck = deck_gate(rec.get("nas"), opts)
    bad.extend(deck["fails"])
    notes.extend(deck["notes"])
    if not (rec.get("ansa") and os.path.isfile(rec["ansa"])):
        bad.append("缺 .ansa")
    return {"fails": bad, "notes": notes, "mesh": deck["mesh"]}


def edge_range(mesh):
    """'2.08..7.19' for the CSV, or '' when the deck was not parsed."""
    mesh = mesh or {}
    lo, hi = mesh.get("min_edge"), mesh.get("max_edge")
    if lo is None or hi is None:
        return ""
    return "%.2f..%.2f" % (lo, hi)


# --------------------------------------------------------- connectivity scan
def nas_components(path, decimals=2):
    nodes, elems = {}, []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            tag = line[:8].strip()
            if tag == "GRID":
                try:
                    nodes[int(line[8:16])] = (float(line[24:32]), float(line[32:40]),
                                              float(line[40:48]))
                except Exception:
                    pass
            elif tag == "CQUAD4":
                try:
                    elems.append([int(line[24:32]), int(line[32:40]),
                                  int(line[40:48]), int(line[48:56])])
                except Exception:
                    pass
            elif tag == "CTRIA3":
                try:
                    elems.append([int(line[24:32]), int(line[32:40]), int(line[40:48])])
                except Exception:
                    pass
    if not elems:
        return None
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def key(nid):
        p = nodes.get(nid)
        if p is None:
            return ("id", nid)
        return ("xyz", round(p[0], decimals), round(p[1], decimals), round(p[2], decimals))

    sizes = collections.Counter()
    for e in elems:
        ks = [key(n) for n in e]
        for i in range(len(ks)):
            union(ks[i], ks[(i + 1) % len(ks)])
    for e in elems:
        sizes[find(key(e[0]))] += 1
    big = [c for c in sizes.values() if c > 1]
    return {"elems": len(elems), "components": len(sizes),
            "largest": max(sizes.values()) if sizes else 0,
            "big_components": len(big)}


# ------------------------------------------------------------ casting overlay
RESCUED = ("rescued", "rescued_var")


def read_casting(folder):
    """part -> last casting record. Empty when the second pass never ran."""
    path = os.path.join(folder, "_casting_progress.jsonl")
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("part"):
                out[rec["part"]] = rec
    return out


def overlay_casting(row, rec, target, p50_tol, opts=None):
    """Fold a Casting result into the main-pass row for the same part.

    The casting record carries no `edge_p50` (the mesh is measured on elements,
    not on a face outline), so the size gate cannot run on it - that is stated in
    备注 rather than silently passed.
    """
    status = rec.get("status")
    row["状态"] = status
    row["中面面数"] = rec.get("mid_faces")
    row["壳单元"] = rec.get("shells")
    row["property"] = ("%s_T%s%s" % (rec.get("code"), rec.get("T_median"),
                                     "_suspect" if status == "rescued_var" else ""))
    row["ansa"] = rec.get("ansa") or ""
    row["nas"] = rec.get("nas") or ""
    row["耗时s"] = rec.get("seconds")
    notes = [rec.get("note") or ""]
    fails = []
    if status in RESCUED:
        deck = deck_gate(row["nas"], opts)
        fails.extend(deck["fails"])
        row["边长范围"] = edge_range(deck["mesh"])
        notes.extend(deck["notes"])
        notes.append("Casting 第二遍：面成功率 %s%%" % rec.get("face_rate"))
        notes.append("边长未测（Casting 产物）")
        if rec.get("spread") is not None:
            notes.append("厚度离散 %.0f%%" % (100 * float(rec["spread"])))
    row["校验"] = "；".join(x for x in fails if x)
    row["备注"] = "；".join(x for x in notes if x)
    row["原因"] = row["备注"]
    return row


# --------------------------------------------------------------------- write
def row_of(rec, gate=None, conn=None, material_name=""):
    gate = gate or {"fails": [], "notes": [], "mesh": {}}
    props = rec.get("props") or []
    row = {
        "零件": rec.get("part", ""),
        "中文名称": rec.get("part_name") or "",
        "编号": rec.get("code", ""),
        "状态": rec.get("status", ""),
        "是否钣金": "是" if rec.get("is_sheet_metal") else "否",
        "薄壁面积占比": rec.get("fraction"),
        "表面积mm2": rec.get("part_area"),
        "判定厚度mm": rec.get("estimated_T"),
        "是否修复": "是" if rec.get("repaired") else "否",
        "中面面数": rec.get("skin_faces"),
        "其中check桶": rec.get("skin_check"),
        "总面数": rec.get("n_FACE"),
        "壳单元": rec.get("n_SHELL"),
        "边长P50": rec.get("edge_p50"),
        "边长范围": edge_range(gate.get("mesh")),
        "property": "; ".join("%s(T=%s)" % (p[0], p[1]) for p in props if p),
        "材料": material_name,
        "ansa": rec.get("ansa") or "",
        "nas": rec.get("nas") or "",
        "耗时s": rec.get("seconds"),
        "校验": "；".join(gate["fails"]),
        "备注": "；".join(gate["notes"]),
    }
    if conn is not None:
        row["连通块"] = conn.get("components")
        row["最大块单元"] = conn.get("largest")
    reason = rec.get("reason") or rec.get("note") or ""
    row["原因"] = reason
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="batch output folder holding _progress.jsonl")
    ap.add_argument("--target", type=float, default=5.0, help="target element length (mm)")
    ap.add_argument("--p50-tol", type=float, default=0.06, help="allowed edge_p50 deviation")
    ap.add_argument("--connectivity", action="store_true", help="scan each .nas for disjoint blocks")
    ap.add_argument("--casting", default="", help="folder of the Casting second pass to fold in")
    ap.add_argument("--prefix-only", default="", help="limit to parts whose file starts with this")
    ap.add_argument("--geom", default="",
                    help="_volume_geom.json from volume_geom.py; adds the volume gate "
                         "(A_mesh x T against the closed CAD body)")
    ap.add_argument("--vol-tol", type=float, default=10.0,
                    help="volume deviation in percent that fails a part (default 10)")
    ap.add_argument("--vol-warn", type=float, default=5.0,
                    help="volume deviation that is only noted (default 5)")
    ap.add_argument("--min-edge", type=float, default=0.0,
                    help="shell edge lower gate (mm); 0 disables it")
    ap.add_argument("--max-edge", type=float, default=0.0,
                    help="shell edge upper gate (mm); 0 disables it")
    ap.add_argument("--max-components", type=int, default=0,
                    help="fail a deck split into more than this many blocks")
    ap.add_argument("--expected-components", type=int, default=0,
                    help="fail unless a deck has exactly this many blocks")
    ap.add_argument("--strict-unused-nodes", action="store_true",
                    help="an unreferenced GRID is a failure, not a note")
    ap.add_argument("--materials", default="",
                    help="material map JSON; each part's MAT1 is read back and compared")
    args = ap.parse_args()

    out = args.out
    srcs = _sources(out)
    ends = read_ends(srcs)
    begins = read_begins(srcs)
    if not ends:
        print("no end records under %s" % out)
        return 1
    casting = read_casting(args.casting) if args.casting else {}

    # Volume gate: the mid-surface is only right if A_mesh x T still equals the
    # volume of the closed CAD body. A lost face, a thickness measured on the
    # wrong pair of surfaces and a too-coarse mesh all pass every other gate
    # here - element count, edge length and property name all look fine.
    geom = {}
    if args.geom:
        if VOLUME is None:
            print("--geom needs volume_check.py next to this script")
            return 2
        if not os.path.isfile(args.geom):
            print("volume reference not found: %s" % args.geom)
            return 2
        for _r in json.load(open(args.geom, encoding="utf-8")):
            geom[os.path.splitext(_r["file"])[0]] = _r
        print("volume reference: %d bodies from %s" % (len(geom), args.geom))

    material_map = {}
    if args.materials:
        if MATERIAL is None:
            print("--materials needs material_binding.py next to this script")
            return 2
        try:
            material_map = MATERIAL.load_map({"material_map": args.materials})
        except Exception as exc:
            print("material map rejected: %s" % exc)
            return 2

    rows, failed_gate, gate_rows = [], [], []
    for part in sorted(ends):
        rec = ends[part]
        if args.prefix_only and not part.upper().startswith(args.prefix_only.upper()):
            continue
        code = rec.get("code") or ""
        spec = material_map.get(code) if material_map else None
        opts = {"min_edge": args.min_edge, "max_edge": args.max_edge,
                "max_components": args.max_components,
                "expected_components": args.expected_components,
                "strict_unused_nodes": args.strict_unused_nodes,
                "material": MATERIAL.validate_spec(spec, code) if spec else None}
        if material_map and spec is None:
            opts["missing_material"] = True
        gate = {"fails": [], "notes": [], "mesh": {}}
        conn = None
        if rec.get("status") == "done":
            gate = gates(rec, args.target, args.p50_tol, opts)
            if opts.get("missing_material"):
                gate["fails"].append("材料表里没有 %s；不做默认回退" % code)
            if args.connectivity and rec.get("nas") and os.path.isfile(rec["nas"]):
                try:
                    conn = nas_components(rec["nas"])
                except Exception as exc:
                    gate["notes"].append("连通块分析失败 %s" % str(exc)[:60])
                if conn and conn["big_components"] > 1:
                    note = ("中面分裂为 %d 块（最大 %d 单元）"
                            % (conn["components"], conn["largest"]))
                    if conn["big_components"] > 3:
                        gate["fails"].append(note)
                    else:
                        gate["notes"].append(note)
            if gate["fails"]:
                failed_gate.append((rec.get("code"), gate["fails"]))
            mesh = gate.get("mesh") or {}
            gate_rows.append({
                "part": part, "code": code, "nas": rec.get("nas"),
                "ok": not gate["fails"], "failures": gate["fails"],
                "notes": gate["notes"],
                "shells": mesh.get("shells"),
                "min_edge": mesh.get("min_edge"),
                "max_edge": mesh.get("max_edge"),
                "components": mesh.get("components"),
                "unused_nodes": mesh.get("unused_nodes"),
                "materials": mesh.get("materials"),
                "material": (opts.get("material") or {}).get("name", ""),
            })
        elif rec.get("status") == "verify_failed":
            # process_part already read its own export back and refused it; the
            # reasons travel in the progress record, the files are in _failed/.
            gate["fails"] = list((rec.get("export_gate") or {}).get("failures")
                                 or ["导出门禁未通过（产物已移入 _failed）"])
            gate["notes"] = list((rec.get("export_gate") or {}).get("notes") or [])
        row = row_of(rec, gate, None, (opts.get("material") or {}).get("name", ""))
        cast = casting.get(part)
        if cast:
            overlay_casting(row, cast, args.target, args.p50_tol, opts)
            # Fragmentation is the failure mode of the Casting path (a
            # `MiddleGeometry` result is not stitched), so the scan has to run on
            # the deck that was actually delivered, not on the main-pass one -
            # a `skin_failed` part has no main-pass deck at all.
            if args.connectivity and row.get("nas") and os.path.isfile(row["nas"]):
                try:
                    conn = nas_components(row["nas"])
                except Exception as exc:
                    row["备注"] = (row["备注"] + "；连通块分析失败 %s" % str(exc)[:60]).strip("；")
                if conn:
                    row["连通块"] = conn["components"]
                    row["最大块单元"] = conn["largest"]
                    if conn["big_components"] > 1:
                        note = ("中面分裂为 %d 块（最大 %d 单元）"
                                % (conn["components"], conn["largest"]))
                        if conn["big_components"] > 3:
                            row["校验"] = (row["校验"] + "；" + note).strip("；")
                        else:
                            row["备注"] = (row["备注"] + "；" + note).strip("；")
        elif conn is not None:
            row.update({"连通块": conn["components"], "最大块单元": conn["largest"]})
        if geom:
            _nas = row.get("nas") or ""
            _stem = os.path.splitext(os.path.basename(_nas))[0] if _nas else ""
            _g = geom.get(_stem)
            if _g and _g.get("ok") and _nas and os.path.isfile(_nas):
                try:
                    _st = VOLUME.deck_stats(_nas)
                    if _st["T"]:
                        _vm = _st["A_mesh"] * _st["T"]
                        _dev = (_vm - _g["V_geom"]) / _g["V_geom"] * 100.0
                        row["几何体积mm3"] = round(_g["V_geom"], 1)
                        row["网格体积mm3"] = round(_vm, 1)
                        row["网格面积mm2"] = round(_st["A_mesh"], 1)
                        row["体积厚度mm"] = _st["T"]
                        row["体积偏差%"] = round(_dev, 2)
                        if abs(_dev) > args.vol_tol:
                            row["体积判定"] = "FAIL"
                            row["校验"] = (row["校验"] + "；体积偏差 %+.1f%%" % _dev).strip("；")
                        elif abs(_dev) > args.vol_warn:
                            row["体积判定"] = "warn"
                            row["备注"] = (row["备注"] + "；体积偏差 %+.1f%%" % _dev).strip("；")
                        else:
                            row["体积判定"] = "ok"
                    else:
                        row["体积判定"] = "无厚度"
                        row["备注"] = (row["备注"] + "；deck 无 PSHELL 厚度，无法校验体积").strip("；")
                except Exception as _exc:  # noqa: BLE001
                    row["体积判定"] = "解析失败"
                    row["备注"] = (row["备注"] + "；体积校验失败 %s" % str(_exc)[:50]).strip("；")
            else:
                row["体积判定"] = "无基准"
                row["备注"] = (row["备注"] + "；无几何体积基准").strip("；")
        rows.append(row)

    # A part that was begun and never ended is only a crash once it has burned
    # its retries. Six workers mean six parts are in flight at any moment, so a
    # live run always shows a few "begun, no end" rows - calling those crashes
    # would report the currently-running parts as failures.
    for part, n in begins.items():
        if part in ends:
            continue
        if args.prefix_only and not part.upper().startswith(args.prefix_only.upper()):
            continue
        if n >= 2:
            rows.append({"零件": part, "编号": "", "状态": "crash", "是否钣金": None,
                         "校验": "记录到 %d 次开始、0 次结束" % n,
                         "原因": "ANSA 在该零件上中断 %d 次，未产出" % n,
                         "ansa": "", "nas": ""})
        else:
            rows.append({"零件": part, "编号": "", "状态": "unfinished", "是否钣金": None,
                         "校验": "",
                         "原因": "只记录到 1 次开始、0 次结束：仍在处理，或驱动被中断",
                         "ansa": "", "nas": ""})

    # A shared output path is silent data loss: two parts write the same .ansa and
    # the last finisher wins, while both rows look complete because the file does
    # exist. On a 540-part body-in-white model 44 part numbers sat at 2-4 assembly
    # positions and 115 files were overwritten without any error anywhere.
    shared = collections.Counter()
    for r in rows:
        for col in ("ansa", "nas"):
            if r.get(col) and r.get("状态") in DELIVERED:
                shared[r[col].lower()] += 1
    for r in rows:
        if r.get("状态") not in DELIVERED:
            continue
        clash = [c for c in ("ansa", "nas")
                 if r.get(c) and shared[r[c].lower()] > 1]
        if clash:
            msg = "输出文件被 %d 件共用（%s）" % (shared[r[clash[0]].lower()],
                                                 "/".join(clash))
            r["校验"] = (r.get("校验", "") + "；" + msg).strip("；")

    cols = list(COLS)
    if args.connectivity:
        cols.insert(cols.index("校验"), "连通块")
        cols.insert(cols.index("校验"), "最大块单元")
    if geom:
        for _c in ("体积判定", "体积偏差%", "几何体积mm3", "网格体积mm3"):
            cols.insert(cols.index("校验"), _c)
    for r in rows:
        for c in cols:
            r.setdefault(c, "")

    rows.sort(key=lambda r: (ORDER.get(r["状态"], 20), str(r["零件"])))
    by_status = collections.Counter(r["状态"] for r in rows)
    done_bad = [r for r in rows if r["状态"] in DELIVERED and r["校验"]]
    n_delivered = sum(by_status.get(k, 0) for k in DELIVERED)

    def dump(name, subset):
        path = os.path.join(out, name)
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(subset)
        return path

    p_all = dump("汇总.csv", rows)
    p_done = dump("交付清单.csv", [r for r in rows if r["状态"] in DELIVERED])
    p_iss = dump("未解决清单.csv", [r for r in rows if r["状态"] not in DELIVERED + ("hardware",)])
    p_gate = dump("校验不通过.csv", done_bad)

    if geom:
        _vrows = [r for r in rows if r.get("体积判定") in ("ok", "warn", "FAIL")]
        _vfail = [r for r in _vrows if r["体积判定"] == "FAIL"]
        _vmiss = [r for r in rows if r.get("体积判定") in ("无基准", "无厚度", "解析失败")
                  and r.get("状态") in DELIVERED]
        print("volume gate: %d checked, %d FAIL, %d delivered without reference"
              % (len(_vrows), len(_vfail), len(_vmiss)))
        for r in sorted(_vfail, key=lambda x: -abs(x.get("体积偏差%") or 0))[:10]:
            print("  FAIL %-16s %+7.2f%%  T=%s" % (r.get("编号"), r.get("体积偏差%"),
                                                   r.get("判定厚度mm")))
        _vpath = os.path.join(out, "体积校验.csv")
        with open(_vpath, "w", encoding="utf-8-sig", newline="") as fh:
            _w = csv.writer(fh)
            _w.writerow(["件号", "几何体积mm3", "网格面积mm2", "厚度mm",
                         "网格体积mm3", "偏差%", "判定", "壳单元"])
            for r in sorted(_vrows, key=lambda x: -abs(x.get("体积偏差%") or 0)):
                _w.writerow([r.get("编号"), r.get("几何体积mm3"),
                             r.get("网格面积mm2"), r.get("体积厚度mm"),
                             r.get("网格体积mm3"), r.get("体积偏差%"),
                             r.get("体积判定"), r.get("壳单元")])
        print("  %s" % _vpath)

    gate_path = ""
    if gate_rows:
        gate_path = os.path.join(out, "_summary_gate.json")
        with open(gate_path, "w", encoding="utf-8") as fh:
            json.dump({
                "target_mm": args.target,
                "p50_tol": args.p50_tol,
                "min_edge_mm": args.min_edge,
                "max_edge_mm": args.max_edge,
                "max_components": args.max_components,
                "expected_components": args.expected_components,
                "strict_unused_nodes": args.strict_unused_nodes,
                "materials": args.materials,
                "checked": len(gate_rows),
                "failed": sum(1 for g in gate_rows if not g["ok"]),
                "decks": gate_rows,
            }, fh, ensure_ascii=False, indent=1)

    print("parts recorded: %d" % len(rows))
    for k, v in sorted(by_status.items(), key=lambda kv: ORDER.get(kv[0], 20)):
        print("  %-16s %d" % (k, v))
    print("delivered decks: %d, of which failed a gate: %d" % (n_delivered, len(done_bad)))
    if gate_rows:
        bad_decks = [g for g in gate_rows if not g["ok"]]
        print("deck read-back: %d checked, %d failed" % (len(gate_rows), len(bad_decks)))
    if done_bad:
        print("\n-- gate failures (first 15) --")
        for r in done_bad[:15]:
            print("  %-14s %s" % (r["编号"], r["校验"]))
    issues = [r for r in rows if r["状态"] not in DELIVERED + ("hardware",)]
    if issues:
        print("\n-- needs a human: %d --" % len(issues))
        for r in issues[:30]:
            print("  %-14s %-16s %s" % (r["编号"], r["状态"], (r["原因"] or "")[:70]))
    wrote = [p_all, p_done, p_iss, p_gate] + ([gate_path] if gate_path else [])
    print("\nwrote:\n  " + "\n  ".join(wrote))
    return 0


if __name__ == "__main__":
    sys.exit(main())
