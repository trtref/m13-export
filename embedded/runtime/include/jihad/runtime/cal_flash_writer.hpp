// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/cal_flash_writer.hpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// J-BPI.7.5.CAL-K3-WRITER — CAL section erase/program/verify writer.
//
// This is the board-facing persistence step missing after K1/K2:
// calibration_loader.cpp can read a CalibrationRecord at boot, but no
// runtime helper committed a signed record into the CAL NVM partition.
// The concrete board backend implements IFlashWriter; this helper owns
// the invariant ordering:
//
//   validate record -> erase partition -> program bytes -> read-back verify
//
// Success is reported only after verify passes. The physical erase/program
// atomicity depends on the board backend and bench procedure; this helper
// provides the fail-loud transaction boundary used by host tests and the
// backend flash endpoint.

#pragma once

#include "jihad/runtime/calibration_loader.hpp"
#include "jihad/runtime/i_flash_writer.hpp"

#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

class ICalibrationEd25519Verifier;

enum class CalFlashWriteStatus : int {
    OK = 0,
    InvalidRecord = 1,
    SignatureInvalid = 2,
    EraseFailed = 3,
    ProgramFailed = 4,
    VerifyFailed = 5,
};

constexpr const char* to_string(CalFlashWriteStatus s) noexcept {
    switch (s) {
        case CalFlashWriteStatus::OK:               return "ok";
        case CalFlashWriteStatus::InvalidRecord:    return "invalid_record";
        case CalFlashWriteStatus::SignatureInvalid: return "signature_invalid";
        case CalFlashWriteStatus::EraseFailed:      return "erase_failed";
        case CalFlashWriteStatus::ProgramFailed:    return "program_failed";
        case CalFlashWriteStatus::VerifyFailed:     return "verify_failed";
    }
    return "unknown";
}

struct CalFlashWriteReport {
    CalFlashWriteStatus status {CalFlashWriteStatus::InvalidRecord};
    FlashStatus         flash_status {FlashStatus::OK};
    LoadResult          load_result {LoadResult::OK};
    std::size_t         bytes_written {0};
    std::uint32_t       crc32 {0};
};

// CRC32/IEEE over the exact bytes sent to the CAL partition. Kept here so
// runtime tests, endpoint audit rows, and future bridge frames can compare
// the same value without parsing CalibrationRecord fields.
std::uint32_t calibration_record_crc32(const CalibrationRecord& record) noexcept;

// Persist one complete CalibrationRecord through the injected flash writer.
// The function never throws and never reports OK until verify() confirms the
// record byte-for-byte in the target partition.
CalFlashWriteStatus write_calibration_record(
    IFlashWriter& writer,
    const CalibrationRecord& record,
    CalFlashWriteReport* report = nullptr) noexcept;

CalFlashWriteStatus write_calibration_record_with_signature_verifier(
    IFlashWriter& writer,
    const CalibrationRecord& record,
    const std::uint8_t public_key[32],
    ICalibrationEd25519Verifier& verifier,
    CalFlashWriteReport* report = nullptr) noexcept;

}  // namespace jihad::runtime
