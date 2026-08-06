/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/lqr_controller.hpp — Linear-Quadratic Regulator autopilot.
//
// LqrController is the first non-PID inner-loop autopilot in the
// stack.  It linearises the rocket attitude / rate dynamics around
// the trim condition,
//
//     x = [ δθ ; ω ]   ∈ ℝ⁶            // attitude error + body rates
//     u = M_body       ∈ ℝ³            // commanded body moments
//     ẋ = A x + B u
//
// solves the discrete-time algebraic Riccati equation once at
// construction (or whenever `recompute_gain()` is called from a
// gain-scheduling host), and emits
//
//     u = − K x.
//
// The class is *intentionally* not gain-scheduled in v1 — that work
// is J-R3.3.1 follow-up.  A single (A, B, Q, R) tuple is enough to
// close the vaporware gap flagged in `docs/VAPORWARE_AUDIT.md` and
// give the rest of the GNC stack something real to call when the
// wizard selects ``backend = "lqr"``.
//
// Why six states?
//   * Attitude error δθ (small-angle 3-vector, body frame) drives the
//     mid loop in every textbook missile autopilot — same role as
//     the PIDCascadeAutopilot's "K_att" stage.
//   * Body rate ω is the natural inner-loop coordinate; we couple it
//     into the same regulator so the LQR explicitly trades off
//     attitude error against rate.
//   * The user remains free to feed any 6×6 A and 6×3 B; we never
//     hard-code physics.  The compute() path is the *fixed contract*
//     that decides what the 6-vector means in terms of NavState.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-004, SR-CTL-LQR-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/control/gain_table.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/math/dare.hpp"

#include <Eigen/Dense>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// LqrControllerParams
//
// Default values reproduce the small-rocket linearisation used in the
// reference test: a double-integrator attitude model with a unit
// inertia tensor and a 100 ms control period.  Real vehicles inject
// their own (A, B, Q, R) at construction.
// ---------------------------------------------------------------------------
struct LqrControllerParams {
    // Discrete-time state-space model.  `A` is 6×6, `B` is 6×3.
    Eigen::MatrixXd A;
    Eigen::MatrixXd B;

    // Cost matrices.  `Q` ⪰ 0 (state penalty); `R` ≻ 0 (control penalty).
    Eigen::MatrixXd Q;
    Eigen::MatrixXd R;

    // Per-axis moment saturation (roll, pitch, yaw) — same shape as
    // the PID cascade so the wizard can keep one knob for both.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // DARE solver knobs.  Defaults are fine for n=6 problems; the
    // `LqrController` constructor surfaces convergence failures via
    // exceptions.
    jihad::math::DareOptions dare_opts{};

    // Convenience factory: build a default 6-state attitude-rate
    // model `A = [[I, dt·I], [0, I]]`, `B = [[0], [dt·I]]`, with
    // unit Q and small R.  Used by the reference test and as a
    // sanity-check construction path.
    static LqrControllerParams make_default(Scalar dt = Scalar{0.01});
};

// ---------------------------------------------------------------------------
// LqrController
// ---------------------------------------------------------------------------
class LqrController : public AutopilotBackend {
   public:
    explicit LqrController(LqrControllerParams params);
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    // ---------------------------------------------------------------------
    // Design-only noexcept-status factory: validate (A, B, Q, R) and solve
    // DARE. The declaration is shared, but the symbol is implemented in
    // `lqr_controller_design.cpp` and is absent from flight binaries.
    //
    // Why a try-from-params factory when load_from_table already
    // exists? Because R7.3.3 has TWO host-side users:
    //   * The flight binary uses `load_from_table` (R7.3.3a) — gain
    //     table is pre-computed offline.
    //   * The design tools (Monte Carlo, gain scheduling, fleet
    //     re-tuning) still need to call DARE on (A, B, Q, R) tuples
    //     they generate at runtime — but they want the noexcept
    //     status surface for uniform error handling.
    //
    // `noexcept` describes error transport, not runtime suitability. The
    // unbounded Riccati/eigen work remains offline under Rule #6.
    //
    // @req SR-CTL-LQR-LOADER-002 — R7.3.3b / P1c.3b
    // ---------------------------------------------------------------------
    static LqrError try_from_params(LqrControllerParams params,
                                     LqrController* out) noexcept;

    // ---------------------------------------------------------------------
    // R7.3.3a — noexcept factory: load the K/P matrices from a single
    // anchor of a pre-computed gain table (`tools/dare_offline_runner.py`
    // produces the JSON, `tools/pack_gain_table.py` packs it into the
    // binary blob the C++ loader at `jihad::control::load_gain_table`
    // returns as a `GainTableView`).
    //
    // Purpose: the flight binary cannot run `solve_dare` (Eigen heap +
    // exceptions + 5-10 ms cost — AGENTS.md Rule #8 violations). This
    // factory bypasses DARE entirely by *copying* a pre-computed K/P
    // pair into a default-constructed LqrController, leaving (A, B, Q,
    // R) zero-sized (they are not needed for `compute()` — only `K_`
    // is read on the hot path).
    //
    // The factory NEVER throws and NEVER allocates beyond the two
    // `MatrixXd::resize` calls inside (which are fixed-size 3×6 and
    // 6×6 — they hit the small-object Eigen path and reuse storage if
    // `out` was previously loaded).
    //
    // Returns `LqrError::Ok` on success and populates `*out` with the
    // ready-to-call controller. Any failure leaves `*out` untouched
    // and surfaces a specific enum value so the operator boot log
    // shows precisely which precondition broke.
    //
    // @req SR-CTL-LQR-LOADER-001 — R7.3.3a / P1c.3a
    // ---------------------------------------------------------------------
    static LqrError load_from_table(
        const ::jihad::control::GainTableView& view,
        std::uint32_t anchor_index,
        LqrController* out) noexcept;

    // ---------------------------------------------------------------------
    // R7.3.3a — default constructor for the noexcept factory above.
    // Leaves all matrices empty. Flight binding code must not publish this
    // object until `load_from_table` and schedule validation both succeed.
    // ---------------------------------------------------------------------
    LqrController() noexcept = default;

    // AutopilotBackend interface.
    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override {}  // Stateless given (P, K) are computed once.
    const char* name() const noexcept override { return "lqr"; }

    // Read-only views for diagnostics + tests.
    const LqrControllerParams& params() const noexcept { return p_; }
    const Eigen::MatrixXd& gain() const noexcept { return K_; }
    const Eigen::MatrixXd& cost_to_go() const noexcept { return P_; }
    int dare_iterations() const noexcept { return dare_iterations_; }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::Lqr;
        d.has_lqr_diagnostics = true;
        d.lqr_gain_rows = static_cast<int>(K_.rows());
        d.lqr_gain_cols = static_cast<int>(K_.cols());
        d.lqr_gain_fro_norm =
            K_.size() > 0 ? static_cast<Scalar>(K_.norm()) : Scalar{0};
        d.lqr_cost_trace =
            (P_.size() > 0 && P_.rows() == P_.cols())
                ? static_cast<Scalar>(P_.trace())
                : Scalar{0};
        d.lqr_dare_iterations = dare_iterations_;
        // J-GNC-GAINTRACE — the leading diagonal of the feedback gain K as the
        // per-tick active-gain trace. With a 2-D (Mach × altitude) schedule
        // installed these vary each tick, so the live time-history proves the
        // schedule is traversed (the aggregate `lqr_gain_fro_norm` cannot).
        int ng = static_cast<int>(K_.rows());
        if (static_cast<int>(K_.cols()) < ng) ng = static_cast<int>(K_.cols());
        if (ng > AutopilotDiagnostics::kMaxActiveGains) {
            ng = AutopilotDiagnostics::kMaxActiveGains;
        }
        d.has_active_gains = ng > 0;
        d.active_gain_count = ng;
        for (int i = 0; i < ng; ++i) {
            d.active_gains[static_cast<std::size_t>(i)] =
                static_cast<Scalar>(K_(i, i));
        }
        return d;
    }

    // Recompute K from the current (A, B, Q, R).  A scheduler can call
    // this between flight phases without re-allocating the controller.
    void recompute_gain();

    // ---------------------------------------------------------------------
    // J-GS.1.6 — install a 2-D (Mach × altitude) gain schedule.
    //
    // After this call, `compute()` queries `schedule.gain_at(mach,
    // altitude_m)` each tick (with `mach`/`altitude_m` derived from
    // `NavState` via `jihad::gnc::derive_scheduler_air_data` — see
    // `scheduler_air_data.hpp` for the ISA derivation contract and its
    // approximation budget per Rule #34) instead of using the static
    // `K_` captured at construction. Pass a default-constructed
    // (empty) `LqrScheduler2D` to disable scheduling and revert to
    // the static `K_` path — this is the **only** way to disable a
    // previously-installed schedule (Rule #24 backward-compat: the
    // class shipped without scheduling, the static path must remain
    // a first-class operating mode).
    //
    // The schedule is taken **by value + move** so the caller does
    // not have to keep its own copy alive. Move is `noexcept`
    // (`std::vector<…>::operator=(std::vector&&)` is noexcept; Eigen's
    // matrix move is `noexcept` by static_assert), so this method
    // honours Rule #26 — no allocation, no throw, suitable to call
    // at boot once or between flight phases (NOT inside the tick
    // body, which would race the `compute()` reader).
    //
    // Activation policy: a schedule whose **either axis is empty** is
    // treated as "no schedule installed" (`scheduling_active_` set to
    // `false`). This makes the "disable" idiom
    // `set_schedule(LqrScheduler2D{})` work without a sentinel
    // (default-constructed `LqrScheduler2D` has both axes empty per
    // its own contract).
    //
    // Dimension check (Rule #38 honest disclosure): we do NOT
    // validate that `schedule.gain_rows() x gain_cols()` matches
    // the static `K_`'s 3×6 shape. The 2-D scheduler's own
    // `validate_grid` enforces shape uniformity *across* its anchors,
    // but not against any external K. If the operator hands us a
    // 4×8 grid while the static K is 3×6, the matrix-vector
    // product `K_active * x` inside `compute()` will fail loudly
    // (Eigen's runtime assertion → throw on host, trap on ARM —
    // exactly the Rule #13 fail-loud the codebase relies on
    // elsewhere). The alternative (a constructor-time shape gate)
    // would couple this method to the static K's lifetime in a way
    // that the J-GS.1.5 batch-design tool would have to mirror, so
    // we let the math layer enforce the invariant.
    //
    // @req SR-CTL-LQR-SCHED2D-RUNTIME-001 (registered in
    //   docs/system/SRS.yaml — J-R7.SR-BACKFILL-2)
    // ---------------------------------------------------------------------
    void set_schedule(LqrScheduler2D schedule) noexcept;

    // True iff a non-empty schedule is currently installed (both axes
    // have ≥ 1 anchor). False after default construction, after
    // `set_schedule(LqrScheduler2D{})`, or after `set_schedule` with
    // an empty axis.
    bool scheduling_active() const noexcept { return scheduling_active_; }

    // Read-only access to the installed schedule. Returns a reference
    // to a default-constructed `LqrScheduler2D` when no schedule is
    // installed (so the caller can introspect `mach_count() == 0` to
    // detect the empty case without a separate `scheduling_active()`
    // guard). Useful for diagnostics + tests.
    const LqrScheduler2D& schedule() const noexcept { return scheduler_; }

   private:
    LqrControllerParams p_;
    Eigen::MatrixXd K_;            // 3×6 (or m×n in general) — static fallback path
    Eigen::MatrixXd P_;             // n×n cost-to-go
    int dare_iterations_ = 0;

    // J-GS.1.6 — optional 2-D scheduler. Empty (default-constructed)
    // means "no scheduling — use static K_". Move-only-by-policy in
    // `set_schedule`; never reassigned inside the hot path.
    LqrScheduler2D scheduler_;
    bool scheduling_active_ = false;

    // Build the 6-vector x = [δθ ; ω] from NavState + GuidanceCmd.
    Eigen::VectorXd build_state_error(const NavState& nav,
                                       const GuidanceCmd& cmd) const;
};

// ---------------------------------------------------------------------------
// Throws when the (A, B, Q, R) tuple violates LQR sanity (non-square
// gain, dimension mismatch with the 6/3 contract, etc.).
// ---------------------------------------------------------------------------
class LqrConfigError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

}  // namespace jihad::gnc
