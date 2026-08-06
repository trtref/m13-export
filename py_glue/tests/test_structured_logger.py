"""Unit tests for shared/observability/structured_logger.py (Rule #33 + #59).

@req SR-DOC-MOCKDEBT-001

Founding session: J-R7.33.2 (2026-06-29).  Rule #59 (Test-the-Tester)
mandates ≥ 5 unit tests for any new infrastructure component; this
suite covers:

  1. construction validates component name (negative + positive)
  2. emit requires event_type (positive + negative)
  3. CLI-fallback stamps wall-clock timestamp + _source (provenance)
  4. explicit timestamp_us bypasses the wall-clock fallback (no _source)
  5. JSON line shape is round-tripable through Pydantic
  6. log record level mapping (info/warn/error/exception)
  7. exception variant enriches payload with _exception_class
  8. payload mutation isolation (caller's dict not modified)
"""
from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path

import pytest


# ``shared/`` is a Python package (see shared/__init__.py); add the
# repo root to sys.path the same way test_bridge_v1_parity.py does so
# ``shared.observability`` is importable.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


from shared.observability import EventType, LogEntry, StructuredLogger  # noqa: E402
from shared.observability.log_schema import Level  # noqa: E402


# ── 1. construction validates component name ────────────────────────────
def test_construction_rejects_empty_component():
    with pytest.raises(ValueError, match="non-empty component"):
        StructuredLogger(component="")


def test_construction_rejects_uppercase_component():
    # Rule #33 mandates lowercase hierarchical dotted identifier.
    with pytest.raises(Exception):  # Pydantic ValidationError or ValueError
        StructuredLogger(component="CLI.Foo")


def test_construction_accepts_canonical_hierarchical_name():
    log = StructuredLogger(component="cli.partition_builder")
    assert log.component == "cli.partition_builder"


# ── 2. emit requires event_type ──────────────────────────────────────────
def test_info_without_event_type_raises_type_error():
    log = StructuredLogger(component="cli.test")
    with pytest.raises(TypeError):
        log.info(payload={"foo": "bar"})  # missing event_type


def test_info_with_event_type_succeeds():
    log = StructuredLogger(component="cli.test")
    # Should not raise — happy path.
    log.info(
        event_type=EventType.SERVER_DIAGNOSTIC, payload={"foo": "bar"}
    )


# ── 3. CLI-fallback stamps wall-clock timestamp + _source ───────────────
def test_cli_fallback_stamps_wall_clock_source():
    """Omitting timestamp_us triggers wall-clock fallback + provenance stamp."""
    captured = _capture_one_record(component="cli.partition_builder", level="info")

    log = StructuredLogger(component="cli.partition_builder", logger=captured["logger"])
    log.info(event_type=EventType.PARTITION_SIGNED, payload={"payload_bytes": 100})

    line = captured["stream"].getvalue().strip()
    entry = json.loads(line)
    assert entry["timestamp_us"] > 0  # wall clock in microseconds is enormous
    assert entry["payload"]["_source"] == "wall_clock"
    assert entry["correlation_id"].startswith("cli_cli.partition_builder_")


# ── 4. explicit timestamp_us bypasses fallback ──────────────────────────
def test_explicit_timestamp_us_no_wall_clock_stamp():
    """Caller-supplied timestamp_us means trust the caller — no provenance stamp."""
    captured = _capture_one_record(component="nav.ekf15", level="warn")

    log = StructuredLogger(component="nav.ekf15", logger=captured["logger"])
    log.warn(
        event_type=EventType.SERVER_DIAGNOSTIC,
        payload={"chi2": 18.5, "threshold_3sigma": 16.27},
        timestamp_us=23_394_000,
        correlation_id="mission_42_tick_1247",
    )

    entry = json.loads(captured["stream"].getvalue().strip())
    assert entry["timestamp_us"] == 23_394_000
    assert entry["correlation_id"] == "mission_42_tick_1247"
    # No _source stamp when caller supplied an explicit timestamp.
    assert "_source" not in entry["payload"]


# ── 5. round-trip through Pydantic ──────────────────────────────────────
def test_json_line_is_round_tripable_through_pydantic():
    captured = _capture_one_record(component="cli.test", level="info")

    log = StructuredLogger(component="cli.test", logger=captured["logger"])
    log.info(
        event_type=EventType.PARTITION_SIGNED,
        payload={"payload_bytes": 12345, "output_path": "out.bin"},
    )
    line = captured["stream"].getvalue().strip()
    # The emitted line MUST validate against LogEntry — no drift.
    entry = LogEntry.model_validate_json(line)
    assert entry.event_type == EventType.PARTITION_SIGNED
    assert entry.payload["payload_bytes"] == 12345


# ── 6. log record level mapping ─────────────────────────────────────────
@pytest.mark.parametrize(
    "method_name, expected_level",
    [
        ("debug", Level.DEBUG),
        ("info", Level.INFO),
        ("warn", Level.WARN),
        ("error", Level.ERROR),
    ],
)
def test_emit_methods_set_correct_level(method_name, expected_level):
    captured = _capture_one_record(component="cli.test", level=method_name)

    log = StructuredLogger(component="cli.test", logger=captured["logger"])
    method = getattr(log, method_name)
    method(event_type=EventType.SERVER_DIAGNOSTIC, payload={})

    entry = LogEntry.model_validate_json(captured["stream"].getvalue().strip())
    assert entry.level == expected_level


# ── 7. exception variant enriches payload ───────────────────────────────
def test_exception_enriches_payload_with_exception_class():
    captured = _capture_one_record(component="cli.test", level="error")

    log = StructuredLogger(component="cli.test", logger=captured["logger"])
    try:
        raise ValueError("test value error")
    except ValueError:
        log.exception(
            event_type=EventType.SERVER_DIAGNOSTIC,
            payload={"context": "boundary"},
        )

    entry = LogEntry.model_validate_json(captured["stream"].getvalue().strip())
    assert entry.level == Level.ERROR
    assert entry.payload["_exception_class"] == "ValueError"
    assert entry.payload["_exception_str"] == "test value error"
    assert entry.payload["context"] == "boundary"  # original kept


# ── 8. payload mutation isolation ───────────────────────────────────────
def test_payload_dict_is_not_mutated_by_emit():
    """Caller's payload dict must not be modified by the wrapper."""
    captured = _capture_one_record(component="cli.test", level="info")

    log = StructuredLogger(component="cli.test", logger=captured["logger"])
    payload = {"foo": "bar"}
    log.info(event_type=EventType.SERVER_DIAGNOSTIC, payload=payload)
    # The wrapper SHOULD have added _source to the emitted entry but
    # NOT to the caller's dict.
    assert "_source" not in payload
    assert payload == {"foo": "bar"}

    # And the emitted entry DOES have _source.
    entry = LogEntry.model_validate_json(captured["stream"].getvalue().strip())
    assert entry.payload["_source"] == "wall_clock"


# ── 9. extra fields on LogEntry forbidden (Rule #14) ─────────────────────
def test_log_entry_rejects_extra_fields():
    with pytest.raises(Exception):  # Pydantic ValidationError
        LogEntry.model_validate(
            {
                "timestamp_us": 100,
                "correlation_id": "x",
                "level": "INFO",
                "component": "cli.test",
                "event_type": "server_diagnostic",
                "payload": {},
                "extra_field": "should_be_rejected",
            }
        )


# ── helpers ──────────────────────────────────────────────────────────────
def _capture_one_record(component: str, level: str) -> dict:
    """Set up a one-shot in-memory log capture for the given component.

    Returns ``{"logger": <Logger>, "stream": <StringIO>}``.  The caller
    writes once and reads the stream to inspect the emitted line.
    """
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(message)s"))

    logger = logging.getLogger(f"_test_{component}_{level}")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return {"logger": logger, "stream": stream}
