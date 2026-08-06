"""Rule #59 tests for BoardEventBindingPackage contract gate."""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from tools import check_board_event_binding_contract as gate


def _copy_scope(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for path in (
        gate.CONTRACT,
        gate.PY_SCHEMA,
        gate.TS_SCHEMA,
        gate.CPP_SCHEMA,
        gate.CPP_WIRE_HEADER,
        gate.CPP_WIRE_SOURCE,
        gate.CPP_SEMANTIC_HEADER,
        gate.CPP_SEMANTIC_SOURCE,
        gate.CPP_RUNTIME_HEADER,
        gate.CPP_RUNTIME_SOURCE,
        gate.BOARD_INVENTORY,
        gate.AUTHORITY_REGISTRY,
    ):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return root


def _load(root: Path, path: Path) -> dict:
    return yaml.safe_load((root / path).read_text(encoding="utf-8"))


def _write(root: Path, path: Path, payload: dict) -> None:
    (root / path).write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_gate_accepts_current_contract() -> None:
    assert gate.check(Path.cwd()) == []


def test_gate_rejects_missing_endpoint_role(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.CONTRACT)
    payload["closed_vocabulary"]["endpoint_roles"].remove("pyro")
    _write(root, gate.CONTRACT, payload)
    assert any("endpoint_roles mismatch" in error for error in gate.check(root))


def test_gate_rejects_forbidden_drift(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.CONTRACT)
    payload["package_shape"]["forbidden_fields"].remove("target")
    _write(root, gate.CONTRACT, payload)
    assert any("forbidden" in error for error in gate.check(root))


def test_gate_rejects_typescript_literal_drift(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    ts = root / gate.TS_SCHEMA
    ts.write_text(ts.read_text(encoding="utf-8").replace('"fire_pyro"', '"fire_spark"'), encoding="utf-8")
    assert any("missing literal fire_pyro" in error for error in gate.check(root))


def test_gate_rejects_inventory_without_partial_row(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.BOARD_INVENTORY)
    payload["entries"] = [
        entry for entry in payload["entries"] if entry["id"] != "board_event_binding_package"
    ]
    _write(root, gate.BOARD_INVENTORY, payload)
    assert any("board_event_binding_package row" in error for error in gate.check(root))


def test_gate_rejects_missing_runtime_consumer_source(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.CONTRACT)
    payload["runtime_consumer"]["source"].remove(str(gate.CPP_RUNTIME_SOURCE))
    _write(root, gate.CONTRACT, payload)
    assert any("runtime_consumer.source missing" in error for error in gate.check(root))


def test_gate_rejects_missing_wire_decoder_magic(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    source = root / gate.CPP_WIRE_SOURCE
    source.write_text(
        source.read_text(encoding="utf-8").replace("{'J', 'B', 'E', 'B'}", "{'J', 'B', 'A', 'D'}"),
        encoding="utf-8",
    )
    assert any("missing JBEB wire magic" in error for error in gate.check(root))


def test_gate_rejects_missing_semantic_decoder_literal(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    source = root / gate.CPP_SEMANTIC_SOURCE
    source.write_text(
        source.read_text(encoding="utf-8").replace("board_safety_monitor", "board_monitor"),
        encoding="utf-8",
    )
    assert any("missing decoder literal board_safety_monitor" in error for error in gate.check(root))


def test_gate_rejects_binding_that_drops_predicates(tmp_path: Path) -> None:
    root = _copy_scope(tmp_path)
    payload = _load(root, gate.CONTRACT)
    payload["package_shape"]["binding_fields"].remove("predicates")
    _write(root, gate.CONTRACT, payload)
    assert any("binding_fields missing predicates" in error for error in gate.check(root))
