"""J-R7.43.2 (Zarchan Ch.5 — "Covariance Analysis and the Homing Loop") — the
missile's lateral-acceleration ceiling must be ≥ 3× the commanded target
maneuver (the chapter's 3-5× saturation-margin design rule), checked on the run
path from the mission's OWN target + missile — not just in Design Studio with
manual inputs.

`collect_acceleration_margin_warnings` flags accel_cmd_max < 3× the commanded
target maneuver. `error` severity → ships in sandbox, escalates to 422 under
`strict_physics_check`; the marginal 3-5× band is a non-blocking `warn`.

Unit + wire-level (FastAPI TestClient — Rule #14 / Rule #29 essential #4).

@req SR-DSN-SANDBOX-WARN-004 Rule #17 Rule #16 Zarchan Ch.5
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_acceleration_margin_warnings
from m13_py.server.app import create_app

_RULE = "rule-17-accel-saturation-margin"
_G0 = 9.80665


def _accel_for_g(g: float) -> List[float]:
    """Cross-range NED acceleration vector of magnitude `g` g."""
    return [0.0, g * _G0, 0.0]


# ---------------------------------------------------------------------------
# Unit — the pure collector.
# ---------------------------------------------------------------------------
class TestCollector:
    def test_no_guidance_no_check(self) -> None:
        assert collect_acceleration_margin_warnings(
            guidance_backend=None,
            target_acceleration_ned=_accel_for_g(5.0),
            accel_cmd_max_mps2=None,
        ) == []

    def test_non_target_seeking_no_check(self) -> None:
        for backend in ("passthrough", "ballistic", "pitch-program"):
            assert collect_acceleration_margin_warnings(
                guidance_backend=backend,
                target_acceleration_ned=_accel_for_g(5.0),
                accel_cmd_max_mps2=50.0,
            ) == [], backend

    def test_non_maneuvering_target_no_check(self) -> None:
        # Rule #36 — a non-maneuvering target never fabricates a margin warning.
        assert collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=[0.0, 0.0, 0.0],
            accel_cmd_max_mps2=10.0,
        ) == []

    def test_under_powered_is_error(self) -> None:
        # 5 g target, default cap (None → 100 m/s² ≈ 10.2 g) → ratio 2.04 < 3.
        out = collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=_accel_for_g(5.0),
            accel_cmd_max_mps2=None,
        )
        assert len(out) == 1
        w = out[0]
        assert w.rule == _RULE
        assert w.severity == "error"  # → 422 under strict
        assert w.details["target_maneuver_g"] == pytest.approx(5.0, abs=1e-6)
        assert w.details["missile_accel_cap_g"] == pytest.approx(100.0 / _G0, abs=1e-6)
        assert w.details["capability_vs_target_ratio"] == pytest.approx(
            (100.0 / _G0) / 5.0, rel=1e-6)

    def test_marginal_band_is_warn(self) -> None:
        # 5 g target, cap 200 m/s² ≈ 20.4 g → ratio 4.08 ∈ [3, 5) → warn.
        out = collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=_accel_for_g(5.0),
            accel_cmd_max_mps2=200.0,
        )
        assert len(out) == 1 and out[0].severity == "warn"

    def test_adequate_margin_no_warning(self) -> None:
        # 3 g target, cap 200 m/s² ≈ 20.4 g → ratio 6.8 ≥ 5 → silent.
        assert collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=_accel_for_g(3.0),
            accel_cmd_max_mps2=200.0,
        ) == []

    def test_apn_is_target_seeking(self) -> None:
        out = collect_acceleration_margin_warnings(
            guidance_backend="apn",
            target_acceleration_ned=_accel_for_g(5.0),
            accel_cmd_max_mps2=50.0,
        )
        assert len(out) == 1 and out[0].severity == "error"

    def test_nan_accel_is_safe(self) -> None:
        # Rule #12 — NaN comparison must not fabricate a warning or crash.
        assert collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=[0.0, math.nan, 0.0],
            accel_cmd_max_mps2=10.0,
        ) == []

    def test_none_target_no_check(self) -> None:
        assert collect_acceleration_margin_warnings(
            guidance_backend="pn",
            target_acceleration_ned=None,
            accel_cmd_max_mps2=10.0,
        ) == []


# ---------------------------------------------------------------------------
# Wire-level — through /api/runs.
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 4.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": {
            "position_ned": [2000.0, 0.0, -50.0],
            "velocity_ned": [0.0, 50.0, 0.0],
            "acceleration_ned": _accel_for_g(5.0),  # 5-g cross-range maneuver
            "moving": True,
        },
    }
    base.update(overrides)
    return base


def _margin_warnings(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _RULE]


def test_under_powered_ships_error_in_sandbox(client: TestClient) -> None:
    # 5 g target + default accel_cmd_max (100 m/s² ≈ 10.2 g) → ratio 2.04 < 3.
    r = client.post("/api/runs", json=_payload())
    assert r.status_code == 200, r.text  # sandbox proceeds
    w = _margin_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"
    assert w[0]["details"]["target_maneuver_g"] == pytest.approx(5.0, abs=1e-3)


def test_under_powered_strict_mode_422(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload(strict_physics_check=True))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["reason"] == "strict_physics_check_failed"


def test_adequate_cap_no_margin_warning(client: TestClient) -> None:
    # 3 g target + accel_cmd_max 200 m/s² ≈ 20.4 g → ratio 6.8 ≥ 5 → silent.
    r = client.post("/api/runs", json=_payload(
        target_pose={
            "position_ned": [2000.0, 0.0, -50.0],
            "velocity_ned": [0.0, 50.0, 0.0],
            "acceleration_ned": _accel_for_g(3.0),
            "moving": True,
        },
        guidance_params={"accel_cmd_max": 200.0},
    ))
    assert r.status_code == 200, r.text
    assert _margin_warnings(r.json()) == []


def test_non_maneuvering_target_no_margin_warning(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload(
        target_pose={
            "position_ned": [2000.0, 0.0, -50.0],
            "velocity_ned": [0.0, 50.0, 0.0],
            "acceleration_ned": [0.0, 0.0, 0.0],
            "moving": True,
        },
    ))
    assert r.status_code == 200, r.text
    assert _margin_warnings(r.json()) == []


def test_mission_type_derived_pn_is_covered(client: TestClient) -> None:
    # No explicit guidance_backend — a guided mission_type derives a PN homing
    # chain, so the margin check must still fire (the derived-guidance case).
    body = _payload(mission_type="intercept")
    body.pop("guidance_backend")
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    w = _margin_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"
