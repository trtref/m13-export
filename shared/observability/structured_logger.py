"""StructuredLogger — Python wrapper enforcing Rule #33.

@req SR-DOC-MOCKDEBT-001

Wraps ``logging.Logger`` so every emission carries the 6 mandatory
fields (timestamp_us + correlation_id + level + component + event_type +
payload) AND lands as one JSON Lines record per call.

Design (J-R7.33.2 founding):

  * **Backwards-compatible underneath**: the wrapper STILL uses
    ``logging.Logger`` so all the existing handlers / log-file plumbing
    keep working.  Each call emits a single JSON-Lines record at the
    requested level — downstream tooling (``jq``, MCAP archiver, etc.)
    consumes the structured payload; existing ``tail -f`` plumbing
    still sees one-line-per-event log lines.

  * **CLI-friendly fallback**: CLI tools (``partition_builder.py``,
    others) instantiate ``StructuredLogger(component="cli.<tool>")``
    without a ``RunContext``.  They omit ``timestamp_us`` /
    ``correlation_id`` on each call and the wrapper:
      - stamps ``timestamp_us = int(time.time() * 1e6)`` (wall clock)
      - stamps ``correlation_id = f"cli_<component>_{os.getpid()}"``
      - injects ``payload["_source"] = "wall_clock"`` so the JSON line
        is HONEST about the timestamp source (Rule #36 output
        provenance).

  * **Flight-tick-loop call sites** (DAL ≥ B) MUST pass
    ``timestamp_us=ctx.sim_time_us`` + ``correlation_id=ctx.correlation_id``
    explicitly — failure to do so leaves the wall-clock fallback in
    place and the gate ``tools/check_no_print_in_flight.py`` (planned
    J-R7.33.4) will catch any flight-code call site missing the
    explicit ``timestamp_us`` kwarg.

  * **No band-aid**: this wrapper does NOT silently swallow free-text
    messages.  Every public method REQUIRES ``event_type`` and
    ``payload`` keyword arguments — ``logger.info("foo")`` raises
    ``TypeError`` at the call site, surfacing the migration gap loudly
    (Rule #13 fail-loud).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Dict, Mapping, Optional

from .log_schema import EventType, Level, LogEntry


class StructuredLogger:
    """Wraps ``logging.Logger`` to enforce Rule #33's 6-field contract.

    Construct one per ``component`` (typically once per module, like
    the stdlib ``logging.getLogger(__name__)`` pattern):

        log = StructuredLogger(component="cli.partition_builder")
        log.info(
            event_type=EventType.PARTITION_SIGNED,
            payload={"payload_bytes": 12345, "output_path": "out.bin"},
        )

    Threadsafe to the same extent the underlying ``logging.Logger`` is
    (the stdlib Logger acquires its own internal lock on each emit).
    """

    __slots__ = ("_component", "_logger", "_correlation_fallback")

    def __init__(self, component: str, logger: Optional[logging.Logger] = None):
        """Instantiate with a hierarchical dotted component name.

        ``logger`` lets callers inject a pre-configured ``logging.Logger``
        (e.g. tests pass a memory handler; CLI tools accept the default
        which delegates to ``logging.getLogger(component)``).
        """
        # Validate component eagerly so the misuse surfaces at construction
        # rather than at the first emission (faster feedback for the
        # author — Rule #13 fail-loud).
        if not component or not isinstance(component, str):
            raise ValueError(
                "StructuredLogger requires a non-empty component name "
                "(e.g. 'cli.partition_builder', 'nav.ekf15')."
            )
        # Probe via the Pydantic model to enforce the component pattern
        # (lowercase hierarchical dotted identifier).
        # Cheaper than reinventing the regex here.
        _ = LogEntry(
            timestamp_us=0,
            correlation_id="_init",
            level=Level.INFO,
            component=component,
            event_type=EventType.SERVER_DIAGNOSTIC,
            payload={},
        )
        self._component = component
        self._logger = logger if logger is not None else logging.getLogger(component)
        self._correlation_fallback = f"cli_{component}_{os.getpid()}"

    @property
    def component(self) -> str:
        return self._component

    # ── public emission methods ──────────────────────────────────────────
    def debug(self, **kwargs: Any) -> None:
        self._emit(Level.DEBUG, **kwargs)

    def info(self, **kwargs: Any) -> None:
        self._emit(Level.INFO, **kwargs)

    def warn(self, **kwargs: Any) -> None:
        self._emit(Level.WARN, **kwargs)

    # Convenience alias matching stdlib ``logging.Logger.warning``.  Both
    # land at WARN level — kept so the migration sed/grep can use either.
    warning = warn

    def error(self, **kwargs: Any) -> None:
        self._emit(Level.ERROR, **kwargs)

    def exception(self, **kwargs: Any) -> None:
        """Like ``error`` but enriches ``payload`` with current exception info.

        Reads ``sys.exc_info()`` at call time — must be invoked from
        within an ``except`` block (matching the stdlib
        ``logging.Logger.exception`` contract).  The exception class
        name + str representation land in
        ``payload["_exception_class"]`` + ``payload["_exception_str"]``
        so downstream ``jq``-style aggregation works
        (Rule #13 + Rule #33 cross-reference).
        """
        exc_type, exc_value, _ = sys.exc_info()
        payload = dict(kwargs.pop("payload", {}) or {})
        if exc_type is not None:
            payload.setdefault("_exception_class", exc_type.__name__)
            payload.setdefault("_exception_str", str(exc_value))
        kwargs["payload"] = payload
        self._emit(Level.ERROR, **kwargs)

    # ── core emission helper ─────────────────────────────────────────────
    def _emit(
        self,
        level: Level,
        *,
        event_type: EventType,
        payload: Optional[Mapping[str, Any]] = None,
        timestamp_us: Optional[int] = None,
        correlation_id: Optional[str] = None,
    ) -> None:
        """Build a ``LogEntry`` + push to the underlying ``logging.Logger``.

        ``event_type`` + ``payload`` are required keyword-only arguments
        on every public method — omitting them raises ``TypeError``,
        surfacing the migration gap loudly (Rule #13).
        """
        if event_type is None:
            raise TypeError(
                f"StructuredLogger.{level.value.lower()} requires "
                "event_type=EventType.X (Rule #33 §5)."
            )

        # CLI fallback for the optional fields — see module docstring
        # for the provenance contract.  We always copy ``payload`` so
        # the caller's dict is not mutated (defensive, Rule #20-flavour).
        effective_payload: Dict[str, Any] = dict(payload or {})
        if timestamp_us is None:
            timestamp_us = int(time.time() * 1_000_000)
            # Stamp source ONLY when we fell back — explicit caller-supplied
            # ts means we trust the caller (typically RunContext.sim_time_us).
            effective_payload.setdefault("_source", "wall_clock")
        if correlation_id is None:
            correlation_id = self._correlation_fallback

        entry = LogEntry(
            timestamp_us=timestamp_us,
            correlation_id=correlation_id,
            level=level,
            component=self._component,
            event_type=event_type,
            payload=effective_payload,
        )
        # We hand the JSON line directly to ``logger.log()`` so existing
        # handlers see ONE JSON-Lines string as the message — no
        # downstream parsing required.  The level mapping to stdlib
        # integer levels is straightforward.
        stdlib_level = _LEVEL_TO_STDLIB[level]
        self._logger.log(stdlib_level, entry.to_json_line())


_LEVEL_TO_STDLIB = {
    Level.DEBUG: logging.DEBUG,
    Level.INFO: logging.INFO,
    Level.WARN: logging.WARNING,
    Level.ERROR: logging.ERROR,
}


__all__ = ["StructuredLogger"]
