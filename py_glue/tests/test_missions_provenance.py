"""Rule #67 provenance tests for signed simulation scenarios."""
from __future__ import annotations

import json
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

from m13_py.server import (  # noqa: E402
    _provenance,
    audit,
    auth,
    missions,
    reference_trajectory,
    vehicles,
)
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures — synthetic per-test catalog and board roots
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reset durable stores and provide isolated provenance inputs."""
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    vehicles._reset_for_tests()  # J-R7.RULE75.MISSIONS — Rule #75 needs a fresh vehicle store
    auth._USERS, auth._ROLES = auth._seed_users()
    # Provenance mechanics are the subject of this suite. Reference authority
    # has dedicated generation/adoption/gate tests and is isolated here.
    monkeypatch.setattr(
        reference_trajectory,
        "mission_reference_binding_issue",
        lambda _trajectory, *, expected_rocket_id=None: None,
    )

    catalog = tmp_path / "catalog"
    catalog.mkdir()
    rocket = catalog / "qabthah1"
    rocket.mkdir()
    (rocket / "rocket_properties.yaml").write_text(
        "schema_version: {major: 2, minor: 0}\nmeta: {id: qabthah1}\n"
    )
    (rocket / "aero_coeffs.csv").write_text("mach,alpha,cd\n0.5,0,0.4\n")
    (rocket / "thrust_curve.csv").write_text("time,thrust\n0.0,1000\n")

    boards = tmp_path / "boards"
    boards.mkdir()
    board = boards / "pixhawk-6x"
    board.mkdir()
    (board / "board.yaml").write_text("board_id: pixhawk-6x\nprofile: mcu\n")
    (board / "pin_map.hpp").write_text("// pin map stub\n")
    (board / "default.bsp").write_text("// bsp stub\n")

    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(catalog))
    monkeypatch.setenv("JIHAD_BOARDS_PATH", str(boards))
    # Stay in lax mode — the dedicated catalog_integrity suite covers
    # strict mode + manifest drift.
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)

    # Make the synthetic roots reachable for the helper-level tests below.
    yield {
        "catalog": catalog,
        "rocket": rocket,
        "boards": boards,
        "board": board,
    }


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "alice", password: str = "passa") -> str:
    r = client.post(
        "/api/auth/login", json={"username": user, "password": password}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# Minimal but complete VehicleDraft that passes _check_completeness on
# the vehicles side + names qabthah1 as its cloneSource (matches the
# _reset fixture's synthetic rocket folder so the Rule #67 catalog
# snapshot succeeds).
_COMPLETE_VEHICLE_DRAFT = {
    "name": "TestRocket",
    "family": "single_stage_tactical",
    "source": "clone",
    "cloneSource": "qabthah1",
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5,
        "diameterM": 0.13,
        "finenessRatio": 11.5,
        "wallThicknessMm": 2.0,
    },
    "stages": [
        {
            "index": 1,
            "name": "Booster",
            "finConfig": "X",
            "finCount": 4,
        }
    ],
}


def _create_signed_vehicle(client: TestClient, token: str) -> str:
    """J-R7.RULE75.MISSIONS helper — create + sign a vehicle so the
    mission has a Rule #75-valid dependency to point at. Returns the
    vehicle id."""
    r = client.post(
        "/api/vehicles", json=_COMPLETE_VEHICLE_DRAFT, headers=_h(token)
    )
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    s = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "Rule #75 fixture", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert s.status_code == 200, s.text
    return vid


def _create_mission(
    client: TestClient, token: str, vehicle_id: str | None = None,
) -> str:
    if vehicle_id is None:
        vehicle_id = _create_signed_vehicle(client, token)
    r = client.post(
        "/api/design/simulation-scenarios",
        json={
            "missionType": "intercept",
            "vehicleId": vehicle_id,
            "launchSite": {
                "country": "SA",
                "siteName": "T1",
                "latDeg": 24.0,
                "lonDeg": 45.0,
                "altM": 600.0,
            },
            "launchSetup": {
                "elevationDeg": 5.0,
                "azimuthDeg": 90.0,
                "windowStart": None,
                "windowEnd": None,
            },
            "targetType": "moving",
            "target": {
                "type": "moving",
                "vehicle": "aircraft",
                "initialLatDeg": 25.0,
                "initialLonDeg": 45.0,
                "initialAltM": 5000.0,
                "speedMps": 200.0,
                "headingDeg": 270.0,
                "maneuverabilityG": 4.0,
                "maneuverG": 0.0,
                "maneuverDir": "right",
                "maneuverKind": "constant",
                "maneuverFreqRadS": 0.0,
            },
            "trajectory": None,
            "environment": None,
            "constraints": None,
            "success": None,
            # J-R7.RULE82.MISSIONS — every authoring page visited so
            # the sign path passes the completion-ratio gate without
            # needing `acknowledgePartial=true` per call.
            "visitedPages": sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES),
        },
        headers=_h(token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# 1. Snapshot helpers — determinism + walk semantics
# ---------------------------------------------------------------------------


def test_rocket_snapshot_is_deterministic(_reset) -> None:
    """Two snapshots of an unchanged catalog produce byte-identical roots."""
    s1 = _provenance.build_catalog_snapshot("qabthah1")
    s2 = _provenance.build_catalog_snapshot("qabthah1")
    assert s1.root_sha256 == s2.root_sha256
    assert [f.path for f in s1.files] == [f.path for f in s2.files]
    # files must be POSIX-separated + path-sorted
    paths = [f.path for f in s1.files]
    assert paths == sorted(paths)
    assert all("/" in p or "\\" not in p for p in paths)


def test_board_snapshot_is_deterministic(_reset) -> None:
    """Two snapshots of an unchanged board produce byte-identical roots."""
    b1 = _provenance.build_board_snapshot("pixhawk-6x")
    b2 = _provenance.build_board_snapshot("pixhawk-6x")
    assert b1.root_sha256 == b2.root_sha256
    assert b1.board_id == "pixhawk-6x"
    assert {f.path for f in b1.files} == {"board.yaml", "pin_map.hpp", "default.bsp"}


def test_rocket_snapshot_missing_folder_raises_loud(_reset) -> None:
    """A missing rocket folder is a fail-loud condition (Rule #13)."""
    with pytest.raises(_provenance.CatalogNotFoundError, match="ghost-rocket"):
        _provenance.build_catalog_snapshot("ghost-rocket")


def test_board_snapshot_missing_folder_raises_loud(_reset) -> None:
    """A missing board folder is a fail-loud condition (Rule #13)."""
    with pytest.raises(_provenance.BoardNotFoundError, match="ghost-board"):
        _provenance.build_board_snapshot("ghost-board")


def test_board_snapshot_empty_folder_raises_loud(_reset) -> None:
    """An empty board folder is also fail-loud (Rule #13)."""
    empty = _reset["boards"] / "empty-board"
    empty.mkdir()
    with pytest.raises(_provenance.BoardEmptyError, match="empty-board"):
        _provenance.build_board_snapshot("empty-board")


# ---------------------------------------------------------------------------
# 2. Sign manifest — captured fields + manifest hash determinism
# ---------------------------------------------------------------------------


def test_sign_endpoint_captures_full_manifest(client: TestClient) -> None:
    """`signed_manifest` is populated on the response + the signed_hash
    is the manifest hash, not the draft hash alone."""
    tok = _login(client)
    mid = _create_mission(client, tok)
    r = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign",
        json={"summary": "ok"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedManifest"] is not None
    sm = body["signedManifest"]
    # v4 adds the Rule #67 guarantee that server/C++/WASM provenance is
    # complete and byte-derived. Legacy v1-v3 records remain readable but
    # cannot carry new authority when those fields are missing.
    assert sm["manifestVersion"] == 4
    assert len(sm["draftHash"]) == 64
    captured_env = sm["buildEnvironment"]
    assert captured_env["serverVersion"] not in {"", "unknown", "0.0.0"}
    assert len(captured_env["cppBinarySha"]) == 64
    assert len(captured_env["wasmBlobSha"]) == 64
    assert captured_env["pythonVersion"]
    assert captured_env == _provenance.build_environment().model_dump(
        by_alias=True
    )
    # The captured vehicle pin must match the live signed vehicle hash.
    assert sm["vehiclePin"] is not None and len(sm["vehiclePin"]) == 64
    # signed_hash is the manifest hash, not the draft hash.
    rec = missions._STORE[mid]  # noqa: SLF001
    assert rec.signed_hash == missions._manifest_hash(rec.signed_manifest)
    # The draft hash is a required sub-field of the signed manifest.
    assert rec.signed_manifest.draft_hash == missions._draft_hash(rec.draft)
    assert rec.signed_hash != rec.signed_manifest.draft_hash


def test_sign_fails_atomically_when_wasm_artifact_is_missing(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A missing authority artifact returns 503 before any sign mutation."""
    tok = _login(client)
    mid = _create_mission(client, tok)
    monkeypatch.setenv(
        "JIHAD_WASM_BLOB_PATH", str(tmp_path / "missing-jihad_core.wasm")
    )
    monkeypatch.delenv("JIHAD_WASM_BLOB_SHA", raising=False)

    preview = client.get(
        f"/api/design/simulation-scenarios/{mid}/validate-signability", headers=_h(tok)
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["valid"] is False
    assert any(
        issue["code"] == "BUILD_PROVENANCE_UNAVAILABLE"
        for issue in preview.json()["issues"]
    )

    response = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign", json={"summary": "must fail"},
        headers=_h(tok),
    )
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["rule"].startswith("Rule #67")
    record = missions._STORE[mid]  # noqa: SLF001
    assert record.signed_at is None
    assert record.signed_hash is None
    assert record.signed_manifest is None


def test_signability_and_sign_reject_incomplete_vehicle_build_provenance(
    client: TestClient,
) -> None:
    """A hash-bound vehicle with missing build SHAs cannot be consumed."""
    tok = _login(client)
    vehicle_id = _create_signed_vehicle(client, tok)
    vehicle = vehicles._STORE[vehicle_id]  # noqa: SLF001
    assert vehicle.signed_manifest is not None
    vehicle.signed_manifest.build_environment = _provenance.BuildEnvironment(
        server_version="unknown",
        cpp_binary_sha=None,
        wasm_blob_sha=None,
        python_version="3.10.12",
    )
    vehicle.signed_hash = vehicles._manifest_hash(
        vehicle.signed_manifest,
        version=vehicle.signed_hash_algorithm_version,
    )
    mid = _create_mission(client, tok, vehicle_id=vehicle_id)

    preview = client.get(
        f"/api/design/simulation-scenarios/{mid}/validate-signability", headers=_h(tok)
    )
    assert preview.status_code == 200, preview.text
    assert any(
        issue["code"] == "PINNED_VEHICLE_PROVENANCE_INCOMPLETE"
        for issue in preview.json()["issues"]
    )
    response = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok)
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["dependency_state"] == "provenance_incomplete"
    assert {"server_version", "cpp_binary_sha", "wasm_blob_sha"} <= set(
        detail["incomplete_fields"]
    )


def test_sign_persistence_failure_does_not_publish_in_memory_authority(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SQLite failure leaves the live record unsigned and retryable."""
    tok = _login(client)
    mid = _create_mission(client, tok)

    def _fail_persist(_record: missions.SimulationScenarioRecord) -> None:
        raise RuntimeError("injected mission persistence failure")

    monkeypatch.setattr(missions, "_persist", _fail_persist)
    with pytest.raises(RuntimeError, match="injected mission persistence"):
        client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))

    live = missions._STORE[mid]  # noqa: SLF001
    assert live.signed_at is None
    assert live.signed_hash is None
    assert live.signed_manifest is None


def test_sign_rejects_vehicle_from_different_current_build(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mission sign cannot extend a Vehicle signed under stale binaries."""
    tok = _login(client)
    vehicle_id = _create_signed_vehicle(client, tok)
    mid = _create_mission(client, tok, vehicle_id=vehicle_id)
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "new-deployment")

    response = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok)
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["dependency_state"] == (
        "provenance_drifted"
    )
    assert missions._STORE[mid].signed_at is None  # noqa: SLF001


def test_sign_detects_build_change_between_authority_check_and_publish(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deployment race fails before manifest publication (TOCTOU wall)."""
    tok = _login(client)
    mid = _create_mission(client, tok)
    initial = _provenance.build_environment()
    changed = initial.model_copy(update={"wasm_blob_sha": "c" * 64})
    environments = iter((initial, changed))
    monkeypatch.setattr(
        _provenance, "build_environment", lambda: next(environments)
    )

    response = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok)
    )

    assert response.status_code == 503, response.text
    assert "changed during sign" in response.json()["detail"]["message"]
    live = missions._STORE[mid]  # noqa: SLF001
    assert live.signed_at is None
    assert live.signed_manifest is None


def test_sign_manifest_hash_changes_with_environment(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A different build environment moves the signed_hash even if the
    draft is identical."""
    tok = _login(client)
    monkeypatch.delenv("JIHAD_SERVER_VERSION", raising=False)
    mid = _create_mission(client, tok)
    r1 = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    h1 = r1.json()["signedHash"]

    # Reset + re-sign with a different env.
    missions._reset_for_tests()
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "test-version-X")
    mid2 = _create_mission(client, tok)
    r2 = client.post(f"/api/design/simulation-scenarios/{mid2}/sign", json={}, headers=_h(tok))
    h2 = r2.json()["signedHash"]

    # Drafts are equivalent (the scenario id does not enter the
    # draft hash), envs differ → manifest hashes differ.
    assert h1 != h2


# ---------------------------------------------------------------------------
# 4. Verify-provenance (sign) — drift cases
# ---------------------------------------------------------------------------


def test_verify_sign_provenance_ok_on_unchanged_env(client: TestClient) -> None:
    tok = _login(client)
    mid = _create_mission(client, tok)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    v = client.get(f"/api/design/simulation-scenarios/{mid}/verify-provenance", headers=_h(tok)).json()
    assert v["ok"] is True


def test_verify_sign_provenance_not_signed_yet(client: TestClient) -> None:
    tok = _login(client)
    mid = _create_mission(client, tok)
    v = client.get(f"/api/design/simulation-scenarios/{mid}/verify-provenance", headers=_h(tok)).json()
    assert v["ok"] is False
    assert v["reason"] == "not signed yet"


def test_verify_sign_provenance_detects_env_drift(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing JIHAD_SERVER_VERSION after sign surfaces as a drift
    reason on the sign verify endpoint."""
    tok = _login(client)
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "before-sign")
    mid = _create_mission(client, tok)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    # mutate env post-sign
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "AFTER-sign-different")
    v = client.get(f"/api/design/simulation-scenarios/{mid}/verify-provenance", headers=_h(tok)).json()
    assert v["ok"] is False
    assert "server_version changed" in v["reason"]


def test_verify_sign_provenance_rejects_missing_manifest(client: TestClient) -> None:
    """A signed record without its manifest is rejected explicitly."""
    tok = _login(client)
    mid = _create_mission(client, tok)
    client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    # Corrupt the record by stripping its required manifest.
    rec = missions._STORE[mid]  # noqa: SLF001
    rec.signed_manifest = None
    v = client.get(f"/api/design/simulation-scenarios/{mid}/verify-provenance", headers=_h(tok)).json()
    assert v["ok"] is False
    assert "signed manifest is absent" in v["reason"]



def test_sign_manifest_offline_verifier_matches(client: TestClient) -> None:
    """Same offline-verifier round-trip for the mission sign manifest."""
    import hashlib
    tok = _login(client)
    mid = _create_mission(client, tok)
    r = client.post(f"/api/design/simulation-scenarios/{mid}/sign", json={}, headers=_h(tok))
    body = r.json()
    signed_hash = body["signedHash"]
    manifest_json = body["signedManifest"]
    canonical = json.dumps(
        manifest_json, sort_keys=True, separators=(",", ":")
    ).encode()
    recomputed = hashlib.sha256(canonical).hexdigest()
    assert recomputed == signed_hash
