"""FinAllocator operator-tunable influence tests (J-FINALLOC-UI, Rule #99).

Proves the three wizard-exposed fin knobs actually change the FinAllocator
output end-to-end (schema -> factory -> C++ allocate):

  * ``fin_delta_scale``   -> multiplies each physical fin deflection
  * ``fin_delta_trim_deg`` -> adds a per-fin bias (deg -> rad) after the mixer
  * ``fin_q_dyn_floor_pa`` -> below the floor the fins emit zero deflection

Also pins the Rule #20 bit-exact default path: an AllocationParams with every
fin field None must reproduce the C++ default allocator byte-for-byte.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

import m13_py
from m13_py.server.gnc_factories import FinAeroMatch, build_allocator_backend
from m13_py.server.schemas import AllocationParams

gnc = m13_py.gnc

# A real tail-airframe fin match (Qabthah1-class): the inverse-mixer needs the
# right sign + scale or the deflections collapse to zero / saturate.
_FIN_MATCH = FinAeroMatch(
    cm_delta_per_rad=-17.0,
    cn_delta_per_rad=4.8,
    yaw_moment_delta_per_rad=17.0,
    s_ref_m2=0.0133,
    d_ref_m=0.13,
    cl_delta_per_rad=-0.5,
)


def _nav(speed: float = 300.0, alt: float = 2000.0) -> "gnc.NavState":
    n = gnc.NavState()
    n.quat = [1.0, 0.0, 0.0, 0.0]
    n.omega_body = [0.0, 0.0, 0.0]
    n.vel_ned = [speed, 0.0, 0.0]
    n.alt = alt
    n.pos_ned = [0.0, 0.0, -alt]
    return n


def _ctrl(moment=(3.0, 18.0, 9.0)) -> "gnc.ControlCmd":
    c = gnc.ControlCmd()
    c.moment_body = list(moment)
    return c


def _fins(params: AllocationParams | None = None):
    return build_allocator_backend("fins", params=params, fin_match=_FIN_MATCH)


def _deflect(alloc, ctrl, nav) -> np.ndarray:
    return np.asarray(alloc.allocate(ctrl, nav).fin_deflections, dtype=float).ravel()


def test_baseline_is_nontrivial_and_within_bounds():
    d = _deflect(_fins(), _ctrl(), _nav())
    assert np.any(np.abs(d) > 1e-6), "baseline fins should deflect"
    assert np.all(np.abs(d) <= math.radians(20.0) + 1e-9), "within +/-20 deg cap"


def test_delta_scale_halves_output():
    ctrl, nav = _ctrl(), _nav()
    base = _deflect(_fins(), ctrl, nav)
    scaled = _deflect(
        _fins(AllocationParams(fin_delta_scale=[0.5, 0.5, 0.5, 0.5])), ctrl, nav
    )
    # scale is applied before the +/-20 deg clip; baseline is small (well within
    # the cap) so halving is exact.
    assert np.allclose(scaled, 0.5 * base, atol=1e-9)


def test_delta_trim_offsets_only_that_fin():
    ctrl, nav = _ctrl(), _nav()
    base = _deflect(_fins(), ctrl, nav)
    trim_deg = 2.0
    trimmed = _deflect(
        _fins(AllocationParams(fin_delta_trim_deg=[trim_deg, 0.0, 0.0, 0.0])),
        ctrl,
        nav,
    )
    # fin 0 shifts by +trim (rad); the other three are untouched.
    assert abs((trimmed[0] - base[0]) - math.radians(trim_deg)) < 1e-9
    assert np.allclose(trimmed[1:], base[1:], atol=1e-9)


def test_q_dyn_floor_zeros_output_when_below_floor():
    ctrl, nav = _ctrl(), _nav()
    assert np.any(np.abs(_deflect(_fins(), ctrl, nav)) > 1e-6)  # fins active
    # An enormous floor forces q_dyn < floor -> the allocator returns zeros.
    high = _deflect(
        _fins(AllocationParams(fin_q_dyn_floor_pa=1.0e6)), ctrl, nav
    )
    assert np.allclose(high, 0.0, atol=1e-12)


def test_all_none_is_bit_exact_default_path():
    # Rule #20: AllocationParams with no fin fields must reproduce the C++
    # default allocator byte-for-byte (the legacy pre-J-FINALLOC-UI path).
    ctrl, nav = _ctrl(), _nav()
    base = _deflect(_fins(None), ctrl, nav)
    none_params = _deflect(_fins(AllocationParams()), ctrl, nav)
    assert np.array_equal(base, none_params)


@pytest.mark.parametrize(
    "bad",
    [
        {"fin_delta_trim_deg": [100.0, 0.0, 0.0, 0.0]},  # > 30 deg
        {"fin_delta_scale": [-1.0, 1.0, 1.0, 1.0]},  # negative scale
        {"fin_delta_trim_deg": [float("nan"), 0.0, 0.0, 0.0]},  # NaN
        {"fin_delta_trim_deg": [1.0, 2.0, 3.0]},  # wrong length
        {"fin_delta_scale": [1.0, 1.0, 1.0, 9.0]},  # > 3
    ],
)
def test_adversarial_payloads_rejected(bad):
    with pytest.raises(Exception):
        AllocationParams(**bad)
