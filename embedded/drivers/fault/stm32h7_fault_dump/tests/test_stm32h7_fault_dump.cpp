// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/fault/stm32h7_fault_dump/tests/test_stm32h7_fault_dump.cpp
//
// @req SR-FAULT-001
// @req SR-DRV-FAULT-DUMP-001
//
// Host-side GTest fixture for `Stm32H7FaultDumpDriver`. Coverage:
//
//   * write/read/clear/is_valid contract (IFaultPersist surface)
//   * check_on_boot() recovery state machine across the 4 outcomes
//   * Singleton bind/persist callback dispatch
//   * Hook bypass when null (subset verification)
//   * Auto-clear behaviour (on-recovery + on-invalid)
//   * Edge cases: empty BBSRAM (cold boot), corrupted CRC,
//     wrong magic, null base pointer, undersized backing buffer
//
// The "BBSRAM" is a heap-allocated 4 KB buffer aligned to 8 bytes.
// This matches the real STM32H7 Backup SRAM size + alignment, so the
// driver exercises the same code paths it would on silicon.

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

#include "../stm32h7_fault_dump.hpp"

namespace dfa = jihad::drivers::fault;
namespace jpf = jihad::platform::stm32::fault;

// ─────────────────────────────────────────────────────────────────────
// Helpers — produce a known-good CrashDump for testing
// ─────────────────────────────────────────────────────────────────────

namespace {

jpf::CrashDump make_valid_dump(uint32_t pc      = 0x08023ABC,
                               uint32_t cfsr    = 0x00000400,  // INVPC
                               uint64_t ts_us   = 1'234'567'000u) {
    jpf::StackedFrame frame{};
    frame.r0  = 0xDEADBEEFu;
    frame.r1  = 0x12345678u;
    frame.r2  = 0xAABBCCDDu;
    frame.r3  = 0x55667788u;
    frame.r12 = 0x90A0B0C0u;
    frame.lr  = 0xFFFFFFFDu;       // EXC_RETURN — thread mode + PSP
    frame.pc  = pc;
    frame.xpsr = 0x21000000u;

    jpf::FaultStatusRegs status{};
    status.hfsr  = 0x40000000u;     // FORCED
    status.cfsr  = cfsr;
    status.mmfar = 0;
    status.bfar  = 0;

    jpf::CrashDump d;
    jpf::capture(d, frame, status,
                 /*msp*/ 0x20000FF0u,
                 /*psp*/ 0x20004000u,
                 ts_us,
                 /*build_sha*/ 0xC0FFEE42u,
                 /*exception_irq*/ 3);
    return d;
}

// Wrapper that owns the heap-backed BBSRAM mock + a driver pointing at it.
class FaultDumpFixture : public ::testing::Test {
public:
    static constexpr std::size_t kBbsramSize = 4096;

    void SetUp() override {
        buffer_.fill(0);
    }

    volatile uint8_t* bbsram() noexcept {
        return reinterpret_cast<volatile uint8_t*>(buffer_.data());
    }

    // Build a driver wired to the heap-backed buffer.
    dfa::Stm32H7FaultDumpDriver make_driver(
        dfa::Stm32H7FaultDumpConfig cfg = {}) {
        return dfa::Stm32H7FaultDumpDriver(bbsram(), kBbsramSize, cfg);
    }

protected:
    alignas(8) std::array<uint8_t, kBbsramSize> buffer_{};
};

// Hook spy — records every beacon_emit invocation.
struct BeaconSpy {
    int                fires       = 0;
    jpf::CrashDump     last_dump{};
    static void on_beacon(const jpf::CrashDump& d, void* user) noexcept {
        auto* self = static_cast<BeaconSpy*>(user);
        ++self->fires;
        self->last_dump = d;
    }
};

dfa::Stm32H7FaultDumpConfig with_beacon(BeaconSpy* spy,
                                       bool auto_clear_on_recovery = true,
                                       bool auto_clear_invalid     = true) {
    dfa::Stm32H7FaultDumpConfig cfg;
    cfg.hooks.beacon_emit          = &BeaconSpy::on_beacon;
    cfg.hooks.user                 = spy;
    cfg.auto_clear_on_recovery     = auto_clear_on_recovery;
    cfg.auto_clear_invalid         = auto_clear_invalid;
    return cfg;
}

}  // namespace

// =====================================================================
// IFaultPersist contract — write / read / clear / is_valid
// =====================================================================

TEST_F(FaultDumpFixture, WriteThenReadRoundtripsExactly) {
    auto drv  = make_driver();
    auto sent = make_valid_dump();
    EXPECT_TRUE(drv.write(sent));
    jpf::CrashDump got;
    EXPECT_TRUE(drv.read(got));
    EXPECT_EQ(std::memcmp(&sent, &got, sizeof(jpf::CrashDump)), 0);
    EXPECT_EQ(drv.write_count(), 1u);
}

TEST_F(FaultDumpFixture, WriteOverwritesPreviousDump) {
    auto drv = make_driver();
    auto a = make_valid_dump(0xAAAA0000u);
    auto b = make_valid_dump(0xBBBB0000u);
    drv.write(a);
    drv.write(b);
    jpf::CrashDump got;
    drv.read(got);
    EXPECT_EQ(got.frame.pc, 0xBBBB0000u);
    EXPECT_EQ(drv.write_count(), 2u);
}

TEST_F(FaultDumpFixture, ClearMakesIsValidFalse) {
    auto drv = make_driver();
    drv.write(make_valid_dump());
    EXPECT_TRUE(drv.is_valid());
    EXPECT_TRUE(drv.clear());
    EXPECT_FALSE(drv.is_valid());
}

TEST_F(FaultDumpFixture, ClearIsIdempotent) {
    auto drv = make_driver();
    EXPECT_TRUE(drv.clear());
    EXPECT_TRUE(drv.clear());     // second call must not blow up
    EXPECT_FALSE(drv.is_valid());
}

TEST_F(FaultDumpFixture, IsValidTrueOnlyAfterValidWrite) {
    auto drv = make_driver();
    EXPECT_FALSE(drv.is_valid());           // empty backing
    drv.write(make_valid_dump());
    EXPECT_TRUE(drv.is_valid());
}

TEST_F(FaultDumpFixture, IsValidFalseAfterCrcCorruption) {
    auto drv = make_driver();
    drv.write(make_valid_dump());
    EXPECT_TRUE(drv.is_valid());
    // Flip a byte inside the body (not the trailing CRC field) — the
    // recomputed CRC will mismatch.
    buffer_[4] ^= 0xFFu;                    // version field
    EXPECT_FALSE(drv.is_valid());
}

TEST_F(FaultDumpFixture, IsValidFalseAfterMagicCorruption) {
    auto drv = make_driver();
    drv.write(make_valid_dump());
    // Stomp the magic word.
    buffer_[0] = 0;
    EXPECT_FALSE(drv.is_valid());
}

// ---------------------------------------------------------------------
// Edge-case configurations
// ---------------------------------------------------------------------

TEST(FaultDumpEdge, NullBaseRejectsAllOps) {
    dfa::Stm32H7FaultDumpDriver drv(nullptr, 0);
    EXPECT_FALSE(drv.write(make_valid_dump()));
    jpf::CrashDump out;
    EXPECT_FALSE(drv.read(out));
    EXPECT_FALSE(drv.clear());
    EXPECT_FALSE(drv.is_valid());
    EXPECT_EQ(drv.write_count(), 0u);
}

TEST(FaultDumpEdge, UndersizedBackingRejectsWrite) {
    std::array<uint8_t, 16> tiny{};         // too small for a CrashDump
    dfa::Stm32H7FaultDumpDriver drv(
        reinterpret_cast<volatile uint8_t*>(tiny.data()), tiny.size());
    EXPECT_FALSE(drv.write(make_valid_dump()));
    jpf::CrashDump out;
    EXPECT_FALSE(drv.read(out));
}

TEST_F(FaultDumpFixture, BackingSizeAccessor) {
    auto drv = make_driver();
    EXPECT_EQ(drv.backing_size_bytes(), kBbsramSize);
}

// =====================================================================
// check_on_boot() — recovery state machine
// =====================================================================

TEST_F(FaultDumpFixture, BootRecoveryNoPriorCrashOnColdBoot) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    // BBSRAM is zero-filled by SetUp() — first ever boot.
    const auto result = drv.check_on_boot();
    EXPECT_EQ(result, dfa::FaultRecoveryResult::NoPriorCrash);
    EXPECT_EQ(spy.fires, 0);
    EXPECT_EQ(drv.recovery_count(), 1u);
    EXPECT_EQ(drv.last_recovery_result(),
              dfa::FaultRecoveryResult::NoPriorCrash);
}

TEST_F(FaultDumpFixture, BootRecoveryValidDumpEmitsBeaconAndClears) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    drv.write(make_valid_dump(/*pc=*/0xCAFEBABEu));

    const auto result = drv.check_on_boot();
    EXPECT_EQ(result, dfa::FaultRecoveryResult::ValidDumpRecovered);
    ASSERT_EQ(spy.fires, 1);
    EXPECT_EQ(spy.last_dump.frame.pc, 0xCAFEBABEu);

    // BBSRAM cleared after recovery (auto_clear_on_recovery default true).
    EXPECT_FALSE(drv.is_valid());
    EXPECT_EQ(drv.recovery_count(), 1u);
}

TEST_F(FaultDumpFixture, BootRecoveryValidDumpKeepsDataWhenAutoClearOff) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy,
                                       /*auto_clear_on_recovery=*/false));
    drv.write(make_valid_dump());

    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::ValidDumpRecovered);
    EXPECT_EQ(spy.fires, 1);
    EXPECT_TRUE(drv.is_valid());            // still there
}

TEST_F(FaultDumpFixture, BootRecoveryInvalidDumpIsCleared) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    drv.write(make_valid_dump());
    // Corrupt the CRC — bytes 80..83 are the CRC field (offset 80).
    buffer_[80] ^= 0xFFu;

    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::InvalidDumpCleared);
    EXPECT_EQ(spy.fires, 0);                // beacon does NOT fire
    EXPECT_FALSE(drv.is_valid());           // cleared
}

TEST_F(FaultDumpFixture, BootRecoveryInvalidDumpKeptWhenAutoClearOff) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy,
                                       /*auto_clear_on_recovery=*/true,
                                       /*auto_clear_invalid=*/false));
    drv.write(make_valid_dump());
    buffer_[80] ^= 0xFFu;                   // corrupt CRC

    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::InvalidDumpCleared);
    EXPECT_EQ(spy.fires, 0);
    // NOT cleared — auto_clear_invalid was off.
    EXPECT_FALSE(drv.is_valid());           // still invalid
    EXPECT_NE(buffer_[0], 0);               // magic byte still present
}

TEST_F(FaultDumpFixture, BootRecoveryDistinguishesEmptyFromCorrupt) {
    // Empty BBSRAM (magic = 0) → NoPriorCrash, beacon NOT fired.
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::NoPriorCrash);

    // Re-arm with a corrupt magic (non-zero but wrong) → InvalidDumpCleared.
    buffer_[0] = 0xAA;
    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::InvalidDumpCleared);
    EXPECT_EQ(spy.fires, 0);
}

TEST_F(FaultDumpFixture, BootRecoveryHookNullDoesNotCrash) {
    auto drv = make_driver();               // no hooks
    drv.write(make_valid_dump());
    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::ValidDumpRecovered);
    // Should still clear (auto_clear_on_recovery default = true).
    EXPECT_FALSE(drv.is_valid());
}

TEST_F(FaultDumpFixture, BootRecoveryIdempotentAfterClearing) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    drv.write(make_valid_dump());

    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::ValidDumpRecovered);
    EXPECT_EQ(spy.fires, 1);

    // Second call — BBSRAM was cleared, so NoPriorCrash, no beacon.
    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::NoPriorCrash);
    EXPECT_EQ(spy.fires, 1);                // still 1, not 2
    EXPECT_EQ(drv.recovery_count(), 2u);
}

// =====================================================================
// Singleton wiring — persist_callback dispatch
// =====================================================================

TEST_F(FaultDumpFixture, PersistCallbackDispatchesToBoundSingleton) {
    auto drv = make_driver();
    auto* prev = dfa::Stm32H7FaultDumpDriver::bind_singleton(&drv);
    EXPECT_EQ(prev, nullptr);

    dfa::Stm32H7FaultDumpDriver::persist_callback(make_valid_dump());
    EXPECT_TRUE(drv.is_valid());
    EXPECT_EQ(drv.write_count(), 1u);

    // Unbind for the next test.
    dfa::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
}

TEST(FaultDumpSingleton, PersistCallbackWithoutBindIsSilentNoop) {
    // Make sure no other test left a binding hanging.
    dfa::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
    // Just verify it doesn't crash.
    dfa::Stm32H7FaultDumpDriver::persist_callback(
        []() {
            jpf::CrashDump d{};
            d.magic = 0x4A485244u;
            return d;
        }());
}

TEST_F(FaultDumpFixture, RebindReplacesPreviousSingleton) {
    auto drv_a = make_driver();
    std::array<uint8_t, kBbsramSize> buf_b{};
    dfa::Stm32H7FaultDumpDriver drv_b(
        reinterpret_cast<volatile uint8_t*>(buf_b.data()), buf_b.size());

    dfa::Stm32H7FaultDumpDriver::bind_singleton(&drv_a);
    auto* prev = dfa::Stm32H7FaultDumpDriver::bind_singleton(&drv_b);
    EXPECT_EQ(prev, &drv_a);

    dfa::Stm32H7FaultDumpDriver::persist_callback(make_valid_dump());
    EXPECT_FALSE(drv_a.is_valid());         // A unchanged
    EXPECT_TRUE(drv_b.is_valid());          // B got the write
    EXPECT_EQ(drv_a.write_count(), 0u);
    EXPECT_EQ(drv_b.write_count(), 1u);

    dfa::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
}

// =====================================================================
// Telemetry / audit accessors
// =====================================================================

TEST_F(FaultDumpFixture, WriteCountAccumulates) {
    auto drv = make_driver();
    for (int i = 0; i < 5; ++i) drv.write(make_valid_dump());
    EXPECT_EQ(drv.write_count(), 5u);
}

TEST_F(FaultDumpFixture, RecoveryCountAccumulates) {
    auto drv = make_driver();
    drv.check_on_boot();
    drv.check_on_boot();
    drv.check_on_boot();
    EXPECT_EQ(drv.recovery_count(), 3u);
}

TEST_F(FaultDumpFixture, LastRecoveryResultTracksCalls) {
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));

    drv.check_on_boot();
    EXPECT_EQ(drv.last_recovery_result(),
              dfa::FaultRecoveryResult::NoPriorCrash);

    drv.write(make_valid_dump());
    drv.check_on_boot();
    EXPECT_EQ(drv.last_recovery_result(),
              dfa::FaultRecoveryResult::ValidDumpRecovered);
}

// =====================================================================
// Contract & end-to-end with capture()
// =====================================================================

TEST_F(FaultDumpFixture, ImplementsIFaultPersistInterface) {
    auto drv = make_driver();
    jihad::runtime::IFaultPersist* iface = &drv;
    EXPECT_NE(iface, nullptr);
    auto d = make_valid_dump();
    EXPECT_TRUE(iface->write(d));
    EXPECT_TRUE(iface->is_valid());
    jpf::CrashDump got;
    EXPECT_TRUE(iface->read(got));
    EXPECT_TRUE(iface->clear());
    EXPECT_FALSE(iface->is_valid());
}

TEST_F(FaultDumpFixture, EndToEndFaultCaptureFlow) {
    // Simulate the actual fault dispatch sequence:
    //   1. asm thunk → jihad_fault_dispatch → fault::capture()
    //   2. persist_callback → bound singleton → write()
    //   3. (reboot)
    //   4. boot reads back → fault::is_dump_valid()
    BeaconSpy spy;
    auto drv = make_driver(with_beacon(&spy));
    dfa::Stm32H7FaultDumpDriver::bind_singleton(&drv);

    // Step 1+2: handler-time capture + persist.
    auto d = make_valid_dump(/*pc=*/0x08001234u,
                             /*cfsr=*/0x00000080u);   // PRECISERR
    dfa::Stm32H7FaultDumpDriver::persist_callback(d);

    // Step 3+4: reboot would clear RAM but BBSRAM survives. The driver
    // sees a valid dump → fires beacon → clears.
    EXPECT_EQ(drv.check_on_boot(),
              dfa::FaultRecoveryResult::ValidDumpRecovered);
    ASSERT_EQ(spy.fires, 1);
    EXPECT_EQ(spy.last_dump.frame.pc, 0x08001234u);
    EXPECT_EQ(spy.last_dump.status.cfsr, 0x00000080u);
    EXPECT_FALSE(drv.is_valid());

    dfa::Stm32H7FaultDumpDriver::bind_singleton(nullptr);
}
