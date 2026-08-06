// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/actuator.cpp — Implementation of all three actuator models.
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/actuator.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
std::vector<Scalar> coerce_vector_param(const std::vector<Scalar>& value,
                                        int n,
                                        const char* name,
                                        Scalar default_value) {
    if (value.empty()) {
        return std::vector<Scalar>(n, default_value);
    }
    if (value.size() == 1) {
        return std::vector<Scalar>(n, value.front());
    }
    if (static_cast<int>(value.size()) != n) {
        std::ostringstream os;
        os << name << " length (" << value.size() << ") must match n_actuators ("
           << n << ").";
        JIHAD_THROW_OR_TRAP(std::invalid_argument(os.str()));
    }
    return value;
}

namespace {
constexpr Scalar EPS_RATE = 1e-6;
constexpr Scalar EPS_DEFL = 1e-6;

ActuatorConfig second_order_base_config(
    const SecondOrderActuatorConfig& config) {
    ActuatorConfig base;
    base.n_actuators = config.n_actuators > 0 ? config.n_actuators : 1;
    base.tau_servo =
        (std::isfinite(config.tau_servo_nominal) &&
         config.tau_servo_nominal > 0.0)
            ? config.tau_servo_nominal
            : ((std::isfinite(config.wn) && config.wn > 0.0)
                   ? Scalar{1.0} / config.wn
                   : Scalar{0.025});
    if (config.n_actuators > 0) {
        base.tau_servo_per_fin = config.tau_servo_per_fin;
        base.delta_trim = config.delta_trim;
        base.delta_scale = config.delta_scale;
    }
    const bool valid_limits =
        std::isfinite(config.delta_min) &&
        std::isfinite(config.delta_max) &&
        config.delta_min < config.delta_max;
    base.delta_min = valid_limits ? config.delta_min : Scalar{-1.0};
    base.delta_max = valid_limits ? config.delta_max : Scalar{1.0};
    base.rate_max =
        (std::isfinite(config.rate_max) && config.rate_max > 0.0)
            ? config.rate_max
            : Scalar{1.0};
    base.encoder_resolution_rad =
        (std::isfinite(config.encoder_resolution_rad) &&
         config.encoder_resolution_rad >= 0.0)
            ? config.encoder_resolution_rad
            : Scalar{0.0};
    return base;
}
}  // namespace

// ===========================================================================
// ActuatorModel (first-order)
// ===========================================================================
ActuatorModel::ActuatorModel(ActuatorConfig config)
    : n_actuators_(config.n_actuators),
      tau_servo_scalar_(config.tau_servo),
      delta_max_(config.delta_max),
      delta_min_(config.delta_min),
      rate_max_(config.rate_max),
      encoder_resolution_rad_(config.encoder_resolution_rad),
      ideal_dynamics_(config.ideal_dynamics) {
    if (n_actuators_ <= 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ActuatorModel: n_actuators must be > 0."));
    }
    if (!std::isfinite(tau_servo_scalar_) || tau_servo_scalar_ <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel: tau_servo must be finite and > 0."));
    }
    if (!std::isfinite(delta_max_) || !std::isfinite(delta_min_) ||
        delta_min_ >= delta_max_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel: delta_min must be finite and < delta_max."));
    }
    if (!std::isfinite(rate_max_) || rate_max_ <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel: rate_max must be finite and > 0."));
    }
    if (encoder_resolution_rad_ < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel: encoder_resolution_rad must be >= 0."));
    }

    if (!config.tau_servo_per_fin.empty()) {
        tau_servo_per_fin_ = coerce_vector_param(
            config.tau_servo_per_fin, n_actuators_, "tau_servo_per_fin",
            tau_servo_scalar_);
        for (auto t : tau_servo_per_fin_) {
            if (!std::isfinite(t) || t <= 0.0) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "ActuatorModel: all tau_servo_per_fin entries must be > 0."));
            }
        }
    }

    delta_trim_ = coerce_vector_param(config.delta_trim, n_actuators_,
                                      "delta_trim", 0.0);
    delta_scale_ = coerce_vector_param(config.delta_scale, n_actuators_,
                                       "delta_scale", 1.0);

    delta_current_.assign(n_actuators_, 0.0);
    rate_limited_.assign(n_actuators_, false);
    deflection_limited_.assign(n_actuators_, false);

    // R4.4.3 — fin jam state (all fins unjammed at construction).
    fin_jammed_.assign(n_actuators_, false);
    fin_jam_angle_.assign(n_actuators_, 0.0);

    // J-FAULT.2.1C — per-fin rate-cap overrides (all unset at
    // construction; B.3 servo_rate_limited fault sets one entry at
    // activation; `ActuatorFaultManager::reset()` clears them between
    // Monte Carlo trials for independence).
    fin_rate_max_overrides_.assign(n_actuators_, std::nullopt);
}

void ActuatorModel::validate_cmd(const std::vector<Scalar>& cmd, Scalar dt) const {
    if (dt <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("ActuatorModel: dt must be > 0."));
    }
    if (static_cast<int>(cmd.size()) != n_actuators_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel: delta_cmd size must equal n_actuators."));
    }
    for (auto v : cmd) {
        if (!std::isfinite(v)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "ActuatorModel: delta_cmd must contain only finite values."));
        }
    }
}

std::vector<Scalar> ActuatorModel::apply_trim_scale(
    const std::vector<Scalar>& cmd) const {
    std::vector<Scalar> out(n_actuators_);
    for (int i = 0; i < n_actuators_; ++i) {
        out[i] = cmd[i] * delta_scale_[i] + delta_trim_[i];
    }
    return out;
}

std::vector<Scalar> ActuatorModel::update(const std::vector<Scalar>& delta_cmd,
                                          Scalar dt) {
    validate_cmd(delta_cmd, dt);
    auto cmd_adj = apply_trim_scale(delta_cmd);
    // R4.4.3 — replace commands for jammed fins with their (clamped) jam
    // angle BEFORE the rate-limited dynamics. This lets the fin
    // physically traverse to the jam angle at its normal servo rate.
    apply_fin_jam(cmd_adj);

    for (int i = 0; i < n_actuators_; ++i) {
        // Explicit ideal design/SIL mode: no fabricated tiny time constant or
        // inflated nominal rate is involved.  Hard stops, trim/scale, jams,
        // and an explicitly injected per-fin rate fault still retain their
        // ordinary physical meaning.
        if (ideal_dynamics_) {
            Scalar target = cmd_adj[i];
            if (target > delta_max_) target = delta_max_;
            if (target < delta_min_) target = delta_min_;
            deflection_limited_[i] =
                (cmd_adj[i] > delta_max_ + EPS_DEFL) ||
                (cmd_adj[i] < delta_min_ - EPS_DEFL);

            if (fin_rate_max_overrides_[i].has_value()) {
                const Scalar max_change = *fin_rate_max_overrides_[i] * dt;
                const Scalar raw_change = target - delta_current_[i];
                Scalar change = raw_change;
                if (change > max_change) change = max_change;
                if (change < -max_change) change = -max_change;
                rate_limited_[i] =
                    std::fabs(raw_change) > (max_change + EPS_RATE);
                delta_current_[i] += change;
            } else {
                rate_limited_[i] = false;
                delta_current_[i] = target;
            }
            continue;
        }

        // J-FAULT.2.1C — per-fin rate cap (B.3 servo_rate_limited).
        // `effective_fin_rate_max(i)` returns the override when present,
        // else the shared nominal `rate_max_`. When no fault is armed
        // every fin returns `rate_max_` and `max_change` is identical to
        // the pre-J-FAULT.2.1C value (Rule #20 byte-exact baseline).
        const Scalar fin_max_change = effective_fin_rate_max(i) * dt;
        // First-order lag: alpha = 1 - exp(-dt/τ) = -expm1(-dt/τ)
        const Scalar alpha = -std::expm1(-dt / tau_for(i));
        const Scalar raw_change = alpha * (cmd_adj[i] - delta_current_[i]);

        Scalar change = raw_change;
        if (change > fin_max_change) change = fin_max_change;
        if (change < -fin_max_change) change = -fin_max_change;

        rate_limited_[i] = std::fabs(raw_change) > (fin_max_change + EPS_RATE);

        const Scalar new_pre_clip = delta_current_[i] + change;
        Scalar clipped = new_pre_clip;
        if (clipped > delta_max_) clipped = delta_max_;
        if (clipped < delta_min_) clipped = delta_min_;

        deflection_limited_[i] = (new_pre_clip > delta_max_ + EPS_DEFL) ||
                                 (new_pre_clip < delta_min_ - EPS_DEFL);

        delta_current_[i] = clipped;
    }
    return delta_current_;
}

std::vector<Scalar> ActuatorModel::get_feedback() const {
    if (encoder_resolution_rad_ <= 0.0) return delta_current_;
    std::vector<Scalar> out(n_actuators_);
    const Scalar q = encoder_resolution_rad_;
    for (int i = 0; i < n_actuators_; ++i) {
        out[i] = std::round(delta_current_[i] / q) * q;
    }
    return out;
}

// ---------------------------------------------------------------------------
// R4.4.3 — Fin jam disturbance surface
// ---------------------------------------------------------------------------
void ActuatorModel::validate_fin_index(int idx, const char* who) const {
    if (idx < 0 || idx >= n_actuators_) {
        std::ostringstream os;
        os << "ActuatorModel::" << who << ": fin index " << idx
           << " out of range [0, " << n_actuators_ << ").";
        JIHAD_THROW_OR_TRAP(std::out_of_range(os.str()));
    }
}

void ActuatorModel::jam_fin(int idx, Scalar angle_rad) {
    validate_fin_index(idx, "jam_fin");
    if (!std::isfinite(angle_rad)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ActuatorModel::jam_fin: angle_rad must be finite."));
    }
    // Clamp to physical limits so downstream deflection_limited flags
    // remain a truthful signal (no artificial saturation).
    Scalar target = angle_rad;
    if (target > delta_max_) target = delta_max_;
    if (target < delta_min_) target = delta_min_;
    fin_jammed_[idx] = true;
    fin_jam_angle_[idx] = target;
}

void ActuatorModel::release_fin(int idx) {
    validate_fin_index(idx, "release_fin");
    fin_jammed_[idx] = false;
    fin_jam_angle_[idx] = 0.0;
}

bool ActuatorModel::is_jammed(int idx) const {
    validate_fin_index(idx, "is_jammed");
    return fin_jammed_[idx];
}

Scalar ActuatorModel::jam_angle(int idx) const {
    validate_fin_index(idx, "jam_angle");
    return fin_jam_angle_[idx];
}

void ActuatorModel::apply_fin_jam(std::vector<Scalar>& cmd) const {
    for (int i = 0; i < n_actuators_; ++i) {
        if (fin_jammed_[i]) cmd[i] = fin_jam_angle_[i];
    }
}

// ---------------------------------------------------------------------------
// J-FAULT.2.1C — Per-fin rate cap override
// ---------------------------------------------------------------------------
void ActuatorModel::set_fin_rate_max(int idx, Scalar rate_max_rad_s) noexcept {
    // Silent no-op on invalid idx — the injector path is Pydantic-
    // validated upstream + the JIHAD_ASSERT in the injector ctor traps
    // earlier on host builds. Avoiding `throw` here keeps the method
    // `noexcept` so the injector's `apply()` (also noexcept) doesn't
    // need a try/catch (Rule #26 — no exception unwinding in the
    // per-tick path).
    if (idx < 0 || idx >= n_actuators_) return;
    // Defensive guard: rate caps must be > 0 + finite (a zero cap would
    // freeze the fin, which is B.1 servo_stuck's job, not B.3's). The
    // Pydantic boundary already enforces this; the guard is belt-and-
    // suspenders for native test callers.
    if (!std::isfinite(rate_max_rad_s) || rate_max_rad_s <= 0.0) return;
    fin_rate_max_overrides_[idx] = rate_max_rad_s;
}

void ActuatorModel::clear_fin_rate_max(int idx) noexcept {
    if (idx < 0 || idx >= n_actuators_) return;
    fin_rate_max_overrides_[idx] = std::nullopt;
}

Scalar ActuatorModel::effective_fin_rate_max(int idx) const noexcept {
    // Defensive: out-of-range returns the nominal so accidental callers
    // get sensible behaviour. The hot path in `update()` only ever calls
    // this with `idx ∈ [0, n_actuators_)` because the loop bound is
    // n_actuators_, so the guard is unreachable in practice.
    if (idx < 0 || idx >= n_actuators_) return rate_max_;
    const auto& slot = fin_rate_max_overrides_[idx];
    return slot.has_value() ? *slot : rate_max_;
}

// ===========================================================================
// ActuatorWithBacklash
// ===========================================================================
ActuatorWithBacklash::ActuatorWithBacklash(BacklashConfig config)
    : ActuatorModel(static_cast<ActuatorConfig>(config)) {
    backlash_ = coerce_vector_param(config.backlash, n_actuators_, "backlash", 0.0);
    if (config.backlash_in_degrees) {
        for (auto& b : backlash_) b *= 0.017453292519943295;
    }
    for (auto b : backlash_) {
        if (!std::isfinite(b)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "ActuatorWithBacklash: backlash must be finite."));
        }
        if (b < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "ActuatorWithBacklash: backlash must be non-negative."));
        }
    }
    play_state_.assign(n_actuators_, 0.0);
    motor_position_.assign(n_actuators_, 0.0);
}

std::vector<Scalar> ActuatorWithBacklash::update(
    const std::vector<Scalar>& delta_cmd, Scalar dt) {
    validate_cmd(delta_cmd, dt);
    auto cmd_adj = apply_trim_scale(delta_cmd);
    // R4.4.3 — jam override also applies to the backlash variant.
    apply_fin_jam(cmd_adj);

    std::vector<Scalar> new_motor(n_actuators_);
    for (int i = 0; i < n_actuators_; ++i) {
        // J-FAULT.2.1C — per-fin rate cap applies to the backlash
        // variant identically (the override lives on the base class,
        // both update() paths consult `effective_fin_rate_max(i)`).
        const Scalar fin_max_change = effective_fin_rate_max(i) * dt;
        const Scalar alpha = -std::expm1(-dt / tau_for(i));
        const Scalar raw_change = alpha * (cmd_adj[i] - motor_position_[i]);

        Scalar change = raw_change;
        if (change > fin_max_change) change = fin_max_change;
        if (change < -fin_max_change) change = -fin_max_change;

        rate_limited_[i] = std::fabs(raw_change) > (fin_max_change + EPS_RATE);
        new_motor[i] = motor_position_[i] + change;
    }

    // Step 2: traverse backlash zone, compute output position
    std::vector<Scalar> delta_new(n_actuators_);
    for (int i = 0; i < n_actuators_; ++i) {
        const Scalar half_b = backlash_[i] * 0.5;
        if (half_b <= 1e-12) {
            delta_new[i] = new_motor[i];
        } else {
            const Scalar motor_delta = new_motor[i] - motor_position_[i];
            const Scalar new_play = play_state_[i] + motor_delta;
            if (new_play > half_b) {
                const Scalar out_delta = new_play - half_b;
                delta_new[i] = delta_current_[i] + out_delta;
                play_state_[i] = half_b;
            } else if (new_play < -half_b) {
                const Scalar out_delta = new_play + half_b;
                delta_new[i] = delta_current_[i] + out_delta;
                play_state_[i] = -half_b;
            } else {
                delta_new[i] = delta_current_[i];
                play_state_[i] = new_play;
            }
        }
    }

    motor_position_ = new_motor;

    // Step 3: clip output to deflection limits
    for (int i = 0; i < n_actuators_; ++i) {
        const Scalar pre = delta_new[i];
        Scalar clipped = pre;
        if (clipped > delta_max_) clipped = delta_max_;
        if (clipped < delta_min_) clipped = delta_min_;
        deflection_limited_[i] =
            (pre > delta_max_ + EPS_DEFL) || (pre < delta_min_ - EPS_DEFL);
        delta_new[i] = clipped;
    }

    // Step 4: clip motor and reconcile play_state
    for (int i = 0; i < n_actuators_; ++i) {
        const Scalar half_b = backlash_[i] * 0.5;
        Scalar m = motor_position_[i];
        const Scalar lo = delta_min_ - half_b;
        const Scalar hi = delta_max_ + half_b;
        if (m < lo) m = lo;
        if (m > hi) m = hi;
        motor_position_[i] = m;

        Scalar p = motor_position_[i] - delta_new[i];
        if (p < -half_b) p = -half_b;
        if (p > half_b) p = half_b;
        play_state_[i] = p;
    }

    delta_current_ = delta_new;
    return delta_current_;
}

// ===========================================================================
// SecondOrderActuatorModel
// ===========================================================================
SecondOrderActuatorModel::SecondOrderActuatorModel(SecondOrderActuatorConfig config)
    : ActuatorModel(second_order_base_config(config)),
      delay_steps_(config.delay_steps),
      terminal_delay_steps_(
          config.terminal_delay_steps >= 0
              ? config.terminal_delay_steps
              : config.delay_steps),
      active_delay_steps_(config.delay_steps),
      delay_buffer_size_(config.delay_buffer_size),
      limit_position_derivative_only_(
          config.limit_position_derivative_only),
      hard_stop_enabled_(config.hard_stop_enabled),
      integration_mode_(config.integration_mode) {
    if (!std::isfinite(config.wn) || config.wn <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: wn must be finite and > 0."));
    }
    if (!std::isfinite(config.zeta_wn) || config.zeta_wn < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: zeta_wn must be finite and >= 0."));
    }
    if (config.n_actuators <= 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: n_actuators must be > 0."));
    }
    if (!std::isfinite(config.delta_max) ||
        !std::isfinite(config.delta_min) ||
        config.delta_min >= config.delta_max) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: delta_min must be finite and < delta_max."));
    }
    if (!std::isfinite(config.rate_max) || config.rate_max <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: rate_max must be finite and > 0."));
    }
    if (delay_steps_ < 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: delay_steps must be >= 0."));
    }
    const int max_delay_steps =
        std::max(delay_steps_, terminal_delay_steps_);
    if (config.terminal_delay_steps < -1) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: terminal_delay_steps must be >= -1."));
    }
    if (delay_buffer_size_ <= max_delay_steps) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: delay_buffer_size must exceed every "
            "configured delay tap."));
    }
    if (integration_mode_ ==
            SecondOrderIntegrationMode::LegacyGillOutputPhaseFifo &&
        !limit_position_derivative_only_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: legacy Gill output-phase FIFO requires "
            "position-derivative rate limiting."));
    }
    if (integration_mode_ !=
            SecondOrderIntegrationMode::ZeroOrderHoldPerUpdate &&
        integration_mode_ !=
            SecondOrderIntegrationMode::LegacyGillOutputPhaseFifo) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: unsupported integration mode."));
    }
    if (!std::isfinite(config.encoder_resolution_rad) ||
        config.encoder_resolution_rad < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SecondOrderActuatorModel: encoder_resolution_rad must be >= 0."));
    }

    // Per-fin τ scaling (matches actuator.py logic).
    if (!config.tau_servo_per_fin.empty() && config.tau_servo_nominal > 0.0) {
        const auto tau_arr = coerce_vector_param(
            config.tau_servo_per_fin, n_actuators_, "tau_servo_per_fin",
            config.tau_servo_nominal);
        wn_per_fin_.resize(n_actuators_);
        zeta_wn_per_fin_.resize(n_actuators_);
        for (int i = 0; i < n_actuators_; ++i) {
            const Scalar scale = config.tau_servo_nominal / tau_arr[i];
            wn_per_fin_[i] = config.wn * scale;
            zeta_wn_per_fin_[i] = config.zeta_wn * scale;
        }
    } else {
        wn_per_fin_.assign(n_actuators_, config.wn);
        zeta_wn_per_fin_.assign(n_actuators_, config.zeta_wn);
    }

    // tau_servo readout (best-effort scalar):
    const Scalar zeta = (config.wn > 0.0) ? (config.zeta_wn / config.wn) : 0.0;
    if (zeta > 0.0) {
        tau_servo_ = 1.0 / config.zeta_wn;
    } else {
        tau_servo_ = (config.wn > 0.0) ? 1.0 / config.wn : 0.05;
    }

    velocity_.assign(n_actuators_, 0.0);
    delay_buffers_.assign(n_actuators_, std::vector<Scalar>(delay_buffer_size_, 0.0));
    last_delayed_command_.assign(n_actuators_, 0.0);
    gill_position_derivative_.assign(n_actuators_, 0.0);
    gill_velocity_derivative_.assign(n_actuators_, 0.0);
    gill_aux_position_.assign(n_actuators_, 0.0);
    gill_aux_velocity_.assign(n_actuators_, 0.0);
}

std::vector<Scalar> SecondOrderActuatorModel::update(
    const std::vector<Scalar>& delta_cmd, Scalar dt) {
    validate_cmd(delta_cmd, dt);
    auto cmd_adj = apply_trim_scale(delta_cmd);
    apply_fin_jam(cmd_adj);

    // Reset saturation flags
    std::fill(rate_limited_.begin(), rate_limited_.end(), false);
    std::fill(deflection_limited_.begin(), deflection_limited_.end(), false);

    if (integration_mode_ ==
        SecondOrderIntegrationMode::LegacyGillOutputPhaseFifo) {
        // Exact Raj v4 call order:
        //   1. drkg4 calls f6dm273na() once before the outer loop, producing
        //      the derivative retained for the first Gill stage.
        //   2. om273na() executes once at the outer-step boundary and
        //      Outputs() shifts the command FIFO once (SUBSYS.CPP:593-795).
        //   3. drkg4 advances four Gill stages and calls f6dm273na() only to
        //      refresh derivatives; f6dm273na() does not shift the FIFO
        //      (SUBMATH.CPP:137-174, SUBSYS.CPP:248-482).
        // Thus the delayed command is fixed for all four derivative refreshes,
        // while stage zero deliberately consumes the derivative retained from
        // the previous boundary.
        const auto shift_fifo = [this, &cmd_adj]() {
            for (int i = 0; i < n_actuators_; ++i) {
                for (int j = delay_buffer_size_ - 1; j > 0; --j) {
                    delay_buffers_[i][j] = delay_buffers_[i][j - 1];
                }
                delay_buffers_[i][0] = cmd_adj[i];
            }
        };
        const auto update_derivatives = [this]() {
            for (int i = 0; i < n_actuators_; ++i) {
                const Scalar rate = effective_fin_rate_max(i);
                const Scalar raw_pos_dot = velocity_[i];
                Scalar pos_dot = raw_pos_dot;
                if (pos_dot > rate) pos_dot = rate;
                if (pos_dot < -rate) pos_dot = -rate;
                rate_limited_[i] =
                    rate_limited_[i] ||
                    std::fabs(raw_pos_dot) > rate + EPS_RATE;
                const Scalar delayed =
                    delay_buffers_[i][active_delay_steps_];
                last_delayed_command_[i] = delayed;
                gill_position_derivative_[i] = pos_dot;
                gill_velocity_derivative_[i] =
                    -Scalar{2.0} * zeta_wn_per_fin_[i] * velocity_[i] -
                    wn_per_fin_[i] * wn_per_fin_[i] * delta_current_[i] +
                    wn_per_fin_[i] * wn_per_fin_[i] * delayed;
            }
        };

        // drkg4 calls fun() once before its first outer step.  It computes the
        // initial derivative but has no FIFO side effect.
        if (!gill_initialized_) {
            update_derivatives();
            gill_initialized_ = true;
        }

        // om273na()->Outputs() executes once before the four Gill stages.
        shift_fifo();

        constexpr std::array<Scalar, 4> a{
            Scalar{0.5}, Scalar{0.2928932188134525},
            Scalar{1.707106781186547}, Scalar{0.1666666666666667}};
        constexpr std::array<Scalar, 4> b{
            Scalar{2.0}, Scalar{1.0}, Scalar{1.0}, Scalar{2.0}};
        constexpr std::array<Scalar, 4> c{
            Scalar{0.5}, Scalar{0.2928932188134525},
            Scalar{1.707106781186547}, Scalar{0.5}};
        std::fill(gill_aux_position_.begin(), gill_aux_position_.end(),
                  Scalar{0});
        std::fill(gill_aux_velocity_.begin(), gill_aux_velocity_.end(),
                  Scalar{0});
        for (std::size_t stage = 0; stage < a.size(); ++stage) {
            for (int i = 0; i < n_actuators_; ++i) {
                const Scalar r1_position =
                    dt * gill_position_derivative_[i];
                const Scalar r2_position =
                    a[stage] *
                    (r1_position -
                     b[stage] * gill_aux_position_[i]);
                delta_current_[i] += r2_position;
                gill_aux_position_[i] +=
                    Scalar{3.0} * r2_position - c[stage] * r1_position;

                const Scalar r1_velocity =
                    dt * gill_velocity_derivative_[i];
                const Scalar r2_velocity =
                    a[stage] *
                    (r1_velocity -
                     b[stage] * gill_aux_velocity_[i]);
                velocity_[i] += r2_velocity;
                gill_aux_velocity_[i] +=
                    Scalar{3.0} * r2_velocity - c[stage] * r1_velocity;
            }
            update_derivatives();
        }

        if (hard_stop_enabled_) {
            for (int i = 0; i < n_actuators_; ++i) {
                const Scalar pre = delta_current_[i];
                if (delta_current_[i] > delta_max_) {
                    delta_current_[i] = delta_max_;
                } else if (delta_current_[i] < delta_min_) {
                    delta_current_[i] = delta_min_;
                }
                deflection_limited_[i] =
                    pre > delta_max_ + EPS_DEFL ||
                    pre < delta_min_ - EPS_DEFL;
                if ((delta_current_[i] >= delta_max_ &&
                     velocity_[i] > Scalar{0}) ||
                    (delta_current_[i] <= delta_min_ &&
                     velocity_[i] < Scalar{0})) {
                    velocity_[i] = Scalar{0};
                }
            }
            update_derivatives();
        }
        return delta_current_;
    }

    // Read delayed command from shift register
    std::vector<Scalar> delayed_cmd(n_actuators_);
    for (int i = 0; i < n_actuators_; ++i) {
        delayed_cmd[i] = delay_buffers_[i][active_delay_steps_];
    }
    last_delayed_command_ = delayed_cmd;

    std::vector<Scalar> new_position(n_actuators_);
    std::vector<Scalar> new_velocity(n_actuators_);

    for (int i = 0; i < n_actuators_; ++i) {
        const Scalar wn_i = wn_per_fin_[i];
        const Scalar zeta_wn_i = zeta_wn_per_fin_[i];
        const Scalar zeta_i = (wn_i > 0.0) ? (zeta_wn_i / wn_i) : 0.0;
        const Scalar u_i = delayed_cmd[i];
        const Scalar d0 = delta_current_[i] - u_i;
        const Scalar v0 = velocity_[i];

        Scalar new_pos_i = u_i;
        Scalar new_vel_i = 0.0;

        if (limit_position_derivative_only_) {
            // Raj BL5T1 semantics (SUBSYS.CPP:387-405): the slew ceiling
            // limits d(delta)/dt, while the velocity state continues to obey
            // the second-order ODE.  Integrate that nonlinear system with a
            // fixed four-stage RK4 step; the surrounding simulator is also
            // fixed-step RK4, so no adaptive/event-dependent work enters the
            // hot path.
            const Scalar rate = effective_fin_rate_max(i);
            const auto derivative =
                [wn_i, zeta_wn_i, u_i, rate](Scalar pos, Scalar vel) {
                    Scalar pos_dot = vel;
                    if (pos_dot > rate) pos_dot = rate;
                    if (pos_dot < -rate) pos_dot = -rate;
                    const Scalar vel_dot =
                        -Scalar{2.0} * zeta_wn_i * vel -
                        wn_i * wn_i * pos + wn_i * wn_i * u_i;
                    return std::array<Scalar, 2>{pos_dot, vel_dot};
                };
            const Scalar p0 = delta_current_[i];
            const auto k1 = derivative(p0, v0);
            const auto k2 = derivative(
                p0 + Scalar{0.5} * dt * k1[0],
                v0 + Scalar{0.5} * dt * k1[1]);
            const auto k3 = derivative(
                p0 + Scalar{0.5} * dt * k2[0],
                v0 + Scalar{0.5} * dt * k2[1]);
            const auto k4 = derivative(
                p0 + dt * k3[0], v0 + dt * k3[1]);
            new_pos_i =
                p0 + (dt / Scalar{6.0}) *
                         (k1[0] + Scalar{2.0} * k2[0] +
                          Scalar{2.0} * k3[0] + k4[0]);
            new_vel_i =
                v0 + (dt / Scalar{6.0}) *
                         (k1[1] + Scalar{2.0} * k2[1] +
                          Scalar{2.0} * k3[1] + k4[1]);
            rate_limited_[i] =
                std::fabs(v0) > rate + EPS_RATE ||
                std::fabs(k2[0]) >= rate - EPS_RATE ||
                std::fabs(k3[0]) >= rate - EPS_RATE ||
                std::fabs(k4[0]) >= rate - EPS_RATE;
        } else if (zeta_i > 1.0 - 1e-6) {
            const Scalar disc = zeta_i * zeta_i - 1.0;
            if (disc < 1e-12) {
                // Critically damped: s1 = s2 = -ωₙ
                const Scalar c1 = d0;
                const Scalar c2 = v0 + wn_i * d0;
                const Scalar e = std::exp(-wn_i * dt);
                new_pos_i = (c1 + c2 * dt) * e + u_i;
                new_vel_i = (c2 - wn_i * c1 - wn_i * c2 * dt) * e;
            } else {
                // Overdamped
                const Scalar sqrt_disc = std::sqrt(disc);
                const Scalar s1 = -zeta_i * wn_i + wn_i * sqrt_disc;
                const Scalar s2 = -zeta_i * wn_i - wn_i * sqrt_disc;
                const Scalar ds = s1 - s2;
                Scalar c1{};
                Scalar c2{};
                if (std::fabs(ds) > 1e-12) {
                    c1 = (v0 - s2 * d0) / ds;
                    c2 = d0 - c1;
                } else {
                    c1 = d0;
                    c2 = 0.0;
                }
                const Scalar e1 = std::exp(s1 * dt);
                const Scalar e2 = std::exp(s2 * dt);
                new_pos_i = c1 * e1 + c2 * e2 + u_i;
                new_vel_i = c1 * s1 * e1 + c2 * s2 * e2;
            }
        } else {
            // Underdamped: ωd = ωₙ √(1 - ζ²)
            const Scalar wd_i = wn_i * std::sqrt(1.0 - zeta_i * zeta_i);
            const Scalar sigma_i = zeta_i * wn_i;
            const Scalar A = d0;
            const Scalar B = (wd_i > 1e-12) ? (v0 + sigma_i * d0) / wd_i : 0.0;
            const Scalar e_sigma = std::exp(-sigma_i * dt);
            const Scalar cos_wd = std::cos(wd_i * dt);
            const Scalar sin_wd = std::sin(wd_i * dt);
            new_pos_i = e_sigma * (A * cos_wd + B * sin_wd) + u_i;
            new_vel_i = e_sigma * ((-sigma_i * A + wd_i * B) * cos_wd +
                                   (-sigma_i * B - wd_i * A) * sin_wd);
        }

        // Rate limit
        if (!limit_position_derivative_only_) {
            const Scalar rate = effective_fin_rate_max(i);
            if (std::fabs(new_vel_i) > rate) {
                new_vel_i = (new_vel_i > 0.0) ? rate : -rate;
                rate_limited_[i] = true;
            }
        }
        new_position[i] = new_pos_i;
        new_velocity[i] = new_vel_i;
    }

    if (hard_stop_enabled_) {
        // Deflection limits
        for (int i = 0; i < n_actuators_; ++i) {
            const Scalar pre = new_position[i];
            Scalar clipped = pre;
            if (clipped > delta_max_) clipped = delta_max_;
            if (clipped < delta_min_) clipped = delta_min_;
            deflection_limited_[i] =
                (pre > delta_max_ + EPS_DEFL) ||
                (pre < delta_min_ - EPS_DEFL);
            new_position[i] = clipped;
        }

        // Hard-stop velocity zeroing
        for (int i = 0; i < n_actuators_; ++i) {
            if (new_position[i] >= delta_max_ && new_velocity[i] > 0.0) {
                new_velocity[i] = 0.0;
            } else if (
                new_position[i] <= delta_min_ && new_velocity[i] < 0.0) {
                new_velocity[i] = 0.0;
            }
        }
    }

    velocity_ = new_velocity;
    delta_current_ = new_position;

    // Shift delay buffers (newest at index 0)
    for (int i = 0; i < n_actuators_; ++i) {
        for (int j = delay_buffer_size_ - 1; j > 0; --j) {
            delay_buffers_[i][j] = delay_buffers_[i][j - 1];
        }
        delay_buffers_[i][0] = cmd_adj[i];
    }

    return delta_current_;
}

}  // namespace jihad::dynamics
