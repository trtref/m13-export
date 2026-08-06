// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/altitude_hold.hpp — Vertical-plane altitude-hold PD+trim law.
//
// The vertical-plane TWIN of jihad/gnc/autothrottle.hpp (speed-hold). Where the
// autothrottle modulates engine throttle to hold a commanded Mach, this law
// commands an angle of attack each tick to hold a commanded altitude — so a
// cruise / glide missile flies level instead of climbing (too much α) or
// sinking (too little α). It is a standalone reusable component so multiple
// guidance laws / missiles can compose it (Rule #23) rather than re-deriving the
// altitude loop inline.
//
// Control law (PD on altitude + integral-as-trim + anti-windup)
// -------------------------------------------------------------
//   err_m        = target_altitude_m − altitude_m         (+ ⇒ below the hold)
//   integral    += k_i · err_m · dt                        (clamped to
//                                                            ±integral_clamp_rad;
//                                                            the steady-state
//                                                            trim α lives here)
//   alpha_rad    = clamp(alpha_trim_rad + k_alt·err_m
//                        − k_vz·vz_down_mps + integral_,
//                        −max_alpha_rad, +max_alpha_rad)
//
// vz_down_mps is +descending, so the −k_vz term adds α when sinking (rate
// damping). At the setpoint (err→0, vz→0) the proportional + rate terms vanish
// and the integral holds the trim α that sustains level flight — the standard PI
// steady-state offset. With k_i = 0 the law is pure PD (bit-exact legacy).
//
// Determinism (Rule #20): caller-owned integral + last-α state; no RNG; no wall
// clock; no static mutable. compute() is a pure function of
// (altitude_m, vz_down_mps, dt_s, state).
//
// IEEE 754 audit (Rule #12):
// - Non-finite altitude/vz/dt, or dt ≤ 0, HOLD the last commanded α (never a NaN
//   into the autopilot, never a pitch slam from a sensor glitch).
// - integral anti-windup clamp + final saturation keep α ∈ [−max, +max].
// - Inline assertions (Holzmann Rule 5): ctor-validated invariants asserted.
//
//
// @req SR-CTL-ALTHOLD-001 SR-CTL-ALTHOLD-002 SR-CTL-ALTHOLD-003

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Static configuration. Unit suffixes per Rule #25 (alt in m, α in rad, gains
// carry their physical ratio in the comment).
// ---------------------------------------------------------------------------
struct AltitudeHoldConfig {
    // Held altitude (m). 0 ⇒ caller passes the hold altitude here once it is
    // captured externally (caller-owned target, mirrors Autothrottle's target).
    Scalar target_altitude_m = 0.0;
    Scalar k_alt = 0.002;                  // rad α per metre of altitude error
    Scalar k_vz = 0.02;                    // rad α per m/s of descent rate
    Scalar k_i = 0.0;                      // rad α per (metre·s); 0 ⇒ pure PD
    Scalar alpha_trim_rad = 0.05236;       // baseline trim ~3 deg
    Scalar max_alpha_rad = 0.2618;         // stall guard ~15 deg (Rule #32)
    Scalar integral_clamp_rad = 0.2618;    // anti-windup bound on the integral α
};

// ---------------------------------------------------------------------------
// AltitudeHold — caller-owned PD+trim altitude-hold controller.
// ---------------------------------------------------------------------------
class AltitudeHold {
   public:
    explicit AltitudeHold(AltitudeHoldConfig cfg);

    // Per-tick: returns the commanded angle of attack (rad) ∈
    // [−max_alpha_rad, +max_alpha_rad]. altitude_m = current altitude; the hold
    // target is cfg.target_altitude_m. vz_down_mps = +descending. Holds the
    // previous command on non-finite inputs / dt ≤ 0 (Rule #12).
    Scalar compute(Scalar altitude_m, Scalar vz_down_mps, Scalar dt_s);

    // Reset the integral + last command (sim re-run).
    void reset() noexcept;

    Scalar integral() const noexcept { return integral_; }
    Scalar last_alpha() const noexcept { return last_alpha_; }
    const AltitudeHoldConfig& config() const noexcept { return cfg_; }

   private:
    AltitudeHoldConfig cfg_;
    Scalar integral_ = 0.0;       // accumulated trim α (k_i·∫err·dt)
    Scalar last_alpha_;           // held on a bad tick
};

}  // namespace jihad::gnc
