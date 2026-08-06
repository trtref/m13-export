# SPDX-License-Identifier: Apache-2.0
"""R3.6.2 parity tests — Python bindings vs the C++ ground truth.

The C++ side is the source of truth.  This file re-derives the structural
envelope check in pure Python and compares against the bound C++ result.
@req SR-PER-002, SR-STR-001, SR-STR-002, SR-STR-003
"""

from __future__ import annotations

import math

import pytest

from m13_py import structural as s_native


G0 = 9.80665


# ─────────────────────── Default spec helper ────────────────────────


def _spec(**overrides):
    s = s_native.StructuralSpec()
    s.airframe_material = "aluminum_6061_t6"
    s.material_strength_source = "qualified_test_fixture"
    s.material_strengths_qualified = True
    s.q_alpha_limit_pa_rad = 5.0e5
    s.axial_g_limit = 25.0
    s.lateral_g_limit = 18.0
    s.bending_moment_limit_Nm = 0.0
    s.ultimate_stress_pa = 310.0e6
    s.yield_stress_pa = 276.0e6
    s.wall_thickness_m = 0.0025
    s.tube_outer_radius_m = 0.075
    s.safety_factor_ultimate = 1.5
    s.safety_factor_yield = 1.25
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def _loads(**overrides):
    l = s_native.StructuralLoads()
    for k, v in overrides.items():
        setattr(l, k, v)
    return l


# ─────────────────────── Section geometry parity ────────────────────


@pytest.mark.parametrize(
    "R, t",
    [
        (0.075, 0.0025),
        (0.05, 0.005),
        (0.10, 0.001),
        (0.20, 0.020),
    ],
)
def test_tube_section_area_parity(R: float, t: float) -> None:
    a_cpp = s_native.tube_section_area_m2(R, t)
    R_inner = R - t
    a_py = math.pi * (R * R - R_inner * R_inner)
    assert a_cpp == pytest.approx(a_py, rel=1e-12)


@pytest.mark.parametrize(
    "R, t",
    [
        (0.075, 0.0025),
        (0.05, 0.005),
        (0.10, 0.001),
        (0.20, 0.020),
    ],
)
def test_tube_section_inertia_parity(R: float, t: float) -> None:
    i_cpp = s_native.tube_section_inertia_m4(R, t)
    R_inner = R - t
    i_py = (math.pi / 4.0) * (R**4 - R_inner**4)
    assert i_cpp == pytest.approx(i_py, rel=1e-12)


def test_invalid_geometry_returns_zero() -> None:
    assert s_native.tube_section_area_m2(0.0, 0.0025) == 0.0
    assert s_native.tube_section_area_m2(0.05, 0.0) == 0.0
    assert s_native.tube_section_area_m2(0.05, 0.10) == 0.0


# ─────────────────────── Stress formulas parity ─────────────────────


def test_axial_stress_formula() -> None:
    mass = 80.0
    a = 25.0 * G0
    A = 0.001
    sigma_cpp = s_native.axial_stress_pa(mass, a, A)
    sigma_py = mass * a / A
    assert sigma_cpp == pytest.approx(sigma_py, rel=1e-12)


def test_bending_stress_formula() -> None:
    M = 500.0
    R = 0.05
    I = s_native.tube_section_inertia_m4(R, 0.005)
    sigma_cpp = s_native.bending_stress_pa(M, R, I)
    sigma_py = M * R / I
    assert sigma_cpp == pytest.approx(sigma_py, rel=1e-12)


# ─────────────────────── Q-alpha verdict parity ─────────────────────


@pytest.mark.parametrize(
    "q, alpha, expect_violated",
    [
        (50_000.0, 0.05, False),
        (1_000_000.0, 1.0, True),
        (1.0, 1.0, False),
        (1e6, -1.0, True),  # sign-agnostic
    ],
)
def test_q_alpha_verdict(q: float, alpha: float, expect_violated: bool) -> None:
    sm = s_native.StructuralModel(_spec())
    chk = sm.check_envelope(_loads(dynamic_pressure_pa=q,
                                   angle_of_attack_rad=alpha))
    if expect_violated:
        # When q*|alpha| breaches the limit the verdict should be one of
        # Exceeded / Catastrophic and envelope_violated should be True.
        assert chk.envelope_violated
        assert chk.q_alpha_verdict in (
            s_native.StructuralVerdict.Exceeded,
            s_native.StructuralVerdict.Catastrophic,
        )
    else:
        assert chk.q_alpha_verdict == s_native.StructuralVerdict.Nominal


def test_q_alpha_margin_matches_python_ratio() -> None:
    sm = s_native.StructuralModel(_spec())
    q, alpha = 100_000.0, 0.5
    chk = sm.check_envelope(_loads(dynamic_pressure_pa=q,
                                   angle_of_attack_rad=alpha))
    py_margin = (5.0e5) / (q * abs(alpha))
    assert chk.q_alpha_margin == pytest.approx(py_margin, rel=1e-12)


# ─────────────────────── Axial / lateral parity ─────────────────────


def test_axial_g_margin_matches_limit_over_load() -> None:
    sm = s_native.StructuralModel(_spec())
    chk = sm.check_envelope(_loads(axial_g=10.0))
    assert chk.axial_g_margin == pytest.approx(25.0 / 10.0, rel=1e-12)
    assert chk.axial_g_verdict == s_native.StructuralVerdict.Nominal


def test_axial_g_negative_uses_abs_value() -> None:
    sm = s_native.StructuralModel(_spec())
    pos = sm.check_envelope(_loads(axial_g=15.0))
    neg = sm.check_envelope(_loads(axial_g=-15.0))
    assert pos.axial_g_margin == pytest.approx(neg.axial_g_margin)


def test_lateral_g_breach_flagged() -> None:
    sm = s_native.StructuralModel(_spec())
    chk = sm.check_envelope(_loads(lateral_g=20.0))
    assert chk.envelope_violated
    assert chk.lateral_g_verdict != s_native.StructuralVerdict.Nominal


# ─────────────────────── Bending / stress parity ────────────────────


def test_bending_disabled_when_limit_zero() -> None:
    spec = _spec(tube_outer_radius_m=0.0, wall_thickness_m=0.0)
    sm = s_native.StructuralModel(spec)
    chk = sm.check_envelope(_loads(bending_moment_Nm=1e9))
    assert chk.bending_moment_verdict == s_native.StructuralVerdict.Disabled
    assert chk.stress_verdict == s_native.StructuralVerdict.Disabled
    assert not chk.envelope_violated


def test_stress_axis_uses_bending_geometry() -> None:
    sm = s_native.StructuralModel(_spec())
    M = 1000.0
    chk = sm.check_envelope(
        _loads(bending_moment_Nm=M, section_resultants_qualified=True)
    )
    R = 0.075
    I = s_native.tube_section_inertia_m4(R, 0.0025)
    sigma_py = M * R / I
    allow = 310e6 / 1.5
    py_margin = allow / sigma_py
    assert chk.stress_margin == pytest.approx(py_margin, rel=1e-12)


# ─────────────────────── Composite verdict parity ───────────────────


def test_worst_margin_is_minimum_axis_margin() -> None:
    sm = s_native.StructuralModel(_spec())
    loads = _loads(
        dynamic_pressure_pa=100_000.0,
        angle_of_attack_rad=1.0,
        axial_g=16.0,
        lateral_g=4.5,
    )
    chk = sm.check_envelope(loads)
    candidates = [
        chk.q_alpha_margin,
        chk.axial_g_margin,
        chk.lateral_g_margin,
    ]
    assert chk.worst_margin == pytest.approx(min(candidates), rel=1e-12)


def test_zero_qalpha_limit_disables_unauthored_axis() -> None:
    model = s_native.StructuralModel(_spec(q_alpha_limit_pa_rad=0.0))
    check = model.check_envelope(
        _loads(dynamic_pressure_pa=1e9, angle_of_attack_rad=1.0)
    )
    assert check.q_alpha_verdict == s_native.StructuralVerdict.Disabled


def test_unqualified_rigid_body_resultants_emit_no_margin() -> None:
    model = s_native.StructuralModel(_spec())
    check = model.check_envelope(
        _loads(
            axial_force_N=12_000.0,
            bending_moment_Nm=2_500.0,
            torsional_moment_Nm=300.0,
            section_resultants_qualified=False,
        )
    )
    assert check.von_mises_stress_pa > check.bending_stress_pa
    assert not check.stress_margin_available
    assert check.stress_verdict == s_native.StructuralVerdict.Disabled


def test_wall_thickness_changes_raw_stress_a_b_a() -> None:
    """Rule #99: wall authoring has a measured, repeatable diagnostic effect."""

    loads = _loads(
        axial_force_N=12_000.0,
        bending_moment_Nm=2_500.0,
        torsional_moment_Nm=300.0,
        section_resultants_qualified=False,
    )

    def stress(wall_m: float) -> float:
        return s_native.StructuralModel(
            _spec(wall_thickness_m=wall_m)
        ).check_envelope(loads).von_mises_stress_pa

    thin_a1 = stress(0.001)
    thick_b = stress(0.004)
    thin_a2 = stress(0.001)
    assert thin_a1 == pytest.approx(thin_a2, rel=0.0, abs=0.0)
    assert thick_b < thin_a1 * 0.35


def test_constructor_rejects_wall_thicker_than_radius() -> None:
    with pytest.raises(ValueError):
        s_native.StructuralModel(
            _spec(tube_outer_radius_m=0.05, wall_thickness_m=0.10))
