"""R5.12 — Command Verifier REST + WS surface (DAL-A).

Wraps the C++ ``jihad::command::CommandVerifier`` 5-stage state machine
behind HTTP endpoints. Every transition is appended to the hash-chained
audit log (``audit.append_internal``) before the in-memory state is
mutated — backend = single source of truth (Rule #3).

Live update channel (J-R5.12.GAP6.WS-PUSH, 2026-06-06)
------------------------------------------------------
Beyond REST polling, this module hosts a process-singleton multi-client
WebSocket broadcaster (``_SUBSCRIBERS`` + ``broadcast()`` /
``broadcast_sync()``) modelled directly on ``flight_state.FlightRegistry``
(Rule #23 single-source for the multi-client async-queue pattern).
Every successful audit-then-state-commit (load + forward + failure
transitions) fires ``broadcast_sync()`` with a ``{type, snapshot}``
frame so the operator sees DAL-A state changes within one network
round-trip instead of waiting for the next history refresh in the current
read-only client (``web/src/api/commands.ts``). The wire shape of the
``snapshot`` field is byte-identical to the REST ``CommandSnapshot``
returned by ``GET /api/commands/<seq_id>`` (Rule #14 cross-language +
Rule #53 cross-protocol parity — see
``docs/system/PROTOCOL_RESPONSE_SCOPE.yaml``).

State machine (mirrors ``core_cpp/include/jihad/command/command_verifier.hpp``):

    LOADED -> UPLINKED -> ACKED -> EXECUTING -> COMPLETED
       any non-terminal stage -> {TIMEOUT, NACK, REJECTED, FAILED}

Storage and timeout model
-------------------------
The audit chain is the source of truth (Rule #66 + Rule #87). The
in-memory ``_RECORDS`` dict is a hot cache for fast snapshot reads.
On the first access after process start, ``_ensure_records_hydrated()``
walks the audit chain and replays every R5.12 transition against a
fresh ``CommandVerifier`` so the live tracking layer survives restart
end-to-end (J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD, 2026-06-06 —
the founding J-R7.RULE66.1 closed `audit.py` itself; this closes the
live cache that depends on it).

The Loaded transition's audit row encodes ``{payload, timeouts}`` as
canonical JSON in its ``notes`` field so rebuild restores full
fidelity. Every later row persists the transition timestamp and the
active stage's UTC deadline.  A server-owned watchdog evaluates
``CommandVerifier.is_timeout_due`` periodically and commits ``Timeout``
through the same audit-before-publish transaction as operator-driven
transitions.  Reads also run the sweep as a recovery backstop; they are
not the primary timeout trigger.  Persisting the deadline prevents a
restart from silently granting a fresh timeout window.

Old audit rows (pre-cache-rebuild) without JSON metadata fall back to
empty payload + default timeouts and emit a WARN log so the operator
can re-issue the command if the original timeouts mattered.

@req SR-CMD-001 @req SR-CMD-002 @req SR-CMD-003 @req SR-CMD-004
@req SR-CMD-005 @req SR-CMD-006 @req SR-CMD-007
@req SR-CMD-E2E-001
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import audit
from ._record_durability import RecordCorruptError
from .auth import current_user, require_role, verify_token

_LOG = logging.getLogger(__name__)

try:
    import jihad_py
    _HAVE_NATIVE = hasattr(jihad_py, "command")
except ImportError:  # pragma: no cover — only when bindings are missing
    _HAVE_NATIVE = False

router = APIRouter(prefix="/api/commands", tags=["commands"])


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

class CommandTimeoutsDTO(BaseModel):
    """Per-command stage timeouts (ms), using project operational defaults."""
    uplink_to_ack_ms:     int = Field(500,   gt=0, le=600_000)
    ack_to_executing_ms:  int = Field(1000,  gt=0, le=600_000)
    executing_to_done_ms: int = Field(30000, gt=0, le=3_600_000)


class CommandLoadRequest(BaseModel):
    """Body of ``POST /api/commands`` (load a new command into the queue)."""
    kind: str = Field(
        ..., min_length=1, max_length=64,
        description="Command kind (e.g. 'arm', 'launch', 'set_param').",
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict,
        description="Command-specific parameters (opaque to the verifier).",
    )
    timeouts_ms: Optional[CommandTimeoutsDTO] = Field(
        default=None,
        description="Per-stage timeouts. Defaults applied if omitted.",
    )

    @field_validator("kind")
    @classmethod
    def reject_removed_post_launch_stop_command(cls, value: str) -> str:
        if value.strip().lower() in {"abort", "cmd_abort"}:
            raise ValueError("post-launch stop commands are not part of this system")
        return value


class CommandTransitionRequest(BaseModel):
    """Body of forward-transition endpoints (uplink / ack / executing / completed).

    Note (J-R7.RULE14.COMMAND-VERIFIER.TIMESTAMP-FIX, 2026-06-06): the wire
    field is `timestamp_us` (microseconds since boot), NOT `timestamp_ns`.
    JavaScript's `Number` type loses precision above 2^53-1 ≈ 9.007e15;
    nanoseconds overflow after ~104 days of server uptime. Microseconds
    give ~285 years of headroom while preserving every bit of resolution
    the 500 ms / 1000 ms / 30000 ms project thresholds
    actually require. The C++ `CommandVerifier` is unchanged (still int64
    ns internally — SR-CMD-001..007 contract intact); the Python adapter
    layer converts on entry + exit.
    """
    timestamp_us: Optional[int] = Field(
        default=None,
        description=(
            "Monotonic clock at the transition, in microseconds since boot. "
            "Server time used if None. JS-safe (< 2^53 for ~285 years)."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class CommandFailureRequest(BaseModel):
    """Body of failure-transition endpoints (timeout / nack / rejected / failed).

    Same JS-safe `timestamp_us` convention as `CommandTransitionRequest`.
    """
    timestamp_us: Optional[int] = None
    reason: str = Field(
        ..., min_length=1, max_length=512,
        description="Human-readable explanation. Required for failure transitions.",
    )

    model_config = ConfigDict(extra="forbid")


class CommandTransitionEventDTO(BaseModel):
    seq_id: int
    from_stage: str
    to_stage: str
    timestamp_us: int  # microseconds since boot — JS-safe (Number.MAX_SAFE_INTEGER)
    reason: Optional[str] = None


class CommandSnapshot(BaseModel):
    """Read model for a single command — what the UI consumes."""
    seq_id: int
    kind: str
    stage: str
    payload: Dict[str, Any]
    timeouts_ms: CommandTimeoutsDTO
    last_transition_us: int  # microseconds since boot — JS-safe
    last_event: Optional[CommandTransitionEventDTO] = None
    is_terminal: bool
    is_terminal_success: bool
    is_terminal_failure: bool
    created_at: str
    created_by: str


class CommandsResponse(BaseModel):
    """List response for ``GET /api/commands``."""
    commands: List[CommandSnapshot]


# ---------------------------------------------------------------------------
# In-memory store (audit chain is source of truth)
# ---------------------------------------------------------------------------

@dataclass
class _CommandRecord:
    """Server-side bookkeeping for a single command instance."""
    seq_id: int
    kind: str
    payload: Dict[str, Any]
    timeouts: CommandTimeoutsDTO
    created_at: str
    created_by: str
    verifier: Any = None
    last_event: Optional[CommandTransitionEventDTO] = None
    # Microseconds since boot (JS-safe; see CommandTransitionRequest docstring).
    last_transition_us: int = 0
    # The monotonic deadline is authoritative within this boot.  The UTC
    # companion is persisted in the audit row and is used only to rebase the
    # monotonic deadline after process restart.
    deadline_monotonic_us: Optional[int] = None
    deadline_utc: Optional[str] = None


class _CommandState:
    """Rule #45 class-wrapped mutable state for command verifier."""
    __slots__ = ("records", "next_seq_id", "rebuilt", "watchdog_error", "lock")

    def __init__(self) -> None:
        self.records: Dict[int, _CommandRecord] = {}
        self.next_seq_id: int = 1
        self.rebuilt: bool = False
        self.watchdog_error: Optional[str] = None
        self.lock = threading.Lock()


_state = _CommandState()

# Serialises the one-time audit-chain replay.  The watchdog and the first REST
# request may arrive concurrently during startup; only one may rebuild and
# publish the cache (Rule #71).
_HYDRATE_LOCK = threading.Lock()


def _next_seq_id() -> int:
    with _state.lock:
        sid = _state.next_seq_id
        _state.next_seq_id += 1
    return sid


# ---------------------------------------------------------------------------
# Wire ↔ C++ timestamp conversion (J-R7.RULE14.COMMAND-VERIFIER.TIMESTAMP-FIX)
#
# The wire speaks microseconds (JS-safe to 2^53 ≈ 285 years of uptime).
# The C++ `CommandVerifier` speaks int64 nanoseconds (unchanged — preserves
# SR-CMD-001..007 + the 20 gtests + the 7 SRs). This adapter layer is the
# only place the two units cross.
# ---------------------------------------------------------------------------

_US_TO_NS = 1_000     # 1 microsecond = 1000 nanoseconds
_MS_TO_US = 1_000

# C++ uses integer-millisecond truncation and the strict predicate
# ``elapsed_ms > timeout_ms``.  Therefore the first due instant is one full
# millisecond after the configured value, not at equality.
_STRICT_TIMEOUT_EXTRA_US = _MS_TO_US

_TIMED_STAGE_TO_TIMEOUT_FIELD: Dict[str, str] = {
    "Uplinked": "uplink_to_ack_ms",
    "AckedByFc": "ack_to_executing_ms",
    "Executing": "executing_to_done_ms",
}

_AUTOMATIC_TIMEOUT_ACTOR = "system:command-timeout-watchdog"
_TIMEOUT_WATCHDOG_INTERVAL_S = 0.100
_TIMEOUT_WATCHDOG_TASK: Optional[asyncio.Task[None]] = None


def _now_us() -> int:
    """Monotonic microseconds since boot — JS Number.MAX_SAFE_INTEGER safe."""
    return time.monotonic_ns() // _US_TO_NS


def _now_utc() -> datetime:
    """UTC wall time used only to persist/rebase deadlines across restart.

    Runtime expiry decisions use the monotonic deadline.  Keeping this helper
    injectable makes restart/deadline tests deterministic (Rule #20).
    """
    return datetime.now(timezone.utc)


def _us_to_ns(timestamp_us: int) -> int:
    """Wire-side microseconds → C++-side nanoseconds (lossless for int input)."""
    return timestamp_us * _US_TO_NS


def _ns_to_us(timestamp_ns: int) -> int:
    """C++-side nanoseconds → wire-side microseconds (sub-µs precision dropped).

    The drop is intentional: the protocol thresholds are 500 ms / 1000 ms /
    30000 ms — sub-microsecond resolution would never be consulted, and
    exposing it would re-introduce the JS-precision catastrophe.
    """
    return timestamp_ns // _US_TO_NS


def _stage_name(stage: Any) -> str:
    """Convert a ``jihad_py.command.CommandStage`` enum to its string name."""
    if hasattr(stage, "name"):
        return str(stage.name)
    return str(stage)


def _timeout_ms_for_stage(
    stage: str,
    timeouts: CommandTimeoutsDTO,
) -> Optional[int]:
    field_name = _TIMED_STAGE_TO_TIMEOUT_FIELD.get(stage)
    if field_name is None:
        return None
    return int(getattr(timeouts, field_name))


def _deadline_for_transition(
    stage: str,
    timeouts: CommandTimeoutsDTO,
    transition_us: int,
    observed_monotonic_us: int,
    observed_utc: datetime,
) -> tuple[Optional[int], Optional[str]]:
    """Return this boot's monotonic deadline and its durable UTC projection."""
    timeout_ms = _timeout_ms_for_stage(stage, timeouts)
    if timeout_ms is None:
        return None, None
    deadline_monotonic_us = (
        transition_us
        + timeout_ms * _MS_TO_US
        + _STRICT_TIMEOUT_EXTRA_US
    )
    remaining_us = max(0, deadline_monotonic_us - observed_monotonic_us)
    deadline_utc = observed_utc + timedelta(microseconds=remaining_us)
    return deadline_monotonic_us, deadline_utc.isoformat(timespec="microseconds")


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("deadline UTC value has no timezone offset")
    return parsed.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# Stage policy / native binding helpers
# ---------------------------------------------------------------------------

def _require_native() -> Any:
    """Return the native ``command`` submodule or 503 if bindings missing."""
    if not _HAVE_NATIVE:
        raise HTTPException(
            status_code=503,
            detail=(
                "command verifier bindings not built; "
                "rebuild py_glue/jihad_py to enable /api/commands"
            ),
        )
    return jihad_py.command


def _build_verifier(timeouts: CommandTimeoutsDTO, seq_id: int) -> Any:
    """Construct a native ``CommandVerifier`` with caller-provided timeouts."""
    cmd = _require_native()
    t = cmd.CommandTimeouts()
    t.uplink_to_ack_ms     = timeouts.uplink_to_ack_ms
    t.ack_to_executing_ms  = timeouts.ack_to_executing_ms
    t.executing_to_done_ms = timeouts.executing_to_done_ms
    return cmd.CommandVerifier(seq_id, t)


def _snapshot(rec: _CommandRecord) -> CommandSnapshot:
    """Render a record to the wire shape."""
    cmd = _require_native()
    stage = rec.verifier.stage()
    return CommandSnapshot(
        seq_id=rec.seq_id,
        kind=rec.kind,
        stage=_stage_name(stage),
        payload=dict(rec.payload),
        timeouts_ms=rec.timeouts,
        last_transition_us=rec.last_transition_us,
        last_event=rec.last_event,
        is_terminal=cmd.is_terminal(stage),
        is_terminal_success=cmd.is_terminal_success(stage),
        is_terminal_failure=cmd.is_terminal_failure(stage),
        created_at=rec.created_at,
        created_by=rec.created_by,
    )


def _audit_transition(
    actor: str,
    seq_id: int,
    kind: str,
    from_stage: str,
    to_stage: str,
    reason: Optional[str],
    notes_override: Optional[str] = None,
) -> Any:
    """Append a hash-chained audit row before mutating state (DAL-A discipline).

    The ``notes`` field carries either:
      * ``notes_override`` — JSON metadata for Loaded or later transitions,
      * ``reason`` — legacy/free-form failure-transition detail,
      * ``None`` — legacy forward transitions.

    The Loaded JSON contains
        ``{payload, timeouts}`` so the cache-rebuild on restart can
        reconstruct the full ``_CommandRecord`` without loss
        (J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD). Later-transition
    JSON contains timestamp, failure reason, and the active-stage deadline.
    ``reason`` may therefore also be present for the human-readable summary
    while ``notes_override`` carries its durable structured representation.
    """
    summary = (
        f"R5.12 cmd seq={seq_id} kind={kind} "
        f"{from_stage} -> {to_stage}"
    )
    if reason:
        summary += f" reason={reason!r}"
    notes = notes_override if notes_override is not None else reason
    return audit.append_internal(
        actor=actor,
        stageId="system",
        pageNumber="5.12",
        action="approve" if to_stage == "Completed" else (
            "reject" if to_stage in ("Nack", "Rejected", "Failed", "Timeout")
            else "edit"
        ),
        summary=summary,
        notes=notes,
    )


def _to_event_dto(ev: Any, fallback_stage: str) -> CommandTransitionEventDTO:
    """Lift a native ``CommandTransitionEvent`` into the wire DTO.

    Converts the C++-side nanosecond timestamp into JS-safe microseconds
    on the way out (see `_ns_to_us` for the rationale).
    """
    return CommandTransitionEventDTO(
        seq_id=int(ev.seq_id),
        from_stage=_stage_name(ev.from_stage),
        to_stage=_stage_name(ev.to_stage),
        timestamp_us=_ns_to_us(int(ev.timestamp_ns)),
        reason=ev.reason,
    )


def _apply_transition(
    verifier: Any,
    method_name: str,
    timestamp_us: int,
    reason: Optional[str],
) -> CommandTransitionEventDTO:
    """Run a verifier transition + return the wire DTO.

    ``timestamp_us`` is the JS-safe wire timestamp (microseconds). It is
    converted to nanoseconds at the C++ boundary so the underlying
    `CommandVerifier` contract (SR-CMD-001..007, all int64 ns) stays
    unchanged.

    The C++ binding declares ``mark_timeout`` as single-arg because the
    failure reason is fixed by the protocol; the other failure transitions
    (``mark_nack``, ``mark_rejected``, ``mark_failed``) accept a
    caller-supplied reason. This helper centralises the mapping so callers
    can always pass a ``reason`` field; we silently drop it for
    ``mark_timeout`` rather than letting pybind raise a ``TypeError``.
    """
    method = getattr(verifier, method_name)
    timestamp_ns = _us_to_ns(timestamp_us)
    # Forward transitions (mark_uplinked/acked/executing/completed)
    # and mark_timeout are single-arg.
    if reason is None or method_name == "mark_timeout":
        ev = method(timestamp_ns)
    else:
        ev = method(timestamp_ns, reason)
    return _to_event_dto(ev, fallback_stage=_stage_name(verifier.stage()))


def _clone_active_verifier(rec: _CommandRecord) -> Any:
    """Create a private candidate with the same active state as ``rec``.

    Pybind does not expose C++ copy construction.  Replaying the short,
    fixed forward prefix (at most three calls) gives us an isolated candidate
    that can be validated before the durable audit write.  Equal timestamps
    are explicitly legal in ``CommandVerifier``, so using the last transition
    time for the prefix preserves the timeout origin while remaining bounded.
    """
    clone = _build_verifier(rec.timeouts, rec.seq_id)
    stage = _stage_name(rec.verifier.stage())
    prefix: Dict[str, tuple[str, ...]] = {
        "Loaded": (),
        "Uplinked": ("mark_uplinked",),
        "AckedByFc": ("mark_uplinked", "mark_acked"),
        "Executing": ("mark_uplinked", "mark_acked", "mark_executing"),
    }
    methods = prefix.get(stage)
    if methods is None:
        raise RuntimeError(
            f"cannot clone terminal/unknown command stage {stage!r}"
        )
    timestamp_ns = _us_to_ns(rec.last_transition_us)
    for method_name in methods:
        getattr(clone, method_name)(timestamp_ns)
    return clone


def _get_record(seq_id: int) -> _CommandRecord:
    """Look up a record or 404."""
    rec = _state.records.get(seq_id)
    if rec is None:
        raise HTTPException(status_code=404,
                             detail=f"unknown command seq_id={seq_id}")
    return rec


# ---------------------------------------------------------------------------
# Cache rebuild from audit chain — Rule #66 + Rule #87
# (J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD, 2026-06-06)
# ---------------------------------------------------------------------------
#
# Founding rationale: `_RECORDS` is module-level mutable (Rule #45 allow-
# listed at audit-chain-singleton precedent), but pre-rebuild it was
# wiped on every process restart while the audit chain (the source of
# truth) persisted on disk. Outcome: a `burn` command in `Executing`
# disappeared from the operator UI if the FastAPI pod restarted mid-burn
# — ground state ≠ flight state, exactly the DAL-A invariant the state
# machine exists to prevent (see §1 of COMMAND_VERIFICATION.md).
#
# Fix: lazy hydration on first access (same pattern as `audit._ensure_db`,
# `vehicles._ensure_db`, `missions._ensure_db` — Rule #23 reuse). The
# rebuild walks the audit chain in counter-ascending order, groups
# transitions by `seq_id`, and replays each command's history against a
# fresh `CommandVerifier`. Synthetic monotonic timestamps are used for
# the replay (the original `time.monotonic_ns()` values cannot be
# recovered from `time.gmtime()` ISO strings); they are documented as
# replayed via the WARN log so a post-flight reviewer can distinguish
# original timestamps from rebuild timestamps.

_SUMMARY_PATTERN = re.compile(
    r"^R5\.12 cmd seq=(?P<seq_id>\d+) kind=(?P<kind>\S+) "
    r"(?P<from>\S+) -> (?P<to>\S+)(?: reason=(?P<reason>.*))?$"
)

# Maps a `to_stage` name to the verifier method that produces it.
_TO_STAGE_TO_METHOD: Dict[str, str] = {
    "Loaded":     "<ctor>",      # sentinel — handled at record creation
    "Uplinked":   "mark_uplinked",
    "AckedByFc":  "mark_acked",
    "Executing":  "mark_executing",
    "Completed":  "mark_completed",
    "Timeout":    "mark_timeout",
    "Nack":       "mark_nack",
    "Rejected":   "mark_rejected",
    "Failed":     "mark_failed",
}

# Rebuild-state flag — gates the lazy `_ensure_records_hydrated()` call.
# Test fixtures reset this via `_reset_for_tests()`.
_REBUILT_FROM_CHAIN: List[bool] = [False]


# ---------------------------------------------------------------------------
# Multi-client broadcast registry (J-R5.12.GAP6.WS-PUSH, 2026-06-06)
# ---------------------------------------------------------------------------
#
# Process-singleton set of `asyncio.Queue`s — one per connected WS client.
# Mirrors the proven pattern in `flight_state.FlightRegistry.{subscribe,
# unsubscribe,broadcast,broadcast_sync}` (Rule #23 — single canonical
# multi-client async-queue shape; identical bounded-queue + lock +
# slow-consumer-drop semantics so the WS surface inherits the same
# operational characteristics already proven in GCS).
#
# Single channel (no flight_id partition) because commands are a
# mission-wide DAL-A surface — every connected operator screen wants
# every transition, no per-flight scoping is meaningful.
#
# Queue size 512 mirrors `FlightRegistry`. If a client falls more than
# 512 transitions behind, `broadcast()` silently drops the oldest
# (`asyncio.QueueFull` → `pass`); the next `list_commands` REST poll on
# reconnect serves as the catch-up backstop. The client SHOULD treat
# the WS as a low-latency hint stream + treat REST as the source of
# truth for any state it has not seen pushed.
#
# Wire frame shape (REST/WS parity gate — Rule #14 + Rule #53 +
# docs/system/PROTOCOL_RESPONSE_SCOPE.yaml::commands-ws-snapshot-parity):
#
#     {"type": "snapshot", "snapshot": <CommandSnapshot dict>}
#     {"type": "joined",   "snapshots": [<CommandSnapshot dict>, ...]}
#     {"type": "error",    "detail": "..."}
#
# `snapshot` carries the SAME dict that `_snapshot(rec).model_dump()`
# returns from the REST surface — same field names, same camelCase
# aliases via model_config, same `last_event` shape. The parity test
# `test_command_verifier_ws_broadcast.py::test_ws_snapshot_shape_matches_rest`
# pins this contract.

_SUBSCRIBERS: Set[asyncio.Queue] = set()
_SUBSCRIBERS_LOCK = threading.Lock()

# Captured reference to the FastAPI app's event loop. The WS handler
# stashes `asyncio.get_running_loop()` on first connect so the sync
# `_broadcast_sync()` caller (which runs in the threadpool that
# FastAPI uses for sync `def` route handlers — load/forward/failure
# are all sync) can reach the WS handler's loop via
# `run_coroutine_threadsafe`. Without this capture, the threadpool
# worker has no event loop of its own and `asyncio.get_event_loop()`
# would either create a fresh detached loop or raise RuntimeError —
# either way the broadcast would never reach the WS subscribers.
_MAIN_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _subscribe_ws() -> asyncio.Queue:
    """Register a new WS client. Returns the bounded queue to pump.

    Side-effect: captures the running event loop on the first call so
    sync producers can reach it from threadpool workers.
    """
    global _MAIN_LOOP
    if _MAIN_LOOP is None:
        try:
            _MAIN_LOOP = asyncio.get_running_loop()
        except RuntimeError:
            pass  # not called from an async context yet
    q: asyncio.Queue = asyncio.Queue(maxsize=512)
    with _SUBSCRIBERS_LOCK:
        _SUBSCRIBERS.add(q)
    return q


def _unsubscribe_ws(queue: asyncio.Queue) -> None:
    """Drop a WS client (called on disconnect or shutdown)."""
    with _SUBSCRIBERS_LOCK:
        _SUBSCRIBERS.discard(queue)


async def _broadcast_async(message: Dict[str, Any]) -> None:
    """Push a frame to every connected client.

    Mirrors `FlightRegistry.broadcast`: snapshot the subscriber set
    under the lock to avoid 'set changed during iteration' if a client
    disconnects mid-broadcast; outside the lock, do non-blocking puts
    so a slow consumer doesn't stall the producer (Rule #26 bounded
    execution on the audit fire path).
    """
    with _SUBSCRIBERS_LOCK:
        subs = list(_SUBSCRIBERS)
    for q in subs:
        try:
            q.put_nowait(message)
        except asyncio.QueueFull:
            # Slow consumer: drop oldest (next REST poll backfills).
            pass


def _broadcast_sync(message: Dict[str, Any]) -> None:
    """Sync wrapper — schedule from non-async callers (the transition
    helpers `_forward_transition` / `_failure_transition` / `load_command`
    are all sync FastAPI handlers running on the threadpool).

    Uses the loop reference captured by `_subscribe_ws()` so a sync
    producer in a threadpool worker can reach the WS handler's event
    loop. If no WS client has ever connected (`_MAIN_LOOP is None`),
    or the loop has stopped, the broadcast is a no-op — the audit
    chain remains the ground truth and the next REST poll backfills.

    This means tests that exercise the transition logic without a
    live WS subscriber don't pay any broadcast cost — the broadcast
    is a best-effort hint, never a precondition for the transition
    itself completing (Rule #26 bounded execution on the audit fire
    path).
    """
    loop = _MAIN_LOOP
    if loop is None or not loop.is_running():
        return
    asyncio.run_coroutine_threadsafe(_broadcast_async(message), loop)


def _broadcast_snapshot(snapshot: CommandSnapshot) -> None:
    """Fire a `{type: "snapshot", snapshot: ...}` frame.

    Called from `load_command`, `_forward_transition`, and
    `_failure_transition` AFTER the audit row is appended AND the
    in-memory state has been mutated (Rule #3 audit-before-state +
    Rule #13 — if the audit fails, no broadcast goes out because the
    transition never completed). The serialised payload is the SAME
    `CommandSnapshot` model the REST surface returns, dumped via
    `model_dump(mode="json", by_alias=True)` so camelCase aliases +
    JSON-safe types match byte-for-byte (Rule #14 + Rule #53).
    """
    # NOTE: snake_case to match the REST surface byte-for-byte.
    # `CommandSnapshot` does NOT declare a camelCase alias_generator
    # (its FastAPI responses serialise as snake_case too), so the
    # cross-protocol parity contract (Rule #14 + Rule #53) is
    # snake_case both ways. `by_alias=False` is the default; spelling
    # it out here documents the contract for future readers.
    snap = snapshot.model_dump(mode="json", by_alias=False)
    _broadcast_sync({"type": "snapshot", "snapshot": snap})


class ChainReplayError(RecordCorruptError):
    """Raised when audit-chain replay finds an inconsistent transition
    history (e.g. an Acked → Executing row for a seq_id that never
    had a Loaded row, or a forward transition that the C++ state
    machine rejects).

    Inherits from ``_record_durability.RecordCorruptError`` so the
    uniform catch-at-boundary contract that Rule #66 codifies (Rule
    #23 shared base) applies here too: a caller wrapping any module's
    rehydration can `except RecordCorruptError` and trap chain-replay
    failures alongside per-row corruption from the audit/mission/
    vehicle stores. From the live-cache consumer's perspective, a
    chain whose ordered transitions don't form a valid state-machine
    walk IS a corrupt source — even though each individual chain row
    passed its own integrity replay in `audit._load_all_from_db`.

    Rule #13 fail-loud: corruption surfaces as HTTP 500 via the
    `_ensure_records_hydrated()` caller; it is NEVER silently swallowed
    to a partial cache, because a partial cache means ground state ≠
    chain ≠ flight state on a DAL-A surface.
    """


def _encode_load_notes(payload: Dict[str, Any], timeouts: CommandTimeoutsDTO) -> str:
    """Encode `{payload, timeouts}` as canonical JSON for the Loaded
    audit row's `notes` field.

    Canonical: `sort_keys=True` + `separators=(",", ":")` so the
    encoded bytes are deterministic — the audit-chain hash over this
    `notes` value is stable across processes / Python versions / dict
    insertion orders (Rule #20).
    """
    blob = {
        "payload": payload,
        "timeouts": {
            "uplink_to_ack_ms":     timeouts.uplink_to_ack_ms,
            "ack_to_executing_ms":  timeouts.ack_to_executing_ms,
            "executing_to_done_ms": timeouts.executing_to_done_ms,
        },
    }
    return json.dumps(blob, sort_keys=True, separators=(",", ":"))


def _decode_load_notes(notes: Optional[str]) -> tuple[Dict[str, Any], CommandTimeoutsDTO]:
    """Reverse of `_encode_load_notes`. Backward-compatible with pre-
    cache-rebuild audit rows where `notes` was `None` — returns empty
    payload + default timeouts and lets the caller log a WARN.
    """
    if not notes:
        return {}, CommandTimeoutsDTO()
    try:
        blob = json.loads(notes)
    except json.JSONDecodeError:
        # Treat as a legacy/free-form note — fall back to defaults.
        return {}, CommandTimeoutsDTO()
    if not isinstance(blob, dict) or "payload" not in blob or "timeouts" not in blob:
        return {}, CommandTimeoutsDTO()
    payload = blob.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    t = blob.get("timeouts") or {}
    try:
        timeouts = CommandTimeoutsDTO(
            uplink_to_ack_ms=int(t.get("uplink_to_ack_ms", 500)),
            ack_to_executing_ms=int(t.get("ack_to_executing_ms", 1000)),
            executing_to_done_ms=int(t.get("executing_to_done_ms", 30000)),
        )
    except Exception:  # allow-silent-except: corrupt JSON timeouts → explicit safe CommandTimeoutsDTO() defaults, not a silent null
        timeouts = CommandTimeoutsDTO()
    return payload, timeouts


_TRANSITION_NOTES_SCHEMA = "m13.command-transition.v1"


def _encode_transition_notes(
    *,
    timestamp_us: int,
    deadline_utc: Optional[str],
    reason: Optional[str],
) -> str:
    """Persist timing data needed for exact post-restart expiry recovery."""
    blob = {
        "deadline_utc": deadline_utc,
        "reason": reason,
        "schema": _TRANSITION_NOTES_SCHEMA,
        "timestamp_us": timestamp_us,
    }
    return json.dumps(blob, sort_keys=True, separators=(",", ":"))


def _decode_transition_notes(
    notes: Optional[str],
) -> tuple[Optional[int], Optional[str], Optional[str], bool]:
    """Decode v1 timing metadata while accepting legacy free-form reasons.

    Returns ``(timestamp_us, deadline_utc, reason, recognised)``.
    """
    if not notes:
        return None, None, None, False
    try:
        blob = json.loads(notes)
    except json.JSONDecodeError:
        return None, None, notes, False
    if not isinstance(blob, dict) or blob.get("schema") != _TRANSITION_NOTES_SCHEMA:
        return None, None, notes, False
    timestamp_us = blob.get("timestamp_us")
    deadline_utc = blob.get("deadline_utc")
    reason = blob.get("reason")
    if not isinstance(timestamp_us, int) or timestamp_us < 0:
        raise ChainReplayError("transition audit metadata has invalid timestamp_us")
    if deadline_utc is not None:
        if not isinstance(deadline_utc, str):
            raise ChainReplayError("transition audit metadata has invalid deadline_utc")
        try:
            _parse_utc(deadline_utc)
        except ValueError as err:
            raise ChainReplayError(
                "transition audit metadata has malformed deadline_utc"
            ) from err
    if reason is not None and not isinstance(reason, str):
        raise ChainReplayError("transition audit metadata has invalid reason")
    return timestamp_us, deadline_utc, reason, True


def _rebuild_records_from_chain() -> int:
    """Replay the audit chain to reconstruct `_RECORDS` after restart.

    Walks every audit entry with `stageId="system" AND pageNumber="5.12"`
    in counter-ascending order (the order they were written), groups
    transitions by `seq_id`, and replays each command against a fresh
    `CommandVerifier`. Caller MUST hold no locks (we acquire `_LOCK`
    once at the end to commit `_RECORDS` + `_NEXT_SEQ_ID`).

    Returns: count of rebuilt records (0 on empty / first-boot chain).

    Raises: `ChainReplayError` if the chain has an inconsistent
    transition sequence (Rule #13 fail-loud) — caller turns this into
    an HTTP 500 so the operator knows the live cache is unsafe.
    """
    cmd = _require_native()
    entries = audit.iter_entries_by_stage("system", pageNumber="5.12")
    if not entries:
        return 0

    # Group rows by seq_id, preserving the chain's order within each group.
    by_seq: Dict[int, List[tuple[Any, str, str, str, Optional[str]]]] = {}
    for e in entries:
        m = _SUMMARY_PATTERN.match(e.summary)
        if m is None:
            # Other system components might share stageId="system" /
            # pageNumber="5.12" if they ever land — silently skip rows
            # we don't recognise rather than fail the rebuild for them.
            continue
        seq_id = int(m.group("seq_id"))
        by_seq.setdefault(seq_id, []).append(
            (e, m.group("kind"), m.group("from"), m.group("to"), e.notes)
        )

    rebuilt: Dict[int, _CommandRecord] = {}
    rebuild_ts_us = _now_us()
    for seq_id, rows in by_seq.items():
        first_entry, kind, first_from, first_to, first_notes = rows[0]
        if first_from != "<absent>" or first_to != "Loaded":
            raise ChainReplayError(
                f"seq_id={seq_id}: first chain row is "
                f"{first_from!r} -> {first_to!r}, expected '<absent>' -> 'Loaded' "
                f"(audit entry id={first_entry.id!r}) — chain corruption or "
                f"out-of-order replay"
            )

        payload, timeouts = _decode_load_notes(first_notes)
        if not first_notes:
            _LOG.warning(
                "command_verifier: rebuilt seq_id=%d (kind=%r) WITHOUT load "
                "metadata — using empty payload + default timeouts "
                "(audit entry id=%r predates J-R7.RULE66.COMMAND-VERIFIER."
                "CACHE-REBUILD; re-issue the command if the original "
                "timeouts mattered)",
                seq_id, kind, first_entry.id,
            )

        verifier = _build_verifier(timeouts, seq_id)
        last_event_dto: Optional[CommandTransitionEventDTO] = None
        last_ts_us = rebuild_ts_us
        last_deadline_utc: Optional[str] = None

        for row_entry, _row_kind, _row_from, row_to, row_notes in rows[1:]:
            method_name = _TO_STAGE_TO_METHOD.get(row_to)
            if method_name is None or method_name == "<ctor>":
                raise ChainReplayError(
                    f"seq_id={seq_id}: unknown to_stage {row_to!r} in audit "
                    f"row id={row_entry.id!r} — chain contains a stage the "
                    f"verifier does not implement"
                )
            method = getattr(verifier, method_name)
            persisted_ts_us, persisted_deadline_utc, persisted_reason, recognised = (
                _decode_transition_notes(row_notes)
            )
            # Synthetic monotonic timestamps for replay (originals are
            # boot-relative and cannot safely be reused after a machine
            # reboot.  The separately persisted UTC deadline is rebased
            # below onto this boot's monotonic clock.
            last_ts_us = _now_us()
            ts_ns = _us_to_ns(last_ts_us)
            try:
                if method_name in (
                    "mark_uplinked", "mark_acked", "mark_executing",
                    "mark_completed", "mark_timeout",
                ):
                    ev = method(ts_ns)
                else:
                    # mark_nack / mark_rejected / mark_failed take (ts, reason)
                    reason = persisted_reason or row_notes or "<replayed>"
                    ev = method(ts_ns, reason)
            except cmd.CommandVerifierError as err:
                raise ChainReplayError(
                    f"seq_id={seq_id}: cannot replay transition to {row_to!r} "
                    f"(audit entry id={row_entry.id!r}): "
                    f"{type(err).__name__}: {err}"
                ) from err
            last_event_dto = _to_event_dto(ev, fallback_stage=row_to)

            # New rows carry an exact deadline projection.  Legacy rows did
            # not; derive a conservative bound from their second-resolution
            # audit timestamp (+1 s prevents an early timeout caused by that
            # truncation).  Terminal stages deliberately clear the deadline.
            if persisted_deadline_utc is not None:
                last_deadline_utc = persisted_deadline_utc
            else:
                timeout_ms = _timeout_ms_for_stage(row_to, timeouts)
                if timeout_ms is None:
                    last_deadline_utc = None
                elif recognised:
                    raise ChainReplayError(
                        f"seq_id={seq_id}: timed stage {row_to!r} has no "
                        f"deadline in audit entry id={row_entry.id!r}"
                    )
                else:
                    try:
                        legacy_started = _parse_utc(row_entry.ts)
                    except ValueError as err:
                        raise ChainReplayError(
                            f"seq_id={seq_id}: malformed audit timestamp in "
                            f"entry id={row_entry.id!r}"
                        ) from err
                    legacy_deadline = legacy_started + timedelta(
                        milliseconds=timeout_ms + 1,
                        seconds=1,
                    )
                    last_deadline_utc = legacy_deadline.isoformat(
                        timespec="microseconds"
                    )

            # The persisted timestamp is evidence only; consuming it here
            # validates the schema and documents why native replay stays on a
            # fresh monotonic epoch.
            _ = persisted_ts_us

        deadline_monotonic_us: Optional[int] = None
        if last_deadline_utc is not None:
            try:
                remaining_us = max(
                    0,
                    int(
                        (_parse_utc(last_deadline_utc) - _now_utc())
                        .total_seconds()
                        * 1_000_000
                    ),
                )
            except ValueError as err:
                raise ChainReplayError(
                    f"seq_id={seq_id}: invalid persisted deadline"
                ) from err
            deadline_monotonic_us = _now_us() + remaining_us

        rec = _CommandRecord(
            seq_id=seq_id,
            kind=kind,
            payload=payload,
            timeouts=timeouts,
            verifier=verifier,
            created_at=first_entry.ts,
            created_by=first_entry.actor,
            last_event=last_event_dto,
            last_transition_us=last_ts_us,
            deadline_monotonic_us=deadline_monotonic_us,
            deadline_utc=last_deadline_utc,
        )
        rebuilt[seq_id] = rec

    if rebuilt:
        max_seq = max(rebuilt.keys())
        with _state.lock:
            _state.records.update(rebuilt)
            # Advance the seq allocator past anything already on disk so
            # the next `load_command` cannot collide with a replayed id.
            _state.next_seq_id = max(_state.next_seq_id, max_seq + 1)
        _LOG.info(
            "command_verifier: rebuilt %d record%s from audit chain "
            "(next seq_id resumes at %d)",
            len(rebuilt),
            "" if len(rebuilt) == 1 else "s",
            _state.next_seq_id,
        )
    return len(rebuilt)


def _ensure_records_hydrated() -> None:
    """Lazy: rebuild `_RECORDS` from the audit chain once per process.

    Called by every endpoint before touching `_RECORDS`. The
    `_REBUILT_FROM_CHAIN` sentinel keeps subsequent calls O(1).

    Mirrors `audit._ensure_db()` / `vehicles._ensure_db()` /
    `missions._ensure_db()` (Rule #23). MUST be called WITHOUT
    `_LOCK` held — the rebuild acquires the lock internally.
    """
    if _REBUILT_FROM_CHAIN[0]:
        return
    with _HYDRATE_LOCK:
        if _REBUILT_FROM_CHAIN[0]:
            return
        # Native bindings are required; surface as 503 if missing.
        _require_native()
        _rebuild_records_from_chain()
        _REBUILT_FROM_CHAIN[0] = True


# ---------------------------------------------------------------------------
# Atomic transition commit + automatic timeout watchdog
# ---------------------------------------------------------------------------

def _commit_transition_locked(
    rec: _CommandRecord,
    *,
    method_name: str,
    timestamp_us: int,
    reason: Optional[str],
    actor: str,
    observed_monotonic_us: int,
    observed_utc: datetime,
) -> CommandSnapshot:
    """Validate on a private candidate, persist audit, then publish.

    Caller MUST hold ``_state.lock``.  This ordering closes the old split
    transaction where native state mutated before the audit append and also
    serialises operator transitions against watchdog expiry (Rules #66/#70/#71).
    """
    from_stage = _stage_name(rec.verifier.stage())
    candidate = _clone_active_verifier(rec)
    event = _apply_transition(candidate, method_name, timestamp_us, reason)
    to_stage = _stage_name(candidate.stage())
    deadline_monotonic_us, deadline_utc = _deadline_for_transition(
        to_stage,
        rec.timeouts,
        event.timestamp_us,
        observed_monotonic_us,
        observed_utc,
    )
    transition_notes = _encode_transition_notes(
        timestamp_us=event.timestamp_us,
        deadline_utc=deadline_utc,
        reason=reason,
    )
    _audit_transition(
        actor=actor,
        seq_id=rec.seq_id,
        kind=rec.kind,
        from_stage=from_stage,
        to_stage=to_stage,
        reason=reason,
        notes_override=transition_notes,
    )

    # These assignments are the publish point.  Nothing observable changes if
    # validation or durable audit persistence raises above.
    rec.verifier = candidate
    rec.last_event = event
    rec.last_transition_us = event.timestamp_us
    rec.deadline_monotonic_us = deadline_monotonic_us
    rec.deadline_utc = deadline_utc
    return _snapshot(rec)


def _commit_transition(
    seq_id: int,
    *,
    method_name: str,
    timestamp_us: int,
    reason: Optional[str],
    actor: str,
) -> CommandSnapshot:
    observed_monotonic_us = _now_us()
    observed_utc = _now_utc()
    cmd = _require_native()
    expired_snapshot: Optional[CommandSnapshot] = None
    snapshot: Optional[CommandSnapshot] = None
    try:
        with _state.lock:
            rec = _get_record(seq_id)
            current_stage = rec.verifier.stage()
            if cmd.is_terminal(current_stage):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"CommandVerifier seq={seq_id}: cannot transition "
                        f"from terminal stage {_stage_name(current_stage)}"
                    ),
                )
            # A late ACK/failure report must not beat a deadline merely because
            # it arrived between 100 ms watchdog ticks.  Resolve expiry under
            # the same lock immediately before every non-timeout transition.
            if method_name != "mark_timeout":
                expired_snapshot = _expire_record_if_due_locked(
                    rec,
                    current_us=observed_monotonic_us,
                    current_utc=observed_utc,
                )
            if expired_snapshot is None:
                snapshot = _commit_transition_locked(
                    rec,
                    method_name=method_name,
                    timestamp_us=timestamp_us,
                    reason=reason,
                    actor=actor,
                    observed_monotonic_us=observed_monotonic_us,
                    observed_utc=observed_utc,
                )
    except cmd.CommandVerifierError as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    if expired_snapshot is not None:
        _broadcast_snapshot(expired_snapshot)
        raise HTTPException(
            status_code=409,
            detail=(
                f"CommandVerifier seq={seq_id}: verification window expired; "
                "command transitioned automatically to Timeout"
            ),
        )
    if snapshot is None:  # pragma: no cover - defensive invariant
        raise RuntimeError("command transition produced no snapshot")
    _broadcast_snapshot(snapshot)
    return snapshot


def _watchdog_failure_detail() -> Optional[str]:
    with _state.lock:
        return _state.watchdog_error


def _raise_if_watchdog_failed() -> None:
    detail = _watchdog_failure_detail()
    if detail is not None:
        raise HTTPException(
            status_code=503,
            detail=f"command timeout watchdog failed: {detail}",
        )


def _expire_record_if_due_locked(
    rec: _CommandRecord,
    *,
    current_us: int,
    current_utc: datetime,
) -> Optional[CommandSnapshot]:
    """Commit automatic Timeout for one due record; caller holds state lock."""
    stage = _stage_name(rec.verifier.stage())
    timeout_ms = _timeout_ms_for_stage(stage, rec.timeouts)
    if timeout_ms is None:
        return None

    # Always consume the native predicate in production.  The rebased durable
    # deadline is additionally needed after a machine reboot, when monotonic
    # time belongs to a new epoch.
    native_due = bool(rec.verifier.is_timeout_due(_us_to_ns(current_us)))
    durable_due = (
        rec.deadline_monotonic_us is not None
        and current_us >= rec.deadline_monotonic_us
    )
    if not native_due and not durable_due:
        return None

    reason = (
        f"automatic timeout: {stage} exceeded "
        f"{timeout_ms} ms verification window"
    )
    return _commit_transition_locked(
        rec,
        method_name="mark_timeout",
        timestamp_us=current_us,
        reason=reason,
        actor=_AUTOMATIC_TIMEOUT_ACTOR,
        observed_monotonic_us=current_us,
        observed_utc=current_utc,
    )


def _sweep_due_timeouts(
    *,
    now_us: Optional[int] = None,
    now_utc: Optional[datetime] = None,
) -> List[CommandSnapshot]:
    """Expire every due active command in deterministic ``seq_id`` order.

    The native predicate is evaluated for every timed stage.  The persisted,
    rebased monotonic deadline is the restart-safe companion: after an OS
    reboot the old native monotonic epoch is intentionally not reused.
    """
    _ensure_records_hydrated()
    current_us = _now_us() if now_us is None else now_us
    current_utc = _now_utc() if now_utc is None else now_utc
    committed: List[CommandSnapshot] = []
    cmd = _require_native()
    try:
        with _state.lock:
            for seq_id in sorted(_state.records):
                rec = _state.records[seq_id]
                expired = _expire_record_if_due_locked(
                    rec,
                    current_us=current_us,
                    current_utc=current_utc,
                )
                if expired is not None:
                    committed.append(expired)
    except cmd.CommandVerifierError as err:
        # A due check and transition are performed under the same lock; a
        # native rejection here means cache/native invariants have diverged.
        raise RuntimeError(
            f"command timeout watchdog invariant failure: {err}"
        ) from err

    for snapshot in committed:
        _broadcast_snapshot(snapshot)
    return committed


async def _timeout_watchdog_loop() -> None:
    while True:
        await asyncio.sleep(_TIMEOUT_WATCHDOG_INTERVAL_S)
        await asyncio.to_thread(_sweep_due_timeouts)


def _watchdog_done(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is None:
        exc = RuntimeError("watchdog exited unexpectedly")
    detail = f"{type(exc).__name__}: {exc}"
    with _state.lock:
        _state.watchdog_error = detail
    _LOG.critical(
        "command timeout watchdog stopped: %s",
        detail,
        exc_info=(type(exc), exc, exc.__traceback__),
    )


@router.on_event("startup")
async def _start_timeout_watchdog() -> None:
    """Start the server-owned timeout evaluator and sweep overdue rows once."""
    global _MAIN_LOOP, _TIMEOUT_WATCHDOG_TASK
    _MAIN_LOOP = asyncio.get_running_loop()
    with _state.lock:
        _state.watchdog_error = None
    await asyncio.to_thread(_ensure_records_hydrated)
    overdue = await asyncio.to_thread(_sweep_due_timeouts)
    # ``_sweep_due_timeouts`` already broadcasts; the local value makes the
    # startup side effect explicit and keeps exceptions fail-loud.
    _ = overdue
    if _TIMEOUT_WATCHDOG_TASK is None or _TIMEOUT_WATCHDOG_TASK.done():
        _TIMEOUT_WATCHDOG_TASK = asyncio.create_task(
            _timeout_watchdog_loop(),
            name="command-timeout-watchdog",
        )
        _TIMEOUT_WATCHDOG_TASK.add_done_callback(_watchdog_done)


@router.on_event("shutdown")
async def _stop_timeout_watchdog() -> None:
    global _TIMEOUT_WATCHDOG_TASK
    task = _TIMEOUT_WATCHDOG_TASK
    _TIMEOUT_WATCHDOG_TASK = None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("", response_model=CommandSnapshot, status_code=201)
def load_command(
    body: CommandLoadRequest,
    actor: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> CommandSnapshot:
    """Load a new command into the queue (initial stage = Loaded).

    Audit chain is appended **before** the in-memory record is created
    (Rule #3 — backend-first, audit before state mutation). The audit
    row's `notes` field carries a JSON-encoded `{payload, timeouts}`
    blob so the post-restart cache rebuild restores full record
    fidelity (Rule #66 — J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD).
    """
    _ensure_records_hydrated()
    _raise_if_watchdog_failed()
    timeouts = body.timeouts_ms or CommandTimeoutsDTO()
    seq_id = _next_seq_id()
    payload_dict = dict(body.payload)

    load_entry = _audit_transition(
        actor=actor, seq_id=seq_id, kind=body.kind,
        from_stage="<absent>", to_stage="Loaded",
        reason=None,
        notes_override=_encode_load_notes(payload_dict, timeouts),
    )

    verifier = _build_verifier(timeouts, seq_id)
    # Match the audit chain's `ts` format (RFC 3339 explicit-offset)
    # so the post-restart cache rebuild can reconstruct the SAME
    # `created_at` field byte-for-byte from the chain row.
    created_at = load_entry.ts
    rec = _CommandRecord(
        seq_id=seq_id,
        kind=body.kind,
        payload=payload_dict,
        timeouts=timeouts,
        verifier=verifier,
        created_at=created_at,
        created_by=actor,
        last_transition_us=_now_us(),
    )
    with _state.lock:
        _state.records[seq_id] = rec
        snapshot = _snapshot(rec)
    _broadcast_snapshot(snapshot)
    return snapshot


@router.get("", response_model=CommandsResponse)
def list_commands(
    _: str = Depends(current_user),
) -> CommandsResponse:
    """List every active + terminal command in the in-memory cache."""
    _ensure_records_hydrated()
    _raise_if_watchdog_failed()
    _sweep_due_timeouts()
    with _state.lock:
        snaps = [_snapshot(rec) for rec in _state.records.values()]
    snaps.sort(key=lambda s: s.seq_id)
    return CommandsResponse(commands=snaps)


@router.get("/{seq_id}", response_model=CommandSnapshot)
def get_command(
    seq_id: int,
    _: str = Depends(current_user),
) -> CommandSnapshot:
    _ensure_records_hydrated()
    _raise_if_watchdog_failed()
    _sweep_due_timeouts()
    with _state.lock:
        return _snapshot(_get_record(seq_id))


# ---- Forward transitions (Loaded -> Uplinked -> Acked -> Exec -> Completed) ----

def _forward_transition(
    seq_id: int,
    body: CommandTransitionRequest,
    method_name: str,
    actor: str,
) -> CommandSnapshot:
    _ensure_records_hydrated()
    _raise_if_watchdog_failed()
    ts_us = body.timestamp_us if body.timestamp_us is not None else _now_us()
    return _commit_transition(
        seq_id,
        method_name=method_name,
        timestamp_us=ts_us,
        reason=None,
        actor=actor,
    )


@router.post("/{seq_id}/uplink", response_model=CommandSnapshot)
def mark_uplink(
    seq_id: int, body: CommandTransitionRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _forward_transition(seq_id, body, "mark_uplinked", actor)


@router.post("/{seq_id}/ack", response_model=CommandSnapshot)
def mark_ack(
    seq_id: int, body: CommandTransitionRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _forward_transition(seq_id, body, "mark_acked", actor)


@router.post("/{seq_id}/executing", response_model=CommandSnapshot)
def mark_executing(
    seq_id: int, body: CommandTransitionRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _forward_transition(seq_id, body, "mark_executing", actor)


@router.post("/{seq_id}/completed", response_model=CommandSnapshot)
def mark_completed(
    seq_id: int, body: CommandTransitionRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _forward_transition(seq_id, body, "mark_completed", actor)


# ---- Failure transitions (any non-terminal -> {Timeout|Nack|Rejected|Failed}) -

def _failure_transition(
    seq_id: int,
    body: CommandFailureRequest,
    method_name: str,
    actor: str,
) -> CommandSnapshot:
    _ensure_records_hydrated()
    _raise_if_watchdog_failed()
    ts_us = body.timestamp_us if body.timestamp_us is not None else _now_us()
    return _commit_transition(
        seq_id,
        method_name=method_name,
        timestamp_us=ts_us,
        reason=body.reason,
        actor=actor,
    )


@router.post("/{seq_id}/timeout", response_model=CommandSnapshot)
def mark_timeout(
    seq_id: int, body: CommandFailureRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _failure_transition(seq_id, body, "mark_timeout", actor)


@router.post("/{seq_id}/nack", response_model=CommandSnapshot)
def mark_nack(
    seq_id: int, body: CommandFailureRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _failure_transition(seq_id, body, "mark_nack", actor)


@router.post("/{seq_id}/rejected", response_model=CommandSnapshot)
def mark_rejected(
    seq_id: int, body: CommandFailureRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _failure_transition(seq_id, body, "mark_rejected", actor)


@router.post("/{seq_id}/failed", response_model=CommandSnapshot)
def mark_failed(
    seq_id: int, body: CommandFailureRequest,
    actor: str = Depends(require_role("operator", "flight_director")),
) -> CommandSnapshot:
    return _failure_transition(seq_id, body, "mark_failed", actor)


# ---------------------------------------------------------------------------
# WebSocket — live transition push (J-R5.12.GAP6.WS-PUSH)
# ---------------------------------------------------------------------------

@router.websocket("/ws")
async def commands_stream(ws: WebSocket) -> None:
    """Subscribe to live command-transition updates.

    Auth is via ``?token=...`` query string (browsers can't set headers
    on WS — same auth model as `gcs.gcs_stream` for consistency).

    Server emits (Rule #14 + Rule #53 cross-protocol parity — the
    `snapshot` field shape is byte-identical to the REST
    `CommandSnapshot` returned by `GET /api/commands/<seq_id>`):

        {type: "joined",   snapshots: [<CommandSnapshot dict>, ...]}
            — sent ONCE on connect, full current cache (sticky reconnect)
        {type: "snapshot", snapshot: <CommandSnapshot dict>}
            — sent on every transition (load/forward/failure)
        {type: "error",    detail: "..."}
            — sent on internal error before close

    Client → server frames are ignored. Commands go via REST so the
    audit chain stays single-writer (DAL-A: no command originates
    from the WS path, ever).
    """
    token = ws.query_params.get("token")
    if not token:
        await ws.close(code=4401)
        return
    try:
        verify_token(token)
    except HTTPException:
        await ws.close(code=4401)
        return

    await ws.accept()

    # Hydrate the cache before snapshotting so a freshly-restarted
    # server doesn't ship an empty `joined` frame while the audit
    # chain has open commands. The first WS subscriber after restart
    # pays the hydration cost; subsequent subscribers hit the warm
    # cache (Rule #66 lazy hydration semantics).
    try:
        if _HAVE_NATIVE:
            _ensure_records_hydrated()
            _raise_if_watchdog_failed()
            _sweep_due_timeouts()
        with _state.lock:
            initial = [
                _snapshot(rec).model_dump(mode="json", by_alias=False)
                for rec in _state.records.values()
            ]
        initial.sort(key=lambda s: s["seq_id"])
    except Exception as exc:  # allow-silent-except: NOT silent — the failure is logged AND propagated to the WS client via an {"type":"error"} frame + close(code=1011); the trailing return only exits after the consumer is told (J-R7.RULE66)
        _LOG.exception("commands ws hydration failed")
        try:
            await ws.send_json({"type": "error", "detail": str(exc)})
        finally:
            await ws.close(code=1011)
        return

    queue = _subscribe_ws()

    try:
        await ws.send_json({"type": "joined", "snapshots": initial})
    except Exception:  # allow-silent-except: "joined" send failed ⇒ client already gone; unsubscribe + return is correct teardown
        _unsubscribe_ws(queue)
        return

    async def pump_outgoing() -> None:
        while True:
            msg = await queue.get()
            await ws.send_json(msg)

    async def absorb_incoming() -> None:
        # No client → server commands (DAL-A: REST is the only writer).
        # Receiving keeps the connection alive + surfaces disconnects.
        while True:
            await ws.receive_text()

    pump = asyncio.create_task(pump_outgoing())
    absorb = asyncio.create_task(absorb_incoming())
    try:
        _done, pending = await asyncio.wait(
            {pump, absorb}, return_when=asyncio.FIRST_COMPLETED
        )
        for t in pending:
            t.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        _unsubscribe_ws(queue)
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            _LOG.exception("commands ws close failed")


# ---------------------------------------------------------------------------
# Test hooks
# ---------------------------------------------------------------------------

def _reset_for_tests() -> None:
    """Drop the in-memory store + flip the hydration sentinel back to
    false so each test starts from a clean cache.

    Used by ``conftest`` fixtures. Does NOT touch the audit chain — that
    is owned by ``audit._reset_for_tests()`` (which the same fixtures
    chain together).
    """
    with _state.lock:
        _state.records.clear()
        _state.next_seq_id = 1
        _state.watchdog_error = None
        _REBUILT_FROM_CHAIN[0] = False
    # WS subscribers are owned by their handlers; tests that exercise
    # the WS path mount their own queue+drain. Drop any leftovers from
    # a previous test that didn't tear down cleanly to avoid cross-test
    # bleed (each fresh test sees an empty broadcaster).
    with _SUBSCRIBERS_LOCK:
        _SUBSCRIBERS.clear()
    # Clear the captured loop reference so the next WS connect in a
    # fresh TestClient captures THAT client's loop (different test
    # → different ASGI app → different loop).
    global _MAIN_LOOP
    _MAIN_LOOP = None


def _simulate_restart_for_tests() -> None:
    """Wipe the in-memory cache + hydration sentinel WITHOUT touching
    the audit chain — mirrors a process restart.

    Test idiom: write some commands via the live endpoints, call this,
    then call any endpoint to trigger lazy rehydration from the
    persisted chain. Used by ``test_command_verifier_cache_rebuild.py``.
    """
    with _state.lock:
        _state.records.clear()
        _state.next_seq_id = 1
        _state.watchdog_error = None
        _REBUILT_FROM_CHAIN[0] = False


__all__ = [
    "router",
    "CommandTimeoutsDTO",
    "CommandLoadRequest",
    "CommandTransitionRequest",
    "CommandFailureRequest",
    "CommandSnapshot",
    "CommandTransitionEventDTO",
    "CommandsResponse",
]
