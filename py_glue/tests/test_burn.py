"""Archive and containment contract for the retired Stage-8 Burn service."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from m13_py.server import burn


@pytest.fixture()
def archive(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setattr(burn, "_BURN_DB_PATH", tmp_path / "burns.db")
    monkeypatch.setattr(burn, "_BURN_DB_INITIALIZED", False)
    burn._reset_for_tests()
    return burn


def _assert_contained(exc: HTTPException, operation: str) -> None:
    assert exc.status_code == 409
    assert exc.detail["reason"] == "flight_execution_v2_contained"
    assert exc.detail["operation"] == operation


def test_retired_producer_types_and_workers_are_absent() -> None:
    for name in (
        "BurnTarget",
        "BurnHardwareConfigurationPin",
        "BuildRequest",
        "SignRequest",
        "UploadRequest",
        "BurnManifest",
        "BurnRecord",
        "_BuildJob",
        "_BuildRegistry",
        "_run_build",
        "_run_real_build",
    ):
        assert not hasattr(burn, name), name


@pytest.mark.parametrize(
    ("call", "operation"),
    [
        (lambda: burn.post_build(actor="engineer"), "build"),
        (lambda: burn.post_sign(actor="operator"), "burn_sign"),
        (lambda: burn.post_upload(actor="operator"), "upload"),
    ],
)
def test_retired_mutations_are_stable_body_free_tombstones(call, operation) -> None:
    with pytest.raises(HTTPException) as refusal:
        asyncio.run(call())
    _assert_contained(refusal.value, operation)


def test_historical_records_remain_readable_and_sorted(archive) -> None:
    archive._seed_historical_record_for_tests(
        {"id": "older", "finished_at": "2026-08-01T00:00:00Z"}
    )
    archive._seed_historical_record_for_tests(
        {"id": "newer", "finished_at": "2026-08-02T00:00:00Z"}
    )

    listed = asyncio.run(archive.list_builds(actor="operator"))["builds"]
    assert [row["id"] for row in listed] == ["newer", "older"]
    assert asyncio.run(archive.get_build("older", actor="operator"))["id"] == "older"


def test_archive_survives_process_restart(archive) -> None:
    archive._seed_historical_record_for_tests({"id": "durable", "status": "signed"})
    archive._simulate_restart_for_tests()
    assert archive._get_historical_build("durable")["status"] == "signed"


def test_archive_corruption_fails_loud(archive) -> None:
    with archive._db_conn() as conn:
        conn.execute(
            "INSERT INTO burns(id,data,updated_at) VALUES(?,?,?)",
            ("broken", "not-json", "2026-08-05T00:00:00Z"),
        )

    with pytest.raises(burn.BurnRecordCorruptError, match="broken"):
        archive._load_all_burn_records()
