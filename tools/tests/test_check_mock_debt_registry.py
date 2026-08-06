"""Rule #7/#62 tests for the sharded MOCK_DEBT registry gate."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from tools import check_mock_debt_registry as gate
from tools import migrate_mock_debt_v1_to_v2 as migration
from tools.mock_debt_registry import MockDebtRegistryError, load_mock_debt


def _entry(entry_id: str, *, status: str = "open", kind: str = "deferred_feature"):
    entry = {
        "id": entry_id,
        "kind": kind,
        "status": status,
        "owner": "test owner",
        "remove_by_session": "J-TEST-CLOSE",
        "blocker": "test blocker",
        "rationale": "test rationale",
        "location": "tools/example.py",
    }
    if status.lower() == "closed":
        entry["closed_in_session"] = "J-TEST-CLOSED"
    return entry


def _materialise(tmp_path: Path, entries: list[dict]) -> Path:
    system = tmp_path / "docs" / "system"
    system.mkdir(parents=True)
    source = system / "legacy.yaml"
    source.write_text(
        yaml.safe_dump(
            {"schema_version": 1, "entries": entries},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    migration.write_outputs(source, system / "mock_debt")
    manifest = system / "MOCK_DEBT.yaml"
    data = load_mock_debt(manifest, include_archive=True)
    summary = system / data["summary"]
    summary.write_text(gate.render_summary_markdown(data), encoding="utf-8")
    return manifest


def _rewrite_shard_and_manifest(
    manifest_path: Path,
    relative_path: str,
    mutate,
) -> None:
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    declaration = next(
        item
        for key in ("active_shards", "archive_shards")
        for item in manifest[key]
        if item["path"] == relative_path
    )
    shard_path = manifest_path.parent / relative_path
    shard = yaml.safe_load(shard_path.read_text(encoding="utf-8"))
    mutate(shard)
    raw = yaml.safe_dump(
        shard,
        allow_unicode=True,
        sort_keys=False,
        width=100,
    ).encode("utf-8")
    shard_path.write_bytes(raw)
    declaration["entry_count"] = len(shard["entries"])
    declaration["byte_count"] = len(raw)
    declaration["sha256"] = hashlib.sha256(raw).hexdigest()
    manifest_path.write_text(
        yaml.safe_dump(
            manifest,
            allow_unicode=True,
            sort_keys=False,
            width=100,
        ),
        encoding="utf-8",
    )


def test_positive_migration_separates_active_and_archive(tmp_path):
    manifest = _materialise(
        tmp_path,
        [_entry("active-one"), _entry("closed-one", status="closed")],
    )
    data = load_mock_debt(manifest, include_archive=True)
    assert [entry["id"] for entry in data["active_entries"]] == ["active-one"]
    assert [entry["id"] for entry in data["archive_entries"]] == ["closed-one"]
    assert gate.audit(manifest)["issues"] == []


def test_negative_unknown_duplicate_id_fails_migration(tmp_path):
    source = tmp_path / "legacy.yaml"
    source.write_text(
        yaml.safe_dump(
            {"schema_version": 1, "entries": [_entry("same"), _entry("same")]}
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no reviewed resolution"):
        migration.build_outputs(source)


def test_positive_reviewed_duplicate_is_renamed_without_data_loss(tmp_path):
    entries = [
        _entry("packed-blob-on-board-parser-pending", status="closed"),
        _entry("packed-blob-on-board-parser-pending"),
    ]
    manifest = _materialise(tmp_path, entries)
    data = load_mock_debt(manifest, include_archive=True)
    ids = {entry["id"] for entry in data["entries"]}
    assert ids == {
        "packed-blob-on-board-parser-pending",
        "packed-blob-on-board-parser-pending--duplicate-retired-20260628",
    }


def test_edge_missing_legacy_fields_are_made_explicit(tmp_path):
    manifest = _materialise(tmp_path, [{"id": "legacy-minimal"}])
    entry = load_mock_debt(manifest)["entries"][0]
    assert entry["migration_incomplete_fields"] == [
        "blocker",
        "kind",
        "owner",
        "rationale",
        "remove_by_session",
    ]
    assert entry["kind"] == "unspecified_legacy"
    assert entry["remove_by_session"] == "J-MOCK-DEBT-V2-LEGACY-COMPLETION"


def test_negative_tampered_shard_digest_fails_closed(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    shard = manifest.parent / data["active_shards"][0]["path"]
    shard.write_text(shard.read_text(encoding="utf-8") + "# tamper\n", encoding="utf-8")
    with pytest.raises(MockDebtRegistryError, match="digest mismatch"):
        load_mock_debt(manifest)


def test_negative_duplicate_identity_across_shards_is_rejected(tmp_path):
    manifest = _materialise(
        tmp_path,
        [_entry("active-one"), _entry("closed-one", status="closed")],
    )
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    archive_path = data["archive_shards"][0]["path"]

    def duplicate(shard):
        duplicate_entry = dict(shard["entries"][0])
        duplicate_entry["id"] = "active-one"
        shard["entries"].append(duplicate_entry)
        shard["entries"].sort(key=lambda item: item["id"])

    _rewrite_shard_and_manifest(manifest, archive_path, duplicate)
    result = gate.audit(manifest, check_summary=False)
    assert any(issue["code"] == "duplicate_entry_id" for issue in result["issues"])


def test_negative_unknown_kind_is_rejected_even_with_valid_hash(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    active_path = data["active_shards"][0]["path"]
    _rewrite_shard_and_manifest(
        manifest,
        active_path,
        lambda shard: shard["entries"][0].update(kind="invented_free_form_kind"),
    )
    result = gate.audit(manifest, check_summary=False)
    assert any(issue["code"] == "unknown_kind" for issue in result["issues"])


def test_negative_legacy_alias_is_rejected_inside_shard(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    active_path = data["active_shards"][0]["path"]
    _rewrite_shard_and_manifest(
        manifest,
        active_path,
        lambda shard: shard["entries"][0].update(remove_session="J-LEGACY"),
    )
    result = gate.audit(manifest, check_summary=False)
    assert any(issue["code"] == "forbidden_entry_key" for issue in result["issues"])


def test_negative_direct_manifest_consumer_is_rejected(tmp_path):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    (tools_dir / "bad_consumer.py").write_text(
        "from pathlib import Path\n"
        "mock_debt_path = Path('docs/system/MOCK_DEBT.yaml')\n"
        "payload = mock_debt_path.read_text()\n",
        encoding="utf-8",
    )
    issues = gate.audit_direct_consumers(tmp_path)
    assert any(issue["code"] == "direct_consumer_bypass" for issue in issues)


def test_edge_shard_size_limit_is_enforced(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    data["limits"]["max_shard_bytes"] = 1
    manifest.write_text(
        yaml.safe_dump(data, sort_keys=False),
        encoding="utf-8",
    )
    result = gate.audit(manifest, check_summary=False)
    assert any(issue["code"] == "shard_too_large" for issue in result["issues"])


def test_edge_total_registry_size_limit_is_enforced(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    data["limits"]["max_total_registry_bytes"] = 1
    manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    result = gate.audit(manifest, check_summary=False)
    assert any(
        issue["code"] == "total_registry_size_exceeded"
        for issue in result["issues"]
    )


def test_negative_stale_summary_is_rejected(tmp_path):
    manifest = _materialise(tmp_path, [_entry("active-one")])
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    summary = manifest.parent / data["summary"]
    summary.write_text("stale\n", encoding="utf-8")
    result = gate.audit(manifest)
    assert any(issue["code"] == "summary_stale" for issue in result["issues"])


def test_smoke_live_repository_registry_passes():
    result = gate.audit()
    assert result["issues"] == []
    assert result["counts"]["active_entries"] <= 300
    assert result["counts"]["unique_ids"] == (
        result["counts"]["active_entries"] + result["counts"]["archive_entries"]
    )
