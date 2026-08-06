// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-BIT-001 SR-CAL-001
// CATEGORY: flight_essential
//
// Authority-separated preflight orchestration. This deliberately contains
// only board health (BIT) and the independently signed calibration record.
// Mission, params, catalog, chain, and FlightExecution v2 are not inputs.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/bit.hpp"
#include "jihad/runtime/calibration_loader.hpp"

namespace jihad::runtime {

enum class FlightPreflightStatus : std::uint8_t {
    Ok = 0,
    CalibrationMode = 1,
    InvalidArguments = 2,
    BitNullProvider = 3,
    BitFailed = 4,
    CalibrationLoaderMissing = 5,
    CalibrationInstallerMissing = 6,
    CalibrationLoadFailed = 7,
    CalibrationInstallFailed = 8,
};

constexpr const char* to_string(FlightPreflightStatus status) noexcept {
    switch (status) {
        case FlightPreflightStatus::Ok: return "ok";
        case FlightPreflightStatus::CalibrationMode: return "calibration_mode";
        case FlightPreflightStatus::InvalidArguments: return "invalid_arguments";
        case FlightPreflightStatus::BitNullProvider: return "bit_null_provider";
        case FlightPreflightStatus::BitFailed: return "bit_failed";
        case FlightPreflightStatus::CalibrationLoaderMissing:
            return "calibration_loader_missing";
        case FlightPreflightStatus::CalibrationInstallerMissing:
            return "calibration_installer_missing";
        case FlightPreflightStatus::CalibrationLoadFailed:
            return "calibration_load_failed";
        case FlightPreflightStatus::CalibrationInstallFailed:
            return "calibration_install_failed";
    }
    return "unknown";
}

enum class CalibrationBootPolicy : std::uint8_t {
    NotRequested = 0,
    Advisory = 1,
    Required = 2,
};

using CalibrationLoader = LoadResult (*)(CalibrationRecord*) noexcept;
using CalibrationInstaller = bool (*)(const CalibrationRecord&) noexcept;

struct FlightPreflightInputs {
    // Calibration fixture entry is mutually exclusive with normal preflight.
    bool calibration_mode = false;

    // A null BitRunner explicitly means that this invocation does not own a
    // BIT phase. A configured runner always requires a monotonic clock.
    BitRunner* bit = nullptr;
    BitRunner::NowProvider bit_now = nullptr;

    // Calibration loading is opt-in and its failure policy is explicit.
    CalibrationBootPolicy calibration_policy =
        CalibrationBootPolicy::NotRequested;
    CalibrationLoader calibration_loader = nullptr;
    CalibrationInstaller calibration_installer = nullptr;
};

struct FlightPreflightOutputs {
    static constexpr std::size_t kReasonCap = 128U;

    FlightPreflightStatus status = FlightPreflightStatus::Ok;
    bool calibration_mode_active = false;

    bool bit_executed = false;
    BitReport bit_report{};

    bool calibration_attempted = false;
    bool calibration_loaded = false;
    bool calibration_installed = false;
    bool degraded = false;
    LoadResult calibration_load_result = LoadResult::UninitializedFlash;
    CalibrationRecord calibration{};

    // Fixed-size, deterministic first-failure/degraded-mode reason.
    char reason[kReasonCap] = {};
};

// Runs normal preflight in this order: BIT, signed calibration load, board
// installation. Failure short-circuits before the next side effect. The
// caller starts navigation/GNC only after Ok with no unhandled degradation.
FlightPreflightStatus flight_preflight_init(
    const FlightPreflightInputs& inputs,
    FlightPreflightOutputs* outputs) noexcept;

}  // namespace jihad::runtime
