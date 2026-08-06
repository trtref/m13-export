"""Tests for Rule #11's deterministic current-session rotation tool."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import archive_pending_session as archive_tool  # noqa: E402
import check_session_record_location as contract  # noqa: E402


def _tree(tmp_path: Path, record: str) -> tuple[Path, Path]:
    archive_dir = tmp_path / contract.ARCHIVE_DIR_REL
    archive_dir.mkdir(parents=True)
    pending = tmp_path / contract.PENDING_REL
    pending.write_text(
        "# Active\n\n"
        f"{contract.AUTHORITY_MARKER}\n\n"
        f"{contract.CURRENT_RECORD_BEGIN}\n"
        f"{record}\n"
        f"{contract.CURRENT_RECORD_END}\n",
        encoding="utf-8",
    )
    index = tmp_path / contract.ARCHIVE_INDEX_REL
    index.write_text(
        "# Archive\n\n"
        f"{contract.ARCHIVE_INDEX_MARKER}\n\n"
        "## Archives\n\n"
        "## Rotation\n",
        encoding="utf-8",
    )
    return pending, index


def test_rotate_creates_hashed_archive_and_clears_record(tmp_path: Path) -> None:
    pending, index = _tree(
        tmp_path,
        "### J-EXAMPLE — 2026-07-30 — CLOSED\n\n- tests: 7/7 PASS",
    )
    archived = archive_tool.rotate(tmp_path)
    payload = archived.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()

    assert archived.name == "2026-07-30_J-EXAMPLE.md"
    assert f"sha256={digest}" in index.read_text(encoding="utf-8")
    active_text = pending.read_text(encoding="utf-8")
    assert "J-EXAMPLE" not in active_text
    assert contract.CURRENT_RECORD_BEGIN in active_text
    assert contract.CURRENT_RECORD_END in active_text


def test_rotate_rejects_empty_record(tmp_path: Path) -> None:
    _tree(tmp_path, "")
    with pytest.raises(archive_tool.ArchiveError, match="empty"):
        archive_tool.rotate(tmp_path)


def test_rotate_rejects_noncanonical_heading(tmp_path: Path) -> None:
    _tree(tmp_path, "### informal closure")
    with pytest.raises(archive_tool.ArchiveError, match="record heading"):
        archive_tool.rotate(tmp_path)


def test_rotate_never_overwrites_existing_archive(tmp_path: Path) -> None:
    _tree(tmp_path, "### J-EXAMPLE — 2026-07-30 — CLOSED")
    target = (
        tmp_path
        / contract.ARCHIVE_DIR_REL
        / "2026-07-30_J-EXAMPLE.md"
    )
    target.write_text("pre-existing evidence\n", encoding="utf-8")
    with pytest.raises(archive_tool.ArchiveError, match="different content"):
        archive_tool.rotate(tmp_path)
    assert target.read_text(encoding="utf-8") == "pre-existing evidence\n"


def test_rotate_preserves_source_when_index_is_invalid(tmp_path: Path) -> None:
    pending, index = _tree(
        tmp_path,
        "### J-EXAMPLE — 2026-07-30 — CLOSED",
    )
    before = pending.read_bytes()
    index.write_text("# missing marker\n\n## Rotation\n", encoding="utf-8")
    with pytest.raises(archive_tool.ArchiveError, match="index marker"):
        archive_tool.rotate(tmp_path)
    assert pending.read_bytes() == before


def test_second_rotation_of_same_identity_fails_without_data_loss(
    tmp_path: Path,
) -> None:
    pending, _ = _tree(
        tmp_path,
        "### J-EXAMPLE — 2026-07-30 — CLOSED",
    )
    archive_tool.rotate(tmp_path)
    text = pending.read_text(encoding="utf-8")
    pending.write_text(
        text.replace(
            contract.CURRENT_RECORD_END,
            "### J-EXAMPLE — 2026-07-30 — CLOSED\n"
            f"{contract.CURRENT_RECORD_END}",
        ),
        encoding="utf-8",
    )
    before = pending.read_bytes()
    with pytest.raises(archive_tool.ArchiveError, match="already archived"):
        archive_tool.rotate(tmp_path)
    assert pending.read_bytes() == before
