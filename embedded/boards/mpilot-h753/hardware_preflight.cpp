// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-PREFLIGHT-001

#include "hardware_preflight.hpp"

#include <cstddef>
#include <cstdint>

#include "drivers/baro/bmp388/registers.hpp"
#include "drivers/imu/icm45686/registers.hpp"
#include "drivers/imu/iim42652/iim42652_driver.hpp"
#include "drivers/imu/lins688bf/lins688bf_driver.hpp"
#include "drivers/mag/bmm150/registers.hpp"
#include "drivers/power/ina228/registers.hpp"
#include "drivers/storage/fm25v05/registers.hpp"

extern "C" {
#if defined(__GNUC__)
__attribute__((section(".mpilot_preflight_report"), used, aligned(4)))
#endif
volatile MpilotHardwarePreflightReport g_mpilot_hardware_preflight_report{};

#if defined(__GNUC__)
__attribute__((section(".mpilot_preflight_sram_test"), used, aligned(32)))
#endif
volatile std::uint32_t g_mpilot_hardware_preflight_sram_test[64]{};
}

namespace jihad::boards::mpilot_h753 {
namespace {

constexpr char kBoardId[] = "board/mpilot-h753";
constexpr char kBoardProfile[] = "mcu";
constexpr char kPurpose[] = "hardware_preflight";

constexpr char kLinsDriver[] = "driver/drivers_imu_lins688bf";
constexpr char kLinsEndpoint[] = "endpoint/mpilot-h753/imu_primary";
constexpr const char *kLinsPins[] = {"CS=PI4"};
constexpr firmware::HardwareConfigurationAssignmentSpec kLinsAssignment{
    kLinsDriver, kLinsEndpoint, "spi",           "SPI3",
    nullptr,     nullptr,       {kLinsPins, 1U},
};

constexpr char kIimDriver[] = "driver/drivers_imu_iim42652";
constexpr char kIimEndpoint[] = "endpoint/mpilot-h753/imu_redundant_1";
constexpr const char *kIimPins[] = {"CS=PH5"};
constexpr firmware::HardwareConfigurationAssignmentSpec kIimAssignment{
    kIimDriver, kIimEndpoint, "spi", "SPI2", nullptr, nullptr, {kIimPins, 1U},
};

constexpr char kIcmDriver[] = "driver/drivers_imu_icm45686";
constexpr char kIcmEndpoint[] = "endpoint/mpilot-h753/imu_redundant_0";
constexpr const char *kIcmPins[] = {"CS=PI9"};
constexpr firmware::HardwareConfigurationAssignmentSpec kIcmAssignment{
    kIcmDriver, kIcmEndpoint, "spi", "SPI1", nullptr, nullptr, {kIcmPins, 1U},
};

constexpr char kMagDriver[] = "driver/drivers_mag_bmm150";
constexpr char kMagEndpoint[] = "endpoint/mpilot-h753/mag";
constexpr const char *kMagPins[] = {"0x10"};
constexpr firmware::HardwareConfigurationAssignmentSpec kMagAssignment{
    kMagDriver, kMagEndpoint, "i2c", "I2C4", "0x10", nullptr, {kMagPins, 1U},
};

constexpr char kBaroDriver[] = "driver/drivers_baro_bmp388";
constexpr char kBaroEndpoint[] = "endpoint/mpilot-h753/baro";
constexpr const char *kBaroPins[] = {"0x76"};
constexpr firmware::HardwareConfigurationAssignmentSpec kBaroAssignment{
    kBaroDriver, kBaroEndpoint, "i2c", "I2C2", "0x76", nullptr,
    {kBaroPins, 1U},
};

constexpr char kPowerDriver[] = "driver/drivers_power_ina228";
constexpr char kPowerPm1Endpoint[] = "endpoint/mpilot-h753/power_monitor_pm1";
constexpr char kPowerPm2Endpoint[] = "endpoint/mpilot-h753/power_monitor_pm2";
constexpr const char *kPowerPins[] = {"INA228 @0x41"};
constexpr firmware::HardwareConfigurationAssignmentSpec kPowerPm1Assignment{
    kPowerDriver, kPowerPm1Endpoint, "i2c", "I2C1", "0x41", nullptr,
    {kPowerPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kPowerPm2Assignment{
    kPowerDriver, kPowerPm2Endpoint, "i2c", "I2C2", "0x41", nullptr,
    {kPowerPins, 1U},
};

constexpr char kFramDriver[] = "driver/drivers_storage_fm25v05";
constexpr char kFramEndpoint[] = "endpoint/mpilot-h753/config_fram";
constexpr const char *kFramPins[] = {"CS=PG7"};
constexpr firmware::HardwareConfigurationAssignmentSpec kFramAssignment{
    kFramDriver, kFramEndpoint, "spi", "SPI5", nullptr, nullptr,
    {kFramPins, 1U},
};

constexpr const firmware::HardwareConfigurationAssignmentSpec
    *kSupportedAssignments[] = {
        &kLinsAssignment,     &kIimAssignment,      &kIcmAssignment,
        &kMagAssignment,      &kBaroAssignment,     &kPowerPm1Assignment,
        &kPowerPm2Assignment, &kFramAssignment,
};

constexpr std::uint8_t kSampleKindNone = 0U;
constexpr std::uint8_t kSampleKindImu = 1U;
constexpr std::uint8_t kSampleKindMag = 2U;
constexpr std::uint8_t kSampleKindBaro = 3U;
constexpr std::uint8_t kSampleKindPower = 4U;
constexpr std::uint8_t kSampleKindStorage = 5U;

constexpr char kFallbackDigest[] =
    "0000000000000000000000000000000000000000000000000000000000000000";
constexpr char kFallbackManifestJson[] = "{}";
constexpr const char *kFallbackDrivers[] = {
    "driver/drivers_baro_bmp388",      "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",     "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",       "driver/drivers_power_ina228",
    "driver/drivers_storage_fm25v05",
};
constexpr const char *kFallbackEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
};
constexpr firmware::HardwareConfigurationAssignmentView
    kFallbackAssignments[] = {
        {"onboard-baro",
         kBaroDriver,
         kBaroEndpoint,
         "i2c",
         "I2C2",
         "0x76",
         nullptr,
         "rail/onboard-baro",
         nullptr,
         {kBaroPins, 1U}},
        {"onboard-config-fram",
         kFramDriver,
         kFramEndpoint,
         "spi",
         "SPI5",
         nullptr,
         nullptr,
         "rail/onboard-config-fram",
         nullptr,
         {kFramPins, 1U}},
        {"onboard-imu-primary",
         kLinsDriver,
         kLinsEndpoint,
         "spi",
         "SPI3",
         nullptr,
         nullptr,
         "rail/onboard-imu-primary",
         nullptr,
         {kLinsPins, 1U}},
        {"onboard-imu-redundant-0",
         kIcmDriver,
         kIcmEndpoint,
         "spi",
         "SPI1",
         nullptr,
         nullptr,
         "rail/onboard-imu-redundant-0",
         nullptr,
         {kIcmPins, 1U}},
        {"onboard-imu-redundant-1",
         kIimDriver,
         kIimEndpoint,
         "spi",
         "SPI2",
         nullptr,
         nullptr,
         "rail/onboard-imu-redundant-1",
         nullptr,
         {kIimPins, 1U}},
        {"onboard-mag",
         kMagDriver,
         kMagEndpoint,
         "i2c",
         "I2C4",
         "0x10",
         nullptr,
         "rail/onboard-mag",
         nullptr,
         {kMagPins, 1U}},
        {"onboard-power-monitor-pm1",
         kPowerDriver,
         kPowerPm1Endpoint,
         "i2c",
         "I2C1",
         "0x41",
         nullptr,
         "rail/onboard-power-monitor-pm1",
         nullptr,
         {kPowerPins, 1U}},
        {"onboard-power-monitor-pm2",
         kPowerDriver,
         kPowerPm2Endpoint,
         "i2c",
         "I2C2",
         "0x41",
         nullptr,
         "rail/onboard-power-monitor-pm2",
         nullptr,
         {kPowerPins, 1U}},
};
constexpr firmware::HardwareConfigurationManifestView kFallbackPreflightManifest{
    true,
    "mpilot-h753-direct-preflight",
    1U,
    kFallbackDigest,
    kFallbackDigest,
    kFallbackDigest,
    kBoardId,
    kBoardProfile,
    kFallbackManifestJson,
    sizeof(kFallbackManifestJson) - 1U,
    {nullptr, 0U},
    {kFallbackDrivers, 7U},
    {nullptr, 0U},
    {kFallbackEndpoints, 8U},
    {kFallbackAssignments, 8U},
    kPurpose,
};

static_assert(sizeof(kSupportedAssignments) /
                      sizeof(kSupportedAssignments[0]) ==
                  MPILOT_PREFLIGHT_DEVICE_COUNT,
              "preflight assignment count must match report ABI");

static_assert(sizeof(MpilotPreflightDeviceReport) == 153U,
              "SWD device-report ABI drift");
static_assert(sizeof(MpilotHardwarePreflightReport) ==
                  MPILOT_PREFLIGHT_REPORT_SIZE,
              "SWD preflight-report ABI drift");
static_assert(
    static_cast<std::uint8_t>(PeripheralBringupStatus::GpioModeReadbackFailed) ==
        MPILOT_PREFLIGHT_PERIPHERAL_GPIO_MODE_READBACK_FAILED,
    "peripheral bring-up status ABI drift");
static_assert(MPILOT_PREFLIGHT_REPORT_CRC_OFFSET + sizeof(std::uint32_t) ==
                  MPILOT_PREFLIGHT_REPORT_COMPLETION_OFFSET,
              "CRC must immediately precede the completion marker");
static_assert(MPILOT_PREFLIGHT_REPORT_COMPLETION_OFFSET +
                      sizeof(std::uint32_t) ==
                  MPILOT_PREFLIGHT_REPORT_SIZE,
              "completion marker must be the final report field");

template <std::size_t Capacity>
bool copy_bounded(char (&destination)[Capacity], const char *source) noexcept {
  for (std::size_t index = 0U; index < Capacity; ++index) {
    destination[index] = '\0';
  }
  if (source == nullptr) {
    return false;
  }
  std::size_t index = 0U;
  while (index + 1U < Capacity && source[index] != '\0') {
    destination[index] = source[index];
    ++index;
  }
  return source[index] == '\0';
}

std::uint32_t bounded_index(std::size_t value) noexcept {
  constexpr std::size_t kMax = 0xFFFFFFFFULL;
  return value > kMax ? 0xFFFFFFFFU : static_cast<std::uint32_t>(value);
}

bool finite_value(double value) noexcept {
  constexpr double kMaximum = 1.7976931348623157e+308;
  return value == value && value <= kMaximum && value >= -kMaximum;
}

bool valid_sample(const hal::ImuSample &sample) noexcept {
  if (sample.status != hal::HalStatus::OK || sample.sample_count == 0U ||
      !finite_value(sample.temperature_c)) {
    return false;
  }
  for (std::size_t axis = 0U; axis < 3U; ++axis) {
    if (!finite_value(sample.gyro_rad_s[axis]) ||
        !finite_value(sample.accel_m_s2[axis])) {
      return false;
    }
  }
  return true;
}

std::int32_t fixed_milli(double value) noexcept {
  constexpr double kMinimum = -2147483648.0;
  constexpr double kMaximum = 2147483647.0;
  const double scaled = value * 1000.0;
  if (!finite_value(scaled) || scaled < kMinimum || scaled > kMaximum) {
    return 0;
  }
  return static_cast<std::int32_t>(scaled >= 0.0 ? scaled + 0.5 : scaled - 0.5);
}

void copy_sample(MpilotPreflightDeviceReport &report,
                 const hal::ImuSample &sample) noexcept {
  report.reserved0 = kSampleKindImu;
  report.sample_count = sample.sample_count;
  report.timestamp_us = sample.timestamp_us;
  for (std::size_t axis = 0U; axis < 3U; ++axis) {
    report.gyro_millirad_s[axis] = fixed_milli(sample.gyro_rad_s[axis]);
    report.accel_millimeter_s2[axis] = fixed_milli(sample.accel_m_s2[axis]);
  }
  report.temperature_millicelsius = fixed_milli(sample.temperature_c);
}

void configure_identity(MpilotPreflightDeviceReport &report,
                        MpilotPreflightDeviceId device_id) noexcept {
  report.device_id = static_cast<std::uint8_t>(device_id);
  switch (device_id) {
  case MPILOT_PREFLIGHT_DEVICE_LINS688BF:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_PRODUCT_ID;
    report.expected_identity = drivers::lins688bf::kExpectedProdId;
    break;
  case MPILOT_PREFLIGHT_DEVICE_IIM42652:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_WHO_AM_I;
    report.expected_identity = drivers::iim42652::kExpectedWhoAmI;
    break;
  case MPILOT_PREFLIGHT_DEVICE_ICM45686:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_WHO_AM_I;
    report.expected_identity = drivers::icm45686::kExpectedWhoami;
    break;
  case MPILOT_PREFLIGHT_DEVICE_BMM150:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_CHIP_ID;
    report.expected_identity = drivers::bmm150::kExpectedChipId;
    break;
  case MPILOT_PREFLIGHT_DEVICE_BMP388:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_CHIP_ID;
    // The production driver accepts sourced BMP388 (0x50) and pin-compatible
    // BMP390 (0x60). The report therefore records a physical driver probe,
    // not a fabricated single observed value.
    report.expected_identity = 0U;
    break;
  case MPILOT_PREFLIGHT_DEVICE_INA228_PM1:
  case MPILOT_PREFLIGHT_DEVICE_INA228_PM2:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_DEVICE_ID;
    report.expected_identity = drivers::ina228::kDieIdIna228;
    break;
  case MPILOT_PREFLIGHT_DEVICE_FM25V05:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_FUNCTIONAL_PROBE;
    report.expected_identity = drivers::fm25v05::kManufacturerCypress;
    break;
  default:
    report.identity_kind = MPILOT_PREFLIGHT_IDENTITY_FUNCTIONAL_PROBE;
    report.expected_identity = 0U;
    break;
  }
}

bool begin_driver_probe(const SensorSlotStatus &slot, const void *driver,
                        MpilotPreflightDeviceReport &report) noexcept {
  report.selected = slot.selected ? 1U : 0U;
  report.physical_probe_attempted = 1U;
  if (!slot.selected || slot.configuration_error || !slot.bus_open ||
      !slot.driver_present || driver == nullptr) {
    report.stage = MPILOT_PREFLIGHT_DEVICE_TRANSPORT_UNAVAILABLE;
    return false;
  }
  return true;
}

bool accept_driver_init(hal::HalStatus status,
                        MpilotPreflightDeviceReport &report) noexcept {
  report.init_status = static_cast<std::uint8_t>(status);
  if (status != hal::HalStatus::OK) {
    report.identity_source = MPILOT_PREFLIGHT_IDENTITY_NOT_OBSERVED;
    report.identity_verified = 0U;
    report.stage = MPILOT_PREFLIGHT_DEVICE_INITIALIZATION_FAILED;
    return false;
  }
  // Every production driver used here performs a real silicon identity or
  // non-destructive functional probe in init(). The base HAL intentionally
  // does not expose raw vendor registers, so do not invent an observed byte.
  report.identity_source = MPILOT_PREFLIGHT_IDENTITY_DRIVER_PHYSICAL_PROBE;
  report.identity_verified = 1U;
  return true;
}

void finish_sample(hal::HalStatus status, bool valid,
                   MpilotPreflightDeviceReport &report) noexcept {
  report.sample_status = static_cast<std::uint8_t>(status);
  if (status != hal::HalStatus::OK) {
    report.stage = MPILOT_PREFLIGHT_DEVICE_SAMPLE_READ_FAILED;
  } else if (!valid) {
    report.stage = MPILOT_PREFLIGHT_DEVICE_SAMPLE_INVALID;
  } else {
    report.stage = MPILOT_PREFLIGHT_DEVICE_SAMPLE_READY;
  }
}

void probe_imu(const SensorSlotStatus &slot, hal::IIMU *driver,
               MpilotPreflightDeviceReport &report) noexcept {
  if (!begin_driver_probe(slot, driver, report) ||
      !accept_driver_init(driver->init(), report)) {
    return;
  }
  const auto sample = driver->read();
  copy_sample(report, sample);
  finish_sample(sample.status, valid_sample(sample), report);
}

void probe_mag(const SensorSlotStatus &slot, hal::IMag *driver,
               SensorBusFactory *factory,
               MpilotPreflightDeviceReport &report) noexcept {
  if (!begin_driver_probe(slot, driver, report) ||
      !accept_driver_init(driver->init(), report)) {
    return;
  }
  if (factory != nullptr) {
    // BMM150 is configured at 20 Hz.  Its read() is intentionally
    // non-blocking, so preflight must allow one complete 50 ms conversion
    // after init before demanding physical sample evidence.
    factory->delay_us(60'000U);
  }
  const auto sample = driver->read();
  report.reserved0 = kSampleKindMag;
  report.sample_count = sample.sample_count;
  report.timestamp_us = sample.timestamp_us;
  for (std::size_t axis = 0U; axis < 3U; ++axis) {
    report.gyro_millirad_s[axis] = fixed_milli(sample.field_mgauss[axis]);
  }
  report.temperature_millicelsius = fixed_milli(sample.temperature_c);
  bool valid = sample.sample_count > 0U && finite_value(sample.temperature_c);
  for (std::size_t axis = 0U; axis < 3U; ++axis) {
    valid = valid && finite_value(sample.field_mgauss[axis]);
  }
  finish_sample(sample.status, valid, report);
}

void probe_baro(const SensorSlotStatus &slot, hal::IBaro *driver,
                MpilotPreflightDeviceReport &report) noexcept {
  if (!begin_driver_probe(slot, driver, report) ||
      !accept_driver_init(driver->init(), report)) {
    return;
  }
  const auto sample = driver->read();
  report.reserved0 = kSampleKindBaro;
  report.sample_count = sample.sample_count;
  report.timestamp_us = sample.timestamp_us;
  report.gyro_millirad_s[0] = fixed_milli(sample.pressure_pa);
  report.gyro_millirad_s[1] = fixed_milli(sample.altitude_m);
  report.temperature_millicelsius = fixed_milli(sample.temperature_c);
  const bool valid = sample.sample_count > 0U &&
                     finite_value(sample.pressure_pa) &&
                     finite_value(sample.temperature_c) &&
                     finite_value(sample.altitude_m);
  finish_sample(sample.status, valid, report);
}

void probe_power(const SensorSlotStatus &slot, hal::IPower *driver,
                 SensorBusFactory *factory,
                 MpilotPreflightDeviceReport &report) noexcept {
  if (!begin_driver_probe(slot, driver, report) ||
      !accept_driver_init(driver->init(), report)) {
    return;
  }
  if (factory != nullptr) {
    factory->delay_us(60'000U);
  }
  const auto sample = driver->read();
  report.reserved0 = kSampleKindPower;
  report.sample_count = sample.status == hal::HalStatus::OK ? 1U : 0U;
  report.timestamp_us = sample.timestamp_us;
  report.gyro_millirad_s[0] = fixed_milli(sample.voltage_v);
  report.gyro_millirad_s[1] = fixed_milli(sample.current_a);
  report.gyro_millirad_s[2] = fixed_milli(sample.power_w);
  report.accel_millimeter_s2[0] = fixed_milli(sample.shunt_voltage_v);
  const bool valid = finite_value(sample.voltage_v) &&
                     finite_value(sample.current_a) &&
                     finite_value(sample.power_w) &&
                     finite_value(sample.shunt_voltage_v);
  finish_sample(sample.status, valid, report);
}

void probe_storage(const SensorSlotStatus &slot, hal::IStorage *driver,
                   MpilotPreflightDeviceReport &report) noexcept {
  if (!begin_driver_probe(slot, driver, report) ||
      !accept_driver_init(driver->init(), report)) {
    return;
  }
  // FM25V05::init() performs a non-destructive WEL set/clear/read-back. That
  // transaction is the physical sample; no application storage byte is
  // overwritten during board preflight.
  report.reserved0 = kSampleKindStorage;
  report.sample_count = 1U;
  finish_sample(hal::HalStatus::OK, true, report);
}

MpilotPreflightOverallStatus
overall_from_devices(const MpilotHardwarePreflightReport &report) noexcept {
  MpilotPreflightOverallStatus overall = MPILOT_PREFLIGHT_PASSED;
  for (std::size_t index = 0U; index < MPILOT_PREFLIGHT_DEVICE_COUNT; ++index) {
    switch (report.devices[index].stage) {
    case MPILOT_PREFLIGHT_DEVICE_SAMPLE_READY:
      break;
    case MPILOT_PREFLIGHT_DEVICE_TRANSPORT_UNAVAILABLE:
      if (overall < MPILOT_PREFLIGHT_TRANSPORT_UNAVAILABLE) {
        overall = MPILOT_PREFLIGHT_TRANSPORT_UNAVAILABLE;
      }
      break;
    case MPILOT_PREFLIGHT_DEVICE_INITIALIZATION_FAILED:
      if (overall < MPILOT_PREFLIGHT_INITIALIZATION_FAILED) {
        overall = MPILOT_PREFLIGHT_INITIALIZATION_FAILED;
      }
      break;
    case MPILOT_PREFLIGHT_DEVICE_SAMPLE_READ_FAILED:
      if (overall < MPILOT_PREFLIGHT_SAMPLE_READ_FAILED) {
        overall = MPILOT_PREFLIGHT_SAMPLE_READ_FAILED;
      }
      break;
    case MPILOT_PREFLIGHT_DEVICE_SAMPLE_INVALID:
      if (overall < MPILOT_PREFLIGHT_SAMPLE_INVALID) {
        overall = MPILOT_PREFLIGHT_SAMPLE_INVALID;
      }
      break;
    case MPILOT_PREFLIGHT_DEVICE_TRANSPORT_CLOSE_FAILED:
      overall = MPILOT_PREFLIGHT_TRANSPORT_CLOSE_FAILED;
      break;
    case MPILOT_PREFLIGHT_DEVICE_NOT_SELECTED:
    default:
      return MPILOT_PREFLIGHT_ASSIGNMENT_REJECTED;
    }
  }
  return overall;
}

void publication_barrier() noexcept {
#if defined(__GNUC__) &&                                                   \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  __asm__ volatile("dmb sy" ::: "memory");
#elif defined(__GNUC__)
  __asm__ volatile("" ::: "memory");
#endif
}

void publication_complete() noexcept {
#if defined(__GNUC__) &&                                                   \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  __asm__ volatile("dsb sy" ::: "memory");
#elif defined(__GNUC__)
  __asm__ volatile("" ::: "memory");
#endif
}

void publish_report(const MpilotHardwarePreflightReport &source) noexcept {
  auto *destination = reinterpret_cast<volatile std::uint8_t *>(
      &g_mpilot_hardware_preflight_report);
  const auto *input = reinterpret_cast<const std::uint8_t *>(&source);
  g_mpilot_hardware_preflight_report.completion_marker = 0U;
  publication_barrier();
  for (std::size_t index = 0U;
       index < MPILOT_PREFLIGHT_REPORT_COMPLETION_OFFSET;
       ++index) {
    destination[index] = input[index];
  }
  // SRAM is Normal memory on Cortex-M7. DMB makes all report bytes observable
  // to an external SWD reader before the commit marker can become visible.
  publication_barrier();
  g_mpilot_hardware_preflight_report.completion_marker =
      MPILOT_PREFLIGHT_REPORT_COMPLETE;
  publication_complete();
}

} // namespace

std::uint32_t hardware_preflight_crc32(const void *bytes,
                                       std::size_t size) noexcept {
  if (bytes == nullptr && size != 0U) {
    return 0U;
  }
  const auto *data = static_cast<const std::uint8_t *>(bytes);
  std::uint32_t crc = 0xFFFFFFFFU;
  for (std::size_t index = 0U; index < size; ++index) {
    crc ^= data[index];
    for (std::uint8_t bit = 0U; bit < 8U; ++bit) {
      const std::uint32_t mask = static_cast<std::uint32_t>(0U - (crc & 1U));
      crc = (crc >> 1U) ^ (0xEDB88320U & mask);
    }
  }
  return ~crc;
}

bool hardware_preflight_memory_self_test(volatile std::uint32_t *words,
                                         std::size_t word_count) noexcept {
  constexpr std::size_t kMaximumTestWords = 1024U;
  constexpr std::uint32_t kPatterns[] = {
      0x00000000U,
      0xFFFFFFFFU,
      0xAAAAAAAAU,
      0x55555555U,
  };
  if (words == nullptr || word_count == 0U ||
      word_count > kMaximumTestWords) {
    return false;
  }

  for (const std::uint32_t pattern : kPatterns) {
    for (std::size_t index = 0U; index < word_count; ++index) {
      words[index] = pattern ^ static_cast<std::uint32_t>(index);
    }
    publication_barrier();
    for (std::size_t index = 0U; index < word_count; ++index) {
      if (words[index] !=
          (pattern ^ static_cast<std::uint32_t>(index))) {
        return false;
      }
    }
  }

  for (std::size_t index = 0U; index < word_count; ++index) {
    words[index] = static_cast<std::uint32_t>(1U << (index % 32U));
  }
  publication_barrier();
  for (std::size_t index = 0U; index < word_count; ++index) {
    if (words[index] !=
        static_cast<std::uint32_t>(1U << (index % 32U))) {
      return false;
    }
    words[index] = 0U;
  }
  publication_complete();
  return true;
}

MpilotHardwarePreflightReport
hardware_preflight_run(SensorBusFactory *factory,
                       const firmware::HardwareConfigurationManifestView
                           *configuration_override,
                       const HardwarePreflightProbeInputs
                           *probe_override) noexcept {
  MpilotHardwarePreflightReport report{};
  report.magic = MPILOT_PREFLIGHT_REPORT_MAGIC;
  report.schema_version = MPILOT_PREFLIGHT_REPORT_SCHEMA_VERSION;
  report.report_size =
      static_cast<std::uint16_t>(sizeof(MpilotHardwarePreflightReport));
  report.overall_status = MPILOT_PREFLIGHT_NOT_RUN;
  report.required_device_count = MPILOT_PREFLIGHT_DEVICE_COUNT;
  report.memory_self_test_status =
      hardware_preflight_memory_self_test(
          g_mpilot_hardware_preflight_sram_test,
          sizeof(g_mpilot_hardware_preflight_sram_test) /
              sizeof(g_mpilot_hardware_preflight_sram_test[0]))
          ? MPILOT_PREFLIGHT_MEMORY_PASSED
          : MPILOT_PREFLIGHT_MEMORY_FAILED;
  constexpr MpilotPreflightDeviceId kDeviceIds[] = {
      MPILOT_PREFLIGHT_DEVICE_LINS688BF,
      MPILOT_PREFLIGHT_DEVICE_IIM42652,
      MPILOT_PREFLIGHT_DEVICE_ICM45686,
      MPILOT_PREFLIGHT_DEVICE_BMM150,
      MPILOT_PREFLIGHT_DEVICE_BMP388,
      MPILOT_PREFLIGHT_DEVICE_INA228_PM1,
      MPILOT_PREFLIGHT_DEVICE_INA228_PM2,
      MPILOT_PREFLIGHT_DEVICE_FM25V05,
  };
  static_assert(sizeof(kDeviceIds) / sizeof(kDeviceIds[0]) ==
                    MPILOT_PREFLIGHT_DEVICE_COUNT,
                "preflight device identity count must match report ABI");
  for (std::size_t index = 0U; index < MPILOT_PREFLIGHT_DEVICE_COUNT;
       ++index) {
    configure_identity(report.devices[index], kDeviceIds[index]);
  }

  const auto *candidate_configuration =
      configuration_override != nullptr
          ? configuration_override
          : (firmware::hardware_configuration_available()
                 ? &firmware::active_hardware_configuration()
                 : &kFallbackPreflightManifest);
  const auto candidate_selection = firmware::resolve_hardware_configuration(
      *candidate_configuration, kBoardId, kBoardProfile, kPurpose);
  const bool use_fallback_configuration =
      !candidate_selection.validation().is_ready();
  const auto fallback_selection = firmware::resolve_hardware_configuration(
      kFallbackPreflightManifest, kBoardId, kBoardProfile, kPurpose);
  const auto *effective_configuration =
      use_fallback_configuration ? &kFallbackPreflightManifest
                                 : candidate_configuration;
  const auto &selection =
      use_fallback_configuration ? fallback_selection : candidate_selection;
  report.configuration_validation_code =
      static_cast<std::uint8_t>(selection.validation().code);
  report.configuration_validation_table =
      static_cast<std::uint8_t>(selection.validation().table);
  report.configuration_validation_index =
      bounded_index(selection.validation().index);

  const auto *manifest = effective_configuration;
  if (manifest != nullptr && manifest->available) {
    report.configuration_version = manifest->configuration_version;
    const bool identity_copied =
        copy_bounded(report.configuration_id, manifest->configuration_id) &&
        copy_bounded(report.configuration_sha256,
                     manifest->configuration_sha256) &&
        copy_bounded(report.catalog_snapshot_sha256,
                     manifest->catalog_snapshot_sha256) &&
        copy_bounded(report.topology_fingerprint,
                     manifest->topology_fingerprint);
    if (!identity_copied) {
      report.overall_status = MPILOT_PREFLIGHT_CONFIGURATION_REJECTED;
    }
  }

  if (!selection.validation().is_ready() ||
      report.overall_status == MPILOT_PREFLIGHT_CONFIGURATION_REJECTED) {
    report.overall_status = MPILOT_PREFLIGHT_CONFIGURATION_REJECTED;
  } else {
    bool assignments_ready = selection.all_authored_assignments_consumed(
        kSupportedAssignments, MPILOT_PREFLIGHT_DEVICE_COUNT);
    for (std::size_t index = 0U;
         index < MPILOT_PREFLIGHT_DEVICE_COUNT && assignments_ready; ++index) {
      const auto &spec = *kSupportedAssignments[index];
      assignments_ready =
          selection.match_assignment(spec) ==
              firmware::HardwareConfigurationAssignmentMatch::Matched &&
          selection.copy_component_instance_id(
              spec.board_endpoint_id,
              report.devices[index].component_instance_id,
              sizeof(report.devices[index].component_instance_id));
    }
    if (!assignments_ready) {
      report.overall_status = MPILOT_PREFLIGHT_ASSIGNMENT_REJECTED;
    } else {
      SensorBusInitReport owned_bus_report{};
      BoardPeripherals owned_peripherals{};
      const SensorBusInitReport *bus_report = nullptr;
      const BoardPeripherals *peripherals = nullptr;
      if (probe_override != nullptr) {
        bus_report = probe_override->bus_report;
        peripherals = probe_override->peripherals;
      } else if (factory != nullptr) {
        owned_bus_report = sensor_buses_init_impl(
            factory, &owned_peripherals, effective_configuration, kPurpose);
        bus_report = &owned_bus_report;
        peripherals = &owned_peripherals;
      }

      if (bus_report == nullptr || peripherals == nullptr ||
          bus_report->has_configuration_error()) {
        for (std::size_t index = 0U;
             index < MPILOT_PREFLIGHT_DEVICE_COUNT; ++index) {
          report.devices[index].selected = 1U;
          report.devices[index].physical_probe_attempted = 1U;
          report.devices[index].stage =
              MPILOT_PREFLIGHT_DEVICE_TRANSPORT_UNAVAILABLE;
        }
      } else {
        probe_imu(bus_report->imu_primary, peripherals->imu_primary,
                  report.devices[0]);
        probe_imu(bus_report->imu_redundant_1,
                  peripherals->imu_redundant_1, report.devices[1]);
        probe_imu(bus_report->imu_redundant_0,
                  peripherals->imu_redundant_0, report.devices[2]);
        probe_mag(bus_report->mag, peripherals->mag, factory,
                  report.devices[3]);
        probe_baro(bus_report->baro, peripherals->baro, report.devices[4]);
        probe_power(bus_report->power_pm1, peripherals->power_pm1, factory,
                    report.devices[5]);
        probe_power(bus_report->power_pm2, peripherals->power_pm2, factory,
                    report.devices[6]);
        probe_storage(bus_report->config_fram, peripherals->config_fram,
                      report.devices[7]);
      }

      if (factory != nullptr) {
        for (std::size_t index = 0U; index < MPILOT_PREFLIGHT_DEVICE_COUNT;
             ++index) {
          if (report.devices[index].sample_count > 0U &&
              report.devices[index].timestamp_us == 0U) {
            report.devices[index].timestamp_us = factory->timestamp_us();
          }
        }
      }

      unsigned attempted_device_count = 0U;
      unsigned sampled_device_count = 0U;
      for (std::size_t index = 0U; index < MPILOT_PREFLIGHT_DEVICE_COUNT;
           ++index) {
        attempted_device_count +=
            static_cast<unsigned>(report.devices[index].physical_probe_attempted);
        sampled_device_count += static_cast<unsigned>(
            report.devices[index].stage ==
            MPILOT_PREFLIGHT_DEVICE_SAMPLE_READY);
      }
      report.attempted_device_count =
          static_cast<std::uint8_t>(attempted_device_count);
      report.sampled_device_count =
          static_cast<std::uint8_t>(sampled_device_count);
      report.overall_status =
          static_cast<std::uint8_t>(overall_from_devices(report));
      if (report.memory_self_test_status != MPILOT_PREFLIGHT_MEMORY_PASSED) {
        report.overall_status = MPILOT_PREFLIGHT_MEMORY_SELF_TEST_FAILED;
      }
    }
  }

  report.crc32 = hardware_preflight_crc32(
      &report, MPILOT_PREFLIGHT_REPORT_CRC_OFFSET);
  return report;
}

bool hardware_preflight_report_is_valid(
    const MpilotHardwarePreflightReport &report) noexcept {
  return report.magic == MPILOT_PREFLIGHT_REPORT_MAGIC &&
         report.schema_version == MPILOT_PREFLIGHT_REPORT_SCHEMA_VERSION &&
         report.report_size == sizeof(MpilotHardwarePreflightReport) &&
         report.completion_marker == MPILOT_PREFLIGHT_REPORT_COMPLETE &&
         report.crc32 ==
             hardware_preflight_crc32(
                 &report, MPILOT_PREFLIGHT_REPORT_CRC_OFFSET);
}

void hardware_preflight_invalidate_published_report() noexcept {
  g_mpilot_hardware_preflight_report.completion_marker = 0U;
  publication_barrier();
  g_mpilot_hardware_preflight_report.magic = 0U;
  publication_complete();
}

int hardware_preflight_run_and_publish(
    SensorBusFactory *factory, const firmware::HardwareConfigurationManifestView
                                   *configuration_override,
    const HardwarePreflightProbeInputs *probe_override) noexcept {
  auto report =
      hardware_preflight_run(factory, configuration_override, probe_override);
  if (factory == production_sensor_bus_factory()) {
    report.peripheral_bringup_status = static_cast<std::uint8_t>(
        production_sensor_peripheral_status());
    if (report.peripheral_bringup_status !=
        MPILOT_PREFLIGHT_PERIPHERAL_OK) {
      report.overall_status = MPILOT_PREFLIGHT_PERIPHERAL_BRINGUP_FAILED;
    }
    report.crc32 = hardware_preflight_crc32(
        &report, MPILOT_PREFLIGHT_REPORT_CRC_OFFSET);
  }
  publish_report(report);
  return report.overall_status == MPILOT_PREFLIGHT_PASSED
             ? 0
             : 300 + static_cast<int>(report.overall_status);
}

} // namespace jihad::boards::mpilot_h753
