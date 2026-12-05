# ACM spot welds — what was measured on ANSA 24.1.2

Every number here came from the BIW 553-reference model (540 target parts, 13
connection-reference CATParts) on a 16-core / 64 GB workstation. Nothing is
"documented behaviour" unless it says so.

## The connection library

| fact | value |
|---|---|
| connection bodies in the 13 reference CATParts | **6 943** |
| by file tag | WELD 6 050, ADHESIVE 893 |
| by measured shape | spot 5 792, strip 768, unknown 383 |
| spot diameters | 8 mm × 4 736, 9 mm × 656, 6 mm × 298, 10 mm × 92 |
| faces per spot body | 4 (16 bodies had 8) |
| CAD body → ANSA entity | one `PSHELL` group per body; the whole CATPart is one `ANSAPART` |
| nearest nugget centre distance | 15.1 mm minimum, 33.5 mm median |

**The nugget is a cube, not a sphere.** 8×8×8 mm or 6×6×6 mm, 4 faces. The
Chinese "小球" describes how it looks on screen, not the body type.

**Layer count is not in the geometry.** No stacked bodies: nearest centres are
15 mm apart, so a 3T weld is one cube. `SPOTWELD_2T/3T/4T` naming exists in other
projects' data, not in this library.

## Nugget diameter: geometry says 8, the weld is 6

The library body measures 8×8×8 mm; that is the modelling envelope. Writing that
straight onto the card (`D = 8`) makes every weld 33 % wider than a 6 mm design
nugget, which changes the RBE3 zone and the brick footprint. Default is 6 mm,
overridable per run, and the value used is recorded per spot.

Measured on the 8-part sample, same spots, only `D` changed:

| `D` | ACM realised | RBE3 | CHEXA | RBE2 fallback |
|---|---|---|---|---|
| 8 mm | 209 / 223 | 2 152 | 329 | 14 |
| **6 mm** | **215 / 223** | 2 220 | 340 | 8 |

A smaller nugget fits more joints: 6 more welds built as ACM and 6 fewer needed
the fallback.

## Ball radius vs real plate count

`spot_audit.py` counts plates with a node inside a ball. On the same 381 decks:

| radius | 0 plates | 1 | 2 | 3 | 4 | 5 | weldable |
|---|---|---|---|---|---|---|---|
| 3 mm | 740 | 1 239 | 2 951 | 846 | 26 | – | 65.9 % |
| 4 mm | 605 | 574 | 2 790 | 1 686 | 144 | 3 | 79.7 % |
| 6 mm | 526 | 542 | 2 588 | 1 812 | 315 | 18 | 81.6 % |
| 8 mm | 437 | 534 | 2 568 | 1 839 | 393 | 30 | 83.3 % |

At 3 mm the 3T population halves (1 686 → 846) and "one plate" doubles: the
middle plate of a 3T stack typically sits 3–5 mm from the nugget centre. At 8 mm
the 5T/6T column starts growing, i.e. in-plane neighbours get counted.

**So radius is a pre-filter, never a verdict.** ANSA's projection is.

## ANSA's own count, descending `find_exactly`

8-part sample (205 931 shells, 225 spots in scope):

| round | attached | left |
|---|---|---|
| n = 5, d = 5 mm | 0 | 225 |
| n = 4, d = 5 mm | 7 | 218 |
| n = 3, d = 5 mm | 117 | 101 |
| n = 2, d = 5 mm | 99 | 2 |

Final: 99×2T, 117×3T, 7×4T, 2 unattachable. **Ball over-count 4** (audit said 4T,
ANSA found 3T); ANSA never found more plates than the ball.

Two spots matched no exact count at any n — they stay unwelded and are listed,
not silently upgraded.

## ACM realisation

| representation | realised | RBE3 | CHEXA | RBE2 | shells |
|---|---|---|---|---|---|
| `RBE3-HEXA-RBE3` | 209 / 223 | +2 152 | +329 | 0 | 0 |
| `SOLID-NUGGET` | 209 / 223 | +2 152 | +329 | 0 | 0 |
| `ZZZ_NONSENSE` | 209 / 223 | +2 152 | +329 | 0 | 0 |
| `RBE2` (via `SetDefault`) | 223 / 223 | 0 | 0 | +223 | −9 |

`329 = 99×1 + 106×2 + 7×3` — **one brick per plate gap**, exactly. A 2T weld owns
one CHEXA, a 3T two, a 4T three. RBE3 count is 10.3 per realised weld.

Three conclusions:

1. **The FE name inside `RealizeConnections(conns, {"SpotweldPoint_Type": X})` is
   ignored for spot welds.** A nonsense string produces the same elements.
2. **`SetDefault(("SpotweldPoint_Type", rep))` is the working switch** — the only
   way to get RBE2 at all, and it is session-global and sticky.
3. **`SOLID-NUGGET` and `RBE3-HEXA-RBE3` are aliases here.** `NumberOfHexas`,
   `NumOfSupportLayers`, HAZ zones changed nothing at default; the brick count
   followed the plate gaps.

`find_exactly=0` does **not** mean "any count": 225 spots, 0 attached, every
group empty.

`Height = 1.0` + `SpecifyHeight = true` did not change the 209/223: the 14
refusals are geometric (pattern cannot build that joint), not thickness-degenerate.

## What the refusals cost, and the fallback

14 of 223 (6.3 %) got no FE from the ACM pattern: 11×3T, 3×2T — all on the same
plate triple `A0072600137 / A0072600531 / A0072600871`. The RBE2 fallback
realised **14 / 14**, and grew the model by 15 shells (local re-mesh).

Final coverage: 223 / 223, `by_rep` = 209 ACM + 14 RBE2, free grids **0**.

## Export

| card | before patch | after patch |
|---|---|---|
| CHEXA | 329 | 329 |
| RBE3 | 2 152 | 2 152 |
| RBE2 | 14 | 14 |
| PSOLID | 3 | 3 |
| MAT1 | 8 (+3 weld MIDs missing) | 11 |

`PSOLID 9/10/11` pointed at materials the deck never wrote — the same trap the
seam solid representation has. Values were taken from the model's own material
entities, not assumed steel.

The weld material must be **steel**, not "whatever the model happened to hold".
Two things are needed, and neither alone is enough:

| step | what it does | what it does not do |
|---|---|---|
| `CreateEntity(deck, "MAT1")` + set `Name=steel`, `E/NU/RHO` | fixes the `.ansa` session; `{"MID": id}` on the weld `PSOLID` is accepted and reads back | the material is **not exported** — probe: id 3 created, deck still wrote only `MAT1 1..2` |
| post-export patch | writes `MAT1` for every dangling `PSOLID` MID | does not exist in the session |

Values: `E 210000`, `NU 0.3`, `RHO 7.85e-9`, emitted in Nastran 8-column compact
form (`7.85-9`), matching what ANSA itself writes. `G` is left blank so `NU`
governs.

## Grouping: one property and one part per layer count

A realised spot does not live in a normal `ANSAPART`. It gets its own container
part of type `CNCTN_PSW` **whose id equals the connection id** (verified: solid
part 100000 ↔ connection 100000), holding that spot's bricks and spiders.

That mapping is the only reliable address, because:

| attempt | result |
|---|---|
| `CollectEntities(deck, None, "CNCTN_PSW")` | **0** - the type is not collectable by name |
| `GetEntity(deck, "CNCTN_PSW", 100000)` | **None** |
| `GetEntityPart(solid)._id` | 100000 - works, so elements are grouped by walking `GetEntityPart` |

`connections.GetFirstFeRep(conn)` returns **one RBE3**, not the element list, so
it cannot be used to collect a spot's bricks.

`base.CreateEntity(deck, "PSOLID" / "ANSAPART", {"Name": ...})` works, and
`AddToModelContainer(part, entities)` moves elements into it. After regrouping,
the span-created `PSOLID` has no solids left and is deleted - otherwise the deck
carries a property with no elements, which reads like a weld that produced
nothing.

Measured on the 8-part sample:

| group | spots | bricks | RBE3 | expected bricks |
|---|---|---|---|---|
| `SPOT_WELD_2T` | 99 | 97 | 776 | 1 each |
| `SPOT_WELD_3T` | 117 | 222 | 1 332 | 2 each |
| `SPOT_WELD_4T` | 7 | 21 | 112 | 3 each |

`brick_count_mismatch_total = 0` over every ACM spot; the 2T deficit (97 vs 99)
is exactly the two spots that fell back to RBE2 — they are in the 2T group as
`rbe2` elements, not counted as bricks. Both RBE2 fallbacks and RBE3 spiders live
in the same `CNCTN_PSW` part as their bricks, so grouping by connection id moves
whichever representation was realised.

RBE2 fallback spots per group on the 8-part sample: 2T 2, 3T 6, 4T 0;
`spots_without_fe = 0`.

`OutputNastran(path)` takes the **filename only**; passing `(deck, path)` raises
`TypeError: argument 1 must be str, not int`.

## Traps confirmed on this run

| trap | evidence |
|---|---|
| the title `_小球_` is a cube | 4 faces, 8×8×8, no curvature |
| one body per weld, not per plate | nearest centres 15 mm apart |
| `CollectEntities(deck, part, "PSHELL")` = 0 after Nastran import | pid→part map came back empty; the PID hangs off the shells |
| 8 decks → 9 `ANSAPART` | one empty import container; count parts from files, not from the part list |
| the reference library is larger than the 540-part model | 526 / 5 802 spots had no plate within 6 mm |
| ANSA reports failures as a printed id list, not a return value | `AutoSetConnectivityInConnections` returns `None`; only the XML answers per spot |
