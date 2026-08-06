# SPDX-License-Identifier: Apache-2.0
"""R3.8.3 parity tests — Python bindings vs the C++ ground truth.

@req SR-SPN-001 @req SR-SPN-002 @req SR-SPN-003 @req SR-SPN-004 @req SR-SPN-005

Each test compares the C++ helper bound through pybind11 against an
independent pure-Python implementation of the same closed-form formula.
Tolerance is `pytest.approx(rel=1e-12)` — well inside the ULP ≤ 4 budget
required for DAL B parity.
"""

from __future__ import annotations

import math

import pytest

from m13_py import spin


PI = math.pi


# ─────────────────────── Pure-Python ground truth ──────────────────────

def py_magnus_force(Cyp: float, Czp: float, q: float, S: float,
                    D: float, omega: float, V: float, beta: float):
    """Magnus body-frame force vector (X, Y, Z), N."""
    if V <= 0.0 or q <= 0.0 or D <= 0.0 or S <= 0.0 or omega == 0.0:
        return (0.0, 0.0, 0.0)
    k = q * S * omega * D / V
    return (0.0, Cyp * k, -Czp * k * math.sin(beta))


def py_precession(I_x: float, omega: float, tau_y: float, tau_z: float):
    if I_x <= 0.0 or omega == 0.0:
        return (0.0, 0.0, 0.0)
    H = I_x * omega
    return (0.0, -tau_z / H, +tau_y / H)


def py_decay(Clp: float, q: float, S: float, D: float,
             I_x: float, omega: float) -> float:
    if q <= 0.0 or S <= 0.0 or D <= 0.0 or I_x <= 0.0 or omega == 0.0:
        return 0.0
    return (Clp * q * S * D / I_x) * omega


def py_sg(I_x: float, I_y: float, omega: float, q: float,
          S: float, D: float, Cma: float) -> float:
    if omega == 0.0 or q <= 0.0 or I_y <= 0.0 or D <= 0.0 or S <= 0.0 or Cma <= 0.0:
        return 0.0
    H = I_x * omega
    denom = 4.0 * I_y * q * S * D * Cma
    if denom <= 0.0:
        return 0.0
    return (H * H) / denom


def make_spec(*, ref_area: float = 0.0):
    s = spin.SpinStabilizationSpec()
    s.name                          = "default"
    s.body_diameter_m               = 0.10
    s.reference_area_m2             = ref_area
    s.I_x_kg_m2                     = 0.05
    s.I_y_kg_m2                     = 0.50
    s.magnus_coeff_y_per_rad        = 0.20
    s.magnus_coeff_z_per_rad        = 0.20
    s.pitching_moment_coeff_alpha   = 2.5
    s.rolling_damping_coeff         = -0.05
    s.min_airspeed_m_s              = 1.0
    s.min_spin_rate_rad_s           = 1.0
    return s


def make_inputs(*, omega: float = 50.0 * 2.0 * PI, beta: float = 0.05,
                V: float = 270.0, q: float = 0.5 * 1.225 * 270.0 ** 2,
                tau_y: float = 0.0, tau_z: float = 0.0):
    inp = spin.SpinStabilizationInputs()
    inp.omega_spin_rad_s    = omega
    inp.sideslip_rad        = beta
    inp.airspeed_m_s        = V
    inp.dynamic_pressure_pa = q
    inp.applied_torque_y_Nm = tau_y
    inp.applied_torque_z_Nm = tau_z
    return inp


# ────────────────────── Construction guards (5) ──────────────────────────

def test_rejects_zero_diameter():
    s = make_spec()
    s.body_diameter_m = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)
    s.body_diameter_m = -0.05
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)


def test_rejects_zero_inertia():
    s = make_spec()
    s.I_x_kg_m2 = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)
    s = make_spec()
    s.I_y_kg_m2 = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)


def test_rejects_non_positive_cma():
    s = make_spec()
    s.pitching_moment_coeff_alpha = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)
    s.pitching_moment_coeff_alpha = -0.5
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)


def test_rejects_non_positive_floors():
    s = make_spec()
    s.min_airspeed_m_s = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)
    s = make_spec()
    s.min_spin_rate_rad_s = 0.0
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)


def test_rejects_negative_reference_area():
    s = make_spec()
    s.reference_area_m2 = -1e-3
    with pytest.raises(Exception):
        spin.SpinStabilizationModel(s)


# ─────────── Reference area auto-derive (1) ─────────────────────────────

def test_reference_area_auto_derived_from_diameter():
    s = make_spec()
    s.body_diameter_m   = 0.20
    s.reference_area_m2 = 0.0
    m = spin.SpinStabilizationModel(s)
    expected = PI * (0.10 ** 2)
    assert m.spec.reference_area_m2 == pytest.approx(expected, rel=1e-15)


# ────────────────────── Magnus formula (5) ──────────────────────────────

def test_magnus_zero_at_zero_airspeed():
    fx, fy, fz = spin.magnus_force_body(
        Cyp=0.20, Czp=0.20, q_pa=44651.25, S_ref_m2=0.00785,
        D_m=0.10, omega_spin_rad_s=314.16, V_inf_m_s=0.0,
        sideslip_rad=0.05)
    assert (fx, fy, fz) == (0.0, 0.0, 0.0)


def test_magnus_zero_at_zero_spin():
    fx, fy, fz = spin.magnus_force_body(
        Cyp=0.20, Czp=0.20, q_pa=44651.25, S_ref_m2=0.00785,
        D_m=0.10, omega_spin_rad_s=0.0, V_inf_m_s=270.0,
        sideslip_rad=0.05)
    assert (fx, fy, fz) == (0.0, 0.0, 0.0)


def test_magnus_matches_pure_python():
    # Sweep across a few representative cases.
    cases = [
        # (Cyp, Czp, q,   S,        D,    ω,      V,    β)
        (0.20, 0.20, 4.5e4, 0.00785, 0.10, 314.16, 270.0, 0.05),
        (0.10, 0.30, 1.0e4, 0.012,   0.12,  50.0, 100.0, 0.0),
        (0.50, 0.40, 8.0e4, 0.005,   0.08, 600.0, 320.0, 0.20),
        (0.20, 0.20, 4.5e4, 0.00785, 0.10, -200.0, 270.0, -0.10),  # negative spin
    ]
    for Cyp, Czp, q, S, D, om, V, beta in cases:
        cpp = spin.magnus_force_body(Cyp=Cyp, Czp=Czp, q_pa=q, S_ref_m2=S,
                                     D_m=D, omega_spin_rad_s=om,
                                     V_inf_m_s=V, sideslip_rad=beta)
        py = py_magnus_force(Cyp, Czp, q, S, D, om, V, beta)
        assert tuple(cpp) == pytest.approx(py, rel=1e-12, abs=1e-15)


def test_magnus_z_scales_with_sin_beta():
    common = dict(Cyp=0.20, Czp=0.20, q_pa=44651.25, S_ref_m2=0.00785,
                  D_m=0.10, omega_spin_rad_s=314.16, V_inf_m_s=270.0)
    f1 = spin.magnus_force_body(**common, sideslip_rad=0.0)
    f2 = spin.magnus_force_body(**common, sideslip_rad=0.10)
    # Y unchanged.
    assert f1[1] == pytest.approx(f2[1], rel=1e-12)
    # Z proportional to sin(β).
    expected_z = -0.20 * (44651.25 * 0.00785 * 314.16 * 0.10 / 270.0) * math.sin(0.10)
    assert f2[2] == pytest.approx(expected_z, rel=1e-12)


def test_magnus_sign_flips_with_spin():
    common = dict(Cyp=0.20, Czp=0.20, q_pa=44651.25, S_ref_m2=0.00785,
                  D_m=0.10, V_inf_m_s=270.0, sideslip_rad=0.10)
    pos = spin.magnus_force_body(omega_spin_rad_s=300.0, **common)
    neg = spin.magnus_force_body(omega_spin_rad_s=-300.0, **common)
    assert neg[1] == pytest.approx(-pos[1], rel=1e-12)
    assert neg[2] == pytest.approx(-pos[2], rel=1e-12)


# ────────────────────── Precession (3) ──────────────────────────────────

def test_precession_zero_at_zero_spin():
    w = spin.precession_omega_body(
        I_x_kg_m2=0.05, omega_spin_rad_s=0.0,
        tau_y_Nm=1.0, tau_z_Nm=1.0)
    assert tuple(w) == (0.0, 0.0, 0.0)


def test_precession_inverse_to_spin():
    common = dict(I_x_kg_m2=0.05, tau_y_Nm=0.5, tau_z_Nm=0.0)
    w1 = spin.precession_omega_body(omega_spin_rad_s=100.0, **common)
    w2 = spin.precession_omega_body(omega_spin_rad_s=200.0, **common)
    assert w2[2] == pytest.approx(0.5 * w1[2], rel=1e-12)


def test_precession_matches_pure_python():
    cases = [
        (0.05,  100.0,  0.5, 0.0),
        (0.05, -100.0,  0.5, 0.0),
        (0.05,  100.0,  0.0, 0.7),
        (0.10,  500.0,  1.2, -0.8),
    ]
    for I_x, om, ty, tz in cases:
        cpp = spin.precession_omega_body(
            I_x_kg_m2=I_x, omega_spin_rad_s=om,
            tau_y_Nm=ty, tau_z_Nm=tz)
        py = py_precession(I_x, om, ty, tz)
        assert tuple(cpp) == pytest.approx(py, rel=1e-12, abs=1e-15)


# ────────────────────── Spin decay (3) ──────────────────────────────────

def test_decay_zero_at_zero_dynamic_pressure():
    r = spin.spin_decay_rate_rad_s2(
        Clp=-0.05, q_pa=0.0, S_ref_m2=0.00785, D_m=0.10,
        I_x_kg_m2=0.05, omega_spin_rad_s=300.0)
    assert r == 0.0


def test_decay_zero_at_zero_spin():
    r = spin.spin_decay_rate_rad_s2(
        Clp=-0.05, q_pa=4.5e4, S_ref_m2=0.00785, D_m=0.10,
        I_x_kg_m2=0.05, omega_spin_rad_s=0.0)
    assert r == 0.0


def test_decay_matches_pure_python():
    cases = [
        # (Clp,   q,      S,       D,    I_x,   ω)
        (-0.05, 4.5e4, 0.00785, 0.10, 0.05,  300.0),
        (-0.10, 1.0e3, 0.005,   0.08, 0.04,   80.0),
        ( 0.0,  5.0e4, 0.01,    0.12, 0.06,  500.0),    # zero damping
        (-0.05, 4.5e4, 0.00785, 0.10, 0.05, -300.0),    # negative spin
    ]
    for Clp, q, S, D, I_x, om in cases:
        cpp = spin.spin_decay_rate_rad_s2(
            Clp=Clp, q_pa=q, S_ref_m2=S, D_m=D,
            I_x_kg_m2=I_x, omega_spin_rad_s=om)
        py = py_decay(Clp, q, S, D, I_x, om)
        assert cpp == pytest.approx(py, rel=1e-12, abs=1e-15)


# ────────── Stability factor + verdict (4) ──────────────────────────────

def test_sg_grows_with_spin_squared():
    common = dict(I_x_kg_m2=0.05, I_y_kg_m2=0.50, q_pa=4.5e4,
                  S_ref_m2=0.00785, D_m=0.10, Cma=2.5)
    sg1 = spin.stability_factor_sg(omega_spin_rad_s=200.0, **common)
    sg2 = spin.stability_factor_sg(omega_spin_rad_s=400.0, **common)
    assert sg2 / sg1 == pytest.approx(4.0, rel=1e-12)


def test_sg_matches_pure_python():
    cases = [
        # (I_x,  I_y,  ω,    q,      S,        D,    Cma)
        (0.05, 0.50,  314.16, 4.5e4, 0.00785, 0.10, 2.5),
        (0.10, 1.00,  500.0,  1.0e4, 0.012,   0.12, 3.0),
        (0.05, 0.50, -314.16, 4.5e4, 0.00785, 0.10, 2.5),  # negative spin
    ]
    for I_x, I_y, om, q, S, D, Cma in cases:
        cpp = spin.stability_factor_sg(
            I_x_kg_m2=I_x, I_y_kg_m2=I_y, omega_spin_rad_s=om,
            q_pa=q, S_ref_m2=S, D_m=D, Cma=Cma)
        py = py_sg(I_x, I_y, om, q, S, D, Cma)
        assert cpp == pytest.approx(py, rel=1e-12, abs=1e-15)


def test_verdict_unstable_marginal_stable():
    m = spin.SpinStabilizationModel(make_spec())

    # Unstable — small ω, large q.
    inp_u = make_inputs(omega=1.5, q=5.0e4)
    s_u = m.evaluate(inp_u)
    assert s_u.stability_factor_sg < 1.0
    assert m.verdict(inp_u, s_u) == spin.SpinVerdict.Unstable

    # Marginal — ω chosen so Sg ≈ 1.44.
    sp = m.spec
    q_marg = 5.0e3
    denom = 4.0 * sp.I_y_kg_m2 * q_marg * sp.reference_area_m2 \
            * sp.body_diameter_m * sp.pitching_moment_coeff_alpha
    om_sg1 = math.sqrt(denom) / sp.I_x_kg_m2
    inp_m = make_inputs(omega=1.2 * om_sg1, q=q_marg)
    s_m = m.evaluate(inp_m)
    assert 1.0 <= s_m.stability_factor_sg < 2.0
    assert m.verdict(inp_m, s_m) == spin.SpinVerdict.Marginal

    # Stable — large ω.
    inp_s = make_inputs(omega=80.0 * 2.0 * PI)
    s_s = m.evaluate(inp_s)
    assert s_s.stability_factor_sg >= 2.0
    assert m.verdict(inp_s, s_s) == spin.SpinVerdict.Stable


def test_evaluate_end_to_end_matches_helpers():
    m = spin.SpinStabilizationModel(make_spec())
    inp = make_inputs(tau_y=0.4, tau_z=-0.2)
    out = m.evaluate(inp)
    sp  = m.spec

    # Magnus
    py_F = py_magnus_force(
        sp.magnus_coeff_y_per_rad, sp.magnus_coeff_z_per_rad,
        inp.dynamic_pressure_pa, sp.reference_area_m2,
        sp.body_diameter_m, inp.omega_spin_rad_s,
        inp.airspeed_m_s, inp.sideslip_rad)
    assert tuple(out.magnus_force_body_N) == pytest.approx(py_F, rel=1e-12, abs=1e-15)

    # Precession
    py_w = py_precession(sp.I_x_kg_m2, inp.omega_spin_rad_s,
                         inp.applied_torque_y_Nm, inp.applied_torque_z_Nm)
    assert tuple(out.precession_omega_body_rad_s) == pytest.approx(py_w, rel=1e-12, abs=1e-15)

    # Decay
    py_r = py_decay(sp.rolling_damping_coeff, inp.dynamic_pressure_pa,
                    sp.reference_area_m2, sp.body_diameter_m,
                    sp.I_x_kg_m2, inp.omega_spin_rad_s)
    assert out.spin_decay_rate_rad_s2 == pytest.approx(py_r, rel=1e-12, abs=1e-15)

    # Sg
    py_g = py_sg(sp.I_x_kg_m2, sp.I_y_kg_m2, inp.omega_spin_rad_s,
                 inp.dynamic_pressure_pa, sp.reference_area_m2,
                 sp.body_diameter_m, sp.pitching_moment_coeff_alpha)
    assert out.stability_factor_sg == pytest.approx(py_g, rel=1e-12, abs=1e-15)


# ────────────────── Insufficient regime (2) ─────────────────────────────

def test_verdict_insufficient_below_airspeed_floor():
    m = spin.SpinStabilizationModel(make_spec())
    inp = make_inputs(V=0.5)
    s = m.evaluate(inp)
    assert s.stability_factor_sg == 0.0
    assert tuple(s.magnus_force_body_N) == (0.0, 0.0, 0.0)
    assert m.verdict(inp, s) == spin.SpinVerdict.Insufficient


def test_verdict_insufficient_below_spin_floor():
    m = spin.SpinStabilizationModel(make_spec())
    inp = make_inputs(omega=0.5)
    s = m.evaluate(inp)
    assert s.stability_factor_sg == 0.0
    assert tuple(s.precession_omega_body_rad_s) == (0.0, 0.0, 0.0)
    assert m.verdict(inp, s) == spin.SpinVerdict.Insufficient


# ────────────────────────── Labels (1) ──────────────────────────────────

def test_verdict_labels_match():
    assert spin.spin_verdict_label(spin.SpinVerdict.Unstable)     == "unstable"
    assert spin.spin_verdict_label(spin.SpinVerdict.Marginal)     == "marginal"
    assert spin.spin_verdict_label(spin.SpinVerdict.Stable)       == "stable"
    assert spin.spin_verdict_label(spin.SpinVerdict.Insufficient) == "insufficient"
