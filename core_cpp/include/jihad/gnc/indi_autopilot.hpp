/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/indi_autopilot.hpp — Incremental Nonlinear Dynamic
// Inversion (Sieberling, Chu & Mulder, AIAA J. Guidance 2010).
//
// The idea
// --------
// Classical NDI (nonlinear dynamic inversion) requires a perfect plant
// model: it computes
//
//     u = G(x)⁻¹ · (ν − f(x))
//
// where `ν` is the desired closed-loop derivative and `f(x), G(x)` are
// the plant's drift and control-effectiveness functions.  Errors in
// `f(x)` (typically aero) feed straight into `u`.
//
// INDI sidesteps `f(x)` entirely by working in *increments*.  At sample
// time k:
//
//     ω̇_meas    : measured (or filtered) angular acceleration
//     u_prev    : the deflection commanded at sample k-1
//     ν_cmd     : desired ω̇ from outer loop
//
// Then the incremental update is
//
//     u_cmd  =  u_prev  +  G(x)⁺ · ( ν_cmd  −  ω̇_meas )                       (eq. 14, Sieberling 2010)
//
// `f(x)` cancels out by subtraction of the same plant evaluated one
// sample apart.  Only the **control effectiveness** `G(x)` must still
// be modelled — and that's typically much better-known than the full
// drift dynamics (Cmα, Cnβ, etc.).
//
// What this class implements
// --------------------------
//   * Three-axis tactical-rocket geometry (roll, pitch, yaw).
//   * `G(x)` supplied per call (3 × 3) — caller is free to make it
//     constant, Mach-scheduled, or even a callable on `(α, β, M)`.
//   * First-order low-pass filter on `ω` to derive `ω̇_meas`
//     (configurable cutoff; SR-CTL-INDI-002).
//   * Per-axis moment saturation matching `PIDCascadeAutopilot` /
//     `ThreeLoopAutopilot`.
//   * Pseudo-inverse fallback: when `G(x)` is rank-deficient, the
//     algorithm falls back to a damped-least-squares pinv with
//     `g_pinv_damping`, throwing if the user requested it via
//     `throw_on_singular = true`.
//
// What this class does *not* do
// -----------------------------
//   * Outer-loop accel→ω̇ guidance — the caller (typically the
//     `AutopilotBackend` chain) supplies `ν_cmd` directly.  Examples:
//     pair this INDI with a `ThreeLoopAutopilot` or a `LinearMpc`
//     on top.
//   * Schedule `G(x)` automatically — the caller passes the matrix.
//
// @req SR-CTL-INDI-001, SR-CTL-INDI-002, SR-CTL-INDI-003

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler
#include "jihad/gnc/indi_scheduler_2d.hpp"  // J-R-CTRL-1-WIRE-indi
#include "jihad/gnc/types.hpp"

#include <Eigen/Core>

#include <optional>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Tunable parameters.
// ---------------------------------------------------------------------------
struct IndiAutopilotParams {
    // Default control effectiveness G ∈ ℝ³ˣ³ (body roll / pitch / yaw
    // → fin moment).  The caller may override per-tick by writing
    // `set_control_effectiveness(...)`.  Diagonal default ≈ "all axes
    // contribute equally" — must be overridden in production.
    Matrix3 control_effectiveness = Matrix3::Identity();

    // Damping factor for the pseudo-inverse fallback when G is
    // ill-conditioned.  In well-conditioned cases this has zero effect.
    Scalar g_pinv_damping = 1e-6;

    // First-order low-pass filter cutoff for derivative estimation
    // (rad/s).  ω̇ ≈ (ω - ω_filtered_prev) · (1 − exp(−ω_c·dt)) / dt.
    Scalar omega_dot_cutoff_hz = 50.0;

    // Per-axis (roll, pitch, yaw) saturation on the moment command.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // Default fallback dt when nav.t is absent (first call).
    Scalar default_dt = 0.001;

    // If true, raise instead of falling back to damped pseudo-inverse
    // when G is singular (used in DAL-B units that prefer fail-loud).
    bool throw_on_singular_g = false;
};

// ---------------------------------------------------------------------------
// IndiAutopilot
// ---------------------------------------------------------------------------
class IndiAutopilot : public AutopilotBackend {
   public:
    explicit IndiAutopilot(IndiAutopilotParams params = {});

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "dynamic-inversion"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains =
            GuidanceOutputDomain::AngularAccelerationBody;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AngularAccelerationBody;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    const IndiAutopilotParams& params() const noexcept { return p_; }

    // Per-tick override — the caller may re-write G(x) before the next
    // `compute()` call (e.g. Mach-scheduled effectiveness).
    void set_control_effectiveness(const Matrix3& G) noexcept {
        p_.control_effectiveness = G;
    }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **declared_but_scalar** (`MDB.yaml::dynamic-inversion::
    // supports_scheduling = declared_but_scalar`). INDI already exposes
    // `set_control_effectiveness(...)` for per-tick `G(x)` override —
    // wiring a 2-D scheduler that calls it once per tick is the natural
    // J-R-CTRL-1-WIRE-indi follow-up (see
    // MOCK_DEBT::controller-scheduling-indi-wire-pending). Until then,
    // installing a non-empty schedule emits a one-time stash warning and
    // leaves `compute()` on the legacy static `G(x)` path.
    //
    // Identical contract to PIDCascadeAutopilot::set_schedule — see
    // that docstring for the disable-idiom + backward-compat semantics.
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // J-R-CTRL-1-WIRE-indi (2026-06-03) — per-family overload that
    // replaces the stash slot with a live scheduler `compute()`
    // queries each tick. Mirror of the smc/lmpc/pid-cascade/l1
    // pattern. The 11-field payload (G 3×3 + g_pinv_damping +
    // omega_dot_cutoff_hz) is the HEADLINE INDI envelope-tunable
    // knob — fin authority varies strongly with dynamic pressure.
    //
    // Empty `IndiScheduler2D{}` = the "disable" idiom (reverts to
    // static `p_` bit-exact).
    //
    // **Interaction with `set_control_effectiveness(...)`**: the two
    // paths are MUTUALLY EXCLUSIVE — if a scheduler is installed,
    // `compute()` overwrites `p_.control_effectiveness` from the
    // scheduler each tick (the scheduler wins). Callers using the
    // imperative `set_control_effectiveness(...)` setter MUST NOT
    // also install a scheduler — pick one path.
    void set_schedule(IndiScheduler2D scheduler) noexcept;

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
    const IndiScheduler2D& scheduler() const noexcept { return scheduler_; }

    // Diagnostics (read-only) for telemetry / unit tests.
    const Vector3& filtered_omega() const noexcept { return omega_filt_; }
    const Vector3& last_moment() const noexcept { return last_moment_; }
    const Vector3& last_omega_dot_meas() const noexcept {
        return omega_dot_meas_;
    }

   private:
    IndiAutopilotParams p_;

    // First-order low-pass filter state.
    Vector3 omega_filt_     = Vector3::Zero();
    bool omega_filt_init_   = false;

    // Output of the previous tick (needed by the increment formula).
    Vector3 last_moment_    = Vector3::Zero();
    Vector3 omega_dot_meas_ = Vector3::Zero();

    // Time tracking for finite-difference derivative.
    std::optional<Scalar> last_t_;

    // J-R-CTRL-1 (Rule #46) — declared_but_scalar stash slot.
    const char* stash_kind_ = "";
    int stash_anchor_count_ = 0;
    bool stash_warning_emitted_ = false;

    // J-R-CTRL-1-WIRE-indi (2026-06-03) — live INDI envelope-tunable
    // scheduler. Default-constructed empty; `set_schedule(
    // IndiScheduler2D)` installs a live grid + activates the tick-body
    // query path.
    IndiScheduler2D scheduler_;
};

}  // namespace jihad::gnc
