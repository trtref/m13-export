"""RCSAllocator operator-tunable influence tests (J-RCS-UI, Rule #99).

Proves the two RCS knobs actually change the C++ RCSAllocator output.

  * ``rcs_moment_per_thruster_nm`` scales duty (M/N) → pulse magnitude
  * ``rcs_deadband_nm`` gates when the axis fires (bang-bang hysteresis)

Note: ``n_thrusters`` is intentionally NOT exposed / tested — the C++
constructor hard-throws on ≠ 6 (allocation.cpp:214), so it is a structural
domain fact (Rule #103), not an operator knob.
"""
from __future__ import annotations

import numpy as np
import pytest

import m13_py
from m13_py.server.gnc_factories import build_allocator_backend
from m13_py.server.schemas import AllocationParams

gnc = m13_py.gnc


def _nav() -> "gnc.NavState":
    n = gnc.NavState()
    n.quat = [1.0, 0.0, 0.0, 0.0]
    n.omega_body = [0.0, 0.0, 0.0]
    n.vel_ned = [200.0, 0.0, 0.0]
    n.alt = 2000.0
    n.pos_ned = [0.0, 0.0, -2000.0]
    return n


def _ctrl(mx: float = 0.0, my: float = 1.0, mz: float = 0.0) -> "gnc.ControlCmd":
    c = gnc.ControlCmd()
    c.moment_body = [mx, my, mz]
    return c


def _rcs(params: AllocationParams | None = None):
    return build_allocator_backend("rcs", params=params, fin_match=None)


def _pulses(alloc, ctrl, nav) -> np.ndarray:
    return np.asarray(alloc.allocate(ctrl, nav).rcs_pulses, dtype=float).ravel()


def test_baseline_pitch_command_fires_pitch_pair():
    p = _pulses(_rcs(), _ctrl(my=1.0), _nav())
    # pair-per-axis: axis 1 (pitch, +my) → thruster index 2·1=2
    assert p[2] > 0.0
    assert np.count_nonzero(p) == 1  # only one axis fires


def test_moment_per_thruster_halves_duty():
    # duty = |M| / moment_per_thruster; doubling the denominator halves duty.
    ctrl, nav = _ctrl(my=1.0), _nav()
    base = _pulses(_rcs(), ctrl, nav)  # default 5 N·m ⇒ duty = 1/5 = 0.2
    doubled = _pulses(
        _rcs(AllocationParams(rcs_moment_per_thruster_nm=10.0)), ctrl, nav
    )  # ⇒ duty = 1/10 = 0.1
    assert base[2] == pytest.approx(0.2, abs=1e-9)
    assert doubled[2] == pytest.approx(0.1, abs=1e-9)


def test_deadband_gates_output():
    ctrl, nav = _ctrl(my=0.02), _nav()  # 0.02 N·m is above default 0.05? no — below.
    # default deadband=0.05, my=0.02 < deadband ⇒ no pulse
    assert np.allclose(_pulses(_rcs(), ctrl, nav), 0.0, atol=1e-12)
    # raise the command above default deadband
    ctrl2 = _ctrl(my=0.08)  # 0.08 > 0.05
    assert _pulses(_rcs(), ctrl2, nav)[2] > 0.0
    # tighten the deadband so an even smaller command fires
    ctrl3 = _ctrl(my=0.01)
    tight = _pulses(
        _rcs(AllocationParams(rcs_deadband_nm=0.0)), ctrl3, nav
    )
    assert tight[2] > 0.0


def test_deadband_zero_lets_tiny_commands_through():
    # With deadband=0 the axis fires for any nonzero command (up to duty clip).
    ctrl, nav = _ctrl(mx=0.001), _nav()
    p = _pulses(_rcs(AllocationParams(rcs_deadband_nm=0.0)), ctrl, nav)
    # roll+ pair: axis 0, index 0
    assert p[0] > 0.0


def test_all_none_is_bit_exact_default_path():
    # Rule #20: AllocationParams with no RCS fields matches default allocator.
    ctrl, nav = _ctrl(my=1.0), _nav()
    base = _pulses(_rcs(None), ctrl, nav)
    none_params = _pulses(_rcs(AllocationParams()), ctrl, nav)
    assert np.array_equal(base, none_params)


@pytest.mark.parametrize(
    "bad",
    [
        {"rcs_moment_per_thruster_nm": 0.0},        # not > 0
        {"rcs_moment_per_thruster_nm": -1.0},        # negative
        {"rcs_moment_per_thruster_nm": 100_000.0},   # > 10 kN·m envelope
        {"rcs_deadband_nm": -0.01},                  # negative
        {"rcs_moment_per_thruster_nm": float("nan")},  # NaN
        {"rcs_deadband_nm": float("inf")},           # non-finite
    ],
)
def test_adversarial_rcs_payloads_rejected(bad):
    with pytest.raises(Exception):
        AllocationParams(**bad)
