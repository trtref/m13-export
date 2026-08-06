// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/freertos_scheduler.cpp
// @req SR-RT-BACKEND-FRTOS-001
// @req SR-TIM-001
// @req SR-TIM-002
// @req SR-TIM-003
// @req SR-TIM-004
// @req SR-RES-003
//
// FreeRTOS backend for `jihad::rt::Scheduler`.  Same divisor-based
// dispatch as the POSIX backend (`core_cpp/src/rt/posix_scheduler.cpp`)
// but uses `xTaskCreate` + `vTaskDelayUntil` for task management.
//
// Threading model (identical to POSIX backend):
//   * HARD_RT     — one FreeRTOS task, high priority.
//   * SOFT_RT     — one FreeRTOS task, mid priority.
//   * BEST_EFFORT — one FreeRTOS task, low priority.
// Each task owns a cooperative tick loop at bounded LCM(rate_hz) of its
// registered user-tasks and dispatches them via a divisor (identical
// semantics to POSIX).  Stats are updated with lock-free atomics —
// no FreeRTOS critical section is taken on the hot path.
//
// Compile-time selection of the FreeRTOS API source happens in
// `freertos_api.hpp` (vendor FreeRTOS vs std::thread-backed host stub).
// The source file below is identical for both targets.

#include "jihad/rt/freertos/freertos_scheduler.hpp"
#include "jihad/rt/freertos/freertos_api.hpp"

#include "jihad/rt/clock.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/rt/task.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <memory>
#include <utility>
#include <vector>

namespace jihad::rt {

namespace {

// ---------------------------------------------------------------------------
// FreeRTOS priority mapping — chosen well below configMAX_PRIORITIES
// (typically 5-8 on STM32) so all three slots exist regardless of
// vendor port settings.  Real flight firmware that wants tighter
// priority discipline (e.g., idle task at 0, tick task at
// configMAX_PRIORITIES) can override via `set_config()` later (out of
// scope for Sprint A.3).
// ---------------------------------------------------------------------------
constexpr UBaseType_t kFreeRtosPrio[3] = {
    4,  // HARD_RT
    2,  // SOFT_RT
    1,  // BEST_EFFORT
};

// Stack depth in FreeRTOS words (typically 4 bytes).  4 kB is ample for
// EKF + control + allocation on Cortex-M7 per measurements in the
// reference PX4 stack; revisited in A.7 HIL measurements.
constexpr uint16_t kTaskStackWords = 4096;
constexpr uint32_t kMaxThreadBaseRateHz = 10000u;

constexpr uint32_t gcd_u32(uint32_t a, uint32_t b) noexcept
{
    while (b) { uint32_t t = a % b; a = b; b = t; }
    return a;
}

bool lcm_bounded_u32(uint32_t a,
                     uint32_t b,
                     uint32_t limit,
                     uint32_t& out) noexcept
{
    if (a == 0 || b == 0) return false;
    const uint32_t g = gcd_u32(a, b);
    const uint64_t lcm =
        static_cast<uint64_t>(a / g) * static_cast<uint64_t>(b);
    if (lcm > static_cast<uint64_t>(limit)) return false;
    out = static_cast<uint32_t>(lcm);
    return true;
}

// ---------------------------------------------------------------------------
// ThreadContext — per-thread state bundle.  Passed to the task
// function through the `pvParameters` channel of `xTaskCreate`.
// ---------------------------------------------------------------------------
struct ThreadContext {
    Priority              priority       {Priority::BEST_EFFORT};
    std::vector<Task>     tasks          {};
    std::vector<uint32_t> divisors       {};
    uint32_t              base_rate_hz   {0};
    Duration_us           period_us      {0};

    ISteadyClock*         clock          {nullptr};
    TaskHandle_t          handle         {nullptr};

    // Lifecycle flags — atomic so the owning task reads them
    // lock-free and the scheduler writes them from stop().
    std::atomic<bool>     running        {false};
    std::atomic<bool>     exited         {false};

    // Stats — atomic for the same reason.
    std::atomic<uint64_t>    ticks        {0};
    std::atomic<uint64_t>    misses       {0};
    std::atomic<Duration_us> last_jitter  {0};
    std::atomic<Duration_us> peak_jitter  {0};
    std::atomic<Duration_us> last_iter_us {0};
    std::atomic<Duration_us> peak_iter_us {0};

    ThreadContext() = default;
    ThreadContext(const ThreadContext&)            = delete;
    ThreadContext& operator=(const ThreadContext&) = delete;
    ThreadContext(ThreadContext&&)                 = delete;
    ThreadContext& operator=(ThreadContext&&)      = delete;
};

// ---------------------------------------------------------------------------
// Convert a microsecond duration to FreeRTOS ticks.  Clamped to >= 1
// tick so a too-fast rate still yields a progressing schedule (the
// jitter will be large, which the WCET monitor will surface).
// ---------------------------------------------------------------------------
TickType_t period_us_to_ticks(Duration_us period_us) noexcept
{
    constexpr uint64_t kUsPerSec = 1000000ULL;
    const uint64_t per_sec = configTICK_RATE_HZ;  // ticks / sec
    const uint64_t ticks = (static_cast<uint64_t>(period_us) * per_sec) / kUsPerSec;
    return ticks == 0 ? TickType_t{1} : static_cast<TickType_t>(ticks);
}

// ---------------------------------------------------------------------------
// Atomic peak-max helper — matches the POSIX backend pattern.
// ---------------------------------------------------------------------------
template <typename T>
void update_peak(std::atomic<T>& peak, T candidate) noexcept
{
    T current = peak.load(std::memory_order_relaxed);
    while (candidate > current &&
           !peak.compare_exchange_weak(current, candidate,
                                       std::memory_order_relaxed)) {
        // `current` is refreshed by compare_exchange_weak on failure.
    }
}

// ---------------------------------------------------------------------------
// The per-task tick loop.  Runs inside a FreeRTOS task (or std::thread
// on host stub).  Exits when `ctx->running` is set to false.
// ---------------------------------------------------------------------------
void run_freertos_task(void* arg) noexcept
{
    auto* ctx = static_cast<ThreadContext*>(arg);
    if (ctx == nullptr) return;

    // ----- 1. Per-task init hooks ------------------------------------------
    for (const auto& t : ctx->tasks) {
        if (t.init) t.init();
    }

    // ----- 2. Tick loop ----------------------------------------------------
    const TickType_t period_ticks = period_us_to_ticks(ctx->period_us);
    TickType_t       prev_wake    = xTaskGetTickCount();

    const Duration_us period_us = ctx->period_us;
    Timestamp_us deadline       = ctx->clock->now_us() + period_us;
    uint64_t     cycle          = 0;

    while (ctx->running.load(std::memory_order_acquire)) {
        // Cooperative wait until the next tick window.  FreeRTOS
        // `vTaskDelayUntil` is *absolute* so we will not drift even if
        // `t.step()` occasionally overruns.
        vTaskDelayUntil(&prev_wake, period_ticks);

        const Timestamp_us tick_start = ctx->clock->now_us();
        const int64_t jitter_signed =
            static_cast<int64_t>(tick_start) - static_cast<int64_t>(deadline);
        const Duration_us jitter_abs =
            jitter_signed < 0 ? static_cast<Duration_us>(-jitter_signed)
                              : static_cast<Duration_us>(jitter_signed);
        ctx->last_jitter.store(jitter_abs, std::memory_order_relaxed);
        update_peak<Duration_us>(ctx->peak_jitter, jitter_abs);

        // Execute all tasks whose divisor aligns with this cycle.
        for (size_t i = 0; i < ctx->tasks.size(); ++i) {
            const Task& t = ctx->tasks[i];
            if (cycle % ctx->divisors[i] == 0) {
                const Timestamp_us step_start = ctx->clock->now_us();
                if (t.step) t.step();
                const Timestamp_us step_end = ctx->clock->now_us();
                if (step_end - step_start > t.effective_deadline_us()) {
                    ctx->misses.fetch_add(1, std::memory_order_relaxed);
                }
            }
        }

        const Timestamp_us tick_end = ctx->clock->now_us();
        const Duration_us  iter     = tick_end - tick_start;
        ctx->last_iter_us.store(iter, std::memory_order_relaxed);
        update_peak<Duration_us>(ctx->peak_iter_us, iter);

        ctx->ticks.fetch_add(1, std::memory_order_relaxed);
        ++cycle;
        deadline += period_us;

        // Re-anchor deadline to now if we are catastrophically behind
        // (prevents pathological catch-up loops).  Normal operation
        // never triggers this branch.
        const Timestamp_us now = ctx->clock->now_us();
        if (deadline < now) deadline = now + period_us;
    }

    // ----- 3. Per-task shutdown hooks --------------------------------------
    for (const auto& t : ctx->tasks) {
        if (t.shutdown) t.shutdown();
    }

    ctx->exited.store(true, std::memory_order_release);

    // On real FreeRTOS, a task function must not "fall off the end"
    // without explicit deletion.  `vTaskDelete(nullptr)` removes the
    // current task from scheduler queues.  On the host stub this is a
    // no-op — the owning std::thread is joined via
    // `vTaskDelete(handle)` from `FreeRtosScheduler::stop()`.
    vTaskDelete(nullptr);
}

// ---------------------------------------------------------------------------
// FreeRtosScheduler — concrete backend.
// ---------------------------------------------------------------------------
class FreeRtosScheduler final : public Scheduler {
public:
    FreeRtosScheduler() : clock_(&steady_clock())
    {
        threads_[0].priority = Priority::HARD_RT;
        threads_[1].priority = Priority::SOFT_RT;
        threads_[2].priority = Priority::BEST_EFFORT;
    }

    ~FreeRtosScheduler() override { stop(); }

    void set_clock(ISteadyClock& clk) override
    {
        if (running_) return;
        clock_ = &clk;
    }

    void set_config(const SchedulerConfig& cfg) override
    {
        if (running_) return;
        cfg_ = cfg;
    }

    bool add_task(Task task) override
    {
        if (running_) {
            std::fprintf(stderr,
                         "[jihad.rt.freertos] add_task('%s') rejected — "
                         "scheduler running.\n",
                         task.name.c_str());
            return false;
        }
        if (task.rate_hz == 0 || !task.step) {
            std::fprintf(stderr,
                         "[jihad.rt.freertos] add_task('%s') rejected — "
                         "rate=%u or step null.\n",
                         task.name.c_str(), task.rate_hz);
            return false;
        }
        threads_[static_cast<size_t>(task.prio)].tasks.push_back(std::move(task));
        return true;
    }

    bool start() override
    {
        if (running_) return false;

        // Finalize per-thread schedule.
        for (auto& ctx : threads_) {
            if (ctx.tasks.empty()) continue;

            uint32_t base = 0;
            for (const auto& t : ctx.tasks) {
                if (base == 0) {
                    base = t.rate_hz;
                    continue;
                }
                uint32_t next = 0;
                if (!lcm_bounded_u32(base, t.rate_hz,
                                     kMaxThreadBaseRateHz, next)) {
                    std::fprintf(stderr,
                                 "[jihad.rt.freertos] task '%s' rate %u Hz "
                                 "would make thread base exceed %u Hz — "
                                 "rejected.\n",
                                 t.name.c_str(), t.rate_hz,
                                 kMaxThreadBaseRateHz);
                    reset_finalized_state();
                    return false;
                }
                base = next;
            }
            ctx.base_rate_hz = base;
            ctx.period_us    = from_hz(base);
            ctx.divisors.resize(ctx.tasks.size());
            for (size_t i = 0; i < ctx.tasks.size(); ++i) {
                const Task& t = ctx.tasks[i];
                if (base % t.rate_hz != 0) {
                    std::fprintf(stderr,
                                 "[jihad.rt.freertos] task '%s' rate %u Hz "
                                 "does not divide base %u Hz — rejected.\n",
                                 t.name.c_str(), t.rate_hz, base);
                    reset_finalized_state();
                    return false;
                }
                ctx.divisors[i] = base / t.rate_hz;
            }
        }

        start_time_ = clock_->now_us();
        running_    = true;

        for (size_t i = 0; i < threads_.size(); ++i) {
            auto& ctx = threads_[i];
            if (ctx.tasks.empty()) continue;

            ctx.clock = clock_;
            ctx.running.store(true, std::memory_order_release);
            ctx.exited.store(false, std::memory_order_release);

            const BaseType_t rc = xTaskCreate(
                &run_freertos_task,
                priority_name(ctx.priority),
                kTaskStackWords,
                &ctx,
                kFreeRtosPrio[static_cast<size_t>(ctx.priority)],
                &ctx.handle);
            if (rc != pdPASS) {
                std::fprintf(stderr,
                             "[jihad.rt.freertos] xTaskCreate failed for %s "
                             "(rc=%ld).\n",
                             priority_name(ctx.priority),
                             static_cast<long>(rc));
                // Roll back: ask all already-started tasks to exit.
                stop();
                return false;
            }
        }
        return true;
    }

    void stop() override
    {
        if (!running_) return;

        // 1. Signal exit to all running tasks.
        for (auto& ctx : threads_) {
            ctx.running.store(false, std::memory_order_release);
        }

        // 2. Delete each FreeRTOS task.  On the host stub this joins
        //    the underlying std::thread; on real FreeRTOS this removes
        //    the task from scheduler queues (the task self-deleted
        //    via `vTaskDelete(nullptr)` at end of run_freertos_task).
        for (auto& ctx : threads_) {
            if (ctx.handle != nullptr) {
                vTaskDelete(ctx.handle);
                ctx.handle = nullptr;
            }
        }

        running_ = false;
    }

    SchedulerStats stats() const override
    {
        SchedulerStats s;
        s.hard_rt       = snapshot(threads_[0]);
        s.soft_rt       = snapshot(threads_[1]);
        s.best_effort   = snapshot(threads_[2]);
        s.start_time_us = start_time_;
        s.now_us        = clock_->now_us();
        return s;
    }

    bool is_running() const override { return running_; }
    const char* name() const override { return "freertos_scheduler"; }

private:
    static ThreadStats snapshot(const ThreadContext& ctx) noexcept
    {
        ThreadStats out;
        out.priority        = ctx.priority;
        out.ticks_executed  = ctx.ticks.load(std::memory_order_relaxed);
        out.deadline_misses = ctx.misses.load(std::memory_order_relaxed);
        out.last_jitter_us  = ctx.last_jitter.load(std::memory_order_relaxed);
        out.peak_jitter_us  = ctx.peak_jitter.load(std::memory_order_relaxed);
        out.last_iter_us    = ctx.last_iter_us.load(std::memory_order_relaxed);
        out.peak_iter_us    = ctx.peak_iter_us.load(std::memory_order_relaxed);
        out.is_running      = ctx.running.load(std::memory_order_relaxed);
        return out;
    }

    // Called on start() failure to drop any partial divisor computation
    // so a second call to start() can re-evaluate from scratch.
    void reset_finalized_state() noexcept
    {
        for (auto& ctx : threads_) {
            ctx.base_rate_hz = 0;
            ctx.period_us    = 0;
            ctx.divisors.clear();
        }
    }

    ISteadyClock*                clock_      {nullptr};
    SchedulerConfig              cfg_        {};
    std::array<ThreadContext, 3> threads_    {};
    bool                         running_    {false};
    Timestamp_us                 start_time_ {0};
};

}  // namespace

std::unique_ptr<Scheduler> make_freertos_scheduler()
{
    return std::make_unique<FreeRtosScheduler>();
}

}  // namespace jihad::rt
