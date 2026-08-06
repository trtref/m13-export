// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-FPH-BOARD-BURNOUT-001 SR-FLIGHT-PACKAGE-002
// @req Rule #96 Rule #120
//
// Internal GNC configuration produced from a verified FlightGncPackage. This
// is not a wire format, partition image, design draft, operational mission, or
// compatibility representation.

#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <type_traits>

namespace jihad::runtime {

inline constexpr double kFlightRuntimeUnset =
    std::numeric_limits<double>::quiet_NaN();

struct SensorPhaseRow {
    std::uint8_t gps = 0u;
    std::uint8_t baro = 0u;
    std::uint8_t mag = 0u;
    std::uint8_t _pad = 0u;
};

struct SensorPhaseMatrix {
    // Set to 1 only after the package adapter receives every required row.
    std::uint8_t present = 0u;
    std::uint8_t _pad[3] = {};
    SensorPhaseRow boost{};
    SensorPhaseRow coast{};
    SensorPhaseRow terminal{};
};

struct FlightPidGains {
    double kp_pitch = kFlightRuntimeUnset;
    double ki_pitch = kFlightRuntimeUnset;
    double kd_pitch = kFlightRuntimeUnset;
    double kp_yaw = kFlightRuntimeUnset;
    double ki_yaw = kFlightRuntimeUnset;
    double kd_yaw = kFlightRuntimeUnset;
    double kp_roll = kFlightRuntimeUnset;
    double ki_roll = kFlightRuntimeUnset;
    double kd_roll = kFlightRuntimeUnset;
};

struct FlightGuidanceOverrides {
    double pn_gain = kFlightRuntimeUnset;
    double accel_cmd_max = kFlightRuntimeUnset;
    double los_rate_filter_cutoff_hz = kFlightRuntimeUnset;
};

struct FlightTaskRates {
    std::uint32_t nav_rate_hz = 0u;
    std::uint32_t guidance_rate_hz = 0u;
    std::uint32_t control_rate_hz = 0u;
    std::uint32_t telemetry_rate_hz = 0u;
    std::uint32_t health_rate_hz = 0u;
};

struct FlightAllocatorOverrides {
    double blender_q_low_pa = kFlightRuntimeUnset;
    double blender_q_high_pa = kFlightRuntimeUnset;
    double fin_q_dyn_floor_pa = kFlightRuntimeUnset;
    double tvc_l_arm_m = kFlightRuntimeUnset;
    double tvc_gimbal_max_rad = kFlightRuntimeUnset;
    double tvc_thrust_floor_n = kFlightRuntimeUnset;
    double rcs_moment_per_thruster_nm = kFlightRuntimeUnset;
    double rcs_deadband_nm = kFlightRuntimeUnset;
    double fin_delta_trim_rad[4] = {
        kFlightRuntimeUnset, kFlightRuntimeUnset,
        kFlightRuntimeUnset, kFlightRuntimeUnset};
    double fin_delta_scale[4] = {
        kFlightRuntimeUnset, kFlightRuntimeUnset,
        kFlightRuntimeUnset, kFlightRuntimeUnset};
};

struct FlightActuatorOverrides {
    double fin_servo_delta_max_rad = kFlightRuntimeUnset;
    double fin_servo_delta_min_rad = kFlightRuntimeUnset;
    double fin_servo_rate_max_rad_s = kFlightRuntimeUnset;
};

inline constexpr std::size_t kMaxFlightRuntimeParameters = 192u;

struct FlightRuntimeParameterSlot {
    char path[128] = {};
    char unit[32] = {};
    double value = kFlightRuntimeUnset;
};

struct FlightRuntimeParameterBank {
    std::size_t count = 0u;
    FlightRuntimeParameterSlot slots[kMaxFlightRuntimeParameters] = {};
};

struct FlightRuntimeConfig {
    FlightPidGains pid{};
    FlightGuidanceOverrides guidance{};
    FlightTaskRates scheduler_rates{};
    SensorPhaseMatrix sensor_phase_matrix{};
    FlightAllocatorOverrides allocator{};
    FlightActuatorOverrides actuators{};
    double control_start_delay_s = kFlightRuntimeUnset;
    double gain_schedule_enabled = kFlightRuntimeUnset;
    FlightRuntimeParameterBank parameter_bank{};
};

static_assert(std::is_trivially_copyable_v<FlightRuntimeConfig>);
static_assert(std::is_standard_layout_v<FlightRuntimeConfig>);

}  // namespace jihad::runtime
