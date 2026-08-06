/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/propulsion.hpp — Solid/liquid motor propulsion model.
//
// Parity with 6DOF_v4_pure/dynamics/propulsion.py (AdvancedPropulsionModel).
//
// Provides altitude-corrected thrust, mass flow, and Isp from a pre-loaded
// thrust curve. Supports multi-stage timing via stage_start_time.
//
// File-loading (CSV/.H/etc.) and table normalization are intentionally kept
// in Python — the C++ class takes already-normalized arrays. This keeps the
// runtime path bit-exact and the on-target memory footprint tight.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/propulsion_source.hpp"  // IPropulsionSource + ThrustResult

#include <algorithm>
#include <cmath>  // std::isfinite — J-FAULT.3.1 burn_terminator NaN guard
#include <optional>
#include <stdexcept>
#include <tuple>  // J-FAULT.3.2 thrust_scale_override (t_start, t_end, scale)
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding MotorOnMode requires:
//   - propulsion.cpp motor-on branch + mass-flow integration logic
//   - test_propulsion.cpp + presets.py decoding
//   - DAL B reviewer pass (drives burnout/separation timing — Rule #41)
// Rationale: 2 modes cover the canonical motor-on detection strategies
// — time-window (preset depletion time) vs thrust-threshold (live
// thrust above floor). A new value = new burn-monitoring strategy
// requiring new physics.
enum class MotorOnMode {
    Time,    // motor_on while 0 ≤ t_stage < depletion_time
    Thrust,  // motor_on while thrust_base > threshold
};

struct PropulsionConfig {
    bool unpowered = false;          // true → motor_type == "none"
    Scalar stage_start_time = 0.0;   // s, t_curve = t_sim - stage_start_time
    Scalar burn_time_scale = 1.0;    // applied at construction (time *= k, thrust /= k)
    Scalar thrust_scale = 1.0;       // runtime multiplier (Isp-preserving when scale_mass_flow_with_thrust)
    bool scale_mass_flow_with_thrust = true;
    Scalar propellant_mass = 238.0;  // kg

    // Altitude correction: F_alt = F_base + (P_ref - P_amb) * A_exit
    Scalar nozzle_exit_area = 0.0;     // m²
    Scalar reference_pressure = 101325.0;  // Pa (sea level by default)
    // If user did not set explicitly, we default to (nozzle_exit_area > 0).
    std::optional<bool> altitude_correction_enabled;

    // Motor-on detection
    MotorOnMode motor_on_mode = MotorOnMode::Time;
    // -1 → auto (max(1N, 1e-3 * max_thrust)); else explicit override.
    Scalar motor_on_thrust_threshold = -1.0;
    Scalar calibration_thrust_threshold = 100.0;

    // J-MC.PROPULSION.1 — Monte Carlo dispersion multipliers (Phase 17 N full)
    //
    // These two multipliers model trial-level engine performance dispersion
    // for Monte Carlo studies. They are NO-OP at default (1.0), so adding
    // them is bit-exact for every existing call site (Rule #20).
    //
    // isp_multiplier (dimensionless, default 1.0):
    //   Scales thrust ONLY; mass_flow is left unchanged. Because
    //   Isp = F / (m_dot · g0), holding m_dot constant while scaling F
    //   directly maps the multiplier to an effective specific-impulse
    //   change (multiplier = 1.05 → +5% Isp). This is the simplest model
    //   the operator can author from a wizard knob; it is NOT the full
    //   thermodynamic story — see Rule #34 / APPROXIMATION_REGISTRY.yaml
    //   for the documented chamber-pressure-coupling we are NOT modelling.
    //
    // burn_duration_multiplier (dimensionless, default 1.0):
    //   Gates BOTH thrust and mass_flow to zero (motor_on=false) once the
    //   stage clock crosses `burn_time_ * burn_duration_multiplier`.
    //   * multiplier < 1.0 → motor cut short (early flame-out variant —
    //     reduces total impulse compared to nominal).
    //   * multiplier > 1.0 → gate moves later; curve still follows the
    //     pre-loaded thrust_data (which itself goes to zero past
    //     depletion_time), so no thrust is fabricated past data.
    //   * multiplier == 1.0 → no gate is applied (legacy bit-exact path).
    Scalar isp_multiplier = 1.0;
    Scalar burn_duration_multiplier = 1.0;
};

// ---------------------------------------------------------------------------
// `ThrustResult` (the get_thrust() output) now lives in thrust_result.hpp,
// re-exported here transitively via propulsion_source.hpp so every existing
// `#include "jihad/dynamics/propulsion.hpp"` user is unaffected (J-PROP.A.1).
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// PropulsionModel — static pre-loaded thrust curve. Implements
// IPropulsionSource (J-PROP.A.2): evaluate() is a throttle-ignoring lookup
// that reproduces get_thrust() bit-for-bit, so legacy presets stay bit-exact
// (Rule #20). advance() is a no-op (the curve is stateless).
// ---------------------------------------------------------------------------
class PropulsionModel : public IPropulsionSource {
   public:
    static constexpr Scalar P_SEA_LEVEL = 101325.0;
    static constexpr Scalar G0 = 9.80665;

    // Powered constructor — arrays must be sorted, deduplicated, and have
    // size ≥ 2.  mass_flow_data is optional; if absent and unpowered=false,
    // a thrust-proportional curve is auto-generated to conserve propellant
    // mass: ∫mdot dt = propellant_mass.
    PropulsionModel(std::vector<Scalar> time_data,
                    std::vector<Scalar> thrust_data,
                    std::optional<std::vector<Scalar>> mass_flow_data,
                    PropulsionConfig config);

    // Convenience: unpowered stage (no thrust, dummy 2-point curve at zero).
    static PropulsionModel make_unpowered(PropulsionConfig config);

    // ----- Runtime -----------------------------------------------------------
    [[nodiscard]] ThrustResult get_thrust(Scalar t,
                            std::optional<Scalar> ambient_pressure = std::nullopt) const;

    // Remaining solid propellant derived from the same mass-flow curve used
    // by get_thrust().  This is the authoritative analytical depletion
    // surface for runtime simulation and design-time stage coordinators:
    // callers must not infer
    // propellant mass from elapsed/depletion time because a non-uniform
    // thrust or explicit mdot curve is generally not linear in time.
    //
    // `t` is mission time (the same clock accepted by get_thrust); the
    // configured stage_start_time is removed internally.  At the nominal
    // curve endpoint the result reconciles to zero, matching the Simulator's
    // nominal depletion-boundary contract.  Runtime mass-flow scaling keeps
    // the actual integrated residual instead.
    [[nodiscard]] Scalar propellant_mass_remaining(Scalar t) const;

    // ----- IPropulsionSource (J-PROP.A.2) -----------------------------------
    // A static curve is throttle-independent: evaluate() forwards to
    // get_thrust(in.t_s, in.ambient_pressure_Pa) — bit-exact with the legacy
    // call site (Rule #20). advance() inherits the base no-op (stateless).
    //
    // J-FAULT.3.1 — when the operator has armed a C.1 flameout fault,
    // `burn_terminator_s_` is set to a finite t. We honour it here by
    // returning a zero ThrustResult once the motor clock crosses the
    // terminator. The default (no override) keeps the curve bit-exact
    // for legacy callers (Rule #20).
    [[nodiscard]] ThrustResult evaluate(const PropulsionInputs& in) const override {
        if (burn_terminator_s_.has_value() && in.t_s >= *burn_terminator_s_) {
            return {0.0, 0.0, 0.0, 0.0, 0.0, /*motor_on=*/false};
        }
        // J-MC.PROPULSION.1 — burn_duration_multiplier gate (Phase 17 N full).
        // Applied BEFORE the curve lookup so a shortened burn skips the
        // rest of the evaluation (matches the existing burn_terminator
        // short-circuit shape). Guard with `!= 1.0` so the default path
        // is byte-identical to pre-change behaviour (Rule #20).
        if (config_.burn_duration_multiplier != 1.0) {
            const Scalar t_stage = in.t_s - config_.stage_start_time;
            const Scalar effective_burn_s =
                burn_time_ * config_.burn_duration_multiplier;
            if (t_stage > effective_burn_s) {
                return {0.0, 0.0, 0.0, 0.0, 0.0, /*motor_on=*/false};
            }
        }
        ThrustResult res = get_thrust(in.t_s, in.ambient_pressure_Pa);
        // J-FAULT.3.2 (C.2/C.3) — apply thrust scale override when active.
        // Scale BOTH thrust AND mass_flow by the same factor so Isp =
        // F / (m_dot · g0) is preserved (the operator authored an
        // engine-performance perturbation, not a propellant chemistry
        // change). The window is [t_start_s, t_end_s]; t_end_s == 0 means
        // "persistent for the rest of the burn" (matches the C.7
        // combustion_instability t_end_s sentinel for wire-contract
        // consistency).
        if (thrust_scale_override_.has_value()) {
            const auto& ov = *thrust_scale_override_;
            const Scalar t_start = std::get<0>(ov);
            const Scalar t_end = std::get<1>(ov);
            const Scalar scale = std::get<2>(ov);
            if (in.t_s >= t_start && (t_end == 0.0 || in.t_s <= t_end)) {
                res.thrust *= scale;
                res.mass_flow *= scale;
                // Isp = F / (m_dot · g0) — preserved because both
                // numerator + denominator scale by the same factor.
                // (We do NOT mutate res.isp here; it's the same value
                // get_thrust returns.)
            }
        }
        // J-FAULT.3.3 (C.5) — Isp degradation (nozzle burn-through).
        // Linear accumulating thrust loss after `t_start_s`. The
        // cumulative drop is clamped at [0, 0.99] (engine never
        // produces less than 1% nominal — the model breaks beyond
        // that because pintle/throat structural collapse is a
        // different physics regime). Scale BOTH thrust + mass_flow
        // by `(1 - cumulative_drop)` so the propellant-going-out-
        // the-throat-at-lower-velocity narrative is preserved (the
        // SAME mass of propellant exits at lower exhaust velocity ⇒
        // less thrust ⇒ less effective mass flow per unit specific
        // impulse; multiplying both by the same factor is the
        // first-order linearisation of nozzle erosion physics).
        //
        // The Isp itself = F / (m_dot · g0) is preserved numerically
        // (both numerator + denominator scale by the same factor),
        // even though the PHYSICAL interpretation is "Isp went down
        // because exhaust velocity went down". The mass-conserving
        // alternative would scale mass_flow UP (keep thrust the
        // same), but that violates conservation of momentum + breaks
        // the propellant integration path. The thrust-loss model
        // matches what an operator observes (thrust degrades) +
        // keeps the propellant accounting honest. Rule #34
        // approximation contract: see APPROXIMATION_REGISTRY.yaml::
        // nozzle_burn_through_linear_thrust_loss.
        if (isp_degradation_.has_value()) {
            const auto& d = *isp_degradation_;
            const Scalar t_start = d.first;
            const Scalar rate = d.second;
            if (in.t_s >= t_start) {
                const Scalar elapsed = in.t_s - t_start;
                Scalar cumulative_drop = rate * elapsed;
                // Clamp [0, 0.99] — never goes negative (rate is
                // validated > 0 at the hook), capped at 99% loss.
                if (cumulative_drop < 0.0) cumulative_drop = 0.0;
                if (cumulative_drop > 0.99) cumulative_drop = 0.99;
                const Scalar effective_scale = 1.0 - cumulative_drop;
                res.thrust *= effective_scale;
                res.mass_flow *= effective_scale;
            }
        }
        // J-MC.PROPULSION.1 — isp_multiplier (Phase 17 N full). Applied
        // LAST so it composes on top of every other override (the operator
        // sees the multiplier on the post-degradation, post-override
        // thrust they would otherwise read). Scales thrust ONLY — leaving
        // mass_flow untouched lifts Isp = F / (m_dot · g0) directly with
        // the multiplier (Rule #34 approximation contract; the missing
        // chamber-pressure feedback is documented in the registry).
        // Guard with `!= 1.0` so the default path is byte-identical
        // (Rule #20).
        if (config_.isp_multiplier != 1.0) {
            res.thrust *= config_.isp_multiplier;
        }
        return res;
    }
    bool is_air_breathing() const noexcept override { return false; }
    const char* propulsion_kind() const noexcept override { return "curve"; }
    [[nodiscard]] std::optional<Scalar>
    prescribed_propellant_remaining_kg(
        Scalar motor_time_s) const override {
        // These controls change mass flow after the cumulative nominal table
        // was built. Their actual fuel state must therefore stay on the
        // Simulator's dynamic integration path. Thrust-only modifiers (for
        // example isp_multiplier) do not invalidate the prescribed history.
        if (burn_terminator_s_.has_value() ||
            thrust_scale_override_.has_value() ||
            isp_degradation_.has_value() ||
            config_.burn_duration_multiplier != Scalar{1} ||
            (config_.scale_mass_flow_with_thrust &&
             config_.thrust_scale != Scalar{1})) {
            return std::nullopt;
        }
        return propellant_mass_remaining(motor_time_s);
    }
    [[nodiscard]] bool nominal_depletion_boundary_crossed(
        Scalar previous_motor_time_s,
        Scalar current_motor_time_s) const noexcept override {
        return nominal_depletion_boundary_s(
                   previous_motor_time_s, current_motor_time_s)
            .has_value();
    }

    [[nodiscard]] std::optional<Scalar> nominal_depletion_boundary_s(
        Scalar previous_motor_time_s,
        Scalar current_motor_time_s) const noexcept override {
        if (!std::isfinite(previous_motor_time_s) ||
            !std::isfinite(current_motor_time_s) ||
            event_time_strictly_before(
                current_motor_time_s, previous_motor_time_s) ||
            config_.unpowered || depletion_time_ <= Scalar{0} ||
            burn_terminator_s_.has_value() ||
            thrust_scale_override_.has_value() ||
            isp_degradation_.has_value() ||
            config_.burn_duration_multiplier != Scalar{1} ||
            (config_.scale_mass_flow_with_thrust &&
             config_.thrust_scale != Scalar{1})) {
            return std::nullopt;
        }
        const Scalar boundary_s =
            config_.stage_start_time + depletion_time_;
        if (event_time_strictly_before(
                previous_motor_time_s, boundary_s) &&
            event_time_at_or_after(current_motor_time_s, boundary_s)) {
            return boundary_s;
        }
        return std::nullopt;
    }

    // J-FAULT.3.1 — C.1 flameout hook. Honoured from evaluate() above.
    // Non-finite values are treated as `clear_burn_terminator()` (Rule #12
    // defensive: NaN/Inf must NOT be silently accepted as a real burn
    // terminator time — they'd poison the `t_s >= terminator` comparison).
    void set_burn_terminator_s(Scalar t_terminate_s) noexcept override {
        if (std::isfinite(t_terminate_s)) {
            burn_terminator_s_ = t_terminate_s;
        } else {
            burn_terminator_s_.reset();
        }
    }
    void clear_burn_terminator() noexcept override {
        burn_terminator_s_.reset();
    }

    // J-FAULT.3.1 — read-only accessor for tests + diagnostics. Returns
    // nullopt when no flameout has been armed.
    [[nodiscard]] std::optional<Scalar> burn_terminator_s() const noexcept {
        return burn_terminator_s_;
    }

    // J-FAULT.3.2 — C.2/C.3 thrust scale override hook. Honoured from
    // evaluate() above. Non-finite `scale` is treated as
    // `clear_thrust_scale_override()` (Rule #12 defensive — NaN/Inf
    // scale would poison every multiplication). Negative or zero `scale`
    // is also rejected (Pydantic boundary enforces `> 0` via the
    // `_FaultThrustScale` validator; the C++ defends against an
    // internal-bug bypass).
    void set_thrust_scale_override(Scalar t_start_s,
                                    Scalar t_end_s,
                                    Scalar scale) noexcept override {
        if (!std::isfinite(t_start_s) || !std::isfinite(t_end_s) ||
            !std::isfinite(scale) || scale <= 0.0) {
            thrust_scale_override_.reset();
            return;
        }
        thrust_scale_override_ = std::make_tuple(t_start_s, t_end_s, scale);
    }
    void clear_thrust_scale_override() noexcept override {
        thrust_scale_override_.reset();
    }

    // J-FAULT.3.2 — read-only accessor for tests + diagnostics. Returns
    // nullopt when no thrust scale override has been armed.
    // Returns by const reference to avoid the GCC strict-mode
    // `maybe-uninitialized` warning on the value-copy path (the
    // tuple payload of optional is genuinely uninitialised when
    // has_value() is false). Mirrors the `isp_degradation()`
    // accessor pattern.
    [[nodiscard]] const std::optional<std::tuple<Scalar, Scalar, Scalar>>&
    thrust_scale_override() const noexcept {
        return thrust_scale_override_;
    }

    // J-FAULT.3.3 — C.5 nozzle burn-through Isp degradation hook.
    // Honoured from evaluate() above. Non-finite `t_start_s` OR
    // `rate_per_s` is treated as `clear_isp_degradation()` (Rule #12
    // defensive — NaN/Inf would poison the elapsed-time multiplication
    // and silently produce a runaway thrust loss OR no loss at all).
    // `rate_per_s <= 0` is also rejected as silent no-op (Pydantic
    // boundary enforces `gt=0` via the `_FaultNozzleBurnThrough`
    // validator; the C++ defends against an internal-bug bypass that
    // would arm a zero-rate degradation that never produces any loss
    // — Rule #13 mirror).
    void set_isp_degradation_rate(Scalar t_start_s,
                                   Scalar rate_per_s) noexcept override {
        if (!std::isfinite(t_start_s) || !std::isfinite(rate_per_s) ||
            rate_per_s <= 0.0) {
            isp_degradation_.reset();
            return;
        }
        isp_degradation_ = std::make_pair(t_start_s, rate_per_s);
    }
    void clear_isp_degradation() noexcept override {
        isp_degradation_.reset();
    }

    // J-FAULT.3.3 — read-only accessor for tests + diagnostics. Returns
    // nullopt when no Isp degradation has been armed. Pair layout:
    // <t_start_s, rate_per_s>. Returns by const reference to avoid the
    // GCC strict-mode `maybe-uninitialized` warning on the value-copy
    // path (tuple/pair payload of optional is genuinely uninitialised
    // when has_value() is false — only the engaged-flag is read).
    [[nodiscard]] const std::optional<std::pair<Scalar, Scalar>>&
    isp_degradation() const noexcept {
        return isp_degradation_;
    }

    // ----- Read-only accessors ----------------------------------------------
    Scalar total_impulse() const noexcept { return total_impulse_; }
    Scalar burn_time() const noexcept { return burn_time_; }
    Scalar depletion_time() const noexcept { return depletion_time_; }
    Scalar average_thrust() const noexcept { return average_thrust_; }
    Scalar mass_flow_rate() const noexcept { return mass_flow_rate_; }

    Scalar scaled_total_impulse() const noexcept {
        return total_impulse_ * config_.thrust_scale;
    }
    Scalar scaled_average_thrust() const noexcept {
        return average_thrust_ * config_.thrust_scale;
    }
    Scalar scaled_mass_flow_rate() const noexcept {
        return config_.scale_mass_flow_with_thrust
                   ? mass_flow_rate_ * config_.thrust_scale
                   : mass_flow_rate_;
    }

    bool unpowered() const noexcept { return config_.unpowered; }
    Scalar effective_thrust_threshold() const noexcept {
        return effective_thrust_threshold_;
    }
    bool altitude_correction_enabled() const noexcept {
        return altitude_correction_enabled_;
    }

    const std::vector<Scalar>& time_data() const noexcept { return time_data_; }
    const std::vector<Scalar>& thrust_data() const noexcept { return thrust_data_; }
    const std::vector<Scalar>& mass_flow_data() const noexcept { return mass_flow_data_; }
    bool has_mass_flow() const noexcept { return has_mass_flow_; }

    const PropulsionConfig& config() const noexcept { return config_; }

    // ----- Setters ----------------------------------------------------------
    void set_thrust_scale(Scalar scale) noexcept { config_.thrust_scale = scale; }
    void set_stage_start_time(Scalar t) noexcept { config_.stage_start_time = t; }

    // ===== Pure helper functions (static) ===================================

    // Trapezoidal integral matching scipy.integrate.trapezoid.
    static Scalar trapezoidal_integral(const std::vector<Scalar>& time,
                                       const std::vector<Scalar>& values);

    // Burn time = last t where thrust > 10% of max, with linear interpolation
    // at the crossing.  Returns 0 if max thrust ≤ 1e-9 N.
    static Scalar find_burn_time(const std::vector<Scalar>& time,
                                 const std::vector<Scalar>& thrust);

    // Linear interpolation matching scipy.interp1d(kind='linear',
    // bounds_error=False, fill_value=fill_below_above).
    static Scalar linear_interp(const std::vector<Scalar>& xs,
                                const std::vector<Scalar>& ys,
                                Scalar x,
                                Scalar fill_below = 0.0,
                                Scalar fill_above = 0.0);

   private:
    std::vector<Scalar> time_data_;
    std::vector<Scalar> thrust_data_;
    std::vector<Scalar> mass_flow_data_;
    std::vector<Scalar> cumulative_mass_flow_data_;
    bool has_mass_flow_ = false;

    PropulsionConfig config_;

    // Cached / derived
    Scalar total_impulse_ = 0.0;
    Scalar burn_time_ = 0.0;
    Scalar depletion_time_ = 0.0;
    Scalar average_thrust_ = 0.0;
    Scalar mass_flow_rate_ = 0.0;
    Scalar effective_thrust_threshold_ = 0.0;
    bool altitude_correction_enabled_ = false;

    // J-FAULT.3.1 (C.1 flameout) — when set, evaluate() returns zero
    // thrust once `in.t_s >= *burn_terminator_s_`. nullopt = no fault
    // (legacy bit-exact path).
    std::optional<Scalar> burn_terminator_s_;

    // J-FAULT.3.2 (C.2 under-performance + C.3 over-performance) — when
    // set, evaluate() multiplies `thrust` AND `mass_flow` by `scale`
    // over the window [t_start, t_end] (t_end == 0 ⇒ persistent).
    // Tuple layout: <t_start_s, t_end_s, scale>. nullopt = no fault
    // (legacy bit-exact path).
    std::optional<std::tuple<Scalar, Scalar, Scalar>> thrust_scale_override_;

    // J-FAULT.3.3 (C.5 nozzle_burn_through) — when set, evaluate()
    // multiplies `thrust` AND `mass_flow` by `(1 - clamp(rate · (t -
    // t_start), 0, 0.99))` for all `in.t_s >= t_start`. Tuple layout:
    // <t_start_s, rate_per_s>. nullopt = no fault (legacy bit-exact
    // path). Rule #34 approximation contract: see
    // APPROXIMATION_REGISTRY.yaml::nozzle_burn_through_linear_thrust_loss.
    std::optional<std::pair<Scalar, Scalar>> isp_degradation_;

    void compute_derived();
    void compute_cumulative_mass_flow();
};

}  // namespace jihad::dynamics
