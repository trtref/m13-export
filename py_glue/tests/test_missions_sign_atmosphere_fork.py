"""J-ENV-MSIS regression — mission sign after a vehicle fork with a
selected atmosphere profile.

Founding bug (2026-07-06): the TS wizard gained six J-ENV-MSIS fields in
``MISSION_ENVIRONMENT_DEFAULTS`` (``atmosphereProfileId`` /
``atmosphereAdvancedEnabled`` / ``f107`` / ``f107a`` / ``ap`` /
``windModel``) but the server's ``EnvironmentDict`` (Rule #79 typed
companion, ``extra="forbid"``) was never extended. Every Page 2.7 visit
after selecting a climatology profile poisoned the client draft: every
subsequent ``PATCH /api/design/simulation-scenarios/{id}/draft`` 422'd with
``extra_forbidden``, so the Rule #75 vehicle pin
(``Page210Review.vue`` → ``mission.update({vehicleId})``) never reached
the server. The sign call then died with «cannot sign: vehicle
dependency not provided» — a misleading symptom two layers away from
the root cause (Rule #15).

The fork path made it deterministic: forking resets the mission binding
(``mission.reset()`` clears ``draft.vehicleId``), so the pin PATCH was
the ONLY carrier of the vehicle binding — and it was the one being
rejected.

This suite pins the wire-level journey:

  1. PATCH with the full MSIS environment (profile selected) succeeds.
  2. The vehicle pin lands on the same wire and persists.
  3. Sign succeeds (Rule #75 satisfied).
  4. The Rule #79 wall still stands: a rogue environment key 422s.

@req SR-ENV-ATM-MSIS-001 + Rule #75 + Rule #79 + Rule #14
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, reference_trajectory, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    # This regression owns the environment + vehicle-pin handoff; reference
    # generation/adoption authority is covered independently.
    monkeypatch.setattr(
        reference_trajectory,
        "mission_reference_binding_issue",
        lambda _trajectory, *, expected_rocket_id=None: None,
    )

    catalog = tmp_path / "catalog"
    catalog.mkdir()
    d = catalog / "qabthah1"
    d.mkdir()
    (d / "rocket_properties.yaml").write_text("meta: {id: qabthah1}\n")
    (d / "aero_coeffs.csv").write_text("mach,alpha,cd\n0.5,0,0.4\n")

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login", json={"username": "alice", "password": "passa"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


_VEHICLE_DRAFT: dict[str, Any] = {
    "name": "Fork-Env Regression Rocket",
    "family": "single_stage_tactical",
    "source": "clone",
    "cloneSource": "qabthah1",
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5, "diameterM": 0.13,
        "finenessRatio": 11.5, "wallThicknessMm": 2.0,
    },
    "stages": [{
        "index": 1, "name": "Booster", "finConfig": "X",
        "finCount": 4,
    }],
}

_ALL_VISITED_PAGES = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)

# The mission is created WITHOUT vehicleId — the post-fork state:
# `mission.reset()` cleared the binding, and the Rule #75 pin arrives
# later as a PATCH (Page210Review.vue).
_MISSION_DRAFT_NO_VEHICLE: dict[str, Any] = {
    "missionType": "ballistic",
    "launchSite": {
        "country": "SA", "siteName": "T1",
        "latDeg": 24.0, "lonDeg": 45.0, "altM": 600.0,
    },
    "launchSetup": {
        "elevationDeg": 5.0, "azimuthDeg": 90.0,
        "windowStart": None, "windowEnd": None,
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary",
        "latDeg": 26.0, "lonDeg": 46.0,
        "altM": 0.0, "radiusM": 100.0, "cepM": 50.0,
    },
    "visitedPages": _ALL_VISITED_PAGES,
}

# The exact shape Page 2.7 persists after the operator selects a
# climatology profile (freshMissionEnvironment() + an explicit pick) —
# the payload that 422'd pre-fix.
_MSIS_ENVIRONMENT: dict[str, Any] = {
    "atmosphere": "isa",
    "atmosphereProfileId": "midlat_summer_solarmax",
    "atmosphereAdvancedEnabled": True,
    "f107": 200,
    "f107a": 200,
    "ap": 30,
    "windModel": "simple",
    "surface_temp_c": 15.0,
    "surface_pressure_hpa": 1013.25,
    "humidityPct": 50.0,
    "windLayers": [
        {"altitude_m": 0, "speed_mps": 3, "heading_deg": 270},
        {"altitude_m": 1000, "speed_mps": 6, "heading_deg": 280},
    ],
}


def _create_signed_vehicle(client: TestClient, token: str) -> str:
    r = client.post("/api/vehicles", json=_VEHICLE_DRAFT, headers=_h(token))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    s = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "fork-env fixture", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert s.status_code == 200, s.text
    return vid


def test_fork_then_profile_selection_then_sign_succeeds(
    client: TestClient,
) -> None:
    """The founding journey, end-to-end on the real wire.

    Pre-fix: step 2 422'd (extra_forbidden on the six MSIS keys), so
    step 3's pin never persisted and step 4 returned «cannot sign:
    vehicle dependency not provided».
    """
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)

    # 1. Post-fork mission: no vehicle binding yet.
    r = client.post(
        "/api/design/simulation-scenarios", json=_MISSION_DRAFT_NO_VEHICLE, headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    assert r.json()["draft"].get("vehicleId") is None

    # 2. Page 2.7 visit — the operator selects a climatology profile.
    #    This PATCH was the poisoned one (422 pre-fix).
    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"environment": _MSIS_ENVIRONMENT},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["environment"] == _MSIS_ENVIRONMENT

    # 3. Page 2.10 Review — the Rule #75 vehicle pin.
    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"vehicleId": vid},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["vehicleId"] == vid

    # 4. Sign — Rule #75 satisfied, no «vehicle dependency not provided».
    r = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={"summary": "fork-env regression"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["signedAt"] is not None


def test_environment_and_vehicle_pin_in_one_patch(client: TestClient) -> None:
    """The debounced store often coalesces the environment edit and the
    pin into ONE PATCH (Rule #81 flush drains queued writes together) —
    that combined payload must also pass."""
    tok = _login(client)
    vid = _create_signed_vehicle(client, tok)
    r = client.post(
        "/api/design/simulation-scenarios", json=_MISSION_DRAFT_NO_VEHICLE, headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]

    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"environment": _MSIS_ENVIRONMENT, "vehicleId": vid},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()["draft"]
    assert body["vehicleId"] == vid
    assert body["environment"] == _MSIS_ENVIRONMENT


def test_rogue_environment_key_still_rejects(client: TestClient) -> None:
    """The fix widened the schema to the six REAL fields — it must NOT
    have weakened the Rule #79 drift wall. An unknown key still 422s."""
    tok = _login(client)
    r = client.post(
        "/api/design/simulation-scenarios", json=_MISSION_DRAFT_NO_VEHICLE, headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    mid = r.json()["id"]

    poisoned = {**_MSIS_ENVIRONMENT, "atmosphereProfileID": "isa_standard"}
    r = client.patch(
        f"/api/design/simulation-scenarios/{mid}/draft",
        json={"environment": poisoned},
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text
    assert "Rule #79" in r.text
