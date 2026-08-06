#!/usr/bin/env python3
"""J-R3.10.2 — MIL-STD-882E Hazard Log populator.

Harvests ``docs/system/FAILURE_MATRIX.yaml`` and emits a single
canonical YAML at ``docs/system/standards/milstd882e_hazard_log.yaml``
that answers the question every MIL-STD-882E system-safety
analyst asks of a defense product:

  1. **Hazard severity assignment** — every fault entry is mapped to
     a MIL-STD-882E §4.3.3 Table III severity category
     (I/II/III/IV).  The mapping is heuristic-driven (defined in
     ``_FAULT_SEVERITY`` below) but each is justified by the
     fault's consequence: faults that can produce an uncontrolled state
     → Category I; faults with a verified
     recovery path → Category II; faults with degraded-but-continuing
     ops → Category III; faults with no operational impact → IV.

  2. **Mitigation coverage** — a declared ``test_id`` is verified against
     live test source.  A symbolic name that cannot be resolved remains
     explicitly unverified; it is never promoted merely because the field
     is non-empty.

  3. **Probability rating** — left as ``deferred_milstd_safety_officer``
     because a real probability assessment per MIL-STD-882E §4.3.4
     requires flight-history data the project does not yet have.
     The schema includes the slot so a future analyst session can
     fill it in.

Source-of-truth files harvested
-------------------------------

  - ``docs/system/FAILURE_MATRIX.yaml`` → 44 fault entries (FM-001..044)
        with fault, injection, detection_target_ms, recovery_target_ms,
        recovery_action, test_id, req_ids, level.
  - ``docs/system/SRS.yaml``  → for cross-reference of req_ids.
  - ``docs/system/standards/aiaa_g077_vv_evidence.yaml`` → freshness
        heartbeat inheritance.

The populator does NOT re-run any fault-injection tests. It is a
harvest of the static failure-mode catalog plus the analyst's
severity heuristic.

@req SR-CMP-MILSTD882E-001
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml  # type: ignore[import]

from build_traceability_matrix import (  # shared classification contract (Rule #23)
    SRC_EXTENSIONS,
    TEST_ROOTS,
    _is_test_path,
    load_srs,
)
from evidence_provenance import (
    build_input_manifest,
    git_context,
    strip_volatile_metadata,
)

ROOT = Path(__file__).resolve().parents[1]
FAILURE_MATRIX_PATH = ROOT / "docs" / "system" / "FAILURE_MATRIX.yaml"
SRS_PATH = ROOT / "docs" / "system" / "SRS.yaml"
AIAA_PATH = ROOT / "docs" / "system" / "standards" / "aiaa_g077_vv_evidence.yaml"
EVIDENCE_OUT = ROOT / "docs" / "system" / "standards" / "milstd882e_hazard_log.yaml"
GENERATOR_PATH = Path(__file__).resolve()
PROVENANCE_INPUTS = (FAILURE_MATRIX_PATH, SRS_PATH, AIAA_PATH, GENERATOR_PATH)

# MIL-STD-882E §4.3.3 Table III severity categories, descending.
SEVERITY_ORDER: Tuple[str, ...] = ("I", "II", "III", "IV")
SEVERITY_NAMES: Dict[str, str] = {
    "I":   "Catastrophic",
    "II":  "Critical",
    "III": "Marginal",
    "IV":  "Negligible",
}
SEVERITY_DESCRIPTIONS: Dict[str, str] = {
    "I":   "Could result in death, total loss of vehicle, or severe environmental damage",
    "II":  "Could result in major damage, partial mission loss, reversion to degraded mode",
    "III": "Could result in minor damage, degraded capability, mission continues",
    "IV":  "Less than minor injury, no damage, no operational degradation",
}

# Per-fault severity classification.  Each entry is justified by the
# fault's recovery_action in FAILURE_MATRIX.yaml.  A real MIL-STD-882E
# §4.3.3 review by a system safety analyst would refine these — until
# that review happens, the values below are the engineering team's
# best estimate (see `severity_rationale` per record).
_FAULT_SEVERITY: Dict[str, str] = {
    # Sensor faults — single-channel mitigated by voting/EKF → II; total → I
    "FM-001": "II",   # imu_gyro_stuck (3-voter)
    "FM-002": "II",   # imu_accel_bias (EKF downweight)
    "FM-003": "II",   # imu_nan (channel invalidation)
    "FM-004": "II",   # imu_crc_error (frame discard)
    "FM-005": "I",    # imu_all_three_stuck → declared navigation failure
    "FM-006": "II",   # gps_dropout (INS fallback)
    "FM-007": "I",    # gps_dropout_extended → could escape geofence
    "FM-008": "II",   # gps_spoof (RAIM rejects)
    "FM-009": "II",   # gps_nan (INS fallback)
    "FM-010": "III",  # baro_stuck (excluded from EKF)
    "FM-011": "III",  # baro_nan (GPS altitude fallback)
    "FM-012": "III",  # mag_hard_iron (recalibration)
    "FM-013": "II",   # mag_total_failure (heading via gyro only — degraded)
    "FM-014": "III",  # pitot_zero (GPS-derived airspeed)
    # Actuator faults
    "FM-015": "II",   # servo_jam_fin1 (3-fin reallocation)
    "FM-016": "III",  # servo_lag_all (degraded gain margin)
    "FM-017": "II",   # servo_reversed_polarity (channel disable)
    "FM-018": "I",    # tvc_actuator_stuck → loss of primary control axis
    "FM-019": "II",   # servo_current_spike (power-cycle + reallocation)
    # Power faults
    "FM-020": "I",    # power_brownout → uncontrolled actuator state
    "FM-021": "II",   # battery_low (alert + reduce loads)
    "FM-022": "I",    # regulator_failure → backup may be unavailable
    # Comms faults
    "FM-023": "III",  # telemetry_link_loss (autonomous continue)
    "FM-024": "III",  # telemetry_corruption (retransmit)
    "FM-025": "IV",   # command_replay_attack (nonce rejects)
    "FM-026": "II",   # can_bus_stuck (backup bus)
    # RT scheduling / memory faults
    "FM-027": "II",   # control_task_overrun (watchdog restart)
    "FM-028": "II",   # nav_task_overrun (watchdog restart)
    "FM-029": "III",  # priority_inversion (PI protocol)
    "FM-030": "II",   # stack_overflow (MPU trap + reset)
    "FM-031": "III",  # heap_alloc_in_hot_path (catch in test/release)
    "FM-032": "III",  # clock_drift (PPS resync)
    # Safety-critical actuators (pyro/parachute/geofence)
    "FM-033": "I",    # pyro_premature_fire → premature stage separation
    "FM-034": "II",   # pyro_squib_open (backup squib)
    "FM-035": "II",   # staging_accel_false_trigger (multi-AND gate)
    "FM-036": "II",   # parachute_mortar_failure (timer backup)
    "FM-037": "I",    # geofence_breach → potential range-safety event
    "FM-038": "I",    # pip_outside_safe_zone → unsafe predicted impact
    # OTA faults
    "FM-039": "IV",   # ota_corrupted_image (signature reject)
    "FM-040": "II",   # ota_power_loss_during_flash (dual-bank rollback)
    # Propulsion / dynamics
    "FM-041": "III",  # motor_thrust_high (guidance compensates)
    "FM-042": "II",   # motor_premature_burnout (PIP recalculation)
    "FM-043": "II",   # motor_cutoff_delay (guidance adjusts)
    "FM-044": "II",   # cg_offset (control loop trims)
}

# Severity rationale strings — keep terse, the recovery_action does
# the heavy lifting in the per-record output.
_RATIONALE: Dict[str, str] = {
    "FM-005": "All-IMU failure invalidates navigation state and can cause irreversible mission loss.",
    "FM-007": "GPS dropout >60 s with INS-only mode may escape geofence margin — potential range safety event.",
    "FM-018": "TVC is primary attitude authority below 0.5 Mach; stuck actuator = uncontrolled attitude.",
    "FM-020": "Brownout during burn = uncontrolled actuator state until safe-state entry; potential loss of vehicle.",
    "FM-022": "Backup-rail switch only protects if backup is healthy; dual failure has no recovery.",
    "FM-033": "Premature pyro fire = unintended stage separation, may collide with payload or downrange asset.",
    "FM-037": "A geofence breach is detected and reported as a range-safety violation; it has no in-flight command authority.",
    "FM-038": "PIP outside the safe zone is an unsafe predicted impact and blocks pre-flight release when found before launch.",
}

# MIL-STD-882E §4.3.4 Probability levels (Table IV).  Left empty
# pending real flight-history; the schema slot is preserved so a
# future safety officer session can populate.
PROBABILITY_LEVELS: Tuple[str, ...] = ("A", "B", "C", "D", "E")
PROBABILITY_NAMES: Dict[str, str] = {
    "A": "Frequent",
    "B": "Probable",
    "C": "Occasional",
    "D": "Remote",
    "E": "Improbable",
}

# MIL-STD-882E §4.3.5 Risk Assessment Matrix (Table V) — buckets
# (Severity × Probability) → Risk Level (HIGH / SERIOUS / MEDIUM / LOW).
# Used by the UI heatmap.
RISK_LEVELS: Tuple[str, ...] = ("high", "serious", "medium", "low")

# Roll-up of (severity, probability) → risk-level per MIL-STD-882E
# Table V.  Tuples are (severity, probability_or_None).  None means
# probability is unrated → conservative HIGH for I/II, SERIOUS for III,
# MEDIUM for IV (so an unrated catastrophic does not get hidden).
def risk_level_for(severity: str, probability: str | None) -> str:
    if probability is None:
        if severity == "I":   return "high"
        if severity == "II":  return "high"
        if severity == "III": return "serious"
        return "medium"
    # Table V matrix per MIL-STD-882E §4.3.5
    matrix: Dict[Tuple[str, str], str] = {
        ("I", "A"): "high",    ("I", "B"): "high",    ("I", "C"): "high",
        ("I", "D"): "serious", ("I", "E"): "medium",
        ("II", "A"): "high",   ("II", "B"): "high",   ("II", "C"): "serious",
        ("II", "D"): "serious",("II", "E"): "medium",
        ("III", "A"): "high",  ("III", "B"): "serious",("III", "C"): "serious",
        ("III", "D"): "medium",("III", "E"): "medium",
        ("IV", "A"): "medium", ("IV", "B"): "medium", ("IV", "C"): "low",
        ("IV", "D"): "low",    ("IV", "E"): "low",
    }
    return matrix.get((severity, probability), "medium")


# --------------------------------------------------------------------------
# Harvesters
# --------------------------------------------------------------------------

def _load_failure_matrix() -> List[Dict[str, Any]]:
    with FAILURE_MATRIX_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    entries = payload.get("entries", []) if isinstance(payload, dict) else []
    if not isinstance(entries, list):
        raise SystemExit("FAILURE_MATRIX.yaml.entries is not a list")
    return [e for e in entries if isinstance(e, dict)]


def _aiaa_summary() -> Dict[str, Any]:
    if not AIAA_PATH.exists():
        return {}
    try:
        with AIAA_PATH.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _resolve_test_references(test_ids: set[str]) -> Dict[str, List[str]]:
    """Resolve symbolic test IDs only inside paths classified as tests."""
    resolved: Dict[str, List[str]] = {test_id: [] for test_id in test_ids if test_id}
    if not resolved:
        return resolved
    token_pattern = re.compile(
        r"(?<![A-Za-z0-9_])(?P<test_id>"
        + "|".join(re.escape(test_id) for test_id in sorted(resolved, key=len, reverse=True))
        + r")(?![A-Za-z0-9_])"
    )
    visited: set[Path] = set()
    for root in TEST_ROOTS:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                name for name in dirnames
                if name not in {"build", "node_modules", "__pycache__", ".git"}
            ]
            for name in filenames:
                path = Path(dirpath) / name
                if path in visited or path.suffix.lower() not in SRC_EXTENSIONS:
                    continue
                visited.add(path)
                if not _is_test_path(path):
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for test_id in {match.group("test_id") for match in token_pattern.finditer(text)}:
                    resolved[test_id].append(path.relative_to(ROOT).as_posix())
    return {test_id: sorted(paths) for test_id, paths in resolved.items()}


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------

def _classify_hazard(
    entry: Dict[str, Any],
    test_locations: Dict[str, List[str]],
    srs_ids: set[str],
) -> Dict[str, Any]:
    """Map one FAILURE_MATRIX entry to a MIL-STD-882E hazard record."""
    fm_id = entry.get("id", "")
    severity = _FAULT_SEVERITY.get(fm_id, "II")    # default Critical if unmapped
    rationale = _RATIONALE.get(
        fm_id,
        f"Mitigation declares `{entry.get('recovery_action', 'see catalog')}`; "
        f"test reference `{entry.get('test_id', '<no test>')}` requires resolution.",
    )

    test_id = entry.get("test_id", "")
    has_test_id = bool(test_id)
    locations = test_locations.get(test_id, []) if isinstance(test_id, str) else []
    test_reference_resolved = bool(locations)
    has_recovery = bool(entry.get("recovery_action"))
    req_ids = list(entry.get("req_ids", []))
    missing_req_ids = sorted(req_id for req_id in req_ids if req_id not in srs_ids)
    issues: List[str] = []
    if not has_recovery:
        issues.append("missing_recovery_action")
    if not has_test_id:
        issues.append("missing_test_id")
    elif not test_reference_resolved:
        issues.append("unresolved_test_reference")
    if missing_req_ids:
        issues.append("unresolved_requirement_reference")
    mitigation_status = (
        "verified_via_recovery_test" if not issues else "unverified_reference"
    )

    return {
        "hazard_id": fm_id.replace("FM-", "HZ-"),
        "fm_id":     fm_id,
        "fault":     entry.get("fault", ""),
        "category":  _category_for(entry.get("fault", "")),
        "severity":  severity,
        "severity_name": SEVERITY_NAMES[severity],
        "severity_rationale": rationale,
        "probability": None,
        "probability_status": "deferred_milstd_safety_officer",
        "risk_level": risk_level_for(severity, None),
        "injection": entry.get("injection", ""),
        "recovery_action": entry.get("recovery_action", ""),
        "detection_target_ms": entry.get("detection_target_ms", 0),
        "recovery_target_ms":  entry.get("recovery_target_ms", 0),
        "test_id":   test_id,
        "test_id_present":    has_test_id,
        "test_reference_resolved": test_reference_resolved,
        "test_locations": locations,
        "req_ids":   req_ids,
        "req_ids_present": sorted(req_id for req_id in req_ids if req_id in srs_ids),
        "req_ids_missing": missing_req_ids,
        "verification_level": entry.get("level", ""),
        "mitigation_status":  mitigation_status,
        "verification_issues": issues,
    }


def _category_for(fault: str) -> str:
    if not isinstance(fault, str):
        return "unknown"
    s = fault.lower()
    # OTA check first — `ota_power_loss_during_flash` contains "power"
    # and would otherwise match the power bucket. Prefix match on
    # `ota_` keeps this deterministic and avoids false positives on
    # a future fault name that happens to include the substring.
    if s.startswith("ota_") or s == "ota":
        return "ota"
    if any(k in s for k in ("imu", "gyro", "accel", "gps", "baro", "mag", "pitot")):
        return "sensor"
    if any(k in s for k in ("servo", "tvc", "actuator")):
        return "actuator"
    if any(k in s for k in ("power", "battery", "regulator", "brownout")):
        return "power"
    if any(k in s for k in ("telemetry", "command", "can_bus", "comms", "replay")):
        return "comms"
    if any(k in s for k in ("task", "priority", "stack", "heap", "clock")):
        return "rt_scheduling"
    if any(k in s for k in ("pyro", "squib", "staging", "parachute", "geofence", "pip")):
        return "safety_critical"
    if any(k in s for k in ("motor", "thrust", "burnout", "cutoff", "cg")):
        return "propulsion_dynamics"
    return "uncategorized"


def _classify_severity_bucket(hazards: List[Dict[str, Any]],
                              severity: str) -> Dict[str, Any]:
    """Roll-up stats for one severity category."""
    bucket = [h for h in hazards if h["severity"] == severity]
    n = len(bucket)
    n_mitigated = sum(1 for h in bucket if h["mitigation_status"] == "verified_via_recovery_test")
    categories: Dict[str, int] = {}
    for h in bucket:
        cat = h["category"]
        categories[cat] = categories.get(cat, 0) + 1

    # A severity bucket is "closed" only if EVERY hazard in it has a
    # verified mitigation AND a real probability rating.  Today no
    # probabilities are rated → every non-empty bucket is "partial".
    if n == 0:
        status = "no_hazards"
    elif n_mitigated == n:
        status = "partial"     # mitigations verified, probabilities still deferred
    else:
        status = "deferred_milstd_safety_officer"

    return {
        "severity":    severity,
        "name":        SEVERITY_NAMES[severity],
        "description": SEVERITY_DESCRIPTIONS[severity],
        "hazard_count":     n,
        "mitigated_count":  n_mitigated,
        "unmitigated_count": n - n_mitigated,
        "categories":  dict(sorted(categories.items(), key=lambda kv: -kv[1])),
        "status":      status,
        "closed_claims": (
            ["mitigation_verified_via_recovery_test"] if (n > 0 and n_mitigated == n)
            else []
        ),
        "deferred_claims": (
            ["probability_rating_deferred_to_safety_officer"] if n > 0 else []
        ),
    }


def _risk_rollup(hazards: List[Dict[str, Any]]) -> Dict[str, int]:
    rollup = {level: 0 for level in RISK_LEVELS}
    for h in hazards:
        rollup[h["risk_level"]] = rollup.get(h["risk_level"], 0) + 1
    return rollup


# --------------------------------------------------------------------------
# Top-level builder
# --------------------------------------------------------------------------

def build_milstd882e_yaml() -> Dict[str, Any]:
    entries = _load_failure_matrix()
    test_ids = {
        str(entry.get("test_id")) for entry in entries if entry.get("test_id")
    }
    test_locations = _resolve_test_references(test_ids)
    srs_ids = set(load_srs(SRS_PATH))
    hazards = [_classify_hazard(e, test_locations, srs_ids) for e in entries]

    severity_rows = [_classify_severity_bucket(hazards, s) for s in SEVERITY_ORDER]
    risk_rollup   = _risk_rollup(hazards)

    aiaa = _aiaa_summary()
    inherited_inventory = aiaa.get("global_inventory", {}) or {}

    git = git_context(ROOT, PROVENANCE_INPUTS)
    return {
        "schema":         "jihad.standards.milstd882e",
        "schema_version": "1.0.0",
        "standard":       "MIL-STD-882E",
        "standard_title": "Department of Defense Standard Practice — System Safety",
        "evidence_purpose": (
            "MIL-STD-882E §4.3 hazard log + mitigation evidence for the JIHAD "
            "GNC software.  Harvested from FAILURE_MATRIX.yaml.  Severity "
            "categories per §4.3.3 Table III.  Probability ratings deferred to "
            "an independent system-safety-officer review (§4.3.4 Table IV needs "
            "flight-history data not yet available).  Mitigation status is "
            "verified only when each symbolic test and requirement reference "
            "resolves against the live repository."
        ),
        "generated_utc":  dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_sha":        git["git_sha"],
        "git_dirty_inputs": git["dirty_inputs"],
        "provenance": {
            "inputs": build_input_manifest(ROOT, PROVENANCE_INPUTS),
        },
        "hazard_count_total": len(hazards),
        "severity_rows":  severity_rows,
        "risk_rollup":    risk_rollup,
        "inherited_test_inventory": inherited_inventory,
        "dependencies": {
            "failure_matrix":         "docs/system/FAILURE_MATRIX.yaml",
            "aiaa_g077_vv_evidence":  "docs/system/standards/aiaa_g077_vv_evidence.yaml",
            "srs_yaml":               "docs/system/SRS.yaml",
        },
        "hazard_records": hazards,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=EVIDENCE_OUT)
    parser.add_argument("--check", action="store_true",
                        help="Compare against on-disk YAML; exit non-zero on drift.")
    args = parser.parse_args()

    payload = build_milstd882e_yaml()
    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)

    if args.check:
        if not args.out.exists():
            print(f"[MIL-STD-882E] missing {args.out}", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if strip_volatile_metadata(serialized) != strip_volatile_metadata(existing):
            print("[MIL-STD-882E] mapping drift detected — re-run build_milstd882e_mapping.py",
                  file=sys.stderr)
            return 1
        print("[MIL-STD-882E] mapping is fresh against source-of-truth files")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialized, encoding="utf-8")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    print(
        f"[MIL-STD-882E] wrote {args.out.relative_to(ROOT)}  sha256={digest}  "
        f"hazards={payload['hazard_count_total']}  "
        f"sev_I={payload['severity_rows'][0]['hazard_count']}  "
        f"sev_II={payload['severity_rows'][1]['hazard_count']}  "
        f"sev_III={payload['severity_rows'][2]['hazard_count']}  "
        f"sev_IV={payload['severity_rows'][3]['hazard_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
