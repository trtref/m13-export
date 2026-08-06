// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-PREFLIGHT-001

#include <gtest/gtest.h>

#include "boards/mpilot-h753/hardware_preflight.hpp"

#include <array>
#include <cstddef>
#include <cstdint>

namespace brd = jihad::boards::mpilot_h753;
namespace firmware = jihad::firmware;
namespace hal = jihad::hal;

namespace {

class FakeImu final : public hal::IIMU {
public:
  hal::HalStatus init() override { return init_status; }
  hal::ImuSample read() override { return sample; }
  double nominal_rate_hz() const override { return 1000.0; }
  const char *name() const override { return "preflight-fake-imu"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::ImuSample sample{{0.1, 0.2, 0.3},
                        {1.0, 2.0, 9.8},
                        25.0,
                        100U,
                        1U,
                        hal::HalStatus::OK};
};

class FakeMag final : public hal::IMag {
public:
  hal::HalStatus init() override { return init_status; }
  hal::MagSample read() override { return sample; }
  double nominal_rate_hz() const override { return 100.0; }
  const char *name() const override { return "preflight-fake-mag"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::MagSample sample{{100.0, 20.0, -40.0},
                        24.0,
                        101U,
                        1U,
                        hal::HalStatus::OK};
};

class FakeBaro final : public hal::IBaro {
public:
  hal::HalStatus init() override { return init_status; }
  hal::BaroSample read() override { return sample; }
  double nominal_rate_hz() const override { return 50.0; }
  const char *name() const override { return "preflight-fake-baro"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::BaroSample sample{101325.0, 25.0, 0.0, 102U, 1U,
                         hal::HalStatus::OK};
};

class FakePower final : public hal::IPower {
public:
  hal::HalStatus init() override { return init_status; }
  hal::PowerSample read() override { return sample; }
  double nominal_rate_hz() const override { return 20.0; }
  const char *name() const override { return "preflight-fake-power"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::PowerSample sample{24.0, 1.0, 24.0, 0.001, 103U,
                          hal::HalStatus::OK};
};

class FakeStorage final : public hal::IStorage {
public:
  hal::HalStatus init() override { return init_status; }
  hal::HalStatus read(std::uint32_t, std::uint8_t *destination,
                      std::uint32_t length) override {
    if (destination == nullptr) {
      return hal::HalStatus::INVALID_PARAM;
    }
    for (std::uint32_t index = 0U; index < length; ++index) {
      destination[index] = 0U;
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(std::uint32_t, const std::uint8_t *source,
                       std::uint32_t) override {
    return source == nullptr ? hal::HalStatus::INVALID_PARAM
                             : hal::HalStatus::OK;
  }
  std::uint32_t capacity_bytes() const override { return 65'536U; }
  const char *name() const override { return "preflight-fake-storage"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
};

void make_slot_ready(brd::SensorSlotStatus &slot) noexcept {
  slot.selected = true;
  slot.bus_open = true;
  slot.driver_present = true;
}

struct ProbeFixture final {
  ProbeFixture() noexcept {
    buses.configuration = {
        firmware::HardwareConfigurationValidationCode::Ready,
        firmware::HardwareConfigurationTable::None,
        0U,
    };
    buses.all_assignments_consumed = true;
    make_slot_ready(buses.imu_primary);
    make_slot_ready(buses.imu_redundant_0);
    make_slot_ready(buses.imu_redundant_1);
    make_slot_ready(buses.mag);
    make_slot_ready(buses.baro);
    make_slot_ready(buses.power_pm1);
    make_slot_ready(buses.power_pm2);
    make_slot_ready(buses.config_fram);
    peripherals.imu_primary = &imu_primary;
    peripherals.imu_redundant_0 = &imu_redundant_0;
    peripherals.imu_redundant_1 = &imu_redundant_1;
    peripherals.mag = &mag;
    peripherals.baro = &baro;
    peripherals.power_pm1 = &power_pm1;
    peripherals.power_pm2 = &power_pm2;
    peripherals.config_fram = &storage;
    inputs = {&buses, &peripherals};
  }

  FakeImu imu_primary{};
  FakeImu imu_redundant_0{};
  FakeImu imu_redundant_1{};
  FakeMag mag{};
  FakeBaro baro{};
  FakePower power_pm1{};
  FakePower power_pm2{};
  FakeStorage storage{};
  brd::SensorBusInitReport buses{};
  brd::BoardPeripherals peripherals{};
  brd::HardwarePreflightProbeInputs inputs{};
};

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";

constexpr const char *kDrivers[] = {
    "driver/drivers_baro_bmp388",      "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",     "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",       "driver/drivers_power_ina228",
    "driver/drivers_storage_fm25v05",
};
constexpr const char *kEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
};
constexpr const char *kLinsPins[] = {"CS=PI4"};
constexpr const char *kIimPins[] = {"CS=PH5"};
constexpr const char *kIcmPins[] = {"CS=PI9"};
constexpr const char *kMagPins[] = {"0x10"};
constexpr const char *kBaroPins[] = {"0x76"};
constexpr const char *kPowerPins[] = {"INA228 @0x41"};
constexpr const char *kFramPins[] = {"CS=PG7"};

constexpr firmware::HardwareConfigurationAssignmentView kAssignments[]{
    {"onboard-baro", "driver/drivers_baro_bmp388",
     "endpoint/mpilot-h753/baro", "i2c", "I2C2", "0x76", nullptr,
     "rail/onboard-baro", nullptr, {kBaroPins, 1U}},
    {"onboard-config-fram", "driver/drivers_storage_fm25v05",
     "endpoint/mpilot-h753/config_fram", "spi", "SPI5", nullptr, nullptr,
     "rail/onboard-config-fram", nullptr, {kFramPins, 1U}},
    {"onboard-imu-primary", "driver/drivers_imu_lins688bf",
     "endpoint/mpilot-h753/imu_primary", "spi", "SPI3", nullptr, nullptr,
     "rail/onboard-imu-primary", nullptr, {kLinsPins, 1U}},
    {"onboard-imu-redundant-0", "driver/drivers_imu_icm45686",
     "endpoint/mpilot-h753/imu_redundant_0", "spi", "SPI1", nullptr,
     nullptr, "rail/onboard-imu-redundant-0", nullptr, {kIcmPins, 1U}},
    {"onboard-imu-redundant-1", "driver/drivers_imu_iim42652",
     "endpoint/mpilot-h753/imu_redundant_1", "spi", "SPI2", nullptr,
     nullptr, "rail/onboard-imu-redundant-1", nullptr, {kIimPins, 1U}},
    {"onboard-mag", "driver/drivers_mag_bmm150", "endpoint/mpilot-h753/mag",
     "i2c", "I2C4", "0x10", nullptr, "rail/onboard-mag", nullptr,
     {kMagPins, 1U}},
    {"onboard-power-monitor-pm1", "driver/drivers_power_ina228",
     "endpoint/mpilot-h753/power_monitor_pm1", "i2c", "I2C1", "0x41",
     nullptr, "rail/onboard-power-monitor-pm1", nullptr, {kPowerPins, 1U}},
    {"onboard-power-monitor-pm2", "driver/drivers_power_ina228",
     "endpoint/mpilot-h753/power_monitor_pm2", "i2c", "I2C2", "0x41",
     nullptr, "rail/onboard-power-monitor-pm2", nullptr, {kPowerPins, 1U}},
};

firmware::HardwareConfigurationManifestView
manifest(const char *purpose = "hardware_preflight") noexcept {
  return {
      true,
      "mpilot-preflight-test",
      7U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kDrivers, 7U},
      {nullptr, 0U},
      {kEndpoints, 8U},
      {kAssignments, 8U},
      purpose,
  };
}

MpilotHardwarePreflightReport snapshot_published_report() noexcept {
  MpilotHardwarePreflightReport snapshot{};
  auto *destination = reinterpret_cast<std::uint8_t *>(&snapshot);
  const auto *source = reinterpret_cast<const volatile std::uint8_t *>(
      &g_mpilot_hardware_preflight_report);
  for (std::size_t index = 0U; index < sizeof(snapshot); ++index) {
    destination[index] = source[index];
  }
  return snapshot;
}

} // namespace

TEST(MpilotHardwarePreflight, WrongPurposeFallsBackToBoardPreflightProbe) {
  ProbeFixture fixture;
  const auto configuration = manifest("flight");
  const auto report =
      brd::hardware_preflight_run(nullptr, &configuration, &fixture.inputs);

  EXPECT_EQ(report.overall_status, MPILOT_PREFLIGHT_PASSED);
  EXPECT_EQ(report.configuration_validation_code,
            static_cast<std::uint8_t>(
                firmware::HardwareConfigurationValidationCode::Ready));
  EXPECT_STREQ(report.configuration_id, "mpilot-h753-direct-preflight");
  EXPECT_EQ(report.configuration_version, 1U);
  EXPECT_EQ(report.attempted_device_count, 8U);
  EXPECT_EQ(report.sampled_device_count, 8U);
  EXPECT_EQ(report.completion_marker, 0U);
}

TEST(MpilotHardwarePreflight,
     ProbesCompleteImmutableDeviceSetAndDedicatedSramScratch) {
  ProbeFixture fixture;
  const auto configuration = manifest();
  const auto report =
      brd::hardware_preflight_run(nullptr, &configuration, &fixture.inputs);

  ASSERT_EQ(report.overall_status, MPILOT_PREFLIGHT_PASSED);
  EXPECT_EQ(report.memory_self_test_status, MPILOT_PREFLIGHT_MEMORY_PASSED);
  EXPECT_EQ(report.configuration_version, 7U);
  EXPECT_STREQ(report.configuration_id, "mpilot-preflight-test");
  EXPECT_STREQ(report.configuration_sha256, kDigest);
  EXPECT_STREQ(report.catalog_snapshot_sha256, kDigest);
  EXPECT_STREQ(report.topology_fingerprint, kDigest);
  EXPECT_EQ(report.required_device_count, 8U);
  EXPECT_EQ(report.attempted_device_count, 8U);
  EXPECT_EQ(report.sampled_device_count, 8U);

  constexpr const char *kExpectedInstances[] = {
      "onboard-imu-primary",       "onboard-imu-redundant-1",
      "onboard-imu-redundant-0",   "onboard-mag",
      "onboard-baro",              "onboard-power-monitor-pm1",
      "onboard-power-monitor-pm2", "onboard-config-fram",
  };
  for (std::size_t index = 0U; index < 8U; ++index) {
    EXPECT_EQ(report.devices[index].stage,
              MPILOT_PREFLIGHT_DEVICE_SAMPLE_READY);
    EXPECT_EQ(report.devices[index].identity_source,
              MPILOT_PREFLIGHT_IDENTITY_DRIVER_PHYSICAL_PROBE);
    EXPECT_EQ(report.devices[index].identity_verified, 1U);
    EXPECT_EQ(report.devices[index].sample_count, 1U);
    EXPECT_STREQ(report.devices[index].component_instance_id,
                 kExpectedInstances[index]);
  }
}

TEST(MpilotHardwarePreflight,
     OneFailedDriverDoesNotSuppressEvidenceFromOtherSevenDevices) {
  ProbeFixture fixture;
  fixture.mag.init_status = hal::HalStatus::DEVICE_ABSENT;
  const auto configuration = manifest();
  const auto report =
      brd::hardware_preflight_run(nullptr, &configuration, &fixture.inputs);

  EXPECT_EQ(report.overall_status, MPILOT_PREFLIGHT_INITIALIZATION_FAILED);
  EXPECT_EQ(report.devices[3].stage,
            MPILOT_PREFLIGHT_DEVICE_INITIALIZATION_FAILED);
  EXPECT_EQ(report.devices[3].identity_source,
            MPILOT_PREFLIGHT_IDENTITY_NOT_OBSERVED);
  EXPECT_EQ(report.devices[3].sample_count, 0U);
  EXPECT_EQ(report.sampled_device_count, 7U);
}

TEST(MpilotHardwarePreflight, MemorySelfTestIsBoundedAndClearsScratch) {
  std::array<std::uint32_t, 64U> scratch{};
  EXPECT_FALSE(brd::hardware_preflight_memory_self_test(nullptr, 64U));
  EXPECT_FALSE(brd::hardware_preflight_memory_self_test(scratch.data(), 0U));
  EXPECT_FALSE(
      brd::hardware_preflight_memory_self_test(scratch.data(), 1025U));
  EXPECT_TRUE(
      brd::hardware_preflight_memory_self_test(scratch.data(), scratch.size()));
  for (const auto value : scratch) {
    EXPECT_EQ(value, 0U);
  }
}

TEST(MpilotHardwarePreflight,
     PublishWritesCompletionLastAndProducesCollectorVerifiableCrc) {
  ProbeFixture fixture;
  const auto configuration = manifest();
  ASSERT_EQ(brd::hardware_preflight_run_and_publish(
                nullptr, &configuration, &fixture.inputs),
            0);

  const auto snapshot = snapshot_published_report();
  EXPECT_EQ(snapshot.completion_marker, MPILOT_PREFLIGHT_REPORT_COMPLETE);
  EXPECT_TRUE(brd::hardware_preflight_report_is_valid(snapshot));

  auto corrupted = snapshot;
  ++corrupted.configuration_version;
  EXPECT_FALSE(brd::hardware_preflight_report_is_valid(corrupted));
}

TEST(MpilotHardwarePreflight,
     FailedProbePublishesCompletedEvidenceWithoutClaimingPass) {
  ProbeFixture fixture;
  fixture.buses.imu_redundant_1.bus_open = false;
  const auto configuration = manifest();
  EXPECT_NE(brd::hardware_preflight_run_and_publish(
                nullptr, &configuration, &fixture.inputs),
            0);

  const auto snapshot = snapshot_published_report();
  EXPECT_TRUE(brd::hardware_preflight_report_is_valid(snapshot));
  EXPECT_EQ(snapshot.overall_status, MPILOT_PREFLIGHT_TRANSPORT_UNAVAILABLE);
  EXPECT_EQ(snapshot.devices[1].stage,
            MPILOT_PREFLIGHT_DEVICE_TRANSPORT_UNAVAILABLE);
  EXPECT_EQ(snapshot.sampled_device_count, 7U);
}

TEST(MpilotHardwarePreflight,
     WarmResetInvalidationPreventsReusingACompletedPreviousBootReport) {
  ProbeFixture fixture;
  const auto configuration = manifest();
  ASSERT_EQ(brd::hardware_preflight_run_and_publish(
                nullptr, &configuration, &fixture.inputs),
            0);
  ASSERT_TRUE(
      brd::hardware_preflight_report_is_valid(snapshot_published_report()));

  brd::hardware_preflight_invalidate_published_report();
  const auto invalidated = snapshot_published_report();
  EXPECT_EQ(invalidated.completion_marker, 0U);
  EXPECT_EQ(invalidated.magic, 0U);
  EXPECT_FALSE(brd::hardware_preflight_report_is_valid(invalidated));
}
