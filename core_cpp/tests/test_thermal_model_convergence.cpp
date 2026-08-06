/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_thermal_model_convergence.cpp — Rule #34 dt-halving convergence
// fixture for `ThermalModel::step()` (Forward Euler integrator).
//
// CATEGORY: design_only (test infrastructure — never linked into flight
// firmware; the system-under-test `core_cpp/src/dynamics/thermal_model.cpp`
// is `flight_optional` per its own CATEGORY marker).
//
// @req SR-ENV-001 (operating range), SR-ENV-002 (thermal margin),
//      SR-ENV-003 (component-level thermal model)
//
// Founded 2026-06-02 (J-R7.CH1.A.1 — Wave 2 of ZARCHAN_CH1_CLOSURE_PLAN.md;
// closes `MOCK_DEBT::approximation-thermal-convergence-test-missing` opened
// by J-R7.CH1.B in Wave 1). Mirrors `test_design_ballistic_convergence.cpp`
// recipe (Zarchan Ch.1 page 5 «halve h and compare»).
//
// Why this exists (Rule #34): `APPROXIMATION_REGISTRY.yaml::thermal_preview`
// declares `integrator: Forward Euler (O(h))` with `declared_error_budget_pct:
// 15` for the Page-18 soak preview. A budget without a machine-checked gate
// is a honesty statement, not a contract. This fixture is the contract —
// it proves that at the production sim_dt of 0.01 s the Forward Euler stays
// well inside its declared budget on a representative high-Mach soak
// scenario, and that refining dt monotonically shrinks the error vs a
// converged dt=0.001 s reference (Wave-1 contract #7 of
// `tools/check_approximation_contract.py` now treats this entry as green).
//
// IEEE 754 audit (Rule #12):
//   - All adversarial dt inputs (subnormal positive, denorm_min, negative)
//     are tested for state-finiteness post-step; no NaN/Inf may leak into
//     `state().component_temps_K`.
//   - Integration accumulator uses `n_steps = round(t_final / dt)` to avoid
//     `while (t < t_final)` floating-point drift across dt refinements.
//   - All comparisons of computed temperatures use `EXPECT_LT`/`EXPECT_GT`
//     against named bounds, not bit-identity.
//
// Pairing: `test_thermal_model.cpp` (functional / behaviour tests —
// Sutton-Graves match, envelope checks, construction guards) +
// this file (numerical convergence: dt→0 self-consistency + Rule #12
// adversarial dt) + `APPROXIMATION_REGISTRY.yaml` (entry: thermal_preview).

#include "jihad/common/types.hpp"
#include "jihad/dynamics/thermal_model.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

#include <array>
#include <cmath>
#include <cstddef>
#include <limits>
#include <stdexcept>

using jihad::Scalar;
using jihad::dynamics::ThermalComponentSpec;
using jihad::dynamics::ThermalConfig;
using jihad::dynamics::ThermalModel;

namespace {

// ─────────────────────────────────────────────────────────────────────────────
// Soak-test fixture: 0.5 kg aluminum-class nose component absorbing 20% of
// the Sutton-Graves stagnation flux at Mach ~4.4. The component heats from
// 288 K toward T_eq ≈ 1700 K over ~5 minutes; the 60-s integration window
// captures the transient before equilibrium where the T^4 radiation term
// injects measurable curvature into dT/dt — exactly the regime where
// Forward-Euler accuracy depends on dt (linear-only ODEs are integrated
// exactly by Forward Euler regardless of dt, so they would not exercise the
// convergence pattern).
// ─────────────────────────────────────────────────────────────────────────────
ThermalComponentSpec make_soak_nose()
{
    ThermalComponentSpec c;
    c.name = "soak_nose";
    c.mass_kg = 0.50;                  // 500 g composite/aluminum
    c.specific_heat_J_kgK = 900.0;     // typical aluminum
    c.emissivity = 0.85;               // grey body
    c.absorptivity_solar = 0.30;
    c.exposed_area_m2 = 0.01;          // 100 cm^2
    c.t_min_K = 218.15;                // -55 C
    c.t_max_K = 2500.0;                // composite/ablator class
    c.aero_heat_fraction = 0.20;       // 20% of stagnation flux
    return c;
}

ThermalModel make_soak_model()
{
    ThermalConfig cfg;
    cfg.nose_radius_m = 0.05;
    cfg.solar_flux_W_m2 = 1361.0;
    cfg.sink_temperature_K = 288.15;
    ThermalModel m({make_soak_nose()}, cfg);
    Eigen::VectorXd T0(1);
    T0 << 288.15;
    m.initialize(T0);
    return m;
}

ThermalModel::StepInputs make_soak_inputs()
{
    ThermalModel::StepInputs in;
    in.airspeed_m_s = 1500.0;          // Mach ~4.4 at altitude
    in.density_kg_m3 = 0.5;            // ~5 km altitude
    in.solar_zenith_rad = M_PI / 2.0;  // sun at horizon → ~zero solar gain
    return in;
}

// Integer-step driver: avoids `while (t < t_final)` floating-point drift
// that would inject a different step count across dt refinements. With
// `n_steps = round(t_final / dt)`, each dt integrates the same nominal
// duration and the only convergence signal is the integrator order itself.
Scalar integrate_to(ThermalModel& m,
                    const ThermalModel::StepInputs& in,
                    Scalar t_final,
                    Scalar dt)
{
    const int n_steps = static_cast<int>(std::round(t_final / dt));
    for (int k = 0; k < n_steps; ++k) {
        m.step(in, dt);
    }
    return m.state().component_temps_K(0);
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────────────
// Soak temperature converges to a stable limit under dt-halving.
//
// Zarchan Ch.1 page 5 «halve h and compare», formalised as CI gate for the
// `APPROXIMATION_REGISTRY.yaml::thermal_preview` entry. Refines dt by 2× four
// times then compares each refinement against a 100× finer dt=0.001 s
// Richardson-style reference. The relative-error sequence must shrink (with
// a small slack matching the ballistic fixture's `kSampleSlack = 5e-4` —
// see `test_design_ballistic_convergence.cpp:97`), and even the coarsest
// dt=0.1 s must stay inside 2% of the converged reference (well below the
// 15% budget declared in the registry).
// ─────────────────────────────────────────────────────────────────────────────
TEST(ThermalConvergence, SoakTemperatureApproachesConvergedLimitUnderHalving)
{
    constexpr Scalar t_final = 60.0;
    const auto in = make_soak_inputs();

    constexpr std::array<Scalar, 5> dts = {0.1, 0.05, 0.025, 0.0125, 0.001};
    std::array<Scalar, 5> final_temps{};

    for (std::size_t i = 0; i < dts.size(); ++i) {
        auto m = make_soak_model();
        final_temps[i] = integrate_to(m, in, t_final, dts[i]);
    }

    const Scalar ref = final_temps.back();  // dt=0.001 = converged reference

    // Fixture sanity: the soak must actually heat the component into the
    // nonlinear-radiation regime (well above sink, well below equilibrium).
    // If this fails, the fixture has drifted and the convergence signal
    // below is meaningless.
    EXPECT_GT(ref, 320.0) << "fixture did not heat enough — ref=" << ref;
    EXPECT_LT(ref, 2400.0)
        << "fixture reached equilibrium — transient gone — ref=" << ref;

    // Relative error vs reference must shrink monotonically as dt halves.
    // Slack matches the ballistic-convergence fixture (5e-4 relative) for
    // any sub-step sampling artefacts; the integration error itself is
    // bounded by these inequalities.
    constexpr Scalar kSampleSlack = 5e-4;
    Scalar prev_err = std::abs(final_temps[0] - ref) / ref;
    for (std::size_t i = 1; i + 1 < dts.size(); ++i) {
        const Scalar err = std::abs(final_temps[i] - ref) / ref;
        EXPECT_LT(err, prev_err + kSampleSlack)
            << "dt=" << dts[i] << " did not converge (err=" << err
            << " >= prev=" << prev_err << ")";
        prev_err = err;
    }

    // Operator-facing budget (Rule #34 contract): even the coarsest dt
    // (0.1 s — 10× the production sim_dt of 0.01 s) stays within 2% of the
    // converged reference. Declared registry budget is 15%; this fixture
    // proves the live integrator is ~7× tighter than declared.
    const Scalar coarse_err = std::abs(final_temps[0] - ref) / ref;
    EXPECT_LT(coarse_err, 0.02)
        << "coarsest dt (0.1 s) drift vs converged = " << coarse_err;
}

// ─────────────────────────────────────────────────────────────────────────────
// `ThermalModel::stiffness_ratio(dt)` diagnostic correctly identifies when
// the explicit Forward-Euler step threatens stability.
//
// The header (`thermal_model.hpp:175-178`) declares that values < 4 indicate
// the explicit Euler step may be unstable; values ≫ 4 are comfortable.
// This test pins that contract: a coupled fixture with strong conductance
// produces a known time constant tau = C / K_sum, and the diagnostic must
// return tau/dt across the regime. The "trip" is the diagnostic returning a
// value < 4 (and approaching zero as dt grows) — not the integrator actually
// diverging (Forward-Euler instability blows state to ±inf instead of giving
// a wrong-but-finite answer, which would be caught by Rule #12 isfinite
// checks elsewhere). The diagnostic is the early-warning that lets a caller
// halve dt before instability.
// ─────────────────────────────────────────────────────────────────────────────
TEST(ThermalConvergence, StiffnessRatioDiagnosticTripsBeforeNumericalInstability)
{
    // Build a stiff coupled fixture: two components with strong conductance.
    // Time constant tau = C / K_sum (per-component); ratio = tau / dt.
    auto a = make_soak_nose();
    auto b = make_soak_nose();
    ThermalModel coupled({a, b});
    constexpr Scalar K = 100.0;  // W/K — strong coupling
    coupled.add_conductance(0, 1, K);
    Eigen::VectorXd T0(2);
    T0 << 288.15, 288.15;
    coupled.initialize(T0);

    const Scalar tau_expected = (a.mass_kg * a.specific_heat_J_kgK) / K;

    // dt ≪ tau ⇒ ratio ≫ 1 (Forward Euler comfortable).
    EXPECT_GT(coupled.stiffness_ratio(tau_expected / 100.0), 90.0);

    // dt ≈ tau ⇒ ratio ≈ 1 (instability boundary; diagnostic clearly trips
    // below the header's 4-cell threshold).
    EXPECT_NEAR(coupled.stiffness_ratio(tau_expected), 1.0, 0.1);
    EXPECT_LT(coupled.stiffness_ratio(tau_expected), 4.0)
        << "diagnostic must read < 4 at dt = tau (header trip threshold)";

    // dt ≫ tau ⇒ ratio < 1 (deeply unsafe — diagnostic fully tripped).
    EXPECT_LT(coupled.stiffness_ratio(tau_expected * 10.0), 0.2);

    // Uncoupled (no conductance) ⇒ no stiffness ⇒ +inf (Forward Euler is
    // always stable for purely diagonal systems with this fixture's
    // radiative-only damping, so the diagnostic correctly signals "no
    // stiffness alarm warranted").
    ThermalModel uncoupled({a, b});
    uncoupled.initialize(T0);
    EXPECT_TRUE(std::isinf(uncoupled.stiffness_ratio(0.01)));

    // Adversarial dt ≤ 0: header contract returns +inf (no instability when
    // not stepping). This guards Rule #12 (NaN-poisoning by zero/negative
    // divisor at the diagnostic boundary).
    EXPECT_TRUE(std::isinf(coupled.stiffness_ratio(0.0)));
    EXPECT_TRUE(std::isinf(coupled.stiffness_ratio(-1.0)));
}

// ─────────────────────────────────────────────────────────────────────────────
// Adversarial dt input (subnormal positive, denorm_min, negative) does NOT
// corrupt state with NaN/Inf (Rule #12 essential adversarial test #1).
//
// Behaviour the test pins (verified against `thermal_model.cpp:162-180`):
//   * Subnormal positive dt (1e-300, denorm_min) → model accepts (dt > 0 ∧
//     dt ≠ 0) but the update term `dt * dT_dt` rounds to zero at double
//     precision when dt is denormal and dT_dt is finite, so T += 0 leaves
//     state unchanged. No NaN/Inf may leak; state remains finite.
//   * Negative dt → `JIHAD_THROW_OR_TRAP(std::invalid_argument)` on the host
//     (rejection at the entry guard, line 175). The test pins this contract.
//   * After the adversarial sequence, a nominal dt must still produce a
//     valid update — i.e. the adversarial inputs do not leave the model in a
//     poisoned internal state that breaks subsequent legitimate stepping.
// ─────────────────────────────────────────────────────────────────────────────
TEST(ThermalConvergence, AdversarialDtSubnormalRejected)
{
    auto m = make_soak_model();
    const auto in = make_soak_inputs();

    // Subnormal positive dt: accepted (dt > 0), update rounds to ~0.
    // State must remain finite (no NaN/Inf from denormal arithmetic).
    EXPECT_NO_THROW(m.step(in, 1e-300));
    EXPECT_TRUE(std::isfinite(m.state().component_temps_K(0)));
    EXPECT_FALSE(std::isnan(m.state().component_temps_K(0)));

    // True smallest positive denormal — same finiteness contract.
    EXPECT_NO_THROW(
        m.step(in, std::numeric_limits<Scalar>::denorm_min()));
    EXPECT_TRUE(std::isfinite(m.state().component_temps_K(0)));

    // Negative dt is rejected at the entry guard (Rule #13 fail-loud,
    // Rule #32 envelope). The throw is a host-side concession of
    // `JIHAD_THROW_OR_TRAP`; in ARM/freestanding STRICT it would
    // `__builtin_trap` and the watchdog would safe-state the vehicle.
    EXPECT_THROW(m.step(in, -0.01), std::invalid_argument);

    // After the adversarial sequence, the model must still produce a
    // valid update for a nominal dt — adversarial inputs do not leave a
    // residual poison in cached state (the denormal updates produced zero
    // change; the negative-dt throw never reached the integrate line).
    EXPECT_NO_THROW(m.step(in, 0.01));
    EXPECT_TRUE(std::isfinite(m.state().component_temps_K(0)));
    EXPECT_GT(m.state().component_temps_K(0), 288.0)
        << "one nominal step must have produced measurable heating";
}
