// SPDX-License-Identifier: Apache-2.0
// @req SR-CAL-001
// CATEGORY: flight_optional
//
// embedded/runtime/include/jihad/runtime/calibration_mode_entry.hpp
//
// ─────────────────────────────────────────────────────────────────────
// J-CRT Phase 5 — on-board calibration mode entry point.
//
// `CalibrationOrchestrator` (calibration_orchestrator.hpp) is a fully
// built, DAL-B-verified 4-phase calibration FSM, but until this TU it had
// ZERO callers in the flight image (HARDWARE_STAGE6_AUDIT §37): nothing on
// a real board ever constructed it, so the on-target 6-position routine
// could not run and Stage 6.3 only ever saw synthetic coefficients.
//
// The board's explicit calibration command calls `enter_calibration_mode()`
// with the live voted-IMU source and magnetometer driver. The function
// constructs the firmware-lifetime
// orchestrator singleton, wires the sources, and returns it so the main
// loop can pump `update(now_s)` and publish progress over the bridge.
//
// Rule #20 (default-off bit-exact): the orchestrator is a function-local
// static, so its constructor runs only on the first explicit calibration
// entry. A normal flight boot never calls this function.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/runtime/calibration_orchestrator.hpp"  // CalibrationOrchestrator(+Config), IImuSource

namespace jihad::hal {
class IMag;  // forward — defined in embedded/hal/i_mag.hpp
}  // namespace jihad::hal

namespace jihad::runtime {

// Construct (on first call) the firmware-lifetime on-board calibration
// orchestrator singleton, wire it to the provided HAL sources, and return
// a pointer to it. Subsequent calls return the SAME instance (re-wiring the
// sources) — the singleton is constructed exactly once, with the `cfg` of
// the first call.
//
// Returns nullptr if `imu` is null (gyro/accel phases cannot run without an
// IMU source). `mag` may be null — the mag phase is then unavailable but
// gyro + accel still work.
CalibrationOrchestrator* enter_calibration_mode(
    IImuSource*                   imu,
    jihad::hal::IMag*             mag,
    CalibrationOrchestratorConfig cfg = {}) noexcept;

}  // namespace jihad::runtime
