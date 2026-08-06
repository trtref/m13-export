"""Phase 13 J-13.1 — Verify Backend orchestrator.

Stage 5 of the wizard runs four classes of automated checks against a
vehicle + simulation scenario + rocket triple before the design is allowed into
Validate (Stage 7). Until this module landed, Stage 5 was a 3-page UX
mockup with a fake suite runner; this is the minimal backend that lets
the UI fire real jobs end-to-end.

Suites
------

  * ``property``     — compatibility wire id for a deterministic
                       trajectory-invariant scan (quaternion norm, mass
                       monotonicity, and finite state). It is not a
                       Hypothesis/fuzz campaign.
  * ``differential`` — executable evidence across the selected-vehicle
                       pybind path, native↔Python/pybind↔WASM reference
                       state/control parity, and deterministic production
                       flight-bindings host replay.
  * ``sentinel``     — Config Sentinel: cross-references vehicle and
                       simulation scenario against the rocket catalog and
                       schema, and the actuator library. Mostly real
                       in J-13.1 (the data is already on disk).
  * ``sanitizer``    — project-owned, instrumentation-verified ASan/UBSan and
                       TSan campaign over native simulator/control/concurrency
                       paths.  ELF linkage and binary hashes are signed.

Lifecycle
---------

``queued`` → ``running`` → (``done`` | ``failed``)

Uses a SQLite/WAL write-through job registry; the in-process objects are a
bounded, rehydrated cache only. Jobs and blocking suites execute in dedicated
bounded executors rather than the API event loop. Each state/suite/report
transition is committed before it is published to live WebSocket subscribers.
Signed reports are revalidated on restart.

Endpoints
---------

  * ``POST /api/verify/run``                    — enqueue
  * ``GET  /api/verify/jobs``                   — list (most recent last)
  * ``POST /api/verify/jobs/archive-completed`` — archive terminal jobs
  * ``GET  /api/verify/jobs/{job_id}``          — poll
  * ``GET  /api/verify/jobs/{job_id}/report``   — final aggregated report
  * ``POST /api/verify/jobs/{job_id}/signing-payload`` — freeze exact bytes
  * ``POST /api/verify/jobs/{job_id}/sign``     — sign reviewed preparation
  * ``POST /api/verify/jobs/{job_id}/stream-ticket`` — one-use WS credential
  * ``WS   /api/verify/jobs/{job_id}/stream``   — live events

Every REST endpoint requires authentication; mutation endpoints also require
an execution/signing role. Job reads and stream tickets are owner-scoped.

@req SR-VER-001  Verify Pipeline Orchestrator
@req SR-VER-002  Deterministic Trajectory Invariants
@req SR-VER-003  Executable Runtime Parity Gate
@req SR-VER-004  Config Sentinel             (mostly real here)
@req SR-VER-005  Instrumentation-backed Sanitizer Gate
"""
from __future__ import annotations

import asyncio
import base64
import collections
import concurrent.futures
import hashlib
import hmac
import json
import logging
import math
import os
import re
import selectors
import secrets
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from ._audience import audience  # Rule #47 — UI Exposure Discipline (J-PIPELINE.G5).
from .auth import current_user, require_role

from . import (
    _record_durability,
    acceptance,
    audit,
    batch_runs,
    controls_design,
    gnc,
    missions,
    vehicles,
)


router = APIRouter(prefix="/api/verify", tags=["verify"])
logger = logging.getLogger(__name__)


def _bounded_env_int(
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    """Read an operational bound without permitting an unbounded value."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= parsed <= maximum:
        raise RuntimeError(
            f"{name} must be between {minimum} and {maximum}, got {parsed}"
        )
    return parsed


# Resource-governance contract. These are deliberately hard upper-bounded:
# deployment configuration may tighten/relax within the documented envelope,
# but cannot silently turn Verify into an unbounded process.
_MAX_ACTIVE_JOBS = _bounded_env_int(
    "JIHAD_VERIFY_MAX_ACTIVE_JOBS", 4, minimum=1, maximum=32
)
_MAX_ACTIVE_JOBS_PER_ACTOR = _bounded_env_int(
    "JIHAD_VERIFY_MAX_ACTIVE_JOBS_PER_ACTOR", 2, minimum=1, maximum=16
)
_MAX_STORED_JOBS = _bounded_env_int(
    "JIHAD_VERIFY_MAX_STORED_JOBS", 500, minimum=10, maximum=10000
)
_MAX_STORED_JOBS_PER_ACTOR = _bounded_env_int(
    "JIHAD_VERIFY_MAX_STORED_JOBS_PER_ACTOR", 100, minimum=5, maximum=2000
)
_MAX_ARCHIVED_JOBS = _bounded_env_int(
    "JIHAD_VERIFY_MAX_ARCHIVED_JOBS", 5000, minimum=100, maximum=100000
)
_MAX_PERSISTED_JOB_BYTES = _bounded_env_int(
    "JIHAD_VERIFY_MAX_PERSISTED_JOB_BYTES",
    512 * 1024,
    minimum=64 * 1024,
    maximum=4 * 1024 * 1024,
)
_RUNS_PER_MINUTE = _bounded_env_int(
    "JIHAD_VERIFY_RUNS_PER_MINUTE", 12, minimum=1, maximum=120
)
_MAX_RATE_ACTOR_BUCKETS = _bounded_env_int(
    "JIHAD_VERIFY_MAX_RATE_ACTOR_BUCKETS", 1024, minimum=16, maximum=10000
)
_EXECUTOR_WORKERS = _bounded_env_int(
    "JIHAD_VERIFY_EXECUTOR_WORKERS", 2, minimum=1, maximum=8
)
_MAX_WS_SUBSCRIBERS_PER_JOB = _bounded_env_int(
    "JIHAD_VERIFY_MAX_WS_SUBSCRIBERS_PER_JOB", 8, minimum=1, maximum=64
)
_WS_TICKET_TTL_S = 30.0
_MAX_WS_TICKETS = 256
_VERIFY_SUITE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=_EXECUTOR_WORKERS,
    thread_name_prefix="verify-suite",
)
_VERIFY_JOB_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=_MAX_ACTIVE_JOBS,
    thread_name_prefix="verify-job",
)
_JOB_FUTURES_LOCK = threading.Lock()
_JOB_FUTURES: Dict[str, concurrent.futures.Future[None]] = {}
_RUN_RATE_LOCK = threading.Lock()
_RUN_RATE_BUCKETS: Dict[str, collections.deque[float]] = {}
_WS_TICKET_LOCK = threading.Lock()
_WS_TICKETS: Dict[str, Tuple[str, str, float]] = {}

# Rule #78 — every canonical recipe is immutable once reports exist.  Version
# 5 is the first recipe after Fleet's nested request/report schemas gained
# selectable range/altitude matrix fields.  Historical versions remain
# accepted through explicit dispatch below.
CURRENT_VERIFY_REPORT_HASH_VERSION = 5
SUPPORTED_VERIFY_REPORT_HASH_VERSIONS = frozenset({2, 3, 4, 5})


# ---------------------------------------------------------------------------
# Public enums + report shapes
# ---------------------------------------------------------------------------


class SuiteId(str, Enum):
    PROPERTY = "property"
    DIFFERENTIAL = "differential"
    SENTINEL = "sentinel"
    SANITIZER = "sanitizer"


class SuiteStatus(str, Enum):
    """Per-suite outcome.

    * ``pass``    — every check ok
    * ``fail``    — at least one error-severity issue
    * ``skip``    — suite is unavailable (e.g. sanitizer binaries missing)
    * ``error``   — the suite itself crashed (treated like fail for the
                    overall verdict, but distinguishable in audit)
    """

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"
    ERROR = "error"


class SuiteIssue(BaseModel):
    """One finding from a suite — error/warning/info level.

    Rule #47 (J-PIPELINE.G5) — All 4 fields are operator-facing: the
    Page 5.5 SuiteRunner renders them inline (severity badge + code
    chip + message line + clickable artifact pointer) so the operator
    can triage which suite failed and why before deciding to re-run,
    edit upstream, or escalate to a maintainer.
    """

    severity: str = Field(
        ..., pattern="^(error|warning|info)$",
        **audience("operator"),
    )
    code: str = Field(..., **audience("operator"))
    message: str = Field(..., **audience("operator"))
    artifact: Optional[str] = Field(
        None,
        description=(
            "Free-form pointer back to where the issue originated — "
            "may be a file path, an audit id, or just a logical name."
        ),
        **audience("operator"),
    )


class SuiteReport(BaseModel):
    """One suite's outcome.

    Rule #47 (J-PIPELINE.G5) — Operator-facing: Page 5.5 renders the
    suite name + status badge + per-issue list. The ``metrics`` dict
    is operator-visible too (the diagnostic table at the bottom of
    each suite card) but its inner keys are opaque by design (Rule
    #79 territory — a typed `SuiteMetricsDict` companion is deferred
    in `MOCK_DEBT::verify-suite-metrics-typed-companion-pending`).
    """

    suite: SuiteId = Field(..., **audience("operator"))
    status: SuiteStatus = Field(..., **audience("operator"))
    duration_s: float = Field(..., **audience("operator"))
    cases_total: int = Field(0, ge=0, **audience("operator"))
    cases_passed: int = Field(0, ge=0, **audience("operator"))
    cases_failed: int = Field(0, ge=0, **audience("operator"))
    cases_skipped: int = Field(0, ge=0, **audience("operator"))
    issues: List[SuiteIssue] = Field(
        default_factory=list,
        **audience("operator"),
    )
    metrics: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Suite-specific evidence — e.g. exact-repeatability deltas, "
            "trajectory sample counts, and the executed method/scope. "
            "Free-form by design so "
            "each suite can grow its own dashboard."
        ),
        **audience("operator"),
    )
    summary: str = Field("", **audience("operator"))

    model_config = ConfigDict(use_enum_values=True)


# ---------------------------------------------------------------------------
# Request + response wire types
# ---------------------------------------------------------------------------


class VerifyRunRequest(BaseModel):
    """Body for ``POST /api/verify/run``.

    Rule #47 — all identity and threshold fields are operator-facing inputs.
    The Stage-5 store forwards durable signed Vehicle, SimulationScenario,
    and GNC ids,
    the catalog lineage, and the three explicitly authored time-domain limits.
    """

    vehicle_id: Optional[str] = Field(
        None,
        description="Durable signed vehicle record id",
        **audience("operator"),
    )
    simulation_scenario_id: Optional[str] = Field(
        None,
        description="Durable signed simulation-scenario record id",
        **audience("operator"),
    )
    rocket_id: Optional[str] = Field(
        None,
        description="Catalog rocket lineage id",
        **audience("operator"),
    )
    gnc_id: Optional[str] = Field(
        None,
        description=(
            "Signed GNC draft id whose controller is characterised by the "
            "eight-metric acceptance block. Signing Verify is blocked when "
            "this identity is absent, unsigned, stale, or corrupt."
        ),
        **audience("operator"),
    )
    fleet_job_id: Optional[str] = Field(
        None,
        description=(
            "Durable completed Fleet Acceptance job whose exact request, "
            "cell results, thresholds, and unified verdict are embedded in "
            "the signed Verify report."
        ),
        **audience("operator"),
    )
    acceptance_targets: Optional["VerifyAcceptanceTargets"] = Field(
        None,
        description=(
            "Per-design time-domain limits. They have no universal Jackson "
            "constant and must therefore be supplied explicitly rather than "
            "invented by the server."
        ),
        **audience("operator"),
    )
    suites: List[SuiteId] = Field(
        default_factory=lambda: list(SuiteId),
        min_length=1,
        max_length=8,
        **audience("operator"),
    )

    model_config = ConfigDict(use_enum_values=True)


class VerifyAcceptanceTargets(BaseModel):
    """Operator-owned limits for the three design-specific time metrics."""

    rise_time_max_s: float = Field(..., gt=0.0, le=600.0, **audience("operator"))
    settling_time_max_s: float = Field(
        ..., gt=0.0, le=3600.0, **audience("operator")
    )
    command_to_motion_lag_max_ms: float = Field(
        ..., gt=0.0, le=60000.0, **audience("operator")
    )


class VerifyAcceptanceThresholds(BaseModel):
    """Complete eight-metric gate limits embedded in the signed report."""

    rise_time_max_s: float = Field(..., gt=0.0, le=600.0, **audience("operator"))
    settling_time_max_s: float = Field(
        ..., gt=0.0, le=3600.0, **audience("operator")
    )
    command_to_motion_lag_max_ms: float = Field(
        ..., gt=0.0, le=60000.0, **audience("operator")
    )
    overshoot_max_pct: float = Field(30.0, ge=0.0, **audience("operator"))
    steady_state_error_max_pct: float = Field(
        5.0, ge=0.0, **audience("operator")
    )
    cross_coupling_max_pct: float = Field(
        10.0, ge=0.0, **audience("operator")
    )
    gain_margin_min_db: float = Field(6.0, **audience("operator"))
    phase_margin_min_deg: float = Field(30.0, **audience("operator"))


class VerifyAcceptanceCheck(BaseModel):
    metric: Literal[
        "rise_time_s",
        "settling_time_s",
        "overshoot_pct",
        "steady_state_error_pct",
        "cross_coupling_pct",
        "gain_margin_db",
        "phase_margin_deg",
        "command_to_motion_lag_ms",
    ] = Field(..., **audience("operator"))
    measured: float = Field(..., **audience("operator"))
    comparator: Literal["<=", ">="] = Field(..., **audience("operator"))
    limit: float = Field(..., **audience("operator"))
    passed: bool = Field(..., **audience("operator"))


class VerifyGncAcceptance(BaseModel):
    """Eight-metric evidence bound to one durable signed GNC artifact."""

    evaluation_status: Literal["evaluated", "not_evaluable"] = Field(
        ..., **audience("operator")
    )
    gnc_id: Optional[str] = Field(None, **audience("operator"))
    gnc_signed_hash: Optional[str] = Field(None, **audience("operator"))
    control_backend: Optional[str] = Field(None, **audience("operator"))
    metrics: Optional[acceptance.AcceptanceReport] = Field(
        None, **audience("operator")
    )
    thresholds: Optional[VerifyAcceptanceThresholds] = Field(
        None, **audience("operator")
    )
    checks: List[VerifyAcceptanceCheck] = Field(
        default_factory=list, **audience("operator")
    )
    overall_pass: bool = Field(False, **audience("operator"))
    blockers: List[str] = Field(default_factory=list, **audience("operator"))
    metric_source: str = Field(
        "m13.design canonical controller-characterisation harness",
        description=(
            "Honest provenance: the real selected controller implementation "
            "is characterised on the registered canonical plant. This is not "
            "a claim that the canonical plant is the signed vehicle."
        ),
        **audience("operator"),
    )
    configuration_basis: str = Field(
        "signed GNC backend identity; canonical controller parameterisation",
        **audience("operator"),
    )


class VerifyFleetAcceptance(BaseModel):
    """Durable Fleet evidence copied into the signed Verify artifact."""

    evaluation_status: Literal["evaluated", "not_evaluable"] = Field(
        ..., **audience("operator")
    )
    fleet_job_id: Optional[str] = Field(None, **audience("operator"))
    request: Optional[batch_runs.BatchRunRequest] = Field(
        None, **audience("operator")
    )
    report: Optional[batch_runs.BatchHarnessReportOut] = Field(
        None, **audience("operator")
    )
    evidence_sha256: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )
    overall_pass: bool = Field(False, **audience("operator"))
    blockers: List[str] = Field(default_factory=list, **audience("operator"))


VerifyRunRequest.model_rebuild()


class VerifyJobStatus(BaseModel):
    """Status snapshot returned by the polling endpoint.

    Rule #47 (J-PIPELINE.G5) — All 7 fields are operator-facing: the
    Page 5.5 progress bar reads `suites_done / suites_total` while
    the job streams + renders `error` inline on failure. `started_at`
    + `finished_at` feed the duration readout.
    """

    job_id: str = Field(..., **audience("operator"))
    status: str = Field(
        ...,
        description='"queued" | "running" | "done" | "failed"',
        **audience("operator"),
    )
    suites_total: int = Field(..., **audience("operator"))
    suites_done: int = Field(..., **audience("operator"))
    started_at: Optional[float] = Field(None, **audience("operator"))
    finished_at: Optional[float] = Field(None, **audience("operator"))
    error: Optional[str] = Field(None, **audience("operator"))


class VerifyJobReport(BaseModel):
    """Full final report — only populated once the job finishes.

    The signing fields are populated by
    `POST /api/verify/jobs/{job_id}/sign`
    (J-PIPELINE.RULE75.VERIFY 2026-06-05) when the operator stamps the
    verify outcome as immutable design evidence. Before signing they
    are all None. A signed report is consumed later by FlightRelease
    authority; it does not enter FlightGncPackage or authorize upload or an
    operational mission by itself.
    """

    # Rule #47 (J-PIPELINE.G5) — All 14 fields operator-facing: Page
    # 5.5 main report card + Page 5.5 sign-button + the YAML preview
    # the operator scrolls through. The 4 signing fields are wire
    # output (the backend writes them) but visible to the operator
    # (the Page 5.5 sign button reads `signed_hash` to render the
    # short hash preview after sign).
    job_id: str = Field(..., **audience("operator"))
    overall_status: SuiteStatus = Field(..., **audience("operator"))
    started_at: float = Field(..., **audience("operator"))
    finished_at: float = Field(..., **audience("operator"))
    duration_s: float = Field(..., **audience("operator"))
    vehicle_id: Optional[str] = Field(None, **audience("operator"))
    vehicle_signed_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Signed VehicleDesign provenance pin captured when Verify ran. "
            "The raw vehicle draft never enters a FlightGncPackage or board payload."
        ),
        **audience("operator"),
    )
    simulation_scenario_id: Optional[str] = Field(None, **audience("operator"))
    rocket_id: Optional[str] = Field(None, **audience("operator"))
    gnc_id: Optional[str] = Field(None, **audience("operator"))
    request_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "SHA-256 of the exact canonical VerifyRunRequest snapshot. "
            "Binds the displayed result to the requested identities, suites, "
            "and acceptance targets."
        ),
        **audience("operator"),
    )
    gnc_acceptance: Optional[VerifyGncAcceptance] = Field(
        None, **audience("operator")
    )
    fleet_acceptance: Optional[VerifyFleetAcceptance] = Field(
        None, **audience("operator")
    )
    suites: List[SuiteReport] = Field(..., **audience("operator"))
    audit_id: Optional[str] = Field(
        None,
        description=(
            "Id of the ``approve``/``reject`` row written when the job "
            "finished — anchors the report into the immutable audit chain."
        ),
        **audience("operator"),
    )

    # ── J-PIPELINE.RULE75.VERIFY 2026-06-05 — Rule #75 verify link ─────
    signed_at: Optional[float] = Field(
        None,
        description="Wall-clock UNIX timestamp of the sign call. None until signed.",
        **audience("operator"),
    )
    signed_by: Optional[str] = Field(
        None,
        description="Actor who signed (Bearer-auth subject).",
        **audience("operator"),
    )
    signed_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Hex SHA-256 of the versioned canonical JSON. The envelope "
            "binds the verify outcome, identity, signer, sign time, and "
            "embedded public key; only the resulting hash/signature and "
            "post-sign audit id are excluded. FlightRelease authority binds "
            "this design-evidence hash beside the signed flight packages."
        ),
        **audience("operator"),
    )
    signature: Optional[str] = Field(
        None,
        description=(
            "Base64 Ed25519 signature over the canonical report bytes. "
            "A signed report must always carry this value; signing fails "
            "closed when JIHAD_AUDIT_SIGNING_KEY is unavailable."
        ),
        **audience("operator"),
    )
    signed_hash_algorithm_version: int = Field(
        CURRENT_VERIFY_REPORT_HASH_VERSION,
        description=(
            "Canonical verify-report hash recipe. Version 5 binds the "
            "selectable Fleet range/altitude matrix fields; version 4 is "
            "retained only to authenticate already-persisted reports."
        ),
        **audience("operator"),
    )
    signing_public_key_b64: Optional[str] = Field(
        None,
        description=(
            "Base64 raw Ed25519 public key embedded for restart-safe, "
            "offline verification of this report."
        ),
        **audience("operator"),
    )
    sign_audit_id: Optional[str] = Field(
        None,
        description=(
            "Durable cryptographically signed audit approval that authorizes "
            "this exact signed_hash."
        ),
        **audience("operator"),
    )

    # Historical reports were sealed before Mission was renamed to the
    # simulation-scenario design domain.  Keep the removed JSON key only as
    # private archive-reader state so its original Ed25519 payload remains
    # authenticatable; it is never part of the current API/schema.
    _legacy_mission_id_present: bool = PrivateAttr(default=False)
    _legacy_mission_id: Optional[str] = PrivateAttr(default=None)

    model_config = ConfigDict(use_enum_values=True)


class VerifyJobsListOut(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing list response."""
    jobs: List[VerifyJobStatus] = Field(..., **audience("operator"))


class VerifyJobCreatedOut(BaseModel):
    """Rule #47 (J-PIPELINE.G5) — operator-facing creation response."""
    job_id: str = Field(..., **audience("operator"))
    status: str = Field(..., **audience("operator"))
    suites_total: int = Field(..., **audience("operator"))


class VerifyStreamTicketOut(BaseModel):
    """Short-lived one-use credential for the browser WebSocket handshake."""

    ticket: str = Field(..., min_length=32, **audience("operator"))
    expires_at: float = Field(..., **audience("operator"))


class VerifySigningPayload(BaseModel):
    """Exact durable byte payload an operator must review before signing."""

    preparation_id: str = Field(..., **audience("operator"))
    job_id: str = Field(..., **audience("operator"))
    canonical_json: str = Field(..., **audience("operator"))
    payload_sha256: str = Field(
        ..., min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )
    byte_length: int = Field(..., ge=1, **audience("operator"))
    prepared_at: float = Field(..., **audience("operator"))
    prepared_by: str = Field(..., **audience("operator"))
    signed_hash_algorithm_version: int = Field(
        CURRENT_VERIFY_REPORT_HASH_VERSION,
        **audience("operator"),
    )


class _VerifySigningPreparation(BaseModel):
    payload: VerifySigningPayload
    candidate: VerifyJobReport


# ---------------------------------------------------------------------------
# Suite context + plug-in protocol
# ---------------------------------------------------------------------------


class VerifyContext:
    """Read-only snapshot passed to every suite runner.

    Suites pull what they need (rocket id, vehicle/scenario records) and
    return a ``SuiteReport``. They MUST be pure with respect to ``ctx``
    — mutating shared state would break replay and the audit chain.
    """

    __slots__ = ("rocket_id", "vehicle_id", "simulation_scenario_id",
                 "vehicle_record", "simulation_scenario_record")

    def __init__(
        self,
        rocket_id: Optional[str],
        vehicle_id: Optional[str],
        simulation_scenario_id: Optional[str],
        vehicle_record: Optional[vehicles.VehicleRecord],
        simulation_scenario_record: Optional[missions.SimulationScenarioRecord],
    ) -> None:
        self.rocket_id = rocket_id
        self.vehicle_id = vehicle_id
        self.simulation_scenario_id = simulation_scenario_id
        self.vehicle_record = vehicle_record
        self.simulation_scenario_record = simulation_scenario_record


SuiteRunner = Callable[[VerifyContext], SuiteReport]
"""A suite runner is any callable that takes a :class:`VerifyContext`
and returns a :class:`SuiteReport`. Tests can swap the production
runners for deterministic stubs via :func:`set_suite_runner`."""


# ---------------------------------------------------------------------------
# Suite runners — stubs for J-13.1 (real implementations in J-13.2/13.3)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Property suite — invariant checks over a real trajectory
# ---------------------------------------------------------------------------
#
# Tunables. Conservative defaults so the suite finishes in <500ms with
# the C++ bindings on hand (~30 µs/tick × ~600 ticks ≈ 20ms of pure
# physics; the rest is Pydantic serialization). Tighter tolerances are
# enforced inside ``_invariant_*`` helpers below.

_PROPERTY_DT = 0.01
_PROPERTY_DURATION_S = 6.0
_PROPERTY_QUAT_TOL = 1e-3
"""Per-sample tolerance on ``|‖q‖ - 1|``. RK4 over 6s + dt=0.01 should
keep us well below 1e-4; 1e-3 is the canary."""

_PROPERTY_MASS_TOL = 1e-6
"""Mass non-monotonicity guard. Anything above this signals an
integrator bug (mass should never go up)."""


def _preset_exists(name: str) -> bool:
    """Rule #76 — does the preset / catalog rocket id actually resolve?

    Uses the same ``get_preset`` accessor the simulator itself calls, so a
    ``True`` here guarantees the property / differential suites can really
    BUILD that rocket (existence + buildability, not merely a name match).
    Catches only ``KeyError`` (the documented "unknown preset" raise from
    :func:`presets.get_preset`); a broken registry surfaces later as a
    suite ``error`` via ``_build_property_sim`` rather than being masked
    here (Rule #13).
    """
    try:
        from .presets import get_preset

        get_preset(name)
        return True
    except KeyError:
        return False


def _required_identity_issues(ctx: "VerifyContext") -> List[SuiteIssue]:
    """Validate the complete Verify authority identity, fail-closed.

    This helper is shared by Sentinel, Property and Differential so running a
    suite by itself cannot bypass the identity gate.  In particular, catalog
    I/O failures are errors (not warnings), and a missing/unreadable operator
    vehicle can never select catalog-default physics.
    """
    issues: List[SuiteIssue] = []

    if not ctx.rocket_id:
        issues.append(SuiteIssue(
            severity="error",
            code="MISSING_ROCKET_ID",
            message="rocket_id is required; Verify cannot certify an implicit rocket",
            artifact="rocket_id",
        ))
    if not ctx.vehicle_id:
        issues.append(SuiteIssue(
            severity="error",
            code="MISSING_VEHICLE_ID",
            message="vehicle_id is required and must resolve to a signed vehicle",
            artifact="vehicle_id",
        ))
    if not ctx.simulation_scenario_id:
        issues.append(SuiteIssue(
            severity="error",
            code="MISSING_SIMULATION_SCENARIO_ID",
            message=(
                "simulation_scenario_id is required and must resolve to a "
                "signed simulation scenario"
            ),
            artifact="simulation_scenario_id",
        ))

    # Catalog availability is itself evidence.  An unavailable source of
    # truth must never degrade to a warning followed by PASS (Rules #13/#68).
    try:
        from . import rockets as _rockets

        catalog = _rockets._discover_catalog()  # type: ignore[attr-defined]
        catalog_ids = (
            {str(rocket_id) for rocket_id in catalog.keys()}
            if isinstance(catalog, dict)
            else {str(row["id"]) for row in catalog}
        )
        if ctx.rocket_id and ctx.rocket_id not in catalog_ids:
            issues.append(SuiteIssue(
                severity="error",
                code="UNKNOWN_ROCKET",
                message=f"rocket_id '{ctx.rocket_id}' is not in the catalog",
                artifact=ctx.rocket_id,
            ))
    except Exception as exc:  # noqa: BLE001 — converted to fail-closed evidence
        logger.error("Verify rocket catalog is unavailable", exc_info=exc)
        issues.append(SuiteIssue(
            severity="error",
            code="ROCKET_CATALOG_UNAVAILABLE",
            message=f"could not load rocket catalog: {type(exc).__name__}: {exc}",
            artifact="rocket_catalog",
        ))

    if ctx.vehicle_id:
        if ctx.vehicle_record is None:
            issues.append(SuiteIssue(
                severity="error",
                code="VEHICLE_NOT_FOUND",
                message=f"vehicle_id '{ctx.vehicle_id}' has no durable record",
                artifact=ctx.vehicle_id,
            ))
        else:
            if ctx.vehicle_record.signed_at is None:
                issues.append(SuiteIssue(
                    severity="error",
                    code="VEHICLE_NOT_SIGNED",
                    message="vehicle draft must be signed before Verify",
                    artifact=ctx.vehicle_id,
                ))
            if not ctx.vehicle_record.signed_hash:
                issues.append(SuiteIssue(
                    severity="error",
                    code="VEHICLE_SIGNATURE_EVIDENCE_MISSING",
                    message="signed vehicle has no signed_hash evidence",
                    artifact=ctx.vehicle_id,
                ))
            vehicle_rocket_id = _vehicle_catalog_lineage_id(ctx.vehicle_record)
            if ctx.rocket_id and vehicle_rocket_id is None:
                issues.append(SuiteIssue(
                    severity="error",
                    code="VEHICLE_CATALOG_LINEAGE_MISSING",
                    message=(
                        "signed vehicle has no catalog lineage; Verify cannot "
                        f"bind it to rocket_id '{ctx.rocket_id}'"
                    ),
                    artifact="vehicle.draft.physics_lineage",
                ))
            elif (
                ctx.rocket_id
                and vehicle_rocket_id is not None
                and vehicle_rocket_id != ctx.rocket_id
            ):
                issues.append(SuiteIssue(
                    severity="error",
                    code="VEHICLE_ROCKET_ID_MISMATCH",
                    message=(
                        f"signed vehicle lineage is '{vehicle_rocket_id}', but "
                        f"Verify requested rocket_id '{ctx.rocket_id}'"
                    ),
                    artifact="vehicle.draft.physics_lineage",
                ))

    if ctx.simulation_scenario_id:
        if ctx.simulation_scenario_record is None:
            issues.append(SuiteIssue(
                severity="error",
                code="SIMULATION_SCENARIO_NOT_FOUND",
                message=f"simulation_scenario_id '{ctx.simulation_scenario_id}' has no durable record",
                artifact=ctx.simulation_scenario_id,
            ))
        else:
            if ctx.simulation_scenario_record.signed_at is None:
                issues.append(SuiteIssue(
                    severity="error",
                    code="SIMULATION_SCENARIO_NOT_SIGNED",
                    message="simulation scenario must be signed before Verify",
                    artifact=ctx.simulation_scenario_id,
                ))
            if not ctx.simulation_scenario_record.signed_hash:
                issues.append(SuiteIssue(
                    severity="error",
                    code="SIMULATION_SCENARIO_SIGNATURE_EVIDENCE_MISSING",
                    message="signed simulation scenario has no signed_hash evidence",
                    artifact=ctx.simulation_scenario_id,
                ))
            mission_vehicle_id = getattr(ctx.simulation_scenario_record.draft, "vehicle_id", None)
            if ctx.vehicle_id and mission_vehicle_id != ctx.vehicle_id:
                issues.append(SuiteIssue(
                    severity="error",
                    code="SIMULATION_SCENARIO_VEHICLE_ID_MISMATCH",
                    message=(
                        f"simulation scenario binds vehicle_id '{mission_vehicle_id}', but Verify "
                        f"requested '{ctx.vehicle_id}'"
                    ),
                    artifact="simulation_scenario.vehicle_id",
                ))

    return issues


def _vehicle_catalog_lineage_id(
    record: "vehicles.VehicleRecord",
) -> Optional[str]:
    """Return the catalog identity sealed in a vehicle draft, if any.

    ``clone_source`` is authoritative only for an explicit library clone;
    family-default drafts carry the same domain fact in
    ``physics_lineage.representative_id``.  Scratch designs deliberately have
    no catalog identity and therefore cannot borrow catalog-reference evidence
    during Verify.
    """
    draft = record.draft
    lineage = draft.physics_lineage
    if lineage.kind == "library-clone":
        return draft.clone_source
    if lineage.kind == "family-default":
        return lineage.representative_id
    return None


def _resolve_suite_preset(ctx: "VerifyContext") -> Tuple[str, str]:
    """Resolve which catalog preset the property / differential suites run.

    Resolve the operator's explicit rocket and report both the chosen preset
    and its source so a SuiteReport cannot certify different physics.

    There is deliberately no default or clone-source fallback.  The explicit
    ``rocket_id`` is part of the signed Verify request and is the only legal
    preset source. Missing or unknown identities raise before simulation.
    """
    if not ctx.rocket_id:
        raise ValueError("rocket_id is required; no default Verify preset is permitted")
    if not _preset_exists(ctx.rocket_id):
        raise ValueError(f"rocket_id '{ctx.rocket_id}' is not simulator-buildable")
    return ctx.rocket_id, "rocket_id"


def _extract_vehicle_overrides(
    ctx: "VerifyContext",
) -> Optional[List[Dict[str, Any]]]:
    """Extract stages_override from vehicle_record for verify suites.

    J-GAP18-MIXED-SOURCE — the verify suites must test the operator's actual
    vehicle physics (mass + propulsion + geometry), not the catalog default.
    Missing records/stages are errors. A signed catalog-derived vehicle whose
    explicit lineage equals ``rocket_id`` may deliberately use that catalog
    stage definition when its draft contains no authored propulsion; this is
    identity-bound source selection, not a read-failure fallback. Scratch or
    mismatched vehicles must provide complete stage physics.
    """
    if ctx.vehicle_record is None:
        raise ValueError("signed operator vehicle could not be loaded")
    draft = ctx.vehicle_record.draft
    if not hasattr(draft, "stages") or not draft.stages:
        raise ValueError("operator vehicle has zero stages")
    from ._run_vehicle_binding import project_vehicle_stages_to_overrides

    overrides = project_vehicle_stages_to_overrides(draft.stages)
    if overrides is None:
        lineage = _vehicle_catalog_lineage_id(ctx.vehicle_record)
        catalog_stage_selection_is_explicit = all(
            getattr(stage, "propulsion", None) is None for stage in draft.stages
        )
        if (
            catalog_stage_selection_is_explicit
            and lineage
            and lineage == ctx.rocket_id
        ):
            return None
        raise ValueError(
            "operator vehicle stage physics is incomplete/invalid, or no "
            "matching signed catalog lineage authorizes catalog stages"
        )
    # Conversion failures propagate into the suite's ERROR report. Falling
    # back because conversion failed would certify different physics silently.
    return [override.model_dump(exclude_none=True) for override in overrides]


def _build_property_sim(
    preset_name: str,
    stages_override: Optional[List[Dict[str, Any]]] = None,
    mass_override: Optional[Dict[str, Any]] = None,
) -> Any:
    """Construct a deterministic simulator for the invariant checks.

    ``preset_name`` is resolved by :func:`_resolve_suite_preset` so the
    suite exercises the operator's chosen rocket (C6). Imports happen
    lazily so a missing native binding doesn't crash the module on
    import; instead the suite reports an ``error`` issue.

    J-GAP18-MIXED-SOURCE — when a vehicle_record is available, its mass +
    propulsion overrides are applied so the suite tests the OPERATOR's
    vehicle, not just the catalog preset's default physics.
    """
    import math as _math

    import m13_py
    from .presets import build_simulator

    sim = build_simulator(
        preset_name=preset_name,
        dt=_PROPERTY_DT,
        duration=_PROPERTY_DURATION_S,
        stages_override=stages_override,
    )
    quat = m13_py.math.euler_to_quaternion(0.0, _math.pi / 2.0, 0.0)
    sim.initialize(
        [0.0, 0.0, 0.0],   # position NED (origin at launch site)
        [0.0, 0.0, 0.0],   # velocity NED (rest)
        quat,              # straight-up attitude
        [0.0, 0.0, 0.0],   # body angular rate
    )
    return sim


def _suite_property(ctx: VerifyContext) -> SuiteReport:
    """Deterministic invariant scan over one short reference trajectory.

    Checks every snapshot for:

      * **Quaternion norm**: ``|‖q‖ - 1|  ≤ 1e-3`` (RK4 drift bound).
      * **Mass monotonicity**: ``mass[i] ≤ mass[i-1] + 1e-6`` (no
        spurious gain during coast or burn).
      * **Finiteness**: every component of ``pos``, ``vel``, ``quat``,
        ``mass`` is finite — guards against integrator NaN cascades.

    The historical wire id remains ``property`` for compatibility, but
    this runner does not claim randomized generation or fuzz coverage.
    Its evidence fields make the exact executed scope machine-readable.
    """
    import math as _math

    t0 = time.perf_counter()
    issues = _required_identity_issues(ctx)
    if issues:
        return SuiteReport(
            suite=SuiteId.PROPERTY,
            status=SuiteStatus.FAIL,
            duration_s=time.perf_counter() - t0,
            issues=issues,
            metrics={
                "method": "single_reference_trajectory_invariant_scan",
                "scenario_count": 0,
                "identity_gate": "failed",
            },
            summary="Property suite did not run: required identity evidence failed.",
        )
    # C6 (G3) — verify the operator's rocket, not a hard-coded Qabthah1.
    # ``preset_source`` makes the choice (and any fallback) auditable
    # (Rule #38 / Rule #36) so the report never claims to have checked
    # the operator's design when it actually ran the default.
    preset_name, preset_source = _resolve_suite_preset(ctx)
    metrics: Dict[str, Any] = {
        "method": "single_reference_trajectory_invariant_scan",
        "runtime": "cpp_simulator_via_pybind11",
        "scenario_count": 1,
        "checks": ["quaternion_norm", "mass_monotonicity", "finite_state"],
        "preset": preset_name,
        "preset_source": preset_source,
        "dt": _PROPERTY_DT,
        "duration_s": _PROPERTY_DURATION_S,
    }

    try:
        # J-GAP18-MIXED-SOURCE — pass vehicle overrides so the suite tests
        # the operator's actual vehicle, not just the catalog preset.
        vehicle_overrides = _extract_vehicle_overrides(ctx)
        sim = _build_property_sim(preset_name, stages_override=vehicle_overrides)
        sim.run()
        history = list(sim.history)
    except Exception as exc:  # noqa: BLE001 — surface as suite-level error
        return SuiteReport(
            suite=SuiteId.PROPERTY,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            issues=[SuiteIssue(
                severity="error",
                code="PROPERTY_SIM_INIT_FAILED",
                message=f"{type(exc).__name__}: {exc}",
            )],
            metrics=metrics,
            summary="Property suite could not run the simulator.",
        )

    metrics["sample_count"] = len(history)
    cases_total = len(history) * 3
    cases_failed = 0
    if not history:
        issues.append(SuiteIssue(
            severity="error",
            code="EMPTY_HISTORY",
            message="simulator produced zero snapshots",
        ))
    else:
        max_quat_dev = 0.0
        max_mass_increase = 0.0
        nan_count = 0
        quat_failure_count = 0
        mass_failure_count = 0
        prev_mass = float("inf")
        for s in history:
            # Quaternion norm
            q = list(s.quat)
            n = _math.sqrt(sum(c * c for c in q))
            max_quat_dev = max(max_quat_dev, abs(n - 1.0))
            if abs(n - 1.0) > _PROPERTY_QUAT_TOL:
                quat_failure_count += 1
            # Mass monotonicity (allow tiny tolerance)
            if s.mass > prev_mass + _PROPERTY_MASS_TOL:
                max_mass_increase = max(max_mass_increase,
                                        s.mass - prev_mass)
                mass_failure_count += 1
            prev_mass = s.mass
            # Finiteness across all state vars
            scalar_fields = (s.altitude, s.mass, s.mach,
                              s.dynamic_pressure, s.thrust)
            vec_fields = list(s.pos_ned) + list(s.vel_ned) + q + list(s.omega_body)
            for v in (*scalar_fields, *vec_fields):
                if not _math.isfinite(v):
                    nan_count += 1
                    break

        metrics["max_quat_norm_dev"] = max_quat_dev
        metrics["max_mass_increase"] = max_mass_increase
        metrics["nan_inf_samples"] = nan_count
        metrics["quaternion_failure_count"] = quat_failure_count
        metrics["mass_failure_count"] = mass_failure_count
        cases_failed = quat_failure_count + mass_failure_count + nan_count

        if max_quat_dev > _PROPERTY_QUAT_TOL:
            issues.append(SuiteIssue(
                severity="error",
                code="QUAT_NORM_DRIFT",
                message=(
                    f"max |‖q‖-1| = {max_quat_dev:.3e} exceeds tolerance "
                    f"{_PROPERTY_QUAT_TOL:.0e}"
                ),
            ))
        if max_mass_increase > _PROPERTY_MASS_TOL:
            issues.append(SuiteIssue(
                severity="error",
                code="MASS_NOT_MONOTONE",
                message=(
                    f"mass increased by {max_mass_increase:.3e} kg "
                    f"between samples (tolerance {_PROPERTY_MASS_TOL:.0e})"
                ),
            ))
        if nan_count > 0:
            issues.append(SuiteIssue(
                severity="error",
                code="NON_FINITE_STATE",
                message=f"{nan_count} samples contain NaN/Inf",
            ))

    has_error = any(i.severity == "error" for i in issues)
    return SuiteReport(
        suite=SuiteId.PROPERTY,
        status=SuiteStatus.FAIL if has_error else SuiteStatus.PASS,
        duration_s=time.perf_counter() - t0,
        cases_total=cases_total,
        cases_passed=cases_total - cases_failed,
        cases_failed=cases_failed,
        issues=issues,
        metrics=metrics,
        summary=(
            f"Property: {len(issues)} violation(s) over "
            f"{metrics.get('sample_count', 0)} samples"
        ),
    )


# ---------------------------------------------------------------------------
# Executable-runtime differential suite
# ---------------------------------------------------------------------------
#
# The wire id remains ``differential``.  A pass now requires three concrete
# pieces of executable evidence: selected-vehicle determinism through the
# Python binding, native↔Python/pybind↔WASM field parity, and deterministic
# flight-firmware host replay. The report explicitly states that pybind is a binding to the
# C++ core (not an independent Python physics implementation) and that the
# firmware axis is instrumented-host (not ARM/HIL).

_DIFF_DURATION_S = 4.0
"""Shorter than the property suite — we run twice, so total CPU is
still on the order of the property run."""

_DIFF_CROSS_RUNTIME_STEPS = 120
_DIFF_CONTROL_CMD = "0.05,-0.05,0.05,-0.05"
_DIFF_PROCESS_TIMEOUT_S = 20.0
_DIFF_PROCESS_OUTPUT_MAX_BYTES = 2 * 1024 * 1024
_VERIFY_REPO_ROOT = Path(__file__).resolve().parents[3]
_WASM_FRESHNESS_LINE_RE = re.compile(
    r"WASM freshness: source=([0-9a-f]{64}) "
    r"loader=([0-9a-f]{64}) embedded=([0-9a-f]{64}) issues=0"
)


class _WasmRuntimeFreshnessError(RuntimeError):
    """Published browser physics does not match the current C++ source."""


def _run_bounded_verify_process(argv: List[str]) -> subprocess.CompletedProcess[str]:
    """Run one Verify subprocess under the shared time/output envelope."""
    proc = subprocess.run(
        argv,
        cwd=_VERIFY_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=_DIFF_PROCESS_TIMEOUT_S,
        check=False,
    )
    captured_size = len(proc.stdout.encode()) + len(proc.stderr.encode())
    if captured_size > _DIFF_PROCESS_OUTPUT_MAX_BYTES:
        raise RuntimeError(
            f"runtime harness output {captured_size} bytes exceeds "
            f"{_DIFF_PROCESS_OUTPUT_MAX_BYTES}-byte limit"
        )
    return proc


def _run_verify_json_process(argv: List[str], *, json_lines: bool) -> Any:
    """Run one fixed Verify harness with bounded time/output and parse JSON."""
    proc = _run_bounded_verify_process(argv)
    if proc.returncode != 0:
        raise RuntimeError(
            f"runtime harness exited {proc.returncode}: {proc.stderr[-2000:]}"
        )
    rows = [line for line in proc.stdout.splitlines() if line.strip()]
    if not rows:
        raise RuntimeError("runtime harness produced no JSON evidence")
    if json_lines:
        return [json.loads(line) for line in rows]
    return json.loads(rows[-1])


def _require_fresh_published_wasm() -> str:
    """Fail closed unless the public WASM bytes match current C++ sources."""
    checker = _VERIFY_REPO_ROOT / "tools" / "check_wasm_freshness.py"
    try:
        proc = _run_bounded_verify_process([
            sys.executable,
            str(checker),
            "--check",
            "--root",
            str(_VERIFY_REPO_ROOT),
        ])
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise _WasmRuntimeFreshnessError(
            f"WASM freshness preflight could not complete: {type(exc).__name__}: {exc}"
        ) from exc

    evidence = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    if proc.returncode != 0:
        raise _WasmRuntimeFreshnessError(
            "published WASM does not match the current physics source; "
            f"rebuild with tools/deploy_wasm.py. {evidence[-2000:]}"
        )
    match = _WASM_FRESHNESS_LINE_RE.search(proc.stdout)
    if match is None or len(set(match.groups())) != 1:
        raise _WasmRuntimeFreshnessError(
            "WASM freshness preflight returned incomplete provenance evidence"
        )
    return match.group(1)


def _compare_native_wasm_traces(
    native: List[Dict[str, Any]],
    wasm: List[Dict[str, Any]],
) -> Tuple[int, Dict[str, float]]:
    """Compare every public dynamics/control field emitted by both runtimes."""
    if len(native) != len(wasm):
        raise ValueError(
            f"native/WASM step count mismatch: {len(native)} != {len(wasm)}"
        )
    scalar_fields = (
        "t", "altitude", "mass", "machNumber", "dynamicPressurePa", "thrust",
    )
    vector_fields = ("posNed", "velNed", "quat", "omegaBody", "finDeflections")
    discrete_fields = ("flightPhase", "anySaturated")
    max_abs = {field: 0.0 for field in (*scalar_fields, *vector_fields)}
    divergent = 0
    for native_row, wasm_row in zip(native, wasm):
        row_diverged = False
        for field in scalar_fields:
            delta = abs(float(native_row[field]) - float(wasm_row[field]))
            max_abs[field] = max(max_abs[field], delta)
            if not math.isclose(
                float(native_row[field]), float(wasm_row[field]),
                rel_tol=1e-12, abs_tol=1e-12,
            ):
                row_diverged = True
        for field in vector_fields:
            left = native_row[field]
            right = wasm_row[field]
            if len(left) != len(right):
                row_diverged = True
                continue
            for a, b in zip(left, right):
                delta = abs(float(a) - float(b))
                max_abs[field] = max(max_abs[field], delta)
                if not math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-12):
                    row_diverged = True
        if any(native_row[field] != wasm_row[field] for field in discrete_fields):
            row_diverged = True
        if row_diverged:
            divergent += 1
    return divergent, max_abs


def _suite_differential(ctx: VerifyContext) -> SuiteReport:
    """Compare executable Python-binding, native, WASM and firmware paths."""
    import math as _math

    t0 = time.perf_counter()
    issues = _required_identity_issues(ctx)
    if issues:
        return SuiteReport(
            suite=SuiteId.DIFFERENTIAL,
            status=SuiteStatus.FAIL,
            duration_s=time.perf_counter() - t0,
            issues=issues,
            metrics={
                "method": "executable_runtime_parity",
                "identity_gate": "failed",
                "runtime_axes": [],
            },
            summary="Differential suite did not run: required identity evidence failed.",
        )
    # C6 (G3) — the determinism check must run the operator's rocket so a
    # "byte-equal" pass actually attests the operator's design is
    # reproducible, not Qabthah1's (Rule #38 / Rule #36).
    preset_name, preset_source = _resolve_suite_preset(ctx)
    metrics: Dict[str, Any] = {
        "method": "executable_runtime_parity",
        "runtime_axes": [
            "selected_vehicle_cpp_via_python_pybind",
            "native_cpp_reference",
            "python_pybind_reference",
            "wasm_reference",
            "firmware_instrumented_host_replay",
        ],
        "independent_python_physics": False,
        "python_axis_disclosure": "pybind11 binding to the C++ production core",
        "firmware_axis_disclosure": "production flight bindings on instrumented host; not ARM/HIL",
        "run_count": 2,
        "comparison": "selected_vehicle_exact_repeatability_plus_cross_runtime_tolerance",
        "comparison_fields": [
            "time", "position", "velocity", "quaternion", "angular_rate",
            "mass", "altitude", "mach", "dynamic_pressure", "thrust",
            "fin_deflections", "flight_phase", "actuator_saturation",
        ],
        "preset": preset_name,
        "preset_source": preset_source,
        "dt": _PROPERTY_DT,
        "duration_s": _DIFF_DURATION_S,
    }

    def _run_once() -> List[Any]:
        import m13_py
        from .presets import build_simulator

        sim = build_simulator(
            preset_name=preset_name,
            dt=_PROPERTY_DT,
            duration=_DIFF_DURATION_S,
            stages_override=vehicle_overrides,
        )
        quat = m13_py.math.euler_to_quaternion(0.0, _math.pi / 2.0, 0.0)
        sim.initialize([0.0, 0.0, 0.0], [0.0, 0.0, 0.0], quat,
                       [0.0, 0.0, 0.0])
        sim.run()
        # Compare the full selected-vehicle public state; native↔WASM and
        # firmware evidence are added below as independent executable axes.
        return [
            (
                s.t,
                tuple(s.pos_ned),
                tuple(s.vel_ned),
                tuple(s.quat),
                tuple(s.omega_body),
                s.mass,
                s.altitude,
                s.mach,
                s.dynamic_pressure,
                s.thrust,
                tuple(s.fin_deflections),
                s.flight_phase,
            )
            for s in sim.history
        ]

    try:
        # Resolve signed operator physics inside the evidence boundary so a
        # malformed vehicle becomes a named suite error, never SUITE_CRASH.
        vehicle_overrides = _extract_vehicle_overrides(ctx)
        run_a = _run_once()
        run_b = _run_once()
    except Exception as exc:  # noqa: BLE001
        return SuiteReport(
            suite=SuiteId.DIFFERENTIAL,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            issues=[SuiteIssue(
                severity="error",
                code="DIFFERENTIAL_SIM_FAILED",
                message=f"{type(exc).__name__}: {exc}",
            )],
            metrics=metrics,
            summary="Differential suite could not run the simulator.",
        )

    metrics["sample_count_a"] = len(run_a)
    metrics["sample_count_b"] = len(run_b)
    cases_total = min(len(run_a), len(run_b))
    cases_failed = 0

    if len(run_a) != len(run_b):
        cases_total += 1
        cases_failed += 1
        issues.append(SuiteIssue(
            severity="error",
            code="HISTORY_LENGTH_MISMATCH",
            message=(
                f"run_a={len(run_a)} samples, run_b={len(run_b)} samples "
                "— non-deterministic step count"
            ),
        ))
    else:
        max_pos_dev = 0.0
        max_vel_dev = 0.0
        max_quat_dev = 0.0
        max_omega_dev = 0.0
        max_mass_dev = 0.0
        max_altitude_dev = 0.0
        max_mach_dev = 0.0
        max_qbar_dev = 0.0
        max_thrust_dev = 0.0
        max_fin_dev = 0.0
        phase_mismatch_count = 0
        divergent_samples = 0
        for a, b in zip(run_a, run_b):
            if a == b:
                continue
            divergent_samples += 1
            (_, pa, va, qa, wa, ma, alta, macha, qbara, thrusta,
             fina, phasea) = a
            (_, pb, vb, qb, wb, mb, altb, machb, qbarb, thrustb,
             finb, phaseb) = b
            max_pos_dev = max(max_pos_dev,
                              max(abs(x - y) for x, y in zip(pa, pb)))
            max_vel_dev = max(max_vel_dev,
                              max(abs(x - y) for x, y in zip(va, vb)))
            max_quat_dev = max(max_quat_dev,
                                max(abs(x - y) for x, y in zip(qa, qb)))
            max_omega_dev = max(max_omega_dev,
                                max(abs(x - y) for x, y in zip(wa, wb)))
            max_mass_dev = max(max_mass_dev, abs(ma - mb))
            max_altitude_dev = max(max_altitude_dev, abs(alta - altb))
            max_mach_dev = max(max_mach_dev, abs(macha - machb))
            max_qbar_dev = max(max_qbar_dev, abs(qbara - qbarb))
            max_thrust_dev = max(max_thrust_dev, abs(thrusta - thrustb))
            max_fin_dev = max(
                max_fin_dev, max(abs(x - y) for x, y in zip(fina, finb))
            )
            if phasea != phaseb:
                phase_mismatch_count += 1

        metrics["divergent_samples"] = divergent_samples
        metrics["max_pos_dev_m"] = max_pos_dev
        metrics["max_vel_dev_m_s"] = max_vel_dev
        metrics["max_quat_dev"] = max_quat_dev
        metrics["max_omega_dev_rad_s"] = max_omega_dev
        metrics["max_mass_dev_kg"] = max_mass_dev
        metrics["max_altitude_dev_m"] = max_altitude_dev
        metrics["max_mach_dev"] = max_mach_dev
        metrics["max_dynamic_pressure_dev_pa"] = max_qbar_dev
        metrics["max_thrust_dev_n"] = max_thrust_dev
        metrics["max_fin_deflection_dev_rad"] = max_fin_dev
        metrics["flight_phase_mismatch_count"] = phase_mismatch_count
        cases_failed += divergent_samples

        if divergent_samples > 0:
            issues.append(SuiteIssue(
                severity="error",
                code="DETERMINISM_VIOLATION",
                message=(
                    f"{divergent_samples}/{len(run_a)} samples differ — "
                    f"max pos {max_pos_dev:.3e} m, "
                    f"max vel {max_vel_dev:.3e} m/s, "
                    f"max quat {max_quat_dev:.3e}, "
                    f"max mass {max_mass_dev:.3e} kg"
                ),
            ))

    # Native C++ ↔ Emscripten/WASM parity on a non-zero control command.
    # These runners share the canonical engine scenario; the selected vehicle
    # remains covered separately by the pybind repeatability axis above.
    native_bin = _VERIFY_REPO_ROOT / "core_cpp" / "build" / "parity_runner"
    wasm_runner = (
        _VERIFY_REPO_ROOT / "core_cpp" / "src" / "wasm" / "parity_runner.mjs"
    )
    wasm_module = _VERIFY_REPO_ROOT / "web" / "public" / "wasm" / "jihad_core.js"
    wasm_binary = wasm_module.with_suffix(".wasm")
    metrics["wasm_artifact"] = str(wasm_module.relative_to(_VERIFY_REPO_ROOT))
    node_bin = os.environ.get("JIHAD_NODE_BIN") or shutil.which("node")
    if not native_bin.is_file():
        issues.append(SuiteIssue(
            severity="error",
            code="NATIVE_PARITY_RUNTIME_MISSING",
            message=f"native parity runner is missing: {native_bin}",
            artifact=str(native_bin),
        ))
    if (
        not wasm_runner.is_file()
        or not wasm_module.is_file()
        or not wasm_binary.is_file()
        or not node_bin
    ):
        issues.append(SuiteIssue(
            severity="error",
            code="WASM_PARITY_RUNTIME_MISSING",
            message=(
                "published WASM parity module/binary, parity runner, or Node "
                "runtime is unavailable"
            ),
            artifact=str(wasm_module),
        ))
    if (
        native_bin.is_file()
        and wasm_runner.is_file()
        and wasm_module.is_file()
        and wasm_binary.is_file()
        and node_bin
    ):
        common_args = [
            f"--steps={_DIFF_CROSS_RUNTIME_STEPS}",
            f"--dt={_PROPERTY_DT}",
            f"--cmd={_DIFF_CONTROL_CMD}",
        ]
        try:
            import m13_py

            metrics["wasm_source_fingerprint"] = _require_fresh_published_wasm()
            native_trace = _run_verify_json_process(
                [str(native_bin), *common_args], json_lines=True
            )
            python_trace = list(m13_py.sim.run_default_parity_trace(
                _DIFF_CROSS_RUNTIME_STEPS,
                _PROPERTY_DT,
                [0.05, -0.05, 0.05, -0.05],
            ))
            wasm_trace = _run_verify_json_process(
                [
                    str(node_bin), str(wasm_runner),
                    f"--module={wasm_module}", *common_args,
                ],
                json_lines=True,
            )
            cross_divergent, cross_max_abs = _compare_native_wasm_traces(
                native_trace, wasm_trace
            )
            python_divergent, python_max_abs = _compare_native_wasm_traces(
                native_trace, python_trace
            )
            metrics["cross_runtime_scope"] = "canonical_engine_reference_scenario"
            metrics["cross_runtime_sample_count"] = len(native_trace)
            metrics["cross_runtime_divergent_samples"] = cross_divergent
            metrics["cross_runtime_max_abs_by_field"] = cross_max_abs
            metrics["python_binding_divergent_samples"] = python_divergent
            metrics["python_binding_max_abs_by_field"] = python_max_abs
            cases_total += len(native_trace) * 2
            cases_failed += cross_divergent + python_divergent
            if cross_divergent:
                issues.append(SuiteIssue(
                    severity="error",
                    code="NATIVE_WASM_PARITY_VIOLATION",
                    message=(
                        f"{cross_divergent}/{len(native_trace)} native/WASM "
                        "samples differ beyond tolerance"
                    ),
                ))
            if python_divergent:
                issues.append(SuiteIssue(
                    severity="error",
                    code="NATIVE_PYTHON_BINDING_PARITY_VIOLATION",
                    message=(
                        f"{python_divergent}/{len(native_trace)} native/Python "
                        "binding samples differ beyond tolerance"
                    ),
                ))
        except _WasmRuntimeFreshnessError as exc:
            cases_total += 1
            cases_failed += 1
            issues.append(SuiteIssue(
                severity="error",
                code="WASM_PARITY_RUNTIME_STALE",
                message=str(exc),
                artifact=str(wasm_module),
            ))
        except Exception as exc:  # noqa: BLE001 — evidence failure is explicit
            logger.error(
                "Verify native/Python/WASM parity execution failed",
                exc_info=exc,
            )
            issues.append(SuiteIssue(
                severity="error",
                code="NATIVE_WASM_PARITY_EXECUTION_FAILED",
                message=f"{type(exc).__name__}: {exc}",
            ))

    # Production flight bindings/control scheduler on host. Run twice and
    # compare actuator commands exactly so the firmware axis is executable
    # differential evidence rather than a label in the UI.
    firmware_probe = (
        _VERIFY_REPO_ROOT
        / "embedded" / "build" / "bench" / "tests"
        / "host_replay_axioms_probe"
    )
    if not firmware_probe.is_file():
        issues.append(SuiteIssue(
            severity="error",
            code="FIRMWARE_REPLAY_RUNTIME_MISSING",
            message=f"firmware host-replay probe is missing: {firmware_probe}",
            artifact=str(firmware_probe),
        ))
    else:
        try:
            firmware_a = _run_verify_json_process(
                [str(firmware_probe), "--samples=64"], json_lines=False
            )
            firmware_b = _run_verify_json_process(
                [str(firmware_probe), "--samples=64"], json_lines=False
            )
            commands_a = firmware_a.get("fin_commands", [])
            commands_b = firmware_b.get("fin_commands", [])
            firmware_ok = (
                firmware_a.get("ok") is True
                and firmware_b.get("ok") is True
                and firmware_a.get("fallback_count") == 0
                and firmware_b.get("fallback_count") == 0
                and len(commands_a) == 64
                and commands_a == commands_b
                and firmware_a.get("finite_fin_count") == len(commands_a)
                and firmware_a.get("nonzero_fin_count", 0) > 0
            )
            metrics["firmware_replay_sample_count"] = len(commands_a)
            metrics["firmware_replay_deterministic"] = commands_a == commands_b
            metrics["firmware_replay_nonzero_fin_count"] = firmware_a.get(
                "nonzero_fin_count", 0
            )
            metrics["firmware_algorithm_ids"] = firmware_a.get("algorithm_ids", {})
            cases_total += max(len(commands_a), len(commands_b), 64)
            if firmware_ok:
                firmware_failed_cases = 0
            else:
                firmware_failed_cases = max(
                    1,
                    sum(a != b for a, b in zip(commands_a, commands_b))
                    + abs(len(commands_a) - len(commands_b)),
                )
            cases_failed += firmware_failed_cases
            metrics["firmware_replay_failed_cases"] = firmware_failed_cases
            if not firmware_ok:
                issues.append(SuiteIssue(
                    severity="error",
                    code="FIRMWARE_CONTROL_REPLAY_VIOLATION",
                    message=(
                        "firmware host replay was non-deterministic, used a "
                        "fallback, or did not emit 64 finite non-zero fin commands"
                    ),
                ))
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Verify firmware host replay execution failed",
                exc_info=exc,
            )
            issues.append(SuiteIssue(
                severity="error",
                code="FIRMWARE_REPLAY_EXECUTION_FAILED",
                message=f"{type(exc).__name__}: {exc}",
            ))

    has_error = any(i.severity == "error" for i in issues)
    return SuiteReport(
        suite=SuiteId.DIFFERENTIAL,
        status=SuiteStatus.FAIL if has_error else SuiteStatus.PASS,
        duration_s=time.perf_counter() - t0,
        cases_total=cases_total,
        cases_passed=max(0, cases_total - cases_failed),
        cases_failed=cases_failed,
        issues=issues,
        metrics=metrics,
        summary=(
            f"Executable runtime parity: {len(issues)} violation(s); "
            f"selected vehicle {metrics.get('sample_count_a', 0)} samples"
        ),
    )


def _suite_sentinel(ctx: VerifyContext) -> SuiteReport:
    """Config Sentinel — cross-references the inputs.

    This suite is *real* in J-13.1: it has enough data on hand to do
    useful work without external dependencies.

    Checks:
      * ``rocket_id`` resolves against the catalog.
      * ``vehicle_id`` resolves to a record AND the record is signed.
      * ``simulation_scenario_id`` resolves AND is signed.
      * Multi-stage vehicles declare valid physical stage topology; logical
        separation completeness is owned by the signed GNC gate.
      * Mission ``target.type`` matches ``targetType`` if both are set.
    """
    t0 = time.perf_counter()
    issues = _required_identity_issues(ctx)
    identity_codes = {issue.code for issue in issues}
    rocket_failed = any(
        code in identity_codes
        for code in {"MISSING_ROCKET_ID", "UNKNOWN_ROCKET", "ROCKET_CATALOG_UNAVAILABLE"}
    )
    vehicle_failed = any(
        code.startswith("VEHICLE_") or code == "MISSING_VEHICLE_ID"
        for code in identity_codes
    )
    mission_failed = any(
        code.startswith("SIMULATION_SCENARIO_") or code == "MISSING_SIMULATION_SCENARIO_ID"
        for code in identity_codes
    )
    cases_total = 3
    cases_failed = sum((rocket_failed, vehicle_failed, mission_failed))

    # Stage hardening — every vehicle must have at least one stage;
    # Vehicle verification owns physical topology only. Logical separation
    # completeness is checked when the GNC design is signed.
    if ctx.vehicle_record is not None:
        stages = list(ctx.vehicle_record.draft.stages)
        cases_total += 1
        if not stages:
            cases_failed += 1
            issues.append(SuiteIssue(
                severity="error",
                code="VEHICLE_NO_STAGES",
                message="vehicle has zero stages — cannot be simulated",
                artifact=ctx.vehicle_id,
            ))
            # J-R7.31.24 (2026-05-25) — Removed STAGE_MISSING_MOTOR warning.
            # The check was fake validation around a UI vaporware field
            # (`motor_ref_id`) that no consumer in the run pipeline ever
            # read. Removing the field also removes the warning that was
            # asking operators to type a label nobody used.
    # Mission record + target consistency
    if ctx.simulation_scenario_record is not None:
        d = ctx.simulation_scenario_record.draft
        cases_total += 1
        if d.target_type and d.target and d.target.get("type") != d.target_type:
            cases_failed += 1
            issues.append(SuiteIssue(
                severity="error",
                code="TARGET_TYPE_MISMATCH",
                message=(
                    f"target.type='{d.target.get('type')}' does not match "
                    f"targetType='{d.target_type}'"
                ),
                artifact="mission.target",
            ))

    has_error = any(i.severity == "error" for i in issues)
    return SuiteReport(
        suite=SuiteId.SENTINEL,
        status=SuiteStatus.FAIL if has_error else SuiteStatus.PASS,
        duration_s=time.perf_counter() - t0,
        cases_total=cases_total,
        cases_passed=cases_total - cases_failed,
        cases_failed=cases_failed,
        issues=issues,
        metrics={
            "checked_rocket": ctx.rocket_id is not None,
            "checked_vehicle": ctx.vehicle_id is not None,
            "checked_mission": ctx.simulation_scenario_id is not None,
            "required_identity_count": 3,
            "provided_identity_count": sum(
                value is not None
                for value in (ctx.rocket_id, ctx.vehicle_id, ctx.simulation_scenario_id)
            ),
            "issue_count": len(issues),
        },
        summary=(
            f"Sentinel: {len(issues)} issue(s)"
            f" — {'fail' if has_error else 'pass'}"
        ),
    )


# ---------------------------------------------------------------------------
# Sanitizer suite — instrumentation-backed host campaign
# ---------------------------------------------------------------------------
#
# The default is the project-owned ``tools/run_verify_sanitizers.py`` runner.
# It executes separate ASan/UBSan and TSan build trees because those runtimes
# cannot coexist in one process. The runner verifies ELF DT_NEEDED entries
# before launch and emits bounded JSON evidence (source fingerprint, compiler,
# executable SHA-256, runtime linkage). Only that project-owned evidence may
# produce PASS. An environment command remains diagnostic-only.

_SANITIZER_CMD_ENV = "JIHAD_SANITIZER_CMD"
"""Optional diagnostic command. Unset selects the project-owned runner."""

_SANITIZER_KIND_ENV = "JIHAD_SANITIZER_KIND"
"""``combined`` | ``tsan`` | ``asan`` | ``ubsan`` | ``smoke`` parser kind."""

_SANITIZER_TIMEOUT_ENV = "JIHAD_SANITIZER_TIMEOUT_S"
"""Wall-clock timeout. Defaults to 120 seconds — long enough for a
stress test, short enough that a hung child doesn't pin the orchestrator."""

_SANITIZER_TIMEOUT_MAX_S = 120.0
_SANITIZER_OUTPUT_MAX_BYTES = 64 * 1024
_SANITIZER_COMMAND_MAX_CHARS = 4096
_SANITIZER_ARGUMENT_MAX = 128
_SANITIZER_EVIDENCE_PREFIX = "JIHAD_SANITIZER_EVIDENCE="
_SANITIZER_INFRA_EXIT = 78
_SANITIZER_EVIDENCE_SCHEMA_VERSION = 1
_SANITIZER_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Marker patterns for known sanitizers — order matters, more specific first.
_SANITIZER_MARKERS: Dict[str, List[Tuple[str, re.Pattern]]] = {
    "tsan": [
        ("TSAN_DATA_RACE", re.compile(r"WARNING: ThreadSanitizer: data race")),
        ("TSAN_DEADLOCK", re.compile(r"WARNING: ThreadSanitizer: lock-order-inversion")),
        ("TSAN_GENERIC", re.compile(r"WARNING: ThreadSanitizer:")),
    ],
    "asan": [
        ("ASAN_USE_AFTER_FREE", re.compile(r"ERROR: AddressSanitizer: heap-use-after-free")),
        ("ASAN_BUFFER_OVERFLOW", re.compile(r"ERROR: AddressSanitizer: heap-buffer-overflow|stack-buffer-overflow")),
        ("ASAN_LEAK", re.compile(r"ERROR: LeakSanitizer:")),
        ("ASAN_GENERIC", re.compile(r"ERROR: AddressSanitizer:")),
    ],
    "ubsan": [
        ("UBSAN_GENERIC", re.compile(r"runtime error:")),
    ],
    "smoke": [],  # Exit code is the only signal.
}
_SANITIZER_MARKERS["combined"] = (
    _SANITIZER_MARKERS["tsan"]
    + _SANITIZER_MARKERS["asan"]
    + _SANITIZER_MARKERS["ubsan"]
)


def _project_sanitizer_argv() -> Optional[List[str]]:
    """Return the repository-owned runner argv when it is installed."""
    runner = _VERIFY_REPO_ROOT / "tools" / "run_verify_sanitizers.py"
    if not runner.is_file():
        return None
    return [
        sys.executable,
        str(runner),
        "--root",
        str(_VERIFY_REPO_ROOT),
        "--run",
    ]


def _terminate_process_group(proc: subprocess.Popen[bytes]) -> None:
    """Terminate the sanitizer and descendants; never leave an orphan tree."""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()
    proc.wait(timeout=5.0)


def _run_sanitizer_bounded(
    argv: List[str],
    *,
    timeout_s: float,
) -> Tuple[int, str, bool]:
    """Run with bounded retained output and an absolute wall-clock budget.

    ``subprocess.run(capture_output=True)`` retains arbitrary child output in
    memory. This incremental non-blocking drain keeps only the last 64 KiB and
    discards stdout entirely while still draining stderr fast enough to avoid a
    pipe deadlock. It is called from the dedicated Verify executor, never the
    asyncio event-loop thread.
    """
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stderr is not None
    fd = proc.stderr.fileno()
    os.set_blocking(fd, False)
    selector = selectors.DefaultSelector()
    selector.register(fd, selectors.EVENT_READ)
    tail = bytearray()
    truncated = False
    deadline = time.monotonic() + timeout_s
    stream_open = True
    try:
        while stream_open or proc.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                _terminate_process_group(proc)
                raise subprocess.TimeoutExpired(argv, timeout_s)
            for _, _ in selector.select(timeout=min(0.1, remaining)):
                try:
                    chunk = os.read(fd, 8192)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(fd)
                    stream_open = False
                    break
                tail.extend(chunk)
                if len(tail) > _SANITIZER_OUTPUT_MAX_BYTES:
                    del tail[: len(tail) - _SANITIZER_OUTPUT_MAX_BYTES]
                    truncated = True
        return proc.wait(), tail.decode("utf-8", errors="replace"), truncated
    finally:
        selector.close()
        proc.stderr.close()
        if proc.poll() is None:
            _terminate_process_group(proc)


def _parse_sanitizer_output(kind: str, stderr: str) -> List[SuiteIssue]:
    """Scan ``stderr`` for the markers registered for the requested
    sanitizer kind. Each match becomes one issue, with up to 3 context
    lines so the UI has something useful to render."""
    patterns = _SANITIZER_MARKERS.get(kind, [])
    if not patterns:
        return []

    issues: List[SuiteIssue] = []
    lines = stderr.splitlines()
    seen_codes: Dict[str, int] = {}
    for i, line in enumerate(lines):
        for code, pat in patterns:
            if pat.search(line):
                seen_codes[code] = seen_codes.get(code, 0) + 1
                # Only surface the first 5 instances per code to keep
                # the report from ballooning on cascading failures.
                if seen_codes[code] > 5:
                    break
                ctx_start = max(0, i - 1)
                ctx_end = min(len(lines), i + 3)
                snippet = "\n".join(lines[ctx_start:ctx_end])
                issues.append(SuiteIssue(
                    severity="error",
                    code=code,
                    message=line.strip(),
                    artifact=snippet,
                ))
                break  # only one code per line
    return issues


def _parse_project_sanitizer_evidence(stderr: str) -> Dict[str, Any]:
    """Parse and validate the exact evidence emitted by the owned runner."""
    payloads = [
        line[len(_SANITIZER_EVIDENCE_PREFIX):]
        for line in stderr.splitlines()
        if line.startswith(_SANITIZER_EVIDENCE_PREFIX)
    ]
    if len(payloads) != 1:
        raise ValueError(
            "expected exactly one project sanitizer evidence record; "
            f"received {len(payloads)}"
        )
    try:
        evidence = json.loads(payloads[0])
    except json.JSONDecodeError as exc:
        raise ValueError(f"sanitizer evidence is not valid JSON: {exc}") from exc
    if not isinstance(evidence, dict):
        raise ValueError("sanitizer evidence root must be an object")
    if evidence.get("schema_version") != _SANITIZER_EVIDENCE_SCHEMA_VERSION:
        raise ValueError("sanitizer evidence schema version is unsupported")
    if evidence.get("instrumentation_verified") is not True:
        raise ValueError("sanitizer instrumentation was not verified")
    if evidence.get("host_only") is not True:
        raise ValueError("sanitizer evidence must disclose host-only execution")
    if evidence.get("physical_validation") is not False:
        raise ValueError("sanitizer evidence physical-validation disclosure drifted")
    if _SANITIZER_SHA256_RE.fullmatch(
        str(evidence.get("source_fingerprint", ""))
    ) is None:
        raise ValueError("sanitizer source fingerprint is invalid")

    profiles = evidence.get("profiles")
    if not isinstance(profiles, list):
        raise ValueError("sanitizer profile evidence is missing")
    profile_names = {
        profile.get("name")
        for profile in profiles
        if isinstance(profile, dict)
    }
    if profile_names != {"asan-ubsan", "tsan"}:
        raise ValueError("both ASan/UBSan and TSan profiles are required")

    binaries: List[Dict[str, Any]] = []
    for profile in profiles:
        if not isinstance(profile, dict):
            raise ValueError("sanitizer profile evidence must be an object")
        required = profile.get("required_runtimes")
        required_symbols = profile.get("required_symbols")
        rows = profile.get("binaries")
        if (
            not isinstance(required, list)
            or not isinstance(required_symbols, list)
            or not (required or required_symbols)
        ):
            raise ValueError("sanitizer instrumentation probes are missing")
        if not isinstance(rows, list) or not rows:
            raise ValueError("sanitizer binary evidence is missing")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("sanitizer binary evidence must be an object")
            if _SANITIZER_SHA256_RE.fullmatch(str(row.get("sha256", ""))) is None:
                raise ValueError("sanitizer binary SHA-256 is invalid")
            linked = row.get("needed_sanitizer_runtimes")
            symbols = row.get("defined_sanitizer_symbols")
            if (
                not isinstance(linked, list)
                or not isinstance(symbols, list)
                or any(
                    not any(str(name).startswith(str(runtime)) for name in linked)
                    for runtime in required
                )
                or any(symbol not in symbols for symbol in required_symbols)
            ):
                raise ValueError(
                    "sanitizer ELF instrumentation evidence is incomplete"
                )
            binaries.append(row)
    if evidence.get("binary_count") != len(binaries):
        raise ValueError("sanitizer binary evidence count is inconsistent")
    return evidence


def _suite_sanitizer(ctx: VerifyContext) -> SuiteReport:
    """Run both real sanitizer profiles and bind their ELF evidence."""
    t0 = time.perf_counter()
    external_command = _SANITIZER_CMD_ENV in os.environ
    if external_command:
        cmd_str = os.environ.get(_SANITIZER_CMD_ENV, "").strip()
        kind = os.environ.get(_SANITIZER_KIND_ENV, "smoke").strip().lower()
        source = "environment_diagnostic"
        if not cmd_str:
            return SuiteReport(
                suite=SuiteId.SANITIZER,
                status=SuiteStatus.SKIP,
                duration_s=time.perf_counter() - t0,
                cases_total=1,
                cases_skipped=1,
                issues=[SuiteIssue(
                    severity="info",
                    code="SANITIZER_EXPLICITLY_DISABLED",
                    message=(
                        f"{_SANITIZER_CMD_ENV} is explicitly empty; the "
                        "instrumentation-backed suite was not run."
                    ),
                )],
                metrics={
                    "kind": kind,
                    "configured": False,
                    "source": source,
                    "instrumentation_verified": False,
                },
                summary="Sanitizer suite explicitly disabled.",
            )
        if len(cmd_str) > _SANITIZER_COMMAND_MAX_CHARS:
            return SuiteReport(
                suite=SuiteId.SANITIZER,
                status=SuiteStatus.ERROR,
                duration_s=time.perf_counter() - t0,
                issues=[SuiteIssue(
                    severity="error",
                    code="SANITIZER_COMMAND_TOO_LONG",
                    message=(
                        f"sanitizer command exceeds {_SANITIZER_COMMAND_MAX_CHARS} "
                        "characters"
                    ),
                )],
                metrics={"kind": kind, "configured": True, "source": source},
                summary="Sanitizer command configuration is invalid.",
            )
        argv = shlex.split(cmd_str)
    else:
        argv = _project_sanitizer_argv() or []
        kind = "combined"
        source = "project_default"

    timeout_raw = os.environ.get(_SANITIZER_TIMEOUT_ENV, "120")
    try:
        timeout_s = float(timeout_raw)
    except ValueError:
        timeout_s = math.nan

    metrics: Dict[str, Any] = {
        "kind": kind,
        "configured": bool(argv),
        "source": source,
        "instrumentation_verified": False,
    }

    if not argv:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            cases_total=1,
            cases_failed=1,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_PROJECT_RUNNER_MISSING",
                message=(
                    "tools/run_verify_sanitizers.py is missing; the canonical "
                    "Verify sanitizer gate cannot run"
                ),
            )],
            metrics=metrics,
            summary="Project sanitizer runner is missing.",
        )

    if kind not in _SANITIZER_MARKERS:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_KIND_INVALID",
                message=(
                    f"{_SANITIZER_KIND_ENV}='{kind}' is not one of "
                    f"{sorted(_SANITIZER_MARKERS.keys())}"
                ),
            )],
            metrics=metrics,
            summary="Sanitizer suite mis-configured.",
        )

    if not math.isfinite(timeout_s) or not 0.1 <= timeout_s <= _SANITIZER_TIMEOUT_MAX_S:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_TIMEOUT_CONFIG_INVALID",
                message=(
                    f"{_SANITIZER_TIMEOUT_ENV} must be finite and within "
                    f"[0.1, {_SANITIZER_TIMEOUT_MAX_S}] seconds; got "
                    f"{timeout_raw!r}"
                ),
            )],
            metrics=metrics,
            summary="Sanitizer timeout configuration is invalid.",
        )

    if len(argv) > _SANITIZER_ARGUMENT_MAX:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_ARGUMENT_LIMIT",
                message=(
                    "sanitizer command must contain 1.."
                    f"{_SANITIZER_ARGUMENT_MAX} arguments"
                ),
            )],
            metrics=metrics,
            summary="Sanitizer command configuration is invalid.",
        )

    metrics["timeout_s"] = timeout_s
    try:
        return_code, stderr, output_truncated = _run_sanitizer_bounded(
            argv,
            timeout_s=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            cases_total=1,
            cases_failed=1,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_TIMEOUT",
                message=f"command exceeded {timeout_s}s wall-clock budget",
            )],
            metrics=metrics,
            summary="Sanitizer harness timed out.",
        )
    except FileNotFoundError as exc:
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            cases_total=1,
            cases_failed=1,
            issues=[SuiteIssue(
                severity="error",
                code="SANITIZER_CMD_NOT_FOUND",
                message=str(exc),
            )],
            metrics=metrics,
            summary="Sanitizer harness binary not found.",
        )

    issues = _parse_sanitizer_output(kind, stderr)
    metrics["exit_code"] = return_code
    metrics["marker_count"] = len(issues)
    metrics["stderr_truncated"] = output_truncated
    diagnostic_lines = [
        line for line in stderr.splitlines()
        if not line.startswith(_SANITIZER_EVIDENCE_PREFIX)
    ]
    metrics["stderr_tail"] = "\n".join(diagnostic_lines[-20:])

    if return_code == _SANITIZER_INFRA_EXIT:
        issues.append(SuiteIssue(
            severity="error",
            code="SANITIZER_INFRASTRUCTURE_ERROR",
            message=(
                "instrumented binaries are unavailable or their ELF linkage "
                "could not be verified; run "
                "'python3 tools/run_verify_sanitizers.py --prepare'"
            ),
            artifact=metrics["stderr_tail"],
        ))
        metrics["marker_count"] = len(issues)
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.ERROR,
            duration_s=time.perf_counter() - t0,
            cases_total=1,
            cases_failed=1,
            issues=issues,
            metrics=metrics,
            summary="Sanitizer infrastructure is not ready.",
        )

    if return_code != 0 and not issues:
        issues.append(SuiteIssue(
            severity="error",
            code="NON_ZERO_EXIT",
            message=f"harness exited with code {return_code}",
            artifact=metrics["stderr_tail"],
        ))

    if source == "project_default" and return_code == 0 and not issues:
        try:
            evidence = _parse_project_sanitizer_evidence(stderr)
        except ValueError as exc:
            issues.append(SuiteIssue(
                severity="error",
                code="SANITIZER_EVIDENCE_INVALID",
                message=str(exc),
                artifact=metrics["stderr_tail"],
            ))
            metrics["marker_count"] = len(issues)
            return SuiteReport(
                suite=SuiteId.SANITIZER,
                status=SuiteStatus.ERROR,
                duration_s=time.perf_counter() - t0,
                cases_total=1,
                cases_failed=1,
                issues=issues,
                metrics=metrics,
                summary="Sanitizer evidence validation failed.",
            )
        metrics["instrumentation_verified"] = True
        metrics["evidence"] = evidence
        metrics["binary_count"] = evidence["binary_count"]

    if source == "environment_diagnostic" and return_code == 0 and not issues:
        issues.append(SuiteIssue(
            severity="info",
            code="SANITIZER_EXTERNAL_COMMAND_DIAGNOSTIC_ONLY",
            message=(
                "The external command was clean, but only the project-owned "
                "dual-profile runner with verified ELF evidence can authorize "
                "signing. Unset JIHAD_SANITIZER_CMD to use it."
            ),
        ))
        return SuiteReport(
            suite=SuiteId.SANITIZER,
            status=SuiteStatus.SKIP,
            duration_s=time.perf_counter() - t0,
            cases_total=1,
            cases_skipped=1,
            issues=issues,
            metrics=metrics,
            summary="External sanitizer command is diagnostic-only.",
        )

    has_error = any(i.severity == "error" for i in issues)
    executed_cases = int(metrics.get("binary_count", 1))
    return SuiteReport(
        suite=SuiteId.SANITIZER,
        status=SuiteStatus.FAIL if has_error else SuiteStatus.PASS,
        duration_s=time.perf_counter() - t0,
        cases_total=executed_cases,
        cases_passed=0 if has_error else executed_cases,
        cases_failed=1 if has_error else 0,
        issues=issues,
        metrics=metrics,
        summary=(
            f"Sanitizer ({kind}): {len(issues)} marker(s), "
            f"exit={return_code}"
        ),
    )


# Production runner table. Tests swap entries via :func:`set_suite_runner`.
_SUITE_RUNNERS: Dict[SuiteId, SuiteRunner] = {
    SuiteId.PROPERTY: _suite_property,
    SuiteId.DIFFERENTIAL: _suite_differential,
    SuiteId.SENTINEL: _suite_sentinel,
    SuiteId.SANITIZER: _suite_sanitizer,
}


def set_suite_runner(suite: SuiteId, runner: SuiteRunner) -> None:
    """Test hook — replace one suite's runner with a deterministic stub.

    Production code MUST NOT call this; it exists so unit tests can
    inject specific PASS/FAIL outcomes and assert the orchestrator's
    aggregation logic.
    """
    _SUITE_RUNNERS[suite] = runner


def get_suite_runner(suite: SuiteId) -> SuiteRunner:
    return _SUITE_RUNNERS[suite]


# ---------------------------------------------------------------------------
# Durable job registry — Rule #66 evidence survives process restart
# ---------------------------------------------------------------------------


class VerifyRecordCorruptError(_record_durability.RecordCorruptError):
    """Raised when a persisted Verify job cannot be replayed safely."""


class VerifyCapacityError(RuntimeError):
    """A configured Verify resource bound would be exceeded."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "verify_capacity_limit",
    ) -> None:
        super().__init__(message)
        self.reason = reason


class _PersistedVerifyJob(BaseModel):
    job_id: str
    # Legacy rows predate ownership. They remain usable by internal chain
    # validators but are never returned as another actor's newly-owned job.
    owner_actor: Optional[str] = None
    request: VerifyRunRequest
    status: str = Field(..., pattern="^(queued|running|done|failed)$")
    created_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    suite_reports: List[SuiteReport] = Field(default_factory=list)
    report: Optional[VerifyJobReport] = None
    signing_preparation: Optional[_VerifySigningPreparation] = None
    # Archival removes a terminal job from retained-capacity accounting and
    # the default history listing. The complete evidence stays in SQLite and
    # remains addressable by job id for signing and authority-chain checks.
    archived_at: Optional[float] = Field(None, ge=0.0)


_DB_PATH = Path(
    os.environ.get(
        "JIHAD_VERIFY_DB_PATH",
        str(Path(__file__).resolve().parent / "verify_jobs.db"),
    )
)
_DB_INITIALIZED = False
_DB_LOCK = threading.RLock()


def _db_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verify_jobs (
                job_id     TEXT PRIMARY KEY,
                data       TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )


def _encode_persisted_snapshot(snapshot: _PersistedVerifyJob) -> str:
    """Serialize without materialising post-sign schema defaults.

    Historical v4 reports use ``exclude_unset`` to distinguish fields present
    at signing from defaults introduced by later Fleet schema revisions.
    Re-emitting every current default during a metadata-only transition (for
    example setting ``archived_at``) would invalidate durable Ed25519 evidence.
    """
    report = snapshot.report
    if (
        report is None
        or not report._legacy_mission_id_present
    ):
        return snapshot.model_dump_json(exclude_unset=True)

    # A metadata-only transition such as archive must not rewrite the sealed
    # report with the current field name.  Re-emit the historical key while
    # keeping it absent from every current response model.
    payload = snapshot.model_dump(mode="json", exclude_unset=True)
    report_payload = payload.get("report")
    if not isinstance(report_payload, dict):
        raise ValueError("persisted Verify snapshot lost its report payload")
    report_payload.pop("simulation_scenario_id", None)
    report_payload["mission_id"] = report._legacy_mission_id
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _persist_snapshots(snapshots: List[_PersistedVerifyJob]) -> None:
    """Atomically commit complete snapshots before cache mutation."""
    encoded: List[Tuple[str, str, float]] = []
    updated_at = time.time()
    for snapshot in snapshots:
        data = _encode_persisted_snapshot(snapshot)
        encoded_size = len(data.encode("utf-8"))
        if encoded_size > _MAX_PERSISTED_JOB_BYTES:
            raise VerifyCapacityError(
                f"Verify job record is {encoded_size} bytes; configured maximum "
                f"is {_MAX_PERSISTED_JOB_BYTES}"
            )
        encoded.append((snapshot.job_id, data, updated_at))
    with _db_conn() as conn:
        conn.executemany(
            """
            INSERT INTO verify_jobs (job_id, data, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                data=excluded.data,
                updated_at=excluded.updated_at
            """,
            encoded,
        )


def _persist_snapshot(snapshot: _PersistedVerifyJob) -> None:
    """Commit one complete snapshot before any cache mutation."""
    _persist_snapshots([snapshot])


def _decode_persisted_job(row_id: str, raw: str) -> "_JobRecord":
    """Decode and authenticate one SQLite row before it becomes authority."""
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("persisted Verify row must be a JSON object")

        legacy_mission_id_present = False
        legacy_mission_id: Optional[str] = None
        raw_report = payload.get("report")
        if isinstance(raw_report, dict):
            if "mission_id" in raw_report:
                legacy_mission_id_present = True
                value = raw_report.pop("mission_id")
                if value is not None and not isinstance(value, str):
                    raise ValueError(
                        "historical report mission_id must be a string or null"
                    )
                legacy_mission_id = value
                if "simulation_scenario_id" not in raw_report:
                    raw_report["simulation_scenario_id"] = value

        # The request is not part of the report signature, but its selected
        # design identity must remain reachable under the current domain name.
        raw_request = payload.get("request")
        if isinstance(raw_request, dict) and "mission_id" in raw_request:
            if "simulation_scenario_id" not in raw_request:
                raw_request["simulation_scenario_id"] = raw_request["mission_id"]
            raw_request.pop("mission_id", None)

        snapshot = _PersistedVerifyJob.model_validate(payload)
        if snapshot.report is not None and legacy_mission_id_present:
            snapshot.report._legacy_mission_id_present = True
            snapshot.report._legacy_mission_id = legacy_mission_id
        if snapshot.job_id != row_id:
            raise ValueError(
                f"row id {row_id!r} != payload id {snapshot.job_id!r}"
            )
        if snapshot.report is not None and snapshot.report.job_id != row_id:
            raise ValueError("report.job_id does not match persisted row")
        if snapshot.status == "done" and snapshot.report is None:
            raise ValueError("done job has no final report")
        if snapshot.report is not None and any(
            value is not None
            for value in (
                snapshot.report.signed_at,
                snapshot.report.signed_by,
                snapshot.report.signed_hash,
                snapshot.report.signature,
                snapshot.report.signing_public_key_b64,
                snapshot.report.sign_audit_id,
            )
        ):
            blockers = verify_report_cryptographic_blockers(snapshot.report)
            if blockers:
                raise ValueError(
                    "signed report integrity failure: " + "; ".join(blockers)
                )
        return _JobRecord.from_persisted(snapshot)
    except Exception as exc:
        if isinstance(exc, (sqlite3.Error, VerifyRecordCorruptError)):
            raise
        raise VerifyRecordCorruptError(
            f"verify row {row_id!r} is corrupt: "
            f"{type(exc).__name__}: {exc}"
        ) from exc


def _load_all_from_db() -> Dict[str, "_JobRecord"]:
    if not _DB_PATH.exists():
        return {}
    loaded: Dict[str, _JobRecord] = {}
    with _db_conn() as conn:
        row_count, largest_row = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(LENGTH(CAST(data AS BLOB))), 0) "
            "FROM verify_jobs"
        ).fetchone()
        if row_count > _MAX_STORED_JOBS + _MAX_ARCHIVED_JOBS:
            raise VerifyCapacityError(
                f"Verify database contains {row_count} rows; configured "
                f"retained + archived maximum is "
                f"{_MAX_STORED_JOBS + _MAX_ARCHIVED_JOBS}"
            )
        if largest_row > _MAX_PERSISTED_JOB_BYTES:
            raise VerifyCapacityError(
                f"Verify database contains a {largest_row}-byte row; "
                f"configured maximum is {_MAX_PERSISTED_JOB_BYTES}"
            )
        rows = conn.execute(
            "SELECT job_id, data FROM verify_jobs ORDER BY updated_at, job_id"
        ).fetchall()
    for row_id, raw in rows:
        loaded[row_id] = _decode_persisted_job(row_id, raw)
    retained_count = sum(rec.archived_at is None for rec in loaded.values())
    archived_count = len(loaded) - retained_count
    if retained_count > _MAX_STORED_JOBS:
        raise VerifyCapacityError(
            f"Verify database contains {retained_count} retained rows; "
            f"configured maximum is {_MAX_STORED_JOBS}"
        )
    if archived_count > _MAX_ARCHIVED_JOBS:
        raise VerifyCapacityError(
            f"Verify database contains {archived_count} archived rows; "
            f"configured maximum is {_MAX_ARCHIVED_JOBS}"
        )
    return {
        job_id: rec
        for job_id, rec in sorted(
            loaded.items(),
            key=lambda item: (item[1].created_at, item[0]),
        )
    }


class _JobRecord:
    """One Verify job; SQLite is authoritative, this object is a cache."""

    __slots__ = (
        "job_id", "owner_actor", "request", "status", "events", "created_at",
        "started_at", "finished_at", "error", "suite_reports", "report",
        "signing_preparation", "archived_at",
        "subscribers", "lock",
    )

    def __init__(
        self,
        job_id: str,
        request: VerifyRunRequest,
        owner_actor: Optional[str] = None,
    ) -> None:
        self.job_id = job_id
        self.owner_actor = owner_actor
        self.request = request
        self.status = "queued"
        self.events: List[Dict[str, Any]] = []
        self.created_at = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.error: Optional[str] = None
        self.suite_reports: List[SuiteReport] = []
        self.report: Optional[VerifyJobReport] = None
        self.signing_preparation: Optional[_VerifySigningPreparation] = None
        self.archived_at: Optional[float] = None
        self.subscribers: List[
            Tuple[asyncio.AbstractEventLoop, asyncio.Queue]
        ] = []
        self.lock = threading.RLock()

    @property
    def suites_total(self) -> int:
        return len(self.request.suites)

    @property
    def suites_done(self) -> int:
        return len(self.suite_reports)

    def to_persisted(
        self,
        *,
        report: Optional[VerifyJobReport] = None,
        use_report_override: bool = False,
    ) -> _PersistedVerifyJob:
        return _PersistedVerifyJob(
            job_id=self.job_id,
            owner_actor=self.owner_actor,
            request=self.request,
            status=self.status,
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
            suite_reports=self.suite_reports,
            report=report if use_report_override else self.report,
            signing_preparation=self.signing_preparation,
            archived_at=self.archived_at,
        )

    @classmethod
    def from_persisted(cls, snapshot: _PersistedVerifyJob) -> "_JobRecord":
        rec = cls(snapshot.job_id, snapshot.request, snapshot.owner_actor)
        rec.status = snapshot.status
        rec.created_at = snapshot.created_at
        rec.started_at = snapshot.started_at
        rec.finished_at = snapshot.finished_at
        rec.error = snapshot.error
        rec.suite_reports = list(snapshot.suite_reports)
        rec.report = snapshot.report
        rec.signing_preparation = snapshot.signing_preparation
        rec.archived_at = snapshot.archived_at
        if rec.started_at is not None:
            rec.events.append({
                "type": "started",
                "job_id": rec.job_id,
                "suites_total": rec.suites_total,
            })
        rec.events.extend(
            {"type": "suite", "report": item.model_dump(mode="json")}
            for item in rec.suite_reports
        )
        if rec.report is not None:
            rec.events.append({
                "type": "done",
                "report": rec.report.model_dump(mode="json"),
            })
        elif rec.status == "failed":
            rec.events.append({"type": "failed", "error": rec.error})
        return rec

    def to_status(self) -> VerifyJobStatus:
        return VerifyJobStatus(
            job_id=self.job_id,
            status=self.status,
            suites_total=self.suites_total,
            suites_done=self.suites_done,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
        )


class _JobRegistry:
    """Async cache over the durable Verify job table."""

    def __init__(self) -> None:
        self._jobs: Dict[str, _JobRecord] = {}
        self._lock = asyncio.Lock()

    async def create(
        self,
        request: VerifyRunRequest,
        owner_actor: Optional[str] = None,
    ) -> _JobRecord:
        _ensure_db()
        async with self._lock:
            active = [
                rec for rec in self._jobs.values()
                if rec.status in {"queued", "running"}
            ]
            if len(active) >= _MAX_ACTIVE_JOBS:
                raise VerifyCapacityError(
                    "global active Verify job limit reached"
                )
            if owner_actor is not None:
                actor_active = sum(
                    rec.owner_actor == owner_actor for rec in active
                )
                if actor_active >= _MAX_ACTIVE_JOBS_PER_ACTOR:
                    raise VerifyCapacityError(
                        "per-actor active Verify job limit reached"
                    )
                actor_stored = sum(
                    rec.owner_actor == owner_actor
                    and rec.archived_at is None
                    for rec in self._jobs.values()
                )
                if actor_stored >= _MAX_STORED_JOBS_PER_ACTOR:
                    raise VerifyCapacityError(
                        "per-actor retained Verify job limit reached; "
                        "archive completed evidence before retrying",
                        reason="verify_retained_capacity_limit",
                    )
            retained_count = sum(
                rec.archived_at is None for rec in self._jobs.values()
            )
            if retained_count >= _MAX_STORED_JOBS:
                raise VerifyCapacityError(
                    "global retained Verify job limit reached; "
                    "archive completed evidence before retrying",
                    reason="verify_retained_capacity_limit",
                )
            job_id = uuid.uuid4().hex
            rec = _JobRecord(job_id, request, owner_actor)
            _persist_snapshot(rec.to_persisted())
            self._jobs[job_id] = rec
            return rec

    async def get(self, job_id: str) -> Optional[_JobRecord]:
        _ensure_db()
        async with self._lock:
            return self._jobs.get(job_id)

    async def list_(
        self,
        owner_actor: Optional[str] = None,
        *,
        include_archived: bool = False,
    ) -> List[_JobRecord]:
        _ensure_db()
        async with self._lock:
            return [
                rec for rec in self._jobs.values()
                if (owner_actor is None or rec.owner_actor == owner_actor)
                and (include_archived or rec.archived_at is None)
            ]

    async def archive_completed(self, owner_actor: str) -> int:
        """Archive every terminal retained job owned by ``owner_actor``.

        This is a visibility/capacity transition only: rows, reports,
        signatures, and direct job-id authority lookups remain intact.
        """
        _ensure_db()
        async with self._lock:
            candidates = sorted(
                (
                    rec for rec in self._jobs.values()
                    if rec.owner_actor == owner_actor
                    and rec.archived_at is None
                    and rec.status in {"done", "failed"}
                ),
                key=lambda rec: (rec.created_at, rec.job_id),
            )
            if not candidates:
                return 0
            archived_count = sum(
                rec.archived_at is not None for rec in self._jobs.values()
            )
            if archived_count + len(candidates) > _MAX_ARCHIVED_JOBS:
                raise VerifyCapacityError(
                    "Verify archive capacity would be exceeded",
                    reason="verify_archive_capacity_limit",
                )

            acquired: List[Any] = []
            try:
                for rec in candidates:
                    rec.lock.acquire()
                    acquired.append(rec.lock)
                archived_at = time.time()
                snapshots = []
                for rec in candidates:
                    snapshot = rec.to_persisted()
                    snapshot.archived_at = archived_at
                    snapshots.append(snapshot)
                _persist_snapshots(snapshots)
                for rec in candidates:
                    rec.archived_at = archived_at
            finally:
                for lock in reversed(acquired):
                    lock.release()
            return len(candidates)

    def clear_for_tests(self) -> None:
        self._jobs.clear()


_registry = _JobRegistry()


def _enforce_run_rate(actor: str) -> None:
    """Sliding-window rate limit for the expensive job-creation boundary."""
    now = time.monotonic()
    cutoff = now - 60.0
    with _RUN_RATE_LOCK:
        # Bound the limiter itself. Without global eviction, unique principals
        # could exhaust memory even though every individual deque was small.
        for known_actor, known_bucket in list(_RUN_RATE_BUCKETS.items()):
            while known_bucket and known_bucket[0] <= cutoff:
                known_bucket.popleft()
            if not known_bucket:
                _RUN_RATE_BUCKETS.pop(known_actor, None)
        bucket = _RUN_RATE_BUCKETS.get(actor)
        if bucket is None:
            if len(_RUN_RATE_BUCKETS) >= _MAX_RATE_ACTOR_BUCKETS:
                raise HTTPException(
                    status_code=429,
                    detail={
                        "message": "Verify rate-limiter identity capacity reached.",
                        "reason": "verify_rate_limiter_capacity",
                        "max_actor_buckets": _MAX_RATE_ACTOR_BUCKETS,
                    },
                    headers={"Retry-After": "60"},
                )
            bucket = collections.deque()
            _RUN_RATE_BUCKETS[actor] = bucket
        if len(bucket) >= _RUNS_PER_MINUTE:
            retry_after = max(1, math.ceil(60.0 - (now - bucket[0])))
            raise HTTPException(
                status_code=429,
                detail={
                    "message": "Verify run rate limit exceeded.",
                    "reason": "verify_rate_limit",
                    "limit_per_minute": _RUNS_PER_MINUTE,
                },
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


def _assert_job_access(rec: _JobRecord, actor: str) -> None:
    """Reject cross-actor access without revealing that a job exists."""
    if rec.owner_actor is not None and rec.owner_actor != actor:
        raise HTTPException(status_code=404, detail="unknown job_id")


def _issue_ws_ticket(job_id: str, actor: str) -> VerifyStreamTicketOut:
    now = time.monotonic()
    expires_at_monotonic = now + _WS_TICKET_TTL_S
    token = secrets.token_urlsafe(32)
    with _WS_TICKET_LOCK:
        expired = [
            key for key, (_, _, expiry) in _WS_TICKETS.items()
            if expiry <= now
        ]
        for key in expired:
            _WS_TICKETS.pop(key, None)
        if len(_WS_TICKETS) >= _MAX_WS_TICKETS:
            raise HTTPException(
                status_code=429,
                detail={
                    "message": "Verify WebSocket ticket capacity reached.",
                    "reason": "verify_ws_ticket_capacity",
                },
            )
        _WS_TICKETS[token] = (job_id, actor, expires_at_monotonic)
    return VerifyStreamTicketOut(
        ticket=token,
        expires_at=time.time() + _WS_TICKET_TTL_S,
    )


def _consume_ws_ticket(ticket: Optional[str], job_id: str) -> Optional[str]:
    if not ticket:
        return None
    now = time.monotonic()
    with _WS_TICKET_LOCK:
        record = _WS_TICKETS.pop(ticket, None)
    if record is None:
        return None
    bound_job_id, actor, expiry = record
    if expiry <= now or not hmac.compare_digest(bound_job_id, job_id):
        return None
    return actor


def _ensure_db() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with _DB_LOCK:
        if _DB_INITIALIZED:
            return
        if _DB_PATH.exists():
            # Existing file is evidence. Do not CREATE missing tables over a
            # damaged/wrong database and reinterpret it as an empty store.
            loaded = _load_all_from_db()
        else:
            _init_db()
            loaded = {}
        # A process restart cannot resume an in-flight coroutine. Persist a
        # loud terminal state instead of leaving the UI polling forever.
        for rec in loaded.values():
            if rec.status in {"queued", "running"}:
                rec.status = "failed"
                rec.error = "interrupted_by_server_restart"
                rec.finished_at = time.time()
                rec.events.append({"type": "failed", "error": rec.error})
                _persist_snapshot(rec.to_persisted())
        _registry._jobs = loaded
        _DB_INITIALIZED = True


def get_job_for_authority(job_id: str) -> Optional[_JobRecord]:
    """Synchronous durable lookup for tests and read-only inspection."""
    _ensure_db()
    return _registry._jobs.get(job_id)


def load_job_for_authority_fresh(job_id: str) -> Optional[_JobRecord]:
    """Read one authority decision directly from SQLite, bypassing cache.

    Approval is a new irreversible decision and must not rely on a browser
    snapshot or a possibly stale/mutated in-process object. The row is size-
    checked, decoded, and cryptographically authenticated on every call.
    """
    _ensure_db()
    with _db_conn() as conn:
        row = conn.execute(
            "SELECT data, LENGTH(CAST(data AS BLOB)) FROM verify_jobs "
            "WHERE job_id=?",
            (job_id,),
        ).fetchone()
    if row is None:
        return None
    raw, encoded_size = row
    if encoded_size > _MAX_PERSISTED_JOB_BYTES:
        raise VerifyCapacityError(
            f"Verify row {job_id!r} exceeds the configured record-size limit"
        )
    return _decode_persisted_job(job_id, raw)


def load_signed_report_by_hash_fresh(
    signed_hash: str,
) -> Optional[VerifyJobReport]:
    """Resolve one signed design-evidence report directly from SQLite."""
    if re.fullmatch(r"[0-9a-f]{64}", signed_hash) is None:
        raise ValueError("signed_hash must be lowercase SHA-256 hex")
    _ensure_db()
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT job_id, data, LENGTH(CAST(data AS BLOB)) "
            "FROM verify_jobs "
            "WHERE json_extract(data, '$.report.signed_hash')=? "
            "ORDER BY job_id",
            (signed_hash,),
        ).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise RuntimeError("duplicate signed Verify report hash")
    job_id, raw, encoded_size = rows[0]
    if encoded_size > _MAX_PERSISTED_JOB_BYTES:
        raise VerifyCapacityError(
            f"Verify row {job_id!r} exceeds the configured record-size limit"
        )
    record = _decode_persisted_job(job_id, raw)
    report = record.report
    if report is None or report.signed_hash != signed_hash:
        raise RuntimeError("signed Verify report index does not match payload")
    return report


def get_registry() -> _JobRegistry:
    return _registry


def set_registry(registry: _JobRegistry) -> None:
    global _registry
    _registry = registry


def _reset_for_tests() -> None:
    """Drop every job + reset the suite runner table to defaults."""
    global _DB_INITIALIZED
    with _JOB_FUTURES_LOCK:
        outstanding = list(_JOB_FUTURES.values())
    for future in outstanding:
        try:
            future.result(timeout=5.0)
        except concurrent.futures.TimeoutError:
            future.cancel()
    with _DB_LOCK:
        _init_db()
        with _db_conn() as conn:
            conn.execute("DELETE FROM verify_jobs")
        _DB_INITIALIZED = True
    _registry.clear_for_tests()
    with _RUN_RATE_LOCK:
        _RUN_RATE_BUCKETS.clear()
    with _WS_TICKET_LOCK:
        _WS_TICKETS.clear()
    _SUITE_RUNNERS[SuiteId.PROPERTY] = _suite_property
    _SUITE_RUNNERS[SuiteId.DIFFERENTIAL] = _suite_differential
    _SUITE_RUNNERS[SuiteId.SENTINEL] = _suite_sentinel
    _SUITE_RUNNERS[SuiteId.SANITIZER] = _suite_sanitizer


def _simulate_restart_for_tests() -> None:
    """Clear only process memory, then replay the durable store."""
    global _DB_INITIALIZED
    _registry.clear_for_tests()
    _DB_INITIALIZED = False
    _ensure_db()


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------


async def _publish(rec: _JobRecord, event: Dict[str, Any]) -> None:
    """Buffer + fan out to live WS subscribers (drop slow ones)."""
    with rec.lock:
        rec.events.append(event)
        subscribers = list(rec.subscribers)
    for loop, queue in subscribers:
        def _deliver(q: asyncio.Queue = queue) -> None:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Bounded queue: a slow client loses live frames and can use
                # authenticated REST to recover the durable final report. A
                # terminal frame must still be delivered so the socket cannot
                # hang forever behind stale progress events.
                if event.get("type") in {"done", "failed"}:
                    while not q.empty():
                        q.get_nowait()
                    q.put_nowait(event)

        loop.call_soon_threadsafe(_deliver)


def _aggregate_status(reports: List[SuiteReport]) -> SuiteStatus:
    """Compute the overall verdict.

    Rules:
      * any ``error`` → ``error``  (suite itself crashed)
      * any ``fail``  → ``fail``
      * any ``skip``  → ``skip``  (incomplete evidence is never PASS)
      * otherwise → ``pass``
    """
    statuses = {r.status for r in reports}
    if SuiteStatus.ERROR.value in statuses or SuiteStatus.ERROR in statuses:
        return SuiteStatus.ERROR
    if SuiteStatus.FAIL.value in statuses or SuiteStatus.FAIL in statuses:
        return SuiteStatus.FAIL
    if SuiteStatus.SKIP.value in statuses or SuiteStatus.SKIP in statuses:
        return SuiteStatus.SKIP
    return SuiteStatus.PASS


def canonical_verify_request_bytes(request: VerifyRunRequest) -> bytes:
    """Deterministic identity snapshot for the run that produced a report."""
    return json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _canonical_fleet_evidence_bytes(
    request: batch_runs.BatchRunRequest,
    report: batch_runs.BatchHarnessReportOut,
) -> bytes:
    return json.dumps(
        {
            "request": request.model_dump(mode="json"),
            "report": report.model_dump(mode="json"),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


_SELECTED_ROCKET_RADIAL_P90_MAX_M = 15.0
_SELECTED_ROCKET_SUCCESS_RATE_MIN = 0.95
_SELECTED_ROCKET_SEEDS_PER_RANGE = 50
_SELECTED_ROCKET_RANGE_FRACTIONS = (
    batch_runs.DEFAULT_FLEET_RANGE_FRACTIONS
)
_SELECTED_ROCKET_SINGLE_RANGE_FRACTIONS = (
    batch_runs.DEFAULT_FLEET_SINGLE_RANGE_FRACTION,
)


def _fleet_evidence_consistency_blockers(
    evidence: VerifyFleetAcceptance,
    *,
    expected_rocket_id: Optional[str] = None,
) -> List[str]:
    """Recompute the selected-rocket verdict from signed batch evidence.

    The batch runner remains reusable for engineering campaigns over many
    rockets.  Certification authority is narrower: Page 5.0 evidence must
    contain exactly the one catalog rocket identified by the Verify request.
    """
    blockers: List[str] = list(evidence.blockers)
    if evidence.evaluation_status != "evaluated":
        blockers.append("Fleet Acceptance evidence is not evaluable")
        return list(dict.fromkeys(blockers))
    if evidence.request is None or evidence.report is None:
        blockers.append("Fleet Acceptance request/report snapshot is missing")
        return list(dict.fromkeys(blockers))

    request = evidence.request
    report = evidence.report
    if expected_rocket_id is not None and request.rocket_ids != [expected_rocket_id]:
        blockers.append(
            "Selected-rocket acceptance must contain exactly Verify rocket "
            f"'{expected_rocket_id}'; got {request.rocket_ids!r}"
        )
    if expected_rocket_id is not None:
        gate = request.gate
        if request.seeds != _SELECTED_ROCKET_SEEDS_PER_RANGE:
            blockers.append(
                "Selected-rocket authority requires exactly "
                f"{_SELECTED_ROCKET_SEEDS_PER_RANGE} Monte Carlo seeds per "
                f"range scenario; got {request.seeds}"
            )
        prescribed_thresholds = (
            gate.cep_max_m,
            gate.fleet_median_cep_max_m,
            gate.fleet_worst_cep_max_m,
        )
        if any(
            not math.isclose(
                value,
                _SELECTED_ROCKET_RADIAL_P90_MAX_M,
                rel_tol=0.0,
                abs_tol=1e-12,
            )
            for value in prescribed_thresholds
        ):
            blockers.append(
                "Selected-rocket authority requires fixed radial-miss P90 "
                f"thresholds of {_SELECTED_ROCKET_RADIAL_P90_MAX_M:.3f} m"
            )
        if not math.isclose(
            gate.success_rate_min,
            _SELECTED_ROCKET_SUCCESS_RATE_MIN,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            blockers.append(
                "Selected-rocket authority requires fixed success-rate "
                f"threshold {_SELECTED_ROCKET_SUCCESS_RATE_MIN:.3f}"
            )
        requested_fractions = tuple(request.range_fractions or ())
        required_fractions = (
            _SELECTED_ROCKET_RANGE_FRACTIONS
            if request.range_matrix_enabled
            else _SELECTED_ROCKET_SINGLE_RANGE_FRACTIONS
        )
        if requested_fractions != required_fractions:
            blockers.append(
                "Selected-rocket authority requires the server-pinned "
                f"{'multi-range' if request.range_matrix_enabled else 'single-range'} "
                "in-envelope profile "
                f"{list(required_fractions)!r}; got "
                f"{list(requested_fractions)!r}"
            )
    # v5 is the first schema that records both independent operator selections
    # while preserving ordered measured provenance for every selected cell.
    if report.evidence_version < 5:
        blockers.append(
            "Fleet evidence predates canonical runtime provenance for optional "
            "ordered launch-altitude/range coverage; "
            "rerun Fleet Acceptance"
        )
    if report.execution_source != "canonical_run_pipeline":
        blockers.append(
            "Fleet execution_source is not the canonical /api/runs pipeline"
        )
    if request.modes != ["CATALOG_REFERENCE"]:
        blockers.append(
            "Fleet authority requires the per-rocket CATALOG_REFERENCE mode"
        )
    canonical = _canonical_fleet_evidence_bytes(request, report)
    expected_hash = hashlib.sha256(canonical).hexdigest()
    if evidence.evidence_sha256 is None or not hmac.compare_digest(
        evidence.evidence_sha256, expected_hash
    ):
        blockers.append("Fleet Acceptance evidence_sha256 does not match snapshot")

    if report.gate != request.gate:
        blockers.append("Fleet report thresholds differ from its request snapshot")
    if request.modes == ["CATALOG_REFERENCE"]:
        if report.target is not None:
            blockers.append(
                "Catalog-reference Fleet report must not claim one shared target"
            )
    elif report.target != request.target:
        blockers.append("Fleet report target differs from its request snapshot")
    if report.seeds != request.seeds or report.base_seed != request.base_seed:
        blockers.append("Fleet report seed configuration differs from its request")
    if report.n_rockets != len(request.rocket_ids):
        blockers.append("Fleet rocket count differs from its request snapshot")
    if report.n_modes != len(request.modes):
        blockers.append("Fleet mode count differs from its request snapshot")
    if report.range_matrix_enabled != request.range_matrix_enabled:
        blockers.append(
            "Fleet report range-matrix selection differs from its request"
        )
    if report.altitude_matrix_enabled != request.altitude_matrix_enabled:
        blockers.append(
            "Fleet report altitude-matrix selection differs from its request"
        )
    requested_fractions = request.range_fractions or []
    requested_altitudes_by_rocket = request.launch_altitudes_by_rocket or {}
    if set(requested_altitudes_by_rocket) != set(request.rocket_ids):
        blockers.append(
            "Fleet request does not pin one altitude axis for every rocket"
        )
    requested_altitude_counts = {
        len(axis) for axis in requested_altitudes_by_rocket.values()
    }
    requested_altitude_count = (
        next(iter(requested_altitude_counts))
        if len(requested_altitude_counts) == 1
        else 0
    )
    if len(requested_altitude_counts) > 1:
        blockers.append(
            "Fleet rockets do not share one altitude×range matrix shape"
        )
    flattened_request_altitudes = request.launch_altitudes_m or []
    expected_flattened_altitudes = (
        requested_altitudes_by_rocket.get(request.rocket_ids[0], [])
        if len(request.rocket_ids) == 1
        else []
    )
    if flattened_request_altitudes != expected_flattened_altitudes:
        blockers.append(
            "Fleet flattened launch-altitude axis is inconsistent with its "
            "per-rocket profile"
        )
    if report.n_range_scenarios != len(requested_fractions):
        blockers.append(
            "Fleet range-scenario count differs from its request snapshot"
        )
    if report.n_launch_altitude_scenarios != requested_altitude_count:
        blockers.append(
            "Fleet launch-altitude count differs from its request snapshot"
        )
    if report.launch_altitudes_m != expected_flattened_altitudes:
        blockers.append(
            "Fleet report launch-altitude axis differs from its request snapshot"
        )
    if report.launch_altitudes_by_rocket != requested_altitudes_by_rocket:
        blockers.append(
            "Fleet report per-rocket altitude axes differ from its request snapshot"
        )
    if report.altitude_envelope_sha256 != (
        request.altitude_envelope_sha256 or ""
    ):
        blockers.append(
            "Fleet report altitude-envelope hash differs from its request snapshot"
        )
    measured_profiles_by_identity: Dict[tuple[str, float], Dict[str, Any]] = {}
    measured_profile_hashes: Dict[str, str] = {}
    profile_rocket_ids = list(request.rocket_ids)
    for profile_rocket_id in profile_rocket_ids:
        try:
            measured_slices, measured_artifact_hash = (
                batch_runs.select_fleet_launch_altitude_slices(
                    profile_rocket_id,
                    altitude_matrix_enabled=request.altitude_matrix_enabled,
                )
            )
        except ValueError as exc:
            blockers.append(
                "Fleet launch-altitude profile cannot be verified for "
                f"{profile_rocket_id}: {exc}"
            )
        else:
            measured_profile_hashes[profile_rocket_id] = measured_artifact_hash
            measured_altitudes = [
                item["launch_altitude_m"] for item in measured_slices
            ]
            measured_profiles_by_identity.update({
                (profile_rocket_id, item["launch_altitude_m"]): item
                for item in measured_slices
            })
            if (
                requested_altitudes_by_rocket.get(profile_rocket_id)
                != measured_altitudes
            ):
                blockers.append(
                    f"Fleet request launch-altitude axis for {profile_rocket_id} "
                    "differs from the selected measured profile"
                )
    if len(measured_profile_hashes) == len(profile_rocket_ids):
        measured_profile_set_hash = batch_runs.fleet_profile_set_sha256(
            measured_profile_hashes
        )
        if (
            request.altitude_envelope_sha256 is None
            or not hmac.compare_digest(
                request.altitude_envelope_sha256,
                measured_profile_set_hash,
            )
        ):
            blockers.append(
                "Fleet request does not pin the current measured "
                "altitude-envelope profile set"
            )
    expected_cells = (
        len(request.modes)
        * len(requested_fractions)
        * sum(
            len(requested_altitudes_by_rocket.get(rocket_id, []))
            for rocket_id in request.rocket_ids
        )
    )
    if len(report.cells) != expected_cells:
        blockers.append(
            f"Fleet report has {len(report.cells)} cells; expected {expected_cells}"
        )
    expected_identities = [
        (rocket_id, mode, altitude_m, fraction)
        for rocket_id in request.rocket_ids
        for mode in request.modes
        for altitude_m in requested_altitudes_by_rocket.get(rocket_id, [])
        for fraction in requested_fractions
    ]
    actual_identities = [
        (
            cell.rocket_id,
            cell.mode,
            cell.launch_altitude_m,
            cell.range_fraction,
        )
        for cell in report.cells
    ]
    if collections.Counter(actual_identities) != collections.Counter(
        expected_identities
    ):
        blockers.append(
            "Fleet cell identities do not exactly cover the requested matrix"
        )
    if actual_identities != expected_identities:
        blockers.append(
            "Fleet cells are not in deterministic altitude-then-range order"
        )

    recomputed_passes = 0
    cep_values: List[float] = []
    for cell in report.cells:
        reasons: List[str] = []
        if (
            cell.range_fraction is None
            or cell.target_range_m is None
            or cell.envelope_max_range_m is None
            or cell.launch_altitude_m is None
            or not cell.launch_altitude_kind
            or cell.launch_ground_reference_altitude_msl_m is None
            or cell.launch_latitude_deg is None
            or cell.launch_longitude_deg is None
            or not cell.atmosphere_profile_id
            or not cell.launch_site_id
        ):
            reasons.append("altitude×range scenario provenance is incomplete")
        else:
            if not all(math.isfinite(value) for value in (
                cell.range_fraction,
                cell.target_range_m,
                cell.envelope_max_range_m,
                cell.launch_altitude_m,
                cell.launch_ground_reference_altitude_msl_m,
                cell.launch_latitude_deg,
                cell.launch_longitude_deg,
            )):
                reasons.append("altitude×range scenario provenance is non-finite")
            measured_profile = measured_profiles_by_identity.get(
                (cell.rocket_id, cell.launch_altitude_m)
            )
            measured_max_range_m = (
                measured_profile["max_range_m"]
                if measured_profile is not None
                else None
            )
            if measured_max_range_m is None or not math.isclose(
                cell.envelope_max_range_m,
                measured_max_range_m or 0.0,
                rel_tol=1e-12,
                abs_tol=1e-6,
            ):
                reasons.append(
                    "cell range envelope does not match its measured launch altitude"
                )
            if measured_profile is None or (
                not math.isclose(
                    cell.launch_latitude_deg,
                    measured_profile["latitude_deg"],
                    rel_tol=0.0,
                    abs_tol=1e-9,
                )
                or not math.isclose(
                    cell.launch_longitude_deg,
                    measured_profile["longitude_deg"],
                    rel_tol=0.0,
                    abs_tol=1e-9,
                )
                or cell.atmosphere_profile_id
                != measured_profile["atmosphere_profile_id"]
                or cell.launch_site_id != measured_profile["launch_site_id"]
                or cell.launch_altitude_kind
                != measured_profile["launch_altitude_kind"]
                or not math.isclose(
                    cell.launch_ground_reference_altitude_msl_m,
                    measured_profile["ground_reference_altitude_msl_m"],
                    rel_tol=0.0,
                    abs_tol=1e-6,
                )
            ):
                reasons.append(
                    "cell launch condition does not match its measured profile"
                )
            expected_target_range_m = (
                cell.range_fraction * cell.envelope_max_range_m
            )
            if not math.isclose(
                cell.target_range_m,
                expected_target_range_m,
                rel_tol=1e-12,
                abs_tol=1e-6,
            ):
                reasons.append(
                    "target range is inconsistent with its envelope fraction"
                )
            if cell.target_range_m > cell.envelope_max_range_m:
                reasons.append("target range exceeds measured mission envelope")
        if (
            request.altitude_envelope_sha256 is None
            or not hmac.compare_digest(
                cell.altitude_envelope_sha256,
                request.altitude_envelope_sha256,
            )
        ):
            reasons.append("cell altitude-envelope provenance hash is inconsistent")
        if cell.execution_source != "canonical_run_pipeline":
            blockers.append(
                f"Fleet cell {cell.rocket_id}/{cell.mode} lacks canonical runtime provenance"
            )
        if not re.fullmatch(r"[0-9a-f]{64}", cell.request_fingerprint_sha256):
            blockers.append(
                f"Fleet cell {cell.rocket_id}/{cell.mode} lacks a valid RunRequest fingerprint"
            )
        radial_p90 = cell.radial_miss_p90_m
        distance_metrics = (
            cell.cep_50_m,
            cell.cep_90_m,
            cell.cep_99_m,
            cell.miss_max_m,
            cell.miss_mean_m,
            cell.radial_miss_p50_m,
            cell.radial_miss_p90_m,
            cell.radial_miss_p99_m,
        )
        bias_metrics = (cell.range_bias_m, cell.cross_bias_m)
        distribution_metrics = distance_metrics + bias_metrics
        if cell.n_success == 0:
            if report.evidence_version >= 2 and any(
                value is not None for value in distribution_metrics
            ):
                blockers.append(
                    f"Fleet cell {cell.rocket_id}/{cell.mode} claims distance metrics "
                    "without a successful trajectory"
                )
            radial_p90 = None
        elif report.evidence_version >= 2:
            required_metrics = (
                distance_metrics
                if cell.mode == "CATALOG_REFERENCE"
                else distribution_metrics
            )
            if any(value is None for value in required_metrics):
                blockers.append(
                    f"Fleet cell {cell.rocket_id}/{cell.mode} lacks successful-run metrics"
                )
            elif cell.mode == "CATALOG_REFERENCE" and any(
                value is not None for value in bias_metrics
            ):
                blockers.append(
                    f"Fleet cell {cell.rocket_id}/{cell.mode} claims bias against "
                    "a shared target that catalog-reference mode does not have"
                )
            elif not math.isclose(
                radial_p90, cell.cep_90_m, rel_tol=1e-12, abs_tol=1e-12
            ):
                blockers.append(
                    f"Fleet cell {cell.rocket_id}/{cell.mode} legacy CEP alias drifted"
                )
        else:
            radial_p90 = cell.cep_90_m
        if not all(
            math.isfinite(value) for value in (cell.success_rate, cell.wall_time_s)
        ) or not all(
            math.isfinite(value)
            for value in distribution_metrics
            if value is not None
        ):
            reasons.append("cell metrics contain non-finite values")
        if any(
            value < 0.0
            for value in (
                cell.cep_50_m,
                cell.cep_90_m,
                cell.cep_99_m,
                cell.miss_max_m,
                cell.miss_mean_m,
                cell.wall_time_s,
            )
            if value is not None
        ):
            reasons.append("cell distance/time metrics contain negative values")
        if cell.n_runs != request.seeds:
            reasons.append("n_runs differs from requested seeds")
        if cell.n_success > cell.n_runs:
            reasons.append("n_success exceeds n_runs")
        expected_rate = cell.n_success / cell.n_runs if cell.n_runs else 0.0
        if not math.isclose(
            cell.success_rate, expected_rate, rel_tol=1e-12, abs_tol=1e-12
        ):
            reasons.append("success_rate is inconsistent with run counts")
        if cell.success_rate < request.gate.success_rate_min:
            reasons.append("success_rate gate failed")
        if cell.n_success == 0:
            reasons.append("no successful runs")
        elif radial_p90 is None:
            reasons.append("successful-run radial-miss P90 is unavailable")
        elif radial_p90 > request.gate.cep_max_m:
            reasons.append("radial-miss P90 gate failed")
        expected_pass = not reasons
        if cell.passed != expected_pass:
            blockers.append(
                f"Fleet cell {cell.rocket_id}/{cell.mode} verdict is inconsistent"
            )
        if cell.passed and cell.failure_reasons:
            blockers.append(
                f"Fleet cell {cell.rocket_id}/{cell.mode} has PASS with failure reasons"
            )
        if not cell.passed and not cell.failure_reasons:
            blockers.append(
                f"Fleet cell {cell.rocket_id}/{cell.mode} has FAIL without reasons"
            )
        if expected_pass:
            recomputed_passes += 1
        if radial_p90 is not None:
            cep_values.append(radial_p90)

    recomputed_fails = len(report.cells) - recomputed_passes
    if report.n_pass != recomputed_passes or report.n_fail != recomputed_fails:
        blockers.append("Fleet pass/fail counters are inconsistent with cells")
    all_cells_have_metrics = len(cep_values) == len(report.cells)
    if all_cells_have_metrics and cep_values:
        sorted_cep = sorted(cep_values)
        midpoint = len(sorted_cep) // 2
        median_cep = (
            sorted_cep[midpoint]
            if len(sorted_cep) % 2
            else (sorted_cep[midpoint - 1] + sorted_cep[midpoint]) / 2.0
        )
        worst_cep = max(sorted_cep)
        if report.fleet_median_cep_90_m is None or not math.isclose(
            report.fleet_median_cep_90_m,
            median_cep,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            blockers.append("Fleet median CEP-90 aggregate is inconsistent")
        if report.fleet_worst_cep_90_m is None or not math.isclose(
            report.fleet_worst_cep_90_m,
            worst_cep,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            blockers.append("Fleet worst CEP-90 aggregate is inconsistent")
        if report.evidence_version >= 2:
            if report.fleet_median_radial_p90_m is None or not math.isclose(
                report.fleet_median_radial_p90_m,
                median_cep,
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                blockers.append("Fleet median radial-miss P90 aggregate is inconsistent")
            if report.fleet_worst_radial_p90_m is None or not math.isclose(
                report.fleet_worst_radial_p90_m,
                worst_cep,
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                blockers.append("Fleet worst radial-miss P90 aggregate is inconsistent")
        expected_overall = (
            recomputed_fails == 0
            and median_cep <= request.gate.fleet_median_cep_max_m
            and worst_cep <= request.gate.fleet_worst_cep_max_m
        )
    else:
        if report.evidence_version >= 2 and any(
            value is not None
            for value in (
                report.fleet_median_cep_90_m,
                report.fleet_worst_cep_90_m,
                report.fleet_median_radial_p90_m,
                report.fleet_worst_radial_p90_m,
            )
        ):
            blockers.append(
                "Fleet report claims aggregates while one or more cells lack metrics"
            )
        expected_overall = False
    if report.overall_pass != expected_overall:
        blockers.append("Fleet overall_pass is inconsistent with unified gates")
    if report.overall_pass and report.failure_reasons:
        blockers.append("Fleet report has PASS with aggregate failure reasons")
    if not report.overall_pass and not report.failure_reasons:
        blockers.append("Fleet report has FAIL without aggregate failure reasons")
    if evidence.overall_pass != (expected_overall and not blockers):
        blockers.append("Fleet embedded overall_pass is inconsistent")
    if not expected_overall:
        blockers.append("Fleet Acceptance unified verdict is not PASS")
    return list(dict.fromkeys(blockers))


def _compute_verify_fleet_acceptance(
    request: VerifyRunRequest,
) -> VerifyFleetAcceptance:
    if request.fleet_job_id is None:
        return VerifyFleetAcceptance(
            evaluation_status="not_evaluable",
            blockers=["durable Fleet Acceptance job id is required"],
        )
    try:
        fleet_request, fleet_report = batch_runs.get_durable_batch_evidence(
            request.fleet_job_id
        )
    except batch_runs.BatchEvidenceError as exc:
        return VerifyFleetAcceptance(
            evaluation_status="not_evaluable",
            fleet_job_id=request.fleet_job_id,
            blockers=[str(exc)],
        )
    evidence_hash = hashlib.sha256(
        _canonical_fleet_evidence_bytes(fleet_request, fleet_report)
    ).hexdigest()
    candidate = VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id=request.fleet_job_id,
        request=fleet_request,
        report=fleet_report,
        evidence_sha256=evidence_hash,
        overall_pass=fleet_report.overall_pass,
    )
    if request.rocket_id is None:
        blockers = [
            "rocket_id is required to bind selected-rocket acceptance evidence"
        ]
        blockers.extend(_fleet_evidence_consistency_blockers(candidate))
    else:
        blockers = _fleet_evidence_consistency_blockers(
            candidate,
            expected_rocket_id=request.rocket_id,
        )
    candidate.blockers = blockers
    candidate.overall_pass = fleet_report.overall_pass and not blockers
    return candidate


def _not_evaluable_acceptance(
    request: VerifyRunRequest,
    *blockers: str,
) -> VerifyGncAcceptance:
    return VerifyGncAcceptance(
        evaluation_status="not_evaluable",
        gnc_id=request.gnc_id,
        blockers=list(blockers),
        overall_pass=False,
    )


def _compute_verify_gnc_acceptance(
    request: VerifyRunRequest,
) -> VerifyGncAcceptance:
    """Compute and gate all eight metrics for the signed GNC identity.

    Missing identity/targets/configuration are represented as explicit
    ``not_evaluable`` evidence. They never disappear and never become PASS.
    This keeps the suite runner useful to legacy clients while the authority
    gate remains fail-closed.
    """
    if request.gnc_id is None:
        return _not_evaluable_acceptance(
            request,
            "signed GNC id is required for controller acceptance",
        )
    if request.acceptance_targets is None:
        return _not_evaluable_acceptance(
            request,
            "rise/settling/command-lag design targets are required",
        )

    try:
        gnc_record = gnc.get_gnc_draft(request.gnc_id)
    except HTTPException as exc:
        return _not_evaluable_acceptance(
            request,
            f"GNC record cannot be resolved: {exc.detail}",
        )
    if (
        gnc_record.signed_at is None
        or gnc_record.signed_by is None
        or gnc_record.signed_hash is None
    ):
        return _not_evaluable_acceptance(
            request,
            "GNC record is not signed",
        )

    canonical_gnc = gnc.canonical_gnc_signature_bytes(
        gnc_record.draft, gnc_record.sign_margin_gate)
    recomputed_gnc_hash = hashlib.sha256(canonical_gnc).hexdigest()
    if not hmac.compare_digest(recomputed_gnc_hash, gnc_record.signed_hash):
        return _not_evaluable_acceptance(
            request,
            "GNC signed_hash does not match its durable canonical draft",
        )

    control = gnc_record.draft.get("control")
    if not isinstance(control, dict):
        return _not_evaluable_acceptance(
            request,
            "signed GNC draft has no typed control block",
        )
    backend = control.get("backend")
    if not isinstance(backend, str) or not backend:
        return _not_evaluable_acceptance(
            request,
            "signed GNC control backend is missing",
        )

    margin_gate = gnc_record.sign_margin_gate
    if not isinstance(margin_gate, dict) or margin_gate.get("status") != "passed":
        reason = (
            margin_gate.get("reason", "missing")
            if isinstance(margin_gate, dict)
            else "missing"
        )
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=[
                "signed GNC has no passed vehicle stability-margin gate "
                f"(status/reason={reason!r})"
            ],
            overall_pass=False,
        )
    if margin_gate.get("control_backend") != backend:
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=["signed GNC margin-gate backend does not match its draft"],
            overall_pass=False,
        )

    vehicle_preset_id = margin_gate.get("vehicle_preset_id")
    if not isinstance(vehicle_preset_id, str) or not vehicle_preset_id:
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=["signed GNC margin gate has no vehicle preset identity"],
            overall_pass=False,
        )

    try:
        control_params = gnc.control_params_from_draft_control(control)
        sweep = controls_design.vehicle_stability_sweep(
            vehicle_preset_id,
            backend,
            control_params,
        )
        metrics = acceptance.compute_acceptance_report(
            backend,
            control_params=control_params,
        )
    except Exception as exc:  # noqa: BLE001 — evidence records the hard fault
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=[
                "acceptance harness failed: "
                f"{type(exc).__name__}: {exc}"
            ],
            overall_pass=False,
        )
    if metrics is None:
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=[
                f"eight-metric acceptance is not defined for backend '{backend}'"
            ],
            overall_pass=False,
        )

    def _same_optional_number(stored: object, current: object) -> bool:
        if stored is None or current is None:
            return stored is None and current is None
        return (
            isinstance(stored, (int, float))
            and isinstance(current, (int, float))
            and math.isfinite(stored)
            and math.isfinite(current)
            and math.isclose(float(stored), float(current), rel_tol=1e-9, abs_tol=1e-12)
        )

    persisted_matches_sweep = (
        margin_gate.get("points_swept") == len(sweep.points)
        and _same_optional_number(
            margin_gate.get("worst_gm_db"), sweep.worst_gm_db
        )
        and _same_optional_number(
            margin_gate.get("worst_gm_mach"), sweep.worst_gm_mach
        )
        and _same_optional_number(
            margin_gate.get("worst_pm_deg"), sweep.worst_pm_deg
        )
        and _same_optional_number(
            margin_gate.get("worst_pm_mach"), sweep.worst_pm_mach
        )
    )
    if not persisted_matches_sweep:
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=[
                "signed GNC margin evidence does not match deterministic "
                "recomputation from its draft and vehicle preset"
            ],
            overall_pass=False,
        )

    worst_gm = sweep.worst_gm_db
    worst_pm = sweep.worst_pm_deg
    points_swept = len(sweep.points)
    if worst_gm is None:
        worst_gm_value = acceptance.GM_UNBOUNDED_SENTINEL_DB
        gm_crossover_found = False
    elif isinstance(worst_gm, (int, float)) and math.isfinite(worst_gm):
        worst_gm_value = float(worst_gm)
        gm_crossover_found = True
    else:
        worst_gm_value = math.nan
        gm_crossover_found = True
    if (
        not isinstance(worst_pm, (int, float))
        or not math.isfinite(worst_pm)
        or not isinstance(points_swept, int)
        or points_swept <= 0
        or not math.isfinite(worst_gm_value)
    ):
        return VerifyGncAcceptance(
            evaluation_status="not_evaluable",
            gnc_id=request.gnc_id,
            gnc_signed_hash=gnc_record.signed_hash,
            control_backend=backend,
            blockers=["signed GNC margin gate contains incomplete/non-finite evidence"],
            overall_pass=False,
        )
    metrics = metrics.model_copy(update={
        "gain_margin_db": worst_gm_value,
        "phase_margin_deg": float(worst_pm),
        "margin_source": "vehicle_trajectory",
        "margin_points_swept": points_swept,
        "margin_worst_gm_mach": sweep.worst_gm_mach,
        "margin_worst_pm_mach": sweep.worst_pm_mach,
        "margin_gm_crossover_found": gm_crossover_found,
    })

    targets = request.acceptance_targets
    thresholds = VerifyAcceptanceThresholds(
        rise_time_max_s=targets.rise_time_max_s,
        settling_time_max_s=targets.settling_time_max_s,
        command_to_motion_lag_max_ms=targets.command_to_motion_lag_max_ms,
    )
    definitions = (
        ("rise_time_s", metrics.rise_time_s, "<=", thresholds.rise_time_max_s),
        (
            "settling_time_s", metrics.settling_time_s,
            "<=", thresholds.settling_time_max_s,
        ),
        (
            "overshoot_pct", metrics.overshoot_pct,
            "<=", thresholds.overshoot_max_pct,
        ),
        (
            "steady_state_error_pct", metrics.steady_state_error_pct,
            "<=", thresholds.steady_state_error_max_pct,
        ),
        (
            "cross_coupling_pct", metrics.cross_coupling_pct,
            "<=", thresholds.cross_coupling_max_pct,
        ),
        (
            "gain_margin_db", metrics.gain_margin_db,
            ">=", thresholds.gain_margin_min_db,
        ),
        (
            "phase_margin_deg", metrics.phase_margin_deg,
            ">=", thresholds.phase_margin_min_deg,
        ),
        (
            "command_to_motion_lag_ms", metrics.command_to_motion_lag_ms,
            "<=", thresholds.command_to_motion_lag_max_ms,
        ),
    )
    checks = [
        VerifyAcceptanceCheck(
            metric=metric,
            measured=float(measured),
            comparator=comparator,
            limit=float(limit),
            passed=(measured <= limit if comparator == "<=" else measured >= limit),
        )
        for metric, measured, comparator, limit in definitions
    ]
    failed = [
        f"{check.metric} {check.measured:g} {check.comparator} "
        f"{check.limit:g} is false"
        for check in checks
        if not check.passed
    ]
    return VerifyGncAcceptance(
        evaluation_status="evaluated",
        gnc_id=request.gnc_id,
        gnc_signed_hash=gnc_record.signed_hash,
        control_backend=backend,
        metrics=metrics,
        thresholds=thresholds,
        checks=checks,
        overall_pass=not failed,
        blockers=failed,
        metric_source=(
            "canonical controller-response harness for six time-domain "
            "metrics; deterministically re-swept signed vehicle for GM/PM"
        ),
        configuration_basis=(
            "Jackson canonical three-loop response model plus signed GNC "
            "vehicle-margin evidence"
            if backend == "three-loop"
            else "durable signed GNC draft converted through runtime "
            "ControlParams on the canonical pitch plant"
        ),
    )


def verify_report_acceptance_blockers(report: VerifyJobReport) -> List[str]:
    evidence = report.gnc_acceptance
    if evidence is None:
        return ["GNC acceptance evidence is missing"]
    blockers = list(evidence.blockers)
    if report.gnc_id is None:
        blockers.append("report.gnc_id is missing")
    elif evidence.gnc_id != report.gnc_id:
        blockers.append("acceptance GNC id does not match report.gnc_id")
    if (
        evidence.gnc_signed_hash is None
        or len(evidence.gnc_signed_hash) != 64
        or any(c not in "0123456789abcdef" for c in evidence.gnc_signed_hash)
    ):
        blockers.append("acceptance GNC signed hash is missing or invalid")
    if evidence.evaluation_status != "evaluated":
        blockers.append(
            f"GNC acceptance status is '{evidence.evaluation_status}', not 'evaluated'"
        )
    if evidence.metrics is None:
        blockers.append("eight-metric GNC acceptance metrics are missing")
    if evidence.thresholds is None:
        blockers.append("eight-metric GNC acceptance thresholds are missing")
    if len(evidence.checks) != 8:
        blockers.append(
            f"GNC acceptance contains {len(evidence.checks)} checks, expected 8"
        )
    if not evidence.overall_pass:
        blockers.append("GNC acceptance overall_pass is false")
    if any(not check.passed for check in evidence.checks):
        blockers.append("one or more GNC acceptance checks failed")

    if evidence.metrics is not None and evidence.thresholds is not None:
        metrics = evidence.metrics
        thresholds = evidence.thresholds
        expected = {
            "rise_time_s": (metrics.rise_time_s, "<=", thresholds.rise_time_max_s),
            "settling_time_s": (
                metrics.settling_time_s, "<=", thresholds.settling_time_max_s
            ),
            "overshoot_pct": (
                metrics.overshoot_pct, "<=", thresholds.overshoot_max_pct
            ),
            "steady_state_error_pct": (
                metrics.steady_state_error_pct,
                "<=", thresholds.steady_state_error_max_pct,
            ),
            "cross_coupling_pct": (
                metrics.cross_coupling_pct,
                "<=", thresholds.cross_coupling_max_pct,
            ),
            "gain_margin_db": (
                metrics.gain_margin_db, ">=", thresholds.gain_margin_min_db
            ),
            "phase_margin_deg": (
                metrics.phase_margin_deg, ">=", thresholds.phase_margin_min_deg
            ),
            "command_to_motion_lag_ms": (
                metrics.command_to_motion_lag_ms,
                "<=", thresholds.command_to_motion_lag_max_ms,
            ),
        }
        seen: set[str] = set()
        for check in evidence.checks:
            if check.metric in seen:
                blockers.append(f"duplicate acceptance check '{check.metric}'")
                continue
            seen.add(check.metric)
            measured, comparator, limit = expected[check.metric]
            actual_pass = measured <= limit if comparator == "<=" else measured >= limit
            if not all(math.isfinite(value) for value in (measured, limit, check.measured, check.limit)):
                blockers.append(f"acceptance check '{check.metric}' contains non-finite data")
            if not math.isclose(check.measured, measured, rel_tol=1e-12, abs_tol=0.0):
                blockers.append(f"acceptance check '{check.metric}' measured value drifted")
            if check.comparator != comparator:
                blockers.append(f"acceptance check '{check.metric}' comparator drifted")
            if not math.isclose(check.limit, limit, rel_tol=1e-12, abs_tol=0.0):
                blockers.append(f"acceptance check '{check.metric}' limit drifted")
            if check.passed != actual_pass:
                blockers.append(f"acceptance check '{check.metric}' verdict drifted")
        missing = sorted(set(expected) - seen)
        blockers.extend(
            f"acceptance check '{metric}' is missing" for metric in missing
        )
        if evidence.overall_pass != (
            len(seen) == 8 and not blockers and all(c.passed for c in evidence.checks)
        ):
            blockers.append("GNC acceptance overall_pass is inconsistent")
    return list(dict.fromkeys(blockers))


def verify_report_suite_blockers(report: VerifyJobReport) -> List[str]:
    """Return certification blockers for the canonical four-suite contract.

    ``overall_status`` is an aggregate convenience, not sufficient
    authority: a partial request containing one passing suite also has a
    locally valid PASS verdict. Signing and lock therefore call this helper
    and require every canonical suite exactly once with status PASS.
    """
    required = {suite.value for suite in SuiteId}
    counts = {suite_id: 0 for suite_id in required}
    blockers: List[str] = []

    for suite_report in report.suites:
        raw_id = suite_report.suite
        suite_id = raw_id.value if isinstance(raw_id, SuiteId) else str(raw_id)
        if suite_id not in counts:
            blockers.append(f"unexpected suite '{suite_id}'")
            continue
        counts[suite_id] += 1
        raw_status = suite_report.status
        suite_status = (
            raw_status.value if isinstance(raw_status, SuiteStatus)
            else str(raw_status)
        )
        if suite_status != SuiteStatus.PASS.value:
            blockers.append(
                f"suite '{suite_id}' status is '{suite_status}', not 'pass'"
            )
        if report.signed_hash_algorithm_version >= 4:
            counted = (
                suite_report.cases_passed
                + suite_report.cases_failed
                + suite_report.cases_skipped
            )
            if counted != suite_report.cases_total:
                blockers.append(
                    f"suite '{suite_id}' executed-case counters do not sum"
                )
            if suite_report.cases_total == 0:
                blockers.append(
                    f"suite '{suite_id}' reports zero executed cases"
                )
            if suite_status == SuiteStatus.PASS.value and (
                suite_report.cases_failed or suite_report.cases_skipped
            ):
                blockers.append(
                    f"suite '{suite_id}' PASS conflicts with case counters"
                )

    for suite_id in sorted(required):
        count = counts[suite_id]
        if count == 0:
            blockers.append(f"required suite '{suite_id}' is missing")
        elif count > 1:
            blockers.append(
                f"required suite '{suite_id}' appears {count} times"
            )
    return blockers


def verify_report_fleet_blockers(report: VerifyJobReport) -> List[str]:
    if report.fleet_acceptance is None:
        return ["Fleet Acceptance evidence is missing"]
    if report.rocket_id is None:
        blockers = [
            "Verify report rocket_id is missing; selected-rocket evidence is unbound"
        ]
        blockers.extend(
            _fleet_evidence_consistency_blockers(report.fleet_acceptance)
        )
        return list(dict.fromkeys(blockers))
    return _fleet_evidence_consistency_blockers(
        report.fleet_acceptance,
        expected_rocket_id=report.rocket_id,
    )


def _build_context(req: VerifyRunRequest) -> VerifyContext:
    """Dereference ids into actual records (or ``None``)."""
    veh: Optional[vehicles.VehicleRecord] = None
    if req.vehicle_id:
        with vehicles._LOCK:
            veh = vehicles._STORE.get(req.vehicle_id)
    msn: Optional[missions.SimulationScenarioRecord] = None
    if req.simulation_scenario_id:
        with missions._LOCK:
            msn = missions._STORE.get(req.simulation_scenario_id)
    return VerifyContext(
        rocket_id=req.rocket_id,
        vehicle_id=req.vehicle_id,
        simulation_scenario_id=req.simulation_scenario_id,
        vehicle_record=veh,
        simulation_scenario_record=msn,
    )


async def _run_job(rec: _JobRecord) -> None:
    """Execute every requested suite sequentially + emit events.

    Suites are CPU/blocking work, so every runner is dispatched to the
    dedicated bounded executor. In particular, a 120-second sanitizer child
    can never block REST polling, WebSocket fan-out, or unrelated API work.
    A suite that raises is captured as ``status='error'`` rather than
    aborting the whole job — the overall verdict still considers it a
    failure, but downstream suites still run.
    """
    started_at = time.time()
    running_snapshot = rec.to_persisted()
    running_snapshot.status = "running"
    running_snapshot.started_at = started_at
    _persist_snapshot(running_snapshot)
    rec.status = "running"
    rec.started_at = started_at
    await _publish(rec, {
        "type": "started",
        "job_id": rec.job_id,
        "suites_total": rec.suites_total,
    })

    ctx = _build_context(rec.request)
    reports: List[SuiteReport] = list(rec.suite_reports)

    try:
        for sid in rec.request.suites:
            sid_enum = sid if isinstance(sid, SuiteId) else SuiteId(sid)
            runner = get_suite_runner(sid_enum)
            try:
                loop = asyncio.get_running_loop()
                report = await loop.run_in_executor(
                    _VERIFY_SUITE_EXECUTOR,
                    runner,
                    ctx,
                )
            except Exception as exc:  # noqa: BLE001 — surface but continue
                report = SuiteReport(
                    suite=sid_enum,
                    status=SuiteStatus.ERROR,
                    duration_s=0.0,
                    issues=[SuiteIssue(
                        severity="error",
                        code="SUITE_CRASH",
                        message=f"{type(exc).__name__}: {exc}",
                    )],
                    summary="Suite runner raised — see issue.",
                )
            next_reports = [*reports, report]
            suite_snapshot = rec.to_persisted()
            suite_snapshot.suite_reports = next_reports
            _persist_snapshot(suite_snapshot)
            reports = next_reports
            rec.suite_reports = next_reports
            await _publish(rec, {
                "type": "suite",
                "report": report.model_dump(mode="json"),
            })

        # ---- Finalize -----------------------------------------------------
        # The whole tail (aggregate + audit + report build + done event) is
        # wrapped in the same try/except so a failure in any one step still
        # flips the job to ``failed`` rather than leaving it hung in
        # ``running`` forever.
        finished = time.time()
        overall = _aggregate_status(reports)
        gnc_acceptance = _compute_verify_gnc_acceptance(rec.request)
        fleet_acceptance = _compute_verify_fleet_acceptance(rec.request)

        audit_action = "approve" if overall == SuiteStatus.PASS else "reject"
        audit_entry = audit.append_internal(
            actor="system",
            stageId="verify",
            pageNumber="5.5",
            action=audit_action,
            summary=f"Verify job {rec.job_id[:8]}… {overall.value}",
            notes=(
                f"suites={','.join(s.value for s in rec.request.suites)} "
                f"vehicle={rec.request.vehicle_id} "
                f"mission={rec.request.simulation_scenario_id} "
                f"rocket={rec.request.rocket_id} "
                f"gnc={rec.request.gnc_id} "
                f"gnc_acceptance={gnc_acceptance.evaluation_status}/"
                f"{'pass' if gnc_acceptance.overall_pass else 'block'}"
                f" fleet_acceptance={fleet_acceptance.evaluation_status}/"
                f"{'pass' if fleet_acceptance.overall_pass else 'block'}"
            ),
        )

        final_report = VerifyJobReport(
            job_id=rec.job_id,
            overall_status=overall,
            started_at=rec.started_at,
            finished_at=finished,
            duration_s=finished - rec.started_at,
            vehicle_id=rec.request.vehicle_id,
            vehicle_signed_hash=(
                ctx.vehicle_record.signed_hash
                if ctx.vehicle_record is not None
                else None
            ),
            simulation_scenario_id=rec.request.simulation_scenario_id,
            rocket_id=rec.request.rocket_id,
            gnc_id=rec.request.gnc_id,
            request_hash=hashlib.sha256(
                canonical_verify_request_bytes(rec.request)
            ).hexdigest(),
            gnc_acceptance=gnc_acceptance,
            fleet_acceptance=fleet_acceptance,
            suites=reports,
            audit_id=audit_entry.id,
        )
        done_snapshot = rec.to_persisted(
            report=final_report,
            use_report_override=True,
        )
        done_snapshot.status = "done"
        done_snapshot.finished_at = finished
        _persist_snapshot(done_snapshot)
        rec.report = final_report
        rec.status = "done"
        rec.finished_at = finished

        await _publish(rec, {
            "type": "done",
            "report": rec.report.model_dump(mode="json"),
        })
    except Exception as exc:  # noqa: BLE001 — orchestrator-level fault
        error = f"{type(exc).__name__}: {exc}"
        logger.error(
            "Verify job orchestration failed for job %s",
            rec.job_id,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        failed_at = time.time()
        failed_snapshot = rec.to_persisted()
        failed_snapshot.status = "failed"
        failed_snapshot.error = error
        failed_snapshot.finished_at = failed_at
        _persist_snapshot(failed_snapshot)
        rec.status = "failed"
        rec.error = error
        rec.finished_at = failed_at
        await _publish(rec, {"type": "failed", "error": rec.error})


def _submit_job(rec: _JobRecord) -> None:
    """Run orchestration on a process-owned executor, not a request loop.

    Starlette/TestClient and some ASGI servers may tear down a per-request
    event loop as soon as the 202 response is sent. A bare ``create_task``
    therefore has no durable execution ownership. The process executor owns
    the job until completion; its private asyncio loop only coordinates suite
    futures and persistence.
    """
    def _entrypoint() -> None:
        try:
            asyncio.run(_run_job(rec))
        except Exception as exc:  # noqa: BLE001 — terminal worker boundary
            rec.status = "failed"
            rec.error = f"{type(exc).__name__}: {exc}"
            rec.finished_at = time.time()
            logger.error(
                "Verify job worker failed terminally for job %s",
                rec.job_id,
                exc_info=(type(exc), exc, exc.__traceback__),
            )

    future = _VERIFY_JOB_EXECUTOR.submit(_entrypoint)
    with _JOB_FUTURES_LOCK:
        _JOB_FUTURES[rec.job_id] = future

    def _forget(done: concurrent.futures.Future[None]) -> None:
        with _JOB_FUTURES_LOCK:
            _JOB_FUTURES.pop(rec.job_id, None)
        # `_run_job` owns fail-loud persistence. Surface an impossible
        # wrapper-level exception instead of losing it in Future state.
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                logger.error(
                    "Verify job worker escaped orchestration for job %s",
                    rec.job_id,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )

    future.add_done_callback(_forget)


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------


async def _post_run_for_actor(
    req: VerifyRunRequest,
    actor: str,
) -> VerifyJobCreatedOut:
    _enforce_run_rate(actor)
    seen: Dict[SuiteId, None] = {}
    for sid in req.suites:
        sid_enum = sid if isinstance(sid, SuiteId) else SuiteId(sid)
        seen[sid_enum] = None
    req.suites = list(seen.keys())
    try:
        rec = await _registry.create(req, owner_actor=actor)
    except VerifyCapacityError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "message": str(exc),
                "reason": exc.reason,
                "limits": {
                    "active_global": _MAX_ACTIVE_JOBS,
                    "active_per_actor": _MAX_ACTIVE_JOBS_PER_ACTOR,
                    "stored_global": _MAX_STORED_JOBS,
                    "stored_per_actor": _MAX_STORED_JOBS_PER_ACTOR,
                    "archived_global": _MAX_ARCHIVED_JOBS,
                },
            },
            headers={"Retry-After": "5"},
        ) from exc
    _submit_job(rec)
    return VerifyJobCreatedOut(
        job_id=rec.job_id,
        status=rec.status,
        suites_total=rec.suites_total,
    )


@router.post(
    "/run",
    response_model=VerifyJobCreatedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_run(
    req: VerifyRunRequest,
    actor: str = Depends(require_role("engineer", "approver", "flight_director")),
) -> VerifyJobCreatedOut:
    """Enqueue one bounded, actor-owned Verify job."""
    return await _post_run_for_actor(req, actor)


@router.get("/jobs", response_model=VerifyJobsListOut)
async def list_jobs(
    include_archived: bool = False,
    actor: str = Depends(current_user),
) -> VerifyJobsListOut:
    jobs = await _registry.list_(
        owner_actor=actor,
        include_archived=include_archived,
    )
    return VerifyJobsListOut(jobs=[r.to_status() for r in jobs])


@router.post("/jobs/archive-completed", response_model=VerifyJobsListOut)
async def archive_completed_jobs(
    actor: str = Depends(require_role("engineer", "approver", "flight_director")),
) -> VerifyJobsListOut:
    """Archive the caller's terminal jobs without deleting evidence."""
    try:
        # Archive and sign both rewrite the complete durable snapshot.  Keep
        # them in the same authority-transition critical section so an
        # interleaving cannot lose either ``archived_at`` or signed evidence.
        async with _VERIFY_SIGN_LOCK:
            await _registry.archive_completed(actor)
    except VerifyCapacityError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "message": str(exc),
                "reason": exc.reason,
                "limits": {"archived_global": _MAX_ARCHIVED_JOBS},
            },
        ) from exc
    jobs = await _registry.list_(owner_actor=actor)
    return VerifyJobsListOut(jobs=[r.to_status() for r in jobs])


@router.get("/jobs/{job_id}", response_model=VerifyJobStatus)
async def get_job(
    job_id: str,
    actor: str = Depends(current_user),
) -> VerifyJobStatus:
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    _assert_job_access(rec, actor)
    return rec.to_status()


@router.get("/jobs/{job_id}/report", response_model=VerifyJobReport)
async def get_report(
    job_id: str,
    actor: str = Depends(current_user),
) -> VerifyJobReport:
    """Fetch the final aggregated report. 409 if the job hasn't finished."""
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    _assert_job_access(rec, actor)
    if rec.report is None:
        raise HTTPException(
            status_code=409,
            detail=f"job '{job_id}' is {rec.status}; report not ready",
        )
    if any(
        value is not None
        for value in (
            rec.report.signed_at,
            rec.report.signed_by,
            rec.report.signed_hash,
            rec.report.signature,
            rec.report.signing_public_key_b64,
            rec.report.sign_audit_id,
        )
    ):
        blockers = verify_report_cryptographic_blockers(rec.report)
        if blockers:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "Persisted Verify signature failed integrity "
                        "validation; refusing to serve it as authority."
                    ),
                    "reason": "verify_signature_invalid",
                    "blockers": blockers,
                    "rule": "Rule #13 + Rule #66 — fail-closed evidence",
                },
            )
    return rec.report


# ---------------------------------------------------------------------------
# J-PIPELINE.RULE75.VERIFY — sign endpoint
# ---------------------------------------------------------------------------


# The result hash and signature cannot cover themselves. ``sign_audit_id``
# is committed immediately after the signature into the separately signed
# append-only audit chain, and is verified as an independent authority link.
# Signer, sign time, public key, and hash-recipe version ARE covered.
_VERIFY_HASH_EXCLUDE = {
    "signed_hash",
    "signature",
    "sign_audit_id",
}


def canonical_verify_report_bytes(report: VerifyJobReport) -> bytes:
    """Return the byte payload the verify signature covers.

    Version 2 covers signer identity, sign time, embedded Ed25519 public
    key, result identity, suites and the run-completion audit anchor. Only
    the self-referential hash/signature and the post-sign approval id are
    excluded.

    Stability contract: changing this function's output invalidates
    every existing verify signature. Rule #78 hash-stability versioning
    applies — bump the algorithm version + dispatch if the schema
    evolves.
    """
    if (
        report.signed_hash_algorithm_version == 4
        or report._legacy_mission_id_present
    ):
        # Version 4 was unfortunately reused while Fleet's nested Pydantic
        # schemas evolved.  Durable JSON written at signing contains every
        # field that existed then; after reload Pydantic marks those fields as
        # explicitly set, while defaults introduced later remain unset.
        # ``exclude_unset`` therefore reconstructs the exact historical schema
        # footprint instead of allowing a new default to invalidate an old
        # Ed25519 signature.  Historical v5 rows carrying ``mission_id`` also
        # need their signed field footprint reconstructed after the domain
        # rename. New v5 reports use the full current-schema dump.
        payload = report.model_dump(mode="json", exclude_unset=True)
    else:
        payload = report.model_dump(mode="json")
    if report._legacy_mission_id_present:
        payload.pop("simulation_scenario_id", None)
        payload["mission_id"] = report._legacy_mission_id
    for k in _VERIFY_HASH_EXCLUDE:
        payload.pop(k, None)
    if report.signed_hash_algorithm_version in {2, 3}:
        # Version 4 introduced Fleet evidence and executed-case counters.
        # Remove both when authenticating older reports so loading the new
        # Pydantic defaults cannot mutate their historical canonical bytes.
        payload.pop("fleet_acceptance", None)
        for suite in payload.get("suites", []):
            for key in (
                "cases_total", "cases_passed", "cases_failed", "cases_skipped"
            ):
                suite.pop(key, None)
    if report.signed_hash_algorithm_version == 2:
        # Hash-stability compatibility for reports sealed before the
        # request/GNC/acceptance evidence fields were introduced. These old
        # reports can still be authenticated, but the authority validator
        # below rejects them for new lock operations because acceptance is
        # absent. Never silently reinterpret v2 bytes as v3.
        for key in ("gnc_id", "request_hash", "gnc_acceptance"):
            payload.pop(key, None)
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _verify_ed25519_with_embedded_key(
    public_key_b64: str,
    signature_b64: str,
    payload: bytes,
) -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey,
        )

        public_key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key_b64, validate=True)
        )
        signature = base64.b64decode(signature_b64, validate=True)
        public_key.verify(signature, payload)
        return True
    except Exception:  # noqa: BLE001  # allow-silent-except: bool verifier contract; caller converts False to an authority blocker (J-VERIFY-SIGNED-DURABILITY-AUTHORITY)
        return False


def verify_report_cryptographic_blockers(
    report: VerifyJobReport,
    *,
    require_audit: bool = True,
) -> List[str]:
    """Return every reason a report cannot be trusted as signed authority."""
    blockers: List[str] = []
    required = {
        "signed_at": report.signed_at,
        "signed_by": report.signed_by,
        "signed_hash": report.signed_hash,
        "signature": report.signature,
        "signing_public_key_b64": report.signing_public_key_b64,
    }
    blockers.extend(
        f"{name} is missing"
        for name, value in required.items()
        if value is None
    )
    if (
        report.signed_hash_algorithm_version
        not in SUPPORTED_VERIFY_REPORT_HASH_VERSIONS
    ):
        blockers.append(
            "unsupported signed_hash_algorithm_version="
            f"{report.signed_hash_algorithm_version}"
        )
    trusted_public_key = audit.public_key_b64()
    if trusted_public_key is None:
        blockers.append(
            "configured Ed25519 verification trust root is unavailable"
        )
    elif (
        report.signing_public_key_b64 is not None
        and not hmac.compare_digest(
            trusted_public_key,
            report.signing_public_key_b64,
        )
    ):
        blockers.append("embedded signing key does not match configured trust root")
    if blockers:
        return blockers

    canonical = canonical_verify_report_bytes(report)
    recomputed = hashlib.sha256(canonical).hexdigest()
    assert report.signed_hash is not None
    if not hmac.compare_digest(recomputed, report.signed_hash):
        blockers.append("signed_hash does not match canonical report bytes")
    assert report.signing_public_key_b64 is not None
    assert report.signature is not None
    if not _verify_ed25519_with_embedded_key(
        report.signing_public_key_b64,
        report.signature,
        canonical,
    ):
        blockers.append("Ed25519 report signature is invalid")

    if require_audit:
        if report.sign_audit_id is None:
            blockers.append("sign_audit_id is missing")
        else:
            approval = audit.find_verified_approval(
                "verify",
                report.signed_hash,
                actor=report.signed_by,
            )
            matching_ids = {
                entry.id
                for entry in audit.iter_entries_by_stage("verify")
                if entry.action == "approve"
                and entry.artifactHash == report.signed_hash
                and entry.actor == report.signed_by
                and entry.signature is not None
                and _verify_ed25519_with_embedded_key(
                    report.signing_public_key_b64,
                    entry.signature,
                    entry.entryHash.encode("ascii"),
                )
            }
            if approval is None or report.sign_audit_id not in matching_ids:
                blockers.append(
                    "no cryptographically verified audit approval authorizes "
                    "this signed report"
                )
    return blockers


@dataclass(frozen=True)
class VerifyReportAuthorityValidation:
    """Categorised authority verdict shared by evidence consumers.

    Keeping the categories separate lets each HTTP surface preserve its
    actionable error code while both surfaces enforce one set of rules.
    """

    job_blockers: Tuple[str, ...] = ()
    suite_blockers: Tuple[str, ...] = ()
    acceptance_blockers: Tuple[str, ...] = ()
    fleet_blockers: Tuple[str, ...] = ()
    cryptographic_blockers: Tuple[str, ...] = ()
    identity_blockers: Tuple[str, ...] = ()
    pin_blockers: Tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.blockers

    @property
    def blockers(self) -> Tuple[str, ...]:
        return (
            self.job_blockers
            + self.suite_blockers
            + self.acceptance_blockers
            + self.fleet_blockers
            + self.cryptographic_blockers
            + self.identity_blockers
            + self.pin_blockers
        )


def validate_verify_report_authority(
    report: VerifyJobReport,
    *,
    expected_job_id: Optional[str] = None,
    expected_signed_hash: Optional[str] = None,
    expected_simulation_scenario_id: Optional[str] = None,
    expected_vehicle_id: Optional[str] = None,
    expected_vehicle_signed_hash: Optional[str] = None,
) -> VerifyReportAuthorityValidation:
    """Validate every property that makes a Verify report authoritative.

    A hash pin is only a reference. Authority additionally requires the
    referenced durable report, the canonical four-suite PASS evidence, a
    valid Ed25519 signature + signed audit approval, and exact binding to
    the job/scenario/vehicle identities requested by the dependent artifact.
    """
    job_blockers: List[str] = []
    if expected_job_id is not None and report.job_id != expected_job_id:
        job_blockers.append(
            f"report.job_id={report.job_id!r} does not match "
            f"verify_job_id={expected_job_id!r}"
        )

    suite_blockers: List[str] = []
    if str(report.overall_status) != SuiteStatus.PASS.value:
        suite_blockers.append(
            f"overall_status={report.overall_status!r} is not 'pass'"
        )
    suite_blockers.extend(verify_report_suite_blockers(report))
    acceptance_blockers = verify_report_acceptance_blockers(report)
    fleet_blockers = verify_report_fleet_blockers(report)

    identity_blockers: List[str] = []
    if expected_simulation_scenario_id is not None:
        if report.simulation_scenario_id is None:
            identity_blockers.append(
                "report.simulation_scenario_id is missing; exact scenario binding is required"
            )
        elif report.simulation_scenario_id != expected_simulation_scenario_id:
            identity_blockers.append(
                f"report.simulation_scenario_id={report.simulation_scenario_id!r} does not match "
                f"simulation_scenario_id={expected_simulation_scenario_id!r}"
            )
    if expected_vehicle_id is not None:
        if report.vehicle_id is None:
            identity_blockers.append(
                "report.vehicle_id is missing; exact vehicle binding is required"
            )
        elif report.vehicle_id != expected_vehicle_id:
            identity_blockers.append(
                f"report.vehicle_id={report.vehicle_id!r} does not match "
                f"vehicle_id={expected_vehicle_id!r}"
            )
    if expected_vehicle_signed_hash is not None:
        if report.vehicle_signed_hash is None:
            identity_blockers.append(
                "report.vehicle_signed_hash is missing; exact signed-vehicle "
                "provenance is required"
            )
        elif not hmac.compare_digest(
            report.vehicle_signed_hash,
            expected_vehicle_signed_hash,
        ):
            identity_blockers.append(
                "report.vehicle_signed_hash does not match the requested "
                "signed-vehicle provenance"
            )

    pin_blockers: List[str] = []
    if expected_signed_hash is not None:
        if report.signed_hash is None:
            pin_blockers.append("report.signed_hash is missing")
        elif not hmac.compare_digest(
            report.signed_hash,
            expected_signed_hash,
        ):
            pin_blockers.append(
                "lock verify_pin does not match the durable report signed_hash"
            )

    return VerifyReportAuthorityValidation(
        job_blockers=tuple(job_blockers),
        suite_blockers=tuple(suite_blockers),
        acceptance_blockers=tuple(acceptance_blockers),
        fleet_blockers=tuple(fleet_blockers),
        cryptographic_blockers=tuple(
            verify_report_cryptographic_blockers(report)
        ),
        identity_blockers=tuple(identity_blockers),
        pin_blockers=tuple(pin_blockers),
    )


class VerifySignRequest(BaseModel):
    """Body of POST /api/verify/jobs/{job_id}/sign.

    The two-phase contract requires the preparation identity and expected
    digest the operator reviewed. The server never signs an unreviewed,
    regenerated payload.
    """

    preparation_id: str = Field(..., min_length=1, **audience("operator"))
    expected_payload_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )

    summary: str = Field(
        "",
        max_length=240,
        description="Optional operator note recorded in the audit row.",
        **audience("operator"),
    )


_VERIFY_SIGN_LOCK = asyncio.Lock()


def _verify_signability_blockers(report: VerifyJobReport) -> Dict[str, List[str]]:
    suite_blockers: List[str] = []
    if str(report.overall_status) != SuiteStatus.PASS.value:
        suite_blockers.append(
            f"overall_status={report.overall_status!r} is not 'pass'"
        )
    suite_blockers.extend(verify_report_suite_blockers(report))
    return {
        "suites": suite_blockers,
        "acceptance": verify_report_acceptance_blockers(report),
        "fleet": verify_report_fleet_blockers(report),
    }


def _raise_if_report_not_signable(report: VerifyJobReport) -> None:
    blockers = _verify_signability_blockers(report)
    if blockers["suites"] or blockers["acceptance"] or blockers["fleet"]:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Cannot prepare/sign: Verify certification evidence is "
                    "not complete and passing."
                ),
                "reason": "verify_evidence_incomplete",
                "suite_blockers": blockers["suites"],
                "acceptance_blockers": blockers["acceptance"],
                "fleet_blockers": blockers["fleet"],
                "rule": "Rule #17 + Rule #50 — content-aware sign gate",
                "remediation": (
                    "Run all four suites with sanitizer configured, bind a "
                    "signed GNC record, provide the three design time targets, "
                    "require all eight metric checks to pass, and attach a "
                    "durable Fleet Acceptance job with one unified PASS verdict."
                ),
            },
        )


def _signing_preparation_blockers(
    preparation: _VerifySigningPreparation,
) -> List[str]:
    payload = preparation.payload
    canonical = canonical_verify_report_bytes(preparation.candidate)
    blockers: List[str] = []
    if preparation.candidate.job_id != payload.job_id:
        blockers.append("candidate job_id does not match payload job_id")
    if preparation.candidate.signed_by != payload.prepared_by:
        blockers.append("candidate signer does not match prepared actor")
    if preparation.candidate.signed_at != payload.prepared_at:
        blockers.append("candidate sign time does not match prepared time")
    if canonical.decode("utf-8") != payload.canonical_json:
        blockers.append("stored canonical_json does not match candidate bytes")
    if len(canonical) != payload.byte_length:
        blockers.append("stored byte_length does not match candidate bytes")
    digest = hashlib.sha256(canonical).hexdigest()
    if not hmac.compare_digest(digest, payload.payload_sha256):
        blockers.append("stored payload_sha256 does not match candidate bytes")
    return blockers


@router.post(
    "/jobs/{job_id}/signing-payload",
    response_model=VerifySigningPayload,
)
async def prepare_verify_signing_payload(
    job_id: str,
    actor: str = Depends(current_user),
) -> VerifySigningPayload:
    """Freeze and persist the exact UTF-8 JSON bytes the actor will sign."""
    async with _VERIFY_SIGN_LOCK:
        rec = await _registry.get(job_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
        _assert_job_access(rec, actor)
        if rec.report is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        f"job '{job_id}' is {rec.status}; report not ready "
                        "— wait for completion before preparing signature"
                    ),
                    "reason": "verify_report_not_ready",
                },
            )
        report = rec.report
        if report.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Cannot prepare: report is already signed.",
                    "reason": "verify_already_signed",
                },
            )
        _raise_if_report_not_signable(report)

        public_key = audit.public_key_b64()
        if not audit.signing_available() or public_key is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "Cannot prepare Verify signature: no Ed25519 signing "
                        "key is configured."
                    ),
                    "reason": "signing_key_unavailable",
                    "rule": "Rule #13 + Rule #66 — fail-closed authority",
                },
            )

        existing = rec.signing_preparation
        if existing is not None:
            integrity_blockers = _signing_preparation_blockers(existing)
            if integrity_blockers:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "message": (
                            "Persisted signing payload failed integrity "
                            "validation; refusing to display it for review."
                        ),
                        "reason": "signing_preparation_corrupt",
                        "blockers": integrity_blockers,
                    },
                )
            if existing.payload.prepared_by != actor:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": (
                            "A signing payload is already prepared by another "
                            "actor; that actor must complete it or the job must "
                            "be re-run."
                        ),
                        "reason": "signing_preparation_actor_mismatch",
                    },
                )
            return existing.payload

        candidate = report.model_copy(deep=True)
        candidate.signed_at = time.time()
        candidate.signed_by = actor
        candidate.signed_hash_algorithm_version = (
            CURRENT_VERIFY_REPORT_HASH_VERSION
        )
        candidate.signing_public_key_b64 = public_key
        canonical = canonical_verify_report_bytes(candidate)
        digest = hashlib.sha256(canonical).hexdigest()
        payload = VerifySigningPayload(
            preparation_id=str(uuid.uuid4()),
            job_id=job_id,
            canonical_json=canonical.decode("utf-8"),
            payload_sha256=digest,
            byte_length=len(canonical),
            prepared_at=candidate.signed_at,
            prepared_by=actor,
            signed_hash_algorithm_version=CURRENT_VERIFY_REPORT_HASH_VERSION,
        )
        preparation = _VerifySigningPreparation(
            payload=payload,
            candidate=candidate,
        )
        snapshot = rec.to_persisted()
        snapshot.signing_preparation = preparation
        _persist_snapshot(snapshot)
        rec.signing_preparation = preparation
        return payload


@router.post(
    "/jobs/{job_id}/sign",
    response_model=VerifyJobReport,
)
async def sign_verify_report(
    job_id: str,
    body: VerifySignRequest,
    actor: str = Depends(current_user),
) -> VerifyJobReport:
    # Serialise the read-check-write authority transition. Without this,
    # two simultaneous requests could both observe signed_at=None and emit
    # competing valid approvals for one job (Rule #71).
    async with _VERIFY_SIGN_LOCK:
        return await _sign_verify_report_serialized(job_id, body, actor)


async def _sign_verify_report_serialized(
    job_id: str,
    body: VerifySignRequest,
    actor: str,
) -> VerifyJobReport:
    """Stamp a passing verify report as immutable design evidence.

    Behaviour:

      * 401 — bearer token missing/invalid (auth dependency).
      * 404 — unknown ``job_id``.
      * 409 — job hasn't finished yet (report not ready).
      * 409 — overall_status != 'pass'.
      * 409 — already signed (re-signing would change the hash and
              break downstream pins).
      * 200 — report with the signing fields populated.

    Flight-package compilation must bind this exact signed hash; later
    upload authority comes only from an approved FlightRelease.
    """
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"unknown job_id '{job_id}'"
        )
    _assert_job_access(rec, actor)
    if rec.report is None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    f"job '{job_id}' is {rec.status}; report not ready "
                    "— wait for the job to finish before signing."
                ),
                "rule": "Rule #75 — Cross-Stage Pin Discipline",
            },
        )
    report = rec.report
    _raise_if_report_not_signable(report)
    if report.signed_at is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot sign: report is already signed.",
                "signed_at": report.signed_at,
                "signed_by": report.signed_by,
                "signed_hash": report.signed_hash,
                "rule": "Rule #75 — Cross-Stage Pin Discipline",
            },
        )

    # A certification action without a key is not a signature. Fail before
    # mutating either the report cache or its durable snapshot.
    public_key = audit.public_key_b64()
    if not audit.signing_available() or public_key is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": (
                    "Cannot sign Verify report: no Ed25519 signing key is "
                    "configured. Set JIHAD_AUDIT_SIGNING_KEY and restart."
                ),
                "reason": "signing_key_unavailable",
                "rule": "Rule #13 + Rule #66 — fail-closed authority",
            },
        )

    preparation = rec.signing_preparation
    if preparation is None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Cannot sign: no reviewed signing payload exists. Prepare "
                    "and review the exact canonical bytes first."
                ),
                "reason": "signing_payload_required",
            },
        )
    payload = preparation.payload
    if payload.preparation_id != body.preparation_id:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot sign: preparation id does not match.",
                "reason": "signing_preparation_mismatch",
            },
        )
    if payload.prepared_by != actor:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot sign: payload was prepared by another actor.",
                "reason": "signing_preparation_actor_mismatch",
            },
        )
    if not hmac.compare_digest(
        payload.payload_sha256,
        body.expected_payload_sha256,
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot sign: reviewed payload hash does not match.",
                "reason": "signing_payload_hash_mismatch",
            },
        )

    # Rebuild the prepared candidate from the current authoritative report.
    # Any report mutation after preparation changes these bytes and refuses
    # the commit instead of signing a regenerated artifact.
    candidate = report.model_copy(deep=True)
    candidate.signed_at = preparation.candidate.signed_at
    candidate.signed_by = preparation.candidate.signed_by
    candidate.signed_hash_algorithm_version = (
        preparation.candidate.signed_hash_algorithm_version
    )
    candidate.signing_public_key_b64 = (
        preparation.candidate.signing_public_key_b64
    )
    canonical = canonical_verify_report_bytes(candidate)
    canonical_digest = hashlib.sha256(canonical).hexdigest()
    if (
        canonical.decode("utf-8") != payload.canonical_json
        or len(canonical) != payload.byte_length
        or not hmac.compare_digest(canonical_digest, payload.payload_sha256)
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Cannot sign: report bytes drifted after preparation; "
                    "prepare and review a new payload."
                ),
                "reason": "signing_payload_stale",
            },
        )
    candidate.signed_hash = canonical_digest
    candidate.signature = audit.sign_bytes(canonical)
    if candidate.signature is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Ed25519 signing failed; report remains unsigned.",
                "reason": "signature_generation_failed",
                "rule": "Rule #13 — Fail-Loud Discipline",
            },
        )
    self_check = verify_report_cryptographic_blockers(
        candidate,
        require_audit=False,
    )
    if self_check:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Generated Verify signature failed self-check.",
                "reason": "signature_self_check_failed",
                "blockers": self_check,
                "rule": "Rule #13 — Fail-Loud Discipline",
            },
        )

    # The audit ledger is authority evidence, not best-effort logging. Any
    # append failure propagates and the report remains unsigned.
    sign_audit = audit.append_internal(
        actor=actor,
        stageId="verify",
        pageNumber="5.5",
        action="approve",
        summary=body.summary,
        artifactHash=candidate.signed_hash,
        notes=(
            f"verify_job_id={job_id} "
            f"overall_status={candidate.overall_status} "
            f"signed_hash={candidate.signed_hash[:16]}..."
        ),
    )
    if sign_audit.signature is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Verify approval audit row is not Ed25519 signed.",
                "reason": "unsigned_audit_approval",
                "rule": "Rule #66 — Durable Evidence Discipline",
            },
        )
    candidate.sign_audit_id = sign_audit.id
    authority_blockers = verify_report_cryptographic_blockers(candidate)
    if authority_blockers:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Verify approval failed authority-chain validation.",
                "reason": "verify_authority_validation_failed",
                "blockers": authority_blockers,
                "rule": "Rule #75 — Cross-Stage Pin Discipline",
            },
        )

    # SQLite first; only after COMMIT is the process cache allowed to expose
    # the report as signed (Rule #66 write-through).
    signed_snapshot = rec.to_persisted(
        report=candidate,
        use_report_override=True,
    )
    signed_snapshot.signing_preparation = None
    _persist_snapshot(signed_snapshot)
    rec.report = candidate
    rec.signing_preparation = None
    return candidate


# ---------------------------------------------------------------------------
# WebSocket — live progress
# ---------------------------------------------------------------------------


@router.post(
    "/jobs/{job_id}/stream-ticket",
    response_model=VerifyStreamTicketOut,
)
async def create_stream_ticket(
    job_id: str,
    actor: str = Depends(current_user),
) -> VerifyStreamTicketOut:
    """Mint a one-use, 30-second ticket bound to actor + job.

    Browsers cannot attach an Authorization header to ``WebSocket``. A bearer
    token in the URL would leak into proxy/history logs, so the authenticated
    REST channel exchanges it for this opaque, short-lived credential.
    """
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    _assert_job_access(rec, actor)
    return _issue_ws_ticket(job_id, actor)


@router.websocket("/jobs/{job_id}/stream")
async def ws_stream(ws: WebSocket, job_id: str) -> None:
    """Stream suite + done events. Replays buffered events on connect."""
    actor = _consume_ws_ticket(ws.query_params.get("ticket"), job_id)
    if actor is None:
        await ws.close(code=4401, reason="valid one-use stream ticket required")
        return
    rec = await _registry.get(job_id)
    if rec is None:
        await ws.close(code=4404, reason=f"unknown job_id '{job_id}'")
        return
    try:
        _assert_job_access(rec, actor)
    except HTTPException:
        await ws.close(code=4404, reason=f"unknown job_id '{job_id}'")
        return

    await ws.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=32)

    subscriber = (asyncio.get_running_loop(), queue)
    subscriber_capacity_reached = False
    with rec.lock:
        backlog = list(rec.events)
        already_finished = rec.status in {"done", "failed"}
        if not already_finished:
            if len(rec.subscribers) >= _MAX_WS_SUBSCRIBERS_PER_JOB:
                subscriber_capacity_reached = True
            else:
                rec.subscribers.append(subscriber)
    if subscriber_capacity_reached:
        await ws.close(code=4429, reason="subscriber capacity reached")
        return

    try:
        for event in backlog:
            await ws.send_json(event)
        if already_finished:
            await ws.close()
            return
        while True:
            event = await queue.get()
            await ws.send_json(event)
            if event.get("type") in {"done", "failed"}:
                await ws.close()
                return
    except WebSocketDisconnect:
        return
    finally:
        with rec.lock:
            try:
                rec.subscribers.remove(subscriber)
            except ValueError:
                pass
