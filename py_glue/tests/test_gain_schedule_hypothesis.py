"""J-GS.6.1 — Hypothesis property tests for the 2-D Mach × altitude schedulers.

Targets ``m13_py.gnc.LqrScheduler2D`` (planned binding from J-GS.1.7 —
the C++ scheduler itself was built in J-GS.1.1). The file activates
automatically once the pybind binding lands. Until then it is skipped
at module-collection time with a clear pointer so the audit trail
shows WHY (Rule #38 — honest, not deleted).

Properties exercised (≥ 6 Hypothesis tests):
  1. **Finite input → finite output** — any finite (mach, alt) query
     produces a finite K matrix (no NaN propagation through the
     bilinear blend).
  2. **Determinism (Rule #20)** — repeating the same query returns
     bit-IDENTICAL K (``np.testing.assert_array_equal``, NOT
     ``allclose``).
  3. **Clamping below mach_min is idempotent** — any (random)
     below-min query collapses to the same K as the exact-min query.
  4. **Clamping above mach_max is idempotent** — symmetric to (3).
  5. **Anchor recovery** — querying at an exact grid point recovers
     the anchor K bit-exactly (within 1e-12 Eigen → numpy casting).
  6. **Convex-hull membership** — every interior K[i,j] sits between
     the per-element min/max of the four bracketing anchor matrices
     (the safety property bilinear interpolation is chosen FOR —
     see ``lqr_scheduler_2d.hpp`` header rationale).

Pattern reference:
  * ``py_glue/tests/property/test_lqr_scheduler_invariants.py``
    (1-D LqrScheduler — same shape of properties, lifted to 2-D).
  * ``core_cpp/tests/test_gain_schedule_property.cpp`` (C++ sibling
    of these properties — checks the same invariants without
    Hypothesis-driven random exploration).

@req SR-CTL-LQR-SCHED2D-001
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Import bootstrap — the sibling property/ subtree handles this via its
# own conftest, but this file lives in py_glue/tests/ directly so we
# add the same py_glue/ path before importing m13_py.
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[2]
_PY_GLUE_ROOT = _REPO_ROOT / "py_glue"
for _p in (str(_PY_GLUE_ROOT), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Hard skips — if any dependency is missing we skip the whole module
# rather than fail-loud, because each absence has a different cause
# and a different J-GS.* session that lands the missing piece:
#
#   * `m13_py` missing            → the pybind module wasn't built.
#   * `hypothesis` missing        → optional test-only dependency.
#   * `numpy` missing             → optional test-only dependency.
#   * `m13_py.gnc.LqrScheduler2D` → not bound yet (J-GS.1.7 — the
#                                    binding session). Skip with a
#                                    pointer so the audit trail shows
#                                    that the test is READY to run,
#                                    only the dependency is in flight.
m13_py = pytest.importorskip("m13_py")
np = pytest.importorskip("numpy")
hyp = pytest.importorskip("hypothesis")

from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

if not hasattr(m13_py.gnc, "LqrScheduler2D"):
    pytest.skip(
        "m13_py.gnc.LqrScheduler2D pybind binding not yet built "
        "(planned J-GS.1.7 — see GAIN_SCHEDULING_PLAN.md Phase 1). "
        "This test file is READY to activate as soon as the binding "
        "lands; the skip is honest (Rule #38), not a deletion.",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# Helper — build a valid LqrScheduler2D with a synthetic K(mach, alt)
# pattern that is easy to verify by hand:
#
#     K[i_mach, i_alt] = (i_mach + 1) * np.eye(3, 6)
#                                                              + i_alt * np.ones((3, 6)) * 1e-3
#
# Every anchor's K is distinct (so anchor-recovery violations surface),
# all entries are bounded (so Lipschitz arithmetic stays well-behaved),
# and the structure is symmetric across the bilinear blend so the
# convex-hull property bites only the bracketing four corners.
# ---------------------------------------------------------------------------
def _build_schedule(mach_axis: list[float], alt_axis: list[float]):
    """Construct an LqrScheduler2D with synthetic K matrices.

    Returns the scheduler on success, or None if the bindings reject
    the input — Hypothesis will then ``assume()`` the case away.
    """
    anchors = []
    for i_m, m in enumerate(mach_axis):
        for i_a, a in enumerate(alt_axis):
            p = m13_py.gnc.LqrSchedule2DPoint()
            p.mach = float(m)
            p.altitude_m = float(a)
            base = float(i_m + 1) * np.eye(3, 6, dtype=np.float64)
            offset = float(i_a) * 1e-3 * np.ones((3, 6), dtype=np.float64)
            p.K = base + offset
            anchors.append(p)
    s = m13_py.gnc.LqrScheduler2D()
    err = m13_py.gnc.LqrScheduler2D.try_from_points(
        list(mach_axis), list(alt_axis), anchors, s
    )
    if err != m13_py.gnc.LqrError.Ok:
        return None
    return s


# Three canonical schedules — Hypothesis sweeps queries inside / outside
# their support so every test gets a non-trivial sample of (mach, alt)
# values without re-building the grid each example. (The expensive part
# is the bilinear lookup; the schedule itself is invariant.)
_MACH_AXIS = [0.5, 1.0, 1.5, 2.0]
_ALT_AXIS = [0.0, 2500.0, 5000.0, 10000.0]
_SCHEDULE = _build_schedule(_MACH_AXIS, _ALT_AXIS)

if _SCHEDULE is None:
    pytest.skip(
        "Failed to build a synthetic LqrScheduler2D — the binding "
        "returned a non-Ok LqrError on the test fixture. Confirm the "
        "K-shape contract matches the J-GS.1.1 spec (3×6 matrices).",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# Property 1 — finite input → finite output (Rule #12 + Rule #20).
# ---------------------------------------------------------------------------
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
@given(
    mach=st.floats(
        min_value=-100.0, max_value=100.0,
        allow_nan=False, allow_infinity=False,
    ),
    alt=st.floats(
        min_value=-1000.0, max_value=50000.0,
        allow_nan=False, allow_infinity=False,
    ),
)
def test_property_finite_input_yields_finite_output(mach: float, alt: float) -> None:
    """Any finite (mach, alt) query produces a finite K — the clamping
    branch must extinguish out-of-range queries to a finite anchor K,
    never propagate them as NaN."""
    K = np.asarray(_SCHEDULE.gain_at(mach, alt))
    assert K.shape == (3, 6), f"K shape drift: got {K.shape}, expected (3, 6)"
    assert np.isfinite(K).all(), f"non-finite K at ({mach}, {alt}): {K}"


# ---------------------------------------------------------------------------
# Property 2 — determinism (Rule #20): two consecutive calls return
# bit-identical K (no FP non-determinism, no hidden mutation).
# ---------------------------------------------------------------------------
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
@given(
    mach=st.floats(
        min_value=0.5, max_value=2.0,
        allow_nan=False, allow_infinity=False,
    ),
    alt=st.floats(
        min_value=0.0, max_value=10000.0,
        allow_nan=False, allow_infinity=False,
    ),
)
def test_property_repeated_query_is_bit_identical(mach: float, alt: float) -> None:
    """``gain_at`` must be a deterministic pure function — no hidden
    cache, no FP drift across calls, no atomic-counter side effect."""
    K1 = np.asarray(_SCHEDULE.gain_at(mach, alt))
    K2 = np.asarray(_SCHEDULE.gain_at(mach, alt))
    K3 = np.asarray(_SCHEDULE.gain_at(mach, alt))
    np.testing.assert_array_equal(K1, K2)
    np.testing.assert_array_equal(K1, K3)


# ---------------------------------------------------------------------------
# Property 3 — below-min Mach clamps idempotently to the bottom edge.
# ---------------------------------------------------------------------------
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
@given(
    mach_below=st.floats(
        min_value=-1000.0,
        # Stay strictly below the schedule's lowest Mach (0.5) so the
        # clamp branch fires every example.
        max_value=0.49,
        allow_nan=False, allow_infinity=False,
    ),
)
def test_property_below_mach_min_clamps_idempotent(mach_below: float) -> None:
    """Once we are below the lowest Mach the answer must equal the
    answer at exactly the lowest Mach — i.e. clamping is idempotent."""
    mid_alt = 5000.0
    K_below = np.asarray(_SCHEDULE.gain_at(mach_below, mid_alt))
    K_at_min = np.asarray(_SCHEDULE.gain_at(_MACH_AXIS[0], mid_alt))
    np.testing.assert_allclose(K_below, K_at_min, atol=1e-12, rtol=0.0)


# ---------------------------------------------------------------------------
# Property 4 — above-max altitude clamps idempotently to the top edge.
# ---------------------------------------------------------------------------
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
@given(
    alt_above=st.floats(
        min_value=10000.001,    # strictly above the top alt (10000)
        max_value=1.0e9,
        allow_nan=False, allow_infinity=False,
    ),
)
def test_property_above_alt_max_clamps_idempotent(alt_above: float) -> None:
    """Symmetric to Property 3 — above-max altitude collapses to the
    top edge."""
    mid_mach = 1.25
    K_above = np.asarray(_SCHEDULE.gain_at(mid_mach, alt_above))
    K_at_max = np.asarray(_SCHEDULE.gain_at(mid_mach, _ALT_AXIS[-1]))
    np.testing.assert_allclose(K_above, K_at_max, atol=1e-12, rtol=0.0)


# ---------------------------------------------------------------------------
# Property 5 — anchor recovery: a query at an exact grid point must
# return that anchor's K (bit-exact modulo Eigen → numpy casting).
# ---------------------------------------------------------------------------
@settings(max_examples=20, suppress_health_check=[HealthCheck.too_slow])
@given(
    i_mach=st.integers(min_value=0, max_value=len(_MACH_AXIS) - 1),
    i_alt=st.integers(min_value=0, max_value=len(_ALT_AXIS) - 1),
)
def test_property_anchor_recovery_is_exact(i_mach: int, i_alt: int) -> None:
    """Querying exactly on an anchor must round-trip to that anchor's K."""
    mach = _MACH_AXIS[i_mach]
    alt = _ALT_AXIS[i_alt]
    K = np.asarray(_SCHEDULE.gain_at(mach, alt))
    # Reconstruct the expected K using the same formula as _build_schedule.
    expected = (
        float(i_mach + 1) * np.eye(3, 6, dtype=np.float64)
        + float(i_alt) * 1e-3 * np.ones((3, 6), dtype=np.float64)
    )
    np.testing.assert_allclose(K, expected, atol=1e-12, rtol=0.0)


# ---------------------------------------------------------------------------
# Property 6 — convex-hull membership: every interior K[i,j] sits
# between the per-element min and max of the four bracketing anchor
# matrices. This is the safety property bilinear interpolation is
# chosen FOR (cf. lqr_scheduler_2d.hpp header rationale).
# ---------------------------------------------------------------------------
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
@given(
    # Choose a strictly-interior cell + fraction so the bracketing
    # bracket is well-defined.
    i_cell_mach=st.integers(min_value=0, max_value=len(_MACH_AXIS) - 2),
    i_cell_alt=st.integers(min_value=0, max_value=len(_ALT_AXIS) - 2),
    t_mach=st.floats(min_value=0.0, max_value=1.0,
                     allow_nan=False, allow_infinity=False),
    t_alt=st.floats(min_value=0.0, max_value=1.0,
                    allow_nan=False, allow_infinity=False),
)
def test_property_interior_k_in_convex_hull(
    i_cell_mach: int, i_cell_alt: int, t_mach: float, t_alt: float
) -> None:
    """Interior K must sit element-wise inside the [min, max] box of
    the 4 bracketing anchor matrices — no overshoot, no extrapolation."""
    m_lo = _MACH_AXIS[i_cell_mach]
    m_hi = _MACH_AXIS[i_cell_mach + 1]
    a_lo = _ALT_AXIS[i_cell_alt]
    a_hi = _ALT_AXIS[i_cell_alt + 1]
    mach = m_lo + t_mach * (m_hi - m_lo)
    alt = a_lo + t_alt * (a_hi - a_lo)

    def anchor_K(i_m: int, i_a: int) -> np.ndarray:
        return (
            float(i_m + 1) * np.eye(3, 6, dtype=np.float64)
            + float(i_a) * 1e-3 * np.ones((3, 6), dtype=np.float64)
        )

    K00 = anchor_K(i_cell_mach,     i_cell_alt)
    K01 = anchor_K(i_cell_mach,     i_cell_alt + 1)
    K10 = anchor_K(i_cell_mach + 1, i_cell_alt)
    K11 = anchor_K(i_cell_mach + 1, i_cell_alt + 1)
    K_lo = np.minimum(np.minimum(K00, K01), np.minimum(K10, K11))
    K_hi = np.maximum(np.maximum(K00, K01), np.maximum(K10, K11))

    K = np.asarray(_SCHEDULE.gain_at(mach, alt))
    assert (K >= K_lo - 1e-12).all(), (
        f"K below convex-hull at ({mach}, {alt}); "
        f"violation: min(K - K_lo) = {(K - K_lo).min()}"
    )
    assert (K <= K_hi + 1e-12).all(), (
        f"K above convex-hull at ({mach}, {alt}); "
        f"violation: max(K - K_hi) = {(K - K_hi).max()}"
    )


# ---------------------------------------------------------------------------
# Property 7 — centre-of-cell equals the arithmetic mean of the 4
# corners. This is the closed-form bilinear blend at α_m = α_h = 0.5.
# Independent property from #6 — the convex-hull guards against
# overshoot, this one guards against the formula being subtly wrong
# (e.g. the row-major addressing flipping the αm and αh weights).
# ---------------------------------------------------------------------------
@settings(max_examples=20, suppress_health_check=[HealthCheck.too_slow])
@given(
    i_cell_mach=st.integers(min_value=0, max_value=len(_MACH_AXIS) - 2),
    i_cell_alt=st.integers(min_value=0, max_value=len(_ALT_AXIS) - 2),
)
def test_property_centre_of_cell_equals_four_corner_mean(
    i_cell_mach: int, i_cell_alt: int
) -> None:
    """The centre of any cell == 0.25 × sum of corners (closed-form
    bilinear at α=0.5,0.5)."""
    m_lo = _MACH_AXIS[i_cell_mach]
    m_hi = _MACH_AXIS[i_cell_mach + 1]
    a_lo = _ALT_AXIS[i_cell_alt]
    a_hi = _ALT_AXIS[i_cell_alt + 1]
    m_mid = 0.5 * (m_lo + m_hi)
    a_mid = 0.5 * (a_lo + a_hi)

    def anchor_K(i_m: int, i_a: int) -> np.ndarray:
        return (
            float(i_m + 1) * np.eye(3, 6, dtype=np.float64)
            + float(i_a) * 1e-3 * np.ones((3, 6), dtype=np.float64)
        )

    expected = 0.25 * (
        anchor_K(i_cell_mach,     i_cell_alt)
        + anchor_K(i_cell_mach,     i_cell_alt + 1)
        + anchor_K(i_cell_mach + 1, i_cell_alt)
        + anchor_K(i_cell_mach + 1, i_cell_alt + 1)
    )
    K = np.asarray(_SCHEDULE.gain_at(m_mid, a_mid))
    np.testing.assert_allclose(K, expected, atol=1e-12, rtol=0.0)
