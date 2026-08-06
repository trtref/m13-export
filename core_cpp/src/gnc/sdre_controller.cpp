/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
//
// sdre_controller.cpp — State-Dependent Riccati Equation autopilot.
// See jihad/gnc/sdre_controller.hpp for the design rationale, the two
// execution paths, and the state-vector / sign contract.
//
// Rule #6 (AGENTS.md §1): SdreController is simulation/design selectable but
// is not qualified by FlightGncPackage v1. The file is noexcept + heap-free
// on the hot path (Rule #26): the online path uses the fixed-size
// `jihad::math::sd_dre` kernel (6×3), the tabulated path reads a
// pre-computed gain. No `solve_dare` (throwing) reference — the flight
// library stays clean for `tools/check_no_dare_in_flight_binary.py`.
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-002, SR-CTL-SDRE-003,
//      SR-CTL-SDRE-004, SR-CTL-SDRE-005

#include "jihad/gnc/sdre_controller.hpp"

#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Default factory — mcu-safe passthrough (Path A, tabulated, zero airframe).
// The algorithm-registry stub uses this; `gnc_factories.py` builds the real
// controller with catalog-derived aero/inertia (Rule #37).
// ---------------------------------------------------------------------------
SdreControllerParams SdreControllerParams::make_default(Scalar dt) {
    SdreControllerParams p;
    p.default_dt = dt;
    // online_solve stays false ⇒ tabulated path, no runtime Riccati solve.
    return p;
}

// ---------------------------------------------------------------------------
// ingest_params — materialise the airframe model + cost matrices + warm-start
// seed from `p_`. Called once from the explicit constructor. noexcept, no
// allocation (all fixed-size).
// ---------------------------------------------------------------------------
void SdreController::ingest_params() noexcept {
    // Cost matrices (diagonal) from the Q/R weight vectors.
    Q_steady_.setZero();
    Q_steady_.diagonal() << p_.Q_attitude(0), p_.Q_attitude(1),
        p_.Q_attitude(2), p_.Q_rate(0), p_.Q_rate(1), p_.Q_rate(2);
    R_steady_.setZero();
    R_steady_.diagonal() << p_.R_control(0), p_.R_control(1), p_.R_control(2);

    Q_terminal_.setZero();
    Q_terminal_.diagonal() << p_.Q_attitude_terminal(0),
        p_.Q_attitude_terminal(1), p_.Q_attitude_terminal(2),
        p_.Q_rate_terminal(0), p_.Q_rate_terminal(1), p_.Q_rate_terminal(2);
    R_terminal_.setZero();
    R_terminal_.diagonal() << p_.R_control_terminal(0),
        p_.R_control_terminal(1), p_.R_control_terminal(2);

    // Airframe model for the SDC builder.
    aero_.cm_alpha_per_rad = p_.cm_alpha_per_rad;
    aero_.cm_delta_per_rad = p_.cm_delta_per_rad;
    aero_.cm_q = p_.cm_q;
    aero_.cn_beta_per_rad = p_.cn_beta_per_rad;
    aero_.cn_delta_per_rad = p_.cn_delta_per_rad;
    aero_.cn_r = p_.cn_r;
    aero_.cl_delta_per_rad = p_.cl_delta_per_rad;
    aero_.cl_p = p_.cl_p;
    aero_.ref_area_m2 = p_.ref_area_m2;
    aero_.ref_length_m = p_.ref_length_m;
    aero_.Ixx = p_.Ixx;
    aero_.Iyy = p_.Iyy;
    aero_.Izz = p_.Izz;

    // Warm-start seed for the online path: the steady-state Q (matches the
    // cold-solve seed P₀ = Q the DARE kernel uses).
    P_prev_ = Q_steady_;
}

// ---------------------------------------------------------------------------
// Constructor.
// ---------------------------------------------------------------------------
SdreController::SdreController(SdreControllerParams params)
    : p_(std::move(params)) {
    ingest_params();
}

// ---------------------------------------------------------------------------
// reset — clear the ONLINE-path carried state (warm-start seed, tick counter,
// last online gain). The tabulated gain (K_table_) is CONFIG, not state, so
// it PERSISTS across reset (Rule #24 — a loaded table survives a phase
// re-init).
// ---------------------------------------------------------------------------
void SdreController::reset() {
    tick_counter_ = 0;
    cold_solve_done_ = false;
    P_prev_ = Q_steady_;
    diag_riccati_iterations_ = 0;
    diag_used_fallback_ = false;
    if (p_.online_solve) {
        // Online path: drop the solved gain; the next compute() re-solves.
        has_valid_gain_ = false;
        K_last_.setZero();
        diag_gain_fro_norm_ = 0.0;
        diag_pointwise_stabilizable_ = false;
    } else {
        // Tabulated path: keep the loaded gain; restore it as "last applied".
        K_last_ = K_table_;
        diag_gain_fro_norm_ = static_cast<Scalar>(K_table_.norm());
    }
    diag_q_bar_pa_ = 0.0;
}

// ---------------------------------------------------------------------------
// build_state_error — x = [δθ ; ω] ∈ ℝ⁶ from NavState + GuidanceCmd.
//
// IDENTICAL to LqrController::build_state_error (Rule #23) — same priority
// (quat_cmd → δθ = quat_error_axis(q_meas, q_cmd); else δθ = 0) and the SAME
// sign (δθ = q_meas − q_cmd so δθ̇ = +ω matches the SDC kinematics block and
// u = −K·δθ drives meas → cmd, the J-R7.72 fix). ω_err = ω_meas − ω_cmd.
//
// Fixed-size (Vector6), noexcept — no heap on the hot path (Rule #26).
// `quat_error_axis` is NaN-safe (returns Zero on degenerate/non-finite
// quaternions), so a poisoned NavState yields δθ = 0 rather than propagating
// NaN into the gain product (Rule #12).
// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 6, 1> SdreController::build_state_error(
    const NavState& nav, const GuidanceCmd& cmd) const noexcept {
    Vector6 x;
    Vector3 dtheta = Vector3::Zero();
    if (cmd.has_quat_cmd) {
        const Vector4 q_meas = nav.quat;
        const Vector4 q_cmd = cmd.quat_cmd;
        dtheta = quat_error_axis(q_meas, q_cmd);
    }
    Vector3 omega_err = nav.omega_body;
    if (cmd.has_omega_cmd) {
        omega_err -= cmd.omega_cmd;
    }
    x.segment<3>(0) = dtheta;
    x.segment<3>(3) = omega_err;
    return x;
}

// ---------------------------------------------------------------------------
// refresh_online_gain — Path B: re-solve the SD-DARE at the current operating
// point and update (K_last_, P_prev_).
//
// The FIRST solve after construction / reset is a COLD solve (seed = Q,
// LARGE cap `dare_opts.max_iterations`) — a one-time init-transient cost the
// `linux`/`accelerated` profiles absorb (Path B never runs on `mcu`,
// Rule #8). Every subsequent solve is a BOUNDED Kleinman warm-start
// (seed = P_prev_, cap `kleinman_max_iterations` — Rule #26), amortising the
// slowly-moving operating point across ticks.
//
// Fallback taxonomy (Rule #13 fail-loud via diagnostics):
//   * SDC invalid (degenerate airframe)      → hold last gain, stabilizable=false
//   * Converged (Ok)                          → adopt new gain
//   * Cap exceeded (still converging)         → carry partial P forward, hold
//                                               last gain, stabilizable=true
//   * Hard failure (non-finite / singular)    → do NOT poison P_prev_, hold
//                                               last gain, stabilizable=false
// ---------------------------------------------------------------------------
void SdreController::refresh_online_gain(const NavState& nav,
                                         int flight_phase) noexcept {
    // Per-phase weight selection (Rule #24 — steady-state weights unless
    // per_phase_weights is set AND the phase is terminal).
    const bool terminal =
        p_.per_phase_weights &&
        flight_phase == static_cast<int>(jihad::dynamics::FlightPhase::Terminal);
    const Eigen::Matrix<Scalar, 6, 6>& Q_active =
        terminal ? Q_terminal_ : Q_steady_;
    const Eigen::Matrix<Scalar, 3, 3>& R_active =
        terminal ? R_terminal_ : R_steady_;

    // Operating point from the shared ISA derivation (Rule #23) + live rates.
    const SchedulerAirData air =
        derive_scheduler_air_data_at_boundary(
            nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
    const Scalar q_bar =
        std::max(air.q_dynamic_pa, p_.q_bar_floor_pa);  // floor (Rule #34)
    const Scalar airspeed = static_cast<Scalar>(nav.vel_ned.norm());
    const Vector3 omega = nav.omega_body;
    diag_q_bar_pa_ = q_bar;

    const SdcMatrices sdc = build_sdc(aero_, q_bar, airspeed, omega(0),
                                      omega(1), omega(2), p_.default_dt);
    if (!sdc.valid) {
        diag_used_fallback_ = true;
        diag_pointwise_stabilizable_ = false;
        diag_gain_fro_norm_ = static_cast<Scalar>(K_last_.norm());
        return;  // hold last gain (or zero)
    }

    jihad::math::SdDreSolution<6, 3> sol{};
    jihad::math::DareStatus status =
        jihad::math::DareStatus::NonFiniteInputs;
    if (!cold_solve_done_) {
        // Cold solve — seed = Q, large cap (init transient, off steady state).
        jihad::math::DareOptions cold = p_.dare_opts;
        status = jihad::math::sd_dre_solve<6, 3>(sdc.A_d, sdc.B_d, Q_active,
                                                 R_active, Q_active, cold,
                                                 &sol);
        cold_solve_done_ = true;
    } else {
        // Bounded Kleinman warm-start — seed = P_prev_, small cap (Rule #26).
        status = jihad::math::kleinman_refine<6, 3>(
            sdc.A_d, sdc.B_d, Q_active, R_active, P_prev_,
            p_.kleinman_max_iterations, p_.dare_opts.tolerance,
            p_.dare_opts.regulariser_eps, &sol);
    }
    diag_riccati_iterations_ = sol.iterations;

    if (status == jihad::math::DareStatus::Ok) {
        P_prev_ = sol.P;
        K_last_ = sol.K;
        has_valid_gain_ = true;
        diag_used_fallback_ = false;
        diag_pointwise_stabilizable_ = true;
        diag_gain_fro_norm_ = static_cast<Scalar>(K_last_.norm());
    } else if (status == jihad::math::DareStatus::IterationCapExceeded) {
        // Still converging — carry the partial progress forward so the next
        // update continues the iteration (amortised), but hold the last
        // known-good gain this tick.
        P_prev_ = sol.P;
        diag_used_fallback_ = true;
        diag_pointwise_stabilizable_ = true;
        diag_gain_fro_norm_ = static_cast<Scalar>(K_last_.norm());
    } else {
        // Hard failure (non-finite / singular / R not PD): do NOT overwrite
        // the warm-start seed with poisoned state; hold last gain.
        diag_used_fallback_ = true;
        diag_pointwise_stabilizable_ = false;
        diag_gain_fro_norm_ = static_cast<Scalar>(K_last_.norm());
    }
}

// ---------------------------------------------------------------------------
// compute — the hot-path call.
// ---------------------------------------------------------------------------
ControlCmd SdreController::compute(const NavState& nav, const GuidanceCmd& cmd,
                                   int flight_phase) {
    const Vector6 x = build_state_error(nav, cmd);
    Eigen::Matrix<Scalar, 3, 1> u;

    if (p_.online_solve) {
        // ── Path B — online SD-DARE (re-solved every decimation ticks) ──
        ++tick_counter_;
        const bool first_tick = (tick_counter_ == 1);
        const bool decim_due =
            (p_.riccati_update_decimation > 0) &&
            (tick_counter_ %
                 static_cast<std::uint32_t>(p_.riccati_update_decimation) ==
             0U);
        if (first_tick || decim_due) {
            refresh_online_gain(nav, flight_phase);
        }
        u.noalias() = -(K_last_ * x);
    } else {
        // ── Path A — tabulated gain (no runtime solve) ──────────────────
        if (scheduling_active_) {
            const SchedulerAirData air =
                derive_scheduler_air_data_at_boundary(
                    nav,
                    DynamicPressureSampleBoundary::CurrentSchedulerTick);
            // gain_at() bilinearly interpolates + edge-clamps (3×6 MatrixXd).
            const Eigen::MatrixXd K_sched =
                scheduler_.gain_at(air.mach, air.altitude_m);
            u.noalias() = -(K_sched * x);
            K_last_ = K_sched;  // reflect the applied gain in last_gain()
            diag_gain_fro_norm_ = static_cast<Scalar>(K_sched.norm());
        } else {
            u.noalias() = -(K_table_ * x);
            K_last_ = K_table_;
            diag_gain_fro_norm_ = static_cast<Scalar>(K_table_.norm());
        }
        diag_used_fallback_ = false;
        diag_pointwise_stabilizable_ = has_valid_gain_;
        diag_riccati_iterations_ = 0;  // Path A never solves at runtime
    }

    // Per-axis moment saturation (roll, pitch, yaw) — same as LQR / PID.
    ControlCmd out;
    out.force_body = Vector3::Zero();
    out.saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = p_.moment_max(i);
        if (u(i) > lim) {
            u(i) = lim;
            out.saturated = true;
        } else if (u(i) < -lim) {
            u(i) = -lim;
            out.saturated = true;
        }
    }
    out.moment_body = u;
    return out;
}

// ---------------------------------------------------------------------------
// diagnostics_snapshot — observability of the most recent compute().
// ---------------------------------------------------------------------------
AutopilotDiagnostics SdreController::diagnostics_snapshot() const noexcept {
    AutopilotDiagnostics d;
    d.kind = AutopilotDiagnosticKind::Sdre;
    d.has_sdre_diagnostics = true;
    d.sdre_riccati_iterations = diag_riccati_iterations_;
    d.sdre_gain_fro_norm = diag_gain_fro_norm_;
    d.sdre_pointwise_stabilizable = diag_pointwise_stabilizable_;
    d.sdre_used_fallback = diag_used_fallback_;
    d.sdre_q_bar_pa = diag_q_bar_pa_;
    // J-GNC-GAINTRACE — leading diagonal of the most-recently applied SDRE
    // gain K_last_ (the scheduled/interpolated gain when active) as the
    // per-tick active-gain time-history.
    int ng = static_cast<int>(K_last_.rows());
    if (static_cast<int>(K_last_.cols()) < ng) {
        ng = static_cast<int>(K_last_.cols());
    }
    if (ng > AutopilotDiagnostics::kMaxActiveGains) {
        ng = AutopilotDiagnostics::kMaxActiveGains;
    }
    d.has_active_gains = ng > 0;
    d.active_gain_count = ng;
    for (int i = 0; i < ng; ++i) {
        d.active_gains[static_cast<std::size_t>(i)] =
            static_cast<Scalar>(K_last_(i, i));
    }
    return d;
}

// ---------------------------------------------------------------------------
// load_from_table — noexcept factory copying a single (K, P) anchor from a
// pre-computed gain table into the STATIC tabulated gain. Mirrors
// LqrController::load_from_table (Rule #23) but writes fixed-size K_table_
// and returns SdreError. Validation order matches the enum declaration; any
// failure leaves `*out` untouched.
// ---------------------------------------------------------------------------
SdreError SdreController::load_from_table(
    const ::jihad::control::GainTableView& view, std::uint32_t anchor_index,
    SdreController* out) noexcept {
    if (out == nullptr) {
        return SdreError::NullOutput;
    }
    if (view.header == nullptr) {
        return SdreError::NullTableHeader;
    }
    if (view.anchors == nullptr) {
        return SdreError::NullTableAnchors;
    }
    if (view.header->anchor_count == 0) {
        return SdreError::TableEmpty;
    }
    if (anchor_index >= view.header->anchor_count) {
        return SdreError::AnchorIndexOutOfRange;
    }
    if (view.header->state_dim != ::jihad::control::GAIN_TABLE_STATE_DIM) {
        return SdreError::BadStateDim;
    }
    if (view.header->input_dim != ::jihad::control::GAIN_TABLE_INPUT_DIM) {
        return SdreError::BadInputDim;
    }

    // Scan the anchor for NaN / Inf (K and P) before committing.
    const auto& anchor = view.anchors[anchor_index];
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM;
             ++c) {
            if (!std::isfinite(anchor.K[r][c])) {
                return SdreError::NonFiniteAnchor;
            }
        }
    }
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_STATE_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM;
             ++c) {
            if (!std::isfinite(anchor.P[r][c])) {
                return SdreError::NonFiniteAnchor;
            }
        }
    }

    // Commit — copy K into the fixed-size tabulated gain.
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM;
             ++c) {
            out->K_table_(static_cast<Eigen::Index>(r),
                          static_cast<Eigen::Index>(c)) = anchor.K[r][c];
        }
    }
    out->K_last_ = out->K_table_;
    out->has_valid_gain_ = true;
    return SdreError::Ok;
}

// ---------------------------------------------------------------------------
// set_schedule — install a 2-D (Mach × altitude) tabulated gain schedule.
// Mirrors LqrController::set_schedule (Rule #23): active only when both axes
// carry ≥ 1 anchor; a default-constructed schedule disables scheduling.
// ---------------------------------------------------------------------------
void SdreController::set_schedule(LqrScheduler2D schedule) noexcept {
    const bool has_anchors =
        schedule.mach_count() > 0 && schedule.altitude_count() > 0;
    scheduler_ = std::move(schedule);
    scheduling_active_ = has_anchors;
}

}  // namespace jihad::gnc
