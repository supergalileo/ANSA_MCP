---  
name: ansa-midsurface-mesh  
description: Extract mid-surfaces from thin-walled CAD geometry in ANSA and generate a shell mesh at a given target element size, with the measured wall thickness written into PSHELL properties. Covers both meshing engines - `mesh.Mesh` (Shell Mesh > Mesh) and a Batch Mesh session - driven by the user's `.ansa_mpar` / `.ansa_qual` files, plus the geometry repair that makes `base.Skin` succeed and the Casting second pass for parts Skin refuses. This skill should be used for requests such as "抽中面并划 5mm 网格", "钣金件抽中面并赋予正确厚度", "用批处理/批处理网格划网格", "midsurface + shell mesh for the sheet metal parts", "把 CAD 面模型变成壳网格并导出求解文件", or whenever an ANSA database full of closed thin-walled surfaces must become a solver-ready shell mesh. Also use it when a mesh built by this skill is judged worse than one built by hand in ANSA, or when a user questions whether their mpar/qual files were honoured.  
agent_created: true  
---

# ANSA mid-surface + shell mesh

Turn a closed thin-walled CAD description into a solver-ready shell mesh: pull a  
mid-surface out of every sheet metal part, mesh it at a target element size, and  
put the measured wall thickness into the PSHELL.

## Scope: what this will mesh, and what it will not

**This pipeline is for 钣金件 (sheet metal) and a small number of 等厚注塑件
(constant-wall injection mouldings).** Nothing else.

| input | supported | why |
|---|---|---|
| 钣金件 - closed, thin-walled, one dominant gauge | **yes** | what mid-surface extraction assumes |
| 等厚注塑件 - plastic panel / bracket with one wall thickness | **yes**, same pipeline | the wall test is geometric (`DetectSolidDescription(estimate_thickness=True)` + `max_sheet_thickness`), not a material test |
| 变厚度注塑件 - ribs, bosses, wall thickness changing along the part | **no** | one PSHELL `T` cannot describe it; the extraction returns a thickness that is silently wrong |
| 厚铸件 / 锻件 - anything that needs a **volume** mesh | **no** | rejected by `max_sheet_thickness`; `Skin` fails on them. Named ones are pre-sorted into `11_solid` |
| 玻璃 / 泡沫 / 密封条 / 橡胶件 | **no** | not sheet metal; class `05_glass` / `06_nonmetal`, never meshed here |
| 螺栓 / 衬套 / 焊点小球 / 焊缝圆管 / 粘胶几何 | **no** | they are *joints*, not panels - they have their own skills, and meshing a weld bead as a shell is wrong even when the bead is thin-walled |

The last row is why **classification comes before any meshing**: a fastener that
sneaks into `01_sheet` either fails `Skin` (wasted run, noise in the exception
list) or, worse, succeeds and turns a bolt into a 0.8 mm shell panel.

## Classify before meshing: one folder per family

`split_step.py` writes every product into its own class folder, and **only
`01_sheet` is fed to the mesh pipeline**:

| folder | contents | who handles it |
|---|---|---|
| `01_sheet` | 钣金件 + 等厚注塑件 | this skill |
| `02_fastener` | 紧固件：螺母 / 垫圈 / 卡扣 / 铆钉 / 堵盖 | usually interface only, no mesh |
| `03_weld_seam` | 焊缝圆管（回转体） | `ansa-seam-weld` |
| `04_weld_spot` | 焊点小球（≤15 mm 回转体） | `ansa-spot-weld` |
| `05_glass` | 玻璃 | not meshed in a BIW shell model |
| `06_nonmetal` | 塑料 / 泡沫 / 密封条 | audio / sealing parts |
| `07_adhesive` | 粘胶几何：胶带 / 胶条 / 结构胶 | `ansa-adhesive-connection` |
| `08_bolt` | 螺栓 / 螺钉 / 螺柱 | `ansa-bolt-connection` |
| `09_bushing` | 衬套 / 导套 | `ansa-bushing-connection` |
| `10_unknown` | 无 bbox 或判不出 | look at `_parts.csv` and decide by hand |
| `11_solid` | 需要实体网格：铸件 / 锻件 / 厚壁件 | volume meshing, **not in this repo** |

Classification is **name first** (the CAD usually carries 螺栓 / 衬套 / 焊点 /
焊缝 / 胶 / 铸件 in the solid names), then geometry: revolve → weld family,
compact block ≤60 mm → fastener, everything else → sheet. `_parts.csv` carries the
class, the reason (依据) and the bbox so every decision can be audited and
overruled.

**`11_solid` is name-only on purpose.** A bounding box cannot tell a 1 mm deep
drawn panel (100 × 80 × 60) from a 60 mm casting with the same box, so a
geometry rule here would misfile every stamped box. The real test is the wall
estimate inside ANSA: a part whose dominant wall exceeds `max_sheet_thickness`
comes back from `process_part.py` as `status=not_sheet_metal`, and those rows
are exactly the volume-mesh candidates. So: named castings arrive in `11_solid`
up front, unnamed ones surface in the run summary's `06_非钣金_未纳入` table -
move those STEPs into `11_solid` before handing them on. Do not silently mesh
either group as shells.

## What the result must contain

- one shell property per gauge, `T` equal to the **measured** thickness
- element count consistent with the mid-surface area and the target length
- no solid faces left behind for the parts that were shelled
- solver decks whose section thickness matches the model

## When to use

A closed thin-walled solid description (`FACE`/`CONS` present, `SOLID` and `SHELL`  
at zero) that has to become a shell mesh.

Not for tetrahedral/volume meshing, not for re-meshing an existing shell model, not  
for connections and welds - parts are meshed independently and therefore share no  
nodes; assembling them into one deck is a separate problem with its own inputs and  
its own acceptance test.

**If the input is an assembly STEP (one file, many parts), split it first** - see  
*One file, many parts* below. Everything after that assumes one part per file.

**Only two engines may produce elements: `mesh.Mesh` or a Batch Mesh session.**  
Anything else - including `MidSurfAuto`'s built-in mesher - is a third algorithm  
that the project's `.ansa_mpar` / `.ansa_qual` do not control. Surfaces may come  
from `base.Skin` or from Casting; elements come from those two engines.

**The one sanctioned exception is `autosurf` in 0e.** When Casting cannot produce a  
*continuous* surface (perimeter pairing below ~40%), the choice is between a  
parameter-exact mesh in 5 disconnected blocks and a stitched mesh from a third  
mesher. Take the stitched mesh, and say in the report which engine made it.

**A part `base.Skin` refuses is not automatically a solid.** Skin failing and a part  
being thick-walled return the same `0`. Treat the failure as *unknown*, repair the  
geometry, and if it still refuses, run the Casting second pass (`casting_midsurf.py`,  
below). Never declare a part un-shellable on Skin's verdict alone.

## Prerequisites

- `ansa_status` reports `connected: true`, or drive the scripts from `ansa64.bat
  -nogui -nolauncher -exec "load_script: '<file>'"` (see *Batch mode*). `-execscript
  "file.py|main()"` fails: `cmd.exe` eats the `|`. Keep paths space-free, start the  
  bat from PowerShell.
- Target element length, and the project's `.ansa_mpar` / `.ansa_qual`.
- `max_thickness` is a **hard filter, not a clamp** - a wall thicker than it makes  
  Skin return 0 and the part then looks exactly like a solid. Automotive gauges go  
  to 3.5 mm, so 3.0 is too tight for a body-in-white model: use 4.0-6.0.
- Verified on ANSA 24.1.2 with a NASTRAN deck. On another release, re-verify before  
  trusting the rest.

## The two engines

Both are ready in `scripts/mesh_engine.py`: set `PARAMS["engine"]` to `"mesh"` or  
`"batchmesh"`. Both read the handed mpar/qual; `mesh.Mesh` additionally needs  
`change_option` set every run (it is an ANSA default, not part of the `.ansa`).

|                   | `mesh.Mesh`                   | Batch Mesh session                                      |
| ----------------- | ----------------------------- | ------------------------------------------------------- |
| call              | `mesh.Mesh(faces)`            | `GetNewSession` + `ReadSession*` + `RunMeshingScenario` |
| feature treatment | full, incl. geometry-altering | as configured, no change option                         |
| scale             | one database at a time        | many parts, parallel, repeatable                        |

`change_option` values: `macro perimeters` (perimeters may be joined/released, all  
feature treatments incl. fillet sharpening), `perimeter grids` (only perimeter node  
distribution, no geometry-altering treatments), `mesh` (perimeters untouched, no  
feature treatment).

**Do not read a quality difference into the engine choice.** The first pass of any  
of them rewrites the perimeter node distribution, so a second pass measures the  
second pass. Compare only first-mesh-of-a-fresh-Skin numbers, and say which pass a  
number came from (`references/field-notes.md`).

## One file, many parts: split before anything else

A supplier STEP is usually a whole assembly, not a part. One 51 MB file held 45  
`PRODUCT`, 177 `MANIFOLD_SOLID_BREP` and 79 assembly instances of the same  
tailgate. Everything below assumes one part per file.

```
python scripts/split_step.py --src tailgate.stp --out out/00_split
python scripts/split_step.py --src tailgate.stp --out out/00_split --dry-run
```

Pure Python - no ANSA, no license, no CAD kernel; 24 s for 51 MB. Verified  
against ANSA's own import of that model: 33 parts, 7 800 faces, **face count  
identical to the source**, every part sitting at its assembly position.

It writes one STEP per product into `<out>/<class>/`, plus `_parts.csv`  
(件号/分类/依据/面数/实例数/导出实例/bbox/step) and `_split.json`:

| folder           | contents                                                     |
| ---------------- | ------------------------------------------------------------ |
| `01_sheet`       | 钣金件 / 等厚注塑件 - the only input for the mid-surface pipeline |
| `02_fastener`    | 紧固件 - block-like body under 60 mm                          |
| `03_weld_seam`   | 焊缝 / 圆管 - a body of revolution                            |
| `04_weld_spot`   | 焊点 - a revolve under 15 mm                                  |
| `05_glass` / `06_nonmetal` | 玻璃 / 塑料 · 泡沫 · 密封条                          |
| `07_adhesive`    | 粘胶几何 - 胶带 / 胶条 / 结构胶                               |
| `08_bolt`        | 螺栓 / 螺钉 / 螺柱                                            |
| `09_bushing`     | 衬套 / 导套                                                   |
| `10_unknown`     | no bbox at all, or nothing decided it                         |
| `11_solid`       | 铸件 / 锻件 / 厚壁件 - needs a volume mesh, name-detected only |

**One product used at N assembly positions keeps N copies of the geometry in
its file.** The source STEP carries a single BREP representation for that
product plus N `CONTEXT_DEPENDENT_SHAPE_REPRESENTATION` entries, so writing the
representation once (with one baked transform) drops every other position
silently: on class5, 16 weld beads with 2 instances each produced 16 files
holding half the geometry, and 31 fastener instances came out as 5 files. The
extra copies get fresh entity ids, their own BREP representation appended to the
product's `SHAPE_REPRESENTATION` items **and their own
`SHAPE_REPRESENTATION_RELATIONSHIP`** - measured on class5, a copy that is listed in
`items` but not bridged by a relationship imports as nothing (2 `MANIFOLD_SOLID_BREP`
in the file, 1 PSHELL / 6 faces in ANSA; the relationship brings it to 2 PSHELL /
12 faces). Each copy is then baked with its own transform. The CSV column
**导出实例** is what actually went into each file - it equals 装配实例 unless a
placement could not be resolved, in which case the row is flagged.

**A part that mixes sheet metal with welded tubes is split by default.** A
tailgate cross-member arrived as one PRODUCT holding 128 solids: one 646-face
panel plus 127 tubes named `welding` in the CATIA tree. Handed to `Skin` as one
body it fails as a whole. `--split-solids` splits every product; `--no-split-mixed`
keeps a mixed part in one file. On that model the default turned 33 files into
176: 55 panels, 18 fasteners, **103 weld bodies**.

### Recognising a weld / tube

**Decode the solid name first.** CATIA writes non-Latin names as
`\X2\<hex>\X0\` (UTF-16BE) and those names are the design tree: one
cross-member held **127 bodies literally named `welding`**, and every stamping
is named `N#板`. Order of authority: **decoded solid name > product name >
body of revolution > bounding box**.

The name outranks geometry for a concrete reason: a 66 mm hex rubber bushing
scored 61% cylindrical and was classified a weld run until it was rendered and
turned out to be a bushing. Both `803` (橡胶轴承) and `851` (橡胶衬套) were
heading for `weld_seam` and would have been dropped from the mesh.

Where the name says nothing, geometry still helps - two expressions of a tube:

1. **Analytic** - `CYLINDRICAL_SURFACE` faces dominate (≥40%), no b-spline,
   modal radius 1.5-50 mm.
2. **B-spline** - the parameter range closes on itself: knots
   `(0, 12.5663706144)` is exactly `2π`, one full turn. This is the case that
   hides inside panels; a 4-face body that is really a Ø14 × 25 mm pin looks
   like a flat patch to any cylinder count.

The tolerance on that 2π test has to be tight: the linear direction of the same
surface is `(0, 25)` and `25 / 2π = 3.979` - close enough to 4 to pass a loose
check and turn every panel into a weld.

A 1 mm radius is a sheet-metal fillet, not a tube; the floor is 1.5 mm.

Then hand a class folder to the normal pipeline - `parallel_batch.py` accepts  
any format `base.Open` reads (`.catpart`, `.stp`, `.step`, `.igs`, `.x_t`, `.jt`).
Write the paths absolute: a worker's cwd is its own slice folder, and the shell
that starts it is that same slice, so `--out out` only works by accident of where
you happened to run the driver. The driver calls `abspath` on `--src`, `--out`,
`--mpar`, `--qual` and `--ana-bat` before it builds anything, but the examples stay
absolute because a copied command must mean the same thing from any cwd:

```
python scripts/parallel_batch.py --src E:/proj/out/00_split/01_sheet --out E:/proj/out \
    --mpar E:/proj/5MM.ansa_mpar --qual E:/proj/5MM.ansa_qual --workers 4
```

**The class in `_parts.csv` is a first cut, not a verdict.** The splitter has no  
surface area - that needs a kernel - so it decides from the name and the vertex  
bbox only. `process_part.py` re-decides with `DetectSolidDescription` and the  
measured area; a part the splitter called `sheet` and the pipeline rejects lands  
on the exception list, which is where it belongs. The other direction is the  
dangerous one: a real panel called `fastener` is dropped **silently**. So the  
splitter errs toward `sheet`, and a fastener must be a *block-like* body  
(`min/max ≥ 0.15`, `mid/max ≥ 0.35`), not merely a small one - a 1 × 23 × 55 mm  
shim is a panel, not a bolt.

Four traps, each costs a crash or a silent empty import:

- **`VECTOR` is not a coordinate carrier.** Its arguments are  
  `(name, #direction, magnitude)`. Rewriting it as coordinates makes ANSA die  
  with `0xC0000005` at ~40% of the import.
- **`SHAPE_REPRESENTATION_RELATIONSHIP` has in-degree 0.** Nothing points at it,  
  but it is the only bridge from the product's shell rep to the BREP rep. Leave  
  it out and the importer returns a named product with **0 faces and no error**.
- **`APPLICATION_PROTOCOL_DEFINITION` has in-degree 0** and is mandatory.
- **A trimmed representation must keep its context.** When one solid is cut out  
  of a multi-solid `ADVANCED_BREP_SHAPE_REPRESENTATION`, the rep's  
  `GEOMETRIC_REPRESENTATION_CONTEXT` is reached only *through* the geometry you  
  just removed. Drop it and every reference resolves except the two that name  
  the context - the importer answers `no geometry imported`.

**Bounding boxes must exclude `AXIS2_PLACEMENT_3D` origins.** Every placement
drags in its own origin, at wherever the datum was defined: on one 15 mm weld
nut the raw cloud reached (0, 0, 0) and (280, 532, 69) - a 783 × 82 × 138 mm box
for a 15 × 12 × 16 mm body, a 53× error. Excluding them gives 14.9 × 12.4 × 15.6.

The other half of the problem: **a cylinder's diameter is on no vertex.** A
24 × 23 × 55 mm tube measures 1.0 mm across radially, because every
`VERTEX_POINT` sits on the seam plane. Any axis shorter than twice the modal
cylinder radius is widened to it.

A product holding several solids stays **one** part - `n_solids` in the CSV. A  
door inner with 128 solids is one stamping, not 128 parts; splitting it further  
means guessing where the design intends a boundary. The exception is the mixed
case above, where the solids are demonstrably different kinds of body.

Positions are baked in: the accumulated `ITEM_DEFINED_TRANSFORMATION` chain is  
folded into every `CARTESIAN_POINT`/`DIRECTION`, so the exported part sits where  
it sits in the vehicle. `--keep-local` writes local coordinates instead (debug  
only - it makes every part pile up at the origin).

## Workflow

`scripts/process_part.py` runs the whole chain for one part - classify, repair,  
Skin, name properties, mesh, save - and returns one `RESULT`:

```python
PARAMS = {"catpart": r"D:/proj/B####_A##########.CATPart", "engine": "mesh",
          "mpar": r"D:/proj/5MM.ansa_mpar", "qual": r"D:/proj/5MM.ansa_qual",
          "max_thickness": 6.0, "hardware_area": 4000.0,
          "out_dir": r"D:/out", "min_edge_mm": 2.5, "max_edge_mm": 7.5,
          "material_map": r"D:/proj/materials.json",
          "save": r"D:/out/A##########.ansa", "nas": r"D:/out/A##########.nas"}
exec(open(r"<skill>/scripts/process_part.py", encoding="utf-8").read(), globals())
RESULT
```

`out_dir` decides where `_failed/` goes; `min_edge_mm` / `max_edge_mm` /
`max_components` / `expected_components` / `strict_unused_nodes` are the export
gates; `materials` (inline dict) or `material_map` (JSON) supplies the project
material. See 0g for what each one does.

`scripts/process_folder.py` walks a folder, chunks the run with `limit`, resumes  
from `_progress.jsonl`, and returns `RESULT["summary"]` with `by_status` and  
`issues`. Same params plus `folder` / `out_dir`.

For anything over a few hundred parts, drive it with `scripts/parallel_batch.py`  
instead of repeated `process_folder` calls - it runs outside the MCP server, so a  
crash costs one part instead of a reconnect (`references/field-notes.md` explains  
why the connector cannot survive this):

```
python scripts/parallel_batch.py --src E:/proj/parts --out E:/proj/out \
    --mpar E:/proj/5MM.ansa_mpar --qual E:/proj/5MM.ansa_qual --workers 4
```

`--target 8` sets the element length in mm without editing the mpar: it is
passed to `process_folder.py` and then `process_part.mpar_with_target()`, which
copies the mpar and rewrites its `target_element_length` line. Do **not** try
`mesh.SetMeshParamTargetLength(8)` - that call takes an ANSA defaults *label*,
not a number. A missing `--mpar` / `--qual` now prints a WARNING instead of
silently falling back to ANSA defaults.

Workers scale roughly linearly until RAM or license slots run out: 6 workers on  
16 cores / 64 GB took 540 parts in ~30 min (≈0.4-0.9 GB per worker). Re-run the  
same command to resume - finished parts are read from the progress files.

Resume state lives in **two** places: `_progress.jsonl` (merged) and  
`_driver/wN.jsonl` (per worker). Deleting only the merged file still reports  
`already recorded N, todo 0`, because each worker's own journal keeps its parts  
finished. Add `--reset` to clear both and process the whole folder again:

```
python scripts/parallel_batch.py --src ... --out ... --reset
```

It writes `_progress.jsonl`; finish with one `process_folder` call at `limit=0` to  
produce the summary.

It also writes `_driver/stems.json` - the output-stem map decided on the whole  
`--src` - and hands it to every worker. That is not optional: a worker only sees  
its own slice, so a part number that appears at several assembly positions gets  
the plain code in each slice and the files overwrite each other. On the 540-part  
body-in-white model 44 part numbers sat at 2-4 positions: the first run delivered 452 `.ansa`  
for 540 parts and 361 `.nas` for 382 shells, **with no error anywhere**.

`ansa64.bat` is resolved at import time: `$ANSA_BAT`, then `$ANSA_HOME`, then the  
usual BETA install roots, newest folder first. Override with `--ana-bat` when the  
machine holds several releases - the run is only as good as the ANSA build, so
check it once per batch. There is no `base.Version` in 24.1.2 (probed: `dir(base)`
only has `SetPartVersion` / `UnitConversion`); the version is the `version:  24.1.2,
compiled: ...` line near the top of each worker's `_driver/wN.out`.

When the batch has finished there is **no ANSA process left**, and  
`process_folder` cannot run outside ANSA (`base` is imported at module level).  
Write the deliverable tables with `scripts/make_summary.py` - plain Python, reads  
`_progress.jsonl`, applies the 0f gates and writes `汇总.csv` / `交付清单.csv` /  
`未解决清单.csv` / `校验不通过.csv`:

```
python scripts/make_summary.py --out <out> --target 5.0 [--connectivity]
```

### 0. Classify before touching anything

`base.DetectSolidDescription(estimate_thickness=True)` is the sheet-metal test and  
the gauge estimate in one call: a list whose first element is  
`{thickness: area_fraction}`; a dominant entry means a thin-walled body.

- Do **not** combine `estimate_thickness=True` with `return_percentage=True` - it  
  raises "can not be both True".
- Keep `separate_connectivity` on; with `return_percentage=False` and connectivity  
  off it returns a bare `1`/`0`, which is not a usable verdict.
- A result `<= 0` is a **negative sentinel** ("no consistent offset pair"), not  
  "thick" - attempt Skin anyway.
- A dominant wall is not enough: keep `max_sheet_thickness` (default 4.0 mm) in the  
  verdict, or a 7.45 mm weld-gun body reads as 100% thin.

### 0b. Standard parts are named, not measured

Run this **before** classification. Two signals, in order:

1. **Part-number block** - `standard_code_pattern` (default `S\d{6}$`). On a  
   553-part body-in-white model the `A007S` block held 118 parts and every one was a standard  
   part.
2. **CATIA Nomenclature** - a CATPart carries its Chinese name as  
   `_Nomenclature` + one length byte + UTF-8 (`read_nomenclature`; ANSA only  
   exposes the file stem). Keywords: 螺母/螺栓/螺柱/垫圈/螺钉/铆钉/卡扣,  
   衬套/导套/螺套, 堵塞/堵盖.
3. **Surface area** only as the fallback for unnamed parts: `hardware_area`  
   (default 4 000 mm2). Standard parts measured 360-3 412 mm2, the smallest real  
   panel 4 739 mm2.

The name is **not** a verdict for structure - 托架 and 板 cover both 1 mm stampings  
and thick castings, so sheet metal stays a geometry decision. A bolt must not cost  
a `DetectSolidDescription` call or three Skin attempts.

### 0c. Property naming

```
B####_A##########.CATPart   -> code A##########
  original solid PSHELL     -> A##########_origin
  middle-surface PSHELL     -> A##########_T171      (1.709 mm)
```

Gauge suffix = measured wall in 0.01 mm, **rounded half up**: `floor(T*100 + 0.5)`,  
not `round()`, so 1.705 does not fall to the even value. Rename after Skin (the  
property does not exist before) and before meshing, so exported ELSET/section names  
carry the code. No spaces or semicolons in property names - they break the Abaqus  
`ELSET`.

### 0d. Every batch ends with an exception list

Reporting only the parts that succeeded is not acceptable: a skipped part is  
invisible in a success count.

| status            | meaning                                                              | what the user must be told                                                            |
| ----------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `done`            | shell mesh written                                                   | element count, gauge, edge p50                                                        |
| `hardware`        | standard part (0b)                                                   | **nothing to do**; report the count (`n_hardware`) separately, it is **not** an issue |
| `not_sheet_metal` | wall below the area threshold, or thicker than `max_sheet_thickness` | the measured wall and why it was rejected                                             |
| `skin_failed`     | Skin produced no faces, Casting not yet tried                        | run `casting_midsurf.py` before calling it a failure                                  |
| `geometry_only`   | mesh requested, nothing produced                                     | same as above                                                                         |
| `crash`           | ANSA died on the part `max_attempts` times                           | open it by hand; it was skipped, not processed                                        |
| `error`           | exception                                                            | the exception text                                                                    |

A failing part must still be saved as geometry so the user can open it and see what  
is missing.

Four defects a 289-part run exposed (details in `references/field-notes.md`):

- `Skin` returns three buckets - `skinned`, `check`, `failed`. A `check` group  
  already has its middle surface; counting `skinned` alone writes off good parts.
- Every retry leaves a part behind (`new_part=True`), so keep only the last  
  attempt's parts or the mesh lands on stacked surfaces.
- `DetectSolidDescription` returns `-1.0` for "cannot estimate" (see 0).
- Output names must not depend on processing order: compute the stem map once from  
  the **name-sorted** full list and hand the same map to every worker.


The file name is not the number: `R###_A##########_WELD` -> `A##########`, i.e. the  
second underscore token. A digit regex like `[A-Za-z]\d{7,10}` also throws away the  
whole `A007S######` family. Duplicates get a `__<letter+digits>` suffix, and that  
suffix regex must accept any letter prefix, not just `B`.

### 0e. Second pass for the parts Skin refuses

`scripts/casting_midsurf.py` has two paths. **The default is `autosurf`**, and it  
changed on 2026-11-09 for a reason worth reading before switching back.

```python
PARAMS = {"folder": ..., "out_dir": ..., "nas": True}          # autosurf is the default
exec(open(r"<skill>/scripts/casting_midsurf.py", encoding="utf-8").read(), globals())
```

**`autosurf` - `base.MidSurfAuto`, one continuous patch.** It extracts the surface,  
meshes it and stitches it in a single call. On a rear crash absorber (203 faces,  
3.9 mm walls) it returned **one connected patch of 24 117 shells in 65 s**, where  
the old path returned **5 disconnected blocks**.

The one parameter that is easy to misread is `thick` - the GUI's **Minimum  
Thickness**. It is a *search lower bound*, so it is a **speed knob, not a quality  
knob**. Swept on the test part (walls 2.5-5.4 mm):

| thick   | 1.0    | 2.0    | 3.0    | 3.5    | 4.0    | 4.5    |
| ------- | ------ | ------ | ------ | ------ | ------ | ------ |
| seconds | 133    | 91     | 74     | 68     | 65     | 59     |
| shells  | 23 923 | 24 178 | 23 859 | 24 281 | 24 516 | 24 195 |

Time halves from 1.0 to 4.5; the element count moves ±3% (noise). A small `thick`  
is not wrong, just slow - it widens the range of face pairs the algorithm will  
try. Take it from `DetectSolidDescription(estimate_thickness=True)`; the dominant  
bin (3.5 at 19% area on the test part) is within a few tenths of the fastest  
useful value.

`connect_weldings` did not change the block count on the test part (1 either way).  
Block count is *not* perfectly deterministic: `thick=3.5` gave 2 blocks on one run  
and 1 on another, at identical settings - re-run before treating a 2-block result  
as a defect.

**`middle` - `MiddleGeometry` + your own engine**, opt in with `"casting": "middle"`.  
Faster (8 s) and every element comes from `mesh.Mesh` / Batch Mesh driven by the  
handed `.ansa_mpar` / `.ansa_qual`. But the surface is **discrete**: on the same  
part `perimeters_success_rate` was 24.8%, so faces never really joined and the  
mesh broke into 5 blocks. Stitching afterwards made it worse - `RebuildTopology`  
gave 10 blocks, and rebuilding topology *before* Casting dropped the perimeter  
rate to 19.5%. `thickness_tolerance` 1.0/3.0/5.0/8.0 gave 20/33/37/22%, so no  
setting of it fixes this.

On the 553-reference BIW run (11 `skin_failed` parts) the result flipped on one  
of them: bracket `A0072601098` (354 faces) made `MiddleGeometry` emit 124 faces  
and `middle` meshed **2 930 shells in one block in 4.5 s**, while `autosurf` never  
returned - no output for 12 min with the CPU parked, i.e. it hung rather than  
failed. So `autosurf` can hang on a part that is not a closed volume, and a batch  
runner needs a per-part timeout; when it does hang, `"casting": "middle"` is the  
escape hatch and the block-count penalty is not a law. Two other parts of the same  
set (`A0072600115`, `A0072600120`) came back from `autosurf` with a 51% thickness  
spread (0.91-1.84 mm) - check `spread` before trusting the median thickness.

So the trade is **connectivity against control**: MidSurfAuto emits `SHELL` only  
(no `FACE`), meshes with its own algorithm, and exposes only `length` - your  
`.ansa_mpar` / `.ansa_qual` do not drive it. A single-block mesh is worth more  
than a parameter-exact mesh that cannot be assembled, so `autosurf` is the default.  
Pick `middle` only when the mpar/qual must be provably honoured.

Casting measures the wall while it builds, and `GetShellThickness` is valid right  
after meshing - no `mesh.CalculateThickness` call (it also wants a third positional  
`maximum_thickness`). Write the median into the PSHELL by hand, and rename to  
`*_suspect` when the p2-p98 spread exceeds 15% of the median. MidSurfAuto leaves  
the source solids in the deck: delete them before saving or the saved database  
shows grey geometry over the mesh and roughly doubles in size.

**Run the second pass one part per process** when the set is a rescue list, not a  
handful of brackets: `scripts/casting_batch.py` launches one `ansa64.bat` per part  
with a hard timeout. The parts that reach this pass are exactly the ones that  
**hang** rather than fail (`O###`/`O###` foam covers, `O###`/`O###`/`O###` NVH  
strips), and in a single session the first hang eats the rest of the queue.

```
python scripts/casting_batch.py --src <hard_parts> --out <out>/casting \
    --mpar 5MM.ansa_mpar --qual 5MM.ansa_qual --tol 2.0 --timeout 240
```

Budget **70 s per part** for `autosurf` (vs 8 s for `middle`). The per-part timeout  
only needs to cover a slow `thick`, not a hang: even `thick=1.0` finished in 133 s  
on a 203-face part, so 300 s is generous.

### 0f. Verify before reporting

All of these must hold, or the result is not done:

| gate                      | expectation                                                                                                     |
| ------------------------- | --------------------------------------------------------------------------------------------------------------- |
| shell count               | non-zero and close to `area / target^2`                                                                         |
| `edge_p50`                | within ~6% of target; 20%+ means the target length never applied                                                |
| per-part `T`              | equals the measured value, and is uniform                                                                       |
| `elements_without_T`      | **0 for a deliverable deck**, read from the PSHELL state                                                        |
| `placeholder_gauge`       | any PSHELL still at `T = 1.0` means the gauge never arrived                                                     |
| **no shared output path** | two rows writing the same `.ansa` = one file silently lost                                                      |
| free-floating islands     | a component of <=20 elements or <1% of the area is an unrestrained body; it makes the stiffness matrix singular |
| quad ratio                | 0.8-0.95 on decks of 1000+ elements; ignore it below that, where the perimeter/count ratio dominates            |
| faces left                | only for the parts that were never shelled                                                                      |
| **volume**                | `A_mesh x T` within 10% of the closed CAD body - see 0f-bis                                                |

`scripts/deck_stats.py` measures the last three off a `.nas` without ANSA:  
quad ratio, free edges per 1k elements, and `--blocks` for per-component area and  
bbox. Use `--blocks` before calling a multi-component mid-surface "fragmented": on  
a 4-block crash box the blocks were 60 000-341 000 mm2 walls (inner wall, outer  
wall, bulkheads), which is a normal automotive body part, while the same scan found **three  
2-16 element islands** elsewhere that really were debris.

`scripts/make_summary.py` repeats the gates on the delivered files, not on the
in-memory record: `--min-edge` / `--max-edge` / `--max-components` /
`--strict-unused-nodes` / `--materials` read each `.nas` back, put the reasons in
`校验`, add `边长范围` and `材料` columns, and write `_summary_gate.json` for the
audit trail. A row can say `done` and still fail here - that is the point.

### 0f-bis. The volume gate: does the mesh still weigh what the part weighs

Every gate above can pass while the middle surface is wrong. A lost face, a wall
thickness measured on the wrong pair of surfaces, a mesh too coarse for the
fillets - all of them leave the element count, the edge length and the property
name intact. The only measurement that catches them asks the mesh to reproduce
the volume of the part:

```
V_geom = closed CAD body           (volume_geom.py, inside ANSA)
V_mesh = A_mesh x T                (volume_check.py, no ANSA)
```

Two scripts, because the reference needs the geometry kernel and the comparison
does not:

```bash
# 1. inside ANSA - one throwaway facet mesh per body, ~40 s for a 300-face stamping
exec(open(r"<skill>/scripts/volume_geom.py", encoding="utf-8").read(), globals())
RESULT = run({"src": r"D:/parts", "out_json": r"D:/out/_volume_geom.json",
              "mpar": r"D:/proj/2P5MM.ansa_mpar"})

# 2. anywhere - reads the .nas decks, no license, exit 1 on any part outside tolerance
python scripts/volume_check.py --parts out --geom out/_volume_geom.json --out out --tol 10
```

`mpar` carries the facet size: write `target_element_length = 2.5` into it
first. `mesh.SetMeshParamTargetLength` is **not** a shortcut - it takes an ANSA
defaults label, not a number. `process_part.mpar_with_target()` (and the batch
`--target` flag) show the reliable way to produce such a file.

`make_summary.py --geom out/_volume_geom.json` folds the same numbers into
`汇总.csv` (columns 体积判定 / 体积偏差% / 几何体积mm3 / 网格体积mm3) and writes
`体积校验.csv`, so the gate travels with the delivery instead of sitting in a
side file nobody opens.

**Why a mesh for the reference.** `base.CalcSolidVolume` answers only for a
VOLUME or SOLID entity, and a STEP import produces FACE (NURBS); there is no CAD
volume to read and `DefineVolumeFrom` does not accept a face list. So the body
is meshed once and integrated with the divergence theorem,
`V = sum dot(p0, (p1-p0) x (p2-p0)) / 6`. On a 306-face, 2.2 mm stamping a
2.5 mm facet mesh gave 366 691 mm3 against 373 918 mm3 from `area/2 x t`; the
1.9% deficit is polygonal loss on the fillets, not an error in the body.

**Reading the deviation.**

| deviation | reading |
| --- | --- |
| -2% .. +1% | normal. The mesh is inscribed in the curved surface, so `V_mesh` comes out slightly low; 25 parts on a tailgate ran -0.90% .. -0.09%, mean -0.44% |
| < -5% | the middle surface lost a face, `T` is thinner than the real wall, or the mesh is too coarse |
| > +5% | `T` too thick, middle surface pushed outward, or duplicate elements |
| no reference | the body failed to import or to mesh - `体积无法校验清单.csv` lists it, **never drop it silently** |

The one thing this gate cannot see is a thickness wrong *in the same direction
on both surfaces*: `T` enters both `V_mesh` and the CAD body's wall, so a
systematic offset cancels. It catches a wrong pair, not a wrong caliper.

### 0g. Export, then read the deck back

`base.OutputNastran(filename=...)` writes `MAT1` **only when the material's  
`DEFINED` flag is `YES`**, and a CATPart import creates a placeholder with  
`DEFINED = NO` - the deck then carries `PSHELL` pointing at `MID 1` with no `MAT1`  
and nothing warns. `process_part.py` flips the flag before exporting.

Check `grep '^MAT1' file.nas`, not the return code. Creating a fresh MAT1 and  
pointing `PSHELL.MID1` at it does not help: a new entity has the same  
`DEFINED = NO`.

**Project material.** Give the part its material values and they are written into
the MAT1 the PSHELL already points at, then read back inside ANSA:

```python
PARAMS["materials"] = {"A0071800068": {"name": "DP780", "E": 210000,
                                       "NU": 0.29, "RHO": 7.85e-9}}
# or the same map in a file:
PARAMS["material_map"] = r"D:/proj/materials.json"
```

A part with no entry is **not exported** (`require_materials` makes that an
error instead of a silent skip). There is no fallback to the import placeholder -
that is exactly the bug this closes: on the B004 pilot the placeholder carried
`NU = 0.30` where the material sheet said `0.29`. The binder also refuses a part
whose PSHELL references zero or several MAT1 entities, clears the redundant `G`
(otherwise it overrides E/NU in some solvers), and reads `E/NU/RHO/Name` back.

**Read the file the solver will read.** `scripts/nas_checks.py` parses the
exported deck with the standard library only:

```
python scripts/nas_checks.py out/A001.nas --min-edge 2.5 --max-edge 7.5
```

It fails on: no shells, a shell pointing at a missing PSHELL or GRID, a PSHELL
MID that does not resolve to MAT1, more than one referenced MAT1, `T` not finite
or not positive, zero-area or folded shells, edges outside the two gates, and
component count above `--max-components`. It notes (does not fail): unused
nodes, component sizes, PSHELLs still on the 1.0 placeholder.

`process_part.py` runs that gate automatically on every export. A failure sets
`status = verify_failed`, moves the artifacts into `<out>/_failed/`, and leaves
the delivery path untouched.

**Publish, do not overwrite.** Saves and exports are written to
`A001.__stage_<run>.ansa` / `.nas` first and moved into place with `os.replace`
only after the gate passes (`scripts/delivery_io.py`). A crashed or rejected run
can therefore neither leave a half-written deck where the solver expects a
finished one, nor replace a good deck from an earlier run.

### 0h. Sort the output before handing it over

A finished batch leaves 900+ files in one flat directory - 540 `.ansa`, 400 `.nas`,  
plus driver logs. Nobody can tell a success from a rescue a week later. Run:

```
python scripts/organize_output.py --out <out>            # dry run, prints the plan
python scripts/organize_output.py --out <out> --apply    # move + write lists
```

It sorts by the `状态` column of `汇总.csv` into stage folders, writes a  
`_清单.csv` into each, and generates `README.md` at the root:

| folder           | comes from                                       | contents                                                           |
| ---------------- | ------------------------------------------------ | ------------------------------------------------------------------ |
| `00_总表`         | `汇总.csv` + the report                         | the four summary CSVs, read these first                            |
| `01_紧固件`         | `hardware`                                       | standard parts, `.ansa` only, no mesh                              |
| `02_Skin成功`      | `done` (clean)                                   | `.ansa` + `.nas`                                                   |
| `03_Skin失败`      | all non-`done`                                   | **process record only** - a list with a `去向` column, no products   |
| `04_Casting成功`   | `rescued`, `rescued_var`                         | `.ansa` + `.nas`                                                   |
| `05_最终失败`        | `timeout`, `casting_partial`, `casting_failed`   | `.ansa` (for debugging) + reason                                   |
| `06_非钣金_未纳入`      | `not_sheet_metal`                                | glass / foam / thick parts, not counted in the delivery            |
| `07_有疑问_需复核`      | `done` but >1 component or a failing check        | `.ansa` + `.nas`; a delivered deck that needs a human look          |
| `08_焊点` / `09_焊缝` / `10_粘胶` | `--refs` + `--beads`               | connection reference CAD (hard-linked), seam candidate list        |

`07` is the point of the split: "produced a deck" and "produces a deck you can  
trust" are different claims. A part that meshed but came out as two disconnected  
bodies goes to `07`, not `02`, so the delivery count never hides it.

`08/09/10` are filled only when you pass the connection library:

```
python scripts/organize_output.py --out <out> --refs <dir with R*_WELD/R*_ADHESIVE> \
       --beads <weld_beads.json> --apply
```

The R parts are hard-linked (they are tens of MB each, never copy them), renamed  
nowhere, and listed in `清单.csv`; `09_焊缝` gets every weld body whose longest  
dimension is >= 20 mm as a *candidate* list. Say "candidate", not "seam": an 8 mm  
nugget chain merged by a 0.35 mm tolerance also comes out long. On the 553-reference  
BIW model the 13 R parts collapsed to 6 288 bodies, P50 = 8.0 mm, 599 of them  
>= 20 mm - most of the library is spot-weld reference, not seam.

Two traps this script handles, both hit for real:

- **The same part number exists twice.** The Skin pass writes `<id>.ansa` at the  
  output root; the Casting pass writes the *good* one into `out/casting/`. The root  
  copy is the failed Skin database and is consistently smaller (8.2 MB vs 13.6 MB  
  on one part). The script prefers `casting/` and parks the stale copy in  
  `_工作目录/_旧版本_Skin阶段/`. Verify by size before trusting either.
- **Parts without a `汇总.csv` row** are leftovers from failed runs. They go to  
  `05_最终失败`, not silently dropped.

The script is idempotent: already-sorted files stay put, so re-running after a  
partial batch is safe. Its reconciliation table prints `应有件 / 待移动 / 已在位`  
and flags any folder whose file count disagrees with the summary - treat a  
non-empty `差 N` column as a bug, not a rounding error.

## Decision rules that matter

**`max_thickness` filters, it does not clamp.** A part above the cap returns 0 and  
becomes indistinguishable from a solid; a `T` that equals the cap is not evidence of  
clipping (four parts really were 3.000 mm at both a 3.0 and a 6.0 cap).

**Skin says nothing reliable about "is this sheet metal".** On one model it returned  
0 for 13 parts up to a 40 mm cap. Repair, then Casting - in that order.

**Repair before giving up.** `base.checks.general.Geometry()` then `try_fix()` in a  
loop, watching the FACE count (`try_fix` returns nothing). Do **not** follow it with  
`RebuildTopology` - on B#### that dropped Skin straight back to 0, and it also  
failed where the check fixed it. `base.CheckAndFixGeometry` is deprecated in v24 and  
silently skips two of the GUI's default checks.

**Owner of the middle surface.** `base.Skin(apply_thickness=True, new_pid=True,
new_part=True)` puts it in its own part with a PSHELL whose `T` is the measured  
wall. Select it through the newly created property, **never** by face-id diff -  
Skin renumbers faces.

**One T per part, from the median.** `CreatePropertiesFromShellsThickness` splits  
fillet regions into a spurious second gauge on stampings; use it only for genuinely  
variable-thickness geometry.

**Thickness is a measurement, not a hint.** Skin writes it; `MidSurfAuto`'s `thick`  
argument only seeds detection; Casting's gauge lands on the elements. All agree.

## Pitfalls that cost real time

- `base.GetShellThickness(deck, entity)` takes the **entity**, not the id.
- After reopening a saved `.ansa`, `CollectEntities(deck, prop, "SHELL")` returns 0  
  even though the elements exist. Link shells through the element card's `PID`.
- NASTRAN nodes are `GRID`, not `NODE`; a zero count is not evidence of absence.  
  Coordinates are `X1/X2/X3`, connectivity `G1..G4`; read connectivity with  
  `CollectEntities(deck, shell, "GRID")`.
- `base.ElementQuality` resolves `ASPECT`, `SKEW`, `WARP`, `TAPER`, `CRASH`,  
  `SQUISH`; `JACOBIAN` and min/max length return the string `'error'` - use  
  `base.CalculateOffElements(details=True)` for those.
- `base.checks` has only `general`, `geometry`, `mesh`, `penetration`.
- `base.SaveAs` and `Output*` return `0`/`1`; check the written file size.
- `base.IsPartForSkin` is wrong in both directions and not monotonic in its  
  tolerance (bolts returned False, 6-face solid blocks returned True). Never decide  
  from it alone.
- A naming convention is not a classification: `_P_` vs `_WP_` held on one bumper  
  model by coincidence.
- `mesh.BatchGenerator()` ignores the target length, and no `SaveMeshParams` edit  
  fixes that (`references/field-notes.md`).
- One part per file: `session.New("discard")` + `base.Open(cat)`, then `SaveAs`.  
  Opening a second CATPart **replaces** the database instead of merging.


## Reporting

State the element count, the actual measured element size, and the per-part  
thickness table. Keep three claims apart: the mesh exists, the thickness is  
measured, the model is engineering-valid (no automatic step asserts the third).  
Say that parts are meshed independently and therefore share no nodes.

## Bundled resources

- `scripts/split_step.py` - **starting point for assembly STEPs**: one STEP per  
  part, assembly transforms baked in, classified into `01_sheet` … `11_solid`  
  with a `_parts.csv` for human review. Pure Python, no ANSA.
- `scripts/process_part.py` - one-part pipeline: name/part-number gate, classify,  
  repair, `Skin`, naming, mesh, save + export.
- `scripts/process_folder.py` - folder driver: `_progress.jsonl`, resume, chunking,  
  worker subsets, mandatory exception list.
- `scripts/mesh_engine.py` - meshing only (`mesh.Mesh` or Batch Mesh).
- `scripts/casting_midsurf.py` - **second pass**: `MiddleGeometry` (faces only) then  
  the chosen engine. Use for every part Skin refuses. Accepts a `folder` or a  
  single `catpart`.
- `scripts/casting_batch.py` - the same second pass as **one ANSA process per  
  part**, with a per-part timeout: a part that hangs costs one part, not the queue.
- `scripts/parallel_batch.py` - N ANSA batch processes over one folder, outside the  
  MCP path: hardlinked slices, per-worker progress, stall watchdog, auto-restart.  
  The only sane way to run hundreds of parts.
- `scripts/make_summary.py` - plain-Python reporting for a finished `parallel_batch`  
  run: reads `_progress.jsonl`, applies the 0f gates (including "does the `.nas`  
  really carry `MAT1`" and "two rows sharing one output path"), writes the four  
  deliverable CSVs, and can scan every deck for disjoint components.
- `scripts/organize_output.py` - sorts a flat output directory into the stage  
  folders of 0h (including `07_有疑问_需复核` and the connection folders  
  `08_焊点`/`09_焊缝`/`10_粘胶`), writes a `_清单.csv` per folder and a  
  `README.md` at the root. Idempotent, dry-run by default. Run it before every  
  handover.
- `scripts/volume_geom.py` - **volume gate, part 1**: closed CAD body -> volume by  
  the divergence theorem on a 2.5 mm facet mesh. Runs inside ANSA, ~40 s per body.  
- `scripts/volume_check.py` - **volume gate, part 2**: `A_mesh x T` against that  
  reference, per part. Pure Python, reads the `.nas` decks, exits 1 on any part  
  outside tolerance, writes `体积校验.csv` / `体积超差清单.csv` / `体积无法校验清单.csv`.  
- `scripts/deck_stats.py` - per-deck statistics off the `.nas`: quad ratio, free  
  edges per 1k, and `--blocks` for per-component area and bbox. This is how you  
  tell a genuinely fragmented mid-surface from an inner-wall/outer-wall part.
- `scripts/casting_midsurf.py` - **second pass**, two paths: `autosurf` (default,  
  `MidSurfAuto`, one connected patch, ~70 s/part) and `middle` (`MiddleGeometry` +  
  your own engine, ~8 s/part, discrete faces). See 0e.
- `scripts/rescue_midsurf.py` - older standalone `MidSurfAuto` wrapper; superseded  
  by `casting_midsurf.py --casting autosurf`, kept for the ad-hoc single part.
- `scripts/inspect_model.py` - read-only survey: entity counts, per-part bbox and  
  area, property thickness, deck verdict.
- `scripts/nas_checks.py` - **the export gate**: parse the `.nas` back with the
  standard library and prove shells, property/node references, one material per
  PSHELL, thickness, edge gates and component count. Runs inside
  `process_part.py`, per deck in `make_summary.py`, or standalone on a file.
- `scripts/material_binding.py` - project material -> the MAT1 the part already
  points at, with read-back and no fallback to the import placeholder.
- `scripts/delivery_io.py` - staging names, atomic publish, and `_failed/`
  preservation: a rejected run never overwrites a good deck.
- `tests/` - four offline suites (49 checks): `test_nas_checks.py`,
  `test_material_binding.py`, `test_delivery_io.py`,
  `test_process_part_glue.py`. No ANSA, no licence:
  `python skills/ansa-midsurface-mesh/tests/test_nas_checks.py`
- `references/ansa-api-verified.md` - exact signatures, versions, negative results.
- `references/step-splitting.md` - the measurements behind *One file, many
  parts*: entity counts, the 7 800-face verification, the three in-degree-0
  entities that break an import, bbox error factors, transform direction.
- `references/field-notes.md` - the measurements behind the rules above.
