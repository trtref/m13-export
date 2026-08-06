"""J-R3.10.4 — AIAA G-077 evidence freshness gate.

Locks ``docs/system/standards/aiaa_g077_vv_evidence.yaml`` against
drift from its three source-of-truth files:

  - ``data/golden/fleet_v2/manifest.json``  (achieved trajectories,
        SHA-pinned per rocket)
  - ``web/public/data/rocket_models/<rocket>/rocket_properties.yaml``
        ``validation:`` block (literature CEP + provenance citation;
        SSOT after the 2026-05-19 Session-4 migration that retired
        the legacy fleet/rockets trees)
  - ``tools/build_vv_evidence.py``  (the populator itself)

Why this matters: a V&V evidence catalog that disagrees with the
manifest it claims to summarize is worse than no catalog at all.
DAL-B reviewers reject inconsistent evidence outright (DO-178C
§A-3 Objective 7). This test fails fast in CI when:

  1. Any of the 10 fleet rockets is missing an evidence record.
  2. The evidence YAML's per-rocket ``deterministic_sha256`` no
     longer matches the manifest (run drift).
  3. The evidence YAML's ``reference_cep_m`` no longer matches the
     fleet YAML's ``validation.reference_cep_m`` (truth drift).
  4. The harvested test inventory differs from a live re-harvest
     by more than a 10 % envelope (catches forgotten re-population
     after big test additions).
  5. The YAML is older than 60 days (gentle staleness reminder —
     hard fail at 90 days). This is a soft gate that the populator
     itself does not enforce; the test does.

@req SR-VV-AIAA-001
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_PATH = ROOT / "docs" / "system" / "standards" / "aiaa_g077_vv_evidence.yaml"
MANIFEST_PATH = ROOT / "data" / "golden" / "fleet_v2" / "manifest.json"
SSOT_ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"

# Mirror of FLEET_V2_ROCKETS in test_fleet_cep_parity.py — we keep the
# tuple local so a fleet-roster change is a deliberate two-file edit.
EXPECTED_ROCKETS = (
    # falcon9_s1_lite REMOVED J-R7.7.5.23 (launch_vehicle out of scope).
    # asmp_lite + x43_lite added J-R7.7.5.23 (were in manifest, missing from tuple).
    "agm88_lite",
    "aim9_lite",
    "asmp_lite",
    "bm21_lite",
    "dart_lite",
    "iskander_lite",
    "meteor_lite",
    "patriot_lite",
    "sm6_lite",
    "tow_lite",
    "x43_lite",
)

# Hard failure age. Set high enough to not nuisance-fail during quiet
# refactor periods, low enough that a one-year-old evidence claim
# cannot ride into a release.
STALE_HARD_FAIL_DAYS = 90
STALE_SOFT_WARN_DAYS = 60

# Inventory drift envelope. The populator harvests file counts and
# test-case counts with regex; tiny rebases shift these by ±2-3.
# We allow ±10 % to keep the gate useful without being noisy.
INVENTORY_DRIFT_PCT = 10.0


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def evidence() -> Dict[str, Any]:
    if not EVIDENCE_PATH.exists():
        pytest.fail(
            f"Missing {EVIDENCE_PATH.relative_to(ROOT)} — run "
            "`python3 tools/build_vv_evidence.py` to populate."
        )
    with EVIDENCE_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def manifest() -> Dict[str, Any]:
    if not MANIFEST_PATH.exists():
        pytest.fail(f"Missing {MANIFEST_PATH.relative_to(ROOT)}")
    with MANIFEST_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# Coverage: every fleet rocket has a record
# ---------------------------------------------------------------------------


def test_evidence_has_record_for_every_fleet_rocket(evidence: Dict[str, Any]) -> None:
    records = {r["rocket_id"]: r for r in evidence.get("evidence_records", [])}
    missing = [r for r in EXPECTED_ROCKETS if r not in records]
    assert not missing, (
        f"AIAA G-077 evidence is missing records for: {missing}. "
        "Re-run `python3 tools/build_vv_evidence.py`."
    )
    extra = [r for r in records if r not in EXPECTED_ROCKETS]
    assert not extra, (
        f"AIAA G-077 evidence has unexpected records: {extra}. "
        "Either add to EXPECTED_ROCKETS in this file or remove from "
        "the fleet."
    )


def test_evidence_record_count_matches_fleet_count(evidence: Dict[str, Any]) -> None:
    assert evidence["fleet_count"] == len(EXPECTED_ROCKETS)
    assert len(evidence["evidence_records"]) == len(EXPECTED_ROCKETS)


# ---------------------------------------------------------------------------
# Drift: evidence vs golden manifest
# ---------------------------------------------------------------------------


def test_solution_verification_sha_matches_manifest(
    evidence: Dict[str, Any], manifest: Dict[str, Any]
) -> None:
    """The whole point of an evidence catalog: every claim is anchored
    to a deterministic re-runnable artifact. A SHA mismatch means the
    golden CSV has been regenerated but the evidence wasn't refreshed.
    """
    by_rocket = {s["rocket_id"]: s for s in manifest["scenarios"]}
    drift: List[str] = []
    for rec in evidence["evidence_records"]:
        rocket_id = rec["rocket_id"]
        sv = rec["solution_verification"]
        manifest_sha = by_rocket[rocket_id]["sha256"]
        if sv["deterministic_sha256"] != manifest_sha:
            drift.append(
                f"{rocket_id}: evidence={sv['deterministic_sha256'][:12]} "
                f"manifest={manifest_sha[:12]}"
            )
    assert not drift, (
        "AIAA evidence SHA drift vs manifest:\n  " + "\n  ".join(drift)
        + "\n\nRe-run `python3 tools/build_vv_evidence.py`."
    )


def test_validation_cep_matches_fleet_yaml(evidence: Dict[str, Any]) -> None:
    drift: List[str] = []
    for rec in evidence["evidence_records"]:
        rocket_id = rec["rocket_id"]
        spec_path = SSOT_ROCKETS_DIR / rocket_id / "rocket_properties.yaml"
        with spec_path.open("r", encoding="utf-8") as fh:
            fleet = yaml.safe_load(fh)
        fleet_cep = float((fleet.get("validation", {}) or {}).get("reference_cep_m", -1))
        evidence_cep = float(rec["validation"]["reference_cep_m"])
        if abs(fleet_cep - evidence_cep) > 1e-9:
            drift.append(f"{rocket_id}: ssot={fleet_cep} evidence={evidence_cep}")
    assert not drift, (
        "AIAA evidence reference_cep_m drift vs "
        "web/public/data/rocket_models/*/rocket_properties.yaml:\n  "
        + "\n  ".join(drift)
    )


# ---------------------------------------------------------------------------
# Drift: evidence vs live test inventory
# ---------------------------------------------------------------------------


def test_global_inventory_within_drift_envelope(evidence: Dict[str, Any]) -> None:
    """Re-harvest the inventory live and compare to the cached values
    in the YAML. Hard-fail if the gap exceeds INVENTORY_DRIFT_PCT.
    """
    # Late import keeps `pytest --collect-only` cheap.
    sys.path.insert(0, str(ROOT))
    from tools.build_vv_evidence import (
        _count_files,
        _count_gtest_cases,
        _count_pytest_cases,
        _count_vitest_cases,
    )

    fresh = {
        "cpp_test_files": _count_files(ROOT / "core_cpp" / "tests", "test_*.cpp"),
        "cpp_test_cases": _count_gtest_cases(ROOT / "core_cpp" / "tests"),
        "py_test_files": _count_files(ROOT / "py_glue" / "tests", "test_*.py"),
        "py_test_cases": _count_pytest_cases(ROOT / "py_glue" / "tests"),
        "vitest_spec_files": _count_files(ROOT / "web" / "src", "*.spec.ts"),
        "vitest_test_cases": _count_vitest_cases(ROOT / "web" / "src"),
        "playwright_e2e_files": _count_files(ROOT / "web" / "e2e", "*.spec.ts"),
    }
    cached = evidence["global_inventory"]

    drift: List[str] = []
    for key, fresh_val in fresh.items():
        cached_val = cached.get(key, 0)
        if cached_val == 0:
            if fresh_val == 0:
                continue
            drift.append(f"{key}: cached=0 fresh={fresh_val}")
            continue
        pct = abs(fresh_val - cached_val) / cached_val * 100.0
        if pct > INVENTORY_DRIFT_PCT:
            drift.append(
                f"{key}: cached={cached_val} fresh={fresh_val} drift={pct:.1f}%"
            )
    assert not drift, (
        f"AIAA evidence test inventory drift > {INVENTORY_DRIFT_PCT}%:\n  "
        + "\n  ".join(drift)
        + "\n\nRe-run `python3 tools/build_vv_evidence.py`."
    )


def test_vv_plan_inventory_renderer_is_deterministic() -> None:
    from tools.build_vv_evidence import _render_vv_inventory

    inventory = {
        "cpp_test_files": 1,
        "cpp_test_cases": 2,
        "py_test_files": 3,
        "py_test_cases": 4,
        "vitest_spec_files": 5,
        "vitest_test_cases": 6,
        "playwright_e2e_files": 7,
    }
    first = _render_vv_inventory(inventory)
    assert first == _render_vv_inventory(dict(reversed(list(inventory.items()))))
    assert "| Web Vitest | 5 | 6 |" in first


def test_vv_plan_inventory_replacement_preserves_surrounding_prose() -> None:
    from tools.build_vv_evidence import _replace_vv_inventory

    old = "before\n<!-- BEGIN AUTO-GENERATED TEST INVENTORY -->\nold\n<!-- END AUTO-GENERATED TEST INVENTORY -->\nafter\n"
    block = "<!-- BEGIN AUTO-GENERATED TEST INVENTORY -->\nnew\n<!-- END AUTO-GENERATED TEST INVENTORY -->"
    assert _replace_vv_inventory(old, block) == f"before\n{block}\nafter\n"


def test_vv_plan_inventory_replacement_requires_markers() -> None:
    from tools.build_vv_evidence import _replace_vv_inventory

    with pytest.raises(ValueError, match="missing generated inventory markers"):
        _replace_vv_inventory("manual-only plan", "generated")


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------


def test_evidence_is_not_stale(evidence: Dict[str, Any]) -> None:
    raw = evidence.get("generated_utc", "")
    assert raw, "AIAA evidence is missing generated_utc"
    when = dt.datetime.fromisoformat(raw)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    now = dt.datetime.now(dt.timezone.utc)
    age_days = (now - when).total_seconds() / 86400.0
    assert age_days <= STALE_HARD_FAIL_DAYS, (
        f"AIAA evidence is {age_days:.0f} days old "
        f"(>= {STALE_HARD_FAIL_DAYS} day hard limit). Re-run "
        "`python3 tools/build_vv_evidence.py`."
    )


# ---------------------------------------------------------------------------
# Schema sanity
# ---------------------------------------------------------------------------


def test_top_level_schema_constants(evidence: Dict[str, Any]) -> None:
    assert evidence["schema"] == "jihad.standards.aiaa_g077"
    assert evidence["standard"] == "AIAA G-077-1998"
    assert evidence["schema_version"]


def test_provenance_hashes_every_generator_input(evidence: Dict[str, Any]) -> None:
    inputs = evidence["provenance"]["inputs"]
    assert set(inputs) == {
        "core_cpp/tests",
        "data/golden/fleet_v2/manifest.json",
        "py_glue/tests",
        "tools/build_vv_evidence.py",
        "web/e2e",
        "web/public/data/rocket_models",
        "web/src",
    }
    assert all(len(digest) == 64 for digest in inputs.values())


def test_each_record_has_four_evidence_blocks(evidence: Dict[str, Any]) -> None:
    required = {
        "code_verification",
        "solution_verification",
        "validation",
        "uncertainty_quantification",
    }
    for rec in evidence["evidence_records"]:
        present = set(rec.keys())
        missing = required - present
        assert not missing, (
            f"{rec.get('rocket_id', '<unknown>')} record is missing "
            f"AIAA G-077 evidence blocks: {missing}"
        )


def test_validation_drift_columns_are_finite(evidence: Dict[str, Any]) -> None:
    """Drift columns are informational today (strict ±15% deferred)
    but they must be numbers, not NaN / inf — the YAML serializer
    normally flushes inf/NaN as nulls or strings, so this guards
    against accidental shape mutation.
    """
    for rec in evidence["evidence_records"]:
        v = rec["validation"]
        for key in ("apogee_drift_pct", "range_drift_pct"):
            val = v[key]
            assert isinstance(val, (int, float)), (
                f"{rec['rocket_id']}.validation.{key} is not numeric: "
                f"{type(val).__name__}={val!r}"
            )
            assert val == val, f"{rec['rocket_id']}.validation.{key} is NaN"
            assert val != float("inf"), (
                f"{rec['rocket_id']}.validation.{key} is +inf"
            )


def test_check_mode_passes_against_committed_yaml() -> None:
    """The populator's --check mode must agree that the on-disk YAML
    is up-to-date when run against unchanged source-of-truth files.
    This is the contract the freshness test relies on.
    """
    sys.path.insert(0, str(ROOT))
    from tools.build_vv_evidence import build_evidence_yaml  # type: ignore

    fresh_payload = build_evidence_yaml()
    serialized = yaml.safe_dump(fresh_payload, sort_keys=False, allow_unicode=True)
    on_disk = EVIDENCE_PATH.read_text(encoding="utf-8")

    def _strip_volatile(text: str) -> str:
        return "\n".join(
            line
            for line in text.splitlines()
            if not line.lstrip().startswith(("generated_utc:", "git_sha:"))
        )

    assert _strip_volatile(serialized) == _strip_volatile(on_disk), (
        "Re-running `tools/build_vv_evidence.py` would change the YAML. "
        "Re-populate it (this is the gate that catches forgotten refreshes)."
    )
