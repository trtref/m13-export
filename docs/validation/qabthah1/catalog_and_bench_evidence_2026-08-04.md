# Qabthah1 catalog and bench source evidence — 2026-08-04

## Verdict

`Qabthah1` is a real internal test article, not a fictional fleet-lite model.
The project operator explicitly reaffirmed on 2026-08-04 that its catalog data
describe the real article. This record preserves that assertion together with
the measurement statements already present in the repository and binds every
source used by this verdict to SHA-256.

The evidence is mixed. Lifting-surface geometry and actuator dynamics are
explicitly measurement-backed. Other vehicle, aerodynamic, and propulsion
tables are supplied as Qabthah1 data, but the repository does not currently
contain the originating calibration sheets, motor-test report, CFD report,
wind-tunnel report, or raw flight log for all of them.

## Evidence identity

- Artifact: `Qabthah1`
- Article type: internal single-stage solid-propellant test article
- Evidence recorded at: `2026-08-04`
- Assertion source: JIHAD project operator in the maintenance session
- Identity limitation: the operator assertion is recorded faithfully but was
  not cryptographically authenticated by the repository tooling
- Registry basis: `mixed_real_sources`
- Registry: `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml`

## Claim matrix

| Data group | Repository evidence | Supported source claim | Remaining evidence gap |
| --- | --- | --- | --- |
| Article identity | `datasheet.yaml` calls Qabthah1 an internal test article used for HIL and trajectory regression | Real internal test article | No serial/article build record is attached |
| Body, mass, CG, inertia, stage | `rocket_properties.yaml` carries the Qabthah1 values and donor lineage | Operator-attested real-article catalog data | Raw weighing, balance, pendulum/CAD, and calibration sheets are absent |
| Fixed lifting surfaces | `rocket_properties.yaml` identifies count, span, root/tip chord, sweep, and station as operator measured | Measurement-backed geometry | Instrument, uncertainty, photographs, and raw worksheet are absent |
| Servo dynamics | `hardware.yaml` records four-servo fits, sample counts, fit quality, repeatability, delay, encoder resolution, trim, and backlash from 2026-05-02 bench/HIL work | Measurement-backed actuator data | The referenced 14 `/direct` CSV files are not present in the repository |
| Servo cross-check | `J-R7-CH1-AUDIT-RETRY-REPORT.md` and `SIM_DT_WAIVER.yaml` independently classify the 31.4 ms constant as bench measured | Durable internal corroboration of the measurement classification | These summaries are not substitutes for the missing raw traces |
| Aerodynamic tables | Seven canonical CSV tables are present and hash-bound below | Supplied Qabthah1 aerodynamic data, not synthetic fleet-lite substitution | No CFD mesh/boundaries/independence report and no tunnel balance/calibration/run report are present |
| Thrust and mass flow | `thrust_curve.csv` is present and hash-bound below | Supplied Qabthah1 propulsion curve | No raw static-fire acquisition, load-cell calibration, or motor-test report is present |

## Measurement facts retained

The actuator record contains quantitative evidence rather than a bare claim:

- four-servo aggregate first-order fits with approximately 5,000 feedback
  samples per servo and reported `R²=0.940..0.953`;
- mean time constant `31.35 ± 1.5 ms`;
- fast-poll pure delay `31.72 ± 0.20 ms`, `R²=0.960`, `N=6231`;
- encoder step `0.0556°` from `966,368` samples across 14 stated CSV files;
- two-run trim repeatability within `0.003°`;
- combined backlash `1.117 ± 0.025°`.

These facts establish that meaningful Qabthah1 hardware data were measured.
They do not by themselves establish whole-vehicle CFD, wind-tunnel, flight-
binary HIL, or flight validation.

## Source snapshot

| Repository source | SHA-256 | Evidence role |
| --- | --- | --- |
| `web/public/data/rocket_models/Qabthah1/rocket_properties.yaml` | `3db5ec7f89212c3540367b71ef7398987d8bfd98f95cdf661f455331d8b6e155` | Article geometry, mass properties, stage, and lineage |
| `web/public/data/rocket_models/Qabthah1/hardware.yaml` | `5c4d9c7b0f41ba56f18384a74165c066f7bec46620ea28af5ffe66b826571108` | Datasheet and measured actuator facts |
| `web/public/data/rocket_models/Qabthah1/datasheet.yaml` | `ba3f7ad87190bc10159f94f4f8b1ba7a2ab4f145fda93db671ed529d30e2a792` | Internal test-article identity |
| `web/public/data/rocket_models/Qabthah1/aero_coeffs.csv` | `c918018b5e1f6f775b779fb60102d95260ac7906f637e2654cfe8b3540fec90c` | Main aerodynamic table |
| `web/public/data/rocket_models/Qabthah1/ca_3d_coeffs_motor_off.csv` | `fddefbc71d9a788990944e0b098235d476764119e08a318df54513bce778b33e` | Motor-off axial table |
| `web/public/data/rocket_models/Qabthah1/ca_3d_coeffs_motor_on.csv` | `0ef87d4f07ba9801ffeae934418946fee991d9ae2fb680000c6846d0b20f911e` | Motor-on axial table |
| `web/public/data/rocket_models/Qabthah1/damping_coeffs.csv` | `2645504100ae09b07ff2e5f612870faa45b9f9eddb6c7a24a5355c86bd2477c0` | Aerodynamic damping table |
| `web/public/data/rocket_models/Qabthah1/fin_deflection_coeffs.csv` | `bf6383cad6796e54f80b47e95ae19ed0e9f62be4272c78c3acc464769eb084eb` | Fin-control derivative table |
| `web/public/data/rocket_models/Qabthah1/roll_aero_coeffs.csv` | `26c6ccfffbd94e2e6f0434d6e337d22ec21ef089be84dab27fd46c18a12abd75` | Roll aerodynamic table |
| `web/public/data/rocket_models/Qabthah1/thrust_curve.csv` | `a8e81c8d26cb9a5532a27a32cf25ed4210d11a4e68bf7dda47b822a9374ea478` | Thrust and mass-flow curve |
| `docs/J-R7-CH1-AUDIT-RETRY-REPORT.md` | `6f27fc014fced8c102ce0aa859ec3bb927dee05a9b397f0fb902e785ca569671` | Bench-measurement audit corroboration |
| `docs/system/SIM_DT_WAIVER.yaml` | `6afd9bbbd4418bae0ec9ab3982dbb59d8f5058707eec56fb356987a63ec80440` | Durable measured-servo cross-reference |

`tools/check_physical_validation_level.py --check` recomputes these hashes,
requires the canonical artifact itself in the snapshot, and fails if a source
is missing, escapes the repository, or changes without reviewed evidence.

## Evidence boundary

This report proves source identity and preserves the available real-data and
bench-measurement claims. It is deliberately separate from
`validation_evidence` and therefore does **not** claim any Rule #95 promotion.

In particular, this report alone does not support `cfd_validated`,
`wind_tunnel_validated`, `hil_bench_tested`, `sub_scale_flown`, or
`full_scale_flown`. Promotion requires the corresponding originating report
and raw campaign artifacts. Until those are attached, Qabthah1 remains
`catalog_only` on the validation ladder while no longer being falsely
described as paper-only or fictional data.
