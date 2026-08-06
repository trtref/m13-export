"""Test-the-tester coverage for FlightEventPlan Phase-1 contract gate."""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from tools import check_flight_event_plan_contract as gate


def _copy_scope(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for relative in (
        "docs/system",
        "py_glue/m13_py/server",
        "web/src/types",
        "embedded/runtime/include/jihad/runtime",
    ):
        (root / relative).mkdir(parents=True, exist_ok=True)
    for path in (
        gate.CONTRACT,
        gate.PY_SCHEMA,
        gate.TS_SCHEMA,
        gate.CPP_SCHEMA,
        gate.ADR,
    ):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return root


def _load_contract(root: Path) -> dict:
    return yaml.safe_load((root / gate.CONTRACT).read_text(encoding="utf-8"))


def _write_contract(root: Path, payload: dict) -> None:
    (root / gate.CONTRACT).write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )


def test_gate_accepts_current_contract() -> None:
    assert gate.check(Path.cwd()) == []


def test_gate_rejects_missing_owner_domain(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load_contract(root)
    del payload["owner_matrix"]["flight_phase_manager"]
    _write_contract(root, payload)
    assert any("owner_matrix domains mismatch" in error for error in gate.check(root))


def test_gate_rejects_open_event_vocabulary(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load_contract(root)
    payload["closed_vocabulary"]["event_types"].append("rewrite_guidance_law")
    _write_contract(root, payload)
    assert any("event_types mismatch" in error for error in gate.check(root))


def test_gate_rejects_contract_python_forbidden_drift(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load_contract(root)
    payload["flight_event_plan_shape"]["forbidden_fields"].remove("pyro_channel")
    _write_contract(root, payload)
    assert any("FORBIDDEN_FIELD_NAMES" in error for error in gate.check(root))


def test_gate_rejects_missing_typescript_literal(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    ts_path = root / gate.TS_SCHEMA
    ts_path.write_text(
        ts_path.read_text(encoding="utf-8").replace('"fire_pyro"', '"fire_spark"'),
        encoding="utf-8",
    )
    assert any("missing literal fire_pyro" in error for error in gate.check(root))
