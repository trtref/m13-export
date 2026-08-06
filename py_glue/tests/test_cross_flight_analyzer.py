"""Tests for R9.4.3 — cross-flight pattern analyzer."""
from __future__ import annotations

import pytest

from m13_py.server.cross_flight_analyzer import (
    CrossFlightReport,
    RecurringPattern,
    analyze_flight_history,
    detect_trends,
)


def _make_entry(root_causes, worst=None, confidence=0.8):
    return {
        "root_causes": root_causes,
        "worst_root_cause": worst or (root_causes[0] if root_causes else None),
        "worst_confidence": confidence,
    }


class TestAnalyzeFlightHistory:
    def test_empty_history_returns_no_patterns(self):
        report = analyze_flight_history([])
        assert report.total_flights_analyzed == 0
        assert report.patterns == []
        assert report.has_recurring_issues is False
        assert "No flights" in report.summary

    def test_single_flight_no_recurring(self):
        entries = [_make_entry(["wind"])]
        report = analyze_flight_history(entries)
        assert report.total_flights_analyzed == 1
        assert len(report.patterns) == 1
        assert report.patterns[0].is_recurring is True  # 100% >= 30%
        assert report.patterns[0].frequency_pct == 100.0

    def test_wind_recurring_at_70pct(self):
        entries = [_make_entry(["wind"])] * 7 + [_make_entry(["sensor"])] * 3
        report = analyze_flight_history(entries)
        wind = next(p for p in report.patterns if p.root_cause == "wind")
        assert wind.is_recurring is True
        assert wind.frequency_pct == pytest.approx(70.0)
        assert wind.occurrence_count == 7
        assert report.has_recurring_issues is True

    def test_sensor_not_recurring_at_10pct(self):
        entries = [_make_entry(["sensor"])] + [_make_entry(["wind"])] * 9
        report = analyze_flight_history(entries)
        sensor = next(p for p in report.patterns if p.root_cause == "sensor")
        assert sensor.is_recurring is False
        assert sensor.frequency_pct == pytest.approx(10.0)

    def test_patterns_sorted_by_frequency(self):
        entries = (
            [_make_entry(["wind"])] * 5
            + [_make_entry(["sensor"])] * 3
            + [_make_entry(["actuator"])] * 2
        )
        report = analyze_flight_history(entries)
        freqs = [p.frequency_pct for p in report.patterns]
        assert freqs == sorted(freqs, reverse=True)

    def test_consecutive_count(self):
        entries = (
            [_make_entry(["wind"])] * 5
            + [_make_entry(["sensor"])]
            + [_make_entry(["wind"])] * 2
        )
        report = analyze_flight_history(entries)
        wind = next(p for p in report.patterns if p.root_cause == "wind")
        assert wind.consecutive_count == 5

    def test_recommendation_for_wind(self):
        entries = [_make_entry(["wind"])] * 4
        report = analyze_flight_history(entries)
        wind = report.patterns[0]
        rec_lower = wind.recommendation.lower()
        assert "aero" in rec_lower or "wind" in rec_lower

    def test_recommendation_for_sensor(self):
        entries = [_make_entry(["sensor"])] * 4
        report = analyze_flight_history(entries)
        sensor = report.patterns[0]
        assert "IMU" in sensor.recommendation or "hardware" in sensor.recommendation.lower()

    def test_recommendation_for_unknown_cause(self):
        entries = [_make_entry(["cosmic_ray"])] * 4
        report = analyze_flight_history(entries)
        p = report.patterns[0]
        assert "cosmic_ray" in p.recommendation

    def test_multiple_recurring_patterns(self):
        entries = [_make_entry(["wind", "sensor"])] * 5 + [_make_entry(["actuator"])] * 5
        report = analyze_flight_history(entries)
        recurring = [p for p in report.patterns if p.is_recurring]
        assert len(recurring) == 3
        causes = {p.root_cause for p in recurring}
        assert "wind" in causes
        assert "sensor" in causes
        assert "actuator" in causes

    def test_custom_threshold(self):
        entries = [_make_entry(["wind"])] * 2 + [_make_entry(["sensor"])] * 8
        report_default = analyze_flight_history(entries, recurring_threshold_pct=30.0)
        wind_default = next(p for p in report_default.patterns if p.root_cause == "wind")
        assert wind_default.is_recurring is False

        report_low = analyze_flight_history(entries, recurring_threshold_pct=15.0)
        wind_low = next(p for p in report_low.patterns if p.root_cause == "wind")
        assert wind_low.is_recurring is True

    def test_summary_text(self):
        entries = [_make_entry(["wind"])] * 6 + [_make_entry(["sensor"])] * 4
        report = analyze_flight_history(entries)
        assert "2 recurring" in report.summary
        assert "10 flights" in report.summary


class TestDetectTrends:
    def test_improving_trend(self):
        entries = [
            _make_entry(["wind"], "wind", 0.9),
            _make_entry(["wind"], "wind", 0.85),
            _make_entry(["wind"], "wind", 0.7),
            _make_entry(["wind"], "wind", 0.6),
            _make_entry(["wind"], "wind", 0.5),
            _make_entry(["wind"], "wind", 0.4),
        ]
        trends = detect_trends(entries)
        assert trends["wind"] == "improving"

    def test_degrading_trend(self):
        entries = [
            _make_entry(["wind"], "wind", 0.3),
            _make_entry(["wind"], "wind", 0.4),
            _make_entry(["wind"], "wind", 0.5),
            _make_entry(["wind"], "wind", 0.7),
            _make_entry(["wind"], "wind", 0.8),
            _make_entry(["wind"], "wind", 0.9),
        ]
        trends = detect_trends(entries)
        assert trends["wind"] == "degrading"

    def test_stable_trend(self):
        entries = [
            _make_entry(["wind"], "wind", 0.5),
            _make_entry(["wind"], "wind", 0.5),
            _make_entry(["wind"], "wind", 0.5),
            _make_entry(["wind"], "wind", 0.5),
        ]
        trends = detect_trends(entries)
        assert trends["wind"] == "stable"

    def test_empty_returns_empty(self):
        assert detect_trends([]) == {}

    def test_single_entry_returns_empty(self):
        assert detect_trends([_make_entry(["wind"])]) == {}
