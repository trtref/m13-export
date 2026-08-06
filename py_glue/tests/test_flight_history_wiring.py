"""J-R9.4.2 wiring tests — diagnose_flight saves to history + trends endpoint.
@req SR-FLIGHT-HISTORY-001
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import m13_py.server.flight_history as fh
import m13_py.server.cross_flight_analyzer as cfa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean_history():
    backup = None
    hdir = fh._history_dir()
    if hdir.is_dir():
        backup = hdir.parent / "flight_history_backup"
        if backup.exists():
            shutil.rmtree(backup)
        hdir.rename(backup)
    yield
    hdir = fh._history_dir()
    if hdir.is_dir():
        shutil.rmtree(hdir)
    if backup and backup.is_dir():
        backup.rename(hdir)


def test_save_diagnostic_creates_file():
    report = {
        "failures": [
            {"rootCause": "propulsion", "confidence": 0.8, "code": "underperformance_propulsion"},
        ],
        "summary": "test",
    }
    path = fh.save_diagnostic("test_001", "Qabthah1", report)
    assert path.is_file()

    entry = fh.load_diagnostic("test_001")
    assert entry is not None
    assert entry.rocket_id == "Qabthah1"
    assert entry.worst_root_cause == "propulsion"
    assert entry.worst_confidence == 0.8
    assert entry.failure_count == 1


def test_list_flights_returns_saved_entries():
    for i in range(3):
        fh.save_diagnostic(
            f"flt_{i}", "aim9_lite",
            {"failures": [{"rootCause": "gnc", "confidence": 0.5}], "summary": f"run {i}"},
        )
    entries = fh.list_flights(rocket_id="aim9_lite")
    assert len(entries) == 3
    assert all(e.rocket_id == "aim9_lite" for e in entries)


def test_list_flights_filters_by_rocket():
    fh.save_diagnostic("a1", "rocket_a", {"failures": [], "summary": ""})
    fh.save_diagnostic("b1", "rocket_b", {"failures": [], "summary": ""})
    entries_a = fh.list_flights(rocket_id="rocket_a")
    assert len(entries_a) == 1
    assert entries_a[0].rocket_id == "rocket_a"


def test_root_cause_frequency():
    for i in range(5):
        causes = [{"rootCause": "gnc", "confidence": 0.5}]
        if i % 2 == 0:
            causes.append({"rootCause": "wind", "confidence": 0.3})
        fh.save_diagnostic(f"freq_{i}", "r1", {"failures": causes, "summary": ""})
    freq = fh.get_root_cause_frequency(rocket_id="r1")
    assert freq["gnc"] == 5
    assert freq["wind"] == 3


def test_analyze_flight_history_detects_recurring():
    entries = [
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.7}
        for _ in range(5)
    ]
    report = cfa.analyze_flight_history(entries, recurring_threshold_pct=30.0)
    assert report.has_recurring_issues
    assert report.patterns[0].root_cause == "gnc"
    assert report.patterns[0].is_recurring
    assert report.patterns[0].frequency_pct == 100.0


def test_analyze_no_recurring_below_threshold():
    entries = [
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.5},
        {"root_causes": ["wind"], "worst_root_cause": "wind", "worst_confidence": 0.5},
        {"root_causes": ["aero"], "worst_root_cause": "aero", "worst_confidence": 0.5},
        {"root_causes": ["mass"], "worst_root_cause": "mass", "worst_confidence": 0.5},
    ]
    report = cfa.analyze_flight_history(entries, recurring_threshold_pct=30.0)
    assert not report.has_recurring_issues


def test_detect_trends_improving():
    entries = [
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.9},
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.8},
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.3},
        {"root_causes": ["gnc"], "worst_root_cause": "gnc", "worst_confidence": 0.2},
    ]
    trends = cfa.detect_trends(entries)
    assert trends["gnc"] == "improving"


def test_detect_trends_degrading():
    entries = [
        {"root_causes": ["wind"], "worst_root_cause": "wind", "worst_confidence": 0.2},
        {"root_causes": ["wind"], "worst_root_cause": "wind", "worst_confidence": 0.3},
        {"root_causes": ["wind"], "worst_root_cause": "wind", "worst_confidence": 0.8},
        {"root_causes": ["wind"], "worst_root_cause": "wind", "worst_confidence": 0.9},
    ]
    trends = cfa.detect_trends(entries)
    assert trends["wind"] == "degrading"


def test_empty_history():
    report = cfa.analyze_flight_history([])
    assert report.total_flights_analyzed == 0
    assert not report.has_recurring_issues


def test_diagnose_flight_calls_save_diagnostic():
    source = (REPO_ROOT / "py_glue" / "m13_py" / "server" / "gcs.py").read_text()
    assert "save_diagnostic" in source
    assert "from m13_py.server.flight_history import save_diagnostic" in source


def test_trends_endpoint_exists():
    source = (REPO_ROOT / "py_glue" / "m13_py" / "server" / "gcs.py").read_text()
    assert "/analytics/trends" in source
    assert "analyze_flight_history" in source
    assert "detect_trends" in source


def test_trends_endpoint_response_shape():
    source = (REPO_ROOT / "py_glue" / "m13_py" / "server" / "gcs.py").read_text()
    assert '"patterns"' in source
    assert '"trends"' in source
    assert '"has_recurring_issues"' in source
