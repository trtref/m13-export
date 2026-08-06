// SPDX-License-Identifier: Apache-2.0
// @req SR-CAL-001
// CATEGORY: flight_optional
//
// embedded/runtime/calibration_mode_entry.cpp — J-CRT Phase 5.
// The flight image's single constructor + caller of
// CalibrationOrchestrator (closes HARDWARE_STAGE6_AUDIT §37). See the
// header for the boot-flow contract + the Rule #20 default-off rationale.

#include "jihad/runtime/calibration_mode_entry.hpp"

namespace jihad::runtime {

CalibrationOrchestrator* enter_calibration_mode(
    IImuSource*                   imu,
    jihad::hal::IMag*             mag,
    CalibrationOrchestratorConfig cfg) noexcept {
    // Without an IMU source the gyro/accel phases cannot run; refuse
    // rather than hand back an orchestrator that silently never advances.
    if (imu == nullptr) {
        return nullptr;
    }

    // Firmware-lifetime singleton. The non-trivial constructor (detectors
    // + multi-kB sample buffers) runs lazily on the FIRST call only — a
    // normal flight boot never reaches here, so the orchestrator is never
    // constructed (Rule #20). `cfg` is honoured on the first call; later
    // calls re-wire the sources on the already-constructed instance.
    static CalibrationOrchestrator orchestrator{cfg};  // allow-nondeterminism: firmware-lifetime singleton (rationale above) — lazy-constructed only when the operator enters calibration mode, never on a flight boot

    orchestrator.set_imu_source(imu);
    orchestrator.set_mag_driver(mag);
    return &orchestrator;
}

}  // namespace jihad::runtime
