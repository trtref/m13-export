# M180-IS-01-v2 catalog and engineering source evidence — 2026-08-04

## Verdict

`m180_is_01_v2` is backed by a real, named engineering-data package rather
than a synthetic fleet-lite substitute. The project operator explicitly
reaffirmed on 2026-08-04 that the data are real. The inspected package contains
ANSYS aerodynamic grids and workbook, SolidWorks mass-property reports and CAD
artifacts, STEP reference geometry, and an authored thrust workbook.

This record proves the identity and lineage of the supplied catalog data. It
does not claim that the originating analyses have independently passed CFD
qualification, hardware-in-the-loop testing, or flight validation.

## Evidence identity

- Artifact: `m180_is_01_v2`
- Source-package identity: `M180-IS-01-v2`
- Inspected source root:
  `/home/yoga/FULL/data/FROM_ARCHIVE_ALL_ROCKET/M180-IS-01-v2`
- Evidence recorded at: `2026-08-04`
- Assertion source: JIHAD project operator in the maintenance session
- Identity limitation: the operator assertion is recorded faithfully but was
  not cryptographically authenticated by the repository tooling
- Registry basis: `mixed_real_sources`
- Registry: `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml`

## Raw package snapshot

The inspected source root contained 66 files and 28,770,798 bytes. A
deterministic digest over the SHA-256 of every sorted relative file is:

`6d62b520a475e9c1dae05daa13f3ef8996502b877123dd93184b5dc0987c4036`

The exact algorithm, count, byte total, and hashes of eleven primary inputs
are preserved in
`docs/validation/m180_is_01_v2/raw_source_snapshot_2026-08-04.yaml`. They cover
the ANSYS workbook and four aerodynamic `.dat` grids, authoritative thrust
workbook and secondary thrust trace, three mass-property PDFs, and the STEP
reference geometry.

The raw 28 MiB engineering package remains outside Git. The repository
snapshot preserves its inspected identity; it does not claim that the raw
bytes themselves are stored here.

## Claim matrix

| Data group | Evidence inspected | Supported source claim | Boundary or known discrepancy |
| --- | --- | --- | --- |
| Geometry | STEP reference geometry, SolidWorks package, root YAML | Length, diameter, reference area, and nozzle geometry are tied to the supplied package | X-tail configuration is an inference disclosed in YAML, not an explicit source statement |
| Mass, CG, inertia | EMPTY, FULL, and fuel SolidWorks reports | Catalog empty/full mass properties and lateral CG offset originate in the supplied reports | Propellant values differ: full-minus-empty 35.845983 kg, fuel PDF 35.27 kg, workbook metadata 35.3 kg; catalog deliberately preserves full/empty closure |
| Aerodynamics | ANSYS workbook and four `.dat` grids; seven canonical runtime CSVs | Static, damping, fin-control, roll, and motor-state axial data originate in the supplied analysis package | No mesh-independence report, solver setup review, or wind-tunnel correlation attached |
| Thrust and mass flow | `thrust_M180_L_v3_e8.xlsx` sheet `Th`; 6,892-row runtime curve | Runtime thrust/time/mass-flow data are source-authored rather than synthesized | Sparse `.dat` trace is only a secondary cross-check and has a disclosed non-monotonic trailing row |
| Avionics and actuators | `hardware.yaml` | None; the file is retained so its boundary remains visible | Explicit SITL placeholder, inferred fins/servos, and no real avionics or actuator datasheet in the source package |

## Repository source snapshot

The Rule #95 registry binds the canonical YAML, all seven aerodynamic and
propulsion CSVs, the explicit placeholder `hardware.yaml`, and the raw-package
snapshot to exact SHA-256 values. Any missing or changed bound file makes
`tools/check_physical_validation_level.py --check` fail until the evidence is
reviewed and re-recorded.

The prior source audit also established an exact 6,892/6,892 workbook-to-CSV
thrust export and a 2.04% integrated mass-flow difference relative to the
catalog propellant mass, within the project's declared 3% consistency bound.

## Evidence boundary

This is non-promotional source evidence. It establishes that
`m180_is_01_v2` is backed by a real supplied engineering package and records
the few inferred or placeholder fields separately. It does **not** establish
mesh independence, wind-tunnel validation, real flight-hardware configuration,
flight-binary HIL, or a flight result.

Accordingly, `physical_validation_level` remains `catalog_only` until a
qualification report satisfying the next Rule #95 rung is attached. The
source truth is now explicit and machine-gated separately from that validation
ladder.
