# SPDX-License-Identifier: Apache-2.0
"""F11 closure — mc_runner max_g dimensional correctness + live C++ path.

Pre-fix, ``mc_runner`` had TWO defects:

1. ``max_g = max_speed / 9.81`` in both ``_run_single`` and
   ``_synthetic_run`` — dimensional nonsense (m/s ÷ m/s² = seconds, not g).
2. ``_run_single`` read ``s.speed`` / ``last.time`` — attributes that do not
   exist on the pybind ``sim.SimSnapshot`` (which exposes ``vel_ned`` /
   ``t``) — so EVERY C++ run raised AttributeError, was swallowed by the
   broad except, and reported ``success=False`` (Rule #13 fail-loud
   violation): the "C++ path" was silently dead and every campaign ran on
   fiction.

These tests pin both fixes.
"""

from __future__ import annotations

import pytest

from m13_py.mc_runner import MCConfig, _synthetic_run, _run_single


def test_synthetic_max_g_is_a_load_factor_not_seconds() -> None:
    """Pre-fix: speed/9.81 ≈ 43 'g' for a 420 m/s rocket (actually 43
    SECONDS). Post-fix: a dispersed ~12 g nominal — a plausible tactical
    boost load factor, uncorrelated with speed/9.81."""
    cfg = MCConfig(n_runs=1, seed=7)
    for seed in range(20):
        r = _synthetic_run(0, seed, cfg)
        assert r.success
        assert r.execution_source == "synthetic"
        assert 0.0 <= r.max_g < 30.0, f"max_g={r.max_g} not a plausible load factor"
        # Guard against regression to the dimensional bug (speed/9.81 would
        # track speed ≈ 420 m/s ⇒ ≈ 43).
        assert abs(r.max_g - r.max_speed_mps / 9.81) > 1.0


@pytest.mark.essential
def test_cpp_path_runs_and_reports_success() -> None:
    """The C++ path must actually execute (pre-fix it always died on
    ``s.speed`` AttributeError and reported success=False)."""
    try:
        import m13_py.jihad_py  # noqa: F401
    except ImportError:
        pytest.skip("native jihad_py binding unavailable")

    cfg = MCConfig(n_runs=1, seed=3, dt=0.01, duration=30.0)
    r = _run_single(0, 12345, cfg)
    assert r.success, f"C++ MC run failed: {r.failure_reason}"
    assert r.max_altitude_m > 0.0
    assert r.max_speed_mps > 0.0
    assert r.flight_time_s > 0.0
    # Load factor sanity: a boosting tactical rocket peaks in single-to-low-
    # double-digit g — NOT max_speed/9.81 (the dimensional bug would give
    # ~tens of "g" tied 1:1 to speed).
    assert 0.5 < r.max_g < 100.0
    assert abs(r.max_g - r.max_speed_mps / 9.81) > 1e-6
