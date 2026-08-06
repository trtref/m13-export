"""J-R3.10.6 — Compliance Dashboard endpoint surface.

Exposes the harvested standards-evidence YAMLs under
``docs/system/standards/`` as a stable JSON contract for the
``ComplianceDashboardView.vue`` heatmap (and any future cert-pack
exporters that need the same data without re-running the populator).

Endpoints (all read-only; no mutation):

* ``GET /api/compliance/standards``          — index of available
        evidence catalogs + freshness summary.
* ``GET /api/compliance/aiaa_g077``          — full AIAA G-077 evidence
        catalog as parsed JSON (the canonical artifact emitted by
        ``tools/build_vv_evidence.py``).
* ``GET /api/compliance/aiaa_g077/summary``  — compact per-rocket
        rollup with a 4-cell status grid (one cell per AIAA evidence
        block) — what the heatmap consumes.

The endpoints serve from disk on every request. The YAML is small
(< 1 KB per rocket × 10 rockets = ~10 KB serialised) so caching adds
no measurable win, and serving fresh ensures the heatmap reflects the
most recent ``build_vv_evidence.py`` run without a server restart.

@req SR-CMP-DASH-001
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml  # type: ignore[import]
from fastapi import APIRouter, HTTPException

from . import audit as _audit  # J-AUH Phase 5 — signing-mode aggregator reads the chain.

router = APIRouter(prefix="/api/compliance", tags=["compliance"])

# Resolve project root from this file (py_glue/m13_py/server/) regardless
# of where the server is launched from.
_ROOT = Path(__file__).resolve().parents[3]
_STANDARDS_DIR = _ROOT / "docs" / "system" / "standards"
_AIAA_PATH = _STANDARDS_DIR / "aiaa_g077_vv_evidence.yaml"
_DO178C_PATH = _STANDARDS_DIR / "do178c_dal_mapping.yaml"
_MILSTD882E_PATH = _STANDARDS_DIR / "milstd882e_hazard_log.yaml"
_STANAG4404_PATH = _STANDARDS_DIR / "stanag_4404_munitions_safety.yaml"

# The four AIAA G-077 evidence block names, in the canonical render
# order used by the heatmap and the populator schema.
_EVIDENCE_BLOCKS = (
    "code_verification",
    "solution_verification",
    "validation",
    "uncertainty_quantification",
)

# DO-178C DAL order (descending rigour) — locked so the heatmap rows
# render in the canonical A → D direction.
_DO178C_DALS = ("A", "B", "C", "D")

# MIL-STD-882E §4.3.3 Table III severity order (descending) — locked
# so the hazard-log heatmap rows render Catastrophic → Negligible.
_MILSTD882E_SEVERITIES = ("I", "II", "III", "IV")

# STANAG 4404 rule-family order — locked so the heatmap families
# render in the canonical Design → RT → FT → SR direction.
_STANAG4404_FAMILIES = ("DM", "RT", "FT", "SR")


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def _load_aiaa_yaml() -> Dict[str, Any]:
    if not _AIAA_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                f"AIAA G-077 evidence catalog missing at "
                f"{_AIAA_PATH.relative_to(_ROOT)}. Run "
                "`python3 tools/build_vv_evidence.py` to populate."
            ),
        )
    try:
        with _AIAA_PATH.open("r", encoding="utf-8") as fh:
            payload = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:  # pragma: no cover — defence in depth
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse AIAA evidence YAML: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=500, detail="AIAA evidence YAML did not parse to a dict",
        )
    return payload


# ---------------------------------------------------------------------------
# Status classification — single source of truth
# ---------------------------------------------------------------------------


def _block_status(block_name: str, block: Dict[str, Any]) -> Dict[str, Any]:
    """Classify one AIAA evidence block as ``closed | partial | deferred``
    with a short human reason. The UI consumes only the classified
    payload, not the raw block, so the heatmap colour mapping lives
    here in one place (not duplicated in TS).

    * ``closed`` = the block has hard evidence (SHA pin, citation,
      test counts) with nothing material deferred.
    * ``partial`` = the block has hard evidence + one or more
      deferred sub-claims (Richardson order, coverage %, strict CEP).
    * ``deferred`` = the block is structurally a placeholder
      (uncertainty quantification today — Monte Carlo lives in R4.0).
    """
    deferred_keys: List[str] = []
    closed_keys: List[str] = []

    if block_name == "code_verification":
        # cpp + py + vitest + e2e counts are the evidence; coverage %
        # is the deferred sub-claim.
        for key in (
            "cpp_unit_test_cases",
            "py_test_cases",
            "vitest_test_cases",
            "playwright_e2e_files",
        ):
            if isinstance(block.get(key), int) and block[key] > 0:
                closed_keys.append(key)
        if block.get("coverage_pct") is None:
            deferred_keys.append("coverage_pct")

    elif block_name == "solution_verification":
        if block.get("deterministic_sha256"):
            closed_keys.append("deterministic_sha256")
        if block.get("row_count"):
            closed_keys.append("row_count")
        if block.get("richardson_order") is None:
            deferred_keys.append("richardson_order")

    elif block_name == "validation":
        # The literature CEP citation is the closed claim. The strict
        # ±15 % envelope is the deferred sub-claim (export-controlled
        # aero blocks real-CEP simulation).
        if block.get("reference_cep_m") is not None:
            closed_keys.append("reference_cep_m")
        if block.get("reference_source"):
            closed_keys.append("reference_source")
        status_field = block.get("strict_15pct_status", "")
        if status_field == "deferred_to_R3.13c":
            deferred_keys.append("strict_15pct_envelope_pass")

    elif block_name == "uncertainty_quantification":
        # The synthetic dispersion test is the closed anchor.
        # Monte Carlo is the deferred body of the claim — and it is
        # the only sub-claim of substance — so this block as a whole
        # is "deferred" today.
        if block.get("synthetic_dispersion_test"):
            closed_keys.append("synthetic_dispersion_test")
        if block.get("monte_carlo_n") is None:
            deferred_keys.append("monte_carlo_n")

    # Classify:
    if deferred_keys and not closed_keys:
        status = "deferred"
    elif deferred_keys:
        status = "partial"
    elif closed_keys:
        status = "closed"
    else:
        # Defensive: a block with nothing populated at all.
        status = "deferred"

    return {
        "status": status,
        "closed_claims": closed_keys,
        "deferred_claims": deferred_keys,
    }


def _summarize_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Per-rocket summary: id, scenario, family, capabilities, plus the
    four classified evidence blocks for the heatmap.
    """
    blocks: Dict[str, Dict[str, Any]] = {}
    for block_name in _EVIDENCE_BLOCKS:
        block = rec.get(block_name, {}) or {}
        blocks[block_name] = _block_status(block_name, block)

    validation = rec.get("validation", {}) or {}
    return {
        "id": rec.get("id", ""),
        "rocket_id": rec.get("rocket_id", ""),
        "scenario_id": rec.get("scenario_id", ""),
        "display_name": rec.get("display_name", ""),
        "family": rec.get("family", ""),
        "capabilities": rec.get("capabilities", {}) or {},
        "blocks": blocks,
        "validation_snapshot": {
            "reference_cep_m": validation.get("reference_cep_m"),
            "reference_source": validation.get("reference_source"),
            "achieved_apogee_km": validation.get("achieved_apogee_km"),
            "achieved_range_km": validation.get("achieved_range_km"),
            "apogee_drift_pct": validation.get("apogee_drift_pct"),
            "range_drift_pct": validation.get("range_drift_pct"),
        },
    }


# ---------------------------------------------------------------------------
# DO-178C loader + classifier (J-R3.10.1)
# ---------------------------------------------------------------------------


def _load_do178c_yaml() -> Dict[str, Any]:
    if not _DO178C_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                f"DO-178C DAL mapping missing at "
                f"{_DO178C_PATH.relative_to(_ROOT)}. Run "
                "`python3 tools/build_do178c_mapping.py` to populate."
            ),
        )
    try:
        with _DO178C_PATH.open("r", encoding="utf-8") as fh:
            payload = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:  # pragma: no cover — defence in depth
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse DO-178C YAML: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=500, detail="DO-178C YAML did not parse to a dict",
        )
    return payload


def _do178c_dal_classification(row: Dict[str, Any]) -> Dict[str, Any]:
    """Classify a per-DAL bucket as ``closed | partial | deferred``.

    The rules are deliberately conservative — the catalog is the
    evidence, the classification is the headline a reviewer reads
    first. A DAL bucket is:

    * ``closed``     — component coverage ≥ 95 % AND ≥ 90 % of SRs
      have a ``verification: test`` (the rest may be review /
      analysis).
    * ``partial``    — component coverage ≥ 70 % OR test verification
      ≥ 70 %. The bucket has evidence but does not meet the gate.
    * ``deferred``   — neither threshold met. The bucket needs work
      before a DAL-A reviewer can sign off.

    The thresholds live here in one place so a future tightening
    (e.g. MCDC requirement at DAL A) is a one-line change. Today's
    output: DAL D ``closed``, DAL B + C ``partial`` (component
    coverage 93 % and 86 % respectively, test linking sub-10 %),
    DAL A ``partial`` (component coverage 70 %, test linking 2 %).
    """
    sr_count = int(row.get("sr_count", 0) or 0)
    if sr_count == 0:
        return {
            "status": "deferred",
            "closed_claims": [],
            "deferred_claims": ["empty_bucket"],
        }
    component_pct = float(row.get("component_coverage_pct", 0.0) or 0.0)
    test_lvl_count = int(
        (row.get("verification_breakdown", {}) or {}).get("test", 0) or 0
    )
    test_pct = round((test_lvl_count / sr_count) * 100.0, 1)
    dal = row.get("dal", "")

    closed_claims: List[str] = []
    deferred_claims: List[str] = []

    # DO-178C DAL D relaxation: DAL D requires only documented
    # requirements + verification of those requirements (Table A-3 +
    # A-6 only). Code-level component traceability is NOT a DAL D
    # objective, and any declared verification method counts (test /
    # review / analysis / demonstration) — DO-178C §6.3 lists all
    # four as valid for DAL D. So we count "any non-empty
    # verification:" at DAL D rather than restricting to "test".
    if dal == "D":
        breakdown = row.get("verification_breakdown", {}) or {}
        any_verif_count = sum(
            v for k, v in breakdown.items() if isinstance(v, int)
        )
        any_verif_pct = round((any_verif_count / sr_count) * 100.0, 1) if sr_count else 0.0
        if any_verif_pct >= 70.0:
            closed_claims.append("any_verification_ge_70pct_dal_d")
        else:
            deferred_claims.append("any_verification_lt_70pct_dal_d")
        # Surface the missing component pointers as informational —
        # not a deferred claim — so a reviewer can still see the gap.
        if component_pct < 70.0:
            closed_claims.append("dal_d_component_traceability_optional")
    else:
        if component_pct >= 95.0:
            closed_claims.append("component_coverage_ge_95pct")
        elif component_pct >= 70.0:
            closed_claims.append("component_coverage_ge_70pct")
            deferred_claims.append("component_coverage_lt_95pct")
        else:
            deferred_claims.append("component_coverage_lt_70pct")

        if test_pct >= 90.0:
            closed_claims.append("test_verification_ge_90pct")
        elif test_pct >= 70.0:
            closed_claims.append("test_verification_ge_70pct")
            deferred_claims.append("test_verification_lt_90pct")
        else:
            deferred_claims.append("test_verification_lt_70pct")

    # MCDC + decision coverage are DAL-A specific and always deferred
    # until the gcov/llvm-cov pipeline lands (J-R3.10.6 dashboard +
    # follow-up work).
    if dal == "A":
        deferred_claims.append("mcdc_dal_a_reviewer")

    if deferred_claims and not closed_claims:
        status = "deferred"
    elif deferred_claims:
        status = "partial"
    else:
        status = "closed"

    return {
        "status": status,
        "closed_claims": closed_claims,
        "deferred_claims": deferred_claims,
        "test_verification_pct": test_pct,
        "component_coverage_pct": component_pct,
    }


def _do178c_summarize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compact rollup the heatmap consumes. Per-DAL classification
    + per-objective rollup + freshness chip + global SR count.
    """
    dal_rows = payload.get("dal_rows", []) or []
    classified_rows: List[Dict[str, Any]] = []
    status_totals: Dict[str, int] = {"closed": 0, "partial": 0, "deferred": 0}
    for row in dal_rows:
        cls = _do178c_dal_classification(row)
        merged = {**row, "classification": cls}
        classified_rows.append(merged)
        status_totals[cls["status"]] = status_totals.get(cls["status"], 0) + 1

    objectives = payload.get("objectives", []) or []
    objective_status_totals: Dict[str, int] = {}
    for obj in objectives:
        s = obj.get("status", "unknown")
        objective_status_totals[s] = objective_status_totals.get(s, 0) + 1

    return {
        "standard": payload.get("standard", "RTCA DO-178C / EUROCAE ED-12C"),
        "standard_title": payload.get("standard_title", ""),
        "sr_count_total": payload.get("sr_count_total", 0),
        "dal_order": list(_DO178C_DALS),
        "dal_rows": classified_rows,
        "dal_status_totals": status_totals,
        "objectives": objectives,
        "objective_status_totals": objective_status_totals,
        "objective_rollup_by_dal": payload.get("objective_rollup_by_dal", {}),
        "inherited_test_inventory": payload.get("inherited_test_inventory", {}),
        "freshness": _freshness(payload),
        "rule_1_audit_status": payload.get("rule_1_audit_status", ""),
        "dependencies": payload.get("dependencies", {}),
    }


def _load_milstd882e_yaml() -> Dict[str, Any]:
    """Read the MIL-STD-882E hazard log from disk and parse.

    Same on-disk contract as the DO-178C catalog: a 503 with a
    populator-fix hint is returned if the YAML has not been generated
    yet.  Callers MUST handle the exception (FastAPI converts to a
    JSON error response).
    """
    if not _MILSTD882E_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                f"MIL-STD-882E hazard log missing at "
                f"{_MILSTD882E_PATH.relative_to(_ROOT)}. Run "
                "`python3 tools/build_milstd882e_mapping.py` to populate."
            ),
        )
    try:
        with _MILSTD882E_PATH.open("r", encoding="utf-8") as fh:
            payload = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:  # pragma: no cover
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse MIL-STD-882E hazard log YAML: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=500,
            detail="MIL-STD-882E hazard log YAML root is not a mapping.",
        )
    return payload


def _milstd882e_summarize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compact rollup for the hazard-log heatmap.

    SHAPE notes for the UI consumer:

    * ``severity_rows[]`` — one row per Category I/II/III/IV with
      ``hazard_count``, ``mitigated_count``, ``unmitigated_count``,
      ``categories`` breakdown, ``status`` (closed / partial /
      deferred_milstd_safety_officer / no_hazards), and
      ``closed_claims`` + ``deferred_claims`` lists (same shape as
      the AIAA per-block classification used by ComplianceDashboard).
    * ``risk_rollup`` — conservative HIGH/SERIOUS/MEDIUM/LOW counts
      per §4.3.5 Table V (probabilities unrated today → conservative
      default per `risk_level_for`).
    * ``severity_status_totals`` — strip totals.
    * ``hazard_count_total`` — global gate for the freshness chip.
    """
    severity_rows = payload.get("severity_rows", []) or []
    severity_status_totals: Dict[str, int] = {}
    for row in severity_rows:
        s = row.get("status", "unknown")
        severity_status_totals[s] = severity_status_totals.get(s, 0) + 1

    return {
        "standard": payload.get("standard", "MIL-STD-882E"),
        "standard_title": payload.get("standard_title", ""),
        "hazard_count_total": payload.get("hazard_count_total", 0),
        "severity_order": list(_MILSTD882E_SEVERITIES),
        "severity_rows": severity_rows,
        "severity_status_totals": severity_status_totals,
        "risk_rollup": payload.get("risk_rollup", {}),
        "inherited_test_inventory": payload.get("inherited_test_inventory", {}),
        "freshness": _freshness(payload),
        "dependencies": payload.get("dependencies", {}),
    }


# ---------------------------------------------------------------------------
# STANAG 4404 loader + classifier (J-R3.10.4)
# ---------------------------------------------------------------------------


def _load_stanag4404_yaml() -> Dict[str, Any]:
    """Read the STANAG 4404 munitions-safety schema from disk and parse.

    Same on-disk contract as the DO-178C / MIL-STD-882E catalogs: a
    503 with a populator-fix hint is returned if the YAML has not been
    generated yet. Callers MUST handle the exception (FastAPI converts
    to a JSON error response).
    """
    if not _STANAG4404_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail=(
                f"STANAG 4404 schema missing at "
                f"{_STANAG4404_PATH.relative_to(_ROOT)}. Run "
                "`python3 tools/build_stanag_4404_mapping.py` to populate."
            ),
        )
    try:
        with _STANAG4404_PATH.open("r", encoding="utf-8") as fh:
            payload = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:  # pragma: no cover
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse STANAG 4404 YAML: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=500,
            detail="STANAG 4404 YAML root is not a mapping.",
        )
    return payload


def _stanag4404_summarize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compact rollup for the STANAG 4404 dashboard tab.

    SHAPE notes for the UI consumer:

    * ``family_rows[]`` — one row per rule family (DM/RT/FT/SR) with
      ``rule_count``, ``status_counts``, and ``family_status``.
    * ``rule_records[]`` — every rule with its compliance status, DAL,
      and per-SR evidence rollup (counts only — the heatmap doesn't
      need to render every individual file path; the full catalog
      endpoint /api/compliance/stanag4404 carries the file lists).
    * ``status_counts`` — global rollup the strip totals consume.
    * ``coverage_totals`` — SR-pair counts (with/without code/test).
    """
    rule_records = payload.get("rule_records", []) or []

    # Trim the per-record payload to what the heatmap needs. We strip
    # the per-SR file lists (kept in /api/compliance/stanag4404 only)
    # to keep this surface < 30 KB.
    trimmed: List[Dict[str, Any]] = []
    for r in rule_records:
        trimmed.append({
            "id":          r.get("id"),
            "family":      r.get("family"),
            "family_name": r.get("family_name"),
            "clause":      r.get("clause"),
            "title":       r.get("title"),
            "principle":   r.get("principle"),
            "dal":         r.get("dal"),
            "compliance":  r.get("compliance"),
            "compliance_hint": r.get("compliance_hint"),
            "sr_total":    (r.get("coverage", {}) or {}).get("sr_total", 0),
            "sr_with_code": (r.get("coverage", {}) or {}).get("sr_with_code", 0),
            "sr_with_test": (r.get("coverage", {}) or {}).get("sr_with_test", 0),
            "srs":         r.get("srs", []),
            "notes":       r.get("notes"),
        })

    return {
        "standard":         payload.get("standard", "STANAG-4404"),
        "standard_title":   payload.get("standard_title", ""),
        "restricted_distribution_note": payload.get(
            "restricted_distribution_note", "",
        ),
        "rule_count_total": payload.get("rule_count_total", 0),
        "family_order":     list(_STANAG4404_FAMILIES),
        "family_rows":      payload.get("family_rows", []),
        "status_counts":    payload.get("status_counts", {}),
        "coverage_totals":  payload.get("coverage_totals", {}),
        "rule_records":     trimmed,
        "freshness":        _freshness(payload),
        "dependencies":     payload.get("dependencies", {}),
    }


def _freshness(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compute age + soft/hard staleness for the freshness chip."""
    raw = payload.get("generated_utc", "")
    if not raw:
        return {"generated_utc": None, "age_days": None, "stale": True}
    try:
        when = dt.datetime.fromisoformat(raw)
    except ValueError:
        return {"generated_utc": raw, "age_days": None, "stale": True}
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    age_days = (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 86400.0
    return {
        "generated_utc": raw,
        "age_days": round(age_days, 2),
        "stale_soft": age_days > 60.0,
        "stale_hard": age_days > 90.0,
        "stale": age_days > 90.0,
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/standards")
def list_standards() -> Dict[str, Any]:
    """Index of available compliance evidence catalogs.

    All three in-scope compliance standards are now available:
    AIAA G-077 (V&V evidence) + DO-178C (DAL mapping) +
    MIL-STD-882E (hazard log). The pending list is empty — ECSS-E-ST-40C
    (space-launch) and SAE ARP4754A (civil airworthiness) were both
    removed from the JIHAD roadmap 2026-05-11 as out-of-scope for
    tactical-aerospace DoD/FAA path.
    """
    available: List[Dict[str, Any]] = []
    if _AIAA_PATH.exists():
        payload = _load_aiaa_yaml()
        available.append(
            {
                "standard": payload.get("standard", "AIAA G-077-1998"),
                "endpoint": "/api/compliance/aiaa_g077",
                "summary_endpoint": "/api/compliance/aiaa_g077/summary",
                "schema_version": payload.get("schema_version", "unknown"),
                "fleet_count": payload.get("fleet_count", 0),
                "freshness": _freshness(payload),
                "status": "available",
            }
        )
    else:
        available.append(
            {
                "standard": "AIAA G-077-1998",
                "endpoint": "/api/compliance/aiaa_g077",
                "status": "missing",
                "fix": "python3 tools/build_vv_evidence.py",
            }
        )
    # DO-178C — moved pending → available 2026-05-11 (J-R3.10.1).
    if _DO178C_PATH.exists():
        do_payload = _load_do178c_yaml()
        available.append(
            {
                "standard": do_payload.get("standard", "RTCA DO-178C / EUROCAE ED-12C"),
                "endpoint": "/api/compliance/do178c",
                "summary_endpoint": "/api/compliance/do178c/summary",
                "schema_version": do_payload.get("schema_version", "unknown"),
                "sr_count": do_payload.get("sr_count_total", 0),
                "freshness": _freshness(do_payload),
                "status": "available",
                "dal_a_reviewer_required": True,
            }
        )
    else:
        available.append(
            {
                "standard": "RTCA DO-178C / EUROCAE ED-12C",
                "endpoint": "/api/compliance/do178c",
                "status": "missing",
                "fix": "python3 tools/build_do178c_mapping.py",
            }
        )
    # MIL-STD-882E — moved pending → available 2026-05-11 (J-R3.10.2).
    if _MILSTD882E_PATH.exists():
        ms_payload = _load_milstd882e_yaml()
        available.append(
            {
                "standard": ms_payload.get("standard", "MIL-STD-882E"),
                "endpoint": "/api/compliance/milstd882e",
                "summary_endpoint": "/api/compliance/milstd882e/summary",
                "schema_version": ms_payload.get("schema_version", "unknown"),
                "hazard_count": ms_payload.get("hazard_count_total", 0),
                "freshness": _freshness(ms_payload),
                "status": "available",
                "mil_std_safety_officer_required": True,
            }
        )
    else:
        available.append(
            {
                "standard": "MIL-STD-882E",
                "endpoint": "/api/compliance/milstd882e",
                "status": "missing",
                "fix": "python3 tools/build_milstd882e_mapping.py",
            }
        )
    # STANAG 4404 — moved pending → available 2026-05-18 (J-R3.10.4).
    if _STANAG4404_PATH.exists():
        st_payload = _load_stanag4404_yaml()
        available.append(
            {
                "standard": st_payload.get("standard", "STANAG-4404"),
                "endpoint": "/api/compliance/stanag4404",
                "summary_endpoint": "/api/compliance/stanag4404/summary",
                "schema_version": st_payload.get("schema_version", "unknown"),
                "rule_count": st_payload.get("rule_count_total", 0),
                "freshness": _freshness(st_payload),
                "status": "available",
                "nato_restricted_distribution": True,
            }
        )
    else:
        available.append(
            {
                "standard": "STANAG-4404",
                "endpoint": "/api/compliance/stanag4404",
                "status": "missing",
                "fix": "python3 tools/build_stanag_4404_mapping.py",
            }
        )
    # Empty pending list — SAE ARP4754A + ECSS-E-ST-40C both removed
    # from the roadmap 2026-05-11 as out-of-scope for JIHAD's
    # tactical-aerospace DoD/FAA certification path.
    pending: List[Dict[str, Any]] = []
    return {"available": available, "pending": pending}


@router.get("/aiaa_g077")
def get_aiaa_g077() -> Dict[str, Any]:
    """Return the AIAA G-077 evidence catalog verbatim (parsed YAML)."""
    return _load_aiaa_yaml()


@router.get("/aiaa_g077/summary")
def get_aiaa_g077_summary() -> Dict[str, Any]:
    """Compact per-rocket rollup for the dashboard heatmap.

    Each rocket has a ``blocks`` mapping of ``{block_name: {status,
    closed_claims, deferred_claims}}`` plus a ``validation_snapshot``
    for the row-detail panel. The frontend uses ``blocks[*].status``
    for the colour mapping and ``deferred_claims`` for the bottom-of-
    row "what is TBD" chips.
    """
    payload = _load_aiaa_yaml()
    records = payload.get("evidence_records", []) or []
    summaries = [_summarize_record(r) for r in records]

    # Aggregate counts for the header strip.
    totals: Dict[str, int] = {"closed": 0, "partial": 0, "deferred": 0}
    for s in summaries:
        for block in s["blocks"].values():
            totals[block["status"]] = totals.get(block["status"], 0) + 1

    return {
        "standard": payload.get("standard", "AIAA G-077-1998"),
        "standard_title": payload.get("standard_title", ""),
        "fleet_count": len(summaries),
        "block_names": list(_EVIDENCE_BLOCKS),
        "block_status_totals": totals,
        "global_inventory": payload.get("global_inventory", {}),
        "freshness": _freshness(payload),
        "rule_1_audit_status": payload.get("rule_1_audit_status", ""),
        # J-ENV-MSIS Phase 5G — environment-model evidence entries (Rule #95
        # climatology_msis / standard_isa badges). [] for a pre-5G catalog.
        "environment_models": payload.get("environment_models", []),
        "summaries": summaries,
    }


# ---------------------------------------------------------------------------
# DO-178C endpoints (J-R3.10.1)
# ---------------------------------------------------------------------------


@router.get("/do178c")
def get_do178c() -> Dict[str, Any]:
    """Return the DO-178C DAL mapping catalog verbatim (parsed YAML).

    Per-SR records included — payload is ~30 KB for the 385-SR fleet.
    Callers that only need the headline counts should hit
    ``/api/compliance/do178c/summary`` instead.
    """
    return _load_do178c_yaml()


@router.get("/do178c/summary")
def get_do178c_summary() -> Dict[str, Any]:
    """Compact rollup for the DO-178C heatmap.

    Returns a per-DAL row (A/B/C/D) with classification + counts,
    a per-objective table with status totals, and the freshness chip.
    SHAPE notes for the UI consumer:

    * ``dal_rows[]`` — per-DAL row, each with the harvested counts
      plus a ``classification: {status, closed_claims[],
      deferred_claims[], test_verification_pct, component_coverage_pct}``.
    * ``objectives[]`` — DO-178C Annex A objective table rows with
      ``status: closed | partial | deferred_dal_a_reviewer``. Each
      row carries ``mandatory_dals[]`` so the heatmap can render a
      DAL × objective grid.
    * ``objective_rollup_by_dal`` — per-DAL counts of objective
      statuses, suitable for the strip totals.
    """
    payload = _load_do178c_yaml()
    return _do178c_summarize(payload)


# ---------------------------------------------------------------------------
# MIL-STD-882E endpoints (J-R3.10.2)
# ---------------------------------------------------------------------------

@router.get("/milstd882e")
def get_milstd882e() -> Dict[str, Any]:
    """Return the MIL-STD-882E hazard log catalog verbatim (parsed YAML).

    Per-hazard records included — payload is ~15 KB for the 44-fault
    fleet. Callers that only need the headline counts should hit
    ``/api/compliance/milstd882e/summary`` instead.
    """
    return _load_milstd882e_yaml()


@router.get("/milstd882e/summary")
def get_milstd882e_summary() -> Dict[str, Any]:
    """Compact rollup for the MIL-STD-882E hazard-log heatmap.

    Returns a per-severity-category row (I/II/III/IV) with hazard
    counts + mitigation roll-up + categories breakdown, plus a
    per-risk-level rollup (HIGH / SERIOUS / MEDIUM / LOW) per
    §4.3.5 Table V Risk Assessment Matrix.
    """
    payload = _load_milstd882e_yaml()
    return _milstd882e_summarize(payload)


# ---------------------------------------------------------------------------
# STANAG 4404 endpoints (J-R3.10.4)
# @req SR-CMP-STANAG4404-001, SR-CMP-STANAG4404-002
# ---------------------------------------------------------------------------

@router.get("/stanag4404")
def get_stanag4404() -> Dict[str, Any]:
    """Return the STANAG 4404 munitions-safety schema verbatim (parsed YAML).

    Per-rule records included with full code + test file lists —
    payload is ~30 KB for the 28-rule fleet. Callers that only need
    the headline counts should hit ``/api/compliance/stanag4404/summary``
    instead.

    The full STANAG 4404 rule text is NATO-restricted distribution
    and is rendered as a placeholder; the JIHAD-side mapping
    (SR linkage + code/test traces) is the value of this catalog.
    """
    return _load_stanag4404_yaml()


@router.get("/stanag4404/summary")
def get_stanag4404_summary() -> Dict[str, Any]:
    """Compact rollup for the STANAG 4404 dashboard tab.

    Returns per-rule-family rows (DM/RT/FT/SR) with status counts +
    family-level rollup status, plus the per-rule trim suitable for
    a heatmap (no per-SR file-lists — those live in /stanag4404).
    """
    payload = _load_stanag4404_yaml()
    return _stanag4404_summarize(payload)


# ---------------------------------------------------------------------------
# Tier 1.9 — Test Traceability Matrix endpoints
# @req SR-TRACEABILITY-001
# ---------------------------------------------------------------------------

_TRACEABILITY_PATH = _ROOT / "docs" / "system" / "traceability_matrix.yaml"


def _load_traceability_yaml() -> Dict[str, Any]:
    """Return the parsed traceability_matrix.yaml. Builds it on the fly
    if missing — keeps the endpoint usable without a separate cron."""
    if not _TRACEABILITY_PATH.is_file():
        # Lazy build — call the tool once.
        import subprocess
        import sys as _sys
        tool = _ROOT / "tools" / "build_traceability_matrix.py"
        if tool.is_file():
            subprocess.run(
                [_sys.executable, str(tool), "--write", "--format", "yaml"],
                check=False,
                cwd=_ROOT,
                capture_output=True,
                timeout=120,
            )
    if not _TRACEABILITY_PATH.is_file():
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "traceability-matrix-unavailable",
                "hint": "Run `python3 tools/build_traceability_matrix.py --write` "
                        "to populate docs/system/traceability_matrix.yaml.",
            },
        )
    with _TRACEABILITY_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _traceability_summarize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compact rollup for the Vue dashboard.

    Returns:
      - status_totals  → {traced, orphan, test_missing, component_missing}
      - dal_status_grid → 4×4 matrix (DAL × status) for the heatmap
      - top_gaps        → top 20 highest-severity gaps
      - orphan_refs     → @req tags pointing at non-existent SRs
      - freshness       → file mtime (ISO-8601)
      - traced_pct      → 0..100, % of SRs in `traced` state
    """
    summary = payload.get("summary", {})
    rows: List[Dict[str, Any]] = payload.get("rows", [])

    total = summary.get("total_srs", len(rows))
    by_status = summary.get("by_status", {})
    traced = by_status.get("traced", 0)
    traced_pct = round((traced / total) * 100, 1) if total else 0.0

    # Build the DAL × status grid (DAL rows, status cols).
    statuses = ["traced", "test_missing", "component_missing", "orphan"]
    dals = ["A", "B", "C", "D"]
    grid: Dict[str, Dict[str, int]] = {d: {s: 0 for s in statuses} for d in dals}
    for r in rows:
        d = r.get("dal", "C")
        s = r.get("status", "orphan")
        if d in grid and s in grid[d]:
            grid[d][s] += 1

    # Top gaps — sorted by severity descending.
    sorted_rows = sorted(
        (r for r in rows if r.get("status") != "traced"),
        key=lambda r: -int(r.get("severity_score", 0)),
    )
    top_gaps = [
        {
            "id":            r["id"],
            "dal":           r.get("dal", ""),
            "status":        r.get("status", ""),
            "severity":      r.get("severity_score", 0),
            "category":      r.get("category", ""),
            "test_actual":   r.get("test_file_actual", []),
            "component_actual": r.get("component_actual", []),
        }
        for r in sorted_rows[:20]
    ]

    try:
        mtime = dt.datetime.fromtimestamp(
            _TRACEABILITY_PATH.stat().st_mtime,
            tz=dt.timezone.utc,
        ).isoformat()
    except OSError:
        mtime = ""

    return {
        "schema_version":  "jihad.traceability-matrix.v1",
        "total_srs":       total,
        "traced_pct":      traced_pct,
        "status_totals":   by_status,
        "dal_status_grid": grid,
        "top_gaps":        top_gaps,
        "orphan_refs":     summary.get("orphan_refs", []),
        "freshness":       mtime,
    }


@router.get("/traceability")
def get_traceability() -> Dict[str, Any]:
    """Return the full traceability matrix as parsed JSON.

    Useful for cert-pack exporters / DO-178C reviewers who need the
    raw row list. Payload is ~150 KB for the 400-SR fleet — UI heatmap
    consumers should prefer ``/api/compliance/traceability/summary``.
    """
    return _load_traceability_yaml()


@router.get("/traceability/summary")
def get_traceability_summary() -> Dict[str, Any]:
    """Compact rollup for the Vue traceability dashboard.

    UI shape:
      - status_totals    → headline ribbon (traced, orphan, ...)
      - dal_status_grid  → DAL × status heatmap
      - top_gaps         → top-20 severity-sorted gap rows
      - orphan_refs      → typo'd @req tags pointing at no-such-SR
      - traced_pct       → single % gauge
    """
    payload = _load_traceability_yaml()
    return _traceability_summarize(payload)


# ---------------------------------------------------------------------------
# J-AUH Phase 5 (2026-06-21) — Signing-mode timeline.
#
# Surfaces the three calibration-signing modes from the audit chain so the
# Compliance Dashboard can show the operator which CAL records were signed
# by the server (green = the only post-Phase-4 path), by an approved
# offline signer (yellow = the deferred ``/upload-presigned`` path; needs
# fingerprint allow-list approval), or by a legacy client-supplied
# signature (red = pre-Phase-4 ``ed25519_provided`` rows; UNREACHABLE in
# new traffic — the field was removed from the request schema).
#
# The aggregator walks both ``stageId="hardware"`` and
# ``stageId="calibration"`` rows because pre-J-CWE the calibration flash
# could be recorded under either stage; both surfaces emit
# ``signature_mode=<value>`` into the audit-row notes string (the same
# notes-string-encoding precedent J-HSH Phase 1 set for ``source`` and
# J-AUH Phase 3 extended for ``ip=``). When the audit-row schema gains
# a dedicated column (folded into J-HSH Phase 5), this regex parser is
# replaced by a direct attribute read — no consumer-side change.
# ---------------------------------------------------------------------------

# Map every signature_mode produced by `build_calibration_record_bytes`
# to its dashboard category. Order = legend order in the widget; the
# `bucket` ordering in `_SIGNING_MODE_CATEGORIES` matches it.
_SIGNING_MODE_CATEGORIES: Dict[str, str] = {
    # Phase 4 (current path): server-side Ed25519 signature.
    "server_ed25519":                "green",
    # Phase 5 (deferred): air-gapped offline signer uploads via
    # `/api/calibration/upload-presigned`. Yellow until the fingerprint
    # matches the compliance-dashboard approved-signer allow-list.
    "ed25519_provided_via_upload":   "yellow",
    # Pre-Phase-4 legacy: client supplied the signature directly. Phase 4
    # removed the field from the request schema — but historical rows can
    # still be in the audit chain. RED so the operator can spot them.
    "ed25519_provided":              "red",
    # Compatibility: very early rows (R3.5 prototype) used a "none" mode
    # while the signing key was being provisioned. Treated as RED so it
    # surfaces as something the operator must reconcile.
    "none":                          "red",
}

_SIGNATURE_MODE_NOTES_RE = re.compile(r"signature_mode=([A-Za-z0-9_]+)")


def _signing_mode_from_notes(notes: Optional[str]) -> Optional[str]:
    """Extract the ``signature_mode=...`` token from an audit-row notes string.

    Returns the literal mode (e.g. ``"server_ed25519"``) or ``None`` if the
    row is not a calibration-flash row (`signature_mode` is only emitted by
    `_audit_cal_flash`). The regex tolerates surrounding whitespace and the
    J-AUH Phase 3 ``ip=...`` prefix.
    """
    if not notes:
        return None
    match = _SIGNATURE_MODE_NOTES_RE.search(notes)
    return match.group(1) if match else None


def _signing_mode_summary_from_entries(entries: List[Any]) -> Dict[str, Any]:
    """Build the signing-mode summary from an iterable of audit entries.

    Pulled out of the endpoint handler so unit tests can drive it with a
    handcrafted list — avoids the FastAPI TestClient boot cost when the
    only thing under test is the bucket math.
    """
    by_bucket: Counter[str] = Counter()
    by_mode: Counter[str] = Counter()
    timeline: List[Dict[str, Any]] = []
    unknown_modes: set[str] = set()

    for entry in entries:
        notes = getattr(entry, "notes", None)
        mode = _signing_mode_from_notes(notes)
        if mode is None:
            continue
        by_mode[mode] += 1
        bucket = _SIGNING_MODE_CATEGORIES.get(mode)
        if bucket is None:
            unknown_modes.add(mode)
            # Default unknown modes to RED — surfaces an
            # operator-actionable "what is this?" rather than silently
            # bucketing it as green.
            bucket = "red"
        by_bucket[bucket] += 1
        timeline.append({
            "audit_id":   getattr(entry, "id", None),
            "ts":         getattr(entry, "ts", None),
            "actor":      getattr(entry, "actor", None),
            "page":       getattr(entry, "pageNumber", None),
            "summary":    getattr(entry, "summary", None),
            "mode":       mode,
            "bucket":     bucket,
        })

    return {
        "totals": {
            "green":  by_bucket.get("green", 0),
            "yellow": by_bucket.get("yellow", 0),
            "red":    by_bucket.get("red", 0),
        },
        "by_mode": dict(by_mode),
        "unknown_modes": sorted(unknown_modes),
        # Newest-first; the dashboard widget renders a vertical timeline
        # and expects the latest event at the top, matching the rest of
        # the audit surfaces.
        "timeline": list(reversed(timeline)),
        "total_signed_rows": sum(by_bucket.values()),
    }


def _collect_signing_mode_entries() -> List[Any]:
    """Walk the audit chain for every row that could carry a signature_mode.

    Both ``stageId="hardware"`` and ``stageId="calibration"`` are checked
    because the calibration-flash code path can stamp either depending on
    whether the operator drove it through Stage 6.3 or Stage 9 — the
    aggregator must be honest about both surfaces.
    """
    rows: List[Any] = []
    rows.extend(_audit.iter_entries_by_stage("hardware"))
    rows.extend(_audit.iter_entries_by_stage("calibration"))
    return rows


@router.get("/signing_mode_summary")
def get_signing_mode_summary() -> Dict[str, Any]:
    """Compact signing-mode rollup for the Compliance Dashboard widget.

    Shape:
      - ``totals``           → {green, yellow, red} integer counts
      - ``by_mode``          → per-mode hit counts (raw, for the legend)
      - ``timeline``         → newest-first list of signed events
                                (audit_id / ts / actor / page / summary /
                                 mode / bucket)
      - ``total_signed_rows``→ sum of buckets (excludes non-signing rows)
      - ``unknown_modes``    → sorted list of `signature_mode=` values
                                not in ``_SIGNING_MODE_CATEGORIES`` —
                                an empty list is the steady state

    The widget renders ``totals`` as the three coloured chips, then
    expands the ``timeline`` into a scrollable list. ``unknown_modes``
    raises a banner so an audit drift (e.g. a new mode added without a
    legend entry) surfaces immediately.

    @req J-AUH Phase 5 (HARDWARE_STAGE6_AUDIT §53 compliance widget)
    """
    return _signing_mode_summary_from_entries(_collect_signing_mode_entries())
