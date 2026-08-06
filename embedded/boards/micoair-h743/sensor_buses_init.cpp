// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/sensor_buses_init.cpp
// @req SR-HW-MICOAIR-SENSOR-BUS-001
// @req SR-HW-IMU-VOTE-001 (consumer)
//
// MicoAir H743 production sensor-bus bring-up. See
// sensor_buses_init.hpp for the contract and honest scope.

#include "sensor_buses_init.hpp"

#include <cstddef>
#include <cstdint>
#include <cstring>

#include "drivers/actuator/pwm_dshot/pwm_dshot_driver.hpp"
#include "drivers/actuator/xqpower_can/xqpower_can_driver.hpp"
#include "drivers/baro/dps310/dps310_driver.hpp"
#include "drivers/gps/navdata160/navdata160_driver.hpp"
#include "drivers/gps/ubx/ubx_driver.hpp"
#include "drivers/imu/bmi088/bmi088_driver.hpp"
#include "drivers/imu/bmi270/bmi270_driver.hpp"
#include "drivers/mag/ist8310/ist8310_driver.hpp"
#include "drivers/power/bq40z80/bq40z80_driver.hpp"
#include "drivers/power/ina226/ina226_driver.hpp"
#include "drivers/power/ina228/ina228_driver.hpp"
#include "drivers/radio/rfd900x/rfd900x_driver.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_power.hpp"
#include "hal/i_servo.hpp"
#include "hal/i_spi.hpp"
#include "pin_map.hpp"

namespace jihad::boards::micoair_h743 {

// Pinned Bosch BMI270 production config blob. The normal board target links
// the generated translation unit; weak references preserve a fail-loud result
// for deliberately reduced/custom link graphs that omit it.
extern const uint8_t kMicoAirBmi270ConfigBlob[] __attribute__((weak));
extern const std::size_t kMicoAirBmi270ConfigBlobSize __attribute__((weak));

// board_init.cpp late-bind hooks.
void attach_imu_a(jihad::hal::IIMU *drv) noexcept;
void attach_imu_b(jihad::hal::IIMU *drv) noexcept;
bool imu_a_attached() noexcept;
bool imu_b_attached() noexcept;

void attach_baro_primary(jihad::hal::IBaro *drv) noexcept;
void attach_mag_internal(jihad::hal::IMag *drv) noexcept;
void attach_brownout_power_source(jihad::hal::IPower *p) noexcept;
void attach_primary_gps(jihad::hal::IGPS *drv) noexcept;
void attach_primary_servo(jihad::hal::IServo *drv) noexcept;
void install_uart_telemetry_writer(bool (*writer)(const std::uint8_t *,
                                                  std::size_t, void *) noexcept,
                                   void *user) noexcept;
bool baro_primary_attached() noexcept;
bool mag_internal_attached() noexcept;
bool brownout_is_power_source_attached() noexcept;
jihad::hal::IGPS *primary_gps() noexcept;
jihad::hal::IServo *primary_servo() noexcept;

namespace {

constexpr char kBoardId[] = "board/micoair-h743";
constexpr char kBoardProfile[] = "mcu";

constexpr char kBmi270Driver[] = "driver/drivers_imu_bmi270";
constexpr char kBmi270Endpoint[] = "endpoint/micoair-h743/imu_primary";
constexpr char kBmi088Driver[] = "driver/drivers_imu_bmi088";
constexpr char kBmi088Endpoint[] = "endpoint/micoair-h743/imu_redundant_0";
constexpr char kDps310Driver[] = "driver/drivers_baro_dps310";
constexpr char kDps310Endpoint[] = "endpoint/micoair-h743/baro";
constexpr char kIst8310Driver[] = "driver/drivers_mag_ist8310";
constexpr char kIst8310Endpoint[] = "endpoint/micoair-h743/mag";
constexpr char kUbxDriver[] = "driver/drivers_gps_ublox";
constexpr char kNavDataDriver[] = "driver/drivers_gps_navdata160";
constexpr char kGpsEndpoint[] = "endpoint/micoair-h743/gps";
constexpr char kIna226Driver[] = "driver/drivers_power_ina226";
constexpr char kIna228Driver[] = "driver/drivers_power_ina228";
constexpr char kIna226Endpoint[] = "endpoint/micoair-h743/power_monitor";
constexpr char kBq40z80Driver[] = "driver/drivers_power_bq40z80";
constexpr char kBmsEndpoint[] = "endpoint/micoair-h743/battery_bms";
constexpr char kServoPwmDriver[] = "driver/drivers_servo_pwm_dshot";
constexpr char kServoPwmEndpoint[] = "endpoint/micoair-h743/servo";
constexpr char kServoCanDriver[] = "driver/drivers_servo_xqpower_can";
constexpr char kServoCanEndpoint[] = "endpoint/micoair-h743/servo_can";
constexpr char kTelemetryDriver[] = "driver/drivers_uart_telemetry";
constexpr char kTelemetryEndpoint[] = "endpoint/micoair-h743/telemetry";
constexpr const char *kBmi270Pins[] = {"CS=PA15"};
constexpr const char *kBmi088Pins[] = {
    "SPI2_BMI088_ACCEL_CS, SPI2_BMI088_GYRO_CS",
};
constexpr const char *kDps310Pins[] = {"0x76"};
constexpr const char *kIst8310Pins[] = {"0x0E"};
constexpr const char *kIna226Pins[] = {"external digital power connector"};
constexpr const char *kUartPins[] = {"board UART connector"};
constexpr const char *kBmsPins[] = {"external smart pack"};
constexpr const char *kPwmPins[] = {"10 outputs"};
constexpr const char *kCanPins[] = {"500 kbps external CAN connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kBmi270Assignment{
        kBmi270Driver, kBmi270Endpoint,   "spi", "SPI2", nullptr,
        nullptr,       {kBmi270Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kBmi088Assignment{
        kBmi088Driver, kBmi088Endpoint,   "spi", "SPI2", nullptr,
        nullptr,       {kBmi088Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kDps310Assignment{
        kDps310Driver, kDps310Endpoint,   "i2c", "I2C2", "0x76",
        nullptr,       {kDps310Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIst8310Assignment{
        kIst8310Driver, kIst8310Endpoint,   "i2c", "I2C2", "0x0e",
        nullptr,        {kIst8310Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kUbxGpsAssignment{
        kUbxDriver, kGpsEndpoint,   "uart",          "USART3",
        nullptr,    "protocol/ubx", {kUartPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kNavDataGpsAssignment{
        kNavDataDriver, kGpsEndpoint,          "uart",          "USART3",
        nullptr,        "protocol/navdata160", {kUartPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIna226Assignment{
        kIna226Driver, kIna226Endpoint,   "i2c", "I2C1", "0x41",
        nullptr,       {kIna226Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIna228Assignment{
        kIna228Driver, kIna226Endpoint,   "i2c", "I2C1", "0x40",
        nullptr,       {kIna226Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec kBmsAssignment{
    kBq40z80Driver, kBmsEndpoint, "smbus",        "battery SMBus",
    "0x0b",         nullptr,      {kBmsPins, 1U},
};
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kServoPwmAssignment{
        kServoPwmDriver, kServoPwmEndpoint, "pwm",          "FMU main/aux",
        nullptr,         "protocol/dshot",  {kPwmPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kServoCanAssignment{
        kServoCanDriver, kServoCanEndpoint,          "can",          "FDCAN1",
        nullptr,         "protocol/xqpower-canopen", {kCanPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kTelemetryAssignment{
        kTelemetryDriver, kTelemetryEndpoint,
        "uart",           "USART1",
        nullptr,          "protocol/rfd900x-transparent-uart",
        {kUartPins, 1U},
    };
constexpr const jihad::firmware::HardwareConfigurationAssignmentSpec
    *kSupportedAssignments[] = {
        &kBmi270Assignment,   &kBmi088Assignment,   &kDps310Assignment,
        &kIst8310Assignment,  &kUbxGpsAssignment,   &kNavDataGpsAssignment,
        &kIna226Assignment,   &kIna228Assignment,   &kBmsAssignment,
        &kServoPwmAssignment, &kServoCanAssignment, &kTelemetryAssignment,
};

class HostStubFactory final : public SensorBusFactory {
public:
  jihad::hal::ISpi *open_spi(SpiBus /*bus*/) noexcept override {
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(I2cBus /*bus*/) noexcept override {
    return nullptr;
  }
};

HostStubFactory &host_stub_factory() noexcept {
  static HostStubFactory f;
  return f;
}

class RebindableI2c final : public jihad::hal::II2c {
public:
  void bind(jihad::hal::II2c *target) noexcept { target_ = target; }
  jihad::hal::HalStatus open(const char *device, std::uint32_t hz) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->open(device, hz);
  }
  jihad::hal::HalStatus close() override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->close();
  }
  jihad::hal::HalStatus set_slave(std::uint8_t address) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->set_slave(address);
  }
  jihad::hal::HalStatus read_register(std::uint8_t reg, std::uint8_t *data,
                                      std::size_t size) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->read_register(reg, data, size);
  }
  jihad::hal::HalStatus write_register(std::uint8_t reg,
                                       const std::uint8_t *data,
                                       std::size_t size) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->write_register(reg, data, size);
  }
  jihad::hal::HalStatus write_raw(const std::uint8_t *data,
                                  std::size_t size) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->write_raw(data, size);
  }
  jihad::hal::HalStatus read_raw(std::uint8_t *data,
                                 std::size_t size) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->read_raw(data, size);
  }
  bool is_open() const override {
    return target_ != nullptr && target_->is_open();
  }
  const char *name() const override {
    return target_ == nullptr ? "micoair-unbound-i2c" : target_->name();
  }

private:
  jihad::hal::II2c *target_{nullptr};
};

class RebindableSerial final : public jihad::hal::ISerial {
public:
  void bind(jihad::hal::ISerial *target) noexcept { target_ = target; }
  jihad::hal::HalStatus open(const char *port,
                             const jihad::hal::SerialConfig &config) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->open(port, config);
  }
  jihad::hal::HalStatus close() override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->close();
  }
  jihad::hal::HalStatus write(const std::uint8_t *data, std::size_t size,
                              std::size_t *written) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->write(data, size, written);
  }
  jihad::hal::HalStatus read(std::uint8_t *data, std::size_t size,
                             std::size_t *read_size) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->read(data, size, read_size);
  }
  std::size_t bytes_available() override {
    return target_ == nullptr ? 0U : target_->bytes_available();
  }
  bool is_open() const override {
    return target_ != nullptr && target_->is_open();
  }
  const char *name() const override {
    return target_ == nullptr ? "micoair-unbound-uart" : target_->name();
  }

private:
  jihad::hal::ISerial *target_{nullptr};
};

class RebindableCan final : public jihad::hal::ICanBus {
public:
  void bind(jihad::hal::ICanBus *target) noexcept { target_ = target; }
  jihad::hal::HalStatus init(std::uint32_t bitrate) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->init(bitrate);
  }
  jihad::hal::HalStatus send_frame(const jihad::hal::CanFrame &frame) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->send_frame(frame);
  }
  jihad::hal::HalStatus recv_frame(jihad::hal::CanFrame *frame) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->recv_frame(frame);
  }
  jihad::hal::HalStatus set_filter(std::uint32_t filter, std::uint32_t mask,
                                   bool extended) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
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
    return target_ == nullptr ? "micoair-unbound-can" : target_->name();
  }

private:
  jihad::hal::ICanBus *target_{nullptr};
};

class RebindablePwm final : public jihad::hal::IPwmOut {
public:
  void bind(jihad::hal::IPwmOut *target) noexcept { target_ = target; }
  jihad::hal::HalStatus init() override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->init();
  }
  jihad::hal::HalStatus
  configure_channel(std::uint8_t channel,
                    jihad::hal::PwmProtocol protocol) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->configure_channel(channel, protocol);
  }
  jihad::hal::HalStatus write_pulse_us(std::uint8_t channel,
                                       std::uint16_t pulse) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->write_pulse_us(channel, pulse);
  }
  jihad::hal::HalStatus write_dshot(std::uint8_t channel, std::uint16_t value,
                                    bool telemetry) override {
    return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : target_->write_dshot(channel, value, telemetry);
  }
  std::uint8_t num_channels() const override {
    return target_ == nullptr ? 0U : target_->num_channels();
  }
  const char *name() const override {
    return target_ == nullptr ? "micoair-unbound-pwm" : target_->name();
  }

private:
  jihad::hal::IPwmOut *target_{nullptr};
};

SensorBusFactory *g_callback_factory = nullptr;
RebindableI2c g_power_i2c;
RebindableI2c g_bms_i2c;
RebindableSerial g_gps_uart;
RebindableSerial g_telemetry_uart;
RebindableCan g_servo_can;
RebindablePwm g_servo_pwm;

void delay_bridge(std::uint32_t microseconds) noexcept {
  if (g_callback_factory != nullptr)
    g_callback_factory->delay_us(microseconds);
}
void ubx_delay_bridge(std::uint32_t microseconds, void *user) {
  auto *factory = static_cast<SensorBusFactory *>(user);
  if (factory != nullptr)
    factory->delay_us(microseconds);
}
std::uint64_t timestamp_bridge(void *user) noexcept {
  auto *factory = static_cast<SensorBusFactory *>(user);
  return factory == nullptr ? 0U : factory->timestamp_us();
}
std::uint64_t clock_bridge() noexcept {
  return g_callback_factory == nullptr ? 0U
                                       : g_callback_factory->timestamp_us();
}

const uint8_t *bmi270_config_blob(std::size_t &size) noexcept {
  const auto *size_ptr = &kMicoAirBmi270ConfigBlobSize;
  const auto *blob_ptr = kMicoAirBmi270ConfigBlob;
  if (size_ptr == nullptr || blob_ptr == nullptr || *size_ptr == 0u) {
    size = 0u;
    return nullptr;
  }
  size = *size_ptr;
  return blob_ptr;
}

jihad::drivers::bmi270::Bmi270Driver *
bmi270_singleton(jihad::hal::ISpi *spi) noexcept {
  static jihad::drivers::bmi270::Bmi270Config cfg{};
  cfg.spi = spi;
  cfg.config_blob = bmi270_config_blob(cfg.config_blob_size);
  cfg.delay_us = &delay_bridge;
  static jihad::drivers::bmi270::Bmi270Driver drv{cfg};
  return &drv;
}

jihad::drivers::bmi088::Bmi088Driver *
bmi088_singleton(jihad::hal::ISpi *accel_spi,
                 jihad::hal::ISpi *gyro_spi) noexcept {
  static jihad::drivers::bmi088::Bmi088Config cfg{};
  cfg.accel_spi = accel_spi;
  cfg.gyro_spi = gyro_spi;
  static jihad::drivers::bmi088::Bmi088Driver drv{cfg};
  return &drv;
}

jihad::drivers::dps310::Dps310Driver *
dps310_singleton(jihad::hal::II2c *i2c) noexcept {
  static jihad::drivers::dps310::Dps310Config cfg{};
  cfg.i2c = i2c;
  cfg.slave_addr = I2C2_DPS310_ADDR;
  static jihad::drivers::dps310::Dps310Driver drv{cfg};
  return &drv;
}

jihad::drivers::ist8310::Ist8310Driver *
ist8310_singleton(jihad::hal::II2c *i2c) noexcept {
  static jihad::drivers::ist8310::Ist8310Config cfg{};
  cfg.i2c = i2c;
  cfg.slave_addr = I2C2_IST8310_ADDR;
  static jihad::drivers::ist8310::Ist8310Driver drv{cfg};
  return &drv;
}

jihad::drivers::ina226::Ina226Driver *
ina226_singleton(jihad::hal::II2c *i2c) noexcept {
  g_power_i2c.bind(i2c);
  static jihad::drivers::ina226::Ina226Config cfg{};
  cfg.i2c_address = 0x41U;
  cfg.rail_name = "micoair-external-power1";
  cfg.clock_us = &clock_bridge;
  cfg.delay_us = &delay_bridge;
  static jihad::drivers::ina226::Ina226Driver drv{&g_power_i2c, cfg};
  return &drv;
}

jihad::drivers::ina228::Ina228Driver *
ina228_singleton(jihad::hal::II2c *i2c) noexcept {
  g_power_i2c.bind(i2c);
  static jihad::drivers::ina228::Ina228Config cfg{};
  cfg.i2c_address = 0x40U;
  cfg.rail_name = "micoair-external-power1";
  cfg.clock_us = &clock_bridge;
  cfg.delay_us = &delay_bridge;
  static jihad::drivers::ina228::Ina228Driver drv{&g_power_i2c, cfg};
  return &drv;
}

jihad::drivers::bq40z80::Bq40z80Driver *
bq40z80_singleton(jihad::hal::II2c *i2c) noexcept {
  g_bms_i2c.bind(i2c);
  static jihad::drivers::bq40z80::Bq40z80Config cfg{};
  cfg.i2c_address = 0x0BU;
  cfg.pack_name = "micoair-external-smart-pack";
  cfg.clock_us = &clock_bridge;
  static jihad::drivers::bq40z80::Bq40z80Driver drv{&g_bms_i2c, cfg};
  return &drv;
}

jihad::drivers::ubx::UbxGpsDriver *
ubx_singleton(jihad::hal::ISerial *serial, SensorBusFactory *factory) noexcept {
  g_gps_uart.bind(serial);
  static jihad::drivers::ubx::UbxGpsConfig cfg{};
  cfg.serial = &g_gps_uart;
  cfg.port = "USART3:UBX";
  cfg.delay_us = &ubx_delay_bridge;
  cfg.delay_user = factory;
  cfg.measurement_rate_hz = 10U;
  static jihad::drivers::ubx::UbxGpsDriver drv{cfg};
  return &drv;
}

jihad::drivers::navdata160::NavData160GpsDriver *
navdata_singleton(jihad::hal::ISerial *serial,
                  SensorBusFactory *factory) noexcept {
  g_gps_uart.bind(serial);
  static jihad::drivers::navdata160::NavData160Config cfg{};
  cfg.serial = &g_gps_uart;
  cfg.port = "USART3:NAVDATA160";
  cfg.timestamp_us = &timestamp_bridge;
  cfg.timestamp_user = factory;
  cfg.nominal_rate_hz = 5.0;
  static jihad::drivers::navdata160::NavData160GpsDriver drv{cfg};
  return &drv;
}

jihad::drivers::pwm_dshot::PwmDshotDriver *
pwm_servo_singleton(jihad::hal::IPwmOut *pwm) noexcept {
  g_servo_pwm.bind(pwm);
  static jihad::drivers::pwm_dshot::PwmDshotConfig cfg{};
  cfg.pwm = &g_servo_pwm;
  cfg.protocols = {
      jihad::hal::PwmProtocol::PWM_400HZ,
      jihad::hal::PwmProtocol::PWM_400HZ,
      jihad::hal::PwmProtocol::PWM_400HZ,
      jihad::hal::PwmProtocol::PWM_400HZ,
  };
  cfg.angle_limit_deg = 15.0F;
  static jihad::drivers::pwm_dshot::PwmDshotDriver drv{cfg};
  return &drv;
}

jihad::drivers::xqpower_can::XqpowerCanDriver *
can_servo_singleton(jihad::hal::ICanBus *can) noexcept {
  g_servo_can.bind(can);
  static jihad::drivers::xqpower_can::XqpowerCanConfig cfg{};
  cfg.bus = &g_servo_can;
  cfg.angle_limit_deg = 15.0F;
  cfg.pdo_interval_ms = 10U;
  static jihad::drivers::xqpower_can::XqpowerCanDriver drv{cfg};
  return &drv;
}

bool telemetry_send_bridge(const std::uint8_t *data, std::size_t size,
                           void *user) noexcept {
  auto *driver = static_cast<jihad::drivers::rfd900x::Rfd900xDriver *>(user);
  return driver != nullptr &&
         driver->send(data, size) == jihad::hal::HalStatus::OK;
}

jihad::drivers::rfd900x::Rfd900xDriver *
rfd900x_singleton(jihad::hal::ISerial *serial,
                  SensorBusFactory *factory) noexcept {
  g_telemetry_uart.bind(serial);
  static jihad::drivers::rfd900x::Rfd900xConfig cfg{};
  cfg.serial = &g_telemetry_uart;
  cfg.port_name = "USART1:RFD900X";
  cfg.baud_rate = 115'200U;
  cfg.timestamp = &timestamp_bridge;
  cfg.timestamp_user = factory;
  static jihad::drivers::rfd900x::Rfd900xDriver drv{cfg};
  return &drv;
}

bool open_spi(jihad::hal::ISpi *spi, const char *device,
              jihad::hal::SpiMode mode, uint32_t hz) noexcept {
  if (spi == nullptr) {
    return false;
  }
  return spi->open(device, mode, hz, 8) == jihad::hal::HalStatus::OK;
}

bool open_i2c(jihad::hal::II2c *i2c, const char *device, uint32_t hz) noexcept {
  if (i2c == nullptr) {
    return false;
  }
  return i2c->is_open() || i2c->open(device, hz) == jihad::hal::HalStatus::OK;
}

void mark_already_attached(SensorSlotStatus &slot) noexcept {
  slot.driver_init_ok = true;
  slot.attached = true;
  slot.fail_reason = "already-attached";
}

void mark_init_result(SensorSlotStatus &slot, jihad::hal::HalStatus status,
                      const char *failure) noexcept {
  slot.driver_init_ok = status == jihad::hal::HalStatus::OK;
  slot.attached = slot.driver_init_ok;
  slot.fail_reason = slot.driver_init_ok ? "driver-attached" : failure;
}

void select_slot(
    SensorSlotStatus &slot,
    const jihad::firmware::HardwareConfigurationSelection &selection,
    const jihad::firmware::HardwareConfigurationAssignmentSpec &spec) noexcept {
  const auto match = selection.match_assignment(spec);
  slot.selected =
      match == jihad::firmware::HardwareConfigurationAssignmentMatch::Matched;
  slot.configuration_error =
      match == jihad::firmware::HardwareConfigurationAssignmentMatch::
                   TupleMismatch ||
      match == jihad::firmware::HardwareConfigurationAssignmentMatch::
                   InvalidConfiguration;
  if (slot.selected && selection.is_authored() &&
      !selection.copy_component_instance_id(
          spec.board_endpoint_id, slot.component_instance_id,
          sizeof(slot.component_instance_id))) {
    slot.selected = false;
    slot.configuration_error = true;
  }
  if (!slot.selected) {
    slot.fail_reason =
        match == jihad::firmware::HardwareConfigurationAssignmentMatch::
                     InvalidConfiguration
            ? "hardware-configuration-invalid"
            : (slot.configuration_error ? "hardware-assignment-mismatch"
                                        : "not-selected");
  }
}

void select_required_onboard_slot(
    SensorSlotStatus &slot,
    const jihad::firmware::HardwareConfigurationSelection &selection,
    const jihad::firmware::HardwareConfigurationAssignmentSpec &spec) noexcept {
  select_slot(slot, selection, spec);
  if (selection.is_authored() && !slot.selected) {
    slot.configuration_error = true;
    if (slot.fail_reason == nullptr ||
        std::strcmp(slot.fail_reason, "not-selected") == 0) {
      slot.fail_reason = "onboard-assignment-required";
    }
  }
}

void select_alternative_slot(
    SensorSlotStatus &slot,
    const jihad::firmware::HardwareConfigurationSelection &selection,
    const jihad::firmware::HardwareConfigurationAssignmentSpec &first,
    const jihad::firmware::HardwareConfigurationAssignmentSpec
        &second) noexcept {
  SensorSlotStatus first_slot{};
  SensorSlotStatus second_slot{};
  select_slot(first_slot, selection, first);
  select_slot(second_slot, selection, second);
  if (first_slot.selected && second_slot.selected) {
    slot = first_slot;
    slot.selected = false;
    slot.configuration_error = true;
    slot.fail_reason = "multiple-drivers-selected-for-endpoint";
  } else if (first_slot.selected) {
    slot = first_slot;
  } else if (second_slot.selected) {
    slot = second_slot;
  } else {
    slot = first_slot.configuration_error ? first_slot : second_slot;
  }
}

} // namespace

SensorBusInitReport
sensor_buses_init_impl(SensorBusFactory *factory,
                       const jihad::firmware::HardwareConfigurationManifestView
                           *configuration_override) noexcept {
  if (factory == nullptr) {
    factory = &host_stub_factory();
  }
  g_callback_factory = factory;

  SensorBusInitReport rep{};
  const auto selection =
      configuration_override != nullptr
          ? jihad::firmware::resolve_hardware_configuration(
                *configuration_override, kBoardId, kBoardProfile)
          : jihad::firmware::active_hardware_configuration_selection(
                kBoardId, kBoardProfile);
  rep.configuration = selection.validation();
  rep.all_assignments_consumed =
      selection.all_authored_assignments_consumed(kSupportedAssignments, 12U);
  select_required_onboard_slot(rep.imu_primary, selection, kBmi270Assignment);
  select_required_onboard_slot(rep.imu_redundant, selection, kBmi088Assignment);
  select_required_onboard_slot(rep.baro_primary, selection, kDps310Assignment);
  select_required_onboard_slot(rep.mag_internal, selection, kIst8310Assignment);
  select_alternative_slot(rep.gps, selection, kUbxGpsAssignment,
                          kNavDataGpsAssignment);
  select_alternative_slot(rep.power_monitor, selection, kIna226Assignment,
                          kIna228Assignment);
  select_slot(rep.battery_bms, selection, kBmsAssignment);
  select_slot(rep.servo_pwm, selection, kServoPwmAssignment);
  select_slot(rep.servo_can, selection, kServoCanAssignment);
  select_slot(rep.telemetry, selection, kTelemetryAssignment);

  // A flight manifest is execution authority, not a bounded probe list.
  // Reject missing soldered silicon, tuple mismatches, extra assignments and
  // mutually exclusive PWM/CAN servo paths before touching any peripheral.
  if (rep.has_configuration_error()) {
    return rep;
  }

  // IMU A: BMI270 on SPI2, CS PA15.
  if (rep.imu_primary.selected) {
    auto *spi = factory->open_spi(SpiBus::Spi2_Bmi270);
    rep.imu_primary.bus_open =
        open_spi(spi, "SPI2:BMI270", jihad::hal::SpiMode::MODE_0, 10'000'000u);
    if (!rep.imu_primary.bus_open) {
      rep.imu_primary.fail_reason = "spi2-bmi270-unavailable";
    } else if (imu_a_attached()) {
      mark_already_attached(rep.imu_primary);
    } else {
      std::size_t blob_size = 0u;
      if (bmi270_config_blob(blob_size) == nullptr || blob_size == 0u) {
        rep.imu_primary.fail_reason = "bmi270-config-blob-missing";
      } else {
        auto *drv = bmi270_singleton(spi);
        const auto st = drv->init();
        if (st == jihad::hal::HalStatus::OK) {
          attach_imu_a(drv);
          rep.imu_primary.driver_init_ok = true;
          rep.imu_primary.attached = true;
        } else {
          rep.imu_primary.fail_reason = "bmi270-init-failed";
        }
      }
    }
  }

  // IMU B: BMI088 on SPI2, gyro CS PD5 + accel CS PD4.
  if (rep.imu_redundant.selected) {
    auto *gyro_spi = factory->open_spi(SpiBus::Spi2_Bmi088Gyro);
    auto *accel_spi = factory->open_spi(SpiBus::Spi2_Bmi088Accel);
    const bool gyro_open = open_spi(gyro_spi, "SPI2:BMI088_GYRO",
                                    jihad::hal::SpiMode::MODE_3, 10'000'000u);
    const bool accel_open = open_spi(accel_spi, "SPI2:BMI088_ACCEL",
                                     jihad::hal::SpiMode::MODE_3, 10'000'000u);
    rep.imu_redundant.bus_open = gyro_open && accel_open;
    if (!rep.imu_redundant.bus_open) {
      rep.imu_redundant.fail_reason = "spi2-bmi088-unavailable";
    } else if (imu_b_attached()) {
      mark_already_attached(rep.imu_redundant);
    } else {
      auto *drv = bmi088_singleton(accel_spi, gyro_spi);
      const auto st = drv->init();
      if (st == jihad::hal::HalStatus::OK) {
        attach_imu_b(drv);
        rep.imu_redundant.driver_init_ok = true;
        rep.imu_redundant.attached = true;
      } else {
        rep.imu_redundant.fail_reason = "bmi088-init-failed";
      }
    }
  }

  // Baro: DPS310 on internal I2C2.
  if (rep.baro_primary.selected) {
    auto *i2c = factory->open_i2c(I2cBus::I2c2_Dps310);
    rep.baro_primary.bus_open = open_i2c(i2c, "I2C2:DPS310", 400'000u);
    if (!rep.baro_primary.bus_open) {
      rep.baro_primary.fail_reason = "i2c2-dps310-unavailable";
    } else if (baro_primary_attached()) {
      mark_already_attached(rep.baro_primary);
    } else {
      auto *drv = dps310_singleton(i2c);
      const auto st = drv->init();
      if (st == jihad::hal::HalStatus::OK) {
        attach_baro_primary(drv);
        rep.baro_primary.driver_init_ok = true;
        rep.baro_primary.attached = true;
      } else {
        rep.baro_primary.fail_reason = "dps310-init-failed";
      }
    }
  }

  // Mag: IST8310 on internal I2C2.
  if (rep.mag_internal.selected) {
    auto *i2c = factory->open_i2c(I2cBus::I2c2_Ist8310);
    rep.mag_internal.bus_open = open_i2c(i2c, "I2C2:IST8310", 400'000u);
    if (!rep.mag_internal.bus_open) {
      rep.mag_internal.fail_reason = "i2c2-ist8310-unavailable";
    } else if (mag_internal_attached()) {
      mark_already_attached(rep.mag_internal);
    } else {
      auto *drv = ist8310_singleton(i2c);
      const auto st = drv->init();
      if (st == jihad::hal::HalStatus::OK) {
        attach_mag_internal(drv);
        rep.mag_internal.driver_init_ok = true;
        rep.mag_internal.attached = true;
      } else {
        rep.mag_internal.fail_reason = "ist8310-init-failed";
      }
    }
  }

  if (rep.gps.selected) {
    auto *serial = factory->open_uart(UartBus::Usart3_Gps);
    rep.gps.bus_open = serial != nullptr;
    if (serial == nullptr) {
      rep.gps.fail_reason = "usart3-gps-unavailable";
    } else if (primary_gps() != nullptr) {
      mark_already_attached(rep.gps);
    } else {
      jihad::hal::IGPS *driver = nullptr;
      jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_SUPPORTED;
      if (selection.selects_driver(kUbxDriver)) {
        auto *typed = ubx_singleton(serial, factory);
        driver = typed;
        status = typed->init();
      } else {
        auto *typed = navdata_singleton(serial, factory);
        driver = typed;
        status = typed->init();
      }
      if (status == jihad::hal::HalStatus::OK) {
        attach_primary_gps(driver);
      }
      mark_init_result(rep.gps, status, "gps-driver-init-failed");
    }
  }

  jihad::hal::II2c *external_power_i2c = nullptr;
  if (rep.power_monitor.selected) {
    external_power_i2c = factory->open_i2c(I2cBus::I2c1_PowerMonitor);
    rep.power_monitor.bus_open =
        open_i2c(external_power_i2c, "I2C1:EXTERNAL-POWER", 100'000U);
  }
  jihad::hal::II2c *battery_bms_i2c = nullptr;
  if (rep.battery_bms.selected) {
    battery_bms_i2c = factory->open_i2c(I2cBus::I2c1_BatteryBms);
    rep.battery_bms.bus_open =
        open_i2c(battery_bms_i2c, "I2C1:BATTERY-SMBUS", 100'000U);
  }
  if (rep.power_monitor.selected) {
    if (!rep.power_monitor.bus_open) {
      rep.power_monitor.fail_reason = "i2c1-power-monitor-unavailable";
    } else if (brownout_is_power_source_attached()) {
      mark_already_attached(rep.power_monitor);
    } else {
      jihad::hal::IPower *driver = nullptr;
      jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_SUPPORTED;
      if (selection.selects_driver(kIna226Driver)) {
        auto *typed = ina226_singleton(external_power_i2c);
        driver = typed;
        status = typed->init();
      } else {
        auto *typed = ina228_singleton(external_power_i2c);
        driver = typed;
        status = typed->init();
      }
      if (status == jihad::hal::HalStatus::OK) {
        attach_brownout_power_source(driver);
      }
      mark_init_result(rep.power_monitor, status, "power-monitor-init-failed");
    }
  }
  if (rep.battery_bms.selected) {
    if (!rep.battery_bms.bus_open) {
      rep.battery_bms.fail_reason = "smbus-bq40z80-unavailable";
    } else {
      mark_init_result(rep.battery_bms,
                       bq40z80_singleton(battery_bms_i2c)->init(),
                       "bq40z80-init-failed");
    }
  }

  if (rep.servo_pwm.selected) {
    auto *pwm = factory->open_pwm();
    rep.servo_pwm.bus_open = pwm != nullptr;
    if (primary_servo() != nullptr) {
      mark_already_attached(rep.servo_pwm);
    } else {
      const auto status = pwm == nullptr
                              ? jihad::hal::HalStatus::NOT_INITIALIZED
                              : pwm_servo_singleton(pwm)->init();
      if (status == jihad::hal::HalStatus::OK) {
        attach_primary_servo(pwm_servo_singleton(pwm));
      }
      mark_init_result(rep.servo_pwm, status, "pwm-servo-init-failed");
    }
  }

  if (rep.servo_can.selected) {
    auto *can = factory->open_can(CanBus::Fdcan1_Servo);
    rep.servo_can.bus_open = can != nullptr;
    if (primary_servo() != nullptr) {
      mark_already_attached(rep.servo_can);
    } else {
      jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_INITIALIZED;
      if (can != nullptr) {
        status = can->init(jihad::drivers::xqpower_can::DEFAULT_BITRATE);
        if (status == jihad::hal::HalStatus::OK) {
          auto *driver = can_servo_singleton(can);
          status = driver->init();
          if (status == jihad::hal::HalStatus::OK) {
            attach_primary_servo(driver);
          }
        }
      }
      mark_init_result(rep.servo_can, status, "xqpower-can-init-failed");
    }
  }

  if (rep.telemetry.selected) {
    auto *serial = factory->open_uart(UartBus::Usart1_Telemetry);
    rep.telemetry.bus_open = serial != nullptr;
    jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_INITIALIZED;
    if (serial != nullptr) {
      auto *driver = rfd900x_singleton(serial, factory);
      status = driver->init();
      if (status == jihad::hal::HalStatus::OK) {
        install_uart_telemetry_writer(&telemetry_send_bridge, driver);
      }
    }
    mark_init_result(rep.telemetry, status, "rfd900x-init-failed");
  }

  return rep;
}

} // namespace jihad::boards::micoair_h743
