# SPDX-License-Identifier: Apache-2.0
"""Shared scaffolding for the Rule #99 gain-schedule differential tests.

Four schedulable controllers (PID-cascade, INDI, SMC, linear-MPC) each get a
``test_input_influence_<kind>_schedule.py`` that proves the operator-authored
``gain_table.json`` reaches the control tick and *moves the commanded moment*
(Rule #99 — not stash-and-warn, not display-only). The four tests share the
exact same skeleton — NavState construction, command builders, the
moment-RMS observable, the ``gain_table.json`` grid scaffold, and the
catalog-root temp-file writer — so that lives here once (Rule #23), and each
test file supplies only its controller-specific anchor shape + command type.

The observable is ``moment_command_rms`` (root-mean-square of the per-tick
``ControlCmd.moment_body`` over a short run). It is read directly off the
controller's ``compute()`` — the most targeted Rule #99 observable for a
control gain (no trajectory-feedback confound).

Two complementary paths are exercised:

* **Direct** (``build_scheduler_via_loader``) — writes a ``gain_table.json``
  under a monkeypatched catalog root, then calls the REAL loader
  (``gain_schedule_loader.load_scheduler_for_controller`` →
  ``read_gain_table_json`` → the per-kind builder). This proves the loader
  builder + the C++ ``set_schedule`` / ``compute`` consumption with a clean,
  unsaturated delta (the controller is built with a high ``moment_max`` so the
  scheduled gain — not the saturation cap — sets the output).

* **Factory** (``build_autopilot_backend``) — proves the
  ``_install_gain_schedule_if_available`` wrap added to the ``_CONTROL_TABLE``
  lambda (the second half of the J-GS.INDI-LMPC-WIRE fix): a committed sidecar
  under the catalog root must reach ``set_schedule`` via the production
  build path.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import numpy as np

from m13_py import gnc
from m13_py.server import gain_schedule_loader as gsl

# A deliberately huge moment cap so the SCHEDULED GAIN — not the controller's
# static ``moment_max`` saturation ([0.5, 5, 5] by default — would clip the
# roll axis and mask the schedule) — sets the commanded moment. This is the
# single thing that turns a saturated 0-delta probe into a clean differential.
BIG_MOMENT_MAX = np.array([1.0e6, 1.0e6, 1.0e6])


def nav_state(t_s: float) -> Any:
    """Level NavState at time ``t_s`` (identity attitude, zero body rate)."""
    n = gnc.NavState()
    n.t = t_s
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def quat_cmd(angle_rad: float = 0.3) -> Any:
    """Attitude command: a roll error of ``angle_rad`` about the body-x axis.

    ``mode = Midcourse`` is required — the PID cascade returns a zero moment in
    ``Standby`` (control.cpp:120), and ``Standby`` is the default ``mode``.
    """
    c = gnc.GuidanceCmd()
    c.has_quat_cmd = True
    c.quat_cmd = np.array([np.cos(angle_rad / 2.0), np.sin(angle_rad / 2.0), 0.0, 0.0])
    c.mode = gnc.MissionMode.Midcourse
    return c


def ang_accel_cmd(nu: Any) -> Any:
    """Angular-acceleration command (INDI inner-loop input)."""
    c = gnc.GuidanceCmd()
    c.has_angular_accel_cmd = True
    c.angular_accel_cmd_body = np.asarray(nu, dtype=float)
    c.mode = gnc.MissionMode.Midcourse
    return c


def accel_cmd(a_ned: Any) -> Any:
    """Lateral-acceleration command (consumed by the accel->attitude adapter
    that wraps SMC / linear-MPC in the factory path)."""
    c = gnc.GuidanceCmd()
    c.has_accel_cmd = True
    c.accel_cmd_ned = np.asarray(a_ned, dtype=float)
    c.mode = gnc.MissionMode.Midcourse
    return c


def moment_rms(
    controller: Any,
    cmd_factory: Callable[[], Any],
    *,
    flight_phase: int = 3,
    ticks: int = 20,
    dt_s: float = 0.01,
) -> float:
    """RMS of ``||ControlCmd.moment_body||`` over ``ticks`` (the observable).

    ``flight_phase = 3`` clears the PID cascade's ``flight_phase <= 2`` gate
    (control.cpp:120); other controllers ignore the phase, so 3 is safe for
    all four.
    """
    sq: list[float] = []
    for k in range(ticks):
        out = controller.compute(nav_state(dt_s * (k + 1)), cmd_factory(), flight_phase)
        m = np.asarray(out.moment_body, dtype=float)
        sq.append(float(np.dot(m, m)))
    return float(np.sqrt(np.mean(sq)))


def square_grid(controller_kind: str, anchor_fn: Callable[[float, float], dict]) -> dict:
    """A 2x2 (Mach x altitude) ``gain_table.json`` body.

    ``anchor_fn(mach, alt)`` supplies the controller-specific gain block for
    each of the 4 corner anchors. A flat (corner-identical) grid means the
    scheduled gain is constant over the envelope, which is exactly what an
    influence test wants — the delta is attributable to the gain value, not to
    interpolation.
    """
    machs = (0.5, 3.0)
    alts = (0.0, 20000.0)
    return {
        "controller_kind": controller_kind,
        "mach_axis": list(machs),
        "altitude_axis_m": list(alts),
        "mach_count": len(machs),
        "altitude_count": len(alts),
        "anchors": [
            {"mach": m, "altitude_m": a, **anchor_fn(m, a)}
            for m in machs
            for a in alts
        ],
    }


def write_gain_table(root: Path, preset_id: str, data: dict) -> Path:
    """Write ``{root}/{preset_id}/gain_table.json`` (the catalog sidecar)."""
    d = root / preset_id
    d.mkdir(parents=True, exist_ok=True)
    path = d / "gain_table.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def build_scheduler_via_loader(
    monkeypatch: Any, root: Path, preset_id: str, data: dict, controller_kind: str
) -> Any:
    """Write ``data`` as a sidecar + load it through the REAL loader path.

    Monkeypatches ``gain_schedule_loader._CATALOG_ROOT`` to ``root`` so
    ``read_gain_table_json(preset_id)`` reads the temp sidecar, then returns
    the scheduler built by the per-kind builder. Exercises the exact code the
    factory's ``_install_gain_schedule_if_available`` runs.
    """
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", root, raising=True)
    write_gain_table(root, preset_id, data)
    return gsl.load_scheduler_for_controller(preset_id, controller_kind)
