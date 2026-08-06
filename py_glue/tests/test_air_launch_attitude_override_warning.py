"""J-AIR-LAUNCH-ATTITUDE-PROVENANCE (Rule #74 + Rule #36) — air launch
supersedes the ground launch elevation.

``_initial_state_from_request`` (app.py) builds the release quaternion from the
carrier geometry (``carrier_pitch_deg`` + ``release_pitch_offset_deg``) when
``mode=="air"``, silently dropping the operator's ``launch_pitch_deg``. That is
physically correct but SILENT: the elevation authored on Page 2.3 never reaches
the sim and the operator is never told.

``collect_air_launch_attitude_override_warnings`` surfaces the supersession as
a non-blocking ``info`` advisory (the run always proceeds — sandbox
philosophy).

Scope (Rule #38): the collector keys on ``launch_pitch_deg`` only. The heading
is resolved ``None``⇒azimuth at PARSE time by RunRequest's
``_aim_launch_heading_at_target`` model-validator, so at the collector an
authored heading is indistinguishable from the resolved default — flagging it
would false-positive on every air launch.

Unit + wire-level (FastAPI TestClient — Rule #14 / Rule #29 essential #4).

@req SR-DSN-SANDBOX-WARN-004 Rule #74 Rule #36 Rule #20
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_air_launch_attitude_override_warnings
from m13_py.server.app import create_app

_RULE = "rule-74-air-launch-attitude-override"


# ---------------------------------------------------------------------------
# Unit — the pure collector.
# ---------------------------------------------------------------------------
class TestCollector:
    def test_ground_mode_never_warns(self) -> None:
        # Ground launch honours launch_pitch_deg — nothing is dropped.
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="ground", launch_pitch_deg=45.0
        ) == []

    def test_ship_mode_never_warns(self) -> None:
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="ship", launch_pitch_deg=45.0
        ) == []

    def test_none_mode_never_warns(self) -> None:
        # No launch_mode block ⇒ legacy ground path ⇒ elevation is honoured.
        assert collect_air_launch_attitude_override_warnings(
            launch_mode=None, launch_pitch_deg=45.0
        ) == []

    def test_air_default_elevation_does_not_warn(self) -> None:
        # Air launch, default pitch (90°) ⇒ nothing was authored ⇒ silent.
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="air", launch_pitch_deg=90.0
        ) == []

    def test_air_non_default_pitch_warns_info(self) -> None:
        out = collect_air_launch_attitude_override_warnings(
            launch_mode="air", launch_pitch_deg=45.0
        )
        assert len(out) == 1
        w = out[0]
        assert w.rule == _RULE
        assert w.severity == "info"  # non-blocking — never 422s
        assert w.details["ignored_launch_pitch_deg"] == pytest.approx(45.0)
        assert "carrier_pitch_deg" in w.details["attitude_source"]

    def test_near_default_pitch_within_tolerance_is_silent(self) -> None:
        # A pitch a hair off 90° (FP noise) is not an authored elevation
        # (Rule #27 — no float `==`); the epsilon band keeps it silent.
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="air", launch_pitch_deg=90.0 - 1e-9
        ) == []

    def test_non_finite_pitch_is_silent(self) -> None:
        # NaN/Inf pitch is not a meaningful authored elevation (isfinite gate).
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="air", launch_pitch_deg=float("nan")
        ) == []
        assert collect_air_launch_attitude_override_warnings(
            launch_mode="air", launch_pitch_deg=float("inf")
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
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _attitude_warnings(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _RULE]


def test_ground_run_no_attitude_warning(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload(launch_pitch_deg=45.0))
    assert r.status_code == 200, r.text
    assert _attitude_warnings(r.json()) == []


def test_air_default_attitude_no_warning(client: TestClient) -> None:
    r = client.post(
        "/api/runs",
        json=_payload(
            launch_mode={
                "mode": "air",
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 250.0,
                "carrier_pitch_deg": 0.0,
            }
        ),
    )
    assert r.status_code == 200, r.text
    assert _attitude_warnings(r.json()) == []


def test_air_non_default_pitch_ships_info_in_sandbox(client: TestClient) -> None:
    r = client.post(
        "/api/runs",
        json=_payload(
            launch_pitch_deg=45.0,  # operator authored an elevation …
            launch_mode={
                "mode": "air",  # … but air launch ignores it
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 250.0,
                "carrier_pitch_deg": 0.0,
            },
        ),
    )
    assert r.status_code == 200, r.text  # sandbox always proceeds
    w = _attitude_warnings(r.json())
    assert len(w) == 1
    assert w[0]["severity"] == "info"
    assert w[0]["details"]["ignored_launch_pitch_deg"] == pytest.approx(45.0)


def test_air_non_default_pitch_strict_mode_still_proceeds(client: TestClient) -> None:
    # `info` severity never escalates to 422, even under strict_physics_check:
    # the physics is correct, only the disclosure was missing.
    r = client.post(
        "/api/runs",
        json=_payload(
            launch_pitch_deg=45.0,
            strict_physics_check=True,
            launch_mode={
                "mode": "air",
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 250.0,
                "carrier_pitch_deg": 0.0,
            },
        ),
    )
    assert r.status_code == 200, r.text  # info does not fail strict mode
    w = _attitude_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "info"
