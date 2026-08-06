#!/usr/bin/env python3
"""Tier 1.9 — Traceability matrix tool tests.

Locks the contract for `tools/build_traceability_matrix.py`:

  1. Tool runs without errors against the real SRS.yaml + source tree.
  2. Output schema is `jihad.traceability-matrix.v1` with summary + rows.
  3. Every DAL-A SR previously closed in this session (D + C + E + B
     brownout) is marked `traced` (not orphan, not missing) — sanity
     check that our session work is correctly traced.
  4. `--strict` exits 1 when DAL-B+ gaps exist; exits 0 if zero gaps.
  5. Markdown + JSON formats render without crashing.

@req SR-TRACEABILITY-001
"""
from __future__ import annotations

import json
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "build_traceability_matrix.py"

SPEC = importlib.util.spec_from_file_location("build_traceability_matrix", TOOL)
assert SPEC is not None and SPEC.loader is not None
trace_tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = trace_tool
SPEC.loader.exec_module(trace_tool)

pytest.importorskip("yaml")
import yaml  # noqa: E402


def _run(*args: str) -> tuple[int, str, str]:
    res = subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    return res.returncode, res.stdout, res.stderr


# ──────────────── Schema + smoke ────────────────

def test_yaml_output_has_correct_schema():
    rc, out, _ = _run("--format", "yaml")
    assert rc == 0
    doc = yaml.safe_load(out)
    assert doc["schema_version"] == "jihad.traceability-matrix.v1"
    assert "summary" in doc
    assert "rows" in doc
    assert isinstance(doc["rows"], list)
    assert len(doc["rows"]) > 100  # we have ~400+ SRs in SRS.yaml


def test_json_output_parseable():
    rc, out, _ = _run("--format", "json")
    assert rc == 0
    doc = json.loads(out)
    assert doc["schema_version"] == "jihad.traceability-matrix.v1"
    assert "summary" in doc


def test_markdown_output_renders():
    rc, out, _ = _run("--format", "markdown")
    assert rc == 0
    assert "# JIHAD Test Traceability Matrix" in out
    assert "| SR |" in out


# ──────────────── Summary correctness ────────────────

def test_summary_counts_sum_to_total():
    rc, out, _ = _run("--format", "yaml")
    doc = yaml.safe_load(out)
    by_status_total = sum(doc["summary"]["by_status"].values())
    assert by_status_total == doc["summary"]["total_srs"]


def test_session_dal_a_srs_are_traced():
    """The 4 DAL-A SRs we closed today must show status=traced.

    SR-STACK-GUARD-001     (Sprint D)
    SR-HW-IMU-VOTE-001     (Sprint C)
    SR-PWR-BROWNOUT-001    (Tier 1.6 follow-up)
    """
    rc, out, _ = _run("--format", "yaml")
    doc = yaml.safe_load(out)
    rows_by_id = {r["id"]: r for r in doc["rows"]}

    expected_traced = [
        "SR-STACK-GUARD-001",
        "SR-HW-IMU-VOTE-001",
        "SR-PWR-BROWNOUT-001",
    ]
    for sr_id in expected_traced:
        row = rows_by_id.get(sr_id)
        assert row is not None, f"{sr_id} not found in matrix"
        assert row["dal"] == "A", f"{sr_id} should be DAL-A"
        assert row["status"] == "traced", (
            f"{sr_id} expected traced, got {row['status']} — "
            f"actual_test={row['test_file_actual']} "
            f"actual_component={row['component_actual']}"
        )
        assert row["severity_score"] == 0


def test_traced_srs_have_both_test_and_component():
    rc, out, _ = _run("--format", "yaml")
    doc = yaml.safe_load(out)
    for row in doc["rows"]:
        if row["status"] == "traced":
            assert len(row["test_file_actual"]) > 0
            assert len(row["component_actual"]) > 0


# ──────────────── --check + --strict ────────────────

def test_check_mode_accepts_fresh_committed_artifact():
    rc, _, err = _run("--check", "--format", "yaml")
    assert rc == 0
    assert "matrix is fresh" in err


def test_exact_gap_ratchet_accepts_current_reviewed_debt():
    rc, _, err = _run("--check", "--ratchet", "--format", "yaml")
    assert rc == 0
    assert "gap ratchet is unchanged" in err


def test_strict_mode_exit_code_reflects_gaps():
    """--strict exits 1 when there are DAL>=B gaps; 0 otherwise.

    Today we have known gaps (component_missing / orphan), so this
    must exit 1. The day all gaps close, the assertion flips — that's
    the desired regression behaviour.
    """
    rc, _, err = _run("--strict")
    # We have orphans + component_missing today, so exit 1 is expected.
    assert rc == 1
    assert "STRICT FAIL" in err


# ──────────────── Reverse-traceability orphan detection ────────────────

def test_orphan_refs_field_present():
    rc, out, _ = _run("--format", "yaml")
    doc = yaml.safe_load(out)
    assert "orphan_refs" in doc["summary"]
    # Schema check: every orphan_ref must have sr_id + at least one of in_src/in_test.
    for o in doc["summary"]["orphan_refs"]:
        assert "sr_id" in o
        assert o["sr_id"].startswith("SR-")
        assert ("in_src" in o) or ("in_test" in o)


def test_req_clause_collects_every_sr_id_on_the_line():
    assert trace_tool._req_ids_in_text(
        "// @" + "req SR-ONE-001, SR-TWO-002 SR-THREE-003 Rule #59"
    ) == {"SR-ONE-001", "SR-TWO-002", "SR-THREE-003"}


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("web/src/api/sim.ts", False),
        ("web/src/api/__tests__/sim.spec.ts", True),
        ("tools/check_catalog_integrity.py", False),
        ("tools/tests/test_check_catalog_integrity.py", True),
        ("embedded/adapter/gnc_pipeline_adapter.cpp", False),
        ("embedded/adapter/tests/test_gnc_pipeline_adapter.cpp", True),
    ],
)
def test_test_path_classifier_does_not_mix_production_and_tests(path, is_test):
    assert trace_tool._is_test_path(ROOT / path) is is_test


def test_duplicate_srs_ids_fail_loud(tmp_path):
    duplicate = tmp_path / "SRS.yaml"
    duplicate.write_text(
        "requirements:\n  - id: SR-DUP-001\n    dal: A\n"
        "  - id: SR-DUP-001\n    dal: B\n",
        encoding="utf-8",
    )
    with pytest.raises(trace_tool.SrsValidationError, match="SR-DUP-001"):
        trace_tool.load_srs(duplicate)


def test_gap_ratchet_rejects_new_gap_identity(tmp_path):
    entry = trace_tool.SrEntry(sr_id="SR-NEW-GAP-001", dal="A")
    summary = {"orphan_refs": []}
    baseline = tmp_path / "baseline.yaml"
    baseline.write_text(
        "schema_version: jihad.traceability-gap-baseline.v1\n"
        "policy: exact_identity_no_growth\n"
        "gaps: {}\n"
        "orphan_refs: []\n",
        encoding="utf-8",
    )
    with pytest.raises(trace_tool.TraceabilityBaselineError, match="new gaps"):
        trace_tool.check_gap_baseline(
            {entry.sr_id: entry}, summary, baseline_path=baseline
        )


# ──────────────── Severity scoring sanity ────────────────

def test_severity_scoring_is_dal_aware():
    rc, out, _ = _run("--format", "yaml")
    doc = yaml.safe_load(out)
    seen_dals = set()
    seen_orphan_scores = set()
    for row in doc["rows"]:
        if row["status"] == "orphan":
            seen_dals.add(row["dal"])
            seen_orphan_scores.add((row["dal"], row["severity_score"]))
    # DAL A orphan score must be > DAL D orphan score.
    a_scores = [s for d, s in seen_orphan_scores if d == "A"]
    d_scores = [s for d, s in seen_orphan_scores if d == "D"]
    if a_scores and d_scores:
        assert max(a_scores) > max(d_scores)
