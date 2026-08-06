/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of LqrController (flight-safe noexcept surface).  See
// lqr_controller.hpp for the design rationale and the state-vector contract.
//
// CATEGORY: flight_optional
// Rule #6: this flight-capable implementation is selected only through the
// signed FlightGncPackage JGTB artifact path.  The firmware verifies the exact
// format, byte length, digest, controller identity, and design sample time
// before mounting K/P; the on-board path never invokes the design-time DARE
// solver.  Host replay and ARM builds exercise the same bounded loader.
//
// J-R7.3.4b split (2026-06-02): this file holds ONLY the noexcept paths
// that can safely link into a flight binary. The throwing ctor
// `LqrController(LqrControllerParams)` + `recompute_gain()` moved to
// `lqr_controller_design.cpp` (CATEGORY: design_only) because they call
// `jihad::math::solve_dare` (the throwing DARE wrapper, also moved to
// `dare_throwing.cpp::design_only`). Splitting the two avoids the silent
// "DARE pulled into flight binary via throwing LQR ctor" backdoor that
// existed before — the flight library now contains ZERO references to
// `solve_dare`, machine-enforced by `tools/check_no_dare_in_flight_
// binary.py` via `nm` symbol inspection.
//
// What stays here (flight_optional, noexcept):
//   • LqrControllerParams::make_default          (constants only, no DARE)
//   • LqrController::load_from_table             (noexcept, gain-table path)
//   • LqrController::build_state_error
//   • LqrController::set_schedule
//   • LqrController::compute                     (the hot path)
//
// What moves to lqr_controller_design.cpp (design_only):
//   • LqrController::LqrController(LqrControllerParams)  (throwing ctor)
//   • LqrController::recompute_gain()                    (calls solve_dare)
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-004, SR-CTL-LQR-005
// @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b

#include "jihad/gnc/lqr_controller.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"

#include <Eigen/Eigenvalues>

#include <algorithm>
#include <cmath>
#include <utility>

namespace jihad::gnc {

namespace {

// State-vector contract: x = [δθ ; ω] ∈ ℝ⁶, u = M_body ∈ ℝ³.
constexpr int kStateDim = 6;
constexpr int kInputDim = 3;

}  // namespace

// ---------------------------------------------------------------------------
// Default factory.
// ---------------------------------------------------------------------------
LqrControllerParams LqrControllerParams::make_default(Scalar dt) {
    LqrControllerParams p;
    // x = [δθ ; ω], with δθ_dot = ω, ω_dot = u  (unit-inertia stand-in).
    Eigen::MatrixXd A(6, 6);
    A.setIdentity();
    A.block<3, 3>(0, 3) = dt * Eigen::Matrix3d::Identity();

    Eigen::MatrixXd B(6, 3);
    B.setZero();
    B.block<3, 3>(3, 0) = dt * Eigen::Matrix3d::Identity();

    p.A = A;
    p.B = B;
    p.Q = Eigen::MatrixXd::Identity(6, 6);
    // Penalise attitude error twice as much as rate — sensible default
    // for an attitude regulator.
    p.Q(0, 0) = 2.0;
    p.Q(1, 1) = 2.0;
    p.Q(2, 2) = 2.0;
    p.R = 0.1 * Eigen::MatrixXd::Identity(3, 3);
    return p;
}

// NOTE (J-R7.3.4b — 2026-06-02): the throwing ctor
// `LqrController::LqrController(LqrControllerParams)` and `recompute_gain()`
// USED to live here but moved to `lqr_controller_design.cpp` (CATEGORY:
// design_only) so the flight library never links the throwing DARE wrapper.
// Flight code uses `load_from_table`. The DARE-backed throwing ctor and
// noexcept-status `try_from_params` remain callable only from host/design
// code that links `jihad_core_design`.

// ---------------------------------------------------------------------------
// R7.3.3a — load_from_table — noexcept factory.
//
// Copies a single (K, P) pair from a pre-computed gain table into a
// default-constructed LqrController. No DARE call, no exceptions, no
// allocation past the two fixed-size MatrixXd::resize calls.
//
// Validation order matches the LqrError enum declaration so failure
// modes are easy to reason about top-down:
//
//   1. Caller contract (null pointers)
//   2. Table shape (empty / index out of range)
//   3. Dimension contract (state/input dims match the 6/3 regulator)
//
// On any failure path the output is LEFT UNTOUCHED — callers cannot
// accidentally consume partial state from a rejected load.
// ---------------------------------------------------------------------------
LqrError LqrController::load_from_table(
    const ::jihad::control::GainTableView& view,
    std::uint32_t anchor_index,
    LqrController* out) noexcept {

    // (1) Caller contract.
    if (out == nullptr) {
        return LqrError::NullOutput;
    }
    if (view.header == nullptr) {
        return LqrError::NullTableHeader;
    }
    if (view.anchors == nullptr) {
        return LqrError::NullTableAnchors;
    }

    // (2) Table shape.
    if (view.header->anchor_count == 0) {
        return LqrError::TableEmpty;
    }
    if (anchor_index >= view.header->anchor_count) {
        return LqrError::AnchorIndexOutOfRange;
    }

    // (3) Dimension contract — the gain_table.hpp loader already
    // enforces state_dim=6 + input_dim=3 (BadDimensions branch),
    // but we re-check here in case a future LqrController variant
    // is instantiated against an older view that bypassed that
    // gate.
    if (view.header->state_dim != ::jihad::control::GAIN_TABLE_STATE_DIM) {
        return LqrError::BadStateDim;
    }
    if (view.header->input_dim != ::jihad::control::GAIN_TABLE_INPUT_DIM) {
        return LqrError::BadInputDim;
    }

    // Defensive: scan the anchor for NaN / Inf. Catches Flash bit
    // rot that slipped past the CRC (extremely rare but the cost
    // is one additional pass over 54 doubles per boot).
    const auto& anchor = view.anchors[anchor_index];
    Eigen::Matrix<Scalar, kInputDim, kStateDim> candidate_K;
    Eigen::Matrix<Scalar, kStateDim, kStateDim> candidate_P;
    Eigen::Matrix<Scalar, kStateDim, kStateDim> candidate_A;
    Eigen::Matrix<Scalar, kStateDim, kInputDim> candidate_B;
    Vector3 candidate_moment_max;
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM; ++c) {
            if (!std::isfinite(anchor.K[r][c])) {
                return LqrError::NonFiniteAnchor;
            }
            candidate_K(static_cast<Eigen::Index>(r),
                        static_cast<Eigen::Index>(c)) = anchor.K[r][c];
        }
    }
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_STATE_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM; ++c) {
            if (!std::isfinite(anchor.P[r][c])) {
                return LqrError::NonFiniteAnchor;
            }
            candidate_P(static_cast<Eigen::Index>(r),
                        static_cast<Eigen::Index>(c)) = anchor.P[r][c];
            if (!std::isfinite(anchor.A[r][c])) {
                return LqrError::BadArtifactModel;
            }
            candidate_A(static_cast<Eigen::Index>(r),
                        static_cast<Eigen::Index>(c)) = anchor.A[r][c];
        }
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++c) {
            if (!std::isfinite(anchor.B[r][c])) {
                return LqrError::BadArtifactModel;
            }
            candidate_B(static_cast<Eigen::Index>(r),
                        static_cast<Eigen::Index>(c)) = anchor.B[r][c];
        }
    }
    for (std::uint32_t i = 0; i < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++i) {
        if (!std::isfinite(anchor.moment_max_nm[i]) ||
            anchor.moment_max_nm[i] <= 0.0) {
            return LqrError::BadMomentLimit;
        }
        candidate_moment_max(static_cast<Eigen::Index>(i)) =
            anchor.moment_max_nm[i];
    }

    constexpr Scalar kSymmetryTolerance = Scalar{1.0e-10};
    if (!candidate_P.isApprox(candidate_P.transpose(), kSymmetryTolerance)) {
        return LqrError::PNotSymmetric;
    }
    Eigen::SelfAdjointEigenSolver<
        Eigen::Matrix<Scalar, kStateDim, kStateDim>> p_solver(candidate_P);
    if (p_solver.info() != Eigen::Success ||
        !p_solver.eigenvalues().allFinite()) {
        return LqrError::PNotPositiveSemidefinite;
    }
    const Scalar p_scale = std::max(
        Scalar{1}, p_solver.eigenvalues().cwiseAbs().maxCoeff());
    if (p_solver.eigenvalues().minCoeff() < -kSymmetryTolerance * p_scale) {
        return LqrError::PNotPositiveSemidefinite;
    }

    // The artifact is executable flight state, not merely a container of
    // finite matrices.  Re-check the exact closed loop stamped into this
    // anchor so a corrupted or independently repacked (A,B,K) triple cannot
    // pass boot while leaving an unstable mode.  DARE success at design time
    // is not a substitute for validating the bytes that will execute.
    const Eigen::Matrix<Scalar, kStateDim, kStateDim> closed_loop =
        candidate_A - candidate_B * candidate_K;
    Eigen::EigenSolver<Eigen::Matrix<Scalar, kStateDim, kStateDim>>
        pole_solver(closed_loop, /* computeEigenvectors = */ false);
    if (pole_solver.info() != Eigen::Success ||
        !pole_solver.eigenvalues().allFinite() ||
        pole_solver.eigenvalues().cwiseAbs().maxCoeff() >= Scalar{1}) {
        return LqrError::NonStabilisable;
    }

    // All checks passed — populate the controller. Eigen's resize
    // is a no-op when the dimensions already match (controller was
    // previously loaded), so this is allocation-free on repeat
    // loads.
    out->K_.resize(::jihad::control::GAIN_TABLE_INPUT_DIM,
                   ::jihad::control::GAIN_TABLE_STATE_DIM);
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_INPUT_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM; ++c) {
            out->K_(static_cast<Eigen::Index>(r),
                    static_cast<Eigen::Index>(c)) =
                candidate_K(static_cast<Eigen::Index>(r),
                            static_cast<Eigen::Index>(c));
        }
    }
    out->P_.resize(::jihad::control::GAIN_TABLE_STATE_DIM,
                   ::jihad::control::GAIN_TABLE_STATE_DIM);
    for (std::uint32_t r = 0; r < ::jihad::control::GAIN_TABLE_STATE_DIM; ++r) {
        for (std::uint32_t c = 0; c < ::jihad::control::GAIN_TABLE_STATE_DIM; ++c) {
            out->P_(static_cast<Eigen::Index>(r),
                    static_cast<Eigen::Index>(c)) =
                candidate_P(static_cast<Eigen::Index>(r),
                            static_cast<Eigen::Index>(c));
        }
    }

    out->p_.A = candidate_A;
    out->p_.B = candidate_B;
    out->p_.moment_max = candidate_moment_max;

    // Q/R remain design-only.  Flight retains the exact artifact A/B because
    // they are part of the executable-controller identity and are validated
    // above; compute() consumes K and moment_max.
    out->dare_iterations_ = 0;

    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// State-error builder.
//
// Priority follows the existing GuidanceCmd contract used by the PID
// cascade (control.cpp::PIDCascadeAutopilot::compute):
//
//   1. quat_cmd present  →  δθ = quat_error_axis(q_meas, q_cmd) = meas − cmd
//   2. otherwise         →  δθ = 0  (regulating to current attitude)
//
//   ω_err = ω_meas − ω_cmd  (zero ω_cmd when none provided)
//
// SIGN (critical — fixed in J-R7.72): the regulator state model is
// δθ̇ = +ω, ω̇ = u (LqrControllerParams::make_default, A(0,3)=+dt), and the
// feedback law u = −K·x drives x → 0. For that model to be PHYSICALLY
// consistent, δθ must satisfy δθ̇ = +ω. The physical attitude kinematics is
// δθ̇ = −ω_meas when δθ = q_cmd − q_meas (the measured attitude advances at
// +ω, q̇ = ½·q⊗[0,ω]; concretely quat_error_axis(q_cmd,q_meas).y = θ_cmd −
// θ_meas ⇒ derivative −θ̇_meas = −ω). So the state MUST be δθ = q_meas − q_cmd
// (= quat_error_axis(q_meas, q_cmd)) ⇒ δθ̇ = +ω, matching the model. Feeding
// δθ = q_cmd − q_meas (the previous code) closed a POSITIVE-feedback loop on
// the real plant (s² + K₂s − K₁ = 0) and diverged — caught by
// test_attitude_regulation_signs.cpp.
// ---------------------------------------------------------------------------
Eigen::VectorXd LqrController::build_state_error(const NavState& nav,
                                                  const GuidanceCmd& cmd) const {
    Eigen::VectorXd x(kStateDim);
    Vector3 dtheta = Vector3::Zero();
    if (cmd.has_quat_cmd) {
        // δθ = q_meas − q_cmd so that δθ̇ = +ω matches the regulator model
        // (δθ̇ = ω, ω̇ = u); u = −K·δθ then drives meas → cmd.
        const Vector4 q_meas = nav.quat;
        const Vector4 q_cmd  = cmd.quat_cmd;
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
// J-GS.1.6 — set_schedule — install a 2-D (Mach × altitude) gain
// schedule that the next `compute()` call will consume.
//
// Activation policy (mirrors the header contract): the schedule is
// considered "active" only when **both** axes have ≥ 1 anchor. A
// default-constructed (empty) `LqrScheduler2D` therefore disables
// scheduling, which is the canonical "revert to static K_" idiom
// callers use to switch operating modes between flight phases.
//
// `std::move` semantics: the parameter is taken by value so the
// caller can pass either an lvalue (copy) or rvalue (move). The
// inner `std::move(schedule)` then hands the storage to `scheduler_`
// without an extra copy. Both Eigen's matrix move and std::vector's
// move are noexcept, so the whole method is noexcept (Rule #26 hot-
// path-friendly even though set_schedule is NOT called from the hot
// path — the noexcept contract still pins the ABI for callers).
// ---------------------------------------------------------------------------
void LqrController::set_schedule(LqrScheduler2D schedule) noexcept {
    const bool has_anchors = schedule.mach_count() > 0
                          && schedule.altitude_count() > 0;
    scheduler_ = std::move(schedule);
    scheduling_active_ = has_anchors;
}

// ---------------------------------------------------------------------------
// compute — the hot-path call.
//
// J-GS.1.6 — when `scheduling_active_` is true, query the 2-D
// scheduler at the current (mach, altitude_m) and use its
// bilinearly-interpolated K instead of the static `K_` captured at
// construction. Otherwise the path is bit-identical to the pre-
// J-GS.1.6 behaviour (Rule #24 backward compat — every existing
// test_lqr_controller fixture must still pass without modification).
//
// (mach, altitude_m) derivation comes from `derive_scheduler_air_data`
// in scheduler_air_data.hpp — see that header for the ISA
// approximation contract and Rule #38 honest disclosure of the gap
// (NavState does not yet carry an `air_data` block; the run-loop's
// authoritative atmosphere table is not coupled here to avoid an
// ABI explosion on every controller backend).
// ---------------------------------------------------------------------------
ControlCmd LqrController::compute(const NavState& nav,
                                   const GuidanceCmd& cmd,
                                   int /*flight_phase*/) {
    const Eigen::VectorXd x = build_state_error(nav, cmd);

    // Select the active gain matrix. The branch is predictable
    // (`scheduling_active_` never changes inside compute) so the
    // pipeline penalty is one mispredict at the boundary between
    // "scheduler installed" and "static K" operating modes — both
    // of which are configured at boot, not per-tick.
    Eigen::MatrixXd K_scheduled;
    Vector3 moment_max_active = p_.moment_max;
    const Eigen::MatrixXd* K_active = &K_;
    if (scheduling_active_) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        // gain_at() bilinearly interpolates + edge-clamps; throws on
        // NaN inputs (Rule #13 fail-loud). derive_scheduler_air_data
        // already guards non-finite NavState fields, so the only NaN
        // path here is a poisoned schedule (a CRC-rotted gain table)
        // — exactly the failure mode the throw is meant to surface.
        const LqrScheduler2D::GainQuery2D scheduled =
            scheduler_.query(air.mach, air.altitude_m);
        K_scheduled = scheduled.K;
        moment_max_active = scheduled.moment_max;
        K_active = &K_scheduled;
    }
    const Eigen::VectorXd u_unsat = -(*K_active) * x;  // 3-vector

    Vector3 u(u_unsat(0), u_unsat(1), u_unsat(2));

    ControlCmd out;
    out.force_body = Vector3::Zero();
    out.saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = moment_max_active(i);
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

}  // namespace jihad::gnc
