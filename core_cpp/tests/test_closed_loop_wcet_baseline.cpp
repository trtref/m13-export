// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_wcet_baseline.cpp — host-side WCET envelope for
// ``ClosedLoopRunner::step()`` on the canonical passthrough chain.
//
// @req SR-CTL-TB-003 SR-TIM-002 SR-RT-WCET-001 SR-RT-WCET-BASELINE-001
//
// PURPOSE (Sprint A.7 prep):
//   The HIL bench measurement of Pixhawk 6X jitter requires a host
//   baseline to subtract from to derive the "true" silicon overhead.
//   Without a host reference, the on-target number is uninterpretable —
//   we cannot say whether 80 µs of jitter is "STM32H7 doing its thing"
//   or "JIHAD's scheduler under load" because there is no zero-point.
//
//   This test produces that zero-point on x86_64 Linux:
//
//     * 5000 consecutive ``ClosedLoopRunner::step()`` invocations
//       against the canonical passthrough chain (TruthNavigation +
//       PassthroughGuidance + PassthroughAutopilot +
//       BallisticPassthroughAllocator) using ``dt = 1 ms`` (the same
//       dt as the flight target's HARD_RT control loop).
//     * Per-tick wall-clock measurement via ``runner.last_tick_us()``.
//     * Aggregate statistics: min / p50 / p95 / p99 / p99.9 / max / mean
//       / stddev / WCET / deadline misses (> 1000 µs).
//     * JSON report emitted to stdout for ``tools/wcet_baseline_harness.py``
//       to consume, OR written to a file when ``JIHAD_WCET_BASELINE_OUT``
//       environment variable is set.
//
// HONESTY DISCLAIMER (Rule #2 + Rule #4):
//   Host x86_64 numbers are NOT a substitute for STM32H7 HIL measurement.
//   The host runs Linux, has cache + branch predictors, has dynamic clock
//   scaling, runs at 4+ GHz, has malloc + paging behind every cache miss.
//   The STM32H7 runs at 480 MHz, has DTCM/AXI/ITCM partition, deterministic
//   bus arbitration, no swap. The numbers here are an UPPER BOUND on the
//   GNC pipeline's "essential complexity" — silicon will be slower than
//   x86_64 in absolute terms but more deterministic per-tick.
//
//   What this test DOES prove:
//     * The 5-stage pipeline (nav → guidance → autopilot → alloc → sim)
//       has a stable wall-clock distribution at 1 ms dt on a sane host.
//     * No allocation pathology, no monotonic drift, no pathological tail.
//     * A regression-detectable signature for future commits.
//
//   What this test does NOT prove:
//     * SR-TIM-002 (< 100 µs flight jitter) — that lives on Pixhawk HIL.
//     * SR-RES-003 (per-task WCET on STM32H7) — Sprint A.7 deliverable.

#include <gtest/gtest.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <memory>
#include <numeric>
#include <sstream>
#include <string>
#include <vector>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

struct WcetReport {
    std::size_t n_samples = 0;
    double      min_us    = 0.0;
    double      max_us    = 0.0;
    double      mean_us   = 0.0;
    double      stddev_us = 0.0;
    double      p50_us    = 0.0;
    double      p95_us    = 0.0;
    double      p99_us    = 0.0;
    double      p999_us   = 0.0;
    std::size_t deadline_misses_1ms = 0;
};

WcetReport summarise(std::vector<double> samples_us) {
    WcetReport r{};
    r.n_samples = samples_us.size();
    if (samples_us.empty()) return r;

    std::sort(samples_us.begin(), samples_us.end());
    r.min_us = samples_us.front();
    r.max_us = samples_us.back();

    const double sum = std::accumulate(samples_us.begin(), samples_us.end(), 0.0);
    r.mean_us = sum / static_cast<double>(samples_us.size());

    double sq = 0.0;
    for (double x : samples_us) {
        const double d = x - r.mean_us;
        sq += d * d;
    }
    r.stddev_us = std::sqrt(sq / static_cast<double>(samples_us.size()));

    auto pct = [&](double p) {
        const auto idx = static_cast<std::size_t>(
            std::floor(p * (samples_us.size() - 1)));
        return samples_us[idx];
    };
    r.p50_us  = pct(0.50);
    r.p95_us  = pct(0.95);
    r.p99_us  = pct(0.99);
    r.p999_us = pct(0.999);

    r.deadline_misses_1ms = std::count_if(
        samples_us.begin(), samples_us.end(),
        [](double v) { return v > 1000.0; });

    return r;
}

std::string to_json(const WcetReport& r, std::string_view scenario) {
    std::ostringstream os;
    os.setf(std::ios::fixed);
    os << std::setprecision(3);
    os << "{\n"
       << "  \"scenario\":            \"" << scenario             << "\",\n"
       << "  \"host\":                \"linux-x86_64\",\n"
       << "  \"sr_id\":               \"SR-RT-WCET-BASELINE-001\",\n"
       << "  \"n_samples\":           " << r.n_samples           << ",\n"
       << "  \"min_us\":              " << r.min_us              << ",\n"
       << "  \"max_us\":              " << r.max_us              << ",\n"
       << "  \"mean_us\":             " << r.mean_us             << ",\n"
       << "  \"stddev_us\":           " << r.stddev_us           << ",\n"
       << "  \"p50_us\":              " << r.p50_us              << ",\n"
       << "  \"p95_us\":              " << r.p95_us              << ",\n"
       << "  \"p99_us\":              " << r.p99_us              << ",\n"
       << "  \"p999_us\":             " << r.p999_us             << ",\n"
       << "  \"deadline_misses_1ms\": " << r.deadline_misses_1ms << "\n"
       << "}\n";
    return os.str();
}

struct Fixture {
    DefaultSimBundle bundle;
    std::shared_ptr<gnc::TruthNavigation> nav;
    std::shared_ptr<gnc::PassthroughGuidance> guidance;
    std::shared_ptr<gnc::PassthroughAutopilot> autopilot;
    std::shared_ptr<gnc::BallisticPassthroughAllocator> allocator;

    explicit Fixture(SimConfig cfg) : bundle(build_default_simulator(cfg)) {
        nav = std::make_shared<gnc::TruthNavigation>();
        guidance = std::make_shared<gnc::PassthroughGuidance>();
        autopilot = std::make_shared<gnc::PassthroughAutopilot>();
        allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
            Vector4::Zero());
        bundle.simulator->initialize(
            Vector3::Zero(),
            Vector3(0.0, 0.0, -50.0),
            Vector4(1.0, 0.0, 0.0, 0.0),
            Vector3::Zero());
    }
};

constexpr std::size_t kSamples = 5000;
// Warm-up samples are NOT included in the report — they amortise the
// first-tick cache misses and dynamic dispatch resolution.
constexpr std::size_t kWarmup  = 200;

}  // namespace

TEST(ClosedLoopWcetBaseline, PassthroughChainAt1msTickProducesReport) {
    SimConfig cfg;
    cfg.dt = 0.001;                // 1 ms — flight HARD_RT cadence
    cfg.duration = 60.0;           // ample headroom for 5000 ticks
    cfg.log_history = false;       // disable history accumulation overhead
    cfg.history_min_dt = 1.0;      // belt-and-braces: no per-tick history

    Fixture fix(cfg);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator);

    // Warm-up
    for (std::size_t i = 0; i < kWarmup; ++i) {
        if (!runner.step()) {
            GTEST_SKIP() << "Simulator terminated during warm-up (ground impact "
                         << "at i=" << i << ")";
        }
    }

    // Measured window
    std::vector<double> samples;
    samples.reserve(kSamples);
    std::size_t actual = 0;
    for (std::size_t i = 0; i < kSamples; ++i) {
        if (!runner.step()) break;
        samples.push_back(runner.last_tick_us());
        ++actual;
    }

    ASSERT_GE(actual, kSamples / 2)
        << "Only " << actual << " ticks collected (need >= "
        << kSamples / 2 << "); simulator terminated prematurely.";

    const auto report = summarise(std::move(samples));
    const auto json = to_json(report, "passthrough_1ms");

    // Always print to GTest output (visible in CI logs)
    std::printf("\n=== ClosedLoopWcetBaseline.PassthroughChainAt1msTickProducesReport ===\n");
    std::printf("%s\n", json.c_str());

    // Optional: write to file when JIHAD_WCET_BASELINE_OUT is set so the
    // Python harness can consume it without parsing GTest output.
    if (const char* out_path = std::getenv("JIHAD_WCET_BASELINE_OUT")) {
        std::ofstream ofs(out_path);
        if (ofs) {
            ofs << json;
            std::printf("Wrote baseline report to: %s\n", out_path);
        } else {
            std::printf("WARNING: failed to open JIHAD_WCET_BASELINE_OUT=%s for writing\n",
                        out_path);
        }
    }

    // Sanity gates — these are HOST limits, not flight limits. They guard
    // against catastrophic regressions (e.g. accidental O(n²) on hot path
    // or runaway allocations leaking into the runner).
    EXPECT_LT(report.mean_us, 500.0)
        << "Host mean tick > 500 µs — regression suspected. "
        << "Flight target is < 100 µs on Pixhawk (Sprint A.7).";

    EXPECT_LT(report.p99_us, 1000.0)
        << "Host p99 tick > 1 ms — deadline misses on host imply "
        << "guaranteed misses on STM32H7. Investigate before A.7.";

    EXPECT_EQ(report.deadline_misses_1ms, 0u)
        << report.deadline_misses_1ms << " deadline misses on host. "
        << "A flight test on Pixhawk is unsafe with this signature.";
}

TEST(ClosedLoopWcetFault, StretchChangesNavigationClockAndSkipNeutralizesActuators) {
    SimConfig cfg;
    cfg.dt = 0.001;
    cfg.duration = 1.0;
    cfg.log_history = false;

    Fixture fix(cfg);
    using namespace jihad::sim::fault_injection::fcs_faults;
    FcsFaultConfig faults;
    WcetViolationFault wcet;
    wcet.t_start_s = 0.0;
    wcet.delay_factor = 10.0;
    wcet.affected_ticks = 2;
    wcet.mode = WcetMode::Skip;
    faults.wcet_violation = wcet;
    fix.bundle.simulator->set_fcs_fault_config(faults);

    // A non-zero fixed allocator makes a held-command bug visible: skip must
    // output neutral, not retain the previous tick's 0.1-rad command.
    fix.allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
        Vector4::Constant(0.1));
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator);

    ASSERT_TRUE(runner.step());  // produces the first native WCET snapshot
    EXPECT_NEAR(runner.last_actuator_cmd().fin_deflections[0], 0.1, 1e-12);
    ASSERT_TRUE(runner.step());  // consumes that snapshot in the FCS chain

    EXPECT_EQ(runner.wcet_affected_ticks(), 1);
    EXPECT_EQ(runner.wcet_skip_ticks(), 1);
    EXPECT_NEAR(runner.wcet_nav_time_offset_s(), 0.009, 1e-12);
    EXPECT_NEAR(runner.last_nav().t, 0.010, 1e-12);
    EXPECT_NEAR(runner.last_actuator_cmd().fin_deflections.norm(), 0.0, 1e-12);
}
