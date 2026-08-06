"""TVCAllocator operator-tunable influence tests (J-TVC-UI, Rule #99).

Proves the three TVC knobs actually change the C++ TVCAllocator output.

  * ``tvc_l_arm_m``       -> moment arm; larger arm -> smaller gimbal for same M
  * ``tvc_gimbal_max_deg`` -> mechanical stop; the clip trigger
  * ``tvc_thrust_floor_n`` -> below the floor the allocator emits zero gimbal
"""
from __future__ import annotations

import math

import numpy as np
import pytest

import m13_py
from m13_py.server.gnc_factories import build_allocator_backend
from m13_py.server.schemas import AllocationParams

gnc = m13_py.gnc


def _nav(thrust: float = 1000.0) -> "gnc.NavState":
    n = gnc.NavState()
    n.quat = [1.0, 0.0, 0.0, 0.0]
    n.omega_body = [0.0, 0.0, 0.0]
    n.vel_ned = [200.0, 0.0, 0.0]
    n.alt = 2000.0
    n.pos_ned = [0.0, 0.0, -2000.0]
    n.thrust = thrust
    return n


def _ctrl(pitch_moment: float = 100.0) -> "gnc.ControlCmd":
    c = gnc.ControlCmd()
    c.moment_body = [0.0, pitch_moment, 0.0]  # pitch axis
    return c


def _tvc(params: AllocationParams | None = None):
    return build_allocator_backend("tvc", params=params, fin_match=None)


def _gimbal(alloc, ctrl, nav) -> np.ndarray:
    """Return the 2-element gimbal (rad) from the allocator."""
    return np.asarray(alloc.allocate(ctrl, nav).tvc_gimbal, dtype=float).ravel()


def test_baseline_nonzero_and_within_default_stop():
    g = _gimbal(_tvc(), _ctrl(), _nav())
    assert np.any(np.abs(g) > 1e-6), "baseline TVC should gimbal"
    assert np.all(np.abs(g) <= math.radians(8.0) + 1e-9), "within ±8° default"


def test_l_arm_doubling_halves_gimbal():
    # M = T * L * sin(theta) ≈ T * L * theta  for small theta
    # doubling L → halve theta for the same M
    ctrl, nav = _ctrl(), _nav()
    base = _gimbal(_tvc(), ctrl, nav)  # L = 0.5 m default
    doubled = _gimbal(_tvc(AllocationParams(tvc_l_arm_m=1.0)), ctrl, nav)
    ratio = np.abs(doubled) / np.maximum(np.abs(base), 1e-12)
    # non-clipped elements should be ~0.5×; clipped ones stay at ±max.
    assert np.all((ratio < 0.6) | (np.abs(base) >= math.radians(7.9))), (
        f"L doubling should halve gimbal on non-clipped axes; ratio={ratio}"
    )


def test_gimbal_max_stop_clips_output():
    # An enormous pitch moment saturates the gimbal. Tightening the stop
    # from 8° to 2° must LOWER the observed magnitude.
    ctrl = _ctrl(pitch_moment=10_000.0)  # huge — always saturates
    nav = _nav()
    open_stop = _gimbal(_tvc(), ctrl, nav)  # ±8°
    tight_stop = _gimbal(
        _tvc(AllocationParams(tvc_gimbal_max_deg=2.0)), ctrl, nav
    )
    assert np.max(np.abs(open_stop)) > math.radians(2.0) + 1e-9
    assert np.max(np.abs(tight_stop)) <= math.radians(2.0) + 1e-9


def test_thrust_floor_zeros_output_when_below_floor():
    ctrl = _ctrl(pitch_moment=100.0)
    # thrust = 100 N, floor default = 50 N → active
    assert np.any(np.abs(_gimbal(_tvc(), ctrl, _nav(thrust=100.0))) > 1e-6)
    # Raise the floor above the current thrust → zero gimbal
    high = _gimbal(
        _tvc(AllocationParams(tvc_thrust_floor_n=1000.0)),
        ctrl,
        _nav(thrust=100.0),
    )
    assert np.allclose(high, 0.0, atol=1e-12)


def test_all_none_is_bit_exact_default_path():
    # Rule #20: AllocationParams with no TVC fields matches default TVCAllocator.
    ctrl, nav = _ctrl(), _nav()
    base = _gimbal(_tvc(None), ctrl, nav)
    none_params = _gimbal(_tvc(AllocationParams()), ctrl, nav)
    assert np.array_equal(base, none_params)


@pytest.mark.parametrize(
    "bad",
    [
        {"tvc_l_arm_m": -0.1},            # negative
        {"tvc_l_arm_m": 20.0},            # > 10 m envelope
        {"tvc_gimbal_max_deg": 100.0},    # > 30° envelope
        {"tvc_gimbal_max_deg": 0.0},      # not > 0
        {"tvc_thrust_floor_n": -1.0},     # negative
        {"tvc_l_arm_m": float("nan")},    # NaN
    ],
)
def test_adversarial_tvc_payloads_rejected(bad):
    with pytest.raises(Exception):
        AllocationParams(**bad)
