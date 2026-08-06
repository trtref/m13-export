#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE.1 — Rule #99 differential tests for the
PID-cascade INNER-loop ControlParams knobs.

Each test builds the PID-cascade controller TWICE via the REAL factory
(``build_autopilot_backend("pid-cascade", params=ControlParams(...))`` — proving
the ControlParams→C++ chain reaches the tick, Rule #99) and asserts that
perturbing one knob MOVES the commanded-moment RMS by more than the registered
threshold. Each knob class uses the regime that makes it bite (see
``_knob_influence_helpers`` for the proven regime map):

* rate gains  ``kp_{pitch,roll,yaw}``        → spinning body rate
* derivative  ``kd_{pitch,roll,yaw}``        → ramping body rate
* saturation  ``moment_max_{pitch,roll,yaw}``→ spinning + big gain + small cap
* rate cap    ``omega_cmd_max``              → big outer gain + small-vs-large cap
* rate LPF    ``omega_lpf_alpha/cutoff_hz``  → oscillating (high-freq) body rate
* rate-integral clamp ``integrator_clamp_*`` → spinning + big ki + small-vs-large
* broadcast   ``pid_kp``, ``pid_kd``         → all-axis kp/kd (spinning/ramping)

The OUTER-loop PID knobs (``k_att_*``, ``ki_*``, ``k_att_i_*``,
``att_integrator_*``) are closed-loop — they are FLAT in an open-loop
``compute()`` probe and are covered by the end-to-end suite
(``test_input_influence_pid_outer_knobs.py``).

Rule #59 ≥ 5 cases: every knob is an influence assertion; plus a determinism
guard (Rule #20) and an envelope-rejection guard (Rule #32).
"""
from __future__ import annotations

import pytest

from _knob_influence_helpers import (
    BIG_CAP,
    assert_influence,
    build_ctrl,
    moment_rms,
    oscillating_nav,
    quat_cmd,
    ramping_nav,
    rel_delta,
    spinning_nav,
)
from m13_py.server.schemas import ControlParams
from pydantic import ValidationError

NAME = "pid-cascade"
_AXIS = {"pitch": 1, "roll": 0, "yaw": 2}


def _cmd(_k: int):
    return quat_cmd(0.05)


# --------------------------------------------------------------------------- #
# Rate gains kp_{pitch,roll,yaw}: a steady body rate ⇒ steady rate error ⇒ the
# rate loop's moment scales directly with the proportional gain.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,axis", [
    ("kp_pitch", "pitch"), ("kp_roll", "roll"), ("kp_yaw", "yaw"),
])
def test_kp_axis_influence(field: str, axis: str) -> None:
    nav = spinning_nav(4.0, axis=_AXIS[axis])
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, **{field: 1.0}), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, **{field: 8.0}), nav, _cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# Derivative gains kd_{pitch,roll,yaw}: a RAMPING body rate has a non-zero
# time-derivative the kd term responds to (a steady rate is d/dt = 0 → FLAT).
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,axis", [
    ("kd_pitch", "pitch"), ("kd_roll", "roll"), ("kd_yaw", "yaw"),
])
def test_kd_axis_influence(field: str, axis: str) -> None:
    nav = ramping_nav(0.3, axis=_AXIS[axis])
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, **{field: 0.05}), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, **{field: 2.0}), nav, _cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# Saturation caps moment_max_{pitch,roll,yaw}: a small cap clips the (large)
# commanded moment; a large cap lets it through ⇒ the cap sets the output.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,kp", [
    ("moment_max_pitch", "kp_pitch"),
    ("moment_max_roll", "kp_roll"),
    ("moment_max_yaw", "kp_yaw"),
])
def test_moment_max_axis_influence(field: str, kp: str) -> None:
    axis = field.rsplit("_", 1)[1]
    nav = spinning_nav(4.0, axis=_AXIS[axis])
    base = moment_rms(build_ctrl(NAME, **{field: 0.3, kp: 50.0}), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **{field: 900.0, kp: 50.0}), nav, _cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# Rate-command cap omega_cmd_max: the outer loop's omega command saturates at a
# small cap; a large cap lets a big k_att error through ⇒ different rate error.
# --------------------------------------------------------------------------- #
def test_omega_cmd_max_influence() -> None:
    nav = spinning_nav(0.0, axis=1)  # frozen — outer loop drives omega_cmd
    cmd = lambda _k: quat_cmd(0.6)  # noqa: E731 — large attitude error
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, omega_cmd_max=0.1, k_att_pitch=20.0), nav, cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, omega_cmd_max=20.0, k_att_pitch=20.0), nav, cmd)
    assert_influence("omega_cmd_max", base, pert)


# --------------------------------------------------------------------------- #
# Body-rate low-pass omega_lpf_{alpha,cutoff_hz}: a high-frequency body rate is
# attenuated by a low cutoff (or small alpha) and passed by a high one ⇒ the
# kd term sees a different rate ⇒ different moment.
# --------------------------------------------------------------------------- #
def test_omega_lpf_cutoff_hz_influence() -> None:
    nav = oscillating_nav(2.0, 40.0, axis=1)
    cmd = lambda _k: quat_cmd(0.02)  # noqa: E731
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, kd_pitch=1.0, omega_lpf_cutoff_hz=0.5), nav, cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, kd_pitch=1.0, omega_lpf_cutoff_hz=40.0), nav, cmd)
    assert_influence("omega_lpf_cutoff_hz", base, pert)


def test_omega_lpf_alpha_influence() -> None:
    nav = oscillating_nav(2.0, 40.0, axis=1)
    cmd = lambda _k: quat_cmd(0.02)  # noqa: E731
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, kd_pitch=1.0, omega_lpf_alpha=0.05), nav, cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, kd_pitch=1.0, omega_lpf_alpha=0.95), nav, cmd)
    assert_influence("omega_lpf_alpha", base, pert)


# --------------------------------------------------------------------------- #
# Rate-integral clamp integrator_clamp_{pitch,roll,yaw}: a sustained rate error
# with a big ki winds the integral up; a small clamp caps it, a large clamp
# lets it grow ⇒ different moment.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,ki", [
    ("integrator_clamp_pitch", "ki_pitch"),
    ("integrator_clamp_roll", "ki_roll"),
    ("integrator_clamp_yaw", "ki_yaw"),
])
def test_integrator_clamp_axis_influence(field: str, ki: str) -> None:
    axis = field.rsplit("_", 1)[1]
    nav = spinning_nav(2.0, axis=_AXIS[axis])
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, **{ki: 50.0, field: 0.05}), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, **{ki: 50.0, field: 50.0}), nav, _cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# Broadcast pid_kp / pid_kd: set all three axes' proportional / derivative gain.
# --------------------------------------------------------------------------- #
def test_pid_kp_influence() -> None:
    nav = spinning_nav(4.0, axis=1)
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, pid_kp=1.0), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, pid_kp=8.0), nav, _cmd)
    assert_influence("pid_kp", base, pert)


def test_pid_kd_influence() -> None:
    nav = ramping_nav(0.3, axis=1)
    base = moment_rms(build_ctrl(NAME, **BIG_CAP, pid_kd=0.05), nav, _cmd)
    pert = moment_rms(build_ctrl(NAME, **BIG_CAP, pid_kd=2.0), nav, _cmd)
    assert_influence("pid_kd", base, pert)


# --------------------------------------------------------------------------- #
# Determinism guard (Rule #20): same kp ⇒ bit-exact moment RMS.
# --------------------------------------------------------------------------- #
def test_same_value_deterministic() -> None:
    nav = spinning_nav(4.0, axis=1)
    r1 = moment_rms(build_ctrl(NAME, **BIG_CAP, kp_pitch=4.0), nav, _cmd)
    r2 = moment_rms(build_ctrl(NAME, **BIG_CAP, kp_pitch=4.0), nav, _cmd)
    assert abs(r1 - r2) < 1e-9, f"determinism broken: {r1} vs {r2}"


# --------------------------------------------------------------------------- #
# Envelope guard (Rule #32): moment_max above the ControlParams ceiling rejects.
# --------------------------------------------------------------------------- #
def test_moment_max_over_envelope_rejected() -> None:
    with pytest.raises(ValidationError):
        ControlParams(moment_max_pitch=1.0e6)
