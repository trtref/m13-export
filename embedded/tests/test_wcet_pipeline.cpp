// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_wcet_pipeline.cpp
// @req SR-TIM-001
// @req SR-HAL-005
//
// Worst-Case Execution Time (WCET) benchmark for SensorPipeline::step().
// Phase 7 (real-time scheduler) needs a concrete number to size its
// budget.  This benchmark:
//
//   1. Warms up the cache and JIT-style branch predictor with N_warm cycles.
//   2. Runs N_meas pipeline steps end-to-end against the mock HAL.
//   3. Reports min / median / p99 / max in microseconds.
//   4. Asserts the *median* fits inside a generous budget (200 µs at 1 kHz).
//
// The numbers are *informational* on a host PC (Linux desktop != target
// hardware).  The point is to (a) catch unbounded regressions early and
// (b) provide a reference baseline.  Phase 7 will re-run the benchmark
// on Jetson Nano / RPi target hardware.

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <vector>
#include <gtest/gtest.h>

#include "embedded/bus/sensor_pipeline.hpp"
#include "embedded/hal/hal_factory.hpp"

using namespace jihad::hal;
using namespace jihad::bus;
using clk = std::chrono::steady_clock;

namespace {

void update_nav(const ImuSample&, const GpsFix&, const BaroSample&, void*) {}
void compute_guidance(void*) {}
void compute_control(void*) {}
void allocate(ServoCommand* cmd, void*)
{
    cmd->angle_rad = {0.05, -0.05, 0.10, -0.10};
}

}  // namespace

TEST(WcetPipeline, Step_MedianUnder200us)
{
    HalBundle b = create_mock_hal();
    b.imu->init();
    b.gps->init();
    b.baro->init();
    b.servo->init();

    PipelineHooks h;
    h.update_nav       = update_nav;
    h.compute_guidance = compute_guidance;
    h.compute_control  = compute_control;
    h.allocate         = allocate;

    SensorPipeline p(b);
    p.set_hooks(h);

    // Warm-up
    for (int i = 0; i < 1000; ++i) p.step();

    // Measurement
    constexpr int N = 10000;
    std::vector<int64_t> samples_ns; samples_ns.reserve(N);
    for (int i = 0; i < N; ++i) {
        const auto t0 = clk::now();
        p.step();
        const auto t1 = clk::now();
        samples_ns.push_back(
            std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
    }

    std::sort(samples_ns.begin(), samples_ns.end());
    const auto pct = [&](double q) {
        const auto idx = static_cast<std::size_t>(q * (N - 1));
        return samples_ns[idx];
    };
    const int64_t min_ns = samples_ns.front();
    const int64_t med_ns = pct(0.50);
    const int64_t p99_ns = pct(0.99);
    const int64_t max_ns = samples_ns.back();

    std::printf("\n[WCET] SensorPipeline::step() — host PC (mock HAL):\n"
                "       min   = %6.2f us\n"
                "       p50   = %6.2f us\n"
                "       p99   = %6.2f us\n"
                "       max   = %6.2f us\n"
                "       1kHz budget = 1000us; 200us threshold (asserted on p50)\n",
                min_ns / 1000.0, med_ns / 1000.0, p99_ns / 1000.0, max_ns / 1000.0);

    // Median must fit comfortably inside a 1 ms tick budget.  We use 200 µs
    // (20 % of the 1 kHz budget) as the assertion threshold; Phase 7 will
    // tighten this on real hardware.
    EXPECT_LT(med_ns, 200'000) << "Median pipeline step exceeded 200 µs";
}
