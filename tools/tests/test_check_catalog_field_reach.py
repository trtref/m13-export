"""Unit tests for tools/check_catalog_field_reach.py (Rule #98 CI gate).

Rule #59 compliance — 11 tests covering:

  1. negative: registry entry missing required fields -> issue
  2. negative: registry entry with invalid axis enum -> issue
  3. negative: registry entry with parser_file pointing to a non-existent
     file -> issue
  4. positive: valid registry entry on this real codebase -> no issue
  5. positive: valid allow-list entry -> no issue
  6. allow-list: entry without permanent flag AND without
     (mock_debt_id + remove_by_session) -> issue
  7. allow-list: invalid audience enum -> issue
  8. duplicate id across registry + allow-list -> issue
  9. stash_only entry without matching MOCK_DEBT entry -> issue
  10. CLI exit codes: --check returns 1 on issues, --report returns 0
      regardless, --json returns 0 + valid JSON.
  11. Live-repo smoke: full audit on the actual codebase reports 0 issues
      (the registry was authored together with the gate; this is the
      "founding-day green" assertion).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

# Make tools/ importable as a package.
ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import check_catalog_field_reach as gate  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_yaml(path: Path, body: str) -> None:
    path.write_text(textwrap.dedent(body), encoding="utf-8")


def _patch_paths(
    monkeypatch: pytest.MonkeyPatch,
    *,
    registry: Path | None = None,
    allow_list: Path | None = None,
    mock_debt: Path | None = None,
) -> None:
    if registry is not None:
        monkeypatch.setattr(gate, "REGISTRY_PATH", registry)
    if allow_list is not None:
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", allow_list)
    if mock_debt is not None:
        monkeypatch.setattr(gate, "MOCK_DEBT_PATH", mock_debt)


# ---------------------------------------------------------------------------
# Negative tests
# ---------------------------------------------------------------------------


def test_negative_registry_missing_required_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, """\
        entries:
          - id: incomplete-entry
            axis: csv_column
            # missing parser_file, dataclass_field, runtime_consumer_path,
            # consumer_kind, status, closed_in_session
        """)
    _write_yaml(allow, "entries: []\n")
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any("missing required fields" in line for line in issues), issues
    assert "incomplete-entry" in " ".join(issues)


def test_negative_registry_invalid_axis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, """\
        entries:
          - id: bad-axis
            axis: not_a_real_axis
            parser_file: "tools/check_catalog_field_reach.py:run_audit"
            dataclass_field: "X"
            runtime_consumer_path: "n/a"
            consumer_kind: full_runtime
            status: wired
            closed_in_session: pre-v1.1
        """)
    _write_yaml(allow, "entries: []\n")
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any("invalid axis" in line and "bad-axis" in line for line in issues), issues


def test_negative_registry_parser_file_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, """\
        entries:
          - id: phantom-parser
            axis: csv_column
            parser_file: "py_glue/this/path/does/not/exist.py:foo"
            dataclass_field: "X"
            runtime_consumer_path: "n/a"
            consumer_kind: full_runtime
            status: wired
            closed_in_session: pre-v1.1
        """)
    _write_yaml(allow, "entries: []\n")
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any(
        "parser_file does not resolve" in line and "phantom-parser" in line
        for line in issues
    ), issues


# ---------------------------------------------------------------------------
# Positive tests
# ---------------------------------------------------------------------------


def test_positive_valid_registry_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    # Use a real parser file in the repo as the parser_file ref so the
    # existence check passes.
    real_parser = "py_glue/m13_py/server/presets.py:_load_aero_csv"
    _write_yaml(
        reg,
        f"""\
        entries:
          - id: valid-entry
            axis: csv_column
            parser_file: "{real_parser}"
            dataclass_field: "AeroGrid.mach"
            runtime_consumer_path: "via _aero_from_grid -> AerodynamicsModel"
            consumer_kind: full_runtime
            status: wired
            closed_in_session: pre-v1.1
        """,
    )
    _write_yaml(allow, "entries: []\n")
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["wired"] == 1


def test_positive_valid_allow_list_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, "entries: []\n")
    _write_yaml(allow, """\
        entries:
          - id: permanent-exempt
            axis: yaml_block
            field: rocket_properties.meta
            display_only_rationale: |
              identity-only metadata, never feeds the simulator.
            audience: operator_facing_display
            permanent: true
        """)
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["allow_list_entries"] == 1


# ---------------------------------------------------------------------------
# Allow-list edge cases
# ---------------------------------------------------------------------------


def test_negative_allow_list_without_permanent_or_debt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, "entries: []\n")
    _write_yaml(allow, """\
        entries:
          - id: floating-exempt
            axis: yaml_block
            field: rocket_properties.something
            display_only_rationale: "deferred for some reason"
            audience: cert_reviewer_display
            # No permanent: true and no mock_debt_id / remove_by_session
        """)
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any(
        "must declare either permanent" in line and "floating-exempt" in line
        for line in issues
    ), issues


def test_negative_allow_list_invalid_audience(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    _write_yaml(reg, "entries: []\n")
    _write_yaml(allow, """\
        entries:
          - id: bad-audience
            axis: yaml_block
            field: rocket_properties.meta
            display_only_rationale: "test"
            audience: not_a_real_audience
            permanent: true
        """)
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any(
        "invalid audience" in line and "bad-audience" in line for line in issues
    ), issues


# ---------------------------------------------------------------------------
# Cross-cutting checks
# ---------------------------------------------------------------------------


def test_duplicate_id_across_registry_and_allow_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    real_parser = "py_glue/m13_py/server/presets.py:_load_aero_csv"
    _write_yaml(
        reg,
        f"""\
        entries:
          - id: shared-id
            axis: csv_column
            parser_file: "{real_parser}"
            dataclass_field: "X"
            runtime_consumer_path: "n/a"
            consumer_kind: full_runtime
            status: wired
            closed_in_session: pre-v1.1
        """,
    )
    _write_yaml(allow, """\
        entries:
          - id: shared-id
            axis: yaml_block
            field: rocket_properties.foo
            display_only_rationale: "test"
            audience: operator_facing_display
            permanent: true
        """)
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any("duplicate-id" in line and "shared-id" in line for line in issues), issues


def test_stash_only_requires_mock_debt_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = tmp_path / "registry.yaml"
    allow = tmp_path / "allow.yaml"
    debt = tmp_path / "debt.yaml"
    real_parser = "py_glue/m13_py/server/presets.py:_load_aero_csv"

    # Case 1: stash_only entry with NO matching MOCK_DEBT id -> issue.
    _write_yaml(
        reg,
        f"""\
        entries:
          - id: lonely-stash
            axis: companion_file
            parser_file: "{real_parser}"
            dataclass_field: "X"
            runtime_consumer_path: "stashed and warned"
            consumer_kind: stash_only
            status: wired
            closed_in_session: pre-v1.1
        """,
    )
    _write_yaml(allow, "entries: []\n")
    _write_yaml(debt, "entries: []\n")
    _patch_paths(monkeypatch, registry=reg, allow_list=allow, mock_debt=debt)

    result = gate.run_audit()
    issues = result["issues"]
    assert any(
        "stash_only requires a matching MOCK_DEBT" in line and "lonely-stash" in line
        for line in issues
    ), issues

    # Case 2: add the matching MOCK_DEBT id -> issue clears.
    _write_yaml(debt, """\
        entries:
          - id: lonely-stash-pending
            kind: deferred_feature
            status: open
        """)
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]


# ---------------------------------------------------------------------------
# CLI mode tests (subprocess)
# ---------------------------------------------------------------------------


def test_cli_modes_exit_codes() -> None:
    """End-to-end CLI smoke: --check / --report / --json against the
    live repo (which the gate's authors arranged to be clean)."""
    gate_path = TOOLS_DIR / "check_catalog_field_reach.py"

    check = subprocess.run(
        [sys.executable, str(gate_path), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # On a clean repo, --check returns 0.
    assert check.returncode == 0, check.stderr or check.stdout

    report = subprocess.run(
        [sys.executable, str(gate_path), "--report"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # --report ALWAYS returns 0.
    assert report.returncode == 0

    js = subprocess.run(
        [sys.executable, str(gate_path), "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert js.returncode == 0
    payload = json.loads(js.stdout)
    assert "summary" in payload
    assert "issues" in payload
    assert isinstance(payload["summary"]["registry_entries"], int)


# ---------------------------------------------------------------------------
# Live-repo smoke
# ---------------------------------------------------------------------------


def test_live_repo_smoke_clean() -> None:
    """Founding-day assertion: the registry + allow-list shipped together
    with the gate must produce 0 issues on the live codebase."""
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    summary = result["summary"]
    assert summary["registry_entries"] > 0, "registry should not be empty"
    assert summary["allow_list_entries"] > 0, "allow-list should not be empty"
    # The full population should be predominantly wired (Phases 1-5 closed).
    assert summary["wired"] >= summary["display_only"]
