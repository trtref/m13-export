// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_cpa_miss.cpp — ClosedLoopRunner closest-point-of-approach
// (CPA) miss-distance tracker (Zarchan Ch.2/Ch.3, MAJOR-2 closure).
//
// The production 6-DOF run cannot terminate at CPA like Zarchan's 2-D sim, so
// the runner resolves the analytic sub-step CPA at the closing→receding
// transition. These tests lock:
//
//   1. Provenance (Rule #36) — no target ⇒ miss unavailable (NaN), never a
//      fabricated value; with a target ⇒ has_target true + min_range tracked.
//   2. Wiring correctness — the online tracker matches an independent offline
//      recomputation from the same snapshots (the absolute Zarchan formula is
//      anchored separately by the pn_engagement_2d baseline, Rule #19).
//   2b. Sign convention (Zarchan Ch.3) — the signed vertical miss is positive
//      when the target is above the missile at CPA, negative when below; it is
//      never collapsed to a magnitude.
//   3. Terminal accuracy — the analytic CPA is never worse than the coarse
//      per-tick sampled minimum (the property step-refinement would buy us,
//      obtained here without perturbing the fixed RK4 step — Rule #20).
//   4. Determinism (Rule #20) — two identical runs ⇒ bit-identical miss.
//   5. Adversarial (Rule #12) — a NaN target leaves the miss unavailable and
//      never crashes / never reports a bogus finite intercept.
//
// @req SR-CTL-TB-MISS-001 SR-GUI-CPA-001 Rule #12 Rule #20 Rule #36

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <memory>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

// Ballistic passthrough chain — the trajectory is driven purely by the
// simulator physics so the CPA geometry is whatever the 6-DOF produces; the
// tracker is validated against that truth, not against an idealised path.
struct MissFixture {
    DefaultSimBundle bundle;
    std::shared_ptr<gnc::TruthNavigation> nav;
    std::shared_ptr<gnc::PassthroughGuidance> guidance;
    std::shared_ptr<gnc::PassthroughAutopilot> autopilot;
    std::shared_ptr<gnc::BallisticPassthroughAllocator> allocator;

    explicit MissFixture(SimConfig cfg = {}) : bundle(build_default_simulator(cfg)) {
        nav = std::make_shared<gnc::TruthNavigation>();
        guidance = std::make_shared<gnc::PassthroughGuidance>();
        autopilot = std::make_shared<gnc::PassthroughAutopilot>();
        allocator =
            std::make_shared<gnc::BallisticPassthroughAllocator>(Vector4::Zero());
        reset_ic();
    }

    void reset_ic() {
        // Lift-off straight up at 50 m/s (NED z = down ⇒ -50 is upward).
        bundle.simulator->initialize(Vector3::Zero(), Vector3(0.0, 0.0, -50.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    }

    static gnc::TargetState static_target(Scalar n, Scalar e, Scalar d) {
        gnc::TargetState t;
        t.has_pos_ned_launch = true;
        t.pos_ned_launch = gnc::StoredVec3(n, e, d);
        t.vel_ned = gnc::StoredVec3::Zero();
        t.moving = false;
        return t;
    }
};

struct ProbeNavigation final : gnc::NavigationBackend {
    gnc::NavState update(Scalar, const gnc::SimSnapshot&) override {
        return {};
    }
    bool has_wired_imu() const noexcept { return imu_ != nullptr; }
};

}  // namespace

// =====================================================================
// 1. Provenance (Rule #36)
// =====================================================================

TEST(ClosedLoopCpaMiss, NoTargetReportsUnavailable) {
    MissFixture fix;
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator);
    runner.run();

    const auto& m = runner.engagement_miss();
    EXPECT_FALSE(m.has_target);
    EXPECT_FALSE(m.intercepted);
    EXPECT_TRUE(std::isnan(m.miss_distance_m));  // never a fabricated number
    EXPECT_TRUE(std::isinf(m.min_range_m));
}

TEST(ClosedLoopCpaMiss, WithTargetTracksRange) {
    MissFixture fix;
    auto tgt = MissFixture::static_target(0.0, 0.0, -30.0);  // 30 m overhead
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();

    const auto& m = runner.engagement_miss();
    EXPECT_TRUE(m.has_target);
    EXPECT_TRUE(std::isfinite(m.min_range_m));
    EXPECT_GE(m.min_range_m, 0.0);
}

// =====================================================================
// 2. Wiring correctness — online tracker == offline recomputation
//    (absolute formula vs Zarchan is anchored by pn_engagement_2d baseline)
// =====================================================================

TEST(ClosedLoopCpaMiss, OnlineMatchesOfflineRecompute) {
    MissFixture fix;
    const auto tgt = MissFixture::static_target(5.0, 0.0, -30.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);

    const Scalar dt = fix.bundle.simulator->config().dt;
    const Vector3 tgt_pos(tgt.pos_ned_launch);

    // Offline mirror of update_cpa_ (same math, independent code path).
    bool off_was_closing = false;
    bool off_intercept = false;
    Scalar off_miss = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar off_vert = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar off_min = std::numeric_limits<Scalar>::infinity();

    while (true) {
        // Sample BEFORE step() — identical to the runner's top-of-step sample.
        const gnc::SimSnapshot snap = to_gnc_snapshot(fix.bundle.simulator->snapshot());
        const Vector3 R = tgt_pos - Vector3(snap.position);
        const Vector3 Vrel = Vector3::Zero() - Vector3(snap.velocity);
        const Scalar range = R.norm();
        if (std::isfinite(range) && range < off_min) off_min = range;
        const Scalar inv = (range > Scalar{1e-6}) ? Scalar{1} / range : Scalar{0};
        const Scalar vc = -R.dot(Vrel) * inv;
        if (std::isfinite(vc) && vc > Scalar{0}) off_was_closing = true;
        if (!off_intercept && off_was_closing) {
            const Scalar vrel2 = Vrel.squaredNorm();
            if (std::isfinite(vrel2) && vrel2 >= Scalar{1e-12}) {
                const Scalar tcpa = -R.dot(Vrel) / vrel2;
                if (std::isfinite(tcpa) && tcpa >= Scalar{0} && tcpa <= dt) {
                    const Vector3 off = R + Vrel * tcpa;
                    const Scalar mm = off.norm();
                    if (std::isfinite(mm)) {
                        off_miss = mm;
                        off_vert = -off.z();  // +up (Zarchan Ch.3 sign)
                        off_intercept = true;
                    }
                }
            }
        }
        if (!runner.step()) break;
    }

    const auto& m = runner.engagement_miss();
    EXPECT_EQ(m.intercepted, off_intercept);
    EXPECT_NEAR(m.min_range_m, off_min, 1e-6);
    if (off_intercept) {
        ASSERT_TRUE(m.intercepted);
        EXPECT_NEAR(m.miss_distance_m, off_miss, 1e-6);
        // The signed vertical miss must match the independent recomputation
        // exactly (Zarchan Ch.3 — the sign is carried, not discarded).
        EXPECT_NEAR(m.miss_vertical_m, off_vert, 1e-6);
    }
}

// =====================================================================
// 2b. Sign convention (Zarchan Ch.3) — positive miss ⇒ target above the
//     missile, negative ⇒ below. The signed vertical component must carry
//     this, never collapse to a magnitude.
// =====================================================================

TEST(ClosedLoopCpaMiss, SignedVerticalMissPositiveWhenTargetAbove) {
    MissFixture fix;
    // Level northward flight at 5000 m; identity quaternion ⇒ body-x = North =
    // velocity ⇒ ~0 AoA, clean arc. Gravity drop over the short closing window
    // (~1-3 s to the down-range station) is << the 300 m vertical separation,
    // so the target stays robustly ABOVE the missile through CPA.
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(500.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    const auto tgt = MissFixture::static_target(500.0, 0.0, -5300.0);  // +300 m up
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();

    const auto& m = runner.engagement_miss();
    ASSERT_TRUE(m.intercepted);
    EXPECT_GT(m.miss_vertical_m, 0.0);  // target above ⇒ positive (Ch.3)
    EXPECT_TRUE(std::isfinite(m.miss_vertical_m));
    // |signed vertical| can never exceed the total CPA magnitude.
    EXPECT_LE(std::abs(m.miss_vertical_m), m.miss_distance_m + 1e-6);
}

TEST(ClosedLoopCpaMiss, SignedVerticalMissNegativeWhenTargetBelow) {
    MissFixture fix;
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(500.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    const auto tgt = MissFixture::static_target(500.0, 0.0, -4700.0);  // -300 m down
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();

    const auto& m = runner.engagement_miss();
    ASSERT_TRUE(m.intercepted);
    EXPECT_LT(m.miss_vertical_m, 0.0);  // target below ⇒ negative (Ch.3)
    EXPECT_LE(std::abs(m.miss_vertical_m), m.miss_distance_m + 1e-6);
}

// =====================================================================
// 3. Terminal accuracy — analytic CPA never worse than the coarse sample
// =====================================================================

TEST(ClosedLoopCpaMiss, AnalyticNotWorseThanSampledMinimum) {
    MissFixture fix;
    const auto tgt = MissFixture::static_target(3.0, 0.0, -25.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();

    const auto& m = runner.engagement_miss();
    if (m.intercepted) {
        // The analytic crossing miss is the true closest approach; the per-tick
        // sampled minimum can only be ≥ it (the true CPA lies between samples).
        EXPECT_LE(m.miss_distance_m, m.min_range_m + 1e-6);
        EXPECT_GE(m.miss_distance_m, 0.0);
        EXPECT_TRUE(std::isfinite(m.time_of_cpa_s));
        // Signed vertical miss resolved alongside the magnitude (Ch.3).
        EXPECT_TRUE(std::isfinite(m.miss_vertical_m));
        EXPECT_LE(std::abs(m.miss_vertical_m), m.miss_distance_m + 1e-6);
    }
}

// =====================================================================
// 4. Determinism (Rule #20)
// =====================================================================

TEST(ClosedLoopCpaMiss, DeterministicAcrossRuns) {
    const auto tgt = MissFixture::static_target(5.0, 2.0, -30.0);

    MissFixture fa;
    ClosedLoopRunner ra(*fa.bundle.simulator, fa.nav, fa.guidance, fa.autopilot,
                        fa.allocator, tgt);
    ra.run();

    MissFixture fb;
    ClosedLoopRunner rb(*fb.bundle.simulator, fb.nav, fb.guidance, fb.autopilot,
                        fb.allocator, tgt);
    rb.run();

    const auto& a = ra.engagement_miss();
    const auto& b = rb.engagement_miss();
    EXPECT_EQ(a.intercepted, b.intercepted);
    // Bit-identical (==), not approximate — deterministic guarantee.
    EXPECT_EQ(a.min_range_m, b.min_range_m);
    if (a.intercepted && b.intercepted) {
        EXPECT_EQ(a.miss_distance_m, b.miss_distance_m);
        EXPECT_EQ(a.miss_vertical_m, b.miss_vertical_m);  // signed, bit-identical
        EXPECT_EQ(a.time_of_cpa_s, b.time_of_cpa_s);
    }
}

// =====================================================================
// 5. Adversarial (Rule #12) — NaN target stays unavailable, never crashes
// =====================================================================

TEST(ClosedLoopCpaMiss, NaNTargetStaysUnavailable) {
    MissFixture fix;
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    auto tgt = MissFixture::static_target(nan, nan, nan);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();  // must not throw / trap

    const auto& m = runner.engagement_miss();
    EXPECT_TRUE(m.has_target);
    EXPECT_FALSE(m.intercepted);                 // no bogus finite intercept
    EXPECT_TRUE(std::isnan(m.miss_distance_m));   // unavailable, not fabricated
    EXPECT_TRUE(std::isnan(m.miss_vertical_m));   // signed miss also unavailable
    EXPECT_TRUE(std::isinf(m.min_range_m));        // NaN range never updated min
}

TEST(ClosedLoopCpaMiss, ResetClearsMiss) {
    MissFixture fix;
    const auto tgt = MissFixture::static_target(5.0, 0.0, -30.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    runner.run();
    runner.reset_counters();

    const auto& m = runner.engagement_miss();
    EXPECT_FALSE(m.intercepted);
    EXPECT_TRUE(std::isnan(m.miss_distance_m));
    EXPECT_TRUE(std::isnan(m.miss_vertical_m));
    EXPECT_TRUE(std::isinf(m.min_range_m));
}

// =====================================================================
// 6. MAJOR-C — curved / fast-crossing CPA: the cubic-Hermite bracket recovers
//    the sub-step closest approach the single-tick linear capture misses, far
//    below the coarse per-tick min_range (Zarchan Ch.3 §"good to V_c·Δt").
// =====================================================================
namespace {
// A hard-maneuvering target produces curved relative motion; with a coarse step
// the closing→receding crossing falls between samples and the linear single-tick
// capture cannot land t_cpa ∈ [0,dt] — the case the bracket fallback fixes.
gnc::TargetState maneuvering_target(Scalar n, Scalar e, Scalar d, Vector3 vel,
                                    Vector3 accel) {
    gnc::TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = gnc::StoredVec3(n, e, d);
    t.vel_ned = gnc::StoredVec3(vel(0), vel(1), vel(2));
    t.accel_ned = gnc::StoredVec3(accel(0), accel(1), accel(2));
    t.moving = true;
    return t;
}
}  // namespace

TEST(ClosedLoopCpaMiss, BracketRecoversCurvedCpa) {
    // The linear single-tick capture is robust for physical (near-straight)
    // relative motion. It only MISSES under strong closure curvature within one
    // step: when the linear t_cpa at the last closing sample overshoots dt yet
    // the real CPA lands inside the step. This needs a coarse step + a hard-
    // maneuvering threat — exercised here to prove the runner falls back to the
    // accurate cubic bracket instead of the coarse per-tick min (MAJOR-C). The
    // bracket MATH itself is proven exactly in test_cpa_bracket.
    SimConfig cfg;
    cfg.dt = 0.1;  // max-envelope step ⇒ the curved crossing slips the [0,dt] window
    MissFixture fix(cfg);
    // Near-static missile at 5 km: the engagement curvature comes from the
    // maneuvering threat, not the missile (gravity drop over ~0.1 s is < 1 cm).
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0), Vector3::Zero(),
                                     Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    // Threat 72 m ahead, 8 m lateral, diving in at 600 m/s and ACCELERATING hard
    // (−4500 m/s² ≈ 450 g) along the closing axis. Linear t_cpa(t=0) = 0.12 s >
    // dt (primary skips); real CPA ≈ 0.09 s (inside the first step) ⇒ next sample
    // is already receding ⇒ the bracket must recover the ~8 m miss.
    const auto tgt = maneuvering_target(
        72.0, 8.0, -5000.0,
        /*vel=*/Vector3(-600.0, 0.0, 0.0),
        /*accel=*/Vector3(-4500.0, 0.0, 0.0));
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, tgt);
    for (int i = 0; i < 40; ++i) {
        if (!runner.step()) break;
    }

    const auto& m = runner.engagement_miss();
    ASSERT_TRUE(m.has_target);
    ASSERT_TRUE(m.intercepted);              // a CPA was resolved (not just min)
    ASSERT_TRUE(runner.cpa_from_bracket());  // via the bracket fallback, not linear
    EXPECT_TRUE(std::isfinite(m.miss_distance_m));
    EXPECT_GE(m.miss_distance_m, 0.0);
    // The whole point of MAJOR-C: the bracket beats the coarse per-tick min.
    EXPECT_LT(m.miss_distance_m, m.min_range_m - 1.0);
    // The recovered miss is the true ~8 m lateral offset (not the coarse min).
    EXPECT_NEAR(m.miss_distance_m, 8.0, 1.5);
    EXPECT_TRUE(std::isfinite(m.miss_vertical_m));
    EXPECT_LE(std::abs(m.miss_vertical_m), m.miss_distance_m + 1e-6);
}

// =====================================================================
// 7. MAJOR-D — the target ACCELERATION (the centrepiece Zarchan Ch.3 maneuver)
//    is consumed by the engagement: an accelerating flyby reaches a different
//    closest approach than the otherwise-identical constant-velocity flyby.
//    Controlled flyby geometry (a near-static missile) so the difference is the
//    target maneuver alone — the HTTP Qabthah1 PN preset does not converge to a
//    close intercept (MAJOR-B gain-scheduling limitation), so this behavioural
//    proof lives here, not at the wire level.
// =====================================================================
TEST(ClosedLoopCpaMiss, ManeuverChangesClosestApproach) {
    auto run_flyby = [](Vector3 tgt_accel) -> Scalar {
        MissFixture fix;
        // Near-static missile at 5 km (gravity only) — the relative motion is
        // driven by the crossing target so the maneuver effect is isolated.
        fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                         Vector3::Zero(),
                                         Vector4(1.0, 0.0, 0.0, 0.0),
                                         Vector3::Zero());
        // Target 50 m ahead (N), sweeping across from −500 m to +500 m in Y at
        // 300 m/s — it passes abeam the missile (~50 m) around t ≈ 1.7 s.
        const auto tgt = maneuvering_target(50.0, -500.0, -5000.0,
                                            /*vel=*/Vector3(0.0, 300.0, 0.0),
                                            /*accel=*/tgt_accel);
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator, tgt);
        for (int i = 0; i < 400; ++i) {
            if (!runner.step()) break;
        }
        return runner.engagement_miss().min_range_m;
    };

    // Constant-velocity flyby: closest approach ≈ the 50 m down-range offset.
    const Scalar straight = run_flyby(Vector3::Zero());
    // Same flyby + a hard −N acceleration: the target curves toward the missile
    // meridian, so the closest approach shrinks dramatically.
    const Scalar curved = run_flyby(Vector3(-30.0, 0.0, 0.0));

    EXPECT_TRUE(std::isfinite(straight) && std::isfinite(curved));
    EXPECT_GT(straight, 10.0);            // const-velocity flyby closest approach
    EXPECT_GT(std::abs(straight - curved), 5.0);  // the maneuver measurably moves the CPA
}

// =====================================================================
// 7b. J-R7.CH6.1 — the Ch.6 time-varying evasive maneuver (barrel-roll) reaches
//     the engagement: a weave target with the SAME amplitude as a constant
//     maneuver reaches a DIFFERENT closest approach (the production-optimism
//     gap closure — a constant-only run is an optimistic bound). Same controlled
//     flyby as MAJOR-D so the difference is the maneuver SHAPE alone.
// =====================================================================
TEST(ClosedLoopCpaMiss, EvasiveManeuverKindChangesClosestApproach) {
    auto run_flyby = [](gnc::TargetManeuverKind kind, Scalar freq_rad_s) -> Scalar {
        SimConfig cfg;
        cfg.dt = 0.01;
        MissFixture fix(cfg);
        fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                         Vector3::Zero(),
                                         Vector4(1.0, 0.0, 0.0, 0.0),
                                         Vector3::Zero());
        // Identical flyby + the SAME amplitude maneuver (−30 m/s² along N); only
        // the time-shape (constant vs barrel-roll sinusoid) differs. A slower
        // Y-crossing (150 m/s ⇒ abeam ≈ 3.3 s) gives the maneuver shapes time to
        // diverge before the closest approach.
        auto tgt = maneuvering_target(50.0, -500.0, -5000.0,
                                      /*vel=*/Vector3(0.0, 150.0, 0.0),
                                      /*accel=*/Vector3(-30.0, 0.0, 0.0));
        tgt.maneuver_kind = kind;
        tgt.maneuver_freq_rad_s = freq_rad_s;
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator, tgt);
        for (int i = 0; i < 500; ++i) {
            if (!runner.step()) break;
        }
        return runner.engagement_miss().min_range_m;
    };

    const Scalar constant = run_flyby(gnc::TargetManeuverKind::Constant, 0.0);
    const Scalar weave = run_flyby(gnc::TargetManeuverKind::Weave, 1.0);

    EXPECT_TRUE(std::isfinite(constant) && std::isfinite(weave));
    // The time-varying maneuver curves the target differently ⇒ measurably
    // different closest approach (so a constant-only run IS an optimistic bound).
    EXPECT_GT(std::abs(constant - weave), 10.0);
}

// =====================================================================
// 8. Physical target-success termination. The success radius is a terminal
//    event, not a sampled KPI: a fast segment that enters and leaves the sphere
//    between integration endpoints must stop at its FIRST entry, and no later
//    step may advance beyond that state.
// =====================================================================
TEST(ClosedLoopTargetIntercept, SweptEntryStopsAtFirstRadiusCrossing) {
    SimConfig cfg;
    cfg.dt = 0.1;  // intentionally coarse: both step endpoints remain outside
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    MissFixture fix(cfg);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(1000.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    const auto target =
        MissFixture::static_target(50.0, 0.0, -5000.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    constexpr Scalar kSuccessRadiusM = 5.0;
    runner.set_intercept_radius_m(kSuccessRadiusM);

    // A single 100 ms step moves roughly 100 m: start/end ranges are ~50 m,
    // yet the swept segment passes directly through the 5 m sphere.
    EXPECT_FALSE(runner.step());
    const auto& miss = runner.engagement_miss();
    ASSERT_TRUE(miss.target_reached);
    EXPECT_TRUE(runner.terminated_on_target_intercept());
    EXPECT_EQ(runner.termination_reason(),
              ClosedLoopTerminationReason::TargetIntercept);
    EXPECT_STREQ(closed_loop_termination_reason_name(
                     runner.termination_reason()),
                 "target_intercept");
    EXPECT_GT(fix.bundle.simulator->time(), 0.0);
    EXPECT_LT(fix.bundle.simulator->time(), cfg.dt);
    EXPECT_NEAR(miss.time_of_target_reach_s,
                fix.bundle.simulator->time(), 1e-12);
    EXPECT_NEAR(miss.range_at_target_reach_m, kSuccessRadiusM, 1e-7);

    const Vector3 target_pos(target.pos_ned_launch);
    const Scalar final_range_m =
        (target_pos - fix.bundle.simulator->snapshot().pos_ned).norm();
    EXPECT_NEAR(final_range_m, kSuccessRadiusM, 1e-7);
    ASSERT_FALSE(fix.bundle.simulator->history().empty());
    EXPECT_NEAR(fix.bundle.simulator->history().back().t,
                fix.bundle.simulator->time(), 1e-12);

    // Terminal provenance is sticky: an accidental extra step cannot advance
    // truth, history, or the clock past the target.
    const Scalar terminal_time_s = fix.bundle.simulator->time();
    const Vector3 terminal_pos_m = fix.bundle.simulator->snapshot().pos_ned;
    const std::size_t terminal_history_size =
        fix.bundle.simulator->history().size();
    EXPECT_FALSE(runner.step());
    EXPECT_DOUBLE_EQ(fix.bundle.simulator->time(), terminal_time_s);
    EXPECT_EQ(fix.bundle.simulator->snapshot().pos_ned, terminal_pos_m);
    EXPECT_EQ(fix.bundle.simulator->history().size(), terminal_history_size);
}

TEST(ClosedLoopTargetIntercept, DisabledRadiusPreservesRunToSimulatorStop) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 0.3;
    cfg.stop_on_ground_impact = false;
    MissFixture fix(cfg);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(1000.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    const auto target =
        MissFixture::static_target(50.0, 0.0, -5000.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    runner.set_intercept_radius_m(0.0);  // explicit legacy-disable sentinel
    runner.run();

    EXPECT_FALSE(runner.engagement_miss().target_reached);
    EXPECT_EQ(runner.termination_reason(),
              ClosedLoopTerminationReason::Simulator);
    EXPECT_GE(fix.bundle.simulator->time(), cfg.duration);
    EXPECT_GT(fix.bundle.simulator->snapshot().pos_ned(0),
              target.pos_ned_launch(0));
}

TEST(ClosedLoopTargetIntercept, InvalidConfigurationFailsLoudly) {
    MissFixture with_target;
    const auto target = MissFixture::static_target(100.0, 0.0, -50.0);
    ClosedLoopRunner configured(*with_target.bundle.simulator, with_target.nav,
                                with_target.guidance,
                                with_target.autopilot,
                                with_target.allocator, target);
    EXPECT_THROW(configured.set_intercept_radius_m(
                     std::numeric_limits<Scalar>::quiet_NaN()),
                 std::invalid_argument);
    EXPECT_THROW(configured.set_intercept_radius_m(
                     std::numeric_limits<Scalar>::infinity()),
                 std::invalid_argument);
    EXPECT_THROW(configured.set_intercept_radius_m(1'000'001.0),
                 std::out_of_range);

    MissFixture without_target;
    ClosedLoopRunner unconfigured(
        *without_target.bundle.simulator, without_target.nav,
        without_target.guidance, without_target.autopilot,
        without_target.allocator);
    EXPECT_THROW(unconfigured.set_intercept_radius_m(5.0),
                 std::invalid_argument);
}

TEST(ClosedLoopTargetIntercept, ConstructorValidatesRadiusBeforeImuSideEffects) {
    MissFixture fix;
    auto probe_nav = std::make_shared<ProbeNavigation>();
    const auto target = MissFixture::static_target(100.0, 0.0, -50.0);
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();

    EXPECT_THROW(
        {
            ClosedLoopRunner invalid(
                *fix.bundle.simulator, probe_nav, fix.guidance, fix.autopilot,
                fix.allocator, target, gnc::NoisyTruthConfig{}, std::nullopt,
                std::nullopt, std::nullopt, std::nullopt, std::nullopt,
                std::nullopt, std::nullopt, nan);
        },
        std::invalid_argument);
    EXPECT_FALSE(probe_nav->has_wired_imu());
}

TEST(ClosedLoopTargetIntercept, CurvedMovingTargetEntersBetweenOutsideEndpoints) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    MissFixture fix(cfg);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(1000.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    auto target = maneuvering_target(
        50.0, 5.0, -5000.0,
        /*vel=*/Vector3(0.0, -200.0, 0.0),
        /*accel=*/Vector3(0.0, 4000.0, 0.0));
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    runner.set_intercept_radius_m(1.0);

    EXPECT_FALSE(runner.step());
    ASSERT_TRUE(runner.terminated_on_target_intercept());
    const gnc::TargetState target_at_entry =
        gnc::target_state_at(target, fix.bundle.simulator->time());
    const Scalar actual_range_m =
        (Vector3(target_at_entry.pos_ned_launch) -
         fix.bundle.simulator->snapshot().pos_ned)
            .norm();
    EXPECT_NEAR(actual_range_m, 1.0, 1e-6);
    EXPECT_LT(fix.bundle.simulator->time(), cfg.dt);
}

TEST(ClosedLoopTargetIntercept, WeaveTargetEntryUsesAuthoredCurvedMotion) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    MissFixture fix(cfg);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(1000.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    constexpr Scalar kOmegaRadS = 10.0;
    constexpr Scalar kAccelAmplitudeMps2 = 17000.0;
    const Scalar initial_east_velocity_m_s =
        -(kAccelAmplitudeMps2 / kOmegaRadS) *
        (cfg.dt - std::sin(kOmegaRadS * cfg.dt) / kOmegaRadS) /
        cfg.dt;
    auto target = maneuvering_target(
        50.0, 10.0, -5000.0,
        /*vel=*/Vector3(0.0, initial_east_velocity_m_s, 0.0),
        /*accel=*/Vector3(0.0, kAccelAmplitudeMps2, 0.0));
    target.maneuver_kind = gnc::TargetManeuverKind::Weave;
    target.maneuver_freq_rad_s = kOmegaRadS;
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    runner.set_intercept_radius_m(1.0);

    EXPECT_FALSE(runner.step());
    ASSERT_TRUE(runner.terminated_on_target_intercept());
    const gnc::TargetState target_at_entry =
        gnc::target_state_at(target, fix.bundle.simulator->time());
    const Scalar actual_range_m =
        (Vector3(target_at_entry.pos_ned_launch) -
         fix.bundle.simulator->snapshot().pos_ned)
            .norm();
    EXPECT_NEAR(actual_range_m, 1.0, 1e-6);
    EXPECT_LT(fix.bundle.simulator->time(), cfg.dt);
}

TEST(ClosedLoopTargetIntercept, TargetBeforeGroundWinsWithinSameTick) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    MissFixture fix(cfg);
    const Vector4 vertical_quat(std::cos(M_PI / 4.0), 0.0,
                                std::sin(M_PI / 4.0), 0.0);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -10.0),
                                     Vector3(0.0, 0.0, 200.0),
                                     vertical_quat, Vector3::Zero());
    const auto target = MissFixture::static_target(0.0, 0.0, -5.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    runner.set_intercept_radius_m(0.5);

    EXPECT_FALSE(runner.step());
    EXPECT_EQ(runner.termination_reason(),
              ClosedLoopTerminationReason::TargetIntercept);
    EXPECT_TRUE(runner.engagement_miss().target_reached);
    EXPECT_GT(fix.bundle.simulator->snapshot().altitude, 0.0);
}

TEST(ClosedLoopTargetIntercept, GroundBeforeTargetRemainsSimulatorTermination) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    MissFixture fix(cfg);
    const Vector4 vertical_quat(std::cos(M_PI / 4.0), 0.0,
                                std::sin(M_PI / 4.0), 0.0);
    fix.bundle.simulator->initialize(Vector3(0.0, 0.0, -10.0),
                                     Vector3(0.0, 0.0, 200.0),
                                     vertical_quat, Vector3::Zero());
    const auto target = MissFixture::static_target(0.0, 0.0, 5.0);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator, target);
    runner.set_intercept_radius_m(0.5);

    EXPECT_FALSE(runner.step());
    EXPECT_EQ(runner.termination_reason(),
              ClosedLoopTerminationReason::Simulator);
    EXPECT_FALSE(runner.engagement_miss().target_reached);
    EXPECT_NEAR(fix.bundle.simulator->snapshot().altitude, 0.0, 1e-7);
}
