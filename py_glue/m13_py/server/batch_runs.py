"""Phase 11.5 J-11.5.2 — Batch fleet-acceptance runs.

Wraps ``tools/multi_target_harness.py`` as a FastAPI service so Stage 5
can launch fleet-wide, target-centred radial-miss runs from the UI without
shelling out. Application startup binds every trial to the canonical
``POST /api/runs`` service; synthetic evidence is never authoritative.

Endpoints
---------

``POST /api/runs/batch``                — enqueue a job. Returns ``{job_id,
                                          status: "queued"}``.
``GET  /api/runs/batch/{job_id}``       — poll job state. Returns the full
                                          ``HarnessReport`` once the job
                                          finishes (``status == "done"``).
``GET  /api/runs/batch``                — list every job (recent first).
``WS   /api/runs/batch/{job_id}/ws``   — live progress: per-cell
                                          ``{type: "cell", cell: …}``
                                          events ending with one
                                          ``{type: "done", report: …}``
                                          (or ``{type: "failed", error}``).

Lifecycle
---------

``queued`` → ``running`` → (``done`` | ``failed`` | ``cancelled``)

Job state and completed evidence are persisted transactionally in a
SQLite/WAL store.  The in-process registry is only a live cache; it is
rebuilt from the durable store after a server restart.  The harness itself
runs in a worker thread (``asyncio.to_thread``) so the FastAPI event loop
stays responsive while many cells iterate.

WebSocket subscribers receive *every* cell event, including those that
already completed before they connected — the registry buffers events
per-job so a late connection still gets a full replay. Once ``done``
fires, the connection is closed cleanly.

@req SR-VER-011
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field, field_validator

# The harness lives in ``tools/`` next to ``generate_fleet_v2_golden.py``. We
# bolt the repo root onto ``sys.path`` here so server bootstrap doesn't
# depend on the caller's CWD or PYTHONPATH layout.
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import multi_target_harness as mth  # noqa: E402

from .. import fleet_envelope_provenance
from ._warnings import monte_carlo_sampling_advisory

router = APIRouter(prefix="/api/runs/batch", tags=["batch-runs"])

# Range points are dimensionless so every ground site or air-release condition
# is evaluated inside its own measured envelope. The upper point stays inside
# both measured reach and catalog target scope.
DEFAULT_FLEET_RANGE_FRACTIONS = (0.25, 0.50, 0.75, 0.90)
DEFAULT_FLEET_SINGLE_RANGE_FRACTION = 0.90
_FLEET_ALTITUDE_ENVELOPE_PATH = (
    _REPO_ROOT / "data" / "derived" / "fleet_launch_envelopes_v2.json"
)


def set_trial_dispatcher(dispatcher: Optional[mth.TrialDispatcher]) -> None:
    """Bind Fleet trials to the application's canonical run service."""
    mth.set_trial_dispatcher(dispatcher)


# ---------------------------------------------------------------------------
# Pydantic request / response schemas
# ---------------------------------------------------------------------------


class TargetSpecIn(BaseModel):
    range_m: float = 2600.0
    cross_m: float = 0.0
    altitude_m: float = 0.0


class HarnessGateIn(BaseModel):
    cep_max_m: float = Field(default=100.0, gt=0.0)
    success_rate_min: float = Field(default=0.95, ge=0.0, le=1.0)
    fleet_median_cep_max_m: float = Field(default=5.0, gt=0.0)
    fleet_worst_cep_max_m: float = Field(default=15.0, gt=0.0)


class BatchRunRequest(BaseModel):
    """Top-level body for ``POST /api/runs/batch``."""
    rocket_ids: List[str] = Field(..., min_length=1, max_length=64)
    modes: List[str] = Field(default_factory=lambda: ["BALLISTIC"],
                              min_length=1, max_length=16)
    # J-R7.48.1 — Zarchan Ch.4: "50 runs sufficient in the tradeoff between
    # running time and numerical accuracy" (n<20 ⇒ large σ errors). R7.48
    # raised the harness + dispersion defaults to 50 but missed THIS API-layer
    # default — `_request_to_harness_cfg` passes `req.seeds` explicitly, so a
    # 25 here would override the harness's 50 for every un-specified
    # POST /api/runs/batch. The explicit-override envelope (ge=1..le=2000) is
    # preserved so callers can still request a coarse smoke or a fine sweep.
    seeds: int = Field(default=50, ge=1, le=2000)
    base_seed: int = Field(default=42, ge=0)
    duration_s: float = Field(default=30.0, gt=0.0, le=900.0)
    # J-R7.36.8 — Rule #32 sim-integration-dt envelope.
    dt: float = Field(default=0.01, ge=1e-6, le=0.1)
    # Trials are independent and the canonical run endpoint is thread-safe.
    # Four workers is deliberately conservative: it cuts a 50-seed cell by
    # roughly the available desktop-core factor without saturating the host.
    workers: int = Field(default=4, ge=1, le=16)
    launch_pitch_deg: float = Field(default=45.0, ge=1.0, le=90.0)
    target: TargetSpecIn = Field(default_factory=TargetSpecIn)
    range_matrix_enabled: bool = Field(
        default=False,
        description=(
            "Operator-selected expansion from one in-envelope catalog "
            "reference range to the fixed 25/50/75/90 percent matrix."
        ),
    )
    altitude_matrix_enabled: bool = Field(
        default=False,
        description=(
            "Operator-selected expansion from the catalog launch condition "
            "to every ordered measured launch-altitude slice."
        ),
    )
    range_fractions: Optional[List[float]] = Field(
        default=None,
        min_length=1,
        max_length=12,
        description=(
            "Server-pinned CATALOG_REFERENCE target points. The optional "
            "range matrix uses 25/50/75/90 percent; otherwise one 90 percent "
            "in-envelope catalog reference point is used."
        ),
    )
    launch_altitudes_m: Optional[List[float]] = Field(
        default=None,
        min_length=1,
        max_length=12,
        description=(
            "One-rocket flattened ordered altitude axis: ground-site MSL or "
            "carrier-release AGL according to the measured profile."
        ),
    )
    launch_altitudes_by_rocket: Optional[Dict[str, List[float]]] = Field(
        default=None,
        description=(
            "Server-pinned altitude axis for every requested rocket. Values "
            "are ground-site MSL or carrier-release AGL according to profile."
        ),
    )
    altitude_envelope_sha256: Optional[str] = Field(
        default=None,
        description="SHA-256 of the altitude-specific range-envelope artifact.",
    )
    gate: HarnessGateIn = Field(default_factory=HarnessGateIn)

    @field_validator("rocket_ids", "modes")
    @classmethod
    def _no_empty_strings(cls, v: List[str]) -> List[str]:
        if any((not isinstance(s, str) or not s.strip()) for s in v):
            raise ValueError("entries must be non-empty strings")
        return v

    @field_validator("range_fractions")
    @classmethod
    def _valid_range_fractions(
        cls, value: Optional[List[float]],
    ) -> Optional[List[float]]:
        if value is None:
            return None
        if any(
            not isinstance(item, (int, float))
            or not math.isfinite(float(item))
            or not 0.0 < float(item) < 1.0
            for item in value
        ):
            raise ValueError("range_fractions entries must be finite and in (0, 1)")
        normalised = [float(item) for item in value]
        if normalised != sorted(set(normalised)):
            raise ValueError("range_fractions must be unique and strictly ascending")
        return normalised

    @field_validator("launch_altitudes_m")
    @classmethod
    def _valid_launch_altitudes(
        cls, value: Optional[List[float]],
    ) -> Optional[List[float]]:
        if value is None:
            return None
        if any(
            not isinstance(item, (int, float))
            or not math.isfinite(float(item))
            or not -500.0 <= float(item) <= 50000.0
            for item in value
        ):
            raise ValueError(
                "launch_altitudes_m entries must be finite metres in [-500, 50000]"
            )
        normalised = [float(item) for item in value]
        if normalised != sorted(set(normalised)):
            raise ValueError(
                "launch_altitudes_m must be unique and strictly ascending"
            )
        return normalised

    @field_validator("altitude_envelope_sha256")
    @classmethod
    def _valid_altitude_envelope_hash(
        cls, value: Optional[str],
    ) -> Optional[str]:
        if value is not None and re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("altitude_envelope_sha256 must be lowercase SHA-256")
        return value

    @field_validator("launch_altitudes_by_rocket")
    @classmethod
    def _valid_launch_altitudes_by_rocket(
        cls, value: Optional[Dict[str, List[float]]],
    ) -> Optional[Dict[str, List[float]]]:
        if value is None:
            return None
        normalised: Dict[str, List[float]] = {}
        for rocket_id, altitudes in value.items():
            if not rocket_id or len(altitudes) < 1:
                raise ValueError(
                    "launch_altitudes_by_rocket requires >=1 altitude per rocket"
                )
            axis = [float(item) for item in altitudes]
            if (
                any(not math.isfinite(item) or item < -500.0 or item > 50000.0
                    for item in axis)
                or axis != sorted(set(axis))
            ):
                raise ValueError(
                    "each rocket altitude axis must be finite, unique and ascending"
                )
            normalised[str(rocket_id)] = axis
        return normalised


class BatchCellResultOut(BaseModel):
    rocket_id: str
    mode: str
    n_runs: int = Field(..., ge=0)
    n_success: int = Field(..., ge=0)
    success_rate: float = Field(..., ge=0.0, le=1.0)
    cep_50_m: Optional[float] = None
    cep_90_m: Optional[float] = None
    cep_99_m: Optional[float] = None
    miss_max_m: Optional[float] = None
    miss_mean_m: Optional[float] = None
    range_bias_m: Optional[float] = None
    cross_bias_m: Optional[float] = None
    wall_time_s: float = Field(..., ge=0.0)
    passed: bool
    failure_reasons: List[str] = Field(default_factory=list)
    execution_source: str = "unknown"
    request_fingerprint_sha256: str = ""
    radial_miss_p50_m: Optional[float] = None
    radial_miss_p90_m: Optional[float] = None
    radial_miss_p99_m: Optional[float] = None
    target_range_m: Optional[float] = Field(default=None, gt=0.0)
    target_cross_m: Optional[float] = None
    target_altitude_m: Optional[float] = None
    range_fraction: Optional[float] = Field(default=None, gt=0.0, le=1.0)
    envelope_max_range_m: Optional[float] = Field(default=None, gt=0.0)
    launch_altitude_m: Optional[float] = Field(
        default=None, ge=-500.0, le=50000.0
    )
    launch_altitude_kind: str = ""
    launch_ground_reference_altitude_msl_m: Optional[float] = Field(
        default=None, ge=-500.0, le=10000.0
    )
    altitude_envelope_sha256: str = ""
    launch_latitude_deg: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    launch_longitude_deg: Optional[float] = Field(
        default=None, ge=-180.0, le=180.0
    )
    atmosphere_profile_id: str = ""
    launch_site_id: str = ""


class BatchHarnessReportOut(BaseModel):
    seeds: int = Field(..., ge=1)
    base_seed: int = Field(..., ge=0)
    # None in CATALOG_REFERENCE mode because each rocket owns a distinct
    # catalog-authored target; a shared target here would be false provenance.
    target: Optional[TargetSpecIn] = None
    gate: HarnessGateIn
    n_rockets: int = Field(..., ge=1)
    n_modes: int = Field(..., ge=1)
    range_matrix_enabled: bool = False
    altitude_matrix_enabled: bool = False
    n_range_scenarios: int = Field(default=1, ge=1)
    n_launch_altitude_scenarios: int = Field(default=1, ge=1)
    launch_altitudes_m: List[float] = Field(default_factory=list)
    launch_altitudes_by_rocket: Dict[str, List[float]] = Field(
        default_factory=dict
    )
    altitude_envelope_sha256: str = ""
    n_pass: int = Field(..., ge=0)
    n_fail: int = Field(..., ge=0)
    fleet_median_cep_90_m: Optional[float] = Field(default=None, ge=0.0)
    fleet_worst_cep_90_m: Optional[float] = Field(default=None, ge=0.0)
    overall_pass: bool
    failure_reasons: List[str] = Field(default_factory=list)
    wall_time_s: float = Field(..., ge=0.0)
    cells: List[BatchCellResultOut]
    evidence_version: int = Field(default=1, ge=1)
    execution_source: str = "unknown"
    fleet_median_radial_p90_m: Optional[float] = None
    fleet_worst_radial_p90_m: Optional[float] = None


class BatchJobStatusOut(BaseModel):
    job_id: str
    status: str             # "queued" | "running" | "done" | "failed" | "cancelled"
    n_cells_total: int
    n_cells_done: int
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    report: Optional[BatchHarnessReportOut] = None
    cancel_requested: bool = False


class BatchJobsListOut(BaseModel):
    jobs: List[BatchJobStatusOut]


class BatchJobCreatedOut(BaseModel):
    job_id: str
    status: str
    n_cells_total: int
    sampling_advisory: Optional[str] = Field(
        default=None,
        description=(
            "Zarchan Ch.4 advisory when `seeds` < 20 (per-cell CEP estimate "
            "unreliable). Null when seeds ≥ 20. Non-blocking (low seed counts "
            "are valid for a quick smoke sweep). @req Rule #13 Rule #34"
        ),
    )


class CatalogReferenceIssueOut(BaseModel):
    rocket_id: str
    gaps: List[str] = Field(default_factory=list)


class BatchCatalogReadinessRequest(BaseModel):
    rocket_ids: List[str] = Field(..., min_length=1, max_length=64)
    range_matrix_enabled: bool = False
    altitude_matrix_enabled: bool = False


class BatchCatalogReadinessOut(BaseModel):
    eligible_rocket_ids: List[str] = Field(default_factory=list)
    ineligible: List[CatalogReferenceIssueOut] = Field(default_factory=list)


class BatchEvidenceError(RuntimeError):
    """A Fleet job cannot serve as durable Verify authority."""


class _PersistedBatchJob(BaseModel):
    job_id: str
    request: BatchRunRequest
    status: str = Field(
        ..., pattern="^(queued|running|done|failed|cancelled)$"
    )
    created_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    events: List[Dict[str, Any]] = Field(default_factory=list)
    report: Optional[BatchHarnessReportOut] = None
    cancel_requested: bool = False


_DB_PATH = Path(
    os.environ.get(
        "JIHAD_BATCH_DB_PATH",
        str(Path(__file__).resolve().parent / "batch_jobs.db"),
    )
)
_DB_LOCK = threading.RLock()


def _db_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _init_db() -> None:
    with _DB_LOCK, _db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS batch_jobs (
                job_id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )


def _persist_snapshot(snapshot: _PersistedBatchJob) -> None:
    _init_db()
    with _DB_LOCK, _db_conn() as conn:
        conn.execute(
            """
            INSERT INTO batch_jobs (job_id, data, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                data=excluded.data,
                updated_at=excluded.updated_at
            """,
            (snapshot.job_id, snapshot.model_dump_json(), time.time()),
        )


def _load_snapshots() -> List[_PersistedBatchJob]:
    _init_db()
    with _DB_LOCK, _db_conn() as conn:
        rows = conn.execute(
            "SELECT job_id, data FROM batch_jobs ORDER BY updated_at, job_id"
        ).fetchall()
    snapshots: List[_PersistedBatchJob] = []
    for row_id, raw in rows:
        try:
            snapshot = _PersistedBatchJob.model_validate_json(raw)
        except Exception as exc:
            raise BatchEvidenceError(
                f"Fleet row {row_id!r} is corrupt: {type(exc).__name__}: {exc}"
            ) from exc
        if snapshot.job_id != row_id:
            raise BatchEvidenceError(
                f"Fleet row id {row_id!r} != payload id {snapshot.job_id!r}"
            )
        if snapshot.status == "done" and snapshot.report is None:
            raise BatchEvidenceError(
                f"Fleet row {row_id!r} is done without a report"
            )
        snapshots.append(snapshot)
    return snapshots


def get_durable_batch_evidence(
    job_id: str,
) -> tuple[BatchRunRequest, BatchHarnessReportOut]:
    """Load one completed Fleet result directly from durable authority."""
    _init_db()
    with _DB_LOCK, _db_conn() as conn:
        row = conn.execute(
            "SELECT data FROM batch_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    if row is None:
        raise BatchEvidenceError(f"unknown Fleet job_id {job_id!r}")
    try:
        snapshot = _PersistedBatchJob.model_validate_json(row[0])
    except Exception as exc:
        raise BatchEvidenceError(
            f"Fleet job {job_id!r} is corrupt: {type(exc).__name__}: {exc}"
        ) from exc
    if snapshot.status != "done" or snapshot.report is None:
        raise BatchEvidenceError(
            f"Fleet job {job_id!r} status is {snapshot.status!r}, not 'done'"
        )
    return snapshot.request, snapshot.report


# ---------------------------------------------------------------------------
# In-memory job registry
# ---------------------------------------------------------------------------


class _JobRecord:
    """Stateful container for a single batch job.

    Holds the request, the current status, accumulated cell events, the
    final report (when finished), and a list of asyncio.Queue instances
    used to fan out events to live WebSocket subscribers.
    """

    __slots__ = (
        "job_id", "request", "status", "events", "started_at",
        "finished_at", "error", "report", "subscribers", "lock",
        "created_at", "cancel_requested",
    )

    def __init__(self, job_id: str, request: BatchRunRequest) -> None:
        self.job_id = job_id
        self.request = request
        self.status = "queued"
        self.created_at = time.time()
        self.events: List[Dict[str, Any]] = []
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.error: Optional[str] = None
        self.report: Optional[BatchHarnessReportOut] = None
        self.cancel_requested = False
        self.subscribers: List[asyncio.Queue] = []
        self.lock = asyncio.Lock()

    @property
    def n_cells_total(self) -> int:
        n_ranges = (
            len(self.request.range_fractions)
            if self.request.modes == ["CATALOG_REFERENCE"]
            and self.request.range_fractions is not None
            else 1
        )
        if (
            self.request.modes == ["CATALOG_REFERENCE"]
            and self.request.launch_altitudes_by_rocket is not None
        ):
            n_rocket_altitude_pairs = sum(
                len(self.request.launch_altitudes_by_rocket[rocket_id])
                for rocket_id in self.request.rocket_ids
            )
        else:
            n_rocket_altitude_pairs = len(self.request.rocket_ids)
        return (
            len(self.request.modes)
            * n_rocket_altitude_pairs
            * n_ranges
        )

    @property
    def n_cells_done(self) -> int:
        return sum(1 for ev in self.events if ev.get("type") == "cell")

    def to_status(self, *, include_report: bool = True) -> BatchJobStatusOut:
        return BatchJobStatusOut(
            job_id=self.job_id,
            status=self.status,
            n_cells_total=self.n_cells_total,
            n_cells_done=self.n_cells_done,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
            report=self.report if include_report else None,
            cancel_requested=self.cancel_requested,
        )

    def to_persisted(self) -> _PersistedBatchJob:
        return _PersistedBatchJob(
            job_id=self.job_id,
            request=self.request,
            status=self.status,
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
            error=self.error,
            events=self.events,
            report=self.report,
            cancel_requested=self.cancel_requested,
        )

    @classmethod
    def from_persisted(cls, snapshot: _PersistedBatchJob) -> "_JobRecord":
        rec = cls(snapshot.job_id, snapshot.request)
        rec.status = snapshot.status
        rec.created_at = snapshot.created_at
        rec.started_at = snapshot.started_at
        rec.finished_at = snapshot.finished_at
        rec.error = snapshot.error
        rec.events = list(snapshot.events)
        rec.report = snapshot.report
        rec.cancel_requested = snapshot.cancel_requested
        return rec


class _JobRegistry:
    """Process-local job registry with thread-safe accessors.

    Replaceable in tests via ``set_registry()``; production uses the
    module-level singleton.
    """

    def __init__(self, *, load_persisted: bool = False) -> None:
        self._jobs: Dict[str, _JobRecord] = {}
        if load_persisted:
            for snapshot in _load_snapshots():
                rec = _JobRecord.from_persisted(snapshot)
                if rec.status in {"queued", "running"}:
                    rec.status = "failed"
                    rec.finished_at = time.time()
                    rec.error = "Fleet execution interrupted by server restart"
                    rec.events.append({"type": "failed", "error": rec.error})
                    _persist_snapshot(rec.to_persisted())
                self._jobs[rec.job_id] = rec
        self._lock = asyncio.Lock()

    async def create(self, request: BatchRunRequest) -> _JobRecord:
        async with self._lock:
            job_id = uuid.uuid4().hex
            rec = _JobRecord(job_id, request)
            _persist_snapshot(rec.to_persisted())
            self._jobs[job_id] = rec
            return rec

    async def get(self, job_id: str) -> Optional[_JobRecord]:
        async with self._lock:
            return self._jobs.get(job_id)

    async def list_(self) -> List[_JobRecord]:
        async with self._lock:
            return list(self._jobs.values())

    def clear_for_tests(self) -> None:
        """Drop every job — only for the test fixture teardown path."""
        self._jobs.clear()


_registry = _JobRegistry(load_persisted=True)


def get_registry() -> _JobRegistry:
    return _registry


def set_registry(registry: _JobRegistry) -> None:
    """Test hook — swap the module-level registry."""
    global _registry
    _registry = registry


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------


def _rocket_model_bundle_sha256(rocket_id: str) -> str:
    """Hash every catalog/model file below one rocket identity."""
    model_dir = (
        _REPO_ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
    )
    files = sorted(
        (path for path in model_dir.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(model_dir).as_posix(),
    )
    if not files:
        raise ValueError(f"{rocket_id}: rocket model bundle is unavailable")
    digest = hashlib.sha256()
    for path in files:
        relative_name = path.relative_to(model_dir).as_posix().encode("utf-8")
        payload = path.read_bytes()
        digest.update(len(relative_name).to_bytes(4, "big"))
        digest.update(relative_name)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def load_fleet_launch_altitude_profile(
    rocket_id: str,
) -> tuple[List[Dict[str, Any]], str]:
    """Load and validate one rocket's ordered altitude-specific reach slices.

    The file hash is part of every request, report and cell identity. A missing
    rocket or malformed slice fails preflight; it never falls back to a random
    altitude or to one range limit copied across all altitudes.
    """
    try:
        raw = _FLEET_ALTITUDE_ENVELOPE_PATH.read_bytes()
        payload = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            "Fleet launch-altitude envelope artifact is unavailable or invalid: "
            f"{exc}"
        ) from exc
    if payload.get("schema_version") != 3:
        raise ValueError(
            f"{rocket_id}: Fleet envelope uses a legacy/global identity; "
            "refresh only this rocket with: PYTHONPATH=py_glue python3 "
            "tools/generate_fleet_launch_envelopes.py --write "
            f"--rocket {rocket_id}"
        )
    rockets = payload.get("rockets")
    profile = rockets.get(rocket_id) if isinstance(rockets, dict) else None
    if not isinstance(profile, dict):
        raise ValueError(
            f"{rocket_id}: no measured launch-altitude envelope profile"
        )
    launch_mode = profile.get("launch_mode")
    if launch_mode not in {"ground", "air"}:
        raise ValueError(
            f"{rocket_id}: altitude profile has unsupported launch mode"
        )
    if profile.get("profile_schema_version") != 1:
        raise ValueError(
            f"{rocket_id}: measured altitude profile requires selective refresh; "
            "run: PYTHONPATH=py_glue python3 "
            "tools/generate_fleet_launch_envelopes.py --write "
            f"--rocket {rocket_id}"
        )
    stored_measurement_digest = profile.get("measurement_inputs_sha256")
    stored_source_manifest = profile.get("measurement_source_inputs_sha256")
    if (
        not isinstance(stored_measurement_digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", stored_measurement_digest) is None
        or not isinstance(stored_source_manifest, dict)
        or not stored_source_manifest
        or any(
            not isinstance(relative_path, str)
            or Path(relative_path).is_absolute()
            or ".." in Path(relative_path).parts
            or not isinstance(source_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_hash) is None
            for relative_path, source_hash in stored_source_manifest.items()
        )
    ):
        raise ValueError(
            f"{rocket_id}: measured altitude profile lacks valid scoped provenance"
        )
    captured_digest = fleet_envelope_provenance.measurement_manifest_sha256(
        launch_mode,
        stored_source_manifest,
    )
    if not hmac.compare_digest(captured_digest, stored_measurement_digest):
        raise ValueError(
            f"{rocket_id}: measured altitude profile provenance is internally inconsistent"
        )
    try:
        current_measurement_digest, current_source_manifest = (
            fleet_envelope_provenance.measurement_inputs_sha256(launch_mode)
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(
            f"{rocket_id}: current measurement provenance is unavailable: {exc}"
        ) from exc
    if (
        not hmac.compare_digest(
            current_measurement_digest,
            stored_measurement_digest,
        )
        or current_source_manifest != stored_source_manifest
    ):
        raise ValueError(
            f"{rocket_id}: measured altitude profile is stale for its scoped "
            "physics inputs; refresh only this rocket with: PYTHONPATH=py_glue "
            "python3 tools/generate_fleet_launch_envelopes.py --write "
            f"--rocket {rocket_id}"
        )
    expected_bundle_hash = profile.get("rocket_model_bundle_sha256")
    if (
        not isinstance(expected_bundle_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_bundle_hash) is None
        or not hmac.compare_digest(
            _rocket_model_bundle_sha256(rocket_id), expected_bundle_hash
        )
    ):
        raise ValueError(
            f"{rocket_id}: measured altitude profile is stale for its model bundle"
        )
    try:
        catalog_target_range_m = float(profile["catalog_target_range_m"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"{rocket_id}: altitude profile lacks catalog target scope"
        ) from exc
    if (
        not math.isfinite(catalog_target_range_m)
        or catalog_target_range_m <= 0.0
    ):
        raise ValueError(
            f"{rocket_id}: altitude profile has invalid catalog target scope"
        )
    raw_slices = profile.get("slices")
    if not isinstance(raw_slices, list) or len(raw_slices) < 2:
        raise ValueError(
            f"{rocket_id}: at least two measured launch-altitude slices are required"
        )
    launch_conditions = profile.get("launch_conditions")
    if not isinstance(launch_conditions, dict):
        raise ValueError(
            "Fleet launch-altitude envelope lacks launch-condition provenance"
        )
    slices: List[Dict[str, Any]] = []
    for index, item in enumerate(raw_slices):
        if not isinstance(item, dict):
            raise ValueError(f"{rocket_id}: altitude slice {index} is not an object")
        try:
            launch_condition_id = str(item["launch_condition_id"])
            launch_condition = launch_conditions[launch_condition_id]
            if not isinstance(launch_condition, dict):
                raise TypeError("launch condition is not an object")
            altitude_m = float(item["launch_altitude_m"])
            altitude_kind = str(launch_condition["altitude_kind"])
            ground_reference_altitude_m = float(
                launch_condition["ground_reference_altitude_msl_m"]
            )
            max_range_m = float(item["max_range_m"])
            measured_physical_reach_m = float(
                item["measured_physical_reach_m"]
            )
            sample_count = int(item["sample_count"])
            latitude_deg = float(launch_condition["latitude_deg"])
            longitude_deg = float(launch_condition["longitude_deg"])
            atmosphere_profile_id = str(
                launch_condition["atmosphere_profile_id"]
            )
            launch_site_id = str(launch_condition["launch_site_id"])
            terrain_source = str(launch_condition["terrain_source"])
            terrain_source_tile = str(launch_condition["terrain_source_tile"])
            terrain_source_sha256 = str(
                launch_condition["terrain_source_sha256"]
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"{rocket_id}: altitude slice {index} is incomplete"
            ) from exc
        if (
            altitude_kind not in {"ground_site_msl", "air_release_agl"}
            or (launch_mode == "ground" and altitude_kind != "ground_site_msl")
            or (launch_mode == "air" and altitude_kind != "air_release_agl")
            or not math.isfinite(altitude_m)
            or not -500.0 <= altitude_m <= 50000.0
            or not math.isfinite(ground_reference_altitude_m)
            or not -500.0 <= ground_reference_altitude_m <= 10000.0
            or not math.isfinite(max_range_m)
            or max_range_m <= 0.0
            or not math.isfinite(measured_physical_reach_m)
            or measured_physical_reach_m <= 0.0
            or not math.isclose(
                max_range_m,
                min(
                    measured_physical_reach_m,
                    catalog_target_range_m / max(DEFAULT_FLEET_RANGE_FRACTIONS),
                ),
                rel_tol=1e-12,
                abs_tol=1e-6,
            )
            or sample_count < (2 if launch_mode == "ground" else 1)
            or not math.isfinite(latitude_deg)
            or not -90.0 <= latitude_deg <= 90.0
            or not math.isfinite(longitude_deg)
            or not -180.0 <= longitude_deg <= 180.0
            or not atmosphere_profile_id
            or not launch_site_id
            or not terrain_source
            or not terrain_source_tile
            or re.fullmatch(r"[0-9a-f]{64}", terrain_source_sha256) is None
        ):
            raise ValueError(
                f"{rocket_id}: altitude slice {index} has invalid measured values"
            )
        from . import elevation

        try:
            terrain = elevation.lookup_elevation(
                latitude_deg,
                longitude_deg,
                datum=elevation.VerticalDatum.EGM96_MSL,
            )
        except elevation.ElevationError as exc:
            raise ValueError(
                f"{rocket_id}: authoritative terrain is unavailable for "
                f"launch site {launch_site_id}: {exc}"
            ) from exc
        if (
            not terrain.authoritative
            or not math.isclose(
                terrain.height_m,
                ground_reference_altitude_m,
                rel_tol=0.0,
                abs_tol=1e-6,
            )
            or terrain.source_tile != terrain_source_tile
            or terrain.source_sha256 != terrain_source_sha256
        ):
            raise ValueError(
                f"{rocket_id}: launch site {launch_site_id} no longer matches "
                "the pinned authoritative terrain sample"
            )
        slices.append({
            "launch_condition_id": launch_condition_id,
            "launch_altitude_m": altitude_m,
            "launch_altitude_kind": altitude_kind,
            "ground_reference_altitude_msl_m": ground_reference_altitude_m,
            "max_range_m": max_range_m,
            "measured_physical_reach_m": measured_physical_reach_m,
            "catalog_target_range_m": catalog_target_range_m,
            "latitude_deg": latitude_deg,
            "longitude_deg": longitude_deg,
            "atmosphere_profile_id": atmosphere_profile_id,
            "launch_site_id": launch_site_id,
            "terrain_source": terrain_source,
            "terrain_source_tile": terrain_source_tile,
            "terrain_source_sha256": terrain_source_sha256,
        })
    altitudes = [item["launch_altitude_m"] for item in slices]
    if altitudes != sorted(set(altitudes)):
        raise ValueError(
            f"{rocket_id}: launch-altitude slices must be unique and ascending"
        )
    profile_sha256 = fleet_envelope_provenance.canonical_profile_sha256(profile)
    return slices, profile_sha256


def fleet_profile_set_sha256(profile_hashes: Dict[str, str]) -> str:
    """Bind a request to its exact ordered set of independent profiles."""
    if not profile_hashes:
        raise ValueError("Fleet profile hash set cannot be empty")
    if len(profile_hashes) == 1:
        return next(iter(profile_hashes.values()))
    canonical = json.dumps(
        {rocket_id: profile_hashes[rocket_id] for rocket_id in sorted(profile_hashes)},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(b"fleet-profile-set-v1\0" + canonical).hexdigest()


def select_fleet_launch_altitude_slices(
    rocket_id: str,
    *,
    altitude_matrix_enabled: bool,
    base_request: Any = None,
) -> tuple[List[Dict[str, Any]], str]:
    """Return either the ordered measured axis or the catalog launch slice.

    The single-altitude path is not a random or nearest-site shortcut.  It
    requires an exact measured slice for the catalog-authored ground MSL or
    carrier-release AGL condition, so disabling the optional altitude matrix
    still preserves terrain/atmosphere provenance.
    """
    slices, artifact_sha256 = load_fleet_launch_altitude_profile(rocket_id)
    if altitude_matrix_enabled:
        return slices, artifact_sha256

    request = base_request or build_fleet_catalog_run_request(rocket_id)
    launch_mode = getattr(request, "launch_mode", None)
    if launch_mode is not None and getattr(launch_mode, "mode", None) == "air":
        expected_kind = "air_release_agl"
        expected_altitude_m = getattr(launch_mode, "carrier_altitude_m", None)
    else:
        expected_kind = "ground_site_msl"
        expected_altitude_m = getattr(request, "launch_altitude_m", None)
    if expected_altitude_m is None or not math.isfinite(float(expected_altitude_m)):
        raise ValueError(
            f"{rocket_id}: catalog launch condition has no finite altitude"
        )
    matches = [
        item for item in slices
        if item["launch_altitude_kind"] == expected_kind
        and math.isclose(
            float(item["launch_altitude_m"]),
            float(expected_altitude_m),
            rel_tol=0.0,
            abs_tol=1e-6,
        )
    ]
    if len(matches) != 1:
        raise ValueError(
            f"{rocket_id}: measured profile does not contain exactly one "
            f"catalog launch slice ({expected_kind} {expected_altitude_m} m)"
        )
    return matches, artifact_sha256


def bind_fleet_launch_altitude_profile(
    req: BatchRunRequest,
) -> BatchRunRequest:
    """Pin the selected range/altitude policy and its authoritative artifact."""
    profiles = {
        rocket_id: select_fleet_launch_altitude_slices(
            rocket_id,
            altitude_matrix_enabled=req.altitude_matrix_enabled,
        )
        for rocket_id in req.rocket_ids
    }
    altitude_axes_by_rocket = {
        rocket_id: [item["launch_altitude_m"] for item in slices]
        for rocket_id, (slices, _artifact_hash) in profiles.items()
    }
    authoritative_hash = fleet_profile_set_sha256({
        rocket_id: profile_hash
        for rocket_id, (_slices, profile_hash) in profiles.items()
    })
    authoritative_fractions = list(
        DEFAULT_FLEET_RANGE_FRACTIONS
        if req.range_matrix_enabled
        else (DEFAULT_FLEET_SINGLE_RANGE_FRACTION,)
    )
    if (
        req.range_fractions is not None
        and req.range_fractions != authoritative_fractions
    ):
        raise ValueError(
            "range_fractions differs from the selected Fleet range policy"
        )
    if (
        req.launch_altitudes_by_rocket is not None
        and req.launch_altitudes_by_rocket != altitude_axes_by_rocket
    ):
        raise ValueError(
            "launch_altitudes_by_rocket differs from measured profiles"
        )
    authoritative_altitudes = (
        altitude_axes_by_rocket[req.rocket_ids[0]]
        if len(req.rocket_ids) == 1
        else None
    )
    if (
        req.launch_altitudes_m is not None
        and req.launch_altitudes_m != authoritative_altitudes
    ):
        raise ValueError(
            "launch_altitudes_m differs from the measured ordered profile"
        )
    if (
        req.altitude_envelope_sha256 is not None
        and not hmac.compare_digest(
            req.altitude_envelope_sha256, authoritative_hash
        )
    ):
        raise ValueError(
            "altitude_envelope_sha256 differs from the measured profile"
        )
    return req.model_copy(update={
        "range_fractions": authoritative_fractions,
        "launch_altitudes_m": authoritative_altitudes,
        "launch_altitudes_by_rocket": altitude_axes_by_rocket,
        "altitude_envelope_sha256": authoritative_hash,
    })


def _request_to_harness_cfg(req: BatchRunRequest) -> mth.HarnessConfig:
    range_scenarios_by_rocket: Dict[str, List[mth.RangeScenario]] = {}
    if req.modes == ["CATALOG_REFERENCE"]:
        # Re-bind even a previously pinned request so a profile update between
        # preflight and execution is detected before any cell consumes CPU.
        req = bind_fleet_launch_altitude_profile(req)
        if req.range_fractions is None or req.launch_altitudes_by_rocket is None:
            raise ValueError("Fleet acceptance profile binding is incomplete")
        range_scenarios_by_rocket = {
            rocket_id: build_fleet_catalog_range_scenarios(
                rocket_id,
                req.range_fractions,
                launch_altitudes_m=req.launch_altitudes_by_rocket[rocket_id],
                altitude_envelope_sha256=(
                    req.altitude_envelope_sha256
                    if len(req.rocket_ids) == 1
                    else None
                ),
                altitude_matrix_enabled=req.altitude_matrix_enabled,
            )
            for rocket_id in req.rocket_ids
        }
    return mth.HarnessConfig(
        rocket_ids=list(req.rocket_ids),
        modes=list(req.modes),
        seeds=req.seeds,
        base_seed=req.base_seed,
        duration_s=req.duration_s,
        dt=req.dt,
        workers=req.workers,
        launch_pitch_deg=req.launch_pitch_deg,
        range_matrix_enabled=req.range_matrix_enabled,
        altitude_matrix_enabled=req.altitude_matrix_enabled,
        target=mth.TargetSpec(
            range_m=req.target.range_m,
            cross_m=req.target.cross_m,
            altitude_m=req.target.altitude_m,
        ),
        range_scenarios_by_rocket=range_scenarios_by_rocket,
        gate=mth.HarnessGate(
            cep_max_m=req.gate.cep_max_m,
            success_rate_min=req.gate.success_rate_min,
            fleet_median_cep_max_m=req.gate.fleet_median_cep_max_m,
            fleet_worst_cep_max_m=req.gate.fleet_worst_cep_max_m,
        ),
    )


def _catalog_reference_readiness(
    rocket_ids: List[str],
    range_fractions: Optional[List[float]] = None,
    *,
    range_matrix_enabled: bool = False,
    altitude_matrix_enabled: bool = False,
) -> BatchCatalogReadinessOut:
    """Resolve every requested locked catalog scenario before enqueue.

    This is intentionally the same builder used by scenario replay.  A Fleet
    run therefore cannot spend minutes testing a ground-launch stand-in for an
    air/ship-launched vehicle whose actual reference mission is incomplete.
    """
    eligible: List[str] = []
    ineligible: List[CatalogReferenceIssueOut] = []
    effective_fractions = list(
        range_fractions
        or (
            DEFAULT_FLEET_RANGE_FRACTIONS
            if range_matrix_enabled
            else (DEFAULT_FLEET_SINGLE_RANGE_FRACTION,)
        )
    )
    for rocket_id in rocket_ids:
        try:
            build_fleet_catalog_range_scenarios(
                rocket_id,
                effective_fractions,
                altitude_matrix_enabled=altitude_matrix_enabled,
            )
        except HTTPException as exc:
            detail = exc.detail
            gaps: List[str]
            if isinstance(detail, dict) and isinstance(detail.get("gaps"), list):
                gaps = [str(item) for item in detail["gaps"]]
            else:
                gaps = [str(detail)]
            ineligible.append(
                CatalogReferenceIssueOut(rocket_id=rocket_id, gaps=gaps)
            )
        except Exception as exc:  # allow-silent-except: returned as an explicit ineligible catalog issue (J-AUTH-SECURITY-CLOSURE)
            ineligible.append(CatalogReferenceIssueOut(
                rocket_id=rocket_id,
                gaps=[f"{type(exc).__name__}: {exc}"],
            ))
        else:
            eligible.append(rocket_id)
    return BatchCatalogReadinessOut(
        eligible_rocket_ids=eligible,
        ineligible=ineligible,
    )


_FLEET_VERDICT_GAP_PREFIXES = (
    "recommended_mission.status is ",
    "recommended_gnc.status is ",
)
_CONTROL_GAIN_GAP = (
    "missing-catalog-input: "
    "recommended_gnc.control_gain_table|control_tuning"
)


def build_fleet_catalog_run_request(rocket_id: str):
    """Build a structurally complete catalog trial for Fleet evaluation.

    Fleet is the test that establishes a fresh pass/fail verdict.  Requiring a
    previous mission/GNC ``status=pass`` before enqueue creates a circular gate
    and prevents failed/partial designs from ever being re-tested.  We ignore
    only those historical verdict gaps here; every missing physical input and
    every cross-field conflict remains blocking.  A passthrough controller also
    has no control gains by definition, so its gain-source gap is inapplicable.

    The normal locked-reference builder remains strict for ordinary replay and
    signing.  Fleet authority is still granted only from the newly produced
    all-pass report in ``verify.py``.
    """
    from . import catalog_scenarios, scenario_run_builder

    scenario = catalog_scenarios.build_catalog_scenario(
        rocket_id,
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    completeness = scenario.catalog_completeness
    if completeness is None or completeness.ok:
        return scenario_run_builder.build_run_request(scenario)

    control = scenario.gnc_draft.get("control", {})
    control_backend = control.get("backend") if isinstance(control, dict) else None
    remaining_gaps = []
    for gap in completeness.gaps:
        if str(gap).startswith(_FLEET_VERDICT_GAP_PREFIXES):
            continue
        if gap == _CONTROL_GAIN_GAP and control_backend == "passthrough":
            continue
        remaining_gaps.append(gap)
    trial_completeness = completeness.model_copy(
        update={"ok": not remaining_gaps, "gaps": remaining_gaps}
    )
    trial_scenario = scenario.model_copy(
        update={"catalog_completeness": trial_completeness}
    )
    return scenario_run_builder.build_run_request(trial_scenario)


def retarget_fleet_catalog_run_request(
    run_request,
    target: mth.TargetSpec,
    *,
    launch_altitude_m: Optional[float] = None,
    launch_altitude_kind: Optional[str] = None,
    launch_ground_reference_altitude_msl_m: Optional[float] = None,
    launch_latitude_deg: Optional[float] = None,
    launch_longitude_deg: Optional[float] = None,
    atmosphere_profile_id: Optional[str] = None,
):
    """Put one derived launch-condition×range point on the RunRequest.

    Ground profiles change the terrain-backed site MSL altitude. Air profiles
    change the carrier release AGL altitude while retaining the catalog ground
    reference. Bearing, target-state semantics, launcher, vehicle, and GNC
    remain those of the catalog reference.
    The absolute geodetic target is cleared because it would contradict the
    newly scaled NED target and create two target authorities in one request.
    """
    base_target = run_request.target_pose
    if base_target is None or len(base_target.position_ned) < 3:
        raise ValueError("catalog Fleet target geometry is unavailable")
    base_north = float(base_target.position_ned[0])
    base_east = float(base_target.position_ned[1])
    base_ground_range_m = math.hypot(base_north, base_east)
    requested_range_m = float(target.range_m)
    requested_altitude_m = float(target.altitude_m)
    if (
        not math.isfinite(base_ground_range_m)
        or base_ground_range_m <= 0.0
        or not math.isfinite(requested_range_m)
        or requested_range_m <= 0.0
        or not math.isfinite(requested_altitude_m)
    ):
        raise ValueError("invalid catalog/multi-range target geometry")
    position_ned = [
        base_north / base_ground_range_m * requested_range_m,
        base_east / base_ground_range_m * requested_range_m,
        -requested_altitude_m,
    ]
    payload = run_request.model_dump(mode="python")
    payload["target_pose"]["position_ned"] = position_ned
    payload["target_geodetic"] = None
    if launch_altitude_m is not None:
        effective_altitude_m = float(launch_altitude_m)
        if (
            launch_latitude_deg is None
            or launch_longitude_deg is None
            or not atmosphere_profile_id
        ):
            raise ValueError("Fleet launch-condition identity is incomplete")
        payload["launch_latitude_deg"] = float(launch_latitude_deg)
        payload["launch_longitude_deg"] = float(launch_longitude_deg)
        payload["atmosphere_profile_id"] = atmosphere_profile_id
        if launch_altitude_kind == "ground_site_msl":
            if (
                not math.isfinite(effective_altitude_m)
                or not -500.0 <= effective_altitude_m <= 10000.0
            ):
                raise ValueError("invalid Fleet launch-site MSL altitude")
            payload["launch_altitude_m"] = effective_altitude_m
            # Recompute HAE from MSL + the retargeted lat/lon during request
            # validation; retaining the old HAE would mix two altitude datums.
            payload["launch_altitude_hae_m"] = None
        elif launch_altitude_kind == "air_release_agl":
            if (
                not math.isfinite(effective_altitude_m)
                or not 0.0 <= effective_altitude_m <= 50000.0
            ):
                raise ValueError("invalid Fleet carrier-release AGL altitude")
            launch_mode = payload.get("launch_mode")
            if (
                not isinstance(launch_mode, dict)
                or launch_mode.get("mode") != "air"
            ):
                raise ValueError(
                    "air-release altitude requires an air-launch catalog mission"
                )
            launch_mode["carrier_altitude_m"] = effective_altitude_m
            if (
                launch_ground_reference_altitude_msl_m is None
                or not math.isfinite(
                    float(launch_ground_reference_altitude_msl_m)
                )
                or not -500.0 <= float(
                    launch_ground_reference_altitude_msl_m
                ) <= 10000.0
            ):
                raise ValueError(
                    "Fleet air release lacks a valid ground-reference MSL altitude"
                )
            payload["launch_altitude_m"] = float(
                launch_ground_reference_altitude_msl_m
            )
            payload["launch_altitude_hae_m"] = None
        else:
            raise ValueError("Fleet launch-altitude kind is missing or unsupported")
    design_case = payload.get("design_case")
    if isinstance(design_case, dict):
        if design_case.get("target_position_ned") is not None:
            design_case["target_position_ned"] = position_ned
        if (
            launch_altitude_m is not None
            and launch_altitude_kind == "ground_site_msl"
            and design_case.get("launch_altitude_m") is not None
        ):
            design_case["launch_altitude_m"] = float(launch_altitude_m)
    return type(run_request).model_validate(payload)


def build_fleet_catalog_range_scenarios(
    rocket_id: str,
    range_fractions: List[float],
    *,
    launch_altitudes_m: Optional[List[float]] = None,
    altitude_envelope_sha256: Optional[str] = None,
    altitude_matrix_enabled: bool = True,
) -> List[mth.RangeScenario]:
    """Derive the selected deterministic altitude→range acceptance cells.

    Physical reach and GNC accuracy are deliberately separate. Each empirical
    altitude slice bounds only its own candidate missions; Fleet then decides
    whether the unchanged catalog GNC hits them. A missing, stale, or invalid
    altitude envelope is an infrastructure/catalog gap, not a control failure,
    and therefore fails before any Monte-Carlo work is enqueued.

    The full dimensions are operator-selectable.  A disabled altitude matrix
    uses the exact catalog-authored launch slice; a disabled range matrix is
    represented by the single server-pinned 90% point supplied by the caller.
    """
    # Preserve the catalog's original completeness/compatibility blocker. A
    # missing derived envelope must not mask an already-invalid mission/GNC
    # reference for the same rocket.
    base_request = build_fleet_catalog_run_request(rocket_id)
    altitude_slices, artifact_sha256 = select_fleet_launch_altitude_slices(
        rocket_id,
        altitude_matrix_enabled=altitude_matrix_enabled,
        base_request=base_request,
    )
    measured_altitudes = [
        item["launch_altitude_m"] for item in altitude_slices
    ]
    if (
        launch_altitudes_m is not None
        and launch_altitudes_m != measured_altitudes
    ):
        raise ValueError(
            f"{rocket_id}: requested altitude axis differs from measured profile"
        )
    if (
        altitude_envelope_sha256 is not None
        and not hmac.compare_digest(
            altitude_envelope_sha256, artifact_sha256
        )
    ):
        raise ValueError(
            f"{rocket_id}: altitude-envelope artifact hash mismatch"
        )

    base_target = base_request.target_pose
    if base_target is None or len(base_target.position_ned) < 3:
        raise ValueError(
            f"{rocket_id}: catalog reference has no target geometry to scale"
        )
    north, east, down = (float(value) for value in base_target.position_ned[:3])
    base_ground_range_m = math.hypot(north, east)
    if not math.isfinite(base_ground_range_m) or base_ground_range_m <= 0.0:
        raise ValueError(
            f"{rocket_id}: catalog reference target has zero/non-finite ground range"
        )

    scenarios: List[mth.RangeScenario] = []
    # Deliberately row-major and non-random: each selected altitude owns all
    # selected ascending ranges before the next altitude begins.
    for altitude_slice in altitude_slices:
        launch_altitude_m = altitude_slice["launch_altitude_m"]
        max_range_m = altitude_slice["max_range_m"]
        for fraction in range_fractions:
            target_range_m = float(fraction) * float(max_range_m)
            # Preserve the proven reference LOS elevation while changing only
            # its scale. The dispatcher separately preserves reference bearing.
            target_altitude_m = -down * (target_range_m / base_ground_range_m)
            scenarios.append(mth.RangeScenario(
                target=mth.TargetSpec(
                    range_m=target_range_m,
                    cross_m=0.0,
                    altitude_m=target_altitude_m,
                ),
                range_fraction=float(fraction),
                envelope_max_range_m=float(max_range_m),
                launch_altitude_m=float(launch_altitude_m),
                launch_altitude_kind=str(
                    altitude_slice["launch_altitude_kind"]
                ),
                launch_ground_reference_altitude_msl_m=float(
                    altitude_slice["ground_reference_altitude_msl_m"]
                ),
                altitude_envelope_sha256=artifact_sha256,
                launch_latitude_deg=float(altitude_slice["latitude_deg"]),
                launch_longitude_deg=float(altitude_slice["longitude_deg"]),
                atmosphere_profile_id=str(
                    altitude_slice["atmosphere_profile_id"]
                ),
                launch_site_id=str(altitude_slice["launch_site_id"]),
            ))
    return scenarios


async def _publish(rec: _JobRecord, event: Dict[str, Any]) -> None:
    """Append ``event`` to the job log and broadcast to WS subscribers.

    Subscribers that fall behind the queue's ``maxsize`` are dropped from
    the list — better to lose progress than block the harness thread.
    """
    async with rec.lock:
        rec.events.append(event)
        dead: List[asyncio.Queue] = []
        for q in rec.subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            try:
                rec.subscribers.remove(q)
            except ValueError:
                pass
        _persist_snapshot(rec.to_persisted())


async def _run_job(rec: _JobRecord) -> None:
    """Execute one batch job end-to-end.

    The harness itself is synchronous CPU-heavy work; we run it in a
    worker thread (``asyncio.to_thread``) and bridge per-cell callbacks
    back into the event loop using ``loop.call_soon_threadsafe``.
    """
    if rec.cancel_requested:
        rec.status = "cancelled"
        rec.finished_at = time.time()
        await _publish(rec, {"type": "cancelled"})
        return
    rec.status = "running"
    rec.started_at = time.time()
    await _publish(rec, {"type": "started", "job_id": rec.job_id,
                          "n_cells_total": rec.n_cells_total})

    loop = asyncio.get_running_loop()
    cfg = _request_to_harness_cfg(rec.request)

    def _on_cell_done_threadsafe(cell: mth.CellResult) -> None:
        # Re-enter the event loop to publish — the harness thread itself
        # cannot await.
        fut = asyncio.run_coroutine_threadsafe(
            _publish(rec, {"type": "cell", "cell": asdict(cell)}),
            loop,
        )
        # Block briefly so the harness thread doesn't run away from the
        # publisher; bounded by the WS queue's maxsize.
        try:
            fut.result(timeout=5.0)
        except Exception as exc:
            # Persistence is part of Fleet authority. If a cell cannot be
            # committed, abort the matrix instead of returning a report with
            # missing durable evidence.
            raise RuntimeError(
                f"Fleet cell persistence failed: {type(exc).__name__}: {exc}"
            ) from exc

    try:
        report = await asyncio.to_thread(
            mth.run_harness, cfg, verbose=False,
            on_cell_done=_on_cell_done_threadsafe,
            should_cancel=lambda: rec.cancel_requested,
        )
        if rec.cancel_requested:
            raise mth.HarnessCancelled("Fleet execution cancelled")
        rec.report = BatchHarnessReportOut.model_validate(mth.to_json(report))
        rec.status = "done"
        rec.finished_at = time.time()
        await _publish(rec, {
            "type": "done",
            "report": rec.report.model_dump(mode="json"),
        })
    except mth.HarnessCancelled:
        rec.status = "cancelled"
        rec.error = None
        rec.finished_at = time.time()
        await _publish(rec, {"type": "cancelled"})
    except Exception as exc:  # noqa: BLE001 — exposed via API
        rec.status = "failed"
        rec.error = f"{type(exc).__name__}: {exc}"
        rec.finished_at = time.time()
        await _publish(rec, {"type": "failed", "error": rec.error})


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------


@router.post("", response_model=BatchJobCreatedOut, status_code=status.HTTP_202_ACCEPTED)
async def post_batch(req: BatchRunRequest) -> BatchJobCreatedOut:
    """Enqueue a new batch run. Returns immediately with the job_id."""
    # Eager mode validation matches the harness — surfaces typos as 400
    # rather than as a "failed" job after enqueue.
    for mode in req.modes:
        if mode not in mth.GUIDANCE_MODES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"unknown guidance mode '{mode}'; "
                    f"registered: {sorted(mth.GUIDANCE_MODES)}"
                ),
            )

    # Resolve the complete simulator registry before accepting a potentially
    # expensive matrix. This both fails loud on a malformed catalog and stops
    # an unknown rocket identity before any earlier cells consume CPU time.
    available_rockets = set(mth.discover_rockets())
    unknown_rockets = sorted(set(req.rocket_ids) - available_rockets)
    if unknown_rockets:
        raise HTTPException(
            status_code=422,
            detail=(
                f"unknown rocket ids: {unknown_rockets}; "
                f"registered: {sorted(available_rockets)}"
            ),
        )

    if "CATALOG_REFERENCE" in req.modes:
        if req.modes != ["CATALOG_REFERENCE"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "catalog_reference_mode_must_be_exclusive",
                    "modes": req.modes,
                },
            )
        required_fractions = (
            DEFAULT_FLEET_RANGE_FRACTIONS
            if req.range_matrix_enabled
            else (DEFAULT_FLEET_SINGLE_RANGE_FRACTION,)
        )
        if (
            req.range_fractions is not None
            and tuple(req.range_fractions) != required_fractions
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "catalog_reference_range_profile_mismatch",
                    "range_matrix_enabled": req.range_matrix_enabled,
                    "required_range_fractions": list(required_fractions),
                    "received_range_fractions": req.range_fractions,
                },
            )
        try:
            req = bind_fleet_launch_altitude_profile(req)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "launch_altitude_profile_preflight_failed",
                    "message": str(exc),
                },
            ) from exc
        readiness = _catalog_reference_readiness(
            req.rocket_ids,
            req.range_fractions,
            range_matrix_enabled=req.range_matrix_enabled,
            altitude_matrix_enabled=req.altitude_matrix_enabled,
        )
        if readiness.ineligible:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "catalog_reference_preflight_failed",
                    **readiness.model_dump(mode="json"),
                },
            )

    rec = await _registry.create(req)
    asyncio.create_task(_run_job(rec))
    return BatchJobCreatedOut(
        job_id=rec.job_id,
        status=rec.status,
        n_cells_total=rec.n_cells_total,
        # Zarchan Ch.4: per-cell CEP from < 20 seeds is statistically noisy.
        # Surface (non-blocking) so a coarse smoke sweep is not mistaken for an
        # acceptance-grade dispersion. @req Rule #13 Rule #34
        sampling_advisory=monte_carlo_sampling_advisory(
            req.seeds, quantity="seed"),
    )


@router.post(
    "/catalog-reference/readiness",
    response_model=BatchCatalogReadinessOut,
)
async def catalog_reference_readiness(
    req: BatchCatalogReadinessRequest,
) -> BatchCatalogReadinessOut:
    """Return run readiness without enqueueing or consuming simulator CPU."""
    available_rockets = set(mth.discover_rockets())
    unknown_rockets = sorted(set(req.rocket_ids) - available_rockets)
    if unknown_rockets:
        raise HTTPException(
            status_code=422,
            detail={"reason": "unknown_rocket_ids", "ids": unknown_rockets},
        )
    return _catalog_reference_readiness(
        req.rocket_ids,
        range_matrix_enabled=req.range_matrix_enabled,
        altitude_matrix_enabled=req.altitude_matrix_enabled,
    )


@router.post("/{job_id}/cancel", response_model=BatchJobStatusOut)
async def cancel_batch(job_id: str) -> BatchJobStatusOut:
    """Cooperatively stop scheduling trials and persist a cancelled verdict."""
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    if rec.status in {"done", "failed", "cancelled"}:
        return rec.to_status()
    rec.cancel_requested = True
    _persist_snapshot(rec.to_persisted())
    return rec.to_status(include_report=False)


@router.get("/{job_id}", response_model=BatchJobStatusOut)
async def get_batch(job_id: str,
                    include_report: bool = Query(default=True)
                    ) -> BatchJobStatusOut:
    rec = await _registry.get(job_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"unknown job_id '{job_id}'")
    return rec.to_status(include_report=include_report)


@router.get("", response_model=BatchJobsListOut)
async def list_batches() -> BatchJobsListOut:
    """List every known job (most recently created last)."""
    jobs = await _registry.list_()
    return BatchJobsListOut(
        jobs=[r.to_status(include_report=False) for r in jobs],
    )


# ---------------------------------------------------------------------------
# WebSocket — live progress
# ---------------------------------------------------------------------------


@router.websocket("/{job_id}/ws")
async def ws_batch(ws: WebSocket, job_id: str) -> None:
    """Stream cell + done events for a single job.

    On connect:
      1. Replay every event already accumulated (so late subscribers don't
         miss earlier cells).
      2. Subscribe to subsequent events.
      3. Close the socket cleanly when the job finishes (done | failed).
    """
    rec = await _registry.get(job_id)
    if rec is None:
        await ws.close(code=4404, reason=f"unknown job_id '{job_id}'")
        return

    await ws.accept()

    queue: asyncio.Queue = asyncio.Queue(maxsize=512)

    # Replay phase — emit everything already buffered before subscribing.
    async with rec.lock:
        backlog = list(rec.events)
        already_finished = rec.status in {"done", "failed", "cancelled"}
        if not already_finished:
            rec.subscribers.append(queue)

    try:
        for event in backlog:
            await ws.send_json(event)
        # Already-finished jobs need no live stream — replay was complete.
        if already_finished:
            await ws.close()
            return

        while True:
            event = await queue.get()
            await ws.send_json(event)
            if event.get("type") in {"done", "failed", "cancelled"}:
                await ws.close()
                return
    except WebSocketDisconnect:
        return
    finally:
        async with rec.lock:
            try:
                rec.subscribers.remove(queue)
            except ValueError:
                pass
