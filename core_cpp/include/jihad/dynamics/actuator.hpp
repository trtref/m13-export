// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/actuator.hpp — Servo / TVC actuator dynamics.
//
// Parity with 6DOF_v4_pure/dynamics/actuator.py.  Three model variants:
//
//   1. ActuatorModel             — first-order lag, rate + deflection limits,
//                                   per-fin τ, encoder quantization.
//   2. ActuatorWithBacklash      — first-order lag + mechanical backlash zone.
//   3. SecondOrderActuatorModel  — exact 2nd-order ODE solution
//                                   (under/critical/over-damped) + transport
//                                   delay buffer + rate/limit hard stops.
//
// All three use the same vector dimension n_actuators and share the same
// public interface: update(delta_cmd, dt) → new fin angles, get_feedback()
// → encoder-quantized output, and saturation flags.

#pragma once

#include "jihad/common/types.hpp"

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// First-order ActuatorModel config / state
// ---------------------------------------------------------------------------
struct ActuatorConfig {
    // Either tau_servo (scalar; same τ for all fins) OR tau_servo_per_fin
    // (one value per fin).  Use ≤0 to mean "unset" — the per-fin array wins
    // if it is non-empty.
    Scalar tau_servo = 0.025;                  // s
    std::vector<Scalar> tau_servo_per_fin;     // optional per-fin override

    int n_actuators = 4;

    Scalar delta_max = 15.0 * 0.017453292519943295;   // rad (default ±15°)
    Scalar delta_min = -15.0 * 0.017453292519943295;
    Scalar rate_max = 300.0 * 0.017453292519943295;   // rad/s (default 300°/s)

    // Encoder quantization (rad).  Internal state remains exact.
    Scalar encoder_resolution_rad = 0.0;

    // Design/SIL-only ideal actuator mode.  The command is applied in the
    // same tick (after trim/scale and hard-stop clamping), while the ordinary
    // first-order lag and nominal slew-rate limiter are bypassed.  Keeping
    // this as an explicit mode avoids pretending that a tiny tau / enormous
    // rate is a physical servo.  Flight hardware selection remains a separate
    // Stage-6 concern; production configs leave this false.
    bool ideal_dynamics = false;

    // Per-fin trim and scale (broadcast from scalar if size==1, else size==n).
    std::vector<Scalar> delta_trim;       // empty → zeros(n)
    std::vector<Scalar> delta_scale;      // empty → ones(n)
};

// ---------------------------------------------------------------------------
// First-order servo model
// ---------------------------------------------------------------------------
class ActuatorModel {
   public:
    explicit ActuatorModel(ActuatorConfig config);
    virtual ~ActuatorModel() = default;

    // Step the actuators forward by dt with commanded deflections.  Returns
    // the new (post-saturation, post-rate-limit) fin angles.
    virtual std::vector<Scalar> update(const std::vector<Scalar>& delta_cmd,
                                       Scalar dt);

    // Encoder-quantized fin positions (what observer sees via CAN feedback).
    std::vector<Scalar> get_feedback() const;

    // Read-only state
    const std::vector<Scalar>& delta_current() const noexcept { return delta_current_; }
    const std::vector<bool>& rate_limited() const noexcept { return rate_limited_; }
    const std::vector<bool>& deflection_limited() const noexcept {
        return deflection_limited_;
    }

    int n_actuators() const noexcept { return n_actuators_; }
    Scalar delta_max() const noexcept { return delta_max_; }
    Scalar delta_min() const noexcept { return delta_min_; }
    Scalar rate_max() const noexcept { return rate_max_; }
    Scalar encoder_resolution_rad() const noexcept { return encoder_resolution_rad_; }
    bool ideal_dynamics() const noexcept { return ideal_dynamics_; }

    // True when per-fin τ is in use (vs shared scalar τ).
    bool has_per_fin_tau() const noexcept { return tau_servo_per_fin_.size() > 0; }
    const std::vector<Scalar>& tau_servo_per_fin() const noexcept {
        return tau_servo_per_fin_;
    }
    Scalar tau_servo_scalar() const noexcept { return tau_servo_scalar_; }

    // ----- Fin-jam physics hook (fault injection) -------------------------
    // Force fin ``idx`` to target ``angle_rad`` regardless of incoming
    // commands. Rate-limit + position-limit logic still apply, so the
    // fin physically traverses to ``angle_rad`` at its normal rate and
    // then stays there until ``release_fin(idx)``. The jam-angle is
    // clamped to ``[delta_min, delta_max]`` so the limiter flags stay
    // honest. Throws ``std::out_of_range`` if ``idx`` is not in
    // ``[0, n_actuators)``. Re-jamming updates the angle in place.
    // @req SR-PHYS-DIST-003
    void jam_fin(int idx, Scalar angle_rad);

    // Clear the jam on fin ``idx`` so commands drive it again.
    // Idempotent (noop if the fin was not jammed). Throws
    // ``std::out_of_range`` if ``idx`` is not in ``[0, n_actuators)``.
    // @req SR-PHYS-DIST-003
    void release_fin(int idx);

    // True iff fin ``idx`` is currently jammed.
    // @req SR-PHYS-DIST-003
    bool is_jammed(int idx) const;

    // Jam angle (rad, clamped to deflection limits) for fin ``idx``. If
    // the fin is not jammed the value is zero.
    // @req SR-PHYS-DIST-003
    Scalar jam_angle(int idx) const;

    // Full per-fin jam masks (copies). Used by tests + telemetry / UI.
    const std::vector<bool>& fin_jammed_mask() const noexcept { return fin_jammed_; }
    const std::vector<Scalar>& fin_jam_angles() const noexcept { return fin_jam_angle_; }

    // ----- J-FAULT.2.1C — Per-fin rate cap override --------------------
    //
    // The model has a single nominal `rate_max_` shared by every fin
    // (set from `ActuatorConfig::rate_max`). The B.3 servo_rate_limited
    // fault needs to throttle ONE fin only — keep the others at the
    // nominal. The override is a `std::optional<Scalar>` per fin: when
    // present, `effective_fin_rate_max(idx)` returns it; when absent
    // (the default for all fins at construction + after `reset()`), the
    // shared `rate_max_` wins. The injector calls `set_fin_rate_max`
    // once at activation time and `clear_fin_rate_max` once on
    // `ActuatorFaultManager::reset()` so the next Monte Carlo trial
    // starts with the nominal restored.
    //
    // Bounds-checked: throws `std::out_of_range` on invalid `idx` —
    // same pattern as `jam_fin`. The override value itself is only
    // sanity-checked (must be > 0 + finite); the Pydantic boundary
    // already enforces this so the C++ guards are belt-and-suspenders.
    //
    // @req SR-FAULT-INJECTOR-ACTUATOR-001
    void set_fin_rate_max(int idx, Scalar rate_max_rad_s) noexcept;

    // Clear the per-fin override on fin `idx` so the nominal `rate_max_`
    // wins again. Idempotent (no-op if the fin had no override).
    // Bounds-checked but `noexcept`: out-of-range is silently a no-op
    // (the injector path is the only legitimate caller and the cfg's
    // fin_idx has already been Pydantic-validated upstream).
    // @req SR-FAULT-INJECTOR-ACTUATOR-001
    void clear_fin_rate_max(int idx) noexcept;

    // Effective per-tick rate ceiling for fin `idx` (rad/s). Returns the
    // override when present, else the shared nominal `rate_max_`. Used
    // by `update()` to compute per-fin `max_change = effective * dt`.
    // @req SR-FAULT-INJECTOR-ACTUATOR-001
    Scalar effective_fin_rate_max(int idx) const noexcept;

   protected:
    int n_actuators_;
    Scalar tau_servo_scalar_;                  // used when per-fin not set
    std::vector<Scalar> tau_servo_per_fin_;    // empty → use scalar
    Scalar delta_max_;
    Scalar delta_min_;
    Scalar rate_max_;
    Scalar encoder_resolution_rad_;
    bool ideal_dynamics_;
    std::vector<Scalar> delta_trim_;
    std::vector<Scalar> delta_scale_;

    std::vector<Scalar> delta_current_;
    std::vector<bool> rate_limited_;
    std::vector<bool> deflection_limited_;

    // R4.4.3 — per-fin jam mask + target angle (body frame, rad).
    std::vector<bool> fin_jammed_;
    std::vector<Scalar> fin_jam_angle_;

    // J-FAULT.2.1C — per-fin rate-cap override (rad/s). std::nullopt =
    // use the shared nominal `rate_max_`. Sized to n_actuators_ at
    // construction, every entry is `std::nullopt` (clean state) and
    // `reset()` re-fills with `std::nullopt` for Monte Carlo
    // independence. The B.3 servo_rate_limited fault is the only
    // legitimate writer; the model treats the override as data.
    std::vector<std::optional<Scalar>> fin_rate_max_overrides_;

    // Helpers
    Scalar tau_for(int i) const {
        return tau_servo_per_fin_.empty() ? tau_servo_scalar_
                                          : tau_servo_per_fin_[i];
    }
    void validate_cmd(const std::vector<Scalar>& cmd, Scalar dt) const;
    std::vector<Scalar> apply_trim_scale(const std::vector<Scalar>& cmd) const;
    // R4.4.3 helper — overwrite jammed components in-place with their
    // clamped jam angle. Called after trim/scale so the jam target
    // bypasses the operator-commanded trim.
    void apply_fin_jam(std::vector<Scalar>& cmd) const;
    // R4.4.3 helper — bounds-check fin index, throw if out of range.
    void validate_fin_index(int idx, const char* who) const;
};

// ---------------------------------------------------------------------------
// Backlash variant (extends ActuatorModel)
// ---------------------------------------------------------------------------
struct BacklashConfig : public ActuatorConfig {
    // Per-fin backlash (rad).  Scalar broadcast supported (size==0 or 1 →
    // applied to all fins).  units="deg" indicates the input is in degrees
    // and will be converted at construction.
    std::vector<Scalar> backlash;
    bool backlash_in_degrees = false;
};

class ActuatorWithBacklash : public ActuatorModel {
   public:
    explicit ActuatorWithBacklash(BacklashConfig config);

    std::vector<Scalar> update(const std::vector<Scalar>& delta_cmd,
                               Scalar dt) override;

    const std::vector<Scalar>& backlash() const noexcept { return backlash_; }
    const std::vector<Scalar>& play_state() const noexcept { return play_state_; }
    const std::vector<Scalar>& motor_position() const noexcept {
        return motor_position_;
    }

   private:
    std::vector<Scalar> backlash_;
    std::vector<Scalar> play_state_;
    std::vector<Scalar> motor_position_;
};

// ---------------------------------------------------------------------------
// Second-order servo model (exact ODE solution + transport delay)
// ---------------------------------------------------------------------------
enum class SecondOrderIntegrationMode : std::uint8_t {
    // Generic modern behaviour: the FIFO shifts once per actuator update and
    // the ODE sees one zero-order-held delayed command for the full step.
    ZeroOrderHoldPerUpdate = 0,
    // Raj v4 behaviour: Outputs() shifts the FIFO once at the outer-step
    // boundary, then the servo state advances through the four Gill stages
    // while that delayed command is held (SUBSYS.CPP::om273na and
    // SUBMATH.CPP::drkg4).
    LegacyGillOutputPhaseFifo = 1,
};

struct SecondOrderActuatorConfig {
    Scalar wn = 0.0;          // rad/s, REQUIRED (must be > 0)
    Scalar zeta_wn = 0.0;     // damping × ωₙ, REQUIRED (≥ 0)

    // Optional per-fin τ scaling (matches the same logic as ActuatorModel:
    // if both tau_servo and tau_servo_per_fin are provided, scale wn and
    // zeta_wn per-fin so wn_i / wn_nom = τ_nom / τ_i).
    Scalar tau_servo_nominal = 0.0;            // 0 → no per-fin scaling
    std::vector<Scalar> tau_servo_per_fin;     // empty → no per-fin

    int n_actuators = 4;
    Scalar delta_max;     // REQUIRED
    Scalar delta_min;     // REQUIRED
    Scalar rate_max;      // REQUIRED

    Scalar encoder_resolution_rad = 0.0;

    int delay_steps = 0;          // REQUIRED
    // Optional phase-dependent FIFO tap.  A negative value means "use
    // delay_steps in every phase".  The simulator selects this tap only when
    // FlightPhase::Terminal is active; first-order actuators are unaffected.
    int terminal_delay_steps = -1;
    int delay_buffer_size = 1;    // REQUIRED, must be > delay_steps

    // The generic second-order model historically clipped the velocity state
    // itself.  Some legacy laws (including Raj BL5T1) instead leave the
    // velocity state dynamic and clip only d(position)/dt.  Keep both
    // behaviours explicit so a catalog cannot silently select the wrong
    // differential equation.
    bool limit_position_derivative_only = false;
    // True for a physical hard stop.  Raj BL5T1 clips the *commanded fins* in
    // Outputs() but does not clip the actuator position state in SUBSYS.CPP,
    // so its catalog profile sets this false and keeps command limiting in the
    // control/output layer where the source places it.
    bool hard_stop_enabled = true;
    SecondOrderIntegrationMode integration_mode =
        SecondOrderIntegrationMode::ZeroOrderHoldPerUpdate;

    std::vector<Scalar> delta_trim;
    std::vector<Scalar> delta_scale;
};

class SecondOrderActuatorModel : public ActuatorModel {
   public:
    explicit SecondOrderActuatorModel(SecondOrderActuatorConfig config);

    std::vector<Scalar> update(const std::vector<Scalar>& delta_cmd,
                               Scalar dt) override;

    const std::vector<Scalar>& velocity() const noexcept { return velocity_; }
    const std::vector<Scalar>& wn_per_fin() const noexcept { return wn_per_fin_; }
    const std::vector<Scalar>& zeta_wn_per_fin() const noexcept {
        return zeta_wn_per_fin_;
    }
    Scalar tau_servo() const noexcept { return tau_servo_; }
    // Configured non-terminal FIFO tap (backward-compatible readout).
    int delay_steps() const noexcept { return delay_steps_; }
    int terminal_delay_steps() const noexcept { return terminal_delay_steps_; }
    int active_delay_steps() const noexcept { return active_delay_steps_; }
    bool limit_position_derivative_only() const noexcept {
        return limit_position_derivative_only_;
    }
    bool hard_stop_enabled() const noexcept { return hard_stop_enabled_; }
    SecondOrderIntegrationMode integration_mode() const noexcept {
        return integration_mode_;
    }
    const std::vector<Scalar>& last_delayed_command() const noexcept {
        return last_delayed_command_;
    }

    // Called by Simulator immediately before update().  This only changes the
    // FIFO tap; it does not clear or shift the buffer, so the transition is
    // deterministic and preserves command history.
    void set_terminal_mode(bool terminal) noexcept {
        active_delay_steps_ = terminal ? terminal_delay_steps_ : delay_steps_;
    }

   private:
    std::vector<Scalar> wn_per_fin_;
    std::vector<Scalar> zeta_wn_per_fin_;
    int delay_steps_;
    int terminal_delay_steps_;
    int active_delay_steps_;
    int delay_buffer_size_;
    bool limit_position_derivative_only_;
    bool hard_stop_enabled_;
    SecondOrderIntegrationMode integration_mode_;
    Scalar tau_servo_;     // for compatibility readout

    std::vector<Scalar> velocity_;
    std::vector<std::vector<Scalar>> delay_buffers_;
    std::vector<Scalar> last_delayed_command_;
    bool gill_initialized_ = false;
    std::vector<Scalar> gill_position_derivative_;
    std::vector<Scalar> gill_velocity_derivative_;
    // Pre-sized Gill work vectors.  They are reset in-place on every update
    // so the legacy branch performs no per-tick heap allocation.
    std::vector<Scalar> gill_aux_position_;
    std::vector<Scalar> gill_aux_velocity_;
};

// ---------------------------------------------------------------------------
// Free helper exposed for unit testing — broadcast / validate a vector param.
// Mirrors _coerce_vector_param() in actuator.py.
// ---------------------------------------------------------------------------
std::vector<Scalar> coerce_vector_param(const std::vector<Scalar>& value,
                                        int n,
                                        const char* name,
                                        Scalar default_value);

}  // namespace jihad::dynamics
