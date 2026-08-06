# SPDX-License-Identifier: Apache-2.0
"""Shared scaffolding for the Rule #99 *scalar-knob* differential tests
(J-RULE99.GNC-KNOB-COVERAGE.N).

The Rule #99 coverage ratchet (``check_input_influence.py --coverage``) froze
85 GNC run-wire knobs as ``frozen-debt`` (no differential test). Each is a real
physics tunable: when its backend is selected, the value reaches the C++
controller / guidance / nav / allocator. This module is the shared skeleton the
per-family ``test_input_influence_<family>_knobs.py`` files reuse (Rule #23), so
each test file supplies only its family's knob list + the regime that makes the
knob bite.

──────────────────────────────────────────────────────────────────────────────
TWO PROVEN OBSERVABLE PATHS — pick by where the knob lives in the cascade
──────────────────────────────────────────────────────────────────────────────

**(A) Controller-level moment-RMS** (``moment_rms`` below) — for INNER-loop /
direct-output knobs whose effect appears in a SINGLE ``compute()`` call against
a fixed NavState: rate gains (``kp_*``, ``kd_*``), saturation caps
(``moment_max_*``, ``omega_cmd_max``), rate-integral clamps
(``integrator_clamp_*``), body-rate low-pass (``omega_lpf_*``), and the
attitude-regulator families' direct gains (``three_loop_k_a/k_q``, ``smc_eta``,
``lqr_q_diag/r_diag``, ``indi_*`` caps). Build the controller TWICE via the REAL
factory ``build_autopilot_backend(name, params=ControlParams(...))`` (proves the
ControlParams→C++ chain — Rule #99 "reaches the tick"), drive the right regime,
assert the moment RMS moves > threshold.

**(B) End-to-end trajectory** (``run_observable`` below) — for OUTER-loop /
closed-loop knobs whose effect ONLY appears once the attitude/trajectory EVOLVES
under the commanded moments: outer attitude gains (``k_att_*``, ``ki_*``,
``k_att_i_*``, ``att_integrator_*``) and all GuidanceParams knobs. These are
FLAT in an open-loop ``compute()`` probe (the outer loop emits a fixed
``omega_cmd`` against a frozen NavState) — they need a full ``POST /api/runs``
closed loop (the ``test_input_influence_pn_gain.py`` pattern).

──────────────────────────────────────────────────────────────────────────────
PROVEN REGIMES (probed 2026-06-29 — use the matching nav builder)
──────────────────────────────────────────────────────────────────────────────
* rate gain (kp_*)            → ``spinning_nav`` (steady body rate ⇒ steady rate error)
* derivative (kd_*)           → ``ramping_nav``  (body rate ramps ⇒ non-zero d/dt)
* low-pass (omega_lpf_*)      → ``oscillating_nav`` (high-freq body rate the LPF attenuates)
* moment cap (moment_max_*)   → ``spinning_nav`` + big gain + small-vs-large cap
* omega_cmd cap              → frozen ``level_nav`` + big k_att + small-vs-large omega_cmd_max
* rate-integral clamp         → ``spinning_nav`` + big ki_* + small-vs-large clamp
* three_loop_k_a/k_q          → ``accel_cmd`` + ``level_nav`` / ``spinning_nav``
* smc_eta                     → ``accel_cmd`` + ``level_nav``
* lqr_q_diag/r_diag           → ``accel_cmd`` + ``level_nav``
* indi caps                   → ``ang_accel_cmd`` + ``level_nav`` + small-vs-large cap

ControlParams ENFORCES the Rule #32 envelope — ``moment_max_* <= 1000`` (NOT
1e6), ``three_loop_moment_max`` is a 3-vector list. ``MOMENT_CAP_MAX`` = the
envelope ceiling so a gain knob (not a saturation cap) sets the output.
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np

from m13_py import gnc
from m13_py.server.gnc_factories import build_autopilot_backend
from m13_py.server.schemas import ControlParams

# Rule #32 envelope ceiling for the scalar moment caps (ControlParams enforces
# moment_max_* <= 1000). Using the ceiling means a GAIN knob, not the cap, sets
# the output — turning a saturated 0-delta probe into a clean differential.
MOMENT_CAP_MAX = 1000.0
BIG_CAP = dict(
    moment_max_pitch=MOMENT_CAP_MAX,
    moment_max_roll=MOMENT_CAP_MAX,
    moment_max_yaw=MOMENT_CAP_MAX,
)
SMC_BIG_CAP = dict(
    smc_moment_max_pitch=MOMENT_CAP_MAX,
    smc_moment_max_roll=MOMENT_CAP_MAX,
    smc_moment_max_yaw=MOMENT_CAP_MAX,
)
# Rule #99 probe regime: remove BOTH downstream clamps. Raising moment_max
# alone is insufficient because the default q_cmd_max=5 rad/s masks K_a,
# K_i_a, T_a, and accel_int_clamp before the moment loop sees them.
THREE_LOOP_BIG_CAP = {
    "three_loop_moment_max": [MOMENT_CAP_MAX] * 3,
    "three_loop_q_cmd_max": 0.0,
}
DELTA_THRESHOLD_REL = 0.02  # 2% — mirrors INPUT_INFLUENCE_REGISTRY thresholds

# End-to-end influence probes deliberately operate below every downstream
# limiter.  These are test-fixture values, not vehicle tuning defaults.
INFLUENCE_CONTROL_PARAMS = {
    "three_loop_k_a": 0.05,
    "three_loop_k_q": 1.0,
    "three_loop_k_d": 0.5,
    "three_loop_moment_max": [1.0, 20.0, 20.0],
}
INFLUENCE_TURBOFAN = {
    "kind": "turbofan",
    "propellant_mass_kg": 300.0,
    "airbreathing": {
        "max_thrust_n": 3000.0,
        "idle_throttle": 0.15,
        "throttle": 1.0,
        "fuel_mass_kg": 300.0,
        "mach": [0.0, 3.0],
        "altitude_m": [0.0, 12000.0],
    },
}


def physical_six_axis_rcs_override(
    *, thrust_n: float = 10.0, arm_m: float = 0.003
) -> dict[str, Any]:
    """Return a six-thruster RCS with authority = thrust × moment arm.

    Guidance influence tests use this when the selected controller consumes a
    body-angular command.  Keeping the geometry and allocator authority tied
    to the same two inputs prevents an accidental fictitious moment source.
    """
    common = {
        "nominal_thrust_N": thrust_n,
        "specific_impulse_s": 70.0,
        "min_pulse_width_s": 0.005,
    }
    return {
        "thrusters": [
            {
                **common,
                "name": "roll+",
                "direction_body": [0, 1, 0],
                "position_body": [0, 0, -arm_m],
            },
            {
                **common,
                "name": "roll-",
                "direction_body": [0, -1, 0],
                "position_body": [0, 0, -arm_m],
            },
            {
                **common,
                "name": "pitch+",
                "direction_body": [0, 0, 1],
                "position_body": [-arm_m, 0, 0],
            },
            {
                **common,
                "name": "pitch-",
                "direction_body": [0, 0, -1],
                "position_body": [-arm_m, 0, 0],
            },
            {
                **common,
                "name": "yaw+",
                "direction_body": [0, -1, 0],
                "position_body": [-arm_m, 0, 0],
            },
            {
                **common,
                "name": "yaw-",
                "direction_body": [0, 1, 0],
                "position_body": [-arm_m, 0, 0],
            },
        ],
        "config": {
            "tank_volume_m3": 0.01,
            "tank_temperature_K": 293.15,
            "regulator_pressure_Pa": 2.0e6,
            "shutoff_pressure_Pa": 0.5e6,
            "gamma_adiabatic": 1.0,
        },
        "initial_propellant_mass_kg": 5.0,
    }


def trace_rows(response: Any) -> list[dict]:
    assert response.status_code == 200, response.text
    rows = response.json().get("gnc_trace") or []
    assert rows, "run returned no GNC trace"
    return rows


def assert_unmasked_closed_loop(response: Any) -> None:
    """The differential is valid only when no downstream cap hides it."""
    rows = trace_rows(response)
    assert not any(
        bool(row.get("guidance", {}).get("accel_cmd_limited"))
        for row in rows if row.get("guidance_fired")
    ), "guidance acceleration limiter masked the probe"
    assert not any(
        bool(row.get("control", {}).get("saturated"))
        for row in rows if row.get("control_fired")
    ), "controller moment limiter masked the probe"
    assert not any(
        bool(row.get("allocator_saturated"))
        for row in rows if row.get("allocator_saturation_available")
    ), "allocator limiter masked the probe"
    assert not any(
        bool(row.get("actual", {}).get("any_saturated"))
        for row in rows
    ), "physical actuator limiter masked the probe"


def max_position_delta_m(response_a: Any, response_b: Any) -> float:
    history_a = response_a.json().get("history") or []
    history_b = response_b.json().get("history") or []
    assert history_a and history_b and len(history_a) == len(history_b)
    maximum = 0.0
    for sample_a, sample_b in zip(history_a, history_b):
        pa = sample_a.get("pos_ned", sample_a.get("position_ned"))
        pb = sample_b.get("pos_ned", sample_b.get("position_ned"))
        maximum = max(
            maximum,
            float(np.linalg.norm(np.asarray(pa, dtype=float) - np.asarray(pb, dtype=float))),
        )
    return maximum


def effective_accel_norms(response: Any) -> list[float]:
    return [
        float(np.linalg.norm(row["guidance"]["accel_cmd_ned"]))
        for row in trace_rows(response)
        if row.get("guidance_fired") and row["guidance"].get("has_accel_cmd")
    ]


# --------------------------------------------------------------------------- #
# NavState builders — each models a regime that makes a knob class bite.
# Signature is ``(t_s, k)`` so ``moment_rms`` can pass the tick index for the
# ramping / oscillating regimes.
# --------------------------------------------------------------------------- #
def level_nav(t_s: float, k: int = 0) -> Any:
    """Identity attitude, zero body rate (the default frozen regime)."""
    n = gnc.NavState()
    n.t = t_s
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def spinning_nav(rate_rad_s: float = 4.0, axis: int = 1) -> Callable[[float, int], Any]:
    """Steady body rate on ``axis`` ⇒ steady rate error ⇒ the rate loop
    (kp_*, moment caps, rate-integral clamp) produces a sustained moment."""
    def _f(t_s: float, k: int = 0) -> Any:
        n = gnc.NavState()
        n.t = t_s
        n.quat = np.array([1.0, 0.0, 0.0, 0.0])
        om = np.zeros(3)
        om[axis] = rate_rad_s
        n.omega_body = om
        return n
    return _f


def ramping_nav(slope_rad_s2: float = 0.3, axis: int = 1) -> Callable[[float, int], Any]:
    """Body rate ramps each tick ⇒ a non-zero time-derivative the kd_* term
    responds to (a steady rate has d/dt = 0 and is FLAT for kd)."""
    def _f(t_s: float, k: int = 0) -> Any:
        n = gnc.NavState()
        n.t = t_s
        n.quat = np.array([1.0, 0.0, 0.0, 0.0])
        om = np.zeros(3)
        om[axis] = slope_rad_s2 * float(k)
        n.omega_body = om
        return n
    return _f


def oscillating_nav(amp_rad_s: float = 2.0, freq_hz: float = 40.0,
                    axis: int = 1) -> Callable[[float, int], Any]:
    """High-frequency body rate the omega_lpf_* knob attenuates (a low cutoff
    filters the oscillation; a high cutoff passes it ⇒ different kd response)."""
    w = 2.0 * np.pi * freq_hz
    def _f(t_s: float, k: int = 0) -> Any:
        n = gnc.NavState()
        n.t = t_s
        n.quat = np.array([1.0, 0.0, 0.0, 0.0])
        om = np.zeros(3)
        om[axis] = amp_rad_s * float(np.sin(w * t_s))
        n.omega_body = om
        return n
    return _f


# --------------------------------------------------------------------------- #
# GuidanceCmd builders (command the controller reads).
# --------------------------------------------------------------------------- #
def quat_cmd(angle_rad: float = 0.3) -> Any:
    """Attitude command (roll error about body-x). ``mode = Midcourse`` is
    required — PID returns zero moment in ``Standby`` (control.cpp:120)."""
    c = gnc.GuidanceCmd()
    c.has_quat_cmd = True
    c.quat_cmd = np.array([np.cos(angle_rad / 2.0), np.sin(angle_rad / 2.0), 0.0, 0.0])
    c.mode = gnc.MissionMode.Midcourse
    return c


def accel_cmd(a_ned: Any) -> Any:
    """Lateral-acceleration command (the accel→attitude adapter that wraps
    LQR / SMC / linear-MPC in the factory path consumes this)."""
    c = gnc.GuidanceCmd()
    c.has_accel_cmd = True
    c.accel_cmd_ned = np.asarray(a_ned, dtype=float)
    c.mode = gnc.MissionMode.Midcourse
    return c


def ang_accel_cmd(nu: Any) -> Any:
    """Angular-acceleration command (INDI inner-loop input)."""
    c = gnc.GuidanceCmd()
    c.has_angular_accel_cmd = True
    c.angular_accel_cmd_body = np.asarray(nu, dtype=float)
    c.mode = gnc.MissionMode.Midcourse
    return c


# --------------------------------------------------------------------------- #
# Path A — controller-level moment RMS.
# --------------------------------------------------------------------------- #
def build_ctrl(name: str, dt: float = 0.01, **kw: Any) -> Any:
    """Build a controller via the REAL factory with a ControlParams(**kw).

    Proves the ControlParams→C++ chain (Rule #99 "reaches the tick"): the same
    production path the wizard's run uses. ``kw`` are ControlParams fields.
    """
    return build_autopilot_backend(name, dt=dt, params=ControlParams(**kw))


def moment_rms(
    controller: Any,
    nav_fn: Callable[[float, int], Any],
    cmd_fn: Callable[[int], Any],
    *,
    flight_phase: int = 3,
    ticks: int = 40,
    dt_s: float = 0.01,
) -> float:
    """RMS of ``||ControlCmd.moment_body||`` over ``ticks`` — the observable.

    ``flight_phase = 3`` clears the PID cascade's ``flight_phase <= 2`` gate
    (control.cpp:120); the other controllers ignore the phase.
    """
    sq: list[float] = []
    for k in range(ticks):
        out = controller.compute(nav_fn(dt_s * (k + 1), k), cmd_fn(k), flight_phase)
        m = np.asarray(out.moment_body, dtype=float)
        sq.append(float(np.dot(m, m)))
    return float(np.sqrt(np.mean(sq)))


def rel_delta(a: float, b: float) -> float:
    """Relative change |b-a| / max(|a|, 1) — the Rule #99 differential metric."""
    return abs(b - a) / max(abs(a), 1.0)


def assert_influence(
    label: str,
    base_rms: float,
    pert_rms: float,
    *,
    threshold: float = DELTA_THRESHOLD_REL,
) -> None:
    """Rule #99 assertion: perturbing the knob MUST move the observable."""
    rel = rel_delta(base_rms, pert_rms)
    assert rel > threshold, (
        f"Rule #99 violation: {label} perturbation produced only {rel * 100:.3f}% "
        f"delta in moment_rms ({base_rms:.5g} → {pert_rms:.5g}; threshold "
        f"{threshold * 100:.1f}%). The knob is a silent backdoor — it reaches "
        f"the controller config but does not move the commanded moment."
    )


def assert_deterministic(
    label: str, nav_fn: Callable[[float, int], Any],
    cmd_fn: Callable[[int], Any], name: str, **kw: Any,
) -> None:
    """Rule #20: same knob value ⇒ bit-exact moment RMS across two builds."""
    r1 = moment_rms(build_ctrl(name, **kw), nav_fn, cmd_fn)
    r2 = moment_rms(build_ctrl(name, **kw), nav_fn, cmd_fn)
    assert abs(r1 - r2) < 1e-9, (
        f"determinism broken: {label} same value produced {r1} vs {r2}"
    )
