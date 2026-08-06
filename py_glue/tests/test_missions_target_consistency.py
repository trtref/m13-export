"""J-R7.52 (GAP E) — the wizard sign gate enforces regime ↔ target consistency.

Pre-J-R7.52 ``missions.py``'s sign gate checked only 3 non-null items
(missionType / launchSite / targetType); the regime↔target consistency rule
was previously absent from the persisted-scenario sign boundary and therefore never reached on the
wizard sign path. So an API caller (or a wizard race) could FINALISE a
logically-invalid mission — a data-collection sortie aimed at a stationary
target, an intercept aimed at an area, a ballistic shot chasing a moving track.

This proves the sign gate now rejects those combos with a clear reason
(Rule #13 fail-loud) and accepts the consistent ones, through the live FastAPI
TestClient (Rule #14 wire-level). The backend mapping mirrors the wizard UI's
``MISSION_TYPE_ALLOWED_TARGETS`` (Rule #14 parity) and is consistent with
the generated canonical coupling (data-collection ⟺ none; intercept → moving/stationary).

@req SR-PERSIST-002 Rule #13 Rule #14 Rule #18
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_USERS = "alice:passa:engineer|approver|viewer,bob:passb:engineer|approver|viewer"
os.environ.setdefault("JIHAD_USERS", _USERS)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _USERS
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _h(client: TestClient) -> Dict[str, str]:
    r = client.post("/api/auth/login", json={"username": "alice", "password": "passa"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


_LAUNCH_SITE = {
    "country": "US", "siteName": "Range", "latDeg": 32.0, "lonDeg": -106.0,
    "altM": 1200.0,
}


def _sign(client: TestClient, mission_type: str, target_type: str):
    """Create a 3-item-complete draft with the given (regime, target) and sign."""
    h = _h(client)
    # Rule #75: mission sign requires a pinned, signed vehicle.
    veh = client.post("/api/vehicles", json={
        "name": "fixture",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {"lengthM": 1.5, "diameterM": 0.13, "finenessRatio": 11.5, "wallThicknessMm": 2.0},
        "stages": [{"index": 1, "name": "Booster", "finConfig": "X", "finCount": 4}],
    }, headers=h)
    assert veh.status_code == 201, veh.text
    vid = veh.json()["id"]
    vs = client.post(f"/api/vehicles/{vid}/sign", json={"acknowledgePartial": True}, headers=h)
    assert vs.status_code == 200, vs.text
    draft: Dict[str, Any] = {
        "missionType": mission_type,
        "launchSite": dict(_LAUNCH_SITE),
        "targetType": target_type,
        "vehicleId": vid,
    }
    rid = client.post("/api/design/simulation-scenarios", json=draft, headers=h).json()["id"]
    return client.post(f"/api/design/simulation-scenarios/{rid}/sign", json={"acknowledgePartial": True}, headers=h)


# =============================================================================
# Backend mapping parity + structure (Rule #14)
# =============================================================================
class TestMappingParity:
    def test_mapping_covers_every_regime(self) -> None:
        # Must match the TS MISSION_TYPE_ALLOWED_TARGETS keys (Rule #14).
        assert set(missions._MISSION_TYPE_ALLOWED_TARGETS) == {
            "ballistic", "glide", "cruise", "intercept", "data-collection",
        }

    def test_data_collection_is_none_only(self) -> None:
        assert missions._MISSION_TYPE_ALLOWED_TARGETS["data-collection"] == frozenset({"none"})

    def test_intercept_admits_moving_and_stationary(self) -> None:
        # Consistent with the canonical coupling (intercept → moving/stationary).
        assert missions._MISSION_TYPE_ALLOWED_TARGETS["intercept"] == frozenset(
            {"moving", "stationary"})

    def test_only_data_collection_admits_none(self) -> None:
        for regime, allowed in missions._MISSION_TYPE_ALLOWED_TARGETS.items():
            assert ("none" in allowed) == (regime == "data-collection")


# =============================================================================
# Sign gate REJECTS inconsistent combos (Rule #13 fail-loud)
# =============================================================================
class TestSignRejectsInconsistent:
    @pytest.mark.parametrize(
        "regime,target",
        [
            ("data-collection", "stationary"),  # science sortie with a target
            ("data-collection", "moving"),
            ("intercept", "area"),              # can't home on an area
            ("intercept", "none"),              # intercept needs a target
            ("ballistic", "moving"),            # no terminal homing
            ("ballistic", "none"),
            ("glide", "moving"),
            ("cruise", "none"),
        ],
    )
    def test_rejected_with_clear_reason(
        self, client: TestClient, regime: str, target: str
    ) -> None:
        r = _sign(client, regime, target)
        # The sign gate returns 400 "mission draft is incomplete" with the
        # offending gap (Rule #13 — clear reason naming the field + allowed set).
        assert r.status_code == 400, r.text
        blob = str(r.json()).lower()
        assert "targettype" in blob or "target type" in blob
        assert regime in blob


# =============================================================================
# Sign gate ACCEPTS consistent combos
# =============================================================================
class TestSignAcceptsConsistent:
    @pytest.mark.parametrize(
        "regime,target",
        [
            ("data-collection", "none"),
            ("intercept", "moving"),
            ("intercept", "stationary"),   # PN on a fixed point — valid
            ("ballistic", "stationary"),
            ("ballistic", "area"),
            ("glide", "stationary"),
            ("cruise", "moving"),          # anti-ship
            ("cruise", "area"),
        ],
    )
    def test_accepted(self, client: TestClient, regime: str, target: str) -> None:
        r = _sign(client, regime, target)
        assert r.status_code == 200, r.text
        assert r.json()["signedAt"] is not None


# =============================================================================
# The 3-item gate still fires first (no regression)
# =============================================================================
class TestThreeItemGateStillApplies:
    def test_missing_target_type_still_blocks(self, client: TestClient) -> None:
        h = _h(client)
        rid = client.post(
            "/api/design/simulation-scenarios",
            json={"missionType": "ballistic", "launchSite": dict(_LAUNCH_SITE)},
            headers=h,
        ).json()["id"]
        r = client.post(f"/api/design/simulation-scenarios/{rid}/sign", json={}, headers=h)
        assert r.status_code == 400, r.text
        assert "targetType" in str(r.json())
