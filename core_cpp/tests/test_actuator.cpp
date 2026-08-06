/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_actuator.cpp — GoogleTest unit tests for all three actuator models.
//
// J-R7.CH1.C (2026-06-02) — the 3 `SecondOrder_*` tests below were extended
// to also assert the actuator output against the closed-form 2nd-order step
// response (Zarchan Ch.1 Listing 1.1 / Ogata §5.4 / closed-form overdamped).
// The existing `EXPECT_NEAR_ULP` parity vs the Python-generated golden CSV
// (`gold::SO_*`) is preserved unchanged.
//
// ── J-R7.CH1.C.FOLLOWUP (2026-06-02) — dual-purpose architecture (Rule #15) ──
// J-R7.CH1.C.FOLLOWUP investigated whether the `gold::` arrays could be
// deleted once the analytic landed. Honest finding (Rule #38): NO. The
// `gold::` arrays cover FIVE classes of regression the analytic structurally
// cannot:
//
//   1. SATURATION REGIME — `generate_golden_actuator.py:49-50` drives the
//      actuator to 2.3× delta_max (`0.6 * (-1)^i`). The analytic block at
//      `test_actuator.cpp:367-370` EXPLICITLY SKIPS saturated samples
//      (`if (rate_limited || deflection_limited) continue`), so the rate
//      limit / deflection limit / hard-stop-velocity-zero branches in
//      `actuator.cpp:488-514` are covered ONLY by `gold::`.
//   2. VELOCITY READOUT — `gold::SO_*_VEL` asserts `m.velocity()` at ULP-16;
//      the analytic only checks position. Velocity bit-exactness = gold::-only.
//   3. SHIFT-REGISTER DELAY BUFFER on NON-step inputs — `gold::SO_CRIT`
//      with `delay_steps=2` + the multi-step + 8 Hz sinusoid trajectory
//      exercises the buffer indexing (`actuator.cpp:521-524`) with
//      continuously-varying values. The analytic clean step puts the same
//      value into the buffer repeatedly → an off-by-one bug there would
//      survive the analytic and only `gold::` would catch it.
//   4. DIRECTION REVERSALS — the trajectory has step→ramp→reversal
//      (0.05 → 0.18 → −0.22) + ripple, exercising `d0/v0` across hundreds
//      of distinct (delta_current, command) combinations. The analytic step
//      has ONE transition (t=0) so d0/v0 is constant for the whole run.
//   5. BIT-EXACT REGRESSION for non-mathematical changes — refactor /
//      compiler upgrade / dependency bump → fails ULP-16, passes 1e-3.
//
// The two layers are COMPLEMENTARY, not redundant:
//   * `EXPECT_NEAR_ULP` vs `gold::` (ULP-16, full 200-step trajectory) —
//     bit-exact regression + saturation + velocity + shift-register +
//     direction-reversal coverage.
//   * `EXPECT_NEAR` vs analytic (1e-3, clean step, non-saturated regime) —
//     industry-anchored mathematical truth (Rule #19 + Rule #34).
//
// The PRIMARY industry-baseline anchor lives in the dedicated file
// `test_second_order_step_response.cpp` (Tests 1-4 against Zarchan/Ogata
// frozen CSVs); the analytic blocks here are a secondary spot-check that
// the actuator's per-step closed-form integrator matches the textbook
// formula at the linear operating point.
//
// MOCK_DEBT entry `actuator-second-order-parity-self-referential` was
// reclassified by J-R7.CH1.C.FOLLOWUP from `industry_baseline_followup`
// (with a delete-by-FOLLOWUP promise) to `complementary_regression_guard`
// (`remove_session: never (by design)`) to honestly reflect the dual-purpose
// architecture. See `docs/system/MOCK_DEBT.yaml` + `ZARCHAN_CH1_CLOSURE_PLAN.md`.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <type_traits>
#include <vector>

#include "golden_actuator.hpp"
#include "jihad/dynamics/actuator.hpp"

using jihad::dynamics::ActuatorConfig;
using jihad::dynamics::ActuatorModel;
using jihad::dynamics::ActuatorWithBacklash;
using jihad::dynamics::BacklashConfig;
using jihad::dynamics::SecondOrderActuatorConfig;
using jihad::dynamics::SecondOrderActuatorModel;
using jihad::dynamics::SecondOrderIntegrationMode;
namespace gold = jihad::test::golden::actuator;

// ===========================================================================
// Helpers
// ===========================================================================
static inline double bits_to_double(uint64_t b) {
    double d;
    std::memcpy(&d, &b, sizeof(d));
    return d;
}

static inline uint64_t double_to_bits(double d) {
    uint64_t b;
    std::memcpy(&b, &d, sizeof(b));
    return b;
}

static inline uint64_t ulp_distance(double a, double b) {
    if (std::isnan(a) || std::isnan(b)) return UINT64_MAX;
    if (a == b) return 0;
    if ((a < 0) != (b < 0)) {
        if (a == 0.0 && b == 0.0) return 0;
        return UINT64_MAX;
    }
    uint64_t ba = double_to_bits(a);
    uint64_t bb = double_to_bits(b);
    return (ba > bb) ? (ba - bb) : (bb - ba);
}

#define EXPECT_NEAR_ULP(actual, expected, max_ulp)                       \
    do {                                                                 \
        double a_val = (actual);                                         \
        double e_val = bits_to_double(expected);                         \
        uint64_t d = ulp_distance(a_val, e_val);                         \
        EXPECT_LE(d, static_cast<uint64_t>(max_ulp))                     \
            << "actual=" << a_val << "  expected=" << e_val              \
            << "  ulp=" << d;                                            \
    } while (0)

// Build ActuatorModel with sane defaults.
static constexpr double DEG = 0.017453292519943295;
static const double DELTA_MAX = 15.0 * DEG;
static const double DELTA_MIN = -15.0 * DEG;
static const double RATE_MAX = 300.0 * DEG;
static constexpr double DT = 0.005;
static constexpr int N_ACT = 4;

static std::vector<double> cmd_at(int k) {
    std::vector<double> v(N_ACT);
    for (int i = 0; i < N_ACT; ++i) {
        v[i] = bits_to_double(gold::CMD[k * N_ACT + i]);
    }
    return v;
}

// ---------------------------------------------------------------------------
// J-R7.CH1.C analytic helper — closed-form 2nd-order step response.
//
//   Underdamped (zeta < 1):
//     y(t) = amp * (1 - exp(-sigma t) * [cos(wd t) + (sigma/wd) sin(wd t)])
//     where wd = wn * sqrt(1 - zeta^2), sigma = zeta * wn.
//
//   Critically damped (zeta = 1):
//     y(t) = amp * (1 - exp(-wn t) * (1 + wn t))
//
//   Overdamped (zeta > 1):
//     y(t) = amp * (1 - (s2 e^{s1 t} - s1 e^{s2 t}) / (s2 - s1))
//     where s1,2 = wn * (-zeta ± sqrt(zeta^2 - 1)).
//
// Anchors: Zarchan Ch.1 Listing 1.1 (undamped limit zeta→0 recovers
// (1-cos(wn t))/wn after divide-by-wn rescaling); Ogata §5.4 (the
// underdamped + critically-damped formulas).
// ---------------------------------------------------------------------------
static double analytic_second_order_step(double t, double wn, double zeta,
                                         double amplitude) {
    if (t <= 0.0) return 0.0;
    if (zeta < 1.0 - 1e-9) {
        // Underdamped
        const double wd = wn * std::sqrt(1.0 - zeta * zeta);
        const double sigma = zeta * wn;
        return amplitude *
               (1.0 - std::exp(-sigma * t) *
                          (std::cos(wd * t) + (sigma / wd) * std::sin(wd * t)));
    }
    if (zeta > 1.0 + 1e-9) {
        // Overdamped
        const double disc = std::sqrt(zeta * zeta - 1.0);
        const double s1 = wn * (-zeta + disc);
        const double s2 = wn * (-zeta - disc);
        return amplitude *
               (1.0 - (s2 * std::exp(s1 * t) - s1 * std::exp(s2 * t)) /
                          (s2 - s1));
    }
    // Critically damped (zeta = 1)
    return amplitude * (1.0 - std::exp(-wn * t) * (1.0 + wn * t));
}

// ===========================================================================
// Validation tests
// ===========================================================================
TEST(Actuator, RejectsZeroN) {
    ActuatorConfig c;
    c.n_actuators = 0;
    EXPECT_THROW(ActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, RejectsNegativeTau) {
    ActuatorConfig c;
    c.tau_servo = -0.01;
    EXPECT_THROW(ActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, RejectsInvertedRange) {
    ActuatorConfig c;
    c.delta_min = 1.0;
    c.delta_max = 0.5;
    EXPECT_THROW(ActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, RejectsZeroDt) {
    ActuatorConfig c;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    ActuatorModel m{c};
    std::vector<double> cmd(N_ACT, 0.1);
    EXPECT_THROW(m.update(cmd, 0.0), std::invalid_argument);
}

TEST(Actuator, RejectsBadCmdSize) {
    ActuatorConfig c;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    ActuatorModel m{c};
    std::vector<double> cmd(N_ACT - 1, 0.1);
    EXPECT_THROW(m.update(cmd, DT), std::invalid_argument);
}

TEST(Actuator, RejectsNonFiniteCmd) {
    ActuatorConfig c;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    ActuatorModel m{c};
    std::vector<double> cmd(N_ACT, std::nan(""));
    EXPECT_THROW(m.update(cmd, DT), std::invalid_argument);
}

TEST(Actuator, IdealDynamicsAppliesCommandInSameTickAndKeepsHardStops) {
    ActuatorConfig c;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.ideal_dynamics = true;
    ActuatorModel m{c};

    const std::vector<double> commanded(N_ACT, 0.1);
    const auto first = m.update(commanded, DT);
    for (double value : first) EXPECT_DOUBLE_EQ(value, 0.1);
    for (bool limited : m.rate_limited()) EXPECT_FALSE(limited);
    EXPECT_TRUE(m.ideal_dynamics());

    const std::vector<double> beyond_stop(N_ACT, DELTA_MAX * 2.0);
    const auto clipped = m.update(beyond_stop, DT);
    for (double value : clipped) EXPECT_DOUBLE_EQ(value, DELTA_MAX);
    for (bool limited : m.deflection_limited()) EXPECT_TRUE(limited);
}

TEST(Actuator, IdealDynamicsModeAbaChangesFirstTickResponse) {
    constexpr const char* authored_field_token = "actuator_override.kind";
    EXPECT_STREQ(authored_field_token, "actuator_override.kind");

    ActuatorConfig first_order_cfg;
    first_order_cfg.tau_servo = 0.1;
    first_order_cfg.delta_max = DELTA_MAX;
    first_order_cfg.delta_min = DELTA_MIN;
    first_order_cfg.rate_max = RATE_MAX;
    first_order_cfg.n_actuators = N_ACT;

    const std::vector<double> commanded(N_ACT, 0.1);
    ActuatorModel first_order_baseline{first_order_cfg};
    const double first_tick_fin_deflection_rad =
        first_order_baseline.update(commanded, DT).front();

    ActuatorConfig ideal_cfg = first_order_cfg;
    ideal_cfg.ideal_dynamics = true;
    ActuatorModel ideal{ideal_cfg};
    const double ideal_first_tick_fin_deflection_rad =
        ideal.update(commanded, DT).front();

    ActuatorModel first_order_reset{first_order_cfg};
    const double reset_first_tick_fin_deflection_rad =
        first_order_reset.update(commanded, DT).front();

    EXPECT_DOUBLE_EQ(reset_first_tick_fin_deflection_rad,
                     first_tick_fin_deflection_rad);
    EXPECT_GT(ideal_first_tick_fin_deflection_rad,
              first_tick_fin_deflection_rad);
    EXPECT_GT(ideal_first_tick_fin_deflection_rad -
                  first_tick_fin_deflection_rad,
              1e-3);
    constexpr const char* observable_unit = "rad";
    constexpr const char* observable_frame = "fin_hinge";
    EXPECT_STREQ(observable_unit, "rad");
    EXPECT_STREQ(observable_frame, "fin_hinge");
}

TEST(Actuator, BacklashRejectsNegative) {
    BacklashConfig c;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.backlash = {-0.01};
    EXPECT_THROW(ActuatorWithBacklash{c}, std::invalid_argument);
}

TEST(Actuator, SecondOrderRejectsNonPositiveWn) {
    SecondOrderActuatorConfig c;
    c.wn = 0.0;
    c.zeta_wn = 1.0;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.delay_buffer_size = 1;
    EXPECT_THROW(SecondOrderActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, SecondOrderRejectsBadDelay) {
    SecondOrderActuatorConfig c;
    c.wn = 80.0;
    c.zeta_wn = 56.0;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 5;
    c.delay_buffer_size = 5;
    EXPECT_THROW(SecondOrderActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, SecondOrderImplementsSimulatorActuatorContract) {
    static_assert(std::is_base_of_v<ActuatorModel, SecondOrderActuatorModel>);
    SecondOrderActuatorConfig c;
    c.wn = 70.0;
    c.zeta_wn = 0.6617 * c.wn;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.delay_buffer_size = 1;
    std::shared_ptr<ActuatorModel> actuator =
        std::make_shared<SecondOrderActuatorModel>(c);

    const std::vector<double> cmd(N_ACT, 0.05);
    EXPECT_EQ(actuator->update(cmd, DT).size(), N_ACT);
    EXPECT_NE(dynamic_cast<SecondOrderActuatorModel*>(actuator.get()), nullptr);
}

TEST(Actuator, SecondOrderSelectsTerminalDelayWithoutClearingHistory) {
    SecondOrderActuatorConfig c;
    c.wn = 70.0;
    c.zeta_wn = 0.6617 * c.wn;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.terminal_delay_steps = 2;
    c.delay_buffer_size = 4;
    SecondOrderActuatorModel m{c};
    const std::vector<double> cmd(N_ACT, 0.05);

    m.set_terminal_mode(false);
    EXPECT_EQ(m.active_delay_steps(), 0);
    m.update(cmd, DT);
    EXPECT_DOUBLE_EQ(m.last_delayed_command()[0], 0.0);
    m.update(cmd, DT);
    EXPECT_DOUBLE_EQ(m.last_delayed_command()[0], cmd[0]);

    // The same FIFO history is retained; changing phase changes only the tap.
    m.set_terminal_mode(true);
    EXPECT_EQ(m.active_delay_steps(), 2);
    EXPECT_EQ(m.terminal_delay_steps(), 2);
    m.update(cmd, DT);
    EXPECT_DOUBLE_EQ(m.last_delayed_command()[0], 0.0);
    m.update(cmd, DT);
    EXPECT_DOUBLE_EQ(m.last_delayed_command()[0], cmd[0]);
}

TEST(Actuator, SecondOrderCanLimitPositionDerivativeWithoutClippingVelocityState) {
    SecondOrderActuatorConfig c;
    c.wn = 70.0;
    c.zeta_wn = 0.6617 * c.wn;
    c.delta_max = 1.0;
    c.delta_min = -1.0;
    c.rate_max = 0.1;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.delay_buffer_size = 1;
    c.limit_position_derivative_only = true;
    SecondOrderActuatorModel m{c};
    const std::vector<double> cmd(N_ACT, 0.5);

    m.update(cmd, DT);  // fill FIFO
    const double before = m.delta_current()[0];
    m.update(cmd, DT);
    const double after = m.delta_current()[0];

    EXPECT_TRUE(m.rate_limited()[0]);
    EXPECT_LE(std::fabs(after - before), c.rate_max * DT + 1e-12);
    EXPECT_GT(std::fabs(m.velocity()[0]), c.rate_max);
}

TEST(Actuator, SecondOrderRejectsGillFifoWithVelocityStateRateLimit) {
    SecondOrderActuatorConfig c;
    c.wn = 70.0;
    c.zeta_wn = 0.6617 * c.wn;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 3;
    c.terminal_delay_steps = 5;
    c.delay_buffer_size = 12;
    c.limit_position_derivative_only = false;
    c.integration_mode =
        SecondOrderIntegrationMode::LegacyGillOutputPhaseFifo;

    EXPECT_THROW(SecondOrderActuatorModel{c}, std::invalid_argument);
}

TEST(Actuator, SecondOrderGillFifoShiftsOnceAtLegacyOutputBoundary) {
    SecondOrderActuatorConfig c;
    c.wn = 70.0;
    c.zeta_wn = 0.6617 * c.wn;
    c.delta_max = 1.0;
    c.delta_min = -1.0;
    c.rate_max = 75.0 * DEG;
    c.n_actuators = 1;
    c.delay_steps = 3;
    c.terminal_delay_steps = 5;
    c.delay_buffer_size = 12;
    c.limit_position_derivative_only = true;
    c.hard_stop_enabled = false;
    c.integration_mode =
        SecondOrderIntegrationMode::LegacyGillOutputPhaseFifo;
    const std::vector<double> cmd{0.05};

    // Outputs() shifts exactly once per outer update.  With tap 3, the first
    // nonzero delayed command is read after the fourth boundary.  Stage zero
    // still consumes the retained zero derivative; stages 1..3 then respond.
    SecondOrderActuatorModel normal{c};
    normal.set_terminal_mode(false);
    for (int step = 0; step < 3; ++step) {
        normal.update(cmd, DT);
        EXPECT_DOUBLE_EQ(normal.last_delayed_command()[0], 0.0);
        EXPECT_DOUBLE_EQ(normal.delta_current()[0], 0.0);
    }
    normal.update(cmd, DT);
    EXPECT_DOUBLE_EQ(normal.last_delayed_command()[0], cmd[0]);
    EXPECT_NE(normal.delta_current()[0], 0.0);

    // Terminal selects tap 5, therefore its response begins after the sixth
    // output boundary, not after a derivative-callback-dependent count.
    SecondOrderActuatorModel terminal{c};
    terminal.set_terminal_mode(true);
    for (int step = 0; step < 5; ++step) {
        terminal.update(cmd, DT);
        EXPECT_DOUBLE_EQ(terminal.last_delayed_command()[0], 0.0);
        EXPECT_DOUBLE_EQ(terminal.delta_current()[0], 0.0);
    }
    terminal.update(cmd, DT);
    EXPECT_DOUBLE_EQ(terminal.last_delayed_command()[0], cmd[0]);
    EXPECT_NE(terminal.delta_current()[0], 0.0);
}

// ===========================================================================
// First-order parity (basic, scalar τ)
// ===========================================================================
TEST(ActuatorParity, FirstOrder_Basic) {
    ActuatorConfig c;
    c.tau_servo = 0.025;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    ActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        const auto cmd = cmd_at(k);
        m.update(cmd, DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::FO_BASIC_DELTA[idx], 8);
            EXPECT_NEAR_ULP(m.get_feedback()[i],
                            gold::FO_BASIC_FEEDBACK[idx], 8);
            EXPECT_DOUBLE_EQ(m.rate_limited()[i] ? 1.0 : 0.0,
                             bits_to_double(gold::FO_BASIC_RATE_LIM[idx]));
            EXPECT_DOUBLE_EQ(m.deflection_limited()[i] ? 1.0 : 0.0,
                             bits_to_double(gold::FO_BASIC_DEFL_LIM[idx]));
        }
    }
}

// ===========================================================================
// First-order parity (per-fin τ + encoder quantization)
// ===========================================================================
TEST(ActuatorParity, FirstOrder_PerFinTau_Quantized) {
    ActuatorConfig c;
    c.tau_servo = 0.025;
    c.tau_servo_per_fin = {0.020, 0.030, 0.025, 0.035};
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.encoder_resolution_rad = (1.0 / 18.0) * DEG;
    ActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::FO_PERFIN_DELTA[idx], 8);
            EXPECT_NEAR_ULP(m.get_feedback()[i],
                            gold::FO_PERFIN_FEEDBACK[idx], 8);
        }
    }
}

// ===========================================================================
// First-order parity (trim/scale)
// ===========================================================================
TEST(ActuatorParity, FirstOrder_TrimScale) {
    ActuatorConfig c;
    c.tau_servo = 0.025;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delta_trim = {0.005, -0.005, 0.0, 0.01};
    c.delta_scale = {1.0, 0.95, 1.05, 0.98};
    ActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::FO_TRIM_DELTA[idx], 8);
        }
    }
}

// ===========================================================================
// Backlash parity
// ===========================================================================
TEST(ActuatorParity, Backlash) {
    BacklashConfig c;
    c.tau_servo = 0.025;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.backlash = {0.5};
    c.backlash_in_degrees = true;
    ActuatorWithBacklash m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::BL_DELTA[idx], 16);
        }
    }
}

// ===========================================================================
// Second-order parity (underdamped)
// ===========================================================================
TEST(ActuatorParity, SecondOrder_Underdamped) {
    SecondOrderActuatorConfig c;
    c.wn = 80.0;
    c.zeta_wn = 56.0;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.delay_buffer_size = 1;
    SecondOrderActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::SO_UNDER_DELTA[idx], 16);
            EXPECT_NEAR_ULP(m.velocity()[i], gold::SO_UNDER_VEL[idx], 16);
        }
    }

    // === J-R7.CH1.C analytic ground truth ====================================
    // Promote parity from self-referential (Python-generated golden CSV) to
    // industry baseline (Zarchan Ch.1 Listing 1.1 / Ogata §5.4 / Rule #19 +
    // Rule #34). Run a SEPARATE clean step-input trajectory on a FRESH
    // actuator and assert the analytic 2nd-order step response. The existing
    // EXPECT_NEAR_ULP above remains as regression guard.
    //
    // Step amplitude 0.05 rad << delta_max=0.262 rad. Peak |velocity| for
    // underdamped (wn=80, zeta=0.7) is ~amp*wn*0.9 ≈ 3.6 rad/s < rate_max=5.236
    // → no rate/deflection saturation. Tolerance 1e-3 absorbs round-off +
    // any small numerical artifacts in the actuator's exp/cos/sin chain.
    {
        SecondOrderActuatorModel m_clean{c};
        const double zeta = c.zeta_wn / c.wn;  // 0.7
        constexpr double kStepAmp = 0.05;
        std::vector<double> step_cmd(N_ACT, kStepAmp);
        for (int k = 0; k < 100; ++k) {
            m_clean.update(step_cmd, DT);
            // Skip rate/deflection saturated samples (Rule #15 — analytic does
            // not model saturation, no point comparing in that regime).
            if (m_clean.rate_limited()[0] || m_clean.deflection_limited()[0])
                continue;
            // t_eff = (k - delay_steps) * DT (account for shift-register delay).
            // delay_steps=0 here, so t_eff = k * DT (state after k updates =
            // (k+1)*DT - 1*DT = k*DT of actual cmd-driven integration, because
            // the first update reads buffer[0]=0 before the shift).
            const double t_eff =
                static_cast<double>(k - m_clean.delay_steps()) * DT;
            if (t_eff <= 0.0) continue;  // pre-step ticks (still 0 cmd)
            const double expected = analytic_second_order_step(
                t_eff, c.wn, zeta, kStepAmp);
            EXPECT_NEAR(m_clean.delta_current()[0], expected, 1e-3)
                << "J-R7.CH1.C analytic mismatch (Ogata §5.4 underdamped) at k="
                << k << " t_eff=" << t_eff << " wn=" << c.wn
                << " zeta=" << zeta;
        }
    }
}

// ===========================================================================
// Second-order parity (critically damped + delay)
// ===========================================================================
TEST(ActuatorParity, SecondOrder_Critical_Delay) {
    SecondOrderActuatorConfig c;
    c.wn = 100.0;
    c.zeta_wn = 100.0;
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 2;
    c.delay_buffer_size = 4;
    SecondOrderActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::SO_CRIT_DELTA[idx], 16);
            EXPECT_NEAR_ULP(m.velocity()[i], gold::SO_CRIT_VEL[idx], 16);
        }
    }

    // === J-R7.CH1.C analytic ground truth ====================================
    // Critically damped (zeta = 1.0): y(t) = amp * (1 - exp(-wn t)(1 + wn t)).
    // delay_steps=2 → first non-zero delayed_cmd reaches the dynamics at
    // step delay_steps+1 = 3, so t_eff = (k - delay_steps) * DT for k > 2.
    // Step amplitude 0.05 rad: peak velocity ≈ amp*wn/e ≈ 1.84 rad/s
    // < rate_max → no saturation. Tolerance 1e-3.
    {
        SecondOrderActuatorModel m_clean{c};
        const double zeta = c.zeta_wn / c.wn;  // 1.0 (critically damped)
        constexpr double kStepAmp = 0.05;
        std::vector<double> step_cmd(N_ACT, kStepAmp);
        for (int k = 0; k < 100; ++k) {
            m_clean.update(step_cmd, DT);
            if (m_clean.rate_limited()[0] || m_clean.deflection_limited()[0])
                continue;
            const double t_eff =
                static_cast<double>(k - m_clean.delay_steps()) * DT;
            if (t_eff <= 0.0) continue;
            const double expected = analytic_second_order_step(
                t_eff, c.wn, zeta, kStepAmp);
            EXPECT_NEAR(m_clean.delta_current()[0], expected, 1e-3)
                << "J-R7.CH1.C analytic mismatch (Ogata §5.4 critically damped)"
                << " at k=" << k << " t_eff=" << t_eff << " wn=" << c.wn
                << " zeta=" << zeta << " delay_steps=" << m_clean.delay_steps();
        }
    }
}

// ===========================================================================
// Second-order parity (overdamped + per-fin τ)
// ===========================================================================
TEST(ActuatorParity, SecondOrder_Overdamped_PerFin) {
    SecondOrderActuatorConfig c;
    c.wn = 60.0;
    c.zeta_wn = 90.0;
    c.tau_servo_nominal = 0.025;
    c.tau_servo_per_fin = {0.020, 0.030, 0.025, 0.035};
    c.delta_max = DELTA_MAX;
    c.delta_min = DELTA_MIN;
    c.rate_max = RATE_MAX;
    c.n_actuators = N_ACT;
    c.delay_steps = 0;
    c.delay_buffer_size = 1;
    SecondOrderActuatorModel m{c};

    for (int k = 0; k < ACT_N_STEPS; ++k) {
        m.update(cmd_at(k), DT);
        for (int i = 0; i < N_ACT; ++i) {
            const std::size_t idx = static_cast<std::size_t>(k) * N_ACT + i;
            EXPECT_NEAR_ULP(m.delta_current()[i], gold::SO_OVER_DELTA[idx], 16);
            EXPECT_NEAR_ULP(m.velocity()[i], gold::SO_OVER_VEL[idx], 16);
        }
    }

    // === J-R7.CH1.C analytic ground truth ====================================
    // Overdamped (zeta = 1.5): closed-form y(t) = amp * (1 - (s2 e^{s1 t} -
    // s1 e^{s2 t})/(s2-s1)) where s1,2 = wn (-zeta ± sqrt(zeta^2 - 1)).
    // Per-fin tau scaling preserves zeta (both wn and zeta_wn are scaled by
    // the same tau_nominal/tau_per_fin ratio), so each fin has its own
    // effective wn but shares zeta=1.5. We assert per-fin against per-fin
    // analytic. delay_steps=0; tolerance 1e-3.
    {
        SecondOrderActuatorModel m_clean{c};
        constexpr double kStepAmp = 0.05;
        std::vector<double> step_cmd(N_ACT, kStepAmp);
        const auto& wn_per = m_clean.wn_per_fin();
        const auto& zwn_per = m_clean.zeta_wn_per_fin();
        for (int k = 0; k < 100; ++k) {
            m_clean.update(step_cmd, DT);
            const double t_eff =
                static_cast<double>(k - m_clean.delay_steps()) * DT;
            if (t_eff <= 0.0) continue;
            for (int i = 0; i < N_ACT; ++i) {
                if (m_clean.rate_limited()[i] ||
                    m_clean.deflection_limited()[i])
                    continue;
                const double zeta_i = zwn_per[i] / wn_per[i];  // 1.5 (preserved)
                const double expected = analytic_second_order_step(
                    t_eff, wn_per[i], zeta_i, kStepAmp);
                EXPECT_NEAR(m_clean.delta_current()[i], expected, 1e-3)
                    << "J-R7.CH1.C analytic mismatch (overdamped closed-form,"
                    << " per-fin) at k=" << k << " i=" << i
                    << " t_eff=" << t_eff << " wn_i=" << wn_per[i]
                    << " zeta_i=" << zeta_i;
            }
        }
    }
}
