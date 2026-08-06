// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/cal_flash_writer.cpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// J-BPI.7.5.CAL-K3-WRITER — implementation of the CAL section writer.

#include "jihad/runtime/cal_flash_writer.hpp"

#include "jihad/runtime/cal_signature.hpp"

namespace jihad::runtime {

namespace {

std::uint32_t crc32_bytes(const std::uint8_t* data, std::size_t len) noexcept {
    std::uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < len; ++i) {
        crc ^= static_cast<std::uint32_t>(data[i]);
        for (int bit = 0; bit < 8; ++bit) {
            const std::uint32_t mask = 0u - (crc & 1u);
            crc = (crc >> 1u) ^ (0xEDB88320u & mask);
        }
    }
    return ~crc;
}

void fill_report(CalFlashWriteReport* report,
                 CalFlashWriteStatus status,
                 FlashStatus flash_status,
                 LoadResult load_result,
                 std::size_t bytes_written,
                 std::uint32_t crc32) noexcept {
    if (report == nullptr) return;
    report->status = status;
    report->flash_status = flash_status;
    report->load_result = load_result;
    report->bytes_written = bytes_written;
    report->crc32 = crc32;
}

CalFlashWriteStatus map_flash_failure(FlashStatus st,
                                      CalFlashWriteStatus op_status) noexcept {
    if (st == FlashStatus::OK) return CalFlashWriteStatus::OK;
    if (st == FlashStatus::EraseFailed) return CalFlashWriteStatus::EraseFailed;
    if (st == FlashStatus::ProgramFailed) return CalFlashWriteStatus::ProgramFailed;
    if (st == FlashStatus::VerifyMismatch) return CalFlashWriteStatus::VerifyFailed;
    return op_status;
}

CalFlashWriteStatus write_checked_record(
    IFlashWriter& writer,
    const CalibrationRecord& record,
    CalFlashWriteReport* report,
    LoadResult load) noexcept {
    const std::uint32_t crc = calibration_record_crc32(record);
    if (load != LoadResult::OK) {
        fill_report(report,
                    load == LoadResult::SignatureUnverified
                        ? CalFlashWriteStatus::SignatureInvalid
                        : CalFlashWriteStatus::InvalidRecord,
                    FlashStatus::OK,
                    load,
                    0,
                    crc);
        return load == LoadResult::SignatureUnverified
            ? CalFlashWriteStatus::SignatureInvalid
            : CalFlashWriteStatus::InvalidRecord;
    }

    FlashStatus st = writer.erase_partition();
    if (st != FlashStatus::OK) {
        const auto mapped = map_flash_failure(st, CalFlashWriteStatus::EraseFailed);
        fill_report(report, mapped, st, LoadResult::OK, 0, crc);
        return mapped;
    }

    st = writer.program(&record, sizeof(record));
    if (st != FlashStatus::OK) {
        const auto mapped = map_flash_failure(st, CalFlashWriteStatus::ProgramFailed);
        fill_report(report, mapped, st, LoadResult::OK, 0, crc);
        return mapped;
    }

    st = writer.verify(&record, sizeof(record));
    if (st != FlashStatus::OK) {
        const auto mapped = map_flash_failure(st, CalFlashWriteStatus::VerifyFailed);
        fill_report(report, mapped, st, LoadResult::OK, sizeof(record), crc);
        return mapped;
    }

    fill_report(report, CalFlashWriteStatus::OK, FlashStatus::OK,
                LoadResult::OK, sizeof(record), crc);
    return CalFlashWriteStatus::OK;
}

}  // namespace

std::uint32_t calibration_record_crc32(const CalibrationRecord& record) noexcept {
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(&record);
    return crc32_bytes(bytes, sizeof(CalibrationRecord));
}

CalFlashWriteStatus write_calibration_record(
    IFlashWriter& writer,
    const CalibrationRecord& record,
    CalFlashWriteReport* report) noexcept {
    CalibrationRecord parsed {};
    const LoadResult load = load_calibration(&record, sizeof(record), &parsed);
    return write_checked_record(writer, record, report, load);
}

CalFlashWriteStatus write_calibration_record_with_signature_verifier(
    IFlashWriter& writer,
    const CalibrationRecord& record,
    const std::uint8_t public_key[32],
    ICalibrationEd25519Verifier& verifier,
    CalFlashWriteReport* report) noexcept {
    CalibrationRecord parsed {};
    const LoadResult load = load_calibration_with_signature_verifier(
        &record, sizeof(record), &parsed, public_key, verifier);
    return write_checked_record(writer, record, report, load);
}

}  // namespace jihad::runtime
