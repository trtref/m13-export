"""LqrScheduler invariants — property-based stress tests.

C++ source: ``core_cpp/src/gnc/lqr_scheduler.cpp``.

The scheduler is a deterministic pure function of its anchor schedule
plus a query Mach. Any single solver bug — wrong bracket, wrong α,
extrapolation outside the schedule range — would falsify one of the
laws below for at least one machine-generated example.

Coverage:

  * Endpoint recovery: querying at an anchor's Mach returns that
    anchor's K bit-exactly (modulo Eigen casts).
  * Clamping: queries below the lowest / above the highest anchor
    return the boundary K (no extrapolation).
  * Lipschitz continuity: between any two adjacent anchors the
    induced map M ↦ K is linear, so |K(M_b) − K(M_a)| ≤ slope·|ΔM|.
  * α monotonicity: α grows from 0 → 1 as M sweeps from M_lo → M_hi.
  * Element-wise convex hull: every interpolated K stays inside the
    component-wise [min, max] box of its bracketing anchors.

@req SR-CTL-LQR-006, SR-CTL-LQR-007
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import m13_py

LqrSchedulePoint = m13_py.gnc.LqrSchedulePoint
LqrScheduler = m13_py.gnc.LqrScheduler
LqrScheduleError = m13_py.gnc.LqrScheduleError


# ---------------------------------------------------------------------------
# Strategies — distinct Mach anchors with random 3×6 gain matrices.
# ---------------------------------------------------------------------------
@st.composite
def schedule(draw, *, n_min: int = 2, n_max: int = 6,
             mach_min: float = 0.1, mach_max: float = 5.0):
    """Random sorted schedule with strictly distinct Mach anchors."""
    n = draw(st.integers(min_value=n_min, max_value=n_max))
    machs_raw = draw(st.lists(
        st.floats(min_value=mach_min, max_value=mach_max,
                  allow_nan=False, allow_infinity=False),
        min_size=n, max_size=n, unique=True,
    ))
    machs = sorted(machs_raw)
    points: list = []
    for i, m in enumerate(machs):
        p = LqrSchedulePoint()
        p.mach = m
        # K varies with Mach so different anchors produce different K's.
        # Bounded entries keep the product Lipschitz constant finite.
        p.K = (1.0 + 0.5 * i) * np.linspace(-1.0, 1.0, 3 * 6).reshape(3, 6)
        points.append(p)
    return points


def _make_scheduler(points: list) -> LqrScheduler:
    return LqrScheduler(points)


# ---------------------------------------------------------------------------
# Group 1 — endpoint recovery + clamping.
# ---------------------------------------------------------------------------
@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=40)
@given(schedule())
def test_query_at_anchor_recovers_anchor_k(points) -> None:
    s = _make_scheduler(points)
    for p in points:
        K = s.gain_at_mach(p.mach)
        np.testing.assert_allclose(K, p.K, atol=1e-12, rtol=0)


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=40)
@given(schedule())
def test_below_min_clamps_to_first_k(points) -> None:
    s = _make_scheduler(points)
    q = s.query(s.mach_min - 1.0)
    assert q.clamped_low is True
    assert q.clamped_high is False
    np.testing.assert_allclose(q.K, points[0].K, atol=1e-12, rtol=0)


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=40)
@given(schedule())
def test_above_max_clamps_to_last_k(points) -> None:
    s = _make_scheduler(points)
    q = s.query(s.mach_max + 1.0)
    assert q.clamped_high is True
    assert q.clamped_low is False
    np.testing.assert_allclose(q.K, points[-1].K, atol=1e-12, rtol=0)


# ---------------------------------------------------------------------------
# Group 2 — interior continuity / convex hull.
# ---------------------------------------------------------------------------
@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=50)
@given(schedule(n_min=2, n_max=4),
       st.floats(min_value=0.0, max_value=1.0,
                  allow_nan=False, allow_infinity=False))
def test_alpha_is_zero_to_one(points, t: float) -> None:
    """For any α∈[0,1] mapped to the M_lo..M_hi interval the scheduler
    must report exactly that α."""
    s = _make_scheduler(points)
    # Sweep the first interior interval.
    m_lo = points[0].mach
    m_hi = points[1].mach
    m = m_lo + t * (m_hi - m_lo)
    q = s.query(m)
    if t == 0.0 and m == m_lo:
        # Anchor query — α = 0 (exact match).
        assert q.alpha == pytest.approx(0.0, abs=1e-12)
    elif t == 1.0 and m == m_hi:
        # Anchor query — α resolves exactly to 1.0 OR to 0.0 with
        # lo_index advanced; either way K is points[1].K.
        assert q.K == pytest.approx(np.asarray(points[1].K), abs=1e-12)
    else:
        # Interior query — α must round-trip the input fraction.
        assert 0.0 <= q.alpha <= 1.0
        assert q.alpha == pytest.approx(t, abs=1e-9)


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=40)
@given(schedule())
def test_interpolated_k_is_in_componentwise_hull(points) -> None:
    """Every entry K[i,j] of the interpolated gain must lie between
    the corresponding entries of the two bracket anchors."""
    s = _make_scheduler(points)
    # Pick a few interior probes per interval.
    for k in range(len(points) - 1):
        m_lo, m_hi = points[k].mach, points[k + 1].mach
        K_lo = np.asarray(points[k].K)
        K_hi = np.asarray(points[k + 1].K)
        for t in (0.1, 0.3, 0.7, 0.9):
            m = m_lo + t * (m_hi - m_lo)
            K = np.asarray(s.gain_at_mach(m))
            lo = np.minimum(K_lo, K_hi)
            hi = np.maximum(K_lo, K_hi)
            assert np.all(K >= lo - 1e-12)
            assert np.all(K <= hi + 1e-12)


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=40)
@given(schedule())
def test_lipschitz_in_mach(points) -> None:
    """A small Mach delta must produce a small gain delta, with the
    Lipschitz constant equal to (K_hi − K_lo)/(M_hi − M_lo) on each
    interval. This catches a bug that miscomputes α."""
    s = _make_scheduler(points)
    for k in range(len(points) - 1):
        m_lo, m_hi = points[k].mach, points[k + 1].mach
        # Stay strictly inside the interval to avoid anchor jump.
        m1 = m_lo + 0.4 * (m_hi - m_lo)
        m2 = m_lo + 0.6 * (m_hi - m_lo)
        K1 = np.asarray(s.gain_at_mach(m1))
        K2 = np.asarray(s.gain_at_mach(m2))
        K_lo = np.asarray(points[k].K)
        K_hi = np.asarray(points[k + 1].K)
        slope = (K_hi - K_lo) / (m_hi - m_lo)
        expected = slope * (m2 - m1)
        np.testing.assert_allclose(K2 - K1, expected, atol=1e-9, rtol=0)


# ---------------------------------------------------------------------------
# Group 3 — input validation.
# ---------------------------------------------------------------------------
def test_empty_schedule_raises():
    with pytest.raises((LqrScheduleError, ValueError)):
        LqrScheduler([])


def test_duplicate_mach_raises():
    p1 = LqrSchedulePoint(); p1.mach = 1.0; p1.K = np.zeros((3, 6))
    p2 = LqrSchedulePoint(); p2.mach = 1.0; p2.K = np.ones((3, 6))
    with pytest.raises((LqrScheduleError, ValueError)):
        LqrScheduler([p1, p2])


def test_shape_mismatch_raises():
    p1 = LqrSchedulePoint(); p1.mach = 1.0; p1.K = np.zeros((3, 6))
    p2 = LqrSchedulePoint(); p2.mach = 2.0; p2.K = np.zeros((4, 6))
    with pytest.raises((LqrScheduleError, ValueError)):
        LqrScheduler([p1, p2])


def test_non_finite_mach_raises():
    p = LqrSchedulePoint(); p.mach = float("nan"); p.K = np.zeros((3, 6))
    with pytest.raises((LqrScheduleError, ValueError)):
        LqrScheduler([p])


def test_non_finite_k_raises():
    K = np.zeros((3, 6))
    K[0, 0] = float("inf")
    p = LqrSchedulePoint(); p.mach = 1.0; p.K = K
    with pytest.raises((LqrScheduleError, ValueError)):
        LqrScheduler([p])
