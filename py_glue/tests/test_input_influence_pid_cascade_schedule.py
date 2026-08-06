#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.INDI-LMPC-WIRE — Rule #99 differential test for the PID-cascade gain
schedule (``gain_table.json::pid_cascade``).

The PID cascade's inner rate loop commands ``moment = Kp_rate·(ω_cmd − ω) + …``;
the 2-D (Mach × altitude) schedule the operator authors on Page 3.4b drives
``Kp_rate`` (+ Ki/Kd + the outer attitude gains). A higher scheduled
``Kp_rate`` produces a proportionally larger commanded moment for the same
attitude error — the differential observable.

PID-cascade is accel-consuming (no attitude wrap), so the schedule installs
DIRECTLY on the controller in the factory path — and ``scheduling_active`` is
observable on the returned object. This pins both the loader builder and the
``_install_gain_schedule_if_available`` factory wire.

Rule #59 >= 5 cases: builds, influence (Rule #99), determinism (Rule #20),
reaches-the-tick vs static, factory install, malformed-raises (Rule #13).
"""
from __future__ import annotations

import numpy as np
import pytest

from m13_py import gnc
from m13_py.server import gain_schedule_loader as gsl
from m13_py.server import gnc_factories as factories

from _schedule_influence_helpers import (  # noqa: E402
    BIG_MOMENT_MAX,
    build_scheduler_via_loader,
    moment_rms,
    quat_cmd,
    square_grid,
    write_gain_table,
)

KIND = "pid-cascade"
DELTA_THRESHOLD_REL = 0.02  # INPUT_INFLUENCE_REGISTRY::pid-cascade-gain-schedule-influence


def _pid_table(kp_rate: float) -> dict:
    """Flat 2x2 grid: rate-loop Kp = ``kp_rate`` on all 3 axes (Ki/Kd = 0,
    outer attitude gain fixed) so the differential isolates ``Kp_rate``."""
    return square_grid(
        KIND,
        lambda mach, alt: {
            "pid_kp_rate_pitch": kp_rate, "pid_ki_rate_pitch": 0.0, "pid_kd_rate_pitch": 0.0,
            "pid_kp_rate_yaw": kp_rate, "pid_ki_rate_yaw": 0.0, "pid_kd_rate_yaw": 0.0,
            "pid_kp_rate_roll": kp_rate, "pid_ki_rate_roll": 0.0, "pid_kd_rate_roll": 0.0,
            "pid_k_att_pitch": 5.0, "pid_k_att_yaw": 5.0, "pid_k_att_roll": 5.0,
        },
    )


def _pid_controller() -> "gnc.PIDCascadeAutopilot":
    p = gnc.PIDCascadeParams()
    p.moment_max = BIG_MOMENT_MAX
    return gnc.PIDCascadeAutopilot(p)


def _scheduled(monkeypatch, tmp_path, preset: str, kp_rate: float) -> "gnc.PIDCascadeAutopilot":
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, preset, _pid_table(kp_rate), KIND
    )
    assert sched is not None
    ctrl = _pid_controller()
    ctrl.set_schedule(sched)
    return ctrl


# 1. Loader builds a scheduler from a valid pid_cascade sidecar.
def test_pid_cascade_schedule_builds_from_table(monkeypatch, tmp_path) -> None:
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, "rocket_pid", _pid_table(10.0), KIND
    )
    assert sched is not None, "loader returned None for a valid pid_cascade sidecar"


# 2. Influence (Rule #99): a larger scheduled Kp_rate moves the moment.
@pytest.mark.essential
def test_pid_cascade_schedule_influence(monkeypatch, tmp_path) -> None:
    lo = _scheduled(monkeypatch, tmp_path, "rocket_pid_lo", 1.0)
    hi = _scheduled(monkeypatch, tmp_path, "rocket_pid_hi", 40.0)
    r_lo = moment_rms(lo, lambda: quat_cmd(0.3))
    r_hi = moment_rms(hi, lambda: quat_cmd(0.3))
    rel = abs(r_hi - r_lo) / max(abs(r_lo), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: pid_cascade Kp_rate swap (1 → 40) produced only "
        f"{rel * 100:.3f}% delta in moment_command_rms ({r_lo:.4f} → {r_hi:.4f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). The PID-cascade schedule "
        f"is a silent backdoor — it never reaches compute()."
    )


# 3. Determinism (Rule #20): same Kp_rate -> bit-identical observable.
def test_pid_cascade_schedule_same_value_deterministic(monkeypatch, tmp_path) -> None:
    a = _scheduled(monkeypatch, tmp_path, "rocket_pid_a", 12.0)
    b = _scheduled(monkeypatch, tmp_path, "rocket_pid_b", 12.0)
    r_a = moment_rms(a, lambda: quat_cmd(0.3))
    r_b = moment_rms(b, lambda: quat_cmd(0.3))
    assert abs(r_a - r_b) < 1e-9, (
        f"determinism broken: same pid_cascade Kp_rate produced different "
        f"moment_command_rms ({r_a} vs {r_b})"
    )


# 4. The schedule reaches the tick vs the static (no-schedule) baseline.
def test_pid_cascade_schedule_reaches_tick_vs_static(monkeypatch, tmp_path) -> None:
    static = _pid_controller()  # no set_schedule → static default gains
    scheduled = _scheduled(monkeypatch, tmp_path, "rocket_pid_s", 40.0)
    r_static = moment_rms(static, lambda: quat_cmd(0.3))
    r_sched = moment_rms(scheduled, lambda: quat_cmd(0.3))
    rel = abs(r_sched - r_static) / max(abs(r_static), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"pid_cascade schedule does NOT reach the tick: scheduled Kp=40 "
        f"({r_sched:.4f}) matches the static baseline ({r_static:.4f}) within "
        f"{rel * 100:.3f}% — stash-and-warn regression."
    )


# 5. Factory full chain — build_autopilot_backend installs the sidecar.
def test_pid_cascade_factory_full_chain_installs(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_pid_fac", _pid_table(20.0))
    scheduled = factories.build_autopilot_backend(
        "pid-cascade", dt=0.01, preset="rocket_pid_fac"
    )
    static = factories.build_autopilot_backend("pid-cascade", dt=0.01, preset=None)
    assert scheduled.scheduling_active is True, (
        "factory did not install the pid_cascade gain schedule — "
        "_install_gain_schedule_if_available wrap missing/broken"
    )
    assert static.scheduling_active is False, (
        "factory reported scheduling_active with no preset/sidecar"
    )


# 6. Fail-loud (Rule #13): a malformed sidecar raises, not silently no-ops.
def test_pid_cascade_malformed_schedule_raises(monkeypatch, tmp_path) -> None:
    bad = _pid_table(10.0)
    del bad["anchors"][0]["pid_kp_rate_pitch"]  # drop a required gain field
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_pid_bad", bad)
    with pytest.raises(gsl.GainScheduleLoadError):
        gsl.load_scheduler_for_controller("rocket_pid_bad", KIND)
