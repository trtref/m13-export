// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/pixhawk-6x/sensor_buses_init.cpp — Triple-IMU bring-up.
//
// @req SR-HW-IMU-WIRE-001
// @req SR-HW-IMU-VOTE-001 (consumer)
//
// See sensor_buses_init.hpp for the contract. This file is the wiring
// between the SPI factory + the 3 production IMU drivers + the late-
// bind `attach_imu_a/b/c()` hooks the board exposes for the voter
// scaffold.

#include "sensor_buses_init.hpp"

#include "drivers/actuator/pwm_dshot/pwm_dshot_driver.hpp"
#include "drivers/actuator/xqpower_can/xqpower_can_driver.hpp"
#include "drivers/baro/bmp388/bmp388_bus.hpp"
#include "drivers/baro/bmp388/bmp388_driver.hpp"
#include "drivers/baro/icp201xx/icp201xx_driver.hpp"
#include "drivers/gps/navdata160/navdata160_driver.hpp"
#include "drivers/gps/ubx/ubx_driver.hpp"
#include "drivers/imu/bmi088/bmi088_driver.hpp"
#include "drivers/imu/icm42688p/icm42688p_driver.hpp"
#include "drivers/imu/icm45686/icm45686_driver.hpp"
#include "drivers/mag/bmm150/bmm150_driver.hpp"
#include "drivers/power/bq40z80/bq40z80_driver.hpp"
#include "drivers/power/ina226/ina226_driver.hpp"
#include "drivers/power/ina228/ina228_driver.hpp"
#include "drivers/radio/rfd900x/rfd900x_driver.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_battery.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_power.hpp"
#include "hal/i_servo.hpp"
#include "hal/i_spi.hpp"

namespace jihad::boards::pixhawk_6x {

// ─────────────────────────────────────────────────────────────────────
// External board_init.cpp hooks. Forward-declared here so this TU
// stays standalone (avoids dragging the whole board_init.cpp ABI).
// ─────────────────────────────────────────────────────────────────────
void attach_imu_a(jihad::hal::IIMU* drv) noexcept;
void attach_imu_b(jihad::hal::IIMU* drv) noexcept;
void attach_imu_c(jihad::hal::IIMU* drv) noexcept;
void attach_primary_baro(jihad::hal::IBaro* drv) noexcept;
void attach_primary_mag(jihad::hal::IMag* drv) noexcept;
void attach_primary_gps(jihad::hal::IGPS* drv) noexcept;
void attach_primary_servo(jihad::hal::IServo* drv) noexcept;
void attach_seeker_serial(jihad::hal::ISerial* serial) noexcept;
void attach_brownout_power_source(jihad::hal::IPower* power) noexcept;
void install_uart_telemetry_writer(
    bool (*writer)(const std::uint8_t*, std::size_t, void*) noexcept,
    void* user) noexcept;
bool imu_a_attached() noexcept;
bool imu_b_attached() noexcept;
bool imu_c_attached() noexcept;

// ─────────────────────────────────────────────────────────────────────
// Driver singletons (function-local statics — match the rest of the
// board scaffold's lifetime contract: never destroyed, never
// reallocated). The pointers passed to `attach_imu_*` aim at these
// statics so the slot's payload survives for the firmware lifetime.
//
// These live at namespace scope (not anonymous) so the singletons are
// addressable by the `sensor_buses_init_impl` body below, which sits
// in the same TU. They are `static` (internal linkage) so no other
// TU can take their address — same lifetime guarantee, no global
// pollution.
// ─────────────────────────────────────────────────────────────────────

static jihad::drivers::icm42688p::Icm42688pDriver* icm42688p_singleton(
    jihad::hal::ISpi* spi) noexcept
{
    static jihad::drivers::icm42688p::Icm42688pConfig cfg{};
    cfg.spi = spi;
    static jihad::drivers::icm42688p::Icm42688pDriver drv{cfg};
    return &drv;
}

static jihad::drivers::icm45686::Icm45686Driver* icm45686_a_singleton(
    jihad::hal::ISpi* spi) noexcept
{
    static jihad::drivers::icm45686::Icm45686Config cfg{};
    cfg.spi = spi;
    static jihad::drivers::icm45686::Icm45686Driver drv{cfg};
    return &drv;
}

static jihad::drivers::icm45686::Icm45686Driver* icm45686_b_singleton(
    jihad::hal::ISpi* spi) noexcept
{
    static jihad::drivers::icm45686::Icm45686Config cfg{};
    cfg.spi = spi;
    static jihad::drivers::icm45686::Icm45686Driver drv{cfg};
    return &drv;
}

static jihad::drivers::icm45686::Icm45686Driver* icm45686_c_singleton(
    jihad::hal::ISpi* spi) noexcept
{
    static jihad::drivers::icm45686::Icm45686Config cfg{};
    cfg.spi = spi;
    static jihad::drivers::icm45686::Icm45686Driver drv{cfg};
    return &drv;
}

static jihad::drivers::bmi088::Bmi088Driver* bmi088_singleton(
    jihad::hal::ISpi* accel_spi, jihad::hal::ISpi* gyro_spi) noexcept
{
    static jihad::drivers::bmi088::Bmi088Config cfg{};
    cfg.accel_spi = accel_spi;
    cfg.gyro_spi  = gyro_spi;
    static jihad::drivers::bmi088::Bmi088Driver drv{cfg};
    return &drv;
}

namespace {

constexpr char kBoardId[] = "board/pixhawk-6x";
constexpr char kBoardProfile[] = "mcu";

constexpr char kIcm45686Driver[] = "driver/drivers_imu_icm45686";
constexpr char kPrimaryEndpoint[] = "endpoint/pixhawk-6x/imu_primary";
constexpr char kRedundant0Endpoint[] =
    "endpoint/pixhawk-6x/imu_redundant_0";
constexpr char kRedundant1Endpoint[] =
    "endpoint/pixhawk-6x/imu_redundant_1";
constexpr char kIcm42688pDriver[] = "driver/drivers_imu_icm42688p";
constexpr char kBmi088Driver[] = "driver/drivers_imu_bmi088";
constexpr char kBaroEndpoint[] = "endpoint/pixhawk-6x/baro";
constexpr char kMagEndpoint[] = "endpoint/pixhawk-6x/mag";
constexpr char kIcp201Driver[] = "driver/drivers_baro_icp201";
constexpr char kBmp388Driver[] = "driver/drivers_baro_bmp388";
constexpr char kBmm150Driver[] = "driver/drivers_mag_bmm150";
constexpr char kGpsEndpoint[] = "endpoint/pixhawk-6x/gps";
constexpr char kUbxDriver[] = "driver/drivers_gps_ublox";
constexpr char kNavDataDriver[] = "driver/drivers_gps_navdata160";
constexpr char kPowerEndpoint[] = "endpoint/pixhawk-6x/power_monitor";
constexpr char kIna226Driver[] = "driver/drivers_power_ina226";
constexpr char kIna228Driver[] = "driver/drivers_power_ina228";
constexpr char kBmsEndpoint[] = "endpoint/pixhawk-6x/battery_bms";
constexpr char kBq40z80Driver[] = "driver/drivers_power_bq40z80";
constexpr char kSeekerEndpoint[] = "endpoint/pixhawk-6x/seeker";
constexpr char kSeekerDriver[] = "driver/drivers_seeker_serial";
constexpr char kServoPwmEndpoint[] = "endpoint/pixhawk-6x/servo";
constexpr char kServoPwmDriver[] = "driver/drivers_servo_pwm_dshot";
constexpr char kServoCanEndpoint[] = "endpoint/pixhawk-6x/servo_can";
constexpr char kServoCanDriver[] = "driver/drivers_servo_xqpower_can";
constexpr char kTelemetryEndpoint[] = "endpoint/pixhawk-6x/telemetry";
constexpr char kTelemetryDriver[] = "driver/drivers_uart_telemetry";
constexpr const char* kSpi1Pins[] = {"CS=PI9"};
constexpr const char* kSpi2Pins[] = {"CS=PH5"};
constexpr const char* kSpi3SinglePins[] = {"CS=PI4"};
constexpr const char* kBmi088Pins[] = {
    "SPI3_BMI088_ACCEL_CS, SPI3_BMI088_GYRO_CS",
};
constexpr const char* kIcp201Pins[] = {"0x64"};
constexpr const char* kBmp388Pins[] = {"0x77"};
constexpr const char* kBmm150Pins[] = {"0x10"};
constexpr const char* kUartPins[] = {"board UART connector"};
constexpr const char* kPowerPins[] = {"external digital power connector"};
constexpr const char* kBmsPins[] = {"external smart pack"};
constexpr const char* kPwmPins[] = {"16 outputs"};
constexpr const char* kCanPins[] = {"500 kbps external CAN connector"};
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV8Spi1Assignment {
        kIcm45686Driver, kPrimaryEndpoint, "spi", "SPI1", nullptr,
        nullptr, {kSpi1Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV8Spi2Assignment {
        kIcm45686Driver, kRedundant0Endpoint, "spi", "SPI2", nullptr,
        nullptr, {kSpi2Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV8Spi3Assignment {
        kIcm45686Driver, kRedundant1Endpoint, "spi", "SPI3", nullptr,
        nullptr, {kSpi3SinglePins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV16Spi2Assignment {
        kIcm42688pDriver, kRedundant0Endpoint, "spi", "SPI2", nullptr,
        nullptr, {kSpi2Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV16Spi3Assignment {
        kBmi088Driver, kRedundant1Endpoint, "spi", "SPI3", nullptr,
        nullptr, {kBmi088Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV8BaroAssignment {
        kIcp201Driver, kBaroEndpoint, "i2c", "I2C4", "0x64", nullptr,
        {kIcp201Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kV16BaroAssignment {
        kBmp388Driver, kBaroEndpoint, "i2c", "I2C4", "0x77", nullptr,
        {kBmp388Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kMagAssignment {
        kBmm150Driver, kMagEndpoint, "i2c", "I2C4", "0x10", nullptr,
        {kBmm150Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kUbxGpsAssignment {
        kUbxDriver, kGpsEndpoint, "uart", "USART1", nullptr,
        "protocol/ubx", {kUartPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kNavDataGpsAssignment {
        kNavDataDriver, kGpsEndpoint, "uart", "USART1", nullptr,
        "protocol/navdata160", {kUartPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIna226PowerAssignment {
        kIna226Driver, kPowerEndpoint, "i2c", "I2C1", "0x41", nullptr,
        {kPowerPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIna228PowerAssignment {
        kIna228Driver, kPowerEndpoint, "i2c", "I2C1", "0x40", nullptr,
        {kPowerPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kBmsAssignment {
        kBq40z80Driver, kBmsEndpoint, "smbus", "battery SMBus", "0x0b",
        nullptr, {kBmsPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kSeekerAssignment {
        kSeekerDriver, kSeekerEndpoint, "uart", "UART8", nullptr,
        "protocol/gimbal-ir-framed-serial", {kUartPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kServoPwmAssignment {
        kServoPwmDriver, kServoPwmEndpoint, "pwm", "FMU main/aux", nullptr,
        "protocol/dshot", {kPwmPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kServoCanAssignment {
        kServoCanDriver, kServoCanEndpoint, "can", "FDCAN1", nullptr,
        "protocol/xqpower-canopen", {kCanPins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kTelemetryAssignment {
        kTelemetryDriver, kTelemetryEndpoint, "uart", "UART7", nullptr,
        "protocol/rfd900x-transparent-uart", {kUartPins, 1U},
    };
constexpr const jihad::firmware::HardwareConfigurationAssignmentSpec*
    kV8Assignments[] = {
        &kV8Spi1Assignment,
        &kV8Spi2Assignment,
        &kV8Spi3Assignment,
        &kV8BaroAssignment,
        &kMagAssignment,
        &kUbxGpsAssignment,
        &kNavDataGpsAssignment,
        &kIna226PowerAssignment,
        &kIna228PowerAssignment,
        &kBmsAssignment,
        &kSeekerAssignment,
        &kServoPwmAssignment,
        &kServoCanAssignment,
        &kTelemetryAssignment,
    };
constexpr const jihad::firmware::HardwareConfigurationAssignmentSpec*
    kV16Assignments[] = {
        &kV16Spi2Assignment,
        &kV16Spi3Assignment,
        &kV16BaroAssignment,
        &kMagAssignment,
        &kUbxGpsAssignment,
        &kNavDataGpsAssignment,
        &kIna226PowerAssignment,
        &kIna228PowerAssignment,
        &kBmsAssignment,
        &kSeekerAssignment,
        &kServoPwmAssignment,
        &kServoCanAssignment,
        &kTelemetryAssignment,
    };

FmuModuleId parse_variant(const char* value) noexcept {
    if (value == nullptr) return FmuModuleId::Unknown;
    const struct { const char* name; FmuModuleId id; } rows[] = {
        {"V6X_0", FmuModuleId::V6X_0}, {"V6X_1", FmuModuleId::V6X_1},
        {"V6X_3", FmuModuleId::V6X_3}, {"V6X_4", FmuModuleId::V6X_4},
        {"V6X_6", FmuModuleId::V6X_6}, {"V6X_8", FmuModuleId::V6X_8},
        {"V6X_16", FmuModuleId::V6X_16},
    };
    for (const auto& row : rows) {
        const char* lhs = value;
        const char* rhs = row.name;
        while (*lhs != '\0' && *rhs != '\0' && *lhs == *rhs) {
            ++lhs;
            ++rhs;
        }
        if (*lhs == '\0' && *rhs == '\0') return row.id;
    }
    return FmuModuleId::Unknown;
}

bool has_runtime_drivers(FmuModuleId variant) noexcept {
    return variant == FmuModuleId::V6X_8 || variant == FmuModuleId::V6X_16;
}

// ─────────────────────────────────────────────────────────────────────
// Host-stub factory — returns nullptr for every bus so the host
// firmware build links cleanly without dragging StmSpiDriver. The
// host integration test passes its own factory + StubSpi instances
// to exercise the wire-up path end-to-end.
// ─────────────────────────────────────────────────────────────────────
class HostStubFactory final : public SensorBusFactory {
public:
    jihad::hal::ISpi* open_bus(SpiBus /*bus*/) noexcept override {
        return nullptr;
    }
};

HostStubFactory& host_stub_factory() noexcept {
    static HostStubFactory f;
    return f;
}

class RebindableI2c final : public jihad::hal::II2c {
public:
    void bind(jihad::hal::II2c* target) noexcept { target_ = target; }
    jihad::hal::HalStatus open(const char* device, std::uint32_t hz) override {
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
    jihad::hal::HalStatus read_register(
        std::uint8_t reg, std::uint8_t* data, std::size_t size) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->read_register(reg, data, size);
    }
    jihad::hal::HalStatus write_register(
        std::uint8_t reg, const std::uint8_t* data, std::size_t size) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->write_register(reg, data, size);
    }
    jihad::hal::HalStatus write_raw(
        const std::uint8_t* data, std::size_t size) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->write_raw(data, size);
    }
    jihad::hal::HalStatus read_raw(
        std::uint8_t* data, std::size_t size) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->read_raw(data, size);
    }
    bool is_open() const override {
        return target_ != nullptr && target_->is_open();
    }
    const char* name() const override {
        return target_ == nullptr ? "pixhawk-unbound-i2c" : target_->name();
    }
private:
    jihad::hal::II2c* target_{nullptr};
};

class RebindableSerial final : public jihad::hal::ISerial {
public:
    void bind(jihad::hal::ISerial* target) noexcept { target_ = target; }
    jihad::hal::HalStatus open(
        const char* port, const jihad::hal::SerialConfig& config) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->open(port, config);
    }
    jihad::hal::HalStatus close() override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->close();
    }
    jihad::hal::HalStatus write(
        const std::uint8_t* data, std::size_t size,
        std::size_t* written) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->write(data, size, written);
    }
    jihad::hal::HalStatus read(
        std::uint8_t* data, std::size_t size,
        std::size_t* read_size) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->read(data, size, read_size);
    }
    std::size_t bytes_available() override {
        return target_ == nullptr ? 0U : target_->bytes_available();
    }
    bool is_open() const override {
        return target_ != nullptr && target_->is_open();
    }
    const char* name() const override {
        return target_ == nullptr ? "pixhawk-unbound-uart" : target_->name();
    }
private:
    jihad::hal::ISerial* target_{nullptr};
};

class RebindableCan final : public jihad::hal::ICanBus {
public:
    void bind(jihad::hal::ICanBus* target) noexcept { target_ = target; }
    jihad::hal::HalStatus init(std::uint32_t bitrate) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->init(bitrate);
    }
    jihad::hal::HalStatus send_frame(const jihad::hal::CanFrame& frame) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->send_frame(frame);
    }
    jihad::hal::HalStatus recv_frame(jihad::hal::CanFrame* frame) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->recv_frame(frame);
    }
    jihad::hal::HalStatus set_filter(
        std::uint32_t filter, std::uint32_t mask, bool extended) override {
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
    const char* name() const override {
        return target_ == nullptr ? "pixhawk-unbound-can" : target_->name();
    }
private:
    jihad::hal::ICanBus* target_{nullptr};
};

class RebindablePwm final : public jihad::hal::IPwmOut {
public:
    void bind(jihad::hal::IPwmOut* target) noexcept { target_ = target; }
    jihad::hal::HalStatus init() override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->init();
    }
    jihad::hal::HalStatus configure_channel(
        std::uint8_t channel, jihad::hal::PwmProtocol protocol) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->configure_channel(channel, protocol);
    }
    jihad::hal::HalStatus write_pulse_us(
        std::uint8_t channel, std::uint16_t pulse) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->write_pulse_us(channel, pulse);
    }
    jihad::hal::HalStatus write_dshot(
        std::uint8_t channel, std::uint16_t value, bool telemetry) override {
        return target_ == nullptr ? jihad::hal::HalStatus::NOT_INITIALIZED
                                  : target_->write_dshot(channel, value, telemetry);
    }
    std::uint8_t num_channels() const override {
        return target_ == nullptr ? 0U : target_->num_channels();
    }
    const char* name() const override {
        return target_ == nullptr ? "pixhawk-unbound-pwm" : target_->name();
    }
private:
    jihad::hal::IPwmOut* target_{nullptr};
};

SensorBusFactory* g_callback_factory = nullptr;
RebindableI2c g_i2c4;
RebindableI2c g_i2c1;
RebindableSerial g_usart1;
RebindableSerial g_uart7;
RebindableCan g_fdcan1;
RebindablePwm g_pwm;

void delay_bridge(std::uint32_t microseconds) noexcept {
    if (g_callback_factory != nullptr) g_callback_factory->delay_us(microseconds);
}
void contextual_delay_bridge(std::uint32_t microseconds, void* user) noexcept {
    auto* factory = static_cast<SensorBusFactory*>(user);
    if (factory != nullptr) factory->delay_us(microseconds);
}
std::uint64_t clock_bridge() noexcept {
    return g_callback_factory == nullptr ? 0U
                                         : g_callback_factory->timestamp_us();
}
std::uint64_t timestamp_bridge(void* user) noexcept {
    auto* factory = static_cast<SensorBusFactory*>(user);
    return factory == nullptr ? 0U : factory->timestamp_us();
}

jihad::drivers::icp201xx::Icp201xxDriver* icp201_singleton(
    jihad::hal::II2c* bus) noexcept {
    g_i2c4.bind(bus);
    static jihad::drivers::icp201xx::Icp201xxConfig config{
        &g_i2c4, 0x64U, jihad::drivers::icp201xx::OpMode::MODE2,
        &delay_bridge};
    static jihad::drivers::icp201xx::Icp201xxDriver driver{config};
    return &driver;
}

jihad::drivers::bmp388::Bmp388Driver* bmp388_singleton(
    jihad::hal::II2c* bus, SensorBusFactory* factory) noexcept {
    g_i2c4.bind(bus);
    static jihad::drivers::bmp388::Bmp388I2cBus bmp_bus{
        &g_i2c4, jihad::drivers::bmp388::kI2cAddressHigh};
    static jihad::drivers::bmp388::Bmp388Config config{};
    config.bus = &bmp_bus;
    config.delay_us = &contextual_delay_bridge;
    config.delay_user = factory;
    static jihad::drivers::bmp388::Bmp388Driver driver{config};
    return &driver;
}

jihad::drivers::bmm150::Bmm150Driver* bmm150_singleton(
    jihad::hal::II2c* bus, SensorBusFactory* factory) noexcept {
    g_i2c4.bind(bus);
    static jihad::drivers::bmm150::Bmm150Config config{};
    config.i2c = &g_i2c4;
    config.slave_addr = 0x10U;
    config.delay_us = &contextual_delay_bridge;
    config.delay_user = factory;
    static jihad::drivers::bmm150::Bmm150Driver driver{config};
    return &driver;
}

jihad::drivers::ubx::UbxGpsDriver* ubx_singleton(
    jihad::hal::ISerial* serial, SensorBusFactory* factory) noexcept {
    g_usart1.bind(serial);
    static jihad::drivers::ubx::UbxGpsConfig config{};
    config.serial = &g_usart1;
    config.port = "USART1:UBX";
    config.delay_us = &contextual_delay_bridge;
    config.delay_user = factory;
    config.measurement_rate_hz = 10U;
    static jihad::drivers::ubx::UbxGpsDriver driver{config};
    return &driver;
}

jihad::drivers::navdata160::NavData160GpsDriver* navdata_singleton(
    jihad::hal::ISerial* serial, SensorBusFactory* factory) noexcept {
    g_usart1.bind(serial);
    static jihad::drivers::navdata160::NavData160Config config{};
    config.serial = &g_usart1;
    config.port = "USART1:NAVDATA160";
    config.timestamp_us = &timestamp_bridge;
    config.timestamp_user = factory;
    config.nominal_rate_hz = 5.0;
    static jihad::drivers::navdata160::NavData160GpsDriver driver{config};
    return &driver;
}

jihad::drivers::ina226::Ina226Driver* ina226_singleton(
    jihad::hal::II2c* bus) noexcept {
    g_i2c1.bind(bus);
    static jihad::drivers::ina226::Ina226Config config{};
    config.i2c_address = 0x41U;
    config.rail_name = "pixhawk-external-power";
    config.clock_us = &clock_bridge;
    config.delay_us = &delay_bridge;
    static jihad::drivers::ina226::Ina226Driver driver{&g_i2c1, config};
    return &driver;
}

jihad::drivers::ina228::Ina228Driver* ina228_singleton(
    jihad::hal::II2c* bus) noexcept {
    g_i2c1.bind(bus);
    static jihad::drivers::ina228::Ina228Config config{};
    config.i2c_address = 0x40U;
    config.rail_name = "pixhawk-external-power";
    config.clock_us = &clock_bridge;
    config.delay_us = &delay_bridge;
    static jihad::drivers::ina228::Ina228Driver driver{&g_i2c1, config};
    return &driver;
}

jihad::drivers::bq40z80::Bq40z80Driver* bq40z80_singleton(
    jihad::hal::II2c* bus) noexcept {
    g_i2c1.bind(bus);
    static jihad::drivers::bq40z80::Bq40z80Config config{};
    config.i2c_address = 0x0bU;
    config.pack_name = "pixhawk-external-smart-pack";
    config.clock_us = &clock_bridge;
    static jihad::drivers::bq40z80::Bq40z80Driver driver{&g_i2c1, config};
    return &driver;
}

jihad::drivers::pwm_dshot::PwmDshotDriver* pwm_servo_singleton(
    jihad::hal::IPwmOut* pwm) noexcept {
    g_pwm.bind(pwm);
    static jihad::drivers::pwm_dshot::PwmDshotConfig config{};
    config.pwm = &g_pwm;
    config.protocols = {
        jihad::hal::PwmProtocol::PWM_400HZ,
        jihad::hal::PwmProtocol::PWM_400HZ,
        jihad::hal::PwmProtocol::PWM_400HZ,
        jihad::hal::PwmProtocol::PWM_400HZ,
    };
    config.angle_limit_deg = 15.0F;
    static jihad::drivers::pwm_dshot::PwmDshotDriver driver{config};
    return &driver;
}

jihad::drivers::xqpower_can::XqpowerCanDriver* can_servo_singleton(
    jihad::hal::ICanBus* can) noexcept {
    g_fdcan1.bind(can);
    static jihad::drivers::xqpower_can::XqpowerCanConfig config{};
    config.bus = &g_fdcan1;
    config.angle_limit_deg = 15.0F;
    config.pdo_interval_ms = 10U;
    static jihad::drivers::xqpower_can::XqpowerCanDriver driver{config};
    return &driver;
}

bool telemetry_send_bridge(
    const std::uint8_t* data, std::size_t size, void* user) noexcept {
    auto* driver = static_cast<jihad::drivers::rfd900x::Rfd900xDriver*>(user);
    return driver != nullptr
        && driver->send(data, size) == jihad::hal::HalStatus::OK;
}

jihad::drivers::rfd900x::Rfd900xDriver* rfd900x_singleton(
    jihad::hal::ISerial* serial, SensorBusFactory* factory) noexcept {
    g_uart7.bind(serial);
    static jihad::drivers::rfd900x::Rfd900xConfig config{};
    config.serial = &g_uart7;
    config.port_name = "UART7:RFD900X";
    config.baud_rate = 115'200U;
    config.timestamp = &timestamp_bridge;
    config.timestamp_user = factory;
    static jihad::drivers::rfd900x::Rfd900xDriver driver{config};
    return &driver;
}

bool open_i2c(jihad::hal::II2c* bus, const char* name,
              std::uint32_t rate_hz) noexcept {
    return bus != nullptr
        && (bus->is_open()
            || bus->open(name, rate_hz) == jihad::hal::HalStatus::OK);
}

void mark_init_result(ImuSlotStatus& slot, jihad::hal::HalStatus status,
                      const char* failure) noexcept {
    slot.driver_init_ok = status == jihad::hal::HalStatus::OK;
    slot.attached = slot.driver_init_ok;
    slot.fail_reason = slot.driver_init_ok ? "driver-attached" : failure;
}

void select_slot(
    ImuSlotStatus& slot,
    const jihad::firmware::HardwareConfigurationSelection& selection,
    const jihad::firmware::HardwareConfigurationAssignmentSpec& spec) noexcept
{
    const auto match = selection.match_assignment(spec);
    slot.selected =
        match == jihad::firmware::HardwareConfigurationAssignmentMatch::Matched;
    slot.configuration_error =
        match == jihad::firmware::HardwareConfigurationAssignmentMatch::TupleMismatch
        || match == jihad::firmware::HardwareConfigurationAssignmentMatch::InvalidConfiguration;
    if (slot.selected && selection.is_authored()
        && !selection.copy_component_instance_id(
            spec.board_endpoint_id, slot.component_instance_id,
            sizeof(slot.component_instance_id))) {
        slot.selected = false;
        slot.configuration_error = true;
    }
    if (!slot.selected) {
        slot.fail_reason = match
                == jihad::firmware::HardwareConfigurationAssignmentMatch::InvalidConfiguration
            ? "hardware-configuration-invalid"
            : (slot.configuration_error ? "hardware-assignment-mismatch"
                                        : "not-selected");
    }
}

void select_alternative_slot(
    ImuSlotStatus& slot,
    const jihad::firmware::HardwareConfigurationSelection& selection,
    const jihad::firmware::HardwareConfigurationAssignmentSpec& first,
    const jihad::firmware::HardwareConfigurationAssignmentSpec& second) noexcept {
    const auto first_match = selection.match_assignment(first);
    const auto second_match = selection.match_assignment(second);
    if (first_match
        == jihad::firmware::HardwareConfigurationAssignmentMatch::Matched) {
        select_slot(slot, selection, first);
    } else if (second_match
               == jihad::firmware::HardwareConfigurationAssignmentMatch::Matched) {
        select_slot(slot, selection, second);
    } else {
        slot.selected = false;
        slot.configuration_error =
            first_match
                == jihad::firmware::HardwareConfigurationAssignmentMatch::TupleMismatch
            || first_match
                == jihad::firmware::HardwareConfigurationAssignmentMatch::InvalidConfiguration
            || second_match
                == jihad::firmware::HardwareConfigurationAssignmentMatch::TupleMismatch
            || second_match
                == jihad::firmware::HardwareConfigurationAssignmentMatch::InvalidConfiguration;
        slot.fail_reason = slot.configuration_error
            ? "hardware-assignment-mismatch" : "not-selected";
    }
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Bring-up.
//
// Per-IMU sequence (mirrors PX4's I2CSPIDriverBase::probe + init):
//   1. Ask the factory for the SPI bus.
//   2. If null, mark `bus_open=false` + fail_reason="spi-unavailable"
//      and skip — the voter slot stays inert (FaultedNoData), the
//      remaining 2-of-3 path is still safe to fly.
//   3. Construct the driver singleton pointing at the bus.
//   4. Call driver->init() (probe WHOAMI + soft-reset + configure).
//   5. On success, call the matching `attach_imu_*` hook. The hot-path
//      `imu_voter().vote()` immediately starts seeing valid samples.
//
// Per the SR-HW-IMU-VOTE-001 invariant the voter tolerates 2-of-3 —
// so this function returns success (`alive_count() >= 2`) even if
// one IMU fails. The caller (board_init.cpp) decides whether to refuse
// boot on `is_critical()` (< 2 alive).
// ─────────────────────────────────────────────────────────────────────
SensorBusInitReport sensor_buses_init_impl(
    SensorBusFactory* factory,
    const jihad::firmware::HardwareConfigurationManifestView*
        configuration_override,
    BoardRevisionIo* revision_io) noexcept
{
    if (factory == nullptr) {
        factory = &host_stub_factory();
    }
    g_callback_factory = factory;
    SensorBusInitReport rep{};
    const auto selection = configuration_override != nullptr
        ? jihad::firmware::resolve_hardware_configuration(
            *configuration_override, kBoardId, kBoardProfile)
        : jihad::firmware::active_hardware_configuration_selection(
            kBoardId, kBoardProfile);
    rep.configuration = selection.validation();
    const auto* manifest = configuration_override != nullptr
        ? configuration_override
        : (selection.is_authored()
            ? &jihad::firmware::active_hardware_configuration()
            : nullptr);
    const FmuModuleId authored_variant = manifest != nullptr
        ? parse_variant(manifest->board_variant_id)
        : FmuModuleId::Unknown;

    if (!selection.is_authored()) {
        rep.variant_validation =
            VariantValidationCode::LegacyNoAuthoredVariant;
        // Host/unit-test firmware may intentionally run without a durable
        // hardware manifest.  This is not an authored-assignment mismatch;
        // the ARM flight wrapper still rejects it before using hardware.
        rep.all_assignments_consumed = true;
        return rep;
    }
    if (authored_variant == FmuModuleId::Unknown) {
        rep.variant_validation = VariantValidationCode::MissingAuthoredVariant;
        rep.all_assignments_consumed = false;
        return rep;
    }
    if (revision_io == nullptr) {
        rep.variant_validation = VariantValidationCode::DetectionUnavailable;
        rep.all_assignments_consumed = false;
        return rep;
    }
    rep.physical_detection = detect_board_revision(*revision_io);
    if (!rep.physical_detection.ok()) {
        rep.variant_validation = VariantValidationCode::DetectionFailed;
        rep.all_assignments_consumed = false;
        return rep;
    }
    if (rep.physical_detection.fmu_module != authored_variant) {
        rep.variant_validation =
            VariantValidationCode::AuthoredPhysicalMismatch;
        rep.all_assignments_consumed = false;
        return rep;
    }
    if (!has_runtime_drivers(authored_variant)) {
        rep.variant_validation =
            VariantValidationCode::UnsupportedVariantDrivers;
        rep.all_assignments_consumed = false;
        return rep;
    }
    rep.variant_validation = VariantValidationCode::Match;

    if (authored_variant == FmuModuleId::V6X_8) {
        rep.all_assignments_consumed =
            selection.all_authored_assignments_consumed(kV8Assignments, 14U);
        select_slot(rep.imu_a, selection, kV8Spi1Assignment);
        select_slot(rep.imu_b, selection, kV8Spi2Assignment);
        select_slot(rep.imu_c, selection, kV8Spi3Assignment);
        select_slot(rep.baro, selection, kV8BaroAssignment);
    } else {
        rep.all_assignments_consumed =
            selection.all_authored_assignments_consumed(kV16Assignments, 13U);
        rep.imu_a.fail_reason = "not-present-on-v6x16";
        select_slot(rep.imu_b, selection, kV16Spi2Assignment);
        select_slot(rep.imu_c, selection, kV16Spi3Assignment);
        select_slot(rep.baro, selection, kV16BaroAssignment);
    }
    select_slot(rep.mag, selection, kMagAssignment);
    select_alternative_slot(
        rep.gps, selection, kUbxGpsAssignment, kNavDataGpsAssignment);
    select_alternative_slot(
        rep.power_monitor, selection,
        kIna226PowerAssignment, kIna228PowerAssignment);
    select_slot(rep.battery_bms, selection, kBmsAssignment);
    select_slot(rep.seeker, selection, kSeekerAssignment);
    select_slot(rep.servo_pwm, selection, kServoPwmAssignment);
    select_slot(rep.servo_can, selection, kServoCanAssignment);
    select_slot(rep.telemetry, selection, kTelemetryAssignment);
    if (rep.servo_pwm.selected && rep.servo_can.selected) {
        rep.servo_pwm.configuration_error = true;
        rep.servo_can.configuration_error = true;
        rep.servo_pwm.fail_reason = "multiple-primary-servo-transports";
        rep.servo_can.fail_reason = "multiple-primary-servo-transports";
        rep.all_assignments_consumed = false;
        return rep;
    }

    // ── IMU A: V6X_8 SPI1 + ICM-45686 ───────────────────────────────
    if (rep.imu_a.selected) {
        auto* spi = factory->open_bus(SpiBus::Spi1Sensor);
        rep.imu_a.bus_open = (spi != nullptr);
        if (spi == nullptr) {
            rep.imu_a.fail_reason = "spi1-unavailable";
        } else if (imu_a_attached()) {
            rep.imu_a.driver_init_ok = true;
            rep.imu_a.attached       = true;
            rep.imu_a.fail_reason    = "already-attached";
        } else {
            auto* drv = icm45686_a_singleton(spi);
            const auto st = drv->init();
            if (st == jihad::hal::HalStatus::OK) {
                attach_imu_a(drv);
                rep.imu_a.driver_init_ok = true;
                rep.imu_a.attached       = true;
            } else {
                rep.imu_a.fail_reason = "icm45686-spi1-init-failed";
            }
        }
    }

    // ── IMU B: SPI2, selected by the detected FMU-module revision ────
    if (rep.imu_b.selected) {
        auto* spi = factory->open_bus(SpiBus::Spi2Sensor);
        rep.imu_b.bus_open = (spi != nullptr);
        if (spi == nullptr) {
            rep.imu_b.fail_reason = "spi2-unavailable";
        } else if (imu_b_attached()) {
            rep.imu_b.driver_init_ok = true;
            rep.imu_b.attached       = true;
            rep.imu_b.fail_reason    = "already-attached";
        } else {
            jihad::hal::IIMU* drv = nullptr;
            jihad::hal::HalStatus st = jihad::hal::HalStatus::NOT_SUPPORTED;
            if (authored_variant == FmuModuleId::V6X_8) {
                auto* typed = icm45686_b_singleton(spi);
                drv = typed;
                st = typed->init();
            } else {
                auto* typed = icm42688p_singleton(spi);
                drv = typed;
                st = typed->init();
            }
            if (st == jihad::hal::HalStatus::OK) {
                attach_imu_b(drv);
                rep.imu_b.driver_init_ok = true;
                rep.imu_b.attached       = true;
            } else {
                rep.imu_b.fail_reason = authored_variant == FmuModuleId::V6X_8
                    ? "icm45686-spi2-init-failed"
                    : "icm42688p-spi2-init-failed";
            }
        }
    }

    // ── IMU C: SPI3 ICM-45686 (V8) or BMI088 dual-CS (V16) ──────────
    if (rep.imu_c.selected) {
        auto* sensor_spi = factory->open_bus(SpiBus::Spi3Sensor);
        auto* gyro_spi = authored_variant == FmuModuleId::V6X_16
            ? factory->open_bus(SpiBus::Spi3Bmi088Gyro)
            : sensor_spi;
        rep.imu_c.bus_open = sensor_spi != nullptr && gyro_spi != nullptr;
        if (!rep.imu_c.bus_open) {
            rep.imu_c.fail_reason = "spi3-unavailable";
        } else if (imu_c_attached()) {
            rep.imu_c.driver_init_ok = true;
            rep.imu_c.attached       = true;
            rep.imu_c.fail_reason    = "already-attached";
        } else {
            jihad::hal::IIMU* drv = nullptr;
            jihad::hal::HalStatus st = jihad::hal::HalStatus::NOT_SUPPORTED;
            if (authored_variant == FmuModuleId::V6X_8) {
                auto* typed = icm45686_c_singleton(sensor_spi);
                drv = typed;
                st = typed->init();
            } else {
                auto* typed = bmi088_singleton(sensor_spi, gyro_spi);
                drv = typed;
                st = typed->init();
            }
            if (st == jihad::hal::HalStatus::OK) {
                attach_imu_c(drv);
                rep.imu_c.driver_init_ok = true;
                rep.imu_c.attached       = true;
            } else {
                rep.imu_c.fail_reason = authored_variant == FmuModuleId::V6X_8
                    ? "icm45686-spi3-init-failed"
                    : "bmi088-spi3-init-failed";
            }
        }
    }

    // Internal I2C4 devices are part of the detected FMU module. They are
    // selected from the same immutable variant table as the IMUs.
    jihad::hal::II2c* internal_i2c = nullptr;
    if (rep.baro.selected || rep.mag.selected) {
        internal_i2c = factory->open_i2c(I2cBus::I2c4InternalSensors);
        const bool opened = open_i2c(
            internal_i2c, "I2C4:PIXHAWK-INTERNAL", 400'000U);
        if (rep.baro.selected) rep.baro.bus_open = opened;
        if (rep.mag.selected) rep.mag.bus_open = opened;
    }
    if (rep.baro.selected) {
        if (!rep.baro.bus_open) {
            rep.baro.fail_reason = "i2c4-baro-unavailable";
        } else {
            jihad::hal::IBaro* driver = nullptr;
            jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_SUPPORTED;
            if (authored_variant == FmuModuleId::V6X_8) {
                auto* typed = icp201_singleton(internal_i2c);
                driver = typed;
                status = typed->init();
            } else {
                auto* typed = bmp388_singleton(internal_i2c, factory);
                driver = typed;
                status = typed->init();
            }
            if (status == jihad::hal::HalStatus::OK) {
                attach_primary_baro(driver);
            }
            mark_init_result(rep.baro, status, "internal-baro-init-failed");
        }
    }
    if (rep.mag.selected) {
        if (!rep.mag.bus_open) {
            rep.mag.fail_reason = "i2c4-bmm150-unavailable";
        } else {
            auto* driver = bmm150_singleton(internal_i2c, factory);
            const auto status = driver->init();
            if (status == jihad::hal::HalStatus::OK) {
                attach_primary_mag(driver);
            }
            mark_init_result(rep.mag, status, "bmm150-init-failed");
        }
    }

    if (rep.gps.selected) {
        auto* serial = factory->open_uart(UartBus::Usart1Gps);
        rep.gps.bus_open = serial != nullptr;
        if (serial == nullptr) {
            rep.gps.fail_reason = "usart1-gps-unavailable";
        } else {
            jihad::hal::IGPS* driver = nullptr;
            jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_SUPPORTED;
            if (selection.selects_driver(kUbxDriver)) {
                auto* typed = ubx_singleton(serial, factory);
                driver = typed;
                status = typed->init();
            } else {
                auto* typed = navdata_singleton(serial, factory);
                driver = typed;
                status = typed->init();
            }
            if (status == jihad::hal::HalStatus::OK) {
                attach_primary_gps(driver);
            }
            mark_init_result(rep.gps, status, "gps-driver-init-failed");
        }
    }

    jihad::hal::II2c* external_power_i2c = nullptr;
    if (rep.power_monitor.selected || rep.battery_bms.selected) {
        external_power_i2c = factory->open_i2c(I2cBus::I2c1ExternalPower);
        const bool opened = open_i2c(
            external_power_i2c, "I2C1:EXTERNAL-POWER", 100'000U);
        if (rep.power_monitor.selected) rep.power_monitor.bus_open = opened;
        if (rep.battery_bms.selected) rep.battery_bms.bus_open = opened;
    }
    if (rep.power_monitor.selected) {
        if (!rep.power_monitor.bus_open) {
            rep.power_monitor.fail_reason = "i2c1-power-monitor-unavailable";
        } else {
            jihad::hal::IPower* driver = nullptr;
            jihad::hal::HalStatus status =
                jihad::hal::HalStatus::NOT_SUPPORTED;
            if (selection.selects_driver(kIna226Driver)) {
                auto* typed = ina226_singleton(external_power_i2c);
                driver = typed;
                status = typed->init();
            } else {
                auto* typed = ina228_singleton(external_power_i2c);
                driver = typed;
                status = typed->init();
            }
            if (status == jihad::hal::HalStatus::OK) {
                attach_brownout_power_source(driver);
            }
            mark_init_result(
                rep.power_monitor, status, "power-monitor-init-failed");
        }
    }
    if (rep.battery_bms.selected) {
        if (!rep.battery_bms.bus_open) {
            rep.battery_bms.fail_reason = "smbus-bq40z80-unavailable";
        } else {
            auto* driver = bq40z80_singleton(external_power_i2c);
            mark_init_result(
                rep.battery_bms, driver->init(), "bq40z80-init-failed");
        }
    }

    if (rep.seeker.selected) {
        auto* serial = factory->open_uart(UartBus::Uart8Seeker);
        rep.seeker.bus_open = serial != nullptr;
        jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_INITIALIZED;
        if (serial != nullptr) {
            const jihad::hal::SerialConfig config{
                115'200U, 8U, jihad::hal::Parity::NONE,
                jihad::hal::StopBits::ONE, false};
            status = serial->open("UART8:SEEKER", config);
            if (status == jihad::hal::HalStatus::OK) {
                attach_seeker_serial(serial);
            }
        }
        mark_init_result(rep.seeker, status, "uart8-seeker-init-failed");
    }

    if (rep.servo_pwm.selected) {
        auto* pwm = factory->open_pwm();
        rep.servo_pwm.bus_open = pwm != nullptr;
        const auto status = pwm == nullptr
            ? jihad::hal::HalStatus::NOT_INITIALIZED
            : pwm_servo_singleton(pwm)->init();
        if (status == jihad::hal::HalStatus::OK) {
            attach_primary_servo(pwm_servo_singleton(pwm));
        }
        mark_init_result(rep.servo_pwm, status, "pwm-servo-init-failed");
    }

    if (rep.servo_can.selected) {
        auto* can = factory->open_can(CanBus::Fdcan1Servo);
        rep.servo_can.bus_open = can != nullptr;
        jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_INITIALIZED;
        if (can != nullptr) {
            status = can->init(jihad::drivers::xqpower_can::DEFAULT_BITRATE);
            if (status == jihad::hal::HalStatus::OK) {
                auto* driver = can_servo_singleton(can);
                status = driver->init();
                if (status == jihad::hal::HalStatus::OK) {
                    attach_primary_servo(driver);
                }
            }
        }
        mark_init_result(rep.servo_can, status, "xqpower-can-init-failed");
    }

    if (rep.telemetry.selected) {
        auto* serial = factory->open_uart(UartBus::Uart7Telemetry);
        rep.telemetry.bus_open = serial != nullptr;
        jihad::hal::HalStatus status = jihad::hal::HalStatus::NOT_INITIALIZED;
        if (serial != nullptr) {
            auto* driver = rfd900x_singleton(serial, factory);
            status = driver->init();
            if (status == jihad::hal::HalStatus::OK) {
                install_uart_telemetry_writer(&telemetry_send_bridge, driver);
            }
        }
        mark_init_result(rep.telemetry, status, "rfd900x-init-failed");
    }

    return rep;
}

const char* variant_validation_code_name(VariantValidationCode code) noexcept {
    switch (code) {
        case VariantValidationCode::LegacyNoAuthoredVariant:
            return "legacy-no-authored-variant";
        case VariantValidationCode::Match: return "match";
        case VariantValidationCode::MissingAuthoredVariant:
            return "missing-authored-variant";
        case VariantValidationCode::DetectionUnavailable:
            return "detection-unavailable";
        case VariantValidationCode::DetectionFailed: return "detection-failed";
        case VariantValidationCode::AuthoredPhysicalMismatch:
            return "authored-physical-mismatch";
        case VariantValidationCode::UnsupportedVariantDrivers:
            return "unsupported-variant-drivers";
    }
    return "unknown";
}

}  // namespace jihad::boards::pixhawk_6x
