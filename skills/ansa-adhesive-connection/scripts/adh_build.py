"""Build adhesive connections (hexa + RBE3) from adhesive-face CAD bodies.

This is the **adhesive** skill. "ACM" is the spot-weld term; do not carry it
over here - the sidecar and the reports say `adhesive`.

    PARAMS = {
        "catpart":    r"D:/case/R001_ADHESIVE.CATPart",   # the connection library
        "audit_json": r"D:/case/_adh_audit.json",         # from adh_audit.py
        "nas_dir":    r"D:/case/mesh",                    # one .nas per meshed plate
        "rep":        "AdhesiveFace_RBE3_HEXA_RBE3",
        "material":   {"name": "adhesive", "E": 2000.0, "NU": 0.4, "RHO": 1.2e-9},
        "group_parts": True, "group_prefix": "ADH",
        "force_gap": 0.3,              # thickness forced into collapsed bricks
        "force_collapsed": True,       # False = report them and leave the gap alone
        "probe_xml":  r"D:/case/_adh_conns.xml",
        "export_nas": r"D:/case/adh_bond.nas",
        "out_json":   r"D:/case/_adh_build.json",
    }
    exec(open(r"<skill>/scripts/adh_build.py", encoding="utf-8").read(), globals())
    RESULT

Four things decide whether this produces a bond rather than bookkeeping:

**An adhesive connection bonds exactly two plates.** Pass three connectivity
strings and the third is silently dropped - verified: three strings in, two pids
in the XML out. The pair is therefore chosen offline (`adh_audit.py`, one plate
on each side), not by the manager.

**Connectivity must be written explicitly.** `AutoSetConnectivityInConnections`
is documented as not supporting `AdhesiveFace_Type`, and it shows: the call
attaches the adhesive's *own* pid and nothing else. Explicit strings built from
part entities work even though `EntsToConnectivityString` answers `-6` (the
"no module id" sentinel) - the manager resolves the negative id to the part's
pid.

**The representation name uses underscores**: `AdhesiveFace_RBE3_HEXA_RBE3`, not
the `RBE3-HEXA-RBE3` spelling that `SpotweldPoint_Type` uses. And like spot
welds, the name passed to `RealizeConnections` is ignored - the switch is
`connections.SetDefault(("AdhesiveFace_Type", rep))`.

**Thickness follows the shell gap by default.** `SpecifyGap` is left empty and
`ForceGap` false, so the brick spans whatever distance the two mid-surfaces are
apart - which is what "胶厚按 shell gap" means. `adh_verify.py` measures the
bricks afterwards; a gap that collapses to zero is reported, not papered over.
"""

import csv
import json
import math
import os
import xml.etree.ElementTree as ET

try:
    base  # noqa: F821 - injected by the MCP server
except NameError:  # `-exec load_script` injects nothing
    from ansa import base, constants, session, connections  # noqa: F401

DECK = getattr(constants, "NASTRAN", 1)
ADHESIVE = {"name": "adhesive", "E": 2000.0, "NU": 0.4, "RHO": 1.2e-9}
CLASS_NAME = {"struct": "ADH_STRUCT", "patch": "ADH_PATCH", "foam": "ADH_FOAM"}
_MAT_LABELS = ("MID", "Material", "MAT")


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_bodies(params):
    data = _read_json(params["audit_json"])
    rows = data["bodies"] if isinstance(data, dict) else data
    keep = []
    for b in rows:
        if b.get("verdict") != "bonded":
            continue
        if len(b.get("plates") or []) != 2:
            continue
        keep.append(b)
    limit = int(params.get("limit") or 0)
    return keep[:limit] if limit else keep


def open_library(params, bodies):
    """Open the adhesive library and remember each body's faces by PSHELL id.

    `base.Open` replaces the database, so this must run before the decks are
    imported. The faces stay valid after `InputNastran` merges the plates in.
    """
    base.Open(params["catpart"])
    groups = base.CollectEntities(DECK, None, "PSHELL")
    by_id = {p._id: p for p in groups}
    faces = {}
    missing = []
    for b in bodies:
        pr = by_id.get(b.get("pid"))
        if pr is None:
            missing.append(b.get("pid"))
            continue
        faces[b["pid"]] = base.CollectEntities(DECK, pr, "FACE")
    print("library: %d bodies, %d with faces, %d missing"
          % (len(bodies), len(faces), len(missing)))
    return faces, missing


def import_decks(params, bodies):
    need = sorted({p["part"] for b in bodies for p in b["plates"]})
    nas_dir = params["nas_dir"]
    got, missing = 0, []
    for code in need:
        path = os.path.join(nas_dir, code + ".nas")
        if not os.path.isfile(path):
            missing.append(code)
            continue
        rc = base.InputNastran(path)
        if rc != 1:
            missing.append(code)
            continue
        got += 1
    print("decks: %d requested, %d imported, %d missing" % (len(need), got, len(missing)))
    parts = {}
    for p in base.CollectEntities(DECK, None, "ANSAPART"):
        nm = (p._name or "").split("_")[0]
        if nm:
            parts.setdefault(nm, p)
    return parts, missing


def make_connections(bodies, faces, parts):
    conns, fails = [], []
    for b in bodies:
        fs = faces.get(b["pid"])
        if not fs:
            fails.append({"pid": b["pid"], "error": "no faces"})
            continue
        ents = [parts.get(p["part"]) for p in b["plates"]]
        if any(e is None for e in ents):
            fails.append({"pid": b["pid"], "error": "plate not imported"})
            continue
        try:
            cs = [connections.EntsToConnectivityString([e]) for e in ents]
        except Exception as exc:  # noqa: BLE001
            fails.append({"pid": b["pid"], "error": "connectivity: %s" % exc})
            continue
        try:
            c = connections.CreateConnectionFace("AdhesiveFace_Type", fs, 0, cs, False)
        except Exception as exc:  # noqa: BLE001
            fails.append({"pid": b["pid"], "error": "CreateConnectionFace: %s" % exc})
            continue
        if c is None:
            fails.append({"pid": b["pid"], "error": "CreateConnectionFace -> None"})
            continue
        b["conn_id"] = c._id
        b["conn_strings"] = cs
        conns.append((b, c))
    print("connections: %d created, %d failed" % (len(conns), len(fails)))
    return conns, fails


def verify_attachment(conns, probe_xml):
    """Read the plates back from the XML - the manager never says per connection."""
    connections.OutputConnections([c for _, c in conns], "XML", probe_xml)
    root = ET.parse(probe_xml).getroot()
    got = {}
    for g in root.iter("connection_group"):
        ct = g.find("connected_to")
        pids = sorted({p.text.strip() for p in ct.findall("pid")}) if ct is not None else []
        for tag in ("connection_0d", "connection_1d", "connection_2d"):
            for c in g.iter(tag):
                got[int(c.find("id").text.strip())] = pids
    two = [(b, c) for b, c in conns if len(got.get(c._id) or []) == 2]
    bad = [(b, c) for b, c in conns if len(got.get(c._id) or []) != 2]
    print("attachment: %d with two plates, %d otherwise" % (len(two), len(bad)))
    return two, bad, got




def _grid_xyz(grid):
    v = base.GetEntityCardValues(DECK, grid, ["X1", "X2", "X3"]) or {}
    try:
        return (float(v["X1"]), float(v["X2"]), float(v["X3"]))
    except (KeyError, TypeError, ValueError):
        return None


def brick_thickness(el):
    """Brick height through the joint: the shortest across-pair of (n, n+4)."""
    try:
        v = el.get_entity_values(DECK, ["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"])
    except Exception:  # noqa: BLE001
        return None
    if not v:
        return None
    pts = []
    for i in range(1, 9):
        g = v.get("G%d" % i)
        if g is None:
            return None
        p = _grid_xyz(g)
        if p is None:
            return None
        pts.append(p)
    best = None
    for i in range(4):
        a, b = pts[i], pts[i + 4]
        d = math.sqrt(sum((a[k] - b[k]) ** 2 for k in range(3)))
        best = d if best is None else min(best, d)
    return best


def measure_by_connection(conns):
    """{conn id: {"bricks": n, "min_t": t, "median_t": t}} for the bricks each bond owns."""
    by_part = _entities_by_part(("SOLID",))
    out = {}
    for b, c in conns:
        own = by_part.get(c._id, {}).get("SOLID", [])
        ts = []
        for el in own:
            t = brick_thickness(el)
            if t is not None:
                ts.append(t)
        ts.sort()
        out[c._id] = {"bricks": len(own), "measured": len(ts),
                      "min_t": None if not ts else ts[0],
                      "median_t": None if not ts else ts[len(ts) // 2]}
    return out


def collapsed_ids(measured, threshold=0.01):
    """Connections whose thinnest brick is under the threshold (pure, testable)."""
    out = []
    for cid, v in measured.items():
        t = v.get("min_t")
        if t is not None and t < threshold:
            out.append(cid)
    return sorted(out)


def force_collapsed_thickness(conns, probe_xml, gap=0.3, threshold=0.01):
    """Give zero-thickness bonds a real thickness, and say so loudly.

    A bond whose two mid-surfaces coincide realises with a zero-height brick: the
    pattern followed the shell gap, and the gap is zero. `SpecifyGap` + `ForceGap`
    is the only lever - but it is a session-wide pattern default, so it cannot be
    applied to "just the thin ones" in the same call as everything else.

    Hence two passes: realise normally, measure, then erase and re-realise only the
    collapsed subset with a forced gap. The count is printed as a warning and
    carried in the report, because a forced thickness is a modelling decision, not
    a detail - the deck no longer says "the gap here is whatever the geometry is".
    """
    mine = measure_by_connection(conns)
    thin = set(collapsed_ids(mine, threshold))
    collapsed = [(b, c) for b, c in conns if c._id in thin]
    report = {"threshold": threshold, "gap": gap,
              "measured": len(mine),
              "collapsed_before": len(collapsed),
              "collapsed_conn_ids": [c._id for _, c in collapsed][:500]}
    if not collapsed:
        print("collapsed bricks: 0 - nothing to force")
        return report

    print("!! %d of %d bonds realised with a collapsed brick (thickness < %.3f mm); "
          "forcing %.2f mm via SpecifyGap+ForceGap"
          % (len(collapsed), len(conns), threshold, gap))
    try:
        connections.EraseConnectionFeRep([c for _, c in collapsed])
    except Exception as exc:  # noqa: BLE001
        report["erase_error"] = str(exc)
        print("  ! EraseConnectionFeRep failed: %s" % exc)
        return report
    try:
        connections.SetDefault(("AdhesiveFace_RBE3_HEXA_RBE3_SpecifyGap", str(gap)))
        connections.SetDefault(("AdhesiveFace_RBE3_HEXA_RBE3_ForceGap", "true"))
    except Exception as exc:  # noqa: BLE001
        report["settings_error"] = str(exc)
        print("  ! SetDefault SpecifyGap/ForceGap failed: %s" % exc)
    n = connections.RealizeConnections([c for _, c in collapsed],
                                       {"AdhesiveFace_Type": "AdhesiveFace_RBE3_HEXA_RBE3"})
    after = measure_by_connection(collapsed)
    ts = sorted(v["min_t"] for v in after.values() if v.get("min_t") is not None)
    still = [cid for cid, v in after.items()
             if v.get("min_t") is not None and v["min_t"] < threshold]
    report.update({"realized": n, "collapsed_after": len(still),
                   "still_collapsed_ids": still[:500],
                   "thickness_after": None if not ts else {
                       "min": round(ts[0], 4), "median": round(ts[len(ts) // 2], 4),
                       "max": round(ts[-1], 4)}})
    print("forced %d bonds to %.2f mm; after the pass %d still under %.3f mm, "
          "thickness median %s"
          % (n or 0, gap, len(still), threshold,
             report["thickness_after"]["median"] if ts else None))
    if still:
        print("!! %d bonds stayed collapsed - they are listed in the report"
              % len(still))
    return report


def _read_mat(mat):
    try:
        return base.GetEntityCardValues(DECK, mat, ["Name", "E", "NU", "RHO"]) or {}
    except Exception:  # noqa: BLE001
        return {}


def ensure_material(spec):
    want = (spec.get("name") or "adhesive").lower()
    for m in base.CollectEntities(DECK, None, "__MATERIALS__"):
        if (m._name or "").strip().lower() == want:
            return m, False
    mat = None
    try:
        mat = base.CreateEntity(DECK, "MAT1")
    except Exception as exc:  # noqa: BLE001
        print("  ! CreateEntity MAT1 failed: %s" % exc)
    if mat is None:
        return None, False
    try:
        base.SetEntityCardValues(DECK, mat, {"Name": spec["name"], "E": float(spec["E"]),
                                            "NU": float(spec["NU"]), "RHO": float(spec["RHO"])})
    except Exception as exc:  # noqa: BLE001
        print("  ! set material failed: %s" % exc)
    return mat, True


def _assign_material(prop, mat_id):
    for label in _MAT_LABELS:
        try:
            base.SetEntityCardValues(DECK, prop, {label: mat_id})
            back = base.GetEntityCardValues(DECK, prop, [label]) or {}
            got = back.get(label)
            got = got._id if hasattr(got, "_id") else got
            if got is not None and int(got) == int(mat_id):
                return label
        except Exception:  # noqa: BLE001
            continue
    return ""


def realize(conns, rep, material):
    connections.SetDefault(("AdhesiveFace_Type", rep))
    psolid_before = {p._id for p in base.CollectEntities(DECK, None, "PSOLID")}
    before = {t: len(base.CollectEntities(DECK, None, t)) for t in ("SOLID", "RBE3", "RBE2")}
    n = connections.RealizeConnections([c for _, c in conns], {"AdhesiveFace_Type": rep})
    after = {t: len(base.CollectEntities(DECK, None, t)) for t in ("SOLID", "RBE3", "RBE2")}
    delta = {t: after[t] - before[t] for t in before}
    print("realised %d/%d as %s  delta %s" % (n, len(conns), rep, delta))
    report = {"realized": n, "attempted": len(conns), "rep": rep,
              "delta": delta, "before": before, "after": after}

    mat, created = ensure_material(material)
    new_props = [p for p in base.CollectEntities(DECK, None, "PSOLID")
                 if p._id not in psolid_before]
    label = ""
    if mat is not None:
        for p in new_props:
            label = _assign_material(p, mat._id) or label
    report["material"] = {"id": None if mat is None else mat._id,
                          "created": created, "values": _read_mat(mat) if mat else {},
                          "field": label, "props": [p._id for p in new_props]}
    print("adhesive material: %s (id %s%s) on %d PSOLID via %r"
          % (material.get("name"), None if mat is None else mat._id,
             ", created" if created else "", len(new_props), label))
    return report


def _entities_by_part(kinds=("SOLID", "RBE3", "RBE2")):
    out = {}
    for kind in kinds:
        for el in base.CollectEntities(DECK, None, kind):
            try:
                part = base.GetEntityPart(el)
            except Exception:  # noqa: BLE001
                continue
            pid = getattr(part, "_id", None)
            if pid is not None:
                out.setdefault(pid, {"SOLID": [], "RBE3": [], "RBE2": []})[kind].append(el)
    return out


CONN_MAP_COLUMNS = (
    "conn_id", "conn_type", "source", "body", "plates",
    "x", "y", "z", "group", "layers", "dia", "rep",
    "bricks", "rbe3", "rbe2", "brick_eids", "rbe3_eids", "rbe2_eids")


def eid_ranges(ids):
    """`"1212058-1212081;1212100"` - sorted EIDs as inclusive ranges, `;` separated."""
    out, ids = [], sorted(int(i) for i in ids)
    if not ids:
        return ""
    start = prev = ids[0]
    for i in ids[1:]:
        if i == prev + 1:
            prev = i
            continue
        out.append("%d-%d" % (start, prev) if start != prev else "%d" % start)
        start = prev = i
    out.append("%d-%d" % (start, prev) if start != prev else "%d" % start)
    return ";".join(out)


def parse_eid_ranges(text):
    """Inverse of `eid_ranges`; tolerates a trailing `;` and stray blanks."""
    out = set()
    for chunk in (text or "").replace(",", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk[1:]:
            a, b = chunk.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(chunk))
    return out


def conn_map_path(params):
    """Where the sidecar goes: explicit `conn_map`, else next to the deck."""
    want = params.get("conn_map")
    if want is False:
        return ""
    if isinstance(want, str) and want:
        return want
    out = params.get("export_nas")
    if not out:
        return ""
    return (out[:-4] if out.lower().endswith(".nas") else out) + ".connections.csv"


def write_conn_map(rows, path):
    """One row per bond: which elements it produced, and which CAD body it came from."""
    dirname = os.path.dirname(path)
    if dirname:
        os.makedirs(dirname, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(CONN_MAP_COLUMNS)
        for r in rows:
            w.writerow([r.get(c, "") for c in CONN_MAP_COLUMNS])
    return {"path": path, "rows": len(rows),
            "elements": sum(int(r.get("bricks") or 0) + int(r.get("rbe3") or 0)
                            + int(r.get("rbe2") or 0) for r in rows)}


def _conn_row(b, group_name, solids, spiders, rbe2):
    c = b.get("center") or [None, None, None]
    return {
        "conn_id": b.get("conn_id"),
        "conn_type": "AdhesiveFace_Type",
        "source": b.get("source") or "",
        "body": (b.get("name") or "").strip(),
        "plates": "|".join(str(p) for p in (b.get("plates_pid") or [])),
        "x": c[0], "y": c[1], "z": c[2],
        "group": group_name,
        "layers": "",
        "dia": "",
        "rep": "RBE2" if (not solids and rbe2) else ("adhesive" if solids else "none"),
        "bricks": len(solids), "rbe3": len(spiders), "rbe2": len(rbe2),
        "brick_eids": eid_ranges([el._id for el in solids]),
        "rbe3_eids": eid_ranges([el._id for el in spiders]),
        "rbe2_eids": eid_ranges([el._id for el in rbe2]),
    }


def group_by_class(conns, params, material):
    """One PSOLID + one ANSAPART per adhesive class: ADH_STRUCT / ADH_PATCH / ADH_FOAM."""
    if not params.get("group_parts", True) or not conns:
        return {}
    prefix = params.get("group_prefix") or "ADH"
    by_part = _entities_by_part()
    mat, _ = ensure_material(material)
    classes = sorted({b.get("adh_class") or "patch" for b, _ in conns})
    groups = {}
    for cls in classes:
        name = "%s_%s" % (prefix, cls.upper())
        prop = base.CreateEntity(DECK, "PSOLID", {"Name": name})
        part = base.CreateEntity(DECK, "ANSAPART", {"Name": name})
        if prop is not None and mat is not None:
            _assign_material(prop, mat._id)
        groups[cls] = {"name": name, "prop": prop, "part": part,
                       "psolid": None if prop is None else prop._id,
                       "part_id": None if part is None else part._id,
                       "solids": [], "rbe3": [], "bonds": 0}

    missing = 0
    rows = []
    for b, _ in conns:
        g = groups.get(b.get("adh_class") or "patch")
        own = by_part.get(b.get("conn_id"))
        if not own:
            missing += 1
            rows.append(_conn_row(b, "" if g is None else g["name"], [], [], []))
            continue
        g["bonds"] += 1
        if g["prop"] is not None:
            for el in own["SOLID"]:
                try:
                    base.SetEntityCardValues(DECK, el, {"PID": g["prop"]._id})
                except Exception:  # noqa: BLE001
                    pass
        g["solids"].extend(own["SOLID"])
        g["rbe3"].extend(own["RBE3"])
        rows.append(_conn_row(b, g["name"], own["SOLID"], own["RBE3"],
                              own.get("RBE2", [])))

    report = {"prefix": prefix, "groups": {}, "bonds_without_fe": missing}
    for cls, g in groups.items():
        moved = 0
        if g["part"] is not None:
            for ents in (g["solids"], g["rbe3"]):
                if ents:
                    try:
                        base.AddToModelContainer(g["part"], ents)
                        moved += len(ents)
                    except Exception as exc:  # noqa: BLE001
                        print("  ! move to %s failed: %s" % (g["name"], exc))
        report["groups"][cls] = {"name": g["name"], "bonds": g["bonds"],
                                 "bricks": len(g["solids"]), "rbe3": len(g["rbe3"]),
                                 "moved": moved, "psolid": g["psolid"],
                                 "part": g["part_id"]}
        print("  %-12s %4d bonds  %5d bricks  %5d rbe3"
              % (g["name"], g["bonds"], len(g["solids"]), len(g["rbe3"])))

    path = conn_map_path(params)
    if path:
        report["conn_map"] = write_conn_map(rows, path)
        report["conn_map"]["with_fe"] = sum(
            1 for r in rows if (r["bricks"] or r["rbe3"] or r["rbe2"]))
        print("conn map: %d rows, %d with FE -> %s"
              % (len(rows), report["conn_map"]["with_fe"], path))
    else:
        report["conn_map"] = {"path": "", "rows": len(rows), "with_fe": 0}
    return report


def patch_materials(path, spec):
    """Append MAT1 for every PSOLID MID the deck never wrote, with the adhesive values."""
    with open(path, encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()
    mats, mids = set(), set()
    for ln in lines:
        head = ln[:8].strip().upper()
        if head == "MAT1":
            try:
                mats.add(int(ln[8:16]))
            except ValueError:
                pass
        elif head == "PSOLID":
            try:
                mids.add(int(ln[16:24]))
            except ValueError:
                pass
    missing = sorted(mids - mats)
    if not missing:
        return {"appended": []}
    new = []
    for mid in missing:
        new.append("MAT1    " + str(mid).ljust(8) + "%.6g" % spec["E"] + " " * 8
                   + ("%.6g" % spec["NU"]).ljust(8) + ("%.6g" % spec["RHO"]).ljust(8) + "\n")
    out, done = [], False
    for ln in lines:
        if not done and ln[:8].strip().upper().startswith("ENDDATA"):
            out.extend(new)
            done = True
        out.append(ln)
    if not done:
        out.extend(new)
    with open(path, "w", encoding="utf-8") as fh:
        fh.writelines(out)
    print("deck materials appended for MID %s" % missing)
    return {"appended": missing}


def run(params):
    report = {}
    bodies = load_bodies(params)
    report["bodies_in_scope"] = len(bodies)
    report["by_class"] = {c: sum(1 for b in bodies if b.get("adh_class") == c)
                          for c in ("struct", "patch", "foam")}
    print("bodies in scope: %d %s" % (len(bodies), report["by_class"]))

    faces, no_faces = open_library(params, bodies)
    parts, no_deck = import_decks(params, bodies)
    report["bodies_without_faces"] = len(no_faces)
    report["decks_missing"] = no_deck

    conns, fails = make_connections(bodies, faces, parts)
    good, bad, got = verify_attachment(conns, params["probe_xml"])
    for b, c in good:                     # carry the plate pids into the sidecar
        b["plates_pid"] = got.get(c._id) or []
    report["connections_created"] = len(conns)
    report["connections_two_plates"] = len(good)
    report["connections_other"] = len(bad)
    report["create_failures"] = fails[:100]

    material = dict(ADHESIVE, **(params.get("material") or {}))
    report["realize"] = realize(good, params.get("rep", "AdhesiveFace_RBE3_HEXA_RBE3"),
                                material)
    if params.get("force_collapsed", True):
        report["collapsed"] = force_collapsed_thickness(
            good, params["probe_xml"],
            gap=float(params.get("force_gap", 0.3)),
            threshold=float(params.get("collapse_threshold", 0.01)))
    report["groups"] = group_by_class(good, params, material)
    if isinstance(report["groups"], dict):
        report["conn_map"] = report["groups"].get("conn_map")

    if params.get("export_nas"):
        out = params["export_nas"]
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        base.OutputNastran(out)
        report["export_nas"] = out
        report["export_bytes"] = os.path.getsize(out) if os.path.isfile(out) else 0
        if params.get("patch_materials", True):
            report["materials"] = patch_materials(out, material)
    if params.get("save_ansa"):
        base.SaveAs(params["save_ansa"])
        report["save_ansa"] = params["save_ansa"]

    if params.get("out_json"):
        with open(params["out_json"], "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        print("wrote " + params["out_json"])
    return report


_ADH_REQUIRED = ("catpart", "audit_json", "nas_dir", "probe_xml")
if globals().get("_ADH_AUTORUN", True):
    _P = globals().get("PARAMS")
    if not _P:
        raise RuntimeError(
            "MCP_PRECONDITION: adh_build: PARAMS is empty - set PARAMS = {...} before "
            "exec(), or set _ADH_AUTORUN = False and call run(PARAMS). Required keys: "
            + ", ".join(_ADH_REQUIRED))
    _missing = [k for k in _ADH_REQUIRED if k not in _P]
    if _missing:
        raise RuntimeError("MCP_PRECONDITION: adh_build: PARAMS is missing %s"
                           % ", ".join(_missing))
    RESULT = run(_P)
else:
    RESULT = None
