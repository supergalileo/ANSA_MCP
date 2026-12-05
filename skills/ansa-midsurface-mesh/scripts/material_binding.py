"""Bind the project's material to a part and prove it survived the export.

`process_part.py` used to export whatever MAT1 the CATPart import happened to
create. On the B004 pilot the imported placeholder carried `NU = 0.30` while the
frozen material sheet said `0.29` - a 3.45% error that no shell count, edge
length or MAT1-exists check could see.

Two halves:

    bind()        inside ANSA: write E/NU/RHO into the MAT1 the part's PSHELL
                  already points at, name it, clear the redundant G
    verify()      after export: read the .nas back and compare, using
                  `nas_checks.material_failures`

The values are raw ANSA/Nastran units. Nothing is converted here, and there is no
fallback to import defaults: no spec for the part means the part is refused, not
exported with a guessed material.

Map format (JSON, or the same dict inline as `PARAMS["materials"]`):

    {"by_part_code": {
        "A0071800068": {"name": "STEEL_DP780", "E": 210000,
                        "NU": 0.29, "RHO": 7.85e-9,
                        "source": "materials.json#A0071800068"}}}

A flat `{"A0071800068": {...}}` is accepted too. A `"*"` entry acts as the default
only when `allow_default` is set explicitly - it is off, because a wildcard
material is exactly the import default this module exists to avoid.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os

FIELDS = ("E", "NU", "RHO")


class MaterialBindingError(ValueError):
    """The material cannot be bound or proved."""


# ----------------------------------------------------------------------- load
def _module(name):
    """Load a sibling script without assuming `sys.path` contains this folder."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location("ansa_" + name, path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load %s from %s" % (name, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_map(params):
    """Return {part_code: spec} or {} when the project has no material map."""
    raw = params.get("materials")
    path = params.get("material_map")
    if raw is None and path:
        if not os.path.isfile(path):
            raise MaterialBindingError("material_map not found: %s" % path)
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as exc:
            raise MaterialBindingError("material_map unreadable: %s" % exc)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise MaterialBindingError("material map must be an object")
    if "by_part_code" in raw:
        raw = raw["by_part_code"]
        if not isinstance(raw, dict):
            raise MaterialBindingError("by_part_code must be an object")
    clean = {}
    for code, spec in raw.items():
        if not isinstance(spec, dict):
            raise MaterialBindingError("material for %s must be an object" % code)
        clean[str(code)] = spec
    if not clean:
        raise MaterialBindingError("material map is empty")
    return clean


def spec_for(mapping, part_code):
    """Exact part code only. No fuzzy match, no wildcard unless asked for."""
    if part_code in mapping:
        return mapping[part_code]
    if "*" in mapping and mapping.get("_allow_default"):
        return mapping["*"]
    return None


def validate_spec(spec, part_code=""):
    """Raise on anything that cannot be compared numerically later."""
    label = part_code or "material"
    if not isinstance(spec, dict):
        raise MaterialBindingError("%s: spec must be an object" % label)
    values = {}
    for field in FIELDS:
        value = spec.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MaterialBindingError("%s: %s must be a number" % (label, field))
        value = float(value)
        if not math.isfinite(value):
            raise MaterialBindingError("%s: %s must be finite" % (label, field))
        values[field] = value
    if values["E"] <= 0:
        raise MaterialBindingError("%s: E must be positive" % label)
    if values["RHO"] <= 0:
        raise MaterialBindingError("%s: RHO must be positive" % label)
    if not -1.0 < values["NU"] < 0.5:
        raise MaterialBindingError("%s: NU must be between -1 and 0.5" % label)
    values["name"] = spec.get("name") or ""
    values["source"] = spec.get("source") or ""
    return values


# ----------------------------------------------------------------------- bind
def _referenced_mids(deck, pids, base_api):
    mids = set()
    for pid in pids:
        entity = base_api.GetEntity(deck, "PSHELL", int(pid))
        if entity is None:
            continue
        card = base_api.GetEntityCardValues(
            deck, entity, ["MID1", "MID2", "MID3", "MID4"])
        for field in ("MID1", "MID2", "MID3", "MID4"):
            value = card.get(field)
            try:
                mid = int(float(value))
            except (TypeError, ValueError):
                mid = 0
            if mid:
                mids.add(mid)
    return mids


def bind(deck, pids, spec, base_api):
    """Write the spec into the MAT1 the part already references; return read-back.

    Raises MaterialBindingError when the part references zero or several MAT1
    entities - either case means "which material is this?" cannot be answered.
    """
    values = validate_spec(spec)
    mids = _referenced_mids(deck, pids, base_api)
    if not mids:
        raise MaterialBindingError("PSHELL 没有引用任何 MAT1")
    if len(mids) > 1:
        raise MaterialBindingError(
            "PSHELL 引用了 %d 个 MAT1（%s），不能确定绑哪个"
            % (len(mids), ", ".join(str(m) for m in sorted(mids))))
    mid = mids.pop()
    material = base_api.GetEntity(deck, "MAT1", mid)
    if material is None:
        raise MaterialBindingError("MAT1 %s 不存在" % mid)

    card = {"DEFINED": "YES", "E": values["E"], "NU": values["NU"],
            "RHO": values["RHO"]}
    if values["name"]:
        card["Name"] = values["name"]
    base_api.SetEntityCardValues(deck, material, card)
    # A non-zero G overrides E/NU in some solvers; clear it so NU stays authoritative.
    try:
        base_api.SetEntityCardValues(deck, material, {"G": 0.0})
    except Exception:
        pass

    readback = base_api.GetEntityCardValues(
        deck, material, ["E", "NU", "RHO", "G", "Name"])
    problems = []
    for field in FIELDS:
        try:
            back = float(readback.get(field))
        except (TypeError, ValueError):
            back = None
        if back is None or abs(back - values[field]) > max(1e-12, 1e-9 * abs(values[field])):
            problems.append("%s 写入后回读为 %s，期望 %s"
                            % (field, readback.get(field), values[field]))
    if values["name"] and (readback.get("Name") or "") != values["name"]:
        problems.append("Name 回读为 %r" % readback.get("Name"))
    if problems:
        raise MaterialBindingError("；".join(problems))
    return {"mid": mid, "name": values["name"], "E": values["E"],
            "NU": values["NU"], "RHO": values["RHO"], "G": readback.get("G")}


# --------------------------------------------------------------------- verify
def verify(path, spec):
    """Read the exported deck back; return (ok, failures, mesh facts)."""
    nas_checks = _module("nas_checks")
    expected = validate_spec(spec) if spec else None
    result = nas_checks.validate(path, expected_material=expected)
    return result["ok"], result["failures"], result["mesh"]
