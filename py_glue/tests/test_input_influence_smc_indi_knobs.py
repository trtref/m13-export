#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE.N — Rule #99 differential tests for the SMC +
INDI INNER-loop ControlParams knobs.

Each test builds the controller TWICE via the REAL factory
(``build_autopilot_backend(name, params=ControlParams(...))`` — proving the
ControlParams→C++ chain reaches the tick, Rule #99) and asserts that perturbing
one knob MOVES the commanded-moment RMS by more than the registered threshold.
The literal field-name token appears in each parametrize/``assert_influence``
call so the central Rule #99 coverage gate can grep it.

──────────────────────────────────────────────────────────────────────────────
SMC — control_backend "sliding-mode-control", accel→attitude wrapped.
──────────────────────────────────────────────────────────────────────────────
The factory wraps the inner ``SlidingModeController`` in
``AccelToAttitudeAutopilot`` (gnc_factories.py:2708), so the regime feeds a
lateral-acceleration command that the wrap converts to the attitude error δθ the
controller reads. The control law (sliding_mode_controller.cpp:216) is

    s = Λ·δθ + ω ;  u = −Λ·ω − K ⊙ sat(s/Φ) − η·s ;  u clipped to ±moment_max.

PROBED 2026-06-29 — the accel→attitude axis mapping (level NavState):

    accel_cmd([0,0,-30]) → body PITCH (index 1)
    accel_cmd([0,0, 30]) → body ROLL  (index 0)   (roll term present)
    accel_cmd([0,30, 0]) → body YAW   (index 2)

Why the naive level regime is FLAT for K/Φ and the fix:

* ``smc_k_*``  — with the default η = 5 and a large δθ, the −η·s term alone
  exceeds the small default cap (moment_max pitch/yaw = 5) so the moment
  SATURATES and masks K. Isolate K with ``smc_eta = 0`` + ``SMC_BIG_CAP`` so the
  boundary-layer term ``−K·sat(s/Φ)`` (sat = ±1 outside Φ) sets the output: K
  scales the moment 1:1.
* ``smc_phi_*`` — Φ only bites inside the boundary layer (|s/Φ| < 1). At the
  default Φ = 0.1 the surface is deeply saturated (sat = ±1, Φ-independent).
  Sweeping Φ 0.1 → 10 pulls s/Φ out of saturation into the linear region, so
  sat(s/Φ) shrinks and the moment drops.
* ``smc_moment_max_*`` — small cap clips the (large η-driven) moment; large cap
  lets it through.

──────────────────────────────────────────────────────────────────────────────
INDI — control_backend "dynamic-inversion", angular-acceleration command.
──────────────────────────────────────────────────────────────────────────────
Not accel→attitude wrapped — the inner ``IndiAutopilot`` consumes
``cmd.angular_accel_cmd_body`` directly (indi_autopilot.cpp:160). The law
(eq. 14) is ``Δmoment = G⁺·(ν_cmd − ω̇_meas)``, ``moment += Δmoment``, clipped to
±moment_max. The factory hardcodes G = I₃ (``_make_indi``).

* ``indi_moment_max_*`` — a sustained ν_cmd on one axis makes the moment
  accumulate; the small cap clips it, the large cap lets it grow.
* ``indi_omega_dot_cutoff_hz`` — only bites when ω̇ ≠ 0, so drive an
  OSCILLATING body rate and command ν = 0; the LPF cutoff sets how much of the
  oscillation reaches the ω̇ estimate ⇒ the moment.
* ``indi_throw_on_singular_g`` — FLAT and registered so (see the dedicated
  characterization at the bottom). G is identity by construction and is NOT an
  operator knob, so the singular-G branch is unreachable via ControlParams.

Rule #59 ≥ 5 cases: 14 influence assertions + a per-family determinism guard
(Rule #20) + envelope-rejection guards (Rule #32) + the FLAT characterization.
"""
from __future__ import annotations

import pytest

from _knob_influence_helpers import (
    SMC_BIG_CAP,
    assert_deterministic,
    assert_influence,
    build_ctrl,
    accel_cmd,
    ang_accel_cmd,
    level_nav,
    moment_rms,
    oscillating_nav,
)
from m13_py.server.schemas import ControlParams
from pydantic import ValidationError

SMC = "sliding-mode-control"
INDI = "dynamic-inversion"

# Per-axis accel→attitude excitation directions (NED), probed 2026-06-29.
_PITCH = [0.0, 0.0, -30.0]
_ROLL = [0.0, 0.0, 30.0]
_YAW = [0.0, 30.0, 0.0]

# INDI per-axis angular-acceleration commands (body-frame ν_cmd).
_NU_PITCH = [0.0, 50.0, 0.0]
_NU_ROLL = [50.0, 0.0, 0.0]
_NU_YAW = [0.0, 0.0, 50.0]

# Lift all three INDI saturation caps to the Rule #32 ceiling so a gain/derivative
# knob (not the cap) sets the output — the INDI analogue of SMC_BIG_CAP.
INDI_BIG_CAP = dict(
    indi_moment_max_pitch=900.0,
    indi_moment_max_roll=900.0,
    indi_moment_max_yaw=900.0,
)


def _accel(ned):
    return lambda _k: accel_cmd(ned)


def _ang(nu):
    return lambda _k: ang_accel_cmd(nu)


# --------------------------------------------------------------------------- #
# SMC η (reaching gain): u has the −η·s term; with s ≠ 0 (a commanded attitude
# error under level nav) the moment scales directly with η.
# --------------------------------------------------------------------------- #
def test_smc_eta_influence() -> None:
    cmd = _accel(_YAW)
    base = moment_rms(build_ctrl(SMC, **SMC_BIG_CAP, smc_eta=1.0), level_nav, cmd)
    pert = moment_rms(build_ctrl(SMC, **SMC_BIG_CAP, smc_eta=20.0), level_nav, cmd)
    assert_influence("smc_eta", base, pert)


# --------------------------------------------------------------------------- #
# SMC K per-axis (robust-control gain): isolate with η = 0 + big cap so the
# boundary-layer term −K·sat(s/Φ) sets the output; K scales it 1:1.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,ned", [
    ("smc_k_pitch", _PITCH),
    ("smc_k_roll", _ROLL),
    ("smc_k_yaw", _YAW),
])
def test_smc_k_axis_influence(field: str, ned: list) -> None:
    cmd = _accel(ned)
    base = moment_rms(build_ctrl(SMC, **{**SMC_BIG_CAP, "smc_eta": 0.0, field: 5.0}), level_nav, cmd)
    pert = moment_rms(build_ctrl(SMC, **{**SMC_BIG_CAP, "smc_eta": 0.0, field: 50.0}), level_nav, cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# SMC Φ per-axis (boundary-layer thickness): sweep 0.1 (saturated) → 10 (linear)
# so sat(s/Φ) drops out of the ±1 region; the moment shrinks. η = 0 isolates Φ.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,ned", [
    ("smc_phi_pitch", _PITCH),
    ("smc_phi_roll", _ROLL),
    ("smc_phi_yaw", _YAW),
])
def test_smc_phi_axis_influence(field: str, ned: list) -> None:
    cmd = _accel(ned)
    base = moment_rms(build_ctrl(SMC, **{**SMC_BIG_CAP, "smc_eta": 0.0, field: 0.1}), level_nav, cmd)
    pert = moment_rms(build_ctrl(SMC, **{**SMC_BIG_CAP, "smc_eta": 0.0, field: 10.0}), level_nav, cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# SMC moment_max per-axis (saturation cap): small cap clips the η-driven moment,
# large cap lets it through. Default η = 5 supplies the large unsaturated drive.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,ned", [
    ("smc_moment_max_pitch", _PITCH),
    ("smc_moment_max_roll", _ROLL),
    ("smc_moment_max_yaw", _YAW),
])
def test_smc_moment_max_axis_influence(field: str, ned: list) -> None:
    cmd = _accel(ned)
    base = moment_rms(build_ctrl(SMC, **{field: 0.3}), level_nav, cmd)
    pert = moment_rms(build_ctrl(SMC, **{field: 900.0}), level_nav, cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# INDI moment_max per-axis (saturation cap): a sustained ν_cmd accumulates the
# moment; small cap clips it, large cap lets it grow.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,nu", [
    ("indi_moment_max_pitch", _NU_PITCH),
    ("indi_moment_max_roll", _NU_ROLL),
    ("indi_moment_max_yaw", _NU_YAW),
])
def test_indi_moment_max_axis_influence(field: str, nu: list) -> None:
    cmd = _ang(nu)
    base = moment_rms(build_ctrl(INDI, **{field: 0.3}), level_nav, cmd)
    pert = moment_rms(build_ctrl(INDI, **{field: 900.0}), level_nav, cmd)
    assert_influence(field, base, pert)


# --------------------------------------------------------------------------- #
# INDI ω̇-estimate LPF cutoff: drive an oscillating body rate + command ν = 0 so
# the moment is purely the LPF-filtered ω̇; a low cutoff attenuates the
# oscillation, a high cutoff passes it ⇒ different ω̇ ⇒ different moment. Big cap
# so the difference is not masked by saturation.
# --------------------------------------------------------------------------- #
def test_indi_omega_dot_cutoff_hz_influence() -> None:
    nav = oscillating_nav(2.0, 40.0, axis=1)
    cmd = _ang([0.0, 0.0, 0.0])  # ν = 0: moment driven purely by the ω̇ estimate
    base = moment_rms(build_ctrl(INDI, **INDI_BIG_CAP, indi_omega_dot_cutoff_hz=1.0), nav, cmd)
    pert = moment_rms(build_ctrl(INDI, **INDI_BIG_CAP, indi_omega_dot_cutoff_hz=500.0), nav, cmd)
    assert_influence("indi_omega_dot_cutoff_hz", base, pert)


# --------------------------------------------------------------------------- #
# Determinism guards (Rule #20): same knob value ⇒ bit-exact moment RMS.
# --------------------------------------------------------------------------- #
def test_smc_same_value_deterministic() -> None:
    assert_deterministic("smc_eta", level_nav, _accel(_YAW), SMC, **SMC_BIG_CAP, smc_eta=7.0)


def test_indi_same_value_deterministic() -> None:
    nav = oscillating_nav(2.0, 40.0, axis=1)
    assert_deterministic(
        "indi_omega_dot_cutoff_hz", nav, _ang([0.0, 0.0, 0.0]), INDI,
        **INDI_BIG_CAP, indi_omega_dot_cutoff_hz=50.0,
    )


# --------------------------------------------------------------------------- #
# Envelope guards (Rule #32): values above the ControlParams ceiling reject.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field", [
    "smc_moment_max_pitch",
    "smc_moment_max_roll",
    "smc_moment_max_yaw",
    "indi_moment_max_pitch",
    "indi_moment_max_roll",
    "indi_moment_max_yaw",
])
def test_moment_max_over_envelope_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        ControlParams(**{field: 1.0e6})


def test_smc_phi_zero_rejected() -> None:
    # Φ must be strictly positive (gt=0) — Φ = 0 is singular (sat_box divides by Φ).
    with pytest.raises(ValidationError):
        ControlParams(smc_phi_pitch=0.0)


def test_indi_omega_dot_cutoff_hz_over_envelope_rejected() -> None:
    with pytest.raises(ValidationError):
        ControlParams(indi_omega_dot_cutoff_hz=2000.0)  # le=1000


# --------------------------------------------------------------------------- #
# indi_throw_on_singular_g — Rule #38 honest characterization (NOT a Rule #99
# differential). The flag only changes behaviour when the control-effectiveness
# matrix G is singular (indi_autopilot.cpp:171). The factory ``_make_indi``
# hardcodes G = I₃ and exposes NO operator knob for control_effectiveness
# (design_time / excluded — schemas.py:1826), so the singular-G branch is
# UNREACHABLE through the ControlParams chain: toggling the flag is bit-identical.
# Reported FLAT for the central registrar to allow-list. This guard fails loud if
# a future factory change makes G singular-able without reclassifying the knob.
# --------------------------------------------------------------------------- #
def test_indi_throw_on_singular_g_flat_unreachable_via_factory() -> None:
    nav = oscillating_nav(2.0, 40.0, axis=1)
    cmd = _ang([0.0, 50.0, 0.0])
    off = moment_rms(build_ctrl(INDI, **INDI_BIG_CAP, indi_throw_on_singular_g=False), nav, cmd)
    on = moment_rms(build_ctrl(INDI, **INDI_BIG_CAP, indi_throw_on_singular_g=True), nav, cmd)
    assert abs(off - on) < 1e-9, (
        f"indi_throw_on_singular_g changed the output ({off} vs {on}) — the "
        "factory control-effectiveness G is no longer identity; the knob is now "
        "reachable, so reclassify it (Rule #99 wired) and add a real differential."
    )
