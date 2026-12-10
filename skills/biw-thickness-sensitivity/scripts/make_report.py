#!/usr/bin/env python
"""把 sens_rank.csv 变成图表 + Markdown 摘要（可直接贴进报告）。

用法:
    python make_report.py sens_rank.csv [--meta sens_meta.json] --k0 10111 --mass 393.9 \
        --outdir out [--top 25]

`--meta` 是 parse_sens.py 顺手写的 sens_meta.json，里面已有 K0；给了它就不用再从
stdout 里手抄 K0（抄错单位/符号会让整篇报告的百分比全错）。
"""
import argparse, csv, json, os

KEY_TORS = "dK_Nmdeg_per_mm"
KEY_BEND = "dKB_N_per_mm"


def fnum(x, nd=2):
    return ("%%.%df" % nd) % x


def bar_chart(path, rows, key, title, w=900):
    INK, MUTED, LINE = "#1f2933", "#616e7c", "#e4e7eb"
    POS, NEG = "#1d4ed8", "#b91c1c"
    vmax = max(abs(r[key]) for r in rows) or 1
    pad_l, pad_r, pad_t, pad_b, bw = 210, 90, 62, 44, 26.0
    h = pad_t + pad_b + bw * len(rows)
    L = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (w, h, w, h),
         '<rect width="100%" height="100%" fill="#ffffff"/>',
         '<text x="24" y="30" font-family="Segoe UI,Arial" font-size="16" fill="%s" font-weight="600">%s</text>' % (INK, title),
         '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1"/>' % (pad_l, pad_t - 10, pad_l, h - pad_b + 4, INK)]
    scale = (w - pad_l - pad_r) / vmax
    for i, r in enumerate(rows):
        y = pad_t + i * bw
        v = r[key]
        ln = abs(v) * scale
        x = pad_l if v >= 0 else pad_l - ln          # 负值向左长，和"红=加厚变软"的图例一致
        L.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" opacity="0.88"/>'
                 % (x, y + bw * 0.18, max(ln, 1.0), bw * 0.62, POS if v >= 0 else NEG))
        L.append('<text x="%d" y="%.1f" font-family="Segoe UI,Arial" font-size="10.5" fill="%s" text-anchor="end">%s</text>'
                 % (pad_l - 8, y + bw * 0.66, INK, r["_label"]))
        L.append('<text x="%.1f" y="%.1f" font-family="Segoe UI,Arial" font-size="10" fill="%s">%+.1f</text>'
                 % (pad_l + ln + 5, y + bw * 0.66, MUTED, v))
    L.append('<text x="%d" y="%d" font-family="Segoe UI,Arial" font-size="10.5" fill="%s">红 = 加厚反而变软（模态工况常见）</text>'
             % (pad_l, h - 12, MUTED))
    L.append("</svg>")
    open(path, "w", encoding="utf-8").write("\n".join(L))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--k0", type=float, default=None)
    ap.add_argument("--mass", type=float, default=None)
    ap.add_argument("--meta", default=None, help="parse_sens.py 写的 sens_meta.json")
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--title", default="扭转刚度料厚灵敏度")
    a = ap.parse_args(argv)

    if a.meta and os.path.exists(a.meta):
        meta = json.load(open(a.meta, encoding="utf-8"))
        if a.k0 is None:
            a.k0 = meta.get("k0")
        if a.mass is None:
            a.mass = meta.get("mass_kg")

    rows = list(csv.DictReader(open(a.csv, encoding="utf-8-sig")))
    if not rows:
        raise SystemExit("空 CSV: %s" % a.csv)
    if KEY_TORS in rows[0]:
        key = KEY_TORS
    elif KEY_BEND in rows[0]:
        key = KEY_BEND
    else:
        raise SystemExit("CSV 里没有刚度列（%s / %s），只有：%s"
                         % (KEY_TORS, KEY_BEND, list(rows[0])))
    for r in rows:
        r[key] = float(r[key])
        r["_label"] = "PID %s (t=%s)" % (r["pid"], r["t"])
        if a.k0:
            r["pct10"] = r[key] * 0.1 * float(r["t"]) / a.k0 * 100.0
            dm = float(r.get("dM_kg_per_mm") or 0)
            r["eff"] = (r[key] / a.k0 * 100.0) / dm if dm else 0.0
    rows.sort(key=lambda r: -abs(r[key]))

    os.makedirs(a.outdir, exist_ok=True)
    svg = os.path.join(a.outdir, "sens_top.svg")
    unit = "（料厚 +1 mm 的刚度增量）" if key == KEY_TORS else "（料厚 +1 mm 的弯曲刚度增量）"
    bar_chart(svg, rows[:a.top], key, a.title + unit)

    md = ["# %s" % a.title, ""]
    if a.k0:
        md.append("- 基线刚度 K0 = **%.0f %s**%s"
                  % (a.k0, "N·m/deg" if key == KEY_TORS else "N/mm",
                     "；质量 %.1f kg" % a.mass if a.mass else ""))
    else:
        md.append("- 基线刚度 K0 未给出：只输出增量，不给百分比")
    md += ["", "![%s](%s)" % (a.title, os.path.basename(svg)), "",
           "| 排名 | PID | 原厚 mm | 灵敏度 | 每 +10 % 厚 | dM/dt kg/mm | 效率 %/kg |",
           "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows[:20], 1):
        md.append("| %d | %s | %s | **%+.1f** | %s | %s | %s |" % (
            i, r["pid"], r["t"], r[key],
            ("%+.3f %%" % r["pct10"]) if "pct10" in r else "-",
            fnum(float(r.get("dM_kg_per_mm") or 0), 4),
            fnum(r.get("eff", 0), 2)))
    if not any(float(r.get("dM_kg_per_mm") or 0) for r in rows):
        md += ["", "- **缺 dM 列**：`parse_sens.py` 请带 `--inspect <inspect.json>`"
                   "（`mass/t` 对 PSHELL 是精确值），否则效率与减重方案算不出来。"]
    if a.k0:
        n5, n20 = min(5, len(rows)), min(20, len(rows))
        top5 = sum(r.get("pct10", 0) for r in rows[:n5])
        top20 = sum(r.get("pct10", 0) for r in rows[:n20])
        line = "- Top %d 各 +10 %% 厚 → **%+.2f %%** 刚度" % (n5, top5)
        if n20 > n5:
            line += "；Top %d → **%+.2f %%**" % (n20, top20)
        md += ["", line]
        # 减重候选：只取"加厚有效但效率低"的件，别把负灵敏度（加厚变软）当成低效。
        # 件数少于 40 时不能"全选"——那等于把高灵敏度件也减薄，结论会自己打脸。
        cand = [r for r in rows
                if r[key] > 0 and float(r.get("dM_kg_per_mm") or 0) > 0]
        cand.sort(key=lambda r: r[key] / float(r["dM_kg_per_mm"]))
        # 件数太少时"低效件减重"没有统计意义（全部件都会被选进来），老实不说
        if len(cand) >= 5:
            effs = sorted(r[key] / float(r["dM_kg_per_mm"]) for r in cand)
            med = effs[len(effs) // 2]
            sel = [r for r in cand if r[key] / float(r["dM_kg_per_mm"]) <= med][:40]
            dm = sum(float(r.get("dM_kg_per_mm") or 0) * 0.1 * float(r["t"]) for r in sel)
            dk = sum(r[key] * 0.1 * float(r["t"]) for r in sel)
            mass_pct = ("（%.1f %% 质量）" % (dm / a.mass * 100)) if a.mass else ""
            md.append("- 最低效 %d 件（效率 ≤ 中位 %s %%/kg）各减 10 %%："
                      "减重 **%.1f kg%s**，刚度 %+.1f（%+.2f %% of K0）"
                      % (len(sel), fnum(med, 2), dm, mass_pct, -dk, -dk / a.k0 * 100))
    md += ["", "> 灵敏度单位：%s；dK/dT 为解析切线值（DSA），不是 +10 %% 的割线值。" % key]
    mdp = os.path.join(a.outdir, "sens_summary.md")
    open(mdp, "w", encoding="utf-8").write("\n".join(md))
    print("wrote", svg, "and", mdp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
