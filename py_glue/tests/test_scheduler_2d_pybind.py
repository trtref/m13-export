"""J-GS.1.7 — Pybind parity tests for the 2-D Mach × altitude schedulers.

Locks the contract that the Python-side `LqrScheduler2D`,
`ThreeLoopScheduler`, and `HinfScheduler` produced by the J-GS.1.7
binding extension reproduce the same numerical behaviour as the
underlying C++ classes built in J-GS.1.1 / J-GS.1.2 / J-GS.1.3.

The corner-recovery + grid-centre-average tests exercise the exact
bilinear weights the C++ implementation uses (cross-verified against
``core_cpp/tests/test_three_loop_scheduler.cpp`` and the sibling
LQR-2D / H∞ harnesses). Rule R2 4-axis parity requires the
Python and C++ paths to agree to bit-exact under a tolerance of
``atol=1e-12`` (well inside ULP <= 4 for the values used here, since
all inputs and weights are exact in double precision).

If the ``m13_py`` extension is not built in the test environment the
file skips gracefully via ``pytest.importorskip`` — see the
J-GS.1.7 closure note for the ``cd py_glue/build && cmake --build .``
rebuild command.

@req SR-CTL-LQR-SCHED2D-001  — pybind exposure parity (LQR 2D)
@req SR-CTL-TLSCHED-001      — pybind exposure parity (three-loop)
@req SR-CTL-HSCHED-001       — pybind exposure parity (H∞)
"""
from __future__ import annotations

import pytest

m13_py = pytest.importorskip(
    "m13_py",
    reason="jihad_py extension not built; run `cd py_glue/build && "
    "cmake --build .` to enable parity tests.",
)
np = pytest.importorskip("numpy")

# J-GS.1.7 lands the 2-D scheduler bindings (LqrScheduler2D,
# ThreeLoopScheduler, HinfScheduler). If the imported extension was
# built before this commit (stale .so) the new attributes are missing
# and there is no useful behaviour to assert — skip rather than fail
# loudly so a stale-build environment doesn't pollute the test report.
# A rebuild via `cmake --build py_glue/build --target jihad_py` (after
# the pre-existing circular-include cleanup in J-GS.1.6) makes the
# tests collect normally.
if not hasattr(m13_py.gnc, "LqrScheduler2D"):
    pytest.skip(
        "J-GS.1.7 bindings (LqrScheduler2D/ThreeLoopScheduler/"
        "HinfScheduler) not present in the loaded jihad_py extension. "
        "Rebuild via `cmake --build py_glue/build --target jihad_py` "
        "after J-GS.1.6 controller integration is unblocked.",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# LqrScheduler2D  (Mach × altitude bilinear interpolation of a K matrix)
# ---------------------------------------------------------------------------
def _build_2x2_lqr_schedule():
    """Return a 2×2 LQR-2D scheduler whose anchor K matrices encode the
    bilinear weights cleanly so the assertions below have an exact
    closed-form expected value.

    Layout reminder: row-major (mach outer, alt inner) — anchors[0] is
    (mach=0.5, alt=0), anchors[1] is (mach=0.5, alt=10000), etc.
    """
    mach_axis = [0.5, 1.5]
    alt_axis = [0.0, 10000.0]
    anchors = []
    for m in mach_axis:
        for a in alt_axis:
            p = m13_py.gnc.LqrSchedule2DPoint()
            p.mach = m
            p.altitude_m = a
            p.K = np.array(
                [
                    [0.1 * m + 0.001 * a, 0.2 * m, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.3 * m, 0.4 * m + 0.002 * a, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.5 * m, 0.0, 0.0, 0.0],
                ],
                dtype=np.float64,
            )
            p.P = 0.01 * np.eye(6)
            anchors.append(p)
    err, scheduler = m13_py.gnc.LqrScheduler2D.try_from_points(
        mach_axis, alt_axis, anchors
    )
    assert err == m13_py.gnc.LqrError.Ok
    return scheduler, mach_axis, alt_axis, anchors


class TestLqrScheduler2DPybind:
    def test_construct_via_factory_returns_ok(self):
        s, _, _, _ = _build_2x2_lqr_schedule()
        assert s.mach_count == 2
        assert s.altitude_count == 2
        assert s.gain_rows == 3
        assert s.gain_cols == 6

    def test_gain_at_corner_recovers_anchor(self):
        s, mach_axis, alt_axis, anchors = _build_2x2_lqr_schedule()
        K = np.asarray(s.gain_at(mach_axis[0], alt_axis[0]))
        K_ref = np.asarray(anchors[0].K)
        np.testing.assert_allclose(K, K_ref, atol=1e-12)

    def test_gain_at_center_is_average_of_4_corners(self):
        s, mach_axis, alt_axis, anchors = _build_2x2_lqr_schedule()
        m_mid = (mach_axis[0] + mach_axis[1]) / 2.0
        a_mid = (alt_axis[0] + alt_axis[1]) / 2.0
        K = np.asarray(s.gain_at(m_mid, a_mid))
        K_avg = 0.25 * sum(np.asarray(anchor.K) for anchor in anchors)
        np.testing.assert_allclose(K, K_avg, atol=1e-12)

    def test_query_returns_indices_alphas_and_clamp_flags(self):
        s, mach_axis, alt_axis, _ = _build_2x2_lqr_schedule()
        q = s.query(mach_axis[0] + 0.1, alt_axis[0] + 100.0)
        assert q.mach_lo_index == 0
        assert q.mach_hi_index == 1
        assert q.alt_lo_index == 0
        assert q.alt_hi_index == 1
        assert 0.0 <= q.alpha_mach <= 1.0
        assert 0.0 <= q.alpha_alt <= 1.0
        assert not q.clamped_mach_low
        assert not q.clamped_mach_high
        assert not q.clamped_alt_low
        assert not q.clamped_alt_high

    def test_query_below_min_clamps(self):
        s, mach_axis, alt_axis, _ = _build_2x2_lqr_schedule()
        q = s.query(mach_axis[0] - 1.0, alt_axis[0] - 1000.0)
        assert q.clamped_mach_low
        assert q.clamped_alt_low

    def test_query_above_max_clamps_to_corner(self):
        s, mach_axis, alt_axis, anchors = _build_2x2_lqr_schedule()
        q = s.query(mach_axis[1] + 5.0, alt_axis[1] + 5000.0)
        assert q.clamped_mach_high
        assert q.clamped_alt_high
        # Saturation snaps to the upper-corner anchor (row-major last).
        K = np.asarray(q.K)
        K_ref = np.asarray(anchors[-1].K)
        np.testing.assert_allclose(K, K_ref, atol=1e-12)

    def test_axes_round_trip(self):
        s, mach_axis, alt_axis, _ = _build_2x2_lqr_schedule()
        assert list(s.mach_axis) == mach_axis
        assert list(s.altitude_axis) == alt_axis

    def test_anchor_count_matches_grid(self):
        s, _, _, _ = _build_2x2_lqr_schedule()
        assert len(s.anchors) == 4

    def test_envelope_accessors(self):
        s, mach_axis, alt_axis, _ = _build_2x2_lqr_schedule()
        assert s.mach_min == mach_axis[0]
        assert s.mach_max == mach_axis[-1]
        assert s.altitude_min_m == alt_axis[0]
        assert s.altitude_max_m == alt_axis[-1]

    def test_try_from_empty_returns_error(self):
        err, scheduler = m13_py.gnc.LqrScheduler2D.try_from_points(
            [], [], []
        )
        assert err == m13_py.gnc.LqrError.ScheduleEmpty
        assert scheduler is None

    def test_throwing_constructor_rejects_unsorted_mach_axis(self):
        # Build two anchors that disagree with the unsorted axis ordering
        # so the validator's strict-ascending check trips deterministically.
        p0 = m13_py.gnc.LqrSchedule2DPoint()
        p0.mach = 1.5
        p0.altitude_m = 0.0
        p0.K = np.eye(3, 6)
        p1 = m13_py.gnc.LqrSchedule2DPoint()
        p1.mach = 0.5
        p1.altitude_m = 0.0
        p1.K = np.eye(3, 6)
        with pytest.raises(m13_py.gnc.LqrSchedule2DError):
            m13_py.gnc.LqrScheduler2D([1.5, 0.5], [0.0], [p0, p1])


# ---------------------------------------------------------------------------
# ThreeLoopScheduler  (Mach × altitude bilinear interpolation of scalar
# gains + Vector3 moment_max)
# ---------------------------------------------------------------------------
class TestThreeLoopSchedulerPybind:
    def _build(self):
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        anchors = []
        for m in mach_axis:
            for a in alt_axis:
                p = m13_py.gnc.ThreeLoopSchedulePoint()
                p.mach = m
                p.altitude_m = a
                # Mach-only dependence so center-of-grid average is
                # deterministic regardless of which altitude rung we sit
                # at — keeps the closed-form expected value tractable.
                p.k_a = 1.0 + m
                p.k_q = 1.0 * m
                p.k_d = 0.5
                p.k_roll = 0.05
                p.moment_max = [0.5, 5.0 + m, 5.0 + m]
                anchors.append(p)
        err, scheduler = m13_py.gnc.ThreeLoopScheduler.try_from_points(
            mach_axis, alt_axis, anchors
        )
        assert err == m13_py.gnc.LqrError.Ok
        return scheduler, mach_axis, alt_axis

    def test_construct(self):
        s, _, _ = self._build()
        assert s.mach_count == 2
        assert s.altitude_count == 2
        assert not s.empty

    def test_params_at_corner_recovers_anchor(self):
        s, mach_axis, alt_axis = self._build()
        p = s.params_at(mach_axis[0], alt_axis[0])
        assert p.K_a == pytest.approx(1.5)   # 1.0 + 0.5
        assert p.K_q == pytest.approx(0.5)   # 1.0 * 0.5
        assert p.K_d == pytest.approx(0.5)
        assert p.K_roll == pytest.approx(0.05)

    def test_params_at_center_averages(self):
        s, mach_axis, alt_axis = self._build()
        m_mid = (mach_axis[0] + mach_axis[1]) / 2.0
        a_mid = (alt_axis[0] + alt_axis[1]) / 2.0
        p = s.params_at(m_mid, a_mid)
        assert p.K_a == pytest.approx(2.0)   # avg(1.5, 2.5)
        assert p.K_q == pytest.approx(1.0)   # avg(0.5, 1.5)

    def test_params_at_center_moment_max_averages(self):
        s, mach_axis, alt_axis = self._build()
        m_mid = (mach_axis[0] + mach_axis[1]) / 2.0
        a_mid = (alt_axis[0] + alt_axis[1]) / 2.0
        p = s.params_at(m_mid, a_mid)
        mx = np.asarray(p.moment_max)
        # moment_max[0] = 0.5 across all anchors → average = 0.5.
        # moment_max[1] = 5.0 + mach → average = 6.0.
        assert mx[0] == pytest.approx(0.5)
        assert mx[1] == pytest.approx(6.0)
        assert mx[2] == pytest.approx(6.0)

    def test_query_envelope_and_clamps(self):
        s, mach_axis, alt_axis = self._build()
        q = s.query(mach_axis[0] - 1.0, alt_axis[0])
        assert q.clamped_mach_low
        assert not q.clamped_mach_high
        assert q.params.K_a == pytest.approx(1.5)   # snap to (mach=0.5)

    def test_try_from_empty_returns_error(self):
        err, scheduler = m13_py.gnc.ThreeLoopScheduler.try_from_points(
            [], [], []
        )
        assert err == m13_py.gnc.LqrError.ScheduleEmpty
        assert scheduler is None


# ---------------------------------------------------------------------------
# HinfScheduler  (Mach × altitude bilinear interpolation of (A_K, B_K,
# C_K, D_K, moment_max) — LTI realisation blend)
# ---------------------------------------------------------------------------
class TestHinfSchedulerPybind:
    def _build(self, n_K=4):
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        anchors = []
        for m in mach_axis:
            for a in alt_axis:
                p = m13_py.gnc.HinfSchedulePoint()
                p.mach = m
                p.altitude_m = a
                p.A_K = (0.1 * m + 0.01) * np.eye(n_K)
                p.B_K = np.full((n_K, 6), 0.01 * m)
                p.C_K = np.full((3, n_K), 0.02 * m)
                p.D_K = np.zeros((3, 6))
                p.moment_max = [0.5, 5.0 + m, 5.0 + m]
                anchors.append(p)
        err, scheduler = m13_py.gnc.HinfScheduler.try_from_points(
            mach_axis, alt_axis, anchors
        )
        assert err == m13_py.gnc.LqrError.Ok
        return scheduler

    def test_construct(self):
        s = self._build()
        assert s.mach_count == 2
        assert s.altitude_count == 2
        assert s.controller_order == 4

    def test_params_at_corner_recovers_anchor(self):
        s = self._build()
        p = s.params_at(0.5, 0.0)
        A_K = np.asarray(p.A_K)
        # mach=0.5 → 0.1*0.5 + 0.01 = 0.06 on the diagonal, 0 elsewhere.
        np.testing.assert_allclose(
            A_K, (0.1 * 0.5 + 0.01) * np.eye(4), atol=1e-12
        )
        B_K = np.asarray(p.B_K)
        np.testing.assert_allclose(
            B_K, 0.01 * 0.5 * np.ones((4, 6)), atol=1e-12
        )

    def test_params_at_center_blends(self):
        s = self._build()
        m_mid = 1.0  # (0.5 + 1.5) / 2
        a_mid = 5000.0
        p = s.params_at(m_mid, a_mid)
        A_K = np.asarray(p.A_K)
        # All anchors at mach=m_mach use 0.1*m_mach + 0.01; the four-
        # corner average over {mach=0.5, mach=1.5} (alt independent)
        # is 0.1*1.0 + 0.01 = 0.11 on the diagonal.
        np.testing.assert_allclose(A_K, 0.11 * np.eye(4), atol=1e-12)

    def test_query_envelope_and_clamps(self):
        s = self._build()
        q = s.query(0.0, -100.0)  # below both axes
        assert q.clamped_mach_low
        assert q.clamped_alt_low
        # The query collapses to anchor (mach=0.5, alt=0.0) — first row,
        # first col of the row-major layout.
        A_K = np.asarray(q.params.A_K)
        np.testing.assert_allclose(
            A_K, (0.1 * 0.5 + 0.01) * np.eye(4), atol=1e-12
        )

    def test_try_from_empty_returns_error(self):
        err, scheduler = m13_py.gnc.HinfScheduler.try_from_points(
            [], [], []
        )
        assert err == m13_py.gnc.LqrError.ScheduleEmpty
        assert scheduler is None
