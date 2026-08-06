"""Unit tests for `tools/check_gate_test_coverage.py` (Rule #59 enforcement).

This test file is itself the meta-proof of Rule #59: the gate that
enforces «every CI gate has tests» HAS its own tests. If this file
disappears, `check_gate_test_coverage.py` would report itself as
an orphan in a future run.

The suite proves structural counting, semantic role separation,
non-trivial oracles, fail-closed role overrides, debt non-amnesty, and
execution wiring in addition to the five Rule #59 evidence roles.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_gate_test_coverage.py"

# Add tools/ to sys.path so we can import the module directly
sys.path.insert(0, str(REPO_ROOT / "tools"))
import check_gate_test_coverage as gate  # noqa: E402


def _semantic_suite_source(module_name: str) -> str:
    return textwrap.dedent(f"""
        from {module_name} import check

        def test_negative_violation_is_rejected():
            result = check("bad")
            assert result is False

        def test_positive_legitimate_input_passes():
            result = check("ok")
            assert result is True

        def test_edge_empty_input_is_handled():
            result = check(None)
            assert result is False

        def test_smoke_live_repository_executes():
            result = check("ok")
            assert result is True

        def test_negative_second_bad_value_is_rejected():
            result = check("still-bad")
            assert result is False
    """)


# ---------------------------------------------------------------------------
# Case 1 — NEGATIVE: orphan gate (gate exists, no test file) is detected.
# ---------------------------------------------------------------------------


def test_negative_orphan_gate_detected(tmp_path, monkeypatch):
    """Gate without matching test file should appear in `orphan` status."""
    # Create a fake repo layout with one gate and no test file.
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)
    (tools_dir / "check_orphan_demo.py").write_text("# fake gate\n")

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    orphans = [r for r in result["rows"] if r["status"] == "orphan"]
    assert len(orphans) == 1
    assert orphans[0]["gate"] == "check_orphan_demo.py"
    assert result["counts"]["orphan"] == 1


# ---------------------------------------------------------------------------
# Case 2 — POSITIVE: gate with ≥ 5 test functions is recognized as ok.
# ---------------------------------------------------------------------------


def test_negative_five_pass_functions_are_quality_gap(tmp_path, monkeypatch):
    """Five names with `pass` do not satisfy the semantic contract."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_good_demo.py").write_text("# fake gate\n")
    (tests_dir / "test_check_good_demo.py").write_text(textwrap.dedent("""
        def test_one(): pass
        def test_two(): pass
        def test_three(): pass
        def test_four(): pass
        def test_five(): pass
    """))

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    gaps = [r for r in result["rows"] if r["status"] == "quality_gap"]
    assert len(gaps) == 1
    assert gaps[0]["gate"] == "check_good_demo.py"
    assert gaps[0]["substantive_test_count"] == 0
    assert result["counts"]["orphan"] == 0
    assert result["counts"]["quality_gap"] == 1


def test_positive_gate_with_five_semantic_tests_passes(tmp_path, monkeypatch):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    pg_tests = tmp_path / "py_glue" / "tests"
    pg_tests.mkdir(parents=True)
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_good_demo.py").write_text("def check(value): return bool(value)\n")
    (tests_dir / "test_check_good_demo.py").write_text(
        _semantic_suite_source("check_good_demo")
    )

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "PY_GLUE_TESTS_DIR", pg_tests)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "ROLE_OVERRIDES_PATH", docs_system / "GATE_TEST_ROLE_OVERRIDES.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    assert result["counts"]["ok"] == 1
    assert result["counts"]["quality_gap"] == 0
    row = result["rows"][0]
    assert set(row["role_evidence"]) == {"negative", "positive", "edge", "smoke"}


# ---------------------------------------------------------------------------
# Case 2b — POSITIVE: a gate whose ONLY test lives in py_glue/tests/ is `ok`.
# Regression guard for J-R7.RULE59.BACKFILL.UNTRACKED (2026-06-29): the gate
# used to scan tools/tests/ only, falsely orphaning 6 genuinely-tested gates
# (check_portability=20, check_ts_python_schema_parity=26, ...).
# ---------------------------------------------------------------------------


def test_positive_py_glue_tests_location_recognized(tmp_path, monkeypatch):
    """A gate tested under py_glue/tests/ (not tools/tests/) is `ok`."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    pg_tests = tmp_path / "py_glue" / "tests"
    pg_tests.mkdir(parents=True)
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_pg_demo.py").write_text("# fake server-scope gate\n")
    # NO test in tools/tests/ — only in py_glue/tests/.
    (pg_tests / "test_check_pg_demo.py").write_text(
        _semantic_suite_source("check_pg_demo")
    )

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "PY_GLUE_TESTS_DIR", pg_tests)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "ROLE_OVERRIDES_PATH", docs_system / "GATE_TEST_ROLE_OVERRIDES.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    ok = [r for r in result["rows"] if r["status"] == "ok"]
    assert len(ok) == 1
    assert ok[0]["gate"] == "check_pg_demo.py"
    assert ok[0]["test_count"] == 5
    assert result["counts"]["orphan"] == 0


def test_negative_constant_true_assertions_are_quality_gap(tmp_path, monkeypatch):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    pg_tests = tmp_path / "py_glue" / "tests"
    pg_tests.mkdir(parents=True)
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)
    (tools_dir / "check_constant_demo.py").write_text("def check(): return False\n")
    (tests_dir / "test_check_constant_demo.py").write_text(textwrap.dedent("""
        def test_negative_fake(): assert True
        def test_positive_fake(): assert 1 == 1
        def test_edge_fake(): assert "x" == "x"
        def test_smoke_live_repo_fake(): assert True
        def test_negative_more_fake(): assert True
    """))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "PY_GLUE_TESTS_DIR", pg_tests)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "ROLE_OVERRIDES_PATH", docs_system / "GATE_TEST_ROLE_OVERRIDES.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")
    result = gate.audit()
    assert result["counts"]["quality_gap"] == 1
    assert result["rows"][0]["substantive_test_count"] == 0


def test_edge_nested_test_functions_do_not_count(tmp_path):
    test_file = tmp_path / "test_nested.py"
    test_file.write_text(textwrap.dedent("""
        def helper():
            def test_hidden_one(): pass
            def test_hidden_two(): pass
            return 1
        def test_visible(): assert helper() == 1
    """))
    assert gate.count_test_functions(test_file) == 1


def test_negative_five_substantive_negative_tests_do_not_cover_other_roles(
    tmp_path,
    monkeypatch,
):
    test_file = tmp_path / "test_negative_only.py"
    test_file.write_text(textwrap.dedent("""
        from json import loads
        def test_negative_one(): assert loads("false") is False
        def test_negative_two(): assert loads("false") is False
        def test_negative_three(): assert loads("false") is False
        def test_negative_four(): assert loads("false") is False
        def test_negative_five(): assert loads("false") is False
    """))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    evidence, errors = gate.parse_test_evidence(test_file)
    roles, role_errors = gate._assign_distinct_roles(
        evidence,
        ("negative", "positive", "edge", "smoke"),
        {},
    )
    assert errors == []
    assert set(roles) <= {"negative"}
    assert any("positive" in issue for issue in role_errors)
    assert any("edge" in issue for issue in role_errors)
    assert any("smoke" in issue for issue in role_errors)


def test_negative_role_override_cannot_rescue_superficial_test(
    tmp_path,
    monkeypatch,
):
    test_file = tmp_path / "test_override.py"
    test_file.write_text(textwrap.dedent("""
        from json import loads
        def test_negative_fake(): pass
        def test_positive_real(): assert loads("true") is True
        def test_edge_real(): assert loads("null") is None
        def test_smoke_live_repo_real(): assert loads("1") == 1
        def test_negative_real(): assert loads("false") is False
    """))
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    evidence, errors = gate.parse_test_evidence(test_file)
    fake_node = evidence[0].node_id
    roles, role_errors = gate._assign_distinct_roles(
        evidence,
        ("negative", "positive", "edge", "smoke"),
        {"negative": fake_node},
    )
    assert errors == []
    assert roles["negative"].endswith("::test_negative_real")
    assert roles["negative"] != fake_node
    assert any("superficial node" in issue for issue in role_errors)


# ---------------------------------------------------------------------------
# Case 3 — ALLOW-LIST: exemption in GATE_TEST_EXEMPTIONS.yaml is honored.
# ---------------------------------------------------------------------------


def test_allow_list_exemption_honored(tmp_path, monkeypatch):
    """Gate listed in GATE_TEST_EXEMPTIONS.yaml is `exempt`, not orphan."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_thin_wrapper.py").write_text("# trivial wrapper\n")
    (docs_system / "GATE_TEST_EXEMPTIONS.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        exemptions:
          - gate: check_thin_wrapper.py
            rationale: 1-line wrapper around external tool
    """))

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    assert result["counts"]["exempt"] == 1
    assert result["counts"]["orphan"] == 0
    exempt = [r for r in result["rows"] if r["status"] == "exempt"]
    assert exempt[0]["gate"] == "check_thin_wrapper.py"


# ---------------------------------------------------------------------------
# Case 4 — EDGE: empty / malformed inputs handled gracefully (no crash,
# fail-loud per Rule #13).
# ---------------------------------------------------------------------------


def test_edge_test_file_with_4_functions_is_orphan(tmp_path, monkeypatch):
    """4 test functions is one short of MIN_TEST_FUNCTIONS — still orphan."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_4tests.py").write_text("# fake gate\n")
    (tests_dir / "test_check_4tests.py").write_text(textwrap.dedent("""
        def test_one(): pass
        def test_two(): pass
        def test_three(): pass
        def test_four(): pass
    """))

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    orphans = [r for r in result["rows"] if r["status"] == "orphan"]
    assert len(orphans) == 1
    assert orphans[0]["test_count"] == 4
    assert orphans[0]["required"] == 5


def test_edge_malformed_test_file_counted_as_zero(tmp_path, monkeypatch):
    """A test file with a SyntaxError counts as 0 functions — no crash."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    (tools_dir / "check_broken.py").write_text("# fake gate\n")
    (tests_dir / "test_check_broken.py").write_text(
        "def test_one(:\n    syntax error here  # nope\n"
    )

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    # No exception should propagate; the broken file counts as 0.
    result = gate.audit()
    assert result["counts"]["orphan"] == 1


def test_edge_no_check_gates_yields_zero_counts(tmp_path, monkeypatch):
    """Empty tools/ directory: all counts zero, no crash."""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir()
    docs_system = tmp_path / "docs" / "system"
    docs_system.mkdir(parents=True)

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "EXEMPTIONS_PATH", docs_system / "GATE_TEST_EXEMPTIONS.yaml")
    monkeypatch.setattr(gate, "MOCK_DEBT_PATH", docs_system / "MOCK_DEBT.yaml")

    result = gate.audit()
    assert result["counts"]["total_gates"] == 0
    assert result["counts"]["orphan"] == 0


# ---------------------------------------------------------------------------
# Case 5 — SMOKE: gate runs against the live repo without crashing.
# This is the integration check Rule #59 requires.
# ---------------------------------------------------------------------------


def test_smoke_live_repo_audit_completes():
    """Running the gate on the actual JIHAD repo must not crash and must
    return a result dict with all expected keys.
    """
    result = gate.audit()
    assert "counts" in result
    assert "rows" in result
    assert isinstance(result["counts"]["total_gates"], int)
    assert GATE_SCRIPT in gate.list_check_gates()
    assert result["counts"]["total_gates"] >= 1
    # Every row must have status + gate + test_count
    for row in result["rows"]:
        assert "status" in row
        assert "gate" in row
        assert "test_count" in row
        assert row["status"] in (
            "ok", "tracked_legacy", "exempt", "orphan", "quality_gap"
        )


def test_negative_open_legacy_debt_is_still_blocking(monkeypatch):
    fake_result = {
        "counts": {
            "total_gates": 1,
            "ok": 0,
            "tracked_legacy": 1,
            "exempt": 0,
            "orphan": 0,
            "quality_gap": 0,
            "configuration_errors": 0,
        },
        "configuration_errors": [],
        "rows": [{
            "gate": "check_old.py",
            "status": "tracked_legacy",
            "test_count": 0,
            "required": 5,
        }],
    }
    monkeypatch.setattr(gate, "audit", lambda: fake_result)
    assert gate.main(["--check"]) == 1


def test_positive_run_tests_executes_each_evidence_root(
    tmp_path,
    monkeypatch,
):
    tools_dir = tmp_path / "tools"
    tests_dir = tools_dir / "tests"
    py_tests_dir = tmp_path / "py_glue" / "tests"
    tests_dir.mkdir(parents=True)
    py_tests_dir.mkdir(parents=True)
    (tools_dir / "check_alpha.py").write_text("def check(): return True\n")
    (tools_dir / "check_beta.py").write_text("def check(): return True\n")
    alpha = tests_dir / "test_check_alpha.py"
    beta = py_tests_dir / "test_check_beta.py"
    alpha.write_text("def test_smoke_live_repo(): assert bool(1)\n")
    beta.write_text("def test_smoke_live_repo(): assert bool(1)\n")

    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gate, "TOOLS_DIR", tools_dir)
    monkeypatch.setattr(gate, "TESTS_DIR", tests_dir)
    monkeypatch.setattr(gate, "PY_GLUE_TESTS_DIR", py_tests_dir)
    monkeypatch.setattr(gate.subprocess, "run", fake_run)

    assert gate.run_all_gate_test_files() == 0
    assert len(calls) == 2
    assert str(alpha) in calls[0][0]
    assert str(beta) in calls[1][0]
    assert all(call[1]["cwd"] == tmp_path for call in calls)


def test_smoke_cli_report_mode_returns_zero():
    """CLI --report mode always returns 0 (advisory)."""
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--report"],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, f"--report should always exit 0; got {proc.returncode}\nstderr:\n{proc.stderr}"


def test_smoke_cli_json_mode_emits_valid_json():
    """CLI --json mode emits parseable JSON to stdout."""
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--json"],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert "counts" in payload
    assert "rows" in payload


def test_smoke_cli_orphans_mode_emits_one_per_line():
    """CLI --orphans mode emits exactly one gate per line, no JSON."""
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--orphans"],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0
    # Each non-empty line is a gate name ending in .py
    for line in proc.stdout.splitlines():
        if line.strip():
            assert line.endswith(".py")
