"""J-R7.RULE79.1 — Opaque Field Discipline (Rule #79).

Typed companion to the 4 ``Optional[Dict[str, Any]]`` fields on
:class:`missions.SimulationScenarioDraft` (``trajectory`` / ``environment`` /
``constraints`` / ``success``). Each field gets a Pydantic
sub-model here that names every key the wizard, the run pipeline,
and the runtime/reference pipeline legitimately reads or writes.

Why this exists (D-MIS-9 founding, 2026-06-04)
==============================================

The 4 fields persist as opaque dicts on the server because the wizard
authors them page-by-page and a partial draft must round-trip without
the Pydantic boundary 422'ing on a half-typed payload. The trade-off
that bit us: **inside an opaque dict, the** ``extra="forbid"`` **of
:class:`_aliasing.CamelAliasModel` does NOT apply, and** ``Any``
**accepts every shape**. So a typo in a key name (``missDistance_m``
vs ``miss_distance_m``) was admitted server-side, the run pipeline
read the missing key and silently fell back to a default, and the
mistake stayed latent until a downstream consumer noticed weeks later.

Historic ``loadDraft`` migrations on the frontend are the receipts: each one
had to be added *after* schema drift was observed in the wild. The pattern was
reactive every time.

What this module does
=====================

For each opaque dict, we declare a Pydantic ``BaseModel`` (NOT
``CamelAliasModel`` — these are inner shapes, not wire-level
camelCase contracts) that names the legitimate keys with their
expected types. The model is constructed with ``extra="forbid"`` so
any unknown key is rejected loud (Rule #13 fail-loud).

The ``validate_*`` helpers below are intentionally **non-strict by
default**: a draft that lacks the dict entirely (``None``) round-trips
unchanged, and a draft with an unknown legacy key surfaces a
``ValueError`` listing the offender so the migration registry
(:mod:`OPAQUE_FIELD_MIGRATIONS.yaml`) tells the operator (and the CI
gate) what to do. The validators are wired into
:class:`missions.SimulationScenarioDraft` via four ``@field_validator`` hooks
that activate after the ordinary per-key checks have passed.

Coverage note
-------------

The inner schemas are deliberately **conservative**: every key that
*any* consumer in the codebase reads is named, plus the keys the
wizard writes today (even when nothing downstream reads them yet —
those are operator-authored audit fields, e.g. the recovery zone
geometry on Page 2.8). Adding a new inner key requires touching this
module + bumping the registry — the same one-line gate
:mod:`tools.check_opaque_fields` enforces.

The 4 inner types are stable enough that the wizard's TypeScript
interfaces can mirror them in a follow-up session
(``J-R7.RULE79.WIDER-SWEEP.TS``). For now they live server-side as
the authoritative schema; the TS interfaces (in
``web/src/views/stage2/Page26Trajectory.vue``,
``Page27Environment.vue``, ``Page28Constraints.vue``,
``Page29Success.vue``) are still local view-state shapes — Rule
#23 promotion is the wider-sweep ticket.

@req SR-RULE79-001 Rule #79 — opaque field discipline
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    model_validator,
)

from .reference_trajectory import FixedChoice3GeneratorSettings

from .reference_runtime_acceptance import (
    GuidanceReferenceRuntimeAcceptance,
)


# ---------------------------------------------------------------------------
# Common config — opaque inner types are forbid-strict to detect drift.
# ---------------------------------------------------------------------------

class _InnerType(BaseModel):
    """Base class for every opaque-field inner type.

    ``extra="forbid"`` is the whole point: any unknown key raises a
    ``ValidationError`` so the D-MIS-9 silent drift becomes loud
    (Rule #13 + Rule #79). We deliberately do NOT inherit from
    :class:`_aliasing.CamelAliasModel` because these are inner
    shapes, not cross-language wire contracts — the parent
    :class:`SimulationScenarioDraft` already handles the snake↔camel
    translation at the boundary.
    """

    model_config = ConfigDict(
        extra="forbid",  # Rule #79 — typo / drift = ValueError
        populate_by_name=True,
    )


# ---------------------------------------------------------------------------
# trajectory — Page 2.9 (generated reference authority)
# ---------------------------------------------------------------------------
#
# Authored by ``Page26Trajectory.vue::TrajectoryConfig``. Retired geometric
# reachability-screen keys are tolerated only while reading historical records;
# no runtime or sign gate consumes them.
# ---------------------------------------------------------------------------


class TrajectoryDict(_InnerType):
    """Generated-reference candidate and explicit GNC adoption (Page 2.9)."""

    # Page 2.9 generated-reference candidate provenance. Generation is a
    # design computation and MUST NOT activate GNC by itself. These fields
    # identify the candidate/oracle shown on Page 2.9; the separate active
    # hash below records the operator's explicit handoff decision.
    reference_trajectory_case_id: Optional[str] = Field(
        None,
        alias="referenceTrajectoryCaseId",
        min_length=1,
        max_length=160,
    )
    reference_trajectory_hash: Optional[str] = Field(
        None,
        alias="referenceTrajectoryHash",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    reference_trajectory_legacy_case: Optional[str] = Field(
        None,
        alias="referenceTrajectoryLegacyCase",
        min_length=1,
        max_length=160,
    )
    reference_trajectory_candidate_hash: Optional[str] = Field(
        None,
        # The migration-only ``referenceTrajectoryGenerationHash`` spelling is
        # folded into this field by ``_coalesce_generation_reference_spelling``
        # (mode="before") rather than an AliasChoices entry: a draft that carries
        # BOTH spellings (the canonical hash + the cleared legacy key) must not
        # trip the Rule #79 drift wall, and AliasChoices consumes only the first
        # alias, leaving the co-present second one to surface as extra_forbidden.
        validation_alias=AliasChoices("referenceTrajectoryCandidateHash"),
        serialization_alias="referenceTrajectoryCandidateHash",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )

    # Open-plant reference-authoring input persisted beside the candidate
    # identity so a later adopt request replays the exact same hashed mission
    # input.  This is not an ordinary simulation setting and never enters a
    # flight/mission RunRequest outside the explicit reference generator.
    reference_authoring_cp_shift_m: Optional[float] = Field(
        None,
        alias="referenceAuthoringCpShiftM",
        ge=-0.5,
        le=0.5,
        allow_inf_nan=False,
        description=(
            "Reference-authoring-only CP station shift in metres. None "
            "preserves drafts created before open-plant authoring support."
        ),
    )
    reference_authoring_rocket_id: Optional[str] = Field(
        None,
        alias="referenceAuthoringRocketId",
        min_length=1,
        max_length=128,
        description=(
            "Catalog rocket whose reference-authoring seed initialized the "
            "persisted CP shift."
        ),
    )
    reference_generator_settings: Optional[
        FixedChoice3GeneratorSettings
    ] = Field(
        None,
        alias="referenceGeneratorSettings",
        description=(
            "Optional operator-authored fixed Choice-3 override. Its absence "
            "selects the system-wide adaptive reference solver."
        ),
    )
    reference_generator_refinement_tolerance_m: Optional[float] = Field(
        None,
        alias="referenceGeneratorRefinementToleranceM",
        gt=0.0,
        le=10_000.0,
        allow_inf_nan=False,
    )
    reference_generator_refinement_max_iterations: Optional[int] = Field(
        None,
        alias="referenceGeneratorRefinementMaxIterations",
        ge=1,
        le=100,
    )

    # Explicit Mission 2.6 → GNC handoff. This hash is written only after
    # POST /api/reference-trajectories/adopt validates the generated artifact
    # against the current mission request and parity gate.
    active_gnc_reference_hash: Optional[str] = Field(
        None,
        alias="activeGncReferenceHash",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    active_gnc_reference_case_id: Optional[str] = Field(
        None,
        alias="activeGncReferenceCaseId",
        min_length=1,
        max_length=160,
    )
    active_gnc_reference_mission_sha256: Optional[str] = Field(
        None,
        alias="activeGncReferenceMissionSha256",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    active_gnc_reference_runtime_acceptance: Optional[
        GuidanceReferenceRuntimeAcceptance
    ] = Field(
        None,
        alias="activeGncReferenceRuntimeAcceptance",
    )

    @model_validator(mode="before")
    @classmethod
    def _coalesce_generation_reference_spelling(cls, data: Any) -> Any:
        """Fold the migration-only ``referenceTrajectoryGenerationHash`` spelling
        into the canonical ``referenceTrajectoryCandidateHash`` BEFORE the strict
        Rule #79 ``extra="forbid"`` gate runs (J-REF-GENHASH-COALESCE).

        The first generation slice wrote ``referenceTrajectoryGenerationHash``;
        the current slice writes ``referenceTrajectoryCandidateHash`` and clears
        the old spelling to ``null``. A draft carrying BOTH keys (the canonical
        hash plus the cleared legacy spelling) must not trip the drift wall —
        Pydantic ``AliasChoices`` consumes only the first alias, so a co-present
        second alias would surface as ``extra_forbidden``. The generation
        spelling is always a candidate, never an active binding, and never
        overrides an explicit candidate hash already present.
        """
        if isinstance(data, dict):
            data = dict(data)  # copy — never mutate the caller's payload
            for retired in (
                "selectedShape",
                "solverHash",
                "selectedSolution",
                "inputsFingerprint",
                "physicsInputsFingerprint",
            ):
                data.pop(retired, None)
            if "referenceTrajectoryGenerationHash" in data:
                migrated = data.pop("referenceTrajectoryGenerationHash")
                if (
                    migrated is not None
                    and data.get("referenceTrajectoryCandidateHash") is None
                    and data.get("reference_trajectory_candidate_hash") is None
                ):
                    data["referenceTrajectoryCandidateHash"] = migrated
        return data

    @model_validator(mode="after")
    def _active_reference_is_complete(self) -> "TrajectoryDict":
        authoring_identity = (
            self.reference_authoring_cp_shift_m,
            self.reference_authoring_rocket_id,
        )
        if any(value is not None for value in authoring_identity) and not all(
            value is not None for value in authoring_identity
        ):
            raise ValueError(
                "reference authoring requires both CP shift and rocket id"
            )

        identity = (
            self.active_gnc_reference_hash,
            self.active_gnc_reference_case_id,
            self.active_gnc_reference_mission_sha256,
        )
        if any(value is not None for value in identity) and not all(
            value is not None for value in identity
        ):
            raise ValueError(
                "active GNC reference requires hash, case id, and mission SHA-256"
            )
        if (
            self.active_gnc_reference_runtime_acceptance is not None
            and not all(value is not None for value in identity)
        ):
            raise ValueError(
                "active GNC reference runtime acceptance requires the complete "
                "artifact identity"
            )
        return self


# ---------------------------------------------------------------------------
# environment — Page 2.6 (atmosphere + wind profile)
# ---------------------------------------------------------------------------
#
# Authored by ``Page27Environment.vue::EnvironmentConfig`` using
# ``freshMissionEnvironment()`` defaults from ``web/src/types/mission.ts``.
# Read by ``api/mission.ts::missionEnvironmentFromDraft`` (reference input) and
# by ``useSimStore.startMockRun`` (run wire — surface temp/pressure +
# wind layers).
# ---------------------------------------------------------------------------

class WindLayerDict(_InnerType):
    """One altitude row of the wind profile.

    Mirrors ``WindLayer`` in Page27Environment.vue. The clamp bounds
    on Page 2.6 (``WIND_ALT_MAX_M = 60000`` / ``WIND_SPEED_MAX_MPS =
    150``) live in the page; here we just type the shape.
    """

    altitude_m: float = Field(
        ...,
        ge=0.0,
        le=60000.0,
        description="Altitude AGL (m). Page 2.6 caps at 60 km.",
    )
    speed_mps: float = Field(
        ...,
        ge=0.0,
        le=150.0,
        description="Wind speed magnitude (m/s). Page 2.6 caps at 150.",
    )
    heading_deg: float = Field(
        ...,
        description="Compass heading the wind blows FROM (deg).",
    )


#: J-ENV-MSIS — the committed climatology profile ids. MUST mirror the TS
#: const tuple ``ATMOSPHERE_PROFILE_IDS`` in
#: ``web/src/lib/atmosphere/defaults.ts`` (Rule #14 cross-language parity) and
#: the folder names under ``web/public/data/atmosphere_profiles/``. Adding a
#: profile = new folder + TS tuple entry + this tuple (the founding drift —
#: the TS side gained the MSIS fields while this schema still 422'd every
#: Page 2.6 PATCH, which starved the Rule #75 vehicle pin and broke mission
#: sign after a vehicle fork — is exactly what this comment guards against).
ATMOSPHERE_PROFILE_IDS: tuple[str, ...] = (
    "isa_standard",
    "midlat_avg_solaravg",
    "midlat_summer_solarmax",
    "midlat_winter_solarmin",
    "m397_hl2t16_legacy",
    "polar_avg_solaravg",
    "raj_v4_bl5t1_legacy",
    "tropical_avg_solaravg",
)


class EnvironmentDict(_InnerType):
    """Atmosphere model + wind profile (Page 2.6).

    The ``atmosphere`` toggle gates the thermodynamic fields: in
    ``isa`` mode the surface temp/pressure/humidity are reference
    display only, and the solve/run use the dry ISA baseline. In
    ``custom`` mode they are forwarded verbatim.

    Note on naming: ``humidityPct`` keeps its camelCase form because
    it has no unit suffix that would conflict with the dominant
    snake_case-with-unit pattern (Rule #14 — either convention is
    fine if internally consistent). The same applies to
    ``windLayers`` and ``atmosphereProfileId``.

    J-ENV-PROFILE-TRUTH — only ``atmosphereProfileId`` is an active command.
    Older drafts may still contain ``atmosphereAdvancedEnabled`` / ``f107`` /
    ``f107a`` / ``ap`` / ``windModel``. Those keys remain accepted solely for
    Rule #78 hash-stable round trips; runtime physics ignores them and reads the
    generation inputs from the selected profile's sealed provenance.
    """

    atmosphere: Literal["isa", "custom"] = Field(
        "isa",
        description="Atmosphere model: 'isa' (reference) or 'custom'.",
    )
    # ── J-ENV-MSIS — active sealed-profile selector ────────────────────────
    atmosphereProfileId: Optional[
        Literal[
            "isa_standard",
            "midlat_avg_solaravg",
            "midlat_summer_solarmax",
            "midlat_winter_solarmin",
            "m397_hl2t16_legacy",
            "polar_avg_solaravg",
            "raj_v4_bl5t1_legacy",
            "tropical_avg_solaravg",
        ]
    ] = Field(
        None,
        description=(
            "Stage 2.6 climatology profile id. None ⇒ auto-derived from the "
            "launch-site latitude band (deriveAtmosphereProfileId)."
        ),
    )
    # ── Legacy compatibility only (ignored by simulation) ──────────────────
    atmosphereAdvancedEnabled: Optional[bool] = Field(
        None,
        description=(
            "Legacy UI disclosure state; accepted for old draft hash parity "
            "but ignored by runtime and omitted from new drafts."
        ),
    )
    f107: Optional[float] = Field(
        None,
        ge=60.0,
        le=300.0,
        description=(
            "Legacy inert copy; actual F10.7 comes from sealed profile provenance."
        ),
    )
    f107a: Optional[float] = Field(
        None,
        ge=60.0,
        le=300.0,
        description=(
            "Legacy inert copy; actual F10.7a comes from sealed profile provenance."
        ),
    )
    ap: Optional[float] = Field(
        None,
        ge=0.0,
        le=400.0,
        description=(
            "Legacy inert copy; actual Ap comes from sealed profile provenance."
        ),
    )
    windModel: Optional[Literal["none", "simple", "hwm14"]] = Field(
        None,
        description=(
            "Legacy inert copy; profile wind comes from sealed provenance and "
            "operator-authored windLayers take runtime precedence."
        ),
    )
    surface_temp_c: float = Field(
        15.0,
        ge=-80.0,
        le=60.0,
        description="Surface air temperature (°C). Custom mode only.",
    )
    surface_pressure_hpa: float = Field(
        1013.25,
        ge=300.0,
        le=1100.0,
        description="Surface barometric pressure (hPa). Custom mode only.",
    )
    humidityPct: float = Field(
        50.0,
        ge=0.0,
        le=100.0,
        description="Relative humidity (%). Custom mode only.",
    )
    windLayers: List[WindLayerDict] = Field(
        default_factory=list,
        max_length=64,
        description=(
            "Wind profile (altitude × speed × heading). Page 2.6 caps "
            "at 64 layers to mirror the RunRequest.wind_profile wire "
            "bound."
        ),
    )


# ---------------------------------------------------------------------------
# constraints — Page 2.7 (geofence + structural limits + reserves)
# ---------------------------------------------------------------------------
#
# Authored by ``Page28Constraints.vue::ConstraintsConfig`` using
# ``freshMissionConstraints()`` defaults. Read by
# ``api/mission.ts::missionConstraintsFromDraft`` (reference input) and by
# ``useSimStore.startMockRun::constraints?.maxG / max_q_pa / geofence``
# (run wire).
# ---------------------------------------------------------------------------

class GeofenceDict(_InnerType):
    """Geofence box (Page 2.7). Each bound 0 = disabled."""

    max_range_km: float = Field(
        0.0,
        ge=0.0,
        le=20_000.0,
        description="Max horizontal range from launch (km). 0 = disabled.",
    )
    max_altitude_m: float = Field(
        0.0,
        ge=0.0,
        le=2.0e6,
        description="Max AGL altitude (m). 0 = disabled.",
    )
    lateral_bound_km: float = Field(
        0.0,
        ge=0.0,
        le=20_000.0,
        description="Cross-range lateral half-width (km). 0 = disabled.",
    )


class ConstraintsDict(_InnerType):
    """Mission qualification constraints (Page 2.7).

    Pure-camelCase fields without a unit suffix (``maxG``, ``minBatteryV``,
    ``minFuelRemainingPct``, ``noFlyZonesEnabled``) stay camelCase per
    Rule #14. Snake_case-with-unit (``max_q_pa``, ``max_temp_c``)
    mirror the run-wire DTO. The split is intentional and tested in
    ``mission_defaults_naming.spec.ts``.
    """

    geofence: GeofenceDict = Field(
        default_factory=GeofenceDict,
        description="Geofence box (range / altitude / lateral bounds).",
    )
    maxG: float = Field(
        0.0,
        ge=0.0,
        le=200.0,
        description="Max load factor (g). 0 = disabled. Maps to g_load_max.",
    )
    max_q_pa: float = Field(
        0.0,
        ge=0.0,
        le=1.0e7,
        description="Max dynamic pressure (Pa). 0 = disabled.",
    )
    minFuelRemainingPct: float = Field(
        5.0,
        ge=0.0,
        le=50.0,
        description="Qualification threshold for fuel remaining (%).",
    )
    minBatteryV: float = Field(
        11.5,
        ge=0.0,
        le=100.0,
        description="Qualification threshold for avionics battery voltage (V).",
    )
    max_temp_c: float = Field(
        80.0,
        ge=-100.0,
        le=300.0,
        description="Operating temperature ceiling (°C).",
    )
    noFlyZonesEnabled: bool = Field(
        False,
        description="If True, report entry into a registered no-fly zone.",
    )


# ---------------------------------------------------------------------------
# success — Page 2.8 (success criteria + recovery search zone)
# ---------------------------------------------------------------------------
#
# Authored by ``Page29Success.vue::SuccessConfig``. Read by
# ``useSimStore.startMockRun::success?.success.miss_distance_m`` (CEP
# gate), ``success.success.time_of_flight_s`` (ToF gate), and
# ``success.success.min_terminal_velocity_mps`` (terminal-velocity gate).
# The unit-suffix fields were renamed from camelCase to
# snake_case in J-MIS-CASING-CLEANUP (2026-06-04 night) — the EXACT
# F10 «شِبه-camelCase» anti-pattern Rule #14 was founded on.
# ---------------------------------------------------------------------------

class SuccessCriteriaDict(_InnerType):
    """Success thresholds (Page 2.8 → success.* block)."""

    miss_distance_m: float = Field(
        10.0,
        ge=0.0,
        le=1_000_000.0,
        description=(
            "Success if final miss distance ≤ this (m). Page 2.8 → "
            "RunRequest.cep_m gate."
        ),
    )
    time_of_flight_s: float = Field(
        200.0,
        ge=0.0,
        le=100_000.0,
        description="Success if ToF ≤ this (s). 0 = disabled.",
    )
    min_terminal_velocity_mps: float = Field(
        50.0,
        ge=0.0,
        le=10_000.0,
        description=(
            "Success if terminal speed ≥ this (m/s). 0 = disabled. "
            "Page 2.8 → RunRequest.terminal_velocity_min_mps gate."
        ),
    )
    # Pure-camel — no unit suffix, stays camelCase per Rule #14.
    minFuelRemainingPct: float = Field(
        0.0,
        ge=0.0,
        le=100.0,
        description="Success if fuel remaining ≥ this (%). 0 = disabled.",
    )
    requireAllSensorsHealthy: bool = Field(
        True,
        description="Success requires every sensor reporting healthy.",
    )


class RecoveryZoneDict(_InnerType):
    """Recovery search zone (Page 2.8 → recoveryZone block).

    Operational-record field: not flight-state physics. Persisted into
    the mission.yaml contract; not currently read by the run pipeline.
    """

    lat_deg: float = Field(
        0.0,
        ge=-90.0,
        le=90.0,
        description="Recovery zone centre latitude (deg).",
    )
    lon_deg: float = Field(
        0.0,
        ge=-180.0,
        le=180.0,
        description="Recovery zone centre longitude (deg).",
    )
    radius_m: float = Field(
        100.0,
        ge=0.0,
        le=1_000_000.0,
        description="Recovery search radius (m).",
    )


class SuccessConfigDict(_InnerType):
    """Success criteria + recovery search zone (Page 2.8).

    Two nested sub-blocks, each with its own typed schema. The names
    of the sub-blocks (``success`` / ``recoveryZone``)
    are camelCase per Rule #14 — they are containers without unit
    suffixes. The fields INSIDE the sub-blocks split per the rule
    above (snake_case + unit suffix for physics, camelCase for
    dimensionless / boolean / counter-style fields).
    """

    success: SuccessCriteriaDict = Field(
        default_factory=SuccessCriteriaDict,
        description="Success criteria (miss / ToF / terminal velocity).",
    )
    recoveryZone: RecoveryZoneDict = Field(
        default_factory=RecoveryZoneDict,
        description="Recovery search zone (advisory operational record).",
    )


# ---------------------------------------------------------------------------
# Validators — called from SimulationScenarioDraft field_validators.
# ---------------------------------------------------------------------------
#
# Each validator is the canonical Pydantic "validate this dict against
# the typed schema and re-emit it" pattern. We KEEP the value as a dict
# (NOT as a typed instance) so downstream raw-dict readers keep working. The
# typed schema is purely a wall: typos/drift become loud here, then the dict
# passes through verbatim.
# ---------------------------------------------------------------------------

def _validate_against(
    raw: Optional[Dict[str, Any]],
    model_cls: type[_InnerType],
    field_name: str,
) -> Optional[Dict[str, Any]]:
    """Validate an opaque dict against its inner-type schema.

    Returns the dict unchanged on success (so callers that read the
    raw dict shape keep working). Raises ``ValueError`` with the
    Pydantic violation list on failure — caught by Pydantic and
    promoted to HTTP 422 by the FastAPI exception handler (Rule #13).

    ``None`` ⇒ pass-through (a partial draft may have authored
    nothing yet; the wizard seeds each dict only when the operator
    actually opens that page).
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(
            f"{field_name} must be an object/dict, got {type(raw).__name__}"
        )
    try:
        model_cls.model_validate(raw)
    except ValidationError as e:
        # Re-raise as ValueError so Pydantic chains it into the
        # outer model's validation error stack — keeps the wire
        # response shape consistent (errors arrive at the operator
        # with `loc: ["body", "<field>", "<inner_key>"]`).
        raise ValueError(
            f"{field_name} drift detected (Rule #79 — Opaque Field "
            f"Discipline): {e.errors()}"
        ) from e
    return raw


def validate_trajectory(
    raw: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Validate ``SimulationScenarioDraft.trajectory`` against :class:`TrajectoryDict`."""
    return _validate_against(raw, TrajectoryDict, "trajectory")


def validate_environment(
    raw: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Validate ``SimulationScenarioDraft.environment`` against :class:`EnvironmentDict`."""
    return _validate_against(raw, EnvironmentDict, "environment")


def validate_constraints(
    raw: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Validate ``SimulationScenarioDraft.constraints`` against :class:`ConstraintsDict`."""
    return _validate_against(raw, ConstraintsDict, "constraints")


def validate_success(
    raw: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Validate ``SimulationScenarioDraft.success`` against :class:`SuccessConfigDict`."""
    return _validate_against(raw, SuccessConfigDict, "success")


# ---------------------------------------------------------------------------
# Public registry — used by tools/check_opaque_fields.py to discover
# which Pydantic field on which model has which inner type.
# ---------------------------------------------------------------------------
#
# Each entry maps the dotted Pydantic path to the inner-type class.
# The CI gate cross-checks this against OPAQUE_FIELD_MIGRATIONS.yaml
# so registry drift (someone adds a new opaque field but forgets to
# wire a typed schema) fails the build.
#
# Tuple shape: (module_path, model_class_name, field_name, inner_type_class)
# ---------------------------------------------------------------------------

OPAQUE_FIELD_BINDINGS: tuple[tuple[str, str, str, type[_InnerType]], ...] = (
    ("missions", "SimulationScenarioDraft", "trajectory", TrajectoryDict),
    ("missions", "SimulationScenarioDraft", "environment", EnvironmentDict),
    ("missions", "SimulationScenarioDraft", "constraints", ConstraintsDict),
    ("missions", "SimulationScenarioDraft", "success", SuccessConfigDict),
)


# ---------------------------------------------------------------------------
# Allow-list — opaque-INSIDE-opaque keys that intentionally accept any
# shape. Tightening these is a follow-up session per the entry.
# ---------------------------------------------------------------------------
#
# Each entry names a `Dict[str, Any]` field INSIDE one of the typed
# schemas above that we deliberately leave loose. The CI gate uses this to suppress
# its "every Dict[str, Any] must have a TypedDict" complaint for
# fields that are tracked-debt.
#
# Format: dotted path ``<inner_class>.<field>`` → MOCK_DEBT id +
# remove-by-session.

OPAQUE_INNER_OPAQUE_FIELDS: dict[str, dict[str, str]] = {}
