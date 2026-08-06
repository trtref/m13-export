# JEH 2 S catalog and CFD source evidence — 2026-08-04

## Verdict

`jeh_2_s` is backed by a real, named engineering-data package rather than a
synthetic fleet-lite substitute. The project operator explicitly reaffirmed
on 2026-08-04 that the data are real. The inspected package contains authored
ANSYS and Missile DATCOM aerodynamic workbooks, SolidWorks mass-property
reports, thrust workbooks, and the associated CAD tree for the two vehicle
configurations.

This record proves the identity and lineage of the data supplied to the
catalog. It does not turn an authored CFD result into independently validated
CFD: no mesh-independence report, solver setup review, correlation campaign,
HIL run, or flight campaign is attached.

## Evidence identity

- Artifact: `jeh_2_s`
- Source-package identity: `M600-02-v11`, dated source root supplied under
  `/home/yoga/FULL/data/بيانات جهاد - 28-07-2026/`
- Evidence recorded at: `2026-08-04`
- Assertion source: JIHAD project operator in the maintenance session
- Identity limitation: the operator assertion is recorded faithfully but was
  not cryptographically authenticated by the repository tooling
- Registry basis: `mixed_real_sources`
- Registry: `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml`

## Raw package snapshot

The inspected source root contained 466 files and 408,094,174 bytes. A
deterministic digest over the SHA-256 of every sorted relative file is:

`81656a90b2abcb7b679854d58306215ed53a4e7443e913508fe2612e6be5568c`

The exact algorithm, count, byte total, and hashes of the fourteen primary
inputs are preserved in
`docs/validation/jeh_2_s/raw_source_snapshot_2026-08-04.yaml`. This includes
the two ANSYS workbooks, four motor-state DATCOM workbooks, two thrust
workbooks, and six empty/full/fuel mass-property PDFs. The workbook hashes
agree with the hashes already authored in `datasheet.yaml`.

The raw package remains outside Git because it is a 391 MiB internal
engineering bundle. The repository snapshot preserves its identity; it does
not pretend to preserve those raw bytes inside this repository.

## Claim matrix

| Data group | Evidence inspected | Supported source claim | Boundary or known discrepancy |
| --- | --- | --- | --- |
| Vehicle identity | Named M600-02-v11 package, CAD tree, `datasheet.yaml`, root/stage YAML | Real two-configuration engineering model | No serial-numbered manufactured-article record |
| Mass, CG, inertia | Six SolidWorks mass-property PDFs | Empty/full configuration mass properties originate in the supplied engineering package | Booster propellant differs between full-minus-empty, fuel-part report, and integrated mass flow; catalog retains the disclosed full-minus-empty policy |
| Static/damping/control/roll aero | Two dated ANSYS workbooks and canonical stage CSVs | Runtime aero tables are sourced from the supplied engineering analyses | No independent solver review, mesh-independence report, or wind-tunnel correlation |
| Motor-state axial force | Four Missile DATCOM workbooks, six preserved source CSVs, four runtime 3-D CA tables | Motor-on/off grids preserve authored Mach/alpha/Reynolds cells with documented symmetry conversion | Previous full audit retains an open high-Mach warhead cell reconciliation; source reality is not numerical validation |
| Thrust and mass flow | Two thrust workbooks and 24,734/18,342-row runtime curves | Both powered configurations use supplied thrust/mass-flow data | No load-cell calibration or static-fire campaign report attached |
| Launcher support | `launcher_support_caa.csv` and catalog disclosure | Runtime launcher-only CAA input is traceable | It is explicitly a Raj-derived proxy, not JEH CFD or measurement |

## Repository source snapshot

The Rule #95 registry binds the canonical root YAML, both stage YAMLs, all
stage aero and thrust CSVs, all six preserved conversion-source CSVs, the
launcher proxy, `datasheet.yaml`, and the raw-package snapshot to exact
SHA-256 values. `tools/check_physical_validation_level.py --check` fails if
any bound repository file is missing or changes without reviewed evidence.

The existing JEH integration tests additionally reconstruct the four runtime
CA tables and both fin-drag tables from their preserved source CSVs and prove
that both powered stages reach the runtime loader.

## Evidence boundary

This is non-promotional source evidence. It establishes that `jeh_2_s` is
backed by real supplied engineering data and records exactly which parts are
source-derived or proxy-derived. It does **not** establish mesh independence,
wind-tunnel validation, execution of the flight binary on hardware, or a
flight result.

Accordingly, `physical_validation_level` remains `catalog_only` until a
qualification report satisfying the next Rule #95 rung is attached. The
source truth is now explicit and machine-gated separately from that validation
ladder.
