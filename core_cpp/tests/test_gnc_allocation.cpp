// SPDX-License-Identifier: Apache-2.0
// test_gnc_allocation.cpp — GoogleTest unit tests for actuator allocators.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/gnc/allocation.hpp"

using namespace jihad;
using namespace jihad::gnc;

namespace {
NavState make_nav(Scalar speed = 100.0, Scalar thrust = 5000.0) {
    NavState n;
    n.vel_ned = Vector3(speed, 0.0, 0.0);
    n.thrust = thrust;
    n.flight_phase = 5;
    return n;
}
ControlCmd make_ctrl(Vector3 M) {
    ControlCmd c;
    c.moment_body = M;
    return c;
}
}  // namespace

// ===========================================================================
// Mixing utilities
// ===========================================================================
TEST(Mixing, ForwardInverseRoundtrip_X) {
    Vector4 fins(0.05, -0.03, 0.04, -0.02);
    auto v = forward_mix(fins, FinLayout::X);
    Vector4 out = inverse_mix(v.delta_pitch, v.delta_yaw, v.delta_roll, FinLayout::X);
    // The pseudo-inverse ensures roundtrip recovers the input pattern *only*
    // if it lies in the column space of the mixer.  For arbitrary inputs we
    // test the projection: forward(inverse(forward(f))) = forward(f).
    auto v2 = forward_mix(out, FinLayout::X);
    EXPECT_NEAR(v2.delta_pitch, v.delta_pitch, 1e-12);
    EXPECT_NEAR(v2.delta_yaw, v.delta_yaw, 1e-12);
    EXPECT_NEAR(v2.delta_roll, v.delta_roll, 1e-12);
}

TEST(Mixing, ForwardInverseRoundtrip_Plus) {
    auto out = inverse_mix(0.05, 0.03, 0.02, FinLayout::Plus);
    auto v = forward_mix(out, FinLayout::Plus);
    EXPECT_NEAR(v.delta_pitch, 0.05, 1e-12);
    EXPECT_NEAR(v.delta_yaw, 0.03, 1e-12);
    EXPECT_NEAR(v.delta_roll, 0.02, 1e-12);
}

TEST(Mixing, MomentToVirtualDeflectionsZeroQ) {
    auto v = moments_to_virtual_deflections(Vector3(1.0, 1.0, 1.0), 0.0, 0.01,
                                              0.1, 0.05, 0.05, 1.0);
    EXPECT_DOUBLE_EQ(v.delta_pitch, 0.0);
    EXPECT_DOUBLE_EQ(v.delta_yaw, 0.0);
    EXPECT_DOUBLE_EQ(v.delta_roll, 0.0);
}

TEST(Mixing, MomentToVirtualDeflectionsLinear) {
    // M_pitch = q*S*D*Cm_d * delta_pitch  →  delta_pitch = M_pitch/(qSDCm_d)
    const Scalar q = 1000.0, S = 0.01, D = 0.1, Cmd = 0.05;
    auto v = moments_to_virtual_deflections(Vector3(0.0, 5.0, 0.0), q, S, D,
                                              Cmd, 0.05, 1.0);
    const Scalar expected = 5.0 / (q * S * D * Cmd);
    EXPECT_NEAR(v.delta_pitch, expected, 1e-12);
}

// ===========================================================================
// BallisticPassthroughAllocator
// ===========================================================================
TEST(Allocator, BallisticPassthrough_ReturnsFixed) {
    Vector4 fixed(0.01, -0.02, 0.03, -0.01);
    BallisticPassthroughAllocator a(fixed);
    auto out = a.allocate(make_ctrl(Vector3(100.0, 0.0, 0.0)), make_nav());
    EXPECT_TRUE(out.fin_deflections.isApprox(fixed));
    EXPECT_TRUE(out.tvc_gimbal.isApprox(Eigen::Matrix<Scalar, 2, 1>::Zero()));
}

// ===========================================================================
// FinAllocator
// ===========================================================================
TEST(Allocator, Fin_BelowQDynFloor_ZerosOutput) {
    FinAllocatorParams p;
    p.q_dyn_floor = 1e6;  // impossibly high
    FinAllocator a(p);
    auto out = a.allocate(make_ctrl(Vector3(1.0, 1.0, 1.0)), make_nav(10.0));
    EXPECT_TRUE(out.fin_deflections.isApprox(Vector4::Zero()));
}

TEST(Allocator, Fin_PitchOnlyMoment_X) {
    FinAllocatorParams p;
    p.layout = FinLayout::X;
    p.location = FinLocation::Tail;
    p.q_dyn_floor = 1.0;
    FinAllocator a(p);
    NavState n = make_nav(100.0);
    // Pure pitch moment My = 5 N·m → delta_pitch >0
    auto out = a.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), n);
    // X layout pitch: f1 = -dp, f2 = -dp, f3 = +dp, f4 = +dp
    EXPECT_LT(out.fin_deflections(0), 0.0);
    EXPECT_LT(out.fin_deflections(1), 0.0);
    EXPECT_GT(out.fin_deflections(2), 0.0);
    EXPECT_GT(out.fin_deflections(3), 0.0);
}

TEST(Allocator, Fin_LocationDoesNotFlipSignedPitchDerivative) {
    FinAllocatorParams p_tail;
    p_tail.q_dyn_floor = 1.0;
    FinAllocator tail(p_tail);

    FinAllocatorParams p_canard;
    p_canard.location = FinLocation::Canard;
    p_canard.q_dyn_floor = 1.0;
    FinAllocator canard(p_canard);

    NavState n = make_nav(100.0);
    Vector3 M(0.0, 5.0, 0.0);
    auto out_tail = tail.allocate(make_ctrl(M), n);
    auto out_canard = canard.allocate(make_ctrl(M), n);
    EXPECT_TRUE(out_canard.fin_deflections.isApprox(out_tail.fin_deflections, 1e-12));
}

TEST(Allocator, Fin_Saturates) {
    FinAllocatorParams p;
    p.q_dyn_floor = 1.0;
    p.delta_max = Vector4::Constant(0.05);
    p.delta_min = -p.delta_max;
    FinAllocator a(p);
    auto out = a.allocate(make_ctrl(Vector3(1000.0, 0.0, 0.0)), make_nav(200.0));
    for (int i = 0; i < 4; ++i) {
        EXPECT_LE(out.fin_deflections(i), 0.05 + 1e-12);
        EXPECT_GE(out.fin_deflections(i), -0.05 - 1e-12);
    }
}

// ===========================================================================
// TVCAllocator
// ===========================================================================
TEST(Allocator, TVC_BelowThrustFloor_ZerosOutput) {
    TVCAllocator a({0.5, 0.1, 1000.0});
    auto out = a.allocate(make_ctrl(Vector3(0.0, 5.0, 5.0)), make_nav(10.0, 50.0));
    EXPECT_TRUE(out.tvc_gimbal.isApprox(Eigen::Matrix<Scalar, 2, 1>::Zero()));
}

TEST(Allocator, TVC_LinearGimbal) {
    TVCAllocator a({0.5, 0.5, 50.0});
    NavState n = make_nav(0.0, 1000.0);
    auto out = a.allocate(make_ctrl(Vector3(0.0, 100.0, 50.0)), n);
    // theta_y = M_pitch / (T*L) = 100 / (1000*0.5) = 0.2 rad
    EXPECT_NEAR(out.tvc_gimbal(0), 0.2, 1e-12);
    EXPECT_NEAR(out.tvc_gimbal(1), 0.1, 1e-12);
}

// ===========================================================================
// RCSAllocator
// ===========================================================================
TEST(Allocator, RCS_RejectsNonSix) {
    RCSAllocatorParams p;
    p.n_thrusters = 4;
    EXPECT_THROW(RCSAllocator{p}, std::invalid_argument);
}

TEST(Allocator, RCS_DeadbandSilent) {
    RCSAllocator a({6, 5.0, 1.0});  // deadband = 1.0
    auto out = a.allocate(make_ctrl(Vector3(0.5, 0.0, 0.0)), make_nav());
    EXPECT_TRUE(out.rcs_pulses.isZero());
}

TEST(Allocator, RCS_FiresPositiveAxis) {
    RCSAllocator a({6, 10.0, 0.1});
    auto out = a.allocate(make_ctrl(Vector3(5.0, 0.0, 0.0)), make_nav());
    EXPECT_NEAR(out.rcs_pulses(0), 0.5, 1e-12);  // +Mx thruster, 50% duty
    EXPECT_DOUBLE_EQ(out.rcs_pulses(1), 0.0);
}

// ===========================================================================
// BlendedAllocator
// ===========================================================================
TEST(Allocator, Blended_HighQUsesFins) {
    auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
    auto tvc = std::make_shared<TVCAllocator>(TVCAllocatorParams{});
    BlendedAllocator b(fin, tvc, nullptr, {100.0, 1000.0});

    auto out = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), make_nav(200.0));
    // High q_dyn → fins active, tvc silent
    EXPECT_GT(out.fin_deflections.norm(), 0.0);
    EXPECT_DOUBLE_EQ(out.meta["w_fin"], 1.0);
}

TEST(Allocator, Blended_LowQUsesTVC) {
    auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
    auto tvc = std::make_shared<TVCAllocator>(TVCAllocatorParams{0.5, 0.5, 50.0});
    BlendedAllocator b(fin, tvc, nullptr, {100.0, 1000.0});

    NavState n = make_nav(5.0, 1000.0);  // q_dyn ≈ 15 Pa < 100 Pa
    auto out = b.allocate(make_ctrl(Vector3(0.0, 100.0, 0.0)), n);
    EXPECT_DOUBLE_EQ(out.meta["w_fin"], 0.0);
    EXPECT_GT(std::abs(out.tvc_gimbal(0)), 0.0);  // TVC active
}

// ===========================================================================
// F-CPP-6 (J-GNC-STRUCT.1, Rule #37 input-derived physics + Rule #99 input
// influence) — allocator dynamic pressure derives from ISA density AT
// ALTITUDE, not a fixed sea-level ρ=1.225. Pins the unchanged sea-level
// contract AND the new altitude influence (the old constant over-stated q
// and therefore fin control authority in thin air). Reuses the canonical
// derive_scheduler_air_data helper the 2-D gain schedulers use (Rule #23).
// ===========================================================================
// `FinAllocator::estimate_q_dyn` is private; the BlendedAllocator exposes the
// derived q via `out.meta["q_dyn"]` (allocation.cpp) — the public observable we
// pin the F-CPP-6 behaviour through.
namespace {
BlendedAllocator make_blended() {
    auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
    auto tvc = std::make_shared<TVCAllocator>(TVCAllocatorParams{});
    return BlendedAllocator(fin, tvc, nullptr, {100.0, 1000.0});
}
}  // namespace

TEST(Allocator, BlendedQDyn_SeaLevelBitExactLegacy) {
    // At h=0, ρ_isa = 1.225·exp(0) = 1.225 → q identical to the old fixed
    // formula. Ground-level runs are bit-exact (Rule #20 — no regression).
    BlendedAllocator b = make_blended();
    NavState n = make_nav(200.0);
    n.alt = 0.0;
    auto out = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), n);
    const Scalar expected = 0.5 * 1.225 * 200.0 * 200.0;
    EXPECT_DOUBLE_EQ(out.meta["q_dyn"], expected);
}

TEST(Allocator, BlendedQDyn_FallsWithAltitude) {
    // Same speed, higher altitude → lower ρ → lower q. THIS is the F-CPP-6
    // fix: the old constant ρ kept q (and fin authority) pinned at the
    // sea-level value regardless of altitude (Rule #37 violation — the
    // differential proof per Rule #99 that the altitude input now matters).
    BlendedAllocator b = make_blended();
    NavState sea = make_nav(300.0);
    sea.alt = 0.0;
    NavState high = make_nav(300.0);
    high.alt = 15000.0;
    auto out_sea = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), sea);
    auto out_high = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), high);
    const Scalar q_sea = out_sea.meta["q_dyn"];
    const Scalar q_high = out_high.meta["q_dyn"];
    EXPECT_GT(q_sea, 0.0);
    EXPECT_LT(q_high, q_sea);  // density falls ⇒ q falls (the whole point)
    // 15 km: ρ_isa = 1.225·exp(−15000/8500) ≈ 0.211 kg/m³ (~17% of sea level).
    const Scalar rho_high = 1.225 * std::exp(-15000.0 / 8500.0);
    EXPECT_NEAR(q_high, 0.5 * rho_high * 300.0 * 300.0, 1e-6);
}

TEST(Allocator, BlendedQDyn_NonFiniteNavReturnsZero) {
    // Rule #12 adversarial-safe: a poisoned (NaN-altitude) NavState yields
    // q=0 (the canonical helper short-circuits), never a NaN that would
    // propagate into the fin/TVC blend weight.
    BlendedAllocator b = make_blended();
    NavState bad = make_nav(200.0);
    bad.alt = std::numeric_limits<Scalar>::quiet_NaN();
    auto out = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), bad);
    EXPECT_DOUBLE_EQ(out.meta["q_dyn"], 0.0);
}

// ===========================================================================
// J-ATM-UNIFY.3 — when the runner has populated NavState.air_data from the
// physics AtmosphereModel (Phase 2; default ON since Phase 6),
// the allocator's q̄ comes from that profile block via the SAME
// derive_scheduler_air_data choke point — NOT the controller-local exp
// scale-height fit. Pins the Rule #108 single-source realisation: the
// allocator schedules against the density the airframe actually flies in.
// The block carries a q̄ deliberately different from what exp would give for
// this nav.alt/speed, so the test fails if the fast path is ever removed.
// ===========================================================================
TEST(Allocator, BlendedQDyn_ReadsValidAirDataBlock) {
    BlendedAllocator b = make_blended();
    NavState n = make_nav(300.0);
    n.alt = 15000.0;  // the exp fallback would give ~0.211·½·300² here
    n.air_data.valid = true;
    n.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    n.air_data.mach = 1.0;
    n.air_data.altitude_msl_m = 15000.0;
    n.air_data.q_dynamic_pa = 40000.0;  // profile ρ (distinct from exp@15 km)
    auto out = b.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), n);
    // The allocator scheduled from the authoritative block, not the formula.
    EXPECT_DOUBLE_EQ(out.meta["q_dyn"], 40000.0);
    // Prove it differs from the legacy exp value for the same nav — otherwise
    // the assertion could pass even with the fast path absent.
    const Scalar exp_q =
        0.5 * 1.225 * std::exp(-15000.0 / 8500.0) * 300.0 * 300.0;
    EXPECT_NE(out.meta["q_dyn"], exp_q);
}

// ===========================================================================
// PhaseDrivenAllocator
// ===========================================================================
TEST(Allocator, PhaseDriven_RoutesByPhase) {
    auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
    auto pass = std::make_shared<BallisticPassthroughAllocator>(Vector4::Zero());
    std::vector<AllocatorPhaseRange> sched = {{5, 10, fin}};
    PhaseDrivenAllocator a(sched, pass);

    NavState n = make_nav(200.0);
    n.flight_phase = 6;
    auto out = a.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), n);
    EXPECT_GT(out.fin_deflections.norm(), 0.0);  // FinAllocator active
    EXPECT_DOUBLE_EQ(out.meta["phase"], 6.0);

    n.flight_phase = 0;
    auto out2 = a.allocate(make_ctrl(Vector3(0.0, 5.0, 0.0)), n);
    EXPECT_TRUE(out2.fin_deflections.isApprox(Vector4::Zero()));  // fallback
}
