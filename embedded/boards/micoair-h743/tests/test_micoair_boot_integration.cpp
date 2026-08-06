// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/micoair-h743/tests/test_micoair_boot_integration.cpp
// @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
//      SR-FAULT-001 SR-BRD-MICOAIR-H743-001
//
// Integration smoke-test for the MicoAir H743 production boot sequence
// authored in `embedded/boards/micoair-h743/board_init.cpp` (v1.21).
//
// Scope:
//   * Verify `board_init()` returns 0 on host (cold-boot path with all
//     drivers configured with the default no-op MMIO writers).
//   * Verify `board_init()` is idempotent — re-calling does not break
//     the singleton wiring or the registered persist callback.
//   * Verify `board_init()` binds the Stm32H7FaultDumpDriver as the
//     global fault-persist singleton (proves the wiring closure between
//     flight_boot + the driver actually executes).
//   * Verify `board_init()` installs
//     `Stm32H7FaultDumpDriver::persist_callback` as the global
//     `register_fault_persist` target (proves flight_boot's
//     `in.fault_persist` argument was honoured).
//
// Out of scope (covered by other tests):
//   * IWDG MMIO sequencing — `test_iwdg.cpp` (24 cases)
//   * MPU layout encoding   — `test_mpu.cpp` (12 cases)
//   * Fault dump driver     — `test_stm32h7_fault_dump.cpp` (26 cases)
//   * flight_boot orchestr. — `test_flight_boot.cpp` (8 cases)
//
// This test only validates the BOARD's wire-up — it does not re-test
// the underlying primitives. Mirrors pixhawk-6x integration test
// (`test_pixhawk_boot_integration.cpp`) — both boards share the
// same wire-up pattern so the smoke-test surface is identical.

#include <gtest/gtest.h>

#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_power.hpp"
#include "hal/hal_types.hpp"
#include "jihad/runtime/brownout_monitor.hpp"
#include "jihad/runtime/calibration_loader.hpp"
#include "jihad/runtime/flight_boot.hpp"
#include "jihad/runtime/imu_source.hpp"

// Forward-declare the public entry points so we can declare a namespace
// alias against the real namespace they live in.
namespace jihad::boards::micoair_h743 {
extern int board_init() noexcept;
extern void attach_brownout_power_source(jihad::hal::IPower* p) noexcept;
extern void brownout_tick(uint64_t now_us) noexcept;
extern jihad::runtime::BrownoutState brownout_state() noexcept;
extern uint32_t brownout_last_voltage_mv() noexcept;
extern bool brownout_is_power_source_attached() noexcept;

// J-R2.3.9 — Triple-IMU voter scaffold.
extern void attach_imu_a(jihad::hal::IIMU* drv) noexcept;
extern void attach_imu_b(jihad::hal::IIMU* drv) noexcept;
extern void attach_imu_c(jihad::hal::IIMU* drv) noexcept;
extern jihad::runtime::IImuSource* imu_source_a() noexcept;
extern jihad::runtime::IImuSource* imu_source_b() noexcept;
extern jihad::runtime::IImuSource* imu_source_c() noexcept;
extern bool imu_a_attached() noexcept;

// J-CRT Phase 2 — IMU calibration slot (bias/scale wrap on attach).
extern void set_imu_calibration(
    const jihad::runtime::CalibrationRecord& record) noexcept;
extern bool imu_calibration_loaded() noexcept;
extern void clear_imu_calibration() noexcept;
}  // namespace jihad::boards::micoair_h743

namespace mic = jihad::boards::micoair_h743;
namespace fd  = jihad::drivers::fault;
namespace rt  = jihad::runtime;

namespace {

// RAII helper — saves and restores the global fault-persist binding so
// each test starts from a known state, regardless of the order tests
// run in (GTest's discovery order is not guaranteed). Same helper as
// the pixhawk-6x integration test.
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
    fd::Stm32H7FaultDumpDriver*       saved_driver_;
    rt::FlightBootInputs::PersistFn   saved_callback_;
};

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Cold-boot path
// ═════════════════════════════════════════════════════════════════════

TEST(MicoAirBoot, BoardInitSucceedsOnHost) {
    FaultPersistState raii;
    EXPECT_EQ(mic::board_init(), 0)
        << "board_init() must succeed when every driver uses the "
           "default no-op host MMIO writers";
}

TEST(MicoAirBoot, IdempotentAcrossMultipleCalls) {
    FaultPersistState raii;
    // Re-calling board_init() must NOT corrupt the IWDG / MPU / fault
    // wiring — the function-local statics survive across the second
    // entry and the bind_singleton + register_fault_persist calls are
    // re-issued with the same values.
    EXPECT_EQ(mic::board_init(), 0);
    EXPECT_EQ(mic::board_init(), 0);
    EXPECT_EQ(mic::board_init(), 0);
}

// ═════════════════════════════════════════════════════════════════════
// Singleton wiring assertions
// ═════════════════════════════════════════════════════════════════════

TEST(MicoAirBoot, BindsFaultDumpSingleton) {
    FaultPersistState raii;
    // Pre-condition: nothing bound.
    ASSERT_EQ(fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr), nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    // After board_init: the FaultDump singleton must point at the
    // board's static driver instance — i.e. NOT null.
    auto* bound = fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
    EXPECT_NE(bound, nullptr)
        << "board_init() must call bind_singleton with a non-null "
           "FaultDump driver instance";

    // Restore so the RAII destructor sees the same state it captured.
    fd::Stm32H7FaultDumpDriver::bind_singleton(bound);
}

TEST(MicoAirBoot, RegistersFaultPersistCallback) {
    FaultPersistState raii;
    // Pre-condition: no callback registered.
    ASSERT_EQ(rt::register_fault_persist(nullptr), nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    // After board_init: the persist callback must be exactly the
    // driver's static dispatcher (proves flight_boot received the right
    // pointer and successfully forwarded it to register_fault_persist).
    auto* installed = rt::register_fault_persist(nullptr);
    EXPECT_EQ(installed, &fd::Stm32H7FaultDumpDriver::persist_callback)
        << "board_init() must install "
           "Stm32H7FaultDumpDriver::persist_callback as the global "
           "fault-persist callback";

    // Restore.
    rt::register_fault_persist(installed);
}

// ═════════════════════════════════════════════════════════════════════
// End-to-end: registered callback dispatches to bound driver
// ═════════════════════════════════════════════════════════════════════

TEST(MicoAirBoot, RegisteredCallbackReachesBoundDriver) {
    FaultPersistState raii;
    EXPECT_EQ(mic::board_init(), 0);

    auto* fn        = rt::register_fault_persist(nullptr);
    auto* bound_drv = fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
    ASSERT_NE(fn, nullptr);
    ASSERT_NE(bound_drv, nullptr);

    // Restore the bindings so the live driver is still wired for the
    // dispatch we're about to fire (otherwise persist_callback() would
    // see a null singleton and silently no-op).
    rt::register_fault_persist(fn);
    fd::Stm32H7FaultDumpDriver::bind_singleton(bound_drv);

    const uint32_t before = bound_drv->write_count();

    // Synthesise a fault and dispatch it through the registered path —
    // this is the exact wire that `jihad_fault_dispatch` uses in flight.
    jihad::platform::stm32::fault::CrashDump dump{};
    dump.magic        = jihad::platform::stm32::fault::kCrashDumpMagic;
    dump.version      = jihad::platform::stm32::fault::kCrashDumpVersion;
    dump.fault_type   = jihad::platform::stm32::fault::FaultType::HardFault;
    dump.timestamp_us = 0xCAFEBABEDEADBEEFull;
    dump.frame.pc     = 0x08020000u;   // app origin per board.yaml
    dump.status.cfsr  = 0x00000400u;   // INVPC
    fn(dump);

    EXPECT_EQ(bound_drv->write_count(), before + 1u)
        << "Synthesised dump dispatched through the registered "
           "callback must reach the bound driver's write() path";
}

// ═════════════════════════════════════════════════════════════════════
// Brown-out subsystem scaffold (v1.22 late-binding) — same surface as
// pixhawk-6x integration test. CRITICAL on MicoAir because brown-out
// is the second-redundancy safety net (alongside the SOLE-failsafe IWDG).
// ═════════════════════════════════════════════════════════════════════

namespace {

class StubPower : public jihad::hal::IPower {
 public:
    explicit StubPower(double volts) noexcept : volts_(volts) {}

    jihad::hal::HalStatus init() override {
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::PowerSample read() override {
        jihad::hal::PowerSample s{};
        s.voltage_v = volts_;
        s.status    = jihad::hal::HalStatus::OK;
        return s;
    }
    double      nominal_rate_hz() const override { return 10.0; }
    const char* name() const override { return "stub_pwr"; }

 private:
    double volts_;
};

}  // namespace

TEST(MicoAirBoot, BrownoutSubsystemInertBeforeAttach) {
    FaultPersistState raii;
    mic::attach_brownout_power_source(nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    EXPECT_FALSE(mic::brownout_is_power_source_attached())
        << "board_init() must NOT attach a power source — the wiring "
           "is deferred to sensor_buses_init() (R2.3.X). The subsystem "
           "exists but is inert at the boot-default 5000 mV.";
}

TEST(MicoAirBoot, BrownoutMonitorInitializedAtNominal) {
    FaultPersistState raii;
    mic::attach_brownout_power_source(nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    EXPECT_EQ(mic::brownout_state(), rt::BrownoutState::Nominal);
}

TEST(MicoAirBoot, AttachLivePowerSourceSwapsReadings) {
    FaultPersistState raii;
    mic::attach_brownout_power_source(nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    // 14.4 V — typical 4S Li-Ion mid-discharge.
    StubPower stub(14.4);
    mic::attach_brownout_power_source(&stub);

    EXPECT_TRUE(mic::brownout_is_power_source_attached());

    mic::brownout_tick(/*now_us=*/1'000'000u);

    EXPECT_EQ(mic::brownout_last_voltage_mv(), 14400u);
    EXPECT_EQ(mic::brownout_state(), rt::BrownoutState::Nominal);

    mic::attach_brownout_power_source(nullptr);
}

TEST(MicoAirBoot, BrownoutTickIsStableWithoutAttach) {
    FaultPersistState raii;
    mic::attach_brownout_power_source(nullptr);

    EXPECT_EQ(mic::board_init(), 0);

    for (uint64_t i = 0; i < 10; ++i) {
        mic::brownout_tick(i * 100'000u);
        EXPECT_EQ(mic::brownout_state(), rt::BrownoutState::Nominal)
            << "tick " << i << " transitioned out of Nominal";
    }
}

// ═════════════════════════════════════════════════════════════════════
// J-CRT Phase 2 — calibration consumed by the IMU read path
// (@req SR-CAL-001 SR-HW-IMU-VOTE-001)
// ═════════════════════════════════════════════════════════════════════
//
// Mirror of the pixhawk-6x calibration tests. These do NOT call
// board_init(): the production STM32 SPI bus factory fails IMU init on
// host (chip-select GPIOs never toggled —
// MOCK_DEBT::stm32-spi-cs-init-pending), so board_init() returns 106
// here. That host limitation is orthogonal to the calibration wire-up.
// The IMU-source singletons are materialised on first attach_imu_*(), so
// the calibration path is exercised directly.

namespace {

// StubImu — minimal IIMU mock returning a configurable constant sample.
class StubImu : public jihad::hal::IIMU {
 public:
    StubImu(double gx, double gy, double gz,
            double ax, double ay, double az) noexcept
        : gx_(gx), gy_(gy), gz_(gz), ax_(ax), ay_(ay), az_(az) {}

    jihad::hal::HalStatus init() override {
        return jihad::hal::HalStatus::OK;
    }
    jihad::hal::ImuSample read() override {
        jihad::hal::ImuSample s{};
        s.gyro_rad_s   = {gx_, gy_, gz_};
        s.accel_m_s2   = {ax_, ay_, az_};
        s.status       = jihad::hal::HalStatus::OK;
        s.sample_count = ++count_;
        return s;
    }
    double      nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return "stub_imu"; }

 private:
    double gx_, gy_, gz_, ax_, ay_, az_;
    uint32_t count_ {0};
};

}  // namespace

TEST(MicoAirCalibration, BiasSubtractedFromGyroOnAttach) {
    FaultPersistState raii;
    mic::attach_imu_a(nullptr);
    mic::clear_imu_calibration();

    jihad::runtime::CalibrationRecord cal{};
    cal.gyro_bias_x = 0.5f;
    mic::set_imu_calibration(cal);
    EXPECT_TRUE(mic::imu_calibration_loaded());

    StubImu raw(/*gx=*/1.0, 0.0, 0.0,  0.0, 0.0, -9.81);
    mic::attach_imu_a(&raw);
    ASSERT_TRUE(mic::imu_a_attached());

    const auto s = mic::imu_source_a()->latest();
    ASSERT_TRUE(s.valid);
    EXPECT_NEAR(s.angular_velocity.x(), 0.5, 1e-12)
        << "gyro_corrected = raw - bias = 1.0 - 0.5";

    mic::attach_imu_a(nullptr);
    mic::clear_imu_calibration();
}

TEST(MicoAirCalibration, LateInstallRebindsAnAlreadyLiveImu) {
    FaultPersistState raii;
    mic::attach_imu_a(nullptr);
    mic::clear_imu_calibration();

    StubImu raw(/*gx=*/1.0, 0.0, 0.0, 0.0, 0.0, -9.81);
    mic::attach_imu_a(&raw);
    ASSERT_NEAR(mic::imu_source_a()->latest().angular_velocity.x(),
                1.0, 1e-12);

    jihad::runtime::CalibrationRecord cal{};
    cal.gyro_bias_x = 0.25f;
    mic::set_imu_calibration(cal);

    const auto corrected = mic::imu_source_a()->latest();
    ASSERT_TRUE(corrected.valid);
    EXPECT_NEAR(corrected.angular_velocity.x(), 0.75, 1e-12);

    mic::clear_imu_calibration();
    const auto restored = mic::imu_source_a()->latest();
    ASSERT_TRUE(restored.valid);
    EXPECT_NEAR(restored.angular_velocity.x(), 1.0, 1e-12);
    mic::attach_imu_a(nullptr);
}

TEST(MicoAirCalibration, NoCalibrationIsBitIdenticalPassthrough) {
    // Rule #20 baseline: no slot loaded → raw driver handed straight to
    // HalImuSource, byte-for-byte identical to pre-Phase-2 firmware.
    FaultPersistState raii;
    mic::attach_imu_a(nullptr);
    mic::clear_imu_calibration();
    ASSERT_FALSE(mic::imu_calibration_loaded());

    StubImu raw(/*gx=*/1.0, -2.0, 3.0,  /*ax=*/0.4, -0.5, -9.81);
    mic::attach_imu_a(&raw);

    const auto s = mic::imu_source_a()->latest();
    ASSERT_TRUE(s.valid);
    EXPECT_NEAR(s.angular_velocity.x(),  1.0, 1e-12);
    EXPECT_NEAR(s.angular_velocity.y(), -2.0, 1e-12);
    EXPECT_NEAR(s.angular_velocity.z(),  3.0, 1e-12);
    EXPECT_NEAR(s.accel_body.x(),  0.4, 1e-12);

    mic::attach_imu_a(nullptr);
}
