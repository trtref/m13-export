// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/hybrid_engine.cpp — R3.7.2 implementation.
// @req SR-HE-001..005
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/hybrid_engine.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::dynamics {

namespace {

constexpr Scalar kEpsilon = 1.0e-12;
constexpr Scalar kSeaLevelPa = 101325.0;
constexpr Scalar kVacuumPa   = 0.0;
constexpr Scalar kG0         = 9.80665;
constexpr Scalar kPi         = 3.14159265358979323846;

}  // namespace

// ---------------------------------------------------------------------------
const char* hybrid_engine_verdict_label(HybridEngineVerdict v) noexcept
{
    switch (v) {
        case HybridEngineVerdict::Idle:       return "idle";
        case HybridEngineVerdict::Nominal:    return "nominal";
        case HybridEngineVerdict::OffMixture: return "off_mixture";
        case HybridEngineVerdict::Depleted:   return "depleted";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
Scalar HybridEngine::regression_rate_m_s(Scalar a, Scalar n, Scalar m,
                                          Scalar G_ox_kg_m2_s,
                                          Scalar grain_length_m) noexcept
{
    if (a <= 0.0 || G_ox_kg_m2_s <= 0.0 || grain_length_m <= 0.0) {
        return 0.0;
    }
    Scalar r_dot = a * std::pow(G_ox_kg_m2_s, n);
    if (m != 0.0) r_dot *= std::pow(grain_length_m, m);
    return r_dot;
}

// ---------------------------------------------------------------------------
Scalar HybridEngine::fuel_mass_flow_kg_s(Scalar fuel_density_kg_m3,
                                          Scalar port_radius_m,
                                          Scalar grain_length_m,
                                          Scalar r_dot) noexcept
{
    if (fuel_density_kg_m3 <= 0.0
     || port_radius_m <= 0.0
     || grain_length_m <= 0.0
     || r_dot <= 0.0) {
        return 0.0;
    }
    const Scalar A_burn = 2.0 * kPi * port_radius_m * grain_length_m;
    return fuel_density_kg_m3 * A_burn * r_dot;
}

// ---------------------------------------------------------------------------
Scalar HybridEngine::isp_at_of_and_ambient(const HybridEngineSpec& spec,
                                            Scalar of_ratio,
                                            Scalar ambient_pa) noexcept
{
    // Clamp ambient pressure ratio.
    const Scalar p = std::clamp(ambient_pa, kVacuumPa, kSeaLevelPa);
    const Scalar t = p / kSeaLevelPa;          // 0 vacuum, 1 SL

    auto interp_pair = [t](Scalar isp_sl, Scalar isp_vac) {
        return t * isp_sl + (1.0 - t) * isp_vac;
    };

    const Scalar isp_lean   = interp_pair(spec.isp_sl_lean_s,   spec.isp_vac_lean_s);
    const Scalar isp_design = interp_pair(spec.isp_sl_design_s, spec.isp_vac_design_s);
    const Scalar isp_rich   = interp_pair(spec.isp_sl_rich_s,   spec.isp_vac_rich_s);

    if (of_ratio <= spec.of_lean)   return isp_lean;
    if (of_ratio >= spec.of_rich)   return isp_rich;

    if (of_ratio <= spec.of_design) {
        const Scalar f = (of_ratio - spec.of_lean)
                       / (spec.of_design - spec.of_lean);
        return isp_lean + f * (isp_design - isp_lean);
    }
    const Scalar f = (of_ratio - spec.of_design)
                   / (spec.of_rich - spec.of_design);
    return isp_design + f * (isp_rich - isp_design);
}

// ---------------------------------------------------------------------------
Scalar HybridEngine::initial_fuel_mass_kg(const HybridEngineSpec& spec) noexcept
{
    const Scalar R = spec.grain_outer_radius_m;
    const Scalar r0 = spec.initial_port_radius_m;
    if (R <= 0.0 || r0 <= 0.0 || r0 >= R) return 0.0;
    const Scalar V = kPi * spec.grain_length_m * (R * R - r0 * r0);
    return spec.fuel_density_kg_m3 * V;
}

// ---------------------------------------------------------------------------
HybridEngine::HybridEngine(HybridEngineSpec spec)
    : spec_(std::move(spec))
{
    if (spec_.fuel_density_kg_m3 <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: fuel_density_kg_m3 must be > 0"));
    }
    if (spec_.grain_outer_radius_m <= 0.0
     || spec_.grain_length_m <= 0.0
     || spec_.initial_port_radius_m <= 0.0
     || spec_.initial_port_radius_m >= spec_.grain_outer_radius_m) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: invalid grain geometry"));
    }
    if (spec_.regression_a_m_s <= 0.0
     || spec_.regression_n <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: invalid regression law"));
    }
    if (spec_.max_ox_flow_kg_s <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: max_ox_flow_kg_s must be > 0"));
    }
    if (spec_.of_lean   <= 0.0
     || spec_.of_design <= spec_.of_lean
     || spec_.of_rich   <= spec_.of_design) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: O/F table must be strictly increasing"));
    }
    if (spec_.isp_sl_lean_s   <= 0.0
     || spec_.isp_sl_design_s <= 0.0
     || spec_.isp_sl_rich_s   <= 0.0
     || spec_.isp_vac_lean_s   < spec_.isp_sl_lean_s
     || spec_.isp_vac_design_s < spec_.isp_sl_design_s
     || spec_.isp_vac_rich_s   < spec_.isp_sl_rich_s) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: invalid Isp table"));
    }
    if (spec_.of_low_factor <= 0.0
     || spec_.of_high_factor <= spec_.of_low_factor) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngineSpec: invalid OF band"));
    }
}

// ---------------------------------------------------------------------------
void HybridEngine::load_propellant(Scalar oxidizer_mass_kg)
{
    if (oxidizer_mass_kg <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "load_propellant: oxidizer_mass_kg must be > 0"));
    }
    state_ = HybridEngineState{};
    state_.port_radius_m         = spec_.initial_port_radius_m;
    state_.fuel_mass_remaining_kg = initial_fuel_mass_kg(spec_);
    state_.oxidizer_mass_remaining_kg = oxidizer_mass_kg;
    loaded_ = true;
}

// ---------------------------------------------------------------------------
void HybridEngine::arm() noexcept
{
    state_.armed = true;
}

void HybridEngine::disarm() noexcept
{
    state_.armed = false;
    state_.is_running = false;
    state_.regression_rate_m_s = 0.0;
    state_.oxidizer_flow_kg_s = 0.0;
    state_.fuel_flow_kg_s = 0.0;
    state_.of_ratio = 0.0;
    state_.isp_s = 0.0;
    state_.thrust_N = 0.0;
}

// ---------------------------------------------------------------------------
const HybridEngineState& HybridEngine::step(const HybridEngineInputs& inputs,
                                              Scalar dt)
{
    if (!loaded_) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "HybridEngine::step: load_propellant() must be called first"));
    }
    if (dt <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngine::step: dt must be > 0"));
    }
    if (!std::isfinite(inputs.oxidizer_flow_command_kg_s)
     || !std::isfinite(inputs.ambient_pressure_Pa)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("HybridEngine::step: non-finite input"));
    }

    // ---- Oxidizer command -------------------------------------------
    Scalar ox_cmd = std::max(Scalar(0.0), inputs.oxidizer_flow_command_kg_s);
    if (ox_cmd > spec_.max_ox_flow_kg_s) ox_cmd = spec_.max_ox_flow_kg_s;
    if (!state_.armed) ox_cmd = 0.0;

    // ---- Tank gating -------------------------------------------------
    if (state_.oxidizer_mass_remaining_kg <= 0.0
     || state_.fuel_mass_remaining_kg <= 0.0
     || state_.port_radius_m >= spec_.grain_outer_radius_m) {
        ox_cmd = 0.0;
    }

    state_.oxidizer_flow_kg_s = ox_cmd;

    if (ox_cmd <= 0.0) {
        state_.is_running = false;
        state_.regression_rate_m_s = 0.0;
        state_.fuel_flow_kg_s = 0.0;
        state_.of_ratio = 0.0;
        state_.isp_s = 0.0;
        state_.thrust_N = 0.0;
        state_.elapsed_burn_s += dt;
        return state_;
    }

    // ---- Regression rate --------------------------------------------
    const Scalar A_port = kPi * state_.port_radius_m * state_.port_radius_m;
    const Scalar G_ox = ox_cmd / std::max(A_port, kEpsilon);
    Scalar r_dot = regression_rate_m_s(spec_.regression_a_m_s,
                                         spec_.regression_n,
                                         spec_.regression_m,
                                         G_ox,
                                         spec_.grain_length_m);
    state_.regression_rate_m_s = r_dot;

    Scalar mdot_fuel = fuel_mass_flow_kg_s(spec_.fuel_density_kg_m3,
                                            state_.port_radius_m,
                                            spec_.grain_length_m,
                                            r_dot);

    // ---- Mixture ratio + Isp + thrust ------------------------------
    const Scalar of = (mdot_fuel > kEpsilon)
        ? ox_cmd / mdot_fuel : 0.0;
    state_.of_ratio = of;
    const Scalar isp = isp_at_of_and_ambient(spec_, of,
                                              inputs.ambient_pressure_Pa);
    state_.isp_s = isp;
    Scalar mdot_total = ox_cmd + mdot_fuel;
    Scalar thrust = mdot_total * isp * kG0;

    // ---- Mass conservation ------------------------------------------
    Scalar consumed_ox   = ox_cmd     * dt;
    Scalar consumed_fuel = mdot_fuel  * dt;

    Scalar k = 1.0;
    if (consumed_ox > state_.oxidizer_mass_remaining_kg) {
        k = std::min(k,
                     state_.oxidizer_mass_remaining_kg
                       / std::max(consumed_ox, kEpsilon));
    }
    if (consumed_fuel > state_.fuel_mass_remaining_kg) {
        k = std::min(k,
                     state_.fuel_mass_remaining_kg
                       / std::max(consumed_fuel, kEpsilon));
    }
    if (k < 1.0) {
        consumed_ox   *= k;
        consumed_fuel *= k;
        thrust        *= k;
        ox_cmd        *= k;
        mdot_fuel     *= k;
        mdot_total    *= k;
    }

    // ---- Update port radius (cylindrical regression) -----------------
    Scalar new_port = state_.port_radius_m + r_dot * dt * k;
    if (new_port > spec_.grain_outer_radius_m) {
        new_port = spec_.grain_outer_radius_m;
    }
    state_.port_radius_m = new_port;

    // ---- Commit state -----------------------------------------------
    state_.oxidizer_flow_kg_s = ox_cmd;
    state_.fuel_flow_kg_s = mdot_fuel;
    state_.thrust_N = thrust;
    state_.oxidizer_mass_remaining_kg = std::max(
        Scalar(0.0),
        state_.oxidizer_mass_remaining_kg - consumed_ox);
    state_.fuel_mass_remaining_kg = std::max(
        Scalar(0.0),
        state_.fuel_mass_remaining_kg - consumed_fuel);
    state_.cumulative_impulse_Ns += thrust * dt;
    state_.elapsed_burn_s += dt;
    state_.is_running = thrust > 0.0;
    return state_;
}

// ---------------------------------------------------------------------------
HybridEngineVerdict HybridEngine::verdict() const noexcept
{
    if (state_.fuel_mass_remaining_kg <= 0.0
     || state_.oxidizer_mass_remaining_kg <= 0.0) {
        return HybridEngineVerdict::Depleted;
    }
    if (!state_.armed || !state_.is_running) {
        return HybridEngineVerdict::Idle;
    }
    const Scalar lo = spec_.of_design * spec_.of_low_factor;
    const Scalar hi = spec_.of_design * spec_.of_high_factor;
    if (state_.of_ratio < lo || state_.of_ratio > hi) {
        return HybridEngineVerdict::OffMixture;
    }
    return HybridEngineVerdict::Nominal;
}

}  // namespace jihad::dynamics
