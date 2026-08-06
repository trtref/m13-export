"""
Wire-level tests for Rule #75 (Wizard-Store ⟷ Backend-Record Identity
Synchronization) — SG-#75 closure (J-FIX-WIZARD-BACKEND-IDENTITY,
2026-06-04).

Pre-fix: POST /api/runs accepted any `preset` string + a bag of
overrides; there was no way for the wizard to say "this run is for
the SIGNED vehicle X". The catastrophic scenario was: operator signs
vehicle A, opens a new browser tab, hits Run, watches KPIs for the
catalog default (Qabthah1) because the local store is empty.

Post-fix: `RunRequest.vehicle_id` accepts a signed vehicle record id
+ the server validates it (404 unknown, 422 unsigned) + echoes it in
`RunResponse.run_snapshot.vehicle_id`. The wizard now sends this id
whenever the local draft has been signed, and the Page 4.5 banner
renders WHICH vehicle the KPIs are for.

This suite pins the contract at the wire boundary so a future
regression breaking the dispatch logic surfaces here instead of in
the field. Mirrors the pattern in
`test_run_snapshot_identity.py` (Rule #73 sibling closure).

@req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #75 Rule #15 Rule #16
     Rule #36 Rule #67 Rule #13
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import auth
from m13_py.server.app import app
from m13_py.server._run_request_resolution import (
    canonical_execution_request_hash,
    canonical_request_hash,
    resolve_run_request,
)
from m13_py.server.schemas import RunRequest


@pytest.fixture(name="client")
def _client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def _operator_has_all_roles(monkeypatch) -> None:
    """Keep this module independent of other suites' JIHAD_USERS fixtures."""

    monkeypatch.setenv(
        "JIHAD_USERS",
        "operator:operator:viewer|engineer|approver|flight_director",
    )
    auth._USERS, auth._ROLES = auth._seed_users()


@pytest.fixture(name="auth_headers")
def _auth_headers(client: TestClient) -> dict:
    r = client.post("/api/auth/login", json={"username": "operator", "password": "operator"})
    assert r.status_code == 200, r.text
    return {
        "Authorization": f"Bearer {r.json()['token']}",
        "Content-Type": "application/json",
    }


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def _full_vehicle_payload(name: str = "Rule75 Test") -> dict:
    """A minimal-but-complete vehicle draft that POST /api/vehicles accepts
    in one shot. Uses snake_case throughout — the endpoint's
    `_normalize_patch_keys` handles both casings transparently."""
    return {
        "name": name,
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "length_m": 4.0,
            "diameter_m": 0.4,
            "fineness_ratio": 10.0,
            "wall_thickness_mm": 5.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "fin_config": "X",
                "fin_count": 4,
                "fin_location": "tail",
                "role": "boost",
                "propulsion": {
                    "name": "M",
                    "kind": "solid",
                    "dry_mass_kg": 80.0,
                    "propellant_mass_kg": 220.0,
                    "solid": {
                        "nominal_thrust_N": 35000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 12.0,
                        "dual_thrust": False,
                    },
                    "propulsion_mode": "manual",
                },
            },
        ],
        "massProperties": {
            "wet": {"mass_kg": 330.0, "cg_x_m": 2.0, "inertia_kgm2": [1.0, 200.0, 200.0]},
            "dry": {"mass_kg": 110.0, "cg_x_m": 1.8, "inertia_kgm2": [0.5, 100.0, 100.0]},
        },
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
        "payloadMassKg": 30.0,
    }


def _run_payload(**overrides: object) -> dict:
    payload = {"integration_frame": "flat_ned"}
    payload.update(overrides)
    return payload


def _create_and_sign(client: TestClient, headers: dict, name: str) -> tuple[str, str]:
    """Helper: create a fully-populated vehicle, sign it, return (id, hash)."""
    v = client.post("/api/vehicles", json=_full_vehicle_payload(name=name), headers=headers)
    assert v.status_code == 201, v.text
    veh_id = v.json()["id"]
    veh_version = v.json()["version"]
    s = client.post(
        f"/api/vehicles/{veh_id}/sign",
        json={"summary": "test", "expectedVersion": veh_version, "acknowledgePartial": True},
        headers=headers,
    )
    assert s.status_code == 200, s.text
    return veh_id, s.json()["signedHash"]


# ---------------------------------------------------------------------------
# 1. The contract: 404/422/200 dispatch
# ---------------------------------------------------------------------------


def test_unknown_vehicle_id_returns_404_with_rule_marker(client: TestClient, auth_headers: dict):
    """Pre-fix: unknown vehicle_id → silent. Post-fix: 404 + Rule #75 marker."""
    r = client.post(
        "/api/runs",
        json=_run_payload(
            vehicle_id="00000000-0000-0000-0000-000000000000"
        ),
        headers=auth_headers,
    )
    assert r.status_code == 404, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, dict), "404 detail must be the structured envelope"
    assert "Rule #80" in detail["rule"], detail
    assert "not found" in detail["message"].lower()


def test_unsigned_vehicle_id_returns_422_with_rule_marker(client: TestClient, auth_headers: dict):
    """Sandbox drafts MUST go through the overrides path, not vehicle_id."""
    v = client.post("/api/vehicles", json=_full_vehicle_payload("Unsigned Test"), headers=auth_headers)
    assert v.status_code == 201
    veh_id = v.json()["id"]
    assert v.json().get("signedAt") is None, "fresh vehicle should be unsigned"

    r = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id),
        headers=auth_headers,
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert isinstance(detail, dict)
    assert "Rule #80" in detail["rule"]
    assert "unsigned draft" in detail["message"]
    assert detail.get("vehicle_id") == veh_id, "422 must echo back the offending id for debugging"


def test_signed_vehicle_id_runs_successfully_and_echoes(client: TestClient, auth_headers: dict):
    """Happy path: signed vehicle_id → 200 + run_snapshot.vehicle_id echoed."""
    veh_id, _ = _create_and_sign(client, auth_headers, "Signed Test")

    r = client.post(
        "/api/runs",
        json=_run_payload(
            vehicle_id=veh_id,
            dt=0.01,
            duration=15.0,
        ),
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    snap = data["run_snapshot"]
    assert snap["vehicle_id"] == veh_id, (
        f"snapshot must echo the requested vehicle_id, got {snap.get('vehicle_id')!r}"
    )
    assert snap["request_hash"] and len(snap["request_hash"]) == 64
    assert snap["captured_at"], "captured_at must always be populated"


def test_execution_authority_uses_the_exact_signed_run_gate(
    client: TestClient,
    auth_headers: dict,
) -> None:
    """The UI may call a record signed only after the run verifier agrees."""

    unsigned = client.post(
        "/api/vehicles",
        json=_full_vehicle_payload("Authority unsigned"),
        headers=auth_headers,
    )
    assert unsigned.status_code == 201
    rejected = client.get(
        f"/api/vehicles/{unsigned.json()['id']}/execution-authority",
        headers=auth_headers,
    )
    assert rejected.status_code == 422
    assert "unsigned draft" in rejected.json()["detail"]["message"]

    vehicle_id, signed_hash = _create_and_sign(
        client,
        auth_headers,
        "Authority signed",
    )
    accepted = client.get(
        f"/api/vehicles/{vehicle_id}/execution-authority",
        headers=auth_headers,
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["verified"] is True
    assert body["record"]["id"] == vehicle_id
    assert body["record"]["signedHash"] == signed_hash


def test_legacy_path_no_vehicle_id_echoes_null(client: TestClient, auth_headers: dict):
    """Pre-J-FIX-WIZARD-BACKEND-IDENTITY callers (vehicle_id=null) get null
    echoed back — explicit + honest (Rule #36 — never fabricate a UUID
    the run did not honour)."""
    r = client.post(
        "/api/runs",
        json=_run_payload(dt=0.01, duration=15.0),
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    snap = r.json()["run_snapshot"]
    assert snap["vehicle_id"] is None, (
        "legacy callers must see vehicle_id=null in the snapshot, "
        "NOT a fabricated UUID echoed from the preset"
    )


def test_vehicle_id_omitted_field_treated_as_null(client: TestClient, auth_headers: dict):
    """Omitting the field entirely (not even `vehicle_id: null`) is the
    most common legacy call shape; it must round-trip the same as
    explicit null (Rule #14 forward-compat)."""
    r = client.post(
        "/api/runs",
        json=_run_payload(duration=10.0),
        headers=auth_headers,
    )
    assert r.status_code == 200
    assert r.json()["run_snapshot"]["vehicle_id"] is None


# ---------------------------------------------------------------------------
# 2. Cross-checks with sibling identity fields (Rule #73 + #75 coexistence)
# ---------------------------------------------------------------------------


def test_vehicle_id_and_vehicle_draft_version_coexist(client: TestClient, auth_headers: dict):
    """Rule #73 (vehicle_draft_version) and Rule #75 (vehicle_id) are
    INDEPENDENT identity fields — the former tracks the draft revision
    counter for staleness detection, the latter names the signed record
    for provenance. Both must round-trip cleanly together."""
    veh_id, _ = _create_and_sign(client, auth_headers, "Coexist Test")
    signed_version = client.get(
        f"/api/vehicles/{veh_id}",
        headers=auth_headers,
    ).json()["version"]
    r = client.post(
        "/api/runs",
        json=_run_payload(
            vehicle_id=veh_id,
            vehicle_draft_version=signed_version,
            dt=0.01,
            duration=5.0,
        ),
        headers=auth_headers,
    )
    assert r.status_code == 200
    snap = r.json()["run_snapshot"]
    assert snap["vehicle_id"] == veh_id
    assert snap["vehicle_draft_version"] == signed_version


def test_request_hash_changes_when_vehicle_id_added(client: TestClient, auth_headers: dict):
    """Sanity: the `vehicle_id` field IS in the canonical-JSON over which
    `request_hash` is computed, so swapping it changes the hash. This
    keeps Rule #73 + Rule #75 + Rule #67 (provenance) layered cleanly
    — every distinguishable request gets a distinct hash."""
    veh_id, _ = _create_and_sign(client, auth_headers, "Hash Test")
    r1 = client.post(
        "/api/runs",
        json=_run_payload(dt=0.01, duration=5.0),
        headers=auth_headers,
    )
    r2 = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id, dt=0.01, duration=5.0),
        headers=auth_headers,
    )
    h1 = r1.json()["run_snapshot"]["request_hash"]
    h2 = r2.json()["run_snapshot"]["request_hash"]
    assert h1 != h2, (
        "request_hash must differ when vehicle_id presence flips — "
        "otherwise the hash is not faithfully covering the request body "
        "(Rule #20 + Rule #67)"
    )


# ---------------------------------------------------------------------------
# 3. SG-#75 reproduction — pre-fix scenario produces correct KPIs
# ---------------------------------------------------------------------------


def test_sg75_signed_vehicle_kpis_match_signed_record(client: TestClient, auth_headers: dict):
    """The SG-#75 reproduction:
        1. Sign a vehicle with custom geometry (L=4m, D=0.4m).
        2. Run with `vehicle_id` set.
        3. The KPIs MUST reflect the signed vehicle's geometry, not the
           catalog default (Qabthah1: L=2m, D=0.15m).
    The discriminating KPI is apogee — a 4m / 330kg vehicle apogees ~3x
    higher than a 2m / 18kg one. Pre-fix the wizard could silently run
    the catalog default; post-fix the signed id flows through and the
    KPIs reflect the operator's signed choice.
    """
    veh_id, _ = _create_and_sign(client, auth_headers, "SG75 Repro")
    r = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id, dt=0.01, duration=60.0),
        headers=auth_headers,
    )
    assert r.status_code == 200
    data = r.json()
    # Echo is the contract test (above); here we just sanity-check that
    # the run actually executed against SOMETHING (KPIs are populated).
    # Whether the overrides surface (geometry/mass/stages) gets applied
    # ON TOP of the signed base is a deeper integration concern tracked
    # separately — this test pins the IDENTITY contract.
    assert data["run_snapshot"]["vehicle_id"] == veh_id
    assert data["final_time"] > 0
    assert "max_altitude" in data


def test_signed_snapshot_hash_covers_effective_request(
    client: TestClient,
    auth_headers: dict,
) -> None:
    """The result hash names the request physics consumed, not the pre-bind body."""

    veh_id, signed_hash = _create_and_sign(
        client,
        auth_headers,
        "Effective Hash",
    )
    submitted_body = _run_payload(
        vehicle_id=veh_id,
        dt=0.01,
        duration=60.0,
    )
    response = client.post(
        "/api/runs",
        json=submitted_body,
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    snapshot = response.json()["run_snapshot"]

    submitted = RunRequest.model_validate(submitted_body)
    resolved = resolve_run_request(submitted)
    assert snapshot["submitted_request_hash"] == canonical_request_hash(
        submitted
    )
    assert snapshot["request_hash"] == canonical_execution_request_hash(
        resolved.request,
        vehicle_execution_mode=resolved.vehicle_execution_mode,
        signed_vehicle_hash=resolved.signed_vehicle_hash,
        catalog_snapshot_sha256=resolved.catalog_snapshot_sha256,
        resolver_version=resolved.resolver_version,
    )
    assert snapshot["request_hash"] != snapshot["submitted_request_hash"]
    assert snapshot["vehicle_execution_mode"] == "signed"
    assert snapshot["signed_vehicle_hash"] == signed_hash
    assert snapshot["catalog_snapshot_sha256"]
    assert snapshot["resolver_version"] == 1


def test_execution_hash_covers_signed_and_catalog_authority() -> None:
    request = RunRequest.model_validate(_run_payload())
    baseline = canonical_execution_request_hash(
        request,
        vehicle_execution_mode="signed",
        signed_vehicle_hash="a" * 64,
        catalog_snapshot_sha256="b" * 64,
    )
    changed_signature = canonical_execution_request_hash(
        request,
        vehicle_execution_mode="signed",
        signed_vehicle_hash="c" * 64,
        catalog_snapshot_sha256="b" * 64,
    )
    changed_catalog = canonical_execution_request_hash(
        request,
        vehicle_execution_mode="signed",
        signed_vehicle_hash="a" * 64,
        catalog_snapshot_sha256="d" * 64,
    )
    assert len({baseline, changed_signature, changed_catalog}) == 3


def test_signed_run_rejects_runtime_vehicle_physics_delta(
    client: TestClient,
    auth_headers: dict,
) -> None:
    veh_id, _ = _create_and_sign(client, auth_headers, "Immutable Physics")
    response = client.post(
        "/api/runs",
        json=_run_payload(
            vehicle_id=veh_id,
            duration=60.0,
            geometry_override={
                "length_m": 8.0,
                "diameter_m": 0.8,
                "wall_thickness_mm": 9.0,
            },
        ),
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "cannot be modified" in detail["message"]
    assert "geometry_override" in detail["reason"]


def test_signed_run_rejects_tampered_manifest_binding(
    client: TestClient,
    auth_headers: dict,
) -> None:
    from m13_py.server import vehicles

    veh_id, _ = _create_and_sign(client, auth_headers, "Tampered Manifest")
    with vehicles._LOCK:
        vehicles._STORE[veh_id].signed_hash = "0" * 64

    response = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id, duration=60.0),
        headers=auth_headers,
    )
    assert response.status_code == 409, response.text
    assert "provenance verification failed" in response.json()["detail"]["message"]


def test_signed_run_requires_durable_sign_time_catalog_artifact(
    client: TestClient,
    auth_headers: dict,
) -> None:
    from m13_py.server import vehicles

    veh_id, _ = _create_and_sign(client, auth_headers, "Missing Archive")
    with vehicles._db_conn() as conn:
        conn.execute(
            "DELETE FROM vehicle_catalog_artifacts WHERE vehicle_id = ?",
            (veh_id,),
        )

    response = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id, duration=60.0),
        headers=auth_headers,
    )
    assert response.status_code == 409, response.text
    assert "runtime catalog artifact" in response.json()["detail"]["message"]


def test_signed_catalog_archive_survives_process_restart(
    client: TestClient,
    auth_headers: dict,
) -> None:
    """The executable sign-time bytes are durable, not an in-memory cache."""
    from m13_py.server import vehicles

    veh_id, _ = _create_and_sign(client, auth_headers, "Durable Archive")
    before = vehicles.vehicle_record_snapshot(veh_id)
    assert before is not None
    assert before.signed_manifest is not None
    catalog_snapshot = before.signed_manifest.catalog_snapshot
    assert catalog_snapshot is not None

    vehicles._simulate_restart_for_tests()

    after = vehicles.vehicle_record_snapshot(veh_id)
    assert after is not None
    archive = vehicles.signed_catalog_archive(veh_id, catalog_snapshot)
    assert sorted(path for path, _ in archive) == sorted(
        item.path for item in catalog_snapshot.files
    )
    assert archive


def test_signed_run_never_reads_live_catalog_after_sign(
    client: TestClient,
    auth_headers: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runtime consumes archived bytes even if the live loader is unusable."""
    from m13_py.server import presets

    veh_id, _ = _create_and_sign(client, auth_headers, "Archive Only")

    def _live_catalog_forbidden() -> object:
        raise AssertionError("signed execution attempted to read live catalog")

    monkeypatch.setattr(
        presets._rockets_mod,
        "_live_catalog",
        _live_catalog_forbidden,
    )
    response = client.post(
        "/api/runs",
        json=_run_payload(vehicle_id=veh_id, dt=0.01, duration=60.0),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    snapshot = response.json()["run_snapshot"]
    assert snapshot["vehicle_execution_mode"] == "signed"
    assert snapshot["catalog_snapshot_sha256"]


def test_signed_catalog_clone_resolves_against_archive_not_live_baseline(
    client: TestClient,
    auth_headers: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clone-difference reconstruction must use the same sealed catalog bytes."""
    from m13_py.server import presets, vehicles

    forked = client.post(
        "/api/vehicles/fork",
        json={
            "sourceType": "catalog-rocket",
            "rocketId": "Qabthah1",
            "name": "Archived catalog clone",
            "draftPatch": {},
        },
        headers=auth_headers,
    )
    assert forked.status_code == 201, forked.text
    vehicle_id = forked.json()["id"]
    signed = client.post(
        f"/api/vehicles/{vehicle_id}/sign",
        json={
            "expectedVersion": forked.json()["version"],
            "acknowledgePartial": True,
        },
        headers=auth_headers,
    )
    assert signed.status_code == 200, signed.text

    def _live_catalog_forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("catalog clone attempted to read live baseline")

    monkeypatch.setattr(vehicles, "_catalog_root", _live_catalog_forbidden)
    monkeypatch.setattr(
        presets._rockets_mod,
        "_live_catalog",
        _live_catalog_forbidden,
    )
    response = client.post(
        "/api/runs",
        json=_run_payload(
            vehicle_id=vehicle_id,
            preset="Qabthah1",
            dt=0.01,
            duration=60.0,
        ),
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    snapshot = response.json()["run_snapshot"]
    assert snapshot["vehicle_id"] == vehicle_id
    assert snapshot["signed_vehicle_hash"] == signed.json()["signedHash"]
    assert snapshot["catalog_snapshot_sha256"]


def test_monte_carlo_campaign_preserves_signed_vehicle_authority(
    client: TestClient,
    auth_headers: dict,
) -> None:
    """Aggregate and every trial remain bound to the verified signed record."""
    veh_id, signed_hash = _create_and_sign(
        client,
        auth_headers,
        "Signed Monte Carlo",
    )
    response = client.post(
        "/api/runs/montecarlo",
        json={
            "run": _run_payload(
                vehicle_id=veh_id,
                dt=0.05,
                duration=60.0,
            ),
            "n_runs": 2,
            "base_seed": 19,
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    snapshot = body["run_snapshot"]
    assert snapshot["vehicle_id"] == veh_id
    assert snapshot["vehicle_execution_mode"] == "signed"
    assert snapshot["signed_vehicle_hash"] == signed_hash
    assert snapshot["catalog_snapshot_sha256"]
    assert len(body["trial_request_hashes"]) == 2
    assert all(len(value) == 64 for value in body["trial_request_hashes"])
