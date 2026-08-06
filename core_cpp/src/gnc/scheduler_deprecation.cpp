/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/scheduler_deprecation.cpp — Rule #24 deprecation lane impl.
//
// CATEGORY: flight_optional
//
// See scheduler_deprecation.hpp for the design rationale + the
// q_max / q_min > 5 calibration. Implementation is pure scalar arithmetic
// (Rule #21 portability — no Eigen, no intrinsics, no builtins; ISO C++17
// compiles cleanly across host GCC + ARM arm-none-eabi + WASM Emscripten).
//
// @req SR-CTL-DEPR-QNORM-001 (placeholder, see header)

#include "jihad/gnc/scheduler_deprecation.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc::deprecation {

namespace {

// ISA exponential atmosphere ρ(h) = ρ0·exp(−h/H), a = 340 m/s — an
// INDEPENDENT copy of the same fit the run-loop scheduler uses (the Rule
// #108 boundary tracked in APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa).
//
// Approximation regime (J-ATM-UNIFY.0 / .4.7, Rule #72/#109): this exp is
// only < 5 % accurate in [0, ~8 km]; the measured density error grows past
// +30 % above 20 km (+99 % @ 30 km) vs US-Standard-1976 — full matrix in the
// header + the registry entry (the earlier "~10 % across [0, 30 km]" claim
// was FALSE). KEPT on exp (NOT migrated to the sealed table) — the
// J-ATM-UNIFY.4.7 fast-check proved the error cannot flip THIS gate's
// verdict: it is a BOOLEAN advisory (the 5× q-ratio screen), not a
// flight-path quantity, and any envelope reaching ≥ ~14 km has a density
// ratio exp(h/H) ≥ 5 ALONE, so q_max/q_min ≫ 5 under BOTH exp and the sealed
// table (10-120× for the cruise / SAM / SRBM / HGV rockets it fires on). The
// only reachable flip is a contrived narrow ≤ 5 km envelope within ~4 % of
// the 5× threshold (exp 4.83 vs table 5.03) — not a wide envelope. The
// actual schedule SYNTHESIS uses the full ISA table; this exp is only the
// envelope-width screen. Rule #25 — every constant carries a unit suffix.
constexpr Scalar kRho0_kg_m3      = Scalar{1.225};   // sea-level density (ISA 1976)
constexpr Scalar kScaleHeight_m   = Scalar{8500.0};  // ISA exponential scale height
constexpr Scalar kSpeedOfSound_m_s = Scalar{340.0};  // approximate, suffices for ratio

// Calibration: A1_tactical envelopes (Mach 0.5..3 × alt 0..20 km) have
// q_max/q_min ≈ 1.5–3×, so 5× is a clear threshold that fires only on
// cruise / SAM / SRBM / HGV (10× to 120× per the field measurement that
// founded LIPSCHITZ_BOUNDS.yaml). Documented one-line audit visibility.
constexpr Scalar kQRatioThreshold = Scalar{5.0};

// q = ½ · ρ(h) · (M · a_s)²  — pure, deterministic, allocation-free.
// Floors `h` at 0 to avoid `exp(+ve)` blowing up if a bogus negative
// altitude slipped past the scheduler's validation (defensive — the
// scheduler already rejects non-finite anchors via `try_from_points`,
// so this is belt-and-suspenders for the legacy throwing constructor
// path).
Scalar q_at(Scalar mach, Scalar altitude_m) noexcept {
    const Scalar h = (altitude_m > Scalar{0}) ? altitude_m : Scalar{0};
    const Scalar rho_kg_m3 = kRho0_kg_m3 * std::exp(-h / kScaleHeight_m);
    const Scalar v_m_s = mach * kSpeedOfSound_m_s;
    return Scalar{0.5} * rho_kg_m3 * v_m_s * v_m_s;
}

}  // namespace

bool schedule_envelope_recommends_q_normalisation(
    const ThreeLoopScheduler& schedule) noexcept {
    if (schedule.mach_count() == 0 || schedule.altitude_count() == 0) {
        // Empty / partially-empty schedule — nothing to warn about.
        return false;
    }

    Scalar q_min = std::numeric_limits<Scalar>::infinity();
    Scalar q_max = Scalar{0};
    bool saw_any_positive = false;

    // Walk the FULL anchor grid (not just the corner) — the ratio
    // discrimator is between the lowest-q anchor (typically high
    // altitude + low Mach) and the highest-q anchor (sea level + max
    // Mach), and those need not sit at the same axis corner.
    for (Scalar mach : schedule.mach_axis()) {
        for (Scalar alt_m : schedule.altitude_axis()) {
            // Rule #12 adversarial — skip non-finite anchor values
            // rather than poisoning the min/max with NaN. The
            // scheduler's `try_from_points` factory already rejects
            // non-finite axes, but the legacy throwing ctor + the
            // host-side default-constructed-then-mutated path leave a
            // sliver where a NaN could reach us.
            if (!std::isfinite(mach) || !std::isfinite(alt_m)) {
                continue;
            }
            const Scalar q = q_at(mach, alt_m);
            if (!std::isfinite(q) || q <= Scalar{0}) {
                continue;
            }
            saw_any_positive = true;
            if (q < q_min) q_min = q;
            if (q > q_max) q_max = q;
        }
    }

    if (!saw_any_positive) {
        // Every anchor produced a non-finite or non-positive q — refuse
        // to warn (Rule #38 — honest emptiness, not a false positive).
        return false;
    }
    if (q_min <= Scalar{0} || !std::isfinite(q_min) || !std::isfinite(q_max)) {
        return false;
    }

    return (q_max / q_min) > kQRatioThreshold;
}

}  // namespace jihad::gnc::deprecation
