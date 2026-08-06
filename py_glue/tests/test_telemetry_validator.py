"""Unit tests for `m13_py.server.telemetry_validator`.

Covers the SR-MDB-014 contract:
  * In-range samples pass silently.
  * Out-of-range samples are rejected + recorded in the ring buffer.
  * Unmapped fields silently pass (alias map is the contract).
  * Counters break down correctly per stream / param / reason.
  * Vector fields explode to per-axis MDB params.
  * Audit chain receives one row per violation when enabled.
  * Singleton hand-out is stable.

@req SR-MDB-014
"""
from __future__ import annotations

import math
import threading

import pytest

from m13_py.server.telemetry_validator import (
    TelemetryValidator,
    ValidationViolation,
    ValidatorStats,
    get_validator,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def validator() -> TelemetryValidator:
    """Fresh validator per test with audit disabled (we test audit
    integration separately in `test_audit_emission_*`)."""
    v = TelemetryValidator(buffer_cap=16)
    v.set_audit_enabled(False)
    return v


# ---------------------------------------------------------------------------
# 1. Happy path
# ---------------------------------------------------------------------------

def test_scalar_in_range_passes(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", 1500.0)
    assert ok is True
    assert reason is None
    stats = validator.stats()
    assert stats.samples_checked == 1
    assert stats.violations_total == 0


def test_scalar_at_lower_bound_passes(validator: TelemetryValidator) -> None:
    # altitude_msl_m range = (-500, 1000000)
    ok, _ = validator.check_sample("altitude", -500.0)
    assert ok is True


def test_scalar_at_upper_bound_passes(validator: TelemetryValidator) -> None:
    ok, _ = validator.check_sample("altitude", 1_000_000.0)
    assert ok is True


def test_scalar_mach_in_range(validator: TelemetryValidator) -> None:
    ok, _ = validator.check_sample("mach", 3.5)
    assert ok is True


# ---------------------------------------------------------------------------
# 2. Out-of-range rejection
# ---------------------------------------------------------------------------

def test_scalar_out_of_range_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", 1.0e10)
    assert ok is False
    assert reason is not None
    assert "outside range" in reason
    stats = validator.stats()
    assert stats.violations_total == 1
    assert stats.violations_by_reason["out_of_range"] == 1


def test_below_lower_bound_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", -1000.0)
    assert ok is False
    assert "outside range" in reason  # type: ignore[operator]


def test_mach_negative_rejected(validator: TelemetryValidator) -> None:
    # mach_number range = (0, 30)
    ok, reason = validator.check_sample("mach", -0.1)
    assert ok is False


def test_mach_excessive_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("mach", 100.0)
    assert ok is False
    assert "outside range" in reason  # type: ignore[operator]


# ---------------------------------------------------------------------------
# 3. Unmapped field — silent pass (alias map is the contract)
# ---------------------------------------------------------------------------

def test_unmapped_field_silently_passes(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("unicorn_field", 42.0)
    assert ok is True
    assert reason is None
    stats = validator.stats()
    assert stats.samples_checked == 0  # never even attempted
    assert stats.samples_skipped_no_mapping == 1
    assert stats.violations_total == 0


def test_quaternion_unmapped(validator: TelemetryValidator) -> None:
    """Quaternion has its own unit-norm invariant elsewhere — not
    gated here by design."""
    # `quat` is intentionally NOT in the alias map
    ok, _ = validator.check_sample("quat", [1, 0, 0, 0])
    assert ok is True


# ---------------------------------------------------------------------------
# 4. Type mismatch
# ---------------------------------------------------------------------------

def test_string_for_numeric_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", "not_a_number")
    assert ok is False
    assert "numeric" in reason  # type: ignore[operator]
    stats = validator.stats()
    assert stats.violations_by_reason["type_mismatch"] == 1


def test_bool_for_numeric_rejected(validator: TelemetryValidator) -> None:
    """Bool is a subclass of int in Python — we explicitly reject."""
    ok, reason = validator.check_sample("altitude", True)
    assert ok is False
    assert "bool" in reason  # type: ignore[operator]


# ---------------------------------------------------------------------------
# 5. Vector fields
# ---------------------------------------------------------------------------

def test_pos_ned_all_axes_valid(validator: TelemetryValidator) -> None:
    results = validator.check_vector_sample("pos_ned", [100.0, 200.0, -50.0])
    assert all(ok for ok, _ in results)
    stats = validator.stats()
    assert stats.samples_checked == 3
    assert stats.violations_total == 0


def test_pos_ned_one_axis_out_of_range(validator: TelemetryValidator) -> None:
    # position_down_m range = (-200000, 200000)
    results = validator.check_vector_sample("pos_ned", [100.0, 200.0, -1.0e9])
    assert results[0] == (True, None)
    assert results[1] == (True, None)
    assert results[2][0] is False
    assert "outside range" in results[2][1]  # type: ignore[index]
    stats = validator.stats()
    assert stats.violations_total == 1
    assert stats.violations_per_param["position_down_m"] == 1


def test_vel_ned_alias(validator: TelemetryValidator) -> None:
    results = validator.check_vector_sample("vel_ned", [1.0, 2.0, 3.0])
    assert all(ok for ok, _ in results)


def test_vector_wrong_arity_raises(validator: TelemetryValidator) -> None:
    """A 2-vector or 4-vector for a 3-axis field is a caller bug,
    not an MDB violation. Surface it explicitly."""
    with pytest.raises(ValueError, match="exactly 3 values"):
        validator.check_vector_sample("pos_ned", [1.0, 2.0])


def test_unmapped_vector_silently_passes(
    validator: TelemetryValidator,
) -> None:
    results = validator.check_vector_sample("force_ned", [1, 2, 3])
    assert all(ok for ok, _ in results)


# ---------------------------------------------------------------------------
# 6. Snapshot-level validation
# ---------------------------------------------------------------------------

def test_snapshot_all_valid_no_violations(
    validator: TelemetryValidator,
) -> None:
    snap = {
        "t": 10.5,           # unmapped — silent pass
        "pos_ned": [100.0, 200.0, -1500.0],
        "vel_ned": [50.0, -20.0, -100.0],
        "altitude": 1500.0,
        "mach": 0.85,
        "mass": 500.0,
        "quat": [1, 0, 0, 0],  # unmapped
    }
    violations = validator.check_snapshot(snap, stream="test_stream")
    assert violations == []


def test_snapshot_with_bad_altitude(validator: TelemetryValidator) -> None:
    snap = {
        "altitude": 1.0e9,  # way out of range
        "mach": 0.85,
    }
    violations = validator.check_snapshot(snap, stream="test_stream")
    assert len(violations) == 1
    assert violations[0].param == "altitude_msl_m"
    assert violations[0].stream == "test_stream"
    assert violations[0].source_field == "altitude"


def test_snapshot_with_bad_vector(validator: TelemetryValidator) -> None:
    snap = {
        "pos_ned": [1e9, 200.0, -100.0],
        "altitude": 1500.0,
    }
    violations = validator.check_snapshot(snap, stream="ws_telemetry")
    assert len(violations) == 1
    assert violations[0].source_field == "pos_ned"
    assert violations[0].param == "position_north_m"


def test_snapshot_with_malformed_vector_silently_skips(
    validator: TelemetryValidator,
) -> None:
    """A vector field whose value is not a 3-list is silently skipped,
    NOT counted as a violation (caller-bug separation)."""
    snap = {
        "pos_ned": "not a vector",
        "altitude": 1500.0,
    }
    violations = validator.check_snapshot(snap, stream="ws_telemetry")
    assert violations == []


def test_snapshot_returns_only_its_own_violations(
    validator: TelemetryValidator,
) -> None:
    """check_snapshot must return exactly the violations *this*
    snapshot produced, not the union with the ring buffer."""
    # Seed the buffer with an unrelated violation
    validator.check_sample("altitude", 1.0e10, stream="other")
    assert len(validator.recent_violations()) == 1
    # New snapshot with its own violation
    snap = {"mach": 999.0}
    new = validator.check_snapshot(snap, stream="ws_telemetry")
    assert len(new) == 1
    assert new[0].source_field == "mach"
    # Total buffer count is 2
    assert len(validator.recent_violations()) == 2


# ---------------------------------------------------------------------------
# 7. Counters / observability
# ---------------------------------------------------------------------------

def test_per_stream_breakdown(validator: TelemetryValidator) -> None:
    validator.check_sample("altitude", 1e10, stream="ws_telemetry")
    validator.check_sample("altitude", 1e10, stream="ws_telemetry")
    validator.check_sample("altitude", 1e10, stream="mcap")
    stats = validator.stats()
    assert stats.violations_per_stream["ws_telemetry"] == 2
    assert stats.violations_per_stream["mcap"] == 1


def test_per_param_breakdown(validator: TelemetryValidator) -> None:
    validator.check_sample("altitude", 1e10)
    validator.check_sample("mach", 1000.0)
    validator.check_sample("mach", -1.0)
    stats = validator.stats()
    assert stats.violations_per_param["altitude_msl_m"] == 1
    assert stats.violations_per_param["mach_number"] == 2


def test_reason_breakdown_mixes(validator: TelemetryValidator) -> None:
    validator.check_sample("altitude", 1e10)       # out_of_range
    validator.check_sample("altitude", "bad")       # type_mismatch
    validator.check_sample("altitude", True)        # type_mismatch (bool)
    stats = validator.stats()
    assert stats.violations_by_reason["out_of_range"] == 1
    assert stats.violations_by_reason["type_mismatch"] == 2


# ---------------------------------------------------------------------------
# 8. Ring buffer behaviour
# ---------------------------------------------------------------------------

def test_ring_buffer_caps_at_size() -> None:
    v = TelemetryValidator(buffer_cap=4)
    v.set_audit_enabled(False)
    for i in range(10):
        v.check_sample("altitude", 1e10 + i, stream="test")
    # Buffer holds only the most recent 4
    recent = v.recent_violations(limit=10)
    assert len(recent) == 4
    # Stats counter is total (10), not buffer size (4)
    assert v.stats().violations_total == 10


def test_recent_violations_newest_first(
    validator: TelemetryValidator,
) -> None:
    validator.check_sample("altitude", 1e10)
    validator.check_sample("mach", 1000.0)
    recent = validator.recent_violations(limit=10)
    assert recent[0].param == "mach_number"
    assert recent[1].param == "altitude_msl_m"


def test_recent_violations_respects_limit(
    validator: TelemetryValidator,
) -> None:
    for _ in range(5):
        validator.check_sample("altitude", 1e10)
    assert len(validator.recent_violations(limit=2)) == 2


# ---------------------------------------------------------------------------
# 9. Reset
# ---------------------------------------------------------------------------

def test_reset_clears_buffer_and_stats(
    validator: TelemetryValidator,
) -> None:
    validator.check_sample("altitude", 1e10)
    assert validator.stats().violations_total == 1
    validator.reset()
    s = validator.stats()
    assert s.violations_total == 0
    assert s.samples_checked == 0
    assert validator.recent_violations() == []


# ---------------------------------------------------------------------------
# 10. Thread safety smoke
# ---------------------------------------------------------------------------

def test_concurrent_check_is_safe() -> None:
    """Two threads pumping violations should not corrupt counters.

    The validator is documented as thread-safe; this smoke test
    catches obvious lock-ordering bugs (a full TSan run is in the
    /tsan sweep)."""
    v = TelemetryValidator(buffer_cap=1024)
    v.set_audit_enabled(False)

    N = 200

    def hammer(tag: str) -> None:
        for _ in range(N):
            v.check_sample("altitude", 1e10, stream=tag)

    t1 = threading.Thread(target=hammer, args=("A",))
    t2 = threading.Thread(target=hammer, args=("B",))
    t1.start(); t2.start()
    t1.join();  t2.join()

    s = v.stats()
    assert s.violations_total == 2 * N
    assert s.violations_per_stream["A"] == N
    assert s.violations_per_stream["B"] == N


# ---------------------------------------------------------------------------
# 11. Audit emission
# ---------------------------------------------------------------------------

def test_audit_emission_on_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    """A violation with audit enabled appends exactly one audit row.

    We patch `audit.append_internal` to count calls instead of
    touching the real Ed25519 chain.
    """
    captured: list[dict] = []

    def fake_append(**kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(
        "m13_py.server.telemetry_validator._audit.append_internal",
        fake_append,
    )
    v = TelemetryValidator()  # audit enabled by default
    v.check_sample("altitude", 1e10, stream="ws_telemetry")
    assert len(captured) == 1
    row = captured[0]
    assert row["action"] == "reject"
    assert row["stageId"] == "validate"
    assert row["pageNumber"] == "3.15.5"
    assert "altitude_msl_m" in row["summary"]
    assert "ws_telemetry" in row["summary"]
    assert "out_of_range" in row["summary"]


def test_audit_disabled_no_emission(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict] = []
    monkeypatch.setattr(
        "m13_py.server.telemetry_validator._audit.append_internal",
        lambda **kw: captured.append(kw),
    )
    v = TelemetryValidator()
    v.set_audit_enabled(False)
    v.check_sample("altitude", 1e10)
    assert captured == []


def test_audit_failure_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A chain corruption must not break the telemetry flow."""
    def broken_append(**kwargs):
        raise RuntimeError("simulated chain failure")
    monkeypatch.setattr(
        "m13_py.server.telemetry_validator._audit.append_internal",
        broken_append,
    )
    v = TelemetryValidator()
    # Must not raise
    ok, reason = v.check_sample("altitude", 1e10)
    assert ok is False
    # Counter still incremented
    assert v.stats().violations_total == 1


# ---------------------------------------------------------------------------
# 12. Singleton
# ---------------------------------------------------------------------------

def test_get_validator_returns_singleton() -> None:
    a = get_validator()
    b = get_validator()
    assert a is b


# ---------------------------------------------------------------------------
# 13. Edge cases — NaN / Inf
# ---------------------------------------------------------------------------

def test_nan_rejected(validator: TelemetryValidator) -> None:
    """NaN compared against a range is always False; the validator
    rejects NaN/±Inf explicitly so a stuck sensor cannot poison
    downstream consumers."""
    ok, reason = validator.check_sample("altitude", float("nan"))
    assert ok is False
    assert "not finite" in reason  # type: ignore[operator]
    stats = validator.stats()
    assert stats.violations_by_reason["non_finite"] == 1


def test_inf_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", math.inf)
    assert ok is False
    assert "not finite" in reason  # type: ignore[operator]


def test_neg_inf_rejected(validator: TelemetryValidator) -> None:
    ok, reason = validator.check_sample("altitude", -math.inf)
    assert ok is False
    assert "not finite" in reason  # type: ignore[operator]
