// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-SENSOR-BUS-001

#include <cstddef>
#include <cstdint>
#include <cstring>

#include <gtest/gtest.h>

#include "boards/mpilot-h753/board_init.hpp"
#include "boards/mpilot-h753/sensor_buses_init.hpp"
#include "drivers/power/ina228/ina228_driver.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_pwm_out.hpp"
#include "hal/i_spi.hpp"

namespace brd = jihad::boards::mpilot_h753;
namespace hal = jihad::hal;
namespace ina228 = jihad::drivers::ina228;

namespace {

class StubSpi final : public hal::ISpi {
public:
  hal::HalStatus open(const char *, hal::SpiMode mode, std::uint32_t hz,
                      std::uint8_t bits_per_word) override {
    ++open_calls;
    last_mode = mode;
    last_hz = hz;
    last_bits_per_word = bits_per_word;
    open_ = open_status == hal::HalStatus::OK;
    return open_status;
  }
  hal::HalStatus close() override {
    open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus transfer(const std::uint8_t *, std::uint8_t *rx,
                          std::size_t len) override {
    if (rx != nullptr) {
      std::memset(rx, 0, len);
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus assert_cs() override { return hal::HalStatus::OK; }
  hal::HalStatus release_cs() override { return hal::HalStatus::OK; }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-spi"; }
  hal::HalStatus open_status{hal::HalStatus::OK};
  int open_calls{0};
  hal::SpiMode last_mode{hal::SpiMode::MODE_0};
  std::uint32_t last_hz{0U};
  std::uint8_t last_bits_per_word{0U};

private:
  bool open_{false};
};

class StubI2c final : public hal::II2c {
public:
  hal::HalStatus open(const char *, std::uint32_t hz) override {
    ++open_calls;
    last_hz = hz;
    open_ = open_status == hal::HalStatus::OK;
    return open_status;
  }
  hal::HalStatus close() override {
    open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus set_slave(std::uint8_t address) override {
    address_ = address;
    return hal::HalStatus::OK;
  }
  hal::HalStatus read_register(std::uint8_t, std::uint8_t *bytes,
                               std::size_t len) override {
    if (bytes != nullptr) {
      std::memset(bytes, 0, len);
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus write_register(std::uint8_t, const std::uint8_t *,
                                std::size_t) override {
    return hal::HalStatus::OK;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-i2c"; }
  hal::HalStatus open_status{hal::HalStatus::OK};
  int open_calls{0};
  std::uint32_t last_hz{0U};

private:
  bool open_{false};
  std::uint8_t address_{0U};
};

class StubSerial final : public hal::ISerial {
public:
  hal::HalStatus open(const char *port,
                      const hal::SerialConfig &config) override {
    ++open_calls;
    last_port = port;
    last_config = config;
    open_ = open_status == hal::HalStatus::OK;
    return open_status;
  }
  hal::HalStatus close() override {
    open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const std::uint8_t *, std::size_t size,
                       std::size_t *written) override {
    ++write_calls;
    last_write_size = size;
    if (written != nullptr) {
      *written = size;
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus read(std::uint8_t *, std::size_t,
                      std::size_t *read_count) override {
    if (read_count != nullptr) {
      *read_count = 0U;
    }
    return hal::HalStatus::TIMEOUT;
  }
  std::size_t bytes_available() override { return 0U; }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-serial"; }
  hal::HalStatus open_status{hal::HalStatus::OK};
  int open_calls{0};
  int write_calls{0};
  std::size_t last_write_size{0U};
  const char *last_port{nullptr};
  hal::SerialConfig last_config{};

private:
  bool open_{false};
};

class StubCan final : public hal::ICanBus {
public:
  hal::HalStatus init(std::uint32_t bitrate_bps) override {
    ++init_calls;
    last_bitrate_bps = bitrate_bps;
    return init_status;
  }
  hal::HalStatus send_frame(const hal::CanFrame &frame) override {
    last_tx = frame;
    ++send_calls;
    return send_status;
  }
  hal::HalStatus recv_frame(hal::CanFrame *) override {
    return hal::HalStatus::TIMEOUT;
  }
  hal::HalStatus set_filter(std::uint32_t, std::uint32_t, bool) override {
    ++filter_calls;
    return filter_status;
  }
  std::uint32_t rx_count() const override { return 0U; }
  std::uint32_t tx_count() const override { return 0U; }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "stub-can"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::HalStatus send_status{hal::HalStatus::OK};
  hal::HalStatus filter_status{hal::HalStatus::OK};
  std::uint32_t last_bitrate_bps{0U};
  int init_calls{0};
  int send_calls{0};
  int filter_calls{0};
  hal::CanFrame last_tx{};
};

class StubPwm final : public hal::IPwmOut {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return hal::HalStatus::OK;
  }
  hal::HalStatus configure_channel(std::uint8_t,
                                   hal::PwmProtocol) override {
    return hal::HalStatus::OK;
  }
  hal::HalStatus write_pulse_us(std::uint8_t,
                                std::uint16_t) override {
    return hal::HalStatus::OK;
  }
  hal::HalStatus write_dshot(std::uint8_t, std::uint16_t, bool) override {
    return hal::HalStatus::NOT_SUPPORTED;
  }
  std::uint8_t num_channels() const override { return 6U; }
  const char *name() const override { return "stub-px4io-pwm"; }
  int init_calls{0};
};

class FullFactory final : public brd::SensorBusFactory {
public:
  hal::ISpi *open_spi(brd::SpiBus bus) noexcept override {
    switch (bus) {
    case brd::SpiBus::Spi1_Icm45686:
      return &spi1;
    case brd::SpiBus::Spi2_Iim42652:
      return &spi2;
    case brd::SpiBus::Spi3_Lins688bf:
      return &spi3;
    case brd::SpiBus::Spi5_ConfigFram:
      return &spi5;
    }
    return nullptr;
  }
  hal::II2c *open_i2c(brd::I2cBus bus) noexcept override {
    switch (bus) {
    case brd::I2cBus::I2c1_PowerPm1:
      return &i2c1;
    case brd::I2cBus::I2c2_BaroAndPowerPm2:
      return &i2c2;
    case brd::I2cBus::I2c4_Mag:
      return &i2c4;
    }
    return nullptr;
  }
  hal::ISerial *open_uart(brd::UartBus bus) noexcept override {
    switch (bus) {
    case brd::UartBus::Uart5_GpsPrimary:
    case brd::UartBus::Uart5_Telemetry:
      return &uart5;
    case brd::UartBus::Uart4_Ac160CommandAndReturn:
      return &uart4;
    case brd::UartBus::Usart3_Ac160Feedback:
      return &usart3;
    case brd::UartBus::Uart7_Ac160Feedback:
      return &uart7;
    case brd::UartBus::Usart6_Px4Io:
      return &uart6;
    case brd::UartBus::Uart8_Seeker:
      return &uart8;
    }
    return nullptr;
  }
  hal::ICanBus *open_can(brd::CanBus bus) noexcept override {
    if (bus == brd::CanBus::Fdcan1_DronecanGps ||
        bus == brd::CanBus::Fdcan1_Servo) {
      return &fdcan1;
    }
    return bus == brd::CanBus::Fdcan2_FuzePresence ? &fdcan2 : nullptr;
  }
  hal::IPwmOut *open_pwm() noexcept override { return &pwm; }
  void delay_us(std::uint32_t duration_us) noexcept override {
    ++delay_calls;
    delayed_us += duration_us;
  }
  StubSpi spi1;
  StubSpi spi2;
  StubSpi spi3;
  StubSpi spi5;
  StubI2c i2c1;
  StubI2c i2c2;
  StubI2c i2c4;
  StubSerial uart5;
  StubSerial uart4;
  StubSerial usart3;
  StubSerial uart7;
  StubSerial uart6;
  StubSerial uart8;
  StubCan fdcan1;
  StubCan fdcan2;
  StubPwm pwm;
  std::uint32_t delay_calls{0U};
  std::uint64_t delayed_us{0U};
};

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";
constexpr const char *kOnboardSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",     "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",    "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",      "driver/drivers_power_ina228",
    "driver/drivers_storage_fm25v05",
};
constexpr const char *kOnboardSelectedEndpoints[] = {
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
constexpr const char *kIcmPins[] = {"CS=PI9"};
constexpr const char *kIimPins[] = {"CS=PH5"};
constexpr const char *kMagPins[] = {"0x10"};
constexpr const char *kBaroPins[] = {"0x76"};
constexpr const char *kOnboardPowerPins[] = {"INA228 @0x41"};
constexpr const char *kFramPins[] = {"CS=PG7"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kOnboardAssignments[] = {
        {"baro-internal",
         "driver/drivers_baro_bmp388",
         "endpoint/mpilot-h753/baro",
         "i2c",
         "I2C2",
         "0x76",
         nullptr,
         nullptr,
         nullptr,
         {kBaroPins, 1U}},
        {"config-fram",
         "driver/drivers_storage_fm25v05",
         "endpoint/mpilot-h753/config_fram",
         "spi",
         "SPI5",
         nullptr,
         nullptr,
         nullptr,
         nullptr,
         {kFramPins, 1U}},
        {"imu-primary",
         "driver/drivers_imu_lins688bf",
         "endpoint/mpilot-h753/imu_primary",
         "spi",
         "SPI3",
         nullptr,
         nullptr,
         nullptr,
         nullptr,
         {kLinsPins, 1U}},
        {"imu-redundant-0",
         "driver/drivers_imu_icm45686",
         "endpoint/mpilot-h753/imu_redundant_0",
         "spi",
         "SPI1",
         nullptr,
         nullptr,
         nullptr,
         nullptr,
         {kIcmPins, 1U}},
        {"imu-redundant-1",
         "driver/drivers_imu_iim42652",
         "endpoint/mpilot-h753/imu_redundant_1",
         "spi",
         "SPI2",
         nullptr,
         nullptr,
         nullptr,
         nullptr,
         {kIimPins, 1U}},
        {"mag-internal",
         "driver/drivers_mag_bmm150",
         "endpoint/mpilot-h753/mag",
         "i2c",
         "I2C4",
         "0x10",
         nullptr,
         nullptr,
         nullptr,
         {kMagPins, 1U}},
        {"power-monitor-primary",
         "driver/drivers_power_ina228",
         "endpoint/mpilot-h753/power_monitor_pm1",
         "i2c",
         "I2C1",
         "0x41",
         nullptr,
         nullptr,
         nullptr,
         {kOnboardPowerPins, 1U}},
        {"power-monitor-secondary",
         "driver/drivers_power_ina228",
         "endpoint/mpilot-h753/power_monitor_pm2",
         "i2c",
         "I2C2",
         "0x41",
         nullptr,
         nullptr,
         nullptr,
         {kOnboardPowerPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView
onboard_manifest(const char *purpose = "flight") noexcept {
  return {
      true,
      "mpilot-onboard-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kOnboardSelectedDrivers, 7U},
      {nullptr, 0U},
      {kOnboardSelectedEndpoints, 8U},
      {kOnboardAssignments, 8U},
      purpose,
  };
}

constexpr const char *kFuzeSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",       "driver/drivers_fuze_l431_fdcan",
    "driver/drivers_imu_icm45686",      "driver/drivers_imu_iim42652",
    "driver/drivers_imu_lins688bf",     "driver/drivers_mag_bmm150",
    "driver/drivers_power_ina228",      "driver/drivers_storage_fm25v05",
};
constexpr const char *kFuzeSelectedProtocols[] = {
    "protocol/l431-fuze-presence-v1"};
constexpr const char *kFuzeSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/fuze",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
};
constexpr const char *kFuzePins[] = {
    "PB12 RX/PB13 TX AF9; ISO-11898-2; 250 kbps"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kFuzeAssignments[] = {
        kOnboardAssignments[0], kOnboardAssignments[1],
        {"fuze-presence",
         "driver/drivers_fuze_l431_fdcan",
         "endpoint/mpilot-h753/fuze",
         "can",
         "FDCAN2",
         nullptr,
         "protocol/l431-fuze-presence-v1",
         nullptr,
         nullptr,
         {kFuzePins, 1U}},
        kOnboardAssignments[2], kOnboardAssignments[3],
        kOnboardAssignments[4], kOnboardAssignments[5],
        kOnboardAssignments[6], kOnboardAssignments[7],
};

jihad::firmware::HardwareConfigurationManifestView fuze_manifest() noexcept {
  return {
      true,
      "mpilot-fuze-presence-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kFuzeSelectedDrivers, 8U},
      {kFuzeSelectedProtocols, 1U},
      {kFuzeSelectedEndpoints, 9U},
      {kFuzeAssignments, 9U},
  };
}

constexpr const char *kSeekerSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",     "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",    "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",      "driver/drivers_power_ina228",
    "driver/drivers_seeker_serial",   "driver/drivers_storage_fm25v05",
};
constexpr const char *kSeekerSelectedProtocols[] = {
    "protocol/gimbal-ir-framed-serial"};
constexpr const char *kSeekerSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/seeker",
};
constexpr const char *kSeekerPins[] = {
    "PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kSeekerAssignments[] = {
        kOnboardAssignments[0], kOnboardAssignments[1],
        kOnboardAssignments[2], kOnboardAssignments[3],
        kOnboardAssignments[4], kOnboardAssignments[5],
        kOnboardAssignments[6], kOnboardAssignments[7],
        {"seeker-primary",
         "driver/drivers_seeker_serial",
         "endpoint/mpilot-h753/seeker",
         "uart",
         "UART8",
         nullptr,
         "protocol/gimbal-ir-framed-serial",
         nullptr,
         nullptr,
         {kSeekerPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView seeker_manifest() noexcept {
  return {
      true,
      "mpilot-seeker-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kSeekerSelectedDrivers, 8U},
      {kSeekerSelectedProtocols, 1U},
      {kSeekerSelectedEndpoints, 9U},
      {kSeekerAssignments, 9U},
  };
}

constexpr const char *kPwmSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",     "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",    "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",      "driver/drivers_power_ina228",
    "driver/drivers_servo_pwm_dshot", "driver/drivers_storage_fm25v05",
};
constexpr const char *kPwmSelectedProtocols[] = {"protocol/dshot"};
constexpr const char *kPwmSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/servo",
};
constexpr const char *kPwmPins[] = {"P9 IO_CH1..6"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kPwmAssignments[] = {
        kOnboardAssignments[0], kOnboardAssignments[1],
        kOnboardAssignments[2], kOnboardAssignments[3],
        kOnboardAssignments[4], kOnboardAssignments[5],
        kOnboardAssignments[6], kOnboardAssignments[7],
        {"fin-actuator-pwm",
         "driver/drivers_servo_pwm_dshot",
         "endpoint/mpilot-h753/servo",
         "pwm",
         "USART6:PX4IO:P9",
         nullptr,
         "protocol/dshot",
         nullptr,
         nullptr,
         {kPwmPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView pwm_manifest() noexcept {
  return {
      true,
      "mpilot-pwm-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kPwmSelectedDrivers, 8U},
      {kPwmSelectedProtocols, 1U},
      {kPwmSelectedEndpoints, 9U},
      {kPwmAssignments, 9U},
  };
}

constexpr const char *kCanServoSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",        "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",       "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",         "driver/drivers_power_ina228",
    "driver/drivers_servo_xqpower_can",  "driver/drivers_storage_fm25v05",
};
constexpr const char *kCanServoSelectedProtocols[] = {
    "protocol/xqpower-canopen"};
constexpr const char *kCanServoSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/servo_can",
};
constexpr const char *kCanServoPins[] = {
    "500 kbps external CAN connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kCanServoAssignments[] = {
        kOnboardAssignments[0], kOnboardAssignments[1],
        kOnboardAssignments[2], kOnboardAssignments[3],
        kOnboardAssignments[4], kOnboardAssignments[5],
        kOnboardAssignments[6], kOnboardAssignments[7],
        {"fin-actuator-can",
         "driver/drivers_servo_xqpower_can",
         "endpoint/mpilot-h753/servo_can",
         "can",
         "FDCAN1",
         nullptr,
         "protocol/xqpower-canopen",
         nullptr,
         nullptr,
         {kCanServoPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView
can_servo_manifest() noexcept {
  return {
      true,
      "mpilot-can-servo-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kCanServoSelectedDrivers, 8U},
      {kCanServoSelectedProtocols, 1U},
      {kCanServoSelectedEndpoints, 9U},
      {kCanServoAssignments, 9U},
  };
}

constexpr const char *kSelectedDrivers[] = {
    "driver/drivers_power_ina228",
};
constexpr const char *kSelectedEndpoints[] = {
    "endpoint/mpilot-h753/power_monitor_pm1",
};
constexpr const char *kPowerPins[] = {"INA228 @0x41"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kPowerAssignment[] = {
        {
            "power-monitor-primary",
            "driver/drivers_power_ina228",
            "endpoint/mpilot-h753/power_monitor_pm1",
            "i2c",
            "I2C1",
            "0x41",
            nullptr,
            nullptr,
            nullptr,
            {kPowerPins, 1U},
        },
};

jihad::firmware::HardwareConfigurationManifestView
power_only_manifest(const char *board_id = "board/mpilot-h753") noexcept {
  return {
      true,
      "mpilot-selective-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      board_id,
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kSelectedDrivers, 1U},
      {nullptr, 0U},
      {kSelectedEndpoints, 1U},
      {kPowerAssignment, 1U},
  };
}

constexpr const char *kAc160SelectedDrivers[] = {
    "driver/drivers_actuator_ac160_uart",
};
constexpr const char *kAc160SelectedProtocols[] = {
    "protocol/ac160-rs232-v1",
};
constexpr const char *kAc160SelectedEndpoints[] = {
    "endpoint/mpilot-h753/servo_command",
    "endpoint/mpilot-h753/servo_feedback",
};
constexpr const char *kAc160Pins[] = {"AC160 command bus"};
constexpr const char *kAc160FeedbackPins[] = {
    "AC160 identifier-routed feedback"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kAc160OnlyAssignment[] = {
        {
            "fin-actuator-primary",
            "driver/drivers_actuator_ac160_uart",
            "endpoint/mpilot-h753/servo_command",
            "uart",
            "UART4",
            nullptr,
            "protocol/ac160-rs232-v1",
            nullptr,
            nullptr,
            {kAc160Pins, 1U},
        },
        {
            "fin-actuator-primary",
            "driver/drivers_actuator_ac160_uart",
            "endpoint/mpilot-h753/servo_feedback",
            "uart",
            "USART3_UART7",
            nullptr,
            "protocol/ac160-rs232-v1",
            nullptr,
            nullptr,
            {kAc160FeedbackPins, 1U},
        },
};

jihad::firmware::HardwareConfigurationManifestView
ac160_only_manifest() noexcept {
  return {
      true,
      "mpilot-ac160-selective-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kAc160SelectedDrivers, 1U},
      {kAc160SelectedProtocols, 1U},
      {kAc160SelectedEndpoints, 2U},
      {kAc160OnlyAssignment, 2U},
  };
}

constexpr const char *kDronecanSelectedDrivers[] = {
    "driver/drivers_gps_dronecan_fix2",
};
constexpr const char *kDronecanSelectedProtocols[] = {
    "protocol/dronecan-fix2-v0",
};
constexpr const char *kDronecanSelectedEndpoints[] = {
    "endpoint/mpilot-h753/gps_redundant",
};
constexpr const char *kDronecanPins[] = {"board CAN connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kDronecanOnlyAssignment[] = {
        {
            "gps-redundant",
            "driver/drivers_gps_dronecan_fix2",
            "endpoint/mpilot-h753/gps_redundant",
            "can",
            "FDCAN1",
            "125",
            "protocol/dronecan-fix2-v0",
            "rail/peripheral-5v",
            nullptr,
            {kDronecanPins, 1U},
        },
};

jihad::firmware::HardwareConfigurationManifestView
dronecan_only_manifest() noexcept {
  return {
      true,
      "mpilot-dronecan-selective-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kDronecanSelectedDrivers, 1U},
      {kDronecanSelectedProtocols, 1U},
      {kDronecanSelectedEndpoints, 1U},
      {kDronecanOnlyAssignment, 1U},
  };
}

constexpr const char *kCanConflictSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",
    "driver/drivers_gps_dronecan_fix2",
    "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",
    "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",
    "driver/drivers_power_ina228",
    "driver/drivers_servo_xqpower_can",
    "driver/drivers_storage_fm25v05",
};
constexpr const char *kCanConflictSelectedProtocols[] = {
    "protocol/dronecan-fix2-v0", "protocol/xqpower-canopen"};
constexpr const char *kCanConflictSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/gps_redundant",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/servo_can",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kCanConflictAssignments[] = {
        kCanServoAssignments[0], kCanServoAssignments[1],
        kDronecanOnlyAssignment[0],
        kCanServoAssignments[2], kCanServoAssignments[3],
        kCanServoAssignments[4], kCanServoAssignments[5],
        kCanServoAssignments[6], kCanServoAssignments[7],
        kCanServoAssignments[8],
};

jihad::firmware::HardwareConfigurationManifestView
can_owner_conflict_manifest() noexcept {
  return {
      true,
      "mpilot-can-owner-conflict-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kCanConflictSelectedDrivers, 9U},
      {kCanConflictSelectedProtocols, 2U},
      {kCanConflictSelectedEndpoints, 10U},
      {kCanConflictAssignments, 10U},
  };
}

constexpr const char *kNavDataSelectedDrivers[] = {
    "driver/drivers_gps_navdata160",
};
constexpr const char *kNavDataSelectedProtocols[] = {
    "protocol/navdata160",
};
constexpr const char *kNavDataSelectedEndpoints[] = {
    "endpoint/mpilot-h753/gps_primary",
};
constexpr const char *kNavDataPins[] = {"board UART connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kNavDataOnlyAssignment[] = {
        {
            "gps-primary",
            "driver/drivers_gps_navdata160",
            "endpoint/mpilot-h753/gps_primary",
            "uart",
            "UART5",
            nullptr,
            "protocol/navdata160",
            "rail/peripheral-5v",
            nullptr,
            {kNavDataPins, 1U},
        },
};

jihad::firmware::HardwareConfigurationManifestView
navdata_only_manifest() noexcept {
  return {
      true,
      "mpilot-ubx-selective-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kNavDataSelectedDrivers, 1U},
      {kNavDataSelectedProtocols, 1U},
      {kNavDataSelectedEndpoints, 1U},
      {kNavDataOnlyAssignment, 1U},
  };
}

constexpr const char *kUbxSelectedDrivers[] = {
    "driver/drivers_baro_bmp388",     "driver/drivers_gps_ublox",
    "driver/drivers_imu_icm45686",    "driver/drivers_imu_iim42652",
    "driver/drivers_imu_lins688bf",   "driver/drivers_mag_bmm150",
    "driver/drivers_power_ina228",    "driver/drivers_storage_fm25v05",
};
constexpr const char *kUbxSelectedProtocols[] = {"protocol/ubx"};
constexpr const char *kUbxSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/gps_primary",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kUbxAssignments[] = {
        kOnboardAssignments[0], kOnboardAssignments[1],
        {"gps-f9p",
         "driver/drivers_gps_ublox",
         "endpoint/mpilot-h753/gps_primary",
         "uart",
         "UART5",
         nullptr,
         "protocol/ubx",
         "rail/peripheral-5v",
         nullptr,
         {kNavDataPins, 1U}},
        kOnboardAssignments[2], kOnboardAssignments[3],
        kOnboardAssignments[4], kOnboardAssignments[5],
        kOnboardAssignments[6], kOnboardAssignments[7],
};

jihad::firmware::HardwareConfigurationManifestView ubx_manifest() noexcept {
  return {
      true,
      "mpilot-ubx-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kUbxSelectedDrivers, 8U},
      {kUbxSelectedProtocols, 1U},
      {kUbxSelectedEndpoints, 9U},
      {kUbxAssignments, 9U},
  };
}

constexpr const char *kUbxTelemetrySelectedDrivers[] = {
    "driver/drivers_baro_bmp388",     "driver/drivers_gps_ublox",
    "driver/drivers_imu_icm45686",    "driver/drivers_imu_iim42652",
    "driver/drivers_imu_lins688bf",   "driver/drivers_mag_bmm150",
    "driver/drivers_power_ina228",    "driver/drivers_storage_fm25v05",
    "driver/drivers_uart_telemetry",
};
constexpr const char *kUbxTelemetrySelectedProtocols[] = {
    "protocol/rfd900x-transparent-uart", "protocol/ubx"};
constexpr const char *kUbxTelemetrySelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/gps_primary",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/telemetry",
};
constexpr const char *kTelemetryPins[] = {"telemetry downlink"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kUbxTelemetryAssignments[] = {
        kUbxAssignments[0], kUbxAssignments[1], kUbxAssignments[2],
        kUbxAssignments[3], kUbxAssignments[4], kUbxAssignments[5],
        kUbxAssignments[6], kUbxAssignments[7], kUbxAssignments[8],
        {"radio-primary",
         "driver/drivers_uart_telemetry",
         "endpoint/mpilot-h753/telemetry",
         "uart",
         "UART5",
         nullptr,
         "protocol/rfd900x-transparent-uart",
         "rail/peripheral-5v",
         nullptr,
         {kTelemetryPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView
ubx_telemetry_conflict_manifest() noexcept {
  return {
      true,
      "mpilot-ubx-telemetry-conflict-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kUbxTelemetrySelectedDrivers, 9U},
      {kUbxTelemetrySelectedProtocols, 2U},
      {kUbxTelemetrySelectedEndpoints, 10U},
      {kUbxTelemetryAssignments, 10U},
  };
}

constexpr const char *kCompleteFlightSelectedDrivers[] = {
    "driver/drivers_actuator_ac160_uart",
    "driver/drivers_baro_bmp388",
    "driver/drivers_fuze_l431_fdcan",
    "driver/drivers_gps_dronecan_fix2",
    "driver/drivers_gps_navdata160",
    "driver/drivers_imu_icm45686",
    "driver/drivers_imu_iim42652",
    "driver/drivers_imu_lins688bf",
    "driver/drivers_mag_bmm150",
    "driver/drivers_power_ina228",
    "driver/drivers_seeker_serial",
    "driver/drivers_storage_fm25v05",
    "driver/drivers_uart_telemetry",
};
constexpr const char *kCompleteFlightSelectedProtocols[] = {
    "protocol/ac160-rs232-v1",
    "protocol/dronecan-fix2-v0",
    "protocol/gimbal-ir-framed-serial",
    "protocol/l431-fuze-presence-v1",
    "protocol/navdata160",
    "protocol/rfd900x-transparent-uart",
};
constexpr const char *kCompleteFlightSelectedEndpoints[] = {
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/config_fram",
    "endpoint/mpilot-h753/fuze",
    "endpoint/mpilot-h753/gps_primary",
    "endpoint/mpilot-h753/gps_redundant",
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/seeker",
    "endpoint/mpilot-h753/servo_command",
    "endpoint/mpilot-h753/servo_feedback",
    "endpoint/mpilot-h753/telemetry",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kCompleteFlightAssignments[] = {
        kOnboardAssignments[0],
        kOnboardAssignments[1],
        kFuzeAssignments[2],
        kNavDataOnlyAssignment[0],
        kDronecanOnlyAssignment[0],
        kOnboardAssignments[2],
        kOnboardAssignments[3],
        kOnboardAssignments[4],
        kOnboardAssignments[5],
        kOnboardAssignments[6],
        kOnboardAssignments[7],
        kSeekerAssignments[8],
        kAc160OnlyAssignment[0],
        kAc160OnlyAssignment[1],
        kUbxTelemetryAssignments[9],
};

jihad::firmware::HardwareConfigurationManifestView
complete_flight_manifest() noexcept {
  return {
      true,
      "mpilot-complete-flight-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/mpilot-h753",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kCompleteFlightSelectedDrivers, 13U},
      {kCompleteFlightSelectedProtocols, 6U},
      {kCompleteFlightSelectedEndpoints, 15U},
      {kCompleteFlightAssignments, 15U},
  };
}

} // namespace

TEST(MpilotSensorBuses, NullFactoryReportsEverySelectedBusUnavailable) {
  brd::BoardPeripherals peripherals{};
  const auto manifest = complete_flight_manifest();
  const auto report =
      brd::sensor_buses_init_impl(nullptr, &peripherals, &manifest);
  EXPECT_EQ(report.selected_driver_count(), 14U);
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_STREQ(report.imu_primary.fail_reason, "spi3-lins688bf-unavailable");
  EXPECT_STREQ(report.imu_redundant_0.fail_reason, "spi1-icm45686-unavailable");
  EXPECT_STREQ(report.imu_redundant_1.fail_reason, "spi2-iim42652-unavailable");
  EXPECT_STREQ(report.mag.fail_reason, "i2c4-bmm150-unavailable");
  EXPECT_STREQ(report.baro.fail_reason, "i2c2-bmp388-unavailable");
  EXPECT_STREQ(report.power_pm1.fail_reason, "i2c1-ina228-unavailable");
  EXPECT_STREQ(report.power_pm2.fail_reason, "i2c2-ina228-unavailable");
  EXPECT_STREQ(report.config_fram.fail_reason, "spi5-fm25v05-unavailable");
  EXPECT_STREQ(report.gps_primary.fail_reason, "uart5-primary-gps-unavailable");
  EXPECT_STREQ(report.gps_redundant.fail_reason,
               "fdcan1-dronecan-gps-unavailable");
  EXPECT_STREQ(report.servo_command.fail_reason,
               "ac160-uart-fabric-unavailable");
  EXPECT_STREQ(report.telemetry.fail_reason, "uart5-rfd900x-unavailable");
  EXPECT_STREQ(report.seeker.fail_reason, "uart8-seeker-init-failed");
}

TEST(MpilotSensorBuses, FullFactoryConstructsThirteenDriversAndSeekerTransport) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = complete_flight_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_EQ(report.selected_driver_count(), 14U);
  // Thirteen concrete peripheral drivers are constructed here.  The seeker
  // UART is a transport only; its ISeeker is late-bound by flight_bindings.
  EXPECT_EQ(report.constructed_driver_count(), 13U);
  EXPECT_NE(peripherals.imu_primary, nullptr);
  EXPECT_NE(peripherals.imu_redundant_0, nullptr);
  EXPECT_NE(peripherals.imu_redundant_1, nullptr);
  EXPECT_NE(peripherals.mag, nullptr);
  EXPECT_NE(peripherals.baro, nullptr);
  EXPECT_NE(peripherals.power_pm1, nullptr);
  EXPECT_NE(peripherals.power_pm2, nullptr);
  EXPECT_NE(peripherals.config_fram, nullptr);
  EXPECT_NE(peripherals.gps_primary, nullptr);
  EXPECT_NE(peripherals.gps_redundant, nullptr);
  EXPECT_NE(peripherals.servo, nullptr);
  EXPECT_NE(peripherals.telemetry, nullptr);
  EXPECT_EQ(peripherals.seeker_serial, &factory.uart8);
  EXPECT_EQ(factory.spi1.open_calls, 1);
  EXPECT_EQ(factory.spi2.open_calls, 1);
  EXPECT_EQ(factory.spi3.open_calls, 1);
  EXPECT_EQ(factory.spi5.open_calls, 1);
  EXPECT_EQ(factory.i2c1.open_calls, 1);
  EXPECT_EQ(factory.i2c2.open_calls, 1);
  EXPECT_EQ(factory.i2c4.open_calls, 1);
  EXPECT_EQ(factory.spi1.last_hz, 10'000'000U);
  EXPECT_EQ(factory.spi2.last_hz, 10'000'000U);
  EXPECT_EQ(factory.spi3.last_hz, 1'000'000U);
  EXPECT_EQ(factory.spi3.last_bits_per_word, 16U);
  EXPECT_EQ(factory.spi5.last_hz, 7'500'000U);
  EXPECT_EQ(factory.i2c1.last_hz, 400'000U);
  EXPECT_EQ(factory.i2c2.last_hz, 400'000U);
  EXPECT_EQ(factory.i2c4.last_hz, 100'000U);
  EXPECT_EQ(factory.uart5.open_calls, 0);
  EXPECT_EQ(factory.uart4.open_calls, 0);
  EXPECT_EQ(factory.uart8.open_calls, 1);
  EXPECT_STREQ(factory.uart8.last_port, "UART8:SEEKER");
  EXPECT_EQ(factory.uart8.last_config.baud_rate, 115'200U);
  EXPECT_EQ(factory.uart8.last_config.data_bits, 8U);
  EXPECT_EQ(factory.uart8.last_config.parity, hal::Parity::NONE);
  EXPECT_EQ(factory.uart8.last_config.stop_bits, hal::StopBits::ONE);
  // The transport factory returns unopened handles; the concrete AC160 driver
  // owns the actual 8-N-1 open during BoardInit, not construction.
}

TEST(MpilotSensorBuses, AuthoredSerialIrSeekerUsesExclusiveUart8Gps2Path) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = seeker_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_TRUE(report.configuration.is_ready());
  ASSERT_TRUE(report.all_assignments_consumed);
  ASSERT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.seeker.selected);
  EXPECT_TRUE(report.seeker.bus_open);
  EXPECT_FALSE(report.seeker.driver_present);
  EXPECT_FALSE(report.seeker.driver_init_ok);
  EXPECT_FALSE(report.seeker.attached);
  EXPECT_STREQ(report.seeker.component_instance_id, "seeker-primary");
  EXPECT_STREQ(report.seeker.fail_reason, "serial-transport-ready");
  EXPECT_EQ(peripherals.seeker_serial, &factory.uart8);
  EXPECT_EQ(factory.uart8.open_calls, 1);
  EXPECT_STREQ(factory.uart8.last_port, "UART8:SEEKER");
  EXPECT_EQ(factory.uart8.last_config.baud_rate, 115'200U);
  EXPECT_EQ(factory.uart5.open_calls, 0);
}

TEST(MpilotSensorBuses, SeekerUartOpenFailureRemainsExplicitAndUnattached) {
  FullFactory factory;
  factory.uart8.open_status = hal::HalStatus::BUS_ERROR;
  brd::BoardPeripherals peripherals{};
  const auto manifest = seeker_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.seeker.selected);
  EXPECT_TRUE(report.seeker.bus_open);
  EXPECT_FALSE(report.seeker.driver_present);
  EXPECT_FALSE(report.seeker.attached);
  EXPECT_STREQ(report.seeker.fail_reason, "uart8-seeker-init-failed");
  EXPECT_EQ(peripherals.seeker_serial, nullptr);
}

TEST(MpilotSensorBuses, OnboardIna228UsesTheRc06ShuntsAndFullScale) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = complete_flight_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_FALSE(report.has_configuration_error());
  ASSERT_NE(peripherals.power_pm1, nullptr);
  ASSERT_NE(peripherals.power_pm2, nullptr);
  const auto *pm1 =
      static_cast<const ina228::Ina228Driver *>(peripherals.power_pm1);
  const auto *pm2 =
      static_cast<const ina228::Ina228Driver *>(peripherals.power_pm2);

  EXPECT_EQ(pm1->config().i2c_address, 0x41U);
  EXPECT_DOUBLE_EQ(pm1->config().r_shunt_ohms, 0.0005);
  EXPECT_DOUBLE_EQ(pm1->config().max_current_a, 327.68);
  EXPECT_STREQ(pm1->config().rail_name, "mpilot-power-pm1");
  EXPECT_EQ(pm2->config().i2c_address, 0x41U);
  EXPECT_DOUBLE_EQ(pm2->config().r_shunt_ohms, 0.0005);
  EXPECT_DOUBLE_EQ(pm2->config().max_current_a, 327.68);
  EXPECT_STREQ(pm2->config().rail_name, "mpilot-power-pm2");

  EXPECT_EQ(ina228::shunt_cal_reg(
                ina228::current_lsb_amps(pm1->config().max_current_a),
                pm1->config().r_shunt_ohms),
            4096U);
  EXPECT_EQ(ina228::shunt_cal_reg(
                ina228::current_lsb_amps(pm2->config().max_current_a),
                pm2->config().r_shunt_ohms),
            4096U);
}

TEST(MpilotSensorBuses, Uart5GpsRxAndTelemetryTxShareOnePhysicalOpen) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = complete_flight_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_FALSE(report.has_configuration_error());
  ASSERT_NE(peripherals.gps_primary, nullptr);
  ASSERT_NE(peripherals.telemetry, nullptr);
  EXPECT_STREQ(peripherals.gps_primary->name(), "gps-navdata160");
  EXPECT_EQ(peripherals.gps_primary->init(), hal::HalStatus::OK);
  EXPECT_EQ(peripherals.telemetry->init(), hal::HalStatus::OK);
  EXPECT_EQ(factory.uart5.open_calls, 1);

  std::uint8_t byte{0U};
  std::size_t read_count{99U};
  EXPECT_EQ(peripherals.telemetry->recv(&byte, 1U, &read_count),
            hal::HalStatus::NOT_SUPPORTED);
  EXPECT_EQ(read_count, 0U);
}

TEST(MpilotSensorBuses, AuthoredUbxGpsOwnsTheBidirectionalUart5Path) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = ubx_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_TRUE(report.configuration.is_ready());
  ASSERT_TRUE(report.all_assignments_consumed);
  ASSERT_FALSE(report.has_configuration_error());
  ASSERT_TRUE(report.gps_primary.selected);
  ASSERT_TRUE(report.gps_primary.bus_open);
  ASSERT_TRUE(report.gps_primary.driver_present);
  EXPECT_STREQ(report.gps_primary.component_instance_id, "gps-f9p");
  ASSERT_NE(peripherals.gps_primary, nullptr);
  EXPECT_STREQ(peripherals.gps_primary->name(), "ublox-ubx");
  EXPECT_EQ(peripherals.gps_primary->init(), hal::HalStatus::OK);
  EXPECT_EQ(factory.uart5.open_calls, 1);
  EXPECT_EQ(factory.uart5.write_calls, 1);
  EXPECT_GT(factory.uart5.last_write_size, 0U);
}

TEST(MpilotSensorBuses, UbxGpsAndUart5TelemetryFailBeforeBusAccess) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = ubx_telemetry_conflict_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_TRUE(report.configuration.is_ready());
  ASSERT_TRUE(report.all_assignments_consumed);
  ASSERT_TRUE(report.has_configuration_error());
  EXPECT_TRUE(report.gps_primary.configuration_error);
  EXPECT_TRUE(report.telemetry.configuration_error);
  EXPECT_STREQ(report.gps_primary.fail_reason,
               "uart5-full-duplex-owner-conflict");
  EXPECT_STREQ(report.telemetry.fail_reason,
               "uart5-full-duplex-owner-conflict");
  EXPECT_EQ(peripherals.gps_primary, nullptr);
  EXPECT_EQ(peripherals.telemetry, nullptr);
  EXPECT_EQ(factory.uart5.open_calls, 0);
}

TEST(MpilotSensorBuses, AuthoredFlightManifestRequiresEveryOnboardTuple) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = power_only_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_EQ(report.selected_driver_count(), 1U);
  EXPECT_TRUE(report.power_pm1.selected);
  EXPECT_STREQ(report.power_pm1.component_instance_id, "power-monitor-primary");
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_STREQ(report.imu_primary.fail_reason, "onboard-assignment-required");
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_EQ(peripherals.power_pm1, nullptr);
  EXPECT_EQ(peripherals.power_pm2, nullptr);
  EXPECT_EQ(peripherals.imu_primary, nullptr);
  EXPECT_EQ(peripherals.imu_redundant_0, nullptr);
  EXPECT_EQ(peripherals.imu_redundant_1, nullptr);
  EXPECT_EQ(factory.i2c1.open_calls, 0);
  EXPECT_EQ(factory.i2c2.open_calls, 0);
  EXPECT_EQ(factory.spi1.open_calls, 0);
}

TEST(MpilotSensorBuses, CompleteAuthoredOnboardSetConstructsFixedRc06Devices) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = onboard_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_EQ(report.selected_driver_count(), 8U);
  EXPECT_EQ(report.constructed_driver_count(), 8U);
  EXPECT_NE(peripherals.imu_primary, nullptr);
  EXPECT_NE(peripherals.imu_redundant_0, nullptr);
  EXPECT_NE(peripherals.imu_redundant_1, nullptr);
  EXPECT_NE(peripherals.mag, nullptr);
  EXPECT_NE(peripherals.baro, nullptr);
  EXPECT_NE(peripherals.power_pm1, nullptr);
  EXPECT_NE(peripherals.power_pm2, nullptr);
  EXPECT_NE(peripherals.config_fram, nullptr);
  EXPECT_EQ(peripherals.gps_primary, nullptr);
  EXPECT_EQ(peripherals.gps_redundant, nullptr);
  EXPECT_EQ(peripherals.servo, nullptr);
}

TEST(MpilotSensorBuses, HardwarePreflightPurposeReachesThePhysicalBusPath) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = onboard_manifest("hardware_preflight");
  const auto report = brd::sensor_buses_init_impl(
      &factory, &peripherals, &manifest, "hardware_preflight");

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_EQ(report.selected_driver_count(), 8U);
  EXPECT_EQ(report.constructed_driver_count(), 8U);
  EXPECT_GT(factory.spi1.open_calls, 0);
  EXPECT_GT(factory.i2c1.open_calls, 0);
}

TEST(MpilotSensorBuses, AuthoredPwmServoBindsThePx4IoP9Fabric) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = pwm_manifest();
  auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.servo_command.selected);
  EXPECT_TRUE(report.servo_command.bus_open);
  EXPECT_TRUE(report.servo_command.driver_present);
  EXPECT_STREQ(report.servo_command.component_instance_id,
               "fin-actuator-pwm");
  ASSERT_NE(peripherals.servo, nullptr);
  EXPECT_STREQ(peripherals.servo->name(), "pwm-dshot");
  EXPECT_EQ(factory.fdcan1.init_calls, 0);
}

TEST(MpilotSensorBuses, AuthoredXqpowerServoOwnsFdcan1At500Kbps) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = can_servo_manifest();
  auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_FALSE(report.has_configuration_error());
  EXPECT_TRUE(report.servo_command.selected);
  EXPECT_TRUE(report.servo_command.bus_open);
  EXPECT_TRUE(report.servo_command.driver_present);
  EXPECT_STREQ(report.servo_command.component_instance_id,
               "fin-actuator-can");
  ASSERT_NE(peripherals.servo, nullptr);
  EXPECT_STREQ(peripherals.servo->name(), "xqpower-can");
  EXPECT_EQ(factory.fdcan1.init_calls, 1);
  EXPECT_EQ(factory.fdcan1.last_bitrate_bps, 500'000U);
}

TEST(MpilotSensorBuses, DronecanGpsAndXqpowerCannotClaimFdcan1Together) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = can_owner_conflict_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_TRUE(report.gps_redundant.configuration_error);
  EXPECT_TRUE(report.servo_command.configuration_error);
  EXPECT_STREQ(report.gps_redundant.fail_reason,
               "fdcan1-bitrate-owner-conflict");
  EXPECT_STREQ(report.servo_command.fail_reason,
               "fdcan1-bitrate-owner-conflict");
  EXPECT_EQ(factory.fdcan1.init_calls, 0);
  EXPECT_EQ(peripherals.gps_redundant, nullptr);
  EXPECT_EQ(peripherals.servo, nullptr);
}

TEST(MpilotSensorBuses, ExternalOnlyAc160FlightManifestFailsBeforeBusAccess) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = ac160_only_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_EQ(report.selected_driver_count(), 1U);
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_EQ(peripherals.servo, nullptr);
  EXPECT_EQ(factory.spi1.open_calls, 0);
  EXPECT_EQ(factory.i2c1.open_calls, 0);
  // Construction acquires all three sourced UART paths; IServo::init owns
  // the subsequent 115200 8-N-1 opens.
  EXPECT_EQ(factory.uart4.open_calls, 0);
  EXPECT_EQ(factory.usart3.open_calls, 0);
  EXPECT_EQ(factory.uart7.open_calls, 0);
}

TEST(MpilotSensorBuses, Ac160CommandWithoutFeedbackFabricFailsExplicitly) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  auto manifest = ac160_only_manifest();
  manifest.endpoint_ids.count = 1U;
  manifest.assignments.count = 1U;
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_FALSE(report.servo_command.selected);
  EXPECT_TRUE(report.servo_command.configuration_error);
  EXPECT_STREQ(report.servo_command.fail_reason,
               "ac160-uart-fabric-incomplete");
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_EQ(peripherals.servo, nullptr);
  EXPECT_EQ(factory.uart4.open_calls, 0);
  EXPECT_EQ(factory.usart3.open_calls, 0);
  EXPECT_EQ(factory.uart7.open_calls, 0);
}

TEST(MpilotSensorBuses, ExternalOnlyDronecanFlightManifestFailsClosed) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = dronecan_only_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_EQ(report.selected_driver_count(), 1U);
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_TRUE(report.gps_redundant.selected);
  EXPECT_STREQ(report.gps_redundant.component_instance_id, "gps-redundant");
  EXPECT_FALSE(report.gps_redundant.bus_open);
  EXPECT_EQ(peripherals.gps_redundant, nullptr);
  EXPECT_EQ(peripherals.imu_primary, nullptr);
  EXPECT_EQ(peripherals.servo, nullptr);
  EXPECT_EQ(factory.fdcan1.init_calls, 0);
}

TEST(MpilotSensorBuses, ExternalOnlyNavDataFlightManifestFailsClosed) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = navdata_only_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_TRUE(report.configuration.is_ready());
  EXPECT_TRUE(report.all_assignments_consumed);
  EXPECT_EQ(report.selected_driver_count(), 1U);
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_TRUE(report.gps_primary.selected);
  EXPECT_STREQ(report.gps_primary.component_instance_id, "gps-primary");
  EXPECT_FALSE(report.gps_primary.bus_open);
  EXPECT_EQ(peripherals.gps_primary, nullptr);
  EXPECT_EQ(peripherals.gps_redundant, nullptr);
  EXPECT_EQ(peripherals.imu_primary, nullptr);
  EXPECT_EQ(peripherals.servo, nullptr);
  // Construction acquires the UART handle; IGPS::init owns the 8-N-1 open.
  EXPECT_EQ(factory.uart5.open_calls, 0);
}

TEST(MpilotSensorBuses, BoardMismatchFailsClosedBeforeOpeningBus) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = power_only_manifest("board/pixhawk-6x");
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_EQ(
      report.configuration.code,
      jihad::firmware::HardwareConfigurationValidationCode::BoardMismatch);
  EXPECT_TRUE(report.has_configuration_error());
  EXPECT_EQ(report.constructed_driver_count(), 0U);
  EXPECT_EQ(factory.i2c1.open_calls, 0);
}

TEST(MpilotSensorBuses, AuthoredFuzePresenceUsesDedicatedFdcan2) {
  FullFactory factory;
  brd::BoardPeripherals peripherals{};
  const auto manifest = fuze_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  ASSERT_FALSE(report.has_configuration_error())
      << "configuration=" << static_cast<unsigned>(report.configuration.code)
      << " table=" << static_cast<unsigned>(report.configuration.table)
      << " index=" << report.configuration.index
      << " consumed=" << report.all_assignments_consumed
      << " fuze_error=" << report.fuze_presence.configuration_error
      << " fuze_reason=" << report.fuze_presence.fail_reason;
  ASSERT_TRUE(report.fuze_presence.selected);
  EXPECT_TRUE(report.fuze_presence.bus_open);
  EXPECT_TRUE(report.fuze_presence.driver_present);
  ASSERT_NE(peripherals.fuze_presence, nullptr);
  EXPECT_EQ(factory.fdcan1.init_calls, 0);
  ASSERT_EQ(peripherals.fuze_presence->init(), hal::HalStatus::OK);
  EXPECT_EQ(factory.fdcan2.last_bitrate_bps, 250000U);
  EXPECT_EQ(factory.fdcan2.filter_calls, 1);
  ASSERT_EQ(peripherals.fuze_presence->request_check(10U), hal::HalStatus::OK);
  EXPECT_EQ(factory.fdcan2.last_tx.id, 0x100U);
  EXPECT_EQ(factory.fdcan2.last_tx.dlc, 1U);
  EXPECT_EQ(factory.fdcan2.last_tx.data[0], 0x07U);
}

TEST(MpilotSensorBuses, BusFailureStaysExplicitAndDoesNotCreateDriver) {
  FullFactory factory;
  factory.spi5.open_status = hal::HalStatus::BUS_ERROR;
  brd::BoardPeripherals peripherals{};
  const auto manifest = complete_flight_manifest();
  const auto report =
      brd::sensor_buses_init_impl(&factory, &peripherals, &manifest);

  EXPECT_FALSE(report.config_fram.bus_open);
  EXPECT_FALSE(report.config_fram.driver_present);
  EXPECT_EQ(peripherals.config_fram, nullptr);
  EXPECT_STREQ(report.config_fram.fail_reason, "spi5-fm25v05-unavailable");
  EXPECT_EQ(report.constructed_driver_count(), 12U);
}
