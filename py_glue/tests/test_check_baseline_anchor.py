"""J-R7.10.3 — Tests for `tools/check_baseline_anchor.py` (Rule #19).

The CI gate is itself code; per Rule #5 it needs regression tests
that prove:
  (a) the live registry + MOCK_DEBT pair passes (so any future drift fails),
  (b) injected drift fails the gate with the right issue kind,
  (c) the parser correctly distinguishes anchored vs. legacy-debt
      vs. unanchored algorithms.

@req SR-DSN-RULE19-GATE-001 Rule #19 CI gate
"""
from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_baseline_anchor.py"


def _load_tool():
    """Import the script as a module without invoking its CLI."""
    spec = importlib.util.spec_from_file_location(
        "check_baseline_anchor", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_baseline_anchor"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# 1. Live registry + MOCK_DEBT passes
# ---------------------------------------------------------------------------
def test_live_registry_passes(tool) -> None:
    """The HEAD state of `BASELINE_REGISTRY.yaml` + `MOCK_DEBT.yaml`
    must have zero Rule #19 drift. Any new flight `.cpp` that lands
    without either an anchor entry or a `baseline_missing` debt entry
    will fail this — exactly the protection Rule #19 provides.
    """
    issues, summary = tool.audit()
    assert issues == [], (
        f"Live Rule #19 gate must be green at HEAD. "
        f"Got {len(issues)} drift issue(s):\n"
        + "\n".join(f"  - [{i.entry_id}] {i.kind}: {i.detail}" for i in issues[:10])
    )
    # Sanity: summary keys exist + look plausible.
    assert summary["registry_entries"] >= 10
    assert summary["flight_files_in_scope"] >= 50
    assert summary["anchored_files"] >= 10


def test_summary_arithmetic_consistent(tool) -> None:
    """anchored + baseline_missing >= flight_files_in_scope.

    The relationship is `>=` (not `==`) because a single anchored
    file can have multiple registry entries (e.g. ekf15 has both
    Markley 2003 and Sola 2017 entries).
    """
    _issues, summary = tool.audit()
    assert (
        summary["anchored_files"] + summary["baseline_missing_debt"]
        >= summary["flight_files_in_scope"]
    ), summary


# ---------------------------------------------------------------------------
# 2. Per-validator unit tests (use monkeypatch to inject malformed entries)
# ---------------------------------------------------------------------------
def _validate(tool, entry: dict) -> list:
    """Helper: run _validate_entry on a single dict, return Issues."""
    anchored: set[str] = set()
    return tool._validate_entry(entry, anchored)


def test_validator_missing_id_raises_issue(tool) -> None:
    entry = {
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "A real-looking citation 20+ chars.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "missing_id" in kinds


def test_validator_missing_algorithm_path_raises_issue(tool) -> None:
    entry = {
        "id": "made-up-entry",
        "algorithm": "core_cpp/src/nav/does_not_exist.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "A real-looking citation 20+ chars.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "algorithm_path_missing" in kinds


def test_validator_invalid_source_type_raises_issue(tool) -> None:
    entry = {
        "id": "bad-source-type",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "blog_post",   # invalid
            "citation": "Some blogger circa 2024.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "source_type_invalid" in kinds


def test_validator_forbidden_wikipedia_citation_raises_issue(tool) -> None:
    entry = {
        "id": "bad-wikipedia",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "See https://en.wikipedia.org/wiki/Kalman_filter",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "source_citation_forbidden" in kinds


def test_validator_forbidden_tbd_citation_raises_issue(tool) -> None:
    entry = {
        "id": "bad-tbd",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "TBD — to be cited later.",   # forbidden
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "source_citation_forbidden" in kinds


def test_validator_short_citation_raises_issue(tool) -> None:
    entry = {
        "id": "short-citation",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "short",   # <20 chars
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "source_citation_too_short" in kinds


def test_validator_missing_locator_raises_issue(tool) -> None:
    entry = {
        "id": "no-locator",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Author (Year). Title. Journal, vol., pp.",
            # locator omitted
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "source_locator_missing" in kinds


def test_validator_invalid_dal_raises_issue(tool) -> None:
    entry = {
        "id": "bad-dal",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Author (Year). Title. Journal, vol., pp.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "X",   # not A/B/C/D
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "dal_invalid" in kinds


def test_validator_category_mismatch_raises_issue(tool) -> None:
    """If registry says `flight_essential` but the .cpp header says
    `flight_optional` (or vice-versa), the gate must surface the drift.
    """
    entry = {
        "id": "category-mismatch",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",   # header says flight_optional
        "category": "flight_essential",              # registry says wrong
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Author (Year). Title. Journal, vol., pp.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": {"x": "≤ 0.1%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "category_mismatch" in kinds


def test_validator_theoretical_bound_without_tolerance_raises_issue(tool) -> None:
    """When csv_fixture is null (theoretical bound), tolerance is
    required (else the gate has nothing to check).
    """
    entry = {
        "id": "no-tolerance",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Author (Year). Title. Journal, vol., pp.",
            "locator": "§5",
        },
        "csv_fixture": None,
        "tolerance": None,   # missing
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "theoretical_bound_no_tolerance" in kinds


def test_validator_csv_fixture_missing_raises_issue(tool) -> None:
    entry = {
        "id": "no-csv",
        "algorithm": "core_cpp/src/nav/ekf15.cpp",
        "category": "flight_optional",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Author (Year). Title. Journal, vol., pp.",
            "locator": "§5",
        },
        "csv_fixture": "core_cpp/tests/baselines/imaginary/missing.csv",
        "tolerance": {"x": "±5%"},
        "test_file": None,
        "dal": "B",
    }
    issues = _validate(tool, entry)
    kinds = {i.kind for i in issues}
    assert "csv_fixture_missing" in kinds


def test_valid_source_types_constant_canonical(tool) -> None:
    """The set of valid source types must include the canonical
    industry references Rule #19 names. Drift here would silently
    permit non-canonical anchors.
    """
    assert "peer_reviewed_paper" in tool.VALID_SOURCE_TYPES
    assert "mil_spec" in tool.VALID_SOURCE_TYPES
    assert "textbook" in tool.VALID_SOURCE_TYPES
    assert "industry_standard" in tool.VALID_SOURCE_TYPES
    assert "open_source_reference" in tool.VALID_SOURCE_TYPES
    assert "dod_reference" in tool.VALID_SOURCE_TYPES
    # No accidental extras.
    assert len(tool.VALID_SOURCE_TYPES) == 6


# ---------------------------------------------------------------------------
# 3. CATEGORY parser unit tests
# ---------------------------------------------------------------------------
def test_category_parser_detects_flight_essential(tool) -> None:
    # Use a real file that we know carries the tag.
    cat = tool._read_file_category("core_cpp/src/dynamics/atmosphere.cpp")
    assert cat == "flight_essential"


def test_category_parser_detects_flight_optional(tool) -> None:
    cat = tool._read_file_category("core_cpp/src/nav/ekf15.cpp")
    assert cat == "flight_optional"


def test_category_parser_returns_none_for_missing_file(tool) -> None:
    cat = tool._read_file_category("core_cpp/src/imaginary.cpp")
    assert cat is None


# ---------------------------------------------------------------------------
# 4. baseline_missing escape hatch
# ---------------------------------------------------------------------------
def test_baseline_missing_set_loaded(tool) -> None:
    """The `baseline_missing` MOCK_DEBT entries should be discovered
    and form the escape-hatch allowlist.
    """
    debt = tool._load_baseline_missing_set()
    # Must include at least one of the 60 legacy entries we seeded.
    assert "core_cpp/src/nav/imm.cpp" in debt
    assert "core_cpp/src/dynamics/aerodynamics.cpp" in debt
    assert "core_cpp/src/gnc/h_infinity_controller.cpp" in debt
    assert len(debt) >= 50


# ---------------------------------------------------------------------------
# 5. End-to-end audit reads the live files
# ---------------------------------------------------------------------------
def test_audit_returns_summary_dict(tool) -> None:
    """Confirm audit() returns a (issues, summary) pair with the
    documented keys.
    """
    issues, summary = tool.audit()
    assert isinstance(issues, list)
    assert isinstance(summary, dict)
    for key in (
        "registry_entries",
        "anchored_files",
        "flight_files_in_scope",
        "baseline_missing_debt",
        "issue_count",
    ):
        assert key in summary, f"summary missing {key}"


def test_orphan_csv_detector(tool, tmp_path: Path, monkeypatch) -> None:
    """If a CSV exists under core_cpp/tests/baselines/ without a
    registry entry referencing it, the gate must surface it as
    `orphan_csv_fixture`.

    We can't easily synthesise an orphan in the live tree (we'd be
    modifying repo state); instead we exercise the detector directly
    by pointing BASELINES_ROOT and REPO_ROOT both at a temp dir so
    the rglob + relative_to chain stays internally consistent.
    """
    fake_baseline = tmp_path / "imaginary_algo"
    fake_baseline.mkdir()
    (fake_baseline / "fake_scenario.csv").write_text("a,b\n1,2\n")
    monkeypatch.setattr(tool, "BASELINES_ROOT", tmp_path)
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    issues = tool._detect_orphan_fixtures([])  # empty registry — every CSV is orphan
    kinds = {i.kind for i in issues}
    assert "orphan_csv_fixture" in kinds


# ---------------------------------------------------------------------------
# 6. CLI smoke
# ---------------------------------------------------------------------------
def test_cli_check_mode_returns_zero_on_clean_state(tool, capsys) -> None:
    """`python3 tools/check_baseline_anchor.py --check` returns 0
    when the live tree is clean (mirrors how CI invokes it).
    """
    # Simulate argv.
    import sys as _sys
    saved = _sys.argv[:]
    try:
        _sys.argv = ["check_baseline_anchor.py", "--check"]
        rc = tool.main()
    finally:
        _sys.argv = saved
    assert rc == 0
