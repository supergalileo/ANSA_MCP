"""Build spot welds as ACM (hexa + RBE3) from a spot list and the plate decks.

    PARAMS = {
        "nas_dir":    r"D:/case/mesh",                # one .nas per meshed plate
        "spots_json": r"D:/case/_spot_audit.json",    # from spot_audit.py
        "parts":      ["A0072600687", "A0072600700"], # optional subset
        "rep":        "RBE3-HEXA-RBE3",               # or "SOLID-NUGGET", "RBE2"
        "diameters":  {"default": 6.0},               # nugget diameter on the card
        "use_measured_diameter": False,               # True = take the CAD body size
        "distance":   5.0,                            # attach search distance, mm
        "retry_distance": 8.0,                        # second chance, see below
        "n_max":      5,                              # highest layer count tried
        "limit":      0,
        "settings":   {},                             # extra pattern defaults
        "group_parts": True,                          # one PSOLID + one part per layer count
        "group_prefix": "SPOT_WELD",
        "weld_material": {"name": "steel", "E": 210000.0, "NU": 0.3, "RHO": 7.85e-9},
        "export_nas": r"D:/case/spot_welded.nas",
        "out_json":   r"D:/case/_spot_build.json",
    }
    exec(open(r"<skill>/scripts/spot_build.py", encoding="utf-8").read(), globals())
    RESULT

## The layer count comes from ANSA, not from the nugget

The CAD library stores one 8x8x8 mm cube per weld and nothing else - nearest
nugget centres are 15 mm apart, so a 3T weld is *not* three stacked bodies and
the stack never appears in the geometry. `spot_audit.py` counts plates inside a
ball, which is a good pre-filter but **over-counts**: on the reference sample 11
spots measured 4 plates in the ball while ANSA, projecting along the weld axis,
found 3. Ball radius is not layer count.

So the authoritative count is ANSA's own projection, obtained by **descending**
`find_exactly` from `n_max` to 2:

    n=5  "Less than 5 parts found"      -> keep for the next round
    n=4  "Less than 4 parts found"      -> keep
    n=3  attached                       -> this spot is 3T

Descending order makes the over-count self-correcting: a 4-plate spot fails at 5
and attaches at 4, so it is never forced into a 3T group. `find_exactly=0` does
**not** mean "any number" - every connection stays empty.

The audit number is still used, for two things only: skipping spots that have no
plate at all in the model (no license time spent on geometry that is not there),
and flagging a disagreement `ansa_n < audit_n` as *suspect* - the middle plate may
sit beyond `distance`, which is exactly the failure a `retry_distance` pass can
fix. A `audit_n >= ansa_n` disagreement is reported, never repaired: it is the
ball's over-count, and the weld is right.

## One representation per session

Do **not** switch rep inside one session. `EraseConnectionFeRep` removes the
elements but leaves the rest of the pattern's side effects, so a second pass
measures the session, not the representation. Two runs, two processes.
"""

import csv
import glob
import json
import os
import xml.etree.ElementTree as ET

try:
    base  # noqa: F821 - injected by the MCP server
except NameError:  # `-exec load_script` injects nothing
    from ansa import base, constants, session, connections  # noqa: F401

DECK = getattr(constants, "NASTRAN", 1)

_SPOT_FIELDS = ("D", "Diameter")
DEFAULT_DIAMETER = 6.0     # design nugget diameter, mm - NOT the CAD block size
STEEL = {"name": "steel", "E": 210000.0, "NU": 0.3, "RHO": 7.85e-9}
_MAT_LABELS = ("MID", "Material", "MAT")
_ATTACH = dict(between_parts=False, clear_connectivity=True, output_mode="pid",
               search_faces=True, search_shells=True,
               search_solids=False, search_tubes=False)


def assemble(params):
    nas_dir = params["nas_dir"]
    parts = params.get("parts") or []
    if parts:
        files = [os.path.join(nas_dir, p if p.lower().endswith(".nas") else p + ".nas")
                 for p in parts]
        missing = [f for f in files if not os.path.isfile(f)]
        if missing:
            raise RuntimeError("MCP_PRECONDITION: spot_build: deck missing: %s"
                               % ", ".join(os.path.basename(m) for m in missing))
    else:
        files = sorted(glob.glob(os.path.join(nas_dir, "*.nas")))
    if not files:
        raise RuntimeError("MCP_PRECONDITION: spot_build: no .nas in %s" % nas_dir)
    session.New("discard")
    for f in files:
        rc = base.InputNastran(f)
        if rc != 1:
            print("  ! %-28s rc=%s" % (os.path.basename(f), rc))
    counts = {
        "files": len(files),
        "ANSAPART": len(base.CollectEntities(DECK, None, "ANSAPART")),
        "SHELL": len(base.CollectEntities(DECK, None, "SHELL")),
        "GRID": len(base.CollectEntities(DECK, None, "GRID")),
    }
    # pid -> part name, so a weld's plates can be named and not just numbered.
    # `CollectEntities(deck, part, "PSHELL")` answers 0 for imported decks - the
    # property hangs off the shells, not off the part - so read the PID of one
    # shell per part instead.
    pid_part = {}
    for p in base.CollectEntities(DECK, None, "ANSAPART"):
        shells = base.CollectEntities(DECK, p, "SHELL")
        if not shells:
            continue
        try:
            v = shells[0].get_entity_values(DECK, ["PID"]) or {}
        except Exception:  # noqa: BLE001
            v = {}
        for x in v.values():
            pid = x._id if hasattr(x, "_id") else x
            if isinstance(pid, int) and pid > 0:
                pid_part[pid] = p._name
    counts["pid_part"] = len(pid_part)
    print("assembled: %s" % counts)
    return counts, pid_part


def load_spots(params):
    with open(params["spots_json"], encoding="utf-8") as fh:
        data = json.load(fh)
    rows = data["spots"] if isinstance(data, dict) else data
    scope = set(params.get("parts") or [])
    out, skipped = [], 0
    for s in rows:
        plates = {p["part"] for p in (s.get("nearest") or [])}
        if scope and not plates <= scope:
            continue                    # a plate of this weld is not in the model
        if len(plates) < 2:
            skipped += 1
            continue
        out.append({"id": s.get("pid"), "center": s["center"],
                    "audit_n": int(s.get("layer_count") or len(plates)),
                    "dia": s.get("diameter"), "plates": sorted(plates),
                    "source": s.get("source"), "body": s.get("name"),
                    "part_codes": sorted(plates)})
    limit = int(params.get("limit") or 0)
    if limit:
        out = out[:limit]
    return out, skipped


def make_points(spots, default_dia, use_measured=False):
    """One connection per spot, diameter on the card.

    The CAD body size is **not** the design nugget diameter: the library stores
    8x8x8 mm blocks, which is the modelling envelope, not the weld the engineer
    specified. So `default_dia` wins unless `use_measured` is turned on, and the
    value actually written is recorded per spot for the report.
    """
    conns, fails = [], []
    for s in spots:
        c = connections.CreateConnectionPoint("SpotweldPoint_Type", s["center"], 0, [])
        if c is None:
            fails.append(dict(s, error="CreateConnectionPoint -> None"))
            continue
        dia = default_dia
        if use_measured and s.get("dia"):
            dia = float(s["dia"])
        s["dia_used"] = float(dia)
        s["dia_source"] = "cad" if (use_measured and s.get("dia")) else "default"
        for f in _SPOT_FIELDS:
            try:
                base.SetEntityCardValues(DECK, c, {f: float(dia)})
                break
            except Exception:  # noqa: BLE001 - the field name differs per deck
                continue
        s["conn_id"] = c._id
        conns.append((s, c))
    print("points: %d created, %d failed" % (len(conns), len(fails)))
    return conns, fails


def _pids_by_conn(xml_path):
    """{connection id: (n distinct pids, {pids})} from the connection XML."""
    out = {}
    root = ET.parse(xml_path).getroot()
    for g in root.iter("connection_group"):
        ct = g.find("connected_to")
        pids = {p.text.strip() for p in ct.findall("pid")} if ct is not None else set()
        for tag in ("connection_0d", "connection_1d"):
            for c in g.iter(tag):
                out[int(c.find("id").text.strip())] = (len(pids), pids)
    return out


def _attach(conns, n, dist, probe_xml):
    connections.AutoSetConnectivityInConnections(
        conns, search_distance=float(dist),
        find_nearest=int(n), find_up_to=int(n), find_exactly=int(n), **_ATTACH)
    if os.path.exists(probe_xml):
        os.remove(probe_xml)
    connections.OutputConnections(conns, "XML", probe_xml)
    return _pids_by_conn(probe_xml)


def measure_and_attach(pairs, params):
    """Descend find_exactly from n_max to 2; each spot takes the first n that fits."""
    probe = params["probe_xml"]
    dist = float(params.get("distance", 5.0))
    n_max = int(params.get("n_max", 5))
    log = []
    pending = list(pairs)
    done = []
    for n in range(n_max, 1, -1):
        if not pending:
            break
        got = _attach([c for _, c in pending], n, dist, probe)
        ok, left = [], []
        for s, c in pending:
            (ok if got.get(c._id, (0, set()))[0] >= n else left).append((s, c))
        for s, c in ok:
            s["ansa_n"] = n
            s["plates_pid"] = sorted(got[c._id][1])
        log.append({"find_exactly": n, "distance": dist,
                    "attached": len(ok), "left": len(left)})
        print("  n=%d d=%s -> %d attached, %d left" % (n, dist, len(ok), len(left)))
        done.extend(ok)
        pending = left

    # the only failure worth a second distance: audit saw more plates than ANSA
    retry_d = float(params.get("retry_distance") or 0)
    if retry_d and pending:
        suspects = [(s, c) for s, c in pending if s["audit_n"] >= 2]
        if suspects:
            print("  retry %d leftovers at d=%s" % (len(suspects), retry_d))
            still = []
            for n in range(n_max, 1, -1):
                if not suspects:
                    break
                got = _attach([c for _, c in suspects], n, retry_d, probe)
                ok = [(s, c) for s, c in suspects if got.get(c._id, (0, set()))[0] >= n]
                for s, c in ok:
                    s["ansa_n"] = n
                    s["plates_pid"] = sorted(got[c._id][1])
                    s["distance_used"] = retry_d
                log.append({"find_exactly": n, "distance": retry_d,
                            "attached": len(ok), "left": len(suspects) - len(ok),
                            "retry": True})
                print("  retry n=%d d=%s -> %d attached" % (n, retry_d, len(ok)))
                done.extend(ok)
                suspects = [(s, c) for s, c in suspects if (s, c) not in ok]
            still = suspects
            pending = still
    return done, pending, log


def _num(v):
    """Nastran 8-column number: no `e`, exponent written as `7.85-9` like ANSA."""
    s = "%.6g" % float(v)
    s = s.replace("e-0", "-").replace("e+0", "+").replace("e-", "-").replace("e+", "+")
    if "e" in s:                       # last resort, keep it parseable
        s = s.replace("e", "")
    return s[:8]


def _mat_line(mid, e_mod, nu, rho):
    """One MAT1 line in 8-column fixed format (G left blank: NU governs)."""
    line = "MAT1    " + _num(mid).ljust(8) + _num(e_mod).ljust(8) + " " * 8 \
        + _num(nu).ljust(8) + _num(rho).ljust(8)
    return line.rstrip() + "\n"


def patch_weld_materials(nas_path, spec=None):
    """Append a MAT1 for every MID a PSOLID points at but the deck never wrote.

    ANSA creates the weld material while realising and leaves it out of the
    export, so `PSOLID` dangles at a MID that is not in the file - verified on
    the reference sample: PSOLID 9/10/11 against MAT1 1..8. Creating the MAT1
    through the API does not help either: an unreferenced material is dropped the
    same way (probe: CreateEntity gave id 3, export wrote only MAT1 1 and 2).

    So the deck is patched here, and the value is the weld material spec - steel
    by default - not whatever the model happened to hold. A MID that already has
    a MAT1 in the deck is never touched.
    """
    with open(nas_path, encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()
    mat_ids, solid_mids = set(), set()
    for ln in lines:
        head = ln[:8].strip().upper()
        if head == "MAT1":
            try:
                mat_ids.add(int(ln[8:16]))
            except ValueError:
                pass
        elif head == "PSOLID":
            try:
                solid_mids.add(int(ln[16:24]))
            except ValueError:
                pass
    missing = sorted(solid_mids - mat_ids)
    if not missing:
        return {"appended": [], "mids": sorted(mat_ids)}

    spec = dict(STEEL, **(spec or {}))
    e = float(spec.get("E", 210000.0))
    nu = float(spec.get("NU", 0.3))
    rho = float(spec.get("RHO", 7.85e-9))
    name = spec.get("name", "steel")

    new, described = [], []
    for mid in missing:
        new.append(_mat_line(mid, e, nu, rho))
        described.append({"mid": mid, "E": e, "NU": nu, "RHO": rho,
                          "material": name})
    out, done = [], False
    for ln in lines:
        if not done and ln[:8].strip().upper().startswith("ENDDATA"):
            out.extend(new)
            done = True
        out.append(ln)
    if not done:
        out.extend(new)
    with open(nas_path, "w", encoding="utf-8") as fh:
        fh.writelines(out)
    print("materials appended for MID %s" % missing)
    return {"appended": described, "mids": sorted(mat_ids | set(missing))}


def _read_mat(mat):
    try:
        v = base.GetEntityCardValues(DECK, mat, ["Name", "E", "NU", "RHO"]) or {}
    except Exception:  # noqa: BLE001
        return {}
    return v


def ensure_material(spec):
    """Find or create a MAT1 with this name and these values.

    `base.CreateEntity(deck, "MAT1")` does work (unlike CBAR/PBARL), and the
    values read back correctly - but **the material is not exported** unless a
    property points at it, and even then ANSA has been seen to leave it out. The
    exported deck is patched separately; this only fixes the model so the saved
    `.ansa` is self-consistent.
    """
    want = (spec.get("name") or "steel")
    for m in base.CollectEntities(DECK, None, "__MATERIALS__"):
        if (m._name or "").strip().lower() == want.lower():
            return m, False
    mat = None
    try:
        mat = base.CreateEntity(DECK, "MAT1")
    except Exception as exc:  # noqa: BLE001
        print("  ! CreateEntity MAT1 failed: %s" % exc)
    if mat is None:
        return None, False
    try:
        base.SetEntityCardValues(DECK, mat, {"Name": want, "E": float(spec["E"]),
                                            "NU": float(spec["NU"]),
                                            "RHO": float(spec["RHO"])})
    except Exception as exc:  # noqa: BLE001
        print("  ! set material values failed: %s" % exc)
    return mat, True


def _assign_material(prop, mat_id):
    """Point a PSOLID at a material; the field label differs between releases."""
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


def apply_weld_material(spec, before_ids):
    """Point every PSOLID created by the weld pass at the steel material."""
    solids = base.CollectEntities(DECK, None, "PSOLID")
    new = [p for p in solids if p._id not in before_ids]
    if not new:
        return {"weld_psolid": 0, "material": None}
    mat, created = ensure_material(spec)
    if mat is None:
        return {"weld_psolid": len(new), "material": None,
                "error": "could not create MAT1"}
    label = ""
    for p in new:
        label = _assign_material(p, mat._id) or label
    print("weld material: %s (id %s%s) on %d PSOLID via %r"
          % (spec.get("name"), mat._id, ", created" if created else "", len(new), label))
    return {"weld_psolid": len(new), "material_id": mat._id,
            "material_name": spec.get("name"), "created": created,
            "field": label, "values": _read_mat(mat)}




def _entities_by_part(kinds=("SOLID", "RBE3", "RBE2")):
    """{part id: [entities]} for the FE the weld pass just created.

    ANSA puts every realised spot in its own container part `CNCTN_PSW` whose id
    equals the connection id - so the connection id *is* the address of its
    elements. `CollectEntities(deck, None, "CNCTN_PSW")` answers 0 and
    `GetEntity(deck, "CNCTN_PSW", id)` answers None, so the only reliable route is
    `GetEntityPart(element)` walked once over each element type.
    """
    out = {}
    for kind in kinds:
        for el in base.CollectEntities(DECK, None, kind):
            part = None
            try:
                part = base.GetEntityPart(el)
            except Exception:  # noqa: BLE001
                continue
            pid = getattr(part, "_id", None)
            if pid is None:
                continue
            out.setdefault(pid, {"SOLID": [], "RBE3": [], "RBE2": [],
                                 "name": getattr(part, "_name", "")})[kind].append(el)
    return out


CONN_MAP_COLUMNS = (
    "conn_id", "conn_type", "source", "body", "plates",
    "x", "y", "z", "group", "layers", "dia", "rep",
    "bricks", "rbe3", "rbe2", "brick_eids", "rbe3_eids", "rbe2_eids")


def eid_ranges(ids):
    """`"1591943-1591945;1591950"` - sorted EIDs as inclusive ranges.

    `;` separates ranges, never `,`, so the field needs no CSV quoting and stays
    readable in Excel. Ranges because a 3T spot owns 2 bricks and 24 spiders, and
    listing 44 000 integers one per line is unreadable.
    """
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
    """Inverse of `eid_ranges`. Tolerates `1-3`, `5`, and a trailing `;`."""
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
    """Where the sidecar goes: explicit `conn_map`, else next to the deck.

    The map is the only thing that ties a deck element back to a connection after
    the elements are moved into `SPOT_WELD_<n>T` (a move that destroys the
    `part id == connection id` address). `conn_map: False` skips it.
    """
    want = params.get("conn_map")
    if want is False:
        return ""
    if isinstance(want, str) and want:
        return want
    out = params.get("export_nas")
    return (out[:-4] if out and out.lower().endswith(".nas") else out or "") + ".connections.csv" \
        if out else ""


def write_conn_map(rows, path):
    """One row per connection: which elements it produced, and where it came from."""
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


def _conn_row(s, group_name, solids, spiders, rbe2):
    """One sidecar row: the connection, where it came from, and its element ids."""
    c = s.get("center") or [None, None, None]
    return {
        "conn_id": s.get("conn_id"),
        "conn_type": "SpotweldPoint_Type",
        "source": s.get("source") or "",
        "body": (s.get("body") or "").strip(),
        # part codes from the audit, not the imported pids: a pid is only
        # meaningful inside the session that produced it
        "plates": "|".join(str(p) for p in (s.get("part_codes") or s.get("plates") or [])),
        "x": c[0], "y": c[1], "z": c[2],
        "group": group_name,
        "layers": s.get("ansa_n"),
        "dia": s.get("dia_used"),
        "rep": "RBE2" if s.get("rep_used") == "RBE2" else ("ACM" if solids else "none"),
        "bricks": len(solids), "rbe3": len(spiders), "rbe2": len(rbe2),
        "brick_eids": eid_ranges([el._id for el in solids]),
        "rbe3_eids": eid_ranges([el._id for el in spiders]),
        "rbe2_eids": eid_ranges([el._id for el in rbe2]),
    }


def group_by_layer(kept, params, spec):
    """One PSOLID and one ANSAPART per layer count: 2T, 3T, 4T, 5T.

    A spot weld stack is not one thing: a 3T joint is two bricks and three
    spiders, and leaving them all under one property makes the deck impossible to
    audit per joint type (and impossible to switch off a 4T pass on its own).
    Each group gets `<prefix>_<n>T` for both the property and the part, both
    pointing at the same steel material.

    The move is exact, not by distance: `GetEntityPart(solid)._id` equals the
    connection id, so every element is attributed to the spot that produced it.
    """
    if not params.get("group_parts", True) or not kept:
        return {}
    prefix = params.get("group_prefix") or "SPOT_WELD"
    by_part = _entities_by_part()
    mat, mat_created = ensure_material(spec)

    groups = {}
    for n in sorted({s["ansa_n"] for s, _ in kept}):
        name = "%s_%dT" % (prefix, n)
        prop = base.CreateEntity(DECK, "PSOLID", {"Name": name})
        part = base.CreateEntity(DECK, "ANSAPART", {"Name": name})
        groups[n] = {"name": name, "psolid": None if prop is None else prop._id,
                     "part": None if part is None else part._id,
                     "prop": prop, "part_ent": part, "solids": [], "rbe3": [],
                     "rbe2": [], "spots": 0, "acm_spots": 0, "rbe2_spots": 0}
        if prop is not None and mat is not None:
            _assign_material(prop, mat._id)
        if part is not None:
            try:
                base.SetEntityCardValues(DECK, part, {"Name": name})
            except Exception:  # noqa: BLE001
                pass

    missing, wrong = 0, []
    rows = []
    for s, _ in kept:
        g = groups.get(s["ansa_n"])
        if g is None:
            continue
        g["spots"] += 1
        own = by_part.get(s.get("conn_id"))
        if not own:
            missing += 1
            rows.append(_conn_row(s, "", [], [], []))
            continue
        solids, spiders = own["SOLID"], own["RBE3"]
        rbe2 = own.get("RBE2", [])
        if s.get("rep_used") == "RBE2" or (not solids and rbe2):
            g["rbe2_spots"] += 1           # the ACM pattern refused it; RBE2 is the weld
        else:
            g["acm_spots"] += 1
            expect = max(0, s["ansa_n"] - 1)
            if len(solids) != expect:
                wrong.append({"conn": s.get("conn_id"), "layers": s["ansa_n"],
                              "expected_bricks": expect, "found": len(solids)})
        if g["prop"] is not None:
            for el in solids:
                try:
                    base.SetEntityCardValues(DECK, el, {"PID": g["prop"]._id})
                except Exception:  # noqa: BLE001
                    pass
        g["solids"].extend(solids)
        g["rbe3"].extend(spiders)
        g["rbe2"].extend(rbe2)
        rows.append(_conn_row(s, g["name"], solids, spiders, rbe2))

    report = {"prefix": prefix, "material": None if mat is None else mat._id,
              "material_created": mat_created, "groups": {}, "spots_without_fe": missing,
              "brick_count_mismatch": wrong[:50],
              "brick_count_mismatch_total": len(wrong)}
    for n, g in groups.items():
        moved = 0
        if g["part_ent"] is not None:
            for ents in (g["solids"], g["rbe3"], g["rbe2"]):
                if ents:
                    try:
                        base.AddToModelContainer(g["part_ent"], ents)
                        moved += len(ents)
                    except Exception as exc:  # noqa: BLE001
                        print("  ! move to %s failed: %s" % (g["name"], exc))
        report["groups"]["%dT" % n] = {"name": g["name"], "spots": g["spots"],
                                       "acm_spots": g["acm_spots"],
                                       "rbe2_spots": g["rbe2_spots"],
                                       "bricks": len(g["solids"]),
                                       "rbe3": len(g["rbe3"]), "rbe2": len(g["rbe2"]),
                                       "moved": moved,
                                       "psolid": g["psolid"], "part": g["part"]}
        print("  %-12s %4d spots (%d ACM / %d RBE2)  %4d bricks  %5d rbe3  %3d rbe2"
              % (g["name"], g["spots"], g["acm_spots"], g["rbe2_spots"],
                 len(g["solids"]), len(g["rbe3"]), len(g["rbe2"])))

    path = conn_map_path(params)
    if path:
        report["conn_map"] = write_conn_map(rows, path)
        report["conn_map"]["with_fe"] = sum(
            1 for r in rows if (r["bricks"] or r["rbe3"] or r["rbe2"]))
        print("conn map: %d rows, %d with FE -> %s"
              % (len(rows), report["conn_map"]["with_fe"], path))
    else:
        report["conn_map"] = {"path": "", "rows": len(rows), "with_fe": 0}

    # the ANSA-created property is empty now; leaving it exports a PSOLID with no
    # elements, which reads like a weld that produced nothing
    for p in base.CollectEntities(DECK, None, "PSOLID"):
        if p._id in {g["psolid"] for g in groups.values()}:
            continue
        if not base.CollectEntities(DECK, p, "SOLID"):
            pid = p._id
            try:
                base.DeleteEntity(p)
                report.setdefault("deleted_empty_psolid", []).append(pid)
            except Exception:  # noqa: BLE001
                pass
    return report


def count_type(t):
    try:
        return len(base.CollectEntities(DECK, None, t))
    except Exception:  # noqa: BLE001
        return 0


def free_grids():
    used = set()
    for t, fields in (("SHELL", ("G1", "G2", "G3", "G4")),
                      ("SOLID", ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8")),
                      ("CBAR", ("GA", "GB")), ("CBEAM", ("GA", "GB")),
                      ("RBE2", ("GN",)), ("RBE3", ("GN",))):
        for el in base.CollectEntities(DECK, None, t):
            try:
                vals = el.get_entity_values(DECK, list(fields))
            except Exception:  # noqa: BLE001
                continue
            for x in (vals or {}).values():
                if hasattr(x, "_id"):
                    used.add(x._id)
                elif isinstance(x, int) and x > 0:
                    used.add(x)
    ids = {g._id for g in base.CollectEntities(DECK, None, "GRID")}
    return len(ids), len(ids - used)


def realize(pairs, rep, settings, fallback_rep="", settings_material=None):
    """One ACM pass, then a fallback pass for the welds the pattern refused.

    The FE name passed to `RealizeConnections` is **ignored for spot welds** on
    24.1.2: `{"SpotweldPoint_Type": "ZZZ_NONSENSE"}` produces exactly the same
    elements as `"RBE3-HEXA-RBE3"`. The switch that works is the session-global
    `connections.SetDefault(("SpotweldPoint_Type", rep))`, which is why the rep
    is set here and not in the parameters dict.
    """
    if not pairs:
        return {"realized": 0}
    for key, val in (settings or {}).items():
        try:
            connections.SetDefault((key, val))
        except Exception as exc:  # noqa: BLE001
            print("  ! SetDefault %s=%s failed: %s" % (key, val, exc))
    try:
        connections.SetDefault(("SpotweldPoint_Type", rep))
    except Exception as exc:  # noqa: BLE001
        print("  ! SetDefault SpotweldPoint_Type=%s failed: %s" % (rep, exc))
    conns = [c for _, c in pairs]
    before = {t: count_type(t) for t in ("RBE2", "RBE3", "SOLID", "SHELL")}
    psolid_before = {p._id for p in base.CollectEntities(DECK, None, "PSOLID")}
    n = connections.RealizeConnections(conns, {"SpotweldPoint_Type": rep})
    after = {t: count_type(t) for t in ("RBE2", "RBE3", "SOLID", "SHELL")}
    delta = {t: after[t] - before[t] for t in before}
    print("realized %s/%s with %s  delta %s" % (n, len(pairs), rep, delta))
    report = {"realized": n, "attempted": len(pairs), "rep": rep,
              "delta": delta, "before": before, "after": after}
    if settings_material:
        report["weld_material"] = apply_weld_material(settings_material, psolid_before)

    without = []
    for s, c in pairs:
        try:
            ok = bool(connections.GetFirstFeRep(c))
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            without.append((s, c))
    report["left_without_fe"] = len(without)
    print("without FE after %s: %d" % (rep, len(without)))

    if without and fallback_rep:
        try:
            connections.SetDefault(("SpotweldPoint_Type", fallback_rep))
        except Exception as exc:  # noqa: BLE001
            print("  ! SetDefault fallback failed: %s" % exc)
        b2 = {t: count_type(t) for t in ("RBE2", "RBE3", "SOLID", "SHELL")}
        n2 = connections.RealizeConnections([c for _, c in without],
                                            {"SpotweldPoint_Type": fallback_rep})
        a2 = {t: count_type(t) for t in ("RBE2", "RBE3", "SOLID", "SHELL")}
        d2 = {t: a2[t] - b2[t] for t in b2}
        for s, c in without:
            try:
                s["fe"] = bool(connections.GetFirstFeRep(c))
            except Exception:  # noqa: BLE001
                s["fe"] = None
            s["rep_used"] = fallback_rep if s["fe"] else None
        report["fallback"] = {"rep": fallback_rep, "attempted": len(without),
                              "realized": n2, "delta": d2}
        print("fallback %s: %d/%d realized  delta %s"
              % (fallback_rep, n2, len(without), d2))
    return report


def run(params):
    report = {}
    report["assembled"], pid_part = assemble(params)

    spots, skipped = load_spots(params)
    report["spots_in_scope"] = len(spots)
    report["spots_skipped_no_plate"] = skipped
    by_audit = {}
    for s in spots:
        by_audit.setdefault(s["audit_n"], []).append(s)
    report["audit_by_layer"] = {str(k): len(v) for k, v in sorted(by_audit.items())}
    print("spots in scope: %d (audit %s), skipped no plate: %d"
          % (len(spots), report["audit_by_layer"], skipped))

    default_dia = float((params.get("diameters") or {}).get("default", DEFAULT_DIAMETER))
    pairs, fails = make_points(spots, default_dia,
                               bool(params.get("use_measured_diameter", False)))
    dia_hist = {}
    for s, _ in pairs:
        k = "%.1f" % s["dia_used"]
        dia_hist[k] = dia_hist.get(k, 0) + 1
    report["diameter"] = dia_hist
    report["diameter_source"] = "default" if not params.get("use_measured_diameter") else "cad"
    print("diameter on card: %s (source %s)" % (dia_hist, report["diameter_source"]))

    kept, leftovers, log = measure_and_attach(pairs, params)
    report["attach_log"] = log
    report["connections_kept"] = len(kept)
    for s, _ in kept:
        s["plates"] = [pid_part.get(p, "pid:%s" % p) for p in s.get("plates_pid", [])]
    ansa_hist = {}
    for s, _ in kept:
        ansa_hist[str(s["ansa_n"])] = ansa_hist.get(str(s["ansa_n"]), 0) + 1
    report["ansa_by_layer"] = ansa_hist
    # disagreements, kept separate: over-count from the ball vs a lost plate
    over = [s for s, _ in kept if s["audit_n"] > s["ansa_n"]]
    under = [s for s, _ in kept if s["audit_n"] < s["ansa_n"]]
    report["audit_overcount"] = len(over)
    report["ansa_found_more"] = len(under)
    print("kept %d  ansa layers %s  (ball over-count %d, ansa found more %d)"
          % (len(kept), ansa_hist, len(over), len(under)))

    report["connections_failed"] = len(leftovers) + len(fails)
    report["failed"] = [dict(s, error="no exact layer count found") for s, _ in leftovers][:300] + fails[:100]

    if params.get("realize", True):
        weld_mat = dict(STEEL, **(params.get("weld_material") or {}))
        report["realize"] = realize(kept, params.get("rep", "RBE3-HEXA-RBE3"),
                                    params.get("settings") or {},
                                    params.get("fallback_rep", "RBE2"),
                                    weld_mat)
        report["groups"] = group_by_layer(kept, params, weld_mat)
        if isinstance(report["groups"], dict):
            report["conn_map"] = report["groups"].get("conn_map")
        grids, free = free_grids()
        report["GRID"] = grids
        report["GRID_free"] = free
        print("grids %d, free %d" % (grids, free))
        with_fe = 0
        for s, c in kept:
            if "fe" not in s:
                try:
                    s["fe"] = bool(connections.GetFirstFeRep(c))
                except Exception:  # noqa: BLE001
                    s["fe"] = None
            with_fe += 1 if s["fe"] else 0
        report["with_fe_rep"] = with_fe
        report["without_fe_rep"] = len(kept) - with_fe
        by_rep = {}
        for s, _ in kept:
            k = s.get("rep_used") or ("none" if not s.get("fe") else params.get("rep", "RBE3-HEXA-RBE3"))
            by_rep[k] = by_rep.get(k, 0) + 1
        report["by_rep"] = by_rep
        print("connections with FE: %d, without: %d, by rep %s"
              % (with_fe, len(kept) - with_fe, by_rep))

        if params.get("export_nas"):
            out = params["export_nas"]
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
            base.OutputNastran(out)
            report["export_nas"] = out
            report["export_bytes"] = os.path.getsize(out) if os.path.isfile(out) else 0
            if params.get("patch_materials", True):
                report["materials"] = patch_weld_materials(out, weld_mat)
                print("deck materials: %s" % report["materials"]["appended"])
        if params.get("save_ansa"):
            base.SaveAs(params["save_ansa"])
            report["save_ansa"] = params["save_ansa"]

    report["spots"] = [dict(s) for s, _ in kept]
    if params.get("out_json"):
        with open(params["out_json"], "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        print("wrote " + params["out_json"])
    return report


# No default paths: a bare exec() used to weld the reference model's folders.
_SPOT_REQUIRED = ("nas_dir", "spots_json", "probe_xml")
if globals().get("_SPOT_AUTORUN", True):
    _P = globals().get("PARAMS")
    if not _P:
        raise RuntimeError(
            "MCP_PRECONDITION: spot_build: PARAMS is empty - set PARAMS = {...} "
            "before exec(), or set _SPOT_AUTORUN = False and call run(PARAMS). "
            "Required keys: " + ", ".join(_SPOT_REQUIRED))
    _missing = [k for k in _SPOT_REQUIRED if k not in _P]
    if _missing:
        raise RuntimeError("MCP_PRECONDITION: spot_build: PARAMS is missing %s"
                           % ", ".join(_missing))
    RESULT = run(_P)
else:
    RESULT = None
