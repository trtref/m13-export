# Raj generator legacy-lifecycle fix — 2026-07-31

## Verdict

The production Raj generator now executes the recovered Choice-3 lifecycle
without reading or comparing any old output:

1. solve launcher elevation/aiming with the request-owned fixed gains;
2. continue to Aim=2 after the bounded 100-count launcher loop;
3. author new `tetac/psic/zm` tables with the authoring-only CP shift;
4. replay those new tables with `M273N.CPP::Guidance_parameter`;
5. start `Teta0` at 55 degrees, apply the range-normalized gain 7, and apply
   the final post-count-100 update before writing the realized path;
6. publish the bounded path after the old 100-count limit while exposing
   `not_converged` and failed/amber operational acceptance.

The generator contract contains no old-system comparison or
`formal_numerical_parity_status` field. All numbers below were computed by an
external diagnostic after generation.

## Root causes removed

- Raj inherited the modern optional high-Mach correction although recovered
  `AERO.CPP` has no equivalent extension. Raj now authors it disabled by
  default; the operator can still enable the modernized study explicitly.
- Production selected a measured coupled two-axis Newton refinement instead
  of the recovered `Guidance_parameter` proportional Teta0 law.
- Production rejected the launcher result at count 100 although Choice 3
  continues to Aim=2 at that boundary.
- Production selected the last evaluated/best Teta0 candidate. The old routine
  updates Teta0 once after candidate 100 and its subsequent `position.dat`
  replay consumes that post-update value.
- The temporary `xbc_er`/CP shift leaked into table replay; it is now scoped to
  the open-plant authoring phase only.
- Operational terminal evaluation interpolated a geodesic shell. Raj now uses
  the first complete tick below the shell and the launch firing-frame
  `rmf/rtf` residuals.

## Direct recovered-source trace

The sealed recovered-source run reached:

| Iteration | Teta0 (deg) | downrange error (m) |
|---:|---:|---:|
| 1 | 55.000000000 | -71422.822 |
| 67 | 64.701420374 | -1791.518 |
| 99 | 65.204097380 | -862.799 |
| 100 | 65.214786923 | -845.528 |
| post-100 update used by final replay | 65.225262488 | not re-evaluated in the loop |

The source loop condition stops at `cnt < 100`, but its failure branch checks
`cnt >= 150`. That defect explains why the old program writes a non-converged
path without reporting failure. The modern implementation preserves the
bounded handoff but does not preserve the silent-success defect.

## External comparison: same numeric UI value (`2200`)

- Legacy sealed package root:
  `732abe734acae734dc270014f077f8e067ef4001b7ba2470a25cbddc3608e192`
- Modern generation request:
  `40a86ffa332e0289a9bd5de7b5da7030307bfd868fb9086afa6cf3b2c99c8c46`
- Modern generation:
  `bddeb739b0d47e575ee46a1421536d72ea73b300531db8d68a5c3c6d91194f82`
- Modern response file SHA-256:
  `fa0c9139355f568e0f2c198306c39a8f6dfa82f551d276e1396309a5a266a620`

| Quantity | Legacy Choice 3 | Modern | Difference / RMSE |
|---|---:|---:|---:|
| launcher elevation | 67.527384004 deg | 67.531262764 deg | +0.003878760 deg |
| aiming | 0.202295863 deg | 0.202349569 deg | +0.000053706 deg |
| final Teta0 | 65.225262488 deg | 65.172187189 deg | -0.053075299 deg |
| terminal miss | 834.517 m | 785.643 m | -48.874 m |
| `tetac` (132 rows) | — | — | RMSE 0.028438 deg; max 0.031 deg |
| `psic` (132 rows) | — | — | RMSE 0.000174 deg; max 0.001 deg |
| `zm` position | — | — | RMSE 0.035939 m; max 0.055 m |
| `zm` velocity | — | — | RMSE 0.000929 m/s; max 0.002 m/s |
| `position.dat` downrange (438 rows) | — | — | RMSE 131.524 m |
| `position.dat` altitude (438 rows) | — | — | RMSE 126.651 m |
| `position.dat` speed (438 rows) | — | — | RMSE 0.381626 m/s |
| burnout time | 23.60 s | 23.61 s | +0.01 s |
| burnout speed | 2316.754036 m/s | 2316.280447 m/s | -0.473589 m/s |
| burnout body pitch | 0.814176 rad | 0.813674 rad | -0.000502 rad |

Downrange similarity normalized by the 565 km engagement range is
`100 * (1 - 131.524 / 565000) = 99.9767%`. This is a declared normalization,
not a claim of exact numerical parity.

## Altitude-datum sensitivity

The old `2200` is recorded as raw HAE; the modern UI field is MSL. The
physically equivalent UI input is `2204.709141 m MSL`. A separate external run
used that value:

- request:
  `ffbb9a92c8ca43e4aa13773ef77d0a2109b2e8000e000c9c2e21d722244f5208`
- generation:
  `11b1c8572912bf23af0b54ca86d80fd44238785a22c0d122fc055d217eb5bbd3`
- launcher elevation difference: `-0.251916 deg`
- Teta0 difference: `-0.023469 deg`
- downrange RMSE: `255.908 m`
- altitude RMSE: `259.911 m`

This sensitivity run is reported separately. It must not be substituted for
the user's same-numeric-value experiment.

## Evidence status and limits

The recovered package is a reproducible new execution of recovered source, but
it uses disclosed substitute inputs/compatibility patches. Its manifest sets
`oracle_eligible=false`, `parity_eligible=false`, and
`historical_equivalence_claimed=false`. Therefore these results support an
engineering comparison, not a formal numerical-parity sign-off or a claim
about the unknown historical producer of archived BL5T1 files.

The remaining table/path residual is in the active physical-plant response,
not in the Choice-3 request lifecycle. Exact byte parity would require a
separately qualified bit-exact legacy plant, not feeding old result files into
the generator.

## Verification

- `py_glue/tests/test_reference_trajectory_generation.py`: 91 passed.
- `tools/tests/test_run_frg_synthetic_legacy_chain.py`: 10 passed.
- focused UI/API Vitest (`referenceTrajectory` + Page 2.6): 10 passed.
- catalog JSON regeneration check: 64 fresh, 0 drift.
- catalog integrity: 37 rockets, no mismatch.
- Rule #117 catalog fork identity: 0 issues.
- `git diff --check` on the task-owned files: passed.
- repository-wide `vue-tsc` remains red on pre-existing unrelated hardware,
  launcher, Stage 1, and Stage 5 type debt. A direct filter of that output
  found no error in `referenceTrajectory.ts`, `Page26Trajectory.vue`, or their
  focused tests.
