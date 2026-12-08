"""Realise seam welds as node-shared QUAD strips — the weld that carries load.

The connection manager can build the weld out of shell elements instead of rigid
links, bars or bricks. The pattern that matters is `OVERLAP-SHELL`: the quads it
creates sit on **existing plate nodes**, so the weld bridges the two parts through
a shared mesh rather than through spiders. Measured on the reference model:
4 073 new shells, of which 3 339 span two different parts, quad short edge
~4.7 mm against W = 4 mm, long edge following the 5 mm plate mesh.

Other joint-type patterns in the same family (`T-JOINT-SHELL`, `EDGEWELD-SHELL`,
`LASERWELD-SHELL`, `CRIMPWELD-SHELL`, `Y-JOINT-SHELL`) only build a toe strip -
about 90 shells for the whole model - so they are not weld bridges. `OVERLAP-SHELL`
also only builds where the joint really is an overlap: 108 of 133 seams on the
reference model, and the rest are reported, not silently skipped.

**Two side effects must be counted, not discovered later:**

  * it locally re-meshes the plate around the seam - new shells appear that are
    not weld quads
  * it re-assigns a band of plate shells to the per-weld property: 1 601 elements
    on the reference model kept their thickness but changed material id

`snapshot()`/`compare()` measure both by reading element -> property before and
after; grouping by property keeps it to a couple of hundred API calls instead of
one per element.
"""

import json

KINDS = ("SHELL", "RBE2", "RBE3", "SOLID", "CBAR")


def _mat_line(mid, e_mod=210000.0, nu=0.3, rho=7.85e-9):
    """One MAT1 in small-field layout: six 8-column fields, MID first."""
    return "MAT1    %8d%8.6g%8s%8.3f%8s\n" % (mid, e_mod, "", nu, "") + \
           "        %8.6g\n" % rho


def patch_materials(nas_path, e_mod=210000.0, nu=0.3, rho=7.85e-9):
    """Append a MAT1 for every MID a PSHELL/PSOLID points at but the deck omits.

    The model is fine - all 50 properties resolve to a material - but
    `OutputNastran` writes only the 22 original MAT1 cards, so the weld
    properties ship with a dangling MID. A solver either errors or silently
    substitutes a default, which is worse than an error.
    """
    with open(nas_path, encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()

    mat_ids, mids = set(), set()
    for ln in lines:
        if ln.startswith("MAT1"):
            try:
                mat_ids.add(int(ln[8:16]))
            except ValueError:
                pass
        elif ln.startswith(("PSHELL", "PSOLID")):
            try:
                mids.add(int(ln[16:24]))
            except ValueError:
                pass

    missing = sorted(m for m in mids - mat_ids if m > 0)
    if not missing:
        return 0

    new = [_mat_line(mid, e_mod, nu, rho) for mid in missing]
    out, done = [], False
    for ln in lines:
        if not done and ln.startswith("ENDDATA"):
            out.extend(new)
            done = True
        out.append(ln)
    if not done:
        out.extend(new)

    with open(nas_path, "w", encoding="utf-8") as fh:
        fh.writelines(out)
    print("  materials appended for MID %s" % missing)
    return len(missing)


def snapshot(deck):
    """{element id: (property id, property entity)} for every shell.

    The entity is kept as well as the id because restoring an assignment needs the
    property entity, not its number, and rebuilding 2 000 of them one by one from
    ids is slower than holding the handles.
    """
    m = {}
    for p in base.CollectEntities(deck, None, "__PROPERTIES__"):
        for e in base.CollectEntities(deck, p, "SHELL") or []:
            m[e._id] = (p._id, p)
    return m


def compare(before, after):
    new_ids = [e for e in after if e not in before]
    reprop = [e for e in after if e in before and after[e][0] != before[e][0]]
    lost = [e for e in before if e not in after]
    return {"new_shells": len(new_ids), "repropertied": len(reprop),
            "removed": len(lost)}


def restore(snapshot_before, deck):
    """Put the original property back on every shell the pattern re-assigned.

    Nothing in the connection manager does this: `EraseConnectionFeRep` removes the
    FE entities it owns and leaves the re-propertied plate shells carrying the weld
    property. Undoing it means writing the old PID back, which is only possible if
    the assignment was snapshotted first.
    """
    fixed = 0
    for eid, (pid, pend) in snapshot_before.items():
        e = base.GetEntity(deck, "SHELL", eid)
        if e is None:
            continue
        cur = (e.get_entity_values(deck, ["PID"]) or {}).get("PID")
        if cur is None or getattr(cur, "_id", None) == pid:
            continue
        e.set_entity_values(deck, {"PID": pend})
        fixed += 1
    return fixed


def census(deck):
    return {t: len(base.CollectEntities(deck, None, t)) for t in KINDS}


def cleanup_rigid(conns, deck):
    """Drop rigid elements no connection claims; report unused properties.

    Realising a quad pattern leaves rigid elements behind that belong to no
    connection. Two kinds, both silent:
      * RBE2 - OVERLAP-SHELL builds quads and RBE3-SHELL-RBE3 builds RBE3, so
        any RBE2 here comes from the manager probing; the ones measured were
        0.005-0.05 mm long. They pass a 1e-6 coincidence test but are still
        degenerate elements the solver rejects.
      * RBE3 with fewer than two nodes - constrains nothing.
    The test is "does a connection claim it", not "is it short": GetFirstFeRep
    answers only the *first* FE of a connection and the fallback owns hundreds
    of RBE3, so deleting every unreferenced rigid element would strip the
    fallback welds. RBE2 is safe because nothing else creates one.

    Properties are reported, not deleted - removing a PSHELL on a loaded deck
    once renumbered every GRID, which is far worse than a few unused cards.
    """
    owned = set()
    for c in conns:
        try:
            fe = connections.GetFirstFeRep(c)
        except Exception:  # noqa: BLE001
            fe = None
        if fe is not None:
            owned.add(fe._id)
    degenerate = {}
    kill_rbe2 = [e for e in base.CollectEntities(deck, None, "RBE2")
                 if e._id not in owned]
    kill_rbe3 = [e for e in base.CollectEntities(deck, None, "RBE3")
                 if len(base.CollectEntities(deck, e, "GRID")) < 2]
    for t, kill in (("RBE2", kill_rbe2), ("RBE3", kill_rbe3)):
        if kill:
            base.DeleteEntity(kill)
            degenerate[t] = len(kill)
    if degenerate:
        print("  removed degenerate rigid elements: %s" % degenerate)

    used = set()
    for t, f in (("SHELL", "PID"), ("SOLID", "PID"), ("CBAR", "PID")):
        for e in base.CollectEntities(deck, None, t):
            try:
                v = e.get_entity_values(deck, [f]).get(f)
            except Exception:  # noqa: BLE001
                v = None
            if v is not None:
                used.add(v._id if hasattr(v, "_id") else v)
    orphan_props = [p._id for p in base.CollectEntities(deck, None, "PSHELL")
                    if p._id not in used]
    if orphan_props:
        print("  properties with no element: %d %s" % (len(orphan_props), orphan_props[:10]))
    return degenerate, orphan_props


def run(params):
    deck = constants.NASTRAN
    if params.get("model"):
        base.Open(params["model"])
    conns = base.CollectEntities(deck, None, "SeamLine_Type")
    if not conns:
        print("no seam connections in the model")
        return {"connections": 0}
    print("%d seam connections" % len(conns))

    fe_rep = params.get("fe_rep", "OVERLAP-SHELL")
    width = params.get("width", 4.0)
    # Single row is the default here on purpose: the pattern's own default is
    # "Double Row", which builds one quad row per plate and meets at a ridge -
    # correct for a lap joint but it reads as duplicated elements. Pass
    # "Double Row" to get the shipped behaviour back.
    root = params.get("root_shells", "Single Row")
    if root:
        rc = connections.SetDefault(("SeamLine_%s_RootShells" % fe_rep.replace("-", "_"), root))
        print("  RootShells = %s (rc=%s)" % (root, rc))
    if params.get("step_length") not in (None, ""):
        rc = connections.SetDefault(("SeamLine_%s_StepLength" % fe_rep.replace("-", "_"),
                                     str(params["step_length"])))
        print("  StepLength = %s (rc=%s)" % (params["step_length"], rc))

    try:
        connections.EraseConnectionFeRep(conns)
    except Exception as exc:  # noqa: BLE001
        print("  erase FE rep: %s" % exc)
    for c in conns:
        try:
            c.set_entity_values(deck, {"W": float(width)})
        except Exception:  # noqa: BLE001
            pass
    print("W = %.2f mm" % float(width))

    bad = connections.SetWeldPosition(conns, "Automatic")
    print("weld positions failed: %d" % len(bad or []))

    before = snapshot(deck)
    c0 = census(deck)
    n = connections.RealizeConnections(conns, {"SeamLine_Type": fe_rep})
    after = snapshot(deck)
    c1 = census(deck)

    delta = compare(before, after)
    print("realized %s/%d with %s" % (n, len(conns), fe_rep))
    print("  shells +%d (new %d, re-meshed/removed %d)"
          % (c1["SHELL"] - c0["SHELL"], delta["new_shells"], delta["removed"]))
    print("  re-propertied plate shells: %d" % delta["repropertied"])
    print("  RBE2 %d, RBE3 %d" % (c1["RBE2"], c1["RBE3"]))

    failed = []
    for c in conns:
        try:
            fe = connections.GetFirstFeRep(c)
        except Exception:  # noqa: BLE001
            fe = None
        if not fe:
            failed.append(c._id)
    print("  connections without FE: %d %s" % (len(failed), failed[:10]))

    # Second pass: the joint patterns only accept their own joint, and no search
    # tolerance changes that - `SearchDist` 5/10/20 mm and `Parameters_Gap`
    # 0.5-5 mm all made it worse on the reference model. What does cover the rest
    # is the spider-tied strip, which has no root-geometry requirement: 22 of 22
    # on the seams the quad pattern refused.
    fb_rep = params.get("fallback_rep")
    fallback_done = 0
    if fb_rep and failed:
        fset = set(failed)
        todo = [c for c in conns if c._id in fset]
        connections.SetWeldPosition(todo, "Automatic")
        fallback_done = connections.RealizeConnections(todo, {"SeamLine_Type": fb_rep}) or 0
        print("  fallback %s realised %d of %d" % (fb_rep, fallback_done, len(todo)))
        failed = []
        for c in todo:
            try:
                fe = connections.GetFirstFeRep(c)
            except Exception:  # noqa: BLE001
                fe = None
            if not fe:
                failed.append(c._id)
        print("  still without FE after fallback: %d %s" % (len(failed), failed[:10]))

    degenerate, orphan_props = cleanup_rigid(conns, deck)

    report = {
        "fe_rep": fe_rep,
        "fallback_rep": fb_rep,
        "fallback_realized": fallback_done,
        "width": float(width),
        "connections": len(conns),
        "realized": n,
        "shell_delta": c1["SHELL"] - c0["SHELL"],
        "new_shells": delta["new_shells"],
        "removed_shells": delta["removed"],
        "repropertied": delta["repropertied"],
        "rbe2": c1["RBE2"],
        "rbe3": c1["RBE3"],
        "weld_positions_failed": len(bad or []),
        "no_fe_connections": failed,
        "degenerate_removed": degenerate,
        "orphan_properties": orphan_props,
    }

    if params.get("restore_properties"):
        fixed = restore(before, deck)
        d2 = compare(before, snapshot(deck))
        c1 = census(deck)
        print("restored %d plate shells to their original property (%d still changed)"
              % (fixed, d2["repropertied"]))
        report["restored"] = fixed
        report["repropertied_after_restore"] = d2["repropertied"]

    if params.get("export_nas"):
        base.OutputNastran(filename=params["export_nas"])
        report["export_nas"] = params["export_nas"]
        print("exported " + params["export_nas"])
        report["materials_patched"] = patch_materials(params["export_nas"])
    if params.get("save_ansa"):
        report["save_ansa_rc"] = base.SaveAs(params["save_ansa"])
        print("saved " + params["save_ansa"])

    base.RedrawAll()
    if params.get("out_json"):
        with open(params["out_json"], "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        print("wrote " + params["out_json"])
    return report


# There are no built-in paths: every input belongs to the case being welded. A
# bare exec() used to run the reference model's folders and report success, so an
# agent with no context silently read the wrong files. Demand PARAMS instead - see
# SKILL.md, "Passing parameters".
# No key is mandatory here (the model may already be open), but PARAMS must name
# the outputs - an empty dict is refused rather than silently realising nothing.
_SEAM_REQUIRED = ()
if globals().get("_SEAM_AUTORUN", True):
    _SEAM_PARAMS = globals().get("PARAMS")
    if not _SEAM_PARAMS:
        raise RuntimeError(
            "MCP_PRECONDITION: shell_rep: PARAMS is empty - set PARAMS = {...} "
            "before exec(), or set _SEAM_AUTORUN = False and call run(PARAMS) "
            "yourself. Required keys: "
            + (", ".join(_SEAM_REQUIRED) or "none"))
    _SEAM_MISSING = [k for k in _SEAM_REQUIRED if _SEAM_PARAMS.get(k) in (None, "")]
    if _SEAM_MISSING:
        raise RuntimeError("MCP_PRECONDITION: shell_rep: PARAMS is missing "
                           + ", ".join(_SEAM_MISSING))
    RESULT = run(_SEAM_PARAMS)
