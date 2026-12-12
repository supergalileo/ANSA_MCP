# CAEWeave

**AI-Powered CAE Workflow Automation**

> Connect Tools. Automate Workflows. Verify Engineering.

[中文](README.md) · English

An AI-driven CAE automation platform for automotive structural simulation. The parts
of pre-processing that are repetitive yet have a clear pass/fail — part splitting,
mid-surfacing, meshing, bolted / welded / spot / adhesive / bushing joints, stiffness
and modal case setup, "what did this step actually change" — are packaged as tools and
skills an AI agent can call: describe the task, the agent picks an MCP tool or runs a
skill script, and the result is **verified** (read the deck back, diff a snapshot, pass
the deck gates) instead of just reported as "done".

The execution platform today is **BETA CAE ANSA**, over its official **Inter ANSA
Protocol (IAP)** — scripts run inside the ANSA process against the real database, not
menu-clicking RPA. The layering ("connectors + skills") leaves room for other
pre-processors and solvers; see [Architecture](#architecture) and
[Roadmap](#roadmap--planned).

| | |
|---|---|
| Version | dated; see [CHANGELOG](CHANGELOG.md) |
| Tested on | Windows 10, ANSA 24.1.2 (23.0.0+ claimed, unverified per release) |
| Size | 22 MCP tools · 10 agent skills · offline test suites |
| Licence | MIT |

## What it does

| # | Capability | Status | What it actually is |
|---|---|---|---|
| 1 | **AI ↔ CAE integration** | shipped (ANSA) | 22 MCP tools + 10 agent skills; the agent calls a tool, the tool runs real Python inside ANSA |
| 2 | **Pre-processing automation** | shipped | STEP assembly split & classification, mid-surfacing (with a second rescue pass), shell meshing driven by `.ansa_mpar` / `.ansa_qual`, bolts (2×RBE2 + CBAR), seam welds (4 representations), spot welds (ACM, per layer 2T/3T/4T/5T), adhesive (thickness = shell gap), rubber bushings (CBUSH) |
| 3 | **Workflow automation** | shipped | directory batch with `_progress.jsonl` resume, chunking, parallel workers, four delivery tables + quality gates, failed parts kept out of the delivery folder |
| 4 | **Model QC & verification** | shipped | `snapshot` / `diff` / `verify`, exported `.nas` read back and checked, connection deck gates, idempotent write ledger that separates "the API returned" from "the model changed" |
| 5 | **Analysis assistance** | shipped (cases + DSA) | VTD-DS-071 torsion / bending / modal case-control headers in two formats; OptiStruct SOL 200 native DSA thickness sensitivity → `.sens` ranking and a Markdown report |
| 6 | **Extensible connector architecture** | layering in place, integrations pending | connectors and skills are independent; HyperMesh, other pre-processors and solvers are [Roadmap](#roadmap--planned), **no code yet** |

## Architecture

```
AI agent (WorkBuddy / Claude Code / Cursor / Codex)
      │  MCP (stdio)
      ▼
┌──────────────────────── CAEWeave ────────────────────────┐
│  Connector layer   ANSA MCP  ← the first connector       │
│                    ansa_mcp_server.py · 22 tools · ledger│
│                    ansa_iap.py (IAP wire protocol)        │
│  Skill layer       10 agent skills: SKILL.md + scripts   │
│                    four run on decks, no ANSA            │
│  Verification      ansa_checks (snapshot/diff/verify)    │
│                    deck gates + read-back in each skill  │
└──────────────────────────────────────────────────────────┘
      │  IAP: TCP 127.0.0.1:<port>
      ▼
BETA CAE ANSA process (started with -listenport)
      │  executes the script inside its own process
      ▼
ansa.base / ansa.mesh / … → the real ANSA database
```

**ANSA MCP has not gone away — it is CAEWeave's ANSA connector.** The rebrand touches
documentation and metadata only: all 22 tool names, skill directory names, the `ansa`
entry in `mcp.json`, the environment variables (`ANSA_MCP_TIMEOUT`,
`ANSA_MCP_RESULT_LIMIT`, `ANSA_MCP_WORKSPACE`) and the `ansa-mcp` / `ansa-mcp-doctor`
commands keep working as before (`caeweave` aliases added, see
[USAGE.md](USAGE.md) §2.5).

The official reference implementation in `<ANSA>/scripts/RemoteControl/` is not
used: it reads `recv()` with the wrong length, references an undefined variable
when decoding string TLVs, and has no handshake retry — which makes gui-mode
launches fail with WinError 10054. `ansa_iap.py` is a rewrite.

### The BIW stiffness chain

| Stage | Skill | Answers | Output |
|---|---|---|---|
| G0 baseline | `biw-optimization-workflow` | what the convention is (torque / seats / measure points / K0) | `plan.json` |
| G1 screen | `biw-thickness-sensitivity` | **which parts** are worth touching (ΔK%/kg) | `sens_rank.csv` |
| G2 layout | `biw-overlay-topology` | **where on that part** to add material | `.dens` + thresholded area / added mass |
| G3 verify | outside this repo | gain with a real patch, offset and spot welds | a re-solved deck |

`plan.py` runs G0→G1→G2 and gates both hand-offs: the DSA baseline more than 1 % away
from G0 stops the chain, and an unconverged G2 is reported as a candidate layout,
never as a stiffness gain.

### Roadmap / Planned

Explicitly separated from what has actually been run — none of this exists yet:

| Item | Status | Note |
|---|---|---|
| HyperMesh connector | Planned | No code. When built it follows the same connector contract: separate process, wire protocol, idempotent writes, verifiable results |
| Abaqus / ANSYS solver invocation | Planned | No code. The only solver automation today is OptiStruct (SOL 200 DSA for the thickness skill), submitted via `optistruct.bat` and parsed from `.sens` — not a general solver wrapper |
| Nastran solve execution | Planned | Nastran decks (`.bdf`) are *generated* only; submission is not implemented |
| Hemming (`Hemming_Type`) | Partly | Splitting/classification shipped; hemming not implemented — see [HANDOFF.md](HANDOFF.md) |

## Install (3 steps)

Requirements: Windows, ANSA installed, Python 3.10+.

```bash
git clone https://github.com/supergalileo/CAEWeave
cd CAEWeave
pip install -r requirements.txt      # mcp 1.x (FastMCP) and 2.x (MCPServer) both work
```

```bash
# 2. let the doctor find ANSA and print a ready-to-paste config
python ansa_doctor.py
```

```json
// 3. merge into your client's mcpServers (WorkBuddy: ~/.workbuddy/mcp.json)
{
  "mcpServers": {
    "ansa": {
      "command": "<path to python.exe>",
      "args": ["<repo>/ansa_mcp_server.py"],
      "env": { "ANSA_HOME": "<ANSA install folder>" }
    }
  }
}
```

Then ask the client to call `ansa_status` (read-only, does not launch ANSA), and
`ansa_launch` when you want a session. Full walkthrough and troubleshooting:
[USAGE.md](USAGE.md).

`ansa_doctor.py` scans the registry, the usual install roots and `PATH`, lists
every ANSA version it finds, checks the `ansa` entry in your `mcp.json`, and
prints the snippet above with real paths. Exit code 0 = usable, 1 = config needs
updating, 2 = no ANSA found.

Installing as a package is also supported (`pip install .`, console scripts
`caeweave` / `caeweave-doctor`, with `ansa-mcp` / `ansa-mcp-doctor` kept as aliases).
`uvx --from git+https://github.com/supergalileo/CAEWeave
caeweave-doctor` works for the doctor; a wheel install does not carry the 6 MB API
index, so point `ANSA_API_INDEX` at a clone or run `tools/build_api_index.py`.

## The 22 tools

| Group | Tools |
|---|---|
| Session | `ansa_status` `ansa_launch` `ansa_attach` `ansa_shutdown` |
| Execute | `ansa_run_python` `ansa_run_async` `ansa_job_status` |
| Files | `ansa_open` `ansa_save` `ansa_export` |
| Model | `ansa_model_info` `ansa_list_entities` `ansa_get_entity_values` |
| Verify | `ansa_snapshot` `ansa_diff` `ansa_verify` `ansa_step_history` |
| Mesh | `ansa_mesh` |
| GUI | `ansa_screenshot` `ansa_gui_state` `ansa_gui_menu` |
| Docs | `ansa_api_search` |

## The 10 skills

| Skill | Input → output |
|---|---|
| `ansa-midsurface-mesh` | thin-walled CAD → mid-surface → shell mesh at target size; measured gauge written to PSHELL; batch, resume, second-pass rescue, export gate, volume gate |
| `ansa-bolt-connection` | bolt solids → axis → 2×RBE2 + CBAR (PBARL ROD), ring completeness checked by angle gap |
| `ansa-seam-weld` | weld beads → centreline → seam line → 4 representations, with post-fixes for the DIM1 and MAT1 the exporter drops |
| `ansa-bushing-connection` | rubber parts → axis → 2×RBE2 + CBUSH/PBUSH, K1..K6 from the bushing formula, zero-length or real-span |
| `ansa-spot-weld` | weld nuggets → layer count measured on the mesh → ACM (CHEXA + RBE3), grouped into 2T/3T/4T/5T |
| `ansa-adhesive-connection` | adhesive bodies → both plates → hexa + RBE3 at shell gap, grouped by adhesive type |
| `biw-stiffness-header` | BIW bulk deck → torsion / bending / modal case-control headers per VTD-DS-071, RBE2 seat picking with a top-view SVG for confirmation (no ANSA) |
| `biw-thickness-sensitivity` | OptiStruct SOL 200 DSA deck → `.sens` ranking, +10 % / −10 % scenarios, Markdown report (no ANSA) |
| `biw-overlay-topology` | overlay-shell topology design domain: duplicate candidate panels on the same nodes, new element ids, T0 = 0, volume-fraction-constrained compliance minimisation → where reinforcement belongs (no ANSA) |
| `biw-optimization-workflow` | orchestration only: one `plan.json` freezes the baseline convention, G1 picks parts by ΔK%/kg, G2 emits the overlay config, and the gates refuse a mismatched baseline or an unconverged layout (no solver, no FE parsing) |

Each skill ships `SKILL.md` (triggers, workflow, pitfalls) and `scripts/` you can
`exec` directly — the MCP server is optional for them.

## Evidence, not claims

Every write tool requires an `operation_id`, recorded to disk **before** the
script is sent. A retry is answered from the ledger, not re-executed:

| Ledger state | Retry with the same id |
|---|---|
| `success` | returns the stored result, ANSA is not touched |
| `pending` / `unknown` | refused: `OUTCOME_UNKNOWN` |
| `partial` | refused: entity counts prove the model changed; `ansa_diff`, then a new id |
| `failed` | may run again (nothing was applied) |

Every reply ends with one line that separates the layers:

```
evidence: transport=ok · script=returned · model=GRID +1 · engineering=unverified
```

`engineering` is never upgraded automatically. A changed entity count proves the
count changed, not that the mesh is right.

Failure modes are kept apart: `TRANSPORT_FAILED` (safe to retry),
`OUTCOME_UNKNOWN` (do **not** retry — read the model back first),
`SCRIPT_ERROR` (retryable).

For the meshing skill the same rule continues to the file the solver reads:
`nas_checks.py` parses the exported `.nas` (shells, GRID/PSHELL references, one
MAT1 per PSHELL, thickness, edge gates, components), `material_binding.py` writes
the project material and reads it back, and `delivery_io.py` publishes through a
staging name so a rejected run never overwrites a good deck.

## Measured, on real body-in-white data

| Batch | Parts | Delivered | Excluded / unresolved | Shell elements |
|---|---|---|---|---|
| Main pass (Skin) | 540 | 382 (70.7%) | 129 standard parts / 9 unresolved | — |
| Casting second pass | 24 | 20 | 4 | — |
| **Total delivered** | 540 | **402 (74.4%)** | 129 / 9 | 1 742 602 |

Performance (ANSA 23.0.0, GT 710, Win10): launch 12.8 s gui / 4.0 s batch;
64 MB STEP import 46.9 s (11 675 CAD faces, 109 PSHELLs); screenshot 0.9–1.2 s;
17-part assembly mid-surface + 5 mm mesh 278 s.

## Tests

```bash
python tests/test_ledger.py      # offline: idempotency ledger, 47 checks
python tests/test_checks.py      # offline: snapshot/diff/verify script contract
python tests/test_baseline.py    # offline: measured baselines and their gates
python tests/test_doctor.py      # offline: install discovery and config checks
python tests/test_mcp.py         # MCP stdio contract, no ANSA
python tests/test_server.py batch   # starts ANSA (licence)
python tests/test_gui_tools.py      # starts ANSA gui (licence)
```

The skill suites are offline too:
`skills/ansa-midsurface-mesh/tests/test_nas_checks.py` and its three siblings.
CI runs only the offline set (`.github/workflows/offline-tests.yml`) on Python
3.10 / 3.11 / 3.13.

## Known limits

- **Windows only.** IAP and the ANSA install layout are Windows-bound.
- **One instance per server.** One MCP process manages one ANSA process; IAP
  accepts a single client per connection.
- **IAP is synchronous.** A long script freezes the ANSA GUI and cannot be
  cancelled; `pump()` in a loop keeps the window responsive.
- **Deck type names.** In a Nastran deck nodes are `GRID` (not `NODE`); a wrong
  name silently returns zero entities.
- **No assembly solver setup.** Parts are meshed independently; joints are the
  skills above — bolt, seam weld, spot weld (ACM: CHEXA + RBE3, layer count
  measured, 2T/3T/4T), adhesive (adhesive: CHEXA + RBE3, thickness = shell gap)
  and bushing. Hemming is **not** implemented.
- **Engineering judgement stays human.** Tools report counts, diffs and
  structural checks; they do not decide whether the result is right.
- **Version coverage is one release deep.** 24.1.2 is measured; 23.x is claimed,
  not certified. Re-verify on any other build.

## Docs

| File | Content |
|---|---|
| [USAGE.md](USAGE.md) | install, MCP config, skill setup, troubleshooting |
| [HANDOFF.md](HANDOFF.md) | current state, conventions, unverified items, roadmap (read this first when taking over) |
| [CHANGELOG.md](CHANGELOG.md) | what changed and why, including negative results |
| [tests/README.md](tests/README.md) | how the test layers work |
| [skills/ansa-midsurface-mesh/SKILL.md](skills/ansa-midsurface-mesh/SKILL.md) | the meshing workflow in detail |
| [docs/](docs/) | design surveys (connection API) |

MIT, see [LICENSE](LICENSE).
