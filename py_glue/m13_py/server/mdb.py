"""R3.15.4 — Mission Database (MDB) FastAPI router.

Exposes the codegen-frozen parameter and command catalog so that the Vue UI
and external tooling can browse and validate values against the single
source of truth in ``docs/system/MDB.yaml``.

Endpoints:
  GET  /api/mdb/health                     → schema sha256, version, counts
  GET  /api/mdb/parameters                 → list parameter names (filter by category/dal)
  GET  /api/mdb/parameter/{name}           → full metadata for one parameter
  GET  /api/mdb/categories                 → distinct category strings
  GET  /api/mdb/commands                   → list command names
  GET  /api/mdb/command/{name}             → full metadata for one command
  POST /api/mdb/validate                   → validate {name, value} against parameter range
  POST /api/mdb/validate_command           → validate command + args

@req SR-MDB-001 single source of truth — UI consumes MDB through this router
@req SR-MDB-004 out-of-range values rejected at ingestion
@req SR-MDB-014 runtime telemetry validator surface (/violations, /violations/stats)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from m13_py.mdb import (
    ALGORITHMS,
    COMMANDS,
    COMPONENTS,
    PARAMETERS,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
    MdbValidationError,
    validate_command,
    validate_value,
)


router = APIRouter(prefix="/api/mdb", tags=["mdb"])


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class MdbHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_sha256: str
    schema_version: Tuple[int, int, int]
    parameter_count: int
    command_count: int
    algorithm_count: int
    component_count: int


class ParameterMetaOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    type: str
    unit: str
    range: Optional[Tuple[float, float]]
    dal: str
    category: str
    rate_hz: float
    srs_refs: List[str]
    description_en: str
    description_ar: str


class CommandArgOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    type: str
    range: Optional[Tuple[float, float]] = None
    values: List[str] = Field(default_factory=list)
    max_length: Optional[int] = None


class CommandMetaOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    args: List[CommandArgOut]
    verification_required: bool
    dal: str
    srs_refs: List[str]
    description_en: str
    description_ar: str


class AlgorithmMetaOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: str
    label: str
    availability: str
    dal: str
    phases: List[str]
    srs_refs: List[str]
    description_en: str
    description_ar: str


class ComponentMetaOut(BaseModel):
    """R3.15.7 — board hardware slot metadata exposed over /api/mdb."""
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: str
    label: str
    dal: str
    srs_refs: List[str]
    description_en: str
    description_ar: str


class ValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., description="MDB parameter name.")
    value: Any = Field(..., description="Candidate value to validate against MDB metadata.")


class ValidateCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., description="MDB command name.")
    args: Dict[str, Any] = Field(default_factory=dict, description="Command arguments.")


class ValidateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    detail: Optional[str] = None
    parameter: Optional[ParameterMetaOut] = None


class ValidateCommandResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    detail: Optional[str] = None
    command: Optional[CommandMetaOut] = None


# ---------------------------------------------------------------------------
# Conversion helpers (frozen dataclass → Pydantic)
# ---------------------------------------------------------------------------

def _param_to_out(name: str) -> ParameterMetaOut:
    p = PARAMETERS[name]
    return ParameterMetaOut(
        name=p.name,
        type=p.type,
        unit=p.unit,
        range=p.range,
        dal=p.dal,
        category=p.category,
        rate_hz=p.rate_hz,
        srs_refs=list(p.srs_refs),
        description_en=p.description_en,
        description_ar=p.description_ar,
    )


def _cmd_to_out(name: str) -> CommandMetaOut:
    c = COMMANDS[name]
    return CommandMetaOut(
        name=c.name,
        args=[
            CommandArgOut(
                name=a.name,
                type=a.type,
                range=a.range,
                values=list(a.values),
                max_length=a.max_length,
            )
            for a in c.args
        ],
        verification_required=c.verification_required,
        dal=c.dal,
        srs_refs=list(c.srs_refs),
        description_en=c.description_en,
        description_ar=c.description_ar,
    )


def _algo_to_out(algo_id: str) -> AlgorithmMetaOut:
    a = ALGORITHMS[algo_id]
    return AlgorithmMetaOut(
        id=a.id,
        kind=a.kind,
        label=a.label,
        availability=a.availability,
        dal=a.dal,
        phases=list(a.phases),
        srs_refs=list(a.srs_refs),
        description_en=a.description_en,
        description_ar=a.description_ar,
    )


def _component_to_out(comp_id: str) -> ComponentMetaOut:
    c = COMPONENTS[comp_id]
    return ComponentMetaOut(
        id=c.id,
        kind=c.kind,
        label=c.label,
        dal=c.dal,
        srs_refs=list(c.srs_refs),
        description_en=c.description_en,
        description_ar=c.description_ar,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/health", response_model=MdbHealth)
def health() -> MdbHealth:
    """Return MDB schema identification + counts."""
    return MdbHealth(
        schema_sha256=SCHEMA_SHA256,
        schema_version=SCHEMA_VERSION,
        parameter_count=len(PARAMETERS),
        command_count=len(COMMANDS),
        algorithm_count=len(ALGORITHMS),
        component_count=len(COMPONENTS),
    )


@router.get("/parameters", response_model=List[ParameterMetaOut])
def list_parameters(
    category: Optional[str] = Query(None, description="Filter by category (vehicle, propulsion, ...)."),
    dal: Optional[str] = Query(None, pattern="^[ABCD]$", description="Filter by DAL."),
) -> List[ParameterMetaOut]:
    """List parameters, optionally filtered by category and/or DAL."""
    out: List[ParameterMetaOut] = []
    for name in sorted(PARAMETERS.keys()):
        p = PARAMETERS[name]
        if category is not None and p.category != category:
            continue
        if dal is not None and p.dal != dal:
            continue
        out.append(_param_to_out(name))
    return out


@router.get("/parameter/{name}", response_model=ParameterMetaOut)
def get_parameter(name: str) -> ParameterMetaOut:
    """Return full metadata for one parameter."""
    if name not in PARAMETERS:
        raise HTTPException(status_code=404, detail=f"unknown MDB parameter: {name!r}")
    return _param_to_out(name)


@router.get("/categories", response_model=List[str])
def list_categories() -> List[str]:
    """Return the sorted set of category strings present in MDB parameters."""
    cats = {p.category for p in PARAMETERS.values() if p.category}
    return sorted(cats)


@router.get("/commands", response_model=List[CommandMetaOut])
def list_commands(
    dal: Optional[str] = Query(None, pattern="^[ABCD]$", description="Filter by DAL."),
) -> List[CommandMetaOut]:
    """List all MDB commands, optionally filtered by DAL."""
    out: List[CommandMetaOut] = []
    for name in sorted(COMMANDS.keys()):
        c = COMMANDS[name]
        if dal is not None and c.dal != dal:
            continue
        out.append(_cmd_to_out(name))
    return out


@router.get("/command/{name}", response_model=CommandMetaOut)
def get_command(name: str) -> CommandMetaOut:
    """Return full metadata for one command."""
    if name not in COMMANDS:
        raise HTTPException(status_code=404, detail=f"unknown MDB command: {name!r}")
    return _cmd_to_out(name)


@router.post("/validate", response_model=ValidateResponse)
def validate(req: ValidateRequest) -> ValidateResponse:
    """Validate a value against the MDB metadata for the named parameter.

    Returns ``ok=True`` and the parameter metadata on success; ``ok=False``
    with a human-readable ``detail`` on failure (404 for unknown name to
    distinguish lookup errors from value errors).
    """
    if req.name not in PARAMETERS:
        raise HTTPException(status_code=404, detail=f"unknown MDB parameter: {req.name!r}")
    try:
        validate_value(req.name, req.value)
    except MdbValidationError as exc:
        return ValidateResponse(ok=False, detail=str(exc), parameter=_param_to_out(req.name))
    return ValidateResponse(ok=True, parameter=_param_to_out(req.name))


@router.post("/validate_command", response_model=ValidateCommandResponse)
def validate_command_endpoint(req: ValidateCommandRequest) -> ValidateCommandResponse:
    """Validate command arguments against MDB metadata."""
    if req.name not in COMMANDS:
        raise HTTPException(status_code=404, detail=f"unknown MDB command: {req.name!r}")
    try:
        validate_command(req.name, req.args)
    except MdbValidationError as exc:
        return ValidateCommandResponse(ok=False, detail=str(exc), command=_cmd_to_out(req.name))
    return ValidateCommandResponse(ok=True, command=_cmd_to_out(req.name))


# ---------------------------------------------------------------------------
# R3.15.5 — Runtime telemetry validator surface (SR-MDB-014)
#
# Live-stream view over `telemetry_validator.get_validator()`. The
# validator itself sits in front of every WS / MCAP / /api/runs
# ingestion point (when wired); these endpoints expose the recent
# violation ring buffer + aggregate stats so the cockpit, tests, and
# DER can read the runtime hygiene state without touching internals.
# ---------------------------------------------------------------------------

class ViolationOut(BaseModel):
    """One rejected telemetry sample (post-alias resolution)."""
    model_config = ConfigDict(extra="forbid")
    ts_ns: int = Field(..., description="Server wall-clock at observation.")
    param: str = Field(..., description="MDB parameter name (post-alias).")
    source_field: str = Field(..., description="Original field name as it arrived.")
    value: Any = Field(..., description="Rejected value (JSON-serialisable).")
    reason: str = Field(..., description="Human-readable MdbValidationError text.")
    stream: str = Field(..., description="Caller-identified stream (ws / run / mcap).")


class ViolationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    violations: List[ViolationOut]
    total_in_buffer: int = Field(
        ..., description="Total ring-buffer occupancy (≤ buffer cap).",
    )


class ValidatorStatsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    samples_checked: int
    samples_skipped_no_mapping: int
    violations_total: int
    violations_per_stream: Dict[str, int]
    violations_per_param: Dict[str, int]
    violations_by_reason: Dict[str, int]


@router.get("/violations", response_model=ViolationListResponse)
def list_violations(
    limit: int = Query(
        100, ge=1, le=1024,
        description="Cap on number of violations returned (newest first).",
    ),
) -> ViolationListResponse:
    """Return the most-recent telemetry validation violations.

    Newest-first ordering so the cockpit can render a "what just
    broke" badge without paging. The ring buffer caps at ~1024 so
    a sustained burst does not exhaust memory.

    @req SR-MDB-014
    """
    from .telemetry_validator import get_validator
    validator = get_validator()
    recent = validator.recent_violations(limit=limit)
    return ViolationListResponse(
        violations=[
            ViolationOut(
                ts_ns=v.ts_ns,
                param=v.param,
                source_field=v.source_field,
                value=v.value,
                reason=v.reason,
                stream=v.stream,
            )
            for v in recent
        ],
        total_in_buffer=len(recent),
    )


@router.get("/violations/stats", response_model=ValidatorStatsOut)
def violations_stats() -> ValidatorStatsOut:
    """Aggregate counters for the cockpit dashboard.

    `violations_by_reason` bucket keys: `unknown_param`,
    `type_mismatch`, `out_of_range`. Operators use the breakdown
    to distinguish schema drift (unknown_param) from genuine
    out-of-envelope readings (out_of_range).

    @req SR-MDB-014
    """
    from .telemetry_validator import get_validator
    stats = get_validator().stats()
    return ValidatorStatsOut(
        samples_checked=stats.samples_checked,
        samples_skipped_no_mapping=stats.samples_skipped_no_mapping,
        violations_total=stats.violations_total,
        violations_per_stream=stats.violations_per_stream,
        violations_per_param=stats.violations_per_param,
        violations_by_reason=stats.violations_by_reason,
    )


# ---------------------------------------------------------------------------
# R3.15.6 — Algorithm catalog endpoints (replace algorithms_meta static dict)
# ---------------------------------------------------------------------------

@router.get("/algorithms", response_model=List[AlgorithmMetaOut])
def list_algorithms(
    kind: Optional[str] = Query(
        None,
        pattern="^(guidance|control|navigation|allocation)$",
        description="Filter by kind.",
    ),
    dal: Optional[str] = Query(None, pattern="^[ABCD]$", description="Filter by DAL."),
    availability: Optional[str] = Query(
        None,
        pattern="^(available|beta|experimental|deprecated)$",
        description="Filter by availability status.",
    ),
) -> List[AlgorithmMetaOut]:
    """List MDB algorithms, optionally filtered by kind / DAL / availability."""
    out: List[AlgorithmMetaOut] = []
    for algo_id in sorted(ALGORITHMS.keys()):
        a = ALGORITHMS[algo_id]
        if kind is not None and a.kind != kind:
            continue
        if dal is not None and a.dal != dal:
            continue
        if availability is not None and a.availability != availability:
            continue
        out.append(_algo_to_out(algo_id))
    return out


@router.get("/algorithm/{algo_id}", response_model=AlgorithmMetaOut)
def get_algorithm(algo_id: str) -> AlgorithmMetaOut:
    """Return full metadata for one algorithm by id."""
    if algo_id not in ALGORITHMS:
        raise HTTPException(status_code=404, detail=f"unknown MDB algorithm: {algo_id!r}")
    return _algo_to_out(algo_id)


# ---------------------------------------------------------------------------
# R3.15.7 — Component catalog endpoints (SR-MDB-008)
# ---------------------------------------------------------------------------

# Pinned for OpenAPI / 422 messages so future kinds added to MDB without
# touching the validator surface here.
_VALID_COMPONENT_KINDS_PATTERN = (
    "^(fc|imu|gps|baro|mag|pitot|seeker|servo|pyro|power|battery|comms|storage)$"
)


@router.get("/components", response_model=List[ComponentMetaOut])
def list_components(
    kind: Optional[str] = Query(
        None,
        pattern=_VALID_COMPONENT_KINDS_PATTERN,
        description="Filter by component kind.",
    ),
    dal: Optional[str] = Query(None, pattern="^[ABCD]$", description="Filter by DAL."),
) -> List[ComponentMetaOut]:
    """List MDB components, optionally filtered by kind / DAL."""
    out: List[ComponentMetaOut] = []
    for comp_id in sorted(COMPONENTS.keys()):
        c = COMPONENTS[comp_id]
        if kind is not None and c.kind != kind:
            continue
        if dal is not None and c.dal != dal:
            continue
        out.append(_component_to_out(comp_id))
    return out


@router.get("/component/{comp_id}", response_model=ComponentMetaOut)
def get_component(comp_id: str) -> ComponentMetaOut:
    """Return full metadata for one component by id."""
    if comp_id not in COMPONENTS:
        raise HTTPException(status_code=404, detail=f"unknown MDB component: {comp_id!r}")
    return _component_to_out(comp_id)
