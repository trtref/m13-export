// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/posix_scheduler.cpp — Hybrid 3-thread POSIX scheduler.
// @req SR-TIM-001
//
// CATEGORY: flight_essential
// @req SR-TIM-002
// @req SR-TIM-003
// @req SR-TIM-004
// @req SR-RES-003
//
// Design notes
// ------------
// Three long-lived pthreads are spawned at `start()`:
//
//   * HARD_RT      — cooperative tick loop at bounded LCM(rate_hz) of its tasks.
//                    Pinned to a CPU, SCHED_FIFO 90 (configurable), mlockall'd.
//                    Tasks here MUST be lifetime-stable and allocation-free.
//                    Runs control (1 kHz) + nav (200 Hz) in this project.
//   * SOFT_RT      — cooperative tick loop at bounded LCM(rate_hz) of its tasks.
//                    SCHED_FIFO 50. No CPU pinning.
//                    Runs telemetry (50 Hz) + watchdog poll (10 Hz).
//   * BEST_EFFORT  — cooperative tick loop at bounded LCM(rate_hz).
//                    SCHED_OTHER. Free to block on I/O.
//                    Runs logging drainer + black-box flush.
//
// Task registration rules
// -----------------------
// Each task's rate_hz MUST evenly divide the owning thread's base rate
// (the bounded least-common multiple of all tasks on that thread).
// Combinations whose LCM exceeds the safety cap are rejected by
// `start()` with a diagnostic.
//
// Graceful degradation
// --------------------
// On non-privileged processes (no CAP_SYS_NICE or non-root), the
// SCHED_FIFO + mlockall calls fail. We log a one-line warning and fall
// back to SCHED_OTHER. The scheduler still works and all tests except
// the hard-jitter one will pass.

#include "jihad/rt/scheduler.hpp"

#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <unistd.h>
#include <errno.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "jihad/rt/clock.hpp"
#include "jihad/rt/task.hpp"

namespace jihad::rt {

namespace {

// ---------------------------------------------------------------------------
// Utility — greatest common divisor for rate validation
// ---------------------------------------------------------------------------
constexpr uint32_t gcd_u32(uint32_t a, uint32_t b) noexcept
{
    while (b) { uint32_t t = a % b; a = b; b = t; }
    return a;
}

constexpr uint32_t kMaxThreadBaseRateHz = 10000u;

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
// ThreadContext — per-thread state bundle.  Lives in PosixScheduler.
// ---------------------------------------------------------------------------
struct ThreadContext {
    Priority               priority     {Priority::BEST_EFFORT};
    std::vector<Task>      tasks        {};
    std::vector<uint32_t>  divisors     {};   // divisors[i] = base_rate / task[i].rate_hz
    uint32_t               base_rate_hz {0};
    Duration_us            period_us    {0};

    std::thread            thr;
    std::atomic<bool>      running      {false};

    // Stats (atomic so the scheduler can snapshot without a mutex).
    std::atomic<uint64_t>    ticks         {0};
    std::atomic<uint64_t>    misses        {0};
    std::atomic<Duration_us> last_jitter   {0};
    std::atomic<Duration_us> peak_jitter   {0};
    std::atomic<Duration_us> last_iter_us  {0};
    std::atomic<Duration_us> peak_iter_us  {0};

    // Book-keeping for the fallback path when SCHED_FIFO is not available
    // (reported once on thread startup so we do not spam logs).
    bool sched_fifo_granted {false};
    bool cpu_pinned         {false};

    ThreadContext() = default;
    explicit ThreadContext(Priority p) : priority(p) {}
    ThreadContext(const ThreadContext&)            = delete;
    ThreadContext& operator=(const ThreadContext&) = delete;
    ThreadContext(ThreadContext&&)                 = delete;
    ThreadContext& operator=(ThreadContext&&)      = delete;
};

// ---------------------------------------------------------------------------
// Platform helpers — SCHED_FIFO / affinity / mlockall / PR_SET_NAME.
// All are best-effort.  Failures produce a single warning line.
// ---------------------------------------------------------------------------
bool try_set_fifo_priority(int prio)
{
    struct sched_param sp {};
    sp.sched_priority = prio;
    int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    if (rc == 0) return true;
    std::fprintf(stderr,
                 "[jihad.rt] SCHED_FIFO(prio=%d) refused (errno=%d: %s) — "
                 "running as SCHED_OTHER. Jitter will be elevated.\n",
                 prio, rc, std::strerror(rc));
    return false;
}

bool try_pin_to_cpu(int cpu)
{
    if (cpu < 0) return false;
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    int rc = pthread_setaffinity_np(pthread_self(), sizeof(set), &set);
    if (rc == 0) return true;
    std::fprintf(stderr,
                 "[jihad.rt] CPU pin to core %d failed (errno=%d: %s).\n",
                 cpu, rc, std::strerror(rc));
    return false;
}

void try_set_thread_name(const char* name)
{
    // PR_SET_NAME caps at 16 chars including NUL.
    char buf[16] = {0};
    std::snprintf(buf, sizeof(buf), "%s", name);
    prctl(PR_SET_NAME, reinterpret_cast<unsigned long>(buf), 0, 0, 0);
}

// ---------------------------------------------------------------------------
// The per-thread tick loop
// ---------------------------------------------------------------------------
void run_thread(ThreadContext* ctx, const SchedulerConfig* cfg, ISteadyClock* clk)
{
    // ----- 1. Platform setup (fire-and-forget) ------------------------------
    if (cfg->set_thread_names) {
        const char* tname = priority_name(ctx->priority);
        try_set_thread_name(tname);
    }

    if (ctx->priority == Priority::HARD_RT) {
        ctx->cpu_pinned = try_pin_to_cpu(cfg->hard_rt_cpu);
        ctx->sched_fifo_granted = try_set_fifo_priority(cfg->hard_rt_fifo_prio);
    } else if (ctx->priority == Priority::SOFT_RT) {
        ctx->sched_fifo_granted = try_set_fifo_priority(cfg->soft_rt_fifo_prio);
    }

    // ----- 2. Per-task init hooks ------------------------------------------
    for (const auto& t : ctx->tasks) {
        if (t.init) t.init();
    }

    // ----- 3. Tick loop -----------------------------------------------------
    const Duration_us period = ctx->period_us;
    uint64_t cycle = 0;
    Timestamp_us deadline = clk->now_us() + period;

    while (ctx->running.load(std::memory_order_acquire)) {
        // Sleep until the absolute tick boundary.
        clk->sleep_until(deadline);

        const Timestamp_us tick_start = clk->now_us();
        const int64_t jitter =
            static_cast<int64_t>(tick_start) - static_cast<int64_t>(deadline);
        const Duration_us jitter_abs =
            jitter < 0 ? static_cast<Duration_us>(-jitter)
                       : static_cast<Duration_us>(jitter);

        ctx->last_jitter.store(jitter_abs, std::memory_order_relaxed);
        Duration_us peak_j = ctx->peak_jitter.load(std::memory_order_relaxed);
        while (jitter_abs > peak_j &&
               !ctx->peak_jitter.compare_exchange_weak(peak_j, jitter_abs,
                                                       std::memory_order_relaxed)) {}

        // Execute all tasks whose divisor aligns with this cycle.
        for (size_t i = 0; i < ctx->tasks.size(); ++i) {
            const Task& t = ctx->tasks[i];
            if (cycle % ctx->divisors[i] == 0) {
                Timestamp_us step_start = clk->now_us();
                t.step();
                Timestamp_us step_end = clk->now_us();
                if (step_end - step_start > t.effective_deadline_us()) {
                    ctx->misses.fetch_add(1, std::memory_order_relaxed);
                }
            }
        }

        // Iteration accounting.
        Timestamp_us tick_end = clk->now_us();
        Duration_us iter = tick_end - tick_start;
        ctx->last_iter_us.store(iter, std::memory_order_relaxed);
        Duration_us peak_i = ctx->peak_iter_us.load(std::memory_order_relaxed);
        while (iter > peak_i &&
               !ctx->peak_iter_us.compare_exchange_weak(peak_i, iter,
                                                        std::memory_order_relaxed)) {}

        ctx->ticks.fetch_add(1, std::memory_order_relaxed);
        ++cycle;
        deadline += period;

        // If we are running so far behind that the deadline is already in
        // the past, re-anchor to `now` to prevent thrashing. This is a
        // safety net only; normal operation never hits it.
        Timestamp_us now = clk->now_us();
        if (deadline < now) deadline = now + period;
    }

    // ----- 4. Per-task shutdown hooks --------------------------------------
    for (const auto& t : ctx->tasks) {
        if (t.shutdown) t.shutdown();
    }
}

// ---------------------------------------------------------------------------
// PosixScheduler — concrete Scheduler implementation
// ---------------------------------------------------------------------------
class PosixScheduler final : public Scheduler {
public:
    PosixScheduler() : clock_(&steady_clock())
    {
        threads_[0].priority = Priority::HARD_RT;
        threads_[1].priority = Priority::SOFT_RT;
        threads_[2].priority = Priority::BEST_EFFORT;
    }
    ~PosixScheduler() override { stop(); }

    void set_clock(ISteadyClock& clk) override
    {
        if (running_) return;   // ignored after start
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
                         "[jihad.rt] add_task('%s') rejected — scheduler running.\n",
                         task.name.c_str());
            return false;
        }
        if (task.rate_hz == 0 || !task.step) {
            std::fprintf(stderr,
                         "[jihad.rt] add_task('%s') rejected — rate=%u or step null.\n",
                         task.name.c_str(), task.rate_hz);
            return false;
        }
        ThreadContext& ctx = thread_for(task.prio);
        ctx.tasks.push_back(std::move(task));
        return true;
    }

    bool start() override
    {
        if (running_) return false;
        if (cfg_.mlockall) {
            if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
                std::fprintf(stderr,
                             "[jihad.rt] mlockall refused (errno=%d: %s) — "
                             "continuing without memory lock.\n",
                             errno, std::strerror(errno));
            }
        }

        // Finalize each thread's schedule.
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
                                 "[jihad.rt] task '%s' rate %u Hz would make "
                                 "thread base exceed %u Hz — rejected.\n",
                                 t.name.c_str(), t.rate_hz,
                                 kMaxThreadBaseRateHz);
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
                                 "[jihad.rt] task '%s' rate %u Hz does not "
                                 "divide base %u Hz — rejected.\n",
                                 t.name.c_str(), t.rate_hz, base);
                    return false;
                }
                ctx.divisors[i] = base / t.rate_hz;
            }
        }

        start_time_ = clock_->now_us();
        running_ = true;

        for (auto& ctx : threads_) {
            if (ctx.tasks.empty()) continue;
            ctx.running.store(true, std::memory_order_release);
            ctx.thr = std::thread(run_thread, &ctx, &cfg_, clock_);
        }
        return true;
    }

    void stop() override
    {
        if (!running_) return;
        for (auto& ctx : threads_) {
            ctx.running.store(false, std::memory_order_release);
        }
        for (auto& ctx : threads_) {
            if (ctx.thr.joinable()) ctx.thr.join();
        }
        running_ = false;
    }

    SchedulerStats stats() const override
    {
        SchedulerStats s;
        s.hard_rt      = snapshot(threads_[0]);
        s.soft_rt      = snapshot(threads_[1]);
        s.best_effort  = snapshot(threads_[2]);
        s.start_time_us = start_time_;
        s.now_us       = clock_->now_us();
        return s;
    }

    bool is_running() const override { return running_; }
    const char* name() const override { return "posix_scheduler"; }

private:
    ThreadContext& thread_for(Priority p)
    {
        return threads_[static_cast<size_t>(p)];
    }

    static ThreadStats snapshot(const ThreadContext& ctx)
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

    ISteadyClock*           clock_       {nullptr};
    SchedulerConfig         cfg_         {};
    std::array<ThreadContext, 3> threads_ {};
    std::atomic<bool>       running_     {false};
    Timestamp_us            start_time_  {0};
};

}  // namespace

std::unique_ptr<Scheduler> make_scheduler()
{
    return std::make_unique<PosixScheduler>();
}

}  // namespace jihad::rt
