"""Actuator Library — canonical registry of fin/TVC/RCS actuators.

Part of Phase 10 (Mission Contract). Loads the YAML registry, validates every
entry against a Pydantic schema, and exposes two REST endpoints:

* ``GET  /api/actuators/library``              — full registry
* ``POST /api/actuators/validate-reference``   — is ``ref_id`` in the library?

The registry is read once at import time and cached. Re-loading requires a
process restart; this matches the mission-contract discipline — an actuator's
measured parameters must never change mid-run without version bump.

@req SR-MIS-011 SR-HW-006
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List, Literal, Optional

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Pydantic schema — must be bit-identical to the YAML keys.
# ---------------------------------------------------------------------------

# Source: shared/schemas/enums/hardware.yaml via tools/enum_codegen.py.
from .enums.hardware_generated import ActuatorInterface as Interface  # noqa: E402


class ActuatorSpec(BaseModel):
    """One fully-measured actuator specification."""

    id: str = Field(..., min_length=3, max_length=64)
    name: str
    manufacturer: str
    interface: Interface
    protocol: str
    mass_g: float = Field(..., gt=0)
    dimensions_mm: tuple[float, float, float]
    voltage_v: float = Field(..., gt=0)
    torque_max_Nm: float = Field(..., gt=0)

    # Deflection limits
    delta_min_deg: float
    delta_max_deg: float
    rate_max_dps: float = Field(..., gt=0)

    # Dynamics model
    model_order: Literal[1, 2]
    tau_servo_s: float = Field(..., gt=0)
    wn_rad_s: float = Field(..., gt=0)
    zeta_wn: float = Field(..., gt=0)
    delay_steps: int = Field(..., ge=0, le=32)
    delay_buffer_size: int = Field(..., ge=0, le=64)

    # Encoder / backlash
    encoder_resolution_deg: float = Field(..., ge=0)
    backlash_deg: float = Field(..., ge=0)

    notes: Optional[str] = None

    @field_validator("delta_max_deg")
    @classmethod
    def _check_deflection_range(cls, v: float, info) -> float:
        min_deg = info.data.get("delta_min_deg")
        if min_deg is not None and v <= min_deg:
            raise ValueError(
                f"delta_max_deg ({v}) must be > delta_min_deg ({min_deg})"
            )
        return v


class ActuatorLibrary(BaseModel):
    """Top-level YAML document schema."""

    version: int = Field(..., ge=1)
    actuators: List[ActuatorSpec]

    @field_validator("actuators")
    @classmethod
    def _unique_ids(cls, v: List[ActuatorSpec]) -> List[ActuatorSpec]:
        seen: set[str] = set()
        for a in v:
            if a.id in seen:
                raise ValueError(f"duplicate actuator id: {a.id}")
            seen.add(a.id)
        return v


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def _default_library_path() -> Path:
    """Return the path to the bundled YAML registry."""
    return Path(__file__).parent / "actuator_library.yaml"


@lru_cache(maxsize=4)
def load_library(path: Optional[str] = None) -> ActuatorLibrary:
    """Parse and validate the library YAML. Cached per path.

    Raises ``FileNotFoundError`` if the file is missing and
    ``pydantic.ValidationError`` if the schema is violated.
    """
    yaml_path = Path(path) if path else _default_library_path()
    if not yaml_path.exists():
        raise FileNotFoundError(f"Actuator library not found: {yaml_path}")

    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    return ActuatorLibrary(**raw)


def get_actuator(actuator_id: str) -> Optional[ActuatorSpec]:
    """Return a single actuator by id, or ``None`` if unknown."""
    lib = load_library()
    for a in lib.actuators:
        if a.id == actuator_id:
            return a
    return None


def is_valid_reference(actuator_id: str) -> bool:
    """True iff ``actuator_id`` resolves to a library entry."""
    return get_actuator(actuator_id) is not None


# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/actuators", tags=["actuators"])


class LibraryResponse(BaseModel):
    version: int
    count: int
    actuators: List[ActuatorSpec]


class ValidateReferenceRequest(BaseModel):
    actuator_ref: str = Field(..., min_length=1)


class ValidateReferenceResponse(BaseModel):
    actuator_ref: str
    valid: bool
    resolved: Optional[ActuatorSpec] = None
    known_ids: List[str] = Field(default_factory=list)


@router.get("/library", response_model=LibraryResponse)
def get_library() -> LibraryResponse:
    """Return the full actuator registry."""
    try:
        lib = load_library()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return LibraryResponse(
        version=lib.version,
        count=len(lib.actuators),
        actuators=lib.actuators,
    )


@router.get("/library/{actuator_id}", response_model=ActuatorSpec)
def get_one(actuator_id: str) -> ActuatorSpec:
    """Return a single actuator spec by id, or 404."""
    spec = get_actuator(actuator_id)
    if spec is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown actuator id: {actuator_id}",
        )
    return spec


@router.post(
    "/validate-reference",
    response_model=ValidateReferenceResponse,
)
def validate_reference(req: ValidateReferenceRequest) -> ValidateReferenceResponse:
    """Check whether ``actuator_ref`` exists in the library.

    Used by Stage 1 (component picker) and Stage 6.4 (HW test page) to guard
    against dangling refs before a mission file is compiled.
    """
    spec = get_actuator(req.actuator_ref)
    if spec is not None:
        return ValidateReferenceResponse(
            actuator_ref=req.actuator_ref,
            valid=True,
            resolved=spec,
        )
    lib = load_library()
    return ValidateReferenceResponse(
        actuator_ref=req.actuator_ref,
        valid=False,
        resolved=None,
        known_ids=[a.id for a in lib.actuators],
    )
