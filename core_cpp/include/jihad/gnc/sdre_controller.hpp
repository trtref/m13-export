/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/sdre_controller.hpp — State-Dependent Riccati Equation autopilot.
//
// SDRE (Çimen 2008, "State-Dependent Riccati Equation (SDRE) Control: A
// Survey"; Mracek & Cloutier 1998) is the nonlinear generalisation of the
// LQR that ships beside it (jihad/gnc/lqr_controller.hpp). Instead of one
// (A, B) linearisation frozen at a trim point, SDRE re-expresses the plant
// pointwise in State-Dependent Coefficient (SDC) form
//
//     ẋ = A(x)·x + B(x)·u
//
// and re-solves the discrete Riccati equation AT THE CURRENT OPERATING
// POINT, giving a state-varying gain K(x) and the control law
//
//     u = −K(x)·x  (per-axis moment-saturated).
//
// State / input contract — identical to the LQR regulator (Rule #23), so
// the two backends are drop-in interchangeable in the wizard and share the
// same `build_state_error` semantics:
//
//     x = [δθ_x, δθ_y, δθ_z, p, q, r]ᵀ ∈ ℝ⁶   // attitude error + body rates
//     u = [M_x, M_y, M_z]ᵀ            ∈ ℝ³   // commanded body moments
//
// with δθ = quat_error_axis(q_meas, q_cmd) (the SAME sign convention the
// LQR fixed in J-R7.72 — δθ = q_meas − q_cmd so δθ̇ = +ω matches the model
// and u = −K·δθ drives meas → cmd).
//
// ── Two execution paths ────────────────────────────────────────────────
//
// Rule #8 (target-profile explicitness) + Rule #26 (bounded WCET) split
// the controller into two paths selected by `online_solve`:
//
//   Path A — TABULATED (default, `online_solve = false`, ALL profiles inc.
//     `mcu`). K(x) is pre-computed offline on an SDC operating grid
//     (`tools/sdre_design.py`, Phase 7) and shipped as a gain table. The
//     runtime performs NO Riccati solve — it either reads a single anchor
//     (`load_from_table`) or bilinearly interpolates a 2-D (Mach ×
//     altitude) schedule (`set_schedule`, reusing `LqrScheduler2D`,
//     Rule #23). This is the mcu-safe path: no heap, no unbounded loop,
//     no exceptions.
//
//   Path B — ONLINE (advanced, `online_solve = true`, `linux` /
//     `accelerated` ONLY — the endpoint rejects `mcu + online_solve` with
//     HTTP 422, Rule #8). Every `riccati_update_decimation` ticks the
//     controller builds the SDC (A_d, B_d) from the live (q̄, V, p, q, r)
//     and re-solves via a BOUNDED Kleinman warm-start
//     (`jihad::math::kleinman_refine`, capped at `kleinman_max_iterations`
//     — Rule #26). The iteration is AMORTISED across ticks: the previous
//     P is carried forward as the warm-start seed, so the slowly-moving
//     operating point converges in a few bounded steps rather than one
//     unbounded solve. Between updates (and on non-convergence) the last
//     valid gain is HELD; if no valid gain exists yet, zero moment is
//     emitted and `sdre_used_fallback` is raised (Rule #13 fail-loud).
//
// Rule #104 — SDRE is a SELECTABLE controller, NOT a catalog default. It
// is discoverable via `/api/algorithms/list?kind=control` and pickable in
// the wizard, but no `GNC_ARCHETYPES.yaml::recommended.control` points at
// it. Fixed size 6×3 throughout (Rule #26 no heap on Path B).
//
// **Determinism** (Rule #20): the SDC build + fixed-point recursion are
// pure floating-point (Eigen LDLT + dense products) pinned by the
// project's `-ffp-contract=off …` flags, so the same NavState/GuidanceCmd
// sequence yields the same moments bit-exactly across runs, builds, and
// the C++/Python/WASM parity axes. The controller carries state (P_prev,
// K_last, tick counter) BY VALUE inside the instance — no global, no
// static, no RNG, no wall clock (Rule #45 encapsulated state).
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-002, SR-CTL-SDRE-003,
//      SR-CTL-SDRE-004, SR-CTL-SDRE-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/control/gain_table.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/sdre_error.hpp"
#include "jihad/gnc/sdre_sdc_model.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/math/dare.hpp"
#include "jihad/math/sd_dre.hpp"

#include <Eigen/Dense>
#include <cstdint>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SdreControllerParams — SDRE tuning + airframe model.
//
// Q/R weights follow the LQR convention (attitude error penalised harder
// than rate). The aero + geometry + inertia scalars are catalog-DERIVED
// (Rule #37 — `gnc_factories.py` fills them from the signed vehicle's
// aerodynamic + mass properties, never hand-typed magic numbers). All
// default to zero so a bare `make_default()` instance is a safe passthrough
// until real params are injected.
// ---------------------------------------------------------------------------
struct SdreControllerParams {
    // Cost weights (diagonal). Steady-state phase.
    Vector3 Q_attitude{10.0, 10.0, 10.0};  // per rad² of attitude error
    Vector3 Q_rate{1.0, 1.0, 1.0};         // per (rad/s)² of body rate
    Vector3 R_control{1.0, 1.0, 1.0};      // per (N·m)² of moment

    // Optional per-phase weight schedule (terminal phase = tighter track,
    // softer control). Selected by the `flight_phase` argument to compute()
    // when `per_phase_weights` is true; otherwise the steady-state weights
    // above are used for every phase (bit-exact legacy path, Rule #24).
    bool per_phase_weights = false;
    Vector3 Q_attitude_terminal{2.5, 2.5, 2.5};
    Vector3 Q_rate_terminal{0.25, 0.25, 0.25};
    Vector3 R_control_terminal{3.0, 3.0, 3.0};

    // Aerodynamic moment derivatives (catalog-derived, Rule #37).
    Scalar cm_alpha_per_rad = 0.0, cm_delta_per_rad = 0.0, cm_q = 0.0;
    Scalar cn_beta_per_rad = 0.0, cn_delta_per_rad = 0.0, cn_r = 0.0;
    Scalar cl_delta_per_rad = 0.0, cl_p = 0.0;

    // Reference geometry (catalog-derived).
    Scalar ref_area_m2 = 0.0, ref_length_m = 0.0;

    // Principal inertia, body frame (catalog-derived).
    Scalar Ixx = 0.0, Iyy = 0.0, Izz = 0.0;

    // Path selector + online-solve knobs (Path B only).
    bool online_solve = false;            // false ⇒ Path A (tabulated, mcu-safe)
    int riccati_update_decimation = 10;   // re-solve every N ticks (Rule #26)
    int kleinman_max_iterations = 5;      // warm-start iteration cap (Rule #26)

    // Dynamic-pressure floor (Pa): the SDC is built at max(q̄, this) so the
    // (A(x), B(x)) pair stays stabilisable (B ∝ q̄; at q̄ → 0 the airframe
    // has no aero control authority and the solve degenerates). Trades
    // physical fidelity below the floor for a well-posed solve; the fins
    // saturate downstream anyway (Rule #34 — registered
    // `sdre-sdc-parameterization`).
    Scalar q_bar_floor_pa = 100.0;

    // Per-axis moment saturation (roll, pitch, yaw) — same shape as LQR /
    // PID so the wizard keeps one knob for every backend.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // Control period (s) used to Euler-discretise the SDC.
    Scalar default_dt = 0.01;

    // SD-DARE solver knobs (tolerance + regulariser; max_iterations for the
    // per-tick refine is `kleinman_max_iterations` above, NOT this).
    jihad::math::DareOptions dare_opts{};

    // Convenience factory: mcu-safe default (Path A, tabulated, zero
    // airframe). Used by the algorithm-registry stub + the reference test.
    static SdreControllerParams make_default(Scalar dt = Scalar{0.01});
};

// ---------------------------------------------------------------------------
// SdreController
// ---------------------------------------------------------------------------
class SdreController : public AutopilotBackend {
   public:
    explicit SdreController(SdreControllerParams params);

    // Default constructor — safe passthrough (zero gain, zero moment) until
    // `load_from_table` / `set_schedule` populates a gain, or `online_solve`
    // params drive the online path. noexcept, no allocation.
    SdreController() noexcept = default;

    // AutopilotBackend interface.
    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "sdre"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override;

    // ── Path A — tabulated gain loaders ────────────────────────────────
    //
    // load_from_table — noexcept factory copying a single (K, P) anchor from
    // a pre-computed gain table (same layout as the LQR loader, Rule #23).
    // No solve, no throw, no allocation. Any failure leaves `*out` untouched
    // and returns a specific SdreError. Populates the STATIC tabulated gain
    // used when no 2-D schedule is installed.
    //
    // @req SR-CTL-SDRE-005
    static SdreError load_from_table(
        const ::jihad::control::GainTableView& view,
        std::uint32_t anchor_index,
        SdreController* out) noexcept;

    // set_schedule — install a 2-D (Mach × altitude) gain schedule for the
    // tabulated path (reuses LqrScheduler2D, Rule #23). Pass a
    // default-constructed (empty) schedule to disable scheduling and revert
    // to the static tabulated gain. noexcept (move-only, Rule #26). A
    // schedule is "active" only when BOTH axes carry ≥ 1 anchor.
    void set_schedule(LqrScheduler2D schedule) noexcept;
    bool scheduling_active() const noexcept { return scheduling_active_; }
    const LqrScheduler2D& schedule() const noexcept { return scheduler_; }

    // ── Introspection (diagnostics + tests) ────────────────────────────
    const SdreControllerParams& params() const noexcept { return p_; }
    // Last gain actually applied (3×6). On Path A this is the static /
    // scheduled table gain; on Path B the last online-solved gain.
    const Eigen::Matrix<Scalar, 3, 6>& last_gain() const noexcept {
        return K_last_;
    }
    // Last converged cost-to-go Riccati matrix (6×6). On Path B this is the
    // `sol.P` adopted by the most recent successful online solve (the warm-
    // start seed for the next tick); on Path A it stays at the seed `Q`.
    // Exposed so the offline design tool (`tools/sdre_design.py`) can emit
    // pack-compatible gain-table anchors (K, P) — Rule #36 honest provenance.
    const Eigen::Matrix<Scalar, 6, 6>& last_riccati() const noexcept {
        return P_prev_;
    }
    bool has_valid_gain() const noexcept { return has_valid_gain_; }

   private:
    SdreControllerParams p_;

    // Airframe model + cost matrices, materialised once from `p_`.
    SdcAeroModel aero_{};
    Eigen::Matrix<Scalar, 6, 6> Q_steady_ = Eigen::Matrix<Scalar, 6, 6>::Zero();
    Eigen::Matrix<Scalar, 3, 3> R_steady_ = Eigen::Matrix<Scalar, 3, 3>::Zero();
    Eigen::Matrix<Scalar, 6, 6> Q_terminal_ =
        Eigen::Matrix<Scalar, 6, 6>::Zero();
    Eigen::Matrix<Scalar, 3, 3> R_terminal_ =
        Eigen::Matrix<Scalar, 3, 3>::Zero();

    // Path A — static tabulated gain (zero until load_from_table succeeds).
    Eigen::Matrix<Scalar, 3, 6> K_table_ = Eigen::Matrix<Scalar, 3, 6>::Zero();
    LqrScheduler2D scheduler_;
    bool scheduling_active_ = false;

    // Path B — online-solve carried state (Rule #45 encapsulated).
    Eigen::Matrix<Scalar, 6, 6> P_prev_ = Eigen::Matrix<Scalar, 6, 6>::Zero();
    std::uint32_t tick_counter_ = 0;
    // True once the one-time COLD solve (large cap, seed = Q) has been
    // attempted; every subsequent solve is a bounded Kleinman warm-start.
    bool cold_solve_done_ = false;

    // Gain last APPLIED (both paths write this; compute() reads it).
    Eigen::Matrix<Scalar, 3, 6> K_last_ = Eigen::Matrix<Scalar, 3, 6>::Zero();
    bool has_valid_gain_ = false;

    // Diagnostics snapshot from the most recent compute().
    int diag_riccati_iterations_ = 0;
    Scalar diag_gain_fro_norm_ = 0.0;
    bool diag_pointwise_stabilizable_ = false;
    bool diag_used_fallback_ = false;
    Scalar diag_q_bar_pa_ = 0.0;

    // Materialise `aero_`, Q/R matrices, and the warm-start seed from `p_`.
    void ingest_params() noexcept;
    // Build x = [δθ ; ω] ∈ ℝ⁶ from NavState + GuidanceCmd (LQR-identical).
    Eigen::Matrix<Scalar, 6, 1> build_state_error(
        const NavState& nav, const GuidanceCmd& cmd) const noexcept;
    // Path B — refresh K_last_/P_prev_ by re-solving the SD-DARE at the
    // current operating point (bounded Kleinman warm-start).
    void refresh_online_gain(const NavState& nav, int flight_phase) noexcept;
};

}  // namespace jihad::gnc
