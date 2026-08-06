// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/wcet_monitor.cpp
// @req SR-WCET-001

#include "jihad/runtime/wcet_monitor.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>

namespace jihad::runtime {

WcetMonitor::WcetMonitor(rt::Scheduler*    sch,
                         WcetBudget        budget,
                         ViolationCallback callback,
                         void*             user) noexcept
    : sch_(sch), budget_(budget), callback_(callback), callback_user_(user)
{}

void WcetMonitor::set_budget(const WcetBudget& budget) noexcept
{
    budget_ = budget;
}

void WcetMonitor::reset() noexcept
{
    prev_stats_  = rt::SchedulerStats{};
    has_prev_    = false;
    last_report_ = WcetReport{};
}

// ─────────────────────────────────────────────────────────────────────
// Pure LOGIC — evaluate_logic
// ─────────────────────────────────────────────────────────────────────
//
// Checks every metric against its budget.  First violation wins for the
// `violation_reason` slot (callers can correlate further from raw fields).
// ─────────────────────────────────────────────────────────────────────

namespace {

// snprintf-into a fixed buffer.  Always NUL-terminates; truncates safely.
void set_reason(char (&dst)[WcetReport::kReasonCap], const char* fmt,
                const char* cls, uint64_t actual, uint64_t budget) noexcept
{
    // We cannot rely on `%llu` width matching on all toolchains, but
    // host + gcc-arm-none-eabi both honour it.  The buffer is fixed
    // size so we cap.
    std::snprintf(dst, WcetReport::kReasonCap, fmt, cls,
                  static_cast<unsigned long long>(actual),
                  static_cast<unsigned long long>(budget));
}

}  // namespace

void WcetMonitor::evaluate_logic(const WcetBudget& b,
                                 WcetReport*       r) noexcept
{
    if (r == nullptr) return;
    r->all_within_budget = true;
    r->violation_reason[0] = '\0';

    auto check_iter = [&](const char* cls,
                          rt::Duration_us peak,
                          rt::Duration_us max) {
        if (!r->all_within_budget) return;
        if (max == 0) return;   // disabled
        if (peak > max) {
            set_reason(r->violation_reason,
                       "%s iter peak %lluus > budget %lluus",
                       cls,
                       static_cast<uint64_t>(peak),
                       static_cast<uint64_t>(max));
            r->all_within_budget = false;
        }
    };

    auto check_jitter = [&](const char* cls,
                            rt::Duration_us peak,
                            rt::Duration_us max) {
        if (!r->all_within_budget) return;
        if (max == 0) return;
        if (peak > max) {
            set_reason(r->violation_reason,
                       "%s jitter peak %lluus > budget %lluus",
                       cls,
                       static_cast<uint64_t>(peak),
                       static_cast<uint64_t>(max));
            r->all_within_budget = false;
        }
    };

    auto check_misses = [&](const char* cls,
                            uint64_t delta,
                            uint64_t max) {
        if (!r->all_within_budget) return;
        if (delta > max) {
            set_reason(r->violation_reason,
                       "%s missed %llu in window > %llu",
                       cls, delta, max);
            r->all_within_budget = false;
        }
    };

    check_iter  ("hard_rt",     r->hard_rt_peak_iter_us,
                                b.hard_rt_iter_max_us);
    check_jitter("hard_rt",     r->hard_rt_peak_jitter_us,
                                b.hard_rt_jitter_max_us);
    check_misses("hard_rt",     r->hard_rt_misses_delta,
                                b.hard_rt_max_misses_per_window);

    check_iter  ("soft_rt",     r->soft_rt_peak_iter_us,
                                b.soft_rt_iter_max_us);
    check_jitter("soft_rt",     r->soft_rt_peak_jitter_us,
                                b.soft_rt_jitter_max_us);
    check_misses("soft_rt",     r->soft_rt_misses_delta,
                                b.soft_rt_max_misses_per_window);

    check_iter  ("best_effort", r->best_effort_peak_iter_us,
                                b.best_effort_iter_max_us);
    check_jitter("best_effort", r->best_effort_peak_jitter_us,
                                b.best_effort_jitter_max_us);
    check_misses("best_effort", r->best_effort_misses_delta,
                                b.best_effort_max_misses_per_window);
}

// ─────────────────────────────────────────────────────────────────────
// poll() — gather + evaluate
// ─────────────────────────────────────────────────────────────────────

WcetReport WcetMonitor::poll() noexcept
{
    WcetReport r = last_report_;   // carry forward running peaks
    ++r.polls_total;

    if (sch_ == nullptr) {
        // Test or pre-init mode.  Just evaluate the carried-forward
        // state against the budget.
        evaluate_logic(budget_, &r);
        last_report_ = r;
        if (!r.all_within_budget) {
            ++violation_count_;
            if (callback_) callback_(r, callback_user_);
        }
        return r;
    }

    const rt::SchedulerStats now = sch_->stats();

    // Running peaks — max of carried + new.  The scheduler's `peak_*`
    // fields are already monotonic but we keep our own copy so a future
    // `reset_peaks()` on the scheduler doesn't lose history here.
    r.hard_rt_peak_iter_us       = std::max(r.hard_rt_peak_iter_us,
                                            now.hard_rt.peak_iter_us);
    r.hard_rt_peak_jitter_us     = std::max(r.hard_rt_peak_jitter_us,
                                            now.hard_rt.peak_jitter_us);
    r.soft_rt_peak_iter_us       = std::max(r.soft_rt_peak_iter_us,
                                            now.soft_rt.peak_iter_us);
    r.soft_rt_peak_jitter_us     = std::max(r.soft_rt_peak_jitter_us,
                                            now.soft_rt.peak_jitter_us);
    r.best_effort_peak_iter_us   = std::max(r.best_effort_peak_iter_us,
                                            now.best_effort.peak_iter_us);
    r.best_effort_peak_jitter_us = std::max(r.best_effort_peak_jitter_us,
                                            now.best_effort.peak_jitter_us);

    // Miss deltas — relative to previous poll (zero on the first call).
    if (has_prev_) {
        const uint64_t hp = now.hard_rt.deadline_misses;
        const uint64_t sp = now.soft_rt.deadline_misses;
        const uint64_t bp = now.best_effort.deadline_misses;
        r.hard_rt_misses_delta = (hp >= prev_stats_.hard_rt.deadline_misses)
            ? hp - prev_stats_.hard_rt.deadline_misses : 0;
        r.soft_rt_misses_delta = (sp >= prev_stats_.soft_rt.deadline_misses)
            ? sp - prev_stats_.soft_rt.deadline_misses : 0;
        r.best_effort_misses_delta =
            (bp >= prev_stats_.best_effort.deadline_misses)
            ? bp - prev_stats_.best_effort.deadline_misses : 0;
    } else {
        r.hard_rt_misses_delta     = 0;
        r.soft_rt_misses_delta     = 0;
        r.best_effort_misses_delta = 0;
        has_prev_ = true;
    }

    r.hard_rt_misses_total     = now.hard_rt.deadline_misses;
    r.soft_rt_misses_total     = now.soft_rt.deadline_misses;
    r.best_effort_misses_total = now.best_effort.deadline_misses;

    prev_stats_ = now;

    evaluate_logic(budget_, &r);
    last_report_ = r;

    if (!r.all_within_budget) {
        ++violation_count_;
        if (callback_) callback_(r, callback_user_);
    }
    return r;
}

}  // namespace jihad::runtime
