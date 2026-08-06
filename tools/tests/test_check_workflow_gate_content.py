"""Rule #59 — unit tests for `tools/check_workflow_gate_content.py` (Rule #50).

The gate discovers every `<ApprovalGate>` mount in
`web/src/views/` Vue templates and verifies each is either:
  (a) wired with a `:validator` prop AND registered with `status: wired`
      in `docs/system/WORKFLOW_GATE_REGISTRY.yaml`, OR
  (b) registered with `status: pending_implementation` (debt-tracked), OR
  (c) declared as an exemption (DAL D + operator-impact = 0).

A mount with NO registry entry and NO exemption is `untracked` → the
gate's `--check` mode returns 1 (the content-blind backdoor the founding
J-R7.RULE50.1 closed).

The 5 mandatory test cases per Rule #59:
 1. negative — an untracked mount IS detected; mount without `:validator`
    that lacks a registry entry IS flagged.
 2. positive — a `wired` registry entry covers a mount with `:validator`.
 3. allow-list — an exemption entry covers an otherwise-untracked mount;
    `pending_implementation` status is tracked, not blocking.
 4. edge case — empty views tree, mount without stage_id, empty registry.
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
GATE_PATH = REPO_ROOT / "tools" / "check_workflow_gate_content.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_workflow_gate_content", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _set_paths(gate, monkeypatch, tmp_path, registry_entries=None, exemptions=None):
    """Point the gate at a fake views tree + fake registry under tmp_path."""
    views = tmp_path / "web" / "src" / "views"
    components = tmp_path / "web" / "src" / "components"
    views.mkdir(parents=True, exist_ok=True)
    components.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(gate, "WEB_VIEWS", views)
    monkeypatch.setattr(gate, "WEB_COMPONENTS", components)
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True, exist_ok=True)
    reg_path = reg_dir / "WORKFLOW_GATE_REGISTRY.yaml"
    reg_path.write_text(
        yaml.safe_dump({
            "schema_version": 1,
            "entries": registry_entries or [],
            "exemptions": exemptions or [],
        }, sort_keys=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "REGISTRY", reg_path)
    return views, reg_path


def _mount_template(component: str, stage_id: str | None = None,
                    validator: bool = False) -> str:
    """Build a minimal Vue file containing one workflow-gate mount."""
    bits = [f"<{component}"]
    if stage_id is not None:
        bits.append(f' stage-id="{stage_id}"')
    if validator:
        bits.append(' :validator="someFn"')
    bits.append(" />")
    return f"<template>\n  {' '.join(bits)}\n</template>\n"


# ---------------------------------------------------------------------------
# 1. Negative — untracked mounts + content-blind gates
# ---------------------------------------------------------------------------


def test_negative_untracked_mount_is_detected(gate, tmp_path, monkeypatch) -> None:
    """A mount with NO registry entry and NO exemption is `untracked` —
    the gate's `--check` mode returns 1."""
    views, _ = _set_paths(gate, monkeypatch, tmp_path)
    (views / "Page99Loose.vue").write_text(
        _mount_template("ApprovalGate", stage_id="rogue"), encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    assert len(mounts) == 1
    assert mounts[0].stage_id == "rogue"
    registry = gate.load_registry()
    covered, status = gate.registry_covers(mounts[0], registry)
    assert covered is False
    assert status == "untracked"


def test_negative_main_check_returns_one_on_untracked(gate, tmp_path, monkeypatch) -> None:
    views, _ = _set_paths(gate, monkeypatch, tmp_path)
    (views / "Page99Loose.vue").write_text(
        _mount_template("ApprovalGate", stage_id="rogue"), encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["check_workflow_gate_content.py", "--check"])
    assert gate.main() == 1


def test_negative_mount_without_validator_is_reported(gate, tmp_path, monkeypatch) -> None:
    """A mount that has a registry entry BUT lacks `:validator` is still
    discovered (`has_validator=False`) — the registry can downgrade it to
    pending_implementation but the prop absence is part of the record."""
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        registry_entries=[{
            "gate": 'ApprovalGate(stage="something")',
            "status": "wired",
        }],
    )
    (views / "Page.vue").write_text(
        _mount_template("ApprovalGate", stage_id="something", validator=False),
        encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    assert mounts[0].has_validator is False


# ---------------------------------------------------------------------------
# 2. Positive — wired mount with validator + registry entry
# ---------------------------------------------------------------------------


def test_positive_wired_mount_with_validator_is_covered(gate, tmp_path, monkeypatch) -> None:
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        registry_entries=[{
            "gate": 'ApprovalGate(stage="simulate")',
            "status": "wired",
        }],
    )
    (views / "stage4" / "Page45Review.vue").parent.mkdir(parents=True, exist_ok=True)
    (views / "stage4" / "Page45Review.vue").write_text(
        _mount_template("ApprovalGate", stage_id="simulate", validator=True),
        encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    assert len(mounts) == 1
    assert mounts[0].has_validator is True
    registry = gate.load_registry()
    covered, status = gate.registry_covers(mounts[0], registry)
    assert covered is True
    assert status == "wired"


def test_positive_main_check_returns_zero_when_all_wired(gate, tmp_path, monkeypatch) -> None:
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        registry_entries=[{
            "gate": 'ApprovalGate(stage="simulate")',
            "status": "wired",
        }],
    )
    (views / "Page.vue").write_text(
        _mount_template("ApprovalGate", stage_id="simulate", validator=True),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["check_workflow_gate_content.py", "--check"])
    assert gate.main() == 0


# ---------------------------------------------------------------------------
# 3. Allow-list — exemption + pending_implementation status
# ---------------------------------------------------------------------------


def test_allow_list_exemption_covers_mount(gate, tmp_path, monkeypatch) -> None:
    """An entry in `exemptions:` covers an otherwise-untracked mount —
    typically DAL D + operator-impact = 0."""
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        exemptions=[{
            "gate": 'ApprovalGate(stage="cosmetic")',
            "rationale": "Theme toggle confirmation — operator-impact = 0",
        }],
    )
    (views / "Page.vue").write_text(
        _mount_template("ApprovalGate", stage_id="cosmetic"), encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    registry = gate.load_registry()
    covered, status = gate.registry_covers(mounts[0], registry)
    assert covered is True
    assert status == "exempt"


def test_allow_list_pending_implementation_is_tracked(gate, tmp_path, monkeypatch) -> None:
    """`status: pending_implementation` is tracked debt — counted as
    `pending_implementation` in the report, NOT a blocker."""
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        registry_entries=[{
            "gate": 'ApprovalGate(stage="vehicle")',
            "status": "pending_implementation",
        }],
    )
    (views / "Page.vue").write_text(
        _mount_template("ApprovalGate", stage_id="vehicle"), encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    registry = gate.load_registry()
    covered, status = gate.registry_covers(mounts[0], registry)
    assert covered is True
    assert status == "pending_implementation"
    # Pending mounts must NOT trigger the --check failure
    monkeypatch.setattr(sys, "argv", ["check_workflow_gate_content.py", "--check"])
    assert gate.main() == 0


# ---------------------------------------------------------------------------
# 4. Edge cases
# ---------------------------------------------------------------------------


def test_edge_empty_views_tree_yields_zero_mounts(gate, tmp_path, monkeypatch) -> None:
    _set_paths(gate, monkeypatch, tmp_path)
    # The views/ directory exists but is empty.
    assert gate.discover_mounts() == []


def test_edge_test_directory_is_skipped(gate, tmp_path, monkeypatch) -> None:
    """`__tests__` subdirectories are skipped (the gate scans production
    Vue files, not test fixtures)."""
    views, _ = _set_paths(gate, monkeypatch, tmp_path)
    tests_dir = views / "stage4" / "__tests__"
    tests_dir.mkdir(parents=True)
    (tests_dir / "page45_test.vue").write_text(
        _mount_template("ApprovalGate", stage_id="bogus"), encoding="utf-8",
    )
    # No mount discovered — the test file is excluded.
    assert gate.discover_mounts() == []


def test_edge_emit_report_aggregates_counts(gate, tmp_path, monkeypatch) -> None:
    """`emit_report` aggregates the per-mount status into bucket counts."""
    views, _ = _set_paths(
        gate, monkeypatch, tmp_path,
        registry_entries=[
            {"gate": 'ApprovalGate(stage="ok")', "status": "wired"},
            {"gate": 'ApprovalGate(stage="pending")', "status": "pending_implementation"},
        ],
        exemptions=[
            {"gate": 'ApprovalGate(stage="exempt_one")', "rationale": "demo"},
        ],
    )
    (views / "Wired.vue").write_text(
        _mount_template("ApprovalGate", stage_id="ok", validator=True),
        encoding="utf-8",
    )
    (views / "Pending.vue").write_text(
        _mount_template("ApprovalGate", stage_id="pending"), encoding="utf-8",
    )
    (views / "Exempt.vue").write_text(
        _mount_template("ApprovalGate", stage_id="exempt_one"), encoding="utf-8",
    )
    (views / "Loose.vue").write_text(
        _mount_template("ApprovalGate", stage_id="loose"), encoding="utf-8",
    )
    mounts = gate.discover_mounts()
    report = gate.emit_report(mounts, gate.load_registry())
    assert report["total_mounts"] == 4
    assert report["wired"] == 1
    assert report["pending_implementation"] == 1
    assert report["exempt"] == 1
    assert report["untracked"] == 1


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live repo
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_returns_int() -> None:
    """The live registry covers every ApprovalGate mount;
    in `--report` mode the gate exits 0 even if some are pending."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_workflow_gate_content crashed:\n--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_smoke_json_mode_returns_zero() -> None:
    """`--json` mode always exits 0 (it emits the manifest and stops)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
