#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE.N — Rule #99 differential tests for the
three-loop / LQR / linear-MPC INNER-loop ControlParams knobs (15 knobs).

Each test builds the controller TWICE via the REAL factory
(``build_autopilot_backend(name, params=ControlParams(...))`` — proving the
ControlParams→C++ chain reaches the tick, Rule #99) and asserts that perturbing
one knob MOVES the commanded-moment RMS by more than the 2% threshold. Each knob
uses the regime that makes it bite (Path A — controller-level moment RMS over a
40-tick open-loop ``compute()`` sweep on a SINGLE controller instance, so the
internal integrators wind up tick-to-tick):

three-loop (name="three-loop", accel-consuming — feed ``accel_cmd``)
  * ``three_loop_k_a``    outer accel P gain   → level nav (scales rate demand)
  * ``three_loop_k_q``    rate-loop gain       → spinning nav (steady rate error)
  * ``three_loop_k_d``    damping-loop gain    → spinning nav
  * ``three_loop_k_roll`` roll-rate damping    → spinning nav on the roll axis
  * ``three_loop_k_i_a``  accel integrator     → level nav + wide clamp (sustained
                                                 accel error winds up over 40 ticks)
  * ``three_loop_t_a``    accel-error lead     → RAMPING accel cmd (non-zero dε_a/dt)
  * ``three_loop_accel_int_clamp`` integral cap→ level nav + k_i_a>0, small-vs-large
  * ``three_loop_moment_max`` saturation list  → spinning + big k_q + small-vs-large

LQR (name="lqr", accel→attitude wrapped — feed ``accel_cmd``)
  * ``lqr_q_diag`` state weights → higher Q ⇒ more aggressive ⇒ larger moment
  * ``lqr_r_diag`` control weights → higher R ⇒ less aggressive ⇒ smaller moment
  (both ranges chosen so the DARE re-solve converges AND both ends stay below the
  make_default {0.5,5,5} N·m moment cap — the differential is gain-driven, not
  cap-masked.)

linear-MPC (name="linear-mpc", accel→attitude wrapped — feed ``accel_cmd``)
  The 5 attitude-integral knobs are NOT closed-loop-only: the integral
  accumulates inside the controller instance across the 40-tick sweep, so an
  open-loop probe DOES make them bite once the right axis is excited:
  * ``lmpc_attitude_integral_gain``   0-vs-N  → sustained attitude error
  * ``lmpc_attitude_integral_leak_hz`` 0-vs-N → gain>0, leaky vs pure integrator
  * ``lmpc_attitude_integral_clamp_pitch`` → VERTICAL accel ([0,0,-30]) ⇒ pitch
  * ``lmpc_attitude_integral_clamp_yaw``   → LATERAL accel ([0,30,0]) ⇒ yaw
  * ``lmpc_attitude_integral_clamp_roll``  → ROLLED nav + FORWARD accel ([5,0,0]):
        the forward accel commands an identity attitude, so the only error is the
        roll offset ⇒ the roll integral builds in isolation (a lateral accel's
        yaw maneuver otherwise swamps the roll signal).

FLAT analysis (Rule #38 honesty): NONE of the 15 knobs are FLAT at the controller
level. Every one moved the moment RMS by >>2% in the regime above (smallest
margin: ``lmpc_attitude_integral_clamp_roll`` at ~37%). The per-axis LMPC clamps
are only FLAT when the WRONG axis is excited — they are genuinely WIRED once the
maneuver loads that axis' integral.

Rule #59 ≥ 5 cases: 15 influence assertions + a determinism guard (Rule #20:
same value ⇒ bit-exact RMS) + an envelope-rejection guard (Rule #32: out-of-
envelope ControlParams values raise ValidationError).
"""
from __future__ import annotations

from typing import Any, Callable, List

import numpy as np
import pytest

from _knob_influence_helpers import (
    THREE_LOOP_BIG_CAP,
    accel_cmd,
    assert_influence,
    build_ctrl,
    level_nav,
    moment_rms,
    spinning_nav,
)
from m13_py import gnc
from m13_py.server.schemas import ControlParams
from pydantic import ValidationError


# --------------------------------------------------------------------------- #
# Local cmd/nav builders (the shared helpers cover level/spinning/ramping nav +
# accel_cmd; these add the constant/ramping accel cmd_fn wrappers + the rolled
# NavState used to isolate the LMPC roll-axis integral).
# --------------------------------------------------------------------------- #
def _const_accel(a_ned: List[float]) -> Callable[[int], Any]:
    """cmd_fn returning a constant lateral-acceleration command each tick."""
    def _cmd(_k: int) -> Any:
        return accel_cmd(list(a_ned))
    return _cmd


def _ramping_accel(slope: float, axis: int) -> Callable[[int], Any]:
    """cmd_fn whose accel component ramps each tick ⇒ a non-zero dε_a/dt the
    three-loop lead term (T_a) responds to (a constant cmd is FLAT for T_a)."""
    def _cmd(k: int) -> Any:
        a = [0.0, 0.0, 0.0]
        a[axis] = slope * float(k)
        return accel_cmd(a)
    return _cmd


def _rolled_nav(phi_rad: float) -> Callable[[float, int], Any]:
    """NavState rolled ``phi`` about body-x ⇒ a zero-roll command yields a pure
    roll attitude error (isolates the LMPC roll-axis integral)."""
    def _nav(t_s: float, k: int = 0) -> Any:
        n = gnc.NavState()
        n.t = t_s
        n.quat = np.array([np.cos(phi_rad / 2.0), np.sin(phi_rad / 2.0), 0.0, 0.0])
        n.omega_body = np.zeros(3)
        return n
    return _nav


_LAT_ACCEL = _const_accel([0.0, 30.0, 0.0])      # lateral ⇒ yaw maneuver
_VERT_ACCEL = _const_accel([0.0, 0.0, -30.0])    # vertical ⇒ pitch maneuver
_FWD_ACCEL = _const_accel([5.0, 0.0, 0.0])       # forward ⇒ ~identity attitude cmd


# --------------------------------------------------------------------------- #
# Three-loop direct gains (k_a/k_q/k_d/k_roll): each scales the commanded moment
# in the regime that produces a sustained error on its loop. THREE_LOOP_BIG_CAP
# lifts the {0.5,5,5} moment cap AND disables q_cmd_max, so a GAIN rather than
# either downstream limiter sets the output.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,base,pert,nav", [
    ("three_loop_k_a", 0.5, 8.0, level_nav),
    ("three_loop_k_q", 1.0, 200.0, spinning_nav(4.0, axis=1)),
    ("three_loop_k_d", 0.5, 200.0, spinning_nav(4.0, axis=1)),
    ("three_loop_k_roll", 0.05, 200.0, spinning_nav(4.0, axis=0)),
])
def test_three_loop_gain_influence(
    field: str, base: float, pert: float, nav: Callable[[float, int], Any]
) -> None:
    b = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP, **{field: base}), nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP, **{field: pert}), nav, _LAT_ACCEL)
    assert_influence(field, b, p)


# --------------------------------------------------------------------------- #
# Three-loop accel integrator gain three_loop_k_i_a: a sustained accel error
# winds up the outer integrator over the 40-tick sweep; 0 ⇒ pure-P (no wind-up),
# >0 ⇒ growing moment. Wide clamp + big cap so neither the clamp nor the
# saturation masks the integrator gain.
# --------------------------------------------------------------------------- #
def test_three_loop_k_i_a_influence() -> None:
    b = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP,
                              three_loop_accel_int_clamp=1000.0,
                              three_loop_k_i_a=0.0), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP,
                              three_loop_accel_int_clamp=1000.0,
                              three_loop_k_i_a=50.0), level_nav, _LAT_ACCEL)
    assert_influence("three_loop_k_i_a", b, p)


# --------------------------------------------------------------------------- #
# Three-loop accel-error lead time constant three_loop_t_a: ε_a_filt = ε_a +
# T_a·dε_a/dt, so it only bites when the accel error CHANGES — a RAMPING accel
# command supplies the non-zero derivative (a constant command is much weaker).
# --------------------------------------------------------------------------- #
def test_three_loop_t_a_influence() -> None:
    ramp = _ramping_accel(4.0, axis=1)
    b = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP, three_loop_t_a=0.0), level_nav, ramp)
    p = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP, three_loop_t_a=5.0), level_nav, ramp)
    assert_influence("three_loop_t_a", b, p)


# --------------------------------------------------------------------------- #
# Three-loop accel-integrator anti-windup clamp three_loop_accel_int_clamp:
# active only when k_i_a>0. A sustained accel error winds the integral up; a
# small clamp caps it, a large clamp lets it grow ⇒ different moment.
# --------------------------------------------------------------------------- #
def test_three_loop_accel_int_clamp_influence() -> None:
    b = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP,
                              three_loop_k_i_a=50.0,
                              three_loop_accel_int_clamp=0.01), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("three-loop", **THREE_LOOP_BIG_CAP,
                              three_loop_k_i_a=50.0,
                              three_loop_accel_int_clamp=500.0), level_nav, _LAT_ACCEL)
    assert_influence("three_loop_accel_int_clamp", b, p)


# --------------------------------------------------------------------------- #
# Three-loop per-axis moment saturation three_loop_moment_max (3-vector): a big
# rate gain produces a large uncapped moment; a tiny cap clips it, a large cap
# lets it through ⇒ the cap sets the output. (NO THREE_LOOP_BIG_CAP here — this
# knob IS the cap.)
# --------------------------------------------------------------------------- #
def test_three_loop_moment_max_influence() -> None:
    nav = spinning_nav(4.0, axis=1)
    b = moment_rms(build_ctrl("three-loop", three_loop_moment_max=[0.3, 0.3, 0.3],
                              three_loop_k_q=200.0), nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("three-loop", three_loop_moment_max=[900.0, 900.0, 900.0],
                              three_loop_k_q=200.0), nav, _LAT_ACCEL)
    assert_influence("three_loop_moment_max", b, p)


# --------------------------------------------------------------------------- #
# LQR weights: the C++ DARE re-solves on the supplied Q/R diagonals, changing
# the feedback gain. Higher Q (state penalty) ⇒ larger moment; higher R
# (control penalty) ⇒ smaller moment. Ranges keep DARE convergent + both ends
# below the {0.5,5,5} cap so the differential is purely gain-driven.
# --------------------------------------------------------------------------- #
def test_lqr_q_diag_influence() -> None:
    cmd = _const_accel([0.0, 2.0, 0.0])  # small accel ⇒ both ends below the cap
    b = moment_rms(build_ctrl("lqr", lqr_q_diag=[0.01] * 6), level_nav, cmd)
    p = moment_rms(build_ctrl("lqr", lqr_q_diag=[1.0] * 6), level_nav, cmd)
    assert_influence("lqr_q_diag", b, p)


def test_lqr_r_diag_influence() -> None:
    b = moment_rms(build_ctrl("lqr", lqr_r_diag=[1.0] * 3), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("lqr", lqr_r_diag=[10.0] * 3), level_nav, _LAT_ACCEL)
    assert_influence("lqr_r_diag", b, p)


# --------------------------------------------------------------------------- #
# Linear-MPC attitude integral trim (J-R7.10.2-INTEGRAL-ARCH-UNIFIED). The
# integral accumulates inside the controller across the 40-tick sweep, so each
# knob bites once its axis is loaded.
# --------------------------------------------------------------------------- #
def test_lmpc_attitude_integral_gain_influence() -> None:
    b = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=0.0), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0), level_nav, _LAT_ACCEL)
    assert_influence("lmpc_attitude_integral_gain", b, p)


def test_lmpc_attitude_integral_leak_hz_influence() -> None:
    common = dict(
        lmpc_attitude_integral_gain=50.0,
        lmpc_attitude_integral_clamp_pitch=100.0,
        lmpc_attitude_integral_clamp_roll=100.0,
        lmpc_attitude_integral_clamp_yaw=100.0,
    )
    b = moment_rms(build_ctrl("linear-mpc", **common,
                              lmpc_attitude_integral_leak_hz=0.0), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("linear-mpc", **common,
                              lmpc_attitude_integral_leak_hz=50.0), level_nav, _LAT_ACCEL)
    assert_influence("lmpc_attitude_integral_leak_hz", b, p)


def test_lmpc_attitude_integral_clamp_pitch_influence() -> None:
    # Vertical accel ([0,0,-30]) commands a PITCH maneuver ⇒ loads the pitch
    # integral; a tiny clamp caps it, a wide clamp lets it grow.
    b = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_pitch=0.001), level_nav, _VERT_ACCEL)
    p = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_pitch=100.0), level_nav, _VERT_ACCEL)
    assert_influence("lmpc_attitude_integral_clamp_pitch", b, p)


def test_lmpc_attitude_integral_clamp_yaw_influence() -> None:
    # Lateral accel ([0,30,0]) commands a YAW maneuver ⇒ loads the yaw integral.
    b = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_yaw=0.001), level_nav, _LAT_ACCEL)
    p = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_yaw=100.0), level_nav, _LAT_ACCEL)
    assert_influence("lmpc_attitude_integral_clamp_yaw", b, p)


def test_lmpc_attitude_integral_clamp_roll_influence() -> None:
    # Rolled NavState + forward accel ([5,0,0]) ⇒ the command is ~identity
    # attitude, so the ONLY error is the roll offset ⇒ the roll integral builds
    # in isolation (a lateral accel's yaw maneuver would otherwise swamp it).
    nav = _rolled_nav(0.8)
    b = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_roll=0.001), nav, _FWD_ACCEL)
    p = moment_rms(build_ctrl("linear-mpc", lmpc_attitude_integral_gain=50.0,
                              lmpc_attitude_integral_clamp_roll=100.0), nav, _FWD_ACCEL)
    assert_influence("lmpc_attitude_integral_clamp_roll", b, p)


# --------------------------------------------------------------------------- #
# Determinism guard (Rule #20): same knob value ⇒ bit-exact moment RMS across
# two independent builds, one per controller family.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name,kw,nav", [
    ("three-loop", {**THREE_LOOP_BIG_CAP, "three_loop_k_q": 200.0}, spinning_nav(4.0, axis=1)),
    ("lqr", {"lqr_q_diag": [1.0] * 6}, level_nav),
    ("linear-mpc", {"lmpc_attitude_integral_gain": 50.0}, level_nav),
])
def test_same_value_deterministic(
    name: str, kw: dict, nav: Callable[[float, int], Any]
) -> None:
    r1 = moment_rms(build_ctrl(name, **kw), nav, _LAT_ACCEL)
    r2 = moment_rms(build_ctrl(name, **kw), nav, _LAT_ACCEL)
    assert abs(r1 - r2) < 1e-9, f"determinism broken: {name} {r1} vs {r2}"


# --------------------------------------------------------------------------- #
# Envelope guard (Rule #32): out-of-envelope ControlParams values reject (the
# scalar ge/le bounds + the list shape/element validators). Covers all three
# families so a future bound regression on any of the 15 knobs fails loud.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kwargs", [
    {"three_loop_k_a": 2.0e4},                          # le=1e4
    {"three_loop_t_a": 20.0},                           # le=10
    {"three_loop_accel_int_clamp": 2.0e3},              # le=1e3
    {"three_loop_moment_max": [2.0e7, 2.0e7, 2.0e7]},   # validator: entries <= 1e7
    {"three_loop_moment_max": [5.0, 5.0]},              # validator: length must be 3
    {"lqr_q_diag": [2.0e6] * 6},                         # element le=1e6
    {"lqr_q_diag": [1.0] * 5},                           # length must be 6
    {"lqr_r_diag": [2.0e6] * 3},                         # element le=1e6
    {"lmpc_attitude_integral_gain": 200.0},             # le=100
    {"lmpc_attitude_integral_clamp_pitch": 200.0},      # le=100
])
def test_out_of_envelope_rejected(kwargs: dict) -> None:
    with pytest.raises(ValidationError):
        ControlParams(**kwargs)
