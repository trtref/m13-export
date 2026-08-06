// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/thermal_model.cpp — Implementation.
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"
#include "jihad/dynamics/thermal_model.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>
#include <stdexcept>

namespace jihad::dynamics {

namespace {

constexpr Scalar kEpsilon = 1e-12;

}  // namespace

// ---------------------------------------------------------------------------
ThermalModel::ThermalModel(std::vector<ThermalComponentSpec> components,
                           ThermalConfig config)
    : components_(std::move(components)),
      config_(config),
      conductance_(static_cast<Eigen::Index>(components_.size()),
                   static_cast<Eigen::Index>(components_.size())),
      capacity_J_K_(Eigen::VectorXd::Zero(
          static_cast<Eigen::Index>(components_.size())))
{
    if (components_.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ThermalModel requires at least one component spec."));
    }
    for (std::size_t i = 0; i < components_.size(); ++i) {
        const auto& c = components_[i];
        if (c.mass_kg <= 0.0) {
            std::ostringstream oss;
            oss << "ThermalComponentSpec[" << i << "] '" << c.name
                << "' mass_kg must be > 0 (got " << c.mass_kg << ")";
            JIHAD_THROW_OR_TRAP(std::invalid_argument(oss.str()));
        }
        if (c.specific_heat_J_kgK <= 0.0) {
            std::ostringstream oss;
            oss << "ThermalComponentSpec[" << i << "] '" << c.name
                << "' specific_heat_J_kgK must be > 0";
            JIHAD_THROW_OR_TRAP(std::invalid_argument(oss.str()));
        }
        if (c.t_min_K >= c.t_max_K) {
            std::ostringstream oss;
            oss << "ThermalComponentSpec[" << i << "] '" << c.name
                << "' t_min_K (" << c.t_min_K << ") must be < t_max_K ("
                << c.t_max_K << ")";
            JIHAD_THROW_OR_TRAP(std::invalid_argument(oss.str()));
        }
        if (c.emissivity < 0.0 || c.emissivity > 1.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "ThermalComponentSpec emissivity must be in [0, 1]."));
        }
        if (c.absorptivity_solar < 0.0 || c.absorptivity_solar > 1.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "ThermalComponentSpec absorptivity_solar must be in [0, 1]."));
        }
        capacity_J_K_(static_cast<Eigen::Index>(i)) =
            c.mass_kg * c.specific_heat_J_kgK;
    }
    // J-R7.11.14 — Rule #32 full bounded check (replaces the pre-
    // J-R7.11.14 `<= 0.0` half-check that admitted sub-mm radii
    // causing Sutton-Graves stagnation flux to explode by ~31 600×).
    // The static helper `sutton_graves_flux(...)` at the bottom of
    // this file deliberately returns 0.0 for out-of-envelope radii
    // (per-tick contract; throwing every tick would be expensive and
    // its callers handle 0 gracefully), but the constructor barrier
    // here rejects out-of-envelope config up-front so the soak model
    // can never be initialised in a regime where Sutton-Graves would
    // silently produce zero flux.
    physical_envelope::assert_vehicle_thermal_nose_radius_m(
        config_.nose_radius_m);
    state_.component_temps_K =
        Eigen::VectorXd::Constant(
            static_cast<Eigen::Index>(components_.size()),
            config_.sink_temperature_K);
    state_.aero_flux_W_m2 = Eigen::VectorXd::Zero(
        static_cast<Eigen::Index>(components_.size()));
}

// ---------------------------------------------------------------------------
void ThermalModel::add_conductance(std::size_t i, std::size_t j, Scalar k_W_K)
{
    if (initialized_) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "ThermalModel::add_conductance called after initialize()."
            " Conductance topology is locked once stepping begins."));
    }
    if (i >= components_.size() || j >= components_.size()) {
        JIHAD_THROW_OR_TRAP(std::out_of_range("conductance index out of range"));
    }
    if (i == j) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Self-conductance is meaningless (i == j)."));
    }
    if (k_W_K < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("Conductance must be ≥ 0."));
    }
    // Symmetric.
    const auto ii = static_cast<Eigen::Index>(i);
    const auto jj = static_cast<Eigen::Index>(j);
    conductance_.coeffRef(ii, jj) = k_W_K;
    conductance_.coeffRef(jj, ii) = k_W_K;
}

// ---------------------------------------------------------------------------
void ThermalModel::initialize(const Eigen::VectorXd& initial_temps_K)
{
    if (static_cast<std::size_t>(initial_temps_K.size()) !=
        components_.size()) {
        std::ostringstream oss;
        oss << "initial_temps_K size (" << initial_temps_K.size()
            << ") must equal n_components (" << components_.size() << ")";
        JIHAD_THROW_OR_TRAP(std::invalid_argument(oss.str()));
    }
    for (Eigen::Index i = 0; i < initial_temps_K.size(); ++i) {
        if (initial_temps_K(i) <= 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Initial temperatures must be > 0 K (absolute)."));
        }
    }
    state_.component_temps_K = initial_temps_K;
    state_.simulation_time_s = 0.0;
    conductance_.makeCompressed();
    initialized_ = true;
}

// ---------------------------------------------------------------------------
Scalar ThermalModel::sutton_graves_flux(Scalar density_kg_m3,
                                        Scalar airspeed_m_s,
                                        Scalar nose_radius_m)
{
    if (density_kg_m3 < 0.0 || airspeed_m_s < 0.0 || nose_radius_m <= 0.0) {
        return 0.0;
    }
    // q = K_SG * sqrt(rho / R_n) * V^3
    const Scalar K = ThermalConfig::SUTTON_GRAVES_K;
    return K * std::sqrt(density_kg_m3 / nose_radius_m)
             * airspeed_m_s * airspeed_m_s * airspeed_m_s;
}

// ---------------------------------------------------------------------------
void ThermalModel::compute_aero_fluxes(Scalar stag_flux_W_m2)
{
    state_.stagnation_flux_W_m2 = stag_flux_W_m2;
    for (std::size_t i = 0; i < components_.size(); ++i) {
        state_.aero_flux_W_m2(static_cast<Eigen::Index>(i)) =
            stag_flux_W_m2 * components_[i].aero_heat_fraction;
    }
}

// ---------------------------------------------------------------------------
const ThermalState& ThermalModel::step(const StepInputs& inputs, Scalar dt)
{
    if (!initialized_) {
        // Lazily initialize at sink temperature so callers who forget
        // initialize() still get a well-defined starting state.  This
        // matches AtmosphereModel ergonomics.
        state_.component_temps_K =
            Eigen::VectorXd::Constant(
                static_cast<Eigen::Index>(components_.size()),
                config_.sink_temperature_K);
        conductance_.makeCompressed();
        initialized_ = true;
    }
    if (dt < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ThermalModel::step dt must be ≥ 0."));
    }
    if (dt == 0.0) {
        return state_;
    }

    // 1. Aero heating (Sutton-Graves at stagnation).
    const Scalar q_stag = sutton_graves_flux(
        inputs.density_kg_m3, inputs.airspeed_m_s, config_.nose_radius_m);
    compute_aero_fluxes(q_stag);

    // 2. Solar gain (cosine of zenith, clamped to >= 0 for night side).
    const Scalar cos_zen = std::max(Scalar{0.0}, std::cos(inputs.solar_zenith_rad));
    const Scalar q_solar_flux = config_.solar_flux_W_m2 * cos_zen;

    // 3. Compute dT/dt for each component (forward Euler).
    Eigen::VectorXd dT_dt(state_.component_temps_K.size());
    const auto& T = state_.component_temps_K;
    for (std::size_t i = 0; i < components_.size(); ++i) {
        const auto idx = static_cast<Eigen::Index>(i);
        const auto& c = components_[i];

        // Aero heat absorbed = q_aero * area
        const Scalar Q_aero = state_.aero_flux_W_m2(idx) * c.exposed_area_m2;

        // Solar absorbed = alpha_solar * solar_flux_at_face * area
        const Scalar Q_solar = c.absorptivity_solar * q_solar_flux * c.exposed_area_m2;

        // Radiative loss to sink (grey-body, Stefan-Boltzmann)
        const Scalar T_i = T(idx);
        const Scalar T_sink = config_.sink_temperature_K;
        const Scalar Q_rad = c.emissivity
                           * ThermalConfig::STEFAN_BOLTZMANN
                           * c.exposed_area_m2
                           * (std::pow(T_i, 4.0) - std::pow(T_sink, 4.0));

        // Conductive coupling: sum_j K_ij * (T_i - T_j)
        Scalar Q_cond = 0.0;
        if (conductance_.nonZeros() > 0) {
            for (Eigen::SparseMatrix<Scalar>::InnerIterator it(conductance_, idx);
                 it; ++it) {
                Q_cond += it.value() * (T_i - T(it.row()));
            }
        }

        const Scalar net = Q_aero + Q_solar - Q_rad - Q_cond;
        const Scalar C_i = capacity_J_K_(idx);
        dT_dt(idx) = (C_i > kEpsilon) ? (net / C_i) : 0.0;
    }

    // 4. Forward Euler integrate.
    state_.component_temps_K += dt * dT_dt;

    // 5. Floor at 1 K to prevent unphysical negatives from numerical noise.
    for (Eigen::Index i = 0; i < state_.component_temps_K.size(); ++i) {
        if (state_.component_temps_K(i) < 1.0) {
            state_.component_temps_K(i) = 1.0;
        }
    }

    state_.simulation_time_s += dt;
    return state_;
}

// ---------------------------------------------------------------------------
ThermalCheck ThermalModel::check_envelope() const
{
    ThermalCheck check;
    check.per_component.reserve(components_.size());
    Scalar worst = 1.0;

    for (std::size_t i = 0; i < components_.size(); ++i) {
        const auto& c = components_[i];
        const Scalar T = state_.component_temps_K(static_cast<Eigen::Index>(i));
        const Scalar width = c.t_max_K - c.t_min_K;
        const Scalar margin5 = 0.05 * width;

        ThermalVerdict v = ThermalVerdict::Nominal;
        Scalar margin_ratio = 1.0;
        if (T < c.t_min_K - 0.5 * width || T > c.t_max_K + 0.5 * width) {
            v = ThermalVerdict::Catastrophic;
            margin_ratio = std::max(
                std::abs((T - c.t_min_K) / width),
                std::abs((T - c.t_max_K) / width));
        } else if (T < c.t_min_K || T > c.t_max_K) {
            v = ThermalVerdict::Exceeded;
            if (T < c.t_min_K) {
                margin_ratio = 1.0 + (c.t_min_K - T) / width;
            } else {
                margin_ratio = 1.0 + (T - c.t_max_K) / width;
            }
        } else if (T < c.t_min_K + margin5 || T > c.t_max_K - margin5) {
            v = ThermalVerdict::Warning;
            margin_ratio = 0.95;
        } else {
            v = ThermalVerdict::Nominal;
            margin_ratio = (T - c.t_min_K) / width;
        }

        check.per_component.push_back(v);
        if (v == ThermalVerdict::Exceeded ||
            v == ThermalVerdict::Catastrophic) {
            check.envelope_violated = true;
            check.violated_components.push_back(c.name);
        }
        worst = std::max(worst, margin_ratio);
    }
    check.worst_margin = worst;
    return check;
}

// ---------------------------------------------------------------------------
Scalar ThermalModel::stiffness_ratio(Scalar dt) const
{
    // For each component, the local time constant is C_i / sum_j K_ij.
    // Smallest tau / dt = stiffness; values ≪ 4 hint instability for
    // explicit Euler.
    if (dt <= 0.0) {
        return std::numeric_limits<Scalar>::infinity();
    }
    Scalar smallest_tau = std::numeric_limits<Scalar>::infinity();
    for (std::size_t i = 0; i < components_.size(); ++i) {
        const auto idx = static_cast<Eigen::Index>(i);
        Scalar k_sum = 0.0;
        if (conductance_.nonZeros() > 0) {
            for (Eigen::SparseMatrix<Scalar>::InnerIterator it(conductance_, idx);
                 it; ++it) {
                k_sum += std::abs(it.value());
            }
        }
        if (k_sum > kEpsilon) {
            const Scalar tau = capacity_J_K_(idx) / k_sum;
            smallest_tau = std::min(smallest_tau, tau);
        }
    }
    return smallest_tau / dt;
}

}  // namespace jihad::dynamics
