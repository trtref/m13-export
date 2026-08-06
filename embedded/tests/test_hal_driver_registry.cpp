// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_hal_driver_registry.cpp
// @req SR-HAL-DISP-001
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-003
// @req SR-HAL-DISP-004
// @req SR-HAL-DISP-005
//
// J-R3.15.7-ext-4 — DAL-A driver dispatch table unit tests.

#include <algorithm>
#include <gtest/gtest.h>

#include "embedded/hal/hal_driver_registry.hpp"
#include "embedded/hal/hal_factory.hpp"
#include "embedded/mock/mock_baro.hpp"
#include "embedded/mock/mock_comm.hpp"
#include "embedded/mock/mock_gps.hpp"
#include "embedded/mock/mock_imu.hpp"
#include "embedded/mock/mock_lowlevel.hpp"
#include "embedded/mock/mock_mag.hpp"
#include "embedded/mock/mock_pitot.hpp"
#include "embedded/mock/mock_pyro.hpp"
#include "embedded/mock/mock_servo.hpp"
#include "embedded/mock/mock_watchdog.hpp"

using namespace jihad::hal;

namespace jihad::hal::mock {
std::size_t register_mock_drivers() noexcept;
}

namespace {

std::unique_ptr<IIMU>      mock_imu_factory()      { return std::make_unique<mock::MockIMU>(); }
std::unique_ptr<IGPS>      mock_gps_factory()      { return std::make_unique<mock::MockGPS>(); }
std::unique_ptr<IBaro>     mock_baro_factory()     { return std::make_unique<mock::MockBaro>(); }
std::unique_ptr<IServo>    mock_servo_factory()    { return std::make_unique<mock::MockServo>(); }
std::unique_ptr<IPyro>     mock_pyro_factory()     { return std::make_unique<mock::MockPyro>(); }
std::unique_ptr<IWatchdog> mock_watchdog_factory() { return std::make_unique<mock::MockWatchdog>(); }
std::unique_ptr<IComm>     mock_telemetry_factory(){ return std::make_unique<mock::MockComm>(LinkRole::TELEMETRY_DOWNLINK); }

class RegistryFixture : public ::testing::Test {
protected:
    void SetUp()    override { HalDriverRegistry::instance().reset_for_tests(); }
    void TearDown() override { HalDriverRegistry::instance().reset_for_tests(); }
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// SR-HAL-DISP-001 — Registry exposes a single source of truth.
// ─────────────────────────────────────────────────────────────────────

TEST_F(RegistryFixture, EmptyOnReset)
{
    auto& reg = HalDriverRegistry::instance();
    EXPECT_EQ(reg.size(), 0u);
    EXPECT_EQ(reg.audit_log_size(), 0u);
    EXPECT_TRUE(reg.driver_ids().empty());
}

TEST_F(RegistryFixture, RegisterImuSucceedsOnce)
{
    auto& reg = HalDriverRegistry::instance();
    EXPECT_TRUE(reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory));
    EXPECT_FALSE(reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory));
    EXPECT_EQ(reg.size_for_kind(SlotKind::Imu), 1u);
}

TEST_F(RegistryFixture, RegisterRejectsNullFactory)
{
    auto& reg = HalDriverRegistry::instance();
    EXPECT_FALSE(reg.register_imu("drivers_imu_test", PlatformId::MOCK, nullptr));
    EXPECT_FALSE(reg.has("drivers_imu_test", SlotKind::Imu, PlatformId::MOCK));
}

TEST_F(RegistryFixture, RegisterDistinguishesPlatform)
{
    auto& reg = HalDriverRegistry::instance();
    EXPECT_TRUE(reg.register_imu("drivers_imu_test", PlatformId::MOCK,    &mock_imu_factory));
    EXPECT_TRUE(reg.register_imu("drivers_imu_test", PlatformId::STM32_H7, &mock_imu_factory));
    EXPECT_TRUE(reg.has("drivers_imu_test", SlotKind::Imu, PlatformId::MOCK));
    EXPECT_TRUE(reg.has("drivers_imu_test", SlotKind::Imu, PlatformId::STM32_H7));
    EXPECT_FALSE(reg.has("drivers_imu_test", SlotKind::Imu, PlatformId::LINUX));
    EXPECT_EQ(reg.size_for_kind(SlotKind::Imu), 2u);
}

// ─────────────────────────────────────────────────────────────────────
// SR-HAL-DISP-002 — Dispatch by (driver_id, platform) is deterministic.
// ─────────────────────────────────────────────────────────────────────

TEST_F(RegistryFixture, CreateReturnsConstructedInstance)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory);
    auto a = reg.create_imu("drivers_imu_test", PlatformId::MOCK);
    auto b = reg.create_imu("drivers_imu_test", PlatformId::MOCK);
    EXPECT_NE(a.get(), nullptr);
    EXPECT_NE(b.get(), nullptr);
    EXPECT_NE(a.get(), b.get());     // each call yields a fresh object
}

TEST_F(RegistryFixture, CreateUnknownReturnsNullNotThrow)
{
    auto& reg = HalDriverRegistry::instance();
    EXPECT_NO_THROW({
        auto p = reg.create_imu("does_not_exist", PlatformId::MOCK);
        EXPECT_EQ(p.get(), nullptr);
    });
}

TEST_F(RegistryFixture, CrossKindPollutionForbidden)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory);
    // GPS lookup for an IMU driver id must NOT find it.
    EXPECT_FALSE(reg.has("drivers_imu_test", SlotKind::Gps, PlatformId::MOCK));
    EXPECT_EQ(reg.create_gps("drivers_imu_test", PlatformId::MOCK).get(), nullptr);
}

// ─────────────────────────────────────────────────────────────────────
// SR-HAL-DISP-003 — Audit log captures every register + every dispatch.
// ─────────────────────────────────────────────────────────────────────

TEST_F(RegistryFixture, AuditCapturesRegisterAndCreate)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory);
    (void)reg.create_imu("drivers_imu_test", PlatformId::MOCK);
    (void)reg.create_imu("ghost",            PlatformId::MOCK);

    auto log = reg.audit_log();
    ASSERT_EQ(log.size(), 3u);

    EXPECT_EQ(log[0].action,    HalDispatchAuditEntry::Kind::Registered);
    EXPECT_EQ(log[0].slot_kind, SlotKind::Imu);
    EXPECT_EQ(log[0].platform,  PlatformId::MOCK);
    EXPECT_EQ(log[0].driver_id, "drivers_imu_test");

    EXPECT_EQ(log[1].action,    HalDispatchAuditEntry::Kind::Created);
    EXPECT_EQ(log[1].driver_id, "drivers_imu_test");

    EXPECT_EQ(log[2].action,    HalDispatchAuditEntry::Kind::Missing);
    EXPECT_EQ(log[2].driver_id, "ghost");

    // Monotonic sequence numbers — never reused.
    EXPECT_LT(log[0].monotonic_seq, log[1].monotonic_seq);
    EXPECT_LT(log[1].monotonic_seq, log[2].monotonic_seq);
}

TEST_F(RegistryFixture, MembershipCheckHasNoAuditSideEffect)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory);
    const auto before = reg.audit_log_size();
    (void)reg.has("drivers_imu_test", SlotKind::Imu, PlatformId::MOCK);
    (void)reg.has("ghost",            SlotKind::Imu, PlatformId::MOCK);
    EXPECT_EQ(reg.audit_log_size(), before);   // probe is silent
}

// ─────────────────────────────────────────────────────────────────────
// slot_id ↔ kind mapping
// ─────────────────────────────────────────────────────────────────────

TEST(SlotKindMapping, KnownSlots)
{
    auto check = [](std::string_view slot_id, SlotKind expected) {
        SlotKind k;
        ASSERT_TRUE(slot_kind_for(slot_id, &k)) << "slot=" << slot_id;
        EXPECT_EQ(k, expected) << "slot=" << slot_id;
    };
    check("imu_primary",     SlotKind::Imu);
    check("imu_redundant_0", SlotKind::Imu);
    check("imu_redundant_1", SlotKind::Imu);
    check("gps",             SlotKind::Gps);
    check("baro",            SlotKind::Baro);
    check("mag",             SlotKind::Mag);
    check("pitot",           SlotKind::Pitot);
    check("servo",           SlotKind::Servo);
    check("pyro",            SlotKind::Pyro);
    check("telemetry",       SlotKind::Telemetry);
    check("watchdog",        SlotKind::Watchdog);
}

TEST(SlotKindMapping, UnknownSlotRejected)
{
    SlotKind k = SlotKind::Imu;
    EXPECT_FALSE(slot_kind_for("not_a_real_slot", &k));
    EXPECT_FALSE(slot_kind_for("", &k));
    // out parameter unchanged on miss.
    EXPECT_EQ(k, SlotKind::Imu);
}

TEST(SlotKindMapping, ImuHasThreeCanonicalSlots)
{
    auto slots = canonical_slot_ids_for(SlotKind::Imu);
    EXPECT_EQ(slots.size(), 3u);
    EXPECT_NE(std::find(slots.begin(), slots.end(), "imu_primary"),     slots.end());
    EXPECT_NE(std::find(slots.begin(), slots.end(), "imu_redundant_0"), slots.end());
    EXPECT_NE(std::find(slots.begin(), slots.end(), "imu_redundant_1"), slots.end());
}

// ─────────────────────────────────────────────────────────────────────
// build_hal_from_bsp — end-to-end BSP-driven HAL construction.
// ─────────────────────────────────────────────────────────────────────

TEST_F(RegistryFixture, BuildBundleFromMinimalBsp)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu      ("drivers_imu_test",   PlatformId::MOCK, &mock_imu_factory);
    reg.register_baro     ("drivers_baro_test",  PlatformId::MOCK, &mock_baro_factory);
    reg.register_pyro     ("drivers_pyro_test",  PlatformId::MOCK, &mock_pyro_factory);
    reg.register_watchdog ("drivers_wdg_test",   PlatformId::MOCK, &mock_watchdog_factory);
    reg.register_telemetry("drivers_tlm_test",   PlatformId::MOCK, &mock_telemetry_factory);

    std::vector<BspSlotEntry> components = {
        {"imu_primary", "drivers_imu_test"},
        {"baro",        "drivers_baro_test"},
        {"pyro",        "drivers_pyro_test"},
        {"telemetry",   "drivers_tlm_test"},
    };
    std::vector<BspSlotEntry> peripherals = components;
    peripherals.push_back({"watchdog", "drivers_wdg_test"});

    HalBundle b = build_hal_from_bsp(PlatformId::MOCK, components, peripherals);

    EXPECT_EQ(b.platform, PlatformId::MOCK);
    EXPECT_NE(b.imu.get(),       nullptr);
    EXPECT_NE(b.baro.get(),      nullptr);
    EXPECT_NE(b.pyro.get(),      nullptr);
    EXPECT_NE(b.telemetry.get(), nullptr);
    EXPECT_NE(b.watchdog.get(),  nullptr);

    // Slots not in BSP stay null.
    EXPECT_EQ(b.gps.get(),       nullptr);
    EXPECT_EQ(b.mag.get(),       nullptr);
    EXPECT_EQ(b.pitot.get(),     nullptr);
}

TEST_F(RegistryFixture, BuildPopulatesImuRedundantSlots)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test",   PlatformId::MOCK, &mock_imu_factory);
    reg.register_imu("drivers_imu_alt",    PlatformId::MOCK, &mock_imu_factory);

    std::vector<BspSlotEntry> components = {
        {"imu_primary",     "drivers_imu_test"},
        {"imu_redundant_0", "drivers_imu_test"},
        {"imu_redundant_1", "drivers_imu_alt"},
    };
    HalBundle b = build_hal_from_bsp(PlatformId::MOCK, components, components);
    EXPECT_NE(b.imu.get(),               nullptr);
    EXPECT_NE(b.imu_redundant[0].get(),  nullptr);
    EXPECT_NE(b.imu_redundant[1].get(),  nullptr);
}

TEST_F(RegistryFixture, BuildThrowsOnUnknownSlot)
{
    auto& reg = HalDriverRegistry::instance();
    reg.register_imu("drivers_imu_test", PlatformId::MOCK, &mock_imu_factory);

    std::vector<BspSlotEntry> components = {
        {"phantom_slot", "drivers_imu_test"},
    };
    EXPECT_THROW(
        build_hal_from_bsp(PlatformId::MOCK, components, components),
        HalDispatchError);
}

TEST_F(RegistryFixture, BuildThrowsOnMissingComponentDriver)
{
    // imu_primary listed but no matching IMU registration → throw.
    std::vector<BspSlotEntry> components = {
        {"imu_primary", "drivers_imu_missing"},
    };
    EXPECT_THROW(
        build_hal_from_bsp(PlatformId::MOCK, components, components),
        HalDispatchError);
}

TEST_F(RegistryFixture, BuildSilentlySkipsMissingPeripheral)
{
    // Peripheral slot with no registration is non-fatal: native
    // platform factory typically supplies it.
    std::vector<BspSlotEntry> components = {};
    std::vector<BspSlotEntry> peripherals = {
        {"spi", "stm32_spi1"},
        {"gpio", "stm32_gpio"},
    };
    EXPECT_NO_THROW({
        HalBundle b = build_hal_from_bsp(PlatformId::MOCK, components, peripherals);
        EXPECT_EQ(b.spi.get(),  nullptr);
        EXPECT_EQ(b.gpio.get(), nullptr);
    });
}

// ─────────────────────────────────────────────────────────────────────
// SR-HAL-DISP-005 — Mock registration bundle covers every HalBundle slot.
// ─────────────────────────────────────────────────────────────────────

TEST_F(RegistryFixture, MockRegistrationsRegistersEveryKind)
{
    std::size_t n = jihad::hal::mock::register_mock_drivers();
    EXPECT_EQ(n, 17u);   // every kind in HalBundle: imu, gps, baro, mag,
                          // pitot, seeker, servo, motor_esc, pyro,
                          // telemetry, can_bus, serial, spi, gpio, adc,
                          // timer, watchdog
    auto& reg = HalDriverRegistry::instance();

    EXPECT_TRUE(reg.has("mock_imu",      SlotKind::Imu,      PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_gps",      SlotKind::Gps,      PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_baro",     SlotKind::Baro,     PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_mag",      SlotKind::Mag,      PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_pitot",    SlotKind::Pitot,    PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_seeker",   SlotKind::Seeker,   PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_servo",    SlotKind::Servo,    PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_pyro",     SlotKind::Pyro,     PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_telemetry",SlotKind::Telemetry,PlatformId::MOCK));
    EXPECT_TRUE(reg.has("mock_watchdog", SlotKind::Watchdog, PlatformId::MOCK));
}

TEST_F(RegistryFixture, MockRegistrationsIsIdempotent)
{
    EXPECT_GT(jihad::hal::mock::register_mock_drivers(), 0u);
    // Second call returns 0 — every (driver_id, platform) already taken.
    EXPECT_EQ(jihad::hal::mock::register_mock_drivers(), 0u);
}

TEST_F(RegistryFixture, MockBundleEquivalenceWithLegacyFactory)
{
    // Equivalence anchor: the dispatch path with mock registrations +
    // a BSP that names every slot must yield the same NON-NULL slot set
    // as `create_mock_hal()` (the legacy hard-coded factory).
    jihad::hal::mock::register_mock_drivers();

    std::vector<BspSlotEntry> slots = {
        {"imu_primary",     "mock_imu"},
        {"imu_redundant_0", "mock_imu"},
        {"imu_redundant_1", "mock_imu"},
        {"gps",             "mock_gps"},
        {"baro",            "mock_baro"},
        {"mag",             "mock_mag"},
        {"pitot",           "mock_pitot"},
        {"servo",           "mock_servo"},
        {"motor_esc",       "mock_motor_esc"},
        {"pyro",            "mock_pyro"},
        {"telemetry",       "mock_telemetry"},
        {"can_bus",         "mock_can_bus"},
        {"serial",          "mock_serial"},
        {"spi",             "mock_spi"},
        {"gpio",            "mock_gpio"},
        {"adc",             "mock_adc"},
        {"timer",           "mock_timer"},
        {"watchdog",        "mock_watchdog"},
    };
    HalBundle disp = build_hal_from_bsp(PlatformId::MOCK, slots, slots);
    HalBundle legacy = create_hal(PlatformId::MOCK);

    // Same non-null surface across every flight-relevant HalBundle slot.
    EXPECT_EQ(disp.imu.get()              != nullptr, legacy.imu.get()              != nullptr);
    EXPECT_EQ(disp.imu_redundant[0].get() != nullptr, legacy.imu_redundant[0].get() != nullptr);
    EXPECT_EQ(disp.imu_redundant[1].get() != nullptr, legacy.imu_redundant[1].get() != nullptr);
    EXPECT_EQ(disp.gps.get()              != nullptr, legacy.gps.get()              != nullptr);
    EXPECT_EQ(disp.baro.get()             != nullptr, legacy.baro.get()             != nullptr);
    EXPECT_EQ(disp.mag.get()              != nullptr, legacy.mag.get()              != nullptr);
    EXPECT_EQ(disp.pitot.get()            != nullptr, legacy.pitot.get()            != nullptr);
    EXPECT_EQ(disp.servo.get()            != nullptr, legacy.servo.get()            != nullptr);
    EXPECT_EQ(disp.motor.get()            != nullptr, legacy.motor.get()            != nullptr);
    EXPECT_EQ(disp.pyro.get()             != nullptr, legacy.pyro.get()             != nullptr);
    EXPECT_EQ(disp.telemetry.get()        != nullptr, legacy.telemetry.get()        != nullptr);
    EXPECT_EQ(disp.can_bus.get()          != nullptr, legacy.can_bus.get()          != nullptr);
    EXPECT_EQ(disp.serial.get()           != nullptr, legacy.serial.get()           != nullptr);
    EXPECT_EQ(disp.spi.get()              != nullptr, legacy.spi.get()              != nullptr);
    EXPECT_EQ(disp.gpio.get()             != nullptr, legacy.gpio.get()             != nullptr);
    EXPECT_EQ(disp.adc.get()              != nullptr, legacy.adc.get()              != nullptr);
    EXPECT_EQ(disp.timer.get()            != nullptr, legacy.timer.get()            != nullptr);
    EXPECT_EQ(disp.watchdog.get()         != nullptr, legacy.watchdog.get()         != nullptr);
}

TEST_F(RegistryFixture, DriverIdsDistinctSortedDeduplicated)
{
    jihad::hal::mock::register_mock_drivers();
    auto ids = HalDriverRegistry::instance().driver_ids();
    EXPECT_FALSE(ids.empty());
    EXPECT_TRUE(std::is_sorted(ids.begin(), ids.end()));
    auto last = std::unique(ids.begin(), ids.end());
    EXPECT_EQ(last, ids.end()) << "driver_ids() returns duplicates";
}
