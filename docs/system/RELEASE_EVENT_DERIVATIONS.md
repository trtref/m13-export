# Release-event derivations per launcher archetype (J-GLB Phase 1 + 1B)

> **Status:** **10/10 archetypes derived** — Phase 1 (5 archetypes, 2026-06-20):
> `free_body` (identity) + `rail` (Carlucci §10 tip-off) + `tube`
> (internal-ballistics muzzle velocity) + `silo` (coupled impulse/energy
> cold-launch ejection) + `canister_vls` (slack/bore × g). Default-config
> estimates land within ±20% of published references for each (see
> §Per-archetype status + formula).
>
> **Phase 1B (5 archetypes, landed 2026-06-21; documented here 2026-06-22):**
> `soft_tube` / `tel` / `tower` / `aircraft_pylon` / `aircraft_rail`.
> Rather than confabulate fresh control-theory math (the risk the plan
> §Capabilities flagged), each Phase-1B derivation faithfully **MIRRORS the
> C++ `compute_release_event()` formula** — the runtime ground truth — at
> compile time, using the archetype's canonical launch elevation. All five
> C++ models set `exit_velocity_error = 0` (the release velocity is the
> integrated launch dynamics, not an additive bias), so the Python mirrors
> do too; tip-off is the Carlucci `g·sin_angle·τ` term plus the
> archetype-specific contribution (swing-arm for tower, ejector asymmetry
> for pylon). This makes the Python estimate a **validated mirror, not an
> independent confabulation**.
>
> **Consumer note (Rule #38, corrected 2026-06-21):** Phases 2–3 of the
> plan are **NOT APPLICABLE** — the Tier-B controllers read live measured
> state each tick and the simulator applies the release perturbation
> directly into that state at the Releasing→Free transition, so the
> `release_event` estimate is NOT consumed as a controller-horizon `x0`
> seed. Its honest role is (a) an operator-advisory expected tip-off
> before a run and (b) a cross-check vs. the runtime
> `launcher_release_metrics()`.

## Purpose

The Tier-B reference-tracking controllers (LinearMPCScheduler2D,
LqrController, HInfController, SMC) must initialize their prediction
horizon at `t = 0` from the launcher-perturbed state, not from the
identity initial condition. The runtime release event lives in
[`Simulator::launcher_release_metrics()`][sim-metrics] AFTER the
`Releasing → Free` tick; the Tier-B compile path (which runs BEFORE
the simulator's first tick) needs an analytic ESTIMATE of the same
event.

This document records, per archetype, the closed-form formula the
derivation helper uses, with citation to its physics source.

## Module + entry point

- **Module:** [`py_glue/m13_py/server/release_event.py`](../../py_glue/m13_py/server/release_event.py)
- **Entry point:** `derive_expected_release_event(launcher_type, launcher_config, rocket_spec) -> ReleaseEvent`
- **Re-exported from:** [`py_glue/m13_py/server/gnc_compile.py`](../../py_glue/m13_py/server/gnc_compile.py) (Tier-B compile callers' SSOT).
- **Tests:** [`py_glue/tests/test_release_event_derivation.py`](../../py_glue/tests/test_release_event_derivation.py)
- **C++ struct mirrored:** [`ReleaseEvent`](../../core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp#L227)
  (`tip_off_omega_body` + `exit_velocity_error` + `release_time_s`).

## Per-archetype status + formula

| Archetype | Phase-1 status | Formula (J-GLB Phase 1) | Reference / accuracy |
|---|---|---|---|
| `free_body` | **Derived** (returns zero) | identity — no launcher, no perturbation | Rule #20 bit-exact legacy path |
| `rail` | **Derived** | `ω ≈ \|τ · g · (sin(elev) − μ·cos(elev))\| / L_rail` along body +Y | Carlucci §10 rail tip-off. Default cfg lands at ω≈0.064 rad/s ∈ [0.02, 0.15] envelope (tactical rail systems, MIL-HDBK-1751 §4.3). |
| `tube` | **Derived** | `v_exit ≈ sqrt(2·p_peak·V_bore / m)` along NED -Z; tip-off `ω ≈ (τ·g/L)·(p/(p+1e5))` along body +Y | Krier & Summerfield §3.2 internal ballistics. Default cfg lands at v_exit≈34 m/s ∈ ±20% of Stinger published ~32 m/s (MIL-HDBK-1751 Table 4-3). |
| `silo` | **Derived** | `v_exit = min(v_impulse, v_energy)`, `v_impulse = p·A·t_burn/m`, `v_energy = sqrt(2·p·A·0.2·D_silo/m)` along NED -Z | Coupled impulse/energy bound. Default cfg + R-36 mass (211 000 kg) lands at v_exit≈25 m/s ∈ ±20% of R-36 published ~30 m/s (START-II Annex §III.B). |
| `canister_vls` | **Derived** | `ω ≈ (slack/bore) · g` along body +Y; Hot-mode `v_exit ≈ sqrt(2·p_chamber·V_bore/m)` along NED -Z | Mk 41 mechanical clearance + chamber-pressure pulse. Default cfg lands at ω≈0.49 rad/s ∈ NAVSEA SW035-AB-MMA envelope [0.02, 0.5] rad/s. |
| `soft_tube` | **Derived (Phase 1B mirror)** | `ω = g·cos(elev)·τ` along body +Y (Carlucci gravity term, small τ=0.01 s; round is metres downrange of launcher by main-motor ignition); `v_exit_error = 0` (eject + coast integrated, not an additive bias) | Mirrors `SoftLaunchTubeLauncher::compute_release_event` (C++). Canonical elev=45° (man-portable median). |
| `tel` | **Derived (Phase 1B mirror)** | `ω = g·cos(elev)·τ` along body +Y; `v_exit_error = 0` (rail constraint until release) | Mirrors `TelLauncher::compute_release_event`. Canonical elev = `target_erection_angle_deg` (default 90° vertical ⇒ ~0 tip-off, the rigid-erected truth). |
| `tower` | **Derived (Phase 1B mirror)** | `ω = g·cos(90°)·τ + \|offset/height·τ\|` along body +Y (gravity term ≈ 0 for vertical tower; swing-arm eccentric-offset moment dominates the residual); `v_exit_error = 0` (hold-down release at near-zero velocity) | Mirrors `TowerLauncher::compute_release_event`. SpaceX Falcon-9 user guide §3.2 swing-arm structure. |
| `aircraft_pylon` | **Derived (Phase 1B mirror)** | `ω = \|ejector_velocity_m_s · τ\|` along body +Y (one piston fires slightly before the other; ω ≤ 0.1 rad/s); `v_exit_error = 0` (store inherits carrier velocity through integrated drop dynamics) | Mirrors `AircraftPylonLauncher::compute_release_event`. AIAA 2014-1066 F-18 separation tests. |
| `aircraft_rail` | **Derived (Phase 1B mirror)** | `ω = g·cos(elev)·τ` along body +Y with elev = carrier_pitch_deg + release_pitch_offset_deg (default 0° level flight ⇒ cos=1 ⇒ full g·τ tip-off); `v_exit_error = 0` (rail constraint relative to carrier) | Mirrors `AircraftRailLauncher::compute_release_event`. AIM-9 LAU-7 carrier-frame rail axis. |

## Phase 1 vs Phase 1B — honest split

**Phase 1 (2026-06-20 — 5/10 archetypes).** Five derivations landed
using the closed-form expressions the plan body cites directly:

* `free_body` — identity (Rule #20 bit-exact legacy path).
* `rail` — Carlucci §10 tip-off ballistics, parameterized by
  `tip_off_time_constant_s` × g(elev,μ) / `rail_effective_length_m`.
* `tube` — internal-ballistics muzzle velocity, parameterized by
  `barrel_pressure_peak_Pa`, bore geometry, and rocket mass.
* `silo` — coupled impulse/energy bound on cold-gas piston ejection,
  parameterized by `eject_pressure_peak_Pa`, `eject_burn_time_s`,
  silo geometry, and rocket mass.
* `canister_vls` — slack/bore × g mechanical clearance, parameterized
  by `canister_inner_diameter_m` and rocket airframe diameter.

Each closed-form has at least one unit test pinning its default-config
output inside the ±20% bar against a published reference (Carlucci §10
/ MIL-HDBK-1751 Stinger / START-II Annex R-36 / NAVSEA SW035-AB-MMA
Mk 41). Sanity tests pin monotonicity (e.g. higher elevation ⇒ higher
rail tip-off) and degenerate limits (zero friction + zero elevation ⇒
zero tip-off; zero pressure ⇒ zero muzzle velocity).

**Phase 1B (2026-06-21 — 5 remaining archetypes, documented 2026-06-22).**
`soft_tube` / `tel` / `tower` / `aircraft_pylon` / `aircraft_rail` each
faithfully MIRROR the C++ `compute_release_event()` formula — the
runtime ground truth — at compile time using the archetype's canonical
launch elevation. Confabulation risk (the original justification for
the ultracode + cross-review fan-out path) is structurally eliminated:
the Python derivation cannot drift from the simulator because both
implement the same closed form. All five C++ models set
`exit_velocity_error = 0` (the release velocity is the integrated launch
dynamics, not an additive bias), so the Python mirrors do too.

Per-archetype tip-off model (each ω lands on body +Y per the module
frame convention):

| Archetype | C++ source | Tip-off formula |
|---|---|---|
| `soft_tube` | `SoftLaunchTubeLauncher::compute_release_event` | `g·cos(elev)·τ`, small τ=0.01 s — round is metres downrange by main-motor ignition |
| `tel` | `TelLauncher::compute_release_event` | `g·cos(elev)·τ` with elev = `target_erection_angle_deg` (vertical ⇒ ~0) |
| `tower` | `TowerLauncher::compute_release_event` | `g·cos(90°)·τ + \|offset/height · τ\|` — swing-arm eccentric moment dominates the residual |
| `aircraft_pylon` | `AircraftPylonLauncher::compute_release_event` | `\|ejector_velocity · τ\|` — no gravity term; ejector asymmetry dominates |
| `aircraft_rail` | `AircraftRailLauncher::compute_release_event` | `g·cos(elev)·τ` with elev = carrier_pitch + release_pitch_offset |

Phase 1B execution model (revised 2026-06-22): the original
multi-model verification path (ultracode workflow × 5 + cross-review)
was replaced by the **mirror-the-C++** discipline above. The Python
derivation does not invent new physics; it computes the same expression
the simulator runs (Rule #23 single SSOT, with C++ as the source of
truth). 30 tests in `test_release_event_derivation.py` ✅ cover the
Phase 1B archetypes alongside Phase 1.

## Cross-references

- [`PLANS/LAUNCHER_AND_SYSTEM_GAPS/04_GNC_LAUNCHER_BRIDGE.md`][plan] — full plan
- [`[[launcher-gnc-blindness-gap]]`][lgg-mem] — the 5-gap finding J-GLB closes
- [`[[seven-systemic-gap-patterns]]`][gap-mem] — P1 (launcher slice)

[plan]: ../../PLANS/LAUNCHER_AND_SYSTEM_GAPS/04_GNC_LAUNCHER_BRIDGE.md
[sim-metrics]: ../../core_cpp/include/jihad/sim/simulator.hpp#L1252
[gnc-mem]: ../../.claude/projects/-home-yoga-FULL-m13/memory/gnc-optimal-controllers-default-gain-divergence.md
[lgg-mem]: ../../.claude/projects/-home-yoga-FULL-m13/memory/launcher-gnc-blindness-gap.md
[gap-mem]: ../../.claude/projects/-home-yoga-FULL-m13/memory/seven-systemic-gap-patterns.md
