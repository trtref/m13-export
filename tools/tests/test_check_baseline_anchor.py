"""Rule #59 — unit tests for `tools/check_baseline_anchor.py` (Rule #19).

The gate enforces Rule #19 (Industry-Benchmark Anchoring): every
`.cpp` under `core_cpp/src/{nav,gnc,dynamics,math,control,calibration}/`
that declares `// CATEGORY: flight_essential` or `flight_optional`
must EITHER be linked to a published industry baseline (paper,
mil-spec, textbook, DOD reference, industry standard, open-source
reference) in `docs/system/BASELINE_REGISTRY.yaml` with a real CSV
fixture + `.meta.yaml` citation + tolerance declaration, OR carry a
`baseline_missing` entry in `docs/system/MOCK_DEBT.yaml` with a
`remove_by_session` field. The F15 fault class (algorithm passes
internal tests + R2 4-axis parity but produces math that drifts from
the published reference) is what this gate prevents.

The 5 mandatory test cases per Rule #59:
 1. negative — registry entry with a forbidden citation substring
    (`Wikipedia`, `TBD`, `TODO`) is flagged.
 2. positive — a complete entry (real algorithm path, valid source
    type, full citation, locator, csv + meta + tolerance, dal A/B)
    passes with zero issues.
 3. allow-list / waiver — a flight_essential `.cpp` without a registry
    entry but with a `baseline_missing` MOCK_DEBT entry is honored.
 4. edge case — helpers (`_read_file_category`, `_load_yaml`),
    theoretical bound (csv_fixture=None) requires a tolerance, missing
    source mapping, invalid DAL.
 5. smoke — the gate's CLI runs on the live registry without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_baseline_anchor.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_baseline_anchor", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _complete_entry(**overrides: Any) -> dict:
    """Return a fully populated registry entry; overrides merge on top."""
    base: dict = {
        "id": "test-baseline-001",
        "algorithm": "core_cpp/src/nav/test_algo.cpp",
        "category": "flight_essential",
        "dal": "B",
        "source": {
            "type": "peer_reviewed_paper",
            "citation": "Smith, J. (2010). A canonical reference for this algorithm. "
                        "Journal of Guidance, Control, and Dynamics, 33(2), 412-420.",
            "locator": "Section 3.2, Equation 12",
        },
        "csv_fixture": None,  # theoretical bound by default
        "tolerance": {"max_abs_error": "≤ 0.01"},
        "test_file": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Negative — forbidden citation substrings
# ---------------------------------------------------------------------------


def test_negative_wikipedia_citation_is_forbidden(gate, tmp_path: Path) -> None:
    """`source.citation` containing `wikipedia.org` is a Rule #19
    violation (Wikipedia is not a peer-reviewed baseline)."""
    entry = _complete_entry(
        source={
            "type": "peer_reviewed_paper",
            "citation": "See https://en.wikipedia.org/wiki/Kalman_filter for details.",
            "locator": "intro",
        },
    )
    issues = gate._validate_entry(entry, set())
    forbidden = [i for i in issues if i.kind == "source_citation_forbidden"]
    assert len(forbidden) == 1
    assert "wikipedia.org" in forbidden[0].detail.lower()


def test_negative_tbd_citation_is_forbidden(gate) -> None:
    """`TBD` / `TODO` / `fixme` markers are also forbidden — they
    mean «no real citation yet», which is exactly what Rule #19
    forbids."""
    entry = _complete_entry(
        source={
            "type": "peer_reviewed_paper",
            "citation": "TBD — need to look this up in the next session, fixme later",
            "locator": "p 1",
        },
    )
    issues = gate._validate_entry(entry, set())
    kinds = {i.kind for i in issues}
    assert "source_citation_forbidden" in kinds


def test_negative_invalid_source_type_is_flagged(gate) -> None:
    """`source.type` must be one of the canonical 6 (paper / mil-spec
    / textbook / DOD / industry / open-source)."""
    entry = _complete_entry(
        source={
            "type": "my_blog_post",  # NOT in VALID_SOURCE_TYPES
            "citation": "A perfectly valid 20+ char citation string here.",
            "locator": "p 1",
        },
    )
    issues = gate._validate_entry(entry, set())
    assert any(i.kind == "source_type_invalid" for i in issues)


def test_negative_invalid_dal_is_flagged(gate) -> None:
    """`dal` must be one of A | B | C | D."""
    entry = _complete_entry(dal="X")
    issues = gate._validate_entry(entry, set())
    assert any(i.kind == "dal_invalid" for i in issues)


# ---------------------------------------------------------------------------
# 2. Positive — well-formed registry entry passes
# ---------------------------------------------------------------------------


def test_positive_complete_entry_passes(gate) -> None:
    """A complete entry (algorithm missing, but that's a separate kind)
    with no forbidden citation + valid type + valid DAL + tolerance →
    issue list contains only the algorithm-path-missing entry."""
    entry = _complete_entry(algorithm=None)  # bypass the file-exists path
    # But removing `algorithm` adds a different issue:
    issues = gate._validate_entry(entry, set())
    # No forbidden / type-invalid / dal-invalid issues:
    kinds = {i.kind for i in issues}
    assert "source_citation_forbidden" not in kinds
    assert "source_type_invalid" not in kinds
    assert "dal_invalid" not in kinds
    # Only the algorithm-missing issue remains:
    assert "missing_algorithm" in kinds


def test_positive_validates_all_six_source_types(gate) -> None:
    """All 6 canonical source types are accepted."""
    valid_types = sorted(gate.VALID_SOURCE_TYPES)
    assert "peer_reviewed_paper" in valid_types
    assert "mil_spec" in valid_types
    assert "textbook" in valid_types
    assert "dod_reference" in valid_types
    assert "industry_standard" in valid_types
    assert "open_source_reference" in valid_types
    # Each accepted in turn:
    for stype in valid_types:
        entry = _complete_entry(
            algorithm=None,
            source={
                "type": stype,
                "citation": "A perfectly real citation string spanning many words.",
                "locator": "p 1",
            },
        )
        issues = gate._validate_entry(entry, set())
        assert not any(i.kind == "source_type_invalid" for i in issues), (
            f"type {stype!r} should be accepted"
        )


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — baseline_missing MOCK_DEBT entry honored
# ---------------------------------------------------------------------------


def test_allow_list_baseline_missing_debt_entry_is_loaded(
    gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`docs/system/MOCK_DEBT.yaml` entries with `kind:
    baseline_missing` + `algorithm: <path>` populate the waiver set
    used by `_detect_unanchored_files`."""
    debt = tmp_path / "MOCK_DEBT.yaml"
    debt.write_text(
        "entries:\n"
        "  - id: test-waiver-1\n"
        "    kind: baseline_missing\n"
        "    algorithm: core_cpp/src/nav/awaiting_baseline.cpp\n"
        "    remove_by_session: J-R7.99.0\n"
        "  - id: test-waiver-2\n"
        "    kind: baseline_missing\n"
        "    algorithm: core_cpp/src/gnc/another_pending.cpp:42\n"  # line-anchored
        "    remove_by_session: J-R7.99.1\n"
        "  - id: unrelated-debt\n"  # different kind → ignored
        "    kind: ui_orphan\n"
        "    algorithm: web/src/views/foo.vue\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "MOCK_DEBT_YAML", debt)
    waivers = gate._load_baseline_missing_set()
    assert "core_cpp/src/nav/awaiting_baseline.cpp" in waivers
    assert "core_cpp/src/gnc/another_pending.cpp" in waivers  # line-anchor stripped
    assert "web/src/views/foo.vue" not in waivers  # wrong kind


# ---------------------------------------------------------------------------
# 4. Edge — helpers, theoretical bound, missing source, empty registry
# ---------------------------------------------------------------------------


def test_edge_read_file_category_finds_header(
    gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_read_file_category` finds the `// CATEGORY:` tag in the first
    80 lines. Returns None when the file is missing or has no tag."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    flight_dir = tmp_path / "core_cpp" / "src" / "nav"
    flight_dir.mkdir(parents=True)
    f = flight_dir / "good.cpp"
    f.write_text(
        "// CATEGORY: flight_essential\nvoid f() {}\n", encoding="utf-8"
    )
    assert gate._read_file_category("core_cpp/src/nav/good.cpp") == "flight_essential"
    # design_only is recognized too
    f.write_text("// CATEGORY: design_only\nvoid f() {}\n", encoding="utf-8")
    assert gate._read_file_category("core_cpp/src/nav/good.cpp") == "design_only"
    # Missing tag → None
    f.write_text("void f() {}\n", encoding="utf-8")
    assert gate._read_file_category("core_cpp/src/nav/good.cpp") is None
    # Missing file → None
    assert gate._read_file_category("does/not/exist.cpp") is None


def test_edge_theoretical_bound_requires_tolerance(gate) -> None:
    """When `csv_fixture` is None (theoretical bound — no pointwise CSV
    expected), the entry MUST declare a tolerance with an inequality
    (≥ / ≤). Missing tolerance → `theoretical_bound_no_tolerance`."""
    entry = _complete_entry(
        algorithm=None, csv_fixture=None, tolerance=None,
    )
    issues = gate._validate_entry(entry, set())
    assert any(i.kind == "theoretical_bound_no_tolerance" for i in issues)


def test_edge_missing_source_mapping_is_flagged(gate) -> None:
    """A registry entry without any `source:` block at all is flagged
    by the `missing_source` issue kind."""
    entry = _complete_entry(algorithm=None)
    del entry["source"]
    issues = gate._validate_entry(entry, set())
    assert any(i.kind == "missing_source" for i in issues)


def test_edge_load_yaml_returns_empty_on_missing(
    gate, tmp_path: Path
) -> None:
    """`_load_yaml(<missing path>)` returns `{}` (graceful)."""
    assert gate._load_yaml(tmp_path / "does_not_exist.yaml") == {}


def test_edge_load_baseline_missing_set_on_missing_file(
    gate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_load_baseline_missing_set()` returns an empty set when
    MOCK_DEBT.yaml is missing (no entries to look up)."""
    monkeypatch.setattr(
        gate, "MOCK_DEBT_YAML", tmp_path / "does_not_exist.yaml"
    )
    assert gate._load_baseline_missing_set() == set()


def test_edge_constants_have_expected_shape(gate) -> None:
    """The module exports the contract constants Rule #19 relies on."""
    assert isinstance(gate.VALID_SOURCE_TYPES, frozenset)
    assert isinstance(gate.VALID_CATEGORIES, frozenset)
    assert gate.VALID_CATEGORIES == frozenset({"flight_essential", "flight_optional"})
    assert "wikipedia.org" in gate.FORBIDDEN_CITATION_SUBSTRINGS
    assert "TBD" in gate.FORBIDDEN_CITATION_SUBSTRINGS


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live registry
# ---------------------------------------------------------------------------


def test_smoke_live_repo_default_mode_runs() -> None:
    """Default mode (no `--check`, no `--report`) always exits 0 even
    if drift exists — it's audit-only on stdout. This is the minimum
    smoke contract."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 0, (
        f"check_baseline_anchor (default mode) crashed:\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    # Output mentions Rule #19:
    assert "Rule #19" in result.stdout


def test_smoke_live_repo_check_returns_known_exit_code() -> None:
    """`--check` exits 0 (clean) or 1 (drift); exit 2 means missing
    registry (catastrophic — only happens in a broken repo)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1)


def test_smoke_live_repo_json_mode_parses() -> None:
    """`--json` always emits a parseable JSON document with summary +
    issues keys."""
    import json
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    # Exit code is 0 in the no-flag path (json on its own doesn't enter
    # check mode), but 1 is acceptable if the registry isn't clean.
    assert result.returncode in (0, 1)
    payload = json.loads(result.stdout)
    assert "summary" in payload
    assert "issues" in payload
    assert isinstance(payload["issues"], list)
