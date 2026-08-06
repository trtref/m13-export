"""Rule #59 — unit tests for `tools/check_permanent_entries_closed.py`.

The gate enforces the AGENTS.md §1 Rule #7 (Mock Debt Register) hygiene
contract: the register tracks OPEN debt — entries that are by-design
(their `remove_by_session` literally says `permanent ...` or `never ...`
or `by design`) MUST carry `status: closed` + `permanent: true` so the
audit counter does NOT inflate the OPEN count with non-debt items.

The 5 mandatory test cases per Rule #59:
 1. negative — a by-design entry without `status: closed` is leaked;
    a closed entry without `permanent: true` is leaked.
 2. positive — a by-design entry with both `status: closed` + `permanent:
    true` passes; non-by-design entries are silently skipped.
 3. allow-list / waiver — entries that are NOT by-design (their
    `remove_by_session` is a real session ID) are entirely outside the
    gate's scope; the `permanent_count` mirrors the by-design set.
 4. edge case — missing MOCK_DEBT.yaml is FileNotFoundError; `is_by_design`
    is case-insensitive substring match; non-dict entries are skipped.
 5. smoke — the gate's CLI runs against the live MOCK_DEBT.yaml.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_permanent_entries_closed.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_permanent_entries_closed", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _write_mock_debt(tmp_path: Path, gate, monkeypatch, body: str) -> Path:
    """Redirect the gate's `MOCK_DEBT` constant at a tmp YAML."""
    p = tmp_path / "MOCK_DEBT.yaml"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(gate, "MOCK_DEBT", p)
    return p


# ---------------------------------------------------------------------------
# 1. Negative — leaked by-design entries
# ---------------------------------------------------------------------------


def test_negative_by_design_entry_missing_status_closed_leaks(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An entry with `remove_by_session: permanent ...` but no
    `status: closed` annotation is the founding J-R7.13.2-HYGIENE leak
    pattern — it inflates the OPEN-debt counter."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - id: leaked-permanent\n"
        "    remove_by_session: 'permanent — the verified contract'\n"
        # NO status: closed, NO permanent: true
    )
    result = gate.check_gate()
    assert result.passed is False
    assert result.permanent_count == 1
    assert any("leaked-permanent" in leak for leak in result.leaks)


def test_negative_closed_but_missing_permanent_flag_leaks(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An entry that has `status: closed` but is MISSING the
    `permanent: true` annotation still trips the audit tool — the gate
    flags it so the canonical pair is always present together."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - id: half-closed-permanent\n"
        "    remove_by_session: 'never — by design'\n"
        "    status: closed\n"
        # missing permanent: true
    )
    result = gate.check_gate()
    assert result.passed is False
    assert any("permanent: true" in leak for leak in result.leaks)


# ---------------------------------------------------------------------------
# 2. Positive — properly closed by-design entries pass
# ---------------------------------------------------------------------------


def test_positive_canonical_permanent_entry_passes(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A by-design entry with BOTH `status: closed` AND `permanent: true`
    annotation passes — the canonical pair is in place, audit counter
    is accurate."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - id: properly-closed\n"
        "    remove_by_session: 'permanent — bool-return is the verified contract'\n"
        "    status: closed\n"
        "    permanent: true\n"
        "    closed_at: '2026-06-02'\n"
        "    closed_by_session: 'J-R7.13.2-HYGIENE'\n"
    )
    result = gate.check_gate()
    assert result.passed is True
    assert result.leaks == []
    assert result.permanent_count == 1


def test_positive_real_session_id_skipped_by_gate(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An entry with a real session ID in `remove_by_session` (e.g.
    `J-R7.50.3`) is NOT by-design — the gate skips it entirely. The
    entry might still be open debt, but THIS gate doesn't enforce
    real-debt-entries (other gates handle that)."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - id: real-debt-entry\n"
        "    remove_by_session: 'J-R7.50.3'\n"
        # No status, no permanent — but it's not by-design, so OK
    )
    result = gate.check_gate()
    assert result.passed is True
    assert result.permanent_count == 0
    assert result.total_entries == 1


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — non-by-design entries are out of scope
# ---------------------------------------------------------------------------


def test_allow_list_mixed_entries_only_by_design_checked(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """In a mixed registry, only the by-design entries are checked.
    Real-debt entries (with real session IDs) are silently passed —
    they're handled by other gates."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - id: real-1\n"
        "    remove_by_session: 'J-R8.0.1'\n"
        "  - id: by-design-clean\n"
        "    remove_by_session: 'permanent — fail-loud is the contract'\n"
        "    status: closed\n"
        "    permanent: true\n"
        "  - id: real-2\n"
        "    remove_by_session: 'J-R8.0.2'\n"
    )
    result = gate.check_gate()
    assert result.passed is True
    assert result.total_entries == 3
    # Only one by-design entry was even considered
    assert result.permanent_count == 1


def test_allow_list_is_by_design_case_insensitive(gate) -> None:
    """`is_by_design` matches `permanent`, `never`, `by design`
    case-insensitively (operators write them inconsistently)."""
    assert gate.is_by_design({"remove_by_session": "permanent — by design"}) is True
    assert gate.is_by_design({"remove_by_session": "PERMANENT contract"}) is True
    assert gate.is_by_design({"remove_by_session": "Never (intentional)"}) is True
    assert gate.is_by_design({"remove_by_session": "by design"}) is True
    assert gate.is_by_design({"remove_by_session": "By Design — kept forever"}) is True
    # Real session IDs are NOT by-design
    assert gate.is_by_design({"remove_by_session": "J-R7.50.3"}) is False
    # Empty / missing
    assert gate.is_by_design({"remove_by_session": ""}) is False
    assert gate.is_by_design({}) is False


# ---------------------------------------------------------------------------
# 4. Edge — missing file, non-dict entries, empty registry
# ---------------------------------------------------------------------------


def test_edge_missing_mock_debt_raises_file_not_found(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """`check_gate` raises FileNotFoundError when the registry doesn't
    exist (the CLI's `main()` translates this to exit 2)."""
    monkeypatch.setattr(gate, "MOCK_DEBT", tmp_path / "does_not_exist.yaml")
    with pytest.raises(FileNotFoundError):
        gate.check_gate()


def test_edge_empty_entries_list_passes(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An empty `entries: []` registry passes — zero by-design,
    zero leaks."""
    _write_mock_debt(tmp_path, gate, monkeypatch, "entries: []\n")
    result = gate.check_gate()
    assert result.passed is True
    assert result.total_entries == 0
    assert result.permanent_count == 0


def test_edge_non_dict_entries_skipped(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """Non-dict items in `entries` (rare, but possible from YAML
    misformat) are skipped — the gate degrades gracefully rather
    than crashing."""
    _write_mock_debt(tmp_path, gate, monkeypatch,
        "entries:\n"
        "  - 'just-a-string-not-a-mapping'\n"
        "  - id: real-by-design\n"
        "    remove_by_session: 'permanent — by design'\n"
        "    status: closed\n"
        "    permanent: true\n"
    )
    result = gate.check_gate()
    assert result.passed is True
    # Two entries total, one is by-design (the string is skipped)
    assert result.permanent_count == 1


def test_edge_gate_result_dataclass_defaults(gate) -> None:
    """`GateResult` dataclass has the documented field set."""
    r = gate.GateResult(passed=True)
    assert r.passed is True
    assert r.total_entries == 0
    assert r.permanent_count == 0
    assert r.leaks == []


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live MOCK_DEBT.yaml
# ---------------------------------------------------------------------------


def test_smoke_live_repo_runs_without_crash() -> None:
    """The CLI runs against the live `docs/system/MOCK_DEBT.yaml`.
    Exit 0 (clean) or 1 (leaks present) — exit 2 (missing file) is a
    regression."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_permanent_entries_closed regressed:\n"
        f"--- STDOUT ---\n{result.stdout[-2000:]}\n"
        f"--- STDERR ---\n{result.stderr[-1500:]}"
    )


def test_smoke_help_flag_succeeds() -> None:
    """`--help` always exits 0 and prints the docstring summary."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--help"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=10,
    )
    assert result.returncode == 0
    assert "MOCK_DEBT" in result.stdout
