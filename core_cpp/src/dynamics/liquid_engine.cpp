// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/liquid_engine.cpp — R3.7.1 implementation.
// @req SR-LE-001..006
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/liquid_engine.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::dynamics {

namespace {

constexpr Scalar kEpsilon = 1.0e-12;
constexpr Scalar kSeaLevelPa = 101325.0;
constexpr Scalar kVacuumPa   = 0.0;
constexpr Scalar kG0         = 9.80665;

}  // namespace

// ---------------------------------------------------------------------------
const char* liquid_engine_mode_name(LiquidEngineMode m) noexcept
{
    switch (m) {
        case LiquidEngineMode::PressureFed: return "pressure_fed";
        case LiquidEngineMode::PumpFed:     return "pump_fed";
    }
    return "unknown";
}

const char* liquid_engine_verdict_label(LiquidEngineVerdict v) noexcept
{
    switch (v) {
        case LiquidEngineVerdict::Idle:        return "idle";
        case LiquidEngineVerdict::Nominal:     return "nominal";
        case LiquidEngineVerdict::LowThrottle: return "low_throttle";
        case LiquidEngineVerdict::Depleted:    return "depleted";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
Scalar LiquidEngine::isp_at_ambient_pressure(Scalar isp_sl_s,
                                             Scalar isp_vac_s,
                                             Scalar ambient_pa) noexcept
{
    // Linear interpolation between sea-level and vacuum.
    const Scalar p = std::clamp(ambient_pa, kVacuumPa, kSeaLevelPa);
    const Scalar t = p / kSeaLevelPa;             // 0 vacuum, 1 sea level
    return t * isp_sl_s + (1.0 - t) * isp_vac_s;
}

// ---------------------------------------------------------------------------
Scalar LiquidEngine::thrust_at_ambient(Scalar throttle,
                                       Scalar nominal_thrust_sl_N,
                                       Scalar nominal_thrust_vac_N,
                                       Scalar ambient_pa) noexcept
{
    const Scalar p = std::clamp(ambient_pa, kVacuumPa, kSeaLevelPa);
    const Scalar t = p / kSeaLevelPa;
    const Scalar nominal = t * nominal_thrust_sl_N
                         + (1.0 - t) * nominal_thrust_vac_N;
    const Scalar k = std::clamp(throttle, Scalar(0.0), Scalar(1.0));
    return k * nominal;
}

// ---------------------------------------------------------------------------
Scalar LiquidEngine::slew_throttle(Scalar actual,
                                   Scalar command,
                                   Scalar rate_per_s,
                                   Scalar dt) noexcept
{
    if (rate_per_s <= 0.0 || dt <= 0.0) return command;
    const Scalar max_step = rate_per_s * dt;
    const Scalar delta = command - actual;
    if (delta >  max_step) return actual + max_step;
    if (delta < -max_step) return actual - max_step;
    return command;
}

// ---------------------------------------------------------------------------
LiquidEngine::LiquidEngine(LiquidEngineSpec spec)
    : spec_(std::move(spec))
{
    if (spec_.nominal_thrust_sl_N <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: nominal_thrust_sl_N must be > 0"));
    }
    if (spec_.nominal_thrust_vac_N < spec_.nominal_thrust_sl_N) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: vacuum thrust must be >= sea-level thrust"));
    }
    if (spec_.isp_sl_s <= 0.0 || spec_.isp_vac_s < spec_.isp_sl_s) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: invalid Isp values"));
    }
    if (spec_.nominal_chamber_pressure_Pa <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: nominal_chamber_pressure_Pa must be > 0"));
    }
    if (spec_.min_throttle < 0.0
     || spec_.max_throttle > 1.0
     || spec_.min_throttle >= spec_.max_throttle) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: invalid min/max throttle band"));
    }
    if (spec_.throttle_rate_per_s < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: throttle_rate_per_s must be >= 0"));
    }
    if (spec_.pump_spool_tau_s < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: pump_spool_tau_s must be >= 0"));
    }
    if (spec_.throat_area_m2 <= 0.0
     || spec_.thrust_coefficient_cf <= 0.0
     || spec_.thermal_efficiency <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngineSpec: invalid throat / Cf / efficiency"));
    }
}

// ---------------------------------------------------------------------------
void LiquidEngine::load_propellant(Scalar propellant_mass_kg)
{
    if (propellant_mass_kg <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "load_propellant: mass must be > 0"));
    }
    state_ = LiquidEngineState{};
    state_.propellant_mass_kg = propellant_mass_kg;
    loaded_ = true;
}

// ---------------------------------------------------------------------------
void LiquidEngine::arm() noexcept
{
    state_.armed = true;
}

void LiquidEngine::disarm() noexcept
{
    state_.armed = false;
    state_.is_running = false;
    state_.throttle_command = 0.0;
    state_.throttle_actual = 0.0;
    state_.thrust_N = 0.0;
    state_.mass_flow_kg_s = 0.0;
    state_.chamber_pressure_Pa = 0.0;
}

// ---------------------------------------------------------------------------
const LiquidEngineState& LiquidEngine::step(const LiquidEngineInputs& inputs,
                                            Scalar dt)
{
    if (!loaded_) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "LiquidEngine::step: load_propellant() must be called first"));
    }
    if (dt <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("LiquidEngine::step: dt must be > 0"));
    }
    if (!std::isfinite(inputs.throttle_command)
     || !std::isfinite(inputs.ambient_pressure_Pa)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LiquidEngine::step: non-finite input"));
    }

    // ---- Throttle command processing -----------------------------------
    Scalar cmd = std::clamp(inputs.throttle_command,
                            Scalar(0.0), Scalar(1.0));
    if (!state_.armed || state_.propellant_mass_kg <= 0.0) {
        cmd = 0.0;
    }
    if (cmd > 0.0 && cmd < spec_.min_throttle) {
        // Below minimum throttle the engine won't sustain combustion.
        // We still allow the slewed actual to reflect the command; the
        // running gate is enforced after slewing.
    }
    if (cmd > spec_.max_throttle) cmd = spec_.max_throttle;
    state_.throttle_command = cmd;

    // Slew towards command at the configured rate.
    state_.throttle_actual = slew_throttle(state_.throttle_actual, cmd,
                                            spec_.throttle_rate_per_s, dt);

    // Pump-spool low-pass for PumpFed mode.
    if (spec_.mode == LiquidEngineMode::PumpFed && spec_.pump_spool_tau_s > 0.0) {
        const Scalar alpha = dt / (spec_.pump_spool_tau_s + dt);
        state_.pump_speed_norm += alpha * (state_.throttle_actual
                                            - state_.pump_speed_norm);
    } else {
        state_.pump_speed_norm = state_.throttle_actual;
    }

    // ---- Running gate --------------------------------------------------
    const Scalar effective = (spec_.mode == LiquidEngineMode::PumpFed)
        ? state_.pump_speed_norm
        : state_.throttle_actual;

    const bool sustaining = (effective >= spec_.min_throttle - kEpsilon);
    state_.is_running = state_.armed
                     && sustaining
                     && state_.propellant_mass_kg > 0.0;

    if (!state_.is_running) {
        state_.thrust_N = 0.0;
        state_.mass_flow_kg_s = 0.0;
        state_.chamber_pressure_Pa = 0.0;
        return state_;
    }

    // ---- Chamber pressure / thrust / mdot -----------------------------
    const Scalar p_amb = inputs.ambient_pressure_Pa;
    const Scalar isp = isp_at_ambient_pressure(spec_.isp_sl_s,
                                                spec_.isp_vac_s,
                                                p_amb);
    const Scalar F = thrust_at_ambient(effective,
                                        spec_.nominal_thrust_sl_N,
                                        spec_.nominal_thrust_vac_N,
                                        p_amb);
    state_.thrust_N = F * spec_.thermal_efficiency;
    state_.chamber_pressure_Pa = effective * spec_.nominal_chamber_pressure_Pa;
    state_.mass_flow_kg_s = (isp > 0.0)
        ? state_.thrust_N / (isp * kG0)
        : 0.0;

    // ---- Mass loss + impulse ------------------------------------------
    Scalar consumed = state_.mass_flow_kg_s * dt;
    if (consumed > state_.propellant_mass_kg) {
        // Fractional last burn: scale thrust/mdot down so we don't overdraw.
        const Scalar k = state_.propellant_mass_kg
                         / std::max(consumed, kEpsilon);
        state_.thrust_N        *= k;
        state_.mass_flow_kg_s  *= k;
        state_.chamber_pressure_Pa *= k;
        consumed = state_.propellant_mass_kg;
    }
    state_.propellant_mass_kg = std::max(Scalar(0.0),
                                          state_.propellant_mass_kg - consumed);
    state_.cumulative_impulse_Ns += state_.thrust_N * dt;
    state_.elapsed_burn_s += dt;

    if (state_.propellant_mass_kg <= 0.0) {
        state_.is_running = false;
    }

    return state_;
}

// ---------------------------------------------------------------------------
LiquidEngineVerdict LiquidEngine::verdict() const noexcept
{
    if (state_.propellant_mass_kg <= 0.0) return LiquidEngineVerdict::Depleted;
    if (!state_.armed || !state_.is_running) return LiquidEngineVerdict::Idle;
    if (state_.throttle_actual <= spec_.min_throttle + 1.0e-3) {
        return LiquidEngineVerdict::LowThrottle;
    }
    return LiquidEngineVerdict::Nominal;
}

}  // namespace jihad::dynamics
