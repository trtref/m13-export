// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-BIT-001 SR-CAL-001
// CATEGORY: flight_essential

#include "jihad/runtime/flight_preflight_init.hpp"

namespace jihad::runtime {
namespace {

void copy_reason(char* destination, std::size_t capacity,
                 const char* source) noexcept {
    if (destination == nullptr || capacity == 0U) {
        return;
    }
    destination[0] = '\0';
    if (source == nullptr) {
        return;
    }
    std::size_t index = 0U;
    while (index + 1U < capacity && source[index] != '\0') {
        destination[index] = source[index];
        ++index;
    }
    destination[index] = '\0';
}

FlightPreflightStatus fail(FlightPreflightOutputs* outputs,
                           FlightPreflightStatus status,
                           const char* reason) noexcept {
    outputs->status = status;
    copy_reason(outputs->reason, FlightPreflightOutputs::kReasonCap, reason);
    return status;
}

}  // namespace

FlightPreflightStatus flight_preflight_init(
    const FlightPreflightInputs& inputs,
    FlightPreflightOutputs* outputs) noexcept {
    if (outputs == nullptr) {
        return FlightPreflightStatus::InvalidArguments;
    }
    *outputs = FlightPreflightOutputs{};

    if (inputs.calibration_mode) {
        outputs->calibration_mode_active = true;
        outputs->status = FlightPreflightStatus::CalibrationMode;
        return outputs->status;
    }

    if (inputs.bit != nullptr) {
        if (inputs.bit_now == nullptr) {
            return fail(outputs, FlightPreflightStatus::BitNullProvider,
                        "BIT requires a monotonic clock provider");
        }
        outputs->bit_report = inputs.bit->run(inputs.bit_now);
        outputs->bit_executed = true;
        if (outputs->bit_report.status != BitStatus::Passed) {
            const char* reason = outputs->bit_report.failure_reason;
            if (reason[0] == '\0') {
                reason = outputs->bit_report.status == BitStatus::Timeout
                    ? "BIT timed out" : "BIT failed";
            }
            return fail(outputs, FlightPreflightStatus::BitFailed, reason);
        }
    }

    if (inputs.calibration_policy == CalibrationBootPolicy::NotRequested) {
        outputs->status = FlightPreflightStatus::Ok;
        return outputs->status;
    }
    if (inputs.calibration_loader == nullptr) {
        return fail(outputs, FlightPreflightStatus::CalibrationLoaderMissing,
                    "calibration policy requires a loader");
    }
    if (inputs.calibration_installer == nullptr) {
        return fail(outputs,
                    FlightPreflightStatus::CalibrationInstallerMissing,
                    "calibration policy requires a board installer");
    }

    outputs->calibration_attempted = true;
    outputs->calibration_load_result =
        inputs.calibration_loader(&outputs->calibration);
    if (outputs->calibration_load_result != LoadResult::OK) {
        if (inputs.calibration_policy == CalibrationBootPolicy::Advisory) {
            outputs->degraded = true;
            copy_reason(outputs->reason, FlightPreflightOutputs::kReasonCap,
                        to_string(outputs->calibration_load_result));
            outputs->status = FlightPreflightStatus::Ok;
            return outputs->status;
        }
        return fail(outputs, FlightPreflightStatus::CalibrationLoadFailed,
                    to_string(outputs->calibration_load_result));
    }
    outputs->calibration_loaded = true;

    if (!inputs.calibration_installer(outputs->calibration)) {
        return fail(outputs, FlightPreflightStatus::CalibrationInstallFailed,
                    "board rejected the calibration record");
    }
    outputs->calibration_installed = true;
    outputs->status = FlightPreflightStatus::Ok;
    return outputs->status;
}

}  // namespace jihad::runtime
