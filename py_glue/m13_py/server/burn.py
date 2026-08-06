"""Read-only archive for retired Stage-8 burn records.

The former build/sign/upload orchestrator consumed
``FlightExecutionPackage v2`` and is therefore not a valid producer after
Phase 0B containment.  Its worker, toolchain resolver, artifact payloads,
manifest builder, upload bridge, and progress WebSocket have been removed.

Only durable metadata list/get remains.  The old POST paths are body-free
tombstones so stale clients receive the same machine-readable 409 without
triggering validation, storage, subprocess, or board I/O.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from ._flight_execution_containment import reject_flight_execution_v2
from ._record_durability import RecordCorruptError
from .auth import current_user, require_role


router = APIRouter(prefix="/api/burn", tags=["burn"])


class BurnRecordCorruptError(RecordCorruptError):
    """A historical burn row failed structural replay validation."""


_BURN_DB_PATH = Path(__file__).resolve().parent / "burns.db"
_BURN_DB_INITIALIZED = False
_BURN_DB_LOCK = threading.Lock()
_logger = logging.getLogger(__name__)


def _db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_BURN_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _init_burn_db() -> None:
    with _db_conn() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS burns ("
            "id TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )


def _ensure_burn_db() -> None:
    global _BURN_DB_INITIALIZED
    if _BURN_DB_INITIALIZED:
        return
    with _BURN_DB_LOCK:
        if _BURN_DB_INITIALIZED:
            return
        _init_burn_db()
        _BURN_DB_INITIALIZED = True


def _decode_historical_record(row_id: str, data: str) -> Dict[str, Any]:
    try:
        record = json.loads(data)
    except (TypeError, json.JSONDecodeError) as exc:
        raise BurnRecordCorruptError(
            f"burn row {row_id!r} failed JSON validation: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(record, dict):
        raise BurnRecordCorruptError(
            f"burn row {row_id!r} must contain a JSON object"
        )
    if record.get("id") != row_id:
        raise BurnRecordCorruptError(
            f"burn row {row_id!r} id does not match its durable primary key"
        )
    return record


def _load_all_burn_records() -> Dict[str, Dict[str, Any]]:
    """Replay every durable row; corruption is loud and never skipped."""

    if not _BURN_DB_PATH.exists():
        return {}
    _ensure_burn_db()
    with _db_conn() as conn:
        rows = conn.execute("SELECT id, data FROM burns").fetchall()
    return {
        str(row_id): _decode_historical_record(str(row_id), str(data))
        for row_id, data in rows
    }


def _get_historical_build(build_id: str) -> Dict[str, Any]:
    record = _load_all_burn_records().get(build_id)
    if record is None:
        raise HTTPException(404, detail=f"unknown build_id {build_id!r}")
    return record


@router.post("/build")
async def post_build(
    actor: str = Depends(require_role("engineer")),  # noqa: ARG001
) -> None:
    reject_flight_execution_v2("build")


@router.post("/sign")
async def post_sign(
    actor: str = Depends(require_role("approver")),  # noqa: ARG001
) -> None:
    reject_flight_execution_v2("burn_sign")


@router.post("/upload")
async def post_upload(
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> None:
    reject_flight_execution_v2("upload")


@router.get("/builds")
async def list_builds(
    actor: str = Depends(current_user),  # noqa: ARG001
) -> Dict[str, List[Dict[str, Any]]]:
    records = _load_all_burn_records()
    builds = sorted(
        records.values(),
        key=lambda row: str(row.get("finished_at") or row.get("started_at") or ""),
        reverse=True,
    )
    return {"builds": builds}


@router.get("/builds/{build_id}")
async def get_build(
    build_id: str,
    actor: str = Depends(current_user),  # noqa: ARG001
) -> Dict[str, Any]:
    return _get_historical_build(build_id)


def _reset_for_tests() -> None:
    global _BURN_DB_INITIALIZED
    _BURN_DB_INITIALIZED = False
    try:
        with _db_conn() as conn:
            conn.execute("DROP TABLE IF EXISTS burns")
    except sqlite3.Error as exc:
        _logger.warning("burn archive test cleanup skipped: %s", exc)
    _ensure_burn_db()


def _simulate_restart_for_tests() -> None:
    """Re-open and validate the durable archive without an in-memory cache."""

    global _BURN_DB_INITIALIZED
    _BURN_DB_INITIALIZED = False
    _ensure_burn_db()
    _load_all_burn_records()


def _seed_historical_record_for_tests(record: Dict[str, Any]) -> None:
    """Test-only durable fixture writer; production exposes no mutation route."""

    record_id = record.get("id")
    if not isinstance(record_id, str) or not record_id:
        raise ValueError("historical burn fixture requires a non-empty id")
    _ensure_burn_db()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO burns(id,data,updated_at) VALUES(?,?,?)",
            (
                record_id,
                json.dumps(record, sort_keys=True, separators=(",", ":")),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
