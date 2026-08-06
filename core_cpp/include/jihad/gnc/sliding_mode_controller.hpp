/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/sliding_mode_controller.hpp — Sliding-Mode inner-loop autopilot.
//
// Closes the `sliding-mode-control` controller backend that the wizard
// already exposes for selection.  This is **not** the terminal guidance
// law (`SlidingModeGuidance`) — that one runs in the outer loop and
// emits acceleration commands.  This class runs in the *inner* loop,
// replacing the cascaded PID / LQR / MPC autopilot, taking attitude +
// rate state and producing body-moment commands `M_body`.
//
// Algorithm (Slotine-Li 1991, Khalil "Nonlinear Systems" ch. 14;
// Yanushevsky 2018 §6.3 for the missile-attitude formulation):
//
//   Sliding surface:
//
//     s = Λ · δθ + ω           ∈ ℝ³                     (1)
//
//   where Λ is a 3×3 symmetric positive-definite "manifold-speed"
//   matrix (typically diagonal).  When `s = 0` the closed-loop motion
//   is governed by  δθ̇ = −Λ · δθ,  i.e. exponential decay of
//   attitude error with a per-axis time constant 1/Λᵢᵢ.
//
//   Control law (boundary-layer SMC):
//
//     u = −Λ · ω − K · sat(s / Φ) − η · s              (2)
//
//   where:
//
//     Λ        — manifold matrix (positive-definite);
//     K        — robust-control gain (≥ disturbance supremum);
//     Φ        — boundary-layer thickness (3-vector;
//                Φᵢ > 0 → sat replaces sign, killing chatter);
//     η        — linear reaching gain (≥ 0);
//     sat(x)ᵢ  — clamp(xᵢ, −1, +1).
//
//   The first term is the equivalent control (cancels the natural
//   drift `Λ·ω` of (1) under the unit-inertia plant), the second is
//   the discontinuous reaching action smoothed by the boundary layer,
//   and the third is the linear part of the reaching law that
//   accelerates convergence near `s = 0`.
//
// Lyapunov argument
// -----------------
// V = ½ sᵀ s satisfies, outside the boundary layer (|sᵢ| > Φᵢ),
//
//     V̇ = sᵀ ṡ = sᵀ (Λ ω̇) = sᵀ (Λ u + Λ²ω)            (continuous)
//        = sᵀ (−K · sign(s) − η · s)
//        ≤ −Kₘᵢₙ ‖s‖₁ − η ‖s‖²                          < 0,
//
// hence finite-time reach to the boundary layer when K > 0.  Inside
// the boundary layer the saturation degenerates into a linear
// high-gain feedback, which gives exponential settling without
// chatter — the textbook trade-off (Slotine-Li 1991 §7.4).
//
// Plant assumption
// ----------------
// ``J`` (default Identity ⇒ unit-inertia plant) carries the body inertia
// tensor so the controller's reaching law is sized in rad/s² — INDEPENDENT
// of the airframe's mass distribution. The compute() multiplies the
// reaching acceleration by ``J`` to emit the body MOMENT (N·m) the runner
// expects, and ADDS the gyroscopic coupling ``ω×(J·ω)`` so the rate axis
// is decoupled from pitch/yaw on a real missile with a small Ixx (Slotine-
// Li §7.5; Sanner & Slotine 1992 "Gaussian networks for direct adaptive
// control").
//
// Concretely the closed-loop equivalent control the controller realises
// (with v ≜ −Λ·ω − K·sat(s/Φ) − η·s, the desired body angular
// acceleration, rad/s²) is
//
//     M_body = J·v + ω×(J·ω)        ⇒        ω̇ = v      (on the real plant)
//
// because the Euler equation ``ω̇ = J⁻¹·(M_body − ω×J·ω)`` cancels the
// gyroscopic term and recovers the nominal sliding manifold ``s = Λδθ+ω``.
//
// ``J`` defaults to the Identity so a generic unit-inertia call site
// (the wizard pre-vehicle preview, the closed-loop sign test, the
// acceptance-metric harness on the canonical plant) is bit-exact with
// the pre-J field behaviour — and SlidingModeControllerParams::make_default
// leaves it at Identity. ``controls_design.design_smc`` sets it to the
// airframe's real diagonal tensor (Ixx, Iyy, Izz) before construction.
// Off-diagonal entries are accepted (a future non-principal-axis airframe)
// but the make_default / design_smc paths write diagonal matrices; the
// constructor's positive-definite check guards against a malformed tensor.
//
// State + input contract  (matches LqrController)
// -----------------------------------------------
// x = [δθ ; ω]  ∈ ℝ⁶,    u = M_body  ∈ ℝ³.
//
// @req SR-CTL-SMC-001, SR-CTL-SMC-002, SR-CTL-SMC-003
// @req SR-CTL-SMC-004, SR-CTL-SMC-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler
#include "jihad/gnc/smc_scheduler_2d.hpp"  // J-R-CTRL-1-WIRE-smc
#include "jihad/gnc/types.hpp"

#include <Eigen/Dense>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Parameters.
// ---------------------------------------------------------------------------
struct SlidingModeControllerParams {
    // Manifold matrix Λ (positive-definite, 3×3).  Diagonal entries
    // set the per-axis decay rate of δθ when on the surface.  Default
    // 5·I gives a 200 ms attitude time constant — typical for a
    // tactical-rocket inner loop.
    Eigen::Matrix3d Lambda = Eigen::Matrix3d::Identity() * 5.0;

    // Robust-control gain K (positive, 3-vector).  Should exceed the
    // sup-norm of the body-frame disturbance acceleration; default
    // 5 rad/s² is a generous static value for the canonical model.
    Vector3 K{5.0, 5.0, 5.0};

    // Boundary-layer thickness Φ (3-vector, all positive).  Smaller
    // → faster but more chatter.  Default 0.1 rad/s gives a smooth
    // command on a 10 ms control loop.
    Vector3 Phi{0.1, 0.1, 0.1};

    // Linear reaching gain η ≥ 0 (scalar).  η > 0 shortens the time
    // to enter the boundary layer; η = 0 reproduces the textbook
    // Slotine-Li law.  Default chosen so the linear part dominates
    // the discontinuous part once |s| < ~1 rad/s.
    Scalar eta = 5.0;

    // Per-axis moment saturation (roll, pitch, yaw) — same shape as
    // LqrController so the wizard keeps a single moment_max knob.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // Body inertia tensor J (kg·m²). Identity ⇒ the canonical unit-inertia
    // plant the make_default gains assume; the airframe's real diagonal
    // tensor (Ixx, Iyy, Izz) makes the reaching law airframe-aware
    // (Slotine-Li §7.5). The constructor enforces J ≻ 0 (LDLT).
    Eigen::Matrix3d J = Eigen::Matrix3d::Identity();

    // Convenience factory: defaults that pair with the canonical
    // 6-state unit-inertia model used by LqrControllerParams::make_default.
    // The `dt` argument is currently unused (continuous-time law) but
    // accepted so the catalog wiring matches LQR / MPC.
    static SlidingModeControllerParams make_default(Scalar dt = Scalar{0.01});
};

// ---------------------------------------------------------------------------
// SlidingModeController
// ---------------------------------------------------------------------------
class SlidingModeController : public AutopilotBackend {
   public:
    explicit SlidingModeController(SlidingModeControllerParams params);

    // AutopilotBackend interface.
    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override {
        last_s_.setZero();
        last_u_unsat_.setZero();
    }
    const char* name() const noexcept override { return "sliding-mode-control"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    // Read-only views for diagnostics + tests.
    const SlidingModeControllerParams& params() const noexcept { return p_; }
    const Vector3& last_sliding_surface() const noexcept { return last_s_; }
    const Vector3& last_unsaturated_command() const noexcept {
        return last_u_unsat_;
    }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::SlidingMode;
        d.has_sliding_diagnostics = true;
        d.sliding_surface = last_s_;
        d.unsat_moment_body = last_u_unsat_;
        return d;
    }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **declared_but_scalar** (`MDB.yaml::sliding-mode-control::
    // supports_scheduling = declared_but_scalar`). The SMC sliding
    // manifold matrix `Λ`, reach gain `K`, and boundary-layer
    // thickness `Φ` are all natural candidates for Mach × altitude
    // scheduling (the airframe's inertia tensor varies through the
    // boost phase). Wiring that lives in J-R-CTRL-1-WIRE-smc (see
    // MOCK_DEBT::controller-scheduling-smc-wire-pending). Until then,
    // `compute()` continues to use the static `SlidingModeControllerParams`.
    //
    // Identical stash-and-warn contract as the other 4 declared_but_scalar
    // controllers — see `PIDCascadeAutopilot::set_schedule` for the full
    // docstring (disable idiom, one-time warning, backward compat).
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // J-R-CTRL-1-WIRE-smc (2026-06-03) — per-family overload that
    // replaces the stash slot with a live scheduler `compute()`
    // queries each tick. Mirrors `PIDCascadeAutopilot::set_schedule
    // (PidCascadeScheduler2D)` from J-R-CTRL-1-WIRE-pid-cascade.
    //
    // Empty `SmcScheduler2D{}` = the "disable" idiom (reverts to
    // static `p_` gains bit-exact). The 7-field payload covers
    // K/Phi (Vector3 each) + eta (scalar); the 3×3 Lambda matrix
    // stays on the static `SlidingModeControllerParams` (design-
    // time per plan — built from aero, not envelope-dependent).
    void set_schedule(SmcScheduler2D scheduler) noexcept;

    bool scheduling_stashed() const noexcept { return stash_anchor_count_ > 0; }
    const char* stashed_scheduler_kind() const noexcept {
        return stash_kind_;
    }
    int stashed_anchor_count() const noexcept { return stash_anchor_count_; }

    // True iff the per-family overload was called with a non-empty
    // scheduler. When true, `compute()` queries the scheduler each tick.
    bool scheduling_active() const noexcept {
        return scheduler_.anchor_count() > 0;
    }
    const SmcScheduler2D& scheduler() const noexcept { return scheduler_; }

   private:
    SlidingModeControllerParams p_;
    Vector3 last_s_ = Vector3::Zero();
    Vector3 last_u_unsat_ = Vector3::Zero();

    // Same state-error builder as LqrController — kept in sync so all
    // three controllers see the same x₀ for any (nav, cmd).
    Eigen::VectorXd build_state_error(const NavState& nav,
                                       const GuidanceCmd& cmd) const;

    // J-R-CTRL-1 (Rule #46) — declared_but_scalar stash slot.
    const char* stash_kind_ = "";
    int stash_anchor_count_ = 0;
    bool stash_warning_emitted_ = false;

    // J-R-CTRL-1-WIRE-smc (2026-06-03) — live SMC gain scheduler.
    // Default-constructed empty; `set_schedule(SmcScheduler2D)`
    // installs a live grid + activates the tick-body query path.
    SmcScheduler2D scheduler_;
};

// ---------------------------------------------------------------------------
// Exception thrown when params violate the controller contract
// (negative gains, non-positive boundary layer, mis-shaped Λ, etc.).
// ---------------------------------------------------------------------------
class SlidingModeControllerConfigError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

}  // namespace jihad::gnc
