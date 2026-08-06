#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.INDI-LMPC-WIRE — Rule #99 differential test for the INDI
(dynamic-inversion) gain schedule (``gain_table.json::indi``).

The INDI inner loop solves ``u = G⁺·(ν_cmd − ω̇_est)``: the control-
effectiveness matrix ``G`` maps a moment to the angular acceleration it
produces, so its pseudo-inverse ``G⁺`` maps a commanded angular acceleration
back to the moment to command. Doubling ``G`` halves the commanded moment for
the same ν — a direct, analytic influence of the scheduled gain on the per-tick
output.

Before J-GS.INDI-LMPC-WIRE the Python loader had NO builder for the
``dynamic-inversion`` kind (``supported_kinds()`` excluded it) AND
``build_autopilot_backend`` never wrapped the INDI lambda in
``_install_gain_schedule_if_available`` — so a committed ``gain_table.json``
was silently dropped and ``scheduling_active()`` was always False. The C++
``compute()`` already consumed a live schedule (indi_autopilot.cpp:99-109);
the gap was purely the Python install path. This test pins BOTH halves: the
loader builder (``build_scheduler_via_loader``) and the factory wire
(``build_autopilot_backend`` → ``scheduling_active``).

Rule #59 >= 5 cases: (1) loader builds, (2) influence (the Rule #99 claim),
(3) same-value determinism (Rule #20), (4) schedule reaches the tick vs the
static baseline, (5) factory install path, (6) malformed sidecar raises
(Rule #13).
"""
from __future__ import annotations

import pytest

from m13_py import gnc
from m13_py.server import gain_schedule_loader as gsl
from m13_py.server import gnc_factories as factories

from _schedule_influence_helpers import (  # noqa: E402  (sibling test helper)
    BIG_MOMENT_MAX,
    ang_accel_cmd,
    build_scheduler_via_loader,
    moment_rms,
    square_grid,
    write_gain_table,
)

KIND = "dynamic-inversion"
DELTA_THRESHOLD_REL = 0.02  # mirrors INPUT_INFLUENCE_REGISTRY::indi-gain-schedule-influence
# Pitch+yaw axes (moment_max default 5) — kept clear of saturation via the
# high BIG_MOMENT_MAX on the direct-path controllers.
_NU = [6.0, 6.0, 6.0]


def _indi_table(g: float) -> dict:
    """A flat 2x2 grid with control-effectiveness G = g·I (3x3)."""
    return square_grid(
        KIND,
        lambda mach, alt: {
            "control_effectiveness": [[g, 0.0, 0.0], [0.0, g, 0.0], [0.0, 0.0, g]],
        },
    )


def _indi_controller() -> "gnc.IndiAutopilot":
    p = gnc.IndiAutopilotParams()
    p.moment_max = BIG_MOMENT_MAX
    return gnc.IndiAutopilot(p)


def _scheduled(monkeypatch, tmp_path, preset: str, g: float) -> "gnc.IndiAutopilot":
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, preset, _indi_table(g), KIND
    )
    assert sched is not None
    ctrl = _indi_controller()
    ctrl.set_schedule(sched)
    return ctrl


# 1. Loader builds a scheduler from a valid indi gain_table.json sidecar.
def test_indi_schedule_builds_from_table(monkeypatch, tmp_path) -> None:
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, "rocket_indi", _indi_table(2.0), KIND
    )
    assert sched is not None, "loader returned None for a valid indi sidecar"


# 2. Influence (Rule #99): scaling G measurably moves the commanded moment.
@pytest.mark.essential
def test_indi_schedule_influence(monkeypatch, tmp_path) -> None:
    lo = _scheduled(monkeypatch, tmp_path, "rocket_indi_lo", 1.0)
    hi = _scheduled(monkeypatch, tmp_path, "rocket_indi_hi", 4.0)
    r_lo = moment_rms(lo, lambda: ang_accel_cmd(_NU))
    r_hi = moment_rms(hi, lambda: ang_accel_cmd(_NU))
    rel = abs(r_hi - r_lo) / max(abs(r_lo), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: INDI G swap (1·I → 4·I) produced only "
        f"{rel * 100:.3f}% delta in moment_command_rms ({r_lo:.4f} → {r_hi:.4f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). The G schedule is a "
        f"silent backdoor — it never reaches compute()."
    )


# 3. Determinism (Rule #20): the same G yields a bit-identical observable.
def test_indi_schedule_same_value_deterministic(monkeypatch, tmp_path) -> None:
    a = _scheduled(monkeypatch, tmp_path, "rocket_indi_a", 2.0)
    b = _scheduled(monkeypatch, tmp_path, "rocket_indi_b", 2.0)
    r_a = moment_rms(a, lambda: ang_accel_cmd(_NU))
    r_b = moment_rms(b, lambda: ang_accel_cmd(_NU))
    assert abs(r_a - r_b) < 1e-9, (
        f"determinism broken: same INDI G produced different "
        f"moment_command_rms ({r_a} vs {r_b})"
    )


# 4. The schedule reaches the tick — scheduled G=4 differs from the static
#    (no-schedule) controller, whose default G is identity.
def test_indi_schedule_reaches_tick_vs_static(monkeypatch, tmp_path) -> None:
    static = _indi_controller()  # no set_schedule → static identity G
    scheduled = _scheduled(monkeypatch, tmp_path, "rocket_indi_s", 4.0)
    r_static = moment_rms(static, lambda: ang_accel_cmd(_NU))
    r_sched = moment_rms(scheduled, lambda: ang_accel_cmd(_NU))
    rel = abs(r_sched - r_static) / max(abs(r_static), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"INDI schedule does NOT reach the tick: scheduled G=4 ({r_sched:.4f}) "
        f"matches the static baseline ({r_static:.4f}) within {rel * 100:.3f}% — "
        f"stash-and-warn regression."
    )


# 5. Factory full chain — build_autopilot_backend installs an explicitly
#    selected sidecar via _install_gain_schedule_if_available.  The retired
#    Auto mode deliberately keeps an omitted selection on static gains.
def test_indi_factory_full_chain_installs(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_indi_fac", _indi_table(3.0))
    scheduled = factories.build_autopilot_backend(
        "dynamic-inversion",
        dt=0.01,
        preset="rocket_indi_fac",
        gain_schedule_enabled=True,
    )
    static = factories.build_autopilot_backend(
        "dynamic-inversion", dt=0.01, preset=None
    )
    assert scheduled.scheduling_active is True, (
        "factory did not install the INDI gain schedule — "
        "_install_gain_schedule_if_available wrap missing/broken"
    )
    assert static.scheduling_active is False, (
        "factory reported scheduling_active with no preset/sidecar"
    )


# 6. Fail-loud (Rule #13): a malformed sidecar raises, not silently no-ops.
def test_indi_malformed_schedule_raises(monkeypatch, tmp_path) -> None:
    bad = _indi_table(2.0)
    # Corrupt the first anchor's effectiveness matrix (wrong row width).
    bad["anchors"][0]["control_effectiveness"] = [[1.0, 0.0], [0.0, 1.0]]
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_indi_bad", bad)
    with pytest.raises(gsl.GainScheduleLoadError):
        gsl.load_scheduler_for_controller("rocket_indi_bad", KIND)
