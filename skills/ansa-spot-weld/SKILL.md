---
name: ansa-spot-weld
description: Build spot welds in ANSA from weld-nugget geometry and independently meshed plates, as ACM (hexa brick + RBE3 spider) with a per-spot layer count. Reads the connection library (one CAD body per nugget), measures how many plates each nugget actually crosses, attaches exactly that many parts per spot, realises the ACM representation, and reports every spot that had to fall back to RBE2. Use for requests such as "焊点用 ACM 建出来", "焊点六面体加 RBE3", "两层焊/三层焊/四层焊", "按焊点信息生成焊点连接", "spot weld as ACM", "3T / 4T spot welds", "nugget + RBE3", "把焊球连到钣金上", or whenever a BIW shell model needs its spot welds made solver-ready without sharing nodes. Also use it when a spot weld is wrong because only two plates were attached to a three-plate stack, or because the weld carries no element at all.
agent_created: true
---

# ANSA spot welds as ACM (hexa + RBE3)

Turn a connection library plus a folder of independently meshed plates into
solver-ready spot welds: one connection per nugget, **one hexa per plate gap**,
one RBE3 spider per plate, and an exact part count per spot.

## What the result must contain

- **one `SpotweldPoint_Type` connection per nugget**, at the nugget centre, with
  the nugget diameter on the card (`D`) — **6 mm by default**, because the CAD
  body is an 8×8×8 mm modelling block, not the weld the engineer specified
- **exactly as many parts named as the weld really crosses** — 2 for a 2T, 3 for
  a 3T, 4 for a 4T. Not "at least two"
- **one `CHEXA` per plate gap**: a 2T weld has 1 brick, a 3T has 2, a 4T has 3
- **one property and one part per layer count** — `SPOT_WELD_2T`, `SPOT_WELD_3T`,
  `SPOT_WELD_4T`, each with its own `PSOLID` (all pointing at steel) and its own
  `ANSAPART`, so a joint type can be audited, switched off or re-meshed on its own.
  Welds that had to fall back to RBE2 go into the **same** layer group: they are a
  representation, not a different joint
- **an RBE3 spider on every plate**, so the brick is tied to the plate mesh
  rather than floating
- **`PSOLID` material present in the exported deck and it is steel** — ANSA
  creates the weld material while realising and then leaves it out of the export;
  a material created through the API is dropped the same way, so the deck is
  patched after export
- **no grid used by nothing** — a floating node is a singular DOF
- **every spot accounted for**: either ACM, or a named RBE2 fallback, or listed
  as unattachable with the count it actually got
- **a connection sidecar next to the deck** (`<deck>.connections.csv`): one row
  per connection with the element ids it produced. Without it the deck cannot be
  traced back: grouping moves the elements into `SPOT_WELD_<n>T`, and after that
  move `GetFirstFeRep(connection)` returns **None** and no part carries the
  connection id any more (verified on the 4 734-spot run)

A weld that realises nothing is not a weld. `RealizeConnections` returns a
number and does not tell you which connection it skipped — read it back.

## When to use

A shell model whose plates were meshed **independently** (no shared nodes), and
whose joints exist as nugget bodies in a CAD connection library. The nuggets may
be cubes, cylinders or spheres; what matters is that they are closed bodies at
the weld position.

Not for: seam welds and beads (use `ansa-seam-weld`), adhesive
(`AdhesiveLine_Type`), bolts (`ansa-bolt-connection`), or a model whose plates
already share nodes.

## The layer count — the one thing that decides the job

**The layer count is a property of the plates, not of the nugget.** On the BIW
reference library every weld is a single 8×8×8 mm cube, and nearest nugget
centres are 15 mm apart, so a 3T weld is *not* three stacked bodies. Nothing in
the CAD encodes the stack.

Two measurements are therefore needed, and only the second is authoritative:

| source | how | trust |
|---|---|---|
| `spot_audit.py` | plates with a node inside a ball of `radius` | pre-filter only, **over-counts** |
| ANSA, this skill | `AutoSetConnectivityInConnections` projected along the weld axis, descending `find_exactly` | authoritative |

The ball over-counts because it has no direction: a stiffener 6 mm away in the
plane is not a third plate. Measured on the reference sample: 11 spots read 4
plates in the ball, ANSA found 3.

So the build **descends** `find_exactly` from `n_max` to 2:

```
n=5  "Less than 5 parts found"  -> carry to the next round
n=4  "Less than 4 parts found"  -> carry
n=3  attached                    -> this spot is 3T, stop
```

Descending order makes the over-count self-correcting: a real 4-plate spot fails
at 5 and attaches at 4, so it never gets forced into a 3T group. `find_exactly=0`
does **not** mean "any number" — every connection stays empty (verified).

The audit number is still used for two things: skipping spots with no plate in
the model at all, and flagging `ansa_n < audit_n` as *suspect* — a middle plate
beyond the search distance. Those, and only those, get the `retry_distance`
pass.

## Topology

```
plate A node ──RBE3 spider──┐
                            ├── CHEXA (one per gap) ── RBE3 spider ── plate B node
plate A node ──RBE3 spider──┘         (2T: one brick, 3T: two, 4T: three)
```

The brick nodes are new; the plates keep their own mesh. That is the whole point
of ACM over node-sharing.

## Workflow

```
scripts/spot_extract.py   connection library -> JSON,  INSIDE ANSA
scripts/spot_audit.py     plates per spot,          offline, no license
scripts/spot_build.py     attach + ACM + export,    INSIDE ANSA
scripts/spot_verify.py    deck gates,               offline
```

### 0. Parse the connection library

```python
PARAMS = {"folder": r"D:/case/refs",
          "pattern": r"R\d+_.*_WELD\.CATPart",   # optional file filter
          "out_json": r"D:/case/_connections.json"}
exec(open(r"<skill>/scripts/spot_extract.py", encoding="utf-8").read(), globals())
RESULT
```

One CAD body becomes one PSHELL group on import, so the body list is
`CollectEntities(deck, None, "PSHELL")` — **not** the part list, which collapses
the whole CATPart into one `ANSAPART`. Each body is recorded with centre, bbox
dims, diameter, area, face count, source file and tag (WELD / ADHESIVE / FOAM).
`shape` splits `spot` (equiaxed, ≤ `spot_max_dim`) from `strip` (long) so a
mixed library can be sorted before anything is welded.

`base.Open` replaces the database: each file is opened, measured, dropped. Only
the JSON survives. Give `pattern` when the folder also holds the target parts —
without it the run measures all 554 files instead of the 13 reference ones.

### 1. Audit against the decks (offline, seconds)

```bash
python scripts/spot_audit.py --conn _connections.json --nas-dir 07_网格 \
    --radius 6 --out _spot_audit.json
```

Per spot: parts with a node inside the radius, the nearest node per plate, and a
verdict (`weldable` / `self` / `floating`). On the BIW run at r = 6 mm: 5 802
spots, 4 623 weldable (79.7 %), by plate count `{2: 2588, 3: 1812, 4: 315,
5: 18}`. At r = 3 mm the 3T population collapses from 1 812 to 846 — the middle
plate of a 3T stack commonly sits 3–5 mm from the nugget centre, so a 3 mm ball
cannot see it. Radius is a pre-filter, never a verdict.

`--radius` too small under-counts, too large grabs in-plane neighbours. Sweep
3 / 6 / 8 once on a new model and read the table before fixing a value.

### 2. Build

```python
PARAMS = {
    "nas_dir":    r"D:/case/mesh",
    "spots_json": r"D:/case/_spot_audit.json",
    "probe_xml":  r"D:/case/_conns.xml",
    "rep":        "RBE3-HEXA-RBE3",
    "fallback_rep": "RBE2",
    "distance": 5.0, "retry_distance": 8.0, "n_max": 5,
    "export_nas": r"D:/case/spot_ACM.nas",
    "out_json":   r"D:/case/_spot_build.json",
}
exec(open(r"<skill>/scripts/spot_build.py", encoding="utf-8").read(), globals())
RESULT
```

`parts` limits the run to a subset (for a first look); omit it for the whole
model. `limit` caps the spot count. `settings` passes extra pattern defaults
through `connections.SetDefault`. `conn_map` overrides where the connection
sidecar goes (`False` skips it); by default it is written next to `export_nas`.

### 3. Verify the deck

```bash
python scripts/spot_verify.py spot_ACM.nas --out _verify.json \
    --map spot_ACM.connections.csv
```

Blocking gates: `PSOLID` → `MAT1` closure, at least one solid element, every
solid with distinct nodes, no free grid, (strict) at least one spider, and with
`--map` the sidecar must describe exactly the deck: no element without a
connection, no stale id, no id claimed twice.

`CPENTA` counts as a solid. ANSA writes a brick whose two faces coincide as a
6-node wedge, so `CHEXA + CPENTA` is the brick count; reading only `CHEXA`
under-reports the joints.

## Parameters

| key | default | meaning |
|---|---|---|
| `folder` / `pattern` / `out_json` | — / `""` / — | library folder, optional filename regex, JSON out |
| `spot_max_dim` | 15.0 | a body this small in its largest dimension is a spot |
| `radius` (audit) | 4.0 | ball for the pre-filter; 5–6 on vehicle scale |
| `nas_dir` / `spots_json` / `probe_xml` | — | decks, audit JSON, XML scratch path |
| `parts` / `limit` | all / 0 | subset by part code, cap on spot count |
| `rep` | `"RBE3-HEXA-RBE3"` | ACM representation; `"SOLID-NUGGET"` is an alias on 24.1.2 |
| `fallback_rep` | `"RBE2"` | second pass for welds the ACM pattern refuses; `""` disables |
| `distance` | 5.0 | attach search distance, mm |
| `retry_distance` | 8.0 | second chance for `ansa_n < audit_n` suspects; 0 disables |
| `n_max` | 5 | highest layer count tried in the descending sweep |
| `diameters.default` | **6.0** | nugget diameter written on every spot (`D`) |
| `use_measured_diameter` | False | True = take the CAD body size (8 mm block) instead |
| `settings` | `{}` | extra `connections.SetDefault` pairs |
| `group_parts` | True | one `PSOLID` + one `ANSAPART` per layer count |
| `group_prefix` | `"SPOT_WELD"` | name prefix: `SPOT_WELD_2T`, `SPOT_WELD_3T`, ... |
| `weld_material` | `{"name": "steel", "E": 210000, "NU": 0.3, "RHO": 7.85e-9}` | material put on every weld `PSOLID`; the card is created in the model **and** patched into the deck |
| `conn_map` | next to `export_nas` | connection sidecar path; `False` skips it |
| `export_nas` / `save_ansa` | — | outputs |

## Rules that make or break the weld

1. **Attach by layer group, not once for the whole model.** `find_exactly` is a
   single number for the call; a 3T spot demanded as 2 attaches only two plates
   and the middle plate is then welded to nothing.
2. **Read the part count from the XML, not from the return value.**
   `AutoSetConnectivityInConnections` returns `None`; the XML's
   `<connection_group><connected_to><pid>` is the only per-spot answer.
3. **Set the representation with `SetDefault`, not with the parameters dict.**
   See traps.
4. **One representation per session.** `EraseConnectionFeRep` does not undo the
   local re-mesh, so a second pattern in the same session reports the session's
   numbers, not the pattern's.
5. **Patch the weld material after export.** ANSA writes the `PSOLID` but not
   its `MAT1`.
6. **Do not trust a success count alone.** `RealizeConnections` returned 209 of
   223 on the sample while the deck only showed the bricks that really exist —
   both numbers are needed.

## Traps that cost hours (verified on 24.1.2)

| trap | fact |
|---|---|
| the FE name in `RealizeConnections(conns, {"SpotweldPoint_Type": X})` is **ignored** for spot welds | `"ZZZ_NONSENSE"` returned the same 209 realised, same 2 152 RBE3 and 329 CHEXA as `"RBE3-HEXA-RBE3"`. The working switch is `connections.SetDefault(("SpotweldPoint_Type", rep))`, session-global and sticky. |
| `find_exactly=0` is not "any number" | every connection stays empty; the descending sweep is the only way to read a count. |
| `SOLID-NUGGET` and `RBE3-HEXA-RBE3` are the same thing here | identical element counts on the same spots. The `SOLID-NUGGET` knobs (`NumberOfHexas`, HAZ, `NumOfSupportLayers`) changed nothing at default; the brick count followed the plate gaps, not the knob. |
| the weld material is created but not exported | `PSOLID 9/10/11` against `MAT1 1..8` on the sample — a dangling MID the solver will not forgive. `patch_weld_materials()` appends it as **steel** (E 210000, ν 0.3, ρ 7.85e-9), not as whatever the model held. |
| `CreateEntity(deck, "MAT1")` works, exporting it does not | probe: id 3 created, values read back correctly, exported deck still carried only `MAT1 1..2`. Only a deck-level patch survives. |
| the material field label is release-dependent | `{"MID": id}` was accepted and read back on 24.1.2; `_assign_material()` tries `MID` / `Material` / `MAT` and verifies the read-back instead of trusting the call. |
| `Height` / `SpecifyHeight` did not rescue a refusal | setting `Height=1.0` + `SpecifyHeight=true` left the same 209 of 223. The 14 refusals are geometric, not thickness-degenerate; RBE2 fallback covers them. |
| `CollectEntities(deck, part, "PSHELL")` answers 0 for imported decks | the property hangs off the shells; read the PID of one shell per part to build the pid→part map. |
| a ball radius is not a layer count | 11 spots read 4 plates at r = 6 mm while ANSA found 3. Report both numbers rather than silently picking one. |
| assembling N decks can leave one extra `ANSAPART` | 8 decks produced 9 parts (one empty import container). Count parts from the decks, not from the part list. |
| the ACA pattern re-meshes locally | the RBE2 fallback grew the sample by 15 shells; ACM alone grew it by 0. Not a defect, but say which pass did it. |
| the connection forgets its own FE after grouping | `GetFirstFeRep(conn)` returns `None` once the elements have been moved into `SPOT_WELD_<n>T`, and no part carries the connection id. Capture the element ids **while** moving them - that is what the sidecar is |
| `CollectEntities(deck, None, "CNCTN_PSW")` answers 0 | ANSA stores each realised spot in its own container part `CNCTN_PSW` whose **id equals the connection id**, but that type cannot be collected by name and `GetEntity(deck, "CNCTN_PSW", id)` returns `None`. Walk `GetEntityPart(element)` instead. |
| `SetEntityCardValues(solid, {"PID": id})` returns **0** | 0 is the success code here; the read-back is what proves it. Verify with `GetEntityCardValues(..., ["PID"])`. |
| the CAD block size is not the nugget diameter | the library stores 8×8×8 mm bodies; writing `D = 8` because "that is what the geometry says" builds a 33 % wider weld than the design. Default is 6 mm and `D` is recorded per spot. |
| a reference library is bigger than the model | 526 of 5 802 spots had no plate within 6 mm at all; their partners are simply not in the 540-part set. They are not failures of the weld. |

## Failure taxonomy

| symptom | what it is | what to do |
|---|---|---|
| no plate within `radius` | partner part not in the model, or nugget belongs to another assembly | report, do not widen blindly |
| exactly one plate | self-weld or a missing partner | report as `self` |
| `ansa_n < audit_n` | middle plate beyond `distance` | `retry_distance` pass, then report what is left |
| attached, realise refused | ACM pattern cannot build that joint (14 of 223 here) | RBE2 fallback, list the ids |
| `PSOLID` MID without `MAT1` | export omitted the weld material | `patch_weld_materials()` |

## Verification

Before the build call `ansa_snapshot("pre_spot")`; afterwards
`ansa_diff("pre_spot")` shows the elements added and any shell re-meshed by the
fallback. `ansa_verify("counts,native")` answers the structural gates in one
call and also runs ANSA's own connection check (codes `E3881` total thickness,
`E3877` outer-part distance, `E3875` projection failed).

| gate | expectation |
|---|---|
| connections kept | each names exactly its measured layer count (2/3/4), read from XML |
| part count | `ansa_by_layer` sums to `connections_kept` |
| bricks | `CHEXA` ≈ Σ(gaps) = 1 per 2T, 2 per 3T, 3 per 4T |
| brick per spot | `groups.brick_count_mismatch_total == 0`: every realised spot owns exactly `n-1` bricks |
| grouping | one `PSOLID` and one `ANSAPART` per layer count; every `PSOLID` MID resolves to steel |
| grouping coverage | `groups.spots_without_fe == 0`: every kept weld, ACM or RBE2, sits in a layer part |
| spiders | `RBE3` non-zero; free grids **0** |
| material | every `PSOLID` MID has a `MAT1`, and the weld one is steel (`report["materials"]` names the spec) |
| coverage | `with_fe_rep + without_fe_rep = connections_kept`, and `without` = 0 after the fallback |
| reporting split | `by_rep` names how many welds are ACM and how many are RBE2 |

Reference numbers, 8-part BIW sample (205 931 shells): 225 spots in scope,
99×2T + 117×3T + 7×4T measured by ANSA, 223 attached, 209 ACM
(+2 152 RBE3, +329 CHEXA), 14 RBE2 fallback, 0 free grids, `CHEXA` = 99×1 +
106×2 + 7×3 = 329.

## Reporting

Keep three claims apart: the connection exists with the right number of plates;
the weld produced elements; the joint is engineering-valid. Nothing here asserts
the third — an ACM brick with RBE3 spiders is a stiffness representation, and
weld strength still needs a finer nugget and a HAZ/spot-weld fatigue method.

Never report "welded" from `RealizeConnections` alone: it counts connections, it
accepts nonsense FE names, and it does not say which ones it skipped.

## Bundled resources

- `scripts/spot_extract.py` — library → JSON, in ANSA.
- `scripts/spot_audit.py` — plates per spot, offline.
- `scripts/spot_build.py` — descending attach, ACM, material patch, export.
- `scripts/spot_verify.py` — deck gates, offline.
- `references/acm-verified.md` — the measurements behind every trap above.
- `tests/` — offline: audit, deck gates, and the descending-attach logic against
  a fake connection manager.
