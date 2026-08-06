// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/include/jihad/rt/freertos/freertos_host_stub.hpp
//
// Host-side stub of the FreeRTOS public API surface used by
// `freertos_scheduler.cpp`. Lets us compile + GTest the FreeRTOS
// backend on Linux without an STM32 board.
//
// Sprint A.2 swaps this for vendor FreeRTOS (`#include <FreeRTOS.h>`
// + `#include <task.h>`) by toggling `JIHAD_FREERTOS_USE_VENDOR`.
//
// The surface here mirrors the names + signatures of the matching
// FreeRTOS public API so the scheduler source code is identical on
// both targets. Out-of-scope (kept simple on purpose):
//   * No queues, semaphores, mutexes — scheduler uses lock-free atomics.
//   * No event groups, stream buffers, software timers.
//   * No tickless idle, no idle hook.
//   * No critical sections — scheduler is reentrancy-safe via atomics.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::rt::freertos_host_stub {

// ---------------------------------------------------------------------------
// Type aliases — match the FreeRTOS public API.
// ---------------------------------------------------------------------------
using TickType_t    = uint32_t;
using BaseType_t    = long;
using UBaseType_t   = unsigned long;
using TaskHandle_t  = void*;
using TaskFunction_t = void (*)(void*);

// ---------------------------------------------------------------------------
// Constants — also match FreeRTOS.
// ---------------------------------------------------------------------------
inline constexpr BaseType_t pdTRUE  = 1;
inline constexpr BaseType_t pdFALSE = 0;
inline constexpr BaseType_t pdPASS  = 1;
inline constexpr BaseType_t pdFAIL  = 0;

// Host stub uses a 1 MHz tick rate (1 µs per tick) — plenty of headroom
// to express sub-millisecond periods in tests. Real FreeRTOS on STM32H7
// typically uses 1 kHz (1 ms/tick); the scheduler source converts via
// `pdMS_TO_TICKS` so both targets compile.
inline constexpr uint32_t configTICK_RATE_HZ = 1000000u;

inline constexpr TickType_t portMAX_DELAY = static_cast<TickType_t>(-1);

// ---------------------------------------------------------------------------
// Conversion macro — matches FreeRTOS `pdMS_TO_TICKS()`.
// ---------------------------------------------------------------------------
constexpr TickType_t pdMS_TO_TICKS(uint32_t ms) noexcept
{
    return static_cast<TickType_t>(static_cast<uint64_t>(ms) *
                                   (configTICK_RATE_HZ / 1000u));
}

// ---------------------------------------------------------------------------
// FreeRTOS public API — host-stub declarations.  Definitions live in
// `host_stub/freertos_host_stub.cpp`.
// ---------------------------------------------------------------------------

// Create a task.  Returns pdPASS / pdFAIL.  The created TaskHandle_t is
// owned by the stub; the caller must release it via `vTaskDelete`.
BaseType_t xTaskCreate(TaskFunction_t pvTaskCode,
                       const char* pcName,
                       uint16_t usStackDepth,
                       void* pvParameters,
                       UBaseType_t uxPriority,
                       TaskHandle_t* pxCreatedTask) noexcept;

// Delete a task.
//   * `handle == nullptr`  → no-op on host stub (real FreeRTOS would
//                              self-delete the current task).  The
//                              scheduler is expected to also signal
//                              the task to exit (via `ctx->running`
//                              atomic) so the std::thread returns
//                              naturally.
//   * `handle != nullptr` → JOINs the underlying std::thread (this
//                              matches the semantic of `vTaskDelete`
//                              for an already-exiting task on real
//                              FreeRTOS — the kernel reaps the task).
void vTaskDelete(TaskHandle_t handle) noexcept;

// Cooperative wait until the absolute deadline
//   *pxPreviousWakeTime + xTimeIncrement
// expressed in host-stub ticks (1 µs each).  After return,
// *pxPreviousWakeTime is updated to the new deadline.
void vTaskDelayUntil(TickType_t* pxPreviousWakeTime,
                     TickType_t xTimeIncrement) noexcept;

// Current tick count — monotonic since process start.
TickType_t xTaskGetTickCount() noexcept;

// ---------------------------------------------------------------------------
// Host-stub-only utilities — NOT part of the FreeRTOS public API.
// ---------------------------------------------------------------------------

// Reset all stub state.  Joins any outstanding tasks first.  Useful
// between test cases to guarantee no thread leakage.
void jihad_freertos_host_reset() noexcept;

// Number of live (not-yet-deleted) tasks.  For diagnostics + leak detection.
size_t jihad_freertos_host_alive_task_count() noexcept;

}  // namespace jihad::rt::freertos_host_stub

// ---------------------------------------------------------------------------
// Hoist the names into the global namespace so `freertos_scheduler.cpp`
// can use them verbatim — `xTaskCreate(...)` etc. — and the same source
// file compiles unchanged against vendor FreeRTOS where these names
// live in the global namespace already.
// ---------------------------------------------------------------------------
using ::jihad::rt::freertos_host_stub::BaseType_t;
using ::jihad::rt::freertos_host_stub::TaskFunction_t;
using ::jihad::rt::freertos_host_stub::TaskHandle_t;
using ::jihad::rt::freertos_host_stub::TickType_t;
using ::jihad::rt::freertos_host_stub::UBaseType_t;

using ::jihad::rt::freertos_host_stub::vTaskDelayUntil;
using ::jihad::rt::freertos_host_stub::vTaskDelete;
using ::jihad::rt::freertos_host_stub::xTaskCreate;
using ::jihad::rt::freertos_host_stub::xTaskGetTickCount;

inline constexpr auto pdPASS  = ::jihad::rt::freertos_host_stub::pdPASS;
inline constexpr auto pdFAIL  = ::jihad::rt::freertos_host_stub::pdFAIL;
inline constexpr auto pdTRUE  = ::jihad::rt::freertos_host_stub::pdTRUE;
inline constexpr auto pdFALSE = ::jihad::rt::freertos_host_stub::pdFALSE;
inline constexpr auto configTICK_RATE_HZ =
    ::jihad::rt::freertos_host_stub::configTICK_RATE_HZ;
inline constexpr auto portMAX_DELAY =
    ::jihad::rt::freertos_host_stub::portMAX_DELAY;

using ::jihad::rt::freertos_host_stub::pdMS_TO_TICKS;
