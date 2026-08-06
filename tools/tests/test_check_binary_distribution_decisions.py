"""Rule #59 tests for ``tools/check_binary_distribution_decisions.py``.

The gate protects Part 4's decision nature: open decisions are allowed,
but half-decisions, unrecorded rationale, missing triggered phases, and
package-switch/binary-scope coupling drift are rejected.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_binary_distribution_decisions.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_binary_distribution_decisions", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_LONG_RATIONALE = " ".join(["rationale"] * 205)


def _decision_dict(
    did: str,
    kind: str,
    *,
    status: str = "open",
    chosen: str | None = None,
    phases: list[int] | None = None,
    implemented: list[int] | None = None,
    default: str = "A",
    coupling: dict[str, str] | None = None,
) -> dict:
    phases = phases or []
    implemented = implemented or []
    entry = {
        "id": did,
        "kind": kind,
        "status": status,
        "chosen_option": chosen,
        "decision_date": "2026-06-09" if status in {"decided", "implemented"} else None,
        "decision_rationale": (
            _LONG_RATIONALE if status in {"decided", "implemented", "abandoned"} else None
        ),
        "inputs_evaluated": (
            ["docs/audits/example.md"] if status in {"decided", "implemented"} else []
        ),
        "decided_by": "operator-2026-06-09" if status in {"decided", "implemented"} else None,
        "phases_triggered": phases,
        "implemented_phases": implemented,
        "default_if_undecided": default,
        "options": {
            "A": {"phases": []},
            "B": {"phases": [24, 25, 26]},
            "C": {"phases": [24, 25, 26, 27, 28]},
        },
    }
    if coupling is not None:
        entry["coupling"] = coupling
    return entry


def _write_registry(tmp_path: Path, decisions: list[dict]) -> Path:
    path = tmp_path / "BINARY_DISTRIBUTION_DECISIONS.yaml"
    path.write_text(
        yaml.safe_dump({"schema_version": 1, "decisions": decisions}, sort_keys=False),
        encoding="utf-8",
    )
    return path


def _write_pending(tmp_path: Path) -> Path:
    path = tmp_path / "PENDING_PLAN.md"
    path.write_text(
        "Phase 24\nPhase 25\nPhase 26\nPhase 27\nPhase 28\nPhase 30\nPhase 31\n",
        encoding="utf-8",
    )
    return path


def _three_open_decisions() -> list[dict]:
    return [
        _decision_dict("binary_scope", "binary_scope"),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict(
            "package_switch",
            "package_switch",
            coupling={"A": "A", "B": "B", "C": "C"},
        ),
    ]


def test_live_registry_passes() -> None:
    gate = _load_gate()
    summary = gate.run_checks()
    assert summary["issues"] == []
    assert summary["decision_count"] == 3
    # Decisions get resolved over time (binary_scope → implemented(B) at Phase
    # 24-26 closure; cert_scope → decided(A) once-per-release). The live
    # invariant is that the registry stays internally consistent and every
    # decision lands in exactly one status bucket — NOT that all three stay
    # `open` forever (that was a founding-day snapshot).
    assert (
        summary["open"]
        + summary["decided"]
        + summary["implemented"]
        + summary["abandoned"]
    ) == 3


def test_positive_complete_decision_registry_passes(tmp_path: Path) -> None:
    gate = _load_gate()
    summary = gate.run_checks(
        _write_registry(tmp_path, _three_open_decisions()),
        _write_pending(tmp_path),
    )
    assert summary["issues"] == []
    assert summary["decision_count"] == 3


def test_negative_missing_required_decision(tmp_path: Path) -> None:
    gate = _load_gate()
    registry = _write_registry(tmp_path, [_decision_dict("binary_scope", "binary_scope")])
    summary = gate.run_checks(registry, _write_pending(tmp_path))
    assert any("missing required decision: cert_scope" in issue for issue in summary["issues"])


def test_negative_open_decision_with_chosen_option_is_rejected(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = _three_open_decisions()
    decisions[0]["chosen_option"] = "B"
    summary = gate.run_checks(_write_registry(tmp_path, decisions), _write_pending(tmp_path))
    assert any("open decision must have chosen_option" in issue for issue in summary["issues"])


def test_negative_decided_decision_requires_long_rationale(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = [
        _decision_dict("binary_scope", "binary_scope", status="decided", chosen="A"),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict("package_switch", "package_switch", coupling={"A": "A", "B": "B", "C": "C"}),
    ]
    decisions[0]["decision_rationale"] = "too short"
    summary = gate.run_checks(_write_registry(tmp_path, decisions), _write_pending(tmp_path))
    assert any("decision_rationale must be >= 200 words" in issue for issue in summary["issues"])


def test_negative_invalid_chosen_option_is_rejected(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = [
        _decision_dict("binary_scope", "binary_scope", status="decided", chosen="Z"),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict("package_switch", "package_switch", coupling={"A": "A", "B": "B", "C": "C"}),
    ]
    summary = gate.run_checks(_write_registry(tmp_path, decisions), _write_pending(tmp_path))
    assert any("must choose A/B/C" in issue for issue in summary["issues"])


def test_negative_triggered_phase_must_be_in_pending_plan(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = [
        _decision_dict("binary_scope", "binary_scope", status="decided", chosen="B", phases=[24, 25, 26]),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict("package_switch", "package_switch", coupling={"A": "A", "B": "B", "C": "C"}),
    ]
    pending = tmp_path / "PENDING_PLAN.md"
    pending.write_text("Phase 24\nPhase 25\n", encoding="utf-8")
    summary = gate.run_checks(_write_registry(tmp_path, decisions), pending)
    assert any("triggered phase 26" in issue for issue in summary["issues"])


def test_implemented_phases_do_not_remain_in_active_pending_plan(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = [
        _decision_dict(
            "binary_scope",
            "binary_scope",
            status="implemented",
            chosen="B",
            phases=[24, 25, 26],
            implemented=[24, 25, 26],
        ),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict(
            "package_switch",
            "package_switch",
            default="B",
            coupling={"A": "A", "B": "B", "C": "C"},
        ),
    ]
    pending = tmp_path / "PENDING_PLAN.md"
    pending.write_text("# Active work only\n", encoding="utf-8")
    summary = gate.run_checks(_write_registry(tmp_path, decisions), pending)
    assert summary["issues"] == []


def test_negative_package_switch_must_follow_binary_scope_coupling(tmp_path: Path) -> None:
    gate = _load_gate()
    decisions = [
        _decision_dict("binary_scope", "binary_scope", status="decided", chosen="B", phases=[24, 25, 26]),
        _decision_dict("cert_scope", "cert_scope"),
        _decision_dict(
            "package_switch",
            "package_switch",
            status="decided",
            chosen="A",
            coupling={"A": "A", "B": "B", "C": "C"},
        ),
    ]
    summary = gate.run_checks(_write_registry(tmp_path, decisions), _write_pending(tmp_path))
    assert any("must follow binary_scope" in issue for issue in summary["issues"])


def test_cli_json_emits_summary() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert '"decision_count": 3' in result.stdout
