// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/propulsion.cpp — Implementation of PropulsionModel.
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/piecewise_linear_integral.hpp"
#include "jihad/dynamics/propulsion.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

// ===========================================================================
// Construction
// ===========================================================================
PropulsionModel::PropulsionModel(std::vector<Scalar> time_data,
                                 std::vector<Scalar> thrust_data,
                                 std::optional<std::vector<Scalar>> mass_flow_data,
                                 PropulsionConfig config)
    : time_data_(std::move(time_data)),
      thrust_data_(std::move(thrust_data)),
      config_(std::move(config)) {
    if (config_.unpowered) {
        // Unpowered stage: dummy 2-point zero curve.
        time_data_ = {0.0, 1.0};
        thrust_data_ = {0.0, 0.0};
        has_mass_flow_ = false;
        mass_flow_data_.clear();
        compute_derived();
        return;
    }

    if (time_data_.size() < 2 || thrust_data_.size() < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PropulsionModel: time/thrust arrays must have ≥ 2 points."));
    }
    if (time_data_.size() != thrust_data_.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PropulsionModel: time and thrust arrays must have equal length."));
    }
    if (!std::isfinite(config_.stage_start_time) ||
        !std::isfinite(config_.burn_time_scale) ||
        !std::isfinite(config_.thrust_scale) ||
        !std::isfinite(config_.propellant_mass) ||
        config_.burn_time_scale <= 0.0 || config_.thrust_scale < 0.0 ||
        config_.propellant_mass < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PropulsionModel: stage time, scales, and propellant mass must "
            "be finite and physically valid."));
    }
    for (std::size_t i = 0; i < time_data_.size(); ++i) {
        if (!std::isfinite(time_data_[i]) ||
            !std::isfinite(thrust_data_[i]) || thrust_data_[i] < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "PropulsionModel: time/thrust data must be finite and "
                "thrust must be non-negative."));
        }
    }
    for (std::size_t i = 1; i < time_data_.size(); ++i) {
        if (time_data_[i] <= time_data_[i - 1]) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "PropulsionModel: time data must be strictly increasing "
                "(call the Python normalizer before constructing)."));
        }
    }

    // burn_time_scale: time *= k, thrust /= k → preserves total_impulse.
    if (config_.burn_time_scale != 1.0) {
        for (auto& t : time_data_) t *= config_.burn_time_scale;
        for (auto& f : thrust_data_) f /= config_.burn_time_scale;
    }

    if (mass_flow_data && mass_flow_data->size() != time_data_.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PropulsionModel: mass-flow array must match time/thrust length."));
    }
    if (mass_flow_data) {
        for (const Scalar mdot : *mass_flow_data) {
            if (!std::isfinite(mdot) || mdot < 0.0) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "PropulsionModel: mass-flow data must be finite and "
                    "non-negative."));
            }
        }
        mass_flow_data_ = std::move(*mass_flow_data);
        has_mass_flow_ = true;
        // Apply burn_time_scale to mass flow as well.
        if (config_.burn_time_scale != 1.0) {
            for (auto& m : mass_flow_data_) m /= config_.burn_time_scale;
        }
    }

    compute_derived();

    // If no mass flow data was supplied, build a thrust-proportional one to
    // conserve total propellant mass: mdot(t) = thrust(t) * (m_p / I_total).
    if (!has_mass_flow_ && total_impulse_ > 0.0 && config_.propellant_mass > 0.0) {
        mass_flow_data_.resize(thrust_data_.size());
        const Scalar scale = config_.propellant_mass / total_impulse_;
        for (std::size_t i = 0; i < thrust_data_.size(); ++i) {
            mass_flow_data_[i] = thrust_data_[i] * scale;
        }
        has_mass_flow_ = true;
    }
    compute_cumulative_mass_flow();
}

PropulsionModel PropulsionModel::make_unpowered(PropulsionConfig config) {
    config.unpowered = true;
    config.propellant_mass = 0.0;
    return PropulsionModel({}, {}, std::nullopt, std::move(config));
}

void PropulsionModel::compute_derived() {
    total_impulse_ = trapezoidal_integral(time_data_, thrust_data_);
    burn_time_ = find_burn_time(time_data_, thrust_data_);
    depletion_time_ = time_data_.empty() ? 0.0 : time_data_.back();
    average_thrust_ = (burn_time_ > 0.0) ? (total_impulse_ / burn_time_) : 0.0;
    mass_flow_rate_ = (depletion_time_ > 0.0)
                          ? (config_.propellant_mass / depletion_time_)
                          : 0.0;

    // Effective motor_on threshold: use explicit if ≥ 0, else auto.
    if (config_.motor_on_thrust_threshold >= 0.0) {
        effective_thrust_threshold_ = config_.motor_on_thrust_threshold;
    } else {
        Scalar max_thrust = 0.0;
        for (const auto f : thrust_data_) {
            if (f > max_thrust) max_thrust = f;
        }
        effective_thrust_threshold_ = std::max(1.0, 1e-3 * max_thrust);
    }

    // Altitude correction default: enabled iff nozzle_exit_area > 0.
    if (config_.altitude_correction_enabled.has_value()) {
        altitude_correction_enabled_ = *config_.altitude_correction_enabled;
    } else {
        altitude_correction_enabled_ = (config_.nozzle_exit_area > 0.0);
    }

    // Unpowered stage forces no altitude correction.
    if (config_.unpowered) {
        altitude_correction_enabled_ = false;
        effective_thrust_threshold_ = 0.0;
    }
}

void PropulsionModel::compute_cumulative_mass_flow() {
    cumulative_mass_flow_data_.clear();
    if (!has_mass_flow_ || mass_flow_data_.size() != time_data_.size()) {
        return;
    }

    cumulative_mass_flow_data_.resize(time_data_.size(), 0.0);
    for (std::size_t i = 1; i < time_data_.size(); ++i) {
        const Scalar dt = time_data_[i] - time_data_[i - 1];
        cumulative_mass_flow_data_[i] =
            cumulative_mass_flow_data_[i - 1] +
            0.5 * (mass_flow_data_[i - 1] + mass_flow_data_[i]) * dt;
    }
}

// ===========================================================================
// Runtime
// ===========================================================================
ThrustResult PropulsionModel::get_thrust(
    Scalar t, std::optional<Scalar> ambient_pressure) const {
    const Scalar t_stage = t - config_.stage_start_time;

    // Burnout owns the equality boundary. A table whose final thrust sample is
    // non-zero must still produce zero force once its authored propellant
    // interval has ended; otherwise the post-event half-step would coast with
    // impossible thrust. MotorOnMode::Thrust retains its threshold semantics.
    if (config_.motor_on_mode == MotorOnMode::Time &&
        depletion_time_ > Scalar{0} &&
        event_time_at_or_after(t_stage, depletion_time_)) {
        return {0.0, 0.0, 0.0, 0.0, 0.0, /*motor_on=*/false};
    }

    const Scalar thrust_base =
        linear_interp(time_data_, thrust_data_, t_stage, 0.0, 0.0) *
        config_.thrust_scale;

    Scalar thrust_pressure_gain = 0.0;
    if (altitude_correction_enabled_ && ambient_pressure.has_value() &&
        thrust_base > effective_thrust_threshold_) {
        const Scalar pressure_diff = config_.reference_pressure - *ambient_pressure;
        thrust_pressure_gain = pressure_diff * config_.nozzle_exit_area;
        // Clamp to prevent negative total thrust.
        if (thrust_base + thrust_pressure_gain < 0.0) {
            thrust_pressure_gain = -thrust_base;
        }
    }

    const Scalar thrust = thrust_base + thrust_pressure_gain;

    bool motor_on = false;
    if (config_.motor_on_mode == MotorOnMode::Thrust) {
        motor_on = thrust_base > effective_thrust_threshold_;
    } else {
        motor_on = (t_stage >= 0.0) &&
                   event_time_strictly_before(t_stage, depletion_time_);
    }

    Scalar mass_flow = 0.0;
    if (motor_on) {
        if (has_mass_flow_) {
            mass_flow = linear_interp(time_data_, mass_flow_data_, t_stage,
                                      0.0, 0.0);
            if (!std::isfinite(mass_flow) || mass_flow < 0.0) mass_flow = 0.0;
        } else {
            mass_flow = mass_flow_rate_;
        }
        if (config_.scale_mass_flow_with_thrust) {
            mass_flow *= config_.thrust_scale;
        }
    }

    Scalar Isp = 0.0;
    if (mass_flow > 0.0) {
        Isp = thrust / (mass_flow * G0);
    }

    return {thrust, thrust_base, thrust_pressure_gain, mass_flow, Isp, motor_on};
}

Scalar PropulsionModel::propellant_mass_remaining(Scalar t) const {
    if (!std::isfinite(t)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PropulsionModel::propellant_mass_remaining: t must be finite."));
    }
    if (config_.unpowered || config_.propellant_mass <= 0.0) {
        return 0.0;
    }
    if (!has_mass_flow_ || cumulative_mass_flow_data_.empty()) {
        return config_.propellant_mass;
    }

    const Scalar t_stage = t - config_.stage_start_time;
    if (t_stage <= time_data_.front()) {
        return config_.propellant_mass;
    }

    // The Simulator reconciles a nominal curve to dry mass at the first
    // depletion-boundary crossing.  Preserve that exact endpoint contract,
    // but retain a physical residual when the operator intentionally scales
    // mdot independently of the nominal curve.
    const bool nominal_mass_flow =
        !config_.scale_mass_flow_with_thrust || config_.thrust_scale == 1.0;
    if (nominal_mass_flow &&
        event_time_at_or_after(t_stage, depletion_time_)) {
        return 0.0;
    }

    Scalar consumed = detail::piecewise_linear_prefix_integral(
        time_data_, mass_flow_data_, cumulative_mass_flow_data_, t_stage);
    if (config_.scale_mass_flow_with_thrust) {
        consumed *= config_.thrust_scale;
    }
    return std::max(0.0, config_.propellant_mass - consumed);
}

// ===========================================================================
// Pure helpers
// ===========================================================================
Scalar PropulsionModel::trapezoidal_integral(const std::vector<Scalar>& time,
                                              const std::vector<Scalar>& values) {
    if (time.size() < 2 || values.size() != time.size()) return 0.0;
    Scalar sum = 0.0;
    for (std::size_t i = 1; i < time.size(); ++i) {
        sum += 0.5 * (values[i - 1] + values[i]) * (time[i] - time[i - 1]);
    }
    return sum;
}

Scalar PropulsionModel::find_burn_time(const std::vector<Scalar>& time,
                                       const std::vector<Scalar>& thrust) {
    if (thrust.empty() || time.size() != thrust.size()) return 0.0;

    Scalar max_thrust = 0.0;
    for (auto f : thrust) {
        if (f > max_thrust) max_thrust = f;
    }
    if (max_thrust <= 1e-9) return 0.0;

    const Scalar threshold = 0.1 * max_thrust;

    // Find last index where thrust > threshold.
    std::size_t last_idx = 0;
    bool any_above = false;
    for (std::size_t i = 0; i < thrust.size(); ++i) {
        if (thrust[i] > threshold) {
            last_idx = i;
            any_above = true;
        }
    }
    if (!any_above) return 0.0;

    if (last_idx >= thrust.size() - 1) {
        return time[last_idx];
    }

    const Scalar t1 = time[last_idx];
    const Scalar t2 = time[last_idx + 1];
    const Scalar f1 = thrust[last_idx];
    const Scalar f2 = thrust[last_idx + 1];

    if (std::fabs(f1 - f2) < 1e-12) return t1;

    return t1 + (threshold - f1) * (t2 - t1) / (f2 - f1);
}

Scalar PropulsionModel::linear_interp(const std::vector<Scalar>& xs,
                                      const std::vector<Scalar>& ys,
                                      Scalar x,
                                      Scalar fill_below,
                                      Scalar fill_above) {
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

}  // namespace jihad::dynamics
