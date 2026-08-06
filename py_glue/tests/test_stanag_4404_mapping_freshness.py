"""J-R3.10.4 — STANAG 4404 schema freshness gate.

Locks ``docs/system/standards/stanag_4404_munitions_safety.yaml``
against drift from its canonical source-of-truth files:

  - ``docs/system/SRS.yaml`` (SR DAL/category metadata)
  - ``tools/build_stanag_4404_mapping.py`` (the populator itself)
  - ``docs/system/traceability_matrix.yaml`` (canonical code/test traces)

Why this matters: STANAG 4404 is the NATO design-rule catalog for
munitions-safety software. The mapping is the *only* tangible
artifact a JIHAD reviewer can produce without controlled access to
the full NATO document (which is restricted distribution). If the
mapping silently drifts, the cert-pack ships a stale compliance
claim — and that is worse than no claim.

This test fails fast in CI when:

  1. The YAML is missing (populator not run).
  2. The ``rule_count_total`` drifts from the live ``_RULES`` table
     in the populator (a rule added/removed without re-populating).
  3. The ``--check`` mode of the populator would emit a different
     YAML than the committed artifact (drift in classification,
     evidence, or schema).
  4. ``generated_utc`` is older than 90 days.

@req SR-CMP-STANAG4404-001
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
MAPPING_PATH = ROOT / "docs" / "system" / "standards" / "stanag_4404_munitions_safety.yaml"
POPULATOR_PATH = ROOT / "tools" / "build_stanag_4404_mapping.py"

STALE_HARD_FAIL_DAYS = 90

# Lock the rule-family taxonomy here so a populator-side rename trips
# CI rather than silently re-grouping the catalog.
EXPECTED_FAMILIES = {"DM", "RT", "FT", "SR"}

# Lock the compliance-status vocabulary mirror to the populator's
# ``COMPLIANCE_STATUSES`` tuple.
EXPECTED_STATUSES = {"closed", "partial", "deferred", "na"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def mapping() -> Dict[str, Any]:
    if not MAPPING_PATH.exists():
        pytest.fail(
            f"Mapping not populated at {MAPPING_PATH.relative_to(ROOT)}. "
            "Run `python3 tools/build_stanag_4404_mapping.py` first."
        )
    with MAPPING_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    assert isinstance(payload, dict), "mapping YAML root is not a dict"
    return payload


@pytest.fixture(scope="module")
def populator_rules() -> List[Dict[str, Any]]:
    """Read the populator's `_RULES` table directly (no subprocess).

    We import the module rather than re-running the CLI so a future
    populator refactor (e.g. moving rules to a separate YAML) is a
    one-line fix in this test, not a CI-wide breakage.
    """
    sys.path.insert(0, str(ROOT / "tools"))
    import build_stanag_4404_mapping as builder  # noqa: WPS433
    return list(builder._RULES)  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Schema gate
# ---------------------------------------------------------------------------


def test_schema_identifies_stanag4404(mapping: Dict[str, Any]) -> None:
    assert mapping["schema"] == "jihad.standards.stanag4404"
    assert mapping["schema_version"] == "1.0.0"
    assert mapping["standard"] == "STANAG-4404"


def test_restricted_distribution_note_present(mapping: Dict[str, Any]) -> None:
    """The NATO-restricted caveat must travel with the catalog so a
    downstream consumer cannot accidentally treat the placeholder
    rule text as the real normative text.
    """
    note = mapping.get("restricted_distribution_note", "")
    assert "NATO" in note or "restricted" in note.lower()
    assert "placeholder" in note.lower() or "[NATO" in str(mapping.get("rule_records", []))


def test_top_level_required_fields(mapping: Dict[str, Any]) -> None:
    for key in (
        "schema",
        "schema_version",
        "standard",
        "standard_title",
        "evidence_purpose",
        "restricted_distribution_note",
        "generated_utc",
        "rule_count_total",
        "rule_families",
        "family_rows",
        "status_counts",
        "coverage_totals",
        "dependencies",
        "rule_records",
    ):
        assert key in mapping, f"top-level field {key!r} missing"


def test_provenance_hashes_every_generator_input(mapping: Dict[str, Any]) -> None:
    inputs = mapping["provenance"]["inputs"]
    assert set(inputs) == {
        "docs/system/SRS.yaml",
        "docs/system/traceability_matrix.yaml",
        "tools/build_stanag_4404_mapping.py",
    }
    assert all(len(digest) == 64 for digest in inputs.values())


# ---------------------------------------------------------------------------
# Rule count matches the live populator table
# ---------------------------------------------------------------------------


def test_rule_count_matches_populator_table(
    mapping: Dict[str, Any], populator_rules: List[Dict[str, Any]],
) -> None:
    """Every rule in `_RULES` must appear exactly once in the catalog —
    no drops, no duplicates.
    """
    pop_ids = {r["id"] for r in populator_rules}
    cat_ids = {r["id"] for r in mapping["rule_records"]}
    assert pop_ids == cat_ids, (
        f"populator/catalog rule set differs by: {(pop_ids ^ cat_ids)}"
    )
    assert mapping["rule_count_total"] == len(pop_ids)


def test_every_rule_id_uses_jihad_prefix(mapping: Dict[str, Any]) -> None:
    """All rule IDs are JIHAD-namespaced (`STANAG-4404-<family>-<n>`).

    Locks the identifier scheme so a future renumbering by NATO does
    not silently break cert-pack identifier stability.
    """
    for rec in mapping["rule_records"]:
        assert rec["id"].startswith("STANAG-4404-"), f"bad ID: {rec['id']!r}"
        parts = rec["id"].split("-")
        assert len(parts) == 4, f"unexpected ID shape: {rec['id']!r}"
        assert parts[2] in EXPECTED_FAMILIES, f"unknown family in {rec['id']!r}"
        assert parts[3].isdigit(), f"non-numeric trailing index in {rec['id']!r}"


def test_every_rule_has_required_fields(mapping: Dict[str, Any]) -> None:
    required = {
        "id", "family", "family_name", "clause", "title", "text",
        "principle", "dal", "srs", "srs_records", "code_evidence",
        "test_evidence", "compliance", "compliance_hint", "coverage",
        "notes",
    }
    for rec in mapping["rule_records"]:
        missing = required - set(rec.keys())
        assert not missing, (
            f"rule {rec.get('id')} missing fields: {missing}"
        )


def test_rule_text_is_restricted_placeholder(mapping: Dict[str, Any]) -> None:
    """Every rule's `text` field must be the restricted-distribution
    placeholder — we never ship verbatim NATO text in source control.
    """
    for rec in mapping["rule_records"]:
        assert rec["text"] == "[NATO restricted — see official publication]", (
            f"rule {rec['id']} carries non-placeholder text — possible "
            "leak of NATO-restricted material into source control"
        )


# ---------------------------------------------------------------------------
# Family + status rollups
# ---------------------------------------------------------------------------


def test_all_families_present_in_rollup(mapping: Dict[str, Any]) -> None:
    fam_ids = {f["family"] for f in mapping["family_rows"]}
    assert fam_ids == EXPECTED_FAMILIES


def test_family_row_counts_sum_to_total(mapping: Dict[str, Any]) -> None:
    total = sum(row["rule_count"] for row in mapping["family_rows"])
    assert total == mapping["rule_count_total"]


def test_status_counts_complete(mapping: Dict[str, Any]) -> None:
    sc = mapping["status_counts"]
    assert set(sc.keys()) == EXPECTED_STATUSES
    assert sum(sc.values()) == mapping["rule_count_total"]


def test_every_rule_compliance_in_canonical_set(mapping: Dict[str, Any]) -> None:
    for rec in mapping["rule_records"]:
        assert rec["compliance"] in EXPECTED_STATUSES, (
            f"rule {rec['id']} has bogus compliance {rec['compliance']!r}"
        )


def test_every_rule_dal_in_canonical_set(mapping: Dict[str, Any]) -> None:
    for rec in mapping["rule_records"]:
        assert rec["dal"] in {"A", "B", "C", "D"}, (
            f"rule {rec['id']} has bogus DAL {rec['dal']!r}"
        )


# ---------------------------------------------------------------------------
# Coverage rollup
# ---------------------------------------------------------------------------


def test_coverage_totals_consistent(mapping: Dict[str, Any]) -> None:
    """Sum of per-rule coverage equals the global coverage rollup."""
    expected_total = sum(
        r["coverage"]["sr_total"] for r in mapping["rule_records"]
    )
    expected_code = sum(
        r["coverage"]["sr_with_code"] for r in mapping["rule_records"]
    )
    expected_test = sum(
        r["coverage"]["sr_with_test"] for r in mapping["rule_records"]
    )
    ct = mapping["coverage_totals"]
    assert ct["sr_pair_total"] == expected_total
    assert ct["sr_pair_with_code"] == expected_code
    assert ct["sr_pair_with_test"] == expected_test


def test_coverage_with_code_le_total(mapping: Dict[str, Any]) -> None:
    ct = mapping["coverage_totals"]
    assert ct["sr_pair_with_code"] <= ct["sr_pair_total"]
    assert ct["sr_pair_with_test"] <= ct["sr_pair_total"]


# ---------------------------------------------------------------------------
# Per-rule sanity
# ---------------------------------------------------------------------------


def test_closed_rules_have_full_code_and_test_coverage(
    mapping: Dict[str, Any],
) -> None:
    """A rule classified `closed` must have every SR carrying both
    code AND test evidence (the populator's promotion contract)."""
    for rec in mapping["rule_records"]:
        if rec["compliance"] != "closed":
            continue
        cov = rec["coverage"]
        assert cov["sr_with_code"] == cov["sr_total"], (
            f"rule {rec['id']} marked `closed` but only "
            f"{cov['sr_with_code']}/{cov['sr_total']} SRs have code"
        )
        assert cov["sr_with_test"] == cov["sr_total"], (
            f"rule {rec['id']} marked `closed` but only "
            f"{cov['sr_with_test']}/{cov['sr_total']} SRs have tests"
        )


def test_no_rule_id_collisions(mapping: Dict[str, Any]) -> None:
    ids = [r["id"] for r in mapping["rule_records"]]
    assert len(ids) == len(set(ids)), "duplicate rule IDs in catalog"


def test_rule_records_sorted_by_id(mapping: Dict[str, Any]) -> None:
    """Deterministic output: rules sorted alphabetically by ID."""
    ids = [r["id"] for r in mapping["rule_records"]]
    assert ids == sorted(ids), "rule_records not sorted alphabetically"


# ---------------------------------------------------------------------------
# Staleness — same 90-day hard fail as AIAA / DO-178C / MIL-STD-882E
# ---------------------------------------------------------------------------


def test_generated_utc_within_staleness_budget(
    mapping: Dict[str, Any],
) -> None:
    raw = mapping.get("generated_utc")
    assert isinstance(raw, str) and raw, "generated_utc missing"
    when = dt.datetime.fromisoformat(raw)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    age_days = (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 86400.0
    assert age_days < STALE_HARD_FAIL_DAYS, (
        f"mapping is {age_days:.1f} days old — re-run "
        f"`python3 tools/build_stanag_4404_mapping.py`"
    )


# ---------------------------------------------------------------------------
# Populator --check contract
# ---------------------------------------------------------------------------


def test_check_mode_passes_against_committed_yaml() -> None:
    """The committed mapping YAML must agree with what the populator
    would re-generate today. Drift here means a source-of-truth file
    (the populator rule table, SRS.yaml, or req tags) changed without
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
