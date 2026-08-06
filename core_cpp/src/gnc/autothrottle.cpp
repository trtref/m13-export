/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/autothrottle.cpp — speed-hold PI law.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12):
// - non-finite mach/dt or dt ≤ 0 → hold last throttle (no NaN, no thrust cut).
// - integral anti-windup clamp + output saturation keep throttle bounded.
// - ctor invariants asserted (Holzmann Rule 5).
//
// @req SR-CTL-AUTOTHROTTLE-001 SR-CTL-AUTOTHROTTLE-002 SR-CTL-AUTOTHROTTLE-003

#include "jihad/gnc/autothrottle.hpp"
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46) — reject-warn helper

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

Autothrottle::Autothrottle(AutothrottleConfig cfg) : cfg_(cfg) {
    if (!(cfg_.throttle_max > cfg_.throttle_min) ||
        !std::isfinite(cfg_.throttle_min) || !std::isfinite(cfg_.throttle_max)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autothrottle: require finite throttle_max > throttle_min."));
    }
    if (!std::isfinite(cfg_.target_mach) || cfg_.target_mach < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autothrottle: target_mach must be finite and >= 0."));
    }
    if (!std::isfinite(cfg_.kp) || cfg_.kp < 0.0 ||
        !std::isfinite(cfg_.ki) || cfg_.ki < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autothrottle: kp, ki must be finite and >= 0."));
    }
    // J-SIM-AUTOTHROTTLE-DEADBAND — finite + non-negative envelope.
    // Strictly negative or non-finite deadband is a config bug; the
    // controller refuses to silently coerce.
    if (!std::isfinite(cfg_.deadband_mach) || cfg_.deadband_mach < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autothrottle: deadband_mach must be finite and >= 0."));
    }
    // Start at the throttle floor; the integral builds the trim from there.
    last_throttle_ = cfg_.throttle_min;
}

void Autothrottle::reset() noexcept {
    integral_ = 0.0;
    last_throttle_ = cfg_.throttle_min;
}

// J-R-CTRL-1 (Rule #46) — supports_scheduling=false reject. Autothrottle's
// plant IS Mach; scheduling on Mach would create a dependency cycle. The
// reject is loud (stderr) but NOT throwing — see header docstring + the
// `NonlinearMpcController::set_schedule` rationale.
void Autothrottle::set_schedule(const IGainScheduler& schedule) noexcept {
    if (schedule.anchor_count() > 0) {
        scheduler_stash::emit_reject_warning("autothrottle", schedule);
    }
    // Empty schedule (NoOpScheduler) is silently accepted as a no-op.
}

Scalar Autothrottle::compute(Scalar mach_now, Scalar dt_s) {
    // Invariant (Holzmann Rule 5): the ctor guarantees a valid throttle band.
    JIHAD_ASSERT(cfg_.throttle_max > cfg_.throttle_min);

    // Rule #12 — a glitched Mach or non-positive dt holds the last command
    // rather than poisoning the engine or cutting thrust.
    if (!std::isfinite(mach_now) || !std::isfinite(dt_s) || dt_s <= 0.0) {
        return last_throttle_;
    }

    const Scalar err = cfg_.target_mach - mach_now;

    // J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — Mach deadband short-
    // circuit. The `deadband_mach > 0` guard is what guarantees Rule #20
    // bit-exact for the default 0.0 value — without it, `|err| <= 0`
    // would still alter behaviour at the exact-zero edge case (where
    // the legacy path computes `clamp(integral_, ...)` instead of
    // returning `last_throttle_`). With the guard, default 0 ⇒ this
    // branch is never taken ⇒ legacy path bit-exact.
    if (cfg_.deadband_mach > 0.0 && std::abs(err) <= cfg_.deadband_mach) {
        return last_throttle_;
    }

    // Integral accumulates the steady-state trim; anti-windup clamps it to the
    // physically meaningful throttle band so it cannot wind past saturation.
    integral_ = clamp(integral_ + cfg_.ki * err * dt_s,
                      cfg_.throttle_min, cfg_.throttle_max);

    const Scalar throttle =
        clamp(cfg_.kp * err + integral_, cfg_.throttle_min, cfg_.throttle_max);

    // Post-condition (Holzmann Rule 5): a finite, bounded command.
    JIHAD_ASSERT(std::isfinite(throttle));
    last_throttle_ = throttle;
    return throttle;
}

}  // namespace jihad::gnc
