#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.INDI-LMPC-WIRE — Rule #99 differential test for the linear-MPC gain
schedule (``gain_table.json::linear_mpc``).

The linear-MPC attitude regulator carries a scheduled integral trio
(``attitude_integral_gain`` + per-axis clamp + leak). Under a SUSTAINED
attitude error the integral term accumulates and magnifies the effective
attitude error fed to the QP, so the commanded moment grows tick-over-tick
with the scheduled integral gain — the differential observable (a single-tick
snapshot would understate it, hence the longer run).

linear-MPC was, with INDI, the second half of the Python install-path
asymmetry J-GS.INDI-LMPC-WIRE closed: the C++ ``compute()`` already queried
``scheduler_.gain_at(mach, alt)`` (linear_mpc_controller.cpp:269-278) but the
loader had no ``linear-mpc`` builder and the factory never wrapped the lambda
in ``_install_gain_schedule_if_available`` — so a committed ``gain_table.json``
was silently dropped.

linear-MPC consumes ``quat_cmd`` → the factory wraps it in the accel->attitude
adapter (which hides the inner ``scheduling_active``). The direct-path tests
prove the loader builder + C++ consumption; the factory wire is proven via
``_install_gain_schedule_if_available`` on the bare inner.

Rule #59 >= 5 cases: builds, influence (Rule #99), determinism (Rule #20),
reaches-the-tick vs static, install-helper wire, malformed-raises (Rule #13).
"""
from __future__ import annotations

import numpy as np
import pytest

from m13_py import gnc
from m13_py.server import gain_schedule_loader as gsl
from m13_py.server import gnc_factories as factories

from _schedule_influence_helpers import (  # noqa: E402
    build_scheduler_via_loader,
    moment_rms,
    quat_cmd,
    square_grid,
    write_gain_table,
)

KIND = "linear-mpc"
DELTA_THRESHOLD_REL = 0.02  # INPUT_INFLUENCE_REGISTRY::linear-mpc-gain-schedule-influence
# The integral term needs ticks to accumulate under a sustained error.
_TICKS = 40
_ERR = 0.3  # sustained roll error (rad)


def _lmpc_table(integral_gain: float) -> dict:
    """Flat 2x2 grid: attitude integral gain = ``integral_gain``."""
    return square_grid(
        KIND,
        lambda mach, alt: {"attitude_integral_gain": integral_gain},
    )


def _lmpc_controller() -> "gnc.LinearMpcController":
    return gnc.LinearMpcController(gnc.LinearMpcParams.make_default(0.01))


def _scheduled(monkeypatch, tmp_path, preset: str, ig: float) -> "gnc.LinearMpcController":
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, preset, _lmpc_table(ig), KIND
    )
    assert sched is not None
    ctrl = _lmpc_controller()
    ctrl.set_schedule(sched)
    return ctrl


# 1. Loader builds a scheduler from a valid linear_mpc sidecar.
def test_linear_mpc_schedule_builds_from_table(monkeypatch, tmp_path) -> None:
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, "rocket_lmpc", _lmpc_table(2.0), KIND
    )
    assert sched is not None, "loader returned None for a valid linear_mpc sidecar"


# 2. Influence (Rule #99): a larger scheduled integral gain moves the moment.
@pytest.mark.essential
def test_linear_mpc_schedule_influence(monkeypatch, tmp_path) -> None:
    lo = _scheduled(monkeypatch, tmp_path, "rocket_lmpc_lo", 0.0)
    hi = _scheduled(monkeypatch, tmp_path, "rocket_lmpc_hi", 3.0)
    r_lo = moment_rms(lo, lambda: quat_cmd(_ERR), ticks=_TICKS)
    r_hi = moment_rms(hi, lambda: quat_cmd(_ERR), ticks=_TICKS)
    rel = abs(r_hi - r_lo) / max(abs(r_lo), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: linear_mpc integral-gain swap (0 → 3) produced "
        f"only {rel * 100:.3f}% delta in moment_command_rms "
        f"({r_lo:.4f} → {r_hi:.4f}; threshold {DELTA_THRESHOLD_REL * 100:.1f}%). "
        f"The linear-MPC schedule is a silent backdoor — it never reaches "
        f"compute()."
    )


# 3. Determinism (Rule #20): same integral gain -> bit-identical observable.
def test_linear_mpc_schedule_same_value_deterministic(monkeypatch, tmp_path) -> None:
    a = _scheduled(monkeypatch, tmp_path, "rocket_lmpc_a", 2.0)
    b = _scheduled(monkeypatch, tmp_path, "rocket_lmpc_b", 2.0)
    r_a = moment_rms(a, lambda: quat_cmd(_ERR), ticks=_TICKS)
    r_b = moment_rms(b, lambda: quat_cmd(_ERR), ticks=_TICKS)
    assert abs(r_a - r_b) < 1e-9, (
        f"determinism broken: same linear_mpc integral gain produced different "
        f"moment_command_rms ({r_a} vs {r_b})"
    )


# 4. The schedule reaches the tick vs the static (no-schedule) baseline.
def test_linear_mpc_schedule_reaches_tick_vs_static(monkeypatch, tmp_path) -> None:
    static = _lmpc_controller()  # no set_schedule → static default integral gain
    scheduled = _scheduled(monkeypatch, tmp_path, "rocket_lmpc_s", 3.0)
    r_static = moment_rms(static, lambda: quat_cmd(_ERR), ticks=_TICKS)
    r_sched = moment_rms(scheduled, lambda: quat_cmd(_ERR), ticks=_TICKS)
    rel = abs(r_sched - r_static) / max(abs(r_static), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"linear_mpc schedule does NOT reach the tick: scheduled integral "
        f"gain=3 ({r_sched:.4f}) matches the static baseline ({r_static:.4f}) "
        f"within {rel * 100:.3f}% — stash-and-warn regression."
    )


# 5. Factory install helper — _install_gain_schedule_if_available (the exact
#    helper the _CONTROL_TABLE lambda invokes on the inner before the
#    accel->attitude wrap) installs the sidecar and flips scheduling_active.
def test_linear_mpc_install_helper_wire(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_lmpc_fac", _lmpc_table(2.5))
    inner = _lmpc_controller()
    returned = factories._install_gain_schedule_if_available(
        inner, "rocket_lmpc_fac", KIND
    )
    assert returned is inner, "install helper must return the same controller"
    assert inner.scheduling_active is True, (
        "install helper did not install the linear_mpc gain schedule — "
        "the factory wire is broken"
    )
    bare = _lmpc_controller()
    factories._install_gain_schedule_if_available(bare, None, KIND)
    assert bare.scheduling_active is False


# 6. Fail-loud (Rule #13): a malformed sidecar raises, not silently no-ops.
def test_linear_mpc_malformed_schedule_raises(monkeypatch, tmp_path) -> None:
    bad = _lmpc_table(2.0)
    bad["anchors"][0]["attitude_integral_gain"] = "not-a-number"  # wrong type
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_lmpc_bad", bad)
    with pytest.raises(gsl.GainScheduleLoadError):
        gsl.load_scheduler_for_controller("rocket_lmpc_bad", KIND)
