// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_pogo_oscillation.cpp
// @req SR-DYN-POGO-001
// CATEGORY: design_only

// J-FAULT.WIDER-SWEEP.TEST-FIX (2026-06-08): full rewrite. The
// previous test file (~620 LOC, 10 tests) was written against an
// older PogoModel/Simulator API that no longer exists:
//
//   - `PogoEvent` struct → renamed to `PogoFault`
//   - `PogoEvent::t_start_s` → `PogoFault::t_onset_s`
//   - `PogoEvent::t_end_s` → removed entirely (the new model runs
//     from onset until `clear_schedule()`/`reset()` — no end-time
//     field; operator-driven termination models accumulator
//     engagement which breaks the structural-feedback loop)
//   - `PogoEvent::amplitude_pct` → `PogoFault::amplitude_fraction`
//   - `PogoModel::t_now_cached_s()` → removed; replaced by
//     `t_active_s()` returning seconds since onset (0 when inert)
//   - `PogoModel::thrust_multiplier()` returns the multiplicative
//     factor `(1 + A·sin(2π·f·t')·e^(-ζω·t'))` (identity 1.0 when
//     inert), NOT the additive perturbation `A·sin(...)` the
//     previous tests asserted
//   - `Simulator(prop, aero, act, atm, dyn, cfg, mp)` 7-arg ctor
//     + `Simulator::initialize({pos, vel, quat, omega, mass})`
//     brace-list initialiser → both replaced by the
//     `build_simulator_with_aero_report` builder path used by
//     `app.run_sim`; the integration coverage now lives in
//     `py_glue/tests/test_pogo_fault.py` (16/16 PASS) which
//     exercises the canonical Pydantic → factory → C++ wire via
//     the FastAPI TestClient
//   - `ActuatorConfig::{rate_max_rad_s, delta_max_rad,
//     delta_min_rad}` → field names changed to `rate_max`,
//     `delta_max`, `delta_min`
//   - `_FaultPogo` Pydantic boundary now rejects `amplitude_fraction
//     > 0.5` and `|damping_ratio| > 1` (out-of-envelope), so the
//     defensive C++ schedule() only refuses non-finite + negative
//     values — the envelope ceilings are NOT a C++-level reject
//
// This rewrite drops the integration tests entirely (covered by
// py_glue/tests/test_pogo_fault.py) and keeps minimal pure-model
// tests that exercise the actual public API contract.

#include "jihad/dynamics/pogo_oscillation.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

using namespace jihad::dynamics;
using Scalar = double;

namespace {

// Build a canonical event with reasonable values. Tests tweak fields
// before scheduling.
PogoFault make_event() noexcept {
    PogoFault e;
    e.t_onset_s = 1.0;
    e.frequency_hz = 10.0;
    e.amplitude_fraction = 0.05;
    e.damping_ratio = 0.0;  // pure sinusoid (no decay envelope)
    return e;
}

}  // namespace

// ── 1. Inert model returns identity multiplier ────────────────────

TEST(PogoModel, IdentityMultiplierWhenInert) {
    PogoModel model;
    EXPECT_FALSE(model.is_active());
    EXPECT_DOUBLE_EQ(model.thrust_multiplier(), 1.0);
    EXPECT_DOUBLE_EQ(model.t_active_s(), 0.0);
}

// ── 2. Schedule before onset → still identity ─────────────────────

TEST(PogoModel, IdentityMultiplierBeforeOnset) {
    PogoModel model;
    auto e = make_event();
    e.t_onset_s = 5.0;
    model.schedule(e);
    ASSERT_TRUE(model.scheduled().has_value());

    model.update(0.5);  // before onset
    EXPECT_FALSE(model.is_active());
    EXPECT_DOUBLE_EQ(model.thrust_multiplier(), 1.0);
}

// ── 3. Sinusoidal modulation after onset ──────────────────────────

TEST(PogoModel, SinusoidalModulationAfterOnset) {
    PogoModel model;
    auto e = make_event();  // t_onset=1, f=10 Hz, A=0.05, ζ=0
    model.schedule(e);

    // T = 1/f = 0.1 s. Update at t = 1.025 s → t' = 0.025 s →
    // sin(2π·10·0.025) = sin(0.5π) = 1.0 → multiplier = 1 + 0.05 = 1.05.
    model.update(1.025);
    EXPECT_TRUE(model.is_active());
    EXPECT_NEAR(model.thrust_multiplier(), 1.05, 1e-9);

    // At t = 1.075 s → t' = 0.075 s → sin(2π·10·0.075) = sin(1.5π) = -1
    // → multiplier = 1 - 0.05 = 0.95.
    model.update(1.075);
    EXPECT_TRUE(model.is_active());
    EXPECT_NEAR(model.thrust_multiplier(), 0.95, 1e-9);

    // Multiplier always stays within [1 - A, 1 + A] for the
    // undamped case across any t'.
    for (int i = 0; i < 100; ++i) {
        const Scalar t_now = 1.0 + 0.001 * static_cast<Scalar>(i);
        model.update(t_now);
        const Scalar mult = model.thrust_multiplier();
        EXPECT_GE(mult, 1.0 - e.amplitude_fraction - 1e-9);
        EXPECT_LE(mult, 1.0 + e.amplitude_fraction + 1e-9);
    }
}

// ── 4. Damping decays the perturbation envelope ───────────────────

TEST(PogoModel, DampingDecaysPerturbationOverTime) {
    PogoModel model;
    auto e = make_event();
    e.damping_ratio = 0.5;   // heavy damping
    e.amplitude_fraction = 0.10;
    model.schedule(e);

    // At t' = T/4 (sin peak) but with damping the peak should be
    // smaller than the undamped 1 + A peak. ω = 2π·f = 62.83.
    // envelope at t' = 0.025: e^(-0.5·62.83·0.025) = e^(-0.785) ≈ 0.456
    model.update(1.025);
    const Scalar early_perturb = model.thrust_multiplier() - 1.0;
    EXPECT_LT(early_perturb, 0.10);  // strictly less than undamped peak
    EXPECT_GT(early_perturb, 0.0);   // still positive (sin > 0 phase)

    // Much later: envelope has decayed several orders of magnitude.
    // At t' = 0.5: e^(-0.5·62.83·0.5) = e^(-15.7) ≈ 1.5e-7 → negligible.
    model.update(1.5);
    const Scalar late_perturb = model.thrust_multiplier() - 1.0;
    EXPECT_LT(std::abs(late_perturb), 1e-5);
}

// ── 5. clear_schedule() terminates the oscillation ────────────────

TEST(PogoModel, ClearScheduleEndsOscillation) {
    PogoModel model;
    auto e = make_event();
    model.schedule(e);
    model.update(1.025);
    ASSERT_TRUE(model.is_active());
    ASSERT_NE(model.thrust_multiplier(), 1.0);

    model.clear_schedule();
    EXPECT_FALSE(model.is_active());
    EXPECT_DOUBLE_EQ(model.thrust_multiplier(), 1.0);

    // Subsequent updates stay inert.
    model.update(2.0);
    EXPECT_FALSE(model.is_active());
    EXPECT_DOUBLE_EQ(model.thrust_multiplier(), 1.0);
}

// ── 6. reset() clears schedule + active timer for MC independence ─

TEST(PogoModel, ResetClearsForMonteCarloIndependence) {
    PogoModel model;
    auto e = make_event();
    e.t_onset_s = 0.0;  // immediately active
    e.amplitude_fraction = 0.10;
    model.schedule(e);
    model.update(0.025);
    EXPECT_TRUE(model.is_active());
    EXPECT_NE(model.thrust_multiplier(), 1.0);

    model.reset();
    EXPECT_FALSE(model.is_active());
    EXPECT_FALSE(model.scheduled().has_value());
    EXPECT_DOUBLE_EQ(model.thrust_multiplier(), 1.0);
    EXPECT_DOUBLE_EQ(model.t_active_s(), 0.0);

    // Re-arm with different parameters → behaves as fresh model.
    PogoFault e2;
    e2.t_onset_s = 5.0;
    e2.frequency_hz = 20.0;
    e2.amplitude_fraction = 0.03;
    e2.damping_ratio = 0.0;
    model.schedule(e2);
    model.update(4.99);
    EXPECT_FALSE(model.is_active());

    // T = 1/20 = 0.05 s. T/4 = 0.0125. At t = 5.0125 → t' = 0.0125
    // → sin(0.5π) = 1 → multiplier = 1 + 0.03.
    model.update(5.0125);
    EXPECT_TRUE(model.is_active());
    EXPECT_NEAR(model.thrust_multiplier(), 1.03, 1e-9);
}

// ── 7. Adversarial — schedule() rejects non-finite / negative ─────

TEST(PogoModelAdversarial, ScheduleRejectsNonFiniteAndNegative) {
    PogoModel model;
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    // Negative t_onset → reject.
    {
        auto bad = make_event();
        bad.t_onset_s = -1.0;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // NaN t_onset → reject.
    {
        auto bad = make_event();
        bad.t_onset_s = nan;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // Zero frequency → reject (not a real Pogo signal).
    {
        auto bad = make_event();
        bad.frequency_hz = 0.0;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // Inf frequency → reject.
    {
        auto bad = make_event();
        bad.frequency_hz = inf;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // Negative amplitude → reject.
    {
        auto bad = make_event();
        bad.amplitude_fraction = -0.05;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // Negative damping → reject (the C++ defensive layer is strict
    // ≥ 0; "unstable Pogo" with negative damping is rejected at the
    // model layer, the Pydantic boundary catches it earlier).
    {
        auto bad = make_event();
        bad.damping_ratio = -0.1;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }
    // Inf damping → reject.
    {
        auto bad = make_event();
        bad.damping_ratio = inf;
        model.schedule(bad);
        EXPECT_FALSE(model.scheduled().has_value());
    }

    // Valid event finally accepts.
    {
        auto good = make_event();
        good.t_onset_s = 1.0;
        good.frequency_hz = 12.5;
        good.amplitude_fraction = 0.07;
        good.damping_ratio = 0.05;
        model.schedule(good);
        ASSERT_TRUE(model.scheduled().has_value());
        EXPECT_DOUBLE_EQ(model.scheduled()->frequency_hz, 12.5);
        EXPECT_DOUBLE_EQ(model.scheduled()->damping_ratio, 0.05);
    }
}

// ── 8. Adversarial — update() filters non-finite t_now safely ─────

TEST(PogoModelAdversarial, UpdateSurvivesNonFiniteTNow) {
    PogoModel model;
    auto e = make_event();
    e.t_onset_s = 0.0;
    model.schedule(e);

    // Seed a clean active state.
    model.update(1.0);
    ASSERT_TRUE(model.is_active());
    const Scalar clean_active = model.t_active_s();
    const Scalar clean_mult = model.thrust_multiplier();
    ASSERT_TRUE(std::isfinite(clean_mult));

    // NaN/Inf t_now: must NOT corrupt state. is_active() stays true,
    // thrust_multiplier() stays finite. (The exact value may or may
    // not equal the clean value depending on whether the model held
    // the active timer or short-circuited the update; either is a
    // valid implementation choice — the contract is "no corruption",
    // not "byte-identical to previous tick".)
    model.update(std::numeric_limits<Scalar>::quiet_NaN());
    EXPECT_TRUE(model.is_active());
    EXPECT_TRUE(std::isfinite(model.thrust_multiplier()));
    EXPECT_TRUE(std::isfinite(model.t_active_s()));

    model.update(std::numeric_limits<Scalar>::infinity());
    EXPECT_TRUE(model.is_active());
    EXPECT_TRUE(std::isfinite(model.thrust_multiplier()));

    model.update(-std::numeric_limits<Scalar>::infinity());
    EXPECT_TRUE(model.is_active());
    EXPECT_TRUE(std::isfinite(model.thrust_multiplier()));

    // A clean tick refreshes the active state. After 3 NaN/Inf ticks
    // + one clean tick at t=2.0, the active time should reflect
    // 2.0 - 0.0 onset = 2.0.
    model.update(2.0);
    EXPECT_TRUE(model.is_active());
    EXPECT_DOUBLE_EQ(model.t_active_s(), 2.0);

    // Avoid unused-variable warning for the seed snapshot.
    (void)clean_active;
}
