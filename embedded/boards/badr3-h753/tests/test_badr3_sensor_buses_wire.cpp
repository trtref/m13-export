// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/badr3-h753/tests/test_badr3_sensor_buses_wire.cpp
// @req SR-HW-BADR3-SENSOR-BUS-001
//
// Host-side structural wiring proof for Badr3 H753 confirmed peripherals.
// Individual chip protocols are covered by the driver suites; this file
// locks the board layer: factory -> SPI5/I2C1/I2C2 -> BoardPeripherals.

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <cstring>

#include "boards/badr3-h753/board_init.hpp"
#include "boards/badr3-h753/sensor_buses_init.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_spi.hpp"

namespace brd = jihad::boards::badr3_h753;

namespace jihad::boards::badr3_h753 {
extern void set_sensor_bus_factory(SensorBusFactory* f) noexcept;
extern const SensorBusInitReport& last_sensor_bus_report() noexcept;
}  // namespace jihad::boards::badr3_h753

namespace {

class StubSpi final : public jihad::hal::ISpi {
public:
    jihad::hal::HalStatus open(const char*, jihad::hal::SpiMode,
                               uint32_t, uint8_t) override {
        open_ = true;
        ++open_calls;
        return open_status;
    }

    jihad::hal::HalStatus close() override {
        open_ = false;
        return jihad::hal::HalStatus::OK;
    }

    jihad::hal::HalStatus transfer(const uint8_t*, uint8_t* rx,
                                   std::size_t len) override {
        if (rx != nullptr) {
            std::memset(rx, 0, len);
        }
        return jihad::hal::HalStatus::OK;
    }

    jihad::hal::HalStatus assert_cs() override { return jihad::hal::HalStatus::OK; }
    jihad::hal::HalStatus release_cs() override { return jihad::hal::HalStatus::OK; }
    bool is_open() const override { return open_; }
    const char* name() const override { return "stub-spi"; }

    jihad::hal::HalStatus open_status {jihad::hal::HalStatus::OK};
    int open_calls {0};

private:
    bool open_ {false};
};

class StubI2c final : public jihad::hal::II2c {
public:
    jihad::hal::HalStatus open(const char*, uint32_t) override {
        open_ = true;
        ++open_calls;
        return open_status;
    }

    jihad::hal::HalStatus close() override {
        open_ = false;
        return jihad::hal::HalStatus::OK;
    }

    jihad::hal::HalStatus set_slave(uint8_t addr) override {
        slave_ = addr;
        return jihad::hal::HalStatus::OK;
    }

    jihad::hal::HalStatus read_register(uint8_t, uint8_t* buf, std::size_t len) override {
        if (buf != nullptr) {
            std::memset(buf, 0, len);
        }
        return jihad::hal::HalStatus::OK;
    }

    jihad::hal::HalStatus write_register(uint8_t, const uint8_t*, std::size_t) override {
        return jihad::hal::HalStatus::OK;
    }

    bool is_open() const override { return open_; }
    const char* name() const override { return "stub-i2c"; }
    uint8_t slave() const noexcept { return slave_; }

    jihad::hal::HalStatus open_status {jihad::hal::HalStatus::OK};
    int open_calls {0};

private:
    bool open_ {false};
    uint8_t slave_ {0};
};

class FullFactory : public brd::SensorBusFactory {
public:
    jihad::hal::ISpi* open_spi(brd::SpiBus bus) noexcept override {
        switch (bus) {
        case brd::SpiBus::Spi5_ConfigFram:
            return &spi5_;
        }
        return nullptr;
    }

    jihad::hal::II2c* open_i2c(brd::I2cBus bus) noexcept override {
        switch (bus) {
        case brd::I2cBus::I2c1_PowerMonitor:
            return &i2c1_;
        case brd::I2cBus::I2c2_Baro:
            return &i2c2_;
        }
        return nullptr;
    }

    StubSpi spi5_;
    StubI2c i2c1_;
    StubI2c i2c2_;
};

class NoFramFactory final : public FullFactory {
public:
    jihad::hal::ISpi* open_spi(brd::SpiBus) noexcept override {
        return nullptr;
    }
};

constexpr char kDigest[] =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
constexpr char kManifestJson[] = "{}";
constexpr const char* kIna228OnlyDrivers[] = {
    "driver/drivers_power_ina228",
};
constexpr const char* kIna228OnlyEndpoints[] = {
    "endpoint/badr3-h753/power_monitor",
};
constexpr const char* kIna228Pins[] = {"0x40"};
constexpr jihad::firmware::HardwareConfigurationAssignmentView
    kIna228OnlyAssignments[] = {
        {
            "power-monitor",
            "driver/drivers_power_ina228",
            "endpoint/badr3-h753/power_monitor",
            "i2c",
            "I2C1",
            "0x40",
            nullptr,
            nullptr,
            nullptr,
            {kIna228Pins, 1U},
        },
    };

jihad::firmware::HardwareConfigurationManifestView ina228_only_manifest(
    const char* board_id = "board/badr3-h753") noexcept
{
    return {
        true,
        "badr3-selective-test",
        1U,
        kDigest,
        kDigest,
        kDigest,
        board_id,
        "mcu",
        kManifestJson,
        sizeof(kManifestJson) - 1U,
        {nullptr, 0U},
        {kIna228OnlyDrivers, 1U},
        {nullptr, 0U},
        {kIna228OnlyEndpoints, 1U},
        {kIna228OnlyAssignments, 1U},
    };
}

void reset_board_state() {
    brd::set_sensor_bus_factory(nullptr);
    brd::attach_brownout_power_source(nullptr);
}

class Badr3SensorBusesWire : public ::testing::Test {
protected:
    void SetUp() override { reset_board_state(); }
    void TearDown() override { reset_board_state(); }
};

}  // namespace

TEST_F(Badr3SensorBusesWire, NullFactoryReportsConfirmedBusesUnavailable) {
    brd::BoardPeripherals out{};
    const auto rep = brd::sensor_buses_init_impl(nullptr, &out);
    EXPECT_FALSE(rep.config_store.bus_open);
    EXPECT_FALSE(rep.power_monitor.bus_open);
    EXPECT_FALSE(rep.baro.bus_open);
    EXPECT_STREQ(rep.config_store.fail_reason, "spi5-fm25v05-unavailable");
    EXPECT_STREQ(rep.power_monitor.fail_reason, "i2c1-ina228-unavailable");
    EXPECT_STREQ(rep.baro.fail_reason, "i2c2-bmp388-unavailable");
    EXPECT_EQ(rep.constructed_driver_count(), 0);
    EXPECT_EQ(out.config_store, nullptr);
    EXPECT_EQ(out.power_monitor, nullptr);
    EXPECT_EQ(out.baro, nullptr);
}

TEST_F(Badr3SensorBusesWire, FullFactoryConstructsConfirmedDrivers) {
    FullFactory factory;
    brd::BoardPeripherals out{};
    const auto rep = brd::sensor_buses_init_impl(&factory, &out);

    EXPECT_TRUE(rep.config_store.bus_open);
    EXPECT_TRUE(rep.power_monitor.bus_open);
    EXPECT_TRUE(rep.baro.bus_open);
    EXPECT_EQ(rep.constructed_driver_count(), 3);
    EXPECT_NE(out.config_store, nullptr);
    EXPECT_NE(out.power_monitor, nullptr);
    EXPECT_NE(out.baro, nullptr);
    EXPECT_EQ(factory.spi5_.open_calls, 1);
    EXPECT_EQ(factory.i2c1_.open_calls, 1);
    EXPECT_EQ(factory.i2c2_.open_calls, 1);
}

TEST_F(Badr3SensorBusesWire, PartialFactoryLeavesMissingSlotExplicit) {
    NoFramFactory factory;
    brd::BoardPeripherals out{};
    const auto rep = brd::sensor_buses_init_impl(&factory, &out);

    EXPECT_FALSE(rep.config_store.bus_open);
    EXPECT_TRUE(rep.power_monitor.bus_open);
    EXPECT_TRUE(rep.baro.bus_open);
    EXPECT_STREQ(rep.config_store.fail_reason, "spi5-fm25v05-unavailable");
    EXPECT_EQ(out.config_store, nullptr);
    EXPECT_NE(out.power_monitor, nullptr);
    EXPECT_NE(out.baro, nullptr);
}

TEST_F(Badr3SensorBusesWire, NoArgBoardInitUsesInstalledFactory) {
    FullFactory factory;
    brd::set_sensor_bus_factory(&factory);

    EXPECT_EQ(brd::board_init(), 0);
    const auto& rep = brd::last_sensor_bus_report();
    EXPECT_TRUE(rep.config_store.bus_open);
    EXPECT_TRUE(rep.power_monitor.bus_open);
    EXPECT_TRUE(rep.baro.bus_open);
    EXPECT_EQ(rep.constructed_driver_count(), 3);
}

TEST_F(Badr3SensorBusesWire, AutoConstructedDriverFailuresAreNonFatal) {
    FullFactory factory;
    brd::set_sensor_bus_factory(&factory);

    EXPECT_EQ(brd::board_init(), 0);
    const auto& report = brd::board_init_report();
    EXPECT_TRUE(report.foundation_ok);
    EXPECT_FALSE(report.config_store_ready);
    EXPECT_FALSE(report.power_monitor_ready);
    EXPECT_FALSE(report.baro_ready);

    const auto& sensor = brd::last_sensor_bus_report();
    EXPECT_TRUE(sensor.config_store.driver_present);
    EXPECT_TRUE(sensor.power_monitor.driver_present);
    EXPECT_TRUE(sensor.baro.driver_present);
    EXPECT_FALSE(sensor.config_store.driver_init_ok);
    EXPECT_FALSE(sensor.power_monitor.driver_init_ok);
    EXPECT_FALSE(sensor.baro.driver_init_ok);
}

TEST_F(Badr3SensorBusesWire, InjectedDepsDoNotRunAutoFactory) {
    FullFactory factory;
    brd::set_sensor_bus_factory(&factory);

    brd::BoardPeripherals deps{};
    EXPECT_EQ(brd::board_init(deps), 0);
    EXPECT_EQ(factory.spi5_.open_calls, 0);
    EXPECT_EQ(factory.i2c1_.open_calls, 0);
    EXPECT_EQ(factory.i2c2_.open_calls, 0);
    EXPECT_EQ(brd::last_sensor_bus_report().constructed_driver_count(), 0);
}

TEST_F(Badr3SensorBusesWire, AuthoredManifestConstructsOnlySelectedDriverEndpoint) {
    FullFactory factory;
    brd::BoardPeripherals out{};
    const auto manifest = ina228_only_manifest();
    const auto rep = brd::sensor_buses_init_impl(&factory, &out, &manifest);

    EXPECT_TRUE(rep.configuration.is_ready());
    EXPECT_FALSE(rep.config_store.selected);
    EXPECT_TRUE(rep.power_monitor.selected);
    EXPECT_FALSE(rep.baro.selected);
    EXPECT_STREQ(rep.power_monitor.component_instance_id, "power-monitor");
    EXPECT_EQ(factory.spi5_.open_calls, 0);
    EXPECT_EQ(factory.i2c1_.open_calls, 1);
    EXPECT_EQ(factory.i2c2_.open_calls, 0);
    EXPECT_EQ(out.config_store, nullptr);
    EXPECT_NE(out.power_monitor, nullptr);
    EXPECT_EQ(out.baro, nullptr);
    EXPECT_STREQ(rep.config_store.fail_reason, "not-selected");
    EXPECT_STREQ(rep.baro.fail_reason, "not-selected");
    EXPECT_FALSE(rep.is_critical());
}

TEST_F(Badr3SensorBusesWire, AuthoredTuplePinMismatchConstructsNothingAndFailsClosed) {
    FullFactory factory;
    brd::BoardPeripherals out{};
    constexpr const char* kWrongPins[] = {"0x41"};
    auto assignment = kIna228OnlyAssignments[0];
    assignment.pin_aliases = {kWrongPins, 1U};
    auto manifest = ina228_only_manifest();
    manifest.assignments = {&assignment, 1U};
    const auto rep = brd::sensor_buses_init_impl(&factory, &out, &manifest);

    EXPECT_TRUE(rep.configuration.is_ready());
    EXPECT_FALSE(rep.power_monitor.selected);
    EXPECT_TRUE(rep.power_monitor.configuration_error);
    EXPECT_STREQ(rep.power_monitor.component_instance_id, "");
    EXPECT_STREQ(rep.power_monitor.fail_reason,
                 "hardware-assignment-mismatch");
    EXPECT_EQ(factory.spi5_.open_calls, 0);
    EXPECT_EQ(factory.i2c1_.open_calls, 0);
    EXPECT_EQ(factory.i2c2_.open_calls, 0);
    EXPECT_EQ(out.config_store, nullptr);
    EXPECT_EQ(out.power_monitor, nullptr);
    EXPECT_EQ(out.baro, nullptr);
    EXPECT_TRUE(rep.has_configuration_error());
    EXPECT_TRUE(rep.is_critical());
}

TEST_F(Badr3SensorBusesWire, AuthoredBoardMismatchConstructsNothingAndFailsClosed) {
    FullFactory factory;
    brd::BoardPeripherals out{};
    const auto manifest = ina228_only_manifest("board/pixhawk-6x");
    const auto rep = brd::sensor_buses_init_impl(&factory, &out, &manifest);

    EXPECT_EQ(
        rep.configuration.code,
        jihad::firmware::HardwareConfigurationValidationCode::BoardMismatch);
    EXPECT_EQ(factory.spi5_.open_calls, 0);
    EXPECT_EQ(factory.i2c1_.open_calls, 0);
    EXPECT_EQ(factory.i2c2_.open_calls, 0);
    EXPECT_EQ(out.config_store, nullptr);
    EXPECT_EQ(out.power_monitor, nullptr);
    EXPECT_EQ(out.baro, nullptr);
    EXPECT_TRUE(rep.is_critical());
}

TEST_F(Badr3SensorBusesWire, CleanReportIsNonCriticalDraftBoard) {
    brd::SensorBusInitReport rep{};
    EXPECT_EQ(rep.constructed_driver_count(), 0);
    EXPECT_EQ(rep.attached_driver_count(), 0);
    EXPECT_FALSE(rep.is_critical());
    EXPECT_FALSE(rep.is_degraded());
}
