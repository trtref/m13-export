"""R5.13.17 — Tests for the MCAP archive storage policy.

Validates that:

  * Finalised archives are flipped to read-only (``0o444``).
  * ``sweep_expired_archives`` honours ``JIHAD_MCAP_RETENTION_DAYS``.
  * Open archives are never swept, even when older than the horizon.
  * The retention sweeper is a no-op when the env var is unset / zero.
  * ``_reset_for_tests`` restores writable mode so test cleanup works.

@req SR-MCAP-008
"""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path

import pytest

from m13_py.server import mcap_archive
from m13_py.server.mcap_archive import (
    AppendRequest,
    StartArchiveRequest,
    SchemaRecord,
    ChannelRecord,
    MessageRecord,
    append_records,
    start_archive,
    stop_archive,
    sweep_expired_archives,
)


@pytest.fixture
def archive_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated archive root for each test."""
    monkeypatch.setenv("JIHAD_MCAP_ARCHIVE_ROOT", str(tmp_path))
    mcap_archive._reset_for_tests()
    yield tmp_path
    mcap_archive._reset_for_tests()


def _make_finalised_archive(label: str = "test") -> Path:
    """Create + finalise an archive with one record. Returns its path."""
    arc = start_archive(StartArchiveRequest(label=label))
    append_records(arc.archive_id, AppendRequest(
        schemas=[SchemaRecord(schema_id=1, name="t.x", encoding="json")],
        channels=[ChannelRecord(channel_id=1, schema_id=1, topic="/x")],
        messages=[MessageRecord(channel_id=1, publish_time_ns=1, sequence=1,
                                data={"value": 1.0})],
    ))
    stop_archive(arc.archive_id)
    return arc.path


# ---------------------------------------------------------------------------
# Immutability
# ---------------------------------------------------------------------------


class TestImmutability:
    def test_archive_is_read_only_after_stop(self, archive_dir: Path) -> None:
        path = _make_finalised_archive()
        assert path.is_file()
        mode = path.stat().st_mode
        # Owner write bit must be cleared.
        assert (mode & stat.S_IWUSR) == 0, (
            f"finalised archive must be read-only, got {oct(mode & 0o777)}"
        )

    def test_open_attempt_in_append_mode_fails(self, archive_dir: Path) -> None:
        """A finalised archive can be read but never re-opened for
        append / write."""
        path = _make_finalised_archive()
        with pytest.raises((PermissionError, OSError)):
            with path.open("a", encoding="utf-8") as f:
                f.write("tampered\n")

    def test_reset_for_tests_restores_writability(
        self, archive_dir: Path,
    ) -> None:
        """Test cleanup needs to be able to delete archives — so the
        reset helper restores 0o644 before the next test starts."""
        path = _make_finalised_archive()
        assert (path.stat().st_mode & stat.S_IWUSR) == 0
        mcap_archive._reset_for_tests()
        assert (path.stat().st_mode & stat.S_IWUSR) != 0


# ---------------------------------------------------------------------------
# Retention sweep
# ---------------------------------------------------------------------------


class TestRetentionSweep:
    def test_no_op_when_env_unset(
        self, archive_dir: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        path = _make_finalised_archive()
        monkeypatch.delenv("JIHAD_MCAP_RETENTION_DAYS", raising=False)
        deleted = sweep_expired_archives()
        assert deleted == []
        assert path.exists()

    def test_no_op_when_days_zero_or_negative(
        self, archive_dir: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        path = _make_finalised_archive()
        for value in ("0", "-3", "abc"):
            monkeypatch.setenv("JIHAD_MCAP_RETENTION_DAYS", value)
            assert sweep_expired_archives() == []
            assert path.exists()

    def test_old_finalised_archive_is_swept(
        self, archive_dir: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        path = _make_finalised_archive()
        # Backdate mtime by 10 days.
        old_ts = time.time() - 10 * 86400
        # Need write bit on the parent dir + utime won't fail.
        path.chmod(0o644)
        os.utime(path, (old_ts, old_ts))
        path.chmod(0o444)

        monkeypatch.setenv("JIHAD_MCAP_RETENTION_DAYS", "7")
        deleted = sweep_expired_archives()
        assert path.stem in deleted
        assert not path.exists()

    def test_recent_finalised_archive_kept(
        self, archive_dir: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        path = _make_finalised_archive()
        # mtime is "now" by default → keep.
        monkeypatch.setenv("JIHAD_MCAP_RETENTION_DAYS", "1")
        deleted = sweep_expired_archives()
        assert deleted == []
        assert path.exists()

    def test_open_archive_never_swept(
        self, archive_dir: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Files in writable mode (= still being recorded) must stay,
        even if their mtime is older than the horizon. We simulate by
        creating a writable file directly."""
        rogue = archive_dir / "open-archive.jsonl"
        rogue.write_text('{"type": "header"}\n')
        rogue.chmod(0o644)
        old = time.time() - 100 * 86400
        os.utime(rogue, (old, old))

        monkeypatch.setenv("JIHAD_MCAP_RETENTION_DAYS", "1")
        deleted = sweep_expired_archives()
        assert deleted == []
        assert rogue.exists(), "open archive must not be swept"
