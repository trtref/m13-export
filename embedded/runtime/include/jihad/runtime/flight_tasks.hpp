// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/flight_tasks.hpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-TIM-001 SR-TIM-003 SR-TIM-004
//
// `register_flight_tasks()` — registers the standard 5-task JIHAD
// flight loop on a `jihad::rt::Scheduler` instance (POSIX or FreeRTOS,
// the registrar is backend-agnostic).
//
// The five tasks (frequencies are configurable via `FlightTasksConfig`):
//   * `nav_step`       — 1 kHz HARD_RT  — IMU → SimSnapshot → NavigationBackend → NavStateSnapshot
//   * `guidance_step`  —  100 Hz HARD_RT  — NavStateSnapshot → FlightExecutive guidance frame
//   * `control_step`   —  250 Hz HARD_RT  — held frame → FlightExecutive output → IActuatorSink
//   * `telemetry_step` —   50 Hz SOFT_RT  — NavStateSnapshot → bridge_v1 NavState v3
//   * `health_step`    —   10 Hz SOFT_RT  — hook reserved for arming/FDIR surface
//
// Lifecycle contract: the caller owns every binding (GNC objects + IMU
// source + actuator sink + optional target). The returned
// `FlightLoopState` holds non-owning pointers + the lock-free snapshot
// slot. The caller MUST keep both the bindings and the
// `FlightLoopState` alive at least until `Scheduler::stop()` returns —
// the scheduler's task lambdas dereference the state on every tick.
//
// Hot-path discipline (per `jihad::rt::task.hpp` §"Hot-path code MUST avoid"):
//   * No allocations: the registrar reserves all per-task buffers up front.
//   * No mutexes: the nav→control hand-off uses a seqlock-style versioned
//     `NavStateSnapshot` + `GuidanceCmdSnapshot` POD slots.
//   * No exceptions on the hot path: every call site is `noexcept` or
//     wrapped to swallow.

#pragma once

#include <atomic>
#include <cstdint>
#include <memory>
#include <optional>

#include "hal/i_baro.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_mag.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/autothrottle.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/flight_executive.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/clock.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/rt/seqlock.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/imu_source.hpp"
#include "jihad/runtime/flight_runtime_config.hpp"          // SensorPhaseMatrix (J-PIPELINE.E2E.8.2)
#include "jihad/runtime/seeker_source.hpp"
#include "jihad/runtime/sim_snapshot_source.hpp"
#include "jihad/runtime/telemetry_init.hpp"

namespace jihad::runtime {

// ---------------------------------------------------------------------------
// apply_sensor_phase_mask — J-PIPELINE.E2E.8.2 (Gap #1, Rule #101 + Rule #16).
//
// The on-board twin of the sim ``ClosedLoopRunner``'s per-phase aiding-sensor
// gate. Given the operator's ``SensorPhaseMatrix`` (FlightRuntimeConfig POD) + the current
// flight phase, write the {gps, baro, mag} availability onto ``snap`` BEFORE
// ``NavigationBackend::update`` consumes it, so the Kalman estimators skip a
// measurement the operator disabled for this phase (e.g. GPS during boost).
//
// ``matrix.present == 0`` ⇒ NO-OP (legacy all-on default ⇒ bit-exact with the
// pre-J-PIPELINE.E2E.8.2 path, Rule #20). The phase→bucket ranges (boost ≤5 /
// coast ≤10 / terminal else) MIRROR ``gnc::SensorPhaseMask::row_for_phase``
// EXACTLY (Rule #23 — one mapping drives both sim + flight). The IMU is never
// gated (strapdown propagation backbone).
// ---------------------------------------------------------------------------
void apply_sensor_phase_mask(gnc::SimSnapshot&        snap,
                             const SensorPhaseMatrix& matrix,
                             int                      flight_phase) noexcept;

// ---------------------------------------------------------------------------
// NavStateSnapshot — the subset of `gnc::NavState` that the control task
// consumes.  Strictly POD (plain Scalar arrays for vectors/quaternions)
// so it satisfies `std::is_trivially_copyable_v` — the precondition for
// `jihad::rt::Seqlock<T>` (which uses memcpy under the hood).
// Notable omissions:
//   * `covariance` (Eigen::MatrixXd) — heap-backed, kept inside the
//     NavigationBackend; control doesn't need it.
//   * Geodetic lat/lon — derived later if any task needs them.
// ---------------------------------------------------------------------------
struct NavStateSnapshot {
    Scalar t              = 0.0;
    Scalar pos_ned[3]     = {0.0, 0.0, 0.0};
    Scalar vel_ned[3]     = {0.0, 0.0, 0.0};
    Scalar quat[4]        = {1.0, 0.0, 0.0, 0.0};   // (w, x, y, z)
    Scalar omega_body[3]  = {0.0, 0.0, 0.0};
    Scalar accel_body[3]  = {0.0, 0.0, 0.0};
    bool   has_accel      = false;
    Scalar mass           = 0.0;
    Scalar thrust         = 0.0;
    // J-ATM-F1 (2026-07-13, Rule #108/#101) — MSL altitude (m) from the nav
    // backend (EKF baro+GPS fusion). Pre-fix this field was DROPPED by the
    // snapshot, so every altitude-aware scheduled-controller or guidance
    // derivation downstream of `from_nav_snapshot` collapsed to sea level.
    Scalar alt            = 0.0;
    // System-wide sampled-data companion: nav remains on tick n while a law
    // may explicitly select q[n-1]. This history is derived locally from
    // measured navigation data; it is never supplied by a simulation oracle.
    Scalar previous_q_dynamic_pa = 0.0;
    bool has_previous_q_dynamic_pa = false;
    int    flight_phase   = 0;
    Scalar phase_start_time_s = 0.0;
    std::uint32_t phase_epoch = 0;
    dynamics::FlightPhaseTransitionReason phase_transition_reason =
        dynamics::FlightPhaseTransitionReason::Initialization;
    dynamics::BurnoutEvidence burnout_evidence =
        dynamics::BurnoutEvidence::None;
    Scalar burnout_accel_body_x_m_s2 = 0.0;
    Scalar burnout_threshold_m_s2 = 0.0;
    gnc::NavigationHealth nav_health = gnc::NavigationHealth::Uninitialized;
    gnc::NavigationFailureReason nav_failure_reason =
        gnc::NavigationFailureReason::None;
    std::uint32_t nav_reset_count = 0;
    bool   valid          = false;   // false until nav has produced once
};
static_assert(std::is_trivially_copyable_v<NavStateSnapshot>,
              "NavStateSnapshot must remain trivially copyable for Seqlock.");

// ---------------------------------------------------------------------------
// GuidanceCmdSnapshot — POD hand-off from guidance_step to control_step.
// Mirrors the heap-free fields of `gnc::GuidanceCmd` so the guidance law can
// run at an operator-selected cadence while control holds the latest command
// only within the navigation generation that produced it.
// ---------------------------------------------------------------------------
struct GuidanceCmdSnapshot {
    int    mode                         = 0;
    Scalar accel_cmd_raw_ned[3]         = {0.0, 0.0, 0.0};
    bool   has_accel_cmd_raw            = false;
    bool   accel_cmd_limited            = false;
    Scalar accel_cmd_ned[3]             = {0.0, 0.0, 0.0};
    bool   has_accel_cmd                = false;
    Scalar quat_cmd[4]                  = {1.0, 0.0, 0.0, 0.0};
    bool   has_quat_cmd                 = false;
    Scalar omega_cmd[3]                 = {0.0, 0.0, 0.0};
    bool   has_omega_cmd                = false;
    Scalar thrust_cmd                   = 0.0;
    bool   has_thrust_cmd               = false;
    Scalar los_los_rate[3]              = {0.0, 0.0, 0.0};
    bool   has_los_los_rate             = false;
    Scalar time_to_go                   = 0.0;
    bool   has_time_to_go               = false;
    Scalar angular_accel_cmd_body[3]    = {0.0, 0.0, 0.0};
    bool   has_angular_accel_cmd        = false;
    Scalar angular_accel_cmd_raw_body[3] = {0.0, 0.0, 0.0};
    bool   has_angular_accel_cmd_raw    = false;
    bool   angular_accel_cmd_limited    = false;
    Scalar fin_cmd_direct[4]            = {0.0, 0.0, 0.0, 0.0};
    bool   has_fin_cmd_direct           = false;
    Scalar alt_setpoint_m               = 0.0;
    bool   has_alt_setpoint             = false;
    Scalar alt_datum_m                  = 0.0;
    Scalar air_alt_msl_offset_m         = 0.0;
    gnc::GuidanceOutputDomain active_domains =
        gnc::GuidanceOutputDomain::Dynamic;
    gnc::GuidanceOutputComposition active_composition =
        gnc::GuidanceOutputComposition::None;
    gnc::GuidanceOutputDomain preferred_output_domain =
        gnc::GuidanceOutputDomain::Dynamic;
    // Identity of the NavStateSnapshot consumed by guidance. `control_step`
    // permits zero-order hold across newer nav samples only while the reset
    // generation remains identical; a pre-reset command can never cross into
    // the recovered navigation generation.
    Scalar nav_sample_time_s            = -1.0;
    std::uint32_t nav_reset_count       = 0;
    std::uint32_t phase_epoch           = 0;
    std::uint32_t boot_epoch            = 0;
    bool   boot_epoch_valid             = false;
    bool   valid                        = false;
};
static_assert(std::is_trivially_copyable_v<GuidanceCmdSnapshot>,
              "GuidanceCmdSnapshot must remain trivially copyable for Seqlock.");

// ---------------------------------------------------------------------------
// FlightTasksConfig — rates + deadlines for the five registered tasks.
// Defaults reflect the SR-TIM-001/003/004 targets.  Rates MUST be
// chosen so that the HARD_RT thread's gcd divides each (otherwise
// `Scheduler::start()` rejects the registration).
//
// J-PIPELINE.E2E.12.4 (Rule #101): these defaults are mirrored by
// FlightRuntimeConfig::scheduler_rates and the signed FlightGnc package.
// FlightBindings carries those rates into register_flight_tasks, which
// atomically replaces the defaults below. During Phase-0 containment main.cpp
// deliberately stops before scheduler activation; event authority must be
// attached before this registration path is released. nav_rate_hz=1000 remains
// engineering-owned because it
// is bound to the BMI088 IMU ODR; guidance_rate_hz=100 is the operator-
// visible expert cadence for the guidance law; control_rate_hz=250 keeps
// actuator authority bounded by the inner-loop deadline budget.
//
// @canonical_source scheduler_rates:
//   registry: docs/system/SCHEDULER_RATES.yaml
//   gate: tools/check_scheduler_rates_truth.py
// ---------------------------------------------------------------------------
struct FlightTasksConfig {
    uint32_t nav_rate_hz        = 1000;  // SR-TIM-001 control loop budget anchor
    uint32_t guidance_rate_hz   = 100;   // J-PIPELINE.E2E.13.2 expert cadence
    uint32_t control_rate_hz    = 250;
    uint32_t telemetry_rate_hz  = 50;    // SR-TIM-004
    uint32_t health_rate_hz     = 10;

    rt::Duration_us nav_deadline_us       = 800;    // budget < 1 ms period
    rt::Duration_us guidance_deadline_us  = 2000;   // < 10 ms period
    rt::Duration_us control_deadline_us   = 3500;   // < 4 ms period
    rt::Duration_us telemetry_deadline_us = 0;      // 0 → defaults to period
    rt::Duration_us health_deadline_us    = 0;

    // A physical flight path must prove surface motion. Drivers that expose
    // only the commanded value (PWM/DShot echo) remain usable in explicit
    // bench/simulation configurations by opting out, but never by accident.
    bool require_measured_actuator_feedback = true;
    hal::Timestamp actuator_feedback_max_age_us = 500'000U;
    hal::Timestamp actuator_feedback_clock_lead_tolerance_us = 5'000U;
};

// ---------------------------------------------------------------------------
// FlightTaskBindings — pointers (caller-owned) to every collaborator.
// All non-null fields MUST outlive the FlightLoopState.
// ---------------------------------------------------------------------------
struct FlightTaskBindings {
    gnc::NavigationBackend*  nav             = nullptr;
    gnc::GuidanceLaw*        guidance        = nullptr;
    gnc::AutopilotBackend*   autopilot       = nullptr;
    gnc::ActuatorAllocator*  allocator       = nullptr;
    gnc::Autothrottle*       autothrottle    = nullptr;

    // Earliest monotonic flight time at which the shared FlightExecutive may
    // release control authority. Authored by signed GNC and consumed directly
    // by the same executive used in simulation. Zero preserves immediate
    // control authority once the physical phase gate is satisfied.
    Scalar control_not_before_s = 0.0;

    // Signed task cadences. A zero nav rate means no signed override (legacy
    // unit-test bindings); a populated set atomically replaces the caller's
    // defaults inside register_flight_tasks so the board executes the exact
    // cadences carried by FlightGncPackage.
    FlightTaskRates scheduler_rates = {};
    IImuSource*              imu             = nullptr;
    IActuatorSink*           actuator_sink   = nullptr;

    // Optional bounded board downlink, invoked only by this SOFT_RT task. The
    // telemetry task encodes the latest navigation snapshot into a fixed
    // 96-byte bridge_v1 frame and hands it to this callback. The production
    // STM32 writer is a bounded polled transfer (not a HARD_RT call); 115200
    // 8-N-1 keeps one frame below the 20 ms telemetry period. A null writer is
    // observable through telemetry_unavailable_ticks and never becomes a fake
    // successful hardware stream.
    telemetry::TelemetryWriter telemetry_writer = nullptr;
    void* telemetry_writer_user = nullptr;

    // Optional bounded board-health consumer. It executes once per health
    // tick and must never allocate, block, or issue actuation commands.
    void (*health_hook)() noexcept = nullptr;

    // Sprint C follow-up (SR-HW-IMU-VOTE-001) — optional triple-IMU
    // voter. When `voter != nullptr` AND `imu_b != nullptr` AND
    // `imu_c != nullptr`, the nav task fetches samples from all three
    // IMU sources, runs them through the voter, and uses the fused
    // gyro + accel to build the SimSnapshot. The single-IMU `imu`
    // field remains the primary clock authority (`imu.latest().t`).
    //
    // When any of `voter / imu_b / imu_c` is nullptr, the legacy
    // single-IMU path runs unchanged — existing tests stay green.
    //
    // Non-owning — caller-owned, must outlive `FlightLoopState`.
    IImuSource*              imu_b           = nullptr;
    IImuSource*              imu_c           = nullptr;
    gnc::TripleImuVoter*     voter           = nullptr;

    // Physical aiding sensors. These are the only non-IMU inputs accepted by
    // the production navigation path; plant truth is never representable here.
    hal::IGPS*               gps             = nullptr;
    hal::IBaro*              baro            = nullptr;
    hal::IMag*               mag             = nullptr;

    // Launch-frame reference used to convert WGS-84 GNSS fixes into the same
    // NED coordinates the estimators and guidance consume.
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
    Scalar magnetic_declination_rad = 0.0;

    // Live physical phase producer. Production bindings must provide this;
    // a constant integer is not an acceptable flight-phase source.
    dynamics::FlightPhaseManager* phase_manager = nullptr;

    // Optional — Sprint A.6.2.
    //
    // Stateful nav backends (`EKF15Navigation`, `UKF15Navigation`,
    // `EKF22Navigation`, …) need more than the IMU subset on every tick:
    // they bootstrap from `position` / `velocity` / `quaternion` on the
    // first update and consume them on every subsequent update for the
    // GPS / baro fusion path. When `sim_source != nullptr` the nav task
    // pulls the full `gnc::SimSnapshot`; this is a test/simulation carrier.
    // When `sim_source == nullptr`, the production task accepts only the
    // explicit FlightNavInput built from physical IMU/GNSS/baro/mag drivers.
    //
    // Non-owning — caller-owned, must outlive `FlightLoopState`.
    // @req SR-RT-EKF-ON-SCHED-001
    ISimSnapshotSource*      sim_source      = nullptr;

    // Optional — guidance laws that need a target (PN, Waypoint3D)
    // expect this set; standby-only guidance (Passthrough, Ballistic)
    // ignores it.  Held by-value so it can be empty for boost-phase /
    // no-target scenarios.
    std::optional<gnc::TargetState> target {};

    // Test-only initial phase used when sim_source is present. Production
    // reads phase_manager on every tick.
    int flight_phase = 0;

    // J-PIPELINE.E2E.8.2 (Gap #1) — per-phase aiding-sensor matrix the
    // operator authored in Stage 3.1 (FlightRuntimeConfig POD). The nav task applies
    // it each tick via ``apply_sensor_phase_mask`` before the estimator
    // update. Default-constructed (``present == 0``) ⇒ legacy all-on ⇒
    // bit-exact with the pre-8.2 path (Rule #20). ``build_flight_bindings``
    // copies it from ``config.sensor_phase_matrix``.
    SensorPhaseMatrix sensor_phase_matrix = {};

    // Optional — J-SEEKER-ACTIVATION terminal-phase seeker.
    //
    // When `seeker != nullptr`, the guidance task reads the latest seeker
    // measurement each tick, evaluates the UNCAGE guard via the SHARED
    // `gnc::evaluate_guard` (the same evaluator the host sim's
    // ClosedLoopRunner uses — one SSOT, compiles to ARM), and when the
    // seeker is ARMED (uncaged) AND the hardware reports lock, rotates
    // the body-frame LOS rate into NED and stamps
    // `gnc::NavState.los_rate_meas_ned` so `ProportionalNavigationGuidance`
    // consumes it exactly as it does in the sim. When the seeker is
    // present but caged / not locked, the task sets `seeker_gated` so PN
    // coasts (no ideal-truth fallback). When `seeker == nullptr` the
    // legacy no-seeker path runs unchanged (PN uses geometric LOS), so
    // existing tests stay bit-exact (Rule #20).
    //
    // Non-owning — caller-owned (the firmware's FlightBindingsOwnership
    // holds the driver + adapter), must outlive `FlightLoopState`.
    ISeekerSource* seeker = nullptr;

    // Seeker uncage policy (mirrors runtime::SeekerConfigBlock /
    // gnc::SeekerLosConfig). `seeker_activation_guard` is the ordinal of
    // `gnc::GuidanceGuard` (0 = Immediate = armed from launch, LOBL — the
    // default ⇒ today's always-armed behaviour). The conditional guards
    // (time / altitude / velocity / burnout / flight_phase /
    // range_to_go_below) give LOAL. `seeker_activation_guard_value` is the
    // uncage threshold (s / m / m·s⁻¹ / phase-id), NaN/0 for the
    // no-threshold guards. Only consulted when `seeker != nullptr`.
    int    seeker_activation_guard       = 0;    // gnc::GuidanceGuard ordinal
    Scalar seeker_activation_guard_value = 0.0;  // uncage threshold (0/NaN if N/A)

    // Optional physical acquisition gate carried from Mission::seeker. A
    // positive FOV half-angle gates body-frame LOS az/el measurements against
    // the operator's cone; a positive max range gates range-bearing seekers.
    // Zero/negative values disable the corresponding gate for legacy parity.
    Scalar seeker_fov_half_angle_rad = 0.0;
    Scalar seeker_max_range_m        = 0.0;
    Scalar seeker_boresight_az_rad   = 0.0;
    Scalar seeker_boresight_el_rad   = 0.0;

    // Optional monotonic boot identity supplied by the board adapter. Zero is
    // a valid value when boot_epoch_valid is true; false means the current BSP
    // cannot yet prove cross-reboot identity and the output frame says so.
    std::uint32_t boot_epoch = 0u;
    bool boot_epoch_valid = false;

};

// ---------------------------------------------------------------------------
// FlightLoopState — bound to a Scheduler by `register_flight_tasks()`.
// Held by `unique_ptr` so the caller's variable is movable + stable in
// memory (the task lambdas capture a raw pointer to this object).
//
// All inter-task plumbing lives here:
//   * `nav_snapshot`            — seqlock slot, written by nav, read by guidance/control.
//   * `guidance_snapshot`       — seqlock slot, written by guidance, read by control.
//   * counter atomics           — per-task tick counts (test introspection).
//   * `control_produced_cmd`    — latched only after HAL accepts a non-neutral command.
//
// The seqlock uses the project-wide `jihad::rt::Seqlock<T>` primitive
// from `core_cpp/include/jihad/rt/seqlock.hpp` (single-writer, many-reader,
// bounded retry, fence-correct).
// ---------------------------------------------------------------------------
struct FlightLoopState {
    FlightTaskBindings  bindings;
    FlightTasksConfig   config;
    std::optional<gnc::FlightExecutive> flight_executive;

    rt::Seqlock<NavStateSnapshot> nav_snapshot;
    rt::Seqlock<GuidanceCmdSnapshot> guidance_snapshot;

    // Tick counters for tests + telemetry.  All updated by their owning
    // task (single-writer per counter).  Use std::atomic to keep the
    // observation race-free between the task and the test thread.
    std::atomic<uint64_t> nav_ticks       {0};
    std::atomic<uint64_t> guidance_ticks  {0};
    std::atomic<uint64_t> control_ticks   {0};
    std::atomic<uint64_t> telemetry_ticks {0};
    std::atomic<uint64_t> health_ticks    {0};

    // Counts ticks where the IMU source had no valid sample yet.  When
    // > 0 in steady state, the IMU pipeline is starving the EKF.
    std::atomic<uint64_t> nav_starved      {0};
    std::atomic<uint64_t> guidance_starved {0};

    // J-PIPELINE.E2E.8.2 (Gap #1) — last flight phase the nav backend
    // reported, used by the NEXT nav tick's per-phase sensor-mask lookup
    // (the board has no separate phase oracle inside the nav task; the
    // sim's ClosedLoopRunner uses sim_.flight_phase() — here the prior
    // tick's estimate is the closest analog, a negligible 1-tick lag at
    // 1 kHz). Written + read ONLY by the single-threaded nav task, so a
    // plain int is race-free (unlike the cross-thread atomics above).
    int nav_last_flight_phase {0};
    // Single-writer (nav task) pressure history used to stamp the next
    // NavStateSnapshot. No atomic is needed because readers consume only the
    // seqlock snapshot, never these members directly.
    Scalar previous_scheduler_q_dynamic_pa {0.0};
    bool has_previous_scheduler_q_dynamic_pa {false};

    // Counts ticks where the control task could not load a clean
    // NavStateSnapshot (seqlock retries exhausted) — should stay 0
    // in well-behaved configurations.
    std::atomic<uint64_t> control_starved {0};
    std::atomic<uint64_t> nav_failed_ticks {0};
    std::atomic<uint64_t> neutralized_control_ticks {0};
    std::atomic<uint64_t> stale_guidance_rejections {0};
    std::atomic<uint64_t> pipeline_rejections {0};
    std::atomic<uint64_t> telemetry_frames_sent {0};
    std::atomic<uint64_t> telemetry_send_failures {0};
    std::atomic<uint64_t> telemetry_snapshot_failures {0};
    std::atomic<uint64_t> telemetry_unavailable_ticks {0};
    std::atomic<uint64_t> telemetry_duplicate_sample_ticks {0};

    // Actuator delivery truth + FDIR. health_step requests feedback polling;
    // control_step services it on the serialized actuator context so
    // read_feedback() can never race write() in a non-thread-safe HAL driver.
    std::atomic<bool> actuator_health_poll_requested {false};
    std::atomic<uint64_t> actuator_write_attempts {0};
    std::atomic<uint64_t> actuator_commands_accepted {0};
    std::atomic<uint64_t> actuator_command_failures {0};
    std::atomic<uint64_t> actuator_neutralization_failures {0};
    std::atomic<uint64_t> actuator_feedback_polls {0};
    std::atomic<uint64_t> actuator_feedback_failures {0};
    std::atomic<hal::HalStatus> last_actuator_write_status {
        hal::HalStatus::NOT_INITIALIZED};
    std::atomic<hal::HalStatus> last_actuator_feedback_status {
        hal::HalStatus::NOT_INITIALIZED};
    std::atomic<hal::Timestamp> last_actuator_feedback_timestamp_us {0};
    std::atomic<std::uint8_t> actuator_reachable_mask {0};
    std::atomic<ActuatorFdirState> actuator_fdir_state {
        ActuatorFdirState::Healthy};

    // Single-writer telemetry-task state. The sample timestamp, not the
    // scheduler receipt time, defines identity; a held snapshot is never
    // re-stamped and emitted as a fresh physical measurement.
    uint64_t last_telemetry_sample_time_us {0};
    bool has_last_telemetry_sample_time {false};
    // Equal acquisition timestamps are normally duplicates. One equal-time
    // frame is nevertheless required when navigation's diagnostic identity
    // changes on the sample that caused a failure/reset/phase edge. Record the
    // last successfully transmitted identity so that edge is sent once without
    // inventing a newer physical timestamp.
    gnc::NavigationHealth last_telemetry_nav_health =
        gnc::NavigationHealth::Uninitialized;
    gnc::NavigationFailureReason last_telemetry_nav_failure_reason =
        gnc::NavigationFailureReason::None;
    std::uint32_t last_telemetry_nav_reset_count {0};
    int last_telemetry_flight_phase {0};
    std::uint32_t last_telemetry_phase_epoch {0};
    dynamics::FlightPhaseTransitionReason
        last_telemetry_phase_transition_reason {
            dynamics::FlightPhaseTransitionReason::Initialization};
    dynamics::BurnoutEvidence last_telemetry_burnout_evidence {
        dynamics::BurnoutEvidence::None};
    bool last_telemetry_state_valid {false};
    bool has_last_telemetry_diagnostic {false};

    // Computed intent and delivered actuation are deliberately separate.
    // `control_computed_cmd` proves GNC produced a non-neutral command;
    // `control_produced_cmd` flips only when the HAL write accepts it.
    std::atomic<bool>     control_computed_cmd {false};
    std::atomic<bool>     control_produced_cmd {false};

    // Fixed-storage pre-flight alignment accumulator. The flight path does
    // not initialize attitude from a default quaternion: it averages real
    // accelerometer + magnetometer samples, then performs tilt-compensated
    // magnetic alignment. No allocation occurs in the 1 kHz task.
    gnc::StoredVec3 alignment_accel_sum = gnc::StoredVec3::Zero();
    gnc::StoredVec3 alignment_mag_sum_nt = gnc::StoredVec3::Zero();
    std::uint32_t alignment_sample_count = 0;
    gnc::StoredVec4 aligned_quaternion =
        gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    bool alignment_valid = false;

    // Physical-sample identity and receipt time are deliberately separate:
    // device timestamps/counters decide whether a sample is new, while the
    // flight monotonic receipt time owns age/freshness decisions.
    hal::Timestamp last_gps_timestamp_us = 0;
    hal::Timestamp last_baro_timestamp_us = 0;
    hal::Timestamp last_mag_timestamp_us = 0;
    hal::Timestamp last_gps_source_timestamp_us = 0;
    hal::Timestamp last_baro_source_timestamp_us = 0;
    hal::Timestamp last_mag_source_timestamp_us = 0;
    std::uint32_t last_baro_source_sample_count = 0;
    std::uint32_t last_mag_source_sample_count = 0;
    hal::Timestamp alignment_timestamp_us = 0;
    Scalar next_gps_poll_s = 0.0;
    Scalar next_baro_poll_s = 0.0;
    Scalar next_mag_poll_s = 0.0;
    bool gps_cache_initialized = false;
    bool baro_cache_initialized = false;
    bool mag_cache_initialized = false;
    bool gps_source_identity_fault = false;
    bool baro_source_identity_fault = false;
    bool mag_source_identity_fault = false;
    gnc::StoredVec3 gps_position_ned_m = gnc::StoredVec3::Zero();
    gnc::StoredVec3 gps_velocity_ned_m_s = gnc::StoredVec3::Zero();
    Scalar baro_altitude_above_launch_m = 0.0;
    gnc::StoredVec3 mag_body_nt = gnc::StoredVec3::Zero();
    bool gps_valid = false;
    bool baro_valid = false;
    bool mag_valid = false;

    // A valid cached IMU may be held briefly by its source, but the nav
    // backend must never propagate it twice. HalImuSource turns an over-age
    // duplicate invalid; this cursor suppresses the tolerated duplicates.
    Scalar last_imu_sample_time_s = -1.0;
    bool imu_sample_initialized = false;

    // J-SEEKER-ACTIVATION — seeker uncage latch (one-way: a caged seeker
    // can't track even if in view; uncage is irreversible — mirrors the
    // sim ClosedLoopRunner's `seeker_armed_`). Initialised in
    // register_flight_tasks: true from t=0 when the activation guard is
    // Immediate (LOBL, the default ⇒ legacy always-armed bit-exact),
    // false otherwise (LOAL — the guidance task latches it true the first
    // tick `gnc::evaluate_guard` fires).
    std::atomic<bool>     seeker_armed {false};

    // Mission time the vehicle reached Launch (flight_phase >= 3), latched
    // once — the `time_since_ignition` uncage guard references it. NaN
    // until latched (so the guard stays inert pre-launch, Rule #12).
    std::atomic<Scalar>   seeker_t_ignition {0.0};
    std::atomic<bool>     seeker_t_ignition_valid {false};

    // Counts ticks where the seeker was ARMED + locked and a LOS-rate
    // measurement was stamped onto the NavState. Stays 0 for a caged
    // (never-uncaged) seeker — the test assertion for LOAL gating.
    std::atomic<uint64_t> seeker_los_feeds {0};

    // Optional signed-GNC Mach-hold consumer. These counters are the replay
    // evidence that target Mach and PI limits influence the actual control
    // tick rather than merely decoding into a package object.
    std::atomic<uint64_t> autothrottle_ticks {0};
    std::atomic<Scalar>   autothrottle_last_command {0.0};

};

// ---------------------------------------------------------------------------
// register_flight_tasks — the entry point.
//
// On success, returns a `unique_ptr<FlightLoopState>` whose lifetime
// the caller MUST extend past `Scheduler::stop()`.
//
// On failure (any `add_task` rejected, missing required binding, bad
// rate combination, etc.), returns nullptr and the scheduler is left
// untouched — the caller is free to retry after fixing the issue.
//
// Required bindings: `nav`, `guidance`, `autopilot`, `allocator`,
// `imu`, `actuator_sink` (any null → rejected).
// ---------------------------------------------------------------------------
std::unique_ptr<FlightLoopState> register_flight_tasks(
    rt::Scheduler&             sch,
    FlightTaskBindings         bindings,
    FlightTasksConfig          config = {});

}  // namespace jihad::runtime
