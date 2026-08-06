from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

from tools.check_replacement_closure import check


def _write(root: Path, relative: str, text: str = "ok\n") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _registry(root: Path, **entry_overrides: object) -> None:
    entry: dict[str, object] = {
        "id": "replacement-a",
        "status": "closed",
        "kind": "runtime_path",
        "replacement_artifacts": ["src/new.py"],
        "retired_artifacts": ["src/old.py"],
        "forbidden_symbols": ["run_old_path"],
        "scan_roots": ["src"],
        "evidence_tests": ["tests/test_new.py"],
    }
    entry.update(entry_overrides)
    _write(root, "src/new.py", "def run_new_path(): return 1\n")
    _write(root, "tests/test_new.py", "def test_new(): assert 1 == 1\n")
    document = {
        "schema_version": 1,
        "registry_type": "replacement_closure_contracts",
        "taxonomy": {
            "status": ["closed"],
            "kind": [
                "runtime_path", "hardware_path", "build_target",
                "approval_path", "api_path",
            ],
        },
        "entries": [entry],
    }
    _write(
        root,
        "docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml",
        yaml.safe_dump(document, sort_keys=False),
    )


def test_positive_closed_replacement_passes(tmp_path: Path) -> None:
    _registry(tmp_path)
    assert check(tmp_path) == []


def test_negative_retired_artifact_is_detected(tmp_path: Path) -> None:
    _registry(tmp_path)
    _write(tmp_path, "src/old.py", "def old(): return 0\n")
    errors = check(tmp_path)
    assert any("retired artifact still exists" in error for error in errors)


def test_negative_forbidden_symbol_is_detected(tmp_path: Path) -> None:
    _registry(tmp_path)
    _write(tmp_path, "src/bridge.py", "run_old_path()\n")
    errors = check(tmp_path)
    assert any("forbidden symbol 'run_old_path'" in error for error in errors)


def test_edge_missing_replacement_fails_closed(tmp_path: Path) -> None:
    _registry(tmp_path, replacement_artifacts=["src/not_created.py"])
    errors = check(tmp_path)
    assert any("required artifact is missing" in error for error in errors)


def test_edge_path_escape_is_rejected(tmp_path: Path) -> None:
    _registry(tmp_path, scan_roots=["../outside"])
    errors = check(tmp_path)
    assert any("path escapes repository root" in error for error in errors)


def test_edge_transition_must_remain_in_deprecations_not_closed_registry(
    tmp_path: Path,
) -> None:
    _registry(tmp_path, status="transition")
    errors = check(tmp_path)
    assert any("only closed is allowed" in error for error in errors)


def test_edge_empty_registry_cannot_pass_vacuously(tmp_path: Path) -> None:
    document = {
        "schema_version": 1,
        "registry_type": "replacement_closure_contracts",
        "taxonomy": {
            "status": ["closed"],
            "kind": [
                "runtime_path", "hardware_path", "build_target",
                "approval_path", "api_path",
            ],
        },
        "entries": [],
    }
    _write(
        tmp_path,
        "docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml",
        yaml.safe_dump(document, sort_keys=False),
    )
    errors = check(tmp_path)
    assert any("vacuous pass" in error for error in errors)


def test_smoke_live_repository_gate_executes_cleanly() -> None:
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "tools/check_replacement_closure.py", "--check"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "PASS:" in result.stdout
