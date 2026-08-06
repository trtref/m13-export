"""J-BPI.7.5.CAL-K3-WRITER — calibration flash endpoint tests.

@req SR-CAL-001 SR-DEP-001
@req Rule #13 Rule #66
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
# J-AUH Phase 1 (2026-06-21): calibration endpoints now have role floors
# (/start engineer, /finish operator, /flash flight_director). This module
# tests the K3 writer + signing behaviour, not RBAC differentiation (that
# lives in test_calibration_auth.py), so its user carries the full set.
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|operator|flight_director|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: E402
    Ed25519PrivateKey,
)

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.calibration_flash import (  # noqa: E402
    CAL_MAGIC,
    CAL_PAYLOAD_BYTES,
    CAL_RECORD_BYTES,
    _CAL_SESSIONS,
    CalibrationFlashRequest,
    build_calibration_record_bytes,
)


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "dfu-util"
    fake.write_text("#!/usr/bin/env bash\necho dry-run dfu-util\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path / "flights"))
    seed = b"\x42" * 32
    key = Ed25519PrivateKey.from_private_bytes(seed)
    public_key = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    public_path = tmp_path / "calibration_public_ed25519.hex"
    public_path.write_text(public_key.hex(), encoding="ascii")
    monkeypatch.setenv(
        "JIHAD_CALIBRATION_SIGNING_KEY",
        base64.b64encode(seed).decode("ascii"),
    )
    monkeypatch.setenv("JIHAD_CALIBRATION_PUBLIC_KEY_FILE", str(public_path))
    audit._reset_for_tests()
    _CAL_SESSIONS.clear()
    flight_state.REGISTRY._flights.clear()  # type: ignore[attr-defined]
    flight_state.REGISTRY._writers.clear()  # type: ignore[attr-defined]
    audit._load_signing_key(force=True)
    # Defend against cross-module JIHAD_USERS pollution (other hardware test
    # modules mutate the global env in their fixtures). Re-assert our seed
    # before re-seeding so the `alice` login in the client fixture resolves.
    monkeypatch.setenv(
        "JIHAD_USERS",
        "alice:passa:engineer|operator|flight_director|approver|viewer",
    )
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    # J-AUH Phase 1 — authenticate with the full-role user; the role floors
    # are exercised separately in test_calibration_auth.py.
    c = TestClient(create_app())
    login = c.post(
        "/api/auth/login", json={"username": "alice", "password": "passa"}
    )
    assert login.status_code == 200, login.text
    c.headers.update({"Authorization": f"Bearer {login.json()['token']}"})
    return c


def _payload() -> dict:
    return {
        "boardId": "micoair-h743",
        "method": "dfu",
        "operatorId": "cal-tech",
        "gyroBiasRadS": [0.01, -0.02, 0.03],
        "accelBiasMS2": [0.1, -0.2, 0.3],
        "accelScale": [1.01, 0.99, 1.02],
        "imuTempC": 22.5,
        "magHardIronUt": [4.0, -5.0, 6.0],
        "magSoftIron": [
            [1.0, 0.01, 0.0],
            [0.02, 1.0, 0.03],
            [0.0, 0.04, 1.0],
        ],
        "baroOffsetPa": 12.0,
        "pitotZeroPa": -3.0,
        "calibratedAtUnixS": 1781000000,
    }


def _create_flight(client: TestClient) -> str:
    response = client.post(
        "/api/gcs/flights",
        json={"rocketId": "Qabthah1", "missionName": "CAL identity test"},
    )
    assert response.status_code == 200, response.text
    return response.json()["flightId"]


def test_build_calibration_record_bytes_matches_loader_layout() -> None:
    record, mode, fingerprint = build_calibration_record_bytes(
        CalibrationFlashRequest.model_validate(_payload())
    )

    assert len(record) == CAL_RECORD_BYTES
    assert int.from_bytes(record[0:4], "little") == CAL_MAGIC
    assert int.from_bytes(record[8:12], "little") == CAL_PAYLOAD_BYTES
    assert mode == "ed25519_server"
    assert fingerprint
    assert any(record[-64:])


def test_calibration_flash_endpoint_writes_section_and_audits(
    client: TestClient,
) -> None:
    r = client.post("/api/calibration/flash", json=_payload())
    assert r.status_code == 200
    body = r.json()

    assert body["status"] == "ok"
    assert body["boardId"] == "micoair-h743"
    assert body["method"] == "dfu"
    assert body["address"] == "0x081E0000"
    assert body["bytesWritten"] == CAL_RECORD_BYTES
    assert body["verifyOk"] is True
    assert body["verifySkipped"] is True
    assert body["dryRun"] is True
    assert body["signatureMode"] == "ed25519_server"
    assert body["keyFingerprint"]
    assert body["auditId"]

    rows = audit.iter_entries_by_stage("hardware", pageNumber="6.3")
    assert len(rows) == 1
    assert rows[0].actor == "cal-tech"
    assert rows[0].action == "approve"
    assert "calibration.flash.ok" in rows[0].summary
    assert "section=calibration" in (rows[0].notes or "")
    assert "signature_mode=ed25519_server" in (rows[0].notes or "")
    assert "key_fingerprint=" in (rows[0].notes or "")


def test_calibration_start_and_finish_pushes_cal_record(
    client: TestClient,
) -> None:
    flight_id = _create_flight(client)
    start = client.post(
        "/api/calibration/start",
        json={
            "boardId": "micoair-h743",
            "method": "dfu",
            "port": "/dev/ttyACM0",
            "operatorId": "cal-tech",
            "flightId": flight_id,
        },
    )
    assert start.status_code == 200
    started = start.json()
    assert started["sessionId"].startswith("CAL-")
    assert started["flightId"] == flight_id
    assert started["flashAddress"] == "0x081E0000"
    assert [s["id"] for s in started["steps"]] == [
        "connect",
        "gyro",
        "accel",
        "mag",
        "baro_pitot",
        "review",
    ]

    body = _payload()
    body["sessionId"] = started["sessionId"]
    body["flightId"] = flight_id
    body["completedSteps"] = [s["id"] for s in started["steps"]]
    body["notes"] = "lab ambient 22 C"

    finish = client.post("/api/calibration/finish", json=body)

    assert finish.status_code == 200
    done = finish.json()
    assert done["status"] == "ok"
    assert done["sessionId"] == started["sessionId"]
    assert done["flightId"] == flight_id
    assert done["flash"]["status"] == "ok"
    assert done["flash"]["signatureMode"] == "ed25519_server"

    rows = audit.iter_entries_by_stage("calibration", pageNumber="9.1")
    assert len(rows) == 2
    assert rows[0].action == "edit"
    assert "calibration.start" in rows[0].summary
    assert rows[1].action == "approve"
    assert "calibration.finish.ok" in rows[1].summary
    assert f"session_id={started['sessionId']}" in (rows[1].notes or "")


def test_successful_finish_invalidates_prior_receipt_before_reconnect(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prior boot receipt cannot prove a new, even identical, CAL write."""
    broadcasts: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        flight_state.REGISTRY,
        "broadcast_sync",
        lambda flight_id, message: broadcasts.append((flight_id, message)),
    )
    flight_id = _create_flight(client)
    prior_receipt = {
        "boot_timestamp_us": 1_000_000,
        "status": "Ok",
        "cal_key_fingerprint": "deadbeef",
        "gyro_applied_bias": [0.01, -0.02, 0.03],
        "accel_applied_bias": [0.1, -0.2, 0.3],
        "mag_applied_hard_iron": [4.0, -5.0, 6.0],
        "bsp_verifier_name": "monocypher",
    }
    ingested = client.post(
        f"/api/gcs/flights/{flight_id}/cal-load-result",
        json=prior_receipt,
    )
    assert ingested.status_code == 200, ingested.text
    assert client.get(f"/api/gcs/flights/{flight_id}").json()["calLoadResult"] == prior_receipt

    start = client.post(
        "/api/calibration/start",
        json={
            "flightId": flight_id,
            "boardId": "micoair-h743",
            "method": "dfu",
            "operatorId": "cal-tech",
        },
    )
    assert start.status_code == 200, start.text
    body = _payload()
    body.update({
        "flightId": flight_id,
        "sessionId": start.json()["sessionId"],
        "completedSteps": [
            "connect", "gyro", "accel", "mag", "baro_pitot", "review",
        ],
    })

    finish = client.post("/api/calibration/finish", json=body)

    assert finish.status_code == 200, finish.text
    # GET is the same snapshot used by reconnect and the WS `joined` frame.
    reconnected = client.get(f"/api/gcs/flights/{flight_id}")
    assert reconnected.status_code == 200, reconnected.text
    assert reconnected.json()["calLoadResult"] is None
    assert broadcasts == [(
        flight_id,
        {
            "type": "cal_load_result_invalidated",
            "data": {
                "flight_id": flight_id,
                "reason": f"calibration.finish session_id={start.json()['sessionId']}",
            },
        },
    )]


def test_finish_rejects_route_flight_change_before_hardware_write(
    client: TestClient,
) -> None:
    original_flight_id = _create_flight(client)
    other_flight_id = _create_flight(client)
    start = client.post(
        "/api/calibration/start",
        json={
            "flightId": original_flight_id,
            "boardId": "micoair-h743",
            "method": "dfu",
            "operatorId": "cal-tech",
        },
    )
    assert start.status_code == 200, start.text
    body = _payload()
    body.update({
        "flightId": other_flight_id,
        "sessionId": start.json()["sessionId"],
        "completedSteps": [
            "connect", "gyro", "accel", "mag", "baro_pitot", "review",
        ],
    })

    finish = client.post("/api/calibration/finish", json=body)

    assert finish.status_code == 409, finish.text
    assert "session flight mismatch" in finish.text
    assert all(
        "calibration.finish.ok" not in (row.summary or "")
        for row in audit.iter_entries_by_stage("calibration", pageNumber="9.1")
    )


def test_calibration_finish_rejects_missing_steps(client: TestClient) -> None:
    flight_id = _create_flight(client)
    start = client.post(
        "/api/calibration/start",
        json={
            "flightId": flight_id,
            "boardId": "micoair-h743",
            "method": "dfu",
            "operatorId": "cal-tech",
        },
    )
    assert start.status_code == 200
    body = _payload()
    body["sessionId"] = start.json()["sessionId"]
    body["flightId"] = flight_id
    body["completedSteps"] = ["connect", "gyro"]

    finish = client.post("/api/calibration/finish", json=body)

    assert finish.status_code == 422
    detail = finish.json()["detail"]
    assert detail["message"] == "Calibration workflow incomplete"
    assert "review" in detail["missing_steps"]
    rows = audit.iter_entries_by_stage("calibration", pageNumber="9.1")
    assert len(rows) == 1


def test_calibration_flash_rejects_removed_structural_signature_mode(
    client: TestClient,
) -> None:
    body = _payload()
    body["allowStructuralSignature"] = True

    r = client.post("/api/calibration/flash", json=body)

    assert r.status_code == 422
    assert "allowStructuralSignature was removed by CAL-K4" in r.text
    rows = audit.iter_entries_by_stage("hardware", pageNumber="6.3")
    assert rows == []


def test_calibration_flash_rejects_client_supplied_signature_hex(
    client: TestClient,
) -> None:
    """J-AUH Phase 4: the §41 backdoor is gone.

    The client may no longer hand the server a pre-baked Ed25519 signature.
    The model forbids the removed `signatureHex` field, so the request never
    reaches the signer — it is rejected at the Pydantic boundary (422) and no
    record is written / no audit row appears.
    """
    body = _payload()
    body["signatureHex"] = "ab" * 64  # a syntactically valid 64-byte hex sig

    r = client.post("/api/calibration/flash", json=body)

    assert r.status_code == 422, r.text
    # Pydantic `extra="forbid"` rejection names the offending field.
    assert "signatureHex" in r.text or "signature_hex" in r.text
    rows = audit.iter_entries_by_stage("hardware", pageNumber="6.3")
    assert rows == []


def test_calibration_finish_rejects_client_supplied_signature_hex(
    client: TestClient,
) -> None:
    """J-AUH Phase 4: the /finish session path also refuses `signatureHex`.

    The backdoor must be closed on every write surface, not just /flash.
    """
    flight_id = _create_flight(client)
    start = client.post(
        "/api/calibration/start",
        json={
            "flightId": flight_id,
            "boardId": "micoair-h743",
            "method": "dfu",
            "operatorId": "cal-tech",
        },
    )
    assert start.status_code == 200
    body = _payload()
    body["sessionId"] = start.json()["sessionId"]
    body["flightId"] = flight_id
    body["completedSteps"] = [
        "connect",
        "gyro",
        "accel",
        "mag",
        "baro_pitot",
        "review",
    ]
    body["signatureHex"] = "cd" * 64

    finish = client.post("/api/calibration/finish", json=body)

    assert finish.status_code == 422, finish.text
    assert "signatureHex" in finish.text or "signature_hex" in finish.text
    # The /start audit row exists; no /finish.ok row was written.
    rows = audit.iter_entries_by_stage("calibration", pageNumber="9.1")
    assert all("finish.ok" not in (row.summary or "") for row in rows)


def test_calibration_flash_server_is_sole_signer(client: TestClient) -> None:
    """J-AUH Phase 4: the only signature mode the server emits is server-side.

    The removed `ed25519_provided` mode can no longer appear in any response.
    """
    r = client.post("/api/calibration/flash", json=_payload())
    assert r.status_code == 200, r.text
    assert r.json()["signatureMode"] == "ed25519_server"


def test_calibration_flash_px4_fails_loud_and_audits(
    client: TestClient,
) -> None:
    body = _payload()
    body["method"] = "px4"

    r = client.post("/api/calibration/flash", json=body)

    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["address"] == "0x081E0000"
    assert detail["ok"] is False
    assert "PX4 bootloader cannot reach CALIBRATION partition" in detail["detail"]
    assert detail["audit_id"]

    rows = audit.iter_entries_by_stage("hardware", pageNumber="6.3")
    assert len(rows) == 1
    assert rows[0].action == "reject"
    assert "calibration.flash.failed" in rows[0].summary
