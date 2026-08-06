// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/host_stub/freertos_host_stub.cpp
//
// Implementation of the FreeRTOS public-API subset declared in
// `freertos_host_stub.hpp`, backed by std::thread + std::chrono +
// std::atomic.  Lets `freertos_scheduler.cpp` compile + GTest on Linux
// without an STM32 board.
//
// Scope kept tight on purpose — we only emulate the primitives the
// scheduler uses.  Anything beyond that (queues, semaphores, event
// groups) is out of scope for Sprint A.3 and will land with A.5 if
// needed.  Current scheduler does not require them.

#include "jihad/rt/freertos/freertos_host_stub.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace jihad::rt::freertos_host_stub {

namespace {

// ---------------------------------------------------------------------------
// HostTask — the stub's task handle.  Pointer returned as
// `TaskHandle_t` from `xTaskCreate`.
// ---------------------------------------------------------------------------
struct HostTask {
    std::thread        thr;
    std::string        name;
    std::atomic<bool>  fn_returned {false};
};

// ---------------------------------------------------------------------------
// Process-wide registry + time origin.
// ---------------------------------------------------------------------------
std::mutex& registry_mutex() noexcept
{
    static std::mutex m;
    return m;
}

std::vector<HostTask*>& registry() noexcept
{
    static std::vector<HostTask*> v;
    return v;
}

// `xTaskGetTickCount()` is microseconds since this origin.
// `jihad_freertos_host_reset()` resets it to the call instant so every
// test starts from tick 0.
std::atomic<std::chrono::steady_clock::time_point> g_time_origin{
    std::chrono::steady_clock::now()};

std::chrono::steady_clock::time_point time_origin() noexcept
{
    return g_time_origin.load(std::memory_order_acquire);
}

// ---------------------------------------------------------------------------
// Internal helper — remove a task from the registry (caller owns the
// pointer after this call).  Mutex-protected.
// ---------------------------------------------------------------------------
void registry_remove(HostTask* task) noexcept
{
    std::lock_guard<std::mutex> lk(registry_mutex());
    auto& reg = registry();
    reg.erase(std::remove(reg.begin(), reg.end(), task), reg.end());
}

}  // namespace

// ---------------------------------------------------------------------------
// Public API — matches the FreeRTOS kernel surface.
// ---------------------------------------------------------------------------

BaseType_t xTaskCreate(TaskFunction_t pvTaskCode,
                       const char* pcName,
                       uint16_t /*usStackDepth*/,
                       void* pvParameters,
                       UBaseType_t /*uxPriority*/,
                       TaskHandle_t* pxCreatedTask) noexcept
{
    if (pvTaskCode == nullptr) return pdFAIL;

    auto* task = new (std::nothrow) HostTask();
    if (task == nullptr) return pdFAIL;
    task->name = (pcName != nullptr) ? pcName : "task";

    try {
        task->thr = std::thread([task, pvTaskCode, pvParameters]() {
            pvTaskCode(pvParameters);
            // Matches `vTaskDelete(NULL)` called at end of task —
            // on real FreeRTOS the kernel reaps the task; on host
            // we simply mark the function as returned and let the
            // task-handle owner join us later via vTaskDelete(handle).
            task->fn_returned.store(true, std::memory_order_release);
        });
    } catch (const std::system_error&) {
        delete task;
        return pdFAIL;
    }

    {
        std::lock_guard<std::mutex> lk(registry_mutex());
        registry().push_back(task);
    }

    if (pxCreatedTask != nullptr) {
        *pxCreatedTask = static_cast<TaskHandle_t>(task);
    }
    return pdPASS;
}

void vTaskDelete(TaskHandle_t handle) noexcept
{
    // `vTaskDelete(NULL)` = self-delete.  On host this is a no-op —
    // the std::thread returning from the task function is sufficient,
    // and the owner of the TaskHandle_t will join us via
    // `vTaskDelete(non-null)` from the scheduler.  Real FreeRTOS
    // would remove the current task from scheduler queues here.
    if (handle == nullptr) return;

    auto* task = static_cast<HostTask*>(handle);
    if (task->thr.joinable()) {
        task->thr.join();
    }
    registry_remove(task);
    delete task;
}

void vTaskDelayUntil(TickType_t* pxPreviousWakeTime,
                     TickType_t xTimeIncrement) noexcept
{
    if (pxPreviousWakeTime == nullptr) return;

    const TickType_t target = *pxPreviousWakeTime + xTimeIncrement;
    const auto wake_at =
        time_origin() + std::chrono::microseconds(static_cast<uint64_t>(target));
    std::this_thread::sleep_until(wake_at);
    *pxPreviousWakeTime = target;
}

TickType_t xTaskGetTickCount() noexcept
{
    const auto now = std::chrono::steady_clock::now();
    const auto delta =
        std::chrono::duration_cast<std::chrono::microseconds>(now - time_origin())
            .count();
    if (delta < 0) return 0u;
    return static_cast<TickType_t>(delta);
}

// ---------------------------------------------------------------------------
// Host-stub utilities — NOT part of the FreeRTOS public API.
// ---------------------------------------------------------------------------

void jihad_freertos_host_reset() noexcept
{
    // Snapshot the registry, then join + delete outside the mutex so
    // nothing blocks new creations if they happen concurrently (they
    // shouldn't — tests call this between cases — but be defensive).
    std::vector<HostTask*> snapshot;
    {
        std::lock_guard<std::mutex> lk(registry_mutex());
        snapshot.swap(registry());
    }
    for (auto* t : snapshot) {
        if (t->thr.joinable()) t->thr.join();
        delete t;
    }
    g_time_origin.store(std::chrono::steady_clock::now(),
                        std::memory_order_release);
}

size_t jihad_freertos_host_alive_task_count() noexcept
{
    std::lock_guard<std::mutex> lk(registry_mutex());
    return registry().size();
}

}  // namespace jihad::rt::freertos_host_stub
