// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/altitude_hold.cpp — vertical-plane altitude-hold PD+trim law.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12):
// - non-finite altitude/vz/dt or dt ≤ 0 → hold last α (no NaN, no pitch slam).
// - integral anti-windup clamp + output saturation keep α bounded.
// - ctor invariants asserted (Holzmann Rule 5).
//
// @req SR-CTL-ALTHOLD-001 SR-CTL-ALTHOLD-002 SR-CTL-ALTHOLD-003

#include "jihad/gnc/altitude_hold.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::gnc {

namespace {
Scalar clamp(Scalar x, Scalar lo, Scalar hi) noexcept {
    return std::max(lo, std::min(hi, x));
}
}  // namespace

AltitudeHold::AltitudeHold(AltitudeHoldConfig cfg) : cfg_(cfg) {
    if (!std::isfinite(cfg_.max_alpha_rad) || cfg_.max_alpha_rad <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AltitudeHold: max_alpha_rad must be finite and > 0."));
    }
    if (!std::isfinite(cfg_.integral_clamp_rad) || cfg_.integral_clamp_rad < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AltitudeHold: integral_clamp_rad must be finite and >= 0."));
    }
    if (!std::isfinite(cfg_.target_altitude_m) ||
        !std::isfinite(cfg_.alpha_trim_rad)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AltitudeHold: target_altitude_m and alpha_trim_rad must be finite."));
    }
    if (!std::isfinite(cfg_.k_alt) || cfg_.k_alt < 0.0 ||
        !std::isfinite(cfg_.k_vz) || cfg_.k_vz < 0.0 ||
        !std::isfinite(cfg_.k_i) || cfg_.k_i < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AltitudeHold: k_alt, k_vz, k_i must be finite and >= 0."));
    }
    // Start at the baseline trim α (clamped to the stall guard); the integral
    // builds any extra steady-state trim from there.
    last_alpha_ = clamp(cfg_.alpha_trim_rad, -cfg_.max_alpha_rad, cfg_.max_alpha_rad);
}

void AltitudeHold::reset() noexcept {
    integral_ = 0.0;
    last_alpha_ = clamp(cfg_.alpha_trim_rad, -cfg_.max_alpha_rad, cfg_.max_alpha_rad);
}

Scalar AltitudeHold::compute(Scalar altitude_m, Scalar vz_down_mps, Scalar dt_s) {
    // Invariant (Holzmann Rule 5): the ctor guarantees a positive stall guard.
    JIHAD_ASSERT(cfg_.max_alpha_rad > 0.0);

    // Rule #12 — a glitched altitude/vz or non-positive dt holds the last
    // command rather than poisoning the autopilot or slamming the pitch.
    if (!std::isfinite(altitude_m) || !std::isfinite(vz_down_mps) ||
        !std::isfinite(dt_s) || dt_s <= 0.0) {
        return last_alpha_;
    }

    const Scalar err_m = cfg_.target_altitude_m - altitude_m;

    // Integral accumulates the steady-state trim α; anti-windup clamps it to the
    // configured bound so it cannot wind past the stall guard.
    integral_ = clamp(integral_ + cfg_.k_i * err_m * dt_s,
                      -cfg_.integral_clamp_rad, cfg_.integral_clamp_rad);

    const Scalar alpha_rad =
        clamp(cfg_.alpha_trim_rad + cfg_.k_alt * err_m -
                  cfg_.k_vz * vz_down_mps + integral_,
              -cfg_.max_alpha_rad, cfg_.max_alpha_rad);

    // Post-condition (Holzmann Rule 5): a finite, bounded command.
    JIHAD_ASSERT(std::isfinite(alpha_rad));
    last_alpha_ = alpha_rad;
    return alpha_rad;
}

}  // namespace jihad::gnc
