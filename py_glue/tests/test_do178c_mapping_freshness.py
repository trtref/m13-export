"""J-R3.10.1 — DO-178C DAL mapping freshness gate.

Locks ``docs/system/standards/do178c_dal_mapping.yaml`` against drift
from its canonical source-of-truth files:

  - ``docs/system/SRS.yaml`` (the live SR catalog)
  - ``docs/system/traceability_matrix.yaml`` (scanned code/test links)
  - ``tools/build_do178c_mapping.py`` (the populator itself)

Why this matters (and why the gate is separate from the AIAA G-077
freshness gate): DO-178C evidence has the same trust contract — a
catalog that disagrees with SRS.yaml is worse than no catalog. DAL-A
reviewer sign-off requires the evidence chain be refreshed on every
change. This test fails fast in CI when:

  1. The YAML is missing (populator not run).
  2. The sr_count_total drifts from the live count in SRS.yaml
     (an SR was added or removed without re-populating).
  3. Per-DAL ``sr_count`` drifts from the live bucket counts.
  4. ``generated_utc`` is older than 90 days.
  5. ``--check`` mode would write a different YAML (the contract
     the populator advertises must hold against the committed
     artifact).

@req SR-CMP-DO178C-001
"""
from __future__ import annotations

import datetime as dt
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MAPPING_PATH = ROOT / "docs" / "system" / "standards" / "do178c_dal_mapping.yaml"
SRS_PATH = ROOT / "docs" / "system" / "SRS.yaml"

# Same hard-fail budget as AIAA G-077 freshness gate.
STALE_HARD_FAIL_DAYS = 90
STALE_SOFT_WARN_DAYS = 60


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def mapping() -> Dict[str, Any]:
    if not MAPPING_PATH.exists():
        pytest.fail(
            f"Missing {MAPPING_PATH.relative_to(ROOT)} — run "
            "`python3 tools/build_do178c_mapping.py` to populate."
        )
    with MAPPING_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def srs() -> List[Dict[str, Any]]:
    with SRS_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    reqs = payload.get("requirements", [])
    return [sr for sr in reqs if isinstance(sr, dict)]


# ---------------------------------------------------------------------------
# Drift: mapping vs live SRS.yaml
# ---------------------------------------------------------------------------


def test_mapping_sr_count_matches_live_srs(
    mapping: Dict[str, Any], srs: List[Dict[str, Any]]
) -> None:
    assert mapping["sr_count_total"] == len(srs), (
        f"DO-178C mapping sr_count_total={mapping['sr_count_total']} "
        f"but SRS.yaml has {len(srs)} requirements. Re-run "
        "`python3 tools/build_do178c_mapping.py`."
    )


def test_per_dal_bucket_counts_match_live(
    mapping: Dict[str, Any], srs: List[Dict[str, Any]]
) -> None:
    """Live bucket count per DAL must match the catalog's per-DAL row.
    Drift here means a requirement was re-assigned to a different DAL
    without re-populating.
    """
    live = Counter(
        (sr.get("dal") or "unassigned").upper()
        if isinstance(sr.get("dal"), str)
        else "unassigned"
        for sr in srs
    )
    drift: List[str] = []
    for row in mapping["dal_rows"]:
        dal = row["dal"]
        if live.get(dal, 0) != row["sr_count"]:
            drift.append(
                f"DAL {dal}: catalog={row['sr_count']} live={live.get(dal, 0)}"
            )
    unassigned_row = mapping.get("unassigned_row", {})
    if live.get("unassigned", 0) != unassigned_row.get("sr_count", 0):
        drift.append(
            f"unassigned: catalog={unassigned_row.get('sr_count', 0)} "
            f"live={live.get('unassigned', 0)}"
        )
    assert not drift, (
        "DO-178C per-DAL bucket drift vs SRS.yaml:\n  "
        + "\n  ".join(drift)
        + "\n\nRe-run `python3 tools/build_do178c_mapping.py`."
    )


def test_sr_records_length_matches_srs(
    mapping: Dict[str, Any], srs: List[Dict[str, Any]]
) -> None:
    assert len(mapping["sr_records"]) == len(srs)


# ---------------------------------------------------------------------------
# Schema sanity
# ---------------------------------------------------------------------------


def test_top_level_schema_constants(mapping: Dict[str, Any]) -> None:
    assert mapping["schema"] == "jihad.standards.do178c"
    assert "DO-178C" in mapping["standard"]


def test_every_dal_row_carries_verification_breakdown(
    mapping: Dict[str, Any],
) -> None:
    for row in mapping["dal_rows"]:
        vb = row["verification_breakdown"]
        assert "test" in vb
        assert "review" in vb
        assert "analysis" in vb
        # Sum of verification methods must equal sr_count.
        total = sum(v for v in vb.values() if isinstance(v, int))
        assert total == row["sr_count"], (
            f"DAL {row['dal']} verification_breakdown sums to {total} "
            f"but sr_count={row['sr_count']}"
        )


def test_objectives_have_required_fields(mapping: Dict[str, Any]) -> None:
    required = {
        "table",
        "objective_id",
        "summary",
        "mandatory_dals",
        "status",
        "jihad_evidence_path",
    }
    for obj in mapping["objectives"]:
        missing = required - set(obj.keys())
        assert not missing, (
            f"Objective {obj.get('objective_id', '?')} missing: {missing}"
        )


def test_objective_rollup_covers_all_dals(mapping: Dict[str, Any]) -> None:
    rollup = mapping["objective_rollup_by_dal"]
    assert set(rollup.keys()) == {"A", "B", "C", "D"}


def test_traceability_gaps_cannot_be_reported_as_closed_objectives(
    mapping: Dict[str, Any],
) -> None:
    evidence = mapping["traceability_evidence"]
    assert evidence["gap_count"] == sum(
        count
        for status, count in evidence["by_status"].items()
        if status != "traced"
    )
    assert evidence["gap_count"] > 0
    by_id = {row["objective_id"]: row for row in mapping["objectives"]}
    for objective_id in ("A-3.7", "A-5.1", "A-6.1", "A-6.5"):
        assert by_id[objective_id]["status"] == "partial"
        assert by_id[objective_id]["traceability_evidence"]["complete"] is False


def test_provenance_hashes_every_generator_input(mapping: Dict[str, Any]) -> None:
    inputs = mapping["provenance"]["inputs"]
    assert set(inputs) == {
        ".github/workflows",
        "PENDING_PLAN.md",
        "data/golden/fleet_v2/manifest.json",
        "docs/system/PROVENANCE.md",
        "docs/system/SRS.yaml",
        "docs/system/standards/aiaa_g077_vv_evidence.yaml",
        "docs/system/traceability_matrix.yaml",
        "tools/board_manifest_validator.py",
        "tools/build_do178c_mapping.py",
    }
    assert all(len(digest) == 64 for digest in inputs.values())


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------


def test_mapping_is_not_stale(mapping: Dict[str, Any]) -> None:
    raw = mapping.get("generated_utc", "")
    assert raw, "DO-178C mapping is missing generated_utc"
    when = dt.datetime.fromisoformat(raw)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    age_days = (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 86400.0
    assert age_days <= STALE_HARD_FAIL_DAYS, (
        f"DO-178C mapping is {age_days:.0f} days old "
        f"(>= {STALE_HARD_FAIL_DAYS} day hard limit). Re-run "
        "`python3 tools/build_do178c_mapping.py`."
    )


# ---------------------------------------------------------------------------
# --check mode contract
# ---------------------------------------------------------------------------


def test_check_mode_passes_against_committed_yaml() -> None:
    """Re-running the populator against unchanged SRS.yaml must not
    produce a different YAML. Forgetting to re-populate after adding
    SRs is the forcing function that catches stale compliance claims.
    """
    sys.path.insert(0, str(ROOT))
    from tools.build_do178c_mapping import build_do178c_yaml  # type: ignore

    fresh_payload = build_do178c_yaml()
    serialized = yaml.safe_dump(fresh_payload, sort_keys=False, allow_unicode=True)
    on_disk = MAPPING_PATH.read_text(encoding="utf-8")

    def _strip_volatile(text: str) -> str:
        return "\n".join(
            line
            for line in text.splitlines()
            if not line.lstrip().startswith(("generated_utc:", "git_sha:"))
        )

    assert _strip_volatile(serialized) == _strip_volatile(on_disk), (
        "Re-running `tools/build_do178c_mapping.py` would change the "
        "YAML. Re-populate it (this is the gate that catches forgotten "
        "refreshes after SRS.yaml edits)."
    )
