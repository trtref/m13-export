"""Tests for ``missions.py`` — Phase 10.5 J-10.5.2.

Mirrors :file:`test_vehicles.py` step-for-step with the mission-specific
completeness gate (missionType, launchSite, targetType, plus a mission-owned
payload when a concrete launcher is selected) and the discriminated-union
``target`` validation.

@req SR-PERSIST-001 @req SR-PERSIST-002
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_MISSIONS = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_MISSIONS)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset() -> None:
    # See :func:`test_vehicles._reset` for rationale — other test modules
    # overwrite ``JIHAD_USERS`` at import time, so we force-reset here.
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_MISSIONS
    audit._reset_for_tests()
    vehicles._reset_for_tests()  # J-R7.RULE75.MISSIONS — Rule #75 vehicle store
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency).
# Every authoring page slug; included in the canonical signable draft
# so legacy tests that POST /sign on `_COMPLETE_DRAFT` do not need to
# negotiate the partial-sign gate explicitly (they're simulating the
# happy path where the operator walked through every page).
_ALL_VISITED_PAGES = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)


# Complete enough to pass the 3-item sign-off gate AND the Rule #82
# completion-ratio gate (visited=all 9 pages, so ratio=1.0 + no ack
# needed).
_COMPLETE_DRAFT = {
    "missionType": "ballistic",
    "launchSite": {
        "country": "US",
        "siteName": "Test Range",
        "latDeg": 32.0,
        "lonDeg": -106.0,
        "altM": 1200.0,
    },
    "launchMode": {
        "mode": "ground",
        "launcherType": "free_body",
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary",
        "latDeg": 32.5,
        "lonDeg": -106.2,
        "altM": 1000.0,
        "facility": "AimPoint-A",
        "radiusM": 100.0,
        "cepM": 5.0,
        "totS": None,
    },
    "success": {},
    "visitedPages": _ALL_VISITED_PAGES,
}


def test_signability_rejects_launcher_without_mission_owned_config(
    client: TestClient,
) -> None:
    """Page 2.3 cannot look complete while trajectory generation will fail."""
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "launchMode": {
            "mode": "ground",
            "launcherType": "rail",
            "launcherConfig": None,
        },
    }
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json=draft,
        headers=_h(tok),
    ).json()["id"]

    response = client.get(
        f"/api/design/simulation-scenarios/{rec_id}/validate-signability",
        headers=_h(tok),
    )

    assert response.status_code == 200, response.text
    gap = next(
        item
        for item in response.json()["issues"]
        if item["field"] == "launchMode.launcherConfig"
    )
    assert "mission-owned launcher_config" in gap["message"]


def test_signability_accepts_complete_mission_owned_rail_config(
    client: TestClient,
) -> None:
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "launchMode": {
            "mode": "ground",
            "launcherType": "rail",
            "launcherConfig": {
                "rail_length_m": 5.0,
                "rail_effective_length_m": 4.5,
            },
        },
    }
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json=draft,
        headers=_h(tok),
    ).json()["id"]

    response = client.get(
        f"/api/design/simulation-scenarios/{rec_id}/validate-signability",
        headers=_h(tok),
    )

    assert response.status_code == 200, response.text
    assert all(
        item["field"] != "launchMode.launcherConfig"
        for item in response.json()["issues"]
    )


# ---------------------------------------------------------------------------
# 1. Create + GET round-trip
# ---------------------------------------------------------------------------


def test_create_then_get_round_trips_camelcase(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/design/simulation-scenarios",
        json={"missionType": "ballistic"},
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"]
    assert body["ownerActor"] == "alice"
    assert body["draft"]["missionType"] == "ballistic"
    assert body["draft"]["createdAt"]
    assert body["draft"]["lastEditedAt"]
    assert body["version"] == 1
    assert body["signedAt"] is None

    r2 = client.get(f"/api/design/simulation-scenarios/{body['id']}")
    assert r2.status_code == 200
    assert r2.json()["draft"]["missionType"] == "ballistic"


def test_get_unknown_returns_404(client: TestClient) -> None:
    r = client.get("/api/design/simulation-scenarios/no-such-id")
    assert r.status_code == 404


def test_create_requires_authentication(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios", json={})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# 2. PATCH semantics
# ---------------------------------------------------------------------------


def test_patch_merges_and_bumps_version(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={}, headers=_h(tok)
    ).json()["id"]

    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"missionType": "intercept", "targetType": "moving"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 2
    assert body["draft"]["missionType"] == "intercept"
    assert body["draft"]["targetType"] == "moving"


def test_patch_rejects_target_type_mismatch(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "stationary"}, headers=_h(tok)
    ).json()["id"]
    # Target says 'moving' but targetType stays 'stationary' → cross-validator fails.
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "target": {
                "type": "moving",
                "vehicle": "aircraft",
                "initialLatDeg": 0.0,
                "initialLonDeg": 0.0,
                "initialAltM": 0.0,
                "speedMps": 200.0,
                "headingDeg": 90.0,
                "maneuverabilityG": 3.0,
            }
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "targetType" in str(r.json()["detail"])


def test_patch_accepts_moving_target_with_commanded_maneuver(
    client: TestClient,
) -> None:
    """Zarchan Ch.5 — the commanded target maneuver (maneuver_g / maneuver_dir)
    must survive the persist-wire.

    ``_AliasModel`` is ``extra="forbid"``, so any field the TS draft sends that
    the Pydantic ``MovingTargetSpec`` does not know 422s every
    ``PATCH /api/design/simulation-scenarios/{id}/draft`` (the R7.58 lesson / Rule #14 / Rule #31
    L3b). This locks the parity that makes the homing-loop disturbance
    authorable from the mission path (Rule #16).
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "moving"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "moving",
            "target": {
                "type": "moving",
                "vehicle": "aircraft",
                # snake_case — exactly what the TS draft sends (populate_by_name).
                "initial_lat_deg": 33.0,
                "initial_lon_deg": 35.0,
                "initial_alt_m": 5000.0,
                "speed_mps": 250.0,
                "heading_deg": 90.0,
                "maneuverability_g": 9.0,
                "maneuver_g": 3.0,
                "maneuver_dir": "right",
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    target = r.json()["draft"]["target"]
    # Tolerate snake (echoed dict) or camelCase (by_alias serialisation).
    man_g = target.get("maneuver_g", target.get("maneuverG"))
    man_dir = target.get("maneuver_dir", target.get("maneuverDir"))
    assert man_g == 3.0
    assert man_dir == "right"


def test_patch_rejects_out_of_envelope_maneuver(client: TestClient) -> None:
    """maneuver_g is bounded [0, 20] g (Rule #32 envelope: target-maneuver-g)."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "moving"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "moving",
            "target": {
                "type": "moving",
                "vehicle": "aircraft",
                "initial_lat_deg": 0.0,
                "initial_lon_deg": 0.0,
                "initial_alt_m": 0.0,
                "speed_mps": 200.0,
                "heading_deg": 90.0,
                "maneuverability_g": 3.0,
                "maneuver_g": 99.0,  # > 20 g envelope cap
                "maneuver_dir": "right",
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_accepts_area_circle_target(client: TestClient) -> None:
    """J-R7.80 — an area circle's authored geometry [lat, lon, radius] must
    survive the persist-wire (the Page 2.5 circle inputs write it). ``extra=
    "forbid"`` + the circle envelope validator must accept an in-bounds circle.
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "area"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "area",
            "target": {
                "type": "area",
                "shape": "circle",
                "geometry": [33.01, 35.0, 500.0],  # [lat, lon, radius_m]
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    target = r.json()["draft"]["target"]
    assert target["shape"] == "circle"
    assert target["geometry"] == [33.01, 35.0, 500.0]


def test_patch_rejects_area_circle_out_of_envelope(client: TestClient) -> None:
    """The circle centre/radius share the stationary-target envelope (Rule #32):
    lat ±90, lon ±180, radius [0, 100_000] m. An out-of-range centre must 422
    so the persist + run wires agree (no silent serverState='error')."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "area"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "area",
            "target": {
                "type": "area",
                "shape": "circle",
                "geometry": [999.0, 35.0, 500.0],  # lat 999 out of [-90, 90]
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_rejects_area_circle_missing_radius(client: TestClient) -> None:
    """A circle needs the full [lat, lon, radius] triple — a short geometry 422s
    rather than silently dropping to a 2-element [lat, lon] the run can't gate."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "area"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "area",
            "target": {
                "type": "area",
                "shape": "circle",
                "geometry": [33.01, 35.0],  # missing radius
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_accepts_none_data_collection_target(client: TestClient) -> None:
    """A ``none`` (data-collection / envelope-test) target must survive the
    persist-wire like the other three kinds. ``NoneTargetSpec`` is the simplest
    discriminant (test_kind + measurement_goals) but it was the lone target type
    without a wire-level L3b test (Rule #31 persist-wire / Rule #14 parity). The
    TS draft sends snake_case (``test_kind`` / ``measurement_goals``) which the
    ``CamelAliasModel`` ``populate_by_name`` accepts; ``extra="forbid"`` would
    422 any unknown field, so this locks the contract end-to-end.
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "none"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "none",
            "target": {
                "type": "none",
                "test_kind": "full-envelope",
                "measurement_goals": ["max-Q", "max-G", "apogee"],
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    target = r.json()["draft"]["target"]
    # Tolerate snake (echoed dict) or camelCase (by_alias serialisation).
    test_kind = target.get("test_kind", target.get("testKind"))
    goals = target.get("measurement_goals", target.get("measurementGoals"))
    assert test_kind == "full-envelope"
    assert goals == ["max-Q", "max-G", "apogee"]


def test_patch_rejects_none_target_unknown_test_kind(client: TestClient) -> None:
    """``test_kind`` is a closed enum (boost / full-envelope / endurance); an
    out-of-enum value 422s so the persist + run wires agree (Rule #14)."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"targetType": "none"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "targetType": "none",
            "target": {"type": "none", "test_kind": "warp-drive"},
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_rejects_unknown_target_type(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"target": {"type": "alien-ufo"}},
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_rejects_empty_body(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(f"/api/design/simulation-scenarios/{rec_id}/draft", json={}, headers=_h(tok))
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# 2.c — launch-window ordering (J-R7.21.21-F1)
#
# The launch window (window_start / window_end) is operations-layer metadata
# (Rule #4 layer 8) — carried in mission.yaml + shown in the Stage 2.10 review
# but with NO physics consumer (UI_RUNTIME_REACH::mission-launch-window). An
# end-before-start interval is logically impossible, so LaunchSetupSpec's
# `_window_order` validator fails it loud (Rule #13) at the persistence
# boundary. The SEND mirrors the TS LaunchSetupSpec exactly — now FULL
# snake_case (J-R7.21.21-F5 Rule #14 normalisation: window_start/window_end are
# no longer camelCase). The RESPONSE is by_alias camelCase (the _AliasModel
# emits windowStart on serialisation), so the send-snake/read-camel asymmetry
# below is the real wire contract (the wizard never rehydrates the response).
# ---------------------------------------------------------------------------


def _patch_launch_setup(client: TestClient, tok: str, rec_id: str, setup: dict):
    return client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"launchSetup": setup},
        headers=_h(tok),
    )


def test_patch_rejects_launch_window_end_before_start(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post("/api/design/simulation-scenarios", json={}, headers=_h(tok)).json()["id"]
    r = _patch_launch_setup(
        client,
        tok,
        rec_id,
        {
            "elevation_deg": 10.0,
            "azimuth_deg": 90.0,
            "window_start": "2026-05-30T18:00",
            "window_end": "2026-05-30T17:00",  # close BEFORE open
        },
    )
    assert r.status_code == 422, r.text
    assert "window" in str(r.json()["detail"]).lower()


def test_patch_accepts_valid_launch_window(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post("/api/design/simulation-scenarios", json={}, headers=_h(tok)).json()["id"]
    r = _patch_launch_setup(
        client,
        tok,
        rec_id,
        {
            "elevation_deg": 10.0,
            "azimuth_deg": 90.0,
            "window_start": "2026-05-30T17:00",
            "window_end": "2026-05-30T18:00",
        },
    )
    assert r.status_code == 200, r.text
    # Response is by_alias camelCase (the _AliasModel serialises window_start →
    # windowStart) even though the SEND was snake — the documented wire contract.
    setup = r.json()["draft"]["launchSetup"]
    assert setup["windowStart"] == "2026-05-30T17:00"
    assert setup["windowEnd"] == "2026-05-30T18:00"


def test_patch_accepts_open_ended_and_unset_launch_window(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post("/api/design/simulation-scenarios", json={}, headers=_h(tok)).json()["id"]
    # Only the open bound — a one-sided window is valid.
    r1 = _patch_launch_setup(
        client,
        tok,
        rec_id,
        {
            "elevation_deg": 10.0,
            "azimuth_deg": 90.0,
            "window_start": "2026-05-30T17:00",
            "window_end": None,
        },
    )
    assert r1.status_code == 200, r1.text
    # Neither bound — immediate-launch metadata, also valid.
    r2 = _patch_launch_setup(
        client,
        tok,
        rec_id,
        {
            "elevation_deg": 10.0,
            "azimuth_deg": 90.0,
            "window_start": None,
            "window_end": None,
        },
    )
    assert r2.status_code == 200, r2.text


# ---------------------------------------------------------------------------
# 2.b — launchMode (J-R7.8.2 BUG-02 fix)
#
# The Stage 2.2.b sub-page sends the camelCase ``launchMode`` field via
# both POST (initial create) and PATCH (subsequent edits). Pre-fix the
# server returned 422 with ``extra_forbidden`` because ``SimulationScenarioDraft``
# had no matching field; the wizard silently fell back to localStorage.
# These tests pin the round-trip so the regression cannot reappear.
# ---------------------------------------------------------------------------


_AIR_LAUNCH_PAYLOAD = {
    "mode": "air",
    "carrierAltitudeM": 9000.0,
    "carrierSpeedMps": 240.0,
    "carrierHeadingDeg": 90.0,
    "carrierPitchDeg": 0.0,
    "carrierBankDeg": 0.0,
    "releasePitchOffsetDeg": 5.0,
    "releaseHeadingOffsetDeg": 0.0,
    "releaseSeparationMps": 2.0,
    "dropDelayS": 0.0,
}


def test_create_accepts_launch_mode_camelcase(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    payload = dict(_AIR_LAUNCH_PAYLOAD)
    body = {"missionType": "ballistic", "launchMode": payload}
    r = client.post("/api/design/simulation-scenarios", json=body, headers=_h(tok))
    assert r.status_code == 201, r.text
    rec = r.json()
    lm = rec["draft"]["launchMode"]
    assert lm is not None
    assert lm["mode"] == "air"
    assert lm["carrierAltitudeM"] == 9000.0
    assert lm["carrierSpeedMps"] == 240.0
    assert lm["releasePitchOffsetDeg"] == 5.0


def test_patch_round_trips_launch_mode(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"missionType": "ballistic"}, headers=_h(tok)
    ).json()["id"]
    # First PATCH: ground default (every numeric field stays at zero).
    r1 = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"launchMode": {"mode": "ground"}},
        headers=_h(tok),
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["draft"]["launchMode"]["mode"] == "ground"
    # Second PATCH: switch to ship-launch with non-default fields.
    r2 = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "launchMode": {
                "mode": "ship",
                "deckAltitudeM": 25.0,
                "vesselHeadingDeg": 180.0,
                "vesselSpeedMps": 12.0,
                "launcherElevationDeg": 88.0,
            }
        },
        headers=_h(tok),
    )
    assert r2.status_code == 200, r2.text
    lm = r2.json()["draft"]["launchMode"]
    assert lm["mode"] == "ship"
    assert lm["deckAltitudeM"] == 25.0
    assert lm["vesselSpeedMps"] == 12.0
    assert lm["launcherElevationDeg"] == 88.0


# ---------------------------------------------------------------------------
# 2.c — launchMode.launcher_type / launcher_config (J-R7.21.14 follow-up)
#
# Page 2.3's LauncherTypePicker writes `launcher_type` (+ optional
# `launcher_config`) into `mission.draft.launchMode`. The v2.1 launcher
# fields were added to the TS `LaunchModeSpec` and `schemas.LaunchModeSpec`
# (the run wire) but NOT to `SimulationScenarioLaunchModeSpec` (the persistence wire),
# so `extra="forbid"` 422'd every PATCH after the operator picked a platform
# — silently dropping the wizard to localStorage-only. Same bug class as
# §2.b (J-R7.8.2), one field-set later. Rule #14 / F10 wire-level guard.
# ---------------------------------------------------------------------------


def test_patch_round_trips_launcher_type_snake_case(client: TestClient) -> None:
    """Faithful repro: the wizard emits snake_case keys (the TS field names).

    Pre-fix this PATCH 422'd because the persistence model rejected
    `launcher_type` / `launcher_config` entirely; post-fix (J-R7.21.14)
    it round-trips and the response surfaces the camelCase aliases
    (`launcherType`, `launcherConfig`).

    J-G3.RULE79.LAUNCHER tightening (2026-06-05): the original payload
    used `{tube_length_m: 7.0, cells: 8}` under `launcher_type=canister_vls`
    — those keys belong to the Tube + Canister-VLS archetypes mixed
    together (`cells` doesn't even exist in either C++ parse_config).
    Rule #79 now rejects that drift loud at the persistence boundary,
    which is exactly the G3 founding fix. Updated to use a
    canister-VLS-canonical payload (mirrors Mk 41 strike spec) so
    the test still proves the original contract (PATCH round-trips
    the launcher fields) while satisfying the typed-companion gate.
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"missionType": "ballistic"}, headers=_h(tok)
    ).json()["id"]
    canister_vls_config = {
        "launch_mode": "hot",
        "canister_length_m": 7.93,
        "canister_inner_diameter_m": 0.635,
    }
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "launchMode": {
                "mode": "ship",
                "launcher_type": "canister_vls",
                "launcher_config": canister_vls_config,
            }
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    lm = r.json()["draft"]["launchMode"]
    assert lm["mode"] == "ship"
    assert lm["launcherType"] == "canister_vls"
    assert lm["launcherConfig"] == canister_vls_config


def test_patch_launcher_transition_omitting_config_clears_old_variant(
    client: TestClient,
) -> None:
    """Live Page 2.3 regression: Tube → free_body cannot retain Tube keys.

    The frontend sends a full, already-reconciled ``launchMode`` where
    ``launcherConfig`` is absent. Before the Rule #115 persistence-boundary
    fix, Rule #71's generic deep merge interpreted that omission as "preserve
    the stored config", rebuilt ``free_body + tube_length_m``, and returned
    the exact ``extra_forbidden`` 422 shown in the operator UI.
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "ballistic",
            "launchMode": {
                "mode": "ground",
                "launcherType": "tube",
                "launcherConfig": {"tube_length_m": 0.3},
            },
        },
        headers=_h(tok),
    ).json()["id"]

    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "launchMode": {
                "mode": "ground",
                "launcher_type": "free_body",
            }
        },
        headers=_h(tok),
    )

    assert r.status_code == 200, r.text
    launch_mode = r.json()["draft"]["launchMode"]
    assert launch_mode["launcherType"] == "free_body"
    assert launch_mode["launcherConfig"] is None


def test_patch_launcher_transition_replaces_config_atomically(
    client: TestClient,
) -> None:
    """A→B with a new payload replaces rather than hybridises the dict."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "ballistic",
            "launchMode": {
                "mode": "ground",
                "launcherType": "tube",
                "launcherConfig": {
                    "tube_length_m": 7.0,
                    "tube_inner_diameter_m": 0.5,
                },
            },
        },
        headers=_h(tok),
    ).json()["id"]

    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "launchMode": {
                "launcherType": "rail",
                "launcherConfig": {"rail_length_m": 5.0},
            }
        },
        headers=_h(tok),
    )

    assert r.status_code == 200, r.text
    assert r.json()["draft"]["launchMode"]["launcherConfig"] == {
        "rail_length_m": 5.0,
    }


def test_patch_same_launcher_variant_still_deep_merges_config(
    client: TestClient,
) -> None:
    """Rule #115's atomic transition must not break Rule #71 same-A merge."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "ballistic",
            "launchMode": {
                "mode": "ground",
                "launcherType": "tube",
                "launcherConfig": {
                    "tube_length_m": 7.0,
                    "tube_inner_diameter_m": 0.5,
                },
            },
        },
        headers=_h(tok),
    ).json()["id"]

    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={
            "launchMode": {
                "launcherType": "tube",
                "launcherConfig": {"tube_friction_coefficient": 0.2},
            }
        },
        headers=_h(tok),
    )

    assert r.status_code == 200, r.text
    assert r.json()["draft"]["launchMode"]["launcherConfig"] == {
        "tube_length_m": 7.0,
        "tube_inner_diameter_m": 0.5,
        "tube_friction_coefficient": 0.2,
    }


def test_create_accepts_launcher_type_camelcase(client: TestClient) -> None:
    """camelCase alias path (matches §2.b convention) also accepted."""
    tok = _login(client, "alice", "passa")
    body = {
        "missionType": "ballistic",
        "launchMode": {"mode": "ground", "launcherType": "tel"},
    }
    r = client.post("/api/design/simulation-scenarios", json=body, headers=_h(tok))
    assert r.status_code == 201, r.text
    lm = r.json()["draft"]["launchMode"]
    assert lm["launcherType"] == "tel"
    assert lm["launcherConfig"] is None


def test_patch_rejects_unknown_launcher_type(client: TestClient) -> None:
    """The 10-archetype Literal is still enforced — garbage is rejected,
    so the fix widened the contract by exactly the canonical enum, no more.
    """
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json={"missionType": "ballistic"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"launchMode": {"mode": "ground", "launcher_type": "warp_drive"}},
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text


def test_create_rejects_truly_unknown_field(client: TestClient) -> None:
    """Sanity — extra=forbid is still active for genuine garbage."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/design/simulation-scenarios",
        json={"missionType": "ballistic", "totallyMadeUp": 42},
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text


def test_create_rejects_invalid_launch_mode_value(client: TestClient) -> None:
    """Numeric ranges still enforced inside launchMode."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "ballistic",
            "launchMode": {
                "mode": "air",
                "carrierAltitudeM": 999_999.0,  # > 50,000 limit
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# 3. Sign-off
# ---------------------------------------------------------------------------


def test_sign_rejects_incomplete_draft(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios",
        json={"missionType": "ballistic"},  # launchSite + targetType missing
        headers=_h(tok),
    ).json()["id"]
    r = client.post(
        f"/api/design/simulation-scenarios/{rec_id}/sign",
        json={"summary": "trying"},
        headers=_h(tok),
    )
    assert r.status_code == 400, r.text
    gaps = r.json()["detail"]["gaps"]
    fields = {g["field"] for g in gaps}
    assert {"launchSite", "targetType"}.issubset(fields)


@pytest.mark.parametrize(
    ("field", "value", "expected_field"),
    [
        ("radiusM", 0.0, "target.radius_m"),
        ("cepM", 0.0, "target.cep_m"),
    ],
)
def test_sign_rejects_non_positive_stationary_target_dimensions(
    client: TestClient,
    field: str,
    value: float,
    expected_field: str,
) -> None:
    """A persistable mid-edit target can never become signed evidence."""
    tok = _login(client, "alice", "passa")
    target = {**_COMPLETE_DRAFT["target"], field: value}
    draft = {**_COMPLETE_DRAFT, "target": target}
    created = client.post(
        "/api/design/simulation-scenarios",
        json=draft,
        headers=_h(tok),
    )
    assert created.status_code == 201, created.text
    rec_id = created.json()["id"]

    response = client.post(
        f"/api/design/simulation-scenarios/{rec_id}/sign",
        json={"summary": "must fail before any signature mutation"},
        headers=_h(tok),
    )

    assert response.status_code == 400, response.text
    gaps = response.json()["detail"]["gaps"]
    assert any(gap["field"] == expected_field for gap in gaps)
    stored = client.get(f"/api/design/simulation-scenarios/{rec_id}", headers=_h(tok))
    assert stored.status_code == 200
    stored_body = stored.json()
    assert stored_body["signedAt"] is None
    assert stored_body["signedBy"] is None
    assert stored_body["signedHash"] is None


def test_signability_preview_rejects_zero_stationary_radius(
    client: TestClient,
) -> None:
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "target": {**_COMPLETE_DRAFT["target"], "radiusM": 0.0},
    }
    created = client.post(
        "/api/design/simulation-scenarios",
        json=draft,
        headers=_h(tok),
    )
    assert created.status_code == 201, created.text

    response = client.get(
        f"/api/design/simulation-scenarios/{created.json()['id']}/validate-signability",
        headers=_h(tok),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid"] is False
    assert any(
        issue["field"] == "target.radius_m"
        and "greater than 0" in issue["message"]
        for issue in body["issues"]
    )


# J-R7.RULE75.MISSIONS — vehicle creation helper for sign-time tests.
_VEHICLE_DRAFT = {
    "name": "TestRocket",
    "family": "single_stage_tactical",
    "source": "new",
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5, "diameterM": 0.13,
        "finenessRatio": 11.5, "wallThicknessMm": 2.0,
    },
    "stages": [{
        "index": 1, "name": "Booster", "finConfig": "X",
        "finCount": 4,
        "propulsion": {
            "name": "Booster", "kind": "solid",
            "dry_mass_kg": 50.0, "propellant_mass_kg": 25.0,
            "solid": {
                "nominal_thrust_N": 6000.0,
                "isp_s": 245.0,
                "burn_time_s": 10.0,
            },
        },
    }],
    "massProperties": {
        "wet": {
            "mass_kg": 75.0, "cg_x_m": 0.75,
            "inertia_kgm2": [1.0, 10.0, 10.0],
        },
        "dry": {
            "mass_kg": 50.0, "cg_x_m": 0.70,
            "inertia_kgm2": [0.8, 8.0, 8.0],
        },
    },
    "aerodynamics": {"preset": "tactical-tail"},
    "thermal": {},
}


def _signed_vehicle(client: TestClient, tok: str) -> str:
    """Create + sign a Rule #75-valid vehicle. Returns its id."""
    r = client.post("/api/vehicles", json=_VEHICLE_DRAFT, headers=_h(tok))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    s = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "fixture", "acknowledgePartial": True},
        headers=_h(tok),
    )
    assert s.status_code == 200, s.text
    return vid


def _draft_with_vehicle(client: TestClient, tok: str) -> dict:
    """`_COMPLETE_DRAFT` augmented with a signed vehicle pin."""
    return {**_COMPLETE_DRAFT, "vehicleId": _signed_vehicle(client, tok)}


def test_sign_succeeds_without_optional_reference_and_writes_audit(
    client: TestClient,
) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json=_draft_with_vehicle(client, tok), headers=_h(tok)
    ).json()["id"]

    r = client.post(
        f"/api/design/simulation-scenarios/{rec_id}/sign",
        json={"summary": "ready to verify"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedAt"]
    assert body["signedBy"] == "alice"
    assert len(body["signedHash"]) == 64

    a = client.get("/api/audit?stageId=mission", headers=_h(tok))
    assert a.status_code == 200
    rows = a.json()
    assert any(
        row["action"] == "approve" and row["artifactHash"] == body["signedHash"]
        for row in rows
    )


def test_sign_locks_subsequent_patches(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/design/simulation-scenarios", json=_draft_with_vehicle(client, tok), headers=_h(tok)
    ).json()["id"]
    client.post(f"/api/design/simulation-scenarios/{rec_id}/sign", json={}, headers=_h(tok))

    r = client.patch(
        f"/api/design/simulation-scenarios/{rec_id}/draft",
        json={"missionType": "glide"},
        headers=_h(tok),
    )
    assert r.status_code == 409


def test_signed_hash_is_deterministic_for_identical_drafts(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    # Both missions point at the SAME signed vehicle so vehicle_pin is
    # bit-identical (the only way two manifest hashes can match).
    vid = _signed_vehicle(client, tok)
    draft = {**_COMPLETE_DRAFT, "vehicleId": vid}
    id1 = client.post(
        "/api/design/simulation-scenarios", json=draft, headers=_h(tok)
    ).json()["id"]
    id2 = client.post(
        "/api/design/simulation-scenarios", json=draft, headers=_h(tok)
    ).json()["id"]
    h1 = client.post(f"/api/design/simulation-scenarios/{id1}/sign", json={}, headers=_h(tok)).json()["signedHash"]
    h2 = client.post(f"/api/design/simulation-scenarios/{id2}/sign", json={}, headers=_h(tok)).json()["signedHash"]
    assert h1 == h2


# ---------------------------------------------------------------------------
# 4. Listing + filters
# ---------------------------------------------------------------------------


def test_list_filters_by_mission_type_and_signed_state(client: TestClient) -> None:
    tok_a = _login(client, "alice", "passa")
    tok_b = _login(client, "bob", "passb")

    rid_a = client.post(
        "/api/design/simulation-scenarios", json=_draft_with_vehicle(client, tok_a), headers=_h(tok_a)
    ).json()["id"]
    client.post(f"/api/design/simulation-scenarios/{rid_a}/sign", json={}, headers=_h(tok_a))

    glide = {**_COMPLETE_DRAFT, "missionType": "glide"}
    client.post("/api/design/simulation-scenarios", json=glide, headers=_h(tok_b))

    assert len(client.get("/api/design/simulation-scenarios").json()) == 2

    ballistic_only = client.get("/api/design/simulation-scenarios?missionType=ballistic").json()
    assert len(ballistic_only) == 1
    assert ballistic_only[0]["draft"]["missionType"] == "ballistic"

    signed = client.get("/api/design/simulation-scenarios?signed=true").json()
    unsigned = client.get("/api/design/simulation-scenarios?signed=false").json()
    assert len(signed) == 1 and signed[0]["signedAt"] is not None
    assert len(unsigned) == 1 and unsigned[0]["signedAt"] is None

    by_bob = client.get("/api/design/simulation-scenarios?owner=bob").json()
    assert len(by_bob) == 1
    assert by_bob[0]["ownerActor"] == "bob"
