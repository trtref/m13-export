"""Approval gate service for active design and hardware authorities.

Implements the three pieces of the approval flow without accepting opaque
client claims:

  1. **Approval challenges** — `POST /api/approvals/challenge` returns
     a one-time 32-byte nonce and an Ed25519-signed intent bound to the
     actor, stage, page, artifact, summary, reviewed context, and expiry.

  2. **Single-approver path** (Stages 5/6/7) — `POST /api/approvals`
     verifies and consumes the signed intent, then
     emits an `approve` event into the Audit Log Service hash chain.

Stage-8 Burn and certificate production belonged to the contained
FlightExecution v2 chain.  Those routes remain only as body-free 409
tombstones; they cannot mint challenges, mutate approval state, or issue
certificates.

@req SR-OPS-003
"""
from __future__ import annotations

import logging
import math
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ._audience import audience  # Rule #47 — UI Exposure Discipline (J-PIPELINE.G5).
from ._flight_execution_containment import reject_flight_execution_v2
from . import audit as _audit_mod
from .audit import append_internal
from .auth import current_user, require_role
from .hardware_approval_gate_generated import validate_hardware_approval_payload

import base64 as _b64lib
import hashlib
import json

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Rule #50 — Workflow Gate Content-Awareness backend validators.
#
# Founded **2026-06-04** by J-R7.RULE50.1 (D5 founding closure). The
# frontend `ApprovalGate.vue` already enforces these rules via its
# `:validator` prop (`web/src/lib/workflowGateValidator.ts`); the
# backend mirror is defense-in-depth — it rejects a direct POST to
# `/api/approvals` that tries to seal a cancelled/acceptance-fail
# verdict without going through the gate (an attacker bypassing the
# UI, a programmatic CI test that forgot the validator, etc.).
#
# Each per-stage validator returns a 1-tuple `(ok, reason)`:
#   - `ok=True`  ⇒ proceed
#   - `ok=False, reason="…"` ⇒ raise HTTPException(422, reason)
#
# Most validators are pure functions of the snapshot dict. Hardware is the
# deliberate exception: its approval verifies the referenced durable signed
# configuration, because trusting browser-supplied readiness booleans was the
# direct-API bypass closed by HardwareConfigurationV2.
# ---------------------------------------------------------------------------
# Jackson §VII acceptance thresholds (Rule #17 ↔ Rule #50 cross-ref).
_JACKSON_GAIN_MARGIN_DB_MIN = 6.0
_JACKSON_PHASE_MARGIN_DEG_MIN = 30.0


def _check_simulate_signable(
    snapshot: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Rule #50 server-side mirror of `isSimulateRunSignable`.

    Re-runs the 8 checks the frontend gate applies. Each branch
    intentionally maps 1:1 to the TS validator so a future test
    suite can pair them — see `web/src/lib/workflowGateValidator.ts`.

    The frontend ships the whole `sim.draft` object (the
    `ApprovalGate.vue` :payload prop). The verdict lives at
    `snapshot.verdict` — both nested-at-key paths are accepted so
    the validator works whether the caller sends the draft (most
    common) OR the bare verdict (programmatic clients):

      • Page 4.5 wiring:  snapshot = sim.draft         (verdict nested)
      • test fixtures:    snapshot = verdict-only-dict (no `.verdict`)

    Missing snapshots fail closed: certification must prove that the exact
    reviewed run was a real backend result executed in strict-physics mode.
    """
    if snapshot is None:
        return False, "Simulation verdict evidence is required for approval."

    # Accept both shapes: `{verdict: {...}}` or a bare verdict dict
    # (a bare verdict is identified by having a `status` key directly).
    if "verdict" in snapshot and isinstance(snapshot["verdict"], dict):
        verdict = snapshot["verdict"]
    elif "status" in snapshot:
        verdict = snapshot
    else:
        # Snapshot is neither — the operator hasn't run a sim yet.
        return False, "No simulation verdict — run Page 4.1 first."

    status = verdict.get("status")
    kpis = verdict.get("kpis") or {}
    if not isinstance(kpis, dict):
        kpis = {}

    if status == "cancelled":
        reason = kpis.get("cancellation_reason")
        detail = f" ({reason})" if isinstance(reason, str) and reason else ""
        return False, f"Simulation request was cancelled{detail}. Re-run before signing."
    if status == "fail":
        error = verdict.get("error")
        suffix = f": {error}" if isinstance(error, str) and error else ""
        return False, f"Run FAILED{suffix}. Investigate the error + re-run before signing."

    if verdict.get("strictPhysicsCheck") is not True:
        return False, (
            "Simulation was not executed in strict physics mode. Re-run with "
            "strict_physics_check=true before certification approval."
        )

    # Mock-preview never signs.
    source = kpis.get("source")
    if source == 0:
        return False, (
            "Mock preview run — cannot sign certification artifact. "
            "Trigger a live /api/runs first."
        )

    # Envelope / g-load defensive cross-check.
    envelope = verdict.get("envelope")
    if isinstance(envelope, dict) and envelope.get("violated") is True:
        violation_reason = envelope.get("violation_reason") or "envelope"
        return False, (
            f"Envelope violation recorded ({violation_reason}). Re-run after raising "
            f"the configured limit or correcting the trajectory."
        )
    g_load = verdict.get("gLoad")
    if isinstance(g_load, dict) and g_load.get("violated") is True:
        peak = g_load.get("peak_g_load")
        configured = g_load.get("g_load_max_configured")
        peak_s = f"{peak:.1f}" if isinstance(peak, (int, float)) else "?"
        cfg_s = f"{configured:.1f}" if isinstance(configured, (int, float)) else "?"
        return False, f"G-load violation recorded (peak {peak_s} g exceeded configured {cfg_s} g)."

    # Jackson §VII acceptance margins.
    acceptance = verdict.get("acceptance")
    if isinstance(acceptance, dict):
        gm = acceptance.get("gain_margin_db")
        if isinstance(gm, (int, float)) and gm < _JACKSON_GAIN_MARGIN_DB_MIN:
            return False, (
                f"Gain margin {gm:.2f} dB is below Jackson §VII threshold "
                f"{_JACKSON_GAIN_MARGIN_DB_MIN} dB. Re-tune the controller before signing."
            )
        pm = acceptance.get("phase_margin_deg")
        if isinstance(pm, (int, float)) and pm < _JACKSON_PHASE_MARGIN_DEG_MIN:
            return False, (
                f"Phase margin {pm:.1f}° is below Jackson §VII threshold "
                f"{_JACKSON_PHASE_MARGIN_DEG_MIN}°. Re-tune the controller before signing."
            )

    # Fidelity caveats — LOS / maneuver compensation against truth.
    los_fid = kpis.get("los_fidelity")
    if isinstance(los_fid, str) and los_fid:
        return False, (
            f'LOS fidelity caveat active ("{los_fid}"). Re-run with realistic '
            f"seeker noise (Stage 3.3b) before signing."
        )
    man_fid = kpis.get("maneuver_fidelity")
    if isinstance(man_fid, str) and man_fid:
        return False, (
            f'Maneuver fidelity caveat active ("{man_fid}"). APN compensated '
            f"against truth target accel — re-run with seeker estimator."
        )

    return True, ""


# ---------------------------------------------------------------------------
# Rule #50 backend mirror — Stage-5 `verify` validator
# (J-PIPELINE.G2-VERIFY-VALIDATOR, 2026-06-05)
# ---------------------------------------------------------------------------
def _check_verify_signable(
    snapshot: Optional[Dict[str, Any]],
    *,
    actor: Optional[str] = None,
    artifact_hash: Optional[str] = None,
) -> tuple[bool, str]:
    """Validate approval from durable, cryptographically verified truth.

    The browser snapshot supplies one non-authoritative locator only:
    ``lastAggregateJobId``. Every verdict, suite result, acceptance metric,
    identity, signature and hash is reloaded from Verify's SQLite registry.
    Missing snapshots and legacy unbound payloads fail closed.
    """
    if not isinstance(snapshot, dict):
        return False, "Verify approval requires a server job reference."
    job_id = snapshot.get("lastAggregateJobId")
    if not isinstance(job_id, str) or not job_id:
        return False, "Verify approval requires lastAggregateJobId."
    if actor is None:
        return False, "Verify approval requires an authenticated actor."
    if not isinstance(artifact_hash, str) or len(artifact_hash) != 64:
        return False, (
            "Verify approval artifactHash must be the server-signed "
            "64-character report hash."
        )

    from . import verify as _verify

    try:
        record = _verify.load_job_for_authority_fresh(job_id)
    except (
        sqlite3.Error,
        _verify.VerifyRecordCorruptError,
        _verify.VerifyCapacityError,
    ) as exc:
        return False, (
            "Verify authority store is unavailable or corrupt: "
            f"{type(exc).__name__}."
        )
    if record is None or record.status != "done" or record.report is None:
        return False, (
            f"Verify job {job_id!r} is missing or has no completed report."
        )
    if record.owner_actor is not None and record.owner_actor != actor:
        return False, "Verify job belongs to another authenticated actor."
    if record.report.signed_by != actor:
        return False, (
            "The authenticated approver did not sign the reviewed Verify "
            "report bytes."
        )

    authority = _verify.validate_verify_report_authority(
        record.report,
        expected_job_id=job_id,
        expected_signed_hash=artifact_hash,
    )
    if not authority.valid:
        return False, (
            "Durable Verify report is not authoritative: "
            + "; ".join(authority.blockers)
        )
    return True, ""


# ---------------------------------------------------------------------------
# Rule #50 backend mirrors — the remaining 6 stages (J-R7.RULE50.3..9).
#
# Each mirrors a pure TS validator in
# `web/src/lib/workflowGateValidator.ts` 1:1 (Rule #14 cross-language
# parity). The frontend ships the whole store `.draft` as
# `verdictSnapshot` (camelCase keys), so these read the same field names
# the TS validators do. Some legacy stage validators still accept a missing
# snapshot; Verify deliberately does not and treats its snapshot as a locator
# for durable server authority, never as verdict evidence.
# ---------------------------------------------------------------------------
def _check_vehicle_signable(
    snapshot: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Diagnostic adapter to the canonical vehicle readiness contract.

    This helper no longer owns a second hand-written definition.  It parses
    the browser shape through ``VehicleDraft`` and delegates to
    ``vehicles._check_completeness``.  Actual vehicle approval is deliberately
    unavailable through the generic approval endpoint; the vehicle-specific
    sign endpoint owns lookup, hash capture, freeze, and the one audit row.
    """
    if snapshot is None:
        return False, (
            "Vehicle approval requires an existing server vehicle record; "
            "use POST /api/vehicles/{vehicle_id}/sign."
        )
    if not isinstance(snapshot, dict):
        return False, "No vehicle draft."
    from . import vehicles

    try:
        draft = vehicles.VehicleDraft.model_validate(snapshot)
    except Exception as exc:  # Pydantic error is safe diagnostic text.
        return False, f"Vehicle draft schema is invalid: {exc}"
    gaps = vehicles._check_completeness(draft)
    if gaps:
        return False, "; ".join(f"{gap.field}: {gap.detail}" for gap in gaps)
    return True, ""


def _check_mission_signable(
    snapshot: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Server mirror of ``missions._check_completeness``.

    The browser snapshot is untrusted, so first parse it through the real
    ``SimulationScenarioDraft`` schema, then run the same sign-content function used by
    the durable mission endpoint.  This prevents the generic approval row
    from accepting bytes that ``POST /missions/{id}/sign`` must reject.
    """
    if snapshot is None:
        return True, ""
    if not isinstance(snapshot, dict):
        return False, "No mission draft."
    from . import missions as _missions
    try:
        draft = _missions.SimulationScenarioDraft.model_validate(snapshot)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(
            str(part)
            for part in first.get("loc", ())
            if str(part) != "__root__"
        )
        message = str(first.get("msg", "mission draft schema is invalid"))
        prefix = f"{loc}: " if loc else ""
        return False, f"Mission draft content is invalid: {prefix}{message}"
    gaps = _missions._check_completeness(draft)
    if gaps:
        return False, gaps[0].detail
    # The generic operator-approval workflow has always required the
    # success-criteria page even though legacy direct mission signing permits it
    # to remain absent. Preserve that workflow policy after delegating the
    # shared physical-content checks above.
    if draft.success is None:
        return False, (
            "Success criteria not authored — complete the "
            "success page before signing."
        )
    from .reference_trajectory import mission_reference_binding_issue
    reference_issue = mission_reference_binding_issue(
        snapshot.get("trajectory")
    )
    if reference_issue is not None:
        return False, str(reference_issue["message"])
    return True, ""


# J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for Stage-3 GNC.
#
# The canonical GNC draft authoring-card set. Mirrors the TS
# ``GNC_AUTHORING_PAGE_SLUGS`` in ``web/src/types/gnc.ts`` and the registry.
# The retired ``/stage/gnc/tuning`` route is a legacy redirect alias only.
# Flight Params is ParameterStore-backed and signed/audited outside
# ``gnc.draft``, so it is intentionally excluded from this GNC YAML gate.
#
# Rule #14 parity: this set MUST equal the TS constant exactly. The
# COMPLETION_RATIO_REGISTRY.yaml ``gnc-sign.authoring_pages`` entry is
# the cross-surface source of truth checked by
# ``tools/check_completion_ratio_transparency.py``.
GNC_AUTHORING_PAGES: frozenset = frozenset({
    "sensors",       # Page 3.1 Sensors
    "navigation",    # Page 3.2 Navigation
    "guidance",      # Page 3.3 Guidance
    "seeker",        # Page 3.3b Seeker
    "control",       # Page 3.4 Control
    "allocation",    # Page 3.5 Allocation
    "discrete-commands",  # Logical stage separation / next-ignition design
})

_GNC_NAV_PERSIST_DIMS: Dict[str, tuple[int, int]] = {
    "ekf15": (15, 6),
    "ekf22": (22, 10),
}


def _finite_float_list(value: Any, expected_len: int) -> bool:
    if not isinstance(value, list) or len(value) != expected_len:
        return False
    return all(
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(float(x))
        for x in value
    )


def _has_control_gains(ctrl: Dict[str, Any]) -> bool:
    gains = ctrl.get("gains")
    if not isinstance(gains, dict):
        return False
    return all(
        isinstance(gains.get(k), (int, float))
        and not isinstance(gains.get(k), bool)
        and math.isfinite(float(gains.get(k)))
        for k in ("kp", "ki", "kd")
    )


def _normalize_gnc_authoring_visits(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    out: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        if item in GNC_AUTHORING_PAGES:
            out.add(item)
    return out


def _check_gnc_signable(
    snapshot: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Server mirror of `validateGncSignOff`."""
    if snapshot is None:
        return True, ""
    if not isinstance(snapshot, dict):
        return False, "No GNC draft."
    nav = snapshot.get("navigation")
    if not isinstance(nav, dict) or nav.get("backend") is None:
        return False, (
            "Navigation backend not selected — choose one on "
            "Page 3.2 before signing."
        )
    nav_backend = str(nav.get("backend"))
    nav_dims = _GNC_NAV_PERSIST_DIMS.get(nav_backend)
    if nav_dims is not None:
        need_q, need_r = nav_dims
        if not _finite_float_list(nav.get("q"), need_q):
            return False, (
                f"Navigation {nav_backend} design Q must contain {need_q} "
                "finite entries before signing."
            )
        if not _finite_float_list(nav.get("r"), need_r):
            return False, (
                f"Navigation {nav_backend} design R must contain {need_r} "
                "finite entries before signing."
            )
    fused_reserve = snapshot.get("gncMode") == "fused-reserve"
    if not fused_reserve and snapshot.get("guidance") is None:
        return False, (
            "Guidance not authored — configure the guidance program on "
            "Page 3.5 before signing."
        )
    ctrl = snapshot.get("control")
    if not fused_reserve and (
        not isinstance(ctrl, dict) or ctrl.get("backend") is None
    ):
        return False, (
            "Control backend not selected — choose one on "
            "Page 3.4 before signing."
        )
    if not fused_reserve and not _has_control_gains(ctrl):
        return False, (
            "Control fallback gains are missing — choose a control backend "
            "again or apply the catalog recommendation before signing."
        )
    alloc = snapshot.get("allocation")
    if not fused_reserve and (
        not isinstance(alloc, dict) or alloc.get("backend") is None
    ):
        return False, (
            "Allocation backend not selected — choose one on "
            "Page 3.6 before signing."
        )
    discrete_commands = snapshot.get("discreteCommands")
    if not isinstance(discrete_commands, dict):
        return False, (
            "Discrete commands not configured — review stage separation "
            "and next-stage ignition before signing."
        )
    try:
        from .gnc_config import GncDiscreteCommandsConfig

        GncDiscreteCommandsConfig.model_validate(discrete_commands)
    except (ImportError, ValueError) as exc:
        return False, f"Discrete commands are invalid: {exc}"
    return True, ""


@dataclass(frozen=True)
class _HardwareApprovalEvaluation:
    ok: bool
    reason: str = ""
    waivers: tuple["HardwareFindingWaiverRecord", ...] = ()


def _hardware_finding_projection(record: Any) -> list[dict[str, Any]]:
    """Project durable findings into the generated cross-language contract."""
    validation_result = getattr(record, "validation_result", None)
    raw_findings = getattr(validation_result, "findings", None)
    if raw_findings is None and isinstance(validation_result, dict):
        raw_findings = validation_result.get("findings")
    if raw_findings is None:
        return []
    if not isinstance(raw_findings, list):
        raise ValueError("hardware validation findings are not a list")

    projected: list[dict[str, Any]] = []
    for finding in raw_findings:
        if isinstance(finding, dict):
            read = finding.get
        else:
            read = lambda name, default=None: getattr(finding, name, default)
        projected.append(
            {
                "code": read("code"),
                "severity": read("severity"),
                "fieldPath": read("field_path"),
                "nodeId": read("node_id"),
                "edgeId": read("edge_id"),
            }
        )
    return projected


def _hardware_waiver_key(record: Dict[str, Any], *, code_field: str) -> tuple[Any, ...]:
    return (
        record.get(code_field),
        record.get("fieldPath"),
        record.get("nodeId"),
        record.get("edgeId"),
    )


def _evaluate_hardware_signable(
    snapshot: Optional[Dict[str, Any]],
    *,
    actor: Optional[str] = None,
    artifact_hash: Optional[str] = None,
    waiver_timestamp: Optional[datetime] = None,
) -> _HardwareApprovalEvaluation:
    """Resolve identity + waiver policy against server-owned Stage-6 truth.

    The structural identity/finding/waiver decision is generated from
    ``shared/contracts/hardware_approval_gate_v1.json`` for both languages.
    This server layer adds the authority checks that cannot exist in a browser:
    exact durable-record identity, owner, artifact hash, signature, and the
    current server-authored finding set.  Warning waivers are persisted only
    after those checks pass; an error is never waivable.
    """
    structural_ok, structural_reason = validate_hardware_approval_payload(snapshot)
    if not structural_ok:
        return _HardwareApprovalEvaluation(False, structural_reason)
    assert snapshot is not None  # narrowed by the generated validator

    configuration_id = snapshot["configurationId"]
    version = snapshot["version"]
    configuration_hash = snapshot["configurationHash"]
    topology_fingerprint = snapshot["topologyFingerprint"]
    signed_hash = snapshot["signedHash"]

    from . import hardware_configurations, hw_build

    try:
        record = hardware_configurations.read_hardware_configuration(configuration_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            return _HardwareApprovalEvaluation(
                False,
                f"Hardware configuration {configuration_id!r} does not exist.",
            )
        return _HardwareApprovalEvaluation(
            False,
            "Hardware configuration authority lookup failed: "
            f"HTTP {exc.status_code}.",
        )
    except (
        sqlite3.Error,
        hardware_configurations.HardwareConfigurationRecordCorruptError,
    ) as exc:
        return _HardwareApprovalEvaluation(
            False,
            "Hardware configuration authority store is unavailable or corrupt: "
            f"{type(exc).__name__}.",
        )
    if (
        record.version != version
        or record.configuration_hash != configuration_hash
        or record.topology_fingerprint != topology_fingerprint
        or record.signed_hash != signed_hash
        or record.signed_at is None
        or record.signature_b64 is None
    ):
        return _HardwareApprovalEvaluation(
            False,
            "Hardware configuration identity is stale, mismatched, or unsigned. "
            "Refresh Stage 6 and sign the exact current configuration.",
        )
    if actor is not None and record.owner_actor != actor:
        return _HardwareApprovalEvaluation(
            False,
            "The signed HardwareConfigurationV2 belongs to another actor; "
            "approval cannot transfer artifact authority between owners.",
        )
    if actor is not None and artifact_hash != record.signed_hash:
        return _HardwareApprovalEvaluation(
            False,
            "Approval artifactHash must exactly equal the canonical Stage-6 "
            "signedHash returned by the server.",
        )
    if actor is not None:
        try:
            hardware_configurations.verify_hardware_configuration_authority(record)
        except HTTPException as exc:
            return _HardwareApprovalEvaluation(
                False,
                "Hardware configuration live authority verification failed: "
                f"HTTP {exc.status_code}: {exc.detail}.",
            )
        except (
            hardware_configurations.HardwareConfigurationArtifactVerificationError,
            hw_build.SigningKeyConfigurationError,
        ) as exc:
            return _HardwareApprovalEvaluation(
                False,
                "Hardware configuration cryptographic authority verification "
                f"failed: {exc}.",
            )

    try:
        canonical_findings = _hardware_finding_projection(record)
    except ValueError as exc:
        return _HardwareApprovalEvaluation(
            False,
            f"Hardware configuration validation record is corrupt: {exc}.",
        )
    authoritative_payload = {
        "configurationId": configuration_id,
        "version": version,
        "configurationHash": configuration_hash,
        "topologyFingerprint": topology_fingerprint,
        "signedHash": signed_hash,
        "findings": canonical_findings,
        "waivers": snapshot.get("waivers", []),
    }
    authority_ok, authority_reason = validate_hardware_approval_payload(
        authoritative_payload
    )
    if not authority_ok:
        return _HardwareApprovalEvaluation(False, authority_reason)

    raw_waivers = snapshot.get("waivers", [])
    if not raw_waivers:
        return _HardwareApprovalEvaluation(True)
    if actor is None:
        return _HardwareApprovalEvaluation(
            False,
            "Hardware warning waivers require an authenticated server actor.",
        )
    timestamp = waiver_timestamp or datetime.now(timezone.utc)
    warning_by_key = {
        _hardware_waiver_key(finding, code_field="code"): finding
        for finding in canonical_findings
        if finding.get("severity") == "warning"
    }
    records: list[HardwareFindingWaiverRecord] = []
    for waiver in raw_waivers:
        warning = warning_by_key[
            _hardware_waiver_key(waiver, code_field="findingCode")
        ]
        records.append(
            HardwareFindingWaiverRecord(
                findingCode=warning["code"],
                fieldPath=warning.get("fieldPath"),
                nodeId=warning.get("nodeId"),
                edgeId=warning.get("edgeId"),
                reason=waiver["reason"].strip(),
                actor=actor,
                timestamp=timestamp,
            )
        )
    return _HardwareApprovalEvaluation(True, waivers=tuple(records))


def _check_hardware_signable(
    snapshot: Optional[Dict[str, Any]],
    *,
    actor: Optional[str] = None,
    artifact_hash: Optional[str] = None,
) -> tuple[bool, str]:
    """Compatibility wrapper around the generated + authoritative evaluator."""
    evaluation = _evaluate_hardware_signable(
        snapshot,
        actor=actor,
        artifact_hash=artifact_hash,
    )
    return evaluation.ok, evaluation.reason


# Canonical Stage-7 probe ids — mirrors `ValidateDraft.suites` + the
# TS `VALIDATE_PROBES_CANONICAL` (closed set of 4).
_VALIDATE_PROBES_CANONICAL: tuple[str, ...] = (
    "sensor_calibration",
    "actuator_latency",
    "power_budget",
    "telemetry_link",
)


def _check_validate_signable(
    snapshot: Optional[Dict[str, Any]],
) -> tuple[bool, str]:
    """Server mirror of `validateValidateSignOff` (mirrors verify)."""
    if snapshot is None:
        return True, ""
    if not isinstance(snapshot, dict):
        return False, "No validate draft."
    if not snapshot.get("lastAggregateJobId"):
        return False, "No validate run yet. Run all 4 probes first, then re-acknowledge."
    aggregate = snapshot.get("lastOverallStatus")
    if aggregate is None:
        return False, (
            "Aggregate validate status not recorded — the run produced "
            "no overall verdict. Re-run before signing."
        )
    if aggregate == "fail":
        return False, (
            "Aggregate validate status is FAIL. Investigate the failing "
            "probe(s) + re-run before signing."
        )
    if aggregate == "error":
        return False, (
            "Aggregate validate status is ERROR (a probe crashed). Re-run "
            "after fixing the underlying error."
        )
    if aggregate == "skip":
        return False, (
            "Aggregate validate status is SKIP. The probes never ran — "
            "re-run all 4 before signing."
        )
    if aggregate != "pass":
        return False, (
            f'Aggregate validate status is "{aggregate}" — only "pass" '
            "can sign the certification chain."
        )
    suites = snapshot.get("suites")
    if not isinstance(suites, dict):
        return False, (
            "Validate draft has no per-probe block — the wire shape is "
            "broken; reload the page."
        )
    for pid in _VALIDATE_PROBES_CANONICAL:
        probe = suites.get(pid)
        if not isinstance(probe, dict):
            return False, (
                f'Validate draft is missing the "{pid}" probe entry — '
                "reload the page."
            )
        status = probe.get("status")
        if status == "fail":
            failed = probe.get("failed", 0)
            return False, (
                f'Probe "{pid}" status is FAIL ({failed} failed). Fix the '
                "cause + re-run before signing."
            )
        if status == "error":
            return False, (
                f'Probe "{pid}" status is ERROR (execution crashed). '
                "Investigate + re-run."
            )
        if status in ("idle", "running"):
            return False, (
                f'Probe "{pid}" status is "{status}" — every probe must '
                "finish PASS before signing. Re-run all 4 if needed."
            )
        if status == "skip":
            return False, (
                f'Probe "{pid}" status is SKIP — every certification probe '
                "must run before signing. Remove the skip + re-run."
            )
    return True, ""


# Single source of truth (Rule #23): stageId → (validator, audit-note
# suffix). Active single-approver stages dispatch through `_enforce_rule50`
# server-side (defense-in-depth behind the frontend ApprovalGate).
_RULE50_VALIDATORS: Dict[str, tuple[Any, str]] = {
    "vehicle": (_check_vehicle_signable, "vehicle_signable"),
    "mission": (_check_mission_signable, "mission_signable"),
    "gnc": (_check_gnc_signable, "gnc_signable"),
    "simulate": (_check_simulate_signable, "simulate_signable"),
    "verify": (_check_verify_signable, "verify_signable"),
    "hardware": (_check_hardware_signable, "hardware_signable"),
    "validate": (_check_validate_signable, "validate_signable"),
}


def _enforce_rule50(
    actor: str,
    body: "ApprovalRequest",
) -> tuple["HardwareFindingWaiverRecord", ...]:
    """Run the Rule #50 content validator for `body.stageId`.

    On rejection: write a `reject` audit row (Rule #13 fail-loud — the
    attempted approval + the exact blocking rule are visible to the
    security reviewer) then raise HTTP 422 with the operator-readable
    reason. On accept (or an unknown stage): return silently. The audit
    write failing must NOT mask the reject — the 422 still fires.
    """
    entry = _RULE50_VALIDATORS.get(body.stageId)
    if entry is None:
        return ()
    validator, note = entry
    if body.stageId == "hardware":
        hardware_evaluation = _evaluate_hardware_signable(
            body.verdictSnapshot,
            actor=actor,
            artifact_hash=body.artifactHash,
        )
        ok, reason = hardware_evaluation.ok, hardware_evaluation.reason
    elif body.stageId == "verify":
        ok, reason = _check_verify_signable(
            body.verdictSnapshot,
            actor=actor,
            artifact_hash=body.artifactHash,
        )
    else:
        ok, reason = validator(body.verdictSnapshot)
    if ok:
        return hardware_evaluation.waivers if body.stageId == "hardware" else ()
    try:
        append_internal(
            actor=actor,
            stageId=body.stageId,
            pageNumber=body.pageNumber,
            action="reject",
            summary=f"Rule #50 reject: {reason[:200]}",
            artifactHash=body.artifactHash,
            notes=f"server_side_validator={note}",
        )
    except Exception:  # noqa: BLE001 — audit failure must not mask the real reject
        logger.exception(
            "Rule #50 %s-reject audit row write failed (actor=%s, page=%s); "
            "reject still enforced via 422",
            body.stageId, actor, body.pageNumber,
        )
    raise HTTPException(status_code=422, detail=reason)


def _enforce_rule82(actor: str, body: "ApprovalRequest") -> None:
    """J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for GNC.

    After the Rule #50 content gate passes, check whether the operator
    visited all GNC authoring cards before signing. If the draft's
    ``visitedPages`` covers fewer than all of ``GNC_AUTHORING_PAGES``
    AND ``body.acknowledgePartial`` is false, refuse with 422 + the
    Rule #82 envelope (listing the skipped cards + the ratio).

    Mirrors the vehicle/mission Rule #82 gates in their dedicated sign
    endpoints. GNC uses the generic approval endpoint, so this check
    lives here and is dispatched only when ``stageId == 'gnc'``.

    On rejection: write a ``reject`` audit row (Rule #13) then raise
    HTTP 422 with the structured envelope.
    """
    if body.stageId != "gnc":
        return
    snapshot = body.verdictSnapshot
    if snapshot is None or not isinstance(snapshot, dict):
        return  # Rule #50 already handles None snapshot
    visited_set = _normalize_gnc_authoring_visits(snapshot.get("visitedPages"))
    visited_sorted = sorted(visited_set)
    skipped_sorted = sorted(GNC_AUTHORING_PAGES - visited_set)
    total = len(GNC_AUTHORING_PAGES)
    ratio = (len(visited_sorted) / total) if total > 0 else 1.0
    if ratio >= 1.0:
        return
    if body.acknowledge_partial:
        return
    reason = (
        f"operator visited {len(visited_sorted)} of {total} GNC "
        f"authoring cards — the {len(skipped_sorted)} skipped card(s) "
        f"would silently fall back to defaults. Visit them, OR re-issue "
        f"this sign with `acknowledgePartial=true` to seal a partial "
        f"GNC config explicitly."
    )
    try:
        append_internal(
            actor=actor,
            stageId=body.stageId,
            pageNumber=body.pageNumber,
            action="reject",
            summary=f"Rule #82 reject: {reason[:200]}",
            artifactHash=body.artifactHash,
            notes=(
                f"server_side_validator=rule82_gnc "
                f"completion={len(visited_sorted)}/{total} "
                f"skipped=[{','.join(skipped_sorted)}]"
            ),
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "Rule #82 gnc-reject audit row write failed (actor=%s, page=%s); "
            "reject still enforced via 422",
            body.stageId, actor, body.pageNumber,
        )
    raise HTTPException(
        status_code=422,
        detail={
            "message": (
                "sign blocked: GNC authoring incomplete "
                "(Rule #82 — Completion-Ratio Transparency)"
            ),
            "reason": reason,
            "rule": "Rule #82 — Completion-Ratio Transparency",
            "visited_pages": visited_sorted,
            "skipped_pages": skipped_sorted,
            "total_pages": total,
            "ratio": ratio,
            "remediation": (
                "open the skipped pages and adjust any defaults you "
                "accept (or accept them by leaving the page) before "
                "re-signing, OR re-issue Sign with "
                "acknowledgePartial=true to seal explicitly."
            ),
        },
    )


def _enforce_gnc_occ(actor: str, body: "ApprovalRequest") -> None:
    """J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) for GNC.

    After the Rule #50 content gate and Rule #82 completion-ratio gate
    pass, check that the GNC draft version the operator reviewed still
    matches the live server version. If another tab/session PATCHed the
    draft after the operator last fetched it, the sign is refused with
    409 — preventing a stale snapshot from being sealed as an auditable
    artifact.

    Only dispatched when ``stageId == 'gnc'``. If ``draftId`` or
    ``expectedVersion`` is None (pre-OCC callers), the check is skipped
    for backward compatibility — the same lenient posture vehicles.py
    uses for external API callers that omit ``If-Match``.
    """
    if body.stageId != "gnc":
        return
    if body.draft_id is None or body.expected_version is None:
        return

    from .gnc import peek_draft_version

    live_version = peek_draft_version(body.draft_id)
    if live_version is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": (
                    "sign blocked: GNC draft record not found on server"
                ),
                "reason": (
                    f"draftId '{body.draft_id}' does not exist — the "
                    f"server may have restarted (in-memory store). "
                    f"Re-create the draft and try again."
                ),
                "rule": "Rule #70 — Workflow Atomicity Discipline",
                "draft_id": body.draft_id,
            },
        )
    if body.expected_version < live_version:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "sign blocked: GNC draft version mismatch "
                    "(concurrent edit detected)"
                ),
                "reason": (
                    f"client expected version {body.expected_version}, "
                    f"server has {live_version} — another tab/session "
                    f"saved changes after you last fetched the draft. "
                    f"Refetch the draft, review the changes, then re-sign."
                ),
                "rule": "Rule #70 — Workflow Atomicity Discipline",
                "stored_version": live_version,
                "expected_version": body.expected_version,
                "draft_id": body.draft_id,
            },
        )


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# Challenge lifetime — long enough for a YubiKey touch + slow connection,
# short enough that a leaked challenge can't be replayed hours later.
CHALLENGE_TTL_SEC = 90
StageId = Literal[
    "vehicle",
    "mission",
    "gnc",
    "simulate",
    "verify",
    "hardware",
    "validate",
    "burn",
]


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class ChallengeRequest(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing challenge request from ApprovalGate."""
    model_config = ConfigDict(populate_by_name=True)

    stageId: StageId = Field(..., **audience("operator"))
    pageNumber: str = Field(
        ...,
        description="e.g. '5.5', '8.5'",
        **audience("operator"),
    )
    artifactHash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        **audience("operator"),
    )
    summary: Optional[str] = Field(None, max_length=240, **audience("operator"))
    verdictSnapshot: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    acknowledge_partial: bool = Field(
        False,
        alias="acknowledgePartial",
        **audience("operator"),
    )
    draft_id: Optional[str] = Field(None, alias="draftId", **audience("operator"))
    expected_version: Optional[int] = Field(
        None,
        alias="expectedVersion",
        **audience("operator"),
    )


class ChallengeResponse(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing challenge response."""
    challenge: str = Field(
        ...,
        description="Base64 of 32 random bytes",
        **audience("operator"),
    )
    expiresAt: float = Field(..., **audience("operator"))
    assertion: str = Field(
        ...,
        description="Ed25519-signed one-time approval intent",
        **audience("operator"),
    )


class HardwareFindingWaiverRecord(BaseModel):
    """Durable, server-attributed acknowledgement of one warning finding."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    finding_code: str = Field(
        ...,
        alias="findingCode",
        min_length=1,
        **audience("operator"),
    )
    field_path: Optional[str] = Field(
        None,
        alias="fieldPath",
        **audience("operator"),
    )
    node_id: Optional[str] = Field(
        None,
        alias="nodeId",
        **audience("operator"),
    )
    edge_id: Optional[str] = Field(
        None,
        alias="edgeId",
        **audience("operator"),
    )
    reason: str = Field(
        ...,
        min_length=1,
        max_length=500,
        **audience("operator"),
    )
    actor: str = Field(..., min_length=1, **audience("operator"))
    timestamp: datetime = Field(..., **audience("operator"))

    @field_validator("timestamp")
    @classmethod
    def _timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("waiver timestamp must include a timezone")
        return value


class ApprovalRequest(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing approval submission from ApprovalGate."""
    model_config = ConfigDict(populate_by_name=True)

    stageId: StageId = Field(..., **audience("operator"))
    pageNumber: str = Field(..., **audience("operator"))
    challenge: str = Field(..., **audience("operator"))
    # Ed25519 approval intent minted by the challenge endpoint. Submission
    # verifies its signature and exact binding to every reviewed field.
    assertion: str = Field(..., **audience("operator"))
    artifactHash: Optional[str] = Field(None, **audience("operator"))
    summary: str = Field(..., max_length=240, **audience("operator"))
    # J-R7.RULE50.1 — D5 founding closure (Rule #50 backend mirror).
    #
    # For `simulate`, the frontend sends the rendered verdict and the server
    # mirrors its Rule #50 checks. For `verify`, this object may contain only
    # a job locator: the server reloads the durable signed report and does not
    # trust browser-supplied suite or acceptance status fields.
    #
    # Defense-in-depth: the frontend gate (ApprovalGate.vue
    # `:validator` prop) already blocks the sign on the same rules.
    # The backend mirror catches the case where an attacker (or a
    # custom HTTP client) bypasses the gate and POSTs directly. For
    # Other stage-specific validators consume the fields documented by their
    # own workflow contracts.
    #
    # Free-form `Dict[str, Any]` because RunVerdict is a UI-shape
    # object owned by the frontend; the backend doesn't pin its
    # Pydantic schema (the validator reads only the keys it needs).
    verdictSnapshot: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "Stage-specific approval context. For verify, only "
            "lastAggregateJobId is accepted as a locator; all authority is "
            "reloaded from the durable signed server report."
        ),
        **audience("operator"),
    )
    # J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for GNC.
    # When stageId='gnc', the server checks the draft's `visitedPages`
    # against `GNC_AUTHORING_PAGES`. If the ratio < 1.0 and this field is
    # false, the sign is refused with 422 + the Rule #82 envelope. The
    # frontend forwards the operator's CompletionMeter checkbox; external
    # API callers default to false. Other stages ignore this field.
    acknowledge_partial: bool = Field(
        False,
        alias="acknowledgePartial",
        description=(
            "Rule #82 — when stageId='gnc', the operator's explicit "
            "acknowledgement that the GNC draft is partial (some "
            "authoring cards were not visited). Required to sign when "
            "completion ratio < 1.0. Other stages ignore this field."
        ),
        **audience("operator"),
    )
    # J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) for GNC. When
    # stageId='gnc', the server checks that the draft version the
    # operator reviewed matches the live server version. If another
    # tab/session PATCHed the draft after the operator last fetched it,
    # the sign is refused with 409 — preventing a stale snapshot from
    # being sealed. ``draftId`` is the GNC draft record id; ``expectedVersion``
    # is the version the client last saw. Both default to None for
    # backward compat (pre-OCC callers).
    draft_id: Optional[str] = Field(
        None,
        alias="draftId",
        description=(
            "Rule #70 — when stageId='gnc', the server-side GNC draft "
            "record id. Required for OCC enforcement."
        ),
        **audience("operator"),
    )
    expected_version: Optional[int] = Field(
        None,
        alias="expectedVersion",
        description=(
            "Rule #70 — when stageId='gnc', the version the client last "
            "saw. If the server's version is higher, the sign is refused "
            "with 409 (stale snapshot)."
        ),
        **audience("operator"),
    )



class ApprovalResponse(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing approval result."""
    ok: bool = Field(..., **audience("operator"))
    auditId: str = Field(..., **audience("operator"))
    waivers: List[HardwareFindingWaiverRecord] = Field(
        default_factory=list,
        description=(
            "Server-attributed durable hardware warning waivers recorded with "
            "this approval. Empty for every other stage."
        ),
        **audience("operator"),
    )


_HARDWARE_WAIVERS_NOTES_MARKER = " hardware_waivers_json="


class HardwareWaiverRecordCorruptError(RuntimeError):
    """A persisted hardware waiver record cannot be decoded or validated."""


def serialize_hardware_waiver_records(
    records: tuple[HardwareFindingWaiverRecord, ...],
) -> str:
    """Return the canonical audit-note suffix for typed waiver records."""
    if not records:
        return ""
    durable = [record.model_dump(mode="json", by_alias=True) for record in records]
    return _HARDWARE_WAIVERS_NOTES_MARKER + json.dumps(
        durable,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def parse_hardware_waiver_records(
    notes: Optional[str],
) -> tuple[HardwareFindingWaiverRecord, ...]:
    """Rehydrate typed waiver records from the durable audit notes column.

    The audit chain is the existing SQLite write-through authority store.  The
    compact JSON suffix is part of the hashed audit entry, so modifying a
    reason/actor/timestamp is detected by chain verification. Corruption is
    fail-loud rather than silently dropping an official waiver (Rule #66).
    """
    if notes is None or _HARDWARE_WAIVERS_NOTES_MARKER not in notes:
        return ()
    raw = notes.split(_HARDWARE_WAIVERS_NOTES_MARKER, 1)[1]
    try:
        decoded = json.loads(raw)
        if not isinstance(decoded, list):
            raise TypeError("hardware waiver payload must be a list")
        return tuple(HardwareFindingWaiverRecord.model_validate(item) for item in decoded)
    except (json.JSONDecodeError, TypeError, ValidationError) as exc:
        raise HardwareWaiverRecordCorruptError(
            "persisted hardware waiver record is corrupt"
        ) from exc


# ---------------------------------------------------------------------------
# In-memory state (thread-safe)
# ---------------------------------------------------------------------------
_LOCK = threading.Lock()

@dataclass(frozen=True)
class _ChallengeRecord:
    actor: str
    stage_id: str
    page_number: str
    challenge: str
    intent_digest: str
    signed_assertion: str
    expires_at: float


# Issued one-time signed intents keyed by `(actor, stageId, challenge)`.
_CHALLENGES: Dict[str, _ChallengeRecord] = {}

def _challenge_key(actor: str, stage_id: str, challenge: str) -> str:
    return f"{actor}|{stage_id}|{challenge}"


def _purge_expired_challenges(now: float) -> None:
    """Drop expired challenges. Caller must hold `_LOCK`."""
    dead = [k for k, record in _CHALLENGES.items() if record.expires_at < now]
    for k in dead:
        _CHALLENGES.pop(k, None)


def _intent_digest(
    *,
    actor: str,
    stage_id: str,
    page_number: str,
    artifact_hash: Optional[str],
    summary: Optional[str],
    verdict_snapshot: Optional[Dict[str, Any]],
    acknowledge_partial: bool,
    draft_id: Optional[str],
    expected_version: Optional[int],
) -> str:
    if artifact_hash is not None:
        try:
            decoded_hash = bytes.fromhex(artifact_hash)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail="artifactHash must be hexadecimal SHA-256",
            ) from exc
        if len(decoded_hash) != 32:
            raise HTTPException(
                status_code=422,
                detail="artifactHash must be hexadecimal SHA-256",
            )
    material = {
        "acknowledgePartial": acknowledge_partial,
        "actor": actor,
        "artifactHash": artifact_hash,
        "draftId": draft_id,
        "expectedVersion": expected_version,
        "pageNumber": page_number,
        "stageId": stage_id,
        "summary": summary,
        "verdictSnapshot": verdict_snapshot,
    }
    try:
        canonical = json.dumps(
            material,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail="approval context must be finite canonical JSON",
        ) from exc
    return hashlib.sha256(canonical).hexdigest()


def _sign_approval_intent(
    *,
    actor: str,
    stage_id: str,
    challenge: str,
    intent_digest: str,
    expires_at: float,
) -> str:
    payload = {
        "actor": actor,
        "challenge": challenge,
        "expiresAtMs": int(expires_at * 1000),
        "intentDigest": intent_digest,
        "stageId": stage_id,
        "type": "m13.approval-intent",
        "version": 1,
    }
    canonical = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    signature = _audit_mod.sign_bytes(canonical)
    if signature is None:
        raise HTTPException(
            status_code=503,
            detail="approval signing key is unavailable",
        )
    return f"{_b64(canonical)}.{signature}"


def _verify_signed_intent(assertion: str, record: _ChallengeRecord) -> None:
    if not hmac.compare_digest(assertion, record.signed_assertion):
        raise HTTPException(
            status_code=400,
            detail="approval assertion was not issued for this challenge",
        )
    try:
        encoded_payload, signature = assertion.split(".", 1)
        canonical = _b64lib.urlsafe_b64decode(
            encoded_payload + "=" * (-len(encoded_payload) % 4)
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="malformed approval assertion") from exc
    if not _audit_mod.verify_bytes(canonical, signature):
        raise HTTPException(
            status_code=400,
            detail="approval assertion signature is invalid",
        )
    try:
        payload = json.loads(canonical)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="malformed approval assertion") from exc
    expected = {
        "actor": record.actor,
        "challenge": record.challenge,
        "expiresAtMs": int(record.expires_at * 1000),
        "intentDigest": record.intent_digest,
        "stageId": record.stage_id,
        "type": "m13.approval-intent",
        "version": 1,
    }
    if payload != expected:
        raise HTTPException(
            status_code=400,
            detail="approval assertion claims do not match the issued intent",
        )


def _reset_for_tests() -> None:
    """Test-only helper — clear one-time active approval challenges."""
    with _LOCK:
        _CHALLENGES.clear()


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------
router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.post("/challenge", response_model=ChallengeResponse)
def challenge(
    body: ChallengeRequest,
    actor: str = Depends(current_user),
) -> ChallengeResponse:
    """Mint a fresh challenge for an active approval authority."""
    if body.stageId == "burn":
        reject_flight_execution_v2("burn_approve")

    if body.artifactHash is None or body.summary is None:
        raise HTTPException(
            status_code=422,
            detail="signed approval challenge requires artifactHash and summary",
        )

    raw = secrets.token_bytes(32)
    chal_b64 = _b64(raw)
    expires_at = time.time() + CHALLENGE_TTL_SEC
    intent_digest = _intent_digest(
        actor=actor,
        stage_id=body.stageId,
        page_number=body.pageNumber,
        artifact_hash=body.artifactHash,
        summary=body.summary,
        verdict_snapshot=body.verdictSnapshot,
        acknowledge_partial=body.acknowledge_partial,
        draft_id=body.draft_id,
        expected_version=body.expected_version,
    )
    assertion = _sign_approval_intent(
        actor=actor,
        stage_id=body.stageId,
        challenge=chal_b64,
        intent_digest=intent_digest,
        expires_at=expires_at,
    )
    record = _ChallengeRecord(
        actor=actor,
        stage_id=body.stageId,
        page_number=body.pageNumber,
        challenge=chal_b64,
        intent_digest=intent_digest,
        signed_assertion=assertion,
        expires_at=expires_at,
    )
    with _LOCK:
        _purge_expired_challenges(time.time())
        _CHALLENGES[_challenge_key(actor, body.stageId, chal_b64)] = record
    return ChallengeResponse(
        challenge=chal_b64,
        expiresAt=expires_at,
        assertion=assertion,
    )


@router.post("", response_model=ApprovalResponse)
def submit(
    body: ApprovalRequest,
    actor: str = Depends(require_role("approver", "flight_director")),
) -> ApprovalResponse:
    """Consume an approval for an active single-approver stage."""
    if body.stageId == "burn":
        reject_flight_execution_v2("burn_approve")
    if body.stageId == "vehicle":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "vehicle_approval_requires_atomic_sign",
                "message": "vehicle approval is owned by the vehicle sign endpoint",
                "reason": (
                    "The generic approval endpoint cannot prove that a vehicle "
                    "record exists, freeze its exact content, and bind the audit "
                    "hash in one operation."
                ),
                "rule": "Rules #3/#50/#70 — single atomic vehicle authority",
                "remediation": (
                    "Call POST /api/vehicles/{vehicle_id}/sign as an approver "
                    "or flight director. That endpoint writes exactly one "
                    "approval row."
                ),
            },
        )
    intent_digest = _consume_challenge(actor, body)

    # Rule #50 backend mirror gate (J-R7.RULE50.1 founding → .3..9 full
    # rollout). Defense-in-depth against an attacker / programmatic client
    # that bypasses the frontend ApprovalGate's `:validator` prop. The
    # per-stage validator re-runs the SAME content-aware checks the gate
    # applies; any rejection writes a `reject` audit row (Rule #13
    # fail-loud) then raises 422 with the same operator-readable reason.
    # All single-approver stages dispatch through the one helper (Rule
    # #23). Burn is contained before it can reach this active path.
    hardware_waivers = _enforce_rule50(actor, body)

    # J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for GNC.
    # After the Rule #50 content gate passes, check whether the operator
    # visited all GNC authoring cards. Only dispatched for stageId='gnc'.
    _enforce_rule82(actor, body)

    # J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) for GNC. After the
    # content + completion gates pass, check that the draft version the
    # operator reviewed still matches the live server version. Only
    # dispatched for stageId='gnc' when draftId + expectedVersion are
    # provided.
    _enforce_gnc_occ(actor, body)

    # J-R7.RULE82.GNC — note the completion projection in the audit row
    # for GNC approvals so post-hoc certification reviewers can grep the
    # signed-but-partial subset without walking every manifest.
    _audit_notes = (
        f"assertion_sha256={hashlib.sha256(body.assertion.encode()).hexdigest()} "
        f"intent_digest={intent_digest}"
    )
    if body.stageId == "gnc" and body.verdictSnapshot is not None:
        _vp = body.verdictSnapshot.get("visitedPages")
        if isinstance(_vp, list):
            _vs = sorted(_normalize_gnc_authoring_visits(_vp))
            _sk = sorted(GNC_AUTHORING_PAGES - set(_vs))
            _audit_notes += f" completion={len(_vs)}/{len(GNC_AUTHORING_PAGES)}"
            if _sk:
                _audit_notes += f" skipped=[{','.join(_sk)}] acknowledged={body.acknowledge_partial}"
    if body.stageId == "gnc" and body.draft_id is not None:
        _audit_notes += f" draftId={body.draft_id} version={body.expected_version}"
    if hardware_waivers:
        _audit_notes += serialize_hardware_waiver_records(hardware_waivers)

    audit = append_internal(
        actor=actor,
        stageId=body.stageId,
        pageNumber=body.pageNumber,
        action="approve",
        summary=body.summary,
        artifactHash=body.artifactHash,
        notes=_audit_notes,
    )
    return ApprovalResponse(
        ok=True,
        auditId=audit.id,
        waivers=list(hardware_waivers),
    )


@router.post("/burn")
def submit_burn(
    _actor: str = Depends(require_role("flight_director")),
) -> None:
    """Stable body-free tombstone for the retired Burn approval path."""
    reject_flight_execution_v2("burn_approve")


@router.post("/certificate")
def issue_certificate(
    _actor: str = Depends(require_role("flight_director")),
) -> None:
    """Stable body-free tombstone for the retired certificate issuer."""
    reject_flight_execution_v2("certificate_issue")


@router.get("/burn/state")
def burn_state(_actor: str = Depends(current_user)) -> None:
    """Stable tombstone; no pending Burn state exists in Phase 0B."""
    reject_flight_execution_v2("burn_state")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _b64(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _consume_challenge(actor: str, body: ApprovalRequest) -> str:
    """Verify exact signed intent, then atomically consume its challenge."""
    now = time.time()
    with _LOCK:
        _purge_expired_challenges(now)
        key = _challenge_key(actor, body.stageId, body.challenge)
        record = _CHALLENGES.get(key)
        if record is None:
            raise HTTPException(status_code=400, detail="unknown or expired challenge")
        if record.page_number != body.pageNumber:
            raise HTTPException(
                status_code=400,
                detail="approval page does not match the issued challenge",
            )
        if not body.assertion:
            raise HTTPException(status_code=400, detail="assertion is required")

        expected_digest = _intent_digest(
            actor=actor,
            stage_id=body.stageId,
            page_number=body.pageNumber,
            artifact_hash=body.artifactHash,
            summary=body.summary,
            verdict_snapshot=body.verdictSnapshot,
            acknowledge_partial=body.acknowledge_partial,
            draft_id=body.draft_id,
            expected_version=body.expected_version,
        )
        if not hmac.compare_digest(expected_digest, record.intent_digest):
            raise HTTPException(
                status_code=400,
                detail="approval content changed after the challenge was issued",
            )
        _verify_signed_intent(body.assertion, record)
        _CHALLENGES.pop(key, None)
        return record.intent_digest
