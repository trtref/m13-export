"""J-R2.8.5 + J-R2.8.6 — Manufacturing Traveler API.

Per-unit build-record + QC + ATP audit chain for every JIHAD flight unit.

Per User Rule #1 (Backend-First Discipline): the manufacturing UI
(`web/src/views/manufacturing/TravelerView.vue`, J-R2.8.7) and the
CLI ATP harness (`tools/atp_runner.py`, J-R2.8.8) BOTH consume this
module. There is no parallel "UI-side" record-keeping path.

Endpoints (all under ``/api/manufacturing``):

* ``POST /serialize``                              — register a new unit, assign
                                                     a JIHAD serial, write the
                                                     genesis row of its traveler
                                                     chain (J-R2.8.5).
* ``POST /traveler/{jihad_serial}/event``          — append an event (QC pass,
                                                     ATP step, calibration row,
                                                     quarantine, scrap, ship)
                                                     to a unit's audit chain.
* ``GET  /traveler/{jihad_serial}``                — full history of a single
                                                     unit including a rollup of
                                                     its current state.
* ``GET  /travelers``                              — list every unit with a
                                                     compact summary row (used
                                                     by the TravelerView grid).

Storage (J-R2.8.6):

* Hash-chained JSONL log at
  ``data/audit/manufacturing_travelers.jsonl``. Each row carries
  ``prev_hash`` + ``entry_hash`` (SHA-256 over the canonical JSON of the
  row's content fields) so any in-place edit breaks the chain — same
  immutability guarantee as ``data/audit/hardware_builds.jsonl``.
* No separate SQLite database. Query-by-walk: the rollup endpoint
  streams the log once and folds events keyed by ``jihad_serial``.
  At ≤ 10 000 units × 60 ATP steps each = 600 000 rows the log stays
  under 200 MiB and a fold takes < 200 ms on commodity hardware.

@req SR-MFG-001 (serial + tech id + PCB rev recorded)
@req SR-MFG-004 (failure quarantines unit, RCA before release)
@req SR-MFG-005 (calibration data stored and re-applied at flash time)
@req SR-MAN-001 (API surface — 4 endpoints)
@req SR-MAN-002 (audit chain — hash-linked SHA-256)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Paths + constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
AUDIT_DIR = REPO_ROOT / "data" / "audit"
AUDIT_FILE = AUDIT_DIR / "manufacturing_travelers.jsonl"

GENESIS_PREV_HASH = "0" * 64

# Single in-process lock guards the append path AND the rollup pass —
# the latter only needs read-after-write ordering against fresh writes
# so it isn't a correctness issue, but the lock keeps the fold result
# deterministic for unit tests.
class _TravelerLock:
    """Rule #45 class-wrapped mutable lock for traveler audit."""
    __slots__ = ("lock",)

    def __init__(self) -> None:
        self.lock = threading.Lock()


_audit = _TravelerLock()

# The kinds of units JIHAD tracks. Keep in sync with INCOMING_QC.md §1.
UNIT_KINDS = (
    "pixhawk_6x",
    "featherweight_pyro",
    "arm_switch",
    "jihad_pyro_shield_v1",
    "pyro_initiator",
    "battery_lipo",
    "integrated_flight_unit",  # the assembled rocket — composes the above
)

# Two-letter abbreviation used in the JIHAD serial. Keep stable.
UNIT_KIND_ABBR = {
    "pixhawk_6x":             "PX",
    "featherweight_pyro":     "FW",
    "arm_switch":             "AS",
    "jihad_pyro_shield_v1":   "PS",
    "pyro_initiator":         "PI",
    "battery_lipo":           "BL",
    "integrated_flight_unit": "IF",
}

# Allowed traveler event actions. Anything outside this enum is rejected
# so the audit chain stays interpretable by every downstream tool.
EVENT_ACTIONS = (
    "receive",          # written by /serialize as the genesis row
    "incoming_qc",      # INCOMING_QC.md §2 visual + §3 electrical results
    "atp_start",
    "atp_step",         # one per ATP step from ATP.md
    "atp_ship",         # all critical steps passed
    "calibration",      # gyro/accel/mag results persisted (SR-MFG-005)
    "quarantine",       # SR-MFG-004
    "rca",              # root-cause analysis added to a quarantined unit
    "release",          # second-operator + reviewer release after RCA
    "scrap",            # terminal — unit may never re-enter flight stock
)

# Terminal states — once a unit's chain reaches one of these, no further
# event may be appended.
TERMINAL_ACTIONS = ("scrap",)

# Valid jihad_serial format: ``JH-<2letter>-<YYYY>-<4digit>``.
JIHAD_SERIAL_RE = re.compile(r"^JH-[A-Z]{2}-\d{4}-\d{4,6}$")


# ---------------------------------------------------------------------------
# Pydantic models — request bodies + responses
# ---------------------------------------------------------------------------


class SerializeRequest(BaseModel):
    """Body of ``POST /api/manufacturing/serialize``.

    The receiver fills this in at the dock. ``jihad_serial`` is NOT
    accepted from the client — the server assigns it (monotone per-kind
    per-year counter) so two operators cannot accidentally collide.
    """

    unit_kind:        str
    vendor_serial:    str = Field(..., min_length=1, max_length=128)
    pcb_revision:     str = Field("", max_length=64)
    firmware_lock:    str = Field("", max_length=128)
    batch_qc_passed:  bool
    batch_qc_notes:   str = Field("", max_length=2048)
    received_by:      str = Field(..., min_length=1, max_length=64)
    bom_csv_sha256:   str = Field("", max_length=64)

    @field_validator("unit_kind")
    @classmethod
    def _kind_in_enum(cls, v: str) -> str:
        if v not in UNIT_KINDS:
            raise ValueError(f"unit_kind must be one of {UNIT_KINDS}; got {v!r}")
        return v

    @field_validator("bom_csv_sha256")
    @classmethod
    def _sha256_or_empty(cls, v: str) -> str:
        if v and not re.fullmatch(r"[0-9a-fA-F]{64}", v):
            raise ValueError("bom_csv_sha256 must be 64 hex chars or empty")
        return v.lower()


class EventRequest(BaseModel):
    """Body of ``POST /api/manufacturing/traveler/{jihad_serial}/event``.

    ``payload`` is a free-form dict but its shape is gated by ``action``:
    the validator below rejects payloads that are missing the keys the
    server-side fold or the UI tooltip need to function.
    """

    action:    str
    actor:     str = Field(..., min_length=1, max_length=64)
    notes:     str = Field("", max_length=4096)
    payload:   Dict[str, Any] = Field(default_factory=dict)

    @field_validator("action")
    @classmethod
    def _action_in_enum(cls, v: str) -> str:
        if v not in EVENT_ACTIONS:
            raise ValueError(f"action must be one of {EVENT_ACTIONS}; got {v!r}")
        return v


class TravelerRowResponse(BaseModel):
    """One row as it appears in the JSONL log + the entry_hash."""

    jihad_serial:   str
    unit_kind:      str
    action:         str
    actor:          str
    timestamp:      str
    notes:          str
    payload:        Dict[str, Any]
    prev_hash:      str
    entry_hash:     str
    seq:            int   # 0-based index in the unit's chain


class TravelerHistory(BaseModel):
    """``GET /traveler/{jihad_serial}`` response."""

    jihad_serial:        str
    unit_kind:           str
    vendor_serial:       str
    received_by:         str
    received_at:         str
    pcb_revision:        str
    firmware_lock:       str
    bom_csv_sha256:      str
    current_state:       str    # rolled-up state: `in_progress` | `quarantined` | `shipped` | `scrapped`
    in_quarantine:       bool
    is_shipped:          bool
    is_scrapped:         bool
    minor_failure_count: int    # for SR-MFG ATP minor-cap rule
    last_event_at:       str
    last_event_action:   str
    rows:                List[TravelerRowResponse]


class TravelerSummary(BaseModel):
    """Compact row for the traveler grid (``GET /travelers``)."""

    jihad_serial:        str
    unit_kind:           str
    vendor_serial:       str
    received_at:         str
    current_state:       str
    last_event_at:       str
    last_event_action:   str
    event_count:         int


class TravelersListResponse(BaseModel):
    units: List[TravelerSummary]
    total: int


class SerializeResponse(BaseModel):
    jihad_serial: str
    received_at: str
    entry_hash: str
    row: TravelerRowResponse


class EventResponse(BaseModel):
    jihad_serial: str
    entry_hash: str
    row: TravelerRowResponse


# ---------------------------------------------------------------------------
# Audit chain helpers (hash chain identical to hw_build.py for consistency)
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical_json(payload: Dict[str, Any]) -> str:
    """Stable serialisation — sort_keys + no extra whitespace.

    This MUST match the hash function used by hw_build.py so external
    tools can verify both chains with the same routine.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _hash_row(content: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(content).encode("utf-8")).hexdigest()


def _read_log(file_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Read the full chain from disk. Returns [] if the log is absent.

    Skips blank or partially-written lines defensively — we never abort
    the whole read because of one corrupt row, since that would break
    the rollup endpoint for every unit.
    """
    path = file_path or AUDIT_FILE
    if not path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _append_row(content: Dict[str, Any], prev_hash: str) -> Dict[str, Any]:
    """Compute the entry_hash and write the JSONL row.

    Returns the fully-stamped row (with prev_hash + entry_hash injected
    for the caller's response).
    """
    content_with_prev = dict(content)
    content_with_prev["prev_hash"] = prev_hash
    entry_hash = _hash_row(content_with_prev)
    full = dict(content_with_prev)
    full["entry_hash"] = entry_hash

    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    line = _canonical_json(full) + "\n"
    with AUDIT_FILE.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())
    return full


# ---------------------------------------------------------------------------
# Serial assignment + rollup
# ---------------------------------------------------------------------------


def _assign_jihad_serial(unit_kind: str, rows: List[Dict[str, Any]]) -> str:
    """Monotone per-kind per-year counter. Pure function over the log.

    The counter is the MAX existing seq for this (kind, year) plus 1.
    Allocating from MAX is safe under the in-process lock — concurrent
    daemons would need an external coordinator (out of scope for now).
    """
    abbr = UNIT_KIND_ABBR[unit_kind]
    year = datetime.now(timezone.utc).strftime("%Y")
    prefix = f"JH-{abbr}-{year}-"
    largest = 0
    for r in rows:
        js = r.get("jihad_serial", "")
        if isinstance(js, str) and js.startswith(prefix):
            tail = js[len(prefix):]
            try:
                n = int(tail)
            except ValueError:
                continue
            if n > largest:
                largest = n
    return f"{prefix}{largest + 1:04d}"


def _unit_rows(jihad_serial: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter the chain to one unit, preserving order."""
    return [r for r in rows if r.get("jihad_serial") == jihad_serial]


def _last_entry_hash(rows: List[Dict[str, Any]]) -> str:
    """Return the entry_hash of the latest row in the WHOLE log."""
    for r in reversed(rows):
        eh = r.get("entry_hash")
        if isinstance(eh, str) and len(eh) == 64:
            return eh
    return GENESIS_PREV_HASH


def _rollup_unit(unit_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Fold a unit's chain into a current-state summary.

    The returned dict's shape is dictated by TravelerHistory. We
    centralise it here so /traveler/{serial} and /travelers share one
    classifier (the same way /api/compliance does for AIAA blocks).
    """
    if not unit_rows:
        raise KeyError("empty unit chain — caller should have 404'd")
    first = unit_rows[0]
    if first.get("action") != "receive":
        # Defensive: every chain MUST start with a receive event.
        raise ValueError(
            f"chain for {first.get('jihad_serial')!r} does not begin with a "
            f"receive event (first action={first.get('action')!r})"
        )
    last = unit_rows[-1]

    in_quarantine = False
    is_shipped = False
    is_scrapped = False
    minor_failures = 0

    for r in unit_rows:
        a = r.get("action")
        if a == "quarantine":
            in_quarantine = True
        elif a == "release":
            in_quarantine = False
        elif a == "atp_ship":
            is_shipped = True
            in_quarantine = False
        elif a == "scrap":
            is_scrapped = True
            is_shipped = False
        elif a == "atp_step":
            pld = r.get("payload") or {}
            if pld.get("result") == "fail" and pld.get("severity") == "minor":
                minor_failures += 1

    if is_scrapped:
        current_state = "scrapped"
    elif is_shipped:
        current_state = "shipped"
    elif in_quarantine:
        current_state = "quarantined"
    else:
        current_state = "in_progress"

    payload0 = first.get("payload") or {}
    return {
        "vendor_serial":       payload0.get("vendor_serial", ""),
        "received_by":         first.get("actor", ""),
        "received_at":         first.get("timestamp", ""),
        "pcb_revision":        payload0.get("pcb_revision", ""),
        "firmware_lock":       payload0.get("firmware_lock", ""),
        "bom_csv_sha256":      payload0.get("bom_csv_sha256", ""),
        "current_state":       current_state,
        "in_quarantine":       in_quarantine,
        "is_shipped":          is_shipped,
        "is_scrapped":         is_scrapped,
        "minor_failure_count": minor_failures,
        "last_event_at":       last.get("timestamp", ""),
        "last_event_action":   last.get("action", ""),
        "unit_kind":           first.get("unit_kind", ""),
    }


def _row_to_response(row: Dict[str, Any], seq: int) -> TravelerRowResponse:
    return TravelerRowResponse(
        jihad_serial = row.get("jihad_serial", ""),
        unit_kind    = row.get("unit_kind", ""),
        action       = row.get("action", ""),
        actor        = row.get("actor", ""),
        timestamp    = row.get("timestamp", ""),
        notes        = row.get("notes", ""),
        payload      = row.get("payload") or {},
        prev_hash    = row.get("prev_hash", GENESIS_PREV_HASH),
        entry_hash   = row.get("entry_hash", ""),
        seq          = seq,
    )


# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/manufacturing", tags=["manufacturing"])


def _actor_from_request(req: Request, body_actor: str) -> str:
    """Resolve the actor for an event row.

    Order of precedence:
      1. ``X-Actor-Id`` request header (set by the operator console)
      2. ``actor`` field in the request body
      3. ``system`` (fallback)
    """
    header_actor = req.headers.get("x-actor-id") if req is not None else None
    if header_actor and 1 <= len(header_actor) <= 64:
        return header_actor
    if body_actor:
        return body_actor
    return "system"


@router.post("/serialize", response_model=SerializeResponse, status_code=201)
def serialize(body: SerializeRequest, request: Request) -> SerializeResponse:
    """Register a new unit. Assigns a JIHAD serial and writes the
    genesis ``receive`` row of that unit's traveler chain."""
    with _audit.lock:
        rows = _read_log()
        jihad_serial = _assign_jihad_serial(body.unit_kind, rows)
        prev_hash = _last_entry_hash(rows)
        actor = _actor_from_request(request, body.received_by)

        payload = {
            "vendor_serial":   body.vendor_serial,
            "pcb_revision":    body.pcb_revision,
            "firmware_lock":   body.firmware_lock,
            "batch_qc_passed": body.batch_qc_passed,
            "batch_qc_notes":  body.batch_qc_notes,
            "bom_csv_sha256":  body.bom_csv_sha256,
        }
        content = {
            "jihad_serial": jihad_serial,
            "unit_kind":    body.unit_kind,
            "action":       "receive",
            "actor":        actor,
            "timestamp":    _iso_now(),
            "notes":        "initial receipt at dock",
            "payload":      payload,
        }
        row = _append_row(content, prev_hash)

    return SerializeResponse(
        jihad_serial = jihad_serial,
        received_at  = row["timestamp"],
        entry_hash   = row["entry_hash"],
        row          = _row_to_response(row, seq=0),
    )


def _validate_event_payload(action: str, payload: Dict[str, Any]) -> None:
    """Per-action schema gate. Keeps the audit log queryable by the UI
    + the ATP runner without forcing every consumer to defensively
    check key presence."""
    if action == "atp_step":
        for k in ("atp_id", "result", "severity"):
            if k not in payload:
                raise HTTPException(
                    status_code=400,
                    detail=f"atp_step event payload missing required key {k!r}",
                )
        if payload["result"] not in ("pass", "fail", "skipped"):
            raise HTTPException(
                status_code=400,
                detail="atp_step payload.result must be one of pass|fail|skipped",
            )
        if payload["severity"] not in ("critical", "major", "minor"):
            raise HTTPException(
                status_code=400,
                detail="atp_step payload.severity must be one of critical|major|minor",
            )
    elif action == "quarantine":
        if "reason" not in payload:
            raise HTTPException(
                status_code=400,
                detail="quarantine event payload missing required key 'reason'",
            )
    elif action == "scrap":
        if "reason" not in payload:
            raise HTTPException(
                status_code=400,
                detail="scrap event payload missing required key 'reason'",
            )


@router.post(
    "/traveler/{jihad_serial}/event",
    response_model=EventResponse,
)
def append_event(
    jihad_serial: str,
    body: EventRequest,
    request: Request,
) -> EventResponse:
    """Append an event to a unit's traveler chain. The unit must already
    have been ``serialize``'d; the chain may not be terminal."""
    if not JIHAD_SERIAL_RE.match(jihad_serial):
        raise HTTPException(
            status_code=400,
            detail=f"jihad_serial does not match {JIHAD_SERIAL_RE.pattern}",
        )
    _validate_event_payload(body.action, body.payload)

    with _audit.lock:
        rows = _read_log()
        unit_rows = _unit_rows(jihad_serial, rows)
        if not unit_rows:
            raise HTTPException(
                status_code=404,
                detail=f"no unit with jihad_serial {jihad_serial!r}; serialize first",
            )
        # Block any append after a terminal action — no chain edits.
        last_action = unit_rows[-1].get("action")
        if last_action in TERMINAL_ACTIONS:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"unit {jihad_serial} is in terminal state "
                    f"{last_action!r}; chain is immutable"
                ),
            )
        prev_hash = _last_entry_hash(rows)
        unit_kind = unit_rows[0].get("unit_kind", "")
        actor = _actor_from_request(request, body.actor)
        content = {
            "jihad_serial": jihad_serial,
            "unit_kind":    unit_kind,
            "action":       body.action,
            "actor":        actor,
            "timestamp":    _iso_now(),
            "notes":        body.notes,
            "payload":      body.payload,
        }
        row = _append_row(content, prev_hash)
        # New seq is len(unit_rows) before append, but since we counted
        # before writing, post-append the new row is at position N where
        # N == len(unit_rows). (The just-appended row has seq=N.)
        seq = len(unit_rows)

    return EventResponse(
        jihad_serial = jihad_serial,
        entry_hash   = row["entry_hash"],
        row          = _row_to_response(row, seq=seq),
    )


@router.get(
    "/traveler/{jihad_serial}",
    response_model=TravelerHistory,
)
def get_history(jihad_serial: str) -> TravelerHistory:
    if not JIHAD_SERIAL_RE.match(jihad_serial):
        raise HTTPException(
            status_code=400,
            detail=f"jihad_serial does not match {JIHAD_SERIAL_RE.pattern}",
        )
    rows = _read_log()
    unit_rows = _unit_rows(jihad_serial, rows)
    if not unit_rows:
        raise HTTPException(
            status_code=404,
            detail=f"no unit with jihad_serial {jihad_serial!r}",
        )
    rollup = _rollup_unit(unit_rows)
    return TravelerHistory(
        jihad_serial = jihad_serial,
        rows         = [_row_to_response(r, seq=i) for i, r in enumerate(unit_rows)],
        **rollup,
    )


@router.get(
    "/travelers",
    response_model=TravelersListResponse,
)
def list_travelers() -> TravelersListResponse:
    """One row per unit. Suitable for the grid view in TravelerView.vue."""
    rows = _read_log()
    by_serial: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        serial = r.get("jihad_serial")
        if not isinstance(serial, str) or not JIHAD_SERIAL_RE.match(serial):
            continue
        by_serial.setdefault(serial, []).append(r)

    summaries: List[TravelerSummary] = []
    for serial, unit_rows in by_serial.items():
        try:
            rollup = _rollup_unit(unit_rows)
        except (KeyError, ValueError):
            # Defensive: a malformed chain isn't fatal for the list view.
            continue
        summaries.append(
            TravelerSummary(
                jihad_serial      = serial,
                unit_kind         = rollup["unit_kind"],
                vendor_serial     = rollup["vendor_serial"],
                received_at       = rollup["received_at"],
                current_state     = rollup["current_state"],
                last_event_at     = rollup["last_event_at"],
                last_event_action = rollup["last_event_action"],
                event_count       = len(unit_rows),
            )
        )

    # Stable order: newest receipt first, then serial alphabetical.
    summaries.sort(key=lambda s: (s.received_at, s.jihad_serial), reverse=True)
    return TravelersListResponse(units=summaries, total=len(summaries))


# Re-exported names useful to the ATP runner CLI so it can drive the
# same code path without going through HTTP in offline-mode.
__all__ = [
    "router",
    "EVENT_ACTIONS",
    "UNIT_KINDS",
    "UNIT_KIND_ABBR",
    "JIHAD_SERIAL_RE",
    "GENESIS_PREV_HASH",
    "AUDIT_FILE",
    "SerializeRequest",
    "EventRequest",
    "SerializeResponse",
    "EventResponse",
    "TravelerHistory",
    "TravelerSummary",
    "TravelersListResponse",
    "TravelerRowResponse",
]
