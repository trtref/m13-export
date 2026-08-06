"""Unit tests for :file:`tools/check_board_payload_inventory.py` (Rule #59).

The gate enforces Rule #96 (Payload Delivery Completeness). These tests
prove the gate actually catches what it claims to catch + that the live
repository inventory passes from day one.

Coverage (Rule #59 mandates ≥ 5 cases; we ship 9):

  1. Live-repo smoke: the founding 30-entry inventory passes (--check exits 0)
  2. Positive: a minimally valid synthetic inventory passes
  3. Negative: missing required field flagged
  4. Negative: status=wired with empty evidence side flagged
  5. Negative: status=pending without mock_debt_id flagged
  6. Negative: status=pending with mock_debt_id that doesn't resolve flagged
  7. Negative: duplicate id flagged
  8. Negative: category outside taxonomy enum flagged
  9. Edge: --report mode never fails the CI (always exit 0)

@req Rule #59 (Test-the-Tester) + Rule #96 (Payload Delivery Completeness).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_board_payload_inventory.py"


def _run_gate(*args: str) -> subprocess.CompletedProcess:
    """Invoke the gate as a subprocess + capture stdout/stderr/code."""
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
    )


def _write_minimal_valid_yaml(tmp_path: Path, status: str = "wired") -> Path:
    """Write a minimal but valid inventory with one entry of the given status."""
    if status == "wired":
        evidence = "{server: 'app.py:42', transfer: 'firmware_upload.py:80', on_board: 'bootloader/verify.cpp'}"
        mock_debt = "null"
        remove_by = "null"
    else:  # gap or pending
        evidence = "{server: 'n/a', transfer: 'n/a', on_board: 'planned'}"
        mock_debt = "test-debt-id"
        remove_by = "J-FAKE.1"
    yaml_text = textwrap.dedent(f"""
        schema_version: 1
        taxonomy:
          category: [cat_0_runtime_wiring, cat_1_firmware, cat_minus_1_transparency]
          status: [wired, partial, pending, gap, n_a]
          axiom_alignment: [axiom_1_single_code, axiom_independent]
        entries:
          - id: test-entry-1
            category: cat_1_firmware
            item: Test entry
            axiom_alignment: [axiom_1_single_code]
            server_source: "app.py:42"
            wire_mechanism: "transfer"
            on_board_parser: "bootloader/verify.cpp"
            status: {status}
            evidence: {evidence}
            mock_debt_id: {mock_debt}
            remove_by_session: {remove_by}
            founding_session: J-TEST.1
            rationale: |
              Test rationale.
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    return inv


def _write_empty_mock_debt(tmp_path: Path, extra_ids: list[str] | None = None) -> Path:
    """Write a synthetic MOCK_DEBT.yaml with optional extra entry ids."""
    md = tmp_path / "mock_debt.yaml"
    lines = ["schema_version: 1", "entries:"]
    if not extra_ids:
        lines.append("  []")
    else:
        for extra_id in extra_ids:
            lines.append(f"  - id: {extra_id}")
            lines.append("    kind: deferred_feature")
            lines.append("    location: test/test.py")
            lines.append("    pattern: \"test\"")
            lines.append("    owner: test")
            lines.append("    status: open")
            lines.append("    remove_by_session: J-FAKE.1")
            lines.append("    blocker: test")
            lines.append("    rationale: test")
            lines.append("    added_in: J-TEST.1")
            lines.append("    dal: D")
    md.write_text("\n".join(lines) + "\n")
    return md


# ---------------------------------------------------------------------------
# 1. Live-repo smoke — the founding 30-entry inventory must pass
# ---------------------------------------------------------------------------
def test_live_repo_passes():
    """The real inventory + real MOCK_DEBT must satisfy the contract.
    
    This is the smoke test that prevents the most catastrophic regression:
    if a future session adds an inventory entry without filling in the
    mock_debt_id field, this gate catches it.
    """
    result = _run_gate()
    assert result.returncode == 0, (
        f"live repo failed Rule #96 gate:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "no violations" in result.stdout


def test_live_repo_separates_live_partial_and_contained_categories():
    """Schema v2 exposes live payloads, one partial board-event row, and archives."""
    result = _run_gate()
    m = re.search(r"total entries:\s*(\d+)", result.stdout)
    assert m is not None, f"gate output missing 'total entries:' line:\n{result.stdout}"
    total = int(m.group(1))
    assert total == 7
    for cat in (
        "firmware",
        "flight_gnc_package",
        "gain_schedule_artifact",
        "board_event_binding_package",
        "flight_execution_package",
        "operational_mission_package",
        "calibration_package",
    ):
        assert cat in result.stdout, f"category {cat} missing from gate output"

    import yaml

    live = yaml.safe_load(
        (ROOT / "docs/system/BOARD_PAYLOAD_INVENTORY.yaml").read_text()
    )
    assert set(live["production_allow_list"]) == {
        "firmware",
        "flight_gnc_package",
        "gain_schedule_artifact",
        "board_event_binding_package",
        "calibration_package",
    }
    board_event = next(
        entry
        for entry in live["entries"]
        if entry["category"] == "board_event_binding_package"
    )
    assert board_event["status"] == "partial"


def test_schema_v2_cannot_reactivate_contained_execution(tmp_path: Path):
    """Removing the containment declaration must fail before evidence scan."""
    import yaml

    live = yaml.safe_load(
        (ROOT / "docs/system/BOARD_PAYLOAD_INVENTORY.yaml").read_text()
    )
    live["contained_package_schemas"] = []
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml.safe_dump(live, sort_keys=False))
    result = _run_gate("--inventory", str(inv))
    assert result.returncode == 2
    assert "must explicitly contain m13.flight-execution-package.v2" in result.stderr


def test_schema_v2_cannot_claim_contained_execution_is_wired(tmp_path: Path):
    """A contained historical schema cannot be advertised as board-wired."""
    import yaml

    live = yaml.safe_load(
        (ROOT / "docs/system/BOARD_PAYLOAD_INVENTORY.yaml").read_text()
    )
    execution = next(
        entry
        for entry in live["entries"]
        if entry["category"] == "flight_execution_package"
    )
    execution["status"] = "wired"
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml.safe_dump(live, sort_keys=False))
    result = _run_gate("--inventory", str(inv))
    assert result.returncode == 2
    assert "status=n_a and explicitly contained" in result.stderr


def test_schema_v2_cannot_reactivate_contained_operational_mission(tmp_path: Path):
    """OperationalMission v1 is archive evidence, not a production payload."""
    import yaml

    live = yaml.safe_load(
        (ROOT / "docs/system/BOARD_PAYLOAD_INVENTORY.yaml").read_text()
    )
    mission = next(
        entry
        for entry in live["entries"]
        if entry["category"] == "operational_mission_package"
    )
    mission["status"] = "partial"
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml.safe_dump(live, sort_keys=False))
    result = _run_gate("--inventory", str(inv))
    assert result.returncode == 2
    assert "operational_mission_package row must be status=n_a" in result.stderr


# ---------------------------------------------------------------------------
# 2. Positive — a minimally valid synthetic inventory passes
# ---------------------------------------------------------------------------
def test_minimal_valid_inventory_passes(tmp_path: Path):
    """A synthetic 1-entry inventory with status=wired + clean evidence passes."""
    inv = _write_minimal_valid_yaml(tmp_path, status="wired")
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 0, (
        f"minimal valid inventory failed:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )


# ---------------------------------------------------------------------------
# 3. Negative — missing required field
# ---------------------------------------------------------------------------
def test_missing_required_field_flagged(tmp_path: Path):
    """An entry missing `evidence` must fail the gate."""
    yaml_text = textwrap.dedent("""
        schema_version: 1
        taxonomy:
          category: [cat_1_firmware]
          status: [wired]
          axiom_alignment: [axiom_1_single_code]
        entries:
          - id: bad-entry
            category: cat_1_firmware
            item: Missing evidence
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: wired
            # evidence: MISSING
            mock_debt_id: null
            remove_by_session: null
            founding_session: J-TEST.1
            rationale: test
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "missing required field `evidence`" in result.stderr


# ---------------------------------------------------------------------------
# 4. Negative — status=wired with empty evidence side
# ---------------------------------------------------------------------------
def test_wired_with_empty_evidence_flagged(tmp_path: Path):
    """A status=wired entry with empty server-side evidence must fail."""
    yaml_text = textwrap.dedent("""
        schema_version: 1
        taxonomy:
          category: [cat_1_firmware]
          status: [wired]
          axiom_alignment: [axiom_1_single_code]
        entries:
          - id: wired-but-no-proof
            category: cat_1_firmware
            item: Wired but no proof
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: wired
            evidence:
              server: ""
              transfer: "ok"
              on_board: "ok"
            mock_debt_id: null
            remove_by_session: null
            founding_session: J-TEST.1
            rationale: test
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "evidence.server is empty" in result.stderr


# ---------------------------------------------------------------------------
# 5. Negative — status=pending without mock_debt_id
# ---------------------------------------------------------------------------
def test_pending_without_mock_debt_id_flagged(tmp_path: Path):
    """A status=pending entry without mock_debt_id must fail (Rule #11)."""
    yaml_text = textwrap.dedent("""
        schema_version: 1
        taxonomy:
          category: [cat_1_firmware]
          status: [pending]
          axiom_alignment: [axiom_1_single_code]
        entries:
          - id: pending-but-not-tracked
            category: cat_1_firmware
            item: Pending without tracker
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: pending
            evidence:
              server: "x"
              transfer: "y"
              on_board: "z"
            mock_debt_id: null
            remove_by_session: J-FAKE.1
            founding_session: J-TEST.1
            rationale: test
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "requires non-null `mock_debt_id`" in result.stderr


# ---------------------------------------------------------------------------
# 6. Negative — mock_debt_id that doesn't resolve
# ---------------------------------------------------------------------------
def test_gap_with_unresolved_mock_debt_id_flagged(tmp_path: Path):
    """A status=gap entry with mock_debt_id that isn't in MOCK_DEBT must fail."""
    inv = _write_minimal_valid_yaml(tmp_path, status="gap")
    # mock_debt has no entries — the gap entry's `test-debt-id` won't resolve
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "does not resolve to a real MOCK_DEBT" in result.stderr


def test_gap_with_resolved_mock_debt_id_passes(tmp_path: Path):
    """The positive counterpart — same gap entry passes when MOCK_DEBT has the id."""
    inv = _write_minimal_valid_yaml(tmp_path, status="gap")
    md = _write_empty_mock_debt(tmp_path, extra_ids=["test-debt-id"])
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 0, (
        f"gap with resolved mock_debt_id should pass:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )


# ---------------------------------------------------------------------------
# 7. Negative — duplicate id
# ---------------------------------------------------------------------------
def test_duplicate_id_flagged(tmp_path: Path):
    """Two entries with the same id must fail."""
    yaml_text = textwrap.dedent("""
        schema_version: 1
        taxonomy:
          category: [cat_1_firmware]
          status: [wired]
          axiom_alignment: [axiom_1_single_code]
        entries:
          - id: dupe
            category: cat_1_firmware
            item: First
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: wired
            evidence: {server: "x", transfer: "y", on_board: "z"}
            mock_debt_id: null
            remove_by_session: null
            founding_session: J-TEST.1
            rationale: a
          - id: dupe
            category: cat_1_firmware
            item: Second
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: wired
            evidence: {server: "x", transfer: "y", on_board: "z"}
            mock_debt_id: null
            remove_by_session: null
            founding_session: J-TEST.1
            rationale: b
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "duplicate id" in result.stderr


# ---------------------------------------------------------------------------
# 8. Negative — category outside taxonomy enum
# ---------------------------------------------------------------------------
def test_unknown_category_flagged(tmp_path: Path):
    """An entry with a category not in the taxonomy enum must fail."""
    yaml_text = textwrap.dedent("""
        schema_version: 1
        taxonomy:
          category: [cat_1_firmware]
          status: [wired]
          axiom_alignment: [axiom_1_single_code]
        entries:
          - id: bad-cat
            category: cat_unknown_99
            item: Unknown category
            axiom_alignment: [axiom_1_single_code]
            server_source: "x"
            wire_mechanism: "y"
            on_board_parser: "z"
            status: wired
            evidence: {server: "x", transfer: "y", on_board: "z"}
            mock_debt_id: null
            remove_by_session: null
            founding_session: J-TEST.1
            rationale: test
    """).strip()
    inv = tmp_path / "inv.yaml"
    inv.write_text(yaml_text)
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md))
    assert result.returncode == 1
    assert "not in taxonomy enum" in result.stderr


# ---------------------------------------------------------------------------
# 9. Edge — --report mode never fails
# ---------------------------------------------------------------------------
def test_report_mode_never_fails(tmp_path: Path):
    """--report mode is advisory: even with violations, exit 0."""
    inv = _write_minimal_valid_yaml(tmp_path, status="gap")
    # Without --mock-debt entry, the gap should be flagged — but --report exits 0
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md), "--report")
    assert result.returncode == 0, (
        f"--report mode should never fail, got exit {result.returncode}:\n"
        f"--- stderr ---\n{result.stderr}"
    )


# ---------------------------------------------------------------------------
# 10. JSON mode — emits machine-readable findings
# ---------------------------------------------------------------------------
def test_json_mode_emits_parseable_output(tmp_path: Path):
    """--json mode prints valid JSON with `ok` + `summary` + `errors` fields."""
    inv = _write_minimal_valid_yaml(tmp_path, status="gap")
    md = _write_empty_mock_debt(tmp_path)
    result = _run_gate("--inventory", str(inv), "--mock-debt", str(md), "--json")
    assert result.returncode == 0  # JSON mode itself doesn't fail
    payload = json.loads(result.stdout)
    assert "ok" in payload
    assert "summary" in payload
    assert "errors" in payload
    assert payload["ok"] is False  # gap with unresolved mock_debt → ok=False
    assert len(payload["errors"]) > 0


# ---------------------------------------------------------------------------
# 11. Axiom 3a — no Write API for Cat 3a params (J-BPI.2.5)
# ---------------------------------------------------------------------------
def test_axiom_3a_passes_on_live_repo():
    """The live embedded/ tree contains no forbidden write-API symbols.
    
    Flight package parameters are immutable after package verification; the
    retired standalone params loader must not return.
    """
    # Import the function directly for unit-level coverage
    import importlib.util
    gate_path = ROOT / "tools" / "check_board_payload_inventory.py"
    spec = importlib.util.spec_from_file_location("gate_mod", gate_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ok, violations = mod._check_axiom_3a_no_write_api()
    assert ok, f"Axiom 3a violations on live repo: {violations}"
    assert violations == []


# ---------------------------------------------------------------------------
# 12. Axiom 3b — CAL key independence placeholder (J-BPI.2.5)
# ---------------------------------------------------------------------------
def test_axiom_3b_passes_when_cal_signature_absent():
    """When cal_signature.cpp doesn't exist (Phase 4 K4 pending), the
    Axiom 3b check returns (True, []) — no violations."""
    import importlib.util
    gate_path = ROOT / "tools" / "check_board_payload_inventory.py"
    spec = importlib.util.spec_from_file_location("gate_mod", gate_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ok, violations = mod._check_axiom_3b_cal_key_independence()
    # Today: file absent → ok=True, violations=[]
    # When Phase 4 K4 lands: this test will need an update to assert
    # the file exists + has the right symbols
    assert ok, f"Axiom 3b violations on live repo: {violations}"
    assert violations == []
