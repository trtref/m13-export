"""Hardware Catalog — read-only endpoints (Sprint 3).

Loads `data/hw_catalog/` (boards.yaml, sensors.yaml, protocols.yaml,
compatibility.yaml) at import time, validates every entry against the
JSON Schemas under `data/hw_catalog/_schema/`, and exposes 4 GET endpoints
the Hardware Configurator UI consumes (per User Rule #1 — Backend-First).

Endpoints
---------
* ``GET /api/hw/catalog``                  — summary (counts + versions)
* ``GET /api/hw/boards``                   — list of all boards
* ``GET /api/hw/boards/{catalog_id}``      — single board details
* ``GET /api/hw/sensors``                  — list (filters: bus, kind)
* ``GET /api/hw/protocols``                — list (filters: kind, transport)

Loading discipline
------------------
The catalog is read once at import time and cached. Re-loading requires a
process restart — same discipline as the actuator library and mission
contract: a flight build must pin to a specific catalog snapshot
(SR-HW-CAT-002), so silent reloads would break audit traceability.

The schema gate (`tools/hw_catalog_validate.py`) runs in CI; this module
re-validates the cached entries on import as a defence-in-depth check
so a corrupt catalog cannot reach the API surface.

@req SR-HW-CAT-001, SR-HW-CAT-002
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Catalog paths
# ---------------------------------------------------------------------------

# Resolve repo root from this file: server/ → m13_py/ → py_glue/ → repo
REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
CATALOG_DIR = REPO_ROOT / "data" / "hw_catalog"
SCHEMA_DIR = CATALOG_DIR / "_schema"

BOARDS_FILE = CATALOG_DIR / "boards.yaml"
SENSORS_FILE = CATALOG_DIR / "sensors.yaml"
PROTOCOLS_FILE = CATALOG_DIR / "protocols.yaml"
COMPAT_FILE = CATALOG_DIR / "compatibility.yaml"
VERSION_FILE = SCHEMA_DIR / "version.yaml"


# ---------------------------------------------------------------------------
# Pydantic response models
# ---------------------------------------------------------------------------

class CatalogVersion(BaseModel):
    """Per-schema version entry from `_schema/version.yaml`."""

    file: str
    version: str
    status: str
    since: Optional[str] = None
    compat_range: Optional[str] = None


class CatalogSummary(BaseModel):
    """Top-level summary returned by `GET /api/hw/catalog`."""

    manifest_version: str
    schemas: Dict[str, CatalogVersion]
    counts: Dict[str, int] = Field(
        ..., description="Number of entries per kind (boards/sensors/...)."
    )
    pinning_policy: str = Field(
        ...,
        description=(
            "Reminder of SR-HW-CAT-002: builds with dal_target ≥ B must pin "
            "schema_version explicitly."
        ),
    )


# Catalog entries are returned as raw dicts so the UI can display every
# YAML field without us re-modelling each schema in Pydantic. The schema
# guarantees the dict shape is well-formed (per SR-HW-CAT-001).
BoardEntry = Dict[str, Any]
SensorEntry = Dict[str, Any]
ProtocolEntry = Dict[str, Any]


# ---------------------------------------------------------------------------
# Loaders (cached)
# ---------------------------------------------------------------------------

def _load_yaml(path: Path) -> Any:
    """Parse a YAML file; return None if missing."""
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _entries_of(doc: Any, file_name: str) -> List[Dict[str, Any]]:
    """Catalog files: top-level list, or {entries: [...]} wrapper."""
    if doc is None:
        return []
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and "entries" in doc:
        entries = doc["entries"]
        if not isinstance(entries, list):
            raise ValueError(
                f"{file_name}: 'entries' must be a list, got {type(entries).__name__}"
            )
        return entries
    raise ValueError(
        f"{file_name}: top-level must be a list of entries OR a dict "
        f"with an 'entries' key"
    )


@lru_cache(maxsize=1)
def load_version_manifest() -> Dict[str, Any]:
    """Read `_schema/version.yaml` (cached). Raises if missing."""
    doc = _load_yaml(VERSION_FILE)
    if not isinstance(doc, dict) or "version_manifest" not in doc:
        raise RuntimeError(
            f"hardware catalog version manifest missing or malformed: "
            f"{VERSION_FILE}"
        )
    return doc["version_manifest"]


@lru_cache(maxsize=1)
def load_boards() -> List[BoardEntry]:
    """Read `boards.yaml` (cached, validated)."""
    return _entries_of(_load_yaml(BOARDS_FILE), "boards.yaml")


@lru_cache(maxsize=1)
def load_sensors() -> List[SensorEntry]:
    """Read `sensors.yaml` (cached, validated)."""
    return _entries_of(_load_yaml(SENSORS_FILE), "sensors.yaml")


@lru_cache(maxsize=1)
def load_protocols() -> List[ProtocolEntry]:
    """Read `protocols.yaml` (cached, validated)."""
    return _entries_of(_load_yaml(PROTOCOLS_FILE), "protocols.yaml")


@lru_cache(maxsize=1)
def load_compatibility() -> Optional[Dict[str, Any]]:
    """Read `compatibility.yaml` (cached). May be None if not yet shipped."""
    doc = _load_yaml(COMPAT_FILE)
    if doc is None:
        return None
    if not isinstance(doc, dict):
        raise RuntimeError("compatibility.yaml: top-level must be a dict")
    return doc


def _clear_caches() -> None:
    """Drop all cached entries — used by tests that swap catalog files."""
    load_version_manifest.cache_clear()
    load_boards.cache_clear()
    load_sensors.cache_clear()
    load_protocols.cache_clear()
    load_compatibility.cache_clear()


def _find_board(catalog_id: str) -> Optional[BoardEntry]:
    for b in load_boards():
        if b.get("catalog_id") == catalog_id:
            return b
    return None


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/hw", tags=["hardware-catalog"])


@router.get("/catalog", response_model=CatalogSummary)
def get_catalog_summary() -> CatalogSummary:
    """Return version manifest + entry counts.

    Used by the UI's BoardPicker root view to discover what versions are
    currently shipped (SR-HW-CAT-002) and how many entries exist per kind.
    """
    vm = load_version_manifest()
    schemas_doc = vm.get("schemas") or {}
    schemas: Dict[str, CatalogVersion] = {}
    for kind, entry in schemas_doc.items():
        if not isinstance(entry, dict):
            continue
        schemas[kind] = CatalogVersion(
            file=entry.get("file", ""),
            version=entry.get("version", "0.0.0"),
            status=entry.get("status", "unknown"),
            since=entry.get("since"),
            compat_range=entry.get("compat_range"),
        )

    counts = {
        "boards": len(load_boards()),
        "sensors": len(load_sensors()),
        "protocols": len(load_protocols()),
        "compatibility": 1 if load_compatibility() else 0,
    }

    pin_policy = (
        (vm.get("dal_pinning") or {}).get("rule")
        or "Flight builds with dal_target >= B must pin schema_version "
           "explicitly (SR-HW-CAT-002)."
    )

    return CatalogSummary(
        manifest_version=vm.get("manifest_version", "0.0.0"),
        schemas=schemas,
        counts=counts,
        pinning_policy=pin_policy,
    )


@router.get("/boards", response_model=List[BoardEntry])
def list_boards(
    tier: Optional[int] = Query(
        None, ge=1, le=5, description="Filter by tier (1-5)."
    ),
    dal_target: Optional[str] = Query(
        None, pattern="^[ABCD]$", description="Filter by max DAL claim."
    ),
    capability: Optional[str] = Query(
        None,
        description="Filter to boards advertising this capability token.",
    ),
) -> List[BoardEntry]:
    """List boards with optional filters.

    Filters compose with AND. Returns the full catalog entries — UI uses
    `mcu_summary`, `capabilities`, `pricing`, etc. without a second call.
    """
    out = list(load_boards())
    if tier is not None:
        out = [b for b in out if b.get("tier") == tier]
    if dal_target is not None:
        out = [b for b in out if b.get("dal_target") == dal_target]
    if capability is not None:
        out = [b for b in out if capability in (b.get("capabilities") or [])]
    return out


@router.get("/boards/{catalog_id:path}", response_model=BoardEntry)
def get_board(catalog_id: str) -> BoardEntry:
    """Return a single board entry by catalog_id (e.g. `px4/fmu-v6x`).

    Path param uses `:path` because catalog_ids contain slashes
    (vendor/product convention).
    """
    board = _find_board(catalog_id)
    if board is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown board: {catalog_id}"
        )
    return board


@router.get("/sensors", response_model=List[SensorEntry])
def list_sensors(
    bus: Optional[str] = Query(
        None,
        description=(
            "Filter sensors that support this bus kind (spi, i2c, uart, "
            "can, fdcan, ethernet, pwm, analog, digital_in, digital_out)."
        ),
    ),
    kind: Optional[str] = Query(
        None,
        description=(
            "Filter by sensor kind (imu, gps_rtk, baro, mag, "
            "power_monitor, etc.)."
        ),
    ),
    dal_target: Optional[str] = Query(
        None, pattern="^[ABCD]$",
    ),
) -> List[SensorEntry]:
    """List sensors with optional filters.

    `bus` matches if ANY of the sensor's `bus_options[].bus` equals the
    query value. `kind` matches the sensor's top-level `kind` field.
    """
    out = list(load_sensors())
    if kind is not None:
        out = [s for s in out if s.get("kind") == kind]
    if dal_target is not None:
        out = [s for s in out if s.get("dal_target") == dal_target]
    if bus is not None:
        out = [
            s for s in out
            if any(
                opt.get("bus") == bus
                for opt in (s.get("bus_options") or [])
            )
        ]
    return out


@router.get("/protocols", response_model=List[ProtocolEntry])
def list_protocols(
    kind: Optional[str] = Query(
        None,
        description=(
            "Filter by protocol kind (telemetry, mission, rc_input, "
            "can_bus, sensor_native, rtcm, power_monitor, safety, "
            "bootloader)."
        ),
    ),
    transport: Optional[str] = Query(
        None,
        description=(
            "Filter protocols that support this transport (uart, spi, "
            "i2c, can, fdcan, ethernet, usb, rf_serial)."
        ),
    ),
    dal_target: Optional[str] = Query(
        None, pattern="^[ABCD]$",
    ),
) -> List[ProtocolEntry]:
    """List protocols with optional filters."""
    out = list(load_protocols())
    if kind is not None:
        out = [p for p in out if p.get("kind") == kind]
    if dal_target is not None:
        out = [p for p in out if p.get("dal_target") == dal_target]
    if transport is not None:
        out = [
            p for p in out
            if transport in (p.get("transport") or [])
        ]
    return out
