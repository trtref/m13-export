// SPDX-License-Identifier: Apache-2.0
// @req SR-LOG-001 SR-CTRL-007
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/io/flight_log_writer.hpp"

#include <iomanip>
#include <ios>
#include <sstream>
#include <stdexcept>

namespace jihad::io {

// ---------------------------------------------------------------------------
// Column names — order MUST match the FlightLogColumn enum.
// ---------------------------------------------------------------------------
const std::array<std::string_view, kFlightLogColumnCount>& flight_log_column_names() {
    static const std::array<std::string_view, kFlightLogColumnCount> kNames = {{
        // 1..16 — time + state
        "t", "pos_ned_x", "pos_ned_y", "pos_ned_z",
        "vel_ned_x", "vel_ned_y", "vel_ned_z",
        "quat_w", "quat_x", "quat_y", "quat_z",
        "omega_x", "omega_y", "omega_z",
        "mass", "propellant_remaining",

        // 17..28 — atmosphere + aero scalars
        "altitude", "mach", "dynamic_pressure",
        "density", "temperature", "speed_of_sound", "pressure",
        "alpha", "beta",
        "CA", "CN", "CM",

        // 29..37 — forces + moments + propulsion
        "force_body_x", "force_body_y", "force_body_z",
        "moment_body_x", "moment_body_y", "moment_body_z",
        "thrust", "mass_flow", "motor_on",

        // 38..55 — actuators + saturation
        "fin_cmd_0", "fin_cmd_1", "fin_cmd_2", "fin_cmd_3",
        "fin_actual_0", "fin_actual_1", "fin_actual_2", "fin_actual_3",
        "fin_pos_sat_0", "fin_pos_sat_1", "fin_pos_sat_2", "fin_pos_sat_3",
        "fin_rate_sat_0", "fin_rate_sat_1", "fin_rate_sat_2", "fin_rate_sat_3",
        "any_saturated", "motor_anomaly",

        // 56..70 — control / GNC
        "flight_phase", "guidance_mode", "autopilot_mode",
        "attitude_error_roll", "attitude_error_pitch", "attitude_error_yaw",
        "moment_cmd_roll", "moment_cmd_pitch", "moment_cmd_yaw",
        "pos_error_x", "pos_error_y", "pos_error_z",
        "vel_error_x", "vel_error_y", "vel_error_z",

        // 71..85 — estimation
        "est_pos_x", "est_pos_y", "est_pos_z",
        "est_vel_x", "est_vel_y", "est_vel_z",
        "est_quat_w", "est_quat_x", "est_quat_y", "est_quat_z",
        "estimator_type",
        "imm_p_boost", "imm_p_coast", "imm_p_terminal",
        "estimator_innovation_norm",

        // 86..88 — real-time monitoring
        "wcet_us", "loop_dt_actual_us", "cpu_load_pct",

        // 89..91 — energy
        "energy_total_J", "energy_kinetic_J", "energy_potential_J",

        // 92..97 — acceleration
        "accel_ned_x", "accel_ned_y", "accel_ned_z",
        "accel_body_x", "accel_body_y", "accel_body_z",

        // 98..101 — mass properties
        "cg_x", "inertia_Ixx", "inertia_Iyy", "inertia_Izz",
    }};
    return kNames;
}

// ---------------------------------------------------------------------------
// Adapter — SimSnapshot → FlightLogRow (control + estimation fields stay default)
// ---------------------------------------------------------------------------
FlightLogRow from_sim_snapshot(const sim::SimSnapshot& s) {
    FlightLogRow r;
    r.t = s.t;
    r.pos_ned = s.pos_ned;
    r.vel_ned = s.vel_ned;
    r.quat = s.quat;
    r.omega_body = s.omega_body;
    r.mass = s.mass;
    // SimSnapshot doesn't track propellant_remaining directly — the StateVector
    // does. The caller fills this from sim.state()(14) if needed.
    r.altitude = s.altitude;
    r.mach = s.mach;
    r.dynamic_pressure = s.dynamic_pressure;
    r.density = s.density;
    r.temperature = s.temperature;
    r.speed_of_sound = s.speed_of_sound;
    // SimSnapshot has no explicit pressure field — derive from density × R × T
    // (ideal gas) when needed; default 0 here.
    r.alpha = s.alpha;
    r.beta = s.beta;
    r.CA = s.CA;
    r.CN = s.CN;
    r.CM = s.CM;
    r.force_body = s.forces_body;
    r.moment_body = s.moments_body;
    r.thrust = s.thrust;
    r.mass_flow = s.mass_flow;
    r.motor_on = s.motor_on;
    // Commanded fin angles aren't in SimSnapshot — caller fills them; we copy
    // the actual values to fin_actual, leaving fin_cmd at zero.
    r.fin_actual = s.fin_deflections;
    r.fin_pos_saturated = s.fin_pos_saturated;
    r.fin_rate_saturated = s.fin_rate_saturated;
    r.any_saturated = s.any_saturated;
    r.motor_anomaly = s.motor_anomaly;
    r.flight_phase = s.flight_phase;
    return r;
}

// ---------------------------------------------------------------------------
// Writer
// ---------------------------------------------------------------------------
FlightLogWriter::FlightLogWriter(const std::string& path)
    : out_(path, std::ios::out | std::ios::trunc) {
    if (!out_.is_open()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("FlightLogWriter: failed to open " + path));
    }
    open_ = true;
    // Header row.
    const auto& names = flight_log_column_names();
    for (size_t i = 0; i < names.size(); ++i) {
        if (i > 0) out_ << ',';
        out_ << names[i];
    }
    out_ << '\n';
    if (!out_.good()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("FlightLogWriter: header write failed"));
    }
}

void FlightLogWriter::append_row(const FlightLogRow& r) {
    if (!open_) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("FlightLogWriter: append_row on closed stream"));
    }

    // Build the row in a stringstream first so any I/O failure leaves the
    // file in a consistent state (atomic-per-row).
    std::ostringstream s;
    s << std::scientific << std::setprecision(12);

    // 1..16
    s << r.t
      << ',' << r.pos_ned(0) << ',' << r.pos_ned(1) << ',' << r.pos_ned(2)
      << ',' << r.vel_ned(0) << ',' << r.vel_ned(1) << ',' << r.vel_ned(2)
      << ',' << r.quat(0) << ',' << r.quat(1) << ',' << r.quat(2) << ',' << r.quat(3)
      << ',' << r.omega_body(0) << ',' << r.omega_body(1) << ',' << r.omega_body(2)
      << ',' << r.mass
      << ',' << r.propellant_remaining;

    // 17..28
    s << ',' << r.altitude
      << ',' << r.mach
      << ',' << r.dynamic_pressure
      << ',' << r.density
      << ',' << r.temperature
      << ',' << r.speed_of_sound
      << ',' << r.pressure
      << ',' << r.alpha
      << ',' << r.beta
      << ',' << r.CA
      << ',' << r.CN
      << ',' << r.CM;

    // 29..37
    s << ',' << r.force_body(0) << ',' << r.force_body(1) << ',' << r.force_body(2)
      << ',' << r.moment_body(0) << ',' << r.moment_body(1) << ',' << r.moment_body(2)
      << ',' << r.thrust
      << ',' << r.mass_flow
      << ',' << (r.motor_on ? 1 : 0);

    // 38..55 — actuators + saturation
    s << ',' << r.fin_cmd(0) << ',' << r.fin_cmd(1) << ',' << r.fin_cmd(2) << ',' << r.fin_cmd(3)
      << ',' << r.fin_actual(0) << ',' << r.fin_actual(1) << ',' << r.fin_actual(2) << ',' << r.fin_actual(3)
      << ',' << (r.fin_pos_saturated[0] ? 1 : 0)
      << ',' << (r.fin_pos_saturated[1] ? 1 : 0)
      << ',' << (r.fin_pos_saturated[2] ? 1 : 0)
      << ',' << (r.fin_pos_saturated[3] ? 1 : 0)
      << ',' << (r.fin_rate_saturated[0] ? 1 : 0)
      << ',' << (r.fin_rate_saturated[1] ? 1 : 0)
      << ',' << (r.fin_rate_saturated[2] ? 1 : 0)
      << ',' << (r.fin_rate_saturated[3] ? 1 : 0)
      << ',' << (r.any_saturated ? 1 : 0)
      << ',' << (r.motor_anomaly ? 1 : 0);

    // 56..70 — control / GNC
    s << ',' << r.flight_phase
      << ',' << r.guidance_mode
      << ',' << r.autopilot_mode
      << ',' << r.attitude_error(0) << ',' << r.attitude_error(1) << ',' << r.attitude_error(2)
      << ',' << r.moment_cmd(0) << ',' << r.moment_cmd(1) << ',' << r.moment_cmd(2)
      << ',' << r.pos_error(0) << ',' << r.pos_error(1) << ',' << r.pos_error(2)
      << ',' << r.vel_error(0) << ',' << r.vel_error(1) << ',' << r.vel_error(2);

    // 71..85 — estimation
    s << ',' << r.est_pos(0) << ',' << r.est_pos(1) << ',' << r.est_pos(2)
      << ',' << r.est_vel(0) << ',' << r.est_vel(1) << ',' << r.est_vel(2)
      << ',' << r.est_quat(0) << ',' << r.est_quat(1) << ',' << r.est_quat(2) << ',' << r.est_quat(3)
      << ',' << r.estimator_type
      << ',' << r.imm_p_boost
      << ',' << r.imm_p_coast
      << ',' << r.imm_p_terminal
      << ',' << r.estimator_innovation_norm;

    // 86..88 — real-time monitoring
    s << ',' << r.wcet_us
      << ',' << r.loop_dt_actual_us
      << ',' << r.cpu_load_pct;

    // 89..91 — energy
    s << ',' << r.energy_total
      << ',' << r.energy_kinetic
      << ',' << r.energy_potential;

    // 92..97 — acceleration
    s << ',' << r.accel_ned(0) << ',' << r.accel_ned(1) << ',' << r.accel_ned(2)
      << ',' << r.accel_body(0) << ',' << r.accel_body(1) << ',' << r.accel_body(2);

    // 98..101 — mass properties
    s << ',' << r.cg_x
      << ',' << r.inertia_Ixx
      << ',' << r.inertia_Iyy
      << ',' << r.inertia_Izz;

    s << '\n';
    out_ << s.str();
    if (!out_.good()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("FlightLogWriter: row write failed"));
    }
    ++rows_;
}

void FlightLogWriter::close() {
    if (open_) {
        out_.flush();
        out_.close();
        open_ = false;
    }
}

FlightLogWriter::~FlightLogWriter() {
    close();
}

}  // namespace jihad::io
