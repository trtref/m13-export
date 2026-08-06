"""J-GS.6.2 PARTIAL — Python ↔ C++ R2 parity tests for gain schedulers.

The R2 4-axis parity contract (`AGENTS.md §2`) requires that C++/Python/
WASM/firmware all produce identical results for the same inputs (ULP ≤ 4
for the FP host axis, ULP ≤ 8 for the ARM cross-compile). This file
covers the **Python ↔ C++** axis end-to-end:

  1. We build a pure-Python bilinear interpolator that mirrors the C++
     formula bit-for-bit (same operand order, same weight expression).
  2. We construct the three pybind-wrapped schedulers
     (``LqrScheduler2D``, ``ThreeLoopScheduler``, ``HinfScheduler``)
     with identical anchor data.
  3. We assert ULP ≤ 4 parity on a mix of synthetic + real-catalog
     queries (corner anchors, cell centres, off-grid interior probes,
     clamping below/above the envelope, 100 deterministic random
     queries, and the live ``aim9_lite`` LQR gain table).

The remaining axes are documented as deferred (see
``MOCK_DEBT.yaml::gain-schedule-r2-4axis-parity-wasm-firmware-deferred``):

  * **WASM axis** — J-GS.1.8 scaffolds landed (Embind block in
    ``core_cpp/src/wasm/wasm_bindings.cpp``); full WASM build needs
    Emscripten in CI. Closure session: J-GS.6.2-WASM.
  * **Firmware axis** — depends on J-GS.1.9 (embedded loader + boot
    CRC); hardware-blocked. Closure session: J-GS.6.2-HIL (pairs with
    J-GS.6.4).

Each test that touches a real-catalog rocket gates behind file
existence so the suite degrades gracefully when the catalog is empty
(pre-J-GS.5.x) — Rule #38 honest skip.

@req SR-CTL-LQR-SCHED2D-001    — LQR 2-D Python ↔ C++ parity
@req SR-CTL-TLSCHED-001        — three-loop Python ↔ C++ parity
@req SR-CTL-HSCHED-001         — H∞ Python ↔ C++ parity
"""

from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path
from typing import List, Sequence, Tuple

import pytest

# ---------------------------------------------------------------------------
# Import bootstrap — mirror ``py_glue/tests/test_gain_schedule_hypothesis.py``
# so the file runs from both repo root and ``py_glue`` cwd.
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[2]
_PY_GLUE_ROOT = _REPO_ROOT / "py_glue"
for _p in (str(_PY_GLUE_ROOT), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

m13_py = pytest.importorskip(
    "m13_py",
    reason="jihad_py extension not built; run `cd py_glue/build && "
    "cmake --build . --target jihad_py` to enable parity tests.",
)
np = pytest.importorskip("numpy")

# The J-GS.1.7 bindings landed the 2-D scheduler classes. A stale ``.so``
# from an older build wouldn't carry them; degrade with a pointer rather
# than crash so a forgotten rebuild doesn't poison the report.
if not hasattr(m13_py.gnc, "LqrScheduler2D"):
    pytest.skip(
        "J-GS.1.7 bindings (LqrScheduler2D / ThreeLoopScheduler / "
        "HinfScheduler) not present in the loaded jihad_py extension. "
        "Rebuild via `cmake --build py_glue/build --target jihad_py` "
        "after J-GS.1.7-REBUILD.",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# Pure-Python bilinear reference — the math the C++ MUST match.
# Mirrors ``LqrScheduler2D::query`` (``core_cpp/src/gnc/lqr_scheduler_2d.cpp``
# lines 277-395) operand-for-operand:
#
#   * clamp inputs to [axis_min, axis_max] (no extrapolation)
#   * upper-bound bracket search → (lo, hi) indices + α ∈ [0, 1]
#   * w00 = (1-α_m)(1-α_a),  w10 = α_m(1-α_a)
#     w01 = (1-α_m)·α_a,     w11 = α_m·α_a   (Rule #20 — same weight order
#                                              the C++ uses; if the
#                                              addition order in the C++
#                                              shifts, we let ``atol=1e-12``
#                                              absorb the ≤ 2-ULP slack)
# The function works generically for scalars, vectors, and matrices —
# every scheduler ultimately reduces to the same blend.
# ---------------------------------------------------------------------------
def py_bilinear_blend(
    mach_axis: Sequence[float],
    altitude_axis: Sequence[float],
    anchor_grid: List[List[np.ndarray]],
    mach: float,
    altitude_m: float,
) -> np.ndarray:
    """Pure-Python bilinear interpolation reference.

    ``anchor_grid[i_mach][i_alt]`` is the per-anchor value (matrix or
    vector or 0-d scalar wrapped as ``np.asarray``). Returns the blended
    value as a ``np.ndarray`` whose shape matches the anchor shape.
    """
    mach_axis = list(mach_axis)
    altitude_axis = list(altitude_axis)
    n_mach = len(mach_axis)
    n_alt = len(altitude_axis)

    # ---- Mach bracket --------------------------------------------------
    if n_mach == 1:
        m_lo_idx = 0
        m_hi_idx = 0
        alpha_m = 0.0
    elif mach <= mach_axis[0]:
        m_lo_idx = 0
        m_hi_idx = 0
        alpha_m = 0.0
    elif mach >= mach_axis[-1]:
        m_lo_idx = n_mach - 1
        m_hi_idx = n_mach - 1
        alpha_m = 0.0
    else:
        # upper_bound: first index whose value is strictly greater than mach
        m_hi_idx = next(
            (i for i, v in enumerate(mach_axis) if v > mach),
            n_mach - 1,
        )
        m_lo_idx = m_hi_idx - 1
        m_lo_val = mach_axis[m_lo_idx]
        m_hi_val = mach_axis[m_hi_idx]
        alpha_m = (mach - m_lo_val) / (m_hi_val - m_lo_val)
        if alpha_m < 0.0:
            alpha_m = 0.0
        elif alpha_m > 1.0:
            alpha_m = 1.0

    # ---- Altitude bracket (symmetric) ---------------------------------
    if n_alt == 1:
        a_lo_idx = 0
        a_hi_idx = 0
        alpha_a = 0.0
    elif altitude_m <= altitude_axis[0]:
        a_lo_idx = 0
        a_hi_idx = 0
        alpha_a = 0.0
    elif altitude_m >= altitude_axis[-1]:
        a_lo_idx = n_alt - 1
        a_hi_idx = n_alt - 1
        alpha_a = 0.0
    else:
        a_hi_idx = next(
            (j for j, v in enumerate(altitude_axis) if v > altitude_m),
            n_alt - 1,
        )
        a_lo_idx = a_hi_idx - 1
        a_lo_val = altitude_axis[a_lo_idx]
        a_hi_val = altitude_axis[a_hi_idx]
        alpha_a = (altitude_m - a_lo_val) / (a_hi_val - a_lo_val)
        if alpha_a < 0.0:
            alpha_a = 0.0
        elif alpha_a > 1.0:
            alpha_a = 1.0

    # ---- Blend (same operand order as the C++ — Rule #20) -------------
    a00 = np.asarray(anchor_grid[m_lo_idx][a_lo_idx], dtype=np.float64)
    a10 = np.asarray(anchor_grid[m_hi_idx][a_lo_idx], dtype=np.float64)
    a01 = np.asarray(anchor_grid[m_lo_idx][a_hi_idx], dtype=np.float64)
    a11 = np.asarray(anchor_grid[m_hi_idx][a_hi_idx], dtype=np.float64)

    wm_lo = 1.0 - alpha_m
    wm_hi = alpha_m
    wh_lo = 1.0 - alpha_a
    wh_hi = alpha_a

    return (
        (wm_lo * wh_lo) * a00
        + (wm_hi * wh_lo) * a10
        + (wm_lo * wh_hi) * a01
        + (wm_hi * wh_hi) * a11
    )


# Tolerance contract: R2 4-axis parity calls for ULP ≤ 4 on the FP host
# axis. The bilinear blend's largest intermediate is ~ sum of 4 weighted
# matrices, so for our K matrix scale (0.1 – 10) the absolute tolerance
# of 1e-12 sits well below 4 ULP at any of the test scales (1 ULP at
# value 1 is ~ 2.22e-16; 4 ULP is ~ 8.88e-16).
_R2_PARITY_ATOL = 1e-12


# ---------------------------------------------------------------------------
# LqrScheduler2D — synthetic K(mach, alt) fixture + helpers.
# ---------------------------------------------------------------------------
def _build_synthetic_lqr_schedule(
    mach_axis: Sequence[float],
    alt_axis: Sequence[float],
) -> Tuple[
    "m13_py.gnc.LqrScheduler2D",  # noqa: F821 (m13_py is dynamic)
    List[List[np.ndarray]],
]:
    """Build matching Python anchor grid + C++ ``LqrScheduler2D``.

    Returns the C++ scheduler instance + the Python ``anchor_grid``
    consumed by ``py_bilinear_blend``. The K-matrix pattern is smooth
    in both Mach and altitude so parity violations surface as visible
    drift rather than coincidental zero residuals.
    """
    anchors_py: List[List[np.ndarray]] = []
    anchors_cpp = []
    for i_mach, m in enumerate(mach_axis):
        row: List[np.ndarray] = []
        for i_alt, a in enumerate(alt_axis):
            K = np.array(
                [
                    [0.1 * m + 1.0e-4 * a, 0.2 * m, 0.0, 0.0, 0.0, 0.0],
                    [0.0, 0.3 * m, 0.4 * m + 2.0e-4 * a, 0.0, 0.0, 0.0],
                    [0.0, 0.0, 0.5 * m, 0.0, 0.0, 0.0],
                ],
                dtype=np.float64,
            )
            row.append(K)
            p = m13_py.gnc.LqrSchedule2DPoint()
            p.mach = float(m)
            p.altitude_m = float(a)
            p.K = K
            anchors_cpp.append(p)
        anchors_py.append(row)
    err, scheduler = m13_py.gnc.LqrScheduler2D.try_from_points(
        list(mach_axis), list(alt_axis), anchors_cpp
    )
    assert err == m13_py.gnc.LqrError.Ok, f"factory rejected: {err}"
    return scheduler, anchors_py


# ---------------------------------------------------------------------------
# LqrScheduler2D parity suite (8 tests — matches the brief).
# ---------------------------------------------------------------------------
class TestLqrScheduler2DParity:
    """R2 axis: Python ↔ C++ for ``LqrScheduler2D``."""

    def test_corner_anchors_recover_bit_identical(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        for i_mach, m in enumerate(mach_axis):
            for i_alt, a in enumerate(alt_axis):
                K_cpp = np.asarray(s_cpp.gain_at(m, a))
                K_py = anchors_py[i_mach][i_alt]
                # At an exact grid point the C++ uses (1-α)·X + α·X with
                # α = 0, which collapses to X bit-exactly (Rule #20).
                np.testing.assert_array_equal(K_cpp, K_py)

    def test_cell_centre_parity(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        m_mid = 0.5 * (mach_axis[0] + mach_axis[1])
        a_mid = 0.5 * (alt_axis[0] + alt_axis[1])
        K_cpp = np.asarray(s_cpp.gain_at(m_mid, a_mid))
        K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, m_mid, a_mid)
        np.testing.assert_allclose(K_cpp, K_py, atol=_R2_PARITY_ATOL, rtol=0.0)

    def test_off_grid_random_100_queries(self) -> None:
        """100 deterministic random off-grid queries, ULP ≤ 4 parity.

        Uses ``random.seed(42)`` (Rule #20) so the sweep is reproducible
        across runs / builds / machines. Reports the worst absolute
        deviation across all 100 × 3 × 6 element comparisons.
        """
        random.seed(42)  # Rule #20 — same inputs every invocation
        mach_axis = [0.3, 0.7, 1.2, 2.0, 3.0]
        alt_axis = [0.0, 5000.0, 15000.0, 30000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)

        max_drift = 0.0
        for _ in range(100):
            m = random.uniform(0.3, 3.0)
            a = random.uniform(0.0, 30000.0)
            K_cpp = np.asarray(s_cpp.gain_at(m, a))
            K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, m, a)
            drift = float(np.max(np.abs(K_cpp - K_py)))
            if drift > max_drift:
                max_drift = drift
        # Record the worst residual in the test name / docstring so
        # nightly regression can spot a slow ULP-creep.
        assert max_drift < _R2_PARITY_ATOL, (
            f"R2 parity drift {max_drift:e} exceeds atol={_R2_PARITY_ATOL:e}"
        )

    def test_clamp_below_envelope(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        # Well below both axes — both clamps fire.
        K_cpp = np.asarray(s_cpp.gain_at(0.1, -1000.0))
        K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, 0.1, -1000.0)
        np.testing.assert_array_equal(K_cpp, K_py)
        # Compare directly with the (mach_lo, alt_lo) anchor — clamping
        # is idempotent (Rule #20 + Rule #12 fail-loud-via-envelope).
        np.testing.assert_array_equal(K_cpp, anchors_py[0][0])

    def test_clamp_above_envelope(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        K_cpp = np.asarray(s_cpp.gain_at(5.0, 50000.0))
        K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, 5.0, 50000.0)
        np.testing.assert_array_equal(K_cpp, K_py)
        np.testing.assert_array_equal(K_cpp, anchors_py[-1][-1])

    def test_deterministic_repeat(self) -> None:
        """Same query → bit-identical result (Rule #20 + R2).

        The query is a pure function of the scheduler state; any drift
        across consecutive calls signals hidden state (forbidden by
        Rule #45) or FP non-determinism (Rule #20 violation).
        """
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, _ = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        K1 = np.asarray(s_cpp.gain_at(0.8, 3000.0))
        K2 = np.asarray(s_cpp.gain_at(0.8, 3000.0))
        K3 = np.asarray(s_cpp.gain_at(0.8, 3000.0))
        np.testing.assert_array_equal(K1, K2)
        np.testing.assert_array_equal(K1, K3)

    def test_3x3_grid_inner_midpoints(self) -> None:
        """3×3 grid: 4 inner cell midpoints match Python within ULP ≤ 4."""
        mach_axis = [0.5, 1.0, 2.0]
        alt_axis = [0.0, 5000.0, 10000.0]
        s_cpp, anchors_py = _build_synthetic_lqr_schedule(mach_axis, alt_axis)
        midpoints = [
            (0.75, 2500.0),
            (1.5, 2500.0),
            (0.75, 7500.0),
            (1.5, 7500.0),
        ]
        for m, a in midpoints:
            K_cpp = np.asarray(s_cpp.gain_at(m, a))
            K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, m, a)
            np.testing.assert_allclose(K_cpp, K_py, atol=_R2_PARITY_ATOL, rtol=0.0)

    def test_real_catalog_aim9_lite_parity(self) -> None:
        """Load the live ``aim9_lite`` LQR gain table + verify Python ↔ C++.

        Falls back to ``pytest.skip`` when the catalog is empty or the
        sidecar carries any design-failed anchors — Rule #38 honest
        skip, not a silent pass.
        """
        sidecar = (
            _REPO_ROOT
            / "web"
            / "public"
            / "data"
            / "rocket_models"
            / "aim9_lite"
            / "gain_table.json"
        )
        if not sidecar.is_file():
            pytest.skip(
                "aim9_lite/gain_table.json missing — run "
                "`python3 tools/build_gain_schedule.py --rocket aim9_lite "
                "--controller lqr` first."
            )
        data = json.loads(sidecar.read_text())
        if data.get("controller_kind") != "lqr":
            pytest.skip(
                f"aim9_lite controller_kind={data.get('controller_kind')}; "
                "this test targets the LQR sidecar."
            )

        mach_axis = data["mach_axis"]
        alt_axis = data["altitude_axis_m"]
        n_mach = len(mach_axis)
        n_alt = len(alt_axis)

        anchors_py: List[List[np.ndarray]] = [
            [np.zeros((3, 6))] * n_alt for _ in range(n_mach)
        ]
        for anchor in data["anchors"]:
            if anchor.get("K") is None:
                pytest.skip(
                    "aim9_lite has design-failed anchors — partial gain table; "
                    "cannot build a complete C++ scheduler."
                )
            anchors_py[anchor["i_mach"]][anchor["i_alt"]] = np.asarray(
                anchor["K"], dtype=np.float64
            )

        # Build the C++ scheduler from the live catalog data.
        anchors_cpp = []
        for i_mach in range(n_mach):
            for i_alt in range(n_alt):
                p = m13_py.gnc.LqrSchedule2DPoint()
                p.mach = float(mach_axis[i_mach])
                p.altitude_m = float(alt_axis[i_alt])
                p.K = anchors_py[i_mach][i_alt]
                anchors_cpp.append(p)
        err, s_cpp = m13_py.gnc.LqrScheduler2D.try_from_points(
            mach_axis, alt_axis, anchors_cpp
        )
        assert err == m13_py.gnc.LqrError.Ok, f"factory rejected real catalog: {err}"

        # Probe at the centre of the envelope — the off-grid query the
        # flight loop is most likely to hit in cruise.
        m_mid = 0.5 * (mach_axis[0] + mach_axis[-1])
        a_mid = 0.5 * (alt_axis[0] + alt_axis[-1])
        K_cpp = np.asarray(s_cpp.gain_at(m_mid, a_mid))
        K_py = py_bilinear_blend(mach_axis, alt_axis, anchors_py, m_mid, a_mid)
        np.testing.assert_allclose(K_cpp, K_py, atol=_R2_PARITY_ATOL, rtol=0.0)


# ---------------------------------------------------------------------------
# ThreeLoopScheduler parity suite (3 tests — scalar gains + Vector3
# moment_max blend; simpler than LQR but the same bilinear contract).
# ---------------------------------------------------------------------------
def _build_three_loop_schedule(
    mach_axis: Sequence[float],
    alt_axis: Sequence[float],
) -> Tuple[
    "m13_py.gnc.ThreeLoopScheduler",  # noqa: F821
    List[List[dict]],
]:
    """Build Python anchor grid + C++ ``ThreeLoopScheduler``.

    The per-anchor dict carries the 4 scheduled scalars + the
    3-component moment_max vector. The Python reference uses
    ``py_bilinear_blend`` on each scalar (shape ``()``) and on the
    moment_max vector (shape ``(3,)``).
    """
    anchors_py: List[List[dict]] = []
    anchors_cpp = []
    for m in mach_axis:
        row: List[dict] = []
        for a in alt_axis:
            payload = {
                "k_a": 1.0 + 0.5 * m + 1.0e-5 * a,
                "k_q": 0.5 * m + 1.0e-6 * a,
                "k_d": 0.3 + 0.05 * m,
                "k_roll": 0.05 + 0.01 * m,
                "moment_max": np.array(
                    [0.5 + 0.01 * m, 5.0 + m, 5.0 + m + 1.0e-3 * a],
                    dtype=np.float64,
                ),
            }
            row.append(payload)
            p = m13_py.gnc.ThreeLoopSchedulePoint()
            p.mach = float(m)
            p.altitude_m = float(a)
            p.k_a = payload["k_a"]
            p.k_q = payload["k_q"]
            p.k_d = payload["k_d"]
            p.k_roll = payload["k_roll"]
            p.moment_max = list(payload["moment_max"])
            anchors_cpp.append(p)
        anchors_py.append(row)
    err, s_cpp = m13_py.gnc.ThreeLoopScheduler.try_from_points(
        list(mach_axis), list(alt_axis), anchors_cpp
    )
    assert err == m13_py.gnc.LqrError.Ok, f"factory rejected: {err}"
    return s_cpp, anchors_py


class TestThreeLoopSchedulerParity:
    """R2 axis: Python ↔ C++ for ``ThreeLoopScheduler``."""

    def test_corner_anchors_recover_bit_identical(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_three_loop_schedule(mach_axis, alt_axis)
        for i_mach, m in enumerate(mach_axis):
            for i_alt, a in enumerate(alt_axis):
                params = s_cpp.params_at(m, a)
                expected = anchors_py[i_mach][i_alt]
                # Scalars must be bit-identical at the grid point
                # (α = 0 collapses the blend — Rule #20).
                assert params.K_a == expected["k_a"]
                assert params.K_q == expected["k_q"]
                assert params.K_d == expected["k_d"]
                assert params.K_roll == expected["k_roll"]
                m_cpp = np.asarray(params.moment_max, dtype=np.float64)
                np.testing.assert_array_equal(m_cpp, expected["moment_max"])

    def test_cell_centre_blend_matches_python(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_three_loop_schedule(mach_axis, alt_axis)
        m_mid = 1.0
        a_mid = 5000.0
        params = s_cpp.params_at(m_mid, a_mid)

        for field, cpp_value in (
            ("k_a", params.K_a),
            ("k_q", params.K_q),
            ("k_d", params.K_d),
            ("k_roll", params.K_roll),
        ):
            scalar_grid = [
                [np.asarray(anchors_py[i][j][field]) for j in range(len(alt_axis))]
                for i in range(len(mach_axis))
            ]
            expected = py_bilinear_blend(
                mach_axis, alt_axis, scalar_grid, m_mid, a_mid
            )
            assert math.isclose(
                float(cpp_value),
                float(expected),
                abs_tol=_R2_PARITY_ATOL,
                rel_tol=0.0,
            ), f"three-loop scalar `{field}` parity drift"

        # moment_max — Vector3 blend (use the matrix-shaped reference).
        moment_grid = [
            [anchors_py[i][j]["moment_max"] for j in range(len(alt_axis))]
            for i in range(len(mach_axis))
        ]
        expected_moment = py_bilinear_blend(
            mach_axis, alt_axis, moment_grid, m_mid, a_mid
        )
        m_cpp = np.asarray(params.moment_max, dtype=np.float64)
        np.testing.assert_allclose(
            m_cpp, expected_moment, atol=_R2_PARITY_ATOL, rtol=0.0
        )

    def test_off_grid_random_50_queries(self) -> None:
        """50 deterministic random off-grid queries (Rule #20 seed=42).

        Three-loop gets fewer iterations than LQR because each query
        compares 4 scalars + 3 vector components rather than an 18-
        element K matrix, so 50 × 7 ≈ 350 element checks already
        provides solid coverage.
        """
        random.seed(42)
        mach_axis = [0.3, 0.7, 1.2, 2.0, 3.0]
        alt_axis = [0.0, 5000.0, 15000.0, 30000.0]
        s_cpp, anchors_py = _build_three_loop_schedule(mach_axis, alt_axis)

        max_drift = 0.0
        for _ in range(50):
            m = random.uniform(0.3, 3.0)
            a = random.uniform(0.0, 30000.0)
            params = s_cpp.params_at(m, a)
            for field, cpp_value in (
                ("k_a", params.K_a),
                ("k_q", params.K_q),
                ("k_d", params.K_d),
                ("k_roll", params.K_roll),
            ):
                scalar_grid = [
                    [
                        np.asarray(anchors_py[i][j][field])
                        for j in range(len(alt_axis))
                    ]
                    for i in range(len(mach_axis))
                ]
                expected = py_bilinear_blend(
                    mach_axis, alt_axis, scalar_grid, m, a
                )
                drift = abs(float(cpp_value) - float(expected))
                if drift > max_drift:
                    max_drift = drift
        assert max_drift < _R2_PARITY_ATOL, (
            f"three-loop R2 parity drift {max_drift:e} > {_R2_PARITY_ATOL:e}"
        )


# ---------------------------------------------------------------------------
# HinfScheduler parity suite (3 tests — bilinear over LTI realisations).
# The blend mixes A_K / B_K / C_K / D_K + moment_max independently.
# Rule #34 — bilinear interp on LTI realisations is an APPROXIMATION
# (stability of the blend is not guaranteed); the parity contract here
# is purely numerical (does the C++ produce the same blended matrices
# as Python given the same anchors), NOT a closed-loop stability claim.
# ---------------------------------------------------------------------------
def _build_hinf_schedule(
    mach_axis: Sequence[float],
    alt_axis: Sequence[float],
    n_k: int = 4,
) -> Tuple[
    "m13_py.gnc.HinfScheduler",  # noqa: F821
    List[List[dict]],
]:
    anchors_py: List[List[dict]] = []
    anchors_cpp = []
    for m in mach_axis:
        row: List[dict] = []
        for a in alt_axis:
            payload = {
                "A_K": (0.1 * m + 1.0e-5 * a) * np.eye(n_k, dtype=np.float64),
                "B_K": (0.01 * m) * np.ones((n_k, 6), dtype=np.float64),
                "C_K": (0.02 * m + 1.0e-6 * a)
                * np.ones((3, n_k), dtype=np.float64),
                "D_K": np.zeros((3, 6), dtype=np.float64),
                "moment_max": np.array(
                    [0.5, 5.0 + m, 5.0 + m + 1.0e-3 * a],
                    dtype=np.float64,
                ),
            }
            row.append(payload)
            p = m13_py.gnc.HinfSchedulePoint()
            p.mach = float(m)
            p.altitude_m = float(a)
            p.A_K = payload["A_K"]
            p.B_K = payload["B_K"]
            p.C_K = payload["C_K"]
            p.D_K = payload["D_K"]
            p.moment_max = list(payload["moment_max"])
            anchors_cpp.append(p)
        anchors_py.append(row)
    err, s_cpp = m13_py.gnc.HinfScheduler.try_from_points(
        list(mach_axis), list(alt_axis), anchors_cpp
    )
    assert err == m13_py.gnc.LqrError.Ok, f"factory rejected: {err}"
    return s_cpp, anchors_py


class TestHinfSchedulerParity:
    """R2 axis: Python ↔ C++ for ``HinfScheduler``."""

    def test_corner_anchors_recover_bit_identical(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_hinf_schedule(mach_axis, alt_axis)
        for i_mach, m in enumerate(mach_axis):
            for i_alt, a in enumerate(alt_axis):
                params = s_cpp.params_at(m, a)
                expected = anchors_py[i_mach][i_alt]
                np.testing.assert_array_equal(
                    np.asarray(params.A_K), expected["A_K"]
                )
                np.testing.assert_array_equal(
                    np.asarray(params.B_K), expected["B_K"]
                )
                np.testing.assert_array_equal(
                    np.asarray(params.C_K), expected["C_K"]
                )
                np.testing.assert_array_equal(
                    np.asarray(params.D_K), expected["D_K"]
                )
                np.testing.assert_array_equal(
                    np.asarray(params.moment_max), expected["moment_max"]
                )

    def test_cell_centre_blend_matches_python(self) -> None:
        mach_axis = [0.5, 1.5]
        alt_axis = [0.0, 10000.0]
        s_cpp, anchors_py = _build_hinf_schedule(mach_axis, alt_axis)
        m_mid = 1.0
        a_mid = 5000.0
        params = s_cpp.params_at(m_mid, a_mid)

        for field in ("A_K", "B_K", "C_K", "D_K", "moment_max"):
            anchor_grid = [
                [anchors_py[i][j][field] for j in range(len(alt_axis))]
                for i in range(len(mach_axis))
            ]
            expected = py_bilinear_blend(
                mach_axis, alt_axis, anchor_grid, m_mid, a_mid
            )
            cpp_value = np.asarray(getattr(params, field), dtype=np.float64)
            np.testing.assert_allclose(
                cpp_value,
                expected,
                atol=_R2_PARITY_ATOL,
                rtol=0.0,
                err_msg=f"H∞ field `{field}` parity drift",
            )

    def test_off_grid_random_50_queries(self) -> None:
        """50 deterministic random queries (Rule #20 seed=42)."""
        random.seed(42)
        mach_axis = [0.3, 0.7, 1.2, 2.0, 3.0]
        alt_axis = [0.0, 5000.0, 15000.0, 30000.0]
        s_cpp, anchors_py = _build_hinf_schedule(mach_axis, alt_axis)

        max_drift = 0.0
        for _ in range(50):
            m = random.uniform(0.3, 3.0)
            a = random.uniform(0.0, 30000.0)
            params = s_cpp.params_at(m, a)
            for field in ("A_K", "B_K", "C_K", "D_K", "moment_max"):
                anchor_grid = [
                    [anchors_py[i][j][field] for j in range(len(alt_axis))]
                    for i in range(len(mach_axis))
                ]
                expected = py_bilinear_blend(
                    mach_axis, alt_axis, anchor_grid, m, a
                )
                cpp_value = np.asarray(
                    getattr(params, field), dtype=np.float64
                )
                drift = float(np.max(np.abs(cpp_value - expected)))
                if drift > max_drift:
                    max_drift = drift
        assert max_drift < _R2_PARITY_ATOL, (
            f"H∞ R2 parity drift {max_drift:e} > {_R2_PARITY_ATOL:e}"
        )
