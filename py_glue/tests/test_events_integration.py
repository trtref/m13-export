"""R9.1.5 — Event extraction integration into the diagnostic pipeline.

Verifies that:
  1. ``diagnose()`` returns an ``events`` field in ``DiagnosticReport``.
  2. Events in the report are time-sorted.
  3. Phase-transition events appear for multi-phase logs.
  4. ``to_dict()`` includes the ``events`` key.
  5. All 9 existing rules still work when passed ``events`` kwarg
     (no regression from the try/except change).
  6. ``_rule_software_fault`` accepts ``events`` kwarg without crashing.
  7. ``_rule_software_fault`` fires on ``mpc_infeasible`` events alone
     (nominal frames + injected events → rule triggers).

@req SR-EVENTS-INTEGRATION-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import diagnostic
from m13_py.server.analysis import analyse
from m13_py.server.events import FlightEvent


# ---------------------------------------------------------------------------
# Frame fabricators (same pattern as test_diagnostic_wind.py)
# ---------------------------------------------------------------------------
def _nominal_boost_frame(t: float) -> dict:
    return {
        "t": t, "alt": 5.0 * t * t, "speed": 10.0 * t, "vz": 10.0 * t,
        "g": 1.5, "q": 1_000.0 * t, "thrust": 800.0,
        "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
        "lat": 0.0, "lon": 0.0, "phase": "boost",
    }


def _nominal_coast_frame(t: float) -> dict:
    return {
        "t": t, "alt": 500.0 + 80.0 * (t - 5.0), "speed": 50.0,
        "vz": 40.0 - 9.81 * (t - 5.0), "g": 1.0, "q": 5_000.0,
        "thrust": 0.0, "pitch": 85.0, "roll": 0.0, "yaw": 0.0,
        "lat": 0.0, "lon": 0.0, "phase": "coast",
    }


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> list[dict]:
    boost = [_nominal_boost_frame(0.05 * i) for i in range(1, n_boost + 1)]
    coast_t0 = 0.05 * n_boost
    coast = [_nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, n_coast + 1)]
    return boost + coast


# ---------------------------------------------------------------------------
# 1. diagnose() returns events field
# ---------------------------------------------------------------------------
def test_diagnose_returns_events_field() -> None:
    frames = _build_nominal_log()
    report = diagnostic.diagnose(frames, frames)
    assert hasattr(report, "events"), "DiagnosticReport must have events field"
    assert isinstance(report.events, list)


# ---------------------------------------------------------------------------
# 2. Events are time-sorted
# ---------------------------------------------------------------------------
def test_diagnose_events_sorted_by_time() -> None:
    frames = _build_nominal_log()
    report = diagnostic.diagnose(frames, frames)
    timestamps = [e["t"] for e in report.events]
    assert timestamps == sorted(timestamps), "events must be sorted by t"


# ---------------------------------------------------------------------------
# 3. Phase-transition events present
# ---------------------------------------------------------------------------
def test_diagnose_events_contain_phase_transitions() -> None:
    frames = _build_nominal_log()
    report = diagnostic.diagnose(frames, frames)
    kinds = {e["kind"] for e in report.events}
    assert "phase_transition" in kinds, (
        f"expected phase_transition in {kinds}"
    )


# ---------------------------------------------------------------------------
# 4. to_dict() includes events
# ---------------------------------------------------------------------------
def test_to_dict_includes_events() -> None:
    frames = _build_nominal_log()
    report = diagnostic.diagnose(frames, frames)
    d = report.to_dict()
    assert "events" in d, "to_dict() must include events key"
    assert isinstance(d["events"], list)
    for ev in d["events"]:
        assert "kind" in ev
        assert "t" in ev
        assert "severity" in ev


# ---------------------------------------------------------------------------
# 5. All 9 rules still work with events (no regression)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "rule",
    diagnostic._RULES,
    ids=[r.__name__ for r in diagnostic._RULES],
)
def test_existing_rules_still_work_with_events(rule) -> None:
    frames = _build_nominal_log()
    real_a = analyse(frames)
    expected_a = analyse(frames)
    try:
        result = rule(real_a, expected_a, frames, frames, events=[])
    except TypeError:
        result = rule(real_a, expected_a, frames, frames)
    assert result is None


# ---------------------------------------------------------------------------
# 6. _rule_software_fault accepts events kwarg
# ---------------------------------------------------------------------------
def test_software_rule_accepts_events_kwarg() -> None:
    frames = _build_nominal_log()
    real_a = analyse(frames)
    expected_a = analyse(frames)
    result = diagnostic._rule_software_fault(
        real_a, expected_a, frames, frames, events=[],
    )
    assert result is None


# ---------------------------------------------------------------------------
# 7. _rule_software_fault fires on mpc_infeasible events alone
# ---------------------------------------------------------------------------
def test_software_rule_uses_mpc_events() -> None:
    frames = _build_nominal_log()
    real_a = analyse(frames)
    expected_a = analyse(frames)
    mpc_events = [
        FlightEvent(kind="mpc_infeasible", t=1.0, severity="danger",
                     detail="test mpc", metadata={}),
        FlightEvent(kind="mpc_infeasible", t=2.0, severity="danger",
                     detail="test mpc", metadata={}),
    ]
    result = diagnostic._rule_software_fault(
        real_a, expected_a, frames, frames, events=mpc_events,
    )
    assert result is not None, (
        "mpc_infeasible events should trigger software_fault rule"
    )
    assert result.code == "software_fault"
