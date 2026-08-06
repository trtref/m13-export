// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-RT-BIT-001 SR-CAL-001

#include "jihad/runtime/flight_preflight_init.hpp"

#include <cstring>

#include <gtest/gtest.h>

namespace {

namespace jr = jihad::runtime;

std::uint64_t g_now_us = 0U;
int g_loader_calls = 0;
int g_installer_calls = 0;
bool g_install_result = true;
jr::LoadResult g_load_result = jr::LoadResult::OK;

std::uint64_t monotonic_now() noexcept {
    g_now_us += 10U;
    return g_now_us;
}

std::uint64_t timeout_now() noexcept {
    g_now_us += 1'000U;
    return g_now_us;
}

jr::LoadResult fake_loader(jr::CalibrationRecord* output) noexcept {
    ++g_loader_calls;
    if (output != nullptr && g_load_result == jr::LoadResult::OK) {
        output->magic = jr::kCalibrationMagic;
        output->schema_version = jr::kCalibrationSchemaVersion;
        output->gyro_bias_x = 1.25F;
    }
    return g_load_result;
}

bool fake_installer(const jr::CalibrationRecord& record) noexcept {
    ++g_installer_calls;
    return g_install_result && record.magic == jr::kCalibrationMagic;
}

class SensorProbe final : public jr::ISensorProbe {
public:
    explicit SensorProbe(bool pass) noexcept : pass_(pass) {}

    const char* name() const noexcept override { return "imu"; }
    std::uint32_t expected_id() const noexcept override { return 0x47U; }
    bool probe(std::uint32_t* actual,
               jr::BitProbeResult* result) noexcept override {
        if (actual != nullptr) {
            *actual = pass_ ? 0x47U : 0U;
        }
        if (result != nullptr) {
            result->ok = pass_;
            result->error_code = pass_ ? 0U : 17U;
            if (!pass_) {
                std::strncpy(result->detail, "imu probe failed",
                             jr::BitProbeResult::kDetailCap - 1U);
            }
        }
        return pass_;
    }

private:
    bool pass_;
};

class FlightPreflightInitTest : public ::testing::Test {
protected:
    void SetUp() override {
        g_now_us = 0U;
        g_loader_calls = 0;
        g_installer_calls = 0;
        g_install_result = true;
        g_load_result = jr::LoadResult::OK;
    }
};

TEST_F(FlightPreflightInitTest, EmptyExplicitInvocationDoesNoWork) {
    jr::FlightPreflightInputs inputs{};
    jr::FlightPreflightOutputs outputs{};
    EXPECT_EQ(jr::FlightPreflightStatus::Ok,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_FALSE(outputs.bit_executed);
    EXPECT_FALSE(outputs.calibration_attempted);
}

TEST_F(FlightPreflightInitTest, NullOutputFailsBeforeAnyWork) {
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    EXPECT_EQ(jr::FlightPreflightStatus::InvalidArguments,
              jr::flight_preflight_init(inputs, nullptr));
    EXPECT_EQ(0, g_loader_calls);
}

TEST_F(FlightPreflightInitTest, CalibrationModeShortCircuitsBitAndFlash) {
    SensorProbe sensor{true};
    jr::BitRunner bit{};
    ASSERT_EQ(0, bit.add_sensor(&sensor));
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_mode = true;
    inputs.bit = &bit;
    inputs.bit_now = &monotonic_now;
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::CalibrationMode,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.calibration_mode_active);
    EXPECT_FALSE(outputs.bit_executed);
    EXPECT_EQ(0, g_loader_calls);
}

TEST_F(FlightPreflightInitTest, PassingBitPrecedesCalibrationInstall) {
    SensorProbe sensor{true};
    jr::BitRunner bit{};
    ASSERT_EQ(0, bit.add_sensor(&sensor));
    jr::FlightPreflightInputs inputs{};
    inputs.bit = &bit;
    inputs.bit_now = &monotonic_now;
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::Ok,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.bit_executed);
    EXPECT_EQ(jr::BitStatus::Passed, outputs.bit_report.status);
    EXPECT_TRUE(outputs.calibration_loaded);
    EXPECT_TRUE(outputs.calibration_installed);
    EXPECT_EQ(1, g_loader_calls);
    EXPECT_EQ(1, g_installer_calls);
}

TEST_F(FlightPreflightInitTest, BitWithoutClockFailsBeforeFlashRead) {
    SensorProbe sensor{true};
    jr::BitRunner bit{};
    ASSERT_EQ(0, bit.add_sensor(&sensor));
    jr::FlightPreflightInputs inputs{};
    inputs.bit = &bit;
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::BitNullProvider,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_FALSE(outputs.bit_executed);
    EXPECT_EQ(0, g_loader_calls);
}

TEST_F(FlightPreflightInitTest, FailedBitShortCircuitsCalibration) {
    SensorProbe sensor{false};
    jr::BitRunner bit{};
    ASSERT_EQ(0, bit.add_sensor(&sensor));
    jr::FlightPreflightInputs inputs{};
    inputs.bit = &bit;
    inputs.bit_now = &monotonic_now;
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::BitFailed,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.bit_executed);
    EXPECT_EQ(jr::BitStatus::Failed, outputs.bit_report.status);
    EXPECT_EQ(0, g_loader_calls);
    EXPECT_NE(nullptr, std::strstr(outputs.reason, "imu"));
}

TEST_F(FlightPreflightInitTest, BitTimeoutIsAVisibleFailure) {
    SensorProbe sensor{true};
    jr::BitConfig config{};
    config.total_timeout_us = 1U;
    jr::BitRunner bit{config};
    ASSERT_EQ(0, bit.add_sensor(&sensor));
    jr::FlightPreflightInputs inputs{};
    inputs.bit = &bit;
    inputs.bit_now = &timeout_now;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::BitFailed,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_EQ(jr::BitStatus::Timeout, outputs.bit_report.status);
}

TEST_F(FlightPreflightInitTest, RequestedCalibrationRequiresBothSeams) {
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    jr::FlightPreflightOutputs outputs{};
    EXPECT_EQ(jr::FlightPreflightStatus::CalibrationLoaderMissing,
              jr::flight_preflight_init(inputs, &outputs));

    inputs.calibration_loader = &fake_loader;
    EXPECT_EQ(jr::FlightPreflightStatus::CalibrationInstallerMissing,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_EQ(0, g_loader_calls);
}

TEST_F(FlightPreflightInitTest, RequiredCalibrationFailsClosed) {
    g_load_result = jr::LoadResult::SignatureUnverified;
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::CalibrationLoadFailed,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.calibration_attempted);
    EXPECT_FALSE(outputs.calibration_loaded);
    EXPECT_EQ(0, g_installer_calls);
    EXPECT_STREQ("signature_invalid", outputs.reason);
}

TEST_F(FlightPreflightInitTest, AdvisoryCalibrationIsExplicitlyDegraded) {
    g_load_result = jr::LoadResult::UninitializedFlash;
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_policy = jr::CalibrationBootPolicy::Advisory;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::Ok,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.degraded);
    EXPECT_FALSE(outputs.calibration_installed);
    EXPECT_STREQ("uninitialized", outputs.reason);
}

TEST_F(FlightPreflightInitTest, InstallerFailureCannotMasqueradeAsLoaded) {
    g_install_result = false;
    jr::FlightPreflightInputs inputs{};
    inputs.calibration_policy = jr::CalibrationBootPolicy::Required;
    inputs.calibration_loader = &fake_loader;
    inputs.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};

    EXPECT_EQ(jr::FlightPreflightStatus::CalibrationInstallFailed,
              jr::flight_preflight_init(inputs, &outputs));
    EXPECT_TRUE(outputs.calibration_loaded);
    EXPECT_FALSE(outputs.calibration_installed);
    EXPECT_EQ(1, g_installer_calls);
}

TEST_F(FlightPreflightInitTest, ReentrantCallClearsStaleDiagnostics) {
    g_load_result = jr::LoadResult::MagicMismatch;
    jr::FlightPreflightInputs failing{};
    failing.calibration_policy = jr::CalibrationBootPolicy::Required;
    failing.calibration_loader = &fake_loader;
    failing.calibration_installer = &fake_installer;
    jr::FlightPreflightOutputs outputs{};
    ASSERT_EQ(jr::FlightPreflightStatus::CalibrationLoadFailed,
              jr::flight_preflight_init(failing, &outputs));
    ASSERT_NE('\0', outputs.reason[0]);

    jr::FlightPreflightInputs empty{};
    EXPECT_EQ(jr::FlightPreflightStatus::Ok,
              jr::flight_preflight_init(empty, &outputs));
    EXPECT_EQ('\0', outputs.reason[0]);
    EXPECT_FALSE(outputs.calibration_attempted);
}

}  // namespace
