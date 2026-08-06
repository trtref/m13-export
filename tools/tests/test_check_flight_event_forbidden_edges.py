"""Rule #59 tests for FlightEventPlan forbidden-edge scanner."""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from tools import check_flight_event_forbidden_edges as gate


def _copy_scope(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for path in (
        gate.AUTHORITY_REGISTRY,
        gate.FEP_CONTRACT,
        gate.FEP_PY,
        gate.FEP_TS,
        gate.FEP_CPP,
    ):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return root


def _load(root: Path, path: Path) -> dict:
    return yaml.safe_load((root / path).read_text(encoding="utf-8"))


def _write(root: Path, path: Path, payload: dict) -> None:
    (root / path).write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_gate_accepts_current_forbidden_edges() -> None:
    assert gate.check(Path.cwd()) == []


def test_gate_rejects_missing_flight_event_edge(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.AUTHORITY_REGISTRY)
    payload["forbidden_edges"] = [
        edge
        for edge in payload["forbidden_edges"]
        if edge["id"] != "flight-event-plan-to-guidance-law"
    ]
    _write(root, gate.AUTHORITY_REGISTRY, payload)
    assert any("missing FlightEventPlan forbidden edges" in error for error in gate.check(root))


def test_gate_rejects_forbidden_token_not_in_contract(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.FEP_CONTRACT)
    payload["flight_event_plan_shape"]["forbidden_fields"].remove("hal_endpoint")
    _write(root, gate.FEP_CONTRACT, payload)
    assert any("hal_endpoint" in error for error in gate.check(root))


def test_gate_rejects_hardware_token_in_typescript_mirror(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    ts_path = root / gate.FEP_TS
    ts_path.write_text(
        ts_path.read_text(encoding="utf-8") + "\nexport type Bad = 'pyro_channel'\n",
        encoding="utf-8",
    )
    assert any("pyro_channel" in error for error in gate.check(root))


def test_gate_rejects_phase_machine_token_in_cpp_mirror(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    cpp_path = root / gate.FEP_CPP
    cpp_path.write_text(
        cpp_path.read_text(encoding="utf-8") + '\nconstexpr const char* bad = "lifecycle";\n',
        encoding="utf-8",
    )
    assert any("lifecycle" in error for error in gate.check(root))
