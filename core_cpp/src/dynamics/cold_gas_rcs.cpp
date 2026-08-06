// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/cold_gas_rcs.cpp — R3.6.5 implementation.
// @req SR-RCS-001..004
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/cold_gas_rcs.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
const char* rcs_verdict_label(RcsVerdict v) noexcept
{
    switch (v) {
        case RcsVerdict::Nominal:  return "nominal";
        case RcsVerdict::Warning:  return "warning";
        case RcsVerdict::Depleted: return "depleted";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
Scalar ColdGasRcsModel::thrust_at_pressure(Scalar nominal_thrust_N,
                                           Scalar pressure_Pa,
                                           Scalar reference_pressure_Pa) noexcept
{
    if (reference_pressure_Pa <= 0.0 || pressure_Pa <= 0.0) return 0.0;
    return nominal_thrust_N * (pressure_Pa / reference_pressure_Pa);
}

// ---------------------------------------------------------------------------
Scalar ColdGasRcsModel::mass_flow_from_thrust(Scalar thrust_N,
                                              Scalar isp_s) noexcept
{
    if (thrust_N <= 0.0 || isp_s <= 0.0) return 0.0;
    return thrust_N / (isp_s * RcsConfig::G0);
}

// ---------------------------------------------------------------------------
Scalar ColdGasRcsModel::pressure_after_blowdown(Scalar p_old_Pa,
                                                Scalar m_old_kg,
                                                Scalar m_new_kg,
                                                Scalar gamma) noexcept
{
    if (p_old_Pa <= 0.0 || m_old_kg <= 0.0) return 0.0;
    if (m_new_kg <= 0.0) return 0.0;
    if (m_new_kg >= m_old_kg) return p_old_Pa;     // no loss → no drop
    const Scalar ratio = m_new_kg / m_old_kg;
    if (gamma == 1.0) return p_old_Pa * ratio;     // isothermal closed-form
    return p_old_Pa * std::pow(ratio, gamma);
}

// ---------------------------------------------------------------------------
ColdGasRcsModel::ColdGasRcsModel(std::vector<RcsThrusterSpec> thrusters,
                                 RcsConfig config)
    : thrusters_(std::move(thrusters)),
      config_(config)
{
    if (thrusters_.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ColdGasRcsModel: at least one thruster required"));
    }
    if (config_.tank_volume_m3 <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ColdGasRcsModel: tank_volume_m3 must be > 0"));
    }
    if (config_.regulator_pressure_Pa <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ColdGasRcsModel: regulator_pressure_Pa must be > 0"));
    }
    if (config_.shutoff_pressure_Pa < 0.0
     || config_.shutoff_pressure_Pa >= config_.regulator_pressure_Pa) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ColdGasRcsModel: shutoff_pressure_Pa must lie in [0, regulator_pressure_Pa)"));
    }
    if (config_.gamma_adiabatic <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ColdGasRcsModel: gamma_adiabatic must be > 0"));
    }
    for (const auto& t : thrusters_) {
        if (t.nominal_thrust_N <= 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument("RcsThrusterSpec: nominal_thrust_N must be > 0"));
        }
        if (t.specific_impulse_s <= 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument("RcsThrusterSpec: specific_impulse_s must be > 0"));
        }
        if (t.min_pulse_width_s < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument("RcsThrusterSpec: min_pulse_width_s must be >= 0"));
        }
        if (t.direction_body.norm() < 1.0e-12) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument("RcsThrusterSpec: direction_body must be non-zero"));
        }
    }
    state_.firing_counts.assign(thrusters_.size(), 0);
    state_.last_active.assign(thrusters_.size(), false);
    // J-FAULT.2.4 — pre-allocate the fault masks at construction so the
    // per-tick step() path never allocates (Rule #26 bounded execution).
    // All zero / false = no fault (Rule #20 byte-exact baseline before
    // any injector arms).
    stuck_open_active_.assign(thrusters_.size(), false);
    stuck_open_forces_.assign(thrusters_.size(), Scalar{0});
    failed_off_mask_.assign(thrusters_.size(), false);
}

// ---------------------------------------------------------------------------
void ColdGasRcsModel::initialize(Scalar initial_propellant_mass_kg)
{
    if (initial_propellant_mass_kg <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "initialize: initial_propellant_mass_kg must be > 0"));
    }
    state_.propellant_mass_kg   = initial_propellant_mass_kg;
    state_.tank_pressure_Pa     = config_.regulator_pressure_Pa;
    state_.tank_temperature_K   = config_.tank_temperature_K;
    state_.cumulative_impulse_Ns = 0.0;
    state_.last_force_body_N.setZero();
    state_.last_moment_body_Nm.setZero();
    state_.last_thrust_total_N = 0.0;
    state_.last_mass_flow_kg_s = 0.0;
    std::fill(state_.firing_counts.begin(), state_.firing_counts.end(), 0u);
    std::fill(state_.last_active.begin(), state_.last_active.end(), false);
    initialized_ = true;
}

// ---------------------------------------------------------------------------
const RcsState& ColdGasRcsModel::step(const std::vector<bool>& command,
                                      Scalar dt)
{
    if (!initialized_) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("ColdGasRcsModel: initialize() must be called"));
    }
    if (dt <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("step: dt must be > 0"));
    }
    if (command.size() != thrusters_.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("step: command size mismatch"));
    }

    Eigen::Matrix<Scalar, 3, 1> F_total = Eigen::Matrix<Scalar, 3, 1>::Zero();
    Eigen::Matrix<Scalar, 3, 1> M_total = Eigen::Matrix<Scalar, 3, 1>::Zero();
    Scalar total_thrust_N = 0.0;
    Scalar total_mdot_kg_s = 0.0;

    const bool tank_empty =
        (state_.propellant_mass_kg <= 0.0)
        || (state_.tank_pressure_Pa < config_.shutoff_pressure_Pa);

    for (std::size_t i = 0; i < thrusters_.size(); ++i) {
        const auto& t = thrusters_[i];
        // J-FAULT.2.4 — apply per-thruster fault masks BEFORE the
        // tank-availability + min-pulse-width checks so the fault state
        // is the operator's overriding intent. Order:
        //   1. failed_off_mask_ (B.7) — wins absolutely. If failed off,
        //      the thruster is dead regardless of command, regardless of
        //      stuck_open. Setting both is a no-op state contradictionally
        //      handled by failed_off taking precedence (matches the real
        //      hardware case: a blown driver is dead even if the valve is
        //      stuck open mechanically; no propellant reaches the chamber).
        //   2. stuck_open_active_ (B.6) — overrides the command boolean
        //      AND the per-tick thrust force (uses the operator-supplied
        //      stuck_open_forces_[i] not the regulator curve, since the
        //      fault signature is the failed-valve hardware behaviour).
        //      Tank still depletes at the corresponding mass-flow rate.
        const bool failed = failed_off_mask_[i];
        const bool stuck  = stuck_open_active_[i];
        bool active = false;
        Scalar effective_force_N{};
        if (failed) {
            active = false;
            effective_force_N = Scalar{0};
        } else if (stuck) {
            active = true;
            effective_force_N = stuck_open_forces_[i];
        } else {
            active = command[i];
            // Normal path: regulator-curve thrust (computed below if active).
            effective_force_N = Scalar{0};  // set in active branch
        }
        if (active && dt < t.min_pulse_width_s) {
            // Pulse too short to ignite; suppress. UNLESS stuck open —
            // a stuck valve doesn't honour pulse-width constraints, it
            // bleeds continuously. The failed_off branch already set
            // active=false above so no need to re-check here.
            if (!stuck) {
                active = false;
            }
        }
        if (active && tank_empty) {
            // Tank empty — even a stuck valve can't produce thrust without
            // propellant. This matches physical reality + keeps the
            // depleted-tank invariant honest.
            active = false;
        }
        state_.last_active[i] = active;
        if (!active) continue;

        const Scalar F = stuck
            ? effective_force_N
            : thrust_at_pressure(t.nominal_thrust_N,
                                 state_.tank_pressure_Pa,
                                 config_.regulator_pressure_Pa);
        const Scalar mdot = mass_flow_from_thrust(F, t.specific_impulse_s);
        const auto dir = t.direction_body.normalized();
        Eigen::Matrix<Scalar, 3, 1> F_vec = F * dir;
        F_total += F_vec;
        M_total += t.position_body.cross(F_vec);
        total_thrust_N += F;
        total_mdot_kg_s += mdot;
        state_.firing_counts[i] += 1;
    }

    // Apply mass loss + pressure drop for the active thrusters.
    if (total_mdot_kg_s > 0.0 && state_.propellant_mass_kg > 0.0) {
        const Scalar m_old = state_.propellant_mass_kg;
        Scalar m_new = m_old - total_mdot_kg_s * dt;
        if (m_new < 0.0) m_new = 0.0;
        state_.propellant_mass_kg = m_new;
        state_.tank_pressure_Pa = pressure_after_blowdown(
            state_.tank_pressure_Pa,
            m_old, m_new, config_.gamma_adiabatic);
    }

    // Cumulative impulse (||F|| · dt is a useful diagnostic for budgeting).
    state_.cumulative_impulse_Ns += total_thrust_N * dt;
    state_.last_force_body_N      = F_total;
    state_.last_moment_body_Nm    = M_total;
    state_.last_thrust_total_N    = total_thrust_N;
    state_.last_mass_flow_kg_s    = total_mdot_kg_s;
    return state_;
}

// ---------------------------------------------------------------------------
RcsVerdict ColdGasRcsModel::pressure_verdict() const noexcept
{
    if (!initialized_) return RcsVerdict::Depleted;
    if (state_.tank_pressure_Pa < config_.shutoff_pressure_Pa) {
        return RcsVerdict::Depleted;
    }
    const Scalar warn_threshold = 0.8 * config_.regulator_pressure_Pa;
    if (state_.tank_pressure_Pa < warn_threshold) {
        return RcsVerdict::Warning;
    }
    return RcsVerdict::Nominal;
}

// ---------------------------------------------------------------------------
// J-FAULT.2.4 — RCS fault state primitives (mirror ActuatorModel::jam_fin /
// release_fin pattern from R4.4.3). Each helper is bounds-checked but
// noexcept: out-of-range idx is silently a no-op (the injector path is the
// legitimate caller, the Pydantic boundary validates upstream — Rule #13
// fail-loud at the Python edge, defensive silent here).
// ---------------------------------------------------------------------------
namespace {
inline bool rcs_idx_in_range(int idx, std::size_t n) noexcept
{
    return idx >= 0 && static_cast<std::size_t>(idx) < n;
}
}  // namespace

void ColdGasRcsModel::stick_open(int idx, Scalar force_N) noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return;
    // Clamp negative force_N to 0 — a negative thrust would be nonsensical
    // physically (the gas leaves the nozzle one way) and would propagate
    // into the F_total/M_total accumulators as a thrust in the OPPOSITE
    // direction (since the model multiplies by the direction unit vector).
    // The Pydantic boundary already gates force_N > 0, so this is defensive.
    const Scalar clamped = (force_N > Scalar{0}) ? force_N : Scalar{0};
    stuck_open_active_[static_cast<std::size_t>(idx)] = true;
    stuck_open_forces_[static_cast<std::size_t>(idx)] = clamped;
}

void ColdGasRcsModel::release_stuck_open(int idx) noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return;
    stuck_open_active_[static_cast<std::size_t>(idx)] = false;
    stuck_open_forces_[static_cast<std::size_t>(idx)] = Scalar{0};
}

bool ColdGasRcsModel::is_stuck_open(int idx) const noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return false;
    return stuck_open_active_[static_cast<std::size_t>(idx)];
}

Scalar ColdGasRcsModel::stuck_open_force_N(int idx) const noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return Scalar{0};
    return stuck_open_forces_[static_cast<std::size_t>(idx)];
}

void ColdGasRcsModel::set_failed_off(int idx, bool on) noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return;
    failed_off_mask_[static_cast<std::size_t>(idx)] = on;
}

void ColdGasRcsModel::clear_failed_off(int idx) noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return;
    failed_off_mask_[static_cast<std::size_t>(idx)] = false;
}

bool ColdGasRcsModel::is_failed_off(int idx) const noexcept
{
    if (!rcs_idx_in_range(idx, thrusters_.size())) return false;
    return failed_off_mask_[static_cast<std::size_t>(idx)];
}

void ColdGasRcsModel::reset_fault_state() noexcept
{
    std::fill(stuck_open_active_.begin(), stuck_open_active_.end(), false);
    std::fill(stuck_open_forces_.begin(), stuck_open_forces_.end(), Scalar{0});
    std::fill(failed_off_mask_.begin(), failed_off_mask_.end(), false);
}

}  // namespace jihad::dynamics
