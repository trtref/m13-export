"""Sensor Library — canonical registry of IMU/baro/mag/GPS chips.

Part of J-R7.9.1 (Sensor Suite + Realism Mode). Sister to the Phase-10
``actuator_library`` module: loads ``sensor_library.yaml``, validates every
entry against a Pydantic schema, and exposes REST endpoints consumed by the
Stage 3.1 wizard (library mode chip picker) plus the noisy-truth simulator
backend (datasheet-driven sigmas).

Endpoints:

* ``GET  /api/sensors/library``                       — full registry
* ``GET  /api/sensors/library/{kind}/{id}``           — one chip
* ``POST /api/sensors/validate-reference``            — is ``chip_ref`` valid?

The registry is read once at import time and cached. Re-loading requires a
process restart; this matches the mission-contract discipline — a sensor
chip's measured parameters must never change mid-run without version bump.

The library kinds (imu, baro, mag, gps) mirror the chip slot kinds
in ``gnc_config.SensorsConfig``. Each chip's field set aligns with the
corresponding ``*Overrides`` model — but here all numeric fields are
**required** (a library entry is fully specified by definition).

@req SR-SNS-LIBRARY-001 (DAL B)
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from ._aliasing import StrictModel


# ---------------------------------------------------------------------------
# Pydantic schemas — field names must be bit-identical to the YAML keys.
# Each sigma field aligns with the matching ``*Overrides`` model in
# ``gnc_config.py`` (J-R7.9.1) but is required for a library entry.
# ---------------------------------------------------------------------------


class ImuSpec(StrictModel):
    """One fully-specified IMU chip (gyro + accelerometer)."""

    id: str = Field(..., min_length=2, max_length=64)
    name: str
    manufacturer: str
    kind: Literal["imu"]

    gyro_noise_density_dps_rthz: float = Field(..., gt=0)
    accel_noise_density_ug_rthz: float = Field(..., gt=0)
    # Allan-variance bias-instability floor, in degrees/hour.  It is not the
    # zero-rate offset in degrees/second; confusing them scales the simulated
    # DC gyro error by 3600.
    gyro_bias_stability_dph: float = Field(..., ge=0)
    accel_bias_stability_mg: float = Field(..., ge=0)
    gyro_dynamic_range_dps: float = Field(..., gt=0)
    accel_dynamic_range_g: float = Field(..., gt=0)
    bandwidth_hz: float = Field(..., gt=0)
    update_rate_hz: float = Field(..., gt=0)

    notes: Optional[str] = None


class BaroSpec(StrictModel):
    """One fully-specified barometer chip."""

    id: str = Field(..., min_length=2, max_length=64)
    name: str
    manufacturer: str
    kind: Literal["baro"]

    noise_rms_pa: float = Field(..., ge=0)
    bias_drift_pa_per_s: Optional[float] = Field(None, ge=0)
    update_rate_hz: float = Field(..., gt=0)

    notes: Optional[str] = None


class MagSpec(StrictModel):
    """One fully-specified magnetometer chip."""

    id: str = Field(..., min_length=2, max_length=64)
    name: str
    manufacturer: str
    kind: Literal["mag"]

    noise_rms_nt: float = Field(..., ge=0)
    bias_nt: Optional[float] = Field(None, ge=0)
    update_rate_hz: float = Field(..., gt=0)

    notes: Optional[str] = None


class GpsSpec(StrictModel):
    """One fully-specified GPS receiver."""

    id: str = Field(..., min_length=2, max_length=64)
    name: str
    manufacturer: str
    kind: Literal["gps"]

    pos_noise_m: float = Field(..., gt=0)
    vel_noise_mps: float = Field(..., gt=0)
    update_rate_hz: float = Field(..., gt=0)
    latency_ms: float = Field(..., ge=0)

    notes: Optional[str] = None


AnySpec = Union[ImuSpec, BaroSpec, MagSpec, GpsSpec]

# Mapping from sensor kind (matches ``SensorsConfig`` slot names) to the
# concrete Pydantic model that validates it.
_KIND_TO_MODEL: Dict[str, type[BaseModel]] = {
    "imu": ImuSpec,
    "baro": BaroSpec,
    "mag": MagSpec,
    "gps": GpsSpec,
}

VALID_KINDS: tuple[str, ...] = tuple(_KIND_TO_MODEL.keys())


class SensorLibrary(StrictModel):
    """Top-level YAML document schema.

    ``sensors`` is a dict keyed by sensor kind (``imu``/``baro``/...).
    Every kind in :data:`VALID_KINDS` must appear; each list may contain
    one or more entries with kind-unique ``id`` values.
    """

    version: int = Field(..., ge=1)
    sensors: Dict[
        str,
        List[AnySpec],
    ]

    @field_validator("sensors")
    @classmethod
    def _check_kinds_and_unique_ids(
        cls,
        v: Dict[str, List[AnySpec]],
    ) -> Dict[str, List[AnySpec]]:
        # All required kinds present.
        missing = set(VALID_KINDS) - set(v)
        if missing:
            raise ValueError(
                f"sensor_library is missing required kinds: {sorted(missing)}"
            )
        unknown = set(v) - set(VALID_KINDS)
        if unknown:
            raise ValueError(
                f"sensor_library has unknown kinds: {sorted(unknown)}"
            )
        # Per-kind uniqueness + kind-tag self-consistency.
        for kind, specs in v.items():
            seen: set[str] = set()
            for spec in specs:
                if spec.kind != kind:
                    raise ValueError(
                        f"spec id={spec.id!r} declared kind={spec.kind!r} "
                        f"under group {kind!r}"
                    )
                if spec.id in seen:
                    raise ValueError(
                        f"duplicate sensor id {spec.id!r} in kind {kind!r}"
                    )
                seen.add(spec.id)
        return v


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def _default_library_path() -> Path:
    """Return the path to the bundled YAML registry."""
    return Path(__file__).parent / "sensor_library.yaml"


@lru_cache(maxsize=4)
def load_library(path: Optional[str] = None) -> SensorLibrary:
    """Parse and validate the library YAML. Cached per path.

    Raises ``FileNotFoundError`` if the file is missing and
    ``pydantic.ValidationError`` if the schema is violated.
    """
    yaml_path = Path(path) if path else _default_library_path()
    if not yaml_path.exists():
        raise FileNotFoundError(f"Sensor library not found: {yaml_path}")

    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    return SensorLibrary(**raw)


def _get_by_id(kind: str, chip_id: str) -> Optional[AnySpec]:
    lib = load_library()
    for spec in lib.sensors.get(kind, []):
        if spec.id == chip_id:
            return spec
    return None


def get_imu(chip_id: str) -> Optional[ImuSpec]:
    """Return a single IMU spec by id, or ``None`` if unknown."""
    spec = _get_by_id("imu", chip_id)
    return spec if isinstance(spec, ImuSpec) else None


def get_baro(chip_id: str) -> Optional[BaroSpec]:
    """Return a single barometer spec by id, or ``None`` if unknown."""
    spec = _get_by_id("baro", chip_id)
    return spec if isinstance(spec, BaroSpec) else None


def get_mag(chip_id: str) -> Optional[MagSpec]:
    """Return a single magnetometer spec by id, or ``None`` if unknown."""
    spec = _get_by_id("mag", chip_id)
    return spec if isinstance(spec, MagSpec) else None


def get_gps(chip_id: str) -> Optional[GpsSpec]:
    """Return a single GPS spec by id, or ``None`` if unknown."""
    spec = _get_by_id("gps", chip_id)
    return spec if isinstance(spec, GpsSpec) else None


def get_chip(kind: str, chip_id: str) -> Optional[AnySpec]:
    """Dispatch helper — return a chip spec by (kind, id), or ``None``."""
    if kind not in _KIND_TO_MODEL:
        return None
    return _get_by_id(kind, chip_id)


def is_valid_reference(kind: str, chip_id: str) -> bool:
    """True iff ``(kind, chip_id)`` resolves to a library entry."""
    return get_chip(kind, chip_id) is not None


# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/sensors", tags=["sensors"])


class LibraryResponse(BaseModel):
    """Wire-level response for ``GET /api/sensors/library``."""

    version: int
    count: int
    sensors: Dict[str, List[AnySpec]]


class ValidateReferenceRequest(BaseModel):
    """Wire-level request for ``POST /api/sensors/validate-reference``."""

    kind: Literal["imu", "baro", "mag", "gps"]
    chip_ref: str = Field(..., min_length=1)


class ValidateReferenceResponse(BaseModel):
    """Wire-level response for ``POST /api/sensors/validate-reference``."""

    kind: str
    chip_ref: str
    valid: bool
    resolved: Optional[AnySpec] = None
    known_ids: List[str] = Field(default_factory=list)


@router.get("/library", response_model=LibraryResponse)
def get_library() -> LibraryResponse:
    """Return the full sensor registry, grouped by kind.

    @req SR-SNS-LIBRARY-001 (DAL B)
    """
    try:
        lib = load_library()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    total = sum(len(v) for v in lib.sensors.values())
    return LibraryResponse(
        version=lib.version,
        count=total,
        sensors=lib.sensors,
    )


@router.get("/library/{kind}/{chip_id}", response_model=AnySpec)
def get_one(kind: str, chip_id: str) -> AnySpec:
    """Return a single chip spec by (kind, id), or 404.

    @req SR-SNS-LIBRARY-001 (DAL B)
    """
    if kind not in _KIND_TO_MODEL:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Unknown sensor kind: {kind!r}. "
                f"Valid kinds: {sorted(VALID_KINDS)}"
            ),
        )
    spec = get_chip(kind, chip_id)
    if spec is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown sensor id for kind={kind!r}: {chip_id!r}",
        )
    return spec


@router.post(
    "/validate-reference",
    response_model=ValidateReferenceResponse,
)
def validate_reference(req: ValidateReferenceRequest) -> ValidateReferenceResponse:
    """Check whether ``(kind, chip_ref)`` exists in the library.

    Used by Stage 3.1 (sensor library picker) to guard against dangling
    refs before a mission file is compiled.

    @req SR-SNS-LIBRARY-001 (DAL B)
    """
    spec = get_chip(req.kind, req.chip_ref)
    if spec is not None:
        return ValidateReferenceResponse(
            kind=req.kind,
            chip_ref=req.chip_ref,
            valid=True,
            resolved=spec,
        )
    lib = load_library()
    known = [s.id for s in lib.sensors.get(req.kind, [])]
    return ValidateReferenceResponse(
        kind=req.kind,
        chip_ref=req.chip_ref,
        valid=False,
        resolved=None,
        known_ids=known,
    )
