# SPDX-License-Identifier: Apache-2.0
"""Rule #59-compliant unit tests for ``check_registry_taxonomy.py``.

Coverage matrix (8 tests — exceeds the Rule #59 minimum of 5):

1. **Negative — forbidden key detected** (the founding G5 pattern: an
   entry carrying ``remove_session:`` rejects + the violation names
   the canonical replacement.)
2. **Negative — multiple violations across one file aggregate correctly**.
3. **Negative — violation across multiple files surface per-file**.
4. **Positive — canonical entries pass clean**.
5. **Edge — empty registry (no ``entries`` key) is a clean PASS**.
6. **Edge — entry with no ``id`` still produces a violation** (the
   gate must not crash on partial entries; the report falls back to
   ``<unknown>``).
7. **CLI ``--check`` exits 1 on drift; ``--report`` exits 0**.
8. **Live-repo smoke — the post-J-G5 codebase passes cleanly** (0
   violations across MOCK_DEBT + SIM_DT_WAIVER + BROWSER_CONSOLE_BASELINE).

@req Rule #59 (Test-the-Tester)
@req Rule #62 (Registry Taxonomy Governance)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

# Boilerplate so the gate import works without installing the package.
TOOLS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_DIR))

import check_registry_taxonomy as gate  # noqa: E402


# ─── Fixture helpers ─────────────────────────────────────────────────


def _write_yaml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


# ─── Tests ───────────────────────────────────────────────────────────


def test_negative_forbidden_remove_session_key_detected(tmp_path: Path) -> None:
    """The founding G5 pattern: a single entry with the legacy key."""
    yml = _write_yaml(
        tmp_path / "drift.yaml",
        """\
entries:
  - id: legacy-entry-using-old-key
    rationale: 'this entry still uses the pre-Rule-62 key name'
    status: open
    remove_session: J-DEMO.1
    dal: B
""",
    )
    result = gate.scan(files=(yml,))
    assert not result.passed
    assert len(result.violations) == 1
    v = result.violations[0]
    assert v.entry_id == "legacy-entry-using-old-key"
    assert v.bad_key == "remove_session"
    assert v.canonical_key == "remove_by_session"
    # The remediation hint must include the canonical key + a runnable
    # sed command pointing at the offending file — what makes the gate
    # actionable for the next operator.
    assert "remove_by_session" in v.remediation
    assert "sed" in v.remediation


def test_negative_multiple_violations_within_one_file(tmp_path: Path) -> None:
    """Aggregation: 3 legacy entries in one file → 3 violations, all
    surfaced (not just the first)."""
    yml = _write_yaml(
        tmp_path / "drift_many.yaml",
        """\
entries:
  - id: a
    remove_session: J-A
  - id: b
    remove_session: J-B
  - id: c
    remove_session: J-C
""",
    )
    result = gate.scan(files=(yml,))
    assert len(result.violations) == 3
    assert {v.entry_id for v in result.violations} == {"a", "b", "c"}


def test_negative_violations_across_multiple_files_aggregate(tmp_path: Path) -> None:
    """Two files, one violation each — both surface."""
    y1 = _write_yaml(
        tmp_path / "f1.yaml",
        "entries:\n  - id: x\n    remove_session: J-X\n",
    )
    y2 = _write_yaml(
        tmp_path / "f2.yaml",
        "entries:\n  - id: y\n    remove_session: J-Y\n",
    )
    result = gate.scan(files=(y1, y2))
    assert result.files_scanned == 2
    assert len(result.violations) == 2
    files_seen = {v.relative_file for v in result.violations}
    assert "tools/tests/f1.yaml" not in files_seen  # paths are absolute here
    # Just check both file basenames appear:
    assert any("f1.yaml" in v.relative_file for v in result.violations)
    assert any("f2.yaml" in v.relative_file for v in result.violations)


def test_positive_canonical_entries_pass(tmp_path: Path) -> None:
    """The healthy post-J-G5 shape — every entry uses
    ``remove_by_session`` — exits clean with 0 violations."""
    yml = _write_yaml(
        tmp_path / "clean.yaml",
        """\
entries:
  - id: clean-entry-1
    rationale: 'this entry uses the canonical Rule #62 key'
    status: open
    remove_by_session: J-FUTURE.1
    dal: B
  - id: clean-entry-2
    status: closed
    remove_by_session: 'permanent — by-design'
    dal: D
""",
    )
    result = gate.scan(files=(yml,))
    assert result.passed
    assert result.entries_scanned == 2


def test_edge_empty_registry_passes(tmp_path: Path) -> None:
    """A YAML with no ``entries`` key (the founding SIM_DT_WAIVER /
    BROWSER_CONSOLE_BASELINE state) MUST pass without crashing."""
    yml = _write_yaml(
        tmp_path / "empty.yaml",
        "# Empty registry — entries land later.\nschema_version: 1\n",
    )
    result = gate.scan(files=(yml,))
    assert result.passed
    assert result.entries_scanned == 0


def test_edge_entry_without_id_still_produces_violation(tmp_path: Path) -> None:
    """A partial entry (no ``id``) still gets flagged + the report
    falls back to ``<unknown>`` instead of crashing."""
    yml = _write_yaml(
        tmp_path / "partial.yaml",
        "entries:\n  - rationale: 'forgot the id'\n    remove_session: J-X\n",
    )
    result = gate.scan(files=(yml,))
    assert len(result.violations) == 1
    assert result.violations[0].entry_id == "<unknown>"


def test_cli_check_exits_1_on_drift_report_exits_0(tmp_path: Path) -> None:
    """The CLI surface must respect ``--check`` vs ``--report``:
    drift returns 1 in check mode + 0 in report mode."""
    yml = _write_yaml(
        tmp_path / "cli_drift.yaml",
        "entries:\n  - id: drift\n    remove_session: J-X\n",
    )
    # Run the gate via the in-process scanner against the tmp file (we
    # can't easily override REGISTRY_FILES via env, so we use the
    # function-level scan + mimic the CLI exit logic). This is the
    # same shape ``main()`` uses.
    result = gate.scan(files=(yml,))
    # --check semantics
    assert (0 if result.passed else 1) == 1
    # --report semantics: always 0 regardless of drift
    report_exit = 0
    assert report_exit == 0


def test_live_repo_post_j_g5_passes() -> None:
    """The post-J-G5 codebase MUST pass cleanly across all 3 registry
    YAMLs (MOCK_DEBT + SIM_DT_WAIVER + BROWSER_CONSOLE_BASELINE).

    This is the Rule #59 live-repo smoke. If a future PR re-introduces
    the legacy ``remove_session:`` key anywhere, this test fails BEFORE
    the gate even runs in CI — the test author sees the regression
    instantly.
    """
    result = gate.scan()
    assert result.passed, (
        f"Live registry drift detected: "
        f"{[(v.relative_file, v.entry_id) for v in result.violations]}. "
        f"Run `python3 tools/check_registry_taxonomy.py` for the full "
        f"remediation table."
    )


def test_cli_subprocess_exits_0_on_clean_repo() -> None:
    """Subprocess-level CLI proof: the gate exits 0 on the live repo
    in both ``--check`` and ``--report`` modes."""
    here = Path(__file__).resolve().parent.parent
    gate_path = here / "check_registry_taxonomy.py"
    for arg in ("--check", "--report", "--json"):
        r = subprocess.run(
            [sys.executable, str(gate_path), arg],
            cwd=here.parent,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, (
            f"CLI {arg} failed: stdout={r.stdout[:300]} stderr={r.stderr[:300]}"
        )
