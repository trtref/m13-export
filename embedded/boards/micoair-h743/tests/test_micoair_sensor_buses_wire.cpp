// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/micoair-h743/tests/test_micoair_sensor_buses_wire.cpp
// @req SR-HW-MICOAIR-SENSOR-BUS-001
// @req SR-HW-IMU-VOTE-001 (downstream)
//
// Host-side integration smoke test for MicoAir H743 sensor_buses_init.
// This verifies the board wiring seam: factory -> bus handles -> late
// bind hooks -> boot wrapper policy. Individual driver protocols remain
// covered by their own driver tests.

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>

#include "boards/micoair-h743/sensor_buses_init.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_power.hpp"
#include "hal/i_servo.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_spi.hpp"

namespace mic = jihad::boards::micoair_h743;

namespace jihad::boards::micoair_h743 {
extern void set_sensor_bus_factory(SensorBusFactory *f) noexcept;
extern const SensorBusInitReport &last_sensor_bus_report() noexcept;
extern int sensor_buses_init() noexcept;
extern void attach_imu_a(jihad::hal::IIMU *drv) noexcept;
extern void attach_imu_b(jihad::hal::IIMU *drv) noexcept;
extern void attach_imu_c(jihad::hal::IIMU *drv) noexcept;
extern bool imu_a_attached() noexcept;
extern bool imu_b_attached() noexcept;
extern bool imu_c_attached() noexcept;
extern void attach_baro_primary(jihad::hal::IBaro *drv) noexcept;
extern void attach_mag_internal(jihad::hal::IMag *drv) noexcept;
extern void attach_brownout_power_source(jihad::hal::IPower *p) noexcept;
extern void attach_primary_gps(jihad::hal::IGPS *drv) noexcept;
extern void attach_primary_servo(jihad::hal::IServo *drv) noexcept;
extern void install_uart_telemetry_writer(
    bool (*writer)(const std::uint8_t *, std::size_t, void *) noexcept,
    void *user) noexcept;
extern bool baro_primary_attached() noexcept;
extern bool mag_internal_attached() noexcept;
extern bool brownout_is_power_source_attached() noexcept;
} // namespace jihad::boards::micoair_h743

namespace {

class StubSpi final : public jihad::hal::ISpi {
public:
  jihad::hal::HalStatus open(const char *, jihad::hal::SpiMode, uint32_t,
                             uint8_t) override {
    open_ = true;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus close() override {
    open_ = false;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus transfer(const uint8_t *, uint8_t *rx,
                                 std::size_t len) override {
    if (rx != nullptr) {
      std::memset(rx, 0, len);
    }
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus assert_cs() override {
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus release_cs() override {
    return jihad::hal::HalStatus::OK;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-spi"; }

private:
  bool open_{false};
};

class StubI2c final : public jihad::hal::II2c {
public:
  jihad::hal::HalStatus open(const char *, uint32_t) override {
    open_ = true;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus close() override {
    open_ = false;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus set_slave(uint8_t addr) override {
    slave_ = addr;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus read_register(uint8_t, uint8_t *buf,
                                      std::size_t len) override {
    if (buf != nullptr) {
      std::memset(buf, 0, len);
    }
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus write_register(uint8_t, const uint8_t *,
                                       std::size_t) override {
    return jihad::hal::HalStatus::OK;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-i2c"; }
  uint8_t slave() const noexcept { return slave_; }

private:
  bool open_{false};
  uint8_t slave_{0};
};

class StubImu final : public jihad::hal::IIMU {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::ImuSample read() override { return {}; }
  double nominal_rate_hz() const override { return 1000.0; }
  const char *name() const override { return "stub-imu"; }
};

class StubBaro final : public jihad::hal::IBaro {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::BaroSample read() override { return {}; }
  double nominal_rate_hz() const override { return 32.0; }
  const char *name() const override { return "stub-baro"; }
};

class StubMag final : public jihad::hal::IMag {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::MagSample read() override { return {}; }
  double nominal_rate_hz() const override { return 100.0; }
  const char *name() const override { return "stub-mag"; }
};

class StubPower final : public jihad::hal::IPower {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::PowerSample read() override { return {}; }
  double nominal_rate_hz() const override { return 10.0; }
  const char *name() const override { return "stub-power"; }
};

class StubPwm final : public jihad::hal::IPwmOut {
public:
  jihad::hal::HalStatus init() override {
    ++init_calls;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus configure_channel(std::uint8_t,
                                          jihad::hal::PwmProtocol) override {
    ++configure_calls;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus write_pulse_us(std::uint8_t, std::uint16_t) override {
    ++write_calls;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus write_dshot(std::uint8_t, std::uint16_t,
                                    bool) override {
    ++write_calls;
    return jihad::hal::HalStatus::OK;
  }
  std::uint8_t num_channels() const override { return 10U; }
  const char *name() const override { return "stub-pwm"; }

  std::uint32_t init_calls{0U};
  std::uint32_t configure_calls{0U};
  std::uint32_t write_calls{0U};
};

class StubCan final : public jihad::hal::ICanBus {
public:
  jihad::hal::HalStatus init(std::uint32_t bitrate_bps) override {
    ++init_calls;
    bitrate = bitrate_bps;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus send_frame(const jihad::hal::CanFrame &) override {
    ++tx;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus recv_frame(jihad::hal::CanFrame *) override {
    return jihad::hal::HalStatus::TIMEOUT;
  }
  jihad::hal::HalStatus set_filter(std::uint32_t, std::uint32_t,
                                   bool) override {
    return jihad::hal::HalStatus::OK;
  }
  std::uint32_t rx_count() const override { return 0U; }
  std::uint32_t tx_count() const override { return tx; }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "stub-can"; }

  std::uint32_t init_calls{0U};
  std::uint32_t bitrate{0U};
  std::uint32_t tx{0U};
};

class StubSerial final : public jihad::hal::ISerial {
public:
  jihad::hal::HalStatus open(const char *port,
                             const jihad::hal::SerialConfig &config) override {
    opened_port = port;
    opened_config = config;
    open_ = true;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus close() override {
    open_ = false;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus write(const std::uint8_t *, std::size_t len,
                              std::size_t *written) override {
    if (written != nullptr) {
      *written = len;
    }
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus read(std::uint8_t *, std::size_t,
                             std::size_t *bytes_read) override {
    if (bytes_read != nullptr) {
      *bytes_read = 0U;
    }
    return jihad::hal::HalStatus::OK;
  }
  std::size_t bytes_available() override { return 0U; }
  bool is_open() const override { return open_; }
  const char *name() const override { return "stub-serial"; }

  const char *opened_port{nullptr};
  jihad::hal::SerialConfig opened_config{};

private:
  bool open_{false};
};

class FullFactory final : public mic::SensorBusFactory {
public:
  explicit FullFactory(bool attach_power = true) noexcept {
    mic::attach_imu_a(&imu_a_);
    mic::attach_imu_b(&imu_b_);
    mic::attach_baro_primary(&baro_);
    mic::attach_mag_internal(&mag_);
    if (attach_power) {
      mic::attach_brownout_power_source(&power_);
    }
  }

  jihad::hal::ISpi *open_spi(mic::SpiBus bus) noexcept override {
    switch (bus) {
    case mic::SpiBus::Spi2_Bmi270:
      return &spi_bmi270_;
    case mic::SpiBus::Spi2_Bmi088Gyro:
      return &spi_bmi088_gyro_;
    case mic::SpiBus::Spi2_Bmi088Accel:
      return &spi_bmi088_accel_;
    }
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(mic::I2cBus bus) noexcept override {
    switch (bus) {
    case mic::I2cBus::I2c1_PowerMonitor:
    case mic::I2cBus::I2c1_BatteryBms:
      return &i2c1_;
    case mic::I2cBus::I2c2_Dps310:
    case mic::I2cBus::I2c2_Ist8310:
      return &i2c2_;
    }
    return nullptr;
  }

  jihad::hal::IPwmOut *open_pwm() noexcept override { return &pwm_; }
  jihad::hal::ICanBus *open_can(mic::CanBus) noexcept override { return &can_; }
  jihad::hal::ISerial *open_uart(mic::UartBus bus) noexcept override {
    ++uart_open_calls_;
    opened_uart_bus_ = bus;
    return &serial_;
  }

  std::uint8_t i2c1_slave() const noexcept { return i2c1_.slave(); }
  StubPwm &pwm() noexcept { return pwm_; }
  StubCan &can() noexcept { return can_; }
  StubSerial &serial() noexcept { return serial_; }
  std::uint32_t uart_open_calls() const noexcept { return uart_open_calls_; }
  mic::UartBus opened_uart_bus() const noexcept { return opened_uart_bus_; }

private:
  StubSpi spi_bmi270_;
  StubSpi spi_bmi088_gyro_;
  StubSpi spi_bmi088_accel_;
  StubI2c i2c1_;
  StubI2c i2c2_;
  StubImu imu_a_;
  StubImu imu_b_;
  StubBaro baro_;
  StubMag mag_;
  StubPower power_;
  StubPwm pwm_;
  StubCan can_;
  StubSerial serial_;
  std::uint32_t uart_open_calls_{0U};
  mic::UartBus opened_uart_bus_{mic::UartBus::Usart3_Gps};
};

class NoI2cFactory final : public mic::SensorBusFactory {
public:
  NoI2cFactory() noexcept {
    mic::attach_imu_a(&imu_a_);
    mic::attach_imu_b(&imu_b_);
  }

  jihad::hal::ISpi *open_spi(mic::SpiBus bus) noexcept override {
    switch (bus) {
    case mic::SpiBus::Spi2_Bmi270:
      return &spi_bmi270_;
    case mic::SpiBus::Spi2_Bmi088Gyro:
      return &spi_bmi088_gyro_;
    case mic::SpiBus::Spi2_Bmi088Accel:
      return &spi_bmi088_accel_;
    }
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(mic::I2cBus) noexcept override { return nullptr; }

private:
  StubSpi spi_bmi270_;
  StubSpi spi_bmi088_gyro_;
  StubSpi spi_bmi088_accel_;
  StubImu imu_a_;
  StubImu imu_b_;
};

class OneImuFactory final : public mic::SensorBusFactory {
public:
  OneImuFactory() noexcept { mic::attach_imu_b(&imu_b_); }

  jihad::hal::ISpi *open_spi(mic::SpiBus bus) noexcept override {
    switch (bus) {
    case mic::SpiBus::Spi2_Bmi270:
      return nullptr;
    case mic::SpiBus::Spi2_Bmi088Gyro:
      return &spi_bmi088_gyro_;
    case mic::SpiBus::Spi2_Bmi088Accel:
      return &spi_bmi088_accel_;
    }
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(mic::I2cBus) noexcept override { return nullptr; }

private:
  StubSpi spi_bmi088_gyro_;
  StubSpi spi_bmi088_accel_;
  StubImu imu_b_;
};

class RecordingFactory final : public mic::SensorBusFactory {
public:
  RecordingFactory() noexcept {
    mic::attach_imu_a(&imu_a_);
    mic::attach_imu_b(&imu_b_);
    mic::attach_baro_primary(&baro_);
    mic::attach_mag_internal(&mag_);
    mic::attach_brownout_power_source(&power_);
  }

  jihad::hal::ISpi *open_spi(mic::SpiBus bus) noexcept override {
    switch (bus) {
    case mic::SpiBus::Spi2_Bmi270:
      ++bmi270_open_calls;
      return &spi_bmi270_;
    case mic::SpiBus::Spi2_Bmi088Gyro:
      ++bmi088_gyro_open_calls;
      return &spi_bmi088_gyro_;
    case mic::SpiBus::Spi2_Bmi088Accel:
      ++bmi088_accel_open_calls;
      return &spi_bmi088_accel_;
    }
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(mic::I2cBus bus) noexcept override {
    switch (bus) {
    case mic::I2cBus::I2c1_PowerMonitor:
    case mic::I2cBus::I2c1_BatteryBms:
      ++i2c1_open_calls;
      return &i2c1_;
    case mic::I2cBus::I2c2_Dps310:
    case mic::I2cBus::I2c2_Ist8310:
      ++i2c2_open_calls;
      return &i2c2_;
    }
    return nullptr;
  }

  int bmi270_open_calls{0};
  int bmi088_gyro_open_calls{0};
  int bmi088_accel_open_calls{0};
  int i2c1_open_calls{0};
  int i2c2_open_calls{0};

private:
  StubSpi spi_bmi270_;
  StubSpi spi_bmi088_gyro_;
  StubSpi spi_bmi088_accel_;
  StubI2c i2c1_;
  StubI2c i2c2_;
  StubImu imu_a_;
  StubImu imu_b_;
  StubBaro baro_;
  StubMag mag_;
  StubPower power_;
};

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";
constexpr const char *kOnboardDrivers[] = {
    "driver/drivers_baro_dps310",
    "driver/drivers_imu_bmi088",
    "driver/drivers_imu_bmi270",
    "driver/drivers_mag_ist8310",
};
constexpr const char *kOnboardEndpoints[] = {
    "endpoint/micoair-h743/baro",
    "endpoint/micoair-h743/imu_primary",
    "endpoint/micoair-h743/imu_redundant_0",
    "endpoint/micoair-h743/mag",
};
constexpr const char *kBmi270Pins[] = {"CS=PA15"};
constexpr const char *kBmi088Pins[] = {
    "SPI2_BMI088_ACCEL_CS, SPI2_BMI088_GYRO_CS",
};
constexpr const char *kDps310Pins[] = {"0x76"};
constexpr const char *kIst8310Pins[] = {"0x0E"};
constexpr const char *kPowerPins[] = {"external digital power connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kOnboardAssignments[] = {
        {
            "baro-primary",
            "driver/drivers_baro_dps310",
            "endpoint/micoair-h743/baro",
            "i2c",
            "I2C2",
            "0x76",
            nullptr,
            nullptr,
            nullptr,
            {kDps310Pins, 1U},
        },
        {
            "imu-primary",
            "driver/drivers_imu_bmi270",
            "endpoint/micoair-h743/imu_primary",
            "spi",
            "SPI2",
            nullptr,
            nullptr,
            nullptr,
            nullptr,
            {kBmi270Pins, 1U},
        },
        {
            "imu-redundant",
            "driver/drivers_imu_bmi088",
            "endpoint/micoair-h743/imu_redundant_0",
            "spi",
            "SPI2",
            nullptr,
            nullptr,
            nullptr,
            nullptr,
            {kBmi088Pins, 1U},
        },
        {
            "mag-internal",
            "driver/drivers_mag_ist8310",
            "endpoint/micoair-h743/mag",
            "i2c",
            "I2C2",
            "0x0e",
            nullptr,
            nullptr,
            nullptr,
            {kIst8310Pins, 1U},
        },
};
constexpr const char *kPwmServoDrivers[] = {
    "driver/drivers_baro_dps310",     "driver/drivers_imu_bmi088",
    "driver/drivers_imu_bmi270",      "driver/drivers_mag_ist8310",
    "driver/drivers_servo_pwm_dshot",
};
constexpr const char *kPwmServoProtocols[] = {"protocol/dshot"};
constexpr const char *kPwmServoEndpoints[] = {
    "endpoint/micoair-h743/baro",
    "endpoint/micoair-h743/imu_primary",
    "endpoint/micoair-h743/imu_redundant_0",
    "endpoint/micoair-h743/mag",
    "endpoint/micoair-h743/servo",
};
constexpr const char *kPwmServoPins[] = {"10 outputs"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kPwmServoAssignments[] = {
        kOnboardAssignments[0],
        kOnboardAssignments[1],
        kOnboardAssignments[2],
        kOnboardAssignments[3],
        {
            "fin-actuator-primary",
            "driver/drivers_servo_pwm_dshot",
            "endpoint/micoair-h743/servo",
            "pwm",
            "FMU main/aux",
            nullptr,
            "protocol/dshot",
            nullptr,
            nullptr,
            {kPwmServoPins, 1U},
        },
};
constexpr const char *kCanServoDrivers[] = {
    "driver/drivers_baro_dps310",       "driver/drivers_imu_bmi088",
    "driver/drivers_imu_bmi270",        "driver/drivers_mag_ist8310",
    "driver/drivers_servo_xqpower_can",
};
constexpr const char *kCanServoProtocols[] = {"protocol/xqpower-canopen"};
constexpr const char *kCanServoEndpoints[] = {
    "endpoint/micoair-h743/baro",
    "endpoint/micoair-h743/imu_primary",
    "endpoint/micoair-h743/imu_redundant_0",
    "endpoint/micoair-h743/mag",
    "endpoint/micoair-h743/servo_can",
};
constexpr const char *kCanServoPins[] = {
    "500 kbps external CAN connector",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kCanServoAssignments[] = {
        kOnboardAssignments[0],
        kOnboardAssignments[1],
        kOnboardAssignments[2],
        kOnboardAssignments[3],
        {
            "fin-actuator-primary",
            "driver/drivers_servo_xqpower_can",
            "endpoint/micoair-h743/servo_can",
            "can",
            "FDCAN1",
            nullptr,
            "protocol/xqpower-canopen",
            nullptr,
            nullptr,
            {kCanServoPins, 1U},
        },
};
constexpr const char *kOnboardIna226Drivers[] = {
    "driver/drivers_baro_dps310",  "driver/drivers_imu_bmi088",
    "driver/drivers_imu_bmi270",   "driver/drivers_mag_ist8310",
    "driver/drivers_power_ina226",
};
constexpr const char *kOnboardIna226Endpoints[] = {
    "endpoint/micoair-h743/baro",
    "endpoint/micoair-h743/imu_primary",
    "endpoint/micoair-h743/imu_redundant_0",
    "endpoint/micoair-h743/mag",
    "endpoint/micoair-h743/power_monitor",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kOnboardIna226Assignments[] = {
        kOnboardAssignments[0],
        kOnboardAssignments[1],
        kOnboardAssignments[2],
        kOnboardAssignments[3],
        {
            "power-external",
            "driver/drivers_power_ina226",
            "endpoint/micoair-h743/power_monitor",
            "i2c",
            "I2C1",
            "0x41",
            nullptr,
            nullptr,
            nullptr,
            {kPowerPins, 1U},
        },
};
constexpr const char *kDps310OnlyDrivers[] = {
    "driver/drivers_baro_dps310",
};
constexpr const char *kDps310OnlyEndpoints[] = {
    "endpoint/micoair-h743/baro",
};
constexpr const char *kTelemetryDrivers[] = {
    "driver/drivers_baro_dps310",
    "driver/drivers_imu_bmi088",
    "driver/drivers_imu_bmi270",
    "driver/drivers_mag_ist8310",
    "driver/drivers_uart_telemetry",
};
constexpr const char *kTelemetryProtocols[] = {
    "protocol/rfd900x-transparent-uart",
};
constexpr const char *kTelemetryEndpoints[] = {
    "endpoint/micoair-h743/baro",
    "endpoint/micoair-h743/imu_primary",
    "endpoint/micoair-h743/imu_redundant_0",
    "endpoint/micoair-h743/mag",
    "endpoint/micoair-h743/telemetry",
};
constexpr const char *kTelemetryPins[] = {"board UART connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kTelemetryAssignments[] = {
        kOnboardAssignments[0],
        kOnboardAssignments[1],
        kOnboardAssignments[2],
        kOnboardAssignments[3],
        {
            "telemetry-primary",
            "driver/drivers_uart_telemetry",
            "endpoint/micoair-h743/telemetry",
            "uart",
            "USART1",
            nullptr,
            "protocol/rfd900x-transparent-uart",
            nullptr,
            nullptr,
            {kTelemetryPins, 1U},
        },
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kDps310OnlyAssignments[] = {
        {
            "baro-primary",
            "driver/drivers_baro_dps310",
            "endpoint/micoair-h743/baro",
            "i2c",
            "I2C2",
            "0x76",
            nullptr,
            nullptr,
            nullptr,
            {kDps310Pins, 1U},
        },
};

jihad::firmware::HardwareConfigurationManifestView
dps310_only_manifest(const char *board_profile = "mcu") noexcept {
  return {
      true,
      "micoair-selective-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      board_profile,
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kDps310OnlyDrivers, 1U},
      {nullptr, 0U},
      {kDps310OnlyEndpoints, 1U},
      {kDps310OnlyAssignments, 1U},
  };
}

jihad::firmware::HardwareConfigurationManifestView
onboard_manifest(const char *board_profile = "mcu") noexcept {
  return {
      true,
      "micoair-onboard-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      board_profile,
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kOnboardDrivers, 4U},
      {nullptr, 0U},
      {kOnboardEndpoints, 4U},
      {kOnboardAssignments, 4U},
  };
}

jihad::firmware::HardwareConfigurationManifestView
pwm_servo_manifest() noexcept {
  return {
      true,
      "micoair-pwm-servo-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kPwmServoDrivers, 5U},
      {kPwmServoProtocols, 1U},
      {kPwmServoEndpoints, 5U},
      {kPwmServoAssignments, 5U},
  };
}

jihad::firmware::HardwareConfigurationManifestView
can_servo_manifest() noexcept {
  return {
      true,
      "micoair-can-servo-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kCanServoDrivers, 5U},
      {kCanServoProtocols, 1U},
      {kCanServoEndpoints, 5U},
      {kCanServoAssignments, 5U},
  };
}

jihad::firmware::HardwareConfigurationManifestView
onboard_ina226_manifest() noexcept {
  return {
      true,
      "micoair-ina226-address-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kOnboardIna226Drivers, 5U},
      {nullptr, 0U},
      {kOnboardIna226Endpoints, 5U},
      {kOnboardIna226Assignments, 5U},
  };
}

jihad::firmware::HardwareConfigurationManifestView telemetry_manifest() noexcept {
  return {
      true,
      "micoair-telemetry-test",
      1U,
      kDigest,
      kDigest,
      kDigest,
      "board/micoair-h743",
      "mcu",
      kManifestJson,
      sizeof(kManifestJson) - 1U,
      {nullptr, 0U},
      {kTelemetryDrivers, 5U},
      {kTelemetryProtocols, 1U},
      {kTelemetryEndpoints, 5U},
      {kTelemetryAssignments, 5U},
  };
}

void reset_attach_state() {
  mic::attach_imu_a(nullptr);
  mic::attach_imu_b(nullptr);
  mic::attach_imu_c(nullptr);
  mic::attach_baro_primary(nullptr);
  mic::attach_mag_internal(nullptr);
  mic::attach_brownout_power_source(nullptr);
  mic::attach_primary_gps(nullptr);
  mic::attach_primary_servo(nullptr);
  mic::install_uart_telemetry_writer(nullptr, nullptr);
  mic::set_sensor_bus_factory(nullptr);
}

class MicoAirSensorBusesWire : public ::testing::Test {
protected:
  void SetUp() override { reset_attach_state(); }
  void TearDown() override { reset_attach_state(); }
};

} // namespace

TEST_F(MicoAirSensorBusesWire, NullFactoryReportsAllBusesUnavailable) {
  const auto rep = mic::sensor_buses_init_impl(nullptr);
  EXPECT_FALSE(rep.imu_primary.bus_open);
  EXPECT_FALSE(rep.imu_redundant.bus_open);
  EXPECT_FALSE(rep.baro_primary.bus_open);
  EXPECT_FALSE(rep.mag_internal.bus_open);
  EXPECT_FALSE(rep.power_monitor.bus_open);
  EXPECT_EQ(rep.alive_imu_count(), 0);
  EXPECT_TRUE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire, NullFactoryFailReasonsAreInformative) {
  const auto rep = mic::sensor_buses_init_impl(nullptr);
  EXPECT_STREQ(rep.imu_primary.fail_reason, "spi2-bmi270-unavailable");
  EXPECT_STREQ(rep.imu_redundant.fail_reason, "spi2-bmi088-unavailable");
  EXPECT_STREQ(rep.baro_primary.fail_reason, "i2c2-dps310-unavailable");
  EXPECT_STREQ(rep.mag_internal.fail_reason, "i2c2-ist8310-unavailable");
  EXPECT_STREQ(rep.power_monitor.fail_reason, "i2c1-power-monitor-unavailable");
}

TEST_F(MicoAirSensorBusesWire,
       AuthoredOnboardManifestAttachesFixedSensorsOnly) {
  FullFactory factory;
  const auto manifest = onboard_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);
  EXPECT_EQ(rep.alive_imu_count(), 2);
  EXPECT_EQ(rep.attached_sensor_count(), 4);
  EXPECT_TRUE(rep.imu_primary.attached);
  EXPECT_TRUE(rep.imu_redundant.attached);
  EXPECT_TRUE(rep.baro_primary.attached);
  EXPECT_TRUE(rep.mag_internal.attached);
  EXPECT_FALSE(rep.power_monitor.selected);
  EXPECT_FALSE(rep.power_monitor.attached);
  EXPECT_FALSE(rep.is_critical());
  EXPECT_FALSE(rep.is_degraded());
}

TEST_F(MicoAirSensorBusesWire, FullFactoryLateBindHooksAreLive) {
  FullFactory factory;
  const auto manifest = onboard_manifest();
  (void)mic::sensor_buses_init_impl(&factory, &manifest);
  EXPECT_TRUE(mic::imu_a_attached());
  EXPECT_TRUE(mic::imu_b_attached());
  EXPECT_FALSE(mic::imu_c_attached());
  EXPECT_TRUE(mic::baro_primary_attached());
  EXPECT_TRUE(mic::mag_internal_attached());
  EXPECT_TRUE(mic::brownout_is_power_source_attached());
}

TEST_F(MicoAirSensorBusesWire,
       AuthoredPwmServoManifestInitialisesAndAttachesRuntimeDriver) {
  FullFactory factory;
  const auto manifest = pwm_servo_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_TRUE(rep.servo_pwm.selected);
  EXPECT_TRUE(rep.servo_pwm.bus_open);
  EXPECT_TRUE(rep.servo_pwm.driver_init_ok);
  EXPECT_TRUE(rep.servo_pwm.attached);
  EXPECT_FALSE(rep.servo_can.selected);
  EXPECT_GT(factory.pwm().init_calls, 0U);
  EXPECT_EQ(factory.pwm().configure_calls, 4U);
  EXPECT_EQ(factory.pwm().write_calls, 4U);
  EXPECT_FALSE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire,
       AuthoredCanServoManifestInitialisesAndAttachesRuntimeDriver) {
  FullFactory factory;
  const auto manifest = can_servo_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_FALSE(rep.servo_pwm.selected);
  EXPECT_TRUE(rep.servo_can.selected);
  EXPECT_TRUE(rep.servo_can.bus_open);
  EXPECT_TRUE(rep.servo_can.driver_init_ok);
  EXPECT_TRUE(rep.servo_can.attached);
  EXPECT_EQ(factory.can().init_calls, 1U);
  EXPECT_EQ(factory.can().bitrate, 500000U);
  EXPECT_GT(factory.can().tx, 0U);
  EXPECT_FALSE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire, Ina226InstallationUsesItsAuthored0x41Address) {
  FullFactory factory{false};
  const auto manifest = onboard_ina226_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_TRUE(rep.power_monitor.selected);
  EXPECT_TRUE(rep.power_monitor.bus_open);
  EXPECT_EQ(factory.i2c1_slave(), 0x41U);
}

TEST_F(MicoAirSensorBusesWire,
       TelemetryInstallationUsesThe115200TransparentUartContract) {
  FullFactory factory;
  const auto manifest = telemetry_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_TRUE(rep.telemetry.selected);
  EXPECT_TRUE(rep.telemetry.bus_open);
  EXPECT_TRUE(rep.telemetry.driver_init_ok);
  EXPECT_TRUE(rep.telemetry.attached);
  EXPECT_EQ(factory.uart_open_calls(), 1U);
  EXPECT_EQ(factory.opened_uart_bus(), mic::UartBus::Usart1_Telemetry);
  EXPECT_STREQ(factory.serial().opened_port, "USART1:RFD900X");
  EXPECT_EQ(factory.serial().opened_config.baud_rate, 115'200U);
  EXPECT_EQ(factory.serial().opened_config.data_bits, 8U);
  EXPECT_EQ(factory.serial().opened_config.parity, jihad::hal::Parity::NONE);
  EXPECT_EQ(factory.serial().opened_config.stop_bits,
            jihad::hal::StopBits::ONE);
  EXPECT_FALSE(factory.serial().opened_config.hw_flow_control);
}

TEST_F(MicoAirSensorBusesWire, MissingRequiredInternalI2cIsCritical) {
  NoI2cFactory factory;
  const auto manifest = onboard_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);
  EXPECT_EQ(rep.alive_imu_count(), 2);
  EXPECT_TRUE(rep.is_critical());
  EXPECT_FALSE(rep.is_degraded());
  EXPECT_FALSE(rep.baro_primary.attached);
  EXPECT_FALSE(rep.mag_internal.attached);
  EXPECT_FALSE(rep.power_monitor.selected);
}

TEST_F(MicoAirSensorBusesWire, OneImuFactoryIsCritical) {
  OneImuFactory factory;
  const auto manifest = onboard_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);
  EXPECT_EQ(rep.alive_imu_count(), 1);
  EXPECT_TRUE(rep.imu_redundant.attached);
  EXPECT_FALSE(rep.imu_primary.attached);
  EXPECT_TRUE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire, BoardWrapperNullFactoryReturnsZeroForHostBoot) {
  mic::set_sensor_bus_factory(nullptr);
  EXPECT_EQ(mic::sensor_buses_init(), 0);
}

TEST_F(MicoAirSensorBusesWire, BoardWrapperFullFactoryReturnsZero) {
  FullFactory factory;
  mic::set_sensor_bus_factory(&factory);
  EXPECT_EQ(mic::sensor_buses_init(), 0);
}

TEST_F(MicoAirSensorBusesWire, HostLegacyWrapperDoesNotTouchFlightPolicy) {
  OneImuFactory factory;
  mic::set_sensor_bus_factory(&factory);
  EXPECT_EQ(mic::sensor_buses_init(), 0);
  EXPECT_TRUE(mic::last_sensor_bus_report().is_critical());
}

TEST_F(MicoAirSensorBusesWire, BoardWrapperExposesLastReport) {
  FullFactory factory;
  mic::set_sensor_bus_factory(&factory);
  (void)mic::sensor_buses_init();
  const auto &rep = mic::last_sensor_bus_report();
  EXPECT_EQ(rep.attached_sensor_count(), 6);
  EXPECT_TRUE(rep.servo_pwm.attached);
}

TEST_F(MicoAirSensorBusesWire, IdempotentSecondCallReportsAlreadyAttached) {
  FullFactory factory;
  const auto manifest = onboard_manifest();
  (void)mic::sensor_buses_init_impl(&factory, &manifest);
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);
  EXPECT_STREQ(rep.imu_primary.fail_reason, "already-attached");
  EXPECT_STREQ(rep.imu_redundant.fail_reason, "already-attached");
  EXPECT_STREQ(rep.baro_primary.fail_reason, "already-attached");
  EXPECT_STREQ(rep.mag_internal.fail_reason, "already-attached");
  EXPECT_STREQ(rep.power_monitor.fail_reason, "not-selected");
}

TEST_F(MicoAirSensorBusesWire, AuthoredManifestCannotOmitSolderedDevices) {
  RecordingFactory factory;
  const auto manifest = dps310_only_manifest();
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_FALSE(rep.imu_primary.selected);
  EXPECT_FALSE(rep.imu_redundant.selected);
  EXPECT_TRUE(rep.baro_primary.selected);
  EXPECT_FALSE(rep.mag_internal.selected);
  EXPECT_FALSE(rep.power_monitor.selected);
  EXPECT_STREQ(rep.baro_primary.component_instance_id, "baro-primary");
  EXPECT_EQ(factory.bmi270_open_calls, 0);
  EXPECT_EQ(factory.bmi088_gyro_open_calls, 0);
  EXPECT_EQ(factory.bmi088_accel_open_calls, 0);
  EXPECT_EQ(factory.i2c1_open_calls, 0);
  EXPECT_EQ(factory.i2c2_open_calls, 0);
  EXPECT_FALSE(rep.baro_primary.attached);
  EXPECT_TRUE(rep.imu_primary.configuration_error);
  EXPECT_TRUE(rep.imu_redundant.configuration_error);
  EXPECT_TRUE(rep.mag_internal.configuration_error);
  EXPECT_TRUE(rep.is_critical());
  EXPECT_FALSE(rep.is_degraded());
}

TEST_F(MicoAirSensorBusesWire,
       AuthoredTupleAddressMismatchOpensNoDriverAndFailsClosed) {
  RecordingFactory factory;
  auto assignment = kDps310OnlyAssignments[0];
  assignment.address_or_node = "0x75";
  auto manifest = dps310_only_manifest();
  manifest.assignments = {&assignment, 1U};
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_TRUE(rep.configuration.is_ready());
  EXPECT_FALSE(rep.baro_primary.selected);
  EXPECT_TRUE(rep.baro_primary.configuration_error);
  EXPECT_STREQ(rep.baro_primary.component_instance_id, "");
  EXPECT_STREQ(rep.baro_primary.fail_reason, "hardware-assignment-mismatch");
  EXPECT_EQ(factory.bmi270_open_calls, 0);
  EXPECT_EQ(factory.bmi088_gyro_open_calls, 0);
  EXPECT_EQ(factory.bmi088_accel_open_calls, 0);
  EXPECT_EQ(factory.i2c1_open_calls, 0);
  EXPECT_EQ(factory.i2c2_open_calls, 0);
  EXPECT_TRUE(rep.has_configuration_error());
  EXPECT_TRUE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire,
       AuthoredProfileMismatchStartsNoDriverAndFailsClosed) {
  RecordingFactory factory;
  const auto manifest = dps310_only_manifest("linux");
  const auto rep = mic::sensor_buses_init_impl(&factory, &manifest);

  EXPECT_EQ(
      rep.configuration.code,
      jihad::firmware::HardwareConfigurationValidationCode::ProfileMismatch);
  EXPECT_EQ(factory.bmi270_open_calls, 0);
  EXPECT_EQ(factory.bmi088_gyro_open_calls, 0);
  EXPECT_EQ(factory.bmi088_accel_open_calls, 0);
  EXPECT_EQ(factory.i2c1_open_calls, 0);
  EXPECT_EQ(factory.i2c2_open_calls, 0);
  EXPECT_TRUE(rep.is_critical());
}

TEST_F(MicoAirSensorBusesWire, CleanReportStartsCritical) {
  mic::SensorBusInitReport rep{};
  EXPECT_EQ(rep.alive_imu_count(), 0);
  EXPECT_EQ(rep.attached_sensor_count(), 0);
  EXPECT_TRUE(rep.is_critical());
  EXPECT_FALSE(rep.is_degraded());
}
