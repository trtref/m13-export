"""Unit tests for `tools/check_cross_language_matrix.py` (Rule #64 meta-gate).

Rule #59 case classes for the cross-language parity meta-gate:

  1. wired + existing gate file        -> clean
  2. wired + missing gate file         -> issue
  3. wired + no `gate` declared        -> issue
  4. partial without tracker           -> issue
  5. pending without remove_by_session -> issue
  6. invalid status value              -> issue
  7. missing required keys             -> issue
  8. duplicate boundary id             -> issue (run_checks on tmp)
  9. missing canonical boundary        -> issue (run_checks on tmp)
 10. CLI --check / --json / live-repo smoke (real matrix must pass clean)
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_cross_language_matrix as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_cross_language_matrix.py"
# A path guaranteed to exist on disk for the "wired + valid gate" positive case.
REAL_GATE = "tools/check_cross_language_matrix.py"


def _wired(**kw):
    base = {
        "id": "ts_python_pydantic",
        "description": "x",
        "source": "a",
        "target": "b",
        "status": "wired",
        "gate": REAL_GATE,
    }
    base.update(kw)
    return base


# 1. wired + existing gate -> clean
def test_wired_with_existing_gate_is_clean():
    assert gate.classify_entry(_wired()) == []


# 2. wired + missing gate file -> issue
def test_wired_with_missing_gate_flagged():
    issues = gate.classify_entry(_wired(gate="tools/does_not_exist_xyz.py"))
    assert any("gate file missing" in i for i in issues)


# 3. wired + no gate declared -> issue
def test_wired_without_gate_flagged():
    e = _wired()
    del e["gate"]
    issues = gate.classify_entry(e)
    assert any("no `gate` declared" in i for i in issues)


# 4. partial without tracker -> issue
def test_partial_without_tracker_flagged():
    e = {
        "id": "cpp_header_pybind",
        "description": "x",
        "source": "a",
        "target": "b",
        "status": "partial",
    }
    issues = gate.classify_entry(e)
    assert any("mock_debt_id" in i for i in issues)
    assert any("remove_by_session" in i for i in issues)


# 5. pending without remove_by_session -> issue
def test_pending_without_remove_by_session_flagged():
    e = {
        "id": "json_schema_ts",
        "description": "x",
        "source": "a",
        "target": "b",
        "status": "pending",
        "mock_debt_id": "some-debt",
    }
    issues = gate.classify_entry(e)
    assert any("remove_by_session" in i for i in issues)


# 6. invalid status -> issue
def test_invalid_status_flagged():
    issues = gate.classify_entry(_wired(status="bogus"))
    assert any("not in taxonomy" in i for i in issues)


# 7. missing required keys -> issue
def test_missing_required_keys_flagged():
    issues = gate.classify_entry({"id": "x", "status": "wired", "gate": REAL_GATE})
    assert any("missing required keys" in i for i in issues)


def _write_matrix(tmp_path: Path, boundaries_yaml: str) -> Path:
    p = tmp_path / "matrix.yaml"
    p.write_text(
        "schema_version: 1\nboundaries:\n" + textwrap.indent(boundaries_yaml, "  "),
        encoding="utf-8",
    )
    return p


# 8. duplicate boundary id -> issue
def test_duplicate_id_flagged(tmp_path):
    # Two entries share the same id; both otherwise valid wired entries.
    body = textwrap.dedent(
        f"""\
        - id: ts_python_pydantic
          description: x
          source: a
          target: b
          status: wired
          gate: {REAL_GATE}
        - id: ts_python_pydantic
          description: x
          source: a
          target: b
          status: wired
          gate: {REAL_GATE}
        """
    )
    summary = gate.run_checks(_write_matrix(tmp_path, body))
    assert summary["ok"] is False
    assert any("duplicate boundary id" in i for i in summary["issues"])


# 9. missing canonical boundary -> issue
def test_missing_canonical_boundary_flagged(tmp_path):
    # Only one canonical boundary present; the other five are missing.
    body = textwrap.dedent(
        f"""\
        - id: ts_python_pydantic
          description: x
          source: a
          target: b
          status: wired
          gate: {REAL_GATE}
        """
    )
    summary = gate.run_checks(_write_matrix(tmp_path, body))
    assert summary["ok"] is False
    assert any("canonical boundaries missing" in i for i in summary["issues"])


# 10a. live-repo smoke: the real matrix must pass --check cleanly
def test_live_repo_check_passes_clean():
    summary = gate.run_checks()
    assert summary["ok"] is True, f"real matrix has issues: {summary['issues']}"
    assert summary["wired"] + summary["partial"] + summary["pending"] == 6


# 10b. CLI --check exit code + --json shape on the real matrix
def test_cli_check_and_json():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr

    rj = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    assert rj.returncode == 0
    data = json.loads(rj.stdout)
    assert data["ok"] is True
    assert len(data["boundaries"]) == 6
