#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R-CTRL-1-WIRE-smc — wire-level closure: ``build_autopilot_backend``
installs the per-rocket sliding-mode-control gain schedule onto the
freshly-built C++ ``SlidingModeController``.

This sits one layer ABOVE the loader unit tests: it designs a real SMC
schedule from a catalog rocket's aero (``controls_design.design_smc_
schedule``), writes the JSON sidecar into a tmp catalog root, and verifies
the sidecar reaches the C++ controller's ``set_schedule`` API through the
exact factory the ``/api/runs`` pipeline calls.

Pre-J-R-CTRL-1-WIRE-smc the SMC factory entry built the controller and
wrapped it in the accel→attitude adapter but NEVER installed a schedule —
the operator could author an SMC heatmap on Page 3.4b, the endpoint would
serve it, but the run ignored it. This is the wire that closes that gap
(Rule #16 runtime reach + Rule #46 consumer reach).

``SlidingModeController`` is wrapped in an ``AccelToAttitudeAutopilot``
adapter (so PN's accel command reaches a quat-only inner controller). The
schedule must be installed on the INNER controller BEFORE the wrap; this
test reaches through the wrap to the inner instance and verifies
``scheduling_active``.

@req SR-CTL-SMC-SCHED2D-001 SR-CTL-SMC-SCHED2D-002 Rule #16 Rule #46
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

import m13_py
from m13_py.server import controls_design
from m13_py.server.gnc_factories import build_autopilot_backend

# A catalog rocket whose aero CSVs let the SMC moment-authority design
# converge on every grid point (same fixture family the design smoke test
# uses). If a future catalog reorg removes it, this constant fails loud.
_SMC_ROCKET = "Qabthah1"


def _unwrap_accel_to_attitude(backend: Any) -> Any:
    """SMC is wrapped in ``AccelToAttitudeAutopilot``; reach through to the
    inner controller so ``scheduling_active`` is queryable."""
    for attr in ("inner_backend", "inner", "wrapped", "child"):
        inner = getattr(backend, attr, None)
        if inner is not None:
            return inner
    pytest.skip(
        "AccelToAttitudeAutopilot does not expose an `inner_*` accessor — "
        "extend the unwrap helper when the pybind class grows one."
    )
    return None  # unreachable


def _write_smc_sidecar(rocket_dir) -> None:
    """Design a real SMC schedule from the rocket aero + persist the JSON
    sidecar the loader resolves."""
    sched = controls_design.design_smc_schedule(
        _SMC_ROCKET,
        [0.5, 1.5, 3.0],
        [0.0, 5000.0, 12000.0],
    )
    assert sched.failure_count == 0, (
        f"fixture rocket {_SMC_ROCKET!r} should design cleanly; got "
        f"{sched.failure_count} anchor failures"
    )
    data = controls_design.schedule_to_json_dict(sched)
    (rocket_dir / "gain_table.json").write_text(
        json.dumps(data), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# 1. Happy path — schedule installed on the INNER controller after the wrap
# ---------------------------------------------------------------------------


def test_build_smc_installs_per_rocket_schedule(tmp_path, monkeypatch) -> None:
    """``build_autopilot_backend("sliding-mode-control", preset=...)`` returns
    an AccelToAttitudeAutopilot whose inner SlidingModeController has the
    catalog schedule installed (``scheduling_active is True``)."""
    from m13_py.server import gain_schedule_loader as gsl

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / _SMC_ROCKET
    rocket_dir.mkdir(parents=True)
    _write_smc_sidecar(rocket_dir)
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    backend = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset=_SMC_ROCKET
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert hasattr(inner, "scheduling_active"), (
        f"inner is not a SlidingModeController (got {type(inner).__name__})"
    )
    assert inner.scheduling_active is True, (
        "SMC gain schedule was NOT installed — the J-R-CTRL-1-WIRE-smc wire "
        "regressed; check _install_gain_schedule_if_available + the "
        "_CONTROL_TABLE 'sliding-mode-control' entry in gnc_factories.py"
    )


# ---------------------------------------------------------------------------
# 2. No preset / unknown preset — honest static-gain fallback (Rule #38)
# ---------------------------------------------------------------------------


def test_build_smc_without_preset_skips_schedule_install() -> None:
    """No preset → no rocket → no schedule. The factory must NOT raise; the
    static-gain path is the correct fallback."""
    backend = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset=None
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False


def test_build_smc_with_unknown_preset_skips_schedule_install() -> None:
    """An unknown preset is a wizard exploration path — the loader returns
    None (no sidecar), the factory returns a controller with static gains."""
    backend = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset="__not_a_rocket__"
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False


# ---------------------------------------------------------------------------
# 3. Determinism (Rule #20) — same preset → same scheduling_active result
# ---------------------------------------------------------------------------


def test_build_smc_is_deterministic_across_calls(tmp_path, monkeypatch) -> None:
    """Two calls with the same preset yield identically-scheduled
    controllers (Rule #20 — no hidden state)."""
    from m13_py.server import gain_schedule_loader as gsl

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / _SMC_ROCKET
    rocket_dir.mkdir(parents=True)
    _write_smc_sidecar(rocket_dir)
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    a = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset=_SMC_ROCKET
    )
    b = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset=_SMC_ROCKET
    )
    inner_a = _unwrap_accel_to_attitude(a)
    inner_b = _unwrap_accel_to_attitude(b)
    assert inner_a.scheduling_active == inner_b.scheduling_active is True


# ---------------------------------------------------------------------------
# 4. Fail-loud (Rule #13) — partial-grid sidecar logs a warning, run continues
# ---------------------------------------------------------------------------


def test_partial_smc_sidecar_does_not_brick_the_run(
    tmp_path, monkeypatch, caplog
) -> None:
    """A sidecar carrying a ``design_error`` anchor must NOT raise out of
    ``build_autopilot_backend`` — the run is more valuable than the
    schedule. The factory logs a warning + returns a static-gain
    controller."""
    from m13_py.server import gain_schedule_loader as gsl

    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "broken_smc_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.json").write_text(
        json.dumps({
            "schema_version": 1,
            "preset_id": "broken_smc_rocket",
            "controller_kind": "sliding-mode-control",
            "mach_axis": [0.5, 1.0],
            "altitude_axis_m": [0.0, 5000.0],
            "mach_count": 2, "altitude_count": 2, "anchor_count": 4,
            "success_count": 3, "failure_count": 1,
            "anchors": [
                {"i_mach": 0, "i_alt": 0, "mach": 0.5, "altitude_m": 0.0,
                 "design_error": "synthetic_failure"},
                {"i_mach": 0, "i_alt": 1, "mach": 0.5, "altitude_m": 5000.0,
                 "smc_K": [1.0, 2.0, 2.0], "smc_Phi": [1.0, 1.0, 1.0],
                 "smc_eta": 1.0},
                {"i_mach": 1, "i_alt": 0, "mach": 1.0, "altitude_m": 0.0,
                 "smc_K": [1.0, 2.0, 2.0], "smc_Phi": [1.0, 1.0, 1.0],
                 "smc_eta": 1.0},
                {"i_mach": 1, "i_alt": 1, "mach": 1.0, "altitude_m": 5000.0,
                 "smc_K": [1.0, 2.0, 2.0], "smc_Phi": [1.0, 1.0, 1.0],
                 "smc_eta": 1.0},
            ],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)

    caplog.set_level(logging.WARNING, logger="m13_py.server.gnc_factories")
    backend = build_autopilot_backend(
        "sliding-mode-control", dt=0.01, params=None, preset="broken_smc_rocket"
    )
    inner = _unwrap_accel_to_attitude(backend)
    assert inner.scheduling_active is False
    assert any(
        "gain-schedule load failed" in rec.getMessage().lower()
        or "design_error" in rec.getMessage()
        for rec in caplog.records
    ), f"expected a warning log; got {[r.getMessage() for r in caplog.records]}"
