// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/ina226_brownout/tests/test_ina226_brownout.cpp
//
// @req SR-PWR-BROWNOUT-001
// @req SR-DRV-INA226-BO-001
//
// Host-side GTest fixture for `Ina226BrownoutDriver`. Coverage:
//
//   * read_supply_mv() conversion + bus-error fallback
//   * arm_pvd() accepts + caches the threshold
//   * request_reset() hook ordering + null-hook bypass + reset counter
//   * end-to-end integration with the BrownoutMonitor state machine
//     across Nominal → Warning → Critical → Recovered transitions
//
// Both the IPower (INA226) and the optional Reset/Servo/Pyro/Beacon
// hooks are mocked so the suite runs in zero wall-time and never
// touches real silicon.

#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "../ina226_brownout.hpp"

namespace dpw = jihad::drivers::power;
namespace jr  = jihad::runtime;
namespace jh  = jihad::hal;

// ─────────────────────────────────────────────────────────────────────
// Test helpers
// ─────────────────────────────────────────────────────────────────────

namespace {

// Programmable IPower mock — supports queued samples + fault injection.
class MockPower : public jh::IPower {
public:
    // Queue a successful sample with the given voltage_v.
    void push_ok(double voltage_v) {
        jh::PowerSample s{};
        s.voltage_v = voltage_v;
        s.status    = jh::HalStatus::OK;
        queue_.push_back(s);
    }
    // Queue a failed sample (bus error / NACK / timeout).
    void push_fail(jh::HalStatus st = jh::HalStatus::BUS_ERROR) {
        jh::PowerSample s{};
        s.status = st;
        queue_.push_back(s);
    }

    jh::HalStatus init() override { return jh::HalStatus::OK; }
    jh::PowerSample read() override {
        if (queue_.empty()) {
            jh::PowerSample s{};
            s.status = jh::HalStatus::TIMEOUT;
            return s;
        }
        auto s = queue_.front();
        queue_.erase(queue_.begin());
        ++reads_;
        return s;
    }
    double nominal_rate_hz() const override { return 100.0; }
    const char* name()      const override { return "mock-power"; }

    int  reads() const { return reads_; }

private:
    std::vector<jh::PowerSample> queue_;
    int                          reads_ = 0;
};

// Records hook invocations in a deterministic ordered log.
struct HookSpy {
    std::vector<std::string> calls;
    uint32_t                 last_beacon_mv  = 0;
    jr::BrownoutState        last_beacon_state {jr::BrownoutState::Nominal};

    static void servo_neutral(void* user) noexcept {
        static_cast<HookSpy*>(user)->calls.emplace_back("servo_neutral");
    }
    static void pyro_disarm(void* user) noexcept {
        static_cast<HookSpy*>(user)->calls.emplace_back("pyro_disarm");
    }
    static void beacon_emit(jr::BrownoutState state, uint32_t mv, void* user) noexcept {
        auto* self = static_cast<HookSpy*>(user);
        self->calls.emplace_back("beacon_emit");
        self->last_beacon_mv    = mv;
        self->last_beacon_state = state;
    }
    static void reset_request(void* user) noexcept {
        static_cast<HookSpy*>(user)->calls.emplace_back("reset_request");
    }
};

// Build a config wired to the hook spy.
dpw::Ina226BrownoutConfig wired_cfg(HookSpy* spy,
                                    bool include_reset = true) {
    dpw::Ina226BrownoutConfig cfg;
    cfg.hooks.servo_neutral = &HookSpy::servo_neutral;
    cfg.hooks.pyro_disarm   = &HookSpy::pyro_disarm;
    cfg.hooks.beacon_emit   = &HookSpy::beacon_emit;
    cfg.hooks.reset_request = include_reset ? &HookSpy::reset_request : nullptr;
    cfg.hooks.user          = spy;
    return cfg;
}

// Mock IBrownoutBreadcrumbSink — records every persist call.
class CrumbSink : public jr::IBrownoutBreadcrumbSink {
public:
    std::vector<jr::BrownoutBreadcrumb> bcs;
    void persist(const jr::BrownoutBreadcrumb& bc) noexcept override {
        bcs.push_back(bc);
    }
};

}  // namespace

// =====================================================================
// read_supply_mv()
// =====================================================================

TEST(Ina226BoRead, OkSampleConvertsVoltsToMv) {
    MockPower power;
    power.push_ok(4.987);
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_EQ(drv.read_supply_mv(), 4987u);
    EXPECT_EQ(drv.last_valid_mv(),  4987u);
    EXPECT_EQ(drv.bus_error_count(), 0u);
}

TEST(Ina226BoRead, RoundsHalfUp) {
    // 4.9995 V × 1000 mV/V = 4999.5 mV → round half-up to 5000.
    MockPower power;
    power.push_ok(4.9995);
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_EQ(drv.read_supply_mv(), 5000u);
}

TEST(Ina226BoRead, NegativeReadClampsToZero) {
    MockPower power;
    power.push_ok(-0.001);                  // some sensors return tiny neg.
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_EQ(drv.read_supply_mv(), 0u);
}

TEST(Ina226BoRead, BusErrorReturnsLastGood) {
    MockPower power;
    power.push_ok(5.0);                     // 5000 mV first
    power.push_fail();                      // then bus error
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_EQ(drv.read_supply_mv(), 5000u); // ok
    EXPECT_EQ(drv.read_supply_mv(), 5000u); // fail → fallback
    EXPECT_EQ(drv.bus_error_count(), 1u);
}

TEST(Ina226BoRead, BusErrorBeforeAnySuccessUsesBootDefault) {
    MockPower power;
    power.push_fail();                      // first read fails
    HookSpy spy;
    auto cfg               = wired_cfg(&spy);
    cfg.boot_default_mv    = 4800;          // simulate a 5 V rail seed
    dpw::Ina226BrownoutDriver drv(&power, cfg);
    EXPECT_EQ(drv.read_supply_mv(), 4800u);
    EXPECT_EQ(drv.bus_error_count(), 1u);
}

TEST(Ina226BoRead, NullPowerReturnsLastValid) {
    HookSpy spy;
    auto cfg               = wired_cfg(&spy);
    cfg.boot_default_mv    = 3300;
    dpw::Ina226BrownoutDriver drv(nullptr, cfg);
    EXPECT_EQ(drv.read_supply_mv(), 3300u);
}

TEST(Ina226BoRead, CustomScaleHandlesMockedUnits) {
    // Some sensors return raw shunt voltage that's already in mV —
    // pass mv_per_volt = 1 so the converter doesn't multiply.
    MockPower power;
    power.push_ok(5000.0);                  // value already in mV
    HookSpy spy;
    auto cfg          = wired_cfg(&spy);
    cfg.mv_per_volt   = 1;
    dpw::Ina226BrownoutDriver drv(&power, cfg);
    EXPECT_EQ(drv.read_supply_mv(), 5000u);
}

TEST(Ina226BoRead, ClampToUint32Max) {
    MockPower power;
    power.push_ok(1e15);                    // absurdly large
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_EQ(drv.read_supply_mv(), 0xFFFFFFFFu);
}

// =====================================================================
// arm_pvd()
// =====================================================================

TEST(Ina226BoArm, AcceptsAnyThreshold) {
    MockPower power;
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    EXPECT_TRUE(drv.arm_pvd(3000));
    EXPECT_EQ(drv.armed_threshold_mv(), 3000u);
    EXPECT_TRUE(drv.arm_pvd(4200));
    EXPECT_EQ(drv.armed_threshold_mv(), 4200u);
}

// =====================================================================
// request_reset() — hook ordering + bypass
// =====================================================================

TEST(Ina226BoReset, FiresAllHooksInOrder) {
    MockPower power;
    power.push_ok(2.7);                     // last good = 2700 mV
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    (void)drv.read_supply_mv();             // populate last_valid_mv
    drv.request_reset();
    ASSERT_EQ(spy.calls.size(), 4u);
    EXPECT_EQ(spy.calls[0], "servo_neutral");
    EXPECT_EQ(spy.calls[1], "pyro_disarm");
    EXPECT_EQ(spy.calls[2], "beacon_emit");
    EXPECT_EQ(spy.calls[3], "reset_request");
    EXPECT_EQ(spy.last_beacon_mv,    2700u);
    EXPECT_EQ(spy.last_beacon_state, jr::BrownoutState::Critical);
    EXPECT_EQ(drv.reset_request_count(), 1u);
}

TEST(Ina226BoReset, NullHooksAreSkipped) {
    MockPower power;
    HookSpy spy;
    dpw::Ina226BrownoutConfig cfg;
    // All hooks null → request_reset must not crash, must still count.
    dpw::Ina226BrownoutDriver drv(&power, cfg);
    drv.request_reset();
    EXPECT_EQ(spy.calls.size(),         0u);
    EXPECT_EQ(drv.reset_request_count(), 1u);
}

TEST(Ina226BoReset, NoResetHookKeepsSafeStateOnly) {
    MockPower power;
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy, /*include_reset=*/false));
    drv.request_reset();
    // Servo + pyro + beacon fire; reset is intentionally null.
    ASSERT_EQ(spy.calls.size(), 3u);
    EXPECT_EQ(spy.calls.back(), "beacon_emit");
}

TEST(Ina226BoReset, RepeatedCallsAccumulateCounter) {
    MockPower power;
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    drv.request_reset();
    drv.request_reset();
    drv.request_reset();
    EXPECT_EQ(drv.reset_request_count(), 3u);
}

// =====================================================================
// End-to-end with BrownoutMonitor (SR-PWR-BROWNOUT-001 closure proof)
// =====================================================================

TEST(Ina226BoEndToEnd, NominalRailStaysNominal) {
    MockPower power;
    for (int i = 0; i < 3; ++i) power.push_ok(5.0);      // 5000 mV
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));

    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    ASSERT_TRUE(mon.initialize(t, &drv, &crumbs));

    for (uint64_t now = 0; now < 30000; now += 10000) {
        mon.poll(now, drv.read_supply_mv());
    }
    EXPECT_EQ(mon.current_state(), jr::BrownoutState::Nominal);
    EXPECT_TRUE(spy.calls.empty());
    EXPECT_TRUE(crumbs.bcs.empty());
}

TEST(Ina226BoEndToEnd, WarningTransitionLogsBreadcrumbNoReset) {
    MockPower power;
    power.push_ok(5.0);    // Nominal
    power.push_ok(4.4);    // Warning (≤ 4500 mV)
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));

    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    ASSERT_TRUE(mon.initialize(t, &drv, &crumbs));

    mon.poll(1'000'000, drv.read_supply_mv());
    mon.poll(2'000'000, drv.read_supply_mv());

    EXPECT_EQ(mon.current_state(), jr::BrownoutState::Warning);
    EXPECT_EQ(mon.total_warning_events(), 1u);
    EXPECT_EQ(crumbs.bcs.size(), 1u);
    EXPECT_EQ(crumbs.bcs[0].state, jr::BrownoutState::Warning);
    // Critical hooks must NOT have fired.
    EXPECT_TRUE(spy.calls.empty());
    EXPECT_EQ(drv.reset_request_count(), 0u);
}

TEST(Ina226BoEndToEnd, CriticalTransitionFiresFullGracefulFailsafe) {
    MockPower power;
    power.push_ok(5.0);    // Nominal
    power.push_ok(3.5);    // Critical (≤ 4000 mV)
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));

    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    ASSERT_TRUE(mon.initialize(t, &drv, &crumbs));

    mon.poll(1'000'000, drv.read_supply_mv());            // Nominal
    mon.poll(2'000'000, drv.read_supply_mv());            // Critical

    EXPECT_EQ(mon.current_state(), jr::BrownoutState::Critical);
    EXPECT_EQ(mon.total_critical_events(), 1u);
    EXPECT_EQ(drv.reset_request_count(), 1u);
    // The 4-step graceful sequence fired in order.
    ASSERT_EQ(spy.calls.size(), 4u);
    EXPECT_EQ(spy.calls[0], "servo_neutral");
    EXPECT_EQ(spy.calls[1], "pyro_disarm");
    EXPECT_EQ(spy.calls[2], "beacon_emit");
    EXPECT_EQ(spy.calls[3], "reset_request");
    EXPECT_EQ(spy.last_beacon_mv, 3500u);
}

TEST(Ina226BoEndToEnd, BusErrorDoesNotTriggerSpuriousCritical) {
    MockPower power;
    // First read OK at 5 V, then a long string of failures. The adapter
    // must keep returning 5000 mV — NEVER 0 — so the BrownoutMonitor
    // doesn't see a phantom Critical event.
    power.push_ok(5.0);
    for (int i = 0; i < 10; ++i) power.push_fail();
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));

    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    ASSERT_TRUE(mon.initialize(t, &drv, &crumbs));

    for (uint64_t now = 0; now < 100000; now += 10000) {
        mon.poll(now, drv.read_supply_mv());
    }
    EXPECT_EQ(mon.current_state(), jr::BrownoutState::Nominal);
    EXPECT_EQ(mon.total_critical_events(), 0u);
    EXPECT_GT(drv.bus_error_count(), 5u);
    EXPECT_TRUE(spy.calls.empty());
}

TEST(Ina226BoEndToEnd, RecoveryReturnsToNominalAfterDip) {
    MockPower power;
    power.push_ok(5.0);    // Nominal
    power.push_ok(4.3);    // Warning
    power.push_ok(4.9);    // Recovered (≥ 4500 + 50 hyst = 4550)
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));

    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    ASSERT_TRUE(mon.initialize(t, &drv, &crumbs));

    mon.poll(0,         drv.read_supply_mv());     // Nominal
    mon.poll(10'000,    drv.read_supply_mv());     // → Warning
    mon.poll(20'000,    drv.read_supply_mv());     // → Recovered

    EXPECT_EQ(mon.current_state(), jr::BrownoutState::Recovered);
    EXPECT_EQ(mon.total_critical_events(), 0u);
    EXPECT_TRUE(spy.calls.empty());                // no Critical fired
}

TEST(Ina226BoEndToEnd, MonitorRejectsNullDriver) {
    CrumbSink crumbs;
    jr::BrownoutThresholds t;
    t.warning_mv    = 4500;
    t.critical_mv   = 4000;
    t.hysteresis_mv = 50;
    jr::BrownoutMonitor mon;
    EXPECT_FALSE(mon.initialize(t, /*pwr=*/nullptr, &crumbs));
}

// =====================================================================
// SR-DRV-INA226-BO-001 contract
// =====================================================================

TEST(Ina226BoContract, ImplementsIPwrDriver) {
    MockPower power;
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    jr::IPwrDriver* iface = &drv;
    EXPECT_NE(iface, nullptr);
    // Call through the interface — verifies the vtable is wired.
    power.push_ok(5.0);
    EXPECT_EQ(iface->read_supply_mv(), 5000u);
    EXPECT_TRUE(iface->arm_pvd(4500));
}

TEST(Ina226BoContract, TelemetryAccessorsReadable) {
    MockPower power;
    power.push_ok(4.5);
    HookSpy spy;
    dpw::Ina226BrownoutDriver drv(&power, wired_cfg(&spy));
    drv.arm_pvd(4500);
    (void)drv.read_supply_mv();
    drv.request_reset();
    EXPECT_EQ(drv.armed_threshold_mv(),  4500u);
    EXPECT_EQ(drv.last_valid_mv(),       4500u);
    EXPECT_EQ(drv.reset_request_count(), 1u);
    EXPECT_EQ(drv.bus_error_count(),     0u);
}

// ═════════════════════════════════════════════════════════════════════
// Late binding (v1.22 board-level integration scaffold)
// ═════════════════════════════════════════════════════════════════════

TEST(Ina226BoLateBinding, NullPowerOnConstructStartsUnattached) {
    dpw::Ina226BrownoutDriver drv(nullptr, dpw::Ina226BrownoutConfig{});
    EXPECT_EQ(drv.attached_power_source(), nullptr)
        << "Default construction with nullptr IPower must leave the "
           "late-binding slot empty.";
}

TEST(Ina226BoLateBinding, ReadBeforeAttachReturnsBootDefault) {
    dpw::Ina226BrownoutConfig cfg{};
    cfg.boot_default_mv = 4900;
    dpw::Ina226BrownoutDriver drv(nullptr, cfg);
    // Multiple reads with no power source: must consistently return
    // the boot default — NOT zero (zero would trip spurious Critical).
    EXPECT_EQ(drv.read_supply_mv(), 4900u);
    EXPECT_EQ(drv.read_supply_mv(), 4900u);
    EXPECT_EQ(drv.read_supply_mv(), 4900u);
    EXPECT_EQ(drv.bus_error_count(), 0u)
        << "A null source is NOT a bus error — it's the unattached "
           "boot path; bus_error_count must stay 0.";
}

TEST(Ina226BoLateBinding, AttachSwapsInLivePowerSource) {
    MockPower power;
    power.push_ok(4.95);

    dpw::Ina226BrownoutDriver drv(nullptr, dpw::Ina226BrownoutConfig{});

    // Before attach: returns boot default (5000 mV from default cfg).
    EXPECT_EQ(drv.read_supply_mv(), 5000u);
    EXPECT_EQ(drv.attached_power_source(), nullptr);

    // Attach the real source — the next read goes through it.
    drv.attach_power_source(&power);
    EXPECT_EQ(drv.attached_power_source(), &power);

    // Now the live INA226 sample (4.95 V = 4950 mV) flows through.
    EXPECT_EQ(drv.read_supply_mv(), 4950u);
    EXPECT_EQ(drv.last_valid_mv(),  4950u);
}

TEST(Ina226BoLateBinding, ReattachClearsToAnotherSource) {
    MockPower power_a;
    power_a.push_ok(4.80);   // 4800 mV
    MockPower power_b;
    power_b.push_ok(5.20);   // 5200 mV

    dpw::Ina226BrownoutDriver drv(&power_a, dpw::Ina226BrownoutConfig{});

    EXPECT_EQ(drv.read_supply_mv(), 4800u);

    // Swap to a different source — exercises the "re-attach" path
    // (which the single-writer contract permits as long as the
    // monitor isn't polling concurrently, which is the case here).
    drv.attach_power_source(&power_b);
    EXPECT_EQ(drv.attached_power_source(), &power_b);
    EXPECT_EQ(drv.read_supply_mv(), 5200u);
}

TEST(Ina226BoLateBinding, DetachToNullRevertsToCachedLastGood) {
    MockPower power;
    power.push_ok(4.85);   // 4850 mV

    dpw::Ina226BrownoutDriver drv(&power, dpw::Ina226BrownoutConfig{});

    // Establish a last-good reading from the live source.
    EXPECT_EQ(drv.read_supply_mv(), 4850u);
    EXPECT_EQ(drv.last_valid_mv(),  4850u);

    // Detach (e.g. sensor_buses_init() shut down the I²C for re-init).
    drv.attach_power_source(nullptr);
    EXPECT_EQ(drv.attached_power_source(), nullptr);

    // Read now returns the cached last-good — NOT zero, NOT boot
    // default — preserves the most recent observation so the
    // BrownoutMonitor's hysteresis doesn't see a phantom transition.
    EXPECT_EQ(drv.read_supply_mv(), 4850u);
}
