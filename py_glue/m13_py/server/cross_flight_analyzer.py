"""R9.4.3 — Cross-flight pattern analyzer.
Detects recurring failure modes across flight history.
@req SR-CROSS-FLIGHT-001
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

_RECOMMENDATIONS: Dict[str, str] = {
    "wind": "Consider redesigning aero profile for wind resistance",
    "sensor": "IMU hardware replacement recommended",
    "actuator": "Reduce control authority or upgrade servos",
    "propulsion": "Inspect motor casing and nozzle throat erosion",
    "gnc": "Review controller gains and guidance law tuning",
    "aero": "Verify aerodynamic coefficients against wind-tunnel data",
    "mass": "Re-weigh vehicle and update CG/inertia model",
    "structure": "Perform structural inspection and FEA re-analysis",
    "software": "Run full regression suite and review recent commits",
}


@dataclass
class RecurringPattern:
    root_cause: str
    occurrence_count: int
    total_flights: int
    frequency_pct: float
    is_recurring: bool
    consecutive_count: int
    recommendation: str


@dataclass
class CrossFlightReport:
    total_flights_analyzed: int
    patterns: List[RecurringPattern]
    has_recurring_issues: bool
    summary: str


def _longest_consecutive(root_cause: str, entries: List[Dict[str, Any]]) -> int:
    best = 0
    current = 0
    for entry in entries:
        causes = entry.get("root_causes", [])
        if root_cause in causes:
            current += 1
            if current > best:
                best = current
        else:
            current = 0
    return best


def _get_recommendation(root_cause: str) -> str:
    low = root_cause.lower()
    for key, rec in _RECOMMENDATIONS.items():
        if key in low:
            return rec
    return f"Investigate recurring '{root_cause}' failures across flight history"


def analyze_flight_history(
    history_entries: List[Dict[str, Any]],
    recurring_threshold_pct: float = 30.0,
) -> CrossFlightReport:
    """Analyze flight history entries for recurring failure patterns.

    Each entry should have:
    - root_causes: List[str]
    - worst_root_cause: Optional[str]
    - worst_confidence: float
    """
    total = len(history_entries)
    if total == 0:
        return CrossFlightReport(
            total_flights_analyzed=0,
            patterns=[],
            has_recurring_issues=False,
            summary="No flights to analyze",
        )

    cause_counts: Dict[str, int] = {}
    for entry in history_entries:
        for cause in entry.get("root_causes", []):
            cause_counts[cause] = cause_counts.get(cause, 0) + 1

    patterns: List[RecurringPattern] = []
    for cause, count in cause_counts.items():
        freq = (count / total) * 100.0
        consec = _longest_consecutive(cause, history_entries)
        recurring = freq >= recurring_threshold_pct
        patterns.append(RecurringPattern(
            root_cause=cause,
            occurrence_count=count,
            total_flights=total,
            frequency_pct=freq,
            is_recurring=recurring,
            consecutive_count=consec,
            recommendation=_get_recommendation(cause),
        ))

    patterns.sort(key=lambda p: p.frequency_pct, reverse=True)
    recurring_count = sum(1 for p in patterns if p.is_recurring)

    return CrossFlightReport(
        total_flights_analyzed=total,
        patterns=patterns,
        has_recurring_issues=recurring_count > 0,
        summary=f"{recurring_count} recurring issue(s) found across {total} flights",
    )


def detect_trends(
    history_entries: List[Dict[str, Any]],
) -> Dict[str, str]:
    """Detect improving/degrading trends per root cause.

    Compares average worst_confidence in the first half vs second half.
    Returns {root_cause: "improving" | "degrading" | "stable"}.
    """
    if len(history_entries) < 2:
        return {}

    cause_confidences: Dict[str, List[float]] = {}
    for i, entry in enumerate(history_entries):
        worst = entry.get("worst_root_cause")
        conf = entry.get("worst_confidence", 0.0)
        if worst is None:
            continue
        cause_confidences.setdefault(worst, []).append(conf)
        for cause in entry.get("root_causes", []):
            if cause != worst:
                cause_confidences.setdefault(cause, []).append(conf * 0.5)

    trends: Dict[str, str] = {}
    for cause, confs in cause_confidences.items():
        if len(confs) < 2:
            trends[cause] = "stable"
            continue
        mid = len(confs) // 2
        first_avg = sum(confs[:mid]) / mid
        second_avg = sum(confs[mid:]) / (len(confs) - mid)
        delta = second_avg - first_avg
        if delta < -0.05:
            trends[cause] = "improving"
        elif delta > 0.05:
            trends[cause] = "degrading"
        else:
            trends[cause] = "stable"

    return trends
