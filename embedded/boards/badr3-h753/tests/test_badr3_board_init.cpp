/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/badr3-h753/tests/test_badr3_board_init.cpp
// @req SR-BRD-BADR3-H753-001 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
//      SR-DRV-PYRO-001
//
// Integration smoke-test for the Badr3 H753 boot sequence
// (embedded/boards/badr3-h753/board_init.cpp, J-R2.1-BADR3.6).
//
// Scope:
//   * Foundation boots on host (clock + flight_boot[IWDG+MPU+fault] +
//     brown-out scaffold) → board_init() == 0, idempotent.
//   * Fault-dump singleton bound + persist callback registered (proves
//     the flight_boot closure executes).
//   * Injected application drivers are wired: config store init'd, power
//     monitor init'd + attached to brown-out, pyro driven SAFE at boot.
//   * Pyro safety: a pyro driver that can't be confirmed disarmed is FATAL.
//
// Underlying primitives (IWDG / MPU / fault dump / flight_boot) are tested
// in their own suites — this only validates the BOARD wire-up.

#include <gtest/gtest.h>

#include <cstdint>

#include "boards/badr3-h753/board_init.hpp"
#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_power.hpp"
#include "hal/i_pyro.hpp"
#include "hal/i_storage.hpp"
#include "jihad/runtime/flight_boot.hpp"

namespace brd = jihad::boards::badr3_h753;
namespace fd  = jihad::drivers::fault;
namespace rt  = jihad::runtime;
using jihad::hal::HalStatus;

namespace {

// RAII — save/restore the global fault-persist binding so tests are
// order-independent (mirrors the micoair/pixhawk integration tests).
class FaultPersistState {
public:
    FaultPersistState() noexcept
        : saved_driver_(fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr)),
          saved_callback_(rt::register_fault_persist(nullptr)) {}
    ~FaultPersistState() noexcept {
        rt::register_fault_persist(saved_callback_);
        fd::Stm32H7FaultDumpDriver::bind_singleton(saved_driver_);
    }
    FaultPersistState(const FaultPersistState&) = delete;
    FaultPersistState& operator=(const FaultPersistState&) = delete;
private:
    fd::Stm32H7FaultDumpDriver*     saved_driver_;
    rt::FlightBootInputs::PersistFn saved_callback_;
};

// ── Fake injected drivers (trivial; the real drivers have their own
//    protocol-level suites — this only exercises the board orchestration).
class FakeStorage final : public jihad::hal::IStorage {
public:
    HalStatus init() override { ++init_calls; return init_status; }
    HalStatus read(uint32_t, uint8_t*, uint32_t) override { return HalStatus::OK; }
    HalStatus write(uint32_t, const uint8_t*, uint32_t) override { return HalStatus::OK; }
    uint32_t  capacity_bytes() const override { return 65536; }
    const char* name() const override { return "fake-fram"; }
    HalStatus init_status{HalStatus::OK};
    int init_calls{0};
};

class FakePower final : public jihad::hal::IPower {
public:
    explicit FakePower(double v) : volts_(v) {}
    HalStatus init() override { ++init_calls; return init_status; }
    jihad::hal::PowerSample read() override {
        jihad::hal::PowerSample s{};
        s.voltage_v = volts_;
        s.status = HalStatus::OK;
        return s;
    }
    double nominal_rate_hz() const override { return 20.0; }
    const char* name() const override { return "fake-ina228"; }
    HalStatus init_status{HalStatus::OK};
    int init_calls{0};
private:
    double volts_;
};

class FakeBaro final : public jihad::hal::IBaro {
public:
    HalStatus init() override { ++init_calls; return init_status; }
    jihad::hal::BaroSample read() override {
        jihad::hal::BaroSample s{};
        s.pressure_pa = 101325.0;   // sea-level nominal
        s.temperature_c = 25.0;
        s.status = HalStatus::OK;
        return s;
    }
    double nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "fake-bmp388"; }
    HalStatus init_status{HalStatus::OK};
    int init_calls{0};
};

class FakePyro final : public jihad::hal::IPyro {
public:
    HalStatus init() override {
        ++init_calls;
        if (init_status == HalStatus::OK) {
            for (auto& c : ch_) { c.armed = false; c.fired = false; }
        }
        return init_status;
    }
    unsigned num_channels() const override { return 3; }
    HalStatus arm(uint8_t c) override { ch_[c].armed = true; return HalStatus::OK; }
    HalStatus disarm(uint8_t c) override { ch_[c].armed = false; return HalStatus::OK; }
    HalStatus fire(uint8_t c) override { ch_[c].fired = true; return HalStatus::OK; }
    jihad::hal::PyroChannelStatus status(uint8_t c) override {
        jihad::hal::PyroChannelStatus s{};
        s.channel_id = c;
        s.armed = force_armed ? true : ch_[c].armed;
        s.fired = ch_[c].fired;
        s.continuity_ok = true;
        s.status = HalStatus::OK;
        return s;
    }
    const char* name() const override { return "fake-pyro"; }
    HalStatus init_status{HalStatus::OK};
    bool force_armed{false};   // simulate a channel stuck armed after init
    int init_calls{0};
private:
    struct C { bool armed{false}; bool fired{false}; };
    C ch_[3]{};
};

}  // namespace

// ── Foundation ───────────────────────────────────────────────────────
TEST(Badr3Boot, FoundationBootsOnHostNoDeps) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    EXPECT_EQ(brd::board_init(), 0);
    EXPECT_TRUE(brd::board_init_report().foundation_ok);
    EXPECT_FALSE(brd::board_init_report().config_store_ready);
    EXPECT_FALSE(brd::board_init_report().pyro_present);
}

TEST(Badr3Boot, IdempotentAcrossCalls) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    EXPECT_EQ(brd::board_init(), 0);
    EXPECT_EQ(brd::board_init(), 0);
    EXPECT_EQ(brd::board_init(), 0);
}

TEST(Badr3Boot, BindsFaultDumpAndRegistersCallback) {
    FaultPersistState raii;
    ASSERT_EQ(fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr), nullptr);
    ASSERT_EQ(rt::register_fault_persist(nullptr), nullptr);

    EXPECT_EQ(brd::board_init(), 0);

    auto* bound = fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
    EXPECT_NE(bound, nullptr);
    fd::Stm32H7FaultDumpDriver::bind_singleton(bound);

    auto* cb = rt::register_fault_persist(nullptr);
    EXPECT_EQ(cb, &fd::Stm32H7FaultDumpDriver::persist_callback);
    rt::register_fault_persist(cb);
}

// ── Config store (FM25V05) ───────────────────────────────────────────
TEST(Badr3Boot, ConfigStoreWiredWhenProvided) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakeStorage fram;
    brd::BoardPeripherals deps;
    deps.config_store = &fram;

    EXPECT_EQ(brd::board_init(deps), 0);
    EXPECT_TRUE(brd::board_init_report().config_store_ready);
    EXPECT_EQ(fram.init_calls, 1);
    EXPECT_EQ(brd::config_store(), &fram);
}

// ── Power monitor (INA228) + brown-out attach ────────────────────────
TEST(Badr3Boot, PowerMonitorWiredAndBrownoutAttached) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakePower ina228(14.4);   // 4S mid-discharge
    brd::BoardPeripherals deps;
    deps.power_monitor = &ina228;

    EXPECT_EQ(brd::board_init(deps), 0);
    EXPECT_TRUE(brd::board_init_report().power_monitor_ready);
    EXPECT_EQ(ina228.init_calls, 1);
    EXPECT_TRUE(brd::brownout_is_power_source_attached());

    brd::brownout_tick(1'000'000u);
    EXPECT_EQ(brd::brownout_last_voltage_mv(), 14400u);
    EXPECT_EQ(brd::brownout_state(), rt::BrownoutState::Nominal);
    brd::attach_brownout_power_source(nullptr);
}

TEST(Badr3Boot, BrownoutInertWithoutPowerSource) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    EXPECT_EQ(brd::board_init(), 0);
    EXPECT_FALSE(brd::brownout_is_power_source_attached());
    EXPECT_EQ(brd::brownout_last_voltage_mv(), 5000u);   // boot default
}

// ── Pyro safe-and-arm (DAL A) ────────────────────────────────────────
TEST(Badr3Boot, PyroDrivenSafeAtBoot) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakePyro pyro;
    brd::BoardPeripherals deps;
    deps.pyro = &pyro;

    EXPECT_EQ(brd::board_init(deps), 0);
    EXPECT_TRUE(brd::board_init_report().pyro_present);
    EXPECT_TRUE(brd::board_init_report().pyro_disarmed);
    EXPECT_EQ(pyro.init_calls, 1);
    for (uint8_t c = 0; c < 3; ++c) {
        EXPECT_FALSE(pyro.status(c).armed);
        EXPECT_FALSE(pyro.status(c).fired);
    }
}

TEST(Badr3Boot, PyroInitFailureIsFatal) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakePyro pyro;
    pyro.init_status = HalStatus::BUS_ERROR;   // cannot drive SAFE
    brd::BoardPeripherals deps;
    deps.pyro = &pyro;

    EXPECT_EQ(brd::board_init(deps), 110);   // refuse to boot
    EXPECT_FALSE(brd::board_init_report().pyro_disarmed);
}

TEST(Badr3Boot, PyroStuckArmedAfterInitIsFatal) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakePyro pyro;
    pyro.force_armed = true;   // init "succeeds" but a channel reports armed
    brd::BoardPeripherals deps;
    deps.pyro = &pyro;

    EXPECT_EQ(brd::board_init(deps), 111);   // unknown ordnance state → fatal
    EXPECT_FALSE(brd::board_init_report().pyro_disarmed);
}

// ── Barometer (BMP388) — J-R7.BADR3-WIRE 2026-06-02 ────────────────────
TEST(Badr3Boot, BaroWiredWhenProvided) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakeBaro bmp388;
    brd::BoardPeripherals deps;
    deps.baro = &bmp388;

    EXPECT_EQ(brd::board_init(deps), 0);
    EXPECT_TRUE(brd::board_init_report().baro_ready);
    EXPECT_EQ(bmp388.init_calls, 1);
    EXPECT_EQ(brd::baro(), &bmp388);
}

TEST(Badr3Boot, BaroInitFailureIsNonFatal) {
    // A missing/failing baro must NOT brick boot — the EKF degrades to
    // GPS+IMU-only altitude. Mirrors the config_store / power_monitor
    // non-fatal contract.
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakeBaro bmp388;
    bmp388.init_status = HalStatus::BUS_ERROR;
    brd::BoardPeripherals deps;
    deps.baro = &bmp388;

    EXPECT_EQ(brd::board_init(deps), 0);   // boot succeeds
    EXPECT_FALSE(brd::board_init_report().baro_ready);
    EXPECT_EQ(brd::baro(), &bmp388);   // pointer wired even when init failed
}

// ── All four application drivers together (J-R7.BADR3-WIRE) ────────────
TEST(Badr3Boot, FullPeripheralSetWired) {
    FaultPersistState raii;
    brd::attach_brownout_power_source(nullptr);
    FakeStorage fram;
    FakePower   ina228(12.0);
    FakePyro    pyro;
    FakeBaro    bmp388;
    brd::BoardPeripherals deps;
    deps.config_store  = &fram;
    deps.power_monitor = &ina228;
    deps.pyro          = &pyro;
    deps.baro          = &bmp388;

    EXPECT_EQ(brd::board_init(deps), 0);
    const auto& r = brd::board_init_report();
    EXPECT_TRUE(r.foundation_ok);
    EXPECT_TRUE(r.config_store_ready);
    EXPECT_TRUE(r.power_monitor_ready);
    EXPECT_TRUE(r.pyro_disarmed);
    EXPECT_TRUE(r.baro_ready);
    brd::attach_brownout_power_source(nullptr);
}
