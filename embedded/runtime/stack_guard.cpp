// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/stack_guard.cpp
// @req SR-STACK-GUARD-001

#include "jihad/runtime/stack_guard.hpp"

#include <algorithm>
#include <atomic>
#include <cstring>

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// LOGIC layer
// ─────────────────────────────────────────────────────────────────────

bool validate_region(const TaskStackRegion& r) noexcept
{
    // 4-byte alignment requirements.
    if ((r.stack_base & static_cast<uintptr_t>(0x3u)) != 0) return false;
    if (r.stack_size_bytes == 0) return false;
    if ((r.stack_size_bytes & 0x3u) != 0) return false;

    // Minimum size — need room for guard band + at least 32 B canary.
    if (r.stack_size_bytes < 64u) return false;

    if (r.protected_guard_bytes < kMinProtectedGuardBytes) return false;
    if ((r.protected_guard_bytes & 0x3u) != 0) return false;

    // Guard must not consume more than 1/4 of the stack (else the
    // canary range is too small to be meaningful).
    if (r.protected_guard_bytes > (r.stack_size_bytes / 4u)) return false;

    // Detect address-space overflow on the top address (rejects
    // stacks that would wrap past UINTPTR_MAX).
    if (r.stack_base > (UINTPTR_MAX - r.stack_size_bytes)) return false;

    return true;
}

bool paint_stack_canary(const TaskStackRegion& r) noexcept
{
    if (!validate_region(r)) return false;

#if defined(JIHAD_STACK_GUARD_HOST_TEST_NOOP)
    // Host build with no real stack memory — paint is suppressed.
    return true;
#else
    // Compute the paint window: [stack_base + protected_guard_bytes,
    // stack_base + stack_size_bytes).
    auto* base = reinterpret_cast<uint32_t*>(
        r.stack_base + static_cast<uintptr_t>(r.protected_guard_bytes));
    const uint32_t paint_words =
        (r.stack_size_bytes - r.protected_guard_bytes) / 4u;

    for (uint32_t i = 0; i < paint_words; ++i) {
        base[i] = r.canary_color;
    }
    return true;
#endif
}

WatermarkResult measure_stack_watermark(const TaskStackRegion& r) noexcept
{
    WatermarkResult out;
    out.total_bytes = r.stack_size_bytes;

    if (!validate_region(r)) {
        // Degraded result: total only, everything else zero.
        return out;
    }

    auto* base = reinterpret_cast<const uint32_t*>(
        r.stack_base + static_cast<uintptr_t>(r.protected_guard_bytes));
    const uint32_t paint_words =
        (r.stack_size_bytes - r.protected_guard_bytes) / 4u;

    uint32_t virgin = 0;
    for (uint32_t i = 0; i < paint_words; ++i) {
        if (base[i] != r.canary_color) break;
        ++virgin;
    }

    out.free_bytes = virgin * 4u;
    out.used_bytes = r.stack_size_bytes - out.free_bytes;
    out.exhausted  = (virgin == 0);
    return out;
}

uint8_t compute_safety_margin_pct(const WatermarkResult& wm) noexcept
{
    if (wm.total_bytes == 0) return 0;
    // Conservative: free_bytes / total_bytes — but only count the
    // paintable region (protected band is always "used" by the guard).
    const uint64_t pct = (static_cast<uint64_t>(wm.free_bytes) * 100ull)
                       / static_cast<uint64_t>(wm.total_bytes);
    if (pct > 100ull) return 100u;
    return static_cast<uint8_t>(pct);
}

// ─────────────────────────────────────────────────────────────────────
// MANAGER
// ─────────────────────────────────────────────────────────────────────

namespace {

void copy_name_(char* dst, const char* src) noexcept {
    if (src == nullptr) {
        dst[0] = '\0';
        return;
    }
    // Bounded copy + guaranteed null-termination.
    std::strncpy(dst, src, kStackGuardNameLen - 1);
    dst[kStackGuardNameLen - 1] = '\0';
}

}  // namespace

bool StackGuardManager::register_task(const TaskStackRegion& r) noexcept
{
    if (!validate_region(r)) return false;

    const uint8_t n = count_.load(std::memory_order_acquire);
    if (n >= kMaxStackGuardTasks) return false;

    // Reject duplicates.
    for (uint8_t i = 0; i < n; ++i) {
        if (std::strncmp(regions_[i].name, r.name, kStackGuardNameLen) == 0) {
            return false;
        }
    }

    regions_[n] = r;
    // Ensure null-termination of the name buffer regardless of caller.
    regions_[n].name[kStackGuardNameLen - 1] = '\0';

    PerTaskStackStats& s = stats_[n];
    copy_name_(s.name, regions_[n].name);
    s.total_bytes           = r.stack_size_bytes;
    s.high_water_mark_bytes = 0;
    s.current_used_bytes    = 0;
    s.current_free_bytes    = r.stack_size_bytes - r.protected_guard_bytes;
    s.poll_count            = 0;
    s.last_poll_us          = 0;
    s.overflow_trips        = 0;
    s.safety_margin_pct     = 100;
    s.valid                 = true;

    count_.store(n + 1u, std::memory_order_release);
    return true;
}

uint8_t StackGuardManager::paint_all_canaries() noexcept
{
    const uint8_t n = count_.load(std::memory_order_acquire);
    uint8_t painted = 0;
    for (uint8_t i = 0; i < n; ++i) {
        if (paint_stack_canary(regions_[i])) ++painted;
    }
    return painted;
}

void StackGuardManager::store_stats_(uint8_t idx,
                                     const WatermarkResult& wm,
                                     uint64_t now_us) noexcept
{
    PerTaskStackStats& s = stats_[idx];
    s.current_used_bytes = wm.used_bytes;
    s.current_free_bytes = wm.free_bytes;
    if (wm.used_bytes > s.high_water_mark_bytes) {
        s.high_water_mark_bytes = wm.used_bytes;
    }
    s.poll_count    += 1;
    s.last_poll_us   = now_us;
    s.safety_margin_pct = compute_safety_margin_pct(wm);
    s.valid          = true;
}

void StackGuardManager::poll(uint64_t now_us) noexcept
{
    const uint8_t n = count_.load(std::memory_order_acquire);
    for (uint8_t i = 0; i < n; ++i) {
        const WatermarkResult wm = measure_stack_watermark(regions_[i]);
        store_stats_(i, wm, now_us);
    }
}

uint8_t StackGuardManager::find_index_(const char* name) const noexcept
{
    if (name == nullptr) return 0xFFu;
    const uint8_t n = count_.load(std::memory_order_acquire);
    for (uint8_t i = 0; i < n; ++i) {
        if (std::strncmp(regions_[i].name, name, kStackGuardNameLen) == 0) {
            return i;
        }
    }
    return 0xFFu;
}

PerTaskStackStats StackGuardManager::stats_for(const char* task_name) const noexcept
{
    PerTaskStackStats out;
    const uint8_t idx = find_index_(task_name);
    if (idx == 0xFFu) {
        out.valid = false;
        return out;
    }
    out = stats_[idx];
    return out;
}

uint8_t StackGuardManager::stats_all(
    PerTaskStackStats out[kMaxStackGuardTasks]) const noexcept
{
    const uint8_t n = count_.load(std::memory_order_acquire);
    for (uint8_t i = 0; i < n; ++i) {
        out[i] = stats_[i];
    }
    return n;
}

void StackGuardManager::on_overflow_detected(const char* task_name,
                                             uintptr_t   fault_address) noexcept
{
    total_trips_.fetch_add(1, std::memory_order_acq_rel);
    copy_name_(last_trip_name_, task_name);
    last_trip_valid_.store(true, std::memory_order_release);

    // Bump per-task counter if we can match the name.
    const uint8_t idx = find_index_(task_name);
    if (idx != 0xFFu) {
        stats_[idx].overflow_trips += 1;
    }

    // Forward to the registered callback (if any).
    auto fn = hook_.load(std::memory_order_acquire);
    if (fn != nullptr) {
        fn(task_name, fault_address);
    }
}

void StackGuardManager::last_overflow_task(
    char out[kStackGuardNameLen]) const noexcept
{
    if (out == nullptr) return;
    if (!last_trip_valid_.load(std::memory_order_acquire)) {
        out[0] = '\0';
        return;
    }
    std::memcpy(out, last_trip_name_, kStackGuardNameLen);
    out[kStackGuardNameLen - 1] = '\0';
}

void StackGuardManager::reset() noexcept
{
    count_.store(0, std::memory_order_release);
    total_trips_.store(0, std::memory_order_release);
    hook_.store(nullptr, std::memory_order_release);
    last_trip_valid_.store(false, std::memory_order_release);
    last_trip_name_[0] = '\0';
    for (auto& r : regions_) r = TaskStackRegion{};
    for (auto& s : stats_)   s = PerTaskStackStats{};
}

// ─────────────────────────────────────────────────────────────────────
// Global registration
// ─────────────────────────────────────────────────────────────────────

namespace {

StackGuardManager g_default_manager;
std::atomic<StackGuardManager*> g_active_manager{nullptr};

}  // namespace

StackGuardManager& default_stack_guard_manager() noexcept {
    return g_default_manager;
}

StackGuardManager* get_active_stack_guard_manager() noexcept {
    return g_active_manager.load(std::memory_order_acquire);
}

StackGuardManager* install_global_stack_guard_manager(
    StackGuardManager* m) noexcept
{
    return g_active_manager.exchange(m, std::memory_order_acq_rel);
}

}  // namespace jihad::runtime

// ─────────────────────────────────────────────────────────────────────
// C-linkage entry point — called from FreeRTOS or MemManage thunk
// ─────────────────────────────────────────────────────────────────────
// MUST be defined OUTSIDE `jihad::runtime` so the symbol has true C
// linkage (matches the asm thunk + FreeRTOS port).

extern "C" void jihad_stack_overflow_trip(const char* task_name,
                                          uintptr_t   fault_address) noexcept
{
    auto* mgr = jihad::runtime::get_active_stack_guard_manager();
    if (mgr == nullptr) return;
    mgr->on_overflow_detected(task_name, fault_address);
}
