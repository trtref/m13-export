"""JIHAD structured log schema — Rule #33 canonical 6-field LogEntry.

@req SR-DOC-MOCKDEBT-001

The ``LogEntry`` Pydantic model is the wire shape every structured log
must conform to.  The ``EventType`` enum is the closed-set taxonomy of
events the codebase emits.  New events extend the enum via PR + a row
in ``docs/system/LOG_EVENT_TAXONOMY.md`` (Rule #62 registry discipline).

Founding scope (J-R7.33.2): only the events required to migrate the 5
debt entries closed in this session are populated.  The wider sweep
(J-R7.33.3 + J-R7.33.4) grows the taxonomy as each `logger.X(f"...")`
site migrates.
"""
from __future__ import annotations

import enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field


class Level(str, enum.Enum):
    """Severity ladder — mirrors Python ``logging`` levels but constrained.

    DEBUG is the lowest; ERROR is the highest.  WARN (NOT WARNING) is the
    canonical spelling — keeps JSON Lines short and matches the
    convention in `core_cpp/include/jihad/observability/` (planned).
    """

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"


class EventType(str, enum.Enum):
    """Closed-set taxonomy of structured log events.

    Conventions:
      * UPPER_SNAKE name; ``lower_snake`` JSON value.
      * Subject_verb_outcome where possible:
        ``PARTITION_SIGNED`` (subject=partition, verb=signed, outcome=ok).
      * Failure variants end in ``_REJECTED`` / ``_FAILED`` /
        ``_TIMEOUT``.  Successful variants are bare past-participle.

    Founding instances (J-R7.33.2):
      * partition_builder.py — PARTITION_SIGNED + PARTITION_EMPTY_PAYLOAD_REJECTED
      * generic CLI/server diagnostic — SERVER_DIAGNOSTIC (escape hatch for
        non-event-typed informational logs during the wider sweep; the
        gate will narrow it as each call site gets a domain-specific
        EventType).
    """

    # ── partition_builder.py (J-R7.33.2 founding migration) ─────────────
    PARTITION_SIGNED = "partition_signed"
    PARTITION_EMPTY_PAYLOAD_REJECTED = "partition_empty_payload_rejected"

    # ── generic diagnostic escape hatch (wider-sweep migration aid) ─────
    #
    # SERVER_DIAGNOSTIC lets the J-R7.33.3 sweep land structured-logger
    # calls in ~15 server files without inventing 50 domain-specific
    # event types up front.  Each migrated call still ships a typed
    # ``payload`` dict (Rule #33 #5) so analytics work today; the event
    # type narrows to a domain-specific value as the call site's owner
    # picks one (Rule #62 registry).  Tracked in
    # MOCK_DEBT::logger-event-type-narrowing-followup (added by this
    # session).
    SERVER_DIAGNOSTIC = "server_diagnostic"


class LogEntry(BaseModel):
    """JSON-Lines wire shape for one structured log record.

    Rule #33 mandates 6 fields; this model enforces all 6 + rejects any
    extra at the boundary (``extra="forbid"``).  The model is the
    canonical schema for ``shared/observability/structured_logger.py``
    output AND for any future C++ mirror (``core_cpp/include/jihad/
    observability/log_schema.hpp``); the Rule #21 portability discipline
    will pair them once the C++ side lands.

    Field-level invariants:
      * ``timestamp_us`` ≥ 0 (negative timestamps are nonsensical;
        the wall-clock CLI fallback is always > 0 because Unix epoch).
      * ``component`` non-empty hierarchical dotted name
        (e.g. ``cli.partition_builder``, ``nav.ekf15``).
      * ``payload`` accepts any JSON-serialisable dict, but the
        StructuredLogger wrapper validates JSON-serialisability at
        emit time (cheaper than a Pydantic per-key validator and
        matches the JSON Lines on-wire contract).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    timestamp_us: int = Field(
        ...,
        ge=0,
        description=(
            "Microseconds since Unix epoch (CLI / server-startup) OR "
            "sim time microseconds (flight tick loop).  The "
            "``payload['_source']`` field disambiguates: 'wall_clock' "
            "for CLI fallback, 'sim_time' for tick loop (Rule #20 "
            "replay-deterministic logs)."
        ),
    )
    correlation_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description=(
            "Either ``<mission_id>_tick_<NNNN>`` (flight) or "
            "``cli_<tool>_<pid>`` (CLI fallback).  Empty / null is "
            "rejected at the boundary."
        ),
    )
    level: Level = Field(..., description="Severity ladder.")
    component: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$",
        description=(
            "Hierarchical dotted lowercase identifier — e.g. "
            "``cli.partition_builder``, ``nav.ekf15``, "
            "``server.missions``."
        ),
    )
    event_type: EventType = Field(
        ..., description="Closed-set taxonomy member."
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Structured key→value.  Keys SHOULD carry a unit suffix "
            "(Rule #25): ``payload_bytes`` not ``payload``, "
            "``timeout_ms`` not ``timeout``.  Free-text values "
            "discouraged but not forbidden (the value itself is "
            "free-form JSON — only the message-as-a-whole is "
            "structured)."
        ),
    )

    def to_json_line(self) -> str:
        """Serialise as a single JSON line (no trailing newline).

        Pydantic v2's ``model_dump_json`` is deterministic on the field
        set (matches the model definition order) — Rule #20 friendly.
        The caller appends ``\\n`` when writing to a stream.
        """
        return self.model_dump_json(by_alias=False, exclude_none=False)
