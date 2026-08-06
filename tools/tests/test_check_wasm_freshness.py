"""Rule #59 tests for the browser-WASM source freshness gate."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_wasm_freshness as gate  # noqa: E402
from wasm_source_fingerprint import compute_fingerprint  # noqa: E402


def _fixture_repo(tmp_path: Path) -> tuple[Path, str]:
    (tmp_path / "core_cpp/include").mkdir(parents=True)
    (tmp_path / "core_cpp/src").mkdir(parents=True)
    (tmp_path / "web/src/lib/wasm").mkdir(parents=True)
    (tmp_path / "web/public/wasm").mkdir(parents=True)
    (tmp_path / "core_cpp/CMakeLists.txt").write_text("project(test)\n")
    (tmp_path / "core_cpp/src/plant.cpp").write_text("double plant() { return 1; }\n")
    (tmp_path / "core_cpp/include/plant.hpp").write_text("#pragma once\n")
    (tmp_path / "web/public/wasm/jihad_core.js").write_text("export default 1\n")
    (tmp_path / "web/public/wasm/jihad_core.wasm").write_bytes(b"wasm")
    fingerprint = compute_fingerprint(tmp_path)
    (tmp_path / gate.EXPECTED_TS).write_text(
        "export const EXPECTED_WASM_SOURCE_FINGERPRINT = "
        f"'{fingerprint}' as const\n"
    )
    return tmp_path, fingerprint


def test_positive_matching_source_loader_and_module(tmp_path: Path) -> None:
    root, fingerprint = _fixture_repo(tmp_path)
    result = gate.run_audit(root, probe=lambda _path: fingerprint)
    assert result["issues"] == []


def test_negative_source_change_marks_loader_and_module_stale(tmp_path: Path) -> None:
    root, fingerprint = _fixture_repo(tmp_path)
    (root / "core_cpp/src/plant.cpp").write_text("double plant() { return 2; }\n")
    result = gate.run_audit(root, probe=lambda _path: fingerprint)
    assert any("generated browser fingerprint is stale" in item for item in result["issues"])
    assert any("published WASM is stale" in item for item in result["issues"])


def test_negative_loader_module_mismatch(tmp_path: Path) -> None:
    root, _fingerprint = _fixture_repo(tmp_path)
    result = gate.run_audit(root, probe=lambda _path: "0" * 64)
    assert any("browser loader/WASM fingerprint mismatch" in item for item in result["issues"])


def test_negative_missing_artifacts(tmp_path: Path) -> None:
    root, fingerprint = _fixture_repo(tmp_path)
    (root / gate.PUBLIC_WASM).unlink()
    result = gate.run_audit(root, probe=lambda _path: fingerprint)
    assert any("published WASM artifact is missing" in item for item in result["issues"])


def test_live_repo_smoke() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
