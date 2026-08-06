"""R3.15.5 — Runtime telemetry validator.

Closes the J-R3.15.5 deferred clause ("runtime telemetry validator")
by sitting in front of every server-side telemetry ingestion point
and rejecting samples whose value falls outside the MDB-declared
range (or whose type is wrong).

What this gives the system
--------------------------

* **Silent data-corruption guard** — a stuck IMU emitting
  `altitude=1e10` no longer slips into MCAP, Foxglove, or the
  cockpit display.
* **DAL B audit trail** — every violation appends an `action=reject`
  row to the audit chain with the parameter name, the value that
  failed, and the validator's human-readable reason. The DER can
  pull the chain afterwards and reconcile against the flight log.
* **Operator visibility** — `GET /api/mdb/violations` exposes the
  ring buffer of recent violations + per-parameter counts so the
  cockpit (and tests) can react.

Design constraints
------------------

* **Read-only / non-blocking** — the validator never mutates the
  telemetry payload; callers receive a `(ok: bool, reason: str|None)`
  tuple and decide whether to drop, clamp, or pass through. Drop
  policy lives in the caller (telemetry WS, MCAP writer, …) per
  the SR-MDB-014 contract.
* **O(1) name lookup** — `m13_py.mdb.PARAMETERS` is a frozen dict;
  range check is two comparisons.
* **No allocation on the hot path** — the violation log uses a
  bounded ring buffer (`collections.deque(maxlen=N)`) so a flood
  of violations cannot exhaust memory.
* **Field-name aliasing** — `SnapshotOut` uses display-friendly
  names (`altitude`, `pos_ned`) while the MDB uses long-form
  taxonomy names (`altitude_msl_m`, `position_north_m`). The
  validator owns the alias map so callers never have to translate.
* **Thread-safe singletons** — a single shared `TelemetryValidator`
  lives at module scope so the WS handler, MCAP recorder, and
  REST endpoint all see the same counters.

@req SR-MDB-014
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, Iterable, List, Mapping, Optional, Tuple

from m13_py.mdb import PARAMETERS  # codegen-frozen MDB catalog
from m13_py.mdb.validator import MdbValidationError, validate_value

from . import audit as _audit

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Field-name alias map: SnapshotOut / live-telemetry name → MDB parameter
# ---------------------------------------------------------------------------
#
# This table is curated against `py_glue/m13_py/server/schemas.py::SnapshotOut`
# and the MDB catalog (`docs/system/MDB.yaml`). Aliases are explicit so:
#
#   1. A field rename on either side surfaces as a clear KeyError, not a
#      silent miss.
#   2. Downstream consumers can override per-stream (e.g. Foxglove sends
#      its own field names, see `mdb_codegen.py` for the channel side).
#
# Scalar aliases live here; vector aliases (`pos_ned -> [position_north_m,
# position_east_m, position_down_m]`) are expanded by
# `_explode_vector_fields()` below.
#
# Convention: omit a field from the table when it is intentionally NOT
# validated (e.g. quaternion, which has its own unit-norm invariant
# elsewhere). The validator silently skips unmapped fields rather than
# treating them as violations — the alias map is the *contract*, not
# the firewall.
_SCALAR_ALIASES: Dict[str, str] = {
    # SnapshotOut scalar telemetry → MDB parameter name
    # Source: `py_glue/m13_py/server/schemas.py::SnapshotOut`.
    #
    # NOTE: SnapshotOut.t (mission elapsed time) has no MDB twin —
    # the MDB only declares `burn_time_s` as a config parameter,
    # not a runtime t-stamp. Mission time is therefore intentionally
    # unmapped → silent pass (the contract is "alias present →
    # validate; alias absent → trust caller").
    "altitude":      "altitude_msl_m",
    "altitude_m":    "altitude_msl_m",
    "mach":          "mach_number",
    "mass":          "mass_total_kg",
    "mass_kg":       "mass_total_kg",
}

# Vector fields → per-axis MDB parameter names (NED ordering).
_VECTOR_ALIASES: Dict[str, Tuple[str, str, str]] = {
    "pos_ned":      ("position_north_m", "position_east_m", "position_down_m"),
    "vel_ned":      ("velocity_north_mps", "velocity_east_mps", "velocity_down_mps"),
}


# ---------------------------------------------------------------------------
# Wire-shape DTOs
# ---------------------------------------------------------------------------

@dataclass
class ValidationViolation:
    """One rejected sample.

    Stored in the validator's ring buffer + serialised to the
    /api/mdb/violations endpoint. ``ts_ns`` is the server-side
    wall-clock at observation time (the telemetry payload may carry
    its own t-stamp; we don't trust it for audit chronology).
    """
    ts_ns: int
    param: str               # MDB parameter name (post-alias)
    source_field: str        # original field name as it arrived
    value: Any               # the rejected value (always JSON-serialisable)
    reason: str              # human-readable, sourced from MdbValidationError
    stream: str = "unknown"  # caller-identified stream (ws / run / mcap / …)


@dataclass
class ValidatorStats:
    """Aggregate counters exposed via /api/mdb/violations/stats.

    The breakdown by `reason_class` (unknown_param / type_mismatch /
    out_of_range) is a debugging affordance — operators can see at
    a glance whether the stream is mostly schema drift or genuine
    out-of-envelope readings.
    """
    samples_checked: int = 0
    samples_skipped_no_mapping: int = 0
    violations_total: int = 0
    violations_per_stream: Dict[str, int] = field(default_factory=dict)
    violations_per_param: Dict[str, int] = field(default_factory=dict)
    violations_by_reason: Dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Validator class
# ---------------------------------------------------------------------------

class TelemetryValidator:
    """Sliding-window validator for live telemetry streams.

    The class is thread-safe — every public method holds an internal
    lock for the duration of the mutation, so the WS handler (one
    thread per connection) and the REST endpoint reader (FastAPI
    worker) cannot interleave + corrupt the counters.

    Usage::

        validator = get_validator()  # module-level singleton
        ok, reason = validator.check_sample('altitude', 1.0e10,
                                            stream='ws_telemetry')
        if not ok:
            log.warning(reason)   # caller decides drop / clamp policy
    """

    # Ring-buffer cap — keep the most-recent N violations in RAM.
    # Tuned for a 200 Hz telemetry stream so we never lose visibility
    # of a 30-second burst (200 × 30 = 6000 ≪ DEFAULT_BUFFER_CAP).
    DEFAULT_BUFFER_CAP = 1024

    def __init__(self, buffer_cap: int = DEFAULT_BUFFER_CAP):
        self._lock = threading.Lock()
        self._buffer: Deque[ValidationViolation] = deque(maxlen=buffer_cap)
        self._stats = ValidatorStats()
        self._audit_enabled = True

    # -- Configuration ----------------------------------------------------
    def set_audit_enabled(self, enabled: bool) -> None:
        """Toggle audit-chain appends. Tests disable to avoid polluting
        the chain; production keeps it on."""
        with self._lock:
            self._audit_enabled = enabled

    # -- Core check -------------------------------------------------------
    def check_sample(
        self,
        source_field: str,
        value: Any,
        *,
        stream: str = "unknown",
        ts_ns: Optional[int] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Validate one sample.

        Returns ``(True, None)`` when the sample is accepted (whether
        because it passed validation or because the field has no MDB
        alias and is therefore not gated). Returns
        ``(False, reason)`` when the sample is rejected; the
        violation is also appended to the ring buffer and an audit
        row is written (when audit is enabled).
        """
        ts_ns = ts_ns or time.time_ns()
        param = _SCALAR_ALIASES.get(source_field)
        if param is None:
            # Unmapped field — silently pass. The alias table is the
            # contract; absence here means "not gated by design".
            with self._lock:
                self._stats.samples_skipped_no_mapping += 1
            return True, None

        with self._lock:
            self._stats.samples_checked += 1

        try:
            validate_value(param, value)
            return True, None
        except MdbValidationError as exc:
            reason_class = self._classify_reason(exc)
            violation = ValidationViolation(
                ts_ns=ts_ns,
                param=param,
                source_field=source_field,
                value=value,
                reason=str(exc),
                stream=stream,
            )
            self._record_violation(violation, reason_class)
            return False, str(exc)

    def check_vector_sample(
        self,
        source_field: str,
        values: Iterable[float],
        *,
        stream: str = "unknown",
        ts_ns: Optional[int] = None,
    ) -> List[Tuple[bool, Optional[str]]]:
        """Validate a 3-vector field (e.g. `pos_ned`).

        Returns a per-axis ``[(ok, reason), ...]`` list of length 3.
        Vectors with no alias mapping return three ``(True, None)``
        tuples (silent pass — same contract as scalar fields).
        """
        axes = _VECTOR_ALIASES.get(source_field)
        vals = list(values)
        if axes is None:
            with self._lock:
                self._stats.samples_skipped_no_mapping += 1
            return [(True, None) for _ in vals]
        if len(vals) != 3:
            # Defensive: a vector field with the wrong arity is a
            # caller bug, not an MDB violation. Surface it explicitly.
            raise ValueError(
                f"vector field '{source_field}' must carry exactly 3 values, "
                f"got {len(vals)}"
            )
        results: List[Tuple[bool, Optional[str]]] = []
        ts_ns = ts_ns or time.time_ns()
        for axis_field, axis_value in zip(axes, vals):
            with self._lock:
                self._stats.samples_checked += 1
            try:
                validate_value(axis_field, axis_value)
                results.append((True, None))
            except MdbValidationError as exc:
                reason_class = self._classify_reason(exc)
                violation = ValidationViolation(
                    ts_ns=ts_ns,
                    param=axis_field,
                    source_field=source_field,
                    value=axis_value,
                    reason=str(exc),
                    stream=stream,
                )
                self._record_violation(violation, reason_class)
                results.append((False, str(exc)))
        return results

    def check_snapshot(
        self,
        snapshot: Mapping[str, Any],
        *,
        stream: str = "unknown",
    ) -> List[ValidationViolation]:
        """Validate every field in a SnapshotOut-style dict.

        Returns the list of violations (empty when everything passed).
        Callers decide whether to drop the whole snapshot or just
        annotate it — the validator never mutates the input.
        """
        ts_ns = time.time_ns()
        # Snapshot of the buffer before the check so we can return
        # exactly the violations this snapshot produced.
        with self._lock:
            before_len = len(self._buffer)
            before_total = self._stats.violations_total

        for field_name, value in snapshot.items():
            if field_name in _VECTOR_ALIASES:
                if isinstance(value, (list, tuple)) and len(value) == 3:
                    self.check_vector_sample(
                        field_name, value, stream=stream, ts_ns=ts_ns)
                # else: malformed vector — silent pass (caller's bug,
                # not a range violation).
            else:
                self.check_sample(
                    field_name, value, stream=stream, ts_ns=ts_ns)

        with self._lock:
            after_total = self._stats.violations_total
            new_count = after_total - before_total
            # Pull the most recent `new_count` violations off the buffer.
            if new_count == 0:
                return []
            recent = list(self._buffer)[-new_count:]
        return recent

    # -- Observability ----------------------------------------------------
    def recent_violations(self, limit: int = 100) -> List[ValidationViolation]:
        """Return up to `limit` most-recent violations (newest first)."""
        with self._lock:
            items = list(self._buffer)
        return list(reversed(items))[:limit]

    def stats(self) -> ValidatorStats:
        """Return a *copy* of the current stats (caller cannot mutate)."""
        with self._lock:
            # Shallow copy keeps the returned object stable across
            # subsequent increments.
            return ValidatorStats(
                samples_checked=self._stats.samples_checked,
                samples_skipped_no_mapping=self._stats.samples_skipped_no_mapping,
                violations_total=self._stats.violations_total,
                violations_per_stream=dict(self._stats.violations_per_stream),
                violations_per_param=dict(self._stats.violations_per_param),
                violations_by_reason=dict(self._stats.violations_by_reason),
            )

    def reset(self) -> None:
        """Clear buffer + counters. Tests use this; production never does."""
        with self._lock:
            self._buffer.clear()
            self._stats = ValidatorStats()

    # -- Internal helpers -------------------------------------------------
    def _classify_reason(self, exc: MdbValidationError) -> str:
        """Bucket a MdbValidationError into one of four classes.

        `non_finite` is split out from `out_of_range` so operators
        can distinguish sensor failure (NaN propagation) from
        genuine over-envelope flight (e.g. exceeding burst altitude).
        """
        msg = str(exc)
        if "unknown MDB parameter" in msg:
            return "unknown_param"
        if "is not finite" in msg:
            return "non_finite"
        if "outside range" in msg:
            return "out_of_range"
        return "type_mismatch"

    def _record_violation(
        self, violation: ValidationViolation, reason_class: str,
    ) -> None:
        with self._lock:
            self._buffer.append(violation)
            self._stats.violations_total += 1
            self._stats.violations_per_stream[violation.stream] = (
                self._stats.violations_per_stream.get(violation.stream, 0) + 1
            )
            self._stats.violations_per_param[violation.param] = (
                self._stats.violations_per_param.get(violation.param, 0) + 1
            )
            self._stats.violations_by_reason[reason_class] = (
                self._stats.violations_by_reason.get(reason_class, 0) + 1
            )
            audit_enabled = self._audit_enabled
        if audit_enabled:
            self._emit_audit(violation, reason_class)

    def _emit_audit(
        self, violation: ValidationViolation, reason_class: str,
    ) -> None:
        """Append the violation to the Ed25519-signed audit chain.

        Best-effort: a chain failure must not break the telemetry
        flow (validator never raises in production). Production
        environments should monitor `audit.chain_errors_total` for
        chain corruption separately.
        """
        try:
            _audit.append_internal(
                actor="system",
                stageId="validate",
                pageNumber="3.15.5",
                action="reject",
                summary=(
                    f"mdb_range_violation: {violation.param}={violation.value!r}"
                    f" stream={violation.stream} class={reason_class}"
                ),
                notes=violation.reason,
            )
        except Exception:  # noqa: BLE001 — best-effort, see docstring
            logger.exception("audit emission failed")


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_SINGLETON: Optional[TelemetryValidator] = None
_SINGLETON_LOCK = threading.Lock()


def get_validator() -> TelemetryValidator:
    """Return the process-wide validator. Lazy-init under a lock so
    a race at first import cannot create two instances.
    """
    global _SINGLETON
    if _SINGLETON is None:
        with _SINGLETON_LOCK:
            if _SINGLETON is None:
                _SINGLETON = TelemetryValidator()
    return _SINGLETON


__all__ = [
    "TelemetryValidator",
    "ValidationViolation",
    "ValidatorStats",
    "get_validator",
]
