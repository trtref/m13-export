"""Tests for :mod:`m13_py.server.local_plant_factory` (Session 3 — §11 G3 gates).

Covers the G3 acceptance gates from ``GAIN_SCHEDULING_MASTER_PLAN.md``:

  G3.1  transfer functions are finite;
  G3.2  every physical input moves the plant in the expected direction (Rule #99);
  G3.3  the roll channel comes from the derivatives (Lp from Clp), never a
        generic tau; no-authority ⇒ ``off_no_authority``;
  G3.4  ONE design/margin plant — the pitch state-space is byte-identical to the
        one :func:`controls_design._pitch_plant` hands the margin solver;
  G3.5  the Session-2 monotone interp reaches the plant (off-knot ≠ nearest;
        at-knot physics identical) + out-of-domain reject + determinism.

@req SR-DSN-GAIN-SCHED-PLANT-001 Rule #23 Rule #99 Rule #20 Rule #13
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from m13_py.server import controls_design as cd
from m13_py.server import local_plant_factory as lpf

PRESET = "Qabthah1"        # aero covers Mach 0.1..1.0 (a stable fin airframe)
KNOT_MACH = 0.5            # an exact Mach knot in the Qabthah1 aero grid
ALT = 1000.0


# ── G3.4 — single design/margin plant (bit-exact bridge) ─────────────────────
def test_nearest_bridge_is_bit_exact_with_pitch_plant():
    """``aero_interp='nearest'`` reproduces EXACTLY the pitch state-space the
    margin solver builds from ``_build_airframe_at_point`` + ``_pitch_plant`` —
    one plant, one source (Rule #23; §11 G3 single-hash gate)."""
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="nearest")

    af = cd._build_airframe_at_point(PRESET, KNOT_MACH, ALT)
    limits = cd._resolve_pid_physical_limits(PRESET)
    tau = limits.get("tau_servo_s") if limits else None
    A, B, C = cd._pitch_plant(af, tau)

    assert np.allclose(np.asarray(plant.pitch_a), A, atol=0.0, rtol=0.0)
    assert np.allclose(np.asarray(plant.pitch_b), B, atol=0.0, rtol=0.0)
    assert np.allclose(np.asarray(plant.pitch_c), C, atol=0.0, rtol=0.0)
    # the servo lag the plant resolved is the SAME one the margin path uses
    assert plant.tau_servo_s == tau


def test_design_and_margin_plant_share_one_hash():
    """Two builds at the same condition ⇒ identical ``content_sha256`` (the
    schedule synthesiser and any re-derivation must agree — Rule #20)."""
    a = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="nearest")
    b = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="nearest")
    assert a.content_sha256 == b.content_sha256


# ── G3.1 — transfer functions finite ─────────────────────────────────────────
def test_pitch_transfer_functions_are_finite():
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT)
    for tf in (plant.rate_over_moment, plant.attitude_over_moment,
               plant.accel_over_moment):
        assert tf.is_finite
        assert all(math.isfinite(c) for c in tf.num)
        assert all(math.isfinite(c) for c in tf.den)
        assert tf.den[0] == 1.0  # monic characteristic polynomial


def test_char_poly_matches_plant_eigenvalues():
    """The Faddeev–LeVerrier denominator == the plant's characteristic poly
    (poles = eig A) — the numpy-only ss→tf is correct (Rule #20 determinism,
    no scipy)."""
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="nearest")
    A = np.asarray(plant.pitch_a)
    den_np = np.poly(A)  # monic char poly, descending powers
    assert np.allclose(plant.rate_over_moment.den, den_np, atol=1e-6)


def test_faddeev_leverrier_known_system():
    """Textbook check: A=[[0,1],[-2,-3]] ⇒ den=s²+3s+2, poles {-1,-2}."""
    A = ((0.0, 1.0), (-2.0, -3.0))
    B = ((0.0,), (1.0,))
    tf = lpf._ss_to_tf_siso(A, B, (1.0, 0.0), "x")
    assert np.allclose(tf.den, [1.0, 3.0, 2.0])
    poles = sorted(re for (re, im) in tf.poles)
    assert np.allclose(poles, [-2.0, -1.0])


# ── G3.2 — Rule #99: physical inputs move the plant ──────────────────────────
def test_altitude_increase_weakens_the_plant():
    """Higher altitude ⇒ lower dynamic pressure ⇒ weaker restoring moment,
    slower airframe mode, weaker roll damping + control authority (Rule #99).
    q̄ is the single physical driver — every dependent output must follow it."""
    low = lpf.build_local_plant(PRESET, KNOT_MACH, 0.0)
    high = lpf.build_local_plant(PRESET, KNOT_MACH, 9000.0)

    assert high.q_bar_pa < low.q_bar_pa
    assert abs(high.m_alpha) < abs(low.m_alpha)
    assert high.omega_af_rad_s < low.omega_af_rad_s
    assert high.pitch_moment_avail_nm < low.pitch_moment_avail_nm
    assert abs(high.roll.lp_per_s) < abs(low.roll.lp_per_s)
    assert high.roll.moment_avail_nm < low.roll.moment_avail_nm


def test_larger_restoring_moment_speeds_the_airframe_mode():
    """A stronger static-stability derivative m_α ⇒ a faster short-period pole
    (Rule #99 at the plant-construction level: the derivative IS the input)."""
    af = cd._build_airframe_at_point(PRESET, KNOT_MACH, ALT)
    stiffer = dataclasses.replace(
        af, m_alpha=af.m_alpha * 4.0,
        omega_af_rad_s=math.sqrt(abs(af.m_alpha * 4.0)),
    )
    A0, B0, C0 = cd._pitch_plant(af, None)
    A1, B1, C1 = cd._pitch_plant(stiffer, None)
    fast0 = max(abs(z) for z in np.linalg.eigvals(A0))
    fast1 = max(abs(z) for z in np.linalg.eigvals(A1))
    assert fast1 > fast0


def test_pitch_damping_moves_the_plant():
    """A larger |m_q| ⇒ a more negative real part on the short-period pair
    (Rule #99 — Cmq reaches the plant through m_q)."""
    af = cd._build_airframe_at_point(PRESET, KNOT_MACH, ALT)
    damped = dataclasses.replace(af, m_q=af.m_q * 3.0)
    A0, _, _ = cd._pitch_plant(af, None)
    A1, _, _ = cd._pitch_plant(damped, None)
    # short-period eigenvalues: the damped plant's dominant pole is faster-decaying
    r0 = min(z.real for z in np.linalg.eigvals(A0))
    r1 = min(z.real for z in np.linalg.eigvals(A1))
    assert r1 < r0


# ── G3.3 — roll from derivatives, never a generic tau ────────────────────────
def test_roll_channel_is_derived_not_a_generic_tau():
    """Qabthah1 carries real roll authority ⇒ verdict ``scheduled`` with
    Lp derived from the tabulated Clp (sign follows Clp) and a real Cll_δ."""
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT)
    roll = plant.roll
    assert roll.verdict == "scheduled"
    assert roll.cll_delta_per_rad is not None
    # Lp = q̄·S·d²·Clp/(2V·Ixx) — sign tracks Clp (physical roll damping < 0)
    assert math.copysign(1.0, roll.lp_per_s) == math.copysign(1.0, roll.clp_per_rad)
    assert roll.lp_per_s != 0.0
    assert roll.rate_over_moment.is_finite
    assert roll.attitude_over_moment.is_finite


def test_roll_first_order_transfer_function_shape():
    """The roll TF is the exact first-order form p/M = (1/Ixx)/(s − Lp) —
    a real damping pole, NOT a synthetic time constant."""
    lp, ixx = -0.5, 2.0
    A = ((lp, 0.0), (1.0, 0.0))
    B = ((1.0 / ixx,), (0.0,))
    tf = lpf._ss_to_tf_siso(A, B, (1.0, 0.0), "p")
    # den = s² − Lp·s ; num = (1/Ixx)·s
    assert np.allclose(tf.den, [1.0, -lp, 0.0])
    assert np.allclose(tf.num, [1.0 / ixx, 0.0])
    poles = sorted(re for (re, im) in tf.poles)
    assert np.allclose(poles, [lp, 0.0])  # roll-damping pole + φ integrator


def test_roll_off_when_include_roll_false():
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, include_roll=False)
    assert plant.roll.verdict == "absent_table"
    assert plant.roll.moment_avail_nm == 0.0
    assert plant.roll.rate_over_moment is None


# ── G3.5 — monotone interp reaches the plant + domain + determinism ──────────
def test_monotone_matches_nearest_physics_at_a_knot():
    """At an exact Mach knot the monotone interp returns the knot row verbatim,
    so the derived plant physics are byte-identical to the nearest path (the
    ``aero_interp`` provenance label is the only hash difference)."""
    near = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="nearest")
    mono = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="monotone")
    for f in ("m_alpha", "m_q", "m_delta", "z_alpha", "z_delta", "l_alpha",
              "omega_af_rad_s", "q_bar_pa"):
        assert getattr(near, f) == getattr(mono, f), f
    assert np.allclose(np.asarray(near.pitch_a), np.asarray(mono.pitch_a),
                       atol=0.0, rtol=0.0)
    assert near.roll.lp_per_s == mono.roll.lp_per_s


def test_monotone_differs_from_nearest_off_knot():
    """Off a knot the monotone linear interpolation and the nearest-Mach reuse
    disagree — the Session-2 interp genuinely reaches the plant (Rule #99)."""
    off = 0.55  # between two aero knots
    mono = lpf.build_local_plant(PRESET, off, ALT, aero_interp="monotone")
    near = lpf.build_local_plant(PRESET, off, ALT, aero_interp="nearest")
    assert mono.content_sha256 != near.content_sha256
    assert mono.m_alpha != near.m_alpha


def test_out_of_domain_mach_rejected_by_name():
    with pytest.raises(lpf.LocalPlantError):
        lpf.build_local_plant(PRESET, 5.0, ALT, aero_interp="monotone")
    with pytest.raises(lpf.LocalPlantError):
        lpf.build_local_plant(PRESET, 5.0, ALT, aero_interp="nearest")


def test_nan_inputs_rejected():
    for bad in (float("nan"), float("inf")):
        with pytest.raises(lpf.LocalPlantError):
            lpf.build_local_plant(PRESET, bad, ALT)
    with pytest.raises(lpf.LocalPlantError):
        lpf.build_local_plant(PRESET, KNOT_MACH, float("nan"))


def test_invalid_aero_interp_rejected():
    with pytest.raises(lpf.LocalPlantError):
        lpf.build_local_plant(PRESET, KNOT_MACH, ALT, aero_interp="cubic")


def test_hash_is_stable_across_a_b_a():
    """A→B→A determinism: rebuilding the first condition after a second yields
    the ORIGINAL hash (no hidden state; Rule #20)."""
    a1 = lpf.build_local_plant(PRESET, KNOT_MACH, ALT).content_sha256
    _b = lpf.build_local_plant(PRESET, 0.7, 5000.0).content_sha256
    a2 = lpf.build_local_plant(PRESET, KNOT_MACH, ALT).content_sha256
    assert a1 == a2


def test_airframe_short_period_tau_is_reciprocal_omega():
    plant = lpf.build_local_plant(PRESET, KNOT_MACH, ALT, include_roll=False)
    tau = lpf.airframe_short_period_tau_s(PRESET, KNOT_MACH, ALT)
    assert tau is not None
    assert math.isclose(tau, 1.0 / plant.omega_af_rad_s, rel_tol=1e-9)
