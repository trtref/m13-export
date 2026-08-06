"""J-CWE Phase 6 — flash refuses on bridge/draft board mismatch.

Closes HARDWARE_STAGE6_AUDIT §54: pre-Phase-6 the calibration flash
endpoint trusted `req.board_id` verbatim, so an operator who selected
`pixhawk-6x` in Stage 2 but attached `micoair-h743` to the bridge
silently wrote a CAL record for the wrong board.

This suite locks the new gate in [bridge_board_probe.py](../m13_py/server/bridge_board_probe.py)
+ its wiring into `_upload_calibration_record`:

  1. Probe silent (None)         → flash passes (today's default — no
                                   HAL probe yet; refusing every flash
                                   would block all benches).
  2. Probe reports matching id   → flash passes.
  3. Probe reports DIFFERENT id  → flash refused with 409 +
                                   `board_mismatch detected=X requested=Y`.
  4. /finish path also refuses   → defense covers BOTH operator surfaces.
  5. Refusal fires BEFORE any
     audit row is written         → no half-committed evidence of a
                                    cancelled write.

@req HARDWARE_STAGE6_AUDIT §54
@req J-CWE Phase 6
@req Rule #13 fail-loud, Rule #36 honest provenance
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import audit, auth, bridge_board_probe, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.calibration_flash import _CAL_SESSIONS  # noqa: E402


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
    monkeypatch.setenv(
        "JIHAD_USERS",
        "alice:passa:engineer|operator|flight_director|approver|viewer",
    )
    auth._USERS, auth._ROLES = auth._seed_users()
    yield
    # Belt-and-braces — clear the probe override even if a test forgot.
    bridge_board_probe.clear_test_override()


@pytest.fixture()
def client() -> TestClient:
    c = TestClient(create_app())
    login = c.post(
        "/api/auth/login", json={"username": "alice", "password": "passa"}
    )
    assert login.status_code == 200, login.text
    c.headers.update({"Authorization": f"Bearer {login.json()['token']}"})
    return c


def _flash_payload(board_id: str = "micoair-h743") -> dict:
    """Minimal flash payload (mirrors test_calibration_flash_endpoint)."""
    return {
        "boardId": board_id,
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
        json={"rocketId": "Qabthah1", "missionName": "CAL board match"},
    )
    assert response.status_code == 200, response.text
    return response.json()["flightId"]


# ─── /flash endpoint ────────────────────────────────────────────────────────


def test_flash_passes_when_probe_returns_none(client: TestClient) -> None:
    """No HAL probe wired → pass through (today's default).

    A loud refusal here would block every bench that hasn't yet
    upgraded to a HAL-Phase-24 bridge. The bridge_board_probe seam
    defaults to `None` for exactly this reason.
    """
    # Probe default IS None — no override needed; assert explicitly.
    assert bridge_board_probe.detect_attached_board() is None
    r = client.post("/api/calibration/flash", json=_flash_payload())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"


def test_flash_passes_when_probe_matches_request(client: TestClient) -> None:
    """Probe positively confirms the requested board → pass."""
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    r = client.post(
        "/api/calibration/flash",
        json=_flash_payload(board_id="micoair-h743"),
    )
    assert r.status_code == 200, r.text


def test_flash_refuses_with_409_when_probe_mismatches(
    client: TestClient,
) -> None:
    """The §54 closure — bridge sees X, operator requested Y → 409."""
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    r = client.post(
        "/api/calibration/flash",
        json=_flash_payload(board_id="pixhawk-6x"),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    # Structured message — the wizard parses key=value rather than prose.
    assert "board_mismatch" in detail
    assert "detected=micoair-h743" in detail
    assert "requested=pixhawk-6x" in detail


def test_flash_refusal_writes_no_audit_row(
    client: TestClient,
) -> None:
    """Refusal MUST fire BEFORE any audit row is committed.

    If a cancelled flash left a `calibration.flash.ok` entry in the
    audit chain, the cert pack would carry false evidence of a write
    that never happened (Rule #36 honest provenance + Rule #13
    fail-loud — failure must be visible AND complete).
    """
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    pre_rows = len(audit.iter_entries_by_stage("hardware", pageNumber="6.3"))
    r = client.post(
        "/api/calibration/flash",
        json=_flash_payload(board_id="pixhawk-6x"),
    )
    assert r.status_code == 409
    post_rows = len(audit.iter_entries_by_stage("hardware", pageNumber="6.3"))
    assert post_rows == pre_rows, (
        f"Refused flash committed an audit row: pre={pre_rows} post={post_rows}"
    )


# ─── /finish endpoint ───────────────────────────────────────────────────────


def _start_session(client: TestClient, board_id: str, flight_id: str) -> str:
    start = client.post(
        "/api/calibration/start",
        json={
            "flightId": flight_id,
            "boardId": board_id,
            "method": "dfu",
            "operatorId": "cal-tech",
        },
    )
    assert start.status_code == 200, start.text
    return start.json()["sessionId"]


def _finish_payload(session_id: str, board_id: str, flight_id: str) -> dict:
    payload = _flash_payload(board_id=board_id)
    payload["sessionId"] = session_id
    payload["flightId"] = flight_id
    payload["completedSteps"] = [
        "connect",
        "gyro",
        "accel",
        "mag",
        "baro_pitot",
        "review",
    ]
    payload["verifyAfterWrite"] = True
    return payload


def test_finish_refuses_with_409_when_probe_mismatches(
    client: TestClient,
) -> None:
    """The /finish surface MUST be protected too — the wizard's
    primary Stage 9 path goes through start+finish, not flash."""
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    flight_id = _create_flight(client)
    session_id = _start_session(client, board_id="pixhawk-6x", flight_id=flight_id)
    r = client.post(
        "/api/calibration/finish",
        json=_finish_payload(session_id, board_id="pixhawk-6x", flight_id=flight_id),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "board_mismatch" in detail
    assert "detected=micoair-h743" in detail
    assert "requested=pixhawk-6x" in detail


def test_finish_passes_when_probe_matches(client: TestClient) -> None:
    """Confirms the gate is not a blanket-refuse on /finish."""
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    flight_id = _create_flight(client)
    session_id = _start_session(client, board_id="micoair-h743", flight_id=flight_id)
    r = client.post(
        "/api/calibration/finish",
        json=_finish_payload(session_id, board_id="micoair-h743", flight_id=flight_id),
    )
    assert r.status_code == 200, r.text


# ─── Probe seam unit tests (no HTTP) ────────────────────────────────────────


def test_probe_seam_defaults_to_none() -> None:
    """Production default — no detection wired today (HAL Phase 24)."""
    bridge_board_probe.clear_test_override()
    assert bridge_board_probe.detect_attached_board() is None
    assert bridge_board_probe.verify_board_match("any-board") is None


def test_probe_seam_override_round_trips() -> None:
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    assert bridge_board_probe.detect_attached_board() == "micoair-h743"


def test_probe_seam_override_can_set_none_explicitly() -> None:
    """Test code can stub `None` to simulate a probe that ran but
    found no device — distinct from 'probe not wired' but
    semantically equivalent for the refusal gate (both pass through)."""
    bridge_board_probe.set_detected_board_for_tests(None)
    assert bridge_board_probe.detect_attached_board() is None


def test_verify_board_match_returns_none_on_match() -> None:
    bridge_board_probe.set_detected_board_for_tests("pixhawk-6x")
    assert bridge_board_probe.verify_board_match("pixhawk-6x") is None


def test_verify_board_match_returns_detected_id_on_mismatch() -> None:
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    # The function returns the DETECTED id so the caller can put it
    # into the 409 error message without re-reading the probe.
    assert (
        bridge_board_probe.verify_board_match("pixhawk-6x") == "micoair-h743"
    )


def test_clear_test_override_restores_default() -> None:
    bridge_board_probe.set_detected_board_for_tests("micoair-h743")
    assert bridge_board_probe.detect_attached_board() == "micoair-h743"
    bridge_board_probe.clear_test_override()
    assert bridge_board_probe.detect_attached_board() is None
