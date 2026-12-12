# Tests

Layered, from cheapest to most expensive. Only the offline ones are safe to
run casually; the rest start ANSA and consume a licence.

| File | Starts ANSA | Duration | What it covers |
|---|---|---|---|
| `test_ledger.py` | no | <1 s | idempotency ledger, OUTCOME_UNKNOWN / PARTIAL / MCP_PRECONDITION classification, strict booleans, evidence formatting (47 checks) |
| `test_checks.py` | no | <1 s | snapshot/diff/verify generated-script contract: parses, ends with an expression, 3D area formula, no stray `%` (25 checks) |
| `test_doctor.py` | no | <1 s | install discovery (env / registry / PATH / roots / drive scan / config `ANSA_HOME`), version ordering, `mcp.json` entry validation, paste-ready snippet (20 checks) |
| `test_launch_home.py` | no | <1 s | `resolve_ansa_home()`: usable `ANSA_HOME` wins, a stale one must not shadow a real install, discovery failure falls back, the error names the doctor (9 checks) |
| `test_fmt.py` | no | <1 s | result formatter contract: notes are rendered, a failed census is never printed as "unchanged", a refusal never claims a model change, and `get_entity_values` builds a script that ends in an expression (13 checks) |
| `test_mcp.py` | no | ~3 s | MCP stdio handshake, tool list, a read-only tool call |
| `test_sync_skills.py` | no | <1 s | `tools/sync_skills.py` on temp dirs: copy, detect a changed file, detect and prune a stale one, `--no-prune`, `--check` exit codes (15 checks) |
| `test_no_abs_paths.py` | no | <1 s | no drive-letter paths in the living docs (`CHANGELOG.md` exempt): placeholders only. `http(s)://` is stripped first so an `<svg xmlns=...>` literal is not mistaken for a drive path (5 checks) |
| `skills/biw-stiffness-header/tests/test_build_cases.py` | no | ~3 s | VTD-DS-071 case headers on a synthetic model: `F = 2.0e6 / b` uses the left-right y span (the sibling skill got half the torque from `load[0]`, so the number is asserted, not just the card layout); `EIGRL` is `SID,V1,V2,ND` with ND an integer; a model with its own `SOL/CEND/SUBCASE` must not put a second `BEGIN BULK` in the new deck (`key = line[:8]` reads `"BEGIN BU"`, so the old `== "BEGIN"` never matched); models that still carry `SPC1`/`FORCE` with our ids are reported because Nastran unions same-SID constraints silently; RBE2 quadrant picking and the confirmation SVG (72 checks) |
| `skills/biw-thickness-sensitivity/tests/test_build_deck.py` | no | ~3 s | DSA deck builder + `.sens` parser + report: model case control is stripped (a second `BEGIN BULK` is a hard `#2452`), `DEQATN` equation at column 17, `DCONSTR` bound keeps its decimal point, torque summed from load coordinates (two points per side ≠ half), `NEGKTOR` sign, `.sens` blocks mapped by response name, SVG is valid XML. 2026-12-12 additions: every case needs **its own** stiffness lower bound (`lower_by_case`; KTOR N·m/deg vs KBEND N/mm cannot share one scalar), multi-case + `objective=stiffness` is refused instead of silently optimising only subcase 1, `response_sign` is the only way to flip dK (the statistical 90%-negative rule is gone), block-length and response-name mismatches are fatal instead of guessed, and the runner clears/validates `.out/.0.sens/.slk` as one set (78 checks) |
| `skills/biw-overlay-topology/tests/test_overlay.py` | no | ~3 s | overlay design domain: the copy shares the original node ids (a new node set would change the DOF count), new element ids clear **every** C-card (a deck with CHEXA above the shell max produced `ERROR 13 Element repeated`), overlay PSHELL stops after PID/MID/T so `T0` stays 0, DTPL is fixed-field with ≤6 PIDs and `MEMBSIZ` on a `+` line (free format caps at 9 fields → `#1993`; PID continuations → `#1485/#1490`), mass from `MAT1` RHO in t/mm³ (field 5 once the name is stripped), `DESOBJ` lands in the **target** subcase even when the deck has no `DISPLACEMENT/STRESS`, `INCLUDE` recursion, large-field `GRID*`/`CQUAD4*`, and hard errors for `CQUAD8`/unresolved PID/bad RHO/ambiguous `selection`/missing torque; `.dens`/`.out` with `K = T²/(2C)`, and a `mass_kg_target` budget that build_overlay converts to a volume fraction itself (53 checks) |
| `skills/biw-optimization-workflow/tests/test_workflow.py` | no | ~1 s | orchestration gates: G0 reads the same K the two skills will use (compliance `T²/(2C)` and the `KTOR` equation must agree within 1 %), G1 refuses a DSA baseline more than 1 % away from G0 and drops non-positive dK unless forced, G2's config carries only the **kg** budget (the volume-fraction conversion belongs to build_overlay, which knows area and density), and the report refuses to claim a stiffness gain while G2 is unconverged (29 checks) |
| `test_shadowing_check.py` | no | <1 s | `tools/check_shadowing.py`: an F823-class bug (a function reads a module, then assigns to the same name) is reported; assign-then-read, parameters and `global` are not. Also asserts the repository itself has zero hits (13 checks) |
| `test_baseline.py` | no | <1 s | executable baselines: `baselines/midsurface_540.json` (doc-derived, 7 checks) and `baselines/gemo_95.json` (measured here, 10 checks). Part/shell counts, Casting passes, hardware breakdown, PSHELL thickness read from the delivered decks, shared-output gates; `--selftest` (18 checks) proves the gates fire on drift |
| `test_server.py` | yes, batch | ~20 s | real meshing session: operation-id replay, entity-count delta, overwrite guards (8 assertions) |
| `test_gui_tools.py` | yes, gui | ~25 s | whole-window capture, gui state, module-menu switch, async job dispatch + live log |
| `manual/gui_regression.py` | yes, gui | ~25 s | every tool once, in a throwaway model |
| `manual/step_pipeline.py` | yes, gui | minutes | STEP import and meshing timing on a real CAD file |

Run from the repository root with the interpreter that has `mcp` installed:

```bash
python tests/test_ledger.py          # offline, no licence
python tests/test_checks.py          # offline, no licence
python tests/test_doctor.py          # offline, no licence
python tests/test_launch_home.py     # offline, no licence
python tests/test_fmt.py             # offline, no licence
python tests/test_mcp.py             # stdio contract, no licence
python tests/test_shadowing_check.py # module-shadowing gate (F823 class), no licence
python tools/check_shadowing.py      # the gate itself over the whole repo
python skills/biw-stiffness-header/tests/test_build_cases.py       # VTD-DS-071 case headers, no licence
python skills/biw-thickness-sensitivity/tests/test_build_deck.py   # DSA deck/parse/report, no licence
python skills/biw-overlay-topology/tests/test_overlay.py           # overlay design domain + .dens, no licence
python skills/biw-optimization-workflow/tests/test_workflow.py     # orchestration gates, no licence
python tests/test_baseline.py        # baseline file sanity; add --selftest or an out_dir
python tests/test_baseline.py --baseline tests/baselines/gemo_95.json out/gemo_run2 --casting out/gemo_cast3
                                     # assert a finished gemo run against the measured baseline
python tests/test_server.py batch    # launches and shuts down a batch instance
python tests/test_gui_tools.py       # launches a gui instance, checks the GUI tools
python tests/manual/gui_regression.py gui
python tests/manual/step_pipeline.py path/to/model.step
```

The spot-weld skill ships its own offline suites (20 checks, no ANSA, no licence):

```bash
python skills/ansa-spot-weld/tests/test_spot_audit.py       # plate count per spot
python skills/ansa-spot-weld/tests/test_spot_verify.py      # deck gates
python skills/ansa-spot-weld/tests/test_spot_build_glue.py  # descending find_exactly, fake manager
```

The adhesive skill ships its own offline suites (14 checks, no ANSA, no licence):

```bash
python skills/ansa-adhesive-connection/tests/test_adh_audit.py    # plate pairing, class rules
python skills/ansa-adhesive-connection/tests/test_adh_verify.py   # deck gates, brick thickness
```

The meshing skill ships its own offline suites (no ANSA, no licence):

```bash
python skills/ansa-midsurface-mesh/tests/test_nas_checks.py
python skills/ansa-midsurface-mesh/tests/test_material_binding.py
python skills/ansa-midsurface-mesh/tests/test_delivery_io.py
python skills/ansa-midsurface-mesh/tests/test_process_part_glue.py
python skills/ansa-midsurface-mesh/tests/test_split_instances.py
python skills/ansa-midsurface-mesh/tests/test_split_classes.py
python skills/ansa-midsurface-mesh/tests/test_parallel_batch_reset.py  # --reset clears both journals
python skills/ansa-midsurface-mesh/tests/test_volume_check.py           # 13: fixed-8-column .nas, volume gate, divergence theorem
python skills/ansa-midsurface-mesh/tests/test_target_length.py          # 7: mpar rewrite and --target plumbing
```

The seam-weld skill ships two offline suites (no ANSA, no licence):

```bash
python skills/ansa-seam-weld/tests/test_seam_final_export.py  # deck export + RBE2 read-back
python skills/ansa-seam-weld/tests/test_connection_fixes.py   # 10: no-FE detection, fe_type, rigid-element cleanup
```

The bolt skill ships one (no ANSA, no licence):

```bash
python skills/ansa-bolt-connection/tests/test_bolt_files.py    # 4: CAD suffixes, missing paths, skipped report
```

`volume_geom.run()` still needs a real ANSA; only its `shell_volume()` is covered
offline, with fake entities. The bolt suite injects a fake `ansa` module because
`bolt_connection.py` imports it unconditionally at module level.

`test_gui_tools.py` needs `ANSA_HOME` set, and it launches its own instance:
IAP accepts a single client, so it cannot share the connection the MCP server
already holds to a running session.

`test_ledger.py` and `test_server.py` print `N passed, M failed` and exit
non-zero on failure, so they work in CI without pytest.

`.github/workflows/offline-tests.yml` runs the offline subset above on Python
3.10 / 3.11 / 3.13 for every push and pull request; ANSA-dependent tests stay
manual by design.

## Measured baselines

`baselines/gemo_95.json` is measured on this machine: 95 real CATParts under
`gemo/`, ANSA 24.1.2, two workers, then a Casting second pass over the 12
Skin failures. Part classification is stable run to run (two runs: 95/95 same
status), shell-element counts drift about 0.8% between runs, so that assertion
allows 2%. `out/gemo_run2` plus `out/gemo_cast3` is the reference run; the file's
`known_issues` lists what the 38-part "hardware" bucket is really made of.

`baselines/midsurface_540.json` stays doc-derived (`reproduced_locally: false`)
because the 540-part source folder is not on this machine — its numbers are
copied from README/field-notes and the file says so.

## What "passing" does not mean

`test_ledger.py` and `test_mcp.py` prove the Python logic and the transport.
They do not prove that ANSA's API behaves as expected, that a mesh is any good,
or that a solver deck runs. `test_server.py` proves a handful of behaviours on
one ANSA release with one deck. Engineering validity is never asserted by any
test here.
