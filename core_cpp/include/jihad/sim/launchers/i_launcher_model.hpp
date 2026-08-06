// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/i_launcher_model.hpp — Abstract base for every launcher
// implementation (R7.21 Launch Platform Model).
//
//
// @req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 SR-LAUNCH-TRIGGER-001
//
// =============================================================================
// What this file is
// =============================================================================
// Every launcher archetype (FreeBody, Rail, Tube, SoftTube, CanisterVLS, Silo,
// TEL, Tower, AircraftPylon, AircraftRail) derives from `ILauncherModel` and
// is owned by `Simulator` via `std::unique_ptr`. The contract is intentionally
// narrow — six methods + five POD types — so that:
//
//   1. The 4-axis parity test (host/Py/WASM/firmware) reaches every code path.
//   2. The TYPED_TEST_SUITE in `test_launcher_interface_contract.cpp` runs
//      identically against every derived class (Rule #30).
//   3. The pybind binding stays small (one factory + read-only diagnostics).
//   4. The 6-layer reachability test (Rule #16 + Rule #31) has a clear seam.
//
// =============================================================================
// Lifecycle state machine
// =============================================================================
//
//        ┌─────────┐  initialize()    ┌──────────┐
//   ─►   │Attached │ ───────────────► │ Erecting │
//        └─────────┘                  └────┬─────┘
//                                          │ on_erection_complete()
//                                          ▼
//                                     ┌──────────┐
//                                     │ Aligned  │
//                                     └────┬─────┘
//                                          │ on_ignition_command()
//                                          ▼
//                                     ┌──────────┐
//                                     │ Ignition │
//                                     └────┬─────┘
//                                          │ release_trigger.fired()
//                                          ▼
//                                     ┌──────────┐
//                                     │Releasing │
//                                     └────┬─────┘
//                                          │ on_release_complete()
//                                          ▼
//                                     ┌──────────┐
//                                     │   Free   │ ← Simulator switches to fast-path
//                                     └──────────┘
//
// Per-archetype subset is locked in `docs/system/LAUNCHER_TAXONOMY.md` §4.1.
// Skipped states transition in zero ticks (`status().t_in_phase_s == 0.0`
// for the duration of the transition). Reverse transitions are forbidden.
//
// =============================================================================
// Frame conventions
// =============================================================================
//
//   - NED frame: launch site, +X = North, +Y = East, +Z = Down.
//   - Body frame: rocket CG, +X = nose, +Y = starboard, +Z = down (when level).
//   - Launcher frame: launcher mount point, +X = launch axis, +Y/+Z = platform.
//   - Quaternion `q` = [w, x, y, z], scalar-first, unit norm, body-to-NED.
//
// During attached phases, the launcher owns the body orientation; once Free,
// the Simulator owns it. Tip-off omega + exit velocity error from
// `compute_release_event()` are *additive* corrections to the free-flight
// initial state.
//
// =============================================================================
// Authority + cross-references
// =============================================================================
//   - Master plan: `LAUNCH_PLATFORM_PLAN.md` §7 (Interface Contract).
//   - Taxonomy:    `docs/system/LAUNCHER_TAXONOMY.md` §3 (10 archetypes),
//                  §4 (lifecycle), §5 (release trigger), §6 (frames).
//   - Rules:       AGENTS.md §1 Rules #4 + #16 + #18 + #24 + #29 + #30 + #32.
//   - SRs:         `docs/system/SRS.yaml` SR-LAUNCH-IFACE-001 +
//                  SR-LAUNCH-LIFECYCLE-001 + SR-LAUNCH-TRIGGER-001.

#pragma once

#include <memory>
#include <string>

#include "jihad/common/types.hpp"
#include "jihad/sim/runge_kutta_gill_4.hpp"

namespace jihad::sim::launchers {

// ---------------------------------------------------------------------------
// LifecyclePhase — 6-state launcher state machine
// ---------------------------------------------------------------------------
//
// CLOSED-ENUM (Rule #24): adding a state requires:
//   - lifecycle_phase_str() switch + doc in LAUNCHER_TAXONOMY.md §4.3
//   - All 10 archetype state machines updated atomically
//   - DAL B reviewer pass (state machine = safety classification)
//
// Rationale: 6 phases (5 constrained + Free) cover every published reference
// sequence in the 10 archetypes; reviewed against Saturn V LCC procedures,
// Falcon 9 user guide §3.2, R-36 cold launch, Iskander TEL manual.

enum class LifecyclePhase {
    Attached,   // rocket on launcher, no motion, no ignition
    Erecting,   // launcher moving (TEL erection / silo lid open / tower swing arm)
    Aligned,    // launcher in launch position, INS settling, GPS lock
    Ignition,   // motor lit, launcher still constraining
    Releasing,  // hold-down releasing, umbilicals retracting
    Free,       // fully released, 6-DOF simulator owns dynamics
};

inline const char* lifecycle_phase_str(LifecyclePhase p) noexcept {
    switch (p) {
        case LifecyclePhase::Attached:  return "attached";
        case LifecyclePhase::Erecting:  return "erecting";
        case LifecyclePhase::Aligned:   return "aligned";
        case LifecyclePhase::Ignition:  return "ignition";
        case LifecyclePhase::Releasing: return "releasing";
        case LifecyclePhase::Free:      return "free";
    }
    return "?";
}

// Returns true iff `current` may transition into `next` in zero or more ticks.
// Reverse transitions are explicitly forbidden (Rule #29 essential 9 — fault
// injection test #6 verifies the contract).
inline bool is_valid_phase_transition(LifecyclePhase current,
                                      LifecyclePhase next) noexcept {
    if (current == next) return true;  // same phase, no transition
    return static_cast<int>(next) > static_cast<int>(current);
}

// ---------------------------------------------------------------------------
// TriggerKind — 5-kind release trigger taxonomy
// ---------------------------------------------------------------------------
//
// CLOSED-ENUM (Rule #24): adding a kind requires:
//   - trigger_kind_str() switch + doc in LAUNCHER_TAXONOMY.md §5.1
//   - Per-archetype `release_trigger()` semantics audited
//   - DAL B reviewer pass (safety release path)
//
// Rationale: 5 kinds cover every per-archetype default in §5.2 of the taxonomy:
//   Time / ChamberPressure / ExitVelocity / ThrustToWeight / ExternalCommand.

enum class TriggerKind {
    Time,             // release after threshold seconds since Ignition entry
    ChamberPressure,  // release when chamber_pressure_Pa >= threshold
    ExitVelocity,     // release when v_along_launch_axis >= threshold (m/s)
    ThrustToWeight,   // release when T/W >= threshold (dimensionless)
    ExternalCommand,  // release on GO command from the ground sequencer
};

inline const char* trigger_kind_str(TriggerKind k) noexcept {
    switch (k) {
        case TriggerKind::Time:             return "time";
        case TriggerKind::ChamberPressure:  return "chamber_pressure";
        case TriggerKind::ExitVelocity:     return "exit_velocity";
        case TriggerKind::ThrustToWeight:   return "thrust_to_weight";
        case TriggerKind::ExternalCommand:  return "external_command";
    }
    return "?";
}

// ---------------------------------------------------------------------------
// ReleaseTrigger — primary trigger + safety fallback timeout
// ---------------------------------------------------------------------------
//
// `fallback_time_s` is the safety release that fires regardless of the primary
// trigger state — defends against sensor failure or threshold mis-setting.
// PHYSICAL_ENVELOPE.yaml::launcher-fallback-time bounds it to [0, 60] s
// (lands per-archetype in J-R7.21.4..12).

struct ReleaseTrigger {
    TriggerKind kind = TriggerKind::Time;
    Scalar threshold = 0.0;        // unit depends on kind: s / Pa / m/s / 1 / —
    Scalar fallback_time_s = 0.0;  // safety release timeout (always honoured)
};

// ---------------------------------------------------------------------------
// LauncherStatus — read-only diagnostics, no side effects
// ---------------------------------------------------------------------------

struct LauncherStatus {
    LifecyclePhase phase = LifecyclePhase::Attached;
    Scalar t_phase_start_s = 0.0;  // simulator time when current phase began
    Scalar t_in_phase_s = 0.0;     // seconds spent in current phase
    bool is_attached = true;       // shorthand: phase != Free
    bool is_releasing = false;     // shorthand: phase == Releasing
};

// ---------------------------------------------------------------------------
// ConstrainedState — what the launcher reads + may modify per tick
// ---------------------------------------------------------------------------
//
// During attached phases, the launcher OWNS the rocket's kinematic state and
// may overwrite any of the seven fields below. Once Free, the Simulator owns
// the state and the launcher must not be invoked.
//
// `mass_kg` / `thrust_N` / `chamber_pressure_Pa` and the mass/gravity hints are
// inputs from the physical plant. A launcher MUST NOT re-model those
// quantities independently (Rule #108). `mass_kg` and
// `propellant_consumed_kg` remain read-only launcher hints; the Simulator
// advances them from the plant rates.

struct ConstrainedState {
    Vector3 pos_ned = Vector3::Zero();        // launcher may write
    Vector3 vel_ned = Vector3::Zero();        // launcher may write
    Vector4 quat = IdentityQuat();            // launcher may write (body→NED)
    Vector3 omega_body = Vector3::Zero();     // launcher may write (rad/s)
    Scalar mass_kg = 0.0;                     // read-only hint
    Scalar thrust_N = 0.0;                    // read-only hint
    // Read-only body-frame force excluding the nominal propulsion vector.
    // A launcher that owns translation must preserve aerodynamic and fault
    // loads instead of silently replacing the plant RHS with thrust/support.
    Vector3 non_thrust_force_body_N = Vector3::Zero();
    // Read-only aerodynamic boundary values used only by launcher
    // compatibility profiles whose source deck authored a distinct support
    // axial-load surface. Generic launchers ignore them.
    Scalar support_dynamic_pressure_pa = 0.0;
    Scalar support_mach = 0.0;
    // Recovered source-deck Reynolds coordinate rho*V/mu [1/m]. The legacy
    // CAA grid omitted a characteristic length; do not silently multiply by
    // the modern vehicle reference length in this compatibility coordinate.
    Scalar support_reynolds = 0.0;
    Scalar support_aero_reference_area_m2 = 0.0;
    // Evaluated by AerodynamicsModel from its optional catalog-owned
    // launcher-support CAA table.  The launcher consumes the value but never
    // owns or interpolates aerodynamic source data.
    bool has_support_axial_coefficient = false;
    Scalar support_axial_coefficient = 0.0;
    Scalar chamber_pressure_Pa = 0.0;         // read-only hint
    Scalar pitch_inertia_kg_m2 = 0.0;          // read-only plant Iyy hint
    // Optional complete angular-plant inertia. The recovered source suppresses
    // free-body aerodynamic/thrust moments while the vehicle is supported, but
    // it still evaluates the torque-free three-axis Euler coupling before
    // adding the final rear-support pitch constraint. Generic launcher
    // integrations that do not claim that recovered contract leave
    // `has_full_angular_rhs_hint` false and retain their established reduced
    // pitch-only behavior.
    Matrix3 inertia_body_kg_m2 = Matrix3::Zero();
    bool has_full_angular_rhs_hint = false;
    Scalar cg_x_body_m = 0.0;                  // read-only nose-origin CG hint
    // Read-only offset applied to the rear-support arm by recovered source
    // decks that reused their aerodynamic reference-point displacement in the
    // launcher equation. The ordinary physical launcher ignores this value;
    // its support arm remains station-minus-live-CG. Keeping the offset on the
    // executed state wire (rather than launcher catalog data) preserves its
    // true authority: it is a per-run authoring input and defaults to zero.
    Scalar recovered_support_arm_offset_m = 0.0;
    // Optional launch-epoch firing-plane normal for recovered source decks.
    // This is mission/run state: the historical firing azimuth may differ
    // from the vehicle heading by an aiming offset.  It must therefore not be
    // inferred from rail geometry or stored in a vehicle catalog.
    Vector3 recovered_support_plane_normal_ned = Vector3::Zero();
    bool has_recovered_support_plane_normal = false;
    // Process-local A/B authorization for carrying recovered Gill translation
    // in the launch-epoch inertial chart.  These are run/mission coordinates,
    // never launcher or vehicle catalog data.  The default false preserves
    // every ordinary launcher path bit-for-bit.
    bool recovered_firing_inertial_translation_enabled = false;
    Scalar recovered_launch_latitude_rad = 0.0;
    Scalar recovered_launch_altitude_m = 0.0;
    Scalar recovered_firing_azimuth_rad = 0.0;
    Vector3 gravity_ned_m_s2 = Vector3::Zero(); // read-only plant gravity hint
    // Read-only non-force acceleration from the plant frame (for example
    // Coriolis + centrifugal terms in a rotating Earth-fixed frame).  A
    // launcher that owns translation must preserve these terms rather than
    // silently replacing the complete plant RHS with its support force.
    Vector3 apparent_acceleration_ned_m_s2 = Vector3::Zero();
    // Angular velocity of the translational coordinate frame, expressed in
    // launch-fixed NED. A zero vector denotes an inertial/flat-NED frame.
    // During a multi-stage constrained integration this lets the launcher
    // reevaluate velocity/position-dependent apparent acceleration at every
    // substage instead of incorrectly freezing its boundary value.
    Vector3 frame_angular_velocity_ned_rad_s = Vector3::Zero();
    bool coriolis_acceleration_enabled = false;
    bool centrifugal_acceleration_enabled = false;
    Scalar propellant_consumed_kg = 0.0;       // launcher may advance from hint
    Scalar mass_rate_kg_s = 0.0;               // read-only plant derivative
    Scalar propellant_rate_kg_s = 0.0;         // read-only plant derivative

    // Output policy selected by the launcher for this owned tick. False is
    // the physical default: the simulator publishes the constraint-realized
    // specific force. A typed compatibility profile may request preservation
    // of the already-computed free-body force/mass sample instead.
    bool use_free_body_specific_force_for_accelerometer = false;

};

// ---------------------------------------------------------------------------
// ReleaseEvent — fired once when transitioning Releasing → Free
// ---------------------------------------------------------------------------
//
// Tip-off omega + exit velocity error are *additive* corrections to the
// free-flight initial state. The Simulator integrates them as:
//
//     omega_body += release_event.tip_off_omega_body
//     vel_ned    += release_event.exit_velocity_error
//
// at the exact tick of the Releasing→Free transition. Both fields default
// to zero so a `FreeBodyLauncher` is bit-exact identical to the legacy
// (no-launcher) path.
//
// A recovered output-before-Gill source owns more than a one-shot derivative
// at release: both persistent Gill vectors continue through every later
// free-flight step. They are integrator state, not an impulse and not a
// correction that may be approximated after another integrator has run.
//
// The default None keeps every ordinary launcher and rocket on the established
// simulator integrator. LegacyGillOutputPhase is emitted only by a launcher
// whose typed catalog contract selected that recovered integration mode.

enum class ReleaseIntegratorContinuationMode {
    None,
    LegacyGillOutputPhase,
};

struct ReleaseIntegratorContinuation {
    ReleaseIntegratorContinuationMode mode =
        ReleaseIntegratorContinuationMode::None;
    ::jihad::sim::RungeKuttaGill4PlantMemory memory{};
    // When true, memory/state coordinates [0..5] are launch-epoch inertial.
    // Attitude/rate coordinates retain their established launch-NED contract
    // until their independently measured A/B is qualified.
    bool firing_inertial_translation = false;
    Scalar launch_latitude_rad = 0.0;
    Scalar launch_altitude_m = 0.0;
    Scalar firing_azimuth_rad = 0.0;
    Vector3 position_relative_inertial_m = Vector3::Zero();
    Vector3 velocity_inertial_m_s = Vector3::Zero();
    bool firing_inertial_attitude = false;
    Vector4 attitude_body_old_to_inertial_quat = IdentityQuat();
    Vector3 angular_velocity_inertial_old_body_rad_s = Vector3::Zero();
};

struct ReleaseEvent {
    Vector3 tip_off_omega_body = Vector3::Zero();   // body-frame, rad/s
    Vector3 exit_velocity_error = Vector3::Zero();  // NED-frame, m/s
    Scalar release_time_s = 0.0;                    // simulator time at release
    ReleaseIntegratorContinuation integrator_continuation{};
};

// ---------------------------------------------------------------------------
// LauncherReleaseMetrics — Rule #17 launcher-specific scalars
// ---------------------------------------------------------------------------
//
// Closes the C++ side of SR-LAUNCH-METRICS-001 (J-R7.21.20).
//
// The 4 metrics extend the 8 canonical Rule #17 metrics (rise_time,
// settling, overshoot, SS-error, cross-coupling, command-to-motion lag,
// gain margin, phase margin) with launcher-specific scalars that the
// `AcceptanceReport` surface (Python — blocked on J-R7.10.1) and the
// J-R7.21.17 4-axis parity test consume.
//
// `release_metrics()` is callable at any time:
//   - Before Releasing→Free transition: every field is 0 (the launcher
//     has not yet released the rocket; the metrics are not defined).
//   - After Releasing→Free transition: fields hold the values the
//     simulator should record in the run artifact. Idempotent —
//     subsequent calls return the same values without recomputing.
//
// Field semantics, units, bounds, and per-archetype derivation rules
// live in `docs/system/LAUNCHER_TEST_MATRIX.yaml::rule17_launcher_metrics`.

struct LauncherReleaseMetrics {
    // |vel_ned + release_event.exit_velocity_error| along launch axis
    // at the Releasing→Free transition. Bounded by [0, 5000] m/s.
    Scalar exit_velocity_mps = 0.0;
    // |release_event.tip_off_omega_body| at the transition. Zero for
    // FreeBody / Tower-class (rigid hold-down). Bounded by [0, 10] rad/s.
    Scalar tip_off_omega_rad_s = 0.0;
    // Per-archetype CEP contribution from the launcher transient,
    // derived from launcher tolerances (rail-pivot, bore-to-rocket
    // slack, lid-clearance, etc.). Zero for FreeBody. Bounded [0, 10] m.
    Scalar initial_dispersion_cep_m = 0.0;
    // Simulator time at the Releasing→Free transition. Zero before
    // release. Equals `release_event.release_time_s`.
    Scalar release_time_s = 0.0;
};

inline constexpr Scalar kLauncherExitVelocityMaxMps = 5000.0;
inline constexpr Scalar kLauncherTipOffOmegaMaxRadS = 10.0;

// ---------------------------------------------------------------------------
// ILauncherModel — abstract base for every launcher implementation
// ---------------------------------------------------------------------------
//
// Lifecycle expected by Simulator:
//
//   1. Constructor reads its config (validates against PHYSICAL_ENVELOPE bounds).
//   2. `initialize(site_pos_ned, site_orient_quat)` called once before tick 0.
//   3. `step(t, dt, ConstrainedState&)` called every tick while phase != Free.
//      - Returns true if the rocket is still attached (`phase != Free`).
//      - Returns false on the tick the launcher transitions to Free.
//   4. `status()` may be queried at any time (read-only).
//   5. `release_trigger()` may be queried at any time (read-only).
//   6. `compute_release_event()` called exactly once on the Releasing→Free tick.
//
// Ownership: the registry factory returns a `std::unique_ptr<ILauncherModel>`;
// `Simulator::attach_launcher_model(...)` consumes it. Copy + move are deleted.

class ILauncherModel {
   public:
    virtual ~ILauncherModel() = default;

    // -- Identification ----------------------------------------------------

    // Returns the canonical id ("free_body", "rail", "tube", ...) — must be
    // one of the 10 ids documented in LAUNCHER_TAXONOMY.md §3.1.
    virtual const char* archetype_id() const noexcept = 0;

    // -- Lifecycle ---------------------------------------------------------

    // Called exactly once before tick 0. Reads the launch-site position +
    // orientation; sets `status().phase = Attached`. Idempotent on reset.
    virtual void initialize(const Vector3& site_pos_ned,
                            const Vector4& site_orient_quat) = 0;

    // Called every tick while attached. Modifies `state` in place to enforce
    // the per-archetype kinematic constraint (rail axis, tube axis, etc.).
    // Returns true while attached, false on the tick of the
    // Releasing→Free transition. Once false is returned, the Simulator
    // must not call `step()` again on this instance.
    virtual bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) = 0;

    // -- Diagnostics (read-only) -------------------------------------------

    // Returns the current launcher status. No side effects.
    [[nodiscard]] virtual LauncherStatus status() const noexcept = 0;

    // Returns the configured release trigger. No side effects.
    virtual const ReleaseTrigger& release_trigger() const noexcept = 0;

    // Called exactly once on the Releasing→Free transition. Returns the
    // tip-off omega + exit velocity error to apply to the free-flight state.
    // Subsequent calls return the same value (idempotent).
    virtual ReleaseEvent compute_release_event() const = 0;

    // -- Rule #17 launcher metrics (SR-LAUNCH-METRICS-001) -----------------
    //
    // Returns the 4 launcher-specific scalars the `AcceptanceReport`
    // surface (Python — blocked on J-R7.10.1) and the J-R7.21.17 4-axis
    // parity test consume.
    //
    // Default implementation derives the additive transient contribution
    // from `compute_release_event()` + `default_cep_m()`.  At the real
    // Releasing→Free handoff the Simulator owns the absolute exit state and
    // overwrites exit_velocity_mps / tip_off_omega_rad_s with the realized
    // |vel_ned| / |omega_body| values.  This avoids reporting zero for a rail
    // whose correction vector is zero even though the vehicle left at speed.
    // The split into two virtual methods
    // (`release_metrics()` vs. `default_cep_m()`) lets archetypes
    // override JUST the CEP semantics — an `aircraft_rail` doesn't
    // need to redefine exit-velocity arithmetic, only its
    // wing-flutter dispersion contribution.
    //
    // Field meanings (default impl):
    //   * `exit_velocity_mps` = |release_event.exit_velocity_error| fallback;
    //     Simulator replaces it with realized absolute exit speed.
    //   * `tip_off_omega_rad_s` = |release_event.tip_off_omega_body| fallback;
    //     Simulator replaces it with realized release angular-rate magnitude.
    //   * `initial_dispersion_cep_m` = `default_cep_m()` (archetype hook)
    //   * `release_time_s` = release_event.release_time_s
    //
    // Idempotent. Returns an all-zero struct before the Releasing→Free
    // transition (compute_release_event() yields zeros until then).
    virtual LauncherReleaseMetrics release_metrics() const noexcept {
        const ReleaseEvent ev = compute_release_event();
        LauncherReleaseMetrics m{};
        m.exit_velocity_mps = ev.exit_velocity_error.norm();
        m.tip_off_omega_rad_s = ev.tip_off_omega_body.norm();
        m.initial_dispersion_cep_m = default_cep_m();
        m.release_time_s = ev.release_time_s;
        return m;
    }

    // CEP contribution from the launcher transient. Default 0 (FreeBody);
    // archetypes that have a meaningful dispersion override. Only called
    // by the default `release_metrics()` — overrides of `release_metrics()`
    // can ignore it. Bounds: [0, 10] m by Rule #32 envelope; the typed
    // contract test asserts the bound across all 10 archetypes.
    virtual Scalar default_cep_m() const noexcept { return 0.0; }

    // -- Disable copy + move (owned by Simulator via unique_ptr) -----------

    ILauncherModel(const ILauncherModel&) = delete;
    ILauncherModel& operator=(const ILauncherModel&) = delete;
    ILauncherModel(ILauncherModel&&) = delete;
    ILauncherModel& operator=(ILauncherModel&&) = delete;

   protected:
    ILauncherModel() = default;
};

}  // namespace jihad::sim::launchers
