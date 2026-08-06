"""J-R-CTRL-1-WIRE-smc-pybind (2026-06-03) — Python operator API for the
Sliding-Mode 2-D gain scheduler. Follow-up of J-R-CTRL-1-WIRE-smc (C++ side)
that exposes the scheduler through pybind so Python factories + future
operator tools can build a scheduler, install it on SlidingModeController,
and verify the install landed.

Coverage mirrors test_pid_cascade_scheduler_2d_pybind.py (same template) but
with the 7-scalar SMC payload (K_{r,p,y} + Phi_{r,p,y} + eta; Λ stays
static per the J-R-CTRL-1-WIRE-smc scope).

@req SR-CTL-SMC-SCHED2D-001, SR-CTL-SMC-SCHED2D-002, Rule #20, Rule #46
"""
from __future__ import annotations

import math

import pytest


@pytest.fixture(scope="module")
def gnc():
    from m13_py import gnc
    return gnc


def _make_anchor(gnc, mach: float, alt_m: float, k_multiplier: float = 1.0):
    pt = gnc.SmcSchedule2DPoint()
    pt.mach = mach
    pt.altitude_m = alt_m
    g = gnc.SmcGainSet()  # defaults: K=(5,5,5), Phi=(0.1,0.1,0.1), eta=5
    g.K_roll *= k_multiplier
    g.K_pitch *= k_multiplier
    g.K_yaw *= k_multiplier
    pt.gains = g
    return pt


def _build_test_grid(gnc, k_multiplier: float = 1.0):
    """2×2 grid bracketing (mach=1.5, alt=5000) — matches the C++ test."""
    anchors = []
    for m in (0.5, 3.0):
        for a in (0.0, 20000.0):
            anchors.append(_make_anchor(gnc, m, a, k_multiplier))
    return gnc.SmcScheduler2D([0.5, 3.0], [0.0, 20000.0], anchors)


def _make_smc(gnc):
    return gnc.SlidingModeController(
        gnc.SlidingModeControllerParams.make_default()
    )


# ---------------------------------------------------------------------------
# 1. GainSet defaults mirror the legacy SlidingModeControllerParams defaults
# ---------------------------------------------------------------------------


def test_gain_set_defaults_mirror_smc_params_legacy(gnc) -> None:
    """The 7 default values in `SmcGainSet` match the legacy
    `SlidingModeControllerParams` scalar defaults (Rule #20 bit-exact).
    The legacy struct uses Vector3 fields (K, Phi, moment_max); the gain
    set unpacks them into 6 scalars + the scalar eta."""
    import numpy as np
    g = gnc.SmcGainSet()
    p = gnc.SlidingModeControllerParams.make_default()
    K = np.asarray(p.K)
    Phi = np.asarray(p.Phi)
    assert g.K_roll == K[0]
    assert g.K_pitch == K[1]
    assert g.K_yaw == K[2]
    assert g.Phi_roll == Phi[0]
    assert g.Phi_pitch == Phi[1]
    assert g.Phi_yaw == Phi[2]
    assert g.eta == p.eta


# ---------------------------------------------------------------------------
# 2. Construct + query gain_at at an anchor → bit-exact round-trip
# ---------------------------------------------------------------------------


def test_construct_and_query_gain_at_anchor_round_trips(gnc) -> None:
    sched = _build_test_grid(gnc, k_multiplier=2.5)
    g = sched.gain_at(0.5, 0.0)  # exact corner — no interpolation surprise
    base = gnc.SmcGainSet()
    assert g.K_roll == pytest.approx(base.K_roll * 2.5)
    assert g.K_pitch == pytest.approx(base.K_pitch * 2.5)
    assert g.K_yaw == pytest.approx(base.K_yaw * 2.5)
    # Phi + eta + moment_max stay at defaults (helper didn't scale them).
    assert g.Phi_roll == pytest.approx(base.Phi_roll)
    assert g.eta == pytest.approx(base.eta)


# ---------------------------------------------------------------------------
# 3. Scheduler metadata
# ---------------------------------------------------------------------------


def test_scheduler_metadata(gnc) -> None:
    sched = _build_test_grid(gnc)
    assert sched.kind == "smc-2d-grid"
    assert sched.anchor_count == 4
    assert sched.mach_count == 2
    assert sched.altitude_count == 2

    empty = gnc.SmcScheduler2D()
    assert empty.anchor_count == 0


# ---------------------------------------------------------------------------
# 4. SlidingModeController::set_schedule install + scheduling_active flag
# ---------------------------------------------------------------------------


def test_smc_set_schedule_flips_scheduling_active(gnc) -> None:
    ap = _make_smc(gnc)
    assert ap.scheduling_active is False

    ap.set_schedule(_build_test_grid(gnc))
    assert ap.scheduling_active is True


# ---------------------------------------------------------------------------
# 5. Disable idiom — empty scheduler clears the install (Rule #20 + #24)
# ---------------------------------------------------------------------------


def test_smc_empty_schedule_disables(gnc) -> None:
    ap = _make_smc(gnc)
    ap.set_schedule(_build_test_grid(gnc))
    assert ap.scheduling_active is True

    ap.set_schedule(gnc.SmcScheduler2D())
    assert ap.scheduling_active is False


# ---------------------------------------------------------------------------
# 6. NaN anchor → throws via the inner LqrScheduler2D validator (Rule #13)
# ---------------------------------------------------------------------------


def test_nan_anchor_rejected_by_constructor(gnc) -> None:
    pt = _make_anchor(gnc, mach=0.5, alt_m=0.0)
    g = gnc.SmcGainSet()
    g.K_roll = math.nan
    pt.gains = g

    other = _make_anchor(gnc, mach=3.0, alt_m=0.0)
    other2 = _make_anchor(gnc, mach=0.5, alt_m=20000.0)
    other3 = _make_anchor(gnc, mach=3.0, alt_m=20000.0)
    with pytest.raises(Exception):
        gnc.SmcScheduler2D(
            [0.5, 3.0], [0.0, 20000.0], [pt, other, other2, other3],
        )
