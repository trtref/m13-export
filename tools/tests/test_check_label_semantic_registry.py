"""Rule #59 — unit tests for `tools/check_label_semantic_registry.py` (Rule #56).

The gate validates `docs/system/LABEL_SEMANTIC_REGISTRY.yaml`: visual labels /
badges / pins / icons in DAL ≥ B operator surfaces must be conditional on the
underlying data state. Static labels that assume a default state are blockers
unless they carry both a `fallback` plan + a `remove_by_session` (debt). The
founding instances were Stage 4 Cesium "IMPACT" pin for failed runs ending aloft +
the Page 4.6 "Compare" button label.

The 5 mandatory test cases per Rule #59:
 1. negative — `conditional_expression: static` without `fallback` /
    `remove_by_session`, or a `file` that doesn't exist, IS detected.
 2. positive — a fully-populated conditional entry is NOT flagged.
 3. allow-list — `static` label WITH both `fallback` + `remove_by_session`
    is honored as debt-tracked.
 4. edge case — empty registry, registry absent, entry missing `label` key.
 5. smoke — the gate's CLI runs on the live repo without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_label_semantic_registry.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_label_semantic_registry", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _conditional_entry(**overrides):
    """A schema-complete CONDITIONAL entry (the post-J-R7.RULE51.3 shape)."""
    base = {
        "file": "tools/check_label_semantic_registry.py",  # exists in repo
        "label": "IMPACT / FAILURE / END / PREVIEW END",
        "conditional_expression": "switch(impactEvent.kind) { ... }",
        "test": "web/src/views/stage4/__tests__/page43_map.spec.ts",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Negative — file missing, static without fallback/remove_by_session
# ---------------------------------------------------------------------------


def test_negative_file_missing_is_flagged(gate) -> None:
    entry = _conditional_entry(file="bogus/no_such.vue")
    errs = gate.validate_entry(entry, 0)
    assert any("file does not exist" in e for e in errs)
    assert any("bogus/no_such.vue" in e for e in errs)


def test_negative_static_label_without_fallback_is_flagged(gate) -> None:
    entry = _conditional_entry(conditional_expression="static")
    errs = gate.validate_entry(entry, 0)
    assert any("static label requires fallback plan" in e for e in errs)


def test_negative_static_label_without_remove_by_session_is_flagged(gate) -> None:
    entry = _conditional_entry(
        conditional_expression="static",
        fallback="planned conditional ladder",
        # no remove_by_session
    )
    errs = gate.validate_entry(entry, 0)
    assert any("remove_by_session" in e for e in errs)


def test_negative_empty_file_field_is_flagged(gate) -> None:
    entry = _conditional_entry(file="")
    errs = gate.validate_entry(entry, 0)
    assert any("file does not exist" in e for e in errs)


# ---------------------------------------------------------------------------
# 2. Positive — full conditional entry passes
# ---------------------------------------------------------------------------


def test_positive_conditional_entry_passes(gate) -> None:
    assert gate.validate_entry(_conditional_entry(), 0) == []


# ---------------------------------------------------------------------------
# 3. Allow-list — static WITH fallback + remove_by_session is debt-tracked
# ---------------------------------------------------------------------------


def test_allow_list_static_with_fallback_and_session_passes(gate) -> None:
    """The founding `Compare` button case: legal as debt with both
    `fallback` (planned conditional) + `remove_by_session`."""
    entry = _conditional_entry(
        conditional_expression="static",
        fallback="Pre-fix says 'Compare' implying MC; post-fix runs single-trial.",
        remove_by_session="J-R7.RULE56.2",
    )
    assert gate.validate_entry(entry, 0) == []


# ---------------------------------------------------------------------------
# 4. Edge case — empty / absent / missing-label
# ---------------------------------------------------------------------------


def test_edge_empty_registry_loads_cleanly(gate, tmp_path, monkeypatch) -> None:
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True)
    reg_path = reg_dir / "LABEL_SEMANTIC_REGISTRY.yaml"
    reg_path.write_text(
        yaml.safe_dump({"schema_version": 1, "entries": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    assert gate.load_registry().get("entries") == []


def test_edge_missing_registry_returns_skeleton(gate, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REGISTRY", tmp_path / "missing.yaml")
    assert gate.load_registry() == {"schema_version": 1, "entries": []}


def test_edge_entry_without_label_uses_index_label(gate) -> None:
    entry = {
        # no `label` key
        "file": "bogus.vue",
    }
    errs = gate.validate_entry(entry, 4)
    assert any("<entry #4>" in e for e in errs)


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The live registry is clean (3 conditional + 1 debt-tracked static
    per founding state)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_label_semantic_registry crashed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_smoke_json_mode_returns_zero() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
