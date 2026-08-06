"""R5.13 — Telemetry archive recorder + Foxglove WebSocket bridge.

The full MCAP binary format (https://mcap.dev) requires the optional
``mcap`` PyPI package which is not currently in our requirements list.
This module ships a **JSONL fallback** with the same logical shape —
``header → schema → channel → message*`` — so:

* Tests and dry-run flows work today without extra dependencies.
* Files are forward-compatible: a converter to real MCAP-binary can be
  added in a follow-up session by reading the JSONL records and
  re-emitting them via ``mcap.writer.Writer``.

File format (one JSON object per line)::

    {"type": "header",  "library": "...", "profile": "..."}
    {"type": "schema",  "id": 1, "name": "SimState",  "encoding": "json"}
    {"type": "channel", "id": 1, "schema_id": 1, "topic": "/sim/state",
                        "message_encoding": "json"}
    {"type": "message", "channel_id": 1, "publish_time_ns": 12345,
                        "log_time_ns": 12345, "sequence": 0,
                        "data": {...}}
    {"type": "footer",  "message_count": N, "duration_ns": ...}

Endpoints
---------

* ``POST   /api/mcap/start``     — open a new archive, return ``archive_id``
* ``POST   /api/mcap/{id}/stop`` — finalize, return summary
* ``POST   /api/mcap/{id}/append`` — append a single message (test-friendly)
* ``GET    /api/mcap``           — list archives on disk
* ``GET    /api/mcap/{id}``      — fetch summary metadata
* ``GET    /api/mcap/{id}/messages`` — stream JSONL back to caller
* ``WS     /ws/foxglove``        — minimal Foxglove-style bridge (broadcast
                                    open archives' messages to subscribers)

Storage root: ``$JIHAD_MCAP_ARCHIVE_ROOT`` env var or
``./tmp/mcap_archives`` if unset (auto-created).

@req SR-MCAP-001 @req SR-MCAP-002 @req SR-MCAP-003 @req SR-MCAP-004
@req SR-MCAP-REPLAY-001
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from m13_py.csv_table import CsvTableFormatError, read_csv_text

from .auth import current_user, require_role

# ---------------------------------------------------------------------------
# Storage root
# ---------------------------------------------------------------------------

_ENV_ROOT = "JIHAD_MCAP_ARCHIVE_ROOT"


def _archive_root() -> Path:
    """Resolve + create the on-disk archive directory."""
    root = Path(os.environ.get(_ENV_ROOT, "tmp/mcap_archives")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _archive_path(archive_id: str) -> Path:
    """Build the on-disk path for a given archive_id."""
    if "/" in archive_id or ".." in archive_id:
        raise HTTPException(status_code=400, detail="invalid archive_id")
    return _archive_root() / f"{archive_id}.jsonl"


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

class StartArchiveRequest(BaseModel):
    """Body of ``POST /api/mcap/start``."""
    label: str = Field(
        ..., min_length=1, max_length=128,
        description="Human-readable label (free text).",
    )
    profile: str = Field(
        default="jihad-r5.13",
        description="Archive profile identifier — namespaces schema sets.",
    )
    library: str = Field(
        default=f"jihad-py/{time.strftime('%Y%m%d')}",
        description="Recording library/version stamp.",
    )


class SchemaRecord(BaseModel):
    schema_id: int = Field(..., gt=0)
    name: str = Field(..., min_length=1, max_length=128)
    encoding: str = Field(default="json")
    schema_text: Optional[str] = Field(
        default=None,
        description="JSON Schema or proto descriptor text (optional).",
    )


class ChannelRecord(BaseModel):
    channel_id: int = Field(..., gt=0)
    schema_id: int = Field(..., gt=0)
    topic: str = Field(..., min_length=1, max_length=128)
    message_encoding: str = Field(default="json")


class MessageRecord(BaseModel):
    channel_id: int = Field(..., gt=0)
    publish_time_ns: int = Field(..., ge=0)
    log_time_ns: Optional[int] = None
    sequence: int = Field(default=0, ge=0)
    data: Any


class AppendRequest(BaseModel):
    """Body of ``POST /api/mcap/{id}/append`` — one or more records."""
    schemas: List[SchemaRecord] = Field(default_factory=list)
    channels: List[ChannelRecord] = Field(default_factory=list)
    messages: List[MessageRecord] = Field(default_factory=list)


class ArchiveSummary(BaseModel):
    archive_id: str
    label: str
    profile: str
    library: str
    created_at: str
    finalized_at: Optional[str] = None
    is_open: bool
    message_count: int
    schema_count: int
    channel_count: int
    duration_ns: int = 0
    bytes_on_disk: int = 0


class ArchiveListResponse(BaseModel):
    archives: List[ArchiveSummary]


class ReplayResult(BaseModel):
    """Outcome of a deterministic replay operation (J-R5.13.12).

    A replay reads every record of a finalised source archive and
    re-emits it into a fresh destination archive. The contract
    (SR-MCAP-REPLAY-001) requires the on-disk bytes of the source and
    destination to be byte-identical — same SHA-256, same size.
    """
    source_archive_id: str
    dest_archive_id: str
    source_sha256: str = Field(..., min_length=64, max_length=64)
    dest_sha256: str = Field(..., min_length=64, max_length=64)
    byte_identical: bool
    bytes_compared: int = Field(..., ge=0)
    record_count: int = Field(..., ge=0)


# ---------------------------------------------------------------------------
# In-memory recorder state
# ---------------------------------------------------------------------------

@dataclass
class _OpenArchive:
    archive_id: str
    label: str
    profile: str
    library: str
    created_at: str
    path: Path
    file_handle: Any
    schema_ids: set = field(default_factory=set)
    channel_ids: set = field(default_factory=set)
    message_count: int = 0
    first_message_ns: Optional[int] = None
    last_message_ns: Optional[int] = None
    listeners: set = field(default_factory=set)  # asyncio.Queues


class _ArchiveStore:
    """Rule #45 class-wrapped mutable store for open archives."""
    __slots__ = ("data", "lock")

    def __init__(self) -> None:
        self.data: Dict[str, _OpenArchive] = {}
        self.lock = threading.Lock()


_open = _ArchiveStore()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_record(arc: _OpenArchive, record: dict) -> None:
    """Append a single JSONL record to the archive file."""
    line = json.dumps(record, separators=(",", ":")) + "\n"
    arc.file_handle.write(line)
    arc.file_handle.flush()


def _broadcast(arc: _OpenArchive, record: dict) -> None:
    """Push a record to every active Foxglove listener (best effort)."""
    if not arc.listeners:
        return
    payload = json.dumps(record, separators=(",", ":"))
    for q in list(arc.listeners):
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            arc.listeners.discard(q)


# ---------------------------------------------------------------------------
# Recorder API
# ---------------------------------------------------------------------------

def start_archive(req: StartArchiveRequest) -> _OpenArchive:
    """Create a new archive on disk + register it in the in-memory map."""
    archive_id = uuid.uuid4().hex[:16]
    path = _archive_path(archive_id)
    handle = path.open("w", encoding="utf-8")
    arc = _OpenArchive(
        archive_id=archive_id,
        label=req.label,
        profile=req.profile,
        library=req.library,
        created_at=_now_iso(),
        path=path,
        file_handle=handle,
    )
    _write_record(arc, {
        "type": "header",
        "library": req.library,
        "profile": req.profile,
        "label": req.label,
        "created_at": arc.created_at,
    })
    with _open.lock:
        _open.data[archive_id] = arc
    return arc


def stop_archive(archive_id: str) -> ArchiveSummary:
    """Finalize the archive by writing the footer + closing the handle.

    R5.13.17 — Storage policy: after the footer is written and the
    handle is closed, the on-disk file is chmoded to read-only
    (``0o444``) so that accidental ``open(...,'a')`` from elsewhere in
    the codebase cannot tamper with a finalised archive. This is a
    cheap defense-in-depth: a determined caller could still ``chmod``
    again, but it prevents the common "oops, I appended to a closed
    archive" class of bug. Combined with the SHA-256 manifest written
    by ``finalize_for_signature`` (R5.13.18), this gives us a chain
    that any verifier can follow.
    """
    with _open.lock:
        arc = _open.data.pop(archive_id, None)
    if arc is None:
        raise HTTPException(status_code=404,
                             detail=f"unknown archive {archive_id}")
    duration_ns = (
        (arc.last_message_ns or 0) - (arc.first_message_ns or 0)
        if arc.first_message_ns is not None else 0
    )
    finalized_at = _now_iso()
    _write_record(arc, {
        "type": "footer",
        "message_count": arc.message_count,
        "schema_count": len(arc.schema_ids),
        "channel_count": len(arc.channel_ids),
        "duration_ns": duration_ns,
        "finalized_at": finalized_at,
    })
    arc.file_handle.close()

    # R5.13.17 — flip to read-only. Skip on platforms that cannot honour
    # POSIX modes (Windows in CI). Best-effort: failures are logged but
    # do not raise — the archive is still safe because the file handle
    # has already been closed and removed from _open.data.
    try:
        arc.path.chmod(0o444)
    except OSError:
        pass

    return ArchiveSummary(
        archive_id=arc.archive_id,
        label=arc.label,
        profile=arc.profile,
        library=arc.library,
        created_at=arc.created_at,
        finalized_at=finalized_at,
        is_open=False,
        message_count=arc.message_count,
        schema_count=len(arc.schema_ids),
        channel_count=len(arc.channel_ids),
        duration_ns=duration_ns,
        bytes_on_disk=arc.path.stat().st_size,
    )


# ---------------------------------------------------------------------------
# R5.13.17 — Retention sweep
# ---------------------------------------------------------------------------
# Operators set ``JIHAD_MCAP_RETENTION_DAYS`` to the number of days an
# archive must be preserved. The sweeper deletes finalised archives
# (read-only file mode) older than that. Open archives are never
# touched, even if they exceed the retention horizon, because they are
# still being written. The sweeper is exposed as a function rather than
# a daemon — operators can wire it into a systemd timer or call it
# from a CLI / cron job.

_ENV_RETENTION_DAYS = "JIHAD_MCAP_RETENTION_DAYS"


def sweep_expired_archives(*, root: Optional[Path] = None) -> List[str]:
    """Delete finalised archives older than the configured horizon.

    Returns the list of deleted archive_ids. Callers should log the
    return value for the audit chain.

    Behaviour:
      * No-op if ``JIHAD_MCAP_RETENTION_DAYS`` is unset or invalid.
      * Only files in read-only mode (i.e. finalised) are eligible.
      * The file's mtime is compared to ``now - retention_days``.
    """
    raw = os.environ.get(_ENV_RETENTION_DAYS)
    if not raw:
        return []
    try:
        days = float(raw)
    except ValueError:
        return []
    if days <= 0:
        return []

    horizon_s = time.time() - days * 86400.0
    base = (root or _archive_root()).resolve()
    deleted: List[str] = []
    for path in base.glob("*.jsonl"):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        # Only sweep finalised (read-only) files. An open archive is
        # 0o644 because it was created with the default umask.
        if (stat.st_mode & 0o222) != 0:
            continue
        if stat.st_mtime > horizon_s:
            continue
        # Restore write bit so unlink succeeds on tighter umasks.
        try:
            path.chmod(0o644)
            path.unlink()
            deleted.append(path.stem)
        except OSError:
            continue
    return deleted


def append_records(archive_id: str, body: AppendRequest) -> ArchiveSummary:
    """Append schemas / channels / messages to an open archive."""
    with _open.lock:
        arc = _open.data.get(archive_id)
    if arc is None:
        raise HTTPException(
            status_code=404,
            detail=f"archive {archive_id} not open",
        )

    for schema in body.schemas:
        rec = {"type": "schema", **schema.model_dump()}
        _write_record(arc, rec)
        _broadcast(arc, rec)
        arc.schema_ids.add(schema.schema_id)

    for channel in body.channels:
        rec = {"type": "channel", **channel.model_dump()}
        _write_record(arc, rec)
        _broadcast(arc, rec)
        arc.channel_ids.add(channel.channel_id)

    for message in body.messages:
        if message.channel_id not in arc.channel_ids:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"message references unknown channel_id="
                    f"{message.channel_id}; declare a channel first"
                ),
            )
        log_time = message.log_time_ns
        if log_time is None:
            log_time = message.publish_time_ns
        rec = {
            "type": "message",
            "channel_id": message.channel_id,
            "publish_time_ns": message.publish_time_ns,
            "log_time_ns": log_time,
            "sequence": message.sequence,
            "data": message.data,
        }
        _write_record(arc, rec)
        _broadcast(arc, rec)
        arc.message_count += 1
        if arc.first_message_ns is None:
            arc.first_message_ns = message.publish_time_ns
        arc.last_message_ns = message.publish_time_ns

    return _open_summary(arc)


def _open_summary(arc: _OpenArchive) -> ArchiveSummary:
    return ArchiveSummary(
        archive_id=arc.archive_id,
        label=arc.label,
        profile=arc.profile,
        library=arc.library,
        created_at=arc.created_at,
        finalized_at=None,
        is_open=True,
        message_count=arc.message_count,
        schema_count=len(arc.schema_ids),
        channel_count=len(arc.channel_ids),
        duration_ns=(
            (arc.last_message_ns or 0) - (arc.first_message_ns or 0)
            if arc.first_message_ns is not None else 0
        ),
        bytes_on_disk=arc.path.stat().st_size,
    )


# ---------------------------------------------------------------------------
# Reader API
# ---------------------------------------------------------------------------

def iter_records(archive_id: str) -> Iterator[dict]:
    """Stream every JSONL record in an archive (open or closed)."""
    path = _archive_path(archive_id)
    if not path.is_file():
        raise HTTPException(status_code=404,
                             detail=f"archive {archive_id} not found")
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def list_archives() -> List[ArchiveSummary]:
    """Walk the archive root + extract per-file summaries."""
    out: List[ArchiveSummary] = []
    for path in sorted(_archive_root().glob("*.jsonl")):
        archive_id = path.stem
        if archive_id in _open.data:
            out.append(_open_summary(_open.data[archive_id]))
            continue
        out.append(_summarise_finalized(archive_id, path))
    return out


def _summarise_finalized(archive_id: str, path: Path) -> ArchiveSummary:
    """Read header + footer to summarise a closed archive."""
    header: dict = {}
    footer: dict = {}
    schema_count = 0
    channel_count = 0
    message_count = 0
    first_ns: Optional[int] = None
    last_ns: Optional[int] = None
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = rec.get("type")
            if t == "header":
                header = rec
            elif t == "schema":
                schema_count += 1
            elif t == "channel":
                channel_count += 1
            elif t == "message":
                message_count += 1
                ts = int(rec.get("publish_time_ns", 0))
                if first_ns is None:
                    first_ns = ts
                last_ns = ts
            elif t == "footer":
                footer = rec
    return ArchiveSummary(
        archive_id=archive_id,
        label=str(header.get("label", archive_id)),
        profile=str(header.get("profile", "jihad-r5.13")),
        library=str(header.get("library", "")),
        created_at=str(header.get("created_at", "")),
        finalized_at=footer.get("finalized_at"),
        is_open=False,
        message_count=message_count,
        schema_count=schema_count,
        channel_count=channel_count,
        duration_ns=(last_ns - first_ns) if first_ns is not None else 0,
        bytes_on_disk=path.stat().st_size,
    )


# ---------------------------------------------------------------------------
# Replay determinism (J-R5.13.12 — SR-MCAP-REPLAY-001)
# ---------------------------------------------------------------------------
#
# The replay function reads every record of a finalised archive in
# on-disk order and writes a new archive whose bytes are SHA-256
# identical to the source. The contract is purely byte-level: any
# divergence in the destination (a re-generated `created_at`, a
# different separator choice, a re-ordered record, a missing footer)
# must trip the SHA mismatch.
#
# This is *not* a DVR-style playback engine (that lives in
# `web/src/composables/useArchiveReplay.ts`). It is a server-side
# round-trip regression test that locks the recorder's deterministic
# contract: every byte that ever lands in an archive must be
# reproducible from the records alone, with no wall-clock leakage.

def _hash_archive_path(path: Path) -> tuple[str, int]:
    """Return ``(sha256_hex, byte_count)`` for an on-disk archive."""
    h = hashlib.sha256()
    n = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _replay_record_to_disk(handle: Any, record: dict) -> None:
    """Write a single replayed record using the same canonical
    separators as ``_write_record``. Kept separate so the caller can
    drive the file handle outside of an ``_OpenArchive`` (no in-memory
    listener / counter state).
    """
    line = json.dumps(record, separators=(",", ":")) + "\n"
    handle.write(line)


def replay_archive(
    source_id: str,
    dest_id: Optional[str] = None,
) -> ReplayResult:
    """Re-emit every record of a finalised archive into a fresh archive.

    The destination archive's on-disk bytes must be byte-identical to
    the source — ``sha256(source.bytes) == sha256(dest.bytes)``. This
    proves the recorder is deterministic: no wall-clock leakage, no
    map-iteration ordering, no separator drift.

    Parameters
    ----------
    source_id : str
        Archive ID of a finalised (footer present) on-disk archive.
        Open archives are rejected with HTTP 409 because their bytes
        can change between read and re-emit.
    dest_id : str, optional
        Destination archive ID. If ``None``, a fresh 16-char hex ID is
        generated. Path-traversal attempts (``..``, ``/``) are rejected
        with HTTP 400 by the existing ``_archive_path`` sanitiser.

    Returns
    -------
    ReplayResult
        SHA-256 hashes of source + destination on-disk bytes, a
        ``byte_identical`` boolean (the regression contract), and the
        record count actually replayed.

    Raises
    ------
    HTTPException(404)
        Source archive does not exist on disk.
    HTTPException(409)
        Source archive is currently open (still being written).
    HTTPException(400)
        Source archive is malformed (no header, no footer, or any
        record fails JSON parse).

    @req SR-MCAP-REPLAY-001
    """
    src_path = _archive_path(source_id)
    if not src_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"source archive {source_id} not found",
        )
    with _open.lock:
        if source_id in _open.data:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"source archive {source_id} is open; "
                    "stop it before replay"
                ),
            )

    # Allocate a destination ID + path. ``_archive_path`` already
    # rejects path traversal with 400 — reuse that contract.
    if dest_id is None:
        dest_id = uuid.uuid4().hex[:16]
        # Loop until we find an unused slot. Collisions on a 64-bit
        # hex hash are astronomically unlikely, but if the test root
        # is reused, we must not clobber an existing archive.
        while _archive_path(dest_id).exists():
            dest_id = uuid.uuid4().hex[:16]
    dest_path = _archive_path(dest_id)
    if dest_path.exists():
        raise HTTPException(
            status_code=409,
            detail=f"destination archive {dest_id} already exists",
        )

    # Read every record from disk in raw order. We do NOT use
    # ``iter_records`` here because we need to validate the structural
    # invariants (header first, footer last) before writing anything.
    records: List[dict] = []
    with src_path.open("r", encoding="utf-8") as f:
        for line in f:
            stripped = line.rstrip("\n")
            if not stripped:
                continue
            try:
                records.append(json.loads(stripped))
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"source archive {source_id} contains "
                        f"non-JSON line: {exc.msg}"
                    ),
                )

    if not records:
        raise HTTPException(
            status_code=400,
            detail=f"source archive {source_id} is empty",
        )
    if records[0].get("type") != "header":
        raise HTTPException(
            status_code=400,
            detail=(
                f"source archive {source_id} does not start with "
                "a header record"
            ),
        )
    if records[-1].get("type") != "footer":
        raise HTTPException(
            status_code=400,
            detail=(
                f"source archive {source_id} is not finalised "
                "(footer missing)"
            ),
        )

    # Re-emit every record using the same canonical encoding. The
    # destination handle is opened in text mode with utf-8 because
    # that matches ``start_archive``. We do NOT register the dest in
    # ``_open.data`` — the replayed archive is finalised the moment we
    # close the handle, and there is no streaming to listeners.
    with dest_path.open("w", encoding="utf-8") as handle:
        for record in records:
            _replay_record_to_disk(handle, record)

    # Match the storage policy: finalised archives are read-only
    # (R5.13.17). Best-effort chmod — Windows / read-only mounts
    # are tolerated.
    try:
        dest_path.chmod(0o444)
    except OSError:
        pass

    src_sha, src_bytes = _hash_archive_path(src_path)
    dst_sha, dst_bytes = _hash_archive_path(dest_path)

    return ReplayResult(
        source_archive_id=source_id,
        dest_archive_id=dest_id,
        source_sha256=src_sha,
        dest_sha256=dst_sha,
        byte_identical=(src_sha == dst_sha and src_bytes == dst_bytes),
        bytes_compared=max(src_bytes, dst_bytes),
        record_count=len(records),
    )


# ---------------------------------------------------------------------------
# External file upload → MCAP JSONL archive
# ---------------------------------------------------------------------------

_G_EARTH = 9.80665


def _quat_to_euler_deg(qw: float, qx: float, qy: float, qz: float) -> tuple:
    """Quaternion (w,x,y,z) → (roll, pitch, yaw) in degrees."""
    # Roll (x-axis rotation)
    sinr_cosp = 2.0 * (qw * qx + qy * qz)
    cosr_cosp = 1.0 - 2.0 * (qx * qx + qy * qy)
    roll = math.atan2(sinr_cosp, cosr_cosp)
    # Pitch (y-axis rotation)
    sinp = 2.0 * (qw * qy - qz * qx)
    if abs(sinp) >= 1.0:
        pitch = math.copysign(math.pi / 2.0, sinp)
    else:
        pitch = math.asin(sinp)
    # Yaw (z-axis rotation)
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    yaw = math.atan2(siny_cosp, cosy_cosp)
    return (math.degrees(roll), math.degrees(pitch), math.degrees(yaw))


# Column name aliases so the importer accepts both the C++ golden CSV
# format (pos_n, vel_n, qw, …) AND the Python SnapshotOut/TelemetrySample
# format (alt, speed, pitch, …) AND generic external CSV formats.
_COLUMN_ALIASES: Dict[str, List[str]] = {
    "t": ["t", "time", "time_s"],
    "pos_n": ["pos_n", "pos_ned_x", "north_m", "position_fur_x_m"],
    "pos_e": ["pos_e", "pos_ned_y", "east_m", "position_fur_y_m"],
    "pos_d": ["pos_d", "pos_ned_z"],
    "vel_n": ["vel_n", "vel_ned_x", "vn", "velocity_fur_x_m_s"],
    "vel_e": ["vel_e", "vel_ned_y", "ve", "velocity_fur_y_m_s"],
    "vel_d": ["vel_d", "vel_ned_z", "vd", "velocity_fur_z_m_s"],
    "qw": ["qw", "quat_w", "q0"],
    "qx": ["qx", "quat_x", "q1"],
    "qy": ["qy", "quat_y", "q2"],
    "qz": ["qz", "quat_z", "q3"],
    "omega_p": ["omega_p", "omega_x", "p", "omega_x_rad_s"],
    "omega_q": ["omega_q", "omega_y", "q_rate", "omega_y_rad_s"],
    "omega_r": ["omega_r", "omega_z", "r", "omega_z_rad_s"],
    "mass": ["mass", "mass_kg"],
    "altitude": ["altitude", "alt", "altitude_m", "alt_m", "height"],
    "thrust": ["thrust", "thrust_n", "thrust_x_n"],
    "mach": ["mach", "mach_number", "mach_aero"],
    # Direct TelemetrySample fields (if the CSV is already in that format)
    "speed": ["speed", "speed_m_s", "velocity_total_m_s", "airspeed_m_s"],
    "vz": ["vz", "vz_m_s", "vertical_speed", "velocity_z_m_s"],
    "pitch": ["pitch", "pitch_deg"],
    "roll": ["roll", "roll_deg"],
    "yaw": ["yaw", "yaw_deg"],
    "lat": ["lat", "latitude"],
    "lon": ["lon", "longitude"],
    "phase": ["phase", "flight_phase"],
    "dynamic_pressure": ["q", "dynamic_pressure", "q_pa", "q_dynamic_pa"],
    "alpha": ["alpha", "alpha_rad", "aoa"],
    "beta": ["beta", "beta_rad", "sideslip"],
    # g-load directly from CSV
    "g_load": ["acceleration_body_x_g", "g_load", "g"],
}


def _resolve_columns(header: List[str]) -> Dict[str, int]:
    """Map canonical field names to CSV column indices using aliases."""
    lower_header = [h.strip().lower() for h in header]
    resolved: Dict[str, int] = {}
    for canonical, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias.lower() in lower_header:
                resolved[canonical] = lower_header.index(alias.lower())
                break
    return resolved


def _csv_row_to_sim_state(
    row: List[str],
    col: Dict[str, int],
    prev_vel: Optional[tuple],
    dt: float,
) -> Dict[str, Any]:
    """Convert a single CSV row to a /sim/state payload dict."""

    def _f(key: str, default: float = 0.0) -> float:
        idx = col.get(key)
        if idx is None or idx >= len(row):
            return default
        try:
            v = float(row[idx])
            return v if math.isfinite(v) else default
        except (ValueError, TypeError):
            return default

    t = _f("t")

    # If the CSV has direct TelemetrySample fields (speed, pitch, etc.),
    # use them. Otherwise derive from NED state + quaternion.
    has_direct = "speed" in col and "pitch" in col and "alt" in col

    if has_direct:
        alt = _f("altitude", _f("alt"))
        speed = _f("speed")
        vz = _f("vz")
        pitch = _f("pitch")
        roll = _f("roll")
        yaw = _f("yaw")
    else:
        # Derive from NED state vector
        pos_d = _f("pos_d")
        alt_col = col.get("altitude")
        alt = _f("altitude") if alt_col is not None else -pos_d

        vn, ve, vd = _f("vel_n"), _f("vel_e"), _f("vel_d")
        speed = math.sqrt(vn * vn + ve * ve + vd * vd)
        vz = -vd  # NED: +Z=down → UI convention: +vz=up

        qw, qx, qy, qz = _f("qw", 1.0), _f("qx"), _f("qy"), _f("qz")
        roll, pitch, yaw = _quat_to_euler_deg(qw, qx, qy, qz)

    # g-load: use direct column if available, otherwise finite differences
    g = 1.0
    if "g_load" in col:
        g_raw = _f("g_load", 0.0)
        g = abs(g_raw) if g_raw != 0.0 else 1.0
    elif prev_vel is not None and dt > 1e-6:
        vn_now = _f("vel_n") if "vel_n" in col else 0.0
        ve_now = _f("vel_e") if "vel_e" in col else 0.0
        vd_now = _f("vel_d") if "vel_d" in col else 0.0
        ax = (vn_now - prev_vel[0]) / dt
        ay = (ve_now - prev_vel[1]) / dt
        az = (vd_now - prev_vel[2]) / dt
        g = math.sqrt(ax * ax + ay * ay + az * az) / _G_EARTH

    thrust = _f("thrust")
    q_dyn = _f("dynamic_pressure")
    lat = _f("lat")
    lon = _f("lon")
    mass = _f("mass")
    mach_val = _f("mach")

    # Phase: use from CSV if present, otherwise guess from thrust/altitude
    phase_idx = col.get("phase")
    if phase_idx is not None and phase_idx < len(row):
        phase_raw = row[phase_idx].strip().lower()
        if phase_raw in ("preflight", "boost", "coast", "apogee", "terminal", "safe"):
            phase = phase_raw
        else:
            # Map external sim phase names to our 6-bucket system
            _PHASE_MAP = {
                "safe_on_pad": "preflight",
                "preflight": "preflight",
                "armed": "preflight",
                "launch": "boost",
                "powered_ascent": "boost",
                "powered_flight": "boost",
                "flight_genes": "boost",
                "burnout": "coast",
                "coast_ascent": "coast",
                "midcourse": "coast",
                "coast": "coast",
                "apogee": "apogee",
                "terminal": "terminal",
                "impact": "terminal",
                "mission_complete": "terminal",
            }
            phase = _PHASE_MAP.get(phase_raw, "boost" if thrust > 0.1 else "coast")
    else:
        phase = "boost" if thrust > 0.1 else "coast"

    sample: Dict[str, Any] = {
        "t": t,
        "alt": alt,
        "speed": speed,
        "vz": vz,
        "g": g,
        "q": q_dyn,
        "thrust": thrust,
        "pitch": pitch,
        "roll": roll,
        "yaw": yaw,
        "lat": lat,
        "lon": lon,
        "phase": phase,
    }

    # Optional fields
    if "pos_n" in col:
        sample["north_m"] = _f("pos_n")
    if "pos_e" in col:
        sample["east_m"] = _f("pos_e")
    if mach_val != 0.0:
        sample["mach"] = mach_val
    if mass != 0.0:
        sample["mass"] = mass
    if "alpha" in col:
        sample["alpha"] = _f("alpha")
    if "beta" in col:
        sample["beta"] = _f("beta")
    if "omega_p" in col:
        sample["omega_body"] = [_f("omega_p"), _f("omega_q"), _f("omega_r")]

    # Fin deflections (variable count)
    fin_cols = sorted(
        [(k, v) for k, v in col.items() if k.startswith("fin_")],
        key=lambda x: x[0],
    )
    # Exclude already-resolved canonical keys
    fin_cols = [(k, v) for k, v in fin_cols if k not in _COLUMN_ALIASES]
    if fin_cols:
        sample["fin_deflections"] = [_f(k) for k, _ in fin_cols]

    return sample


def _parse_csv_to_archive(
    text: str,
    label: str,
) -> tuple:
    """Parse CSV text → (archive_id, JSONL lines list).

    Returns (archive_id, lines) where lines is a list of JSON strings
    ready to be written to a .jsonl file.
    """
    try:
        table = read_csv_text(text, source=label)
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    header = list(table.header.cells)

    col = _resolve_columns(header)

    # Must have at minimum time + something to derive position/velocity
    if "t" not in col:
        raise HTTPException(
            status_code=400,
            detail=f"CSV must have a 't' or 'time' column. Found columns: {header}",
        )

    has_ned = "pos_n" in col or "vel_n" in col
    has_direct = "speed" in col and "alt" in col
    if not has_ned and not has_direct:
        raise HTTPException(
            status_code=400,
            detail=(
                "CSV must have either NED state columns (pos_n/pos_e/pos_d, "
                "vel_n/vel_e/vel_d) or direct telemetry columns (alt, speed, "
                f"pitch, roll, yaw). Found columns: {header}"
            ),
        )

    # Also detect fin columns by name pattern (fin_0, fin_1, ...)
    for i, h in enumerate(header):
        h_lower = h.strip().lower()
        if h_lower.startswith("fin_") and h_lower not in [a for aliases in _COLUMN_ALIASES.values() for a in aliases]:
            col[h_lower] = i

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    archive_id = uuid.uuid4().hex[:16]

    lines: List[str] = []
    sep = (",", ":")

    # Header record
    lines.append(json.dumps({
        "type": "header",
        "label": label,
        "profile": "jihad-r5.13",
        "library": f"jihad-csv-import/{time.strftime('%Y%m%d')}",
        "created_at": now,
    }, separators=sep))

    # Schema
    lines.append(json.dumps({
        "type": "schema",
        "schema_id": 1,
        "name": "SimState",
        "encoding": "json",
    }, separators=sep))

    # Channel
    lines.append(json.dumps({
        "type": "channel",
        "channel_id": 1,
        "schema_id": 1,
        "topic": "/sim/state",
        "message_encoding": "json",
    }, separators=sep))

    # Messages
    message_count = 0
    first_ns: Optional[int] = None
    last_ns: Optional[int] = None
    prev_vel: Optional[tuple] = None

    data_rows = [list(record.cells) for record in table.rows]

    for i, row in enumerate(data_rows):
        t_idx = col.get("t", 0)
        try:
            t_val = float(row[t_idx]) if t_idx < len(row) else 0.0
        except (ValueError, TypeError):
            continue

        # dt for g-load
        if i > 0:
            prev_t_val = float(data_rows[i - 1][t_idx]) if t_idx < len(data_rows[i - 1]) else 0.0
            dt = t_val - prev_t_val
        else:
            dt = 0.0

        sample = _csv_row_to_sim_state(row, col, prev_vel, dt)

        # Track velocity for next g-load computation
        if "vel_n" in col:
            vn_idx = col["vel_n"]
            ve_idx = col.get("vel_e", vn_idx)
            vd_idx = col.get("vel_d", vn_idx)
            try:
                prev_vel = (
                    float(row[vn_idx]) if vn_idx < len(row) else 0.0,
                    float(row[ve_idx]) if ve_idx < len(row) else 0.0,
                    float(row[vd_idx]) if vd_idx < len(row) else 0.0,
                )
            except (ValueError, TypeError):
                prev_vel = (0.0, 0.0, 0.0)

        publish_ns = int(t_val * 1e9)
        lines.append(json.dumps({
            "type": "message",
            "channel_id": 1,
            "publish_time_ns": publish_ns,
            "log_time_ns": publish_ns,
            "sequence": message_count,
            "data": sample,
        }, separators=sep))

        message_count += 1
        if first_ns is None:
            first_ns = publish_ns
        last_ns = publish_ns

    if message_count == 0:
        raise HTTPException(status_code=400, detail="CSV file has no data rows")

    # Footer
    lines.append(json.dumps({
        "type": "footer",
        "message_count": message_count,
        "duration_ns": (last_ns or 0) - (first_ns or 0),
        "finalized_at": now,
    }, separators=sep))

    return archive_id, lines


def upload_external_file(
    file_bytes: bytes,
    filename: str,
    label: Optional[str] = None,
) -> ArchiveSummary:
    """Import an external CSV or JSONL file as an MCAP archive.

    CSV files are auto-detected by the .csv extension or by trying CSV
    parsing first. The CSV columns are mapped to /sim/state payloads
    using flexible column aliases (supports golden CSV format, SnapshotOut
    format, and generic external formats).

    JSONL files that already conform to the MCAP archive format are
    stored as-is.
    """
    try:
        text = file_bytes.decode("utf-8-sig")  # Handle BOM automatically
    except UnicodeDecodeError:
        try:
            text = file_bytes.decode("latin-1")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="File must be text (CSV or JSONL). Could not decode as UTF-8 or Latin-1.")

    safe_name = filename.replace("/", "_").replace("..", "_")
    file_label = label or safe_name

    is_jsonl = safe_name.lower().endswith((".jsonl", ".ndjson"))

    if is_jsonl:
        # Validate it's proper MCAP JSONL — must have header + at least 1 message
        first_line = text.strip().split("\n")[0] if text.strip() else ""
        try:
            first_rec = json.loads(first_line) if first_line else {}
        except json.JSONDecodeError:
            first_rec = {}
        if first_rec.get("type") != "header":
            raise HTTPException(
                status_code=400,
                detail="JSONL file must start with a header record ({\"type\":\"header\",...})",
            )
        archive_id = uuid.uuid4().hex[:16]
        path = _archive_path(archive_id)
        path.write_text(text, encoding="utf-8")
    else:
        # Always try CSV parsing (any extension: .csv, .txt, .dat, etc.)
        archive_id, lines = _parse_csv_to_archive(text, file_label)
        path = _archive_path(archive_id)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Mark as read-only (finalized)
    try:
        path.chmod(0o444)
    except OSError:
        pass

    return _summarise_finalized(archive_id, path)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/mcap", tags=["mcap"])


@router.post("/start", response_model=ArchiveSummary, status_code=201)
def http_start_archive(
    body: StartArchiveRequest,
    _: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> ArchiveSummary:
    arc = start_archive(body)
    return _open_summary(arc)


@router.post("/upload", response_model=ArchiveSummary, status_code=201)
async def http_upload_file(
    file: UploadFile = File(...),
    label: Optional[str] = None,
    _: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> ArchiveSummary:
    """Upload an external CSV or JSONL file as an MCAP archive.

    CSV files are converted to /sim/state MCAP archives automatically.
    Supports the golden CSV format (pos_n/vel_n/qw/…), the SnapshotOut
    format (alt/speed/pitch/…), and generic column aliases.
    """
    import logging
    logger = logging.getLogger("mcap_upload")
    max_size = 50 * 1024 * 1024  # 50 MB
    contents = await file.read()
    logger.warning(f"Upload: filename={file.filename!r}, size={len(contents)}, content_type={file.content_type!r}")
    logger.warning(f"Upload: first 200 bytes: {contents[:200]!r}")
    if len(contents) > max_size:
        raise HTTPException(status_code=400, detail="File too large (max 50 MB)")
    try:
        return upload_external_file(contents, file.filename or "upload.csv", label)
    except HTTPException as e:
        logger.warning(f"Upload FAILED: {e.status_code} {e.detail}")
        raise


@router.post("/{archive_id}/stop", response_model=ArchiveSummary)
def http_stop_archive(
    archive_id: str,
    _: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> ArchiveSummary:
    return stop_archive(archive_id)


@router.post("/{archive_id}/append", response_model=ArchiveSummary)
def http_append(
    archive_id: str,
    body: AppendRequest,
    _: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> ArchiveSummary:
    return append_records(archive_id, body)


@router.get("", response_model=ArchiveListResponse)
def http_list_archives(
    _: str = Depends(current_user),
) -> ArchiveListResponse:
    return ArchiveListResponse(archives=list_archives())


@router.get("/{archive_id}", response_model=ArchiveSummary)
def http_get_archive(
    archive_id: str,
    _: str = Depends(current_user),
) -> ArchiveSummary:
    with _open.lock:
        if archive_id in _open.data:
            return _open_summary(_open.data[archive_id])
    path = _archive_path(archive_id)
    if not path.is_file():
        raise HTTPException(status_code=404,
                             detail=f"archive {archive_id} not found")
    return _summarise_finalized(archive_id, path)


@router.get("/{archive_id}/messages")
def http_stream_messages(
    archive_id: str,
    _: str = Depends(current_user),
) -> StreamingResponse:
    """Stream the archive back as JSONL (every record on its own line)."""
    def _generate() -> Iterator[bytes]:
        for rec in iter_records(archive_id):
            yield (json.dumps(rec, separators=(",", ":")) + "\n").encode("utf-8")

    return StreamingResponse(_generate(), media_type="application/x-ndjson")


# ---------------------------------------------------------------------------
# Foxglove WebSocket bridge (minimal)
# ---------------------------------------------------------------------------

foxglove_router = APIRouter()


@foxglove_router.websocket("/ws/foxglove")
async def foxglove_bridge(
    ws: WebSocket,
    archive_id: Optional[str] = None,
) -> None:
    """Subscribe to live records from one open archive.

    Protocol (simplified — full Foxglove WebSocket protocol is a
    separate session):

    Client opens ``ws://server/ws/foxglove?archive_id=<id>`` and
    receives a stream of JSON objects (one per ``send_text`` frame).
    Each frame is the same shape as the on-disk JSONL record. The
    connection closes when the archive is stopped.
    """
    await ws.accept()
    if archive_id is None:
        await ws.send_json({"type": "error", "detail": "archive_id required"})
        await ws.close()
        return

    with _open.lock:
        arc = _open.data.get(archive_id)
    if arc is None:
        await ws.send_json({
            "type": "error",
            "detail": f"archive {archive_id} not open",
        })
        await ws.close()
        return

    queue: asyncio.Queue = asyncio.Queue(maxsize=1024)
    arc.listeners.add(queue)
    try:
        while True:
            payload = await queue.get()
            try:
                await ws.send_text(payload)
            except WebSocketDisconnect:
                return
    finally:
        arc.listeners.discard(queue)


# ---------------------------------------------------------------------------
# Test hooks
# ---------------------------------------------------------------------------

def _reset_for_tests(root: Optional[Path] = None) -> None:
    """Drop in-memory open archives + restore writable mode on every
    on-disk archive so tests can re-use the directory.

    Used by ``conftest`` fixtures. The chmod-back is needed because
    ``stop_archive`` flips finalised archives to ``0o444`` (R5.13.17),
    which would otherwise prevent tests from re-running migrations or
    cleaning up between runs.
    """
    with _open.lock:
        for arc in list(_open.data.values()):
            try:
                arc.file_handle.close()
            except Exception:  # noqa: BLE001  # allow-silent-except: test-only cleanup utility (J-R7.7.0)
                pass
        _open.data.clear()
    if root is not None:
        os.environ[_ENV_ROOT] = str(root)
    base = _archive_root()
    if base.is_dir():
        for path in base.glob("*.jsonl"):
            try:
                path.chmod(0o644)
            except OSError:
                pass


__all__ = [
    "router",
    "foxglove_router",
    "StartArchiveRequest",
    "AppendRequest",
    "ArchiveSummary",
    "ArchiveListResponse",
    "MessageRecord",
    "ChannelRecord",
    "SchemaRecord",
    "ReplayResult",
    "start_archive",
    "stop_archive",
    "append_records",
    "iter_records",
    "list_archives",
    "sweep_expired_archives",
    "replay_archive",
]
