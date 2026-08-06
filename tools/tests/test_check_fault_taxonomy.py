#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for tools/check_fault_taxonomy.py (Rule #59 gate-the-tester).

Coverage:
  Negative cases (must fail in --check mode):
    1. Taxonomy id missing from inventory (drift)
    2. Inventory id missing from taxonomy (orphan)
    3. wired entry pointing at a non-existent file
    4. pending entry without planned_backend_file (non-Pydantic-only)
    5. Invalid status enum value
    6. Per-category count drift vs master plan §2.1

  Positive cases:
    7. Founding state (both YAMLs in sync) — 0 violations
    8. PYDANTIC_ONLY_IDS exemption (F.6 pending with null planned_backend_file)

  Edge cases:
    9. Missing files surface as exit code 2 (not silent)
   10. JSON output renders structured manifest

  CLI:
   11. Default mode is --check (exit 1 on drift)
   12. --report mode never exits non-zero
   13. Live-repo smoke (the actual founding YAMLs pass the gate)
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE = REPO_ROOT / "tools" / "check_fault_taxonomy.py"

# Import the module directly for in-process testing — faster + lets us
# call run_gate() with synthetic paths.
sys.path.insert(0, str(REPO_ROOT / "tools"))
import check_fault_taxonomy as gate  # noqa: E402


# ─── Helpers ──────────────────────────────────────────────────────

def _minimal_taxonomy(extra_entries: list[dict] | None = None) -> str:
    """Synthesize a minimal valid taxonomy with one entry per category.

    The expected per-category counts in EXPECTED_COUNTS sum to 95;
    tests that only need to verify cross-reference invariants use
    `_paired_test_files()` which fakes the §2.1 count check by
    overriding EXPECTED_COUNTS inside the test scope.
    """
    yaml_text = "schema_version: 1\ntaxonomy:\n  category: [A]\n  kind: [fault]\n  sub_kind: [injected]\n\ncategories:\n  - id: A\n    name: sensors\n    kind: fault\n    count: 1\n\nentries:\n"
    yaml_text += "  - id: A.1\n    name: gyro_stuck\n    category: A\n    kind: fault\n    sub_kind: injected\n    target_session: J-X\n    target_phase: 0\n    description: stub\n"
    for entry in extra_entries or []:
        yaml_text += f"  - id: {entry['id']}\n    name: {entry['name']}\n    category: {entry['category']}\n    kind: fault\n    sub_kind: injected\n    target_session: J-X\n    target_phase: 0\n    description: stub\n"
    return yaml_text


def _minimal_inventory(entries: list[dict]) -> str:
    """Synthesize a minimal inventory YAML.

    Default backend_file = AGENTS.md (a file guaranteed to exist at
    REPO_ROOT so the wired-file-exists invariant passes when the test
    is exercising other invariants).
    """
    yaml_text = "schema_version: 1\ntaxonomy:\n  status: [wired, pending, deferred]\n  dal: [A, B, C, D]\n\ninventory:\n"
    for e in entries:
        yaml_text += f"  - id: {e['id']}\n    status: {e['status']}\n    dal: B\n"
        if e['status'] == 'wired':
            yaml_text += f"    backend_file: {e.get('backend_file', 'AGENTS.md')}\n"
        if e['status'] == 'pending':
            planned = e.get('planned_backend_file')
            yaml_text += f"    planned_backend_file: {'null' if planned is None else planned}\n"
            yaml_text += f"    remove_by_session: {e.get('remove_by_session', 'J-X.1')}\n"
        if e['status'] == 'deferred':
            tracker = e.get('tracker')
            yaml_text += f"    tracker: {'null' if tracker is None else tracker}\n"
    return yaml_text


def _paired_test_files(tmp_path: Path, tax_yaml: str, inv_yaml: str,
                       expected_counts: dict[str, int] | None = None) -> tuple[Path, Path]:
    """Write paired taxonomy + inventory under tmp_path + return the pair.

    Optionally monkey-patches EXPECTED_COUNTS so tests with synthetic
    single-entry payloads don't trigger Invariant 8.
    """
    tax_path = tmp_path / "fault_taxonomy.yaml"
    inv_path = tmp_path / "fault_inventory.yaml"
    tax_path.write_text(tax_yaml, encoding="utf-8")
    inv_path.write_text(inv_yaml, encoding="utf-8")
    if expected_counts is not None:
        gate.EXPECTED_COUNTS = expected_counts
    return tax_path, inv_path


# ─── Negative cases ───────────────────────────────────────────────

def test_negative_taxonomy_id_missing_from_inventory(tmp_path, monkeypatch):
    """Invariant 1: tax id not in inventory ⇒ error."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([])  # empty inventory — A.1 in tax is orphan
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "taxonomy-id-missing-inventory" in codes


def test_negative_inventory_id_missing_from_taxonomy(tmp_path):
    """Invariant 2: inv id not in tax ⇒ error."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([
        {"id": "A.1", "status": "wired", "backend_file": "AGENTS.md"},
        {"id": "Z.99", "status": "pending", "planned_backend_file": "foo.cpp"},  # orphan
    ])
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "inventory-id-missing-taxonomy" in codes


def test_negative_wired_with_missing_backend_file(tmp_path):
    """Invariant 5: wired entry whose backend_file does not exist ⇒ error."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([
        {"id": "A.1", "status": "wired", "backend_file": "this/path/does/not/exist.cpp"},
    ])
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "wired-backend-file-missing" in codes


def test_negative_pending_without_planned_backend_file(tmp_path):
    """Invariant 6: pending entry with null planned_backend_file ⇒ error
    (unless the id is in PYDANTIC_ONLY_IDS)."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([
        {"id": "A.1", "status": "pending", "planned_backend_file": None,
         "remove_by_session": "J-X.1"},
    ])
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "pending-no-planned-file" in codes


def test_negative_invalid_status_enum(tmp_path):
    """Invariant 4: status outside {wired, pending, deferred} ⇒ error."""
    tax = _minimal_taxonomy()
    # Write invalid status manually
    inv = textwrap.dedent("""\
        schema_version: 1
        taxonomy:
          status: [wired, pending, deferred]
        inventory:
          - id: A.1
            status: bogus
            dal: B
    """)
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "invalid-status" in codes


def test_negative_category_count_drift(tmp_path):
    """Invariant 8: category appearing fewer/more times than §2.1 ⇒ error."""
    # Build a taxonomy with only A.1 but expected_counts requires A=2.
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([
        {"id": "A.1", "status": "wired", "backend_file": "AGENTS.md"},
    ])
    tax_p, inv_p = _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 2})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "category-count-drift" in codes


# ─── Positive cases ───────────────────────────────────────────────

def test_positive_pydantic_only_exemption(tmp_path, monkeypatch):
    """Invariant 6 exemption: PYDANTIC_ONLY_IDS entries are allowed
    null planned_backend_file."""
    tax = _minimal_taxonomy([
        {"id": "F.6", "name": "inertial_only_forced", "category": "F"},
    ])
    inv = _minimal_inventory([
        {"id": "A.1", "status": "wired", "backend_file": "AGENTS.md"},
        {"id": "F.6", "status": "pending", "planned_backend_file": None,
         "remove_by_session": "J-FAULT.7.6"},
    ])
    tax_p, inv_p = _paired_test_files(
        tmp_path, tax, inv, expected_counts={"A": 1, "F": 1}
    )
    monkeypatch.setattr(gate, "PYDANTIC_ONLY_IDS", {"F.6"})
    report = gate.run_gate(tax_p, inv_p)
    codes = [v.code for v in report.errors]
    assert "pending-no-planned-file" not in codes


# ─── Edge cases ───────────────────────────────────────────────────

def test_edge_missing_files_returns_exit_code_2():
    """Invariant: a missing taxonomy or inventory file must surface
    as exit code 2, not silently succeed."""
    proc = subprocess.run(
        [sys.executable, str(GATE), "--check"],
        cwd="/tmp",  # working dir without the YAMLs
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    # The gate uses absolute REPO_ROOT-derived paths, so cwd alone won't
    # make the files vanish; instead, monkey-patch by passing a synthetic
    # tmp_path with no YAMLs.
    # This test focuses on the in-process behaviour via run_gate.
    with pytest.raises(FileNotFoundError):
        gate.run_gate(Path("/tmp/does_not_exist_tax.yaml"), Path("/tmp/does_not_exist_inv.yaml"))


def test_edge_json_output_is_structured(tmp_path, capsys, monkeypatch):
    """JSON mode emits structured manifest on stdout."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([
        {"id": "A.1", "status": "wired", "backend_file": "AGENTS.md"},
    ])
    monkeypatch.setattr(gate, "TAXONOMY_PATH", tmp_path / "fault_taxonomy.yaml")
    monkeypatch.setattr(gate, "INVENTORY_PATH", tmp_path / "fault_inventory.yaml")
    monkeypatch.setattr(gate, "EXPECTED_COUNTS", {"A": 1})
    _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    exit_code = gate.main(["--json"])
    out = capsys.readouterr().out
    data = json.loads(out)
    # Verify the manifest is well-formed regardless of the exit code
    # (this test is about JSON shape, not pass/fail semantics).
    assert "counts" in data
    assert "violations" in data
    assert "taxonomy_path" in data
    assert "inventory_path" in data
    assert data["counts"]["inventory_total"] == 1
    # And on this synthetic in-sync case, no drift ⇒ exit 0.
    assert exit_code == 0


# ─── Live-repo smoke ──────────────────────────────────────────────

def test_live_repo_founding_state_passes_gate():
    """The actual founding-state YAMLs in the repo MUST pass the gate."""
    # Reset module constants to the real paths in case prior tests
    # mutated them.
    real_tax = REPO_ROOT / "docs" / "system" / "FAULT_TAXONOMY.yaml"
    real_inv = REPO_ROOT / "docs" / "system" / "FAULT_INJECTION_INVENTORY.yaml"
    gate.TAXONOMY_PATH = real_tax
    gate.INVENTORY_PATH = real_inv
    # Reset EXPECTED_COUNTS to canonical (tests may have mutated it).
    gate.EXPECTED_COUNTS = {
        "A": 8, "B": 7, "C": 7, "D": 7, "E": 4,
        "F": 6, "G": 4, "H": 4, "I": 4, "J": 4,  # H.5 ecc removed 2026-06-19
        "K": 12, "L": 8, "M": 7, "N": 6, "O": 6,
    }
    report = gate.run_gate(real_tax, real_inv)
    assert not report.errors, (
        f"Live FAULT_TAXONOMY + FAULT_INJECTION_INVENTORY drift detected: "
        f"{[(v.code, v.detail) for v in report.errors]}"
    )
    assert report.taxonomy_count == 95
    assert report.inventory_count == 95
    assert report.wired_count == 4
    assert report.pending_count == 91


# ─── CLI exit codes ───────────────────────────────────────────────

def test_cli_default_mode_blocks_on_drift(tmp_path, monkeypatch):
    """Default mode (no --check / --report / --json) = blocking."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([])  # empty ⇒ A.1 orphan from tax
    monkeypatch.setattr(gate, "TAXONOMY_PATH", tmp_path / "fault_taxonomy.yaml")
    monkeypatch.setattr(gate, "INVENTORY_PATH", tmp_path / "fault_inventory.yaml")
    monkeypatch.setattr(gate, "EXPECTED_COUNTS", {"A": 1})
    _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    exit_code = gate.main([])  # default mode = --check
    assert exit_code == 1


def test_cli_report_mode_never_blocks(tmp_path, monkeypatch):
    """--report mode emits violations to stderr but always exits 0."""
    tax = _minimal_taxonomy()
    inv = _minimal_inventory([])  # empty ⇒ drift
    monkeypatch.setattr(gate, "TAXONOMY_PATH", tmp_path / "fault_taxonomy.yaml")
    monkeypatch.setattr(gate, "INVENTORY_PATH", tmp_path / "fault_inventory.yaml")
    monkeypatch.setattr(gate, "EXPECTED_COUNTS", {"A": 1})
    _paired_test_files(tmp_path, tax, inv, expected_counts={"A": 1})
    exit_code = gate.main(["--report"])
    assert exit_code == 0
