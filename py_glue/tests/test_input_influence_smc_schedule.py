#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.INDI-LMPC-WIRE — Rule #99 differential test for the sliding-mode
(SMC) gain schedule (``gain_table.json::smc``).

The SMC law is ``u = −Λ·ω − K·sat(s/Φ) − η·s``: the scheduled robust gain
``K`` sets the magnitude of the discontinuous switching term, so a larger
scheduled ``K`` commands a proportionally larger moment to drive the sliding
variable to the surface — the differential observable.

SMC consumes ``quat_cmd`` → the factory wraps it in the accel→attitude
adapter, which HIDES the inner controller's ``scheduling_active`` flag. The
direct-path tests (loader → ``set_schedule`` on a bare ``SlidingModeController``
→ ``compute``) prove the loader builder + the C++ consumption; the factory
wire is proven via ``_install_gain_schedule_if_available`` on the bare inner
(the exact helper the ``_CONTROL_TABLE`` lambda invokes before the wrap).

Rule #59 >= 5 cases: builds, influence (Rule #99), determinism (Rule #20),
reaches-the-tick vs static, install-helper wire, malformed-raises (Rule #13).
"""
from __future__ import annotations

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

KIND = "sliding-mode-control"
DELTA_THRESHOLD_REL = 0.02  # INPUT_INFLUENCE_REGISTRY::smc-gain-schedule-influence


def _smc_table(k: float) -> dict:
    """Flat 2x2 grid: robust gain K = ``k`` on all 3 axes (Phi/eta fixed)."""
    return square_grid(
        KIND,
        lambda mach, alt: {
            "smc_K": [k, k, k],
            "smc_Phi": [0.1, 0.1, 0.1],
            "smc_eta": 0.5,
        },
    )


def _smc_controller() -> "gnc.SlidingModeController":
    p = gnc.SlidingModeControllerParams.make_default(0.01)
    p.moment_max = BIG_MOMENT_MAX
    return gnc.SlidingModeController(p)


def _scheduled(monkeypatch, tmp_path, preset: str, k: float) -> "gnc.SlidingModeController":
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, preset, _smc_table(k), KIND
    )
    assert sched is not None
    ctrl = _smc_controller()
    ctrl.set_schedule(sched)
    return ctrl


# 1. Loader builds a scheduler from a valid smc sidecar.
def test_smc_schedule_builds_from_table(monkeypatch, tmp_path) -> None:
    sched = build_scheduler_via_loader(
        monkeypatch, tmp_path, "rocket_smc", _smc_table(5.0), KIND
    )
    assert sched is not None, "loader returned None for a valid smc sidecar"


# 2. Influence (Rule #99): a larger scheduled K moves the commanded moment.
@pytest.mark.essential
def test_smc_schedule_influence(monkeypatch, tmp_path) -> None:
    lo = _scheduled(monkeypatch, tmp_path, "rocket_smc_lo", 1.0)
    hi = _scheduled(monkeypatch, tmp_path, "rocket_smc_hi", 30.0)
    r_lo = moment_rms(lo, lambda: quat_cmd(0.3))
    r_hi = moment_rms(hi, lambda: quat_cmd(0.3))
    rel = abs(r_hi - r_lo) / max(abs(r_lo), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: smc K swap (1 → 30) produced only "
        f"{rel * 100:.3f}% delta in moment_command_rms ({r_lo:.4f} → {r_hi:.4f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). The SMC schedule is a "
        f"silent backdoor — it never reaches compute()."
    )


# 3. Determinism (Rule #20): same K -> bit-identical observable.
def test_smc_schedule_same_value_deterministic(monkeypatch, tmp_path) -> None:
    a = _scheduled(monkeypatch, tmp_path, "rocket_smc_a", 8.0)
    b = _scheduled(monkeypatch, tmp_path, "rocket_smc_b", 8.0)
    r_a = moment_rms(a, lambda: quat_cmd(0.3))
    r_b = moment_rms(b, lambda: quat_cmd(0.3))
    assert abs(r_a - r_b) < 1e-9, (
        f"determinism broken: same smc K produced different "
        f"moment_command_rms ({r_a} vs {r_b})"
    )


# 4. The schedule reaches the tick vs the static (no-schedule) baseline.
def test_smc_schedule_reaches_tick_vs_static(monkeypatch, tmp_path) -> None:
    static = _smc_controller()  # no set_schedule → static default K
    scheduled = _scheduled(monkeypatch, tmp_path, "rocket_smc_s", 30.0)
    r_static = moment_rms(static, lambda: quat_cmd(0.3))
    r_sched = moment_rms(scheduled, lambda: quat_cmd(0.3))
    rel = abs(r_sched - r_static) / max(abs(r_static), 1e-9)
    assert rel > DELTA_THRESHOLD_REL, (
        f"smc schedule does NOT reach the tick: scheduled K=30 ({r_sched:.4f}) "
        f"matches the static baseline ({r_static:.4f}) within {rel * 100:.3f}% — "
        f"stash-and-warn regression."
    )


# 5. Factory install helper — _install_gain_schedule_if_available (the exact
#    helper the _CONTROL_TABLE lambda invokes on the inner before the
#    accel->attitude wrap) installs an explicitly selected schedule and flips
#    scheduling_active. ``enabled=None`` is intentionally static since the
#    retired Auto mode must not install merely because a sidecar exists.
def test_smc_install_helper_wire(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_smc_fac", _smc_table(20.0))
    inner = _smc_controller()
    returned = factories._install_gain_schedule_if_available(
        inner, "rocket_smc_fac", KIND, enabled=True
    )
    assert returned is inner, "install helper must return the same controller"
    assert inner.scheduling_active is True, (
        "install helper did not install the smc gain schedule — "
        "the factory wire is broken"
    )
    # No preset → no install.
    bare = _smc_controller()
    factories._install_gain_schedule_if_available(bare, None, KIND)
    assert bare.scheduling_active is False


# 6. Fail-loud (Rule #13): a malformed sidecar raises, not silently no-ops.
def test_smc_malformed_schedule_raises(monkeypatch, tmp_path) -> None:
    bad = _smc_table(5.0)
    bad["anchors"][0]["smc_K"] = [1.0, 2.0]  # wrong width (needs 3 axes)
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", tmp_path, raising=True)
    write_gain_table(tmp_path, "rocket_smc_bad", bad)
    with pytest.raises(gsl.GainScheduleLoadError):
        gsl.load_scheduler_for_controller("rocket_smc_bad", KIND)
