#!/usr/bin/env python
"""跑 OptiStruct，并在 <job>.0.sens 落地后可选提前终止（灵敏度只需迭代 0）。

用法:
    python run_optistruct.py <deck.fem> [--threads 14] [--solver-bat ...] [--stop-at-sens]
                             [--timeout-min 180] [--config config.json]

为什么要提前停：SOL 200 的 DSA 在迭代 0 就把 .0.sens 写盘，之后优化器继续迭代
（每轮数分钟~数十分钟）对本任务没有意义。8.6 M 自由度的 BIW：静力 ~15 min，
DSA ~50 min，提前停可省掉后半程。

求解器路径按「盘符 × 模板」现找（`OPTISTRUCT_BAT` 环境变量 > `--solver-bat` >
config 的 `solver_bat` > 自动发现）。不要在这里写死某台机器的盘符路径：换台机器就是
错的路径，而且照样能"跑起来"，然后 10 分钟后才发现找的是空目录。
"""
import argparse, glob, json, os, re, subprocess, sys, time

# <盘>:/<模板>/<年限>/hwsolvers/scripts/optistruct.bat
TEMPLATES = ("Altair", r"Program Files\Altair", r"Program Files (x86)\Altair",
             "Program Files\\Altair\\2020", "Altair\\2020")
_SCAN_LETTERS = "CDEFGHIJKLMNOPQRSTUVWXYZ"
_TAIL = 65536          # 只看 .out 末尾 64 KB，大模型的 .out 几十 MB，反复全读会拖慢轮询


def find_solver():
    """返回第一个存在的 optistruct.bat，找不到返回 None。"""
    for letter in _SCAN_LETTERS:
        for tpl in TEMPLATES:
            base = letter + ":" + "/" + tpl.replace("\\", "/")
            for pat in (base + "/*/hwsolvers/scripts/optistruct.bat",
                        base + "/hwsolvers/scripts/optistruct.bat"):
                hits = sorted(glob.glob(pat))
                if hits:
                    return hits[-1]
    return None


def sens_ready(path):
    if not os.path.exists(path) or os.path.getsize(path) < 100:
        return False
    with open(path, "rb") as fh:
        fh.seek(-1, os.SEEK_END)
        return fh.read(1) in (b"\n", b"\r")


SLK_NAME = re.compile(r'C;K"[A-Za-z0-9_]+ - [A-Z]+"')


def has_names(path):
    """`.slk` 里至少有一条 `C;K"NAME - TYPE"`：只有文件头不算写完。"""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    raw = open(path, encoding="latin-1", errors="replace").read()
    return bool(SLK_NAME.search(raw))


def from_this_run(path, t0, min_size=1):
    """文件存在、非空、且 mtime 不早于本次启动（防读到上一次的残留）。"""
    if not os.path.exists(path):
        return False, "missing"
    if os.path.getsize(path) < min_size:
        return False, "empty"
    if os.path.getmtime(path) < t0 - 2:
        return False, "stale (mtime 早于本次启动)"
    return True, "ok"


def cleanup_stale(wd, name):
    """删掉上一轮的 .out/.0.sens/.slk（返回删掉的文件名）。"""
    removed = []
    for ext in (".out", ".0.sens", ".slk"):
        p = os.path.join(wd, name + ext)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            os.remove(p)
            removed.append(os.path.basename(p))
    return removed


def wait_stable(paths, timeout=30.0):
    """等文件大小连续两次采样不变（taskkill 之后被截断的文件还没写完）。"""
    t_end = time.time() + timeout
    last = None
    while time.time() < t_end:
        sizes = [(os.path.getsize(p) if os.path.exists(p) else -1) for p in paths]
        if sizes == last:
            return True
        last = sizes
        time.sleep(3)
    return False


def tail_text(out_path):
    if not os.path.exists(out_path):
        return ""
    size = os.path.getsize(out_path)
    with open(out_path, "rb") as fh:
        if size > _TAIL:
            fh.seek(-_TAIL, os.SEEK_END)
        return fh.read().decode("utf-8", "replace")


def tail_marker(out_path, keys):
    txt = tail_text(out_path)
    hit = [k for k in keys if k in txt]
    return hit[-1] if hit else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--threads", type=int, default=None)
    ap.add_argument("--solver-bat", default=None)
    ap.add_argument("--config", default=None, help="从 config.json 读 solver_bat / threads 默认值")
    ap.add_argument("--stop-at-sens", action="store_true")
    ap.add_argument("--timeout-min", type=float, default=180.0)
    a = ap.parse_args(argv)

    cfg = {}
    if a.config:
        cfg = json.load(open(a.config, encoding="utf-8"))
    a.threads = a.threads or cfg.get("threads", 14)
    a.solver_bat = (os.environ.get("OPTISTRUCT_BAT") or a.solver_bat
                    or cfg.get("solver_bat") or find_solver())
    if not a.solver_bat:
        print("找不到 optistruct.bat。给 --solver-bat、config 的 solver_bat，或设 OPTISTRUCT_BAT")
        print("（自动发现只扫「盘符 × Altair/<年限>/hwsolvers/scripts」这类标准安装路径）")
        return 2
    if not os.path.exists(a.solver_bat):
        print("optistruct.bat 不存在: %s" % a.solver_bat)
        return 2

    deck = os.path.abspath(a.deck)
    wd = os.path.dirname(deck)
    name = os.path.splitext(os.path.basename(deck))[0]
    out = os.path.join(wd, name + ".out")
    sens = os.path.join(wd, name + ".0.sens")
    slk = os.path.join(wd, name + ".slk")

    # 三种旧产物都要清：只删 .out/.sens 时，上一轮的 .slk 会让 parse_sens 读到
    # **上一次的响应名**——比读不到更危险，排序会对着错的名字做。
    cleanup_stale(wd, name)

    cmd = ["cmd", "/c", a.solver_bat, os.path.basename(deck), "-nt", str(a.threads)]
    t0 = time.time()
    print("run:", " ".join(cmd), " in", wd, flush=True)
    p = subprocess.Popen(cmd, cwd=wd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    last = None
    stopped_early = False
    while True:
        time.sleep(10)
        el = (time.time() - t0) / 60.0
        mk = tail_marker(out, ["BEGINNING ANALYSIS SOLUTION", "ITERATION   0",
                               "ITERATION   1", "ANALYSIS COMPLETED", "PROGRAM STOPPED"])
        if mk != last:
            print("  [%5.1f min] %s" % (el, mk), flush=True)
            last = mk
        if a.stop_at_sens and sens_ready(sens) and has_names(slk):
            print("  [%5.1f min] %s 已写出 → 终止求解" % (el, os.path.basename(sens)), flush=True)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stopped_early = True
            break
        if p.poll() is not None:
            break
        if el > a.timeout_min:
            print("  timeout %.0f min → 终止" % a.timeout_min, flush=True)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stopped_early = True
            break

    el = (time.time() - t0) / 60.0
    if stopped_early:
        wait_stable([out, sens, slk])

    checks = {"out": from_this_run(out, t0, 1),
              "sens": from_this_run(sens, t0, 1),
              "slk": from_this_run(slk, t0, 1)}
    if checks["slk"][0] and not has_names(slk):
        checks["slk"] = (False, "没有响应名（只写了文件头）")
    bad = {k: v for k, v in checks.items() if not v[0]}

    print("\n完成：%s  用时 %.1f min  %s  deck=%s"
          % ("是" if not bad else "否", el,
             "(提前终止，已拿到 .0.sens)" if stopped_early else "",
             os.path.basename(deck)))
    if bad:
        for k, (ok, why) in checks.items():
            print("  %-4s %-8s %s" % (k, "OK" if ok else "BAD", why))
        print("  三种产物必须都是**本次**写的：.out 给基准刚度、.slk 给响应名、"
              "`.0.sens` 给灵敏度。缺一个就不要跑 parse_sens。")
        if stopped_early:
            print("  （提前终止时被杀进程可能截断 .out/.slk；去掉 --stop-at-sens 重跑一次最稳）")
        print("最后标记: %s" % tail_marker(out, ["ERROR", "PROGRAM STOPPED"]))
        errs = [ln.strip() for ln in tail_text(out).splitlines() if "ERROR" in ln]
        for ln in errs[:5]:
            print("  " + ln)
        return 1
    print("  产物均来自本次运行：.out / .slk / .0.sens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
