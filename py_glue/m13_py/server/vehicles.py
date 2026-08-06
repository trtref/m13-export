"""Phase 10.5 J-10.5.1 — Vehicle drafts persistence + sign-off.

Stage 1 of the wizard authors a ``vehicle.yaml`` artifact across nine pages.
Until this module landed, that draft lived **only** in the browser's
``localStorage`` — opening another browser, sharing with a teammate, or
recovering from a crash all wiped the work.  The :class:`ApprovalGate` on
Page 1.9 was therefore signing a hash of an artifact the backend had never
seen, which is a Backend-First Discipline violation
(`/home/yoga/FULL/m13/.windsurfrules`).

This router brings the draft into the server's source-of-truth:

  * ``POST   /api/vehicles``                — create a fresh record + draft
  * ``POST   /api/vehicles/fork``           — create a lineage-tracked variant
  * ``GET    /api/vehicles``                — list (optional filters)
  * ``GET    /api/vehicles/{id}``           — fetch by id
  * ``PATCH  /api/vehicles/{id}/draft``     — partial merge into the draft
  * ``POST   /api/vehicles/{id}/sign``      — finalize + freeze

Storage is SQLite-backed with an in-memory cache. The cache is reloaded on
startup so signed records survive process restarts and the UI can rebuild
state deterministically from disk.

@req SR-PERSIST-001 (DAL C) — Vehicle draft authoring + recovery.
@req SR-PERSIST-002 (DAL C) — Sign-off freezes the draft + records an
                              auditable hash.
"""
from __future__ import annotations

import logging
import hashlib
import json
import math
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import (
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from . import audit
from . import catalog_integrity
from . import _hash_stability  # J-R7.RULE78.1 — Hash Stability Under Schema Evolution
from . import _record_durability  # J-R7.RULE66.WIDER-SWEEP — D-MIS-6 closure mirror
from . import physical_validation
from ._aliasing import CamelAliasModel as _AliasModel, normalize_patch_keys
from ._audience import audience
from ._mass_semantics import (
    COMPONENT_STACK,
    CONFIGURATION_SNAPSHOTS,
    normalize_stage_mass_semantics,
    resolve_full_cg_x,
)
from .auth import current_user, require_role
from .high_mach_policy import DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
from m13_py.csv_table import CsvTableFormatError, read_csv_path

# ---------------------------------------------------------------------------
# Sub-types — mirror ``web/src/types/vehicle.ts`` 1:1.
# ---------------------------------------------------------------------------

# All vehicle enums come from canonical YAML sources via codegen.
# See SR-DSN-ENUMS-001..003 (generic) + SR-DSN-TAXONOMY-001..003 (vehicle.family).

# VehicleFamily and MissionClass — special taxonomy with display groups.
# Source: shared/schemas/vehicle_taxonomy.yaml via tools/taxonomy_codegen.py.
from .vehicle_taxonomy_generated import (  # noqa: E402
    CANONICAL_FAMILIES,
    CanonicalFamily as VehicleFamily,
    MissionClass,
)

# Plain enums — source: shared/schemas/enums/vehicle.yaml via tools/enum_codegen.py.
# FrameMaterial enum was REMOVED 2026-05-12 — vaporware cleanup, no consumer
# in the simulator (aero/mass/thermal/structural) actually read it.
from .enums.vehicle_generated import (  # noqa: E402
    AeroPreset,
    FinConfig,
    VehicleSource,
)

# J-R7.8.5 — Nested-blob drift closure (Rule #14).
#
# Pre-J-R7.8.5 the wizard's `/api/vehicles` endpoint accepted three
# nested blobs as `Dict[str, Any]`:
#   * `StageSpec.canard_geom`  — 6 numeric canard panel dimensions
#   * `StageSpec.propulsion`   — composer-side propulsion (5 kinds)
#   * `VehicleDraft.seeker_config` — full SeekerOverride spec
# Pydantic silently accepted anything (gibberish strings in a number
# field, wrong field names, completely fabricated objects) because the
# inner shape was unvalidated. The persistence wire `/api/vehicles` was
# still wide open — a malformed draft could be saved, listed, signed,
# and propagated to other operators before any consumer noticed.
#
# Now the three blobs reuse their canonical Pydantic models from the
# run-wire side. Field naming stays snake_case (Pydantic native) inside
# the nested model and camelCase via `_AliasModel` aliases on the
# parent. The TS wire shape is unchanged — the wizard already sends
# `canardGeom`, `propulsion`, `seekerConfig` with the same inner
# fields. The change is purely tightening Pydantic validation on the
# persistence boundary so 422s surface immediately instead of leaking
# bad data downstream.
#
# @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #14 nested-blob closure
from .schemas import CanardGeomSpec, SeekerOverride, WingSetSpec  # noqa: E402
from .propulsion_preview import (  # noqa: E402
    SolidStageInput,
    StagePreviewInput,
    _preview_from_points,
)
from .enums.vehicle_generated import (  # noqa: E402
    STAGE_ROLES,
    STAGE_SEPARATION_MODES,
    StageRole,
    StageSeparationMode,
)


class FrameSpec(_AliasModel):
    # Bounds match docs/system/PHYSICAL_ENVELOPE.yaml::{vehicle-frame-length,
    # vehicle-frame-diameter, vehicle-frame-wall-thickness}. J-R7.31.11
    # (Page 1.2 Gap C closure, 2026-05-24) tightened the lower bound from
    # ``gt=0.0`` to ``ge=<registry-min>`` so the save path matches the run
    # path (schemas.py::GeometryOverride) and the Vue clamp. Without this
    # symmetry, a wizard save could persist a 1 mm body length that the
    # /api/runs path would later reject — silent drift between layers.
    # @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #32 + Rule #14 bound-parity
    length_m: float = Field(..., ge=0.1, le=50.0, **audience("operator"))
    diameter_m: float = Field(..., ge=0.01, le=5.0, **audience("operator"))
    fineness_ratio: float = Field(..., ge=0.0, **audience("operator"))
    wall_thickness_mm: float = Field(..., ge=0.1, le=50.0, **audience("operator"))
    # WING_LIFTING_SURFACE_MODELING_PLAN.md — optional fixed lifting surface
    # authored on Page 1.2. Geometry means replace; None + no tombstone keeps
    # the legacy catalog-inheritance meaning. The nested WingSetSpec is pure
    # snake_case (mirrors vehicle.ts::WingSetSpec, Rule #14); the field itself
    # aliases to camelCase `wingSet` via the _AliasModel generator.
    wing_set: Optional[WingSetSpec] = Field(None, **audience("operator"))
    # Explicit deletion tombstone. ``None`` preserves historical drafts where
    # an absent wing meant "inherit the catalog"; True is written only when
    # the operator actively removes an inherited/authored wing. Literal True
    # prevents a second false-like spelling from becoming another state.
    wing_removed: Optional[Literal[True]] = Field(
        None,
        **audience("operator"),
    )

    # J-R7.RULE74.1 — Rule #74 (Cross-Field Invariant Discipline) — SG-10
    # closure. Per-quantity bounds (above) ensure each scalar is in its
    # envelope; this validator ensures the RELATIONSHIP between two of
    # them is physical. Closes the structural_model.cpp:73 off-by-one
    # (``wall_thickness_m > tube_outer_radius_m`` admitted equality).
    # See docs/system/CROSS_FIELD_INVARIANTS.yaml::wall_under_radius.
    # @req SR-DSN-CROSS-FIELD-INVARIANT-001 Rule #74
    @model_validator(mode="after")
    def _validate_cross_field_invariants(self) -> "FrameSpec":
        from ._invariants import collect_violations, wall_under_radius, wing_aspect_ratio_bounded
        if self.wing_removed is True and self.wing_set is not None:
            raise ValueError(
                "wing_removed=true and wing_set geometry are mutually exclusive"
            )
        checks: list[tuple[str, bool, str]] = [
            (
                "wall_under_radius",
                wall_under_radius(self.wall_thickness_mm, self.diameter_m),
                (
                    f"wall_thickness_mm={self.wall_thickness_mm} mm leaves "
                    f"no inner cavity for diameter_m={self.diameter_m} m "
                    f"(radius={self.diameter_m/2*1000:.1f} mm); wall must "
                    f"be strictly less than radius."
                ),
            ),
        ]
        # J-R7.RULE74.2 — Invariant #12: wing span ≤ K × diameter.
        if self.wing_set is not None:
            checks.append((
                "wing_aspect_ratio_bounded",
                wing_aspect_ratio_bounded(self.wing_set.span_m, self.diameter_m),
                (
                    f"wing span_m={self.wing_set.span_m} exceeds "
                    f"30× diameter_m={self.diameter_m} — structurally "
                    f"absurd; check units or wing geometry."
                ),
            ))
        violations = collect_violations(checks)
        if violations:
            raise ValueError("; ".join(violations))
        return self


class SeparationDeviceSpec(_AliasModel):
    enabled: bool = Field(True, **audience("operator"))
    thruster_count: int = Field(..., ge=1, le=32, **audience("operator"))
    force_per_thruster_n: float = Field(
        ..., gt=0.0, le=1_000_000.0, **audience("operator")
    )
    duration_s: float = Field(..., gt=0.0, le=1.0, **audience("operator"))
    axial_cant_deg: float = Field(0.0, ge=0.0, le=45.0, **audience("operator"))
    ring_station_from_nose_m: float = Field(
        ..., ge=0.0, le=50.0, **audience("operator")
    )
    ring_radius_m: float = Field(..., gt=0.0, le=5.0, **audience("operator"))
    clocking_offset_deg: float = Field(
        0.0, ge=-360.0, le=360.0, **audience("operator")
    )


class StageSpec(_AliasModel):
    index: int = Field(..., ge=1, le=8, **audience("operator"))
    name: str = Field(..., min_length=1, max_length=64, **audience("operator"))
    # J-R7.31.24 (2026-05-25) — Removed `motor_ref_id`. The field was UI
    # vaporware: it travelled from the wizard input → signed YAML, but
    # NO consumer in the run pipeline read it (StageOverrideSpec did not
    # carry it, presets.py never queried it, C++ has no motor registry).
    # The promised "Picker arrives in 5b.4 (Components)" had no entry in
    # PENDING_PLAN.md and no motor catalog under web/public/data/motors/.
    # The real motor source of truth is StageSpec.propulsion (full kind
    # + sub-spec via PropulsionComposerPane) and the catalog's per-rocket
    # thrust_curve.csv. Rule #1 + Rule #15 + Rule #16 closure.
    fin_config: FinConfig = Field("X", **audience("operator"))
    fin_count: int = Field(..., ge=2, le=8, **audience("operator"))
    # GAPS §1.3 — fin location (tail / canard / both). The wizard authors
    # this on Page 1.3; draftToSpec.ts honours it when emitting RocketSpec.
    fin_location: Optional[Literal["tail", "canard", "both"]] = Field("tail", **audience("operator"))
    # Stable identity of one physical fin set across configuration snapshots.
    # The location may change with the reference body (canard on the intact
    # vehicle, tail on the separated warhead) without creating duplicate fins.
    fin_set_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_-]*$",
        **audience("operator"),
    )
    separation_device: Optional[SeparationDeviceSpec] = Field(
        None, **audience("operator")
    )
    # GAPS §5.1 — canard geometry, only populated when fin_location includes
    # a forward control surface. J-R7.8.5: tightened from `Dict[str, Any]`
    # passthrough to the canonical `CanardGeomSpec` model so the
    # `/api/vehicles` boundary 422s on malformed inner shape (out-of-range
    # `sweep_deg`, missing required field, wrong type). The TS wire shape
    # is unchanged — `vehicle.ts::CanardGeomSpec` already uses pure
    # snake_case after J-R7.8.4. @req SR-DSN-VEHICLE-SCHEMA-PARITY-001
    canard_geom: Optional[CanardGeomSpec] = Field(None, **audience("operator"))
    # J-R3.7.4 — Composer-side propulsion override (kind + masses + sub-spec).
    # When non-null + kind != 'solid', useSimStore forwards it as
    # RunRequest.propulsion_override. J-R7.8.5: tightened from
    # `Dict[str, Any]` passthrough to the canonical `StagePreviewInput`
    # model (the same model `/api/propulsion/preview` validates) so the
    # `/api/vehicles` boundary 422s on malformed kind, bad isp_s, missing
    # required field, etc. @req SR-DSN-VEHICLE-SCHEMA-PARITY-001
    propulsion: Optional[StagePreviewInput] = Field(None, **audience("operator"))
    # J-R7.11.1 — Multi-stage Schema v3 extensions (Phase B).
    #
    # `role` + `separation_mode` are enums codegen'd from
    # shared/schemas/enums/vehicle.yaml. Default `None` so legacy
    # drafts round-trip unchanged: the C++ runtime falls back to the
    # implicit per-position behaviour (booster → boost role, second
    # stage → sustain role, etc.) when these fields are unset.
    #
    # @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-MULTISTAGE-SEPARATION-001
    role: Optional[StageRole] = Field(None, **audience("operator"))
    separation_mode: Optional[StageSeparationMode] = Field(None, **audience("operator"))
    # ── J-R7.11.4 Phase E — Per-stage authoring blobs ──────────────
    #
    # Mirror of `StageSpec.{massProperties,aerodynamics,thermal}` on
    # the TS side (Rule #14 schema parity). All three default to None
    # so single-stage drafts and pre-Phase-E rockets round-trip
    # bit-exact through `/api/vehicles`. When non-null AND the draft
    # has 2+ stages, the runtime uses these blobs in preference to
    # the rocket-level `VehicleDraft.{mass_properties,aerodynamics,
    # thermal}` fields. The forward-references resolve at module
    # bottom — `_MassAnchor` / `MassPropertiesSpec` / `AerodynamicsSpec`
    # / `ThermalSpec` are declared a few lines below.
    #
    # @req SR-DSN-MULTISTAGE-MASS-001 SR-DSN-MULTISTAGE-AERO-001
    #      SR-DSN-MULTISTAGE-THERMAL-001
    mass_properties: Optional["MassPropertiesSpec"] = Field(None, **audience("operator"))
    aerodynamics: Optional["AerodynamicsSpec"] = Field(None, **audience("operator"))
    thermal: Optional["ThermalSpec"] = Field(None, **audience("operator"))
    # Per-stage body length (metres). When null, draftToSpec.ts derives
    # the split from propulsion mass proportions. When set, the authored
    # value is used verbatim for the 3D preview and the stage_geometries
    # emitted to the renderer. Mirror of TS StageSpec.length_m (Rule #14).
    #
    # Bound parity: lower bound matches the registry entry
    # `docs/system/PHYSICAL_ENVELOPE.yaml::vehicle-stage-axial-length`
    # (``ge=0.05``). Upper bound stays at 50 m (the wider rocket-level
    # ceiling) on purpose — the save path accepts authored drafts that the
    # runtime path (schemas.py::StageOverrideSpec, ``le=30``) cannot yet
    # simulate, so the operator can persist work-in-progress without
    # losing data. Runtime rejection at run-time is the right escalation
    # point, not save-time. J-R7.31.11 (Page 1.2 Gap C closure).
    # @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #32 + Rule #14
    length_m: Optional[float] = Field(None, ge=0.05, le=50.0, **audience("operator"))

class _MassAnchor(_AliasModel):
    mass_kg: float = Field(..., gt=0.0, **audience("operator"))
    cg_x_m: float = Field(..., ge=0.0, **audience("operator"))
    inertia_kgm2: Tuple[float, float, float] = Field(..., **audience("operator"))

    @field_validator("inertia_kgm2")
    @classmethod
    def _positive_inertia(cls, v: Tuple[float, float, float]) -> Tuple[float, float, float]:
        if any(c <= 0.0 for c in v):
            raise ValueError("inertia components must be > 0")
        return v

    # J-R7.RULE74.2 — Invariant #8: inertia condition number bounded.
    @model_validator(mode="after")
    def _validate_inertia_condition(self) -> "_MassAnchor":
        from ._invariants import inertia_condition_number_bounded
        if not inertia_condition_number_bounded(self.inertia_kgm2):
            raise ValueError(
                f"inertia_kgm2={self.inertia_kgm2} condition number "
                f"(max/min) exceeds 1e8 — EKF matrix inversion will be "
                f"numerically unstable. Check units or inertia values."
            )
        return self


class MassPropertiesSpec(_AliasModel):
    wet: _MassAnchor = Field(..., **audience("operator"))
    dry: _MassAnchor = Field(..., **audience("operator"))

    @model_validator(mode="after")
    def _dry_lighter_than_wet(self) -> "MassPropertiesSpec":
        if self.dry.mass_kg > self.wet.mass_kg:
            raise ValueError(
                f"dry mass ({self.dry.mass_kg} kg) cannot exceed wet mass "
                f"({self.wet.mass_kg} kg)"
            )
        return self

class AerodynamicsSpec(_AliasModel):
    preset: AeroPreset = Field(..., **audience("operator"))
    csv_filename: Optional[str] = Field(None, max_length=256, **audience("operator"))
    ca_multiplier: float = Field(1.0, ge=0.1, le=10.0, **audience("operator"))
    # Aerodynamic coefficient reference diameter (D_body), intentionally
    # independent from geometry.diameter_m.  Catalog stages default it to
    # their physical diameter, while calibrated decks such as the separated
    # Raj warhead may author a different reference scale.
    reference_diameter_m: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        **audience("operator"),
    )
    # Explicit operator override only.  Catalog/default reference-area truth
    # remains stage-scoped in AeroStatus until the operator changes it, which
    # preserves no-edit catalog fork identity (Rule #117).
    reference_area_m2: Optional[float] = Field(
        None,
        gt=0.0,
        le=100.0,
        **audience("operator"),
    )
    sideslip_angle_policy: Literal[
        "three_dimensional_velocity", "axial_yaw_plane"
    ] = Field(
        "three_dimensional_velocity",
        description=(
            "Aerodynamic sideslip beta reduction model. "
            "three_dimensional_velocity uses sqrt(u^2+w^2); "
            "axial_yaw_plane uses the independent axial/yaw plane atan2(v,u)."
        ),
        **audience("operator"),
    )
    ca_angle_policy: Literal["total_angle", "pitch_plane_alpha"] = Field(
        "total_angle",
        description=(
            "Angle used to query CA tables. total_angle uses the combined "
            "angle of attack; pitch_plane_alpha preserves source decks whose "
            "axial drag was reduced only in the pitch plane."
        ),
        **audience("operator"),
    )
    # J-AER-OVR — Parsed CSV grid from the Page 1.7 upload. Free-form dict
    # here; the wire-level shape is owned by AeroOverrideRequest in
    # schemas.py. The presence of this object (not the preset field) is
    # what makes RunRequest.aero_override non-null on the next run.
    csv_grid: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    # J-AERO-TABLE-AUTHORING (2026-06-29) — secondary aero tables authored
    # in Page 1.5 (damping / roll / CA-3D / fin-deflection). Stored on the
    # draft so scenarios and vehicle variants preserve the operator's rows.
    # RunRequest.AeroTableOverrideSpec owns the strict table validation and
    # runtime wiring; this persist-side shape is passthrough to avoid a
    # duplicate schema that could drift.
    aero_table_overrides: Optional[List[Dict[str, Any]]] = Field(
        None,
        **audience("operator"),
    )
    # Rule #113 — persisted companion for the operator-visible derivative
    # rate basis used by damping tables. The alias generator exposes this as
    # ``dampingUnits`` to match ``web/src/types/vehicle.ts``; old drafts that
    # predate the field retain the historical per-radian interpretation.
    damping_units: Literal["per_radian", "per_degree"] = Field(
        "per_radian",
        **audience("operator"),
    )
    # R3.8.7 — High-Mach Newtonian correction (defaults match RunRequest).
    # J-HMA-AUTO (root-cause fix) — default True so a vehicle flown past its
    # aero-table Mach ceiling applies the modified-Newtonian correction instead
    # of silently edge-clamping (no-op below the ceiling).
    enable_high_mach_corrections: bool = Field(
        DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
        **audience("operator"),
    )
    high_mach_cone_half_angle_deg: float = Field(12.0, ge=2.0, le=45.0, **audience("operator"))
    # R3.8.9 — Stabilization mode + spin physics. Defaults match RunRequest.
    stabilization_mode: Literal["fin", "spin", "tvc", "rcs"] = Field("fin", **audience("operator"))
    initial_spin_rate_rad_s: float = Field(0.0, ge=0.0, le=3000.0, **audience("operator"))
    spin_body_diameter_m: float = Field(0.127, gt=0.0, le=2.0, **audience("operator"))
    spin_magnus_coefficient: float = Field(
        0.30, ge=0.0, le=1.0,
        description=(
            "Spin-induced lateral force coupling coefficient (dimensionless). "
            "Consumer: core_cpp/src/dynamics/spin_stabilization.cpp + "
            "py_glue/tests/test_spin_toggle_e2e.py. Not surfaced in the "
            "Page 1.7 wizard primary tuning — operators select the spin-"
            "stabilization mode and spin rate; the coupling coefficient is "
            "a CFD/wind-tunnel-derived parameter that researchers may sweep "
            "via direct catalog edits or RunRequest.aerodynamics overrides "
            "during sensitivity studies."
        ),
        **audience("expert"),
    )
    spin_rolling_damping_coefficient: float = Field(
        -0.001, ge=-1.0, le=0.0,
        description=(
            "Rolling-damping derivative Clp (dimensionless, ≤ 0). "
            "Consumer: core_cpp/src/dynamics/spin_stabilization.cpp + "
            "py_glue/tests/test_spin_toggle_e2e.py. Damping derivatives "
            "belong to the CFD/wind-tunnel data column and are not part "
            "of the operator's Page 1.7 surface; exposed for advanced "
            "sensitivity sweeps and catalog editing only."
        ),
        **audience("expert"),
    )


class ThermalSpec(_AliasModel):
    """Thermal protection (TPS) spec — authored on Page 1.8.

    J-R7.31.36 — Pruned to the 4 ablation fields that actually wire
    end-to-end through ``RunRequest``. The historical ``ThermalLimit``
    class + ``limits[]`` list + ``enable_soak_model`` boolean were
    deleted as silent vaporware (Rule #16 / #13 closure): the C++
    ``ThermalModel`` lumped-mass network exists
    (``core_cpp/src/dynamics/thermal_model.cpp``) but was never reached
    via the run pipeline, so the wizard was promising Stage 4 breach
    detection that did not happen. Component thermal envelope check is
    tracked as a deferred feature
    (``MOCK_DEBT::thermal-envelope-check-deferred``).
    """
    # R3.8.8 — TPS ablation toggle + material + geometry. Defaults match
    # RunRequest so legacy drafts stay bit-exact.
    enable_ablation: bool = Field(False, **audience("operator"))
    ablation_material: Literal[
        "carbon-carbon", "pica", "silica-phenolic", "cork"
    ] = Field("carbon-carbon", **audience("operator"))
    tps_thickness_mm: float = Field(5.0, ge=1.0, le=50.0, **audience("operator"))
    # J-R7.11.14 — Rule #14 + Rule #32 bound-parity closure: tightened
    # from `gt=0.0` to `ge=0.001` to match the run-wire RunRequest +
    # StageOverrideSpec.thermal + the registry entry
    # PHYSICAL_ENVELOPE::vehicle-thermal-nose-radius. Closes the 1 mm
    # hole where catalog YAML / /api/vehicles round-trip could persist
    # a sub-mm nose radius that the wizard's `clampNoseRadius` would
    # have rejected. Save and run paths are now bit-aligned.
    nose_radius_m: float = Field(0.05, ge=0.001, le=1.0, **audience("operator"))


# J-R7.11.4 Phase E — Resolve the forward references on `StageSpec`
# now that `MassPropertiesSpec` / `AerodynamicsSpec` / `ThermalSpec`
# are defined. Without `model_rebuild()` Pydantic raises
# `PydanticUndefinedAnnotation` at the first `model_validate` call
# because the string-typed fields `Optional["MassPropertiesSpec"]`
# stay unresolved.
StageSpec.model_rebuild()


# ---------------------------------------------------------------------------
# PhysicsLineage (J-CLONESOURCE-SEMANTIC-SPLIT, 2026-06-22)
# ---------------------------------------------------------------------------
#
# Mirror of ``web/src/types/vehicle.ts::PhysicsLineage``. The plan splits
# ``clone_source`` (operator-intent: clicked the catalog library or product
# page) from ``physics_lineage`` (origin of the seeded physics: scratch,
# family-default reset, library-clone). Closes a §54 silent-data-leak
# where the pre-plan ``IdentityFamilyPicker → Reset physics to family
# defaults`` flow wrote ``clone_source: <representativeId>`` and 12
# downstream consumers misread that as "operator chose to clone X."
#
# The Literal values MUST stay aligned with the TS
# ``PHYSICS_LINEAGE_KINDS`` constant — ``tools/check_physics_lineage_parity.py``
# fails CI if they drift.

PhysicsLineageKind = Literal["scratch", "library-clone", "family-default"]


class PhysicsLineage(_AliasModel):
    """Physics-origin record for the operator's draft.

    Three honest states:

      * ``scratch``        — fresh draft, no inherited physics.
      * ``family-default`` — Page 1.0 "Reset physics to family defaults"
                             seeded frame/stages/mass from the canonical
                             family representative. ``representative_id``
                             records WHICH family rep without claiming
                             the operator chose to clone it.
      * ``library-clone``  — explicit clone via library picker or
                             product-page. ``representative_id`` MUST
                             equal ``clone_source`` (cross-validator
                             enforces this on the parent ``VehicleDraft``).

    ``recorded_at`` is an ISO-8601 timestamp written when the lineage
    first transitioned to its current kind. Used by the signed
    audit-chain envelope (Workstream D) so a verifier can tell a
    library-clone snapshot apart from a family-default snapshot even
    though both serialize the same catalog bytes.
    """

    kind: PhysicsLineageKind = Field(..., **audience("operator"))
    representative_id: Optional[str] = Field(None, max_length=128, **audience("operator"))
    recorded_at: str = Field("", max_length=64, **audience("operator"))

    @model_validator(mode="after")
    def _representative_id_consistency(self) -> "PhysicsLineage":
        if self.kind == "scratch" and self.representative_id is not None:
            raise ValueError(
                "physics_lineage.kind='scratch' must have representative_id=null",
            )
        if self.kind != "scratch" and not self.representative_id:
            raise ValueError(
                f"physics_lineage.kind='{self.kind}' requires representative_id",
            )
        return self


def _fresh_scratch_lineage() -> PhysicsLineage:
    """Canonical scratch lineage factory — used as the default for new drafts."""
    return PhysicsLineage(
        kind="scratch",
        representative_id=None,
        recorded_at="",
    )


# ---------------------------------------------------------------------------
# Aggregate draft
# ---------------------------------------------------------------------------

# J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
#
# The canonical Stage-1 authoring-page set. Mirrors the TS
# ``VEHICLE_AUTHORING_PAGE_SLUGS`` in ``web/src/types/vehicle.ts`` and the
# slugs the wizard route watcher (``VehicleWizardLayout``) actually stamps
# via ``useVehicleStore.recordVisit``. The ``review`` page is intentionally
# EXCLUDED — visiting it IS the sign action, so counting it would be
# tautological.
#
# Why a frozenset (not a list): order-independent membership + slug
# validation; the wire projection is always sorted so two operators
# visiting the same pages in different orders produce a bit-identical
# ``signed_manifest.completion_ratio`` (Rule #20 determinism).
#
# Rule #14 parity: this set MUST equal the TS constant exactly. The
# COMPLETION_RATIO_REGISTRY.yaml ``vehicle-sign.authoring_pages`` entry is
# the cross-surface source of truth checked by
# ``tools/check_completion_ratio_transparency.py``.
VEHICLE_AUTHORING_PAGES: frozenset = frozenset({
    "entry",            # Page 1.0 Identity
    "mission-class",    # Page 1.1 Class
    "frame",            # Page 1.2 Frame
    "stages",           # Page 1.3 Stages
    "mass",             # Page 1.6 Mass
    "aerodynamics",     # Page 1.7 Aero
    "thermal",          # Page 1.8 TPS
})


class VehicleDraft(_AliasModel):
    """Editable content authored by the Stage 1 wizard.

    Every field maps 1:1 to the TypeScript ``VehicleDraft`` interface.
    Optional fields stay ``None`` until the corresponding wizard page
    captures a value — this lets ``PATCH`` semantics work naturally
    (e.g. Stage 1.0 sets ``name`` only, Stage 1.2 fills ``frame``).
    """

    name: str = Field("", max_length=64, **audience("operator"))
    family: Optional[VehicleFamily] = Field(None, **audience("operator"))
    source: VehicleSource = Field("new", **audience("operator"))
    clone_source: Optional[str] = Field(None, max_length=128, **audience("operator"))

    # J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — physics_lineage carries
    # the origin of the seeded physics. Defaults to the scratch shape so
    # legacy drafts (pre-plan, no field on the wire) round-trip; the TS
    # frontend co-writes this field on every draft + the v3→v4
    # localStorage migration backfills it for pre-deploy clients. See
    # PLANS/J_CLONESOURCE_SEMANTIC_SPLIT.md.
    physics_lineage: PhysicsLineage = Field(
        default_factory=_fresh_scratch_lineage,
        **audience("operator"),
    )

    mission_class: Optional[MissionClass] = Field(None, **audience("operator"))
    frame: Optional[FrameSpec] = Field(None, **audience("operator"))
    stages: List[StageSpec] = Field(default_factory=list, **audience("operator"))
    # None is retained only for pre-contract stored drafts so their frozen v1
    # hash remains reproducible. New drafts and every catalog seed write an
    # explicit value; the signed binder resolves legacy catalog records from
    # their pinned catalog snapshot before execution.
    stage_mass_semantics: Optional[Literal[
        "component_stack", "configuration_snapshots"
    ]] = Field(None, **audience("operator"))

    # Pages 1.4 / 1.5 land their schemas separately (Hardware Twin /
    # Pyrotechnics) — for now we accept any object and let those routers
    # validate the shape when the user moves into them.
    components: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    # Rule #47 retag → design_time (Rule #83 + #102 + #99): igniterCount /
    # igniterRedundancy (Stage 6.5 Pyrotechnics) are BOM / procurement
    # attributes with NO execution consumer. PyroConfig
    # (core_cpp/include/jihad/safety/pyro_controller.hpp) has no such
    # member; the controller's interlock / continuity / fire-pulse logic
    # never reads them (changing either = zero sim/flight delta). Tagging
    # this `operator` was a semantic lie (Rule #83 — operator promises
    # flight impact). NOTE (registry coordination, outside this field's
    # scope): a SEMANTIC_AUDIENCE_AUDIT.yaml entry
    # (status: permanent_design_time) is REQUIRED for
    # check_param_audience.py --check Gate #4 to pass — see session report.
    pyrotechnics: Optional[Dict[str, Any]] = Field(None, **audience("design_time"))
    # J-R11.8.4-FOLLOWUP — historical Stage 1.5b seeker slot. It remains in
    # persisted/signed vehicle records for read/export/hash compatibility, but
    # has no execution authority; the signed GNC draft owns run-time seeker
    # configuration.
    # J-R7.8.5: tightened from `Dict[str, Any]` passthrough to the
    # canonical `SeekerOverride` model so the `/api/vehicles` boundary
    # 422s on bad `kind`, out-of-range FOV, etc. — the same validation
    # `/api/runs` already applies on its envelope. @req SR-DSN-VEHICLE-SCHEMA-PARITY-001
    seeker_config: Optional[SeekerOverride] = Field(None, **audience("design_time"))

    # Legacy payload metadata retained solely for historical signed-draft
    # round-trips. The UI no longer authors it and RunRequest no longer
    # accepts it; mass_dry is the only trajectory-mass authority.
    # @req SR-DSN-PAYLOAD-WIRE-001 Rule #15
    payload_mass_kg: Optional[float] = Field(
        None,
        ge=0.0,
        le=100000.0,
        **audience("design_time"),
    )

    mass_properties: Optional[MassPropertiesSpec] = Field(None, **audience("operator"))
    aerodynamics: Optional[AerodynamicsSpec] = Field(None, **audience("operator"))
    thermal: Optional[ThermalSpec] = Field(None, **audience("operator"))

    # J-R7.31.12 — UI-state metadata: "operator hand-authored CG on Page 1.6".
    #
    # Background (Rule #14 F10 schema drift closure, 2026-05-24):
    #   J-R7.31.7 added the `cgAuthored` flag to the TS `VehicleDraft` to let
    #   Page 1.2's `_scaleCgToNewLength` know whether the CG on Page 1.6 was
    #   typed by the operator (true → skip auto-scale + warn) or seeded by a
    #   heuristic (false/undefined → safe to auto-scale with the length
    #   change). The flag is purely a UI-state hint — no server-side
    #   consumer reads it, no run-pipeline branch depends on it.
    #
    # The TS field was shipped without a Python mirror. Because `_AliasModel`
    # enforces `extra="forbid"` (Rule #14 contract), every `POST /api/vehicles`
    # after the operator typed a CG value silently 422'd at the boundary —
    # `useVehicleStore.ensureCreated` caught the error, parked `serverState`
    # at `'error'`, and the wizard kept working off localStorage. The
    # operator saw no save indicator but no obvious failure either; the
    # draft never reached the backend until they cleared the CG.
    #
    # Fix: accept the flag here so the wire round-trips cleanly. The server
    # has no semantic interest in the value — it lives in the draft envelope
    # so the next browser session can restore the operator's hint. The
    # `GET /api/vehicles/{id}` response echoes it back via the standard
    # `model_dump(by_alias=True)` path used by the rest of the model.
    #
    # @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #14 + Rule #31 Gap #4 mirror
    cg_authored: Optional[bool] = Field(None, **audience("operator"))

    # J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
    #
    # Slugs from explicit Stage-1 page-visit notifications accepted by the
    # server before signing. The frontend reports each route open through the
    # dedicated ``POST /visits/{page_slug}`` endpoint. Create discards this
    # field and generic PATCH rejects it, so a caller cannot bulk-assert
    # visits as authored draft content.
    #
    # Mirrors ``SimulationScenarioDraft.visited_pages``. Used by
    # ``_build_completion_ratio`` at sign time to compute the
    # visited / total / skipped projection captured in
    # ``SignManifest.completion_ratio`` + by ``sign_vehicle`` to refuse a
    # partial sign unless the caller passes ``acknowledgePartial=true``.
    # NOT a physics consumer (Rule #16) — it gates the HONESTY of the
    # sign, not the simulation. ``None`` / ``[]`` on legacy drafts from
    # before Rule #82 (Rule #20 bit-exact preservation).
    #
    # @req SR-DSN-COMPLETION-RATIO-TRANSPARENCY-001 Rule #82 + Rule #14 mirror
    visited_pages: Optional[List[str]] = Field(
        default_factory=list,
        description=(
            "Read-only projection of explicit Stage-1 page-visit events "
            "durably accepted by the server. Clients record one event "
            "through the dedicated "
            "visit endpoint; create discards this field and draft PATCH "
            "rejects it. The sign manifest captures the projection."
        ),
        **audience("operator"),
    )

    created_at: Optional[datetime] = Field(None, **audience("operator"))
    last_edited_at: Optional[datetime] = Field(None, **audience("operator"))

    @field_validator("visited_pages")
    @classmethod
    def _validate_visited_pages(
        cls, v: Optional[List[str]]
    ) -> Optional[List[str]]:
        """Enforce the slug taxonomy + return a sorted-uniq projection.

        Mirrors ``SimulationScenarioDraft._validate_visited_pages`` verbatim (Rule
        #23 — shared contract, Rule #14 parity). Rejects any slug not in
        ``VEHICLE_AUTHORING_PAGES`` at the wire boundary so typos +
        future-page slugs are blocked. The sorted-uniq normalisation
        makes the eventual ``completion_ratio`` projection deterministic
        (Rule #20) regardless of visit order or duplicate remount stamps.
        """
        if v is None:
            return None
        unknown = [s for s in v if s not in VEHICLE_AUTHORING_PAGES]
        if unknown:
            raise ValueError(
                f"visited_pages contains slugs not in "
                f"VEHICLE_AUTHORING_PAGES: {sorted(set(unknown))}. "
                f"Allowed: {sorted(VEHICLE_AUTHORING_PAGES)}"
            )
        return sorted(set(v))

    @model_validator(mode="before")
    @classmethod
    def _backfill_legacy_lineage(cls, data: Any) -> Any:
        """J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — legacy-shape rescue.

        Pre-plan drafts (and pre-plan tests + persisted SQLite rows + any
        pre-deploy client) send ``{source: 'clone', cloneSource: 'X'}``
        with NO ``physicsLineage`` key. The default factory leaves
        ``physics_lineage.kind = 'scratch'`` so the 3-arm invariant
        would 422 every legacy write — that breaks ~70 existing tests
        and every persisted draft on disk.

        Mirrors ``web/src/composers/vehicleRecordToDraft.ts::physicsLineageFromRecord``
        order-of-precedence:

          1. Explicit ``physicsLineage`` on the payload wins (camel or
             snake alias) — no override, no inference.
          2. Legacy ``source='clone' + cloneSource set`` → backfill
             ``physicsLineage = {kind:'library-clone',
             representativeId: cloneSource, recordedAt:''}``.
          3. Anything else → leave alone; the factory yields scratch.

        Family-default is NEVER inferred from legacy state. Pre-plan the
        ``Reset physics to family defaults`` UI wrote ``source='clone'``
        too, so legacy inference is ambiguous. The frontend's v3→v4
        localStorage migration uses ``aerodynamics IS NULL`` as the
        family-default heuristic before any PATCH lands here; by the
        time a payload reaches this validator a tampered family-default
        shape has either been corrected (lineage explicit on the wire)
        or canonicalised to library-clone (acceptable conservative
        fallback — Rule #38 honesty preserved because the draft is
        still tagged with a real catalog id).
        """
        if not isinstance(data, dict):
            return data
        if "physicsLineage" in data or "physics_lineage" in data:
            return data
        source = data.get("source")
        clone_src = data.get("cloneSource", data.get("clone_source"))
        if source == "clone" and clone_src:
            data = dict(data)
            data["physicsLineage"] = {
                "kind": "library-clone",
                "representativeId": clone_src,
                "recordedAt": "",
            }
        return data

    @model_validator(mode="after")
    def _lineage_invariant(self) -> "VehicleDraft":
        """J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — 3-arm invariant.

        Replaces the pre-plan ``_clone_source_consistency`` 2-arm check
        with a 3-arm version keyed off ``physics_lineage.kind``:

          * library-clone — source='clone' AND clone_source ==
                            physics_lineage.representative_id
          * family-default — source='new' AND clone_source is null
                             (representative_id carries the family rep)
          * scratch       — source='new' AND clone_source is null AND
                            representative_id is null

        Any other combination is rejected. The shape closes the §54
        leak structurally: a future write site cannot reintroduce the
        pre-plan dual-meaning of clone_source without tripping this
        invariant.
        """
        kind = self.physics_lineage.kind
        rep_id = self.physics_lineage.representative_id
        if kind == "library-clone":
            if self.source != "clone" or not self.clone_source:
                raise ValueError(
                    "physics_lineage.kind='library-clone' requires source='clone' "
                    "AND clone_source set",
                )
            if self.clone_source != rep_id:
                raise ValueError(
                    "clone_source must equal physics_lineage.representative_id "
                    f"on the library-clone arm (got clone_source={self.clone_source!r}, "
                    f"representative_id={rep_id!r})",
                )
        elif kind == "family-default":
            if self.source == "clone" or self.clone_source is not None:
                raise ValueError(
                    "physics_lineage.kind='family-default' must have source='new' "
                    "AND clone_source=null (representative_id carries the family rep)",
                )
            if not rep_id:
                raise ValueError(
                    "physics_lineage.kind='family-default' requires representative_id",
                )
        elif kind == "scratch":
            if self.source == "clone":
                raise ValueError(
                    "physics_lineage.kind='scratch' must have source='new' "
                    "(operator did not clone a library rocket)",
                )
            if self.clone_source is not None:
                raise ValueError(
                    "physics_lineage.kind='scratch' must have clone_source=null",
                )
            if rep_id is not None:
                raise ValueError(
                    "physics_lineage.kind='scratch' must have representative_id=null",
                )
        return self

    @model_validator(mode="after")
    def _stage_indices_unique(self) -> "VehicleDraft":
        idxs = [s.index for s in self.stages]
        if len(set(idxs)) != len(idxs):
            raise ValueError("stage indices must be unique")
        return self

    @model_validator(mode="after")
    def _separation_device_requires_a_following_stage(self) -> "VehicleDraft":
        """Keep physical separation devices on real stage transitions only.

        Only the aggregate draft knows whether a stage is followed by another
        stage, so the positional invariant belongs here. ``index`` identifies
        the terminal stage so a harmless array reorder cannot move the
        validation boundary.
        """
        if not self.stages:
            return self
        terminal = max(self.stages, key=lambda stage: stage.index)
        if terminal.separation_device is not None:
            if len(self.stages) == 1:
                raise ValueError(
                    "separation_device is only valid for multi-stage vehicles"
                )
            raise ValueError(
                "separation_device is not valid on the final stage; author it "
                "on a stage followed by another stage"
            )
        return self

    # J-R7.RULE74.1 — Rule #74 (Cross-Field Invariant Discipline) — SG-10
    # closure. The wider draft-level invariants that compose multiple
    # nested fields. Per-field bounds (Rule #32) ensure each scalar is in
    # its envelope; this validator ensures the RELATIONSHIPS between
    # fields are physically sensible:
    #
    #   * CG (mass_properties.{wet,dry}.cg_x_m) must lie within the body
    #     envelope [0, frame.length_m] — Invariant #1.
    #   * payload_mass_kg must not exceed mass_properties.wet.mass_kg —
    #     Invariant #3.
    #   * Every stage's propulsion kind must agree with whether
    #     propellant_mass_kg is positive — Invariant #4.
    #
    # The wall_under_radius invariant lives on FrameSpec itself
    # (Invariant #2 — local to that model). The 7 remaining invariants
    # the SG-10 audit identified are tracked in
    # docs/system/CROSS_FIELD_INVARIANTS.yaml with status='deferred' and
    # remove_by_session='J-R7.RULE74.2'.
    #
    # Each invariant is gated on the relevant fields being present so a
    # work-in-progress draft (e.g. wizard Page 1.0 with no frame yet)
    # doesn't trip false positives. The wizard's optional-field pattern
    # is preserved.
    #
    # @req SR-DSN-CROSS-FIELD-INVARIANT-001 Rule #74
    @model_validator(mode="after")
    def _validate_cross_field_invariants(self) -> "VehicleDraft":
        from ._invariants import (
            POWERED_KINDS,
            UNPOWERED_KINDS,
            cg_within_frame,
            collect_violations,
            payload_within_wet_mass,
            propellant_kind_consistent,
        )
        checks: list[tuple[str, bool, str]] = []

        # Invariant #1: CG within frame (both wet + dry anchors).
        if self.frame is not None and self.mass_properties is not None:
            for tag, anchor in (
                ("wet", self.mass_properties.wet),
                ("dry", self.mass_properties.dry),
            ):
                checks.append((
                    "cg_within_frame",
                    cg_within_frame(anchor.cg_x_m, self.frame.length_m),
                    (
                        f"{tag} cg_x_m={anchor.cg_x_m} m is outside the body "
                        f"envelope [0, {self.frame.length_m}] m "
                        f"(frame.length_m). CG outside the body is "
                        f"geometrically impossible; check units (mm vs m)."
                    ),
                ))

        # Invariant #3: payload ≤ wet mass.
        if self.mass_properties is not None and self.payload_mass_kg is not None:
            checks.append((
                "payload_within_wet_mass",
                payload_within_wet_mass(
                    self.payload_mass_kg,
                    self.mass_properties.wet.mass_kg,
                ),
                (
                    f"payload_mass_kg={self.payload_mass_kg} kg exceeds "
                    f"wet_mass_kg={self.mass_properties.wet.mass_kg} kg. "
                    f"Payload heavier than total wet mass is physically "
                    f"impossible — check that payload was not confused "
                    f"with gross mass."
                ),
            ))

        # Invariant #4: propulsion kind ↔ propellant mass consistency
        # (one check per stage).
        for stage in self.stages:
            prop = stage.propulsion
            if prop is None:
                continue
            # `prop` is StagePreviewInput (from api/propulsionPreview).
            # The dict shape passes through pydantic as the typed model;
            # access via attribute names matching the canonical schema.
            kind = getattr(prop, "kind", None)
            propellant = getattr(prop, "propellant_mass_kg", None)
            if kind is None and propellant is None:
                continue
            ok = propellant_kind_consistent(kind, propellant)
            if not ok:
                if kind in POWERED_KINDS and (propellant is None or propellant <= 0):
                    detail = (
                        f"stage '{stage.name}' (index={stage.index}): "
                        f"kind='{kind}' is a powered propulsion type but "
                        f"propellant_mass_kg={propellant} — powered stages "
                        f"must declare propellant_mass_kg > 0."
                    )
                elif kind in UNPOWERED_KINDS and propellant and propellant > 0:
                    detail = (
                        f"stage '{stage.name}' (index={stage.index}): "
                        f"kind='{kind}' is an unpowered propulsion type but "
                        f"propellant_mass_kg={propellant} > 0 — unpowered "
                        f"stages must declare zero propellant."
                    )
                else:
                    detail = (
                        f"stage '{stage.name}' (index={stage.index}): "
                        f"kind='{kind}' inconsistent with "
                        f"propellant_mass_kg={propellant}."
                    )
                checks.append(("propellant_kind_consistent", False, detail))

        # J-R7.RULE74.2 — Invariant #7: multi-stage requires non-boost role.
        # J-GAP1B — only trips when EVERY stage carries an EXPLICIT `boost`
        # role. Unset roles (None / Implicit) defer to runtime inference
        # (booster → boost, upper → sustain) and are coherent, so merely
        # picking "Two-stage" in the wizard no longer 422s.
        from ._invariants import multistage_requires_non_boost_role
        roles = [s.role if s.role is not None else None for s in self.stages]
        if not multistage_requires_non_boost_role(roles):
            checks.append((
                "multistage_requires_non_boost_role",
                False,
                (
                    f"vehicle has {len(self.stages)} stages but every stage is "
                    f"explicitly 'boost' — a multi-stage vehicle must include at "
                    f"least one non-boost role (sustain, terminal, coast, "
                    f"payload_bus, etc.), or leave a stage's role unset "
                    f"(Implicit) to let the runtime infer it from position."
                ),
            ))

        # J-R7.RULE74.2 — Invariant #10: CG under 90% of body length.
        from ._invariants import cg_under_90_percent_length
        if self.frame is not None and self.mass_properties is not None:
            for tag, anchor in (
                ("wet", self.mass_properties.wet),
                ("dry", self.mass_properties.dry),
            ):
                if not cg_under_90_percent_length(anchor.cg_x_m, self.frame.length_m):
                    checks.append((
                        "cg_under_90_percent_length",
                        False,
                        (
                            f"{tag} cg_x_m={anchor.cg_x_m} m exceeds 90% of "
                            f"frame.length_m={self.frame.length_m} m — CG too "
                            f"close to the tail yields a degenerate static margin."
                        ),
                    ))

        violations = collect_violations(checks)
        if violations:
            raise ValueError("; ".join(violations))
        return self


# ---------------------------------------------------------------------------
# Server-side wrapper — adds backend metadata around the draft.
# ---------------------------------------------------------------------------


class VehicleRecord(_AliasModel):
    # Loader-only compatibility seals for records signed before stage timing
    # moved from Vehicle into GNC. They are private so no retired field can
    # leak back onto the API or be persisted by a later edit.
    _legacy_original_draft_hash: Optional[str] = PrivateAttr(default=None)
    _legacy_clean_draft_hash: Optional[str] = PrivateAttr(default=None)

    id: str = Field(..., **audience("operator"))
    owner_actor: str = Field(..., **audience("operator"))
    draft: VehicleDraft = Field(..., **audience("operator"))
    version: int = Field(1, **audience("operator"))
    parent_vehicle_id: Optional[str] = Field(
        None,
        description=(
            "VehicleRecord id this record was forked from. Set only for "
            "variants created from an already-signed vehicle; catalog "
            "forks use `variantOfRocketId` directly."
        ),
        **audience("operator"),
    )
    variant_of_rocket_id: Optional[str] = Field(
        None,
        description=(
            "Catalog rocket id this variant ultimately derives from. "
            "Kept separate from draft.cloneSource so lineage is queryable "
            "without changing the signed VehicleDraft contract."
        ),
        **audience("operator"),
    )

    # Sign-off block (all None until ``POST /sign`` succeeds).
    signed_at: Optional[datetime] = Field(None, **audience("operator"))
    signed_by: Optional[str] = Field(None, **audience("operator"))
    signed_hash: Optional[str] = Field(
        None,
        description=(
            "SHA-256 frozen at sign time. Post-J-R7.RULE67.1 this is the "
            "hash of the full `signed_manifest` (draft + catalog snapshot + "
            "build environment) — see Rule #67 (Artifact Provenance "
            "Discipline). Pre-J-R7.RULE67.1 records carry the legacy "
            "draft-only hash + `signed_manifest=None`; both shapes round-"
            "trip cleanly."
        ),
        **audience("operator"),
    )
    signed_hash_algorithm_version: int = Field(
        # Default is the LITERAL legacy version (1), NOT the moving
        # CURRENT_MANIFEST_HASH_VERSION constant — the field is meant
        # to record what version SIGNED this record, so legacy records
        # without the field must load as v1 (the only version that
        # existed before Rule #78). The sign endpoint stamps the
        # current version explicitly post-sign; newly-signed records
        # carry the current version, not the default. Bumping the
        # constant must never change how legacy records deserialise
        # (J-CLONESOURCE-SEMANTIC-SPLIT v2 bump). See
        # `_hash_stability.dispatch_manifest_hash` for the verifier.
        default=1,
        ge=1,
        description=(
            "J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema "
            "Evolution): the algorithm version used to compute "
            "``signed_hash`` as the canonical-JSON SHA-256 over the "
            "``signed_manifest``. Future schema evolution adds a v2 "
            "recipe + migration script that walks every stored "
            "VehicleRecord + recomputes ``signed_hash`` under v2 + "
            "bumps this version. ``verify-provenance`` dispatches on "
            "this field so legacy vehicles loaded post-deploy keep "
            "verifying via their captured version. Legacy records "
            "(pre-J-R7.RULE78.1) default to 1 on load — the only "
            "version that existed before this fix."
        ),
        **audience("operator"),
    )
    signed_manifest: Optional["SignManifest"] = Field(
        None,
        description=(
            "Full provenance manifest captured at sign time (Rule #67). "
            "`None` on records signed before J-R7.RULE67.1 OR on records "
            "not yet signed."
        ),
        **audience("operator"),
    )


class VehicleExecutionAuthority(_AliasModel):
    """A vehicle record accepted by the exact run-time authority gate.

    ``verified=True`` means the record's signature manifest, draft binding,
    current build identity, captured catalog snapshot, and sealed catalog
    archive all passed the same checks used immediately before simulation.
    Merely fetching :class:`VehicleRecord` never grants this authority.
    """

    verified: Literal[True] = Field(
        True,
        description=(
            "True only when the server's shared signed-vehicle execution "
            "authority gate completed successfully."
        ),
        **audience("operator"),
    )
    record: VehicleRecord = Field(
        ...,
        description="Deep record snapshot that passed the authority gate.",
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class VehicleForkRequest(_AliasModel):
    """Body for ``POST /api/vehicles/fork``.

    Creates a new unsigned :class:`VehicleRecord` derived either from a
    catalog rocket folder or from a signed vehicle record. The source
    fields are server-owned lineage metadata; callers may patch physical
    draft fields, but may not rewrite ``source`` / ``cloneSource`` or
    authoring timestamps during fork.
    """

    source_type: Literal["catalog-rocket", "signed-vehicle"] = Field(
        ...,
        description="Lineage source for the new VehicleRecord.",
        **audience("operator"),
    )
    rocket_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description="Required when sourceType='catalog-rocket'.",
        **audience("operator"),
    )
    vehicle_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description="Required when sourceType='signed-vehicle'.",
        **audience("operator"),
    )
    name: Optional[str] = Field(
        None,
        min_length=1,
        max_length=64,
        description="Optional display name for the new variant.",
        **audience("operator"),
    )
    draft_patch: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Partial VehicleDraft patch applied to the new variant only. "
            "Physical edits land in the VehicleRecord draft and never "
            "write back to the catalog folder."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _lineage_source_is_unambiguous(self) -> "VehicleForkRequest":
        if self.source_type == "catalog-rocket":
            if not self.rocket_id:
                raise ValueError("sourceType='catalog-rocket' requires rocketId")
            if self.vehicle_id:
                raise ValueError("vehicleId is only allowed for sourceType='signed-vehicle'")
        if self.source_type == "signed-vehicle":
            if not self.vehicle_id:
                raise ValueError("sourceType='signed-vehicle' requires vehicleId")
            if self.rocket_id:
                raise ValueError("rocketId is only allowed for sourceType='catalog-rocket'")
        return self


class SignRequest(_AliasModel):
    """Body for ``POST /api/vehicles/{id}/sign``."""

    summary: str = Field("", max_length=240, **audience("operator"))
    """Free-form note that ends up in the audit row."""

    expected_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Rule #70 (Workflow Atomicity) optimistic concurrency guard. "
            "When provided, the server rejects the sign with HTTP 409 if "
            "the stored draft's version no longer matches — protecting "
            "against the SG-6 race: client A signs while client B's PATCH "
            "is still in flight. `useVehicleStore` always sends this; "
            "external API callers may omit it (server treats None as "
            "'no concurrency check' for pre-J-R7.RULE70.1 compatibility)."
        ),
        **audience("operator"),
    )

    acknowledge_partial: bool = Field(
        False,
        description=(
            "J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio "
            "Transparency) explicit-acknowledgement opt-in. When the "
            "draft's `visited_pages` covers fewer than all of "
            "`VEHICLE_AUTHORING_PAGES`, the server refuses the sign with "
            "HTTP 422 + the Rule #82 envelope (listing the skipped pages "
            "+ the ratio) UNLESS the caller passes `acknowledgePartial=true` "
            "here. That makes the partial-sign decision the AUDIT-VISIBLE "
            "thing the server reasons over, not an implicit default. "
            "`useVehicleStore.signDraftServer` forwards the operator's "
            "CompletionMeter checkbox; external API callers default to false."
        ),
        **audience("operator"),
    )


class VehiclePageVisitReceipt(_AliasModel):
    """Durable server-owned evidence for one actually opened wizard page."""

    vehicle_id: str = Field(
        ...,
        description=(
            "Record that owns this visit evidence. Consumer: useVehicleStore "
            "rejects a receipt for a different workspace identity."
        ),
        **audience("expert"),
    )
    page_slug: str = Field(
        ...,
        description=(
            "Canonical route slug durably recorded. Consumer: the vehicle "
            "client correlates the receipt with its pending route-open request."
        ),
        **audience("expert"),
    )
    visited_at: datetime = Field(
        ...,
        description=(
            "First durable observation time. Consumer: audit/API clients use "
            "it to distinguish idempotent replay from a new evidence row."
        ),
        **audience("expert"),
    )
    visited_pages: List[str] = Field(
        ...,
        description=(
            "Server-owned sorted visit projection. Consumer: useVehicleStore "
            "renders the completion meter from this authoritative projection."
        ),
        **audience("expert"),
    )


VehicleConflictCode = Literal[
    "record_frozen",
    "already_signed",
    "version_conflict",
]


def _vehicle_conflict_detail(
    *,
    code: VehicleConflictCode,
    message: str,
    reason: str,
    rule: str,
    stored_version: Optional[int] = None,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the stable HTTP-409 contract shared by vehicle mutations."""

    detail: Dict[str, Any] = {
        "code": code,
        "message": message,
        "reason": reason,
        "rule": rule,
    }
    if stored_version is not None:
        detail["stored_version"] = stored_version
    if expected_version is not None:
        detail["expected_version"] = expected_version
    return detail


class ReadinessGap(_AliasModel):
    """One missing piece blocking sign-off."""

    field: str = Field(..., **audience("operator"))
    detail: str = Field(..., **audience("operator"))


# ---------------------------------------------------------------------------
# Persistent store — SQLite write-through + in-memory cache.
#
# Ports the proven `missions.py` (J-R7.7.4) pattern to vehicles so a server
# restart no longer drops every (incl. SIGNED) vehicle record. `_STORE` stays
# the fast read path; every mutation writes SQLite first (fail-loud — a failed
# write raises and surfaces as 500, never a silent drop), then updates the
# dict. `_ensure_db()` lazily loads the table into `_STORE` on first access
# (called from both reads AND writes — unlike missions.py whose reads relied on
# a write happening first; Rule #15: port the pattern, not its latent gap).
#
# @req SR-PERSIST-001 @req SR-PERSIST-002
# ---------------------------------------------------------------------------


logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_STORE: Dict[str, VehicleRecord] = {}

_DB_PATH = Path(__file__).resolve().parent / "vehicles.db"
_DB_INITIALIZED = False
_APPROVALS_RECONCILED = False

# Stage-boundary command timing moved from Vehicle Design into the GNC
# discrete-command authority.  These spellings remain loader-only so durable
# records created by earlier schemas can be replayed, while no retired command
# field is accepted, returned, or persisted by the current API.
_RETIRED_STAGE_COMMAND_KEYS: Tuple[str, ...] = (
    "separationTimeS",
    "separation_time_s",
    "separationDelayS",
    "separation_delay_s",
    "ignitionDelayS",
    "ignition_delay_s",
    "coastDurationS",
    "coast_duration_s",
)
_RETIRED_SEPARATION_DEVICE_COMMAND_KEYS: Tuple[str, ...] = (
    "startTimeS",
    "start_time_s",
)


def _db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vehicles (
                id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_catalog_artifacts (
                vehicle_id TEXT NOT NULL,
                root_sha256 TEXT NOT NULL,
                catalog_id TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                content BLOB NOT NULL,
                sha256 TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                PRIMARY KEY (vehicle_id, relative_path)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vehicle_page_visits (
                vehicle_id TEXT NOT NULL,
                page_slug TEXT NOT NULL,
                actor TEXT NOT NULL,
                visited_at TEXT NOT NULL,
                PRIMARY KEY (vehicle_id, page_slug)
            )
        """)


def _persist(record: VehicleRecord) -> None:
    """Write-through a record to SQLite. Raises on failure (Rule #13)."""
    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    now = _now().isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO vehicles (id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, now),
        )


def _delete_from_db(vehicle_id: str) -> None:
    with _db_conn() as conn:
        conn.execute(
            "DELETE FROM vehicle_page_visits WHERE vehicle_id = ?",
            (vehicle_id,),
        )
        conn.execute(
            "DELETE FROM vehicle_catalog_artifacts WHERE vehicle_id = ?",
            (vehicle_id,),
        )
        conn.execute("DELETE FROM vehicles WHERE id = ?", (vehicle_id,))


CatalogArchive = Tuple[Tuple[str, bytes], ...]


class SignedCatalogArchiveError(RuntimeError):
    """Durable signed catalog bytes are missing or disagree with the manifest."""


def _capture_catalog_archive(
    snapshot: CatalogSnapshot,
) -> CatalogArchive:
    """Read and verify the exact bytes named by a sign-time snapshot."""

    root = (_provenance.catalog_root() / snapshot.catalog_id).resolve()
    archive: list[tuple[str, bytes]] = []
    for expected in snapshot.files:
        path = (root / expected.path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise SignedCatalogArchiveError(
                f"catalog artifact path is missing or unsafe: {expected.path}"
            )
        content = path.read_bytes()
        actual_hash = hashlib.sha256(content).hexdigest()
        if (
            actual_hash != expected.sha256
            or len(content) != expected.size_bytes
        ):
            raise SignedCatalogArchiveError(
                "catalog changed while the signature was being captured: "
                f"{expected.path}"
            )
        archive.append((expected.path, content))
    return tuple(archive)


def _persist_signed_record_with_catalog(
    record: VehicleRecord,
    snapshot: CatalogSnapshot,
    archive: CatalogArchive,
) -> None:
    """Atomically publish the signed record and its content-addressed inputs."""

    _ensure_db()
    expected = {item.path: item for item in snapshot.files}
    if set(expected) != {path for path, _ in archive}:
        raise SignedCatalogArchiveError(
            "captured catalog file set does not match the signed manifest"
        )
    data = record.model_dump_json(by_alias=True)
    now = _now().isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO vehicles (id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, now),
        )
        conn.execute(
            "DELETE FROM vehicle_catalog_artifacts WHERE vehicle_id = ?",
            (record.id,),
        )
        conn.executemany(
            """
            INSERT INTO vehicle_catalog_artifacts (
                vehicle_id, root_sha256, catalog_id, relative_path,
                content, sha256, size_bytes
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    record.id,
                    snapshot.root_sha256,
                    snapshot.catalog_id,
                    path,
                    sqlite3.Binary(content),
                    expected[path].sha256,
                    expected[path].size_bytes,
                )
                for path, content in archive
            ],
        )


def _restore_unsigned_record_after_failed_audit(record: VehicleRecord) -> None:
    """Rollback a sign candidate when its approval evidence cannot append.

    The vehicle row and content-addressed catalog archive live in one SQLite
    transaction.  Restoring both while the vehicle lock is still held keeps
    readers from ever observing a signed record without its approval row.
    """

    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    now = _now().isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO vehicles (id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, now),
        )
        conn.execute(
            "DELETE FROM vehicle_catalog_artifacts WHERE vehicle_id = ?",
            (record.id,),
        )


def _unsigned_projection(record: VehicleRecord) -> VehicleRecord:
    """Remove every authority field while preserving authored vehicle data."""

    unsigned = record.model_copy(deep=True)
    unsigned.signed_at = None
    unsigned.signed_by = None
    unsigned.signed_hash = None
    unsigned.signed_manifest = None
    return unsigned


def _matching_vehicle_approval_exists(record: VehicleRecord) -> bool:
    """Return whether the durable audit chain authorizes this exact record."""

    if (
        record.signed_at is None
        or record.signed_by is None
        or record.signed_hash is None
    ):
        return False
    if signed_record_provenance_issues(record):
        return False

    from . import audit

    vehicle_token = f"vehicle_id={record.id}"
    return any(
        entry.action == "approve"
        and entry.actor == record.signed_by
        and entry.artifactHash == record.signed_hash
        and vehicle_token in (entry.notes or "").split()
        for entry in audit.iter_entries_by_stage("vehicle", "1.9")
    )


def _has_any_vehicle_authority_field(record: VehicleRecord) -> bool:
    """Detect complete and torn sign projections alike."""

    return any(
        value is not None
        for value in (
            record.signed_at,
            record.signed_by,
            record.signed_hash,
            record.signed_manifest,
        )
    )


def _reconcile_loaded_vehicle_approvals(
    records: Dict[str, VehicleRecord],
) -> Dict[str, VehicleRecord]:
    """Fail closed after a crash between vehicle and audit DB commits.

    SQLite makes each individual database commit atomic, but the vehicle and
    append-only audit ledgers are intentionally separate files.  Sign writes
    the sealed vehicle first and its evidence second.  On restart, any sealed
    row without the exact ``vehicle_id + actor + artifact hash`` approval is
    therefore an interrupted transaction, not authority.  Reverting those
    rows before publishing the in-memory store closes the process/power-loss
    window; an audit-chain failure itself propagates and blocks startup.
    """

    orphaned = [
        record
        for record in records.values()
        if _has_any_vehicle_authority_field(record)
        and not _matching_vehicle_approval_exists(record)
    ]
    if not orphaned:
        return records

    now = _now().isoformat()
    with _db_conn() as conn:
        for record in orphaned:
            unsigned = _unsigned_projection(record)
            conn.execute(
                "INSERT OR REPLACE INTO vehicles (id, data, updated_at) "
                "VALUES (?, ?, ?)",
                (
                    unsigned.id,
                    unsigned.model_dump_json(by_alias=True),
                    now,
                ),
            )
            conn.execute(
                "DELETE FROM vehicle_catalog_artifacts WHERE vehicle_id = ?",
                (unsigned.id,),
            )
            records[unsigned.id] = unsigned
            logger.error(
                "recovered interrupted vehicle sign as unsigned "
                "(vehicle_id=%s signed_hash=%s)",
                record.id,
                record.signed_hash,
            )
    return records


def signed_catalog_archive(
    vehicle_id: str,
    snapshot: CatalogSnapshot,
) -> CatalogArchive:
    """Load durable sign-time bytes and re-verify them against the manifest."""

    _ensure_vehicle_approval_reconciliation()
    with _db_conn() as conn:
        rows = conn.execute(
            """
            SELECT relative_path, content, sha256, size_bytes,
                   root_sha256, catalog_id
            FROM vehicle_catalog_artifacts
            WHERE vehicle_id = ?
            ORDER BY relative_path
            """,
            (vehicle_id,),
        ).fetchall()
    if not rows:
        raise SignedCatalogArchiveError(
            "signed vehicle has no durable catalog artifact; fork and re-sign it"
        )

    expected = {item.path: item for item in snapshot.files}
    if {row[0] for row in rows} != set(expected):
        raise SignedCatalogArchiveError(
            "durable catalog artifact file set differs from signed manifest"
        )
    archive: list[tuple[str, bytes]] = []
    for rel, raw, stored_hash, stored_size, root_hash, catalog_id in rows:
        content = bytes(raw)
        item = expected[rel]
        actual_hash = hashlib.sha256(content).hexdigest()
        if (
            root_hash != snapshot.root_sha256
            or catalog_id != snapshot.catalog_id
            or stored_hash != item.sha256
            or stored_size != item.size_bytes
            or actual_hash != item.sha256
            or len(content) != item.size_bytes
        ):
            raise SignedCatalogArchiveError(
                f"durable catalog artifact failed verification: {rel}"
            )
        archive.append((rel, content))
    return tuple(archive)


class VehicleRecordCorruptError(_record_durability.RecordCorruptError):
    """Raised when an on-disk vehicle row fails JSON / Pydantic
    validation at load time. Loud by design (Rule #66 / Rule #13) —
    silent skipping would let the server boot with a missing signed
    vehicle, the mirror of the D-MIS-6 mission scenario:

      1. Operator signs vehicle "veh-007" → row inserted, Rule #67
         signedHash pins it as the source-of-truth for every run that
         references it (Rule #80 vehicle_id binding).
      2. Disk corruption garbles the row.
      3. Server reboots, ``_load_all_from_db`` skips silently.
      4. Operator opens the wizard, veh-007 is "gone".
      5. A FlightGncPackage that pinned veh-007's signed design hash can no
         longer revalidate its authority — Rule #75 chain breaks.

    Borrowed verbatim from ``audit.py::AuditChainCorruptError`` (Rule
    #66 founding) + mirrored from ``missions.py::SimulationScenarioRecordCorruptError``
    (J-R7.RULE66.WIDER-SWEEP, this session).
    """


def _load_all_from_db() -> Dict[str, VehicleRecord]:
    """Replay the on-disk vehicles in id order + verify each row.

    Raises ``VehicleRecordCorruptError`` (Rule #13) on JSON / Pydantic
    validation failure. Any ``sqlite3.Error`` propagates as-is. A
    missing DB file is first boot, return ``{}``. Mirrors
    ``audit.py::_load_all_from_db`` + ``missions.py::_load_all_from_db``
    (Rule #23 — shared contract).
    """
    records: Dict[str, VehicleRecord] = {}
    if not _DB_PATH.exists():
        return records
    # No try/except around the SELECT — sqlite3.Error must propagate
    # (Rule #13). Wrapping it would empty the store the same way the
    # pre-fix silent skip emptied corrupt rows.
    with _db_conn() as conn:
        rows = conn.execute("SELECT id, data FROM vehicles").fetchall()
        visit_rows = conn.execute(
            "SELECT vehicle_id, page_slug FROM vehicle_page_visits "
            "ORDER BY vehicle_id, page_slug"
        ).fetchall()
    visits_by_vehicle: Dict[str, List[str]] = {}
    for visit_vehicle_id, page_slug in visit_rows:
        visits_by_vehicle.setdefault(visit_vehicle_id, []).append(page_slug)
    for row_id, data in rows:
        try:
            raw = json.loads(data)
            draft_raw = raw.get("draft") if isinstance(raw, dict) else None
            stages_raw = (
                draft_raw.get("stages")
                if isinstance(draft_raw, dict)
                else None
            )
            retired_by_stage: List[Dict[str, Any]] = []
            if isinstance(stages_raw, list):
                for stage in stages_raw:
                    retired: Dict[str, Any] = {}
                    if isinstance(stage, dict):
                        for key in _RETIRED_STAGE_COMMAND_KEYS:
                            if key in stage:
                                # Preserve the exact historical spelling for
                                # signed-hash verification; the clean model
                                # never sees or re-emits the retired key.
                                retired[key] = stage.pop(key)
                        separation_device = stage.get("separationDevice")
                        if not isinstance(separation_device, dict):
                            separation_device = stage.get("separation_device")
                        if isinstance(separation_device, dict):
                            for key in _RETIRED_SEPARATION_DEVICE_COMMAND_KEYS:
                                if key in separation_device:
                                    retired[
                                        f"separationDevice.{key}"
                                    ] = separation_device.pop(key)
                    retired_by_stage.append(retired)

            record = VehicleRecord.model_validate(raw)
            if record.signed_at is not None and any(
                any(value is not None for value in retired.values())
                for retired in retired_by_stage
            ):
                legacy_payload = record.draft.model_dump(
                    by_alias=True,
                    mode="json",
                    exclude_none=True,
                )
                legacy_stages = legacy_payload.get("stages", [])
                for index, retired in enumerate(retired_by_stage):
                    if index >= len(legacy_stages):
                        break
                    for key, value in retired.items():
                        if value is not None:
                            if key.startswith("separationDevice."):
                                nested_key = key.split(".", 1)[1]
                                legacy_device = legacy_stages[index].get(
                                    "separationDevice"
                                )
                                if isinstance(legacy_device, dict):
                                    legacy_device[nested_key] = value
                            else:
                                legacy_stages[index][key] = value
                record._legacy_original_draft_hash = (
                    _hash_stability.dispatch_draft_hash(
                        legacy_payload,
                        exclude_keys=_HASH_EXCLUDE,
                        version=record.signed_hash_algorithm_version,
                    )
                )
                record._legacy_clean_draft_hash = _draft_hash(
                    record.draft,
                    version=record.signed_hash_algorithm_version,
                )
            # Pre-authority unsigned lists were browser assertions and may
            # include inferred pages. Only durable visit rows are trusted.
            # Signed legacy records stay byte-identical to their manifest.
            if record.signed_at is None:
                record.draft.visited_pages = visits_by_vehicle.get(row_id, [])
            records[row_id] = record
        except Exception as exc:  # noqa: BLE001
            raise VehicleRecordCorruptError(
                f"row {row_id!r} failed JSON validation: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
    return records


def _ensure_db() -> None:
    """Initialise the table + load it into `_STORE` once, lazily.

    MUST be called with `_LOCK` NOT held (it acquires `_LOCK` to merge the
    loaded rows, and `threading.Lock` is non-reentrant).
    """
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    _init_db()
    loaded = _load_all_from_db()
    with _LOCK:
        _STORE.update(loaded)
    _DB_INITIALIZED = True
    n = len(loaded)
    if n:
        logger.info("vehicles: loaded %d record(s) from %s", n, _DB_PATH.name)


def _ensure_vehicle_approval_reconciliation() -> None:
    """Reconcile signed rows lazily, after the application can serve 503s.

    ``create_app`` hydrates vehicle storage while exception handlers are still
    being registered.  Loading the audit chain there would turn a repairable
    audit error into a module-import failure.  Authority-bearing vehicle paths
    call this guard before reading `_STORE`; the first call either reconciles
    all signed rows, fails through the structured audit 503 handler, or marks
    an all-unsigned store complete without touching the audit database.
    """

    global _APPROVALS_RECONCILED
    _ensure_db()
    if _APPROVALS_RECONCILED:
        return
    with _LOCK:
        reconciled = _reconcile_loaded_vehicle_approvals(dict(_STORE))
        _STORE.clear()
        _STORE.update(reconciled)
        _APPROVALS_RECONCILED = True


def vehicle_record_snapshot(vehicle_id: str) -> Optional[VehicleRecord]:
    """Return an immutable-by-convention deep snapshot for run resolution.

    Simulation code must never retain a reference to the mutable in-memory
    store while a run is executing.  Taking the copy under the store lock binds
    the run to one complete record revision and prevents a concurrent cache
    refresh from changing the authority object halfway through validation.
    """

    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        record = _STORE.get(vehicle_id)
        return record.model_copy(deep=True) if record is not None else None


def _reset_for_tests() -> None:
    """Clear the in-memory store + DB table. Used by ``setup_function``."""
    global _APPROVALS_RECONCILED, _DB_INITIALIZED
    with _LOCK:
        _STORE.clear()
    _DB_INITIALIZED = False
    _APPROVALS_RECONCILED = False
    try:
        with _db_conn() as conn:
            conn.execute("DELETE FROM vehicles")
            conn.execute("DELETE FROM vehicle_catalog_artifacts")
            conn.execute("DELETE FROM vehicle_page_visits")
    except Exception:  # allow-silent-except: test-only teardown, DB may not exist yet (J-R7.7.4-VEHICLE-FOLLOWUP)
        pass


def _simulate_restart_for_tests() -> None:
    """Test-only helper: drop the in-memory cache WITHOUT deleting the
    on-disk rows, then force a reload. Lets tests prove that the store
    survives a process restart byte-identically (Rule #66 contract).

    Mirrors ``audit.py::_simulate_restart_for_tests`` +
    ``missions.py::_simulate_restart_for_tests`` exactly so the three
    SQLite-backed services share the same restart contract (Rule #23 —
    Reusability). J-R7.RULE66.WIDER-SWEEP, 2026-06-04."""
    global _APPROVALS_RECONCILED, _DB_INITIALIZED
    with _LOCK:
        _STORE.clear()
    _DB_INITIALIZED = False
    _APPROVALS_RECONCILED = False
    _ensure_vehicle_approval_reconciliation()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


_SOLID_SENTINEL = {
    "nominal_thrust_N": 5_000.0,
    "isp_s": 240.0,
    "burn_time_s": 30.0,
}
"""Mirror of `SOLID_DEFAULTS` in `web/src/api/propulsionPreview.ts` —
used to detect "unauthored" sentinel propulsion (a stage that holds
the literal default triple, indicating the operator never edited the
fields).  Stays in sync with the TS constant via the J-R7.11.0
multi-stage authoring SR; CI parity gate could be added later."""


def _is_propulsion_authored(propulsion: Optional[StagePreviewInput]) -> bool:
    """Mirror of `isStagePropulsionDefault` in
    `web/src/composers/loadCatalogPropulsion.ts` — returns True iff the
    propulsion sub-spec is non-null AND not the literal SOLID_DEFAULTS
    triple.  Liquid / hybrid / ramjet / scramjet entries count as
    authored once present (catalog has no liquid/hybrid sentinel and
    operators rarely land exactly on the DEFAULT_STAGE_INPUT mass
    fields).
    """
    if propulsion is None:
        return False
    if propulsion.kind != "solid":
        return True
    solid = propulsion.solid
    if solid is None:
        return False
    return not (
        solid.nominal_thrust_N == _SOLID_SENTINEL["nominal_thrust_N"]
        and solid.isp_s == _SOLID_SENTINEL["isp_s"]
        and solid.burn_time_s == _SOLID_SENTINEL["burn_time_s"]
    )


_PASSIVE_STAGE_ROLES = frozenset(
    {"coast", "terminal", "payload_bus", "spacer"}
)


def _is_stage_unpowered(stage: StageSpec) -> bool:
    """Mirror ``stageMassReadiness.isStageUnpowered`` exactly."""

    propulsion = stage.propulsion
    if propulsion is not None and propulsion.kind == "coast":
        return True
    return stage.role in _PASSIVE_STAGE_ROLES and (
        propulsion is None or propulsion.propellant_mass_kg == 0
    )


def _has_catalog_mass_backing(draft: VehicleDraft, stage: StageSpec) -> bool:
    """Return whether a sealed catalog lineage supplies a usable stage mass.

    A scratch draft must author CG/inertia explicitly.  Catalog/family
    lineages may use the catalog-backed propulsion dry/propellant masses,
    matching ``stageMassReadiness.isStageMassComplete`` in the browser.
    """

    if (
        draft.physics_lineage.kind == "scratch"
        and draft.clone_source is None
    ):
        return False
    propulsion = stage.propulsion
    # Catalog/family lineages are captured into the signed manifest and
    # sealed archive. A sparse legacy clone may therefore inherit its stage
    # mass directly from those immutable bytes even when the editable draft
    # did not duplicate the catalog propulsion block.
    if propulsion is None:
        return True
    if not _is_propulsion_authored(propulsion):
        return False
    dry = propulsion.dry_mass_kg
    propellant = propulsion.propellant_mass_kg
    if dry <= 0 or propellant < 0:
        return False
    return _is_stage_unpowered(stage) or propellant > 0


def _check_completeness(d: VehicleDraft) -> List[ReadinessGap]:
    """Return the single authoritative Stage-1 sign-off gap set.

    A signed vehicle is executable authority, so it may not depend on
    unaudited engine defaults.  Identity, geometry, every powered stage's
    propulsion, mass, aerodynamics, and thermal configuration are therefore
    all blocking.  The TypeScript review checklist and generic diagnostic
    adapter both delegate to this same contract.

    @req SR-DSN-MULTISTAGE-WIRE-002 SR-PROP-WIRE-001 Rule #3 Rule #50
    """
    gaps: List[ReadinessGap] = []
    has_catalog_physics = (
        d.physics_lineage.kind != "scratch"
        or d.clone_source is not None
    )
    if not d.name.strip():
        gaps.append(ReadinessGap(field="name", detail="name is required"))
    if d.family is None:
        gaps.append(ReadinessGap(field="family", detail="vehicle class must be chosen"))
    if d.mission_class is None:
        gaps.append(ReadinessGap(field="missionClass", detail="mission class must be chosen"))
    if d.frame is None:
        gaps.append(ReadinessGap(field="frame", detail="frame geometry must be filled"))
    if not d.stages:
        gaps.append(ReadinessGap(field="stages", detail="at least one stage is required"))
    if len(d.stages) > 1 and d.stage_mass_semantics is None:
        gaps.append(
            ReadinessGap(
                field="stageMassSemantics",
                detail=(
                    "multi-stage mass meaning must be declared explicitly; "
                    "record count is not a physical definition"
                ),
            )
        )
    for i, stage in enumerate(d.stages):
        if (
            stage.fin_location in ("canard", "both")
            and stage.canard_geom is None
        ):
            gaps.append(
                ReadinessGap(
                    field=f"stages[{i}].canardGeom",
                    detail=(
                        f"{stage.name or f'Stage {i + 1}'}: canard/both "
                        "topology requires authored canard geometry"
                    ),
                )
            )
    for i, stage in enumerate(d.stages):
        stage_name = stage.name or (
            "Booster" if i == 0 else "Sustainer" if i == 1 else f"Stage {i + 1}"
        )
        unpowered = _is_stage_unpowered(stage)
        if (
            not unpowered
            and not _is_propulsion_authored(stage.propulsion)
            and not has_catalog_physics
        ):
            gaps.append(
                ReadinessGap(
                    field=f"stages[{i}].propulsion",
                    detail=(
                        f"{stage_name}: powered stage propulsion must be "
                        "authored (not absent or the default sentinel)"
                    ),
                )
            )

        if len(d.stages) == 1:
            mass_ready = (
                d.mass_properties is not None
                or has_catalog_physics
            )
        else:
            propulsion_has_mass = (
                stage.propulsion is not None
                and _is_propulsion_authored(stage.propulsion)
                and stage.propulsion.dry_mass_kg > 0
                and stage.propulsion.propellant_mass_kg >= 0
            )
            mass_ready = (
                (stage.mass_properties is not None and propulsion_has_mass)
                or _has_catalog_mass_backing(d, stage)
            )
        if not mass_ready:
            gaps.append(
                ReadinessGap(
                    field=(
                        "massProperties"
                        if len(d.stages) == 1
                        else f"stages[{i}].massProperties"
                    ),
                    detail=(
                        f"{stage_name}: mass, centre of gravity, and inertia "
                        "must be authored or supplied by sealed catalog lineage"
                    ),
                )
            )

        if (
            stage.aerodynamics is None
            and d.aerodynamics is None
            and not has_catalog_physics
        ):
            gaps.append(
                ReadinessGap(
                    field=(
                        "aerodynamics"
                        if len(d.stages) == 1
                        else f"stages[{i}].aerodynamics"
                    ),
                    detail=f"{stage_name}: aerodynamic configuration is required",
                )
            )
        if (
            stage.thermal is None
            and d.thermal is None
            and not has_catalog_physics
        ):
            gaps.append(
                ReadinessGap(
                    field=(
                        "thermal"
                        if len(d.stages) == 1
                        else f"stages[{i}].thermal"
                    ),
                    detail=f"{stage_name}: thermal protection configuration is required",
                )
            )
    return gaps


_HASH_EXCLUDE = {"createdAt", "lastEditedAt"}
"""Authoring metadata that intentionally drifts on every edit; excluded
from :func:`_draft_hash` so two drafts with identical *content* but
different timestamps produce the same signed hash. The audit row's
``ts`` field already records *when* the signature happened — we don't
need to bake it into the artifact hash too."""


def _draft_hash(
    d: VehicleDraft,
    *,
    version: int = _hash_stability.CURRENT_DRAFT_HASH_VERSION,
) -> str:
    """SHA-256 over the canonical-JSON draft (excluding timestamps).

    Canonicalization rules:
      * camelCase wire format (matches the UI's hash if it ever computes one)
      * keys sorted (sort_keys=True)
      * ISO-8601 datetimes (mode='json')
      * authoring timestamps stripped (see ``_HASH_EXCLUDE``)

    NOTE (J-R7.RULE67.1 — Rule #67 Artifact Provenance Discipline): this
    helper hashes the user's draft ONLY — it does NOT cover the catalog
    files that an operator-cloned design depends on (aero CSVs, thrust
    curves, rocket_properties.yaml under
    `web/public/data/rocket_models/<cloneSource>/`) nor the server /
    C++ / WASM binary versions that produce the simulation. Use
    :func:`_build_sign_manifest` + :func:`_manifest_hash` to obtain the
    full provenance hash; :data:`VehicleRecord.signed_hash` is the
    manifest hash (NOT the draft hash) for any record signed after
    J-R7.RULE67.1.

    J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema Evolution):
    delegates to :func:`_hash_stability.dispatch_draft_hash` so a
    vehicle signed under v1 keeps verifying via v1 even after the
    server starts signing new vehicles under v2. The default keeps
    every legacy callsite (which passes no ``version``) hashing under
    v1 — the existing recipe — so this refactor is a pure no-op on
    the wire.
    """
    return _hash_stability.dispatch_draft_hash(
        d, exclude_keys=_HASH_EXCLUDE, version=version
    )


# ---------------------------------------------------------------------------
# Artifact provenance manifest (J-R7.RULE67.1 — Rule #67 founding)
#
# SG-2 closure: the original `signed_hash` only covered the user's draft,
# not the catalog files that produce the simulation. A re-clone of the same
# rocket after a single-byte edit to `aero_coeffs.csv` would give the same
# `signed_hash` + a different trajectory — DO-178C §11.14 (reproducible
# build) FAILED. The manifest below pins (1) the draft hash, (2) a full
# snapshot of the catalog folder the cloneSource points at (every regular
# file under it, hashed individually + summarised by a root hash), and
# (3) the build environment (server version, C++ binary SHA, WASM blob SHA,
# Python version). The `signed_hash` on the record is the SHA-256 of the
# whole manifest — change any catalog file or binary and the hash moves.
#
# Catalog path resolution honours the `JIHAD_CATALOG_PATH` env (Rule #42
# JIHAD_* naming) so tests can isolate. Binary SHAs are read from
# `JIHAD_CPP_BINARY_SHA` / `JIHAD_WASM_BLOB_SHA` — the deployment pipeline
# is responsible for setting them; absent envs surface as null (visible
# gap in the manifest, not a silent omission — Rule #13).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Provenance primitives — Rule #23 promotion (J-R7.RULE67.MISSIONS)
#
# The exceptions, schemas, and snapshot builders that capture "what bytes
# did we sign over" used to live inline here. They were promoted to
# :mod:`_provenance` so the missions surface (this same J-R7.RULE67.MISSIONS
# session) + the future burn / cert_pack sessions can reuse them without
# copy-paste drift. The aliases below re-export the symbols at the legacy
# names so the 31 ``test_vehicles_provenance.py`` tests + every existing
# caller keep working unmodified.
# ---------------------------------------------------------------------------

from . import _provenance  # noqa: E402

CatalogNotFoundError = _provenance.CatalogNotFoundError
CatalogEmptyError = _provenance.CatalogEmptyError
CatalogFileHash = _provenance.CatalogFileHash
CatalogSnapshot = _provenance.CatalogSnapshot
BuildEnvironment = _provenance.BuildEnvironment


class CompletionRatio(_AliasModel):
    """J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).

    Captures WHICH Stage-1 authoring pages the operator visited before
    signing, in a deterministic, hand-edit-resistant projection that
    rides inside the signed manifest. Mirrors ``missions.CompletionRatio``
    (Rule #23 — shared contract, Rule #14 parity) minus the
    mission-only ``auto_visited_via`` template-provenance slot (vehicles
    are authored from a catalog clone or scratch, not a template).

    The four fields form an invariant
    ``len(visited_pages) + len(skipped_pages) == total_pages`` and
    ``ratio == len(visited_pages) / total_pages`` (when total > 0).
    Carrying all four explicitly (rather than deriving on read) keeps a
    future schema bump (growing ``total_pages``) from retroactively
    making an existing record look incomplete (Rule #78). All four are
    computed by :func:`_build_completion_ratio` and frozen into
    ``SignManifest.completion_ratio`` at sign time — tampering with any
    one moves the parent ``signed_hash``.
    """

    visited_pages: List[str] = Field(
        ...,
        description=(
            "Sorted-uniq slugs of authoring pages the operator opened. "
            "Subset of `VEHICLE_AUTHORING_PAGES`."
        ),
        **audience("operator"),
    )
    total_pages: int = Field(
        ...,
        ge=0,
        description=(
            "Size of `VEHICLE_AUTHORING_PAGES` at sign time. Captured "
            "explicitly so a future schema bump does NOT retroactively "
            "make an existing complete record look partial (Rule #78)."
        ),
        **audience("operator"),
    )
    skipped_pages: List[str] = Field(
        ...,
        description=(
            "Sorted slugs the operator did NOT open. Equals "
            "`VEHICLE_AUTHORING_PAGES - visited_pages` at sign time."
        ),
        **audience("operator"),
    )
    ratio: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description=(
            "`len(visited_pages) / total_pages` at sign time. 1.0 == "
            "every authoring page visited; < 1.0 == partial sign, which "
            "Rule #82 requires the caller to acknowledge via "
            "`SignRequest.acknowledge_partial=true`."
        ),
        **audience("operator"),
    )


class SignManifest(_AliasModel):
    """Full provenance manifest pinned to a signed vehicle record.

    The `signed_hash` on the parent `VehicleRecord` is the SHA-256 of
    this whole manifest (canonical-JSON). Tampering with any captured
    input — draft, catalog file, binary version — moves the hash.

    Schema version (`manifest_version`) lets future rules add new
    provenance dimensions (e.g. compiler flags, OS image SHA) without
    breaking already-signed records.
    """

    manifest_version: int = Field(
        1,
        ge=1,
        description=(
            "Schema version, bumped when new provenance fields land. "
            "v1 = pre-J-R7.RULE82.WIDER-SWEEP (no ``completion_ratio``). "
            "v2 = J-R7.RULE82.WIDER-SWEEP onwards (``completion_ratio`` "
            "captured at sign time — Rule #82). Legacy v1 records keep "
            "manifest_version=1 + null completion data + still round-trip."
        ),
        **audience("operator"),
    )
    draft_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 over canonical-JSON of the VehicleDraft "
            "(timestamps excluded). Same value `_draft_hash()` produced "
            "pre-J-R7.RULE67.1 — kept as a separate field so existing "
            "tools that recompute the draft hash still validate. The "
            "algorithm version used is captured on the parent "
            "``VehicleRecord.signed_hash_algorithm_version`` (J-R7.RULE78.1 "
            "— Rule #78). Version lives on the Record (not the manifest "
            "body) so adding it does NOT change the manifest hash of "
            "legacy records — pure no-op on the wire."
        ),
        **audience("operator"),
    )
    catalog_snapshot: Optional[CatalogSnapshot] = Field(
        None,
        description=(
            "Captured when `draft.cloneSource` is non-null. `None` for "
            "from-scratch designs (source='new') that don't depend on "
            "a catalog rocket."
        ),
        **audience("operator"),
    )
    build_environment: BuildEnvironment = Field(
        ...,
        description="Versions of the server, C++ binary, WASM blob, and Python.",
        **audience("operator"),
    )
    completion_ratio: Optional[CompletionRatio] = Field(
        None,
        description=(
            "J-R7.RULE82.WIDER-SWEEP (Rule #82) — the visited / total / "
            "skipped authoring-page projection captured at sign time. "
            "``None`` on legacy records signed before Rule #82 landed "
            "(manifest_version=1); non-null on every post-Rule-82 sign "
            "(manifest_version=2). Folded into the ``signed_hash`` so any "
            "post-sign tampering of the operator's visit record moves the "
            "hash (Rule #67)."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Provenance helpers — Rule #23 thin re-export of the _provenance primitives.
# The same function bodies that used to live here now live in
# :mod:`_provenance`. The legacy underscore-prefixed names are kept as
# module-level aliases so:
#   * existing tests that monkeypatch `vehicles._catalog_root` or
#     `vehicles._build_catalog_snapshot` keep working;
#   * the call site below (`_build_sign_manifest`) reads identically to
#     its J-R7.RULE67.1 form;
#   * the new missions-side equivalent (J-R7.RULE67.MISSIONS) imports
#     the public, un-prefixed names directly from `_provenance` instead.
# ---------------------------------------------------------------------------

_catalog_root = _provenance.catalog_root
_hash_file = _provenance.hash_file
_build_catalog_snapshot = _provenance.build_catalog_snapshot
_build_environment = _provenance.build_environment


def _build_completion_ratio(d: VehicleDraft) -> CompletionRatio:
    """J-R7.RULE82.WIDER-SWEEP — derive the visited/total/skipped projection.

    Pure projection over ``VehicleDraft.visited_pages`` + the live
    ``VEHICLE_AUTHORING_PAGES`` constant. Deterministic (sorted-uniq
    visited + sorted skipped) so the manifest hash is stable across
    visits-in-different-orders + duplicate-stamp remounts (Rule #20).

    Mirrors ``missions._build_completion_ratio`` (Rule #23). The
    validator on ``VehicleDraft.visited_pages`` already rejects unknown
    slugs (Rule #14), so ``set(visited) & total == set(visited)`` holds
    here — the intersection below is belt-and-braces against a directly
    constructed draft that bypassed the wire validator.
    """
    visited_raw = d.visited_pages or []
    visited_set = set(visited_raw) & VEHICLE_AUTHORING_PAGES
    visited_sorted = sorted(visited_set)
    skipped_sorted = sorted(VEHICLE_AUTHORING_PAGES - visited_set)
    total = len(VEHICLE_AUTHORING_PAGES)
    return CompletionRatio(
        visited_pages=visited_sorted,
        total_pages=total,
        skipped_pages=skipped_sorted,
        ratio=(len(visited_sorted) / total) if total > 0 else 1.0,
    )


def _authoritative_visited_pages(vehicle_id: str) -> List[str]:
    """Read the durable, server-owned page-visit projection."""

    _ensure_db()
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT page_slug FROM vehicle_page_visits "
            "WHERE vehicle_id = ? ORDER BY page_slug",
            (vehicle_id,),
        ).fetchall()
    return [str(row[0]) for row in rows]


def _build_sign_manifest(
    d: VehicleDraft,
    *,
    completion_ratio: Optional[CompletionRatio] = None,
) -> SignManifest:
    """Construct the full provenance manifest at sign time.

    Combines:
      • the draft hash (operator's authoring intent)
      • the catalog snapshot (every file the simulation will read at
        run time, pinned by SHA-256)
      • the build environment (server + binaries + Python)
      • the completion-ratio projection (J-R7.RULE82.WIDER-SWEEP —
        which authoring pages the operator opened before signing)

    ``manifest_version`` becomes 2 when ``completion_ratio`` is present
    (the post-Rule-82 contract), 1 otherwise (legacy-compat path used by
    the few unit tests that build the manifest directly).

    Raises `CatalogNotFoundError` / `CatalogEmptyError` when the
    declared lineage representative is unreachable — fail-loud
    (Rule #13), the sign endpoint maps these to 422 so the operator
    sees the gap immediately instead of signing an unverifiable
    record.

    J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the snapshot now
    branches on ``d.physics_lineage.kind``:

      * ``library-clone``  → snapshot from ``d.clone_source``
                             (validator guarantees it equals
                             ``physics_lineage.representative_id``).
      * ``family-default`` → snapshot from
                             ``d.physics_lineage.representative_id``
                             (the family rep the operator inherited
                             via Page 1.0 "Reset physics to family
                             defaults").
      * ``scratch``        → snapshot from the deterministic runtime
                             fallback, labelled ``execution-fallback``.

    The bytes are bit-identical between library-clone and
    family-default when both point at the same catalog folder; the
    ``lineage_kind`` label on the snapshot preserves operator intent
    across the audit chain.
    """
    snapshot: Optional[CatalogSnapshot] = None
    if d.physics_lineage.kind == "library-clone":
        # Validator guarantees clone_source is non-empty on this arm.
        snapshot = _build_catalog_snapshot(
            d.clone_source, lineage_kind="library-clone"
        )
    elif d.physics_lineage.kind == "family-default":
        rep_id = d.physics_lineage.representative_id
        if rep_id:
            snapshot = _build_catalog_snapshot(
                rep_id, lineage_kind="family-default"
            )
    else:
        # A scratch draft still needs a deterministic catalog baseline for
        # coefficient tables and any fields it did not author. Capture the
        # exact runtime fallback instead of letting a future run consult the
        # then-live catalog.
        from ._run_vehicle_binding import signed_vehicle_runtime_preset
        from .presets import canonical_catalog_id

        runtime_catalog_id = canonical_catalog_id(
            signed_vehicle_runtime_preset(d)
        )
        snapshot = _build_catalog_snapshot(
            runtime_catalog_id,
            lineage_kind="execution-fallback",
        )
    return SignManifest(
        manifest_version=2 if completion_ratio is not None else 1,
        draft_hash=_draft_hash(d),
        catalog_snapshot=snapshot,
        build_environment=_build_environment(),
        completion_ratio=completion_ratio,
    )


_manifest_hash = _provenance.manifest_hash


def signed_record_provenance_issues(
    record: VehicleRecord,
    *,
    current_environment: Optional[BuildEnvironment] = None,
) -> List[str]:
    """Return every authority-breaking VehicleRecord provenance issue.

    Shared by vehicle verification and signed-package consumers.
    Keeping the manifest↔hash, draft↔manifest, completeness, and optional live
    environment checks together prevents one downstream gate from validating
    fewer links than another (Rule #23 + Rule #67).
    """
    manifest = record.signed_manifest
    if manifest is None:
        return ["signed manifest is absent from a signed vehicle record"]

    issues: List[str] = []
    if not _provenance.manifest_hash_matches(
        manifest,
        record.signed_hash,
        version=record.signed_hash_algorithm_version,
    ):
        issues.append("manifest/hash binding mismatch")
    try:
        live_draft_hash = _draft_hash(
            record.draft,
            version=record.signed_hash_algorithm_version,
        )
    except _hash_stability.HashStabilityError as exc:
        issues.append(f"draft hash algorithm is unsupported: {exc}")
    else:
        if (
            record._legacy_original_draft_hash is not None
            and record._legacy_clean_draft_hash == live_draft_hash
        ):
            live_draft_hash = record._legacy_original_draft_hash
        if not _provenance.draft_hash_matches(
            manifest.draft_hash, live_draft_hash
        ):
            issues.append("live draft no longer matches manifest.draft_hash")

    incomplete = _provenance.build_environment_incomplete_fields(
        manifest.build_environment
    )
    if incomplete:
        issues.append("build environment incomplete: " + ", ".join(incomplete))
    if current_environment is not None and not incomplete:
        issues.extend(
            _provenance.compare_build_environments(
                manifest.build_environment, current_environment
            )
        )
    return issues


# ---------------------------------------------------------------------------
# Provenance verification (`GET /api/vehicles/{id}/verify-provenance`)
# ---------------------------------------------------------------------------


# Rule #23 promotion (J-R7.RULE67.MISSIONS) — the drift + verification
# schemas now live in :mod:`_provenance` so the two mission verify
# endpoints + the future burn / cert_pack endpoints share the same
# wire shape as the vehicle one. The aliases below preserve the legacy
# import path for `test_vehicles_provenance.py`.
ProvenanceDrift = _provenance.ProvenanceDrift
ProvenanceVerification = _provenance.ProvenanceVerification


def _vehicle_provenance_result(
    record: VehicleRecord, **values: Any
) -> ProvenanceVerification:
    return ProvenanceVerification(
        artifact_id=record.id,
        artifact_version=record.version,
        artifact_hash=record.signed_hash,
        **values,
    )


# Resolve VehicleRecord's forward reference to SignManifest (defined below
# VehicleRecord by file order). Required by Pydantic v2 to materialise the
# annotation into a real type before any (de)serialisation happens.
VehicleRecord.model_rebuild()


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Recursive merge (RFC 7396 JSON Merge Patch subset).

    Mutates `base` in place AND returns it. Semantics:
      * Both dicts → recurse key-by-key (untouched keys survive).
      * Patch value is None / scalar / list → atomic replace (lists
        are NOT merged element-wise; if the caller wants to add one
        stage they must send the full new list, not just the delta).
      * Patch introduces a key that doesn't exist in `base` → added.

    Rule #71 (Mutation Concurrency Discipline) — SG-7 closure: pre-
    J-R7.RULE71.1 `_merge_patch` did a SHALLOW merge (`base[k] = v`
    at the top level only). A partial PATCH like
    ``{"frame": {"length": 1.5}}`` REPLACED the entire frame object
    on the server, silently dropping any keys (`diameter`,
    `wallThickness`, `finenessRatio`, ...) the patch didn't restate.
    Two tabs editing different frame fields would clobber each other.
    Deep merge preserves untouched nested keys, so the only collision
    window narrows to the SAME leaf being edited by both — which the
    `If-Match` OCC guard catches with HTTP 409.
    """
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _deep_merge(base[k], v)
        else:
            # Scalars + lists + null = atomic replace. `null` explicitly
            # means "clear this field" — distinct from "field omitted".
            base[k] = v
    return base


# `_is_alias_model` + `_unwrap_annotation` + `_normalize_patch_keys`
# moved to `_aliasing.py` (J-R7.RULE71.MISSIONS promotion, Rule #23
# reusability): both vehicles + missions surfaces share one normaliser
# so a single semantic mistake cannot drift between them. See
# `_aliasing.normalize_patch_keys` for the full docstring.


# `_normalize_patch_keys` body lives in `_aliasing.normalize_patch_keys`
# now (J-R7.RULE71.MISSIONS Rule #23 promotion). Aliased locally so the
# existing test file `test_vehicles_schema_drift_mixed_shape.py` keeps
# patching at the same module-private name; new callers should import
# `normalize_patch_keys` from `_aliasing` directly.
_normalize_patch_keys = normalize_patch_keys


def _merge_patch(rec: VehicleRecord, patch: Dict[str, Any]) -> VehicleDraft:
    """Apply a partial JSON patch on top of the existing draft.

    Strategy: dump the current draft as JSON-safe primitives (``mode='json'``
    serializes datetimes to ISO strings), normalise the patch keys to the
    canonical camelCase alias shape (Rule #14 — closes the
    snake/camel-mixed F10 drift surfaced by J-R7.RULE71.1's deep merge),
    DEEP-merge each top-level key of the patch into the base (Rule #71 —
    preserves untouched nested keys so two tabs editing different fields
    under the same parent don't clobber each other), then re-validate.
    JSON-safe dumps matter because :class:`ValidationError` embeds the
    rejected ``input`` in its ``.errors()`` payload — if we leave it as
    raw ``datetime`` objects, FastAPI's JSON encoder chokes when
    rendering the 422 response.
    """
    base = rec.draft.model_dump(by_alias=True, exclude_none=False, mode="json")
    # Normalise the patch into the same canonical camelCase shape as the
    # base BEFORE the deep merge. This prevents the merged dict from
    # holding both ``length_m`` (from a snake-cased patch key) and
    # ``lengthM`` (from the base alias) for the same field — which
    # Pydantic rejects as ``extra_forbidden`` because the alias wins
    # and the field-name copy looks like an unknown extra key.
    #
    # The normaliser is schema-aware: snake → camel rewriting happens
    # only for fields rooted in ``CamelAliasModel`` subclasses. Nested
    # ``BaseModel`` sub-graphs (e.g. ``StagePreviewInput`` under
    # ``StageSpec.propulsion`` — declared in ``propulsion_preview.py``
    # without an alias generator) pass through verbatim, since those
    # models chose snake_case as their explicit wire format.
    # See ``_normalize_patch_keys`` docstring for the full Rule #14 +
    # Rule #15 rationale.
    patch_normalized = _normalize_patch_keys(patch, VehicleDraft)
    _prepare_wing_transition_merge(patch_normalized)
    # Deep merge (Rule #71) — was a shallow `base[k] = v` before
    # J-R7.RULE71.1; that flavour dropped sibling keys on every
    # partial nested patch.
    _deep_merge(base, patch_normalized)
    return VehicleDraft.model_validate(base)


_FORK_PATCH_SERVER_OWNED_FIELDS = frozenset(
    {
        "source",
        "cloneSource",
        "physicsLineage",
        "createdAt",
        "lastEditedAt",
    }
)


def _validation_detail(exc: ValidationError) -> List[Dict[str, Any]]:
    """JSON-safe Pydantic error payload for endpoint 422 responses."""
    return [
        {
            "loc": list(e.get("loc", [])),
            "msg": str(e.get("msg", "")),
            "type": e.get("type", "value_error"),
        }
        for e in exc.errors()
    ]


def _fork_draft_from_patch(
    base: VehicleDraft,
    patch: Dict[str, Any],
) -> VehicleDraft:
    """Apply an operator patch to a fork base without changing lineage fields."""
    patch_normalized = _normalize_patch_keys(patch, VehicleDraft)
    _prepare_wing_transition_merge(patch_normalized)
    forbidden = sorted(
        k for k in patch_normalized if k in _FORK_PATCH_SERVER_OWNED_FIELDS
    )
    if forbidden:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "cannot fork: draftPatch contains server-owned fields",
                "reason": "fork_patch_forbidden_field",
                "fields": forbidden,
                "rule": "J-CAT-SCEN.6 — Vehicle variant backend lineage",
            },
        )

    merged = base.model_dump(by_alias=True, exclude_none=False, mode="json")
    _deep_merge(merged, patch_normalized)
    try:
        return VehicleDraft.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from None


def _prepare_wing_transition_merge(patch: Dict[str, Any]) -> None:
    """Preserve add/remove semantics across the generic deep PATCH merge.

    A partial ``wingRemoved=true`` patch must clear an older geometry instead
    of letting ``_deep_merge`` resurrect it.  Conversely, installing geometry
    clears an older removal tombstone.  If a caller explicitly sends both
    contradictory values we leave them untouched so ``FrameSpec`` rejects the
    request loudly instead of guessing intent.
    """

    frame = patch.get("frame")
    if not isinstance(frame, dict):
        return
    has_wing = "wingSet" in frame
    has_tombstone = "wingRemoved" in frame
    if frame.get("wingRemoved") is True and not has_wing:
        frame["wingSet"] = None
    elif frame.get("wingSet") is not None and has_wing and not has_tombstone:
        frame["wingRemoved"] = None


def _catalog_rocket_exists(rocket_id: str) -> bool:
    """True when the catalog rocket folder exists.

    Fork validates existence only. The stronger byte-level snapshot check
    still happens at sign time via `_build_sign_manifest`, so strict catalog
    provenance errors surface at the signing boundary that freezes bytes.
    """
    return (_catalog_root() / rocket_id).is_dir()


# ---------------------------------------------------------------------------
# J-CAT-SCEN.FORK-COPIES-DATA — Fork seeds the editable draft from the
# catalog rocket's REAL physical data.
#
# Forking a catalog rocket must hand the operator the SAME data the rocket
# carries in the library — frame, mass, stages, family, staging — only now
# EDITABLE, instead of an empty wizard that forces re-entry of every default.
# (Previously the catalog-fork branch built a name-only draft, so Page 1.2
# showed "No frame dimensions yet" and Page 1.0's family was unselected.)
#
# The mapping reads the same SSOT manifest the catalog "Simulate as-is" flow
# consumes (`web/public/data/rocket_models/<id>/rocket_properties.yaml`) via
# the validated `rockets._load_yaml` loader, so the forked draft starts
# physically identical to the catalog reference. Every block is best-effort:
# a partial / legacy manifest degrades to ``None`` for the blocks it lacks
# (the operator authors those pages from scratch, exactly as before) and a
# malformed manifest falls back to the minimal name-only seed — Fork never
# 500s on bad catalog data.
# ---------------------------------------------------------------------------

# Sensible structural default when the catalog manifest omits wall thickness
# (FrameSpec requires it). Clamped below the body radius so the
# wall_under_radius invariant can never trip. The value is editable on Page 1.2.
_FORK_SEED_DEFAULT_WALL_THICKNESS_MM = 2.0
# X / + tactical airframes are 4-fin; the catalog geometry block rarely pins a
# fin_count, so default to the canonical tactical value (editable on Page 1.3).
_FORK_SEED_DEFAULT_FIN_COUNT = 4


def _fork_seed_staging_for_count(num_stages: int) -> MissionClass:
    """Map a stage count to the wizard's MissionClass (Page 1.1)."""
    if num_stages <= 1:
        return "single-stage"
    if num_stages == 2:
        return "two-stage"
    return "multi-stage"


def _fork_seed_fin_geometry(geom: Any) -> Tuple[FinConfig, str, int]:
    """Resolve (fin_config, fin_location, fin_count) from the catalog geometry."""
    fin_config: FinConfig = "X"
    fin_location = "tail"
    fin_count = _FORK_SEED_DEFAULT_FIN_COUNT
    if isinstance(geom, dict):
        raw_cfg = geom.get("fin_config_type")
        if isinstance(raw_cfg, str):
            if raw_cfg in ("X", "x"):
                fin_config = "X"
            elif raw_cfg in ("+", "plus", "Plus"):
                fin_config = "+"
        raw_loc = geom.get("fin_location_kind")
        if raw_loc in ("tail", "canard", "both"):
            fin_location = raw_loc
        raw_count = geom.get("fin_count")
        if isinstance(raw_count, int) and not isinstance(raw_count, bool) and 2 <= raw_count <= 8:
            fin_count = raw_count
    return fin_config, fin_location, fin_count


def _fork_seed_canard_geometry(
    rocket_id: str,
    family: Optional[str],
    geom: Any,
) -> Optional[CanardGeomSpec]:
    """Project the catalog canard shown by the library into an editable fork.

    The catalog renderer in ``web/src/api/rockets.ts::makeCanardFins`` owns a
    deterministic fallback for catalogs whose coefficient deck declares a
    canard topology but does not carry a separate planform block.  A catalog
    fork previously copied ``fin_location='canard'`` while dropping those six
    displayed dimensions, so the otherwise unmodified Raj fork could neither
    pass vehicle readiness nor be signed.  Keep the backend projection
    numerically identical to that renderer; Rule #117 still collapses an
    unmodified signed fork back to catalog-native execution, so this editable
    authoring projection never becomes an implicit runtime override.
    """
    if not isinstance(geom, dict):
        return None
    if _fork_seed_fin_geometry(geom)[1] not in ("canard", "both"):
        return None

    length_raw = geom.get("length_m")
    diameter_raw = geom.get("diameter_m")
    if not (
        isinstance(length_raw, (int, float))
        and not isinstance(length_raw, bool)
        and float(length_raw) > 0.0
        and isinstance(diameter_raw, (int, float))
        and not isinstance(diameter_raw, bool)
        and float(diameter_raw) > 0.0
    ):
        return None

    total_length = float(length_raw)
    diameter = float(diameter_raw)
    normalized_id = rocket_id.replace("-", "").replace("_", "").replace(" ", "").lower()
    normalized_family = (family or "").lower()
    qabthah_like = (
        normalized_id.startswith("qabthah")
        or normalized_id.startswith("javelin")
        or normalized_id.startswith("fgm148")
    )
    if qabthah_like:
        nose_length = min(total_length * 0.1, diameter)
    elif "hypersonic" in normalized_family or "glide" in normalized_family:
        nose_length = min(total_length * 0.08, diameter * 0.5)
    elif "cruise" in normalized_family:
        nose_length = min(total_length * 0.15, diameter * 3.0)
    elif "anti_tank" in normalized_family:
        nose_length = min(total_length * 0.12, diameter * 2.0)
    else:
        nose_length = min(total_length * 0.25, diameter * 5.0)

    body_length = max(0.001, total_length - nose_length)
    root_chord = min(body_length * 0.22, diameter * 4.5)
    span = diameter * 1.05
    sweep_length = root_chord * 0.25
    authored_position = geom.get("fin_location_m")
    position_from_nose = (
        float(authored_position)
        if isinstance(authored_position, (int, float))
        and not isinstance(authored_position, bool)
        and 0.0 <= float(authored_position) <= total_length
        else nose_length + body_length * 0.1
    )
    return CanardGeomSpec(
        root_chord_m=root_chord,
        tip_chord_m=root_chord * 0.45,
        span_m=span,
        sweep_deg=math.degrees(math.atan2(sweep_length, span)),
        thickness_m=diameter * 0.03,
        position_from_tail_m=total_length - position_from_nose,
    )


def _fork_seed_wing(geom: Any) -> Optional[WingSetSpec]:
    if not isinstance(geom, dict):
        return None
    wing = geom.get("wing_set")
    if not isinstance(wing, dict):
        return None
    try:
        return WingSetSpec.model_validate(wing)
    except ValidationError:
        return None


def _fork_seed_frame(props: Any, geom: Any) -> Optional[FrameSpec]:
    """Build a FrameSpec from the validated catalog mass/geometry props."""
    diameter = props.ref_diameter_m
    length = props.ref_length_m
    wall_mm = props.wall_thickness_m * 1000.0
    if not (wall_mm > 0.0):
        # Clamp the structural default below the body radius (mm) so the
        # FrameSpec.wall_under_radius invariant can never reject the seed.
        radius_mm = diameter * 500.0
        wall_mm = min(_FORK_SEED_DEFAULT_WALL_THICKNESS_MM, radius_mm * 0.8)
    fineness = (length / diameter) if diameter > 0.0 else 0.0
    try:
        return FrameSpec(
            length_m=length,
            diameter_m=diameter,
            fineness_ratio=fineness,
            wall_thickness_mm=wall_mm,
            wing_set=_fork_seed_wing(geom),
            wing_removed=None,
        )
    except ValidationError:
        return None


def _fork_seed_mass(props: Any, mass_block: Any) -> Optional[MassPropertiesSpec]:
    """Build MassPropertiesSpec (wet=full, dry=empty) from catalog props."""
    cg_dry = props.cg_x_m
    cg_wet = (
        resolve_full_cg_x(mass_block, fallback_dry_cg_x_m=cg_dry)
        if isinstance(mass_block, dict)
        else cg_dry
    )
    try:
        return MassPropertiesSpec(
            wet=_MassAnchor(
                mass_kg=props.mass_dry_kg + props.mass_propellant_kg,
                cg_x_m=cg_wet,
                inertia_kgm2=props.inertia_full,
            ),
            dry=_MassAnchor(
                mass_kg=props.mass_dry_kg,
                cg_x_m=cg_dry,
                inertia_kgm2=props.inertia_dry,
            ),
        )
    except ValidationError:
        return None


def _catalog_stage_mass(raw_stage: Any, top_mass: Any) -> Tuple[float, float]:
    stage_mass = raw_stage.get("mass") if isinstance(raw_stage, dict) else None
    dry = None
    prop = None
    if isinstance(stage_mass, dict):
        raw_dry = stage_mass.get("mass_dry_kg")
        raw_prop = stage_mass.get("mass_propellant_kg")
        if isinstance(raw_dry, (int, float)) and not isinstance(raw_dry, bool) and raw_dry > 0.0:
            dry = float(raw_dry)
        if isinstance(raw_prop, (int, float)) and not isinstance(raw_prop, bool) and raw_prop >= 0.0:
            prop = float(raw_prop)
    if isinstance(top_mass, dict):
        raw_dry = top_mass.get("mass_dry_kg")
        raw_prop = top_mass.get("mass_propellant_kg")
        if dry is None and isinstance(raw_dry, (int, float)) and not isinstance(raw_dry, bool) and raw_dry > 0.0:
            dry = float(raw_dry)
        if prop is None and isinstance(raw_prop, (int, float)) and not isinstance(raw_prop, bool) and raw_prop >= 0.0:
            prop = float(raw_prop)
    return dry if dry is not None else 1.0, prop if prop is not None else 0.0


def _catalog_stage_mass_properties(
    raw_stage: Any,
    top_mass: Any,
    *,
    intact_two_stage_configuration: bool = False,
) -> Optional[MassPropertiesSpec]:
    """Build per-stage anchors using the manifest's explicit semantics."""
    stage_mass = raw_stage.get("mass") if isinstance(raw_stage, dict) else None
    mass_block = top_mass if intact_two_stage_configuration else stage_mass
    if not isinstance(mass_block, dict):
        return None

    dry_raw = mass_block.get("mass_dry_kg")
    prop_raw = mass_block.get("mass_propellant_kg")
    cg_dry_raw = mass_block.get("cg_dry_body_m")
    inertia_dry_raw = mass_block.get("inertia_dry")
    inertia_full_raw = mass_block.get("inertia_full")
    if not (
        isinstance(dry_raw, (int, float))
        and not isinstance(dry_raw, bool)
        and isinstance(prop_raw, (int, float))
        and not isinstance(prop_raw, bool)
        and isinstance(cg_dry_raw, list)
        and len(cg_dry_raw) == 3
        and isinstance(cg_dry_raw[0], (int, float))
        and not isinstance(cg_dry_raw[0], bool)
        and isinstance(inertia_dry_raw, dict)
        and isinstance(inertia_full_raw, dict)
    ):
        return None

    try:
        inertia_dry = tuple(
            float(inertia_dry_raw[key]) for key in ("Ixx", "Iyy", "Izz")
        )
        inertia_full = tuple(
            float(inertia_full_raw[key]) for key in ("Ixx", "Iyy", "Izz")
        )
        dry_kg = float(dry_raw)
        propellant_kg = float(prop_raw)
        cg_dry_x_m = float(cg_dry_raw[0])
        cg_full_x_m = resolve_full_cg_x(
            mass_block,
            fallback_dry_cg_x_m=cg_dry_x_m,
        )
        return MassPropertiesSpec(
            wet=_MassAnchor(
                mass_kg=dry_kg + propellant_kg,
                cg_x_m=cg_full_x_m,
                inertia_kgm2=inertia_full,
            ),
            dry=_MassAnchor(
                mass_kg=dry_kg,
                cg_x_m=cg_dry_x_m,
                inertia_kgm2=inertia_dry,
            ),
        )
    except (KeyError, TypeError, ValueError, ValidationError):
        # Catalog fork seeding is best-effort by contract. A malformed stage
        # remains visibly unauthored instead of receiving invented defaults.
        return None


def _aggregate_component_stage_mass_properties(
    stages: List[StageSpec],
) -> Optional[MassPropertiesSpec]:
    """Combine independent stage anchors into the intact stack truth."""
    if not stages or any(stage.mass_properties is None for stage in stages):
        return None

    def combine(anchor_name: Literal["wet", "dry"]) -> _MassAnchor:
        anchors = [
            getattr(stage.mass_properties, anchor_name)  # type: ignore[union-attr]
            for stage in stages
        ]
        total = sum(anchor.mass_kg for anchor in anchors)
        if total <= 0.0:
            raise ValueError("component stack mass must be positive")
        cg_x = sum(anchor.mass_kg * anchor.cg_x_m for anchor in anchors) / total
        inertia = [0.0, 0.0, 0.0]
        for anchor in anchors:
            dx = anchor.cg_x_m - cg_x
            inertia[0] += anchor.inertia_kgm2[0]
            inertia[1] += anchor.inertia_kgm2[1] + anchor.mass_kg * dx * dx
            inertia[2] += anchor.inertia_kgm2[2] + anchor.mass_kg * dx * dx
        return _MassAnchor(
            mass_kg=total,
            cg_x_m=cg_x,
            inertia_kgm2=tuple(inertia),
        )

    try:
        return MassPropertiesSpec(wet=combine("wet"), dry=combine("dry"))
    except (TypeError, ValueError, ValidationError):
        return None


def _read_catalog_thrust_points(csv_path: Path) -> List[Tuple[float, float, Optional[float]]]:
    table = read_csv_path(csv_path)
    normalized = [h.strip().lower() for h in table.header.cells]
    time_idx = next(
        (
            i
            for i, h in enumerate(normalized)
            if h.startswith("time") or h == "t_s"
        ),
        -1,
    )
    thrust_idx = next(
        (
            i
            for i, h in enumerate(normalized)
            if h.startswith("thrust") or h == "thrust_n"
        ),
        -1,
    )
    mdot_idx = next(
        (i for i, h in enumerate(normalized) if h.startswith("mdot")),
        -1,
    )
    if time_idx < 0 or thrust_idx < 0:
        raise CsvTableFormatError(
            f"{csv_path}:{table.header.line_number}: "
            "thrust curve header is missing time/thrust columns"
        )

    points: List[Tuple[float, float, Optional[float]]] = []
    for record in table.rows:
        row = record.cells
        try:
            t_s = float(row[time_idx])
            thrust_n = float(row[thrust_idx])
            mdot = (
                float(row[mdot_idx])
                if mdot_idx >= 0
                and len(row) > mdot_idx
                and row[mdot_idx] != ""
                else None
            )
        except (IndexError, ValueError):
            continue
        points.append((t_s, thrust_n, mdot))
    if len(points) < 2:
        raise ValueError("thrust curve has fewer than 2 valid points")
    return points


def _fork_seed_propulsion(
    rocket_id: str,
    raw_stage: Any,
    stage_name: str,
    top_mass: Any,
    *,
    intact_two_stage_configuration: bool = False,
    catalog_root_override: Optional[Path] = None,
) -> Optional[StagePreviewInput]:
    if not isinstance(raw_stage, dict):
        return None
    propellant_kind = raw_stage.get("propellant")
    if propellant_kind == "coast":
        dry_kg, prop_kg = _catalog_stage_mass(
            {} if intact_two_stage_configuration else raw_stage,
            top_mass,
        )
        try:
            return StagePreviewInput(
                name=stage_name,
                kind="coast",
                dry_mass_kg=dry_kg,
                propellant_mass_kg=prop_kg,
                propulsion_mode="manual",
            )
        except ValidationError:
            return None
    if propellant_kind != "solid":
        return None
    solid = raw_stage.get("solid")
    if not isinstance(solid, dict):
        return None
    csv_name = solid.get("thrust_curve_csv")
    if not isinstance(csv_name, str) or not csv_name.strip():
        return None
    curve_ref = f"{rocket_id}/{csv_name.strip()}"
    dry_kg, prop_kg = _catalog_stage_mass(
        {} if intact_two_stage_configuration else raw_stage,
        top_mass,
    )
    try:
        catalog_root = (
            Path(catalog_root_override)
            if catalog_root_override is not None
            else _catalog_root()
        )
        thrust_n, isp_s, burn_s, _mass_flow, _notes = _preview_from_points(
            _read_catalog_thrust_points(catalog_root / curve_ref),
            prop_kg,
            "catalog thrust curve",
        )
        nozzle_exit = solid.get("nozzle_exit_area_m2")
        nozzle_exit_pressure = solid.get("nozzle_exit_pressure_pa")
        nozzle_exit_station = solid.get("nozzle_exit_station_from_nose_m")
        return StagePreviewInput(
            name=stage_name,
            kind="solid",
            dry_mass_kg=dry_kg,
            propellant_mass_kg=prop_kg,
            solid=SolidStageInput(
                nominal_thrust_N=thrust_n,
                isp_s=isp_s,
                burn_time_s=burn_s,
                nozzle_exit_area_m2=(
                    float(nozzle_exit)
                    if isinstance(nozzle_exit, (int, float)) and not isinstance(nozzle_exit, bool) and nozzle_exit >= 0.0
                    else None
                ),
                nozzle_exit_pressure_pa=(
                    float(nozzle_exit_pressure)
                    if isinstance(nozzle_exit_pressure, (int, float))
                    and not isinstance(nozzle_exit_pressure, bool)
                    and nozzle_exit_pressure > 0.0
                    else None
                ),
                nozzle_exit_station_from_nose_m=(
                    float(nozzle_exit_station)
                    if isinstance(nozzle_exit_station, (int, float))
                    and not isinstance(nozzle_exit_station, bool)
                    and nozzle_exit_station >= 0.0
                    else None
                ),
            ),
            propulsion_mode="curve",
            thrust_curve_ref=curve_ref,
        )
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (HTTPException, OSError, TypeError, ValueError, ValidationError):
        return None


def _fork_seed_stages(
    rocket_id: str,
    raw_stages: List[Any],
    geom: Any,
    top_mass: Any,
    *,
    family: Optional[str] = None,
    stage_mass_semantics: str = COMPONENT_STACK,
    catalog_root_override: Optional[Path] = None,
) -> List[StageSpec]:
    """Build the wizard StageSpec list from the catalog ``stages`` block.

    Structural / sequencing fields and catalog-backed propulsion are seeded.
    The propulsion remains editable on Page 1.3, but starts from the same
    immutable ``thrust_curve.csv`` bytes the catalog uses.
    """
    semantics = normalize_stage_mass_semantics(
        stage_mass_semantics,
        stage_count=len(raw_stages),
        source=f"catalog fork {rocket_id!r}",
    )
    stages: List[StageSpec] = []
    catalog_canard_geom = _fork_seed_canard_geometry(rocket_id, family, geom)
    for i, raw in enumerate(raw_stages):
        if not isinstance(raw, dict):
            continue
        has_following_stage = any(
            isinstance(candidate, dict) for candidate in raw_stages[i + 1 :]
        )
        stage_geom = raw.get("geometry")
        effective_geom = stage_geom if isinstance(stage_geom, dict) else geom
        fin_config, fin_location, fin_count = _fork_seed_fin_geometry(effective_geom)
        raw_fin_set_id = (
            effective_geom.get("fin_set_id")
            if isinstance(effective_geom, dict)
            else None
        )
        fin_set_id = (
            raw_fin_set_id
            if isinstance(raw_fin_set_id, str) and raw_fin_set_id.strip()
            else None
        )
        name = str(raw.get("stage_id") or "").strip()[:64] or f"Stage {i + 1}"
        role = raw.get("role")
        sep = raw.get("separation_mode")
        stage_length_m = (
            stage_geom.get("length_m")
            if isinstance(stage_geom, dict)
            else None
        )
        if not (
            isinstance(stage_length_m, (int, float))
            and not isinstance(stage_length_m, bool)
            and 0.0 < float(stage_length_m) <= 50.0
        ):
            stage_length_m = None
        separation_device = None
        raw_separation_device = raw.get("separation_device")
        if has_following_stage and isinstance(raw_separation_device, dict):
            # Fail loud: a malformed catalog device must never turn into an
            # apparently valid fork with the device silently removed.
            separation_device = SeparationDeviceSpec.model_validate(
                raw_separation_device
            )
        propulsion = _fork_seed_propulsion(
            rocket_id,
            raw,
            name,
            top_mass,
            intact_two_stage_configuration=(
                semantics == CONFIGURATION_SNAPSHOTS and i == 0
            ),
            catalog_root_override=catalog_root_override,
        )
        mass_properties = _catalog_stage_mass_properties(
            raw,
            top_mass,
            intact_two_stage_configuration=(
                semantics == CONFIGURATION_SNAPSHOTS and i == 0
            ),
        )
        try:
            stages.append(
                StageSpec(
                    index=i + 1,
                    name=name,
                    fin_config=fin_config,
                    fin_count=fin_count,
                    fin_location=fin_location,
                    fin_set_id=fin_set_id,
                    canard_geom=(
                        catalog_canard_geom
                        if fin_location in ("canard", "both")
                        else None
                    ),
                    role=role if role in STAGE_ROLES else None,
                    separation_mode=sep if sep in STAGE_SEPARATION_MODES else None,
                    separation_device=separation_device,
                    propulsion=propulsion,
                    mass_properties=mass_properties,
                    length_m=(
                        float(stage_length_m)
                        if stage_length_m is not None
                        else None
                    ),
                )
            )
        except ValidationError:
            continue
    return stages


def _fork_seed_aero_preset(family: Optional[str], fin_location: str) -> AeroPreset:
    if family == "hypersonic_glide_vehicle":
        return "glide"
    if fin_location in ("canard", "both"):
        return "tactical-canard"
    return "tactical-tail"


def _fork_seed_aerodynamics(
    raw: Dict[str, Any],
    props: Any,
) -> Optional[AerodynamicsSpec]:
    """Project catalog aerodynamics into the editable vehicle draft.

    This is the one catalog-to-vehicle projection used by both the fork
    endpoint and the read-only catalog baseline endpoint. Values are read
    from ``rockets._load_yaml``'s validated semantic result where possible;
    raw YAML is consulted only to retain authored-vs-default meaning.
    """
    meta = raw.get("meta")
    geom = raw.get("geometry")
    family = meta.get("family") if isinstance(meta, dict) else None
    if not isinstance(family, str) or family not in CANONICAL_FAMILIES:
        family = None
    fin_location = _fork_seed_fin_geometry(geom)[1]
    aero = raw.get("aero")
    high_mach = (
        aero.get("enable_high_mach_corrections")
        if isinstance(aero, dict)
        else None
    )
    if not isinstance(high_mach, bool):
        # Rule #117 makes this explicit in every root catalog.  Keep the
        # runtime default only for partial legacy fixtures.
        high_mach = True
    sideslip_angle_policy = props.sideslip_angle_policy
    ca_angle_policy = props.ca_angle_policy
    damping_units = props.damping_units
    reference_diameter_m = (
        props.aero_reference_diameter_m
        if isinstance(aero, dict) and "reference_diameter_m" in aero
        else None
    )
    diameter_m = None
    if isinstance(geom, dict):
        raw_diameter = geom.get("diameter_m")
        if isinstance(raw_diameter, (int, float)) and not isinstance(raw_diameter, bool) and raw_diameter > 0.0:
            diameter_m = float(raw_diameter)
    try:
        return AerodynamicsSpec(
            preset=_fork_seed_aero_preset(family, fin_location),
            csv_filename=None,
            csv_grid=None,
            aero_table_overrides=None,
            ca_multiplier=1.0,
            reference_diameter_m=reference_diameter_m,
            sideslip_angle_policy=sideslip_angle_policy,
            ca_angle_policy=ca_angle_policy,
            damping_units=damping_units,
            enable_high_mach_corrections=high_mach,
            high_mach_cone_half_angle_deg=12.0,
            stabilization_mode="fin",
            initial_spin_rate_rad_s=0.0,
            spin_body_diameter_m=diameter_m if diameter_m is not None else 0.127,
            spin_magnus_coefficient=0.30,
            spin_rolling_damping_coefficient=-0.001,
        )
    except ValidationError:
        return None


def _catalog_rocket_draft_seed(
    rocket_id: str,
    name: str,
    *,
    catalog_root_override: Optional[Path] = None,
) -> VehicleDraft:
    """Build an editable draft pre-populated with the catalog rocket's data.

    Returns a ``source='clone'`` draft whose frame / mass / stages / family /
    mission class mirror ``rocket_properties.yaml``. Falls back to the minimal
    name-only seed for any block the manifest lacks or that fails validation,
    so a partial or malformed catalog never breaks the Fork action.
    """
    minimal = VehicleDraft(name=name, source="clone", clone_source=rocket_id)

    from . import rockets  # lazy import — avoids any module import-order cycle

    catalog_root = (
        Path(catalog_root_override)
        if catalog_root_override is not None
        else _catalog_root()
    )
    yaml_path = catalog_root / rocket_id / "rocket_properties.yaml"
    raw = rockets._load_meta_block(yaml_path)
    if not raw:
        return minimal

    kwargs: Dict[str, Any] = {
        "name": name,
        "source": "clone",
        "clone_source": rocket_id,
    }

    meta = raw.get("meta")
    if isinstance(meta, dict):
        family = meta.get("family")
        if isinstance(family, str) and family in CANONICAL_FAMILIES:
            kwargs["family"] = family

    try:
        props = rockets._load_yaml(yaml_path)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Partial / legacy manifest (e.g. a test fixture with only a meta
        # block): physics blocks are skipped and the operator authors Frame
        # and Mass from scratch. Logged — not silenced — so a genuinely
        # malformed catalog manifest is still diagnosable.
        # allow-silent-except: best-effort physics seed, draft still returned (J-CAT-SCEN.FORK-COPIES-DATA)
        logger.info(
            "fork seed: skipping physics for %s (%s: %s)",
            rocket_id,
            type(exc).__name__,
            exc,
        )
        props = None
    if props is not None:
        kwargs["stage_mass_semantics"] = props.stage_mass_semantics
        frame = _fork_seed_frame(props, raw.get("geometry"))
        if frame is not None:
            kwargs["frame"] = frame
        mass = _fork_seed_mass(props, raw.get("mass"))
        if mass is not None:
            kwargs["mass_properties"] = mass
        aero = _fork_seed_aerodynamics(raw, props)
        if aero is not None:
            kwargs["aerodynamics"] = aero
        kwargs["thermal"] = ThermalSpec()

    raw_stages = raw.get("stages")
    if isinstance(raw_stages, list) and raw_stages:
        stages = _fork_seed_stages(
            rocket_id,
            raw_stages,
            raw.get("geometry"),
            raw.get("mass"),
            family=(
                kwargs.get("family")
                if isinstance(kwargs.get("family"), str)
                else None
            ),
            stage_mass_semantics=(
                props.stage_mass_semantics
                if props is not None
                else raw.get("stage_mass_semantics")
            ),
            catalog_root_override=catalog_root,
        )
        if stages:
            kwargs["stages"] = stages
            kwargs["mission_class"] = _fork_seed_staging_for_count(len(stages))
            if (
                kwargs.get("stage_mass_semantics") == COMPONENT_STACK
                and len(stages) > 1
            ):
                aggregate_mass = _aggregate_component_stage_mass_properties(
                    stages
                )
                if aggregate_mass is not None:
                    kwargs["mass_properties"] = aggregate_mass

    try:
        return VehicleDraft(**kwargs)
    except ValidationError:
        return minimal


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


@router.post(
    "",
    response_model=VehicleRecord,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def create_vehicle(
    payload: VehicleDraft,
    actor: str = Depends(current_user),
) -> VehicleRecord:
    """Create a fresh vehicle record + seed it with the provided draft.

    The caller is the owner — only they (or anyone with the right role,
    enforced downstream) can sign or PATCH it. ``createdAt`` and
    ``lastEditedAt`` are stamped here so the wire format is always
    self-consistent regardless of what the caller sent.

    Finding P-2 closure (Rule #13, 2026-05-23): wrapped in try/except
    so any future ``model_validator`` added to ``VehicleRecord`` or
    ``VehicleDraft`` that throws during construction produces a clean
    422 with Pydantic error details — not a bare 500. Mirrors the
    ``patch_vehicle_draft`` try/except pattern for consistency.
    """
    try:
        now = _now()
        # `visited_pages` is server-owned evidence, not caller-authored draft
        # content. A new record always starts with no observed page visits.
        payload.visited_pages = []
        payload.created_at = now
        payload.last_edited_at = now

        record = VehicleRecord(
            id=str(uuid.uuid4()),
            owner_actor=actor,
            draft=payload,
        )
    except ValidationError as exc:
        safe = [
            {
                "loc": list(e.get("loc", [])),
                "msg": str(e.get("msg", "")),
                "type": e.get("type", "value_error"),
            }
            for e in exc.errors()
        ]
        raise HTTPException(status_code=422, detail=safe) from None

    with _LOCK:
        _STORE[record.id] = record
    _persist(record)
    return record


@router.post(
    "/fork",
    response_model=VehicleRecord,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def fork_vehicle(
    body: VehicleForkRequest,
    actor: str = Depends(current_user),
) -> VehicleRecord:
    """Create an unsigned lineage-tracked vehicle variant.

    Catalog forks pin `variantOfRocketId` and preserve `draft.cloneSource`
    so the normal sign path still captures a catalog snapshot. Signed-vehicle
    forks pin `parentVehicleId` and inherit the parent's catalog origin when
    one exists. No catalog file is ever written by this flow.
    """
    now = _now()
    parent_vehicle_id: Optional[str] = None
    variant_of_rocket_id: Optional[str] = None

    if body.source_type == "catalog-rocket":
        rocket_id = body.rocket_id or ""
        if not _catalog_rocket_exists(rocket_id):
            raise HTTPException(
                status_code=404,
                detail={
                    "message": "cannot fork: catalog rocket not found",
                    "reason": "catalog_rocket_not_found",
                    "rocketId": rocket_id,
                },
            )
        base = _catalog_rocket_draft_seed(rocket_id, body.name or rocket_id)
        draft = _fork_draft_from_patch(base, body.draft_patch)
        variant_of_rocket_id = rocket_id
    else:
        vehicle_id = body.vehicle_id or ""
        _ensure_vehicle_approval_reconciliation()
        with _LOCK:
            parent = _STORE.get(vehicle_id)
            parent_snapshot = parent.model_copy(deep=True) if parent else None
        if parent_snapshot is None:
            raise HTTPException(
                status_code=404,
                detail=f"vehicle '{vehicle_id}' not found",
            )
        if parent_snapshot.signed_at is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "cannot fork: parent vehicle is not signed",
                    "reason": "parent_vehicle_not_signed",
                    "vehicleId": vehicle_id,
                },
            )
        base = parent_snapshot.draft.model_copy(deep=True)
        if body.name:
            base.name = body.name
        draft = _fork_draft_from_patch(base, body.draft_patch)
        parent_vehicle_id = parent_snapshot.id
        variant_of_rocket_id = (
            parent_snapshot.variant_of_rocket_id
            or parent_snapshot.draft.clone_source
        )

    if body.name:
        draft.name = body.name
    # Forking content is not visiting the child wizard. Never inherit the
    # parent's completion evidence or accept it through draft_patch.
    draft.visited_pages = []
    draft.created_at = now
    draft.last_edited_at = now

    try:
        record = VehicleRecord(
            id=str(uuid.uuid4()),
            owner_actor=actor,
            draft=draft,
            parent_vehicle_id=parent_vehicle_id,
            variant_of_rocket_id=variant_of_rocket_id,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from None

    with _LOCK:
        _STORE[record.id] = record
    _persist(record)
    return record


@router.get(
    "/catalog/{rocket_id}/draft-seed",
    response_model=VehicleDraft,
    response_model_by_alias=True,
)
def get_catalog_vehicle_draft_seed(rocket_id: str) -> VehicleDraft:
    """Return the exact catalog projection used by ``POST /fork``.

    The browser must not rebuild a comparison baseline through an independent
    YAML-to-draft adapter: that previously produced phantom modifications when
    the two adapters disagreed about wings or aerodynamic semantics.
    """
    if not _catalog_rocket_exists(rocket_id):
        raise HTTPException(
            status_code=404,
            detail={
                "message": "catalog vehicle draft seed not found",
                "reason": "catalog_rocket_not_found",
                "rocketId": rocket_id,
            },
        )

    from . import rockets

    raw = rockets._load_meta_block(
        _catalog_root() / rocket_id / "rocket_properties.yaml"
    )
    meta = raw.get("meta") if isinstance(raw, dict) else None
    display_name = (
        meta.get("display_name")
        if isinstance(meta, dict) and isinstance(meta.get("display_name"), str)
        else rocket_id
    )
    return _catalog_rocket_draft_seed(rocket_id, display_name)


@router.get(
    "",
    response_model=List[VehicleRecord],
    response_model_by_alias=True,
)
def list_vehicles(
    family: Optional[VehicleFamily] = Query(default=None),
    signed: Optional[bool] = Query(default=None),
    owner: Optional[str] = Query(default=None),
    dedupe_by_hash: bool = Query(default=False),
) -> List[VehicleRecord]:
    """Read-only listing (no auth — Stage 1 review screens need it)."""
    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        records = list(_STORE.values())
    if family is not None:
        records = [r for r in records if r.draft.family == family]
    if signed is not None:
        records = [r for r in records if (r.signed_at is not None) == signed]
    if owner is not None:
        records = [r for r in records if r.owner_actor == owner]
    # Newest first — most recent edit wins.
    records.sort(
        key=lambda r: r.draft.last_edited_at or r.draft.created_at or _now(),
        reverse=True,
    )
    if dedupe_by_hash:
        deduped: List[VehicleRecord] = []
        seen_hashes: set[str] = set()
        for record in records:
            if record.signed_at is not None and record.signed_hash is not None:
                if record.signed_hash in seen_hashes:
                    continue
                seen_hashes.add(record.signed_hash)
            deduped.append(record)
        records = deduped
    return records


@router.get(
    "/{vehicle_id}",
    response_model=VehicleRecord,
    response_model_by_alias=True,
)
def get_vehicle(vehicle_id: str) -> VehicleRecord:
    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        rec = _STORE.get(vehicle_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"vehicle '{vehicle_id}' not found"
        )
    return rec


@router.get(
    "/{vehicle_id}/execution-authority",
    response_model=VehicleExecutionAuthority,
    response_model_by_alias=True,
)
def get_vehicle_execution_authority(
    vehicle_id: str,
) -> VehicleExecutionAuthority:
    """Return a vehicle only after the exact simulation authority check.

    Stage 2/4 uses this endpoint instead of interpreting UUID/sign fields in
    the browser.  The helper is imported locally to avoid a module-import
    cycle while preserving one verifier for REST, WebSocket, and UI reads.
    """

    from ._run_request_resolution import (
        verify_signed_vehicle_execution_authority,
    )

    record, _catalog_archive = verify_signed_vehicle_execution_authority(
        vehicle_id
    )
    return VehicleExecutionAuthority(record=record)


@router.patch(
    "/{vehicle_id}/draft",
    response_model=VehicleRecord,
    response_model_by_alias=True,
)
def patch_vehicle_draft(
    vehicle_id: str,
    patch: Dict[str, Any],
    actor: str = Depends(current_user),
    if_match: Optional[str] = Header(
        None,
        alias="If-Match",
        description=(
            "Rule #71 (Mutation Concurrency) optimistic concurrency guard. "
            "When provided, the server rejects the PATCH with HTTP 409 if "
            "the stored draft's version no longer matches — protecting "
            "against the SG-7 race: Tab B PATCHes while Tab A's last "
            "GET was at an older version, so Tab B would otherwise clobber "
            "Tab A's intermediate edits. The frontend `useVehicleStore` "
            "always sends this (= `serverVersion` from the last response); "
            "external API callers may omit it (server treats absence as "
            "'no concurrency check' for pre-J-R7.RULE71.1 compatibility)."
        ),
    ),
) -> VehicleRecord:
    """Merge a partial draft into the stored record.

    Patch shape: any subset of camelCase ``VehicleDraft`` fields. The
    server re-validates the *full* merged draft on each call so cross
    validators (clone-consistency, stage uniqueness, dry≤wet) cannot
    be bypassed by piecemeal edits.

    Refuses to touch a signed draft (409). Bumps ``version``.
    """
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(status_code=400, detail="patch body must be a non-empty object")
    if "visitedPages" in patch or "visited_pages" in patch:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "visited pages are server-owned evidence",
                "reason": (
                    "record page opens through POST /visits/{page_slug}; "
                    "the generic draft PATCH cannot assert or bulk-edit visits"
                ),
                "rule": "Rule #82 — Completion-Ratio Transparency",
            },
        )

    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        rec = _STORE.get(vehicle_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"vehicle '{vehicle_id}' not found"
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail=_vehicle_conflict_detail(
                    code="record_frozen",
                    message="vehicle draft is signed and frozen",
                    reason=(
                        "Signed vehicle physics are immutable. Fork the record "
                        "to author a new variant."
                    ),
                    rule="Rule #50 — signed workflow gate",
                    stored_version=rec.version,
                ),
            )

        # Rule #71 (Mutation Concurrency Discipline) — SG-7 closure
        # (J-R7.RULE71.1). Optimistic concurrency: if the caller's
        # `If-Match` header is set and lower than the stored version,
        # another writer (another tab, another session) raced ahead.
        # Refuse the PATCH explicitly — applying it would clobber the
        # other writer's edits silently (lost-update anomaly).
        #
        # Mirrors the Rule #70 sign-time check (`SignRequest.expected_version`)
        # but at the mutation layer. The two-pronged defense:
        #   * Tab editing a draft sends `If-Match: <version>` on PATCH;
        #     a stale client gets 409 BEFORE the write lands.
        #   * Even if the PATCH races through, the subsequent Sign call
        #     (Rule #70) still checks `expected_version` on a separate
        #     wire — the operator can't seal stale bytes either way.
        #
        # `<` not `!=` so we tolerate a client that briefly believes it's
        # ahead of the server (rare network reorder); only TRULY-stale
        # callers trip the 409.
        if if_match is not None:
            try:
                # RFC 7232 If-Match values are quoted ETags; accept both
                # `"3"` and bare `3` for ergonomic clients.
                expected = int(if_match.strip().strip('"'))
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "If-Match must be an integer version "
                        "(Rule #71 OCC guard)"
                    ),
                )
            if expected < 1:
                raise HTTPException(
                    status_code=400,
                    detail="If-Match version must be >= 1",
                )
            if expected < rec.version:
                raise HTTPException(
                    status_code=409,
                    detail=_vehicle_conflict_detail(
                        code="version_conflict",
                        message=(
                            "patch blocked: draft version mismatch "
                            "(concurrent edit detected)"
                        ),
                        reason=(
                            f"client expected version {expected}, server "
                            f"has {rec.version} — refetch the draft to "
                            f"see the latest changes, then re-apply your "
                            f"edits."
                        ),
                        rule=(
                            "Rule #71 — Mutation Concurrency Discipline"
                        ),
                        stored_version=rec.version,
                        expected_version=expected,
                    ),
                )

        try:
            new_draft = _merge_patch(rec, patch)
        except ValidationError as exc:
            # Pydantic's ``errors()`` may embed non-JSON-safe objects in the
            # ``ctx`` (e.g. the original ``ValueError`` that fired the
            # cross-validator). Stringify everything so FastAPI's JSON
            # encoder can render the 422 response.
            safe = [
                {
                    "loc": list(e.get("loc", [])),
                    "msg": str(e.get("msg", "")),
                    "type": e.get("type", "value_error"),
                }
                for e in exc.errors()
            ]
            raise HTTPException(status_code=422, detail=safe) from None

        new_draft.created_at = rec.draft.created_at
        new_draft.last_edited_at = _now()
        rec.draft = new_draft
        rec.version += 1
    _persist(rec)
    return rec


@router.post(
    "/{vehicle_id}/visits/{page_slug}",
    response_model=VehiclePageVisitReceipt,
    response_model_by_alias=True,
)
def record_vehicle_page_visit(
    vehicle_id: str,
    page_slug: str,
    actor: str = Depends(current_user),
) -> VehiclePageVisitReceipt:
    """Record one explicit Stage-1 page-visit notification durably.

    Visits are additive and idempotent. They deliberately do not bump the
    physics OCC version: a route-open cannot conflict with an authored-value
    PATCH, and the generic PATCH is forbidden from writing this field. This
    proves an authenticated event was accepted; it does not claim the server
    can independently observe browser rendering.
    """

    if page_slug not in VEHICLE_AUTHORING_PAGES:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "unknown vehicle authoring page",
                "page_slug": page_slug,
                "allowed": sorted(VEHICLE_AUTHORING_PAGES),
                "rule": "Rule #82 — Completion-Ratio Transparency",
            },
        )

    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        rec = _STORE.get(vehicle_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"vehicle '{vehicle_id}' not found"
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail=_vehicle_conflict_detail(
                    code="record_frozen",
                    message="vehicle draft is signed and frozen",
                    reason="A signed vehicle cannot acquire new authoring evidence.",
                    rule="Rule #82 — Completion-Ratio Transparency",
                    stored_version=rec.version,
                ),
            )

        now = _now()
        candidate = rec.model_copy(deep=True)
        next_pages = sorted(
            set(_authoritative_visited_pages(vehicle_id)) | {page_slug}
        )
        candidate.draft.visited_pages = next_pages
        data = candidate.model_dump_json(by_alias=True)
        with _db_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO vehicle_page_visits "
                "(vehicle_id, page_slug, actor, visited_at) VALUES (?, ?, ?, ?)",
                (vehicle_id, page_slug, actor, now.isoformat()),
            )
            row = conn.execute(
                "SELECT visited_at FROM vehicle_page_visits "
                "WHERE vehicle_id = ? AND page_slug = ?",
                (vehicle_id, page_slug),
            ).fetchone()
            conn.execute(
                "INSERT OR REPLACE INTO vehicles (id, data, updated_at) "
                "VALUES (?, ?, ?)",
                (candidate.id, data, now.isoformat()),
            )
        if row is None:  # pragma: no cover — transaction invariant
            raise RuntimeError("vehicle page visit insert did not persist")
        _STORE[vehicle_id] = candidate

    return VehiclePageVisitReceipt(
        vehicle_id=vehicle_id,
        page_slug=page_slug,
        visited_at=datetime.fromisoformat(str(row[0])),
        visited_pages=next_pages,
    )


@router.post(
    "/{vehicle_id}/sign",
    response_model=VehicleRecord,
    response_model_by_alias=True,
)
def sign_vehicle(
    vehicle_id: str,
    body: SignRequest,
    actor: str = Depends(require_role("approver", "flight_director")),
) -> VehicleRecord:
    """Finalize + freeze the draft.

    On success:
      * ``signedAt`` / ``signedBy`` / ``signedHash`` are populated
      * an ``approve`` row is appended to the audit chain (DAL C
        evidence trail).
      * subsequent PATCH calls return 409.

    Requires an approver or flight director.  The default development
    ``operator`` account carries both roles (plus engineer and viewer).

    Rejects (400) when the canonical Stage-1 vehicle contract is incomplete;
    the response carries the ``gaps`` list so the UI can highlight missing
    identity, geometry, propulsion, mass, aero, or thermal authority.
    """
    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        rec = _STORE.get(vehicle_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"vehicle '{vehicle_id}' not found"
            )
        if rec.signed_at is not None and _matching_vehicle_approval_exists(rec):
            # Network-response loss after a successful commit must be safely
            # retryable.  The original approver receives the already-sealed
            # record and no second audit row is appended.
            if rec.signed_by == actor:
                return rec
            raise HTTPException(
                status_code=409,
                detail=_vehicle_conflict_detail(
                    code="already_signed",
                    message="vehicle is already signed",
                    reason=(
                        "The sign action is blocked because this record is "
                        "already sealed."
                    ),
                    rule="Rule #50 — signed workflow gate",
                    stored_version=rec.version,
                ),
            )
        if rec.signed_at is not None:
            # A prior process/power interruption may have persisted the
            # vehicle candidate but not its approval row.  It is not signed
            # authority.  Restore the authored draft and continue this request
            # as a fresh sign instead of stranding it behind already_signed.
            rec = _unsigned_projection(rec)
            _restore_unsigned_record_after_failed_audit(rec)
            _STORE[vehicle_id] = rec
            logger.error(
                "recovered interrupted vehicle sign before retry "
                "(vehicle_id=%s)",
                vehicle_id,
            )

        # Rule #70 (Workflow Atomicity Discipline) — SG-6 closure
        # (J-R7.RULE70.1). Optimistic concurrency: if the caller's
        # `expected_version` is set and lower than the stored version,
        # another writer raced ahead (concurrent PATCH from another tab,
        # or our own in-flight save landed AFTER the operator clicked
        # Sign). Refuse the sign explicitly — silently signing the
        # newer state would mean the operator approved bytes they
        # never saw.
        #
        # Defense-in-depth with the frontend: `useVehicleStore` checks
        # `flush()` return value first so the typical operator never
        # hits this; the server-side check catches the residual cases
        # (external API client, store bypass, race in the network
        # layer). We compare `<` not `!=` so the server is tolerant of
        # a stale-but-equal client that simply hadn't observed an
        # interim no-op tick — only a true behind-the-server caller
        # triggers the 409.
        if (
            body.expected_version is not None
            and body.expected_version < rec.version
        ):
            raise HTTPException(
                status_code=409,
                detail=_vehicle_conflict_detail(
                    code="version_conflict",
                    message=(
                        "sign blocked: draft version mismatch "
                        "(concurrent edit detected)"
                    ),
                    reason=(
                        f"client expected version {body.expected_version}, "
                        f"server has {rec.version} — reload the page to pick "
                        f"up the latest, review the new state, then sign again."
                    ),
                    rule="Rule #70 — Workflow Atomicity Discipline",
                    stored_version=rec.version,
                    expected_version=body.expected_version,
                ),
            )

        gaps = _check_completeness(rec.draft)
        if gaps:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "vehicle draft is incomplete",
                    "gaps": [g.model_dump(by_alias=True) for g in gaps],
                },
            )

        # J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio
        # Transparency). Compute the visit projection BEFORE touching the
        # manifest so the same numbers (a) drive the gate decision and
        # (b) get frozen into the audit trail. Refuse a partial sign
        # unless the caller explicitly acknowledges: silently freezing a
        # vehicle whose operator skipped (e.g.) the aero + thermal pages —
        # while the readiness checklist shows the 5 mandatory items green —
        # is the founding Rule #82 scenario (the skipped pages fall back to
        # heuristic defaults the operator never reviewed).
        #
        # Fail-loud (Rule #13) with a structured envelope mirroring
        # `sign_simulation_scenario` so the wizard renders the missing-pages list and
        # a CLI/notebook caller sees the same diagnostic.
        # Never sign the browser-carried projection. Rebuild completion from
        # durable route-open evidence at the authority boundary.
        rec.draft.visited_pages = _authoritative_visited_pages(rec.id)
        completion_ratio = _build_completion_ratio(rec.draft)
        if completion_ratio.ratio < 1.0 and not body.acknowledge_partial:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        "sign blocked: vehicle authoring incomplete "
                        "(Rule #82 — Completion-Ratio Transparency)"
                    ),
                    "reason": (
                        f"operator visited "
                        f"{len(completion_ratio.visited_pages)} of "
                        f"{completion_ratio.total_pages} authoring pages — "
                        f"the {len(completion_ratio.skipped_pages)} skipped "
                        f"page(s) would silently fall back to defaults. "
                        f"Visit them, OR re-issue this Sign with "
                        f"`acknowledgePartial=true` to seal a partial "
                        f"vehicle explicitly (the acknowledgement is frozen "
                        f"into the audit trail so the certification reviewer "
                        f"knows which pages were skipped on purpose)."
                    ),
                    "rule": "Rule #82 — Completion-Ratio Transparency",
                    "visited_pages": completion_ratio.visited_pages,
                    "skipped_pages": completion_ratio.skipped_pages,
                    "total_pages": completion_ratio.total_pages,
                    "ratio": completion_ratio.ratio,
                    "remediation": (
                        "open the skipped pages and adjust any defaults you "
                        "accept (or accept them by leaving the page) before "
                        "re-signing, OR re-issue Sign with "
                        "acknowledgePartial=true to seal explicitly."
                    ),
                },
            )

        # J-R7.RULE67.1 — capture the full provenance manifest BEFORE
        # populating the hash so a missing/empty cloneSource catalog
        # rejects the sign loudly (Rule #13) instead of silently freezing
        # a hash that nothing can reproduce.
        #
        # J-R7.RULE68.1 — the snapshot helper now runs a Rule #68
        # `verify_rocket_integrity()` check first; a tampered catalog
        # raises ``CatalogTamperedError`` (subclass of
        # ``CatalogIntegrityError``) which we translate into a distinct
        # HTTP 422 so the operator sees "catalog was modified after CI"
        # vs "cloneSource catalog missing" — different remediation
        # paths.
        try:
            manifest = _build_sign_manifest(
                rec.draft, completion_ratio=completion_ratio
            )
        except CatalogNotFoundError as exc:
            # J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — branch the
            # error copy by lineage arm so the operator sees an
            # honest gap. Pre-plan every sign failure said
            # "cloneSource catalog missing" — false on the
            # family-default arm where cloneSource is null and the
            # rep came from the family-default representative.
            _lineage_label = (
                rec.draft.physics_lineage.kind
                if rec.draft.physics_lineage is not None
                else (
                    "library-clone"
                    if rec.draft.clone_source is not None
                    else "execution-fallback"
                )
            )
            if _lineage_label == "family-default":
                _msg = (
                    "cannot sign: family-default representative catalog missing"
                )
            elif _lineage_label == "execution-fallback":
                _msg = "cannot sign: execution fallback catalog missing"
            else:
                _msg = "cannot sign: cloneSource catalog missing"
            raise HTTPException(
                status_code=422,
                detail={
                    "message": _msg,
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "lineage_kind": _lineage_label,
                },
            ) from exc
        except CatalogEmptyError as exc:
            _lineage_label = (
                rec.draft.physics_lineage.kind
                if rec.draft.physics_lineage is not None
                else (
                    "library-clone"
                    if rec.draft.clone_source is not None
                    else "execution-fallback"
                )
            )
            if _lineage_label == "family-default":
                _msg = (
                    "cannot sign: family-default representative catalog is empty"
                )
            elif _lineage_label == "execution-fallback":
                _msg = "cannot sign: execution fallback catalog is empty"
            else:
                _msg = "cannot sign: cloneSource catalog is empty"
            raise HTTPException(
                status_code=422,
                detail={
                    "message": _msg,
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "lineage_kind": _lineage_label,
                },
            ) from exc
        except _provenance.BuildEnvironmentError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance is unavailable or "
                        "does not match the deployed artifacts"
                    ),
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "remediation": (
                        "restore the loaded C++/deployed WASM artifacts and "
                        "correct any JIHAD_* identity pin, then retry. No "
                        "vehicle signature was written."
                    ),
                },
            ) from exc
        except catalog_integrity.CatalogTamperedError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "cannot sign: catalog tampered (manifest drift)",
                    "reason": str(exc),
                    "rule": "Rule #68 — Source-of-Truth Integrity",
                    "remediation": (
                        "Investigate the drift via `python3 tools/check_catalog_integrity.py "
                        "--report`. If the change is intentional, regenerate the manifest "
                        "via `python3 tools/build_catalog_manifest.py --write` AFTER review."
                    ),
                },
            ) from exc
        except catalog_integrity.CatalogManifestMissingError as exc:
            # Only reached when JIHAD_CATALOG_STRICT=1; dev shells skip
            # the check entirely so this branch is production-only.
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "catalog integrity manifest not found (strict mode)",
                    "reason": str(exc),
                    "rule": "Rule #68 — Source-of-Truth Integrity",
                    "remediation": (
                        "Regenerate via `python3 tools/build_catalog_manifest.py --write` "
                        "in the deployment image."
                    ),
                },
            ) from exc

        try:
            confirmed_build_environment = _provenance.build_environment()
        except _provenance.BuildEnvironmentError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance changed during sign"
                    ),
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                },
            ) from exc
        build_environment_drift = _provenance.compare_build_environments(
            manifest.build_environment, confirmed_build_environment
        )
        if build_environment_drift:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance changed during sign"
                    ),
                    "reason": "; ".join(build_environment_drift),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "remediation": (
                        "wait for the deployment/rebuild to finish, restart "
                        "from one trusted build, then retry"
                    ),
                },
            )

        catalog_snapshot = manifest.catalog_snapshot
        if catalog_snapshot is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "cannot sign: runtime catalog baseline was not captured",
                    "reason": (
                        "Every signed vehicle, including a scratch draft, "
                        "must seal the exact catalog bytes used by execution."
                    ),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                },
            )
        try:
            physical_validation_assessments = physical_validation.enforce_artifacts(
                [catalog_snapshot.catalog_id],
                action="sign",
                context="vehicles.sign",
                failure_mode="advisory",
            )
        except physical_validation.PhysicalValidationRefused as exc:
            raise HTTPException(status_code=422, detail=exc.detail) from exc
        except physical_validation.PhysicalValidationRegistryError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "rule": "Rule #95 — Physical Validation Provenance Discipline",
                    "message": "cannot sign: physical-validation registry is unavailable",
                    "reason": str(exc),
                    "remediation": (
                        "Restore and validate docs/system/"
                        "PHYSICAL_VALIDATION_LEVELS.yaml, then retry."
                    ),
                },
            ) from exc
        physical_validation_failures = sorted(
            (
                assessment
                for assessment in physical_validation_assessments
                if not assessment.meets_minimum
            ),
            key=lambda assessment: assessment.artifact_id,
        )
        physical_validation_note = ""
        if physical_validation_failures:
            physical_validation_note = " physicalValidationAdvisory=[" + ",".join(
                f"{assessment.artifact_id}:{assessment.current_level}"
                f"<{assessment.required_level}"
                for assessment in physical_validation_failures
            ) + "]"
        try:
            catalog_archive = _capture_catalog_archive(catalog_snapshot)
        except SignedCatalogArchiveError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "cannot sign: catalog changed during capture",
                    "reason": str(exc),
                    "rule": "Rules #13/#67 — fail-loud atomic sign capture",
                },
            ) from exc

        unsigned_record = rec.model_copy(deep=True)
        candidate = rec.model_copy(deep=True)
        candidate.signed_manifest = manifest
        candidate.signed_hash = _manifest_hash(manifest)
        # J-R7.RULE78.1 (Rule #78) — stamp the algorithm version that
        # produced ``signed_hash`` so a future bump (with migration)
        # can co-exist with legacy v1 records. The default on the
        # field is also CURRENT_MANIFEST_HASH_VERSION, so this line
        # is currently a no-op on the wire — kept explicit so a
        # future maintainer who bumps the constant doesn't forget to
        # stamp newly-signed records.
        candidate.signed_hash_algorithm_version = (
            _hash_stability.CURRENT_MANIFEST_HASH_VERSION
        )
        candidate.signed_at = _now()
        candidate.signed_by = actor

        # Durable-atomic publish: persist the detached candidate before
        # replacing the live object. A SQLite failure leaves `_STORE`
        # byte-for-byte unsigned instead of leaking an in-memory signature.
        _persist_signed_record_with_catalog(
            candidate,
            catalog_snapshot,
            catalog_archive,
        )
        rec = candidate

        # The vehicle endpoint is the sole approval authority for Stage 1.
        # Keep the vehicle lock until the one audit row is durable.  If the
        # append fails, restore both the unsigned record and its empty catalog
        # archive before releasing the lock, so no caller can observe a
        # half-approved vehicle or get stranded behind ``already_signed``.
        catalog_note = ""
        if rec.signed_manifest and rec.signed_manifest.catalog_snapshot:
            snap = rec.signed_manifest.catalog_snapshot
            catalog_note = (
                f" catalog={snap.catalog_id} files={len(snap.files)} "
                f"rootSha256={snap.root_sha256[:16]}…"
            )
        completion_note = (
            f" completion={len(completion_ratio.visited_pages)}/"
            f"{completion_ratio.total_pages}"
        )
        if completion_ratio.skipped_pages:
            completion_note += (
                f" skipped=[{','.join(completion_ratio.skipped_pages)}] "
                f"acknowledged={body.acknowledge_partial}"
            )
        try:
            # A prior process may have durably appended this exact approval
            # and then died before publishing the vehicle cache. Reuse that
            # evidence instead of creating a second operator decision.
            if not _matching_vehicle_approval_exists(candidate):
                audit.append_internal(
                    actor=actor,
                    stageId="vehicle",
                    pageNumber="1.9",
                    action="approve",
                    summary=body.summary or f"Vehicle '{rec.draft.name}' signed",
                    artifactHash=rec.signed_hash,
                    notes=(
                        f"vehicle_id={rec.id} version={rec.version}"
                        f"{catalog_note}{completion_note}"
                        f"{physical_validation_note}"
                    ),
                )
        except Exception:
            try:
                _restore_unsigned_record_after_failed_audit(unsigned_record)
                _STORE[vehicle_id] = unsigned_record
            except Exception:
                logging.getLogger(__name__).critical(
                    "vehicle sign rollback failed after audit append failure "
                    "(vehicle_id=%s)",
                    vehicle_id,
                    exc_info=True,
                )
                raise
            raise
        _STORE[vehicle_id] = candidate
        return rec


@router.get(
    "/{vehicle_id}/verify-provenance",
    response_model=ProvenanceVerification,
    response_model_by_alias=True,
)
def verify_provenance(
    vehicle_id: str,
    actor: str = Depends(current_user),  # noqa: ARG001 — auth gate only
) -> ProvenanceVerification:
    """Rebuild the catalog snapshot NOW + diff against the snapshot
    captured at sign time (Rule #67 — Artifact Provenance Discipline).

    Returns:
      * ``ok=True``  ⇒ the live catalog matches the captured snapshot
        byte-for-byte; a re-clone right now reproduces the signed
        simulation. DO-178C §11.14 reproducibility holds.
      * ``ok=False`` + ``reason="not signed yet"`` ⇒ the record exists
        but has never been through `POST /sign`. No drift check
        applicable.
      * ``ok=False`` when a signed record is missing its required manifest.
      * ``ok=False`` + ``reason="from-scratch design (no cloneSource)"``
        ⇒ the record did not depend on a catalog rocket.
      * ``ok=False`` + ``reason="catalog folder no longer exists"`` ⇒
        someone deleted the rocket from the fleet after sign. The
        captured snapshot is the only remaining record of its state.
      * ``ok=False`` + populated ``drift[]`` ⇒ N files added /
        removed / modified since sign. The simulation a re-clone
        would produce now would differ from the one signed —
        Rule #67 contract violated, the signature can no longer be
        used as evidence of a specific physical configuration.

    The endpoint is read-only — it never mutates the captured
    snapshot, never re-signs, never `_persist()`s. It exists so an
    auditor / regulator / certification reviewer can probe reproducibility
    on demand without writing code."""
    _ensure_vehicle_approval_reconciliation()
    with _LOCK:
        rec = _STORE.get(vehicle_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"vehicle '{vehicle_id}' not found"
        )
    if rec.signed_at is None:
        return _vehicle_provenance_result(rec, ok=False, reason="not signed yet")
    if rec.signed_manifest is None:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason="signed manifest is absent from a signed vehicle record",
        )
    binding_issues = signed_record_provenance_issues(rec)
    if binding_issues:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason=(
                "vehicle provenance invalid: "
                + "; ".join(binding_issues)
                + " — investigate and fork/re-sign from a trusted artifact"
            ),
        )
    try:
        live_env = _provenance.build_environment()
    except _provenance.BuildEnvironmentError as exc:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason=f"current build_environment unavailable: {exc}",
        )
    live_issues = signed_record_provenance_issues(
        rec, current_environment=live_env
    )
    if live_issues:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason="vehicle provenance invalid: " + "; ".join(live_issues),
        )
    captured = rec.signed_manifest.catalog_snapshot
    if captured is None:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason="from-scratch design (no cloneSource) — no catalog snapshot to verify",
        )
    try:
        current = _build_catalog_snapshot(captured.catalog_id)
    except CatalogNotFoundError:
        return _vehicle_provenance_result(
            rec,
            ok=False,
            reason=(
                f"catalog folder '{captured.catalog_id}' no longer exists "
                f"on disk — the only record of its state is the captured snapshot"
            ),
            catalog_id=captured.catalog_id,
            captured_root_sha256=captured.root_sha256,
            current_root_sha256=None,
        )
    if current.root_sha256 == captured.root_sha256:
        return _vehicle_provenance_result(
            rec,
            ok=True,
            catalog_id=captured.catalog_id,
            captured_root_sha256=captured.root_sha256,
            current_root_sha256=current.root_sha256,
        )
    # Drift detected — enumerate per-file so the operator can see WHICH
    # files moved (often only one CSV is the culprit; flagging the whole
    # catalog as "drifted" without saying which file isn't actionable).
    captured_by_path = {f.path: f for f in captured.files}
    current_by_path = {f.path: f for f in current.files}
    drift_rows: List[ProvenanceDrift] = []
    for path in sorted(set(captured_by_path) | set(current_by_path)):
        cap = captured_by_path.get(path)
        cur = current_by_path.get(path)
        if cap is None:
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="added",
                    captured_sha256=None,
                    current_sha256=cur.sha256,
                )
            )
        elif cur is None:
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="removed",
                    captured_sha256=cap.sha256,
                    current_sha256=None,
                )
            )
        elif cap.sha256 != cur.sha256:
            drift_rows.append(
                ProvenanceDrift(
                    path=path,
                    change_kind="modified",
                    captured_sha256=cap.sha256,
                    current_sha256=cur.sha256,
                )
            )
    return _vehicle_provenance_result(
        rec,
        ok=False,
        reason=(
            f"catalog '{captured.catalog_id}' drifted: "
            f"{len(drift_rows)} file(s) changed"
        ),
        catalog_id=captured.catalog_id,
        captured_root_sha256=captured.root_sha256,
        current_root_sha256=current.root_sha256,
        drift=drift_rows,
    )
