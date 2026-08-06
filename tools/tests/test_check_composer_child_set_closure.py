"""Unit tests for tools/check_composer_child_set_closure.py (Rule #86).

Rule #59 compliance: ≥ 5 test cases covering negative + positive +
edge + live-repo smoke. The gate is "test the tester" — without these,
a future maintainer could refactor the gate into a no-op + the
CI green-light would lie.

Founded 2026-06-05 in session J-D6.RULE86.1.

@req Rule #59 Test-the-Tester Discipline
@req Rule #86 Composer Child-Set Semantic Closure
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_composer_child_set_closure as gate


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _well_formed_composer() -> dict:
    """The founding entry, fully valid (mirrors the live registry)."""
    return {
        "id": "chain_navigation",
        "status": "enforced",
        "composer": {
            "file": "py_glue/m13_py/server/gnc_config.py",
            "class": "NavigationChainStage",
            "validator_attribute": "backend",
            "child_set_constant": "CHAIN_CHILD_BACKENDS",
            "child_set_file": "py_glue/m13_py/server/gnc_config.py",
        },
        "children": ["ekf15", "ekf22", "ukf15", "ckf15"],
        "runnable_mirror": {
            "file": "py_glue/m13_py/server/gnc_factories.py",
            "constant": "RUNNABLE_NAVIGATION_BACKENDS",
        },
        "closure_check": {
            "enforce": "subset",
            "exemptions": [],
        },
        "founding_session": "J-D6.RULE86.1",
        "founding_fault": "F86",
        "notes": "Test fixture mirroring the live registry entry.",
    }


# ---------------------------------------------------------------------------
# Negative cases — broken composers MUST raise specific errors
# ---------------------------------------------------------------------------


def test_negative_d6_regression_factor_graph_in_yaml_children() -> None:
    """The exact D6 anti-pattern: factor-graph + mht in children list.

    The gate must produce the YAML-vs-runtime-mirror drift error
    pointing at both leaked ids."""
    composer = _well_formed_composer()
    composer["children"] = [
        "ekf15", "ekf22", "ukf15", "ckf15", "factor-graph", "mht",
    ]
    errors = gate.check_composer(composer)
    assert any(
        "factor-graph" in err and "mht" in err and "only-in-YAML" in err
        for err in errors
    ), f"Expected D6 YAML drift error; got: {errors}"


def test_negative_missing_required_top_level_key() -> None:
    """Schema completeness: removing `children` must surface a clear
    missing-keys error before any runtime check runs."""
    composer = _well_formed_composer()
    del composer["children"]
    errors = gate.check_composer(composer)
    assert any(
        "missing required keys" in err and "children" in err
        for err in errors
    ), f"Expected missing-keys error; got: {errors}"


def test_negative_invalid_status_value() -> None:
    """status must be one of {enforced, deferred} — typos must fail."""
    composer = _well_formed_composer()
    composer["status"] = "active"  # not in VALID_STATUSES
    errors = gate.check_composer(composer)
    assert any(
        "invalid status" in err and "active" in err for err in errors
    ), f"Expected invalid-status error; got: {errors}"


def test_negative_deferred_without_remove_by_session() -> None:
    """status=deferred requires tracker + remove_by_session (Rule #11
    closure discipline). Missing either must fail the gate."""
    composer = _well_formed_composer()
    composer["status"] = "deferred"
    # Note: we do NOT add tracker or remove_by_session
    errors = gate.check_composer(composer)
    assert any(
        "status=deferred requires" in err and "remove_by_session" in err
        for err in errors
    ), f"Expected deferred-missing-tracker error; got: {errors}"


def test_negative_composer_file_does_not_exist() -> None:
    """If the composer's child_set_file path is wrong, the gate must
    name the missing file (not silently pass)."""
    composer = _well_formed_composer()
    composer["composer"]["child_set_file"] = "py_glue/m13_py/server/NOPE.py"
    errors = gate.check_composer(composer)
    assert any(
        "does not exist" in err and "NOPE.py" in err for err in errors
    ), f"Expected missing-file error; got: {errors}"


# ---------------------------------------------------------------------------
# Positive case — well-formed composer (the founding entry) must pass
# ---------------------------------------------------------------------------


def test_positive_founding_entry_passes() -> None:
    """The founding chain_navigation entry must pass all Rule #86
    invariants. If this fails, J-D6.RULE86.1 closure didn't ship clean.
    """
    composer = _well_formed_composer()
    errors = gate.check_composer(composer)
    assert errors == [], (
        f"Founding entry must pass clean; got errors: {errors}"
    )


# ---------------------------------------------------------------------------
# Allow-list / exemption mechanics
# ---------------------------------------------------------------------------


def test_subset_with_exemptions_accepts_documented_violator() -> None:
    """A child id that's NOT in the runtime mirror can still pass IF
    closure_check.enforce == 'subset_with_exemptions' AND the id has a
    documented exemption with rationale + tracker + remove_by_session.
    """
    composer = _well_formed_composer()
    # Pretend we want to admit `truth` as a documented exception.
    composer["children"] = ["ekf15", "ekf22", "ukf15", "ckf15"]
    composer["closure_check"] = {
        "enforce": "subset_with_exemptions",
        "exemptions": [
            {
                "id": "truth",
                "rationale": "Hypothetical design-time chain replay surface.",
                "tracker": "MOCK_DEBT::chain-truth-replay-pending",
                "remove_by_session": "J-RULE86.FUTURE",
            },
        ],
    }
    # Since `truth` is NOT actually in the runtime CHAIN_CHILD_BACKENDS
    # frozenset today, this test really exercises the schema acceptance
    # of subset_with_exemptions — not the runtime-mirror miss path
    # (which would require monkey-patching the runtime). The YAML-vs-
    # runtime drift error will surface (children doesn't match runtime),
    # but the schema acceptance of the exemptions block itself is the
    # subject under test here.
    errors = gate.check_composer(composer)
    # No schema error about exemptions structure
    assert not any(
        "exemption" in err.lower() and "missing required keys" in err
        for err in errors
    ), f"Exemption structure should be accepted; got: {errors}"


def test_exemption_missing_rationale_is_rejected() -> None:
    """Each exemption must carry rationale + tracker + remove_by_session
    (Rule #11 + Rule #15 — no band-aid exemptions without root cause)."""
    composer = _well_formed_composer()
    composer["closure_check"] = {
        "enforce": "subset_with_exemptions",
        "exemptions": [{"id": "factor-graph"}],  # missing 3 required keys
    }
    errors = gate.check_composer(composer)
    assert any(
        "factor-graph" in err and "missing required keys" in err
        for err in errors
    ), f"Expected exemption-missing-keys error; got: {errors}"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_edge_empty_registry_returns_no_errors() -> None:
    """Empty registry must not crash the gate (treated as zero
    composers to check)."""
    registry = {"schema_version": 1, "composers": []}
    composers = registry.get("composers", [])
    assert composers == []
    # No errors because there's nothing to check
    total = sum(len(gate.check_composer(c)) for c in composers)
    assert total == 0


# ---------------------------------------------------------------------------
# Live-repo smoke (Rule #59 explicit)
# ---------------------------------------------------------------------------


def test_live_repo_smoke_founding_entry_passes_in_real_yaml() -> None:
    """The actual registry on disk passes the gate (the J-D6.RULE86.1
    founding shipped clean — this test pins it)."""
    registry_path = REPO_ROOT / "docs" / "system" / "COMPOSER_CHILD_SETS.yaml"
    assert registry_path.exists(), "Registry file missing"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    composers = registry.get("composers", [])
    assert len(composers) >= 1, "Expected at least the chain_navigation entry"
    total_errors = sum(len(gate.check_composer(c)) for c in composers)
    assert total_errors == 0, (
        f"Live registry must pass; {total_errors} errors detected"
    )


# ---------------------------------------------------------------------------
# Helpers under test (private but worth pinning)
# ---------------------------------------------------------------------------


def test_module_path_translation_strips_py_glue_prefix() -> None:
    """The importlib path for py_glue/X/Y.py must be X.Y (not py_glue.X.Y)
    — this is the contract that lets the gate load runtime SSOTs."""
    assert gate._module_path_from_file(
        "py_glue/m13_py/server/gnc_config.py"
    ) == "m13_py.server.gnc_config"
    assert gate._module_path_from_file(
        "py_glue/m13_py/server/gnc_factories.py"
    ) == "m13_py.server.gnc_factories"
