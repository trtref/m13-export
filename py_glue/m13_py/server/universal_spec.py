"""J-R3.1.4 — UniversalSpec v2 schema + validate REST endpoints.

Two HTTP routes for the design-time UI to:

1. **GET ``/api/schema/v2``** — fetch the canonical JSON Schema document
   (``shared/schemas/universal_spec_v2.json``) so the client can render
   form fields, enums, and inline help without hard-coding shapes.

2. **POST ``/api/rockets/validate``** — submit any JSON body and receive
   either a ``valid: true`` envelope (with the post-derived spec) or a
   ``valid: false`` envelope with structured per-field errors. Mirrors
   the design-time UX of ``POST /api/template/validate``.

Backend-First (Rule #1)
-----------------------
The Vue layer never validates UniversalSpec on its own — it always asks
this endpoint. The endpoint is the single source of truth for what
"valid" means; if a check is added in ``schema_loader``, the UI picks it
up automatically without a redeploy.

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import schema_loader as sl
from .vehicle_taxonomy_generated import FAMILY_LAUNCHERS  # J-R7.63 Rule #18


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

class ValidationError(BaseModel):
    """One validation failure, structured for direct UI display."""
    path: str = Field(
        ..., description="Dotted JSON Pointer-style path or '<root>'."
    )
    message: str = Field(..., description="Human-readable explanation.")
    error_class: str = Field(
        ...,
        description=(
            "Specific schema_loader exception class — useful for UI to "
            "branch on (e.g. SchemaVersionError vs RcsError)."
        ),
    )


class ValidationResponse(BaseModel):
    """Outcome of POST /api/rockets/validate."""
    valid: bool
    error_count: int
    errors: List[ValidationError] = Field(default_factory=list)
    # On success, the post-derived (ref_area filled, mass rolled-up,
    # RCS unit-normalised) spec — handy so the client can re-render
    # without needing a second round trip.
    spec: Optional[dict] = None


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

schema_router = APIRouter(prefix="/api/schema", tags=["schema"])
rockets_validate_router = APIRouter(prefix="/api/rockets", tags=["rockets"])


@schema_router.get("/v2")
def get_universal_schema_v2() -> JSONResponse:
    """Return the JSON Schema 2020-12 document for UniversalSpec v2.0.

    Pinned to ``shared/schemas/universal_spec_v2.json`` (the strict
    pre-launcher grammar). For the v2.1 superset that introduced the
    10-archetype ``launch.launcher_type`` enum (J-R7.21.13), call
    ``/api/schema/v2_1_launcher`` instead.

    The schema is static within a release. We send a long ``Cache-Control``
    so dev tools and clients can cache it aggressively.
    """
    schema = sl.load_json_schema(path=sl._V2_SCHEMA_PATH)
    return JSONResponse(
        content=schema,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@schema_router.get("/v2_1_launcher")
def get_universal_schema_v2_1_launcher() -> JSONResponse:
    """Return the JSON Schema 2020-12 document for UniversalSpec v2.1.

    J-R7.21.14 — the v2.1 launcher minor revision. Backwards-compatible
    superset of v2.0 with two new optional fields under ``launch``:

      * ``launcher_type`` — canonical 10-archetype enum (free_body, rail,
        tube, soft_tube, canister_vls, silo, tel, tower, aircraft_pylon,
        aircraft_rail) mirroring the C++ ``JIHAD_REGISTER_LAUNCHER`` table.
      * ``launcher_config`` — per-archetype configuration bag forwarded
        verbatim to ``jihad_py.launchers.create()``.

    The wizard's Page 2.3 ``LauncherTypePicker`` (J-R7.21.15) consumes
    the enum to render the 10-card picker; the form generator consumes
    ``jihad_py.launchers.list()`` for the per-archetype field schema.
    """
    schema = sl.load_json_schema(path=sl._V2_1_SCHEMA_PATH)
    return JSONResponse(
        content=schema,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@rockets_validate_router.post("/validate", response_model=ValidationResponse)
async def validate_rocket_spec(request: Request) -> ValidationResponse:
    """Validate an arbitrary JSON body against UniversalSpec v2.

    The body is forwarded straight to ``schema_loader.validate_universal_spec_dict``;
    every check it performs (schema_version, JSON Schema, semantic rules,
    derived-field auto-fill) runs here. On success we echo the post-derived
    spec back so the client doesn't have to re-derive ``ref_area_m2`` etc.

    On failure we return ``200 OK`` with ``valid=false`` and a single
    structured error — schema_loader short-circuits at the first violation.
    HTTP 4xx/5xx is reserved for genuinely broken requests (bad JSON,
    timeout, …).
    """
    try:
        body: Any = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400, detail=f"request body is not valid JSON: {exc}"
        )

    if not isinstance(body, dict):
        return ValidationResponse(
            valid=False,
            error_count=1,
            errors=[
                ValidationError(
                    path="<root>",
                    message=(
                        f"request body must be a JSON object, got "
                        f"{type(body).__name__}"
                    ),
                    error_class="SchemaError",
                )
            ],
        )

    try:
        spec = sl.validate_universal_spec_dict(body, source="<request>")
    except sl.SchemaError as err:
        return ValidationResponse(
            valid=False,
            error_count=1,
            errors=[_format_schema_error(err)],
        )

    # J-R7.21.19 — Rule #18 Physics-Architecture Coupling.
    # After the static JSON Schema + semantic checks pass, run the
    # cross-field invariant: when both `launch.launcher_type` and
    # `meta.applicable_launcher_types` are present, the chosen
    # launcher MUST be in the rocket's declared compatibility list.
    # The schema_loader is happy with each field individually; this
    # guard catches operator-authored mismatches that would otherwise
    # surface only at simulation time.
    compat_err = _validate_launcher_compatibility(spec)
    if compat_err is not None:
        return ValidationResponse(
            valid=False, error_count=1, errors=[compat_err],
        )

    return ValidationResponse(
        valid=True, error_count=0, errors=[], spec=spec,
    )


def _validate_launcher_compatibility(spec: dict) -> Optional["ValidationError"]:
    """J-R7.21.19 — Rule #18 cross-field invariant check.

    Returns a structured :class:`ValidationError` when:

      * `launch.launcher_type` is present, AND
      * a non-empty applicable set is resolvable (explicit
        `meta.applicable_launcher_types`, else derived from `meta.family`
        via the taxonomy SSOT — J-R7.63), AND
      * the chosen `launcher_type` is NOT in the applicable set.

    Returns `None` when the launcher_type is absent, the family is unknown
    (no derivable set — permissive, legacy-safe), or the chosen archetype
    is in the set.

    The error path points at `launch.launcher_type` so the wizard's
    UI can highlight the field; the message names the rocket's
    applicable set so the operator can see the valid options
    without a second request.
    """
    launch = spec.get("launch") or {}
    meta = spec.get("meta") or {}
    chosen = launch.get("launcher_type")
    if not isinstance(chosen, str):
        return None
    # Resolve the applicable set: explicit per-vehicle override wins, else
    # derive from family (Rule #18 derive-from-family — same SSOT the API +
    # the run-path warning read, so all three surfaces agree).
    applicable = meta.get("applicable_launcher_types")
    if not (isinstance(applicable, list) and applicable):
        family = meta.get("family")
        applicable = (
            list(FAMILY_LAUNCHERS.get(family, ()))
            if isinstance(family, str)
            else []
        )
    if not applicable:
        return None  # unknown / missing family → permissive (legacy-safe)
    if chosen in applicable:
        return None
    return ValidationError(
        path="launch.launcher_type",
        message=(
            f"Rule #18 violation: launcher_type={chosen!r} is not applicable "
            f"to this rocket's family. Applicable launchers: {applicable!r}. "
            f"Pick a launcher from that list."
        ),
        error_class="LauncherCompatibilityError",
    )


# ---------------------------------------------------------------------------
# Error formatting
# ---------------------------------------------------------------------------

def _format_schema_error(err: sl.SchemaError) -> ValidationError:
    """Split a ``schema_loader`` error message into ``(path, message)``.

    Errors come back as ``"<source>: <field_path>: <reason>"``. We strip
    the ``<source>`` prefix (it's always ``<request>`` here) so the UI
    sees the field path it can highlight.
    """
    raw = str(err)
    # Strip the leading "<source>: " segment if present.
    parts = raw.split(": ", 2)
    if len(parts) == 3:
        _src, path, reason = parts
    elif len(parts) == 2:
        path, reason = parts
    else:
        path, reason = "<root>", raw
    return ValidationError(
        path=path or "<root>",
        message=reason,
        error_class=type(err).__name__,
    )


__all__ = [
    "schema_router",
    "rockets_validate_router",
    "ValidationError",
    "ValidationResponse",
]
