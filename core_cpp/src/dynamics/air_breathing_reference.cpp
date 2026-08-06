// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/air_breathing_reference.cpp — ramjet/scramjet IPropulsionSource.
//
// CATEGORY: design_only
//
// IEEE 754 / hot-path audit (Rule #12 + Rule #26):
// - evaluate() pre-gates non-finite / non-positive air state + zero throttle +
//   empty fuel to zero thrust BEFORE the solver runs.
// - the physics solver (which throws on malformed inputs) is wrapped in a catch
//   so no exception crosses the RK4 boundary — a failed engine reads as zero
//   thrust (visible as no acceleration), never a crash or a NaN.
//
// @req SR-PROP-AIRBREATH-DECK-001 SR-PROP-AIRBREATH-DECK-002 SR-PROP-AIRBREATH-DECK-003

#include "jihad/dynamics/air_breathing_reference.hpp"

#include "jihad/dynamics/propulsion_envelope.hpp"

#include <cmath>
#include <exception>

namespace jihad::dynamics {

namespace {

// Shared input validity gate — true iff the air state + command are usable.
bool air_state_ok(const PropulsionInputs& in, Scalar fuel_remaining_kg) noexcept {
    return std::isfinite(in.mach) && in.mach >= 0.0 &&
           std::isfinite(in.density_kg_m3) && in.density_kg_m3 >= 0.0 &&
           std::isfinite(in.ambient_pressure_Pa) && in.ambient_pressure_Pa > 0.0 &&
           std::isfinite(in.ambient_temperature_K) && in.ambient_temperature_K > 0.0 &&
           std::isfinite(in.throttle_0_1) && in.throttle_0_1 > 0.0 &&
           fuel_remaining_kg > 0.0;
}

ThrustResult zero_thrust() noexcept {
    return ThrustResult{0.0, 0.0, 0.0, 0.0, 0.0, false};
}

}  // namespace

// ===========================================================================
// Reference-geometry spec builders (ported from the R10 baseline fixtures).
// ===========================================================================
RamjetEngineSpec reference_meteor_ramjet_spec(Scalar fuel_mass_kg,
                                              Scalar capture_area_m2) {
    RamjetEngineSpec spec;
    // Inlet — 2-shock cone (12° / 20°), design Mach 3 (Heiser & Pratt).
    spec.inlet.kind = InletKind::TwoShockCone;
    spec.inlet.capture_area_m2 = capture_area_m2;
    spec.inlet.cone_half_angle_rad = 12.0 * M_PI / 180.0;
    spec.inlet.second_cone_half_angle_rad = 20.0 * M_PI / 180.0;
    spec.inlet.design_mach = 3.0;
    // Air capture — same physical area, 95% clean, AoA/Mach off-design model.
    spec.air_capture.capture_area_m2 = capture_area_m2;
    spec.air_capture.baseline_efficiency = 0.95;
    spec.air_capture.aoa_loss_exponent = 1.0;
    spec.air_capture.aoa_critical_rad = 0.349;
    spec.air_capture.mach_design = 3.0;
    spec.air_capture.mach_loss_slope = 0.05;
    // Combustor — subsonic Rayleigh, kerosene (43 MJ/kg, FAR 0.0683).
    spec.combustor.mode = CombustorMode::Subsonic;
    spec.combustor.chamber_volume_m3 = 0.01;
    spec.combustor.chamber_area_m2 = 0.02;
    spec.combustor.fuel_heating_value_J_per_kg = 43.0e6;
    spec.combustor.far_stoichiometric = 0.0683;
    spec.combustor.baseline_efficiency = 0.95;
    // Nozzle — fixed CD, area ratio ~2.08, η_n 0.97.
    spec.nozzle.kind = NozzleKind::FixedConvDiv;
    spec.nozzle.throat_area_m2 = 0.012;
    spec.nozzle.exit_area_m2 = 0.025;
    spec.nozzle.expansion_efficiency = 0.97;
    spec.envelope = envelope_for_ramjet();
    spec.design_mach = 3.0;
    spec.design_altitude_m = 15000.0;
    spec.fuel_mass_total_kg = fuel_mass_kg;
    spec.throttle_min = 0.0;
    spec.throttle_max = 1.0;
    return spec;
}

ScramjetEngineSpec reference_x43_scramjet_spec(Scalar fuel_mass_kg,
                                               Scalar capture_area_m2) {
    ScramjetEngineSpec spec;
    // Inlet — 2-D ramp (15°), design Mach 7 (AIAA-2005-3370).
    spec.inlet.kind = InletKind::TwoDimensionalRamp;
    spec.inlet.capture_area_m2 = capture_area_m2;
    spec.inlet.ramp_angle_rad = 15.0 * M_PI / 180.0;
    spec.inlet.design_mach = 7.0;
    spec.air_capture.capture_area_m2 = capture_area_m2;
    spec.air_capture.baseline_efficiency = 0.92;
    spec.air_capture.aoa_loss_exponent = 1.5;
    spec.air_capture.aoa_critical_rad = 0.140;
    spec.air_capture.mach_design = 7.0;
    spec.air_capture.mach_loss_slope = 0.03;
    // Combustor — supersonic, hydrogen (120 MJ/kg, FAR 0.0292).
    spec.combustor.mode = CombustorMode::Supersonic;
    spec.combustor.chamber_volume_m3 = 0.008;
    spec.combustor.chamber_area_m2 = 0.04;
    spec.combustor.fuel_heating_value_J_per_kg = 120.0e6;
    spec.combustor.far_stoichiometric = 0.0292;
    spec.combustor.baseline_efficiency = 0.85;
    spec.combustor.ignition_delay_ms = 0.3;
    spec.combustor.minimum_residence_time_s = 5e-5;
    spec.nozzle.kind = NozzleKind::FixedConvDiv;
    spec.nozzle.throat_area_m2 = 0.04;
    spec.nozzle.exit_area_m2 = 0.20;
    spec.nozzle.expansion_efficiency = 0.95;
    spec.envelope = envelope_for_scramjet();
    spec.design_mach = 7.0;
    spec.design_altitude_m = 30000.0;
    spec.fuel_mass_total_kg = fuel_mass_kg;
    spec.minimum_lighting_mach = 4.5;
    spec.high_enthalpy_correction = 0.80;
    spec.throttle_min = 0.0;
    spec.throttle_max = 1.0;
    return spec;
}

// ===========================================================================
// RamjetEngineSource
// ===========================================================================
RamjetEngineSource::RamjetEngineSource(RamjetEngineSpec spec)
    : spec_(std::move(spec)) {
    state_.fuel_remaining_kg = spec_.fuel_mass_total_kg;
}

RamjetEngineInputs RamjetEngineSource::make_inputs_(
    const PropulsionInputs& in) const noexcept {
    RamjetEngineInputs ri;
    ri.mach = in.mach;
    ri.altitude_m = in.altitude_m;
    ri.alpha_rad = 0.0;  // sim does not route AoA to propulsion (envelope uses |α|)
    ri.beta_rad = 0.0;
    ri.ambient_pressure_Pa = in.ambient_pressure_Pa;
    ri.ambient_temperature_K = in.ambient_temperature_K;
    ri.ambient_density_kg_m3 = in.density_kg_m3;
    ri.throttle = in.throttle_0_1;
    return ri;
}

ThrustResult RamjetEngineSource::evaluate(const PropulsionInputs& in) const {
    if (!air_state_ok(in, state_.fuel_remaining_kg)) {
        return zero_thrust();
    }
    try {
        const RamjetEngineResult r = compute_ramjet_thrust(spec_, make_inputs_(in));
        if (!std::isfinite(r.thrust_N) || r.thrust_N <= 0.0) {
            return zero_thrust();  // out-of-envelope / flameout ⇒ no thrust
        }
        const Scalar mdot =
            std::isfinite(r.m_dot_fuel_kg_s) ? r.m_dot_fuel_kg_s : 0.0;
        const Scalar isp =
            std::isfinite(r.specific_impulse_s) ? r.specific_impulse_s : 0.0;
        return ThrustResult{r.thrust_N, r.thrust_N, 0.0, mdot, isp, true};
    } catch (const std::exception&) {
        // Rule #26 — no exception crosses the RK4 boundary; a malformed
        // condition reads as zero thrust (the missile coasts → visible miss).
        return zero_thrust();
    }
}

void RamjetEngineSource::advance(const PropulsionInputs& in) {
    const Scalar dt = std::isfinite(in.dt_s) ? in.dt_s : 0.0;
    if (dt <= 0.0 || !air_state_ok(in, state_.fuel_remaining_kg)) {
        return;
    }
    try {
        const RamjetEngineResult r = compute_ramjet_thrust(spec_, make_inputs_(in));
        state_ = step_ramjet_state(spec_, state_, r, dt);
    } catch (const std::exception&) {
        // leave fuel state untouched on a malformed tick (no burn).
    }
}

// ===========================================================================
// ScramjetEngineSource
// ===========================================================================
ScramjetEngineSource::ScramjetEngineSource(ScramjetEngineSpec spec)
    : spec_(std::move(spec)) {
    state_.fuel_remaining_kg = spec_.fuel_mass_total_kg;
}

ScramjetEngineInputs ScramjetEngineSource::make_inputs_(
    const PropulsionInputs& in) const noexcept {
    ScramjetEngineInputs si;
    si.mach = in.mach;
    si.altitude_m = in.altitude_m;
    si.alpha_rad = 0.0;
    si.beta_rad = 0.0;
    si.ambient_pressure_Pa = in.ambient_pressure_Pa;
    si.ambient_temperature_K = in.ambient_temperature_K;
    si.ambient_density_kg_m3 = in.density_kg_m3;
    si.throttle = in.throttle_0_1;
    return si;
}

ThrustResult ScramjetEngineSource::evaluate(const PropulsionInputs& in) const {
    if (!air_state_ok(in, state_.fuel_remaining_kg)) {
        return zero_thrust();
    }
    try {
        const ScramjetEngineResult r = compute_scramjet_thrust(spec_, make_inputs_(in));
        if (!std::isfinite(r.thrust_N) || r.thrust_N <= 0.0) {
            return zero_thrust();
        }
        const Scalar mdot =
            std::isfinite(r.m_dot_fuel_kg_s) ? r.m_dot_fuel_kg_s : 0.0;
        const Scalar isp =
            std::isfinite(r.specific_impulse_s) ? r.specific_impulse_s : 0.0;
        return ThrustResult{r.thrust_N, r.thrust_N, 0.0, mdot, isp, true};
    } catch (const std::exception&) {
        return zero_thrust();
    }
}

void ScramjetEngineSource::advance(const PropulsionInputs& in) {
    const Scalar dt = std::isfinite(in.dt_s) ? in.dt_s : 0.0;
    if (dt <= 0.0 || !air_state_ok(in, state_.fuel_remaining_kg)) {
        return;
    }
    try {
        const ScramjetEngineResult r = compute_scramjet_thrust(spec_, make_inputs_(in));
        state_ = step_scramjet_state(spec_, state_, r, dt);
    } catch (const std::exception&) {
        // leave fuel state untouched on a malformed tick.
    }
}

}  // namespace jihad::dynamics
