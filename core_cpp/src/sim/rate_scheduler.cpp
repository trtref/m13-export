// SPDX-License-Identifier: Apache-2.0
// jihad/sim/rate_scheduler.cpp — Integer-stride multi-rate scheduler.
//
// CATEGORY: design_only

#include "jihad/common/no_exceptions.hpp"
#include "jihad/sim/rate_scheduler.hpp"

#include <cmath>
#include <stdexcept>
#include <string>

namespace jihad::sim {

namespace {

// Compute integer stride such that the stage fires at ~rate_hz when each
// tick advances by ``dt`` seconds. Throws when the ratio is not a small
// integer (within 1e-6 of integer) — that's the deterministic guarantee.
//
// J-R7.CH7.11 — the failure messages are ACTIONABLE (Rule #13 fail-loud +
// Rule #25 self-documenting): each names dt, the tick rate it implies, AND the
// concrete remedy. The latent landmine they defuse: the default RateConfig
// (nav 100 / guidance 200 / control+allocation 1000 Hz) assumes a >= 1 kHz tick
// (dt <= 1e-3); constructing RateScheduler(RateConfig{}, dt=0.01) (the 100 Hz
// default tick) trips the "exceeds tick rate" guard for the 200/1000 Hz stages.
// Behaviour is UNCHANGED for valid configs — only the error TEXT improves.
int stride_from_rate(Scalar rate_hz, Scalar dt, const char* stage_name) {
    if (!(rate_hz > 0.0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            std::string("RateScheduler: ") + stage_name +
            " rate must be > 0 Hz (got " + std::to_string(rate_hz) + ")"));
    }
    const Scalar tick_rate_hz = 1.0 / dt;
    // Shared context appended to both incompatibility messages so every failure
    // is self-explanatory: the tick rate is derived from dt, and the default
    // RateConfig's >= 1 kHz tick assumption is named (the usual root cause).
    const std::string ctx =
        std::string(" (tick rate = 1/dt = ") + std::to_string(tick_rate_hz) +
        " Hz, dt = " + std::to_string(dt) +
        " s). NOTE: the default RateConfig (guidance 200 / control 1000 Hz) "
        "assumes a >= 1 kHz tick (dt <= 0.001).";
    if (rate_hz > tick_rate_hz + 1e-6) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            std::string("RateScheduler: ") + stage_name + " rate " +
            std::to_string(rate_hz) + " Hz exceeds the tick rate " +
            std::to_string(tick_rate_hz) + " Hz" + ctx +
            " A stage cannot run faster than the integrator. Fix: reduce dt "
            "(e.g. dt=0.001 for a 1 kHz tick) OR lower " + stage_name +
            "_rate_hz to <= the tick rate."));
    }
    const Scalar ratio = tick_rate_hz / rate_hz;
    const int rounded = static_cast<int>(std::lround(ratio));
    if (rounded < 1) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            std::string("RateScheduler: ") + stage_name + " rate " +
            std::to_string(rate_hz) +
            " Hz rounds to a stride < 1 (rate too high)" + ctx +
            " Fix: lower " + stage_name + "_rate_hz to <= the tick rate."));
    }
    if (std::fabs(ratio - static_cast<Scalar>(rounded)) > 1e-6) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            std::string("RateScheduler: ") + stage_name + " rate " +
            std::to_string(rate_hz) +
            " Hz does not divide the tick rate to an integer stride (ratio = " +
            std::to_string(ratio) + ")" + ctx +
            " Fix: set " + stage_name +
            "_rate_hz to a divisor of the tick rate (e.g. tick, tick/2, "
            "tick/5), or choose dt so 1/(dt*rate) is an integer."));
    }
    return rounded;
}

}  // namespace

RateScheduler::RateScheduler(RateConfig cfg, Scalar dt) : cfg_(cfg), dt_(dt) {
    if (!(dt > 0.0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RateScheduler: dt must be > 0 (got " + std::to_string(dt) + ")"));
    }
    nav_stride_ = stride_from_rate(cfg.nav_rate_hz, dt, "navigation");
    guidance_stride_ = stride_from_rate(cfg.guidance_rate_hz, dt, "guidance");
    control_stride_ = stride_from_rate(cfg.control_rate_hz, dt, "control");
    allocation_stride_ =
        stride_from_rate(cfg.allocation_rate_hz, dt, "allocation");
}

bool RateScheduler::should_tick_nav(int tick) const noexcept {
    return tick >= 0 && (tick % nav_stride_) == 0;
}

bool RateScheduler::should_tick_guidance(int tick) const noexcept {
    return tick >= 0 && (tick % guidance_stride_) == 0;
}

bool RateScheduler::should_tick_control(int tick) const noexcept {
    return tick >= 0 && (tick % control_stride_) == 0;
}

bool RateScheduler::should_tick_allocation(int tick) const noexcept {
    return tick >= 0 && (tick % allocation_stride_) == 0;
}

}  // namespace jihad::sim
