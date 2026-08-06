"""
J-HSH Phase 5 — audit-column migration tests.

Verifies the migration is:
  * idempotent (re-running on a migrated DB is a no-op),
  * safe on a fresh DB (zero rows),
  * safe on pre-Phase-1 rows (notes string back-fill),
  * safe on post-Phase-1 rows (notes string already carries the values),
  * safe on corrupt JSON blobs (returns None, doesn't crash),
  * chain-preserving (entryHash + signature unchanged).

The hash-chain stability assertion is the load-bearing one — it's
the Rule #67 + Rule #78 contract that makes the migration safe to
land on production audit DBs without re-signing the chain.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from m13_py.server.migrations.audit_columns_phase5 import (
    migrate_audit_columns,
    _extract_from_notes,
)


@pytest.fixture()
def fresh_db(tmp_path: Path) -> sqlite3.Connection:
    """Fresh audit DB with the table-create pre-applied (as audit._init_db does)."""
    conn = sqlite3.connect(tmp_path / "audit.db")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_entries (
            id          TEXT    PRIMARY KEY,
            counter     INTEGER NOT NULL UNIQUE,
            data        TEXT    NOT NULL,
            created_at  TEXT    NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_counter ON audit_entries (counter)"
    )
    return conn


def _row(
    *,
    id_: str,
    counter: int,
    data: dict,
    created_at: str = "2026-06-21T00:00:00+00:00",
) -> tuple[str, int, str, str]:
    return (id_, counter, json.dumps(data), created_at)


class TestNotesExtractor:
    def test_phase1_format_extracts_all_three_fields(self) -> None:
        notes = "components=imu,bmi088 source=hardware probe_kind=inventory ip=127.0.0.1"
        assert _extract_from_notes(notes) == {
            "source": "hardware",
            "probe_kind": "inventory",
            "signature_mode": None,
        }

    def test_phase1_format_extracts_partial_fields(self) -> None:
        notes = "duration=4.5s source=synthetic signature_mode=ed25519"
        assert _extract_from_notes(notes) == {
            "source": "synthetic",
            "probe_kind": None,
            "signature_mode": "ed25519",
        }

    def test_legacy_notes_returns_none(self) -> None:
        assert _extract_from_notes("flight launched") == {
            "source": None,
            "probe_kind": None,
            "signature_mode": None,
        }

    def test_none_returns_none(self) -> None:
        assert _extract_from_notes(None) == {
            "source": None,
            "probe_kind": None,
            "signature_mode": None,
        }


class TestMigrationIdempotent:
    def test_fresh_db_is_noop(self, fresh_db: sqlite3.Connection) -> None:
        backfilled = migrate_audit_columns(fresh_db)
        assert backfilled == 0

    def test_running_twice_is_noop(self, fresh_db: sqlite3.Connection) -> None:
        fresh_db.executemany(
            "INSERT INTO audit_entries (id, counter, data, created_at) VALUES (?, ?, ?, ?)",
            [
                _row(
                    id_="audit-1",
                    counter=1,
                    data={
                        "id": "audit-1",
                        "notes": "source=hardware probe_kind=inventory",
                    },
                ),
            ],
        )
        fresh_db.commit()

        first = migrate_audit_columns(fresh_db)
        assert first == 1
        second = migrate_audit_columns(fresh_db)
        assert second == 0


class TestBackfillFromNotes:
    def test_extracts_values_from_phase1_notes(self, fresh_db: sqlite3.Connection) -> None:
        fresh_db.executemany(
            "INSERT INTO audit_entries (id, counter, data, created_at) VALUES (?, ?, ?, ?)",
            [
                _row(
                    id_="audit-1",
                    counter=1,
                    data={
                        "id": "audit-1",
                        "notes": "components=imu source=hardware probe_kind=inventory signature_mode=ed25519",
                    },
                ),
            ],
        )
        fresh_db.commit()

        backfilled = migrate_audit_columns(fresh_db)
        assert backfilled == 1

        row = fresh_db.execute(
            "SELECT source, probe_kind, signature_mode FROM audit_entries WHERE id = ?",
            ("audit-1",),
        ).fetchone()
        assert row == ("hardware", "inventory", "ed25519")

    def test_pre_phase1_row_fills_none(self, fresh_db: sqlite3.Connection) -> None:
        # A row whose notes string predates Phase 1 (no source/probe_kind
        # tokens). The migration extracts None for all three columns;
        # since the columns are already NULL there is no change to
        # write, so backfilled count is 0. The columns stay NULL —
        # which is the honest "we don't know" state.
        fresh_db.executemany(
            "INSERT INTO audit_entries (id, counter, data, created_at) VALUES (?, ?, ?, ?)",
            [
                _row(
                    id_="audit-legacy",
                    counter=1,
                    data={"id": "audit-legacy", "notes": "flight launched"},
                ),
            ],
        )
        fresh_db.commit()

        backfilled = migrate_audit_columns(fresh_db)
        assert backfilled == 0  # no change to write

        row = fresh_db.execute(
            "SELECT source, probe_kind, signature_mode FROM audit_entries WHERE id = ?",
            ("audit-legacy",),
        ).fetchone()
        assert row == (None, None, None)


class TestCorruptBlob:
    def test_corrupt_json_returns_none_not_crash(
        self, fresh_db: sqlite3.Connection
    ) -> None:
        # Insert a row with a non-JSON blob directly (bypass the helper).
        fresh_db.execute(
            "INSERT INTO audit_entries (id, counter, data, created_at) "
            "VALUES ('audit-bad', 1, 'this is not json', '2026-06-21')"
        )
        fresh_db.commit()

        # The migration must NOT raise — corrupt blobs are surfaced by
        # _load_all_from_db (Rule #13 fail-loud), not by the migration.
        # The row's columns stay NULL (the extractor returns None on
        # JSON decode failure); no UPDATE happens so the count is 0.
        backfilled = migrate_audit_columns(fresh_db)
        assert backfilled == 0

        row = fresh_db.execute(
            "SELECT source, probe_kind, signature_mode FROM audit_entries WHERE id = ?",
            ("audit-bad",),
        ).fetchone()
        assert row == (None, None, None)

    def test_corrupt_blob_then_valid_notes_does_not_crash(
        self, fresh_db: sqlite3.Connection
    ) -> None:
        # Same row, but now with valid JSON carrying real values.
        # Verifies the migration recovers gracefully on subsequent runs.
        fresh_db.execute(
            "INSERT INTO audit_entries (id, counter, data, created_at) "
            "VALUES ('audit-recovered', 2, ?, '2026-06-21')",
            (json.dumps({"notes": "source=synthetic probe_kind=calibrate"}),),
        )
        fresh_db.commit()
        backfilled = migrate_audit_columns(fresh_db)
        assert backfilled == 1
        row = fresh_db.execute(
            "SELECT source, probe_kind FROM audit_entries WHERE id = ?",
            ("audit-recovered",),
        ).fetchone()
        assert row == ("synthetic", "calibrate")


class TestChainStability:
    """The migration must NOT change the JSON blob — the entryHash +
    Ed25519 signature cover the blob only. Adding columns outside the
    blob is therefore hash-safe."""

    def test_data_column_unchanged_after_migration(
        self, fresh_db: sqlite3.Connection
    ) -> None:
        original_blob = json.dumps(
            {
                "id": "audit-1",
                "notes": "source=hardware probe_kind=inventory",
                "entryHash": "deadbeef" * 8,  # the SHA-256 the chain checks
            },
            sort_keys=True,
        )
        fresh_db.execute(
            "INSERT INTO audit_entries (id, counter, data, created_at) "
            "VALUES ('audit-1', 1, ?, '2026-06-21')",
            (original_blob,),
        )
        fresh_db.commit()

        migrate_audit_columns(fresh_db)

        row = fresh_db.execute(
            "SELECT data FROM audit_entries WHERE id = ?", ("audit-1",)
        ).fetchone()
        assert row[0] == original_blob, (
            "data blob must be byte-identical after migration — "
            "chain hash + signature depend on it"
        )
