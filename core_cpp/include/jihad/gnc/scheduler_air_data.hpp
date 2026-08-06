/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/scheduler_air_data.hpp — derive (mach, altitude_m) from
// NavState for the 2-D gain schedulers (LQR / three-loop / H∞).
//
//
// **Why this header exists** — Rule #38 honest disclosure
// ------------------------------------------------------
// J-GS.1.6 plugs the 2-D schedulers into the three existing autopilot
// controllers. The schedulers take (mach, altitude_m) by argument
// because their authors documented the contract explicitly:
//
//     "Compute Mach / altitude from NavState — that lives in the run
//      loop, which owns the atmosphere model. The scheduler takes
//      (Mach, altitude) as arguments so the caller can choose any
//      proxy (truth, air-data, table lookup, …)."
//                            — lqr_scheduler_2d.hpp:73-77 (mirrored in
//                              three_loop_scheduler.hpp:42-45 + hinf_scheduler.hpp:46-49)
//
// The honest gap: `NavState` (jihad/gnc/types.hpp) does NOT carry an
// `air_data.mach` or `air_data.altitude_m` field. It has `alt` (in
// metres) and `vel_ned` (NED velocity); Mach has to be derived. The
// run-loop owns an `AtmosphereModel` instance that could supply
// `speed_of_sound(altitude)` table values, but the controller does
// NOT — coupling a controller to a heavyweight atmosphere table at
// the hot-path boundary would violate Rule #26 (the controller would
// have to either own the table or take a pointer to it, expanding
// its ABI for every backend).
//
// **Decision** (Rule #38 + Rule #34): until the run-loop populates an
// explicit `NavState::air_data{mach, altitude_m, dynamic_pressure_pa}`
// block (planned J-GS.7.x), the schedulers consume an *approximate*
// (mach, alt) derived inline from `nav.alt` + `|nav.vel_ned|` via the
// ISA tropospheric formula. This is an **APPROXIMATION** of the run
// loop's table-lookup speed-of-sound:
//
//   altitude_m = nav.alt                                 // metres, already in NavState
//   T(h)       = max(216.65, 288.15 − 0.0065 · h)        // ISA troposphere + isothermal stratosphere
//   c(h)       = sqrt(γ · R · T(h))   with γ=1.4, R=287.05287
//   mach       = |nav.vel_ned| / c(h)
//
// Pinned-altitude crossover: 11 000 m is the ISA tropopause; above
// that the simple linear lapse over-cools, so we clamp T to the
// canonical 216.65 K isothermal floor (matches `jihad::nav::AirDataConfig`
// defaults). For h < 0 (sea floor / Dead Sea) we let the lapse
// continue (T grows above 288.15 K) — the controller does not fly
// there, but a numerical guard would have to invent a clamp policy
// the run loop has not endorsed (Rule #38: prefer a sound formula
// the reader can audit over a bespoke guard).
//
// **Why this is acceptable for J-GS.1.6**:
//   * The 1-D `LqrScheduler` predecessor never derived Mach either —
//     it was wired by a run-loop step that we now realise was
//     accidental dead code (no consumer in the C++ tick loop, only
//     reachable via Python `gnc_factories`). So J-GS.1.6 is the
//     **first** time the controllers query a scheduler in C++; the
//     ISA derivation is the conservative starting point, not a
//     regression.
//   * The ISA c(h) error vs the run-loop's table is bounded by ~1 %
//     over the [0, 30 km] envelope (US Standard 1976 vs ISA layered
//     lapse + isothermal floor, both peer-reviewed sources). At Mach 2
//     that is a 0.02 Mach offset — well inside the bilinear interp's
//     own error budget for typical 5-anchor grids.
//   * NOTE (J-ATM-UNIFY.0 audit 2026-07-13, Rule #72): the DENSITY
//     branch below (used for `q_dynamic_pa`) is a separate story —
//     the exponential scale-height model tracks US-76 within ~5 %
//     only in [0, ~8 km], and errors reach +31 % at 20 km, +95 % at
//     30 km. See ``APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa``
//     for the measured per-altitude table and the J-ATM-UNIFY
//     Phases 2-4 remove-path that migrates BOTH branches to
//     ``AtmosphereModel::get_properties`` via ``NavState.air_data``.
//   * The approximation is local to the controller and replaceable
//     in one line when J-GS.7.x extends NavState (single grep target).
//
// **Future**: when NavState gains `air_data.{mach, altitude_m}`,
// `derive_scheduler_air_data` becomes a one-liner that reads the
// authoritative values. The 3 controllers do not have to change —
// they will keep calling this helper, which keeps the migration
// surgical (Rule #23 reuse).
//
// **Status (J-ATM-UNIFY.3, 2026-07-14)**: the fast path above is now
// LANDED — `NavState.air_data` carries `{mach, altitude_msl_m,
// q_dynamic_pa, valid}` (Phase 1) populated by the runner from the
// physics atmosphere (Phase 2, behind `ClosedLoopRunner::fill_air_data_`),
// and `derive_scheduler_air_data` reads it when `valid==true` (the
// `air_data_block_usable` branch at the top of the body). The legacy
// ISA/exp derivation below is retained as the `valid==false` FALLBACK for
// every non-runner caller (offline design tools, unit tests that build a
// `NavState` directly). **J-ATM-UNIFY.6 (2026-07-14): the runner default is
// now ON** (`ClosedLoopRunner::fill_air_data_ = true`) — every guided sim
// run schedules from the physics atmosphere table; the guided goldens were
// re-frozen atomically with the flip (see the plan
// `PLANS/ATMOSPHERE_CONTROL_UNIFICATION`). Non-runner callers still leave
// `valid=false` and take the fallback bit-identically (Rule #20). The
// one-liner fast path is the migration end-state; the three controllers
// never changed (Rule #23).
//
// **Registry**: this approximation is registered in
// ``docs/system/APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa``
// (landed J-ATM-UNIFY.0, 2026-07-13) alongside its truth source
// (``AtmosphereModel::get_properties``), the MEASURED per-altitude
// error table (Rule #72 — the earlier "~1 % on c, < 0.05 Mach" claim
// was for c only; density error is up to +95 % at 30 km and belongs
// to the ``q_dynamic_pa`` branch below). Tracked under MOCK_DEBT
// ``scheduler-air-data-isa-approximation-pending`` — remove-path =
// J-ATM-UNIFY Phases 2-4.
//
// **Determinism** (Rule #20): pure function of `(nav.alt, nav.vel_ned)`,
// no RNG, no clocks, no static state. Same NavState → same
// `SchedulerAirData` bit-exactly across runs, builds, machines.
//
// ---------------------------------------------------------------------------
// J-GS.QNORM Phase D — dynamic-pressure derivation (q_dynamic_pa)
// ---------------------------------------------------------------------------
//
// The q-normalised three-loop scheduler (`QNormalisedThreeLoopScheduler`,
// J-GS.QNORM Phase A) stores `k_*_star = K_* · q_design` and recovers
// the physical gain by `K_* = k_*_star / max(q_dynamic_pa, q_floor)` at
// query time. Phase D wires that scheduler into `ThreeLoopAutopilot`,
// which means the controller now needs a dynamic-pressure value at
// every tick — the same boundary problem as `mach` and `altitude_m`
// (NavState does not carry `q` either).
//
// Following the same Rule #38 + Rule #34 contract used for `mach`,
// `q_dynamic_pa` is derived inline from the simplified ISA
// barometric density formula:
//
//   ρ(h) = ρ₀ · exp(−max(h, 0) / H)        ρ₀ = 1.225 kg/m³, H = 8500 m
//   v    = |nav.vel_ned|                    (NED speed, m/s)
//   q    = ½ · ρ(h) · v²                    (dynamic pressure, Pa)
//
// This is the SAME formula `controls_design._isa_density` in the
// Python design wrapper uses (the offline batch-design tool computes
// `q_design` at each anchor with this exact expression — see
// `tools/controls_design.py`). Using the same expression on both
// sides of the design/runtime boundary keeps the round-trip
// "scheduler returns `K = K_design` when queried at the anchor's
// `q_design`" bit-exact (Rule #20 determinism), modulo the Mach-axis
// bilinear blend that always operates in the `k_*_star` domain.
//
// **Approximation budget** (corrected J-ATM-UNIFY.0 audit 2026-07-13,
// Rule #72 — supersedes the earlier "~5%" claim which was FALSE above
// ~15 km): the exponential scale-height model DEVIATES from US Standard
// 1976 as follows (measured, `|ρ_exp − ρ_US76| / ρ_US76`):
//
//     h        error       direction
//    ────      ─────       ───────────────────
//     0 km     0.0 %       exact
//     2.5 km  −4.6 %       exp UNDER-estimates
//     5 km    −7.6 %       exp under-estimates
//    11 km    −7.7 %       exp under-estimates (worst)
//   ~13 km    ~0.0 %       sign flip
//    15 km    +8.3 %       exp OVER-estimates
//    20 km   +32.3 %       exp over-estimates
//    30 km   +99.4 %       exp over-estimates
//
// Valid regime for < 5 % error: [0, ~8 km] ONLY. The wider envelope
// rockets (SM6 / Patriot / X43 / Iskander) fly above 15 km through the
// over-estimate band and inherit the exp density via
// ``controls_design._isa_density`` — because the same formula runs on
// both sides of the design/runtime boundary, error CANCELS at the
// anchor points (round-trip parity is bit-exact — Rule #20) but grows
// systematically at off-anchor query points.
//
// At any altitude the error contributes LINEARLY to the recovered
// ``K_*`` (a 31 % ρ-error → 31 % K-error), which stays inside the
// bilinear interp's ~10-20 % per-cell budget on typical 5×5 grids in
// the 0-15 km band but exceeds it above 20 km. Tracked under
// ``APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa`` (belated
// registration landed J-ATM-UNIFY.0) + ``MOCK_DEBT::scheduler-air-
// data-isa-approximation-pending`` (remove-path = J-ATM-UNIFY
// Phases 2-4: NavState gains an ``air_data`` block populated by the
// runner from the same profile table the physics uses, and the design
// tool migrates to a shared Python lookup reading the same sealed
// profile — Rule #108 physical-truth single-source).
//
// **Why not couple the run-loop's atmosphere table here?** Same
// reason as `mach`: the controller would have to either own a
// heavyweight `AtmosphereModel` instance OR take a pointer to one
// at construction, blowing up the ABI for every controller backend.
// Until NavState gains `air_data.{mach, altitude_m, dynamic_pressure_pa}`
// (J-GS.7.x), the controller-local ISA derivation is the simplest
// in-process replacement (Rule #23: one helper, three consumers —
// LQR, three-loop, H∞).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <cmath>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SchedulerAirData — flight-condition inputs the 2-D schedulers need
// to interpolate their gain tables.
//
// Classical schedulers (`LqrScheduler2D`, `ThreeLoopScheduler`,
// `HinfScheduler`) consume `(mach, altitude_m)` only — they treat
// dynamic pressure as implicit in the (M, h) grid under a standard
// atmosphere.
//
// J-GS.QNORM Phase D — the q-normalised three-loop scheduler
// (`QNormalisedThreeLoopScheduler`) ALSO needs `dynamic_pressure_pa`
// because it stores `k_*_star = K_* · q_design` and recovers the
// physical gain by `/ q_dynamic_pa` at runtime. Adding the field here
// (rather than a sibling struct) keeps `derive_scheduler_air_data`
// the single in-process helper every controller queries — Rule #23
// reuse, surgical migration path when NavState eventually gains an
// authoritative `air_data` block (J-GS.7.x).
// ---------------------------------------------------------------------------
struct SchedulerAirData {
    Scalar mach = 0;             // dimensionless
    Scalar altitude_m = 0;       // metres above sea level
    // J-GS.QNORM Phase D — ISA dynamic pressure at altitude (Pa).
    // Derived from `½·ρ_isa(h)·|nav.vel_ned|²`. Zero on a poisoned
    // (non-finite) NavState — see `derive_scheduler_air_data` body.
    Scalar q_dynamic_pa = 0;
};

// Select the dynamic-pressure sample without changing the navigation epoch.
// This is deliberately separate from derive_scheduler_air_data(): Mach,
// altitude, position and velocity stay on the current scheduler tick while an
// explicitly sampled-data law may consume q[n-1].  Missing/poisoned previous
// history returns zero (the mission-start value), never q[n] as a silent
// fallback. All modern controller/allocation paths continue to select
// CurrentSchedulerTick.
inline Scalar dynamic_pressure_at_boundary(
    const NavState& nav, Scalar current_q_dynamic_pa,
    DynamicPressureSampleBoundary boundary) noexcept {
    const Scalar current =
        (std::isfinite(current_q_dynamic_pa) &&
         current_q_dynamic_pa >= Scalar{0})
            ? current_q_dynamic_pa
            : Scalar{0};
    switch (boundary) {
        case DynamicPressureSampleBoundary::CurrentSchedulerTick:
            return current;
        case DynamicPressureSampleBoundary::PreviousSchedulerTick:
            return nav.has_previous_q_dynamic_pa &&
                           std::isfinite(nav.previous_q_dynamic_pa) &&
                           nav.previous_q_dynamic_pa >= Scalar{0}
                       ? nav.previous_q_dynamic_pa
                       : Scalar{0};
    }
    return Scalar{0};
}

// ---------------------------------------------------------------------------
// air_data_block_usable — THE one predicate deciding whether a NavState's
// `air_data` block feeds `derive_scheduler_air_data`'s authoritative fast
// path (true) or the legacy ISA/exp fallback runs instead (false).
//
// Shared (Rule #23) between the derive body below and the runner's telemetry
// origin-stamp (`GncTraceSample::nav_air_data_source`, Rule #90) so the
// source tag the operator sees can NEVER drift from the branch the
// controllers actually took. `valid=true` carrying a non-finite scalar is
// treated as unusable (Rule #12 — this helper is public and can receive a
// hand-built NavState; the fallback zero-fills on poison instead of
// propagating NaN into the q-normalised scheduler's JIHAD_ASSERT).
// ---------------------------------------------------------------------------
inline bool air_data_block_usable(const AirDataState& air) noexcept {
    return air.valid && std::isfinite(air.mach) &&
           std::isfinite(air.altitude_msl_m) &&
           std::isfinite(air.q_dynamic_pa);
}

// ---------------------------------------------------------------------------
// derive_scheduler_air_data — pure ISA-troposphere derivation.
//
// Returns a `SchedulerAirData` populated with:
//   * `altitude_m   = nav.alt`                  (NavState already carries this)
//   * `mach         = |nav.vel_ned| / c_isa(h)` (h := altitude_m)
//   * `q_dynamic_pa = ½·ρ_isa(h)·|nav.vel_ned|²` (J-GS.QNORM Phase D)
//
// ISA constants (Mach branch — match `jihad::nav::AirDataConfig`
// defaults so a future migration to the run-loop's authoritative
// atmosphere flows through unchanged):
//
//   T0 = 288.15  K   (sea-level standard temperature)
//   L  = 0.0065 K/m  (tropospheric lapse rate)
//   T_strato = 216.65 K (isothermal lower-stratosphere floor)
//   γ  = 1.4         (specific heat ratio, dry air)
//   R  = 287.05287 J/(kg·K) (specific gas constant, dry air)
//
// ISA density (dynamic-pressure branch — match
// `controls_design._isa_density` in the Python design wrapper so
// the design-time `q_design` and the runtime `q_dynamic_pa` agree
// bit-exactly when queried at the anchor's (M, h)):
//
//   ρ₀ = 1.225 kg/m³   (sea-level standard density)
//   H  = 8500 m        (effective scale height; simplified barometric)
//   ρ(h) = ρ₀ · exp(−max(h, 0) / H)
//
// The two branches are intentionally INDEPENDENT formulas (Mach
// uses lapse + temperature; q uses scale-height + exponential). This
// matches the offline design tool's split. The two ISA fits agree
// to within ~5 % on density / ~1 % on speed-of-sound over the
// [0, 30 km] tropospheric envelope — see the file-level
// "Approximation budget" comment for the per-altitude breakdown.
//
// Adversarial-safe (Rule #12): a non-finite `nav.alt` or
// `|nav.vel_ned|` returns `{mach=0, altitude_m=nav.alt,
// q_dynamic_pa=0}` rather than propagating NaN into the scheduler
// (the q-normalised scheduler would JIHAD_ASSERT on `q < 0` or
// NaN — Rule #13 fail-loud — but the derivation step itself is
// the right place to short-circuit a poisoned NavState because the
// controller has no way to know whether the schedule will be
// queried at all this tick).
//
// `noexcept` — pure floating-point + sqrt + exp, no allocation, no
// branches that can throw. Suitable for the mcu profile (Rule #8).
//
// `alt_msl_offset_m` (J-BOOST-ALT-HOLD-DATUM, 2026-07-13) — additive datum
// correction applied to `nav.alt` BEFORE the ISA lookups. NavState::alt is
// MSL on the long-range/ECEF nav path but PAD-RELATIVE on the flat-NED path
// (truth nav reports −pos_ned.z). The physics, however, always flies in TRUE
// MSL air (Simulator::atmosphere_altitude_msl adds launch_altitude_m on the
// flat path), so a controller at a 2255 m launch site scheduling from the raw
// flat nav.alt sees sea-level ρ=1.225 while the airframe flies in ρ≈0.994 —
// a 23 % q̄ (and thus gain) error that made flat vs ECEF runs diverge. Callers
// on the flat path pass the surveyed launch-site altitude here so BOTH frames
// schedule from the same true MSL altitude; ECEF callers pass 0 (nav.alt is
// already MSL). Default 0 ⇒ every unwired caller bit-identical (Rule #20).
// Non-finite offsets are treated as 0 (Rule #12).
// ---------------------------------------------------------------------------
inline SchedulerAirData derive_scheduler_air_data(
    const NavState& nav, Scalar alt_msl_offset_m = Scalar{0}) noexcept {
    constexpr Scalar kT0_K = Scalar{288.15};
    constexpr Scalar kLapse_K_per_m = Scalar{0.0065};
    constexpr Scalar kT_strato_K = Scalar{216.65};
    constexpr Scalar kGamma = Scalar{1.4};
    constexpr Scalar kR_J_per_kgK = Scalar{287.05287};

    // ISA density constants — match controls_design._isa_density
    // (Python offline design wrapper). Different ISA fit from the
    // Mach branch: the design tool computes q_design at each anchor
    // with this exact expression, so runtime parity REQUIRES the
    // controller use the same formula (Rule #20 determinism +
    // Rule #14 cross-language schema parity on the q_design value).
    constexpr Scalar kRho0_kg_per_m3 = Scalar{1.225};
    constexpr Scalar kScaleHeight_m = Scalar{8500.0};

    SchedulerAirData out;

    // ── J-ATM-UNIFY.3 — authoritative air-data fast path ────────────
    // When the runner has populated `nav.air_data` from the SAME
    // `AtmosphereModel` the physics integrates against (via
    // `Simulator::air_data_flight_estimate`, gated behind
    // `ClosedLoopRunner::fill_air_data_`), read the profile-based
    // {mach, altitude_msl_m, q_dynamic_pa} directly and SKIP the legacy
    // exp/ISA derivation entirely. This is the Rule #108 single-source
    // realisation promised in the "Future" note above: the controller now
    // schedules against the same density + speed-of-sound the airframe
    // flies in, not a controller-local exponential scale-height fit that
    // diverges +31 % at 20 km (see the Approximation budget block).
    //
    // Datum (Rule #23, mirrors J-BOOST-ALT-HOLD-DATUM): `alt_msl_offset_m`
    // is INTENTIONALLY ignored on this path. The runner computed
    // `altitude_msl_m` via `Simulator::atmosphere_altitude_msl(pos)`, which
    // already resolves the flat-NED-vs-ECEF datum (it adds
    // `launch_altitude_m` on the flat path). The block is therefore already
    // true-MSL; re-applying the offset here would double-count the launch
    // altitude. Non-runner callers (offline tools, old tests that build a
    // `NavState` directly, or the runner with `fill_air_data_` off) leave
    // `air_data.valid == false` and fall through to the legacy path below —
    // bit-identical (Rule #20).
    //
    // Rule #12 defensiveness: `air_data_flight_estimate` guarantees
    // valid=true ⟹ every scalar finite, but this helper is public and can
    // receive a hand-built `NavState`. A `valid` block carrying a non-finite
    // field falls THROUGH to the legacy path (which zero-fills on poison)
    // rather than propagating NaN into the q-normalised scheduler's
    // `JIHAD_ASSERT`.
    if (air_data_block_usable(nav.air_data)) {
        out.mach = nav.air_data.mach;
        out.altitude_m = nav.air_data.altitude_msl_m;
        out.q_dynamic_pa = nav.air_data.q_dynamic_pa;
        return out;
    }

    // Datum-corrected true MSL altitude (see the doc-block above). A
    // non-finite offset is ignored (Rule #12) rather than poisoning h.
    const Scalar offset =
        std::isfinite(alt_msl_offset_m) ? alt_msl_offset_m : Scalar{0};
    const Scalar h = nav.alt + offset;
    out.altitude_m = h;

    // ── Bail out early on poisoned altitude ─────────────────────────
    // Rule #12: non-finite altitude → all derived fields stay at
    // their zero defaults. The q-normalised scheduler would
    // JIHAD_ASSERT on a NaN/Inf q anyway; better to surface the
    // poisoning as "zero scheduling data" so the autopilot
    // gracefully falls back to its static `p_` path (no schedule
    // active — Rule #13 fail-safe-then-loud upstream).
    if (!std::isfinite(h)) {
        return out;
    }

    // ── Mach branch ─────────────────────────────────────────────────
    Scalar T = kT0_K - kLapse_K_per_m * h;
    if (T < kT_strato_K) {
        T = kT_strato_K;
    }
    // Defensive: a degenerate T <= 0 would NaN the sqrt; the
    // stratospheric floor above guarantees T >= 216.65 K, but the
    // guard documents the invariant for future maintainers (Rule #22).
    if (T <= Scalar{0}) {
        return out;
    }
    const Scalar c = std::sqrt(kGamma * kR_J_per_kgK * T);
    // |vel_ned| — pure 3-vector norm; `StoredVec3` is `Eigen::Matrix`
    // so `.norm()` is a finite-cost stack operation.
    const Scalar v = nav.vel_ned.norm();
    if (!std::isfinite(v) || c <= Scalar{0}) {
        return out;
    }
    out.mach = v / c;

    // ── Dynamic-pressure branch (J-GS.QNORM Phase D) ────────────────
    // ρ(h) clamps `h` at 0 — the scale-height model is monotonically
    // increasing below sea level, but extending it to h < 0 yields
    // densities > ρ₀ which the controller has no qualified anchors
    // for. Capping at sea-level density is conservative + matches
    // the design tool's clamp.
    const Scalar h_clamped = (h > Scalar{0}) ? h : Scalar{0};
    const Scalar rho = kRho0_kg_per_m3 * std::exp(-h_clamped / kScaleHeight_m);
    // q = ½·ρ·v² — `v` is finite (checked above), `rho` is the
    // product of two finite constants + a bounded exp ∈ (0, 1] for
    // h ≥ 0, so `q` is guaranteed finite when both branches passed
    // their guards. No additional isfinite check needed (Rule #12:
    // the guards above are sufficient to prove the post-condition).
    out.q_dynamic_pa = Scalar{0.5} * rho * v * v;

    return out;
}

// Full scheduler-air-data view with an explicit q̄ sample boundary. Mach and
// altitude always remain on nav[n]; only q̄ may select q[n-1]. Requiring the
// caller to name the boundary prevents a recovered sampled-data law from
// silently changing the timing of unrelated modern controllers.
inline SchedulerAirData derive_scheduler_air_data_at_boundary(
    const NavState& nav, DynamicPressureSampleBoundary boundary,
    Scalar alt_msl_offset_m = Scalar{0}) noexcept {
    SchedulerAirData out =
        derive_scheduler_air_data(nav, alt_msl_offset_m);
    out.q_dynamic_pa =
        dynamic_pressure_at_boundary(nav, out.q_dynamic_pa, boundary);
    return out;
}

}  // namespace jihad::gnc
