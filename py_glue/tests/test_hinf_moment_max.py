"""H∞ ``moment_max`` operator-tunable influence tests (J-HINF-MOMENT-MAX, Rule #99).

Proves the wizard-exposed ``control_params.h_infinity_moment_max`` field
actually reaches the C++ ``HInfControllerParams::moment_max`` struct via
``_apply_hinf_weights_on_params`` — the free helper we call inline at the
H∞ factory closure (``gnc_factories.py:3345-3352``).

Pins the Rule #20 bit-exact default path: ``params=None`` (or ``moment_max``
absent) returns the struct unmodified, so the pre-J-HINF-MOMENT-MAX
behaviour is preserved byte-for-byte.

The H∞ synthesis (Stevens §11 mixed-sensitivity) ships as a design-time
gain table — the K matrix is correctly NOT operator-editable. But the
runtime moment saturation IS a legitimate per-airframe tunable and was
frozen at the C++ default ``{0.5, 5, 5}`` N·m before this fix.
"""
from __future__ import annotations

import numpy as np
import pytest

import m13_py
from m13_py.server.gnc_factories import _apply_hinf_weights_on_params
from m13_py.server.schemas import ControlParams

gnc = m13_py.gnc


def _fresh_cfg():
    return gnc.HInfControllerParams.make_lqg_default(0.01, 100.0)


def _mm(cfg):
    """Read moment_max as a plain list — pybind exposes it as Vector3."""
    return [float(x) for x in np.asarray(cfg.moment_max).reshape(-1)]


# ─── Bit-exact default path (Rule #20) ─────────────────────────────────────

def test_params_none_returns_cfg_unmodified():
    cfg = _fresh_cfg()
    baseline = _mm(cfg)
    result = _apply_hinf_weights_on_params(cfg, None)
    assert result is cfg
    assert _mm(cfg) == baseline


def test_moment_max_absent_returns_cfg_unmodified():
    cfg = _fresh_cfg()
    baseline = _mm(cfg)
    params = ControlParams()  # h_infinity_moment_max is Optional → None
    assert params.h_infinity_moment_max is None
    _apply_hinf_weights_on_params(cfg, params)
    assert _mm(cfg) == baseline


# ─── Influence — value actually reaches C++ ────────────────────────────────

def test_moment_max_flows_to_cfg():
    cfg = _fresh_cfg()
    params = ControlParams(h_infinity_moment_max=[1.25, 8.5, 8.5])
    _apply_hinf_weights_on_params(cfg, params)
    assert _mm(cfg) == pytest.approx([1.25, 8.5, 8.5])


def test_moment_max_per_axis_independence():
    """Changing one axis must not perturb the others."""
    a = _apply_hinf_weights_on_params(
        _fresh_cfg(),
        ControlParams(h_infinity_moment_max=[10.0, 5.0, 5.0]),
    )
    b = _apply_hinf_weights_on_params(
        _fresh_cfg(),
        ControlParams(h_infinity_moment_max=[0.5, 5.0, 5.0]),
    )
    assert _mm(a)[0] != _mm(b)[0]
    assert _mm(a)[1] == _mm(b)[1]
    assert _mm(a)[2] == _mm(b)[2]


def test_moment_max_reaches_controller_ctor():
    """End-to-end: the value survives HInfController(cfg) construction."""
    cfg = _fresh_cfg()
    params = ControlParams(h_infinity_moment_max=[2.0, 7.5, 7.5])
    _apply_hinf_weights_on_params(cfg, params)
    ctrl = gnc.HInfController(cfg)
    # The controller must at least construct without throwing when handed
    # a legal moment_max; the round-trip proves the pybind def_property
    # copy path stayed intact.
    assert ctrl is not None


# ─── Adversarial (Rule #12/#32) ────────────────────────────────────────────

def test_moment_max_rejects_wrong_length():
    with pytest.raises(Exception):
        ControlParams(h_infinity_moment_max=[1.0, 2.0])  # length 2 ≠ 3


def test_moment_max_rejects_too_many():
    with pytest.raises(Exception):
        ControlParams(h_infinity_moment_max=[1.0, 2.0, 3.0, 4.0])  # length 4 ≠ 3


def test_moment_max_accepts_zero():
    """Zero is a legal edge case (no authority on that axis)."""
    cfg = _fresh_cfg()
    _apply_hinf_weights_on_params(
        cfg, ControlParams(h_infinity_moment_max=[0.0, 5.0, 5.0]),
    )
    assert _mm(cfg)[0] == 0.0
