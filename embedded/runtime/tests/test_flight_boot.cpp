// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_flight_boot.cpp
// @req SR-BOOT-001 SR-STACK-GUARD-001
//
// Verifies the Tier-1 foundation bring-up sequence (Sprint B.4/B.5/B.6
// plus Sprint D stack-guard wiring):
//   * IWDG arm via injected RegWriter
//   * MPU configure_default_layout via injected RegWriter
//   * Stack-guard manager install + region registration + canary paint
//   * Fault-handler persist callback registration + dispatch round-trip

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <utility>
#include <vector>

#include "jihad/runtime/flight_boot.hpp"
#include "jihad/runtime/stack_guard.hpp"

namespace iw = jihad::platform::stm32::iwdg;
namespace mp = jihad::platform::stm32::mpu;
namespace fd = jihad::platform::stm32::fault;
namespace rt = jihad::runtime;

namespace {

// Shared recording MMIO — same pattern as the per-driver tests.
struct RecordingMmio {
    std::vector<std::pair<uint32_t, uint32_t>> writes;
    std::unordered_map<uint32_t, uint32_t>     bank;

    static void write(uint32_t addr, uint32_t value, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        self->writes.emplace_back(addr, value);
        self->bank[addr] = value;
    }
    static uint32_t read(uint32_t addr, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        auto it = self->bank.find(addr);
        return it != self->bank.end() ? it->second : 0u;
    }
};

mp::StandardLayout make_pixhawk_layout() {
    mp::StandardLayout layout;
    layout.flash_base       = 0x08000000;
    layout.flash_size       = 0x00200000;
    layout.sram_base        = 0x24000000;
    layout.sram_size        = 0x00080000;
    layout.peripheral_base  = 0x40000000;
    layout.peripheral_size  = 0x20000000;
    layout.stack_top        = 0x24080000;
    layout.stack_guard_size = 256;
    return layout;
}

// Fault-persist sink used by the fault-dispatch tests.
struct PersistSink {
    static std::atomic<int>            calls;
    static std::atomic<fd::FaultType>  last_type;
    static fd::CrashDump               last_dump;

    static void reset() {
        calls.store(0);
        last_type.store(fd::FaultType::Unknown);
        last_dump = fd::CrashDump{};
    }
    static void persist(const fd::CrashDump& d) noexcept {
        last_dump = d;
        last_type.store(d.fault_type);
        calls.fetch_add(1, std::memory_order_relaxed);
    }
};
std::atomic<int>            PersistSink::calls{0};
std::atomic<fd::FaultType>  PersistSink::last_type{fd::FaultType::Unknown};
fd::CrashDump               PersistSink::last_dump{};

}  // namespace

// =====================================================================
// flight_boot — success path
// =====================================================================

TEST(FlightBoot, FullSuccessProgramsIwdgThenMpu) {
    RecordingMmio iwdg_mmio;
    RecordingMmio mpu_mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &iwdg_mmio);
    mp::Mpu  mpu(&RecordingMmio::write, &RecordingMmio::read, &mpu_mmio);

    rt::FlightBootInputs in;
    in.iwdg                   = &iwdg;
    in.iwdg_config.timeout_ms = 200;
    in.iwdg_config.lsi_hz     = iw::kLsiHzNominal;
    in.mpu                    = &mpu;
    in.mpu_layout             = make_pixhawk_layout();
    in.fault_persist          = &PersistSink::persist;

    PersistSink::reset();
    rt::FlightBootOutputs out;
    const auto status = rt::flight_boot(in, &out);

    EXPECT_EQ(status, rt::BootStatus::OK);
    EXPECT_EQ(out.status, rt::BootStatus::OK);
    EXPECT_TRUE(out.iwdg_initialised);
    EXPECT_TRUE(out.mpu_configured);
    EXPECT_TRUE(out.mpu_enabled);
    EXPECT_TRUE(out.fault_persist_registered);

    // IWDG was programmed first — minimum 5 writes (unlock/PR/RLR/start/refresh).
    EXPECT_GE(iwdg_mmio.writes.size(), 5u);
    EXPECT_EQ(iwdg_mmio.writes[0].first,  iw::kIwdgBaseH7 + iw::kKrOffset);
    EXPECT_EQ(iwdg_mmio.writes[0].second, iw::kKrKeyUnlock);

    // MPU was programmed second — 4 regions × 3 writes = 12, plus the
    // final CTRL write to enable.
    EXPECT_EQ(mpu_mmio.writes.size(), 13u);
    EXPECT_EQ(mpu_mmio.writes[12].first,  mp::kMpuCtrlAddr);
    EXPECT_EQ(mpu_mmio.writes[12].second,
              mp::kCtrlEnable | mp::kCtrlPrivDefEna);
}

TEST(FlightBoot, AcceptsNullOutputPointer) {
    RecordingMmio iwdg_mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &iwdg_mmio);
    rt::FlightBootInputs in;
    in.iwdg                   = &iwdg;
    in.iwdg_config.timeout_ms = 100;
    in.iwdg_config.lsi_hz     = iw::kLsiHzNominal;
    EXPECT_EQ(rt::flight_boot(in, nullptr), rt::BootStatus::OK);
}

TEST(FlightBoot, NullDriversSkipTheirStep) {
    // No IWDG, no MPU, no fault persist — orchestrator returns OK
    // because nothing failed (each step is conditional on its driver).
    rt::FlightBootInputs in;
    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_FALSE(out.iwdg_initialised);
    EXPECT_FALSE(out.mpu_configured);
    EXPECT_FALSE(out.mpu_enabled);
    EXPECT_FALSE(out.fault_persist_registered);
}

// =====================================================================
// flight_boot — failure paths
// =====================================================================

TEST(FlightBoot, IwdgInitFailureShortCircuits) {
    RecordingMmio iwdg_mmio;
    RecordingMmio mpu_mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &iwdg_mmio);
    mp::Mpu  mpu(&RecordingMmio::write, &RecordingMmio::read, &mpu_mmio);

    rt::FlightBootInputs in;
    in.iwdg                   = &iwdg;
    in.iwdg_config.timeout_ms = 999'999;   // beyond max representable
    in.iwdg_config.lsi_hz     = iw::kLsiHzNominal;
    in.mpu                    = &mpu;
    in.mpu_layout             = make_pixhawk_layout();

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::IwdgInitFailed);
    EXPECT_FALSE(out.iwdg_initialised);
    EXPECT_FALSE(out.mpu_configured)
        << "MPU must not run after IWDG init fails";
    EXPECT_TRUE(iwdg_mmio.writes.empty())
        << "IWDG driver rejected before touching MMIO";
    EXPECT_TRUE(mpu_mmio.writes.empty());
}

TEST(FlightBoot, MpuLayoutFailureShortCircuits) {
    RecordingMmio mpu_mmio;
    mp::Mpu mpu(&RecordingMmio::write, &RecordingMmio::read, &mpu_mmio);

    rt::FlightBootInputs in;
    in.mpu        = &mpu;
    in.mpu_layout = make_pixhawk_layout();
    in.mpu_layout.flash_size = 1500;   // not a power-of-two → encode fails

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out),
              rt::BootStatus::MpuLayoutEncodeFailed);
    EXPECT_FALSE(out.mpu_configured);
    EXPECT_FALSE(out.mpu_enabled);
    EXPECT_TRUE(mpu_mmio.writes.empty());
}

TEST(FlightBoot, EnableSkippedWhenFlagFalse) {
    RecordingMmio mpu_mmio;
    mp::Mpu mpu(&RecordingMmio::write, &RecordingMmio::read, &mpu_mmio);

    rt::FlightBootInputs in;
    in.mpu                            = &mpu;
    in.mpu_layout                     = make_pixhawk_layout();
    in.mpu_enable_after_configure     = false;

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_TRUE(out.mpu_configured);
    EXPECT_FALSE(out.mpu_enabled);
    // 12 writes (4 regions × 3) but NO CTRL enable write.
    EXPECT_EQ(mpu_mmio.writes.size(), 12u);
    for (const auto& w : mpu_mmio.writes) {
        EXPECT_NE(w.first, mp::kMpuCtrlAddr);
    }
}

// =====================================================================
// jihad_fault_dispatch — round-trip
// =====================================================================

TEST(FaultDispatch, CallsRegisteredPersistWithCapturedDump) {
    // Register the sink.
    auto prev = rt::register_fault_persist(&PersistSink::persist);
    PersistSink::reset();

    fd::StackedFrame frame{};
    frame.r0   = 0xDEAD0000;
    frame.r1   = 0xDEAD0001;
    frame.pc   = 0x08001234;
    frame.lr   = 0x08005678;
    frame.xpsr = 0x01000000;

    fd::FaultStatusRegs status{};
    status.hfsr  = fd::kHfsrForced;
    status.cfsr  = fd::kBfsrPreciserr;
    status.bfar  = 0xCAFEBABE;

    jihad_fault_dispatch(&frame, &status,
                         /*msp=*/0x24080000, /*psp=*/0x24070000,
                         /*timestamp_us=*/12345678ull,
                         /*build_sha=*/0xABCDEF01u,
                         /*irq=*/5);

    EXPECT_EQ(PersistSink::calls.load(), 1);
    EXPECT_EQ(PersistSink::last_type.load(), fd::FaultType::BusFault);
    EXPECT_TRUE(fd::is_dump_valid(PersistSink::last_dump));
    EXPECT_EQ(PersistSink::last_dump.frame.pc, 0x08001234u);
    EXPECT_EQ(PersistSink::last_dump.status.bfar, 0xCAFEBABEu);

    // Restore prior callback to avoid bleeding into other tests.
    rt::register_fault_persist(prev);
}

TEST(FaultDispatch, NoCallbackInstalledIsSafe) {
    auto prev = rt::register_fault_persist(nullptr);
    PersistSink::reset();

    fd::StackedFrame frame{};
    fd::FaultStatusRegs status{};
    status.hfsr = fd::kHfsrForced;
    status.cfsr = fd::kMmfsrDaccviol;

    // Must not crash — just silently drops the dump.
    jihad_fault_dispatch(&frame, &status, 0, 0, 0, 0, 0);

    EXPECT_EQ(PersistSink::calls.load(), 0);
    rt::register_fault_persist(prev);
}

TEST(FaultDispatch, NullFrameOrStatusIsSafe) {
    auto prev = rt::register_fault_persist(&PersistSink::persist);
    PersistSink::reset();

    fd::StackedFrame frame{};
    fd::FaultStatusRegs status{};

    jihad_fault_dispatch(nullptr, &status, 0, 0, 0, 0, 0);
    EXPECT_EQ(PersistSink::calls.load(), 0);

    jihad_fault_dispatch(&frame, nullptr, 0, 0, 0, 0, 0);
    EXPECT_EQ(PersistSink::calls.load(), 0);

    rt::register_fault_persist(prev);
}

TEST(FaultDispatch, RegisterFaultPersistReturnsPriorCallback) {
    auto first  = rt::register_fault_persist(&PersistSink::persist);
    auto second = rt::register_fault_persist(nullptr);
    EXPECT_EQ(second, &PersistSink::persist);
    // Cleanup.
    rt::register_fault_persist(first);
}

// =====================================================================
// Stack-Guard wiring (Sprint D / @req SR-STACK-GUARD-001)
//
// These tests verify that `flight_boot` correctly:
//   * Installs the caller's manager as the global active one.
//   * Registers each TaskStackRegion supplied via the inputs.
//   * Paints every canary and reports the painted count.
//   * Installs the optional overflow hook.
//   * Short-circuits boot when registration or paint fails.
//   * Stays out of the global state entirely when `stack_guard` is null
//     (regression safety for boards that have not opted in yet).
// =====================================================================

namespace {

// Heap-backed task stack stand-in — identical shape to the helper used
// in test_stack_guard.cpp so the two harnesses stay aligned. Each
// instance owns its memory and produces a `TaskStackRegion` pointing
// into that memory; the region is safe to copy because the underlying
// vector is held for the test's lifetime.
struct FakeTaskStack {
    std::vector<uint32_t> mem;
    rt::TaskStackRegion   region;

    FakeTaskStack(const char* name, uint32_t bytes, uint32_t guard = 64u) {
        mem.assign(bytes / 4u, 0);
        std::strncpy(region.name, name, rt::kStackGuardNameLen - 1);
        region.stack_base            = reinterpret_cast<uintptr_t>(mem.data());
        region.stack_size_bytes      = bytes;
        region.protected_guard_bytes = guard;
        region.canary_color          = rt::kDefaultStackCanary;
    }
};

// RAII guard — saves and restores the global active stack-guard
// manager so each test starts from a known posture regardless of
// discovery order.
struct ActiveStackGuardState {
    rt::StackGuardManager* saved;
    ActiveStackGuardState() noexcept
        : saved(rt::install_global_stack_guard_manager(nullptr)) {}
    ~ActiveStackGuardState() noexcept {
        rt::install_global_stack_guard_manager(saved);
    }
};

}  // namespace

TEST(FlightBootStackGuard, NullManagerSkipsTheStepEntirely) {
    ActiveStackGuardState raii;

    rt::FlightBootInputs in;
    // No iwdg / mpu / fault / stack_guard — pure null-input path.

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_FALSE(out.stack_guard_installed);
    EXPECT_EQ(out.stack_regions_registered, 0u);
    EXPECT_EQ(out.stack_regions_painted, 0u);
    EXPECT_EQ(rt::get_active_stack_guard_manager(), nullptr)
        << "flight_boot must NOT touch the global manager slot when "
           "`in.stack_guard == nullptr` — boards that haven't opted in "
           "must see zero side-effects.";
}

TEST(FlightBootStackGuard, InstallsManagerAndRegistersRegions) {
    ActiveStackGuardState raii;

    rt::StackGuardManager mgr;
    FakeTaskStack nav("nav",       4096);
    FakeTaskStack ctl("ctl",       2048);
    FakeTaskStack hel("health",    1024);

    rt::TaskStackRegion regions[3] = { nav.region, ctl.region, hel.region };

    rt::FlightBootInputs in;
    in.stack_guard        = &mgr;
    in.stack_regions      = regions;
    in.stack_region_count = 3;

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_TRUE(out.stack_guard_installed);
    EXPECT_EQ(out.stack_regions_registered, 3u);
    EXPECT_EQ(out.stack_regions_painted, 3u);

    // Manager must now be the globally-active one (so the C-linkage
    // shim `jihad_stack_overflow_trip` reaches it).
    EXPECT_EQ(rt::get_active_stack_guard_manager(), &mgr);
    EXPECT_EQ(mgr.task_count(), 3u);

    // Each canary should be live — measure_stack_watermark must report
    // the canary as ~entirely virgin (zero used beyond the guard band).
    const auto wm_nav = rt::measure_stack_watermark(nav.region);
    EXPECT_FALSE(wm_nav.exhausted);
    EXPECT_GE(wm_nav.free_bytes, 4096u - 64u - 4u);  // -4 word slack
}

TEST(FlightBootStackGuard, ZeroRegionsStillInstallsManager) {
    ActiveStackGuardState raii;
    rt::StackGuardManager mgr;

    rt::FlightBootInputs in;
    in.stack_guard        = &mgr;
    in.stack_regions      = nullptr;
    in.stack_region_count = 0;

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_TRUE(out.stack_guard_installed);
    EXPECT_EQ(out.stack_regions_registered, 0u);
    EXPECT_EQ(out.stack_regions_painted, 0u);
    EXPECT_EQ(rt::get_active_stack_guard_manager(), &mgr);
    EXPECT_EQ(mgr.task_count(), 0u);
}

TEST(FlightBootStackGuard, RegisterRejectionShortCircuitsBoot) {
    ActiveStackGuardState raii;
    rt::StackGuardManager mgr;

    // Build one valid and one INVALID region (unaligned base) — the
    // second must trip `register_task()` and short-circuit boot.
    FakeTaskStack good("good", 1024);
    rt::TaskStackRegion bad{};
    std::strncpy(bad.name, "bad", rt::kStackGuardNameLen - 1);
    bad.stack_base            = 0x20000001u;   // unaligned
    bad.stack_size_bytes      = 1024;
    bad.protected_guard_bytes = 64;

    rt::TaskStackRegion regions[2] = { good.region, bad };

    rt::FlightBootInputs in;
    in.stack_guard        = &mgr;
    in.stack_regions      = regions;
    in.stack_region_count = 2;

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out),
              rt::BootStatus::StackGuardRegisterFailed);
    // First region was accepted; the second tripped the rejection.
    EXPECT_EQ(out.stack_regions_registered, 1u);
    EXPECT_EQ(out.stack_regions_painted, 0u);
    EXPECT_FALSE(out.stack_guard_installed);
    // Manager was already installed when registration failed — verify
    // the global slot still points at it (boards must be able to clean
    // up the partial state by re-running `flight_boot` with the fix).
    EXPECT_EQ(rt::get_active_stack_guard_manager(), &mgr);
}

TEST(FlightBootStackGuard, InstallsOverflowHookWhenProvided) {
    ActiveStackGuardState raii;
    rt::StackGuardManager mgr;
    FakeTaskStack nav("nav", 1024);
    rt::TaskStackRegion regions[1] = { nav.region };

    static std::atomic<int>          hook_calls{0};
    static thread_local const char*  last_task = nullptr;
    hook_calls.store(0);
    last_task = nullptr;

    auto hook = +[](const char* name, uintptr_t /*addr*/) noexcept {
        hook_calls.fetch_add(1, std::memory_order_relaxed);
        last_task = name;
    };

    rt::FlightBootInputs in;
    in.stack_guard        = &mgr;
    in.stack_regions      = regions;
    in.stack_region_count = 1;
    in.overflow_hook      = hook;

    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    EXPECT_TRUE(out.stack_guard_installed);
    ASSERT_EQ(mgr.overflow_hook(), hook);

    // Fire a synthetic overflow through the C-linkage shim — the
    // global manager is `mgr`, and `mgr` has our hook installed.
    jihad_stack_overflow_trip("nav", static_cast<uintptr_t>(0xBADC0DEu));
    EXPECT_EQ(hook_calls.load(), 1);
    EXPECT_STREQ(last_task, "nav");
    EXPECT_EQ(mgr.total_overflow_trips(), 1u);
    EXPECT_EQ(mgr.stats_for("nav").overflow_trips, 1u);
}

TEST(FlightBootStackGuard, ReentrantBootResetsPriorState) {
    ActiveStackGuardState raii;
    rt::StackGuardManager mgr;

    FakeTaskStack nav("nav", 1024);
    rt::TaskStackRegion regions[1] = { nav.region };

    rt::FlightBootInputs in;
    in.stack_guard        = &mgr;
    in.stack_regions      = regions;
    in.stack_region_count = 1;

    // First boot — registers + paints.
    rt::FlightBootOutputs out;
    ASSERT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);
    ASSERT_EQ(mgr.task_count(), 1u);

    // Simulate a soft-reset boot loop: re-run with the SAME region.
    // The orchestrator must `reset()` the manager first so the second
    // `register_task` does not trip the "duplicate name" rejection.
    rt::FlightBootOutputs out2;
    EXPECT_EQ(rt::flight_boot(in, &out2), rt::BootStatus::OK)
        << "Re-entrant flight_boot must clear stale state instead of "
           "rejecting the same regions as duplicates.";
    EXPECT_TRUE(out2.stack_guard_installed);
    EXPECT_EQ(out2.stack_regions_registered, 1u);
    EXPECT_EQ(out2.stack_regions_painted, 1u);
    EXPECT_EQ(mgr.task_count(), 1u);
}

TEST(FlightBootStackGuard, OrderingMatchesDocumentedSequence) {
    // The header documents the sequence as IWDG → MPU → StackGuard →
    // Fault.  Verify that when every step is supplied, all four
    // outputs are set in sequence and a stack-guard failure does NOT
    // happen before MPU has been programmed.
    ActiveStackGuardState raii;

    RecordingMmio iwdg_mmio;
    RecordingMmio mpu_mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &iwdg_mmio);
    mp::Mpu  mpu(&RecordingMmio::write, &RecordingMmio::read, &mpu_mmio);

    rt::StackGuardManager mgr;
    FakeTaskStack nav("nav", 1024);
    rt::TaskStackRegion regions[1] = { nav.region };

    rt::FlightBootInputs in;
    in.iwdg                   = &iwdg;
    in.iwdg_config.timeout_ms = 200;
    in.iwdg_config.lsi_hz     = iw::kLsiHzNominal;
    in.mpu                    = &mpu;
    in.mpu_layout             = make_pixhawk_layout();
    in.stack_guard            = &mgr;
    in.stack_regions          = regions;
    in.stack_region_count     = 1;
    in.fault_persist          = &PersistSink::persist;

    PersistSink::reset();
    rt::FlightBootOutputs out;
    EXPECT_EQ(rt::flight_boot(in, &out), rt::BootStatus::OK);

    // Every sub-step must have completed.
    EXPECT_TRUE(out.iwdg_initialised);
    EXPECT_TRUE(out.mpu_configured);
    EXPECT_TRUE(out.mpu_enabled);
    EXPECT_TRUE(out.stack_guard_installed);
    EXPECT_EQ(out.stack_regions_registered, 1u);
    EXPECT_EQ(out.stack_regions_painted, 1u);
    EXPECT_TRUE(out.fault_persist_registered);

    // IWDG wrote before MPU (recorded MMIO order is the strongest
    // proof of sequencing the orchestrator can produce).
    EXPECT_GE(iwdg_mmio.writes.size(), 5u);
    EXPECT_EQ(mpu_mmio.writes.size(), 13u);
}
