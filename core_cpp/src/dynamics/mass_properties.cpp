/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/mass_properties.cpp — Implementation of mass / CG / inertia.
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"
#include "jihad/common/temporal.hpp"
#include "jihad/dynamics/fin_loss.hpp"  // J-FAULT.2.3 — optional permanent fin-loss physics
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/piecewise_linear_integral.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <Eigen/Cholesky>
#include <Eigen/Eigenvalues>

namespace jihad::dynamics {

// ===========================================================================
// Helpers
// ===========================================================================
namespace {

// Trapezoidal integration, mirrors numpy.trapezoid op-order.
Scalar trap_integral(const std::vector<Scalar>& xs,
                     const std::vector<Scalar>& ys) {
    if (xs.size() < 2 || ys.size() != xs.size()) return 0.0;
    Scalar sum = 0.0;
    for (std::size_t i = 1; i < xs.size(); ++i) {
        sum += 0.5 * (ys[i - 1] + ys[i]) * (xs[i] - xs[i - 1]);
    }
    return sum;
}

// Linear interpolation matching scipy.interp1d(kind='linear',
// bounds_error=False, fill_value=(fill_below, fill_above)).
Scalar interp_linear(const std::vector<Scalar>& xs,
                     const std::vector<Scalar>& ys, Scalar x,
                     Scalar fill_below, Scalar fill_above) {
    if (xs.empty() || ys.size() != xs.size()) return 0.0;
    if (x < xs.front()) return fill_below;
    if (x > xs.back()) return fill_above;
    if (xs.size() == 1) return ys.front();

    auto it = std::upper_bound(xs.begin(), xs.end(), x);
    const std::size_t i_upper = static_cast<std::size_t>(it - xs.begin());
    if (i_upper == 0) return ys.front();
    if (i_upper >= xs.size()) return ys.back();
    const std::size_t i_lower = i_upper - 1;

    const Scalar x0 = xs[i_lower];
    const Scalar x1 = xs[i_upper];
    const Scalar y0 = ys[i_lower];
    const Scalar y1 = ys[i_upper];
    const Scalar dx = x1 - x0;
    if (dx == 0.0) return y0;
    const Scalar t = (x - x0) / dx;
    return y0 + t * (y1 - y0);
}

}  // namespace

// ===========================================================================
// MassThrustCurve
// ===========================================================================
MassThrustCurve::MassThrustCurve(std::vector<Scalar> time_points,
                                 std::vector<Scalar> thrust_values,
                                 std::optional<std::vector<Scalar>> mass_flow_values,
                                 std::optional<Scalar> propellant_mass)
    : time_points_(std::move(time_points)),
      thrust_values_(std::move(thrust_values)),
      propellant_mass_override_(propellant_mass) {
    if (time_points_.size() != thrust_values_.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassThrustCurve: time_points and thrust_values must match in length."));
    }
    if (time_points_.size() < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassThrustCurve: need at least 2 points to define a curve."));
    }
    for (std::size_t i = 0; i < time_points_.size(); ++i) {
        if (!std::isfinite(time_points_[i]) ||
            !std::isfinite(thrust_values_[i]) || thrust_values_[i] < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassThrustCurve: time/thrust values must be finite and "
                "thrust must be non-negative."));
        }
    }
    for (std::size_t i = 1; i < time_points_.size(); ++i) {
        if (time_points_[i] <= time_points_[i - 1]) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassThrustCurve: time_points must be strictly increasing."));
        }
    }
    if (propellant_mass_override_.has_value() &&
        (!std::isfinite(*propellant_mass_override_) ||
         *propellant_mass_override_ <= 0.0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassThrustCurve: propellant_mass override must be finite and positive."));
    }

    if (mass_flow_values.has_value()) {
        if (mass_flow_values->size() != time_points_.size()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassThrustCurve: mass_flow_values must match time_points length."));
        }
        for (auto v : *mass_flow_values) {
            if (!std::isfinite(v) || v < 0.0) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "MassThrustCurve: mass_flow_values must be finite and non-negative."));
            }
        }
        mass_flow_values_ = std::move(*mass_flow_values);
        has_mass_flow_ = true;
        total_propellant_from_mdot_ = trap_integral(time_points_, mass_flow_values_);

        // Cumulative mass consumed using sequential trapezoid (per-segment).
        cumulative_mass_consumed_.assign(time_points_.size(), 0.0);
        for (std::size_t i = 1; i < time_points_.size(); ++i) {
            const Scalar dt = time_points_[i] - time_points_[i - 1];
            const Scalar avg_mdot =
                0.5 * (mass_flow_values_[i - 1] + mass_flow_values_[i]);
            cumulative_mass_consumed_[i] =
                cumulative_mass_consumed_[i - 1] + avg_mdot * dt;
        }
    }

    total_impulse_ = trap_integral(time_points_, thrust_values_);
    if (!has_mass_flow_ && total_impulse_ <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassThrustCurve: total_impulse must be positive when mass_flow is absent."));
    }

    cumulative_impulse_.assign(time_points_.size(), 0.0);
    for (std::size_t i = 1; i < time_points_.size(); ++i) {
        const Scalar dt = time_points_[i] - time_points_[i - 1];
        const Scalar avg_thrust =
            0.5 * (thrust_values_[i - 1] + thrust_values_[i]);
        cumulative_impulse_[i] = cumulative_impulse_[i - 1] + avg_thrust * dt;
    }
}

Scalar MassThrustCurve::get_thrust(Scalar t) const {
    return interp_linear(time_points_, thrust_values_, t, 0.0, 0.0);
}

Scalar MassThrustCurve::get_mass_flow(Scalar t) const {
    if (!has_mass_flow_) return 0.0;
    if (t < time_points_.front() || t >= time_points_.back()) return 0.0;
    return interp_linear(time_points_, mass_flow_values_, t, 0.0, 0.0);
}

Scalar MassThrustCurve::get_propellant_fraction_consumed(Scalar t) const {
    if (!std::isfinite(t)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassThrustCurve::get_propellant_fraction_consumed: t must be finite."));
    }
    if (t <= 0.0) return 0.0;
    if (t >= time_points_.back()) return 1.0;

    if (has_mass_flow_ && total_propellant_from_mdot_ > 0.0) {
        const Scalar cumul = detail::piecewise_linear_prefix_integral(
            time_points_, mass_flow_values_, cumulative_mass_consumed_, t);
        const Scalar total =
            propellant_mass_override_.has_value() && *propellant_mass_override_ > 0.0
                ? *propellant_mass_override_
                : total_propellant_from_mdot_;
        const Scalar f = cumul / total;
        return std::min(1.0, f);
    }

    const Scalar cumul = detail::piecewise_linear_prefix_integral(
        time_points_, thrust_values_, cumulative_impulse_, t);
    return total_impulse_ > 0.0 ? (cumul / total_impulse_) : 0.0;
}

Scalar MassThrustCurve::get_propellant_consumption_rate(Scalar t) const {
    if (t <= 0.0 || t >= time_points_.back()) return 0.0;

    if (has_mass_flow_) {
        const Scalar mdot = get_mass_flow(t);
        const Scalar total =
            propellant_mass_override_.has_value() && *propellant_mass_override_ > 0.0
                ? *propellant_mass_override_
                : total_propellant_from_mdot_;
        if (total > 0.0) return mdot / total;
    }

    if (total_impulse_ <= 0.0) return 0.0;
    const Scalar thrust = get_thrust(t);
    return thrust / total_impulse_;
}

Scalar MassThrustCurve::get_burnout_time() const {
    if (thrust_values_.empty()) return 0.0;
    Scalar max_thrust = 0.0;
    for (auto v : thrust_values_) {
        if (v > max_thrust) max_thrust = v;
    }
    const Scalar threshold = 0.1 * max_thrust;
    std::size_t last_idx = 0;
    bool any = false;
    for (std::size_t i = 0; i < thrust_values_.size(); ++i) {
        if (thrust_values_[i] > threshold) {
            last_idx = i;
            any = true;
        }
    }
    return any ? time_points_[last_idx] : time_points_.back();
}

// ===========================================================================
// StageProperties
// ===========================================================================
StageProperties::StageProperties(StagePropertiesConfig cfg)
    : cfg_(std::move(cfg)), burn_time_(cfg_.burn_time) {
    // Validate
    if (cfg_.mass_dry <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("StageProperties: mass_dry must be positive."));
    }
    if (cfg_.mass_propellant < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: mass_propellant must be non-negative."));
    }
    if (!cfg_.has_motor && cfg_.mass_propellant > 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: cannot have propellant without a motor."));
    }
    if (cfg_.has_motor && cfg_.mass_propellant > 0.0 && cfg_.burn_time <= 0.0 &&
        !cfg_.thrust_curve) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: burn_time must be positive when motor has propellant."));
    }
    if (cfg_.Ixx_full <= 0.0 || cfg_.Iyy_full <= 0.0 || cfg_.Izz_full <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: full diagonal inertia must be positive."));
    }
    if (cfg_.Ixx_empty <= 0.0 || cfg_.Iyy_empty <= 0.0 || cfg_.Izz_empty <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: empty diagonal inertia must be positive."));
    }
    if (cfg_.xcg_full < 0.0 || cfg_.xcg_empty < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: xcg_full / xcg_empty must be non-negative."));
    }
    if (cfg_.inertia_gamma <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: inertia_gamma must be positive."));
    }
    if (cfg_.thrust_curve) {
        burn_time_ = cfg_.thrust_curve->get_burn_time();
    }
    const auto& gnc_logic = cfg_.gnc_separation_logic;
    if (cfg_.separation_trigger != SeparationTrigger::Burnout &&
        cfg_.separation_trigger != SeparationTrigger::Manual) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: time/altitude/velocity separation triggers "
            "are retired; compile an authored GNC separation policy."));
    }
    const bool disabled_logic_carries_payload =
        gnc_logic.minimum_stage_elapsed_s != 0.0 ||
        gnc_logic.dynamic_pressure_enabled ||
        gnc_logic.dynamic_pressure_below_pa != 0.0 ||
        gnc_logic.elapsed_time_enabled ||
        gnc_logic.elapsed_time_at_least_s != 0.0 ||
        gnc_logic.vertical_velocity_enabled ||
        gnc_logic.vertical_velocity_below_m_s != 0.0 ||
        gnc_logic.burnout_enabled ||
        gnc_logic.stop_control_to_belt_s != 0.0 ||
        gnc_logic.belt_to_push_s != 0.0 ||
        gnc_logic.push_to_separation_s != 0.0;
    if (!gnc_logic.enabled && disabled_logic_carries_payload) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: disabled GNC separation logic must not carry "
            "ignored conditions or sequence values."));
    }
    if (gnc_logic.enabled &&
        cfg_.separation_trigger == SeparationTrigger::Manual) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StageProperties: Manual separation cannot carry automatic GNC "
            "separation logic."));
    }
    if (gnc_logic.enabled) {
        const bool has_condition = gnc_logic.dynamic_pressure_enabled ||
                                   gnc_logic.elapsed_time_enabled ||
                                   gnc_logic.vertical_velocity_enabled ||
                                   gnc_logic.burnout_enabled;
        const bool sequence_valid =
            std::isfinite(gnc_logic.stop_control_to_belt_s) &&
            gnc_logic.stop_control_to_belt_s >= 0.0 &&
            std::isfinite(gnc_logic.belt_to_push_s) &&
            gnc_logic.belt_to_push_s >= 0.0 &&
            std::isfinite(gnc_logic.push_to_separation_s) &&
            gnc_logic.push_to_separation_s >= 0.0;
        const Scalar sequence_total = gnc_logic.stop_control_to_belt_s +
                                      gnc_logic.belt_to_push_s +
                                      gnc_logic.push_to_separation_s;
        if (!has_condition ||
            !std::isfinite(gnc_logic.minimum_stage_elapsed_s) ||
            gnc_logic.minimum_stage_elapsed_s < 0.0 ||
            (gnc_logic.dynamic_pressure_enabled &&
             (!std::isfinite(gnc_logic.dynamic_pressure_below_pa) ||
              gnc_logic.dynamic_pressure_below_pa < 0.0)) ||
            (gnc_logic.elapsed_time_enabled &&
             (!std::isfinite(gnc_logic.elapsed_time_at_least_s) ||
              gnc_logic.elapsed_time_at_least_s <= 0.0)) ||
            (gnc_logic.vertical_velocity_enabled &&
             !std::isfinite(gnc_logic.vertical_velocity_below_m_s)) ||
            !sequence_valid || !std::isfinite(sequence_total) ||
            sequence_total > 60.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "StageProperties: invalid GNC separation logic."));
        }
    }

    compute_cholesky();
}

void StageProperties::compute_cholesky() {
    Matrix3 I_full;
    I_full << cfg_.Ixx_full, cfg_.Ixy_full, cfg_.Ixz_full,
              cfg_.Ixy_full, cfg_.Iyy_full, cfg_.Iyz_full,
              cfg_.Ixz_full, cfg_.Iyz_full, cfg_.Izz_full;
    Matrix3 I_empty;
    I_empty << cfg_.Ixx_empty, cfg_.Ixy_empty, cfg_.Ixz_empty,
               cfg_.Ixy_empty, cfg_.Iyy_empty, cfg_.Iyz_empty,
               cfg_.Ixz_empty, cfg_.Iyz_empty, cfg_.Izz_empty;

    const Matrix3 I_full_sym = 0.5 * (I_full + I_full.transpose());
    const Matrix3 I_empty_sym = 0.5 * (I_empty + I_empty.transpose());

    Eigen::LLT<Matrix3> llt_full(I_full_sym);
    Eigen::LLT<Matrix3> llt_empty(I_empty_sym);

    if (llt_full.info() == Eigen::Success && llt_empty.info() == Eigen::Success) {
        chol_full_ = llt_full.matrixL();
        chol_empty_ = llt_empty.matrixL();
        chol_valid_ = true;
    } else {
        chol_valid_ = false;
    }
}

std::optional<Matrix3> StageProperties::inertia_from_cholesky(Scalar fraction) const {
    if (!chol_valid_) return std::nullopt;
    const Matrix3 L = (1.0 - fraction) * chol_full_ + fraction * chol_empty_;
    return Matrix3(L * L.transpose());
}

Scalar StageProperties::get_propellant_fraction_consumed(Scalar local_t) const {
    if (local_t <= 0.0) return 0.0;
    if (cfg_.thrust_curve) {
        return cfg_.thrust_curve->get_propellant_fraction_consumed(local_t);
    }
    if (burn_time_ <= 0.0) return 0.0;
    return std::min(1.0, local_t / burn_time_);
}

Scalar StageProperties::get_propellant_consumption_rate(Scalar local_t) const {
    if (local_t <= 0.0) return 0.0;
    if (cfg_.thrust_curve) {
        return cfg_.thrust_curve->get_propellant_consumption_rate(local_t);
    }
    if (burn_time_ <= 0.0 || local_t >= burn_time_) return 0.0;
    return 1.0 / burn_time_;
}

Scalar StageProperties::get_burnout_time() const {
    if (cfg_.thrust_curve) return cfg_.thrust_curve->get_burnout_time();
    return burn_time_;
}

// ===========================================================================
// MassPropertiesModel
// ===========================================================================
MassPropertiesModel::MassPropertiesModel(MassPropertiesConfig config)
    : inertia_spd_tol_(config.inertia_spd_tol),
      stage_mass_semantics_(config.stage_mass_semantics) {
    if (config.stages.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassPropertiesModel: at least one stage is required."));
    }
    if (stage_mass_semantics_ == StageMassSemantics::ConfigurationSnapshots) {
        if (config.stages.size() < 2U) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassPropertiesModel: ConfigurationSnapshots requires at "
                "least two records."));
        }
        for (std::size_t i = 0; i + 1U < config.stages.size(); ++i) {
            const auto& current = config.stages[i];
            const auto& next = config.stages[i + 1U];
            const Scalar current_empty_mass = current.mass_dry;
            const Scalar next_full_mass =
                next.mass_dry + next.mass_propellant + next.mass_insulation;
            const Scalar tolerance =
                1e-12 * std::max<Scalar>(1.0, next_full_mass);
            if (current_empty_mass + tolerance < next_full_mass) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "MassPropertiesModel: configuration snapshot order "
                    "would increase mass at separation."));
            }
        }
    }
    // Rule #32 — physical envelope (Page 1.2 per-stage axial length).
    //
    // ``axial_length_m == 0`` is the documented "not authored" sentinel
    // (header line 212 + ``remaining_authored_axial_length_m`` returns
    // nullopt when any stage's length is non-positive). Every other
    // value — including NaN, +Inf, negative, and out-of-envelope
    // positives — flows into ``assert_vehicle_stage_axial_length_m``
    // and either passes (in-band) or throws (Rule #13 fail-loud).
    //
    // Gate is ``== 0.0`` (NOT ``> 0.0``) on purpose: ``NaN > 0.0``
    // evaluates to ``false`` in IEEE 754, so a ``> 0`` gate would let
    // NaN pollute downstream state silently — exactly the Rule #12
    // anti-pattern the rule was founded to prevent. ``NaN == 0.0`` is
    // also ``false``, so NaN flows through to the assertion's
    // ``isfinite`` guard instead. Same for ±Inf and negative finites.
    //
    // Defense-in-depth: the pybind binding (jihad_py_module.cpp:1165-
    // 1168) asserts at the wire boundary; this ctor catches every
    // native caller (fleet_runner, ctest tests, future scripts) that
    // bypasses pybind entirely.
    //
    // @req SR-DSN-MULTISTAGE-LENGTH-001 Rule #32 + Rule #16 + Rule #12
    for (const auto& s : config.stages) {
        if (s.axial_length_m == 0.0) continue;  // not-authored sentinel
        physical_envelope::assert_vehicle_stage_axial_length_m(
            s.axial_length_m);
    }
    stages_.reserve(config.stages.size());
    for (auto& s : config.stages) {
        stages_.emplace_back(std::move(s));
    }
    stage_start_times_.assign(stages_.size(), 0.0);
    gnc_separation_latch_times_.assign(stages_.size(), -1.0);
    for (int i = 0; i < num_stages(); ++i) {
        if (!is_parallel_stage(i)) continue;
        has_parallel_stages_ = true;
        if (stage_mass_semantics_ ==
            StageMassSemantics::ConfigurationSnapshots) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassPropertiesModel: Parallel records require "
                "ComponentStack mass semantics."));
        }
        if (i == 0 || parallel_owner_index(i) < 0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassPropertiesModel: a Parallel strap-on must follow a "
                "non-parallel core record."));
        }
        const auto& strap = stages_[i];
        const auto& strap_cfg = strap.config();
        const int owner_idx = parallel_owner_index(i);
        const auto& owner = stages_[owner_idx];
        if (!strap_cfg.has_motor || strap_cfg.mass_propellant <= 0.0 ||
            strap.burn_time() <= 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "MassPropertiesModel: a Parallel strap-on must be a "
                "powered stage with positive propellant and burn time."));
        }
        if (strap_cfg.separation_trigger == SeparationTrigger::Burnout &&
            owner.config().has_motor && owner.burn_time() > 0.0) {
            const Scalar strap_event_t = strap.burn_time();
            const Scalar tolerance =
                1e-12 * std::max<Scalar>(1.0, owner.burn_time());
            if (strap_event_t > owner.burn_time() + tolerance) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "MassPropertiesModel: a Parallel strap-on cannot "
                    "separate after its owning core burns out."));
            }
        }
    }
    total_mass_initial_ = 0.0;
    const int initial_end =
        stage_mass_semantics_ == StageMassSemantics::ConfigurationSnapshots
            ? 1
            : num_stages();
    for (int i = 0; i < initial_end; ++i) {
        const auto& cfg = stages_[static_cast<std::size_t>(i)].config();
        total_mass_initial_ +=
            cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
    }
    // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Initialise the per-
    // stage fairing-fired flags. Sized once at ctor time; matches
    // ``num_stages()`` for the lifetime of the model.
    fairing_fired_.assign(stages_.size(), false);
}

bool MassPropertiesModel::is_parallel_stage(int stage_idx) const noexcept {
    return stage_idx >= 0 && stage_idx < num_stages() &&
           stages_[static_cast<std::size_t>(stage_idx)]
                   .config()
                   .separation_mode == SeparationMode::Parallel;
}

int MassPropertiesModel::parallel_owner_index(int stage_idx) const noexcept {
    if (!is_parallel_stage(stage_idx)) return -1;
    for (int i = stage_idx - 1; i >= 0; --i) {
        if (!is_parallel_stage(i)) return i;
    }
    return -1;
}

int MassPropertiesModel::next_sequential_stage_index(
    int stage_idx) const noexcept {
    for (int i = stage_idx + 1; i < num_stages(); ++i) {
        if (!is_parallel_stage(i)) return i;
    }
    return -1;
}

bool MassPropertiesModel::stage_is_attached(int stage_idx) const noexcept {
    if (stage_idx < current_stage_idx_ || stage_idx >= num_stages()) {
        return false;
    }
    if (!is_parallel_stage(stage_idx)) return true;
    const int owner = parallel_owner_index(stage_idx);
    return owner >= current_stage_idx_ &&
           !fairing_fired_[static_cast<std::size_t>(stage_idx)];
}

bool MassPropertiesModel::stage_is_in_active_group(
    int stage_idx) const noexcept {
    if (stage_idx == current_stage_idx_) return true;
    return is_parallel_stage(stage_idx) &&
           parallel_owner_index(stage_idx) == current_stage_idx_ &&
           !fairing_fired_[static_cast<std::size_t>(stage_idx)];
}

Scalar MassPropertiesModel::stage_local_time(int stage_idx, Scalar t) const
    noexcept {
    const int clock_owner =
        is_parallel_stage(stage_idx) ? parallel_owner_index(stage_idx)
                                     : stage_idx;
    if (clock_owner < 0 || clock_owner >= num_stages()) return t;
    return t - stage_start_times_[static_cast<std::size_t>(clock_owner)];
}

Scalar MassPropertiesModel::stage_cg_in_active_frame(
    int stage_idx, Scalar local_cg) const noexcept {
    int target_origin =
        is_parallel_stage(stage_idx) ? parallel_owner_index(stage_idx)
                                     : stage_idx;
    if (target_origin < current_stage_idx_) return local_cg;
    Scalar origin_offset = 0.0;
    for (int i = current_stage_idx_; i < target_origin; ++i) {
        if (is_parallel_stage(i)) continue;
        const Scalar length =
            stages_[static_cast<std::size_t>(i)].config().axial_length_m;
        if (!(length > 0.0) || !std::isfinite(length)) return local_cg;
        origin_offset += length;
    }
    return origin_offset + local_cg;
}

void MassPropertiesModel::set_active_group_start_time(int stage_idx,
                                                       Scalar t) noexcept {
    if (stage_idx < 0 || stage_idx >= num_stages()) return;
    stage_start_times_[static_cast<std::size_t>(stage_idx)] = t;
    for (int i = stage_idx + 1;
         i < num_stages() && is_parallel_stage(i); ++i) {
        stage_start_times_[static_cast<std::size_t>(i)] = t;
    }
}

Scalar MassPropertiesModel::equivalent_active_group_time_from_mass(
    Scalar current_mass) const {
    const Scalar group_start =
        stage_start_times_[static_cast<std::size_t>(current_stage_idx_)];
    Scalar group_end = group_start;
    for (int i = current_stage_idx_;
         i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_in_active_group(i)) continue;
        group_end = std::max(group_end, group_start + stages_[i].burn_time());
    }
    if (!(group_end > group_start)) return group_start;

    // Rule #26/#20 — fixed-cost, allocation-free inversion of the monotone
    // aggregate mass schedule.  Parallel bodies retain their independent
    // burn curves; only the live integrated total mass is inverted.  Forty-
    // eight bisections are deterministic and resolve far below Scalar ULP at
    // all supported burn durations.
    Scalar lower = group_start;
    Scalar upper = group_end;
    const Scalar mass_at_start = get_mass(lower);
    const Scalar mass_at_end = get_mass(upper);
    const Scalar target =
        std::max(mass_at_end, std::min(current_mass, mass_at_start));
    for (int iteration = 0; iteration < 48; ++iteration) {
        const Scalar midpoint = 0.5 * (lower + upper);
        if (get_mass(midpoint) > target) {
            lower = midpoint;
        } else {
            upper = midpoint;
        }
    }
    return 0.5 * (lower + upper);
}

Matrix3 MassPropertiesModel::parallel_axis_theorem(const Matrix3& I_cm,
                                                    Scalar mass,
                                                    const Vector3& offset) {
    const Scalar d2 = offset.squaredNorm();
    const Matrix3 I3 = Matrix3::Identity();
    const Matrix3 d_outer = offset * offset.transpose();
    return I_cm + mass * (d2 * I3 - d_outer);
}

Matrix3 MassPropertiesModel::validate_positive_definite(const Matrix3& I) const {
    Matrix3 I_sym = 0.5 * (I + I.transpose());
    Eigen::LLT<Matrix3> llt(I_sym);
    if (llt.info() == Eigen::Success) return I_sym;

    // Smooth eigenvalue clamp matching Python's smoothmax.
    Eigen::SelfAdjointEigenSolver<Matrix3> es(I_sym);
    Vector3 eigenvalues = es.eigenvalues();
    const Matrix3& V = es.eigenvectors();

    const Scalar scale = std::max(
        std::max(I_sym(0, 0), I_sym(1, 1)), I_sym(2, 2));
    const Scalar tolerance = inertia_spd_tol_ * scale;
    const Scalar epsilon = 1e-9 * scale;
    const Scalar delta = 0.1 * tolerance;

    Vector3 clamped;
    for (int i = 0; i < 3; ++i) {
        const Scalar lam = eigenvalues(i);
        clamped(i) = 0.5 * (lam + epsilon +
                            std::sqrt((lam - epsilon) * (lam - epsilon) +
                                      delta * delta));
    }
    Matrix3 D = Matrix3::Zero();
    D(0, 0) = clamped(0);
    D(1, 1) = clamped(1);
    D(2, 2) = clamped(2);
    Matrix3 corrected = V * D * V.transpose();
    corrected = 0.5 * (corrected + corrected.transpose());
    ++spd_correction_count_;
    return corrected;
}

Scalar MassPropertiesModel::compute_combined_cg_at_time(Scalar t) const {
    // Stage catalog CGs are local to each physical stage.  While stages are
    // attached, express every remaining stage in the current stage's axial
    // frame by adding the lengths of the intervening stages.  Once the cursor
    // advances, the same formula naturally rebases the new active stage to
    // x=0.  Legacy stacks with an omitted length retain their historical
    // shared-frame interpretation; the Python catalog path supplies complete
    // lengths for every physical multi-stage vehicle.
    Scalar total_mass = 0.0;
    Scalar total_moment = 0.0;
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        Scalar stage_mass{};
        Scalar stage_cg{};
        if (stage_is_in_active_group(i)) {
            const Scalar local_t = stage_local_time(i, t);
            stage_mass = cfg.mass_dry;
            stage_cg = cfg.xcg_empty;
            if (cfg.has_motor && local_t < s.burn_time() && s.burn_time() > 0.0) {
                const Scalar f = s.get_propellant_fraction_consumed(local_t);
                stage_mass += cfg.mass_propellant * (1.0 - f);
                stage_mass += cfg.mass_insulation * (1.0 - f);
                stage_cg = cfg.xcg_full + f * (cfg.xcg_empty - cfg.xcg_full);
            }
        } else {
            stage_mass =
                cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
            stage_cg = cfg.xcg_full;
        }
        stage_cg = stage_cg_in_active_frame(i, stage_cg);
        total_mass += stage_mass;
        total_moment += stage_mass * stage_cg;
    }
    return total_mass > 0.0 ? (total_moment / total_mass) : 0.0;
}

Scalar MassPropertiesModel::compute_combined_cg_from_fraction(Scalar fraction) const {
    Scalar total_mass = 0.0;
    Scalar total_moment = 0.0;
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        Scalar stage_mass{};
        Scalar stage_cg{};
        if (stage_is_in_active_group(i)) {
            stage_mass = cfg.mass_dry;
            stage_cg = cfg.xcg_empty;
            if (cfg.has_motor && cfg.mass_propellant > 0.0) {
                stage_mass += cfg.mass_propellant * (1.0 - fraction);
                stage_mass += cfg.mass_insulation * (1.0 - fraction);
                stage_cg = cfg.xcg_full + fraction * (cfg.xcg_empty - cfg.xcg_full);
            }
        } else {
            stage_mass =
                cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
            stage_cg = cfg.xcg_full;
        }
        stage_cg = stage_cg_in_active_frame(i, stage_cg);
        total_mass += stage_mass;
        total_moment += stage_mass * stage_cg;
    }
    return total_mass > 0.0 ? (total_moment / total_mass) : 0.0;
}

Scalar MassPropertiesModel::get_mass(Scalar t) const {
    if (t < 0.0) t = 0.0;
    Scalar total_mass = 0.0;
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        if (stage_is_in_active_group(i)) {
            const Scalar local_t = stage_local_time(i, t);
            if (cfg.has_motor && local_t < s.burn_time() && s.burn_time() > 0.0) {
                const Scalar f = s.get_propellant_fraction_consumed(local_t);
                const Scalar prop_remaining = cfg.mass_propellant * (1.0 - f);
                const Scalar ins_remaining = cfg.mass_insulation * (1.0 - f);
                total_mass += cfg.mass_dry + prop_remaining + ins_remaining;
            } else {
                total_mass += cfg.mass_dry;
            }
        } else {
            total_mass += cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
        }
    }
    // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Subtract any fairing /
    // drop-tank mass dropped so far (mass-only events that did not
    // advance current_stage_idx_; the stage's mass_dry is still summed
    // above because cfg stayed intact, so we must subtract it here).
    // Parallel records are excluded from the attached-stage sum after their
    // own one-shot event.  Do not subtract parallel_dropped_ here: that value
    // is audit telemetry, not a second mass authority.
    total_mass -= fairing_mass_dropped_;
    // J-FAULT.2.3 — subtract the lost-fin mass when any fin is gone.
    // The fin's mass is a heuristic per-fin number (Rule #34 entry
    // `fin_loss_aero_simple_multiplier`); null model (default) ⇒ this
    // branch is a no-op ⇒ bit-exact pre-J-FAULT.2.3 baseline (Rule
    // #20). The subtraction uses the heuristic per-fin mass × number
    // of lost fins because the lost mass leaves the vehicle entirely.
    if (fin_loss_ != nullptr && fin_loss_->any_fin_lost()) {
        const int n_lost =
            static_cast<int>(jihad::dynamics::kFinLossMaxFins) -
            fin_loss_->num_active_fins();
        total_mass -= static_cast<Scalar>(n_lost) *
                      fin_loss_->geometry().per_fin_mass_kg;
    }
    if (total_mass < 0.0) total_mass = 0.0;  // defensive
    return total_mass;
}

Scalar MassPropertiesModel::get_mass_flow_rate(Scalar t) const {
    if (t < 0.0) return 0.0;
    Scalar total_rate = 0.0;
    for (int i = current_stage_idx_; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_in_active_group(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        const Scalar local_t = stage_local_time(i, t);
        if (cfg.has_motor && local_t < s.burn_time() && s.burn_time() > 0.0) {
            const Scalar rate = s.get_propellant_consumption_rate(local_t);
            total_rate +=
                (cfg.mass_propellant + cfg.mass_insulation) * rate;
        }
    }
    return total_rate;
}

Scalar MassPropertiesModel::get_cg_location(Scalar t) const {
    if (t < 0.0) t = 0.0;
    // R4.4.2 — add longitudinal component of the disturbance CG shift.
    // The scalar API is longitudinal-only by contract (see header); the
    // y/z components live in ``cg_shift_`` and affect the 3-D inertia
    // path via ``apply_cg_shift_correction()`` in get_inertia_matrix().
    Scalar cg = compute_combined_cg_at_time(t) + cg_shift_(0);
    // J-FAULT.2.3 — add the body-X component of the fin-loss CG
    // offset. The body Y/Z components do NOT enter this scalar API
    // (the longitudinal contract is preserved — Rule #20 bit-exact
    // baseline for any caller that ignores fin loss); they are
    // forwarded into the inertia path via the same `cg_shift_`
    // accumulator semantics in a follow-up (MOCK_DEBT::fin-loss-
    // lateral-cg-inertia-pending). Null model (default) ⇒ this branch
    // is a no-op.
    if (fin_loss_ != nullptr && fin_loss_->any_fin_lost()) {
        const Scalar mass_now = get_mass(t);
        const Vector3 offset = fin_loss_->cg_offset_m(mass_now);
        cg += offset.x();
    }
    return cg;
}

// ---------------------------------------------------------------------------
// Accumulated CG shift shared by ablation, separation, and fault effects.
// ---------------------------------------------------------------------------
void MassPropertiesModel::shift_cg(Scalar dx, Scalar dy, Scalar dz) {
    if (!std::isfinite(dx) || !std::isfinite(dy) || !std::isfinite(dz)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "MassPropertiesModel::shift_cg: shift components must be finite."));
    }
    cg_shift_(0) += dx;
    cg_shift_(1) += dy;
    cg_shift_(2) += dz;
}

void MassPropertiesModel::reset_cg_shift() noexcept {
    cg_shift_.setZero();
}

Matrix3 MassPropertiesModel::apply_cg_shift_correction(
    const Matrix3& I_at_nominal_cg, Scalar total_mass) const {
    // Fast path: no shift → no correction (preserves bit-exact parity for
    // the ``shift == 0`` case we had before R4.4.2).
    if (cg_shift_.squaredNorm() == 0.0 || total_mass <= 0.0) {
        return I_at_nominal_cg;
    }
    const Vector3& s = cg_shift_;
    const Scalar s_sq = s.squaredNorm();
    Matrix3 correction = s_sq * Matrix3::Identity() - s * s.transpose();
    return I_at_nominal_cg + total_mass * correction;
}

Matrix3 MassPropertiesModel::get_inertia_matrix(Scalar t) const {
    if (t < 0.0) t = 0.0;
    const Scalar combined_cg = compute_combined_cg_at_time(t);
    Matrix3 I_combined = Matrix3::Zero();
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        Scalar stage_mass{};
        Scalar stage_cg{};
        Matrix3 I_stage_cm = Matrix3::Zero();
        bool interpolated = false;
        Scalar fraction = 0.0;

        if (stage_is_in_active_group(i)) {
            const Scalar local_t = stage_local_time(i, t);
            stage_mass = cfg.mass_dry;
            stage_cg = cfg.xcg_empty;

            if (cfg.has_motor && local_t < s.burn_time() && s.burn_time() > 0.0) {
                fraction = s.get_propellant_fraction_consumed(local_t);
                stage_mass += cfg.mass_propellant * (1.0 - fraction);
                stage_mass += cfg.mass_insulation * (1.0 - fraction);
                stage_cg = cfg.xcg_full + fraction * (cfg.xcg_empty - cfg.xcg_full);

                Scalar effective = fraction;
                if (cfg.inertia_gamma != 1.0 && fraction > 0.0) {
                    effective = std::pow(fraction, cfg.inertia_gamma);
                }

                auto chol =
                    cfg.inertia_interpolation ==
                            InertiaInterpolation::CholeskyFactors
                        ? s.inertia_from_cholesky(effective)
                        : std::nullopt;
                if (chol.has_value()) {
                    I_stage_cm = *chol;
                } else {
                    const Scalar Ixx =
                        cfg.Ixx_full + effective * (cfg.Ixx_empty - cfg.Ixx_full);
                    const Scalar Iyy =
                        cfg.Iyy_full + effective * (cfg.Iyy_empty - cfg.Iyy_full);
                    const Scalar Izz =
                        cfg.Izz_full + effective * (cfg.Izz_empty - cfg.Izz_full);
                    const Scalar Ixy =
                        cfg.Ixy_full + effective * (cfg.Ixy_empty - cfg.Ixy_full);
                    const Scalar Ixz =
                        cfg.Ixz_full + effective * (cfg.Ixz_empty - cfg.Ixz_full);
                    const Scalar Iyz =
                        cfg.Iyz_full + effective * (cfg.Iyz_empty - cfg.Iyz_full);
                    I_stage_cm << Ixx, Ixy, Ixz, Ixy, Iyy, Iyz, Ixz, Iyz, Izz;
                }
                interpolated = true;
            } else {
                I_stage_cm << cfg.Ixx_empty, cfg.Ixy_empty, cfg.Ixz_empty,
                              cfg.Ixy_empty, cfg.Iyy_empty, cfg.Iyz_empty,
                              cfg.Ixz_empty, cfg.Iyz_empty, cfg.Izz_empty;
            }
        } else {
            stage_mass =
                cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
            stage_cg = cfg.xcg_full;
            I_stage_cm << cfg.Ixx_full, cfg.Ixy_full, cfg.Ixz_full,
                          cfg.Ixy_full, cfg.Iyy_full, cfg.Iyz_full,
                          cfg.Ixz_full, cfg.Iyz_full, cfg.Izz_full;
        }

        if (interpolated) {
            I_stage_cm = validate_positive_definite(I_stage_cm);
        }

        stage_cg = stage_cg_in_active_frame(i, stage_cg);
        const Vector3 offset(stage_cg - combined_cg, 0.0, 0.0);
        I_combined += parallel_axis_theorem(I_stage_cm, stage_mass, offset);
    }
    // R4.4.2 — apply disturbance CG shift (parallel-axis correction).
    return apply_cg_shift_correction(I_combined, get_mass(t));
}

Scalar MassPropertiesModel::get_cg_location_from_mass(
    Scalar current_mass) const {
    // IEEE 754 audit (Rule #12): NaN/Inf must fail at the physical model
    // boundary rather than being converted into an arbitrary burn fraction.
    JIHAD_ASSERT(std::isfinite(current_mass));

    if (has_parallel_stages_) {
        const Scalar equivalent_time =
            equivalent_active_group_time_from_mass(current_mass);
        const Scalar cg = get_cg_location(equivalent_time);
        JIHAD_ASSERT(std::isfinite(cg));
        return cg;
    }

    Scalar active_initial = 0.0;
    Scalar active_dry = 0.0;
    Scalar future_fixed = 0.0;
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& cfg = stages_[i].config();
        const Scalar full =
            cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
        if (stage_is_in_active_group(i)) {
            active_initial += full;
            active_dry += cfg.mass_dry;
        } else {
            future_fixed += full;
        }
    }
    const Scalar total_consumable = active_initial - active_dry;
    const Scalar active_mass = current_mass - future_fixed;
    const Scalar bounded_active =
        std::max(active_dry, std::min(active_mass, active_initial));
    const Scalar consumed = active_initial - bounded_active;
    Scalar fraction =
        total_consumable > 0.0 ? consumed / total_consumable : 0.0;
    fraction = std::max(Scalar{0.0}, std::min(fraction, Scalar{1.0}));

    Scalar cg = compute_combined_cg_from_fraction(fraction) + cg_shift_(0);
    if (fin_loss_ != nullptr && fin_loss_->any_fin_lost()) {
        cg += fin_loss_->cg_offset_m(current_mass).x();
    }
    JIHAD_ASSERT(std::isfinite(cg));
    return cg;
}

Matrix3 MassPropertiesModel::get_inertia_matrix_from_mass(Scalar current_mass) const {
    JIHAD_ASSERT(std::isfinite(current_mass));
    if (has_parallel_stages_) {
        return get_inertia_matrix(
            equivalent_active_group_time_from_mass(current_mass));
    }
    Scalar active_initial = 0.0;
    Scalar active_dry = 0.0;
    Scalar future_fixed = 0.0;
    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& cfg = stages_[i].config();
        const Scalar full =
            cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
        if (stage_is_in_active_group(i)) {
            active_initial += full;
            active_dry += cfg.mass_dry;
        } else {
            future_fixed += full;
        }
    }
    const Scalar total_consumable = active_initial - active_dry;
    Scalar active_mass = current_mass - future_fixed;
    active_mass = std::max(active_mass, active_dry);
    active_mass = std::min(active_mass, active_initial);
    const Scalar consumed = active_initial - active_mass;
    Scalar fraction =
        (total_consumable > 0.0) ? (consumed / total_consumable) : 0.0;
    fraction = std::max(0.0, std::min(1.0, fraction));

    const Scalar combined_cg = compute_combined_cg_from_fraction(fraction);
    Matrix3 I_combined = Matrix3::Zero();

    for (int i = 0; i < contributing_stage_end_exclusive(); ++i) {
        if (!stage_is_attached(i)) continue;
        const auto& s = stages_[i];
        const auto& cfg = s.config();
        Scalar stage_mass{};
        Scalar stage_cg{};
        Matrix3 I_stage_cm = Matrix3::Zero();
        bool interpolated = false;

        if (stage_is_in_active_group(i)) {
            stage_mass = cfg.mass_dry;
            stage_cg = cfg.xcg_empty;

            if (cfg.has_motor && cfg.mass_propellant > 0.0) {
                stage_mass += cfg.mass_propellant * (1.0 - fraction);
                stage_mass += cfg.mass_insulation * (1.0 - fraction);
                stage_cg = cfg.xcg_full + fraction * (cfg.xcg_empty - cfg.xcg_full);

                Scalar effective = fraction;
                if (cfg.inertia_gamma != 1.0 && fraction > 0.0) {
                    effective = std::pow(fraction, cfg.inertia_gamma);
                }

                auto chol =
                    cfg.inertia_interpolation ==
                            InertiaInterpolation::CholeskyFactors
                        ? s.inertia_from_cholesky(effective)
                        : std::nullopt;
                if (chol.has_value()) {
                    I_stage_cm = *chol;
                } else {
                    const Scalar Ixx =
                        cfg.Ixx_full + effective * (cfg.Ixx_empty - cfg.Ixx_full);
                    const Scalar Iyy =
                        cfg.Iyy_full + effective * (cfg.Iyy_empty - cfg.Iyy_full);
                    const Scalar Izz =
                        cfg.Izz_full + effective * (cfg.Izz_empty - cfg.Izz_full);
                    const Scalar Ixy =
                        cfg.Ixy_full + effective * (cfg.Ixy_empty - cfg.Ixy_full);
                    const Scalar Ixz =
                        cfg.Ixz_full + effective * (cfg.Ixz_empty - cfg.Ixz_full);
                    const Scalar Iyz =
                        cfg.Iyz_full + effective * (cfg.Iyz_empty - cfg.Iyz_full);
                    I_stage_cm << Ixx, Ixy, Ixz, Ixy, Iyy, Iyz, Ixz, Iyz, Izz;
                }
                interpolated = true;
            } else {
                I_stage_cm << cfg.Ixx_empty, cfg.Ixy_empty, cfg.Ixz_empty,
                              cfg.Ixy_empty, cfg.Iyy_empty, cfg.Iyz_empty,
                              cfg.Ixz_empty, cfg.Iyz_empty, cfg.Izz_empty;
            }
        } else {
            stage_mass =
                cfg.mass_dry + cfg.mass_propellant + cfg.mass_insulation;
            stage_cg = cfg.xcg_full;
            I_stage_cm << cfg.Ixx_full, cfg.Ixy_full, cfg.Ixz_full,
                          cfg.Ixy_full, cfg.Iyy_full, cfg.Iyz_full,
                          cfg.Ixz_full, cfg.Iyz_full, cfg.Izz_full;
        }

        if (interpolated) {
            I_stage_cm = validate_positive_definite(I_stage_cm);
        }

        stage_cg = stage_cg_in_active_frame(i, stage_cg);
        const Vector3 offset(stage_cg - combined_cg, 0.0, 0.0);
        I_combined += parallel_axis_theorem(I_stage_cm, stage_mass, offset);
    }
    // R4.4.2 — apply disturbance CG shift (parallel-axis correction).
    return apply_cg_shift_correction(I_combined, current_mass);
}

std::tuple<Scalar, Scalar, Scalar> MassPropertiesModel::get_inertia_diagonal(
    Scalar t) const {
    const Matrix3 I = get_inertia_matrix(t);
    return {I(0, 0), I(1, 1), I(2, 2)};
}

MassPropertiesSnapshot MassPropertiesModel::get_properties(Scalar t) const {
    MassPropertiesSnapshot snap;
    snap.mass = get_mass(t);
    snap.cg = get_cg_location(t);
    snap.inertia = get_inertia_matrix(t);
    snap.mass_flow = get_mass_flow_rate(t);
    snap.Ixx = snap.inertia(0, 0);
    snap.Iyy = snap.inertia(1, 1);
    snap.Izz = snap.inertia(2, 2);
    snap.current_stage = current_stage_idx_ + 1;
    snap.num_stages = num_stages();
    const auto& s = stages_[current_stage_idx_];
    const auto& cfg = s.config();
    snap.has_motor = cfg.has_motor;
    snap.has_fins = cfg.has_fins;
    snap.separated_mass = total_separation_mass_;
    // J-R7.11.2 Phase C — Per-stage live telemetry.
    // ``stage_propellant_remaining_kg``: how much propellant the active
    // stage still has to burn at time t. Zero for coast stages or
    // post-burnout. ``stage_burn_time_remaining_s``: seconds-to-burnout
    // of the active stage's motor (clamped to >= 0).
    const Scalar local_t = t - stage_start_times_[current_stage_idx_];
    if (cfg.has_motor && s.burn_time() > 0.0) {
        const Scalar f = s.get_propellant_fraction_consumed(local_t);
        const Scalar clamped_f = (f < 0.0) ? 0.0 : (f > 1.0 ? 1.0 : f);
        snap.stage_propellant_remaining_kg =
            cfg.mass_propellant * (1.0 - clamped_f);
        const Scalar remaining = s.burn_time() - local_t;
        snap.stage_burn_time_remaining_s =
            remaining > 0.0 ? remaining : 0.0;
    } else {
        snap.stage_propellant_remaining_kg = 0.0;
        snap.stage_burn_time_remaining_s = 0.0;
    }
    return snap;
}

bool MassPropertiesModel::stage_trigger_reached(
    int stage_idx, Scalar t, Scalar dynamic_pressure_pa,
    Scalar vertical_velocity_m_s) const {
    if (stage_idx < 0 || stage_idx >= num_stages()) return false;
    const auto& s = stages_[stage_idx];
    const auto& cfg = s.config();
    // J-R7.11.8 + J-R7.11.11 + J-R7.11.10b Phase F.8/F.10/F.11 — One-shot guard.
    //
    // Fairing/DropTank/Parallel events do NOT advance current_stage_idx_,
    // so without this guard the trigger condition (e.g. burnout passed)
    // would re-fire on every subsequent tick — each call dropping mass
    // again and ballooning total_separation_mass_. The fairing_fired_[idx]
    // flag is flipped to true by execute_separation the first time a
    // mass-only event lands; subsequent check_separation calls return
    // false for that stage and the simulator stops invoking
    // execute_separation on it.
    //
    // Note: the same idx can only host EXACTLY ONE of Fairing/DropTank/
    // Parallel because separation_mode is a single enum on the stage
    // config — so reusing fairing_fired_ as the shared one-shot is
    // unambiguous (a future enum addition with cursor-stay semantics
    // would extend this OR clause and the CLOSED-ENUM comment block in
    // mass_properties.hpp:105-108).
    if (cfg.separation_mode == SeparationMode::Fairing
        || cfg.separation_mode == SeparationMode::DropTank
        || cfg.separation_mode == SeparationMode::Parallel) {
        if (fairing_fired_[static_cast<std::size_t>(stage_idx)]) return false;
    }
    const Scalar local_t = stage_local_time(stage_idx, t);
    const auto& gnc_logic = cfg.gnc_separation_logic;
    if (gnc_logic.enabled) {
        Scalar& latch_t =
            gnc_separation_latch_times_[static_cast<std::size_t>(stage_idx)];
        const Scalar sequence_total = gnc_logic.stop_control_to_belt_s +
                                      gnc_logic.belt_to_push_s +
                                      gnc_logic.push_to_separation_s;
        if (latch_t >= 0.0) {
            return temporal::boundary_reached(t, latch_t + sequence_total);
        }
        if (!temporal::boundary_reached(
                local_t, gnc_logic.minimum_stage_elapsed_s)) {
            return false;
        }
        const bool qbar_reached =
            gnc_logic.dynamic_pressure_enabled &&
            dynamic_pressure_pa < gnc_logic.dynamic_pressure_below_pa;
        const bool time_reached =
            gnc_logic.elapsed_time_enabled &&
            temporal::boundary_reached(local_t,
                                       gnc_logic.elapsed_time_at_least_s);
        const bool vertical_velocity_reached =
            gnc_logic.vertical_velocity_enabled &&
            vertical_velocity_m_s < gnc_logic.vertical_velocity_below_m_s;
        const bool burnout_reached =
            gnc_logic.burnout_enabled && cfg.has_motor &&
            temporal::boundary_reached(local_t, s.burn_time());
        if (qbar_reached || time_reached || vertical_velocity_reached ||
            burnout_reached) {
            latch_t = t;
            return sequence_total == 0.0;
        }
        return false;
    }
    if (cfg.separation_trigger == SeparationTrigger::Manual) return false;

    // Unsigned/native fixtures retain only the physical burnout fallback.
    // Every authored logical condition is compiled through
    // GncSeparationLogicConfig above; no Vehicle/catalog timer is consulted.
    return cfg.has_motor &&
           temporal::boundary_reached(local_t, s.burn_time());
}

int MassPropertiesModel::pending_separation_stage_index(
    Scalar t, Scalar dynamic_pressure_pa, Scalar vertical_velocity_m_s) const {
    // Parallel children own independent clocks while their non-parallel core
    // remains current.  Inspect every contiguous child record first; this is
    // the physical body that fault injection, audit, and mass removal must
    // name.  A separated child is skipped by its one-shot flag.
    bool has_attached_parallel_child = false;
    for (int i = current_stage_idx_ + 1;
         i < num_stages() && is_parallel_stage(i); ++i) {
        if (!stage_is_attached(i)) continue;
        has_attached_parallel_child = true;
        if (stage_trigger_reached(i, t, dynamic_pressure_pa,
                                  vertical_velocity_m_s)) return i;
    }
    // A sequential core can advance only to another non-parallel record.
    // A trailing strap-on record is not a successor stage.
    if (next_sequential_stage_index(current_stage_idx_) < 0) return -1;
    if (!stage_trigger_reached(current_stage_idx_, t, dynamic_pressure_pa,
                               vertical_velocity_m_s)) {
        return -1;
    }
    if (has_attached_parallel_child) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "MassPropertiesModel: the owning core reached separation while "
            "a Parallel child remained attached."));
    }
    return current_stage_idx_;
}

bool MassPropertiesModel::check_separation(Scalar t,
                                            Scalar dynamic_pressure_pa,
                                            Scalar vertical_velocity_m_s) const {
    return pending_separation_stage_index(t, dynamic_pressure_pa,
                                          vertical_velocity_m_s) >= 0;
}

bool MassPropertiesModel::execute_separation(Scalar t,
                                              Scalar dynamic_pressure_pa,
                                              Scalar vertical_velocity_m_s) {
    int event_stage_idx =
        pending_separation_stage_index(t, dynamic_pressure_pa,
                                       vertical_velocity_m_s);
    if (event_stage_idx < 0) {
        const auto& active_cfg = stages_[current_stage_idx_].config();
        // A compiled GNC policy is the sole logical authority for an
        // authored boundary. The legacy fire-and-forget fallback below is
        // intentionally unavailable while that policy is waiting for its
        // condition or command-sequence dwell; otherwise a caller could
        // bypass the signed inhibit/ANY/stop-belt-push contract by invoking
        // execute_separation() directly.
        if (active_cfg.gnc_separation_logic.enabled ||
            active_cfg.separation_trigger == SeparationTrigger::Manual) {
            return false;
        }
        // Preserve the long-standing fire-and-forget API used by native
        // unsigned/native Burnout fixtures after an external trigger
        // decision. It may force the active sequential boundary, but it must
        // never reinterpret a trailing parallel child as that successor.
        if (next_sequential_stage_index(current_stage_idx_) < 0) return false;
        for (int i = current_stage_idx_ + 1;
             i < num_stages() && is_parallel_stage(i); ++i) {
            if (stage_is_attached(i)) return false;
        }
        event_stage_idx = current_stage_idx_;
    }
    const auto& s = stages_[event_stage_idx];
    const auto& cfg = s.config();
    const Scalar local_t = stage_local_time(event_stage_idx, t);

    // J-R7.11.8 + J-R7.11.11 + J-R7.11.10b Phase F.8/F.10/F.11 — Branch on
    // per-stage separation_mode. The matrix below documents the runtime
    // semantics for all 6 enum values; ANY future addition MUST extend
    // both this comment AND the dispatch below (CLOSED-ENUM Rule #24
    // policy is enforced in mass_properties.hpp:105-108).
    //
    //   Cold     — default; advance cursor + drop full stage mass.
    //   Hot      — Python sum-of-curves merge (presets.py:2942) embeds
    //              the upper-stage thrust overlap into the booster's
    //              thrust profile. The C++ separation event drops the
    //              booster's mass at the merged seam (== Cold semantics
    //              from the runtime's perspective; explicit branch below
    //              documents the intent so a future edit cannot silently
    //              fall through to Cold without understanding the split).
    //   Fairing  — mass-only event; drop mass_dry, cursor stays.
    //   DropTank — mass-only event; identical to Fairing.
    //   MIRV     — Python-side payload trajectory spawn (J-R7.11.9 Phase
    //              F.9 Session 1, payload_trajectory.cpp). The C++
    //              separation event drops the bus mass at deployment time
    //              (== Cold semantics; MOCK_DEBT::mirv-payload-bus-runtime
    //              tracks the per-payload state extension).
    //   Parallel — J-R7.11.10b Phase F.10 closure (2026-06-02). Strap-on
    //              booster jettison: drop the strap-on's FULL remaining
    //              mass (dry + remaining propellant + insulation) but
    //              KEEP the cursor on the core stage so the core's motor
    //              continues firing. Pairs with the Python-side strap-on
    //              parallel thrust merge at presets.py:2882-2941; this is
    //              the matching mass-side closure.
    //
    // @req SR-DSN-MULTISTAGE-FAIRING-001 SR-DSN-MULTISTAGE-DROPTANK-001
    // @req SR-DSN-MULTISTAGE-PARALLEL-001 SR-DSN-MULTISTAGE-HOTSTAGING-001
    const SeparationMode mode = cfg.separation_mode;

    if (mode == SeparationMode::Fairing || mode == SeparationMode::DropTank) {
        // Mass-only event: drop mass_dry from the running total but
        // keep current_stage_idx_ pointing at this stage so its motor
        // (and propellant fraction tracking) keeps running. We
        // intentionally drop ONLY mass_dry — the propellant + insulation
        // stay with the stage's tracker because they are being consumed
        // by the motor in real time.  Event timing is supplied by the
        // signed GNC separation policy, never by Vehicle/catalog metadata.
        //
        // We accumulate the dropped mass into ``fairing_mass_dropped_``
        // (a separate accumulator from total_separation_mass_, which
        // is used by snapshot.separated_mass). get_mass() subtracts
        // fairing_mass_dropped_ after the per-stage sum so the operator
        // sees the post-fairing total. The cursor stays put. The
        // one-shot flag prevents re-firing.
        fairing_mass_dropped_ += cfg.mass_dry;
        total_separation_mass_ += cfg.mass_dry;  // also report as "separated"
        separation_times_.push_back(t);
        fairing_fired_[static_cast<std::size_t>(event_stage_idx)] = true;
        // Note we do NOT push to stage_start_times_ and do NOT advance
        // current_stage_idx_ — the stage's motor keeps firing.
        return true;
    }

    if (mode == SeparationMode::Parallel) {
        // J-R7.11.10b Phase F.10 closure (2026-06-02) — strap-on parallel
        // booster jettison (Atlas-V SRBs, Falcon Heavy side cores).
        //
        // Unlike Fairing/DropTank (which drop ONLY mass_dry because the
        // upper stage's motor is doing the propellant accounting), a
        // strap-on carries its OWN propellant + insulation that must be
        // accounted for as separating mass. So we compute the strap-on's
        // FULL remaining mass at the separation moment: mass_dry +
        // (1 - burn_fraction) * (mass_propellant + mass_insulation).
        //
        // Pairs with the Python-side strap-on parallel THRUST merge at
        // presets.py:2882-2941 (which sums the strap-on's thrust curve
        // into the core's at t=0 so the merged profile contains the
        // strap-on's contribution from launch through strap-on burnout).
        // This branch is the matching MASS-side closure: when the
        // strap-on physically separates, its remaining mass is shed
        // from the stack BUT the cursor stays on the core stage so the
        // core's motor + propellant tracking continue uninterrupted.
        //
        // Uses the same one-shot guard as Fairing/DropTank — once the
        // strap-on separates we never want check_separation to re-fire
        // on this stage (the strap-on no longer exists physically).
        auto drop_parallel_child = [&](int child_idx) {
            if (fairing_fired_[static_cast<std::size_t>(child_idx)]) {
                return false;
            }
            const auto& child = stages_[child_idx];
            const auto& child_cfg = child.config();
            const Scalar child_local_t = stage_local_time(child_idx, t);
            Scalar strap_mass = child_cfg.mass_dry;
            if (child_cfg.has_motor && child_local_t < child.burn_time() &&
                child.burn_time() > 0.0) {
                const Scalar f =
                    child.get_propellant_fraction_consumed(child_local_t);
                strap_mass += child_cfg.mass_propellant * (1.0 - f);
                strap_mass += child_cfg.mass_insulation * (1.0 - f);
            } else if (child_cfg.has_motor && child_local_t < 0.0) {
                strap_mass +=
                    child_cfg.mass_propellant + child_cfg.mass_insulation;
            }
            parallel_dropped_ += strap_mass;
            total_separation_mass_ += strap_mass;
            separation_times_.push_back(t);
            fairing_fired_[static_cast<std::size_t>(child_idx)] = true;
            return true;
        };

        bool separated = drop_parallel_child(event_stage_idx);
        // Co-timed strap-ons form one physical jettison boundary.  Remove all
        // children whose predicates are true in this same transaction so the
        // second booster cannot remain attached for one integrator tick merely
        // because its record followed the first in a vector.
        for (int i = current_stage_idx_ + 1;
             i < num_stages() && is_parallel_stage(i); ++i) {
            if (i == event_stage_idx || !stage_is_attached(i)) continue;
            if (stage_trigger_reached(i, t, dynamic_pressure_pa,
                                      vertical_velocity_m_s)) {
                separated = drop_parallel_child(i) || separated;
            }
        }
        // Note: cursor STAYS — the core's stage_start_times_ entry is
        // unchanged so its motor + propellant fraction tracking keeps
        // running through the separation event.
        return separated;
    }

    // Cold (default) / Hot / MIRV — Sequential drop.
    //
    // Hot: the Python-side sum-of-curves merge (presets.py:2942-2961)
    //   has already embedded the upper-stage thrust overlap into the
    //   booster's thrust profile so the C++ runtime sees a single
    //   curve. The signed GNC event still owns physical separation;
    //   the curve merge only represents thrust overlap. A TRUE C++ hot-staging
    //   branch would track two simultaneously-active stages during the
    //   overlap window (sum mass + sum thrust from BOTH) instead of
    //   relying on the Python pre-merge — tracked in
    //   MOCK_DEBT::hot-staging-native-cpp-overlap as a future refactor.
    //
    // MIRV: payload bus deployment fires a Python-side payload spawn
    //   (payload_trajectory.cpp, J-R7.11.9 Phase F.9 Session 1) that
    //   tracks the post-separation payloads independently. The C++
    //   mass-properties side drops the bus stage at deployment time —
    //   Cold semantics. The per-payload state extension is tracked in
    //   MOCK_DEBT::mirv-payload-bus-runtime.
    //
    // @req SR-DSN-MULTISTAGE-HOTSTAGING-001
    Scalar stage_mass = cfg.mass_dry;
    if (cfg.has_motor && local_t < s.burn_time() && s.burn_time() > 0.0) {
        const Scalar f = s.get_propellant_fraction_consumed(local_t);
        stage_mass += cfg.mass_propellant * (1.0 - f);
        stage_mass += cfg.mass_insulation * (1.0 - f);
    } else if (cfg.has_motor && local_t < 0.0) {
        stage_mass += cfg.mass_propellant + cfg.mass_insulation;
    }

    const int next_stage_idx =
        next_sequential_stage_index(current_stage_idx_);
    if (next_stage_idx < 0) return false;
    if (stage_mass_semantics_ == StageMassSemantics::ConfigurationSnapshots) {
        const auto& next_cfg = stages_[next_stage_idx].config();
        const Scalar next_full_mass =
            next_cfg.mass_dry + next_cfg.mass_propellant + next_cfg.mass_insulation;
        const Scalar tolerance =
            1e-12 * std::max<Scalar>(1.0, next_full_mass);
        if (stage_mass + tolerance < next_full_mass) {
            JIHAD_THROW_OR_TRAP(std::logic_error(
                "MassPropertiesModel: snapshot separation would create mass."));
        }
        total_separation_mass_ += std::max<Scalar>(0.0, stage_mass - next_full_mass);
    } else {
        total_separation_mass_ += stage_mass;
    }
    separation_times_.push_back(t);
    current_stage_idx_ = next_stage_idx;
    set_active_group_start_time(current_stage_idx_, t);
    return true;
}

bool MassPropertiesModel::separation_sequence_active(Scalar t) const noexcept {
    for (int i = current_stage_idx_; i < num_stages(); ++i) {
        if (i > current_stage_idx_ && !is_parallel_stage(i)) break;
        if (!stage_is_attached(i)) continue;
        const Scalar latch_t =
            gnc_separation_latch_times_[static_cast<std::size_t>(i)];
        if (latch_t < 0.0) continue;
        const auto& logic = stages_[i].config().gnc_separation_logic;
        const Scalar separation_t = latch_t + logic.stop_control_to_belt_s +
                                    logic.belt_to_push_s +
                                    logic.push_to_separation_s;
        if (t <= separation_t) return true;
    }
    return false;
}

bool MassPropertiesModel::separation_push_command_reached(
    int stage_idx, Scalar t) const noexcept {
    if (stage_idx < current_stage_idx_ || stage_idx >= num_stages() ||
        !stage_is_attached(stage_idx) ||
        !stage_is_in_active_group(stage_idx)) {
        return false;
    }
    const Scalar latch_t =
        gnc_separation_latch_times_[static_cast<std::size_t>(stage_idx)];
    if (latch_t < 0.0) return false;
    const auto& logic = stages_[stage_idx].config().gnc_separation_logic;
    if (!logic.enabled) return false;
    const Scalar push_command_t = latch_t + logic.stop_control_to_belt_s +
                                  logic.belt_to_push_s;
    return temporal::boundary_reached(t, push_command_t);
}

void MassPropertiesModel::set_stage_start_time(Scalar t) {
    set_active_group_start_time(current_stage_idx_, t);
}

void MassPropertiesModel::reset() {
    current_stage_idx_ = 0;
    std::fill(stage_start_times_.begin(), stage_start_times_.end(), 0.0);
    separation_times_.clear();
    std::fill(gnc_separation_latch_times_.begin(),
              gnc_separation_latch_times_.end(), -1.0);
    total_separation_mass_ = 0.0;
    spd_correction_count_ = 0;
    // J-R7.11.8 + J-R7.11.11 + J-R7.11.10b Phase F.8/F.10/F.11 — Reset
    // per-stage fairing/parallel one-shot flags + dropped-mass
    // accumulators so a fresh run starts with no events fired.
    std::fill(fairing_fired_.begin(), fairing_fired_.end(), false);
    fairing_mass_dropped_ = 0.0;
    parallel_dropped_ = 0.0;
}

std::optional<Scalar> MassPropertiesModel::remaining_authored_axial_length_m()
    const {
    Scalar sum = 0.0;
    for (int i = current_stage_idx_; i < contributing_stage_end_exclusive(); ++i) {
        if (is_parallel_stage(i)) continue;
        const Scalar L = stages_[static_cast<std::size_t>(i)].config().axial_length_m;
        if (L <= 0.0) {
            return std::nullopt;
        }
        sum += L;
    }
    return sum;
}

}  // namespace jihad::dynamics
