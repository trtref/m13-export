// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/pixhawk-6x/tests/test_pixhawk_boot_integration.cpp
// @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001 SR-FAULT-001
//
// Integration smoke-test for the Pixhawk 6X production boot sequence
// authored in `embedded/boards/pixhawk-6x/board_init.cpp` (v1.21).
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
// the underlying primitives.

#include <gtest/gtest.h>

#include <array>
#include <cstdint>

#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_power.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "jihad/runtime/brownout_monitor.hpp"
#include "jihad/runtime/calibration_loader.hpp"
#include "jihad/runtime/flight_boot.hpp"
#include "jihad/runtime/imu_source.hpp"

// Forward-declare the public entry points so we can declare a namespace
// alias against the real namespace they live in.
namespace jihad::boards::pixhawk_6x {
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
extern jihad::gnc::TripleImuVoter* imu_voter() noexcept;
extern bool imu_a_attached() noexcept;
extern bool imu_b_attached() noexcept;
extern bool imu_c_attached() noexcept;

// J-CRT Phase 2 — IMU calibration slot (bias/scale wrap on attach).
extern void set_imu_calibration(
    const jihad::runtime::CalibrationRecord& record) noexcept;
extern bool imu_calibration_loaded() noexcept;
extern void clear_imu_calibration() noexcept;
}  // namespace jihad::boards::pixhawk_6x

namespace pix = jihad::boards::pixhawk_6x;
namespace fd  = jihad::drivers::fault;
namespace rt  = jihad::runtime;

namespace {

// RAII helper — saves and restores the global fault-persist binding so
// each test starts from a known state, regardless of the order tests
// run in (GTest's discovery order is not guaranteed).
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

TEST(PixhawkBoot, BoardInitSucceedsOnHost) {
    FaultPersistState raii;
    EXPECT_EQ(pix::board_init(), 0)
        << "board_init() must succeed when every driver uses the "
           "default no-op host MMIO writers";
}

TEST(PixhawkBoot, IdempotentAcrossMultipleCalls) {
    FaultPersistState raii;
    // Re-calling board_init() must NOT corrupt the IWDG / MPU / fault
    // wiring — the function-local statics survive across the second
    // entry and the bind_singleton + register_fault_persist calls are
    // re-issued with the same values.
    EXPECT_EQ(pix::board_init(), 0);
    EXPECT_EQ(pix::board_init(), 0);
    EXPECT_EQ(pix::board_init(), 0);
}

// ═════════════════════════════════════════════════════════════════════
// Singleton wiring assertions
// ═════════════════════════════════════════════════════════════════════

TEST(PixhawkBoot, BindsFaultDumpSingleton) {
    FaultPersistState raii;
    // Pre-condition: nothing bound.
    ASSERT_EQ(fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr), nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // After board_init: the FaultDump singleton must point at the
    // board's static driver instance — i.e. NOT null.
    auto* bound = fd::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
    EXPECT_NE(bound, nullptr)
        << "board_init() must call bind_singleton with a non-null "
           "FaultDump driver instance";

    // Restore so the RAII destructor sees the same state it captured.
    fd::Stm32H7FaultDumpDriver::bind_singleton(bound);
}

TEST(PixhawkBoot, RegistersFaultPersistCallback) {
    FaultPersistState raii;
    // Pre-condition: no callback registered.
    ASSERT_EQ(rt::register_fault_persist(nullptr), nullptr);

    EXPECT_EQ(pix::board_init(), 0);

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

TEST(PixhawkBoot, RegisteredCallbackReachesBoundDriver) {
    FaultPersistState raii;
    EXPECT_EQ(pix::board_init(), 0);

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
    dump.timestamp_us = 0xDEADBEEFCAFEBABEull;
    dump.frame.pc     = 0x08020000u;   // app origin per board.yaml
    dump.status.cfsr  = 0x00000400u;   // INVPC
    fn(dump);

    EXPECT_EQ(bound_drv->write_count(), before + 1u)
        << "Synthesised dump dispatched through the registered "
           "callback must reach the bound driver's write() path";
}

// ═════════════════════════════════════════════════════════════════════
// Brown-out subsystem scaffold (v1.22 late-binding)
// ═════════════════════════════════════════════════════════════════════
//
// These tests verify that board_init() establishes the brown-out
// subsystem in inert mode (no power source attached, returns boot
// default voltage, monitor in Nominal state) and that the late-binding
// `attach_brownout_power_source()` accessor swaps in a live source
// at run-time (simulating what sensor_buses_init() will do once the
// I²C bus is brought up in R2.3.x).

namespace {

// Minimal IPower mock — returns a configurable constant voltage on
// every read(). Used to verify the late-binding attach path.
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

TEST(PixhawkBoot, BrownoutSubsystemInertBeforeAttach) {
    FaultPersistState raii;
    // Detach any prior binding so we start from inert.
    pix::attach_brownout_power_source(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // No power source attached at boot — sensor_buses_init() is a stub.
    EXPECT_FALSE(pix::brownout_is_power_source_attached())
        << "board_init() must NOT attach a power source — the wiring "
           "is deferred to sensor_buses_init() (R2.3.x). The subsystem "
           "exists but is inert at the boot-default 5000 mV.";
}

TEST(PixhawkBoot, BrownoutMonitorInitializedAtNominal) {
    FaultPersistState raii;
    pix::attach_brownout_power_source(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // The 5000 mV boot default is FAR above the loose boot thresholds
    // (1000 mV warning / 900 mV critical) so the monitor must be in
    // Nominal state immediately after initialize().
    EXPECT_EQ(pix::brownout_state(), rt::BrownoutState::Nominal);
}

TEST(PixhawkBoot, AttachLivePowerSourceSwapsReadings) {
    FaultPersistState raii;
    pix::attach_brownout_power_source(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // Construct a stub power source returning 11.7 V (3S LiPo nominal).
    StubPower stub(11.7);
    pix::attach_brownout_power_source(&stub);

    EXPECT_TRUE(pix::brownout_is_power_source_attached());

    // Drive a poll cycle so the monitor consumes the new voltage.
    pix::brownout_tick(/*now_us=*/1'000'000u);

    // Now last_valid_mv reflects the stub reading (11700 mV).
    EXPECT_EQ(pix::brownout_last_voltage_mv(), 11700u);
    EXPECT_EQ(pix::brownout_state(), rt::BrownoutState::Nominal);

    // Detach so subsequent tests don't see this stub on the dangling
    // pointer.
    pix::attach_brownout_power_source(nullptr);
}

TEST(PixhawkBoot, BrownoutTickIsStableWithoutAttach) {
    FaultPersistState raii;
    pix::attach_brownout_power_source(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // 10 consecutive tick cycles in inert mode must not transition out
    // of Nominal — the brown-out driver returns the boot default
    // 5000 mV on every read, far above the loose boot thresholds.
    for (uint64_t i = 0; i < 10; ++i) {
        pix::brownout_tick(i * 100'000u);
        EXPECT_EQ(pix::brownout_state(), rt::BrownoutState::Nominal)
            << "tick " << i << " transitioned out of Nominal "
            << "(brown-out should NOT trigger when inert)";
    }
}

// ═════════════════════════════════════════════════════════════════════
// Triple-IMU voter scaffold (J-R2.3.9 / @req SR-HW-IMU-VOTE-001)
// ═════════════════════════════════════════════════════════════════════
//
// These tests verify that board_init() establishes the triple-IMU
// scaffold (3 HalImuSource adapters + 1 TripleImuVoter), starts inert
// (no driver attached), late-binds via attach_imu_*(), and the voter
// classifies the all-faulted boot state correctly. They mirror the
// brown-out late-binding harness above to keep the two scaffolds in
// architectural lock-step.

namespace {

// StubImu — minimal IIMU mock returning a configurable constant gyro
// + accel sample. Used to verify the late-binding path.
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
        s.gyro_rad_s  = {gx_, gy_, gz_};
        s.accel_m_s2  = {ax_, ay_, az_};
        s.status      = jihad::hal::HalStatus::OK;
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

TEST(PixhawkBoot, ImuScaffoldInertBeforeAttach) {
    FaultPersistState raii;
    // Detach any prior driver from a previous test so we start inert.
    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // Singletons exist — pointers are non-null.
    ASSERT_NE(pix::imu_source_a(), nullptr);
    ASSERT_NE(pix::imu_source_b(), nullptr);
    ASSERT_NE(pix::imu_source_c(), nullptr);
    ASSERT_NE(pix::imu_voter(),    nullptr);

    // No driver attached at boot — sensor_buses_init() is a stub. The
    // adapters return `valid = false` so the voter classifies the
    // situation as AllFaulted, exactly matching the
    // test_flight_tasks_triple_imu.cpp `AllImusInvalidStarvesNav`
    // shape.
    EXPECT_FALSE(pix::imu_a_attached());
    EXPECT_FALSE(pix::imu_b_attached());
    EXPECT_FALSE(pix::imu_c_attached());

    const auto sa = pix::imu_source_a()->latest();
    const auto sb = pix::imu_source_b()->latest();
    const auto sc = pix::imu_source_c()->latest();
    EXPECT_FALSE(sa.valid);
    EXPECT_FALSE(sb.valid);
    EXPECT_FALSE(sc.valid);
}

TEST(PixhawkBoot, ImuVoterClassifiesAllFaultedAtBoot) {
    FaultPersistState raii;
    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // Reset the voter so any prior test's state is wiped.
    pix::imu_voter()->reset();

    // Build three "all invalid" samples (matches what HalImuSource
    // returns when its driver_ is nullptr) and feed the voter once.
    jihad::gnc::ImuSampleVote bad{};
    bad.valid = false;

    const auto out = pix::imu_voter()->update(/*now_s=*/0.001, bad, bad, bad);
    EXPECT_EQ(out.fault_code, jihad::gnc::FaultCode::AllFaulted)
        << "Voter must classify the boot-time inert state as "
           "AllFaulted — no driver attached → no valid samples → "
           "downstream nav task is starved.";
    EXPECT_EQ(out.num_valid, 0);
}

TEST(PixhawkBoot, AttachLiveImuSwapsReadings) {
    FaultPersistState raii;
    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // Construct three distinct stubs with different gyro signatures so
    // we can confirm each adapter routes to its OWN driver (no cross-
    // wiring). Accel set to gravity for all three.
    StubImu a_drv(0.10, 0.00, 0.00,  0.0, 0.0, -9.81);
    StubImu b_drv(0.00, 0.20, 0.00,  0.0, 0.0, -9.81);
    StubImu c_drv(0.00, 0.00, 0.30,  0.0, 0.0, -9.81);

    pix::attach_imu_a(&a_drv);
    pix::attach_imu_b(&b_drv);
    pix::attach_imu_c(&c_drv);

    EXPECT_TRUE(pix::imu_a_attached());
    EXPECT_TRUE(pix::imu_b_attached());
    EXPECT_TRUE(pix::imu_c_attached());

    const auto sa = pix::imu_source_a()->latest();
    const auto sb = pix::imu_source_b()->latest();
    const auto sc = pix::imu_source_c()->latest();
    ASSERT_TRUE(sa.valid);
    ASSERT_TRUE(sb.valid);
    ASSERT_TRUE(sc.valid);

    // No cross-wiring: each adapter forwards its OWN driver's sample.
    EXPECT_NEAR(sa.angular_velocity.x(), 0.10, 1e-12);
    EXPECT_NEAR(sb.angular_velocity.y(), 0.20, 1e-12);
    EXPECT_NEAR(sc.angular_velocity.z(), 0.30, 1e-12);

    // Detach so the next test starts inert again.
    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);
}

TEST(PixhawkBoot, VoterFusesThreeAttachedImus) {
    FaultPersistState raii;
    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);

    EXPECT_EQ(pix::board_init(), 0);

    // Three IMUs reporting the same nominal rest sample (gravity on
    // -Z, slow yaw rate). The voter's coordinate-wise median must
    // pick the gravity vector unchanged.
    StubImu a_drv(0.0, 0.0, 0.05,  0.0, 0.0, -9.81);
    StubImu b_drv(0.0, 0.0, 0.05,  0.0, 0.0, -9.81);
    StubImu c_drv(0.0, 0.0, 0.05,  0.0, 0.0, -9.81);

    pix::attach_imu_a(&a_drv);
    pix::attach_imu_b(&b_drv);
    pix::attach_imu_c(&c_drv);

    pix::imu_voter()->reset();

    // Read each adapter, then feed the voter. This is the exact
    // shape the nav task uses (see flight_tasks.cpp triple-IMU path).
    const auto sa = pix::imu_source_a()->latest();
    const auto sb = pix::imu_source_b()->latest();
    const auto sc = pix::imu_source_c()->latest();
    ASSERT_TRUE(sa.valid && sb.valid && sc.valid);

    auto to_vote = [](const rt::ImuSample& s) {
        jihad::gnc::ImuSampleVote v{};
        v.t              = s.t;
        v.gyro_body[0]   = s.angular_velocity.x();
        v.gyro_body[1]   = s.angular_velocity.y();
        v.gyro_body[2]   = s.angular_velocity.z();
        v.accel_body[0]  = s.accel_body.x();
        v.accel_body[1]  = s.accel_body.y();
        v.accel_body[2]  = s.accel_body.z();
        v.valid          = s.valid;
        return v;
    };

    const auto va = to_vote(sa);
    const auto vb = to_vote(sb);
    const auto vc = to_vote(sc);
    const auto out = pix::imu_voter()->update(va.t, va, vb, vc);

    EXPECT_EQ(out.fault_code, jihad::gnc::FaultCode::None);
    EXPECT_EQ(out.num_valid, 3);
    EXPECT_NEAR(out.gyro[2],   0.05, 1e-12);
    EXPECT_NEAR(out.accel[2], -9.81, 1e-12);

    pix::attach_imu_a(nullptr);
    pix::attach_imu_b(nullptr);
    pix::attach_imu_c(nullptr);
}

TEST(PixhawkBoot, ImuScaffoldIdempotentAcrossBoardInit) {
    FaultPersistState raii;
    // First call materialises the singletons. Capture pointers.
    EXPECT_EQ(pix::board_init(), 0);
    auto* va = pix::imu_voter();
    auto* sa = pix::imu_source_a();

    // Second call MUST return the SAME singletons — function-local
    // statics are constructed once per process. This guards against
    // accidental re-construction (which would invalidate any cached
    // pointer the flight-tasks registrar has held onto).
    EXPECT_EQ(pix::board_init(), 0);
    EXPECT_EQ(pix::imu_voter(),    va);
    EXPECT_EQ(pix::imu_source_a(), sa);
}

// ═════════════════════════════════════════════════════════════════════
// J-CRT Phase 2 — calibration consumed by the IMU read path
// (@req SR-CAL-001 SR-HW-IMU-VOTE-001)
// ═════════════════════════════════════════════════════════════════════
//
// These tests do NOT call board_init(): the production STM32 SPI bus
// factory (stm32_sensor_bus_factory.cpp, installed via a pre-main
// constructor) fails IMU init on host because the chip-select GPIOs are
// never toggled (MOCK_DEBT::stm32-spi-cs-init-pending), so board_init()
// returns 106 here. That is an orthogonal pre-existing host limitation,
// NOT part of the calibration wire-up under test. The IMU-source
// singletons are function-local statics materialised on first
// attach_imu_*() — exactly the surface Phase 2 changes — so the
// calibration path is exercised directly without the bus bring-up.

TEST(PixhawkCalibration, BiasSubtractedFromGyroOnAttach) {
    FaultPersistState raii;
    pix::attach_imu_a(nullptr);   // start inert
    pix::clear_imu_calibration();

    // Bench fixture from the plan: gyro_bias = (0.5, 0, 0), raw sample
    // gyro = (1.0, 0, 0) → corrected gyro.x() must read 0.5.
    jihad::runtime::CalibrationRecord cal{};
    cal.gyro_bias_x = 0.5f;
    pix::set_imu_calibration(cal);
    EXPECT_TRUE(pix::imu_calibration_loaded());

    StubImu raw(/*gx=*/1.0, 0.0, 0.0,  /*ax=*/0.0, 0.0, -9.81);
    pix::attach_imu_a(&raw);
    ASSERT_TRUE(pix::imu_a_attached());

    const auto s = pix::imu_source_a()->latest();
    ASSERT_TRUE(s.valid);
    EXPECT_NEAR(s.angular_velocity.x(), 0.5, 1e-12)
        << "gyro_corrected = raw - bias = 1.0 - 0.5";
    EXPECT_NEAR(s.angular_velocity.y(), 0.0, 1e-12);
    EXPECT_NEAR(s.angular_velocity.z(), 0.0, 1e-12);

    // Restore the inert baseline for any later test (slot is a static).
    pix::attach_imu_a(nullptr);
    pix::clear_imu_calibration();
}

TEST(PixhawkCalibration, LateInstallRebindsAnAlreadyLiveImu) {
    FaultPersistState raii;
    pix::attach_imu_a(nullptr);
    pix::clear_imu_calibration();

    StubImu raw(/*gx=*/1.0, 0.0, 0.0, /*ax=*/0.0, 0.0, -9.81);
    pix::attach_imu_a(&raw);
    ASSERT_NEAR(pix::imu_source_a()->latest().angular_velocity.x(),
                1.0, 1e-12);

    jihad::runtime::CalibrationRecord cal{};
    cal.gyro_bias_x = 0.25f;
    pix::set_imu_calibration(cal);

    const auto corrected = pix::imu_source_a()->latest();
    ASSERT_TRUE(corrected.valid);
    EXPECT_NEAR(corrected.angular_velocity.x(), 0.75, 1e-12)
        << "a successfully loaded calibration must immediately reach the "
           "live IMU consumer";

    pix::clear_imu_calibration();
    const auto restored = pix::imu_source_a()->latest();
    ASSERT_TRUE(restored.valid);
    EXPECT_NEAR(restored.angular_velocity.x(), 1.0, 1e-12);
    pix::attach_imu_a(nullptr);
}

TEST(PixhawkCalibration, AccelBiasAndScaleAppliedOnAttach) {
    FaultPersistState raii;
    pix::attach_imu_b(nullptr);
    pix::clear_imu_calibration();

    // accel_corrected = (raw - bias) * scale.
    // raw=(2.0, 0, -9.81), accel_bias=(0.5, 0, 0), scale_x=2.0:
    //   x → (2.0 - 0.5) * 2.0 = 3.0
    jihad::runtime::CalibrationRecord cal{};
    cal.accel_bias_x  = 0.5f;
    cal.accel_scale_x = 2.0f;
    pix::set_imu_calibration(cal);

    StubImu raw(0.0, 0.0, 0.0,  /*ax=*/2.0, 0.0, -9.81);
    pix::attach_imu_b(&raw);

    const auto s = pix::imu_source_b()->latest();
    ASSERT_TRUE(s.valid);
    EXPECT_NEAR(s.accel_body.x(), 3.0, 1e-12)
        << "accel_corrected = (raw - bias) * scale = (2.0 - 0.5) * 2.0";
    // z axis: bias=0, scale defaults to 1.0 → unchanged passthrough.
    EXPECT_NEAR(s.accel_body.z(), -9.81, 1e-12);

    pix::attach_imu_b(nullptr);
    pix::clear_imu_calibration();
}

TEST(PixhawkCalibration, NoCalibrationIsBitIdenticalPassthrough) {
    // Rule #20 baseline: with NO calibration slot loaded the attach path
    // must hand the raw driver straight to HalImuSource — byte-for-byte
    // identical to the pre-Phase-2 firmware. No CalibratedImuAdapter is
    // interposed.
    FaultPersistState raii;
    pix::attach_imu_c(nullptr);
    pix::clear_imu_calibration();
    ASSERT_FALSE(pix::imu_calibration_loaded());

    StubImu raw(/*gx=*/1.0, -2.0, 3.0,  /*ax=*/0.4, -0.5, -9.81);
    pix::attach_imu_c(&raw);

    const auto s = pix::imu_source_c()->latest();
    ASSERT_TRUE(s.valid);
    // Verbatim — exactly the StubImu sample, no bias subtraction.
    EXPECT_NEAR(s.angular_velocity.x(),  1.0, 1e-12);
    EXPECT_NEAR(s.angular_velocity.y(), -2.0, 1e-12);
    EXPECT_NEAR(s.angular_velocity.z(),  3.0, 1e-12);
    EXPECT_NEAR(s.accel_body.x(),  0.4, 1e-12);
    EXPECT_NEAR(s.accel_body.y(), -0.5, 1e-12);
    EXPECT_NEAR(s.accel_body.z(), -9.81, 1e-12);

    pix::attach_imu_c(nullptr);
}
