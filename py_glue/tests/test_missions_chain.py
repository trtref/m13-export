"""Rule #75 vehicle-to-simulation-scenario design-evidence pin tests."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer,bob:passb:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()

    # Rule #67 + Rule #68 — vehicle signing snapshots its catalog source.
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    rocket = catalog / "qabthah1"
    rocket.mkdir()
    (rocket / "rocket_properties.yaml").write_text("schema: v2\n")
    (rocket / "aero_coeffs.csv").write_text("mach,alpha,cd\n0.5,0,0.4\n")

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    # J-R7.RULE76.MISSIONS test-isolation hardening: audit._DB_PATH
    # snaps at module import (env-only). Patch the module attribute
    # so cross-file sweeps don't collide on audit_entries.counter.
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(c: TestClient, user="alice", password="passa") -> str:
    r = c.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _vehicle_draft(clone_source: str = "qabthah1") -> dict:
    return {
        "name": "TestRocket",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": clone_source,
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


def _create_vehicle(c: TestClient, tok: str, clone_source="qabthah1") -> str:
    r = c.post("/api/vehicles", json=_vehicle_draft(clone_source), headers=_h(tok))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _sign_vehicle(c: TestClient, vid: str, tok: str) -> str:
    s = c.post(f"/api/vehicles/{vid}/sign", json={"summary": "fixture", "acknowledgePartial": True}, headers=_h(tok))
    assert s.status_code == 200, s.text
    return s.json()["signedHash"]


def _create_signed_vehicle(c: TestClient, tok: str, clone_source="qabthah1") -> tuple[str, str]:
    vid = _create_vehicle(c, tok, clone_source)
    return vid, _sign_vehicle(c, vid, tok)


# J-R7.RULE82.MISSIONS — completion-ratio happy-path: this base draft
# represents a wizard pass where the operator visited every authoring
# page (the realistic Stage-2 flow). Tests focused on Rule #82's
# partial-sign gate live in `test_missions_completion_ratio.py` and
# override `visitedPages` explicitly.
_ALL_VISITED_PAGES = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)

_MISSION_DRAFT_BASE = {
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
        "type": "stationary", "latDeg": 26.0, "lonDeg": 46.0,
        "altM": 0.0, "radiusM": 100.0, "cepM": 50.0,
    },
    "visitedPages": _ALL_VISITED_PAGES,
}


def _create_mission(c: TestClient, tok: str, vehicle_id: str | None) -> str:
    payload = dict(_MISSION_DRAFT_BASE)
    if vehicle_id is not None:
        payload["vehicleId"] = vehicle_id
    r = c.post("/api/design/simulation-scenarios", json=payload, headers=_h(tok))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# 1. Sign-time enforcement — the 3 fail-loud branches
# ---------------------------------------------------------------------------


def test_sign_rejects_when_vehicle_id_is_null(client: TestClient) -> None:
    """422 + Rule #75 envelope when the draft has no vehicleId."""
    tok = _login(client)
    mid = _create_mission(client, tok, vehicle_id=None)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["rule"] == "Rule #75 — Cross-Stage Pin Discipline"
    assert d["dependency"] == "vehicle"
    assert "vehicle_id is null" in d["reason"]


def test_sign_rejects_when_vehicle_id_unknown(client: TestClient) -> None:
    """422 + dependency_not_found when vehicleId points at a ghost."""
    tok = _login(client)
    mid = _create_mission(client, tok, vehicle_id="ghost-vehicle-id")
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["rule"] == "Rule #75 — Cross-Stage Pin Discipline"
    assert "ghost-vehicle-id" in d["reason"]
    assert "is not in the vehicles store" in d["reason"]


def test_sign_rejects_when_vehicle_unsigned(client: TestClient) -> None:
    """409 + dependency_state='unsigned' when the vehicle exists but isn't signed."""
    tok = _login(client)
    # Create vehicle BUT DON'T sign it.
    vid = _create_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["rule"] == "Rule #75 — Cross-Stage Pin Discipline"
    assert d["dependency_state"] == "unsigned"
    assert "Sign the vehicle first" in d["reason"]


def test_sign_happy_path_captures_vehicle_pin(client: TestClient) -> None:
    """Happy path: signed vehicle → mission sign succeeds + manifest pins it."""
    tok = _login(client)
    vid, vsh = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    assert r.status_code == 200, r.text
    body = r.json()
    sm = body["signedManifest"]
    # J-R7.RULE82.MISSIONS — manifest bumped from v2 (vehicle pin) to
    # v4 (vehicle pin + completion projection + complete build provenance).
    # exercise both pins since `_MISSION_DRAFT_BASE` carries the full
    # visited-pages set.
    assert sm["manifestVersion"] == 4
    assert sm["vehiclePin"] == vsh
    # And the signed_hash binds it (changing the pin would change the hash).
    rec = missions._STORE[mid]
    assert rec.signed_manifest.vehicle_pin == vsh


# ---------------------------------------------------------------------------
# 2. Design-evidence verification
# ---------------------------------------------------------------------------



def test_verify_chain_ok_on_fresh_signed_mission(client: TestClient) -> None:
    tok = _login(client)
    vid, vsh = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))

    r = client.get(f"/api/design/simulation-scenarios/{mid}/verify-chain", headers=_h(tok))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["scenarioSigned"] is True
    assert len(body["pins"]) == 1
    p = body["pins"][0]
    assert p["kind"] == "vehicle"
    assert p["matches"] is True
    assert p["capturedSignedHash"] == vsh
    assert p["currentSignedHash"] == vsh


def test_verify_chain_reports_not_signed_when_scenario_is_draft(
    client: TestClient,
) -> None:
    tok = _login(client)
    vid, _ = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    r = client.get(f"/api/design/simulation-scenarios/{mid}/verify-chain", headers=_h(tok)).json()
    assert r["ok"] is False
    assert r["scenarioSigned"] is False
    assert r["reason"] == "simulation baseline is not signed"
    assert r["pins"] == []


def test_verify_chain_detects_vehicle_re_sign_drift(client: TestClient) -> None:
    """The post-sign vehicle edit shows up in verify-chain as a drifted
    vehicle pin (D-MIS-2 visible on the audit surface).

    This makes a post-sign vehicle change visible on the design surface."""
    tok = _login(client)
    vid, vsh_v1 = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))

    # Simulate post-sign drift by mutating the live hash.
    vsh_v2 = "e" * 64
    vehicles._STORE[vid].signed_hash = vsh_v2

    chain = client.get(f"/api/design/simulation-scenarios/{mid}/verify-chain", headers=_h(tok)).json()
    assert chain["ok"] is False
    assert "vehicle pin" in chain["reason"]
    p = chain["pins"][0]
    assert p["matches"] is False
    assert p["capturedSignedHash"] == vsh_v1
    assert p["currentSignedHash"] == vsh_v2
    assert "re-signed" in p["reason"]


def test_verify_chain_detects_deleted_vehicle(client: TestClient) -> None:
    """Vehicle deleted after mission sign — verify-chain says so."""
    tok = _login(client)
    vid, _ = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))

    # Yank the vehicle straight from the store (simulates a DELETE).
    del vehicles._STORE[vid]

    chain = client.get(f"/api/design/simulation-scenarios/{mid}/verify-chain", headers=_h(tok)).json()
    assert chain["ok"] is False
    p = chain["pins"][0]
    assert p["matches"] is False
    assert "no longer exists" in p["reason"]


def test_verify_chain_rejects_missing_vehicle_pin(client: TestClient) -> None:
    """A corrupted signed record with no captured pin fails explicitly."""
    tok = _login(client)
    vid, _ = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vid)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    # Strip the required pin to simulate record corruption.
    rec = missions._STORE[mid]
    rec.signed_manifest.vehicle_pin = None
    missions._persist(rec)

    chain = client.get(f"/api/design/simulation-scenarios/{mid}/verify-chain", headers=_h(tok)).json()
    assert chain["ok"] is False
    p = chain["pins"][0]
    assert p["matches"] is False
    assert "no captured vehicle-design pin" in p["reason"]
