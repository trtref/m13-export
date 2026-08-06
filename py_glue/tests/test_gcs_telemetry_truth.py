"""P0 GCS HUD physical-truth vertical-slice tests.

@req SR-BRIDGE-TELEM-006
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.flight_state import BlackBoxWriter  # noqa: E402
from m13_py.server.gcs import (  # noqa: E402
    TelemetryFrame,
    _load_frames_for,
    _snapshot_to_frame,
)
from shared.protocol.python import bridge_v1  # noqa: E402

_USERS_ENV = (
    "fd:pwd:flight_director|engineer|viewer,"
    "eng:pwd:engineer|viewer,view:pwd:viewer"
)


def _login(client: TestClient, username: str = "eng") -> str:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": "pwd"},
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()
    flight_state.REGISTRY._writers.clear()
    flight_state.REGISTRY._subscribers.clear()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _new_flight(client: TestClient, token: str) -> str:
    response = client.post(
        "/api/gcs/flights",
        json={"rocketId": "truth-vehicle", "missionName": "HUD truth"},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    return response.json()["flightId"]


def test_telemetry_frame_accepts_distinct_truth_and_rejects_invalid_vectors() -> None:
    frame = TelemetryFrame(
        t=4.25,
        mach=1.37,
        speed_of_sound=302.4,
        omega_body=[0.11, -0.22, 0.33],
        fin_deflections=[0.014, -0.028, 0.042, -0.056],
    )
    assert frame.mach == 1.37
    assert frame.speed_of_sound == 302.4
    assert frame.omega_body == [0.11, -0.22, 0.33]
    assert frame.fin_deflections == [0.014, -0.028, 0.042, -0.056]

    with pytest.raises(ValidationError, match="exactly three"):
        TelemetryFrame(t=0.0, omega_body=[0.1, 0.2])
    with pytest.raises(ValidationError, match="finite"):
        TelemetryFrame(t=0.0, fin_deflections=[0.0, math.inf, 0.0, 0.0])
    with pytest.raises(ValidationError):
        TelemetryFrame(t=0.0, mach=math.nan)


def test_snapshot_mapper_forwards_native_truth_without_recomputation() -> None:
    omega_body = [0.17, -0.29, 0.43]
    fin_deflections = [0.013, -0.027, 0.041, -0.055]
    snapshot = SimpleNamespace(
        t=8.5,
        pos_ned=[120.0, -45.0, -800.0],
        vel_ned=[140.0, -30.0, -210.0],
        quat=[1.0, 0.0, 0.0, 0.0],
        thrust=3210.0,
        altitude=800.0,
        dynamic_pressure=24_680.0,
        mach=1.2345,
        speed_of_sound=301.75,
        omega_body=omega_body,
        fin_deflections=fin_deflections,
    )

    mapped = _snapshot_to_frame(snapshot)

    assert mapped["mach"] == snapshot.mach
    assert mapped["speed_of_sound"] == snapshot.speed_of_sound
    assert mapped["omega_body"] is omega_body
    assert mapped["fin_deflections"] is fin_deflections
    assert mapped["source"] == "sim"
    assert mapped["mock"] is True


def test_raw_board_nav_reaches_rest_ws_and_rejects_duplicate_identity(
    client: TestClient,
) -> None:
    token = _login(client)
    flight_id = _new_flight(client, token)
    subscriber = flight_state.REGISTRY.subscribe(flight_id)
    frame = bridge_v1.NavStateFrame(
        sample_time_us=1_250_000,
        pos_n_m=120.0,
        pos_e_m=-45.0,
        pos_d_m=-800.0,
        vel_n_mps=140.0,
        vel_e_mps=-30.0,
        vel_d_mps=-210.0,
        q_w=1.0,
        nav_health=3,
        failure_reason=9,
        state_valid=False,
        flight_phase=255,
        reset_count=7,
        nav_failed_ticks=42,
        phase_start_time_us=1_200_000,
        phase_epoch=4,
        phase_transition_reason=21,
        burnout_evidence=2,
        burnout_accel_body_x_m_s2=4.9,
        burnout_threshold_m_s2=9.80665,
    )
    wire = bridge_v1.encode_nav_state(frame)

    response = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=wire,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["source"] == "hardware"
    assert response.json()["sampleTimeUs"] == 1_250_000
    assert response.json()["acceptedFrames"] == 1

    message = subscriber.get_nowait()
    assert message["type"] == "telemetry"
    payload = message["data"]
    assert payload["source"] == "hardware"
    assert payload["mock"] is False
    assert payload["nav_health"] == "failed"
    assert payload["nav_state_valid"] is False
    assert payload["nav_failure_reason"] == "invalid_gps_measurement"
    assert payload["nav_reset_count"] == 7
    assert payload["nav_failed_ticks"] == 42
    assert payload["bridge_schema_version"] == 3
    assert payload["phase_start_time_s"] == pytest.approx(1.2)
    assert payload["phase_epoch"] == 4
    assert payload["phase_transition_reason"] == "navigation_failure"
    assert payload["phase_transition_reason_code"] == 21
    assert payload["burnout_evidence"] == "scheduled_time_and_acceleration"
    assert payload["burnout_evidence_code"] == 2
    assert payload["burnout_accel_body_x_m_s2"] == pytest.approx(4.9)
    assert payload["burnout_threshold_m_s2"] == pytest.approx(9.80665)
    # Held/invalid kinematics are explicitly unavailable, not restamped.
    assert payload["alt"] is None
    assert payload["speed"] is None
    assert payload["pitch"] is None

    detail = client.get(
        f"/api/gcs/flights/{flight_id}", headers=_headers(token)
    ).json()
    assert detail["lastTelemetry"] == payload

    archived = client.get(
        f"/api/gcs/flights/{flight_id}/telemetry-log", headers=_headers(token)
    ).json()["frames"]
    assert len(archived) == 1
    assert archived[0]["source"] == "hardware"
    assert archived[0]["nav_health"] == "failed"
    assert archived[0]["nav_failure_reason"] == "invalid_gps_measurement"
    assert archived[0]["nav_reset_count"] == 7
    assert archived[0]["nav_failed_ticks"] == 42
    assert archived[0]["board_sample_time_us"] == 1_250_000
    assert archived[0]["phase_epoch"] == 4
    assert archived[0]["phase_transition_reason"] == "navigation_failure"
    assert archived[0]["burnout_evidence"] == "scheduled_time_and_acceleration"

    duplicate = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=wire,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert duplicate.status_code == 409
    assert "diagnostic identity must change" in duplicate.json()["detail"]
    assert flight_state.REGISTRY.get(flight_id).sample_count == 1

    regressed_epoch = bridge_v1.NavStateFrame(
        sample_time_us=1_270_000,
        nav_health=3,
        failure_reason=9,
        state_valid=False,
        flight_phase=255,
        reset_count=7,
        nav_failed_ticks=43,
        phase_start_time_us=1_200_000,
        phase_epoch=3,
        phase_transition_reason=21,
        burnout_evidence=2,
        burnout_accel_body_x_m_s2=4.9,
        burnout_threshold_m_s2=9.80665,
    )
    rejected_epoch = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=bridge_v1.encode_nav_state(regressed_epoch),
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert rejected_epoch.status_code == 409
    assert "phase_epoch must not regress" in rejected_epoch.json()["detail"]

    changed_same_epoch = bridge_v1.NavStateFrame(
        sample_time_us=1_280_000,
        nav_health=3,
        failure_reason=9,
        state_valid=False,
        flight_phase=255,
        reset_count=7,
        nav_failed_ticks=44,
        phase_start_time_us=1_210_000,
        phase_epoch=4,
        phase_transition_reason=21,
        burnout_evidence=2,
        burnout_accel_body_x_m_s2=4.9,
        burnout_threshold_m_s2=9.80665,
    )
    rejected_identity = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=bridge_v1.encode_nav_state(changed_same_epoch),
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert rejected_identity.status_code == 409
    assert "phase identity changed" in rejected_identity.json()["detail"]
    assert flight_state.REGISTRY.get(flight_id).sample_count == 1


def test_equal_time_navigation_failure_edge_reaches_operator_once(
    client: TestClient,
) -> None:
    token = _login(client)
    flight_id = _new_flight(client, token)
    healthy = bridge_v1.NavStateFrame(
        sample_time_us=1_500_000,
        pos_n_m=10.0,
        pos_d_m=-20.0,
        q_w=1.0,
        nav_health=1,
        failure_reason=0,
        state_valid=True,
        flight_phase=4,
        reset_count=3,
        phase_epoch=2,
        phase_transition_reason=6,
    )
    failed = bridge_v1.NavStateFrame(
        sample_time_us=1_500_000,
        nav_health=3,
        failure_reason=9,
        state_valid=False,
        flight_phase=4,
        reset_count=3,
        nav_failed_ticks=1,
        phase_epoch=2,
        phase_transition_reason=6,
    )

    first = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=bridge_v1.encode_nav_state(healthy),
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    edge_wire = bridge_v1.encode_nav_state(failed)
    edge = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=edge_wire,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    repeated_edge = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=edge_wire,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )

    assert first.status_code == 200
    assert edge.status_code == 200
    assert repeated_edge.status_code == 409
    flight = flight_state.REGISTRY.get(flight_id)
    assert flight.sample_count == 2
    assert flight.last_telemetry is not None
    assert flight.last_telemetry["nav_health"] == "failed"
    assert flight.last_telemetry["nav_state_valid"] is False
    assert flight.last_telemetry["phase"] == "powered_ascent"


def test_board_nav_batch_is_bounded_ordered_and_health_coherent(
    client: TestClient,
) -> None:
    token = _login(client)
    flight_id = _new_flight(client, token)
    frames = [
        bridge_v1.NavStateFrame(
            sample_time_us=sample_time_us,
            pos_d_m=-10.0 * index,
            q_w=1.0,
            nav_health=1,
            failure_reason=0,
            state_valid=True,
            flight_phase=1,
        )
        for index, sample_time_us in enumerate((2_000_000, 2_020_000), 1)
    ]
    wire = b"".join(bridge_v1.encode_nav_state(frame) for frame in frames)
    response = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=wire,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["acceptedFrames"] == 2
    assert response.json()["sampleTimeUs"] == 2_020_000
    assert flight_state.REGISTRY.get(flight_id).sample_count == 2

    incoherent = bridge_v1.encode_nav_state(
        bridge_v1.NavStateFrame(
            sample_time_us=2_040_000,
            nav_health=0,
            failure_reason=0,
            state_valid=True,
        )
    )
    rejected = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=incoherent,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert rejected.status_code == 422
    assert "requires state_valid=False" in rejected.json()["detail"]
    assert flight_state.REGISTRY.get(flight_id).sample_count == 2

    oversized = wire[:bridge_v1.NAV_STATE_BYTES] * 11
    rejected = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=oversized,
        headers={**_headers(token), "Content-Type": "application/octet-stream"},
    )
    assert rejected.status_code == 413
    assert flight_state.REGISTRY.get(flight_id).sample_count == 2

    wrong_media = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=wire[:bridge_v1.NAV_STATE_BYTES],
        headers={**_headers(token), "Content-Type": "application/json"},
    )
    assert wrong_media.status_code == 415

    viewer_token = _login(client, "view")
    unauthorized = client.post(
        f"/api/gcs/flights/{flight_id}/board-telemetry",
        content=wire[:bridge_v1.NAV_STATE_BYTES],
        headers={
            **_headers(viewer_token),
            "Content-Type": "application/octet-stream",
        },
    )
    assert unauthorized.status_code == 403


def test_json_ingest_cannot_self_attest_as_hardware(client: TestClient) -> None:
    token = _login(client)
    flight_id = _new_flight(client, token)
    response = client.post(
        f"/api/gcs/flights/{flight_id}/telemetry",
        json={"t": 1.0, "source": "hardware", "mock": False},
        headers=_headers(token),
    )
    assert response.status_code == 422
    assert "cannot attest" in response.json()["detail"]


def test_live_ingest_preserves_truth_through_ws_detail_and_archive(
    client: TestClient,
) -> None:
    token = _login(client)
    flight_id = _new_flight(client, token)
    subscriber = flight_state.REGISTRY.subscribe(flight_id)
    payload = {
        "t": 2.5,
        "alt": 775.0,
        "speed": 411.0,
        "mach": 1.412,
        "speed_of_sound": 291.08,
        "omega_body": [0.12, -0.34, 0.56],
        "fin_deflections": [0.015, -0.025, 0.035, -0.045],
        "mock": True,
    }

    response = client.post(
        f"/api/gcs/flights/{flight_id}/telemetry",
        json=payload,
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text

    broadcast = subscriber.get_nowait()
    assert broadcast == {
        "type": "telemetry",
        "data": {**TelemetryFrame(**payload).model_dump()},
    }

    detail = client.get(
        f"/api/gcs/flights/{flight_id}",
        headers=_headers(token),
    ).json()
    assert detail["lastTelemetry"]["mach"] == payload["mach"]
    assert detail["lastTelemetry"]["omega_body"] == payload["omega_body"]
    assert detail["lastTelemetry"]["fin_deflections"] == payload["fin_deflections"]
    assert detail["lastTelemetry"]["mock"] is True

    replay = client.get(
        f"/api/gcs/flights/{flight_id}/telemetry-log",
        headers=_headers(token),
    )
    assert replay.status_code == 200, replay.text
    archived = replay.json()["frames"][0]
    assert archived["mach"] == payload["mach"]
    assert archived["speed_of_sound"] == payload["speed_of_sound"]
    assert archived["omega_body"] == payload["omega_body"]
    assert archived["fin_deflections"] == payload["fin_deflections"]
    assert archived["mock"] is True

    csv_path = Path(os.environ["JIHAD_FLIGHTS_DIR"]) / flight_id / "black_box.csv"
    with csv_path.open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["omega_body"] == "[0.12,-0.34,0.56]"
    assert row["fin_deflections"] == "[0.015,-0.025,0.035,-0.045]"
    assert json.loads(row["omega_body"]) == payload["omega_body"]


def test_legacy_archive_upgrade_keeps_new_vector_cells_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    flight_id = "legacy-flight"
    flight_dir = tmp_path / flight_id
    flight_dir.mkdir()
    csv_path = flight_dir / "black_box.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["t", "alt", "speed", "phase"])
        writer.writerow([0.0, 0.0, 0.0, "boost"])

    BlackBoxWriter(flight_id)

    with csv_path.open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["omega_body"] == ""
    assert row["fin_deflections"] == ""
    assert row["mach"] == ""

    frames = _load_frames_for(flight_id)
    assert "omega_body" not in frames[0]
    assert "fin_deflections" not in frames[0]
    assert "mach" not in frames[0]


def test_replay_rejects_malformed_vector_cells(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    flight_id = "malformed-flight"
    writer = BlackBoxWriter(flight_id)
    row = {key: "" for key in writer.HEADERS}
    row.update({
        "t": "0",
        "alt": "0",
        "speed": "0",
        "omega_body": "[0.1,0.2]",
        "fin_deflections": "[0,0,0,0]",
    })
    with writer.csv_path.open("a", newline="", encoding="utf-8") as stream:
        csv.DictWriter(stream, fieldnames=writer.HEADERS).writerow(row)

    with pytest.raises(HTTPException, match="exactly three"):
        _load_frames_for(flight_id)


def test_real_flight_upload_preserves_vector_truth(client: TestClient) -> None:
    token = _login(client)
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([
        "t",
        "alt",
        "speed",
        "mach",
        "speed_of_sound",
        "omega_body",
        "fin_deflections",
        "mock",
    ])
    writer.writerow([
        1.25,
        950.0,
        399.0,
        1.321,
        302.044,
        "[0.21,-0.32,0.43]",
        "[0.011,-0.022,0.033,-0.044]",
        "false",
    ])

    response = client.post(
        "/api/gcs/flights/upload",
        files={"file": ("flight.csv", stream.getvalue(), "text/csv")},
        data={"rocketId": "upload-vehicle", "missionName": "truth upload"},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["uploadSamples"] == 1
    flight_id = response.json()["flightId"]

    detail = client.get(
        f"/api/gcs/flights/{flight_id}",
        headers=_headers(token),
    ).json()
    assert detail["lastTelemetry"]["mach"] == 1.321
    assert detail["lastTelemetry"]["omega_body"] == [0.21, -0.32, 0.43]
    assert detail["lastTelemetry"]["fin_deflections"] == [
        0.011,
        -0.022,
        0.033,
        -0.044,
    ]
    assert detail["lastTelemetry"]["mock"] is False


def test_real_flight_upload_rejects_malformed_vectors_before_creating_flight(
    client: TestClient,
) -> None:
    token = _login(client)
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["t", "alt", "speed", "omega_body"])
    writer.writerow([0.0, 0.0, 0.0, "[0.1,0.2]"])

    response = client.post(
        "/api/gcs/flights/upload",
        files={"file": ("malformed.csv", stream.getvalue(), "text/csv")},
        data={"rocketId": "upload-vehicle", "missionName": "bad truth upload"},
        headers=_headers(token),
    )

    assert response.status_code == 400
    assert "exactly three" in response.json()["detail"]
    assert flight_state.REGISTRY.list() == []
