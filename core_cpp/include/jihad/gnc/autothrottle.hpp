/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/autothrottle.hpp — Speed-hold (Mach-hold) autothrottle PI law.
//
// J-ATH.2.1 (historical context: PENDING_PLAN.md::J-ATH closure row).
// The "cruise control" for an air-breathing cruise sustainer: it modulates
// the engine throttle each tick
// to hold a commanded Mach, so the missile flies level (subsonic) instead of
// sinking (too little thrust) or going supersonic (too much). Consumes the live
// AirBreathingDeckEngine throttle hook built in PROPULSION_ENGINE_MODELING_PLAN.
//
// Control law (PI with integral-as-trim + anti-windup + Mach deadband)
// --------------------------------------------------------------------
//   err          = target_mach − mach_now
//   if |err| ≤ deadband_mach (deadband_mach > 0):
//       return last_throttle_   ← skip integral update + hold previous command
//   integral    += ki · err · dt           (clamped to [0, throttle_max] — the
//                                            steady-state trim throttle lives here)
//   throttle     = clamp(kp · err + integral, throttle_min, throttle_max)
//
// At the setpoint (err→0) the proportional term vanishes and the integral holds
// the trim throttle that sustains cruise — the standard PI steady-state offset.
//
// Mach deadband (J-SIM-AUTOTHROTTLE-DEADBAND, 2026-06-03):
// The optional `deadband_mach` zone around `err = 0` prevents hunting from Mach
// sensor noise — typical operator workflow uses ~0.01–0.05 Mach. Setting
// `deadband_mach = 0` (DEFAULT) disables the deadband entirely — bit-exact
// legacy pre-J-SIM-AUTOTHROTTLE-DEADBAND behaviour (Rule #20). The short-
// circuit on `deadband_mach > 0` is what guarantees the bit-exact preservation
// (without it, `|err| ≤ 0` would still alter behaviour at the edge case
// `err == 0` exactly — see compute() for the strict-positivity guard).
//
// Determinism (Rule #20): caller-owned integral + last-throttle state; no RNG;
// no wall clock. compute() is a pure function of (mach_now, dt, state).
//
// IEEE 754 audit (Rule #12):
// - Non-finite mach/dt, or dt ≤ 0, HOLD the last commanded throttle (never a
//   NaN into the engine, never a thrust cut from a sensor glitch).
// - integral anti-windup clamp + final saturation keep throttle ∈ [min, max].
// - Inline assertions (Holzmann Rule 5): ctor-validated invariants asserted.
//
//
// @req SR-CTL-AUTOTHROTTLE-001 SR-CTL-AUTOTHROTTLE-002 SR-CTL-AUTOTHROTTLE-003

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Static configuration. Unit suffixes per Rule #25 (mach + gains dimensionless).
// ---------------------------------------------------------------------------
struct AutothrottleConfig {
    Scalar target_mach = 0.8;        // commanded cruise speed (Mach)
    Scalar kp = 2.0;                 // proportional gain (throttle per Mach error)
    Scalar ki = 0.5;                 // integral gain (throttle per Mach·s)
    Scalar throttle_min = 0.0;       // 0 ⇒ engine may be commanded off
    Scalar throttle_max = 1.0;       // 1 ⇒ stoichiometric ceiling

    // J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — Mach deadband for
    // sensor-noise rejection. When > 0, the controller skips the
    // integral update + holds the last throttle command whenever
    // |target_mach - mach_now| ≤ deadband_mach. Default 0 disables
    // the deadband entirely → bit-exact legacy behaviour (Rule #20).
    // Typical operator workflow: 0.01–0.05 Mach (1–5% of the
    // commanded speed).
    Scalar deadband_mach = 0.0;
};

// ---------------------------------------------------------------------------
// Autothrottle — caller-owned PI speed-hold controller.
// ---------------------------------------------------------------------------
class Autothrottle {
   public:
    explicit Autothrottle(AutothrottleConfig cfg);

    // Per-tick: returns the commanded throttle ∈ [throttle_min, throttle_max].
    // Holds the previous command on non-finite mach/dt (Rule #12).
    Scalar compute(Scalar mach_now, Scalar dt_s);

    // Reset the integral + last command (sim re-run).
    void reset() noexcept;

    Scalar integral() const noexcept { return integral_; }
    Scalar last_throttle() const noexcept { return last_throttle_; }
    const AutothrottleConfig& config() const noexcept { return cfg_; }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **supports_scheduling=false** (`MDB.yaml::autothrottle::
    // supports_scheduling = false`). Autothrottle is a single PI loop
    // on Mach hold (`target_mach`, `kp`, `ki`) with no inertial-tensor
    // / aerodynamic gain that varies with Mach × altitude. The plant
    // it regulates IS Mach — scheduling the gains on Mach would create
    // a dependency cycle. Per Rule #46 the controller declares itself
    // unsupported and rejects any installed schedule loudly.
    //
    // Identical reject contract as `NonlinearMpcController::set_schedule`
    // — see that docstring for why we warn (stderr) but do NOT throw.
    //
    // Diagnostic name `"autothrottle"` (no `name()` method on this class
    // because `Autothrottle` is NOT an `AutopilotBackend`; the literal
    // is hard-coded in the warning text by the helper).
    void set_schedule(const IGainScheduler& schedule) noexcept;

   private:
    AutothrottleConfig cfg_;
    Scalar integral_ = 0.0;       // accumulated trim throttle (ki·∫err·dt)
    Scalar last_throttle_;        // held on a bad tick
};

}  // namespace jihad::gnc
