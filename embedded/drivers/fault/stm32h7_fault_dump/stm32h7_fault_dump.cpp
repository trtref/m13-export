// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.cpp
//
// @req SR-FAULT-001
// @req SR-DRV-FAULT-DUMP-001

#include "stm32h7_fault_dump.hpp"

#include <cstdint>

namespace jihad::drivers::fault {

using jihad::platform::stm32::fault::CrashDump;
using jihad::platform::stm32::fault::is_dump_valid;

// Singleton storage definition. Default-initialised to nullptr; the
// integrator wires a concrete instance via `bind_singleton()` during
// `flight_boot()` setup.
std::atomic<Stm32H7FaultDumpDriver*> Stm32H7FaultDumpDriver::bound_{nullptr};

namespace {

// ─────────────────────────────────────────────────────────────────────
// Byte-wise volatile memcpy / memset. We can't use std::memcpy because:
//   * It may use SIMD / unaligned loads that the AHB↔D3 bridge fault-trips.
//   * It is not guaranteed `noexcept` on freestanding toolchains.
//   * It defeats `volatile` semantics — the compiler can elide.
// ─────────────────────────────────────────────────────────────────────

inline void volatile_copy_to(volatile uint8_t*       dst,
                             const void*             src,
                             std::size_t             n) noexcept {
    const auto* src_b = static_cast<const uint8_t*>(src);
    for (std::size_t i = 0; i < n; ++i) {
        dst[i] = src_b[i];
    }
}

inline void volatile_copy_from(void*                   dst,
                               const volatile uint8_t* src,
                               std::size_t             n) noexcept {
    auto* dst_b = static_cast<uint8_t*>(dst);
    for (std::size_t i = 0; i < n; ++i) {
        dst_b[i] = src[i];
    }
}

inline void volatile_fill(volatile uint8_t* dst,
                          uint8_t           value,
                          std::size_t       n) noexcept {
    for (std::size_t i = 0; i < n; ++i) {
        dst[i] = value;
    }
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction
// ─────────────────────────────────────────────────────────────────────
Stm32H7FaultDumpDriver::Stm32H7FaultDumpDriver(
    volatile uint8_t*             base,
    std::size_t                   size,
    const Stm32H7FaultDumpConfig& cfg) noexcept
    : base_(base), size_(size), cfg_(cfg) {
    // Defensive: if the backing is too small to hold a CrashDump,
    // every subsequent operation will reject — we don't clear here
    // because clear() would itself fail. The is_valid()/read() paths
    // return false and write() returns false, so the singleton glue
    // simply drops the dump rather than corrupting unknown memory.
}

// ─────────────────────────────────────────────────────────────────────
// write() — called from the fault handler. Must be allocation-free,
//           non-throwing, lock-free, and volatile-safe.
// ─────────────────────────────────────────────────────────────────────
bool Stm32H7FaultDumpDriver::write(const CrashDump& d) noexcept {
    if (base_ == nullptr || size_ < sizeof(CrashDump)) {
        // We don't have safe storage — silently drop. Counting this
        // would require an atomic increment, but in production
        // base_ is always valid (compile-time BBSRAM address). The
        // only path that gets here is a misconfigured test, which is
        // detected via `backing_size_bytes()` accessor.
        return false;
    }

    // The CrashDump's CRC is computed by `fault::capture()` before
    // this call — we don't re-CRC. Just byte-wise copy.
    volatile_copy_to(base_, &d, sizeof(CrashDump));

    write_count_.fetch_add(1, std::memory_order_relaxed);
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// read() — called from boot-recovery context.
// ─────────────────────────────────────────────────────────────────────
bool Stm32H7FaultDumpDriver::read(CrashDump& out) noexcept {
    if (base_ == nullptr || size_ < sizeof(CrashDump)) {
        return false;
    }
    volatile_copy_from(&out, base_, sizeof(CrashDump));
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// clear() — zero-fill the backing store.
//
// We clear the full backing region (not just sizeof(CrashDump)) so a
// future schema migration that grows the dump doesn't accidentally
// inherit stale bytes from the trailing region.
// ─────────────────────────────────────────────────────────────────────
bool Stm32H7FaultDumpDriver::clear() noexcept {
    if (base_ == nullptr || size_ == 0) {
        return false;
    }
    volatile_fill(base_, 0, size_);
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// is_valid() — cheap validation via read + magic/version/CRC check.
//
// Reads the dump into a stack-local (88 bytes — well within any
// reasonable stack frame even on the cramped fault-handler stack)
// then defers to the pure-LOGIC `fault::is_dump_valid()`.
// ─────────────────────────────────────────────────────────────────────
bool Stm32H7FaultDumpDriver::is_valid() noexcept {
    CrashDump local;
    if (!read(local)) return false;
    return is_dump_valid(local);
}

// ─────────────────────────────────────────────────────────────────────
// check_on_boot() — one-shot recovery state machine.
//
// Flow:
//   1. read() the dump.
//      - read() failure → ReadFailed, abort.
//   2. validate via fault::is_dump_valid().
//      - invalid + auto_clear_invalid → clear() → InvalidDumpCleared.
//      - invalid + keep            → InvalidDumpCleared (without clear).
//   3. valid → call beacon_emit hook (if non-null) → optionally clear
//      → ValidDumpRecovered.
//   4. magic word is zero (empty BBSRAM) → NoPriorCrash.
//
// The "empty BBSRAM" path is a fast-pass when the chip first powered
// up cold (VBAT was off) — BBSRAM contains all zeros, magic = 0,
// fault::is_dump_valid() returns false, but it's not a corruption.
// We classify it as NoPriorCrash rather than InvalidDumpCleared so
// telemetry doesn't false-positive on the first ever boot.
// ─────────────────────────────────────────────────────────────────────
FaultRecoveryResult Stm32H7FaultDumpDriver::check_on_boot() noexcept {
    recovery_count_.fetch_add(1, std::memory_order_relaxed);

    CrashDump dump;
    if (!read(dump)) {
        last_recovery_result_.store(
            static_cast<uint8_t>(FaultRecoveryResult::ReadFailed),
            std::memory_order_relaxed);
        return FaultRecoveryResult::ReadFailed;
    }

    if (is_dump_valid(dump)) {
        // Valid dump → fire beacon if a hook is wired.
        if (cfg_.hooks.beacon_emit != nullptr) {
            cfg_.hooks.beacon_emit(dump, cfg_.hooks.user);
        }
        if (cfg_.auto_clear_on_recovery) {
            (void)clear();
        }
        last_recovery_result_.store(
            static_cast<uint8_t>(FaultRecoveryResult::ValidDumpRecovered),
            std::memory_order_relaxed);
        return FaultRecoveryResult::ValidDumpRecovered;
    }

    // Not valid. Distinguish "empty" (cold-boot or freshly cleared)
    // from "corrupted" (non-zero magic but wrong CRC or version).
    // An empty BBSRAM has magic == 0 (zero-fill); a corrupted dump
    // has magic == kCrashDumpMagic but bad CRC — OR magic that is
    // neither zero nor the correct sentinel.
    const bool empty = (dump.magic == 0u);

    if (!empty && cfg_.auto_clear_invalid) {
        (void)clear();
    }

    const FaultRecoveryResult result =
        empty ? FaultRecoveryResult::NoPriorCrash
              : FaultRecoveryResult::InvalidDumpCleared;
    last_recovery_result_.store(
        static_cast<uint8_t>(result),
        std::memory_order_relaxed);
    return result;
}

// ─────────────────────────────────────────────────────────────────────
// Singleton wiring
// ─────────────────────────────────────────────────────────────────────
Stm32H7FaultDumpDriver*
Stm32H7FaultDumpDriver::bind_singleton(Stm32H7FaultDumpDriver* drv) noexcept {
    // Release ordering so the persist_callback observes all writes
    // to *drv (e.g. the constructor's base_/size_/cfg_ stores) once
    // it sees the non-null pointer.
    return bound_.exchange(drv, std::memory_order_acq_rel);
}

void
Stm32H7FaultDumpDriver::persist_callback(const CrashDump& d) noexcept {
    // Acquire ordering pairs with the release in bind_singleton().
    auto* drv = bound_.load(std::memory_order_acquire);
    if (drv == nullptr) {
        // No singleton bound — silently drop. The flight firmware
        // ensures bind_singleton runs before the first fault is
        // possible (it's a static-init order concern only).
        return;
    }
    (void)drv->write(d);
}

}  // namespace jihad::drivers::fault
