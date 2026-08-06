"""Rule #59 tests for Rule #103's mode-invariant-surface gate.

Proves the gate CATCHES a fact-surface component hidden behind a scenario-mode
guard (direct, computed, transitive, inverse, v-show) and PASSES a
data-availability guard — plus registry validation, CLI exit codes and a live
smoke check that the real repository is clean after J-RULE103.CATALOG-SURFACE.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_mode_invariant_surface as gate  # noqa: E402


# ── Fixtures ──────────────────────────────────────────────────────────────
def _write_vue(dir_path: Path, name: str, script: str, template: str) -> Path:
    vue = dir_path / f"{name}.vue"
    vue.write_text(
        f"<script setup lang=\"ts\">\n{script}\n</script>\n\n"
        f"<template>\n{template}\n</template>\n",
        encoding="utf-8",
    )
    return vue


def _write_registry(
    dir_path: Path,
    scan_root: Path,
    fact_path: Path,
    *,
    fact_name: str = "FactPanel",
    tokens: list[str] | None = None,
) -> Path:
    reg = dir_path / "registry.yaml"
    reg.write_text(
        yaml.safe_dump(
            {
                "rule": 103,
                "scan_root": str(scan_root),
                "forbidden_visibility_tokens": tokens or ["currentScenarioMode"],
                "fact_surface_components": [
                    {"name": fact_name, "path": str(fact_path)}
                ],
            }
        ),
        encoding="utf-8",
    )
    return reg


# ── Positive: mode-invariant / data-availability guards pass ──────────────
def test_data_availability_guard_passes(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    consumer = _write_vue(
        tmp_path,
        "Consumer",
        'const isLibraryClone = computed(\n'
        '  () => vehicle.draft.physicsLineage?.kind === "library-clone",\n'
        ");\n"
        "const showPanel = computed(() => isLibraryClone.value);",
        '<FactPanel v-if="showPanel" :editable="!isSigned" />',
    )
    _ = consumer
    reg = _write_registry(tmp_path, tmp_path, fact)
    result = gate.run_audit(reg)
    assert result["issues"] == [], result["issues"]


def test_no_visibility_guard_passes(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "// always mounted",
        '<FactPanel :editable="!isSigned" />',
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    assert gate.run_audit(reg)["issues"] == []


# ── Negative: scenario-mode visibility guards fail ────────────────────────
def test_direct_inline_mode_guard_fails(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "// inline mode gate",
        "<FactPanel v-if=\"scenario.currentScenarioMode === 'catalog-reference'\" />",
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    issues = gate.run_audit(reg)["issues"]
    assert len(issues) == 1
    assert "mode-invariant" in issues[0]


def test_computed_mode_guard_fails(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        'const showPanel = computed(\n'
        '  () => scenario.currentScenarioMode === "catalog-reference",\n'
        ");",
        '<FactPanel v-if="showPanel" />',
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    issues = gate.run_audit(reg)["issues"]
    assert len(issues) == 1


def test_transitive_multilevel_mode_guard_fails(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        'const isRef = computed(\n'
        '  () => scenario.currentScenarioMode === "catalog-reference",\n'
        ");\n"
        "const showPanel = computed(() => isRef.value);",
        '<FactPanel v-if="showPanel" />',
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    issues = gate.run_audit(reg)["issues"]
    assert len(issues) == 1


def test_inverse_mode_guard_fails(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "// inverse gate hides the fact inside catalog-reference",
        "<FactPanel v-if=\"scenario.currentScenarioMode !== 'catalog-reference'\" />",
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    assert len(gate.run_audit(reg)["issues"]) == 1


def test_vshow_mode_guard_fails(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "// v-show variant",
        "<FactPanel v-show=\"scenario.currentScenarioMode === 'catalog-reference'\" />",
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    assert len(gate.run_audit(reg)["issues"]) == 1


# ── Registry validation ───────────────────────────────────────────────────
def test_missing_component_path_fails(tmp_path: Path) -> None:
    _write_vue(tmp_path, "Consumer", "// no fact file", "<div />")
    reg = _write_registry(tmp_path, tmp_path, tmp_path / "DoesNotExist.vue")
    issues = gate.run_audit(reg)["issues"]
    assert any("does not exist" in i for i in issues)


def test_malformed_registry_missing_tokens_raises(tmp_path: Path) -> None:
    reg = tmp_path / "bad.yaml"
    reg.write_text(
        yaml.safe_dump(
            {
                "rule": 103,
                "scan_root": str(tmp_path),
                "fact_surface_components": [
                    {"name": "FactPanel", "path": str(tmp_path / "x.vue")}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        gate.run_audit(reg)


def test_malformed_registry_returns_exit_2(tmp_path: Path) -> None:
    reg = tmp_path / "bad.yaml"
    reg.write_text(yaml.safe_dump({"rule": 103}), encoding="utf-8")
    assert gate.main(["--check", "--registry", str(reg)]) == 2


# ── CLI exit codes ────────────────────────────────────────────────────────
def test_cli_check_returns_1_on_violation(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "// mode gate",
        "<FactPanel v-if=\"scenario.currentScenarioMode === 'catalog-reference'\" />",
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    assert gate.main(["--check", "--registry", str(reg)]) == 1


def test_cli_check_returns_0_when_clean(tmp_path: Path) -> None:
    fact = _write_vue(tmp_path, "FactPanel", "// fact surface", "<div>facts</div>")
    _write_vue(
        tmp_path,
        "Consumer",
        "const showPanel = computed(() => cloneSource != null);",
        '<FactPanel v-if="showPanel" />',
    )
    reg = _write_registry(tmp_path, tmp_path, fact)
    assert gate.main(["--check", "--registry", str(reg)]) == 0


# ── Live smoke: the real repository is clean after the fix ────────────────
def test_live_repo_smoke_is_clean() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["fact_surface_components"] >= 1
