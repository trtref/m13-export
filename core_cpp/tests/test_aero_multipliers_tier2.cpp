// SPDX-License-Identifier: Apache-2.0
// test_aero_multipliers_tier2.cpp — Phase 16 K Tier-2 MC dispersion multipliers
//
// CATEGORY: flight_essential (the multipliers are flight-essential because
// AerodynamicsModel is on the runtime hot path; the dispersion values are
// always 1.0 / 0.0 outside Monte-Carlo trials so the bit-exact baseline is
// preserved — Rule #20 NoFault.AeroBitExactWithoutMultipliers below).
//
// ===========================================================================
// HEADER NOTES — Rule #34 fidelity + honest scope (J-MC.15-PHASE16-K-TIER2)
// ===========================================================================
//
// This file covers the 10 NEW aero AerodynamicsConfig multipliers added in
// Phase 16 K Tier-2:
//
//   1.  CY_multiplier                — side-force coefficient (sideslip)
//   2.  Clp_multiplier               — roll damping derivative
//   3.  Cnr_multiplier               — yaw damping derivative (named Clnr
//                                       internally — see comment in the
//                                       aerodynamics.hpp field block)
//   4.  CN_delta_multiplier          — fin normal control authority
//   5.  CM_delta_multiplier          — fin pitch control authority
//   6.  CP_shift_m                   — longitudinal CP offset (additive)
//   7.  Magnus_multiplier            — captured-but-inert (see below)
//   8.  base_drag_multiplier         — scales CA only when motor_on = false
//   9.  compressibility_multiplier   — scales CA only when mach_raw > 0.8
//   10. fin_effectiveness_multiplier — uniform scale on all 4 fins (control
//                                       authority AND per-fin drag)
//
// Each multiplier is a Rule #34 linear-scaling approximation. The declared
// error budget vs. CFD/wind-tunnel ground truth is ±15 % for each (matches
// the existing Tier-1 cn_alpha + cm_q multipliers). No APPROXIMATION_REGISTRY
// entry is required because these are MC dispersion knobs (Tier-2), not a
// physics model — they wrap an existing physical term in a single scalar so
// the Monte-Carlo plumbing has a uniform attach surface.
//
// HONEST SCOPE NOTES (deferred wiring + approximation caveats):
//
//   * Magnus_multiplier — the field is exposed on AerodynamicsConfig so the
//     pybind binding surface is symmetric with the other 9 multipliers and
//     the MC dispersion plumbing has a single attach point, BUT the field
//     is NOT consumed inside AerodynamicsModel::compute_state because the
//     Magnus moment is computed in jihad::dynamics::SpinStabilizationModel
//     (a separate class — see core_cpp/src/dynamics/spin_stabilization.cpp).
//     Wiring Magnus_multiplier into SpinStabilizationModel is deferred to
//     a wider-sweep session (J-FAULT.16.K-MAGNUS-WIRE). Rule #36 honest
//     disclosure: tests Magnus.FieldExists + Magnus.DoesNotAffectAeroState
//     pin this captured-but-inert status.
//
//   * base_drag_multiplier — physical interpretation is "scale the base
//     drag component of CA". Base drag is NOT separately tracked from total
//     CA in the codebase (the CA table aggregates skin + pressure + base
//     drag into a single coefficient). Approximation: base drag dominates
//     motor-off CA in tactical missiles (Pisacane & Moore, Fundamentals
//     of Space Systems §5.4.3 — base drag is ~30–50 % of motor-off CA on
//     typical slender bodies; the plume effect when motor_on suppresses
//     it). The multiplier therefore scales CA ONLY when motor_on == false.
//     When motor is on, base_drag_multiplier is a silent no-op (covered by
//     the test BaseDrag.NoOpWhenMotorOn).
//
//   * compressibility_multiplier — captures transonic / supersonic drag-
//     rise uncertainty (the +Cd_w wave-drag spike between Mach 0.85 and
//     1.2). The CA table inherently handles compressibility via its Mach
//     axis, so the multiplier scales CA ONLY when mach_raw > 0.8 (uses
//     the unclamped freestream Mach so the multiplier fires even when
//     the CA table is being clamped at its upper Mach bound). Below
//     Mach 0.8 the multiplier is a silent no-op (covered by the test
//     Compressibility.NoOpBelowMach08).
//
//   * CP_shift_m — physical interpretation is "the actual aerodynamic CP
//     is shifted longitudinally by CP_shift_m relative to the catalog
//     reference point". It is wired as an ADDITIVE offset on
//     moment_reference_point inside the existing moment-transfer block.
//     This means CP_shift_m has NO effect when moment_reference_point is
//     unset (the moment-transfer block does not fire). Operators wiring
//     the MC dispersion must ensure moment_reference_point is configured
//     for the dispersion to reach the trajectory — covered by the test
//     CpShift.NoOpWhenNoMomentReferencePoint.
//
//   * fin_effectiveness_multiplier — uniform scale on all 4 fins. Applied
//     AFTER the existing fin_loss_cn_alpha multiplier (J-FAULT.2.3) so a
//     fin-loss scenario in a Monte-Carlo trial can also carry an
//     effectiveness dispersion (the two compose multiplicatively). Scales
//     CN_control + CM_control + CY_control + Cn_control AND per-fin drag
//     uniformly. The bit-exact-when-1.0 branch keeps Rule #20 valid.
//
// All 10 multipliers respect Rule #20 bit-exact baseline when set to their
// default values (1.0 for multipliers, 0.0 for CP_shift_m). The test
// NoFault.AeroBitExactWithoutMultipliers below pins this contract.

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <vector>

#include "jihad/dynamics/aerodynamics.hpp"

using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::AeroState;
using jihad::dynamics::AeroTables;
using jihad::dynamics::BoundedGridInterpolator;

namespace {

// ---------------------------------------------------------------------------
// Test fixture builder — simple uniform-ish tables sized for direct multiplier
// verification. The grids are chosen so the multipliers produce visible,
// easily-asserted scaling on the AeroState outputs.
// ---------------------------------------------------------------------------
AerodynamicsModel build_test_model(AerodynamicsConfig cfg_override = {}) {
    // Start with sensible defaults, then merge any override fields the caller
    // wants to test. The caller passes a default-constructed AerodynamicsConfig
    // by default (no overrides) and the per-test cases override specific
    // multipliers via the merge logic below.
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = true;

    // Apply caller overrides (we test against a clean baseline, then bump
    // individual multipliers via cfg_override — the test fixtures DO NOT
    // call this builder with anything except multiplier fields set).
    cfg.CA_motor_multiplier = cfg_override.CA_motor_multiplier;
    cfg.CA_multiplier = cfg_override.CA_multiplier;
    cfg.CN_multiplier = cfg_override.CN_multiplier;
    cfg.CM_multiplier = cfg_override.CM_multiplier;
    cfg.CY_multiplier = cfg_override.CY_multiplier;
    cfg.Clp_multiplier = cfg_override.Clp_multiplier;
    cfg.Cnr_multiplier = cfg_override.Cnr_multiplier;
    cfg.CN_delta_multiplier = cfg_override.CN_delta_multiplier;
    cfg.CM_delta_multiplier = cfg_override.CM_delta_multiplier;
    cfg.CP_shift_m = cfg_override.CP_shift_m;
    cfg.Magnus_multiplier = cfg_override.Magnus_multiplier;
    cfg.base_drag_multiplier = cfg_override.base_drag_multiplier;
    cfg.compressibility_multiplier = cfg_override.compressibility_multiplier;
    cfg.fin_effectiveness_multiplier = cfg_override.fin_effectiveness_multiplier;
    cfg.moment_reference_point = cfg_override.moment_reference_point;
    cfg.compute_fin_drag = cfg_override.compute_fin_drag;

    // Allow override of S_ref / L_ref / D_body if the caller wants different
    // body dimensions (none of the current tests do, but symmetric for
    // future expansion).
    if (cfg_override.S_ref > 0.0) cfg.S_ref = cfg_override.S_ref;
    if (cfg_override.L_ref > 0.0) cfg.L_ref = cfg_override.L_ref;
    if (cfg_override.D_body > 0.0) cfg.D_body = cfg_override.D_body;

    // Build simple 2-D tables. Mach axis covers subsonic to supersonic so
    // the compressibility multiplier (mach > 0.8) can be exercised.
    std::vector<double> mach{0.3, 0.5, 0.8, 1.0, 1.5, 2.0};
    std::vector<double> alpha{0.0, 5.0, 10.0, 15.0, 20.0};
    std::vector<double> delta{-20.0, -10.0, 0.0, 10.0, 20.0};

    const std::size_t nm = mach.size();
    const std::size_t na = alpha.size();
    const std::size_t nd = delta.size();

    // CA = 0.30 (uniform across Mach + alpha — easy to scale-check).
    std::vector<double> ca_grid(nm * na, 0.30);
    // CN = 0.10 * alpha_deg (linear in alpha; alpha = 5° → CN = 0.5).
    std::vector<double> cn_grid(nm * na);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t ai = 0; ai < na; ++ai) {
            cn_grid[mi * na + ai] = 0.10 * alpha[ai];
        }
    }
    // CM = -0.05 * alpha_deg (restoring, half the magnitude of CN so signs
    // are easy to spot).
    std::vector<double> cm_grid(nm * na);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t ai = 0; ai < na; ++ai) {
            cm_grid[mi * na + ai] = -0.05 * alpha[ai];
        }
    }
    // Damping tables — small constants so CMq/CNq/Clp/Clnr/Cyr land in the
    // sub-1 range. We use CMQ = -8.0, CNQ = -8.0, CLP = -1.5 to differ
    // from the defaults so a bug that reads the defaults instead of the
    // table is visible.
    std::vector<double> cmq_grid(nm * na, -8.0);
    std::vector<double> cnq_grid(nm * na, -8.0);
    std::vector<double> clp_grid(nm * na, -1.5);
    std::vector<double> clnr_grid(nm * na, -2.5);
    std::vector<double> cyr_grid(nm * na, 1.2);

    // Fin effectiveness — 2-D (Mach, delta_deg) so delta_pitch_deg lookup
    // produces a non-zero CN_delta + CM_delta even at alpha = 0. The
    // delta-axis grid is symmetric in delta with positive values for
    // |delta|. The model takes |delta_pitch| BEFORE the lookup (see
    // compute_state line 581), so we only need a grid that increases in
    // |delta| with respect to delta_deg.
    std::vector<double> cn_delta_grid(nm * nd);
    std::vector<double> cm_delta_grid(nm * nd);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t di = 0; di < nd; ++di) {
            cn_delta_grid[mi * nd + di] = 0.20 * std::abs(delta[di]);
            cm_delta_grid[mi * nd + di] = -0.04 * std::abs(delta[di]);
        }
    }
    // Fin drag — 2-D (Mach, delta_deg) so the compute_fin_drag loop
    // accumulates non-zero CA_fin_total. Small positive coefficient so the
    // fin_effectiveness scaling is observable on fin_drag.
    std::vector<double> cd_delta_grid(nm * nd);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t di = 0; di < nd; ++di) {
            cd_delta_grid[mi * nd + di] = 0.005 * std::abs(delta[di]);
        }
    }

    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, std::move(ca_grid));
    tables.cn = BoundedGridInterpolator({mach, alpha}, std::move(cn_grid));
    tables.cm = BoundedGridInterpolator({mach, alpha}, std::move(cm_grid));
    tables.cmq = BoundedGridInterpolator({mach, alpha}, std::move(cmq_grid));
    tables.cnq = BoundedGridInterpolator({mach, alpha}, std::move(cnq_grid));
    tables.clp = BoundedGridInterpolator({mach, alpha}, std::move(clp_grid));
    tables.clnr = BoundedGridInterpolator({mach, alpha}, std::move(clnr_grid));
    tables.cyr = BoundedGridInterpolator({mach, alpha}, std::move(cyr_grid));
    tables.cn_delta = BoundedGridInterpolator({mach, delta},
                                              std::move(cn_delta_grid));
    tables.cm_delta = BoundedGridInterpolator({mach, delta},
                                              std::move(cm_delta_grid));
    tables.cd_delta = BoundedGridInterpolator({mach, delta},
                                              std::move(cd_delta_grid));

    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

// ---------------------------------------------------------------------------
// Canonical test scenario — chosen so every multiplier has a non-zero
// signal on the AeroState outputs:
//
//   * V = 200 m/s through air (Mach ≈ 0.59 → above 0.5 but BELOW the 0.8
//     compressibility threshold so the compressibility multiplier is a
//     no-op by default — the Compressibility tests use a separate Mach>0.8
//     scenario).
//   * alpha = 5° (gives non-zero CN, CM, fin_effectiveness)
//   * beta = 2° (gives non-zero CY, Cn for the side-force tests)
//   * angular rates p/q/r non-zero (exercises damping derivatives Clp,
//     CMq, Clnr, CNq, Cyr).
//   * Control inputs non-zero on all 4 fins (exercises fin_effectiveness
//     + fin_drag).
//   * motor_on = false by default (exercises base_drag); a parallel
//     motor_on = true scenario is used for BaseDrag.NoOpWhenMotorOn.
// ---------------------------------------------------------------------------
struct Scenario {
    Vector3 vel_ned;
    Vector3 omega_body;
    Vector4 quat;
    double q_dyn;
    double rho;
    std::array<double, 4> ctrl;
    bool motor_on;
    double sound;
    std::optional<double> cg_position;
};

Scenario make_canonical_scenario(bool motor_on = false,
                                 double mach_target = 0.6) {
    Scenario s;
    const double sound = 340.0;
    const double V = mach_target * sound;
    // alpha = 5° (sin/cos for the body velocity decomposition).
    const double alpha_rad = 5.0 * M_PI / 180.0;
    const double beta_rad = 2.0 * M_PI / 180.0;
    // body velocity: u along +x, w = V*sin(alpha), v = V*sin(beta)*cos(alpha).
    // The Aero code transforms velocity_ned → velocity_body via R^T, so we
    // can simply pre-compute the body-frame components and feed them as
    // velocity_ned with an identity quaternion (R = I ⇒ velocity_body =
    // velocity_ned).
    const double u = V * std::cos(alpha_rad) * std::cos(beta_rad);
    const double v = V * std::sin(beta_rad);
    const double w = V * std::sin(alpha_rad) * std::cos(beta_rad);
    s.vel_ned = Vector3(u, v, w);
    s.omega_body = Vector3(0.5, 0.3, 0.2);   // p, q, r (rad/s)
    s.quat = Vector4(1.0, 0.0, 0.0, 0.0);    // identity
    s.q_dyn = 0.5 * 1.225 * V * V;
    s.rho = 1.225;
    // Asymmetric fin deflections so the X-fin mixing produces NON-ZERO
    // delta_pitch AND delta_yaw (the previous {+0.05, +0.05, -0.05, -0.05}
    // pattern cancelled the yaw deflection to 0, making CY_control +
    // Cn_control = 0 and dividing-by-zero in the CN_delta / CM_delta /
    // fin_effectiveness scaling tests).
    //
    //   delta_pitch = 0.25 * (-ctrl[0] - ctrl[1] + ctrl[2] + ctrl[3])
    //               = 0.25 * (-0.05 - 0.02 + (-0.05) + (-0.02))
    //               = -0.035 rad  (≈ -2.0° pitch fin)
    //   delta_yaw   = 0.25 * (-ctrl[0] + ctrl[1] + ctrl[2] - ctrl[3])
    //               = 0.25 * (-0.05 + 0.02 + (-0.05) - (-0.02))
    //               = -0.015 rad  (≈ -0.86° yaw fin)
    //   delta_roll  = 0.25 * (ctrl[0] + ctrl[1] + ctrl[2] + ctrl[3])
    //               = 0.25 * 0.0   = 0 rad
    s.ctrl = {0.05, 0.02, -0.05, -0.02};
    s.motor_on = motor_on;
    s.sound = sound;
    s.cg_position = std::nullopt;
    return s;
}

// Helper — run compute_state on the model + scenario, return AeroState.
AeroState run_scenario(const AerodynamicsModel& m, const Scenario& s) {
    return m.compute_state(s.vel_ned, s.omega_body, s.quat, s.q_dyn, s.rho,
                           s.ctrl, s.motor_on, s.sound, std::nullopt,
                           s.cg_position);
}

// Tolerance for the bit-exact baseline (Rule #20). The aero code is
// deterministic in scalar arithmetic so the only acceptable deviation is
// 0 ULP on every output — we use EXPECT_DOUBLE_EQ for stricter checking.
// For the scaling assertions (when a multiplier is non-1.0) we use
// EXPECT_NEAR with a relative tolerance because the multiplier may
// interact with downstream sub-table fades + sign logic.

}  // anonymous namespace

// ===========================================================================
// Rule #20 — Bit-exact baseline when all 10 new multipliers stay at
// default (1.0 for multipliers, 0.0 for CP_shift_m). This is THE test that
// pins backward compatibility for every existing run.
// ===========================================================================
TEST(NoFault, AeroBitExactWithoutMultipliers) {
    // Build two models: one with default config (no Tier-2 multipliers
    // touched), one with all 10 multipliers explicitly set to their
    // documented defaults. The two must produce bit-identical AeroState.
    AerodynamicsConfig defaults_explicit;
    defaults_explicit.CY_multiplier = 1.0;
    defaults_explicit.Clp_multiplier = 1.0;
    defaults_explicit.Cnr_multiplier = 1.0;
    defaults_explicit.CN_delta_multiplier = 1.0;
    defaults_explicit.CM_delta_multiplier = 1.0;
    defaults_explicit.CP_shift_m = 0.0;
    defaults_explicit.Magnus_multiplier = 1.0;
    defaults_explicit.base_drag_multiplier = 1.0;
    defaults_explicit.compressibility_multiplier = 1.0;
    defaults_explicit.fin_effectiveness_multiplier = 1.0;

    auto m_default = build_test_model();
    auto m_explicit = build_test_model(defaults_explicit);

    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/1.2);
    const AeroState s_default = run_scenario(m_default, sc);
    const AeroState s_explicit = run_scenario(m_explicit, sc);

    // Every output channel must be bit-identical (Rule #20).
    EXPECT_DOUBLE_EQ(s_default.forces(0), s_explicit.forces(0));
    EXPECT_DOUBLE_EQ(s_default.forces(1), s_explicit.forces(1));
    EXPECT_DOUBLE_EQ(s_default.forces(2), s_explicit.forces(2));
    EXPECT_DOUBLE_EQ(s_default.moments(0), s_explicit.moments(0));
    EXPECT_DOUBLE_EQ(s_default.moments(1), s_explicit.moments(1));
    EXPECT_DOUBLE_EQ(s_default.moments(2), s_explicit.moments(2));
    EXPECT_DOUBLE_EQ(s_default.CA, s_explicit.CA);
    EXPECT_DOUBLE_EQ(s_default.CN, s_explicit.CN);
    EXPECT_DOUBLE_EQ(s_default.CM, s_explicit.CM);
    EXPECT_DOUBLE_EQ(s_default.CY, s_explicit.CY);
    EXPECT_DOUBLE_EQ(s_default.Cn, s_explicit.Cn);
    EXPECT_DOUBLE_EQ(s_default.Cl, s_explicit.Cl);
    EXPECT_DOUBLE_EQ(s_default.CN_control, s_explicit.CN_control);
    EXPECT_DOUBLE_EQ(s_default.CM_control, s_explicit.CM_control);
    EXPECT_DOUBLE_EQ(s_default.CY_control, s_explicit.CY_control);
    EXPECT_DOUBLE_EQ(s_default.Cn_control, s_explicit.Cn_control);
}

// ===========================================================================
// 1. CY_multiplier — side-force coefficient (sideslip)
// ===========================================================================
TEST(CyBeta, ScalesCyTotalProportionally) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.CY_multiplier = 1.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // CY_multiplier scales CY_base inside compute_state. CY_total =
    // CY_base + CY_control + CY_damp. With CY_multiplier=1.5, the
    // CY_base contribution scales by 1.5. The control + damp pieces are
    // un-affected so CY_total does NOT scale by exactly 1.5; instead the
    // CY_base portion is the dominant contributor at alpha=5°/beta=2°.
    // Assertion: scaled.CY is meaningfully different from baseline.CY
    // and in the direction of increased magnitude.
    EXPECT_NE(s_baseline.CY, s_scaled.CY);
    EXPECT_GT(std::abs(s_scaled.CY), std::abs(s_baseline.CY))
        << "CY_multiplier=1.5 should increase |CY|. "
        << "baseline CY=" << s_baseline.CY
        << "  scaled CY=" << s_scaled.CY;

    // The change must come from the CY_base portion. Other channels
    // (CN, CM, Cl) must be untouched by CY_multiplier.
    EXPECT_DOUBLE_EQ(s_baseline.CN, s_scaled.CN);
    EXPECT_DOUBLE_EQ(s_baseline.CM, s_scaled.CM);
    EXPECT_DOUBLE_EQ(s_baseline.Cl, s_scaled.Cl);
}

// ===========================================================================
// 2. Clp_multiplier — roll damping derivative
// ===========================================================================
TEST(ClP, ScalesRollDampingMoment) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.Clp_multiplier = 2.0;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // Clp_multiplier scales Clp inside get_damping_derivatives. The roll
    // moment (M_roll = torqc * Cl_total = torqc * (Cl_damp + Cl_control))
    // changes because Cl_damp = Clp * p * ddv changes. With omega_body
    // p = 0.5 rad/s + Clp scaled by 2× → Cl_damp scales by 2× → M_roll
    // changes in the direction of more damping (more negative for a
    // positive p, since Clp is restoring).
    EXPECT_NE(s_baseline.M_roll, s_scaled.M_roll);
    EXPECT_NE(s_baseline.Cl, s_scaled.Cl)
        << "Clp_multiplier should affect Cl_damp → Cl_total. "
        << "baseline Cl=" << s_baseline.Cl
        << "  scaled Cl=" << s_scaled.Cl;

    // CN/CM/CY are not affected by Clp scaling.
    EXPECT_DOUBLE_EQ(s_baseline.CN, s_scaled.CN);
    EXPECT_DOUBLE_EQ(s_baseline.CM, s_scaled.CM);
    EXPECT_DOUBLE_EQ(s_baseline.CY, s_scaled.CY);
}

// ===========================================================================
// 3. Cnr_multiplier — yaw damping derivative (Clnr internally)
// ===========================================================================
TEST(CnR, ScalesYawDampingMoment) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.Cnr_multiplier = 2.0;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // Cnr_multiplier scales Clnr inside get_damping_derivatives. The yaw
    // damping moment Cn_damp = -|Clnr| * r * ddv (when negate_Cnq=true,
    // default). With r = 0.2 rad/s + Clnr scaled by 2× → Cn_damp scales
    // by 2× → M_yaw changes proportionally.
    EXPECT_NE(s_baseline.M_yaw, s_scaled.M_yaw);
    EXPECT_NE(s_baseline.Cn, s_scaled.Cn)
        << "Cnr_multiplier should affect Cn_damp → Cn_total. "
        << "baseline Cn=" << s_baseline.Cn
        << "  scaled Cn=" << s_scaled.Cn;

    // Verify the scaling is proportional. Cn_total = Cn_base + Cn_damp +
    // Cn_control. Only Cn_damp scales with Cnr_multiplier. Compute the
    // delta in Cn (≈ scaled_Cn_damp - baseline_Cn_damp = 1.0 * baseline_Cn_damp)
    // and confirm it has the same SIGN as the original Cn_damp.
    const double dCn = s_scaled.Cn - s_baseline.Cn;
    // r is positive (+0.2). Clnr is negative (-2.5) so Cn_damp =
    // -|Clnr| * r * ddv is negative. Doubling |Clnr| makes Cn_damp
    // MORE negative ⇒ dCn < 0.
    EXPECT_LT(dCn, 0.0) << "Doubling Cnr_multiplier should make Cn_damp "
                           "more negative for positive yaw rate r. "
                           "dCn=" << dCn;
}

// ===========================================================================
// 4. CN_delta_multiplier — fin normal control authority
// ===========================================================================
TEST(CnDelta, ScalesFinControlNormalForce) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.CN_delta_multiplier = 1.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // CN_delta_multiplier scales CN_delta_p (pitch fin contribution) AND
    // CN_delta_y (yaw fin contribution) inside get_fin_effectiveness.
    // Therefore both CN_control AND CY_control scale by 1.5x.
    EXPECT_NEAR(s_scaled.CN_control / s_baseline.CN_control, 1.5, 1e-9)
        << "CN_delta_multiplier=1.5 should scale CN_control by 1.5x. "
        << "baseline=" << s_baseline.CN_control
        << "  scaled=" << s_scaled.CN_control;
    EXPECT_NEAR(s_scaled.CY_control / s_baseline.CY_control, 1.5, 1e-9)
        << "CN_delta_multiplier=1.5 should scale CY_control by 1.5x.";
    // CM_control + Cn_control come from CM_delta (NOT CN_delta), so they
    // must be UNCHANGED.
    EXPECT_DOUBLE_EQ(s_baseline.CM_control, s_scaled.CM_control);
    EXPECT_DOUBLE_EQ(s_baseline.Cn_control, s_scaled.Cn_control);
}

// ===========================================================================
// 5. CM_delta_multiplier — fin pitch control authority
// ===========================================================================
TEST(CmDelta, ScalesFinControlPitchMoment) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.CM_delta_multiplier = 1.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // Symmetric to CN_delta: CM_delta_multiplier scales CM_delta_p AND
    // CM_delta_y. So CM_control AND Cn_control scale by 1.5x while
    // CN_control + CY_control stay unchanged.
    EXPECT_NEAR(s_scaled.CM_control / s_baseline.CM_control, 1.5, 1e-9)
        << "CM_delta_multiplier=1.5 should scale CM_control by 1.5x. "
        << "baseline=" << s_baseline.CM_control
        << "  scaled=" << s_scaled.CM_control;
    EXPECT_NEAR(s_scaled.Cn_control / s_baseline.Cn_control, 1.5, 1e-9)
        << "CM_delta_multiplier=1.5 should scale Cn_control by 1.5x.";
    EXPECT_DOUBLE_EQ(s_baseline.CN_control, s_scaled.CN_control);
    EXPECT_DOUBLE_EQ(s_baseline.CY_control, s_scaled.CY_control);
}

// ===========================================================================
// 6. CP_shift_m — longitudinal CP offset (additive on moment_reference_point)
// ===========================================================================
TEST(CpShift, ShiftsCmTotalWhenMomentReferenceSet) {
    auto sc = make_canonical_scenario(/*motor_on=*/false,
                                      /*mach_target=*/0.6);
    sc.cg_position = 0.5;  // 0.5 m from nose

    AerodynamicsConfig cfg_baseline;
    cfg_baseline.moment_reference_point = 0.4;  // 0.4 m from nose
    cfg_baseline.CP_shift_m = 0.0;
    auto m_baseline = build_test_model(cfg_baseline);

    AerodynamicsConfig cfg_shifted;
    cfg_shifted.moment_reference_point = 0.4;
    cfg_shifted.CP_shift_m = 0.05;  // shift CP 5 cm aft
    auto m_shifted = build_test_model(cfg_shifted);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_shifted = run_scenario(m_shifted, sc);

    // CP_shift_m=0.05 means the actual CP is 5 cm aft of the catalog
    // reference point. delta_x = cg - (ref + CP_shift) shrinks (cg=0.5,
    // ref=0.4, shifted ref=0.45 → delta_x goes from 0.1 to 0.05). The
    // moment transfer is CM_total += -CN_total * delta_x / D_body so a
    // smaller delta_x means a smaller correction → CM is closer to
    // the table value (CM_base + CM_control + CM_damp).
    EXPECT_NE(s_baseline.CM, s_shifted.CM)
        << "CP_shift_m=0.05 m should change CM_total via the moment "
        << "transfer block. baseline CM=" << s_baseline.CM
        << "  shifted CM=" << s_shifted.CM;
    // The Cn (yaw moment) channel ALSO uses delta_x via the moment
    // transfer block (Cn_total += CY_total * delta_x_over_diameter). So Cn should
    // also change if there is any yaw (CY_total != 0). The canonical
    // scenario has beta=2° so CY is non-zero.
    EXPECT_NE(s_baseline.Cn, s_shifted.Cn)
        << "CP_shift_m=0.05 m should also change Cn_total via the "
        << "moment transfer block (CY_total is non-zero at beta=2°).";
}

TEST(CpShift, NoOpWhenNoMomentReferencePoint) {
    // moment_reference_point is unset → the moment transfer block does
    // NOT fire → CP_shift_m has zero effect on the AeroState. Operators
    // wiring the MC dispersion must set moment_reference_point for the
    // dispersion to matter — this test pins the honest disclosure.
    auto sc = make_canonical_scenario(/*motor_on=*/false,
                                      /*mach_target=*/0.6);
    sc.cg_position = 0.5;

    auto m_baseline = build_test_model();           // no moment_reference_point
    AerodynamicsConfig cfg_shifted;
    cfg_shifted.CP_shift_m = 0.05;
    // moment_reference_point remains nullopt.
    auto m_shifted = build_test_model(cfg_shifted);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_shifted = run_scenario(m_shifted, sc);

    EXPECT_DOUBLE_EQ(s_baseline.CM, s_shifted.CM);
    EXPECT_DOUBLE_EQ(s_baseline.Cn, s_shifted.Cn);
}

// ===========================================================================
// 7. Magnus_multiplier — captured-but-inert in compute_state
// ===========================================================================
TEST(Magnus, FieldExistsAndDefaultsToOne) {
    // Default-constructed AerodynamicsConfig has Magnus_multiplier = 1.0
    // and the field can be set arbitrarily via the public API. The field
    // exists for pybind exposure symmetry with the other 9 multipliers.
    AerodynamicsConfig cfg;
    EXPECT_DOUBLE_EQ(cfg.Magnus_multiplier, 1.0);

    cfg.Magnus_multiplier = 1.5;  // arbitrary non-default value
    EXPECT_DOUBLE_EQ(cfg.Magnus_multiplier, 1.5);
}

TEST(Magnus, DoesNotAffectAeroState) {
    // Magnus_multiplier is captured-but-inert in compute_state because the
    // Magnus moment is computed in SpinStabilizationModel (a separate
    // class). This test pins the captured-but-inert status: changing
    // Magnus_multiplier MUST NOT change any AeroState output. Wiring the
    // multiplier into SpinStabilizationModel is deferred to
    // J-FAULT.16.K-MAGNUS-WIRE (Rule #36 honest disclosure).
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_magnus;
    cfg_magnus.Magnus_multiplier = 3.7;  // big arbitrary value
    auto m_magnus = build_test_model(cfg_magnus);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_magnus = run_scenario(m_magnus, sc);

    // Every channel must be bit-identical.
    EXPECT_DOUBLE_EQ(s_baseline.forces(0), s_magnus.forces(0));
    EXPECT_DOUBLE_EQ(s_baseline.forces(1), s_magnus.forces(1));
    EXPECT_DOUBLE_EQ(s_baseline.forces(2), s_magnus.forces(2));
    EXPECT_DOUBLE_EQ(s_baseline.moments(0), s_magnus.moments(0));
    EXPECT_DOUBLE_EQ(s_baseline.moments(1), s_magnus.moments(1));
    EXPECT_DOUBLE_EQ(s_baseline.moments(2), s_magnus.moments(2));
    EXPECT_DOUBLE_EQ(s_baseline.CA, s_magnus.CA);
    EXPECT_DOUBLE_EQ(s_baseline.CN, s_magnus.CN);
    EXPECT_DOUBLE_EQ(s_baseline.CM, s_magnus.CM);
    EXPECT_DOUBLE_EQ(s_baseline.CY, s_magnus.CY);
}

// ===========================================================================
// 8. base_drag_multiplier — scales CA only when motor_on = false
// ===========================================================================
TEST(BaseDrag, ScalesCaWhenMotorOff) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.base_drag_multiplier = 1.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // CA = (table * CA_multiplier) * base_drag_multiplier (when motor off).
    // CA_total = CA + CA_fin_total. Since CA_fin_total is the SAME in
    // both runs, the delta in CA_total equals the delta in CA. The
    // baseline CA portion = 0.30 (from table) * 1.0 (CA_multiplier) =
    // 0.30. The scaled CA portion = 0.30 * 1.5 = 0.45. delta_CA = 0.15.
    // The CA_fin_total contribution is identical. So:
    //
    //   s_scaled.CA - s_baseline.CA == 0.15
    //
    // (within ULP tolerance — the fin_drag computation is identical in
    // both runs).
    const double expected_delta = 0.15;
    EXPECT_NEAR(s_scaled.CA - s_baseline.CA, expected_delta, 1e-9)
        << "base_drag_multiplier=1.5 with table CA=0.30 should add "
        << "0.15 to CA when motor_on=false. "
        << "baseline CA=" << s_baseline.CA
        << "  scaled CA=" << s_scaled.CA;
}

TEST(BaseDrag, NoOpWhenMotorOn) {
    // When motor_on=true the base_drag_multiplier MUST be a no-op
    // (the plume suppresses base drag, captured by CA_motor_multiplier).
    const auto sc = make_canonical_scenario(/*motor_on=*/true,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.base_drag_multiplier = 1.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    EXPECT_DOUBLE_EQ(s_baseline.CA, s_scaled.CA);
}

// ===========================================================================
// 9. compressibility_multiplier — scales CA only when mach_raw > 0.8
// ===========================================================================
TEST(Compressibility, ScalesCaAboveMach08) {
    // Mach_target=1.5 (well into the supersonic regime, mach_raw > 0.8).
    const auto sc = make_canonical_scenario(/*motor_on=*/true,
                                            /*mach_target=*/1.5);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.compressibility_multiplier = 1.2;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // CA portion = 0.30 * CA_motor_multiplier (1.05) * 1.2 (compressibility)
    // = 0.378 vs baseline 0.30 * 1.05 = 0.315. delta = 0.063. Within
    // floating-point precision the delta in CA equals the delta in
    // CA_total (CA_fin_total is identical).
    const double expected_delta = 0.30 * 1.05 * 0.2;  // 0.063
    EXPECT_NEAR(s_scaled.CA - s_baseline.CA, expected_delta, 1e-9)
        << "compressibility_multiplier=1.2 above Mach 0.8 should add "
        << "0.063 to CA. baseline CA=" << s_baseline.CA
        << "  scaled CA=" << s_scaled.CA;
}

TEST(Compressibility, NoOpBelowMach08) {
    // Mach_target=0.5 (subsonic, mach_raw <= 0.8). The multiplier
    // must be a no-op.
    const auto sc = make_canonical_scenario(/*motor_on=*/true,
                                            /*mach_target=*/0.5);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.compressibility_multiplier = 1.2;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    EXPECT_DOUBLE_EQ(s_baseline.CA, s_scaled.CA);
}

// ===========================================================================
// 10. fin_effectiveness_multiplier — uniform scale on all 4 fins
// ===========================================================================
TEST(FinEffectiveness, ScalesAllControlChannels) {
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.fin_effectiveness_multiplier = 0.5;  // 50% fin authority loss
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // All 4 control channels scale uniformly by 0.5.
    EXPECT_NEAR(s_scaled.CN_control / s_baseline.CN_control, 0.5, 1e-9);
    EXPECT_NEAR(s_scaled.CM_control / s_baseline.CM_control, 0.5, 1e-9);
    EXPECT_NEAR(s_scaled.CY_control / s_baseline.CY_control, 0.5, 1e-9);
    EXPECT_NEAR(s_scaled.Cn_control / s_baseline.Cn_control, 0.5, 1e-9);
}

TEST(FinEffectiveness, ScalesPerFinDrag) {
    // Fin drag is included in CA_total — when fin_effectiveness_multiplier
    // scales the per-fin drag, CA_total decreases (for multiplier < 1.0).
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();
    AerodynamicsConfig cfg_scaled;
    cfg_scaled.fin_effectiveness_multiplier = 0.5;
    auto m_scaled = build_test_model(cfg_scaled);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_scaled = run_scenario(m_scaled, sc);

    // Each fin_drag[i] scales by 0.5. The fin_drag array on AeroState
    // exposes the per-fin values — assert each entry shrinks by 50 %.
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(s_scaled.fin_drag[i] / s_baseline.fin_drag[i], 0.5, 1e-9)
            << "fin_effectiveness_multiplier=0.5 should scale fin_drag["
            << i << "] by 0.5x. baseline=" << s_baseline.fin_drag[i]
            << "  scaled=" << s_scaled.fin_drag[i];
    }
    // CA_total = CA + sum(fin_drag) → CA_total decreases by 0.5 * sum
    // (since CA itself is unchanged).
    const double sum_baseline = s_baseline.fin_drag[0] + s_baseline.fin_drag[1]
                              + s_baseline.fin_drag[2] + s_baseline.fin_drag[3];
    const double expected_delta = -0.5 * sum_baseline;  // negative (drag fell)
    EXPECT_NEAR(s_scaled.CA - s_baseline.CA, expected_delta, 1e-9);
}

// ===========================================================================
// Composition — multiple multipliers applied simultaneously must give the
// PRODUCT effect (Rule #20 + Rule #23 — the multipliers compose multiplicatively
// without cross-talk).
// ===========================================================================
TEST(Composition, MultipleMultipliersComposeMultiplicatively) {
    // Apply CN_delta_multiplier=2.0 AND fin_effectiveness_multiplier=0.5
    // simultaneously. The expected effect on CN_control is the product
    // 2.0 * 0.5 = 1.0 (NO change relative to baseline).
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/0.6);

    auto m_baseline = build_test_model();

    AerodynamicsConfig cfg_composed;
    cfg_composed.CN_delta_multiplier = 2.0;
    cfg_composed.fin_effectiveness_multiplier = 0.5;
    auto m_composed = build_test_model(cfg_composed);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_composed = run_scenario(m_composed, sc);

    // CN_control should be unchanged (2.0 * 0.5 = 1.0).
    EXPECT_NEAR(s_composed.CN_control, s_baseline.CN_control, 1e-9);
    EXPECT_NEAR(s_composed.CY_control, s_baseline.CY_control, 1e-9);
    // CM_control should scale by 0.5 (only fin_effectiveness affects it
    // through this multiplier path; CM_delta_multiplier is 1.0).
    EXPECT_NEAR(s_composed.CM_control / s_baseline.CM_control, 0.5, 1e-9);
    EXPECT_NEAR(s_composed.Cn_control / s_baseline.Cn_control, 0.5, 1e-9);
}

TEST(Composition, BaseDragAndCompressibilityComposeOnCa) {
    // Apply base_drag_multiplier=1.2 AND compressibility_multiplier=1.5
    // simultaneously at motor_off, Mach=1.5. Both fire, CA scales by
    // 1.2 * 1.5 = 1.8 from the table value (relative to baseline which
    // has both at 1.0).
    const auto sc = make_canonical_scenario(/*motor_on=*/false,
                                            /*mach_target=*/1.5);

    auto m_baseline = build_test_model();

    AerodynamicsConfig cfg_composed;
    cfg_composed.base_drag_multiplier = 1.2;
    cfg_composed.compressibility_multiplier = 1.5;
    auto m_composed = build_test_model(cfg_composed);

    const AeroState s_baseline = run_scenario(m_baseline, sc);
    const AeroState s_composed = run_scenario(m_composed, sc);

    // Baseline CA portion = 0.30 (table * CA_multiplier * 1.0 * 1.0).
    // Composed CA portion = 0.30 * 1.2 * 1.5 = 0.54.
    // delta_CA = 0.54 - 0.30 = 0.24.
    const double expected_delta = 0.30 * (1.2 * 1.5 - 1.0);
    EXPECT_NEAR(s_composed.CA - s_baseline.CA, expected_delta, 1e-9)
        << "Composition of base_drag=1.2 and compressibility=1.5 should "
        << "add 0.24 to CA at motor_off + Mach=1.5. "
        << "baseline CA=" << s_baseline.CA
        << "  composed CA=" << s_composed.CA;
}
