"""Historical OperationalMission archive and containment tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from m13_py.server import operational_missions as ops
from m13_py.server._package_crypto import sha256_hex


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "_DB_PATH", tmp_path / "operations.sqlite3")
    ops._reset_for_tests()


def _record(
    mission_id: str = "ops-history-1",
    *,
    status: ops.OperationalMissionStatus = "signed",
) -> ops.OperationalMissionRecord:
    now = datetime.now(timezone.utc)
    package = ops.OperationalMissionPackage(
        operational_mission_id=mission_id,
        revision=1,
        issued_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=1),
        launch_window_start=now + timedelta(hours=1),
        launch_window_end=now + timedelta(hours=2),
        mission_sequence_number=7,
        nonce="historical-nonce",
        board_uid="board-history",
        board_profile="pixhawk-6x",
        flight_release_id="release-history",
        flight_release_hash="a" * 64,
        firmware_release_hash="b" * 64,
        flight_gnc_package_hash="c" * 64,
        flight_execution_package_hash="d" * 64,
        launch_mode="ground",
        launch_site=ops.GeoPoint(lat_deg=24.0, lon_deg=46.0, alt_m=600.0),
        launch_attitude=ops.LaunchAttitude(
            pitch_deg=85.0,
            roll_deg=0.0,
            heading_deg=90.0,
        ),
        target=ops.GeoPoint(lat_deg=24.2, lon_deg=46.1, alt_m=500.0),
        waypoints=[],
        event_profile_id="historical-profile",
        events=[],
        prelaunch_constraints=ops.PrelaunchConstraints(
            minimum_gps_satellites=8,
            maximum_wind_m_s=15.0,
            geofence_radius_m=50_000.0,
        ),
        provenance=[],
    )
    return ops.OperationalMissionRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        status=status,
        created_by="historical-operator",
        updated_at=now,
        signed_at=now if status == "signed" else None,
        signed_by="historical-operator" if status == "signed" else None,
        signer_role="operations_authority" if status == "signed" else None,
        signature_b64="historical-signature" if status == "signed" else None,
        public_key_b64="historical-key" if status == "signed" else None,
    )


def _seed(record: ops.OperationalMissionRecord) -> None:
    with ops._db() as conn:
        conn.execute(
            "INSERT INTO operational_missions(id,version,data,updated_at) "
            "VALUES(?,?,?,?)",
            (
                record.package.operational_mission_id,
                record.version,
                record.model_dump_json(),
                record.updated_at.isoformat(),
            ),
        )


def test_historical_record_remains_readable_and_listed() -> None:
    record = _record()
    _seed(record)
    assert ops.get_operational_mission(record.package.operational_mission_id) == record
    assert ops.list_operational_missions() == [record]


def test_historical_record_corruption_fails_loud() -> None:
    with ops._db() as conn:
        conn.execute(
            "INSERT INTO operational_missions(id,version,data,updated_at) "
            "VALUES(?,?,?,?)",
            ("corrupt", 1, "{}", datetime.now(timezone.utc).isoformat()),
        )
    with pytest.raises(ops.OperationalMissionRecordCorruptError):
        ops.get_operational_mission("corrupt")


def test_historical_signature_integrity_can_be_verified(monkeypatch) -> None:
    record = _record()
    monkeypatch.setattr(ops, "public_key_matches_trust", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(ops, "verify_hash", lambda *_args, **_kwargs: True)
    assert ops.verify_operational_mission_record(record)
    record.payload_sha256 = "0" * 64
    assert not ops.verify_operational_mission_record(record)


def test_uncommitted_historical_record_can_be_revoked() -> None:
    record = _record()
    _seed(record)
    revoked = ops.revoke_operational_mission(
        record.package.operational_mission_id,
        ops.RevokeOperationalMissionRequest(
            expected_version=record.version,
            reason="historical authority withdrawn",
        ),
        actor="operator",
    )
    assert revoked.status == "revoked"
    assert revoked.version == 2
    assert ops.get_operational_mission(record.package.operational_mission_id) == revoked


def test_committed_historical_record_cannot_be_rewritten_as_revoked() -> None:
    record = _record(status="committed")
    _seed(record)
    with pytest.raises(HTTPException) as caught:
        ops.revoke_operational_mission(
            record.package.operational_mission_id,
            ops.RevokeOperationalMissionRequest(
                expected_version=record.version,
                reason="too late to revoke",
            ),
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "committed_mission_requires_prelaunch_abort"
