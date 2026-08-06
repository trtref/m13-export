"""Rule #59 — unit tests for `tools/check_pyro_mcdc.py`
(Rule #29 essential / J-R2.5.5 DAL-B pyro safety chain MCDC coverage).

The gate reads a ``gcovr --json`` coverage report and asserts 100%
line + 100% branch coverage on two pinned safety-critical files:
``src/safety/pyro_controller.cpp`` + ``src/safety/pyro_arming.cpp``.
A shortfall fails the build (exit 1) with the uncovered line/branch
numbers; a missing entry / malformed report exits 2 (CI invariant
violation, distinct from gate failure).

The 5 mandatory test cases per Rule #59:
 1. negative — a coverage entry below 100% (line OR branch) is flagged
    by ``_check_one`` as FAIL with the uncovered-line list.
 2. positive — an entry at 100% line + 100% branch is PASS with the
    expected message format.
 3. allow-list / pinned-files enumeration — ``PINNED_FILES`` lists
    exactly the two pyro safety-chain files; drifting that tuple
    silently expands / shrinks the gate's scope.
 4. edge — entry not present in the report → FAIL with the not-present
    message; ``_basename_match`` handles Windows-style backslashes
    + relative vs absolute paths; missing report file → exit 2.
 5. smoke — the gate's CLI runs against a synthetic 100% report and
    exits 0 (the live repo's coverage report only exists post-CMake
    build; the synthetic report exercises the same CLI path).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_pyro_mcdc.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_pyro_mcdc", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _file_entry(file_path: str, lines: list[dict]) -> dict:
    """Build a single ``files[]`` entry in gcovr-JSON shape."""
    return {"file": file_path, "lines": lines}


def _line(n: int, count: int, branches: list[dict] | None = None) -> dict:
    """Build a single ``lines[]`` entry (gcovr 8.x shape)."""
    out: dict = {"line_number": n, "count": count}
    if branches is not None:
        out["branches"] = branches
    return out


def _make_full_coverage_report() -> dict:
    """Return a synthetic gcovr-JSON report with 100% line + 100% branch
    coverage on both PINNED_FILES (the gate's PASS scenario)."""
    return {
        "files": [
            _file_entry(
                "/abs/path/to/src/safety/pyro_controller.cpp",
                [
                    _line(10, 5, [{"count": 1}, {"count": 1}]),
                    _line(11, 3, [{"count": 2}, {"count": 1}]),
                ],
            ),
            _file_entry(
                "src/safety/pyro_arming.cpp",  # gcovr <8 used relative paths
                [
                    _line(20, 4, [{"count": 1}, {"count": 1}]),
                    _line(21, 2),  # no branches → branch_total stays at 0 for this line
                ],
            ),
        ]
    }


# ---------------------------------------------------------------------------
# 1. Negative — coverage shortfall is flagged
# ---------------------------------------------------------------------------


def test_negative_line_shortfall_detected(gate) -> None:
    """An uncovered line on a pinned file is reported as FAIL with the
    uncovered-line list surfaced for the operator."""
    report = {
        "files": [
            _file_entry(
                "src/safety/pyro_controller.cpp",
                [_line(10, 5), _line(11, 0)],  # line 11 uncovered
            ),
        ]
    }
    ok, msg = gate._check_one(report, "src/safety/pyro_controller.cpp")
    assert ok is False
    assert "FAIL" in msg
    assert "11" in msg  # the uncovered line number surfaces


def test_negative_branch_shortfall_detected(gate) -> None:
    """An uncovered branch on a pinned file is reported as FAIL with
    the line-of-the-uncovered-branch surfaced."""
    report = {
        "files": [
            _file_entry(
                "src/safety/pyro_arming.cpp",
                [
                    _line(20, 4, [{"count": 1}, {"count": 0}]),  # branch 2 uncovered
                ],
            ),
        ]
    }
    ok, msg = gate._check_one(report, "src/safety/pyro_arming.cpp")
    assert ok is False
    assert "FAIL" in msg
    assert "uncovered branch sites" in msg
    assert "20" in msg


# ---------------------------------------------------------------------------
# 2. Positive — 100% coverage passes
# ---------------------------------------------------------------------------


def test_positive_full_coverage_passes(gate) -> None:
    """100% line + 100% branch on a pinned file is PASS with the
    documented message shape."""
    report = _make_full_coverage_report()
    ok, msg = gate._check_one(report, "src/safety/pyro_controller.cpp")
    assert ok is True
    assert "PASS" in msg
    assert "src/safety/pyro_controller.cpp" in msg


# ---------------------------------------------------------------------------
# 3. PINNED_FILES enumeration — scope is exactly the two pyro files
# ---------------------------------------------------------------------------


def test_pinned_files_enumerate_safety_chain(gate) -> None:
    """``PINNED_FILES`` is the gate's scope (Rule #23 single source of
    truth). Drifting the tuple silently expands / shrinks coverage; the
    test pins the exact two files DAL-B reviewer evidence requires."""
    assert isinstance(gate.PINNED_FILES, tuple)
    assert len(gate.PINNED_FILES) == 2
    assert "src/safety/pyro_controller.cpp" in gate.PINNED_FILES
    assert "src/safety/pyro_arming.cpp" in gate.PINNED_FILES


# ---------------------------------------------------------------------------
# 4. Edge — missing entry, basename normalisation, missing report file
# ---------------------------------------------------------------------------


def test_edge_file_not_in_report_is_fail(gate) -> None:
    """A pinned file absent from the report is FAIL with the documented
    not-present message — Rule #13 fail-loud (a missing instrumentation
    is NOT a 100% pass)."""
    report = {"files": []}
    ok, msg = gate._check_one(report, "src/safety/pyro_controller.cpp")
    assert ok is False
    assert "not present in gcovr JSON" in msg


def test_edge_basename_match_normalises_slashes(gate) -> None:
    """``_basename_match`` handles Windows backslashes + absolute vs
    relative paths (gcovr 8.x emits absolute, older versions emit
    relative — both must work)."""
    assert gate._basename_match(
        "C:\\repo\\src\\safety\\pyro_controller.cpp",
        "src/safety/pyro_controller.cpp",
    )
    assert gate._basename_match(
        "/abs/path/src/safety/pyro_arming.cpp",
        "src/safety/pyro_arming.cpp",
    )
    # Suffix doesn't match the path → False.
    assert not gate._basename_match("/abs/path/other.cpp", "src/safety/pyro_arming.cpp")


def test_edge_select_file_entry_picks_by_suffix(gate) -> None:
    """``_select_file_entry`` picks the right entry from a mixed-path
    files[] list, returning None when no match."""
    report = {
        "files": [
            _file_entry("/abs/other.cpp", []),
            _file_entry("/abs/src/safety/pyro_controller.cpp", [_line(1, 1)]),
        ]
    }
    entry = gate._select_file_entry(report, "src/safety/pyro_controller.cpp")
    assert entry is not None
    assert entry["lines"] == [_line(1, 1)]
    assert gate._select_file_entry(report, "src/safety/missing.cpp") is None


def test_edge_summarise_counts_hits_and_branches(gate) -> None:
    """``_summarise`` rolls up the gcovr lines[] into hit/total counters
    and surfaces missed lines + branches separately."""
    entry = _file_entry(
        "src/safety/pyro_controller.cpp",
        [
            _line(10, 5, [{"count": 1}, {"count": 0}]),  # 1/2 branches
            _line(11, 0, [{"count": 0}]),  # uncovered line + branch
        ],
    )
    s = gate._summarise(entry)
    assert s["lines_total"] == 2
    assert s["lines_hit"] == 1
    assert s["lines_missed"] == [11]
    assert s["branches_total"] == 3
    assert s["branches_hit"] == 1
    # The missed-branch list captures the LINE NUMBER where each
    # uncovered branch lives — line 10 (the second branch) + line 11
    # (the single branch).
    assert sorted(s["branches_missed"]) == [10, 11]


def test_edge_missing_report_file_exits_2(tmp_path: Path) -> None:
    """A missing ``json_report`` arg path exits 2 (CI invariant
    violation, distinct from a coverage failure's exit 1)."""
    missing = tmp_path / "no_such_report.json"
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), str(missing)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=15,
    )
    assert result.returncode == 2, (
        f"expected exit 2 on missing report, got {result.returncode}:\n"
        f"--- STDERR ---\n{result.stderr}"
    )


def test_edge_malformed_report_exits_2(tmp_path: Path) -> None:
    """A malformed JSON report exits 2 (NOT a silent 0 — Rule #13)."""
    bad = tmp_path / "bad_report.json"
    bad.write_text("not valid json {[", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), str(bad)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=15,
    )
    assert result.returncode == 2


# ---------------------------------------------------------------------------
# 5. Smoke — gate CLI runs against a synthetic full-coverage report
# ---------------------------------------------------------------------------


def test_smoke_synthetic_full_coverage_report_exits_zero(tmp_path: Path) -> None:
    """The live repo only has a gcovr report after a CMake build; we
    exercise the same CLI path by feeding a synthetic 100% report and
    asserting exit 0 + the PASS line."""
    report_path = tmp_path / "coverage.json"
    report_path.write_text(json.dumps(_make_full_coverage_report()), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), str(report_path)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=15,
    )
    assert result.returncode == 0, (
        f"synthetic full coverage report failed (exit {result.returncode}):\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "PASS" in result.stdout
    assert "pyro safety chain" in result.stdout
