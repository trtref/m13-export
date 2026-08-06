// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-WIND-GUST-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/wind_gust_fault_injector.hpp
//
// I.1 wind_gust — J-FAULT.10.1 (Phase 10, 2026-06-07).
//
// Simulates a sudden wind step starting at `t_start_s` lasting
// `duration_s` (typical 3-10 s — the cross-section a max-Q gust
// fronts before the rocket has cleared the boundary layer or the
// jet stream lattice). The injector adds an NED-frame velocity
// perturbation `(gust_north_mps, gust_east_mps, gust_down_mps)` to
// the simulator's wind input.
//
// Observable behaviour (this layer):
//   * `apply_wind_perturbation(t, out_delta_ned)` writes the gust
//     vector into the caller-owned out-parameter (ADDITIVE — the
//     caller seeds with whatever nominal wind is in play and the
//     injector adds the gust on top) when in the time window and
//     returns true; otherwise returns false and leaves
//     `out_delta_ned` UNTOUCHED.
//   * `current_gust_ned_mps(t)` const accessor returns the gust
//     vector if active, else `Vector3::Zero()`. Useful for
//     diagnostics + downstream consumers that prefer a query
//     rather than the additive out-parameter dispatch.
//
// RUNTIME SCOPE (Rule #36):
//   * The host simulator consumes this injector in
//     `Simulator::compute_derivative`, where the gust changes
//     `v_air = v_ground - wind` before `AerodynamicsModel` computes
//     forces and moments. Runtime application counters below are exported
//     through EnvironmentFaultManager for the operator fault report.
//   * The injector models a SQUARE-PROFILE gust — the gust appears
//     instantaneously at `t_start_s` and disappears instantaneously
//     at `t_start_s + duration_s`. A real atmospheric gust has a
//     finite rise time + tapered tail; the square profile is the
//     worst-case envelope for the controller's response (the rise
//     time is what the controller has to react to — the longer the
//     tail, the more time the controller has to settle).
//
// Window semantics:
//   * Active iff `t_now_s ∈ [t_start_s, t_start_s + duration_s]`.
//   * `duration_s ≤ 0` is pathological — Pydantic boundary rejects;
//     the C++ guard returns false (no-op).
//
// Envelope (defensive — Pydantic boundary is the primary gate):
//   * `duration_s ∈ [0.1, 60.0]` — 100 ms to 1-minute gust. Shorter
//     than 100 ms is sub-aero-response (the rocket inertia damps it
//     out before the controller reacts); longer than 1 minute is
//     not really a "gust" but a steady-state wind shift.
//   * `|gust_*_mps| ≤ 100.0` — 100 m/s ≈ 360 km/h ≈ the
//     Saturn-V-class max-Q gust envelope (a catastrophic case that
//     would tear a tactical missile apart but is the upper bound
//     of "physically observable on Earth").
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s + out_delta_ned components
//     before any mutation.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultWindGust`) is the primary gate.
//   * Rule #20 — deterministic: same (cfg, t) ⇒ same delta vector.
//     NO RNG anywhere — closed-form additive perturbation.
//   * Rule #25 — every Scalar carries `_s` / `_mps` suffix.
//   * Rule #30 — apply_wind_perturbation returns false + leaves
//     out_delta_ned UNTOUCHED when !is_active.
//   * Rule #32 — defensive envelope documented above; the ctor
//     asserts the time + duration are non-negative + the gust
//     magnitudes are within the published bound.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/environment_faults/i_environment_fault_injector.hpp"

#include <cmath>
#include <cstdint>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::environment_faults {

/// POD config (operator-supplied).
///
/// Defaults model a moderate 10 m/s (~36 km/h) northerly gust
/// lasting 5 seconds — the typical max-Q crosswind envelope a
/// tactical missile encounters during boost.
struct WindGustFault {
    /// Mission time (s) at which the gust begins.
    Scalar t_start_s = 0.0;
    /// Gust duration (s). Default 5.0 s = typical max-Q crosswind
    /// envelope. Defensive envelope: [0.1, 60.0] s.
    Scalar duration_s = 5.0;
    /// Gust north component (m/s). Default +10 m/s (~36 km/h
    /// northerly). Defensive envelope: |gust_north_mps| ≤ 100.0.
    Scalar gust_north_mps = 10.0;
    /// Gust east component (m/s). Default 0 (pure-north gust).
    /// Defensive envelope: |gust_east_mps| ≤ 100.0.
    Scalar gust_east_mps = 0.0;
    /// Gust down component (m/s, NED frame — positive = downward).
    /// Default 0 (no vertical component). Defensive envelope:
    /// |gust_down_mps| ≤ 100.0.
    Scalar gust_down_mps = 0.0;
};

class WindGustFaultInjector final : public IEnvironmentFaultInjector {
public:
    explicit WindGustFaultInjector(const WindGustFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density ≥ 1
        // per function). Defensive against a future resolver bug
        // that bypasses the Pydantic validator — the loud refusal
        // lives at the Python boundary (Rule #13), but the C++
        // injector also refuses internal misconfiguration.
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.duration_s > 0.0 && cfg_.duration_s <= 60.0);
        JIHAD_ASSERT(std::abs(cfg_.gust_north_mps) <= 100.0);
        JIHAD_ASSERT(std::abs(cfg_.gust_east_mps) <= 100.0);
        JIHAD_ASSERT(std::abs(cfg_.gust_down_mps) <= 100.0);
    }

    [[nodiscard]] bool apply_wind_perturbation(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept override {
        // Rule #30 Liskov: no-op when inactive — and leave the
        // out-parameter UNTOUCHED so the caller's accumulator
        // pattern (seed with nominal wind, then add gust on top)
        // works cleanly even on pre-window calls.
        if (!is_active(t_now_s)) return false;
        // Rule #12 — refuse to mutate when the caller seeded the
        // accumulator with NaN/Inf (a silent NaN propagation would
        // corrupt every later aero calculation). The is_active()
        // gate above already filters NaN/Inf `t_now_s`.
        if (!std::isfinite(out_delta_ned.x()) ||
            !std::isfinite(out_delta_ned.y()) ||
            !std::isfinite(out_delta_ned.z())) {
            return false;
        }
        ++application_count_;
        // ADDITIVE perturbation — the caller seeded the accumulator
        // with whatever nominal wind they have (typically zero for
        // a fresh tick); we add the gust components on top.
        out_delta_ned.x() += cfg_.gust_north_mps;
        out_delta_ned.y() += cfg_.gust_east_mps;
        out_delta_ned.z() += cfg_.gust_down_mps;
        return true;
    }

    /// Const accessor — returns the gust vector if currently active,
    /// else `Vector3::Zero()`. Useful for diagnostics + downstream
    /// consumers that prefer a query semantics over the additive
    /// `apply_wind_perturbation` out-parameter dispatch.
    [[nodiscard]] jihad::Vector3 current_gust_ned_mps(
        Scalar t_now_s) const noexcept {
        if (!is_active(t_now_s)) {
            return jihad::Vector3::Zero();
        }
        return jihad::Vector3(cfg_.gust_north_mps, cfg_.gust_east_mps,
                              cfg_.gust_down_mps);
    }

    void reset() noexcept override { application_count_ = 0; }

    [[nodiscard]] std::uint64_t application_count() const noexcept {
        return application_count_;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12): `NaN >= X` evaluates false in IEEE
        // 754, so a poisoned `t_now_s` short-circuits to "inactive".
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (t_now_s > cfg_.t_start_s + cfg_.duration_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "wind_gust";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "I.1 wind_gust — gust_ned_mps=(" << cfg_.gust_north_mps << ", "
           << cfg_.gust_east_mps << ", " << cfg_.gust_down_mps
           << ") window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_start_s + cfg_.duration_s) << "]s (duration_s="
           << cfg_.duration_s << ")";
        return os.str();
    }

    [[nodiscard]] const WindGustFault& cfg() const noexcept { return cfg_; }

private:
    WindGustFault cfg_;
    std::uint64_t application_count_ = 0;
};

}  // namespace jihad::sim::fault_injection::environment_faults
