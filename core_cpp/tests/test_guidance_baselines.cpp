// SPDX-License-Identifier: Apache-2.0
//
// test_guidance_baselines.cpp — Rule #19 industry-benchmark anchors for the
// seven previously-unanchored terminal/midcourse guidance laws.
//
// Closes the F15 fault class (internal-only validation) for:
//   * OptimalPnGuidance       — Bryson & Ho 1969 §14.6 / Zarchan ch.9 (ZEM OGL)
//   * PurePursuitGuidance     — Shneydor 1998 / Yanushevsky ch.3 (pursuit + lead)
//   * ImpactAngleGuidance     — Ryoo, Cho & Tahk 2005/2006 (biased-PN, JGCD)
//   * ClosGuidance            — Garnell 1980 ch.9 (CLOS / beam-rider PD law)
//   * BangBangGuidance        — Wertz 1978 §18.6 (phase-plane switching)
//   * SlidingModeGuidance     — Slotine & Li 1991 ch.7 / Yanushevsky ch.7 (BL SMC)
//   * IgcGuidance             — Shtessel et al. 2009 ch.5 (IGC, PN-reduction)
//
// Each test drives the FLIGHT law's compute() at a frozen deterministic
// geometry and asserts the returned command reproduces the published
// closed-form, computed INDEPENDENTLY in this file (textbook equation) — so a
// silent drift of the .cpp away from the reference equation fails the build.
// Three anchors are genuine CROSS-formula identities (the test computes a
// DIFFERENT published expression than the law and asserts they agree):
//   * OPN(N'=3) ≡ classical PN(N=3) for a non-maneuvering target
//     (Zarchan ch.9: the energy-optimal ZEM law reduces to PN).
//   * IGC PN-fallback ≡ classical PN(N=4) (Shtessel: IGC w/o state feedback).
//   * Impact-angle with zero angle-error ≡ PN(N=N1) (Ryoo-Cho-Tahk: the bias
//     term vanishes when γ = γ_desired).
//
// Saturation is disabled (accel_cmd_max = 1e6) so each test verifies the RAW
// published law, not the trivially-correct output clamp.
//
// Coverage map (Rule #29 essential tests for DAL ≥ B guidance):
//   #2 Industry baseline — the seven published references above
//   #9 Reproducibility   — same inputs → bit-identical outputs (Rule #20)
//
// @req SR-GUI-OPN-001 SR-GUI-PP-001 SR-GUI-IAC-001 SR-GUI-CLOS-001
// @req SR-GUI-BB-001 SR-GUI-SMG-001 SR-GUI-IGC-001
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/gnc/types.hpp"

using jihad::Scalar;
using jihad::Vector3;
using namespace jihad::gnc;

namespace {

// Terminal phase so every law runs its main branch (gate is flight_phase >= 5;
// terminal_phase_threshold default 11).
constexpr int kTerminalPhase = 11;
// Huge accel cap so the raw published law is verified (saturation is a separate
// trivially-correct clamp, not the algorithm under anchor).
constexpr Scalar kNoSat = 1e6;

NavState makeNav(const Vector3& pos, const Vector3& vel) {
    NavState nav;
    nav.t = 0.0;  // target_state_at returns the launch target unchanged at t=0
    nav.pos_ned = pos;
    nav.vel_ned = vel;
    nav.flight_phase = kTerminalPhase;
    return nav;
}

TargetState makeTarget(const Vector3& pos, const Vector3& vel, bool moving) {
    TargetState t;
    t.pos_ned_launch = pos;
    t.has_pos_ned_launch = true;
    t.vel_ned = vel;
    t.moving = moving;
    return t;
}

Vector3 cmd(const GuidanceCmd& c) {
    return Vector3(c.accel_cmd_ned(0), c.accel_cmd_ned(1), c.accel_cmd_ned(2));
}

// Classical PN command a = N · V_c · (ω_LOS × R̂) — the published reference law
// (Zarchan ch.2 eq. for proportional navigation) recomputed independently so
// the OPN / IGC / impact-angle reductions below are genuine cross-formula
// identities, not re-encodings of the law under test.
Vector3 classicalPn(const Vector3& r_m, const Vector3& v_m,
                    const Vector3& r_t, const Vector3& v_t, Scalar N) {
    const Vector3 R = r_t - r_m;
    const Vector3 V_rel = v_t - v_m;
    const Scalar R_mag = R.norm();
    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -V_rel.dot(R_hat);
    const Vector3 omega_LOS = R.cross(V_rel) / (R_mag * R_mag);
    return N * V_c * omega_LOS.cross(R_hat);
}

// ── Shared PN-family geometry (OPN / IGC / impact-angle / SMG-inside) ────────
// Missile at 1 km altitude flying 1000 m/s due North; stationary ground-relative
// target 8 km downrange + 1.5 km crossrange (East) at the same altitude. Chosen
// so the LOS rate is non-trivial yet the command stays well inside any envelope.
const Vector3 kRm{0.0, 0.0, -1000.0};
const Vector3 kVm{1000.0, 0.0, 0.0};
const Vector3 kRt{8000.0, 1500.0, -1000.0};
const Vector3 kVt{0.0, 0.0, 0.0};

}  // namespace

// ===========================================================================
// 1. Optimal PN — Bryson & Ho 1969 §14.6 / Zarchan ch.9 (ZEM optimal guidance)
//    a = (N'/t_go²) · ZEM_perp, with ZEM = R + V_rel·t_go. The energy-optimal
//    navigation ratio for a non-maneuvering target is N'=3, and the law then
//    reduces ALGEBRAICALLY to classical PN(N=3) — the published OGL→PN identity.
// ===========================================================================
TEST(GuidanceBaselines, OptimalPn_Zem_ReducesToClassicalPn_Nprime3) {
    OptimalPnConfig cfg;
    cfg.N_prime = 3.0;
    cfg.accel_cmd_max = kNoSat;
    OptimalPnGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    // Independent ZEM closed-form (Zarchan ch.9): a = (N'/t_go²)·ZEM_perp.
    const Vector3 R = kRt - kRm;
    const Vector3 V_rel = kVt - kVm;
    const Scalar R_mag = R.norm();
    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -V_rel.dot(R_hat);
    const Scalar t_go = R_mag / V_c;
    const Vector3 zem = R + V_rel * t_go;
    const Vector3 zem_perp = zem - zem.dot(R_hat) * R_hat;
    const Vector3 a_zem = (cfg.N_prime / (t_go * t_go)) * zem_perp;
    EXPECT_NEAR(a(0), a_zem(0), 1e-6 * (1.0 + std::abs(a_zem(0))));
    EXPECT_NEAR(a(1), a_zem(1), 1e-6 * (1.0 + std::abs(a_zem(1))));
    EXPECT_NEAR(a(2), a_zem(2), 1e-6 * (1.0 + std::abs(a_zem(2))));

    // Published identity (Zarchan ch.9): OGL(N'=3) ≡ PN(N=3) for a CV target.
    const Vector3 a_pn = classicalPn(kRm, kVm, kRt, kVt, 3.0);
    EXPECT_NEAR(a.norm(), a_pn.norm(), 0.01 * a_pn.norm())
        << "OGL must reduce to classical PN within 1% for a CV target";
    EXPECT_GT(a.dot(a_pn), 0.99 * a.norm() * a_pn.norm())
        << "OGL and PN commands must point the same way (cos > 0.99)";
}

// ===========================================================================
// 2. Pure Pursuit — Shneydor 1998 / Yanushevsky ch.3.
//    a = K·(R̂·‖v_m‖ − v_m): the velocity-rotation pursuit law. Defining
//    property — the command's component ⊥ to velocity TURNS the velocity toward
//    the line of sight (reduces the deviation angle).
// ===========================================================================
TEST(GuidanceBaselines, PurePursuit_TurnsVelocityTowardLos) {
    PurePursuitConfig cfg;
    cfg.K = 2.0;
    cfg.accel_cmd_max = kNoSat;
    cfg.lead_collision = false;
    PurePursuitGuidance law(cfg);

    auto nav = makeNav(Vector3{0, 0, 0}, kVm);
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    // Independent closed-form (Yanushevsky ch.3): a = K·(R̂·‖v_m‖ − v_m).
    const Vector3 R = kRt - Vector3{0, 0, 0};
    const Vector3 R_hat = R / R.norm();
    const Scalar v_norm = kVm.norm();
    const Vector3 a_pp = cfg.K * (R_hat * v_norm - kVm);
    EXPECT_NEAR(a(0), a_pp(0), 1e-6 * (1.0 + std::abs(a_pp(0))));
    EXPECT_NEAR(a(1), a_pp(1), 1e-6 * (1.0 + std::abs(a_pp(1))));
    EXPECT_NEAR(a(2), a_pp(2), 1e-6 * (1.0 + std::abs(a_pp(2))));

    // Pursuit property: the ⊥-velocity component rotates v toward R̂.
    const Vector3 v_hat = kVm / v_norm;
    const Vector3 a_perp = a - a.dot(v_hat) * v_hat;
    const Vector3 R_perp = R_hat - R_hat.dot(v_hat) * v_hat;  // LOS ⊥ to v
    EXPECT_GT(a_perp.dot(R_perp), 0.0)
        << "pure pursuit must steer the velocity toward the LOS";
}

// Lead-collision (Shneydor ch.3): the iterated intercept solves the collision
// triangle r_int = r_t + v_t·t_go with t_go = |r_int − r_m|/‖v_m‖.
TEST(GuidanceBaselines, PurePursuit_LeadCollision_TriangleConsistent) {
    PurePursuitConfig cfg;
    cfg.K = 2.0;
    cfg.accel_cmd_max = kNoSat;
    cfg.lead_collision = true;
    cfg.lead_iterations = 3;
    PurePursuitGuidance law(cfg);

    const Vector3 r_m{0, 0, 0};
    const Vector3 v_t{0, -100, 0};  // crossing target (moving West)
    auto nav = makeNav(r_m, kVm);
    auto tgt = makeTarget(kRt, v_t, /*moving=*/true);
    const GuidanceCmd c = law.compute(nav, tgt, kTerminalPhase);

    // Re-run the published 3-iteration collision-triangle solve independently.
    Vector3 intercept = kRt;
    Scalar t_go = 0;
    for (int i = 0; i < cfg.lead_iterations; ++i) {
        const Scalar R_mag = (intercept - r_m).norm();
        t_go = R_mag / kVm.norm();
        intercept = kRt + v_t * t_go;
    }
    ASSERT_TRUE(c.has_time_to_go);
    EXPECT_NEAR(c.time_to_go, t_go, 1e-6 * (1.0 + t_go));
    // Collision-triangle consistency: the converged intercept's range / speed
    // equals the t_go that placed it there (Shneydor lead-collision fixed point).
    const Scalar R_final = (intercept - r_m).norm();
    EXPECT_NEAR(R_final / kVm.norm(), t_go, 2e-3 * t_go)
        << "lead-collision intercept must satisfy the collision triangle";
}

// ===========================================================================
// 3. Impact-Angle Guidance — Ryoo, Cho & Tahk 2005/2006 (JGCD), biased-PN form
//    a = N1·V_c·(ω_LOS×R̂) + N2·V_c·(γ−γ_d)/t_go · ê_down.
//    (a) zero angle-error ⇒ reduces to PN(N=N1) — the bias term vanishes.
//    (b) shallow γ (γ>γ_d) ⇒ a_down > 0 (commands more dive) — the sign law.
// ===========================================================================
TEST(GuidanceBaselines, ImpactAngle_ZeroError_ReducesToPn) {
    ImpactAngleConfig cfg;
    cfg.N1 = 6.0;
    cfg.N2 = 4.0;
    cfg.gamma_desired_rad = 0.0;  // == current γ (level flight) ⇒ zero error
    cfg.accel_cmd_max = kNoSat;
    ImpactAngleGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);  // v_m level ⇒ γ = 0
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    const Vector3 a_pn = classicalPn(kRm, kVm, kRt, kVt, cfg.N1);
    EXPECT_NEAR(a(0), a_pn(0), 1e-6 * (1.0 + std::abs(a_pn(0))));
    EXPECT_NEAR(a(1), a_pn(1), 1e-6 * (1.0 + std::abs(a_pn(1))));
    EXPECT_NEAR(a(2), a_pn(2), 1e-6 * (1.0 + std::abs(a_pn(2))))
        << "with γ = γ_desired the impact-angle bias term must vanish (PN)";
}

TEST(GuidanceBaselines, ImpactAngle_BiasTerm_MatchesRyooChoTahk) {
    ImpactAngleConfig cfg;
    cfg.N1 = 6.0;
    cfg.N2 = 4.0;
    cfg.gamma_desired_rad = -0.2;  // want to dive 0.2 rad below horizon
    cfg.accel_cmd_max = kNoSat;
    ImpactAngleGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);  // γ = 0 ⇒ γ_err = 0 − (−0.2) = +0.2 (shallow)
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    // Independent biased-PN closed-form (Ryoo-Cho-Tahk).
    const Vector3 R = kRt - kRm;
    const Scalar R_mag = R.norm();
    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -(kVt - kVm).dot(R_hat);
    const Scalar t_go = R_mag / V_c;
    const Vector3 a_pn = classicalPn(kRm, kVm, kRt, kVt, cfg.N1);
    const Scalar gamma_err = 0.0 - cfg.gamma_desired_rad;  // +0.2
    const Scalar a_down = cfg.N2 * V_c * gamma_err / t_go;
    EXPECT_NEAR(a(0), a_pn(0), 1e-6 * (1.0 + std::abs(a_pn(0))));
    EXPECT_NEAR(a(1), a_pn(1), 1e-6 * (1.0 + std::abs(a_pn(1))));
    EXPECT_NEAR(a(2), a_pn(2) + a_down, 1e-6 * (1.0 + std::abs(a_pn(2) + a_down)));
    EXPECT_GT(a_down, 0.0)
        << "too-shallow flight path (γ>γ_d) must command additional dive (+down)";
}

// ===========================================================================
// 4. CLOS / Beam Rider — Garnell 1980 ch.9. The missile is held on the
//    launcher→target beam by a PD law on the perpendicular offset:
//    a = −Kp·d_perp − Kd·v_perp. On the beam (d_perp=v_perp=0) the command is
//    zero; an offset produces a restoring command toward the beam.
// ===========================================================================
TEST(GuidanceBaselines, Clos_RestoringCommandTowardBeam) {
    ClosConfig cfg;  // launcher at origin (defaults 0,0,0), Kp=5, Kd=2.5
    cfg.accel_cmd_max = kNoSat;
    ClosGuidance law(cfg);

    // Beam due North; missile 4 km along the beam but offset 300 m East and
    // drifting 50 m/s East.
    const Vector3 r_t{8000, 0, 0};
    const Vector3 r_m{4000, 300, 0};
    const Vector3 v_m{1000, 50, 0};
    auto nav = makeNav(r_m, v_m);
    auto tgt = makeTarget(r_t, Vector3{0, 0, 0}, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    // Independent: d_perp = (0,300,0), v_perp = (0,50,0) (beam is +N).
    const Vector3 d_perp{0, 300, 0};
    const Vector3 v_perp{0, 50, 0};
    const Vector3 a_clos = -cfg.Kp * d_perp - cfg.Kd * v_perp;
    EXPECT_NEAR(a(0), a_clos(0), 1e-6 * (1.0 + std::abs(a_clos(0))));
    EXPECT_NEAR(a(1), a_clos(1), 1e-6 * (1.0 + std::abs(a_clos(1))));
    EXPECT_NEAR(a(2), a_clos(2), 1e-6 * (1.0 + std::abs(a_clos(2))));
    EXPECT_LT(a(1), 0.0) << "an East offset must command West (toward the beam)";
}

TEST(GuidanceBaselines, Clos_OnBeam_ZeroCommand) {
    ClosConfig cfg;
    cfg.accel_cmd_max = kNoSat;
    ClosGuidance law(cfg);
    // Missile exactly on the beam, velocity along the beam ⇒ no restoring cmd.
    auto nav = makeNav(Vector3{4000, 0, 0}, Vector3{1000, 0, 0});
    auto tgt = makeTarget(Vector3{8000, 0, 0}, Vector3{0, 0, 0}, false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));
    EXPECT_NEAR(a.norm(), 0.0, 1e-9)
        << "a missile on the guidance beam must receive zero command";
}

// ===========================================================================
// 5. Bang-Bang RCS — Wertz 1978 §18.6 (phase-plane switching). Per axis:
//    s = ẏ + λ·y; fire +U_max if s>ε, −U_max if s<−ε, else off (dead-zone ε).
// ===========================================================================
TEST(GuidanceBaselines, BangBang_PhasePlaneSwitching) {
    BangBangConfig cfg;  // λ=0.5, U_max=20, ε=0.4
    BangBangGuidance law(cfg);

    // y = r_t − r_m, ẏ = v_t − v_m. Choose s = ẏ + λy on each axis to land
    // one in +fire, one in −fire, one in the dead-zone.
    const Vector3 r_m{0, 0, 0};
    const Vector3 r_t{300, -200, 0.4};   // y
    const Vector3 v_m{-5, 4, -0.2};      // ⇒ ẏ = v_t − v_m = (5, −4, 0.2)
    auto nav = makeNav(r_m, v_m);
    auto tgt = makeTarget(r_t, Vector3{0, 0, 0}, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    // s = (5+0.5·300, −4+0.5·(−200), 0.2+0.5·0.4) = (155, −104, 0.4).
    // s_N=155>ε ⇒ +20 ; s_E=−104<−ε ⇒ −20 ; s_D=0.4 (== ε, not > ε) ⇒ off.
    const Vector3 y = r_t - r_m;
    const Vector3 y_dot = Vector3{0, 0, 0} - v_m;
    const Vector3 s = y_dot + cfg.lambda * y;
    for (int i = 0; i < 3; ++i) {
        const Scalar expect = (s(i) > cfg.epsilon)    ? cfg.U_max
                              : (s(i) < -cfg.epsilon) ? -cfg.U_max
                                                      : Scalar{0};
        EXPECT_DOUBLE_EQ(a(i), expect)
            << "axis " << i << " switching law (Wertz §18.6), s=" << s(i);
    }
    EXPECT_DOUBLE_EQ(a(0), +cfg.U_max);
    EXPECT_DOUBLE_EQ(a(1), -cfg.U_max);
    EXPECT_DOUBLE_EQ(a(2), 0.0);  // inside the ε dead-zone
}

// ===========================================================================
// 6. Sliding-Mode Guidance — Slotine & Li 1991 ch.7 / Yanushevsky ch.7.
//    Boundary-layer reaching law on the sliding surface s = ω_LOS:
//    a = K·(sat(ω_LOS/Φ) × R̂). Outside the layer (|ω|>Φ) it saturates to the
//    fixed-gain reaching command K·(sign(ω)×R̂); inside it is linear (K/Φ)(ω×R̂).
// ===========================================================================
TEST(GuidanceBaselines, SlidingMode_InsideBoundaryLayer_Linear) {
    SlidingModeGuidanceConfig cfg;  // K=50, Φ=0.05
    cfg.accel_cmd_max = kNoSat;
    SlidingModeGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);  // |ω_LOS| ≈ 0.0226 < Φ=0.05 ⇒ inside layer
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    const Vector3 R = kRt - kRm;
    const Scalar R_mag = R.norm();
    const Vector3 R_hat = R / R_mag;
    const Vector3 omega_LOS = R.cross(kVt - kVm) / (R_mag * R_mag);
    ASSERT_LT(std::abs(omega_LOS(2)), cfg.Phi) << "scenario must be inside layer";
    // Inside the layer sat(x/Φ)=x/Φ ⇒ a = (K/Φ)·(ω_LOS × R̂).
    const Vector3 a_smc = (cfg.K / cfg.Phi) * omega_LOS.cross(R_hat);
    EXPECT_NEAR(a(0), a_smc(0), 1e-6 * (1.0 + std::abs(a_smc(0))));
    EXPECT_NEAR(a(1), a_smc(1), 1e-6 * (1.0 + std::abs(a_smc(1))));
    EXPECT_NEAR(a(2), a_smc(2), 1e-6 * (1.0 + std::abs(a_smc(2))));
}

TEST(GuidanceBaselines, SlidingMode_OutsideBoundaryLayer_Saturates) {
    SlidingModeGuidanceConfig cfg;  // K=50, Φ=0.05
    cfg.accel_cmd_max = kNoSat;
    SlidingModeGuidance law(cfg);

    // Short range + large crossrange ⇒ |ω_LOS| = 0.24 > Φ ⇒ outside layer.
    const Vector3 r_t{2000, 1500, -1000};
    auto nav = makeNav(kRm, kVm);
    auto tgt = makeTarget(r_t, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    const Vector3 R = r_t - kRm;
    const Scalar R_mag = R.norm();
    const Vector3 R_hat = R / R_mag;
    const Vector3 omega_LOS = R.cross(kVt - kVm) / (R_mag * R_mag);
    ASSERT_GT(std::abs(omega_LOS(2)), cfg.Phi) << "scenario must be outside layer";
    // Outside the layer sat(x/Φ)=sign(x) ⇒ a = K·(sign(ω_LOS) × R̂).
    Vector3 sgn = Vector3::Zero();
    for (int i = 0; i < 3; ++i)
        sgn(i) = (omega_LOS(i) > 0) ? 1.0 : (omega_LOS(i) < 0) ? -1.0 : 0.0;
    const Vector3 a_smc = cfg.K * sgn.cross(R_hat);
    EXPECT_NEAR(a(0), a_smc(0), 1e-6 * (1.0 + std::abs(a_smc(0))));
    EXPECT_NEAR(a(1), a_smc(1), 1e-6 * (1.0 + std::abs(a_smc(1))));
    EXPECT_NEAR(a(2), a_smc(2), 1e-6 * (1.0 + std::abs(a_smc(2))));
    EXPECT_NEAR(a.norm(), cfg.K, 1e-6 * cfg.K)
        << "outside the boundary layer the reaching command magnitude is K";
}

// ===========================================================================
// 7. Integrated Guidance & Control — Shtessel et al. 2009 ch.5. With no state-
//    feedback gain supplied (K_igc empty) the translational channel reduces to
//    classical PN(N) — the documented IGC fallback. With a K_igc the angular
//    channel is the state feedback u = −K·x_aug.
// ===========================================================================
TEST(GuidanceBaselines, Igc_PnFallback_ReducesToClassicalPn) {
    IgcConfig cfg;  // K_igc empty ⇒ PN fallback, N=4
    cfg.accel_cmd_max = kNoSat;
    IgcGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const Vector3 a = cmd(law.compute(nav, tgt, kTerminalPhase));

    const Vector3 a_pn = classicalPn(kRm, kVm, kRt, kVt, cfg.N);
    EXPECT_NEAR(a(0), a_pn(0), 1e-6 * (1.0 + std::abs(a_pn(0))));
    EXPECT_NEAR(a(1), a_pn(1), 1e-6 * (1.0 + std::abs(a_pn(1))));
    EXPECT_NEAR(a(2), a_pn(2), 1e-6 * (1.0 + std::abs(a_pn(2))))
        << "IGC without state feedback must reduce to classical PN (Shtessel)";
}

TEST(GuidanceBaselines, Igc_StateFeedback_AppliesNegativeKx) {
    IgcConfig cfg;
    cfg.accel_cmd_max = kNoSat;
    cfg.angular_accel_max = 1e6;
    // Diagonal-ish 3×6 gain so u = −K·x_aug is easy to verify independently.
    cfg.K_igc = Eigen::MatrixXd::Zero(3, 6);
    cfg.K_igc(0, 0) = 2.0;  // yaw-axis ← ω_LOS yaw
    cfg.K_igc(1, 1) = 3.0;  // pitch-axis ← ω_LOS pitch
    cfg.K_igc(2, 2) = 1.0;  // ← crossrange east
    IgcGuidance law(cfg);

    auto nav = makeNav(kRm, kVm);
    auto tgt = makeTarget(kRt, kVt, /*moving=*/false);
    const GuidanceCmd c = law.compute(nav, tgt, kTerminalPhase);

    // Rebuild x_aug exactly as the law does, then u = −K·x_aug.
    const Vector3 R = kRt - kRm;
    const Scalar R_mag = R.norm();
    const Vector3 omega_LOS = R.cross(kVt - kVm) / (R_mag * R_mag);
    const Scalar v_norm = kVm.norm();
    const Vector3 v_hat = kVm / v_norm;
    const Vector3 R_xrange = R - R.dot(v_hat) * v_hat;
    Eigen::VectorXd x_aug(6);
    x_aug << omega_LOS(2), omega_LOS(1), R_xrange(1), R_xrange(2), 0.0, 0.0;
    const Eigen::VectorXd u = -cfg.K_igc * x_aug;
    ASSERT_TRUE(c.has_angular_accel_cmd);
    EXPECT_NEAR(c.angular_accel_cmd_body(0), u(0), 1e-6 * (1.0 + std::abs(u(0))));
    EXPECT_NEAR(c.angular_accel_cmd_body(1), u(1), 1e-6 * (1.0 + std::abs(u(1))));
    EXPECT_NEAR(c.angular_accel_cmd_body(2), u(2), 1e-6 * (1.0 + std::abs(u(2))));
}

// ===========================================================================
// Reproducibility (Rule #20 / #29 essential #9) — no RNG, no wall clock.
// ===========================================================================
TEST(GuidanceBaselines, Deterministic_SameInputsSameOutputs) {
    OptimalPnConfig cfg;
    cfg.accel_cmd_max = kNoSat;
    OptimalPnGuidance a(cfg), b(cfg);
    auto nav = makeNav(kRm, kVm);
    auto tgt = makeTarget(kRt, kVt, false);
    const Vector3 ca = cmd(a.compute(nav, tgt, kTerminalPhase));
    const Vector3 cb = cmd(b.compute(nav, tgt, kTerminalPhase));
    EXPECT_EQ(ca(0), cb(0));
    EXPECT_EQ(ca(1), cb(1));
    EXPECT_EQ(ca(2), cb(2));
}
