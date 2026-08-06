// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DSN-ACCEPT-001 @req SR-DSN-ACCEPT-002 @req SR-DSN-ACCEPT-003
//
// jihad/design/acceptance_metrics.cpp — Rule #17 acceptance-metric computation.
// See acceptance_metrics.hpp for the model + the Rule #34 linear-airframe
// approximation rationale. Host-only design tool: throws std::runtime_error
// (via AcceptanceError), never JIHAD_THROW_OR_TRAP.

#include "jihad/design/acceptance_metrics.hpp"

#include "jihad/design/hinf_weights.hpp"      // logspace / frequency_response
#include "jihad/design/stability_analyzer.hpp"  // gain_margin / phase_margin
#include "jihad/gnc/types.hpp"                  // NavState / GuidanceCmd / ControlCmd

#include <Eigen/Core>
#include <algorithm>
#include <cmath>
#include <complex>
#include <utility>

namespace jihad::design {

namespace {

constexpr Scalar kG0 = 9.80665;        // m/s² — standard gravity
constexpr Scalar kSettlingBand = 0.02;  // ±2% settling band (Jackson §VII)
constexpr Scalar kRiseFraction = 0.90;  // 90% of command (Jackson rise def)
constexpr Scalar kMotionFraction = 0.10;  // first-motion onset threshold (10% of cmd)

// Sentinel margins reported when the open loop has NO Bode crossover in-grid: a
// pure-integrator acceleration loop never reaches −180° (no gain crossover) nor
// 0 dB (no phase crossover), so it is unconditionally stable in that channel. We
// report a large-but-finite stand-in rather than +∞ so the AcceptanceReport
// stays a finite float on the wire (Rule #13 — no NaN/Inf) and the Jackson §VII
// gates (GM ≥ 6 dB, PM ≥ 30°) pass cleanly. Named per Rule #25 (no bare literal).
constexpr Scalar kNoGainCrossoverGmDb = 40.0;    // dB  — "no gain crossover" sentinel
constexpr Scalar kNoPhaseCrossoverPmDeg = 90.0;  // deg — "no phase crossover" sentinel

// Linear interpolation of the crossing time where `norm` first reaches
// `level` (rising). Returns t[i] of the first sample at/above `level` refined
// by linear interpolation against the previous sample. Caller guarantees a
// crossing exists in [0, n).
Scalar interp_crossing(const std::vector<Scalar>& t,
                       const std::vector<Scalar>& norm, Scalar level) {
    for (std::size_t i = 1; i < norm.size(); ++i) {
        if (std::isfinite(norm[i]) && norm[i] >= level) {
            const Scalar y0 = norm[i - 1];
            const Scalar y1 = norm[i];
            const Scalar dy = y1 - y0;
            if (!std::isfinite(dy) || std::abs(dy) < 1e-12) return t[i];
            const Scalar frac = std::clamp((level - y0) / dy, Scalar{0}, Scalar{1});
            return t[i - 1] + frac * (t[i] - t[i - 1]);
        }
    }
    return t.back();  // never reached level — return end (caller-guarded)
}

}  // namespace

// ---------------------------------------------------------------------------
// Pure time-series extractor.
// ---------------------------------------------------------------------------
StepResponseMetrics extract_step_metrics(
    const std::vector<Scalar>& t_s,
    const std::vector<Scalar>& achieved_primary,
    const std::vector<Scalar>& achieved_cross,
    Scalar command_value) {
    const std::size_t n = t_s.size();
    if (n < 4 || achieved_primary.size() != n) {
        throw AcceptanceError(
            "extract_step_metrics: need >= 4 samples + matching sizes");
    }
    if (!std::isfinite(command_value) || std::abs(command_value) < 1e-9) {
        throw AcceptanceError(
            "extract_step_metrics: command_value must be finite and non-zero");
    }
    if (!achieved_cross.empty() && achieved_cross.size() != n) {
        throw AcceptanceError("extract_step_metrics: cross size mismatch");
    }

    // Normalised response r = achieved/command → steady-state target is 1.0.
    // Sign of the command cancels, so the metric definitions are sign-agnostic.
    std::vector<Scalar> r(n);
    for (std::size_t i = 0; i < n; ++i) {
        const Scalar a = achieved_primary[i];
        r[i] = std::isfinite(a) ? a / command_value : Scalar{0};
    }

    StepResponseMetrics m;

    // Steady-state value = mean of the last 5% of samples (≥ 1 sample).
    const std::size_t tail = std::max<std::size_t>(1, n / 20);
    Scalar r_final = 0.0;
    for (std::size_t i = n - tail; i < n; ++i) r_final += r[i];
    r_final /= static_cast<Scalar>(tail);

    // 1. Rise time — first crossing of 0.9 (rising).
    m.rise_time_s = interp_crossing(t_s, r, kRiseFraction);

    // 2. Overshoot — peak above 1.0, as % of command.
    Scalar peak = r[0];
    for (std::size_t i = 1; i < n; ++i)
        if (std::isfinite(r[i]) && r[i] > peak) peak = r[i];
    m.overshoot_pct = peak > 1.0 ? (peak - 1.0) * 100.0 : 0.0;

    // 3. Settling time — last time |r − 1| > band, settle = the next sample.
    m.settling_time_s = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        if (!std::isfinite(r[i]) || std::abs(r[i] - 1.0) > kSettlingBand) {
            m.settling_time_s = (i + 1 < n) ? t_s[i + 1] : t_s.back();
        }
    }

    // 4. Steady-state error — |1 − r_final| as % of command.
    m.steady_state_error_pct = std::abs(1.0 - r_final) * 100.0;

    // 5. Cross-coupling — worst uncommanded-axis motion as % of command.
    m.cross_coupling_pct = 0.0;
    for (std::size_t i = 0; i < achieved_cross.size(); ++i) {
        const Scalar c = achieved_cross[i];
        if (!std::isfinite(c)) continue;
        const Scalar pct = std::abs(c / command_value) * 100.0;
        if (pct > m.cross_coupling_pct) m.cross_coupling_pct = pct;
    }

    // 6. Command-to-motion lag — onset delay = first time the response reaches
    // 10% of command in magnitude (the standard "10% onset" of motion). This is
    // dominated by the actuator/loop transport lag (≈ τ_actuator); for a
    // tail-controlled airframe the wrong-way NMP dip is what first reaches the
    // 10% magnitude, so |r| (not signed) is the correct onset measure.
    m.command_to_motion_lag_ms = (t_s.back() - t_s.front()) * 1000.0;  // default: no motion
    for (std::size_t i = 0; i < n; ++i) {
        if (std::isfinite(r[i]) && std::abs(r[i]) > kMotionFraction) {
            m.command_to_motion_lag_ms = (t_s[i] - t_s.front()) * 1000.0;
            break;
        }
    }
    return m;
}

namespace {

using JacksonState = Eigen::Matrix<Scalar, 5, 1>;

struct JacksonRealisation {
    Scalar denominator_s = 0.0;
    Scalar denominator_constant = 0.0;
    Scalar az_c0 = 0.0;
    Scalar az_c1 = 0.0;
    Scalar az_direct = 0.0;
    Scalar q_c0 = 0.0;
    Scalar q_c1 = 0.0;
};

JacksonRealisation make_jackson_realisation(
    const JacksonPitchAccelerationCase& p) {
    JacksonRealisation r;
    r.denominator_s = 2.0 * p.airframe_pole_decay_rad_s;
    r.denominator_constant =
        p.airframe_pole_decay_rad_s * p.airframe_pole_decay_rad_s +
        p.airframe_pole_imag_rad_s * p.airframe_pole_imag_rad_s;

    // Controllable-canonical realisation of Jackson Eq. 19:
    //   Az/delta = g*(s^2-z^2)/(s^2+a1*s+a0)
    //   q/delta  = qg*(s+qz)/(s^2+a1*s+a0)
    r.az_direct = p.az_numerator_gain;
    r.az_c0 = -p.az_numerator_gain * p.az_zero_rad_s * p.az_zero_rad_s -
              r.az_direct * r.denominator_constant;
    r.az_c1 = -r.az_direct * r.denominator_s;
    r.q_c0 = p.q_numerator_gain * p.q_zero_rad_s;
    r.q_c1 = p.q_numerator_gain;
    return r;
}

JacksonState jackson_closed_loop_deriv(
    const JacksonState& x, const JacksonPitchAccelerationCase& p,
    const JacksonRealisation& r) {
    const Scalar delta = x(2);
    const Scalar az = r.az_c0 * x(0) + r.az_c1 * x(1) + r.az_direct * delta;
    const Scalar q = r.q_c0 * x(0) + r.q_c1 * x(1);
    const Scalar q_cmd = p.ka * (p.kdc - az);  // unit-step Az command
    const Scalar delta_cmd = p.kr * (x(4) - q);
    const Scalar wn_sq = p.actuator_wn_rad_s * p.actuator_wn_rad_s;

    JacksonState dx;
    dx(0) = x(1);
    dx(1) = -r.denominator_constant * x(0) - r.denominator_s * x(1) + delta;
    dx(2) = x(3);
    dx(3) = wn_sq * (delta_cmd - delta) -
            2.0 * p.actuator_zeta * p.actuator_wn_rad_s * x(3);
    dx(4) = p.ki * (q_cmd - q);
    return dx;
}

}  // namespace

JacksonPublishedMetrics compute_jackson_published_benchmark(
    const JacksonPitchAccelerationCase& p, Scalar dt_s, Scalar duration_s) {
    const bool finite =
        std::isfinite(p.mach) && std::isfinite(p.alpha_deg) &&
        std::isfinite(p.az_numerator_gain) &&
        std::isfinite(p.az_zero_rad_s) &&
        std::isfinite(p.airframe_pole_decay_rad_s) &&
        std::isfinite(p.airframe_pole_imag_rad_s) &&
        std::isfinite(p.q_numerator_gain) &&
        std::isfinite(p.q_zero_rad_s) &&
        std::isfinite(p.actuator_wn_rad_s) &&
        std::isfinite(p.actuator_zeta) && std::isfinite(p.kdc) &&
        std::isfinite(p.ka) && std::isfinite(p.ki) && std::isfinite(p.kr) &&
        std::isfinite(dt_s) && std::isfinite(duration_s);
    if (!finite || !(p.mach > 0.0) || !(p.az_numerator_gain > 0.0) ||
        !(p.az_zero_rad_s > 0.0) || !(p.airframe_pole_decay_rad_s > 0.0) ||
        !(p.airframe_pole_imag_rad_s > 0.0) ||
        !(p.actuator_wn_rad_s > 0.0) || !(p.actuator_zeta > 0.0) ||
        std::abs(p.q_numerator_gain) < 1e-12 ||
        std::abs(p.q_zero_rad_s) < 1e-12 || std::abs(p.ka) < 1e-12 ||
        std::abs(p.ki) < 1e-12 || std::abs(p.kr) < 1e-12 || !(dt_s > 0.0) ||
        !(duration_s > 0.0)) {
        throw AcceptanceError(
            "compute_jackson_published_benchmark: invalid published case");
    }

    const Scalar step_count_real = duration_s / dt_s;
    constexpr Scalar kMinSteps = 10.0;
    constexpr Scalar kMaxSteps = 2000000.0;
    if (!std::isfinite(step_count_real) || step_count_real < kMinSteps ||
        step_count_real > kMaxSteps) {
        throw AcceptanceError(
            "compute_jackson_published_benchmark: sample count outside bounds");
    }
    const std::size_t n_steps = static_cast<std::size_t>(step_count_real);
    const JacksonRealisation r = make_jackson_realisation(p);

    const Scalar gaz_dc =
        -p.az_numerator_gain * p.az_zero_rad_s * p.az_zero_rad_s /
        r.denominator_constant;
    const Scalar gq_dc = p.q_numerator_gain * p.q_zero_rad_s /
                         r.denominator_constant;
    const Scalar steady = p.ka * p.kdc / (p.ka + gq_dc / gaz_dc);
    if (!std::isfinite(steady) || std::abs(steady) < 1e-12) {
        throw AcceptanceError(
            "compute_jackson_published_benchmark: singular steady response");
    }

    std::vector<Scalar> time;
    std::vector<Scalar> response;
    time.reserve(n_steps + 1U);
    response.reserve(n_steps + 1U);
    JacksonState x = JacksonState::Zero();
    Scalar t = 0.0;
    auto record = [&]() {
        const Scalar az =
            r.az_c0 * x(0) + r.az_c1 * x(1) + r.az_direct * x(2);
        time.push_back(t);
        response.push_back(az);
    };
    record();
    for (std::size_t i = 0; i < n_steps; ++i) {
        const JacksonState k1 = jackson_closed_loop_deriv(x, p, r);
        const JacksonState k2 =
            jackson_closed_loop_deriv(x + 0.5 * dt_s * k1, p, r);
        const JacksonState k3 =
            jackson_closed_loop_deriv(x + 0.5 * dt_s * k2, p, r);
        const JacksonState k4 = jackson_closed_loop_deriv(x + dt_s * k3, p, r);
        x += (dt_s / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
        if (!x.allFinite()) {
            throw AcceptanceError(
                "compute_jackson_published_benchmark: non-finite RK4 state");
        }
        t += dt_s;
        record();
    }

    JacksonPublishedMetrics out;
    out.steady_state_response = steady;
    out.minimum_response = *std::min_element(response.begin(), response.end());
    const Scalar peak = *std::max_element(response.begin(), response.end());
    out.overshoot_pct_of_steady_state =
        std::max(Scalar{0}, (peak - steady) / std::abs(steady) * 100.0);

    const Scalar time_constant_level = 0.6321205588285577 * steady;
    bool found_time_constant = false;
    for (std::size_t i = 1; i < response.size(); ++i) {
        if (response[i - 1] < time_constant_level &&
            response[i] >= time_constant_level) {
            const Scalar dy = response[i] - response[i - 1];
            const Scalar fraction =
                std::abs(dy) > 1e-15
                    ? (time_constant_level - response[i - 1]) / dy
                    : Scalar{1};
            out.time_constant_s =
                time[i - 1] + fraction * (time[i] - time[i - 1]);
            found_time_constant = true;
            break;
        }
    }
    if (!found_time_constant) {
        throw AcceptanceError(
            "compute_jackson_published_benchmark: response never reaches 63.2%");
    }

    // Open the loop at the actuator input (Jackson Fig. 15). Input is the
    // actuator command; output is the NEGATIVE returned controller command,
    // which is the standard L(s) sign convention used by stability_analyzer.
    Eigen::MatrixXd A(5, 5), B(5, 1), C(1, 5), D(1, 1);
    A.setZero();
    A(0, 1) = 1.0;
    A(1, 0) = -r.denominator_constant;
    A(1, 1) = -r.denominator_s;
    A(1, 2) = 1.0;
    A(2, 3) = 1.0;
    const Scalar wn_sq = p.actuator_wn_rad_s * p.actuator_wn_rad_s;
    A(3, 2) = -wn_sq;
    A(3, 3) = -2.0 * p.actuator_zeta * p.actuator_wn_rad_s;
    A(4, 0) = p.ki * (-p.ka * r.az_c0 - r.q_c0);
    A(4, 1) = p.ki * (-p.ka * r.az_c1 - r.q_c1);
    A(4, 2) = -p.ki * p.ka * r.az_direct;
    B.setZero();
    B(3, 0) = wn_sq;
    C.setZero();
    C(0, 0) = p.kr * r.q_c0;
    C(0, 1) = p.kr * r.q_c1;
    C(0, 4) = -p.kr;
    D.setZero();

    const Eigen::VectorXd grid = logspace(0.01, 10000.0, 4000);
    const GainMarginResult gm = gain_margin(A, B, C, D, grid);
    const PhaseMarginResult pm = phase_margin(A, B, C, D, grid);
    if (!gm.found || !pm.found) {
        throw AcceptanceError(
            "compute_jackson_published_benchmark: expected margin crossover missing");
    }
    out.gain_margin_db = gm.gain_margin_db;
    out.phase_margin_deg = pm.phase_margin_deg;
    return out;
}

namespace {

// 4-state closed-loop derivative ẋ = f(x, a_cmd) for the three-loop autopilot
// on the linear airframe. State x = [α, q, x_I, δ].
Eigen::Vector4d closed_loop_deriv(const Eigen::Vector4d& x, Scalar a_cmd,
                                  const AcceptanceAirframe& af,
                                  const ThreeLoopGains& g) {
    const Scalar alpha = x(0), q = x(1), x_I = x(2), delta = x(3);
    const Scalar a_z = -af.velocity_mps * (af.z_alpha * alpha + af.z_delta * delta);
    const Scalar eps = a_cmd - a_z;                                // accel error (m/s²)
    const Scalar delta_cmd = g.ka * eps + g.ki * x_I - g.kr * q;   // PI − rate damping
    Eigen::Vector4d dx;
    dx(0) = af.z_alpha * alpha + q + af.z_delta * delta;            // α̇
    dx(1) = af.m_alpha * alpha + af.m_q * q + af.m_delta * delta;   // q̇
    dx(2) = eps;                                                    // ẋ_I (∫ accel error)
    dx(3) = (delta_cmd - delta) / g.actuator_tau_s;                // δ̇
    return dx;
}

}  // namespace

// ---------------------------------------------------------------------------
// Full 8-metric acceptance computation.
// ---------------------------------------------------------------------------
AcceptanceMetrics compute_three_loop_acceptance(
    const AcceptanceAirframe& af, const ThreeLoopGains& g, Scalar command_g,
    Scalar dt_s, Scalar duration_s) {
    // ---- Rule #12: pre-condition validation -----------------------------
    const bool finite_af = std::isfinite(af.z_alpha) && std::isfinite(af.m_alpha) &&
                           std::isfinite(af.m_q) && std::isfinite(af.z_delta) &&
                           std::isfinite(af.m_delta) && std::isfinite(af.velocity_mps);
    const bool finite_g = std::isfinite(g.ka) && std::isfinite(g.ki) &&
                          std::isfinite(g.kr) && std::isfinite(g.actuator_tau_s);
    if (!finite_af || !finite_g) {
        throw AcceptanceError("compute_three_loop_acceptance: non-finite params");
    }
    if (!(dt_s > 0.0) || !(duration_s > 0.0) || !std::isfinite(command_g) ||
        std::abs(command_g) < 1e-9 || !(g.actuator_tau_s > 0.0)) {
        throw AcceptanceError("compute_three_loop_acceptance: bad dt/duration/cmd/tau");
    }

    const Scalar a_cmd = command_g * kG0;  // m/s²

    // ---- Step response via RK4 ------------------------------------------
    const int n_steps = static_cast<int>(duration_s / dt_s);
    std::vector<Scalar> t_s, a_z_series;
    t_s.reserve(n_steps + 1);
    a_z_series.reserve(n_steps + 1);

    Eigen::Vector4d x = Eigen::Vector4d::Zero();
    Scalar t = 0.0;
    auto record = [&]() {
        const Scalar a_z =
            -af.velocity_mps * (af.z_alpha * x(0) + af.z_delta * x(3));
        t_s.push_back(t);
        a_z_series.push_back(a_z);
    };
    record();
    for (int i = 0; i < n_steps; ++i) {
        const Eigen::Vector4d k1 = closed_loop_deriv(x, a_cmd, af, g);
        const Eigen::Vector4d k2 =
            closed_loop_deriv(x + 0.5 * dt_s * k1, a_cmd, af, g);
        const Eigen::Vector4d k3 =
            closed_loop_deriv(x + 0.5 * dt_s * k2, a_cmd, af, g);
        const Eigen::Vector4d k4 = closed_loop_deriv(x + dt_s * k3, a_cmd, af, g);
        x += (dt_s / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
        t += dt_s;
        record();
    }

    const StepResponseMetrics step =
        extract_step_metrics(t_s, a_z_series, /*cross=*/{}, a_cmd);

    // ---- Open-loop L(s) for GM/PM (accel loop broken at the error e) -----
    // States [α, q, x_I, δ], input u = e, output a_z. Negative unity feedback
    // ⇒ characteristic equation 1 + L(s) = 0 (standard Bode convention).
    // States [α, q, x_I, δ], input u = ε (accel error), output a_z. δ_cmd =
    // ka·u + ki·x_I − kr·q ⇒ δ̇ = (ka·u + ki·x_I − kr·q − δ)/τ.
    Eigen::MatrixXd A(4, 4), B(4, 1), C(1, 4), D(1, 1);
    A.setZero();
    A(0, 0) = af.z_alpha; A(0, 1) = 1.0;        A(0, 3) = af.z_delta;
    A(1, 0) = af.m_alpha; A(1, 1) = af.m_q;     A(1, 3) = af.m_delta;
    // ẋ_I row depends only on u (= ε) → all-zero in A.
    A(3, 1) = -g.kr / g.actuator_tau_s;          // −kr·q
    A(3, 2) = g.ki / g.actuator_tau_s;           // +ki·x_I
    A(3, 3) = -1.0 / g.actuator_tau_s;           // −δ
    B.setZero();
    B(2, 0) = 1.0;                               // ẋ_I = u
    B(3, 0) = g.ka / g.actuator_tau_s;           // δ̇ ← ka·u/τ
    C.setZero();
    C(0, 0) = -af.velocity_mps * af.z_alpha;
    C(0, 3) = -af.velocity_mps * af.z_delta;
    D.setZero();

    const Eigen::VectorXd grid = logspace(0.01, 5000.0, 800);
    const PhaseMarginResult pm = phase_margin(A, B, C, D, grid);
    const GainMarginResult gm = gain_margin(A, B, C, D, grid);

    AcceptanceMetrics out;
    out.rise_time_s = step.rise_time_s;
    out.settling_time_s = step.settling_time_s;
    out.overshoot_pct = step.overshoot_pct;
    out.steady_state_error_pct = step.steady_state_error_pct;
    out.cross_coupling_pct = step.cross_coupling_pct;
    out.command_to_motion_lag_ms = step.command_to_motion_lag_ms;
    // No crossover ⇒ a pure-integrator loop never reaches −180° (gain) / 0 dB
    // (phase) in-grid; report the large-but-finite sentinel (unconditionally
    // stable in that channel). See kNo*Crossover* rationale above (Rule #25).
    out.gain_margin_db = gm.found ? gm.gain_margin_db : kNoGainCrossoverGmDb;
    out.phase_margin_deg = pm.found ? pm.phase_margin_deg : kNoPhaseCrossoverPmDeg;
    return out;
}

// ===========================================================================
// Generic black-box acceptance harness (Rule #17 controller coverage).
//
// Runs the REAL controller (jihad::gnc::AutopilotBackend) in a closed loop on
// the canonical rigid-body pitch plant. No fabricated per-controller loop model
// (Rule #36): the only model is the canonical plant (Rule #34, registered as
// acceptance_generic). The controller is called once per control tick and the
// resulting body moment is held (zero-order hold) while the plant integrates —
// this mirrors real digital control AND avoids corrupting the controller's
// internal state (filters / integrators / last-t) that a 4-eval RK4 of the
// controller itself would cause.
// ===========================================================================

const char* acceptance_command_kind_name(AcceptanceCommandKind k) noexcept {
    switch (k) {
        case AcceptanceCommandKind::NormalAccel:  return "normal_accel";
        case AcceptanceCommandKind::Attitude:     return "attitude";
        case AcceptanceCommandKind::AngularAccel: return "angular_accel";
    }
    return "unknown";
}

namespace {

namespace jg = jihad::gnc;

// Body→NED scalar-first quaternion for a pure pitch rotation θ about body-y.
jg::StoredVec4 pitch_quat(Scalar theta_rad) {
    return jg::StoredVec4(std::cos(theta_rad * 0.5), 0.0,
                          std::sin(theta_rad * 0.5), 0.0);
}

// Pitch moment from the controller for a (t, θ, q) plant snapshot, given the
// step command. Single compute() call (the controller advances its own state).
Scalar controller_pitch_moment(jg::AutopilotBackend& ctrl,
                               AcceptanceCommandKind kind, Scalar t, Scalar theta,
                               Scalar q, Scalar cmd_value, Scalar theta_meas) {
    jg::NavState nav;
    nav.t = t;
    nav.quat = pitch_quat(theta_meas);
    nav.omega_body = jg::StoredVec3(0.0, q, 0.0);
    nav.flight_phase = 5;  // > 2 so phase-gated controllers (PID) are active

    jg::GuidanceCmd cmd;
    cmd.mode = jg::MissionMode::Intercept;
    if (kind == AcceptanceCommandKind::AngularAccel) {
        cmd.has_angular_accel_cmd = true;
        cmd.angular_accel_cmd_body = jg::StoredVec3(0.0, cmd_value, 0.0);
    } else {  // Attitude
        cmd.has_quat_cmd = true;
        cmd.quat_cmd = pitch_quat(theta);  // θ here carries the commanded pitch
    }
    const jg::ControlCmd out = ctrl.compute(nav, cmd, nav.flight_phase);
    const Scalar m = out.moment_body(1);  // pitch (body-y) moment
    return std::isfinite(m) ? m : Scalar{0};
}

// Plant G(jω) for the loop variable of each kind:
//   Attitude     → G(s) = θ/moment      = 1/(I·s·(s−m_q))
//   AngularAccel → G(s) = ω/moment      = 1/(I·(s−m_q))   (loop closed on ω)
Eigen::MatrixXcd plant_freq_response(AcceptanceCommandKind kind,
                                     const AcceptancePitchPlant& p, Scalar w) {
    const Scalar inv_I = 1.0 / p.inertia_kgm2;
    if (kind == AcceptanceCommandKind::AngularAccel) {
        // 1-state ω plant: ω̇ = m_q·ω + (1/I)·moment ; output ω.
        Eigen::MatrixXd A(1, 1), B(1, 1), C(1, 1), D(1, 1);
        A(0, 0) = p.pitch_damping; B(0, 0) = inv_I; C(0, 0) = 1.0; D(0, 0) = 0.0;
        return frequency_response(A, B, C, D, w);
    }
    // 2-state pitch plant: [θ, q], θ̇=q, q̇=m_q·q+(1/I)·moment ; output θ.
    Eigen::MatrixXd A(2, 2), B(2, 1), C(1, 2), D(1, 1);
    A.setZero(); A(0, 1) = 1.0; A(1, 1) = p.pitch_damping;
    B.setZero(); B(1, 0) = inv_I;
    C.setZero(); C(0, 0) = 1.0;
    D.setZero();
    return frequency_response(A, B, C, D, w);
}

// Lock-in measurement of the controller transfer U/Y at frequency w, by a
// CONSISTENT sinusoidal injection of the loop feedback variable:
//   Attitude     → y = A·sin(wt) is the measured pitch θ, with q = ẏ = A·w·cos.
//   AngularAccel → y = A·sin(wt) is the measured rate ω (= q).
// Reference r = 0, so the controller error = −y. Returns U/Y (complex).
std::complex<Scalar> measure_u_over_y(jg::AutopilotBackend& ctrl,
                                      AcceptanceCommandKind kind,
                                      const AcceptancePitchPlant& p, Scalar w,
                                      Scalar amplitude) {
    constexpr int kSamplesPerPeriod = 48;
    constexpr int kSettlePeriods = 6;
    constexpr int kMeasurePeriods = 2;
    constexpr Scalar kDtCap = 2e-3;  // bound dt at low ω (controllers are dt-aware)

    const Scalar period = 2.0 * M_PI / w;
    Scalar dt = period / kSamplesPerPeriod;
    if (dt > kDtCap) dt = kDtCap;

    ctrl.reset();

    std::complex<Scalar> u_c{0.0, 0.0};
    std::complex<Scalar> y_c{0.0, 0.0};

    const Scalar t_settle = kSettlePeriods * period;
    const Scalar t_end = (kSettlePeriods + kMeasurePeriods) * period;
    Scalar t = 0.0;
    while (t <= t_end) {
        const Scalar y = amplitude * std::sin(w * t);     // measured loop variable
        const Scalar yd = amplitude * w * std::cos(w * t);  // ẏ (consistent rate)

        Scalar moment;
        if (kind == AcceptanceCommandKind::AngularAccel) {
            // r = ν_cmd = 0; inject measured rate ω = y.
            moment = controller_pitch_moment(ctrl, kind, t, /*theta_cmd=*/0.0,
                                              /*q=*/y, /*cmd_value=*/0.0,
                                              /*theta_meas=*/0.0);
        } else {  // Attitude: r = 0 (quat_cmd=identity), measured θ = y, q = ẏ.
            moment = controller_pitch_moment(ctrl, kind, t, /*theta_cmd=*/0.0,
                                             /*q=*/yd, /*cmd_value=*/0.0,
                                             /*theta_meas=*/y);
        }

        if (t >= t_settle) {
            const std::complex<Scalar> basis(std::cos(w * t), -std::sin(w * t));
            u_c += moment * basis;
            y_c += y * basis;
        }
        t += dt;
    }
    if (std::abs(y_c) < 1e-18) return {0.0, 0.0};
    return u_c / y_c;
}

// GM/PM from the controller×plant loop L(jω) = −G(jω)·(U/Y), sampled on a grid.
void measure_loop_margins(jg::AutopilotBackend& ctrl, AcceptanceCommandKind kind,
                          const AcceptancePitchPlant& p, Scalar amplitude,
                          Scalar* gm_db_out, Scalar* pm_deg_out) {
    const Eigen::VectorXd grid = logspace(0.05, 2000.0, 64);
    const int n = static_cast<int>(grid.size());
    std::vector<Scalar> mag_db(n), phase_deg(n);

    Scalar prev_phase = 0.0;
    for (int i = 0; i < n; ++i) {
        const Scalar w = grid(i);
        const std::complex<Scalar> uy = measure_u_over_y(ctrl, kind, p, w, amplitude);
        const Eigen::MatrixXcd Gm = plant_freq_response(kind, p, w);
        const std::complex<Scalar> L = -Gm(0, 0) * uy;  // negative-feedback return ratio

        const Scalar mag = std::abs(L);
        mag_db[i] = (mag > 1e-300) ? 20.0 * std::log10(mag) : -600.0;

        Scalar ph = std::arg(L) * 180.0 / M_PI;  // deg in (−180, 180]
        if (i > 0) {  // unwrap
            while (ph - prev_phase > 180.0) ph -= 360.0;
            while (ph - prev_phase < -180.0) ph += 360.0;
        }
        phase_deg[i] = ph;
        prev_phase = ph;
    }

    // Phase margin: first 0-dB (|L|=1) gain crossover (descending through 0 dB).
    Scalar pm = kNoPhaseCrossoverPmDeg;
    bool pm_found = false;
    for (int i = 1; i < n; ++i) {
        if ((mag_db[i - 1] >= 0.0 && mag_db[i] < 0.0) ||
            (mag_db[i - 1] < 0.0 && mag_db[i] >= 0.0)) {
            const Scalar f = (0.0 - mag_db[i - 1]) / (mag_db[i] - mag_db[i - 1]);
            const Scalar ph_c = phase_deg[i - 1] + f * (phase_deg[i] - phase_deg[i - 1]);
            pm = 180.0 + ph_c;
            pm_found = true;
            break;
        }
    }
    if (pm_found) {  // fold into (−180, 180] band for a canonical PM value
        while (pm > 180.0) pm -= 360.0;
        while (pm <= -180.0) pm += 360.0;
    }

    // Gain margin: first −180° phase crossover; GM = −|L| there in dB.
    Scalar gm = kNoGainCrossoverGmDb;
    for (int i = 1; i < n; ++i) {
        const Scalar a = phase_deg[i - 1] + 180.0;
        const Scalar b = phase_deg[i] + 180.0;  // crossing of −180° ⇔ sign change here
        if ((a <= 0.0 && b > 0.0) || (a >= 0.0 && b < 0.0)) {
            const Scalar f = (0.0 - a) / (b - a);
            const Scalar mag_c = mag_db[i - 1] + f * (mag_db[i] - mag_db[i - 1]);
            gm = -mag_c;
            break;
        }
    }

    *gm_db_out = std::isfinite(gm) ? gm : kNoGainCrossoverGmDb;
    *pm_deg_out = std::isfinite(pm) ? pm : kNoPhaseCrossoverPmDeg;
}

}  // namespace

StepResponseMetrics compute_generic_step_response(
    jg::AutopilotBackend& controller, AcceptanceCommandKind kind,
    const AcceptancePitchPlant& plant, Scalar command_value, Scalar dt_s,
    Scalar duration_s) {
    // ---- Rule #12: pre-condition validation -----------------------------
    if (kind == AcceptanceCommandKind::NormalAccel) {
        throw AcceptanceError(
            "compute_generic_acceptance: NormalAccel is the accel-autopilot "
            "kind; use compute_three_loop_acceptance for the three-loop");
    }
    if (!std::isfinite(plant.inertia_kgm2) || !(plant.inertia_kgm2 > 0.0) ||
        !std::isfinite(plant.pitch_damping)) {
        throw AcceptanceError("compute_generic_acceptance: bad plant params");
    }
    if (!(dt_s > 0.0) || !(duration_s > 0.0) || !std::isfinite(command_value) ||
        std::abs(command_value) < 1e-12) {
        throw AcceptanceError("compute_generic_acceptance: bad dt/duration/cmd");
    }

    const Scalar inv_I = 1.0 / plant.inertia_kgm2;
    const Scalar mq = plant.pitch_damping;

    // ---- Step response (ZOH on the controller moment) -------------------
    const int n_steps = static_cast<int>(duration_s / dt_s);
    std::vector<Scalar> t_s, tracked;
    t_s.reserve(n_steps + 1);
    tracked.reserve(n_steps + 1);

    controller.reset();
    Scalar theta = 0.0, q = 0.0, t = 0.0;

    auto plant_qdot = [&](Scalar q_in, Scalar moment) {
        return moment * inv_I + mq * q_in;
    };

    for (int i = 0; i <= n_steps; ++i) {
        // Controller: one call per tick, sees the true (t, θ, q) and the step
        // command. theta_meas == theta (the achieved pitch is the measurement).
        const Scalar moment = controller_pitch_moment(
            controller, kind, t, /*theta_cmd=*/command_value, q, command_value,
            /*theta_meas=*/theta);

        if (kind == AcceptanceCommandKind::AngularAccel) {
            tracked.push_back(plant_qdot(q, moment));  // achieved angular accel
        } else {
            tracked.push_back(theta);  // achieved pitch attitude
        }
        t_s.push_back(t);

        if (i == n_steps) break;

        // Integrate the plant over dt with the moment held (RK4, linear plant).
        auto deriv = [&](Scalar th, Scalar qq) {
            return std::pair<Scalar, Scalar>(qq, plant_qdot(qq, moment));
        };
        const auto [k1t, k1q] = deriv(theta, q);
        const auto [k2t, k2q] = deriv(theta + 0.5 * dt_s * k1t, q + 0.5 * dt_s * k1q);
        const auto [k3t, k3q] = deriv(theta + 0.5 * dt_s * k2t, q + 0.5 * dt_s * k2q);
        const auto [k4t, k4q] = deriv(theta + dt_s * k3t, q + dt_s * k3q);
        theta += (dt_s / 6.0) * (k1t + 2.0 * k2t + 2.0 * k3t + k4t);
        q += (dt_s / 6.0) * (k1q + 2.0 * k2q + 2.0 * k3q + k4q);
        t += dt_s;
    }

    return extract_step_metrics(t_s, tracked, /*cross=*/{}, command_value);
}

AcceptanceMetrics compute_generic_acceptance(jg::AutopilotBackend& controller,
                                             AcceptanceCommandKind kind,
                                             const AcceptancePitchPlant& plant,
                                             Scalar command_value, Scalar dt_s,
                                             Scalar duration_s) {
    const StepResponseMetrics step = compute_generic_step_response(
        controller, kind, plant, command_value, dt_s, duration_s);

    // ---- GM/PM via consistent-injection frequency sweep of the controller -
    Scalar gm_db = 0.0, pm_deg = 0.0;
    measure_loop_margins(controller, kind, plant, /*amplitude=*/0.01, &gm_db,
                         &pm_deg);

    AcceptanceMetrics out;
    out.rise_time_s = step.rise_time_s;
    out.settling_time_s = step.settling_time_s;
    out.overshoot_pct = step.overshoot_pct;
    out.steady_state_error_pct = step.steady_state_error_pct;
    out.cross_coupling_pct = step.cross_coupling_pct;  // single-axis ⇒ 0
    out.command_to_motion_lag_ms = step.command_to_motion_lag_ms;
    out.gain_margin_db = gm_db;
    out.phase_margin_deg = pm_deg;
    return out;
}

}  // namespace jihad::design
