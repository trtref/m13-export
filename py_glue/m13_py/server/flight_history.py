"""R9.4.2 — Flight history database (JSON file storage).
@req SR-FLIGHT-HISTORY-001
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[4]
HISTORY_DIR = REPO_ROOT / "data" / "flight_history"


@dataclass
class FlightHistoryEntry:
    flight_id: str
    rocket_id: str
    timestamp: str
    root_causes: List[str]
    worst_root_cause: Optional[str]
    worst_confidence: float
    failure_count: int
    summary: str
    diagnostic_report: Dict[str, Any]


def _history_dir() -> Path:
    return HISTORY_DIR


def _entry_from_dict(d: Dict[str, Any]) -> FlightHistoryEntry:
    return FlightHistoryEntry(
        flight_id=d["flight_id"],
        rocket_id=d["rocket_id"],
        timestamp=d["timestamp"],
        root_causes=d.get("root_causes", []),
        worst_root_cause=d.get("worst_root_cause"),
        worst_confidence=d.get("worst_confidence", 0.0),
        failure_count=d.get("failure_count", 0),
        summary=d.get("summary", ""),
        diagnostic_report=d.get("diagnostic_report", {}),
    )


def save_diagnostic(
    flight_id: str,
    rocket_id: str,
    report_dict: Dict[str, Any],
) -> Path:
    """Save a diagnostic report to the flight history.

    Creates ``data/flight_history/flight_{flight_id}/diagnostic.json``.
    """
    failures = report_dict.get("failures", [])
    root_causes = [f["rootCause"] for f in failures if "rootCause" in f]

    worst_root_cause: Optional[str] = None
    worst_confidence = 0.0
    if failures:
        worst = max(failures, key=lambda f: f.get("confidence", 0))
        worst_root_cause = worst.get("rootCause")
        worst_confidence = worst.get("confidence", 0.0)

    entry = {
        "flight_id": flight_id,
        "rocket_id": rocket_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "root_causes": root_causes,
        "worst_root_cause": worst_root_cause,
        "worst_confidence": worst_confidence,
        "failure_count": len(failures),
        "summary": report_dict.get("summary", ""),
        "diagnostic_report": report_dict,
    }

    flight_dir = _history_dir() / f"flight_{flight_id}"
    flight_dir.mkdir(parents=True, exist_ok=True)
    out = flight_dir / "diagnostic.json"
    out.write_text(json.dumps(entry, indent=2), encoding="utf-8")
    return out


def load_diagnostic(flight_id: str) -> Optional[FlightHistoryEntry]:
    """Load a saved diagnostic report.  Returns *None* if not found."""
    path = _history_dir() / f"flight_{flight_id}" / "diagnostic.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return _entry_from_dict(data)


def list_flights(
    rocket_id: Optional[str] = None,
    limit: int = 50,
) -> List[FlightHistoryEntry]:
    """List recent flight history entries, optionally filtered by rocket."""
    hdir = _history_dir()
    if not hdir.is_dir():
        return []

    entries: List[FlightHistoryEntry] = []
    for child in sorted(hdir.iterdir(), reverse=True):
        diag = child / "diagnostic.json"
        if not diag.is_file():
            continue
        data = json.loads(diag.read_text(encoding="utf-8"))
        entry = _entry_from_dict(data)
        if rocket_id is not None and entry.rocket_id != rocket_id:
            continue
        entries.append(entry)
        if len(entries) >= limit:
            break
    return entries


def get_root_cause_frequency(
    rocket_id: Optional[str] = None,
    last_n: int = 50,
) -> Dict[str, int]:
    """Count root_cause occurrences across recent flights."""
    entries = list_flights(rocket_id=rocket_id, limit=last_n)
    freq: Dict[str, int] = {}
    for entry in entries:
        for rc in entry.root_causes:
            freq[rc] = freq.get(rc, 0) + 1
    return freq


def clear_history() -> None:
    """Remove all history entries (for tests)."""
    hdir = _history_dir()
    if hdir.is_dir():
        shutil.rmtree(hdir)
