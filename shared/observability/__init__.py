"""JIHAD Observability Infrastructure (Rule #33).

@req SR-DOC-MOCKDEBT-001

Founding session: J-R7.33.2 (2026-06-29) — closes
MOCK_DEBT::partition-builder-structured-logger-pending +
MOCK_DEBT::logger-free-text-15-files +
MOCK_DEBT::wall-clock-in-control-flow-debt.

Three things live here:

  * ``log_schema``      — Pydantic ``LogEntry`` model + ``EventType`` enum
                          (canonical taxonomy of structured log events).
                          The 6 mandatory fields enforced by Rule #33:
                            timestamp_us + correlation_id + level +
                            component + event_type + payload.

  * ``structured_logger`` — Python wrapper around ``logging.Logger`` that
                          REQUIRES every call carry ``event_type`` +
                          ``payload`` (forbids the free-text pattern
                          ``logger.info(f"...")``).  Emits JSON Lines
                          to a handler the caller installs.

The Rule #33 canonical text lives in ``AGENTS.md`` §1; this package
implements the infrastructure the rule mandates.

Public API (kept deliberately small until the wider sweep grows it):

    from observability import EventType, StructuredLogger

    log = StructuredLogger(component="cli.partition_builder")
    log.info(
        event_type=EventType.PARTITION_SIGNED,
        payload={"payload_bytes": 12345, "output_path": "out.bin"},
    )

For tick-loop call sites (flight code, DAL ≥ B) pass ``timestamp_us``
and ``correlation_id`` from a ``RunContext`` explicitly — see
``Rule #20`` shared determinism contract.  For CLI / server-startup
call sites omit them; the wrapper falls back to wall-clock + a
``cli_<component>_<pid>`` correlation id and stamps
``payload["_source"] = "wall_clock"`` for honest disclosure
(Rule #36).
"""
from __future__ import annotations

from .log_schema import EventType, LogEntry
from .structured_logger import StructuredLogger

__all__ = ["EventType", "LogEntry", "StructuredLogger"]
