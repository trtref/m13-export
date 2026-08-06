// SPDX-License-Identifier: Apache-2.0
// @req SR-CTL-TB-001 SR-CTL-TB-003
// CATEGORY: design_only

// jihad/sim/rate_scheduler.hpp
//
// Multi-rate tick scheduler for closed-loop GNC. Lets navigation /
// guidance / control / allocation run at distinct rates over a single
// underlying simulator dt:
//
//   * control:    1000 Hz (every tick at dt = 1 ms — the inner loop)
//   * allocation: 1000 Hz (paired with control)
//   * guidance:    200 Hz (every 5 ticks at dt = 1 ms)
//   * navigation:  100 Hz (every 10 ticks at dt = 1 ms)
//
// The scheduler is a pure POD calculator: given a tick index and a
// configured rate, it answers "should this stage fire on this tick?"
// in O(1) integer arithmetic. No allocations, no state mutation per
// query — safe for hot-path use.
//
// Design constraint: rates must be integer divisors of (1 / dt). This
// guarantees deterministic execution across runs and makes the integer
// stride exact.

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>
#include <string>

namespace jihad::sim {

// ---------------------------------------------------------------------------
// RateConfig — desired loop rates in Hz.
// Defaults match the canonical tactical missile loop hierarchy
// (Garnell, Zarchan): inner loop 1 kHz, mid 200 Hz, outer 100 Hz.
//
// IMPORTANT (J-R7.CH7.11): these defaults REQUIRE a >= 1 kHz tick — i.e.
// dt <= 1e-3 — because every stage rate must divide the tick rate (1/dt) to an
// integer stride. Constructing ``RateScheduler(RateConfig{}, dt)`` with a
// coarser dt (e.g. the 100 Hz default tick, dt=0.01) makes the 200/1000 Hz
// stages exceed the tick rate and ``RateScheduler`` throws an ACTIONABLE
// std::invalid_argument (it names dt, the tick rate, and the remedy — it is
// NOT a silent clamp). For a coarser dt, set rates that divide 1/dt exactly
// (e.g. at dt=0.01: nav/guidance/control/allocation all <= 100 Hz).
// ---------------------------------------------------------------------------
struct RateConfig {
    Scalar nav_rate_hz = 100.0;
    Scalar guidance_rate_hz = 200.0;
    Scalar control_rate_hz = 1000.0;
    Scalar allocation_rate_hz = 1000.0;
};

// ---------------------------------------------------------------------------
// RateScheduler — pre-computes integer strides from (RateConfig, dt) and
// answers per-stage "should fire on tick N" queries.
//
// Tick 0 fires every stage (cold-start initialisation).
// Subsequent ticks fire stage X only when ``(tick % stride_X) == 0``.
// ---------------------------------------------------------------------------
class RateScheduler {
   public:
    // Throws ``std::invalid_argument`` if any rate is non-positive, if dt
    // is non-positive, or if any rate is not an integer divisor of
    // 1/dt (e.g. dt = 1 ms with a 333 Hz request — 1000/333 ≈ 3.003 — is
    // rejected). The integer-divisor rule is what makes the schedule
    // deterministic across rebuilds.
    RateScheduler(RateConfig cfg, Scalar dt);

    // Per-stage fire predicates. ``tick`` is 0-based, monotonic.
    bool should_tick_nav(int tick) const noexcept;
    bool should_tick_guidance(int tick) const noexcept;
    bool should_tick_control(int tick) const noexcept;
    bool should_tick_allocation(int tick) const noexcept;

    // Read-back of the integer strides (for diagnostics + tests).
    int nav_stride() const noexcept { return nav_stride_; }
    int guidance_stride() const noexcept { return guidance_stride_; }
    int control_stride() const noexcept { return control_stride_; }
    int allocation_stride() const noexcept { return allocation_stride_; }

    const RateConfig& config() const noexcept { return cfg_; }
    Scalar dt() const noexcept { return dt_; }

   private:
    RateConfig cfg_;
    Scalar dt_;
    int nav_stride_ = 0;
    int guidance_stride_ = 0;
    int control_stride_ = 0;
    int allocation_stride_ = 0;
};

}  // namespace jihad::sim
