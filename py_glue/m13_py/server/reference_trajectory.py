"""Reference-trajectory generation, storage, adoption, and inspection surface.

Operational generation consumes only the submitted Mission/Vehicle request and
request-owned generator settings. Catalog artifacts remain read-only citations
for explicit external inspection; they are never generation inputs.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import sqlite3
import threading
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional, Tuple

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from . import rockets, schemas as run_schemas
from ._aliasing import CamelAliasModel
from ._audience import audience
from .earth_model_policy import DEFAULT_ROUND_EARTH_GRAVITY_MODEL
from .integrator_policy import DEFAULT_SIM_DT_S, DEFAULT_SIM_INTEGRATOR
from .high_mach_policy import DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
from .launcher_config_authority import mission_owned_launcher_config_error
from .reference_runtime_acceptance import (
    GuidanceReferenceRuntimeAcceptance,
    runtime_acceptance_wire,
    software_sil_runtime_acceptance,
)
from .schemas import (
    GeometryOverride,
    GuidanceParams,
    LaunchModeSpec,
    MassOverride,
    RunRequest,
    RunResponse,
    StageOverrideSpec,
    WingRemovalSpec,
    WingSetSpec,
)
from .gnc_config import (
    GncDiscreteCommandsConfig,
    default_gnc_discrete_commands,
)

_FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC: ContextVar[
    Optional[Dict[str, Any]]
] = ContextVar(
    "_FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC",
    default=None,
)


@contextmanager
def _firing_inertial_translation_diagnostic(
    firing_heading_rad: float,
) -> Iterator[Dict[str, Any]]:
    """Process-local design experiment; never enters RunRequest or catalogs."""
    if not math.isfinite(firing_heading_rad):
        raise ValueError("diagnostic firing heading must be finite")
    evidence: Dict[str, Any] = {
        "heading_rad": float(firing_heading_rad),
        "release_memory_observed": False,
        "release_memory_exact": False,
    }
    token = _FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC.set(evidence)
    try:
        yield evidence
    finally:
        _FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC.reset(token)


def _active_firing_inertial_translation_diagnostic_heading_rad() -> Optional[float]:
    evidence = _FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC.get()
    return None if evidence is None else float(evidence["heading_rad"])


def _record_firing_inertial_translation_diagnostic_release(
    *,
    observed: bool,
    exact: bool,
) -> None:
    evidence = _FIRING_INERTIAL_TRANSLATION_DIAGNOSTIC.get()
    if evidence is None:
        return
    evidence["release_memory_observed"] = bool(observed)
    evidence["release_memory_exact"] = bool(exact)


class ReferenceTrajectoryError(RuntimeError):
    """Base class for reference trajectory loading failures."""


class ReferenceTrajectoryNotFound(ReferenceTrajectoryError):
    """Raised when the requested rocket/case artifact is not present."""


class ReferenceTrajectoryInvalid(ReferenceTrajectoryError):
    """Raised when an artifact exists but violates the runtime contract."""


class ReferenceSourceFile(BaseModel):
    sha256: str = Field(min_length=64, max_length=64)
    rows: int = Field(ge=1)


class ReferenceTrajectorySource(BaseModel):
    simulator: str
    legacy_root_name: str
    source_files: Dict[str, ReferenceSourceFile]
    pitch_conversion: str
    bearing_conversion: str
    position_frame: str
    # Seal of the executed legacy binary source (M273N.CPP) whose main1 //t4
    # block overrides the authored laun.dat geodetics (J-FRG-PLANT-ISOLATION).
    m273n_cpp_sha256: Optional[str] = Field(default=None, min_length=64, max_length=64)


class ReferencePositionSample(BaseModel):
    time_s: float
    legacy_x_m: float
    legacy_y_m: float
    speed_m_s: float


class ReferenceBurnoutSample(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    time_s: float
    speed_m_s: float
    body_pitch_rad: float = Field(
        validation_alias=AliasChoices("body_pitch_rad", "gamma_rad")
    )


class ReferenceGuidanceEvent(BaseModel):
    time_s: float
    col2: float
    col3: float
    col4: float
    col5: float


class ReferenceZmSample(BaseModel):
    time_s: float
    zm_col2: float
    zm_col3: float


class ReferenceAttitudeScheduleSample(BaseModel):
    time_s: float
    legacy_y19_deg: float
    modern_pitch_command_deg: float
    bearing_deg: float


class LegacyReferencePayload(BaseModel):
    position_samples: List[ReferencePositionSample]
    burnout: List[ReferenceBurnoutSample]
    guidance_event: List[ReferenceGuidanceEvent]
    zm_samples: List[ReferenceZmSample]
    attitude_schedule: List[ReferenceAttitudeScheduleSample] = Field(default_factory=list)


class ReferencePackageComponent(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Literal["available", "partial", "not_generated_yet", "missing"]
    source: str
    samples: int = Field(ge=0)
    consumer: str
    note: str


class ReferencePackageCompleteness(BaseModel):
    ready_for_guidance_replay: bool
    ready_for_control_tuning_reference: bool
    available: List[str]
    partial: List[str] = Field(default_factory=list)
    missing: List[str]


class ReferencePackage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_id: Literal["jih-m13-reference-package.v1"] = Field(alias="schema")
    attitude_schedule: ReferencePackageComponent
    lateral_reference: ReferencePackageComponent
    reference_path: ReferencePackageComponent
    guidance_correction: ReferencePackageComponent
    burnout_reference: ReferencePackageComponent
    completeness: ReferencePackageCompleteness


class ReferenceLocation(BaseModel):
    altitude_m: float
    latitude_deg: float
    longitude_deg: float
    # Provenance citation when the value comes from the executed binary
    # override rather than the authored case file (J-FRG-PLANT-ISOLATION).
    source: Optional[str] = Field(default=None, min_length=1, max_length=256)


class ReferenceAuthoredLaunDat(BaseModel):
    """laun.dat rows 1-6 as authored — NOT flown (main1 overrides them)."""

    note: str
    launch: ReferenceLocation
    target: ReferenceLocation


class ReferenceEngagementInputs(BaseModel):
    range_m: float
    firing_azimuth_deg: float
    aiming_azimuth_deg: float
    launcher_elevation_deg: float
    teta0_deg: float
    target_position_ned_m: List[float] = Field(min_length=3, max_length=3)


class ReferenceGenerationPolicy(BaseModel):
    """Internal solver adapter for deterministic Choice-3 request settings.

    Active catalogs must not publish this policy. Operational construction
    derives it only from explicit ``FixedChoice3GeneratorSettings`` on the
    request.  An absent policy selects the system-wide adaptive solver.
    """

    source: str
    acceptance_radius_m: float = Field(gt=0.0)
    launcher_max_iterations: int = Field(ge=1, le=50)
    base_pitch_max_iterations: int = Field(ge=1, le=150)
    launcher_initial_elevation_deg: float = Field(ge=1.0, lt=90.0)
    launcher_initial_aiming_deg: float = Field(ge=-45.0, le=45.0)
    launcher_near_range_threshold_m: float = Field(gt=0.0)
    launcher_near_pitch_gain: float = Field(gt=0.0)
    launcher_near_aiming_gain: float = Field(gt=0.0)
    launcher_far_pitch_gain: float = Field(gt=0.0)
    launcher_far_aiming_gain: float = Field(gt=0.0)
    base_pitch_initial_deg: float = Field(ge=1.0, lt=80.0)
    stage1_max_range_m: float = Field(gt=0.0)
    base_pitch_stage1_gain: float = Field(gt=0.0)
    base_pitch_range_breaks_m: List[float] = Field(min_length=4, max_length=4)
    base_pitch_gain_below_1500_km: float = Field(gt=0.0)
    base_pitch_gain_below_1700_km: float = Field(gt=0.0)
    base_pitch_gain_below_1900_km: float = Field(gt=0.0)
    base_pitch_gain_below_2200_km: float = Field(gt=0.0)
    base_pitch_gain_at_or_above_2200_km: float = Field(gt=0.0)
    launcher_elevation_ceiling_deg: float = Field(gt=1.0, le=90.0)
    base_pitch_ceiling_deg: float = Field(gt=1.0, le=90.0)
    linearization_delay_from_burn_s: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _range_breaks_are_strict(self) -> "ReferenceGenerationPolicy":
        if not all(math.isfinite(value) and value > 0.0 for value in self.base_pitch_range_breaks_m):
            raise ValueError("base_pitch_range_breaks_m must be finite and positive")
        if any(
            right <= left
            for left, right in zip(
                self.base_pitch_range_breaks_m,
                self.base_pitch_range_breaks_m[1:],
            )
        ):
            raise ValueError("base_pitch_range_breaks_m must be strictly increasing")
        return self


class FixedChoice3GeneratorSettings(CamelAliasModel):
    """Optional operator-owned inputs for the fixed Choice-3 solver.

    These constants reproduce one deterministic fixed-gain algorithm. They
    belong to an explicit generation request, never to a rocket or reference
    catalog, and are not the system default.
    """

    algorithm_id: Literal["fixed_choice3_v1"] = Field(
        default="fixed_choice3_v1",
        **audience("operator"),
    )
    launcher_initial_elevation_deg: float = Field(
        default=65.0,
        ge=1.0,
        lt=90.0,
        **audience("operator"),
    )
    launcher_initial_aiming_deg: float = Field(
        default=0.0,
        ge=-45.0,
        le=45.0,
        **audience("operator"),
    )
    launcher_near_range_threshold_m: float = Field(
        default=450_000.0,
        gt=0.0,
        **audience("operator"),
    )
    launcher_near_pitch_gain: float = Field(
        default=5.0,
        gt=0.0,
        **audience("operator"),
    )
    launcher_near_aiming_gain: float = Field(
        default=15.0,
        gt=0.0,
        **audience("operator"),
    )
    launcher_far_pitch_gain: float = Field(
        default=15.0,
        gt=0.0,
        **audience("operator"),
    )
    launcher_far_aiming_gain: float = Field(
        default=20.0,
        gt=0.0,
        **audience("operator"),
    )
    # Choice 3 leaves data[10] unchanged while authoring tetac/psic/zm. The
    # value is therefore an explicit generation input, not a solved answer.
    table_authoring_teta0_deg: float = Field(
        default=65.225262,
        ge=1.0,
        lt=90.0,
        **audience("operator"),
    )
    base_pitch_initial_deg: float = Field(
        default=55.0,
        ge=1.0,
        lt=80.0,
        **audience("operator"),
    )
    stage1_max_range_m: float = Field(
        default=1_050_000.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_stage1_gain: float = Field(
        default=7.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_range_breaks_m: List[float] = Field(
        default_factory=lambda: [
            1_500_001.0,
            1_700_001.0,
            1_900_001.0,
            2_200_001.0,
        ],
        min_length=4,
        max_length=4,
        **audience("operator"),
    )
    base_pitch_gain_below_1500_km: float = Field(
        default=15.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_gain_below_1700_km: float = Field(
        default=20.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_gain_below_1900_km: float = Field(
        default=30.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_gain_below_2200_km: float = Field(
        default=55.0,
        gt=0.0,
        **audience("operator"),
    )
    base_pitch_gain_at_or_above_2200_km: float = Field(
        default=40.0,
        gt=0.0,
        **audience("operator"),
    )
    launcher_elevation_ceiling_deg: float = Field(
        default=90.0,
        gt=1.0,
        le=90.0,
        **audience("operator"),
    )
    base_pitch_ceiling_deg: float = Field(
        default=80.0,
        gt=1.0,
        le=90.0,
        **audience("operator"),
    )
    linearization_delay_from_burn_s: float = Field(
        default=35.0,
        gt=0.0,
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _settings_are_coherent(self) -> "FixedChoice3GeneratorSettings":
        if not all(
            math.isfinite(value) and value > 0.0
            for value in self.base_pitch_range_breaks_m
        ):
            raise ValueError(
                "base_pitch_range_breaks_m must be finite and positive"
            )
        if any(
            right <= left
            for left, right in zip(
                self.base_pitch_range_breaks_m,
                self.base_pitch_range_breaks_m[1:],
            )
        ):
            raise ValueError(
                "base_pitch_range_breaks_m must be strictly increasing"
            )
        if self.stage1_max_range_m >= self.base_pitch_range_breaks_m[0]:
            raise ValueError(
                "stage1_max_range_m must be below the first base-pitch range break"
            )
        if (
            self.launcher_initial_elevation_deg
            >= self.launcher_elevation_ceiling_deg
        ):
            raise ValueError(
                "launcher initial elevation must be below its ceiling"
            )
        if self.base_pitch_initial_deg >= self.base_pitch_ceiling_deg:
            raise ValueError("base-pitch initial value must be below its ceiling")
        return self

    def as_generation_policy(
        self,
        *,
        acceptance_radius_m: float,
        max_iterations: int,
    ) -> ReferenceGenerationPolicy:
        """Adapt the request-owned settings to the shared solver contract."""

        values = self.model_dump(mode="json")
        values.pop("algorithm_id")
        values.pop("table_authoring_teta0_deg")
        return ReferenceGenerationPolicy(
            source="operator_request.generator_settings",
            acceptance_radius_m=acceptance_radius_m,
            # The recovered program has two independent bounds: Choice 3
            # evaluates at most 50 launcher candidates, while
            # Guidance_parameter evaluates at most 150 Teta0 candidates.
            # ``refinement_max_iterations`` historically bounded the first
            # loop, so retain its useful low-budget test/diagnostic behavior
            # and scale the second loop by the source-owned 3:1 ratio.
            launcher_max_iterations=min(max_iterations, 50),
            base_pitch_max_iterations=min(max_iterations * 3, 150),
            **values,
        )


ReferenceIntegrator = Literal["rk4"]
ReferenceRoundEarthGravityModel = Literal["wgs84_j2", "firing_frame_j2"]
SystemAeroInterpolationArithmetic = Literal["legacy_float32_mach_first"]
ReferenceDesignPhase = Literal[
    "choice3_open_plant_authoring",
    "generated_table_replay",
]


class ReferenceStageSeparationCompatibility(BaseModel):
    """Internal-only source-deck staging compatibility.

    The pulse is a physical separation-device force, not motor thrust. The
    post-separation area is the literal coefficient reference used by the old
    deck even when it differs from the modern geometric circle area.
    """

    pulse_start_s: float = Field(ge=0.0, le=1_000.0)
    pulse_duration_s: float = Field(gt=0.0, le=1.0)
    pulse_force_body_n: Tuple[float, float, float]
    post_separation_stage_index: int = Field(ge=1, le=32)
    post_separation_reference_area_m2: float = Field(gt=0.0, le=100.0)

    @model_validator(mode="after")
    def _finite_nonzero_force(
        self,
    ) -> "ReferenceStageSeparationCompatibility":
        if (
            not all(math.isfinite(value) for value in self.pulse_force_body_n)
            or not any(value != 0.0 for value in self.pulse_force_body_n)
        ):
            raise ValueError(
                "reference separation pulse force must be finite and non-zero"
            )
        return self


class ReferenceDesignRunRequest(RunRequest):
    """Internal-only run envelope for reference-compatibility physics.

    Public REST/WebSocket payloads are validated as ``RunRequest`` and therefore
    reject the ``reference_*`` extras. The ECEF gravity law itself is public
    system/operator policy on ``RunRequest``; this subtype exists only for the
    sealed firing-axis provenance and staging bundle.
    """

    reference_gravity_model: ReferenceRoundEarthGravityModel = (
        DEFAULT_ROUND_EARTH_GRAVITY_MODEL
    )
    reference_firing_azimuth_deg: Optional[float] = None
    # Recovered programs may pass their authored altitude directly into the
    # ellipsoidal ECEF transform while using the same numeric value as the
    # atmosphere's legacy height anchor. Public RunRequest correctly enforces
    # MSL + geoid == HAE; this sealed internal override preserves the recovered
    # raw-HAE initial condition without weakening that public invariant.
    reference_launch_altitude_hae_m: Optional[float] = None
    reference_stage_separation_compatibility: Optional[
        ReferenceStageSeparationCompatibility
    ] = None
    # Internal numerical-qualification seam. Public routes validate against
    # RunRequest, so this cannot become an operator/catalog knob. The outer
    # simulator cadence stays at ``dt``; only the pure free-flight RK4 RHS is
    # split. Excluding it from dumps keeps physical-input identity stable
    # across the h/h2/h4 evidence rows.
    reference_rk4_continuous_substeps: int = Field(
        default=1,
        ge=1,
        le=64,
        exclude=True,
    )

    def _sealed_internal_launch_hae_override(self) -> Optional[float]:
        """Expose the typed recovered-deck origin to inherited validation."""

        return self.reference_launch_altitude_hae_m

    @model_validator(mode="after")
    def _compatibility_gravity_requires_round_earth(
        self,
    ) -> "ReferenceDesignRunRequest":
        if (
            self.reference_gravity_model == "firing_frame_j2"
            and self.integration_frame != "ecef"
        ):
            raise ValueError(
                "firing_frame_j2 reference gravity requires "
                "integration_frame='ecef'"
            )
        # The gravity law is axis-independent in the general launch-NED
        # implementation. An authored firing azimuth is only extra provenance
        # for sealed source-deck atmosphere/support compatibility, so ordinary
        # runs using the system default do not invent or require one.
        if (
            self.reference_firing_azimuth_deg is not None
            and not math.isfinite(self.reference_firing_azimuth_deg)
        ):
            raise ValueError("reference firing azimuth must be finite")
        if (
            self.reference_launch_altitude_hae_m is not None
            and not math.isfinite(self.reference_launch_altitude_hae_m)
        ):
            raise ValueError("reference launch HAE must be finite")
        # Keep the inherited public provenance field aligned with the sealed
        # reference override. The executor still requires this internal
        # subtype for sealed staging, but the request snapshot must never
        # claim a different gravity law than the one it flies.
        self.round_earth_gravity_model = (
            self.reference_gravity_model
            if self.integration_frame == "ecef"
            else None
        )
        return self


ReferenceDesignRunRequest.model_rebuild(_types_namespace=vars(run_schemas))


class CatalogReferenceRunAuthority(BaseModel):
    """Hash-checked catalog authority for legacy raw-HAE run inputs.

    This object is constructed only from a validated reference-trajectory
    artifact.  It is never part of the public ``RunRequest`` schema.  Keeping
    the launch datum and the authoritative launch-frame target together avoids
    the former hybrid where the catalog displayed the recovered case but the
    scenario compiler re-projected it as ordinary EGM96 MSL.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    rocket_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    artifact_sha256: str = Field(min_length=64, max_length=64)
    launch_altitude_datum: Literal["legacy_raw_hae"]
    launch_latitude_deg: float = Field(ge=-90.0, le=90.0)
    launch_longitude_deg: float = Field(ge=-180.0, le=180.0)
    launch_altitude_m: float
    launch_altitude_hae_m: float
    target_latitude_deg: float = Field(ge=-90.0, le=90.0)
    target_longitude_deg: float = Field(ge=-180.0, le=180.0)
    target_altitude_m: float
    target_position_ned_m: Tuple[float, float, float]
    atmosphere_profile_id: Optional[str] = None


class CatalogReferenceRunRequest(RunRequest):
    """Internal effective request bound to a sealed catalog artifact.

    Public callers are still validated as :class:`RunRequest`, whose
    ``_sealed_internal_launch_hae_override`` returns ``None``.  Only the
    catalog compiler can construct this subtype, and its excluded authority
    field is preserved by the concrete-type resolver without entering request
    snapshots or hashes.
    """

    catalog_reference_authority: CatalogReferenceRunAuthority = Field(
        exclude=True,
        repr=False,
    )
    catalog_reference_target_bound: bool = Field(
        default=True,
        exclude=True,
        repr=False,
    )

    def _sealed_internal_launch_hae_override(self) -> Optional[float]:
        """Return the raw HAE only from the hash-checked catalog authority."""

        return self.catalog_reference_authority.launch_altitude_hae_m

    @model_validator(mode="after")
    def _request_matches_catalog_authority(self) -> "CatalogReferenceRunRequest":
        authority = self.catalog_reference_authority

        def require_close(label: str, actual: Optional[float], expected: float) -> None:
            if actual is None or abs(actual - expected) > 1.0e-9:
                raise ValueError(
                    f"{label} disagrees with sealed catalog reference "
                    f"{authority.case_id!r}"
                )

        if self.preset != authority.rocket_id:
            raise ValueError(
                "preset disagrees with sealed catalog reference rocket identity"
            )
        require_close(
            "launch_latitude_deg",
            self.launch_latitude_deg,
            authority.launch_latitude_deg,
        )
        require_close(
            "launch_longitude_deg",
            self.launch_longitude_deg,
            authority.launch_longitude_deg,
        )
        require_close(
            "launch_altitude_m",
            self.launch_altitude_m,
            authority.launch_altitude_m,
        )
        require_close(
            "launch_altitude_hae_m",
            self.launch_altitude_hae_m,
            authority.launch_altitude_hae_m,
        )
        if self.catalog_reference_target_bound:
            if self.target_geodetic is not None or self.target_pose is None:
                raise ValueError(
                    "sealed catalog target requires the authoritative NED pose"
                )
            actual_ned = tuple(float(value) for value in self.target_pose.position_ned)
            if any(
                abs(actual - expected) > 1.0e-9
                for actual, expected in zip(
                    actual_ned,
                    authority.target_position_ned_m,
                )
            ):
                raise ValueError(
                    "target_pose disagrees with sealed catalog reference "
                    f"{authority.case_id!r}"
                )
        return self


CatalogReferenceRunRequest.model_rebuild(_types_namespace=vars(run_schemas))

# Backward-ingestion only: sealed historical artifacts may still contain the
# pre-SSOT embedded CAA arrays. They are stripped before request validation and
# can never override the current catalog AeroTables. The typed rail-support
# policies are not part of this obsolete shape: they are ordinary launcher
# execution inputs and must reach both reference authoring and closed-loop runs.
_OBSOLETE_EMBEDDED_RAIL_AERO_KEYS = frozenset(
    {
        "support_axial_mach_grid",
        "support_axial_reynolds_grid",
        "support_axial_coefficient_grid",
    }
)
_RECOVERED_RAIL_SUPPORT_POLICY_KEYS = frozenset(
    {
        "support_gravity_projection",
        "support_axial_aero_semantics",
        "support_pitch_attitude_semantics",
        "support_pitch_reference_frame",
        "support_translation_constraint",
        "support_accelerometer_semantics",
    }
)
_RECOVERED_RAIL_MODE_REQUIRED_KEYS = frozenset(
    {
        "support_gravity_projection",
        "support_axial_aero_semantics",
        "support_pitch_attitude_semantics",
        "support_pitch_reference_frame",
        "support_accelerometer_semantics",
    }
)


class ReferenceCaseInputs(BaseModel):
    source_file: str
    note: str
    # Numerical integration is system/operator policy. Reference artifacts may
    # still pin a method for reproducibility, but omission resolves to the
    # same system default as ordinary RunRequest and never from rocket identity.
    integrator: ReferenceIntegrator = DEFAULT_SIM_INTEGRATOR
    round_earth_gravity_model: ReferenceRoundEarthGravityModel = (
        DEFAULT_ROUND_EARTH_GRAVITY_MODEL
    )
    # Provenance assertion only. FRG-COMP-005 is the single system evaluator;
    # this artifact field can no longer select another runtime algorithm.
    aero_interpolation_arithmetic: SystemAeroInterpolationArithmetic = (
        "legacy_float32_mach_first"
    )
    # The modern operational default remains enabled. A recovered reference
    # whose source deck intentionally extrapolates beyond its Mach ceiling
    # must author the opt-out; it is never inferred from rocket identity.
    enable_high_mach_corrections: bool = DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
    # Temporary aerodynamic station perturbation used only by the open-plant,
    # zero-actuator reference-authoring runs. It is intentionally separate
    # from the nominal coefficient reduction station and ordinary run inputs.
    authoring_cp_shift_m: float = Field(default=0.0, ge=-0.5, le=0.5)
    reference_stage_separation_compatibility: Optional[
        ReferenceStageSeparationCompatibility
    ] = None
    atmosphere_profile_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    # Physical datum of the authored launch altitude. This must be explicit:
    # generator-policy presence is not a valid proxy for geodetic semantics.
    launch_altitude_datum: Literal["egm96_msl", "legacy_raw_hae"] = (
        "egm96_msl"
    )
    launch: ReferenceLocation
    target: ReferenceLocation
    engagement: ReferenceEngagementInputs
    # Internal adapter only. ``exclude=True`` prevents any model serialization
    # path from writing solver policy into a catalog/reference artifact.
    generation_policy: Optional[ReferenceGenerationPolicy] = Field(
        default=None,
        exclude=True,
    )
    launch_mode: Optional[LaunchModeSpec] = None
    authored_laun_dat: Optional[ReferenceAuthoredLaunDat] = None

    @model_validator(mode="before")
    @classmethod
    def _strip_obsolete_embedded_rail_aero_tables(cls, data: Any) -> Any:
        """Keep sealed evidence readable without restoring a second CAA owner.

        Old reference JSON remains byte-for-byte evidence and its outer
        artifact hash is checked before nested validation. Only the obsolete
        embedded grids are removed from the runtime model; typed support
        policies remain active and the aerodynamic catalog owns the table.
        """

        if isinstance(data, cls) or not isinstance(data, dict):
            return data
        launch_mode = data.get("launch_mode")
        if not isinstance(launch_mode, dict):
            return data
        launcher_config = launch_mode.get("launcher_config")
        if not isinstance(launcher_config, dict):
            return data
        keys_to_remove = set(
            _OBSOLETE_EMBEDDED_RAIL_AERO_KEYS.intersection(launcher_config)
        )
        # Artifacts sealed before the typed integration-mode contract carried
        # recovered support annotations without the selector required to
        # execute them. Preserve their established read behaviour and hash:
        # new mission/generated inputs include the selector and retain every
        # policy, while old evidence remains comparison-only.
        if (
            "integration_mode" not in launcher_config
            and _RECOVERED_RAIL_MODE_REQUIRED_KEYS.intersection(
                launcher_config
            )
        ):
            keys_to_remove.update(
                _RECOVERED_RAIL_SUPPORT_POLICY_KEYS.intersection(
                    launcher_config
                )
            )
        if not keys_to_remove:
            return data
        cleaned_config = {
            key: value
            for key, value in launcher_config.items()
            if key not in keys_to_remove
        }
        cleaned_launch_mode = dict(launch_mode)
        cleaned_launch_mode["launcher_config"] = cleaned_config
        cleaned = dict(data)
        cleaned["launch_mode"] = cleaned_launch_mode
        return cleaned


class ReferenceTrajectoryGenerateRequest(BaseModel):
    """Mission-owned request for generating one current reference trajectory.

    Historical-system selection and comparison are deliberately absent from
    this wire contract.  Those operations belong to explicit offline tools.
    """

    model_config = ConfigDict(extra="forbid")

    rocket_id: str = Field(min_length=1)
    case_id: str = Field(default="mission_generated_v1", min_length=1)
    mission_solve_request: Dict[str, Any] = Field(default_factory=dict)
    refinement_tolerance_m: float = Field(
        default=100.0,
        gt=0.0,
        le=10_000.0,
        **audience("operator"),
    )
    refinement_max_iterations: int = Field(
        default=100,
        ge=1,
        le=100,
        **audience("operator"),
    )
    generator_settings: Optional[FixedChoice3GeneratorSettings] = Field(
        default=None,
        description=(
            "Optional fixed Choice-3 override. None selects the system-wide "
            "adaptive solver, which measures the selected vehicle response."
        ),
        **audience("operator"),
    )
    # Runtime physics authored on the vehicle UI. ``None`` keeps the system
    # default for mission generation. This is an execution input, never a
    # solved trajectory answer.
    enable_high_mach_corrections: Optional[bool] = None
    # Wizard/signed-vehicle overrides forwarded from the UI so the reference is
    # generated from the operator-authored vehicle (Page 1.2 geometry/wing,
    # Page 1.6 mass, multi-stage stages), NOT the catalog preset alone. The
    # catalog only POPULATES the UI; every read flows through the UI draft.
    # None ⇒ catalog preset.
    stages_override: Optional[List[StageOverrideSpec]] = None
    gnc_discrete_commands: Optional[GncDiscreteCommandsConfig] = None
    stage_mass_semantics: Literal[
        "component_stack", "configuration_snapshots"
    ] = Field(
        default="component_stack",
        description=(
            "Explicit physical meaning of stages_override records; preserved "
            "from the signed vehicle and never inferred from record count."
        ),
        **audience("operator"),
    )
    geometry_override: Optional[GeometryOverride] = None
    mass_override: Optional[MassOverride] = None
    wing_override: Optional[WingSetSpec | WingRemovalSpec] = None


class ExternalReferenceTrajectoryComparisonRequest(
    ReferenceTrajectoryGenerateRequest
):
    """Offline-only request for an explicitly commanded archive comparison.

    This type is intentionally absent from every HTTP route.
    """

    reference_input_mode: Literal["catalog_case"] = "catalog_case"


class ReferenceTrajectoryGenerationStatus(BaseModel):
    """Durable status for one content-addressed generation request."""

    model_config = ConfigDict(populate_by_name=True)

    schema_id: Literal["jih-m13-reference-trajectory-generation-status.v1"] = (
        Field(alias="schema")
    )
    request_sha256: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    status: Literal["running", "completed", "failed"]
    generation_sha256: Optional[str] = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    error_detail: Optional[str] = Field(default=None, max_length=8192)


class ReferenceTrajectoryAdoptRequest(BaseModel):
    """Validate an explicit Mission 2.6 → GNC reference handoff."""

    mission_id: str = Field(min_length=1, max_length=160)
    expected_mission_version: int = Field(ge=1)
    rocket_id: str = Field(min_length=1, max_length=160)
    generation_sha256: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    mission_solve_request: Dict[str, Any]


class ReferenceTrajectoryAdoption(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_id: Literal["jih-m13-reference-trajectory-adoption.v1"] = Field(
        alias="schema"
    )
    mission_id: str
    mission_version: int = Field(ge=1)
    rocket_id: str
    case_id: str
    generation_sha256: str = Field(min_length=64, max_length=64)
    source_artifact_sha256: str = Field(min_length=64, max_length=64)
    mission_solve_request_sha256: str = Field(min_length=64, max_length=64)
    runtime_acceptance: GuidanceReferenceRuntimeAcceptance
    ready_for_guidance_replay: bool
    ready_for_control_tuning_reference: bool
    available_components: List[str]


class ReferenceTrajectoryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_id: Literal["jih-m13-reference-trajectory.v1"] = Field(alias="schema")
    rocket_id: str
    case_id: str
    legacy_case: str
    source: ReferenceTrajectorySource
    reference_inputs: Optional[ReferenceCaseInputs] = None
    guidance_params: GuidanceParams
    legacy_reference: LegacyReferencePayload
    reference_package: Optional[ReferencePackage] = None
    artifact_sha256: str = Field(min_length=64, max_length=64)
    generation: Optional[Dict[str, Any]] = None

    @model_validator(mode="before")
    @classmethod
    def _artifact_hash_matches_payload(cls, data: Any) -> Any:
        if isinstance(data, cls) or not isinstance(data, dict):
            return data
        advertised = data.get("artifact_sha256")
        if not isinstance(advertised, str):
            return data
        # Artifact identity belongs to the fields explicitly authored in the
        # JSON, not to whichever values happen to be Pydantic defaults in the
        # running release. Re-serializing with exclude_defaults made a default
        # change silently invalidate an unchanged, sealed historical artifact.
        actual = _artifact_hash_payload(data)
        if actual != advertised:
            raise ValueError(
                "artifact_sha256 does not match the canonical reference payload "
                f"({actual} != {advertised})"
            )
        reference_inputs = data.get("reference_inputs")
        if (
            isinstance(reference_inputs, dict)
            and "generation_policy" in reference_inputs
        ):
            raise ValueError(
                "reference_inputs.generation_policy is forbidden in catalog "
                "artifacts; fixed Choice-3 settings belong to the generation "
                "request/UI"
            )
        return data


class ReferenceTrajectoryCaseSummary(BaseModel):
    rocket_id: str
    case_id: str
    legacy_case: str
    artifact_sha256: str = Field(min_length=64, max_length=64)
    simulator: str


class ReferenceTrajectoryCaseList(BaseModel):
    rocket_id: str
    cases: List[ReferenceTrajectoryCaseSummary]


router = APIRouter(prefix="/api/reference-trajectories", tags=["reference-trajectories"])

_run_dispatcher: Optional[Callable[[RunRequest], RunResponse]] = None
_design_run_dispatcher: Optional[Callable[[RunRequest], RunResponse]] = None


def set_run_dispatcher(
    dispatcher: Callable[[RunRequest], RunResponse],
    *,
    design_dispatcher: Optional[Callable[[RunRequest], RunResponse]] = None,
) -> None:
    """Install the ordinary and design-reference run implementations.

    ``dispatcher`` is bit-identical to ``POST /api/runs``.  The optional
    ``design_dispatcher`` runs the same physical plant with the existing
    design-only ideal-guidance realization enabled, isolating reference-path
    generation from controller/allocation tracking error.  It is intentionally
    not exposed on the public run endpoint (Rule #112).
    """

    global _run_dispatcher, _design_run_dispatcher
    _run_dispatcher = dispatcher
    _design_run_dispatcher = design_dispatcher


def _catalog_root() -> Path:
    return rockets._DEFAULT_ROCKET_BASE  # noqa: SLF001 - shared SSOT path from rocket loader


def _artifact_path(rocket_id: str, case_id: str) -> Path:
    return _catalog_root() / rocket_id / "reference_trajectories" / f"{case_id}.json"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


_GENERATED_REFERENCE_DB_PATH = Path(
    os.environ.get(
        "JIHAD_REFERENCE_TRAJECTORY_DB_PATH",
        str(Path(__file__).resolve().parent / "reference_trajectories.db"),
    )
).expanduser()


def _generated_reference_db() -> sqlite3.Connection:
    _GENERATED_REFERENCE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_GENERATED_REFERENCE_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS generated_reference_trajectories (
            generation_sha256 TEXT PRIMARY KEY,
            rocket_id TEXT NOT NULL,
            source_case_id TEXT NOT NULL,
            accepted INTEGER NOT NULL CHECK (accepted IN (0, 1)),
            payload_json TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reference_trajectory_generation_requests (
            request_sha256 TEXT PRIMARY KEY,
            rocket_id TEXT NOT NULL,
            source_case_id TEXT NOT NULL,
            request_json TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('running', 'completed', 'failed')),
            generation_sha256 TEXT,
            error_detail TEXT,
            CHECK (
                (status = 'completed' AND generation_sha256 IS NOT NULL
                    AND error_detail IS NULL)
                OR
                (status = 'failed' AND generation_sha256 IS NULL
                    AND error_detail IS NOT NULL)
                OR
                (status = 'running' AND generation_sha256 IS NULL
                    AND error_detail IS NULL)
            )
        )
        """
    )
    return conn


def _canonical_generation_request_json(
    req: ReferenceTrajectoryGenerateRequest,
) -> str:
    return json.dumps(
        req.model_dump(mode="json", by_alias=True, exclude_none=False),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _generation_request_sha256(
    req: ReferenceTrajectoryGenerateRequest,
) -> str:
    canonical = _canonical_generation_request_json(req)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_generation_gnc_defaults(
    req: ReferenceTrajectoryGenerateRequest,
) -> ReferenceTrajectoryGenerateRequest:
    """Materialize the same topology-derived GNC policy on every entry path.

    Page 2 normally sends the initialized command design explicitly.  Direct
    Python/REST clients and older saved requests can legitimately omit it;
    resolving the omission before hashing and dispatch prevents those paths
    from silently falling back to physical booster burnout.
    """

    if req.gnc_discrete_commands is not None:
        return req
    if req.stages_override:
        stage_count = len(req.stages_override)
    else:
        from .presets import get_preset

        preset = get_preset(req.rocket_id)
        stage_count = max(1, len(preset.stages))
    return req.model_copy(
        update={
            "gnc_discrete_commands": default_gnc_discrete_commands(
                stage_count
            )
        }
    )


def _store_generation_request_status(
    req: ReferenceTrajectoryGenerateRequest,
    *,
    status: Literal["running", "completed", "failed"],
    generation_sha256: Optional[str] = None,
    error_detail: Optional[str] = None,
) -> ReferenceTrajectoryGenerationStatus:
    request_json = _canonical_generation_request_json(req)
    request_sha256 = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
    result = ReferenceTrajectoryGenerationStatus(
        schema="jih-m13-reference-trajectory-generation-status.v1",
        request_sha256=request_sha256,
        status=status,
        generation_sha256=generation_sha256,
        error_detail=error_detail,
    )
    with _generated_reference_db() as conn:
        conn.execute(
            """
            INSERT INTO reference_trajectory_generation_requests (
                request_sha256, rocket_id, source_case_id, request_json,
                status, generation_sha256, error_detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(request_sha256) DO UPDATE SET
                rocket_id=excluded.rocket_id,
                source_case_id=excluded.source_case_id,
                request_json=excluded.request_json,
                status=excluded.status,
                generation_sha256=excluded.generation_sha256,
                error_detail=excluded.error_detail
            """,
            (
                request_sha256,
                req.rocket_id,
                req.case_id,
                request_json,
                result.status,
                result.generation_sha256,
                result.error_detail,
            ),
        )
    return result


def _load_generation_request_status(
    req: ReferenceTrajectoryGenerateRequest,
) -> Optional[ReferenceTrajectoryGenerationStatus]:
    request_json = _canonical_generation_request_json(req)
    request_sha256 = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
    with _generated_reference_db() as conn:
        row = conn.execute(
            """
            SELECT request_json, status, generation_sha256, error_detail
            FROM reference_trajectory_generation_requests
            WHERE request_sha256 = ?
            """,
            (request_sha256,),
        ).fetchone()
    if row is None:
        return None
    if str(row[0]) != request_json:
        raise ReferenceTrajectoryInvalid(
            "generation request identity collision: persisted canonical request "
            "does not match the lookup payload"
        )
    try:
        return ReferenceTrajectoryGenerationStatus(
            schema="jih-m13-reference-trajectory-generation-status.v1",
            request_sha256=request_sha256,
            status=str(row[1]),
            generation_sha256=(
                None if row[2] is None else str(row[2])
            ),
            error_detail=None if row[3] is None else str(row[3]),
        )
    except ValueError as exc:
        raise ReferenceTrajectoryInvalid(
            f"persisted generation request status is invalid: {exc}"
        ) from exc


def _generation_payload_sha256(data: Dict[str, Any]) -> str:
    generation = json.loads(json.dumps(data["generation"], allow_nan=False))
    generation.pop("generation_artifact_sha256", None)
    payload = {
        "schema": "jih-m13-generated-reference-trajectory.v1",
        "rocket_id": data["rocket_id"],
        "source_case_id": data["case_id"],
        "source_artifact_sha256": data["artifact_sha256"],
        "guidance_params": data["guidance_params"],
        "reference_package": data["reference_package"],
        "generation": generation,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _seal_generated_reference_response(
    data: Dict[str, Any],
) -> ReferenceTrajectoryResponse:
    """Validate, normalize, and seal the exact JSON returned on the wire.

    Generated dictionaries intentionally omit many schema-default fields.  A
    first validation materializes those defaults, so hashing only the sparse
    pre-validation dictionary makes the API response fail its own round-trip
    validator.  Seal once provisionally, normalize through the response model,
    then seal the normalized wire payload and validate that final identity.
    """

    data["artifact_sha256"] = _artifact_hash_payload(data)
    data["generation"]["generation_artifact_sha256"] = (
        _generation_payload_sha256(data)
    )
    provisional = ReferenceTrajectoryResponse.model_validate(data)
    normalized = provisional.model_dump(mode="json", by_alias=True)
    normalized["artifact_sha256"] = _artifact_hash_payload(normalized)
    normalized["generation"]["generation_artifact_sha256"] = (
        _generation_payload_sha256(normalized)
    )
    return ReferenceTrajectoryResponse.model_validate(normalized)


def _store_generated_reference(response: ReferenceTrajectoryResponse) -> None:
    generation = response.generation
    if not isinstance(generation, dict):
        raise ReferenceTrajectoryInvalid("generated response has no generation payload")
    generation_sha256 = generation.get("generation_artifact_sha256")
    if not isinstance(generation_sha256, str) or len(generation_sha256) != 64:
        raise ReferenceTrajectoryInvalid("generated response has no valid generation identity")
    # Keep the same explicit/default field set that was sealed immediately
    # before constructing ``response``. Dropping current schema defaults here
    # would make the persisted bytes fail their own artifact hash after reload.
    payload = response.model_dump(mode="json", by_alias=True)
    payload_json = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    accepted = bool(
        isinstance(generation.get("acceptance"), dict)
        and generation["acceptance"].get("overall_pass") is True
    )
    with _generated_reference_db() as conn:
        conn.execute(
            """
            INSERT INTO generated_reference_trajectories (
                generation_sha256, rocket_id, source_case_id, accepted, payload_json
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(generation_sha256) DO UPDATE SET
                rocket_id=excluded.rocket_id,
                source_case_id=excluded.source_case_id,
                accepted=excluded.accepted,
                payload_json=excluded.payload_json
            """,
            (
                generation_sha256,
                response.rocket_id,
                response.case_id,
                1 if accepted else 0,
                payload_json,
            ),
        )


def load_generated_reference(generation_sha256: str) -> ReferenceTrajectoryResponse:
    if (
        len(generation_sha256) != 64
        or any(char not in "0123456789abcdef" for char in generation_sha256)
    ):
        raise ReferenceTrajectoryInvalid(
            "generation_sha256 must be a 64-character lowercase SHA-256"
        )
    with _generated_reference_db() as conn:
        row = conn.execute(
            "SELECT payload_json FROM generated_reference_trajectories "
            "WHERE generation_sha256 = ?",
            (generation_sha256,),
        ).fetchone()
    if row is None:
        raise ReferenceTrajectoryNotFound(
            f"generated reference trajectory {generation_sha256!r} was not found"
        )
    try:
        response = ReferenceTrajectoryResponse.model_validate_json(str(row[0]))
    except ValueError as exc:
        raise ReferenceTrajectoryInvalid(
            f"stored generated reference trajectory is invalid: {exc}"
        ) from exc
    generation = response.generation or {}
    if generation.get("generation_artifact_sha256") != generation_sha256:
        raise ReferenceTrajectoryInvalid(
            "stored generated reference identity does not match its lookup key"
        )
    data = response.model_dump(mode="json", by_alias=True)
    actual = _generation_payload_sha256(data)
    if actual != generation_sha256:
        raise ReferenceTrajectoryInvalid(
            "stored generated reference payload hash mismatch "
            f"({actual} != {generation_sha256})"
        )
    return response


def _derived_guidance_reference_runtime_acceptance(
    generated: ReferenceTrajectoryResponse,
) -> Optional[GuidanceReferenceRuntimeAcceptance]:
    """Derive authority only from a valid current-mission generation."""

    generation = generated.generation or {}
    acceptance = generation.get("acceptance")
    if not isinstance(acceptance, dict):
        return None
    if (
        generation.get("mode") != "operational_mission_generation"
        or acceptance.get("overall_pass") is not True
    ):
        return None
    return software_sil_runtime_acceptance()


def _verified_guidance_reference_runtime_acceptance(
    generated: ReferenceTrajectoryResponse,
) -> GuidanceReferenceRuntimeAcceptance:
    """Validate typed software/SIL acceptance against sealed evidence."""

    generation = generated.generation or {}
    derived = _derived_guidance_reference_runtime_acceptance(generated)
    raw = generation.get("guidance_reference_runtime_acceptance")
    if raw is None:
        # Migrated accepted software artifacts predate the typed stamp.
        acceptance = generation.get("acceptance")
        if (
            derived is not None
            and isinstance(acceptance, dict)
            and acceptance.get("overall_pass") is True
        ):
            return derived
        raise ReferenceTrajectoryInvalid(
            "generated reference has no authorized software/SIL runtime acceptance"
        )
    try:
        stamped = GuidanceReferenceRuntimeAcceptance.model_validate(raw)
    except ValueError as exc:
        raise ReferenceTrajectoryInvalid(
            f"generated reference runtime acceptance is invalid: {exc}"
        ) from exc
    if derived is None or stamped != derived:
        raise ReferenceTrajectoryInvalid(
            "generated reference runtime acceptance does not match its "
            "sealed software evidence"
        )
    return stamped


def mission_reference_binding_issue(
    trajectory: Any,
    *,
    expected_rocket_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Validate an explicitly adopted Page 2.9 reference handoff.

    Reference generation/adoption is optional. A missing trajectory, a
    candidate-only trajectory, or an object whose active-reference tuple is
    entirely null is a valid opt-out. Once any active-reference field is
    present, only the durable generated artifact and the complete explicit GNC
    adoption tuple can authorize that selected reference.
    """

    def issue(code: str, message: str, field: str) -> Dict[str, Any]:
        return {"code": code, "message": message, "field": field}

    if not isinstance(trajectory, dict):
        return None
    def wire_value(camel: str, snake: str) -> Any:
        """Read either accepted spelling without letting snake_case bypass."""
        if camel in trajectory:
            return trajectory.get(camel)
        return trajectory.get(snake)

    generation_sha256 = wire_value(
        "activeGncReferenceHash",
        "active_gnc_reference_hash",
    )
    candidate_sha256 = wire_value(
        "referenceTrajectoryCandidateHash",
        "reference_trajectory_candidate_hash",
    )
    case_id = wire_value(
        "activeGncReferenceCaseId",
        "active_gnc_reference_case_id",
    )
    mission_input_sha256 = wire_value(
        "activeGncReferenceMissionSha256",
        "active_gnc_reference_mission_sha256",
    )
    raw_runtime_acceptance = wire_value(
        "activeGncReferenceRuntimeAcceptance",
        "active_gnc_reference_runtime_acceptance",
    )
    active_values = (
        generation_sha256,
        case_id,
        mission_input_sha256,
        raw_runtime_acceptance,
    )
    if all(value is None for value in active_values):
        return None
    if (
        not isinstance(generation_sha256, str)
        or len(generation_sha256) != 64
        or any(char not in "0123456789abcdef" for char in generation_sha256)
    ):
        return issue(
            "MISSION_REFERENCE_NOT_ADOPTED",
            "An active GNC reference was selected, but its adoption identity "
            "is incomplete. Re-adopt the current reference or clear the "
            "active reference before signing.",
            "trajectory.activeGncReferenceHash",
        )
    if candidate_sha256 != generation_sha256:
        return issue(
            "MISSION_REFERENCE_CANDIDATE_MISMATCH",
            "The active GNC reference is not the current generated candidate. Regenerate and adopt the current reference before signing.",
            "trajectory.referenceTrajectoryCandidateHash",
        )
    try:
        generated = load_generated_reference(generation_sha256)
    except (ReferenceTrajectoryNotFound, ReferenceTrajectoryInvalid) as exc:
        return issue(
            "MISSION_REFERENCE_UNAVAILABLE",
            f"The adopted generated reference cannot be verified: {exc}",
            "trajectory.activeGncReferenceHash",
        )
    if expected_rocket_id is not None and generated.rocket_id != expected_rocket_id:
        return issue(
            "MISSION_REFERENCE_ROCKET_MISMATCH",
            "The adopted reference belongs to a different rocket. Regenerate it from the pinned vehicle.",
            "trajectory.activeGncReferenceHash",
        )
    if case_id != generated.case_id:
        return issue(
            "MISSION_REFERENCE_CASE_MISMATCH",
            "The adopted reference case identity does not match the generated artifact.",
            "trajectory.activeGncReferenceCaseId",
        )
    generation = generated.generation or {}
    if mission_input_sha256 != generation.get("mission_solve_request_sha256"):
        return issue(
            "MISSION_REFERENCE_INPUT_MISMATCH",
            "The adopted reference mission-input identity does not match the generated artifact.",
            "trajectory.activeGncReferenceMissionSha256",
        )
    package = generated.reference_package
    if package is None or not package.completeness.ready_for_guidance_replay:
        return issue(
            "MISSION_REFERENCE_INCOMPLETE",
            "The generated reference package is not ready for guidance replay.",
            "trajectory.activeGncReferenceHash",
        )
    try:
        artifact_acceptance = _verified_guidance_reference_runtime_acceptance(
            generated
        )
        bound_acceptance = GuidanceReferenceRuntimeAcceptance.model_validate(
            raw_runtime_acceptance
        )
    except (ReferenceTrajectoryInvalid, ValueError) as exc:
        return issue(
            "MISSION_REFERENCE_ACCEPTANCE_INVALID",
            f"The adopted reference acceptance cannot be verified: {exc}",
            "trajectory.activeGncReferenceRuntimeAcceptance",
        )
    if bound_acceptance != artifact_acceptance:
        return issue(
            "MISSION_REFERENCE_ACCEPTANCE_MISMATCH",
            "The adopted runtime acceptance does not match the generated artifact.",
            "trajectory.activeGncReferenceRuntimeAcceptance",
        )
    return None


def _authoritative_frg_reference_projection(
    generated: ReferenceTrajectoryResponse,
    applied: set[str],
) -> Dict[str, Any]:
    """Decode and validate the executable tetac/psic/zm artifact fields."""

    package = generated.reference_package
    if package is None or not package.completeness.ready_for_guidance_replay:
        raise ValueError("fused_reserve generated reference package is not replay-ready")
    attitude = package.attitude_schedule.model_dump(mode="json")
    lateral = package.lateral_reference.model_dump(mode="json")
    burnout = package.burnout_reference.model_dump(mode="json")
    pitch_rows = attitude.get("pitch_schedule")
    lateral_rows = lateral.get("samples_data")
    if not isinstance(pitch_rows, list) or not isinstance(lateral_rows, list):
        raise ValueError(
            "fused_reserve generated package lacks executable attitude/zm tables; "
            "regenerate it"
        )
    try:
        pre_table_hold = bool(pitch_rows) and float(pitch_rows[0]["time_s"]) > 0.0
        expected: Dict[str, Any] = {
            "boost_pitch_schedule_s": [float(row["time_s"]) for row in pitch_rows],
            "boost_pitch_schedule_deg": [float(row["pitch_deg"]) for row in pitch_rows],
            "boost_bearing_schedule_deg": [float(row["bearing_deg"]) for row in pitch_rows],
            **(
                {
                    "boost_pre_table_pitch_hold_deg": float(
                        attitude["pre_table_pitch_hold_deg"]
                    ),
                    "boost_pre_table_bearing_hold_deg": float(
                        attitude["pre_table_bearing_hold_deg"]
                    ),
                }
                if pre_table_hold
                else {}
            ),
            "boost_lateral_schedule_s": [float(row["time_s"]) for row in lateral_rows],
            "boost_lateral_position_m": [
                float(row["lateral_position_m"]) for row in lateral_rows
            ],
            "boost_lateral_velocity_m_s": [
                float(row["lateral_velocity_m_s"]) for row in lateral_rows
            ],
            "boost_lateral_k_vz": float(lateral["k_vz"]),
            "boost_lateral_firing_azimuth_deg": float(
                lateral["firing_azimuth_deg"]
            ),
            "boost_lateral_cross_track_sign": float(lateral["cross_track_sign"]),
        }
        if "burnout_reference" in applied:
            burnout_rows = burnout.get("samples_data")
            if (
                burnout.get("status") != "available"
                or not isinstance(burnout_rows, list)
                or len(burnout_rows) != 1
            ):
                raise ValueError(
                    "fused_reserve applied burnout_reference must contain "
                    "exactly one available sample"
                )
            burnout_speed = burnout_rows[0].get("speed_m_s")
            if (
                not isinstance(burnout_speed, (int, float))
                or isinstance(burnout_speed, bool)
                or not math.isfinite(float(burnout_speed))
                or float(burnout_speed) <= 0.0
            ):
                raise ValueError(
                    "fused_reserve burnout reference speed must be finite and positive"
                )
            expected["boost_burnout_reference_speed_mps"] = float(burnout_speed)
        if "guidance_correction" in applied or "reference_path" in applied:
            if not {"guidance_correction", "reference_path"}.issubset(applied):
                raise ValueError(
                    "fused_reserve applied gama correction must apply both "
                    "guidance_correction and reference_path"
                )
            reference_path = package.reference_path.model_dump(mode="json")
            guidance_correction = package.guidance_correction.model_dump(mode="json")
            correction_rows = guidance_correction.get("coefficients")
            path_rows = reference_path.get("samples_data")
            if (
                guidance_correction.get("status") != "available"
                or reference_path.get("status") != "available"
                or not isinstance(correction_rows, list)
                or len(correction_rows) != 1
                or not isinstance(path_rows, list)
                or len(path_rows) < 2
            ):
                raise ValueError(
                    "fused_reserve applied gama correction requires one "
                    "available guidance_correction row and a non-empty "
                    "available reference_path"
                )
            correction = correction_rows[0]
            gama_reference = {
                "time_s": [float(row["time_s"]) for row in path_rows],
                "downrange_m": [float(row["range_m"]) for row in path_rows],
                "altitude_m": [float(row["altitude_m"]) for row in path_rows],
                "speed_mps": [float(row["speed_m_s"]) for row in path_rows],
            }
            expected["gama_correction"] = {
                "L_x": float(correction["l_x"]),
                "L_y": float(correction["l_y"]),
                "L_v": float(correction["l_v"]),
                "L_gama": float(correction["l_gamma"]),
                "clamp_rad": 0.07,
                "ramp_s": 3.0,
                "reference": gama_reference,
            }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            "fused_reserve generated package contains malformed executable "
            "tetac/psic/zm data; regenerate it"
        ) from exc

    pitch_times = expected["boost_pitch_schedule_s"]
    lateral_times = expected["boost_lateral_schedule_s"]
    runtime_table_abs_tolerance = 1.0e-9
    time_axes_aligned = (
        len(lateral_times) == len(pitch_times)
        and all(
            abs(float(lateral_time) - float(pitch_time))
            <= runtime_table_abs_tolerance
            for pitch_time, lateral_time in zip(pitch_times, lateral_times)
        )
    )
    all_numeric_values = (
        expected["boost_pitch_schedule_s"]
        + expected["boost_pitch_schedule_deg"]
        + expected["boost_bearing_schedule_deg"]
        + expected["boost_lateral_schedule_s"]
        + expected["boost_lateral_position_m"]
        + expected["boost_lateral_velocity_m_s"]
        + [
            expected["boost_lateral_k_vz"],
            expected["boost_lateral_firing_azimuth_deg"],
            expected["boost_lateral_cross_track_sign"],
        ]
    )
    gama = expected.get("gama_correction")
    if isinstance(gama, dict):
        ref = gama.get("reference")
        if not isinstance(ref, dict):
            raise ValueError("fused_reserve gama correction reference is malformed")
        gama_times = ref["time_s"]
        gama_lengths = {
            len(ref["time_s"]),
            len(ref["downrange_m"]),
            len(ref["altitude_m"]),
            len(ref["speed_mps"]),
        }
        all_numeric_values += (
            [
                gama["L_x"],
                gama["L_y"],
                gama["L_v"],
                gama["L_gama"],
                gama["clamp_rad"],
                gama["ramp_s"],
            ]
            + ref["time_s"]
            + ref["downrange_m"]
            + ref["altitude_m"]
            + ref["speed_mps"]
        )
        if (
            gama_lengths != {len(gama_times)}
            or len(gama_times) < 2
            or any(right <= left for left, right in zip(gama_times, gama_times[1:]))
            or float(gama["L_gama"]) <= 0.0
            or float(gama["clamp_rad"]) <= 0.0
            or float(gama["ramp_s"]) < 0.0
        ):
            raise ValueError(
                "fused_reserve gama correction must be finite, active, aligned, "
                "and strictly increasing"
            )
    if (
        not 2 <= len(pitch_times) <= 256
        or not time_axes_aligned
        or any(not math.isfinite(value) for value in all_numeric_values)
        or any(right <= left for left, right in zip(pitch_times, pitch_times[1:]))
        or expected["boost_lateral_k_vz"] <= 0.0
        or expected["boost_lateral_cross_track_sign"] not in (-1.0, 1.0)
    ):
        raise ValueError(
            "fused_reserve generated tetac/psic/zm package must be finite, "
            "aligned on one strictly increasing time axis, and complete"
        )
    return expected


def build_mission_runtime_reference_patch(
    *,
    mission_id: str,
    preset: str,
    existing_frg_params: Any,
) -> Dict[str, Any]:
    """Project one durable Mission adoption into a transient scenario run.

    The client supplies only the Mission record identity. The backend reloads
    the adopted artifact, verifies every sealed identity/acceptance field, and
    derives the runtime tables from that artifact. No browser-supplied table is
    accepted through this seam and neither the Mission nor Scenario is mutated.
    """

    from . import missions

    try:
        mission = missions.get_simulation_scenario(mission_id)
    except HTTPException as exc:
        raise ValueError(f"mission reference record is unavailable: {mission_id}") from exc
    trajectory = mission.draft.trajectory
    issue = mission_reference_binding_issue(
        trajectory,
        expected_rocket_id=preset,
    )
    if issue is not None:
        raise ValueError(
            f"{issue['code']}: {issue['message']} ({issue['field']})"
        )
    if not isinstance(trajectory, dict):
        raise ValueError("mission has no adopted guidance reference")

    def wire_value(camel: str, snake: str) -> Any:
        return trajectory.get(camel, trajectory.get(snake))

    generation_sha256 = wire_value(
        "activeGncReferenceHash", "active_gnc_reference_hash"
    )
    generated = load_generated_reference(generation_sha256)
    generation = generated.generation or {}
    package = generated.reference_package
    if package is None:
        raise ValueError("mission generated reference package is absent")
    runtime_acceptance = _verified_guidance_reference_runtime_acceptance(generated)
    applied = ["attitude_schedule", "lateral_reference"]
    if package.burnout_reference.status == "available":
        applied.append("burnout_reference")
    missing = [
        *package.completeness.partial,
        *package.completeness.missing,
    ]
    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": generated.rocket_id,
        "caseId": generated.case_id,
        "artifactSha256": generation_sha256,
        "sourceArtifactSha256": generation.get("source_artifact_sha256"),
        "missionSolveRequestSha256": generation.get(
            "mission_solve_request_sha256"
        ),
        "runtimeAcceptance": runtime_acceptance_wire(runtime_acceptance),
        "readyForGuidanceReplay": package.completeness.ready_for_guidance_replay,
        "readyForControlTuningReference": (
            package.completeness.ready_for_control_tuning_reference
        ),
        "appliedComponents": applied,
        "missingComponents": missing,
    }
    runtime = (
        existing_frg_params.model_dump(mode="json", exclude_none=True)
        if hasattr(existing_frg_params, "model_dump")
        else dict(existing_frg_params or {})
    )
    runtime.update(
        _authoritative_frg_reference_projection(generated, set(applied))
    )
    validate_fused_runtime_reference(
        preset=preset,
        binding=binding,
        frg_params=runtime,
    )
    return {
        "guidanceReferencePackage": binding,
        "frgParams": runtime,
    }


def validate_fused_runtime_reference(
    *,
    preset: Optional[str],
    binding: Any,
    frg_params: Any,
    run_purpose: str = "mission_simulation",
) -> None:
    """Verify the exact adopted tetac/psic/zm package before fused GNC runs.

    The generated artifact is the authority. Browser state and the rocket
    catalog are never accepted as an alternative table source.
    """

    if binding is None:
        raise ValueError(
            "fused_reserve requires an adopted mission-generated guidance "
            "reference package; generate and adopt the mission reference first"
        )

    def values(value: Any) -> Dict[str, Any]:
        if isinstance(value, dict):
            return value
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json", by_alias=False, exclude_none=True)
        return {}

    # GuidanceReferencePackageBinding intentionally has a custom wire
    # serializer that always emits camelCase so persisted signed drafts keep
    # their established JSON shape.  Runtime validation, however, operates on
    # the Python field names.  Read the typed model directly when available
    # and normalize a raw wire dictionary otherwise; do not depend on
    # model_dump(by_alias=False), because the custom serializer owns that
    # output shape.
    binding_fields = (
        ("rocket_id", "rocketId"),
        ("case_id", "caseId"),
        ("artifact_sha256", "artifactSha256"),
        ("source_artifact_sha256", "sourceArtifactSha256"),
        ("mission_solve_request_sha256", "missionSolveRequestSha256"),
        ("runtime_acceptance", "runtimeAcceptance"),
        ("ready_for_guidance_replay", "readyForGuidanceReplay"),
        (
            "ready_for_control_tuning_reference",
            "readyForControlTuningReference",
        ),
        ("applied_components", "appliedComponents"),
        ("missing_components", "missingComponents"),
    )
    if all(hasattr(binding, python_name) for python_name, _ in binding_fields):
        bound = {
            python_name: getattr(binding, python_name)
            for python_name, _ in binding_fields
        }
    else:
        wire_bound = values(binding)
        bound = {
            python_name: wire_bound.get(
                python_name,
                wire_bound.get(wire_name),
            )
            for python_name, wire_name in binding_fields
        }
    generation_sha256 = bound.get("artifact_sha256")
    if not isinstance(generation_sha256, str):
        raise ValueError("fused_reserve reference binding has no generation hash")
    for identity_name in (
        "source_artifact_sha256",
        "mission_solve_request_sha256",
    ):
        identity = bound.get(identity_name)
        if (
            not isinstance(identity, str)
            or len(identity) != 64
            or any(char not in "0123456789abcdef" for char in identity)
        ):
            raise ValueError(
                f"fused_reserve reference binding has no valid {identity_name}"
            )
    if bound.get("ready_for_guidance_replay") is not True:
        raise ValueError("fused_reserve reference binding is not ready for guidance replay")
    applied = set(bound.get("applied_components") or [])
    required_components = {"attitude_schedule", "lateral_reference"}
    if not required_components.issubset(applied):
        raise ValueError(
            "fused_reserve reference binding must apply both attitude_schedule "
            "and lateral_reference"
        )

    try:
        generated = load_generated_reference(generation_sha256)
    except (ReferenceTrajectoryNotFound, ReferenceTrajectoryInvalid) as exc:
        raise ValueError(
            "fused_reserve adopted reference artifact cannot be loaded or "
            f"verified: {exc}"
        ) from exc
    if preset is None or generated.rocket_id != preset:
        raise ValueError(
            "fused_reserve reference rocket identity does not match the active vehicle"
        )
    if bound.get("rocket_id") != generated.rocket_id or bound.get(
        "case_id"
    ) != generated.case_id:
        raise ValueError("fused_reserve reference binding identity mismatch")
    generation = generated.generation or {}
    reference_authority = generation.get(
        "reference_authority", "mission_generated"
    )
    if reference_authority not in {
        "mission_generated",
        "engineering_source_compatibility",
    }:
        raise ValueError(
            "fused_reserve generated reference has an unknown authority"
        )
    if (
        reference_authority == "engineering_source_compatibility"
        and run_purpose != "gnc_design"
    ):
        raise ValueError(
            "engineering source-compatibility reference is comparison-only "
            "and requires run_purpose='gnc_design'"
        )
    if bound.get("source_artifact_sha256") != generation.get(
        "source_artifact_sha256"
    ):
        raise ValueError("fused_reserve source-artifact identity mismatch")
    if bound.get("mission_solve_request_sha256") != generation.get(
        "mission_solve_request_sha256"
    ):
        raise ValueError("fused_reserve mission-solve identity mismatch")
    if reference_authority == "engineering_source_compatibility":
        # Explicit offline comparison runs have a separate, non-adoptable
        # authorization lane. They never satisfy Mission generation authority.
        acceptance = generation.get("acceptance")
        raw_acceptance = generation.get(
            "guidance_reference_runtime_acceptance"
        )
        if (
            generation.get("mode") != "source_compatibility_replay"
            or not isinstance(acceptance, dict)
            or acceptance.get("semantic_role")
            != "source_compatibility_comparator"
            or acceptance.get("acceptance_eligible") is not False
        ):
            raise ValueError(
                "fused_reserve external comparison evidence is invalid"
            )
        try:
            artifact_runtime_acceptance = (
                GuidanceReferenceRuntimeAcceptance.model_validate(
                    raw_acceptance
                )
            )
        except ValueError as exc:
            raise ValueError(
                "fused_reserve external comparison authorization is invalid"
            ) from exc
    else:
        try:
            artifact_runtime_acceptance = (
                _verified_guidance_reference_runtime_acceptance(generated)
            )
        except ReferenceTrajectoryInvalid as exc:
            raise ValueError(
                f"fused_reserve generated reference is not authorized: {exc}"
            ) from exc
    raw_bound_runtime_acceptance = bound.get("runtime_acceptance")
    if raw_bound_runtime_acceptance is None:
        acceptance = generation.get("acceptance")
        if (
            not isinstance(acceptance, dict)
            or acceptance.get("overall_pass") is not True
        ):
            raise ValueError(
                "fused_reserve reference binding has no typed software/SIL "
                "runtime acceptance"
            )
    else:
        try:
            bound_runtime_acceptance = (
                raw_bound_runtime_acceptance
                if isinstance(
                    raw_bound_runtime_acceptance,
                    GuidanceReferenceRuntimeAcceptance,
                )
                else GuidanceReferenceRuntimeAcceptance.model_validate(
                    raw_bound_runtime_acceptance
                )
            )
        except ValueError as exc:
            raise ValueError(
                "fused_reserve reference binding runtime acceptance is "
                f"invalid: {exc}"
            ) from exc
        if bound_runtime_acceptance != artifact_runtime_acceptance:
            raise ValueError(
                "fused_reserve reference binding runtime acceptance does "
                "not match the sealed artifact"
            )

    expected = _authoritative_frg_reference_projection(generated, applied)
    runtime_table_abs_tolerance = 1.0e-9

    def same_runtime_value(actual: Any, authoritative: Any) -> bool:
        if isinstance(authoritative, list):
            return (
                isinstance(actual, list)
                and len(actual) == len(authoritative)
                and all(
                    same_runtime_value(actual_item, authoritative_item)
                    for actual_item, authoritative_item in zip(
                        actual,
                        authoritative,
                    )
                )
            )
        if isinstance(authoritative, (int, float)) and not isinstance(
            authoritative,
            bool,
        ):
            return (
                isinstance(actual, (int, float))
                and not isinstance(actual, bool)
                and math.isfinite(float(actual))
                and abs(float(actual) - float(authoritative))
                <= runtime_table_abs_tolerance
            )
        return actual == authoritative

    runtime = values(frg_params)
    mismatches = [
        name for name, expected_value in expected.items()
        if not same_runtime_value(runtime.get(name), expected_value)
    ]
    if mismatches:
        raise ValueError(
            "fused_reserve runtime reference differs from the adopted artifact: "
            + ", ".join(sorted(mismatches))
        )

def load_reference_trajectory(rocket_id: str, case_id: str) -> ReferenceTrajectoryResponse:
    path = _artifact_path(rocket_id, case_id)
    if not path.exists():
        raise ReferenceTrajectoryNotFound(
            f"reference trajectory not found for rocket={rocket_id!r}, case={case_id!r}"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReferenceTrajectoryInvalid(f"{path}: invalid JSON: {exc}") from exc
    raw.setdefault("reference_package", _reference_package_from_artifact_dict(raw))
    try:
        return ReferenceTrajectoryResponse.model_validate(raw)
    except Exception as exc:  # noqa: BLE001 - Pydantic error is surfaced as 422 detail
        raise ReferenceTrajectoryInvalid(f"{path}: invalid reference trajectory: {exc}") from exc


def create_engineering_source_compatibility_reference(
    *,
    rocket_id: str,
    case_id: str,
    mission_solve_request: Dict[str, Any],
    lateral_velocity_error_weight: float,
    lateral_cross_track_sign: float,
) -> ReferenceTrajectoryResponse:
    """Seal the adopted source tables for a same-input engineering replay.

    This is deliberately *not* operational reference generation.  It creates
    a deterministic, immutable comparison artifact from the adopted source
    case so a replacement-law run can be evaluated with the exact tetac/psic/
    zm inputs that produced the source result.  Runtime validation permits the
    artifact only for ``run_purpose='gnc_design'`` and the Mission adoption
    endpoint rejects it, so source answers cannot leak into an operational
    mission workflow.
    """

    if not isinstance(mission_solve_request, dict):
        raise ReferenceTrajectoryInvalid(
            "source-compatibility mission_solve_request must be an object"
        )
    if (
        not math.isfinite(lateral_velocity_error_weight)
        or lateral_velocity_error_weight <= 0.0
    ):
        raise ReferenceTrajectoryInvalid(
            "source-compatibility lateral velocity-error weight must be finite and positive"
        )
    if lateral_cross_track_sign not in (-1.0, 1.0):
        raise ReferenceTrajectoryInvalid(
            "source-compatibility cross-track sign must be exactly -1 or +1"
        )

    source = load_reference_trajectory(rocket_id, case_id)
    if source.reference_inputs is None:
        raise ReferenceTrajectoryInvalid(
            "source-compatibility reference requires sealed reference inputs"
        )
    if source.reference_package is None:
        raise ReferenceTrajectoryInvalid(
            "source-compatibility reference requires a source reference package"
        )
    source_package = source.reference_package.model_dump(
        mode="json", by_alias=True
    )
    available = set(source_package["completeness"]["available"])
    required = {"attitude_schedule", "lateral_reference"}
    if not required.issubset(available):
        raise ReferenceTrajectoryInvalid(
            "source-compatibility reference lacks attitude_schedule or lateral_reference"
        )
    attitude_rows = source_package["attitude_schedule"].get(
        "pitch_schedule"
    )
    lateral_rows = source_package["lateral_reference"].get(
        "samples_data"
    )
    if not isinstance(attitude_rows, list) or not attitude_rows:
        raise ReferenceTrajectoryInvalid(
            "source-compatibility attitude schedule is empty"
        )
    if not isinstance(lateral_rows, list) or not lateral_rows:
        raise ReferenceTrajectoryInvalid(
            "source-compatibility lateral schedule is empty"
        )

    engagement = source.reference_inputs.engagement
    if float(attitude_rows[0]["time_s"]) > 0.0:
        source_package["attitude_schedule"].update(
            {
                "pre_table_pitch_hold_deg": float(engagement.teta0_deg),
                "pre_table_bearing_hold_deg": float(
                    engagement.firing_azimuth_deg
                ),
                "pre_table_hold_source": (
                    "reference_inputs.engagement.teta0_deg+firing_azimuth_deg"
                ),
            }
        )
    source_package["lateral_reference"].update(
        {
            "k_vz": float(lateral_velocity_error_weight),
            "firing_azimuth_deg": float(engagement.firing_azimuth_deg),
            "cross_track_sign": float(lateral_cross_track_sign),
        }
    )
    source_package["completeness"].update(
        {
            "ready_for_guidance_replay": True,
            "ready_for_control_tuning_reference": True,
        }
    )

    data = source.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["reference_package"] = source_package
    data["generation"] = {
        "mode": "source_compatibility_replay",
        "reference_authority": "engineering_source_compatibility",
        "reference_input_mode": "catalog_case",
        "source_artifact_sha256": source.artifact_sha256,
        "mission_solve_request_sha256": _stable_sha256(
            mission_solve_request
        ),
        "guidance_reference_runtime_acceptance": runtime_acceptance_wire(
            software_sil_runtime_acceptance()
        ),
        "source_table_contract": {
            "attitude_source": source_package["attitude_schedule"][
                "source"
            ],
            "lateral_source": source_package["lateral_reference"][
                "source"
            ],
            "lateral_velocity_error_weight": float(
                lateral_velocity_error_weight
            ),
            "lateral_cross_track_sign": float(lateral_cross_track_sign),
            "firing_azimuth_deg": float(engagement.firing_azimuth_deg),
        },
        "acceptance": {
            "overall_pass": False,
            "diagnostic_overall_pass": True,
            "acceptance_eligible": False,
            "formal_numerical_parity_status": "not_evaluable",
            "qualification_status": "not_qualified",
            "semantic_role": "source_compatibility_comparator",
        },
        "note": (
            "Comparison-only replay of the adopted source tetac/psic/zm "
            "tables. It is forbidden in mission_simulation and cannot be "
            "adopted by a Mission record."
        ),
    }
    response = _seal_generated_reference_response(data)
    _store_generated_reference(response)
    return response


def list_reference_trajectory_cases(rocket_id: str) -> ReferenceTrajectoryCaseList:
    root = _catalog_root() / rocket_id / "reference_trajectories"
    if not root.exists():
        return ReferenceTrajectoryCaseList(rocket_id=rocket_id, cases=[])
    if not root.is_dir():
        raise ReferenceTrajectoryInvalid(f"{root}: reference_trajectories is not a directory")
    cases: List[ReferenceTrajectoryCaseSummary] = []
    for path in sorted(root.glob("*.json")):
        case_id = path.stem
        ref = load_reference_trajectory(rocket_id, case_id)
        cases.append(
            ReferenceTrajectoryCaseSummary(
                rocket_id=rocket_id,
                case_id=ref.case_id,
                legacy_case=ref.legacy_case,
                artifact_sha256=ref.artifact_sha256,
                simulator=ref.source.simulator,
            )
        )
    return ReferenceTrajectoryCaseList(rocket_id=rocket_id, cases=cases)


def _stable_sha256(value: Any) -> str:
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _component_status(rows: List[Any], *, absent_status: str = "missing") -> str:
    return "available" if rows else absent_status


def _component(
    *,
    status: str,
    source: str,
    samples: int,
    consumer: str,
    note: str,
    **extra: Any,
) -> Dict[str, Any]:
    payload = {
        "status": status,
        "source": source,
        "samples": samples,
        "consumer": consumer,
        "note": note,
    }
    payload.update(extra)
    return payload


def _reference_package_from_artifact_dict(artifact: Dict[str, Any]) -> Dict[str, Any]:
    """Expose the complete reference package consumed by guidance/design."""

    legacy = artifact.get("legacy_reference") if isinstance(artifact, dict) else None
    if not isinstance(legacy, dict):
        legacy = {}
    guidance = artifact.get("guidance_params") if isinstance(artifact, dict) else None
    if not isinstance(guidance, dict):
        guidance = {}

    attitude_rows = list(legacy.get("attitude_schedule") or [])
    if not attitude_rows:
        times = list(guidance.get("pitch_program_schedule_s") or [])
        pitches = list(guidance.get("pitch_program_schedule_deg") or [])
        bearings = list(guidance.get("pitch_program_bearing_schedule_deg") or [])
        attitude_rows = [
            {"time_s": t, "modern_pitch_command_deg": p, "bearing_deg": b}
            for t, p, b in zip(times, pitches, bearings)
        ]

    position_rows = list(legacy.get("position_samples") or [])
    zm_rows = list(legacy.get("zm_samples") or [])
    guidance_rows = list(legacy.get("guidance_event") or [])
    burnout_rows = list(legacy.get("burnout") or [])

    available: List[str] = []
    missing: List[str] = []
    partial: List[str] = []

    def register(component_id: str, status: str) -> None:
        if status == "available":
            available.append(component_id)
        elif status == "partial":
            partial.append(component_id)
        else:
            missing.append(component_id)

    attitude_status = _component_status(attitude_rows)
    lateral_status = _component_status(zm_rows, absent_status="not_generated_yet")
    path_status = _component_status(position_rows)
    guidance_status = _component_status(guidance_rows, absent_status="not_generated_yet")
    burnout_status = _component_status(burnout_rows, absent_status="not_generated_yet")
    for component_id, status in (
        ("attitude_schedule", attitude_status),
        ("lateral_reference", lateral_status),
        ("reference_path", path_status),
        ("guidance_correction", guidance_status),
        ("burnout_reference", burnout_status),
    ):
        register(component_id, status)

    pitch_schedule = [
        {
            "time_s": float(row.get("time_s", 0.0)),
            "pitch_deg": float(row.get("modern_pitch_command_deg", row.get("pitch_deg", 0.0))),
            "bearing_deg": float(row.get("bearing_deg", 0.0)),
        }
        for row in attitude_rows
        if isinstance(row, dict)
    ]
    lateral_samples = [
        {
            "time_s": float(row.get("time_s", 0.0)),
            "lateral_position_m": float(row.get("zm_col2", row.get("lateral_position_m", 0.0))),
            "lateral_velocity_m_s": float(
                row.get("zm_col3", row.get("lateral_velocity_m_s", 0.0))
            ),
        }
        for row in zm_rows
        if isinstance(row, dict)
    ]
    path_samples = [
        {
            "time_s": float(row.get("time_s", 0.0)),
            "range_m": float(row.get("legacy_x_m", row.get("horizontal_range_m", 0.0))),
            "altitude_m": float(row.get("legacy_y_m", row.get("altitude_m", 0.0))),
            "speed_m_s": float(row.get("speed_m_s", 0.0)),
        }
        for row in position_rows
        if isinstance(row, dict)
    ]
    correction_samples = [
        {
            "time_s": float(row.get("time_s", 0.0)),
            "l_x": float(row.get("col2", row.get("l_x", 0.0))),
            "l_y": float(row.get("col3", row.get("l_y", 0.0))),
            "l_v": float(row.get("col4", row.get("l_v", 0.0))),
            "l_gamma": float(row.get("col5", row.get("l_gamma", 0.0))),
        }
        for row in guidance_rows
        if isinstance(row, dict)
    ]
    burnout_samples = [
        {
            "time_s": float(row.get("time_s", 0.0)),
            "speed_m_s": float(row.get("speed_m_s", 0.0)),
            "body_pitch_rad": float(
                row.get("body_pitch_rad", row.get("gamma_rad", 0.0))
            ),
        }
        for row in burnout_rows
        if isinstance(row, dict)
    ]

    generation = artifact.get("generation")
    generation_accepted = bool(
        isinstance(generation, dict)
        and isinstance(generation.get("acceptance"), dict)
        and generation["acceptance"].get("overall_pass") is True
    )
    return {
        "schema": "jih-m13-reference-package.v1",
        "attitude_schedule": _component(
            status=attitude_status,
            source=(
                "legacy_reference.attitude_schedule"
                if legacy.get("attitude_schedule")
                else "guidance_params.pitch_program_*"
            ),
            samples=len(pitch_schedule),
            consumer="guidance.pitch_program",
            note="Pitch and bearing command table used by the tabulated guidance law.",
            pitch_schedule=pitch_schedule,
        ),
        "lateral_reference": _component(
            status=lateral_status,
            source="legacy_reference.zm_samples",
            samples=len(lateral_samples),
            consumer="guidance.yaw_lateral_reference",
            note="Legacy zm.dat projection: lateral position and lateral velocity reference.",
            samples_data=lateral_samples,
        ),
        "reference_path": _component(
            status=path_status,
            source="legacy_reference.position_samples",
            samples=len(path_samples),
            consumer="guidance.gamma_correction_and_control_design_reference",
            note="Reference range/altitude/speed path used for replay comparison and control design context.",
            samples_data=path_samples,
        ),
        "guidance_correction": _component(
            status=guidance_status,
            source="legacy_reference.guidance_event",
            samples=len(correction_samples),
            consumer="guidance.Gama_correction",
            note="Legacy guidance.dat coefficients Lx/Ly/Lv/Lgamma for path/gamma correction.",
            coefficients=correction_samples,
        ),
        "burnout_reference": _component(
            status=burnout_status,
            source="legacy_reference.burnout",
            samples=len(burnout_samples),
            consumer="guidance.velocity_correction_trigger",
            note="Legacy BurnOutVelocity.dat reference used by replay/correction logic.",
            samples_data=burnout_samples,
        ),
        "completeness": {
            # A catalog oracle proves what must be matched; it is not the
            # generated package that the modern GNC stack is allowed to fly.
            "ready_for_guidance_replay": (
                generation_accepted and attitude_status == "available"
            ),
            "ready_for_control_tuning_reference": (
                generation_accepted
                and path_status == "available"
                and guidance_status == "available"
            ),
            "available": available,
            "partial": partial,
            "missing": missing,
        },
    }


def _reference_package_from_generation(
    *,
    attitude_schedule: List[Dict[str, float]],
    lateral_samples: List[Dict[str, float]],
    position_samples: List[Dict[str, float]],
    guidance_event: Dict[str, float],
    burnout: Dict[str, float],
    firing_azimuth_deg: float,
    accepted: bool,
) -> Dict[str, Any]:
    """Build the GNC-consumable package from modern generated outputs only."""

    if not attitude_schedule:
        raise ReferenceTrajectoryInvalid(
            "generated reference package requires a non-empty attitude schedule"
        )
    if not position_samples:
        raise ReferenceTrajectoryInvalid(
            "generated reference package requires a non-empty realized path"
        )
    pre_table_hold = float(attitude_schedule[0]["time_s"]) > 0.0
    initial_reference_state = position_samples[0]

    available = [
        "attitude_schedule",
        "lateral_reference",
        "reference_path",
        "guidance_correction",
        "burnout_reference",
    ]
    return {
        "schema": "jih-m13-reference-package.v1",
        "attitude_schedule": _component(
            status="available",
            source="generation.generated_reference.attitude_schedule",
            samples=len(attitude_schedule),
            consumer="guidance.pitch_program",
            note="Modern generated pitch and bearing table; never copied from the oracle.",
            **(
                {
                    # The interval before the first authored table row belongs
                    # to the generated artifact too.  Seal the realized
                    # reference body's initial pose rather than reaching back
                    # to the authoring seed (Teta0) during GNC adoption.
                    "pre_table_pitch_hold_deg": float(
                        initial_reference_state["body_pitch_deg"]
                    ),
                    "pre_table_bearing_hold_deg": float(
                        initial_reference_state["body_heading_deg"]
                    ),
                    "pre_table_hold_source": (
                        "generation.generated_reference.position_samples[0]"
                    ),
                }
                if pre_table_hold
                else {}
            ),
            pitch_schedule=[
                {
                    "time_s": float(row["time_s"]),
                    "pitch_deg": float(row["pitch_command_deg"]),
                    "bearing_deg": float(row["bearing_command_deg"]),
                }
                for row in attitude_schedule
            ],
        ),
        "lateral_reference": _component(
            status="available",
            source="generation.generated_reference.lateral_samples",
            samples=len(lateral_samples),
            consumer="guidance.yaw_lateral_reference",
            note="Modern generated lateral position and velocity reference.",
            samples_data=lateral_samples,
            k_vz=20.0,
            firing_azimuth_deg=float(firing_azimuth_deg),
            cross_track_sign=1.0,
        ),
        "reference_path": _component(
            status="available",
            source="generation.generated_reference.position_samples",
            samples=len(position_samples),
            consumer="guidance.gamma_correction_and_control_design_reference",
            note="Modern generated path used for guidance replay and control tuning.",
            samples_data=[
                {
                    "time_s": float(row["time_s"]),
                    "range_m": float(row["horizontal_range_m"]),
                    "altitude_m": float(row["altitude_m"]),
                    "speed_m_s": float(row["speed_m_s"]),
                }
                for row in position_samples
            ],
        ),
        "guidance_correction": _component(
            status="available",
            source="generation.generated_reference.guidance_event",
            samples=1,
            consumer="guidance.Gama_correction",
            note=(
                "Modern generated guidance linearization; operational "
                "generation validity is mandatory."
            ),
            coefficients=[
                {
                    "time_s": float(guidance_event["time_s"]),
                    "l_x": float(guidance_event["position_sensitivity_x"]),
                    "l_y": float(guidance_event["position_sensitivity_y"]),
                    "l_v": float(guidance_event["speed_sensitivity_s"]),
                    "l_gamma": float(
                        guidance_event["flight_path_angle_sensitivity_m"]
                    ),
                }
            ],
        ),
        "burnout_reference": _component(
            status="available",
            source="generation.generated_reference.burnout",
            samples=1,
            consumer="guidance.velocity_correction_trigger",
            note="Modern generated burnout state used by the correction law.",
            samples_data=[burnout],
        ),
        "completeness": {
            "ready_for_guidance_replay": accepted,
            "ready_for_control_tuning_reference": accepted,
            "available": available,
            "partial": [],
            "missing": [],
        },
    }


def _independent_reference_package(
    *,
    attitude_schedule: List[Dict[str, float]],
    lateral_samples: List[Dict[str, float]],
    firing_azimuth_deg: float,
    guidance_replay_authorized: bool,
) -> Dict[str, Any]:
    """Expose only components actually authored by the open-loop pass."""

    deferred_note = (
        "Deferred by the operator until independent target-to-launch and "
        "tetac/psic/zm parity is understood and accepted."
    )
    return {
        "schema": "jih-m13-reference-package.v1",
        "attitude_schedule": _component(
            status="available",
            source="generation.generated_reference.authored_attitude_state_table",
            samples=len(attitude_schedule),
            consumer="guidance.pitch_program",
            note=(
                "Open-loop Aim=2 tetac/psic table with the historical "
                "three-decimal serialization boundary."
            ),
            pitch_schedule=[
                {
                    "time_s": float(row["time_s"]),
                    "pitch_deg": float(row["pitch_command_deg"]),
                    "bearing_deg": float(row["bearing_command_deg"]),
                }
                for row in attitude_schedule
            ],
        ),
        "lateral_reference": _component(
            status="available",
            source="generation.generated_reference.lateral_samples",
            samples=len(lateral_samples),
            consumer="guidance.yaw_lateral_reference",
            note="Open-loop Aim=2 zm position/velocity table.",
            samples_data=lateral_samples,
            k_vz=20.0,
            firing_azimuth_deg=float(firing_azimuth_deg),
            cross_track_sign=1.0,
        ),
        "reference_path": _component(
            status="not_generated_yet",
            source="closed_loop_replay.deferred",
            samples=0,
            consumer="guidance.gamma_correction_and_control_design_reference",
            note=deferred_note,
        ),
        "guidance_correction": _component(
            status="not_generated_yet",
            source="closed_loop_replay.deferred",
            samples=0,
            consumer="guidance.Gama_correction",
            note=deferred_note,
        ),
        "burnout_reference": _component(
            status="not_generated_yet",
            source="closed_loop_replay.deferred",
            samples=0,
            consumer="guidance.velocity_correction_trigger",
            note=deferred_note,
        ),
        "completeness": {
            "ready_for_guidance_replay": bool(guidance_replay_authorized),
            "ready_for_control_tuning_reference": False,
            "available": ["attitude_schedule", "lateral_reference"],
            "partial": [],
            "missing": [
                "reference_path",
                "guidance_correction",
                "burnout_reference",
            ],
        },
    }


def _slug_case_id(value: str) -> str:
    out = []
    for ch in value.strip().lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in {"-", "_", ".", " "}:
            out.append("_")
    slug = "".join(out).strip("_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug or "generated"


def _artifact_hash_payload(artifact: Dict[str, Any]) -> str:
    # Seal the explicitly authored artifact bytes after canonical key ordering.
    # Schema validation happens separately; default evolution must not rewrite
    # the identity of an immutable source artifact.
    payload = dict(artifact)
    payload.pop("artifact_sha256", None)
    payload.pop("generation", None)
    payload.pop("reference_package", None)
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _interp_generated_at(
    samples: List[Dict[str, float]],
    time_s: float,
) -> Optional[Dict[str, float]]:
    if not samples:
        return None
    if time_s < samples[0]["time_s"] or time_s > samples[-1]["time_s"]:
        return None
    for i in range(1, len(samples)):
        left = samples[i - 1]
        right = samples[i]
        if time_s > right["time_s"]:
            continue
        span = right["time_s"] - left["time_s"]
        frac = 0.0 if span <= 0.0 else (time_s - left["time_s"]) / span
        return {
            key: left[key] + frac * (right[key] - left[key])
            for key in ("horizontal_range_m", "altitude_m", "speed_m_s")
        }
    return None


def _rms(values: List[float]) -> float:
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else 0.0


def _path_projection_parity(
    *,
    legacy: LegacyReferencePayload,
    generated_samples: List[Dict[str, float]],
) -> Dict[str, Any]:
    range_errors: List[float] = []
    altitude_errors: List[float] = []
    speed_errors: List[float] = []
    for legacy_sample in legacy.position_samples:
        generated = _interp_generated_at(generated_samples, legacy_sample.time_s)
        if generated is None:
            continue
        range_errors.append(generated["horizontal_range_m"] - legacy_sample.legacy_x_m)
        altitude_errors.append(generated["altitude_m"] - legacy_sample.legacy_y_m)
        speed_errors.append(generated["speed_m_s"] - legacy_sample.speed_m_s)
    return {
        "coordinate_mapping": {
            "legacy_x_m": "generated.horizontal_range_m",
            "legacy_y_m": "generated.altitude_m",
            "legacy_speed_m_s": "generated.speed_m_s",
        },
        "legacy_samples": len(legacy.position_samples),
        "generated_samples": len(generated_samples),
        "compared_samples": len(range_errors),
        "range_rmse_m": _rms(range_errors),
        "range_max_abs_m": max((abs(v) for v in range_errors), default=0.0),
        "altitude_rmse_m": _rms(altitude_errors),
        "altitude_max_abs_m": max((abs(v) for v in altitude_errors), default=0.0),
        "speed_rmse_m_s": _rms(speed_errors),
        "speed_max_abs_m_s": max((abs(v) for v in speed_errors), default=0.0),
    }


def _max_abs_delta(left: List[float], right: List[float]) -> float:
    return max((abs(a - b) for a, b in zip(left, right)), default=0.0)


def _quat_pitch_rad(quat: List[float]) -> float:
    if len(quat) != 4:
        raise ReferenceTrajectoryInvalid("snapshot quaternion must have four components")
    qw, qx, qy, qz = (float(v) for v in quat)
    sinp = 2.0 * (qw * qy - qz * qx)
    return math.asin(max(-1.0, min(1.0, sinp)))


def _legacy_inertial_attitude_rad(
    snapshot: Any,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> Tuple[float, float, float]:
    """Project a modern body→NED attitude into old ``M_attitude`` semantics.

    The Aim=2 writer did not derive ``tetam``/``psim`` from a launch-local
    Euler decomposition. ``SUBSYS.CPP::trmf`` first formed ``mi2f`` from the
    rotating-Earth quaternion, combined it with ``mi2b``, and
    ``M_attitude(mi2b, ...)`` then extracted the inertial angles.  Preserve
    that coordinate contract here; using local NED pitch silently drops the
    Earth-rotation term from every authored ``tetac``/``psic`` row.
    """

    quat = np.asarray(list(snapshot.quat), dtype=float)
    if quat.shape != (4,) or not np.all(np.isfinite(quat)):
        raise ReferenceTrajectoryInvalid(
            "snapshot quaternion must contain four finite components"
        )
    quat_norm = float(np.linalg.norm(quat))
    if not math.isfinite(quat_norm) or quat_norm <= 1.0e-12:
        raise ReferenceTrajectoryInvalid("snapshot quaternion has zero norm")
    qw, qx, qy, qz = (float(value) for value in quat / quat_norm)

    launch_latitude_deg = float(launch_latitude_deg)
    firing_azimuth_deg = float(firing_azimuth_deg)
    time_s = float(snapshot.t)
    if not all(
        math.isfinite(value)
        for value in (launch_latitude_deg, firing_azimuth_deg, time_s)
    ):
        raise ReferenceTrajectoryInvalid(
            "legacy inertial attitude requires finite time, latitude, and azimuth"
        )

    # Modern Hamilton quaternion: body FRD → launch NED.
    body_to_ned = np.asarray(
        [
            [
                1.0 - 2.0 * (qy * qy + qz * qz),
                2.0 * (qx * qy - qw * qz),
                2.0 * (qx * qz + qw * qy),
            ],
            [
                2.0 * (qx * qy + qw * qz),
                1.0 - 2.0 * (qx * qx + qz * qz),
                2.0 * (qy * qz - qw * qx),
            ],
            [
                2.0 * (qx * qz - qw * qy),
                2.0 * (qy * qz + qw * qx),
                1.0 - 2.0 * (qx * qx + qy * qy),
            ],
        ],
        dtype=float,
    )

    azimuth_rad = math.radians(firing_azimuth_deg)
    ned_to_firing_local = np.asarray(
        [
            [math.cos(azimuth_rad), math.sin(azimuth_rad), 0.0],
            [-math.sin(azimuth_rad), math.cos(azimuth_rad), 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=float,
    )
    firing_local_from_modern_body = ned_to_firing_local @ body_to_ned

    # Old firing axes are [downrange, up, right]; modern local axes are
    # [downrange, right, down]. Old body axes are [forward, up, right] while
    # the modern body is FRD.
    old_firing_to_modern_local = np.asarray(
        [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]],
        dtype=float,
    )
    modern_body_to_old_body = np.asarray(
        [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
        dtype=float,
    )
    old_body_to_old_firing = (
        old_firing_to_modern_local.T
        @ firing_local_from_modern_body
        @ modern_body_to_old_body.T
    )

    # Exact constants and q2m layout from M273NH.H/SUBNAV.CPP. This is a
    # recovered-reference authoring convention, not a second runtime Earth
    # model or an operator-selectable policy.
    earth_rotation_rate_rad_s = 7.29211533e-5
    latitude_rad = math.radians(launch_latitude_deg)
    half_rotation_rad = 0.5 * earth_rotation_rate_rad_s * time_s
    sin_half_rotation = math.sin(half_rotation_rad)
    earth_quat = (
        math.cos(half_rotation_rad),
        math.cos(latitude_rad) * math.cos(azimuth_rad) * sin_half_rotation,
        math.sin(latitude_rad) * sin_half_rotation,
        -math.cos(latitude_rad) * math.sin(azimuth_rad) * sin_half_rotation,
    )
    w, x, y, z = earth_quat
    inertial_to_old_firing = np.asarray(
        [
            [
                w * w + x * x - y * y - z * z,
                2.0 * (x * y + w * z),
                2.0 * (x * z - w * y),
            ],
            [
                2.0 * (x * y - w * z),
                w * w - x * x + y * y - z * z,
                2.0 * (w * x + y * z),
            ],
            [
                2.0 * (x * z + w * y),
                2.0 * (y * z - w * x),
                w * w - x * x - y * y + z * z,
            ],
        ],
        dtype=float,
    )
    inertial_to_old_body = (
        old_body_to_old_firing.T @ inertial_to_old_firing
    )

    pitch_rad = math.asin(
        max(-1.0, min(1.0, float(inertial_to_old_body[0, 1])))
    )
    if abs(pitch_rad) <= math.radians(80.0):
        roll_rad = -math.atan2(
            float(inertial_to_old_body[2, 1]),
            float(inertial_to_old_body[1, 1]),
        )
        yaw_rad = -math.atan2(
            float(inertial_to_old_body[0, 2]),
            float(inertial_to_old_body[0, 0]),
        )
    else:
        roll_rad = math.atan2(
            float(inertial_to_old_body[1, 2]),
            float(inertial_to_old_body[2, 2]),
        )
        pitch_rad = math.atan2(
            float(inertial_to_old_body[0, 1]),
            float(inertial_to_old_body[0, 0]),
        )
        yaw_rad = -math.asin(
            max(-1.0, min(1.0, float(inertial_to_old_body[0, 2])))
        )
    return roll_rad, pitch_rad, yaw_rad


def _plant_gravity_magnitude_m_s2(snapshot: Any) -> float:
    """Return the gravity magnitude actually applied by the active plant.

    Reference authoring must not guess which gravity profile was selected and
    must not carry a second formula. ``SimSnapshot.gravity_ned_m_s2`` is
    stamped by the plant at the same canonical tick used by the trajectory.
    """

    gravity = getattr(snapshot, "gravity_ned_m_s2", None)
    if gravity is None or len(gravity) != 3:
        raise ReferenceTrajectoryInvalid(
            "attitude authoring requires three-component active plant gravity"
        )
    gravity_ned_m_s2 = np.asarray(gravity, dtype=float)
    if not np.all(np.isfinite(gravity_ned_m_s2)):
        raise ReferenceTrajectoryInvalid(
            "attitude authoring received non-finite active plant gravity"
        )
    gravity_magnitude_m_s2 = float(np.linalg.norm(gravity_ned_m_s2))
    if not math.isfinite(gravity_magnitude_m_s2) or not (
        1.0 <= gravity_magnitude_m_s2 <= 20.0
    ):
        raise ReferenceTrajectoryInvalid(
            "attitude authoring received an invalid active plant gravity magnitude"
        )
    return gravity_magnitude_m_s2


def _legacy_y19_raw_derivative_rad_s(
    snapshot: Any,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> float:
    """Evaluate the physical y19 rate without its discrete time gate."""

    speed_m_s = math.sqrt(sum(float(value) ** 2 for value in snapshot.vel_ned))
    if speed_m_s <= 1.0e-9:
        return 0.0
    _, pitch_rad, _ = _legacy_inertial_attitude_rad(
        snapshot,
        launch_latitude_deg=launch_latitude_deg,
        firing_azimuth_deg=firing_azimuth_deg,
    )
    gravity_magnitude_m_s2 = _plant_gravity_magnitude_m_s2(snapshot)
    return -gravity_magnitude_m_s2 * math.cos(pitch_rad) / speed_m_s


def _legacy_y19_derivative_rad_s(
    snapshot: Any,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> float:
    """Port ``SUBSYS.CPP::dy[19] = -magg*cos(tetam)/vm`` exactly."""

    time_s = float(snapshot.t)
    if time_s < 1.0 or time_s >= 80.0:
        return 0.0
    return _legacy_y19_raw_derivative_rad_s(
        snapshot,
        launch_latitude_deg=launch_latitude_deg,
        firing_azimuth_deg=firing_azimuth_deg,
    )


def _legacy_serialized_three_decimals(value: float) -> float:
    """Apply the observable ``fprintf("%.3f")`` authoring boundary.

    The old Aim=2 pass did not hand its in-memory doubles directly to the
    later replay.  It wrote ``tetac.dat``, ``psic.dat`` and ``zm.dat`` with
    three decimals, then re-read the attitude files.  The serialized value is
    therefore the authored reference, not merely a display representation.
    """

    if not math.isfinite(value):
        raise ReferenceTrajectoryInvalid(
            "legacy reference authoring cannot serialize a non-finite value"
        )
    return float(format(value, ".3f"))


def _rk4_y19_rows(
    history: List[Any],
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> List[Dict[str, float]]:
    """Integrate the authored pitch state with the system RK4 policy."""

    if len(history) < 2:
        raise ReferenceTrajectoryInvalid(
            "attitude synthesis run returned insufficient history"
        )

    state_rad = 0.0
    rows: List[Dict[str, float]] = []

    def gated_derivative(time_s: float, raw_derivative_rad_s: float) -> float:
        if time_s < 1.0 or time_s >= 80.0:
            return 0.0
        return raw_derivative_rad_s

    for left, right in zip(history, history[1:]):
        left_time_s = float(left.t)
        right_time_s = float(right.t)
        dt_s = right_time_s - left_time_s
        if not math.isfinite(dt_s) or dt_s <= 0.0:
            raise ReferenceTrajectoryInvalid(
                "attitude synthesis history must be strictly time ordered"
            )
        rows.append(
            {"time_s": left_time_s, "state_deg": math.degrees(state_rad)}
        )
        left_raw_derivative_rad_s = _legacy_y19_raw_derivative_rad_s(
            left,
            launch_latitude_deg=launch_latitude_deg,
            firing_azimuth_deg=firing_azimuth_deg,
        )
        right_raw_derivative_rad_s = _legacy_y19_raw_derivative_rad_s(
            right,
            launch_latitude_deg=launch_latitude_deg,
            firing_azimuth_deg=firing_azimuth_deg,
        )
        midpoint_time_s = left_time_s + 0.5 * dt_s
        midpoint_raw_derivative_rad_s = 0.5 * (
            left_raw_derivative_rad_s + right_raw_derivative_rad_s
        )
        k1 = gated_derivative(left_time_s, left_raw_derivative_rad_s)
        k2 = gated_derivative(
            midpoint_time_s, midpoint_raw_derivative_rad_s
        )
        k3 = k2
        k4 = gated_derivative(right_time_s, right_raw_derivative_rad_s)
        state_rad += (dt_s / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)

    rows.append(
        {
            "time_s": float(history[-1].t),
            "state_deg": math.degrees(state_rad),
        }
    )
    return rows


def _interp_scalar(samples: List[Dict[str, float]], time_s: float, key: str) -> Optional[float]:
    if not samples:
        return None
    if time_s < samples[0]["time_s"] or time_s > samples[-1]["time_s"]:
        return None
    for i in range(1, len(samples)):
        left = samples[i - 1]
        right = samples[i]
        if time_s > right["time_s"]:
            continue
        span = right["time_s"] - left["time_s"]
        frac = 0.0 if span <= 0.0 else (time_s - left["time_s"]) / span
        return left[key] + frac * (right[key] - left[key])
    return None


def _modern_y19_candidate_from_run(
    *,
    ref: ReferenceTrajectoryResponse,
    run: RunResponse,
) -> Dict[str, Any]:
    """Reconstruct the old `y[19]` diagnostic from modern plant history.

    Legacy source: `SUBSYS.CPP` sets `dy[19] = 0` before 1 s, then
    `dy[19] = -magg*cos(tetam)/vm` until 80 s and writes `y[19]*r2d`.
    This is design-time oracle analysis only; it must not become a flight
    navigation measurement (Rule #112).
    """

    history = list(run.history or [])
    if len(history) < 2:
        return {
            "status": "unavailable",
            "reason": "modern run history has fewer than two samples",
        }
    if ref.reference_inputs is None:
        raise ReferenceTrajectoryInvalid(
            "y19 comparison requires explicit reference launch geometry"
        )
    integrated = [
        {
            "time_s": float(row["time_s"]),
            "y19_deg": float(row["state_deg"]),
        }
        for row in _rk4_y19_rows(
            history,
            launch_latitude_deg=float(
                ref.reference_inputs.launch.latitude_deg
            ),
            firing_azimuth_deg=float(
                ref.reference_inputs.engagement.firing_azimuth_deg
            ),
        )
    ]

    if ref.legacy_reference.attitude_schedule:
        legacy_times = [float(v.time_s) for v in ref.legacy_reference.attitude_schedule]
        legacy_y19_deg = [
            float(v.legacy_y19_deg) for v in ref.legacy_reference.attitude_schedule
        ]
    else:
        legacy_times = [float(v) for v in (ref.guidance_params.pitch_program_schedule_s or [])]
        legacy_y19_deg = [
            float(v) - 90.0 for v in (ref.guidance_params.pitch_program_schedule_deg or [])
        ]
    errors: List[float] = []
    compared_samples: List[Dict[str, float]] = []
    for time_s, legacy_deg in zip(legacy_times, legacy_y19_deg):
        modern_deg = _interp_scalar(integrated, time_s, "y19_deg")
        if modern_deg is None:
            continue
        err = modern_deg - legacy_deg
        errors.append(err)
        if len(compared_samples) < 8:
            compared_samples.append(
                {
                    "time_s": time_s,
                    "legacy_y19_deg": legacy_deg,
                    "modern_y19_deg": modern_deg,
                    "error_deg": err,
                }
            )
    return {
        "status": "computed_from_modern_run_history",
        "legacy_source": "SUBSYS.CPP::dy[19] = -magg*cos(tetam)/vm; writer y[19]*r2d",
        "modern_source": (
            "SnapshotOut.quat + SnapshotOut.vel_ned + "
            "SnapshotOut.gravity_ned_m_s2 (active plant truth), integrated "
            "with the system RK4 policy"
        ),
        "rule_112_boundary": "design_time_plant_history_diagnostic_not_flight_measurement",
        "integrated_samples": len(integrated),
        "legacy_samples": len(legacy_y19_deg),
        "compared_samples": len(errors),
        "error_rmse_deg": _rms(errors),
        "error_max_abs_deg": max((abs(v) for v in errors), default=0.0),
        "sample_preview": compared_samples,
    }


def _generate_ascent_attitude_schedule(
    ref: ReferenceTrajectoryResponse,
    *,
    modern_run: Optional[RunResponse] = None,
) -> Dict[str, Any]:
    """Build the modern schedule DTO used by the mission UI.

    This slice deliberately uses the cataloged reference tables as the
    deterministic source.  The legacy equations that originally wrote those
    tables are stateful (`M_teta_command` / `M_psi_command` consume the active
    simulation state), so the DTO is the stable boundary where the deeper
    algorithmic port can replace the source without changing UI/API shape.
    """

    gp = ref.guidance_params
    times = [float(v) for v in (gp.pitch_program_schedule_s or [])]
    pitch_deg = [float(v) for v in (gp.pitch_program_schedule_deg or [])]
    bearing_deg = [float(v) for v in (gp.pitch_program_bearing_schedule_deg or [])]
    zm_samples = [
        {
            "time_s": float(row.time_s),
            "lateral_position_m": float(row.zm_col2),
            "lateral_velocity_m_s": float(row.zm_col3),
        }
        for row in ref.legacy_reference.zm_samples
    ]
    guidance_event = [
        {
            "time_s": float(row.time_s),
            "l_x": float(row.col2),
            "l_y": float(row.col3),
            "l_v": float(row.col4),
            "l_gamma": float(row.col5),
        }
        for row in ref.legacy_reference.guidance_event
    ]
    if len(times) != len(pitch_deg) or len(times) != len(bearing_deg):
        raise ReferenceTrajectoryInvalid(
            "ascent attitude schedule cannot be generated: pitch/bearing table lengths differ"
        )
    if not times:
        raise ReferenceTrajectoryInvalid("ascent attitude schedule cannot be generated: empty table")
    return {
        "status": "generated_from_catalog_reference_tables",
        "source": "catalog_reference_tables",
        "legacy_port_status": "stateful_legacy_equations_not_yet_ported",
        "legacy_pitch_command_port": {
            "entry_point": "GUIDANCE.cpp::M_teta_command",
            "status": "dependency_contract_extracted",
            "modern_port_boundary": "ascent_attitude_schedule.pitch_schedule",
            "important_finding": (
                "M_teta_command does not by itself write tetac.dat. In the "
                "legacy workflow tetac.dat is written by SUBSYS.CPP during "
                "f_flag == 1 from y[19] * r2d. M_teta_command is the later "
                "command replay/evaluation path that consumes t_tet[]/teta_c[] "
                "plus live simulation state."
            ),
            "table_writer": "SUBSYS.CPP::f_flag_1_table_writer",
            "table_writer_expression": "fprintf(m_tet, t, y[19] * r2d)",
            "replay_inputs_from_artifact": [
                "reference_inputs.engagement.teta0_deg",
                "guidance_params.pitch_program_schedule_s",
                "guidance_params.pitch_program_schedule_deg",
                "legacy_reference.burnout",
            ],
            "stateful_legacy_dependencies": [
                "t",
                "t_tet[]",
                "teta_c[]",
                "Teta0",
                "m_flag",
                "s_s",
                "flg_vc",
                "hgv_flg",
                "guid_flg",
                "traject_up",
                "ign2_stg",
                "Vm_t",
                "VburnOut",
                "theta_p",
                "t_vc",
            ],
            "missing_modern_inputs_for_equation_port": [
                "legacy y[19] attitude state at f_flag==1 sample times",
                "legacy stage state s_s with identical event timing",
                "legacy velocity scalar Vm_t at the correction trigger",
                "legacy flg_vc/t_vc/theta_p latch history",
            ],
            "rule_112_boundary": (
                "These are simulator-oracle/state variables. They may be used "
                "inside the design-time reference generator, but must not be "
                "introduced as flight navigation measurements."
            ),
        },
        "legacy_equation_entry_points": [
            "GUIDANCE.cpp::M_teta_command",
            "GUIDANCE.cpp::M_psi_command",
            "SUBSYS.CPP::f_flag_1_table_writer",
        ],
        "coordinate_conventions": {
            "pitch_deg": (
                "modern elevation above horizon; imported as "
                "reference_inputs.engagement.teta0_deg + legacy tetac/y[19]_deg"
            ),
            "bearing_deg": "legacy psic_deg copied as modern bearing schedule",
            "zm": "legacy zm.dat columns renamed to lateral_position_m/lateral_velocity_m_s",
        },
        "pitch_schedule": [
            {
                "time_s": times[i],
                "pitch_deg": pitch_deg[i],
                "bearing_deg": bearing_deg[i],
            }
            for i in range(len(times))
        ],
        "zm_samples": zm_samples,
        "guidance_event": guidance_event,
        "modern_y19_candidate": (
            _modern_y19_candidate_from_run(ref=ref, run=modern_run)
            if modern_run is not None
            else {
                "status": "unavailable",
                "reason": "modern run history was not supplied",
            }
        ),
        "parity": {
            "pitch_knots": len(times),
            "bearing_knots": len(bearing_deg),
            "zm_samples": len(zm_samples),
            "guidance_events": len(guidance_event),
            "pitch_max_abs_error_deg": _max_abs_delta(
                pitch_deg,
                [float(v) for v in (ref.guidance_params.pitch_program_schedule_deg or [])],
            ),
            "bearing_max_abs_error_deg": _max_abs_delta(
                bearing_deg,
                [float(v) for v in (ref.guidance_params.pitch_program_bearing_schedule_deg or [])],
            ),
            "first_time_s": times[0],
            "last_time_s": times[-1],
            "first_pitch_deg": pitch_deg[0],
            "last_pitch_deg": pitch_deg[-1],
        },
    }


def _stationary_target_ned_from_request(
    req: Dict[str, Any],
) -> tuple[List[float], Dict[str, float]]:
    """Resolve Page 2.9 authoring launch/target into launch-frame NED."""

    target = req.get("target")
    launch = req.get("launch_site")
    if not isinstance(target, dict) or target.get("kind") != "stationary":
        raise ReferenceTrajectoryInvalid(
            "reference authoring requires a stationary mission_solve_request.target"
        )
    if not isinstance(launch, dict):
        raise ReferenceTrajectoryInvalid(
            "reference authoring requires mission_solve_request.launch_site"
        )
    try:
        lat_deg = math.degrees(float(target["lat_rad"]))
        lon_deg = math.degrees(float(target["lon_rad"]))
        alt_m = float(target.get("alt_m", 0.0))
        lat0_deg = math.degrees(float(launch["lat_rad"]))
        lon0_deg = math.degrees(float(launch["lon_rad"]))
        alt0_m = float(launch.get("alt_m", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ReferenceTrajectoryInvalid(
            "reference authoring could not parse launch/target geodetic fields"
        ) from exc
    from . import geodesy

    return (
        list(
            geodesy.geodetic_to_ned(
                lat_deg,
                lon_deg,
                alt_m,
                lat0_deg,
                lon0_deg,
                alt0_m,
            )
        ),
        {
            "altitude_m": alt0_m,
            "latitude_deg": lat0_deg,
            "longitude_deg": lon0_deg,
        },
    )


# Raj's old design tool writes these grids from the simulator clock.  They are
# algorithm constants, not imported table values: only the sample times are
# retained; every value is recomputed from the modern plant run.
_ATTITUDE_SAMPLE_FIRST_S = 1.09
_ATTITUDE_SAMPLE_PERIOD_S = 0.60
_ATTITUDE_SAMPLE_COUNT = 132
_POSITION_SAMPLE_FIRST_S = 30.03
_POSITION_SAMPLE_PERIOD_S = 0.08
_POSITION_SAMPLE_COUNT = 438
_PITCH_PROGRAM_END_S = 45.0
# M273N increments p_count at 100 Hz: its table writers use %60 => 0.60 s
# and %8 => 0.08 s.  This is part of the reference-generation numerical
# contract, not a project-wide simulation default.
_DESIGN_RUN_DT_S = DEFAULT_SIM_DT_S
# The two 500 s refinement loops only inspect an interpolated terminal-shell
# crossing and the final 0.08 s position grid.  Retaining every 0.01 s plant
# tick there materialises 50,000 heavyweight snapshots per candidate and can
# exhaust the server before the legacy 100-iteration ceiling.  Keep the plant
# integration at 100 Hz while decimating only the returned history. Candidate
# solves consume the C++-forced full-tick terminal row, so they need only a
# coarse apogee witness. The winning Teta0 candidate is replayed once at the
# 0.08 s position-table cadence before the artifact is written.
_ITERATIVE_HISTORY_MIN_DT_S = 1.0
# The system generation safety horizon is 1000 s so long-loft candidates do
# not end while still above the target shell. The run terminates earlier on its
# physical event; this is a common bound, not a vehicle selector.
_DESIGN_IMPACT_HORIZON_S = 1000.0
# SUBSYS.CPP terminates the v4 authoring run only after t > 100 s, once the
# propagated altitude falls below the target altitude.  Keep this distinct
# from the 1000 s safety horizon and from all miss-distance acceptance gates.
_LEGACY_TARGET_SHELL_MIN_TIME_S = 100.0
_LEGACY_BURNOUT_CONFIRM_SAMPLES = 5


def _angle_error_deg(value_deg: float, reference_deg: float) -> float:
    return ((value_deg - reference_deg + 180.0) % 360.0) - 180.0


def _quat_heading_deg(quat: List[float]) -> float:
    if len(quat) != 4:
        raise ReferenceTrajectoryInvalid("snapshot quaternion must have four components")
    qw, qx, qy, qz = (float(v) for v in quat)
    sin_yaw = 2.0 * (qw * qz + qx * qy)
    cos_yaw = 1.0 - 2.0 * (qy * qy + qz * qz)
    return math.degrees(math.atan2(sin_yaw, cos_yaw)) % 360.0


# Widest horizontal disagreement tolerated between the authoritative NED target
# and the geodetic pair stored beside it. The two sealed artifacts sit at 0.0 m
# and 2.6 mm, so a metre absorbs round-trip and authoring noise while still
# catching a wrong-point substitution by six orders of magnitude.
_REFERENCE_TARGET_GEODETIC_TOLERANCE_M = 1.0


def _assert_reference_target_geodetic_agrees(
    inputs: "ReferenceCaseInputs",
    derived_lat_deg: float,
    derived_lon_deg: float,
) -> None:
    """Fail loud when the stored target geodetic contradicts the NED authority.

    ``engagement.target_position_ned_m`` is the execution authority and
    ``reference_inputs.target`` is the human-readable pair beside it. Only the
    altitude was ever cross-checked, so a stale latitude/longitude could sit in
    a sealed artifact indefinitely -- and one did: the recovered BL5T1 case
    carried the pre-``vreckon`` ``//t4`` literal (22.003601, 40.872898), which
    is 1020 km from the point the legacy program actually aims at. M273N.CPP:411
    reckons the target from range/azimuth and M273N.CPP:486-487 overwrite
    ``Latt``/``Longt`` with that reckoned point, while ``Ht`` keeps the literal
    -- so the altitude stayed honest and nothing complained.

    Latitude/longitude are compared here rather than the full triple because the
    two altitude datums (raw HAE vs EGM96 MSL) are not directly comparable; the
    altitude invariant stays in its own branch at the call site.
    """

    from . import geodesy

    stored_lat_deg = float(inputs.target.latitude_deg)
    stored_lon_deg = float(inputs.target.longitude_deg)
    separation_m, _azimuth_deg = geodesy.inverse_geodesic(
        derived_lat_deg, derived_lon_deg, stored_lat_deg, stored_lon_deg
    )
    if separation_m > _REFERENCE_TARGET_GEODETIC_TOLERANCE_M:
        raise ReferenceTrajectoryInvalid(
            "reference_inputs.target geodetic disagrees with the authoritative "
            "engagement.target_position_ned_m by "
            f"{separation_m:,.1f} m (limit "
            f"{_REFERENCE_TARGET_GEODETIC_TOLERANCE_M:g} m): stored "
            f"({stored_lat_deg:.6f}, {stored_lon_deg:.6f}) vs NED-derived "
            f"({derived_lat_deg:.6f}, {derived_lon_deg:.6f})"
        )


def _catalog_surface_target(
    ref: ReferenceTrajectoryResponse,
) -> Dict[str, Any]:
    """Resolve the catalog-authored launch-frame target.

    The coordinate triple is the execution authority.  For recovered legacy
    cases it is the old ``nav2local`` ECEF chord expressed as conventional
    launch NED, not a flat ``range/azimuth/height`` reconstruction.  The
    geodetic point below is derived only for the ECEF terminal shell/display.
    """

    if ref.reference_inputs is None:
        raise ReferenceTrajectoryInvalid("catalog case has no reference_inputs")
    from . import elevation, geodesy

    inputs = ref.reference_inputs
    launch_lat_deg = float(inputs.launch.latitude_deg)
    launch_lon_deg = float(inputs.launch.longitude_deg)
    launch_msl_m = float(inputs.launch.altitude_m)
    target_msl_m = float(inputs.target.altitude_m)
    target_range_m = float(inputs.engagement.range_m)
    target_azimuth_deg = float(inputs.engagement.firing_azimuth_deg)

    target_ned_m = [
        float(value) for value in inputs.engagement.target_position_ned_m
    ]
    if len(target_ned_m) != 3 or not all(math.isfinite(value) for value in target_ned_m):
        raise ReferenceTrajectoryInvalid(
            "reference_inputs.engagement.target_position_ned_m must contain "
            "three finite legacy firing-frame coordinates"
        )
    if inputs.launch_altitude_datum == "legacy_raw_hae":
        # The recovered program passes Hl/Ht directly to its ellipsoidal ECEF
        # conversion.  Those numbers are therefore raw HAE for parity even
        # though surrounding historical documents sometimes label them MSL.
        launch_hae_m = launch_msl_m
        target_lat_deg, target_lon_deg, target_hae_m = geodesy.ned_to_geodetic(
            tuple(target_ned_m),
            launch_lat_deg,
            launch_lon_deg,
            launch_hae_m,
        )
        if abs(target_hae_m - target_msl_m) > 1.0e-3:
            raise ReferenceTrajectoryInvalid(
                "catalog legacy target NED is inconsistent with its raw "
                "ellipsoidal target altitude"
            )
    else:
        launch_hae_m = elevation.msl_to_hae_m(
            launch_lat_deg, launch_lon_deg, launch_msl_m
        )
        target_lat_deg, target_lon_deg, target_hae_m = geodesy.ned_to_geodetic(
            tuple(target_ned_m),
            launch_lat_deg,
            launch_lon_deg,
            launch_hae_m,
        )
    _assert_reference_target_geodetic_agrees(inputs, target_lat_deg, target_lon_deg)
    return {
        "launch_altitude_datum": (
            inputs.launch_altitude_datum
        ),
        "launch": {
            "latitude_deg": launch_lat_deg,
            "longitude_deg": launch_lon_deg,
            "altitude_m": launch_msl_m,
            "altitude_hae_m": launch_hae_m,
        },
        "target": {
            "latitude_deg": target_lat_deg,
            "longitude_deg": target_lon_deg,
            "altitude_m": target_msl_m,
            "altitude_hae_m": target_hae_m,
            "surface_range_m": target_range_m,
            "azimuth_deg": target_azimuth_deg,
        },
        "target_position_ned_m": target_ned_m,
        "atmosphere_profile_id": inputs.atmosphere_profile_id,
        "provenance": (
            "catalog target_position_ned_m is execution authority; geodetic "
            "target is derived from that full ECEF-chord coordinate without "
            "flat-range reconstruction"
        ),
    }


def load_catalog_reference_run_authority(
    rocket_id: str,
    *,
    atmosphere_profile_id: Optional[str],
    launch_latitude_deg: float,
    launch_longitude_deg: float,
    launch_altitude_m: float,
    target_latitude_deg: float,
    target_longitude_deg: float,
    target_altitude_m: float,
) -> Optional[CatalogReferenceRunAuthority]:
    """Load the unique raw-HAE execution authority for a catalog rocket.

    Ordinary EGM96 catalog cases return ``None`` and continue through the
    public ``RunRequest`` contract.  A recovered raw-HAE case is eligible only
    when its hash validates and its atmosphere identity matches the catalog
    scenario being compiled.  Multiple matches are rejected rather than
    selecting one by directory order.
    """

    root = _catalog_root() / rocket_id / "reference_trajectories"
    if not root.exists():
        return None
    if not root.is_dir():
        raise ReferenceTrajectoryInvalid(
            f"{root}: reference_trajectories is not a directory"
        )

    raw_hae_references: List[ReferenceTrajectoryResponse] = []
    for path in sorted(root.glob("*.json")):
        ref = load_reference_trajectory(rocket_id, path.stem)
        inputs = ref.reference_inputs
        if inputs is None or inputs.launch_altitude_datum != "legacy_raw_hae":
            continue
        raw_hae_references.append(ref)

    if not raw_hae_references:
        return None
    matching: List[Tuple[ReferenceTrajectoryResponse, Dict[str, Any]]] = []
    for ref in raw_hae_references:
        inputs = ref.reference_inputs
        if (
            inputs is None
            or inputs.atmosphere_profile_id != atmosphere_profile_id
        ):
            continue
        context = _catalog_surface_target(ref)
        launch = context["launch"]
        target = context["target"]
        pairs = (
            (launch["latitude_deg"], launch_latitude_deg),
            (launch["longitude_deg"], launch_longitude_deg),
            (launch["altitude_m"], launch_altitude_m),
            (target["latitude_deg"], target_latitude_deg),
            (target["longitude_deg"], target_longitude_deg),
            (target["altitude_m"], target_altitude_m),
        )
        if all(abs(float(actual) - float(expected)) <= 1.0e-9 for actual, expected in pairs):
            matching.append((ref, context))

    if not matching:
        # A reference artifact is a citation, not an identity.  A catalog
        # mission that merely shares its atmosphere profile (Raj currently
        # does) must remain an ordinary MSL run unless every launch/target
        # anchor identifies the same recovered case.
        return None
    if len(matching) != 1:
        cases = ", ".join(sorted(ref.case_id for ref, _context in matching))
        raise ReferenceTrajectoryInvalid(
            "catalog raw-HAE reference selection is not unique for "
            f"rocket={rocket_id!r}, atmosphere_profile_id="
            f"{atmosphere_profile_id!r}; candidates: {cases}"
        )

    ref, context = matching[0]
    launch = context["launch"]
    target = context["target"]
    target_ned = context["target_position_ned_m"]
    return CatalogReferenceRunAuthority(
        rocket_id=ref.rocket_id,
        case_id=ref.case_id,
        artifact_sha256=ref.artifact_sha256,
        launch_altitude_datum=context["launch_altitude_datum"],
        launch_latitude_deg=launch["latitude_deg"],
        launch_longitude_deg=launch["longitude_deg"],
        launch_altitude_m=launch["altitude_m"],
        launch_altitude_hae_m=launch["altitude_hae_m"],
        target_latitude_deg=target["latitude_deg"],
        target_longitude_deg=target["longitude_deg"],
        target_altitude_m=target["altitude_m"],
        target_position_ned_m=tuple(target_ned),
        atmosphere_profile_id=context["atmosphere_profile_id"],
    )


def _mission_surface_target(req: ReferenceTrajectoryGenerateRequest) -> Dict[str, Any]:
    from . import elevation, geodesy

    target = req.mission_solve_request.get("target")
    launch = req.mission_solve_request.get("launch_site")
    if not isinstance(target, dict) or target.get("kind") != "stationary":
        raise ReferenceTrajectoryInvalid("reference generation requires a stationary target")
    if not isinstance(launch, dict):
        raise ReferenceTrajectoryInvalid("reference generation requires launch_site")
    try:
        launch_lat_deg = math.degrees(float(launch["lat_rad"]))
        launch_lon_deg = math.degrees(float(launch["lon_rad"]))
        launch_msl_m = float(launch.get("alt_m", 0.0))
        target_lat_deg = math.degrees(float(target["lat_rad"]))
        target_lon_deg = math.degrees(float(target["lon_rad"]))
        target_msl_m = float(target.get("alt_m", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ReferenceTrajectoryInvalid("mission launch/target geodetic fields are invalid") from exc
    launch_hae_m = elevation.msl_to_hae_m(
        launch_lat_deg, launch_lon_deg, launch_msl_m
    )
    target_pose = req.mission_solve_request.get("target_pose")
    target_ned: Any = None
    if isinstance(target_pose, dict):
        target_ned = target_pose.get("position_ned")
        if target_ned is None:
            target_ned = target_pose.get("position_ned_m")
    if target_ned is not None:
        if (
            not isinstance(target_ned, (list, tuple))
            or len(target_ned) != 3
            or not all(
                isinstance(value, (int, float)) and math.isfinite(float(value))
                for value in target_ned
            )
        ):
            raise ReferenceTrajectoryInvalid(
                "mission target_pose.position_ned must contain three finite values"
            )
        # Rule #117: an explicit launch-frame coordinate is the physical
        # authority. The coexisting geographic target is only a display seed.
        target_ned_m = [float(value) for value in target_ned]
        target_lat_deg, target_lon_deg, target_hae_m = geodesy.ned_to_geodetic(
            tuple(target_ned_m),
            launch_lat_deg,
            launch_lon_deg,
            launch_hae_m,
        )
        target_msl_m = elevation.hae_to_msl_m(
            target_lat_deg,
            target_lon_deg,
            target_hae_m,
        )
        target_provenance = (
            "mission target_pose.position_ned is execution authority; "
            "geodetic target is derived for the terminal shell/display"
        )
    else:
        target_hae_m = elevation.msl_to_hae_m(
            target_lat_deg, target_lon_deg, target_msl_m
        )
        target_ned_m = list(
            geodesy.geodetic_to_ned(
                target_lat_deg,
                target_lon_deg,
                target_hae_m,
                launch_lat_deg,
                launch_lon_deg,
                launch_hae_m,
            )
        )
        target_provenance = (
            "mission geodetic launch/target resolved through WGS84 SSOT"
        )
    surface_range_m, azimuth_deg = geodesy.inverse_geodesic(
        launch_lat_deg, launch_lon_deg, target_lat_deg, target_lon_deg
    )
    environment = req.mission_solve_request.get("environment")
    if not isinstance(environment, dict):
        environment = req.mission_solve_request.get("env")
    profile_id = req.mission_solve_request.get("atmosphere_profile_id")
    if profile_id is None and isinstance(environment, dict):
        profile_id = environment.get("atmosphere_profile_id")
    return {
        "launch_altitude_datum": "egm96_msl",
        "launch": {
            "latitude_deg": launch_lat_deg,
            "longitude_deg": launch_lon_deg,
            "altitude_m": launch_msl_m,
            "altitude_hae_m": launch_hae_m,
        },
        "target": {
            "latitude_deg": target_lat_deg,
            "longitude_deg": target_lon_deg,
            "altitude_m": target_msl_m,
            "altitude_hae_m": target_hae_m,
            "surface_range_m": surface_range_m,
            "azimuth_deg": azimuth_deg,
        },
        "target_position_ned_m": target_ned_m,
        "atmosphere_profile_id": str(profile_id) if profile_id else None,
        "provenance": target_provenance,
    }


def _reference_authoring_cp_shift_m(
    req: ReferenceTrajectoryGenerateRequest,
) -> float:
    """Resolve the typed open-plant authoring CP shift.

    A mission may explicitly override the catalog seed through
    ``mission_solve_request.reference_authoring.cp_shift_m``. Missing input
    resolves to the selected rocket's catalog value (zero for catalogs that do
    not declare one). This is never inferred from a rocket name.
    """

    authoring = req.mission_solve_request.get("reference_authoring")
    if authoring is not None:
        if not isinstance(authoring, dict):
            raise ReferenceTrajectoryInvalid(
                "mission_solve_request.reference_authoring must be an object"
            )
        unknown = sorted(set(authoring) - {"cp_shift_m"})
        if unknown:
            raise ReferenceTrajectoryInvalid(
                "mission_solve_request.reference_authoring contains "
                f"unsupported fields: {', '.join(unknown)}"
            )
        if "cp_shift_m" not in authoring:
            raise ReferenceTrajectoryInvalid(
                "mission_solve_request.reference_authoring.cp_shift_m is required"
            )
        value = authoring["cp_shift_m"]
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or float(value) < -0.5
            or float(value) > 0.5
        ):
            raise ReferenceTrajectoryInvalid(
                "mission_solve_request.reference_authoring.cp_shift_m must be "
                "finite and within [-0.5, 0.5]"
            )
        return float(value)

    return float(
        rockets.get_properties(req.rocket_id).reference_authoring_cp_shift_m
    )


def _design_target_context(
    req: ReferenceTrajectoryGenerateRequest
    | ExternalReferenceTrajectoryComparisonRequest,
    ref: ReferenceTrajectoryResponse,
) -> Dict[str, Any]:
    if isinstance(req, ExternalReferenceTrajectoryComparisonRequest):
        context = _catalog_surface_target(ref)
        if ref.reference_inputs is None:
            raise ReferenceTrajectoryInvalid("catalog case has no reference_inputs")
        context["round_earth_gravity_model"] = (
            ref.reference_inputs.round_earth_gravity_model
        )
        context["enable_high_mach_corrections"] = (
            ref.reference_inputs.enable_high_mach_corrections
        )
        context["reference_stage_separation_compatibility"] = (
            ref.reference_inputs.reference_stage_separation_compatibility
        )
        context["reference_authoring_cp_shift_m"] = (
            _reference_authoring_cp_shift_m(req)
        )
        context["terminal_full_tick_semantics"] = True
        return context
    context = _mission_surface_target(req)
    context["round_earth_gravity_model"] = DEFAULT_ROUND_EARTH_GRAVITY_MODEL
    context["enable_high_mach_corrections"] = (
        DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
        if req.enable_high_mach_corrections is None
        else bool(req.enable_high_mach_corrections)
    )
    context["reference_stage_separation_compatibility"] = None
    context["reference_authoring_cp_shift_m"] = (
        _reference_authoring_cp_shift_m(req)
    )
    return context


# Vehicle-independent numerical seeds.  They only initialize the adaptive
# search; every subsequent update is measured from the selected vehicle's
# physical candidate runs.
_SYSTEM_LAUNCHER_ELEVATION_SEED_DEG = 65.0
_SYSTEM_LAUNCHER_AIMING_SEED_DEG = 0.0
_SYSTEM_TABLE_AUTHORING_TETA0_SEED_DEG = 65.225262


def _operational_generation_inputs(
    req: ReferenceTrajectoryGenerateRequest,
    context: Dict[str, Any],
) -> ReferenceCaseInputs:
    """Build mission-owned authoring inputs without loading a legacy case.

    The launch and target geometry, environment, vehicle overrides, and
    launcher selection all come from the live Mission/Vehicle payload. An
    absent ``generator_settings`` selects the system-wide adaptive solver.
    Fixed Choice-3 constants are consumed only when explicitly submitted; no
    vehicle/reference catalog supplies or overrides them.
    """

    launch = context["launch"]
    target = context["target"]
    raw_launch_mode = req.mission_solve_request.get("launch_mode")
    if not isinstance(raw_launch_mode, dict):
        raise ReferenceTrajectoryInvalid(
            "operational trajectory generation requires the mission-owned "
            "launch_mode authored on Mission Page 2.3"
        )
    launch_mode_data = dict(raw_launch_mode)
    launcher_type = launch_mode_data.get("launcher_type")
    if not isinstance(launcher_type, str) or not launcher_type:
        raise ReferenceTrajectoryInvalid(
            "operational trajectory generation requires "
            "mission_solve_request.launch_mode.launcher_type"
        )
    launcher_config = launch_mode_data.get("launcher_config")
    launcher_config_error = mission_owned_launcher_config_error(
        launcher_type,
        launcher_config,
    )
    if launcher_config_error is not None:
        raise ReferenceTrajectoryInvalid(launcher_config_error)
    if isinstance(launcher_config, dict):
        obsolete_aero_keys = sorted(
            _OBSOLETE_EMBEDDED_RAIL_AERO_KEYS.intersection(launcher_config)
        )
        if obsolete_aero_keys:
            raise ReferenceTrajectoryInvalid(
                "operational trajectory generation rejects obsolete embedded "
                "launcher-support aero grids; use the vehicle catalog "
                "aero.launcher_support_caa_csv table: "
                + ", ".join(obsolete_aero_keys)
            )
    launch_mode = LaunchModeSpec.model_validate(launch_mode_data)
    settings = req.generator_settings
    generation_policy = (
        None
        if settings is None
        else settings.as_generation_policy(
            acceptance_radius_m=float(req.refinement_tolerance_m),
            max_iterations=int(req.refinement_max_iterations),
        )
    )
    launcher_elevation_deg = (
        _SYSTEM_LAUNCHER_ELEVATION_SEED_DEG
        if settings is None
        else float(settings.launcher_initial_elevation_deg)
    )
    aiming_azimuth_deg = (
        _SYSTEM_LAUNCHER_AIMING_SEED_DEG
        if settings is None
        else float(settings.launcher_initial_aiming_deg)
    )
    table_authoring_teta0_deg = (
        _SYSTEM_TABLE_AUTHORING_TETA0_SEED_DEG
        if settings is None
        else float(settings.table_authoring_teta0_deg)
    )
    return ReferenceCaseInputs(
        source_file="live_mission_and_vehicle_inputs",
        note=(
            "Operational mission generation input. No legacy trajectory, "
            "saved launcher solution, catalog generator policy, or catalog "
            "guidance table is consumed. The system adaptive solver is used "
            "unless a fixed Choice-3 override is explicitly submitted."
        ),
        integrator=DEFAULT_SIM_INTEGRATOR,
        round_earth_gravity_model=context["round_earth_gravity_model"],
        enable_high_mach_corrections=bool(
            context["enable_high_mach_corrections"]
        ),
        authoring_cp_shift_m=float(
            context["reference_authoring_cp_shift_m"]
        ),
        atmosphere_profile_id=context.get("atmosphere_profile_id"),
        launch=ReferenceLocation(
            altitude_m=float(launch["altitude_m"]),
            latitude_deg=float(launch["latitude_deg"]),
            longitude_deg=float(launch["longitude_deg"]),
            source="live mission launch site",
        ),
        target=ReferenceLocation(
            altitude_m=float(target["altitude_m"]),
            latitude_deg=float(target["latitude_deg"]),
            longitude_deg=float(target["longitude_deg"]),
            source="live mission target",
        ),
        engagement=ReferenceEngagementInputs(
            range_m=float(target["surface_range_m"]),
            firing_azimuth_deg=float(target["azimuth_deg"]),
            aiming_azimuth_deg=aiming_azimuth_deg,
            launcher_elevation_deg=launcher_elevation_deg,
            teta0_deg=table_authoring_teta0_deg,
            target_position_ned_m=[
                float(value) for value in context["target_position_ned_m"]
            ],
        ),
        generation_policy=generation_policy,
        launch_mode=launch_mode,
    )


# ── Adaptive (per-vehicle-free) launch-angle solver ────────────────────────
# An absent fixed-settings object selects a coupled numerical root finder
# measured from the physical candidates. This is the operational system default
# as well as the external comparison helper default.
#
# The values below are GENERIC numerical hyperparameters — identical for every
# vehicle: a finite-difference bootstrap probe, a per-step divergence clamp, and
# physical angle bounds. They are not tuned per-vehicle gains.
_ADAPTIVE_PROBE_DEG = 1.0
_ADAPTIVE_MAX_STEP_DEG = 12.0
_ADAPTIVE_SLOPE_EPS_M = 1.0e-6
_ADAPTIVE_ANGLE_EPS_DEG = 1.0e-9
_ADAPTIVE_ELEVATION_MIN_DEG = 5.0
_ADAPTIVE_ELEVATION_MAX_DEG = 89.0
_ADAPTIVE_BASE_PITCH_MIN_DEG = 5.0
_ADAPTIVE_BASE_PITCH_MAX_DEG = 89.0
_ADAPTIVE_AIMING_MIN_DEG = -45.0
_ADAPTIVE_AIMING_MAX_DEG = 45.0
_LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG = 2.0
_LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG = 0.5
_LAUNCH_SEARCH_MIN_ELEVATION_STEP_DEG = 1.0e-4
_LAUNCH_SEARCH_MIN_AIMING_STEP_DEG = 1.0e-5
_LAUNCH_SEARCH_IMPROVEMENT_EPS_M = 1.0e-9


def _independent_generation_inputs(
    source_inputs: ReferenceCaseInputs,
    context: Dict[str, Any],
    *,
    generator_settings: Optional[FixedChoice3GeneratorSettings] = None,
    refinement_tolerance_m: float = 100.0,
    refinement_max_iterations: int = 100,
) -> ReferenceCaseInputs:
    """Build candidate inputs without feeding the saved launch solution back.

    ``ReferenceCaseInputs`` contains two fundamentally different classes of
    data because historical artifacts predate the target-to-launch authoring
    endpoint:

    * physical constraints: integrator, gravity/atmosphere policy, launch mode,
      launch site, target site and target NED position;
    * outputs/settings embedded by old artifacts for historical inspection.

    The first class is a legitimate input to an independent comparison.  The
    second class is the oracle being compared and must never seed the modern
    candidate. Fixed Choice-3 seeds/gains come only from an explicit comparison
    request; otherwise the system numerical seeds initialize the adaptive solve.
    """

    launch = context["launch"]
    target = context["target"]
    settings = generator_settings
    # An explicit settings object commands fixed Choice 3. ``None`` selects
    # the same vehicle-independent numerical solver used by operational
    # generation.
    policy = (
        settings.as_generation_policy(
            acceptance_radius_m=float(refinement_tolerance_m),
            max_iterations=int(refinement_max_iterations),
        )
        if generator_settings is not None
        else None
    )
    engagement = ReferenceEngagementInputs(
        range_m=float(target["surface_range_m"]),
        firing_azimuth_deg=float(target["azimuth_deg"]),
        aiming_azimuth_deg=(
            _SYSTEM_LAUNCHER_AIMING_SEED_DEG
            if settings is None
            else float(settings.launcher_initial_aiming_deg)
        ),
        launcher_elevation_deg=(
            _SYSTEM_LAUNCHER_ELEVATION_SEED_DEG
            if settings is None
            else float(settings.launcher_initial_elevation_deg)
        ),
        teta0_deg=(
            _SYSTEM_TABLE_AUTHORING_TETA0_SEED_DEG
            if settings is None
            else float(settings.table_authoring_teta0_deg)
        ),
        target_position_ned_m=[
            float(value) for value in context["target_position_ned_m"]
        ],
    )
    return source_inputs.model_copy(
        update={
            "source_file": "independent_target_to_launch_generation",
            "note": (
                "Physical case constraints retained; saved launcher elevation, "
                "aiming, Teta0, and catalog generation policy excluded. The "
                "external comparison request owns any explicitly commanded "
                "fixed Choice-3 settings; otherwise the system uses its "
                "vehicle-independent numerical solver."
            ),
            "launch": ReferenceLocation(
                altitude_m=float(launch["altitude_m"]),
                latitude_deg=float(launch["latitude_deg"]),
                longitude_deg=float(launch["longitude_deg"]),
                source="active generation target context",
            ),
            "target": ReferenceLocation(
                altitude_m=float(target["altitude_m"]),
                latitude_deg=float(target["latitude_deg"]),
                longitude_deg=float(target["longitude_deg"]),
                source="active generation target context",
            ),
            "engagement": engagement,
            "generation_policy": policy,
            "authoring_cp_shift_m": float(
                context["reference_authoring_cp_shift_m"]
            ),
        }
    )


def _adaptive_secant_next_deg(
    history: List[Tuple[float, float]],
    *,
    floor_deg: float,
    ceiling_deg: float,
) -> float:
    """Next angle (deg) from a secant root-find on angle → signed error.

    ``history`` is the list of ``(angle_deg, signed_error_m)`` evaluated so far,
    most recent last. The local sensitivity ``d(error)/d(angle)`` is MEASURED
    from the two most recent points (the vehicle's own design runs) — no tuned
    gain, so it adapts to any vehicle automatically. Until two usable points
    exist, or when the measured slope is numerically degenerate, a small
    finite-difference probe is taken to build the secant. The step is clamped
    (divergence guard) and the result bounded to ``[floor_deg, ceiling_deg]``.
    Every constant here is vehicle-independent.
    """
    angle_deg, error_m = history[-1]
    if len(history) >= 2:
        prev_angle_deg, prev_error_m = history[-2]
        d_angle = angle_deg - prev_angle_deg
        d_error = error_m - prev_error_m
        if (
            abs(d_angle) > _ADAPTIVE_ANGLE_EPS_DEG
            and abs(d_error) > _ADAPTIVE_SLOPE_EPS_M
        ):
            slope = d_error / d_angle  # measured sensitivity of THIS vehicle
            step_deg = -error_m / slope  # Newton/secant step toward error = 0
        else:
            step_deg = math.copysign(_ADAPTIVE_PROBE_DEG, -error_m)
    else:
        # Bootstrap: one finite-difference probe to establish the first slope.
        step_deg = (
            math.copysign(_ADAPTIVE_PROBE_DEG, -error_m)
            if error_m != 0.0
            else _ADAPTIVE_PROBE_DEG
        )
    step_deg = max(-_ADAPTIVE_MAX_STEP_DEG, min(_ADAPTIVE_MAX_STEP_DEG, step_deg))
    return max(floor_deg, min(ceiling_deg, angle_deg + step_deg))


def _design_run_request(
    *,
    req: ReferenceTrajectoryGenerateRequest,
    context: Dict[str, Any],
    guidance_params: GuidanceParams,
    launch_pitch_deg: float,
    launch_heading_deg: float,
    duration_s: float,
    reference_design_phase: ReferenceDesignPhase,
    history_min_dt_s: float = _DESIGN_RUN_DT_S,
    control_backend: Optional[str] = "sliding-mode-control",
    allocation_backend: Optional[str] = "fins",
    direct_open_physics: bool = False,
    launch_mode: Optional[LaunchModeSpec] = None,
    integrator: ReferenceIntegrator = DEFAULT_SIM_INTEGRATOR,
    reference_rk4_continuous_substeps: int = 1,
) -> RunRequest:
    if reference_design_phase not in {
        "choice3_open_plant_authoring",
        "generated_table_replay",
    }:
        raise ReferenceTrajectoryInvalid(
            f"unsupported reference design phase: {reference_design_phase}"
        )
    launch = context["launch"]
    guidance_program = (
        None
        if direct_open_physics
        else [
            {
                "law_id": "pitch-program",
                "guard": "time_since_ignition",
                "guard_value": _PITCH_PROGRAM_END_S,
            },
            {
                "law_id": "ballistic",
                "guard": "manual",
                "force_phase_override": True,
            },
        ]
    )
    effective_navigation_backend = None if direct_open_physics else "truth"
    effective_control_backend = (
        None if direct_open_physics else control_backend
    )
    effective_allocation_backend = (
        None if direct_open_physics else allocation_backend
    )
    return ReferenceDesignRunRequest(
        preset=req.rocket_id,
        # Vehicle read from the UI (signed-vehicle draft), never catalog-only.
        # None ⇒ catalog preset (parity/tests unchanged).
        stages_override=req.stages_override,
        gnc_discrete_commands=req.gnc_discrete_commands,
        stage_mass_semantics=req.stage_mass_semantics,
        geometry_override=req.geometry_override,
        mass_override=req.mass_override,
        wing_override=req.wing_override,
        duration=duration_s,
        dt=_DESIGN_RUN_DT_S,
        integrator=integrator,
        reference_rk4_continuous_substeps=reference_rk4_continuous_substeps,
        history_min_dt=history_min_dt_s,
        stop_on_ground_impact=False,
        launch_pitch_deg=launch_pitch_deg,
        launch_heading_deg=launch_heading_deg,
        launch_altitude_m=float(launch["altitude_m"]),
        launch_latitude_deg=float(launch["latitude_deg"]),
        launch_longitude_deg=float(launch["longitude_deg"]),
        launch_mode=launch_mode,
        integration_frame="ecef",
        reference_gravity_model=context["round_earth_gravity_model"],
        enable_high_mach_corrections=bool(
            context["enable_high_mach_corrections"]
        ),
        # The recovered Choice-3 source applies xbc_er only while m_flag < 2.
        # Teta0 refinement and the final table replay are m_flag=2 semantics
        # and must therefore force the ordinary zero CP shift.
        cp_shift_m=(
            float(context["reference_authoring_cp_shift_m"])
            if reference_design_phase
            == "choice3_open_plant_authoring"
            else 0.0
        ),
        reference_stage_separation_compatibility=(
            context["reference_stage_separation_compatibility"]
        ),
        reference_firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
        reference_launch_altitude_hae_m=(
            float(launch["altitude_hae_m"])
            if context.get("launch_altitude_datum") == "legacy_raw_hae"
            else None
        ),
        atmosphere_profile_id=context.get("atmosphere_profile_id"),
        run_purpose="gnc_design",
        design_case={
            "case_id": f"reference:{req.case_id}",
            "label": "Reference trajectory physical generation",
            "launch_pitch_deg": launch_pitch_deg,
                "launch_heading_deg": launch_heading_deg,
                "launch_altitude_m": float(launch["altitude_m"]),
                "target_position_ned": list(context["target_position_ned_m"]),
                **(
                {
                    "terminal_altitude_shell_hae_m": float(
                        context["target"]["altitude_hae_m"]
                    ),
                    "terminal_altitude_shell_min_time_s": (
                        _LEGACY_TARGET_SHELL_MIN_TIME_S
                    ),
                }
                if duration_s > _LEGACY_TARGET_SHELL_MIN_TIME_S
                else {}
            ),
        },
        navigation_backend=effective_navigation_backend,
        guidance_program=guidance_program,
        guidance_params=guidance_params,
        control_backend=effective_control_backend,
        allocation_backend=effective_allocation_backend,
        target_pose={
            "position_ned": list(context["target_position_ned_m"]),
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    )


def _integrated_pitch_state(
    run: RunResponse,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> List[Dict[str, float]]:
    """Integrate the authored dy[19] state using RK4."""

    history = list(run.history or [])
    return _rk4_y19_rows(
        history,
        launch_latitude_deg=launch_latitude_deg,
        firing_azimuth_deg=firing_azimuth_deg,
    )


def _sample_scalar_rows(
    rows: List[Dict[str, float]], time_s: float, key: str
) -> float:
    value = _interp_scalar(rows, time_s, key)
    if value is None:
        raise ReferenceTrajectoryInvalid(
            f"design history does not cover required sample time {time_s:.3f}s"
        )
    return float(value)


def _command_correction_state(
    *,
    mode_flag: int,
    stage_state: int,
    current_speed_m_s: float,
    burnout_speed_m_s: float,
    base_pitch_deg: float,
    current_lateral_speed_m_s: float,
    reference_lateral_speed_m_s: float,
) -> Dict[str, Any]:
    """Port the active state/latch branch of M_teta/M_psi_command.

    The table-authoring passes use ``mode_flag < 2`` and therefore force both
    corrections to zero after updating the same dependencies.  Replay/control
    tuning can call this pure helper with ``mode_flag >= 2``; keeping the branch
    executable prevents the old correction law from being reduced to prose.
    """

    pitch_raw_deg = 0.0
    lateral_raw_deg = 0.0
    velocity_latch = stage_state == 2 and current_speed_m_s > 0.0
    if velocity_latch:
        bias_m_s = 35.0 if base_pitch_deg > 60.0 else (10.0 if base_pitch_deg > 57.0 else 0.0)
        delta_speed_m_s = current_speed_m_s - burnout_speed_m_s + bias_m_s
        pitch_raw_deg = math.degrees(
            -(delta_speed_m_s / current_speed_m_s) * 0.7
        )
        pitch_raw_deg = max(-15.0, min(10.0, pitch_raw_deg))
    if stage_state == 2 and abs(current_lateral_speed_m_s) > 1.0e-12:
        relative_error = (
            current_lateral_speed_m_s - reference_lateral_speed_m_s
        ) / current_lateral_speed_m_s
        if abs(relative_error) < 0.002:
            relative_error = 0.0
        lateral_raw_deg = max(-15.0, min(15.0, -10.0 * relative_error))
    authoring_mode = mode_flag < 2
    return {
        "mode_flag": mode_flag,
        "stage_state": stage_state,
        "velocity_correction_latched": velocity_latch,
        "pitch_correction_raw_deg": pitch_raw_deg,
        "lateral_correction_raw_deg": lateral_raw_deg,
        "pitch_correction_applied_deg": 0.0 if authoring_mode else pitch_raw_deg,
        "lateral_correction_applied_deg": 0.0 if authoring_mode else lateral_raw_deg,
        "authoring_zero_rule_applied": authoring_mode,
        "legacy_state_mapping": {
            "mode_flag": "m_flag",
            "stage_state": "s_s",
            "velocity_correction_latched": "flg_vc",
            "current_speed_m_s": "Vm_t",
            "pitch_correction": "theta_p",
            "lateral_correction": "psi_p",
            "latch_time": "t_vc",
        },
    }


def _sample_snapshot_component(
    run: RunResponse,
    time_s: float,
    field_name: str,
    component: Optional[int] = None,
) -> float:
    history = list(run.history or [])
    if not history:
        raise ReferenceTrajectoryInvalid(
            f"run history is empty; cannot sample required time {time_s:.12f}s"
        )
    first_time_s = float(history[0].t)
    last_time_s = float(history[-1].t)
    time_tolerance_s = 1.0e-9
    if (
        time_s < first_time_s - time_tolerance_s
        or time_s > last_time_s + time_tolerance_s
    ):
        raise ReferenceTrajectoryInvalid(
            f"run history does not cover required time {time_s:.3f}s"
        )
    # Event interpolation and repeated dt addition can describe the same final
    # tick with a sub-nanosecond representation difference. Clamp only inside
    # that numerical tolerance; a genuinely uncovered request still fails.
    time_s = max(first_time_s, min(last_time_s, time_s))
    for left, right in zip(history, history[1:]):
        if time_s > float(right.t):
            continue
        span_s = float(right.t) - float(left.t)
        fraction = 0.0 if span_s <= 0.0 else (time_s - float(left.t)) / span_s
        left_value = getattr(left, field_name)
        right_value = getattr(right, field_name)
        if component is not None:
            left_value = left_value[component]
            right_value = right_value[component]
        if left_value is None or right_value is None:
            raise ReferenceTrajectoryInvalid(
                f"snapshot field {field_name} is unavailable at {time_s:.3f}s"
            )
        return float(left_value) + fraction * (float(right_value) - float(left_value))
    raise ReferenceTrajectoryInvalid(f"could not interpolate run at {time_s:.3f}s")


def _burnout_sample(run: RunResponse) -> Dict[str, float]:
    history = list(run.history or [])
    for previous, current in zip(history, history[1:]):
        if bool(previous.motor_on) and not bool(current.motor_on):
            # The legacy writer records the transition to stage state s_s=2,
            # after five consecutive low-acceleration samples.  The first
            # motor-off sample is confirmation sample 1, so the record is
            # 0.04 s later at 100 Hz (23.56 -> 23.60 for BL5T1).
            #
            # Iterative design runs retain history at 0.08 s while the plant
            # still integrates at 0.01 s.  Counting *history rows* therefore
            # stretched the confirmation from 0.04 s to 0.32 s and produced a
            # deterministic +0.33 s burnout error.  Resolve by physical time:
            # a coarse row that already spans the whole confirmation window is
            # the closest observable confirmed state; full-rate history adds
            # the exact four-tick delay.
            history_step_s = float(current.t) - float(previous.t)
            confirmation_delay_s = (
                _LEGACY_BURNOUT_CONFIRM_SAMPLES - 1
            ) * _DESIGN_RUN_DT_S
            time_s = (
                float(current.t)
                if history_step_s >= confirmation_delay_s
                else float(current.t) + confirmation_delay_s
            )
            if not history or time_s > float(history[-1].t):
                raise ReferenceTrajectoryInvalid(
                    "run ended before the burnout confirmation window completed"
                )
            vn_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 0)
            ve_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 1)
            vd_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 2)
            quat = [
                _sample_snapshot_component(run, time_s, "quat", component)
                for component in range(4)
            ]
            quat_norm = math.sqrt(sum(component * component for component in quat))
            if quat_norm <= 1.0e-12:
                raise ReferenceTrajectoryInvalid(
                    "run history contains a zero-norm burnout quaternion"
                )
            quat = [component / quat_norm for component in quat]
            return {
                "time_s": time_s,
                "speed_m_s": math.sqrt(
                    vn_m_s * vn_m_s + ve_m_s * ve_m_s + vd_m_s * vd_m_s
                ),
                "body_pitch_rad": _quat_pitch_rad(quat),
                "propulsion_burn_end_time_s": float(previous.t),
                "motor_off_time_s": float(current.t),
                "confirmation_samples": _LEGACY_BURNOUT_CONFIRM_SAMPLES,
                "confirmation_delay_s": confirmation_delay_s,
                "history_step_s": history_step_s,
            }
    raise ReferenceTrajectoryInvalid("run never produced a motor-on to motor-off transition")


def _attitude_table_parity(
    ref: ReferenceTrajectoryResponse,
    schedule: List[Dict[str, float]],
    lateral: List[Dict[str, float]],
) -> Dict[str, Any]:
    legacy_schedule = ref.legacy_reference.attitude_schedule
    pitch_errors = [
        row["pitch_command_deg"] - legacy.modern_pitch_command_deg
        for row, legacy in zip(schedule, legacy_schedule)
    ]
    bearing_errors = [
        _angle_error_deg(row["bearing_command_deg"], legacy.bearing_deg)
        for row, legacy in zip(schedule, legacy_schedule)
    ]
    lateral_position_errors = [
        row["lateral_position_m"] - legacy.zm_col2
        for row, legacy in zip(lateral, ref.legacy_reference.zm_samples)
    ]
    lateral_velocity_errors = [
        row["lateral_velocity_m_s"] - legacy.zm_col3
        for row, legacy in zip(lateral, ref.legacy_reference.zm_samples)
    ]
    return {
        "compared_samples": min(len(schedule), len(legacy_schedule)),
        "pitch_rmse_deg": _rms(pitch_errors),
        "pitch_max_abs_deg": max((abs(v) for v in pitch_errors), default=0.0),
        "bearing_rmse_deg": _rms(bearing_errors),
        "bearing_max_abs_deg": max((abs(v) for v in bearing_errors), default=0.0),
        "lateral_position_rmse_m": _rms(lateral_position_errors),
        "lateral_velocity_rmse_m_s": _rms(lateral_velocity_errors),
    }


def _final_replay_schedule(
    *,
    authored_schedule: List[Dict[str, float]],
    final_guidance: GuidanceParams,
) -> List[Dict[str, float]]:
    """Bind parity/display rows to the exact table consumed by final replay."""

    times = list(final_guidance.pitch_program_schedule_s or [])
    pitches = list(final_guidance.pitch_program_schedule_deg or [])
    bearings = list(final_guidance.pitch_program_bearing_schedule_deg or [])
    if not (
        len(authored_schedule) == len(times) == len(pitches) == len(bearings)
    ):
        raise ReferenceTrajectoryInvalid(
            "final replay schedule lengths differ from the authored attitude table"
        )
    rows: List[Dict[str, float]] = []
    for index, authored in enumerate(authored_schedule):
        row = dict(authored)
        row["time_s"] = float(times[index])
        row["pitch_command_deg"] = float(pitches[index])
        row["bearing_command_deg"] = float(bearings[index])
        rows.append(row)
    return rows


def _build_guidance_tables(
    final_schedule: List[Dict[str, float]],
    lateral_reference: List[Dict[str, float]],
) -> Dict[str, Any]:
    """Consolidate the kinematic guidance-command tables (legacy tetac/psic/zm)
    into the single reference the operator tunes their controller/gains against.

    These tables are authored by the legacy Aim=2 pass (``m_flag == 0``).
    Legacy ``Guidance→PilotGain→AutoPilot`` routines still execute and retain
    non-controller event/phase side effects, but ``PILOT.CPP::Outputs`` forces
    every fin command to zero, so they have no actuator authority over the
    plant. The pitch offset ``tetac`` is the gravity-turn integral
    ``dy19/dt = -g*cos(pitch)/V`` (``SUBSYS.CPP:347-348``, written under
    ``f_flag == 1``); the full pitch command is ``teta0_base + tetac``.
    ``psic`` is the bearing command; ``zm`` the cross-range position/velocity.

    The operator's flight controller is tuned to TRACK these commands; it is a
    separate, later concern (this artifact carries no flight-controller gains).
    """
    n = min(len(final_schedule), len(lateral_reference))
    return {
        "provenance": (
            "kinematic free-body authoring (legacy Aim=2, m_flag=0, surfaces "
            "zeroed) — controller routines execute but actuator authority is "
            "forced zero; tetac = integral of the gravity-turn rate "
            "-g*cos(pitch)/V; pitch_command = teta0_base + tetac"
        ),
        "sample_count": n,
        "time_s": [float(final_schedule[i]["time_s"]) for i in range(n)],
        # tetac — the gravity-turn pitch OFFSET (relative to teta0_base).
        "pitch_offset_deg": [
            float(final_schedule[i].get("legacy_pitch_state_deg", 0.0))
            for i in range(n)
        ],
        # teta0_base + tetac — the FULL commanded pitch the controller tracks.
        "pitch_command_deg": [
            float(final_schedule[i]["pitch_command_deg"]) for i in range(n)
        ],
        # psic — the commanded bearing.
        "bearing_command_deg": [
            float(final_schedule[i]["bearing_command_deg"]) for i in range(n)
        ],
        # zm — cross-range position and velocity.
        "crossrange_position_m": [
            float(lateral_reference[i]["lateral_position_m"]) for i in range(n)
        ],
        "crossrange_velocity_m_s": [
            float(lateral_reference[i]["lateral_velocity_m_s"]) for i in range(n)
        ],
    }


def _generate_attitude_tables(
    *,
    req: ReferenceTrajectoryGenerateRequest,
    inputs: ReferenceCaseInputs,
    context: Dict[str, Any],
    launch_geometry: Dict[str, Any],
    dispatcher: Callable[[RunRequest], RunResponse],
    diagnostic_run_duration_s: float = 80.0,
    sample_count: Optional[int] = _ATTITUDE_SAMPLE_COUNT,
    base_pitch_deg_override: Optional[float] = None,
) -> tuple[GuidanceParams, Dict[str, Any], RunResponse]:
    """Legacy pass 2: generate tetac/psic/zm from one physical run.

    In the old authoring pass ``t_tet[1]`` and ``t_psi[1]`` are still zero,
    therefore ``M_teta_command`` returns ``Teta0`` and ``M_psi_command``
    returns zero in the firing frame.  The written tables are outputs of that
    single run; they are not replayed into a fixed-point loop.
    """

    # The old Aim=2 table pass flies the Teta0 that existed at the start of
    # Choice 3; it does not substitute launcher elevation. The independent
    # generator supplies a computed outer-iteration value here, never the
    # saved final Teta0 from the oracle.
    base_pitch_deg = float(
        inputs.engagement.teta0_deg
        if base_pitch_deg_override is None
        else base_pitch_deg_override
    )
    target_azimuth_deg = float(context["target"]["azimuth_deg"])
    launch_pitch_deg = float(launch_geometry["final_launcher_elevation_deg"])
    launch_heading_deg = float(launch_geometry["final_launch_heading_deg"])
    constant_guidance = GuidanceParams(
        pitch_program_mode="tabulated",
        pitch_program_schedule_s=[0.0, diagnostic_run_duration_s],
        pitch_program_schedule_deg=[base_pitch_deg, base_pitch_deg],
        # Legacy Psi0 is zero in the firing frame, hence the absolute command
        # is At while the launch attitude remains At - Aiming_Angle.
        pitch_program_bearing_schedule_deg=[target_azimuth_deg, target_azimuth_deg],
    )
    generated_run = dispatcher(
        _design_run_request(
            req=req,
            context=context,
            guidance_params=constant_guidance,
            launch_pitch_deg=launch_pitch_deg,
            launch_heading_deg=launch_heading_deg,
            duration_s=diagnostic_run_duration_s,
            reference_design_phase="choice3_open_plant_authoring",
            direct_open_physics=True,
            launch_mode=inputs.launch_mode,
            integrator=inputs.integrator,
        )
    )
    if sample_count is None:
        terminal = _target_altitude_crossing(generated_run, context)
        terminal_time_s = float(terminal["time_s"])
        resolved_sample_count = max(
            1,
            int(
                math.floor(
                    (terminal_time_s - _ATTITUDE_SAMPLE_FIRST_S)
                    / _ATTITUDE_SAMPLE_PERIOD_S
                )
            )
            + 1,
        )
    else:
        if sample_count <= 0:
            raise ReferenceTrajectoryInvalid(
                "attitude-table sample count must be positive"
            )
        resolved_sample_count = sample_count
    sample_times_s = [
        _ATTITUDE_SAMPLE_FIRST_S + i * _ATTITUDE_SAMPLE_PERIOD_S
        for i in range(resolved_sample_count)
    ]
    state_rows = _integrated_pitch_state(
        generated_run,
        launch_latitude_deg=float(inputs.launch.latitude_deg),
        firing_azimuth_deg=target_azimuth_deg,
    )
    generated_state_deg_unserialized = [
        _sample_scalar_rows(state_rows, time_s, "state_deg")
        for time_s in sample_times_s
    ]
    generated_state_deg = [
        _legacy_serialized_three_decimals(value)
        for value in generated_state_deg_unserialized
    ]
    pitch_commands_deg = [base_pitch_deg + value for value in generated_state_deg]
    if sample_count is None:
        physical_count = next(
            (
                index
                for index, value in enumerate(pitch_commands_deg)
                if value < -90.0 or value > 90.0
            ),
            len(pitch_commands_deg),
        )
        if physical_count <= 0:
            raise ReferenceTrajectoryInvalid(
                "oracle-free attitude authoring produced no physical pitch sample"
            )
        sample_times_s = sample_times_s[:physical_count]
        generated_state_deg_unserialized = (
            generated_state_deg_unserialized[:physical_count]
        )
        generated_state_deg = generated_state_deg[:physical_count]
        pitch_commands_deg = pitch_commands_deg[:physical_count]

    # psic.dat is the old inertial ``psim`` extracted by M_attitude; the
    # modern consumer needs the equivalent absolute bearing ``At - psim``.
    heading_rows = [
        {
            "time_s": float(s.t),
            "relative_heading_deg": math.degrees(
                _legacy_inertial_attitude_rad(
                    s,
                    launch_latitude_deg=float(inputs.launch.latitude_deg),
                    firing_azimuth_deg=target_azimuth_deg,
                )[2]
            ),
        }
        for s in generated_run.history or []
    ]
    inertial_relative_heading_deg = [
        _sample_scalar_rows(heading_rows, time_s, "relative_heading_deg")
        for time_s in sample_times_s
    ]
    relative_heading_deg = [
        _legacy_serialized_three_decimals(value)
        for value in inertial_relative_heading_deg
    ]
    bearing_commands_deg = [
        target_azimuth_deg - value for value in relative_heading_deg
    ]
    guidance_params = GuidanceParams(
        pitch_program_mode="tabulated",
        pitch_program_schedule_s=sample_times_s,
        pitch_program_schedule_deg=pitch_commands_deg,
        pitch_program_bearing_schedule_deg=bearing_commands_deg,
    )
    azimuth_rad = math.radians(target_azimuth_deg)
    lateral_samples: List[Dict[str, float]] = []
    for time_s in sample_times_s:
        north_m = _sample_snapshot_component(generated_run, time_s, "pos_ned", 0)
        east_m = _sample_snapshot_component(generated_run, time_s, "pos_ned", 1)
        vn_m_s = _sample_snapshot_component(generated_run, time_s, "vel_ned", 0)
        ve_m_s = _sample_snapshot_component(generated_run, time_s, "vel_ned", 1)
        lateral_samples.append(
            {
                "time_s": _legacy_serialized_three_decimals(time_s),
                "lateral_position_m": _legacy_serialized_three_decimals(
                    -north_m * math.sin(azimuth_rad)
                    + east_m * math.cos(azimuth_rad)
                ),
                "lateral_velocity_m_s": _legacy_serialized_three_decimals(
                    -vn_m_s * math.sin(azimuth_rad)
                    + ve_m_s * math.cos(azimuth_rad)
                ),
            }
        )
    schedule = [
        {
            "time_s": _legacy_serialized_three_decimals(time_s),
            "legacy_pitch_state_deg": generated_state_deg[i],
            "pitch_command_deg": pitch_commands_deg[i],
            "bearing_command_deg": bearing_commands_deg[i],
            "legacy_relative_heading_deg": relative_heading_deg[i],
        }
        for i, time_s in enumerate(sample_times_s)
    ]
    burnout_speed_m_s = _burnout_sample(generated_run)["speed_m_s"]
    correction = _command_correction_state(
        mode_flag=1,
        stage_state=2,
        current_speed_m_s=burnout_speed_m_s,
        burnout_speed_m_s=burnout_speed_m_s,
        base_pitch_deg=base_pitch_deg,
        current_lateral_speed_m_s=lateral_samples[-1]["lateral_velocity_m_s"],
        reference_lateral_speed_m_s=lateral_samples[-1]["lateral_velocity_m_s"],
    )
    return (
        guidance_params,
        {
            "status": "generated_from_modern_physical_run",
            "source": "ported_y19_psim_rmf_vmf_equations",
            "sample_grid": {
                "first_time_s": sample_times_s[0],
                "period_s": _ATTITUDE_SAMPLE_PERIOD_S,
                "samples": len(sample_times_s),
            },
            "serialization": {
                "format": "%.3f",
                "status": "applied_before_reference_consumption",
                "source": "SUBSYS.CPP::fprintf(tetac/psic/zm)",
            },
            "authoring_run": {
                "runs": 1,
                "pitch_command_deg": base_pitch_deg,
                "bearing_command_deg": target_azimuth_deg,
                "launcher_elevation_deg": launch_pitch_deg,
                "launch_heading_deg": launch_heading_deg,
                "execution_mode": "direct_open_physics",
                "navigation_backend": None,
                "guidance_backend": None,
                "control_backend": None,
                "allocation_backend": None,
                "legacy_equivalence": "Aim=2,f_flag=1,t_tet/t_psi not yet loaded",
                "gravity_source": (
                    "native gravity_j2(pos_ecef), matching the ECEF design dynamics "
                    "and legacy Gacc/magg state equation"
                ),
            },
            "pitch_schedule": schedule,
            "lateral_reference": lateral_samples,
            "command_correction_state": correction,
            "rule_112_boundary": (
                "design_time_physical_history_not_flight_navigation_measurement"
            ),
        },
        generated_run,
    )


def _constant_authoring_guidance(
    *,
    base_pitch_deg: float,
    firing_azimuth_deg: float,
) -> GuidanceParams:
    """Return the zero-table command used by legacy Aim=1/Aim=2 passes."""

    return GuidanceParams(
        pitch_program_mode="tabulated",
        pitch_program_schedule_s=[0.0, 80.0],
        pitch_program_schedule_deg=[base_pitch_deg, base_pitch_deg],
        pitch_program_bearing_schedule_deg=[
            firing_azimuth_deg,
            firing_azimuth_deg,
        ],
    )


def _solve_launch_geometry(
    *,
    req: ReferenceTrajectoryGenerateRequest,
    inputs: ReferenceCaseInputs,
    context: Dict[str, Any],
    dispatcher: Callable[[RunRequest], RunResponse],
) -> Dict[str, Any]:
    """Legacy pass 1: solve launcher elevation and aiming angle.

    The plant is commanded by the zero-table Teta0/Psi0 law.  Candidate
    launcher geometry is iterated against the physical target-altitude shell;
    the 100 m per-axis acceptance box is an evaluation threshold only.
    """

    engagement = inputs.engagement
    firing_azimuth_deg = float(context["target"]["azimuth_deg"])
    base_pitch_deg = float(engagement.teta0_deg)
    policy = inputs.generation_policy
    # ``catalog_case`` selects launch/target/environment inputs and the legacy
    # result used as the parity oracle.  It must NOT turn generation into a
    # replay of the saved solution.  Choice 3 always starts from the declared
    # seeds and solves launcher elevation/aiming against the active plant.
    if policy is None:
        # No recovered source policy: use the generic independent seeds already
        # placed in ``engagement``. The search law below is identical for every
        # vehicle; only the physical dispatcher determines which candidate wins.
        launcher_elevation_deg = float(engagement.launcher_elevation_deg)
        aiming_angle_deg = float(engagement.aiming_azimuth_deg)
        elevation_ceiling_deg = _ADAPTIVE_ELEVATION_MAX_DEG
        tolerance_m = float(req.refinement_tolerance_m)
        max_iterations = int(req.refinement_max_iterations)
    else:
        launcher_elevation_deg = float(policy.launcher_initial_elevation_deg)
        aiming_angle_deg = float(policy.launcher_initial_aiming_deg)
        elevation_ceiling_deg = float(policy.launcher_elevation_ceiling_deg)
        tolerance_m = min(
            float(policy.acceptance_radius_m), float(req.refinement_tolerance_m)
        )
        max_iterations = min(
            int(policy.launcher_max_iterations),
            int(req.refinement_max_iterations),
        )
    guidance_params = _constant_authoring_guidance(
        base_pitch_deg=base_pitch_deg,
        firing_azimuth_deg=firing_azimuth_deg,
    )
    elevation_floor_deg = _ADAPTIVE_ELEVATION_MIN_DEG
    # A request-owned Choice-3 policy owns its authored ceiling (Raj uses 90°).
    # The generic search keeps the stricter 89° numerical bound used by
    # vehicle-independent authoring.
    elevation_ceiling_deg = (
        float(elevation_ceiling_deg)
        if policy is not None
        else min(float(elevation_ceiling_deg), _ADAPTIVE_ELEVATION_MAX_DEG)
    )
    iterations: List[Dict[str, Any]] = []
    best: Optional[Dict[str, Any]] = None

    def evaluate_candidate(
        candidate_elevation_deg: float,
        candidate_aiming_deg: float,
    ) -> Optional[Dict[str, Any]]:
        nonlocal best
        if len(iterations) >= max_iterations:
            return None
        candidate_elevation_deg = max(
            elevation_floor_deg,
            min(elevation_ceiling_deg, float(candidate_elevation_deg)),
        )
        candidate_aiming_deg = max(
            _ADAPTIVE_AIMING_MIN_DEG,
            min(_ADAPTIVE_AIMING_MAX_DEG, float(candidate_aiming_deg)),
        )
        # A clipped neighbour can coincide with an already evaluated boundary.
        # Do not spend a physical run or an iteration on an identical point.
        for previous in iterations:
            if (
                abs(
                    float(previous["launcher_elevation_deg"])
                    - candidate_elevation_deg
                )
                <= _ADAPTIVE_ANGLE_EPS_DEG
                and abs(
                    float(previous["aiming_angle_deg"]) - candidate_aiming_deg
                )
                <= _ADAPTIVE_ANGLE_EPS_DEG
            ):
                return previous

        launch_heading_deg = firing_azimuth_deg - candidate_aiming_deg
        run = dispatcher(
            _design_run_request(
                req=req,
                context=context,
                guidance_params=guidance_params,
                launch_pitch_deg=candidate_elevation_deg,
                launch_heading_deg=launch_heading_deg,
                duration_s=float(
                    context.get(
                        "generation_horizon_s",
                        _DESIGN_IMPACT_HORIZON_S,
                    )
                ),
                reference_design_phase="choice3_open_plant_authoring",
                history_min_dt_s=_ITERATIVE_HISTORY_MIN_DT_S,
                direct_open_physics=True,
                launch_mode=inputs.launch_mode,
                integrator=inputs.integrator,
            )
        )
        terminal = _target_altitude_crossing(run, context)
        row = {
            "index": len(iterations),
            "launcher_elevation_deg": candidate_elevation_deg,
            "aiming_angle_deg": candidate_aiming_deg,
            "launch_heading_deg": launch_heading_deg,
            **terminal,
        }
        # Choice 3 uses a rectangular acceptance test:
        #   |rmf[0]-rtf[0]| <= tol AND |rmf[2]-rtf[2]| <= tol
        # It does not compare the Euclidean miss with tol.  Preserve the
        # Euclidean value for reporting, but use the exact legacy metric for
        # convergence and best-candidate selection.
        row["legacy_acceptance_error_m"] = max(
            abs(float(terminal["downrange_error_m"])),
            abs(float(terminal["crossrange_error_m"])),
        )
        # Keep radial miss as an independent physical validity measurement.
        # The Raj algorithm itself terminates on the per-axis box above.
        row["acceptance_error_m"] = float(terminal["miss_m"])
        iterations.append(row)
        candidate_score_m = float(
            row[
                "legacy_acceptance_error_m"
                if policy is not None
                else "acceptance_error_m"
            ]
        )
        best_score_m = (
            math.inf
            if best is None
            else float(
                best[
                    "legacy_acceptance_error_m"
                    if policy is not None
                    else "acceptance_error_m"
                ]
            )
        )
        if best is None or candidate_score_m < best_score_m:
            best = dict(row)
        return row

    current = evaluate_candidate(launcher_elevation_deg, aiming_angle_deg)
    if policy is not None:
        # M273N.CPP Choice 3, active source lines 1289-1296. The source stores
        # angles in radians and multiplies each correction by d2r; expressed in
        # degrees the d2r/r2d conversion cancels and the bootstrap update is:
        #
        #   elevation -= pitch_gain * (rmf_x - rtf_x) / Range
        #   aiming    += aiming_gain * (rmf_z - rtf_z) / Range
        #
        # Every update uses the fixed range-normalized Choice-3 law. There is
        # deliberately no secant/Newton substitution here: changing the update
        # law would no longer execute the explicitly requested fixed solver.
        solve_range_m = float(context["target"]["surface_range_m"])
        if not math.isfinite(solve_range_m) or solve_range_m <= 0.0:
            raise ReferenceTrajectoryInvalid(
                "Choice 3 launch solve requires a finite positive target range"
            )
        if solve_range_m < float(policy.launcher_near_range_threshold_m):
            pitch_gain = float(policy.launcher_near_pitch_gain)
            aiming_gain = float(policy.launcher_near_aiming_gain)
            gain_band = "near"
        else:
            pitch_gain = float(policy.launcher_far_pitch_gain)
            aiming_gain = float(policy.launcher_far_aiming_gain)
            gain_band = "far"
        while (
            current is not None
            and float(current["legacy_acceptance_error_m"]) > tolerance_m
            and len(iterations) < max_iterations
            and float(current["launcher_elevation_deg"]) < elevation_ceiling_deg
        ):
            current_elevation_deg = float(current["launcher_elevation_deg"])
            current_aiming_deg = float(current["aiming_angle_deg"])
            elevation_choice3_delta_deg = (
                -pitch_gain
                * float(current["downrange_error_m"])
                / solve_range_m
            )
            aiming_choice3_delta_deg = (
                aiming_gain
                * float(current["crossrange_error_m"])
                / solve_range_m
            )
            next_elevation_deg = (
                current_elevation_deg + elevation_choice3_delta_deg
            )
            next_aiming_deg = current_aiming_deg + aiming_choice3_delta_deg
            current["choice3_update"] = {
                "method": "fixed_choice3_range_normalized_update",
                "range_m": solve_range_m,
                "gain_band": gain_band,
                "pitch_gain": pitch_gain,
                "aiming_gain": aiming_gain,
                "next_launcher_elevation_deg": next_elevation_deg,
                "next_aiming_angle_deg": next_aiming_deg,
            }
            evaluated_count = len(iterations)
            next_candidate = evaluate_candidate(
                next_elevation_deg,
                next_aiming_deg,
            )
            if len(iterations) == evaluated_count:
                # Both commanded angles clipped to an already evaluated
                # boundary. Continuing would repeat the identical physical run
                # forever without consuming the bounded iteration budget.
                break
            current = next_candidate
    else:
        # The terminal map is coupled: changing launcher elevation can also
        # move cross-range, while changing aiming can also move down-range.
        # Two independent scalar secants therefore observe contaminated
        # slopes whenever both coordinates change in the same candidate.
        # Measure the complete 2x2 Jacobian with independent probes, solve the
        # coupled Newton step, and accept it only through a deterministic
        # trust-region line search on the physical radial miss.
        elevation_probe_deg = _LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG
        aiming_probe_deg = _LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG
        elevation_trust_deg = _ADAPTIVE_MAX_STEP_DEG
        aiming_trust_deg = _ADAPTIVE_MAX_STEP_DEG
        while (
            current is not None
            and best is not None
            and float(best["acceptance_error_m"]) > tolerance_m
            and len(iterations) < max_iterations
        ):
            center = dict(best)
            center_error_m = float(center["acceptance_error_m"])
            center_elevation_deg = float(center["launcher_elevation_deg"])
            center_aiming_deg = float(center["aiming_angle_deg"])
            center_downrange_m = float(center["downrange_error_m"])
            center_crossrange_m = float(center["crossrange_error_m"])

            elevation_direction = (
                -1.0
                if center_elevation_deg + elevation_probe_deg
                > elevation_ceiling_deg
                else 1.0
            )
            aiming_direction = (
                -1.0
                if center_aiming_deg + aiming_probe_deg
                > _ADAPTIVE_AIMING_MAX_DEG
                else 1.0
            )
            elevation_probe = evaluate_candidate(
                center_elevation_deg
                + elevation_direction * elevation_probe_deg,
                center_aiming_deg,
            )
            if elevation_probe is None or len(iterations) >= max_iterations:
                break
            aiming_probe = evaluate_candidate(
                center_elevation_deg,
                center_aiming_deg + aiming_direction * aiming_probe_deg,
            )
            if aiming_probe is None:
                break

            measured_elevation_delta_deg = (
                float(elevation_probe["launcher_elevation_deg"])
                - center_elevation_deg
            )
            measured_aiming_delta_deg = (
                float(aiming_probe["aiming_angle_deg"]) - center_aiming_deg
            )
            jacobian_valid = (
                abs(measured_elevation_delta_deg) > _ADAPTIVE_ANGLE_EPS_DEG
                and abs(measured_aiming_delta_deg) > _ADAPTIVE_ANGLE_EPS_DEG
            )
            if jacobian_valid:
                j00 = (
                    float(elevation_probe["downrange_error_m"])
                    - center_downrange_m
                ) / measured_elevation_delta_deg
                j10 = (
                    float(elevation_probe["crossrange_error_m"])
                    - center_crossrange_m
                ) / measured_elevation_delta_deg
                j01 = (
                    float(aiming_probe["downrange_error_m"])
                    - center_downrange_m
                ) / measured_aiming_delta_deg
                j11 = (
                    float(aiming_probe["crossrange_error_m"])
                    - center_crossrange_m
                ) / measured_aiming_delta_deg
                determinant = j00 * j11 - j01 * j10
                jacobian_valid = (
                    all(math.isfinite(value) for value in (j00, j01, j10, j11))
                    and math.isfinite(determinant)
                    and abs(determinant) > _ADAPTIVE_SLOPE_EPS_M
                )
            else:
                j00 = j01 = j10 = j11 = determinant = math.nan

            accepted = False
            attempted_scales: List[float] = []
            newton_elevation_delta_deg = 0.0
            newton_aiming_delta_deg = 0.0
            if jacobian_valid:
                newton_elevation_delta_deg = (
                    -center_downrange_m * j11
                    + j01 * center_crossrange_m
                ) / determinant
                newton_aiming_delta_deg = (
                    j10 * center_downrange_m
                    - j00 * center_crossrange_m
                ) / determinant
                newton_elevation_delta_deg = max(
                    -elevation_trust_deg,
                    min(elevation_trust_deg, newton_elevation_delta_deg),
                )
                newton_aiming_delta_deg = max(
                    -aiming_trust_deg,
                    min(aiming_trust_deg, newton_aiming_delta_deg),
                )
                scale = 1.0
                while len(iterations) < max_iterations:
                    attempted_scales.append(scale)
                    candidate = evaluate_candidate(
                        center_elevation_deg
                        + scale * newton_elevation_delta_deg,
                        center_aiming_deg + scale * newton_aiming_delta_deg,
                    )
                    if candidate is None:
                        break
                    if (
                        float(candidate["acceptance_error_m"])
                        < center_error_m - _LAUNCH_SEARCH_IMPROVEMENT_EPS_M
                    ):
                        current = candidate
                        accepted = True
                        break
                    scale *= 0.5
                    if (
                        abs(scale * newton_elevation_delta_deg)
                        < _LAUNCH_SEARCH_MIN_ELEVATION_STEP_DEG
                        and abs(scale * newton_aiming_delta_deg)
                        < _LAUNCH_SEARCH_MIN_AIMING_STEP_DEG
                    ):
                        break

            center["adaptive_update"] = {
                "method": "measured_2x2_jacobian_trust_region",
                "launcher_elevation_probe_deg": elevation_probe_deg,
                "aiming_probe_deg": aiming_probe_deg,
                "jacobian_downrange_elevation_m_per_deg": j00,
                "jacobian_downrange_aiming_m_per_deg": j01,
                "jacobian_crossrange_elevation_m_per_deg": j10,
                "jacobian_crossrange_aiming_m_per_deg": j11,
                "jacobian_determinant": determinant,
                "jacobian_valid": jacobian_valid,
                "newton_launcher_elevation_delta_deg": (
                    newton_elevation_delta_deg
                ),
                "newton_aiming_delta_deg": newton_aiming_delta_deg,
                "attempted_line_search_scales": attempted_scales,
                "improved": accepted,
                "next_launcher_elevation_deg": (
                    None
                    if best is None
                    else float(best["launcher_elevation_deg"])
                ),
                "next_aiming_angle_deg": (
                    None if best is None else float(best["aiming_angle_deg"])
                ),
            }
            iterations[int(center["index"])]["adaptive_update"] = center[
                "adaptive_update"
            ]
            if accepted:
                elevation_probe_deg = min(
                    _LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG,
                    elevation_trust_deg,
                )
                aiming_probe_deg = min(
                    _LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG,
                    aiming_trust_deg,
                )
                continue
            if best is not None:
                current = best
            elevation_probe_deg *= 0.5
            aiming_probe_deg *= 0.5
            elevation_trust_deg *= 0.5
            aiming_trust_deg *= 0.5
            if (
                elevation_probe_deg < _LAUNCH_SEARCH_MIN_ELEVATION_STEP_DEG
                and aiming_probe_deg < _LAUNCH_SEARCH_MIN_AIMING_STEP_DEG
            ):
                break

    if best is None:
        raise ReferenceTrajectoryInvalid("launch geometry solve produced no candidate")
    selected = (
        current
        if (
            policy is not None
            and current is not None
            and float(current["legacy_acceptance_error_m"]) <= tolerance_m
        )
        else best
    )
    convergence_error_m = float(
        selected[
            "legacy_acceptance_error_m"
            if policy is not None
            else "acceptance_error_m"
        ]
    )
    converged = convergence_error_m <= tolerance_m
    if converged:
        termination_reason = "acceptance_reached"
    elif len(iterations) >= max_iterations:
        termination_reason = "max_iterations_reached"
    elif (
        policy is not None
        and float(selected["launcher_elevation_deg"]) >= elevation_ceiling_deg
    ):
        termination_reason = "elevation_ceiling_reached"
    else:
        termination_reason = "search_stopped"
    # M273N Choice 3 does not treat exhaustion of its bounded 100-iteration
    # launcher loop as a fatal authoring error. It writes Aim=2 tables next,
    # then Choice 5 performs the final connected Teta0/table replay whose
    # terminal result is the actual trajectory acceptance boundary. Preserve
    # that phase transition only for the explicit fixed policy and only when the
    # declared iteration bound was genuinely exhausted. Generic solvers and
    # all other stop reasons remain fail-closed.
    finite_bounded_seed = (
        termination_reason == "max_iterations_reached"
        and all(
            math.isfinite(float(selected[field]))
            for field in (
                "launcher_elevation_deg",
                "aiming_angle_deg",
                "miss_m",
                "legacy_acceptance_error_m",
            )
        )
    )
    aim2_authoring_eligible = converged or (
        policy is not None and finite_bounded_seed
    )
    # The launch-only pass authors the attitude table seed; it is not the
    # target-performance verdict.  Operational generation may hand a finite,
    # bounded seed to the independently evaluated connected replay, whose
    # terminal miss remains blocking.  Offline Aim-2-only comparison keeps the
    # stricter legacy handoff above.
    connected_authoring_eligible = converged or finite_bounded_seed
    return {
        "status": "converged" if converged else "not_converged",
        "termination_reason": termination_reason,
        "aim2_authoring_eligible": aim2_authoring_eligible,
        "connected_authoring_eligible": connected_authoring_eligible,
        "algorithm": (
            "fixed_choice3_v1_launcher_elevation_and_aiming"
            if policy is not None
            else "bounded_2x2_trust_region_launcher_elevation_and_aiming"
        ),
        "update_law": (
            "M273N.CPP Choice 3 fixed range-normalized elevation and aiming "
            "updates on every iteration; every candidate is measured by the "
            "active physical plant"
            if policy is not None
            else (
                "vehicle-independent measured 2x2 terminal-residual Jacobian "
                "with a bounded deterministic line search on radial miss; "
                "every candidate is measured by the physical plant"
            )
        ),
        "seed_source": (
            "explicit operator fixed Choice-3 override (not catalog)"
            if policy is not None
            else "generic system launch-search seeds"
        ),
        "search_initial_steps_deg": (
            None
            if policy is not None
            else {
                "launcher_elevation": _LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG,
                "aiming": _LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG,
            }
        ),
        "acceptance_metric": (
            "max_abs_downrange_crossrange_error_m"
            if policy is not None
            else "euclidean_terminal_miss_m"
        ),
        "radial_validity_metric": "euclidean_terminal_miss_m",
        "tolerance_m": tolerance_m,
        "max_iterations": max_iterations,
        "requested_max_iterations": int(req.refinement_max_iterations),
        "generator_settings": (
            None if policy is None else policy.model_dump(mode="json")
        ),
        "iterations": iterations,
        "best_terminal_event": {
            key: value
            for key, value in selected.items()
            if key not in {"index", "launcher_elevation_deg", "aiming_angle_deg", "launch_heading_deg"}
        },
        "final_launcher_elevation_deg": float(
            selected["launcher_elevation_deg"]
        ),
        "final_aiming_angle_deg": float(selected["aiming_angle_deg"]),
        "final_launch_heading_deg": float(selected["launch_heading_deg"]),
        "final_miss_m": float(selected["miss_m"]),
        "final_acceptance_error_m": convergence_error_m,
        "final_legacy_acceptance_error_m": float(
            selected["legacy_acceptance_error_m"]
        ),
    }


def _require_converged_launch_geometry(
    solution: Dict[str, Any],
    *,
    allow_bounded_seed_for_connected_solve: bool = False,
) -> None:
    """Enforce the algorithm-specific Choice-3 -> Aim-2 handoff contract."""

    if solution.get("status") == "converged":
        return
    iterations = solution.get("iterations")
    max_iterations = solution.get("max_iterations")
    if (
        solution.get("algorithm")
        == "fixed_choice3_v1_launcher_elevation_and_aiming"
        and solution.get("termination_reason") == "max_iterations_reached"
        and solution.get("aim2_authoring_eligible") is True
        and isinstance(iterations, list)
        and isinstance(max_iterations, int)
        and max_iterations > 0
        and len(iterations) == max_iterations
    ):
        return
    if (
        allow_bounded_seed_for_connected_solve
        and solution.get("termination_reason") == "max_iterations_reached"
        and solution.get("connected_authoring_eligible") is True
        and isinstance(iterations, list)
        and isinstance(max_iterations, int)
        and max_iterations > 0
        and len(iterations) == max_iterations
    ):
        return
    error_m = solution.get("final_acceptance_error_m")
    if error_m is None:
        error_m = solution.get("final_miss_m")
    legacy_error_m = solution.get("final_legacy_acceptance_error_m")
    tolerance_m = solution.get("tolerance_m")
    iteration_count = len(iterations) if isinstance(iterations, list) else 0
    raise ReferenceTrajectoryInvalid(
        "launch geometry solve did not converge; refusing to author Aim=2 "
        f"reference tables (algorithm acceptance error={error_m!r} m, "
        f"per-axis error={legacy_error_m!r} m, "
        f"tolerance={tolerance_m!r} m, iterations={iteration_count})"
    )


def _shift_guidance_params(
    guidance_params: GuidanceParams,
    *,
    pitch_offset_deg: float,
    heading_offset_deg: float,
) -> GuidanceParams:
    data = guidance_params.model_dump(mode="json", exclude_none=True)
    data["pitch_program_schedule_deg"] = [
        float(v) + pitch_offset_deg
        for v in data["pitch_program_schedule_deg"]
    ]
    data["pitch_program_bearing_schedule_deg"] = [
        (float(v) + heading_offset_deg) % 360.0
        for v in data["pitch_program_bearing_schedule_deg"]
    ]
    return GuidanceParams.model_validate(data)


def _target_altitude_crossing(
    run: RunResponse,
    context: Dict[str, Any],
) -> Dict[str, Any]:
    """Measure impact on the target-altitude shell flown by the plant.

    The 100 m acceptance radius never enters this function or run termination
    (Rule #110).  The terminal event is the first DESCENDING target-altitude
    crossing that occurs AFTER the trajectory's apogee; this function uses that
    bracket to interpolate the reporting point on the shell.
    """

    from . import geodesy

    target = context["target"]
    launch = context["launch"]
    target_hae_m = float(target["altitude_hae_m"])
    history = list(run.history or [])
    firing_frame_earth = None
    if context.get("round_earth_gravity_model") == "firing_frame_j2":
        # The recovered source deck defines both atmosphere altitude and its
        # terminal shell in the launch firing frame.  Use the same C++ Earth
        # observable for apogee discovery and terminal validation; mixing a
        # WGS-84 apogee with a recovered-altitude terminal can select a
        # different full tick near a flat maximum.
        import jihad_py  # type: ignore[import-not-found]

        launch_origin_lla = np.asarray(
            [
                math.radians(float(launch["latitude_deg"])),
                math.radians(float(launch["longitude_deg"])),
                float(launch["altitude_hae_m"]),
            ],
            dtype=float,
        )
        firing_frame_earth = jihad_py.eom.EarthModel(
            launch_origin_lla,
            jihad_py.eom.GravityModel.FiringFrameJ2,
        )

    def effective_altitude_m(sample: Any) -> Optional[float]:
        if firing_frame_earth is None:
            altitude = sample.geodetic_altitude_m
            return None if altitude is None else float(altitude)
        if sample.pos_ned is None or len(sample.pos_ned) != 3:
            raise ReferenceTrajectoryInvalid(
                "firing-frame target-shell evaluation requires launch-frame NED"
            )
        return float(
            firing_frame_earth.recovered_firing_frame_geodetic_altitude_m(
                np.asarray(sample.pos_ned, dtype=float),
                math.radians(float(target["azimuth_deg"])),
            )
        )

    # Vehicle-agnostic descent gate.  The terminal event is the first
    # DESCENDING target-altitude crossing that occurs AFTER the trajectory's
    # apogee (peak geodetic altitude).  This replaces the raj-tuned absolute
    # 100 s floor (``_LEGACY_TARGET_SHELL_MIN_TIME_S``), which exceeded the
    # entire time-of-flight of short-range vehicles (a 3.5 km shot flies ~27 s
    # with apogee ~14 s), so the real crossing was rejected and generation
    # failed for every non-raj range.  Gating on apogee is exact at any scale:
    # a long-range shot apogees late (equivalent to the old floor, because the
    # ascending leg carries no descending crossing), a short-range shot apogees
    # early.  The first post-apogee crossing is the true terminal descent even
    # if the design run over-propagates below the shell afterwards.
    apogee_time_s: Optional[float] = None
    apogee_alt_m: Optional[float] = None
    for sample in history:
        sample_alt = effective_altitude_m(sample)
        if sample_alt is None:
            continue
        if apogee_alt_m is None or float(sample_alt) > apogee_alt_m:
            apogee_alt_m = float(sample_alt)
            apogee_time_s = float(sample.t)
    if apogee_time_s is None:
        raise ReferenceTrajectoryInvalid(
            "design run produced no geodetic-altitude history to locate apogee"
        )
    # M273N/SUBSYS stops on the first complete 0.01 s tick below the target
    # altitude and uses that same rmf state in its angle update. The modern C++
    # plant implements that event and forces its terminal snapshot into history
    # even when ordinary history is heavily decimated. Consume that authoritative
    # full-tick state directly; interpolating back to the shell would silently
    # change the old algorithm and would force thousands of irrelevant Python
    # DTO conversions per candidate.
    if context.get("terminal_full_tick_semantics"):
        terminal = history[-1]
        terminal_altitude_m = effective_altitude_m(terminal)
        if (
            terminal_altitude_m is None
            or float(terminal.t) <= apogee_time_s
            or float(terminal_altitude_m) >= target_hae_m
            or terminal.geodetic_lla is None
        ):
            raise ReferenceTrajectoryInvalid(
                "design run did not terminate on the first post-apogee "
                "full tick below the target-altitude shell"
            )
        latitude_deg = float(terminal.geodetic_lla[0])
        longitude_deg = float(terminal.geodetic_lla[1])
        surface_range_m, azimuth_deg = geodesy.inverse_geodesic(
            float(launch["latitude_deg"]),
            float(launch["longitude_deg"]),
            latitude_deg,
            longitude_deg,
        )
        if terminal.pos_ned is None or len(terminal.pos_ned) != 3:
            raise ReferenceTrajectoryInvalid(
                "legacy full-tick terminal evaluation requires launch-frame NED"
            )
        target_ned_m = [
            float(value) for value in context["target_position_ned_m"]
        ]
        firing_azimuth_rad = math.radians(float(target["azimuth_deg"]))
        cos_azimuth = math.cos(firing_azimuth_rad)
        sin_azimuth = math.sin(firing_azimuth_rad)

        def firing_frame_horizontal(position_ned_m: List[float]) -> tuple[float, float]:
            north_m, east_m = position_ned_m[:2]
            return (
                north_m * cos_azimuth + east_m * sin_azimuth,
                -north_m * sin_azimuth + east_m * cos_azimuth,
            )

        candidate_downrange_m, candidate_crossrange_m = firing_frame_horizontal(
            [float(value) for value in terminal.pos_ned]
        )
        target_downrange_m, target_crossrange_m = firing_frame_horizontal(
            target_ned_m
        )
        downrange_error_m = candidate_downrange_m - target_downrange_m
        azimuth_error_deg = _angle_error_deg(
            azimuth_deg, float(target["azimuth_deg"])
        )
        crossrange_error_m = candidate_crossrange_m - target_crossrange_m
        return {
            "event": "descending_target_altitude_shell_full_tick",
            "time_s": float(terminal.t),
            "interpolation_fraction": 1.0,
            "latitude_deg": latitude_deg,
            "longitude_deg": longitude_deg,
            "altitude_hae_m": float(terminal_altitude_m),
            "surface_range_m": surface_range_m,
            "azimuth_deg": azimuth_deg,
            "evaluation_frame": "legacy_launch_firing_frame_ned",
            "candidate_downrange_m": candidate_downrange_m,
            "candidate_crossrange_m": candidate_crossrange_m,
            "target_downrange_m": target_downrange_m,
            "target_crossrange_m": target_crossrange_m,
            "downrange_error_m": downrange_error_m,
            "crossrange_error_m": crossrange_error_m,
            "azimuth_error_deg": azimuth_error_deg,
            "miss_m": math.hypot(downrange_error_m, crossrange_error_m),
            "evaluation_status": "evaluated",
            "apogee_time_s": apogee_time_s,
            "termination_dependency": (
                "first_full_tick_below_shell_after_apogee"
            ),
        }
    for left, right in zip(history, history[1:]):
        left_alt = effective_altitude_m(left)
        right_alt = effective_altitude_m(right)
        if (
            float(left.t) < apogee_time_s
            or left_alt is None
            or right_alt is None
        ):
            continue
        if float(left_alt) < target_hae_m or float(right_alt) > target_hae_m:
            continue
        altitude_span_m = float(left_alt) - float(right_alt)
        if altitude_span_m <= 0.0:
            continue
        fraction = (float(left_alt) - target_hae_m) / altitude_span_m
        time_s = float(left.t) + fraction * (float(right.t) - float(left.t))
        if left.geodetic_lla is None or right.geodetic_lla is None:
            raise ReferenceTrajectoryInvalid("ECEF design run omitted geodetic history")
        latitude_deg = float(left.geodetic_lla[0]) + fraction * (
            float(right.geodetic_lla[0]) - float(left.geodetic_lla[0])
        )
        longitude_deg = float(left.geodetic_lla[1]) + fraction * (
            float(right.geodetic_lla[1]) - float(left.geodetic_lla[1])
        )
        surface_range_m, azimuth_deg = geodesy.inverse_geodesic(
            float(launch["latitude_deg"]),
            float(launch["longitude_deg"]),
            latitude_deg,
            longitude_deg,
        )
        downrange_error_m = surface_range_m - float(target["surface_range_m"])
        azimuth_error_deg = _angle_error_deg(
            azimuth_deg, float(target["azimuth_deg"])
        )
        crossrange_error_m = float(target["surface_range_m"]) * math.sin(
            math.radians(azimuth_error_deg)
        )
        miss_m = math.hypot(downrange_error_m, crossrange_error_m)
        return {
            "event": "descending_target_altitude_shell_crossing",
            "time_s": time_s,
            "interpolation_fraction": fraction,
            "latitude_deg": latitude_deg,
            "longitude_deg": longitude_deg,
            "altitude_hae_m": target_hae_m,
            "surface_range_m": surface_range_m,
            "azimuth_deg": azimuth_deg,
            "downrange_error_m": downrange_error_m,
            "crossrange_error_m": crossrange_error_m,
            "azimuth_error_deg": azimuth_error_deg,
            "miss_m": miss_m,
            "evaluation_status": "evaluated",
            "apogee_time_s": apogee_time_s,
            "termination_dependency": (
                "descending_crossing_after_apogee"
            ),
        }
    raise ReferenceTrajectoryInvalid(
        "design run did not cross the target-altitude shell while descending"
    )


def _solve_coupled_generated_reference(
    *,
    req: ReferenceTrajectoryGenerateRequest,
    inputs: ReferenceCaseInputs,
    context: Dict[str, Any],
    generated_guidance: GuidanceParams,
    launch_geometry: Dict[str, Any],
    dispatcher: Callable[[RunRequest], RunResponse],
) -> tuple[Dict[str, Any], RunResponse, GuidanceParams]:
    """Solve connected tetac/psic replay with a measured two-axis Jacobian.

    Fixed Choice-3 uses its request-owned gains only to size independent
    physical probes.  The system-default path uses fixed numerical probe
    sizes.  In both cases the accepted update comes from the complete measured
    terminal map, because pitch and bearing both move down-range and
    cross-range on the current plant.
    """

    policy = inputs.generation_policy
    launch_pitch_deg = float(
        launch_geometry["final_launcher_elevation_deg"]
    )
    launch_heading_deg = float(
        launch_geometry["final_launch_heading_deg"]
    )
    target_range_m = float(context["target"]["surface_range_m"])
    if not math.isfinite(target_range_m) or target_range_m <= 0.0:
        raise ReferenceTrajectoryInvalid(
            "coupled terminal replay requires a finite positive target range"
        )
    authored_base_pitch_deg = float(inputs.engagement.teta0_deg)
    pitch_floor_deg = _ADAPTIVE_BASE_PITCH_MIN_DEG
    heading_floor_deg = _ADAPTIVE_AIMING_MIN_DEG
    heading_ceiling_deg = _ADAPTIVE_AIMING_MAX_DEG
    if policy is None:
        tolerance_m = float(req.refinement_tolerance_m)
        max_iterations = int(req.refinement_max_iterations)
        initial_base_pitch_deg = authored_base_pitch_deg
        pitch_ceiling_deg = _ADAPTIVE_BASE_PITCH_MAX_DEG
        pitch_gain: Optional[float] = None
        aiming_gain: Optional[float] = None
    else:
        tolerance_m = min(
            float(policy.acceptance_radius_m),
            float(req.refinement_tolerance_m),
        )
        max_iterations = min(
            int(policy.base_pitch_max_iterations),
            int(req.refinement_max_iterations) * 3,
        )
        initial_base_pitch_deg = float(policy.base_pitch_initial_deg)
        pitch_ceiling_deg = float(policy.base_pitch_ceiling_deg)
    iterations: List[Dict[str, Any]] = []
    best: Optional[
        tuple[
            float,
            Dict[str, Any],
            RunResponse,
            GuidanceParams,
        ]
    ] = None

    if policy is not None:
        range_breaks_m = [
            float(value) for value in policy.base_pitch_range_breaks_m
        ]
        if target_range_m < float(policy.stage1_max_range_m):
            pitch_gain = float(policy.base_pitch_stage1_gain)
        elif target_range_m < range_breaks_m[0]:
            pitch_gain = float(policy.base_pitch_gain_below_1500_km)
        elif target_range_m < range_breaks_m[1]:
            pitch_gain = float(policy.base_pitch_gain_below_1700_km)
        elif target_range_m < range_breaks_m[2]:
            pitch_gain = float(policy.base_pitch_gain_below_1900_km)
        elif target_range_m < range_breaks_m[3]:
            pitch_gain = float(policy.base_pitch_gain_below_2200_km)
        else:
            pitch_gain = float(policy.base_pitch_gain_at_or_above_2200_km)
        aiming_gain = (
            float(policy.launcher_near_aiming_gain)
            if target_range_m
            < float(policy.launcher_near_range_threshold_m)
            else float(policy.launcher_far_aiming_gain)
        )

    def evaluate_candidate(
        base_pitch_deg: float,
        heading_offset_deg: float,
    ) -> Optional[
        tuple[Dict[str, Any], RunResponse, GuidanceParams]
    ]:
        nonlocal best
        if len(iterations) >= max_iterations:
            return None
        resolved_base_pitch_deg = max(
            pitch_floor_deg,
            min(pitch_ceiling_deg, float(base_pitch_deg)),
        )
        resolved_heading_offset_deg = max(
            heading_floor_deg,
            min(heading_ceiling_deg, float(heading_offset_deg)),
        )
        pitch_offset_deg = (
            resolved_base_pitch_deg - authored_base_pitch_deg
        )
        candidate_guidance = _shift_guidance_params(
            generated_guidance,
            pitch_offset_deg=pitch_offset_deg,
            heading_offset_deg=resolved_heading_offset_deg,
        )
        run = dispatcher(
            _design_run_request(
                req=req,
                context=context,
                guidance_params=candidate_guidance,
                launch_pitch_deg=launch_pitch_deg,
                launch_heading_deg=launch_heading_deg,
                duration_s=float(
                    context.get(
                        "generation_horizon_s",
                        _DESIGN_IMPACT_HORIZON_S,
                    )
                ),
                reference_design_phase="generated_table_replay",
                history_min_dt_s=_ITERATIVE_HISTORY_MIN_DT_S,
                direct_open_physics=False,
                launch_mode=inputs.launch_mode,
                integrator=inputs.integrator,
            )
        )
        terminal = _target_altitude_crossing(run, context)
        legacy_acceptance_error_m = max(
            abs(float(terminal["downrange_error_m"])),
            abs(float(terminal["crossrange_error_m"])),
        )
        acceptance_error_m = (
            float(terminal["miss_m"])
            if policy is None
            else legacy_acceptance_error_m
        )
        row = {
            "index": len(iterations),
            "base_pitch_deg": resolved_base_pitch_deg,
            "pitch_table_offset_deg": pitch_offset_deg,
            "heading_table_offset_deg": resolved_heading_offset_deg,
            **terminal,
            "legacy_acceptance_error_m": legacy_acceptance_error_m,
            "acceptance_error_m": acceptance_error_m,
        }
        iterations.append(row)
        if best is None or acceptance_error_m < best[0]:
            best = (acceptance_error_m, row, run, candidate_guidance)
        return row, run, candidate_guidance

    def bounded_probe(
        raw_delta_deg: float,
        *,
        minimum_abs_deg: float,
    ) -> float:
        if abs(raw_delta_deg) >= minimum_abs_deg:
            return max(
                -_ADAPTIVE_MAX_STEP_DEG,
                min(_ADAPTIVE_MAX_STEP_DEG, raw_delta_deg),
            )
        direction = -1.0 if raw_delta_deg < 0.0 else 1.0
        return direction * minimum_abs_deg

    current = evaluate_candidate(
        initial_base_pitch_deg,
        0.0,
    )
    while (
        current is not None
        and best is not None
        and best[0] > tolerance_m
        and len(iterations) < max_iterations
    ):
        center_error_m, center, _center_run, _center_guidance = best
        center_base_pitch_deg = float(center["base_pitch_deg"])
        center_heading_offset_deg = float(
            center["heading_table_offset_deg"]
        )
        center_downrange_m = float(center["downrange_error_m"])
        center_crossrange_m = float(center["crossrange_error_m"])

        if policy is None:
            pitch_probe_delta_deg = min(
                _LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG,
                pitch_ceiling_deg - center_base_pitch_deg,
            )
            if pitch_probe_delta_deg <= _ADAPTIVE_ANGLE_EPS_DEG:
                pitch_probe_delta_deg = -min(
                    _LAUNCH_SEARCH_INITIAL_ELEVATION_STEP_DEG,
                    center_base_pitch_deg - pitch_floor_deg,
                )
            heading_probe_delta_deg = min(
                _LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG,
                heading_ceiling_deg - center_heading_offset_deg,
            )
            if heading_probe_delta_deg <= _ADAPTIVE_ANGLE_EPS_DEG:
                heading_probe_delta_deg = -min(
                    _LAUNCH_SEARCH_INITIAL_AIMING_STEP_DEG,
                    center_heading_offset_deg - heading_floor_deg,
                )
        else:
            assert pitch_gain is not None
            assert aiming_gain is not None
            pitch_probe_delta_deg = bounded_probe(
                -pitch_gain * center_downrange_m / target_range_m,
                minimum_abs_deg=0.05,
            )
            heading_probe_delta_deg = bounded_probe(
                -aiming_gain * center_crossrange_m / target_range_m,
                minimum_abs_deg=0.005,
            )
        pitch_probe = evaluate_candidate(
            center_base_pitch_deg + pitch_probe_delta_deg,
            center_heading_offset_deg,
        )
        if pitch_probe is None or len(iterations) >= max_iterations:
            break
        heading_probe = evaluate_candidate(
            center_base_pitch_deg,
            center_heading_offset_deg + heading_probe_delta_deg,
        )
        if heading_probe is None:
            break

        pitch_row = pitch_probe[0]
        heading_row = heading_probe[0]
        measured_pitch_delta_deg = (
            float(pitch_row["base_pitch_deg"])
            - center_base_pitch_deg
        )
        measured_heading_delta_deg = (
            float(heading_row["heading_table_offset_deg"])
            - center_heading_offset_deg
        )
        jacobian_valid = (
            abs(measured_pitch_delta_deg) > _ADAPTIVE_ANGLE_EPS_DEG
            and abs(measured_heading_delta_deg) > _ADAPTIVE_ANGLE_EPS_DEG
        )
        if jacobian_valid:
            j00 = (
                float(pitch_row["downrange_error_m"])
                - center_downrange_m
            ) / measured_pitch_delta_deg
            j10 = (
                float(pitch_row["crossrange_error_m"])
                - center_crossrange_m
            ) / measured_pitch_delta_deg
            j01 = (
                float(heading_row["downrange_error_m"])
                - center_downrange_m
            ) / measured_heading_delta_deg
            j11 = (
                float(heading_row["crossrange_error_m"])
                - center_crossrange_m
            ) / measured_heading_delta_deg
            determinant = j00 * j11 - j01 * j10
            jacobian_valid = (
                all(
                    math.isfinite(value)
                    for value in (j00, j01, j10, j11, determinant)
                )
                and abs(determinant) > _ADAPTIVE_SLOPE_EPS_M
            )
        else:
            j00 = j01 = j10 = j11 = determinant = math.nan

        attempted_scales: List[float] = []
        improved = False
        pitch_newton_delta_deg = 0.0
        heading_newton_delta_deg = 0.0
        if jacobian_valid:
            pitch_newton_delta_deg = (
                -center_downrange_m * j11
                + j01 * center_crossrange_m
            ) / determinant
            heading_newton_delta_deg = (
                j10 * center_downrange_m
                - j00 * center_crossrange_m
            ) / determinant
            pitch_newton_delta_deg = max(
                -_ADAPTIVE_MAX_STEP_DEG,
                min(_ADAPTIVE_MAX_STEP_DEG, pitch_newton_delta_deg),
            )
            heading_newton_delta_deg = max(
                -_ADAPTIVE_MAX_STEP_DEG,
                min(_ADAPTIVE_MAX_STEP_DEG, heading_newton_delta_deg),
            )
            scale = 1.0
            while len(iterations) < max_iterations:
                attempted_scales.append(scale)
                candidate = evaluate_candidate(
                    center_base_pitch_deg
                    + scale * pitch_newton_delta_deg,
                    center_heading_offset_deg
                    + scale * heading_newton_delta_deg,
                )
                if candidate is None:
                    break
                candidate_error_m = float(
                    candidate[0]["legacy_acceptance_error_m"]
                )
                if (
                    candidate_error_m
                    < center_error_m - _LAUNCH_SEARCH_IMPROVEMENT_EPS_M
                ):
                    current = candidate
                    improved = True
                    break
                scale *= 0.5
                if (
                    abs(scale * pitch_newton_delta_deg)
                    < _LAUNCH_SEARCH_MIN_ELEVATION_STEP_DEG
                    and abs(scale * heading_newton_delta_deg)
                    < _LAUNCH_SEARCH_MIN_AIMING_STEP_DEG
                ):
                    break

        center["coupled_update"] = {
            "method": (
                "system_probes_plus_measured_2x2_jacobian_line_search"
                if policy is None
                else (
                    "request_gain_probes_plus_measured_2x2_jacobian_line_search"
                )
            ),
            "range_m": target_range_m,
            "pitch_gain": pitch_gain,
            "aiming_gain": aiming_gain,
            "pitch_probe_delta_deg": pitch_probe_delta_deg,
            "heading_probe_delta_deg": heading_probe_delta_deg,
            "jacobian_downrange_pitch_m_per_deg": j00,
            "jacobian_downrange_heading_m_per_deg": j01,
            "jacobian_crossrange_pitch_m_per_deg": j10,
            "jacobian_crossrange_heading_m_per_deg": j11,
            "jacobian_determinant": determinant,
            "jacobian_valid": jacobian_valid,
            "newton_pitch_delta_deg": pitch_newton_delta_deg,
            "newton_heading_delta_deg": heading_newton_delta_deg,
            "attempted_line_search_scales": attempted_scales,
            "improved": improved,
        }
        iterations[int(center["index"])]["coupled_update"] = center[
            "coupled_update"
        ]
        if not improved:
            current = (
                best[1],
                best[2],
                best[3],
            )
            if not jacobian_valid:
                break

    if best is None:
        raise ReferenceTrajectoryInvalid(
            "coupled table replay produced no physical candidate"
        )
    _best_error_m, _best_row, _best_candidate_run, best_guidance = best
    best_run = dispatcher(
        _design_run_request(
            req=req,
            context=context,
            guidance_params=best_guidance,
            launch_pitch_deg=launch_pitch_deg,
            launch_heading_deg=launch_heading_deg,
            duration_s=float(
                context.get(
                    "generation_horizon_s",
                    _DESIGN_IMPACT_HORIZON_S,
                )
            ),
            reference_design_phase="generated_table_replay",
            history_min_dt_s=_POSITION_SAMPLE_PERIOD_S,
            direct_open_physics=False,
            launch_mode=inputs.launch_mode,
            integrator=inputs.integrator,
        )
    )
    best_terminal = _target_altitude_crossing(best_run, context)
    best_legacy_acceptance_error_m = max(
        abs(float(best_terminal["downrange_error_m"])),
        abs(float(best_terminal["crossrange_error_m"])),
    )
    best_acceptance_error_m = (
        float(best_terminal["miss_m"])
        if policy is None
        else best_legacy_acceptance_error_m
    )
    return (
        {
            "status": (
                "converged"
                if best_acceptance_error_m <= tolerance_m
                else "not_converged"
            ),
            "algorithm": (
                "adaptive_connected_table_replay_solve"
                if policy is None
                else "fixed_choice3_v1_connected_table_replay_solve"
            ),
            "update_law": (
                "system numerical probe sizes plus a measured 2x2 terminal-"
                "residual Jacobian and bounded deterministic line search"
                if policy is None
                else (
                    "request-owned fixed pitch/aiming gains size independent "
                    "physical probes; a measured 2x2 terminal-residual "
                    "Jacobian and bounded deterministic line search close "
                    "both axes"
                )
            ),
            "acceptance_metric": (
                "euclidean_terminal_miss_m"
                if policy is None
                else "max_abs_downrange_crossrange_error_m"
            ),
            "acceptance_radius_m": tolerance_m,
            "acceptance_causal_role": "evaluation_threshold",
            "iterations": iterations,
            "best_terminal_event": best_terminal,
            "final_miss_m": float(best_terminal["miss_m"]),
            "final_legacy_acceptance_error_m": (
                best_legacy_acceptance_error_m
            ),
            "authored_base_pitch_deg": authored_base_pitch_deg,
            "final_base_pitch_deg": (
                authored_base_pitch_deg
                + float(best_guidance.pitch_program_schedule_deg[0])
                - float(generated_guidance.pitch_program_schedule_deg[0])
            ),
            "final_pitch_table_offset_deg": (
                float(best_guidance.pitch_program_schedule_deg[0])
                - float(generated_guidance.pitch_program_schedule_deg[0])
            ),
            "final_heading_offset_deg": (
                float(
                    best_guidance.pitch_program_bearing_schedule_deg[0]
                )
                - float(
                    generated_guidance.pitch_program_bearing_schedule_deg[0]
                )
            ),
            "guidance_input_source": (
                "modern_authored_guidance_with_coupled_pitch_bearing_refinement"
            ),
            "max_iterations": max_iterations,
            "requested_max_iterations": int(req.refinement_max_iterations),
            "generator_settings": (
                None if policy is None else policy.model_dump(mode="json")
            ),
        },
        best_run,
        best_guidance,
    )


def _solve_generated_reference(
    *,
    req: ReferenceTrajectoryGenerateRequest,
    inputs: ReferenceCaseInputs,
    context: Dict[str, Any],
    generated_guidance: GuidanceParams,
    launch_geometry: Dict[str, Any],
    dispatcher: Callable[[RunRequest], RunResponse],
    coupled_terminal_solve: bool = False,
) -> tuple[Dict[str, Any], RunResponse, GuidanceParams]:
    """Replay fixed tables and solve the terminal Teta0 offset.

    The historical ``Guidance_parameter`` entry point solved Teta0 only.
    The optional coupled solver is retained as an explicitly selected
    modernized study method; it is not the fixed Choice-3 generation contract.
    """

    if coupled_terminal_solve:
        return _solve_coupled_generated_reference(
            req=req,
            inputs=inputs,
            context=context,
            generated_guidance=generated_guidance,
            launch_geometry=launch_geometry,
            dispatcher=dispatcher,
        )

    launch_pitch_deg = float(launch_geometry["final_launcher_elevation_deg"])
    launch_heading_deg = float(launch_geometry["final_launch_heading_deg"])
    target_range_m = float(context["target"]["surface_range_m"])
    # The table was authored at the current coupled-iteration Teta0. The
    # refinement shifts that newly generated table; it never reads the saved
    # final Teta0 from the legacy oracle.
    authored_base_pitch_deg = float(inputs.engagement.teta0_deg)
    policy = inputs.generation_policy
    adaptive = policy is None
    # Choice 3 always solves Teta0 from its declared seed after authoring the
    # new tetac/psic/zm tables.  A saved case is an oracle only; feeding its
    # Teta0 or guidance table back into this run would make the comparison
    # circular and would no longer be generation from scratch.
    if adaptive:
        # Bootstrap from the current coupled-iteration value and solve by
        # secant against the active plant. This value originated from the
        # system midpoint or the preceding modern iteration.
        base_pitch_deg = authored_base_pitch_deg
        base_pitch_ceiling_deg = _ADAPTIVE_BASE_PITCH_MAX_DEG
        base_pitch_floor_deg = _ADAPTIVE_BASE_PITCH_MIN_DEG
        tolerance_m = float(req.refinement_tolerance_m)
        max_iterations = int(req.refinement_max_iterations)
    else:
        base_pitch_deg = float(policy.base_pitch_initial_deg)
        base_pitch_ceiling_deg = float(policy.base_pitch_ceiling_deg)
        base_pitch_floor_deg = _ADAPTIVE_BASE_PITCH_MIN_DEG
        tolerance_m = min(
            float(policy.acceptance_radius_m), float(req.refinement_tolerance_m)
        )
        max_iterations = min(
            int(policy.base_pitch_max_iterations),
            int(req.refinement_max_iterations) * 3,
        )
    iterations: List[Dict[str, Any]] = []
    best: Optional[tuple[float, RunResponse, GuidanceParams, Dict[str, Any]]] = None
    adaptive_history: List[Tuple[float, float]] = []

    for index in range(max_iterations):
        if base_pitch_deg >= base_pitch_ceiling_deg:
            break
        pitch_offset_deg = base_pitch_deg - authored_base_pitch_deg
        candidate_guidance = _shift_guidance_params(
            generated_guidance,
            pitch_offset_deg=pitch_offset_deg,
            heading_offset_deg=0.0,
        )
        run = dispatcher(
            _design_run_request(
                req=req,
                context=context,
                guidance_params=candidate_guidance,
                launch_pitch_deg=launch_pitch_deg,
                launch_heading_deg=launch_heading_deg,
                duration_s=float(
                    context.get(
                        "generation_horizon_s",
                        _DESIGN_IMPACT_HORIZON_S,
                    )
                ),
                reference_design_phase="generated_table_replay",
                history_min_dt_s=_ITERATIVE_HISTORY_MIN_DT_S,
                # Pass 3 is the table replay: unlike the open-plant authoring
                # pass, its path must be caused by the newly generated
                # tetac/psic schedule.  The caller supplies the isolated
                # ideal-guidance design dispatcher so controller/allocation
                # tracking error does not contaminate trajectory generation.
                direct_open_physics=False,
                launch_mode=inputs.launch_mode,
                integrator=inputs.integrator,
            )
        )
        terminal = _target_altitude_crossing(run, context)
        row = {
            "index": index,
            "base_pitch_deg": base_pitch_deg,
            "pitch_table_offset_deg": pitch_offset_deg,
            "heading_table_offset_deg": 0.0,
            **terminal,
        }
        # Guidance_parameter() solves only rmf[0]-rtf[0].  Launcher aiming
        # was already solved in the preceding Choice-3 geometry loop.
        row["legacy_acceptance_error_m"] = abs(
            float(terminal["downrange_error_m"])
        )
        iterations.append(row)
        if best is None or row["legacy_acceptance_error_m"] < best[0]:
            best = (
                row["legacy_acceptance_error_m"],
                run,
                candidate_guidance,
                terminal,
            )
        if row["legacy_acceptance_error_m"] <= tolerance_m:
            break

        if adaptive:
            # Secant: measure d(downrange_error)/d(base_pitch) from this
            # vehicle's own runs -- no per-vehicle gain, no range banding.
            adaptive_history.append(
                (base_pitch_deg, float(terminal["downrange_error_m"]))
            )
            base_pitch_deg = _adaptive_secant_next_deg(
                adaptive_history,
                floor_deg=base_pitch_floor_deg,
                ceiling_deg=base_pitch_ceiling_deg,
            )
            continue

        range_breaks_m = [float(value) for value in policy.base_pitch_range_breaks_m]
        if target_range_m < float(policy.stage1_max_range_m):
            pitch_gain = float(policy.base_pitch_stage1_gain)
        elif target_range_m < range_breaks_m[0]:
            pitch_gain = float(policy.base_pitch_gain_below_1500_km)
        elif target_range_m < range_breaks_m[1]:
            pitch_gain = float(policy.base_pitch_gain_below_1700_km)
        elif target_range_m < range_breaks_m[2]:
            pitch_gain = float(policy.base_pitch_gain_below_1900_km)
        elif target_range_m < range_breaks_m[3]:
            pitch_gain = float(policy.base_pitch_gain_below_2200_km)
        else:
            pitch_gain = float(policy.base_pitch_gain_at_or_above_2200_km)
        base_pitch_deg += (
            -pitch_gain
            * float(terminal["downrange_error_m"])
            / target_range_m
        )

    if best is None:
        raise ReferenceTrajectoryInvalid(
            "base-angle solve produced no candidate before its policy ceiling"
        )
    best_acceptance_error_m, _best_iteration_run, best_guidance, _best_terminal = best
    selected_guidance = best_guidance
    final_candidate_source = "lowest_measured_error"
    if not adaptive:
        # Guidance_parameter does not retain a best-so-far candidate.  When
        # candidate 100 misses, it still applies the proportional update once
        # more; the following position.dat replay consumes that post-update
        # Teta0 even though no 101st refinement candidate is evaluated.
        if (
            len(iterations) >= max_iterations
            and iterations
            and float(iterations[-1]["legacy_acceptance_error_m"])
            > tolerance_m
        ):
            selected_guidance = _shift_guidance_params(
                generated_guidance,
                pitch_offset_deg=(
                    base_pitch_deg - authored_base_pitch_deg
                ),
                heading_offset_deg=0.0,
            )
            final_candidate_source = "post_iteration_limit_update"
        else:
            selected_guidance = candidate_guidance
            final_candidate_source = "last_evaluated_legacy_candidate"
    # Match the old workflow: Guidance_parameter iterates without writing the
    # detailed position table, then one final f_flag=2 simulate() realizes the
    # selected solution. Candidate runs above use a 1 s DTO cadence plus the
    # forced terminal row; this single replay restores the 0.08 s grid needed
    # by position.dat/reference-path authoring.
    best_run = dispatcher(
        _design_run_request(
            req=req,
            context=context,
            guidance_params=selected_guidance,
            launch_pitch_deg=launch_pitch_deg,
            launch_heading_deg=launch_heading_deg,
            duration_s=float(
                context.get(
                    "generation_horizon_s",
                    _DESIGN_IMPACT_HORIZON_S,
                )
            ),
            reference_design_phase="generated_table_replay",
            history_min_dt_s=_POSITION_SAMPLE_PERIOD_S,
            direct_open_physics=False,
            launch_mode=inputs.launch_mode,
            integrator=inputs.integrator,
        )
    )
    best_terminal = _target_altitude_crossing(best_run, context)
    best_acceptance_error_m = abs(
        float(best_terminal["downrange_error_m"])
    )
    converged = best_acceptance_error_m <= tolerance_m
    if converged:
        termination_reason = "acceptance_reached"
    elif len(iterations) >= max_iterations:
        termination_reason = "max_iterations_reached"
    elif base_pitch_deg >= base_pitch_ceiling_deg:
        termination_reason = "base_pitch_ceiling_reached"
    else:
        termination_reason = "search_stopped"
    # Recovered Guidance_parameter evaluates at most 150 candidates and its
    # post-loop failure branch checks the same cnt >= 150 boundary.  Preserve
    # the final finite candidate for diagnostic provenance, but expose the
    # non-convergence so operational acceptance remains failed/amber instead
    # of silently green.
    path_authoring_eligible = converged or (
        not adaptive
        and termination_reason == "max_iterations_reached"
        and len(iterations) == max_iterations
        and all(
            math.isfinite(float(value))
            for value in (
                best_acceptance_error_m,
                best_terminal["miss_m"],
                best_terminal["downrange_error_m"],
                best_terminal["crossrange_error_m"],
            )
        )
    )
    return (
        {
            "status": "converged" if converged else "not_converged",
            "termination_reason": termination_reason,
            "path_authoring_eligible": path_authoring_eligible,
            "algorithm": (
                "adaptive_secant_base_angle_solve"
                if adaptive
                else "legacy_teta0_base_angle_replay_solve"
            ),
            "update_law": (
                "measured secant d(miss)/d(base_pitch) (per-vehicle-free)"
                if adaptive
                else (
                    "M273N.CPP::Guidance_parameter proportional "
                    "Range-normalized update"
                )
            ),
            "acceptance_metric": "abs_downrange_error_m",
            "acceptance_radius_m": tolerance_m,
            "acceptance_causal_role": "evaluation_threshold",
            "iterations": iterations,
            "best_terminal_event": best_terminal,
            "final_miss_m": float(best_terminal["miss_m"]),
            "final_legacy_acceptance_error_m": best_acceptance_error_m,
            "authored_base_pitch_deg": authored_base_pitch_deg,
            "final_base_pitch_deg": (
                authored_base_pitch_deg
                + float(selected_guidance.pitch_program_schedule_deg[0])
                - float(generated_guidance.pitch_program_schedule_deg[0])
            ),
            "final_pitch_table_offset_deg": (
                float(selected_guidance.pitch_program_schedule_deg[0])
                - float(generated_guidance.pitch_program_schedule_deg[0])
            ),
            "final_heading_offset_deg": float(
                selected_guidance.pitch_program_bearing_schedule_deg[0]
                - generated_guidance.pitch_program_bearing_schedule_deg[0]
            ),
            "final_candidate_source": final_candidate_source,
            "guidance_input_source": "modern_authored_guidance_with_refined_teta0",
            "max_iterations": max_iterations,
            "requested_max_iterations": int(req.refinement_max_iterations),
            "generator_settings": (
                None if adaptive else policy.model_dump(mode="json")
            ),
        },
        best_run,
        selected_guidance,
    )


def _require_converged_base_angle_refinement(
    solution: Dict[str, Any],
) -> None:
    """Enforce the fixed Choice-3 Guidance_parameter handoff when selected."""

    if solution.get("status") == "converged":
        return
    iterations = solution.get("iterations")
    max_iterations = solution.get("max_iterations")
    if (
        solution.get("algorithm") == "legacy_teta0_base_angle_replay_solve"
        and solution.get("termination_reason") == "max_iterations_reached"
        and solution.get("path_authoring_eligible") is True
        and isinstance(iterations, list)
        and isinstance(max_iterations, int)
        and max_iterations > 0
        and len(iterations) == max_iterations
    ):
        return
    iteration_count = len(iterations) if isinstance(iterations, list) else 0
    raise ReferenceTrajectoryInvalid(
        "reference Teta0 replay solve did not converge; refusing to "
        "publish a generated reference path "
        f"(acceptance error={solution.get('final_legacy_acceptance_error_m')!r} "
        f"m, tolerance={solution.get('acceptance_radius_m')!r} m, "
        f"iterations={iteration_count})"
    )


def _generated_position_samples(
    run: RunResponse,
    context: Dict[str, Any],
    *,
    first_sample_s: float = _POSITION_SAMPLE_FIRST_S,
    sample_count: int = _POSITION_SAMPLE_COUNT,
    sample_times_s: Optional[List[float]] = None,
) -> List[Dict[str, float]]:
    """Sample the run in the legacy launch/firing frame.

    ``position.dat`` stores ``rmf[0]`` (downrange along firing azimuth) and
    ``rmf[1]`` (up from the launch origin).  They are not geodesic surface
    range and absolute MSL altitude.  Modern ``pos_ned`` is already
    launch-referenced, so only the horizontal firing-axis projection is
    required here.

    ``sample_times_s`` is the operational path contract and covers the realized
    launch-to-terminal interval. ``first_sample_s`` / ``sample_count`` remain
    solely for the explicit historical-comparison path.
    """

    firing_azimuth_rad = math.radians(float(context["target"]["azimuth_deg"]))
    cos_azimuth = math.cos(firing_azimuth_rad)
    sin_azimuth = math.sin(firing_azimuth_rad)
    rows: List[Dict[str, float]] = []
    resolved_times = (
        [float(value) for value in sample_times_s]
        if sample_times_s is not None
        else [
            first_sample_s + i * _POSITION_SAMPLE_PERIOD_S
            for i in range(sample_count)
        ]
    )
    if (
        len(resolved_times) < 2
        or any(not math.isfinite(value) for value in resolved_times)
        or any(
            right <= left
            for left, right in zip(resolved_times, resolved_times[1:])
        )
    ):
        raise ReferenceTrajectoryInvalid(
            "reference path sample times must contain at least two finite, "
            "strictly increasing values"
        )
    for time_s in resolved_times:
        north_m = _sample_snapshot_component(run, time_s, "pos_ned", 0)
        east_m = _sample_snapshot_component(run, time_s, "pos_ned", 1)
        down_m = _sample_snapshot_component(run, time_s, "pos_ned", 2)
        vn_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 0)
        ve_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 1)
        vd_m_s = _sample_snapshot_component(run, time_s, "vel_ned", 2)
        quat = [
            _sample_snapshot_component(run, time_s, "quat", component)
            for component in range(4)
        ]
        quat_norm = math.sqrt(sum(component * component for component in quat))
        if quat_norm <= 1.0e-12:
            raise ReferenceTrajectoryInvalid(
                f"run history contains a zero-norm quaternion at {time_s:.3f}s"
            )
        quat = [component / quat_norm for component in quat]

        downrange_m = north_m * cos_azimuth + east_m * sin_azimuth
        crossrange_m = -north_m * sin_azimuth + east_m * cos_azimuth
        downrange_speed_m_s = vn_m_s * cos_azimuth + ve_m_s * sin_azimuth
        crossrange_speed_m_s = -vn_m_s * sin_azimuth + ve_m_s * cos_azimuth
        horizontal_speed_m_s = math.hypot(vn_m_s, ve_m_s)
        vertical_up_speed_m_s = -vd_m_s
        rows.append(
            {
                "time_s": time_s,
                # Compatibility channel used by the existing legacy-position
                # parity calculation. It is downrange in the firing frame,
                # not geodesic surface range.
                "horizontal_range_m": downrange_m,
                "altitude_m": -down_m,
                "speed_m_s": math.hypot(downrange_speed_m_s, vd_m_s),
                # Formal mission-reference plot channels. Every value is
                # derived from the same physical SnapshotOut sample; no
                # telemetry-only field is fabricated to fill a chart.
                "north_m": north_m,
                "east_m": east_m,
                "down_m": down_m,
                "downrange_m": downrange_m,
                "crossrange_m": crossrange_m,
                "velocity_north_m_s": vn_m_s,
                "velocity_east_m_s": ve_m_s,
                "velocity_down_m_s": vd_m_s,
                "downrange_speed_m_s": downrange_speed_m_s,
                "crossrange_speed_m_s": crossrange_speed_m_s,
                "vertical_up_speed_m_s": vertical_up_speed_m_s,
                "total_speed_m_s": math.sqrt(
                    vn_m_s * vn_m_s + ve_m_s * ve_m_s + vd_m_s * vd_m_s
                ),
                "flight_path_angle_deg": math.degrees(
                    math.atan2(vertical_up_speed_m_s, horizontal_speed_m_s)
                ),
                "body_pitch_deg": math.degrees(_quat_pitch_rad(quat)),
                "body_heading_deg": _quat_heading_deg(quat),
            }
        )
    return rows


def _generated_guidance_event(
    run: RunResponse,
    context: Dict[str, Any],
    burnout: Dict[str, float],
    terminal: Dict[str, Any],
    policy: Optional[ReferenceGenerationPolicy],
) -> Dict[str, float]:
    """Generate the guidance linearization record from this run.

    The old tool records its finite-difference ballistic parameters 35 s after
    the stage transition.  The modern record derives the same four semantic
    channels from the realized state and labels the approximation explicitly;
    it is compared against the oracle and cannot pass silently.

    In the offline adaptive-comparison path, the fixed 35 s delay may overshoot
    a short-range vehicle's entire flight, so the sample is taken at the
    burnout->terminal midpoint. Operational Raj generation always receives the
    request-owned delay through its internal policy adapter.
    """

    burn_end_s = float(burnout["propulsion_burn_end_time_s"])
    if policy is not None:
        event_time_s = burn_end_s + float(policy.linearization_delay_from_burn_s)
    else:
        event_time_s = burn_end_s + 0.5 * max(
            0.0, float(terminal["time_s"]) - burn_end_s
        )
    vn_m_s = _sample_snapshot_component(run, event_time_s, "vel_ned", 0)
    ve_m_s = _sample_snapshot_component(run, event_time_s, "vel_ned", 1)
    vd_m_s = _sample_snapshot_component(run, event_time_s, "vel_ned", 2)
    horizontal_speed_m_s = math.hypot(vn_m_s, ve_m_s)
    speed_m_s = math.sqrt(horizontal_speed_m_s ** 2 + vd_m_s ** 2)
    flight_path_angle_rad = math.atan2(-vd_m_s, horizontal_speed_m_s)
    remaining_time_s = max(0.0, float(terminal["time_s"]) - event_time_s)
    target_range_m = float(context["target"]["surface_range_m"])
    return {
        "time_s": event_time_s,
        "position_sensitivity_x": math.cos(flight_path_angle_rad),
        "position_sensitivity_y": math.sin(flight_path_angle_rad),
        "speed_sensitivity_s": remaining_time_s * max(0.0, math.cos(flight_path_angle_rad)),
        "flight_path_angle_sensitivity_m": (
            speed_m_s * remaining_time_s / max(target_range_m, 1.0)
        ),
    }


_PARITY_LIMITS = {
    "impact_m": 100.0,
    "pitch_rmse_deg": 0.25,
    "bearing_rmse_deg": 0.10,
    "lateral_position_rmse_m": 100.0,
    "path_range_rmse_m": 100.0,
    "path_altitude_rmse_m": 100.0,
    "path_speed_rmse_m_s": 5.0,
    "burnout_time_abs_s": 0.10,
    "burnout_speed_abs_m_s": 5.0,
    "burnout_body_pitch_abs_rad": 0.01,
    # guidance.dat is a control-design artifact, not decorative telemetry.
    # The source file is written at 0.01 s resolution with six decimals; keep
    # its five channels in the blocking gate so a matching path cannot hide a
    # wrong linearization used later by guidance/control synthesis.
    "guidance_time_abs_s": 0.01,
    "guidance_position_x_abs": 1.0e-3,
    "guidance_position_y_abs": 1.0e-3,
    "guidance_speed_sensitivity_abs_s": 0.10,
    "guidance_flight_path_sensitivity_abs_m": 0.10,
}

_INDEPENDENT_REFERENCE_LIMITS = {
    "time_max_abs_s": 0.0,
    "tetac_rmse_deg": 0.25,
    "psic_rmse_deg": 0.10,
    "zm_position_rmse_m": 100.0,
    "zm_velocity_rmse_m_s": 5.0,
}


def _evaluate_parity_acceptance(
    metrics: Dict[str, float],
    limits: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Evaluate an explicitly requested offline comparison report."""

    effective_limits = dict(_PARITY_LIMITS if limits is None else limits)
    checks: List[Dict[str, Any]] = []
    for metric, limit in effective_limits.items():
        value = metrics.get(metric)
        evaluated = value is not None and math.isfinite(float(value))
        passed = evaluated and abs(float(value)) <= float(limit)
        checks.append(
            {
                "metric": metric,
                "value": value,
                "limit": float(limit),
                "evaluation_status": "evaluated" if evaluated else "not_evaluable",
                "passed": passed,
            }
        )
    overall = all(bool(check["passed"]) for check in checks)
    return {
        "status": "passed" if overall else "failed",
        "overall_pass": overall,
        "display_tone": "green" if overall else "amber",
        "checks": checks,
        "policy": "all_limits_must_pass_no_green_on_partial_match",
    }


def _authoring_run_authority_and_events(
    run: RunResponse,
    *,
    ideal_guidance_replay: bool = False,
) -> Dict[str, Any]:
    """Prove a reference-authoring run has no actuator authority.

    ``m_flag`` is a legacy program variable and does not exist on the modern
    wire. Aim=2 uses direct open physics. The final replay uses the isolated
    ideal-guidance path so tetac/psic cause the realized trajectory while
    controller/allocation tracking errors remain outside the generator. Both
    modes must retain exactly zero fin authority.
    """

    history = list(run.history or [])
    if not history:
        raise ReferenceTrajectoryInvalid(
            "Aim=2 authority proof requires non-empty plant history"
        )

    max_history_fin_abs = 0.0
    history_fin_values = 0
    phase_events: List[Dict[str, Any]] = []
    stage_events: List[Dict[str, Any]] = []
    previous_phase: Optional[int] = None
    previous_stage: Optional[int] = None
    previous_time_s: Optional[float] = None
    for index, sample in enumerate(history):
        time_s = float(sample.t)
        if previous_time_s is not None and time_s < previous_time_s:
            raise ReferenceTrajectoryInvalid(
                "Aim=2 plant history time is not monotonic"
            )
        previous_time_s = time_s
        fins = [float(value) for value in sample.fin_deflections]
        if len(fins) != 4 or not all(math.isfinite(value) for value in fins):
            raise ReferenceTrajectoryInvalid(
                "Aim=2 history must expose four finite actual fin states"
            )
        history_fin_values += len(fins)
        max_history_fin_abs = max(
            max_history_fin_abs,
            max(abs(value) for value in fins),
        )
        phase = int(sample.flight_phase)
        if previous_phase is None or phase != previous_phase:
            phase_events.append(
                {
                    "history_index": index,
                    "time_s": time_s,
                    "from": previous_phase,
                    "to": phase,
                }
            )
            previous_phase = phase
        stage = int(sample.current_stage)
        if previous_stage is None or stage != previous_stage:
            stage_events.append(
                {
                    "history_index": index,
                    "time_s": time_s,
                    "from": previous_stage,
                    "to": stage,
                    "separation_flag": bool(sample.stage_separation_event),
                }
            )
            previous_stage = stage
        elif bool(sample.stage_separation_event):
            stage_events.append(
                {
                    "history_index": index,
                    "time_s": time_s,
                    "from": stage,
                    "to": stage,
                    "separation_flag": True,
                }
            )

    trace = list(run.gnc_trace or [])
    if trace and not ideal_guidance_replay:
        raise ReferenceTrajectoryInvalid(
            "Aim=2 authoring unexpectedly constructed a GNC/controller path"
        )

    command_values = [
        float(value)
        for sample in trace
        for value in sample.actuator.fin_cmd
    ]
    trace_actual_values = [
        float(value)
        for sample in trace
        for value in sample.actual.fin_deflections
    ]
    max_commanded_fin_abs = max(
        (abs(value) for value in command_values),
        default=0.0,
    )
    max_trace_actual_fin_abs = max(
        (abs(value) for value in trace_actual_values),
        default=0.0,
    )
    zero_pass = (
        max_history_fin_abs == 0.0
        and max_commanded_fin_abs == 0.0
        and max_trace_actual_fin_abs == 0.0
    )
    if not zero_pass:
        raise ReferenceTrajectoryInvalid(
            "reference generation actuator-isolation contract was violated: "
            "a non-zero actual servo/fin state or commanded fin state was "
            "observed"
        )

    execution_mode = (
        "ideal_guidance_reference_replay"
        if ideal_guidance_replay
        else "direct_open_physics"
    )
    return {
        "status": "passed",
        "overall_pass": True,
        "legacy_m_flag_equivalent": 2 if ideal_guidance_replay else 0,
        "command_path": {
            "execution_mode": execution_mode,
            "navigation_backend": "truth" if ideal_guidance_replay else None,
            "guidance_backend": (
                "pitch-program" if ideal_guidance_replay else None
            ),
            "control_backend": (
                "bypassed_by_ideal_guidance_tracking"
                if ideal_guidance_replay
                else None
            ),
            "allocation_backend": (
                "bypassed_by_ideal_guidance_tracking"
                if ideal_guidance_replay
                else None
            ),
            "direct_open_physics": not ideal_guidance_replay,
            "semantic_contract": (
                (
                    "generated tetac/psic are realized exactly by the "
                    "design-only ideal-guidance path; controller and allocator "
                    "remain bypassed with zero fin authority"
                )
                if ideal_guidance_replay
                else (
                    "no GNC/controller/allocator object is constructed; the "
                    "physical simulator advances with zero actual fin states"
                )
            ),
        },
        "observations": {
            "history_samples": len(history),
            "history_fin_values": history_fin_values,
            "max_history_actual_fin_abs_rad": max_history_fin_abs,
            "gnc_trace_samples": len(trace),
            "command_values": len(command_values),
            "max_commanded_fin_abs_rad": max_commanded_fin_abs,
            "trace_actual_values": len(trace_actual_values),
            "max_trace_actual_fin_abs_rad": max_trace_actual_fin_abs,
            "command_observability": (
                (
                    "ideal_guidance_trace_plus_zero_actuator_history"
                    if ideal_guidance_replay
                    else (
                        "controller_absent_direct_open_physics_plus_actual_history"
                    )
                )
            ),
        },
        "events": {
            "history_time_monotonic": True,
            "phase_transitions": phase_events,
            "stage_and_separation_events": stage_events,
            "impact_event": run.impact_event.model_dump(mode="json"),
            "timing_acceptance": {
                "evaluation_status": "not_evaluable",
                "passed": False,
                "reason": (
                    "the frozen Aim=2 oracle has no qualified per-event "
                    "timing budgets; observed ordering is retained as evidence"
                ),
            },
        },
    }


def _has_complete_old_aim2_oracle(
    ref: ReferenceTrajectoryResponse,
) -> bool:
    """Recognise raw old ``tetac/psic/zm`` evidence, not modern projections."""

    required = ("tetac.dat", "psic.dat", "zm.dat")
    source_files = ref.source.source_files
    present = [name in source_files for name in required]
    if not any(present):
        return False
    if not all(present):
        raise ReferenceTrajectoryInvalid(
            "old Aim=2 oracle provenance is partial; tetac.dat, psic.dat and "
            "zm.dat must be present together"
        )
    authored_rows = [int(source_files[name].rows) for name in required]
    if authored_rows != [_ATTITUDE_SAMPLE_COUNT] * len(required):
        raise ReferenceTrajectoryInvalid(
            "old Aim=2 oracle provenance must declare exactly "
            f"{_ATTITUDE_SAMPLE_COUNT} rows in tetac.dat/psic.dat/zm.dat; "
            f"got {dict(zip(required, authored_rows))}"
        )
    if (
        len(ref.legacy_reference.attitude_schedule) != _ATTITUDE_SAMPLE_COUNT
        or len(ref.legacy_reference.zm_samples) != _ATTITUDE_SAMPLE_COUNT
    ):
        raise ReferenceTrajectoryInvalid(
            "old Aim=2 oracle arrays disagree with their source-file row counts"
        )
    return True


def _independent_reference_parity(
    *,
    ref: ReferenceTrajectoryResponse,
    launch_geometry: Dict[str, Any],
    table_generation: Dict[str, Any],
    firing_azimuth_deg: float,
) -> Dict[str, Any]:
    """Compare only target→launch and the open-loop Aim=2 table outputs."""

    schedule = list(table_generation["pitch_schedule"])
    lateral = list(table_generation["lateral_reference"])
    legacy_schedule = list(ref.legacy_reference.attitude_schedule)
    legacy_lateral = list(ref.legacy_reference.zm_samples)

    expected_samples = _ATTITUDE_SAMPLE_COUNT
    lengths = {
        "candidate_attitude": len(schedule),
        "oracle_attitude": len(legacy_schedule),
        "candidate_lateral": len(lateral),
        "oracle_lateral": len(legacy_lateral),
    }
    oracle_available = _has_complete_old_aim2_oracle(ref)
    oracle_absent = not oracle_available
    if oracle_available and (
        lengths["candidate_attitude"] != expected_samples
        or lengths["candidate_lateral"] != expected_samples
    ):
        raise ReferenceTrajectoryInvalid(
            "independent Raj reference generation requires exactly "
            f"{expected_samples} candidate rows in tetac/psic/zm; got {lengths}"
        )
    if oracle_absent and (
        lengths["candidate_attitude"] <= 0
        or lengths["candidate_attitude"] != lengths["candidate_lateral"]
    ):
        raise ReferenceTrajectoryInvalid(
            "oracle-free independent reference generation requires a non-empty "
            f"equal-length attitude/lateral table; got {lengths}"
        )
    launch_converged = launch_geometry.get("status") == "converged"
    if oracle_absent:
        return {
            "mode": "independent_target_to_launch_and_aim2_tables_only",
            "sample_contract": {
                "expected_samples": lengths["candidate_attitude"],
                "lengths": lengths,
                "time_grid_exact": None,
                "serialized_decimals": 3,
            },
            "launch_solution": {
                "status": launch_geometry.get("status"),
                "converged": launch_converged,
                "terminal_legacy_acceptance_error_m": launch_geometry.get(
                    "final_legacy_acceptance_error_m"
                ),
            },
            "metrics": {},
            "engineering_acceptance": {
                "status": "not_evaluable",
                "overall_pass": False,
                "display_tone": "amber",
                "checks": [],
                "policy": "no saved old-system tetac/psic/zm oracle for this case",
            },
            "exact_acceptance": {
                "status": "not_evaluable",
                "overall_pass": False,
                "tables_byte_value_exact_after_serialization": False,
                "launch_solution_converged": launch_converged,
                "first_difference": None,
                "policy": "exact parity requires a saved old-system oracle",
            },
            "excluded_from_verdict": [
                "Teta0 closed-loop refinement",
                "position.dat",
                "BurnOutVelocity.dat",
                "guidance.dat",
                "PID/PilotGain/AutoPilot",
                "fin and servo actuation",
            ],
        }

    time_errors_s: List[float] = []
    tetac_errors_deg: List[float] = []
    psic_errors_deg: List[float] = []
    zm_position_errors_m: List[float] = []
    zm_velocity_errors_m_s: List[float] = []
    first_exact_difference: Optional[Dict[str, Any]] = None

    for index in range(expected_samples):
        candidate_attitude = schedule[index]
        oracle_attitude = legacy_schedule[index]
        candidate_lateral = lateral[index]
        oracle_lateral = legacy_lateral[index]
        candidate_time_s = float(candidate_attitude["time_s"])
        oracle_time_s = float(oracle_attitude.time_s)
        values = {
            "time_s": candidate_time_s - oracle_time_s,
            "tetac_deg": (
                float(candidate_attitude["legacy_pitch_state_deg"])
                - float(oracle_attitude.legacy_y19_deg)
            ),
            "psic_deg": (
                float(candidate_attitude["legacy_relative_heading_deg"])
                - _legacy_serialized_three_decimals(
                    _angle_error_deg(
                        firing_azimuth_deg,
                        float(oracle_attitude.bearing_deg),
                    )
                )
            ),
            "zm_position_m": (
                float(candidate_lateral["lateral_position_m"])
                - float(oracle_lateral.zm_col2)
            ),
            "zm_velocity_m_s": (
                float(candidate_lateral["lateral_velocity_m_s"])
                - float(oracle_lateral.zm_col3)
            ),
        }
        time_errors_s.append(values["time_s"])
        tetac_errors_deg.append(values["tetac_deg"])
        psic_errors_deg.append(values["psic_deg"])
        zm_position_errors_m.append(values["zm_position_m"])
        zm_velocity_errors_m_s.append(values["zm_velocity_m_s"])
        if first_exact_difference is None and any(
            value != 0.0 for value in values.values()
        ):
            first_exact_difference = {
                "index": index,
                "time_s": candidate_time_s,
                "deltas": values,
            }

    metrics = {
        "tetac_rmse_deg": _rms(tetac_errors_deg),
        "tetac_max_abs_deg": max(abs(value) for value in tetac_errors_deg),
        "psic_rmse_deg": _rms(psic_errors_deg),
        "psic_max_abs_deg": max(abs(value) for value in psic_errors_deg),
        "zm_position_rmse_m": _rms(zm_position_errors_m),
        "zm_position_max_abs_m": max(
            abs(value) for value in zm_position_errors_m
        ),
        "zm_velocity_rmse_m_s": _rms(zm_velocity_errors_m_s),
        "zm_velocity_max_abs_m_s": max(
            abs(value) for value in zm_velocity_errors_m_s
        ),
        "time_max_abs_s": max(abs(value) for value in time_errors_s),
    }
    # J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, §4.3) — the comparator consumes
    # the SEALED docs/system/FRG_PARITY_LIMITS.yaml as the single authority; a
    # missing file or any drift from the in-code declaration fails closed
    # (Rule #13/#67) instead of comparing against a stale hardcoded copy.
    from .frg_parity_limits import resolve_diagnostic_limits

    frozen_limits = resolve_diagnostic_limits(_INDEPENDENT_REFERENCE_LIMITS)
    engineering_acceptance = _evaluate_parity_acceptance(
        metrics,
        frozen_limits,
    )
    exact_tables_match = first_exact_difference is None
    exact_match = exact_tables_match and launch_converged
    return {
        "mode": "independent_target_to_launch_and_aim2_tables_only",
        "sample_contract": {
            "expected_samples": expected_samples,
            "lengths": lengths,
            "time_grid_exact": metrics["time_max_abs_s"] == 0.0,
            "serialized_decimals": 3,
        },
        "launch_solution": {
            "status": launch_geometry.get("status"),
            "converged": launch_converged,
            "terminal_legacy_acceptance_error_m": launch_geometry.get(
                "final_legacy_acceptance_error_m"
            ),
            "candidate_launcher_elevation_deg": launch_geometry.get(
                "final_launcher_elevation_deg"
            ),
            "candidate_aiming_angle_deg": launch_geometry.get(
                "final_aiming_angle_deg"
            ),
            "saved_oracle_launcher_elevation_deg": float(
                ref.reference_inputs.engagement.launcher_elevation_deg
            )
            if ref.reference_inputs is not None
            else None,
            "saved_oracle_aiming_angle_deg": float(
                ref.reference_inputs.engagement.aiming_azimuth_deg
            )
            if ref.reference_inputs is not None
            else None,
        },
        "metrics": metrics,
        "engineering_acceptance": engineering_acceptance,
        "exact_acceptance": {
            "status": "passed" if exact_match else "failed",
            "overall_pass": exact_match,
            "tables_byte_value_exact_after_serialization": exact_tables_match,
            "launch_solution_converged": launch_converged,
            "first_difference": first_exact_difference,
            "policy": (
                "all 132 serialized tetac/psic/zm rows must be exactly equal "
                "and the target-to-launch solve must converge"
            ),
        },
        "excluded_from_verdict": [
            "Teta0 closed-loop refinement",
            "position.dat",
            "BurnOutVelocity.dat",
            "guidance.dat",
            "PID/PilotGain/AutoPilot",
            "fin and servo actuation",
        ],
    }


def _generated_parity(
    *,
    ref: ReferenceTrajectoryResponse,
    table_generation: Dict[str, Any],
    position_samples: List[Dict[str, float]],
    burnout: Dict[str, float],
    guidance_event: Dict[str, float],
    terminal: Dict[str, Any],
) -> Dict[str, Any]:
    legacy = ref.legacy_reference
    path = _path_projection_parity(
        legacy=legacy,
        generated_samples=position_samples,
    )
    # Parity is a LEGACY-oracle comparison (raj v4 port).  A mission-generated
    # artifact (e.g. a min-energy solve authored for a new vehicle) carries no
    # legacy burnout / guidance-linearization oracle — those ``legacy_reference``
    # lists are empty.  Guard each oracle independently: compare what exists,
    # drop the inapplicable checks from the blocking gate (rather than crashing
    # on ``burnout[0]`` or failing the gate on a nonexistent oracle), and record
    # the coverage so the result stays honest for any vehicle/range.
    legacy_burnouts = list(getattr(legacy, "burnout", None) or [])
    legacy_guidance_events = list(getattr(legacy, "guidance_event", None) or [])

    burnout_parity: Optional[Dict[str, float]] = None
    if legacy_burnouts:
        legacy_burnout = legacy_burnouts[0]
        burnout_parity = {
            "time_error_s": burnout["time_s"] - float(legacy_burnout.time_s),
            "speed_error_m_s": burnout["speed_m_s"] - float(legacy_burnout.speed_m_s),
            "body_pitch_error_rad": (
                burnout["body_pitch_rad"] - float(legacy_burnout.body_pitch_rad)
            ),
        }

    guidance_parity: Optional[Dict[str, float]] = None
    if legacy_guidance_events:
        legacy_guidance = legacy_guidance_events[0]
        guidance_parity = {
            "time_error_s": guidance_event["time_s"] - float(legacy_guidance.time_s),
            "position_x_error": guidance_event["position_sensitivity_x"] - float(legacy_guidance.col2),
            "position_y_error": guidance_event["position_sensitivity_y"] - float(legacy_guidance.col3),
            "speed_sensitivity_error_s": guidance_event["speed_sensitivity_s"] - float(legacy_guidance.col4),
            "flight_path_sensitivity_error_m": (
                guidance_event["flight_path_angle_sensitivity_m"] - float(legacy_guidance.col5)
            ),
        }

    table = table_generation["parity"]
    metrics: Dict[str, float] = {
        "impact_m": float(terminal["miss_m"]),
        "pitch_rmse_deg": float(table["pitch_rmse_deg"]),
        "bearing_rmse_deg": float(table["bearing_rmse_deg"]),
        "lateral_position_rmse_m": float(table["lateral_position_rmse_m"]),
        "path_range_rmse_m": float(path["range_rmse_m"]),
        "path_altitude_rmse_m": float(path["altitude_rmse_m"]),
        "path_speed_rmse_m_s": float(path["speed_rmse_m_s"]),
    }
    if burnout_parity is not None:
        metrics["burnout_time_abs_s"] = abs(float(burnout_parity["time_error_s"]))
        metrics["burnout_speed_abs_m_s"] = abs(float(burnout_parity["speed_error_m_s"]))
        metrics["burnout_body_pitch_abs_rad"] = abs(
            float(burnout_parity["body_pitch_error_rad"])
        )
    if guidance_parity is not None:
        metrics["guidance_time_abs_s"] = abs(float(guidance_parity["time_error_s"]))
        metrics["guidance_position_x_abs"] = abs(float(guidance_parity["position_x_error"]))
        metrics["guidance_position_y_abs"] = abs(float(guidance_parity["position_y_error"]))
        metrics["guidance_speed_sensitivity_abs_s"] = abs(
            float(guidance_parity["speed_sensitivity_error_s"])
        )
        metrics["guidance_flight_path_sensitivity_abs_m"] = abs(
            float(guidance_parity["flight_path_sensitivity_error_m"])
        )
    # Only gate on metrics that actually have an oracle.  A raj v4-port artifact
    # carries burnout + guidance-linearization oracles, so the full reproduction
    # gate applies (reproduce v4 exactly).  A mission-generated artifact (a
    # from-scratch min-energy solve authored for a new vehicle) has no v4 oracle
    # — its stored attitude/path arrays are the open-loop mission-solve
    # authoring run, NOT a self-parity oracle — so the strict reproduction RMSEs
    # (pitch/path) do not apply.  For it the sole from-scratch acceptance
    # criterion is the physical miss on the target-altitude shell; every other
    # metric is reported for transparency but is non-blocking.
    has_legacy_v4_oracle = bool(legacy_burnouts and legacy_guidance_events)
    if has_legacy_v4_oracle:
        limits = dict(_PARITY_LIMITS)
        parity_mode = "legacy_v4_reproduction"
    else:
        limits = {"impact_m": _PARITY_LIMITS["impact_m"]}
        parity_mode = "generated_impact_gate"
    return {
        "attitude_and_lateral": table,
        "position": path,
        "burnout": burnout_parity,
        "guidance_linearization": guidance_parity,
        "metrics": metrics,
        "acceptance": _evaluate_parity_acceptance(metrics, limits),
        "mode": parity_mode,
        "legacy_oracle_coverage": {
            "burnout": burnout_parity is not None,
            "guidance_linearization": guidance_parity is not None,
        },
    }


@router.get("/{rocket_id}/cases", response_model=ReferenceTrajectoryCaseList)
def get_reference_trajectory_cases(rocket_id: str) -> ReferenceTrajectoryCaseList:
    try:
        return list_reference_trajectory_cases(rocket_id)
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/generated/{generation_sha256}", response_model=ReferenceTrajectoryResponse
)
def get_generated_reference_trajectory(
    generation_sha256: str,
) -> ReferenceTrajectoryResponse:
    try:
        return load_generated_reference(generation_sha256)
    except ReferenceTrajectoryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/adopt", response_model=ReferenceTrajectoryAdoption)
def adopt_generated_reference_trajectory(
    req: ReferenceTrajectoryAdoptRequest,
) -> ReferenceTrajectoryAdoption:
    """Authorize one generated candidate as the mission's active GNC input.

    The immutable artifact is validated here first. The ordinary Mission PATCH
    immediately persists the returned identity under the same optimistic
    version, so the signed mission draft remains the durable source of truth
    and generation alone can never activate GNC.
    """

    # Local import avoids a router-import cycle while still checking the
    # authoritative durable SimulationScenarioRecord rather than trusting a browser id.
    from . import missions

    mission_record = missions.get_simulation_scenario(req.mission_id)
    if mission_record.version != req.expected_mission_version:
        raise HTTPException(
            status_code=409,
            detail=(
                "mission version changed before reference adoption "
                f"(expected {req.expected_mission_version}, current "
                f"{mission_record.version})"
            ),
        )
    if mission_record.signed_at is not None:
        raise HTTPException(
            status_code=409,
            detail="a signed mission cannot adopt a different GNC reference",
        )

    try:
        generated = load_generated_reference(req.generation_sha256)
    except ReferenceTrajectoryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if generated.rocket_id != req.rocket_id:
        raise HTTPException(
            status_code=409,
            detail=(
                "generated reference belongs to a different rocket "
                f"({generated.rocket_id!r} != {req.rocket_id!r})"
            ),
        )

    generation = generated.generation or {}
    if (
        generation.get("reference_authority")
        == "engineering_source_compatibility"
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "engineering source-compatibility references are "
                "comparison-only and cannot be adopted by a Mission"
            ),
        )

    request_rocket = req.mission_solve_request.get("rocket_model_id")
    if request_rocket != req.rocket_id:
        raise HTTPException(
            status_code=422,
            detail=(
                "mission solve request rocket identity does not match adoption "
                f"({request_rocket!r} != {req.rocket_id!r})"
            ),
        )

    current_request_sha256 = _stable_sha256(req.mission_solve_request)
    generated_request_sha256 = generation.get("mission_solve_request_sha256")
    if generated_request_sha256 != current_request_sha256:
        raise HTTPException(
            status_code=409,
            detail=(
                "mission inputs changed after reference generation; regenerate "
                "before adopting for GNC"
            ),
        )

    try:
        runtime_acceptance = (
            _verified_guidance_reference_runtime_acceptance(generated)
        )
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "generated reference is not accepted for software/SIL GNC use: "
                f"{exc}"
            ),
        ) from exc
    package = generated.reference_package
    if package is None or not package.completeness.ready_for_guidance_replay:
        raise HTTPException(
            status_code=409,
            detail="generated reference package is not ready for guidance replay",
        )

    source_artifact_sha256 = generation.get("source_artifact_sha256")
    if not isinstance(source_artifact_sha256, str) or len(source_artifact_sha256) != 64:
        raise HTTPException(
            status_code=422,
            detail="generated reference has no valid source artifact identity",
        )

    return ReferenceTrajectoryAdoption(
        schema="jih-m13-reference-trajectory-adoption.v1",
        mission_id=req.mission_id,
        mission_version=mission_record.version,
        rocket_id=generated.rocket_id,
        case_id=generated.case_id,
        generation_sha256=req.generation_sha256,
        source_artifact_sha256=source_artifact_sha256,
        mission_solve_request_sha256=current_request_sha256,
        runtime_acceptance=runtime_acceptance,
        ready_for_guidance_replay=(
            package.completeness.ready_for_guidance_replay
        ),
        ready_for_control_tuning_reference=(
            package.completeness.ready_for_control_tuning_reference
        ),
        available_components=package.completeness.available,
    )


@router.get("/{rocket_id}/{case_id}", response_model=ReferenceTrajectoryResponse)
def get_reference_trajectory(rocket_id: str, case_id: str) -> ReferenceTrajectoryResponse:
    try:
        return load_reference_trajectory(rocket_id, case_id)
    except ReferenceTrajectoryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _operational_path_sample_times(
    terminal_time_s: float,
    first_time_s: float,
) -> List[float]:
    """Return a bounded, deterministic launch-to-terminal plotting grid."""

    if (
        not math.isfinite(first_time_s)
        or not math.isfinite(terminal_time_s)
        or first_time_s < 0.0
        or terminal_time_s <= first_time_s
    ):
        raise ReferenceTrajectoryInvalid(
            "operational reference terminal time must be finite and positive"
        )
    duration_s = terminal_time_s - first_time_s
    sample_count = min(1024, max(2, int(math.ceil(duration_s / 0.5)) + 1))
    return [
        first_time_s + duration_s * index / (sample_count - 1)
        for index in range(sample_count)
    ]


def _operational_generation_acceptance(
    *,
    tolerance_m: float,
    terminal: Dict[str, Any],
    table_generation: Dict[str, Any],
    position_samples: List[Dict[str, float]],
    table_authority: Dict[str, Any],
    path_authority: Dict[str, Any],
    terminal_miss_is_diagnostic: bool,
) -> Dict[str, Any]:
    """Validate the generated GNC handoff package against its own contracts.

    This is deliberately not an old-system comparison. It checks that the
    generated package has finite/aligned tables, a complete physical path, and
    zero actuator authority before control design begins.

    The explicit fixed Choice-3 override preserves its historical bounded
    handoff, so its open-plant terminal miss is diagnostic. The system-wide
    adaptive path keeps the terminal miss blocking. Non-finite terminal state
    always remains a blocking package-integrity failure.
    """

    schedule = list(table_generation["pitch_schedule"])
    lateral = list(table_generation["lateral_reference"])
    schedule_times = [float(row["time_s"]) for row in schedule]
    lateral_times = [float(row["time_s"]) for row in lateral]
    table_values = [
        float(value)
        for row in schedule
        for value in (
            row["time_s"],
            row["pitch_command_deg"],
            row["bearing_command_deg"],
        )
    ] + [
        float(value)
        for row in lateral
        for value in (
            row["time_s"],
            row["lateral_position_m"],
            row["lateral_velocity_m_s"],
        )
    ]
    path_values = [
        float(value)
        for row in position_samples
        for value in row.values()
    ]
    table_nonmonotonic = sum(
        right <= left for left, right in zip(schedule_times, schedule_times[1:])
    )
    path_times = [float(row["time_s"]) for row in position_samples]
    path_nonmonotonic = sum(
        right <= left for left, right in zip(path_times, path_times[1:])
    )
    table_shape_errors = int(
        not 2 <= len(schedule) <= 256
        or len(lateral) != len(schedule)
        or lateral_times != schedule_times
    )
    table_nonfinite = sum(not math.isfinite(value) for value in table_values)
    path_shape_errors = int(len(position_samples) < 2)
    path_nonfinite = sum(not math.isfinite(value) for value in path_values)
    terminal_nonfinite = sum(
        not math.isfinite(float(terminal.get(name, math.nan)))
        for name in (
            "time_s",
            "miss_m",
            "downrange_error_m",
            "crossrange_error_m",
        )
    )
    table_observations = table_authority["observations"]
    path_observations = path_authority["observations"]
    max_commanded_fin_abs_rad = max(
        float(table_observations["max_commanded_fin_abs_rad"]),
        float(path_observations["max_commanded_fin_abs_rad"]),
    )
    max_actual_fin_abs_rad = max(
        float(table_observations["max_history_actual_fin_abs_rad"]),
        float(table_observations["max_trace_actual_fin_abs_rad"]),
        float(path_observations["max_history_actual_fin_abs_rad"]),
        float(path_observations["max_trace_actual_fin_abs_rad"]),
    )
    values = {
        "terminal_miss_m": float(terminal["miss_m"]),
        "terminal_nonfinite_values": float(terminal_nonfinite),
        "table_shape_errors": float(table_shape_errors),
        "table_nonmonotonic_pairs": float(table_nonmonotonic),
        "table_nonfinite_values": float(table_nonfinite),
        "path_shape_errors": float(path_shape_errors),
        "path_nonmonotonic_pairs": float(path_nonmonotonic),
        "path_nonfinite_values": float(path_nonfinite),
        "max_commanded_fin_abs_rad": max_commanded_fin_abs_rad,
        "max_actual_fin_abs_rad": max_actual_fin_abs_rad,
    }
    limits = {
        "terminal_miss_m": float(tolerance_m),
        "terminal_nonfinite_values": 0.0,
        "table_shape_errors": 0.0,
        "table_nonmonotonic_pairs": 0.0,
        "table_nonfinite_values": 0.0,
        "path_shape_errors": 0.0,
        "path_nonmonotonic_pairs": 0.0,
        "path_nonfinite_values": 0.0,
        "max_commanded_fin_abs_rad": 0.0,
        "max_actual_fin_abs_rad": 0.0,
    }
    checks = []
    for metric, value in values.items():
        gate_role = (
            "diagnostic"
            if metric == "terminal_miss_m" and terminal_miss_is_diagnostic
            else "blocking"
        )
        checks.append(
            {
                "metric": metric,
                "value": value,
                "limit": limits[metric],
                "evaluation_status": "evaluated",
                "passed": value <= limits[metric],
                "gate_role": gate_role,
            }
        )
    overall_pass = all(
        bool(check["passed"])
        for check in checks
        if check["gate_role"] == "blocking"
    )
    diagnostic_overall_pass = all(
        bool(check["passed"]) for check in checks
    )
    return {
        "status": "passed" if overall_pass else "failed",
        "overall_pass": overall_pass,
        "diagnostic_overall_pass": diagnostic_overall_pass,
        "display_tone": (
            "green"
            if overall_pass and diagnostic_overall_pass
            else "amber"
        ),
        "checks": checks,
        "semantic_role": "guidance_reference_handoff_validity",
        "qualification_status": "operational_self_validation",
        "acceptance_eligible": True,
        "policy": (
            "Finite terminal state, finite/aligned generated tables, complete "
            "physical path, and zero actuator authority gate the reference "
            "handoff. The launch-only authoring miss is diagnostic; the "
            "independently evaluated connected replay owns target-performance "
            "acceptance."
        ),
    }


def _generate_operational_mission_reference(
    req: ReferenceTrajectoryGenerateRequest,
) -> ReferenceTrajectoryResponse:
    """Generate a GNC-ready mission package with no legacy runtime dependency."""

    if _run_dispatcher is None:
        raise HTTPException(
            status_code=503,
            detail="mission reference generator requires the physical run dispatcher",
        )
    if _design_run_dispatcher is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "mission reference generator requires the isolated "
                "ideal-guidance replay dispatcher"
            ),
        )
    context = _mission_surface_target(req)
    context["round_earth_gravity_model"] = DEFAULT_ROUND_EARTH_GRAVITY_MODEL
    context["enable_high_mach_corrections"] = (
        DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
        if req.enable_high_mach_corrections is None
        else bool(req.enable_high_mach_corrections)
    )
    context["reference_stage_separation_compatibility"] = None
    context["reference_authoring_cp_shift_m"] = (
        _reference_authoring_cp_shift_m(req)
    )
    fixed_choice3_requested = req.generator_settings is not None
    if fixed_choice3_requested:
        # Choice 3 evaluates rmf/rtf on the first complete integration tick
        # below the target-altitude shell in the launch firing frame.  This is
        # an algorithm semantic, not an archive-comparison option.
        context["terminal_full_tick_semantics"] = True
    generation_inputs = _operational_generation_inputs(req, context)
    launch_geometry = _solve_launch_geometry(
        req=req,
        inputs=generation_inputs,
        context=context,
        dispatcher=_run_dispatcher,
    )
    _require_converged_launch_geometry(
        launch_geometry,
        allow_bounded_seed_for_connected_solve=True,
    )
    generated_guidance, table_generation, table_run = _generate_attitude_tables(
        req=req,
        inputs=generation_inputs,
        context=context,
        launch_geometry=launch_geometry,
        dispatcher=_run_dispatcher,
        # One row every 0.60 s across the 80 s direct-open authoring run.
        # The grid is an operational bounded table shape; no saved row values
        # or old-system comparison enter this calculation.
        sample_count=_ATTITUDE_SAMPLE_COUNT,
    )
    table_authority = _authoring_run_authority_and_events(table_run)
    (
        base_angle_refinement,
        path_run,
        final_guidance,
    ) = _solve_generated_reference(
        req=req,
        inputs=generation_inputs,
        context=context,
        generated_guidance=generated_guidance,
        launch_geometry=launch_geometry,
        dispatcher=_design_run_dispatcher,
        # The explicit fixed Choice-3 override preserves its declared
        # down-range-only proportional Teta0 update.  The system default closes
        # pitch and bearing together against the independently evaluated final
        # miss; the launch-only authoring pass is only its finite seed.
        coupled_terminal_solve=not fixed_choice3_requested,
    )
    _require_converged_base_angle_refinement(base_angle_refinement)
    final_replay_schedule = _final_replay_schedule(
        authored_schedule=table_generation["pitch_schedule"],
        final_guidance=final_guidance,
    )
    table_generation["final_replay_schedule"] = final_replay_schedule
    terminal = _target_altitude_crossing(path_run, context)
    path_history = list(path_run.history or [])
    if not path_history:
        raise ReferenceTrajectoryInvalid(
            "operational path run produced no physical history"
        )
    position_samples = _generated_position_samples(
        path_run,
        context,
        sample_times_s=_operational_path_sample_times(
            float(terminal["time_s"]),
            float(path_history[0].t),
        ),
    )
    burnout = _burnout_sample(path_run)
    guidance_event = _generated_guidance_event(
        path_run,
        context,
        burnout,
        terminal,
        generation_inputs.generation_policy,
    )
    path_authority = _authoring_run_authority_and_events(
        path_run,
        ideal_guidance_replay=True,
    )
    acceptance = _operational_generation_acceptance(
        tolerance_m=float(req.refinement_tolerance_m),
        terminal=terminal,
        table_generation=table_generation,
        position_samples=position_samples,
        table_authority=table_authority,
        path_authority=path_authority,
        terminal_miss_is_diagnostic=fixed_choice3_requested,
    )
    source_artifact_sha256 = _stable_sha256(
        {
            "schema": "jih-m13-operational-generation-input.v1",
            "rocket_id": req.rocket_id,
            "mission_solve_request": req.mission_solve_request,
            "generator_settings": (
                None
                if req.generator_settings is None
                else req.generator_settings.model_dump(mode="json")
            ),
            "refinement_tolerance_m": req.refinement_tolerance_m,
            "refinement_max_iterations": req.refinement_max_iterations,
            "enable_high_mach_corrections": (
                context["enable_high_mach_corrections"]
            ),
            "reference_authoring_cp_shift_m": (
                generation_inputs.authoring_cp_shift_m
            ),
            "stage_mass_semantics": req.stage_mass_semantics,
            "stages_override": (
                None
                if req.stages_override is None
                else [
                    value.model_dump(mode="json", exclude_none=True)
                    for value in req.stages_override
                ]
            ),
            "gnc_discrete_commands": (
                None
                if req.gnc_discrete_commands is None
                else req.gnc_discrete_commands.model_dump(
                    mode="json", exclude_none=True
                )
            ),
            "geometry_override": (
                None
                if req.geometry_override is None
                else req.geometry_override.model_dump(
                    mode="json", exclude_none=True
                )
            ),
            "mass_override": (
                None
                if req.mass_override is None
                else req.mass_override.model_dump(mode="json", exclude_none=True)
            ),
            "wing_override": (
                None
                if req.wing_override is None
                else req.wing_override.model_dump(mode="json", exclude_none=True)
            ),
        }
    )
    data: Dict[str, Any] = {
        "schema": "jih-m13-reference-trajectory.v1",
        "rocket_id": req.rocket_id,
        "case_id": req.case_id,
        "legacy_case": "not_applicable",
        "source": {
            "simulator": "JIHAD mission trajectory generator",
            "legacy_root_name": "not_applicable",
            "source_files": {},
            "pitch_conversion": "generated launch-frame pitch command",
            "bearing_conversion": "generated launch-frame bearing command",
            "position_frame": "WGS84 ECEF plant with launch-NED telemetry",
        },
        "reference_inputs": generation_inputs.model_dump(
            mode="json",
            exclude_none=True,
            exclude={"generation_policy"},
        ),
        "guidance_params": final_guidance.model_dump(
            mode="json", exclude_none=True
        ),
        "legacy_reference": {
            "position_samples": [],
            "burnout": [],
            "guidance_event": [],
            "zm_samples": [],
            "attitude_schedule": [],
        },
    }
    data["generation"] = {
        "mode": "operational_mission_generation",
        "status": (
            (
                "mission_reference_ready"
                if acceptance["diagnostic_overall_pass"]
                else "mission_reference_ready_with_diagnostics"
            )
            if acceptance["overall_pass"]
            else "mission_reference_invalid"
        ),
        "mission_solve_request_sha256": _stable_sha256(
            req.mission_solve_request
        ),
        "generation_request_sha256": _generation_request_sha256(req),
        "source_artifact_sha256": source_artifact_sha256,
        "generator_settings": {
            "source": (
                "system_adaptive_solver"
                if req.generator_settings is None
                else "explicit_operator_fixed_choice3_override"
            ),
            "catalog_dependency": False,
            "values": (
                None
                if req.generator_settings is None
                else req.generator_settings.model_dump(mode="json")
            ),
            "refinement_tolerance_m": req.refinement_tolerance_m,
            "refinement_max_iterations": req.refinement_max_iterations,
        },
        "launch_geometry_solution": launch_geometry,
        "base_angle_refinement": base_angle_refinement,
        "target_position_ned_m": context["target_position_ned_m"],
        "launch_site": context["launch"],
        "target_site": context["target"],
        "target_resolution_provenance": context["provenance"],
        "reference_authoring": {
            "cp_shift_m": generation_inputs.authoring_cp_shift_m,
            "scope": "zero_actuator_open_plant_reference_authoring_only",
            "ordinary_simulation_affected": False,
        },
        "ascent_attitude_schedule": table_generation,
        "actuator_authority_and_events": {
            "table_authoring_run": table_authority,
            "path_authoring_run": path_authority,
        },
        "generated_reference": {
            "coordinate_frame": "wgs84_ecef_with_launch_ned_telemetry",
            "guidance_tables": _build_guidance_tables(
                final_replay_schedule,
                table_generation["lateral_reference"],
            ),
            "authored_attitude_state_table": table_generation["pitch_schedule"],
            "attitude_schedule": final_replay_schedule,
            "lateral_samples": table_generation["lateral_reference"],
            "position_samples": position_samples,
            "burnout": burnout,
            "guidance_event": guidance_event,
            "terminal_event": terminal,
        },
        "acceptance": acceptance,
        "stages": [
            {
                "id": "launcher_geometry_solution",
                "title": "Solve launch geometry for the current mission",
                "outputs": [
                    "generation.launch_geometry_solution",
                    "generation.generated_reference.terminal_event",
                ],
                "modern_status": launch_geometry["status"],
            },
            {
                "id": "guidance_table_generation",
                "title": "Generate pitch, bearing, and lateral tables",
                "outputs": [
                    "generation.generated_reference.authored_attitude_state_table",
                    "generation.generated_reference.lateral_samples",
                ],
                "modern_status": table_generation["status"],
            },
            {
                "id": "teta0_replay_refinement",
                "title": "Refine Teta0 against the generated tables",
                "outputs": [
                    "generation.base_angle_refinement",
                    "guidance_params.pitch_program_schedule_deg",
                ],
                "modern_status": base_angle_refinement["status"],
            },
            {
                "id": "physical_path_projection",
                "title": "Replay the refined tables and project the physical path",
                "outputs": [
                    "generation.generated_reference.position_samples",
                    "generation.generated_reference.burnout",
                    "generation.generated_reference.guidance_event",
                ],
                "modern_status": "generated",
            },
        ],
        "note": (
            "Generated exclusively from the current mission and vehicle inputs. "
            "Historical-system comparison is not executed and cannot gate this "
            "artifact or its GNC adoption."
        ),
    }
    if acceptance["overall_pass"]:
        data["generation"]["guidance_reference_runtime_acceptance"] = (
            runtime_acceptance_wire(software_sil_runtime_acceptance())
        )
    data["reference_package"] = _reference_package_from_generation(
        attitude_schedule=final_replay_schedule,
        lateral_samples=table_generation["lateral_reference"],
        position_samples=position_samples,
        guidance_event=guidance_event,
        burnout=burnout,
        firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
        accepted=bool(acceptance["overall_pass"]),
    )
    response = _seal_generated_reference_response(data)
    _store_generated_reference(response)
    return response


def _generate_reference_trajectory_impl(
    req: ReferenceTrajectoryGenerateRequest,
) -> ReferenceTrajectoryResponse:
    """Generate only from the submitted current mission and vehicle inputs."""

    try:
        return _generate_operational_mission_reference(req)
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - generator must fail loud
        raise HTTPException(
            status_code=500,
            detail=(
                "operational mission reference generation failed: "
                f"{type(exc).__name__}: {exc}"
            ),
        ) from exc


def generate_external_reference_comparison(
    req: ExternalReferenceTrajectoryComparisonRequest,
) -> ReferenceTrajectoryResponse:
    """Run an explicitly requested offline comparison; never persist/adopt it."""

    try:
        ref = load_reference_trajectory(req.rocket_id, req.case_id)
    except ReferenceTrajectoryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if _run_dispatcher is None:
        raise HTTPException(
            status_code=503,
            detail="independent reference generator requires the physical run dispatcher",
        )
    if ref.reference_inputs is None:
        raise HTTPException(
            status_code=422,
            detail="reference trajectory generation requires reference inputs",
        )
    try:
        context = _design_target_context(req, ref)
        generation_inputs = _independent_generation_inputs(
            ref.reference_inputs,
            context,
            generator_settings=(
                req.generator_settings
                if "generator_settings" in req.model_fields_set
                else None
            ),
            refinement_tolerance_m=req.refinement_tolerance_m,
            refinement_max_iterations=req.refinement_max_iterations,
        )
        launch_geometry = _solve_launch_geometry(
            req=req,
            inputs=generation_inputs,
            context=context,
            # Launcher geometry is an initial-condition solve.  The ideal
            # attitude-realization runner intentionally overwrites that
            # condition, so this pass must use the ordinary physical runner.
            dispatcher=_run_dispatcher,
        )
        _require_converged_launch_geometry(launch_geometry)
        generated_guidance, table_generation, table_run = (
            _generate_attitude_tables(
                req=req,
                inputs=generation_inputs,
                context=context,
                launch_geometry=launch_geometry,
                dispatcher=_run_dispatcher,
                sample_count=(
                    _ATTITUDE_SAMPLE_COUNT
                    if _has_complete_old_aim2_oracle(ref)
                    else None
                ),
            )
        )
        authority_and_events = _authoring_run_authority_and_events(table_run)
        parity = _independent_reference_parity(
            ref=ref,
            launch_geometry=launch_geometry,
            table_generation=table_generation,
            firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
        )
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - generator must fail loud
        raise HTTPException(
            status_code=500,
            detail=f"modern reference trajectory run failed: {type(exc).__name__}: {exc}",
        ) from exc

    data = ref.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["guidance_params"] = generated_guidance.model_dump(
        mode="json", exclude_none=True
    )
    diagnostic_acceptance = parity["engineering_acceptance"]
    exact_acceptance = parity["exact_acceptance"]
    diagnostic_acceptance.update(
        {
            "semantic_role": "frozen_diagnostic_limits",
            "qualification_status": "not_qualified",
            "acceptance_eligible": False,
            "formal_numerical_parity_status": "not_evaluable",
        }
    )
    exact_acceptance.update(
        {
            "semantic_role": "historical_gill_byte_exact_diagnostic",
            "controls_phase_2_6a_verdict": False,
            "runtime_integrator_restoration_allowed": False,
        }
    )
    phase_acceptance = {
        **diagnostic_acceptance,
        "status": "failed",
        "overall_pass": False,
        "display_tone": "amber",
        "diagnostic_overall_pass": bool(
            diagnostic_acceptance.get("overall_pass")
        ),
        "policy": (
            "Phase 2.6A cannot pass while the §4.3 numerical limits are "
            "not qualified; diagnostic checks remain visible but cannot "
            "authorize hardware qualification or control tuning. A separately "
            "typed software/SIL runtime acceptance may authorize table "
            "consumption without claiming HIL."
        ),
    }
    data["generation"] = {
        "mode": "independent_reference_authoring",
        "status": (
            "independent_reference_diagnostic_limits_passed"
            if diagnostic_acceptance["overall_pass"]
            else "independent_reference_diagnostic_limits_failed"
        ),
        "mission_solve_request_sha256": _stable_sha256(req.mission_solve_request),
        "generation_request_sha256": _generation_request_sha256(req),
        "reference_input_mode": req.reference_input_mode,
        "source_artifact_sha256": ref.artifact_sha256,
        "launch_geometry_solution": launch_geometry,
        "target_position_ned_m": context["target_position_ned_m"],
        "launch_site": context["launch"],
        "target_site": context["target"],
        "target_resolution_provenance": context["provenance"],
        "authoring_pass_sequence": {
            "algorithm": "choice3_independent_launcher_then_aim2_tables",
            "passes": [
                "launcher_geometry_with_authored_laun_dat_teta0",
                "tetac_psic_zm_table_generation_with_same_teta0",
            ],
            "stopped_before": "m_flag=1 / Guidance_parameter",
            "persistent_input_teta0_deg": float(
                generation_inputs.engagement.teta0_deg
            ),
            "source": "M273N.CPP::main1 Choice 3",
        },
        "candidate_input_authority": {
            "physical_constraints": [
                "rocket catalog/fork",
                "launch site",
                "target site and target NED",
                "atmosphere",
                "gravity and integration policies",
                "launch mode",
                "declared target-to-launch authoring algorithm",
            ],
            "numerical_bootstrap": (
                "explicit comparison-request fixed Choice-3 settings"
                if generation_inputs.generation_policy is not None
                else "offline helper defaults with a vehicle-independent "
                "coupled numerical launch solve"
            ),
            "excluded_legacy_answers": [
                "reference_inputs.engagement.launcher_elevation_deg",
                "reference_inputs.engagement.aiming_azimuth_deg",
                "legacy_reference tables and path",
            ],
            "retained_initial_conditions": [],
            "retained_methodology": (
                "request.generator_settings selects the fixed Choice-3 "
                "seeds/gains; no catalog policy is consumed"
                if generation_inputs.generation_policy is not None
                else "offline vehicle-independent numerical solve; no "
                "catalog generator policy is consumed"
            ),
            "oracle_use": "post-generation parity measurement only",
        },
        "ascent_attitude_schedule": table_generation,
        "actuator_authority_and_events": authority_and_events,
        "generated_reference": {
            "coordinate_frame": "wgs84_ecef_with_launch_ned_telemetry",
            "guidance_tables": _build_guidance_tables(
                table_generation["pitch_schedule"],
                table_generation["lateral_reference"],
            ),
            "authored_attitude_state_table": table_generation["pitch_schedule"],
            "lateral_samples": table_generation["lateral_reference"],
        },
        "parity": parity,
        "acceptance": phase_acceptance,
        "closed_loop_replay": {
            "status": "deferred_by_operator",
            "components": [
                "Teta0 refinement",
                "position.dat",
                "BurnOutVelocity.dat",
                "guidance.dat",
                "PID/PilotGain/AutoPilot",
                "fin/servo actuation",
            ],
            "reason": (
                "Discuss and understand the old closed-loop authoring phase "
                "only after independent reference parity."
            ),
        },
        "stages": [
            {
                "id": "launcher_geometry_solution",
                "title": "Launcher geometry solution",
                "outputs": [
                    "generation.target_site",
                    "generation.launch_geometry_solution.final_launcher_elevation_deg",
                    "generation.launch_geometry_solution.final_aiming_angle_deg",
                    "generation.launch_geometry_solution.final_miss_m",
                ],
                "modern_status": launch_geometry["status"],
                "legacy_equivalence": {
                    "old_goal": "iterate Teta_launch/Aiming_Angle until terminal error is within tolerance"
                },
            },
            {
                "id": "ascent_attitude_schedule_synthesis",
                "title": "Ascent attitude schedule synthesis",
                "outputs": [
                    "generation.generated_reference.authored_attitude_state_table",
                    "generation.generated_reference.lateral_samples",
                ],
                "modern_status": table_generation["status"],
                "legacy_equivalence": {
                    "Aim": 2,
                    "f_flag": 1,
                    "source": "GUIDANCE.cpp::M_teta_command + M_psi_command; SUBSYS.CPP table writer",
                },
            },
            {
                "id": "reference_replay_and_path_projection",
                "title": "Reference replay and path projection",
                "outputs": [],
                "modern_status": "deferred_by_operator",
                "legacy_equivalence": {
                    "old_goal": "solve Teta0 with generated tables, then emit position/burnout/guidance",
                    "m_flag": 1,
                    "f_flag": 2,
                },
            },
        ],
        "note": (
            "The generated tetac/psic/zm values come from the modern open-loop "
            "physical run. The catalog arrays enter only after generation as "
            "a read-only exact comparison oracle."
        ),
    }
    data["reference_package"] = _independent_reference_package(
        attitude_schedule=table_generation["pitch_schedule"],
        lateral_samples=table_generation["lateral_reference"],
        firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
        guidance_replay_authorized=False,
    )
    response = _seal_generated_reference_response(data)
    return response


_ACTIVE_GENERATION_REQUESTS: set[str] = set()
_ACTIVE_GENERATION_REQUESTS_LOCK = threading.Lock()


def _generation_failure_detail(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        if isinstance(exc.detail, str):
            detail = exc.detail
        else:
            detail = json.dumps(
                exc.detail,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
    else:
        detail = f"{type(exc).__name__}: {exc}"
    if len(detail) <= 8192:
        return detail
    return f"{detail[:8157]}…[truncated]"


@router.post(
    "/generation-status",
    response_model=ReferenceTrajectoryGenerationStatus,
)
def get_reference_trajectory_generation_status(
    req: ReferenceTrajectoryGenerateRequest,
) -> ReferenceTrajectoryGenerationStatus:
    """Return durable state for the exact canonical generation request."""

    req = _resolve_generation_gnc_defaults(req)

    try:
        status = _load_generation_request_status(req)
    except ReferenceTrajectoryInvalid as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if status is None:
        raise HTTPException(
            status_code=404,
            detail=(
                "no reference-trajectory generation request exists for the "
                "submitted canonical inputs"
            ),
        )
    return status


@router.post("/generate", response_model=ReferenceTrajectoryResponse)
def generate_reference_trajectory(
    req: ReferenceTrajectoryGenerateRequest,
) -> ReferenceTrajectoryResponse:
    """Run and durably track one content-addressed generation request."""

    req = _resolve_generation_gnc_defaults(req)

    request_sha256 = _generation_request_sha256(req)
    with _ACTIVE_GENERATION_REQUESTS_LOCK:
        if request_sha256 in _ACTIVE_GENERATION_REQUESTS:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "the identical reference-trajectory request is already "
                        "running; poll /generation-status"
                    ),
                    "request_sha256": request_sha256,
                },
            )
        _ACTIVE_GENERATION_REQUESTS.add(request_sha256)

    try:
        _store_generation_request_status(req, status="running")
        response = _generate_reference_trajectory_impl(req)
        generation = response.generation
        generation_sha256 = (
            None
            if not isinstance(generation, dict)
            else generation.get("generation_artifact_sha256")
        )
        if not isinstance(generation_sha256, str):
            raise ReferenceTrajectoryInvalid(
                "generated response has no durable generation identity"
            )
        _store_generation_request_status(
            req,
            status="completed",
            generation_sha256=generation_sha256,
        )
        return response
    except Exception as exc:
        _store_generation_request_status(
            req,
            status="failed",
            error_detail=_generation_failure_detail(exc),
        )
        raise
    finally:
        with _ACTIVE_GENERATION_REQUESTS_LOCK:
            _ACTIVE_GENERATION_REQUESTS.discard(request_sha256)
