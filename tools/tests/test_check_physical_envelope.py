from __future__ import annotations

from pathlib import Path

import yaml

from tools import check_physical_envelope as gate


def _valid_entry() -> dict:
    return {
        "id": "demo-envelope",
        "quantity": "demo",
        "units": "m",
        "min": 0.0,
        "max": 10.0,
        "dal": "B",
        "rationale": "Synthetic physical envelope used by the gate test.",
        "citation": "Test reference §1",
        "enforced_in": [
            {
                "file": "demo.py",
                "layer": "python",
                "location": "validate:1",
                "pattern": "BOUND",
            }
        ],
        "consumer_in": [],
        "cpp_assertion": "demo.py:1",
    }


def _stub_live_references(monkeypatch, tmp_path: Path) -> None:
    demo = tmp_path / "demo.py"
    demo.write_text("assert BOUND\n", encoding="utf-8")
    monkeypatch.setattr(gate, "_file_exists", lambda _rel: demo)
    monkeypatch.setattr(
        gate,
        "_grep_pattern_near_line",
        lambda _path, _pattern, _line: True,
    )
    monkeypatch.setattr(
        gate,
        "_line_contains_assertion",
        lambda _path, _line: True,
    )


def test_negative_inverted_bounds_are_rejected(monkeypatch) -> None:
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    entry = _valid_entry()
    entry["min"], entry["max"] = 10.0, 0.0
    issues = gate.audit_entries([entry])
    assert any(issue.kind == "bound_inverted" for issue in issues)


def test_positive_complete_entry_passes(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    _stub_live_references(monkeypatch, tmp_path)
    assert gate.audit_entries([_valid_entry()]) == []


def test_exemption_registered_waiver_is_accepted(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        gate,
        "_load_mock_debt_ids",
        lambda: {"approved-envelope-waiver"},
    )
    _stub_live_references(monkeypatch, tmp_path)
    entry = _valid_entry()
    entry["waiver"] = "approved-envelope-waiver"
    assert gate.audit_entries([entry]) == []


def test_edge_non_mapping_entry_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(gate, "_load_mock_debt_ids", lambda: set())
    issues = gate.audit_entries(["not-a-mapping"])
    assert len(issues) == 1
    assert issues[0].kind == "shape"


def test_smoke_live_repository_registry_audit_completes() -> None:
    raw = yaml.safe_load(gate.ENVELOPE_YAML.read_text(encoding="utf-8"))
    issues = gate.audit_entries(raw["entries"])
    assert isinstance(issues, list)
