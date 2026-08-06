"""J-R3.10.2 — MIL-STD-882E hazard log freshness gate.

Locks ``docs/system/standards/milstd882e_hazard_log.yaml`` against
drift from its two source-of-truth files:

  - ``docs/system/FAILURE_MATRIX.yaml`` (the 44 fault entries)
  - ``tools/build_milstd882e_mapping.py`` (the populator itself)

Why this matters: MIL-STD-882E §4.3 requires that every hazard
identified in the failure-mode analysis has (a) a severity rating,
(b) a probability rating (deferred today, but the schema slot is
locked), and (c) a verified mitigation. A catalog that disagrees
with FAILURE_MATRIX.yaml is worse than no catalog — the safety
officer cannot trust it.

This test fails fast in CI when:

  1. The YAML is missing (populator not run).
  2. The ``hazard_count_total`` drifts from the live entry count in
     FAILURE_MATRIX.yaml (a fault entry added/removed without
     re-populating).
  3. The ``--check`` mode of the populator would emit a different
     YAML than the committed artifact (drift in classification or
     schema).
  4. ``generated_utc`` is older than 90 days.

@req SR-CMP-MILSTD882E-001
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MAPPING_PATH = ROOT / "docs" / "system" / "standards" / "milstd882e_hazard_log.yaml"
FAILURE_MATRIX_PATH = ROOT / "docs" / "system" / "FAILURE_MATRIX.yaml"
POPULATOR_PATH = ROOT / "tools" / "build_milstd882e_mapping.py"

STALE_HARD_FAIL_DAYS = 90


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def mapping() -> Dict[str, Any]:
    if not MAPPING_PATH.exists():
        pytest.fail(
            f"Mapping not populated at {MAPPING_PATH.relative_to(ROOT)}. "
            "Run `python3 tools/build_milstd882e_mapping.py` first."
        )
    with MAPPING_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    assert isinstance(payload, dict), "mapping YAML root is not a dict"
    return payload


@pytest.fixture(scope="module")
def failure_matrix() -> List[Dict[str, Any]]:
    with FAILURE_MATRIX_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    entries = payload.get("entries", []) if isinstance(payload, dict) else []
    return [e for e in entries if isinstance(e, dict)]


# ---------------------------------------------------------------------------
# Coverage gates
# ---------------------------------------------------------------------------


def test_schema_identifies_milstd882e(mapping: Dict[str, Any]) -> None:
    assert mapping["schema"] == "jihad.standards.milstd882e"
    assert mapping["schema_version"] == "1.0.0"
    assert mapping["standard"] == "MIL-STD-882E"


def test_hazard_count_matches_failure_matrix(
    mapping: Dict[str, Any], failure_matrix: List[Dict[str, Any]]
) -> None:
    """Every fault in FAILURE_MATRIX must appear exactly once in the
    hazard log — no drops, no duplicates.
    """
    fm_ids_live = {e["id"] for e in failure_matrix if isinstance(e.get("id"), str)}
    hazard_fm_ids = {h["fm_id"] for h in mapping["hazard_records"]}
    assert fm_ids_live == hazard_fm_ids, (
        f"FAILURE_MATRIX/hazard set differs by: "
        f"{(fm_ids_live ^ hazard_fm_ids)}"
    )
    assert mapping["hazard_count_total"] == len(fm_ids_live)


def test_every_hazard_has_severity_in_canonical_set(mapping: Dict[str, Any]) -> None:
    for h in mapping["hazard_records"]:
        assert h["severity"] in {"I", "II", "III", "IV"}, (
            f"hazard {h.get('hazard_id')} has bogus severity {h.get('severity')!r}"
        )


def test_severity_row_totals_sum_to_hazard_count(mapping: Dict[str, Any]) -> None:
    total = sum(row["hazard_count"] for row in mapping["severity_rows"])
    assert total == mapping["hazard_count_total"]


def test_severity_rows_ordered_descending(mapping: Dict[str, Any]) -> None:
    severities = [row["severity"] for row in mapping["severity_rows"]]
    assert severities == ["I", "II", "III", "IV"]


def test_risk_rollup_buckets_complete(mapping: Dict[str, Any]) -> None:
    rollup = mapping["risk_rollup"]
    assert set(rollup.keys()) == {"high", "serious", "medium", "low"}
    # Conservative default (probabilities unrated): no LOW today.
    assert rollup["low"] == 0


def test_every_hazard_has_required_fields(mapping: Dict[str, Any]) -> None:
    required = {
        "hazard_id", "fm_id", "fault", "category",
        "severity", "severity_name", "severity_rationale",
        "probability", "probability_status", "risk_level",
        "recovery_action", "detection_target_ms", "recovery_target_ms",
        "test_id", "test_id_present", "test_reference_resolved",
        "test_locations", "req_ids", "req_ids_present", "req_ids_missing",
        "verification_level", "mitigation_status", "verification_issues",
    }
    for h in mapping["hazard_records"]:
        missing = required - set(h.keys())
        assert not missing, (
            f"hazard {h.get('hazard_id')} missing fields: {missing}"
        )


def test_probabilities_are_all_deferred(mapping: Dict[str, Any]) -> None:
    for h in mapping["hazard_records"]:
        assert h["probability"] is None
        assert h["probability_status"] == "deferred_milstd_safety_officer"


def test_mitigation_requires_resolved_test_and_requirement_references(
    mapping: Dict[str, Any],
) -> None:
    for h in mapping["hazard_records"]:
        resolved = (
            bool(h.get("recovery_action"))
            and h["test_reference_resolved"]
            and not h["req_ids_missing"]
        )
        if resolved:
            assert h["mitigation_status"] == "verified_via_recovery_test"
            assert h["verification_issues"] == []
        else:
            assert h["mitigation_status"] == "unverified_reference"
            assert h["verification_issues"]


def test_provenance_hashes_every_generator_input(mapping: Dict[str, Any]) -> None:
    inputs = mapping["provenance"]["inputs"]
    assert set(inputs) == {
        "docs/system/FAILURE_MATRIX.yaml",
        "docs/system/SRS.yaml",
        "docs/system/standards/aiaa_g077_vv_evidence.yaml",
        "tools/build_milstd882e_mapping.py",
    }
    assert all(len(digest) == 64 for digest in inputs.values())


# ---------------------------------------------------------------------------
# Staleness — same 90-day hard fail as AIAA / DO-178C
# ---------------------------------------------------------------------------


def test_generated_utc_within_staleness_budget(mapping: Dict[str, Any]) -> None:
    raw = mapping.get("generated_utc")
    assert isinstance(raw, str) and raw, "generated_utc missing"
    when = dt.datetime.fromisoformat(raw)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    age_days = (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 86400.0
    assert age_days < STALE_HARD_FAIL_DAYS, (
        f"mapping is {age_days:.1f} days old — re-run "
        f"`python3 tools/build_milstd882e_mapping.py`"
    )


# ---------------------------------------------------------------------------
# Populator --check contract
# ---------------------------------------------------------------------------


def test_check_mode_passes_against_committed_yaml() -> None:
    """The committed mapping YAML must agree with what the populator
    would re-generate today. Drift here means a source-of-truth file
    (FAILURE_MATRIX.yaml or the populator itself) changed without
    re-running the populator.
    """
    proc = subprocess.run(
        [sys.executable, str(POPULATOR_PATH), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"populator --check mode failed:\n"
        f"  stdout: {proc.stdout}\n"
        f"  stderr: {proc.stderr}"
    )
