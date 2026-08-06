// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/asymmetric_separation_fault_injector.hpp
//
// D.4 — asymmetric_separation: pyro bolts on the separating ring fire
// at slightly different times (sub-millisecond jitter) so the bolts
// that fire FIRST push their side of the ring before the other side
// has released. The result is an unintended angular kick on the upper
// stage at the moment of separation.
//
// Physical model
// ──────────────
//
// Real-world pyro bolts are spaced 4-8 around the separation ring.
// Manufacturing + thermal soak + ignition-electronics jitter produce
// a ~0.5-3 ms spread in firing times across the bolts. With the
// separation ring forces in the kN range, that millisecond-scale
// asymmetry generates angular impulses (J = τ·dt) that translate into
// upper-stage tip-off rates of 0.5-5 deg/s on each of the three body
// axes — well above the FCS settling envelope for tactical missiles
// (which typically allow ~10 deg/s tip-off before the rate-loop
// saturates).
//
// We don't model the bolt-by-bolt timing — that needs a structural
// ring solver. Instead the injector takes the operator's authored
// **resulting body-frame angular-rate kick** (rad/s on each of the
// three axes) and applies it directly to the state vector's omega
// portion AT THE FIRST tick after separation succeeds. This matches
// the operator's mental model: "give me a 2 deg/s yaw kick at the
// upper-stage separation event and let me see if the control loop
// recovers." The Pydantic boundary clamps each axis to ±0.5 rad/s
// (~28.6 deg/s — the upper limit before the FCS rate-loop would
// trivially saturate and reject the run).
//
// Hook signature
// ──────────────
//
// Implements `apply_post_separation_kick(t, state, mass_kg)` (hook
// (b) on ISeparationFaultInjector). Does NOT implement
// `should_suppress_next_separation` — the separation goes through
// normally; the injector only injects the post-event angular kick.
//
// Lifecycle
// ─────────
//
// * Idempotent: applied at most once per Monte Carlo trial (armed_
//   flag in the manager — same pattern as servo_stuck + tvc_stuck).
// * Reset clears armed_ so the next trial re-arms cleanly.
// * NaN-safe is_active() (Rule #12 — the gate cannot fire on a NaN
//   timestamp).
//
// Companion configs
// ─────────────────
//
// `AsymmetricSeparationFault` POD lives in `jihad::dynamics` so it
// can be a member of `SeparationFaultConfig` without dragging the
// fault_injection namespace into the dynamics include graph (mirrors
// the RcsStuckOpenFault + TvcStuckFault packaging from J-FAULT.2.x).

#pragma once

#include "jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp"

#include <cmath>

namespace jihad::dynamics {

/// D.4 asymmetric_separation POD. Operator authors the resulting
/// body-frame angular rate kick on each axis (rad/s) + the activation
/// time (s, must match the separation event time the Simulator is
/// going to fire — typically obtained from
/// MassPropertiesModel::next_separation_t()).
struct AsymmetricSeparationFault {
    Scalar t_start_s = Scalar{0};
    Scalar delta_omega_body_x_rad_s = Scalar{0};  ///< roll kick (rad/s)
    Scalar delta_omega_body_y_rad_s = Scalar{0};  ///< pitch kick (rad/s)
    Scalar delta_omega_body_z_rad_s = Scalar{0};  ///< yaw kick (rad/s)
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::separation_faults {

class AsymmetricSeparationFaultInjector final : public ISeparationFaultInjector {
public:
    explicit AsymmetricSeparationFaultInjector(
        jihad::dynamics::AsymmetricSeparationFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override { armed_ = false; }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        return t_now_s >= static_cast<double>(cfg_.t_start_s);
    }

    void apply_post_separation_kick(double t_now_s,
                                    SeparationStateVector& state,
                                    jihad::Scalar mass_kg) noexcept override {
        (void)mass_kg;
        if (armed_) return;                       // idempotent
        if (!is_active(t_now_s)) return;          // pre-onset
        // Layout: state[10..12] = body-frame angular rates (rad/s).
        state(10) += cfg_.delta_omega_body_x_rad_s;
        state(11) += cfg_.delta_omega_body_y_rad_s;
        state(12) += cfg_.delta_omega_body_z_rad_s;
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::AsymmetricSeparationFault&
    config() const noexcept {
        return cfg_;
    }
    [[nodiscard]] bool armed() const noexcept { return armed_; }

private:
    jihad::dynamics::AsymmetricSeparationFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::separation_faults
