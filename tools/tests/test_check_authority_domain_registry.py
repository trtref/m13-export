"""Rule #59 tests for the Phase-2 authority-domain registry gate."""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from tools import check_authority_domain_registry as gate


def _copy_scope(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for path in (gate.REGISTRY, gate.BOARD_INVENTORY, gate.FEP_CONTRACT):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return root


def _load(root: Path, path: Path) -> dict:
    return yaml.safe_load((root / path).read_text(encoding="utf-8"))


def _write(root: Path, path: Path, payload: dict) -> None:
    (root / path).write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_gate_accepts_current_registry() -> None:
    assert gate.check(Path.cwd()) == []


def test_gate_rejects_missing_domain(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.REGISTRY)
    del payload["authority_domains"]["flight_event_plan"]
    _write(root, gate.REGISTRY, payload)
    assert any("domain set mismatch" in error for error in gate.check(root))


def test_gate_rejects_missing_forbidden_edge(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.REGISTRY)
    payload["forbidden_edges"] = [
        edge
        for edge in payload["forbidden_edges"]
        if edge["id"] != "flight-event-plan-to-hardware-endpoint"
    ]
    _write(root, gate.REGISTRY, payload)
    assert any("forbidden_edges missing required ids" in error for error in gate.check(root))


def test_gate_rejects_board_inventory_without_binding_future_allowlist(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.BOARD_INVENTORY)
    payload["target_production_allow_list_after_binding"].remove(
        "board_event_binding_package"
    )
    _write(root, gate.BOARD_INVENTORY, payload)
    assert any("missing board_event_binding_package" in error for error in gate.check(root))


def test_gate_rejects_fep_owner_matrix_drift(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.FEP_CONTRACT)
    del payload["owner_matrix"]["hardware_configuration"]
    _write(root, gate.FEP_CONTRACT, payload)
    assert any("owner_matrix missing hardware_configuration" in error for error in gate.check(root))
