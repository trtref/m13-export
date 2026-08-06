# SAIER catalog and GOZ source evidence — 2026-08-04

## Verdict

`SAIER` is the display identity of the stable catalog artifact
`rocket_canard_single_Sa_r`. Its vehicle data are backed by the real internal
GOZ/M325C engineering dataset, not by a synthetic fleet-lite model. The
project operator explicitly reaffirmed on 2026-08-04 that SAIER's data are
real.

The repository contains a durable, complete M325C model snapshot and a
deterministic importer. The original GOZ runtime source and all five raw
aerodynamic/propulsion inputs referenced by that snapshot were also present
in the parent workspace during this audit; their current SHA-256 values
matched the committed snapshot exactly.

## Evidence identity

- Display name: `SAIER`
- Stable artifact ID: `rocket_canard_single_Sa_r`
- Physical/source identity: GOZ `M325C Vehicle`
- Runtime source: `GCS/vehicles/reference.js`
- Evidence recorded at: `2026-08-04`
- Assertion source: JIHAD project operator in the maintenance session
- Identity limitation: the operator assertion is recorded faithfully but was
  not cryptographically authenticated by the repository tooling
- Registry basis: `mixed_real_sources`
- Registry: `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml`

## Raw source verification

The canonical committed model snapshot is
`web/public/data/rocket_models/rocket_canard_single_Sa_r/provenance/goz_m325c_reference.json`
with SHA-256
`6adf15f9a3cf9e0fc96cd823b204f658c093a5b3e0d7b369acffef5a5b45d9ff`.
It contains the complete plant and aerodynamic arrays consumed by the
importer, plus the following upstream identities:

| GOZ source | SHA-256 | Role |
| --- | --- | --- |
| `GCS/vehicles/reference.js` | `da13ebea466ff430ad85bdd4206e4d73a6b88a46dda0ed4f3647e1b46cfc8f40` | M325C plant and runtime aerodynamic objects |
| `SA-data/AERO/m325_aero_coaf/M325cP3.dat` | `6a2ca80ce769486937af09aff3232f71dc1168c9782ad617890c3dd7678dd924` | Raw aerodynamic source |
| `SA-data/AERO/m325_aero_coaf/M325cR.dat` | `7ea6e806049f1da2b5e631d145359a375d31b323c22f6896d9c7b9c4976271a7` | Raw aerodynamic source |
| `SA-data/AERO/m325_aero_coaf/M325cf2.DAT` | `02e8ddb700dbea3e526a8788f4e71de08a70a410a44547f47506755e5befa987` | Raw fin-control source |
| `SA-data/AERO/m325_aero_coaf/M325cn2.DAT` | `941fa7c1df8778233df6a1fe41a99d1060eba4a071dd73d3141996e68a3c5b8b` | Raw normal-force source |
| `SA-data/THRST/thrust-(SA-444)-(22-11-2025)-(mass=472.38-kg).csv` | `76b5f723d268bd0a7eb7a4bd272c59ae56533e743c48e233357fde322318918e` | SA-444 thrust and mass-flow trace |

The raw files live under `/home/yoga/FULL/goz/...`, outside this Git checkout.
Their bytes are therefore not claimed as repository-retained evidence; the
committed JSON snapshot is the durable source representation and preserves
their exact identities.

## Claim matrix

| Data group | Evidence inspected | Supported source claim | Boundary |
| --- | --- | --- | --- |
| Identity | GOZ `M325C Vehicle`, catalog metadata, operator confirmation | SAIER is the catalog name for the GOZ/M325C-backed artifact | `Sa_r` remains the stable software ID, not another airframe |
| Geometry and mass | Complete GOZ plant snapshot and importer assertions | Length, diameter, area, canard topology/station, mass, CG, inertia, nozzle, and reference station come from GOZ | No manufacturing serial/build record attached |
| Aerodynamics | Complete GOZ arrays plus four raw `.dat` identities | Static CN/CM, damping, motor-state CA, canard control, roll, and fin drag are source-derived | Originating CFD/DATCOM method, mesh independence, and tunnel correlation are not established here |
| Propulsion | SA-444 raw trace identity and 3,525-point snapshot arrays | Catalog thrust and mass-flow curve is source-derived and closes cumulative burned mass to GOZ propellant mass | No load-cell calibration or static-fire report attached |
| Actuator model | GOZ plant anchors and `hardware.yaml` | Natural frequency, damping, delay, position/rate limits, and four-actuator topology reproduce the GOZ model | Model parameters are not bench/HIL feedback evidence for a physical actuator set |
| Conversion | `tools/import_goz_m325c.py` and committed snapshot | Every runtime aero/thrust CSV is deterministically regenerated with explicit drag, damping, fin-sign, and roll conventions | Conversion parity is not physical validation |

## Reproducibility and runtime reach

`tools/import_goz_m325c.py --check` validates snapshot structure and the
M325C metadata, regenerates the expected nine aero/thrust CSV outputs in
memory, and fails on any byte drift. During this audit it reported zero
changed files and the expected snapshot SHA-256.

The Rule #95 registry additionally binds the root vehicle YAML, datasheet,
hardware model, committed GOZ snapshot, importer, and every generated
aerodynamic/propulsion CSV to exact SHA-256 values. This makes source-evidence
drift fail the same blocking registry gate used for Qabthah1, JEH, and M180.

## Evidence boundary

This is non-promotional source evidence. It establishes that SAIER's catalog
physics originate in the real supplied GOZ/M325C dataset and that the runtime
tables reproduce the committed source snapshot. It does **not** establish CFD
mesh independence, wind-tunnel correlation, real actuator feedback, execution
of the flight binary on hardware, or a flight-correlation campaign.

Accordingly, `physical_validation_level` remains `catalog_only` until a
qualification report satisfying the next Rule #95 rung is attached. That
level now means “no qualifying campaign evidence beyond the recorded source
identity”; it no longer misclassifies SAIER's data as fictional or paper-only.
