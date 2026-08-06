# SPDX-License-Identifier: Apache-2.0
"""R3.6.3 parity tests — Python bindings vs the C++ ground truth.

@req SR-PER-002, SR-SEE-001..004
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import seeker as s_native


PI = math.pi


# ─────────────────────── Pure-Python reference ──────────────────────


def py_snr_at_range(nominal_db: float, ref_m: float, r_m: float, n: float) -> float:
    if r_m <= 1e-12 or ref_m <= 1e-12:
        return nominal_db
    return nominal_db + 10.0 * n * math.log10(ref_m / r_m)


def py_p_lock(snr: float, thr: float, sat: float) -> float:
    if snr <= thr:
        return 0.0
    if snr >= sat:
        return 1.0
    if sat <= thr + 1e-12:
        return 1.0 if snr >= thr else 0.0
    t = (snr - thr) / (sat - thr)
    return t * t * (3.0 - 2.0 * t)


def py_in_fov(los_body: np.ndarray, az: float, el: float, fov_half: float) -> bool:
    if np.linalg.norm(los_body) < 1e-12:
        return False
    bs = np.array([
        math.cos(el) * math.cos(az),
        math.cos(el) * math.sin(az),
        -math.sin(el),
    ])
    los = los_body / np.linalg.norm(los_body)
    dot = float(np.clip(np.dot(bs, los), -1.0, 1.0))
    return math.acos(dot) <= fov_half


# ─────────────────────── Helpers parity ─────────────────────────────


@pytest.mark.parametrize("snr,thr,sat", [
    (3.0, 5.0, 25.0),
    (5.0, 5.0, 25.0),
    (15.0, 5.0, 25.0),
    (24.999, 5.0, 25.0),
    (50.0, 5.0, 25.0),
])
def test_p_lock_parity(snr: float, thr: float, sat: float) -> None:
    cpp = s_native.p_lock_from_snr(snr, thr, sat)
    py = py_p_lock(snr, thr, sat)
    assert cpp == pytest.approx(py, rel=1e-12)


def test_p_lock_collapsed_band() -> None:
    """sat == thr is degenerate; library should still classify cleanly."""
    cpp = s_native.p_lock_from_snr(5.0, 5.0, 5.0)
    assert cpp in (0.0, 1.0)


@pytest.mark.parametrize("nom,ref,r,n", [
    (20.0, 1000.0, 500.0, 2.0),
    (20.0, 1000.0, 1000.0, 2.0),
    (20.0, 1000.0, 2000.0, 2.0),
    (20.0, 1000.0, 1000.0, 4.0),
    (20.0, 1000.0, 2000.0, 4.0),
])
def test_snr_at_range_parity(nom, ref, r, n) -> None:
    cpp = s_native.snr_db_at_range(nom, ref, r, n)
    py = py_snr_at_range(nom, ref, r, n)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize("los,az,el,fov,expected", [
    (np.array([1.0, 0.0, 0.0]), 0.0, 0.0, 0.10, True),
    (np.array([math.cos(0.2), math.sin(0.2), 0.0]), 0.0, 0.0, 0.10, False),
    (np.array([math.cos(0.2), math.sin(0.2), 0.0]), 0.0, 0.0, 0.30, True),
    (np.array([0.0, 1.0, 0.0]), math.pi / 2.0, 0.0, 0.10, True),
])
def test_in_fov_parity(los, az, el, fov, expected) -> None:
    cpp = s_native.in_fov(los, az, el, fov)
    py = py_in_fov(los, az, el, fov)
    assert cpp == py == expected


def test_los_rate_parity() -> None:
    r = np.array([100.0, 0.0, 0.0])
    v = np.array([0.0, 50.0, 0.0])
    cpp = np.asarray(s_native.los_rate_body(r, v))
    # Reference: omega = (r × v) / |r|^2
    py = np.cross(r, v) / float(np.dot(r, r))
    np.testing.assert_allclose(cpp, py, rtol=1e-12, atol=1e-12)


def test_los_rate_zero_for_zero_range() -> None:
    r = np.array([0.0, 0.0, 0.0])
    v = np.array([1.0, 1.0, 1.0])
    cpp = np.asarray(s_native.los_rate_body(r, v))
    np.testing.assert_allclose(cpp, np.zeros(3), rtol=1e-12)


# ─────────────────────── End-to-end measurement ─────────────────────


def _make_ir_spec(noise: bool = False):
    s = s_native.SeekerSpec()
    s.kind = s_native.SeekerKind.IR
    s.fov_half_angle_rad = math.radians(30.0)
    s.snr_threshold_db = 5.0
    s.snr_saturation_db = 25.0
    s.reference_range_m = 1000.0
    s.nominal_snr_db = 20.0
    s.range_snr_exponent = 2.0
    s.arw_sigma_rad = 0.01 if noise else 0.0
    s.bias_sigma_rad = 0.0
    return s


def _make_inputs(target_pos, target_vel=(0.0, 0.0, 0.0)):
    inp = s_native.SeekerInputs()
    inp.vehicle.quat = [1.0, 0.0, 0.0, 0.0]            # identity
    inp.vehicle.pos_ned = [0.0, 0.0, 0.0]
    inp.vehicle.vel_ned = [100.0, 0.0, 0.0]
    inp.target.pos_ned_launch = list(target_pos)
    inp.target.has_pos_ned_launch = True
    inp.target.vel_ned = list(target_vel)
    inp.target.moving = True
    return inp


def test_ir_lock_at_close_range() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    inp = _make_inputs((500.0, 0.0, 0.0))
    out = m.measure(spec, inp)
    assert out.locked
    assert out.fail_reason == getattr(s_native.SeekerFailReason, "None")
    assert out.range_m == pytest.approx(-1.0)
    # SNR @500m, n=2: 20 + 6.02 = 26.02
    assert out.snr_db == pytest.approx(
        py_snr_at_range(20.0, 1000.0, 500.0, 2.0), rel=1e-12)
    assert out.p_lock == pytest.approx(1.0, rel=1e-12)


def test_ir_los_rate_for_crossing_target() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    inp = _make_inputs((1000.0, 0.0, 0.0), (0.0, 50.0, 0.0))
    out = m.measure(spec, inp)
    assert out.locked
    rate = np.asarray(out.los_rate_body_dps)
    # |omega| = |v|/|r| = 50/1000 = 0.05 rad/s = 2.864 deg/s, around body Z+.
    assert rate[2] == pytest.approx(math.degrees(0.05), rel=1e-9)


def test_rf_active_provides_range() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.kind = s_native.SeekerKind.RFActive
    spec.range_snr_exponent = 4.0
    inp = _make_inputs((2000.0, 0.0, 0.0))
    out = m.measure(spec, inp)
    assert out.locked
    assert out.range_m == pytest.approx(2000.0, rel=1e-9)


def test_rf_semi_active_blocks_when_illuminator_off() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.kind = s_native.SeekerKind.RFSemiActive
    inp = _make_inputs((2000.0, 0.0, 0.0))
    inp.illuminator_on = False
    out = m.measure(spec, inp)
    assert not out.locked
    assert out.fail_reason == s_native.SeekerFailReason.IlluminatorOff


def test_optical_blocks_at_night() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.kind = s_native.SeekerKind.Optical
    spec.daylight_zenith_max_rad = math.pi / 2.0
    inp = _make_inputs((500.0, 0.0, 0.0))
    inp.sun_zenith_rad = 2.5
    out = m.measure(spec, inp)
    assert not out.locked
    assert out.fail_reason == s_native.SeekerFailReason.DaylightFailure


def test_multispectral_ignores_daylight_gate() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.kind = s_native.SeekerKind.Multispectral
    inp = _make_inputs((500.0, 0.0, 0.0))
    inp.sun_zenith_rad = 3.0
    out = m.measure(spec, inp)
    assert out.locked


def test_jamming_blocks_rf_active() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.kind = s_native.SeekerKind.RFActive
    inp = _make_inputs((2000.0, 0.0, 0.0))
    inp.countermeasure = True
    out = m.measure(spec, inp)
    assert not out.locked
    assert out.fail_reason == s_native.SeekerFailReason.Jammed


def test_out_of_fov_with_narrow_fov() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.fov_half_angle_rad = math.radians(5.0)
    # Target due east — well outside ±5°.
    inp = _make_inputs((0.0, 500.0, 0.0))
    out = m.measure(spec, inp)
    assert not out.locked
    assert out.fail_reason == s_native.SeekerFailReason.OutOfFov


def test_noise_zero_samples_yield_clean_los() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec(noise=True)
    inp = _make_inputs((500.0, 0.0, 0.0))
    out = m.measure(spec, inp)
    assert out.locked
    np.testing.assert_allclose(np.asarray(out.los_unit_body),
                               np.array([1.0, 0.0, 0.0]),
                               rtol=1e-9, atol=1e-9)


def test_noise_one_sigma_perturbs_los() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.arw_sigma_rad = 0.05
    spec.bias_sigma_rad = 0.0
    inp = _make_inputs((500.0, 0.0, 0.0))
    inp.arw_body = [0.0, 1.0, 0.0]
    out = m.measure(spec, inp)
    assert out.locked
    los = np.asarray(out.los_unit_body)
    assert abs(los[1]) > 1e-3


# ─────────────────────── Spec validation parity ─────────────────────


def test_zero_fov_raises() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.fov_half_angle_rad = 0.0
    inp = _make_inputs((500.0, 0.0, 0.0))
    with pytest.raises(ValueError):
        m.measure(spec, inp)


def test_invalid_range_bounds_raise() -> None:
    m = s_native.SeekerModel()
    spec = _make_ir_spec()
    spec.min_range_m = 100.0
    spec.max_range_m = 50.0
    inp = _make_inputs((500.0, 0.0, 0.0))
    with pytest.raises(ValueError):
        m.measure(spec, inp)
