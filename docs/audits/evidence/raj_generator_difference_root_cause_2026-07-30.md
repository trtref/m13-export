# Raj generator difference root-cause audit — 2026-07-30

## Verdict

The previously reported `1.642 deg` final-pitch and `1.217 km`
downrange gaps were not measurements of the current UI request against one
reproducible legacy run. They combined:

1. a manually constructed modern request that did not carry the UI's complete
   rail-launcher configuration and current mission/vehicle inputs; and
2. the archived `BL5T1` files, although the old simulator directory contains a
   second, numerically different root output set.

With the same solved angles and complete launcher inputs, the modern attitude
authoring equations reproduce the current old-source root tables to
`tetac RMSE = 0.0255119 deg` and `psic RMSE = 0.0002462 deg`.
This rules out a material defect in the modern `tetac/psic` equation as the
cause of the large reported gap.

The remaining comparison against archived `BL5T1` is not bit-exact, but the
archive is not a reproducible executable baseline: its producing binary and
complete input set are not sealed, and the recovered-old-source replay itself
requires borrowed substitute inputs and does not reproduce the archived
oracle. Therefore a deeper historical cause inside that archived run cannot be
asserted from the available evidence.

## Old-output identity split

The old simulator directory contains two different result identities:

| Quantity | Root output set | Archived `BL5T1` |
|---|---:|---:|
| aiming angle | `0.201352792 deg` | `0.212743199 deg` |
| launcher elevation | `67.6266691 deg` | `66.7895584 deg` |
| solved `Teta0` | `65.2171606 deg` | `64.5506622 deg` |
| `tetac` SHA-256 | `60b399cd...` | `ebad3198...` |
| `tetac` timestamp | 2026-07-14 | 2026-07-22 |

Direct root-minus-archive comparison:

| Field | RMSE | Mean delta | Maximum absolute delta |
|---|---:|---:|---:|
| `tetac` | `0.920584 deg` | `+0.872765 deg` | `1.310 deg` |
| `psic` | `0.008646 deg` | `-0.007758 deg` | `0.016 deg` |

Thus a comparison can change materially merely by selecting the other old
output directory, even before modern code is involved.

## Controlled comparisons

### 1. Same old-root solution in both implementations

Frozen inputs:

- launcher elevation `67.6266691 deg`
- aiming `0.201352792 deg`
- `Teta0 = 65.2171606 deg`
- complete recovered Raj rail-launcher configuration

Result:

| Field | Modern versus old root |
|---|---:|
| `tetac` RMSE | `0.0255119 deg` |
| `tetac` mean delta | `+0.025326 deg` |
| `tetac` maximum absolute delta | `0.028 deg` |
| `psic` RMSE | `0.0002462 deg` |
| `psic` maximum absolute delta | `0.001 deg` |

The old equation is `dy[19] = -magg*cos(tetam)/vm`; the modern result above
shows that its implemented physical meaning is retained when the inputs are
identical.

### 2. Current UI-equivalent Raj request versus archived `BL5T1`

The current persisted mission resolves the launch ground height from DEM to
`2274.004798560012 m`, while the historical Raj run uses `2200.0 m`. The UI
also sends high-Mach correction state, the signed vehicle overrides, the
mission-owned full rail configuration, and the Raj authoring CP input.

The current request solved:

- launcher elevation `65.9451030297 deg`
- aiming `0.2152403627 deg`
- final base pitch `64.6716919914 deg`
- terminal miss `5.5901 m`

Against archived `BL5T1`:

| Output | Difference |
|---|---:|
| authored `tetac` RMSE | `0.279876 deg` |
| authored `psic` RMSE | `0.0009495 deg` |
| final replay pitch-command RMSE | `0.160510 deg` |
| final replay pitch-command mean delta | `-0.156652 deg` |
| burnout time delta | `+0.010 s` |
| burnout speed delta | `+0.242638 m/s` |
| burnout body-pitch delta | `-0.260993 deg` |
| 30.03–64.99 s downrange RMSE | `347.784 m` |
| 30.03–64.99 s altitude RMSE | `328.945 m` |
| 30.03–64.99 s speed RMSE | `0.468525 m/s` |

This is the residual that actually remains for the UI-equivalent request. It is
substantially smaller than the earlier non-UI comparison, but it is not formal
numerical parity.

### 3. CP-shift causal check

The current design-run builder passes the authoring CP shift into every design
pass, although the catalog comment scopes it to table authoring. Replaying the
same authored table with `cp_shift_m = 0.0421912179` and then with
`cp_shift_m = 0` produced practically identical final base angle, burnout, and
path. The ideal-guidance design replay makes this field non-influential in this
case.

This is a semantic phase-scope defect, but it is not the measured cause of the
Raj path difference.

## Why the archived residual cannot be attributed further

The durable recovered-old-source evidence records that:

- `launchp.dat` was borrowed from a sibling simulator;
- `tr1300.dat` and `tr1300w.dat` were borrowed and renamed;
- the recovered legacy binary was temporarily patched to inject the archived
  schedules and disable its solver; and
- even `legacy plant + legacy table` does not reproduce the archived oracle
  (`64.071 m` downrange RMSE, `190.454 m` altitude RMSE, and `5.870 m/s`
  speed RMSE).

Conversely, the state-trace isolation reports
`no_material_plant_state_divergence` between the modern plant and the
reconstructed legacy plant under matched inputs.

The exact binary, compiler state, and complete native inputs that produced the
archived `BL5T1` files are therefore missing. The only defensible conclusion is
that the archive is an unsealed historical output, not a reproducible oracle.
It cannot identify a modern-code root cause beyond the measurable input/run
identity differences above.

## Sources

- `simulator_rajeh_v4/M273N.CPP`
- `simulator_rajeh_v4/SUBSYS.CPP`
- `simulator_rajeh_v4/LAUN.DAT`
- `simulator_rajeh_v4/BL5T1/laun.dat`
- `web/src/views/stage2/Page26Trajectory.vue`
- `web/public/data/rocket_models/rocket_canard_warhead_raj/rocket_properties.yaml`
- `py_glue/m13_py/server/reference_trajectory.py`
- `data/reference_baselines/frg_longitudinal_plant_state_trace_v1.json`
- `data/reference_baselines/frg_longitudinal_isolation_matrix_v1.json`

No production code was modified by this diagnostic.
