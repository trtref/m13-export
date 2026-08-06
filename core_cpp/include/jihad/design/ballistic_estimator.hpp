// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// ballistic_estimator.hpp — Reduced-order 3-DoF apogee/Q-budget estimator.
//
// This is a point-mass along-trajectory integrator for design-time
// feedback. It is NOT a substitute for the full 6-DOF simulator (which
// models attitude, fin actuation, body-axis aero, mass-properties
// coupling, etc.).
//
// Integrator: classical 4th-order Runge–Kutta (RK4), O(h^4) local
//   truncation. Refactored 2026-05-25 from semi-implicit Euler per
//   Rule #34 (Approximation Fidelity Contract) + Zarchan Ch.1 audit.
//
//   The RK4 derivative samples are evaluated at t, t+dt/2 (twice), and
//   t+dt, so burn cutoff and linear mass depletion are integrated
//   consistently across each step. The 2-D state vector is
//   [along-trajectory velocity, along-trajectory position].
//
//   Convergence is verified by `tests/test_design_ballistic_convergence.cpp`
//   (dt-halving fixture). Empirical relative error at default dt=0.01 is
//   typically < 0.5% for apogee and max-Q on the design envelope
//   (subsonic..low-supersonic, vertical or near-vertical launch).
//
// Modelling caveats unchanged by the integrator upgrade:
//   - Exponential atmosphere (rho_0=1.225, H=8500 m) — ignores layered
//     ISA above the troposphere.
//   - Cd is geometric estimate (or single scalar override) — no Mach,
//     alpha, or compressibility build-up.
//   - 1-D along-trajectory projection — gravity bending of an angled
//     launch is approximated, not simulated.
//   - Linear mass depletion during burn — no chamber pressure model.
//   - Drag opposes velocity in BOTH directions (ascent + descent). The
//     descent uses the SAME single axial Cd with no tumbling, attitude, or
//     recovery (chute/airbrake) model, so the descent KPIs (flight_time_s,
//     impact, and any descent-phase max-Q/Mach) are advisory; apogee +
//     ascent max-Q are the load-bearing outputs.
//
// Expected accuracy (RK4 vs full 6-DOF):
//   - Vertical launch, subsonic..Mach 2: apogee ±5%, max-Q ±5%
//   - Vertical launch, > Mach 2: apogee ±10% (Cd Mach effects)
//   - Angled launch (< 60°): use as advisory only — geometry projection
//     is the limiting factor, not the integrator.
//
//   The "±5% vs full 6-DOF" claim is MACHINE-CHECKED, not asserted: with
//   drag + atmosphere + gravity held identical to this model, the integrator
//   + 1-D-reduction agree with the full 6-DOF Simulator to ~0.4% (apogee) and
//   ~0.1% (ascent max-Q) across the declared regime. The exponential-
//   atmosphere caveat alone adds ~0.4% near the ground, rising to ~2.1% at a
//   ~9 km apogee. See `tests/test_design_ballistic_parity.cpp` (the
//   truth-source parity contract) + `tests/test_design_ballistic_convergence
//   .cpp` (dt-halving self-consistency).
//
// Decision classification (Rule #34): `advisory_only` by default.
//   Consumers that gate on these numbers (red/green verdicts, warning
//   severity ≥ warn) MUST pair the estimate with a `truth_source`
//   parity test before promotion. See `docs/system/APPROXIMATION_REGISTRY.yaml`.
//
// Performance target: ~300 µs per call at default dt=0.01 s (≈ 6000
//   steps × ~50 ns/step). RK4 is ~4× more derivative evaluations than
//   Euler — `expm1`-free, branch-light arithmetic keeps the per-step
//   cost flat in practice.
#pragma once

#include "jihad/common/simulation_policy.hpp"
#include "jihad/design/design_spec.hpp"

namespace jihad::design {

// ─────────────────────────────────────────────────────────────────────────────
// Options
// ─────────────────────────────────────────────────────────────────────────────
struct BallisticOptions {
    double dt_s             = simulation_policy::kDefaultDtS;  // Integration timestep [s]
    double max_t_s          = 120.0;  // Maximum simulation time [s]
    double launch_angle_deg = 90.0;   // Elevation from horizontal [deg]
    double cd_override      = 0.0;     // If > 0, use this Cd instead of estimating
};

// ─────────────────────────────────────────────────────────────────────────────
// Result
// ─────────────────────────────────────────────────────────────────────────────
struct BallisticResult {
    double apogee_m         = 0.0;   // Maximum altitude [m]
    double max_q_pa         = 0.0;   // Maximum dynamic pressure [Pa]
    double max_g            = 0.0;   // Peak axial LOAD FACTOR [g] = sensed
                                     // specific force (T−D)/m over g0, gravity
                                     // EXCLUDED (accelerometer/airframe convention,
                                     // matches Simulator SR-CONS-GLOAD-001) — NOT
                                     // kinematic accel (≈0 in free-fall coast).
    double max_mach         = 0.0;   // Maximum Mach number
    double flight_time_s    = 0.0;   // Total flight time to ground [s]
    double burnout_alt_m    = 0.0;   // Altitude at burnout [m]
    double burnout_speed_mps = 0.0;  // Speed at burnout [m/s]
    double impact_speed_mps  = 0.0;  // |along-trajectory speed| at ground [m/s]
                                     // (drag-decelerated; 0 if it never lands)
};

// ─────────────────────────────────────────────────────────────────────────────
// API
// ─────────────────────────────────────────────────────────────────────────────

/// 3-DoF ballistic integration.  Uses DesignSpec for mass/thrust/geometry.
/// Atmosphere: exponential model (sea-level density, scale height 8500 m).
/// Drag: estimated from fineness ratio if cd_override == 0.
[[nodiscard]] BallisticResult estimate_ballistic_3dof(
    const DesignSpec& spec,
    const BallisticOptions& opt = {}
);

// ─────────────────────────────────────────────────────────────────────────────
// Helpers (exposed for unit testing)
// ─────────────────────────────────────────────────────────────────────────────

/// Simple exponential atmosphere model.  Returns density [kg/m³].
double atmo_density(double altitude_m);

/// Speed of sound at altitude (simplified ISA).  Returns [m/s].
double speed_of_sound(double altitude_m);

/// Estimate Cd from body fineness ratio (empirical correlation).
double estimate_cd_from_fineness(double fineness_ratio);

}  // namespace jihad::design
