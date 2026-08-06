"""J-R7.21.16 — Launcher metadata + auto-sized-config HTTP surface.

This module closes G4 from the Page 2.3 deep inspection — the operator
could pick a launcher archetype but had **no UI control** over the
per-archetype ``launcher_config`` bag.  The C++ launcher registry
(``core_cpp/src/sim/launchers/launcher_registrations.cpp``) already
publishes a full JSON Schema per archetype via
``jihad_py.launchers.list() / .get_schema()``, and
``presets._derive_launcher_config_for_rocket`` already auto-sizes the
dimensional fields to a rocket's geometry (J-R7.21.21-F3 — the physics-
correctness half of G4).  The wizard had no way to read either signal.

This file exposes the two minimum endpoints the schema-driven wizard
form generator (``LauncherConfigForm.vue``) needs:

* ``GET  /api/launchers``                  — list every registered
  archetype (id + display_name + description + reference + DAL +
  availability + ``param_schema``).  Cached at module load because the
  registry is populated by static-init and is immutable for the lifetime
  of the FastAPI process.

* ``POST /api/launchers/{id}/derive``      — compute the auto-derived
  config a mission should capture for a given rocket length+diameter.
  This is the SAME helper (``presets._derive_launcher_config_for_rocket``)
  that ``presets._resolve_launcher_config`` calls server-side, so the UI
  starting values are byte-identical to the dimensions the simulator
  derives (Rule #23 — single source of truth, no parallel derivation logic
  in the UI). Page 2.3 persists the returned snapshot into the mission-owned
  ``launcher_config`` before allowing the workflow to continue.

Rule references
---------------
* **Rule #23** — the derive helper is in ``presets``; this endpoint is
  a thin HTTP shim.  No duplication of the dim-map / clamp logic.
* **Rule #36** (Output Provenance) — the response carries an explicit
  ``source: "auto_derived" | "operator_override"`` per field so the UI
  can render the Rule #34 ``<EstimateBadge>`` only on auto-derived
  values (the operator's manual entries are authoritative).
* **Rule #47** (UI Exposure / audience taxonomy) — the launcher
  ``param_schema`` defines the operator-facing knobs, so every numeric
  field in the schema is implicitly ``audience("operator")``; the
  registry comments document this.
* **Rule #14** — no new Pydantic fields cross a language boundary that
  do not already exist on both sides (the schema itself is forwarded
  verbatim as a ``Dict[str, Any]`` — its shape mirrors the C++ source).

@req SR-LAUNCH-UI-001 (Rule #16 runtime reach — closes the manual-form
     half of the G4 gap; the auto-size half closed in J-R7.21.21-F3).
@req SR-LAUNCH-REG-001 (registry exposure for the wizard form generator).
"""
from __future__ import annotations

import logging
import math
from functools import lru_cache
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

import m13_py

from ._aliasing import CamelAliasModel

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Router — sibling to /api/gnc/backends + /api/rockets/*
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/launchers", tags=["launchers"])


# ---------------------------------------------------------------------------
# Schemas — what the wizard form generator consumes
# ---------------------------------------------------------------------------


class LauncherEntry(CamelAliasModel):
    """One archetype entry as surfaced to the wizard form generator.

    Mirrors the per-archetype dict returned by
    ``jihad_py.launchers.list()`` (see
    ``py_glue/bindings/jihad_py_module.cpp::launcher_meta_to_list``) so
    the wizard never invents prose — every string here comes from
    ``JIHAD_REGISTER_LAUNCHER`` in
    ``core_cpp/src/sim/launchers/launcher_registrations.cpp``.

    The ``param_schema`` is a verbatim JSON Schema document: the wizard
    iterates its ``properties`` to render one ``<input type="number">``
    per knob, clamps to the ``minimum``/``maximum`` for the operator's
    typed values, and surfaces the per-field ``description`` as inline
    help.  The schema is the single source of truth for the operator
    knob set; the wizard cannot drift from it.
    """

    id: str = Field(
        ...,
        description=(
            "Canonical archetype id (matches the LaunchModeSpec.launcher_type "
            "Literal). Stable across releases."
        ),
    json_schema_extra={"audience": "operator"},
    )
    display_name: str = Field(
        ...,
        description="Human-readable name surfaced in the picker + form header.",
    json_schema_extra={"audience": "operator"},
    )
    description: str = Field(
        ...,
        description=(
            "Short technical summary — the prose mirrors the picker card "
            "hint + the BaseLauncherForm summary so the operator sees one "
            "voice."
        ),
    json_schema_extra={"audience": "operator"},
    )
    reference: str = Field(
        ...,
        description=(
            "Industry reference (NAVAIR 01-AIM9 §3.4, Carlucci §10.4, …) — "
            "lets the operator audit the model against the published baseline."
        ),
    json_schema_extra={"audience": "operator"},
    )
    dal: Literal["A", "B", "C", "D"] = Field(
        ...,
        description="Design Assurance Level per AGENTS.md §1.",
        json_schema_extra={"audience": "operator"},
    )
    availability: Literal[
        "available",
        "beta",
        "experimental",
        "deprecated",
        "unavailable",
    ] = Field(
        ...,
        description=(
            "Lifecycle status from the AlgorithmRegistry (mirrors the gnc "
            "backends list — same enum). 'unavailable' is rejected at "
            "registration time by the MDB schema, so it should never appear."
        ),
        json_schema_extra={"audience": "operator"},
    )
    required_capabilities: List[str] = Field(
        default_factory=list,
        description=(
            "Future hook — when the launcher has hard hardware requirements "
            "(e.g. 'tower' needs a hold-down release), they surface here. "
            "Empty for every founding archetype (J-R7.21.4..12)."
        ),
    json_schema_extra={"audience": "operator"},
    )
    applicable_phases: List[str] = Field(
        default_factory=list,
        description=(
            "Flight phases the launcher constrains (mostly 'boost' — the "
            "early phase before release). Empty for free_body (degenerate)."
        ),
    json_schema_extra={"audience": "operator"},
    )
    applicable_launch_modes: List[str] = Field(
        default_factory=list,
        description=(
            "J-LAUNCH-MODE-SSOT — launch modes (ground / air / ship) this "
            "archetype is physically valid in. SINGLE SOURCE OF TRUTH for the "
            "Stage 2.3 mode→archetype picker: the wizard reads this list from "
            "GET /api/launchers instead of hand-maintaining a parallel map "
            "(closes the drift hazard). Mirrors AlgorithmMetadata::"
            "applicable_launch_modes set in launcher_registrations.cpp — this "
            "model only reflects it, never defines it (Rule #23 + Rule #14)."
        ),
    json_schema_extra={"audience": "operator"},
    )
    param_schema: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Full JSON Schema for ``launcher_config``. The wizard's "
            "LauncherConfigForm renders one input per property in "
            "``properties``, clamps to its ``minimum``/``maximum``, and "
            "uses the ``description`` as inline help. Single source of "
            "truth: ``core_cpp/src/sim/launchers/launcher_registrations.cpp``."
        ),
    json_schema_extra={"audience": "operator"},
    )


class LauncherListResponse(CamelAliasModel):
    """``GET /api/launchers`` payload — a flat list, never paginated.

    The order mirrors the registration order in
    ``launcher_registrations.cpp`` (FreeBody → Rail → Tube → SoftTube →
    CanisterVLS → Silo → TEL → Tower → AircraftPylon → AircraftRail);
    the picker card grid relies on this ordering for a deterministic
    layout.
    """

    archetypes: List[LauncherEntry] = Field(
        ...,
        description="All 10 registered archetypes in registry order.",
    json_schema_extra={"audience": "operator"},
    )


class DerivedFieldEntry(CamelAliasModel):
    """One per-field auto-derived value the form uses as the placeholder.

    ``source`` is the Rule #36 provenance tag — the wizard renders an
    ``<EstimateBadge label="auto-sized">`` only when ``source ==
    "auto_derived"``.  An ``"operator_override"`` field is never emitted
    by this endpoint (this endpoint is the auto path), but the contract
    is documented here so the UI's per-field state can be one of the
    same two enums.
    """

    value: float = Field(
        ...,
        description=(
            "The auto-derived value, schema-clamped to the C++ "
            "[minimum, maximum] so a downstream "
            "``jihad_py.launchers.create()`` never raises."
        ),
    json_schema_extra={"audience": "operator"},
    )
    source: Literal["auto_derived"] = Field(
        "auto_derived",
        description=(
            "Provenance tag (Rule #36). Always 'auto_derived' on this "
            "endpoint; the wizard's local UI state may flip a field to "
            "'operator_override' when the operator types into it."
        ),
    json_schema_extra={"audience": "operator"},
    )


class LauncherDeriveRequest(CamelAliasModel):
    """``POST /api/launchers/{id}/derive`` body — the rocket geometry."""

    rocket_length_m: float = Field(
        ...,
        gt=0.0,
        le=200.0,
        description=(
            "Rocket reference length (m) — passed straight to "
            "``presets._derive_launcher_config_for_rocket``. Same envelope "
            "as ``PHYSICAL_ENVELOPE::vehicle-frame-length`` (Rule #32)."
        ),
    json_schema_extra={"audience": "operator"},
    )
    rocket_diameter_m: float = Field(
        ...,
        gt=0.0,
        le=10.0,
        description=(
            "Rocket body diameter (m) — same envelope as "
            "``PHYSICAL_ENVELOPE::vehicle-frame-diameter`` (Rule #32)."
        ),
    json_schema_extra={"audience": "operator"},
    )


class LauncherDeriveResponse(CamelAliasModel):
    """``POST /api/launchers/{id}/derive`` payload — one entry per field.

    ``fields`` is empty for archetypes without rocket-driven dimensions
    (``free_body``, ``aircraft_pylon``) — the UI then renders only the
    non-dimensional knobs (carrier velocity, friction coefficient, …)
    with no auto-derived placeholder.
    """

    launcher_type: str = Field(
        ...,
        description="Echoes the archetype id from the path parameter.",
    json_schema_extra={"audience": "operator"},
    )
    fields: Dict[str, DerivedFieldEntry] = Field(
        default_factory=dict,
        description=(
            "Map of ``launcher_config`` key → derived value. Mirrors the "
            "output of ``presets._derive_launcher_config_for_rocket``: "
            "only the dimensional fields are populated; non-dimensional "
            "fields stay at the C++ ``parse_config`` defaults."
        ),
    json_schema_extra={"audience": "operator"},
    )


# ---------------------------------------------------------------------------
# Cached registry snapshot — built once per process
# ---------------------------------------------------------------------------
#
# The C++ launcher_registry is populated at static-init and never
# mutates (Rule #20 determinism + Rule #24 plugin-first), so the
# Pydantic mirror is cached for the FastAPI process lifetime.  The
# ``param_schema`` payloads are 1-5 kB each (10 archetypes ≈ 30 kB
# total) so the memory cost is trivial vs. the per-request cost of
# walking ``json.loads`` over every schema.


@lru_cache(maxsize=1)
def _registry_snapshot() -> List[LauncherEntry]:
    """Snapshot the C++ launcher registry into validated Pydantic
    entries.

    Raises ``HTTPException(503)`` if ``jihad_py`` is not built (the
    bindings module is missing) — same fail-loud contract the
    algorithm-registry endpoint uses (Rule #13).
    """
    try:
        raw = m13_py.launchers.list()  # type: ignore[attr-defined]
    except AttributeError as exc:  # pragma: no cover - build failure path
        raise HTTPException(
            status_code=503,
            detail=(
                "launcher registry unavailable: jihad_py.launchers binding "
                "missing — rebuild py_glue/bindings/jihad_py_module.cpp."
            ),
        ) from exc

    entries: List[LauncherEntry] = []
    for item in raw:
        # ``item`` is a plain Python dict from
        # ``launcher_meta_to_list`` in the pybind module.
        entries.append(LauncherEntry.model_validate(item))
    return entries


def reset_registry_cache_for_tests() -> None:
    """Clear the lru_cache (used by tests that hot-swap fixtures)."""
    _registry_snapshot.cache_clear()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=LauncherListResponse)
def list_launchers() -> LauncherListResponse:
    """List every registered ``ILauncherModel`` archetype.

    Closes the wizard form generator's data dependency — the Vue
    component renders one card per entry, and one ``<input>`` per
    property in ``param_schema.properties``.
    """
    return LauncherListResponse(archetypes=_registry_snapshot())


@router.post("/{launcher_id}/derive", response_model=LauncherDeriveResponse)
def derive_launcher_config(
    launcher_id: str,
    body: LauncherDeriveRequest,
) -> LauncherDeriveResponse:
    """Auto-derive the per-field config the run pipeline would use.

    Rule #23 single source: this delegates to
    ``presets._derive_launcher_config_for_rocket`` — the same helper
    the run pipeline uses in ``_resolve_launcher_config`` — so the
    wizard placeholder values are byte-identical to what
    ``jihad_py.launchers.create()`` will receive when the operator
    leaves the form blank.

    Unknown ``launcher_id`` → HTTP 404 (Rule #13 fail-loud, mirrors the
    behaviour of ``jihad_py.launchers.create()`` for an unregistered
    id).  Non-finite or ≤ 0 dimensions → HTTP 422 via Pydantic's
    ``gt=0.0`` constraint (the C++ derive helper itself bails on
    non-finite input — Rule #12 — but Pydantic catches the case before
    we even call it).
    """
    # Lazy import to avoid a circular ``presets`` ↔ ``launchers`` cycle
    # at module load (``presets`` imports ``m13_py`` which pulls the
    # launchers binding; we only need the derive helper at request
    # time).  Same lazy-import pattern used across the server.
    from . import presets

    # Validate the id against the registry snapshot — fail-loud on
    # unknown ids so the operator gets a 404 instead of an empty
    # ``fields: {}`` that looks like "no rocket-driven dimensions".
    known_ids = {entry.id for entry in _registry_snapshot()}
    if launcher_id not in known_ids:
        raise HTTPException(
            status_code=404,
            detail={
                "message": f"unknown launcher_id '{launcher_id}'",
                "known": sorted(known_ids),
            },
        )

    # Defensive — the Pydantic constraint already enforces gt=0, but
    # ``_derive_launcher_config_for_rocket`` is the single source so we
    # let it decide what counts as "non-derivable" (it returns ``{}`` for
    # archetypes without rocket-driven dimensions, e.g. free_body).
    if not (math.isfinite(body.rocket_length_m) and math.isfinite(body.rocket_diameter_m)):
        raise HTTPException(
            status_code=422,
            detail="rocket_length_m and rocket_diameter_m must be finite",
        )

    derived = presets._derive_launcher_config_for_rocket(
        launcher_id,
        body.rocket_length_m,
        body.rocket_diameter_m,
    )

    return LauncherDeriveResponse(
        launcher_type=launcher_id,
        fields={
            name: DerivedFieldEntry(value=float(value), source="auto_derived")
            for name, value in derived.items()
        },
    )
