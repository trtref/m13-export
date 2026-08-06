"""Rule #66 durability tests for the signed GNC authority store."""
from __future__ import annotations

import json

import pytest

from m13_py.server import gnc


@pytest.fixture()
def isolated_store(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setattr(gnc, "_DB_PATH", tmp_path / "gnc.db")
    gnc._reset_gnc_store_for_tests()
    yield
    gnc._reset_gnc_store_for_tests()


def test_gnc_record_survives_simulated_restart(isolated_store) -> None:
    created = gnc.create_gnc_draft(
        {"control": {"backend": "pid-cascade"}}, actor="operator"
    )

    gnc._simulate_restart_for_tests()

    restored = gnc.get_gnc_draft(created.id)
    assert restored.model_dump(mode="json") == created.model_dump(mode="json")


def test_first_boot_replays_empty_store(isolated_store) -> None:
    gnc._simulate_restart_for_tests()
    assert gnc._GNC_STORE == {}


def test_corrupt_json_row_raises_on_restart(isolated_store) -> None:
    gnc._ensure_db()
    with gnc._db_conn() as conn:
        conn.execute(
            "INSERT INTO gnc_records(id, data, updated_at) VALUES (?, ?, ?)",
            ("broken", "not-json", "2026-08-05T00:00:00Z"),
        )

    with pytest.raises(gnc.GncRecordCorruptError):
        gnc._simulate_restart_for_tests()


def test_row_id_mismatch_raises_on_restart(isolated_store) -> None:
    gnc._ensure_db()
    payload = gnc.GncRecord(
        id="embedded-id", owner_actor="operator", draft={}
    ).model_dump(mode="json", by_alias=True)
    with gnc._db_conn() as conn:
        conn.execute(
            "INSERT INTO gnc_records(id, data, updated_at) VALUES (?, ?, ?)",
            (
                "row-id",
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
                "2026-08-05T00:00:00Z",
            ),
        )

    with pytest.raises(gnc.GncRecordCorruptError):
        gnc._simulate_restart_for_tests()
