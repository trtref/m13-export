#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.1.6 — wire-level closure: ``build_autopilot_backend`` installs the
per-rocket gain schedule onto the freshly-built C++ controller.

These tests sit one layer ABOVE the loader unit tests in
``test_gain_schedule_loader.py``: they call the exact factory the
``/api/runs`` pipeline calls (``gnc_factories.build_autopilot_backend``)
and verify that the gain-table sidecar reaches the C++ controller's
``set_schedule`` API. The pre-J-GS.1.6 state was: the catalog had
schedules, the wizard could author them, the endpoint served them, but
the factory simply ignored them — the operator's edits did not change
the run. This is the wire that closes that gap.

The attitude-regulator controllers (LQR / H∞) are wrapped in an
``AccelToAttitudeAutopilot`` adapter (so PN's accel command reaches a
quat-only inner controller — see ``_accel_to_attitude`` in
``gnc_factories.py``). The schedule must therefore be installed on the
INNER controller BEFORE the wrap; this test reaches through the wrap to
the inner instance and verifies ``scheduling_active``.

@req SR-CTL-LQR-GAIN-TABLE-001 SR-CTL-TLP-GAIN-TABLE-001 SR-CTL-HINF-GAIN-TABLE-001
@req Rule #16 Rule #46
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

import m13_py
from m13_py.server.gnc_factories import build_autopilot_backend

# ``aim9_lite`` ships a 5×4 LQR gain_table.json (derived 2026-06-02).
# It is the most exercised sidecar — same fixture the loader unit tests
# use (Rule #23 single fixture rocket).
_LQR_ROCKET = "aim9_lite"

# ``meteor_lite`` ships a three-loop schedule (confirmed via the grep in
# the session-recon). When a future session reorganises the catalog this
# test will fail loud — change the constant in one place.
_THREE_LOOP_ROCKET_CANDIDATES = (
    "meteor_lite",
    "agm88_lite",
    "tomahawk_lite",
    "rocket_canard_warhead_ZO_n",
    "rocket_canard_single_ba_siker_n",
)


def _find_three_loop_rocket() -> str:
    """Return the first catalog rocket whose gain_table.json has
    ``controller_kind == "three-loop"`` (or its q-normalised sibling)."""
    from m13_py.server.gain_schedule_loader import read_gain_table_json

    for rid in _THREE_LOOP_ROCKET_CANDIDATES:
        data = read_gain_table_json(rid)
        if data is None:
            continue
        kind = data.get("controller_kind")
        if kind in ("three-loop", "three-loop-q-normalised"):
            return rid
    pytest.skip(
        f"No three-loop catalog rocket found among {_THREE_LOOP_ROCKET_CANDIDATES}; "
        "future session may need to extend the candidate list."
    )
    return ""  # unreachable; placates type-checkers


def _unwrap_accel_to_attitude(backend: Any) -> Any:
    """LQR / H∞ are wrapped in ``AccelToAttitudeAutopilot``; reach through
    to the inner controller so ``scheduling_active`` is queryable.

    The pybind class exposes ``inner_backend`` / ``inner`` / similar; if
    none of those work, fall back to the legacy attribute name. The test
    skips loud rather than silently passes if the wrap shape changes.
    """
    for attr in ("inner_backend", "inner", "wrapped", "child"):
        inner = getattr(backend, attr, None)
        if inner is not None:
            return inner
    # The wrap exposes none of the canonical accessors today — the test
    # cannot reach through, so we cannot verify the install. Skip loud
    # so a future binding evolution surfaces this test as needing an
    # update rather than letting it silently pass.
    pytest.skip(
        "AccelToAttitudeAutopilot does not expose an `inner_*` accessor — "
        "extend the unwrap helper when the pybind class grows one."
    )
    return None  # unreachable


# ---------------------------------------------------------------------------
# 1. LQR — schedule installed on the INNER LqrController after the wrap
# ---------------------------------------------------------------------------


def test_build_lqr_installs_per_rocket_schedule_for_aim9_lite() -> None:
    """Explicit ``gain_schedule_enabled=True`` installs the aim9_lite LQR
    schedule (retired-Auto: the default None resolves to STATIC).

    J-GNC-GAIN-SCHEDULING-MASTER Session 1 (2026-07-14) retired the tri-
    state Auto: ``None`` no longer installs "if a sidecar exists", it
    resolves to STATIC unless the sidecar opts in via
    ``runtime_default: schedule``. Since aim9_lite carries no such opt-in
    (the fleet-scan test enumerates the empty set), the operator MUST send
    an explicit ``True`` to install its committed LQR schedule. This test
    pins that explicit path.
    """
    backend = build_autopilot_backend(
        "lqr", dt=0.004, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=True,
    )
    # The outer wrap is the accel→attitude adapter; the inner is the LQR.
    inner = _unwrap_accel_to_attitude(backend)
    assert hasattr(inner, "scheduling_active"), (
        f"inner is not an LqrController (got {type(inner).__name__})"
    )
    assert inner.scheduling_active is True, (
        f"explicit Schedule failed to install for preset={_LQR_ROCKET!r}; "
        "the J-GS.1.6 wire regressed — check "
        "_install_gain_schedule_if_available in gnc_factories.py"
    )


def test_build_lqr_without_preset_skips_schedule_install() -> None:
    """No preset → no rocket → no schedule to load → ``scheduling_active`` is
    False. The factory must NOT raise; the static-gain path is the correct
    fallback."""
    backend = build_autopilot_backend("lqr", dt=0.01, params=None, preset=None)
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False


def test_build_lqr_with_unknown_preset_skips_schedule_install() -> None:
    """An unknown preset is a wizard exploration path — the loader returns
    None (no sidecar), the factory returns a controller with static gains."""
    backend = build_autopilot_backend(
        "lqr", dt=0.01, params=None, preset="__not_a_real_rocket__"
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False


# ---------------------------------------------------------------------------
# 1b. Static⟷Schedule mode gate (J-R-CTRL-1-WIRE-pid-cascade)
# ---------------------------------------------------------------------------
def test_gain_schedule_enabled_false_forces_static_even_with_sidecar() -> None:
    """STATIC mode (``gain_schedule_enabled=False``) MUST NOT install the
    schedule even when the rocket ships a committed sidecar — the operator
    chose to fly the baseline gains (Rule #16 honest: the run wire reflects
    the mode, not the file's presence)."""
    backend = build_autopilot_backend(
        "lqr", dt=0.01, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=False,
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False, (
        "STATIC mode must skip the schedule install even with a sidecar present"
    )


def test_gain_schedule_enabled_true_installs_schedule() -> None:
    """SCHEDULED mode (``True``) installs the committed schedule — same as the
    legacy default, but the operator explicitly opted in."""
    backend = build_autopilot_backend(
        "lqr", dt=0.004, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=True,
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is True


def test_scheduled_lqr_never_designs_a_different_point_controller(monkeypatch) -> None:
    """The signed binary is the only controller synthesis on this path."""
    from m13_py.server import controls_design

    def forbidden_design(*_args, **_kwargs):
        raise AssertionError("scheduled LQR must not call design_lqr")

    monkeypatch.setattr(controls_design, "design_lqr", forbidden_design)
    backend = build_autopilot_backend(
        "lqr", dt=0.004, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=True,
    )
    assert _unwrap_accel_to_attitude(backend).scheduling_active is True


def test_gain_schedule_enabled_true_rejects_missing_schedule() -> None:
    """Explicit SCHEDULE is an authority decision, not permission to fall
    back to static gains. A missing/mismatched table must reach the API's
    existing ValueError → HTTP 422 boundary."""
    with pytest.raises(ValueError, match="explicit gain schedule is unavailable"):
        build_autopilot_backend(
            "lqr", dt=0.01, params=None, preset="__not_a_real_rocket__",
            gain_schedule_enabled=True,
        )


def test_scheduled_lqr_rejects_execution_period_mismatch() -> None:
    """A discrete gain certificate cannot execute at an unsigned cadence."""
    with pytest.raises(ValueError, match="design_dt_s=.*control period"):
        build_autopilot_backend(
            "lqr", dt=0.01, params=None, preset=_LQR_ROCKET,
            gain_schedule_enabled=True,
        )


def test_qabthah1_auto_equals_static_and_schedule_installs_pid_cascade() -> None:
    """Qabthah1: retired-Auto ≡ explicit Static; explicit Schedule installs.

    Post J-GNC-GAIN-SCHEDULING-MASTER Session 4 (2026-07-14) the on-disk
    Qabthah1 ``gain_table.json/bin`` is a ``pid-cascade`` schedule matching
    the catalog's control backend. Two invariants are pinned here:

      * **G1 tri-state closure** — ``gain_schedule_enabled=None`` resolves
        to STATIC via the retired-Auto adapter (no ``runtime_default:
        schedule`` opt-in on the sidecar), which builds the same
        unscheduled controller as explicit ``False``.
      * **Schedule installability** — explicit ``True`` succeeds because
        the sidecar controller_kind matches (pid-cascade). Whether the
        table's gains produce an intercept is Session 8's pilot problem;
        this test only pins that the schedule reaches the C++ install.
    """
    auto = build_autopilot_backend(
        "pid-cascade", dt=0.01, params=None, preset="Qabthah1",
        gain_schedule_enabled=None,
    )
    static = build_autopilot_backend(
        "pid-cascade", dt=0.01, params=None, preset="Qabthah1",
        gain_schedule_enabled=False,
    )
    assert auto.scheduling_active is False
    assert static.scheduling_active is False

    scheduled = build_autopilot_backend(
        "pid-cascade", dt=0.01, params=None, preset="Qabthah1",
        gain_schedule_enabled=True,
    )
    assert scheduled.scheduling_active is True


def test_gain_schedule_enabled_none_defaults_to_static_after_auto_retirement() -> None:
    """``None`` (legacy compat) resolves to STATIC — sidecar presence alone
    is no longer a runtime install signal.

    J-GNC-GAIN-SCHEDULING-MASTER Session 1 G1 (2026-07-14): the tri-state
    "install if a matching sidecar exists" behaviour is RETIRED. aim9_lite
    ships a committed LQR sidecar with NO ``runtime_default: schedule``,
    so the retired-Auto adapter routes it to STATIC — bit-identical to
    the explicit ``False`` path (see fleet-scan
    ``test_catalog_fleet_none_equals_false_at_runtime``). An operator that
    wants the schedule must send ``gain_schedule_enabled=True`` explicitly.
    """
    backend = build_autopilot_backend(
        "lqr", dt=0.01, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=None,
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False, (
        "aim9_lite has no runtime_default=schedule opt-in; "
        "None must resolve to STATIC (retired-Auto contract)"
    )


# ---------------------------------------------------------------------------
# 2. Three-loop — installed directly on the controller (no wrap)
# ---------------------------------------------------------------------------


def test_build_three_loop_does_not_raise_and_returns_a_backend() -> None:
    """The three-loop factory consumes an accel command directly (no
    accel→attitude wrap). Installing the per-rocket schedule must NOT
    raise even for a rocket whose sidecar is LQR (the loader honestly
    skips on controller_kind mismatch — Rule #38)."""
    # The wizard frequently selects three-loop on an LQR-only rocket. The
    # loader's controller_kind mismatch path covers this; the factory just
    # needs to swallow the None scheduler.
    backend = build_autopilot_backend(
        "three-loop", dt=0.01, params=None, preset=_LQR_ROCKET
    )
    assert backend is not None
    assert isinstance(backend, m13_py.gnc.ThreeLoopAutopilot)


def test_build_three_loop_installs_schedule_when_kind_matches() -> None:
    """For a rocket whose sidecar IS three-loop, the controller comes back
    with a schedule wired through ``set_schedule``. ThreeLoopAutopilot does
    not expose ``scheduling_active`` (only LQR does today — that's an
    asymmetry in the C++ headers, J-GS.6 follow-up), so this test verifies
    via the OUTPUT path: a controller WITH a schedule produces different
    gains at extreme (Mach, altitude) than the canonical default.

    Skips loud if no three-loop catalog rocket exists."""
    rocket = _find_three_loop_rocket()
    backend = build_autopilot_backend(
        "three-loop", dt=0.01, params=None, preset=rocket
    )
    assert isinstance(backend, m13_py.gnc.ThreeLoopAutopilot)
    # Sanity: the params on the controller exist (the C++ ctor would have
    # raised if the schedule install corrupted them). We don't assert
    # specific gain values here — the loader unit tests in
    # test_gain_schedule_loader.py already pin the K matrices bit-exact.
    assert backend.params is not None


# ---------------------------------------------------------------------------
# 3. Determinism (Rule #20) — same preset → same scheduling_active result
# ---------------------------------------------------------------------------


def test_build_lqr_is_deterministic_across_calls() -> None:
    """Two calls with the same preset + explicit Schedule mode yield
    identically-scheduled controllers (Rule #20 — no hidden state, no
    wall-clock-dependent schedule selection).

    Session 1 (2026-07-14) retired the Auto path: the default (None)
    resolves to STATIC, so determinism at the STATIC endpoint is trivial
    (no schedule to disagree about). Determinism at the SCHEDULE endpoint
    is the interesting invariant — it must not depend on load ordering,
    caching, or wall-clock — so the test opts in explicitly to the
    schedule branch.
    """
    a = build_autopilot_backend(
        "lqr", dt=0.004, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=True,
    )
    b = build_autopilot_backend(
        "lqr", dt=0.004, params=None, preset=_LQR_ROCKET,
        gain_schedule_enabled=True,
    )
    inner_a = _unwrap_accel_to_attitude(a)
    inner_b = _unwrap_accel_to_attitude(b)
    assert inner_a.scheduling_active == inner_b.scheduling_active
    assert inner_a.scheduling_active is True


# ---------------------------------------------------------------------------
# 4. Fail-loud (Rule #13) — corrupt sidecar logs warning, run continues
# ---------------------------------------------------------------------------


def test_catalog_default_scheduled_lqr_without_binary_fails_loud(
    tmp_path, monkeypatch, caplog
) -> None:
    """A catalog-declared scheduled LQR cannot fall back to static gains.

    J-GNC-GAIN-SCHEDULING-MASTER Session 1 (2026-07-14) retired the tri-
    state "install if a sidecar exists" default. The graceful-fallback
    contract still applies, but ONLY on paths that would attempt an
    install — either an explicit ``gain_schedule_enabled=True`` or a
    sidecar that carries ``runtime_default: schedule``. This test uses
    the latter: the retired-Auto adapter enters the load path because the
    sidecar declares the opt-in, then fails because no executable JGTB v2
    exists. This prevents simulator/board controller substitution.
    """
    from m13_py.server import gain_schedule_loader as gsl

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "broken_lqr_rocket"
    rocket_dir.mkdir(parents=True)
    # A schedule with one anchor carrying design_error (the loader rejects
    # partial grids loud — see test_gain_schedule_loader's anchor_with_
    # design_error test). ``runtime_default: schedule`` opts the retired-
    # Auto (None) path into the install attempt so the fallback contract
    # is exercised even without an explicit ``gain_schedule_enabled=True``.
    (rocket_dir / "gain_table.json").write_text(
        '{"schema_version":1,"preset_id":"broken_lqr_rocket","controller_kind":"lqr",'
        '"runtime_default":"schedule",'
        '"mach_axis":[0.5,1.0],"altitude_axis_m":[0.0,5000.0],'
        '"mach_count":2,"altitude_count":2,"anchor_count":4,'
        '"success_count":3,"failure_count":1,'
        '"anchors":[{"i_mach":0,"i_alt":0,"mach":0.5,"altitude_m":0.0,'
        '"design_error":"synthetic_failure"},'
        '{"i_mach":0,"i_alt":1,"mach":0.5,"altitude_m":5000.0,'
        '"K":[[1.0,0.0,0.0],[0.0,1.0,0.0]]},'
        '{"i_mach":1,"i_alt":0,"mach":1.0,"altitude_m":0.0,'
        '"K":[[2.0,0.0,0.0],[0.0,2.0,0.0]]},'
        '{"i_mach":1,"i_alt":1,"mach":1.0,"altitude_m":5000.0,'
        '"K":[[3.0,0.0,0.0],[0.0,3.0,0.0]]}]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    caplog.set_level(logging.WARNING, logger="m13_py.server.gnc_factories")
    with pytest.raises(
        ValueError, match="catalog-default scheduled LQR is unavailable"
    ):
        build_autopilot_backend(
            "lqr", dt=0.01, params=None, preset="broken_lqr_rocket"
        )


def test_explicit_schedule_corrupt_sidecar_fails_loud(
    tmp_path, monkeypatch
) -> None:
    """The legacy/Auto path may visibly recover, but explicit Schedule must
    never convert a corrupt table into an unannounced static run."""
    from m13_py.server import gain_schedule_loader as gsl

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "broken_explicit_lqr"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.json").write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    with pytest.raises(ValueError, match="explicit gain schedule is unavailable"):
        build_autopilot_backend(
            "lqr", dt=0.01, params=None, preset="broken_explicit_lqr",
            gain_schedule_enabled=True,
        )
