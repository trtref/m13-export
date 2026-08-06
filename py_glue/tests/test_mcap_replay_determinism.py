"""J-R5.13.12 — MCAP archive replay determinism regression suite.

Closes the last R5.13 software-only deferred row by proving the
recorder is byte-deterministic under round-trip. Every test in this
suite drives ``mcap_archive.replay_archive(...)`` against a freshly
recorded archive and asserts that the destination's on-disk bytes
are SHA-256 identical to the source.

Why this matters
----------------

The recorder writes records via ``json.dumps(rec, separators=(',',':')) + '\\n'``.
Any divergence — a wall-clock leakage in ``created_at``, a non-canonical
separator, a re-ordered record, a missing footer — is caught by these
tests because the SHA-256 changes. The 10 cases cover the full surface:

* ``empty`` / ``single`` / ``multi`` / ``mdb`` / ``large`` archive shapes
* ``idempotence`` (replay of replay is identical)
* ``ordering`` (interleaved channels round-trip)
* ``tampered_byte`` (regression breakage detected)
* ``separator_drift`` (default ``json.dumps`` separators break the contract)
* ``error_handling`` (open / missing / non-finalised / path-traversal)

@req SR-MCAP-REPLAY-001
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "m13_py"))

from fastapi import HTTPException  # noqa: E402

from m13_py.server import mcap_archive  # noqa: E402
from m13_py.server.mcap_archive import (  # noqa: E402
    AppendRequest,
    ChannelRecord,
    MessageRecord,
    SchemaRecord,
    StartArchiveRequest,
    append_records,
    replay_archive,
    start_archive,
    stop_archive,
)


# ---------------------------------------------------------------------------
# Fixture — isolated archive root per test
# ---------------------------------------------------------------------------


@pytest.fixture()
def archive_env(tmp_path):
    """Point the MCAP archive subsystem at an empty, isolated dir."""
    prev_root = os.environ.get(mcap_archive._ENV_ROOT)
    os.environ[mcap_archive._ENV_ROOT] = str(tmp_path)
    try:
        mcap_archive._reset_for_tests(tmp_path)
        yield tmp_path
    finally:
        mcap_archive._reset_for_tests(tmp_path)
        if prev_root is None:
            os.environ.pop(mcap_archive._ENV_ROOT, None)
        else:
            os.environ[mcap_archive._ENV_ROOT] = prev_root


# ---------------------------------------------------------------------------
# Helpers — build canonical archive shapes for the tests
# ---------------------------------------------------------------------------


def _record_archive(
    *,
    label: str = "replay-test",
    schemas: List[Dict[str, Any]] | None = None,
    channels: List[Dict[str, Any]] | None = None,
    messages: List[Dict[str, Any]] | None = None,
) -> str:
    """Record one archive end-to-end and return its archive_id."""
    arc = start_archive(StartArchiveRequest(label=label))
    body = AppendRequest(
        schemas=[SchemaRecord(**s) for s in (schemas or [])],
        channels=[ChannelRecord(**c) for c in (channels or [])],
        messages=[MessageRecord(**m) for m in (messages or [])],
    )
    if schemas or channels or messages:
        append_records(arc.archive_id, body)
    stop_archive(arc.archive_id)
    return arc.archive_id


def _sha256_of(archive_id: str) -> Tuple[str, int]:
    """SHA-256 + size of an archive's on-disk bytes."""
    path = mcap_archive._archive_path(archive_id)
    return mcap_archive._hash_archive_path(path)


def _path_of(archive_id: str) -> Path:
    return mcap_archive._archive_path(archive_id)


# ---------------------------------------------------------------------------
# Test 1 — empty archive (header + footer only)
# ---------------------------------------------------------------------------


def test_empty_archive_replay_is_byte_identical(archive_env) -> None:
    """An archive with no schemas/channels/messages still has a header
    + footer; replay must reproduce both verbatim."""
    aid = _record_archive(label="empty")
    src_sha, src_size = _sha256_of(aid)

    result = replay_archive(aid)

    assert result.byte_identical, (
        f"empty archive byte mismatch: "
        f"src={result.source_sha256}, dst={result.dest_sha256}"
    )
    assert result.source_sha256 == src_sha
    assert result.bytes_compared == src_size
    assert result.record_count == 2  # header + footer
    dst_sha, dst_size = _sha256_of(result.dest_archive_id)
    assert dst_sha == src_sha
    assert dst_size == src_size


# ---------------------------------------------------------------------------
# Test 2 — single schema, single channel, single message
# ---------------------------------------------------------------------------


def test_single_schema_channel_message_replay(archive_env) -> None:
    """The smallest non-empty archive — one of each record type."""
    aid = _record_archive(
        label="minimal",
        schemas=[{"schema_id": 1, "name": "S", "encoding": "json"}],
        channels=[{"channel_id": 1, "schema_id": 1, "topic": "/t"}],
        messages=[{
            "channel_id": 1,
            "publish_time_ns": 1_000,
            "log_time_ns": 1_000,
            "sequence": 0,
            "data": {"x": 42},
        }],
    )

    result = replay_archive(aid)

    assert result.byte_identical
    assert result.record_count == 5  # header + schema + channel + msg + footer


# ---------------------------------------------------------------------------
# Test 3 — multi-schema, multi-channel, interleaved messages
# ---------------------------------------------------------------------------


def test_multi_schema_multi_channel_replay(archive_env) -> None:
    """Multiple schemas + channels + messages on different channels —
    on-disk record order must be preserved exactly."""
    schemas = [
        {"schema_id": 1, "name": "Pos", "encoding": "json"},
        {"schema_id": 2, "name": "Vel", "encoding": "json"},
        {"schema_id": 3, "name": "Att", "encoding": "json"},
    ]
    channels = [
        {"channel_id": 1, "schema_id": 1, "topic": "/pos"},
        {"channel_id": 2, "schema_id": 2, "topic": "/vel"},
        {"channel_id": 3, "schema_id": 3, "topic": "/att"},
    ]
    messages = [
        {"channel_id": 1, "publish_time_ns": 1_000_000,
         "log_time_ns": 1_000_000, "sequence": 0,
         "data": {"x": 1.0, "y": 2.0, "z": 3.0}},
        {"channel_id": 2, "publish_time_ns": 1_000_000,
         "log_time_ns": 1_000_000, "sequence": 0,
         "data": {"vx": 10.0, "vy": 20.0, "vz": 30.0}},
        {"channel_id": 3, "publish_time_ns": 1_000_000,
         "log_time_ns": 1_000_000, "sequence": 0,
         "data": {"q": [1.0, 0.0, 0.0, 0.0]}},
        {"channel_id": 1, "publish_time_ns": 2_000_000,
         "log_time_ns": 2_000_000, "sequence": 1,
         "data": {"x": 1.5, "y": 2.5, "z": 3.5}},
    ]
    aid = _record_archive(
        label="multi",
        schemas=schemas,
        channels=channels,
        messages=messages,
    )

    result = replay_archive(aid)

    assert result.byte_identical
    assert result.record_count == 1 + 3 + 3 + 4 + 1  # h + 3s + 3c + 4m + f


# ---------------------------------------------------------------------------
# Test 4 — every MDB parameter (cross-pipeline coverage)
# ---------------------------------------------------------------------------


def test_every_mdb_parameter_replay(archive_env) -> None:
    """Replay an archive that carries one canonical sample for every
    catalogued MDB parameter. Locks the J-R3.15.13 round-trip
    invariant under the J-R5.13.12 byte-determinism contract."""
    from m13_py.mdb import parameters_generated as mdb

    schemas: List[Dict[str, Any]] = []
    channels: List[Dict[str, Any]] = []
    messages: List[Dict[str, Any]] = []
    for idx, (name, meta) in enumerate(sorted(mdb.PARAMETERS.items()),
                                       start=1):
        # Pick a canonical in-range value (mid-range, dtype-correct).
        if meta.range is None:
            value: Any = 1 if meta.type == "int32" else 0.5
        else:
            lo, hi = meta.range
            mid = (lo + hi) / 2.0
            value = (
                max(int(lo), min(int(hi), int(round(mid))))
                if meta.type == "int32"
                else (mid if mid != 0.0 else (lo + hi * 1e-3))
            )
        schemas.append({
            "schema_id": idx,
            "name": f"{name}_schema",
            "encoding": "json",
            "schema_text": json.dumps(
                {"type": "object",
                 "properties": {"value": {"type": meta.type}}},
                separators=(",", ":"),
            ),
        })
        channels.append({
            "channel_id": idx,
            "schema_id": idx,
            "topic": f"/{name}",
        })
        messages.append({
            "channel_id": idx,
            "publish_time_ns": idx * 1_000_000,
            "log_time_ns": idx * 1_000_000,
            "sequence": 0,
            "data": {"value": value, "unit": meta.unit, "dal": meta.dal},
        })

    aid = _record_archive(
        label="mdb-full",
        schemas=schemas,
        channels=channels,
        messages=messages,
    )

    result = replay_archive(aid)
    assert result.byte_identical
    assert result.record_count == 2 + 3 * len(mdb.PARAMETERS)


# ---------------------------------------------------------------------------
# Test 5 — large archive (≥ 1000 messages)
# ---------------------------------------------------------------------------


def test_large_archive_replay(archive_env) -> None:
    """Stress the replay path with 1000 messages on one channel."""
    schemas = [{"schema_id": 1, "name": "T", "encoding": "json"}]
    channels = [{"channel_id": 1, "schema_id": 1, "topic": "/tick"}]
    n = 1000
    messages = [{
        "channel_id": 1,
        "publish_time_ns": i * 1_000,
        "log_time_ns": i * 1_000,
        "sequence": i,
        "data": {"i": i, "v": float(i) * 0.5},
    } for i in range(n)]
    aid = _record_archive(
        label="large",
        schemas=schemas,
        channels=channels,
        messages=messages,
    )

    result = replay_archive(aid)

    assert result.byte_identical
    assert result.record_count == 1 + 1 + 1 + n + 1


# ---------------------------------------------------------------------------
# Test 6 — replay idempotence (replay-of-replay equals replay)
# ---------------------------------------------------------------------------


def test_replay_is_idempotent(archive_env) -> None:
    """Replaying the destination of a replay must yield bytes equal to
    both the original source and the first replay. Locks the contract
    that replay is a fixed-point in archive-content space."""
    aid = _record_archive(
        label="idempotent",
        schemas=[{"schema_id": 1, "name": "S", "encoding": "json"}],
        channels=[{"channel_id": 1, "schema_id": 1, "topic": "/t"}],
        messages=[{
            "channel_id": 1, "publish_time_ns": 1, "log_time_ns": 1,
            "sequence": 0, "data": {"v": 1},
        }],
    )

    src_sha, _ = _sha256_of(aid)
    r1 = replay_archive(aid)
    r2 = replay_archive(r1.dest_archive_id)

    assert r1.byte_identical
    assert r2.byte_identical
    assert r1.dest_sha256 == src_sha
    assert r2.dest_sha256 == src_sha


# ---------------------------------------------------------------------------
# Test 7 — tampered byte breaks the byte-identity contract
# ---------------------------------------------------------------------------


def test_tampered_source_byte_is_detected(archive_env) -> None:
    """If we mutate one byte of the replay destination, the SHA must
    diverge from the source. This is the 'regression detector'
    direction of the contract."""
    aid = _record_archive(
        label="tamper",
        schemas=[{"schema_id": 1, "name": "S", "encoding": "json"}],
        channels=[{"channel_id": 1, "schema_id": 1, "topic": "/t"}],
        messages=[{
            "channel_id": 1, "publish_time_ns": 1, "log_time_ns": 1,
            "sequence": 0, "data": {"v": 1},
        }],
    )
    result = replay_archive(aid)
    assert result.byte_identical

    # Tamper with the destination archive: flip the last data byte
    # before the trailing newline.
    dst_path = _path_of(result.dest_archive_id)
    try:
        dst_path.chmod(0o644)
    except OSError:
        pass
    raw = dst_path.read_bytes()
    # Find a byte that is not '\n' and is not a structural delimiter.
    # Flipping a digit inside the message data is enough.
    new_byte = b"9" if raw[-3:-2] != b"9" else b"8"
    tampered = raw[:-3] + new_byte + raw[-2:]
    dst_path.write_bytes(tampered)

    src_sha, _ = _sha256_of(aid)
    dst_sha, _ = _sha256_of(result.dest_archive_id)
    assert src_sha != dst_sha, (
        "tampered byte should have changed the SHA — "
        "regression detector is broken"
    )


# ---------------------------------------------------------------------------
# Test 8 — separator drift detection
# ---------------------------------------------------------------------------


def test_separator_drift_breaks_byte_identity(archive_env) -> None:
    """If a parallel writer used Python's default ``json.dumps``
    separators (``', '`` and ``': '`` with whitespace), the bytes
    differ from the canonical recorder output. This test pins that
    drift surface so a future refactor cannot silently switch.
    """
    aid = _record_archive(
        label="separator",
        schemas=[{"schema_id": 1, "name": "S", "encoding": "json"}],
        channels=[{"channel_id": 1, "schema_id": 1, "topic": "/t"}],
        messages=[{
            "channel_id": 1, "publish_time_ns": 1, "log_time_ns": 1,
            "sequence": 0, "data": {"v": 1, "label": "a"},
        }],
    )
    src_path = _path_of(aid)
    src_text = src_path.read_text(encoding="utf-8")

    # Re-emit the same records with default separators — must diverge.
    rebuilt_lines: list[str] = []
    for line in src_text.splitlines():
        if not line:
            continue
        record = json.loads(line)
        rebuilt_lines.append(json.dumps(record))  # default separators
    rebuilt = "\n".join(rebuilt_lines) + "\n"

    src_sha = hashlib.sha256(src_text.encode("utf-8")).hexdigest()
    rebuilt_sha = hashlib.sha256(rebuilt.encode("utf-8")).hexdigest()
    assert src_sha != rebuilt_sha, (
        "default-separator output should diverge from canonical "
        "recorder output — the contract pins compact separators"
    )


# ---------------------------------------------------------------------------
# Test 9 — header / footer metadata is preserved verbatim
# ---------------------------------------------------------------------------


def test_replay_preserves_header_and_footer_metadata(archive_env) -> None:
    """The destination archive must carry the source's
    ``label / profile / library / created_at / finalized_at`` fields
    verbatim — no wall-clock regeneration during replay.
    """
    aid = _record_archive(
        label="metadata-check",
        schemas=[{"schema_id": 1, "name": "S", "encoding": "json"}],
        channels=[{"channel_id": 1, "schema_id": 1, "topic": "/t"}],
        messages=[{
            "channel_id": 1, "publish_time_ns": 1, "log_time_ns": 1,
            "sequence": 0, "data": {"v": 1},
        }],
    )

    src_records = list(mcap_archive.iter_records(aid))
    src_header = next(r for r in src_records if r["type"] == "header")
    src_footer = next(r for r in src_records if r["type"] == "footer")

    result = replay_archive(aid)
    assert result.byte_identical

    dst_records = list(mcap_archive.iter_records(result.dest_archive_id))
    dst_header = next(r for r in dst_records if r["type"] == "header")
    dst_footer = next(r for r in dst_records if r["type"] == "footer")

    assert dst_header == src_header, (
        f"header drift: src={src_header} dst={dst_header}"
    )
    assert dst_footer == src_footer, (
        f"footer drift: src={src_footer} dst={dst_footer}"
    )


# ---------------------------------------------------------------------------
# Test 10 — error handling (open / missing / path traversal / collision)
# ---------------------------------------------------------------------------


def test_replay_rejects_invalid_inputs(archive_env) -> None:
    """The four error surfaces of replay_archive: 404 (missing source),
    409 (open source / dest collision), 400 (path traversal in dest_id),
    and 400 (source not finalised — covered by the ``open`` case).
    """
    # 404 — source does not exist.
    with pytest.raises(HTTPException) as exc:
        replay_archive("does_not_exist_xyz")
    assert exc.value.status_code == 404

    # 409 — source is currently open.
    arc = start_archive(StartArchiveRequest(label="still-open"))
    try:
        with pytest.raises(HTTPException) as exc:
            replay_archive(arc.archive_id)
        assert exc.value.status_code == 409
    finally:
        stop_archive(arc.archive_id)

    # 400 — path traversal in dest_id is rejected by ``_archive_path``.
    aid = _record_archive(label="ok")
    with pytest.raises(HTTPException) as exc:
        replay_archive(aid, dest_id="../escape")
    assert exc.value.status_code == 400

    # 409 — destination already exists.
    result = replay_archive(aid)
    with pytest.raises(HTTPException) as exc:
        replay_archive(aid, dest_id=result.dest_archive_id)
    assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# Bonus regression — destination is read-only after replay (R5.13.17 parity)
# ---------------------------------------------------------------------------


def test_replay_destination_is_read_only(archive_env) -> None:
    """The destination archive should follow the same storage policy
    as ``stop_archive`` — chmod 0o444 after writing — so the
    immutability invariant from R5.13.17 holds for replays too.
    """
    aid = _record_archive(label="readonly-check")
    result = replay_archive(aid)

    dst_path = _path_of(result.dest_archive_id)
    mode = dst_path.stat().st_mode & 0o777
    # On platforms that honour POSIX modes (everything except Windows
    # in CI) this should be exactly 0o444.
    if sys.platform != "win32":
        assert mode == 0o444, f"expected 0o444, got 0o{mode:o}"
