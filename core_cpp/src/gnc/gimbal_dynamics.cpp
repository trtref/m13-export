// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/gimbal_dynamics.cpp — Two-axis gimbal dynamics primitive
// implementation (J-R11.3.1). See the header for the governing
// equations, references (Ekstrand 2001, Hilkert 2008, Zarchan
// Ch. 16, Garnell Ch. 12) and the catalog of public types.
//
// CATEGORY: design_only
//
// @req SR-DSN-GIMBAL-001 SR-DSN-GIMBAL-002 SR-DSN-GIMBAL-003

#include "jihad/gnc/gimbal_dynamics.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>

namespace jihad::gnc {

namespace {

// Internal helper — reject any value that is NOT strictly positive.
// `!(x > 0)` is also true for NaN (IEEE-754 NaN comparisons return
// false), so a NaN spec field is rejected as well.
inline bool not_strictly_positive(Scalar x) { return !(x > 0.0); }

// Internal helper — reject NaN or strictly negative values; zero
// passes (used for spring constants where 0 means free-floating).
inline bool negative_or_nan(Scalar x) { return std::isnan(x) || x < 0.0; }

}  // namespace

// ---------------------------------------------------------------------------
// validate_gimbal_spec
//
// Per-axis checks are looped over i ∈ {0, 1}. The `!(x op y)` form
// guarantees NaN rejection; the range check on `cross_coupling_factor`
// and `body_isolation_factor` uses two-sided `!(x >= 0) || !(x <= 1)`
// for the same reason.
//
// Negative damping is intentionally NOT validated here — see header
// design notes and SR-DSN-GIMBAL-003. The `InstabilityRisk` verdict
// in `step_gimbal` is the runtime carrier for that condition.
// ---------------------------------------------------------------------------
void validate_gimbal_spec(const GimbalSpec& spec)
{
    for (std::size_t i = 0; i < 2; ++i) {
        if (not_strictly_positive(spec.axis_inertia_kg_m2[i])) {
            std::ostringstream oss;
            oss << "GimbalSpec: axis_inertia_kg_m2[" << i
                << "] must be > 0, got " << spec.axis_inertia_kg_m2[i];
            throw GimbalDynamicsError(oss.str());
        }
        if (negative_or_nan(spec.spring_constant_Nm_per_rad[i])) {
            std::ostringstream oss;
            oss << "GimbalSpec: spring_constant_Nm_per_rad[" << i
                << "] must be >= 0, got "
                << spec.spring_constant_Nm_per_rad[i];
            throw GimbalDynamicsError(oss.str());
        }
        if (not_strictly_positive(spec.slew_rate_max_rad_s[i])) {
            std::ostringstream oss;
            oss << "GimbalSpec: slew_rate_max_rad_s[" << i
                << "] must be > 0, got " << spec.slew_rate_max_rad_s[i];
            throw GimbalDynamicsError(oss.str());
        }
        if (not_strictly_positive(spec.accel_max_rad_s2[i])) {
            std::ostringstream oss;
            oss << "GimbalSpec: accel_max_rad_s2[" << i
                << "] must be > 0, got " << spec.accel_max_rad_s2[i];
            throw GimbalDynamicsError(oss.str());
        }
        if (not_strictly_positive(spec.angle_limit_rad[i])) {
            std::ostringstream oss;
            oss << "GimbalSpec: angle_limit_rad[" << i
                << "] must be > 0, got " << spec.angle_limit_rad[i];
            throw GimbalDynamicsError(oss.str());
        }
    }

    if (!(spec.cross_coupling_factor >= 0.0) ||
        !(spec.cross_coupling_factor <= 1.0)) {
        std::ostringstream oss;
        oss << "GimbalSpec: cross_coupling_factor must be in [0, 1], got "
            << spec.cross_coupling_factor;
        throw GimbalDynamicsError(oss.str());
    }
    if (!(spec.body_isolation_factor >= 0.0) ||
        !(spec.body_isolation_factor <= 1.0)) {
        std::ostringstream oss;
        oss << "GimbalSpec: body_isolation_factor must be in [0, 1], got "
            << spec.body_isolation_factor;
        throw GimbalDynamicsError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// step_gimbal
//
// Single semi-implicit Euler step. The verdict update order matches
// the physical pipeline (Garnell §12.3):
//   torque saturation → rate clamp → mechanical stop → divergence
// so that the more restrictive condition wins (Stalled overrides
// SlewLimited overrides nothing; InstabilityRisk overrides every
// operational verdict).
// ---------------------------------------------------------------------------
GimbalStepResult step_gimbal(
    const GimbalSpec& spec,
    const GimbalState& state,
    const GimbalInputs& inputs,
    Scalar dt_s)
{
    validate_gimbal_spec(spec);

    if (!(dt_s > 0.0)) {
        std::ostringstream oss;
        oss << "step_gimbal: dt_s must be > 0, got " << dt_s;
        throw GimbalDynamicsError(oss.str());
    }

    GimbalStepResult result;

    for (std::size_t i = 0; i < 2; ++i) {
        const std::size_t other = 1 - i;

        // Step 1 — servo command.
        Scalar tau = inputs.torque_command_Nm[i];

        // Step 2 — body-isolation residual (Hilkert 2008 §II eq. 4).
        // (1 − iso) is the fraction of vehicle angular acceleration
        // that mechanically leaks into the gimbal. Perfect isolation
        // (iso = 1) zeroes this term entirely.
        const Scalar body_alpha = inputs.body_angular_accel_rad_s2[i];
        tau -= (1.0 - spec.body_isolation_factor) *
               spec.axis_inertia_kg_m2[i] * body_alpha;

        // Step 3 — simplified cross-axis gyroscopic coupling
        // (Ekstrand 2001 §III). The cross term is bilinear in the
        // two axes' rates; the κ factor controls how much of the
        // full kinematic coupling is applied.
        const Scalar gyro_torque = spec.cross_coupling_factor *
                                   spec.axis_inertia_kg_m2[i] *
                                   state.theta_dot_rad_s[other] *
                                   state.theta_dot_rad_s[i];
        tau += gyro_torque;

        // Step 4 — passive damping + spring restoring torque,
        // evaluated at the current (n) state — explicit on the
        // dissipative terms (Garnell §12.2 governing equation).
        tau -= spec.damping_coefficient_Nms[i] * state.theta_dot_rad_s[i];
        tau -= spec.spring_constant_Nm_per_rad[i] * state.theta_rad[i];

        // Step 5 — unconstrained angular acceleration.
        const Scalar theta_ddot_unlimited =
            tau / spec.axis_inertia_kg_m2[i];

        // Step 6 — accel limit (torque saturation).
        GimbalVerdict axis_verdict = GimbalVerdict::Nominal;
        Scalar theta_ddot;
        if (std::abs(theta_ddot_unlimited) > spec.accel_max_rad_s2[i]) {
            theta_ddot = std::copysign(spec.accel_max_rad_s2[i],
                                        theta_ddot_unlimited);
            axis_verdict = GimbalVerdict::AccelLimited;
        } else {
            theta_ddot = theta_ddot_unlimited;
        }

        // Step 7 — semi-implicit Euler in rate (uses the just-
        // computed θ̈ rather than the explicit Euler formulation
        // that uses the previous-step θ̈). First-order accurate;
        // adequacy for design-time use is verified by the Zarchan Ch.1
        // step-halving convergence test (test_gimbal_dynamics.cpp::
        // SemiImplicitEulerConvergesUnderStepHalving). CATEGORY: design_only
        // — this primitive does not fly, so RK2/RK4 is not required.
        Scalar theta_dot_new =
            state.theta_dot_rad_s[i] + theta_ddot * dt_s;

        // Step 8 — slew (rate) limit. AccelLimited already set
        // wins over SlewLimited (saturation happened upstream).
        if (std::abs(theta_dot_new) > spec.slew_rate_max_rad_s[i]) {
            theta_dot_new = std::copysign(spec.slew_rate_max_rad_s[i],
                                          theta_dot_new);
            if (axis_verdict == GimbalVerdict::Nominal) {
                axis_verdict = GimbalVerdict::SlewLimited;
            }
        }

        // Step 9 — semi-implicit Euler in angle (uses the just-
        // clamped θ̇_new rather than θ̇_n).
        Scalar theta_new =
            state.theta_rad[i] + theta_dot_new * dt_s;

        // Step 10 — hard mechanical stop. Overrides any operational
        // verdict because the gimbal physically cannot move past
        // the stop.
        if (std::abs(theta_new) > spec.angle_limit_rad[i]) {
            theta_new = std::copysign(spec.angle_limit_rad[i], theta_new);
            theta_dot_new = 0.0;
            axis_verdict = GimbalVerdict::Stalled;
        }

        // Step 11 — divergence override. Negative damping makes the
        // open-loop response grow without bound; the InstabilityRisk
        // verdict supersedes every operational saturation because
        // none of them can contain a diverging mode.
        if (spec.damping_coefficient_Nms[i] < 0.0) {
            axis_verdict = GimbalVerdict::InstabilityRisk;
        }

        // Pack outputs.
        result.new_state.theta_rad[i] = theta_new;
        result.new_state.theta_dot_rad_s[i] = theta_dot_new;
        result.applied_torque_Nm[i] =
            theta_ddot * spec.axis_inertia_kg_m2[i];
        result.theta_ddot_rad_s2[i] = theta_ddot;
        if (i == 0) {
            result.verdict_per_axis_az = axis_verdict;
        } else {
            result.verdict_per_axis_el = axis_verdict;
        }
    }

    return result;
}

// ---------------------------------------------------------------------------
// axis_response_metrics
//
// Closed-form linear-system diagnostics for one axis. The k == 0
// branch handles the degenerate first-order case (no restoring
// force): ω_n collapses to 0, ζ becomes +∞ (convention used to
// signal "no resonance"), and the 2 %-settling time becomes +∞
// because there is no equilibrium to converge toward. The overshoot
// formula is the standard underdamped step-response peak: any ζ ≥ 1
// (critically/over-damped) and any ζ ≤ 0 (unstable) yield 0 from
// this metric.
// ---------------------------------------------------------------------------
AxisResponse axis_response_metrics(Scalar inertia_J,
                                    Scalar damping_c,
                                    Scalar spring_k)
{
    if (!(inertia_J > 0.0)) {
        std::ostringstream oss;
        oss << "axis_response_metrics: inertia_J must be > 0, got "
            << inertia_J;
        throw GimbalDynamicsError(oss.str());
    }
    if (std::isnan(spring_k) || spring_k < 0.0) {
        std::ostringstream oss;
        oss << "axis_response_metrics: spring_k must be >= 0, got "
            << spring_k;
        throw GimbalDynamicsError(oss.str());
    }

    AxisResponse r;

    if (spring_k == 0.0) {
        r.natural_frequency_rad_s = 0.0;
        r.damping_ratio           = std::numeric_limits<Scalar>::infinity();
        r.settling_time_s         = std::numeric_limits<Scalar>::infinity();
        r.overshoot_percent       = 0.0;
        return r;
    }

    r.natural_frequency_rad_s = std::sqrt(spring_k / inertia_J);
    r.damping_ratio           = damping_c /
                                (2.0 * std::sqrt(spring_k * inertia_J));

    if (r.damping_ratio > 0.0 && r.natural_frequency_rad_s > 0.0) {
        r.settling_time_s =
            4.0 / (r.damping_ratio * r.natural_frequency_rad_s);
    } else {
        r.settling_time_s = std::numeric_limits<Scalar>::infinity();
    }

    if (r.damping_ratio > 0.0 && r.damping_ratio < 1.0) {
        const Scalar zeta = r.damping_ratio;
        r.overshoot_percent =
            100.0 * std::exp(-constants::PI * zeta /
                              std::sqrt(1.0 - zeta * zeta));
    } else {
        r.overshoot_percent = 0.0;
    }

    return r;
}

}  // namespace jihad::gnc
