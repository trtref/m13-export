// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/flight_tasks.cpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-TIM-001 SR-TIM-003 SR-TIM-004
// @req SR-BRIDGE-TELEM-006
// @req SR-FPH-PHASE-STATE-001
//
// Registers the standard 5-task JIHAD flight loop on a
// `jihad::rt::Scheduler`.  See `flight_tasks.hpp` for the contract.
//
// Hot-path discipline (per `jihad::rt::task.hpp`):
//   * Every task lambda captures only a raw pointer to FlightLoopState.
//     No std::function copies, no shared_ptr ref bumps, no Eigen
//     allocations beyond what the backend implementations choose.
//   * The NavState → NavStateSnapshot fan-out happens once per nav tick
//     and is the only point of contact between the layered Eigen types
//     and the POD seqlock buffer.

#include "jihad/runtime/flight_tasks.hpp"

#include "jihad/common/types.hpp"
#include "jihad/gnc/flight_executive.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/nav/alignment.hpp"
#include "jihad/rt/task.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"

#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>
#include <optional>
#include <utility>

namespace jihad::runtime {

namespace {

constexpr std::uint32_t kAlignmentSamplesRequired = 200;
constexpr Scalar kAlignmentAccelMinMps2 = 7.0;
constexpr Scalar kAlignmentAccelMaxMps2 = 12.5;
constexpr Scalar kAlignmentGyroMaxRadS = 0.20;
constexpr Scalar kMilliGaussToNanoTesla = 100.0;
constexpr Scalar kMaxMissedAidingSamples = 3.0;
constexpr Scalar kSensorClockLeadToleranceS = 0.01;
// Conservative GNSS solution-quality gates. These reject low-geometry 3-D
// fixes before they can define the launch-frame initialization.
constexpr Scalar kGpsMaxHdop = 5.0;
constexpr Scalar kGpsMaxVdop = 8.0;
constexpr std::uint8_t kGpsMinSatellites = 4;

static_assert(static_cast<std::uint8_t>(gnc::NavigationHealth::Failed) == 3u,
              "NavigationHealth wire ordinal changed");
static_assert(static_cast<std::uint8_t>(
                  gnc::NavigationFailureReason::InvalidAlignmentMeasurement) == 12u,
              "NavigationFailureReason wire ordinal changed");
static_assert(
    static_cast<std::uint8_t>(
        dynamics::FlightPhaseTransitionReason::ExternalSafetyRequest) ==
        protocols::bridge::v1::kMaxFlightPhaseTransitionReasonRaw,
    "FlightPhaseTransitionReason wire ordinal changed");
static_assert(
    static_cast<std::uint8_t>(
        dynamics::BurnoutEvidence::ScheduledTimeAndAcceleration) ==
        protocols::bridge::v1::kMaxBurnoutEvidenceRaw,
    "BurnoutEvidence wire ordinal changed");

bool nav_sample_time_us(Scalar sample_time_s, uint64_t& out) noexcept {
    constexpr Scalar kUsPerSecond = Scalar{1'000'000};
    constexpr Scalar kMaxSeconds =
        static_cast<Scalar>(std::numeric_limits<uint64_t>::max()) /
        kUsPerSecond;
    if (!std::isfinite(sample_time_s) || sample_time_s < Scalar{0} ||
        sample_time_s > kMaxSeconds) {
        return false;
    }
    out = static_cast<uint64_t>(sample_time_s * kUsPerSecond);
    return true;
}

uint8_t flight_phase_wire_code(int phase) noexcept {
    if (phase >= 0 && phase <= 255) {
        return static_cast<uint8_t>(phase);
    }
    return static_cast<uint8_t>(dynamics::FlightPhase::SafeMode);
}

bool valid_sensor_rate(Scalar rate_hz) noexcept {
    return std::isfinite(rate_hz) && rate_hz > Scalar{0};
}

bool valid_launch_frame(const FlightTaskBindings& bindings) noexcept {
    return std::isfinite(bindings.launch_lat_rad) &&
           std::isfinite(bindings.launch_lon_rad) &&
           std::isfinite(bindings.launch_alt_m) &&
           std::isfinite(bindings.magnetic_declination_rad) &&
           bindings.launch_lat_rad >= -gnc::kPi * Scalar{0.5} &&
           bindings.launch_lat_rad <= gnc::kPi * Scalar{0.5} &&
           bindings.launch_lon_rad >= -gnc::kPi &&
           bindings.launch_lon_rad <= gnc::kPi &&
           bindings.magnetic_declination_rad >= -gnc::kPi &&
           bindings.magnetic_declination_rad <= gnc::kPi;
}

bool finite3(const gnc::StoredVec3& v) noexcept {
    return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2));
}

bool gps_fix_usable(const hal::GpsFix& fix) noexcept {
    return fix.status == hal::HalStatus::OK &&
           (fix.fix_type == hal::GpsFixType::FIX_3D ||
            fix.fix_type == hal::GpsFixType::DGPS ||
            fix.fix_type == hal::GpsFixType::RTK) &&
           fix.sats_used >= kGpsMinSatellites &&
           std::isfinite(fix.hdop) && fix.hdop <= kGpsMaxHdop &&
           std::isfinite(fix.vdop) && fix.vdop <= kGpsMaxVdop &&
           std::isfinite(fix.lat_deg) && std::isfinite(fix.lon_deg) &&
           std::isfinite(fix.alt_msl_m) &&
           std::isfinite(fix.vel_ned_m_s[0]) &&
           std::isfinite(fix.vel_ned_m_s[1]) &&
           std::isfinite(fix.vel_ned_m_s[2]);
}

bool timestamp_fresh(Scalar now_s,
                     hal::Timestamp sample_timestamp_us,
                     Scalar nominal_rate_hz) noexcept {
    if (!std::isfinite(now_s) || now_s < Scalar{0} ||
        !std::isfinite(nominal_rate_hz) || nominal_rate_hz <= Scalar{0}) {
        return false;
    }
    const Scalar sample_s = static_cast<Scalar>(sample_timestamp_us) * 1e-6;
    const Scalar age_s = now_s - sample_s;
    const Scalar max_age_s = kMaxMissedAidingSamples / nominal_rate_hz;
    return std::isfinite(age_s) &&
           age_s >= -kSensorClockLeadToleranceS && age_s <= max_age_s;
}

bool poll_due(Scalar now_s, Scalar& next_poll_s,
              Scalar nominal_rate_hz) noexcept {
    if (!std::isfinite(now_s) || now_s < Scalar{0} ||
        !valid_sensor_rate(nominal_rate_hz)) {
        return false;
    }
    if (now_s < next_poll_s) {
        return false;
    }
    next_poll_s = now_s + Scalar{1} / nominal_rate_hz;
    return true;
}

hal::Timestamp receipt_timestamp_us(Scalar now_s) noexcept {
    if (!std::isfinite(now_s) || now_s <= Scalar{0}) {
        return 0;
    }
    const Scalar us = now_s * Scalar{1e6};
    if (us >= static_cast<Scalar>(
                  std::numeric_limits<hal::Timestamp>::max())) {
        return std::numeric_limits<hal::Timestamp>::max();
    }
    return static_cast<hal::Timestamp>(us);
}

enum class SourceSampleDisposition : std::uint8_t {
    Invalid = 0,
    New = 1,
    Duplicate = 2,
    Regressed = 3,
};

SourceSampleDisposition classify_source_sample(
    std::uint32_t sample_count,
    hal::Timestamp source_timestamp_us,
    bool cache_initialized,
    std::uint32_t last_sample_count,
    hal::Timestamp last_source_timestamp_us) noexcept {
    if (sample_count != 0U) {
        if (!cache_initialized) {
            return SourceSampleDisposition::New;
        }
        if (last_sample_count == 0U) {
            return SourceSampleDisposition::Regressed;
        }
        const std::uint32_t delta = sample_count - last_sample_count;
        if (delta == 0U) {
            return source_timestamp_us == last_source_timestamp_us
                ? SourceSampleDisposition::Duplicate
                : SourceSampleDisposition::Regressed;
        }
        if (delta >= 0x80000000U) {
            return SourceSampleDisposition::Regressed;
        }
        // Once a source provides its monotonic timestamp it may not silently
        // drop or rewind that half of the identity on a later acquisition.
        if (last_source_timestamp_us != 0U &&
            (source_timestamp_us == 0U ||
             source_timestamp_us <= last_source_timestamp_us)) {
            return SourceSampleDisposition::Regressed;
        }
        return SourceSampleDisposition::New;
    }
    if (source_timestamp_us == 0U) {
        return SourceSampleDisposition::Invalid;
    }
    if (!cache_initialized) {
        return SourceSampleDisposition::New;
    }
    if (last_sample_count != 0U) {
        return SourceSampleDisposition::Regressed;
    }
    if (source_timestamp_us == last_source_timestamp_us) {
        return SourceSampleDisposition::Duplicate;
    }
    return source_timestamp_us > last_source_timestamp_us
        ? SourceSampleDisposition::New
        : SourceSampleDisposition::Regressed;
}

void refresh_aiding_sensors(FlightLoopState& state,
                            const ImuSample& imu) noexcept {
    if (state.bindings.gps != nullptr &&
        poll_due(imu.t, state.next_gps_poll_s,
                 state.bindings.gps->nominal_rate_hz())) {
        const hal::GpsFix fix = state.bindings.gps->read();
        const bool fix_usable = gps_fix_usable(fix);
        if (fix_usable) {
            const SourceSampleDisposition disposition = classify_source_sample(
                0U, fix.timestamp_us, state.gps_cache_initialized, 0U,
                state.last_gps_source_timestamp_us);
            if (disposition == SourceSampleDisposition::New) {
                state.gps_cache_initialized = true;
                constexpr Scalar kDegToRad = gnc::kPi / Scalar{180};
                const Vector3 origin_ecef = math::lla_to_ecef(
                    state.bindings.launch_lat_rad,
                    state.bindings.launch_lon_rad,
                    state.bindings.launch_alt_m);
                const Vector3 fix_ecef = math::lla_to_ecef(
                    fix.lat_deg * kDegToRad,
                    fix.lon_deg * kDegToRad,
                    fix.alt_msl_m);
                const Vector3 pos_ned = math::rot_ecef_to_ned(
                    state.bindings.launch_lat_rad,
                    state.bindings.launch_lon_rad) * (fix_ecef - origin_ecef);
                state.gps_position_ned_m = gnc::StoredVec3(
                    pos_ned(0), pos_ned(1), pos_ned(2));
                state.gps_velocity_ned_m_s = gnc::StoredVec3(
                    fix.vel_ned_m_s[0], fix.vel_ned_m_s[1], fix.vel_ned_m_s[2]);
                state.last_gps_source_timestamp_us = fix.timestamp_us;
                state.last_gps_timestamp_us = receipt_timestamp_us(imu.t);
            } else if (disposition == SourceSampleDisposition::Invalid ||
                       disposition == SourceSampleDisposition::Regressed) {
                state.gps_source_identity_fault = true;
            }
        }
        state.gps_valid = fix_usable && state.gps_cache_initialized &&
                          !state.gps_source_identity_fault;
    }

    if (state.bindings.baro != nullptr &&
        poll_due(imu.t, state.next_baro_poll_s,
                 state.bindings.baro->nominal_rate_hz())) {
        const hal::BaroSample sample = state.bindings.baro->read();
        const bool sample_usable = sample.status == hal::HalStatus::OK &&
                                   std::isfinite(sample.altitude_m);
        if (sample_usable) {
            const SourceSampleDisposition disposition = classify_source_sample(
                sample.sample_count, sample.timestamp_us,
                state.baro_cache_initialized,
                state.last_baro_source_sample_count,
                state.last_baro_source_timestamp_us);
            if (disposition == SourceSampleDisposition::New) {
                state.baro_cache_initialized = true;
                state.baro_altitude_above_launch_m =
                    sample.altitude_m - state.bindings.launch_alt_m;
                state.last_baro_source_sample_count = sample.sample_count;
                state.last_baro_source_timestamp_us = sample.timestamp_us;
                state.last_baro_timestamp_us = receipt_timestamp_us(imu.t);
            } else if (disposition == SourceSampleDisposition::Invalid ||
                       disposition == SourceSampleDisposition::Regressed) {
                state.baro_source_identity_fault = true;
            }
        }
        state.baro_valid = sample_usable && state.baro_cache_initialized &&
                           !state.baro_source_identity_fault;
    }

    bool new_mag_sample = false;
    if (state.bindings.mag != nullptr &&
        poll_due(imu.t, state.next_mag_poll_s,
                 state.bindings.mag->nominal_rate_hz())) {
        const hal::MagSample sample = state.bindings.mag->read();
        const bool sample_usable = sample.status == hal::HalStatus::OK &&
                                   std::isfinite(sample.field_mgauss[0]) &&
                                   std::isfinite(sample.field_mgauss[1]) &&
                                   std::isfinite(sample.field_mgauss[2]);
        if (sample_usable) {
            const SourceSampleDisposition disposition = classify_source_sample(
                sample.sample_count, sample.timestamp_us,
                state.mag_cache_initialized,
                state.last_mag_source_sample_count,
                state.last_mag_source_timestamp_us);
            if (disposition == SourceSampleDisposition::New) {
                state.mag_cache_initialized = true;
                state.mag_body_nt = gnc::StoredVec3(
                    sample.field_mgauss[0] * kMilliGaussToNanoTesla,
                    sample.field_mgauss[1] * kMilliGaussToNanoTesla,
                    sample.field_mgauss[2] * kMilliGaussToNanoTesla);
                state.last_mag_source_sample_count = sample.sample_count;
                state.last_mag_source_timestamp_us = sample.timestamp_us;
                state.last_mag_timestamp_us = receipt_timestamp_us(imu.t);
                new_mag_sample = true;
            } else if (disposition == SourceSampleDisposition::Invalid ||
                       disposition == SourceSampleDisposition::Regressed) {
                state.mag_source_identity_fault = true;
            }
        }
        state.mag_valid = sample_usable && state.mag_cache_initialized &&
                          !state.mag_source_identity_fault;
    }

    if (state.gps_valid) {
        state.gps_valid = timestamp_fresh(
            imu.t, state.last_gps_timestamp_us,
            state.bindings.gps->nominal_rate_hz());
    }
    if (state.baro_valid) {
        state.baro_valid = timestamp_fresh(
            imu.t, state.last_baro_timestamp_us,
            state.bindings.baro->nominal_rate_hz());
    }
    if (state.mag_valid) {
        state.mag_valid = timestamp_fresh(
            imu.t, state.last_mag_timestamp_us,
            state.bindings.mag->nominal_rate_hz());
    }

    if (!state.alignment_valid && new_mag_sample && state.gps_valid &&
        imu.valid && imu.has_accel && finite3(imu.accel_body) &&
        finite3(imu.angular_velocity)) {
        const Scalar accel_norm = imu.accel_body.norm();
        const Scalar gyro_norm = imu.angular_velocity.norm();
        if (accel_norm >= kAlignmentAccelMinMps2 &&
            accel_norm <= kAlignmentAccelMaxMps2 &&
            gyro_norm <= kAlignmentGyroMaxRadS) {
            state.alignment_accel_sum += imu.accel_body;
            state.alignment_mag_sum_nt += state.mag_body_nt;
            ++state.alignment_sample_count;
            if (state.alignment_sample_count >= kAlignmentSamplesRequired) {
                const Scalar n = static_cast<Scalar>(state.alignment_sample_count);
                const nav::InitialAlignment alignment = nav::magnetic_heading(
                    Vector3(state.alignment_accel_sum / n),
                    Vector3(state.alignment_mag_sum_nt / n),
                    state.bindings.magnetic_declination_rad);
                if (alignment.ok && alignment.heading_observable) {
                    state.aligned_quaternion = gnc::StoredVec4(
                        alignment.quaternion_body_to_ned);
                    state.alignment_timestamp_us = state.last_mag_timestamp_us;
                    state.alignment_valid = true;
                }
            }
        } else {
            state.alignment_accel_sum.setZero();
            state.alignment_mag_sum_nt.setZero();
            state.alignment_sample_count = 0;
        }
    }
}

gnc::FlightNavInput make_flight_nav_input(FlightLoopState& state,
                                          const ImuSample& imu,
                                          int flight_phase) noexcept {
    gnc::FlightNavInput input;
    input.angular_velocity_rad_s = imu.angular_velocity;
    input.accel_body_m_s2 = imu.accel_body;
    input.imu_sample_time_s = imu.t;
    input.imu_valid = imu.valid && imu.has_accel;
    input.gps_position_ned_m = state.gps_position_ned_m;
    input.gps_velocity_ned_m_s = state.gps_velocity_ned_m_s;
    input.gps_sample_time_s = state.gps_source_identity_fault
        ? Scalar{-1}
        : static_cast<Scalar>(state.last_gps_timestamp_us) * Scalar{1e-6};
    input.baro_altitude_above_launch_m = state.baro_altitude_above_launch_m;
    input.baro_sample_time_s = state.baro_source_identity_fault
        ? Scalar{-1}
        : static_cast<Scalar>(state.last_baro_timestamp_us) * Scalar{1e-6};
    input.mag_body_nt = state.mag_body_nt;
    input.mag_sample_time_s = state.mag_source_identity_fault
        ? Scalar{-1}
        : static_cast<Scalar>(state.last_mag_timestamp_us) * Scalar{1e-6};
    input.initial_quaternion_body_to_ned = state.aligned_quaternion;
    input.alignment_sample_time_s =
        static_cast<Scalar>(state.alignment_timestamp_us) * Scalar{1e-6};
    input.alignment_valid = state.alignment_valid;
    input.flight_phase = flight_phase;

    gnc::SimSnapshot mask;
    apply_sensor_phase_mask(mask, state.bindings.sensor_phase_matrix,
                            flight_phase);
    input.gps_valid = (state.gps_valid || state.gps_source_identity_fault) &&
                      mask.gps_available;
    input.baro_valid = (state.baro_valid || state.baro_source_identity_fault) &&
                       mask.baro_available;
    input.mag_valid = (state.mag_valid || state.mag_source_identity_fault) &&
                      mask.mag_available;
    // Pre-flight initialization needs GNSS even when the authored boost row
    // disables in-flight GPS fusion. No measurement is fused until alignment
    // is valid, and the normal mask applies immediately after initialization.
    if (!state.bindings.nav->diagnostics_snapshot().state_valid) {
        input.gps_valid = state.gps_valid || state.gps_source_identity_fault;
        input.mag_valid = state.mag_valid || state.mag_source_identity_fault;
    }
    return input;
}

// ---------------------------------------------------------------------------
// to_voter_sample — convert an `ImuSample` into the voter's
// self-contained POD (`jihad::gnc::ImuSampleVote`). Sprint C follow-up.
// @req SR-HW-IMU-VOTE-001
// ---------------------------------------------------------------------------
gnc::ImuSampleVote to_voter_sample(const ImuSample& imu) noexcept
{
    gnc::ImuSampleVote v;
    v.t              = imu.t;
    v.gyro_body[0]   = imu.angular_velocity(0);
    v.gyro_body[1]   = imu.angular_velocity(1);
    v.gyro_body[2]   = imu.angular_velocity(2);
    v.accel_body[0]  = imu.accel_body(0);
    v.accel_body[1]  = imu.accel_body(1);
    v.accel_body[2]  = imu.accel_body(2);
    v.valid          = imu.valid;
    return v;
}

// ---------------------------------------------------------------------------
// from_voter_output — synthesise an `ImuSample` from the voter's fused
// gyro/accel output. Uses the oldest picked contributor timestamp: every
// coordinate of a median/mean is only as fresh as the oldest sample that may
// have influenced it. A single fresh IMU therefore cannot re-stamp cached
// values from the other picked channels.
// @req SR-HW-IMU-VOTE-001
// ---------------------------------------------------------------------------
ImuSample from_voter_output(const gnc::VoterOutput& vo,
                            const ImuSample& primary,
                            const ImuSample& secondary,
                            const ImuSample& tertiary) noexcept
{
    ImuSample out;
    out.t = std::numeric_limits<Scalar>::infinity();
    const ImuSample* samples[3] = {&primary, &secondary, &tertiary};
    for (std::uint8_t i = 0U; i < 3U; ++i) {
        if ((vo.picked_mask & static_cast<std::uint8_t>(1U << i)) != 0U &&
            samples[i]->valid && std::isfinite(samples[i]->t) &&
            samples[i]->t < out.t) {
            out.t = samples[i]->t;
        }
    }
    out.angular_velocity(0) = vo.gyro[0];
    out.angular_velocity(1) = vo.gyro[1];
    out.angular_velocity(2) = vo.gyro[2];
    out.accel_body(0)     = vo.accel[0];
    out.accel_body(1)     = vo.accel[1];
    out.accel_body(2)     = vo.accel[2];
    out.has_accel         = (vo.num_valid > 0);
    // Valid iff the voter produced a usable fused output.
    out.valid = (vo.num_valid > 0) && std::isfinite(out.t);
    return out;
}

// ---------------------------------------------------------------------------
// to_nav_snapshot — collapse the full `gnc::NavState` into the POD
// `NavStateSnapshot` consumed by the control task.  Drops the Eigen
// `covariance` matrix (heap-backed) + geodetic fields not needed in
// the inner loop.
// ---------------------------------------------------------------------------
NavStateSnapshot to_nav_snapshot(
    const gnc::NavState& nav,
    const gnc::NavigationDiagnostics& diagnostics,
    const dynamics::FlightPhaseStatus& phase_status) noexcept
{
    NavStateSnapshot s;
    s.t              = nav.t;
    s.pos_ned[0]     = nav.pos_ned(0);
    s.pos_ned[1]     = nav.pos_ned(1);
    s.pos_ned[2]     = nav.pos_ned(2);
    s.vel_ned[0]     = nav.vel_ned(0);
    s.vel_ned[1]     = nav.vel_ned(1);
    s.vel_ned[2]     = nav.vel_ned(2);
    s.quat[0]        = nav.quat(0);
    s.quat[1]        = nav.quat(1);
    s.quat[2]        = nav.quat(2);
    s.quat[3]        = nav.quat(3);
    s.omega_body[0]  = nav.omega_body(0);
    s.omega_body[1]  = nav.omega_body(1);
    s.omega_body[2]  = nav.omega_body(2);
    s.accel_body[0]  = nav.accel_body(0);
    s.accel_body[1]  = nav.accel_body(1);
    s.accel_body[2]  = nav.accel_body(2);
    s.has_accel      = nav.has_accel_body;
    s.mass           = nav.mass;
    s.thrust         = nav.thrust;
    s.alt            = nav.alt;
    s.previous_q_dynamic_pa = nav.previous_q_dynamic_pa;
    s.has_previous_q_dynamic_pa = nav.has_previous_q_dynamic_pa;
    s.flight_phase   = nav.flight_phase;
    s.phase_start_time_s = phase_status.phase_start_time_s;
    s.phase_epoch = phase_status.phase_epoch;
    s.phase_transition_reason = phase_status.transition_reason;
    s.burnout_evidence = phase_status.burnout_evidence;
    s.burnout_accel_body_x_m_s2 =
        phase_status.burnout_accel_body_x_m_s2;
    s.burnout_threshold_m_s2 = phase_status.burnout_threshold_m_s2;
    s.nav_health = diagnostics.health;
    s.nav_failure_reason = diagnostics.failure_reason;
    s.nav_reset_count = diagnostics.reset_count;
    s.valid = diagnostics.state_valid &&
              diagnostics.health != gnc::NavigationHealth::Failed;
    return s;
}

// ---------------------------------------------------------------------------
// hydrate_nav_state — inverse of `to_nav_snapshot`.  Builds a thin
// `gnc::NavState` from a snapshot.  The result is enough for guidance +
// autopilot + allocator to compute commands (they only need pos / vel /
// quat / omega / accel / mass / thrust / flight_phase + phase int).
// Covariance is left empty — controllers that rely on it (FDIR-aware
// LQG, e.g.) must source it from elsewhere.
// ---------------------------------------------------------------------------
gnc::NavState from_nav_snapshot(const NavStateSnapshot& s) noexcept
{
    gnc::NavState n;
    n.t              = s.t;
    n.pos_ned        = gnc::StoredVec3(s.pos_ned[0], s.pos_ned[1], s.pos_ned[2]);
    n.vel_ned        = gnc::StoredVec3(s.vel_ned[0], s.vel_ned[1], s.vel_ned[2]);
    n.quat           = gnc::StoredVec4(s.quat[0], s.quat[1], s.quat[2], s.quat[3]);
    n.omega_body     = gnc::StoredVec3(s.omega_body[0], s.omega_body[1], s.omega_body[2]);
    n.accel_body     = gnc::StoredVec3(s.accel_body[0], s.accel_body[1], s.accel_body[2]);
    n.has_accel_body = s.has_accel;
    n.mass           = s.mass;
    n.thrust         = s.thrust;
    n.alt            = s.alt;
    n.previous_q_dynamic_pa = s.previous_q_dynamic_pa;
    n.has_previous_q_dynamic_pa = s.has_previous_q_dynamic_pa;
    n.flight_phase   = s.flight_phase;
    return n;
}

void stamp_dynamic_pressure_history(FlightLoopState& state,
                                    gnc::NavState& nav,
                                    bool state_valid) noexcept {
    nav.previous_q_dynamic_pa =
        state.has_previous_scheduler_q_dynamic_pa
            ? state.previous_scheduler_q_dynamic_pa
            : Scalar{0};
    nav.has_previous_q_dynamic_pa =
        state.has_previous_scheduler_q_dynamic_pa;

    if (!state_valid) {
        state.previous_scheduler_q_dynamic_pa = Scalar{0};
        state.has_previous_scheduler_q_dynamic_pa = false;
        return;
    }
    const Scalar current_q_dynamic_pa =
        gnc::derive_scheduler_air_data(nav).q_dynamic_pa;
    if (std::isfinite(current_q_dynamic_pa) &&
        current_q_dynamic_pa >= Scalar{0}) {
        state.previous_scheduler_q_dynamic_pa = current_q_dynamic_pa;
        state.has_previous_scheduler_q_dynamic_pa = true;
    } else {
        state.previous_scheduler_q_dynamic_pa = Scalar{0};
        state.has_previous_scheduler_q_dynamic_pa = false;
    }
}

GuidanceCmdSnapshot to_guidance_snapshot(
    const gnc::FlightGuidanceFrame& frame,
    const gnc::FlightGuidanceIdentity& identity,
    const NavStateSnapshot& nav_snapshot) noexcept
{
    const gnc::GuidanceCmd& cmd = frame.command;
    GuidanceCmdSnapshot s;
    s.mode = static_cast<int>(cmd.mode);
    s.accel_cmd_raw_ned[0] = cmd.accel_cmd_raw_ned(0);
    s.accel_cmd_raw_ned[1] = cmd.accel_cmd_raw_ned(1);
    s.accel_cmd_raw_ned[2] = cmd.accel_cmd_raw_ned(2);
    s.has_accel_cmd_raw = cmd.has_accel_cmd_raw;
    s.accel_cmd_limited = cmd.accel_cmd_limited;
    s.accel_cmd_ned[0] = cmd.accel_cmd_ned(0);
    s.accel_cmd_ned[1] = cmd.accel_cmd_ned(1);
    s.accel_cmd_ned[2] = cmd.accel_cmd_ned(2);
    s.has_accel_cmd = cmd.has_accel_cmd;
    s.quat_cmd[0] = cmd.quat_cmd(0);
    s.quat_cmd[1] = cmd.quat_cmd(1);
    s.quat_cmd[2] = cmd.quat_cmd(2);
    s.quat_cmd[3] = cmd.quat_cmd(3);
    s.has_quat_cmd = cmd.has_quat_cmd;
    s.omega_cmd[0] = cmd.omega_cmd(0);
    s.omega_cmd[1] = cmd.omega_cmd(1);
    s.omega_cmd[2] = cmd.omega_cmd(2);
    s.has_omega_cmd = cmd.has_omega_cmd;
    s.thrust_cmd = cmd.thrust_cmd;
    s.has_thrust_cmd = cmd.has_thrust_cmd;
    s.los_los_rate[0] = cmd.los_los_rate(0);
    s.los_los_rate[1] = cmd.los_los_rate(1);
    s.los_los_rate[2] = cmd.los_los_rate(2);
    s.has_los_los_rate = cmd.has_los_los_rate;
    s.time_to_go = cmd.time_to_go;
    s.has_time_to_go = cmd.has_time_to_go;
    s.angular_accel_cmd_body[0] = cmd.angular_accel_cmd_body(0);
    s.angular_accel_cmd_body[1] = cmd.angular_accel_cmd_body(1);
    s.angular_accel_cmd_body[2] = cmd.angular_accel_cmd_body(2);
    s.has_angular_accel_cmd = cmd.has_angular_accel_cmd;
    s.angular_accel_cmd_raw_body[0] = cmd.angular_accel_cmd_raw_body(0);
    s.angular_accel_cmd_raw_body[1] = cmd.angular_accel_cmd_raw_body(1);
    s.angular_accel_cmd_raw_body[2] = cmd.angular_accel_cmd_raw_body(2);
    s.has_angular_accel_cmd_raw = cmd.has_angular_accel_cmd_raw;
    s.angular_accel_cmd_limited = cmd.angular_accel_cmd_limited;
    s.fin_cmd_direct[0] = cmd.fin_cmd_direct(0);
    s.fin_cmd_direct[1] = cmd.fin_cmd_direct(1);
    s.fin_cmd_direct[2] = cmd.fin_cmd_direct(2);
    s.fin_cmd_direct[3] = cmd.fin_cmd_direct(3);
    s.has_fin_cmd_direct = cmd.has_fin_cmd_direct;
    s.alt_setpoint_m = cmd.alt_setpoint_m;
    s.has_alt_setpoint = cmd.has_alt_setpoint;
    s.alt_datum_m = cmd.alt_datum_m;
    s.air_alt_msl_offset_m = cmd.air_alt_msl_offset_m;
    s.active_domains = frame.active_domains;
    s.active_composition = frame.active_composition;
    s.preferred_output_domain = frame.preferred_output_domain;
    s.nav_sample_time_s = nav_snapshot.t;
    s.nav_reset_count = nav_snapshot.nav_reset_count;
    s.phase_epoch = identity.phase_epoch;
    s.boot_epoch = identity.boot_epoch;
    s.boot_epoch_valid = identity.boot_epoch_valid;
    s.valid = true;
    return s;
}

gnc::FlightPhaseFrame to_flight_phase_frame(
    const NavStateSnapshot& snapshot) noexcept {
    gnc::FlightPhaseFrame frame;
    frame.phase = static_cast<dynamics::FlightPhase>(snapshot.flight_phase);
    frame.phase_start_time_s = snapshot.phase_start_time_s;
    frame.phase_epoch = snapshot.phase_epoch;
    frame.transition_reason = snapshot.phase_transition_reason;
    frame.burnout_evidence = snapshot.burnout_evidence;
    frame.burnout_accel_body_x_m_s2 =
        snapshot.burnout_accel_body_x_m_s2;
    frame.burnout_threshold_m_s2 = snapshot.burnout_threshold_m_s2;
    frame.valid = snapshot.valid;
    return frame;
}

gnc::FlightInputFrame make_flight_input_frame(
    const gnc::NavState& navigation,
    const NavStateSnapshot& snapshot,
    const std::optional<gnc::TargetState>& target) noexcept {
    gnc::FlightInputFrame frame;
    frame.navigation = &navigation;
    frame.target = &target;
    frame.phase = to_flight_phase_frame(snapshot);
    frame.navigation_sample_time_s = snapshot.t;
    frame.navigation_generation = snapshot.nav_reset_count;
    frame.navigation_generation_valid = true;
    frame.valid = snapshot.valid;
    return frame;
}

gnc::FlightCycleContext make_flight_cycle_context(
    const FlightLoopState& state,
    Scalar monotonic_time_s,
    std::uint64_t cycle_index,
    bool guidance_due,
    bool control_due,
    bool allocation_due) noexcept {
    gnc::FlightCycleContext cycle;
    cycle.monotonic_time_s = monotonic_time_s;
    cycle.cycle_index = cycle_index;
    cycle.boot_epoch = state.bindings.boot_epoch;
    cycle.boot_epoch_valid = state.bindings.boot_epoch_valid;
    cycle.guidance_due = guidance_due;
    cycle.control_due = control_due;
    cycle.allocation_due = allocation_due;
    return cycle;
}

gnc::FlightGuidanceFrame from_guidance_snapshot(
    const GuidanceCmdSnapshot& snapshot) noexcept;

void restore_guidance_output(
    const GuidanceCmdSnapshot& snapshot,
    gnc::FlightOutputFrame& output) noexcept {
    output.guidance = from_guidance_snapshot(snapshot);
    output.guidance_identity.command_time_s = snapshot.nav_sample_time_s;
    output.guidance_identity.navigation_sample_time_s =
        snapshot.nav_sample_time_s;
    output.guidance_identity.navigation_generation = snapshot.nav_reset_count;
    output.guidance_identity.phase_epoch = snapshot.phase_epoch;
    output.guidance_identity.boot_epoch = snapshot.boot_epoch;
    output.guidance_identity.navigation_generation_valid = true;
    output.guidance_identity.boot_epoch_valid = snapshot.boot_epoch_valid;
    output.guidance_identity.valid = snapshot.valid;
}

gnc::FlightGuidanceFrame from_guidance_snapshot(
    const GuidanceCmdSnapshot& s) noexcept
{
    gnc::FlightGuidanceFrame frame;
    gnc::GuidanceCmd& cmd = frame.command;
    cmd.mode = static_cast<gnc::MissionMode>(s.mode);
    cmd.accel_cmd_raw_ned = gnc::StoredVec3(
        s.accel_cmd_raw_ned[0], s.accel_cmd_raw_ned[1],
        s.accel_cmd_raw_ned[2]);
    cmd.has_accel_cmd_raw = s.has_accel_cmd_raw;
    cmd.accel_cmd_limited = s.accel_cmd_limited;
    cmd.accel_cmd_ned = gnc::StoredVec3(
        s.accel_cmd_ned[0], s.accel_cmd_ned[1], s.accel_cmd_ned[2]);
    cmd.has_accel_cmd = s.has_accel_cmd;
    cmd.quat_cmd = gnc::StoredVec4(
        s.quat_cmd[0], s.quat_cmd[1], s.quat_cmd[2], s.quat_cmd[3]);
    cmd.has_quat_cmd = s.has_quat_cmd;
    cmd.omega_cmd = gnc::StoredVec3(
        s.omega_cmd[0], s.omega_cmd[1], s.omega_cmd[2]);
    cmd.has_omega_cmd = s.has_omega_cmd;
    cmd.thrust_cmd = s.thrust_cmd;
    cmd.has_thrust_cmd = s.has_thrust_cmd;
    cmd.los_los_rate = gnc::StoredVec3(
        s.los_los_rate[0], s.los_los_rate[1], s.los_los_rate[2]);
    cmd.has_los_los_rate = s.has_los_los_rate;
    cmd.time_to_go = s.time_to_go;
    cmd.has_time_to_go = s.has_time_to_go;
    cmd.angular_accel_cmd_body = gnc::StoredVec3(
        s.angular_accel_cmd_body[0],
        s.angular_accel_cmd_body[1],
        s.angular_accel_cmd_body[2]);
    cmd.has_angular_accel_cmd = s.has_angular_accel_cmd;
    cmd.angular_accel_cmd_raw_body = gnc::StoredVec3(
        s.angular_accel_cmd_raw_body[0],
        s.angular_accel_cmd_raw_body[1],
        s.angular_accel_cmd_raw_body[2]);
    cmd.has_angular_accel_cmd_raw = s.has_angular_accel_cmd_raw;
    cmd.angular_accel_cmd_limited = s.angular_accel_cmd_limited;
    cmd.fin_cmd_direct = gnc::StoredVec4(
        s.fin_cmd_direct[0], s.fin_cmd_direct[1],
        s.fin_cmd_direct[2], s.fin_cmd_direct[3]);
    cmd.has_fin_cmd_direct = s.has_fin_cmd_direct;
    cmd.alt_setpoint_m = s.alt_setpoint_m;
    cmd.has_alt_setpoint = s.has_alt_setpoint;
    cmd.alt_datum_m = s.alt_datum_m;
    cmd.air_alt_msl_offset_m = s.air_alt_msl_offset_m;
    frame.active_domains = s.active_domains;
    frame.active_composition = s.active_composition;
    frame.preferred_output_domain = s.preferred_output_domain;
    frame.valid = s.valid;
    return frame;
}

// ---------------------------------------------------------------------------
// los_rate_body_to_ned — J-SEEKER-ACTIVATION.
//
// Rotate the seeker's BODY-frame line-of-sight angular rate into NED so
// `ProportionalNavigationGuidance` (which expects `los_rate_meas_ned`)
// consumes it exactly as the host sim does.
//
// The seeker reports azimuth (yaw, about body +z=down) and elevation
// (pitch, about body +y=right) LOS rates. The LOS angular-velocity
// VECTOR in the body frame is `ω_los_body = (0, el_rate, az_rate)`:
//   * +az_rate moves the LOS toward body +y (target tracking right),
//   * +el_rate moves the LOS toward body −z (target tracking up),
//   * the roll component about the LOS itself is unobservable/irrelevant
//     for PN, so the body-x component is 0.
// (Derivation: for a near-boresight LOS ≈ x̂, d(LOS)/dt = ω × x̂ =
//  (0, ω_z, −ω_y); matching d(LOS)_y = az_rate and d(LOS)_z = −el_rate
//  gives ω_y = el_rate, ω_z = az_rate.)
//
// `R(q)` (body→NED) columns are the body axes expressed in NED, computed
// inline (no throw — the throwing quaternion→matrix path is unfit for the
// tick, Rule #26; this mirrors the sim ClosedLoopRunner's inline form).
// `ω_los_ned = R·ω_los_body = col1·el_rate + col2·az_rate` (col0·0).
//
// HIL NOTE: the body-frame az/el sign convention is pinned by the host
// unit test `test_flight_seeker_activation`; the actual hardware seeker's
// reported sign convention is validated against this at the HIL bench
// (Rule #5 ladder rung 3) — see
// `MOCK_DEBT::seeker-los-body-frame-convention-hil`.
gnc::StoredVec3 los_rate_body_to_ned(const Scalar quat[4],
                                     Scalar az_rate_rad_s,
                                     Scalar el_rate_rad_s) noexcept
{
    const Scalar w = quat[0], x = quat[1], y = quat[2], z = quat[3];
    // R(q) body→NED columns (col_i = body axis i expressed in NED).
    const Scalar col1_n = Scalar{2} * (x * y - w * z);
    const Scalar col1_e = Scalar{1} - Scalar{2} * (x * x + z * z);
    const Scalar col1_d = Scalar{2} * (y * z + w * x);
    const Scalar col2_n = Scalar{2} * (x * z + w * y);
    const Scalar col2_e = Scalar{2} * (y * z - w * x);
    const Scalar col2_d = Scalar{1} - Scalar{2} * (x * x + y * y);
    return gnc::StoredVec3(
        col1_n * el_rate_rad_s + col2_n * az_rate_rad_s,
        col1_e * el_rate_rad_s + col2_e * az_rate_rad_s,
        col1_d * el_rate_rad_s + col2_d * az_rate_rad_s);
}

bool seeker_acquisition_allows(const FlightTaskBindings& bindings,
                               const SeekerMeasurement& meas) noexcept
{
    if (bindings.seeker_fov_half_angle_rad > Scalar{0}) {
        if (!std::isfinite(bindings.seeker_fov_half_angle_rad) ||
            !std::isfinite(meas.los_az_rad) ||
            !std::isfinite(meas.los_el_rad)) {
            return false;
        }
        const Scalar az_error =
            meas.los_az_rad - bindings.seeker_boresight_az_rad;
        const Scalar el_error =
            meas.los_el_rad - bindings.seeker_boresight_el_rad;
        const Scalar off_axis_rad = std::hypot(az_error, el_error);
        if (!std::isfinite(off_axis_rad) ||
            off_axis_rad > bindings.seeker_fov_half_angle_rad) {
            return false;
        }
    }
    if (bindings.seeker_max_range_m > Scalar{0}) {
        if (!meas.range_valid ||
            !std::isfinite(meas.range_m) ||
            meas.range_m > bindings.seeker_max_range_m) {
            return false;
        }
    }
    return true;
}

void latch_actuator_fault(FlightLoopState& state,
                          ActuatorFdirState reason) noexcept {
    if (reason == ActuatorFdirState::Healthy) {
        return;
    }
    if (reason == ActuatorFdirState::NeutralWriteFailed) {
        // Loss of the fail-safe command is the highest-severity software
        // actuator state and must never be hidden by an earlier root cause.
        state.actuator_fdir_state.store(reason, std::memory_order_release);
        return;
    }
    ActuatorFdirState expected = ActuatorFdirState::Healthy;
    (void)state.actuator_fdir_state.compare_exchange_strong(
        expected, reason, std::memory_order_acq_rel,
        std::memory_order_acquire);
}

bool dispatch_actuator(FlightLoopState& state,
                       const gnc::ActuatorCmd& command,
                       hal::Timestamp command_timestamp_us,
                       bool neutral_command) noexcept {
    const ActuatorApplyResult result = state.bindings.actuator_sink->apply(
        command, command_timestamp_us);
    state.last_actuator_write_status.store(
        result.status, std::memory_order_relaxed);
    if (result.write_attempted) {
        state.actuator_write_attempts.fetch_add(1, std::memory_order_relaxed);
    }
    if (result.accepted()) {
        state.actuator_commands_accepted.fetch_add(
            1, std::memory_order_relaxed);
        if (neutral_command) {
            state.neutralized_control_ticks.fetch_add(
                1, std::memory_order_relaxed);
        }
        return true;
    }

    state.actuator_command_failures.fetch_add(1, std::memory_order_relaxed);
    if (neutral_command) {
        state.actuator_neutralization_failures.fetch_add(
            1, std::memory_order_relaxed);
        latch_actuator_fault(state, ActuatorFdirState::NeutralWriteFailed);
    } else {
        latch_actuator_fault(state, ActuatorFdirState::CommandWriteFailed);
    }
    return false;
}

bool feedback_values_finite(const hal::ServoFeedback& feedback) noexcept {
    for (std::size_t i = 0; i < feedback.angle_rad.size(); ++i) {
        if (!std::isfinite(feedback.angle_rad[i]) ||
            !std::isfinite(feedback.current_a[i]) ||
            !std::isfinite(feedback.temperature_c[i])) {
            return false;
        }
    }
    return true;
}

void service_actuator_health(FlightLoopState& state,
                             hal::Timestamp now_us) noexcept {
    const ActuatorHealthSnapshot health =
        state.bindings.actuator_sink->poll_health();
    state.actuator_feedback_polls.fetch_add(1, std::memory_order_relaxed);
    const hal::Timestamp previous_feedback_timestamp_us =
        state.last_actuator_feedback_timestamp_us.load(
            std::memory_order_relaxed);
    state.last_actuator_feedback_status.store(
        health.feedback.status, std::memory_order_relaxed);
    state.last_actuator_feedback_timestamp_us.store(
        health.feedback.timestamp_us, std::memory_order_relaxed);

    std::uint8_t reachable_mask = 0U;
    for (std::size_t i = 0; i < health.feedback.reachable.size(); ++i) {
        if (health.feedback.reachable[i]) {
            reachable_mask = static_cast<std::uint8_t>(
                reachable_mask | static_cast<std::uint8_t>(1U << i));
        }
    }
    state.actuator_reachable_mask.store(
        reachable_mask, std::memory_order_relaxed);

    if (!health.ready ||
        (state.config.require_measured_actuator_feedback &&
         health.feedback_kind != hal::ServoFeedbackKind::Measured)) {
        state.actuator_feedback_failures.fetch_add(
            1, std::memory_order_relaxed);
        latch_actuator_fault(state, ActuatorFdirState::FeedbackUnavailable);
        return;
    }

    // An explicit bench opt-out permits hardware with no feedback. It does
    // not turn NOT_SUPPORTED into fake healthy measured feedback.
    if (health.feedback_kind == hal::ServoFeedbackKind::None) {
        return;
    }
    if (health.feedback.status != hal::HalStatus::OK ||
        !feedback_values_finite(health.feedback)) {
        state.actuator_feedback_failures.fetch_add(
            1, std::memory_order_relaxed);
        latch_actuator_fault(state, ActuatorFdirState::FeedbackInvalid);
        return;
    }
    if (health.feedback_kind == hal::ServoFeedbackKind::Measured &&
        state.bindings.sim_source == nullptr) {
        const hal::Timestamp feedback_us = health.feedback.timestamp_us;
        const bool timestamp_missing = feedback_us == 0U;
        const bool timestamp_regressed =
            previous_feedback_timestamp_us != 0U &&
            feedback_us < previous_feedback_timestamp_us;
        const bool timestamp_too_far_ahead =
            now_us != 0U && feedback_us > now_us &&
            feedback_us - now_us >
                state.config.actuator_feedback_clock_lead_tolerance_us;
        const bool timestamp_stale =
            now_us != 0U && now_us > feedback_us &&
            now_us - feedback_us >
                state.config.actuator_feedback_max_age_us;
        if (timestamp_missing || timestamp_regressed ||
            timestamp_too_far_ahead) {
            state.actuator_feedback_failures.fetch_add(
                1, std::memory_order_relaxed);
            latch_actuator_fault(state, ActuatorFdirState::FeedbackInvalid);
            return;
        }
        if (timestamp_stale) {
            state.actuator_feedback_failures.fetch_add(
                1, std::memory_order_relaxed);
            latch_actuator_fault(state, ActuatorFdirState::FeedbackStale);
            return;
        }
    }
    if (reachable_mask != 0x0FU) {
        state.actuator_feedback_failures.fetch_add(
            1, std::memory_order_relaxed);
        latch_actuator_fault(state, ActuatorFdirState::ChannelUnreachable);
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// apply_sensor_phase_mask — J-PIPELINE.E2E.8.2 (Gap #1). Board twin of the
// sim ClosedLoopRunner's per-phase aiding-sensor gate. See flight_tasks.hpp.
// The phase→bucket ranges MIRROR gnc::SensorPhaseMask::row_for_phase EXACTLY
// (Rule #23): boost ≤5 / coast ≤10 / terminal else.
// ---------------------------------------------------------------------------
void apply_sensor_phase_mask(gnc::SimSnapshot&        snap,
                             const SensorPhaseMatrix& matrix,
                             int                      flight_phase) noexcept
{
    // present == 0 ⇒ legacy / pre-8.2 blob ⇒ every aiding update runs
    // (bit-exact with the pre-gate path, Rule #20). The default-constructed
    // SensorPhaseMatrix (all-zero, matching the legacy v2 `reserved[16]`)
    // lands here.
    if (matrix.present == 0) {
        return;
    }
    const SensorPhaseRow& row =
        (flight_phase <= 5)  ? matrix.boost :
        (flight_phase <= 10) ? matrix.coast :
                               matrix.terminal;
    // 1 = ACTIVE, 0 = gated off. The IMU is deliberately NOT gated (it is
    // the strapdown propagation backbone, not an aiding measurement).
    snap.gps_available  = (row.gps  != 0);
    snap.baro_available = (row.baro != 0);
    snap.mag_available  = (row.mag  != 0);
}

// ---------------------------------------------------------------------------
// register_flight_tasks
// ---------------------------------------------------------------------------
std::unique_ptr<FlightLoopState> register_flight_tasks(
    rt::Scheduler&     sch,
    FlightTaskBindings bindings,
    FlightTasksConfig  config)
{
    if (bindings.scheduler_rates.nav_rate_hz != 0u) {
        config.nav_rate_hz = bindings.scheduler_rates.nav_rate_hz;
        config.guidance_rate_hz = bindings.scheduler_rates.guidance_rate_hz;
        config.control_rate_hz = bindings.scheduler_rates.control_rate_hz;
        config.telemetry_rate_hz = bindings.scheduler_rates.telemetry_rate_hz;
        config.health_rate_hz = bindings.scheduler_rates.health_rate_hz;
    }
    // ----- 1. Validation ---------------------------------------------------
    if (bindings.nav            == nullptr ||
        bindings.guidance       == nullptr ||
        bindings.autopilot      == nullptr ||
        bindings.allocator      == nullptr ||
        bindings.imu            == nullptr ||
        bindings.actuator_sink  == nullptr) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] missing required binding "
                     "(nav=%p, guidance=%p, autopilot=%p, allocator=%p, "
                     "imu=%p, sink=%p) — rejected.\n",
                     static_cast<void*>(bindings.nav),
                     static_cast<void*>(bindings.guidance),
                     static_cast<void*>(bindings.autopilot),
                     static_cast<void*>(bindings.allocator),
                     static_cast<void*>(bindings.imu),
                     static_cast<void*>(bindings.actuator_sink));
        return nullptr;
    }

    const bool production_sensor_path = bindings.sim_source == nullptr;
    if (!bindings.actuator_sink->ready()) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] actuator sink is not "
                     "backed by a ready four-channel driver — rejected.\n");
        return nullptr;
    }
    if (production_sensor_path &&
        config.require_measured_actuator_feedback &&
        bindings.actuator_sink->feedback_kind() !=
            hal::ServoFeedbackKind::Measured) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] physical actuator path "
                     "has no measured feedback — rejected.\n");
        return nullptr;
    }

    if (config.require_measured_actuator_feedback &&
        config.actuator_feedback_max_age_us == 0U) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] measured actuator "
                     "feedback max age is zero — rejected.\n");
        return nullptr;
    }
    if (production_sensor_path &&
        (!bindings.nav->supports_flight_input() ||
         bindings.gps == nullptr || bindings.mag == nullptr ||
         bindings.phase_manager == nullptr)) {
        std::fprintf(
            stderr,
            "[jihad.runtime.flight_tasks] unsafe navigation binding "
            "(flight_input=%d, gps=%p, mag=%p, phase_manager=%p) — rejected.\n",
            bindings.nav->supports_flight_input() ? 1 : 0,
            static_cast<void*>(bindings.gps),
            static_cast<void*>(bindings.mag),
            static_cast<void*>(bindings.phase_manager));
        return nullptr;
    }

    if (production_sensor_path && bindings.sensor_phase_matrix.present == 1U) {
        const bool baro_required =
            bindings.sensor_phase_matrix.boost.baro != 0U ||
            bindings.sensor_phase_matrix.coast.baro != 0U ||
            bindings.sensor_phase_matrix.terminal.baro != 0U;
        if (baro_required && bindings.baro == nullptr) {
            std::fprintf(stderr,
                         "[jihad.runtime.flight_tasks] authored barometer "
                         "fusion has no physical driver — rejected.\n");
            return nullptr;
        }
    }

    if (production_sensor_path &&
        (!valid_launch_frame(bindings) ||
         !valid_sensor_rate(bindings.gps->nominal_rate_hz()) ||
         !valid_sensor_rate(bindings.mag->nominal_rate_hz()) ||
         (bindings.baro != nullptr &&
          !valid_sensor_rate(bindings.baro->nominal_rate_hz())))) {
        std::fprintf(
            stderr,
            "[jihad.runtime.flight_tasks] invalid launch frame or physical "
            "sensor rate — rejected.\n");
        return nullptr;
    }

    if (config.nav_rate_hz        == 0 ||
        config.guidance_rate_hz   == 0 ||
        config.control_rate_hz    == 0 ||
        config.telemetry_rate_hz  == 0 ||
        config.health_rate_hz     == 0) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] zero rate in config — rejected.\n");
        return nullptr;
    }

    // ----- 2. Allocate state on the heap (stable address for lambdas) -----
    auto state = std::unique_ptr<FlightLoopState>(new FlightLoopState());
    state->bindings = std::move(bindings);
    state->config = config;
    // A physical actuator must pass one serialized feedback poll before the
    // first control command can be emitted. Capability alone proves only that
    // a feedback implementation exists, not that it is currently healthy.
    state->actuator_health_poll_requested.store(production_sensor_path,
                                                std::memory_order_relaxed);
    gnc::FlightExecutiveConfig executive_config =
        gnc::make_flight_executive_config_from_rates(
            static_cast<Scalar>(config.nav_rate_hz),
            static_cast<Scalar>(config.guidance_rate_hz),
            static_cast<Scalar>(config.control_rate_hz),
            static_cast<Scalar>(config.control_rate_hz));
    // Production preserves the existing Launch-or-later actuator authority;
    // instrumented sim-source tests intentionally retain their explicit phase
    // authority. Guidance may prepare before Launch but is always prohibited in
    // SafeMode/MissionComplete by the shared executive.
    executive_config.enforce_minimum_control_phase = production_sensor_path;
    executive_config.minimum_control_phase = dynamics::FlightPhase::Launch;
    executive_config.control_not_before_s = bindings.control_not_before_s;
    if (!gnc::flight_executive_config_is_valid(executive_config)) {
        std::fprintf(stderr,
                     "[jihad.runtime.flight_tasks] invalid shared flight "
                     "executive configuration — rejected.\n");
        return nullptr;
    }
    state->flight_executive.emplace(
        *state->bindings.guidance, *state->bindings.autopilot,
        *state->bindings.allocator, executive_config);

    // J-SEEKER-ACTIVATION — arm the seeker from t=0 when the uncage guard
    // is Immediate (LOBL, the default ⇒ legacy always-armed, bit-exact
    // Rule #20). A conditional guard (LOAL) leaves it caged until the
    // control task latches it via `gnc::evaluate_guard`. Only meaningful
    // when a seeker is bound; harmless otherwise.
    state->seeker_armed.store(
        state->bindings.seeker_activation_guard ==
            static_cast<int>(gnc::GuidanceGuard::Immediate),
        std::memory_order_relaxed);

    FlightLoopState* s = state.get();   // captured by lambdas

    // ----- 3. NAV task — 1 kHz HARD_RT ------------------------------------
    {
        rt::Task t;
        t.name        = "nav_step";
        t.rate_hz     = config.nav_rate_hz;
        t.deadline_us = config.nav_deadline_us;
        t.prio        = rt::Priority::HARD_RT;
        t.step = [s]() noexcept {
            // Sprint C follow-up — triple-IMU voter path.
            // @req SR-HW-IMU-VOTE-001
            //
            // When all four bindings (`imu` + `imu_b` + `imu_c` +
            // `voter`) are wired up, fetch samples from all three
            // IMUs, feed them to the voter, and synthesise a fused
            // `ImuSample` that the rest of the nav pipeline consumes
            // transparently. If the voter falls to zero valid IMUs
            // the fused sample carries `valid=false` — the existing
            // `imu.valid` gate then classifies this tick as starved,
            // exactly like a single-IMU failure.
            const bool triple_imu_armed =
                s->bindings.voter    != nullptr &&
                s->bindings.imu_b    != nullptr &&
                s->bindings.imu_c    != nullptr;

            ImuSample imu = s->bindings.imu->latest();
            if (triple_imu_armed) {
                const ImuSample sb = s->bindings.imu_b->latest();
                const ImuSample sc = s->bindings.imu_c->latest();
                // Evaluate staleness in the newest available acquisition
                // epoch. Using only the primary's timestamp would freeze the
                // voter's clock when that channel is cached and could mark
                // genuinely fresh secondary/tertiary samples as "future".
                Scalar voter_now_s = imu.t;
                if (std::isfinite(sb.t) &&
                    (!std::isfinite(voter_now_s) || sb.t > voter_now_s)) {
                    voter_now_s = sb.t;
                }
                if (std::isfinite(sc.t) &&
                    (!std::isfinite(voter_now_s) || sc.t > voter_now_s)) {
                    voter_now_s = sc.t;
                }
                const gnc::VoterOutput vo = s->bindings.voter->update(
                    voter_now_s, to_voter_sample(imu), to_voter_sample(sb),
                    to_voter_sample(sc));
                imu = from_voter_output(vo, imu, sb, sc);
            }

            // A source may legally return its most recent sample while the
            // next conversion is pending. Hold the prior navigation output
            // for that bounded interval; never propagate the same physical
            // IMU acquisition twice. HalImuSource changes valid to false once
            // the three-period freshness budget is exhausted, which then
            // enters the normal latched InvalidImu failure path below.
            if (imu.valid && s->imu_sample_initialized &&
                imu.t == s->last_imu_sample_time_s) {
                s->nav_starved.fetch_add(1, std::memory_order_relaxed);
                s->nav_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            if (imu.valid &&
                (!std::isfinite(imu.t) ||
                 (s->imu_sample_initialized &&
                  imu.t < s->last_imu_sample_time_s))) {
                imu.valid = false;
            }
            if (imu.valid) {
                s->last_imu_sample_time_s = imu.t;
                s->imu_sample_initialized = true;
            }

            // Sprint A.6.2 — when a richer ``sim_source`` is bound, the
            // nav backend gets a fully-populated SimSnapshot
            // (position/velocity/quaternion truth + IMU + GPS-as-truth).
            // This is what stateful estimators (EKF15Navigation, UKF15,
            // EKF22) need to bootstrap on the first tick + run the
            // GPS/baro fusion path on subsequent ticks. When the binding
            // is absent we fall back to the Sprint A.6 IMU-only adapter
            // — which is enough for TruthNavigation passthrough.
            // @req SR-RT-EKF-ON-SCHED-001
            if (s->bindings.sim_source != nullptr) {
                gnc::SimSnapshot snap = s->bindings.sim_source->latest();
                // Nav backends expect a monotonic ``t``. The richer
                // source typically carries its own clock; if it has
                // never produced anything yet (e.g. test fixture not
                // started) the imu source is still consulted to derive
                // a wall-clock ``t``.
                if (!imu.valid) {
                    s->nav_starved.fetch_add(1, std::memory_order_relaxed);
                    s->previous_scheduler_q_dynamic_pa = Scalar{0};
                    s->has_previous_scheduler_q_dynamic_pa = false;
                    s->nav_snapshot.store(NavStateSnapshot{});
                    s->nav_ticks.fetch_add(1, std::memory_order_relaxed);
                    return;
                }
                // J-PIPELINE.E2E.8.2 (Gap #1) — gate aiding sensors per
                // flight phase before the estimator fuses them (board twin
                // of the sim ClosedLoopRunner mask). No-op when the operator
                // authored no matrix (present==0 ⇒ Rule #20 bit-exact).
                apply_sensor_phase_mask(snap, s->bindings.sensor_phase_matrix,
                                        s->nav_last_flight_phase);
                gnc::NavState nav_state = s->bindings.nav->update(imu.t, snap);
                // The sim-source branch is an explicit design/test adapter:
                // preserve its phase across NavigationBackend::update().
                // Estimator backends legitimately reconstruct kinematics and
                // health, but several do not copy SimSnapshot::flight_phase
                // into NavState. Dropping it here makes guidance/control see
                // Pad forever and silently neutralizes an otherwise runnable
                // replay. The production sensor branch below remains wholly
                // phase-manager-owned and never reads this simulation field.
                nav_state.t = imu.t;
                nav_state.flight_phase = snap.flight_phase;
                const gnc::NavigationDiagnostics diagnostics =
                    s->bindings.nav->diagnostics_snapshot();
                dynamics::FlightPhaseStatus phase_status;
                phase_status.phase = static_cast<dynamics::FlightPhase>(
                    nav_state.flight_phase);
                s->nav_last_flight_phase = nav_state.flight_phase;
                stamp_dynamic_pressure_history(
                    *s, nav_state,
                    diagnostics.state_valid &&
                        diagnostics.health != gnc::NavigationHealth::Failed);
                s->nav_snapshot.store(
                    to_nav_snapshot(nav_state, diagnostics, phase_status));
                s->nav_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            // Production sensor-only path. The board cannot construct a
            // SimSnapshot and cannot call update(): doing so would overload
            // absent sensor fields with zero/default "truth". Read explicit
            // physical sensors, align, then call update_flight().
            if (!imu.valid) {
                s->nav_starved.fetch_add(1, std::memory_order_relaxed);
            }
            refresh_aiding_sensors(*s, imu);
            const dynamics::FlightPhaseStatus phase_status_before =
                s->bindings.phase_manager->status();
            const int phase_before =
                static_cast<int>(phase_status_before.phase);
            const gnc::FlightNavInput input = make_flight_nav_input(
                *s, imu, phase_before);
            gnc::NavState nav_state = s->bindings.nav->update_flight(imu.t, input);
            gnc::NavigationDiagnostics diagnostics =
                s->bindings.nav->diagnostics_snapshot();

            // Sample the phase once for the whole transaction. Even a failed
            // backend must retain the causal IMU time and sampled phase;
            // diagnostics, not a zero-valued NavState, carry invalidity.
            nav_state.t = imu.t;
            nav_state.flight_phase = phase_before;

            if (diagnostics.state_valid) {
                Vector6 state6;
                state6 << nav_state.pos_ned(0), nav_state.pos_ned(1),
                    nav_state.pos_ned(2), nav_state.vel_ned(0),
                    nav_state.vel_ned(1), nav_state.vel_ned(2);
                Scalar range_to_target_m =
                    std::numeric_limits<Scalar>::infinity();
                if (s->bindings.target.has_value() &&
                    s->bindings.target->has_pos_ned_launch) {
                    const gnc::TargetState target = gnc::target_state_at(
                        *s->bindings.target, nav_state.t);
                    range_to_target_m =
                        (Vector3(target.pos_ned_launch) -
                         Vector3(nav_state.pos_ned)).norm();
                }
                const Scalar altitude_msl_m =
                    nav_state.alt + s->bindings.launch_alt_m;
                const Scalar density_kg_m3 =
                    dynamics::us_std_1976_density_kg_m3(altitude_msl_m);
                (void)s->bindings.phase_manager->update(
                    nav_state.t, state6, /*thrust unavailable on board=*/0.0,
                    Vector3(imu.accel_body), density_kg_m3, nav_state.alt,
                    nav_state.vel_ned(2), range_to_target_m);
            } else if (diagnostics.health == gnc::NavigationHealth::Failed) {
                s->nav_failed_ticks.fetch_add(1, std::memory_order_relaxed);
                (void)s->bindings.phase_manager->enter_safe_mode(
                    nav_state.t,
                    dynamics::FlightPhaseTransitionReason::NavigationFailure);
            }
            // A manager transition becomes visible on the next nav tick.
            // Navigation, the sensor matrix, the published sample, and
            // guidance therefore consume one phase for this timestamp.
            s->nav_last_flight_phase = nav_state.flight_phase;

            stamp_dynamic_pressure_history(
                *s, nav_state,
                diagnostics.state_valid &&
                    diagnostics.health != gnc::NavigationHealth::Failed);
            s->nav_snapshot.store(to_nav_snapshot(
                nav_state, diagnostics, phase_status_before));
            s->nav_ticks.fetch_add(1, std::memory_order_relaxed);
        };
        if (!sch.add_task(std::move(t))) return nullptr;
    }

    // ----- 4. GUIDANCE task — 100 Hz HARD_RT ------------------------------
    {
        rt::Task t;
        t.name        = "guidance_step";
        t.rate_hz     = config.guidance_rate_hz;
        t.deadline_us = config.guidance_deadline_us;
        t.prio        = rt::Priority::HARD_RT;
        t.step = [s]() noexcept {
            NavStateSnapshot snap;
            if (!s->nav_snapshot.load(snap) || !snap.valid ||
                snap.flight_phase ==
                    static_cast<int>(dynamics::FlightPhase::SafeMode)) {
                // `guidance_step` is the sole writer of this seqlock. Clear
                // the held command whenever it observes invalid navigation;
                // control independently rejects epoch mismatch in case a
                // complete fail/reset/recovery occurs between guidance ticks.
                s->guidance_snapshot.store(GuidanceCmdSnapshot{});
                s->guidance_starved.fetch_add(1, std::memory_order_relaxed);
                s->guidance_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            gnc::NavState nav = from_nav_snapshot(snap);

            // J-SEEKER-ACTIVATION — terminal-phase seeker feed (the
            // on-board twin of the sim ClosedLoopRunner's seeker block).
            // This lives in guidance_step because the measured LOS rate is
            // guidance input, not control input; control consumes the held
            // GuidanceCmdSnapshot at its own cadence.
            if (s->bindings.seeker != nullptr) {
                const SeekerMeasurement meas = s->bindings.seeker->latest();
                if (!s->seeker_t_ignition_valid.load(std::memory_order_relaxed) &&
                    nav.flight_phase >= 3) {
                    s->seeker_t_ignition.store(nav.t, std::memory_order_relaxed);
                    s->seeker_t_ignition_valid.store(true, std::memory_order_relaxed);
                }
                bool armed = s->seeker_armed.load(std::memory_order_relaxed);
                if (!armed) {
                    std::optional<Scalar> range_to_target;
                    if (meas.valid && meas.range_valid) {
                        range_to_target = meas.range_m;
                    }
                    std::optional<Scalar> t_ign;
                    if (s->seeker_t_ignition_valid.load(std::memory_order_relaxed)) {
                        t_ign = s->seeker_t_ignition.load(std::memory_order_relaxed);
                    }
                    armed = gnc::evaluate_guard(
                        static_cast<gnc::GuidanceGuard>(
                            s->bindings.seeker_activation_guard),
                        s->bindings.seeker_activation_guard_value,
                        nav, nav.flight_phase,
                        gnc::GuardContext{t_ign, range_to_target});
                    if (armed) {
                        s->seeker_armed.store(true, std::memory_order_relaxed);
                    }
                }
                if (armed && meas.valid && meas.lock &&
                    seeker_acquisition_allows(s->bindings, meas)) {
                    nav.los_rate_meas_ned = los_rate_body_to_ned(
                        snap.quat, meas.los_az_rate_rad_s, meas.los_el_rate_rad_s);
                    nav.has_los_rate_meas = true;
                    nav.seeker_gated      = false;
                    s->seeker_los_feeds.fetch_add(1, std::memory_order_relaxed);
                } else {
                    nav.has_los_rate_meas = false;
                    nav.seeker_gated      = true;
                }
            }

            gnc::FlightOutputFrame output;
            const gnc::FlightInputFrame input = make_flight_input_frame(
                nav, snap, s->bindings.target);
            const gnc::FlightCycleContext cycle = make_flight_cycle_context(
                *s, snap.t,
                s->guidance_ticks.load(std::memory_order_relaxed),
                /*guidance_due=*/true,
                /*control_due=*/false,
                /*allocation_due=*/false);
            const gnc::FlightExecutiveExecution execution =
                s->flight_executive->execute(input, cycle, output);
            if (!execution.ok() || !execution.guidance_executed) {
                s->guidance_snapshot.store(GuidanceCmdSnapshot{});
                s->pipeline_rejections.fetch_add(
                    1, std::memory_order_relaxed);
                s->guidance_starved.fetch_add(1, std::memory_order_relaxed);
                s->guidance_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            s->guidance_snapshot.store(
                to_guidance_snapshot(
                    output.guidance, output.guidance_identity, snap));
            s->guidance_ticks.fetch_add(1, std::memory_order_relaxed);
        };
        if (!sch.add_task(std::move(t))) return nullptr;
    }

    // ----- 5. CONTROL task — 250 Hz HARD_RT -------------------------------
    {
        rt::Task t;
        t.name        = "control_step";
        t.rate_hz     = config.control_rate_hz;
        t.deadline_us = config.control_deadline_us;
        t.prio        = rt::Priority::HARD_RT;
        t.step = [s]() noexcept {
            NavStateSnapshot snap;
            const bool snapshot_usable =
                s->nav_snapshot.load(snap) && snap.valid &&
                snap.flight_phase !=
                    static_cast<int>(dynamics::FlightPhase::SafeMode);
            const hal::Timestamp command_timestamp_us =
                snapshot_usable ? receipt_timestamp_us(snap.t) : 0U;

            // health_step owns the cadence; control_step owns all IServo
            // access. This bounded hand-off prevents feedback reads from
            // racing command writes across HARD_RT/SOFT_RT scheduler threads.
            if (s->actuator_health_poll_requested.exchange(
                    false, std::memory_order_acq_rel)) {
                service_actuator_health(*s, command_timestamp_us);
            }

            // Actuator faults are latched until reboot/explicit re-arm. Once
            // faulted, normal control authority cannot resume; every control
            // tick makes one bounded neutral attempt and reports its result.
            if (s->actuator_fdir_state.load(std::memory_order_acquire) !=
                ActuatorFdirState::Healthy) {
                (void)dispatch_actuator(
                    *s, gnc::ActuatorCmd{}, command_timestamp_us,
                    /*neutral_command=*/true);
                s->control_starved.fetch_add(1, std::memory_order_relaxed);
                s->control_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            if (!snapshot_usable) {
                // Explicit neutral command: holding the prior actuator value
                // after navigation loss is not fail-safe.
                (void)dispatch_actuator(
                    *s, gnc::ActuatorCmd{}, command_timestamp_us,
                    /*neutral_command=*/true);
                s->control_starved.fetch_add(1, std::memory_order_relaxed);
                s->control_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            gnc::NavState nav = from_nav_snapshot(snap);

            GuidanceCmdSnapshot gcmd_snap;
            if (!s->guidance_snapshot.load(gcmd_snap) || !gcmd_snap.valid) {
                (void)dispatch_actuator(
                    *s, gnc::ActuatorCmd{}, command_timestamp_us,
                    /*neutral_command=*/true);
                s->control_starved.fetch_add(1, std::memory_order_relaxed);
                s->control_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            gnc::FlightOutputFrame output;
            restore_guidance_output(gcmd_snap, output);
            gnc::FlightControlAugmentation augmentation;
            if (s->bindings.autothrottle != nullptr) {
                const gnc::SchedulerAirData air =
                    gnc::derive_scheduler_air_data_at_boundary(
                        nav,
                        gnc::DynamicPressureSampleBoundary::
                            CurrentSchedulerTick);
                const Scalar mach_now = air.mach;
                const Scalar dt_s = Scalar{1.0} /
                    static_cast<Scalar>(s->config.control_rate_hz);
                const Scalar throttle =
                    s->bindings.autothrottle->compute(mach_now, dt_s);
                if (std::isfinite(throttle)) {
                    augmentation.thrust_cmd = throttle;
                    augmentation.has_thrust_cmd = true;
                    s->autothrottle_last_command.store(
                        throttle, std::memory_order_relaxed);
                    s->autothrottle_ticks.fetch_add(
                        1, std::memory_order_relaxed);
                }
            }
            const gnc::FlightInputFrame input = make_flight_input_frame(
                nav, snap, s->bindings.target);
            const gnc::FlightCycleContext cycle = make_flight_cycle_context(
                *s, snap.t,
                s->control_ticks.load(std::memory_order_relaxed),
                /*guidance_due=*/false,
                /*control_due=*/true,
                /*allocation_due=*/true);
            const gnc::FlightExecutiveExecution execution =
                s->flight_executive->execute(
                    input, cycle, output, augmentation);
            if (!execution.ok()) {
                if (execution.status ==
                        gnc::FlightExecutiveStatus::NavigationGenerationMismatch ||
                    execution.status ==
                        gnc::FlightExecutiveStatus::StaleGuidance ||
                    execution.status ==
                        gnc::FlightExecutiveStatus::GuidancePhaseMismatch) {
                    s->stale_guidance_rejections.fetch_add(
                        1, std::memory_order_relaxed);
                }
                (void)dispatch_actuator(
                    *s, gnc::ActuatorCmd{}, command_timestamp_us,
                    /*neutral_command=*/true);
                s->pipeline_rejections.fetch_add(
                    1, std::memory_order_relaxed);
                s->control_starved.fetch_add(1, std::memory_order_relaxed);
                s->control_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            if (!output.actuator.neutralized) {
                s->control_computed_cmd.store(
                    true, std::memory_order_release);
            }
            const bool accepted = dispatch_actuator(
                *s, output.actuator.command, command_timestamp_us,
                output.actuator.neutralized);
            if (accepted && !output.actuator.neutralized) {
                s->control_produced_cmd.store(
                    true, std::memory_order_release);
            } else if (!accepted && !output.actuator.neutralized) {
                // Do not wait for the next scheduler tick to remove a stale
                // surface command. One immediate bounded neutral attempt is
                // made after the failed primary write; failure is elevated to
                // NeutralWriteFailed by dispatch_actuator().
                (void)dispatch_actuator(
                    *s, gnc::ActuatorCmd{}, command_timestamp_us,
                    /*neutral_command=*/true);
                s->control_starved.fetch_add(1, std::memory_order_relaxed);
            }
            s->control_ticks.fetch_add(1, std::memory_order_relaxed);
        };
        if (!sch.add_task(std::move(t))) return nullptr;
    }


    // ----- 6. TELEMETRY task — 50 Hz SOFT_RT ------------------------------
    {
        rt::Task t;
        t.name        = "telemetry_step";
        t.rate_hz     = config.telemetry_rate_hz;
        t.deadline_us = config.telemetry_deadline_us;
        t.prio        = rt::Priority::SOFT_RT;
        t.step = [s]() noexcept {
            NavStateSnapshot snap;
            if (!s->nav_snapshot.load(snap)) {
                s->telemetry_snapshot_failures.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            uint64_t sample_time_us = 0;
            if (!nav_sample_time_us(snap.t, sample_time_us)) {
                s->telemetry_snapshot_failures.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            const bool diagnostic_changed =
                !s->has_last_telemetry_diagnostic ||
                snap.nav_health != s->last_telemetry_nav_health ||
                snap.nav_failure_reason !=
                    s->last_telemetry_nav_failure_reason ||
                snap.nav_reset_count != s->last_telemetry_nav_reset_count ||
                snap.flight_phase != s->last_telemetry_flight_phase ||
                snap.phase_epoch != s->last_telemetry_phase_epoch ||
                snap.phase_transition_reason !=
                    s->last_telemetry_phase_transition_reason ||
                snap.burnout_evidence !=
                    s->last_telemetry_burnout_evidence ||
                snap.valid != s->last_telemetry_state_valid;
            const bool timestamp_regressed =
                s->has_last_telemetry_sample_time &&
                sample_time_us < s->last_telemetry_sample_time_us;
            const bool unchanged_equal_timestamp =
                s->has_last_telemetry_sample_time &&
                sample_time_us == s->last_telemetry_sample_time_us &&
                !diagnostic_changed;
            if (timestamp_regressed || unchanged_equal_timestamp) {
                s->telemetry_duplicate_sample_ticks.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            if (s->bindings.telemetry_writer == nullptr) {
                s->telemetry_unavailable_ticks.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            protocols::bridge::v1::NavStateFrame frame;
            frame.sample_time_us = sample_time_us;
            frame.pos_n_m = snap.pos_ned[0];
            frame.pos_e_m = snap.pos_ned[1];
            frame.pos_d_m = snap.pos_ned[2];
            frame.vel_n_mps = snap.vel_ned[0];
            frame.vel_e_mps = snap.vel_ned[1];
            frame.vel_d_mps = snap.vel_ned[2];
            frame.q_w = snap.quat[0];
            frame.q_x = snap.quat[1];
            frame.q_y = snap.quat[2];
            frame.q_z = snap.quat[3];
            frame.nav_health = static_cast<uint8_t>(snap.nav_health);
            frame.failure_reason =
                static_cast<uint8_t>(snap.nav_failure_reason);
            frame.state_valid = snap.valid;
            frame.flight_phase = flight_phase_wire_code(snap.flight_phase);
            frame.reset_count = snap.nav_reset_count;
            frame.nav_failed_ticks = s->nav_failed_ticks.load(
                std::memory_order_relaxed);
            if (!nav_sample_time_us(
                    snap.phase_start_time_s, frame.phase_start_time_us)) {
                s->telemetry_snapshot_failures.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            frame.phase_epoch = snap.phase_epoch;
            frame.phase_transition_reason = static_cast<std::uint8_t>(
                snap.phase_transition_reason);
            frame.burnout_evidence = static_cast<std::uint8_t>(
                snap.burnout_evidence);
            frame.burnout_accel_body_x_m_s2 =
                snap.burnout_accel_body_x_m_s2;
            frame.burnout_threshold_m_s2 = snap.burnout_threshold_m_s2;

            std::array<uint8_t, protocols::bridge::v1::kNavStateBytes> wire {};
            if (!protocols::bridge::v1::encode(
                    frame, wire.data(), wire.size())) {
                s->telemetry_send_failures.fetch_add(
                    1, std::memory_order_relaxed);
                s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
                return;
            }

            if (s->bindings.telemetry_writer(
                    wire.data(), wire.size(),
                    s->bindings.telemetry_writer_user)) {
                s->last_telemetry_sample_time_us = sample_time_us;
                s->has_last_telemetry_sample_time = true;
                s->last_telemetry_nav_health = snap.nav_health;
                s->last_telemetry_nav_failure_reason =
                    snap.nav_failure_reason;
                s->last_telemetry_nav_reset_count = snap.nav_reset_count;
                s->last_telemetry_flight_phase = snap.flight_phase;
                s->last_telemetry_phase_epoch = snap.phase_epoch;
                s->last_telemetry_phase_transition_reason =
                    snap.phase_transition_reason;
                s->last_telemetry_burnout_evidence =
                    snap.burnout_evidence;
                s->last_telemetry_state_valid = snap.valid;
                s->has_last_telemetry_diagnostic = true;
                s->telemetry_frames_sent.fetch_add(
                    1, std::memory_order_relaxed);
            } else {
                s->telemetry_send_failures.fetch_add(
                    1, std::memory_order_relaxed);
            }
            s->telemetry_ticks.fetch_add(1, std::memory_order_relaxed);
        };
        if (!sch.add_task(std::move(t))) return nullptr;
    }

    // ----- 7. HEALTH task — 10 Hz SOFT_RT ---------------------------------
    {
        rt::Task t;
        t.name        = "health_step";
        t.rate_hz     = config.health_rate_hz;
        t.deadline_us = config.health_deadline_us;
        t.prio        = rt::Priority::SOFT_RT;
        t.step = [s]() noexcept {
            s->actuator_health_poll_requested.store(
                true, std::memory_order_release);
            if (s->bindings.health_hook != nullptr) {
                s->bindings.health_hook();
            }
            s->health_ticks.fetch_add(1, std::memory_order_relaxed);
        };
        if (!sch.add_task(std::move(t))) return nullptr;
    }

    return state;
}

}  // namespace jihad::runtime
