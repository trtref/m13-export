"""Tests for R9.4.2 — flight history database."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

import m13_py.server.flight_history as fh


def _make_report(
    root_causes: list[str] | None = None,
    confidences: list[float] | None = None,
) -> Dict[str, Any]:
    """Build a minimal DiagnosticReport-style dict."""
    root_causes = root_causes or []
    confidences = confidences or [0.8] * len(root_causes)
    failures = [
        {
            "code": f"fail_{rc}",
            "title": f"Failure {rc}",
            "detail": "...",
            "severity": "warn",
            "rootCause": rc,
            "confidence": conf,
            "evidence": [],
            "suggestedActions": [],
        }
        for rc, conf in zip(root_causes, confidences)
    ]
    return {
        "sampleCountReal": 100,
        "sampleCountExpected": 100,
        "summary": f"Primary cause: {root_causes[0]}" if root_causes else "OK",
        "metrics": [],
        "phases": [],
        "failures": failures,
        "events": [],
    }


@pytest.fixture(autouse=True)
def _isolate_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(fh, "HISTORY_DIR", tmp_path / "flight_history")


def test_save_creates_directory_and_file(tmp_path: Path):
    out = fh.save_diagnostic("abc123", "qabthah1", _make_report(["wind"]))
    assert out.exists()
    assert out.name == "diagnostic.json"
    assert "flight_abc123" in str(out.parent.name)


def test_save_and_load_round_trip():
    report = _make_report(["propulsion", "gnc"], [0.9, 0.5])
    fh.save_diagnostic("rt001", "qab1", report)
    entry = fh.load_diagnostic("rt001")
    assert entry is not None
    assert entry.flight_id == "rt001"
    assert entry.rocket_id == "qab1"
    assert entry.root_causes == ["propulsion", "gnc"]
    assert entry.worst_root_cause == "propulsion"
    assert entry.worst_confidence == pytest.approx(0.9)
    assert entry.failure_count == 2
    assert entry.diagnostic_report["failures"][0]["rootCause"] == "propulsion"


def test_load_nonexistent_returns_none():
    assert fh.load_diagnostic("nonexistent_flight_xyz") is None


def test_list_flights_returns_saved():
    for i in range(3):
        fh.save_diagnostic(f"list{i}", "r1", _make_report(["wind"]))
    entries = fh.list_flights()
    assert len(entries) == 3


def test_list_flights_filter_by_rocket():
    fh.save_diagnostic("fa1", "rocket_a", _make_report(["wind"]))
    fh.save_diagnostic("fb1", "rocket_b", _make_report(["gnc"]))
    fh.save_diagnostic("fa2", "rocket_a", _make_report(["aero"]))

    a_entries = fh.list_flights(rocket_id="rocket_a")
    assert len(a_entries) == 2
    assert all(e.rocket_id == "rocket_a" for e in a_entries)

    b_entries = fh.list_flights(rocket_id="rocket_b")
    assert len(b_entries) == 1
    assert b_entries[0].rocket_id == "rocket_b"


def test_list_flights_limit():
    for i in range(5):
        fh.save_diagnostic(f"lim{i}", "r1", _make_report(["wind"]))
    entries = fh.list_flights(limit=3)
    assert len(entries) == 3


def test_root_cause_frequency():
    fh.save_diagnostic("freq1", "r1", _make_report(["wind"]))
    fh.save_diagnostic("freq2", "r1", _make_report(["wind", "sensor"]))
    fh.save_diagnostic("freq3", "r1", _make_report(["wind"]))

    freq = fh.get_root_cause_frequency()
    assert freq["wind"] == 3
    assert freq["sensor"] == 1


def test_root_cause_frequency_filter_rocket():
    fh.save_diagnostic("rfr1", "alpha", _make_report(["gnc"]))
    fh.save_diagnostic("rfr2", "beta", _make_report(["wind"]))

    freq_alpha = fh.get_root_cause_frequency(rocket_id="alpha")
    assert freq_alpha == {"gnc": 1}
    assert "wind" not in freq_alpha


def test_clear_history():
    fh.save_diagnostic("clr1", "r1", _make_report(["wind"]))
    assert len(fh.list_flights()) == 1
    fh.clear_history()
    assert len(fh.list_flights()) == 0


def test_entry_has_required_fields():
    fh.save_diagnostic("fields1", "r1", _make_report(["aero"], [0.7]))
    entry = fh.load_diagnostic("fields1")
    assert entry is not None
    for attr in (
        "flight_id", "rocket_id", "timestamp", "root_causes",
        "worst_root_cause", "worst_confidence", "failure_count",
        "summary", "diagnostic_report",
    ):
        assert hasattr(entry, attr), f"missing {attr}"


def test_save_with_empty_failures():
    report = _make_report()
    fh.save_diagnostic("empty1", "r1", report)
    entry = fh.load_diagnostic("empty1")
    assert entry is not None
    assert entry.root_causes == []
    assert entry.worst_root_cause is None
    assert entry.worst_confidence == 0.0
    assert entry.failure_count == 0
    assert entry.summary == "OK"


def test_saved_json_structure(tmp_path: Path):
    fh.save_diagnostic("struct1", "r1", _make_report(["mass"], [0.6]))
    path = fh.HISTORY_DIR / "flight_struct1" / "diagnostic.json"
    data = json.loads(path.read_text())
    assert data["flight_id"] == "struct1"
    assert data["rocket_id"] == "r1"
    assert "timestamp" in data
    assert isinstance(data["diagnostic_report"], dict)
