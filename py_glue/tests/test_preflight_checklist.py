"""Pre-Launch checklist tests — Phase 17 J-17.1.  # @req SR-OPS-PRE-001

Covers:

  1. **Schema integrity** — 22 items, 4 categories, unique ids,
     valid criticality values; the assertion guards in
     :mod:`m13_py.server.preflight_checklist` already block module
     load, but we exercise the public helpers here so refactors get
     caught the moment they change behaviour.
  2. **GET /api/gcs/checklist/items** — auth-gated, returns the
     canonical schema, items are listed in the expected
     vehicle→mission→avionics→range order.
  3. **POST /api/gcs/flights/{id}/checklist** — accepts canonical ids,
     rejects ad-hoc ids with 422, the response carries both the new
     ``allRequiredGreen`` flag and the legacy ``allGreen`` field for
     backwards compatibility with the existing UI.
  4. **Auto-promote** — the flight only flips ``created → ready`` once
     **every** required item is green. The legacy
     "any-subset-all-green" path is gone, since it let an operator
     promote a flight by ticking off a single check.
  5. **Role gate** — the engineer + flight_director roles can update;
     a viewer-only token gets 403.
  6. **Audit row** — every successful update writes a black-box
     ``checklist_update`` event including the schema version.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# Pin a signing key at module load so audit-chain writes don't trip on
# a missing one. Module-level is fine for read-only env that other
# tests *also* expect — the JIHAD_USERS env, which conflicts across
# files, is set per-test inside the ``client`` fixture below.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, flight_state, preflight_checklist  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

# Three principals: a flight director with the full role set, an
# engineer for the privilege test, and a viewer-only for the 403 case.
# Local to this file — set on each test via ``monkeypatch.setenv`` so
# we don't clobber ``test_approvals.py``'s users when both files run.
_USERS_ENV = (
    "fd:pwd:flight_director|engineer|viewer,"
    "eng:pwd:engineer|viewer,"
    "view:pwd:viewer"
)


# ---------------------------------------------------------------------------
# Helpers + fixtures
# ---------------------------------------------------------------------------


def _login(client: TestClient, user: str, pwd: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    """Fresh TestClient with a clean flight registry each test.

    ``flight_state.REGISTRY`` + the per-flight black-box writer share a
    process-global root (``JIHAD_FLIGHTS_DIR`` env var, falling back to
    ``~/.jihad/flights``). Setting it to ``tmp_path`` here keeps each
    test self-contained and isolates the audit-chain reset below.
    """
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()  # type: ignore[attr-defined]
    flight_state.REGISTRY._writers.clear()  # type: ignore[attr-defined]
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _create_flight(client: TestClient, token: str) -> str:
    r = client.post(
        "/api/gcs/flights",
        json={"rocketId": "Qabthah1", "missionName": "preflight-test"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    return r.json()["flightId"]


# ---------------------------------------------------------------------------
# 1. Schema integrity
# ---------------------------------------------------------------------------


def test_schema_has_22_items_with_unique_ids() -> None:
    items = preflight_checklist.CHECKLIST_ITEMS
    assert len(items) == 22
    ids = [i.id for i in items]
    assert len(set(ids)) == 22, "duplicate ids"
    # All canonical ids end up in the frozen set used by the validator.
    assert preflight_checklist.CHECKLIST_IDS == frozenset(ids)


def test_schema_categories_match_canonical_set() -> None:
    cats = preflight_checklist.categories()
    assert set(cats.keys()) == set(preflight_checklist.VALID_CATEGORIES)
    # Distribution: 5 vehicle, 5 mission, 6 avionics, 6 range.
    assert len(cats["vehicle"]) == 5
    assert len(cats["mission"]) == 5
    assert len(cats["avionics"]) == 6
    assert len(cats["range"]) == 6


def test_required_for_arm_returns_every_go_item() -> None:
    required = preflight_checklist.required_for_arm()
    # All current items are "go" — verify the helper ignores no one.
    assert required == preflight_checklist.CHECKLIST_IDS


def test_is_canonical_item_rejects_unknown_ids() -> None:
    assert preflight_checklist.is_canonical_item("V01")
    assert preflight_checklist.is_canonical_item("R06")
    assert not preflight_checklist.is_canonical_item("ZZZ")
    assert not preflight_checklist.is_canonical_item("")
    assert not preflight_checklist.is_canonical_item("v01")  # case-sensitive


def test_schema_payload_round_trips_via_json() -> None:
    payload = preflight_checklist.schema_payload()
    blob = json.loads(json.dumps(payload))  # JSON-serialisable end-to-end
    assert blob["totalItems"] == 22
    assert blob["version"] == preflight_checklist.CHECKLIST_VERSION
    assert blob["items"][0]["id"] == "V01"  # presentation order pinned


# ---------------------------------------------------------------------------
# 2. GET /api/gcs/checklist/items
# ---------------------------------------------------------------------------


def test_get_checklist_schema_requires_auth(client: TestClient) -> None:
    r = client.get("/api/gcs/checklist/items")
    assert r.status_code == 401


def test_get_checklist_schema_returns_canonical_payload(client: TestClient) -> None:
    tok = _login(client, "eng", "pwd")
    r = client.get("/api/gcs/checklist/items", headers=_h(tok))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["totalItems"] == 22
    assert body["version"] == preflight_checklist.CHECKLIST_VERSION
    # First and last items pin the presentation order.
    assert body["items"][0]["id"] == "V01"
    assert body["items"][-1]["id"] == "R06"


# ---------------------------------------------------------------------------
# 3. POST /api/gcs/flights/{id}/checklist
# ---------------------------------------------------------------------------


def test_post_checklist_accepts_canonical_id(client: TestClient) -> None:
    tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, tok)
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": "V01", "status": "green", "notes": "visual ok"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["itemsTotal"] == 1
    assert body["itemsGreen"] == 1
    assert body["allGreen"] is True              # legacy field
    assert body["allRequiredGreen"] is False     # 1 of 22, not enough
    assert body["requiredTotal"] == 22
    assert body["requiredGreen"] == 1
    assert body["status"] == "created"           # NOT promoted
    assert body["schemaVersion"] == preflight_checklist.CHECKLIST_VERSION


def test_post_checklist_rejects_unknown_id_with_422(client: TestClient) -> None:
    tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, tok)
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": "ZZZ_FAKE", "status": "green"},
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "unknown checklist item" in r.json()["detail"].lower()


def test_post_checklist_404_for_unknown_flight(client: TestClient) -> None:
    tok = _login(client, "fd", "pwd")
    r = client.post(
        "/api/gcs/flights/no-such-flight/checklist",
        json={"item": "V01", "status": "green"},
        headers=_h(tok),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# 4. Auto-promote: ALL required items must be green
# ---------------------------------------------------------------------------


def test_auto_promote_requires_every_required_item_green(
    client: TestClient,
) -> None:
    tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, tok)

    required = sorted(preflight_checklist.required_for_arm())

    # Tick off 21 of 22 — flight must remain `created`.
    # J-CAR Phase 4 (2026-06-27): A03 is auto-promote only; the
    # operator cannot manually flip it. We simulate the server-side
    # auto-promotion (cal_load_result endpoint) for A03 instead of
    # the manual checklist POST.
    last_status = ""
    for item_id in required[:-1]:
        if item_id == "A03":
            # Auto-promote path: POST cal-load-result with status=Ok.
            r = client.post(
                f"/api/gcs/flights/{fid}/cal-load-result",
                json={
                    "boot_timestamp_us": 1_000_000,
                    "status": "Ok",
                    "cal_key_fingerprint": "7c4a92f1",
                    "gyro_applied_bias": [0.001, -0.002, 0.0005],
                    "accel_applied_bias": [0.05, -0.01, 0.1],
                    "mag_applied_hard_iron": [0.0, 0.0, 0.0],
                    "bsp_verifier_name": "monocypher",
                },
                headers=_h(tok),
            )
            assert r.status_code == 200, r.text
            # cal-load-result returns {"ok": True, "frame": ...}, not
            # the flight summary. Fetch the flight to check status.
            flight_r = client.get(f"/api/gcs/flights/{fid}", headers=_h(tok))
            last_status = flight_r.json()["status"]
            continue
        r = client.post(
            f"/api/gcs/flights/{fid}/checklist",
            json={"item": item_id, "status": "green"},
            headers=_h(tok),
        )
        assert r.status_code == 200, r.text
        last_status = r.json()["status"]
    assert last_status == "created", (
        "21/22 must NOT promote — fixes the legacy any-subset-all-green hole"
    )

    # The 22nd flips it to `ready`.
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": required[-1], "status": "green"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["allRequiredGreen"] is True
    assert body["status"] == "ready"


def test_auto_promote_does_not_fire_when_one_item_yellow(
    client: TestClient,
) -> None:
    """Even with all 22 items present, a single non-green keeps the gate
    closed. Guards against an off-by-one in the registry's
    ``all_required_green`` predicate."""
    tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, tok)
    required = sorted(preflight_checklist.required_for_arm())
    for item_id in required[:-1]:
        if item_id == "A03":
            # J-CAR Phase 4 — auto-promote via cal-load-result endpoint.
            client.post(
                f"/api/gcs/flights/{fid}/cal-load-result",
                json={
                    "boot_timestamp_us": 1_000_000,
                    "status": "Ok",
                    "cal_key_fingerprint": "7c4a92f1",
                    "gyro_applied_bias": [0.001, -0.002, 0.0005],
                    "accel_applied_bias": [0.05, -0.01, 0.1],
                    "mag_applied_hard_iron": [0.0, 0.0, 0.0],
                    "bsp_verifier_name": "monocypher",
                },
                headers=_h(tok),
            )
            continue
        client.post(
            f"/api/gcs/flights/{fid}/checklist",
            json={"item": item_id, "status": "green"},
            headers=_h(tok),
        )
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": required[-1], "status": "yellow", "notes": "wind 9 m/s"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "created"
    assert body["allRequiredGreen"] is False


# ---------------------------------------------------------------------------
# 5. Role gate
# ---------------------------------------------------------------------------


def test_viewer_cannot_update_checklist(client: TestClient) -> None:
    fd_tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, fd_tok)
    viewer_tok = _login(client, "view", "pwd")
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": "V01", "status": "green"},
        headers=_h(viewer_tok),
    )
    assert r.status_code == 403


def test_engineer_can_update_checklist(client: TestClient) -> None:
    fd_tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, fd_tok)
    eng_tok = _login(client, "eng", "pwd")
    r = client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": "V01", "status": "green"},
        headers=_h(eng_tok),
    )
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# 6. Audit / black-box trail
# ---------------------------------------------------------------------------


def test_checklist_update_emits_blackbox_event(
    client: TestClient,
    tmp_path: Path,
) -> None:
    """Every update must hit the per-flight events log with the schema
    version stamped — post-flight verifiers replay this to confirm the
    operator was checking against the expected version."""
    tok = _login(client, "fd", "pwd")
    fid = _create_flight(client, tok)
    client.post(
        f"/api/gcs/flights/{fid}/checklist",
        json={"item": "V01", "status": "green", "notes": "ok"},
        headers=_h(tok),
    )
    events_path = Path(flight_state._flights_root()) / fid / "events.jsonl"
    assert events_path.exists()
    lines = [json.loads(line) for line in events_path.read_text().splitlines() if line]
    # ``append_event`` spreads the payload onto the root JSON object —
    # see ``flight_state.BlackBoxWriter.append_event``. The ``type``
    # field selects the row kind; the payload fields sit alongside it.
    checklist_rows = [r for r in lines if r["type"] == "checklist_update"]
    assert checklist_rows, "no checklist_update event written"
    last = checklist_rows[-1]
    assert last["item"] == "V01"
    assert last["status"] == "green"
    assert last["notes"] == "ok"
    assert last["schema_version"] == preflight_checklist.CHECKLIST_VERSION
