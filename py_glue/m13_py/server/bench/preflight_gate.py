"""JIHAD — Pre-flight Gate Aggregator (R5.11).

Closes the R5 loop: walks the bench artifact directory for a unit, picks
the latest signed bundle per bench, evaluates the per-flight-stage
required-set, and emits a GO / NO-GO with a per-gate breakdown.

Design rules (per PENDING_PLAN.md §R5.11 + .windsurfrules Rule #3):
  * Backend = single source of truth — the UI never decides GO/NO-GO.
  * Audit BEFORE state mutation when a `flight_cert` is issued.
  * Ed25519 signatures cover the canonical aggregator payload, not the
    UI render. A signed cert remains verifiable offline.
  * Stale tests block the gate as hard as failed tests.

@req SR-BEN-070, SR-BEN-071, SR-OPS-001..006
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field
from .. import audit
from . import bench_common as bc

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class FlightStage(str, Enum):
    """Stage names mirror PENDING_PLAN.md §R2.9 / §R2.10."""

    STATIC_FIRE = "static_fire"   # R2.9.1
    HOLD_DOWN   = "hold_down"     # R2.9.3
    TETHERED    = "tethered"      # R2.9.5
    FREE_LOW    = "free_low"      # R2.10.3
    FREE_MID    = "free_mid"      # R2.10.5
    FREE_FULL   = "free_full"     # R2.10.6


class GateStatus(str, Enum):
    PASS    = "PASS"
    FAIL    = "FAIL"
    STALE   = "STALE"     # PASS but exceeded max_age
    MISSING = "MISSING"   # no run on disk
    ABORT   = "ABORT"     # last bundle was Verdict::Abort


# ---------------------------------------------------------------------------
# Per-stage requirements (PENDING_PLAN.md §R5.11.4)
# ---------------------------------------------------------------------------
# In R5.11 v0 only `property` is software-runnable; the rest are
# declared so the UI can render them as PENDING with a phase marker.
# The `_required_for` table is the canonical source — extending it
# arrives with each new bench coming online.
_REQUIRED: dict[FlightStage, list[str]] = {
    FlightStage.STATIC_FIRE: ["property", "direct", "sensor", "lab", "ground"],
    FlightStage.HOLD_DOWN:   ["property", "direct", "sensor", "lab", "ground"],
    FlightStage.TETHERED: [
        "property", "direct", "sensor", "lab", "ground",
        "pil", "scheduler_jitter", "watchdog",
    ],
    FlightStage.FREE_LOW: [
        "property", "direct", "sensor", "lab", "ground",
        "pil", "scheduler_jitter", "watchdog",
        "e2e_latency", "thermal_stress",
    ],
    FlightStage.FREE_MID: [
        "property", "direct", "sensor", "lab", "ground",
        "pil", "scheduler_jitter", "watchdog",
        "e2e_latency", "thermal_stress",
    ],
    FlightStage.FREE_FULL: [
        "property", "direct", "sensor", "lab", "ground",
        "pil", "scheduler_jitter", "watchdog",
        "e2e_latency", "thermal_stress",
    ],
}

# Per-stage max-age policy (hours). Looser stages let bench data sit
# longer; flight-day stages demand fresh runs.
_MAX_AGE_HOURS: dict[FlightStage, int] = {
    FlightStage.STATIC_FIRE: 72,
    FlightStage.HOLD_DOWN:   72,
    FlightStage.TETHERED:    24,
    FlightStage.FREE_LOW:    8,
    FlightStage.FREE_MID:    8,
    FlightStage.FREE_FULL:   4,
}


# ---------------------------------------------------------------------------
# Pydantic schema
# ---------------------------------------------------------------------------
class GateResult(BaseModel):
    """Single bench's contribution to the aggregate decision."""

    bench: str
    status: GateStatus
    blocking: bool
    run_id: Optional[str] = None
    finished_utc: Optional[str] = None
    age_hours: Optional[float] = None
    artifact_sha256: Optional[str] = None
    signed: bool = False
    note: Optional[str] = None

    model_config = ConfigDict(use_enum_values=True)


class GateEvaluation(BaseModel):
    """Top-level response for `GET /api/preflight/gates/status`."""

    schema_version: int = 1
    unit_serial: str
    flight_stage: FlightStage
    overall: str  # "GO" or "NO-GO"
    required: list[str]
    max_age_hours: int
    gates: list[GateResult]
    blocking_count: int
    aggregate_sha256: str = Field(
        ..., description="SHA-256 over the canonical gate-list. Signed by `flight_cert`."
    )
    evaluated_utc: str

    model_config = ConfigDict(use_enum_values=True)


class FlightCertificate(BaseModel):
    """Signed flight-readiness certificate."""

    schema_version: int = 1
    cert_id: str
    unit_serial: str
    flight_stage: FlightStage
    issued_utc: str
    aggregate_sha256: str
    audit_entry_id: str
    signature: Optional[str] = None
    public_key: Optional[str] = None
    icao_export: Optional[str] = Field(
        None, description="One-line range-coordinator hand-off string."
    )

    model_config = ConfigDict(use_enum_values=True)


# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------
def _latest_bundle_for(unit_serial: str, bench_id: str) -> Optional[bc.BenchBundle]:
    """Return the newest valid bundle for `(unit, bench)` or None."""
    base = bc.artifact_root() / unit_serial
    if not base.is_dir():
        return None
    newest: Optional[bc.BenchBundle] = None
    newest_finished = ""
    for run_dir in base.iterdir():
        if not run_dir.is_dir():
            continue
        try:
            bundle = bc.load_bundle(run_dir)
        except Exception:  # noqa: BLE001 — skip malformed
            logger.exception("skipping malformed bundle")
            continue
        if bundle.metadata.bench != bench_id:
            continue
        if bundle.metadata.finished_utc > newest_finished:
            newest_finished = bundle.metadata.finished_utc
            newest = bundle
    return newest


def _age_hours(finished_utc: str, *, now: Optional[datetime] = None) -> float:
    """Age in hours of an ISO-8601 UTC timestamp."""
    if not finished_utc:
        return float("inf")
    finished = datetime.fromisoformat(finished_utc.replace("Z", "+00:00"))
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(tz=timezone.utc)
    return max(0.0, (ref - finished).total_seconds() / 3600.0)


def _gate_result_for(
    bench_id: str,
    bundle: Optional[bc.BenchBundle],
    max_age_hours: int,
) -> GateResult:
    """Map a bench's latest bundle to a GateResult."""
    if bundle is None:
        return GateResult(
            bench=bench_id,
            status=GateStatus.MISSING,
            blocking=True,
            note="no run on disk for this unit",
        )

    age = _age_hours(bundle.metadata.finished_utc)
    common = {
        "bench": bench_id,
        "run_id": bundle.metadata.run_id,
        "finished_utc": bundle.metadata.finished_utc,
        "age_hours": round(age, 3),
        "artifact_sha256": bundle.metadata.artifact_sha256,
        "signed": bundle.metadata.signature is not None,
    }

    verdict = bundle.metadata.verdict
    if verdict == "ABORT":
        return GateResult(**common, status=GateStatus.ABORT, blocking=True,
                          note="bench aborted before producing a verdict")
    if verdict != "PASS":
        return GateResult(**common, status=GateStatus.FAIL, blocking=True,
                          note=f"bench verdict was {verdict}")
    if age > max_age_hours:
        return GateResult(**common, status=GateStatus.STALE, blocking=True,
                          note=f"age {age:.1f}h exceeds {max_age_hours}h policy")
    return GateResult(**common, status=GateStatus.PASS, blocking=False)


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------
def _canonical_gate_payload(unit_serial: str, stage: FlightStage,
                             gates: list[GateResult]) -> bytes:
    """Deterministic JSON used for the aggregate hash + signature.

    Only the fields that genuinely identify the bench result enter the
    hash — timestamps + ages are excluded so a re-evaluation of the
    same set of bundles yields the same hash.
    """
    payload = {
        "schema_version": 1,
        "unit_serial": unit_serial,
        "flight_stage": stage.value,
        "gates": [
            {
                "bench": g.bench,
                "status": g.status if isinstance(g.status, str) else g.status.value,
                "run_id": g.run_id,
                "artifact_sha256": g.artifact_sha256,
            }
            for g in gates
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def evaluate_gates(unit_serial: str, flight_stage: FlightStage) -> GateEvaluation:
    """Walk the bench tree for `unit_serial`, decide GO/NO-GO."""
    required = _REQUIRED[flight_stage]
    max_age = _MAX_AGE_HOURS[flight_stage]

    gates: list[GateResult] = []
    for bench_id in required:
        bundle = _latest_bundle_for(unit_serial, bench_id)
        gates.append(_gate_result_for(bench_id, bundle, max_age))

    blocking_count = sum(1 for g in gates if g.blocking)
    overall = "GO" if blocking_count == 0 else "NO-GO"
    payload = _canonical_gate_payload(unit_serial, flight_stage, gates)
    aggregate_sha256 = hashlib.sha256(payload).hexdigest()

    return GateEvaluation(
        unit_serial=unit_serial,
        flight_stage=flight_stage,
        overall=overall,
        required=required,
        max_age_hours=max_age,
        gates=gates,
        blocking_count=blocking_count,
        aggregate_sha256=aggregate_sha256,
        evaluated_utc=bc.utc_now_iso(),
    )


# ---------------------------------------------------------------------------
# Flight-cert issuance (signed; requires GO)
# ---------------------------------------------------------------------------
class FlightCertRefused(Exception):
    """Raised when an attempt to issue `flight_cert` violates the gate."""


def issue_flight_cert(
    unit_serial: str,
    flight_stage: FlightStage,
    actor: str,
) -> FlightCertificate:
    """Sign the gate evaluation if it is GO. Always writes an audit row.

    Order of operations (per .windsurfrules Rule #3):
      1. evaluate gates → derive aggregate hash
      2. write audit row (intent + outcome) BEFORE state mutation
      3. construct + sign cert
      4. return cert

    Raising `FlightCertRefused` indicates the gate said NO-GO; an audit
    row marked `reject` is still recorded so a later inspector can see
    *why* the launch was blocked.
    """
    evaluation = evaluate_gates(unit_serial, flight_stage)

    # Audit FIRST so a crash between audit and signing does not lose
    # the evidence trail.
    summary = (
        f"R5.11 pre-flight gate {evaluation.overall}: "
        f"unit={unit_serial} stage={flight_stage.value} "
        f"blocking={evaluation.blocking_count}"
    )
    audit_action = "approve" if evaluation.overall == "GO" else "reject"
    entry = audit.append_internal(
        actor=actor,
        stageId="hardware",
        pageNumber="6.7",
        action=audit_action,
        summary=summary,
        artifactHash=evaluation.aggregate_sha256,
        notes=f"required={','.join(evaluation.required)}",
    )

    if evaluation.overall != "GO":
        # Reject — propagate the block but make sure caller can still
        # read the gate breakdown from the exception.
        raise FlightCertRefused(evaluation.model_dump())

    cert_id = f"flight-cert-{int(datetime.now(tz=timezone.utc).timestamp() * 1000):x}"
    payload = _canonical_gate_payload(unit_serial, flight_stage, evaluation.gates)

    signature: Optional[str] = None
    public_key: Optional[str] = None
    if audit.signing_available():
        signature = audit.sign_bytes(payload)
        public_key = audit.public_key_b64()

    icao = _icao_export(unit_serial, flight_stage, cert_id)

    return FlightCertificate(
        cert_id=cert_id,
        unit_serial=unit_serial,
        flight_stage=flight_stage,
        issued_utc=bc.utc_now_iso(),
        aggregate_sha256=evaluation.aggregate_sha256,
        audit_entry_id=entry.id,
        signature=signature,
        public_key=public_key,
        icao_export=icao,
    )


def _icao_export(unit_serial: str, stage: FlightStage, cert_id: str) -> str:
    """Single-line range-coordinator hand-off string.

    Format mirrors the burn `flight_cert` ICAO line so range officers
    only need to learn one shape across the system.
    """
    ts = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return (
        f"JIHAD/PREFLIGHT/{unit_serial}/{stage.value.upper()}/"
        f"{ts}/CERT={cert_id}"
    )


__all__ = [
    "FlightStage",
    "GateStatus",
    "GateResult",
    "GateEvaluation",
    "FlightCertificate",
    "FlightCertRefused",
    "evaluate_gates",
    "issue_flight_cert",
]
