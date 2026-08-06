// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/common/physical_envelope.hpp — Rule #32 physical bounds (Page 1.2 founding scope).
//
// @req: traceability anchor is the data registry it mirrors, not a single SR —
//       docs/system/PHYSICAL_ENVELOPE.yaml (per-quantity min/max + citation) +
//       the CI gate tools/check_physical_envelope.py that enforces parity.
//
// Canonical min/max values mirror docs/system/PHYSICAL_ENVELOPE.yaml.
// CI gate: tools/check_physical_envelope.py

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <cmath>

namespace jihad::physical_envelope {

// vehicle-frame-length (m)
constexpr Scalar kVehicleFrameLengthMinM = 0.1;
constexpr Scalar kVehicleFrameLengthMaxM = 50.0;

// vehicle-frame-diameter (m)
constexpr Scalar kVehicleFrameDiameterMinM = 0.01;
constexpr Scalar kVehicleFrameDiameterMaxM = 5.0;

// vehicle-stage-axial-length (m)
constexpr Scalar kVehicleStageAxialLengthMinM = 0.05;
constexpr Scalar kVehicleStageAxialLengthMaxM = 30.0;

// J-R7.11.14 — Rule #14 + Rule #32 closure (Finding #2 of the
// 2026-05-25 Page 1.8 deep inspection). Pre-fix the C++ Sutton-Graves
// path (`simulator.cpp:51` + `thermal_model.cpp:69` + `:133`) only
// rejected `nose_radius_m <= 0.0` — a programmatic caller (test
// fixture, pybind, ROS bridge) could pass `nose_radius_m = 1e-9` and
// the Sutton-Graves K * sqrt(rho / R_n) * V^3 would produce a
// ~31 600× higher stagnation flux than the documented sharp-tip case
// (sqrt(1/1e-9) ≈ 31 623), saturating the AblationModel's recession
// integration within ms. The full bounded helpers below replace the
// half-checks (Rule #32 anti-pattern: «JIHAD_ASSERT(x > 0)» without
// upper bound).
//
// vehicle-thermal-nose-radius (m)
constexpr Scalar kVehicleThermalNoseRadiusMinM = 0.001;
constexpr Scalar kVehicleThermalNoseRadiusMaxM = 1.0;

// vehicle-thermal-tps-thickness (mm). Unlike the sibling quantities this pair
// carries NO wrapper assert_* helper: its only C++ consumer is the design-only
// AblationModel::fraction_remaining, which enforces the envelope with an
// AblationError throw (a std::invalid_argument subclass) to preserve its
// existing exception contract — JIHAD_ASSERT would throw the wrong type. These
// are the SSOT constants; ablation_model.cpp consumes them directly and the
// wire layers (Vue clamp + Pydantic ge=1/le=50) remain the primary guards.
constexpr Scalar kVehicleThermalTpsThicknessMinMm = 1.0;
constexpr Scalar kVehicleThermalTpsThicknessMaxMm = 50.0;

// J-R7.36.8 — Rule #32 closure for the simulator integration timestep
// (Zarchan Ch.1 audit Gap #6). Pre-J-R7.36.8 the simulator + every
// Pydantic `dt` field used `gt=0.0` only (Rule #32 anti-pattern: «x > 0»
// half-check with no upper bound). A direct API caller could POST
// `dt = 0.5` or `dt = 1.0` and the simulator would happily integrate a
// 6-DOF rocket at 1 Hz tick rate — the RK4 trajectory becomes
// nonsense within the first second (Zarchan §1: «h must be several
// times smaller than the smallest time constant»; a typical 25 ms
// actuator τ alone demands h ≤ 0.005 s). The lower bound 1e-6 excludes
// sub-microsecond integration nobody could ever WCET-fit; the upper
// bound 0.1 covers the design envelope (50 Hz minimum sim tick, matches
// the slowest closed-loop test fixture in repo).
//
// sim-integration-dt (s)
constexpr Scalar kSimIntegrationDtMinS = 1e-6;
constexpr Scalar kSimIntegrationDtMaxS = 0.1;

inline void assert_vehicle_frame_length_m(Scalar length_m) {
    JIHAD_ASSERT(std::isfinite(length_m));
    JIHAD_ASSERT(length_m >= kVehicleFrameLengthMinM
                 && length_m <= kVehicleFrameLengthMaxM);
}

inline void assert_vehicle_frame_diameter_m(Scalar diameter_m) {
    JIHAD_ASSERT(std::isfinite(diameter_m));
    JIHAD_ASSERT(diameter_m >= kVehicleFrameDiameterMinM
                 && diameter_m <= kVehicleFrameDiameterMaxM);
}

inline void assert_vehicle_stage_axial_length_m(Scalar length_m) {
    JIHAD_ASSERT(std::isfinite(length_m));
    JIHAD_ASSERT(length_m >= kVehicleStageAxialLengthMinM
                 && length_m <= kVehicleStageAxialLengthMaxM);
}

inline void assert_vehicle_thermal_nose_radius_m(Scalar nose_radius_m) {
    JIHAD_ASSERT(std::isfinite(nose_radius_m));
    JIHAD_ASSERT(nose_radius_m >= kVehicleThermalNoseRadiusMinM
                 && nose_radius_m <= kVehicleThermalNoseRadiusMaxM);
}

inline void assert_sim_integration_dt_s(Scalar dt_s) {
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s >= kSimIntegrationDtMinS
                 && dt_s <= kSimIntegrationDtMaxS);
}

// J-R7.72 (Zarchan Ch.5 §Numerical Considerations) — DYNAMIC integration-step
// guard layered on top of the static [1e-6, 0.1] envelope above. The static
// bound cannot see the loop's fastest time constant; Ch.5 requires the step to
// also satisfy `dt ≤ T_fastest / k`. RK4 (the simulator's integrator) holds
// accuracy at k = 2 (Ch.5's RK2 rule is k = 5; RK4 keeps the same accuracy at
// ~2.5× the RK2 step — Ch.5's own example: 0.02 s RK4 == 0.01 s RK2).
//
// This is the SINGLE SOURCE OF TRUTH for the factor (Rule #23): the server-side
// advisory `_warnings.collect_integration_step_warnings` mirrors it, and the
// Simulator ctor uses it so the native-caller / pybind path (which bypasses the
// server warning) is no longer blind to a τ/2-violating step. NON-FATAL by
// design — the static envelope above stays the hard gate; this is the Ch.5
// advisory the sandbox surfaces (R7.34: warn, do not block).
constexpr Scalar kIntegrationStepRk4Factor = 2.0;

inline Scalar integration_step_recommended_max_dt_s(Scalar tau_fastest_s) {
    return tau_fastest_s / kIntegrationStepRk4Factor;
}

// True when `dt_s` resolves the fastest loop mode `tau_fastest_s` (dt ≤ τ/2).
// A non-positive / non-finite τ means "no known fast mode to bind against" ⇒
// returns true (no fabricated failure — Rule #12 / Rule #36).
[[nodiscard]] inline bool integration_step_adequate(Scalar dt_s, Scalar tau_fastest_s) {
    if (!(tau_fastest_s > Scalar{0}) || !std::isfinite(tau_fastest_s)) {
        return true;
    }
    return dt_s <= integration_step_recommended_max_dt_s(tau_fastest_s);
}

// Vehicle aerodynamic axial reference length (m).
// `AerodynamicsConfig::L_ref` has one meaning on every path: the axial
// characteristic length used for Reynolds number (rho*V*L_ref/mu). Moment
// coefficients and CG reference-point transfer use the independent caliber
// `D_body`. This split prevents L/D path-dependent physics.
constexpr Scalar kVehicleAeroRefLengthMinM = kVehicleFrameLengthMinM;    // 0.1
constexpr Scalar kVehicleAeroRefLengthMaxM = kVehicleFrameLengthMaxM;    // 50.0

inline void assert_vehicle_aero_reference_length_m(Scalar l_ref_m) {
    JIHAD_ASSERT(std::isfinite(l_ref_m));
    JIHAD_ASSERT(l_ref_m >= kVehicleAeroRefLengthMinM
                 && l_ref_m <= kVehicleAeroRefLengthMaxM);
}

// J-R7.59 — Rule #32 closure for the launch-site MSL altitude (Finding #2 of
// the 2026-05-30 Page 2.2 deep inspection). The atmosphere model is queried at
// MSL = (height above launch pad) + launch_altitude_m, so a ground launch from
// a high plateau experiences the correct (thinner) air density instead of the
// pre-fix sea-level assumption. Bounds MIRROR the wire-side LaunchSiteSpec.alt_m
// Pydantic field (ge=-500, le=10000) for cross-boundary parity (Rule #14): the
// lower bound covers the Dead-Sea-floor class of sites (~-430 m), the upper
// bound is a generous ceiling for any conceivable high-altitude launch (the
// highest real launch sites are ~5 km; the US Standard Atmosphere remains valid
// far beyond). Default 0.0 ⇒ bit-exact sea-level legacy path.
//
// sim-launch-altitude (m, MSL)
constexpr Scalar kSimLaunchAltitudeMinM = -500.0;
constexpr Scalar kSimLaunchAltitudeMaxM = 10000.0;

inline void assert_sim_launch_altitude_m(Scalar launch_altitude_m) {
    JIHAD_ASSERT(std::isfinite(launch_altitude_m));
    JIHAD_ASSERT(launch_altitude_m >= kSimLaunchAltitudeMinM
                 && launch_altitude_m <= kSimLaunchAltitudeMaxM);
}

// R7.PAGE27-WIND-CPP — Rule #32 closure for the Stage 2.7 wind-profile
// component magnitude (PHYSICAL_ENVELOPE::run-wind-component + the down axis).
// AtmosphereModel::validate_table consumes the resampled wind columns; a
// harness / pybind / test caller that builds an AtmosphereTable directly
// bypasses the Vue WIND_SPEED_MAX_MPS clamp + the Pydantic WindProfileNode
// Field bounds, so the table validator re-asserts the same envelope as the
// native-caller defense (mirrors the temperature/pressure floors). Horizontal
// (north/east) mirrors WindProfileNode.north_m_s/east_m_s ge=-150/le=150 —
// jet-stream core ≈100 m/s, tropical-cyclone gust record ≈113 m/s, so 150 m/s
// (≈540 km/h) sits well above any real wind. Vertical (down) mirrors
// WindProfileNode.down_m_s ge=-50/le=50 (the UI always sends 0; severe-
// convection up/downdrafts peak ≈50 m/s). Closes
// MOCK_DEBT::wind-profile-cpp-envelope-assertion-pending.
//
// run-wind-component (m/s, horizontal NED magnitude)
constexpr Scalar kWindHorizontalComponentMaxMps = 150.0;
// run-wind down axis (m/s, vertical magnitude)
constexpr Scalar kWindVerticalComponentMaxMps = 50.0;

// The wind envelope is SYMMETRIC about zero, so a single MAX constant + an
// abs() check is the canonical form (a separate `*MinMps = -*MaxMps` would be
// redundant noise). These helpers are the SSOT bound check consumed by
// AtmosphereModel::validate_table (atmosphere.cpp) as the native-caller
// defense — a harness / pybind / test caller building an AtmosphereTable
// directly bypasses the Vue WIND_SPEED_MAX_MPS clamp + the Pydantic
// WindProfileNode Field bounds. The isfinite() gate also rejects a NaN
// component, which a bare `abs(NaN) > max` comparison would have let pass
// (Rule #12 — NaN compares false).
inline void assert_wind_horizontal_component_mps(Scalar component_mps) {
    JIHAD_ASSERT(std::isfinite(component_mps));
    JIHAD_ASSERT(std::abs(component_mps) <= kWindHorizontalComponentMaxMps);
}

inline void assert_wind_vertical_component_mps(Scalar component_mps) {
    JIHAD_ASSERT(std::isfinite(component_mps));
    JIHAD_ASSERT(std::abs(component_mps) <= kWindVerticalComponentMaxMps);
}

// J-R7.34.PAGE17-ENVELOPE-FOLLOWUP — Rule #32 closure for the 6 Page 1.7
// aero + spin scalars (Gap B of the 2026-05-25 Page 1.7 deep inspection).
// The wire layers (Vue clamp + Pydantic Field) catch wizard input; this
// suite is the native-caller defense for pybind / test-fixture / fleet-
// script / replay-runner callers that bypass Pydantic. Replaces the
// half-checks the audit found in three places:
//   * Simulator::Simulator — `initial_spin_rate < 0.0` only (no upper)
//   * SpinStabilizationModel::SpinStabilizationModel — `body_diameter <= 0`
//     (no upper) + zero pre-condition checks on magnus + rolling_damping
//   * AerodynamicsModel::AerodynamicsModel — no checks on CA_multiplier
//     or high_mach_cone_half_angle_deg

// vehicle-aero-ca-multiplier (dimensionless) — Pydantic ge=0.1, le=10.0
constexpr Scalar kVehicleAeroCaMultiplierMin = 0.1;
constexpr Scalar kVehicleAeroCaMultiplierMax = 10.0;

// vehicle-aero-high-mach-cone-half-angle (deg) — Anderson §3.4 hypersonic
// Newtonian validity band: very-sharp slender bodies (~2°) up to blunt
// re-entry shapes (~45°)
constexpr Scalar kVehicleAeroHighMachConeHalfAngleMinDeg = 2.0;
constexpr Scalar kVehicleAeroHighMachConeHalfAngleMaxDeg = 45.0;

// vehicle-aero-spin-rate-initial (rad/s) — non-spinning baseline (0)
// through high-spin artillery (~3000 rad/s ≈ 28 600 RPM)
constexpr Scalar kVehicleAeroSpinRateInitialMinRadS = 0.0;
constexpr Scalar kVehicleAeroSpinRateInitialMaxRadS = 3000.0;

// vehicle-aero-spin-body-diameter (m) — strictly positive (zero diameter
// has no physical meaning for Magnus / Sg). Upper bound 2 m covers heavy
// spinning kick stages.
constexpr Scalar kVehicleAeroSpinBodyDiameterMinM = 0.0;  // gt, not ge
constexpr Scalar kVehicleAeroSpinBodyDiameterMaxM = 2.0;

// vehicle-aero-spin-magnus-coefficient (dimensionless) — C_Yp / C_Zp band
// 0..1, with McCoy §9.4 empirical typical 0.1-0.5 for slender shells
constexpr Scalar kVehicleAeroSpinMagnusCoefficientMin = 0.0;
constexpr Scalar kVehicleAeroSpinMagnusCoefficientMax = 1.0;

// vehicle-aero-spin-rolling-damping-coefficient (dimensionless) — C_lp
// asymmetric NEGATIVE bound: damping reduces spin rate (positive C_lp
// would grow it — physically impossible for the spin-decay ODE)
constexpr Scalar kVehicleAeroSpinRollingDampingCoefficientMin = -1.0;
constexpr Scalar kVehicleAeroSpinRollingDampingCoefficientMax = 0.0;

inline void assert_vehicle_aero_ca_multiplier(Scalar ca_multiplier) {
    JIHAD_ASSERT(std::isfinite(ca_multiplier));
    JIHAD_ASSERT(ca_multiplier >= kVehicleAeroCaMultiplierMin
                 && ca_multiplier <= kVehicleAeroCaMultiplierMax);
}

inline void assert_vehicle_aero_high_mach_cone_half_angle_deg(Scalar angle_deg) {
    JIHAD_ASSERT(std::isfinite(angle_deg));
    JIHAD_ASSERT(angle_deg >= kVehicleAeroHighMachConeHalfAngleMinDeg
                 && angle_deg <= kVehicleAeroHighMachConeHalfAngleMaxDeg);
}

inline void assert_vehicle_aero_spin_rate_initial_rad_s(Scalar spin_rate_rad_s) {
    JIHAD_ASSERT(std::isfinite(spin_rate_rad_s));
    JIHAD_ASSERT(spin_rate_rad_s >= kVehicleAeroSpinRateInitialMinRadS
                 && spin_rate_rad_s <= kVehicleAeroSpinRateInitialMaxRadS);
}

inline void assert_vehicle_aero_spin_body_diameter_m(Scalar body_diameter_m) {
    JIHAD_ASSERT(std::isfinite(body_diameter_m));
    // Strictly positive lower bound (zero diameter is degenerate for
    // Magnus / Sg formulas) — uses > not >= to match the Pydantic gt=0.0.
    JIHAD_ASSERT(body_diameter_m > kVehicleAeroSpinBodyDiameterMinM
                 && body_diameter_m <= kVehicleAeroSpinBodyDiameterMaxM);
}

inline void assert_vehicle_aero_spin_magnus_coefficient(Scalar coeff) {
    JIHAD_ASSERT(std::isfinite(coeff));
    JIHAD_ASSERT(coeff >= kVehicleAeroSpinMagnusCoefficientMin
                 && coeff <= kVehicleAeroSpinMagnusCoefficientMax);
}

inline void assert_vehicle_aero_spin_rolling_damping_coefficient(Scalar coeff) {
    JIHAD_ASSERT(std::isfinite(coeff));
    JIHAD_ASSERT(coeff >= kVehicleAeroSpinRollingDampingCoefficientMin
                 && coeff <= kVehicleAeroSpinRollingDampingCoefficientMax);
}

}  // namespace jihad::physical_envelope
