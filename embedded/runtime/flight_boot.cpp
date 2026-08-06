// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/flight_boot.cpp
// @req SR-BOOT-001 SR-STACK-GUARD-001

#include "jihad/runtime/flight_boot.hpp"

#include <atomic>

namespace jihad::runtime {

namespace {

// Persist callback — installed by `register_fault_persist()`, consumed
// by `jihad_fault_dispatch()`.  Atomic so a fault can read it
// concurrently with init even if the developer makes a mistake (write
// happens once during boot; reads happen in fault handler context).
std::atomic<FlightBootInputs::PersistFn> g_fault_persist{nullptr};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// flight_boot — canonical Tier-1 foundation bring-up
// ─────────────────────────────────────────────────────────────────────

BootStatus flight_boot(const FlightBootInputs& in, FlightBootOutputs* out) noexcept
{
    FlightBootOutputs sink;
    if (out == nullptr) out = &sink;
    *out = FlightBootOutputs{};

    // 1. IWDG — armed first so any subsequent hang is auto-reset.
    if (in.iwdg != nullptr) {
        if (!in.iwdg->init(in.iwdg_config)) {
            out->status = BootStatus::IwdgInitFailed;
            return out->status;
        }
        out->iwdg_initialised = true;
    }

    // 2. MPU — configured + enabled before scheduler start.
    if (in.mpu != nullptr) {
        // Validate the layout encodes cleanly before touching MMIO.
        platform::stm32::mpu::RegionRegs probe[4];
        if (!platform::stm32::mpu::make_default_layout(in.mpu_layout, probe)) {
            out->status = BootStatus::MpuLayoutEncodeFailed;
            return out->status;
        }
        if (!in.mpu->configure_default_layout(in.mpu_layout)) {
            out->status = BootStatus::MpuConfigureFailed;
            return out->status;
        }
        out->mpu_configured = true;

        if (in.mpu_enable_after_configure) {
            in.mpu->enable_with_default_map();
            out->mpu_enabled = true;
        }
    }

    // 3. Stack guard (Sprint D / @req SR-STACK-GUARD-001) — install the
    //    caller's manager as the global active one so the C-linkage
    //    overflow shim has a target, then register + paint every task
    //    region the board supplied.  Skipped entirely when
    //    `in.stack_guard == nullptr` (pre-Sprint-D behaviour).
    //
    //    Ordering rationale: this must happen AFTER MPU is enabled
    //    (step 2) so the MPU-protected guard band exists; it must
    //    happen BEFORE step 4 (fault registration) so that any
    //    pre-scheduler fault that survives MemManage handling reaches a
    //    manager whose `last_overflow_task` slot is meaningful.
    if (in.stack_guard != nullptr) {
        // Wipe any previous in-flight state so a re-entrant call (e.g.
        // a soft-reset boot loop) starts from a known posture.
        in.stack_guard->reset();
        (void)install_global_stack_guard_manager(in.stack_guard);

        if (in.stack_regions != nullptr && in.stack_region_count > 0) {
            for (uint8_t i = 0; i < in.stack_region_count; ++i) {
                if (!in.stack_guard->register_task(in.stack_regions[i])) {
                    out->status = BootStatus::StackGuardRegisterFailed;
                    return out->status;
                }
                ++out->stack_regions_registered;
            }

            const uint8_t painted = in.stack_guard->paint_all_canaries();
            out->stack_regions_painted = painted;
            if (painted != out->stack_regions_registered) {
                out->status = BootStatus::StackGuardPaintFailed;
                return out->status;
            }
        }

        if (in.overflow_hook != nullptr) {
            in.stack_guard->install_overflow_hook(in.overflow_hook);
        }
        out->stack_guard_installed = true;
    }

    // 4. Fault handler — register the persist callback.  The asm thunk
    //    is wired at link time (vector table in startup.S) and is a
    //    no-op on host.
    if (in.fault_persist != nullptr) {
        register_fault_persist(in.fault_persist);
        out->fault_persist_registered = true;
    }

    out->status = BootStatus::OK;
    return out->status;
}

// ─────────────────────────────────────────────────────────────────────
// Fault-handler dispatch surface
// ─────────────────────────────────────────────────────────────────────

FlightBootInputs::PersistFn
register_fault_persist(FlightBootInputs::PersistFn fn) noexcept
{
    return g_fault_persist.exchange(fn, std::memory_order_release);
}

}  // namespace jihad::runtime

// ─────────────────────────────────────────────────────────────────────
// Global C-linkage entry point used by the asm thunk.
// ─────────────────────────────────────────────────────────────────────

extern "C" void jihad_fault_dispatch(
    const ::jihad::platform::stm32::fault::StackedFrame*    frame,
    const ::jihad::platform::stm32::fault::FaultStatusRegs* status,
    uint32_t                                                msp,
    uint32_t                                                psp,
    uint64_t                                                timestamp_us,
    uint32_t                                                build_sha,
    uint8_t                                                 exception_irq) noexcept
{
    if (frame == nullptr || status == nullptr) {
        return;  // can't capture without inputs — assembly bug
    }

    ::jihad::platform::stm32::fault::CrashDump dump;
    ::jihad::platform::stm32::fault::capture(dump, *frame, *status,
                                             msp, psp,
                                             timestamp_us, build_sha,
                                             exception_irq);

    auto persist = ::jihad::runtime::g_fault_persist.load(
        std::memory_order_acquire);
    if (persist != nullptr) {
        persist(dump);
    }
    // If no persist callback was registered, the dump is computed but
    // dropped.  The asm thunk caller should follow up with a system
    // reset (NVIC_SystemReset) on real hardware; the IWDG will catch
    // any handler that returns without resetting.
}
