// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_cal_flash_writer.cpp
// @req SR-CAL-001
//
// J-BPI.7.5.CAL-K3-WRITER — host tests for CAL erase/program/verify.

#include "jihad/runtime/cal_flash_writer.hpp"
#include "jihad/runtime/cal_signature.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cstring>
#include <vector>

namespace {

using jihad::runtime::CalFlashWriteReport;
using jihad::runtime::CalFlashWriteStatus;
using jihad::runtime::CalibrationRecord;
using jihad::runtime::FlashStatus;
using jihad::runtime::IFlashWriter;
using jihad::runtime::LoadResult;

constexpr std::array<std::uint8_t, 32> kTestPublicKey = {
    0x21, 0x52, 0xf8, 0xd1, 0x9b, 0x79, 0x1d, 0x24,
    0x45, 0x32, 0x42, 0xe1, 0x5f, 0x2e, 0xab, 0x6c,
    0xb7, 0xcf, 0xfa, 0x7b, 0x6a, 0x5e, 0xd3, 0x00,
    0x97, 0x96, 0x0e, 0x06, 0x98, 0x81, 0xdb, 0x12,
};

constexpr std::array<std::uint8_t, 64> kTestSignature = {
    0x61, 0x2d, 0x64, 0x50, 0x8d, 0x4b, 0x6d, 0xe8,
    0x7f, 0x12, 0x80, 0xa8, 0x21, 0xed, 0xeb, 0x7c,
    0x6f, 0x0e, 0x46, 0xd2, 0xa7, 0xe3, 0x11, 0x59,
    0xad, 0xc1, 0x6e, 0x58, 0x58, 0xf7, 0x1f, 0x73,
    0xc2, 0x43, 0xff, 0x26, 0x73, 0x62, 0x3e, 0x44,
    0xeb, 0xcb, 0x55, 0x1a, 0x22, 0xa1, 0x44, 0xb8,
    0x22, 0x1c, 0xc2, 0x97, 0x8e, 0x0e, 0x8a, 0xdb,
    0xa2, 0xcf, 0xb7, 0xd6, 0x2a, 0x8b, 0x46, 0x04,
};

void require_backend() {
    if (!jihad::runtime::calibration_signature_backend_available()) {
        GTEST_SKIP() << "CAL Ed25519 backend unavailable: "
                     << jihad::runtime::calibration_signature_backend_name();
    }
}

class MemoryFlashWriter final : public IFlashWriter {
public:
    explicit MemoryFlashWriter(std::size_t capacity = 4096)
        : storage_(capacity, 0xFFu) {}

    FlashStatus erase_partition() noexcept override {
        ++erase_calls;
        if (erase_status != FlashStatus::OK) return erase_status;
        std::fill(storage_.begin(), storage_.end(), 0xFFu);
        return FlashStatus::OK;
    }

    FlashStatus program(const void* src, std::size_t len) noexcept override {
        ++program_calls;
        if (program_status != FlashStatus::OK) return program_status;
        if (src == nullptr || len > storage_.size()) {
            return FlashStatus::InvalidAddress;
        }
        const auto* bytes = static_cast<const std::uint8_t*>(src);
        std::copy(bytes, bytes + len, storage_.begin());
        return FlashStatus::OK;
    }

    FlashStatus verify(const void* expected, std::size_t len) noexcept override {
        ++verify_calls;
        if (verify_status != FlashStatus::OK) return verify_status;
        if (expected == nullptr || len > storage_.size()) {
            return FlashStatus::InvalidAddress;
        }
        const auto* bytes = static_cast<const std::uint8_t*>(expected);
        return std::equal(bytes, bytes + len, storage_.begin())
            ? FlashStatus::OK
            : FlashStatus::VerifyMismatch;
    }

    const std::vector<std::uint8_t>& storage() const noexcept { return storage_; }

    FlashStatus erase_status {FlashStatus::OK};
    FlashStatus program_status {FlashStatus::OK};
    FlashStatus verify_status {FlashStatus::OK};
    int erase_calls {0};
    int program_calls {0};
    int verify_calls {0};

private:
    std::vector<std::uint8_t> storage_;
};

CalibrationRecord valid_record() {
    CalibrationRecord rec {};
    rec.magic = jihad::runtime::kCalibrationMagic;
    rec.schema_version = jihad::runtime::kCalibrationSchemaVersion;
    rec.payload_size = sizeof(CalibrationRecord) - sizeof(rec.signature);
    rec.reserved_header = 7u;
    rec.gyro_bias_x = 0.01f;
    rec.gyro_bias_y = -0.02f;
    rec.gyro_bias_z = 0.03f;
    rec.accel_bias_x = 0.10f;
    rec.accel_bias_y = -0.20f;
    rec.accel_bias_z = 0.30f;
    rec.accel_scale_x = 1.01f;
    rec.accel_scale_y = 0.99f;
    rec.accel_scale_z = 1.02f;
    rec.imu_temp_c = 22.5f;
    rec.mag_hard_iron_x = 4.0f;
    rec.mag_hard_iron_y = -5.0f;
    rec.mag_hard_iron_z = 6.0f;
    rec.mag_soft_iron[0] = 1.0f;
    rec.mag_soft_iron[1] = 0.01f;
    rec.mag_soft_iron[2] = 0.0f;
    rec.mag_soft_iron[3] = 0.02f;
    rec.mag_soft_iron[4] = 1.0f;
    rec.mag_soft_iron[5] = 0.03f;
    rec.mag_soft_iron[6] = 0.0f;
    rec.mag_soft_iron[7] = 0.04f;
    rec.mag_soft_iron[8] = 1.0f;
    rec.baro_offset_pa = 12.0f;
    rec.pitot_zero_pa = -3.0f;
    rec.calibrated_at_unix_s = 1'781'000'000ull;
    std::copy(kTestSignature.begin(), kTestSignature.end(), rec.signature);
    return rec;
}

CalFlashWriteStatus write_with_test_key(
    MemoryFlashWriter& writer,
    const CalibrationRecord& rec,
    CalFlashWriteReport* report) {
    return jihad::runtime::write_calibration_record_with_signature_verifier(
        writer,
        rec,
        kTestPublicKey.data(),
        jihad::runtime::calibration_signature_default_verifier(),
        report);
}

}  // namespace

TEST(CalFlashWriter, WritesRecordAndLoaderReadsItBack) {
    require_backend();
    MemoryFlashWriter writer;
    const CalibrationRecord rec = valid_record();
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, rec, &report);

    EXPECT_EQ(st, CalFlashWriteStatus::OK);
    EXPECT_EQ(report.status, CalFlashWriteStatus::OK);
    EXPECT_EQ(report.bytes_written, sizeof(CalibrationRecord));
    EXPECT_NE(report.crc32, 0u);
    EXPECT_EQ(writer.erase_calls, 1);
    EXPECT_EQ(writer.program_calls, 1);
    EXPECT_EQ(writer.verify_calls, 1);

    CalibrationRecord loaded {};
    const auto load = jihad::runtime::load_calibration_with_signature_verifier(
        writer.storage().data(),
        writer.storage().size(),
        &loaded,
        kTestPublicKey.data(),
        jihad::runtime::calibration_signature_default_verifier());
    ASSERT_EQ(load, LoadResult::OK);
    EXPECT_EQ(loaded.reserved_header, rec.reserved_header);
    EXPECT_FLOAT_EQ(loaded.gyro_bias_y, rec.gyro_bias_y);
    EXPECT_FLOAT_EQ(loaded.accel_scale_z, rec.accel_scale_z);
}

TEST(CalFlashWriter, RejectsBadRecordBeforeErase) {
    require_backend();
    MemoryFlashWriter writer;
    CalibrationRecord rec = valid_record();
    rec.magic = 0u;
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, rec, &report);

    EXPECT_EQ(st, CalFlashWriteStatus::InvalidRecord);
    EXPECT_EQ(report.load_result, LoadResult::MagicMismatch);
    EXPECT_EQ(writer.erase_calls, 0);
    EXPECT_EQ(writer.program_calls, 0);
    EXPECT_EQ(writer.verify_calls, 0);
}

TEST(CalFlashWriter, RejectsEd25519SignatureFailureBeforeErase) {
    require_backend();
    MemoryFlashWriter writer;
    CalibrationRecord rec = valid_record();
    rec.gyro_bias_y += 0.5f;
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, rec, &report);

    EXPECT_EQ(st, CalFlashWriteStatus::SignatureInvalid);
    EXPECT_EQ(report.load_result, LoadResult::SignatureUnverified);
    EXPECT_EQ(writer.erase_calls, 0);
    EXPECT_EQ(writer.program_calls, 0);
    EXPECT_EQ(writer.verify_calls, 0);
}

TEST(CalFlashWriter, MapsEraseFailure) {
    require_backend();
    MemoryFlashWriter writer;
    writer.erase_status = FlashStatus::EraseFailed;
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, valid_record(), &report);

    EXPECT_EQ(st, CalFlashWriteStatus::EraseFailed);
    EXPECT_EQ(report.flash_status, FlashStatus::EraseFailed);
    EXPECT_EQ(writer.erase_calls, 1);
    EXPECT_EQ(writer.program_calls, 0);
    EXPECT_EQ(writer.verify_calls, 0);
}

TEST(CalFlashWriter, MapsProgramFailure) {
    require_backend();
    MemoryFlashWriter writer;
    writer.program_status = FlashStatus::ProgramFailed;
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, valid_record(), &report);

    EXPECT_EQ(st, CalFlashWriteStatus::ProgramFailed);
    EXPECT_EQ(report.flash_status, FlashStatus::ProgramFailed);
    EXPECT_EQ(writer.erase_calls, 1);
    EXPECT_EQ(writer.program_calls, 1);
    EXPECT_EQ(writer.verify_calls, 0);
}

TEST(CalFlashWriter, MapsVerifyFailure) {
    require_backend();
    MemoryFlashWriter writer;
    writer.verify_status = FlashStatus::VerifyMismatch;
    CalFlashWriteReport report {};

    const auto st = write_with_test_key(writer, valid_record(), &report);

    EXPECT_EQ(st, CalFlashWriteStatus::VerifyFailed);
    EXPECT_EQ(report.flash_status, FlashStatus::VerifyMismatch);
    EXPECT_EQ(report.bytes_written, sizeof(CalibrationRecord));
    EXPECT_EQ(writer.erase_calls, 1);
    EXPECT_EQ(writer.program_calls, 1);
    EXPECT_EQ(writer.verify_calls, 1);
}
