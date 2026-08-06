"""Unit tests for `tools/check_input_influence.py` (Rule #99).

Covers the Rule #59 case classes for a new CI gate:

  1. Schema completeness — missing required field => issue
  2. Baseline != perturbed — same value twice => issue
  3. Threshold > 0 — zero threshold => issue
  4. Test path existence — wired entry with missing test => issue
  5. Test references the field — wired test that doesn't reference field => issue
  6. Pending entries — soft (reported, not blocking)
  7. Allow-list — exempt entry with short rationale => issue
  8. CLI — --report exits 0, --check exits non-zero on issues
  9. Live-repo smoke — gate runs on the real registry without crashing

Coverage ratchet (J-RULE99.GNC-KNOB-COVERAGE):

 10. new_uncovered blocks — scope knob with no registry/allow/baseline entry
     => blocking issue
 11. baseline freezes — scope knob IN coverage_baseline => not blocking
 12. registry/allow-list covers — scope knob whose token is registered or
     allow-listed => covered (not uncovered)
 13. stale_baseline is soft — baseline entry now covered/out-of-scope =>
     soft shrink hint, not blocking
 14. scope import failure degrades gracefully — coverage skipped (soft note),
     13-entry validation still runs, no false block
 15. CLI --coverage exits 0 + prints the ratchet block

Rule #111 compound-partition extension:

 16. partition schema is complete
 17. semantic contract belongs to the closed taxonomy
 18. target + isolation assertion tokens are both required
 19. missing assertion tokens fail a wired entry
 20. a real local-influence + non-leakage test passes
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Make the tools/ directory importable
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_input_influence as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_input_influence.py"


# ---------------------------------------------------------------------------
# Helpers — build registry entries inline so the unit tests are hermetic
# ---------------------------------------------------------------------------

_BASE_WIRED_ENTRY = {
    "id": "test-field-1",
    "field": "guidance_params.pn_gain",
    "audience": "operator",
    "baseline_scenario": "test_ref",
    "baseline_value": 3.0,
    "perturbed_value": 5.0,
    "observable_kpi": "miss_distance_m",
    "expected_delta_threshold": 0.05,
    "test_path": "py_glue/tests/test_input_influence_pn_gain.py",
    "status": "wired",
}

_BASE_VERIFIED_ENTRY = {
    **_BASE_WIRED_ENTRY,
    "status": "verified",
    "test_runner": "pytest",
    "test_selector": (
        "py_glue/tests/test_input_influence_pn_gain.py::"
        "test_pn_gain_changes_miss_distance"
    ),
}

_BASE_PARTITION_ENTRY = {
    **_BASE_WIRED_ENTRY,
    "id": "signed-alpha-negative-cm",
    "field": "aerodynamics.CM",
    "audience": "catalog_physics",
    "granularity": "partition",
    "semantic_contract": "direct_signed",
    "partition_selector": "alpha_deg < 0",
    "target_query": "alpha_deg = -20",
    "isolation_query": "alpha_deg = +20",
    "test_assertion_tokens": [
        "EXPECT_NE(a_negative.CM, b_negative.CM)",
        "EXPECT_DOUBLE_EQ(a_positive.CM, b_positive.CM)",
    ],
    "test_path": "core_cpp/tests/test_aerodynamics.cpp",
}


def _registry(entries):
    return {"schema_version": 3, "entries": entries}


def _allow_list(entries):
    return {"schema_version": 1, "entries": entries}


@pytest.fixture
def fake_registries(tmp_path, monkeypatch):
    """Yield helpers that swap the gate's registry paths to tmp_path."""

    def _install(registry_obj, allow_list_obj):
        import yaml

        reg = tmp_path / "INPUT_INFLUENCE_REGISTRY.yaml"
        allow = tmp_path / "INPUT_INFLUENCE_ALLOW_LIST.yaml"
        reg.write_text(yaml.safe_dump(registry_obj), encoding="utf-8")
        allow.write_text(
            yaml.safe_dump(allow_list_obj or {"entries": []}), encoding="utf-8"
        )
        monkeypatch.setattr(gate, "REGISTRY_PATH", reg)
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", allow)
        return reg, allow

    return _install


# ---------------------------------------------------------------------------
# 1-2. Schema + baseline != perturbed
# ---------------------------------------------------------------------------


def test_missing_required_field_raises_issue(fake_registries):
    bad_entry = {k: v for k, v in _BASE_WIRED_ENTRY.items() if k != "field"}
    fake_registries(_registry([bad_entry]), _allow_list([]))
    summary = gate.run_checks()
    assert any("missing required fields" in i for i in summary["issues"])


@pytest.mark.parametrize("version", [None, 1, 2, 999])
def test_registry_rejects_missing_or_unsupported_schema_version(
    fake_registries, version
):
    registry = _registry([dict(_BASE_WIRED_ENTRY)])
    if version is None:
        registry.pop("schema_version")
    else:
        registry["schema_version"] = version
    fake_registries(registry, _allow_list([]))
    summary = gate.run_checks()
    assert any("unsupported or missing schema_version" in i for i in summary["issues"])


def test_registry_accepts_schema_version_three(fake_registries):
    fake_registries(_registry([dict(_BASE_WIRED_ENTRY)]), _allow_list([]))
    summary = gate.run_checks()
    assert not any("schema_version" in i for i in summary["issues"])


def test_verified_entry_requires_executable_selector(fake_registries):
    bad = dict(_BASE_WIRED_ENTRY, status="verified")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("verified entry missing required fields" in i for i in summary["issues"])


def test_verified_selector_must_match_test_path(fake_registries):
    bad = dict(_BASE_VERIFIED_ENTRY, test_selector="tools/tests/test_other.py::test_x")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("safe pytest node id" in i for i in summary["issues"])


def test_execute_verified_tests_records_success(fake_registries, monkeypatch):
    fake_registries(_registry([dict(_BASE_VERIFIED_ENTRY)]), _allow_list([]))
    summary = gate.run_checks()
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="1 passed", stderr="")
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs: completed)
    gate.execute_verified_tests(summary)
    assert summary["verified_tests_executed"] is True
    assert summary["verified_test_returncode"] == 0
    assert summary["issues"] == []


def test_execute_verified_tests_blocks_failure(fake_registries, monkeypatch):
    fake_registries(_registry([dict(_BASE_VERIFIED_ENTRY)]), _allow_list([]))
    summary = gate.run_checks()
    completed = subprocess.CompletedProcess(args=[], returncode=1, stdout="failed", stderr="")
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs: completed)
    gate.execute_verified_tests(summary)
    assert any("verified differential test suite failed" in issue for issue in summary["issues"])


def test_baseline_equals_perturbed_raises_issue(fake_registries):
    bad = dict(_BASE_WIRED_ENTRY, perturbed_value=3.0)  # same as baseline
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("baseline_value == perturbed_value" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 3. Threshold > 0
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_thresh", [0, 0.0, -0.1])
def test_zero_or_negative_threshold_raises_issue(fake_registries, bad_thresh):
    bad = dict(_BASE_WIRED_ENTRY, expected_delta_threshold=bad_thresh)
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any(
        "expected_delta_threshold must be > 0" in i for i in summary["issues"]
    )


# ---------------------------------------------------------------------------
# 4. Test path existence
# ---------------------------------------------------------------------------


def test_wired_with_missing_test_path_raises_issue(fake_registries):
    bad = dict(
        _BASE_WIRED_ENTRY,
        test_path="py_glue/tests/_definitely_does_not_exist.py",
    )
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("test_path does not exist" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 5. Test references the field
# ---------------------------------------------------------------------------


def test_wired_test_must_reference_field_token(fake_registries, tmp_path):
    # Create a test file that exists but DOES NOT mention 'pn_gain'
    test_file = tmp_path / "stub_test.py"
    test_file.write_text(
        "# unrelated content with no relevant token\n", encoding="utf-8"
    )
    rel = test_file.relative_to(ROOT) if test_file.is_relative_to(ROOT) else None
    # If outside ROOT, monkeypatch ROOT for this test
    if rel is None:
        # Place test under ROOT explicitly
        target = ROOT / "tools" / "tests" / "_tmp_irrelevant_test.py"
        target.write_text(
            "# unrelated content\n", encoding="utf-8"
        )
        try:
            bad = dict(
                _BASE_WIRED_ENTRY,
                test_path="tools/tests/_tmp_irrelevant_test.py",
            )
            fake_registries(_registry([bad]), _allow_list([]))
            summary = gate.run_checks()
            assert any(
                "does not reference field token" in i for i in summary["issues"]
            )
        finally:
            target.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 6. Pending entries are soft (no blocking issue)
# ---------------------------------------------------------------------------


def test_pending_entry_with_missing_test_is_soft(fake_registries):
    pending = dict(_BASE_WIRED_ENTRY, status="pending", test_path="x")
    fake_registries(_registry([pending]), _allow_list([]))
    summary = gate.run_checks()
    # Pending entries have NO blocking issues
    assert summary["issues"] == []


# ---------------------------------------------------------------------------
# 6b. Rule #111 compound-input partition contracts
# ---------------------------------------------------------------------------


def test_partition_entry_requires_partition_schema(fake_registries):
    bad = dict(_BASE_WIRED_ENTRY, granularity="partition")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("partition entry missing required fields" in i for i in summary["issues"])


def test_partition_entry_rejects_unknown_semantic_contract(fake_registries):
    bad = dict(_BASE_PARTITION_ENTRY, semantic_contract="magic_abs_restore")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("invalid semantic_contract" in i for i in summary["issues"])


def test_partition_entry_requires_target_and_isolation_tokens(fake_registries):
    bad = dict(_BASE_PARTITION_ENTRY, test_assertion_tokens=["only_target"])
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("at least two non-empty" in i for i in summary["issues"])


def test_partition_entry_rejects_identical_target_and_isolation(fake_registries):
    bad = dict(
        _BASE_PARTITION_ENTRY,
        isolation_query=_BASE_PARTITION_ENTRY["target_query"],
    )
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("disjoint queries" in i for i in summary["issues"])


def test_partition_entry_rejects_duplicate_assertion_tokens(fake_registries):
    bad = dict(
        _BASE_PARTITION_ENTRY,
        test_assertion_tokens=["same_assertion", "same_assertion"],
    )
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("must be distinct" in i for i in summary["issues"])


@pytest.mark.parametrize("contract", ["magnitude_even", "magnitude_odd"])
def test_partition_quotient_contract_requires_equivalence_proof(
    fake_registries, contract
):
    bad = dict(_BASE_PARTITION_ENTRY, semantic_contract=contract)
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("equivalence_assertion_tokens" in i for i in summary["issues"])


def test_partition_quotient_contract_with_equivalence_proof_passes(
    fake_registries,
):
    good = dict(
        _BASE_PARTITION_ENTRY,
        semantic_contract="magnitude_odd",
        equivalence_assertion_tokens=[
            "EXPECT_DOUBLE_EQ(negative.CM, static_cast<double>(-19.69147F))"
        ],
    )
    fake_registries(_registry([good]), _allow_list([]))
    summary = gate.run_checks()
    assert summary["issues"] == []


def test_partition_entry_missing_assertion_token_blocks(fake_registries):
    bad = dict(
        _BASE_PARTITION_ENTRY,
        test_assertion_tokens=[
            "EXPECT_NE(a_negative.CM, b_negative.CM)",
            "definitely_missing_isolation_assertion",
        ],
    )
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("missing required assertion token" in i for i in summary["issues"])


def test_partition_entry_with_local_influence_and_isolation_passes(fake_registries):
    fake_registries(_registry([dict(_BASE_PARTITION_ENTRY)]), _allow_list([]))
    summary = gate.run_checks()
    assert summary["issues"] == []


# ---------------------------------------------------------------------------
# 7. Allow-list validation
# ---------------------------------------------------------------------------


def test_allow_list_short_rationale_raises_issue(fake_registries):
    bad_allow = {
        "id": "test-exempt",
        "field": "rocket_properties.display_name",
        "audience": "display_only",
        "rationale": "too short",  # < 30 chars
    }
    fake_registries(_registry([]), _allow_list([bad_allow]))
    summary = gate.run_checks()
    assert any("rationale too short" in i for i in summary["issues"])


def test_allow_list_temporary_without_remove_session_raises(fake_registries):
    bad_allow = {
        "id": "test-exempt",
        "field": "x",
        "audience": "display_only",
        "rationale": "a" * 50,
        "permanent": False,
        # missing remove_by_session
    }
    fake_registries(_registry([]), _allow_list([bad_allow]))
    summary = gate.run_checks()
    assert any("remove_by_session" in i for i in summary["issues"])


def test_allow_list_invalid_audience_raises(fake_registries):
    bad_allow = {
        "id": "test-exempt",
        "field": "x",
        "audience": "totally_made_up",
        "rationale": "a" * 50,
    }
    fake_registries(_registry([]), _allow_list([bad_allow]))
    summary = gate.run_checks()
    assert any("invalid audience" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 8. CLI exit codes
# ---------------------------------------------------------------------------


def test_cli_report_mode_always_exits_zero():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0


def test_cli_json_mode_emits_valid_json():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0
    parsed = json.loads(r.stdout)
    assert parsed["rule"].startswith("Rule #99")
    assert "registry_entry_count" in parsed
    assert "wired" in parsed
    assert "pending" in parsed


# ---------------------------------------------------------------------------
# 9. Live-repo smoke test — gate runs on the real registry without crash
# ---------------------------------------------------------------------------


def test_live_repo_gate_runs_clean_or_with_known_pendings():
    """Smoke: the live registry's gate runs clean and the wired count only
    ever grows.

    The founding wave (J-INFLUENCE 2026-06-12) shipped 4 wired entries; the
    J-RULE99.GNC-KNOB-COVERAGE founding added pn-gain (5); wave .2 wired 63
    more controller/guidance/nav/allocator knobs. Rather than pin a brittle
    exact count (which drifts every closure wave — the exact drift this audit
    is fixing), assert a monotonic lower bound + a clean gate. The
    AUTHORITATIVE count is whatever `--check` prints (Rule #38).
    """
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    parsed = json.loads(r.stdout)
    assert parsed["rule"].startswith("Rule #99")
    # Monotonic floor: the founding 5 wired entries can never be un-wired.
    assert parsed["wired"] >= 5, f"wired regressed below founding floor: {parsed['wired']}"
    # No blocking (hard) issues on the live registry — every wired entry's
    # test file exists + references its field token.
    assert parsed.get("issues", []) == [], parsed.get("issues", [])
    # Coverage ratchet: no NEW uncovered knob outside the frozen baseline.
    cov = parsed.get("coverage", {})
    assert cov.get("new_uncovered", []) == [], cov.get("new_uncovered", [])


# ---------------------------------------------------------------------------
# 10-14. Coverage ratchet — hermetic (monkeypatch the scope loader so we test
#        the ratchet arithmetic without the heavy Pydantic import).
# ---------------------------------------------------------------------------


def _registry_with_coverage(entries, scope_classes, baseline):
    """A registry dict carrying coverage_scope + coverage_baseline."""
    return {
        "schema_version": 3,
        "entries": entries,
        "coverage_scope": {
            "modules": ["m13_py.server.schemas"],
            "classes": list(scope_classes),
        },
        "coverage_baseline": list(baseline),
    }


def _patch_scope(monkeypatch, fields):
    """Force _load_scope_operator_fields to return a controlled field set."""
    monkeypatch.setattr(
        gate, "_load_scope_operator_fields", lambda scope: (list(fields), None)
    )


def test_coverage_new_uncovered_blocks(fake_registries, monkeypatch):
    # A scope knob that is neither registered, allow-listed, nor baselined.
    _patch_scope(monkeypatch, ["ControlParams.brand_new_knob"])
    fake_registries(
        _registry_with_coverage([], ["ControlParams"], baseline=[]),
        _allow_list([]),
    )
    summary = gate.run_checks()
    assert summary["coverage"]["enabled"]
    assert "ControlParams.brand_new_knob" in summary["coverage"]["new_uncovered"]
    assert any(
        "ControlParams.brand_new_knob" in i and "[coverage]" in i
        for i in summary["issues"]
    )


def test_coverage_baseline_freezes_known_debt(fake_registries, monkeypatch):
    _patch_scope(monkeypatch, ["ControlParams.legacy_knob"])
    fake_registries(
        _registry_with_coverage(
            [], ["ControlParams"], baseline=["ControlParams.legacy_knob"]
        ),
        _allow_list([]),
    )
    summary = gate.run_checks()
    # In baseline ⇒ not a NEW uncovered ⇒ no blocking coverage issue.
    assert summary["coverage"]["new_uncovered"] == []
    assert not any("[coverage]" in i for i in summary["issues"])


def test_coverage_registry_entry_covers_scope_knob(fake_registries, monkeypatch):
    # Registry entry field token (pn_gain) matches the scope knob token.
    _patch_scope(monkeypatch, ["GuidanceParams.pn_gain"])
    entry = dict(_BASE_WIRED_ENTRY)  # field: guidance_params.pn_gain
    fake_registries(
        _registry_with_coverage([entry], ["GuidanceParams"], baseline=[]),
        _allow_list([]),
    )
    summary = gate.run_checks()
    assert summary["coverage"]["covered_count"] == 1
    assert summary["coverage"]["new_uncovered"] == []


def test_coverage_allow_list_covers_scope_knob(fake_registries, monkeypatch):
    _patch_scope(monkeypatch, ["ControlParams.display_thing"])
    allow = {
        "id": "ctl-display",
        "field": "control_params.display_thing",
        "audience": "display_only",
        "rationale": "a" * 40,
    }
    fake_registries(
        _registry_with_coverage([], ["ControlParams"], baseline=[]),
        _allow_list([allow]),
    )
    summary = gate.run_checks()
    assert summary["coverage"]["new_uncovered"] == []
    assert summary["coverage"]["covered_count"] == 1


def test_coverage_stale_baseline_is_soft(fake_registries, monkeypatch):
    # A baseline entry that is now covered by a registry entry => stale =>
    # soft shrink hint, NOT a blocking issue.
    _patch_scope(monkeypatch, ["GuidanceParams.pn_gain"])
    entry = dict(_BASE_WIRED_ENTRY)  # covers pn_gain
    fake_registries(
        _registry_with_coverage(
            [entry], ["GuidanceParams"], baseline=["GuidanceParams.pn_gain"]
        ),
        _allow_list([]),
    )
    summary = gate.run_checks()
    assert "GuidanceParams.pn_gain" in summary["coverage"]["stale_baseline"]
    # The shrink hint is a SOFT issue (reported), never a blocking one.
    assert any(
        "[coverage]" in i and "GuidanceParams.pn_gain" in i and "shrink" in i
        for i in summary["soft_issues"]
    )
    assert not any("[coverage]" in i for i in summary["issues"])


def test_coverage_scope_import_failure_degrades_gracefully(
    fake_registries, monkeypatch
):
    # Scope loader reports an error (e.g. py_glue not importable) =>
    # ratchet disabled, soft note, NO false block.
    monkeypatch.setattr(
        gate,
        "_load_scope_operator_fields",
        lambda scope: ([], "cannot import check_param_audience: boom"),
    )
    fake_registries(
        _registry_with_coverage([], ["ControlParams"], baseline=[]),
        _allow_list([]),
    )
    summary = gate.run_checks()
    assert summary["coverage"]["enabled"] is False
    assert not any("[coverage]" in i for i in summary["issues"])
    assert any("ratchet skipped" in i for i in summary["soft_issues"])


def test_cli_coverage_mode_exits_zero_and_prints_block():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--coverage"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert "Coverage Ratchet" in r.stdout
    # The live CLI either reports the introspected scope or degrades visibly
    # when the optional native/Pydantic import is unavailable. The ratchet's
    # blocking arithmetic is covered above with deterministic mocked records;
    # this integration check must not depend on the local jihad_py ABI build.
    assert "scope knobs:" in r.stdout or "ratchet skipped:" in r.stdout
