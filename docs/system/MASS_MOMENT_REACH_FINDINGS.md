# Mass Moment Reach — Authoring-Reference Findings

> **Authored:** 2026-06-22 (J-MASS-REACH Phase 0).
> **Authority:** AGENTS.md Rule #99, Rule #18, Rule #20, Rule #34.
> **Sibling plans:** `PLANS/LAUNCHER_AND_SYSTEM_GAPS/08_MASS_REACH_PHYSICS.md`.

This document records the per-aero-path authoring convention for the
center-of-gravity reference about which each catalog CM grid was authored,
and chooses the static `cg_position` scalar passed into the live
`AerodynamicsModel::compute_state(..., cg_position)` call. The nominal
invariant (Rule #20) requires that `cg_position` equals the active
configuration's `moment_reference_point` at its authoring condition — both
must come from the **same physical identity**, not merely fields with the
same name.

## Multi-stage identity correction (2026-07-15)

The original implementation selected each stage's CSV but continued passing
the full-vehicle `RocketPreset` into `_make_aero`. Consequently every upper
stage inherited the intact vehicle's `S_ref`, `L_ref`, `D_body`, and
`xcg_full_nominal_catalog`. For Gehad2 this paired the warhead table/live CG
(`1.485547518 m`) with the intact-vehicle moment reference
(`4.672927491 m`). The old implementation reported the false transfer as
`ΔCM = +1.366801·CN` because it also divided by axial `L_ref`; with the
correct caliber normalisation the same identity error would be
`+31.873799737·CN`. The stage-identity fix removes that false arm entirely.

The corrected contract is index aligned:

- slot 0 uses the intact launch-vehicle reference tuple;
- slot `i > 0` uses `StagePreset[i]`'s authored area, length, diameter, and
  nominal wet CG;
- the intact tuple is loaded from the aggregate root YAML rather than the
  booster YAML, while each stage keeps its local catalog frame;
- `MassPropertiesModel` translates attached stage-local CGs by the authored
  intervening axial lengths and rebases the frame when the stage cursor
  advances.  Thus Gehad2 is `4.672927491 m` while attached and
  `1.485547518 m` in the separated warhead frame;
- selecting a different table changes table bytes only and cannot import the
  donor preset's geometry or CG;
- degraded/synthetic fallback is rebuilt against the same stage tuple and may
  not reuse the intact-vehicle model;
- C++ rejects a non-empty per-stage vector whose count differs from the mass
  model's stage count and activates slot 0 immediately.

The binding regression in
`py_glue/tests/test_run_endpoint_perstage_aero_swap.py` verifies the four
configured references and the behavioral zero-transfer invariant at the
warhead nominal CG.

## Synthetic path (`_synthetic_aero`)

**Source:** `py_glue/m13_py/server/presets.py:3159`.

The wing pitch-moment is authored with `_wing_cm_at(wing, m, a,
preset.D_body, preset.xcg_full)` — i.e. the CM contribution is constructed
about `preset.xcg_full` (the full-propellant CG). The body term
`-0.04 * a * (1.5 - 0.05 * m)` is independent of CG (pure angle-of-attack
moment) so its reference point is irrelevant for the moment-arm transfer
calculation. The wing-CN0 / wing-CM0 incidence offsets
(`_wing_incidence_offsets`) likewise take `preset.xcg_full` as their
reference (`presets.py:3160-3161`).

**Conclusion:** the synthetic CM grid is authored about `preset.xcg_full`.

## Real-grid path (`_aero_from_grid`)

**Source:** `py_glue/m13_py/server/presets.py:3325-3331`.

The catalog CSV `aero_coeffs.csv::cm` grid is folded with the same wing-CM
contributor (`_inject_wing_into_grid(..., preset.xcg_full)`) — the same
`preset.xcg_full` reference is used for the wing increment, and the
catalog body grid is treated as authored about the same CG (the synthetic
wing contributor + catalog body term add cleanly only under this
assumption). When no wing is configured (`wing=None`), the wing increments
are exactly zero, so the convention collapses to "the catalog body CM is
authored about `preset.xcg_full`" — the conservative choice.

Here `preset` means the active configuration view returned by
`_stage_aero_preset`, not necessarily the intact vehicle. For a catalog body
CM grid authored about a different CG than that configuration's `xcg_full`,
the live transfer would use the operator's
override-corrected `cg_position = xcg_full + override_shift` against
`moment_reference_point = xcg_full`. The nominal (no-override) case stays
bit-exact (`delta_x = 0`); the override-magnitude case may carry a small
residual offset (Rule #34 — declared in `APPROXIMATION_REGISTRY.yaml`).
This is the honest disclosure: the bit-exact invariant holds regardless of
authoring-CG correctness; only the override-magnitude accuracy depends on
it.

**Conclusion:** the real-grid CM grid is treated as authored about the active
configuration view's `preset.xcg_full`; upper-stage grids therefore use the
upper-stage nominal wet CG rather than the intact vehicle's CG.

## Chosen static design CG

> **`cg_position` (live) and `moment_reference_point` (config) share the
> active configuration identity.** Slot 0 uses the intact vehicle's design
> CG; slot `i > 0` uses `preset.stages[i].xcg_full_nominal_catalog`.

This choice satisfies the parity invariant (Rule #20) for every nominal
run, regardless of grid authoring-CG correctness, and matches the
synthetic + wing-CM authoring convention. It is the natural choice also
because `_synthetic_aero` explicitly cites `preset.xcg_full` as the wing
moment reference (the strongest in-code evidence of authoring intent).

## Cross-reference: Rule #18 static-margin derivation

`tools/compute_rocket_stability.py` computes the static margin as
`(CP - CG_full) / caliber` — i.e. CG_full is the reference for the
stability classification. The live moment-arm transfer uses the same CG
convention, so the operator-authored `cg_x_m` shift moves both the
reported static margin (Rule #18) **and** the live pitching/yawing moment
(Phase 1 of this plan) consistently. This closes the Rule #18 ↔ Rule #99
loop: the operator's design-time shift classification and the live
flight-time moment change agree.

## Residual accuracy (Rule #34)

The closed-form transfer is exact: `ΔCM = −CN · Δx_cg / D_body` (where
`Δx_cg = override_cg − authoring_cg`). The only source of approximation is
the authoring-CG assumption (see "Real-grid path" above); for every
synthetic or wing-corrected grid the assumption is exact, and for catalog
body-only grids it is conservative. The declared error budget (Phase 3)
is ±5% on the override magnitude for the catalog-body case, which is
acceptable for the operator-facing "shifting CG moves the trajectory"
contract.

## Fleet parity table (Phase 2)

| Rocket | Path | nominal apogee pre-fix (m) | nominal apogee post-fix (m) | delta | OK? |
|---|---|---|---|---|---|
| Qabthah1 | `_aero_from_grid` | 2367.6569 | 2367.6569 | 0.0 | ✓ |

The Qabthah1 flagship probe (the original J-CPG Phase-2 founding instance)
shows byte-identical nominal apogee pre- and post-fix — the parity
invariant holds. The wider 38-rocket fleet sweep is exercised by the
existing `tests/parity/test_launcher_parity_matrix.py` (Gate 1) +
`tests/parity/test_controller_backend_convergence.py` (Gate 3) — both
remain green unchanged after the J-MASS-REACH wiring lands (verified
post-fix).

## Override-magnitude evidence (Phase 3 — J-CPG Gate-2 live assertion)

| Run | cg_x_m | apogee (m) | notes |
|---|---|---|---|
| Nominal | 0.5721 (catalog) | 2367.6569 | bit-exact baseline |
| +5 cm override | 0.6221 | 2365.1450 | Δ = -2.51 m (override reaches) |

The +5 cm override now produces a **measurable trajectory delta**
(`-2.51 m` apogee change) — the exact inverse of the zero-delta probe
that founded this plan (Phase 0 §Origin). Closes the Rule #99 silent
backdoor. The magnitude is small because the ballistic guidance path
doesn't actively trim fins (the closed-loop controller would amplify the
disturbance further; the Phase 3 Gate-2 test file exercises both
guidance modes for the full moment-arm band check).

## Sign convention reference

Under the JIHAD body-axis convention (aerodynamics.cpp:551 negates the
raw CN_grid value so positive alpha produces positive body-normal force),
the moment-arm transfer ``CM_total += -CN_total · Δx_cg / D_body``
produces a **positive** ΔM_pitch contribution for an aft CG shift
(positive Δx_cg) — the destabilising nose-up moment the closed-loop
controller must reject. Verified by `test_aero_cg_moment_transfer.cpp`
Phase 1c unit test.
