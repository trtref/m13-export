// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-SENSOR-BUS-001
//
// Production instantiation for the mPilot devices for which JIHAD has
// concrete drivers. Every other device in default.bsp remains explicitly
// `_pending`; this file never substitutes a mock for a missing driver.

#include "sensor_buses_init.hpp"

#include <cstddef>
#include <cstring>

#include "drivers/actuator/ac160_uart/ac160_uart_driver.hpp"
#include "drivers/actuator/pwm_dshot/pwm_dshot_driver.hpp"
#include "drivers/actuator/xqpower_can/xqpower_can_driver.hpp"
#include "drivers/baro/bmp388/bmp388_bus.hpp"
#include "drivers/baro/bmp388/bmp388_driver.hpp"
#include "drivers/gps/dronecan/dronecan_gps_driver.hpp"
#include "drivers/gps/navdata160/navdata160_driver.hpp"
#include "drivers/gps/ubx/ubx_driver.hpp"
#include "drivers/imu/icm45686/icm45686_driver.hpp"
#include "drivers/imu/iim42652/iim42652_driver.hpp"
#include "drivers/imu/lins688bf/lins688bf_driver.hpp"
#include "drivers/mag/bmm150/bmm150_driver.hpp"
#include "drivers/power/ina228/ina228_driver.hpp"
#include "drivers/pyro/l431_fuze_presence/l431_fuze_presence_driver.hpp"
#include "drivers/radio/rfd900x/rfd900x_driver.hpp"
#include "drivers/storage/fm25v05/fm25v05_driver.hpp"
#include "hal/hal_types.hpp"
#include "hardware_preflight.hpp"
#include "pin_map.hpp"

namespace jihad::boards::mpilot_h753 {

extern int clock_init() noexcept;

namespace {

constexpr char kBoardId[] = "board/mpilot-h753";
constexpr char kBoardProfile[] = "mcu";

constexpr char kLinsDriver[] = "driver/drivers_imu_lins688bf";
constexpr char kLinsEndpoint[] = "endpoint/mpilot-h753/imu_primary";
constexpr char kIcmDriver[] = "driver/drivers_imu_icm45686";
constexpr char kIcmEndpoint[] = "endpoint/mpilot-h753/imu_redundant_0";
constexpr char kIimDriver[] = "driver/drivers_imu_iim42652";
constexpr char kIimEndpoint[] = "endpoint/mpilot-h753/imu_redundant_1";
constexpr char kMagDriver[] = "driver/drivers_mag_bmm150";
constexpr char kMagEndpoint[] = "endpoint/mpilot-h753/mag";
constexpr char kBaroDriver[] = "driver/drivers_baro_bmp388";
constexpr char kBaroEndpoint[] = "endpoint/mpilot-h753/baro";
constexpr char kPowerDriver[] = "driver/drivers_power_ina228";
constexpr char kPowerPm1Endpoint[] = "endpoint/mpilot-h753/power_monitor_pm1";
constexpr char kPowerPm2Endpoint[] = "endpoint/mpilot-h753/power_monitor_pm2";
constexpr char kFramDriver[] = "driver/drivers_storage_fm25v05";
constexpr char kFramEndpoint[] = "endpoint/mpilot-h753/config_fram";
constexpr char kNavDataGpsDriver[] = "driver/drivers_gps_navdata160";
constexpr char kUbxGpsDriver[] = "driver/drivers_gps_ublox";
constexpr char kNavDataGpsEndpoint[] = "endpoint/mpilot-h753/gps_primary";
constexpr char kAc160Driver[] = "driver/drivers_actuator_ac160_uart";
constexpr char kAc160Endpoint[] = "endpoint/mpilot-h753/servo_command";
constexpr char kAc160FeedbackEndpoint[] = "endpoint/mpilot-h753/servo_feedback";
constexpr char kServoPwmDriver[] = "driver/drivers_servo_pwm_dshot";
constexpr char kServoPwmEndpoint[] = "endpoint/mpilot-h753/servo";
constexpr char kServoCanDriver[] = "driver/drivers_servo_xqpower_can";
constexpr char kServoCanEndpoint[] = "endpoint/mpilot-h753/servo_can";
constexpr char kDronecanGpsDriver[] = "driver/drivers_gps_dronecan_fix2";
constexpr char kDronecanGpsEndpoint[] = "endpoint/mpilot-h753/gps_redundant";
constexpr char kTelemetryDriver[] = "driver/drivers_uart_telemetry";
constexpr char kTelemetryEndpoint[] = "endpoint/mpilot-h753/telemetry";
constexpr char kFuzePresenceDriver[] = "driver/drivers_fuze_l431_fdcan";
constexpr char kFuzePresenceEndpoint[] = "endpoint/mpilot-h753/fuze";
constexpr char kSeekerDriver[] = "driver/drivers_seeker_serial";
constexpr char kSeekerEndpoint[] = "endpoint/mpilot-h753/seeker";

constexpr const char *kLinsPins[] = {"CS=PI4"};
constexpr const char *kIcmPins[] = {"CS=PI9"};
constexpr const char *kIimPins[] = {"CS=PH5"};
constexpr const char *kMagPins[] = {"0x10"};
constexpr const char *kBaroPins[] = {"0x76"};
constexpr const char *kPowerPins[] = {"INA228 @0x41"};
constexpr const char *kFramPins[] = {"CS=PG7"};
constexpr const char *kNavDataGpsPins[] = {"board UART connector"};
constexpr const char *kAc160Pins[] = {"AC160 command bus"};
constexpr const char *kAc160FeedbackPins[] = {
    "AC160 identifier-routed feedback"};
constexpr const char *kServoPwmPins[] = {"P9 IO_CH1..6"};
constexpr const char *kServoCanPins[] = {
    "500 kbps external CAN connector"};
constexpr const char *kDronecanGpsPins[] = {"board CAN connector"};
constexpr const char *kTelemetryPins[] = {"telemetry downlink"};
constexpr const char *kFuzePresencePins[] = {
    "PB12 RX/PB13 TX AF9; ISO-11898-2; 250 kbps"};
constexpr const char *kSeekerPins[] = {
    "PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL"};

constexpr firmware::HardwareConfigurationAssignmentSpec kLinsAssignment{
    kLinsDriver, kLinsEndpoint, "spi",           "SPI3",
    nullptr,     nullptr,       {kLinsPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kIcmAssignment{
    kIcmDriver, kIcmEndpoint, "spi", "SPI1", nullptr, nullptr, {kIcmPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kIimAssignment{
    kIimDriver, kIimEndpoint, "spi", "SPI2", nullptr, nullptr, {kIimPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kMagAssignment{
    kMagDriver, kMagEndpoint, "i2c", "I2C4", "0x10", nullptr, {kMagPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kBaroAssignment{
    kBaroDriver, kBaroEndpoint, "i2c", "I2C2", "0x76", nullptr, {kBaroPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kPowerPm1Assignment{
    kPowerDriver, kPowerPm1Endpoint, "i2c", "I2C1", "0x41",
    nullptr,      {kPowerPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kPowerPm2Assignment{
    kPowerDriver, kPowerPm2Endpoint, "i2c", "I2C2", "0x41",
    nullptr,      {kPowerPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kFramAssignment{
    kFramDriver, kFramEndpoint, "spi",           "SPI5",
    nullptr,     nullptr,       {kFramPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kNavDataGpsAssignment{
    kNavDataGpsDriver,     kNavDataGpsEndpoint,   "uart", "UART5", nullptr,
    "protocol/navdata160", {kNavDataGpsPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kUbxGpsAssignment{
    kUbxGpsDriver, kNavDataGpsEndpoint, "uart", "UART5", nullptr,
    "protocol/ubx", {kNavDataGpsPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kAc160Assignment{
    kAc160Driver,     kAc160Endpoint, "uart",
    "UART4",          nullptr,        "protocol/ac160-rs232-v1",
    {kAc160Pins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec
    kAc160FeedbackAssignment{
        kAc160Driver,
        kAc160FeedbackEndpoint,
        "uart",
        "USART3_UART7",
        nullptr,
        "protocol/ac160-rs232-v1",
        {kAc160FeedbackPins, 1U},
    };
constexpr firmware::HardwareConfigurationAssignmentSpec kServoPwmAssignment{
    kServoPwmDriver, kServoPwmEndpoint, "pwm", "USART6:PX4IO:P9", nullptr,
    "protocol/dshot", {kServoPwmPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kServoCanAssignment{
    kServoCanDriver, kServoCanEndpoint, "can", "FDCAN1", nullptr,
    "protocol/xqpower-canopen", {kServoCanPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kDronecanGpsAssignment{
    kDronecanGpsDriver,          kDronecanGpsEndpoint,   "can", "FDCAN1", "125",
    "protocol/dronecan-fix2-v0", {kDronecanGpsPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec kTelemetryAssignment{
    kTelemetryDriver,
    kTelemetryEndpoint,
    "uart",
    "UART5",
    nullptr,
    "protocol/rfd900x-transparent-uart",
    {kTelemetryPins, 1U},
};
constexpr firmware::HardwareConfigurationAssignmentSpec
    kFuzePresenceAssignment{
        kFuzePresenceDriver,
        kFuzePresenceEndpoint,
        "can",
        "FDCAN2",
        nullptr,
        "protocol/l431-fuze-presence-v1",
        {kFuzePresencePins, 1U},
    };
constexpr firmware::HardwareConfigurationAssignmentSpec kSeekerAssignment{
    kSeekerDriver,
    kSeekerEndpoint,
    "uart",
    "UART8",
    nullptr,
    "protocol/gimbal-ir-framed-serial",
    {kSeekerPins, 1U},
};
constexpr const firmware::HardwareConfigurationAssignmentSpec
    *kSupportedAssignments[] = {
        &kLinsAssignment,          &kIcmAssignment,
        &kIimAssignment,           &kMagAssignment,
        &kBaroAssignment,          &kPowerPm1Assignment,
        &kPowerPm2Assignment,      &kFramAssignment,
        &kNavDataGpsAssignment,    &kUbxGpsAssignment,
        &kAc160Assignment,
        &kAc160FeedbackAssignment, &kServoPwmAssignment,
        &kServoCanAssignment,      &kDronecanGpsAssignment,
        &kTelemetryAssignment,
        &kFuzePresenceAssignment,
        &kSeekerAssignment,
};

class HostStubFactory final : public SensorBusFactory {
public:
  hal::ISpi *open_spi(SpiBus) noexcept override { return nullptr; }
  hal::II2c *open_i2c(I2cBus) noexcept override { return nullptr; }
  hal::ISerial *open_uart(UartBus) noexcept override { return nullptr; }
  hal::ICanBus *open_can(CanBus) noexcept override { return nullptr; }
  void delay_us(std::uint32_t) noexcept override {}
};

class RebindableSpi final : public hal::ISpi {
public:
  void bind(hal::ISpi *target) noexcept { target_ = target; }
  hal::HalStatus open(const char *device, hal::SpiMode mode, std::uint32_t hz,
                      std::uint8_t bits_per_word) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->open(device, mode, hz, bits_per_word);
  }
  hal::HalStatus close() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->close();
  }
  hal::HalStatus transfer(const std::uint8_t *tx, std::uint8_t *rx,
                          std::size_t len) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->transfer(tx, rx, len);
  }
  hal::HalStatus assert_cs() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->assert_cs();
  }
  hal::HalStatus release_cs() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->release_cs();
  }
  bool is_open() const override {
    return target_ != nullptr && target_->is_open();
  }
  const char *name() const override {
    return target_ == nullptr ? "mpilot-unbound-spi" : target_->name();
  }

private:
  hal::ISpi *target_{nullptr};
};

class RebindableI2c final : public hal::II2c {
public:
  void bind(hal::II2c *target) noexcept { target_ = target; }
  hal::HalStatus open(const char *device, std::uint32_t hz) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->open(device, hz);
  }
  hal::HalStatus close() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->close();
  }
  hal::HalStatus set_slave(std::uint8_t addr) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->set_slave(addr);
  }
  hal::HalStatus read_register(std::uint8_t reg, std::uint8_t *buf,
                               std::size_t len) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->read_register(reg, buf, len);
  }
  hal::HalStatus write_register(std::uint8_t reg, const std::uint8_t *buf,
                                std::size_t len) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->write_register(reg, buf, len);
  }
  hal::HalStatus write_raw(const std::uint8_t *tx, std::size_t len) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->write_raw(tx, len);
  }
  hal::HalStatus read_raw(std::uint8_t *rx, std::size_t len) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->read_raw(rx, len);
  }
  bool is_open() const override {
    return target_ != nullptr && target_->is_open();
  }
  const char *name() const override {
    return target_ == nullptr ? "mpilot-unbound-i2c" : target_->name();
  }

private:
  hal::II2c *target_{nullptr};
};

class RebindableSerial final : public hal::ISerial {
public:
  void bind(hal::ISerial *target) noexcept { target_ = target; }
  hal::HalStatus open(const char *port,
                      const hal::SerialConfig &config) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->open(port, config);
  }
  hal::HalStatus close() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->close();
  }
  hal::HalStatus write(const std::uint8_t *bytes, std::size_t size,
                       std::size_t *written) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->write(bytes, size, written);
  }
  hal::HalStatus read(std::uint8_t *bytes, std::size_t capacity,
                      std::size_t *read_count) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->read(bytes, capacity, read_count);
  }
  std::size_t bytes_available() override {
    return target_ == nullptr ? 0U : target_->bytes_available();
  }
  bool is_open() const override {
    return target_ != nullptr && target_->is_open();
  }
  const char *name() const override {
    return target_ == nullptr ? "mpilot-unbound-uart" : target_->name();
  }

private:
  hal::ISerial *target_{nullptr};
};

// RC06 deliberately uses one physical UART5 instance in opposite directions:
// NavData160 consumes RX while RFD900x owns TX. This owner configures the
// peripheral exactly once and rejects a second client with different serial
// parameters. The directional views prevent either driver from silently
// acquiring the other side of the link.
class SharedUartOwner final {
public:
  void reset() noexcept {
    target_ = nullptr;
    opened_ = false;
    config_ = hal::SerialConfig{};
  }

  void bind(hal::ISerial *target) noexcept {
    if (target_ != target) {
      target_ = target;
      opened_ = false;
      config_ = hal::SerialConfig{};
    }
  }

  hal::HalStatus open(const char *port,
                      const hal::SerialConfig &config) noexcept {
    if (target_ == nullptr) {
      return hal::HalStatus::NOT_INITIALIZED;
    }
    if (opened_) {
      return same_config(config_, config) ? hal::HalStatus::OK
                                          : hal::HalStatus::INVALID_PARAM;
    }
    const auto status = target_->open(port, config);
    if (status == hal::HalStatus::OK) {
      config_ = config;
      opened_ = true;
    }
    return status;
  }

  hal::HalStatus close() noexcept {
    // Logical clients do not own the physical peripheral independently. It is
    // closed only by the board lifecycle, outside either directional driver.
    return opened_ ? hal::HalStatus::OK : hal::HalStatus::NOT_INITIALIZED;
  }

  hal::HalStatus write(const std::uint8_t *bytes, std::size_t size,
                       std::size_t *written) noexcept {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->write(bytes, size, written);
  }

  hal::HalStatus read(std::uint8_t *bytes, std::size_t capacity,
                      std::size_t *read_count) noexcept {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->read(bytes, capacity, read_count);
  }

  std::size_t bytes_available() noexcept {
    return target_ == nullptr ? 0U : target_->bytes_available();
  }

  bool is_open() const noexcept {
    return opened_ && target_ != nullptr && target_->is_open();
  }

  const char *name() const noexcept {
    return target_ == nullptr ? "mpilot-unbound-shared-uart5" : target_->name();
  }

private:
  static bool same_config(const hal::SerialConfig &lhs,
                          const hal::SerialConfig &rhs) noexcept {
    return lhs.baud_rate == rhs.baud_rate && lhs.data_bits == rhs.data_bits &&
           lhs.parity == rhs.parity && lhs.stop_bits == rhs.stop_bits &&
           lhs.hw_flow_control == rhs.hw_flow_control;
  }

  hal::ISerial *target_{nullptr};
  hal::SerialConfig config_{};
  bool opened_{false};
};

class DirectionalSerial final : public hal::ISerial {
public:
  DirectionalSerial(SharedUartOwner *owner, bool allow_read,
                    bool allow_write) noexcept
      : owner_{owner}, allow_read_{allow_read}, allow_write_{allow_write} {}

  hal::HalStatus open(const char *port,
                      const hal::SerialConfig &config) override {
    return owner_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                             : owner_->open(port, config);
  }
  hal::HalStatus close() override {
    return owner_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                             : owner_->close();
  }
  hal::HalStatus write(const std::uint8_t *bytes, std::size_t size,
                       std::size_t *written) override {
    if (!allow_write_) {
      if (written != nullptr) {
        *written = 0U;
      }
      return hal::HalStatus::NOT_SUPPORTED;
    }
    return owner_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                             : owner_->write(bytes, size, written);
  }
  hal::HalStatus read(std::uint8_t *bytes, std::size_t capacity,
                      std::size_t *read_count) override {
    if (!allow_read_) {
      if (read_count != nullptr) {
        *read_count = 0U;
      }
      return hal::HalStatus::NOT_SUPPORTED;
    }
    return owner_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                             : owner_->read(bytes, capacity, read_count);
  }
  std::size_t bytes_available() override {
    return allow_read_ && owner_ != nullptr ? owner_->bytes_available() : 0U;
  }
  bool is_open() const override {
    return owner_ != nullptr && owner_->is_open();
  }
  const char *name() const override {
    return owner_ == nullptr ? "mpilot-unbound-directional-uart"
                             : owner_->name();
  }

private:
  SharedUartOwner *owner_{nullptr};
  bool allow_read_{false};
  bool allow_write_{false};
};

class RebindableCan final : public hal::ICanBus {
public:
  void bind(hal::ICanBus *target) noexcept { target_ = target; }
  hal::HalStatus init(std::uint32_t bitrate_bps) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->init(bitrate_bps);
  }
  hal::HalStatus send_frame(const hal::CanFrame &frame) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->send_frame(frame);
  }
  hal::HalStatus recv_frame(hal::CanFrame *frame) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->recv_frame(frame);
  }
  hal::HalStatus set_filter(std::uint32_t filter, std::uint32_t mask,
                            bool extended) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->set_filter(filter, mask, extended);
  }
  std::uint32_t rx_count() const override {
    return target_ == nullptr ? 0U : target_->rx_count();
  }
  std::uint32_t tx_count() const override {
    return target_ == nullptr ? 0U : target_->tx_count();
  }
  std::uint32_t error_count() const override {
    return target_ == nullptr ? 0U : target_->error_count();
  }
  const char *name() const override {
    return target_ == nullptr ? "mpilot-unbound-can" : target_->name();
  }

private:
  hal::ICanBus *target_{nullptr};
};

class RebindablePwm final : public hal::IPwmOut {
public:
  void bind(hal::IPwmOut *target) noexcept { target_ = target; }
  hal::HalStatus init() override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->init();
  }
  hal::HalStatus configure_channel(std::uint8_t channel,
                                   hal::PwmProtocol protocol) override {
    return target_ == nullptr
               ? hal::HalStatus::NOT_INITIALIZED
               : target_->configure_channel(channel, protocol);
  }
  hal::HalStatus write_pulse_us(std::uint8_t channel,
                                std::uint16_t pulse) override {
    return target_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                              : target_->write_pulse_us(channel, pulse);
  }
  hal::HalStatus write_dshot(std::uint8_t channel, std::uint16_t value,
                             bool telemetry) override {
    return target_ == nullptr
               ? hal::HalStatus::NOT_INITIALIZED
               : target_->write_dshot(channel, value, telemetry);
  }
  std::uint8_t num_channels() const override {
    return target_ == nullptr ? 0U : target_->num_channels();
  }
  const char *name() const override {
    return target_ == nullptr ? "mpilot-unbound-pwm" : target_->name();
  }

private:
  hal::IPwmOut *target_{nullptr};
};

HostStubFactory &host_stub_factory() noexcept {
  static HostStubFactory
      factory; // allow-nondeterminism: pre-scheduler BSP singleton
  return factory;
}
RebindableSpi &spi1_adapter() noexcept {
  static RebindableSpi bus; // allow-nondeterminism: one physical SPI1
  return bus;
}
RebindableSpi &spi2_adapter() noexcept {
  static RebindableSpi bus; // allow-nondeterminism: one physical SPI2
  return bus;
}
RebindableSpi &spi3_adapter() noexcept {
  static RebindableSpi bus; // allow-nondeterminism: one physical SPI3
  return bus;
}
RebindableSpi &spi5_adapter() noexcept {
  static RebindableSpi bus; // allow-nondeterminism: one physical SPI5
  return bus;
}
RebindableI2c &i2c1_adapter() noexcept {
  static RebindableI2c bus; // allow-nondeterminism: one physical I2C1
  return bus;
}
RebindableI2c &i2c2_baro_adapter() noexcept {
  static RebindableI2c bus; // allow-nondeterminism: I2C2 baro binding
  return bus;
}
RebindableI2c &i2c2_power_adapter() noexcept {
  static RebindableI2c bus; // allow-nondeterminism: I2C2 power binding
  return bus;
}
RebindableI2c &i2c4_adapter() noexcept {
  static RebindableI2c bus; // allow-nondeterminism: one physical I2C4
  return bus;
}
RebindableSerial &uart4_adapter() noexcept {
  static RebindableSerial bus; // allow-nondeterminism: one AC160 command UART
  return bus;
}
SharedUartOwner &uart5_owner() noexcept {
  static SharedUartOwner owner; // allow-nondeterminism: one physical UART5
  return owner;
}
DirectionalSerial &uart5_gps_rx_adapter() noexcept {
  static DirectionalSerial bus{&uart5_owner(), true, false};
  return bus;
}
DirectionalSerial &uart5_ubx_adapter() noexcept {
  static DirectionalSerial bus{&uart5_owner(), true, true};
  return bus;
}
DirectionalSerial &uart5_telemetry_tx_adapter() noexcept {
  static DirectionalSerial bus{&uart5_owner(), false, true};
  return bus;
}
RebindableSerial &usart3_adapter() noexcept {
  static RebindableSerial bus; // allow-nondeterminism: one AC160 return UART
  return bus;
}
RebindableSerial &uart7_adapter() noexcept {
  static RebindableSerial bus; // allow-nondeterminism: one AC160 return UART
  return bus;
}
RebindableCan &fdcan1_adapter() noexcept {
  static RebindableCan bus; // allow-nondeterminism: one physical FDCAN1
  return bus;
}
RebindableCan &fdcan2_adapter() noexcept {
  static RebindableCan bus; // allow-nondeterminism: one physical FDCAN2
  return bus;
}
RebindablePwm &px4io_pwm_adapter() noexcept {
  static RebindablePwm output; // allow-nondeterminism: one P9 PWM fabric
  return output;
}

class RebindableDelay final {
public:
  void bind(SensorBusFactory *factory) noexcept { factory_ = factory; }
  static void delay(std::uint32_t duration_us, void *user) noexcept {
    auto *self = static_cast<RebindableDelay *>(user);
    if (self != nullptr && self->factory_ != nullptr) {
      self->factory_->delay_us(duration_us);
    }
  }

private:
  SensorBusFactory *factory_{nullptr};
};

class RebindableTimestamp final {
public:
  void bind(SensorBusFactory *factory) noexcept { factory_ = factory; }
  static std::uint64_t now(void *user) noexcept {
    auto *self = static_cast<RebindableTimestamp *>(user);
    return self == nullptr || self->factory_ == nullptr
               ? 0U
               : self->factory_->timestamp_us();
  }

private:
  SensorBusFactory *factory_{nullptr};
};

RebindableDelay &lins_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one SPI3 timing owner
  return delay;
}
RebindableDelay &iim_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one SPI2 timing owner
  return delay;
}
RebindableDelay &icm_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one SPI1 timing owner
  return delay;
}
RebindableDelay &mag_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one I2C4 timing owner
  return delay;
}
RebindableDelay &baro_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one I2C2 timing owner
  return delay;
}
RebindableDelay &fram_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one SPI5 timing owner
  return delay;
}
RebindableDelay &ubx_delay_adapter() noexcept {
  static RebindableDelay delay; // allow-nondeterminism: one UART5 timing owner
  return delay;
}
RebindableTimestamp &ac160_timestamp_adapter() noexcept {
  static RebindableTimestamp clock; // allow-nondeterminism: one board DWT owner
  return clock;
}
RebindableTimestamp &dronecan_timestamp_adapter() noexcept {
  static RebindableTimestamp clock; // allow-nondeterminism: one GPS2 clock
  return clock;
}
RebindableTimestamp &navdata_timestamp_adapter() noexcept {
  static RebindableTimestamp clock; // allow-nondeterminism: one GPS1 clock
  return clock;
}
RebindableTimestamp &telemetry_timestamp_adapter() noexcept {
  static RebindableTimestamp clock; // allow-nondeterminism: one radio clock
  return clock;
}

drivers::lins688bf::Lins688bfDriver *
lins_singleton(hal::ISpi *spi, SensorBusFactory *factory) noexcept {
  spi3_adapter().bind(spi);
  lins_delay_adapter().bind(factory);
  static drivers::lins688bf::Lins688bfConfig cfg{};
  cfg.spi = &spi3_adapter();
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &lins_delay_adapter();
  cfg.sensor_to_body = drivers::lins688bf::kMpilotLinsToBody;
  static drivers::lins688bf::Lins688bfDriver drv{cfg};
  return &drv;
}
drivers::icm45686::Icm45686Driver *
icm_singleton(hal::ISpi *spi, SensorBusFactory *factory) noexcept {
  spi1_adapter().bind(spi);
  icm_delay_adapter().bind(factory);
  static drivers::icm45686::Icm45686Config cfg{};
  cfg.spi = &spi1_adapter();
  cfg.odr = drivers::icm45686::Odr::RATE_1600_HZ;
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &icm_delay_adapter();
  static drivers::icm45686::Icm45686Driver drv{cfg};
  return &drv;
}
drivers::iim42652::Iim42652Driver *
iim_singleton(hal::ISpi *spi, SensorBusFactory *factory) noexcept {
  spi2_adapter().bind(spi);
  iim_delay_adapter().bind(factory);
  static drivers::iim42652::Iim42652Config cfg{};
  cfg.spi = &spi2_adapter();
  cfg.odr = drivers::iim42652::Odr::Rate8Khz;
  cfg.sensor_to_body = drivers::iim42652::kMpilotIimToBody;
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &iim_delay_adapter();
  static drivers::iim42652::Iim42652Driver drv{cfg};
  return &drv;
}

drivers::ac160_uart::Ac160UartDriver *
ac160_singleton(hal::ISerial *uart4, hal::ISerial *usart3, hal::ISerial *uart7,
                SensorBusFactory *factory) noexcept {
  uart4_adapter().bind(uart4);
  usart3_adapter().bind(usart3);
  uart7_adapter().bind(uart7);
  ac160_timestamp_adapter().bind(factory);
  static drivers::ac160_uart::Ac160Config config{};
  config.command_bus = &uart4_adapter();
  config.feedback_buses = {
      &uart4_adapter(),
      &usart3_adapter(),
      &uart7_adapter(),
  };
  config.timestamp_us = &RebindableTimestamp::now;
  config.timestamp_user = &ac160_timestamp_adapter();
  static drivers::ac160_uart::Ac160UartDriver driver{config};
  return &driver;
}
drivers::pwm_dshot::PwmDshotDriver *
pwm_servo_singleton(hal::IPwmOut *pwm) noexcept {
  px4io_pwm_adapter().bind(pwm);
  static drivers::pwm_dshot::PwmDshotConfig config{};
  config.pwm = &px4io_pwm_adapter();
  config.protocols = {
      hal::PwmProtocol::PWM_400HZ,
      hal::PwmProtocol::PWM_400HZ,
      hal::PwmProtocol::PWM_400HZ,
      hal::PwmProtocol::PWM_400HZ,
  };
  config.angle_limit_deg = 15.0F;
  static drivers::pwm_dshot::PwmDshotDriver driver{config};
  return &driver;
}
drivers::xqpower_can::XqpowerCanDriver *
can_servo_singleton(hal::ICanBus *can) noexcept {
  fdcan1_adapter().bind(can);
  static drivers::xqpower_can::XqpowerCanConfig config{};
  config.bus = &fdcan1_adapter();
  config.angle_limit_deg = 15.0F;
  config.pdo_interval_ms = 10U;
  static drivers::xqpower_can::XqpowerCanDriver driver{config};
  return &driver;
}
drivers::dronecan_gps::DronecanGpsDriver *
dronecan_gps_singleton(hal::ICanBus *can, SensorBusFactory *factory) noexcept {
  fdcan1_adapter().bind(can);
  dronecan_timestamp_adapter().bind(factory);
  static drivers::dronecan_gps::DronecanGpsConfig config{};
  config.bus = &fdcan1_adapter();
  config.timestamp_us = &RebindableTimestamp::now;
  config.timestamp_user = &dronecan_timestamp_adapter();
  config.bitrate_bps = 1'000'000U;
  config.expected_source_node_id = 125U;
  config.max_frames_per_read = 32U;
  config.nominal_rate_hz = 9.0;
  config.stale_timeout_us = 500'000U;
  config.transfer_timeout_us = 200'000U;
  static drivers::dronecan_gps::DronecanGpsDriver driver{config};
  return &driver;
}
drivers::l431_fuze_presence::L431FuzePresenceDriver *
fuze_presence_singleton(hal::ICanBus *can) noexcept {
  fdcan2_adapter().bind(can);
  static drivers::l431_fuze_presence::L431FuzePresenceDriver driver{
      &fdcan2_adapter()};
  return &driver;
}
drivers::navdata160::NavData160GpsDriver *
navdata_gps_singleton(hal::ISerial *uart, SensorBusFactory *factory) noexcept {
  uart5_owner().bind(uart);
  navdata_timestamp_adapter().bind(factory);
  static drivers::navdata160::NavData160Config config{};
  config.serial = &uart5_gps_rx_adapter();
  config.port = "UART5:NAVDATA160";
  config.timestamp_us = &RebindableTimestamp::now;
  config.timestamp_user = &navdata_timestamp_adapter();
  config.nominal_rate_hz = 5.0;
  static drivers::navdata160::NavData160GpsDriver driver{config};
  return &driver;
}
drivers::ubx::UbxGpsDriver *
ubx_gps_singleton(hal::ISerial *uart, SensorBusFactory *factory) noexcept {
  uart5_owner().bind(uart);
  ubx_delay_adapter().bind(factory);
  static drivers::ubx::UbxGpsConfig config{};
  config.serial = &uart5_ubx_adapter();
  config.port = "UART5:UBX";
  config.delay_us = &RebindableDelay::delay;
  config.delay_user = &ubx_delay_adapter();
  config.measurement_rate_hz = 10U;
  static drivers::ubx::UbxGpsDriver driver{config};
  return &driver;
}
drivers::rfd900x::Rfd900xDriver *
rfd900x_singleton(hal::ISerial *uart, SensorBusFactory *factory) noexcept {
  uart5_owner().bind(uart);
  telemetry_timestamp_adapter().bind(factory);
  static drivers::rfd900x::Rfd900xConfig config{};
  config.serial = &uart5_telemetry_tx_adapter();
  config.port_name = "UART5:RFD900X";
  config.baud_rate = 115'200U;
  config.timestamp = &RebindableTimestamp::now;
  config.timestamp_user = &telemetry_timestamp_adapter();
  static drivers::rfd900x::Rfd900xDriver driver{config};
  return &driver;
}
drivers::bmm150::Bmm150Driver *
mag_singleton(hal::II2c *i2c, SensorBusFactory *factory) noexcept {
  i2c4_adapter().bind(i2c);
  mag_delay_adapter().bind(factory);
  static drivers::bmm150::Bmm150Config cfg{};
  cfg.i2c = &i2c4_adapter();
  cfg.slave_addr = I2C4_BMM150_ADDR;
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &mag_delay_adapter();
  static drivers::bmm150::Bmm150Driver drv{cfg};
  return &drv;
}
drivers::bmp388::Bmp388Driver *
baro_singleton(hal::II2c *i2c, SensorBusFactory *factory) noexcept {
  i2c2_baro_adapter().bind(i2c);
  baro_delay_adapter().bind(factory);
  static drivers::bmp388::Bmp388I2cBus bus{&i2c2_baro_adapter(),
                                           I2C2_BMP388_ADDR};
  static drivers::bmp388::Bmp388Config cfg{};
  cfg.bus = &bus;
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &baro_delay_adapter();
  static drivers::bmp388::Bmp388Driver drv{cfg};
  return &drv;
}
drivers::ina228::Ina228Driver *power_pm1_singleton(hal::II2c *i2c) noexcept {
  i2c1_adapter().bind(i2c);
  static drivers::ina228::Ina228Config cfg{};
  cfg.i2c_address = I2C1_INA228_PM1_ADDR;
  cfg.r_shunt_ohms = INA228_PM1_SHUNT_OHMS;
  cfg.max_current_a = INA228_PM1_MEASUREMENT_FULL_SCALE_A;
  cfg.rail_name = "mpilot-power-pm1";
  static drivers::ina228::Ina228Driver drv{&i2c1_adapter(), cfg};
  return &drv;
}
drivers::ina228::Ina228Driver *power_pm2_singleton(hal::II2c *i2c) noexcept {
  i2c2_power_adapter().bind(i2c);
  static drivers::ina228::Ina228Config cfg{};
  cfg.i2c_address = I2C2_INA228_PM2_ADDR;
  cfg.r_shunt_ohms = INA228_PM2_SHUNT_OHMS;
  cfg.max_current_a = INA228_PM2_MEASUREMENT_FULL_SCALE_A;
  cfg.rail_name = "mpilot-power-pm2";
  static drivers::ina228::Ina228Driver drv{&i2c2_power_adapter(), cfg};
  return &drv;
}
drivers::fm25v05::Fm25v05Driver *
fram_singleton(hal::ISpi *spi, SensorBusFactory *factory) noexcept {
  spi5_adapter().bind(spi);
  fram_delay_adapter().bind(factory);
  static drivers::fm25v05::Fm25v05Config cfg{};
  cfg.spi = &spi5_adapter();
  cfg.delay_us = &RebindableDelay::delay;
  cfg.delay_user = &fram_delay_adapter();
  static drivers::fm25v05::Fm25v05Driver drv{cfg};
  return &drv;
}

bool open_spi(hal::ISpi *spi, const char *device, hal::SpiMode mode,
              std::uint32_t hz, std::uint8_t bits_per_word = 8U) noexcept {
  return spi != nullptr &&
         spi->open(device, mode, hz, bits_per_word) == hal::HalStatus::OK;
}
bool open_i2c(hal::II2c *i2c, const char *device,
              std::uint32_t hz = 400'000U) noexcept {
  return i2c != nullptr && i2c->open(device, hz) == hal::HalStatus::OK;
}

void mark_present(SensorSlotStatus &slot) noexcept {
  slot.driver_present = true;
  slot.fail_reason = "driver-constructed";
}

void select_slot(
    SensorSlotStatus &slot,
    const firmware::HardwareConfigurationSelection &selection,
    const firmware::HardwareConfigurationAssignmentSpec &spec) noexcept {
  const auto match = selection.match_assignment(spec);
  slot.selected =
      match == firmware::HardwareConfigurationAssignmentMatch::Matched;
  slot.configuration_error =
      match == firmware::HardwareConfigurationAssignmentMatch::TupleMismatch ||
      match ==
          firmware::HardwareConfigurationAssignmentMatch::InvalidConfiguration;
  if (slot.selected && selection.is_authored() &&
      !selection.copy_component_instance_id(
          spec.board_endpoint_id, slot.component_instance_id,
          sizeof(slot.component_instance_id))) {
    slot.selected = false;
    slot.configuration_error = true;
  }
  if (!slot.selected) {
    slot.fail_reason =
        match == firmware::HardwareConfigurationAssignmentMatch::
                     InvalidConfiguration
            ? "hardware-configuration-invalid"
            : (slot.configuration_error ? "hardware-assignment-mismatch"
                                        : "not-selected");
  }
}

void select_required_onboard_slot(
    SensorSlotStatus &slot,
    const firmware::HardwareConfigurationSelection &selection,
    const firmware::HardwareConfigurationAssignmentSpec &spec) noexcept {
  select_slot(slot, selection, spec);
  if (selection.is_authored() && !slot.selected) {
    slot.configuration_error = true;
    if (slot.fail_reason == nullptr ||
        std::strcmp(slot.fail_reason, "not-selected") == 0) {
      slot.fail_reason = "onboard-assignment-required";
    }
  }
}

void select_gps_primary_slot(
    SensorSlotStatus &slot,
    const firmware::HardwareConfigurationSelection &selection) noexcept {
  SensorSlotStatus navdata{};
  SensorSlotStatus ubx{};
  select_slot(navdata, selection, kNavDataGpsAssignment);
  // The legacy/no-generated-configuration path preserves the deployed donor
  // receiver. UBX becomes active only through an authored installation tuple.
  if (!selection.is_authored()) {
    slot = navdata;
    return;
  }
  select_slot(ubx, selection, kUbxGpsAssignment);
  if (navdata.selected && ubx.selected) {
    slot = navdata;
    slot.selected = false;
    slot.configuration_error = true;
    slot.fail_reason = "multiple-primary-gps-drivers-selected";
    return;
  }
  // Both alternatives share one endpoint.  Therefore the unselected
  // alternative reports TupleMismatch when the authored tuple names the
  // other driver; that mismatch is expected and must not override the exact
  // match.  Only surface a mismatch when neither supported tuple matched.
  if (navdata.selected) {
    slot = navdata;
  } else if (ubx.selected) {
    slot = ubx;
  } else {
    slot = navdata.configuration_error ? navdata : ubx;
  }
}

void select_servo_slot(
    SensorSlotStatus &slot,
    const firmware::HardwareConfigurationSelection &selection) noexcept {
  SensorSlotStatus command{};
  SensorSlotStatus feedback{};
  SensorSlotStatus ac160{};
  SensorSlotStatus pwm{};
  SensorSlotStatus can{};
  select_slot(command, selection, kAc160Assignment);
  select_slot(feedback, selection, kAc160FeedbackAssignment);
  if (command.selected != feedback.selected) {
    ac160 = command.selected ? command : feedback;
    ac160.selected = false;
    ac160.configuration_error = true;
    ac160.fail_reason = "ac160-uart-fabric-incomplete";
  } else if (command.selected) {
    ac160 = command;
  } else {
    ac160 = command.configuration_error ? command : feedback;
  }
  // The legacy/no-generated-configuration probe keeps the BSP's historical
  // AC160 default. Alternative installation fabrics are selected only by an
  // authored HardwareConfigurationV2 record.
  if (!selection.is_authored()) {
    slot = ac160;
    return;
  }
  select_slot(pwm, selection, kServoPwmAssignment);
  select_slot(can, selection, kServoCanAssignment);

  const unsigned selected_count = static_cast<unsigned>(ac160.selected) +
                                  static_cast<unsigned>(pwm.selected) +
                                  static_cast<unsigned>(can.selected);
  if (selected_count > 1U) {
    slot = ac160.selected ? ac160 : (pwm.selected ? pwm : can);
    slot.selected = false;
    slot.configuration_error = true;
    slot.fail_reason = "multiple-primary-servo-fabrics-selected";
    return;
  }
  if (ac160.configuration_error || pwm.configuration_error ||
      can.configuration_error) {
    slot = ac160.configuration_error
               ? ac160
               : (pwm.configuration_error ? pwm : can);
    return;
  }
  slot = ac160.selected ? ac160 : (pwm.selected ? pwm : can);
}

} // namespace

std::uint8_t SensorBusInitReport::selected_driver_count() const noexcept {
  const unsigned count = static_cast<unsigned>(imu_primary.selected) +
                         static_cast<unsigned>(imu_redundant_0.selected) +
                         static_cast<unsigned>(imu_redundant_1.selected) +
                         static_cast<unsigned>(mag.selected) +
                         static_cast<unsigned>(baro.selected) +
                         static_cast<unsigned>(power_pm1.selected) +
                         static_cast<unsigned>(power_pm2.selected) +
                         static_cast<unsigned>(config_fram.selected) +
                         static_cast<unsigned>(gps_primary.selected) +
                         static_cast<unsigned>(gps_redundant.selected) +
                         static_cast<unsigned>(servo_command.selected) +
                         static_cast<unsigned>(telemetry.selected) +
                         static_cast<unsigned>(fuze_presence.selected) +
                         static_cast<unsigned>(seeker.selected);
  return static_cast<std::uint8_t>(count);
}

std::uint8_t SensorBusInitReport::constructed_driver_count() const noexcept {
  const unsigned count = static_cast<unsigned>(imu_primary.driver_present) +
                         static_cast<unsigned>(imu_redundant_0.driver_present) +
                         static_cast<unsigned>(imu_redundant_1.driver_present) +
                         static_cast<unsigned>(mag.driver_present) +
                         static_cast<unsigned>(baro.driver_present) +
                         static_cast<unsigned>(power_pm1.driver_present) +
                         static_cast<unsigned>(power_pm2.driver_present) +
                         static_cast<unsigned>(config_fram.driver_present) +
                         static_cast<unsigned>(gps_primary.driver_present) +
                         static_cast<unsigned>(gps_redundant.driver_present) +
                         static_cast<unsigned>(servo_command.driver_present) +
                         static_cast<unsigned>(telemetry.driver_present) +
                         static_cast<unsigned>(fuze_presence.driver_present) +
                         static_cast<unsigned>(seeker.driver_present);
  return static_cast<std::uint8_t>(count);
}

std::uint8_t SensorBusInitReport::attached_driver_count() const noexcept {
  const unsigned count = static_cast<unsigned>(imu_primary.attached) +
                         static_cast<unsigned>(imu_redundant_0.attached) +
                         static_cast<unsigned>(imu_redundant_1.attached) +
                         static_cast<unsigned>(mag.attached) +
                         static_cast<unsigned>(baro.attached) +
                         static_cast<unsigned>(power_pm1.attached) +
                         static_cast<unsigned>(power_pm2.attached) +
                         static_cast<unsigned>(config_fram.attached) +
                         static_cast<unsigned>(gps_primary.attached) +
                         static_cast<unsigned>(gps_redundant.attached) +
                         static_cast<unsigned>(servo_command.attached) +
                         static_cast<unsigned>(telemetry.attached) +
                         static_cast<unsigned>(fuze_presence.attached) +
                         static_cast<unsigned>(seeker.attached);
  return static_cast<std::uint8_t>(count);
}

bool SensorBusInitReport::has_configuration_error() const noexcept {
  return !configuration.is_usable() || !all_assignments_consumed ||
         imu_primary.configuration_error ||
         imu_redundant_0.configuration_error ||
         imu_redundant_1.configuration_error || mag.configuration_error ||
         baro.configuration_error || power_pm1.configuration_error ||
         power_pm2.configuration_error || config_fram.configuration_error ||
         gps_primary.configuration_error || gps_redundant.configuration_error ||
         servo_command.configuration_error || telemetry.configuration_error ||
         fuze_presence.configuration_error || seeker.configuration_error;
}

bool SensorBusInitReport::is_degraded() const noexcept {
  return selected_driver_count() != attached_driver_count();
}

int hardware_configuration_preflight() noexcept {
  hardware_preflight_invalidate_published_report();
  const int clock_rc = clock_init();
  if (clock_rc != 0) {
    return clock_rc;
  }
  return hardware_preflight_run_and_publish(production_sensor_bus_factory());
}

int hardware_configuration_preflight_refresh() noexcept {
  return hardware_preflight_run_and_publish(production_sensor_bus_factory());
}

SensorBusInitReport
sensor_buses_init_impl(SensorBusFactory *factory,
                       BoardPeripherals *out_peripherals,
                       const firmware::HardwareConfigurationManifestView
                           *configuration_override,
                       const char *expected_configuration_purpose) noexcept {
  if (out_peripherals != nullptr) {
    *out_peripherals = BoardPeripherals{};
  }
  if (factory == nullptr) {
    factory = &host_stub_factory();
  }

  SensorBusInitReport rep{};
  uart5_owner().reset();
  const auto selection =
      configuration_override != nullptr
          ? firmware::resolve_hardware_configuration(*configuration_override,
                                                     kBoardId, kBoardProfile,
                                                     expected_configuration_purpose)
          : firmware::active_hardware_configuration_selection(kBoardId,
                                                              kBoardProfile,
                                                              expected_configuration_purpose);
  rep.configuration = selection.validation();
  rep.all_assignments_consumed =
      selection.all_authored_assignments_consumed(kSupportedAssignments, 18U);

  select_required_onboard_slot(rep.imu_primary, selection, kLinsAssignment);
  select_required_onboard_slot(rep.imu_redundant_0, selection, kIcmAssignment);
  select_required_onboard_slot(rep.imu_redundant_1, selection, kIimAssignment);
  select_required_onboard_slot(rep.mag, selection, kMagAssignment);
  select_required_onboard_slot(rep.baro, selection, kBaroAssignment);
  select_required_onboard_slot(rep.power_pm1, selection, kPowerPm1Assignment);
  select_required_onboard_slot(rep.power_pm2, selection, kPowerPm2Assignment);
  select_required_onboard_slot(rep.config_fram, selection, kFramAssignment);
  select_gps_primary_slot(rep.gps_primary, selection);
  select_slot(rep.gps_redundant, selection, kDronecanGpsAssignment);
  select_servo_slot(rep.servo_command, selection);
  select_slot(rep.telemetry, selection, kTelemetryAssignment);
  select_slot(rep.fuze_presence, selection, kFuzePresenceAssignment);
  select_slot(rep.seeker, selection, kSeekerAssignment);

  if (selection.is_authored() && rep.gps_primary.selected &&
      selection.selects_driver(kUbxGpsDriver) && rep.telemetry.selected) {
    rep.gps_primary.selected = false;
    rep.gps_primary.configuration_error = true;
    rep.gps_primary.fail_reason = "uart5-full-duplex-owner-conflict";
    rep.telemetry.selected = false;
    rep.telemetry.configuration_error = true;
    rep.telemetry.fail_reason = "uart5-full-duplex-owner-conflict";
  }

  if (selection.is_authored() && rep.gps_redundant.selected &&
      selection.selects_driver(kServoCanDriver)) {
    rep.gps_redundant.selected = false;
    rep.gps_redundant.configuration_error = true;
    rep.gps_redundant.fail_reason = "fdcan1-bitrate-owner-conflict";
    rep.servo_command.selected = false;
    rep.servo_command.configuration_error = true;
    rep.servo_command.fail_reason = "fdcan1-bitrate-owner-conflict";
  }

  // An authored flight manifest is an execution authority, not a probe list.
  // Reject it before touching buses when fixed RC06 silicon is missing or an
  // external composite driver is only partially authored. The dedicated
  // hardware_preflight path resolves its own purpose and probes the complete
  // immutable onboard set in hardware_preflight.cpp.
  if (rep.has_configuration_error()) {
    return rep;
  }

  if (rep.imu_primary.selected) {
    auto *spi = factory->open_spi(SpiBus::Spi3_Lins688bf);
    rep.imu_primary.bus_open =
        open_spi(spi, "SPI3:LINS688BF", hal::SpiMode::MODE_3,
                 drivers::lins688bf::kBurstClockHzMax, 16U);
    if (!rep.imu_primary.bus_open) {
      rep.imu_primary.fail_reason = "spi3-lins688bf-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->imu_primary = lins_singleton(spi, factory);
      }
      mark_present(rep.imu_primary);
    }
  }

  if (rep.imu_redundant_0.selected) {
    auto *spi = factory->open_spi(SpiBus::Spi1_Icm45686);
    rep.imu_redundant_0.bus_open =
        open_spi(spi, "SPI1:ICM45686", hal::SpiMode::MODE_3, 10'000'000U);
    if (!rep.imu_redundant_0.bus_open) {
      rep.imu_redundant_0.fail_reason = "spi1-icm45686-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->imu_redundant_0 = icm_singleton(spi, factory);
      }
      mark_present(rep.imu_redundant_0);
    }
  }

  if (rep.imu_redundant_1.selected) {
    auto *spi = factory->open_spi(SpiBus::Spi2_Iim42652);
    rep.imu_redundant_1.bus_open =
        open_spi(spi, "SPI2:IIM42652", hal::SpiMode::MODE_3, 10'000'000U);
    if (!rep.imu_redundant_1.bus_open) {
      rep.imu_redundant_1.fail_reason = "spi2-iim42652-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->imu_redundant_1 = iim_singleton(spi, factory);
      }
      mark_present(rep.imu_redundant_1);
    }
  }

  if (rep.mag.selected) {
    auto *i2c = factory->open_i2c(I2cBus::I2c4_Mag);
    rep.mag.bus_open = open_i2c(i2c, "I2C4:BMM150", 100'000U);
    if (!rep.mag.bus_open) {
      rep.mag.fail_reason = "i2c4-bmm150-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->mag = mag_singleton(i2c, factory);
      }
      mark_present(rep.mag);
    }
  }

  if (rep.baro.selected || rep.power_pm2.selected) {
    auto *i2c = factory->open_i2c(I2cBus::I2c2_BaroAndPowerPm2);
    const bool bus_open = open_i2c(i2c, "I2C2:BMP388+INA228");
    if (rep.baro.selected) {
      rep.baro.bus_open = bus_open;
      if (!bus_open) {
        rep.baro.fail_reason = "i2c2-bmp388-unavailable";
      } else {
        if (out_peripherals != nullptr) {
          out_peripherals->baro = baro_singleton(i2c, factory);
        }
        mark_present(rep.baro);
      }
    }
    if (rep.power_pm2.selected) {
      rep.power_pm2.bus_open = bus_open;
      if (!bus_open) {
        rep.power_pm2.fail_reason = "i2c2-ina228-unavailable";
      } else {
        if (out_peripherals != nullptr) {
          out_peripherals->power_pm2 = power_pm2_singleton(i2c);
        }
        mark_present(rep.power_pm2);
      }
    }
  }

  if (rep.power_pm1.selected) {
    auto *i2c = factory->open_i2c(I2cBus::I2c1_PowerPm1);
    rep.power_pm1.bus_open = open_i2c(i2c, "I2C1:INA228");
    if (!rep.power_pm1.bus_open) {
      rep.power_pm1.fail_reason = "i2c1-ina228-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->power_pm1 = power_pm1_singleton(i2c);
      }
      mark_present(rep.power_pm1);
    }
  }

  if (rep.config_fram.selected) {
    auto *spi = factory->open_spi(SpiBus::Spi5_ConfigFram);
    rep.config_fram.bus_open =
        open_spi(spi, "SPI5:FM25V05", hal::SpiMode::MODE_0, 7'500'000U);
    if (!rep.config_fram.bus_open) {
      rep.config_fram.fail_reason = "spi5-fm25v05-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->config_fram = fram_singleton(spi, factory);
      }
      mark_present(rep.config_fram);
    }
  }

  if (rep.gps_primary.selected) {
    auto *uart = factory->open_uart(UartBus::Uart5_GpsPrimary);
    rep.gps_primary.bus_open = uart != nullptr;
    if (!rep.gps_primary.bus_open) {
      rep.gps_primary.fail_reason = "uart5-primary-gps-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->gps_primary =
            selection.is_authored() && selection.selects_driver(kUbxGpsDriver)
                ? static_cast<hal::IGPS *>(ubx_gps_singleton(uart, factory))
                : static_cast<hal::IGPS *>(navdata_gps_singleton(uart, factory));
      }
      mark_present(rep.gps_primary);
    }
  }

  if (rep.telemetry.selected) {
    auto *uart = factory->open_uart(UartBus::Uart5_Telemetry);
    rep.telemetry.bus_open = uart != nullptr;
    if (!rep.telemetry.bus_open) {
      rep.telemetry.fail_reason = "uart5-rfd900x-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->telemetry = rfd900x_singleton(uart, factory);
      }
      mark_present(rep.telemetry);
    }
  }

  if (rep.seeker.selected) {
    auto *serial = factory->open_uart(UartBus::Uart8_Seeker);
    rep.seeker.bus_open = serial != nullptr;
    hal::HalStatus status = hal::HalStatus::NOT_INITIALIZED;
    if (serial != nullptr) {
      const hal::SerialConfig config{115'200U, 8U, hal::Parity::NONE,
                                     hal::StopBits::ONE, false};
      status = serial->open("UART8:SEEKER", config);
      if (status == hal::HalStatus::OK && out_peripherals != nullptr) {
        out_peripherals->seeker_serial = serial;
      }
    }
    if (status == hal::HalStatus::OK) {
      // This stage owns only the physical UART transport.  The ISeeker driver
      // is created and initialized later from the mission-sliced registry in
      // flight_bindings; report_seeker_runtime_attachment() completes these
      // driver fields after that succeeds.
      rep.seeker.fail_reason = "serial-transport-ready";
    } else {
      rep.seeker.fail_reason = "uart8-seeker-init-failed";
    }
  }

  if (rep.gps_redundant.selected) {
    auto *can = factory->open_can(CanBus::Fdcan1_DronecanGps);
    rep.gps_redundant.bus_open = can != nullptr;
    if (!rep.gps_redundant.bus_open) {
      rep.gps_redundant.fail_reason = "fdcan1-dronecan-gps-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->gps_redundant = dronecan_gps_singleton(can, factory);
      }
      mark_present(rep.gps_redundant);
    }
  }

  if (rep.servo_command.selected) {
    if (selection.selects_driver(kAc160Driver)) {
      auto *uart4 = factory->open_uart(UartBus::Uart4_Ac160CommandAndReturn);
      auto *usart3 = factory->open_uart(UartBus::Usart3_Ac160Feedback);
      auto *uart7 = factory->open_uart(UartBus::Uart7_Ac160Feedback);
      rep.servo_command.bus_open =
          uart4 != nullptr && usart3 != nullptr && uart7 != nullptr;
      if (!rep.servo_command.bus_open) {
        rep.servo_command.fail_reason = "ac160-uart-fabric-unavailable";
      } else {
        if (out_peripherals != nullptr) {
          out_peripherals->servo =
              ac160_singleton(uart4, usart3, uart7, factory);
        }
        mark_present(rep.servo_command);
      }
    } else if (selection.selects_driver(kServoPwmDriver)) {
      auto *pwm = factory->open_pwm();
      rep.servo_command.bus_open = pwm != nullptr;
      if (!rep.servo_command.bus_open) {
        rep.servo_command.fail_reason = "px4io-p9-pwm-unavailable";
      } else {
        if (out_peripherals != nullptr) {
          out_peripherals->servo = pwm_servo_singleton(pwm);
        }
        mark_present(rep.servo_command);
      }
    } else if (selection.selects_driver(kServoCanDriver)) {
      auto *can = factory->open_can(CanBus::Fdcan1_Servo);
      rep.servo_command.bus_open =
          can != nullptr &&
          can->init(drivers::xqpower_can::DEFAULT_BITRATE) ==
              hal::HalStatus::OK;
      if (!rep.servo_command.bus_open) {
        rep.servo_command.fail_reason = "fdcan1-xqpower-servo-unavailable";
      } else {
        if (out_peripherals != nullptr) {
          out_peripherals->servo = can_servo_singleton(can);
        }
        mark_present(rep.servo_command);
      }
    } else {
      rep.servo_command.configuration_error = true;
      rep.servo_command.fail_reason = "servo-driver-selection-unrecognized";
    }
  }

  if (rep.fuze_presence.selected) {
    auto *can = factory->open_can(CanBus::Fdcan2_FuzePresence);
    rep.fuze_presence.bus_open = can != nullptr;
    if (!rep.fuze_presence.bus_open) {
      rep.fuze_presence.fail_reason = "fdcan2-fuze-presence-unavailable";
    } else {
      if (out_peripherals != nullptr) {
        out_peripherals->fuze_presence = fuze_presence_singleton(can);
      }
      mark_present(rep.fuze_presence);
    }
  }

  return rep;
}

} // namespace jihad::boards::mpilot_h753
