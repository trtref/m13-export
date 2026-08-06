"""Tests for count-ceiling → exact-identity local-ratchet migration."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import exact_identity_ratchet as exact  # noqa: E402
import migrate_local_ratchets_v1_to_v2 as migration  # noqa: E402


def _spec(tmp_path: Path) -> migration.MigrationSpec:
    return migration.MigrationSpec(
        path=tmp_path / "baseline.yaml",
        ceiling_key="count_ceiling",
        ratchet_id="test_ratchet",
        source="test/source",
        collect_identities=lambda: (),
    )


def test_migration_builds_valid_exact_document(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    previous = {
        "schema_version": 1,
        "count_ceiling": 5,
        "history": [{"baseline": 5}],
    }
    document = migration.migrate_document(
        previous,
        spec=spec,
        identities=["beta", "alpha", "alpha"],
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-MIGRATION",
    )
    assert exact.validate_document(
        document,
        ratchet_id=spec.ratchet_id,
        source=spec.source,
    ) == []
    assert document["baseline"]["identities"] == ["alpha", "beta"]
    assert document["baseline"]["count"] == 2


def test_migration_preserves_v1_ceiling_and_document_digest(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    previous = {"schema_version": 1, "count_ceiling": 7, "history": []}
    document = migration.migrate_document(
        previous,
        spec=spec,
        identities=["alpha"],
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-MIGRATION",
    )
    assert document["legacy_v1"]["ceiling"] == 7
    assert document["legacy_v1"]["document_sha256"] == exact.document_sha256(
        previous
    )


def test_migration_rejects_non_v1_input(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    with pytest.raises(ValueError, match="schema_version 1"):
        migration.migrate_document(
            {"schema_version": 2, "count_ceiling": 1},
            spec=spec,
            identities=[],
            recorded_at="2026-07-31",
            recorded_in_session="J-TEST-MIGRATION",
        )


def test_migration_rejects_missing_ceiling(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    with pytest.raises(ValueError, match="count_ceiling"):
        migration.migrate_document(
            {"schema_version": 1},
            spec=spec,
            identities=[],
            recorded_at="2026-07-31",
            recorded_in_session="J-TEST-MIGRATION",
        )


def test_v1_transition_cannot_absorb_new_identity(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    previous = {"schema_version": 1, "count_ceiling": 2, "history": []}
    document = migration.migrate_document(
        previous,
        spec=spec,
        identities=["legacy", "new"],
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-MIGRATION",
    )
    issues = exact.validate_v1_migration(
        previous,
        document,
        ["legacy"],
        previous_ceiling_key=spec.ceiling_key,
        ratchet_id=spec.ratchet_id,
        source=spec.source,
    )
    assert any("may not absorb new" in issue for issue in issues)


def test_live_migrated_documents_pass_check_mode() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "migrate_local_ratchets_v1_to_v2.py"),
            "--check",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "13 identities" in proc.stdout
    assert "27 identities" in proc.stdout
