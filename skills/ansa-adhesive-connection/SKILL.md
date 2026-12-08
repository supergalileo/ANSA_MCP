---
name: ansa-adhesive-connection
description: Build adhesive connections in ANSA from adhesive-face CAD bodies (胶带/结构胶/玻璃胶/隔震胶), as adhesive bonds — a hexa brick chain with an RBE3 spider on each plate — with the brick thickness following the shell gap, an adhesive material on every PSOLID, and one property/part per adhesive class. Reads the adhesive library, picks the two plates on each side of each bead, writes the connectivity explicitly, realises AdhesiveFace_RBE3_HEXA_RBE3, and reports every bond that collapsed or could not reach two plates. Use for requests such as "胶粘连接", "结构胶/玻璃胶/隔震胶建出来", "胶层用 RBE3+六面体", "胶厚按 shell gap", "adhesive bond", "glue line FE", "bond panels with adhesive", or whenever a BIW shell model needs its adhesive beads turned into solver-ready joints without sharing nodes.
agent_created: true
---

# ANSA adhesive connections (hexa + RBE3)

Turn the adhesive library into solver-ready bonds: one connection per adhesive
body, **exactly two plates** attached, bricks whose thickness is the shell gap,
an adhesive material on every property, and one property/part per adhesive class.

> **Naming.** This skill is **adhesive**, not "ACM". ACM is the spot-weld term
> (`ansa-spot-weld`); writing glue lines as ACM in reports and decks has already
> caused confusion here, so the words to use are *adhesive / 胶粘 / 胶层 / 胶接*.

## What the result must contain

- **one `AdhesiveFace_Type` connection per adhesive body**, built from the body's
  own faces
- **exactly two plates named**, one on each side of the bead — the manager bonds
  two and silently drops a third
- **`CHEXA` bricks through the joint and an `RBE3` spider on each plate**
- **brick thickness = the shell gap** (`SpecifyGap` empty, `ForceGap` false), so
  no hand-entered adhesive thickness is invented — except where the gap collapses
  to zero, and those are **forced to `force_gap` (0.3 mm) and reported**
- **adhesive material on every `PSOLID`** — ANSA creates it and then leaves it out
  of the export, so the deck is patched afterwards
- **one property and one part per class**: `ADH_STRUCT`, `ADH_PATCH`, `ADH_FOAM`
- **every body accounted for**: bonded, one-side, floating, or failed with the
  reason
- **a connection sidecar next to the deck** (`<deck>.connections.csv`): one row
  per bond with the CAD body name, the two plate pids and the element ids it
  produced. It is collected **after** the forced-thickness pass, because
  `EraseConnectionFeRep` + re-realise hands out new element ids

## Is there 结构胶 / 玻璃胶 / 隔震胶 in the data?

**No labels exist.** Checked three ways on the reference library: the CATPart
nomenclature is only `胶接连接参考源_xxx`, the bodies are named `SHELL52` /
`MSBR1`, and nothing in the binary carries a type word. So the class has to be
**measured**, and only three families separate cleanly:

| measured class | rule | count | size signature |
|---|---|---|---|
| `foam` (隔震胶/阻尼) | name contains `FOAM` | 42 | 56 mm wide, 24 600 mm² |
| `struct` (结构胶条) | narrow and long (≤15 mm wide, ≥30 mm long) | 403 | 8–15 mm wide, 100+ mm |
| `patch` (胶块) | everything else | 448 | short or wide blocks |

玻璃胶 cannot be identified from this library: it would have to be "the beads
that sit on the glass", and the five glass parts are not meshed in the 553-part
set (they are non-sheet, unmeshed). Such beads land in `patch` and are reported
as such — do not claim a glass-adhesive group exists. If a project supplies a
type table, pass it as `class_overrides` (pid → class) and the grouping follows it.

## Topology

```
plate A ──RBE3 spider──┐
                       ├── CHEXA chain (thickness = shell gap) ── RBE3 spider ── plate B
plate A ──RBE3 spider──┘
```

## Workflow

```
scripts/adh_audit.py    plates per body + class,      offline, no licence
scripts/adh_build.py    attach + realise + material,  INSIDE ANSA
scripts/adh_verify.py   deck gates + brick thickness, offline
```

### 0. Audit first (offline, seconds)

```bash
python scripts/adh_audit.py --conn _connections.json --nas-dir 07_网格 \
    --radius 8 --out _adh_audit.json
```

`_connections.json` comes from `ansa-spot-weld/scripts/spot_extract.py`, which
scans the connection library once for every joint type — adhesive bodies are the
ones tagged `ADHESIVE`.

Per body: the two plates **on opposite sides** (an angle ≥120° between the two
vectors is preferred over raw distance), the node-sampled gap, further plates in
range, and the measured class. On the reference model at r = 8 mm: 403 bonded,
82 one-side, 408 floating — the floating ones sit 9–34 mm from any meshed node,
i.e. their partner plates are not in the 540-part set.

Reference run (553-part BIW, r = 8 mm): 893 adhesive bodies, **403 bonded**
(273 struct / 127 patch / 3 foam), 82 one-side, 408 floating.

The audit's `gap_mm` is **biased high** by the 5 mm mesh (nearest-node distance
includes in-plane offset), so it is a sanity hint only. The real thickness is
whatever the bricks measure after realisation.

### 1. Build

```python
PARAMS = {
    "catpart":    r"D:/case/R001_ADHESIVE.CATPart",
    "audit_json": r"D:/case/_adh_audit.json",
    "nas_dir":    r"D:/case/mesh",
    "rep":        "AdhesiveFace_RBE3_HEXA_RBE3",
    "material":   {"name": "adhesive", "E": 2000.0, "NU": 0.4, "RHO": 1.2e-9},
    "group_parts": True, "group_prefix": "ADH",
    "probe_xml":  r"D:/case/_adh_conns.xml",
    "export_nas": r"D:/case/adh_bond.nas",
    "out_json":   r"D:/case/_adh_build.json",
}
exec(open(r"<skill>/scripts/adh_build.py", encoding="utf-8").read(), globals())
RESULT
```

`limit` caps the body count for a first look; `parts` is not used — the plates
come from the audit. `conn_map` overrides where the connection sidecar goes
(`False` skips it); by default it is written next to `export_nas`.

### 1b. Collapsed bricks are forced, and always reported

Where the two mid-surfaces coincide the followed gap is zero and the brick is
degenerate. Those bonds get a **second pass**: `EraseConnectionFeRep` on the
collapsed subset only, then `SpecifyGap = force_gap` (default 0.3 mm) plus
`ForceGap = true`, and re-realise. Everything else keeps its measured gap.

This is a modelling decision, so the run always says it out loud:

```
!! 6 of 20 bonds realised with a collapsed brick (thickness < 0.010 mm); forcing 0.30 mm
forced 6 bonds to 0.30 mm; after the pass 0 still under 0.010 mm, thickness median 0.49
```

`report["collapsed"]` carries `collapsed_before` / `collapsed_conn_ids` /
`realized` / `collapsed_after` / `thickness_after`. **Quote those numbers when
reporting to the user** — a forced thickness means the deck no longer says "the
gap here is whatever the geometry is". Bonds that resist even the forced pass stay
listed in `still_collapsed_ids`.

`SpecifyGap` is a session-wide pattern default, which is why this cannot be folded
into the main call: one call cannot both follow the gap and force it.

### 2. Verify

```bash
python scripts/adh_verify.py adh_bond.nas --out _verify.json \
    --map adh_bond.connections.csv
```

Blocking gates: material closure, at least one solid, well-formed solids, no
zero-volume solid, no free grid, and with `--map` the sidecar must describe
exactly the deck. Reported but not blocking: brick thickness distribution and the
count of collapsed (<0.01 mm) bricks.

**`CPENTA` counts as a solid.** ANSA writes a brick whose two faces coincide as a
6-node wedge, so the deck's brick count is `CHEXA + CPENTA`. On the 553-part run
that was 4 168 + 2 313 = 6 481: reading only `CHEXA` makes the deck look like it
lost a third of its bricks, and leaves every wedge outside the gates. A wedge is
not a defect - median volume 24.8 mm3 - so what is checked instead is volume,
since the across-the-brick node-pair distance is 0 on the edge where a wedge
closes. A **zero-volume** solid now blocks.

## Parameters

| key | default | meaning |
|---|---|---|
| `catpart` / `audit_json` / `nas_dir` / `probe_xml` | — | library file, audit JSON, decks, XML scratch |
| `rep` | `"AdhesiveFace_RBE3_HEXA_RBE3"` | FE representation — **underscores**, not hyphens |
| `material` | `{"name":"adhesive","E":2000,"NU":0.4,"RHO":1.2e-9}` | put on every weld `PSOLID` and patched into the deck |
| `group_parts` / `group_prefix` | True / `"ADH"` | one `PSOLID` + `ANSAPART` per class |
| `force_collapsed` | True | second pass for zero-thickness bonds; False = report only |
| `force_gap` | 0.3 | thickness given to those bonds, mm |
| `collapse_threshold` | 0.01 | a brick thinner than this counts as collapsed |
| `limit` | 0 (all bonded) | cap for a first run |
| `conn_map` | next to `export_nas` | connection sidecar path; `False` skips it |
| `export_nas` / `save_ansa` / `out_json` | — | outputs |
| `radius` (audit) | 6.0 → use 8 on vehicle scale | ball for the plate search |

## Rules that make or break the bond

1. **Two plates, chosen offline.** `AdhesiveFace_Type` bonds exactly two; a third
   connectivity string is dropped without a word. Pick the pair by side, not by
   distance.
2. **Write the connectivity yourself.** `AutoSetConnectivityInConnections` does
   not support adhesive faces: it attaches the adhesive body's *own* pid. Build
   the strings from part entities — `EntsToConnectivityString` answering `-6` is
   the "no module id" sentinel, and the manager still resolves it to the part.
3. **The representation name uses underscores** (`AdhesiveFace_RBE3_HEXA_RBE3`);
   the hyphenated `RBE3-HEXA-RBE3` belongs to spot welds.
4. **`SetDefault` is the switch**, not the dict passed to `RealizeConnections` —
   the same trap as spot welds.
5. **Do not touch `SpecifyGap`** if the thickness must follow the shell gap.
6. **Patch the adhesive material into the deck**; the model-side material is
   dropped by the export.
7. **Faces must be captured before the decks are merged.** `base.Open` replaces
   the database, so the library is opened first and its faces survive
   `InputNastran`.

## Traps that cost hours (verified on 24.1.2)

| trap | fact |
|---|---|
| three connectivity strings, two pids | verified: passing 3 parts for a 3-plate stack produced a group with 2 pids; the third is discarded. Model multi-plate bonds as pairwise connections. |
| `AutoSetConnectivityInConnections` on `AdhesiveFace_Type` | attaches the adhesive's own pid (the face's property) and nothing else — the XML shows one pid, and the brick is built into a self-connection. |
| connectivity string `-6` looks broken | it is the sentinel for "part has no module id"; `CreateConnectionFace` still resolves it to the right pid. Never conclude from the string that the part is wrong. |
| `CreateCurvesAtTubesCenterLine` on adhesive bodies | returns an **empty dict** — adhesive bodies are open shells (5–7 faces), not tubes. There is no ready-made centreline. |
| `CurvesFromEntities` on a bead | returns 45–55 per-face fragments; the longest is far shorter than the bead (194 mm on a 526 mm body), so stitching "the two long rails" silently produces a wrong midline. This is why the face representation is used. |
| the representation name | `AdhesiveFace_RBE3_HEXA_RBE3` (underscores). The hyphen spelling that works for spot welds does not exist here. |
| a zero-thickness brick | the two mid-surfaces coincide, so the followed gap is 0; the brick is degenerate. Handled by a second pass (`EraseConnectionFeRep` + `SpecifyGap`/`ForceGap`), and the count is always reported. |
| `SpecifyGap` cannot be applied selectively | it is a session-wide pattern default: setting it changes every later realisation. Hence the two-pass design — the first pass follows the gap, only the collapsed subset is erased and re-realised with the forced value. |
| free nodes after realisation | inserting the brick's nodes splits plate shells; the free-node gate is the fastest way to see a spider that ties nothing. |

## Verification

Before the build call `ansa_snapshot("pre_adh")`; afterwards `ansa_diff("pre_adh")`
shows the bricks and spiders added, and `ansa_verify("counts,native")` runs ANSA's
own connection check (codes `E3881` thickness, `E3877` outer-part distance).

| gate | expectation |
|---|---|
| connection count | every bonded body produced exactly one connection |
| part count | every kept connection names 2 pids in the XML |
| bricks | `CHEXA` non-zero, and per bond ≈ segments along the bead |
| thickness | median ≈ the shell gap (reference model: 1.3 mm, p90 2.3 mm); collapsed bricks listed |
| material | every `PSOLID` MID has a `MAT1`, and the adhesive one carries E/NU/RHO |
| grouping | `ADH_STRUCT` / `ADH_PATCH` / `ADH_FOAM` each own a `PSOLID` and an `ANSAPART` |
| free grids | **0** |
| collapsed bricks | counted before and after the forced pass; `collapsed_after` should read 0, and `thickness_after` ≈ `force_gap` |

Reference numbers, 403 bonded bodies on the 553-part BIW (359 bonds realised):
`CHEXA 4 969`, `RBE3 15 739`, `RBE2 217` fallback, `PSOLID` 3 (ADH_STRUCT /
ADH_PATCH / ADH_FOAM), adhesive `MAT1` patched in, free grids 0, brick thickness
median **0.56 mm** (p90 2.69), **676 bricks collapsed** because the two
mid-surfaces coincide there — reported, not hidden.

## Reporting

Three claims, kept apart: the connection exists with two plates; the bond
produced elements; the bond is engineering-valid. An adhesive bond is a stiffness
representation with the adhesive's E — it is not a failure model, and the
collapsed bricks must be named rather than counted as success.

## Bundled resources

- `scripts/adh_audit.py` — plates per body, class, node-sampled gap (offline).
- `scripts/adh_build.py` — explicit connectivity, realisation, material, grouping, export.
- `scripts/adh_verify.py` — deck gates plus brick-thickness distribution (offline).
- `tests/` — offline: audit pairing and class rules, deck gates and thickness.
