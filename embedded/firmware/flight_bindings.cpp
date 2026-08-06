// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/flight_bindings.cpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-DEP-001
// @req SR-FLIGHT-PACKAGE-002
// @req SR-DRV-NAVDATA160-001
//
// See flight_bindings.hpp for the GNC authority contract.

#include "flight_bindings.hpp"

#include <cmath>    // std::isnan (J-PIPELINE.E2E.17.1 guidance scalar wiring)
#include <cstddef>  // std::size_t
#include <cstdint>
#include <cstdio>   // std::snprintf
#include <cstring>  // std::strcmp
#include <limits>
#include <new>      // std::nothrow
#include <utility>
#include <vector>

#include "hal/hal_driver_registry.hpp"
#include "hal/hal_types.hpp"      // PlatformId, SeekerFrame
#include "hal/i_comm.hpp"         // IComm (mPilot RFD900x telemetry)
#include "hal/i_serial.hpp"       // ISerial (seeker serial link accessor)
// J-PIPELINE.E2E.23.4.SEEKER-ARM-REGISTRATION — register the real gimbal-IR
// serial seeker driver into the HAL registry (was empty → seeker_dispatch_missing).
// Board-only: the host/sim build uses a design-only seeker MODEL (Rule #6), so it
// neither includes nor links the real driver (and the `drivers/` include path is
// firmware-only).
#if defined(JIHAD_BOARD_PIXHAWK_6X) || defined(JIHAD_BOARD_MICOAIR_H743) ||    \
    defined(JIHAD_BOARD_MPILOT_H753)
#include "drivers/seeker/gimbal_ir_serial/gimbal_ir_serial_driver.hpp"
#endif
#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/runtime/flight_runtime_config.hpp"
#include "jihad/runtime/gain_table_loader.hpp"
#include "jihad/runtime/servo_actuator_sink.hpp"

// ============================================================================
// J-PIPELINE.E2E.24.1 — FlightGncPackage sliced-binary include guards.
//
// Each sliceable GNC algorithm (controller / guidance law / nav filter with its
// OWN translation unit) is gated by a JIHAD_INCLUDE_<MANIFEST_ID> macro. The
// package build (tools/firmware_build.py) passes -DJIHAD_INCLUDE_<ALGO>=0
// for every algorithm NOT in the operator's locked selection; the matching .cpp
// is dropped from JIHAD_FLIGHT_PACKAGE_SOURCES, and the guard below removes the factory
// body + dispatch-table row that would otherwise be an undefined symbol at link.
//
// DEFAULT-ON is mandatory (Rule #20/#101): the host / sim / pybind / replay /
// bench builds compile this TU with NO -DJIHAD_INCLUDE_* flags, and the FULL
// fat firmware build likewise omits them — so an undefined macro MUST mean
// "included". The #ifndef/#define-1 idiom below gives that; a bare `#ifdef` or
// bare `#if JIHAD_INCLUDE_X` would silently DROP the algorithm from the fat
// binary. The macro stems are derived mechanically from each algorithm's
// deps.yaml id (gnc_factories.include_flag_macro / SLICEABLE_ALGORITHM_TU) — the
// Rule #84 SSOT — never a hand-maintained parallel list.
//
// NEVER guarded (always-shipped laws / allocators): passthrough +
// pid-cascade (control.cpp), pn/apn/ballistic/pitch-program/waypoint-3d/glide/
// cruise (guidance.cpp), all 5 allocators (allocation.cpp). These are
// legitimate operator SELECTIONS (e.g. the ballistic baseline picks
// passthrough / passthrough / ballistic-passthrough) AND the default
// qualified package baseline, so their factory bodies + dispatch-table rows must always
// link. J-FIX-AUDIT-2026-06-29 (Rule #101 + Rule #13, Finding #10): an
// UNKNOWN id no longer silently substitutes one of these — guidance /
// autopilot / allocator now FAIL LOUD on a dispatch miss (like nav), so the
// board never flies open-loop on a typo / cert-chain mismatch. They stay
// always-shipped because they remain valid explicit selections, not because
// they are auto-substituted. See docs/audits/2026-06-18-sliced-binary-design.md.
// ----------------------------------------------------------------------------
// Controllers (kAutopilotTable)
#ifndef JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
#  define JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT 1
#endif
#ifndef JIHAD_INCLUDE_INDI_AUTOPILOT
#  define JIHAD_INCLUDE_INDI_AUTOPILOT 1
#endif
#ifndef JIHAD_INCLUDE_SLIDING_MODE_CONTROLLER
#  define JIHAD_INCLUDE_SLIDING_MODE_CONTROLLER 1
#endif
#ifndef JIHAD_INCLUDE_LINEAR_MPC_CONTROLLER
#  define JIHAD_INCLUDE_LINEAR_MPC_CONTROLLER 1
#endif
#ifndef JIHAD_INCLUDE_H_INFINITY_CONTROLLER
#  define JIHAD_INCLUDE_H_INFINITY_CONTROLLER 1
#endif
#ifndef JIHAD_INCLUDE_LQR_CONTROLLER
#  define JIHAD_INCLUDE_LQR_CONTROLLER 1
#endif
// Guidance laws (kGuidanceTable) — own-TU only; pn/apn/etc. stay in guidance.cpp
#ifndef JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE
#  define JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE
#  define JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_CLOS_GUIDANCE
#  define JIHAD_INCLUDE_CLOS_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_BANG_BANG_GUIDANCE
#  define JIHAD_INCLUDE_BANG_BANG_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_SLIDING_MODE_GUIDANCE
#  define JIHAD_INCLUDE_SLIDING_MODE_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_IMPACT_ANGLE_GUIDANCE
#  define JIHAD_INCLUDE_IMPACT_ANGLE_GUIDANCE 1
#endif
#ifndef JIHAD_INCLUDE_IGC_GUIDANCE
#  define JIHAD_INCLUDE_IGC_GUIDANCE 1
#endif
// Navigation filters (kNavTable) — engine TU in src/nav/*.cpp; the by-value
// wrapper in navigation.{hpp,cpp} is guarded by the SAME macro (four-site).
#ifndef JIHAD_INCLUDE_EKF15
#  define JIHAD_INCLUDE_EKF15 1
#endif
#ifndef JIHAD_INCLUDE_EKF22
#  define JIHAD_INCLUDE_EKF22 1
#endif
#ifndef JIHAD_INCLUDE_UKF15
#  define JIHAD_INCLUDE_UKF15 1
#endif
#ifndef JIHAD_INCLUDE_CKF15
#  define JIHAD_INCLUDE_CKF15 1
#endif
// Seeker drivers (HAL ISeeker) — sliced per FlightGncPackage seeker kind. IR is
// the only driver linked into the flight image today (gimbal_ir_serial); a package
// whose seeker is not IR (or has no seeker) builds with
// -DJIHAD_INCLUDE_SEEKER_IR=0, dropping the registration so --gc-sections
// dead-code-eliminates the whole jihad_drv_gimbal_ir_serial library.
#ifndef JIHAD_INCLUDE_SEEKER_IR
#  define JIHAD_INCLUDE_SEEKER_IR 1
#endif
// ============================================================================

// Board accessors for triple-IMU voter + IMU sources (pixhawk-6x BSP
// publishes these symbols; mirror declarations for micoair-h743 land
// in J-FLIGHT-WIRE.0c). The host build links against a no-op stub TU.
//
// Each board also publishes a `primary_servo()` accessor that returns
// the active IServo* (PwmDshotDriver for fin actuators, or the
// XQPower CAN actuator driver for boards equipped with CAN servos).
// The mPilot binding resolves this to its live AC160 UART driver; boards
// without an actuator binding retain an explicit nullptr binding and cannot
// register flight tasks.
#if defined(JIHAD_BOARD_PIXHAWK_6X)
namespace jihad::boards::pixhawk_6x {
jihad::runtime::IImuSource* imu_source_a() noexcept;
jihad::runtime::IImuSource* imu_source_b() noexcept;
jihad::runtime::IImuSource* imu_source_c() noexcept;
jihad::gnc::TripleImuVoter* imu_voter() noexcept;
__attribute__((weak)) jihad::hal::IGPS* primary_gps() noexcept { return nullptr; }
__attribute__((weak)) jihad::hal::IBaro* primary_baro() noexcept { return nullptr; }
__attribute__((weak)) jihad::hal::IMag* primary_mag() noexcept { return nullptr; }
__attribute__((weak)) jihad::hal::IServo* primary_servo() noexcept {
    return nullptr;
}
__attribute__((weak)) jihad::runtime::telemetry::TelemetryWriter
uart_telemetry_writer() noexcept { return nullptr; }
__attribute__((weak)) void* uart_telemetry_writer_user() noexcept {
    return nullptr;
}
inline jihad::runtime::telemetry::TelemetryWriter telemetry_writer() noexcept {
    return uart_telemetry_writer();
}
inline void* telemetry_writer_user() noexcept {
    return uart_telemetry_writer_user();
}
// Seeker serial link (J-PIPELINE.E2E.23.4.SEEKER-ARM-REGISTRATION). Weak so a
// future BSP that pin-maps a seeker UART can override it with the real
// ISerial*; until then it returns nullptr and the gimbal-IR factory yields no
// seeker (Rule #13 visible: seeker_dispatch_missing). Same late-bind pattern
// as primary_servo() above.
__attribute__((weak)) jihad::hal::ISerial* seeker_serial() noexcept {
    return nullptr;
}
inline void report_seeker_runtime_attachment(bool, bool) noexcept {}
inline void health_hook() noexcept {}
}  // namespace jihad::boards::pixhawk_6x
namespace board_accessors = jihad::boards::pixhawk_6x;
#elif defined(JIHAD_BOARD_MICOAIR_H743)
namespace jihad::boards::micoair_h743 {
jihad::runtime::IImuSource* imu_source_a() noexcept;
jihad::runtime::IImuSource* imu_source_b() noexcept;
jihad::runtime::IImuSource* imu_source_c() noexcept;
jihad::gnc::TripleImuVoter* imu_voter() noexcept;
__attribute__((weak)) jihad::hal::IGPS* primary_gps() noexcept { return nullptr; }
jihad::hal::IBaro* baro_primary() noexcept;
jihad::hal::IMag* mag_internal() noexcept;
inline jihad::hal::IBaro* primary_baro() noexcept { return baro_primary(); }
inline jihad::hal::IMag* primary_mag() noexcept { return mag_internal(); }
__attribute__((weak)) jihad::hal::IServo* primary_servo() noexcept {
    return nullptr;
}
__attribute__((weak)) jihad::runtime::telemetry::TelemetryWriter
uart_telemetry_writer() noexcept { return nullptr; }
__attribute__((weak)) void* uart_telemetry_writer_user() noexcept {
    return nullptr;
}
inline jihad::runtime::telemetry::TelemetryWriter telemetry_writer() noexcept {
    return uart_telemetry_writer();
}
inline void* telemetry_writer_user() noexcept {
    return uart_telemetry_writer_user();
}
__attribute__((weak)) jihad::hal::ISerial* seeker_serial() noexcept {
    return nullptr;
}
inline void report_seeker_runtime_attachment(bool, bool) noexcept {}
inline void health_hook() noexcept {}
}  // namespace jihad::boards::micoair_h743
namespace board_accessors = jihad::boards::micoair_h743;
#elif defined(JIHAD_BOARD_MPILOT_H753)
namespace jihad::boards::mpilot_h753 {
jihad::runtime::IImuSource* imu_source_a() noexcept;
jihad::runtime::IImuSource* imu_source_b() noexcept;
jihad::runtime::IImuSource* imu_source_c() noexcept;
jihad::gnc::TripleImuVoter* imu_voter() noexcept;
jihad::hal::IMag* mag() noexcept;
jihad::hal::IBaro* baro() noexcept;
jihad::hal::IServo* servo() noexcept;
jihad::hal::IGPS* gps_primary() noexcept;
jihad::hal::IComm* telemetry() noexcept;
inline jihad::hal::IGPS* primary_gps() noexcept { return gps_primary(); }
inline jihad::hal::IBaro* primary_baro() noexcept { return baro(); }
inline jihad::hal::IMag* primary_mag() noexcept { return mag(); }
inline jihad::hal::IServo* primary_servo() noexcept { return servo(); }
inline bool telemetry_send(const uint8_t* data, std::size_t len,
                           void* user) noexcept {
    auto* link = static_cast<jihad::hal::IComm*>(user);
    return link != nullptr && link->send(data, len) == jihad::hal::HalStatus::OK;
}
inline jihad::runtime::telemetry::TelemetryWriter telemetry_writer() noexcept {
    return telemetry() != nullptr ? &telemetry_send : nullptr;
}
inline void* telemetry_writer_user() noexcept { return telemetry(); }
jihad::hal::ISerial* seeker_serial() noexcept;
void report_seeker_runtime_attachment(bool requested, bool attached) noexcept;
void fuze_presence_health_tick() noexcept;
inline void health_hook() noexcept { fuze_presence_health_tick(); }
}  // namespace jihad::boards::mpilot_h753
namespace board_accessors = jihad::boards::mpilot_h753;
#else
// Host or board-less link target — define stubs so the TU still links.
namespace jihad::firmware::host_stub_accessors {
inline jihad::runtime::IImuSource* imu_source_a() noexcept { return nullptr; }
inline jihad::runtime::IImuSource* imu_source_b() noexcept { return nullptr; }
inline jihad::runtime::IImuSource* imu_source_c() noexcept { return nullptr; }
inline jihad::gnc::TripleImuVoter* imu_voter() noexcept    { return nullptr; }
inline jihad::hal::IGPS*           primary_gps() noexcept { return nullptr; }
inline jihad::hal::IBaro*          primary_baro() noexcept { return nullptr; }
inline jihad::hal::IMag*           primary_mag() noexcept { return nullptr; }
inline jihad::hal::IServo*         primary_servo() noexcept { return nullptr; }
inline jihad::runtime::telemetry::TelemetryWriter telemetry_writer() noexcept {
    return nullptr;
}
inline void* telemetry_writer_user() noexcept { return nullptr; }
inline jihad::hal::ISerial*        seeker_serial() noexcept { return nullptr; }
inline void report_seeker_runtime_attachment(bool, bool) noexcept {}
inline void health_hook() noexcept {}
}  // namespace jihad::firmware::host_stub_accessors
namespace board_accessors = jihad::firmware::host_stub_accessors;
#endif

namespace jihad::firmware {

namespace {

bool runtime_value(
    const runtime::FlightRuntimeConfig& config,
    const char* path,
    const char* unit,
    double* output) noexcept;

// ---------------------------------------------------------------------------
// pn_config_from_runtime_config — J-PIPELINE.E2E.17.1 (Gap #1, Rule #99 + #101).
//
// Build the PN/APN config the flight binary flies from the operator's
// `config.guidance` block, mirroring the sim's `_make_pn_config` (Rule #23):
// each scalar is the operator's value when authored, else the C++ PNConfig
// default. The FlightRuntimeConfig POD uses quiet-NaN as the "operator unset" sentinel
// (config.hpp::kParamUnset), so `std::isnan(x)` ⇒ keep the class default ⇒
// bit-exact with the pre-17.1 `PNConfig{}` path (Rule #20). When the operator
// authored `pn_gain`/`accel_cmd_max`/`los_rate_filter_cutoff_hz`, those land
// in PNConfig.N / .accel_cmd_max / .los_rate_filter_cutoff_hz — the SAME
// fields the sim's pybind ProportionalNavigationGuidance ctor receives, so
// the first-tick command matches within tolerance (Rule #101).
//
// Upstream closure: FlightGncPackage runtime parameters populate
// config.guidance directly. NaN remains the explicit "unset" sentinel for
// parameters not authored in the current package schema.
// ---------------------------------------------------------------------------
gnc::PNConfig pn_config_from_runtime_config(const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::PNConfig cfg;  // class defaults (N=4, accel_cmd_max=100, cutoff=0)
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    if (!std::isnan(g.pn_gain))                   cfg.N = g.pn_gain;
    if (!std::isnan(g.accel_cmd_max))             cfg.accel_cmd_max = g.accel_cmd_max;
    if (!std::isnan(g.los_rate_filter_cutoff_hz)) cfg.los_rate_filter_cutoff_hz = g.los_rate_filter_cutoff_hz;
    return cfg;
}

// ---------------------------------------------------------------------------
// optimal_pn_config_from_runtime_config — J-PIPELINE.E2E.17.2 (Gap #1).
//
// Build the Optimal-PN config from config.guidance using the SAME two scalar
// fields the Python sim factory consumes: optimal_pn_n_prime → N_prime and
// accel_cmd_max → accel_cmd_max. The FlightRuntimeConfig POD uses quiet-NaN as the unset
// sentinel, so an unauthored scalar keeps OptimalPnConfig defaults exactly.
// ---------------------------------------------------------------------------
gnc::OptimalPnConfig optimal_pn_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::OptimalPnConfig cfg;  // class defaults (N'=3, accel_cmd_max=100)
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.optimal_pn_n_prime", "1", &value)) {
        cfg.N_prime = value;
    }
    if (!std::isnan(g.accel_cmd_max))      cfg.accel_cmd_max = g.accel_cmd_max;
    return cfg;
}

// ---------------------------------------------------------------------------
// pitch_program_config_from_runtime_config — J-PIPELINE.E2E.17.5 (Gap #1).
//
// Pitch-program mode and schedule come from the signed GNC runtime parameter
// bank. Launch orientation remains the controller's reviewed internal default;
// operational-mission state is deliberately not a GNC construction input.
// ---------------------------------------------------------------------------
gnc::PitchProgramConfig pitch_program_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::PitchProgramConfig cfg;
    double value = 0.0;
    if (runtime_value(config, "guidance.pitch_program_mode", "enum", &value)) {
        const int ordinal = static_cast<int>(value);
        if (ordinal == 0) cfg.mode = gnc::PitchProgramMode::GravityTurn;
        else if (ordinal == 1) cfg.mode = gnc::PitchProgramMode::Programmed;
        else if (ordinal == 2) cfg.mode = gnc::PitchProgramMode::Tabulated;
    }
    if (runtime_value(config, "guidance.pitch_program_burnout_pitch_deg",
                      "deg", &value)) {
        cfg.burnout_pitch_deg = value;
    }
    int schedule_count = 0;
    int bearing_count = 0;
    // Canonical point-object projection. All three coordinates share the
    // same bounded index; a missing time/pitch pair terminates the sequence.
    for (int index = 0; index < gnc::PitchProgramConfig::kMaxSchedulePoints;
         ++index) {
        char path[96] = {};
        double t_s = 0.0;
        double pitch_deg = 0.0;
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_schedule.%d.time_s", index);
        if (!runtime_value(config, path, "s", &t_s)) break;
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_schedule.%d.pitch_deg", index);
        if (!runtime_value(config, path, "deg", &pitch_deg)) break;
        cfg.schedule_time_s[static_cast<std::size_t>(index)] = t_s;
        cfg.schedule_pitch_deg[static_cast<std::size_t>(index)] = pitch_deg;
        schedule_count = index + 1;
        double bearing_deg = 0.0;
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_schedule.%d.bearing_deg", index);
        if (runtime_value(config, path, "deg", &bearing_deg)) {
            cfg.schedule_bearing_deg[static_cast<std::size_t>(index)] =
                bearing_deg;
            bearing_count = index + 1;
        }
    }
    // Legacy split arrays remain accepted only when the canonical point list
    // is absent; they map to the same controller storage and are not a second
    // runtime path.
    if (schedule_count == 0) {
    for (int index = 0; index < gnc::PitchProgramConfig::kMaxSchedulePoints; ++index) {
        char path[96] = {};
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_program_schedule_s.%d", index);
        double t_s = 0.0;
        if (!runtime_value(config, path, "s", &t_s)) break;
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_program_schedule_deg.%d", index);
        double pitch_deg = 0.0;
        if (!runtime_value(config, path, "deg", &pitch_deg)) break;
        cfg.schedule_time_s[static_cast<std::size_t>(index)] = t_s;
        cfg.schedule_pitch_deg[static_cast<std::size_t>(index)] = pitch_deg;
        schedule_count = index + 1;
        std::snprintf(path, sizeof(path),
                      "guidance.pitch_program_bearing_schedule_deg.%d", index);
        double bearing_deg = 0.0;
        if (runtime_value(config, path, "deg", &bearing_deg)) {
            cfg.schedule_bearing_deg[static_cast<std::size_t>(index)] = bearing_deg;
            bearing_count = index + 1;
        }
    }
    }
    cfg.schedule_count = schedule_count;
    cfg.schedule_bearing_count = bearing_count == schedule_count ? bearing_count : 0;
    return cfg;
}

// ---------------------------------------------------------------------------
// cruise_config_from_runtime_config — J-PIPELINE.E2E.17.3 (Gap #1).
//
// Mirrors the Python sim factory: cruise_altitude_m / sea_skim_altitude_m set
// the held altitude policy, accel_cmd_max maps to the acceleration cap. NaN
// keeps CruiseConfig defaults, including capture-at-handoff altitude.
// ---------------------------------------------------------------------------
gnc::CruiseConfig cruise_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::CruiseConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.cruise_altitude_m", "m", &value)) cfg.cruise_altitude_m = value;
    if (runtime_value(config, "guidance.sea_skim_altitude_m", "m", &value)) cfg.sea_skim_altitude_m = value;
    if (runtime_value(config, "guidance.cruise_alpha_trim_deg", "deg", &value)) cfg.alpha_trim_deg = value;
    if (runtime_value(config, "guidance.cruise_k_alt", "rad/m", &value)) cfg.k_alt = value;
    if (runtime_value(config, "guidance.cruise_k_vz", "s", &value)) cfg.k_vz = value;
    if (runtime_value(config, "guidance.cruise_k_i", "rad/m/s", &value)) cfg.k_i = value;
    if (runtime_value(config, "guidance.k_alt_accel_mps2_per_m", "m/s2/m", &value)) cfg.k_alt_accel_mps2_per_m = value;
    if (runtime_value(config, "guidance.k_vz_accel_mps2_per_mps", "1/s", &value)) cfg.k_vz_accel_mps2_per_mps = value;
    if (runtime_value(config, "guidance.k_gamma_accel", "1", &value)) cfg.k_gamma_accel = value;
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max_mps2 = g.accel_cmd_max;
    return cfg;
}

// ---------------------------------------------------------------------------
// glide_config_from_runtime_config — J-PIPELINE.E2E.17.4 (Gap #1).
//
// Mirrors the Python sim factory: lift_drag_ratio sets the Sänger best-glide
// slope, accel_cmd_max maps to the acceleration cap. NaN keeps GlideConfig
// defaults for Rule #20 compatibility.
// ---------------------------------------------------------------------------
gnc::GlideConfig glide_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::GlideConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.lift_drag_ratio", "1", &value)) cfg.lift_drag_ratio = value;
    if (runtime_value(config, "guidance.glide_alpha_trim_deg", "deg", &value)) cfg.alpha_trim_deg = value;
    if (runtime_value(config, "guidance.glide_k_gamma", "1", &value)) cfg.k_gamma = value;
    if (runtime_value(config, "guidance.k_gamma_accel", "1", &value)) cfg.k_gamma_accel = value;
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max_mps2 = g.accel_cmd_max;
    return cfg;
}

// ---------------------------------------------------------------------------
// J-PIPELINE.E2E.17.6 — advanced guidance scalar bridges.
//
// The internal adapter view uses NaN as the unset sentinel; unset keeps C++
// class defaults deterministically (Rule #20).
// ---------------------------------------------------------------------------
gnc::BangBangConfig bang_bang_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::BangBangConfig cfg;
    double value = 0.0;
    if (runtime_value(config, "guidance.bang_bang_lambda", "1", &value)) cfg.lambda = value;
    if (runtime_value(config, "guidance.bang_bang_u_max_mps2", "m/s2", &value)) cfg.U_max = value;
    if (runtime_value(config, "guidance.bang_bang_epsilon", "m/s", &value)) cfg.epsilon = value;
    return cfg;
}

gnc::ClosConfig clos_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::ClosConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.clos_kp", "m/s2/m", &value)) cfg.Kp = value;
    if (runtime_value(config, "guidance.clos_kd", "s-1", &value)) cfg.Kd = value;
    if (!std::isnan(g.accel_cmd_max))  cfg.accel_cmd_max = g.accel_cmd_max;
    return cfg;
}

gnc::IgcConfig igc_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::IgcConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.igc_n", "1", &value)) cfg.N = value;
    if (runtime_value(config, "guidance.igc_angular_accel_max_rad_s2",
                      "rad/s2", &value)) cfg.angular_accel_max = value;
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max = g.accel_cmd_max;
    return cfg;
}

gnc::ImpactAngleConfig impact_angle_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::ImpactAngleConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.impact_angle_n1", "1", &value)) cfg.N1 = value;
    if (runtime_value(config, "guidance.impact_angle_n2", "1", &value)) cfg.N2 = value;
    if (runtime_value(config, "guidance.impact_angle_gamma_deg", "deg", &value)) cfg.gamma_desired_rad = value * gnc::kPi / Scalar{180};
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max = g.accel_cmd_max;
    return cfg;
}

gnc::SlidingModeGuidanceConfig sliding_mode_guidance_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::SlidingModeGuidanceConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.smc_k", "m/s2", &value)) cfg.K = value;
    if (runtime_value(config, "guidance.smc_phi", "rad/s", &value)) cfg.Phi = value;
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max = g.accel_cmd_max;
    return cfg;
}

gnc::PurePursuitConfig pure_pursuit_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config,
    bool lead_collision) noexcept {
    gnc::PurePursuitConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.pure_pursuit_k", "rad/s", &value)) cfg.K = value;
    if (!std::isnan(g.accel_cmd_max)) cfg.accel_cmd_max = g.accel_cmd_max;
    cfg.lead_collision = lead_collision;
    return cfg;
}

gnc::BoostAltHoldConfig boost_alt_hold_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::BoostAltHoldConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    double value = 0.0;
    if (runtime_value(config, "guidance.boost_alt_hold_altitude_m", "m", &value)) cfg.hold_altitude_m = value;
    if (runtime_value(config, "guidance.boost_alt_hold_kp", "1", &value)) cfg.kp_per_qbar_kgf = value;
    if (runtime_value(config, "guidance.boost_alt_hold_ki", "1/s", &value)) cfg.ki = value;
    if (runtime_value(config, "guidance.boost_alt_hold_kd", "s", &value)) cfg.kd = value;
    if (runtime_value(config, "guidance.boost_alt_hold_cmd_limit_rad", "rad", &value)) cfg.cmd_limit_rad = value;
    if (runtime_value(config, "guidance.boost_alt_hold_k_rate_damp", "s", &value)) cfg.k_rate_damp_rad_per_radps = value;
    if (runtime_value(config, "guidance.boost_alt_hold_direct_fin_output", "bool", &value)) cfg.direct_fin_output = value >= 0.5;
    if (std::isfinite(g.accel_cmd_max) && g.accel_cmd_max > 0.0) {
        cfg.accel_cmd_max_mps2 = g.accel_cmd_max;
    }
    return cfg;
}

gnc::PnBiasedConfig pn_biased_config_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::PnBiasedConfig cfg;
    const runtime::FlightGuidanceOverrides& g = config.guidance;
    if (std::isfinite(g.pn_gain) && g.pn_gain >= 1.0) cfg.N = g.pn_gain;
    double value = 0.0;
    if (runtime_value(config, "guidance.tau_bias_s", "s", &value)) cfg.tau_bias_s = value;
    if (runtime_value(config, "guidance.impact_angle_deg", "deg", &value)) cfg.impact_angle_deg = value;
    if (runtime_value(config, "guidance.pn_biased_alpha_trim_deg", "deg", &value)) cfg.alpha_trim_deg = value;
    if (runtime_value(config, "guidance.pn_biased_k_att_rad_per_mps2", "rad/(m/s2)", &value)) cfg.k_att_rad_per_mps2 = value;
    if (runtime_value(config, "guidance.pn_biased_att_bias_limit_rad", "rad", &value)) cfg.att_bias_limit_rad = value;
    if (std::isfinite(g.accel_cmd_max) && g.accel_cmd_max > 0.0) {
        cfg.accel_cmd_max_mps2 = g.accel_cmd_max;
    }
    return cfg;
}

// ---------------------------------------------------------------------------
// J-BPI.5.3 — per-axis ctor function pointer types + dispatch tables.
//
// Each ctor returns std::unique_ptr<base> (nothrow on alloc failure
// → returns nullptr, caller's register_flight_tasks rejects it
// → Rule #13 fail-loud).
//
// All ctors take the FlightRuntimeConfig reference. The guidance/nav/allocator paths
// now read their dedicated FlightRuntimeConfig blocks; remaining controller scalar
// overrides stay tracked separately because their C++ ctors need richer
// Eigen adapters than the flat POD carries today.
// ---------------------------------------------------------------------------

using NavCtorFn       = std::unique_ptr<gnc::NavigationBackend>  (*)(const runtime::FlightRuntimeConfig&) noexcept;
using GuidanceCtorFn  = std::unique_ptr<gnc::GuidanceLaw>        (*)(const runtime::FlightRuntimeConfig&) noexcept;
using AutopilotCtorFn = std::unique_ptr<gnc::AutopilotBackend>   (*)(const runtime::FlightRuntimeConfig&) noexcept;
using AllocatorCtorFn = std::unique_ptr<gnc::ActuatorAllocator>  (*)(const runtime::FlightRuntimeConfig&) noexcept;

template <typename CtorFnT>
struct DispatchEntry {
    const char* id;
    CtorFnT     ctor;
};

template <typename NavConfigT>
void apply_navigation_runtime_common(
    NavConfigT* cfg,
    const runtime::FlightRuntimeConfig& runtime_config,
    int q_groups) noexcept {
    double value = 0.0;
    if (q_groups > 0 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.0", "mixed", &value)) {
        cfg->process_noise.accel_noise_density = value;
    }
    if (q_groups > 1 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.1", "mixed", &value)) {
        cfg->process_noise.gyro_noise_density = value;
    }
    if (q_groups > 2 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.2", "mixed", &value)) {
        cfg->process_noise.accel_bias_random_walk = value;
    }
    if (q_groups > 3 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.3", "mixed", &value)) {
        cfg->process_noise.gyro_bias_random_walk = value;
    }
    if (q_groups > 4 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.4", "mixed", &value)) {
        cfg->process_noise.mag_earth_random_walk = value;
    }
    if (q_groups > 5 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.5", "mixed", &value)) {
        cfg->process_noise.mag_bias_random_walk = value;
    }
    if (q_groups > 6 &&
        runtime_value(runtime_config, "navigation.ekf_q_diag.6", "mixed", &value)) {
        cfg->process_noise.baro_bias_random_walk = value;
    }
    if (runtime_value(runtime_config, "navigation.ekf_r_diag.0", "mixed", &value) &&
        value >= 0.0) {
        cfg->gps_pos_sigma_m = std::sqrt(value);
    }
    if (runtime_value(runtime_config, "navigation.ekf_r_diag.1", "mixed", &value) &&
        value >= 0.0) {
        cfg->gps_vel_sigma_m_s = std::sqrt(value);
    }
    if (runtime_value(runtime_config, "navigation.ekf_r_diag.2", "mixed", &value) &&
        value >= 0.0) {
        cfg->baro_sigma_m = std::sqrt(value);
    }
}

void apply_ekf15_runtime_fields(
    gnc::EKF15NavConfig* cfg,
    const runtime::FlightRuntimeConfig& runtime_config) noexcept {
    double value = 0.0;
    if (runtime_value(runtime_config, "navigation.ekf15_cov_floor_att_rad", "rad", &value)) cfg->cov_floor_att_rad = value;
    if (runtime_value(runtime_config, "navigation.ekf15_cov_floor_gyro_bias_rad_s", "rad/s", &value)) cfg->cov_floor_gyro_bias_rad_s = value;
    if (runtime_value(runtime_config, "navigation.ekf15_cov_floor_accel_bias_m_s2", "m/s2", &value)) cfg->cov_floor_accel_bias_m_s2 = value;
    if (runtime_value(runtime_config, "navigation.ekf15_velocity_attitude_aoa_tol_rad", "rad", &value)) cfg->velocity_attitude_aoa_tol_rad = value;
    if (runtime_value(runtime_config, "navigation.ekf15_velocity_attitude_min_speed_m_s", "m/s", &value)) cfg->velocity_attitude_min_speed_m_s = value;
    if (runtime_value(runtime_config, "navigation.ekf15_gravity_leveling_accel_tol_m_s2", "m/s2", &value)) cfg->gravity_leveling_accel_tol_m_s2 = value;
    if (runtime_value(runtime_config, "navigation.ekf15_gravity_leveling_sigma_m_s2", "m/s2", &value)) cfg->gravity_leveling_sigma_m_s2 = value;
    if (runtime_value(runtime_config, "navigation.ekf15_reacquire_att_sigma_rad", "rad", &value)) cfg->reacquire_att_sigma_rad = value;
    if (runtime_value(runtime_config, "navigation.ekf15_reacquire_gyro_bias_sigma_rad_s", "rad/s", &value)) cfg->reacquire_gyro_bias_sigma_rad_s = value;
    if (runtime_value(runtime_config, "navigation.ekf15_reacquire_rejection_accum_threshold", "1", &value)) cfg->reacquire_rejection_accum_threshold = value;
    if (runtime_value(runtime_config, "navigation.ekf15_reacquire_rejection_decay", "1", &value)) cfg->reacquire_rejection_decay = value;
}

// ============================================================================
// Navigation backends — 4 entries (board subset of RUNNABLE_NAVIGATION_BACKENDS)
// ============================================================================

// J-PIPELINE.E2E.8.1 (Gap #7, Rule #101) — the sim-only `truth` /
// `noisy` oracles are DELIBERATELY ABSENT from the board's nav table.
// TruthNavigation (perfect-state passthrough) + NoisyTruthNavigation
// (truth + synthetic Gaussian noise) have NO real sensor input on the
// board; dispatching them would run the closed loop on a garbage
// SimSnapshot — the exact silent backdoor Rule #101 forbids. They stay
// in the SERVER's RUNNABLE_NAVIGATION_BACKENDS (the sim needs them) but
// the board's runnable set is a strict subset: {ekf15, ekf22, ukf15,
// ckf15}. See gnc_factories.py::FLIGHT_RUNNABLE_NAVIGATION_BACKENDS +
// test_flight_runnable_nav_subset (Rule #84 cross-endpoint consistency).
#if JIHAD_INCLUDE_EKF15
std::unique_ptr<gnc::NavigationBackend> make_ekf15_nav(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::EKF15NavConfig cfg;
    apply_navigation_runtime_common(&cfg, config, 4);
    apply_ekf15_runtime_fields(&cfg, config);
    return std::unique_ptr<gnc::NavigationBackend>(
        new (std::nothrow) gnc::EKF15Navigation(/*long_range_mode=*/false,
                                               cfg));
}
#endif
#if JIHAD_INCLUDE_EKF22
std::unique_ptr<gnc::NavigationBackend> make_ekf22_nav(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::EKF22NavConfig cfg;
    apply_navigation_runtime_common(&cfg, config, 7);
    double value = 0.0;
    if (runtime_value(config, "navigation.ekf_r_diag.3", "mixed", &value) &&
        value >= 0.0) {
        cfg.mag_sigma_nt = std::sqrt(value);
    }
    return std::unique_ptr<gnc::NavigationBackend>(
        new (std::nothrow) gnc::EKF22Navigation(/*long_range_mode=*/false,
                                               cfg));
}
#endif
#if JIHAD_INCLUDE_UKF15
std::unique_ptr<gnc::NavigationBackend> make_ukf15_nav(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::UKF15NavConfig cfg;
    apply_navigation_runtime_common(&cfg, config, 4);
    double value = 0.0;
    if (runtime_value(config, "navigation.ukf15_alpha", "1", &value)) cfg.alpha = value;
    if (runtime_value(config, "navigation.ukf15_beta", "1", &value)) cfg.beta = value;
    if (runtime_value(config, "navigation.ukf15_kappa", "1", &value)) cfg.kappa = value;
    return std::unique_ptr<gnc::NavigationBackend>(
        new (std::nothrow) gnc::UKF15Navigation(/*long_range_mode=*/false,
                                               cfg));
}
#endif
#if JIHAD_INCLUDE_CKF15
std::unique_ptr<gnc::NavigationBackend> make_ckf15_nav(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::CKF15NavConfig cfg;
    apply_navigation_runtime_common(&cfg, config, 4);
    return std::unique_ptr<gnc::NavigationBackend>(
        new (std::nothrow) gnc::CKF15Navigation(/*long_range_mode=*/false,
                                               cfg));
}
#endif

// Board-runnable nav backends (mirrors FLIGHT_RUNNABLE_NAVIGATION_BACKENDS
// in gnc_factories.py — a strict subset of RUNNABLE_NAVIGATION_BACKENDS
// that drops the sim-only `truth` / `noisy` oracles, J-PIPELINE.E2E.8.1).
constexpr DispatchEntry<NavCtorFn> kNavTable[] = {
#if JIHAD_INCLUDE_EKF15
    {"ekf15", &make_ekf15_nav},
#endif
#if JIHAD_INCLUDE_EKF22
    {"ekf22", &make_ekf22_nav},
#endif
#if JIHAD_INCLUDE_UKF15
    {"ukf15", &make_ukf15_nav},
#endif
#if JIHAD_INCLUDE_CKF15
    {"ckf15", &make_ckf15_nav},
#endif
};

// ============================================================================
// Guidance laws — 16 entries (mirrors RUNNABLE_GUIDANCE_BACKENDS)
// ============================================================================

std::unique_ptr<gnc::GuidanceLaw> make_passthrough_guid(const runtime::FlightRuntimeConfig&) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(new (std::nothrow) gnc::PassthroughGuidance());
}
std::unique_ptr<gnc::GuidanceLaw> make_ballistic_guid(const runtime::FlightRuntimeConfig&) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(new (std::nothrow) gnc::BallisticGuidance());
}
std::unique_ptr<gnc::GuidanceLaw> make_pitch_program_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::PitchProgramGuidance(
            pitch_program_config_from_runtime_config(config)));
}
std::unique_ptr<gnc::GuidanceLaw> make_waypoint_3d_guid(const runtime::FlightRuntimeConfig&) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(new (std::nothrow) gnc::Waypoint3DGuidance());
}
std::unique_ptr<gnc::GuidanceLaw> make_glide_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // J-PIPELINE.E2E.17.4 — Glide now consumes the operator's
    // lift_drag_ratio + accel_cmd_max from config.guidance, mirroring
    // gnc_factories._make_glide_config. All-unset (NaN) keeps defaults.
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::GlideGuidance(
            glide_config_from_runtime_config(config)));
}
std::unique_ptr<gnc::GuidanceLaw> make_cruise_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // J-PIPELINE.E2E.17.3 — Cruise now consumes the operator's
    // cruise_altitude_m + sea_skim_altitude_m + accel_cmd_max from
    // config.guidance, mirroring gnc_factories._make_cruise_config.
    // All-unset (NaN) preserves capture-at-handoff altitude semantics.
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::CruiseGuidance(
            cruise_config_from_runtime_config(config)));
}
std::unique_ptr<gnc::GuidanceLaw> make_pn_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // J-PIPELINE.E2E.17.1 — Pure PN now reads the operator's guidance
    // scalars (pn_gain → N, accel_cmd_max, los_rate_filter_cutoff_hz) from
    // the FlightRuntimeConfig POD via pn_config_from_runtime_config, mirroring the sim's
    // `_make_pn_config` (Rule #23 / #101). `use_apn=false` stays the
    // PNConfig default for pure PN. All-unset (NaN) ⇒ PNConfig defaults ⇒
    // bit-exact with the pre-17.1 path (Rule #20).
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::ProportionalNavigationGuidance(
            pn_config_from_runtime_config(config)));
}
std::unique_ptr<gnc::GuidanceLaw> make_apn_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // AugmentedPnGuidance forces `use_apn=true` via its `force_apn` ctor
    // helper; the PN scalars flow through the same pn_config_from_runtime_config
    // path (J-PIPELINE.E2E.17.1).
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::AugmentedPnGuidance(
            pn_config_from_runtime_config(config)));
}
#if JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_optimal_pn_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // J-PIPELINE.E2E.17.2 — Optimal-PN now reads the operator's
    // optimal_pn_n_prime + accel_cmd_max from config.guidance, mirroring
    // gnc_factories._make_optimal_pn_config (Rule #23 / #101). All-unset
    // (NaN) keeps OptimalPnConfig defaults for Rule #20 compatibility.
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::OptimalPnGuidance(
            optimal_pn_config_from_runtime_config(config)));
}
#endif
// lead-collision + pure-pursuit share one TU (pure_pursuit_guidance.cpp), so
// both are gated by the SAME macro — the TU ships if EITHER backend is selected.
#if JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_lead_collision_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    // Per Python factory + Rule #16 comment: lead-collision is
    // PurePursuit with `lead_collision=true` (predicts the intercept
    // point instead of chasing the current position).
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::PurePursuitGuidance(
            pure_pursuit_config_from_runtime_config(config, true)));
}
std::unique_ptr<gnc::GuidanceLaw> make_pure_pursuit_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::PurePursuitGuidance(
            pure_pursuit_config_from_runtime_config(config, false)));
}
#endif
#if JIHAD_INCLUDE_CLOS_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_clos_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::ClosGuidance(
            clos_config_from_runtime_config(config)));
}
#endif
#if JIHAD_INCLUDE_BANG_BANG_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_bang_bang_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::BangBangGuidance(
            bang_bang_config_from_runtime_config(config)));
}
#endif
#if JIHAD_INCLUDE_SLIDING_MODE_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_sliding_mode_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::SlidingModeGuidance(
            sliding_mode_guidance_config_from_runtime_config(config)));
}
#endif
#if JIHAD_INCLUDE_IMPACT_ANGLE_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_impact_angle_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::ImpactAngleGuidance(
            impact_angle_config_from_runtime_config(config)));
}
#endif

std::unique_ptr<gnc::GuidanceLaw> make_boost_alt_hold_guid(
    const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::BoostAltHoldGuidance(
            boost_alt_hold_config_from_runtime_config(config)));
}

std::unique_ptr<gnc::GuidanceLaw> make_pn_biased_guid(
    const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::PnBiasedGuidance(
            pn_biased_config_from_runtime_config(config)));
}
#if JIHAD_INCLUDE_IGC_GUIDANCE
std::unique_ptr<gnc::GuidanceLaw> make_igc_guid(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::GuidanceLaw>(
        new (std::nothrow) gnc::IgcGuidance(
            igc_config_from_runtime_config(config)));
}
#endif

constexpr DispatchEntry<GuidanceCtorFn> kGuidanceTable[] = {
    {"passthrough",           &make_passthrough_guid},
    {"ballistic",             &make_ballistic_guid},
    {"pitch-program",         &make_pitch_program_guid},
    {"waypoint-3d",           &make_waypoint_3d_guid},
    {"glide",                 &make_glide_guid},
    {"cruise",                &make_cruise_guid},
    {"pn",                    &make_pn_guid},
    {"apn",                   &make_apn_guid},
    {"pn-biased",             &make_pn_biased_guid},
    {"boost-alt-hold",        &make_boost_alt_hold_guid},
#if JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE
    {"optimal-pn",            &make_optimal_pn_guid},
#endif
#if JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE
    {"lead-collision",        &make_lead_collision_guid},
    {"pure-pursuit",          &make_pure_pursuit_guid},
#endif
#if JIHAD_INCLUDE_CLOS_GUIDANCE
    {"clos",                  &make_clos_guid},
#endif
#if JIHAD_INCLUDE_BANG_BANG_GUIDANCE
    {"bang-bang",             &make_bang_bang_guid},
#endif
#if JIHAD_INCLUDE_SLIDING_MODE_GUIDANCE
    {"sliding-mode-guidance", &make_sliding_mode_guid},
#endif
#if JIHAD_INCLUDE_IMPACT_ANGLE_GUIDANCE
    {"impact-angle",          &make_impact_angle_guid},
#endif
#if JIHAD_INCLUDE_IGC_GUIDANCE
    {"igc",                   &make_igc_guid},
#endif
};

std::unique_ptr<gnc::GuidanceLaw> make_guidance_law(
    const char*             id,
    const runtime::FlightRuntimeConfig&  config) noexcept;

// ============================================================================
// Autopilot backends — 8 entries (mirrors RUNNABLE_CONTROL_BACKENDS).
//
// J-BPI.5.3 — these are the ONLY ctors that actually read the
// operator-tuned FlightRuntimeConfig sub-structs (LQR + INDI + SMC + LMPC + HInf +
// PidCascade + ThreeLoop). The passthrough fallback uses C++ defaults.
//
// `l1-adaptive` is not in this table — L1AdaptiveController doesn't
// inherit AutopilotBackend (it's a SISO design-time tool, per
// `CONTROL_NON_RUNNABLE_REASON` in gnc_factories.py). Likewise
// `nonlinear-mpc` enum value is reserved but not yet wired into the
// Python factory.
//
// The package compiler canonicalizes "pid" to the explicit "pid-cascade" id.
// ============================================================================

// J-BPI.5.3.SCALAR-OVERRIDES-COMPLETE (2026-06-29, Rule #38 honest scope):
//   Board-runnable autopilots read only typed fields present in the internal
//   runtime view and overlay them onto reviewed C++ defaults.
//   The overlay mirrors the Python sim adapters field-for-field so the
//   first control tick matches the sim bit-for-bit (Rule #20/#101).
//   The contract is the SAME quiet-NaN "operator unset" sentinel the
//   guidance/nav blocks use (config.hpp::kParamUnset): `std::isnan(x)`
//   ⇒ keep the class default.
//
//   v8 schema bump (2026-06-29) closes the last wire-schema gaps:
//     * ThreeLoop moment_max (3 scalars) — was design-only, now on wire.
//     * SMC Lambda diagonal (3 scalars) — was design-only, now on wire.
//     * PID outer attitude + integral gains (6 scalars) + moment_max —
//       were design-only, now on wire.
//     * H∞ moment_max (3 scalars) — overlaid on make_flight_default().
//       Design-time solver inputs never enter the runtime package.
//     * LMPC integral/QP knobs — were on wire but ignored; now overlaid
//       via lmpc_params_from_runtime_config adapter.

// Overlay the operator-tuned PID rate-loop gains onto the C++ defaults.
// Mirrors `_apply_pid_gains` (gnc_factories.py) — the wire `pid` block
// carries the per-axis inner-rate gains (Kp/Ki/Kd_rate_{pitch,yaw,roll}).
gnc::PIDCascadeParams pid_cascade_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::PIDCascadeParams cfg;   // C++ class defaults
    const runtime::FlightPidGains& p = config.pid;
    // Inner rate loop gains
    if (!std::isnan(p.kp_pitch)) cfg.Kp_rate_pitch = p.kp_pitch;
    if (!std::isnan(p.ki_pitch)) cfg.Ki_rate_pitch = p.ki_pitch;
    if (!std::isnan(p.kd_pitch)) cfg.Kd_rate_pitch = p.kd_pitch;
    if (!std::isnan(p.kp_yaw))   cfg.Kp_rate_yaw = p.kp_yaw;
    if (!std::isnan(p.ki_yaw))   cfg.Ki_rate_yaw = p.ki_yaw;
    if (!std::isnan(p.kd_yaw))   cfg.Kd_rate_yaw = p.kd_yaw;
    if (!std::isnan(p.kp_roll))  cfg.Kp_rate_roll = p.kp_roll;
    if (!std::isnan(p.ki_roll))  cfg.Ki_rate_roll = p.ki_roll;
    if (!std::isnan(p.kd_roll))  cfg.Kd_rate_roll = p.kd_roll;
    double value = 0.0;
    if (runtime_value(config, "control.attitude_loop.k_att_pitch", "1", &value)) cfg.K_att_pitch = value;
    if (runtime_value(config, "control.attitude_loop.k_att_yaw", "1", &value)) cfg.K_att_yaw = value;
    if (runtime_value(config, "control.attitude_loop.k_att_roll", "1", &value)) cfg.K_att_roll = value;
    if (runtime_value(config, "control.attitude_loop.k_att_i_pitch", "1", &value)) cfg.K_att_i_pitch = value;
    if (runtime_value(config, "control.attitude_loop.k_att_i_yaw", "1", &value)) cfg.K_att_i_yaw = value;
    if (runtime_value(config, "control.attitude_loop.k_att_i_roll", "1", &value)) cfg.K_att_i_roll = value;
    if (runtime_value(config, "control.attitude_loop.att_integrator_clamp_roll", "rad", &value)) cfg.att_integrator_clamp.x() = value;
    if (runtime_value(config, "control.attitude_loop.att_integrator_clamp_pitch", "rad", &value)) cfg.att_integrator_clamp.y() = value;
    if (runtime_value(config, "control.attitude_loop.att_integrator_clamp_yaw", "rad", &value)) cfg.att_integrator_clamp.z() = value;
    if (runtime_value(config, "control.attitude_loop.att_integrator_leak_hz", "Hz", &value)) cfg.att_integrator_leak_hz = value;
    if (runtime_value(config, "control.attitude_loop.omega_cmd_max", "rad/s", &value)) cfg.omega_cmd_max = value;
    if (runtime_value(config, "control.attitude_loop.kaw_att_back_calc_roll", "1/s", &value)) cfg.Kaw_att_back_calc.x() = value;
    if (runtime_value(config, "control.attitude_loop.kaw_att_back_calc_pitch", "1/s", &value)) cfg.Kaw_att_back_calc.y() = value;
    if (runtime_value(config, "control.attitude_loop.kaw_att_back_calc_yaw", "1/s", &value)) cfg.Kaw_att_back_calc.z() = value;
    if (runtime_value(config, "control.rate_loop.omega_lpf_alpha", "1", &value)) cfg.omega_lpf_alpha = value;
    if (runtime_value(config, "control.rate_loop.omega_lpf_cutoff_hz", "Hz", &value)) cfg.omega_lpf_cutoff_hz = value;
    if (runtime_value(config, "control.rate_loop.moment_max_roll", "N*m", &value)) cfg.moment_max.x() = value;
    if (runtime_value(config, "control.rate_loop.moment_max_pitch", "N*m", &value)) cfg.moment_max.y() = value;
    if (runtime_value(config, "control.rate_loop.moment_max_yaw", "N*m", &value)) cfg.moment_max.z() = value;
    if (runtime_value(config, "control.rate_loop.integrator_clamp_roll", "N*m", &value)) cfg.integrator_clamp.x() = value;
    if (runtime_value(config, "control.rate_loop.integrator_clamp_pitch", "N*m", &value)) cfg.integrator_clamp.y() = value;
    if (runtime_value(config, "control.rate_loop.integrator_clamp_yaw", "N*m", &value)) cfg.integrator_clamp.z() = value;
    if (runtime_value(config, "control.rate_loop.kaw_back_calc_roll", "1/s", &value)) cfg.Kaw_back_calc.x() = value;
    if (runtime_value(config, "control.rate_loop.kaw_back_calc_pitch", "1/s", &value)) cfg.Kaw_back_calc.y() = value;
    if (runtime_value(config, "control.rate_loop.kaw_back_calc_yaw", "1/s", &value)) cfg.Kaw_back_calc.z() = value;
    if (runtime_value(config, "control.alpha_auth.alpha_trim_ff_gain", "1", &value)) cfg.alpha_trim_ff_gain = value;
    if (runtime_value(config, "control.alpha_auth.alpha_ff_limit_rad", "rad", &value)) cfg.alpha_ff_limit_rad = value;
    if (runtime_value(config, "control.alpha_auth.integral_authority_qbar_coeff", "1/Pa", &value)) cfg.integral_authority_qbar_coeff = value;
    if (runtime_value(config, "control.alpha_auth.moment_max_qbar_coeff", "N*m/Pa", &value)) cfg.moment_max_qbar_coeff = value;
    if (runtime_value(config, "control.alt_hold.kp_per_qbar", "1/(m*Pa)", &value)) cfg.alt_hold_kp_per_qbar = value;
    if (runtime_value(config, "control.alt_hold.ki", "1/s", &value)) cfg.alt_hold_ki = value;
    if (runtime_value(config, "control.alt_hold.kd", "s", &value)) cfg.alt_hold_kd = value;
    if (runtime_value(config, "control.alt_hold.err_norm_scale", "m", &value)) cfg.alt_hold_err_norm_scale = value;
    if (runtime_value(config, "control.alt_hold.integral_clamp", "rad", &value)) cfg.alt_hold_integral_clamp = value;
    if (runtime_value(config, "control.alt_hold.p_term_clamp_rad", "rad", &value)) cfg.alt_hold_p_term_clamp_rad = value;
    if (runtime_value(config, "control.alt_hold.d_term_clamp_rad", "rad", &value)) cfg.alt_hold_d_term_clamp_rad = value;
    if (runtime_value(config, "control.alt_hold.k_rate_damp", "s", &value)) cfg.alt_hold_k_rate_damp = value;
    if (runtime_value(config, "control.alt_hold.rate_filter_beta", "1", &value)) cfg.alt_hold_rate_filter_beta = value;
    if (runtime_value(config, "control.alt_hold.cmd_limit_rad", "rad", &value)) cfg.alt_hold_cmd_limit_rad = value;
    if (runtime_value(config, "control.alt_hold.direct_fin_output", "bool", &value)) cfg.alt_hold_direct_fin_output = value >= 0.5;
    return cfg;
}

#if JIHAD_INCLUDE_INDI_AUTOPILOT
gnc::IndiAutopilotParams indi_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::IndiAutopilotParams cfg;
    const std::uint32_t rate = config.scheduler_rates.control_rate_hz;
    if (rate > 0) cfg.default_dt = 1.0 / static_cast<double>(rate);
    double value = 0.0;
    if (runtime_value(config, "control.indi.g_pinv_damping", "1", &value)) cfg.g_pinv_damping = value;
    if (runtime_value(config, "control.indi.omega_dot_cutoff_hz", "Hz", &value)) cfg.omega_dot_cutoff_hz = value;
    if (runtime_value(config, "control.indi.throw_on_singular_g", "bool", &value)) cfg.throw_on_singular_g = value >= 0.5;
    if (runtime_value(config, "control.indi.moment_max_roll", "N*m", &value)) cfg.moment_max.x() = value;
    if (runtime_value(config, "control.indi.moment_max_pitch", "N*m", &value)) cfg.moment_max.y() = value;
    if (runtime_value(config, "control.indi.moment_max_yaw", "N*m", &value)) cfg.moment_max.z() = value;
    return cfg;
}
#endif

std::unique_ptr<gnc::AutopilotBackend> make_passthrough_auto(const runtime::FlightRuntimeConfig&) noexcept {
    return std::unique_ptr<gnc::AutopilotBackend>(new (std::nothrow) gnc::PassthroughAutopilot());
}

#if JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
std::unique_ptr<gnc::AutopilotBackend> make_three_loop_auto(const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::ThreeLoopAutopilotParams params;
    double value = 0.0;
    if (runtime_value(config, "control.three_loop.k_a", "rad/(m/s2)", &value)) params.K_a = value;
    if (runtime_value(config, "control.three_loop.k_q", "1", &value)) params.K_q = value;
    if (runtime_value(config, "control.three_loop.k_d", "1", &value)) params.K_d = value;
    if (runtime_value(config, "control.three_loop.k_roll", "1", &value)) params.K_roll = value;
    if (runtime_value(config, "control.three_loop.moment_max.0", "N*m", &value)) params.moment_max.x() = value;
    if (runtime_value(config, "control.three_loop.moment_max.1", "N*m", &value)) params.moment_max.y() = value;
    if (runtime_value(config, "control.three_loop.moment_max.2", "N*m", &value)) params.moment_max.z() = value;
    if (runtime_value(config, "control.three_loop.t_a", "s", &value)) params.T_a = value;
    if (runtime_value(config, "control.three_loop.k_i_a", "rad*s2/m", &value)) params.K_i_a = value;
    if (runtime_value(config, "control.three_loop.accel_int_clamp", "m/s", &value)) params.accel_int_clamp = value;
    if (runtime_value(config, "control.three_loop.q_cmd_max", "rad/s", &value)) params.q_cmd_max = value;
    if (runtime_value(config, "control.three_loop.accel_authority_qbar_coeff", "(m/s2)/Pa", &value)) params.accel_authority_qbar_coeff = value;
    if (runtime_value(config, "control.three_loop.accel_authority_floor_mps2", "m/s2", &value)) params.accel_authority_floor_mps2 = value;
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::ThreeLoopAutopilot(params));
}
#endif

#if JIHAD_INCLUDE_LQR_CONTROLLER
std::unique_ptr<gnc::AutopilotBackend> make_lqr_auto(
    const runtime::FlightRuntimeConfig&) noexcept {
    // Deliberately provisional. It is published only after the exact signed
    // JGTB artifact has been verified and mounted by compose_flight_bindings.
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::LqrController());
}
#endif

#if JIHAD_INCLUDE_INDI_AUTOPILOT
std::unique_ptr<gnc::AutopilotBackend> make_indi_auto(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::IndiAutopilot(indi_params_from_runtime_config(config)));
}
#endif

#if JIHAD_INCLUDE_SLIDING_MODE_CONTROLLER
gnc::SlidingModeControllerParams smc_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::SlidingModeControllerParams cfg;
    double value = 0.0;
    if (runtime_value(config, "control.smc.k_roll", "rad/s2", &value)) cfg.K.x() = value;
    if (runtime_value(config, "control.smc.k_pitch", "rad/s2", &value)) cfg.K.y() = value;
    if (runtime_value(config, "control.smc.k_yaw", "rad/s2", &value)) cfg.K.z() = value;
    if (runtime_value(config, "control.smc.phi_roll", "rad/s", &value)) cfg.Phi.x() = value;
    if (runtime_value(config, "control.smc.phi_pitch", "rad/s", &value)) cfg.Phi.y() = value;
    if (runtime_value(config, "control.smc.phi_yaw", "rad/s", &value)) cfg.Phi.z() = value;
    if (runtime_value(config, "control.smc.eta", "1/s", &value)) cfg.eta = value;
    if (runtime_value(config, "control.smc.moment_max_roll", "N*m", &value)) cfg.moment_max.x() = value;
    if (runtime_value(config, "control.smc.moment_max_pitch", "N*m", &value)) cfg.moment_max.y() = value;
    if (runtime_value(config, "control.smc.moment_max_yaw", "N*m", &value)) cfg.moment_max.z() = value;
    return cfg;
}

std::unique_ptr<gnc::AutopilotBackend> make_sliding_mode_auto(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::SlidingModeController(
            smc_params_from_runtime_config(config)));
}
#endif

#if JIHAD_INCLUDE_LINEAR_MPC_CONTROLLER
gnc::LinearMpcParams lmpc_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    const double rate = config.scheduler_rates.control_rate_hz > 0
        ? 1.0 / static_cast<double>(config.scheduler_rates.control_rate_hz)
        : 0.01;
    auto cfg = gnc::LinearMpcParams::make_default(rate);
    double value = 0.0;
    if (runtime_value(config, "control.lmpc.attitude_integral_gain", "1", &value)) cfg.attitude_integral_gain = value;
    if (runtime_value(config, "control.lmpc.attitude_integral_clamp_roll", "rad*s", &value)) cfg.attitude_integral_clamp.x() = value;
    if (runtime_value(config, "control.lmpc.attitude_integral_clamp_pitch", "rad*s", &value)) cfg.attitude_integral_clamp.y() = value;
    if (runtime_value(config, "control.lmpc.attitude_integral_clamp_yaw", "rad*s", &value)) cfg.attitude_integral_clamp.z() = value;
    if (runtime_value(config, "control.lmpc.attitude_integral_leak_hz", "Hz", &value)) cfg.attitude_integral_leak_hz = value;
    if (runtime_value(config, "control.lmpc.qp_max_iters", "count", &value)) cfg.qp_opts.max_iters = static_cast<int>(value);
    if (runtime_value(config, "control.lmpc.qp_eps_pri", "1", &value)) cfg.qp_opts.eps_pri = value;
    if (runtime_value(config, "control.lmpc.qp_eps_dual", "1", &value)) cfg.qp_opts.eps_dual = value;
    if (runtime_value(config, "control.lmpc.qp_rho", "1", &value)) cfg.qp_opts.rho = value;
    return cfg;
}

std::unique_ptr<gnc::AutopilotBackend> make_linear_mpc_auto(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::LinearMpcController(
            lmpc_params_from_runtime_config(config)));
}
#endif

#if JIHAD_INCLUDE_H_INFINITY_CONTROLLER
std::unique_ptr<gnc::AutopilotBackend> make_h_infinity_auto(
    const runtime::FlightRuntimeConfig& config) noexcept {
    // Rule #6 / Rule #8 / Rule #13: the flight binary must NOT call the
    // design_only `make_lqg_default` (it runs DARE/LQG-LTR synthesis — lives in
    // h_infinity_controller_design.cpp, not flight-linkable). Use the noexcept
    // flight factory `make_flight_default()`, whose baked constants are the
    // bit-for-bit output of make_lqg_default(0.01, 100.0) the sim uses
    // (Rule #20/#101). J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE (2026-06-17): closes
    // the HInf undefined-reference half of the flight-bindings boot-path debt.
    //
    auto hinf_params = gnc::HInfControllerParams::make_flight_default();
    double value = 0.0;
    if (runtime_value(config, "control.h_infinity.moment_max.0", "N*m", &value)) hinf_params.moment_max.x() = value;
    if (runtime_value(config, "control.h_infinity.moment_max.1", "N*m", &value)) hinf_params.moment_max.y() = value;
    if (runtime_value(config, "control.h_infinity.moment_max.2", "N*m", &value)) hinf_params.moment_max.z() = value;
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::HInfController(std::move(hinf_params)));
}
#endif

std::unique_ptr<gnc::AutopilotBackend> make_pid_cascade_auto(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::AutopilotBackend>(
        new (std::nothrow) gnc::PIDCascadeAutopilot(pid_cascade_params_from_runtime_config(config)));
}

constexpr DispatchEntry<AutopilotCtorFn> kAutopilotTable[] = {
    {"passthrough",           &make_passthrough_auto},
#if JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
    {"three-loop",            &make_three_loop_auto},
#endif
#if JIHAD_INCLUDE_LQR_CONTROLLER
    {"lqr",                   &make_lqr_auto},
#endif
#if JIHAD_INCLUDE_INDI_AUTOPILOT
    {"dynamic-inversion",     &make_indi_auto},
#endif
#if JIHAD_INCLUDE_SLIDING_MODE_CONTROLLER
    {"sliding-mode-control",  &make_sliding_mode_auto},
#endif
#if JIHAD_INCLUDE_LINEAR_MPC_CONTROLLER
    {"linear-mpc",            &make_linear_mpc_auto},
#endif
#if JIHAD_INCLUDE_H_INFINITY_CONTROLLER
    {"h-infinity",            &make_h_infinity_auto},
#endif
    {"pid-cascade",           &make_pid_cascade_auto},
};

// ============================================================================
// Allocators — 5 entries (mirrors RUNNABLE_ALLOCATION_BACKENDS)
// ============================================================================

gnc::FinAllocatorParams fin_allocator_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::FinAllocatorParams cfg;
    if (std::isfinite(config.allocator.fin_q_dyn_floor_pa)) {
        cfg.q_dyn_floor = config.allocator.fin_q_dyn_floor_pa;
    }
    for (std::size_t index = 0u; index < 4u; ++index) {
        if (std::isfinite(config.allocator.fin_delta_trim_rad[index])) {
            cfg.delta_trim(static_cast<Eigen::Index>(index)) =
                config.allocator.fin_delta_trim_rad[index];
        }
        if (std::isfinite(config.allocator.fin_delta_scale[index])) {
            cfg.delta_scale(static_cast<Eigen::Index>(index)) =
                config.allocator.fin_delta_scale[index];
        }
    }
    return cfg;
}

gnc::TVCAllocatorParams tvc_allocator_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::TVCAllocatorParams cfg;
    if (std::isfinite(config.allocator.tvc_l_arm_m)) {
        cfg.L_tvc = config.allocator.tvc_l_arm_m;
    }
    if (std::isfinite(config.allocator.tvc_gimbal_max_rad)) {
        cfg.gimbal_max_rad = config.allocator.tvc_gimbal_max_rad;
    }
    if (std::isfinite(config.allocator.tvc_thrust_floor_n)) {
        cfg.thrust_floor = config.allocator.tvc_thrust_floor_n;
    }
    return cfg;
}

gnc::RCSAllocatorParams rcs_allocator_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::RCSAllocatorParams cfg;
    if (std::isfinite(config.allocator.rcs_moment_per_thruster_nm)) {
        cfg.moment_per_thruster_Nm =
            config.allocator.rcs_moment_per_thruster_nm;
    }
    if (std::isfinite(config.allocator.rcs_deadband_nm)) {
        cfg.deadband_Nm = config.allocator.rcs_deadband_nm;
    }
    return cfg;
}

gnc::BlenderParams blender_params_from_runtime_config(
    const runtime::FlightRuntimeConfig& config) noexcept {
    gnc::BlenderParams cfg;
    if (std::isfinite(config.allocator.blender_q_low_pa)) {
        cfg.q_low_pa = config.allocator.blender_q_low_pa;
    }
    if (std::isfinite(config.allocator.blender_q_high_pa)) {
        cfg.q_high_pa = config.allocator.blender_q_high_pa;
    }
    return cfg;
}

std::unique_ptr<gnc::ActuatorAllocator> make_ballistic_passthrough_alloc(const runtime::FlightRuntimeConfig&) noexcept {
    return std::unique_ptr<gnc::ActuatorAllocator>(
        new (std::nothrow) gnc::BallisticPassthroughAllocator(Vector4::Zero()));
}

std::unique_ptr<gnc::ActuatorAllocator> make_fins_alloc(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::ActuatorAllocator>(
        new (std::nothrow) gnc::FinAllocator(
            fin_allocator_params_from_runtime_config(config)));
}

std::unique_ptr<gnc::ActuatorAllocator> make_tvc_alloc(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::ActuatorAllocator>(
        new (std::nothrow) gnc::TVCAllocator(
            tvc_allocator_params_from_runtime_config(config)));
}

std::unique_ptr<gnc::ActuatorAllocator> make_rcs_alloc(const runtime::FlightRuntimeConfig& config) noexcept {
    return std::unique_ptr<gnc::ActuatorAllocator>(
        new (std::nothrow) gnc::RCSAllocator(
            rcs_allocator_params_from_runtime_config(config)));
}

std::unique_ptr<gnc::ActuatorAllocator> make_blended_alloc(const runtime::FlightRuntimeConfig& config) noexcept {
    // Blended needs 3 sub-allocators as shared_ptrs; each sub-allocator
    // consumes the same config-backed block the standalone ctor would.
    auto fin = std::shared_ptr<gnc::FinAllocator>(
        new (std::nothrow) gnc::FinAllocator(
            fin_allocator_params_from_runtime_config(config)));
    auto tvc = std::shared_ptr<gnc::TVCAllocator>(
        new (std::nothrow) gnc::TVCAllocator(
            tvc_allocator_params_from_runtime_config(config)));
    auto rcs = std::shared_ptr<gnc::RCSAllocator>(
        new (std::nothrow) gnc::RCSAllocator(
            rcs_allocator_params_from_runtime_config(config)));
    if (!fin || !tvc || !rcs) {
        return nullptr;  // alloc failure → caller's validator rejects
    }
    return std::unique_ptr<gnc::ActuatorAllocator>(
        new (std::nothrow) gnc::BlendedAllocator(
            fin, tvc, rcs, blender_params_from_runtime_config(config)));
}

constexpr DispatchEntry<AllocatorCtorFn> kAllocatorTable[] = {
    {"ballistic-passthrough", &make_ballistic_passthrough_alloc},
    {"fins",                  &make_fins_alloc},
    {"tvc",                   &make_tvc_alloc},
    {"rcs",                   &make_rcs_alloc},
    {"blended",               &make_blended_alloc},
};

// J-RULE112.TRUTH-SCALAR-LEAK (Rule #112 + Rule #13, Finding F2). True for
// allocators whose control law divides by `nav.thrust` (thrust-vectored
// steering): `tvc` gimbals the nozzle (denominator T·L_tvc) and `blended`
// schedules a TVC sub-allocator at low dynamic pressure. On the sensor-only
// flight target `NavState::thrust` is structurally unavailable (no thrust
// channel on `FlightNavInput`; `update_flight()` never fills it), so these
// allocators read a silent 0.0 and stall below `thrust_floor`. The board
// must refuse to arm them until a real thrust source is wired. Fin / RCS /
// ballistic-passthrough allocators never read `nav.thrust`.
[[nodiscard]] bool allocator_needs_thrust_source(const char* id) noexcept {
    return id != nullptr &&
           (std::strcmp(id, "tvc") == 0 || std::strcmp(id, "blended") == 0);
}

// ============================================================================
// Dispatch helpers
// ============================================================================

// Look up `id` in `table[N]`. Returns the ctor function pointer on a
// hit, nullptr on miss. A required-backend miss fails closed.
template <typename CtorFnT, std::size_t N>
CtorFnT lookup(const DispatchEntry<CtorFnT> (&table)[N], const char* id) noexcept {
    if (id == nullptr) {
        return nullptr;
    }
    for (std::size_t i = 0; i < N; ++i) {
        if (std::strcmp(id, table[i].id) == 0) {
            return table[i].ctor;
        }
    }
    return nullptr;
}

std::unique_ptr<gnc::GuidanceLaw> make_guidance_law(
    const char*             id,
    const runtime::FlightRuntimeConfig&  config) noexcept {
    if (auto ctor = lookup(kGuidanceTable, id)) {
        return ctor(config);
    }
    return nullptr;
}

// Copy `src` (NUL-terminated, ≤ kBackendIdCap-1 bytes) into the
// caller's char[kBackendIdCap] buffer. Package semantic decoding already
// validates these identifiers; this remains defense-in-depth.
//
// Hand-written copy (not std::strncpy) to dodge the GCC -Wstringop-
// truncation pedantic warning on the (correct + defensive) NUL pad —
// the warning fires because GCC can't prove the input is shorter than
// the dest, even though `validate_backend_id` guarantees it.
template <std::size_t Capacity>
void copy_backend_id(char (&dst)[Capacity], const char* src) noexcept {
    std::size_t i = 0;
    for (; i + 1 < Capacity && src[i] != '\0'; ++i) {
        dst[i] = src[i];
    }
    dst[i] = '\0';
}

// ============================================================================
// J-SEEKER-ACTIVATION — FlightGncPackage seeker dispatch → HAL driver
// ============================================================================

// The platform the registry dispatches the seeker driver for. The board
// BSP macros pick the silicon family; the host / board-less link target
// uses MOCK so a host unit test can register an explicit test factory and
// exercise the dispatch path.
#if defined(JIHAD_BOARD_PIXHAWK_6X) || defined(JIHAD_BOARD_MICOAIR_H743) ||    \
    defined(JIHAD_BOARD_MPILOT_H753)
constexpr hal::PlatformId kSeekerPlatform = hal::PlatformId::STM32_H7;
#else
constexpr hal::PlatformId kSeekerPlatform = hal::PlatformId::MOCK;
#endif

// ── Real seeker-driver registration (J-PIPELINE.E2E.23.4.SEEKER-ARM-REGISTRATION)
// Board-only: the HAL registry used to link empty, so create_seeker() always
// returned nullptr for every package requesting a seeker. Register
// the REAL gimbal-IR serial driver into the registry on the flight image. This
// is board-only by design (Rule #6): in the host/sim build the seeker is a
// design-only sensor MODEL, exactly like the IMU (board = bmi088 driver, host =
// ImuModel), so the host build neither references nor links the gimbal driver.
//
// The SeekerFactory is zero-arg, so the factory pulls the seeker UART from the
// board accessor: when a BSP pin-maps a seeker serial, board_accessors::
// seeker_serial() returns a live ISerial* and create_seeker yields a real
// GimbalIrSerialDriver. mPilot-H753 supplies that accessor from its optional
// UART8/P6 installation endpoint; boards without a selected physical endpoint
// retain the weak nullptr default and fail visibly. No fake and no stub is
// substituted for a missing transport.
// J-PIPELINE.E2E.24.1 — board-only AND seeker-IR-selected. A package slice
// whose seeker is not IR passes -DJIHAD_INCLUDE_SEEKER_IR=0: the registration
// (the sole reference to GimbalIrSerialDriver) drops, so --gc-sections removes
// the whole jihad_drv_gimbal_ir_serial library from the image.
#if (defined(JIHAD_BOARD_PIXHAWK_6X) || defined(JIHAD_BOARD_MICOAIR_H743) ||  \
     defined(JIHAD_BOARD_MPILOT_H753)) && JIHAD_INCLUDE_SEEKER_IR
std::unique_ptr<hal::ISeeker> make_gimbal_ir_seeker() noexcept {
    hal::ISerial* serial = board_accessors::seeker_serial();
    if (serial == nullptr) {
        return nullptr;  // no selected/live seeker UART on this board (Rule #13)
    }
    return std::unique_ptr<hal::ISeeker>(
        new (std::nothrow) ::jihad::drivers::seeker::gimbal_ir_serial::
            GimbalIrSerialDriver(
                serial,
                ::jihad::drivers::seeker::gimbal_ir_serial::GimbalIrSerialConfig{}));
}

// Static-init registrar — runs before main() (HalDriverRegistry::instance() is a
// function-local Meyers singleton, so this is init-order-safe). After it, a
// FlightGncPackage with seeker.kind="IR" resolves driver id "gimbal_ir_serial" and finds
// a registered factory; the only remaining gap is the physical seeker UART.
const bool g_gimbal_ir_seeker_registered =
    hal::HalDriverRegistry::instance().register_seeker(
        "gimbal_ir_serial", kSeekerPlatform, &make_gimbal_ir_seeker);
#endif  // board build && seeker IR selected

// Map the qualified FlightGncPackage seeker kind to the HAL driver id in the
// HalDriverRegistry. IR has a direct MCU driver. Optical retains the catalog
// identity `rpi_camera_v3`, but deliberately has no STM32 registration: a CSI-2
// camera needs a Linux/libcamera companion and a separately implemented LOS
// bridge. RF_active / RF_semi_active / Multispectral have no driver. In every
// unsupported case `dispatch_seeker` records `seeker_dispatch_missing`
// (Rule #13); no synthetic measurement is substituted.
struct SeekerKindEntry {
    const char* kind;       // FlightGncPackage seeker kind
    const char* driver_id;  // HAL registry driver id, or nullptr if none
};

constexpr SeekerKindEntry kSeekerKindTable[] = {
    {"IR",             "gimbal_ir_serial"},
    {"Optical",        "rpi_camera_v3"},
    {"RF_active",      nullptr},
    {"RF_semi_active", nullptr},
    {"Multispectral",  nullptr},
};

// Resolve a qualified package seeker kind → HAL driver id. Returns nullptr when the
// kind is empty (no seeker) OR unknown OR has no driver yet.
const char* seeker_driver_id_for_kind(const char* kind) noexcept {
    if (kind == nullptr || kind[0] == '\0') {
        return nullptr;  // package carries no seeker
    }
    for (const auto& e : kSeekerKindTable) {
        if (std::strcmp(kind, e.kind) == 0) {
            return e.driver_id;  // may be nullptr (kind known, no driver)
        }
    }
    return nullptr;  // unknown kind
}

// SeekerSourceAdapter — wraps a `hal::ISeeker` driver as a runtime
// `ISeekerSource`, translating `hal::SeekerFrame` → `SeekerMeasurement`.
// This is the HAL↔runtime boundary (the same role the IMU source adapter
// plays); it lets the runtime flight task stay free of any HAL include.
// `latest()` is hot-path safe: O(1), allocation-free, noexcept.
class SeekerSourceAdapter final : public runtime::ISeekerSource {
public:
    explicit SeekerSourceAdapter(hal::ISeeker* driver) noexcept
        : driver_(driver) {}

    runtime::SeekerMeasurement latest() noexcept override {
        runtime::SeekerMeasurement m;
        if (driver_ == nullptr) {
            return m;  // valid=false
        }
        const hal::SeekerFrame f = driver_->read();
        m.t                 = static_cast<Scalar>(f.timestamp_us) * Scalar{1e-6};
        m.los_az_rad        = f.los_az_rad;
        m.los_el_rad        = f.los_el_rad;
        m.los_az_rate_rad_s = f.los_az_rate_rad_s;
        m.los_el_rate_rad_s = f.los_el_rate_rad_s;
        m.range_m           = f.range_m;
        m.range_valid       = f.range_valid;
        m.lock              = f.lock;
        // A frame is usable once the driver has initialised (status OK).
        m.valid             = (f.status == hal::HalStatus::OK);
        return m;
    }

private:
    hal::ISeeker* driver_;  // non-owning; owned by FlightBindingsOwnership
};

}  // anonymous namespace

int FlightBindingsOwnership::populated_count() const noexcept {
    int n = 0;
    if (bindings.nav            != nullptr) ++n;
    if (bindings.guidance       != nullptr) ++n;
    if (bindings.autopilot      != nullptr) ++n;
    if (bindings.allocator      != nullptr) ++n;
    if (bindings.imu            != nullptr) ++n;
    if (bindings.actuator_sink  != nullptr) ++n;
    return n;
}

namespace {

bool map_guidance_guard(const char* value, std::uint8_t* output) noexcept;
bool map_contract_ordinal(const char* value, const char* const* names,
                          std::size_t count, std::uint8_t* output) noexcept;
bool text_is(const char* value, const char* expected) noexcept;

const char* canonical_control_backend_id(const char* source) noexcept {
    return source != nullptr && std::strcmp(source, "pid") == 0
        ? "pid-cascade"
        : source;
}

runtime::ServoActuatorLimits servo_limits_from_runtime(
    const runtime::FlightRuntimeConfig& config) noexcept {
    runtime::ServoActuatorLimits limits;
    const auto& actuator = config.actuators;
    const bool has_min = std::isfinite(actuator.fin_servo_delta_min_rad);
    const bool has_max = std::isfinite(actuator.fin_servo_delta_max_rad);
    if (has_min && has_max &&
        actuator.fin_servo_delta_min_rad <=
            actuator.fin_servo_delta_max_rad) {
        limits.delta_min_rad = actuator.fin_servo_delta_min_rad;
        limits.delta_max_rad = actuator.fin_servo_delta_max_rad;
    } else if (has_min && !has_max) {
        limits.delta_min_rad = actuator.fin_servo_delta_min_rad;
    } else if (has_max && !has_min) {
        limits.delta_max_rad = actuator.fin_servo_delta_max_rad;
    }
    if (std::isfinite(actuator.fin_servo_rate_max_rad_s) &&
        actuator.fin_servo_rate_max_rad_s > Scalar{0}) {
        limits.rate_max_rad_s = actuator.fin_servo_rate_max_rad_s;
    }
    return limits;
}

bool signed_digest_matches(
    const char* expected_hex,
    const std::uint8_t actual[32]) noexcept {
    if (expected_hex == nullptr || actual == nullptr) return false;
    std::uint8_t difference = 0u;
    for (std::size_t index = 0u; index < 32u; ++index) {
        const char high = expected_hex[index * 2u];
        const char low = expected_hex[index * 2u + 1u];
        const auto nibble = [](char value, std::uint8_t* output) noexcept {
            if (value >= '0' && value <= '9') {
                *output = static_cast<std::uint8_t>(value - '0');
                return true;
            }
            if (value >= 'a' && value <= 'f') {
                *output = static_cast<std::uint8_t>(value - 'a' + 10);
                return true;
            }
            return false;
        };
        std::uint8_t high_nibble = 0u;
        std::uint8_t low_nibble = 0u;
        if (!nibble(high, &high_nibble) || !nibble(low, &low_nibble)) {
            return false;
        }
        difference |= static_cast<std::uint8_t>(
            actual[index] ^
            static_cast<std::uint8_t>((high_nibble << 4u) | low_nibble));
    }
    return difference == 0u && expected_hex[64] == '\0';
}

bool signed_artifact_evidence_matches(
    const runtime::FlightGainScheduleArtifact& artifact,
    const runtime::GainTableLoadReport& report) noexcept {
    return report.artifact_byte_length == artifact.byte_length &&
           signed_digest_matches(artifact.sha256, report.artifact_sha256);
}

bool schedule_timing_matches(
    const runtime::FlightGncRuntimePackage& package,
    const runtime::FlightRuntimeConfig& config) noexcept {
    const auto rate = config.scheduler_rates.control_rate_hz;
    return rate > 0u && package.gain_schedule_artifact.present &&
           std::isfinite(package.gain_schedule_artifact.design_dt_s) &&
           std::abs(package.gain_schedule_artifact.design_dt_s -
                    (1.0 / static_cast<double>(rate))) <= 1.0e-12;
}

#if JIHAD_INCLUDE_LQR_CONTROLLER
bool mount_lqr_gain_schedule(
    gnc::LqrController* controller,
    const jihad::control::GainTableView& view,
    int* installed_count) noexcept {
    if (controller == nullptr || installed_count == nullptr ||
        view.header == nullptr || view.anchors == nullptr) return false;
    const std::uint32_t mach_count = view.header->mach_count;
    const std::uint32_t altitude_count = view.header->altitude_count;
    const std::uint64_t expected =
        static_cast<std::uint64_t>(mach_count) * altitude_count;
    if (mach_count == 0u || altitude_count == 0u ||
        expected != view.header->anchor_count ||
        expected > static_cast<std::uint64_t>(
            std::numeric_limits<int>::max())) return false;

    if (gnc::LqrController::load_from_table(view, 0u, controller) !=
        gnc::LqrError::Ok) return false;
    gnc::LqrController scratch;
    for (std::uint32_t index = 1u; index < view.header->anchor_count; ++index) {
        if (gnc::LqrController::load_from_table(view, index, &scratch) !=
            gnc::LqrError::Ok) return false;
    }

    std::vector<Scalar> mach_axis;
    std::vector<Scalar> altitude_axis;
    std::vector<gnc::LqrSchedule2DPoint> anchors;
    mach_axis.reserve(mach_count);
    altitude_axis.reserve(altitude_count);
    anchors.reserve(static_cast<std::size_t>(expected));
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        mach_axis.push_back(view.anchors[mach * altitude_count].mach);
    }
    for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
        altitude_axis.push_back(view.anchors[altitude].altitude_m);
    }
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
            const auto& source = view.anchors[mach * altitude_count + altitude];
            if (source.mach != mach_axis[mach] ||
                source.altitude_m != altitude_axis[altitude]) return false;
            gnc::LqrSchedule2DPoint point;
            point.mach = source.mach;
            point.altitude_m = source.altitude_m;
            point.K.resize(jihad::control::GAIN_TABLE_INPUT_DIM,
                           jihad::control::GAIN_TABLE_STATE_DIM);
            for (int row = 0; row < jihad::control::GAIN_TABLE_INPUT_DIM; ++row) {
                for (int column = 0;
                     column < jihad::control::GAIN_TABLE_STATE_DIM; ++column) {
                    point.K(row, column) = source.K[row][column];
                }
            }
            point.moment_max = Vector3{
                source.moment_max_nm[0], source.moment_max_nm[1],
                source.moment_max_nm[2]};
            anchors.push_back(std::move(point));
        }
    }
    gnc::LqrScheduler2D schedule;
    if (gnc::LqrScheduler2D::try_from_points(
            std::move(mach_axis), std::move(altitude_axis),
            std::move(anchors), &schedule) != gnc::LqrError::Ok) return false;
    controller->set_schedule(std::move(schedule));
    if (!controller->scheduling_active()) return false;
    *installed_count = static_cast<int>(expected);
    return true;
}
#endif

#if JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
bool mount_three_loop_gain_schedule(
    gnc::ThreeLoopAutopilot* controller,
    const jihad::control::ThreeLoopGainTableView& view,
    int* installed_count) noexcept {
    if (controller == nullptr || installed_count == nullptr ||
        view.header == nullptr || view.anchors == nullptr) return false;
    const std::uint32_t mach_count = view.header->mach_count;
    const std::uint32_t altitude_count = view.header->altitude_count;
    const std::uint64_t expected =
        static_cast<std::uint64_t>(mach_count) * altitude_count;
    if (mach_count == 0u || altitude_count == 0u ||
        expected != view.header->anchor_count ||
        expected > static_cast<std::uint64_t>(
            std::numeric_limits<int>::max())) return false;
    std::vector<Scalar> mach_axis;
    std::vector<Scalar> altitude_axis;
    std::vector<gnc::ThreeLoopSchedulePoint> anchors;
    mach_axis.reserve(mach_count);
    altitude_axis.reserve(altitude_count);
    anchors.reserve(static_cast<std::size_t>(expected));
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        mach_axis.push_back(view.anchors[mach * altitude_count].mach);
    }
    for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
        altitude_axis.push_back(view.anchors[altitude].altitude_m);
    }
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
            const auto& source = view.anchors[mach * altitude_count + altitude];
            if (source.mach != mach_axis[mach] ||
                source.altitude_m != altitude_axis[altitude]) return false;
            gnc::ThreeLoopSchedulePoint point;
            point.mach = source.mach;
            point.altitude_m = source.altitude_m;
            point.k_a = source.k_a;
            point.k_q = source.k_q;
            point.k_d = source.k_d;
            point.k_roll = source.k_roll;
            point.moment_max = Vector3{source.moment_max[0],
                                       source.moment_max[1],
                                       source.moment_max[2]};
            anchors.push_back(std::move(point));
        }
    }
    gnc::ThreeLoopScheduler schedule;
    if (gnc::ThreeLoopScheduler::try_from_points(
            std::move(mach_axis), std::move(altitude_axis),
            std::move(anchors), &schedule) != gnc::LqrError::Ok) return false;
    controller->set_schedule(std::move(schedule));
    if (!controller->scheduling_active()) return false;
    *installed_count = static_cast<int>(expected);
    return true;
}

bool mount_q_normalised_three_loop_gain_schedule(
    gnc::ThreeLoopAutopilot* controller,
    const jihad::control::QNormalisedThreeLoopGainTableView& view,
    int* installed_count) noexcept {
    if (controller == nullptr || installed_count == nullptr ||
        view.header == nullptr || view.anchors == nullptr) return false;
    const std::uint32_t mach_count = view.header->mach_count;
    const std::uint32_t altitude_count = view.header->altitude_count;
    const std::uint64_t expected =
        static_cast<std::uint64_t>(mach_count) * altitude_count;
    if (mach_count == 0u || altitude_count == 0u ||
        expected != view.header->anchor_count ||
        expected > static_cast<std::uint64_t>(
            std::numeric_limits<int>::max())) return false;
    std::vector<Scalar> mach_axis;
    std::vector<Scalar> altitude_axis;
    std::vector<gnc::QNormalisedThreeLoopAnchor> anchors;
    mach_axis.reserve(mach_count);
    altitude_axis.reserve(altitude_count);
    anchors.reserve(static_cast<std::size_t>(expected));
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        mach_axis.push_back(view.anchors[mach * altitude_count].mach);
    }
    for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
        altitude_axis.push_back(view.anchors[altitude].altitude_m);
    }
    for (std::uint32_t mach = 0u; mach < mach_count; ++mach) {
        for (std::uint32_t altitude = 0u; altitude < altitude_count; ++altitude) {
            const auto& source = view.anchors[mach * altitude_count + altitude];
            if (source.mach != mach_axis[mach] ||
                source.altitude_m != altitude_axis[altitude]) return false;
            gnc::QNormalisedThreeLoopAnchor point;
            point.mach = source.mach;
            point.altitude_m = source.altitude_m;
            point.k_a_star = source.k_a_star;
            point.k_q_star = source.k_q_star;
            point.k_d_star = source.k_d_star;
            point.k_roll_star = source.k_roll_star;
            point.moment_max_star = Vector3{source.moment_max_star[0],
                                            source.moment_max_star[1],
                                            source.moment_max_star[2]};
            anchors.push_back(std::move(point));
        }
    }
    gnc::QNormalisedThreeLoopScheduler schedule;
    if (gnc::QNormalisedThreeLoopScheduler::try_from_points(
            std::move(mach_axis), std::move(altitude_axis),
            std::move(anchors), &schedule) != gnc::LqrError::Ok) return false;
    controller->set_schedule_q_normalised(std::move(schedule));
    if (!controller->q_normalised_scheduling_active()) return false;
    *installed_count = static_cast<int>(expected);
    return true;
}
#endif

GainScheduleBindStatus bind_signed_gain_schedule(
    const runtime::FlightGncRuntimePackage& package,
    const runtime::FlightRuntimeConfig& config,
    gnc::AutopilotBackend* autopilot,
    int* installed_count) noexcept {
    if (installed_count == nullptr) return GainScheduleBindStatus::ScheduleRejected;
    *installed_count = 0;
    const bool lqr_selected = text_is(package.control_id, "lqr");
    const bool three_loop_selected = text_is(package.control_id, "three-loop");
    const bool enabled_authored = std::isfinite(config.gain_schedule_enabled);
    const bool enabled = enabled_authored && config.gain_schedule_enabled >= 0.5;
    if (!package.gain_schedule_artifact.present) {
        return lqr_selected || enabled
            ? GainScheduleBindStatus::Missing
            : GainScheduleBindStatus::NotRequested;
    }
    if ((enabled_authored && !enabled) ||
        (!lqr_selected && !three_loop_selected) || autopilot == nullptr) {
        return GainScheduleBindStatus::BackendMismatch;
    }
    if (!schedule_timing_matches(package, config)) {
        return GainScheduleBindStatus::TimingRejected;
    }

    runtime::GainTableLoadReport report{};
    runtime::GainTableLoadStatus load_status =
        runtime::GainTableLoadStatus::EmptyInput;
    bool mounted = false;
    if (package.gain_schedule_artifact.format ==
        runtime::FlightGainScheduleFormat::Jgtb) {
        if (!lqr_selected) return GainScheduleBindStatus::FormatMismatch;
#if JIHAD_INCLUDE_LQR_CONTROLLER
        jihad::control::GainTableView view{};
        load_status = runtime::load_gain_table_from_flash_exact(
            package.gain_schedule_artifact.byte_length, &view, &report);
        if (load_status == runtime::GainTableLoadStatus::Ok) {
            if (!signed_artifact_evidence_matches(
                    package.gain_schedule_artifact, report)) {
                return GainScheduleBindStatus::DigestRejected;
            }
            if (!std::isfinite(view.header->design_dt_s) ||
                std::abs(view.header->design_dt_s -
                         package.gain_schedule_artifact.design_dt_s) > 1.0e-12) {
                return GainScheduleBindStatus::TimingRejected;
            }
            mounted = mount_lqr_gain_schedule(
                static_cast<gnc::LqrController*>(autopilot), view,
                installed_count);
        }
#else
        return GainScheduleBindStatus::BackendMismatch;
#endif
    } else if (package.gain_schedule_artifact.format ==
               runtime::FlightGainScheduleFormat::Jtls) {
        if (!three_loop_selected) return GainScheduleBindStatus::FormatMismatch;
#if JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
        jihad::control::ThreeLoopGainTableView view{};
        load_status = runtime::load_three_loop_gain_table_from_flash_exact(
            package.gain_schedule_artifact.byte_length, &view, &report);
        if (load_status == runtime::GainTableLoadStatus::Ok) {
            if (!signed_artifact_evidence_matches(
                    package.gain_schedule_artifact, report)) {
                return GainScheduleBindStatus::DigestRejected;
            }
            mounted = mount_three_loop_gain_schedule(
                static_cast<gnc::ThreeLoopAutopilot*>(autopilot), view,
                installed_count);
        }
#else
        return GainScheduleBindStatus::BackendMismatch;
#endif
    } else {
        if (!three_loop_selected) return GainScheduleBindStatus::FormatMismatch;
#if JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT
        jihad::control::QNormalisedThreeLoopGainTableView view{};
        load_status =
            runtime::load_q_normalised_three_loop_gain_table_from_flash_exact(
                package.gain_schedule_artifact.byte_length, &view, &report);
        if (load_status == runtime::GainTableLoadStatus::Ok) {
            if (!signed_artifact_evidence_matches(
                    package.gain_schedule_artifact, report)) {
                return GainScheduleBindStatus::DigestRejected;
            }
            mounted = mount_q_normalised_three_loop_gain_schedule(
                static_cast<gnc::ThreeLoopAutopilot*>(autopilot), view,
                installed_count);
        }
#else
        return GainScheduleBindStatus::BackendMismatch;
#endif
    }
    if (load_status == runtime::GainTableLoadStatus::LengthMismatch) {
        return GainScheduleBindStatus::LengthRejected;
    }
    if (load_status == runtime::GainTableLoadStatus::BadMagic) {
        return GainScheduleBindStatus::FormatMismatch;
    }
    if (load_status != runtime::GainTableLoadStatus::Ok) {
        return GainScheduleBindStatus::TableRejected;
    }
    return mounted ? GainScheduleBindStatus::Ready
                   : GainScheduleBindStatus::ScheduleRejected;
}

FlightBindingsOwnership compose_flight_bindings(
    const runtime::FlightGncRuntimePackage& gnc_package,
    const runtime::FlightRuntimeConfig& config) noexcept
{
    FlightBindingsOwnership owned;
    owned.dispatch_report.fallback_count = 0;

    // ── Nav dispatch ───────────────────────────────────────────────
    if (auto ctor = lookup(kNavTable, gnc_package.navigation_id)) {
        owned.nav = ctor(config);
        copy_backend_id(owned.dispatch_report.nav_id, gnc_package.navigation_id);
    }
    if (owned.nav == nullptr) {
        // J-PIPELINE.E2E.8.1 (Gap #7, Rule #101) — FAIL-LOUD, no fallback.
        // Nav is the one axis where a silent substitution is catastrophic:
        // A `truth` substitution would run on a perfect-state oracle that
        // does not exist on real silicon. On a miss
        // (unknown id OR a sim-only `truth`/`noisy` id the board refuses)
        // we leave `nav` null + record the rejected id; the binding stays
        // empty so `register_flight_tasks` refuses to arm (Rule #13 fail-
        // loud) instead of flying blind on garbage state.
        copy_backend_id(owned.dispatch_report.nav_id, gnc_package.navigation_id);
        ++owned.dispatch_report.fallback_count;
    }
    owned.bindings.nav = owned.nav.get();

    // J-PIPELINE.E2E.8.2 (Gap #1, Rule #101) — carry the operator's per-phase
    // aiding-sensor matrix (Stage 3.1) into the flight loop so the nav task
    // gates GPS/baro/mag per flight phase exactly as the sim ClosedLoopRunner
    // does (Rule #23). The package compiler supplies the complete matrix.
    owned.bindings.sensor_phase_matrix = config.sensor_phase_matrix;
    owned.bindings.scheduler_rates = config.scheduler_rates;
    owned.bindings.control_not_before_s =
        std::isfinite(config.control_start_delay_s) &&
                config.control_start_delay_s >= Scalar{0}
            ? config.control_start_delay_s
            : Scalar{0};

    // ── Guidance dispatch ──────────────────────────────────────────
    // FlightGncPackage carries the qualified guidance program consumed here.
    //
    // The segment cap is one SSOT: the wire POD array size MUST equal the core
    // sequencer's fixed-capacity array, or a long program would overrun.
    static_assert(runtime::kMaxFlightGncGuidanceSegments ==
                      gnc::kMaxGuidanceSegments,
                  "guidance program segment cap drifted between the signed "
                  "FlightGnc package and the core "
                  "sequencer (gnc::kMaxGuidanceSegments) — Rule #21 / #24.");
    if (gnc_package.guidance_segment_count > 0u) {
        // Boot-time construction (not the tick loop). `new (std::nothrow)`
        // keeps OOM non-throwing (-fno-exceptions); a null program fails
        // closed in the shared null check below.
        std::unique_ptr<gnc::GuidanceProgramGuidance> program(
            new (std::nothrow) gnc::GuidanceProgramGuidance());
        if (program != nullptr) {
            const std::size_t n = gnc_package.guidance_segment_count;
            // J-FIX-AUDIT-2026-06-29 (Rule #101 + Rule #13 fail-closed, Finding
            // #10): a per-phase program is only as valid as its weakest segment.
            // An unknown segment law id MUST NOT silently become passthrough —
            // that flies THAT phase open-loop under a cert-approved program. If
            // ANY segment fails to build, abandon the whole program (leave
            // guidance null) and record the FAILING segment id so
            // register_flight_tasks refuses to arm. A deliberate "passthrough"
            // segment is in kGuidanceTable and builds normally — only a typo /
            // cert-chain mismatch / OOM reaches the null branch.
            bool program_ok = true;
            static constexpr const char* kEpochs[] = {
                "law_default", "mission_start", "launch", "segment_entry"};
            static constexpr const char* kPreactivation[] = {
                "law_default", "none", "initialize_only", "full_state_evolution"};
            static constexpr const char* kReset[] = {
                "law_default", "mission_start", "segment_entry"};
            for (std::size_t i = 0u; i < n; ++i) {
                const runtime::FlightGuidanceSegment& seg =
                    gnc_package.guidance_program[i];
                std::uint8_t guard = 0u;
                std::uint8_t epoch = 0u;
                std::uint8_t preactivation = 0u;
                std::uint8_t reset = 0u;
                if (!map_guidance_guard(seg.guard_id, &guard) ||
                    !map_contract_ordinal(seg.reference_epoch, kEpochs,
                                          sizeof(kEpochs) / sizeof(kEpochs[0]),
                                          &epoch) ||
                    !map_contract_ordinal(
                        seg.preactivation_policy, kPreactivation,
                        sizeof(kPreactivation) / sizeof(kPreactivation[0]),
                        &preactivation) ||
                    !map_contract_ordinal(seg.reset_policy, kReset,
                                          sizeof(kReset) / sizeof(kReset[0]),
                                          &reset)) {
                    program_ok = false;
                    copy_backend_id(owned.dispatch_report.guidance_id,
                                    seg.law_id);
                    break;
                }
                // Each segment law uses the SAME kGuidanceTable dispatch as the
                // single-law path (Rule #23). unique_ptr → shared_ptr at boot
                // (the sequencer owns its laws via shared_ptr, matching the sim
                // pybind path).
                std::shared_ptr<gnc::GuidanceLaw> law =
                    make_guidance_law(seg.law_id, config);
                if (law == nullptr) {
                    program_ok = false;
                    copy_backend_id(owned.dispatch_report.guidance_id,
                                    seg.law_id);
                    break;
                }
                if (!program->add_segment_with_contract(
                        static_cast<gnc::GuidanceGuard>(guard),
                        seg.has_guard_value
                            ? seg.guard_value
                            : std::numeric_limits<Scalar>::quiet_NaN(),
                        static_cast<gnc::GuidanceReferenceEpoch>(
                            epoch),
                        static_cast<gnc::GuidancePreactivationPolicy>(
                            preactivation),
                        static_cast<gnc::GuidanceResetPolicy>(reset),
                        seg.guard_dwell_s,
                        seg.crossfade_handoff
                            ? gnc::GuidanceHandoffKind::Crossfade
                            : gnc::GuidanceHandoffKind::Immediate,
                        seg.handoff_duration_s,
                        seg.handoff_slew_rate_mps3, std::move(law))) {
                    // Invalid enum/bounds or a lifecycle contract that does
                    // not match the selected law is package corruption, not
                    // permission to fly a different state machine.
                    program_ok = false;
                    copy_backend_id(owned.dispatch_report.guidance_id,
                                    seg.law_id);
                    break;
                }
            }
            if (program_ok) {
                owned.guidance = std::move(program);
                copy_backend_id(owned.dispatch_report.guidance_id,
                                "guidance_program");
            }
            // program_ok == false → owned.guidance stays null; the shared null
            // check below records the failing segment id (already stamped) and
            // bumps fallback_count.
        }
    }
    if (owned.guidance == nullptr) {
        // J-FIX-AUDIT-2026-06-29 (Rule #101 + Rule #13 fail-closed, Finding
        // #10): an unknown / unbuildable guidance id must NOT silently become
        // passthrough — that would fly the board OPEN-LOOP under a package the
        // cert chain approved for a real law. Mirror the nav axis: leave
        // guidance null + record the REQUESTED id so register_flight_tasks
        // refuses to arm (Rule #13). A deliberate "passthrough" selection
        // builds above (it is in kGuidanceTable) and never reaches here; only
        // an unknown id (typo / cert-chain mismatch) or an OOM lands at this
        // point — both must fail loud, not substitute open-loop guidance.
        //
        // The program path (segment_count > 0) already stamped the FAILING
        // segment id above; a program allocation failure stamps its first
        // qualified segment for diagnosis.
        if (owned.dispatch_report.guidance_id[0] == '\0') {
            copy_backend_id(owned.dispatch_report.guidance_id,
                            gnc_package.guidance_program[0].law_id);
        }
        ++owned.dispatch_report.fallback_count;
    }
    owned.bindings.guidance = owned.guidance.get();

    // ── Autopilot dispatch ─────────────────────────────────────────
    const char* const control_id =
        canonical_control_backend_id(gnc_package.control_id);
    if (auto ctor = lookup(kAutopilotTable, control_id)) {
        owned.autopilot = ctor(config);
        copy_backend_id(owned.dispatch_report.autopilot_id, control_id);
    }
    if (owned.autopilot == nullptr) {
        // J-FIX-AUDIT-2026-06-29 (Rule #101 + Rule #13 fail-closed, Finding
        // #10): an unknown / unbuildable control id must NOT silently become
        // passthrough (zero control authority) — that flies the board
        // open-loop. Mirror nav: leave autopilot null + record the REQUESTED
        // id so register_flight_tasks refuses to arm. A deliberate
        // "passthrough" selection builds above and never reaches here.
        copy_backend_id(owned.dispatch_report.autopilot_id,
                        control_id);
        ++owned.dispatch_report.fallback_count;
    }
    if (owned.autopilot != nullptr) {
        owned.dispatch_report.gain_schedule_status = bind_signed_gain_schedule(
            gnc_package, config, owned.autopilot.get(),
            &owned.dispatch_report.gain_schedule_anchor_count);
        if (owned.dispatch_report.gain_schedule_blocks_arming()) {
            owned.autopilot.reset();
            ++owned.dispatch_report.fallback_count;
        }
    }
    owned.bindings.autopilot = owned.autopilot.get();

    // ── Allocator dispatch ─────────────────────────────────────────
    if (auto ctor = lookup(kAllocatorTable, gnc_package.allocation_id)) {
        owned.allocator = ctor(config);
        copy_backend_id(owned.dispatch_report.allocator_id, gnc_package.allocation_id);
    }
    if (owned.allocator == nullptr) {
        // J-FIX-AUDIT-2026-06-29 (Rule #101 + Rule #13 fail-closed, Finding
        // #10): an unknown / unbuildable allocator id must NOT silently become
        // ballistic-passthrough (zero actuator authority) — that flies the
        // board open-loop. Mirror nav: leave allocator null + record the
        // REQUESTED id so register_flight_tasks refuses to arm. A deliberate
        // "ballistic-passthrough" selection builds above and never reaches here.
        copy_backend_id(owned.dispatch_report.allocator_id,
                        gnc_package.allocation_id);
        ++owned.dispatch_report.fallback_count;
    }
    owned.bindings.allocator = owned.allocator.get();

    // ── Thrust-source availability gate (Rule #112 + Rule #13, F2) ──
    // A `tvc` / `blended` allocator steers by gimballing thrust and divides
    // by `nav.thrust`. That scalar is a simulation oracle: the sim feeds
    // real plant thrust, but the sensor-only board has no thrust channel so
    // `update_flight()` leaves `NavState::thrust` at a silent 0.0 →
    // permanently sub-floor → dead gimbal, open-loop on the primary
    // actuator, while every sim check looked green. Refuse to arm until a
    // real thrust source is wired (MOCK_DEBT::flight-thrust-source-
    // feedforward). We key off the BUILT id so an OOM fallback is judged on
    // what was actually installed. Fin / RCS / ballistic-passthrough leave
    // this false.
    if (allocator_needs_thrust_source(owned.dispatch_report.allocator_id)) {
        owned.dispatch_report.thrust_source_unavailable = true;
    }

    // ── IMU source(s) + voter ─────────────────────────────────────
    // Board BSP owns the lifetime; we just read the published pointer.
    // On unsupported/generic host targets these resolve to nullptr, so
    // register_flight_tasks rejects with a clear missing-binding diagnostic.
    owned.bindings.imu     = board_accessors::imu_source_a();
    owned.bindings.imu_b   = board_accessors::imu_source_b();
    owned.bindings.imu_c   = board_accessors::imu_source_c();
    owned.bindings.voter   = board_accessors::imu_voter();
    owned.bindings.gps     = board_accessors::primary_gps();
    owned.bindings.baro    = board_accessors::primary_baro();
    owned.bindings.mag     = board_accessors::primary_mag();
    owned.bindings.health_hook = &board_accessors::health_hook;
    owned.bindings.telemetry_writer = board_accessors::telemetry_writer();
    owned.bindings.telemetry_writer_user =
        board_accessors::telemetry_writer_user();

    // ── Actuator sink ─────────────────────────────────────────────
    // Never turn a missing HAL driver into a non-null runtime binding. That
    // shape previously passed registrar validation and silently dropped every
    // command. Feedback capability is also reported honestly: command echo is
    // not evidence that a fin moved.
    hal::IServo* const primary_servo = board_accessors::primary_servo();
    owned.dispatch_report.actuator_driver_missing = primary_servo == nullptr;
    if (primary_servo != nullptr) {
        owned.dispatch_report.actuator_feedback_unverified =
            primary_servo->feedback_kind() !=
            hal::ServoFeedbackKind::Measured;
        owned.sink.reset(new (std::nothrow)
            runtime::ServoActuatorSink(*primary_servo,
                                       servo_limits_from_runtime(config)));
        owned.bindings.actuator_sink = owned.sink.get();
    }

    // ── Seeker dispatch (J-SEEKER-ACTIVATION) ─────────────────────
    // Map FlightGncPackage seeker kind → HAL driver id → instantiate via the
    // registry. Empty kind ⇒ no seeker (bindings.seeker
    // stays null → the control task runs PN's geometric-LOS path, Rule
    // #20). A known kind with a registered driver yields a live
    // ISeekerSource the control task feeds into PN; a requested-but-
    // unregistered kind records `seeker_dispatch_missing` (the seeker is
    // OPTIONAL — the flight still builds, the gap is visible, Rule #13).
    board_accessors::report_seeker_runtime_attachment(false, false);
    if (const char* drv = seeker_driver_id_for_kind(gnc_package.seeker.kind)) {
        owned.seeker_driver =
            hal::HalDriverRegistry::instance().create_seeker(drv, kSeekerPlatform);
        if (owned.seeker_driver != nullptr) {
            const hal::HalStatus seeker_init = owned.seeker_driver->init();
            if (seeker_init == hal::HalStatus::OK) {
                owned.seeker_source.reset(new (std::nothrow) SeekerSourceAdapter(
                    owned.seeker_driver.get()));
            }
            if (owned.seeker_source != nullptr) {
                owned.bindings.seeker = owned.seeker_source.get();
                std::uint8_t activation_guard = 0u;
                if (!map_guidance_guard(
                        gnc_package.seeker.activation_guard,
                        &activation_guard)) {
                    owned.seeker_source.reset();
                    owned.seeker_driver.reset();
                    owned.dispatch_report.seeker_dispatch_missing = true;
                    board_accessors::report_seeker_runtime_attachment(
                        true, false);
                    return owned;
                }
                owned.bindings.seeker_activation_guard =
                    static_cast<int>(activation_guard);
                owned.bindings.seeker_activation_guard_value =
                    gnc_package.seeker.has_activation_guard_value
                        ? gnc_package.seeker.activation_guard_value
                        : std::numeric_limits<Scalar>::quiet_NaN();
                owned.bindings.seeker_fov_half_angle_rad =
                    gnc_package.seeker.fov_half_angle_rad;
                owned.bindings.seeker_max_range_m =
                    gnc_package.seeker.max_range_m;
                owned.bindings.seeker_boresight_az_rad =
                    gnc_package.seeker.boresight_az_rad;
                owned.bindings.seeker_boresight_el_rad =
                    gnc_package.seeker.boresight_el_rad;
                // Record the resolved DRIVER id (≤ kBackendIdCap-1 bytes).
                std::size_t i = 0;
                for (; i + 1 < runtime::kSemanticIdBytes &&
                       drv[i] != '\0'; ++i) {
                    owned.dispatch_report.seeker_id[i] = drv[i];
                }
                owned.dispatch_report.seeker_id[i] = '\0';
                board_accessors::report_seeker_runtime_attachment(true, true);
            } else {
                // A registered factory with an unopened/missing transport is
                // still a dispatch failure. Never bind an uninitialized
                // seeker merely because its C++ type exists.
                owned.seeker_driver.reset();
                owned.dispatch_report.seeker_dispatch_missing = true;
                board_accessors::report_seeker_runtime_attachment(true, false);
            }
        } else {
            // Kind requested a driver that isn't registered for this
            // platform (for example the companion-only Optical catalog
            // identity). Seeker stays absent — recorded, not silently
            // swallowed (Rule #13).
            owned.dispatch_report.seeker_dispatch_missing = true;
            board_accessors::report_seeker_runtime_attachment(true, false);
        }
    } else if (gnc_package.seeker.present &&
               gnc_package.seeker.kind[0] != '\0') {
        // Kind set but no driver mapping (RF / Multispectral — out of
        // scope). Seeker stays absent; record the gap.
        owned.dispatch_report.seeker_dispatch_missing = true;
        board_accessors::report_seeker_runtime_attachment(true, false);
    }

    return owned;
}

}  // namespace

namespace {

bool text_is(const char* value, const char* expected) noexcept {
    return value != nullptr && expected != nullptr &&
           std::strcmp(value, expected) == 0;
}

bool text_has_prefix(const char* value, const char* prefix) noexcept {
    if (value == nullptr || prefix == nullptr) return false;
    const std::size_t prefix_length = std::strlen(prefix);
    return std::strncmp(value, prefix, prefix_length) == 0;
}

bool match_indexed_path(
    const char* path,
    const char* prefix,
    std::size_t count,
    std::size_t* matched_index) noexcept {
    if (matched_index == nullptr) return false;
    char expected[128] = {};
    for (std::size_t index = 0u; index < count; ++index) {
        std::snprintf(expected, sizeof(expected), "%s%zu", prefix, index);
        if (text_is(path, expected)) {
            *matched_index = index;
            return true;
        }
    }
    return false;
}

struct RuntimeParameterContract final {
    const char* path;
    const char* unit;
};

constexpr RuntimeParameterContract kFixedRuntimeParameterContracts[] = {
    // Navigation.
    {"navigation.ukf15_alpha", "1"},
    {"navigation.ukf15_beta", "1"},
    {"navigation.ukf15_kappa", "1"},
    {"navigation.ekf15_cov_floor_att_rad", "rad"},
    {"navigation.ekf15_cov_floor_gyro_bias_rad_s", "rad/s"},
    {"navigation.ekf15_cov_floor_accel_bias_m_s2", "m/s2"},
    {"navigation.ekf15_velocity_attitude_aoa_tol_rad", "rad"},
    {"navigation.ekf15_velocity_attitude_min_speed_m_s", "m/s"},
    {"navigation.ekf15_gravity_leveling_accel_tol_m_s2", "m/s2"},
    {"navigation.ekf15_gravity_leveling_sigma_m_s2", "m/s2"},
    {"navigation.ekf15_reacquire_att_sigma_rad", "rad"},
    {"navigation.ekf15_reacquire_gyro_bias_sigma_rad_s", "rad/s"},
    {"navigation.ekf15_reacquire_rejection_accum_threshold", "1"},
    {"navigation.ekf15_reacquire_rejection_decay", "1"},

    // Guidance laws.
    {"guidance.pn_gain", "1"},
    {"guidance.accel_cmd_max", "m/s2"},
    {"guidance.optimal_pn_n_prime", "1"},
    {"guidance.los_rate_filter_cutoff_hz", "Hz"},
    {"guidance.pitch_program_burnout_pitch_deg", "deg"},
    {"guidance.pitch_program_mode", "enum"},
    {"guidance.bang_bang_lambda", "1"},
    {"guidance.bang_bang_u_max_mps2", "m/s2"},
    {"guidance.bang_bang_epsilon", "m/s"},
    {"guidance.clos_kp", "m/s2/m"},
    {"guidance.clos_kd", "s-1"},
    {"guidance.igc_n", "1"},
    {"guidance.igc_angular_accel_max_rad_s2", "rad/s2"},
    {"guidance.impact_angle_n1", "1"},
    {"guidance.impact_angle_n2", "1"},
    {"guidance.impact_angle_gamma_deg", "deg"},
    {"guidance.smc_k", "m/s2"},
    {"guidance.smc_phi", "rad/s"},
    {"guidance.pure_pursuit_k", "rad/s"},
    {"guidance.lift_drag_ratio", "1"},
    {"guidance.cruise_altitude_m", "m"},
    {"guidance.sea_skim_altitude_m", "m"},
    {"guidance.k_alt_accel_mps2_per_m", "m/s2/m"},
    {"guidance.k_vz_accel_mps2_per_mps", "1/s"},
    {"guidance.k_gamma_accel", "1"},
    {"guidance.cruise_alpha_trim_deg", "deg"},
    {"guidance.cruise_k_alt", "rad/m"},
    {"guidance.cruise_k_vz", "s"},
    {"guidance.cruise_k_i", "rad/m/s"},
    {"guidance.glide_alpha_trim_deg", "deg"},
    {"guidance.glide_k_gamma", "1"},
    {"guidance.boost_alt_hold_altitude_m", "m"},
    {"guidance.boost_alt_hold_direct_fin_output", "bool"},
    {"guidance.boost_alt_hold_kp", "1"},
    {"guidance.boost_alt_hold_ki", "1/s"},
    {"guidance.boost_alt_hold_kd", "s"},
    {"guidance.boost_alt_hold_cmd_limit_rad", "rad"},
    {"guidance.boost_alt_hold_k_rate_damp", "s"},
    {"guidance.impact_angle_deg", "deg"},
    {"guidance.tau_bias_s", "s"},
    {"guidance.pn_biased_alpha_trim_deg", "deg"},
    {"guidance.pn_biased_k_att_rad_per_mps2", "rad/(m/s2)"},
    {"guidance.pn_biased_att_bias_limit_rad", "rad"},

    // Shared/PID control.
    {"control.gains.kp", "1"},
    {"control.gains.ki", "1/s"},
    {"control.gains.kd", "s"},
    {"control.control_start_delay_s", "s"},
    {"control.gain_schedule_enabled", "bool"},
    {"control.per_axis_gains.kp_pitch", "1"},
    {"control.per_axis_gains.ki_pitch", "1/s"},
    {"control.per_axis_gains.kd_pitch", "s"},
    {"control.per_axis_gains.kp_yaw", "1"},
    {"control.per_axis_gains.ki_yaw", "1/s"},
    {"control.per_axis_gains.kd_yaw", "s"},
    {"control.per_axis_gains.kp_roll", "1"},
    {"control.per_axis_gains.ki_roll", "1/s"},
    {"control.per_axis_gains.kd_roll", "s"},
    {"control.attitude_loop.k_att_pitch", "1"},
    {"control.attitude_loop.k_att_yaw", "1"},
    {"control.attitude_loop.k_att_roll", "1"},
    {"control.attitude_loop.k_att_i_pitch", "1"},
    {"control.attitude_loop.k_att_i_yaw", "1"},
    {"control.attitude_loop.k_att_i_roll", "1"},
    {"control.attitude_loop.att_integrator_clamp_roll", "rad"},
    {"control.attitude_loop.att_integrator_clamp_pitch", "rad"},
    {"control.attitude_loop.att_integrator_clamp_yaw", "rad"},
    {"control.attitude_loop.att_integrator_leak_hz", "Hz"},
    {"control.attitude_loop.omega_cmd_max", "rad/s"},
    {"control.attitude_loop.kaw_att_back_calc_roll", "1/s"},
    {"control.attitude_loop.kaw_att_back_calc_pitch", "1/s"},
    {"control.attitude_loop.kaw_att_back_calc_yaw", "1/s"},
    {"control.rate_loop.omega_lpf_alpha", "1"},
    {"control.rate_loop.omega_lpf_cutoff_hz", "Hz"},
    {"control.rate_loop.moment_max_roll", "N*m"},
    {"control.rate_loop.moment_max_pitch", "N*m"},
    {"control.rate_loop.moment_max_yaw", "N*m"},
    {"control.rate_loop.integrator_clamp_roll", "N*m"},
    {"control.rate_loop.integrator_clamp_pitch", "N*m"},
    {"control.rate_loop.integrator_clamp_yaw", "N*m"},
    {"control.rate_loop.kaw_back_calc_roll", "1/s"},
    {"control.rate_loop.kaw_back_calc_pitch", "1/s"},
    {"control.rate_loop.kaw_back_calc_yaw", "1/s"},
    {"control.alpha_auth.alpha_trim_ff_gain", "1"},
    {"control.alpha_auth.alpha_ff_limit_rad", "rad"},
    {"control.alpha_auth.integral_authority_qbar_coeff", "1/Pa"},
    {"control.alpha_auth.moment_max_qbar_coeff", "N*m/Pa"},
    {"control.alt_hold.kp_per_qbar", "1/(m*Pa)"},
    {"control.alt_hold.ki", "1/s"},
    {"control.alt_hold.kd", "s"},
    {"control.alt_hold.err_norm_scale", "m"},
    {"control.alt_hold.integral_clamp", "rad"},
    {"control.alt_hold.p_term_clamp_rad", "rad"},
    {"control.alt_hold.d_term_clamp_rad", "rad"},
    {"control.alt_hold.k_rate_damp", "s"},
    {"control.alt_hold.rate_filter_beta", "1"},
    {"control.alt_hold.cmd_limit_rad", "rad"},
    {"control.alt_hold.direct_fin_output", "bool"},

    // Three-loop, INDI, SMC, LMPC and H-infinity typed controller authority.
    {"control.three_loop.k_a", "rad/(m/s2)"},
    {"control.three_loop.k_q", "1"},
    {"control.three_loop.k_d", "1"},
    {"control.three_loop.k_roll", "1"},
    {"control.three_loop.t_a", "s"},
    {"control.three_loop.k_i_a", "rad*s2/m"},
    {"control.three_loop.accel_int_clamp", "m/s"},
    {"control.three_loop.q_cmd_max", "rad/s"},
    {"control.three_loop.accel_authority_qbar_coeff", "(m/s2)/Pa"},
    {"control.three_loop.accel_authority_floor_mps2", "m/s2"},
    {"control.indi.omega_dot_cutoff_hz", "Hz"},
    {"control.indi.g_pinv_damping", "1"},
    {"control.indi.throw_on_singular_g", "bool"},
    {"control.indi.moment_max_roll", "N*m"},
    {"control.indi.moment_max_pitch", "N*m"},
    {"control.indi.moment_max_yaw", "N*m"},
    {"control.smc.k_roll", "rad/s2"},
    {"control.smc.k_pitch", "rad/s2"},
    {"control.smc.k_yaw", "rad/s2"},
    {"control.smc.phi_roll", "rad/s"},
    {"control.smc.phi_pitch", "rad/s"},
    {"control.smc.phi_yaw", "rad/s"},
    {"control.smc.eta", "1/s"},
    {"control.smc.moment_max_roll", "N*m"},
    {"control.smc.moment_max_pitch", "N*m"},
    {"control.smc.moment_max_yaw", "N*m"},
    {"control.lmpc.attitude_integral_gain", "1"},
    {"control.lmpc.attitude_integral_clamp_roll", "rad*s"},
    {"control.lmpc.attitude_integral_clamp_pitch", "rad*s"},
    {"control.lmpc.attitude_integral_clamp_yaw", "rad*s"},
    {"control.lmpc.attitude_integral_leak_hz", "Hz"},
    {"control.lmpc.qp_max_iters", "count"},
    {"control.lmpc.qp_eps_pri", "1"},
    {"control.lmpc.qp_eps_dual", "1"},
    {"control.lmpc.qp_rho", "1"},

    // Allocation and physical command limits.
    {"allocation.blender_q_low_pa", "Pa"},
    {"allocation.blender_q_high_pa", "Pa"},
    {"allocation.fin_q_dyn_floor_pa", "Pa"},
    {"allocation.tvc_l_arm_m", "m"},
    {"allocation.tvc_gimbal_max_deg", "deg"},
    {"allocation.tvc_thrust_floor_n", "N"},
    {"allocation.rcs_moment_per_thruster_nm", "N*m"},
    {"allocation.rcs_deadband_nm", "N*m"},
    {"actuators.fin_servo.delta_max_deg", "deg"},
    {"actuators.fin_servo.delta_min_deg", "deg"},
    {"actuators.fin_servo.rate_max_dps", "deg/s"},
};

bool indexed_contract(
    const runtime::FlightRuntimeParameter& input,
    const char* prefix,
    const char* suffix,
    std::size_t count,
    const char* unit) noexcept {
    char expected[128] = {};
    for (std::size_t index = 0u; index < count; ++index) {
        if (suffix == nullptr) {
            std::snprintf(expected, sizeof(expected), "%s%zu", prefix, index);
        } else {
            std::snprintf(expected, sizeof(expected), "%s%zu%s", prefix,
                          index, suffix);
        }
        if (text_is(input.path, expected) && text_is(input.unit, unit)) {
            return true;
        }
    }
    return false;
}

bool is_known_runtime_parameter(
    const runtime::FlightRuntimeParameter& input) noexcept {
    for (const auto& contract : kFixedRuntimeParameterContracts) {
        if (text_is(input.path, contract.path) &&
            text_is(input.unit, contract.unit)) return true;
    }
    if (indexed_contract(input, "navigation.ekf_q_diag.", nullptr, 7u,
                         "mixed") ||
        indexed_contract(input, "navigation.ekf_r_diag.", nullptr, 4u,
                         "mixed") ||
        indexed_contract(input, "guidance.pitch_program_schedule_s.",
                         nullptr, gnc::PitchProgramConfig::kMaxSchedulePoints,
                         "s") ||
        indexed_contract(input, "guidance.pitch_program_schedule_deg.",
                         nullptr, gnc::PitchProgramConfig::kMaxSchedulePoints,
                         "deg") ||
        indexed_contract(
            input, "guidance.pitch_program_bearing_schedule_deg.", nullptr,
            gnc::PitchProgramConfig::kMaxSchedulePoints, "deg") ||
        indexed_contract(input, "guidance.pitch_schedule.", ".time_s",
                         gnc::PitchProgramConfig::kMaxSchedulePoints, "s") ||
        indexed_contract(input, "guidance.pitch_schedule.", ".pitch_deg",
                         gnc::PitchProgramConfig::kMaxSchedulePoints, "deg") ||
        indexed_contract(input, "guidance.pitch_schedule.", ".bearing_deg",
                         gnc::PitchProgramConfig::kMaxSchedulePoints, "deg") ||
        indexed_contract(input, "control.three_loop.moment_max.", nullptr,
                         3u, "N*m") ||
        indexed_contract(input, "control.h_infinity.moment_max.", nullptr,
                         3u, "N*m") ||
        indexed_contract(input, "allocation.fin_delta_trim_deg.", nullptr,
                         4u, "deg") ||
        indexed_contract(input, "allocation.fin_delta_scale.", nullptr,
                         4u, "1")) {
        return true;
    }
    return false;
}

bool store_runtime_parameter(
    const runtime::FlightRuntimeParameter& input,
    runtime::FlightRuntimeConfig* config) noexcept {
    if (config->parameter_bank.count >= runtime::kMaxFlightRuntimeParameters) {
        return false;
    }
    auto& slot = config->parameter_bank.slots[config->parameter_bank.count];
    copy_backend_id(slot.path, input.path);
    copy_backend_id(slot.unit, input.unit);
    slot.value = input.value;
    ++config->parameter_bank.count;
    return true;
}

bool runtime_value(
    const runtime::FlightRuntimeConfig& config,
    const char* path,
    const char* unit,
    double* output) noexcept {
    if (output == nullptr) return false;
    for (std::size_t index = 0u; index < config.parameter_bank.count; ++index) {
        const auto& slot = config.parameter_bank.slots[index];
        if (text_is(slot.path, path) && text_is(slot.unit, unit) &&
            std::isfinite(slot.value)) {
            *output = slot.value;
            return true;
        }
    }
    return false;
}

bool exact_rate(double value, std::uint32_t* output) noexcept {
    if (output == nullptr || !std::isfinite(value) || value < 1.0 ||
        value > static_cast<double>(std::numeric_limits<std::uint32_t>::max())) {
        return false;
    }
    const auto converted = static_cast<std::uint32_t>(value);
    if (static_cast<double>(converted) != value) return false;
    *output = converted;
    return true;
}

bool map_guidance_guard(const char* value, std::uint8_t* output) noexcept {
    struct Row final { const char* name; std::uint8_t ordinal; };
    static constexpr Row kRows[] = {
        {"immediate", 0u}, {"time_since_start", 1u},
        {"time_since_ignition", 2u}, {"altitude_above", 3u},
        {"altitude_below", 4u}, {"velocity_above", 5u},
        {"velocity_below", 6u}, {"burnout", 7u},
        {"flight_phase_reached", 8u}, {"manual", 9u},
        {"range_to_go_below", 10u},
    };
    for (const auto& row : kRows) {
        if (text_is(value, row.name)) {
            *output = row.ordinal;
            return true;
        }
    }
    return false;
}

bool map_contract_ordinal(
    const char* value,
    const char* const* names,
    std::size_t count,
    std::uint8_t* output) noexcept {
    for (std::size_t index = 0u; index < count; ++index) {
        if (text_is(value, names[index])) {
            *output = static_cast<std::uint8_t>(index);
            return true;
        }
    }
    return false;
}

bool apply_runtime_parameter(
    const runtime::FlightRuntimeParameter& input,
    runtime::FlightRuntimeConfig* config) noexcept {
    const double value = input.value;
    if (config == nullptr || !std::isfinite(value) ||
        !is_known_runtime_parameter(input)) {
        return false;
    }
    const bool is_boolean =
        text_is(input.path, "control.gain_schedule_enabled") ||
        text_is(input.path, "control.alt_hold.direct_fin_output") ||
        text_is(input.path, "control.indi.throw_on_singular_g") ||
        text_is(input.path,
                "guidance.boost_alt_hold_direct_fin_output");
    if (is_boolean && value != 0.0 && value != 1.0) return false;
    if (text_is(input.path, "guidance.pitch_program_mode") &&
        value != 0.0 && value != 1.0 && value != 2.0) return false;
    if (text_is(input.path, "control.lmpc.qp_max_iters")) {
        if (value < 1.0 ||
            value > static_cast<double>(std::numeric_limits<int>::max()) ||
            static_cast<double>(static_cast<int>(value)) != value) {
            return false;
        }
    }
    if (text_is(input.path, "control.gains.kp") && text_is(input.unit, "1")) {
        config->pid.kp_pitch = value;
        config->pid.kp_yaw = value;
        config->pid.kp_roll = value;
    } else if (text_is(input.path, "control.gains.ki") &&
               text_is(input.unit, "1/s")) {
        config->pid.ki_pitch = value;
        config->pid.ki_yaw = value;
        config->pid.ki_roll = value;
    } else if (text_is(input.path, "control.gains.kd") &&
               text_is(input.unit, "s")) {
        config->pid.kd_pitch = value;
        config->pid.kd_yaw = value;
        config->pid.kd_roll = value;
    } else if (text_is(input.path, "control.per_axis_gains.kp_pitch") &&
               text_is(input.unit, "1")) {
        config->pid.kp_pitch = value;
    } else if (text_is(input.path, "control.per_axis_gains.ki_pitch") &&
               text_is(input.unit, "1/s")) {
        config->pid.ki_pitch = value;
    } else if (text_is(input.path, "control.per_axis_gains.kd_pitch") &&
               text_is(input.unit, "s")) {
        config->pid.kd_pitch = value;
    } else if (text_is(input.path, "control.per_axis_gains.kp_yaw") &&
               text_is(input.unit, "1")) {
        config->pid.kp_yaw = value;
    } else if (text_is(input.path, "control.per_axis_gains.ki_yaw") &&
               text_is(input.unit, "1/s")) {
        config->pid.ki_yaw = value;
    } else if (text_is(input.path, "control.per_axis_gains.kd_yaw") &&
               text_is(input.unit, "s")) {
        config->pid.kd_yaw = value;
    } else if (text_is(input.path, "control.per_axis_gains.kp_roll") &&
               text_is(input.unit, "1")) {
        config->pid.kp_roll = value;
    } else if (text_is(input.path, "control.per_axis_gains.ki_roll") &&
               text_is(input.unit, "1/s")) {
        config->pid.ki_roll = value;
    } else if (text_is(input.path, "control.per_axis_gains.kd_roll") &&
               text_is(input.unit, "s")) {
        config->pid.kd_roll = value;
    } else if (text_is(input.path, "control.control_start_delay_s") &&
               text_is(input.unit, "s") && value >= 0.0) {
        config->control_start_delay_s = value;
    } else if (text_is(input.path, "control.gain_schedule_enabled") &&
               text_is(input.unit, "bool") &&
               (value == 0.0 || value == 1.0)) {
        config->gain_schedule_enabled = value;
    } else if (text_is(input.path, "guidance.pn_gain") &&
               text_is(input.unit, "1")) {
        config->guidance.pn_gain = value;
    } else if (text_is(input.path, "guidance.accel_cmd_max") &&
               text_is(input.unit, "m/s2")) {
        config->guidance.accel_cmd_max = value;
    } else if (text_is(input.path, "guidance.los_rate_filter_cutoff_hz") &&
               text_is(input.unit, "Hz")) {
        config->guidance.los_rate_filter_cutoff_hz = value;
    } else if (text_is(input.path, "allocation.blender_q_low_pa") &&
               text_is(input.unit, "Pa")) {
        config->allocator.blender_q_low_pa = value;
    } else if (text_is(input.path, "allocation.blender_q_high_pa") &&
               text_is(input.unit, "Pa")) {
        config->allocator.blender_q_high_pa = value;
    } else if (text_is(input.path, "allocation.fin_q_dyn_floor_pa") &&
               text_is(input.unit, "Pa")) {
        config->allocator.fin_q_dyn_floor_pa = value;
    } else if (text_is(input.path, "allocation.tvc_l_arm_m") &&
               text_is(input.unit, "m")) {
        config->allocator.tvc_l_arm_m = value;
    } else if (text_is(input.path, "allocation.tvc_gimbal_max_deg") &&
               text_is(input.unit, "deg")) {
        config->allocator.tvc_gimbal_max_rad =
            value * gnc::kPi / Scalar{180};
    } else if (text_is(input.path, "allocation.tvc_thrust_floor_n") &&
               text_is(input.unit, "N")) {
        config->allocator.tvc_thrust_floor_n = value;
    } else if (text_is(input.path,
                       "allocation.rcs_moment_per_thruster_nm") &&
               text_is(input.unit, "N*m")) {
        config->allocator.rcs_moment_per_thruster_nm = value;
    } else if (text_is(input.path, "allocation.rcs_deadband_nm") &&
               text_is(input.unit, "N*m")) {
        config->allocator.rcs_deadband_nm = value;
    } else if (text_is(input.path, "actuators.fin_servo.delta_max_deg") &&
               text_is(input.unit, "deg")) {
        config->actuators.fin_servo_delta_max_rad =
            value * gnc::kPi / Scalar{180};
    } else if (text_is(input.path, "actuators.fin_servo.delta_min_deg") &&
               text_is(input.unit, "deg")) {
        config->actuators.fin_servo_delta_min_rad =
            value * gnc::kPi / Scalar{180};
    } else if (text_is(input.path, "actuators.fin_servo.rate_max_dps") &&
               text_is(input.unit, "deg/s")) {
        config->actuators.fin_servo_rate_max_rad_s =
            value * gnc::kPi / Scalar{180};
    }
    std::size_t indexed = 0u;
    if (match_indexed_path(input.path, "allocation.fin_delta_trim_deg.",
                           4u, &indexed)) {
        config->allocator.fin_delta_trim_rad[indexed] =
            value * gnc::kPi / Scalar{180};
    } else if (match_indexed_path(input.path,
                                  "allocation.fin_delta_scale.",
                                  4u, &indexed)) {
        config->allocator.fin_delta_scale[indexed] = value;
    }
    return store_runtime_parameter(input, config);
}

bool package_uses_guidance_law(
    const runtime::FlightGncRuntimePackage& package,
    const char* law_id) noexcept {
    for (std::size_t index = 0u;
         index < package.guidance_segment_count; ++index) {
        if (text_is(package.guidance_program[index].law_id, law_id)) {
            return true;
        }
    }
    return false;
}

bool package_uses_any_guidance_law(
    const runtime::FlightGncRuntimePackage& package,
    const char* const* law_ids,
    std::size_t count) noexcept {
    for (std::size_t index = 0u; index < count; ++index) {
        if (package_uses_guidance_law(package, law_ids[index])) return true;
    }
    return false;
}

bool navigation_parameter_has_active_consumer(
    const runtime::FlightGncRuntimePackage& package,
    const char* path) noexcept {
    std::size_t index = 0u;
    if (match_indexed_path(path, "navigation.ekf_q_diag.", 7u, &index)) {
        const std::size_t active_count = text_is(package.navigation_id, "ekf22")
            ? 7u
            : 4u;
        return index < active_count;
    }
    if (match_indexed_path(path, "navigation.ekf_r_diag.", 4u, &index)) {
        const std::size_t active_count = text_is(package.navigation_id, "ekf22")
            ? 4u
            : 3u;
        return index < active_count;
    }
    if (text_has_prefix(path, "navigation.ekf15_")) {
        return text_is(package.navigation_id, "ekf15");
    }
    if (text_has_prefix(path, "navigation.ukf15_")) {
        return text_is(package.navigation_id, "ukf15");
    }
    return false;
}

bool guidance_parameter_has_active_consumer(
    const runtime::FlightGncRuntimePackage& package,
    const char* path) noexcept {
    static constexpr const char* kAccelerationConsumers[] = {
        "pn", "apn", "optimal-pn", "glide", "cruise", "clos", "igc",
        "sliding-mode-guidance", "impact-angle", "lead-collision",
        "pure-pursuit", "boost-alt-hold", "pn-biased"};
    static constexpr const char* kPnGainConsumers[] = {
        "pn", "apn", "pn-biased"};
    static constexpr const char* kPnConsumers[] = {"pn", "apn"};
    static constexpr const char* kPursuitConsumers[] = {
        "lead-collision", "pure-pursuit"};
    static constexpr const char* kCruiseOrGlide[] = {"cruise", "glide"};

    if (text_is(path, "guidance.accel_cmd_max")) {
        return package_uses_any_guidance_law(
            package, kAccelerationConsumers,
            sizeof(kAccelerationConsumers) /
                sizeof(kAccelerationConsumers[0]));
    }
    if (text_is(path, "guidance.pn_gain")) {
        return package_uses_any_guidance_law(
            package, kPnGainConsumers,
            sizeof(kPnGainConsumers) / sizeof(kPnGainConsumers[0]));
    }
    if (text_is(path, "guidance.los_rate_filter_cutoff_hz")) {
        return package_uses_any_guidance_law(
            package, kPnConsumers,
            sizeof(kPnConsumers) / sizeof(kPnConsumers[0]));
    }
    if (text_is(path, "guidance.optimal_pn_n_prime")) {
        return package_uses_guidance_law(package, "optimal-pn");
    }
    if (text_has_prefix(path, "guidance.pitch_program_") ||
        text_has_prefix(path, "guidance.pitch_schedule.")) {
        return package_uses_guidance_law(package, "pitch-program");
    }
    if (text_has_prefix(path, "guidance.bang_bang_")) {
        return package_uses_guidance_law(package, "bang-bang");
    }
    if (text_has_prefix(path, "guidance.clos_")) {
        return package_uses_guidance_law(package, "clos");
    }
    if (text_has_prefix(path, "guidance.igc_")) {
        return package_uses_guidance_law(package, "igc");
    }
    if (text_is(path, "guidance.impact_angle_deg") ||
        text_is(path, "guidance.tau_bias_s") ||
        text_has_prefix(path, "guidance.pn_biased_")) {
        return package_uses_guidance_law(package, "pn-biased");
    }
    if (text_has_prefix(path, "guidance.impact_angle_")) {
        return package_uses_guidance_law(package, "impact-angle");
    }
    if (text_has_prefix(path, "guidance.smc_")) {
        return package_uses_guidance_law(package,
                                         "sliding-mode-guidance");
    }
    if (text_is(path, "guidance.pure_pursuit_k")) {
        return package_uses_any_guidance_law(
            package, kPursuitConsumers,
            sizeof(kPursuitConsumers) / sizeof(kPursuitConsumers[0]));
    }
    if (text_is(path, "guidance.lift_drag_ratio") ||
        text_has_prefix(path, "guidance.glide_")) {
        return package_uses_guidance_law(package, "glide");
    }
    if (text_is(path, "guidance.k_gamma_accel")) {
        return package_uses_any_guidance_law(
            package, kCruiseOrGlide,
            sizeof(kCruiseOrGlide) / sizeof(kCruiseOrGlide[0]));
    }
    if (text_is(path, "guidance.cruise_altitude_m") ||
        text_is(path, "guidance.sea_skim_altitude_m") ||
        text_is(path, "guidance.k_alt_accel_mps2_per_m") ||
        text_is(path, "guidance.k_vz_accel_mps2_per_mps") ||
        text_has_prefix(path, "guidance.cruise_")) {
        return package_uses_guidance_law(package, "cruise");
    }
    if (text_has_prefix(path, "guidance.boost_alt_hold_")) {
        return package_uses_guidance_law(package, "boost-alt-hold");
    }
    return false;
}

bool runtime_parameter_has_active_consumer(
    const runtime::FlightGncRuntimePackage& package,
    const runtime::FlightRuntimeParameter& parameter) noexcept {
    const char* const path = parameter.path;
    if (text_has_prefix(path, "navigation.")) {
        return navigation_parameter_has_active_consumer(package, path);
    }
    if (text_has_prefix(path, "guidance.")) {
        return guidance_parameter_has_active_consumer(package, path);
    }
    const char* const control_id =
        canonical_control_backend_id(package.control_id);
    if (text_is(path, "control.control_start_delay_s")) return true;
    if (text_is(path, "control.gain_schedule_enabled")) {
        return text_is(control_id, "lqr") || text_is(control_id, "three-loop");
    }
    if (text_has_prefix(path, "control.gains.") ||
        text_has_prefix(path, "control.per_axis_gains.") ||
        text_has_prefix(path, "control.attitude_loop.") ||
        text_has_prefix(path, "control.rate_loop.") ||
        text_has_prefix(path, "control.alpha_auth.") ||
        text_has_prefix(path, "control.alt_hold.")) {
        return text_is(control_id, "pid-cascade");
    }
    if (text_has_prefix(path, "control.three_loop.")) {
        return text_is(control_id, "three-loop");
    }
    if (text_has_prefix(path, "control.indi.")) {
        return text_is(control_id, "dynamic-inversion");
    }
    if (text_has_prefix(path, "control.smc.")) {
        return text_is(control_id, "sliding-mode-control");
    }
    if (text_has_prefix(path, "control.lmpc.")) {
        return text_is(control_id, "linear-mpc");
    }
    if (text_has_prefix(path, "control.h_infinity.")) {
        return text_is(control_id, "h-infinity");
    }
    const bool fins = text_is(package.allocation_id, "fins");
    const bool tvc = text_is(package.allocation_id, "tvc");
    const bool rcs = text_is(package.allocation_id, "rcs");
    const bool blended = text_is(package.allocation_id, "blended");
    if (text_has_prefix(path, "allocation.fin_") ||
        text_has_prefix(path, "actuators.fin_servo.")) {
        return fins || blended;
    }
    if (text_has_prefix(path, "allocation.tvc_")) return tvc || blended;
    if (text_has_prefix(path, "allocation.rcs_")) return rcs || blended;
    if (text_has_prefix(path, "allocation.blender_")) return blended;
    return false;
}

bool resolve_authority_parameters(
    const runtime::FlightGncRuntimePackage& gnc_package,
    runtime::FlightRuntimeConfig* config,
    bool* unsupported_derived_model) noexcept {
    if (config == nullptr ||
        unsupported_derived_model == nullptr ||
        gnc_package.fused_reserve_topology ||
        gnc_package.guidance_segment_count == 0u ||
        gnc_package.guidance_segment_count >
            runtime::kMaxFlightGncGuidanceSegments) {
        return false;
    }
    *unsupported_derived_model = gnc_package.derived_model_count != 0u;
    if (*unsupported_derived_model) return false;

    if (lookup(kAutopilotTable,
               canonical_control_backend_id(gnc_package.control_id)) == nullptr ||
        lookup(kNavTable, gnc_package.navigation_id) == nullptr ||
        lookup(kAllocatorTable, gnc_package.allocation_id) == nullptr) {
        return false;
    }

    static constexpr const char* kEpochs[] = {
        "law_default", "mission_start", "launch", "segment_entry"};
    static constexpr const char* kPreactivation[] = {
        "law_default", "none", "initialize_only", "full_state_evolution"};
    static constexpr const char* kReset[] = {
        "law_default", "mission_start", "segment_entry"};
    for (std::size_t index = 0u;
         index < gnc_package.guidance_segment_count; ++index) {
        const auto& source = gnc_package.guidance_program[index];
        std::uint8_t guard = 0u;
        std::uint8_t epoch = 0u;
        std::uint8_t preactivation = 0u;
        std::uint8_t reset = 0u;
        if (lookup(kGuidanceTable, source.law_id) == nullptr ||
            !map_guidance_guard(source.guard_id, &guard) ||
            !map_contract_ordinal(source.reference_epoch, kEpochs,
                                  sizeof(kEpochs) / sizeof(kEpochs[0]),
                                  &epoch) ||
            !map_contract_ordinal(source.preactivation_policy, kPreactivation,
                                  sizeof(kPreactivation) /
                                      sizeof(kPreactivation[0]),
                                  &preactivation) ||
            !map_contract_ordinal(source.reset_policy, kReset,
                                  sizeof(kReset) / sizeof(kReset[0]),
                                  &reset)) {
            return false;
        }
    }

    for (std::size_t index = 0u;
         index < gnc_package.runtime_parameter_count; ++index) {
        for (std::size_t prior = 0u; prior < index; ++prior) {
            if (text_is(gnc_package.runtime_parameters[index].path,
                        gnc_package.runtime_parameters[prior].path)) return false;
        }
        if (!runtime_parameter_has_active_consumer(
                gnc_package, gnc_package.runtime_parameters[index]) ||
            !apply_runtime_parameter(
                gnc_package.runtime_parameters[index], config)) return false;
    }

    if (!exact_rate(gnc_package.scheduler_rates.nav_hz,
                    &config->scheduler_rates.nav_rate_hz) ||
        !exact_rate(gnc_package.scheduler_rates.guidance_hz,
                    &config->scheduler_rates.guidance_rate_hz) ||
        !exact_rate(gnc_package.scheduler_rates.control_hz,
                    &config->scheduler_rates.control_rate_hz) ||
        !exact_rate(gnc_package.scheduler_rates.telemetry_hz,
                    &config->scheduler_rates.telemetry_rate_hz) ||
        !exact_rate(gnc_package.scheduler_rates.health_hz,
                    &config->scheduler_rates.health_rate_hz) ||
        gnc_package.scheduler_rates.allocation_hz !=
            gnc_package.scheduler_rates.control_hz) {
        return false;
    }

    config->sensor_phase_matrix.present = 1u;
    bool seen_sensor[3][4] = {};
    for (std::size_t index = 0u;
         index < gnc_package.sensor_acceptance_count; ++index) {
        const auto& source = gnc_package.sensor_acceptance[index];
        const auto phase = static_cast<std::size_t>(source.phase);
        const auto sensor = static_cast<std::size_t>(source.sensor);
        if (phase >= 3u || sensor >= 4u || seen_sensor[phase][sensor]) return false;
        seen_sensor[phase][sensor] = true;
        if (sensor == static_cast<std::size_t>(runtime::FlightSensorKind::Imu)) {
            if (!source.accepted) return false;
            continue;
        }
        runtime::SensorPhaseRow* row = phase == 0u
            ? &config->sensor_phase_matrix.boost
            : (phase == 1u ? &config->sensor_phase_matrix.coast
                           : &config->sensor_phase_matrix.terminal);
        const std::uint8_t accepted = source.accepted ? 1u : 0u;
        if (sensor == static_cast<std::size_t>(runtime::FlightSensorKind::Baro)) {
            row->baro = accepted;
        } else if (sensor ==
                   static_cast<std::size_t>(runtime::FlightSensorKind::Mag)) {
            row->mag = accepted;
        } else if (sensor ==
                   static_cast<std::size_t>(runtime::FlightSensorKind::Gps)) {
            row->gps = accepted;
        }
    }
    for (const auto& phase : seen_sensor) {
        for (bool present : phase) if (!present) return false;
    }

    if (gnc_package.seeker.present) {
        std::uint8_t activation_guard = 0u;
        if (!map_guidance_guard(gnc_package.seeker.activation_guard,
                                &activation_guard)) return false;
    }

    return true;
}

}  // namespace

FlightBindingsOwnership build_flight_bindings(
    const runtime::FlightGncRuntimePackage& gnc_package) noexcept {
    runtime::FlightRuntimeConfig internal_gnc_view{};
    bool unsupported_derived_model = false;
    if (!resolve_authority_parameters(
            gnc_package, &internal_gnc_view, &unsupported_derived_model)) {
        FlightBindingsOwnership rejected{};
        rejected.dispatch_report.package_translation_invalid = true;
        rejected.dispatch_report.unsupported_derived_runtime_model =
            unsupported_derived_model;
        return rejected;
    }
    return compose_flight_bindings(gnc_package, internal_gnc_view);
}

}  // namespace jihad::firmware
