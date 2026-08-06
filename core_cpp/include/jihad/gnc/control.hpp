/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-001, SR-PER-005
// CATEGORY: flight_essential

// jihad/gnc/control.hpp — Inner-loop autopilots.
//
// Parity with 6DOF_v4_pure/gnc/control/{base, passthrough, phase_driven, pid_cascade}.py.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/altitude_hold_pid.hpp"  // J-CTRL-ALT-HOLD — shared altitude PID core
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler interface
#include "jihad/gnc/pid_cascade_scheduler_2d.hpp"  // J-R-CTRL-1-WIRE-pid-cascade
#include "jihad/gnc/types.hpp"

#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Abstract base class
// ---------------------------------------------------------------------------
class AutopilotBackend {
   public:
    virtual ~AutopilotBackend() = default;
    virtual ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                                int flight_phase) = 0;
    virtual void reset() {}
    virtual const char* name() const noexcept { return "abstract"; }
    virtual AutopilotGuidanceInputContract guidance_input_contract(
        int flight_phase) const noexcept {
        (void)flight_phase;
        return {};
    }
    virtual AutopilotDiagnostics diagnostics_snapshot() const noexcept {
        return {};
    }
};

// ---------------------------------------------------------------------------
// PassthroughAutopilot — emits zero moment.
// ---------------------------------------------------------------------------
class PassthroughAutopilot : public AutopilotBackend {
   public:
    ControlCmd compute(const NavState&, const GuidanceCmd&, int) override {
        ControlCmd c;
        c.moment_body = Vector3::Zero();
        c.force_body = Vector3::Zero();
        c.saturated = false;
        return c;
    }
    const char* name() const noexcept override { return "passthrough"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        return {};
    }
};

// ---------------------------------------------------------------------------
// PIDCascadeParams
// ---------------------------------------------------------------------------
struct PIDCascadeParams {
    bool use_accel_outer = true;

    // Mid loop gains (rad/s per rad of attitude error)
    Scalar K_att_pitch = 4.0;
    Scalar K_att_yaw = 4.0;
    Scalar K_att_roll = 4.0;
    Scalar omega_cmd_max = 5.0;       // rad/s saturation

    // ── Mid-loop INTEGRAL gain (J-R7.10.2-INTEGRAL-ARCH-UNIFIED, 2026-06-02)
    //   omega_cmd = K_att · att_err + K_att_i · ∫att_err·dt
    //
    // Without integral action on the outer attitude loop, the P-only
    // cascade structurally cannot drive SS-attitude-error to zero on a
    // damped plant (Franklin-Powell-Emami-Naeini §7.4). Setting
    // K_att_i_<axis> = 0 (DEFAULT) preserves the pure-P legacy path
    // bit-exact (every existing parity test stays green). Setting > 0
    // activates the outer integral with `att_integrator_clamp` anti-
    // windup (back-calculation when `Kaw_att_back_calc` ≠ 0).
    //
    // Typical canonical-plant tuning: K_att_i_pitch = 1.0 .. 3.0.
    // Production: leave at 0 unless the airframe has very light damping.
    //
    // @req SR-CTL-INTEGRAL-001 (new — outer-loop integral for SS=0 on damped plants)
    Scalar K_att_i_pitch = 0.0;       // rad/s per rad·s of integrated error
    Scalar K_att_i_yaw   = 0.0;
    Scalar K_att_i_roll  = 0.0;
    Vector3 att_integrator_clamp{1.0, 1.0, 1.0};  // rad·s per axis
    Vector3 Kaw_att_back_calc{0.0, 0.0, 0.0};     // anti-windup gain (0 = legacy rollback)

    // ── Leaky-integrator leak rate (J-R7.10.2-INTEGRAL-ARCH-UNIFIED)
    //
    // A PURE integrator (leak=0) places a pole at the origin in the loop
    // transfer function. This makes the standard Bode/Nichols GM measurement
    // unstable — the low-frequency phase wrap puts the gain-crossover near
    // 0 Hz where the integrator's magnitude is huge, yielding spurious
    // negative GM (verified: PID+integral on canonical plant produces
    // OS=1%, SS=2% in time-domain but GM=−25 dB). Setting `att_integrator_
    // leak_hz > 0` makes the integrator LEAKY:
    //
    //     att_int_{k+1} = (1 − 2π·leak_hz·dt)·att_int_k + err_k·dt
    //
    // The pole moves from 0 to -2π·leak_hz. For leak_hz ≈ plant damping
    // bandwidth (canonical plant: ~0.08 Hz = 1/(2π·2s)), the integrator
    // gives integral-like action over short timescales (closes SS) AND
    // maintains finite low-frequency loop gain (GM measurement is well-
    // defined). Industry convention (e.g. PX4 attitude PID, Ardupilot).
    //
    // Default = 0 (pure integrator) → bit-exact legacy path when
    // K_att_i_<axis> are also 0.
    Scalar att_integrator_leak_hz = 0.0;

    // Inner loop gains (per-axis: roll, pitch, yaw)
    Scalar Kp_rate_pitch = 0.30;
    Scalar Ki_rate_pitch = 0.05;
    Scalar Kd_rate_pitch = 0.005;

    Scalar Kp_rate_yaw = 0.30;
    Scalar Ki_rate_yaw = 0.05;
    Scalar Kd_rate_yaw = 0.005;

    Scalar Kp_rate_roll = 0.05;
    Scalar Ki_rate_roll = 0.005;
    Scalar Kd_rate_roll = 0.001;

    // Saturation (per-axis: roll, pitch, yaw)
    Vector3 moment_max{0.5, 5.0, 5.0};

    Scalar omega_lpf_alpha = 0.7;

    // Rate-LPF cutoff frequency [Hz]. When > 0 the rate low-pass gain becomes
    // dt-aware per Zarchan, "Tactical and Strategic Missile Guidance" Ch.1
    // (fading-memory difference equation): G = 1 - exp(-2*pi*fc*dt). This keeps
    // the filter time constant invariant to the control tick rate, unlike the
    // legacy fixed `omega_lpf_alpha` whose effective tau drifts when dt changes.
    // Default 0.0 -> legacy fixed-alpha path (bit-exact parity preserved).
    Scalar omega_lpf_cutoff_hz = 0.0;

    Vector3 integrator_clamp{1.0, 5.0, 5.0};

    // ── Anti-windup (Phase 9.8) — back-calculation method.
    // @req SR-FDI-006
    //
    // When `Kaw_back_calc` ≠ 0 the integrator is corrected toward the
    // saturated output:
    //     omega_int_axis += Kaw_back_calc_axis · (u_sat - u_unsat) · dt
    // This pulls the integrator off its rail proportionally to how much
    // the controller is saturating, which is smoother than the legacy
    // rollback used when Kaw = 0.
    //
    // Default = 0 → legacy conditional-integration is preserved (parity
    // with the 268 existing parity tests).  Tunable per-axis.
    Vector3 Kaw_back_calc{0.0, 0.0, 0.0};

    // ── Alpha-hold authority (J-ALPHA-AUTH, 2026-07-03 — M130 gap closure)
    //
    // Problem (docs/M130_CRUISE_GAP_REPORT.md §2.1): holding a sustained
    // angle of attack against the static-stability weathercock moment
    //     M_w = q̄ · S_ref · d_ref · Cm_α · α        (Cm_α < 0 stable)
    // needs ~14 N·m at Qabthah1 flight q̄, while the rate-loop integral
    // term is double-capped at Ki·integrator_clamp ≈ 0.25 N·m and the
    // fixed moment_max at 5 N·m. Any sustained-α guidance law (cruise /
    // glide / loft) is structurally impotent through the cascade. The
    // M130 reference autopilot solves this with q̄-scaled authority
    // (accumulator clamp ±5.5·q̄ in `m130_autopilot.py::_apc_autopilot`).
    //
    // Three catalog-derivable knobs (ALL default 0 ⇒ bit-exact legacy
    // path, Rule #20 — every existing parity test unchanged):
    //
    // 1. `alpha_trim_ff_gain` (k_ff ∈ [0,1]) — aerodynamic stiffness
    //    cancellation feedforward, added to the PID moment BEFORE the
    //    output clamp:
    //        M_ff_pitch = −k_ff · q̄·S·d · Cm_α · α
    //        M_ff_yaw   = −k_ff · q̄·S·d · Cn_β · β
    //    α/β derived from nav (velocity rotated into body frame),
    //    clamped to ±alpha_ff_limit_rad (envelope guard, Rule #32).
    //    k_ff < 1 leaves a stabilising stiffness fraction (recommended
    //    0.8); k_ff = 1 fully neutralises the weathercock.
    //
    // 2. `integral_authority_qbar_coeff` (c_i) — q̄-scaled integral
    //    authority (M130 ±5.5·q̄ analog). When > 0 the pitch/yaw
    //    integrator clamp becomes
    //        clamp_axis = c_i · q̄·S·d / max(Ki_axis, ε)
    //    so the integral MOMENT term may contribute up to c_i·(q̄·S·d)
    //    N·m — authority grows with available aero moment and shrinks
    //    at low q̄ (launch) where windup destabilises. Roll keeps the
    //    static clamp (no weathercock on roll).
    //
    // 3. `moment_max_qbar_coeff` (c_m) — q̄-aware output authority.
    //    When > 0 the pitch/yaw moment clamp becomes
    //        moment_max_axis = max(static, c_m · q̄·S·d)
    //    (never BELOW the static tuning — low-q̄ behaviour unchanged).
    //    The physical fin authority is q̄·S·d·|Cm_δ|·δ_max, so c_m is
    //    the fraction of the aero moment scale the autopilot may
    //    command. Roll keeps the static clamp.
    //
    // The aero/geometry inputs (`cm_alpha_per_rad`, `cn_beta_per_rad`,
    // `ref_area_m2`, `ref_length_m`) are CATALOG-DERIVED (Rule #37 —
    // the server extracts them from the same aero tables the sim
    // flies; the operator does not hand-author them). q̄ comes from
    // `derive_scheduler_air_data` (same ISA formula as the offline
    // designer — bit-exact round-trip, scheduler_air_data.hpp).
    //
    // @req SR-CTL-ALPHA-AUTH-001
    Scalar alpha_trim_ff_gain = 0.0;        // k_ff [0..1]; 0 = off
    Scalar cm_alpha_per_rad = 0.0;          // ∂Cm/∂α (< 0 stable), catalog-derived
    Scalar cn_beta_per_rad = 0.0;           // ∂Cn/∂β (> 0 stable), catalog-derived
    Scalar ref_area_m2 = 0.0;               // S_ref (catalog geometry)
    Scalar ref_length_m = 0.0;              // d_ref (catalog geometry)
    Scalar alpha_ff_limit_rad = 0.349;      // |α|,|β| feedforward clamp (≈20°)
    Scalar integral_authority_qbar_coeff = 0.0;  // c_i; 0 = legacy fixed clamp
    Scalar moment_max_qbar_coeff = 0.0;          // c_m; 0 = legacy fixed clamp

    // ── J-CTRL-ALT-HOLD (2026-07-10) — control-layer altitude-hold PID ──
    //
    // Moves the airframe-specific altitude autopilot OUT of the guidance
    // law (BoostAltHoldGuidance) and INTO the controller, where a PID
    // belongs (Rule #102 semantic role — guidance = WHERE, control = HOW;
    // Rule #23 reuse; Rule #104 catalog controller = PID). A pure-guidance
    // law hands the target altitude down via `GuidanceCmd.alt_setpoint_m`;
    // this loop closes it on fin authority.
    //
    // Structure (q̄-scheduled altitude PID — a standard autopilot idiom,
    // NOT M130-specific; it mirrors the proven BoostAltHoldGuidance form so
    // a catalog can be migrated from the guidance-embedded PID to this
    // control-layer PID WITHOUT changing the closed-loop numbers):
    //   h_err   = (1 − alt/alt_setpoint)·err_norm_scale
    //   P       = clamp(q̄·kp_per_qbar·h_err, ±p_term_clamp)
    //   I       = 3·ki·clamp(∫ki·h_err·dt, ±integral_clamp)
    //   D       = q̄-weighted IIR of kd·1.7·dh_err/dt, clamp ±d_term_clamp
    //   damp    = k_rate_damp·LPF_β(q_pitch)             (inner rate loop)
    //   u_cmd   = clamp(P + I + D − damp, ±cmd_limit)
    //   δ_fin   = −u_cmd  (when alt_hold_direct_fin_output)
    //
    // Activation gate: `GuidanceCmd.has_alt_setpoint` AND
    // `alt_hold_kp_per_qbar > 0`. When EITHER is false the loop is inert and
    // the autopilot is bit-identical to the pre-J-CTRL-ALT-HOLD path — every
    // existing catalog + parity test unchanged (Rule #20). All gain defaults
    // are 0 (kp/ki/kd/rate-damp) so the DEFAULT controller carries no
    // altitude loop; only a catalog that opts in (or the migrated Qabthah1)
    // activates it.
    //
    // `alt_hold_direct_fin_output` selects the OUTPUT MODE:
    //   true  ⇒ emit ControlCmd.fin_cmd_direct (single-loop M130 fin write,
    //           the runner bypasses the allocator) — reproduces the exact
    //           boost-alt-hold direct-fin behaviour from the control layer.
    //   false ⇒ fold u_cmd into the accel/attitude command so the existing
    //           accel→attitude→rate cascade realises it (multi-loop route).
    //
    // @req SR-CTL-ALT-HOLD-001
    Scalar alt_hold_kp_per_qbar = 0.0;        // P per norm-err per kgf/cm² q̄
    Scalar alt_hold_ki = 0.0;                 // integral coeff
    Scalar alt_hold_kd = 0.0;                 // derivative coeff
    Scalar alt_hold_err_norm_scale = 1.8;     // normalized altitude-error scale
    Scalar alt_hold_integral_clamp = 1.5;     // I accumulator clamp
    Scalar alt_hold_p_term_clamp_rad = 0.15;  // P term clamp
    Scalar alt_hold_d_term_clamp_rad = 0.3;   // D term clamp
    Scalar alt_hold_k_rate_damp = 0.0;        // inner pitch-rate damping (fin rad per rad/s)
    Scalar alt_hold_rate_filter_beta = 0.7;   // IIR pole for LPF(q_pitch)
    Scalar alt_hold_cmd_limit_rad = 0.174533; // output clamp (10°)
    bool   alt_hold_direct_fin_output = false;  // true ⇒ emit fin_cmd_direct
};

// ---------------------------------------------------------------------------
// PIDCascadeAutopilot — cascade (specific force → kinematic rate → rate,
// or attitude → rate when an attitude command is supplied)
// ---------------------------------------------------------------------------
class PIDCascadeAutopilot : public AutopilotBackend {
   public:
    explicit PIDCascadeAutopilot(PIDCascadeParams params = {});

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "pid"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int flight_phase) const noexcept override;

    const PIDCascadeParams& params() const noexcept { return p_; }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **declared_but_scalar** (`MDB.yaml::pid-cascade::
    // supports_scheduling = declared_but_scalar`). The controller
    // ACCEPTS the install (so a user-authored gain table is not silently
    // orphaned — Rule #16 F12) but `compute()` continues to use the
    // legacy scalar `PIDCascadeParams` gains until the scheduler tick
    // is wired through. That follow-up lives in
    // `MOCK_DEBT.yaml::controller-scheduling-pid-cascade-wire-pending`
    // (planned session **J-R-CTRL-1-WIRE-pid-cascade**).
    //
    // On the first non-empty install, a one-time stderr warning fires
    // via `jihad::gnc::scheduler_stash::emit_stash_warning` (Rule #13
    // fail-loud — the operator sees that the controller accepted a
    // schedule but is still using its baseline gains). Subsequent
    // installs are silent. Installing a `NoOpScheduler` (or any
    // scheduler with `anchor_count() == 0`) clears the stash without
    // emitting (the "disable" idiom — Rule #24 backward compat).
    //
    // **Backward compat (Rule #20 bit-exact)**: without `set_schedule`,
    // or with the stash slot empty, `compute()` is BYTE-IDENTICAL to
    // the pre-J-R-CTRL-1 path. Every existing parity test continues
    // to pass without modification.
    //
    // noexcept — no allocation, no throw; the scheduler reference is
    // not retained beyond the call (the stash slot stores only the
    // `kind()` and `anchor_count()` snapshot for diagnostics).
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // J-R-CTRL-1-WIRE-pid-cascade (2026-06-03) — per-family overload
    // that REPLACES the stash slot with a live scheduler that
    // `compute()` consults each tick. Mirrors the J-GS.1.6 pattern
    // from `LqrController::set_schedule(LqrScheduler2D)`.
    //
    // Calling `set_schedule(PidCascadeScheduler2D{})` (empty) clears
    // the live scheduler — `compute()` reverts to the static `p_`
    // gains bit-exact (Rule #20 — the "disable" idiom).
    //
    // Calling `set_schedule(NoOpScheduler{})` (or any other
    // `IGainScheduler` subtype that is NOT a `PidCascadeScheduler2D`)
    // continues to use the legacy stash-and-warn path above. The
    // per-family overload only fires for the EXACT type — implicit
    // conversion does not strip the active scheduler.
    //
    // The scheduler is taken BY VALUE (move-into-member) — same
    // ownership model as `LqrController`. The controller does NOT
    // share the scheduler with other instances; mutating it externally
    // after install has no effect on the controller's queries.
    void set_schedule(PidCascadeScheduler2D scheduler) noexcept;

    // True iff a non-empty schedule was last installed via
    // `set_schedule`. Stays `false` after construction, after a
    // `NoOpScheduler` install, or after a schedule with `anchor_count()
    // == 0` is installed. Reading does NOT change behaviour —
    // `compute()` ignores the legacy stash slot (declared_but_scalar
    // contract); the live `scheduler_` (added in J-R-CTRL-1-WIRE-
    // pid-cascade) is consulted only via the per-family overload.
    bool scheduling_stashed() const noexcept { return stash_anchor_count_ > 0; }

    // True iff the per-family `set_schedule(PidCascadeScheduler2D)`
    // overload was called with a non-empty scheduler. When true,
    // `compute()` queries the scheduler each tick.
    bool scheduling_active() const noexcept {
        return scheduler_.anchor_count() > 0;
    }

    // Read-only access to the live scheduler (tests + diagnostics).
    // Returns an empty scheduler when `scheduling_active() == false`.
    const PidCascadeScheduler2D& scheduler() const noexcept {
        return scheduler_;
    }

    // Diagnostic accessors for the stashed schedule kind + anchor count.
    // `stashed_scheduler_kind()` returns "" when no schedule was ever
    // installed (or after a disable). `stashed_anchor_count()` returns 0.
    const char* stashed_scheduler_kind() const noexcept {
        return stash_kind_;
    }
    int stashed_anchor_count() const noexcept { return stash_anchor_count_; }

    // Public for diagnostics
    const Vector3& omega_integrator() const noexcept { return omega_int_; }
    const std::optional<Vector4>& last_quat_cmd() const noexcept {
        return last_quat_cmd_;
    }

    // Diagnostics: attitude-error integral (J-R7.10.2-INTEGRAL-ARCH-UNIFIED).
    const Vector3& attitude_integrator() const noexcept { return att_int_; }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::PidCascade;
        d.has_pid_integrators = true;
        d.omega_integrator = omega_int_;
        d.attitude_integrator = att_int_;
        // Live gain-schedule trace (J-GNC-GAINTRACE): the 12 rate+attitude
        // gains ACTUALLY applied last tick — the scheduled subset when a live
        // `PidCascadeScheduler2D` is active, else the static `p_` gains. Order
        // matches the PidCascade fill-order in AutopilotDiagnostics.
        d.has_active_gains = true;
        d.active_gain_count = 12;
        d.active_gains[0]  = last_gain_set_.K_att_pitch;
        d.active_gains[1]  = last_gain_set_.K_att_yaw;
        d.active_gains[2]  = last_gain_set_.K_att_roll;
        d.active_gains[3]  = last_gain_set_.Kp_rate_pitch;
        d.active_gains[4]  = last_gain_set_.Ki_rate_pitch;
        d.active_gains[5]  = last_gain_set_.Kd_rate_pitch;
        d.active_gains[6]  = last_gain_set_.Kp_rate_yaw;
        d.active_gains[7]  = last_gain_set_.Ki_rate_yaw;
        d.active_gains[8]  = last_gain_set_.Kd_rate_yaw;
        d.active_gains[9]  = last_gain_set_.Kp_rate_roll;
        d.active_gains[10] = last_gain_set_.Ki_rate_roll;
        d.active_gains[11] = last_gain_set_.Kd_rate_roll;
        return d;
    }

   private:
    PIDCascadeParams p_;
    Vector3 omega_int_ = Vector3::Zero();
    Vector3 last_omega_err_ = Vector3::Zero();
    Vector3 omega_filt_ = Vector3::Zero();
    std::optional<Scalar> last_t_;
    Vector3 last_moment_ = Vector3::Zero();
    std::optional<Vector4> last_quat_cmd_;
    Vector3 att_int_ = Vector3::Zero();  // ∫att_err·dt (J-R7.10.2-INTEGRAL-ARCH)

    // J-GNC-GAINTRACE (2026-07-15) — the gain set ACTUALLY applied on the last
    // compute() tick (scheduled subset when `scheduling_active()`, else the
    // static `p_` gains). Cached so `diagnostics_snapshot()` can publish the
    // live 12-gain time-history without re-deriving the air-data query. Seeded
    // from `p_` in the constructor so a pre-first-tick snapshot is exact.
    PidCascadeGainSet last_gain_set_{};

    // J-CTRL-ALT-HOLD (2026-07-10) — control-layer altitude-hold PID state
    // (caller-owned, deterministic — Rule #20). Inert unless a catalog
    // activates the loop (has_alt_setpoint + alt_hold_kp_per_qbar > 0).
    AltitudeHoldPidState alt_hold_state_;

    // J-R-CTRL-1 (Rule #46) — declared_but_scalar stash slot. Snapshot
    // of the last non-empty schedule installed via `set_schedule(const
    // IGainScheduler&)`. Read by tests + post-flight tooling; NOT
    // consumed by `compute()` — the legacy diagnostic-only path. The
    // per-family overload `set_schedule(PidCascadeScheduler2D)` writes
    // `scheduler_` below instead, which IS consumed each tick.
    const char* stash_kind_ = "";  // string literal lifetime (Rule #45)
    int stash_anchor_count_ = 0;
    bool stash_warning_emitted_ = false;

    // J-R-CTRL-1-WIRE-pid-cascade (2026-06-03) — live PID gain
    // scheduler. Default-constructed empty; `set_schedule(PidCascade
    // Scheduler2D)` installs a live grid + activates the tick-body
    // query path. `compute()` calls `scheduler_.gain_at(mach, alt)`
    // each tick when `scheduling_active() == true`, otherwise uses
    // the static `p_` members bit-exact (Rule #20).
    PidCascadeScheduler2D scheduler_;
};

// ---------------------------------------------------------------------------
// PhaseDrivenAutopilot — composite keyed on FlightPhase
// ---------------------------------------------------------------------------
struct AutopilotPhaseRange {
    int low;
    int high;
    std::shared_ptr<AutopilotBackend> backend;
};

class PhaseDrivenAutopilot : public AutopilotBackend {
   public:
    PhaseDrivenAutopilot(std::vector<AutopilotPhaseRange> schedule,
                         std::shared_ptr<AutopilotBackend> fallback,
                         std::optional<Scalar> transition_rate_limit = std::nullopt);

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "phase_driven"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int flight_phase) const noexcept override;
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override;

   private:
    std::vector<AutopilotPhaseRange> schedule_;
    std::shared_ptr<AutopilotBackend> fallback_;
    std::optional<Scalar> transition_rate_limit_;
    std::optional<Vector3> last_moment_;
    std::string last_active_name_;
    // True while a backend-handoff slew is in progress: latched when the
    // active backend changes, cleared once the emitted moment converges to
    // within the per-tick limit (multi-tick slew — the pre-fix one-tick clamp
    // let the full moment step through on the tick after the switch).
    bool transition_blending_ = false;
    AutopilotBackend* last_active_backend_ = nullptr;

    AutopilotBackend& select(int flight_phase);
    const AutopilotBackend& select(int flight_phase) const;
};

// ---------------------------------------------------------------------------
// Helpers exposed for testing.
// ---------------------------------------------------------------------------
// Quaternion error → small-angle rotation vector (body frame, rad).
Vector3 quat_error_axis(const Vector4& q_cmd, const Vector4& q_meas);

// Resolve the single controller-facing realization of a guidance contract.
// Returns Dynamic only for a genuine no-command contract. Incompatibility,
// malformed policy, and unsupported compound commands fail loud.
GuidanceOutputDomain select_autopilot_guidance_input_domain(
    const AutopilotGuidanceInputContract& controller_contract,
    GuidanceOutputDomain guidance_domains,
    GuidanceOutputComposition guidance_composition,
    GuidanceOutputDomain available_domains);

}  // namespace jihad::gnc
