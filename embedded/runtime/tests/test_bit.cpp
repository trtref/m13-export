// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_bit.cpp
// @req SR-RT-BIT-001
//
// J-R2.6.5 — host stub tests for the pre-flight BIT runner.

#include <gtest/gtest.h>

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>

#include "jihad/runtime/bit.hpp"

namespace jr = jihad::runtime;

// =====================================================================
// Mock probes — minimal, allocation-free, fully controlled by the test.
// =====================================================================

namespace {

class MockSensor : public jr::ISensorProbe {
public:
    MockSensor(std::string name, uint32_t expected_id, uint32_t actual_id,
               bool ok = true, std::string detail = "")
        : name_(std::move(name)), expected_id_(expected_id),
          actual_id_(actual_id), ok_(ok), detail_(std::move(detail)) {}

    const char* name() const noexcept override { return name_.c_str(); }
    uint32_t    expected_id() const noexcept override { return expected_id_; }

    bool probe(uint32_t* out_id, jr::BitProbeResult* out_result) noexcept override {
        ++calls_;
        *out_id = actual_id_;
        out_result->ok = ok_;
        out_result->error_code = ok_ ? 0u : 0xDEAD;
        out_result->duration_us = duration_us_;
        if (!detail_.empty()) {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "%s", detail_.c_str());
        } else if (ok_) {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "ok");
        }
        return ok_;
    }

    int      calls() const noexcept { return calls_; }
    void     set_duration_us(uint32_t d) noexcept { duration_us_ = d; }

private:
    std::string name_;
    uint32_t    expected_id_;
    uint32_t    actual_id_;
    bool        ok_;
    std::string detail_;
    uint32_t    duration_us_ = 100;
    int         calls_ = 0;
};

class MockActuator : public jr::IActuatorProbe {
public:
    MockActuator(std::string name, double readback_offset = 0.0,
                 bool returns_ok = true)
        : name_(std::move(name)), offset_(readback_offset),
          returns_ok_(returns_ok) {}

    const char* name() const noexcept override { return name_.c_str(); }

    bool probe(jihad::Scalar command, jihad::Scalar tolerance,
               jr::BitProbeResult* out_result) noexcept override {
        ++calls_;
        last_command_ = command;
        const double readback = command + offset_;
        const double err = std::fabs(readback - command);
        const bool within = err <= tolerance + 1e-9;

        if (!returns_ok_) {
            out_result->ok = false;
            out_result->error_code = 0xBEEF;
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "bus error");
            return false;
        }
        out_result->ok = within;
        out_result->error_code = within ? 0u : 0xB1;
        if (!within) {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "err=%.3f tol=%.3f", err, tolerance);
        } else {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "ok err=%.3f", err);
        }
        return within;
    }

    int           calls()        const noexcept { return calls_; }
    jihad::Scalar last_command() const noexcept { return last_command_; }

private:
    std::string   name_;
    double        offset_;
    bool          returns_ok_;
    jihad::Scalar last_command_ = 0.0;
    int           calls_ = 0;
};

class MockClock : public jr::IClockProbe {
public:
    MockClock(double skew_ppm, bool returns_ok = true)
        : skew_ppm_(skew_ppm), returns_ok_(returns_ok) {}

    bool measure_skew_ppm(jihad::Scalar* out_ppm,
                          jr::BitProbeResult* out_result) noexcept override {
        ++calls_;
        *out_ppm = skew_ppm_;
        out_result->ok = returns_ok_;
        if (returns_ok_) {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "skew=%.4fppm", skew_ppm_);
        } else {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "no pps lock");
        }
        return returns_ok_;
    }

    int calls() const noexcept { return calls_; }

private:
    double skew_ppm_;
    bool   returns_ok_;
    int    calls_ = 0;
};

class MockHeap : public jr::IHeapProbe {
public:
    MockHeap(double frag_pct, bool returns_ok = true)
        : frag_pct_(frag_pct), returns_ok_(returns_ok) {}

    bool measure_fragmentation_pct(jihad::Scalar* out_pct,
                                   jr::BitProbeResult* out_result) noexcept override {
        ++calls_;
        *out_pct = frag_pct_;
        out_result->ok = returns_ok_;
        if (returns_ok_) {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "frag=%.2f%%", frag_pct_);
        } else {
            std::snprintf(out_result->detail, sizeof(out_result->detail),
                          "allocator query failed");
        }
        return returns_ok_;
    }

    int calls() const noexcept { return calls_; }

private:
    double frag_pct_;
    bool   returns_ok_;
    int    calls_ = 0;
};

// Deterministic mock clock for timeout enforcement.
struct MockNow {
    static uint64_t value;
    static uint64_t get() noexcept { return value; }
};
uint64_t MockNow::value = 0;

void reset_mock_now(uint64_t v = 0) noexcept { MockNow::value = v; }
void advance_mock_now(uint64_t dt) noexcept { MockNow::value += dt; }

}  // namespace

// =====================================================================
// Happy path — every phase passes
// =====================================================================

TEST(Bit, AllPhasesPassWithDefaultConfig) {
    jr::BitRunner runner;

    MockSensor   imu  ("ICM-42688P",   0x47, 0x47);
    MockSensor   baro ("MS5611",       0x00, 0x00);  // expected_id=0 → ID check skipped
    MockSensor   gps  ("ZED-F9P",      0x42, 0x42);
    MockActuator fin1 ("fin-1", 0.0);
    MockActuator fin2 ("fin-2", 0.01);  // 1 % off, within 5 % tolerance
    MockClock    clk  (0.5);            // 0.5 ppm < 1 ppm
    MockHeap     hp   (10.0);           // 10 % < 25 %

    runner.add_sensor(&imu);
    runner.add_sensor(&baro);
    runner.add_sensor(&gps);
    runner.add_actuator(&fin1);
    runner.add_actuator(&fin2);
    runner.set_clock_probe(&clk);
    runner.set_heap_probe(&hp);

    auto report = runner.run(nullptr);

    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Done);
    EXPECT_EQ(report.sensor_count, 3u);
    EXPECT_EQ(report.sensors_passed, 3u);
    EXPECT_EQ(report.actuator_count, 2u);
    EXPECT_EQ(report.actuators_passed, 2u);
    EXPECT_EQ(report.first_failed_sensor, -1);
    EXPECT_EQ(report.first_failed_actuator, -1);
    EXPECT_TRUE(report.clock_phase_run);
    EXPECT_TRUE(report.heap_phase_run);
    EXPECT_DOUBLE_EQ(report.measured_clock_skew_ppm, 0.5);
    EXPECT_DOUBLE_EQ(report.measured_heap_frag_pct, 10.0);
    EXPECT_STREQ(report.failure_reason, "");
    EXPECT_TRUE(runner.arming_ok());

    // All probes called exactly once.
    EXPECT_EQ(imu.calls(),  1);
    EXPECT_EQ(baro.calls(), 1);
    EXPECT_EQ(gps.calls(),  1);
    EXPECT_EQ(fin1.calls(), 1);
    EXPECT_EQ(fin2.calls(), 1);
    EXPECT_EQ(clk.calls(),  1);
    EXPECT_EQ(hp.calls(),   1);
}

// =====================================================================
// Sensor failures
// =====================================================================

TEST(Bit, SensorIdMismatchBlocksArming) {
    jr::BitRunner runner;
    MockSensor   imu  ("ICM-42688P", 0x47, 0x47);
    MockSensor   bad  ("FakeSensor", 0x42, 0xFF);  // ID mismatch
    MockSensor   gps  ("ZED-F9P",    0x99, 0x99);  // would have passed
    runner.add_sensor(&imu);
    runner.add_sensor(&bad);
    runner.add_sensor(&gps);

    auto report = runner.run(nullptr);

    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Sensors);
    EXPECT_EQ(report.first_failed_sensor, 1);
    EXPECT_EQ(report.sensors_passed, 1u);
    // Fail-fast: 3rd sensor not probed.
    EXPECT_EQ(gps.calls(), 0);
    EXPECT_FALSE(runner.arming_ok());
    EXPECT_NE(std::strstr(report.failure_reason, "FakeSensor"), nullptr);
    EXPECT_NE(std::strstr(report.failure_reason, "id mismatch"), nullptr);
}

TEST(Bit, SensorProbeReportsFailureBlocksArming) {
    jr::BitRunner runner;
    MockSensor imu("ICM-42688P", 0x47, 0x47);
    MockSensor brk("BrokenSensor", 0x10, 0x10, /*ok=*/false, "bus timeout");
    runner.add_sensor(&imu);
    runner.add_sensor(&brk);

    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Sensors);
    EXPECT_EQ(report.first_failed_sensor, 1);
    EXPECT_NE(std::strstr(report.failure_reason, "bus timeout"), nullptr);
    EXPECT_FALSE(runner.arming_ok());
}

TEST(Bit, ZeroExpectedIdSkipsIdMatchCheck) {
    // A probe that returns expected_id() == 0 must not be flagged as
    // mismatched no matter what actual_id is — useful for sensors that
    // have no WHO_AM_I register (e.g. some pitot tubes).
    jr::BitRunner runner;
    MockSensor pitot("MS4525DO", 0x00, 0xAB);   // ID check skipped
    runner.add_sensor(&pitot);

    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_TRUE(runner.arming_ok());
}

// =====================================================================
// Actuator failures
// =====================================================================

TEST(Bit, ActuatorOutOfToleranceBlocksArming) {
    jr::BitRunner runner;
    MockSensor   imu("ICM-42688P", 0x47, 0x47);
    MockActuator fin1("fin-1", 0.0);
    MockActuator fin2("fin-2", 0.10);   // 10 % off, > 5 % tolerance
    runner.add_sensor(&imu);
    runner.add_actuator(&fin1);
    runner.add_actuator(&fin2);

    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Actuators);
    EXPECT_EQ(report.first_failed_actuator, 1);
    EXPECT_FALSE(runner.arming_ok());
    EXPECT_NE(std::strstr(report.failure_reason, "fin-2"), nullptr);
}

TEST(Bit, ActuatorBusErrorBlocksArming) {
    jr::BitRunner runner;
    MockSensor   imu("ICM-42688P", 0x47, 0x47);
    MockActuator brk("fin-broken", 0.0, /*returns_ok=*/false);
    runner.add_sensor(&imu);
    runner.add_actuator(&brk);

    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Actuators);
    EXPECT_EQ(report.first_failed_actuator, 0);
    EXPECT_NE(std::strstr(report.failure_reason, "bus error"), nullptr);
    EXPECT_FALSE(runner.arming_ok());
}

TEST(Bit, ActuatorCommandIsPassedThrough) {
    jr::BitRunner runner;
    jr::BitConfig cfg;
    cfg.actuator_test_command = 0.25;
    cfg.actuator_tolerance_norm = 0.10;
    runner.set_config(cfg);

    MockActuator fin1("fin-1", 0.05);
    runner.add_actuator(&fin1);
    runner.run(nullptr);

    EXPECT_DOUBLE_EQ(fin1.last_command(), 0.25);
}

// =====================================================================
// Clock phase
// =====================================================================

TEST(Bit, ClockSkewWithinBudgetPasses) {
    jr::BitRunner runner;
    MockClock clk(0.7);     // 0.7 ppm < 1 ppm
    runner.set_clock_probe(&clk);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_TRUE(report.clock_phase_run);
    EXPECT_DOUBLE_EQ(report.measured_clock_skew_ppm, 0.7);
}

TEST(Bit, ClockSkewExceedingBudgetBlocksArming) {
    jr::BitRunner runner;
    MockClock clk(2.5);     // 2.5 ppm > 1 ppm
    runner.set_clock_probe(&clk);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Clock);
    EXPECT_DOUBLE_EQ(report.measured_clock_skew_ppm, 2.5);
    EXPECT_NE(std::strstr(report.failure_reason, "ppm"), nullptr);
    EXPECT_FALSE(runner.arming_ok());
}

TEST(Bit, ClockNegativeSkewIsAbsoluteValued) {
    jr::BitRunner runner;
    MockClock clk(-2.0);    // -2 ppm → |skew| = 2 ppm > 1 ppm
    runner.set_clock_probe(&clk);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Clock);
}

TEST(Bit, ClockProbeUnavailableSkipsPhase) {
    jr::BitRunner runner;
    // No clock probe set — phase is skipped.
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_FALSE(report.clock_phase_run);
    EXPECT_TRUE(runner.arming_ok());
}

TEST(Bit, ClockProbeFailureBlocksArming) {
    jr::BitRunner runner;
    MockClock clk(0.0, /*returns_ok=*/false);
    runner.set_clock_probe(&clk);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Clock);
    EXPECT_NE(std::strstr(report.failure_reason, "no pps lock"), nullptr);
}

// =====================================================================
// Heap phase
// =====================================================================

TEST(Bit, HeapFragmentationWithinBudgetPasses) {
    jr::BitRunner runner;
    MockHeap hp(15.0);   // 15 % < 25 %
    runner.set_heap_probe(&hp);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_TRUE(report.heap_phase_run);
    EXPECT_DOUBLE_EQ(report.measured_heap_frag_pct, 15.0);
}

TEST(Bit, HeapFragmentationOverBudgetBlocksArming) {
    jr::BitRunner runner;
    MockHeap hp(40.0);   // 40 % > 25 %
    runner.set_heap_probe(&hp);
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Failed);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Heap);
    EXPECT_DOUBLE_EQ(report.measured_heap_frag_pct, 40.0);
    EXPECT_FALSE(runner.arming_ok());
    EXPECT_NE(std::strstr(report.failure_reason, "%"), nullptr);
}

TEST(Bit, HeapProbeUnavailableSkipsPhase) {
    jr::BitRunner runner;
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_FALSE(report.heap_phase_run);
}

// =====================================================================
// Timeout enforcement
// =====================================================================

TEST(Bit, TimeoutBlocksSubsequentPhases) {
    reset_mock_now();
    jr::BitConfig cfg;
    cfg.total_timeout_us = 1'000'000;   // 1 s window
    jr::BitRunner runner(cfg);

    class SlowSensor : public jr::ISensorProbe {
    public:
        const char* name() const noexcept override { return "slow-sensor"; }
        uint32_t expected_id() const noexcept override { return 0x01; }
        bool probe(uint32_t* out_id, jr::BitProbeResult* out) noexcept override {
            *out_id = 0x01;
            out->ok = true;
            // Each probe advances the mock clock by 600 ms.
            advance_mock_now(600'000);
            return true;
        }
    };

    SlowSensor s1, s2, s3;
    runner.add_sensor(&s1);
    runner.add_sensor(&s2);
    runner.add_sensor(&s3);    // window would be exhausted before this one

    auto report = runner.run(&MockNow::get);
    EXPECT_EQ(report.status, jr::BitStatus::Timeout);
    EXPECT_EQ(report.failure_phase, jr::BitPhase::Sensors);
    EXPECT_NE(std::strstr(report.failure_reason, "timeout"), nullptr);
    EXPECT_FALSE(runner.arming_ok());
}

TEST(Bit, AllPhasesFitWithinDefaultThirtySecondBudget) {
    // Even with 16 sensors + 8 actuators + clock + heap at 1 ms each,
    // we are still in microseconds — verifies SR-RT-BIT-001's 30 s
    // budget is comfortably padded.
    reset_mock_now();
    jr::BitRunner runner;

    class FastSensor : public jr::ISensorProbe {
    public:
        const char* name() const noexcept override { return "imu"; }
        uint32_t expected_id() const noexcept override { return 0x47; }
        bool probe(uint32_t* out_id, jr::BitProbeResult* out) noexcept override {
            *out_id = 0x47;
            out->ok = true;
            advance_mock_now(1'000);   // 1 ms
            return true;
        }
    };
    FastSensor sensors[16];

    class FastActuator : public jr::IActuatorProbe {
    public:
        const char* name() const noexcept override { return "fin"; }
        bool probe(jihad::Scalar c, jihad::Scalar /*tol*/,
                   jr::BitProbeResult* out) noexcept override {
            out->ok = true;
            (void)c;
            advance_mock_now(1'000);
            return true;
        }
    };
    FastActuator acts[8];

    MockClock clk(0.0);
    MockHeap  hp (0.0);

    for (auto& s : sensors) runner.add_sensor(&s);
    for (auto& a : acts)    runner.add_actuator(&a);
    runner.set_clock_probe(&clk);
    runner.set_heap_probe(&hp);

    auto report = runner.run(&MockNow::get);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_LT(report.total_duration_us, 30'000'000u);  // well under 30 s
}

// =====================================================================
// Capacity limits
// =====================================================================

TEST(Bit, AddBeyondCapacityReturnsNegativeOne) {
    jr::BitRunner runner;
    MockSensor s("imu", 0x01, 0x01);
    for (std::size_t i = 0; i < jr::BitRunner::kMaxSensors; ++i) {
        EXPECT_GE(runner.add_sensor(&s), 0);
    }
    EXPECT_EQ(runner.add_sensor(&s), -1);
    EXPECT_EQ(runner.sensor_count(), jr::BitRunner::kMaxSensors);

    MockActuator a("fin");
    for (std::size_t i = 0; i < jr::BitRunner::kMaxActuators; ++i) {
        EXPECT_GE(runner.add_actuator(&a), 0);
    }
    EXPECT_EQ(runner.add_actuator(&a), -1);
}

TEST(Bit, NullProbeIsRejected) {
    jr::BitRunner runner;
    EXPECT_EQ(runner.add_sensor  (nullptr), -1);
    EXPECT_EQ(runner.add_actuator(nullptr), -1);
}

// =====================================================================
// Empty BIT (degenerate case)
// =====================================================================

TEST(Bit, NoProbesPassesTrivially) {
    jr::BitRunner runner;
    auto report = runner.run(nullptr);
    EXPECT_EQ(report.status, jr::BitStatus::Passed);
    EXPECT_TRUE(runner.arming_ok());
    EXPECT_EQ(report.sensor_count, 0u);
    EXPECT_EQ(report.actuator_count, 0u);
}

// =====================================================================
// Pure-logic helper — exhaustive states
// =====================================================================

TEST(BitEvaluate, PassReportYieldsArmingOkAndEmptyReason) {
    jr::BitReport r;
    r.status = jr::BitStatus::Passed;
    bool ok = false;
    char reason[jr::BitReport::kReasonCap] = "leftover-data";
    jr::BitRunner::evaluate_report(r, &ok, &reason);
    EXPECT_TRUE(ok);
    EXPECT_STREQ(reason, "");
}

TEST(BitEvaluate, FailedReportBlocksArmingAndCopiesReason) {
    jr::BitReport r;
    r.status = jr::BitStatus::Failed;
    std::snprintf(r.failure_reason, sizeof(r.failure_reason),
                  "sensor[2] failed");
    bool ok = true;
    char reason[jr::BitReport::kReasonCap] = {};
    jr::BitRunner::evaluate_report(r, &ok, &reason);
    EXPECT_FALSE(ok);
    EXPECT_STREQ(reason, "sensor[2] failed");
}

TEST(BitEvaluate, TimeoutReportBlocksArmingWithFallbackReason) {
    jr::BitReport r;
    r.status = jr::BitStatus::Timeout;   // failure_reason left empty
    bool ok = true;
    char reason[jr::BitReport::kReasonCap] = {};
    jr::BitRunner::evaluate_report(r, &ok, &reason);
    EXPECT_FALSE(ok);
    EXPECT_STREQ(reason, "BIT timed out");
}

TEST(BitEvaluate, NotRunReportBlocksArming) {
    jr::BitReport r;       // default: status == NotRun
    bool ok = true;
    char reason[jr::BitReport::kReasonCap] = {};
    jr::BitRunner::evaluate_report(r, &ok, &reason);
    EXPECT_FALSE(ok);
    EXPECT_NE(reason[0], '\0');
}

TEST(BitEvaluate, NullOutputsDoNotCrash) {
    jr::BitReport r;
    r.status = jr::BitStatus::Failed;
    // No assertion — just verify no crash.
    jr::BitRunner::evaluate_report(r, nullptr, nullptr);
    bool ok = false;
    jr::BitRunner::evaluate_report(r, &ok, nullptr);
    EXPECT_FALSE(ok);
}

// =====================================================================
// Phase / status string round-trip (UI-friendly diagnostics)
// =====================================================================

TEST(BitStrings, PhaseAndStatusEnumToString) {
    EXPECT_STREQ(jr::to_string(jr::BitPhase::Sensors),   "sensors");
    EXPECT_STREQ(jr::to_string(jr::BitPhase::Actuators), "actuators");
    EXPECT_STREQ(jr::to_string(jr::BitPhase::Clock),     "clock");
    EXPECT_STREQ(jr::to_string(jr::BitPhase::Heap),      "heap");
    EXPECT_STREQ(jr::to_string(jr::BitPhase::Done),      "done");
    EXPECT_STREQ(jr::to_string(jr::BitStatus::Passed),     "passed");
    EXPECT_STREQ(jr::to_string(jr::BitStatus::Failed),     "failed");
    EXPECT_STREQ(jr::to_string(jr::BitStatus::Timeout),    "timeout");
    EXPECT_STREQ(jr::to_string(jr::BitStatus::NotRun),     "not_run");
    EXPECT_STREQ(jr::to_string(jr::BitStatus::InProgress), "in_progress");
}
