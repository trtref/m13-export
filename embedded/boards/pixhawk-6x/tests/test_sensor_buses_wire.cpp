// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-IMU-WIRE-001 SR-HW-IMU-VOTE-001

#include <cstdint>
#include <cstring>

#include <gtest/gtest.h>

#include "boards/pixhawk-6x/sensor_buses_init.hpp"
#include "drivers/power/ina228/registers.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_pwm_out.hpp"
#include "hal/i_spi.hpp"

namespace jpx = jihad::boards::pixhawk_6x;

namespace jihad::boards::pixhawk_6x {
void set_sensor_bus_factory(SensorBusFactory* factory) noexcept;
const SensorBusInitReport& last_sensor_bus_report() noexcept;
int sensor_buses_init() noexcept;
bool imu_a_attached() noexcept;
bool imu_b_attached() noexcept;
bool imu_c_attached() noexcept;
void attach_imu_a(jihad::hal::IIMU* driver) noexcept;
void attach_imu_b(jihad::hal::IIMU* driver) noexcept;
void attach_imu_c(jihad::hal::IIMU* driver) noexcept;
void attach_seeker_serial(jihad::hal::ISerial* serial) noexcept;
}  // namespace jihad::boards::pixhawk_6x

namespace {

class StubSpi final : public jihad::hal::ISpi {
public:
    jihad::hal::HalStatus open(const char*, jihad::hal::SpiMode,
                               std::uint32_t, std::uint8_t) override {
        open_ = true;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus close() override {
        open_ = false;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus transfer(const std::uint8_t*, std::uint8_t* rx,
                                   std::size_t size) override {
        if (rx != nullptr) std::memset(rx, 0, size);
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus assert_cs() override {
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus release_cs() override {
        return jihad::hal::HalStatus::OK;
    }
    bool is_open() const override { return open_; }
    const char* name() const override { return "stub-spi"; }
private:
    bool open_{false};
};

class StubImu final : public jihad::hal::IIMU {
public:
    jihad::hal::HalStatus init() override {
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::ImuSample read() override { return {}; }
    double nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return "stub-imu"; }
};

class StubPwm final : public jihad::hal::IPwmOut {
public:
    jihad::hal::HalStatus init() override {
        ++init_calls;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus configure_channel(
        std::uint8_t, jihad::hal::PwmProtocol) override {
        ++configure_calls;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus write_pulse_us(
        std::uint8_t, std::uint16_t) override {
        ++write_calls;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus write_dshot(
        std::uint8_t, std::uint16_t, bool) override {
        ++write_calls;
        return jihad::hal::HalStatus::OK;
    }
    std::uint8_t num_channels() const override { return 4U; }
    const char* name() const override { return "stub-pwm"; }

    unsigned init_calls{0U};
    unsigned configure_calls{0U};
    unsigned write_calls{0U};
};

class StubI2c final : public jihad::hal::II2c {
public:
    enum class Device : std::uint8_t { Bq40z80, Ina228 };

    jihad::hal::HalStatus open(const char*, std::uint32_t hz) override {
        ++open_calls;
        opened = true;
        frequency_hz = hz;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus close() override {
        opened = false;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus set_slave(std::uint8_t address) override {
        slave = address;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus read_register(
        std::uint8_t reg, std::uint8_t* data, std::size_t size) override {
        if (data == nullptr || size != 2U) {
            return jihad::hal::HalStatus::INVALID_PARAM;
        }
        std::uint16_t value = 0x0048U;
        if (device == Device::Ina228) {
            using jihad::drivers::ina228::Register;
            if (reg == jihad::drivers::ina228::reg_addr(
                           Register::MANUFACTURER_ID)) {
                value = jihad::drivers::ina228::kMfgIdTi;
            } else if (reg == jihad::drivers::ina228::reg_addr(
                                  Register::DEVICE_ID)) {
                value = static_cast<std::uint16_t>(
                    jihad::drivers::ina228::kDieIdIna228 << 4U);
            } else if (reg == jihad::drivers::ina228::reg_addr(
                                  Register::ADC_CONFIG)) {
                value = jihad::drivers::ina228::kAdcCfgDefault;
            } else {
                value = 0U;
            }
        }
        data[0] = static_cast<std::uint8_t>(value >> 8U);
        data[1] = static_cast<std::uint8_t>(value & 0xffU);
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus write_register(
        std::uint8_t, const std::uint8_t*, std::size_t) override {
        return jihad::hal::HalStatus::OK;
    }
    bool is_open() const override { return opened; }
    const char* name() const override { return "stub-i2c"; }

    unsigned open_calls{0U};
    bool opened{false};
    std::uint32_t frequency_hz{0U};
    std::uint8_t slave{0U};
    Device device{Device::Bq40z80};
};

class StubSerial final : public jihad::hal::ISerial {
public:
    jihad::hal::HalStatus open(
        const char* port, const jihad::hal::SerialConfig& config) override {
        ++open_calls;
        opened = true;
        opened_port = port;
        baud_rate = config.baud_rate;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus close() override {
        opened = false;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus write(
        const std::uint8_t*, std::size_t size, std::size_t* written) override {
        if (written == nullptr) return jihad::hal::HalStatus::INVALID_PARAM;
        *written = size;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus read(
        std::uint8_t*, std::size_t, std::size_t* read_size) override {
        if (read_size == nullptr) return jihad::hal::HalStatus::INVALID_PARAM;
        *read_size = 0U;
        return jihad::hal::HalStatus::OK;
    }
    std::size_t bytes_available() override { return 0U; }
    bool is_open() const override { return opened; }
    const char* name() const override { return "stub-serial"; }

    unsigned open_calls{0U};
    bool opened{false};
    const char* opened_port{nullptr};
    std::uint32_t baud_rate{0U};
};

class StubCan final : public jihad::hal::ICanBus {
public:
    jihad::hal::HalStatus init(std::uint32_t bitrate) override {
        ++init_calls;
        bitrate_bps = bitrate;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus send_frame(
        const jihad::hal::CanFrame&) override {
        ++sent_frames;
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::HalStatus recv_frame(
        jihad::hal::CanFrame*) override {
        return jihad::hal::HalStatus::TIMEOUT;
    }
    jihad::hal::HalStatus set_filter(
        std::uint32_t, std::uint32_t, bool) override {
        ++filter_calls;
        return jihad::hal::HalStatus::OK;
    }
    std::uint32_t rx_count() const override { return 0U; }
    std::uint32_t tx_count() const override { return sent_frames; }
    std::uint32_t error_count() const override { return 0U; }
    const char* name() const override { return "stub-can"; }

    unsigned init_calls{0U};
    std::uint32_t bitrate_bps{0U};
    std::uint32_t sent_frames{0U};
    unsigned filter_calls{0U};
};

class FakeRevisionIo final : public jpx::BoardRevisionIo {
public:
    explicit FakeRevisionIo(jpx::FmuModuleId module) noexcept
        : module_{module} {}

    bool set_common_drive(bool high) noexcept override {
        high_ = high;
        return !fail_;
    }
    void delay_us(std::uint32_t) noexcept override {}
    std::uint32_t adc_full_count() const noexcept override { return 4095U; }
    bool sample_adc(std::uint8_t channel, std::uint32_t& sample) noexcept override {
        if (fail_) return false;
        if (high_) {
            sample = 4095U;
        } else if (channel == 14U) {
            sample = 1000U; // base-board version ordinal 3
        } else {
            sample = module_ == jpx::FmuModuleId::V6X_16 ? 2600U
                                                         : ordinal_sample();
        }
        return true;
    }
    bool read_extended_revision_id(std::uint16_t& value) noexcept override {
        if (module_ != jpx::FmuModuleId::V6X_16 || fail_) return false;
        value = 16U;
        return true;
    }
    void fail() noexcept { fail_ = true; }

private:
    std::uint32_t ordinal_sample() const noexcept {
        switch (module_) {
            case jpx::FmuModuleId::V6X_0: return 100U;
            case jpx::FmuModuleId::V6X_1: return 700U;
            case jpx::FmuModuleId::V6X_3: return 1100U;
            case jpx::FmuModuleId::V6X_4: return 1500U;
            case jpx::FmuModuleId::V6X_6: return 2200U;
            case jpx::FmuModuleId::V6X_8: return 3000U;
            case jpx::FmuModuleId::V6X_16:
            case jpx::FmuModuleId::Unknown: return 4095U;
        }
        return 4095U;
    }

    jpx::FmuModuleId module_;
    bool high_{true};
    bool fail_{false};
};

class RecordingFactory final : public jpx::SensorBusFactory {
public:
    RecordingFactory() noexcept {
        jpx::attach_imu_a(&imu_a_);
        jpx::attach_imu_b(&imu_b_);
        jpx::attach_imu_c(&imu_c_);
    }

    jihad::hal::ISpi* open_bus(jpx::SpiBus bus) noexcept override {
        ++calls_[static_cast<unsigned>(bus)];
        if (unavailable_ == bus) return nullptr;
        switch (bus) {
            case jpx::SpiBus::Spi1Sensor: return &spi1_;
            case jpx::SpiBus::Spi2Sensor: return &spi2_;
            case jpx::SpiBus::Spi3Sensor: return &spi3_;
            case jpx::SpiBus::Spi3Bmi088Gyro: return &spi3_gyro_;
        }
        return nullptr;
    }
    jihad::hal::IPwmOut* open_pwm() noexcept override {
        ++pwm_open_calls_;
        return &pwm_;
    }
    jihad::hal::II2c* open_i2c(jpx::I2cBus bus) noexcept override {
        if (bus != jpx::I2cBus::I2c1ExternalPower) return nullptr;
        ++i2c_open_calls_;
        return &i2c_;
    }
    jihad::hal::ISerial* open_uart(jpx::UartBus bus) noexcept override {
        if (bus == jpx::UartBus::Uart8Seeker) {
            ++seeker_uart_open_calls_;
            return &seeker_uart_;
        }
        if (bus == jpx::UartBus::Uart7Telemetry) {
            ++telemetry_uart_open_calls_;
            return &telemetry_uart_;
        }
        return nullptr;
    }
    jihad::hal::ICanBus* open_can(jpx::CanBus bus) noexcept override {
        if (bus != jpx::CanBus::Fdcan1Servo) return nullptr;
        ++can_open_calls_;
        return &can_;
    }

    unsigned calls(jpx::SpiBus bus) const noexcept {
        return calls_[static_cast<unsigned>(bus)];
    }
    void make_unavailable(jpx::SpiBus bus) noexcept { unavailable_ = bus; }
    unsigned pwm_open_calls() const noexcept { return pwm_open_calls_; }
    const StubPwm& pwm() const noexcept { return pwm_; }
    unsigned i2c_open_calls() const noexcept { return i2c_open_calls_; }
    const StubI2c& i2c() const noexcept { return i2c_; }
    void use_ina228() noexcept { i2c_.device = StubI2c::Device::Ina228; }
    unsigned seeker_uart_open_calls() const noexcept {
        return seeker_uart_open_calls_;
    }
    unsigned telemetry_uart_open_calls() const noexcept {
        return telemetry_uart_open_calls_;
    }
    const StubSerial& seeker_uart() const noexcept { return seeker_uart_; }
    const StubSerial& telemetry_uart() const noexcept {
        return telemetry_uart_;
    }
    unsigned can_open_calls() const noexcept { return can_open_calls_; }
    const StubCan& can() const noexcept { return can_; }

private:
    unsigned calls_[4]{};
    jpx::SpiBus unavailable_{static_cast<jpx::SpiBus>(0xffU)};
    StubSpi spi1_;
    StubSpi spi2_;
    StubSpi spi3_;
    StubSpi spi3_gyro_;
    StubImu imu_a_;
    StubImu imu_b_;
    StubImu imu_c_;
    StubPwm pwm_;
    StubI2c i2c_;
    StubSerial seeker_uart_;
    StubSerial telemetry_uart_;
    StubCan can_;
    unsigned pwm_open_calls_{0U};
    unsigned i2c_open_calls_{0U};
    unsigned seeker_uart_open_calls_{0U};
    unsigned telemetry_uart_open_calls_{0U};
    unsigned can_open_calls_{0U};
};

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";
constexpr const char* kV8Drivers[] = {"driver/drivers_imu_icm45686"};
constexpr const char* kV8Endpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
};
constexpr const char* kSpi1Pins[] = {"CS=PI9"};
constexpr const char* kSpi2Pins[] = {"CS=PH5"};
constexpr const char* kSpi3Pins[] = {"CS=PI4"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView kV8Assignments[] = {
    {"imu-primary", kV8Drivers[0], kV8Endpoints[0], "spi", "SPI1",
     nullptr, nullptr, nullptr, nullptr, {kSpi1Pins, 1U}},
    {"imu-redundant-0", kV8Drivers[0], kV8Endpoints[1], "spi", "SPI2",
     nullptr, nullptr, nullptr, nullptr, {kSpi2Pins, 1U}},
    {"imu-redundant-1", kV8Drivers[0], kV8Endpoints[2], "spi", "SPI3",
     nullptr, nullptr, nullptr, nullptr, {kSpi3Pins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView v8_manifest() noexcept {
    return {
        true, "pixhawk-v8-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U}, {kV8Drivers, 1U},
        {nullptr, 0U}, {kV8Endpoints, 3U}, {kV8Assignments, 3U},
        "flight", "V6X_8",
    };
}

constexpr const char* kV8PwmDrivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_servo_pwm_dshot",
};
constexpr const char* kV8PwmProtocols[] = {"protocol/dshot"};
constexpr const char* kV8PwmEndpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
    "endpoint/pixhawk-6x/servo",
};
constexpr const char* kPwmPins[] = {"16 outputs"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8PwmAssignments[] = {
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
        {"servo-primary", kV8PwmDrivers[1], kV8PwmEndpoints[3], "pwm",
         "FMU main/aux", nullptr, kV8PwmProtocols[0], nullptr, nullptr,
         {kPwmPins, 1U}},
    };

jihad::firmware::HardwareConfigurationManifestView v8_pwm_manifest() noexcept {
    return {
        true, "pixhawk-v8-pwm-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U}, {kV8PwmDrivers, 2U},
        {kV8PwmProtocols, 1U}, {kV8PwmEndpoints, 4U},
        {kV8PwmAssignments, 4U}, "flight", "V6X_8",
    };
}

constexpr const char* kV8BmsDrivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_power_bq40z80",
};
constexpr const char* kV8BmsEndpoints[] = {
    "endpoint/pixhawk-6x/battery_bms",
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
};
constexpr const char* kBmsPins[] = {"external smart pack"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8BmsAssignments[] = {
        {"battery-bms", kV8BmsDrivers[1], kV8BmsEndpoints[0], "smbus",
         "battery SMBus", "0x0b", nullptr, nullptr, nullptr,
         {kBmsPins, 1U}},
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
    };

jihad::firmware::HardwareConfigurationManifestView v8_bms_manifest() noexcept {
    return {
        true, "pixhawk-v8-bms-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U}, {kV8BmsDrivers, 2U},
        {nullptr, 0U}, {kV8BmsEndpoints, 4U}, {kV8BmsAssignments, 4U},
        "flight", "V6X_8",
    };
}

constexpr const char* kV8Ina228Drivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_power_ina228",
};
constexpr const char* kV8Ina228Endpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
    "endpoint/pixhawk-6x/power_monitor",
};
constexpr const char* kExternalPowerPins[] = {
    "external digital power connector",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8Ina228Assignments[] = {
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
        {"power-monitor", kV8Ina228Drivers[1], kV8Ina228Endpoints[3],
         "i2c", "I2C1", "0x40", nullptr, nullptr, nullptr,
         {kExternalPowerPins, 1U}},
    };

jihad::firmware::HardwareConfigurationManifestView
v8_ina228_manifest() noexcept {
    return {
        true, "pixhawk-v8-ina228-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U},
        {kV8Ina228Drivers, 2U}, {nullptr, 0U},
        {kV8Ina228Endpoints, 4U}, {kV8Ina228Assignments, 4U},
        "flight", "V6X_8",
    };
}

constexpr const char* kV8ExternalSerialDrivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_seeker_serial",
    "driver/drivers_uart_telemetry",
};
constexpr const char* kV8ExternalSerialProtocols[] = {
    "protocol/gimbal-ir-framed-serial",
    "protocol/rfd900x-transparent-uart",
};
constexpr const char* kV8ExternalSerialEndpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
    "endpoint/pixhawk-6x/seeker",
    "endpoint/pixhawk-6x/telemetry",
};
constexpr const char* kUartPins[] = {"board UART connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8ExternalSerialAssignments[] = {
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
        {"seeker-primary", kV8ExternalSerialDrivers[1],
         kV8ExternalSerialEndpoints[3], "uart", "UART8", nullptr,
         kV8ExternalSerialProtocols[0], nullptr, nullptr, {kUartPins, 1U}},
        {"radio-primary", kV8ExternalSerialDrivers[2],
         kV8ExternalSerialEndpoints[4], "uart", "UART7", nullptr,
         kV8ExternalSerialProtocols[1], nullptr, nullptr, {kUartPins, 1U}},
    };

jihad::firmware::HardwareConfigurationManifestView
v8_external_serial_manifest() noexcept {
    return {
        true, "pixhawk-v8-external-serial-test", 1U,
        kDigest, kDigest, kDigest, "board/pixhawk-6x", "mcu",
        kManifestJson, sizeof(kManifestJson) - 1U, {nullptr, 0U},
        {kV8ExternalSerialDrivers, 3U}, {kV8ExternalSerialProtocols, 2U},
        {kV8ExternalSerialEndpoints, 5U},
        {kV8ExternalSerialAssignments, 5U}, "flight", "V6X_8",
    };
}

constexpr const char* kV8CanDrivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_servo_xqpower_can",
};
constexpr const char* kV8CanProtocols[] = {"protocol/xqpower-canopen"};
constexpr const char* kV8CanEndpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
    "endpoint/pixhawk-6x/servo_can",
};
constexpr const char* kCanOnlyPins[] = {
    "500 kbps external CAN connector",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8CanAssignments[] = {
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
        {"servo-can-primary", kV8CanDrivers[1], kV8CanEndpoints[3], "can",
         "FDCAN1", nullptr, kV8CanProtocols[0], nullptr, nullptr,
         {kCanOnlyPins, 1U}},
    };

jihad::firmware::HardwareConfigurationManifestView v8_can_manifest() noexcept {
    return {
        true, "pixhawk-v8-can-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U}, {kV8CanDrivers, 2U},
        {kV8CanProtocols, 1U}, {kV8CanEndpoints, 4U},
        {kV8CanAssignments, 4U}, "flight", "V6X_8",
    };
}

constexpr const char* kV8DualServoDrivers[] = {
    "driver/drivers_imu_icm45686",
    "driver/drivers_servo_pwm_dshot",
    "driver/drivers_servo_xqpower_can",
};
constexpr const char* kV8DualServoProtocols[] = {
    "protocol/dshot",
    "protocol/xqpower-canopen",
};
constexpr const char* kV8DualServoEndpoints[] = {
    "endpoint/pixhawk-6x/imu_primary",
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
    "endpoint/pixhawk-6x/servo",
    "endpoint/pixhawk-6x/servo_can",
};
constexpr const char* kCanPins[] = {"500 kbps external CAN connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kV8DualServoAssignments[] = {
        kV8Assignments[0],
        kV8Assignments[1],
        kV8Assignments[2],
        kV8PwmAssignments[3],
        {"servo-can-primary", kV8DualServoDrivers[2],
         kV8DualServoEndpoints[4], "can", "FDCAN1", nullptr,
         kV8DualServoProtocols[1], nullptr, nullptr, {kCanPins, 1U}},
    };

jihad::firmware::HardwareConfigurationManifestView
v8_dual_servo_manifest() noexcept {
    return {
        true, "pixhawk-v8-dual-servo-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U},
        {kV8DualServoDrivers, 3U}, {kV8DualServoProtocols, 2U},
        {kV8DualServoEndpoints, 5U}, {kV8DualServoAssignments, 5U},
        "flight", "V6X_8",
    };
}

constexpr const char* kV16Drivers[] = {
    "driver/drivers_imu_bmi088", "driver/drivers_imu_icm42688p",
};
constexpr const char* kV16Endpoints[] = {
    "endpoint/pixhawk-6x/imu_redundant_0",
    "endpoint/pixhawk-6x/imu_redundant_1",
};
constexpr const char* kBmiPins[] = {
    "SPI3_BMI088_ACCEL_CS, SPI3_BMI088_GYRO_CS",
};
constexpr jihad::firmware::HardwareConfigurationAssignmentView kV16Assignments[] = {
    {"imu-redundant-0", kV16Drivers[1], kV16Endpoints[0], "spi", "SPI2",
     nullptr, nullptr, nullptr, nullptr, {kSpi2Pins, 1U}},
    {"imu-redundant-1", kV16Drivers[0], kV16Endpoints[1], "spi", "SPI3",
     nullptr, nullptr, nullptr, nullptr, {kBmiPins, 1U}},
};

jihad::firmware::HardwareConfigurationManifestView v16_manifest() noexcept {
    return {
        true, "pixhawk-v16-test", 1U, kDigest, kDigest, kDigest,
        "board/pixhawk-6x", "mcu", kManifestJson,
        sizeof(kManifestJson) - 1U, {nullptr, 0U}, {kV16Drivers, 2U},
        {nullptr, 0U}, {kV16Endpoints, 2U}, {kV16Assignments, 2U},
        "flight", "V6X_16",
    };
}

void reset_state() noexcept {
    jpx::attach_imu_a(nullptr);
    jpx::attach_imu_b(nullptr);
    jpx::attach_imu_c(nullptr);
    jpx::attach_seeker_serial(nullptr);
    jpx::set_sensor_bus_factory(nullptr);
}

class SensorBusesWire : public ::testing::Test {
protected:
    void SetUp() override { reset_state(); }
    void TearDown() override { reset_state(); }
};

}  // namespace

TEST_F(SensorBusesWire, LegacyHostPathStartsNoPhysicalDriver) {
    const auto report = jpx::sensor_buses_init_impl(nullptr);
    EXPECT_EQ(report.variant_validation,
              jpx::VariantValidationCode::LegacyNoAuthoredVariant);
    EXPECT_EQ(report.selected_count(), 0U);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, V8DetectionOpensThreeIndependentImuBuses) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_EQ(report.selected_count(), 3U);
    EXPECT_EQ(report.alive_count(), 3U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi1Sensor), 1U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi2Sensor), 1U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi3Sensor), 1U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi3Bmi088Gyro), 0U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, V16DetectionUsesOnlyPublishedSpi2AndDualCsSpi3) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_16};
    const auto manifest = v16_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_FALSE(report.imu_a.selected);
    EXPECT_EQ(report.selected_count(), 2U);
    EXPECT_EQ(report.alive_count(), 2U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi1Sensor), 0U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi2Sensor), 1U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi3Sensor), 1U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi3Bmi088Gyro), 1U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, AuthoredAndPhysicalVariantMismatchFailsBeforeSpi) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_16};
    const auto manifest = v8_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    EXPECT_EQ(report.variant_validation,
              jpx::VariantValidationCode::AuthoredPhysicalMismatch);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi1Sensor), 0U);
    EXPECT_EQ(factory.calls(jpx::SpiBus::Spi2Sensor), 0U);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, MissingPhysicalDetectorFailsClosed) {
    RecordingFactory factory;
    const auto manifest = v8_manifest();
    const auto report = jpx::sensor_buses_init_impl(&factory, &manifest);
    EXPECT_EQ(report.variant_validation,
              jpx::VariantValidationCode::DetectionUnavailable);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, FailedPhysicalDetectionFailsClosed) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    revision.fail();
    const auto manifest = v8_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);
    EXPECT_EQ(report.variant_validation,
              jpx::VariantValidationCode::DetectionFailed);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, UnsupportedDetectedRevisionDoesNotSubstituteDriver) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_6};
    auto manifest = v8_manifest();
    manifest.board_variant_id = "V6X_6";
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);
    EXPECT_EQ(report.variant_validation,
              jpx::VariantValidationCode::UnsupportedVariantDrivers);
    EXPECT_EQ(report.selected_count(), 0U);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, UnknownAuthoredAssignmentFailsConsumptionGate) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    auto manifest = v8_manifest();
    jihad::firmware::HardwareConfigurationAssignmentView assignments[] = {
        kV8Assignments[0], kV8Assignments[1], kV8Assignments[2],
    };
    assignments[2].board_endpoint_id =
        "endpoint/pixhawk-6x/unknown_internal_sensor";
    const char* endpoints[] = {
        kV8Endpoints[0], kV8Endpoints[1], assignments[2].board_endpoint_id,
    };
    manifest.endpoint_ids = {endpoints, 3U};
    manifest.assignments = {assignments, 3U};
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);
    EXPECT_FALSE(report.all_assignments_consumed);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, V8OneDeadBusIsDegradedButTwoOfThreeRemainAlive) {
    RecordingFactory factory;
    factory.make_unavailable(jpx::SpiBus::Spi1Sensor);
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);
    EXPECT_EQ(report.alive_count(), 2U);
    EXPECT_TRUE(report.is_degraded());
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, ExternalPwmServoSelectionReachesTheRealDriverPath) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_pwm_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.servo_pwm.selected);
    EXPECT_TRUE(report.servo_pwm.bus_open);
    EXPECT_TRUE(report.servo_pwm.driver_init_ok);
    EXPECT_TRUE(report.servo_pwm.attached);
    EXPECT_EQ(factory.pwm_open_calls(), 1U);
    EXPECT_EQ(factory.pwm().init_calls, 1U);
    EXPECT_EQ(factory.pwm().configure_calls, 4U);
    EXPECT_EQ(factory.pwm().write_calls, 4U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, ExternalBq40z80SelectionReachesTheRealSmbusPath) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_bms_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.battery_bms.selected);
    EXPECT_TRUE(report.battery_bms.bus_open);
    EXPECT_TRUE(report.battery_bms.driver_init_ok);
    EXPECT_TRUE(report.battery_bms.attached);
    EXPECT_EQ(factory.i2c_open_calls(), 1U);
    EXPECT_EQ(factory.i2c().open_calls, 1U);
    EXPECT_EQ(factory.i2c().frequency_hz, 100'000U);
    EXPECT_EQ(factory.i2c().slave, 0x0bU);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, ExternalIna228SelectionReachesTheRealI2cDriverPath) {
    RecordingFactory factory;
    factory.use_ina228();
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_ina228_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.power_monitor.selected);
    EXPECT_TRUE(report.power_monitor.bus_open);
    EXPECT_TRUE(report.power_monitor.driver_init_ok);
    EXPECT_TRUE(report.power_monitor.attached);
    EXPECT_EQ(factory.i2c_open_calls(), 1U);
    EXPECT_EQ(factory.i2c().open_calls, 1U);
    EXPECT_EQ(factory.i2c().frequency_hz, 100'000U);
    EXPECT_EQ(factory.i2c().slave, 0x40U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, ExternalSeekerAndRadioReachTheirAuthoredUarts) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_external_serial_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.seeker.selected);
    EXPECT_TRUE(report.seeker.bus_open);
    EXPECT_TRUE(report.seeker.driver_init_ok);
    EXPECT_TRUE(report.seeker.attached);
    EXPECT_EQ(factory.seeker_uart_open_calls(), 1U);
    EXPECT_STREQ(factory.seeker_uart().opened_port, "UART8:SEEKER");
    EXPECT_EQ(factory.seeker_uart().baud_rate, 115'200U);
    EXPECT_TRUE(report.telemetry.selected);
    EXPECT_TRUE(report.telemetry.bus_open);
    EXPECT_TRUE(report.telemetry.driver_init_ok);
    EXPECT_TRUE(report.telemetry.attached);
    EXPECT_EQ(factory.telemetry_uart_open_calls(), 1U);
    EXPECT_STREQ(
        factory.telemetry_uart().opened_port, "UART7:RFD900X");
    EXPECT_EQ(factory.telemetry_uart().baud_rate, 115'200U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, ExternalCanServoSelectionReachesTheRealDriverPath) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_can_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    ASSERT_EQ(report.variant_validation, jpx::VariantValidationCode::Match);
    EXPECT_TRUE(report.all_assignments_consumed);
    EXPECT_TRUE(report.servo_can.selected);
    EXPECT_TRUE(report.servo_can.bus_open);
    EXPECT_TRUE(report.servo_can.driver_init_ok);
    EXPECT_TRUE(report.servo_can.attached);
    EXPECT_EQ(factory.can_open_calls(), 1U);
    EXPECT_EQ(factory.can().init_calls, 1U);
    EXPECT_EQ(factory.can().bitrate_bps, 500'000U);
    EXPECT_GT(factory.can().sent_frames, 0U);
    EXPECT_FALSE(report.is_critical());
}

TEST_F(SensorBusesWire, TwoPrimaryServoTransportsFailClosedBeforeIo) {
    RecordingFactory factory;
    FakeRevisionIo revision{jpx::FmuModuleId::V6X_8};
    const auto manifest = v8_dual_servo_manifest();
    const auto report = jpx::sensor_buses_init_impl(
        &factory, &manifest, &revision);

    EXPECT_TRUE(report.servo_pwm.selected);
    EXPECT_TRUE(report.servo_can.selected);
    EXPECT_TRUE(report.servo_pwm.configuration_error);
    EXPECT_TRUE(report.servo_can.configuration_error);
    EXPECT_EQ(factory.pwm_open_calls(), 0U);
    EXPECT_TRUE(report.is_critical());
}

TEST_F(SensorBusesWire, HostWrapperRetainsLegacySmokeContract) {
    jpx::set_sensor_bus_factory(nullptr);
    EXPECT_EQ(jpx::sensor_buses_init(), 0);
    EXPECT_EQ(jpx::last_sensor_bus_report().variant_validation,
              jpx::VariantValidationCode::LegacyNoAuthoredVariant);
}

TEST_F(SensorBusesWire, VariantValidationNamesAreStableTelemetryTokens) {
    EXPECT_STREQ(jpx::variant_validation_code_name(
                     jpx::VariantValidationCode::Match), "match");
    EXPECT_STREQ(jpx::variant_validation_code_name(
                     jpx::VariantValidationCode::AuthoredPhysicalMismatch),
                 "authored-physical-mismatch");
}
