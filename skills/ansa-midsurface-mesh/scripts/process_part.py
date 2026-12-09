"""One part, start to finish: classify -> repair -> Skin -> name -> mesh -> save.

    PARAMS = {
        "catpart":  r"<project>/B####_A##########.CATPart",
        "engine":   "mesh",              # "mesh" | "batchmesh" | "none"
        "mpar":     r"<project>/5MM.ansa_mpar",
        "qual":     r"<project>/5MM.ansa_qual",
        "repair":   "auto",              # "auto" | "always" | "never"
        "max_thickness": 6.0,
        "max_sheet_thickness": 4.0,      # a wall thicker than this is not sheet
        "hardware_area": 4000.0,         # below this, a shellable-looking part is a bolt
        "name_rules": True,              # read the CATIA Nomenclature before measuring
        "standard_code_pattern": r"S\\d{6}$",   # part-number block that means "standard part"
        "save":     r"<out>/A##########.ansa",
    }
    exec(open(r"<skill>/scripts/process_part.py", encoding="utf-8").read(), globals())
    RESULT

Naming
------
The part code is taken from the file name: `B####_A##########.CATPart` ->
`A##########` (drop everything before the first underscore). The original solid
geometry keeps the code plus `_origin`; the middle-surface property becomes
`<code>_T<gauge>` where the gauge is the measured wall in 0.01 mm, rounded half
up: 1.702 -> 170, 1.709 -> 171, 1.720 -> 172, 2.657 -> 266.

Classification
--------------
`base.DetectSolidDescription(estimate_thickness=True)` returns a list whose first
element is `{thickness: area_fraction}`. A dominant entry above
`sheet_metal_fraction` means the faces form a thin-walled body and the same call
already gives the gauge, so the verdict and the thickness come from one call.
`estimate_thickness` and `return_percentage` are mutually exclusive - passing both
raises.

Hardware
--------
A body-in-white folder is full of bolts, nuts and clips. They answer the thickness estimate
like a panel but have no pair of offsettable surfaces, so Skin cannot work on them
at any parameter setting. Two signals identify them, in this order:

1. **Name and part number.** The CATPart carries a Chinese Nomenclature (see
   `read_nomenclature`), and the part-number block does the rest. On 553 parts
   the S-code block held 118 parts and every one of them was a standard part;
   the names agree (`六角法兰焊接螺母`, `焊接螺柱`, `车身堵塞`). This gate runs
   before classification, so a bolt never pays for DetectSolidDescription or
   three Skin attempts. It also catches what size cannot: a threaded bushing
   measures 11 636 mm2 and reads as a panel by area alone.
2. **Surface area**, as the fallback for everything unnamed. On the same body
   every standard part measured 360-3 412 mm2 while the smallest real panel was
   4 739 mm2, hence `hardware_area` (default 4 000 mm2). Applied twice - when the
   classifier rejects a part, and after Skin returns nothing - so `part_area`
   reaches the log either way.

The name is not a verdict for structure: 托架 and 板 cover both 1 mm stampings
and thick castings, which is why sheet metal is still decided by geometry. When
the two signals disagree the row keeps its status and the note says
"临界：名称非标准件，建议复核" instead of quietly picking a side.
"""

import io
import json
import math
import os
import re
import statistics
import tempfile

try:
    base  # noqa: F821 - injected when run through the MCP server
except NameError:  # pragma: no cover
    from ansa import base, constants, mesh, session, utils, batchmesh

CHECK_OPTS = ["UNCHECKED FACES", "COLLAPSED CONS", "TRIPLE CONS",
              "NEEDLE FACES", "OVERLAPS", "CRACKS"]
CODE_RE = re.compile(r"([A-Za-z]\d{7,10})")


def part_code(path, override=None):
    """Part number from either naming convention, instance suffix preserved.

    Two layouts are in use across the projects this skill serves:

        B####_A##########        -> A##########    (BIW: prefix first)
        R###_A##########_WELD    -> A##########    (drop the trailing marker)
        A##########_BKDN02       -> A##########_BKDN02  (suspension: part first)

    Splitting on "_" and taking token 1 handles the first two and silently
    destroys the third - `A0070800050_BKDN02` became `BKDN02`, dropping the part
    number, and two instances of the same sub-assembly collided on one output
    name. So: if the SECOND token looks like a part number, the file follows the
    BIW layout and that token is the code; if the FIRST token does, the part
    number leads and the whole stem is kept, because the trailing `_BKDN02` (and
    any `__NN` install suffix) is what distinguishes one instance from another.
    """
    if override:
        return str(override)
    stem = os.path.splitext(os.path.basename(path))[0]
    parts = stem.split("_")
    if len(parts) > 1 and parts[1]:
        if re.match(r"^[A-Z]\d{3}[A-Z]?\d{4,}$", parts[1]):
            return parts[1]
        if re.match(r"^[A-Z]\d{3}[A-Z]?\d{4,}", parts[0]):
            return stem
        return parts[1]
    return stem


def gauge_tag(t):
    """1.702 -> '170' (0.01 mm, half up)"""
    return str(int(math.floor(float(t) * 100.0 + 0.5)))


def classify(deck, faces, fraction=0.5, max_T=4.0):
    """Sheet-metal verdict + estimated wall from one DetectSolidDescription call.

    Area fraction alone is not enough: a 7.45 mm weld gun body reports 100% of
    its area at one thickness and looks like a perfect panel. A wall thicker than
    `max_T` is not sheet metal whatever the fraction says.
    """
    try:
        r = base.DetectSolidDescription(
            faces=faces, thickness=0.0, return_percentage=False,
            estimate_thickness=True, separate_connectivity=True,
            separate_connectivity_stop_at_pid_bound=False,
            fix_unchecked_faces=False, estimate_thickness_num_decimals=3)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:240]}
    table = {}
    if isinstance(r, list) and r and isinstance(r[0], dict):
        table = {float(k): float(v) for k, v in r[0].items()}
    elif isinstance(r, dict):
        table = {float(k): float(v) for k, v in r.items()}
    if not table:
        return {"ok": False, "error": "unexpected return: %r" % (r,)}
    t_best = max(table, key=table.get)
    frac = table[t_best]
    top = sorted(((round(k, 3), round(v, 4)) for k, v in table.items()),
                 key=lambda kv: -kv[1])[:5]
    if t_best <= 0:
        # DetectSolidDescription returns a negative sentinel when it cannot find a
        # consistent offset pair (open body, mixed wall, failed estimate). That is
        # "unknown", not "thick" - calling it not-sheet-metal silently drops a real
        # panel. Carry on and let Skin decide; it measures the gauge itself.
        return {"ok": True, "is_sheet_metal": True, "estimated_T": None,
                "thickness_estimated": False, "fraction": round(frac, 4),
                "max_sheet_thickness": max_T,
                "reason": "厚度估计失败（返回 %s），按薄壁件继续尝试抽中面" % t_best,
                "table_top": top}
    thin = t_best <= max_T
    thick_enough = frac >= fraction
    reason = None
    if not thick_enough:
        reason = ("主导厚度 %.3f mm 只覆盖 %.1f%% 的面积，低于 %.0f%% 的薄壁阈值"
                  % (t_best, 100 * frac, 100 * fraction))
    elif not thin:
        reason = ("主导厚度 %.3f mm 超过钣金上限 %.1f mm，判为非钣金"
                  % (t_best, max_T))
    return {"ok": True, "is_sheet_metal": bool(thin and thick_enough),
            "estimated_T": round(t_best, 3), "fraction": round(frac, 4),
            "thickness_estimated": True,
            "max_sheet_thickness": max_T, "reason": reason,
            "table_top": top}


def pids_of(deck, faces):
    out = set()
    for f in faces:
        try:
            out.add(int(base.GetEntityCardValues(deck, f, ["PID"]).get("PID")))
        except Exception:
            pass
    return out


def solid_area(deck, part):
    """Total surface area of the solid in mm2, 0.0 when ANSA will not say.

    This is the one measurement that separates a standard part from a real
    panel: a bolt answers the thickness estimate exactly like a bracket and only
    its size gives it away. Read through one helper so the pre-screen and the
    post-Skin fallback cannot disagree about what they measured.
    """
    try:
        return float(base.GetEntityCardValues(deck, part, ["AREA"]).get("AREA") or 0.0)
    except Exception:
        return 0.0


NOMEN_KEY = b"_Nomenclature"

NAME_RULES = (
    ("fastener", ("螺母", "螺栓", "螺柱", "垫圈", "螺钉", "铆钉", "卡扣")),
    ("bushing", ("衬套", "导套", "螺套")),
    ("plug", ("堵塞", "堵盖")),
    ("glass", ("玻璃",)),
    ("nonmetal", ("塑料", "泡沫", "NVH", "绝缘", "贴条", "密封", "橡胶")),
)
STRUCT_HINTS = ("立柱", "托架", "板", "梁", "柱")
STD_KINDS = ("fastener", "bushing", "plug")


def read_nomenclature(path):
    """The Chinese Nomenclature, read straight out of the CATPart binary.

    A V5 CFV2 part stores it as the literal key `_Nomenclature`, one length
    byte, then that many bytes of UTF-8 - the trailing CR is counted in, so it
    has to be stripped. Worth reading the file rather than asking ANSA: the
    imported part name is only the file stem, which carries no meaning.

    553 parts checked, 553 exact matches against the delivery index.
    """
    try:
        with open(path, "rb") as fh:
            blob = fh.read()
    except Exception:
        return ""
    i = blob.find(NOMEN_KEY)
    if i < 0:
        return ""
    j = i + len(NOMEN_KEY)
    if j >= len(blob):
        return ""
    raw = blob[j + 1:j + 1 + blob[j]]
    return raw.decode("utf-8", "ignore").strip("\r\n\x00 ")


def name_kind(name):
    """Coarse class from the Nomenclature, '' when nothing matches.

    This does not decide sheet metal: 托架 and 板 appear 174 and 196 times and
    cover both 1 mm stampings and thick castings. It is reliable only for the
    part families that have a name of their own.
    """
    n = name or ""
    for kind, words in NAME_RULES:
        if not any(w in n for w in words):
            continue
        if kind == "glass" and any(w in n for w in STRUCT_HINTS):
            continue                      # 后三角窗玻璃立柱 is a pillar
        return kind
    return ""


def standard_part(code, name, params):
    """(kind, why) when this part is a standard part, else (None, None).

    Standard parts are named, not measured. `A007S######` sorts into the S
    block of the part-number range, and the name says 六角法兰焊接螺母. On 553
    real parts both signals agreed with the area rule on every one of the 118
    S-code parts, and the name catches what area alone misses: a 11 636 mm2
    threaded bushing reads as a panel by size.
    """
    if not params.get("name_rules", True):
        return None, None
    pat = str(params.get("standard_code_pattern", r"S\d{6}$"))
    if code and re.search(pat, code):
        return "code", "件号 %s 属标准件号段" % code
    kind = name_kind(name)
    if kind in STD_KINDS:
        return kind, "中文名称「%s」" % name
    return None, None


def borderline(area, hw_area, name, cl=None):
    """True when an area-based `hardware` label deserves a second look.

    Two shapes of doubt. The area sits within a quarter of the threshold, or the
    wall estimate found a thin wall over a good part of the faces: a 1 924 mm2
    stamping reads as a bolt by size, but 2.6 mm over 34% of its faces says panel.
    The label still gets written - the note just has to say so.
    """
    if not area or not hw_area or name_kind(name) in STD_KINDS:
        return False
    if 0.75 * hw_area <= area <= 1.25 * hw_area:
        return True
    if not cl:
        return False
    t, frac = cl.get("estimated_T"), cl.get("fraction") or 0.0
    return bool(t) and t <= float(cl.get("max_sheet_thickness") or 4.0) and frac >= 0.25


def rename_prop(deck, pid, name):
    try:
        pr = base.GetEntity(deck, "PSHELL", int(pid))
        if pr is None:
            return False
        base.SetEntityCardValues(deck, pr, {"Name": name})
        return True
    except Exception:
        return False


# --------------------------------------------------------------- new helpers
# `process_part.py` is executed with `exec(open(...).read(), globals())`, so
# `__file__` may or may not exist and `sys.path` does not contain this folder.
# Siblings are loaded by absolute path, with three ways to find them.
_MODULE_CACHE = {}


def scripts_dir(params=None):
    """Folder holding the sibling scripts.

    Called from inside ANSA the module is exec'd from a string, so `__file__` is
    usually absent. Four sources, in order: an explicit `scripts_dir` param (the
    batch drivers pass it), the environment, the module path, and a walk up from
    the working directory that looks for `skills/ansa-midsurface-mesh/scripts`.
    """
    candidates = [(params or {}).get("scripts_dir"),
                  os.environ.get("ANSA_MIDSURF_SCRIPTS")]
    try:
        candidates.append(os.path.dirname(os.path.abspath(__file__)))
    except NameError:
        pass
    here = os.path.abspath(os.getcwd())
    while True:
        candidates.append(os.path.join(here, "skills", "ansa-midsurface-mesh", "scripts"))
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    candidates.append(os.path.join(
        os.path.expanduser("~"), ".workbuddy", "skills",
        "ansa-midsurface-mesh", "scripts"))
    for folder in candidates:
        if folder and os.path.isfile(os.path.join(folder, "nas_checks.py")):
            return folder
    return ""


def sibling(name, params=None):
    """Load `scripts/<name>.py`; None when the skill folder cannot be found."""
    if name in _MODULE_CACHE:
        return _MODULE_CACHE[name]
    folder = scripts_dir(params)
    if not folder:
        return None
    import importlib.util
    path = os.path.join(folder, name + ".py")
    spec = importlib.util.spec_from_file_location("ansa_" + name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _MODULE_CACHE[name] = module
    return module


def save_model(path, log, params, key="saved"):
    """Save through a staging name, publish only when the file is complete."""
    if not path:
        return None
    delivery = sibling("delivery_io", params)
    if delivery is None:                      # skill folder not found: old path
        base.SaveAs(path)
        log[key] = path
        return path
    staged = delivery.staging_path(path)
    try:
        base.SaveAs(staged)
        delivery.publish(staged, path)
    except Exception as exc:
        delivery.preserve([staged], os.path.dirname(path) or ".",
                          "save failed: %s" % str(exc)[:80])
        raise
    log[key] = path
    log[key + "_size"] = os.path.getsize(path)
    return path


def measure(deck):
    shells = base.CollectEntities(deck, None, "SHELL")
    grids = base.CollectEntities(deck, None, "GRID")
    coords = {}
    for g in grids:
        try:
            v = base.GetEntityCardValues(deck, g, ["X1", "X2", "X3"])
            coords[g._id] = (float(v["X1"]), float(v["X2"]), float(v["X3"]))
        except Exception:
            pass
    edges = []
    for s in shells:
        try:
            pts = [coords[n._id] for n in
                   base.CollectEntities(deck, s, "GRID") if n._id in coords]
        except Exception:
            continue
        for i in range(len(pts)):
            edges.append(math.dist(pts[i], pts[(i + 1) % len(pts)]))
    edges.sort()
    pid_n = {}
    for s in shells:
        try:
            pid = int(base.GetEntityCardValues(deck, s, ["PID"]).get("PID"))
            pid_n[pid] = pid_n.get(pid, 0) + 1
        except Exception:
            pass
    props = []
    for pr in base.CollectEntities(deck, None, "__PROPERTIES__"):
        try:
            if pr.ansa_type(deck) != "PSHELL":
                continue
        except Exception:
            continue
        pid = int(pr._id)
        if pid in pid_n:
            props.append({"pid": pid, "name": pr._name, "n_shells": pid_n[pid],
                          "T": str(base.GetEntityCardValues(deck, pr, ["T"]).get("T"))})
    return {"n_FACE": len(base.CollectEntities(deck, None, "FACE")),
            "n_SHELL": len(shells), "n_GRID": len(grids),
            "edge_p50": round(edges[len(edges) // 2], 3) if edges else None,
            "edge_min": round(edges[0], 3) if edges else None,
            "edge_max": round(edges[-1], 3) if edges else None,
            "n_edge_lt2mm": sum(1 for e in edges if e < 2.0),
            "props": props,
            "placeholder_gauge": [p for p in props
                                  if abs(float(p["T"]) - 1.0) < 1e-9]}


def mpar_with_target(mpar, target):
    """A copy of `mpar` whose target_element_length is `target` (mm).

    ANSA ships `target_element_length = average`, so a project mpar alone does
    not fix the element size - the usual way to set it is to open the file and
    edit the line, which is exactly the step people skip.
    `mesh.SetMeshParamTargetLength` is not a shortcut: it takes an ANSA defaults
    *label*, not a number, and answers "Invalid label given" for every numeric
    string. So rewrite that one line in a temp copy instead.
    """
    if not (mpar and os.path.isfile(mpar) and target):
        return mpar
    with io.open(mpar, encoding="utf-8", errors="ignore") as fh:
        txt = fh.read()
    new, n = re.subn(r"(?m)^(\s*target_element_length\s*=\s*).*$",
                     lambda m: m.group(1) + str(target), txt)
    if not n:
        return mpar
    out = os.path.join(tempfile.gettempdir(),
                       "mpar_%s.ansa_mpar" % str(target).replace(".", "_"))
    with io.open(out, "w", encoding="utf-8") as fh:
        fh.write(new)
    return out


def run(params):
    cat = params.get("catpart") or params.get("source")
    if not cat or not os.path.isfile(cat):
        return {"ok": False, "error": "catpart not found: %s" % cat}
    code = part_code(cat, params.get("code"))
    engine = str(params.get("engine", "mesh")).lower()
    repair = str(params.get("repair", "auto")).lower()
    maxt = float(params.get("max_thickness", 6.0))
    mpar, qual = params.get("mpar"), params.get("qual")
    mpar = mpar_with_target(mpar, params.get("target_length"))
    change = str(params.get("change_option", "macro perimeters"))
    save = params.get("save")

    log = {"part": os.path.basename(cat), "code": code, "engine": engine,
           "repair": repair, "ok": False}

    session.New("discard")
    base.Open(cat)
    base.RedrawAll()
    deck = base.CurrentDeck()
    for p in base.CollectEntities(deck, None, "ANSAPART"):
        if not base.CollectEntities(deck, p, "FACE") and \
           not base.CollectEntities(deck, p, "SHELL"):
            base.DeleteEntity(p)
    solid_parts = [p for p in base.CollectEntities(deck, None, "ANSAPART")
                   if base.CollectEntities(deck, p, "FACE")]
    if not solid_parts:
        return {"ok": False, "error": "no geometry imported", "log": log}
    solid_part = solid_parts[0]
    solid_faces = base.CollectEntities(deck, solid_part, "FACE")

    # ------------------------------------------- 0. name / part-number gate
    # Cheaper and surer than measuring: a bolt does not need DetectSolidDescription
    # or three Skin attempts to be recognised, it needs its name read.
    log["part_name"] = read_nomenclature(cat)
    log["name_kind"] = name_kind(log["part_name"])
    std_kind, std_why = standard_part(code, log["part_name"], params)
    if std_kind and not params.get("force"):
        area = solid_area(deck, solid_part)
        log["part_area"] = round(area, 1)
        log["std_part"] = std_kind
        log["status"] = "hardware"
        log["note"] = ("标准件：%s，表面积 %.0f mm²，不抽中面" % (std_why, area)
                       if area else "标准件：%s，不抽中面" % std_why)
        save_model(save, log, params)
        return log

    # ---------------------------------------------------------- 1. classify
    log["classify"] = classify(deck, solid_faces,
                               float(params.get("sheet_metal_fraction", 0.5)),
                               float(params.get("max_sheet_thickness", 4.0)))
    if not log["classify"].get("ok"):
        return {"ok": False, "error": "classification failed", "log": log}
    hw_area = float(params.get("hardware_area", 4000.0))
    if not log["classify"]["is_sheet_metal"] and not params.get("force"):
        # A rejected part is either a real solid or a standard part. Both are
        # legitimately not shellable, but they do not belong on the same list:
        # the solid needs a human, the bolt needs nobody. Size decides.
        area = solid_area(deck, solid_part)
        log["part_area"] = round(area, 1)
        log["hardware_area"] = hw_area
        if area and area < hw_area:
            log["status"] = "hardware"
            note = ("标准件/紧固件：表面积 %.0f mm²，非薄壁钣金，不适用抽中面" % area)
            if borderline(area, hw_area, log.get("part_name"), log.get("classify")):
                note += "（临界：名称非标准件，建议复核）"
            log["note"] = note
        else:
            log["status"] = "not_sheet_metal"
            log["note"] = (log["classify"].get("reason")
                           or "dominant wall fraction below threshold")
        save_model(save, log, params)
        return log

    # ------------------------------------------------------------ 2. repair
    origin_pids = pids_of(deck, solid_faces)

    def geometry_checkfix(max_rounds=3):
        """Check and fix with the v24 API.

        `base.CheckAndFixGeometry` was deprecated in 24.0 and only knows nine
        options; it has no `Problematic Surfaces` and no `Needle Areas`. The
        replacement, `base.checks.general.Geometry()`, defaults to exactly the
        set of checks the ANSA Geometry panel ships with: problematic surfs,
        unchecked faces, collapsed cons, triple cons, needle faces, overlap
        faces, needle areas, cracks - and `single_cons`/`sharp_edges` off.

        `try_fix()` returns nothing even when it repairs something, so the loop
        watches the FACE count instead: keep fixing until a round changes
        nothing (or the report comes back empty).
        """
        steps = []
        for i in range(int(max_rounds)):
            try:
                res = base.checks.general.Geometry().execute()
            except Exception as exc:                      # pre-24 release
                steps.append({"round": i + 1, "error": str(exc)[:120]})
                return steps, False
            n = len(res) if res is not None else 0
            before = len(base.CollectEntities(deck, None, "FACE"))
            for r in (res or []):
                try:
                    r.try_fix()
                except Exception:
                    pass
            base.RedrawAll()
            after = len(base.CollectEntities(deck, None, "FACE"))
            steps.append({"round": i + 1, "reports": n, "faces": [before, after]})
            if n == 0 or after == before:
                break
        return steps, True

    def geometry_checkfix_legacy():
        """Fallback for releases without `base.checks`."""
        try:
            base.CheckAndFixGeometry(input=solid_part, options=CHECK_OPTS,
                                     fix_options=[1] * len(CHECK_OPTS),
                                     return_one_matrix_for_every_error=False,
                                     remaining_errors=True)
            return True
        except Exception as exc:
            log["repair_err"] = str(exc)[:200]
            return False

    def skin():
        """Skin the solid -> (faces_skinned, faces_check, new_parts, ret).

        `base.Skin` reports three buckets: `skinned`, `check`, `failed`. A group
        in `check` has a real middle surface, ANSA only wants it eyeballed -
        counting `skinned` alone writes off perfectly good parts. Every call also
        leaves new parts behind (one per group), so a retry must drop the previous
        attempt's parts or the mesh ends up on three stacked surfaces.
        """
        before = {p._id for p in base.CollectEntities(deck, None, "ANSAPART")}
        ret = base.Skin(apply_thickness=True, new_pid=True, offset_type=2,
                        ok_to_offset=True, max_thickness=maxt, delete=False,
                        entities=base.CollectEntities(deck, solid_part, "FACE"),
                        treat_chamfers=True, new_part=True,
                        fail_on_all_errors=False)
        n_ok = n_chk = 0
        if isinstance(ret, dict):
            for g in (ret.get("skinned") or []):
                n_ok += len(g.get("skin") or [])
            for g in (ret.get("check") or []):
                n_chk += len(g.get("skin") or [])
        new_parts = [p for p in base.CollectEntities(deck, None, "ANSAPART")
                     if p._id not in before]
        return n_ok, n_chk, new_parts, ret

    def drop_parts(parts):
        for p in parts:
            try:
                base.DeleteEntity(p)
            except Exception:
                pass

    n_ok, n_chk, new_parts, ret = skin()
    n_skin = n_ok + n_chk
    log["skin"] = {"faces": n_skin, "skinned": n_ok, "check": n_chk,
                   "repaired": False}
    log["repair_steps"] = []
    if n_skin == 0:
        drop_parts(new_parts)

    if n_skin == 0 and repair in ("auto", "always"):
        steps, modern = geometry_checkfix()
        log["repair_steps"].append("geometry_checkfix" if modern else "checkfix_legacy")
        log["geometry_fix"] = steps
        if not modern:
            geometry_checkfix_legacy()
        n_ok, n_chk, new_parts, ret = skin()
        n_skin = n_ok + n_chk
        log["skin"] = {"faces": n_skin, "skinned": n_ok, "check": n_chk,
                       "repaired": True,
                       "faces_after_repair": len(
                           base.CollectEntities(deck, None, "FACE"))}
        if n_skin == 0:
            drop_parts(new_parts)

    if n_skin == 0 and repair in ("auto", "always"):
        # second attempt: rebuild topology. Do not run this after a successful
        # checkfix (it undoes it), only as a fallback.
        try:
            base.RebuildTopology(entities=[solid_part],
                                 paste_diff_parts=False,
                                 paste_diff_pids=True)
            log["repair_steps"].append("rebuild")
        except Exception as exc:
            log["rebuild_err"] = str(exc)[:200]
        n_ok, n_chk, new_parts, ret = skin()
        n_skin = n_ok + n_chk
        log["skin"] = {"faces": n_skin, "skinned": n_ok, "check": n_chk,
                       "repaired": True,
                       "faces_after_rebuild": len(
                           base.CollectEntities(deck, None, "FACE"))}
        if n_skin == 0:
            drop_parts(new_parts)

    if n_skin == 0:
        # A body-in-white folder is full of bolts, nuts and clips. They look thin-walled to
        # the thickness estimate but have no pair of offsettable surfaces, so Skin
        # cannot work on them whatever the parameters. Their giveaway is size: on a
        # 553-part body, every standard part measured 360-3 412 mm2 while the
        # smallest real panel was 4 739 mm2.
        area = solid_area(deck, solid_part)
        log["part_area"] = round(area, 1)
        log["hardware_area"] = hw_area
        if area and area < hw_area:
            log["status"] = "hardware"
            note = ("标准件/紧固件：表面积 %.0f mm²，非薄壁钣金，不适用抽中面" % area)
            if borderline(area, hw_area, log.get("part_name"), log.get("classify")):
                note += "（临界：名称非标准件，建议复核）"
            log["note"] = note
        else:
            log["status"] = "skin_failed"
            log["note"] = ("Skin produced no middle-surface faces after repair steps: %s"
                           % (", ".join(log["repair_steps"]) or "none"))
        save_model(save, log, params)
        return log

    # ------------------------------------------------- 3. name the properties
    mid_parts = [p for p in new_parts if base.CollectEntities(deck, p, "FACE")]
    mid_faces = []
    for p in mid_parts:
        mid_faces.extend(base.CollectEntities(deck, p, "FACE"))
        try:
            base.SetEntityCardValues(deck, p, {"Name": code + "_midsurf"})
        except Exception:
            pass
    mid_pids = pids_of(deck, mid_faces)
    if n_chk:
        log["skin_check_note"] = ("ANSA 将 %d 个中面面片归入 check 桶"
                                  "（已保留，建议人工复核）" % n_chk)

    naming = []
    for pid in sorted(origin_pids - mid_pids):
        naming.append({"pid": pid, "name": code + "_origin",
                       "role": "origin", "ok": rename_prop(deck, pid, code + "_origin")})
    for pid in sorted(mid_pids):
        try:
            t = float(base.GetEntityCardValues(
                deck, base.GetEntity(deck, "PSHELL", pid), ["T"]).get("T"))
        except Exception:
            t = float(log["classify"].get("estimated_T") or 1.0)
        nm = "%s_T%s" % (code, gauge_tag(t))
        naming.append({"pid": pid, "name": nm, "role": "midsurface",
                       "T": round(t, 3), "ok": rename_prop(deck, pid, nm)})
    log["naming"] = naming

    # ---------------------------------------------------------- 4. mesh
    if engine != "none":
        if mpar and os.path.isfile(mpar):
            log["read_mpar"] = mesh.ReadMeshParams(mpar)
        if qual and os.path.isfile(qual):
            log["read_qual"] = mesh.ReadQualityCriteria(qual)
        if engine == "mesh":
            base.SetANSAdefaultsValues({"mesh_change_option": change})
            log["mesh_ret"] = mesh.Mesh(mid_faces)
        else:
            ses = batchmesh.GetNewSession("BM")
            if mpar:
                batchmesh.ReadSessionMeshParams(ses, mpar)
            if qual:
                batchmesh.ReadSessionQualityCriteria(ses, qual)
            scen = batchmesh.GetNewMeshingScenario("SC", "PARTS")
            batchmesh.AddPartToMeshingScenario(mid_parts, scen)
            batchmesh.AddSessionToMeshingScenario([ses], scen)
            log["run"] = str(batchmesh.RunMeshingScenario(
                scen, time_limit=int(params.get("time_limit", 20))))

    base.RedrawAll()
    log["result"] = measure(deck)
    log["status"] = "done" if log["result"]["n_SHELL"] else "geometry_only"

    # ---------------------------------------------- 5. material, save, export
    # All three write through staging names. Nothing reaches the delivery path
    # until the exported deck has been read back and accepted, so a failed export
    # can never leave a half-model where the solver (or the next run) expects a
    # finished one.
    nas = params.get("nas")
    delivery = sibling("delivery_io", params)
    mat_mod = sibling("material_binding", params)
    nas_checks = sibling("nas_checks", params)
    rid = delivery.run_id() if delivery else ""
    root = params.get("out_dir") or os.path.dirname(save or nas or "") or "."
    staged_save = (delivery.staging_path(save, rid) if delivery and save else save)
    staged_nas = (delivery.staging_path(nas, rid) if delivery and nas else nas)

    spec = None
    try:
        if mat_mod:
            mapping = mat_mod.load_map(params)
            if mapping:
                spec = mat_mod.spec_for(mapping, code)
                if spec is None:
                    raise mat_mod.MaterialBindingError(
                        "材料表里没有 %s；不做默认回退" % code)
                log["material_binding"] = mat_mod.bind(deck, mid_pids, spec, base)
                log["material_spec"] = mat_mod.validate_spec(spec, code)
            elif params.get("require_materials"):
                raise mat_mod.MaterialBindingError(
                    "require_materials=True 但没有 materials / material_map")

        if staged_save:
            parent = os.path.dirname(staged_save)
            if parent:
                os.makedirs(parent, exist_ok=True)
            base.SaveAs(staged_save)

        if staged_nas:
            # A CATPart arrives with a placeholder material whose DEFINED flag is
            # NO; ANSA then drops MAT1 from the deck while PSHELL still points at
            # MID 1. Flip the flag before exporting and re-save so the .ansa agrees.
            mats = []
            for m in base.CollectEntities(deck, None, "__MATERIALS__"):
                try:
                    base.SetEntityCardValues(deck, m, {"DEFINED": "YES"})
                    mats.append({"id": int(m._id), "name": m._name})
                except Exception:
                    pass
            log["materials_defined"] = mats
            parent = os.path.dirname(staged_nas)
            if parent:
                os.makedirs(parent, exist_ok=True)
            log["nas_ret"] = base.OutputNastran(filename=staged_nas)
    except Exception as exc:
        log["error"] = str(exc)[:300]
        # Not "done": the model may be meshed, but nothing was delivered, and a
        # summary that counts it would repeat the silent-pass problem.
        log["status"] = "error"
        if delivery:
            log["preserved"] = delivery.preserve(
                [staged_save, staged_nas], root,
                "process_part: %s" % log["error"], rid)
        log["ok"] = False
        return log

    # ------------------------------------------------ 6. read the deck back
    gate = {"ok": True, "failures": [], "notes": [], "mesh": {}}
    if staged_nas and nas_checks:
        gate = nas_checks.validate(
            staged_nas,
            min_edge_mm=float(params.get("min_edge_mm") or 0.0),
            max_edge_mm=float(params.get("max_edge_mm") or 0.0),
            max_components=int(params.get("max_components") or 0),
            expected_components=int(params.get("expected_components") or 0),
            strict_unused_nodes=bool(params.get("strict_unused_nodes")),
            expected_material=log.get("material_spec"))
        # not `mesh`: that name is the ansa.mesh module used further up in this
        # same function, and rebinding it here makes every earlier `mesh.Mesh` /
        # `mesh.ReadMeshParams` an UnboundLocalError (22/22 parts died on it).
        gate_mesh = gate.get("mesh") or {}
        log["export_gate"] = {
            "ok": gate["ok"], "failures": gate["failures"], "notes": gate["notes"],
            "shells": gate_mesh.get("shells"), "min_edge": gate_mesh.get("min_edge"),
            "max_edge": gate_mesh.get("max_edge"), "components": gate_mesh.get("components"),
            "unused_nodes": gate_mesh.get("unused_nodes"),
            "materials": gate_mesh.get("materials"),
        }
        log["nas_verified"] = gate["ok"]

    # --------------------------------------------- 7. publish or preserve
    if delivery and (staged_save or staged_nas):
        if gate["ok"]:
            if staged_save:
                log["saved_size"] = delivery.publish(staged_save, save)
                log["saved"] = save
            if staged_nas:
                log["nas_size"] = delivery.publish(staged_nas, nas)
                log["nas"] = nas
        else:
            log["status"] = "verify_failed"
            log["preserved"] = delivery.preserve(
                [staged_save, staged_nas], root,
                "export gate: %s" % ("; ".join(gate["failures"]) or "?"), rid)
            log["ok"] = False
            return log
    else:                       # skill folder not found: legacy behaviour
        if save:
            log["saved"] = save
            log["saved_size"] = os.path.getsize(save) if os.path.isfile(save) else 0
        if nas:
            log["nas"] = nas
            log["nas_size"] = os.path.getsize(nas) if os.path.isfile(nas) else 0

    log["ok"] = log["status"] == "done"
    return log


if not globals().get("ANSA_MIDSURF_IMPORT_ONLY"):
    RESULT = run(globals().get("PARAMS", {}) or {})
    RESULT
