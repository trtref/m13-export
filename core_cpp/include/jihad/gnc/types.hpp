// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/gnc/types.hpp — Data structures flowing between GNC layers.
//
// Parity with 6DOF_v4_pure/gnc/types.py.  These are pure value types
// (no pointers, no shared state) — copies are cheap and required to avoid
// the silent-aliasing bugs the legacy Python code calls out.

#pragma once

#include "jihad/common/types.hpp"

#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <string>
#include <unordered_map>

namespace jihad::gnc {

// Portable pi constant. <cmath>'s M_PI is a POSIX/GNU extension and
// is not declared in strict-ISO C++ / newlib builds (ARM cross-compile
// uses arm-none-eabi-g++ which lacks the C++20 <numbers> header). The
// literal value below is the IEEE 754 double-precision representation
// of pi (53 bits, accurate to ~1 ULP).
inline constexpr double kPi = 3.14159265358979323846;

// Unaligned aliases used for struct fields that pass through pybind11's
// `def_readwrite` machinery — avoids 32-byte alignment crashes when Python
// constructs the holding struct.  The runtime methods still consume the
// aligned `jihad::Vector3 / Vector4`, with implicit conversion at call sites.
using StoredVec3 = Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>;
using StoredVec4 = Eigen::Matrix<Scalar, 4, 1, Eigen::DontAlign>;

// ---------------------------------------------------------------------------
// Mission mode (separate concept from FlightPhase — drives guidance choice)
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding MissionMode requires:
//   - ~20 switch/case sites (grep "case MissionMode" — 47 files reference it)
//   - guidance/*.cpp, control.cpp, closed_loop_runner.cpp, gnc_factories.py
//   - DAL B reviewer pass (selects guidance law at runtime)
// Rationale: 7 modes cover standby/boost/midcourse/terminal/intercept/coast/recovery.
enum class MissionMode {
    Standby,    // on the pad, no control
    Boost,      // gravity-turn / attitude-hold during powered ascent
    Midcourse,  // long-range guidance toward target
    Terminal,   // final-phase precision guidance
    Intercept,  // proportional navigation against moving target
    Coast,      // exoatmospheric or drift-only
    Recovery,   // descent / recovery (future)
};

// ---------------------------------------------------------------------------
// Guidance authority-domain contract.
//
// This is a bit mask, not a priority list.  Most laws own one command domain;
// a small number intentionally provide two equivalent controller-facing
// realizations (for example glide emits attitude for attitude regulators and
// acceleration for three-loop autopilots).  A set bit therefore means the
// channel is authoritative.  Fields outside the mask are telemetry twins and
// must be removed by canonicalize_guidance_command() before a controller or a
// design oracle consumes the command.
//
// Dynamic == 0 is reserved for laws that command nothing (passthrough and
// planning-only ballistic-coast aliases).  BallisticGuidance itself declares
// an attitude command.  Dynamic is not an escape hatch for an undeclared
// runtime output.  Composite sequencers expose the active child mask through
// GuidanceLaw::active_output_domain().
// ---------------------------------------------------------------------------
enum class GuidanceOutputDomain : std::uint16_t {
    Dynamic = 0u,
    AccelerationNed = 1u << 0u,
    AttitudeQuaternion = 1u << 1u,
    BodyRate = 1u << 2u,
    AngularAccelerationBody = 1u << 3u,
    DirectFin = 1u << 4u,
    AltitudeSetpoint = 1u << 5u,
    Thrust = 1u << 6u,
};

inline constexpr GuidanceOutputDomain operator|(GuidanceOutputDomain lhs,
                                                 GuidanceOutputDomain rhs) noexcept {
    return static_cast<GuidanceOutputDomain>(
        static_cast<std::uint16_t>(lhs) | static_cast<std::uint16_t>(rhs));
}

inline constexpr GuidanceOutputDomain operator&(GuidanceOutputDomain lhs,
                                                 GuidanceOutputDomain rhs) noexcept {
    return static_cast<GuidanceOutputDomain>(
        static_cast<std::uint16_t>(lhs) & static_cast<std::uint16_t>(rhs));
}

inline constexpr bool guidance_output_domain_contains(
    GuidanceOutputDomain mask, GuidanceOutputDomain channel) noexcept {
    return (static_cast<std::uint16_t>(mask) &
            static_cast<std::uint16_t>(channel)) != 0u;
}

// True when every channel declared by `candidate` is also declared by
// `possible`.  Registry metadata describes the law-level POSSIBLE set, while
// an execution contract describes the exact set selected by one configured
// instance; those are intentionally related by subset, not equality.
inline constexpr bool guidance_output_domain_is_subset(
    GuidanceOutputDomain candidate, GuidanceOutputDomain possible) noexcept {
    const auto candidate_bits = static_cast<std::uint16_t>(candidate);
    const auto possible_bits = static_cast<std::uint16_t>(possible);
    return (candidate_bits & possible_bits) == candidate_bits;
}

inline constexpr GuidanceOutputDomain kAllGuidanceOutputDomains =
    GuidanceOutputDomain::AccelerationNed |
    GuidanceOutputDomain::AttitudeQuaternion |
    GuidanceOutputDomain::BodyRate |
    GuidanceOutputDomain::AngularAccelerationBody |
    GuidanceOutputDomain::DirectFin |
    GuidanceOutputDomain::AltitudeSetpoint |
    GuidanceOutputDomain::Thrust;

inline constexpr bool guidance_output_domain_is_valid(
    GuidanceOutputDomain mask) noexcept {
    return (static_cast<std::uint16_t>(mask) &
            ~static_cast<std::uint16_t>(kAllGuidanceOutputDomains)) == 0u;
}

inline constexpr std::uint8_t guidance_output_domain_count(
    GuidanceOutputDomain mask) noexcept {
    std::uint16_t raw = static_cast<std::uint16_t>(mask);
    std::uint8_t count = 0u;
    while (raw != 0u) {
        count = static_cast<std::uint8_t>(count + (raw & 1u));
        raw = static_cast<std::uint16_t>(raw >> 1u);
    }
    return count;
}

// Reference semantics exposed by the C++ algorithm registry.  This enum is
// deliberately independent from the command domain: PN commands acceleration
// but defines a terminal constraint set, while pitch-program commands attitude
// and defines a time-varying setpoint profile.
enum class GuidanceReferenceRole : std::uint8_t {
    None = 0,
    SetpointProfile = 1,
    PrescribedGeometricPath = 2,
    PrescribedStateTrajectory = 3,
    TerminalConstraintSet = 4,
    StabilizationObjective = 5,
};

inline const char* guidance_reference_role_name(
    GuidanceReferenceRole role) noexcept {
    switch (role) {
        case GuidanceReferenceRole::None: return "none";
        case GuidanceReferenceRole::SetpointProfile: return "setpoint_profile";
        case GuidanceReferenceRole::PrescribedGeometricPath:
            return "prescribed_geometric_path";
        case GuidanceReferenceRole::PrescribedStateTrajectory:
            return "prescribed_state_trajectory";
        case GuidanceReferenceRole::TerminalConstraintSet:
            return "terminal_constraint_set";
        case GuidanceReferenceRole::StabilizationObjective:
            return "stabilization_objective";
    }
    return "invalid";
}

enum class GuidanceOutputComposition : std::uint8_t {
    None = 0,
    Single = 1,
    Alternatives = 2,
    Compound = 3,
};

// Guidance-law lifecycle and input contract.  These types live beside the
// output-domain contract because both the runtime law interface and the
// discovery registry consume them; placing them in guidance.hpp would make
// registry-only users depend on concrete law definitions.
enum class GuidanceReferenceEpoch : std::uint8_t {
    LawDefault = 0,
    MissionStart = 1,
    Launch = 2,
    SegmentEntry = 3,
};

enum class GuidancePreactivationPolicy : std::uint8_t {
    LawDefault = 0,
    None = 1,
    InitializeOnly = 2,
    FullStateEvolution = 3,
};

enum class GuidanceResetPolicy : std::uint8_t {
    LawDefault = 0,
    MissionStart = 1,
    SegmentEntry = 2,
};

enum class GuidanceHandoffKind : std::uint8_t {
    Immediate = 0,
    Crossfade = 1,
};

enum GuidanceRequiredInput : std::uint32_t {
    GuidanceInputNavigation = 1u << 0u,
    GuidanceInputTarget = 1u << 1u,
    GuidanceInputSeekerLosRate = 1u << 2u,
};

// Controller-side half of the guidance/control interface contract. Guidance
// laws declare what they may emit; each autopilot independently declares what
// it can consume and the deterministic order used when a law offers equivalent
// alternatives. Keeping the policy as enum bits (rather than controller-name
// string maps in the runner) makes wrappers and phase composites composable.
// @req SR-GUI-REF-CONTRACT-001
inline constexpr std::size_t kMaxGuidanceInputPriority = 7u;

struct AutopilotGuidanceInputContract {
    GuidanceOutputDomain accepted_domains = GuidanceOutputDomain::Dynamic;
    std::array<GuidanceOutputDomain, kMaxGuidanceInputPriority>
        alternative_priority{};
    std::uint8_t alternative_priority_count = 0u;

    // A non-zero mask is one exact multi-channel command this controller can
    // consume atomically. None of the current flight controllers declares a
    // compound input; the field prevents a future compound law from being
    // silently reduced to one channel.
    GuidanceOutputDomain accepted_compound_domains =
        GuidanceOutputDomain::Dynamic;
};

inline constexpr bool autopilot_guidance_input_contract_is_valid(
    const AutopilotGuidanceInputContract& contract) noexcept {
    if (!guidance_output_domain_is_valid(contract.accepted_domains) ||
        !guidance_output_domain_is_valid(
            contract.accepted_compound_domains) ||
        contract.alternative_priority_count > kMaxGuidanceInputPriority ||
        !guidance_output_domain_is_subset(
            contract.accepted_compound_domains, contract.accepted_domains)) {
        return false;
    }
    if (contract.accepted_compound_domains != GuidanceOutputDomain::Dynamic &&
        guidance_output_domain_count(contract.accepted_compound_domains) < 2u) {
        return false;
    }

    GuidanceOutputDomain priority_union = GuidanceOutputDomain::Dynamic;
    for (std::size_t i = 0u;
         i < static_cast<std::size_t>(contract.alternative_priority_count);
         ++i) {
        const GuidanceOutputDomain domain = contract.alternative_priority[i];
        if (guidance_output_domain_count(domain) != 1u ||
            !guidance_output_domain_is_subset(domain,
                                               contract.accepted_domains) ||
            guidance_output_domain_contains(priority_union, domain)) {
            return false;
        }
        priority_union = priority_union | domain;
    }

    // Every accepted single channel must have a deterministic priority. This
    // also makes registry metadata sufficient for preflight selection.
    return priority_union == contract.accepted_domains;
}

inline const char* guidance_output_composition_name(
    GuidanceOutputComposition composition) noexcept {
    switch (composition) {
        case GuidanceOutputComposition::None: return "none";
        case GuidanceOutputComposition::Single: return "single";
        case GuidanceOutputComposition::Alternatives: return "alternatives";
        case GuidanceOutputComposition::Compound: return "compound";
    }
    return "invalid";
}

inline constexpr bool guidance_output_composition_matches_domains(
    GuidanceOutputDomain domains,
    GuidanceOutputComposition composition) noexcept {
    if (!guidance_output_domain_is_valid(domains)) return false;
    const std::uint8_t count = guidance_output_domain_count(domains);
    if (count == 0u) return composition == GuidanceOutputComposition::None;
    if (count == 1u) return composition == GuidanceOutputComposition::Single;
    return composition == GuidanceOutputComposition::Alternatives ||
           composition == GuidanceOutputComposition::Compound;
}

inline constexpr bool guidance_output_contract_is_valid(
    GuidanceOutputDomain domains,
    GuidanceOutputComposition composition,
    GuidanceOutputDomain preferred = GuidanceOutputDomain::Dynamic) noexcept {
    if (!guidance_output_composition_matches_domains(domains, composition)) {
        return false;
    }
    const std::uint8_t count = guidance_output_domain_count(domains);
    if (count == 0u) {
        return composition == GuidanceOutputComposition::None &&
               preferred == GuidanceOutputDomain::Dynamic;
    }
    if (!guidance_output_domain_is_valid(preferred) ||
        preferred == GuidanceOutputDomain::Dynamic ||
        (preferred & domains) != preferred) {
        return false;
    }
    if (count == 1u) {
        return composition == GuidanceOutputComposition::Single &&
               preferred == domains;
    }
    if (composition == GuidanceOutputComposition::Alternatives) {
        return guidance_output_domain_count(preferred) == 1u;
    }
    return composition == GuidanceOutputComposition::Compound &&
           preferred == domains;
}

const char* mission_mode_name(MissionMode m) noexcept;
MissionMode parse_mission_mode(const std::string& s);

// ---------------------------------------------------------------------------
// AirDataSource — provenance stamp on AirDataState (J-ATM-UNIFY.1, D1).
//
// Records *where* the {ρ, a, mach, q̄} block came from so downstream code
// (schedulers, telemetry, KPI) can reason honestly about wind-blindness and
// sensor mode. This is a CLOSED-ENUM (Rule #24): adding a value forces a
// review of every consumer that switches on `air_data.source`.
//
// Value semantics:
//   Unset                     — default; block was never populated (valid=false)
//   IsaFallback               — filler when no profile / non-finite pos-vel;
//                               matches legacy exp(-h/8500) fallback path
//   ProfileDensityGroundSpeed — flight primary: ρ,a from atmosphere profile at
//                               nav altitude; speed = |v_ned| (ground). No pitot
//                               ⇒ q̄ is honestly wind-blind (Gap C, D3, D6).
//   TruthReferenceVRel        — diagnostic only: same ρ but speed = |v_rel|.
//                               NEVER written into flight NavState; published
//                               beside it so the wind-blindness gap can be
//                               observed live (Gap C observability).
//   SensedAirData             — future: baro + GPS-derived (J-ATM-UNIFY.5) or
//                               eventual pitot. Not populated in Phase 1.
// ---------------------------------------------------------------------------
enum class AirDataSource : uint8_t {
    Unset = 0,
    IsaFallback = 1,
    ProfileDensityGroundSpeed = 2,
    TruthReferenceVRel = 3,
    SensedAirData = 4,
};

// ---------------------------------------------------------------------------
// AirDataState — unified {mach, altitude, q̄, ρ, a} block flowing from the
// runner into NavState and out through the scheduler choke point
// (`derive_scheduler_air_data`). Rule #25 — every scalar carries its unit in
// the name.
//
// Contract:
//   * Filled by `Simulator::air_data_flight_estimate()` after the nav update.
//   * `valid=false` ⇒ every consumer MUST fall back to the legacy path
//     (Rule #20 bit-exact fallback). Non-finite pos/vel forces this branch.
//   * `altitude_msl_m` is geometric MSL (matches `atmosphere_altitude_msl(pos)`
//     — datum-correct across flat/WGS-84 sims). Baro/GPS blending on hardware
//     is a declared secondary approximation (registry entry
//     `baro-pressure-altitude-vs-geometric`).
//   * `density_kg_m3` already carries any active thermal-fault multiplier —
//     it is the same ρ the physics integrator sees this tick.
//   * `q_dynamic_pa = ½·ρ·|v_speed|²` where |v_speed| depends on `source`
//     (see enum above). Ground-speed variant is honest for a pitot-less
//     vehicle; the truth-reference variant exists ONLY on the diagnostic
//     publisher and never on the flight NavState.
// ---------------------------------------------------------------------------
struct AirDataState {
    Scalar mach = 0.0;
    Scalar altitude_msl_m = 0.0;
    Scalar q_dynamic_pa = 0.0;
    Scalar density_kg_m3 = 0.0;
    Scalar speed_of_sound_mps = 0.0;
    AirDataSource source = AirDataSource::Unset;
    bool valid = false;
};

// Dynamic-pressure sample boundary used by every GNC path.  The current
// air-data block remains the authoritative physical sample for modern
// schedulers/controllers.  `PreviousSchedulerTick` is an explicit sampled-data
// contract for source laws whose executed ordering consumes q[n-1] together
// with navigation[n] (for example Raj M_acc_yaw_command_0).  It must never be
// inferred from a rocket id or reproduced by shifting timestamps.
enum class DynamicPressureSampleBoundary : std::uint8_t {
    CurrentSchedulerTick = 0,
    PreviousSchedulerTick = 1,
};

// ---------------------------------------------------------------------------
// NavState — state estimate emitted by NavigationBackend
// Optional fields use a `has_X` boolean flag + always-present value
// (mirrors `std::optional<T>` semantics but avoids pybind11+Eigen
// alignment issues with optional<Eigen::Matrix>).
// ---------------------------------------------------------------------------
struct NavState {
    Scalar t = 0.0;
    StoredVec3 pos_ned = StoredVec3::Zero();
    StoredVec3 vel_ned = StoredVec3::Zero();
    StoredVec4 quat = StoredVec4(1.0, 0.0, 0.0, 0.0);   // body→NED scalar-first
    // rad/s, canonical physical body axes [roll-X, pitch-Y, yaw-Z].
    // Historical Wy/Wz names are storage labels and never change this order.
    StoredVec3 omega_body = StoredVec3::Zero();
    StoredVec3 accel_body = StoredVec3::Zero();          // sensed (when has_accel_body=true)
    bool has_accel_body = false;
    Scalar mass = 0.0;
    Scalar thrust = 0.0;                                // N
    Scalar lat = 0.0;                                   // rad
    Scalar lon = 0.0;                                   // rad
    Scalar alt = 0.0;                                   // m MSL
    StoredVec4 actuator_positions = StoredVec4::Zero();  // (when has_actuator_positions=true)
    bool has_actuator_positions = false;
    // Seeker-measured (noisy LOS unit → Zarchan Ch.7 two-state fading-memory
    // filter, NOT a finite difference) line-of-sight angular rate in NED
    // (rad/s). Populated by ClosedLoopRunner when a SeekerLosModel is attached
    // (Zarchan Ch.3 Fig 3.1 homing loop). When
    // has_los_rate_meas is true, proportional navigation consumes this in place
    // of the ideal geometric ω_LOS it would otherwise compute from truth. The
    // default (false) keeps every legacy run on the bit-exact ideal path.
    StoredVec3 los_rate_meas_ned = StoredVec3::Zero();
    bool has_los_rate_meas = false;
    // J-R7.CH8.1 — true when a GATING seeker (FOV/range acquisition gates) is
    // active for this run. When set AND has_los_rate_meas is false (the seeker
    // never acquired the target — out of FOV/range from launch), proportional
    // navigation must COAST (zero LOS rate → no lateral command → ballistic),
    // NOT fall back to the ideal truth LOS. This is what makes a seeker that
    // cannot see the target actually MISS. False ⇒ legacy: no seeker, or an
    // always-measures noise-only seeker (ideal-truth fallback preserved).
    bool seeker_gated = false;
    // Estimated TARGET acceleration in NED (m/s²) from the Zarchan Ch.7
    // three-state target-maneuver estimator (Listing 7.4). Populated by
    // ClosedLoopRunner when the opt-in estimator is attached. When
    // has_target_accel_est is true, Augmented PN / Optimal PN consume THIS
    // estimate in place of the truth target acceleration (TargetState::accel_ned)
    // for the maneuver-augmentation term. Default (false) keeps APN on truth
    // (the deterministic, optimistic default — Rule #20).
    StoredVec3 target_accel_est_ned = StoredVec3::Zero();
    bool has_target_accel_est = false;
    // J-ATM-UNIFY.1 — unified air-data block. Populated by ClosedLoopRunner
    // via `Simulator::air_data_flight_estimate()` after each nav update
    // (Phase 2 wires the write; Phase 3 flips the runner flag on and adds the
    // scheduler read path). Default (`valid=false`, `source=Unset`) preserves
    // bit-exact legacy scheduling — consumers must branch on `valid`.
    AirDataState air_data;
    // System-wide sampled-data companion to `air_data.q_dynamic_pa`. The
    // ClosedLoopRunner stamps the pressure consumed at the immediately
    // preceding scheduler tick before any guidance/control backend executes.
    // A false flag means there is no predecessor (mission start/reset); laws
    // that explicitly require PreviousSchedulerTick consume zero, never the
    // current value as a silent fallback.
    Scalar previous_q_dynamic_pa = 0.0;
    bool has_previous_q_dynamic_pa = false;
    int flight_phase = 0;                                // FlightPhase enum int
    // Active powered stage index (0-based), mirrored from
    // Simulator::current_stage_idx() by ClosedLoopRunner each tick. 0 for a
    // single-stage run and every pre-separation tick; advances to 1, 2, … at
    // each stage-separation event. Lets a stage-aware guidance law (e.g. the
    // Fused Reserve core's Boost1/Boost2 split) distinguish powered stages that
    // the flat FlightPhase enum collapses into one PoweredAscent. Default 0 ⇒
    // bit-exact for every legacy consumer that ignores it (Rule #20).
    int stage_index = 0;
    Eigen::MatrixXd covariance;                          // empty matrix if absent
    bool has_covariance = false;
};

// ---------------------------------------------------------------------------
// NavigationDiagnostics — health/quality metadata emitted by NavigationBackend.
//
// Kept separate from NavState so hot-path consumers do not need to carry a full
// covariance matrix. A backend may expose covariance dimensions + trace and the
// latest innovation/rejection counters without allocating per tick.
// ---------------------------------------------------------------------------
enum class NavigationHealth : std::uint8_t {
    Uninitialized = 0,
    Healthy       = 1,
    Degraded      = 2,
    Failed        = 3,
};

enum class NavigationFailureReason : std::uint8_t {
    None                         = 0,
    NonFiniteStateOrCovariance   = 1,
    PositionEnvelopeExceeded     = 2,
    VelocityEnvelopeExceeded     = 3,
    CovarianceEnvelopeExceeded   = 4,
    InnovationRejectionLockout   = 5,
    MissingFlightInitialization  = 6,
    UnsupportedFlightInput       = 7,
    InvalidImuMeasurement        = 8,
    InvalidGpsMeasurement        = 9,
    InvalidBarometerMeasurement  = 10,
    InvalidMagnetometerMeasurement = 11,
    InvalidAlignmentMeasurement  = 12,
};

enum class NavigationSensorStatus : std::uint8_t {
    Never = 0,
    Accepted = 1,
    Rejected = 2,
    Propagated = 3,
    Invalid = 4,
    Unsupported = 5,
};

struct NavigationSensorDiagnostics {
    bool supported = false;
    std::uint32_t attempts = 0;
    std::uint32_t accepted = 0;
    std::uint32_t rejected = 0;
    Scalar last_attempt_time_s = -1.0;
    Scalar last_accepted_time_s = -1.0;
    NavigationSensorStatus last_status = NavigationSensorStatus::Never;
};

struct NavigationImuDiagnostics {
    bool supported = false;
    std::uint32_t samples = 0;
    std::uint32_t propagated = 0;
    std::uint32_t invalid = 0;
    Scalar last_sample_time_s = -1.0;
    Scalar last_propagated_time_s = -1.0;
    NavigationSensorStatus last_status = NavigationSensorStatus::Never;
};

struct NavigationDiagnostics {
    // This is the authoritative contract used by both the simulator and the
    // flight task. A finite NavState is not necessarily a trustworthy state:
    // `state_valid` is true only after a real initialization and while the
    // estimator is Healthy/Degraded. Failed is latched until an explicit
    // reset; no truth/default-state self-heal is permitted.
    NavigationHealth health = NavigationHealth::Uninitialized;
    NavigationFailureReason failure_reason = NavigationFailureReason::None;
    bool state_valid = false;
    // Monotonic estimator-generation identity. Every explicit or internally
    // fault-triggered reset advances it before reinitialization.
    std::uint32_t reset_count = 0;

    bool has_covariance = false;
    int covariance_rows = 0;
    int covariance_cols = 0;
    Scalar covariance_trace = 0.0;

    bool has_filter_diagnostics = false;
    Scalar innovation_norm = 0.0;
    Scalar innovation_chi2 = 0.0;
    int rejections_total = 0;

    // Packed symmetric position covariance [NN, NE, ND, EE, ED, DD] in m².
    // `has_position_covariance` is false for truth/noisy backends and for a
    // non-finite or non-PSD block; consumers must not fabricate an ellipse.
    bool has_position_covariance = false;
    std::array<Scalar, 6> position_covariance_ned_m2{};
    NavigationSensorDiagnostics gps{};
    NavigationImuDiagnostics imu{};
    NavigationSensorDiagnostics baro{};
    NavigationSensorDiagnostics mag{};
};

enum class GuidanceDiagnosticKind {
    None = 0,
    ProportionalNavigation = 1,
    OptimalPn = 2,
    BangBang = 3,
    ImpactAngle = 4,
    SlidingMode = 5,
    Igc = 6,
};

struct GuidanceDiagnostics {
    GuidanceDiagnosticKind kind = GuidanceDiagnosticKind::None;
    bool is_augmented_pn = false;
    int los_rate_filter_rejections = 0;
    bool has_min_range = false;
    Scalar min_range_m = 0.0;

    bool has_opn_diagnostics = false;
    Scalar opn_t_go = 0.0;
    Scalar opn_closing_speed = 0.0;
    StoredVec3 opn_zem = StoredVec3::Zero();

    // Bang-bang runtime truth.  These values come from the same compute()
    // invocation that emitted accel_cmd_ned; trace consumers must not
    // reconstruct the switching decision from down-sampled navigation data.
    bool has_bang_bang_diagnostics = false;
    StoredVec3 bang_bang_switching_surface = StoredVec3::Zero();
    std::array<int, 3> bang_bang_axis_state{0, 0, 0};

    // PN LOS-rate filter truth from the exact compute() invocation.  The raw
    // and filtered values are kept together so latency/attenuation is measured
    // without reconstructing geometry from a down-sampled trajectory.
    bool has_los_rate_diagnostics = false;
    bool los_rate_filter_enabled = false;
    Scalar los_rate_filter_cutoff_hz = 0.0;
    StoredVec3 los_rate_raw_ned = StoredVec3::Zero();
    StoredVec3 los_rate_filtered_ned = StoredVec3::Zero();

    // Impact-angle law decomposition: current/desired/error angle plus the two
    // acceleration terms whose gains are N1 and N2 respectively.
    bool has_impact_angle_diagnostics = false;
    Scalar impact_gamma_rad = 0.0;
    Scalar impact_gamma_desired_rad = 0.0;
    Scalar impact_gamma_error_rad = 0.0;
    StoredVec3 impact_pn_accel_ned = StoredVec3::Zero();
    StoredVec3 impact_correction_accel_ned = StoredVec3::Zero();

    // Sliding-mode guidance truth. boundary_output is sat(surface / Phi), the
    // actual nonlinear value multiplied by K before the acceleration cap.
    bool has_smc_guidance_diagnostics = false;
    StoredVec3 smc_sliding_surface = StoredVec3::Zero();
    StoredVec3 smc_boundary_output = StoredVec3::Zero();
    bool smc_outside_boundary_layer = false;

    // IGC fixed-size runtime state. predicted_miss is the constant-velocity
    // zero-effort miss at the law's current time-to-go estimate.
    bool has_igc_diagnostics = false;
    StoredVec3 igc_predicted_miss_ned = StoredVec3::Zero();
    std::array<Scalar, 6> igc_augmented_state{};

    // J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §4.2) — guidance-program
    // sequencer observability. Present (has_program=true) ONLY when the active
    // guidance law IS a GuidanceProgramGuidance, so the trace/log can show the
    // operator which AUTHORED segment is driving the flight, distinct from the
    // physical FlightPhase (plan §4.4/§6.5). All values are NaN-safe defaults
    // for laws that are not a program (has_program stays false).
    bool has_program = false;
    int program_active_index = 0;        // active_guidance_step_index (0-based)
    int program_segment_count = 0;       // total authored segments
    // Active segment's EXIT guard (GuidanceGuard ordinal) + its threshold. This
    // is the condition the program is CURRENTLY waiting on to advance.
    int program_active_guard = 0;
    Scalar program_active_guard_value = std::numeric_limits<Scalar>::quiet_NaN();
    // The guard that LAST fired to cause a step transition + the threshold it
    // crossed (last_guidance_transition_guard / last_guidance_transition_value).
    // -1 / NaN until the first transition (program still on segment 0).
    int program_last_transition_guard = -1;
    Scalar program_last_transition_value =
        std::numeric_limits<Scalar>::quiet_NaN();
    // Active segment's guidance law id (e.g. "pn", "passthrough"). Points to the
    // law's static name() literal (no allocation, no dangling) — nullptr when
    // has_program is false. active_guidance_law_id.
    const char* program_active_law_name = nullptr;
    // J-GNC-LIFECYCLE — calculation and authority are independent.  Bit i in
    // calculating_mask means segment i evolved state on this tick; authority
    // identifies the incoming authoritative segment (the arbiter owns the
    // actual command while blending).
    std::uint32_t program_calculating_mask = 0u;
    int program_authority_index = 0;
    int program_reference_epoch = 0;
    int program_preactivation_policy = 0;
    std::uint16_t program_output_domains_mask = 0u;
    int program_output_composition = 0;
    std::uint16_t program_reference_output_domain_mask = 0u;
    bool program_blending = false;
    int program_blend_from_index = -1;
    int program_blend_to_index = -1;
    Scalar program_blend_alpha = 0.0;
    bool program_transition_blocked = false;

    // Fused-reserve runtime trace. These values are copied from the exact
    // table interpolation/control path that produced the direct-fin command;
    // consumers must not reconstruct them from an artifact after the fact.
    bool has_frg_reference_tracking = false;
    int frg_phase = 0;
    bool frg_has_attitude_reference = false;
    int frg_attitude_lower_index = -1;
    int frg_attitude_upper_index = -1;
    Scalar frg_attitude_alpha = 0.0;
    Scalar frg_pitch_table_rad = 0.0;
    Scalar frg_bearing_table_rad = 0.0;
    Scalar frg_pitch_trim_rad = 0.0;
    Scalar frg_bearing_trim_rad = 0.0;
    Scalar frg_pitch_effective_cmd_rad = 0.0;
    Scalar frg_bearing_effective_cmd_rad = 0.0;
    Scalar frg_pitch_measured_rad = 0.0;
    Scalar frg_bearing_measured_rad = 0.0;
    Scalar frg_pitch_error_raw_rad = 0.0;
    Scalar frg_pitch_error_applied_rad = 0.0;
    Scalar frg_bearing_error_rad = 0.0;
    bool frg_has_lateral_reference = false;
    int frg_lateral_lower_index = -1;
    int frg_lateral_upper_index = -1;
    Scalar frg_lateral_alpha = 0.0;
    Scalar frg_lateral_pos_cmd_m = 0.0;
    Scalar frg_lateral_vel_cmd_mps = 0.0;
    Scalar frg_lateral_pos_measured_m = 0.0;
    Scalar frg_lateral_vel_measured_mps = 0.0;
    Scalar frg_lateral_pos_error_m = 0.0;
    Scalar frg_lateral_vel_error_mps = 0.0;
    Scalar frg_lateral_vel_error_weighted_m = 0.0;
    Scalar frg_lateral_gain = 0.0;
    Scalar frg_lateral_limit_g = 0.0;
    Scalar frg_lateral_accel_cmd_g = 0.0;
    Scalar frg_accel_feedback_pitch_g = 0.0;
    Scalar frg_accel_feedback_yaw_g = 0.0;
    int frg_terminal_yaw_law = 0;
    Scalar frg_terminal_bias_limit_g = 0.0;
    Scalar frg_terminal_pitch_limit_g = 0.0;
    Scalar frg_terminal_yaw_limit_g = 0.0;
    bool frg_terminal_pitch_gate_blocked = false;
    bool frg_terminal_yaw_gate_blocked = false;
    Scalar frg_terminal_signed_downrange_m = 0.0;
    Scalar frg_terminal_forward_velocity_mps = 0.0;
    bool frg_launch_gate_held = false;
    int frg_pressure_regime = 0;
    int frg_pressure_coordinate_semantics = 0;
    // Which coordinate the gain-surface Mach axes were indexed by on this run,
    // and whether each inner-rate axis actually integrated. Both are
    // configuration the operator can change and both silently alter the
    // executed law, so the RESULT must state what it used rather than leaving
    // the catalog's intent as the only account (Rule #36).
    int frg_surface_mach_coordinate = 0;
    bool frg_inner_rate_pitch_enabled = false;
    bool frg_inner_rate_yaw_enabled = false;
    int frg_rate_axis_convention = 0;
    std::int32_t frg_yaw_command_axis_convention = 0;
    int frg_angular_rate_reference = 0;
    int frg_roll_attitude_reference = 0;
    Scalar frg_control_bank_angle_rad = 0.0;
    int frg_pitch_rate_feedback_mode = 0;
    int frg_accel_feedback_output_semantics = 0;
    Scalar frg_pitch_control_sign = 0.0;
    Scalar frg_yaw_control_sign = 0.0;
    Scalar frg_effective_qbar_pa = 0.0;
    Scalar frg_guidance_qbar_pa = 0.0;
    bool frg_has_guidance_qbar_sample = false;
    int frg_guidance_qbar_sample_boundary =
        static_cast<int>(
            DynamicPressureSampleBoundary::CurrentSchedulerTick);
    bool frg_boost_peak_latched = false;
    bool frg_terminal_falling_latched = false;
    StoredVec3 frg_control_input_cmd = StoredVec3::Zero();
    StoredVec4 frg_active_gains = StoredVec4::Zero();
    // Full resolved gain set, in FrgGainChannel order: att, rate, integral,
    // roll_rate, att_yaw, rate_yaw, integral_yaw, inner_pitch, inner_yaw,
    // roll_att, roll_integral. `frg_active_gains` above remains the historical
    // four-channel view; the yaw, inner-rate and roll-loop channels had no
    // observable output at all, so per-channel gain parity could only be
    // scored against a re-implementation of the resolver rather than against
    // the resolver itself. Size is kFrgGainChannelCount, spelled literally to
    // keep gnc/types.hpp free of a gnc_fused include.
    std::array<Scalar, 11> frg_active_gains_all{};
    StoredVec3 frg_virtual_fin_cmd = StoredVec3::Zero();
    Scalar frg_pitch_command_applied_rad = 0.0;
    Scalar frg_pitch_integrand_applied_rad = 0.0;
    Scalar frg_pitch_rate_filter_body_z_rad_s = 0.0;
    Scalar frg_pitch_rate_feedback_rad_s = 0.0;
    Scalar frg_pitch_outer_integrator_rad = 0.0;
    Scalar frg_pitch_attitude_term_rad = 0.0;
    Scalar frg_pitch_rate_term_rad = 0.0;
    Scalar frg_pitch_inner_integrator_term_rad = 0.0;
    Scalar frg_pitch_output_pre_rotation_rad = 0.0;
    Scalar frg_pitch_equation_sum_rad = 0.0;
    Scalar frg_pitch_equation_residual_rad = 0.0;
    Scalar frg_pitch_command_limit_rad = 0.0;
    Scalar frg_yaw_command_applied_rad = 0.0;
    Scalar frg_yaw_integrand_applied_rad = 0.0;
    Scalar frg_yaw_rate_filter_body_y_rad_s = 0.0;
    Scalar frg_yaw_rate_feedback_rad_s = 0.0;
    Scalar frg_yaw_gain_att = 0.0;
    Scalar frg_yaw_gain_rate = 0.0;
    Scalar frg_yaw_gain_int = 0.0;
    Scalar frg_yaw_outer_integrator_rad = 0.0;
    Scalar frg_yaw_attitude_term_rad = 0.0;
    Scalar frg_yaw_rate_term_rad = 0.0;
    Scalar frg_yaw_inner_integrator_term_rad = 0.0;
    Scalar frg_yaw_output_pre_rotation_rad = 0.0;
    Scalar frg_yaw_equation_sum_rad = 0.0;
    Scalar frg_yaw_equation_residual_rad = 0.0;
    Scalar frg_yaw_command_limit_rad = 0.0;
};

enum class AutopilotDiagnosticKind {
    None = 0,
    PidCascade = 1,
    Lqr = 2,
    SlidingMode = 3,
    LinearMpc = 4,
    HInfinity = 5,
    Sdre = 6,
    ThreeLoop = 7,
};

struct AutopilotDiagnostics {
    AutopilotDiagnosticKind kind = AutopilotDiagnosticKind::None;

    bool has_pid_integrators = false;
    StoredVec3 omega_integrator = StoredVec3::Zero();
    StoredVec3 attitude_integrator = StoredVec3::Zero();

    bool has_lqr_diagnostics = false;
    int lqr_gain_rows = 0;
    int lqr_gain_cols = 0;
    Scalar lqr_gain_fro_norm = 0.0;
    Scalar lqr_cost_trace = 0.0;
    int lqr_dare_iterations = 0;

    bool has_sliding_diagnostics = false;
    StoredVec3 sliding_surface = StoredVec3::Zero();
    StoredVec3 unsat_moment_body = StoredVec3::Zero();

    bool has_mpc_diagnostics = false;
    int mpc_iterations = 0;
    bool mpc_converged = true;
    Scalar mpc_primal_residual = 0.0;
    Scalar mpc_dual_residual = 0.0;
    Scalar mpc_solution_l1 = 0.0;

    bool has_hinf_diagnostics = false;
    int hinf_controller_order = 0;
    Scalar hinf_state_l1 = 0.0;

    // SDRE (State-Dependent Riccati Equation) autopilot observability.
    // Present (has_sdre_diagnostics=true) only when the active controller
    // is an SdreController. `sdre_riccati_iterations` is the count from the
    // most recent SD-DARE (re-)solve (0 on the tabulated path — no runtime
    // solve). `sdre_used_fallback` is the Rule #13 fail-loud flag: true when
    // the online solve did NOT converge this update and the controller held
    // its last valid gain (or emitted zero moment before any valid gain).
    // `sdre_pointwise_stabilizable` is false when the SDC (A(x),B(x)) pair
    // at the current operating point could not be stabilised (degenerate
    // model or hard solver failure). `sdre_q_bar_pa` is the (floored)
    // dynamic pressure the SDC was built at, so an operator can see the
    // authority regime the gain was solved for.
    bool has_sdre_diagnostics = false;
    int sdre_riccati_iterations = 0;
    Scalar sdre_gain_fro_norm = 0.0;
    bool sdre_pointwise_stabilizable = false;
    bool sdre_used_fallback = false;
    Scalar sdre_q_bar_pa = 0.0;

    // ── Active feedback gains this tick (live gain-schedule trace) ────────
    // J-GNC-GAINTRACE — the individual feedback gains the autopilot is
    // ACTUALLY applying this tick, exposed as a fixed-size vector so a live
    // time-history can prove the gain schedule is being traversed as Mach /
    // altitude / q̄ change (the classical `LqrScheduler` / three-loop
    // schedule is otherwise only visible as the aggregate `lqr_gain_fro_norm`
    // or the static design-time table). Fixed-capacity for determinism +
    // bounded execution (Rule #20 / #26): NO heap, NO per-tick allocation.
    //
    // Semantics are per-controller — `active_gain_count` says how many entries
    // are meaningful and the labels are resolved by the consumer from
    // `kind` + index (see `active_gain_label` in the wire layer). Conventional
    // fill order per controller:
    //   * PidCascade  : [K_att_p, K_att_y, K_att_r, Kp_p, Ki_p, Kd_p,
    //                    Kp_y, Ki_y, Kd_y, Kp_r, Ki_r, Kd_r]      (12)
    //   * ThreeLoop   : [K_a, K_q, K_d, K_roll]                    (4)
    //   * Lqr / Sdre  : leading diagonal of the feedback gain K    (≤ 12)
    //   * SlidingMode : [λ_x, λ_y, λ_z, k_switch]                  (4)
    // A controller whose "gains" are not scalar feedback gains meaningful as a
    // per-tick time-series (LinearMpc / HInfinity) honestly leaves
    // `has_active_gains = false` and `active_gain_count = 0` (Rule #38).
    // Capacity is 12 to hold the full PID-cascade rate+attitude gain set (the
    // direct analogue of the classical 12-gain autopilot schedule trace).
    static constexpr int kMaxActiveGains = 12;
    bool has_active_gains = false;
    int active_gain_count = 0;
    std::array<Scalar, kMaxActiveGains> active_gains{};
};

// ---------------------------------------------------------------------------
// Target maneuver policy (Zarchan, "Tactical and Strategic Missile Guidance"
// Ch.6 — "Practical Evasive Maneuvers"). `accel_ned` carries the maneuver
// AMPLITUDE vector (peak magnitude × frozen ⊥ direction); the kind selects how
// that amplitude is shaped over time:
//   Constant  — a(t) = accel_ned (constant). Ch.5 *step* disturbance, the
//               simplest evasive class. The default + bit-exact legacy path.
//   Weave     — a(t) = |accel_ned|·sin(ω t)·dir. The barrel-roll: the target
//               sweeps ±max-g sinusoidally (max accel only part of the time).
//   VerticalS — a(t) = |accel_ned|·sign(sin ω t)·dir. The Vertical-S: always at
//               max accel, sign reversed every half-period by a 180° roll —
//               Ch.6's worst practical evasive maneuver.
// `maneuver_freq_rad_s` is ω (used by Weave/VerticalS; ignored for Constant).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding a TargetManeuverKind requires the matching
//   closed-form branch in target_state_at (below), the pybind enum + TargetPose
//   wire field (jihad_py_module.cpp / schemas.py / mission.ts — Rule #14), and
//   the Page 2.5 picker (Rule #16). Rationale: the production target model only
//   covers the two REALIZABLE periodic evasive maneuvers Ch.6 attributes to a
//   live target; ramp/parabolic/optimal-roll-reversal are design-time analysis
//   disturbances (the optimal one needs a-priori t_go — Ch.6 calls it
//   "unrealistic") and live in the design_only binomial adjoint tools (R7.74).
enum class TargetManeuverKind {
    Constant = 0,   // constant accel (Ch.5 step) — default, legacy bit-exact
    Weave = 1,      // sinusoidal barrel-roll
    VerticalS = 2,  // square-wave Vertical-S (worst practical, always max-g)
};

// ---------------------------------------------------------------------------
// Target — what we are guiding toward
// ---------------------------------------------------------------------------
struct TargetState {
    Scalar lat = 0.0;
    Scalar lon = 0.0;
    Scalar alt = 0.0;
    StoredVec3 pos_ned_launch = StoredVec3::Zero();      // (when has_pos_ned_launch=true)
    bool has_pos_ned_launch = false;
    StoredVec3 vel_ned = StoredVec3::Zero();
    StoredVec3 accel_ned = StoredVec3::Zero();           // maneuver AMPLITUDE vector
    TargetManeuverKind maneuver_kind = TargetManeuverKind::Constant;
    Scalar maneuver_freq_rad_s = 0.0;                    // ω for Weave/VerticalS
    bool moving = false;
    std::string surface_type = "ground";
};

// ---------------------------------------------------------------------------
// target_state_at — advance a launch-referenced target to the current sim time
// ---------------------------------------------------------------------------
// Zarchan, "Tactical and Strategic Missile Guidance" Ch.2, integrates the
// target forward each step (RT += V_T·dt). A homing law that reads the launch
// position `pos_ned_launch` together with the current `vel_ned` evaluates the
// relative range R and relative velocity V_rel at *different* instants — that
// mismatch corrupts the LOS rate, closing velocity, and zero-effort-miss for
// any moving target. Every guidance law that consumes the target resolves it
// through this single helper (Rule #23) so the position and velocity always
// describe the SAME instant the command is computed for.
//
// The maneuver policy (Ch.6 — Practical Evasive Maneuvers) shapes the amplitude
// `accel_ned` over time. Every branch is a CLOSED-FORM integral of the
// acceleration profile (no numeric stepping), so the helper stays a pure O(1)
// function of `t_s` even though it is called at arbitrary sub-step times by the
// CPA bracket and seeker.
//
// Stateless + deterministic (Rule #20): a pure function of the immutable launch
// state and the elapsed sim time `t_s`; no hidden state, RNG, or wall clock.
// Adversarial-safe (Rule #12): a non-finite or non-positive `t_s`, a stationary
// target (`moving == false`), or a target without an NED position returns the
// launch state UNCHANGED — so t = 0 snapshots and ground targets stay
// bit-identical to the legacy path. A periodic kind with a non-finite or
// non-positive frequency degrades safely to the Constant branch.
inline TargetState target_state_at(const TargetState& launch, Scalar t_s) {
    if (!launch.moving || !launch.has_pos_ned_launch ||
        !std::isfinite(t_s) || t_s <= Scalar{0}) {
        return launch;
    }
    TargetState now = launch;
    const Vector3 v0 = launch.vel_ned;
    const Vector3 a_amp = launch.accel_ned;  // maneuver amplitude vector

    const bool periodic = (launch.maneuver_kind != TargetManeuverKind::Constant) &&
                          std::isfinite(launch.maneuver_freq_rad_s) &&
                          launch.maneuver_freq_rad_s > Scalar{0};

    if (!periodic) {
        // Constant-acceleration kinematics (Ch.5 step); reduces to constant-
        // velocity when accel_ned is zero. pos += v·t + ½·a·t² ; vel += a·t.
        // Bit-identical to the legacy path (Rule #20).
        now.pos_ned_launch = launch.pos_ned_launch + v0 * t_s +
                             Scalar{0.5} * a_amp * (t_s * t_s);
        now.vel_ned = v0 + a_amp * t_s;
        return now;
    }

    const Scalar w = launch.maneuver_freq_rad_s;
    if (launch.maneuver_kind == TargetManeuverKind::Weave) {
        // Barrel-roll: a(t) = A·sin(ω t). Closed-form integrals:
        //   Δv = (A/ω)(1 − cos ω t) ;  Δp = (A/ω)(t − sin(ω t)/ω)
        const Scalar s = std::sin(w * t_s);
        const Scalar c = std::cos(w * t_s);
        now.vel_ned = v0 + a_amp * ((Scalar{1} - c) / w);
        now.pos_ned_launch =
            launch.pos_ned_launch + v0 * t_s + a_amp * ((t_s - s / w) / w);
        now.accel_ned = a_amp * s;  // instantaneous (APN feed-forward truth)
        return now;
    }

    // Vertical-S: a(t) = A·sign(sin ω t) (piecewise-constant ±A, sign flips
    // every half-period h = π/ω). The running integral of sign(sin ω t) and its
    // own integral are both O(1) closed forms over the completed half-periods k
    // plus the partial current one τ (Ch.6 "always at maximum acceleration").
    const Scalar h = static_cast<Scalar>(kPi) / w;          // half-period
    const Scalar k_real = std::floor(t_s / h);
    const Scalar tau = t_s - k_real * h;                     // into current half
    const long k = static_cast<long>(k_real);
    const Scalar s_cur = (k % 2 == 0) ? Scalar{1} : Scalar{-1};
    const Scalar u_full = (k % 2 == 1) ? h : Scalar{0};      // ∫sign at k·h
    const Scalar u = u_full + s_cur * tau;                    // velocity coeff
    const Scalar int_u_full =
        h * h * std::floor(k_real / Scalar{2}) +
        ((k % 2 == 1) ? (h * h / Scalar{2}) : Scalar{0});
    const Scalar int_u = int_u_full + u_full * tau + s_cur * tau * tau / Scalar{2};
    now.vel_ned = v0 + a_amp * u;
    now.pos_ned_launch = launch.pos_ned_launch + v0 * t_s + a_amp * int_u;
    now.accel_ned = a_amp * s_cur;  // instantaneous (APN feed-forward truth)
    return now;
}

// ---------------------------------------------------------------------------
// Guidance command — typed channels emitted by a guidance law.
// GuidanceExecutionContract::output_composition is authoritative: Single and
// Compound contracts define their active channels, while Alternatives remain
// present until a downstream controller/adaptor explicitly selects one using
// its declared policy. Presence flags do not establish a global priority.
// ---------------------------------------------------------------------------
struct GuidanceCmd {
    MissionMode mode = MissionMode::Standby;
    // Unclipped acceleration requested by the active guidance law.  This is
    // diagnostic evidence only; `accel_cmd_ned` remains the sole authority
    // consumed by control.  Keeping both values makes guidance saturation
    // visible instead of letting several gain settings look falsely equal.
    StoredVec3 accel_cmd_raw_ned = StoredVec3::Zero();
    bool has_accel_cmd_raw = false;
    bool accel_cmd_limited = false;
    StoredVec3 accel_cmd_ned = StoredVec3::Zero();
    bool has_accel_cmd = false;
    StoredVec4 quat_cmd = StoredVec4(1.0, 0.0, 0.0, 0.0);
    bool has_quat_cmd = false;
    StoredVec3 omega_cmd = StoredVec3::Zero();
    bool has_omega_cmd = false;
    Scalar thrust_cmd = 0.0;
    bool has_thrust_cmd = false;
    StoredVec3 los_los_rate = StoredVec3::Zero();
    bool has_los_los_rate = false;
    Scalar time_to_go = 0.0;
    bool has_time_to_go = false;
    // Stevens.G2 LTR + INDI: virtual control input — desired body-frame
    // angular acceleration (rad/s²).  Consumed by INDI / NDI inner loops.
    // The raw/limited twin follows the acceleration-NED transparency contract
    // above and is diagnostic only; angular_accel_cmd_body remains authority.
    StoredVec3 angular_accel_cmd_raw_body = StoredVec3::Zero();
    bool has_angular_accel_cmd_raw = false;
    bool angular_accel_cmd_limited = false;
    StoredVec3 angular_accel_cmd_body = StoredVec3::Zero();
    bool has_angular_accel_cmd = false;

    // J-M130-DIRECT-FIN — direct fin-deflection bypass (§5.3 / §5.6).
    // When set, the runner skips the autopilot + allocator and writes
    // these 4 fin deflections (rad) straight to the simulator, exactly
    // as M130's _altitude_autopilot writes δ fins directly. The output
    // contract/canonicalizer, not field presence order, determines whether
    // this channel owns authority; non-authoritative twins are stripped.
    StoredVec4 fin_cmd_direct = StoredVec4::Zero();
    bool has_fin_cmd_direct = false;

    // J-CTRL-ALT-HOLD (2026-07-10) — altitude setpoint handoff to a
    // control-layer altitude-hold loop. A pure-guidance law (e.g.
    // boost-alt-hold) declares WHICH altitude the vehicle should hold
    // (the loft / hold target, m MSL); the AUTOPILOT closes the loop on
    // it (P/I/D → moment or direct fin). This is the clean split that
    // moves the airframe-specific altitude PID out of the guidance law
    // and into the controller (Rule #102 semantic role, Rule #23 reuse).
    // has_alt_setpoint=false ⇒ no control-layer altitude loop (every
    // existing law bit-identical, Rule #20).
    Scalar alt_setpoint_m = 0.0;
    bool has_alt_setpoint = false;

    // J-BOOST-ALT-HOLD-DATUM (2026-07-13, Rule #41/#101) — the MSL offset that
    // converts NavState::alt to AGL for the altitude-hold loop. On the long-
    // range/ECEF nav path nav.alt is MSL, so the control-layer loop MUST subtract
    // this surveyed launch-site altitude before forming the ratio-normalised
    // error (which divides by the AGL hold height). On the flat-NED path nav.alt
    // is already pad-relative ⇒ datum 0 ⇒ bit-identical (Rule #20). With this
    // datum, alt_setpoint_m is the AGL hold height (NOT MSL) so BOTH altitudes
    // share the launch datum and the error's dynamic range is frame-invariant
    // (otherwise the ~2455 m MSL setpoint at a 2255 m site crushes it ~12x).
    Scalar alt_datum_m = 0.0;

    // J-BOOST-ALT-HOLD-DATUM (2026-07-13) — the MSL offset the control layer
    // must ADD to nav.alt before any ISA density / Mach / q̄ lookup
    // (derive_scheduler_air_data). Dual of alt_datum_m: alt_datum_m converts
    // nav.alt → AGL for the hold ERROR (subtract the site altitude on the MSL/
    // ECEF path, 0 on flat); air_alt_msl_offset_m converts nav.alt → true MSL
    // for the AIR DATA (add the site altitude on the flat path where nav.alt
    // is pad-relative, 0 on ECEF where it is already MSL). Without it a flat-
    // NED controller at a 2255 m site schedules gains against sea-level
    // ρ=1.225 while the physics flies in ρ≈0.994 (Simulator::
    // atmosphere_altitude_msl adds launch_altitude_m on the flat path) — the
    // frame-divergence root cause. Default 0 ⇒ every law that does not set it
    // leaves all consumers bit-identical (Rule #20).
    Scalar air_alt_msl_offset_m = 0.0;
};

// ---------------------------------------------------------------------------
// Control output — body-frame moment / force request from autopilot.
// ---------------------------------------------------------------------------
struct ControlCmd {
    StoredVec3 moment_body = StoredVec3::Zero();
    StoredVec3 force_body = StoredVec3::Zero();
    Eigen::VectorXd rcs_request;          // empty if no RCS demand
    bool has_rcs_request = false;
    bool saturated = false;

    // J-CTRL-ALT-HOLD (2026-07-10) — direct fin-deflection output from the
    // AUTOPILOT (rad). When has_fin_cmd_direct is set the runner writes these
    // 4 fin deflections straight to the simulator, bypassing the allocator —
    // exactly as the direct-fin path currently works from GuidanceCmd, but now
    // sourced from the CONTROL layer. This makes "direct fin write" a
    // controller OUTPUT MODE (the M130 single-loop altitude autopilot form),
    // not a guidance responsibility. Priority in the runner: a controller
    // direct-fin command overrides the moment→allocator path for this tick.
    // has_fin_cmd_direct=false ⇒ legacy moment path (bit-identical, Rule #20).
    StoredVec4 fin_cmd_direct = StoredVec4::Zero();
    bool has_fin_cmd_direct = false;
};

// ---------------------------------------------------------------------------
// Actuator command — final values sent to actuator physics.
// ---------------------------------------------------------------------------
struct ActuatorCmd {
    StoredVec4 fin_deflections = StoredVec4::Zero();
    Eigen::Matrix<Scalar, 2, 1, Eigen::DontAlign> tvc_gimbal =
        Eigen::Matrix<Scalar, 2, 1, Eigen::DontAlign>::Zero();
    Eigen::VectorXd rcs_pulses;                          // size 0 if disabled
    std::unordered_map<std::string, Scalar> meta;
};

}  // namespace jihad::gnc
