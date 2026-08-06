// SPDX-License-Identifier: Apache-2.0
// @req SR-LOG-001 SR-CTRL-007 SR-VER-010
// CATEGORY: flight_essential

//
// jihad/io/flight_log_writer.hpp — Unified 101-column flight-log schema.
//
// Single source of truth for the row format consumed by:
//   * Stage 4.5 (post-flight review CSV download)
//   * Stage 5  (Verify suite — differential parity)
//   * Stage 7  (Validate suite — HIL log compare)
//   * GcsCompareView (statistical diff)
//   * BA Golden manifest generator
//
// Layout philosophy
// -----------------
// 101 fixed columns, append-only — never re-order, never repurpose. Future
// fields go into columns 102+ behind a feature flag so existing comparators
// keep working. Columns are grouped by subsystem (kinematics → atmosphere →
// aero → propulsion → actuators → control → estimation → real-time → energy
// → mass) so a CSV viewer renders related fields side-by-side.
//
// All values are float64 except booleans (written as 0/1). Time is monotonic
// and starts at 0.0 (the launch frame).
//
// Saturation telemetry (cols 46..55) maps directly to ``SimSnapshot`` fields
// added in Phase 10 J-10.4.

#pragma once

#include <array>
#include <cstdint>
#include <fstream>
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/simulator.hpp"

namespace jihad::io {

// ---------------------------------------------------------------------------
// Column count + names — guaranteed stable across versions.
// ---------------------------------------------------------------------------

constexpr int kFlightLogColumnCount = 101;

// Symbolic IDs for hand-rolled column lookups (avoid magic numbers).
enum FlightLogColumn : int {
    // Time + state (1..16)
    Col_t = 0,
    Col_pos_ned_x, Col_pos_ned_y, Col_pos_ned_z,
    Col_vel_ned_x, Col_vel_ned_y, Col_vel_ned_z,
    Col_quat_w, Col_quat_x, Col_quat_y, Col_quat_z,
    Col_omega_x, Col_omega_y, Col_omega_z,
    Col_mass, Col_propellant_remaining,

    // Atmosphere + aero (17..28)
    Col_altitude, Col_mach, Col_dynamic_pressure,
    Col_density, Col_temperature, Col_speed_of_sound, Col_pressure,
    Col_alpha, Col_beta,
    Col_CA, Col_CN, Col_CM,

    // Forces + moments + propulsion (29..37)
    Col_force_body_x, Col_force_body_y, Col_force_body_z,
    Col_moment_body_x, Col_moment_body_y, Col_moment_body_z,
    Col_thrust, Col_mass_flow, Col_motor_on,

    // Actuators + saturation (38..55)
    Col_fin_cmd_0, Col_fin_cmd_1, Col_fin_cmd_2, Col_fin_cmd_3,
    Col_fin_actual_0, Col_fin_actual_1, Col_fin_actual_2, Col_fin_actual_3,
    Col_fin_pos_sat_0, Col_fin_pos_sat_1, Col_fin_pos_sat_2, Col_fin_pos_sat_3,
    Col_fin_rate_sat_0, Col_fin_rate_sat_1, Col_fin_rate_sat_2, Col_fin_rate_sat_3,
    Col_any_saturated, Col_motor_anomaly,

    // Control / GNC (56..70)
    Col_flight_phase, Col_guidance_mode, Col_autopilot_mode,
    Col_attitude_error_roll, Col_attitude_error_pitch, Col_attitude_error_yaw,
    Col_moment_cmd_roll, Col_moment_cmd_pitch, Col_moment_cmd_yaw,
    Col_pos_error_x, Col_pos_error_y, Col_pos_error_z,
    Col_vel_error_x, Col_vel_error_y, Col_vel_error_z,

    // Estimation (71..85)
    Col_est_pos_x, Col_est_pos_y, Col_est_pos_z,
    Col_est_vel_x, Col_est_vel_y, Col_est_vel_z,
    Col_est_quat_w, Col_est_quat_x, Col_est_quat_y, Col_est_quat_z,
    Col_estimator_type,
    Col_imm_p_boost, Col_imm_p_coast, Col_imm_p_terminal,
    Col_estimator_innovation_norm,

    // Real-time monitoring (86..88)
    Col_wcet_us, Col_loop_dt_actual_us, Col_cpu_load_pct,

    // Energy (89..91)
    Col_energy_total_J, Col_energy_kinetic_J, Col_energy_potential_J,

    // Acceleration (92..97)
    Col_accel_ned_x, Col_accel_ned_y, Col_accel_ned_z,
    Col_accel_body_x, Col_accel_body_y, Col_accel_body_z,

    // Mass properties (98..101)
    Col_cg_x, Col_inertia_Ixx, Col_inertia_Iyy, Col_inertia_Izz,

    // sentinel — verifies enum count == 101 at compile time
    Col__SENTINEL,
};
static_assert(Col__SENTINEL == kFlightLogColumnCount,
              "FlightLogColumn enum must enumerate exactly 101 columns");

/// Static, ordered list of column names — written as the CSV header row.
const std::array<std::string_view, kFlightLogColumnCount>& flight_log_column_names();

// ---------------------------------------------------------------------------
// Row — what the writer accepts per tick. Optional fields default to NaN so
// downstream comparators can distinguish "not measured" from "zero".
// ---------------------------------------------------------------------------

struct FlightLogRow {
    // Required from SimSnapshot
    Scalar t = 0.0;
    Vector3 pos_ned = Vector3::Zero();
    Vector3 vel_ned = Vector3::Zero();
    Vector4 quat = Vector4(1.0, 0.0, 0.0, 0.0);
    Vector3 omega_body = Vector3::Zero();
    Scalar mass = 0.0;
    Scalar propellant_remaining = 0.0;

    Scalar altitude = 0.0;
    Scalar mach = 0.0;
    Scalar dynamic_pressure = 0.0;
    Scalar density = 1.225;
    Scalar temperature = 288.15;
    Scalar speed_of_sound = 340.29;
    Scalar pressure = 101325.0;
    Scalar alpha = 0.0;
    Scalar beta = 0.0;
    Scalar CA = 0.0, CN = 0.0, CM = 0.0;

    Vector3 force_body = Vector3::Zero();
    Vector3 moment_body = Vector3::Zero();
    Scalar thrust = 0.0;
    Scalar mass_flow = 0.0;
    bool motor_on = false;

    Vector4 fin_cmd = Vector4::Zero();      // commanded
    Vector4 fin_actual = Vector4::Zero();   // post-actuator
    std::array<bool, 4> fin_pos_saturated{false, false, false, false};
    std::array<bool, 4> fin_rate_saturated{false, false, false, false};
    bool any_saturated = false;
    bool motor_anomaly = false;

    // Optional — filled by the GNC adapter if available
    int    flight_phase = 0;
    int    guidance_mode = 0;
    int    autopilot_mode = 0;
    Vector3 attitude_error = Vector3::Zero();
    Vector3 moment_cmd = Vector3::Zero();
    Vector3 pos_error = Vector3::Zero();
    Vector3 vel_error = Vector3::Zero();

    // Estimation telemetry
    Vector3 est_pos = Vector3::Zero();
    Vector3 est_vel = Vector3::Zero();
    Vector4 est_quat = Vector4(1.0, 0.0, 0.0, 0.0);
    int     estimator_type = 0;     // 0=ESKF, 1=ESKF+MHE, 2=ESKF+MHE+IMM
    Scalar  imm_p_boost = 0.0;
    Scalar  imm_p_coast = 0.0;
    Scalar  imm_p_terminal = 0.0;
    Scalar  estimator_innovation_norm = 0.0;

    // Real-time monitoring
    Scalar wcet_us = 0.0;
    Scalar loop_dt_actual_us = 0.0;
    Scalar cpu_load_pct = 0.0;

    // Energy
    Scalar energy_total = 0.0;
    Scalar energy_kinetic = 0.0;
    Scalar energy_potential = 0.0;

    // Acceleration
    Vector3 accel_ned = Vector3::Zero();
    Vector3 accel_body = Vector3::Zero();

    // Mass properties
    Scalar cg_x = 0.0;
    Scalar inertia_Ixx = 0.0;
    Scalar inertia_Iyy = 0.0;
    Scalar inertia_Izz = 0.0;
};

/// Convert a ``SimSnapshot`` into a partially-populated row. The remaining
/// (control + estimation + RT + energy) fields stay at their defaults; the
/// caller can fill them from its GNC context before ``append_row``.
FlightLogRow from_sim_snapshot(const sim::SimSnapshot& snap);

// ---------------------------------------------------------------------------
// Writer — RAII; closes the underlying stream in the destructor.
// ---------------------------------------------------------------------------

class FlightLogWriter {
public:
    /// Open ``path`` for writing and emit the 101-column header line.
    /// Throws ``std::runtime_error`` on I/O failure.
    explicit FlightLogWriter(const std::string& path);

    /// Append one row. Booleans → 0/1, floats → fixed-precision format
    /// (``std::scientific`` with 12 significant digits) for bit-exact diff.
    void append_row(const FlightLogRow& row);

    /// Total rows written (excluding the header).
    int row_count() const noexcept { return rows_; }

    /// Manual close — also called by the destructor.
    void close();

    ~FlightLogWriter();

    // Non-copyable, movable.
    FlightLogWriter(const FlightLogWriter&) = delete;
    FlightLogWriter& operator=(const FlightLogWriter&) = delete;
    FlightLogWriter(FlightLogWriter&&) = default;
    FlightLogWriter& operator=(FlightLogWriter&&) = default;

private:
    std::ofstream out_;
    int rows_ = 0;
    bool open_ = false;
};

}  // namespace jihad::io
