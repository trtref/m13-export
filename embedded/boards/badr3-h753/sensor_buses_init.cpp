// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/sensor_buses_init.cpp
// @req SR-HW-BADR3-SENSOR-BUS-001
//
// Badr3 H753 confirmed peripheral factory. See sensor_buses_init.hpp for
// the contract and honest scope.

#include "sensor_buses_init.hpp"

#include "drivers/baro/bmp388/bmp388_bus.hpp"
#include "drivers/baro/bmp388/bmp388_driver.hpp"
#include "drivers/power/ina228/ina228_driver.hpp"
#include "drivers/storage/fm25v05/fm25v05_driver.hpp"
#include "hal/hal_types.hpp"
#include "pin_map.hpp"

namespace jihad::boards::badr3_h753 {

namespace {

constexpr char kBoardId[] = "board/badr3-h753";
constexpr char kBoardProfile[] = "mcu";

constexpr char kFm25v05Driver[] = "driver/drivers_storage_fm25v05";
constexpr char kFm25v05Endpoint[] = "endpoint/badr3-h753/config_fram";
constexpr char kIna228Driver[] = "driver/drivers_power_ina228";
constexpr char kIna228Endpoint[] = "endpoint/badr3-h753/power_monitor";
constexpr char kBmp388Driver[] = "driver/drivers_baro_bmp388";
constexpr char kBmp388Endpoint[] = "endpoint/badr3-h753/baro";
constexpr const char* kFm25v05Pins[] = {"CS=PG7"};
constexpr const char* kIna228Pins[] = {"0x40"};
constexpr const char* kBmp388Pins[] = {"0x76"};
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kFm25v05Assignment {
        kFm25v05Driver, kFm25v05Endpoint, "spi", "SPI5", nullptr,
        nullptr, {kFm25v05Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kIna228Assignment {
        kIna228Driver, kIna228Endpoint, "i2c", "I2C1", "0x40",
        nullptr, {kIna228Pins, 1U},
    };
constexpr jihad::firmware::HardwareConfigurationAssignmentSpec
    kBmp388Assignment {
        kBmp388Driver, kBmp388Endpoint, "i2c", "I2C2", "0x76",
        nullptr, {kBmp388Pins, 1U},
    };
constexpr const jihad::firmware::HardwareConfigurationAssignmentSpec*
    kSupportedAssignments[] = {
        &kFm25v05Assignment,
        &kIna228Assignment,
        &kBmp388Assignment,
    };

class HostStubFactory final : public SensorBusFactory {
public:
    jihad::hal::ISpi* open_spi(SpiBus /*bus*/) noexcept override {
        return nullptr;
    }

    jihad::hal::II2c* open_i2c(I2cBus /*bus*/) noexcept override {
        return nullptr;
    }
};

class RebindableSpi final : public jihad::hal::ISpi {
public:
    void bind(jihad::hal::ISpi* target) noexcept { target_ = target; }

    jihad::hal::HalStatus open(const char* device,
                               jihad::hal::SpiMode mode,
                               uint32_t hz,
                               uint8_t bits_per_word) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->open(device, mode, hz, bits_per_word);
    }

    jihad::hal::HalStatus close() override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->close();
    }

    jihad::hal::HalStatus transfer(const uint8_t* tx,
                                   uint8_t* rx,
                                   std::size_t len) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->transfer(tx, rx, len);
    }

    jihad::hal::HalStatus assert_cs() override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->assert_cs();
    }

    jihad::hal::HalStatus release_cs() override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->release_cs();
    }

    bool is_open() const override {
        return target_ != nullptr && target_->is_open();
    }

    const char* name() const override {
        return (target_ != nullptr) ? target_->name() : "badr3-unbound-spi";
    }

private:
    jihad::hal::ISpi* target_ {nullptr};
};

class RebindableI2c final : public jihad::hal::II2c {
public:
    void bind(jihad::hal::II2c* target) noexcept { target_ = target; }

    jihad::hal::HalStatus open(const char* device, uint32_t hz) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->open(device, hz);
    }

    jihad::hal::HalStatus close() override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->close();
    }

    jihad::hal::HalStatus set_slave(uint8_t addr) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->set_slave(addr);
    }

    jihad::hal::HalStatus read_register(uint8_t reg,
                                        uint8_t* buf,
                                        std::size_t len) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->read_register(reg, buf, len);
    }

    jihad::hal::HalStatus write_register(uint8_t reg,
                                         const uint8_t* buf,
                                         std::size_t len) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->write_register(reg, buf, len);
    }

    jihad::hal::HalStatus write_raw(const uint8_t* tx,
                                    std::size_t len) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->write_raw(tx, len);
    }

    jihad::hal::HalStatus read_raw(uint8_t* rx,
                                   std::size_t len) override {
        if (target_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
        return target_->read_raw(rx, len);
    }

    bool is_open() const override {
        return target_ != nullptr && target_->is_open();
    }

    const char* name() const override {
        return (target_ != nullptr) ? target_->name() : "badr3-unbound-i2c";
    }

private:
    jihad::hal::II2c* target_ {nullptr};
};

HostStubFactory& host_stub_factory() noexcept {
    static HostStubFactory f;
    return f;
}

RebindableSpi& spi5_adapter() noexcept {
    static RebindableSpi bus;
    return bus;
}

RebindableI2c& i2c1_adapter() noexcept {
    static RebindableI2c bus;
    return bus;
}

RebindableI2c& i2c2_adapter() noexcept {
    static RebindableI2c bus;
    return bus;
}

jihad::drivers::fm25v05::Fm25v05Driver* fram_singleton(
    jihad::hal::ISpi* spi) noexcept
{
    static jihad::drivers::fm25v05::Fm25v05Config cfg{};
    spi5_adapter().bind(spi);
    cfg.spi = &spi5_adapter();
    static jihad::drivers::fm25v05::Fm25v05Driver drv{cfg};
    return &drv;
}

jihad::drivers::ina228::Ina228Driver* ina228_singleton(
    jihad::hal::II2c* i2c) noexcept
{
    i2c1_adapter().bind(i2c);
    static jihad::drivers::ina228::Ina228Config cfg{};
    cfg.i2c_address = I2C1_INA228_ADDR;
    cfg.rail_name = "badr3-main-rail";
    static jihad::drivers::ina228::Ina228Driver drv{&i2c1_adapter(), cfg};
    return &drv;
}

jihad::drivers::bmp388::Bmp388Driver* bmp388_singleton(
    jihad::hal::II2c* i2c) noexcept
{
    i2c2_adapter().bind(i2c);
    static jihad::drivers::bmp388::Bmp388I2cBus bus{&i2c2_adapter(), I2C2_BMP388_ADDR};
    static jihad::drivers::bmp388::Bmp388Config cfg{};
    cfg.bus = &bus;
    static jihad::drivers::bmp388::Bmp388Driver drv{cfg};
    return &drv;
}

bool open_spi(jihad::hal::ISpi* spi,
              const char* device,
              jihad::hal::SpiMode mode,
              uint32_t hz) noexcept
{
    if (spi == nullptr) {
        return false;
    }
    return spi->open(device, mode, hz, 8) == jihad::hal::HalStatus::OK;
}

bool open_i2c(jihad::hal::II2c* i2c,
              const char* device,
              uint32_t hz) noexcept
{
    if (i2c == nullptr) {
        return false;
    }
    return i2c->open(device, hz) == jihad::hal::HalStatus::OK;
}

void mark_present(SensorSlotStatus& slot) noexcept {
    slot.driver_present = true;
    slot.fail_reason = "driver-constructed";
}

void select_slot(
    SensorSlotStatus& slot,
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

}  // namespace

SensorBusInitReport sensor_buses_init_impl(
    SensorBusFactory* factory,
    BoardPeripherals* out_peripherals,
    const jihad::firmware::HardwareConfigurationManifestView*
        configuration_override) noexcept
{
    if (out_peripherals != nullptr) {
        *out_peripherals = BoardPeripherals{};
    }
    if (factory == nullptr) {
        factory = &host_stub_factory();
    }

    SensorBusInitReport rep{};
    const auto selection = configuration_override != nullptr
        ? jihad::firmware::resolve_hardware_configuration(
            *configuration_override, kBoardId, kBoardProfile)
        : jihad::firmware::active_hardware_configuration_selection(
            kBoardId, kBoardProfile);
    rep.configuration = selection.validation();
    rep.all_assignments_consumed =
        selection.all_authored_assignments_consumed(
            kSupportedAssignments, 3U);
    select_slot(rep.config_store, selection, kFm25v05Assignment);
    select_slot(rep.power_monitor, selection, kIna228Assignment);
    select_slot(rep.baro, selection, kBmp388Assignment);

    // Config store: FM25V05 FRAM on SPI5, CS PG7.
    if (rep.config_store.selected) {
        auto* spi = factory->open_spi(SpiBus::Spi5_ConfigFram);
        rep.config_store.bus_open =
            open_spi(spi, "SPI5:FM25V05", jihad::hal::SpiMode::MODE_0, 10'000'000u);
        if (!rep.config_store.bus_open) {
            rep.config_store.fail_reason = "spi5-fm25v05-unavailable";
        } else {
            if (out_peripherals != nullptr) {
                out_peripherals->config_store = fram_singleton(spi);
            }
            mark_present(rep.config_store);
        }
    }

    // Power monitor: INA228 on I2C1.
    if (rep.power_monitor.selected) {
        auto* i2c = factory->open_i2c(I2cBus::I2c1_PowerMonitor);
        rep.power_monitor.bus_open = open_i2c(i2c, "I2C1:INA228", 400'000u);
        if (!rep.power_monitor.bus_open) {
            rep.power_monitor.fail_reason = "i2c1-ina228-unavailable";
        } else {
            if (out_peripherals != nullptr) {
                out_peripherals->power_monitor = ina228_singleton(i2c);
            }
            mark_present(rep.power_monitor);
        }
    }

    // Barometer: BMP388 on I2C2.
    if (rep.baro.selected) {
        auto* i2c = factory->open_i2c(I2cBus::I2c2_Baro);
        rep.baro.bus_open = open_i2c(i2c, "I2C2:BMP388", 400'000u);
        if (!rep.baro.bus_open) {
            rep.baro.fail_reason = "i2c2-bmp388-unavailable";
        } else {
            if (out_peripherals != nullptr) {
                out_peripherals->baro = bmp388_singleton(i2c);
            }
            mark_present(rep.baro);
        }
    }

    return rep;
}

}  // namespace jihad::boards::badr3_h753
