"""Offline tests for `split_step.py` classification - no ANSA, no licence.

What this pins down: joints must leave the sheet-metal pipeline. Before this,
`螺栓` and `衬套` both landed in `02_fastener`, and `胶` sat in the non-metal
word list, so an adhesive bead came out as `06_nonmetal` (or, unnamed, as
`sheet`). Each family now has its own folder and `01_sheet` is the only one
the mid-surface pipeline is allowed to read.

    python skills/ansa-midsurface-mesh/tests/test_split_classes.py
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "split_step.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + name)
    else:
        FAIL += 1
        print("  FAIL " + name + ("  " + str(detail) if detail else ""))


def load():
    spec = importlib.util.spec_from_file_location("split_step_cls", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ss = load()

    print("name_kind - joints are separated, not merged")
    cases = [
        ("螺栓M8x25", "bolt"),
        ("六角螺栓", "bolt"),
        ("BOLT_ASSY_01", "bolt"),
        ("橡胶衬套", "bushing"),
        ("导套-前悬", "bushing"),
        ("bushing_mount", "bushing"),
        ("结构胶条", "adhesive"),
        ("胶接连接参考源_A", "adhesive"),
        ("ADHESIVE_BEAD", "adhesive"),
        ("焊缝_左纵梁", "weld_seam"),
        ("焊点_尾门", "weld_spot"),
        ("螺母M6", "fastener"),
        ("垫圈", "fastener"),
        ("前风挡玻璃", "glass"),
        ("密封条", "nonmetal"),
        ("前门内板", ""),
        ("", ""),
    ]
    for name, want in cases:
        got = ss.name_kind(name)
        check("%-18s -> %-9s" % (name or "(empty)", want or "sheet-fallback"),
              got == want, "got %r" % got)

    print("\nordering: the specific word wins over the generic one")
    check("橡胶衬套 is a bushing, not rubber trim",
          ss.name_kind("橡胶衬套") == "bushing")
    check("结构胶 is adhesive, not a seal strip",
          ss.name_kind("结构胶") == "adhesive")
    check("密封条 stays non-metal (no 胶 in it)",
          ss.name_kind("密封条") == "nonmetal")

    print("\nname_class - solid names, weld-all beats everything")
    check("all weld names -> weld_seam",
          ss.name_class(["焊缝", "焊道"])[0] == "weld_seam")
    check("mixed names with a bolt -> bolt",
          ss.name_class(["10#板", "螺栓M8"])[0] == "bolt")
    check("adhesive solid name -> adhesive",
          ss.name_class(["胶接连接参考源_SHELL52"])[0] == "adhesive")
    check("no names -> no verdict", ss.name_class([])[0] is None)

    print("\nname_kind - volume-mesh candidates are separated too")
    for name, detail in (("前副车架铸件", "铸件"), ("铸造支架", "铸造"),
                         ("转向节锻件", "锻件"), ("CASTING_MOUNT", "casting"),
                         ("FORGING_ARM", "forging")):
        got = ss.name_kind(name)
        check("%-16s -> solid" % name, got == "solid", "got %r" % got)
    # `solid` alone must NOT fire: other CAD exports body names like SOLID_BODY
    check("SOLID_BODY is not a casting (generic word ignored)",
          ss.name_kind("SOLID_BODY") == "", ss.name_kind("SOLID_BODY"))

    print("\nCLASS_DIR - one folder per family, no collisions")
    want = {"sheet": "01_sheet", "fastener": "02_fastener",
            "weld_seam": "03_weld_seam", "weld_spot": "04_weld_spot",
            "glass": "05_glass", "nonmetal": "06_nonmetal",
            "adhesive": "07_adhesive", "bolt": "08_bolt",
            "bushing": "09_bushing", "unknown": "10_unknown",
            "solid": "11_solid"}
    check("mapping is exactly as documented", ss.CLASS_DIR == want, ss.CLASS_DIR)
    folders = list(ss.CLASS_DIR.values())
    check("no two classes share a folder", len(folders) == len(set(folders)))

    print("\nbackwards: 螺栓/衬套 must no longer be in the fastener word list")
    for word in ("螺栓", "螺钉", "衬套", "bushing", "bolt"):
        check("%s not in FASTENER_WORDS" % word,
              word not in ss.FASTENER_WORDS)
    check("胶 not in NONMETAL_NAME", "胶" not in ss.NONMETAL_NAME)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
