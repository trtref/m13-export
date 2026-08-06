// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/still_detector.cpp
// @req SR-CAL-001
// J-R2.3.10 — see header for design notes.

#include "jihad/runtime/still_detector.hpp"

#include <algorithm>

namespace jihad::runtime {

StillDetector::StillDetector(StillDetectorConfig cfg) noexcept
    : cfg_(cfg) {}

void StillDetector::reset() noexcept {
    ema_              = Vector3::Zero();
    disp_             = Vector3::Zero();
    still_seconds_    = 0.0;
    is_still_         = false;
    has_first_sample_ = false;
}

void StillDetector::update(const Vector3& accel_m_s2, Scalar dt_s) noexcept {
    if (dt_s <= 0.0) {
        return;
    }

    // First sample: seed the EMA exactly to the measurement so the
    // detector doesn't burn its quiescent window dragging the mean
    // from zero up to ~1 g.
    if (!has_first_sample_) {
        ema_              = accel_m_s2;
        disp_             = Vector3::Zero();
        has_first_sample_ = true;
        return;
    }

    // EMA weight per PX4: w = dt / tau (linearised). Clamp to [0, 1]
    // so that very long dt steps don't blow up the recursion.
    const Scalar w = std::min<Scalar>(1.0, dt_s / std::max<Scalar>(cfg_.ema_tau_s, 1e-6));

    // EMA + dispersion update — same algebra as PX4's
    // detect_orientation() inner loop.
    const Vector3 d_signed = accel_m_s2 - ema_;
    ema_ += d_signed * w;

    // Squared dispersion clamped at 8× threshold² (PX4 cap, prevents
    // a single huge spike from saturating the axis indefinitely).
    const Scalar thr2     = cfg_.still_threshold_g * cfg_.still_threshold_g;
    const Scalar disp_cap = thr2 * 8.0;

    for (int i = 0; i < 3; ++i) {
        Scalar d_sq = d_signed(i) * d_signed(i);
        if (d_sq > disp_cap) d_sq = disp_cap;

        // Decay current dispersion + max-hold against the new value.
        disp_(i) = disp_(i) * (1.0 - w);
        if (d_sq > disp_(i)) disp_(i) = d_sq;
    }

    // Threshold (squared) and hysteresis exit threshold.
    const Scalar exit_thr2 = thr2 * cfg_.exit_hysteresis;

    const bool below_threshold =
        disp_(0) < thr2 && disp_(1) < thr2 && disp_(2) < thr2;

    const bool above_exit =
        disp_(0) > exit_thr2 || disp_(1) > exit_thr2 || disp_(2) > exit_thr2;

    if (below_threshold) {
        still_seconds_ += dt_s;
        if (still_seconds_ >= cfg_.still_time_s) {
            is_still_ = true;
        }
    } else if (above_exit) {
        // Hard exit: reset the still-time accumulator and clear flag.
        still_seconds_ = 0.0;
        is_still_      = false;
    }
    // else: in the hysteresis band — neither accumulate nor reset. Keep
    // the previous `is_still_` decision so we don't flicker.
}

}  // namespace jihad::runtime
