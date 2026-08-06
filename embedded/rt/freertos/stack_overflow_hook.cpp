// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/stack_overflow_hook.cpp
// @req SR-STACK-GUARD-001
//
// Sprint D follow-up — FreeRTOS stack-overflow hook forwarder.
//
// Vendor FreeRTOS calls `vApplicationStackOverflowHook(TaskHandle_t,
// char*)` from the kernel when `configCHECK_FOR_STACK_OVERFLOW != 0`
// detects a corrupted stack sentinel (method 1) or an SP below the
// task's allocated range (method 2). Without this forwarder the
// default vendor-FreeRTOS behaviour is an infinite loop — meaning
// the stack overflow is invisible to the rest of the system and the
// IWDG has to reset the board with zero diagnostic data.
//
// With this forwarder:
//
//   1. FreeRTOS kernel detects the corruption.
//   2. `vApplicationStackOverflowHook(handle, name)` fires.
//   3. We bridge to the C-linkage `jihad_stack_overflow_trip(name, 0)`.
//   4. `StackGuardManager::on_overflow_detected()` records the event,
//      bumps per-task + total counters, and invokes the caller-installed
//      hook (typically the fault-dump persistence callback in Sprint B).
//   5. Caller's hook may trigger BBSRAM dump + controlled reset; if
//      not, IWDG still times out but we now have a post-mortem trail.
//
// On host tests the std::thread-backed stub never triggers the hook
// automatically (no real stack corruption path), but the forwarder can
// still be invoked directly from test code to verify the wiring.
//
// Why `fault_address = 0`: FreeRTOS's hook does NOT surface the
// offending SP (only task handle + name). Real SP recovery would need
// the MemManage fault handler path — which has its own asm thunk →
// `jihad_stack_overflow_trip` wiring in the platform layer. This file
// covers the kernel-detected overflow (the "method 1/2" path).

#include "jihad/runtime/stack_guard.hpp"
#include "jihad/rt/freertos/freertos_api.hpp"

#if defined(JIHAD_FREERTOS_USE_VENDOR) || defined(JIHAD_FREERTOS_USE_HOST_STUB)

// C linkage — the kernel calls this by unmangled name from its own
// task-switch path.  Keep the declaration BEFORE the definition so
// any vendor FreeRTOSConfig.h that declares it sees the same prototype.

extern "C" void vApplicationStackOverflowHook(
    TaskHandle_t /*task_handle*/,
    char* task_name) noexcept
{
    // FreeRTOS passes the 0-terminated task name pointer.  The
    // StackGuardManager looks up by the same name used at
    // `register_task()` — callers that registered via
    // `xTaskCreate(..., pcName=..., ...)` with the same string get a
    // per-task counter bump; otherwise only the sticky "last overflow"
    // + total counter are touched.
    ::jihad_stack_overflow_trip(task_name, /*fault_address=*/0u);
}

#endif  // JIHAD_FREERTOS_USE_VENDOR || JIHAD_FREERTOS_USE_HOST_STUB
