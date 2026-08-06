"""Pydantic request / response models for the JIHAD server."""
from __future__ import annotations

import math
import re
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ._aliasing import CamelAliasModel, StrictModel
from ._audience import audience  # Rule #47 — UI Exposure Discipline.
from ._warnings import RunWarning  # J-R7.34.5 — Sandbox Mode warnings reframe.
from .acceptance import (  # noqa: F401 — Rule #17
    AcceptanceReport,
    LauncherReleaseMetrics,
)
from .gnc_config import GuidanceReferencePackageBinding, SensorsConfig, NavigationChainConfig, NavigationChainStage, GncDiscreteCommandsConfig, ActuatorFaultInjection, _FaultPogo, _FaultRecontactTracking, _FaultPlumeImpingement, _FaultTumble, _FaultSeparation, EngineFaultInjection, _FaultFcs, _FaultComms, _FaultPower, _FaultEnvironment  # J-FAULT.4.1 — recontact tracking (Phase 4 D.1); J-FAULT.4.2 — plume impingement (Phase 4 D.2); J-FAULT.4.3 — tumble dynamics (Phase 4 D.3); J-FAULT.5 — separation faults (Phase 5 D.4-D.7); J-FAULT.9 — FCS computer faults (Phase 9 H.1-H.4); J-FAULT.7 — Communications faults (Phase 7 F.1-F.5); J-FAULT.8 — Power faults (Phase 8 G.1-G.3); J-FAULT.10 — Environment faults (Phase 10 I.1-I.4)
from .earth_model_policy import (
    DEFAULT_INTEGRATION_FRAME,
    DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
)
from .integrator_policy import DEFAULT_SIM_DT_S, DEFAULT_SIM_INTEGRATOR
from .high_mach_policy import DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS
from .vehicle_taxonomy_generated import MissionClass  # J-R7.31.23 — Rule #16 secondary
from .enums.mission_generated import MissionType  # J-R7.48 — Stage 2.1 regime
from .enums.mission_generated import (  # GEODETIC_TARGET_ECEF §5.1 / Phase 3
    IntegrationFrame as IntegrationFrameId,
)
from .enums.gnc_generated import (
    GuidanceOutputComposition as GuidanceOutputCompositionName,
    GuidanceOutputDomain as GuidanceOutputDomainName,
)
# J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §5.3) — the GENERATED
# FlightPhase mirror (Rule #52, core_cpp flight_phase.hpp via
# tools/cpp_enum_codegen.py) is the SSOT for `flight_phase_reached` guard
# validation. Never a hand-written phase list.
from .enums.flight_phase_generated import FlightPhase as _FlightPhase
# Rule #13 closure — forward-referenced from `StageOverrideSpec.propulsion_spec`.
# Pre-fix, `from __future__ import annotations` turned the type hint into a
# string and Pydantic v2 raised `PydanticUserError: ... is not fully defined`
# the first time FastAPI tried to validate a POST body that touched
# `stages_override`. The error was buried under FastAPI's request-dispatch
# stack so it manifested as an opaque 500 instead of the actual 422.
# Importing the type here resolves the forward ref at module load.
from .propulsion_preview import StagePreviewInput  # noqa: E402


# ---------------------------------------------------------------------------
# J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A (plan §10.1) — gain-schedule
# pin format regexes.
#
# ``_ARTIFACT_ID_RE`` mirrors :func:`gain_artifact.content_address`, which
# emits ``"jpid-" + _canonical_sha256(model)[:32]`` (128-bit truncated SHA-
# 256 of the semantic content). ``_JPID_SHA256_RE`` matches the full 64-hex-
# char SHA-256 of the packed JPID bytes. Both use ``fullmatch``-safe anchors
# and require lowercase-hex to reject case-inflected duplicates (Rule #20
# determinism — the same bytes must not have two spellings).
# ---------------------------------------------------------------------------
_ARTIFACT_ID_RE = re.compile(r"jpid-[0-9a-f]{32}")
_JPID_SHA256_RE = re.compile(r"[0-9a-f]{64}")


# ---------------------------------------------------------------------------
# R3.x — Variable wind profile DTO (forward-referenced from RunRequest).
# Defined at module scope so pydantic v1/v2 + the FastAPI OpenAPI generator
# can resolve the typed list element correctly without postponed-eval gym-
# nastics.
#
# @req SR-AER-WIND-001
# ---------------------------------------------------------------------------
class WindProfileNode(BaseModel):
    """One altitude-keyed wind sample. Stacked into ``RunRequest.wind_profile``."""

    altitude_m: float = Field(
        ge=0.0,
        le=60000.0,
        description="Altitude above ground level (m). 0 = surface.",
        **audience("operator"),
    )
    north_m_s: float = Field(
        0.0,
        ge=-150.0,
        le=150.0,
        description="Wind component along NED north (+ blows from south).",
        **audience("operator"),
    )
    east_m_s: float = Field(
        0.0,
        ge=-150.0,
        le=150.0,
        description="Wind component along NED east  (+ blows from west).",
        **audience("operator"),
    )
    down_m_s: float = Field(
        0.0,
        ge=-50.0,
        le=50.0,
        description=(
            "Wind component along NED down (+ downwash). Almost always "
            "left at zero outside thunderstorm modelling."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Aero override — Page 1.7 vaporware closure (J-AER-OVR).
#
# Page 1.7 had three UI-only knobs originally:
#   1. "Custom CSV upload" stashed only the filename — the simulator kept
#      using ``_synthetic_aero(preset)``.
#   2. "CA multiplier" advanced field was set to 1.0 by default and never
#      reached the server (no field on RunRequest).
#   3. "Frame material" picker (Stage 1.2) — REMOVED 2026-05-12. The original
#      intent was a surface-roughness CA multiplier, but the wiring from
#      RunRequest → C++ AerodynamicsModel never landed (the dict was dead
#      code) and the wizard picker did not affect physics. Removed cleanly
#      from FrameSpec on both UI + server side. See shared/schemas/enums/
#      vehicle.yaml for the source-of-truth deprecation comment.
#
# The remaining knobs (1) + (2) flow through to the C++ ``AerodynamicsModel``
# which handles every per-tick lookup. The Python layer only constructs the
# model once — no hot-path Python.
#
# @req SR-AER-OVR-001 SR-AER-OVR-002 SR-AER-CAM-001
# ---------------------------------------------------------------------------


class AeroOverrideSpec(BaseModel):
    """User-supplied aerodynamic coefficient grid (NASA-1135 style).

    Replaces the synthetic ``_synthetic_aero`` tables used by the legacy
    path. The grid is consumed directly by ``AerodynamicsModel`` via the
    C++ ``BoundedGridInterpolator``; Python only validates the shape +
    monotonicity at the API boundary.

    Wire contract (matches ``BoundedGridInterpolator`` requirements):

    * ``mach_axis`` and ``alpha_axis_deg`` must be strictly ascending
      and have ≥ 2 points each (the C++ interpolator clamps at the
      bounds for out-of-range queries).
    * ``ca`` / ``cn`` / ``cm`` must each be a rectangular matrix with
      shape ``[len(mach_axis)][len(alpha_axis_deg)]``. Row-major flattening
      happens server-side before the C++ constructor.
    * Every value must be finite (no NaN, no inf).

    The optional ``source_filename`` is recorded in ``AeroReport`` for
    audit / reproducibility — it does not affect the trajectory.

    @req SR-AER-OVR-001 SR-AER-OVR-002
    """

    mach_axis: List[float] = Field(
        ...,
        min_length=2,
        max_length=64,
        description=(
            "Mach axis, strictly ascending. ≥ 2 and ≤ 64 points. "
            "Must span the trajectory's expected Mach range — out-of-"
            "range queries clamp at the bounds (no extrapolation)."
        ),
        **audience("operator"),
    )
    alpha_axis_deg: List[float] = Field(
        ...,
        min_length=2,
        max_length=64,
        description=(
            "Angle-of-attack axis (degrees), strictly ascending. ≥ 2 "
            "and ≤ 64 points. Typical: 0° to 20° in 5° increments."
        ),
        **audience("operator"),
    )
    ca: List[List[float]] = Field(
        ...,
        description=(
            "Axial-force coefficient grid. Shape "
            "[len(mach_axis)][len(alpha_axis_deg)]. Row-major (Mach-major)."
        ),
        **audience("operator"),
    )
    cn: List[List[float]] = Field(
        ...,
        description=(
            "Normal-force coefficient grid. Same shape as ``ca``."
        ),
        **audience("operator"),
    )
    cm: List[List[float]] = Field(
        ...,
        description=(
            "Pitching-moment coefficient grid. Same shape as ``ca``."
        ),
        **audience("operator"),
    )
    source_filename: Optional[str] = Field(
        None,
        max_length=256,
        description=(
            "Original CSV filename for audit / reproducibility. Echoed "
            "back in AeroReport.grid_source_filename. Does not affect "
            "the trajectory."
        ),
        **audience("operator"),
    )

    # ------------------------------------------------------------------
    # Validators — every one of these surfaces a 422 rather than a
    # silent corruption inside the C++ interpolator. The C++ layer
    # would also throw, but the Pydantic message is friendlier and
    # fires before the simulator factory runs.
    # ------------------------------------------------------------------
    @field_validator("mach_axis", "alpha_axis_deg")
    @classmethod
    def _axis_strictly_ascending_and_finite(
        cls, v: List[float], info
    ) -> List[float]:
        for x in v:
            if not math.isfinite(x):
                raise ValueError(
                    f"{info.field_name}: every value must be finite "
                    f"(no NaN/inf); got {x!r}"
                )
        for i in range(1, len(v)):
            if v[i] <= v[i - 1]:
                raise ValueError(
                    f"{info.field_name}: must be strictly ascending; "
                    f"v[{i}]={v[i]} ≤ v[{i - 1}]={v[i - 1]}"
                )
        return v

    @field_validator("mach_axis")
    @classmethod
    def _mach_non_negative(cls, v: List[float]) -> List[float]:
        if v[0] < 0.0:
            raise ValueError(
                f"mach_axis: first value must be ≥ 0; got {v[0]}"
            )
        return v

    @model_validator(mode="after")
    def _grids_rectangular_and_finite(self) -> "AeroOverrideSpec":
        n_mach = len(self.mach_axis)
        n_alpha = len(self.alpha_axis_deg)
        for name, grid in (("ca", self.ca), ("cn", self.cn), ("cm", self.cm)):
            if len(grid) != n_mach:
                raise ValueError(
                    f"{name}: outer length {len(grid)} must equal "
                    f"len(mach_axis)={n_mach}"
                )
            for i, row in enumerate(grid):
                if len(row) != n_alpha:
                    raise ValueError(
                        f"{name}[{i}]: inner length {len(row)} must equal "
                        f"len(alpha_axis_deg)={n_alpha} (grid must be "
                        f"rectangular)"
                    )
                for j, x in enumerate(row):
                    if not math.isfinite(x):
                        raise ValueError(
                            f"{name}[{i}][{j}]: must be finite "
                            f"(no NaN/inf); got {x!r}"
                        )
        return self


AeroTableOverrideKind = Literal[
    "damping_coeffs",
    "roll_aero",
    "ca_3d_motor_on",
    "ca_3d_motor_off",
    "fin_deflection",
]


class AeroTableOverrideSpec(BaseModel):
    """User-authored secondary aerodynamic CSV table.

    ``AeroOverrideSpec`` owns the primary ``aero_coeffs`` body grid because
    it has a compact tensor wire shape. This row-oriented DTO carries the
    five secondary aero tables exactly like the catalog CSV browser displays
    them. The simulator factory reuses the existing catalog loaders for
    physical schema + envelope checks; malformed operator-authored tables
    fail loud with 422 instead of falling back silently.
    """

    kind: AeroTableOverrideKind = Field(..., **audience("operator"))
    header: List[str] = Field(
        ...,
        min_length=2,
        max_length=16,
        description="CSV header cells, exactly as the backend loader should see them.",
        **audience("operator"),
    )
    rows: List[List[float]] = Field(
        ...,
        min_length=1,
        max_length=4096,
        description="Numeric CSV rows. Each row width must match header length.",
        **audience("operator"),
    )
    source_filename: Optional[str] = Field(
        None,
        max_length=256,
        description="Operator-visible filename echoed into provenance reports.",
        **audience("operator"),
    )

    @field_validator("header")
    @classmethod
    def _header_cells_non_empty(cls, v: List[str]) -> List[str]:
        cleaned = [str(cell).strip() for cell in v]
        if any(not cell for cell in cleaned):
            raise ValueError("header cells must be non-empty")
        return cleaned

    @model_validator(mode="after")
    def _rows_rectangular_and_finite(self) -> "AeroTableOverrideSpec":
        width = len(self.header)
        for i, row in enumerate(self.rows):
            if len(row) != width:
                raise ValueError(
                    f"rows[{i}] width {len(row)} must equal header width {width}"
                )
            for j, value in enumerate(row):
                if not math.isfinite(value):
                    raise ValueError(
                        f"rows[{i}][{j}] must be finite (no NaN/inf); got {value!r}"
                    )
        return self

    def to_csv_text(self) -> str:
        lines = [",".join(self.header)]
        lines.extend(",".join(f"{float(value):.17g}" for value in row) for row in self.rows)
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# R3.8.4 + R3.8.5 — Launch initial-condition discriminator.
# Mirrors ``shared/schemas/universal_spec_v2.json#/properties/launch`` but as
# a flat pydantic model so FastAPI generates a single OpenAPI schema. The
# ``mode`` field switches which other fields are consumed; the others are
# tolerated as zeros when the mode does not apply (so the wizard can keep
# the user's previous Air-launch settings around when the picker flips
# back to Ground without losing data).
#
# When ``RunRequest.launch_mode`` is ``None`` or ``mode == "ground"`` AND
# every Air/Ship field is zero, the server runs the legacy bit-exact path
# (``_quat_from_launch_angles`` + ``_initial_velocity``). Any non-default
# Air/Ship field — or ``mode in {"air", "ship"}`` — switches to the C++
# ``compute_*_launch_initial_state`` family.
#
# @req SR-AER-AIR-LAUNCH-001 @req SR-AER-SHIP-LAUNCH-001
# ---------------------------------------------------------------------------
class LaunchModeSpec(BaseModel):
    mode: Literal["ground", "air", "ship"] = Field(
        "ground",
        description=(
            "Launch-mode discriminator. ``ground`` falls back to the legacy "
            "pitch/heading/initial-speed flat fields; ``air`` consumes "
            "carrier_*; ``ship`` consumes vessel_* + launcher_* + canister_*."
        ),
        **audience("operator"),
    )

    # ----- Air launch (R3.8.4) — drop from carrier aircraft -----------------
    carrier_altitude_m: float = Field(
        0.0, ge=0.0, le=50000.0,
        description="Carrier release altitude (m AGL).",
        **audience("operator"))
    carrier_speed_mps: float = Field(
        0.0, ge=0.0, le=1500.0,
        description="Carrier true airspeed (m/s).",
        **audience("operator"))
    carrier_heading_deg: float = Field(
        0.0, ge=-360.0, le=720.0,
        description="Carrier compass heading (deg). 0° = due north.",
        **audience("operator"))
    carrier_pitch_deg: float = Field(
        0.0, ge=-90.0, le=90.0,
        description="Carrier pitch (deg). +ve = climb, 0° = level, -ve = dive.",
        **audience("operator"))
    carrier_bank_deg: float = Field(
        0.0, ge=-90.0, le=90.0,
        description="Carrier bank (deg). +ve = right wing down.",
        **audience("operator"))
    release_pitch_offset_deg: float = Field(
        0.0, ge=-45.0, le=45.0,
        description="Rocket nose pitch above carrier flight path at release.",
        **audience("operator"))
    release_heading_offset_deg: float = Field(
        0.0, ge=-45.0, le=45.0,
        description="Rocket nose yaw relative to carrier heading at release.",
        **audience("operator"))
    release_separation_mps: float = Field(
        0.0, ge=0.0, le=20.0,
        description="Ejector-cartridge / mass-release impulse (m/s, body +Z).",
        **audience("operator"))
    drop_delay_s: float = Field(
        0.0, ge=0.0, le=10.0,
        description="Free-fall delay before motor ignition (informational).",
        **audience("operator"))

    # ----- Ship launch (R3.8.5) — vessel + canister --------------------------
    deck_altitude_m: float = Field(
        0.0, ge=0.0, le=200.0,
        description="Deck height above MSL (m).",
        **audience("operator"))
    vessel_heading_deg: float = Field(
        0.0, ge=-360.0, le=720.0,
        description="Vessel compass heading (deg). 0° = due north.",
        **audience("operator"))
    vessel_speed_mps: float = Field(
        0.0, ge=0.0, le=30.0,
        description="Vessel surface velocity along its heading (m/s).",
        **audience("operator"))
    vessel_pitch_deg: float = Field(
        0.0, ge=-30.0, le=30.0,
        description="Vessel pitch (bow up positive) at canister-fire instant.",
        **audience("operator"))
    vessel_roll_deg: float = Field(
        0.0, ge=-45.0, le=45.0,
        description="Vessel roll (starboard down positive) at canister-fire.",
        **audience("operator"))
    canister_eject_velocity_mps: float = Field(
        0.0, ge=0.0, le=80.0,
        description="Cold-launch eject velocity along the launcher body +X.",
        **audience("operator"))
    launcher_elevation_deg: float = Field(
        90.0, ge=0.0, le=90.0,
        description="Launcher elevation from horizontal (90° = vertical).",
        **audience("operator"))
    launcher_azimuth_deg: float = Field(
        0.0, ge=-360.0, le=720.0,
        description="Launcher azimuth from vessel heading (0° = bow forward).",
        **audience("operator"))

    # ----- J-R7.21.14 — v2.1 launcher taxonomy (10-archetype enum) ----------
    # Mirrors `shared/schemas/universal_spec_v2_1_launcher.json` and the
    # registry order in `core_cpp/src/sim/launchers/launcher_registrations.cpp`.
    # The wizard's Page 2.3 LauncherTypePicker (J-R7.21.15) writes this
    # field; the simulator's RunRequest.launch_mode plumbing forwards it
    # to `jihad_py.launchers.create(launcher_type, launcher_config)` when
    # both are present (J-R7.21.16+).
    launcher_type: Optional[
        Literal[
            "free_body",
            "rail",
            "tube",
            "soft_tube",
            "canister_vls",
            "silo",
            "tel",
            "tower",
            "aircraft_pylon",
            "aircraft_rail",
        ]
    ] = Field(
        None,
        description=(
            "v2.1 — canonical 10-archetype launcher selector. None ⇒ legacy "
            "behaviour (mode + flat carrier_*/vessel_* fields drive the "
            "initial-condition path). When set, the chosen archetype's "
            "Config struct is built from `launcher_config` and forwarded "
            "to the registered C++ ILauncherModel subclass."
        ),
        **audience("operator"),
    )
    launcher_config: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "v2.1 — per-archetype configuration bag forwarded verbatim to "
            "`jihad_py.launchers.create(launcher_type, launcher_config)`. "
            "The full per-archetype JSON schema is registered at runtime "
            "by JIHAD_REGISTER_LAUNCHER and surfaces via "
            "`jihad_py.launchers.list()` for the wizard form generator. "
            "Inner keys are type-checked at the boundary by Rule #79 "
            "(see `missions_launcher_inner_types.validate_launcher_config`) "
            "— typos reject loud (HTTP 422) instead of silently falling "
            "back to the C++ ``parse_config`` defaults."
        ),
        **audience("operator"),
    )

    # ─── J-G3.RULE79.LAUNCHER — Opaque Field Discipline (Rule #79) ──────────
    #
    # Run-wire sibling of ``SimulationScenarioLaunchModeSpec`` (persistence). Both
    # specs forward identical key shapes to the C++ side via
    # ``presets.build_simulator`` + ``jihad_py.launchers.create``, so
    # the typed schema is shared (Rule #23 — single dispatcher in
    # ``missions_launcher_inner_types``).
    #
    # Same dispatch pattern as the persistence-side validator: the
    # discriminator lives on the SAME spec instance (`self.launcher_type`)
    # so we MUST run after per-field checks — ``@model_validator(mode=
    # "after")`` not ``@field_validator("launcher_config")``.
    # ─────────────────────────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_launcher_config_inner(self) -> "LaunchModeSpec":
        """Rule #79 — type-check ``launcher_config`` against the
        per-archetype schema picked by ``launcher_type``."""
        from . import missions_launcher_inner_types as _launcher
        _launcher.validate_launcher_config(
            self.launcher_config, self.launcher_type,
        )
        return self


# ---------------------------------------------------------------------------
# J-R3.7.4 — Propulsion override (host Simulator wiring).
#
# The wizard's Stage 1.3 composer (Page13Stages.vue + PropulsionComposerPane)
# already lets the operator choose ``kind = solid | liquid | hybrid`` for ΔV
# preview. Pre-J-R3.7.4 that choice never reached ``/api/runs`` — every run
# rebuilt a solid ``PropulsionModel`` from the preset's CSV thrust curve.
#
# These DTOs carry the per-stage choice through to ``presets.build_simulator``
# which delegates to :mod:`propulsion_factory` to pre-bake the real
# ``LiquidEngine`` / ``HybridEngine`` `.step()` loop into a thrust+mdot
# curve that ``PropulsionModel`` can consume. The Simulator main loop is
# unchanged.
#
# Honest scope: the throttle / oxidizer profile is fixed BEFORE the run
# starts (constant ``throttle_command`` / ``oxidizer_flow_command_kg_s``).
# Real-time GNC throttle authority is a separate DAL-A integration (R2
# Hardware-First) and remains blocked on an independent reviewer.
#
# @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
# ---------------------------------------------------------------------------
class LiquidThrottleProfile(BaseModel):
    """Time-indexed throttle waveform for the liquid-engine pre-bake.

    Closes the second half of R3.7 Acceptance: *"Liquid throttle command
    from mission file → the engine responds"*. The original
    :class:`LiquidPropulsionOverride.throttle_command` is a scalar held
    flat across the entire burn, which cannot represent realistic
    mission profiles (descent throttle-down, coast-restart bucket,
    Falcon-9-style ascent dip). This profile is sampled per pre-bake
    tick and pushed into ``LiquidEngineInputs.throttle_command``, so
    the engine's existing slew limiter (``throttle_rate_per_s``),
    pump-spool lag, and ``min_throttle`` cutoff all stay in effect.

    Two interpolation modes:

      * ``"zoh"`` — zero-order hold (step). The throttle held constant
        until the *next* waypoint, then steps instantly. Most realistic
        for mission-file commands (a real FCS commands a value and
        leaves it there until the next event).
      * ``"linear"`` — linear interpolation between adjacent waypoints.
        Useful for representing a smooth ramp directly, without
        relying on the engine's slew limiter to do the smoothing.

    Outside the profile window the throttle is held at the boundary
    value (clamped to the first sample for ``t < time_s[0]``, the
    last sample for ``t > time_s[-1]``). Callers that want a sharp
    end-of-burn cutoff should append a trailing ``(t_end, 0.0)``
    waypoint explicitly.

    Validation invariants (enforced at request-time so the engine
    never sees a malformed profile):
      * ``time_s`` and ``throttle`` are equal-length, ≥ 2 samples.
      * ``time_s[0] == 0.0`` (anchors the burn to ignition).
      * ``time_s`` strictly monotonic increasing.
      * Every ``throttle ∈ [0, 1]``.
      * No more than 256 waypoints — large profiles likely indicate a
        client trying to emulate closed-loop control; that's a separate
        DAL-A path (real-time GNC throttle authority is still blocked
        on Hardware-First reviewer).

    @req SR-PROP-THROTTLE-001
    """

    time_s: List[float] = Field(
        ...,
        min_length=2,
        max_length=256,
        description="Monotonic-increasing time stamps (s). Must start at 0.0.",
        **audience("operator"),
    )
    throttle: List[float] = Field(
        ...,
        min_length=2,
        max_length=256,
        description="Per-waypoint throttle command in [0, 1].",
        **audience("operator"),
    )
    interp: Literal["zoh", "linear"] = Field(
        "zoh",
        description=(
            "Inter-sample policy: 'zoh' = step (mission-file-style), "
            "'linear' = ramp between adjacent waypoints."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_profile_invariants(self):
        if len(self.time_s) != len(self.throttle):
            raise ValueError(
                "LiquidThrottleProfile: time_s and throttle must be the "
                f"same length (got {len(self.time_s)} vs {len(self.throttle)}).",
            )
        if self.time_s[0] != 0.0:
            raise ValueError(
                "LiquidThrottleProfile: time_s[0] must be 0.0 (profile is "
                "indexed from ignition).",
            )
        for i in range(1, len(self.time_s)):
            if self.time_s[i] <= self.time_s[i - 1]:
                raise ValueError(
                    "LiquidThrottleProfile: time_s must be strictly "
                    f"monotonic; saw time_s[{i-1}]={self.time_s[i-1]} "
                    f">= time_s[{i}]={self.time_s[i]}.",
                )
        for i, v in enumerate(self.throttle):
            if not (0.0 <= v <= 1.0):
                raise ValueError(
                    f"LiquidThrottleProfile: throttle[{i}]={v} out of "
                    "[0, 1] range.",
                )
        return self


class LiquidPropulsionOverride(BaseModel):
    """Liquid-engine spec carried in :class:`RunRequest`."""

    name: str = Field("liquid", max_length=64, **audience("operator"))
    mode: Literal["pressure_fed", "pump_fed"] = Field(
        "pressure_fed", **audience("operator")
    )
    nominal_thrust_sl_N: float = Field(..., gt=0.0, le=1.0e7, **audience("operator"))
    nominal_thrust_vac_N: float = Field(..., gt=0.0, le=1.0e7, **audience("operator"))
    isp_sl_s: float = Field(..., gt=0.0, le=480.0, **audience("operator"))
    isp_vac_s: float = Field(..., gt=0.0, le=480.0, **audience("operator"))
    min_throttle: float = Field(0.40, ge=0.0, lt=1.0, **audience("operator"))
    max_throttle: float = Field(1.00, gt=0.0, le=1.0, **audience("operator"))
    throttle_rate_per_s: float = Field(5.0, ge=0.0, le=100.0, **audience("operator"))
    pump_spool_tau_s: float = Field(
        0.0,
        ge=0.0,
        le=5.0,
        description="PumpFed only — first-order spool lag (s). 0 ⇒ ideal pressure-fed response.",
        **audience("operator"),
    )
    mixture_ratio: float = Field(2.30, gt=0.0, le=10.0, **audience("operator"))
    nominal_chamber_pressure_Pa: float = Field(
        2.0e6, gt=0.0, le=2.5e8, **audience("operator")
    )
    throat_area_m2: float = Field(5.0e-4, gt=0.0, le=10.0, **audience("operator"))
    thrust_coefficient_cf: float = Field(1.55, gt=0.0, le=2.5, **audience("operator"))
    throttle_command: float = Field(
        1.0,
        ge=0.0,
        le=1.0,
        description=(
            "Pre-baked throttle command held constant across the burn. "
            "Will be clamped to [min_throttle, max_throttle] inside the "
            "engine; below min_throttle the engine refuses to sustain. "
            "Ignored when ``throttle_profile`` is set."
        ),
        **audience("operator"),
    )
    throttle_profile: Optional[LiquidThrottleProfile] = Field(
        None,
        description=(
            "Time-indexed throttle waveform (J-R3.7.4-THROTTLE). When "
            "present, the pre-bake samples this profile per tick and "
            "supersedes the scalar ``throttle_command``. The engine's "
            "slew limiter and ``min_throttle`` cutoff still apply — the "
            "profile is *commanded* throttle, not *actual*. Legacy "
            "scalar path is bit-exact preserved when this field is None."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_invariants(self):
        if self.nominal_thrust_vac_N < self.nominal_thrust_sl_N:
            raise ValueError(
                "LiquidPropulsionOverride: nominal_thrust_vac_N must be "
                ">= nominal_thrust_sl_N (vacuum thrust is always >= SL).",
            )
        if self.isp_vac_s < self.isp_sl_s:
            raise ValueError(
                "LiquidPropulsionOverride: isp_vac_s must be >= isp_sl_s.",
            )
        if self.max_throttle <= self.min_throttle:
            raise ValueError(
                "LiquidPropulsionOverride: max_throttle must be > min_throttle.",
            )
        return self


class HybridPropulsionOverride(BaseModel):
    """Hybrid-engine spec carried in :class:`RunRequest`."""

    name: str = Field("hybrid", max_length=64, **audience("operator"))
    fuel_density_kg_m3: float = Field(920.0, gt=0.0, le=5000.0, **audience("operator"))
    grain_outer_radius_m: float = Field(..., gt=0.0, le=2.0, **audience("operator"))
    grain_length_m: float = Field(..., gt=0.0, le=20.0, **audience("operator"))
    initial_port_radius_m: float = Field(..., gt=0.0, le=2.0, **audience("operator"))
    regression_a_m_s: float = Field(9.1e-5, gt=0.0, le=1.0e-2, **audience("operator"))
    regression_n: float = Field(0.65, gt=0.0, le=1.0, **audience("operator"))
    regression_m: float = Field(0.0, ge=-1.0, le=1.0, **audience("operator"))
    isp_sl_lean_s: float = Field(200.0, gt=0.0, le=380.0, **audience("operator"))
    isp_sl_design_s: float = Field(240.0, gt=0.0, le=380.0, **audience("operator"))
    isp_sl_rich_s: float = Field(220.0, gt=0.0, le=380.0, **audience("operator"))
    isp_vac_lean_s: float = Field(230.0, gt=0.0, le=380.0, **audience("operator"))
    isp_vac_design_s: float = Field(270.0, gt=0.0, le=380.0, **audience("operator"))
    isp_vac_rich_s: float = Field(250.0, gt=0.0, le=380.0, **audience("operator"))
    of_lean: float = Field(3.0, gt=0.0, le=20.0, **audience("operator"))
    of_design: float = Field(6.0, gt=0.0, le=20.0, **audience("operator"))
    of_rich: float = Field(9.0, gt=0.0, le=20.0, **audience("operator"))
    max_ox_flow_kg_s: float = Field(..., gt=0.0, le=1000.0, **audience("operator"))
    oxidizer_flow_command_kg_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1000.0,
        description=(
            "Pre-baked oxidizer flow command. None ⇒ max_ox_flow_kg_s "
            "(full throttle). Will be clamped by the engine to "
            "[0, max_ox_flow_kg_s]."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_invariants(self):
        if self.initial_port_radius_m >= self.grain_outer_radius_m:
            raise ValueError(
                "HybridPropulsionOverride: initial_port_radius_m must be "
                "< grain_outer_radius_m (grain has zero web otherwise).",
            )
        if not (self.of_lean < self.of_design < self.of_rich):
            raise ValueError(
                "HybridPropulsionOverride: of_lean < of_design < of_rich required.",
            )
        return self


class AirBreathingPropulsionOverride(BaseModel):
    """Turbofan / turbojet performance-deck spec carried in :class:`RunRequest`.

    J-PROP.B.4 — unlike liquid/hybrid (which pre-bake a static curve), the
    air-breathing deck is a LIVE ``AirBreathingDeckEngine`` (IPropulsionSource)
    handed to the simulator, so its thrust responds to the commanded throttle
    each tick (the basis for the separate autothrottle / speed-hold plan).

    The optional deck coefficients default to the engine-class presets in
    ``air_breathing_deck.cpp`` (``turbofan_deck_spec`` / ``turbojet_deck_spec``)
    when left ``None`` — so the wizard need only supply ``max_thrust_n``.
    """

    name: str = Field("airbreathing", max_length=64, **audience("operator"))
    max_thrust_n: float = Field(
        ...,
        gt=0.0,
        le=1.0e6,
        description="Sea-level static thrust at 100% throttle (datasheet, Rule #19).",
        **audience("operator"),
    )
    idle_throttle: float = Field(
        0.15, ge=0.0, le=1.0,
        description="Throttle floor while running; commanded 0 ⇒ engine off.",
        **audience("operator"),
    )
    tsfc_kg_per_n_s: Optional[float] = Field(
        None, gt=0.0, le=1.0e-3,
        description=(
            "Thrust-specific fuel consumption. None ⇒ engine-class default. "
            "Consumer: py_glue/tests/test_air_breathing_deck.py + propulsion "
            "deck calibration notebooks (advanced engine-class override)."
        ),
        **audience("expert"),
    )
    lapse_exponent: Optional[float] = Field(
        None, ge=0.0, le=2.0,
        description=(
            "(rho/rho0)^n altitude lapse. None ⇒ engine-class default. "
            "Consumer: py_glue/tests/test_air_breathing_deck.py altitude-lapse "
            "regression + deck calibration notebooks."
        ),
        **audience("expert"),
    )
    ram_coeff_per_mach: Optional[float] = Field(
        None, ge=-1.0, le=2.0,
        description=(
            "ram(M)=1+c*M. None ⇒ engine-class default (0 fan, >0 jet). "
            "Consumer: py_glue/tests/test_air_breathing_deck.py + deck "
            "calibration notebooks (ram-rise tuning, researcher use)."
        ),
        **audience("expert"),
    )
    ram_max: float = Field(
        2.5, ge=1.0, le=10.0, description="Cap on the ram factor.",
        **audience("operator"),
    )


class AirBreathingPhysicsOverride(BaseModel):
    """Physics ramjet / scramjet (R10) reference-geometry override (J-PROP.A.4).

    Attaches a LIVE ``RamjetEngineSource`` / ``ScramjetEngineSource`` (full
    inlet→air-capture→combustor→nozzle thermo model) to the simulator — thrust
    is flight-condition dependent (a ramjet needs Mach 2+, a scramjet Mach 5+;
    both need a booster to reach ignition). ``capture_area_m2`` sizes the inlet
    (the dominant thrust knob); the rest is the published reference geometry
    (Meteor-class ramjet / X-43A-class scramjet). Fuel = ``propellant_mass_kg``.

    NOTE: these are ``design_only`` models (R10, not flight-validated) — usable
    for sim what-if, not a flight binary (Rule #6 — MOCK_DEBT
    ramjet-scramjet-orphan-runtime).
    """

    name: str = Field(
        "airbreathing_physics", max_length=64, **audience("operator")
    )
    capture_area_m2: float = Field(
        ...,
        gt=0.0,
        le=10.0,
        description="Inlet capture area (m²) — sizes ingested air mass flow ⇒ thrust.",
        **audience("operator"),
    )


class PropulsionOverride(BaseModel):
    """Discriminated envelope: pick exactly one of liquid / hybrid / turbofan / turbojet.

    Solid stays on the legacy ``PropulsionModel(CSV curve)`` path — no
    override is needed since the preset already supplies the thrust
    curve. ``kind`` is the discriminator; the matching nested object
    must be populated, the others must be null. Liquid/hybrid pre-bake a
    curve; turbofan/turbojet attach a LIVE deck engine (J-PROP.B.4).
    """

    kind: Literal["liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"] = (
        Field(..., **audience("operator"))
    )
    propellant_mass_kg: float = Field(
        ...,
        gt=0.0,
        le=5.0e5,
        description=(
            "Propellant mass loaded into the engine before ignition. "
            "For Hybrid this is the OXIDIZER mass; fuel mass is "
            "derived from the grain geometry. For turbofan/turbojet/ramjet/"
            "scramjet this is the FUEL mass (air is free — Rule #2)."
        ),
        **audience("operator"),
    )
    liquid: Optional[LiquidPropulsionOverride] = Field(None, **audience("operator"))
    hybrid: Optional[HybridPropulsionOverride] = Field(None, **audience("operator"))
    airbreathing: Optional[AirBreathingPropulsionOverride] = Field(
        None, **audience("operator")
    )
    physics: Optional[AirBreathingPhysicsOverride] = Field(None, **audience("operator"))
    dt: float = Field(
        DEFAULT_SIM_DT_S,
        gt=0.0,
        le=1.0,
        description=(
            "Forward-Euler step size used during the offline pre-bake. "
            "Smaller dt ⇒ smoother slew + finer regression-rate capture; "
            "0.01 s is plenty for tactical-class engines. "
            "Consumer: tools/regenerate_thrust_curves.py + py_glue/tests/"
            "test_propulsion_factory.py (pre-bake step size — researcher knob)."
        ),
        **audience("expert"),
    )
    max_duration_s: float = Field(
        600.0,
        gt=0.0,
        le=3600.0,
        description=(
            "Safety cap on the pre-bake loop. Real engines should run "
            "out of propellant well before this; the cap exists so a "
            "mistuned spec can't hang the request. "
            "Consumer: tools/regenerate_thrust_curves.py + py_glue/tests/"
            "test_propulsion_factory.py — safety ceiling, rarely tuned."
        ),
        **audience("expert"),
    )
    # ── J-MC.15-PHASE17-LN (2026-06-07) — thrust vector misalignment ──
    # OPTIONAL nominal misalignment of the thrust vector from the body
    # +X axis (pure axial). Defaults 0.0 ⇒ thrust along body +X (bit-
    # exact backward compat). Together with the new MC sigmas
    # `thrust_misalignment_pitch_sigma_deg` + `..._yaw_sigma_deg`, this
    # is the #2 source of control-loss in small tactical missiles
    # (the rocket flies in an arc instead of straight — AIAA-S-120A
    # § 5.2.4 — nozzle alignment ±0.5° typical, ±2° worst-case).
    #
    # The Simulator rotates the thrust scalar `thrust_res.thrust` into
    # a body-frame Vector3 before adding to `forces_body`:
    #   F_body = thrust · [cos(pitch)·cos(yaw), sin(yaw), -sin(pitch)·cos(yaw)]
    # When both angles are 0.0 the formula collapses to `forces_body(0) +=
    # thrust` (pre-J-MC.15-PHASE17-LN baseline preserved bit-exact —
    # Rule #20).
    #
    # Envelope ±2° covers the realistic adversarial range. Authoring
    # exceeds the band only when the MC dispersion tail draws a large
    # σ (rare); the C++ side also clamps for runtime safety.
    thrust_misalignment_pitch_deg: float = Field(
        default=0.0,
        ge=-2.0,
        le=2.0,
        description=(
            "Nominal pitch misalignment of the thrust vector (deg). "
            "Default 0.0 ⇒ pure axial (body +X). Positive = nose-up. "
            "Models nozzle-alignment tolerance + manufacturing skew. "
            "Envelope ±2° covers tactical-missile build tolerance + "
            "adversarial range. C++ wire via Simulator.set_thrust_misalignment."
        ),
        **audience("operator"),
    )
    thrust_misalignment_yaw_deg: float = Field(
        default=0.0,
        ge=-2.0,
        le=2.0,
        description=(
            "Nominal yaw misalignment of the thrust vector (deg). "
            "Default 0.0 ⇒ pure axial (body +X). Positive = nose-right "
            "(body +Y). Same envelope + rationale as the pitch variant."
        ),
        **audience("operator"),
    )

    # J-MC.15.THRUST-MOMENT-ARM — nozzle exit-plane station from nose.
    # Enables the thrust-misalignment moment arm in the simulator:
    # M = (nozzle_station - CG(t)) × F_lateral. None ⇒ auto-derive
    # from rocket geometry.length_m (nozzle at aft end) or 0.0 if
    # unavailable (bit-exact legacy, Rule #20).
    nozzle_exit_station_from_nose_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=50.0,
        description=(
            "Axial station of the nozzle exit plane measured from nose (m). "
            "Enables the thrust-misalignment moment arm in the simulator. "
            "None => auto-derive from rocket geometry.length_m (catalog) "
            "or 0.0 if unavailable (bit-exact legacy, Rule #20)."
        ),
        **audience("operator"),
    )

    # ── J-MC.PROPULSION.1 — Phase 17 N full multipliers ──────────────
    # The C++ PropulsionConfig.isp_multiplier scales `thrust` only
    # (mass_flow unchanged ⇒ effective Isp shifts). Default 1.0 ⇒
    # bit-exact baseline (Rule #20). MC sigma `isp_sigma_pct` perturbs
    # this per-trial via `_apply_mc_dispersions`. Envelope [0.5, 2.0]
    # gives the MC tail clamp + adversarial range.
    isp_multiplier: float = Field(
        default=1.0,
        ge=0.5,
        le=2.0,
        description=(
            "Per-trial ISP scaling factor. Wired to the C++ "
            "PropulsionConfig.isp_multiplier kwarg (J-MC.PROPULSION.1). "
            "Default 1.0 ⇒ bit-exact baseline. MC sigma "
            "`isp_sigma_pct` perturbs this per trial — typical ±2-5% σ "
            "for solid SRMs, ±1-3% for liquids."
        ),
        **audience("operator"),
    )
    # The C++ PropulsionConfig.burn_duration_multiplier scales the
    # thrust-curve burn_time_s per trial. Default 1.0 ⇒ bit-exact
    # baseline (Rule #20). MC sigma `burn_duration_sigma_pct` perturbs
    # per-trial via `_apply_mc_dispersions`. Envelope [0.5, 2.0] is
    # generous for adversarial sensitivity sweeps.
    burn_duration_multiplier: float = Field(
        default=1.0,
        ge=0.5,
        le=2.0,
        description=(
            "Per-trial burn-duration scaling factor. Wired to the C++ "
            "PropulsionConfig.burn_duration_multiplier kwarg (J-MC.PROPULSION.1). "
            "Default 1.0 ⇒ bit-exact baseline. MC sigma "
            "`burn_duration_sigma_pct` perturbs per trial — typical "
            "±3-8% σ for solid SRMs (propellant geometry + grain "
            "regression rate scatter)."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_kind_payload_match(self):
        # Exactly one nested payload must match `kind`; the others must be null.
        payloads = {
            "liquid": self.liquid,
            "hybrid": self.hybrid,
            "airbreathing": self.airbreathing,
            "physics": self.physics,
        }
        kind_to_field = {
            "liquid": "liquid",
            "hybrid": "hybrid",
            "turbofan": "airbreathing",
            "turbojet": "airbreathing",
            "ramjet": "physics",
            "scramjet": "physics",
        }
        want_field = kind_to_field[self.kind]
        if payloads[want_field] is None:
            raise ValueError(
                f"PropulsionOverride: kind={self.kind!r} requires "
                f"`{want_field}` payload.",
            )
        for field_name, value in payloads.items():
            if field_name != want_field and value is not None:
                raise ValueError(
                    f"PropulsionOverride: kind={self.kind!r} must not set "
                    f"`{field_name}`.",
                )
        return self


# ---------------------------------------------------------------------------
# J-R7.1.2 — GNC tuning param payloads (Phase B parameter wiring).
#
# Until R7.1.2 the four GNC backend ids forwarded by RunRequest carried
# only the *name* of the algorithm; every numeric tuning knob (PN gain,
# PID gains, LQR Q/R weights, EKF process/measurement noise, sensor
# noise multipliers, allocation mixer) was silently dropped — the
# wizard's slider panels were UX theatre. These four DTOs close that
# gap. Each field is Optional so a partially-tuned wizard run still
# falls back to the C++ canonical defaults; sending None for the whole
# block is bit-exact with every pre-R7.1.2 caller.
#
# @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
#       SR-ALLOC-WIRE-PARAMS-001
# ---------------------------------------------------------------------------
# SSOT-mirror of core_cpp guidance.hpp::PitchProgramConfig::kMaxSchedulePoints.
# 256 covers the dense Raj v4 BL5T1 reference table (132 knots) without
# downsampling while preserving a fixed bounded hot-path array (Rule #26).
_MAX_PITCH_SCHEDULE_POINTS = 256


class GuidanceParams(BaseModel):
    """Optional tuning knobs forwarded to the guidance factory.

    Consumed by ``gnc_factories.build_guidance_backend(name, params=...)``.
    All fields are independent of the backend id — the factory inspects
    only the keys relevant to the algorithm it instantiates and
    silently ignores the rest. The wizard's Stage 3.3 panel populates
    only the fields that match the selected guidance backend.
    """

    pn_gain: Optional[float] = Field(
        None,
        gt=2.0,
        le=10.0,
        description=(
            "Effective navigation ratio N for ProportionalNavigation / "
            "AugmentedPN guidance laws. Typical range 3-5; values AT OR "
            "below 2 are unstable (the homing loop's characteristic "
            "polynomial gains a positive real root at N = 2 exactly, so "
            "PN does not converge — hence STRICT `gt=2.0`, NOT `ge=2.0`. "
            "Pre-J-D5.PN-GAIN.1 the bound was `ge=2.0` and the comment "
            "said `N′ > 2`: the operator could set N = 2.0 exactly via "
            "curl/notebook bypassing the wizard, the schema accepted it, "
            "and the run silently produced an oscillatory homing loop "
            "with huge miss distance). Above 10 saturates any practical "
            "airframe. Zarchan Ch.6: a constant maneuver needs N≥3, a "
            "ramp target N>3, a parabolic target N=5 to null the miss "
            "(higher N also raises noise/parasitic miss). None ⇒ C++ "
            "default (PNConfig::N = 4.0)."
        ),
        **audience("operator"),
    )
    accel_cmd_max: Optional[float] = Field(
        None,
        gt=0.0,
        le=500.0,
        description=(
            "Maximum lateral acceleration command (m/s²). Caps only a "
            "law's acceleration_ned output. It changes the flown path only "
            "when the active controller selects that output; it does not "
            "limit a simultaneously emitted attitude_quaternion channel. "
            "None ⇒ C++ default (PNConfig::accel_cmd_max = 100.0)."
        ),
        **audience("operator"),
    )
    optimal_pn_n_prime: Optional[float] = Field(
        None,
        ge=2.0,
        le=10.0,
        description=(
            "Optimal-PN navigation ratio N' (Bryson 1969). Only "
            "consumed when guidance_backend=='optimal-pn'. None ⇒ C++ "
            "default (OptimalPnConfig::N_prime = 3.0)."
        ),
        **audience("operator"),
    )
    los_rate_filter_cutoff_hz: Optional[float] = Field(
        None,
        ge=0.0,
        le=500.0,
        description=(
            "Zarchan §8 fading-memory LOS-rate filter cutoff (Hz) for "
            "PN / APN — the canonical guidance noise-filter LAG. It is not "
            "consumed by PN-biased, which uses measured LOS rate directly. "
            "Recommended 5-20 Hz for tactical missiles to suppress "
            "tracker noise without limit-cycling. Bounded by "
            "docs/system/PHYSICAL_ENVELOPE.yaml::los-rate-filter-cutoff-hz. "
            "None (unset) ⇒ the run pipeline applies a realistic default "
            "(gnc_factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ = 5.0 Hz, "
            "Zarchan Ch.6 — a zero-lag guidance loop yields OPTIMISTIC miss). "
            "An explicit 0.0 disables the filter (deliberate zero-lag, "
            "design/debug only — the C++ PNConfig default stays 0.0 for "
            "regression/fixture parity, NOT the production run default). "
            "@req SR-GUI-LOS-FILTER-001."
        ),
        **audience("operator"),
    )
    pitch_program_mode: Optional[
        Literal["gravity-turn", "programmed", "tabulated"]
    ] = Field(
        None,
        description=(
            "Boost ascent pitch-program mode (guidance_backend=='pitch-program'). "
            "'gravity-turn' (default) aligns the thrust with the velocity vector "
            "so gravity turns the trajectory from the launch angle γ₀ (Zarchan "
            "Ch.12); 'programmed' ramps the commanded pitch linearly from γ₀ to "
            "pitch_program_burnout_pitch_deg over the rocket's motor burn time "
            "(open-loop θ(t) tilt program, Zarchan Ch.24); 'tabulated' follows a "
            "multi-point θ(t) lookup schedule "
            "(pitch_program_schedule_s / pitch_program_schedule_deg) with "
            "piecewise-linear interpolation and clamp-hold at the endpoints "
            "(Zarchan Ch.24 tabulated tilt program). Time is relative to boost "
            "start; θ is ABSOLUTE above horizon. γ₀ is seeded from "
            "RunRequest.launch_pitch_deg (Rule #41), NOT a hardcoded 45°. "
            "None ⇒ gravity-turn. @req SR-GUI-PITCHPROG-001 SR-GUI-PITCHPROG-002"
        ),
        **audience("operator"),
    )
    pitch_program_schedule_s: Optional[List[float]] = Field(
        None,
        description=(
            "Tabulated-mode θ(t) schedule sample times (s), relative to boost "
            "start. Strictly increasing, finite, ≤ 256 points (matches the C++ "
            "PitchProgramConfig::kMaxSchedulePoints capacity — no heap on the "
            "hot path, Rule #26). Must be the same length as "
            "pitch_program_schedule_deg. Only consumed when "
            "pitch_program_mode=='tabulated'. A schedule with < 2 valid points "
            "disables the mode and the law fails closed to a γ₀ hold "
            "(Rule #13). @req SR-GUI-PITCHPROG-002"
        ),
        **audience("operator"),
    )
    pitch_program_schedule_deg: Optional[List[float]] = Field(
        None,
        description=(
            "Tabulated-mode θ(t) schedule pitch values (deg above horizon), "
            "paired 1:1 with pitch_program_schedule_s. Each finite and bounded "
            "by the physical envelope [-90, 90] (Rule #32). Only consumed when "
            "pitch_program_mode=='tabulated'. @req SR-GUI-PITCHPROG-002"
        ),
        **audience("operator"),
    )
    pitch_program_bearing_schedule_deg: Optional[List[float]] = Field(
        None,
        description=(
            "Optional tabulated-mode yaw/bearing schedule (deg clockwise from "
            "north), sharing pitch_program_schedule_s knots. Used for dense "
            "legacy Raj psic.dat replay; omitted means the law keeps the "
            "existing target_bearing_deg/target-geometry bearing path."
        ),
        **audience("operator"),
    )

    @field_validator(
        "pitch_program_schedule_s",
        "pitch_program_schedule_deg",
        "pitch_program_bearing_schedule_deg",
    )
    @classmethod
    def _pitch_schedule_finite_and_bounded(
        cls, v: Optional[List[float]], info
    ) -> Optional[List[float]]:
        # Per-field guards (Rule #12/#32): finiteness, capacity, and — for the
        # pitch column — the physical [-90, 90]° envelope. Cross-field length +
        # monotonicity are checked in the model validator below.
        if v is None:
            return v
        if len(v) > _MAX_PITCH_SCHEDULE_POINTS:
            raise ValueError(
                f"{info.field_name} has {len(v)} points; the maximum is "
                f"{_MAX_PITCH_SCHEDULE_POINTS} "
                "(PitchProgramConfig::kMaxSchedulePoints)."
            )
        for i, x in enumerate(v):
            if not math.isfinite(x):
                raise ValueError(
                    f"{info.field_name}[{i}] is not finite ({x!r})."
                )
        if info.field_name == "pitch_program_schedule_deg":
            for i, x in enumerate(v):
                if x < -90.0 or x > 90.0:
                    raise ValueError(
                        f"pitch_program_schedule_deg[{i}] = {x} is outside the "
                        "physical envelope [-90, 90] deg (Rule #32)."
                    )
        return v

    @model_validator(mode="after")
    def _pitch_schedule_paired_and_monotonic(self) -> "GuidanceParams":
        # Cross-field invariants (Rule #74): the two schedule columns must be
        # present together, equal length, and have strictly increasing times.
        ts = self.pitch_program_schedule_s
        ps = self.pitch_program_schedule_deg
        bs = self.pitch_program_bearing_schedule_deg
        if ts is None and ps is None:
            if bs is not None:
                raise ValueError(
                    "pitch_program_bearing_schedule_deg requires "
                    "pitch_program_schedule_s and pitch_program_schedule_deg."
                )
            return self
        if (ts is None) != (ps is None):
            raise ValueError(
                "pitch_program_schedule_s and pitch_program_schedule_deg must "
                "be provided together (both or neither)."
            )
        if len(ts) != len(ps):
            raise ValueError(
                "pitch_program_schedule_s and pitch_program_schedule_deg must "
                f"have equal length ({len(ts)} != {len(ps)})."
            )
        if bs is not None and len(bs) != len(ts):
            raise ValueError(
                "pitch_program_bearing_schedule_deg must have the same length "
                f"as pitch_program_schedule_s ({len(bs)} != {len(ts)})."
            )
        for i in range(1, len(ts)):
            if ts[i] <= ts[i - 1]:
                raise ValueError(
                    "pitch_program_schedule_s must be strictly increasing; "
                    f"index {i} ({ts[i]}) <= index {i - 1} ({ts[i - 1]})."
                )
        return self
    pitch_program_burnout_pitch_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description=(
            "Programmed-mode target pitch above horizon (deg) reached at motor "
            "burnout. Only consumed when pitch_program_mode=='programmed'. "
            "Bounded by the physical envelope [-90, 90] (Rule #32). None ⇒ the "
            "factory DERIVES the burnout pitch from the rocket's thrust-accel + "
            "burn time + γ₀ via the gravity-turn ODE "
            "(gnc_factories._gravity_turn_burnout_pitch_deg, Rule #37), falling "
            "back to the raw C++ PitchProgramConfig::burnout_pitch_deg (45.0) "
            "ONLY when that rocket data is unavailable — 45° is the last-resort "
            "fallback, not the effective default."
        ),
        **audience("operator"),
    )
    bang_bang_lambda: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "Bang-Bang RCS sliding-surface gain λ (s = ẏ + λ·y; "
            "guidance_backend=='bang-bang', Wertz §18.6). Higher → more "
            "aggressive approach to the switching surface. None ⇒ C++ default "
            "(BangBangConfig::lambda = 0.5)."
        ),
        **audience("operator"),
    )
    bang_bang_u_max_mps2: Optional[float] = Field(
        None,
        gt=0.0,
        le=200.0,
        description=(
            "Bang-Bang RCS thrust acceleration when firing (m/s²). Should match "
            "the vehicle's RCS capability (pair with an rcs/blended allocator — "
            "Rule #18 guidance↔actuator). None ⇒ C++ default "
            "(BangBangConfig::U_max = 20.0)."
        ),
        **audience("operator"),
    )
    bang_bang_epsilon: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "Bang-Bang RCS dead-zone half-width ε on the switching surface "
            "(m/s). Larger → less chattering, worse settling; Wertz §18.6.3 "
            "recommends ε ≈ 0.02·U_max/λ for minimum-fuel. None ⇒ C++ default "
            "(BangBangConfig::epsilon = 0.4)."
        ),
        **audience("operator"),
    )
    # ── J-R7.GUIDANCE-PARAMS — the 5 backends that previously ran on bare
    # C++ defaults with no operator tunable (closes
    # MOCK_DEBT::guidance-config-params-ui-reach). Each None keeps the C++
    # default. ──────────────────────────────────────────────────────────
    clos_kp: Optional[float] = Field(
        None,
        gt=0.0,
        le=100.0,
        description=(
            "CLOS beam-rider proportional gain Kp (m/s² per metre of LOS-"
            "perpendicular offset; guidance_backend=='clos'). None ⇒ C++ "
            "default (ClosConfig::Kp = 5.0)."
        ),
        **audience("operator"),
    )
    clos_kd: Optional[float] = Field(
        None,
        ge=0.0,
        le=100.0,
        description=(
            "CLOS beam-rider derivative gain Kd (m/s² per (m/s) of offset "
            "rate). None ⇒ C++ default (ClosConfig::Kd = 2.5)."
        ),
        **audience("operator"),
    )
    igc_n: Optional[float] = Field(
        None,
        ge=2.0,
        le=10.0,
        description=(
            "Integrated guidance-control PN navigation gain N (fallback form "
            "when no K_igc matrix is supplied; guidance_backend=='igc'). "
            "None ⇒ C++ default (IgcConfig::N = 4.0)."
        ),
        **audience("operator"),
    )
    igc_angular_accel_max_rad_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=100.0,
        description=(
            "IGC angular-acceleration command limit (rad/s²). None ⇒ C++ "
            "default (IgcConfig::angular_accel_max = 10.0)."
        ),
        **audience("operator"),
    )
    impact_angle_n1: Optional[float] = Field(
        None,
        ge=2.0,
        le=10.0,
        description=(
            "Impact-angle guidance PN gain N₁ (Ryoo's optimal default 6 "
            "pairs with N₂=4 for the closed-form trajectory; "
            "guidance_backend=='impact-angle'). None ⇒ C++ default "
            "(ImpactAngleConfig::N1 = 6.0)."
        ),
        **audience("operator"),
    )
    impact_angle_n2: Optional[float] = Field(
        None,
        ge=2.0,
        le=10.0,
        description=(
            "Impact-angle correction gain N₂. None ⇒ C++ default "
            "(ImpactAngleConfig::N2 = 4.0)."
        ),
        **audience("operator"),
    )
    impact_angle_gamma_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description=(
            "Desired terminal flight-path angle in the vertical plane (deg; "
            "positive = climbing, negative = diving). Typical bunker-buster: "
            "-60° to -85°. Converted to radians for the C++ "
            "ImpactAngleConfig::gamma_desired_rad. None ⇒ C++ default "
            "(≈ -80° = -1.4 rad)."
        ),
        **audience("operator"),
    )
    smc_k: Optional[float] = Field(
        None,
        gt=0.0,
        le=500.0,
        description=(
            "Sliding-mode guidance robust-control gain K (m/s²; must exceed "
            "the supremum of the target's lateral maneuver accel; "
            "guidance_backend=='sliding-mode-guidance'). None ⇒ C++ default "
            "(SlidingModeGuidanceConfig::K = 50.0)."
        ),
        **audience("operator"),
    )
    smc_phi: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "Sliding-mode boundary-layer thickness Φ (rad/s) — sat(s/Φ) "
            "attenuates chattering. None ⇒ C++ default "
            "(SlidingModeGuidanceConfig::Phi = 0.05)."
        ),
        **audience("operator"),
    )
    pure_pursuit_k: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description=(
            "Pure-pursuit / lead-collision heading-rate gain K (rad/s; "
            "guidance_backend in {'pure-pursuit','lead-collision'}). Larger → "
            "faster turn, more command magnitude. None ⇒ C++ default "
            "(PurePursuitConfig::K = 2.0)."
        ),
        **audience("operator"),
    )
    # ── J-AIR.2/3 — glide / cruise law tunables (air-launch glide & cruise).
    # Each None keeps the C++ default. ──────────────────────────────────────
    lift_drag_ratio: Optional[float] = Field(
        None,
        ge=0.5,
        le=20.0,
        description=(
            "Equilibrium-glide lift-to-drag ratio for GlideGuidance "
            "(guidance_backend=='glide'). Sets the Sänger best-glide slope "
            "γ = atan(1/(L/D)); the law dives STEEPER onto a reachable target "
            "and falls back to this slope for max range. None ⇒ C++ default "
            "(GlideConfig::lift_drag_ratio = 3.0). @req SR-GUI-GLIDE-001"
        ),
        **audience("operator"),
    )
    cruise_altitude_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=30000.0,
        description=(
            "Cruise hold altitude (m AGL) for CruiseGuidance "
            "(guidance_backend=='cruise'). The law descends from the air-launch "
            "release altitude to this band, holds level (A3), then dives onto "
            "the target when horizontally close. None ⇒ capture the handoff "
            "altitude (CruiseConfig default). @req SR-GUI-CRUISE-001"
        ),
        **audience("operator"),
    )
    sea_skim_altitude_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=5000.0,
        description=(
            "Sea-skim cruise altitude (m) — a low terrain/sea-following hold "
            "altitude that overrides cruise_altitude_m when set (anti-ship / "
            "land-attack cruise profile). The missile descends to this band, "
            "cruises level, then pops to the terminal dive. None ⇒ unset "
            "(use cruise_altitude_m / the captured altitude). "
            "@req SR-GUI-CRUISE-001"
        ),
        **audience("operator"),
    )
    boost_alt_hold_altitude_m: Optional[float] = Field(
        120.0,
        ge=0.0,
        le=60000.0,
        description=(
            "Boost-phase climb / hold height above the launch site (m AGL) for "
            "BoostAltHoldGuidance "
            "(guidance_backend=='boost-alt-hold', the M130 _altitude_autopilot "
            "mirror). During powered ascent the q-bar-scaled PID lofts the nose "
            "to reach and hold this launch-relative height; the runtime adds the "
            "surveyed launch altitude when navigation reports MSL. The program's "
            "`burnout` guard then "
            "hands off to the terminal PN segment. Default 120 m ⇒ low-altitude "
            "tactical dash profile (matches the Qabthah1 catalog + Rule #20 "
            "cross-language default parity with BoostAltHoldConfig)."
            "@req SR-GUI-BOOSTALTHOLD-001"
        ),
        **audience("operator"),
    )
    boost_alt_hold_direct_fin_output: Optional[bool] = Field(
        None,
        description=(
            "BoostAltHoldGuidance output routing (J-BOOST-ALT-HOLD-CASCADE-ROUTE, "
            "Rule #18). None/false ⇒ cascade path — the accel_cmd_ned twin drives "
            "the autopilot+allocator like every other guidance law, keeping "
            "airframe-dependent gains in the control layer. true ⇒ direct fin "
            "write, reproducing the exact M130 _altitude_autopilot behaviour on "
            "airframes explicitly tuned for it (kp_per_qbar_kgf, cmd_limit_rad). "
            "Catalog-authored opt-in — default (cascade) is safe for arbitrary "
            "airframes. @req SR-GUI-BOOSTALTHOLD-002"
        ),
        **audience("operator"),
    )
    # ── J-M130-DIRECT-FIN-TUNING — PID gains for the quat-cmd / direct-fin path.
    # The M130 _altitude_autopilot PID uses these internally; None ⇒ C++ default
    # (kp=0.15075, ki=0.034, kd=0.25, cmd_limit_rad=0.174533). Only meaningful
    # when boost_alt_hold_direct_fin_output=True OR when cascade mode still
    # routes via quat_cmd (the default cascade path). ────────────────────────
    boost_alt_hold_kp: Optional[float] = Field(
        None,
        ge=0.001,
        le=2.0,
        description=(
            "Proportional gain for the M130-style altitude-hold PID "
            "(kp_per_qbar_kgf). Controls fin authority per unit q-bar and "
            "normalised altitude error. Default 0.15075 (M130 reference, tuned "
            "for Iyy≈0.5 kg·m²). Lighter airframes or wingless configs may "
            "need higher values (0.3-0.6). None ⇒ C++ default."
        ),
        **audience("operator"),
    )
    boost_alt_hold_ki: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description=(
            "Integral gain for the boost altitude-hold PID. Default 0.034. "
            "None ⇒ C++ default."
        ),
        **audience("operator"),
    )
    boost_alt_hold_kd: Optional[float] = Field(
        None,
        ge=0.0,
        le=2.0,
        description=(
            "Derivative gain for the boost altitude-hold PID. Default 0.25. "
            "None ⇒ C++ default."
        ),
        **audience("operator"),
    )
    boost_alt_hold_cmd_limit_rad: Optional[float] = Field(
        None,
        ge=0.01,
        le=1.0,
        description=(
            "PID output saturation limit (radians) for the boost altitude-hold. "
            "Default 0.174533 (10°). Raising this allows more aggressive loft. "
            "None ⇒ C++ default."
        ),
        **audience("operator"),
    )
    boost_alt_hold_k_rate_damp: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description=(
            "Inner body-pitch-rate damping gain (fin-cmd rad per rad/s) for the "
            "boost altitude-hold (J-QABTHAH1-BOOST-RATE-LOOP, Rule #105). Adds "
            "the artificial pitch damping M130 gets from its 4× inertia + wings; "
            "low-Iyy wingless airframes need it to kill the boost desaturation "
            "ring. Default 0.0 (inert). None ⇒ C++ default."
        ),
        **audience("operator"),
    )
    # ── J-M130-FIX3 — biased-PN + impact-angle knobs (PnBiasedGuidance). The
    # Bref loft mirror of m130_guidance.py::pn2. `pn_gain` (shared N) also
    # feeds this law. None ⇒ the C++ default (bit-exact, Rule #20). ──────────
    impact_angle_deg: Optional[float] = Field(
        None,
        ge=-89.0,
        le=89.0,
        description=(
            "Desired terminal flight-path angle (deg, up-positive; negative = "
            "diving onto the target) for PnBiasedGuidance "
            "(guidance_backend=='pn-biased', the M130 pn2 mirror). Seeds the "
            "Bref bias reference when the segment receives command authority "
            "so every integrated bias increment is physically applied. None ⇒ "
            "PnBiasedConfig default (-60°). "
            "@req SR-GUI-PNBIAS-001"
        ),
        **audience("operator"),
    )
    tau_bias_s: Optional[float] = Field(
        None,
        gt=0.0,
        le=60.0,
        description=(
            "Bref bias-decay time constant (s) for PnBiasedGuidance. Larger ⇒ a "
            "gentler, longer loft before the law settles into pure PN; smaller "
            "⇒ a faster convergence. None ⇒ PnBiasedConfig default (15 s). "
            "@req SR-GUI-PNBIAS-002"
        ),
        **audience("operator"),
    )
    # ── J-INFLUENCE.2 — accel-path guidance gains (Rule #99). These reach the
    # acceleration command consumed by the default three-loop / pid autopilot;
    # without them tuning was a silent backdoor (the attitude-path k_alt/k_vz/
    # k_gamma left the accel path with hard-coded literals). Each None keeps
    # the C++ default (0.5 / 1.5 / 2.0) ⇒ bit-exact backward-compat. ─────────
    k_alt_accel_mps2_per_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "Cruise altitude-hold accel-path gain (m/s² per metre of altitude "
            "error). Drives the vertical acceleration command consumed by the "
            "three-loop / pid autopilot. None ⇒ C++ default "
            "(CruiseConfig::k_alt_accel_mps2_per_m = 0.5)."
        ),
        **audience("operator"),
    )
    k_vz_accel_mps2_per_mps: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "Cruise altitude-hold accel-path damping gain (m/s² per m/s of "
            "climb rate). Twin of the attitude-path k_vz, drives the accel "
            "command consumed by the three-loop / pid autopilot. None ⇒ C++ "
            "default (CruiseConfig::k_vz_accel_mps2_per_mps = 1.5)."
        ),
        **audience("operator"),
    )
    k_gamma_accel: Optional[float] = Field(
        None,
        ge=0.0,
        le=20.0,
        description=(
            "Glide / cruise-dive γ-tracking accel-path gain (dimensionless, "
            "multiplied by g). Drives the perpendicular-lift correction in "
            "the acceleration command consumed by the three-loop / pid "
            "autopilot during the dive / equilibrium-glide phase. None ⇒ C++ "
            "default (GlideConfig / CruiseConfig::k_gamma_accel = 2.0)."
        ),
        **audience("operator"),
    )
    # ── J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
    # The Cruise/Glide/PnBiased laws each emit both an accel command AND an
    # attitude (quaternion) command; the accel-path gains above were exposed
    # earlier but the ATTITUDE-path gains stayed hidden — a Rule #36 provenance
    # gap. Consumed by ``gnc_factories._make_{glide,cruise,pn_biased}_config``.
    # Each field is Optional[float]; None ⇒ the C++ Config default so an
    # all-None GuidanceParams reproduces the pre-J-GUIDANCE-ATT-GAINS
    # trajectory byte-identical (Rule #20). Scoped names (``cruise_*`` /
    # ``glide_*`` / ``pn_biased_*``) because ``alpha_trim_deg`` has a different
    # canonical default in each law (Cruise=3°, Glide=4°, PnBiased=0°). ─────
    cruise_alpha_trim_deg: Optional[float] = Field(
        None,
        ge=-10.0,
        le=15.0,
        description=(
            "CruiseGuidance attitude-path baseline trim α (deg) the nose "
            "holds above the velocity vector for level-cruise lift; the "
            "altitude loop trims around it. None ⇒ C++ default "
            "(CruiseConfig::alpha_trim_deg = 3.0)."
        ),
        **audience("operator"),
    )
    cruise_k_alt: Optional[float] = Field(
        None,
        ge=0.0,
        le=0.05,
        description=(
            "CruiseGuidance attitude-path altitude-hold gain (rad α "
            "commanded per metre of altitude error). Twin of k_alt_accel_"
            "mps2_per_m for the attitude-tracking autopilot. None ⇒ C++ "
            "default (CruiseConfig::k_alt = 0.002)."
        ),
        **audience("operator"),
    )
    cruise_k_vz: Optional[float] = Field(
        None,
        ge=0.0,
        le=0.5,
        description=(
            "CruiseGuidance attitude-path climb-rate damping gain (rad α "
            "commanded per m/s of climb rate). Twin of k_vz_accel_mps2_"
            "per_mps for the attitude-tracking autopilot. None ⇒ C++ "
            "default (CruiseConfig::k_vz = 0.02)."
        ),
        **audience("operator"),
    )
    cruise_k_i: Optional[float] = Field(
        None,
        ge=0.0,
        le=0.01,
        description=(
            "CruiseGuidance integral-as-trim gain (rad α per metre·s). 0 ⇒ "
            "pure PD (bit-exact legacy). > 0 ⇒ the altitude-hold integral "
            "winds the steady-state trim α up so a vehicle whose autopilot "
            "CAN track holds altitude with no offset (vertical twin of the "
            "autothrottle's integral-as-trim). None ⇒ C++ default "
            "(CruiseConfig::k_i = 0.0)."
        ),
        **audience("operator"),
    )
    glide_alpha_trim_deg: Optional[float] = Field(
        None,
        ge=-10.0,
        le=20.0,
        description=(
            "GlideGuidance attitude-path baseline trim α (deg) the nose "
            "holds above the velocity vector to generate glide lift. The γ "
            "loop trims around this baseline. None ⇒ C++ default "
            "(GlideConfig::alpha_trim_deg = 4.0)."
        ),
        **audience("operator"),
    )
    glide_k_gamma: Optional[float] = Field(
        None,
        ge=0.0,
        le=5.0,
        description=(
            "GlideGuidance attitude-path γ-tracking gain (dimensionless): "
            "extra α commanded per radian of γ error. Higher ⇒ stiffer "
            "glide-slope hold. Bounded so a transient never commands a "
            "stalling α. None ⇒ C++ default (GlideConfig::k_gamma = 0.5)."
        ),
        **audience("operator"),
    )
    pn_biased_alpha_trim_deg: Optional[float] = Field(
        None,
        ge=-10.0,
        le=15.0,
        description=(
            "PnBiasedGuidance nose trim added to the commanded elevation "
            "(deg). None ⇒ C++ default (PnBiasedConfig::alpha_trim_deg = 0.0)."
        ),
        **audience("operator"),
    )
    pn_biased_k_att_rad_per_mps2: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description=(
            "PnBiasedGuidance attitude-twin influence (rad of nose-elevation "
            "bias per m/s² of commanded perpendicular accel). Rule #99 mirror "
            "of the accel command onto the attitude autopilot. None ⇒ C++ "
            "default (PnBiasedConfig::k_att_rad_per_mps2 = 0.02)."
        ),
        **audience("operator"),
    )
    pn_biased_att_bias_limit_rad: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.57,
        description=(
            "PnBiasedGuidance attitude-twin bias envelope (rad) so a "
            "saturated a_com cannot fold the nose past a sane AoA proxy "
            "(Rule #32 stall guard). None ⇒ C++ default "
            "(PnBiasedConfig::att_bias_limit_rad = 0.349 ≈ 20°)."
        ),
        **audience("operator"),
    )


class ControlParams(BaseModel):
    """Optional tuning knobs forwarded to the autopilot factory.

    Consumed by ``gnc_factories.build_autopilot_backend(name, params=...)``.
    The factory branches on backend id and consumes only the relevant
    sub-block (e.g. ``pid_gains`` for ``pid-cascade``, ``lqr_q`` /
    ``lqr_r`` for ``lqr``). Untouched sub-blocks fall through to the
    C++ canonical defaults.
    """

    pid_kp: Optional[float] = Field(
        None,
        ge=0.0,
        le=1000.0,
        description=(
            "Outer-loop proportional gain for pid-cascade. None ⇒ "
            "C++ default (PIDCascadeParams)."
        ),
        **audience("operator"),
    )
    pid_ki: Optional[float] = Field(
        None,
        ge=0.0,
        le=1000.0,
        description="Outer-loop integral gain for pid-cascade.",
        **audience("operator"),
    )
    pid_kd: Optional[float] = Field(
        None,
        ge=0.0,
        le=1000.0,
        description="Outer-loop derivative gain for pid-cascade.",
        **audience("operator"),
    )
    # J-UI-REACH-PH1.2 — Per-axis PID rate-loop overrides. The C++
    # ``PIDCascadeParams`` already exposes ``Kp/Ki/Kd_rate_{pitch,yaw,roll}``
    # individually; the pre-fix wire (`_apply_pid_gains`) broadcast the
    # single ``pid_kp/ki/kd`` triple to all 3 axes. These fields let the
    # operator override one axis while leaving the broadcast value on the
    # others (None ⇒ fall through to `pid_kp/ki/kd` ⇒ fall through to
    # the C++ canonical default — three precedence levels, all bit-exact
    # backward compatible when omitted). Surface: Page 3.4 collapsible
    # "Per-axis tuning" section with inline numeric inputs.
    # Same Rule #32 envelope as the broadcast triple (ge=0, le=1000).
    kp_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Pitch-rate Kp override (rad/s per rad). None ⇒ pid_kp ⇒ C++ default.",
        **audience("operator"),
    )
    ki_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Pitch-rate Ki override. None ⇒ pid_ki ⇒ C++ default.",
        **audience("operator"),
    )
    kd_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Pitch-rate Kd override. None ⇒ pid_kd ⇒ C++ default.",
        **audience("operator"),
    )
    kp_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Yaw-rate Kp override (rad/s per rad). None ⇒ pid_kp ⇒ C++ default.",
        **audience("operator"),
    )
    ki_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Yaw-rate Ki override. None ⇒ pid_ki ⇒ C++ default.",
        **audience("operator"),
    )
    kd_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Yaw-rate Kd override. None ⇒ pid_kd ⇒ C++ default.",
        **audience("operator"),
    )
    kp_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Roll-rate Kp override (rad/s per rad). None ⇒ pid_kp ⇒ C++ default.",
        **audience("operator"),
    )
    ki_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Roll-rate Ki override. None ⇒ pid_ki ⇒ C++ default.",
        **audience("operator"),
    )
    kd_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Roll-rate Kd override. None ⇒ pid_kd ⇒ C++ default.",
        **audience("operator"),
    )
    # J-UI-REACH-PH2.1 — Outer attitude-loop tuning (cascade middle layer).
    # The C++ ``PIDCascadeParams`` exposes per-axis attitude-loop gains
    # (``K_att_{pitch,yaw,roll}`` + integral gains + anti-windup clamps +
    # leak) but pre-PH2.1 there was NO Pydantic wire — operators could
    # only tune the INNER rate loop (`pid_kp/ki/kd` + per-axis P1.2).
    # The attitude loop is the structural-SS-error closer
    # (Franklin-Powell-Emami-Naeini §7.4): the cascade structurally
    # cannot drive steady-state attitude error to zero on a damped plant
    # without integral action HERE. Default ``None`` ⇒ C++ defaults
    # (K_att_*=4.0, K_att_i_*=0.0, omega_cmd_max=5.0,
    #  att_integrator_clamp={1,1,1}, att_integrator_leak_hz=0.0) ⇒
    # bit-exact pre-PH2.1 path (Rule #20). Surface: Page 3.4 collapsible
    # "Attitude-loop tuning" panel below the per-axis rate panel.
    #
    # ── Mid-loop attitude P gains (per axis) ───────────────────────────
    k_att_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Outer-loop attitude P gain pitch (rad/s per rad of attitude "
            "error). None ⇒ C++ default 4.0."
        ),
        **audience("operator"),
    )
    k_att_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Outer-loop attitude P gain yaw. None ⇒ C++ default 4.0.",
        **audience("operator"),
    )
    k_att_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Outer-loop attitude P gain roll. None ⇒ C++ default 4.0.",
        **audience("operator"),
    )
    # ── Mid-loop attitude I gains (anti-windup integrator) ─────────────
    k_att_i_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Outer-loop attitude integral gain pitch (rad/s per rad·s of "
            "integrated attitude error). 0 ⇒ pure-P legacy path. Typical "
            "canonical-plant tuning: 1.0..3.0. None ⇒ C++ default 0.0."
        ),
        **audience("operator"),
    )
    k_att_i_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Outer-loop attitude integral gain yaw. None ⇒ C++ default 0.0.",
        **audience("operator"),
    )
    k_att_i_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Outer-loop attitude integral gain roll. None ⇒ C++ default 0.0.",
        **audience("operator"),
    )
    # ── Attitude integrator anti-windup clamps (per axis, rad·s) ───────
    att_integrator_clamp_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Attitude integrator clamp roll (rad·s). Caps the accumulated "
            "integrator state so a saturated controller does not wind up. "
            "None ⇒ C++ default 1.0."
        ),
        **audience("operator"),
    )
    att_integrator_clamp_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Attitude integrator clamp pitch (rad·s). None ⇒ C++ default 1.0.",
        **audience("operator"),
    )
    att_integrator_clamp_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Attitude integrator clamp yaw (rad·s). None ⇒ C++ default 1.0.",
        **audience("operator"),
    )
    # ── Leaky-integrator leak rate (Hz) ────────────────────────────────
    att_integrator_leak_hz: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Attitude integrator leak rate (Hz). 0 ⇒ pure integrator "
            "(pole at origin). > 0 makes the integrator leaky: pole at "
            "−2π·leak_hz. Industry convention (PX4 attitude PID, Ardupilot) "
            "≈ plant damping bandwidth (~0.08 Hz for canonical plant). "
            "Makes Bode/Nichols GM measurement well-defined. None ⇒ C++ "
            "default 0.0 (pure integrator)."
        ),
        **audience("operator"),
    )
    # ── Attitude rate-command saturation (rad/s) ───────────────────────
    omega_cmd_max: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Outer-loop commanded body-rate saturation (rad/s). The "
            "attitude loop output is clamped to this magnitude before "
            "feeding the rate loop. Raise for high-bandwidth tracking; "
            "lower for fragile airframes. None ⇒ C++ default 5.0."
        ),
        **audience("operator"),
    )
    # ── Attitude anti-windup back-calculation (expert) ─────────────────
    # Excluded from the Page 3.4 operator UI per plan §6 Phase 2.1:
    # back-calculation is a rare workflow — operators set the clamp +
    # leak above and accept the legacy conditional-rollback. Researchers
    # tuning a stiff airframe use these via the API.
    # Consumer: py_glue/tests/test_pid_anti_windup_*.py + advanced
    # research notebooks. Registered in EXPERT_PARAMS.yaml.
    kaw_att_back_calc_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Attitude integrator anti-windup back-calculation gain roll. "
            "0 ⇒ legacy conditional rollback (the operator-acceptable "
            "default). > 0 corrects the integrator toward the saturated "
            "output: omega_int += Kaw · (u_sat − u_unsat) · dt. "
            "Consumer: py_glue/tests/test_pid_anti_windup_back_calc.py + "
            "advanced anti-windup tuning research (rare workflow — defaults "
            "cover 99% of operators)."
        ),
        **audience("expert"),
    )
    kaw_att_back_calc_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Attitude integrator anti-windup back-calculation gain pitch. "
            "Consumer: py_glue/tests/test_pid_anti_windup_back_calc.py + "
            "advanced anti-windup tuning research."
        ),
        **audience("expert"),
    )
    kaw_att_back_calc_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Attitude integrator anti-windup back-calculation gain yaw. "
            "Consumer: py_glue/tests/test_pid_anti_windup_back_calc.py + "
            "advanced anti-windup tuning research."
        ),
        **audience("expert"),
    )
    # J-UI-REACH-PH2.2 — Rate-loop filter + saturation + clamp tuning.
    # Pre-PH2.2 the wizard exposed only the PID gains (P1.2 + PH2.1 rate
    # P/I/D + attitude P/I); the rate-loop's LPF on the gyro measurement
    # and the per-axis moment saturation + integrator clamp were locked
    # to C++ canonical defaults (omega_lpf_alpha=0.7 uniformly applied
    # to all 3 axes via Vector3 math, omega_lpf_cutoff_hz=0 = legacy
    # fixed-alpha path, moment_max={0.5,5,5}, integrator_clamp={1,5,5}).
    # The LPF cutoff is the Zarchan Ch.1 dt-aware fading-memory
    # alternative — the operator-preferred knob (the alpha drifts when
    # tick rate changes; the cutoff stays invariant). Default ``None``
    # ⇒ C++ defaults ⇒ bit-exact pre-PH2.2 path (Rule #20). Surface:
    # Page 3.4 collapsible "Rate-loop tuning" panel below the
    # attitude-loop panel.
    #
    # ── Rate-loop LPF on gyro measurement (uniform Vector3 filter) ────
    omega_lpf_alpha: Optional[float] = Field(
        None, ge=0.0, le=1.0,
        description=(
            "Rate-loop gyro LPF alpha (legacy fixed-alpha path, applied "
            "uniformly to all 3 body-rate axes via Vector3 math). The "
            "effective time constant drifts with tick rate — prefer "
            "``omega_lpf_cutoff_hz`` (dt-aware Zarchan path) for new "
            "tuning. 0 ⇒ pure-pass-through. 1 ⇒ never updates. None ⇒ "
            "C++ default 0.7."
        ),
        **audience("operator"),
    )
    omega_lpf_cutoff_hz: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "Rate-loop gyro LPF cutoff (Hz, Zarchan Ch.1 dt-aware "
            "fading-memory: G = 1 − exp(−2π·fc·dt)). When > 0, "
            "overrides ``omega_lpf_alpha``. Filter time constant is "
            "invariant to control tick rate. None ⇒ C++ default 0.0 "
            "(use the fixed-alpha legacy path instead)."
        ),
        **audience("operator"),
    )
    # ── Rate-loop moment saturation Vector3 (per-axis, N·m) ───────────
    moment_max_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "Rate-loop moment saturation roll axis (N·m). Caps the PID "
            "output before allocation. None ⇒ C++ default 0.5 (roll is "
            "intentionally lower because rolling moments couple weakly)."
        ),
        **audience("operator"),
    )
    moment_max_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Rate-loop moment saturation pitch axis (N·m). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    moment_max_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="Rate-loop moment saturation yaw axis (N·m). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    # ── Rate-loop integrator anti-windup clamp Vector3 (per-axis, rad·s) ─
    integrator_clamp_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Rate-loop integrator anti-windup clamp roll (rad·s). Caps "
            "the accumulated rate-error integral so a saturated controller "
            "does not wind up. None ⇒ C++ default 1.0."
        ),
        **audience("operator"),
    )
    integrator_clamp_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Rate-loop integrator clamp pitch (rad·s). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    integrator_clamp_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="Rate-loop integrator clamp yaw (rad·s). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    # ── Rate-loop anti-windup back-calculation (expert, per-axis) ─────
    # Excluded from Page 3.4 operator UI: same reasoning as
    # ``Kaw_att_back_calc`` — rare workflow, operators set the clamp +
    # accept the legacy conditional rollback. Consumer: research
    # notebooks + py_glue/tests for stiff-airframe windup tuning.
    # Registered in EXPERT_PARAMS.yaml.
    #
    # NOTE: pre-PH2.2 the C++ ``Kaw_back_calc`` field was a complete
    # pybind orphan (Rule #46-style F46) — the binding did not exist.
    # PH2.2 adds the binding alongside surfacing it as an expert
    # parameter; the C++ apply path itself has been live since Phase
    # 9.8 (control.cpp:244) but no caller could reach it.
    kaw_back_calc_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Rate-loop integrator anti-windup back-calculation gain roll. "
            "0 ⇒ legacy conditional rollback (the operator-acceptable "
            "default, 268-parity-test baseline). > 0 corrects the "
            "integrator toward the saturated output: omega_int += Kaw · "
            "(u_sat − u_unsat) · dt. Consumer: "
            "py_glue/tests/test_pid_anti_windup_back_calc.py + advanced "
            "anti-windup tuning research (stiff airframes, noise "
            "rejection studies)."
        ),
        **audience("expert"),
    )
    kaw_back_calc_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Rate-loop integrator anti-windup back-calculation gain pitch. "
            "Consumer: py_glue/tests/test_pid_anti_windup_back_calc.py."
        ),
        **audience("expert"),
    )
    kaw_back_calc_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Rate-loop integrator anti-windup back-calculation gain yaw. "
            "Consumer: py_glue/tests/test_pid_anti_windup_back_calc.py."
        ),
        **audience("expert"),
    )
    # ── Alpha-hold authority (J-ALPHA-AUTH, 2026-07-03) ───────────────
    # M130-gap closure (docs/M130_CRUISE_GAP_REPORT.md §2.1): let the
    # pid-cascade HOLD a sustained angle of attack against the static-
    # stability weathercock, so a lift-managed guidance law (cruise /
    # glide / loft) can actually fly its profile. FOUR operator policy
    # knobs; the aero/geometry inputs are catalog-derived (Rule #37) by
    # gnc_factories._make_pid — never hand-authored. All None ⇒ feature
    # off ⇒ bit-exact legacy (Rule #20).
    alpha_trim_ff_gain: Optional[float] = Field(
        None, ge=0.0, le=1.0,
        description=(
            "Alpha-hold trim feedforward gain k_ff ∈ [0,1]. Cancels this "
            "fraction of the aerodynamic weathercock moment "
            "(−k_ff·q̄·S·d·Cm_α·α on pitch, −k_ff·q̄·S·d·Cn_β·β on yaw) "
            "BEFORE the moment clamp, so the feedback loop only shapes the "
            "residual. 0 ⇒ off (legacy); 0.8 recommended (leaves a "
            "stabilising 20% stiffness); 1.0 fully neutralises the "
            "weathercock. Aero inputs (Cm_α/Cn_β/S/d) are catalog-derived "
            "(Rule #37). Consumer: PIDCascadeAutopilot::compute alpha-hold "
            "block (core_cpp/src/gnc/control.cpp)."
        ),
        **audience("operator"),
    )
    integral_authority_qbar_coeff: Optional[float] = Field(
        None, ge=0.0, le=10.0,
        description=(
            "q̄-scaled integral authority coefficient c_i (M130 ±5.5·q̄ "
            "analog). When > 0 the pitch/yaw rate-integrator clamp becomes "
            "c_i·q̄·S·d / Ki, so the integral MOMENT term may contribute up "
            "to c_i·(q̄·S·d) N·m — authority grows with available aero "
            "moment, shrinks at low q̄ (launch) where windup destabilises. "
            "Roll keeps the static clamp. 0 ⇒ legacy fixed clamp. Consumer: "
            "PIDCascadeAutopilot::compute (core_cpp/src/gnc/control.cpp)."
        ),
        **audience("operator"),
    )
    moment_max_qbar_coeff: Optional[float] = Field(
        None, ge=0.0, le=10.0,
        description=(
            "q̄-aware output authority coefficient c_m. When > 0 the "
            "pitch/yaw moment clamp becomes max(static, c_m·q̄·S·d) — never "
            "below the static moment_max, so low-q̄ behaviour is unchanged. "
            "The physical fin authority is q̄·S·d·|Cm_δ|·δ_max, so c_m is "
            "the fraction of the aero moment scale the autopilot may "
            "command. Roll keeps the static clamp. 0 ⇒ legacy fixed clamp. "
            "Consumer: PIDCascadeAutopilot::compute "
            "(core_cpp/src/gnc/control.cpp)."
        ),
        **audience("operator"),
    )
    alpha_ff_limit_rad: Optional[float] = Field(
        None, ge=0.0, le=1.047,
        description=(
            "Angle-of-attack / sideslip clamp (rad) for the trim "
            "feedforward — the |α|,|β| the feedforward will size against, "
            "bounding the commanded trim moment (Rule #32 envelope guard). "
            "None ⇒ C++ default 0.349 rad (≈20°). Consumer: "
            "PIDCascadeAutopilot::compute (core_cpp/src/gnc/control.cpp)."
        ),
        **audience("operator"),
    )
    # Expert overrides for the catalog-derived aero inputs (researchers
    # probing an off-nominal Cm_α / geometry). None ⇒ catalog derivation
    # fills them (Rule #37); a value here wins (Rule #20 authored-value).
    cm_alpha_per_rad: Optional[float] = Field(
        None,
        description=(
            "Expert override of the pitch static-stability slope ∂Cm/∂α "
            "(< 0 stable) used by the alpha-hold feedforward. None ⇒ "
            "catalog-derived from the aero tables (Rule #37). Consumer: "
            "gnc_factories._apply_alpha_auth_aero."
        ),
        **audience("expert"),
    )
    cn_beta_per_rad: Optional[float] = Field(
        None,
        description=(
            "Expert override of the yaw static-stability slope ∂Cn/∂β "
            "(> 0 stable) used by the alpha-hold feedforward. None ⇒ "
            "catalog-derived (Cn_β = −Cm_α for axisymmetric airframes). "
            "Consumer: gnc_factories._apply_alpha_auth_aero."
        ),
        **audience("expert"),
    )
    ref_area_m2: Optional[float] = Field(
        None, gt=0.0,
        description=(
            "Expert override of the reference area S_ref (m²) used by the "
            "alpha-hold q̄·S·d moment scale. None ⇒ catalog-derived "
            "geometry (Rule #37). Consumer: "
            "gnc_factories._apply_alpha_auth_aero."
        ),
        **audience("expert"),
    )
    ref_length_m: Optional[float] = Field(
        None, gt=0.0,
        description=(
            "Expert override of the reference length d_ref (m) used by the "
            "alpha-hold q̄·S·d moment scale. None ⇒ catalog-derived "
            "geometry (Rule #37). Consumer: "
            "gnc_factories._apply_alpha_auth_aero."
        ),
        **audience("expert"),
    )
    # ── J-CTRL-ALT-HOLD (2026-07-10) — control-layer altitude-hold PID ──
    # The q̄-scheduled altitude autopilot moved out of BoostAltHoldGuidance
    # and INTO the PID-cascade controller (Rule #102 guidance=WHERE /
    # control=HOW; Rule #104 catalog controller = PID). Guidance hands the
    # target altitude down (GuidanceCmd.alt_setpoint_m); this loop closes it
    # on fin authority. All None ⇒ feature off ⇒ bit-exact legacy autopilot
    # (Rule #20). Only a catalog that sets alt_hold_kp_per_qbar > 0 AND a
    # guidance law that emits a setpoint activates the loop.
    alt_hold_kp_per_qbar: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Control-layer altitude-hold proportional gain per unit "
            "normalised altitude error per kgf/cm² dynamic pressure. > 0 "
            "activates the loop (with a guidance setpoint). 0/None ⇒ off "
            "(legacy). Consumer: PIDCascadeAutopilot::compute alt-hold block "
            "(core_cpp/src/gnc/control.cpp)."
        ),
        **audience("operator"),
    )
    alt_hold_ki: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Control-layer altitude-hold integral coefficient. 0/None ⇒ "
            "off. Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_kd: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Control-layer altitude-hold derivative coefficient. 0/None ⇒ "
            "off. Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_err_norm_scale: Optional[float] = Field(
        None, gt=0.0,
        description=(
            "Normalised altitude-error scale (h_err = (1 − alt/setpoint)·"
            "scale). None ⇒ C++ default 1.8. Consumer: "
            "PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_integral_clamp: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Altitude-hold integral accumulator clamp. None ⇒ C++ default "
            "1.5. Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_p_term_clamp_rad: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Altitude-hold P-term clamp (rad). None ⇒ C++ default 0.15. "
            "Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_d_term_clamp_rad: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Altitude-hold D-term clamp (rad). None ⇒ C++ default 0.3. "
            "Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_k_rate_damp: Optional[float] = Field(
        None, ge=0.0,
        description=(
            "Altitude-hold inner pitch-rate damping (fin rad per rad/s). "
            "0/None ⇒ off. Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_rate_filter_beta: Optional[float] = Field(
        None, ge=0.0, le=1.0,
        description=(
            "Altitude-hold pitch-rate IIR pole (LPF of q_pitch). None ⇒ "
            "C++ default 0.7. Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_cmd_limit_rad: Optional[float] = Field(
        None, ge=0.0, le=1.047,
        description=(
            "Altitude-hold output clamp (rad). None ⇒ C++ default 0.174533 "
            "(10°). Consumer: PIDCascadeAutopilot::compute."
        ),
        **audience("operator"),
    )
    alt_hold_direct_fin_output: Optional[bool] = Field(
        None,
        description=(
            "Altitude-hold OUTPUT MODE. True ⇒ emit ControlCmd.fin_cmd_"
            "direct (single-loop fin write, runner bypasses the allocator) "
            "— reproduces the boost-alt-hold direct-fin behaviour from the "
            "control layer. False/None ⇒ fold into the accel/attitude "
            "cascade. Consumer: PIDCascadeAutopilot::compute + "
            "ClosedLoopRunner (core_cpp/src/sim/closed_loop_runner.cpp)."
        ),
        **audience("operator"),
    )
    lqr_q_diag: Optional[List[float]] = Field(
        None,
        description=(
            "LQR state weight diagonal — length 6 for the canonical "
            "[δθ; ω] state vector. None ⇒ "
            "LqrControllerParams.make_default(dt). Sent verbatim to "
            "DARE for re-solve."
        ),
        **audience("operator"),
    )
    lqr_r_diag: Optional[List[float]] = Field(
        None,
        description=(
            "LQR control weight diagonal — length 3 (body moments). "
            "None ⇒ default."
        ),
        **audience("operator"),
    )
    # J-SDRE — State-Dependent Riccati Equation autopilot tuning. SDRE is a
    # nonlinear attitude regulator (Çimen 2008): the airframe aero + inertia
    # are catalog-derived (Rule #37, filled by gnc_factories._make_sdre); the
    # operator tunes only the cost weights + the online-solve path selector.
    # Each None ⇒ the C++ SdreControllerParams.make_default value. The roll
    # channel is rolled-off by the factory (Rule #104), so Q_attitude[0] /
    # Q_rate[0] are overwritten to 0 when no roll authority exists regardless
    # of the operator value.
    sdre_q_attitude: Optional[List[float]] = Field(
        None,
        description=(
            "SDRE attitude-error weight diagonal [roll, pitch, yaw] (per rad²). "
            "None ⇒ C++ default {10, 10, 10}."
        ),
        **audience("operator"),
    )
    sdre_q_rate: Optional[List[float]] = Field(
        None,
        description=(
            "SDRE body-rate weight diagonal [p, q, r] (per (rad/s)²). "
            "None ⇒ C++ default {1, 1, 1}."
        ),
        **audience("operator"),
    )
    sdre_r_control: Optional[List[float]] = Field(
        None,
        description=(
            "SDRE control weight diagonal [M_x, M_y, M_z] (per (N·m)²). "
            "None ⇒ C++ default {1, 1, 1}."
        ),
        **audience("operator"),
    )
    sdre_online_solve: Optional[bool] = Field(
        None,
        description=(
            "SDRE path selector. False (default) ⇒ Path A (tabulated, mcu-safe). "
            "True ⇒ Path B (bounded online SD-DARE, linux/accelerated only; the "
            "endpoint rejects mcu + online_solve with 422, Rule #8). None ⇒ the "
            "factory default (online on the server profile)."
        ),
        **audience("expert"),
    )
    # J-SDRE-TERMINAL (2026-07-10) — SDRE per-phase weight schedule.
    # When ``per_phase_weights=True`` the C++ SDRE controller applies the
    # tighter *_terminal weights in the terminal flight phase (default
    # False keeps the steady-state weights across the whole run).
    # The 3 terminal Vec3 diagonals mirror their steady-state twins;
    # each None ⇒ the C++ ``SdreControllerParams`` default {2.5, 0.25, 3}.
    # Consumed via ``gnc_factories._apply_sdre_weights``.
    sdre_per_phase_weights: Optional[bool] = Field(
        None,
        description=(
            "SDRE per-phase weight schedule toggle. False (default) ⇒ the "
            "steady-state Q/R weights fly across the whole run. True ⇒ the "
            "controller switches to the *_terminal weights in the terminal "
            "phase (tighter attitude/rate track at closer range)."
        ),
        **audience("operator"),
    )
    sdre_q_attitude_terminal: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "SDRE terminal-phase attitude weight diagonal [roll, pitch, yaw] "
            "(per rad²). Applied only when sdre_per_phase_weights=True. "
            "None ⇒ C++ default {2.5, 2.5, 2.5}."
        ),
        **audience("operator"),
    )
    sdre_q_rate_terminal: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "SDRE terminal-phase body-rate weight diagonal [p, q, r] "
            "(per (rad/s)²). Applied only when sdre_per_phase_weights=True. "
            "None ⇒ C++ default {0.25, 0.25, 0.25}."
        ),
        **audience("operator"),
    )
    sdre_r_control_terminal: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "SDRE terminal-phase control weight diagonal [M_x, M_y, M_z] "
            "(per (N·m)²). Applied only when sdre_per_phase_weights=True. "
            "None ⇒ C++ default {3, 3, 3}."
        ),
        **audience("operator"),
    )
    # J-HINF-MOMENT-MAX (2026-07-10) — H∞ per-axis moment saturation.
    # Every other controller family (three-loop/LQR/SMC/INDI) exposes a
    # moment_max clamp; H∞ alone had 0 wire fields, leaving its single
    # runtime tunable frozen at the C++ default {0.5, 5, 5} N·m for every
    # airframe. None ⇒ the C++ default (bit-exact, Rule #20). Consumed by
    # ``gnc_factories._apply_hinf_weights`` before ``HInfController(cfg)``.
    h_infinity_moment_max: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "H∞ per-axis body-moment saturation [M_roll, M_pitch, M_yaw] "
            "(N·m, symmetric ±). Sets the clamp the controller respects at "
            "the output stage. None ⇒ C++ default {0.5, 5, 5} N·m."
        ),
        **audience("operator"),
    )
    # J-R7.CH7.14 — three-loop autopilot tuning (Garnell ch.7 gains +
    # per-axis moment saturation). Closes the Gap-1 / Layer-3 wiring: before
    # this, picking control_backend="three-loop" silently used the C++ generic
    # ThreeLoopAutopilotParams() defaults (moment_max={0.5,5,5} N·m — far too
    # small for capable airframes, the evidenced cause of `max_x≡0` homing).
    # Each None ⇒ the C++ default for that field (bit-exact when all omitted).
    # Bounds: the rate/damping gains K_q, K_d carry the airframe inertia
    # (moment = K_q·Δω, units N·m/(rad/s)), so a large-Iyy airframe legitimately
    # needs gains in the thousands+. The upper bound is a sanity ceiling, not a
    # tuning limit — the "design from aero" endpoint scales them per-airframe.
    three_loop_k_a: Optional[float] = Field(
        None, ge=0.0, le=1.0e4,
        description="three-loop outer accel proportional gain K_a (rad·s/m). None ⇒ C++ default (1.0).",
        **audience("operator"),
    )
    three_loop_k_q: Optional[float] = Field(
        None, ge=0.0, le=1.0e7,
        description="three-loop rate-loop gain K_q (N·m/(rad/s)). Scales with Iyy. None ⇒ C++ default (1.0).",
        **audience("operator"),
    )
    three_loop_k_d: Optional[float] = Field(
        None, ge=0.0, le=1.0e7,
        description="three-loop damping-loop gain K_d (N·m/(rad/s)). Scales with Iyy. None ⇒ C++ default (0.5).",
        **audience("operator"),
    )
    three_loop_k_roll: Optional[float] = Field(
        None, ge=0.0, le=1.0e7,
        description="three-loop roll-rate damping gain K_roll (N·m/(rad/s)). None ⇒ C++ default (0.05).",
        **audience("operator"),
    )
    three_loop_moment_max: Optional[List[float]] = Field(
        None,
        description=(
            "three-loop per-axis moment saturation [roll, pitch, yaw] in N·m. "
            "None ⇒ C++ default {0.5, 5.0, 5.0}. Raise to the airframe's actual "
            "control authority (~q·S·d·|Cm_δ|·δ_max) so the autopilot is not "
            "throttled to a sliver (the homing Layer-3 cap). Rule #32 envelope "
            "(0, 1e7] N·m (scales with airframe size)."
        ),
        **audience("operator"),
    )
    # J-UI-REACH-PH2.3 — Three-loop accel-loop (outer-loop) tuning.
    # Pre-PH2.3 the wizard could tune the three-loop's K_a/K_q/K_d/K_roll
    # + moment_max but the OUTER accel loop's lead-time-constant +
    # integrator + integrator clamp ran C++ defaults (T_a=0 ⇒ no lead,
    # K_i_a=0 ⇒ no integrator, accel_int_clamp=1.0). These are the
    # Jackson-class accel-loop tuning knobs — the "make the autopilot
    # actually track a steady-state acceleration command" levers. The
    # K_a alone is a pure proportional response, which leaves SS-accel
    # error proportional to the disturbance unless the plant is
    # type-1. K_i_a > 0 + accel_int_clamp closes that error; T_a > 0
    # adds a lead term that compensates the inner-loop low-pass.
    #
    # Surface: Page 3.4 → existing three-loop section gains a new
    # "Accel-loop tuning (advanced)" collapsible below the current
    # K_a/K_q/K_d/K_roll panel.
    three_loop_t_a: Optional[float] = Field(
        None, ge=0.0, le=10.0,
        description=(
            "three-loop outer accel-error lead time constant T_a (s). "
            "0 ⇒ pure-P accel loop (legacy default). > 0 adds a lead "
            "term: ε_a_filt = ε_a + T_a · dε_a/dt, compensating the "
            "inner-loop low-pass and lifting accel-tracking bandwidth. "
            "Typical Jackson-class values: 0.05..0.30 s. None ⇒ C++ "
            "default 0.0."
        ),
        **audience("operator"),
    )
    three_loop_k_i_a: Optional[float] = Field(
        None, ge=0.0, le=1.0e4,
        description=(
            "three-loop outer accel integrator gain K_i_a (rad·s²/m). "
            "0 ⇒ pure-P loop ⇒ SS-accel-error proportional to load "
            "torque (legacy default). > 0 closes SS error via "
            "integral action on a_err = a_cmd − a_meas, with "
            "anti-windup clamped to ±``accel_int_clamp``. Typical "
            "Jackson-class values: 1.0..10.0. None ⇒ C++ default 0.0."
        ),
        **audience("operator"),
    )
    three_loop_accel_int_clamp: Optional[float] = Field(
        None, ge=0.0, le=1.0e3,
        description=(
            "three-loop accel-integrator anti-windup bound on "
            "|∫a_err·dt| (m/s). Caps the accumulated integrator so a "
            "saturated controller does not wind up. Active only when "
            "``three_loop_k_i_a > 0``. None ⇒ C++ default 1.0 (m/s)."
        ),
        **audience("operator"),
    )
    three_loop_q_cmd_max: Optional[float] = Field(
        None, ge=0.0, le=50.0,
        description=(
            "three-loop rate-command limiter (rad/s). Bounds the "
            "acceleration-loop rate demand (q_cmd) BEFORE the rate "
            "loop, mirroring pid-cascade's omega_cmd_max. Without it a "
            "step accel command (PN hand-off, or PN at low q̄ near "
            "apogee) demands q_cmd ≈ 18 rad/s — impossible — pinning "
            "the moment at moment_max and driving a growing bang-bang "
            "limit-cycle → departure (Rule #104 root cause). 0 ⇒ "
            "disabled (legacy unbounded). None ⇒ C++ default 5.0 rad/s."
        ),
        **audience("operator"),
    )
    three_loop_accel_authority_qbar_coeff: Optional[float] = Field(
        None, ge=0.0, le=1.0,
        description=(
            "three-loop q̄-scheduled acceleration-authority coefficient "
            "((m/s²)/Pa). Caps the lateral accel command to Acc_sat = "
            "coeff·q̄ (M130 Acc_sat pattern) so at low q̄ (apogee coast) "
            "the loop does not command an unachievable accel and depart. "
            "≈ S_ref·CN_max/mass for the airframe (catalog-derived, Rule "
            "#37). 0 ⇒ disabled (bit-exact legacy). None ⇒ C++ default 0.0."
        ),
        **audience("operator"),
    )
    three_loop_accel_authority_floor_mps2: Optional[float] = Field(
        None, ge=0.0, le=1.0e3,
        description=(
            "three-loop Acc_sat floor (m/s²). Minimum lateral accel "
            "command permitted when q̄-authority capping is active, so a "
            "near-zero-q̄ tick (rail, vertical apogee) still allows a "
            "minimum maneuver. Used only when "
            "``three_loop_accel_authority_qbar_coeff > 0``. None ⇒ C++ "
            "default 5.0 (m/s²)."
        ),
        **audience("operator"),
    )
    three_loop_default_dt: Optional[float] = Field(
        None, gt=0.0, le=1.0,
        description=(
            "three-loop fallback dt used on the first ``compute()`` "
            "call when ``nav.t`` is unset (cold-start). After the "
            "first tick the autopilot uses dt = nav.t − last_t. This "
            "knob exists for replay-from-cold debugging — operators "
            "do NOT tune it (the dt visible on the tick comes from "
            "the closed-loop runner, not this default). None ⇒ C++ "
            "default 0.001 s. "
            "Consumer: py_glue/tests/test_run_endpoint_three_loop_accel_wire.py "
            "+ replay-cold-start debugging research."
        ),
        **audience("expert"),
    )
    # J-UI-REACH-PH3.1 — INDI (Incremental Nonlinear Dynamic Inversion)
    # operator-tunable knobs. Pre-PH3.1 ``_make_indi`` ignored every
    # operator field entirely (`p_glue/m13_py/server/gnc_factories.py:1750`)
    # — set only ``default_dt`` from the runner + identity G. The
    # ``IndiInspectorPane`` (R3.3.9) surfaces the 3×3 control-
    # effectiveness matrix as a design-time preview (SVD condition
    # number traffic light, read-only — G is built from aero, not
    # operator-tunable per plan). PH3.1 adds the 5 RUN-TIME operator
    # knobs that complement the design-time G preview:
    #
    #   * ``indi_omega_dot_cutoff_hz`` — derivative-estimation LPF
    #     cutoff. 50 Hz default is too aggressive for low-rate
    #     airframes (smears the ω̇ estimate, hurting acceptance) and
    #     too slow for high-bandwidth missiles (lags the maneuver
    #     command). Sieberling-Chu-Mulder Table II: airframe-specific
    #     50→500 Hz range is the actual tuning surface.
    #   * ``indi_throw_on_singular_g`` — DAL-B fault toggle. False
    #     (default) falls back to damped pseudo-inverse on ill-
    #     conditioned G; True raises so the autopilot self-aborts
    #     instead of producing a numerically-suspect command. The
    #     operator picks the policy per mission profile (research =
    #     False for permissive exploration; cert flight = True for
    #     fail-loud safety).
    #   * ``indi_moment_max_{roll,pitch,yaw}`` — per-axis saturation
    #     mirror of PID/three-loop ``moment_max``. Cross-family
    #     consistency: every autopilot surfaces this knob.
    #
    # Excluded: ``control_effectiveness`` (3×3, design_time —
    # IndiInspectorPane preview only); ``g_pinv_damping`` (expert,
    # numerics — operator should not tune); ``default_dt`` (expert,
    # cold-start replay only — same rationale as three_loop_default_dt).
    indi_omega_dot_cutoff_hz: Optional[float] = Field(
        None, ge=1.0, le=1000.0,
        description=(
            "INDI body-rate-derivative LPF cutoff (Hz). Smooths ω̇ ≈ "
            "(ω − ω_prev)·(1 − exp(−ω_c·dt))/dt before the incremental "
            "inversion. 50 Hz default is a compromise; airframe-"
            "specific range is 50→500 Hz (Sieberling-Chu-Mulder Table "
            "II). Higher = faster acceptance + more noise; lower = "
            "smoother but lags the maneuver. None ⇒ C++ default 50.0."
        ),
        **audience("operator"),
    )
    indi_throw_on_singular_g: Optional[bool] = Field(
        None,
        description=(
            "INDI ill-conditioned-G fault policy. False (default) ⇒ "
            "fall back to damped pseudo-inverse and continue; True ⇒ "
            "raise so the controller self-aborts (DAL-B fail-loud per "
            "Rule #13). Pick False for sandbox exploration, True for "
            "certification flight. None ⇒ C++ default False."
        ),
        **audience("operator"),
    )
    indi_moment_max_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "INDI rate-loop moment saturation roll axis (N·m). Caps "
            "the commanded moment before allocation. Mirrors PID/three-"
            "loop ``moment_max_roll``. None ⇒ C++ default 0.5."
        ),
        **audience("operator"),
    )
    indi_moment_max_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="INDI rate-loop moment saturation pitch axis (N·m). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    indi_moment_max_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="INDI rate-loop moment saturation yaw axis (N·m). None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    indi_g_pinv_damping: Optional[float] = Field(
        None, ge=0.0, le=1.0,
        description=(
            "INDI damped pseudo-inverse Tikhonov term (dimensionless). "
            "Active only when G is ill-conditioned AND "
            "``throw_on_singular_g=False``. Default 1e-6 is researcher-"
            "validated for the Sieberling-Chu-Mulder canonical airframe. "
            "Operator does not tune this — it is numerics, not control "
            "policy. Consumer: py_glue/tests/test_indi_singular_g.py + "
            "advanced INDI numerics research (rare workflow)."
        ),
        **audience("expert"),
    )
    indi_default_dt: Optional[float] = Field(
        None, gt=0.0, le=1.0,
        description=(
            "INDI fallback dt on the first ``compute()`` call when "
            "``nav.t`` is unset (cold-start). After the first tick the "
            "autopilot uses dt = nav.t − last_t from the closed-loop "
            "runner — this default has no steady-state effect. None ⇒ "
            "C++ default 0.001 s. Operator does not tune it. "
            "Consumer: py_glue/tests/test_run_endpoint_indi_wire.py + "
            "replay-cold-start debugging research."
        ),
        **audience("expert"),
    )
    # J-UI-REACH-PH3.2 — SMC (Sliding-Mode Control) controller operator
    # tuning. The plan note used scalar `smcK`/`smcPhi` field names,
    # but those collide with the existing SMC GUIDANCE fields
    # ``smc_k``/``smc_phi`` (line ~1015 above, SlidingModeGuidanceConfig)
    # — completely different surface. The C++ controller struct
    # ``SlidingModeControllerParams`` carries Vector3 K / Phi / moment_max
    # (per-axis diagonal) + Matrix3 Lambda (design_time only — NOT exposed
    # per plan: "Full MIMO Λ matrices (expert)") + scalar eta. The
    # operator surface here uses per-axis Vector3 fields to match the
    # PH2.1/PH2.2/PH2.3/PH3.1 inline-tuning convention + solve the name
    # collision. Pre-PH3.2 the factory ``_accel_to_attitude → _make_
    # attitude_designed("sliding-mode-control", ...)`` ignored operator
    # params entirely — either ran ``design_smc(preset, dt)`` (aero-
    # designed gains) or fell back to ``make_default(dt)`` (generic
    # canonical), with NO way to overlay operator tweaks. PH3.2 wires
    # the operator-pinned check + per-axis applier so a payload that
    # sets any of the 10 fields below skips the aero design and uses
    # `make_default + _apply_smc_params` (same pattern as LQR's
    # `lqr_q_diag`/`lqr_r_diag` pinned check).
    smc_k_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "SMC robust-control gain K roll axis (rad/s²). Should "
            "exceed the sup-norm of body-frame disturbance acceleration. "
            "None ⇒ C++ default 5.0 (canonical-airframe-validated)."
        ),
        **audience("operator"),
    )
    smc_k_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="SMC robust-control gain K pitch axis. None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    smc_k_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="SMC robust-control gain K yaw axis. None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    smc_phi_roll: Optional[float] = Field(
        None, gt=0.0, le=10.0,
        description=(
            "SMC boundary-layer thickness Φ roll axis (rad/s). Smaller "
            "⇒ faster but more chatter; larger ⇒ smoother but slower. "
            "Must be strictly positive (Phi = 0 is singular). Default "
            "0.1 gives smooth command on a 10 ms control loop. "
            "None ⇒ C++ default 0.1."
        ),
        **audience("operator"),
    )
    smc_phi_pitch: Optional[float] = Field(
        None, gt=0.0, le=10.0,
        description="SMC boundary-layer thickness Φ pitch axis. None ⇒ C++ default 0.1.",
        **audience("operator"),
    )
    smc_phi_yaw: Optional[float] = Field(
        None, gt=0.0, le=10.0,
        description="SMC boundary-layer thickness Φ yaw axis. None ⇒ C++ default 0.1.",
        **audience("operator"),
    )
    smc_eta: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "SMC linear reaching gain η ≥ 0 (scalar, applied uniformly). "
            "η > 0 shortens time to enter the boundary layer; η = 0 "
            "reproduces the textbook Slotine-Li law. Plan-headline "
            "chattering-reduction knob. None ⇒ C++ default 5.0."
        ),
        **audience("operator"),
    )
    smc_moment_max_roll: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description=(
            "SMC rate-loop moment saturation roll axis (N·m). Mirrors "
            "PID/three-loop/INDI ``moment_max_roll``. None ⇒ C++ default 0.5."
        ),
        **audience("operator"),
    )
    smc_moment_max_pitch: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="SMC rate-loop moment saturation pitch axis. None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    smc_moment_max_yaw: Optional[float] = Field(
        None, ge=0.0, le=1000.0,
        description="SMC rate-loop moment saturation yaw axis. None ⇒ C++ default 5.0.",
        **audience("operator"),
    )
    # J-UI-REACH-PH3.3 — Linear MPC integral attitude trim. The standard
    # LMPC with state [δθ, ω] minimises deviation from the ORIGIN, not
    # from the REFERENCE, so under plant damping the closed-loop
    # equilibrium attitude error is non-zero (~94% SS on the canonical
    # pitch plant per ``linear_mpc_controller.hpp:131``). The textbook
    # fix is full state augmentation (Maciejowski 2002 §3.5 / Camacho-
    # Bordons 2007 §4.5), but J-R7.10.2-INTEGRAL-ARCH-UNIFIED uses the
    # simpler INTEGRAL OUTPUT CORRECTION pattern: accumulate the
    # attitude error integral OUTSIDE the QP and feed a magnified
    # `δθ_corrected = δθ + gain·att_int_` to the existing gradient map.
    # The LMPC sees larger apparent error → applies more moment → drives
    # true δθ → 0 → att_int_ stabilises → SS=0.
    #
    # The 3 PH3.3 fields (5 schema slots — per-axis convention) are the
    # operator-tunable knobs for this integral trim:
    #   * ``lmpc_attitude_integral_gain`` (scalar) — gain (0 ⇒ bypass).
    #     Typical canonical-plant tuning: 0.5..2.0.
    #   * ``lmpc_attitude_integral_clamp_{roll,pitch,yaw}`` (Vector3) —
    #     anti-windup clamp per axis. Default ±1.0 rad·s.
    #   * ``lmpc_attitude_integral_leak_hz`` (scalar) — leaky-integrator
    #     decay rate. 0 ⇒ pure integrator. Mirror of PIDCascadeParams::
    #     att_integrator_leak_hz from PH2.1; for the canonical pitch
    #     plant leak_hz ≈ 0.08..0.3 Hz.
    #
    # Pre-PH3.3 the factory's `linear-mpc` branch
    # (`gnc_factories.py:1962`) ignored operator params entirely —
    # either `design_linear_mpc(preset, dt)` or `make_default(dt)` with
    # NO operator overlay. PH3.3 adds the same pinned-check pattern as
    # SMC/LQR (operator-pinned ⇒ skip aero design ⇒ overlay on
    # make_default), and the 4 expert QP-solver knobs (max_iters /
    # eps_pri / eps_dual / rho) reach via the existing ``qp_opts``
    # nested struct binding.
    lmpc_attitude_integral_gain: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Linear MPC attitude integral output correction gain "
            "(dimensionless). 0 ⇒ bypass the trim (legacy default, "
            "SS-attitude-error ~94% on canonical pitch plant). > 0 "
            "feeds magnified δθ to the QP gradient so the equilibrium "
            "tracks the reference (Maciejowski §3.5 / Camacho-Bordons "
            "§4.5 — integral-output-correction variant). Typical "
            "canonical tuning: 0.5..2.0. None ⇒ C++ default 0.0."
        ),
        **audience("operator"),
    )
    lmpc_attitude_integral_clamp_roll: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "LMPC attitude-integral anti-windup clamp roll axis "
            "(rad·s). Caps the accumulated integral so a saturated "
            "controller does not wind up. Active only when "
            "``lmpc_attitude_integral_gain > 0``. None ⇒ C++ default 1.0."
        ),
        **audience("operator"),
    )
    lmpc_attitude_integral_clamp_pitch: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="LMPC attitude-integral clamp pitch (rad·s). None ⇒ C++ default 1.0.",
        **audience("operator"),
    )
    lmpc_attitude_integral_clamp_yaw: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description="LMPC attitude-integral clamp yaw (rad·s). None ⇒ C++ default 1.0.",
        **audience("operator"),
    )
    lmpc_attitude_integral_leak_hz: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "LMPC attitude-integral leak rate (Hz). 0 ⇒ pure integrator "
            "(pole at origin). > 0 makes the integrator leaky with "
            "pole at −2π·leak_hz — keeps the Bode/Nichols GM "
            "measurement well-defined (industry convention; same "
            "rationale as PIDCascadeParams::att_integrator_leak_hz "
            "from PH2.1). For canonical pitch plant: 0.08..0.3 Hz. "
            "None ⇒ C++ default 0.0."
        ),
        **audience("operator"),
    )
    # ── LMPC QP solver expert knobs ────────────────────────────────────
    # Excluded from Page 3.4 operator UI per plan: "QP solver
    # max_iters/tol (expert — numerics)". The 4 numeric knobs reach the
    # solver via the existing ``BoxQpOptions`` nested struct
    # (jihad_py_module.cpp:5014). Researchers reach them via API for
    # numerical-robustness / convergence studies.
    lmpc_qp_max_iters: Optional[int] = Field(
        None, ge=1, le=10000,
        description=(
            "LMPC QP solver max ADMM iterations before declaring non-"
            "convergence. C++ default 200 is canonical-airframe-validated. "
            "Operator does NOT tune this — it is solver numerics, not "
            "control policy. Consumer: "
            "py_glue/tests/test_run_endpoint_lmpc_wire.py + advanced "
            "QP-convergence research."
        ),
        **audience("expert"),
    )
    lmpc_qp_eps_pri: Optional[float] = Field(
        None, gt=0.0, le=1.0,
        description=(
            "LMPC QP primal-residual tolerance (∞-norm of x − z). C++ "
            "default 1e-6. Researcher use only. Consumer: "
            "py_glue/tests/test_run_endpoint_lmpc_wire.py + numerical-"
            "robustness research."
        ),
        **audience("expert"),
    )
    lmpc_qp_eps_dual: Optional[float] = Field(
        None, gt=0.0, le=1.0,
        description=(
            "LMPC QP dual-residual tolerance (∞-norm of ρ·(z − z_prev)). "
            "C++ default 1e-6. Researcher use only. Consumer: "
            "py_glue/tests/test_run_endpoint_lmpc_wire.py."
        ),
        **audience("expert"),
    )
    lmpc_qp_rho: Optional[float] = Field(
        None, gt=0.0, le=100.0,
        description=(
            "LMPC QP ADMM penalty parameter ρ. Larger ⇒ faster primal "
            "convergence but slower dual; canonical 1.0 is a good "
            "compromise for n ≤ 64 problems (the size we hit). C++ "
            "default 1.0. Researcher use only. Consumer: "
            "py_glue/tests/test_run_endpoint_lmpc_wire.py."
        ),
        **audience("expert"),
    )
    # J-GNC-CTRL-START-DELAY (Rule #105) — GNC control-start delay t_ctrl (s),
    # the M130 launch-guard equivalent. Unlike every other ControlParams field
    # (which the autopilot factory consumes), THIS field is consumed at the
    # ClosedLoopRunner tick — the sole convergence point that gates BOTH the
    # direct-fin (M130 _altitude_autopilot) and the cascade output paths.
    # While sim time < t_ctrl the runner holds guidance/control/allocation
    # un-fired (no integrator/filter wind-up) and drives neutral fins, exactly
    # like M130 returning zero + resetting its filters on the pad. General to
    # every controller — NOT a boost-alt-hold or launcher parameter. None ⇒
    # C++ default 0 ⇒ armed from t=0 (bit-exact legacy, Rule #20).
    control_start_delay_s: Optional[float] = Field(
        None, ge=0.0, le=5.0,
        description=(
            "GNC control-start delay t_ctrl (s): the runner holds guidance/"
            "control/allocation un-fired and the actuators neutral until sim "
            "time reaches this value (M130 launch-guard equivalent, general to "
            "every controller). Consumed at the ClosedLoopRunner tick, not the "
            "autopilot factory. None ⇒ C++ default 0 (armed from t=0)."
        ),
        **audience("operator"),
    )

    @field_validator("three_loop_moment_max")
    @classmethod
    def _three_loop_moment_max_shape(
        cls, v: Optional[List[float]]
    ) -> Optional[List[float]]:
        if v is None:
            return None
        if len(v) != 3:
            raise ValueError(
                f"three_loop_moment_max must be length 3 ([roll, pitch, yaw]); "
                f"got {len(v)}"
            )
        # Rule #32: finite, strictly positive, within a generous N·m envelope.
        # Cap scales with airframe (moment_max ≈ q·S·d·|Cm_δ|·δ_max — a large
        # missile's control authority can reach 10⁴-10⁵ N·m).
        if any((not math.isfinite(x)) or x <= 0.0 or x > 1.0e7 for x in v):
            raise ValueError(
                "three_loop_moment_max entries must be finite, strictly "
                "positive, and <= 1e7 N·m (Rule #32 envelope)"
            )
        return v

    @field_validator("lqr_q_diag")
    @classmethod
    def _q_shape(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        if v is None:
            return None
        if len(v) != 6:
            raise ValueError(
                f"lqr_q_diag must be length 6 ([δθ; ω]); got {len(v)}"
            )
        # Rule #32 envelope: registry `lqr-q-diag-element` declares
        # ge=1.0e-9, le=1.0e+6 (DARE convergence ⇒ Q ≻ 0 floor; sanity
        # ceiling ⇒ Eigen FP precision starts to bite past 1e3, the 1e6
        # cap stops the operator typing into a regime where Riccati
        # residual norms explode). Bound-parity gate in
        # tools/check_physical_envelope.py enforces ge=/le= parity here.
        for x in v:
            if not math.isfinite(x):
                raise ValueError(
                    "lqr_q_diag entries must be finite"
                )
            if not (1.0e-9 <= x <= 1.0e+6):  # ge=1.0e-9, le=1.0e+6
                raise ValueError(
                    "lqr_q_diag entries must satisfy ge=1.0e-9, le=1.0e+6 "
                    "(LQR state weights are positive-definite; sanity ceiling "
                    "1e6 stops the DARE Riccati residual from saturating)"
                )
        return v

    @field_validator("lqr_r_diag")
    @classmethod
    def _r_shape(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        if v is None:
            return None
        if len(v) != 3:
            raise ValueError(
                f"lqr_r_diag must be length 3 (body moments); got {len(v)}"
            )
        # Rule #32 envelope: registry `lqr-r-diag-element` declares
        # ge=1.0e-9, le=1.0e+6 (same DARE-convergence + sanity-ceiling
        # rationale as lqr_q_diag — see _q_shape comment).
        for x in v:
            if not math.isfinite(x):
                raise ValueError(
                    "lqr_r_diag entries must be finite"
                )
            if not (1.0e-9 <= x <= 1.0e+6):  # ge=1.0e-9, le=1.0e+6
                raise ValueError(
                    "lqr_r_diag entries must satisfy ge=1.0e-9, le=1.0e+6 "
                    "(LQR control weights are positive-definite; sanity "
                    "ceiling 1e6 stops the DARE Riccati residual from "
                    "saturating)"
                )
        return v


class NavigationChainRunConfig(BaseModel):
    """Runtime subset of the persisted EstimatorChain configuration.

    Only ``stages`` is accepted because the native runner consumes only the
    ordered/phase-tagged child list. Persisted policy/WCET intent is deliberately
    absent from the run wire until the C++ runner implements it (Rule #111).
    """

    model_config = ConfigDict(extra="forbid")

    stages: List[NavigationChainStage] = Field(
        ...,
        description=(
            "Ordered enabled/disabled estimator stages consumed by "
            "EstimatorChainNavigation."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _reuse_persisted_chain_invariants(self) -> "NavigationChainRunConfig":
        # Reuse the authoritative child/duplicate/enabled/count contract rather
        # than maintaining a second validator on the run DTO (Rule #23/#86).
        NavigationChainConfig(stages=self.stages)
        return self


class NavigationParams(BaseModel):
    """Optional tuning knobs forwarded to the navigation factory.

    Consumed by ``gnc_factories.build_navigation_backend(name, params=...)``.

    Consumption (J-R7.62 — all CONSUMED by the EKF/UKF/CKF/EKF22 backends):

    * ``sensor_noise_multipliers`` — the ``noisy`` backend scales its
      simulated IMU/GPS Gaussian noise by these factors; Kalman-family
      backends scale the physical synthetic sensor sequence while leaving
      estimator R independent.
    * ``ekf_q_diag`` — process-noise **spectral densities** (NOT a raw Q
      diagonal). Applied dt-SAFE as ``Q = diag(density²)·dt`` in the filter
      predict (Zarchan Ch.4 σ²·dt — invariant to the integration step; a raw
      Q diagonal would reintroduce the F16 dt-dependence). Layout = the
      ``nav::ProcessNoise`` field order:
      ``[accel_noise_density, gyro_noise_density, accel_bias_random_walk,
      gyro_bias_random_walk]`` (4 entries, ekf15/ukf15/ckf15) +
      ``[mag_earth_random_walk, mag_bias_random_walk, baro_bias_random_walk]``
      (→ 7 entries, ekf22).
    * ``ekf_r_diag`` — per-sensor measurement **variances** (the EKF R is
      isotropic per sensor → σ=√variance set on the wrapper sigma fields).
      Layout: ``[gps_pos_var, gps_vel_var, baro_var]`` (3, ekf15/ukf15/ckf15) +
      ``[mag_var]`` (→ 4, ekf22). Variances are m², (m/s)², m², nT².

    The factory validates the length against the chosen backend and returns
    422 on a mismatch (Rule #13). ``None`` ⇒ the filter's built-in defaults
    (bit-exact legacy). Setting these on a non-filter backend (truth/noisy)
    is a no-op — the server emits a ``warn`` (``collect_ekf_tuning_warnings``).
    """

    chain: Optional[NavigationChainRunConfig] = Field(
        None,
        description=(
            "EstimatorChain runtime topology. Valid only when "
            "navigation_backend='chain'; stages reach the native chain "
            "runner without carrying unimplemented policy/WCET fields."
        ),
        **audience("operator"),
    )

    ekf_q_diag: Optional[List[float]] = Field(
        None,
        description=(
            "EKF/UKF/CKF process-noise SPECTRAL DENSITIES (not a raw Q "
            "diagonal). 4 entries [accel_noise_density, gyro_noise_density, "
            "accel_bias_random_walk, gyro_bias_random_walk] for ekf15/ukf15/"
            "ckf15; +3 [mag_earth, mag_bias, baro_bias random_walk] = 7 for "
            "ekf22. Applied dt-safe as Q=diag(density²)·dt. None ⇒ defaults. "
            "Consumer: py_glue/tests/test_navigation_factory_ekf_tuning.py + "
            "navigation calibration notebooks (advanced filter tuning; the "
            "EKF defaults are well-tuned for tactical missiles)."
        ),
        **audience("expert"),
    )
    # J-UKF15-SIGMA (2026-07-10) — UKF15 sigma-point tuning (Wan-van der
    # Merwe scaled UKF). alpha/beta/kappa are the DEFINING tuning params
    # of a UKF; without wire fields the wizard's `ukf15` selection was
    # byte-identical to `ekf15` (a Rule #47 audience discipline violation).
    # None ⇒ C++ default for each. Consumed by ``gnc_factories._ekf_family``
    # when backend is 'ukf15' only (ignored for ekf15/ckf15/ekf22).
    ukf15_alpha: Optional[float] = Field(
        None,
        gt=0.0,
        le=1.0,
        description=(
            "UKF15 sigma-point spread parameter α. Small (10⁻⁴–1) values "
            "produce tightly-clustered sigma points around the mean; the "
            "scaled-UKF default is 0.1 (recommended by Wan-van der Merwe "
            "for high-dimensional filters)."
        ),
        **audience("operator"),
    )
    ukf15_beta: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description=(
            "UKF15 prior-knowledge weighting β. Encodes higher-order moment "
            "information about the state distribution; β=2 is optimal for "
            "Gaussian priors (Wan-van der Merwe)."
        ),
        **audience("operator"),
    )
    ukf15_kappa: Optional[float] = Field(
        None,
        ge=-20.0,
        le=10.0,
        description=(
            "UKF15 secondary scaling parameter κ. For an n-dimensional state "
            "the textbook Wan-van der Merwe pick is κ = 3−n (so κ = −12 for "
            "n=15); envelope [−20, 10] covers that heuristic through n=23. "
            "The scaled-UKF default is 0.0."
        ),
        **audience("operator"),
    )
    ekf_r_diag: Optional[List[float]] = Field(
        None,
        description=(
            "EKF/UKF/CKF per-sensor measurement VARIANCES (R is isotropic per "
            "sensor; σ=√var). 3 entries [gps_pos_var, gps_vel_var, baro_var] "
            "for ekf15/ukf15/ckf15; +1 [mag_var] = 4 for ekf22. None ⇒ "
            "defaults. Consumer: py_glue/tests/test_navigation_factory_ekf_"
            "tuning.py + navigation calibration notebooks (advanced filter "
            "tuning; the EKF defaults match nominal sensor datasheets)."
        ),
        **audience("expert"),
    )
    sensor_noise_seed: Optional[int] = Field(
        None,
        ge=0,
        le=9_007_199_254_740_991,
        description=(
            "Seed for synthetic IMU/GPS/baro/magnetometer measurement noise. "
            "It changes only the sampled physical sensor sequence; ekf_r_diag "
            "continues to define estimator confidence independently. None uses "
            "the canonical deterministic seed. Monte Carlo assigns base_seed+i."
        ),
        **audience("expert"),
    )
    # ── J-EKF15-AIDING (2026-07-10) — EKF15 aiding + FDIR recovery knobs ──
    #
    # 11 fields exposing the ``_apply_ekf15_stability_flooring`` literals in
    # ``gnc_factories.py:411-449`` that were hardcoded server-side without any
    # operator provenance (Rule #36) or tunability (Rule #99). The four
    # sub-groups map 1:1 onto the C++ EKF15 aiding mechanisms:
    #
    #   * ``cov_floor_*``          — Kalman covariance diagonal floors
    #                                (Titterton & Weston prescribed lower
    #                                bounds that keep attitude / IMU-bias
    #                                observable through GPS-anchored velocity
    #                                updates when a real biased chip drives
    #                                the covariance to zero over-confidence).
    #   * ``velocity_attitude_*``  — NHC (non-holonomic constraint):
    #                                velocity-vector attitude aid using GPS
    #                                velocity as the primary observation of
    #                                body-frame trim AoA.
    #   * ``gravity_leveling_*``   — accelerometer-leveling attitude aid:
    #                                low-dynamics pitch/roll reference from
    #                                specific-force magnitude (Titterton &
    #                                Weston, Groves).
    #   * ``reacquire_*``          — FDIR innovation-gate re-acquisition:
    #                                on sustained χ² rejection, inflate the
    #                                attitude covariance so the absolute aids
    #                                pass the gate and recover.
    #
    # Each field is Optional[float]; None ⇒ the C++ ``EKF15NavConfig`` default
    # (bit-exact legacy path, Rule #20). The factory applies each override via
    # ``getattr(params, X, None)`` guard so an all-None NavigationParams keeps
    # the pre-J-EKF15-AIDING trajectory byte-identical. All are ``operator``
    # audience — these are aviator-grade EKF15 aiding tunables, not solver
    # numerics (Rule #47).
    #
    # Envelopes reflect Rule #32 physical bounds:
    #   * σ floors: bounded by realistic sensor+process noise magnitudes.
    #   * NHC AoA tol: 0 – 15° (beyond that the constraint fights real lift-trim AoA).
    #   * NHC min speed: 5 – 100 m/s (below 5 m/s GPS velocity has no attitude info).
    #   * Gravity leveling accel tol: 0.5 – 5 m/s² (~0.05 – 0.5 g).
    #   * Reacquire σ: 0.05 – 1.5 rad on attitude, 0.005 – 0.5 rad/s on gyro bias.
    #   * Reacquire threshold: 1 – 100 (rejection steps); decay: 0.5 – 0.999.
    ekf15_cov_floor_att_rad: Optional[float] = Field(
        None,
        gt=0.0,
        le=0.5,
        description=(
            "EKF15 attitude covariance diagonal FLOOR (rad; default 0.0175 ≈ "
            "1.0° 1σ). Below this floor the filter enters lockout (over-"
            "confidence prevents corrections from biased-IMU divergence). "
            "Only applied for library/custom sensor modes."
        ),
        **audience("operator"),
    )
    ekf15_cov_floor_gyro_bias_rad_s: Optional[float] = Field(
        None,
        gt=0.0,
        le=1.0,
        description=(
            "EKF15 gyro-bias covariance diagonal FLOOR (rad/s; default 0.02 ≈ "
            "1.15°/s 1σ). Keeps the bias estimate adaptive against real "
            "turn-on and temperature-dependent gyro-bias uncertainty."
        ),
        **audience("operator"),
    )
    ekf15_cov_floor_accel_bias_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=5.0,
        description=(
            "EKF15 accelerometer-bias covariance diagonal FLOOR (m/s²; "
            "default 0.1). Keeps the accel-bias adaptive through GPS "
            "outages + boost transients."
        ),
        **audience("operator"),
    )
    ekf15_velocity_attitude_aoa_tol_rad: Optional[float] = Field(
        None,
        ge=0.0,
        le=0.26,
        description=(
            "EKF15 NHC (velocity-vector attitude aid) AoA tolerance (rad; "
            "default 0.105 ≈ 6°). Wide enough not to fight real trim AoA; "
            "narrow enough to keep the constraint informative. 0 ⇒ disable."
        ),
        **audience("operator"),
    )
    ekf15_velocity_attitude_min_speed_m_s: Optional[float] = Field(
        None,
        ge=5.0,
        le=100.0,
        description=(
            "EKF15 NHC minimum speed to activate (m/s; default 30). Below "
            "this speed GPS velocity carries no attitude information (Groves)."
        ),
        **audience("operator"),
    )
    ekf15_gravity_leveling_accel_tol_m_s2: Optional[float] = Field(
        None,
        ge=0.0,
        le=5.0,
        description=(
            "EKF15 gravity-leveling specific-force band around 1 g (m/s²; "
            "default 2.0 ≈ 0.2 g). Wider ⇒ more cruise/turn ticks aided; "
            "tighter ⇒ rejects thrust/hard-pull ticks (Titterton & Weston)."
        ),
        **audience("operator"),
    )
    ekf15_gravity_leveling_sigma_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=5.0,
        description=(
            "EKF15 gravity-leveling measurement σ (m/s²; default 0.5). Lower "
            "⇒ stronger low-dynamics attitude reference (more filter trust)."
        ),
        **audience("operator"),
    )
    ekf15_reacquire_att_sigma_rad: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.5,
        description=(
            "EKF15 FDIR reacquire attitude re-open σ (rad; default 0.5 ≈ 29°). "
            "On sustained χ² rejection the covariance inflates to this σ so "
            "absolute aids (mag/gravity) can pass the gate and recover. "
            "0 ⇒ disable reacquire."
        ),
        **audience("operator"),
    )
    ekf15_reacquire_gyro_bias_sigma_rad_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=0.5,
        description=(
            "EKF15 FDIR reacquire gyro-bias re-open σ (rad/s; default 0.05 ≈ "
            "2.9°/s). Companion to the attitude re-open."
        ),
        **audience("operator"),
    )
    ekf15_reacquire_rejection_accum_threshold: Optional[float] = Field(
        None,
        ge=1.0,
        le=200.0,
        description=(
            "EKF15 FDIR sustained-rejection threshold (accumulated units; "
            "default 30). Higher ⇒ waits longer before triggering reacquire "
            "(rejects noise); lower ⇒ recovers faster from real divergence."
        ),
        **audience("operator"),
    )
    ekf15_reacquire_rejection_decay: Optional[float] = Field(
        None,
        ge=0.0,
        lt=1.0,
        description=(
            "EKF15 FDIR rejection accumulator decay (per-tick; default 0.9). "
            "Higher ⇒ longer memory of past rejections; lower ⇒ faster reset."
        ),
        **audience("operator"),
    )
    sensor_noise_multipliers: Optional[Dict[str, float]] = Field(
        None,
        description=(
            "Per-sensor noise multiplier (1.0 = nominal). Consumed by "
            "the noisy-truth and Kalman simulation backends to scale physical "
            "sensor Gaussian noise without rewriting EKF R. "
            "Keys: 'imu_accel', 'imu_gyro', 'gps_pos', 'gps_vel', 'baro', "
            "'mag'. Missing keys default to 1.0 (no scaling)."
        ),
        **audience("operator"),
    )

    @field_validator("ekf_q_diag", "ekf_r_diag")
    @classmethod
    def _ekf_diag_finite_positive(
        cls, v: Optional[List[float]]
    ) -> Optional[List[float]]:
        if v is None:
            return None
        if not v:
            raise ValueError("EKF noise diagonal must be non-empty")
        if any((not math.isfinite(x)) or x <= 0.0 for x in v):
            raise ValueError(
                "EKF noise diagonal entries must be finite and "
                "strictly positive (variance ≥ 0 strictly; Rule #12 "
                "R-floor handled C++-side)"
            )
        # The factory squares Q densities and square-roots R variances.  A
        # merely-finite 1e308 input therefore overflows Q on the first predict
        # and aborts navigation at t=dt.  1e12 is already many orders beyond
        # any supported IMU/GPS/baro/magnetometer envelope while retaining a
        # wide adversarial stress range without intermediate overflow.
        if any(x > 1.0e12 for x in v):
            raise ValueError(
                "EKF noise diagonal entries must be <= 1e12; larger values "
                "are outside the supported physical/numerical envelope"
            )
        return v

    @field_validator("sensor_noise_multipliers")
    @classmethod
    def _multipliers_non_negative(
        cls, v: Optional[Dict[str, float]]
    ) -> Optional[Dict[str, float]]:
        if v is None:
            return None
        known_channels = {
            "imu_accel",
            "imu_gyro",
            "gps_pos",
            "gps_vel",
            "baro",
            "mag",
        }
        unknown = sorted(set(v) - known_channels)
        if unknown:
            raise ValueError(
                "sensor_noise_multipliers contains unknown channel(s) "
                f"{unknown}; expected a subset of {sorted(known_channels)}"
            )
        for key, val in v.items():
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(
                    f"sensor_noise_multipliers[{key!r}]={val} must be "
                    "finite and non-negative"
                )
            # Stage 3 exposes 0..10x.  Keep a wider API-only adversarial range
            # (the influence suite deliberately uses 300x), but reject values
            # large enough to overflow a downstream sigma multiplication.
            if val > 1_000.0:
                raise ValueError(
                    f"sensor_noise_multipliers[{key!r}]={val} exceeds the "
                    "supported 1000x stress envelope"
                )
        return v


class AllocationParams(BaseModel):
    """Optional tuning knobs forwarded to the allocator factory.

    Consumed by ``gnc_factories.build_allocator_backend(name, params=...)``.
    The C++ ``BlendedAllocator`` schedules fins / TVC / RCS by dynamic
    pressure: low-q ⇒ RCS-dominant (exo-atmospheric), mid-q ⇒ TVC,
    high-q ⇒ aerodynamic fins. This struct surfaces the two switching
    thresholds. The misleading "70/20/10 mix" comment that lived in
    ``gnc_factories.py`` until R7.1.2 referred to a planned weighting
    scheme that was never implemented; the actual scheduler is q-based.
    """

    blender_q_low_pa: Optional[float] = Field(
        None,
        gt=0.0,
        le=1_000_000.0,
        description=(
            "Lower dynamic-pressure switching threshold (Pa). Below "
            "this q, the blender hands authority to the RCS / cold-gas "
            "channel. C++ default 100 Pa. Must be < blender_q_high_pa."
        ),
        **audience("operator"),
    )
    blender_q_high_pa: Optional[float] = Field(
        None,
        gt=0.0,
        le=1_000_000.0,
        description=(
            "Upper dynamic-pressure switching threshold (Pa). Above "
            "this q, the blender hands authority to the fin channel. "
            "C++ default 1000 Pa. Must be > blender_q_low_pa."
        ),
        **audience("operator"),
    )

    # ── FinAllocator operator tunables (J-FINALLOC-UI, 2026-07-10) ─────────
    # The founding "rich backend, thin UI" gap: FinAllocatorParams carries 11
    # fields but only the two blender q-thresholds ever reached the operator.
    # These three surface the genuinely operator-tunable fin knobs. The aero
    # effectiveness (cm/cn/cl_delta) + reference geometry (s_ref/d_ref) +
    # layout/location are DERIVED domain facts (Rule #37/#103) — displayed
    # read-only, never authored here. Each None ⇒ the C++ FinAllocatorParams
    # default (bit-exact, Rule #20). Consumed by the ``fins`` allocator and
    # the fin leg of ``blended`` (gnc_factories._fin_params).
    fin_q_dyn_floor_pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1_000_000.0,
        description=(
            "Dynamic-pressure floor (Pa) below which the fin allocator emits "
            "zero deflection — the fins have no authority in near-vacuum / "
            "very-low-q. C++ default 50 Pa."
        ),
        **audience("operator"),
    )
    fin_delta_trim_deg: Optional[List[float]] = Field(
        None,
        min_length=4,
        max_length=4,
        description=(
            "Per-fin trim bias [d1, d2, d3, d4] (deg) added after the "
            "inverse-mixer — models a rigged / mis-trimmed fin set. Each "
            "element in [-30, 30]. None \u21d2 C++ default {0,0,0,0}."
        ),
        **audience("operator"),
    )
    fin_delta_scale: Optional[List[float]] = Field(
        None,
        min_length=4,
        max_length=4,
        description=(
            "Per-fin effectiveness multiplier [s1, s2, s3, s4] (dimensionless) "
            "applied to each physical fin deflection — models a degraded / "
            "oversized actuator. Each element in [0, 3]. None \u21d2 C++ "
            "default {1,1,1,1}."
        ),
        **audience("operator"),
    )

    # ── TVCAllocator operator tunables (J-TVC-UI, 2026-07-10) ────────────
    # Second half of the founding "rich backend, thin UI" gap: the
    # TVCAllocator ships 3 params (L_tvc, gimbal_max_rad, thrust_floor)
    # frozen at C++ defaults for every vehicle. Both L_tvc + gimbal_max_rad
    # are genuinely per-airframe (moment arm + hardware gimbal stop);
    # thrust_floor is a numerical guard exposed for completeness. Each
    # None ⇒ C++ default. Consumed by the standalone `tvc` allocator. TVC is
    # not a leg of `blended` until the simulator thrust plant consumes gimbal.
    tvc_l_arm_m: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "TVC gimbal moment arm (m) — distance from CG to the gimbal "
            "pivot. Sets the moment produced per radian of gimbal deflection "
            "(M = T·L·sin(\u03b8)). C++ default 0.5 m."
        ),
        **audience("operator"),
    )
    tvc_gimbal_max_deg: Optional[float] = Field(
        None,
        gt=0.0,
        le=30.0,
        description=(
            "TVC gimbal deflection limit (deg, symmetric ±). Sets the "
            "mechanical stop the allocator clips to. C++ default ±8\u00b0."
        ),
        **audience("operator"),
    )
    tvc_thrust_floor_n: Optional[float] = Field(
        None,
        ge=0.0,
        le=100_000.0,
        description=(
            "Thrust floor (N) below which TVC has no authority and the "
            "allocator emits zero gimbal deflection (unpowered / tail-off). "
            "C++ default 50 N."
        ),
        **audience("operator"),
    )

    # ── RCSAllocator operator tunables (J-RCS-UI, 2026-07-10) ────────────
    # Third leg of the founding allocator gap. RCSAllocatorParams ships 3
    # fields; ``n_thrusters`` is HARD-CONSTRAINED to 6 by the C++ constructor
    # (one-pair-per-axis mixing scheme, allocation.cpp:214) — a domain fact,
    # not a knob, so it is NOT surfaced here (Rule #103 semantic role). The
    # 2 genuine tunables reach the C++ hot path on every allocate():
    #   * ``moment_per_thruster_Nm`` scales duty (M/N) → pulse magnitude
    #   * ``deadband_Nm`` gates when the axis fires (bang-bang hysteresis)
    # Consumed by `rcs` allocator + RCS leg of `blended`
    # (gnc_factories._rcs_params). Each None ⇒ C++ default (bit-exact,
    # Rule #20).
    rcs_moment_per_thruster_nm: Optional[float] = Field(
        None,
        gt=0.0,
        le=10_000.0,
        description=(
            "Moment produced by one thruster firing at 100% duty (N·m). "
            "Sets the axis authority: larger ⇒ shorter pulses for the same "
            "commanded moment. C++ default 5 N·m."
        ),
        **audience("operator"),
    )
    rcs_deadband_nm: Optional[float] = Field(
        None,
        ge=0.0,
        le=10_000.0,
        description=(
            "Moment deadband (N·m). Axis commands smaller than this "
            "magnitude produce no thruster pulse (bang-bang hysteresis "
            "prevents chatter). C++ default 0.05 N·m."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _q_low_below_q_high(self) -> "AllocationParams":
        lo, hi = self.blender_q_low_pa, self.blender_q_high_pa
        if lo is not None and hi is not None and lo >= hi:
            raise ValueError(
                f"AllocationParams: blender_q_low_pa ({lo}) must be "
                f"strictly less than blender_q_high_pa ({hi})"
            )
        # J-FINALLOC-UI — bound each per-fin element (Rule #12 / #32). Field
        # min/max_length already fixes the vector length at 4; here we reject
        # a non-finite or out-of-envelope value so an adversarial payload
        # cannot push a 10,000\u00b0 trim or a negative scale into the mixer.
        if self.fin_delta_trim_deg is not None:
            for i, v in enumerate(self.fin_delta_trim_deg):
                if not math.isfinite(v) or abs(v) > 30.0:
                    raise ValueError(
                        f"AllocationParams: fin_delta_trim_deg[{i}] ({v}) must "
                        f"be finite and within \u00b130\u00b0"
                    )
        if self.fin_delta_scale is not None:
            for i, v in enumerate(self.fin_delta_scale):
                if not math.isfinite(v) or v < 0.0 or v > 3.0:
                    raise ValueError(
                        f"AllocationParams: fin_delta_scale[{i}] ({v}) must be "
                        f"finite and within [0, 3]"
                    )
        # J-TVC-UI — TVC operator tunables envelope + NaN reject.
        if self.tvc_l_arm_m is not None and not math.isfinite(self.tvc_l_arm_m):
            raise ValueError(
                f"AllocationParams: tvc_l_arm_m ({self.tvc_l_arm_m}) must be finite"
            )
        if self.tvc_gimbal_max_deg is not None and not math.isfinite(
            self.tvc_gimbal_max_deg
        ):
            raise ValueError(
                f"AllocationParams: tvc_gimbal_max_deg "
                f"({self.tvc_gimbal_max_deg}) must be finite"
            )
        if self.tvc_thrust_floor_n is not None and not math.isfinite(
            self.tvc_thrust_floor_n
        ):
            raise ValueError(
                f"AllocationParams: tvc_thrust_floor_n "
                f"({self.tvc_thrust_floor_n}) must be finite"
            )
        # J-RCS-UI — RCS operator tunables envelope + NaN reject.
        if self.rcs_moment_per_thruster_nm is not None and not math.isfinite(
            self.rcs_moment_per_thruster_nm
        ):
            raise ValueError(
                f"AllocationParams: rcs_moment_per_thruster_nm "
                f"({self.rcs_moment_per_thruster_nm}) must be finite"
            )
        if self.rcs_deadband_nm is not None and not math.isfinite(
            self.rcs_deadband_nm
        ):
            raise ValueError(
                f"AllocationParams: rcs_deadband_nm "
                f"({self.rcs_deadband_nm}) must be finite"
            )
        return self


# ---------------------------------------------------------------------------
# J-FRG — Inline Fused Reserve GNC params (operator-authored from UI).
#
# When gnc_mode='fused_reserve', the server builds a FusedReserveConfig from
# the catalog's `frg_gain_schedule`. But FRG is a GENERAL backup system — it
# works with ANY vehicle, even ones without a catalog gain schedule. This
# model carries operator-authored gains inline with the RunRequest so the UI
# can configure FRG for any rocket without catalog pre-authoring.
#
# When present, these OVERRIDE the catalog's frg_gain_schedule (the operator's
# live edits take priority). When absent (None), the catalog is used (backward
# compatible). Each sub-field (phases, terminal, etc.) is independently
# optional: the operator can override just the terminal params while using
# catalog gains for the control loops.
# ---------------------------------------------------------------------------

FrgGainChannelName = Literal[
    "k_att", "k_rate", "k_int", "k_roll",
    "k_att_yaw", "k_rate_yaw", "k_int_yaw",
    "k_inner_pitch", "k_inner_yaw",
    "k_roll_att", "k_roll_int",
]


class FrgGainSurfaceWire(BaseModel):
    """Bounded Mach × altitude overlay, values row-major [mach][altitude]."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    mach_axis: List[float] = Field(..., min_length=2, max_length=16)
    altitude_axis_m: List[float] = Field(..., min_length=2, max_length=16)
    values: List[float] = Field(..., min_length=4, max_length=256)
    output_scale: float = Field(
        default=1.0,
        description=(
            "Finite non-zero signed multiplier applied after interpolation."
        ),
    )

    @model_validator(mode="after")
    def _surface_is_rectangular(self) -> "FrgGainSurfaceWire":
        if len(self.values) != len(self.mach_axis) * len(self.altitude_axis_m):
            raise ValueError(
                "FRG gain surface values must equal Mach×altitude axis size")
        for name, axis in (
            ("mach_axis", self.mach_axis),
            ("altitude_axis_m", self.altitude_axis_m),
        ):
            if any(not math.isfinite(value) for value in axis):
                raise ValueError(f"FRG {name} contains a non-finite value")
            if any(right <= left for left, right in zip(axis, axis[1:])):
                raise ValueError(f"FRG {name} must be strictly increasing")
        if any(not math.isfinite(value) for value in self.values):
            raise ValueError("FRG gain surface contains a non-finite value")
        if not math.isfinite(self.output_scale) or self.output_scale == 0.0:
            raise ValueError(
                "FRG gain surface output_scale must be finite and non-zero")
        return self


class FrgLatchedGainSourceWire(BaseModel):
    """Source channel and scale captured at a regime/phase entry."""

    source_channel: FrgGainChannelName
    scale: float

    @model_validator(mode="after")
    def _scale_is_finite(self) -> "FrgLatchedGainSourceWire":
        if not math.isfinite(float(self.scale)):
            raise ValueError("FRG latched gain source scale must be finite")
        return self


class FrgEntryLatchedGainSourceWire(FrgLatchedGainSourceWire):
    """Entry-latch contract: adds snapshot RETENTION.

    Kept separate from the plain source wire because
    ``transition_from_previous_edge_source`` shares that base and has no
    snapshot to retain — putting the flag on the base leaked a meaningless
    field into an unrelated contract (Rule #102).
    """

    retain_previous_snapshot: bool = False
    """Keep a snapshot taken at an EARLIER causal edge instead of re-capturing.

    Some source laws freeze a value once and then re-scale that same value
    across several later pages. Raj captures ``K_p_integ_acc11`` while still in
    Boost-1 pre-peak (PILOT.CPP:317), then consumes it in Boost-1 post-peak
    (``*0.5``) and throughout Boost-2 (``*1.205`` / ``*2.905`` about q_v4 25).
    Re-capturing at the Boost-2 edge would square the Boost-1 scale, so without
    this the only way to express the law is to freeze a trajectory-specific
    literal into the catalog (Rule #37).
    """


class FrgPhaseGainsWire(BaseModel):
    """One phase's three-loop gains (rational or scalar form)."""

    form: Literal["q_rational", "q_norm_scalar", "none"] = Field(
        "none", description="Gain form for this phase.")
    k_att_num: Optional[List[float]] = Field(None, description="k_att numerator coefficients (ascending q̄ power).")
    k_att_den: Optional[List[float]] = Field(None, description="k_att denominator coefficients.")
    k_rate_num: Optional[List[float]] = Field(None, description="k_rate numerator coefficients.")
    k_rate_den: Optional[List[float]] = Field(None, description="k_rate denominator coefficients.")
    k_int_num: Optional[List[float]] = Field(None, description="k_int numerator coefficients.")
    k_int_den: Optional[List[float]] = Field(None, description="k_int denominator coefficients.")
    k_roll_num: Optional[List[float]] = Field(None, description="k_roll numerator coefficients.")
    k_roll_den: Optional[List[float]] = Field(None, description="k_roll denominator coefficients.")
    k_att_yaw_num: Optional[List[float]] = None
    k_att_yaw_den: Optional[List[float]] = None
    k_rate_yaw_num: Optional[List[float]] = None
    k_rate_yaw_den: Optional[List[float]] = None
    k_int_yaw_num: Optional[List[float]] = None
    k_int_yaw_den: Optional[List[float]] = None
    k_inner_pitch_num: Optional[List[float]] = None
    k_inner_pitch_den: Optional[List[float]] = None
    k_inner_yaw_num: Optional[List[float]] = None
    k_inner_yaw_den: Optional[List[float]] = None
    k_roll_att_num: Optional[List[float]] = None
    k_roll_att_den: Optional[List[float]] = None
    k_roll_int_num: Optional[List[float]] = None
    k_roll_int_den: Optional[List[float]] = None
    gain_surfaces: Optional[Dict[
        FrgGainChannelName, FrgGainSurfaceWire,
    ]] = None
    gain_max_abs: Optional[Dict[
        FrgGainChannelName, Annotated[float, Field(gt=0.0)],
    ]] = Field(
        None,
        description=(
            "Optional post-evaluation magnitude limits by gain channel. "
            "Applied after rational/grid evaluation; omitted channels are "
            "unbounded."
        ),
    )
    # Scalar form (when form='q_norm_scalar'):
    k_att: Optional[float] = Field(None, description="Scalar k_att.")
    k_rate: Optional[float] = Field(None, description="Scalar k_rate.")
    k_int: Optional[float] = Field(None, description="Scalar k_int.")
    k_roll: Optional[float] = Field(None, description="Scalar k_roll.")
    q_floor_pa: float = Field(1.0, gt=0, description="Dynamic pressure floor (Pa).")
    q_min_pa: float = Field(0.0, ge=0.0)
    q_max_pa: float = Field(
        0.0, ge=0.0, description="Exclusive upper q bound; 0 means unbounded.")
    transition_blend_s: Optional[float] = Field(
        None, ge=0, description="Phase-transition blend duration (s). 0 = instant.")
    transition_time_origin: Literal[
        "regime_entry", "previous_sample_boundary"
    ] = Field(
        "regime_entry",
        description=(
            "Causal clock for transition progress. previous_sample_boundary "
            "enters the first destination sample with one executed dt."
        ),
        **audience("operator"),
    )
    transition_from_explicit: Optional[Dict[
        FrgGainChannelName, float,
    ]] = Field(
        None,
        description=(
            "Optional per-channel phase-entry gains. When present, only these "
            "channels ramp; all omitted channels apply the destination page "
            "immediately. Absent preserves previous-page blending."
        ),
    )
    transition_blend_max_fraction: Optional[Dict[
        FrgGainChannelName, Annotated[float, Field(gt=0.0, le=1.0)],
    ]] = Field(
        None,
        description=(
            "Optional maximum normalized transition fraction by channel. "
            "Only authored channels ramp; each stops at this fraction of "
            "the previous-to-destination difference after transition_blend_s."
        ),
        **audience("operator"),
    )
    transition_from_previous_edge_source: Optional[Dict[
        FrgGainChannelName, FrgLatchedGainSourceWire,
    ]] = Field(
        None,
        description=(
            "Optional destination-to-source mapping for a transition whose "
            "from endpoint was captured at the preceding causal edge. The "
            "raw preceding-edge source is multiplied by scale, then blended "
            "toward the live destination expression."
        ),
        **audience("operator"),
    )
    regime_entry_latched_scale: Optional[Dict[
        FrgGainChannelName, float,
    ]] = Field(
        None,
        description=(
            "Optional per-channel scale applied once to the previously "
            "resolved gain at pressure-regime/phase entry. The captured "
            "value applies immediately and is held for the destination "
            "regime; it is not continuously recomputed from q."
        ),
        **audience("operator"),
    )
    regime_entry_latched_from: Optional[Dict[
        FrgGainChannelName, FrgEntryLatchedGainSourceWire,
    ]] = Field(
        None,
        description=(
            "Optional destination-to-source channel capture at a causal "
            "regime edge. The previous page's source channel is multiplied "
            "by scale and held as the destination channel."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _gain_page_is_bounded_and_finite(self) -> "FrgPhaseGainsWire":
        coefficient_fields = (
            "k_att_num", "k_att_den", "k_rate_num", "k_rate_den",
            "k_int_num", "k_int_den", "k_roll_num", "k_roll_den",
            "k_att_yaw_num", "k_att_yaw_den",
            "k_rate_yaw_num", "k_rate_yaw_den",
            "k_int_yaw_num", "k_int_yaw_den",
            "k_inner_pitch_num", "k_inner_pitch_den",
            "k_inner_yaw_num", "k_inner_yaw_den",
            "k_roll_att_num", "k_roll_att_den",
            "k_roll_int_num", "k_roll_int_den",
        )
        for field_name in coefficient_fields:
            values = getattr(self, field_name)
            if values is None:
                continue
            if len(values) > 8:
                raise ValueError(
                    f"FRG {field_name} exceeds the bounded 8-coefficient limit")
            if any(not math.isfinite(float(value)) for value in values):
                raise ValueError(f"FRG {field_name} contains a non-finite value")
            if field_name.endswith("_den") and values and all(
                float(value) == 0.0 for value in values
            ):
                raise ValueError(f"FRG {field_name} cannot be the zero polynomial")
        for field_name in ("k_att", "k_rate", "k_int", "k_roll"):
            value = getattr(self, field_name)
            if value is not None and not math.isfinite(float(value)):
                raise ValueError(f"FRG {field_name} must be finite")
        if self.transition_from_explicit is not None and not (
            self.transition_from_explicit
        ):
            raise ValueError(
                "FRG transition_from_explicit must contain at least one "
                "authored channel"
            )
        for channel, value in (self.transition_from_explicit or {}).items():
            if not math.isfinite(float(value)):
                raise ValueError(
                    f"FRG transition_from_explicit[{channel!r}] "
                    "must be finite"
                )
        if self.transition_blend_max_fraction is not None and not (
            self.transition_blend_max_fraction
        ):
            raise ValueError(
                "FRG transition_blend_max_fraction must contain at least "
                "one authored channel"
            )
        for channel, value in (
            self.transition_blend_max_fraction or {}
        ).items():
            if not math.isfinite(float(value)) or not 0.0 < float(value) <= 1.0:
                raise ValueError(
                    f"FRG transition_blend_max_fraction[{channel!r}] "
                    "must be finite and inside (0, 1]"
                )
        if self.transition_from_previous_edge_source is not None and not (
            self.transition_from_previous_edge_source
        ):
            raise ValueError(
                "FRG transition_from_previous_edge_source must contain at "
                "least one authored destination channel"
            )
        if (
            self.transition_from_previous_edge_source
            and not (self.transition_blend_s is not None
                     and self.transition_blend_s > 0.0)
        ):
            raise ValueError(
                "FRG transition_from_previous_edge_source requires a "
                "positive transition_blend_s"
            )
        if self.regime_entry_latched_scale is not None and not (
            self.regime_entry_latched_scale
        ):
            raise ValueError(
                "FRG regime_entry_latched_scale must contain at least one "
                "authored channel"
            )
        for channel, value in (
            self.regime_entry_latched_scale or {}
        ).items():
            if not math.isfinite(float(value)):
                raise ValueError(
                    f"FRG regime_entry_latched_scale[{channel!r}] "
                    "must be finite"
                )
        if self.regime_entry_latched_from is not None and not (
            self.regime_entry_latched_from
        ):
            raise ValueError(
                "FRG regime_entry_latched_from must contain at least one "
                "authored destination channel"
            )
        overlap = set(self.transition_from_explicit or {}).intersection(
            self.regime_entry_latched_scale or {}
        )
        if overlap:
            raise ValueError(
                "FRG channels cannot define both transition_from_explicit "
                "and regime_entry_latched_scale: "
                + ", ".join(sorted(overlap))
            )
        prior_edge_overlap = set(
            self.transition_from_previous_edge_source or {}
        ).intersection(
            set(self.transition_from_explicit or {})
            | set(self.regime_entry_latched_scale or {})
            | set(self.regime_entry_latched_from or {})
        )
        if prior_edge_overlap:
            raise ValueError(
                "FRG destination channels cannot combine "
                "transition_from_previous_edge_source with another entry "
                "source semantic: "
                + ", ".join(sorted(prior_edge_overlap))
            )
        latch_blend_overlap = set(
            self.transition_blend_max_fraction or {}
        ).intersection(self.regime_entry_latched_scale or {})
        if latch_blend_overlap:
            raise ValueError(
                "FRG channels cannot define both "
                "transition_blend_max_fraction and "
                "regime_entry_latched_scale: "
                + ", ".join(sorted(latch_blend_overlap))
            )
        cross_latch_overlap = set(
            self.regime_entry_latched_from or {}
        ).intersection(
            set(self.regime_entry_latched_scale or {})
            | set(self.transition_from_explicit or {})
            | set(self.transition_blend_max_fraction or {})
            | set(self.transition_from_previous_edge_source or {})
        )
        if cross_latch_overlap:
            raise ValueError(
                "FRG destination channels cannot combine "
                "regime_entry_latched_from with another entry semantic: "
                + ", ".join(sorted(cross_latch_overlap))
            )
        return self


class FrgRegimeGainPageWire(FrgPhaseGainsWire):
    """Strict rational page used only by the causal pressure-regime schedule."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    form: Literal["q_rational"] = "q_rational"


class FrgTerminalLimitCurveWire(BaseModel):
    """Positive terminal command-limit curve num(qbar)/den(qbar), qbar in Pa."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    num: List[float] = Field(min_length=1, max_length=8)
    den: List[float] = Field(default_factory=lambda: [1.0], min_length=1, max_length=8)

    @model_validator(mode="after")
    def _nonzero_polynomials(self) -> "FrgTerminalLimitCurveWire":
        if all(float(value) == 0.0 for value in self.num):
            raise ValueError("terminal limit numerator cannot be the zero polynomial")
        if all(float(value) == 0.0 for value in self.den):
            raise ValueError("terminal limit denominator cannot be the zero polynomial")
        return self


class FrgTerminalEnvelopeBandWire(BaseModel):
    """One contiguous qbar band for terminal pitch/yaw command authority."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    q_min_pa: float = Field(0.0, ge=0)
    q_max_pa: float = Field(
        0.0, ge=0, description="Exclusive upper qbar bound; 0 means unbounded."
    )
    bias_limit_g: FrgTerminalLimitCurveWire
    pitch_limit_g: FrgTerminalLimitCurveWire
    yaw_limit_g: FrgTerminalLimitCurveWire

    @model_validator(mode="after")
    def _ordered_bounds(self) -> "FrgTerminalEnvelopeBandWire":
        if self.q_max_pa > 0.0 and self.q_max_pa <= self.q_min_pa:
            raise ValueError("terminal envelope q_max_pa must exceed q_min_pa")
        return self


class FrgTerminalCommandEnvelopeWire(BaseModel):
    """Pressure-history-aware terminal command caps in g."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    q_floor_pa: float = Field(1.0, gt=0)
    rising_q: List[FrgTerminalEnvelopeBandWire] = Field(min_length=1, max_length=8)
    falling_q: List[FrgTerminalEnvelopeBandWire] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _complete_nonoverlapping_bands(self) -> "FrgTerminalCommandEnvelopeWire":
        for name, bands in (("rising_q", self.rising_q), ("falling_q", self.falling_q)):
            if bands[0].q_min_pa != 0.0:
                raise ValueError(f"terminal {name} must start at q_min_pa=0")
            for previous, current in zip(bands, bands[1:]):
                if previous.q_max_pa <= 0.0:
                    raise ValueError(f"terminal {name} has bands after an unbounded band")
                if previous.q_max_pa != current.q_min_pa:
                    raise ValueError(f"terminal {name} bands must be contiguous")
            if bands[-1].q_max_pa != 0.0:
                raise ValueError(f"terminal {name} must end with q_max_pa=0")
        return self


class FrgGlideCruiseLimitBandWire(BaseModel):
    """One contiguous qbar band of the glide inner acceleration clamp."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    q_min_pa: float = Field(0.0, ge=0)
    q_max_pa: float = Field(
        0.0, ge=0, description="Exclusive upper qbar bound; 0 means unbounded."
    )
    limit_g: FrgTerminalLimitCurveWire

    @model_validator(mode="after")
    def _ordered_bounds(self) -> "FrgGlideCruiseLimitBandWire":
        if self.q_max_pa > 0.0 and self.q_max_pa <= self.q_min_pa:
            raise ValueError("glide inner-limit q_max_pa must exceed q_min_pa")
        return self


class FrgGlideCruiseLimitEnvelopeWire(BaseModel):
    """v4's q-scheduled glide clamp, applied BEFORE the fixed cap.

    Mirrors the terminal command envelope (Rule #23): bands are selected by the
    falling-q latch, then by [q_min_pa, q_max_pa). Either page may be omitted;
    an omitted page simply leaves that pressure history un-clamped (Rule #20).
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    q_floor_pa: float = Field(1.0, gt=0)
    rising_q: List[FrgGlideCruiseLimitBandWire] = Field(
        default_factory=list, max_length=8
    )
    falling_q: List[FrgGlideCruiseLimitBandWire] = Field(
        default_factory=list, max_length=8
    )

    @model_validator(mode="after")
    def _contiguous_bands(self) -> "FrgGlideCruiseLimitEnvelopeWire":
        for name, bands in (
            ("rising_q", self.rising_q),
            ("falling_q", self.falling_q),
        ):
            if not bands:
                continue
            for previous, current in zip(bands, bands[1:]):
                if previous.q_max_pa <= 0.0:
                    raise ValueError(
                        f"glide {name} has bands after an unbounded band"
                    )
                if previous.q_max_pa != current.q_min_pa:
                    raise ValueError(f"glide {name} bands must be contiguous")
        return self


class FrgTerminalWire(BaseModel):
    """Typed terminal guidance law and pressure-dependent command authority."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    N: Optional[float] = Field(None, gt=0, le=10, description="PN gain (N'). Typically 3-5.")
    impact_angle_deg: Optional[float] = Field(None, ge=-90, le=90, description="Desired impact angle (deg below horizon, negative = diving).")
    tau_pn_s: Optional[float] = Field(None, gt=0, description="Bias time constant (s).")
    accel_limit_g: Optional[float] = Field(None, gt=0, description="Hard pitch acceleration-command cap (g).")
    pitch_law: Literal[
        "biased_proportional_navigation", "los_rate_acceleration"
    ] = "biased_proportional_navigation"
    pitch_los_rate_scale: Optional[float] = Field(None, gt=0)
    pitch_los_rate_gain: Optional[float] = Field(None, gt=0)
    pitch_range_squared_floor_m2: Optional[float] = Field(None, gt=0)
    yaw_law: Optional[Literal["proportional_navigation", "los_rate"]] = None
    yaw_los_rate_gain: Optional[float] = Field(None, ge=0)
    yaw_command_sign: Optional[Literal[-1, 1]] = None
    yaw_accel_limit_g: Optional[float] = Field(None, gt=0)
    vertical_range_floor_m: Optional[float] = Field(None, gt=0)
    horizontal_range_floor_m: Optional[float] = Field(None, gt=0)
    pitch_axis: Literal[
        "unsigned_horizontal_magnitude", "launch_to_target_axis"
    ] = "unsigned_horizontal_magnitude"
    pitch_gate: Literal[
        "none", "target_ahead_and_not_above", "positive_target_axis_velocity"
    ] = "none"
    yaw_gate: Literal[
        "none", "positive_target_axis_velocity"
    ] = "none"
    gravity_compensation: Literal[
        "flight_path_cosine", "body_attitude_projection"
    ] = "flight_path_cosine"
    command_envelope: Optional[FrgTerminalCommandEnvelopeWire] = None
    engagement_ramp_s: Optional[float] = Field(None, ge=0, description="Terminal engagement ramp duration (s). 0 = immediate.")

    @model_validator(mode="after")
    def _complete_yaw_contract(self) -> "FrgTerminalWire":
        pitch_group = (
            self.pitch_los_rate_scale,
            self.pitch_los_rate_gain,
            self.pitch_range_squared_floor_m2,
        )
        if self.pitch_law == "los_rate_acceleration" and any(
            value is None for value in pitch_group
        ):
            raise ValueError(
                "terminal los_rate_acceleration requires scale, gain, and "
                "squared-range floor"
            )
        if (
            self.pitch_law == "biased_proportional_navigation"
            and any(value is not None for value in pitch_group)
        ):
            raise ValueError(
                "terminal M_acc pitch parameters require "
                "pitch_law='los_rate_acceleration'"
            )
        group = (
            self.yaw_law,
            self.yaw_los_rate_gain,
            self.yaw_command_sign,
            self.yaw_accel_limit_g,
            self.vertical_range_floor_m,
            self.horizontal_range_floor_m,
        )
        if any(value is not None for value in group) and any(
            value is None for value in group
        ):
            raise ValueError(
                "terminal yaw law, gain, sign, hard cap, and both range floors "
                "must be authored together"
            )
        if self.yaw_law == "los_rate" and not (
            self.yaw_los_rate_gain is not None and self.yaw_los_rate_gain > 0.0
        ):
            raise ValueError("terminal los_rate requires yaw_los_rate_gain > 0")
        return self


class FrgBoostSpeedBiasRuleWire(BaseModel):
    """One first-match burnout-speed bias rule authored by the vehicle."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    reference_pitch_min_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    reference_pitch_max_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    require_guided: Optional[bool] = None
    bias_mps: float

    @model_validator(mode="after")
    def _ordered_reference_pitch(self) -> "FrgBoostSpeedBiasRuleWire":
        if (
            self.reference_pitch_min_deg is not None
            and self.reference_pitch_max_deg is not None
            and self.reference_pitch_max_deg <= self.reference_pitch_min_deg
        ):
            raise ValueError(
                "speed-bias reference-pitch max must be greater than min"
            )
        return self


class FrgBoostTrimRuleWire(BaseModel):
    """One guarded, first-match rule in a catalog-owned shaping stage."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    value_min_deg: Optional[float] = None
    value_max_deg: Optional[float] = None
    reference_pitch_min_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    reference_pitch_max_deg: Optional[float] = Field(None, ge=-90.0, le=90.0)
    require_guided: Optional[bool] = None
    require_trajectory_raise: Optional[bool] = None
    scale: float = 1.0
    use_coefficient: bool = False
    assign: bool = False

    @model_validator(mode="after")
    def _ordered_guards(self) -> "FrgBoostTrimRuleWire":
        if (
            self.value_min_deg is not None
            and self.value_max_deg is not None
            and self.value_max_deg <= self.value_min_deg
        ):
            raise ValueError("trim-rule value max must be greater than min")
        if (
            self.reference_pitch_min_deg is not None
            and self.reference_pitch_max_deg is not None
            and self.reference_pitch_max_deg <= self.reference_pitch_min_deg
        ):
            raise ValueError(
                "trim-rule reference-pitch max must be greater than min"
            )
        if self.assign and self.use_coefficient:
            raise ValueError(
                "an assigning trim rule cannot also use the shape coefficient"
            )
        return self


class FrgBoostTrimShapeWire(BaseModel):
    """Generic polynomial coefficient and ordered shaping stages."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    coefficient_num: List[float] = Field(default_factory=list, max_length=16)
    coefficient_den: List[float] = Field(default_factory=list, max_length=16)
    coefficient_scale: float = 1.0
    stages: List[List[FrgBoostTrimRuleWire]] = Field(
        default_factory=list, max_length=8
    )

    @model_validator(mode="after")
    def _complete_coefficient(self) -> "FrgBoostTrimShapeWire":
        if bool(self.coefficient_num) != bool(self.coefficient_den):
            raise ValueError(
                "boost-trim coefficient numerator and denominator must be "
                "authored together"
            )
        if any(not stage for stage in self.stages):
            raise ValueError("boost-trim shaping stages cannot be empty")
        if any(len(stage) > 16 for stage in self.stages):
            raise ValueError("a boost-trim shaping stage supports at most 16 rules")
        if any(
            rule.use_coefficient for stage in self.stages for rule in stage
        ) and not self.coefficient_num:
            raise ValueError(
                "coefficient-using trim rules require an authored coefficient"
            )
        return self


class FrgBoostVelocityTrimWire(BaseModel):
    """v4 velocity-loss boost trim params (theta_p/psi_p, GUIDANCE.cpp:139-215).

    A guidance-level loft/bearing correction latched at Boost2 entry from the
    achieved-speed deficit vs the burnout-speed reference. Neutral when
    burnout_speed_mps ≤ 0 and lateral_ref_speed_mps == 0 (pure table tracking).
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    burnout_speed_mps: float = Field(
        0.0, ge=0, description="VburnOut reference (m/s). ≤0 ⇒ pitch trim off.")
    kv: float = Field(0.7, gt=0, description="Pitch velocity gain (v4 kv).")
    lateral_ref_speed_mps: float = Field(
        0.0, description="vzm_c cross-track velocity reference (m/s). 0 ⇒ yaw trim off.")
    k_lateral: float = Field(
        10.0, ge=0, description="Lateral trim gain (v4 psi_p, 0.1·100).")
    reference_pitch_deg: float = Field(
        0.0,
        ge=-90.0,
        le=90.0,
        description=(
            "Guidance datum Teta0 (deg), not the physical launch attitude; "
            "selects the velocity bias and legacy shaping coefficient."
        ),
    )
    pitch_ramp_s: float = Field(
        5.5, gt=0.0, le=60.0,
        description="Time used to ramp the latched pitch trim into command.")
    guided_mode: bool = False
    trajectory_raise_enabled: bool = False
    theta_trim_min_deg: Optional[float] = None
    theta_trim_max_deg: Optional[float] = None
    psi_trim_limit_deg: Optional[float] = Field(None, ge=0.0)
    psi_ramp_s: float = Field(0.0, ge=0.0, le=60.0)
    lateral_deadband: float = Field(0.0, ge=0.0, le=1.0)
    command_fade_in_start_s: float = Field(0.0, ge=0.0)
    command_fade_in_end_s: float = Field(0.0, ge=0.0)
    speed_bias: List[FrgBoostSpeedBiasRuleWire] = Field(
        default_factory=list, max_length=16
    )
    shape: Optional[FrgBoostTrimShapeWire] = None
    post_ramp_rules: List[FrgBoostTrimRuleWire] = Field(
        default_factory=list, max_length=16
    )

    @model_validator(mode="after")
    def _complete_trim_policy(self) -> "FrgBoostVelocityTrimWire":
        if (self.theta_trim_min_deg is None) != (
            self.theta_trim_max_deg is None
        ):
            raise ValueError(
                "theta trim minimum and maximum must be authored together"
            )
        if (
            self.theta_trim_min_deg is not None
            and self.theta_trim_max_deg is not None
            and self.theta_trim_max_deg < self.theta_trim_min_deg
        ):
            raise ValueError("theta trim maximum must be >= minimum")
        if self.command_fade_in_end_s < self.command_fade_in_start_s:
            raise ValueError("command fade-in end must be >= start")
        if any(rule.use_coefficient for rule in self.post_ramp_rules) and (
            self.shape is None or not self.shape.coefficient_num
        ):
            raise ValueError(
                "coefficient-using post-ramp rules require an authored shape "
                "coefficient"
            )
        return self


class FrgStageMachineWire(BaseModel):
    """v4 M_stage() phase-machine thresholds (GUIDANCE.cpp:97).

    When active (t_boost1_end_s > 0 and t_sustain_end_s > t_boost1_end_s), the
    reserve core computes its SixPhase from its OWN clone of v4's M_stage()
    (mission time + plant q̄ + vertical velocity) INSTEAD of mapping the primary
    16-state FlightPhase estimator. This makes the reserve core's phase
    partition bit-match v4 independently of the primary system — the dissimilar-
    redundancy contract — and is what lets the v4 s_s==2 sustain window (which
    gates the velocity-loss trim theta_p/psi_p and the Boost2 gain/saturation
    pages) be reached on ANY airframe, including a single powered stage + passive
    warhead that never trips the physical stage_index-based Boost2 mapping.
    Inactive ⇒ the reserve core keeps mapping the primary FlightPhase (Rule #20).
    """

    t_boost1_end_s: float = Field(
        0.0, ge=0,
        description="v4 t_burn1 — primary boost end (s). ≤0 ⇒ machine INACTIVE.")
    t_sustain_end_s: float = Field(
        0.0, ge=0,
        description=("v4 45 — the Boost2/s_s==2 sustain-window end (s). Must be "
                     "> t_boost1_end_s or the machine is INACTIVE."))
    terminal_qbar_pa: float = Field(
        1.0e4, gt=0,
        description=("Descending-re-entry → Terminal q̄ threshold (Pa). v4 q>1 "
                     "converted to the plant's REAL q̄ (×1e4; Rule #108/#109)."))
    atmos_floor_qbar_pa: float = Field(
        10.0, gt=0,
        description=("'In-atmosphere' q̄ floor (Pa). v4 q>0.001 converted to the "
                     "plant's REAL q̄ (×1e4; Rule #108/#109)."))
    guid_start_s: float = Field(
        0.0, ge=0,
        description="v4 guid_flg gate (s); before this the phase stays Boost1.")
    midcourse_entry_command_ramp_s: float = Field(
        0.0, ge=0,
        description=("v4 s_s==3 gravity-turn command-entry ramp (s), "
                     "GUIDANCE.cpp:899-911. 0 disables the ramp."))
    pressure_sample_boundary: Literal[
        "current_scheduler_tick", "previous_scheduler_tick"
    ] = "current_scheduler_tick"
    actuator_phase_boundary: Literal[
        "current_controller_tick", "previous_controller_tick"
    ] = "current_controller_tick"


class FrgGamaReferenceWire(BaseModel):
    """Nominal reference trajectory the midcourse gama correction tracks.

    Parallel ascending-time arrays (v4 t_pos/x_pos/y_pos/v_pos), sourced from
    the vehicle's dispersion-free reference run. Empty ⇒ correction inactive.
    """

    time_s: List[float] = Field(
        default_factory=list, description="Schedule breakpoints (mission clock, s).")
    downrange_m: List[float] = Field(
        default_factory=list, description="Reference horizontal range from launch (m).")
    altitude_m: List[float] = Field(
        default_factory=list, description="Reference altitude, up positive (m).")
    speed_mps: List[float] = Field(
        default_factory=list, description="Reference horizontal speed (m/s).")


class FrgGamaCorrectionWire(BaseModel):
    """v4 midcourse trajectory-shaping correction (Gama_correction, GUIDANCE.cpp:265).

    An LQR-style feedback on the trajectory-tracking error that produces a
    flight-path-angle correction Δγ = -(L_v·δv + L_x·δx + L_y·δy)/L_gama ADDED to
    the coast (MidcourseAsc/Ballistic/DescentLowQ) pitch command, clamped to
    ±clamp_rad, ramped in over ramp_s, active only while decelerating.

    HONESTY (Rule #36/#109): v4 DEFINED but NEVER CALLED this — a NEW opt-in
    capability that must be MEASURED, not a restored v4 behaviour. Neutral by
    default: L_gama ≤ 0 or an empty reference ⇒ Δγ = 0 (bit-identical, Rule #20).
    """

    L_x: float = Field(0.0, description="Downrange-error gain (v4 L_x).")
    L_y: float = Field(0.0, description="Altitude-error gain (v4 L_y).")
    L_v: float = Field(0.0, description="Speed-error gain (v4 L_v).")
    L_gama: float = Field(
        0.0, description="Normaliser (v4 L_gama). ≤ 0 ⇒ correction INACTIVE.")
    clamp_rad: float = Field(
        0.07, gt=0, description="Command clamp (rad); v4 fixed ±0.07.")
    ramp_s: float = Field(
        3.0, ge=0, description="Entry ramp duration (s); v4 fixed 3 s.")
    reference: Optional["FrgGamaReferenceWire"] = Field(
        None, description="Nominal reference trajectory. None/empty ⇒ inactive.")


class FrgRateFilterWire(BaseModel):
    """v4 body-rate EMA filter (Wx/Wy/Wz_filter, PILOT.CPP:805-807).

    A first-order low-pass on the measured body rates BEFORE the three-loop
    rate feedback (CONTROL, not guidance): filtered = a·raw + (1−a)·prev per
    axis. alpha = 1 (default) ⇒ PASSTHROUGH (no filtering, bit-identical raw
    feedback, Rule #20); alpha ∈ (0,1) ⇒ smoothing (smaller = heavier);
    invalid (≤0, ≥1, NaN) ⇒ passthrough (fail-safe, Rule #12).

    HONESTY (Rule #34/#36): v4 uses this EVERY tick (not dead code) but with
    PHASE-scheduled coefficients (boost a≈0.25; coast roll a≈0.10, pitch/yaw
    a≈0.048) + a 2nd-order terminal lead. This single per-axis EMA is a
    declared simplification whose effect (noise rejection vs phase lag) must be
    measured, not assumed equal to v4.
    """

    alpha_roll: float = Field(
        1.0, description="Roll-rate EMA weight (v4 Wx_filter). 1 ⇒ passthrough.")
    alpha_pitch: float = Field(
        1.0, description="Pitch-rate EMA weight (v4 Wy_filter). 1 ⇒ passthrough.")
    alpha_yaw: float = Field(
        1.0, description="Yaw-rate EMA weight (v4 Wz_filter). 1 ⇒ passthrough.")


class FrgProfileRateFilterWire(FrgRateFilterWire):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["ema", "passthrough", "lead_second_order"] = "ema"
    alpha_roll: float = Field(1.0, gt=0.0, le=1.0)
    alpha_pitch: float = Field(1.0, gt=0.0, le=1.0)
    alpha_yaw: float = Field(1.0, gt=0.0, le=1.0)
    lead_state_feedback: float = Field(0.0, gt=-1.0, lt=1.0)
    lead_output_prev: float = 0.0
    lead_output_raw: float = 1.0
    initial_state: Literal["first_sample", "zero_state"] = Field(
        "first_sample",
        description=(
            "Filter-memory initialization. first_sample is the generic "
            "modern default; zero_state reproduces Raj's launch-gated "
            "Wx/Wy/Wz_filter globals."
        ),
    )


class FrgControlFrameWire(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate_axis_convention: Literal[
        "body_y_pitch_body_z_yaw",
        "legacy_wz_pitch_wy_yaw",
    ] = "body_y_pitch_body_z_yaw"
    yaw_command_axis_convention: Literal[
        "canonical_frd_positive_yaw_right",
        "legacy_fur_positive_yaw_left",
    ] = "canonical_frd_positive_yaw_right"
    angular_rate_reference: Literal[
        "launch_fixed_local",
        "body_relative_inertial",
    ] = Field(
        "launch_fixed_local",
        description=(
            "Reference frame of the body-rate signal before filtering. "
            "body_relative_inertial reconstructs Raj Wb by adding the "
            "launch-frame Earth rate projected into body axes."
        ),
    )
    roll_attitude_reference: Literal[
        "launch_fixed_local",
        "launch_inertial",
    ] = Field(
        "launch_fixed_local",
        description=(
            "Reference frame used for the bank angle consumed by the FRG "
            "roll PI and all bank rotations. launch_inertial advances the "
            "launch-fixed basis by Earth rotation before extracting roll."
        ),
    )
    pitch_rate_feedback: Literal[
        "body_rate",
        "alpha_dot_gravity_compensated",
    ] = "body_rate"
    rotate_rates_by_bank: bool = False
    rotate_output_by_bank: bool = False


class FrgInnerRateIntegratorWire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    enabled: bool = False
    # v4 gates the two inner-rate integrators with DIFFERENT conditions, so one
    # flag cannot reproduce it: the yaw loop runs in boost and terminal
    # (PILOT.CPP:929-945) while the pitch loop is terminal-only
    # (PILOT.CPP:1016, zeroed for s_s 3 and 5). Both default true so an
    # existing single-flag catalog keeps its behaviour.
    pitch_enabled: bool = True
    yaw_enabled: bool = True
    pitch_limit_bias_rad: float = Field(0.0, ge=0.0)
    pitch_limit_slope_rad_per_pa: float = Field(0.0, ge=0.0)
    yaw_limit_bias_rad: float = Field(0.0, ge=0.0)
    yaw_limit_slope_rad_per_pa: float = Field(0.0, ge=0.0)


class FrgLaunchGateWire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    distance_metric: Literal[
        "planar_distance",
        "firing_frame_longitudinal",
    ] = "planar_distance"
    blend_gains_from_neutral_on_release: bool = False
    max_hold_time_s: float = Field(..., ge=0.0)
    max_hold_downrange_m: float = Field(..., ge=0.0)


class FrgPressureTrackingWire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    coordinate_semantics: Literal[
        "physical_dynamic_pressure",
        "recovered_v4_controller_coordinate",
    ] = "physical_dynamic_pressure"
    q_floor_pa: float = Field(10.0, gt=0.0)
    boost1_q_floor_pa: float = Field(300.0, gt=0.0)
    boost_low_q_threshold_pa: float = Field(160000.0, gt=0.0)
    boost_falling_confirm_samples: int = Field(6, ge=1, le=65535)
    terminal_falling_confirm_samples: int = Field(4, ge=1, le=65535)


class FrgSurfaceMachCoordinateWire(BaseModel):
    """Coordinate an authored gain_surfaces Mach axis is calibrated in.

    This is a meaning contract, not a unit conversion: the axis numbers are
    the same either way, so feeding the wrong coordinate silently reads a
    different table cell instead of failing. Raj v4 does not model Mach --
    PILOT.CPP:194 indexes by ``Vm_t / 330`` against a fixed reference speed
    and says so in its own comment -- and ``Mach_table`` (PILOT.CPP:35) is
    copied verbatim into the catalog.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    semantics: Literal[
        "physical_mach",
        "recovered_v4_fixed_reference_speed",
    ] = "physical_mach"
    reference_speed_mps: float = Field(330.0, gt=0.0)


class FrgFirstOrderActuatorModelWire(BaseModel):
    """FRG-only first-order fin plant.

    This is deliberately nested in the causal profile: selecting it affects
    only ``gnc_mode=fused_reserve``.  The primary separated GNC continues to
    consume ``RunRequest.actuator_override`` and is never changed by this
    profile.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["first_order"] = "first_order"
    tau_servo_s: float = Field(..., gt=0.0, le=1.0)
    delta_max_deg: float = Field(..., gt=0.0, le=90.0)
    delta_min_deg: float = Field(..., ge=-90.0, lt=0.0)
    rate_max_dps: float = Field(..., gt=0.0, le=2000.0)


class FrgSecondOrderActuatorModelWire(BaseModel):
    """FRG-only second-order servo + phase-dependent FIFO plant."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["second_order_delay"] = "second_order_delay"
    natural_frequency_rad_s: float = Field(..., gt=0.0, le=2000.0)
    damping_ratio: float = Field(..., ge=0.0, le=5.0)
    rate_max_dps: float = Field(..., gt=0.0, le=2000.0)
    hard_stop_max_deg: float = Field(..., gt=0.0, le=180.0)
    hard_stop_min_deg: float = Field(..., ge=-180.0, lt=0.0)
    hard_stop_enabled: bool = True
    delay_steps: int = Field(..., ge=0, le=255)
    terminal_delay_steps: int = Field(..., ge=0, le=255)
    delay_buffer_size: int = Field(..., ge=1, le=256)
    rate_limit_mode: Literal[
        "velocity_state", "position_derivative"
    ] = "velocity_state"
    integration_mode: Literal[
        "zero_order_hold_per_update",
        "legacy_gill_output_phase_fifo",
    ] = "zero_order_hold_per_update"

    @model_validator(mode="after")
    def _delay_taps_fit_buffer(self) -> "FrgSecondOrderActuatorModelWire":
        if self.delay_buffer_size <= max(
            self.delay_steps, self.terminal_delay_steps
        ):
            raise ValueError(
                "FRG actuator delay_buffer_size must exceed normal and "
                "terminal delay_steps"
            )
        if (
            self.integration_mode == "legacy_gill_output_phase_fifo"
            and self.rate_limit_mode != "position_derivative"
        ):
            raise ValueError(
                "FRG legacy Gill output-phase integration requires "
                "position_derivative rate limiting"
            )
        return self


FrgActuatorModelWire = Annotated[
    FrgFirstOrderActuatorModelWire | FrgSecondOrderActuatorModelWire,
    Field(discriminator="kind"),
]


class FrgOutputAllocationWire(BaseModel):
    """FRG-only Raj virtual-channel priority and physical-fin command caps."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    channel_budget_deg: float = Field(..., gt=0.0, le=180.0)
    minimum_yaw_deg: float = Field(..., ge=0.0, le=180.0)
    minimum_pitch_deg: float = Field(..., ge=0.0, le=180.0)
    minimum_roll_deg: float = Field(..., ge=0.0, le=180.0)
    fin_limit_deg: float = Field(..., gt=0.0, le=180.0)
    terminal_fin_limit_deg: float = Field(..., gt=0.0, le=180.0)
    terminal_fin_limit_qbar_pa: float = Field(..., ge=0.0)
    zero_pitch_yaw_in_ballistic: bool = False
    boost_alpha_roll_guard_enabled: bool = False
    boost_alpha_guard_start_s: float = Field(0.0, ge=0.0)
    boost_alpha_guard_qbar_pa: float = Field(0.0, ge=0.0)
    boost_alpha_trip_deg: float = Field(0.0, ge=0.0, le=90.0)
    boost_alpha_roll_limit_deg: float = Field(0.0, ge=0.0, le=180.0)

    @model_validator(mode="after")
    def _allocation_invariants(self) -> "FrgOutputAllocationWire":
        for name, value in (
            ("minimum_yaw_deg", self.minimum_yaw_deg),
            ("minimum_pitch_deg", self.minimum_pitch_deg),
            ("minimum_roll_deg", self.minimum_roll_deg),
        ):
            if value > self.channel_budget_deg:
                raise ValueError(
                    f"FRG output_allocation {name} must not exceed "
                    "channel_budget_deg"
                )
        if self.terminal_fin_limit_deg > self.fin_limit_deg:
            raise ValueError(
                "FRG output_allocation terminal_fin_limit_deg must not "
                "exceed fin_limit_deg"
            )
        if self.boost_alpha_roll_guard_enabled and (
            self.boost_alpha_guard_qbar_pa <= 0.0
            or self.boost_alpha_trip_deg <= 0.0
            or self.boost_alpha_roll_limit_deg <= 0.0
        ):
            raise ValueError(
                "FRG output_allocation enabled alpha guard requires positive "
                "qbar, alpha-trip, and roll-limit values"
            )
        return self


class FrgControlPhaseProfileWire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    rate_filter: FrgProfileRateFilterWire = Field(
        default_factory=FrgProfileRateFilterWire)
    frame: FrgControlFrameWire = Field(default_factory=FrgControlFrameWire)
    inner_rate_integrator: FrgInnerRateIntegratorWire = Field(
        default_factory=FrgInnerRateIntegratorWire)
    roll_loop: "FrgProfileRollLoopWire" = Field(
        default_factory=lambda: FrgProfileRollLoopWire())
    accel_feedback: "FrgProfileAccelFeedbackWire" = Field(
        default_factory=lambda: FrgProfileAccelFeedbackWire())


class FrgCausalControlProfileWire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    schema_version: Literal[1] = 1
    enabled: bool = True
    launch_gate: FrgLaunchGateWire
    pressure_tracking: FrgPressureTrackingWire = Field(
        default_factory=FrgPressureTrackingWire)
    surface_mach_coordinate: Optional[FrgSurfaceMachCoordinateWire] = Field(
        None,
        description=(
            "Coordinate the gain_surfaces Mach axes are authored in. None "
            "means physical Mach, so omitting it preserves existing "
            "behaviour for every vehicle."
        ),
    )
    actuator_model: Optional[FrgActuatorModelWire] = Field(
        None,
        description=(
            "Plant model used only by fused_reserve. None preserves the "
            "ordinary RunRequest actuator path."
        ),
    )
    output_allocation: Optional[FrgOutputAllocationWire] = Field(
        None,
        description=(
            "Virtual-channel priority and physical-fin command limits used "
            "only by fused_reserve."
        ),
    )
    phases: Dict[str, FrgControlPhaseProfileWire]
    regime_gains: Dict[str, Dict[
        Literal[
            "nominal", "pre_peak_low_q", "pre_peak_high_q", "post_peak",
            "terminal_rising_q", "terminal_falling_q"
        ],
        List[FrgRegimeGainPageWire],
    ]]

    @model_validator(mode="after")
    def _surface_mach_coordinate_is_declared(
        self,
    ) -> "FrgCausalControlProfileWire":
        """A recovered-v4 profile with gain surfaces must declare the axis.

        The Mach-axis numbers are identical under both readings, so an
        undeclared axis does not fail -- it silently reads a different table
        cell. A profile that already declares a recovered-v4 PRESSURE
        coordinate is a v4 clone, so its surfaces were authored from v4's
        ``Mach_table`` too and the reading cannot be left to a default.
        Measured cost of that silence on Raj BL5T1: 92.7% error on the
        terminal inner rate gain.
        """
        if (
            self.pressure_tracking.coordinate_semantics
            != "recovered_v4_controller_coordinate"
            or self.surface_mach_coordinate is not None
        ):
            return self
        for phase, regimes in self.regime_gains.items():
            for regime, bands in regimes.items():
                for index, band in enumerate(bands):
                    if getattr(band, "gain_surfaces", None):
                        raise ValueError(
                            "FRG causal profile declares "
                            "pressure_tracking.coordinate_semantics="
                            "'recovered_v4_controller_coordinate' and "
                            f"regime_gains.{phase}.{regime}[{index}] carries "
                            "gain_surfaces, but surface_mach_coordinate is "
                            "not declared. The Mach axis of a recovered v4 "
                            "table is calibrated in Vm/330 (PILOT.CPP:194), "
                            "not physical Mach, and the two readings are "
                            "numerically indistinguishable -- so this must be "
                            "stated, not defaulted."
                        )
        return self

    @model_validator(mode="after")
    def _profile_is_complete(self) -> "FrgCausalControlProfileWire":
        required = {
            "boost_1", "boost_2", "midcourse_asc", "ballistic",
            "descent_low_q", "terminal",
        }
        missing = required.difference(self.phases)
        if missing:
            raise ValueError(
                "FRG causal profile is missing phase pages: "
                + ", ".join(sorted(missing))
            )
        unknown_phases = set(self.phases).difference(required)
        if unknown_phases:
            raise ValueError(
                "FRG causal profile contains unknown phase pages: "
                + ", ".join(sorted(unknown_phases))
            )
        unknown_gain_phases = set(self.regime_gains).difference(required)
        if unknown_gain_phases:
            raise ValueError(
                "FRG causal profile contains unknown gain phases: "
                + ", ".join(sorted(unknown_gain_phases))
            )
        missing_gain_phases = required.difference(self.regime_gains)
        if missing_gain_phases:
            raise ValueError(
                "FRG causal profile is missing gain phases: "
                + ", ".join(sorted(missing_gain_phases))
            )
        # These are the exact pages the active pressure-state machine can
        # select. Requiring the full set prevents a missing page from silently
        # falling back to the legacy phase schedule (and its historical 1 Pa
        # q-floor) after the causal profile has been enabled.
        required_regimes = {
            "boost_1": {
                "pre_peak_low_q", "pre_peak_high_q", "post_peak",
            },
            "boost_2": {
                "pre_peak_low_q", "pre_peak_high_q", "post_peak",
            },
            "midcourse_asc": {"nominal"},
            "ballistic": {"nominal"},
            "descent_low_q": {"nominal"},
            "terminal": {
                "terminal_rising_q", "terminal_falling_q",
            },
        }
        for phase, regimes in self.regime_gains.items():
            dead_regimes = set(regimes).difference(required_regimes[phase])
            if dead_regimes:
                raise ValueError(
                    f"FRG {phase} contains unreachable pressure regimes: "
                    + ", ".join(sorted(dead_regimes))
                )
            missing_regimes = required_regimes[phase].difference(regimes)
            if missing_regimes:
                raise ValueError(
                    f"FRG {phase} is missing reachable pressure regimes: "
                    + ", ".join(sorted(missing_regimes))
                )
            for regime, bands in regimes.items():
                if not 1 <= len(bands) <= 8:
                    raise ValueError(
                        f"FRG {phase}/{regime} requires 1..8 q bands")
                for band in bands:
                    if band.q_max_pa > 0 and band.q_max_pa <= band.q_min_pa:
                        raise ValueError(
                            f"FRG {phase}/{regime} has invalid q band")
                # Runtime band indices are ordered and bounded. Reject
                # out-of-order input rather than validating a sorted copy but
                # forwarding the original order across the language boundary.
                ordered = bands
                if ordered[0].q_min_pa != 0.0:
                    raise ValueError(
                        f"FRG {phase}/{regime} q bands must start at 0 Pa")
                for index, band in enumerate(ordered[:-1]):
                    if band.q_max_pa <= 0.0:
                        raise ValueError(
                            f"FRG {phase}/{regime} has an unbounded non-final band")
                    if band.q_max_pa != ordered[index + 1].q_min_pa:
                        raise ValueError(
                            f"FRG {phase}/{regime} q bands must be contiguous")
                if ordered[-1].q_max_pa != 0.0:
                    raise ValueError(
                        f"FRG {phase}/{regime} final q band must be unbounded")
        return self


class FrgRollLoopWire(BaseModel):
    """v4 roll-ANGLE PI loop (PILOT.CPP:898-906) — the wings-level regulator.

    v4's roll channel is PI-on-ANGLE + rate, NOT rate-only: a banked airframe is
    driven back to φ = 0 (du_compensate1 = out_integ_roll + K_p·du_roll,
    subtracted from the fin at l.906). FRG carried only the rate term; this block
    ADDS the PI so a static bank is corrected, not just rate-damped (CONTROL).

    The PI gains are authored Q-INVARIANT (k = K·q_design); the loop divides by
    max(q̄, q_floor_pa) to recover physical authority ∝ q̄ (v4 K = base/q,
    PILOT.CPP:658). BOTH k_p_qinv AND k_i_qinv = 0 (default) ⇒ INACTIVE
    (rate-only roll, bit-identical off, Rule #20).

    SEMANTIC CORRECTION (Rule #15): angle_sat_* is the v4 Roll_sat clamp on the
    ANGLE error (l.901), NOT the fin — FRG previously mis-applied its per-phase
    roll_sat as a fin clamp. When this loop is active the fin clamp is bypassed
    (no double-clamp).

    HONESTY (Rule #34/#36/#108): v4 q-SCHEDULES K_p/K_i by phase and gates the
    tighter ±0.01 integrator limit on Boost1; this port uses a single
    q-normalised pair and a q̄-only low-regime gate — declared simplifications
    that must be measured. The Roll_sat slope is authored against the plant's
    real q̄ in Pa (Rule #108), so it is the ISA-converted v4 value.
    """

    k_p_qinv: float = Field(
        0.0, description="Roll-angle P gain, Q-INVARIANT (v4 K_p_integ_roll·q). "
                         "0 (with k_i) ⇒ loop OFF.")
    k_i_qinv: float = Field(
        0.0, description="Roll-angle I gain, Q-INVARIANT (v4 K_i_integ_roll·q). "
                         "0 (with k_p) ⇒ loop OFF.")
    q_floor_pa: float = Field(
        1.0, description="q̄ floor for the ÷ q̄ normalisation (avoid /0).")
    angle_sat_bias_rad: float = Field(
        0.0, description="v4 Roll_sat angle-error clamp bias (3·0.1396=0.4188). "
                         "≤0 ⇒ no angle clamp.")
    angle_sat_slope_rad_per_pa: float = Field(
        0.0, description="v4 Roll_sat slope per real q̄ Pa (3·0.03499·1e-4=1.0497e-5).")
    angle_sat_knee_qbar_pa: float = Field(
        0.0, description="q̄ above which Roll_sat holds the cap (v4 q<15 ⇒ 150000 Pa).")
    angle_sat_cap_rad: float = Field(
        0.0, description="v4 Roll_sat cap (3·0.6632=1.9896 rad).")
    integ_limit_rad: float = Field(
        0.0, description="Roll integrator anti-windup (v4 0.02). ≤0 ⇒ no clamp.")
    integ_limit_lowq_rad: float = Field(
        0.0, description="Tighter low-q̄ anti-windup (v4 0.01 in Boost1). ≤0 ⇒ use "
                         "integ_limit_rad.")
    integ_lowq_qbar_pa: float = Field(
        0.0, description="q̄ below which the tight low-q̄ limit applies (≤0 ⇒ off).")


class FrgAccelFeedbackWire(BaseModel):
    """v4 accelerometer feedback (Azb/Ayb_filter, PILOT.CPP:851-853 filter +
    GUIDANCE.cpp:971-972 closure).

    The acceleration (OUTER) loop of the three-loop autopilot: low-pass the
    MEASURED body load factor and SUBTRACT it from the terminal PN accel command
    (CONTROL, not guidance). The pitch-plane load factor is −accel_body(2)/g
    (= +1 g at level, matching ac_pitch); yaw is accel_body(1)/g.

    gain = 0 (default) ⇒ OPEN loop (command passes through, bit-identical off,
    Rule #20); gain > 0 closes the loop (v4 = 1.0). alpha ∈ (0,1] is the EMA
    weight on the load factor (v4 = 0.25); invalid ⇒ raw (fail-safe, Rule #12).

    v4 uses this on terminal pitch/yaw and boost yaw (not dead code). The typed
    phase profile explicitly selects activation, bank rotation, and both
    feedback signs. The law-command FUR↔FRD convention belongs to the sibling
    frame page because it remains meaningful when this loop is open.
    Rotation operates on modern semantic channels
    pitch=-body-Z/g and yaw=body-Y/g, never copied legacy array indices.
    """

    alpha: float = Field(
        1.0, description="EMA weight on the measured load factor (v4 0.25). "
                         "1 ⇒ raw; invalid (≤0, >1, NaN) ⇒ raw.")
    gain: float = Field(
        0.0, description="Loop-closure gain. 0 ⇒ OPEN loop (off). v4 = 1.0.")
    normalization_gravity_mps2: float = Field(
        9.80665,
        gt=0.0,
        description=(
            "Specific-force divisor in m/s². The general physical default is "
            "standard gravity; a recovered source law may author its exact "
            "normalisation constant."
        ),
    )
    rotate_by_bank: bool = False
    pitch_command_sign: Literal[-1.0, 1.0] = -1.0
    yaw_command_sign: Literal[-1.0, 1.0] = -1.0
    output_semantics: Literal[
        "current_boundary",
        "recovered_previous_boundary",
        "latched_previous_plant_boundary",
    ] = "current_boundary"


class FrgProfileRollLoopWire(FrgRollLoopWire):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    k_p_qinv: float = Field(0.0, ge=0.0)
    k_i_qinv: float = Field(0.0, ge=0.0)
    q_floor_pa: float = Field(1.0, gt=0.0)
    angle_sat_bias_rad: float = Field(0.0, ge=0.0)
    angle_sat_slope_rad_per_pa: float = Field(0.0, ge=0.0)
    angle_sat_knee_qbar_pa: float = Field(0.0, ge=0.0)
    angle_sat_cap_rad: float = Field(0.0, ge=0.0)
    integ_limit_rad: float = Field(0.0, ge=0.0)
    integ_limit_lowq_rad: float = Field(0.0, ge=0.0)
    integ_lowq_qbar_pa: float = Field(0.0, ge=0.0)


class FrgProfileAccelFeedbackWire(FrgAccelFeedbackWire):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    alpha: float = Field(1.0, gt=0.0, le=1.0)
    gain: float = Field(0.0, ge=0.0)


# Resolve the profile's two forward references only after both page models are
# defined.  This is required for catalog validation and inline RunRequest
# validation to share the exact same typed contract.
FrgControlPhaseProfileWire.model_rebuild()
FrgCausalControlProfileWire.model_rebuild()


class FrgGlideCruiseWire(BaseModel):
    """v4 terminal glide-cruise (control_altitude, GUIDANCE.cpp:646 + homing_phase
    hand-off, GUIDANCE.cpp:940).

    GUIDANCE: makes the Terminal phase GLIDING — hold a cruise altitude
    (altitude-hold) until the slant range to the target falls below
    homing_range_m, then blend to biased-PN over blend_s. INACTIVE (bit-identical
    off, Rule #20) when cruise_altitude_m <= 0 OR homing_range_m <= 0.

    HONESTY (Rule #34/#36): the homing gate is range-only (v4 also gates on
    tgo, closing speed and downrange deviation) — a declared simplification
    that must be measured, not assumed equal to v4.
    """

    cruise_altitude_m: float = Field(
        0.0, description="Cruise altitude to hold (hc, m). <= 0 ⇒ INACTIVE.")
    homing_range_m: float = Field(
        0.0, description="Slant range to hand off to biased-PN (m). <= 0 ⇒ "
                         "INACTIVE (a glide with no hand-off never homes).")
    k_alt: float = Field(
        0.05, description="Altitude-error → climb-rate gain (v4 gainalt).")
    k_alt_rate: float = Field(
        0.075, description="Climb-rate-error → load-factor gain (v4 gainaltrate).")
    accel_limit_g: float = Field(
        17.5, description="Load-factor command cap in g (v4 limit(±17.5)).")
    blend_s: float = Field(
        3.0, description="Cruise→PN command blend duration (v4 t_sm = 3 s).")
    homing_range_scale: float = Field(1.0, gt=0.0)
    homing_range_max_tgo_s: float = Field(0.0, ge=0.0)
    traveled_range_gate_m: float = Field(0.0, ge=0.0)
    traveled_range_max_tgo_s: float = Field(0.0, ge=0.0)
    speed_gate_mps: float = Field(0.0, ge=0.0)

    # ── Recovered-source shape (defaults = the prior generic law, Rule #20) ──
    outer_scale: float = Field(
        1.0, gt=0.0,
        description="Scale on the whole altitude-hold bracket (v4 2.53*1.180).")
    low_q_outer_scale: float = Field(
        0.0, ge=0.0,
        description="outer_scale used once the terminal pressure peak has "
                    "latched AND qbar < low_q_qbar_pa (v4 `q<10 && flg_q`). "
                    "<= 0 ⇒ no low-q page.")
    low_q_qbar_pa: float = Field(
        0.0, ge=0.0,
        description="qbar threshold of the low-q page (Pa). <= 0 ⇒ disabled.")
    gravity_reference: Literal[
        "flight_path_cosine", "body_attitude_projection"
    ] = Field(
        "flight_path_cosine",
        description="Attitude the gravity feed-forward projects through. v4 "
                    "control_altitude uses the BODY pitch (grav = cos(tetam)).")
    gravity_normalized_by_g: bool = Field(
        False,
        description="Divide the gravity feed-forward by g, as v4 does when it "
                    "normalises the whole bracket by AGRAV.")
    post_clamp_scale: float = Field(
        1.0, gt=0.0,
        description="Scale applied AFTER the fixed cap (v4 limit(±17.5)*1.51).")
    inner_limit: Optional["FrgGlideCruiseLimitEnvelopeWire"] = Field(
        None,
        description="q-scheduled clamp applied BEFORE the fixed cap (v4 "
                    "acc_limit = 1.309*apc_limit with its rising-q "
                    "multipliers). Absent ⇒ no inner clamp.")

    @model_validator(mode="after")
    def _complete_low_q_page(self) -> "FrgGlideCruiseWire":
        if (self.low_q_outer_scale > 0.0) != (self.low_q_qbar_pa > 0.0):
            raise ValueError(
                "glide low_q_outer_scale and low_q_qbar_pa must be authored "
                "together (both > 0) or both left disabled"
            )
        if (
            self.traveled_range_max_tgo_s > 0.0
            and self.traveled_range_gate_m <= 0.0
        ):
            raise ValueError(
                "glide traveled_range_max_tgo_s requires a positive "
                "traveled_range_gate_m"
            )
        return self


class FrgSaturationPageWire(BaseModel):
    """ONE phase's v4 PILOT saturation page (per-s_s command/roll clamps +
    integrator anti-windup + reset mode, PILOT.CPP:985-1010). CONTROL hygiene.

    Pitch clamp: |du_pitch| <= cmd_pitch_bias_rad + cmd_pitch_slope_rad_per_pa*
    qbar (v4 boost mult*Teta_sat, coast +/-5deg, terminal du_pitch_limit). Yaw
    clamp: |du_yaw| <= cmd_yaw_bias_rad + cmd_yaw_slope_rad_per_pa*qbar (v4 boost
    Psi_sat, coast +/-5deg, terminal 2*qbar). Low-q boost: below cmd_lowq_qbar_pa
    the pitch clamp is multiplied by cmd_lowq_pitch_mult (v4 0.1) and the pitch
    anti-windup uses integ_pitch_lowq_limit (v4 0.05). Roll clamp: |droll| <=
    roll_sat_bias_rad + roll_sat_slope_rad_per_pa*qbar capped at roll_sat_cap_rad.
    Anti-windup: |out_integ_{pitch,yaw}| <= integ_{pitch,yaw}_limit. integ_reset:
    "free" (integrate) or "hold_zero" (v4 coast s_s 3/5 zeroing). A limit <= 0
    disables that clamp; an empty page => un-clamped (bit-identical, Rule #20).

    HONESTY (Rule #108/#109): slopes are authored against the plant's real qbar
    in Pa; NOT bit-exact v4 at altitude (v4's q is non-ISA) — a measured,
    declared divergence (APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa).
    """

    cmd_pitch_bias_rad: float = Field(
        0.0, description="Pitch clamp bias (rad). v4 boost 1.0*Teta_sat=0.12.")
    cmd_pitch_slope_rad_per_pa: float = Field(
        0.0, description="Pitch clamp slope (rad/Pa). v4 boost 3.2e-6.")
    cmd_yaw_bias_rad: float = Field(
        0.0, description="Yaw clamp bias (rad). v4 boost Psi_sat=0.12.")
    cmd_yaw_slope_rad_per_pa: float = Field(
        0.0, description="Yaw clamp slope (rad/Pa). v4 boost 3.2e-6; terminal 2e-4.")
    cmd_lowq_qbar_pa: float = Field(
        0.0, description="Low-q boost threshold (Pa). v4 q<10 ~ 1e5 Pa. <=0 ⇒ off.")
    cmd_lowq_pitch_mult: float = Field(
        1.0, description="Low-q pitch clamp shrink. v4 0.1. 1.0 ⇒ no shrink.")
    integ_pitch_lowq_limit: float = Field(
        0.0, description="Low-q pitch anti-windup. v4 0.05. <=0 ⇒ use integ_pitch_limit.")
    roll_sat_bias_rad: float = Field(
        0.0, description="Roll clamp bias (rad). v4 3*0.1396 = 0.4188.")
    roll_sat_slope_rad_per_pa: float = Field(
        0.0, description="Roll clamp slope (rad/Pa). v4 3*0.03499*1e-4 = 1.0497e-5.")
    roll_sat_cap_rad: float = Field(
        0.0, description="Roll clamp cap (rad). v4 3*0.6632 = 1.9896. <=0 ⇒ off.")
    integ_pitch_limit: float = Field(
        0.0, description="Pitch integrator anti-windup limit. v4 0.15/0.14/0.35. <=0 ⇒ off.")
    integ_yaw_limit: float = Field(
        0.0, description="Yaw integrator anti-windup limit. v4 0.0835. <=0 ⇒ off.")
    integ_yaw_gain_reciprocal_numerator: float = Field(
        0.0,
        description=(
            "Optional dynamic yaw anti-windup numerator. When positive, the "
            "limit is numerator/(active k_int_yaw + reciprocal_bias)."
        ),
    )
    integ_yaw_gain_reciprocal_bias: float = Field(
        0.0,
        description="Positive denominator bias for the dynamic yaw limit.",
    )
    integ_reset: str = Field(
        "free",
        description="'free' (integrate) or 'hold_zero' (v4 coast s_s 3/5 zeroing).")


class FrgSaturationWire(BaseModel):
    """v4 PILOT PER-PHASE saturation schedule + departure protection (CONTROL
    hygiene). Clones v4's per-s_s command/roll clamps + integrator anti-windup +
    coast integrator hold + separation reset + departure guard (PILOT.CPP:985-
    1035).

    `phases` maps a phase key (boost_1, boost_2, midcourse_asc, ballistic,
    descent_low_q, terminal) to its FrgSaturationPageWire; omitted phases are
    un-clamped. departure_* arm the v4 departure guard (PILOT.CPP:1035): if the
    roll rate AND roll fin both exceed their trips the loop zeros integrators +
    commands neutral fins (either <= 0 ⇒ OFF). All empty ⇒ INACTIVE (un-clamped
    loop, bit-identical off, Rule #20).

    HONESTY (Rule #34/#36/#108/#109): slopes are authored against the plant's
    real qbar in Pa (Rule #108 air-data chokepoint), so the raj catalog seeds the
    ISA-converted v4 values — the clamp tracks TRUE qbar, NOT v4's non-ISA q. The
    residual divergence from v4 at altitude is INTENTIONAL (Rule #108 mandates
    real qbar) and measured/declared (APPROXIMATION_REGISTRY::
    frg-saturation-qbar-v4-vs-isa).
    """

    phases: Optional[Dict[str, FrgSaturationPageWire]] = Field(
        None,
        description=(
            "Per-phase saturation pages. Keys: boost_1, boost_2, midcourse_asc, "
            "ballistic, descent_low_q, terminal. Omitted ⇒ un-clamped."
        ),
    )
    departure_roll_rate_rad_s: float = Field(
        0.0,
        description="Departure roll-rate trip (rad/s). v4 90deg/s=1.5708. <=0 ⇒ off.")
    departure_roll_fin_rad: float = Field(
        0.0,
        description="Departure roll-fin trip (rad). v4 14deg=0.2443. <=0 ⇒ off.")


class FrgParams(BaseModel):
    """Inline Fused Reserve GNC parameters — mission/operator-authored.

    Control gains may override the vehicle catalog. Mission-derived reference
    tables are different: boost attitude and lateral schedules arrive together
    from the adopted mission package and never fall back to a rocket catalog.
    """
    phases: Optional[Dict[str, FrgPhaseGainsWire]] = Field(
        None,
        description=(
            "Per-phase three-loop gains. Keys: boost_1, boost_2, "
            "midcourse_asc, ballistic, descent_low_q, terminal."
        ),
    )
    control_profile: Optional[FrgCausalControlProfileWire] = Field(
        None,
        description=(
            "Generic causal FRG control profile. Vehicle policy only; mission "
            "tetac/psic/zm tables remain in the adopted mission fields."
        ),
    )
    terminal: Optional[FrgTerminalWire] = Field(
        None, description="Terminal biased-PN guidance parameters.")
    boost_pitch_schedule_s: Optional[List[float]] = Field(
        None, description="Boost pitch program time points (s).")
    boost_pitch_schedule_deg: Optional[List[float]] = Field(
        None, description="Boost pitch program pitch angles (deg).")
    boost_bearing_schedule_deg: Optional[List[float]] = Field(
        None, description="Boost pitch program bearing angles (deg).")
    boost_pre_table_pitch_hold_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description=(
            "Mission pitch datum held until the first boost-table epoch. "
            "Absent means ordinary endpoint clamping."
        ),
    )
    boost_pre_table_bearing_hold_deg: Optional[float] = Field(
        None,
        ge=-360.0,
        le=360.0,
        description=(
            "Mission bearing datum held until the first boost-table epoch. "
            "Must be authored together with the pitch hold."
        ),
    )
    boost_lateral_schedule_s: Optional[List[float]] = Field(
        None, description="Mission-generated zm reference time points (s).")
    boost_lateral_position_m: Optional[List[float]] = Field(
        None, description="Mission-generated cross-track position reference (m).")
    boost_lateral_velocity_m_s: Optional[List[float]] = Field(
        None, description="Mission-generated cross-track velocity reference (m/s).")
    boost_lateral_k_vz: Optional[float] = Field(
        None, gt=0.0, description="Velocity-error weight for the zm reference.")
    boost_lateral_firing_azimuth_deg: Optional[float] = Field(
        None,
        ge=-360.0,
        le=360.0,
        description="Firing azimuth defining the generated cross-track frame.",
    )
    boost_lateral_cross_track_sign: Optional[Literal[-1.0, 1.0]] = Field(
        None,
        description="Sign mapping from launch NED to the generated zm convention.",
    )
    boost_burnout_reference_speed_mps: Optional[float] = Field(
        None,
        gt=0.0,
        description=(
            "Mission-artifact burnout speed consumed by the boost velocity-loss "
            "trim. The vehicle profile still owns the trim gain/shaping policy."
        ),
    )
    boost_velocity_trim: Optional["FrgBoostVelocityTrimWire"] = Field(
        None,
        description=(
            "v4 velocity-loss boost trim (theta_p/psi_p): a guidance-level "
            "loft/bearing correction from the speed deficit vs burnout speed, "
            "latched at Boost2 entry. None ⇒ pure table tracking."
        ),
    )
    stage_machine: Optional["FrgStageMachineWire"] = Field(
        None,
        description=(
            "v4 M_stage() phase-machine thresholds (GUIDANCE.cpp:97). When "
            "active, the reserve core computes its SixPhase from its own v4 "
            "M_stage clone (time + plant q̄ + vertical velocity) instead of the "
            "primary FlightPhase estimator — so the v4 s_s==2 sustain window "
            "(which gates theta_p/psi_p + the Boost2 pages) is reachable on any "
            "airframe. None ⇒ falls back to the primary FlightPhase mapping "
            "(bit-identical, Rule #20)."
        ),
    )
    gama_correction: Optional["FrgGamaCorrectionWire"] = Field(
        None,
        description=(
            "v4 midcourse trajectory-shaping correction (Gama_correction): an "
            "LQR-style Δγ added to the coast pitch command from the "
            "trajectory-tracking error vs a nominal reference. None ⇒ off. "
            "NOTE: v4 defined but never ran this — a NEW opt-in capability that "
            "must be measured, not restored v4 behaviour (Rule #36/#109)."
        ),
    )
    rate_filter: Optional["FrgRateFilterWire"] = Field(
        None,
        description=(
            "v4 body-rate EMA filter (Wx/Wy/Wz_filter): a CONTROL-level low-pass "
            "on the measured body rates before the three-loop rate feedback. "
            "None or alpha = 1 ⇒ passthrough (raw feedback, bit-identical). "
            "NOTE: v4 phase-schedules these coefficients + adds a 2nd-order "
            "terminal lead; this single per-axis EMA is a declared "
            "simplification that must be measured (Rule #34/#36)."
        ),
    )
    roll_loop: Optional["FrgRollLoopWire"] = Field(
        None,
        description=(
            "v4 roll-ANGLE PI loop (PILOT.CPP:898-906): a CONTROL-level PI on "
            "the bank angle φ, ADDED to the rate-only roll channel so a banked "
            "airframe is driven back to wings-level (φ→0). None or both PI gains "
            "= 0 ⇒ INACTIVE (rate-only roll, bit-identical off, Rule #20). "
            "SEMANTIC CORRECTION: angle_sat_* clamps the ANGLE error (v4 "
            "Roll_sat), not the fin (Rule #15). NOTE: v4 q-schedules K_p/K_i by "
            "phase; this single q-normalised pair is a declared simplification "
            "that must be measured (Rule #34/#36)."
        ),
    )
    accel_feedback: Optional["FrgAccelFeedbackWire"] = Field(
        None,
        description=(
            "v4 accelerometer feedback (Azb/Ayb_filter): the acceleration "
            "(outer) loop of the three-loop autopilot, closed on terminal "
            "pitch/yaw and boost yaw by subtracting the measured filtered load "
            "factor from the acceleration command (CONTROL). None or gain = 0 "
            "⇒ OPEN loop (bit-identical off). The causal phase profile owns "
            "bank rotation and explicit pitch/yaw command signs; rotation is "
            "applied to modern semantic load channels (Rule #119)."
        ),
    )
    glide_cruise: Optional["FrgGlideCruiseWire"] = Field(
        None,
        description=(
            "v4 terminal glide-cruise (control_altitude + homing_phase): makes "
            "the Terminal phase GLIDING — hold a cruise altitude until the slant "
            "range to the target < homing_range_m, then blend to biased-PN. "
            "None or cruise_altitude_m = 0 or homing_range_m = 0 ⇒ INACTIVE "
            "(Terminal is biased-PN immediately, bit-identical off). NOTE: v4 "
            "glides HGV/glide vehicles (currently unactivated); range-only gate "
            "+ cos(gamma) feed-forward are declared simplifications that must be "
            "measured (Rule #34/#36)."
        ),
    )
    saturation: Optional["FrgSaturationWire"] = Field(
        None,
        description=(
            "v4 PILOT PER-PHASE saturation schedule + integrator anti-windup + "
            "per-transition reset (six SixPhase pages: independent Teta_sat/"
            "Roll_sat clamps, low-qbar departure guard, out_integ limits, "
            "free/hold_zero resets + |omega|>departure safety reset): CONTROL-"
            "loop hygiene. None or all pages inactive (and no reset) ⇒ INACTIVE "
            "(un-clamped loop, bit-identical off, Rule #20). NOTE: the qbar slope "
            "is authored in Pa against the plant's REAL ISA q̄ (Rule #108 — v4's "
            "non-ISA q is NOT re-implemented); the v4↔ISA density divergence is "
            "declared + MEASURED as APPROXIMATION_REGISTRY::"
            "frg-saturation-qbar-v4-vs-isa (Rule #109), not a hidden stub."
        ),
    )

    @model_validator(mode="after")
    def _reference_tables_are_complete_and_aligned(self) -> "FrgParams":
        if self.control_profile is not None and self.control_profile.enabled:
            inactive_legacy_fields = [
                name
                for name, value in (
                    ("phases", self.phases),
                    ("rate_filter", self.rate_filter),
                    ("roll_loop", self.roll_loop),
                    ("accel_feedback", self.accel_feedback),
                )
                if value is not None
            ]
            if inactive_legacy_fields:
                fields = ", ".join(inactive_legacy_fields)
                raise ValueError(
                    f"FRG legacy fields are inactive while "
                    f"control_profile.enabled is true: {fields}; edit "
                    "control_profile.regime_gains/control_profile.phases or "
                    "disable the causal profile"
                )
        pitch_values = (
            self.boost_pitch_schedule_s,
            self.boost_pitch_schedule_deg,
            self.boost_bearing_schedule_deg,
        )
        if any(value is not None for value in pitch_values):
            if not all(value is not None for value in pitch_values):
                raise ValueError(
                    "FRG mission boost reference requires time, pitch, and "
                    "bearing arrays together"
                )
            pitch_lengths = {len(value or []) for value in pitch_values}
            if (
                len(pitch_lengths) != 1
                or not 2 <= next(iter(pitch_lengths)) <= 256
            ):
                raise ValueError(
                    "FRG mission boost reference arrays must have one equal "
                    "length in [2, 256]"
                )
            pitch_times = self.boost_pitch_schedule_s or []
            if any(
                not math.isfinite(float(value))
                for values in pitch_values
                for value in (values or [])
            ) or any(
                right <= left
                for left, right in zip(pitch_times, pitch_times[1:])
            ):
                raise ValueError(
                    "FRG mission boost reference must be finite with strictly "
                    "increasing time"
                )
        pre_table_hold = (
            self.boost_pre_table_pitch_hold_deg,
            self.boost_pre_table_bearing_hold_deg,
        )
        if any(value is not None for value in pre_table_hold):
            if not all(value is not None for value in pre_table_hold):
                raise ValueError(
                    "FRG boost pre-table hold requires pitch and bearing "
                    "datums together"
                )
            if not all(value is not None for value in pitch_values):
                raise ValueError(
                    "FRG boost pre-table hold requires a complete boost "
                    "reference table"
                )
            if any(
                not math.isfinite(float(value))
                for value in pre_table_hold
                if value is not None
            ):
                raise ValueError(
                    "FRG boost pre-table hold datums must be finite"
                )

        lateral_arrays = (
            self.boost_lateral_schedule_s,
            self.boost_lateral_position_m,
            self.boost_lateral_velocity_m_s,
        )
        lateral_metadata = (
            self.boost_lateral_k_vz,
            self.boost_lateral_firing_azimuth_deg,
            self.boost_lateral_cross_track_sign,
        )
        if any(value is not None for value in (*lateral_arrays, *lateral_metadata)):
            if not all(
                value is not None for value in (*lateral_arrays, *lateral_metadata)
            ):
                raise ValueError(
                    "FRG mission zm reference requires time, position, velocity, "
                    "k_vz, firing azimuth, and cross-track sign together"
                )
            lateral_lengths = {len(value or []) for value in lateral_arrays}
            if (
                len(lateral_lengths) != 1
                or not 2 <= next(iter(lateral_lengths)) <= 256
            ):
                raise ValueError(
                    "FRG mission zm reference arrays must have one equal length "
                    "in [2, 256]"
                )
            lateral_times = self.boost_lateral_schedule_s or []
            if any(
                not math.isfinite(float(value))
                for values in lateral_arrays
                for value in (values or [])
            ) or any(
                right <= left
                for left, right in zip(lateral_times, lateral_times[1:])
            ):
                raise ValueError(
                    "FRG mission zm reference must be finite with strictly "
                    "increasing time"
                )
        return self


# ---------------------------------------------------------------------------
# J-R7.7.5.23 — Wizard-authored canard geometry (per-stage).
#
# Closes the canard half of Rule #16 / F12: the wizard's Page 1.3 canard
# panel writes 6 numeric fields to `vehicle.draft.stages[i].canardGeom`,
# and J-R7.7.5.22 wired everything else on the stage envelope (mass,
# thrust, separation) but left canard geometry off the wire. Without
# this, the C++ simulator's `AerodynamicsConfig.fin_location` enum was
# the only canard signal that survived the trip, while the 6
# operator-authored dimensions were dropped. Control force/moment signs are
# supplied by the signed Cnd/Cmd tables, not inferred from this geometry enum.
#
# Field naming mirrors `web/src/types/vehicle.ts::CanardGeomSpec` with
# one normalisation: TS's lone camelCase outlier `sweepDeg` becomes
# pure snake (`sweep_deg`) at the wire boundary; the alias generator
# handles both inbound names via `populate_by_name=True`. This matches
# the catalog YAML format (`web/public/data/rocket_models/<id>/
# rocket_properties.yaml` under `canard:`).
#
# Full C++ aero coefficient computation from these dimensions is
# tracked as MOCK_DEBT entry `canard-aero-cpp-coefficient-grid`
# (J-R7.7.5.25); 8-DOF dual-bank allocator is tracked as
# `canard-allocator-8dof` (J-R7.7.5.26). Until those land, the
# downstream consumers are: WASM Barrowman (design-time, ✅ wired),
# signed YAML (J-R7.7.5.23, ✅ wired), `StagePreset.canard_geom`
# (Python preset, ✅ wired below, ready for C++ consumption).
#
# @req SR-DSN-CANARD-WIRE-002 Rule #16 canard wire-up
# ---------------------------------------------------------------------------
class _VehicleMassAnchor(BaseModel):
    """One mass timeline anchor (wet OR dry) — used by VehicleMassPropertiesSpec.

    Local mirror of `vehicles.py::_MassAnchor` so the run-path schema
    can validate without cross-import. Pydantic-validated tuple keeps
    the inertia ordering [Ixx, Iyy, Izz] explicit on the wire.

    @req SR-DSN-MULTISTAGE-MASS-001
    """

    mass_kg: float = Field(
        ..., gt=0.0, le=100_000.0,
        description="Stage mass at this timeline anchor (kg).",
        **audience("operator"),
    )
    cg_x_m: float = Field(
        ..., ge=0.0, le=20.0,
        description="Centre of gravity along the body axis from the stage tail (m).",
        **audience("operator"),
    )
    # J-R7.34.MASS-FOLLOWUP (2026-06-03): per-component Annotated upper
    # bound to match PHYSICAL_ENVELOPE::vehicle-inertia-{roll,pitch,yaw}-kgm2
    # mirror `_MassAnchorOverride.inertia_kgm2` (rocket-level wire)
    # pattern. Pre-fix only `_positive_inertia` model_validator enforced
    # the lower bound, leaving operators free to author Iyy = 1e15 kg·m²
    # that the C++ SPD recovery path would silently coerce. Now rejected
    # at the Pydantic boundary (HTTP 422 + structured detail per Rule #13).
    # Bound uniformly `le=1_000_000.0` (matches pitch/yaw envelope; roll
    # canonical envelope is `le=100_000.0` but adopting the asymmetric
    # bound on the per-stage schema is a separate fleet-data audit
    # session — using the pitch/yaw bound here is honest "no tighter
    # than rocket-level + no looser than canonical pitch/yaw envelope").
    inertia_kgm2: Tuple[
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
    ] = Field(
        ...,
        description=(
            "Moments of inertia [Ixx, Iyy, Izz] in kg·m². Each component "
            "must satisfy 1e-6 < val <= 1e6 (PHYSICAL_ENVELOPE bounds — "
            "lower rejects singular tensors that break the SPD recovery "
            "path, upper rejects super-heavy-lift class)."
        ),
        **audience("operator"),
    )


class VehicleMassPropertiesSpec(BaseModel):
    """Per-stage mass authoring blob on the run wire.

    Mirror of `vehicles.py::MassPropertiesSpec` (the /api/vehicles
    persistence schema) so the run path uses the same shape. Authored
    on Page 1.6 per-stage tabs (J-R7.11.4 Phase E); written to the
    wire via `useSimStore.buildStagesOverride`; consumed by
    `_apply_stage_overrides` to replace the slender-cylinder heuristic
    with the operator's actual numbers.

    @req SR-DSN-MULTISTAGE-MASS-001
    """

    wet: _VehicleMassAnchor = Field(
        ..., description="Wet (fully fueled) anchor at t=0.",
        **audience("operator"),
    )
    dry: _VehicleMassAnchor = Field(
        ..., description="Dry (post-burnout) anchor.",
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _dry_lighter_than_wet(self) -> "VehicleMassPropertiesSpec":
        if self.dry.mass_kg > self.wet.mass_kg:
            raise ValueError(
                "VehicleMassPropertiesSpec: dry.mass_kg must be <= wet.mass_kg"
            )
        return self


# J-R7.11.13c — Per-stage TPS blob on the run wire.
#
# Mirror of `vehicles.py::ThermalSpec` (the /api/vehicles persistence
# schema) so the run path uses the same shape, defined locally to
# avoid cross-imports. Authored on Page 1.8 per-stage tabs (J-R7.11.4
# Phase E, captured in draft only pre-J-R7.11.13c); written to the
# wire via `useSimStore.buildStagesOverride`; consumed by
# `_apply_stage_overrides` -> `StagePreset.thermal` ->
# `build_simulator_with_aero_report` per-stage ablation swap block
# (~lines 3360-3374) which now builds a distinct AblationModel per
# stage when the per-stage blob is present.
#
# Closes `MOCK_DEBT::wire-per-stage-tps-ui-followup` (was open since
# J-R7.11.13b shipped the C++ swap infrastructure without the Python
# wire). The C++ runtime swap (`Simulator::set_per_stage_ablation_models`)
# has been ready since J-R7.11.13b.
#
# Bounds mirror the rocket-level `RunRequest.{enable_ablation,
# ablation_material, tps_thickness_mm, nose_radius_m}` fields so any
# divergence is caught at the API boundary with a 422 (Rule #13 fail-
# loud) instead of silently clamped or ignored deeper in the pipeline.
#
# @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16 + Rule #14
class VehicleThermalSpec(BaseModel):
    """Per-stage TPS authoring blob on the run wire.

    Mirror of `vehicles.py::ThermalSpec` so the run path uses the same
    shape as the /api/vehicles persistence layer. When present on
    `StageOverrideSpec.thermal`, the server builds a distinct
    `AblationModel` for THIS stage with the authored (material,
    thickness, nose-radius) tuple instead of the rocket-level scalars.
    None ⇒ the rocket-level `RunRequest` ablation fields apply to this
    stage (bit-exact pre-J-R7.11.13c behaviour).

    @req SR-DSN-MULTISTAGE-THERMAL-001
    """

    enable_ablation: bool = Field(
        False,
        description=(
            "Per-stage ablation toggle. When True, the simulator "
            "attaches an AblationModel for THIS stage. When False, the "
            "stage is skipped on the per-stage swap (rocket-level "
            "ablation still applies if RunRequest.enable_ablation=True)."
        ),
        **audience("operator"),
    )
    ablation_material: Literal[
        "carbon-carbon", "pica", "silica-phenolic", "cork"
    ] = Field(
        "carbon-carbon",
        description=(
            "TPS material preset for THIS stage. Mirror of the rocket-"
            "level Literal in RunRequest.ablation_material so a wizard "
            "or curl caller authoring a per-stage value gets the same "
            "validation. Booster vs sustainer can carry distinct "
            "materials (e.g. cork booster, carbon-carbon warhead)."
        ),
        **audience("operator"),
    )
    tps_thickness_mm: float = Field(
        5.0,
        ge=1.0,
        le=50.0,
        description=(
            "Initial TPS thickness for THIS stage (mm). Bounds mirror "
            "the rocket-level field. Used by the AblationReport's "
            "fraction-remaining readout — recession beyond this "
            "surfaces a burn-through warning."
        ),
        **audience("operator"),
    )
    nose_radius_m: float = Field(
        0.05,
        # J-R7.11.14 — Rule #14 + Rule #32 bound-parity closure (mirrors
        # the rocket-level RunRequest.nose_radius_m tightening so the
        # per-stage wire cannot be a back-door for the 1 mm hole).
        ge=0.001,
        le=1.0,
        description=(
            "Per-stage nose-tip radius for Sutton-Graves heat flux (m). "
            "Bounds mirror the rocket-level field (0.001 m sharp HGV "
            "tip through 1 m blunt re-entry shell). The simulator swaps "
            "this value atomically with the stage's AblationModel and uses "
            "it directly in Sutton-Graves heat-flux evaluation. Bounds "
            "mirror PHYSICAL_ENVELOPE::vehicle-thermal-nose-radius."
        ),
        **audience("operator"),
    )


class CanardGeomSpec(StrictModel):
    """Per-stage canard panel dimensions authored by Page 1.3."""

    root_chord_m: float = Field(
        ...,
        gt=0.0,
        le=5.0,
        description="Canard panel root chord (m, along body axis).",
        **audience("operator"),
    )
    tip_chord_m: float = Field(
        ...,
        ge=0.0,
        le=5.0,
        description="Canard panel tip chord (m). Zero ⇒ pure delta.",
        **audience("operator"),
    )
    span_m: float = Field(
        ...,
        gt=0.0,
        le=5.0,
        description="Span of one canard panel (m, root → tip).",
        **audience("operator"),
    )
    sweep_deg: float = Field(
        ...,
        ge=0.0,
        le=80.0,
        description=(
            "Leading-edge sweep angle (deg). 0 = straight LE, 25 typical "
            "for tactical canard."
        ),
        **audience("operator"),
    )
    thickness_m: float = Field(
        ...,
        gt=0.0,
        le=0.5,
        description="Canard panel thickness (m, normal to chord plane).",
        **audience("operator"),
    )
    position_from_tail_m: float = Field(
        ...,
        ge=0.0,
        le=20.0,
        description=(
            "Axial position of the canard set, measured from the body "
            "aft endpoint (m). Page 1.9 control-authority math converts "
            "to position-from-nose via `total_length - this`."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# J-R7.7.5.22 — Wizard-authored per-stage override for multi-stage runs.
#
# Closes Rule #16 / F12 gap on the wizard side: Page 1.3 "Add stage"
# wrote `vehicle.draft.stages[]` into the store and POST'd them as part
# of `/api/vehicles`, but the run pipeline (`/api/runs`) only ever
# received `RunRequest.preset` (a catalog id) — so wizard-authored
# stages on blank / custom rockets were silently discarded and the
# simulator fell back to the single-stage catalog default.
#
# `StageOverrideSpec` is the minimum surface the wizard *actually*
# authors today (Page 1.3 composer): name, masses, burn time, optional
# nominal thrust + Isp, and a separation trigger. Per-stage inertia +
# CG are NOT in the wizard yet (they live at the rocket level on
# Page 1.6), so the server fills them with slender-cylinder heuristics
# in `presets._apply_stage_overrides`. As Page 1.3 grows per-stage
# mass authoring, this struct gains the corresponding fields without
# breaking the wire (every new field stays Optional).
#
# J-R7.7.5.23 extension: `fin_location` + `fin_count` + `fin_config` +
# `canard_geom` now travel on the same envelope so the operator's Page
# 1.3 canard authoring reaches the run pipeline end-to-end.
#
# When `RunRequest.stages_override` is None (the common path —
# catalog clones, single-stage rockets, unaware test fixtures), the
# server uses `preset.stages` from disk verbatim and the run stays
# bit-exact with every pre-J-R7.7.5.22 caller.
#
# @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
# @req SR-DSN-CANARD-WIRE-002 Rule #16 canard wire-up
# ---------------------------------------------------------------------------
class SeparationDeviceSpec(BaseModel):
    """Uniform ring of stage-separation thrusters on one stage boundary."""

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


class GncSeparationLogicSpec(BaseModel):
    """Compiled logical separation policy from the signed GNC design."""

    model_config = ConfigDict(extra="forbid")

    minimum_stage_elapsed_s: float = Field(ge=0.0, le=600.0)
    dynamic_pressure_below_pa: Optional[float] = Field(
        None, ge=0.0, le=10_000_000.0
    )
    elapsed_time_at_least_s: Optional[float] = Field(
        None, gt=0.0, le=86_400.0
    )
    vertical_velocity_below_m_s: Optional[float] = Field(
        None, ge=-20_000.0, le=20_000.0
    )
    burnout_enabled: bool = False
    stop_control_to_belt_s: float = Field(ge=0.0, le=60.0)
    belt_to_push_s: float = Field(ge=0.0, le=60.0)
    push_to_separation_s: float = Field(ge=0.0, le=60.0)

    @model_validator(mode="after")
    def _policy_is_complete(self) -> "GncSeparationLogicSpec":
        if not (
            self.dynamic_pressure_below_pa is not None
            or self.elapsed_time_at_least_s is not None
            or self.vertical_velocity_below_m_s is not None
            or self.burnout_enabled
        ):
            raise ValueError("GNC separation logic requires at least one condition")
        total = (
            self.stop_control_to_belt_s
            + self.belt_to_push_s
            + self.push_to_separation_s
        )
        if total > 60.0:
            raise ValueError("GNC separation command sequence exceeds 60 seconds")
        return self


class StageOverrideSpec(BaseModel):
    """One wizard-authored stage on `RunRequest.stages_override`."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Operator label (Booster / Sustainer / Stage 3).",
        **audience("operator"),
    )
    mass_dry_kg: float = Field(
        ...,
        gt=0.0,
        le=100_000.0,
        description="Stage structural / inert mass at burnout (kg).",
        **audience("operator"),
    )
    mass_propellant_kg: float = Field(
        ...,
        ge=0.0,
        le=100_000.0,
        description="Stage propellant load at ignition (kg). 0 ⇒ unpowered stage.",
        **audience("operator"),
    )
    burn_time_s: float = Field(
        ...,
        ge=0.0,
        le=1800.0,
        description="Stage motor burn duration (s). 0 for unpowered upper stages.",
        **audience("operator"),
    )
    nominal_thrust_n: Optional[float] = Field(
        None,
        ge=0.0,
        le=10_000_000.0,
        description=(
            "Steady thrust during the flat region of the trapezoidal "
            "thrust curve (N). None ⇒ derive from m_dot * g0 * Isp if "
            "Isp is given; else fall back to the preset stage's "
            "catalog thrust curve."
        ),
        **audience("operator"),
    )
    isp_s: Optional[float] = Field(
        None,
        ge=0.0,
        # J-R7.11.2 — Air-breathing engines (ramjet, scramjet) have
        # effective Isp in the thousands of seconds because their
        # propellant mass excludes oxidizer (Mattingly Ch. 6). Cap
        # raised from 600 (chemical-rocket ceiling) to 5000 (covers
        # X-43 scramjet's theoretical ceiling and any future J/kg
        # fuel breakthroughs).
        le=5000.0,
        description=(
            "Specific impulse (s). Used together with mass_propellant_kg "
            "and burn_time_s to derive nominal_thrust_n when the latter "
            "is None. Range [0, 5000] covers chemical rockets (Isp <= 500)"
            " AND air-breathing ramjet/scramjet (Isp 1000-5000)."
        ),
        **audience("operator"),
    )
    nozzle_exit_area_m2: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description=(
            "Explicit nozzle exit area (m²) for thrust altitude "
            "correction (F_alt = F_SL + (P_SL - P_amb)·A_exit). Authored "
            "directly in the Propulsion composer rather than back-derived "
            "from an SL/vac thrust split. None ⇒ inherit the preset "
            "stage's catalog value; 0.0 ⇒ altitude correction disabled "
            "(constant thrust). Typical tactical-SRM values 0.001–0.05 m²."
        ),
        **audience("operator"),
    )
    nozzle_exit_pressure_pa: Optional[float] = Field(
        None,
        gt=0.0,
        le=20_000_000.0,
        description=(
            "Static nozzle exit pressure Pe (Pa) used in the pressure-thrust "
            "term (Pe - P_ambient)·A_exit. None inherits the catalog value, "
            "then falls back to the historical 101325 Pa reference."
        ),
        **audience("operator"),
    )
    nozzle_exit_station_from_nose_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "Axial station of the nozzle exit plane from the nose (m). "
            "None inherits the catalog value, then the runtime geometry-length "
            "fallback."
        ),
        **audience("operator"),
    )
    separation_trigger: Literal["Burnout", "Manual"] = Field(
        "Burnout",
        description=(
            "Fallback when no composite GNC condition set exists: motor "
            "burnout or no automatic request."
        ),
        **audience("operator"),
    )
    gnc_separation_logic: Optional[GncSeparationLogicSpec] = Field(
        None,
        description=(
            "Signed GNC condition set and command sequence for this physical "
            "stage boundary. Never sourced from Vehicle Design or catalog data."
        ),
        **audience("operator"),
    )

    # ---- Per-stage axial length (Rule #16 — Page 1.2 multi-stage) ---------
    # Closes the F12 wire-up gap discovered 2026-05-24:
    #
    #   Pre-fix: Page 1.2 multi-stage mode let the operator type per-stage
    #   lengths (`web/src/views/stage1/Page12Frame.vue::setStageLength`).
    #   The values were written into `vehicle.draft.stages[i].length_m`,
    #   consumed by `buildRocket.ts` for the 3D viewer, AND used to
    #   recompute the top-level `frame.length_m`. They did NOT reach the
    #   simulator because `StageOverrideSpec` carried no `length_m` field —
    #   the run pipeline only saw the catalog stage layout.
    #
    #   Post-fix (this session): the wire carries per-stage length; the
    #   immediate server-side consumer is the length-sum consistency check
    #   in `_apply_stage_overrides` (logged warning when sum drifts from
    #   `preset.L_ref`). The full physics consumer — recomputing the
    #   simulator's `L_ref` on each separation event so post-separation
    #   aero uses the surviving stack length — wired in J-R7.31.8
    #   (`Simulator::step` → `set_reference_length`). When any remaining
    #   stage omits `length_m`, the simulator keeps the pre-separation
    #   `L_ref` (bit-exact fallback).
    #
    # Bounds match Page 1.2 `setStageLength` clamp + the registry entry
    # `docs/system/PHYSICAL_ENVELOPE.yaml::vehicle-stage-axial-length`
    # ([0.05, 30] m). J-R7.31.11 (Page 1.2 Gap C closure, 2026-05-24)
    # tightened the lower bound from ``gt=0.0`` to ``ge=0.05`` so direct
    # callers (curl, scripts, pybind) cannot pass a 1 mm stage length the
    # Vue clamp would have rejected.
    #
    # @req SR-DSN-MULTISTAGE-LENGTH-001 Rule #16 Page 1.2 per-stage closure
    # @req Rule #32 + Rule #14 bound-parity
    length_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=30.0,
        description=(
            "Per-stage axial length (m). None ⇒ inherit from the catalog "
            "stage layout (legacy bit-exact). When every stage in the "
            "override carries `length_m`, the server validates that "
            "sum(length_m) matches `preset.L_ref` within 10 mm and logs "
            "a warning otherwise (sync drift detector)."
        ),
        **audience("operator"),
    )

    # ---- J-R7.7.5.23 — Per-stage fin authoring ----------------------------
    # Closes the canard wire half of Rule #16: Page 1.3 authors per-stage
    # fin_location + finCount + finConfig + (optionally) canardGeom. Pre-
    # J-R7.7.5.23 only the rocket-level scalar reached the simulator via
    # the catalog YAML's top-level `fin_location` field. Now per-stage
    # authoring survives the wire.
    #
    # All four fields are Optional: when None, the server uses the
    # preset stage's catalog value (bit-exact backward compat). When
    # set, the override takes precedence.
    fin_location: Optional[Literal["tail", "canard", "both"]] = Field(
        None,
        description=(
            "Per-stage fin location. None ⇒ inherit from preset stage's "
            "catalog value (bit-exact). 'tail' = aft fins only, 'canard' "
            "= forward control surfaces, 'both' = both physical sets. Signed "
            "Cnd/Cmd tables define control force/moment direction."
        ),
        **audience("operator"),
    )
    fin_count: Optional[int] = Field(
        None,
        ge=2,
        le=8,
        description=(
            "Per-stage fin count (2..8). None ⇒ inherit. Drives the "
            "C++ `AerodynamicsConfig.num_fins` count for drag + control "
            "moment calculations."
        ),
        **audience("operator"),
    )
    fin_config: Optional[Literal["X", "+"]] = Field(
        None,
        description=(
            "Per-stage fin clocking. None ⇒ inherit. 'X' = diagonal 45°, "
            "'+' = cardinal 0/90°."
        ),
        **audience("operator"),
    )
    fin_set_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_-]*$",
        description=(
            "Stable identity of one physical fin set across sequential "
            "configuration snapshots. It preserves provenance; aerodynamic "
            "classification is still selected by fin_location."
        ),
        **audience("operator"),
    )
    canard_geom: Optional[CanardGeomSpec] = Field(
        None,
        description=(
            "Per-stage canard panel dimensions. Honored only when "
            "`fin_location in ('canard', 'both')`. None ⇒ either the "
            "stage has tail-only fins, or the operator has not authored "
            "geometry yet (slender-cylinder heuristic applies)."
        ),
        **audience("operator"),
    )

    # ---- J-R7.11.2 Phase C — v3 schema fields on the run wire --------
    # Mirror of the v3 additions in `vehicles.py::StageSpec` and
    # `universal_spec_v2.json` (minor=3). All optional; legacy callers
    # that omit these fields keep bit-exact behaviour. The wizard
    # writes them via `useSimStore.buildStagesOverride()` so any v3-
    # authored Page 1.3 draft round-trips to the C++ runtime.
    role: Optional[
        Literal[
            "boost", "sustain", "cruise", "terminal",
            "coast", "payload_bus", "spacer", "kick_motor",
        ]
    ] = Field(
        None,
        description=(
            "Functional role of this stage in the flight profile. None ⇒ "
            "implicit per-position inference at runtime. @req SR-DSN-"
            "MULTISTAGE-ROLE-001"
        ),
        **audience("operator"),
    )
    separation_mode: Optional[
        Literal["hot", "cold", "fairing", "mirv", "parallel"]
    ] = Field(
        None,
        description=(
            "Runtime separation pattern. None ⇒ cold (sequential). "
            "@req SR-DSN-MULTISTAGE-SEPARATION-001"
        ),
        **audience("operator"),
    )
    ignition_delay_s: Optional[float] = Field(
        None,
        ge=-30.0,
        le=600.0,
        description=(
            "Ignition delay after previous stage's separation. Negative "
            "= hot staging (overlap). Authored only by signed GNC projection. "
            "@req SR-GNC-DISCRETE-001"
        ),
        **audience("operator"),
    )
    separation_device: Optional[SeparationDeviceSpec] = Field(
        None,
        description=(
            "Physical separation-thruster ring for this stage boundary. "
            "Valid only when a following stage exists."
        ),
        **audience("operator"),
    )

    # ---- J-R7.11.4 Phase E — Per-stage mass authoring on the run wire ----
    #
    # Mirrors `StageSpec.mass_properties` (Pydantic side in vehicles.py).
    # When non-null, `_apply_stage_overrides` uses the authored wet/dry
    # anchors VERBATIM instead of falling back to the slender-cylinder
    # heuristic for inertia + CG. This closes Rule #16 for Page 1.6 +
    # multi-stage wizard drafts (the symptom: pre-Phase-E Page 1.6 only
    # authored one rocket-level blob; multi-stage drafts ran with
    # heuristic Iyy/Izz for upper stages even after the operator typed
    # different numbers).
    #
    # Same wire shape as the `/api/vehicles` `MassPropertiesSpec`
    # (wet + dry anchors with cg_x_m + inertia_kgm2 tuples). Single
    # source of truth referenced from both endpoints.
    #
    # @req SR-DSN-MULTISTAGE-MASS-001
    mass_properties: Optional[VehicleMassPropertiesSpec] = Field(
        None,
        description=(
            "Per-stage mass authoring blob (wet + dry anchors with CG + "
            "inertia). None ⇒ inherit from the catalog stage / heuristic. "
            "When set, _apply_stage_overrides uses it verbatim instead "
            "of the slender-cylinder fallback."
        ),
        **audience("operator"),
    )
    # Rule #31 — Full propulsion spec for non-solid upper stages.
    # When present + kind != 'solid', the server pre-bakes a real
    # LiquidEngine / HybridEngine for this stage instead of the
    # scalar trapezoid. Stage 0 uses `RunRequest.propulsion_override`;
    # upper stages carry their spec here. @req SR-DSN-UPPER-ENGINE-WIRE-001
    propulsion_spec: Optional[StagePreviewInput] = Field(
        None,
        description=(
            "Full propulsion spec for non-solid upper stages. When present, "
            "the server pre-bakes a real engine for this stage."
        ),
        **audience("operator"),
    )
    # Rule #31 — Explicit thrust profile for dual-thrust SRMs.
    # Array of {t_s, thrust_n} pairs. When present, the server uses
    # this curve directly instead of the scalar trapezoidal approximation.
    # @req SR-DSN-DUAL-THRUST-WIRE-001
    thrust_profile: Optional[List[Dict[str, float]]] = Field(
        None,
        description=(
            "Explicit time-thrust curve for dual-thrust SRMs. Each entry: "
            "{t_s: float, thrust_n: float}. Overrides the trapezoidal "
            "approximation when present."
        ),
        **audience("operator"),
    )

    @field_validator("thrust_profile", mode="after")
    @classmethod
    def _thrust_profile_is_physical(
        cls, v: Optional[List[Dict[str, float]]]
    ) -> Optional[List[Dict[str, float]]]:
        if v is None:
            return v
        if len(v) < 2:
            raise ValueError("StageOverrideSpec.thrust_profile requires at least 2 samples")
        if len(v) > 256:
            raise ValueError("StageOverrideSpec.thrust_profile accepts at most 256 samples")
        prev_t: Optional[float] = None
        has_positive = False
        has_any_mdot = any("mdot_kg_s" in point for point in v)
        for point in v:
            if "t_s" not in point or "thrust_n" not in point:
                raise ValueError(
                    "StageOverrideSpec.thrust_profile entries require t_s and thrust_n"
                )
            if has_any_mdot and "mdot_kg_s" not in point:
                raise ValueError(
                    "StageOverrideSpec.thrust_profile mdot_kg_s must be present on every row or omitted entirely"
                )
            t_s = point["t_s"]
            thrust_n = point["thrust_n"]
            if not math.isfinite(t_s) or not math.isfinite(thrust_n):
                raise ValueError("StageOverrideSpec.thrust_profile contains non-finite values")
            if t_s < 0.0:
                raise ValueError("StageOverrideSpec.thrust_profile t_s must be >= 0")
            if thrust_n < 0.0:
                raise ValueError("StageOverrideSpec.thrust_profile thrust_n must be >= 0")
            if prev_t is None:
                if abs(t_s) > 1e-9:
                    raise ValueError("StageOverrideSpec.thrust_profile must start at t_s=0")
            elif t_s <= prev_t:
                raise ValueError(
                    "StageOverrideSpec.thrust_profile times must be strictly increasing"
                )
            prev_t = t_s
            if thrust_n > 0.0:
                has_positive = True
            if has_any_mdot:
                mdot_kg_s = point["mdot_kg_s"]
                if not math.isfinite(mdot_kg_s) or mdot_kg_s < 0.0:
                    raise ValueError(
                        "StageOverrideSpec.thrust_profile mdot_kg_s must be finite and >= 0"
                    )
        if not has_positive:
            raise ValueError("StageOverrideSpec.thrust_profile must contain positive thrust")
        return v

    # Rule #14 closure — Pydantic Literal mirrors the TS `AERO_PRESETS`
    # enum (web/src/types/enums/vehicle.generated.ts:52-58). Pre-fix
    # the field accepted any string ≤ 64 chars, so a wizard literal
    # like `'tactical-tail'` reached `get_preset()` which only knows
    # fleet rocket ids — the resulting KeyError was swallowed and the
    # stage silently fell back to the rocket-level aero. The Literal
    # now rejects unknown values at the API boundary with a 422
    # (matches Rule #13 fail-loud) and `_resolve_wizard_aero_preset`
    # in presets.py translates the validated literal to a catalog id.
    aero_preset: Optional[
        Literal["tactical-tail", "tactical-canard", "glide", "custom-csv", "empty"]
    ] = Field(
        None,
        description=(
            "Per-stage aero preset from the Page 1.7 per-stage tab. "
            "Values mirror the wizard's `AERO_PRESETS` enum. "
            "None => use the rocket-level preset for this stage. "
            "'custom-csv' requires this stage's `aero_override`; 'empty' "
            "uses the inherited coefficient source with this stage's "
            "physical reference contract. "
            "Other values are translated to a catalog rocket id by "
            "`_resolve_wizard_aero_preset` so `build_simulator_with_aero_report` "
            "builds a distinct C++ AerodynamicsModel per stage. "
            "@req SR-DSN-MULTISTAGE-AERO-001 Rule #14"
        ),
        **audience("operator"),
    )
    reference_diameter_m: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "Per-stage aerodynamic coefficient reference diameter D_body (m). "
            "This is independent from physical geometry.diameter_m. None "
            "inherits the catalog/default stage value."
        ),
        **audience("operator"),
    )
    reference_area_m2: Optional[float] = Field(
        None,
        gt=0.0,
        le=100.0,
        description=(
            "Per-stage aerodynamic coefficient reference area S_ref (m^2). "
            "None inherits the catalog/default stage value."
        ),
        **audience("operator"),
    )
    sideslip_angle_policy: Optional[
        Literal["three_dimensional_velocity", "axial_yaw_plane"]
    ] = Field(
        None,
        description=(
            "Per-stage aerodynamic sideslip beta model. None inherits the "
            "rocket-level operator value, which itself defaults to the "
            "catalog stage contract."
        ),
        **audience("operator"),
    )
    ca_angle_policy: Optional[
        Literal["total_angle", "pitch_plane_alpha"]
    ] = Field(
        None,
        description=(
            "Per-stage angle used to query CA tables. None inherits the "
            "rocket-level/catalog policy; an authored value is part of the "
            "signed vehicle physics and must reach the runtime."
        ),
        **audience("operator"),
    )
    # J-VEHICLE-PER-STAGE-AERO-GRID — the primary coefficient deck belongs
    # to the same stage that the operator selected in Page 1.7. Keeping it
    # inside StageOverrideSpec prevents an upper-stage upload from collapsing
    # into the rocket-level (stage-0-only) aero_override channel.
    aero_override: Optional[AeroOverrideSpec] = Field(
        None,
        description=(
            "Per-stage primary CA/CN/CM coefficient grid. When present it "
            "replaces the catalog body-aero grid for this stage only. None "
            "inherits this stage's catalog/selected-preset grid."
        ),
        **audience("operator"),
    )
    aero_table_overrides: Optional[List[AeroTableOverrideSpec]] = Field(
        None,
        description=(
            "Per-stage secondary aerodynamic tables. Each table replaces "
            "the matching catalog table for this stage only."
        ),
        **audience("operator"),
    )
    aero_damping_units: Optional[
        Literal["per_radian", "per_degree"]
    ] = Field(
        None,
        description=(
            "Rate basis for this stage's authored damping_coeffs table; it "
            "must be supplied together with that table."
        ),
        **audience("operator"),
    )
    # J-R7.AERO-CA-PERSTAGE (2026-05-23) — Per-stage CA multiplier closure.
    #
    # Pre-fix the wizard's per-stage CA multiplier was rocket-level only
    # (`MOCK_DEBT::wizard-per-stage-ca-multiplier`). The rocket-level
    # `RunRequest.ca_multiplier` applied uniformly to every stage even
    # when the operator opened the per-stage tab and typed distinct
    # values. Now: when set, this scalar overrides the rocket-level
    # value for THIS stage only — the swap branches in
    # `build_simulator_with_aero_report` pass it as
    # `_make_aero(..., user_ca_multiplier=sov.get("ca_multiplier"))`.
    #
    # Bounds mirror the rocket-level `RunRequest.ca_multiplier` field
    # so a wizard value that the operator typed by hand is rejected
    # with a 422 at the API boundary (Rule #13 fail-loud) rather than
    # silently clamped inside `_make_aero`.
    #
    # @req SR-DSN-MULTISTAGE-AERO-001 Rule #16
    ca_multiplier: Optional[float] = Field(
        None,
        ge=0.1,
        le=10.0,
        description=(
            "Per-stage CA multiplier from the Page 1.7 per-stage tab. "
            "None => the rocket-level `RunRequest.ca_multiplier` "
            "applies (bit-exact pre-J-R7.AERO-CA-PERSTAGE path). When "
            "set, overrides the rocket-level scalar for THIS stage "
            "only. Bounds mirror the rocket-level field."
        ),
        **audience("operator"),
    )

    # J-R7.11.13c — Per-stage TPS authoring on the run wire.
    #
    # Closes `MOCK_DEBT::wire-per-stage-tps-ui-followup`. Pre-fix the
    # Page 1.8 per-stage tabs authored distinct (material, thickness)
    # tuples that survived YAML round-trip via /api/vehicles but were
    # DROPPED at the wizard↔sim boundary because StageOverrideSpec had
    # no `thermal` field. The C++ runtime swap
    # (`Simulator::set_per_stage_ablation_models`) shipped in
    # J-R7.11.13b but had nothing to consume — every stage used the
    # rocket-level material even when the operator typed cork for the
    # booster and carbon-carbon for the warhead.
    #
    # Now: when set, the per-stage ablation block in
    # `build_simulator_with_aero_report` builds a distinct
    # `AblationModel` for THIS stage with the authored tuple. None ⇒
    # the rocket-level `RunRequest.enable_ablation` /
    # `ablation_material` / `tps_thickness_mm` scalars apply to this
    # stage (bit-exact pre-J-R7.11.13c behaviour).
    #
    # @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16 wire closure
    thermal: Optional[VehicleThermalSpec] = Field(
        None,
        description=(
            "Per-stage TPS authoring blob from the Page 1.8 per-stage "
            "tab. None ⇒ rocket-level RunRequest ablation fields apply "
            "to this stage (legacy bit-exact). When set, the server "
            "builds a distinct AblationModel for THIS stage with the "
            "authored (material, thickness, nose_radius) tuple. "
            "Mirror of vehicles.py::ThermalSpec."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _normalise_solid_nozzle_projection(self) -> "StageOverrideSpec":
        """Converge authoring and runtime nozzle representations.

        ``VehicleDraft`` authors solid-nozzle values under
        ``propulsion_spec.solid``.  The runtime stage builder consumes the
        flattened StageOverride fields above.  Both shapes are kept on the
        wire because the full propulsion spec also carries the catalog curve
        identity, but they represent one physical value:

        * inner-only legacy/direct payloads are promoted to the runtime field;
        * outer-only legacy payloads remain valid;
        * equal duplicates are accepted;
        * conflicting duplicates fail loud instead of silently choosing one.

        Normalisation happens at the shared schema boundary so REST, GNC,
        scenario replay, verification tools, and the signed-vehicle binder all
        receive the same canonical StageOverrideSpec.
        """
        propulsion = self.propulsion_spec
        if (
            propulsion is None
            or propulsion.kind != "solid"
            or propulsion.solid is None
        ):
            return self

        for field in (
            "nozzle_exit_area_m2",
            "nozzle_exit_pressure_pa",
            "nozzle_exit_station_from_nose_m",
        ):
            authored_value = getattr(propulsion.solid, field)
            if authored_value is None:
                continue
            runtime_value = getattr(self, field)
            if runtime_value is None:
                object.__setattr__(self, field, authored_value)
                continue
            if not math.isclose(
                runtime_value,
                authored_value,
                rel_tol=1.0e-12,
                abs_tol=1.0e-12,
            ):
                raise ValueError(
                    "StageOverrideSpec: conflicting solid-nozzle value for "
                    f"{field}: runtime field={runtime_value!r}, "
                    f"propulsion_spec.solid={authored_value!r}."
                )
        return self

    @model_validator(mode="after")
    def _per_stage_aero_override_contract(self) -> "StageOverrideSpec":
        seen: set[str] = set()
        for table in self.aero_table_overrides or []:
            if table.kind in seen:
                raise ValueError(
                    "StageOverrideSpec.aero_table_overrides contains "
                    f"duplicate kind {table.kind!r}"
                )
            seen.add(table.kind)
        has_damping = "damping_coeffs" in seen
        if has_damping != (self.aero_damping_units is not None):
            raise ValueError(
                "StageOverrideSpec.aero_damping_units and the per-stage "
                "damping_coeffs override must be supplied together"
            )
        if self.aero_preset == "custom-csv" and self.aero_override is None:
            raise ValueError(
                "StageOverrideSpec.aero_preset='custom-csv' requires the "
                "stage's aero_override grid; refusing catalog fallback"
            )
        return self

    @model_validator(mode="after")
    def _canard_geom_only_for_canard_layouts(self) -> "StageOverrideSpec":
        # When the operator authored canard geometry for a tail-only
        # stage, the geometry would never be consumed downstream — bail
        # fast with a 422 so the wizard surfaces a clear mismatch rather
        # than silently dropping the dimensions.
        if (
            self.canard_geom is not None
            and self.fin_location is not None
            and self.fin_location not in ("canard", "both")
        ):
            raise ValueError(
                "StageOverrideSpec: canard_geom may only be set when "
                "fin_location is 'canard' or 'both'."
            )
        return self


# ---------------------------------------------------------------------------
# Geometry override (Rule #16 — Page 1.2 Frame → sim)
# ---------------------------------------------------------------------------


class GeometryOverride(BaseModel):
    """Wizard-authored frame geometry from Page 1.2.

    When present on :class:`RunRequest`, the server replaces the catalog
    preset's ``L_ref``, ``D_body``, ``S_ref``, and ``wall_thickness_m``
    so the trajectory honours the operator's Page 1.2 edits instead of
    the on-disk ``rocket_properties.yaml``.

    @req SR-DSN-GEOMETRY-WIRE-001 Rule #16
    """

    # Bounds match docs/system/PHYSICAL_ENVELOPE.yaml::{vehicle-frame-length,
    # vehicle-frame-diameter, vehicle-frame-wall-thickness}. J-R7.31.11
    # (Page 1.2 Gap C closure, 2026-05-24) tightened the lower bound from
    # ``gt=0.0`` to ``ge=<registry-min>`` so direct callers (curl, scripts,
    # pybind tests bypassing the Vue clamp) get rejected at the same
    # numeric threshold the wizard UI enforces, instead of slipping a 1 mm
    # body length past the wire and surfacing as a downstream NaN
    # propagation later. Upper bounds were already aligned.
    # @req SR-DSN-GEOMETRY-WIRE-001 Rule #32 + Rule #14 bound-parity
    length_m: float = Field(
        ..., ge=0.1, le=50.0, description="Body length (m).",
        **audience("operator"),
    )
    diameter_m: float = Field(
        ..., ge=0.01, le=5.0, description="Body diameter (m).",
        **audience("operator"),
    )
    wall_thickness_mm: float = Field(
        2.0, ge=0.1, le=50.0, description="Wall thickness (mm). Used by StructuralModel.",
        **audience("operator"),
    )


class WingSetSpec(StrictModel):
    """Wizard-authored fixed lifting surface (a WING) — the lift analogue of
    the control fin. WING_LIFTING_SURFACE_MODELING_PLAN.md.

    Used by BOTH the run path (:class:`RunRequest.wing_override` → installs the
    wing on the preset so the lifting-surface CN (lift) + CA (induced drag)
    reach the aero grid, Rule #16) and the save path
    (``vehicles.py::FrameSpec.wing_set`` → persists the authored wing). Absent
    ⇒ the catalog wing (or wingless) is used (bit-exact, Rule #20).

    Pure snake_case (StrictModel, no alias) so it mirrors the catalog
    ``geometry.wing_set``, the TS ``WingSetSpec`` (``@/types/vehicle``) and
    jihad::design::WingSetGeom verbatim (Rule #14 parity — same lesson as
    ``CanardGeomSpec``).

    Bounds mirror docs/system/PHYSICAL_ENVELOPE.yaml::vehicle-wing-* so a direct
    caller (curl/script bypassing the Vue clamp) is rejected at the same numeric
    threshold the wizard UI enforces (Rule #32 + Rule #14 bound-parity).

    @req SR-DSN-WING-WIRE-001 Rule #16 Rule #32
    """

    count: int = Field(
        ..., ge=1, le=8, description="Wing panels (2 = one pair).",
        **audience("operator"),
    )
    root_chord_m: float = Field(
        ..., gt=0.0, le=20.0, description="Root chord Cr (m).",
        **audience("operator"),
    )
    tip_chord_m: float = Field(
        0.0, ge=0.0, le=20.0, description="Tip chord Ct (m).",
        **audience("operator"),
    )
    span_m: float = Field(
        ..., gt=0.0, le=30.0, description="Full pair span b (m).",
        **audience("operator"),
    )
    sweep_deg: float = Field(
        0.0, ge=0.0, le=80.0, description="Quarter-chord sweep (deg).",
        **audience("operator"),
    )
    position_from_nose_m: float = Field(
        0.0, ge=0.0, le=60.0, description="Root LE axial position from nose (m).",
        **audience("operator"),
    )
    incidence_deg: float = Field(
        0.0, ge=-15.0, le=15.0, description="Fixed wing incidence (deg).",
        **audience("operator"),
    )
    # J-WING-AERO-TOGGLE — whether the wing's aerodynamic effect is ADDED by the
    # lifting-surface model (True, default) or the wing is SHAPE-ONLY (False).
    # Shape-only exists for rockets whose base aero deck (ANSYS/CFD CSV) ALREADY
    # includes the wing: injecting the model-wing on top would DOUBLE-COUNT it
    # (Rule #34 approximation fidelity). Shape-only keeps the wing in the 3-D
    # geometry + design-time analytical stack but skips the runtime CSV
    # increment. Default True ⇒ bit-exact for every existing rocket (Rule #20).
    aero_active: bool = Field(
        True,
        description=(
            "True: wing aero added by the lifting-surface model (base deck is "
            "wingless). False: shape-only — wing aero already in the base CSV, "
            "not re-injected (avoids double-count)."
        ),
        **audience("operator"),
    )


class WingRemovalSpec(StrictModel):
    """Explicit tombstone for a catalog wing.

    ``None`` on :class:`RunRequest.wing_override` retains its historical
    meaning: inherit the catalog.  A geometry object replaces that catalog
    wing, while this one-field object removes it.  Keeping removal inside the
    same typed wire field makes the three states mutually exclusive and
    prevents an empty value from meaning both "inherit" and "delete".

    @req SR-DSN-WING-WIRE-001 Rule #13 Rule #14 Rule #16 Rule #20
    """

    remove: Literal[True] = Field(
        ...,
        description="Explicitly remove the inherited catalog wing.",
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Mass override (Rule #16 — Page 1.6 single-stage mass → sim)
# ---------------------------------------------------------------------------


class _MassAnchorOverride(BaseModel):
    """One mass anchor (wet or dry) for the run-time mass_override wire.

    Rule #32 envelope (J-R7.34.MASS, 2026-05-25):
      * mass_kg: [0.1, 1e6] — matches PHYSICAL_ENVELOPE::vehicle-mass-{wet,dry}-kg.
        Lower bound rejects sub-CubeSat-thruster authoring; upper bound
        rejects super-heavy boosters out of JIHAD design scope.
      * cg_x_m: [0.0, 50.0] — matches PHYSICAL_ENVELOPE::vehicle-cg-axial-m.
        Upper bound mirrors vehicle-frame-length max; per-rocket
        cg < frame.length_m is a soft warning on Page 1.6 (sandbox).
      * inertia_kgm2: per-component (gt=1e-6, le=1e6) — matches
        PHYSICAL_ENVELOPE::vehicle-inertia-{roll,pitch,yaw}-kgm2.
        Lower bound prevents singular inertia tensors (Cholesky fails);
        upper bound covers heavy-lift class boosters.
    """

    mass_kg: float = Field(
        ...,
        ge=0.1,
        le=1_000_000.0,
        description="Mass at this anchor in kg (envelope: 0.1 kg .. 1000 t).",
        **audience("operator"),
    )
    cg_x_m: float = Field(
        ...,
        ge=0.0,
        le=50.0,
        description="Axial CG from nose in metres (envelope: 0 .. 50 m).",
        **audience("operator"),
    )
    # ── J-MC.15-PHASE17-LN (2026-06-07) — lateral + vertical CG offsets ──
    # OPTIONAL siblings of cg_x_m. Default 0.0 ⇒ bit-exact backward compat
    # with every pre-J-MC.15-PHASE17-LN payload. The C++ MassPropertiesModel
    # already supports 3D CG shifts via `shift_cg(dx, dy, dz)` — these
    # fields expose that shared physical capability through the wire.
    # Together with the new MC sigmas
    # `cg_offset_lateral_sigma_m` + `cg_offset_vertical_sigma_m`, this is
    # the primary source of authoring + dispersion for the #1 source of
    # control-loss in small tactical missiles (AIAA-S-120A § 5.2.3 — CG
    # asymmetry overpowers servo authority).
    #
    # Envelope: ±0.5 m matches the realistic build-tolerance band for
    # tactical-class missiles (AIM-9 class: ±2 cm typical, ±10 cm
    # adversarial; tactical heavyweight: ±50 cm worst-case).
    cg_y_m: float = Field(
        default=0.0,
        ge=-0.5,
        le=0.5,
        description=(
            "Lateral (body-Y) CG offset in metres. Default 0.0 ⇒ centred. "
            "Non-zero values open the #1 control-loss path in tactical "
            "missiles (asymmetric weight ⇒ permanent roll-torque + "
            "asymmetric drag). Envelope: ±0.5 m matches realistic build "
            "tolerance bands. C++ wire via MassPropertiesModel.shift_cg."
        ),
        **audience("operator"),
    )
    cg_z_m: float = Field(
        default=0.0,
        ge=-0.5,
        le=0.5,
        description=(
            "Vertical (body-Z) CG offset in metres. Same envelope as "
            "cg_y_m. Models build-tolerance + payload-mounting asymmetry."
        ),
        **audience("operator"),
    )
    # Per-component Annotated constraints so Pydantic rejects singular
    # inertia tensors (zero components break Cholesky) before they reach
    # the C++ MassPropertiesModel. The runtime SPD recovery path is the
    # second line of defence (Rule #12 adversarial resilience), but
    # rejecting at the boundary surfaces the bug to the operator with a
    # 422 + a structured detail message instead of a silent fall-back.
    inertia_kgm2: Tuple[
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
        Annotated[float, Field(gt=0.000001, le=1_000_000.0)],
    ] = Field(..., **audience("operator"))


class MassOverride(BaseModel):
    """Wizard-authored rocket-level mass from Page 1.6 (single-stage).

    When present on :class:`RunRequest`, the server replaces the catalog
    preset's ``mass_dry``, ``mass_propellant``, CG positions, and inertia
    tensors so the trajectory honours the operator's Page 1.6 edits.

    Multi-stage rockets use per-stage ``stages_override[].mass_properties``
    instead — this field is for single-stage drafts only.

    Cross-field invariant (J-R7.34.MASS-FOLLOWUP, 2026-06-03):
      ``dry.mass_kg <= wet.mass_kg`` is enforced at the Pydantic boundary
      (HTTP 422 + structured detail). Pre-fix the runtime clamped via
      ``max(0.0, wet-dry)`` in ``build_simulator_with_aero_report`` which
      silently zeroed propellant on inverted anchors instead of surfacing
      the authoring mistake to the operator. Mirrors the per-stage
      ``VehicleMassPropertiesSpec._dry_lighter_than_wet`` validator
      (Rule #13 fail-loud + Rule #23 shared invariant).

    @req SR-DSN-MASS-WIRE-001 Rule #13 + Rule #16
    """

    wet: _MassAnchorOverride = Field(..., **audience("operator"))
    dry: _MassAnchorOverride = Field(..., **audience("operator"))

    @model_validator(mode="after")
    def _dry_lighter_than_wet(self) -> "MassOverride":
        if self.dry.mass_kg > self.wet.mass_kg:
            raise ValueError(
                "MassOverride: dry.mass_kg must be <= wet.mass_kg "
                f"(got dry={self.dry.mass_kg} > wet={self.wet.mass_kg} kg). "
                "Inverted anchors imply negative propellant mass — author "
                "Page 1.6 dry as <= wet to fix."
            )
        return self


class AutothrottleParams(BaseModel):
    """J-ATH speed-hold autothrottle — cruise Mach-hold for an air-breather.

    Modulates the engine throttle each tick to hold ``target_mach`` so the
    missile flies level instead of sinking (too little thrust) or going
    supersonic (too much). Active ONLY when the active propulsion source is
    air-breathing (turbofan/turbojet/ramjet/scramjet); enabling it on a rocket
    is gated (warn in sandbox / 422 in strict — Rule #18). The target-Mach band
    spans subsonic turbofan cruise through supersonic ramjet/scramjet.
    """

    enabled: bool = Field(
        True, description="Master on/off for speed-hold.",
        **audience("operator"),
    )
    target_mach: float = Field(
        0.8, ge=0.3, le=15.0,
        description="Commanded cruise Mach (subsonic ~0.8 for turbofan; higher for ram/scramjet).",
        **audience("operator"),
    )
    kp: float = Field(
        2.0, ge=0.0, le=50.0, description="Proportional gain.",
        **audience("operator"),
    )
    ki: float = Field(
        0.5, ge=0.0, le=50.0, description="Integral gain.",
        **audience("operator"),
    )
    # J-UI-REACH-PH3.4 — Throttle envelope limits + Mach deadband.
    # Field definitions live below (the pre-existing PH3.4 declarations
    # using ``float = 0.0`` defaults — kept as the source of truth so
    # `_with_ath` test helpers + the UI continue to round-trip identical
    # JSON). This comment block reserves the location to keep the
    # narrative-rationale tied to the operator surface; the actual
    # ``throttle_min``/``throttle_max``/``deadband_mach`` Field calls
    # sit ~50 lines below alongside the rest of the AutothrottleParams.
    # J-UI-REACH-PH3.4 — throttle limits + deadband.
    #
    # ``throttle_min`` + ``throttle_max`` exist in C++ ``AutothrottleConfig``
    # (`autothrottle.hpp:52-53`) — pre-PH3.4 the wire ignored them and the
    # factory always used the canonical defaults [0.0, 1.0] (`app.py:1786`).
    # PH3.4 adds the operator-tunable surface so an air-breather can be
    # restricted to e.g. [0.3, 0.9] (idle floor + safety ceiling).
    #
    # ``deadband_mach`` is NOT in C++ yet — honest-disclosure stage per the
    # staged-field pattern: schema is end-to-end so API callers can POST it;
    # ``app.py::_build_full_simulator_from_request`` rejects
    # any non-zero ``deadband_mach`` with HTTP 422 (Rule #13 fail-loud);
    # the C++ wire lands in ``J-SIM-AUTOTHROTTLE-DEADBAND`` (tracked in
    # ``MOCK_DEBT.yaml::simulator-autothrottle-deadband-pending``). The
    # operator can still author it on Page 3.3 (with a WIP banner) so the
    # value persists on the draft for the future runner-integration session.
    throttle_min: float = Field(
        0.0, ge=0.0, le=1.0,
        description=(
            "Minimum commanded throttle (dimensionless, [0, 1]). Active "
            "lower bound on the autothrottle output. 0 ⇒ engine may be "
            "commanded off (default). Set e.g. 0.3 to keep the engine at "
            "idle minimum and avoid relight pain on ramjets."
        ),
        **audience("operator"),
    )
    throttle_max: float = Field(
        1.0, ge=0.0, le=1.0,
        description=(
            "Maximum commanded throttle (dimensionless, [0, 1]). Active "
            "upper bound on the autothrottle output. 1 ⇒ stoichiometric "
            "ceiling (default). Set e.g. 0.9 to leave 10% headroom for "
            "transient over-burn safety on turbojets."
        ),
        **audience("operator"),
    )
    deadband_mach: float = Field(
        0.0, ge=0.0, le=1.0,
        description=(
            "Mach-error deadband (dimensionless). Throttle stays frozen "
            "when |target_mach − mach_now| ≤ deadband_mach (avoids "
            "fuel-flow chatter under sensor noise). 0 ⇒ disabled (C++ "
            "default + pre-PH3.4 behaviour). NOTE: the C++ runtime does "
            "NOT yet honour this field — non-zero values reject with HTTP "
            "422 (Rule #13). Operator can author + persist on Page 3.3 "
            "with a WIP banner; runner wire lands in J-SIM-AUTOTHROTTLE-"
            "DEADBAND (MOCK_DEBT::simulator-autothrottle-deadband-pending)."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# Guidance program (J-GNC-PROGRAM) — user-authored guidance state machine
# ---------------------------------------------------------------------------
# SSOT-mirror of core_cpp guidance.hpp::kMaxGuidanceSegments (= MAX_GUIDANCE_
# SEGMENTS in gnc_factories.py, = runtime::kMaxGuidanceSegments in mission.hpp).
# Hardcoded here (not imported) to avoid a schemas↔gnc_factories import cycle.
_MAX_GUIDANCE_SEGMENTS = 16

# The snake_case GuidanceGuard names accepted on the wire. Mirrors
# core_cpp guidance.hpp::GuidanceGuard + gnc_factories._GUIDANCE_GUARD_BY_NAME
# (Rule #24 closed enum). Range-to-go is evaluated from the estimated NavState
# and the time-aligned mission target inside GuidanceProgramGuidance.
_GUIDANCE_GUARD_LITERAL = Literal[
    "immediate", "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "burnout", "flight_phase_reached", "range_to_go_below", "manual",
]

# Guards that need a numeric threshold (guard_value required). The no-threshold
# guards (immediate / manual / burnout) ignore guard_value.
_GUIDANCE_GUARDS_NEEDING_VALUE = frozenset({
    "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "flight_phase_reached", "range_to_go_below",
})

# J-GNC-FP (plan §5.3) — the closed set of flight phases a
# `flight_phase_reached` guard may target. Derived from the GENERATED
# FlightPhase enum (Rule #52) — the natural phases 0–14. SafeMode (255) is
# FDIR's responsibility, never a guidance-program transition target, so it is
# excluded AND rejected with a dedicated message below. The canonical C++ enum
# deliberately has no Abort phase.
_GUIDANCE_FLIGHT_PHASE_EMERGENCY: frozenset = frozenset({
    int(_FlightPhase.SafeMode),
})
_GUIDANCE_FLIGHT_PHASES_ALLOWED: frozenset = frozenset(
    int(p) for p in _FlightPhase
    if int(p) not in _GUIDANCE_FLIGHT_PHASE_EMERGENCY
)


def _validate_flight_phase_guard_value(value: Optional[float], *, field: str) -> None:
    """Fail-loud (Rule #13) validation of a `flight_phase_reached` threshold.

    The wire must carry an OFFICIAL flight-phase id (integer 0–14 from the
    generated FlightPhase table), never a free number (plan §5.3). Rejected:
    non-integer / non-finite values, unknown ids, and the emergency phases
    SafeMode (255) — emergencies are FDIR's job, not the guidance program's.
    The error message lists `Name (id)` pairs so the
    operator sees e.g. that "خارج الجو" is ExoatmCoast (8).
    """
    allowed = ", ".join(
        f"{_FlightPhase(p).name} ({p})"
        for p in sorted(_GUIDANCE_FLIGHT_PHASES_ALLOWED)
    )
    if (value is None or not math.isfinite(float(value))
            or float(value) != int(float(value))):
        raise ValueError(
            f"{field}: guard 'flight_phase_reached' requires guard_value to be "
            f"an official flight-phase id (integer), not a free number; got "
            f"{value!r}. Valid phases: {allowed}.")
    phase = int(float(value))
    if phase in _GUIDANCE_FLIGHT_PHASE_EMERGENCY:
        raise ValueError(
            f"{field}: flight phase {_FlightPhase(phase).name} ({phase}) is an "
            f"emergency phase owned by FDIR and cannot be a transition guard. "
            f"Valid phases: {allowed}.")
    if phase not in _GUIDANCE_FLIGHT_PHASES_ALLOWED:
        raise ValueError(
            f"{field}: unknown flight phase {value!r}. Valid phases: "
            f"{allowed}.")

# J-SEEKER-ACTIVATION — the seeker "uncage" guard reuses the SAME GuidanceGuard
# primitive, PLUS `range_to_go_below`: unlike the guidance compute site, the
# seeker tick HAS slant range to target, so the range guard is valid here (it
# models the realistic "seeker uncages at range R to target" doctrine).
# `immediate` = armed from launch (LOBL, default); the conditional guards = LOAL.
_SEEKER_ACTIVATION_GUARD_LITERAL = Literal[
    "immediate", "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "burnout", "flight_phase_reached", "range_to_go_below", "manual",
]
_SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE = (
    _GUIDANCE_GUARDS_NEEDING_VALUE | {"range_to_go_below"}
)


class GuidancePhaseSpec(CamelAliasModel):
    """One segment of a user-authored guidance program (J-GNC-PROGRAM).

    The flight runs ``law_id`` until ``guard`` fires on the live telemetry,
    then the sequencer (``gnc::GuidanceProgramGuidance``) advances to the next
    segment. ``guard_value`` is the threshold (s / m / m·s⁻¹ / phase-id);
    ignored — and may be omitted — for the no-threshold guards (immediate /
    manual / burnout). Built by ``gnc_factories.build_guidance_program``.
    """
    law_id: str = Field(
        ...,
        description="A RUNNABLE_GUIDANCE_BACKENDS id "
                    "(pn, apn, pitch-program, ballistic, cruise, glide, ...).",
        **audience("operator"),
    )
    guard: _GUIDANCE_GUARD_LITERAL = Field(
        "immediate",
        description="Exit condition that advances to the NEXT segment.",
        **audience("operator"),
    )
    guard_value: Optional[float] = Field(
        None,
        description="Threshold for the guard (s / m / m·s⁻¹ / phase-id); "
                    "omit for immediate / manual / burnout.",
        **audience("operator"),
    )
    reference_epoch: Literal[
        "law_default", "mission_start", "launch", "segment_entry"
    ] = Field(
        "law_default",
        description=(
            "Epoch used by the law to capture immutable reference geometry. "
            "law_default uses the law-owned mathematical contract."
        ),
        **audience("operator"),
    )
    preactivation_policy: Literal[
        "law_default", "none", "initialize_only", "full_state_evolution"
    ] = Field(
        "law_default",
        description=(
            "State evolution before command authority: none, initialization "
            "only, or full shadow-state evolution."
        ),
        **audience("operator"),
    )
    reset_policy: Literal[
        "law_default", "mission_start", "segment_entry"
    ] = Field(
        "law_default",
        description="Deterministic epoch at which the law state is reset.",
        **audience("operator"),
    )
    guard_dwell_s: float = Field(
        0.0, ge=0.0, le=60.0,
        description="Continuous time the exit guard must remain true (s).",
        **audience("operator"),
    )
    handoff_type: Literal["immediate", "crossfade"] = Field(
        "immediate",
        description="How command authority transfers into this segment.",
        **audience("operator"),
    )
    handoff_duration_s: float = Field(
        0.0, ge=0.0, le=30.0,
        description="Crossfade duration into this segment (s).",
        **audience("operator"),
    )
    handoff_slew_rate_mps3: float = Field(
        0.0, ge=0.0, le=10000.0,
        description=(
            "Acceleration-command slew ceiling expressed as jerk (m/s³); "
            "zero disables the additional limiter."
        ),
        **audience("operator"),
    )
    # J-APE (Per-Phase Law Applicability Enforcement) — explicit operator
    # acknowledgement that a law is being run in a phase outside its declared
    # applicability (e.g. an experimental homing test, a range-engineering
    # study). When True, the Rule #18 misapplied-guidance check
    # (`_warnings.collect_misapplied_guidance_warnings`) DOWNGRADES from an
    # `error` (sandbox-warn / strict-422) to an acknowledged `warn`, and the
    # run proceeds even under strict_physics_check. Default False ⇒ the
    # enforcement is active. Rule #94 — surfaced behind an "Override" expander
    # in the UI so the default path stays clean.
    force_phase_override: bool = Field(
        False,
        description=(
            "Operator acknowledgement that this segment's law runs outside its "
            "declared applicable phase (J-APE). Downgrades the misapplied-"
            "guidance error to an acknowledged advisory so the run proceeds."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _value_required_for_threshold_guards(self) -> "GuidancePhaseSpec":
        if self.guard in _GUIDANCE_GUARDS_NEEDING_VALUE and self.guard_value is None:
            raise ValueError(
                f"guidance_program guard '{self.guard}' requires a "
                f"guard_value (the threshold to advance on).")
        from .guidance_reference_contracts import validate_guard_threshold_contract

        validate_guard_threshold_contract(
            self.guard, self.guard_value, location="guidance_program"
        )
        # J-GNC-FP (plan §5.3) — a flight-phase guard carries an OFFICIAL
        # phase id (0–14), never a free number; 254/255 are FDIR's.
        if self.guard == "flight_phase_reached":
            _validate_flight_phase_guard_value(
                self.guard_value, field="guidance_program")
        if self.handoff_type == "crossfade" and self.handoff_duration_s <= 0.0:
            raise ValueError(
                "guidance_program crossfade requires handoff_duration_s > 0.")
        if self.handoff_type == "immediate" and self.handoff_duration_s != 0.0:
            raise ValueError(
                "guidance_program immediate handoff requires "
                "handoff_duration_s = 0.")

        from .guidance_reference_contracts import (
            validate_segment_lifecycle_contract,
        )

        validate_segment_lifecycle_contract(self)
        return self


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------
class SchedulerRates(BaseModel):
    """Optional scheduler cadence for closed-loop runs and board equivalence."""

    nav_rate_hz: int = Field(1000, ge=1, le=10000, **audience("expert"))
    guidance_rate_hz: int = Field(100, ge=1, le=10000, **audience("expert"))
    control_rate_hz: int = Field(250, ge=1, le=10000, **audience("expert"))
    telemetry_rate_hz: int = Field(50, ge=1, le=10000, **audience("expert"))
    health_rate_hz: int = Field(10, ge=1, le=10000, **audience("expert"))

    @model_validator(mode="after")
    def _bounded_scheduler_base(self) -> "SchedulerRates":
        base = 1
        for rate in (
            self.nav_rate_hz,
            self.guidance_rate_hz,
            self.control_rate_hz,
            self.telemetry_rate_hz,
            self.health_rate_hz,
        ):
            base = math.lcm(base, int(rate))
            if base > 10000:
                raise ValueError(
                    "scheduler_rates LCM base must be <= 10000 Hz; "
                    f"got {base} Hz"
                )
        return self


class GeodeticTarget(BaseModel):
    """Authoritative engagement target as a place on Earth.

    ``target_pose`` remains the runtime NED contract for native/legacy clients.
    Wizard-authored geographic targets use this structure instead: the server
    converts the position once through the WGS84 geodesy SSOT, after resolving
    the explicit altitude datum, and writes the derived ``target_pose``.  This
    prevents browser flat-earth projection from becoming flight physics.
    """

    lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    altitude_m: float = Field(
        ...,
        ge=-500.0,
        le=20000.0,
        description="Target altitude in the datum named by altitude_reference.",
        **audience("operator"),
    )
    altitude_reference: Literal["msl", "hae"] = Field(
        "msl",
        description=(
            "Altitude datum: 'msl' is orthometric height and is converted with "
            "the configured geoid grid; 'hae' is WGS84 ellipsoidal height."
        ),
        **audience("operator"),
    )
    # Optional caller echo used only for parity checking. The server always
    # re-resolves the configured geoid and rejects disagreement; the client
    # cannot replace the authoritative vertical-datum conversion.
    resolved_altitude_hae_m: Optional[float] = Field(
        None,
        ge=-1000.0,
        le=21000.0,
        description="Resolved WGS84 ellipsoidal height; normally server-derived.",
        **audience("expert"),
    )
    velocity_ned: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        min_length=3,
        max_length=3,
        **audience("operator"),
    )
    acceleration_ned: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        min_length=3,
        max_length=3,
        **audience("operator"),
    )
    moving: bool = Field(False, **audience("operator"))
    is_ground_surface: bool = Field(
        False,
        description=(
            "True when altitude_m is the sampled terrain/sea surface and may "
            "therefore define the local ECEF collision-height reference."
        ),
        **audience("operator"),
    )
    maneuver_kind: Literal["constant", "weave", "vertical_s"] = Field(
        "constant", **audience("operator")
    )
    maneuver_freq_rad_s: float = Field(
        0.0, ge=0.0, le=10.0, **audience("operator")
    )

    @model_validator(mode="after")
    def _finite_geodetic_target(self) -> "GeodeticTarget":
        values = {
            "lat_deg": self.lat_deg,
            "lon_deg": self.lon_deg,
            "altitude_m": self.altitude_m,
            "resolved_altitude_hae_m": self.resolved_altitude_hae_m,
        }
        for name, value in values.items():
            if value is not None and not math.isfinite(value):
                raise ValueError(f"target_geodetic.{name} must be finite")
        for name, vector in (
            ("velocity_ned", self.velocity_ned),
            ("acceleration_ned", self.acceleration_ned),
        ):
            for i, value in enumerate(vector):
                if not math.isfinite(value):
                    raise ValueError(
                        f"target_geodetic.{name}[{i}] must be finite"
                    )
        if self.maneuver_kind != "constant" and not (
            self.maneuver_freq_rad_s > 0.0
        ):
            raise ValueError(
                "target_geodetic.maneuver_freq_rad_s must be > 0 for a "
                "periodic maneuver"
            )
        return self


class GeodeticLaunchOrigin(BaseModel):
    """Immutable geographic origin and both vertical datums consumed by a run."""

    lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    altitude_msl_m: float = Field(..., ge=-500.0, le=10000.0, **audience("operator"))
    altitude_hae_m: float = Field(..., ge=-1000.0, le=11000.0, **audience("operator"))


def _msl_to_hae_for_validation(
    lat_deg: float, lon_deg: float, altitude_msl_m: float
) -> float:
    """Resolve the geoid while keeping Pydantic failures structured (422)."""
    from . import elevation as _elevation

    try:
        return _elevation.msl_to_hae_m(lat_deg, lon_deg, altitude_msl_m)
    except _elevation.ElevationError as exc:
        raise ValueError(
            f"vertical datum conversion is unavailable: {exc}"
        ) from exc


RunPurpose = Literal[
    "mission_simulation",
    "gnc_design",
    "gnc_campaign",
    "gnc_robustness",
]


class GncDesignCase(BaseModel):
    """Simulation-only mission variation used while designing GNC.

    This is provenance, not a second physics input.  Every non-null override
    must also be present in the ordinary ``RunRequest`` field that the plant
    consumes; ``RunRequest._validate_gnc_design_case`` enforces that equality.
    The split prevents the UI label from claiming one geometry while the
    simulator executes another, and keeps design exploration out of Mission
    and flight-program artifacts.
    """

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$", **audience("operator"))
    label: str = Field(..., min_length=1, max_length=160, **audience("operator"))
    campaign_id: Optional[str] = Field(
        None, min_length=1, max_length=96, pattern=r"^[A-Za-z0-9._:-]+$", **audience("operator")
    )
    launch_pitch_deg: Optional[float] = Field(None, ge=1.0, le=90.0, **audience("operator"))
    launch_heading_deg: Optional[float] = Field(None, ge=-360.0, le=360.0, **audience("operator"))
    launch_altitude_m: Optional[float] = Field(None, ge=-500.0, le=10000.0, **audience("operator"))
    target_position_ned: Optional[List[float]] = Field(None, **audience("operator"))
    wind_ned: Optional[List[float]] = Field(None, **audience("operator"))
    # Explicit authoring-run termination provenance.  These are not hit/miss
    # thresholds: they identify the physical altitude shell on which the Raj
    # v4 launcher-correction loop samples its terminal state.
    terminal_altitude_shell_hae_m: Optional[float] = Field(
        None, ge=-1000.0, le=100000.0, **audience("expert")
    )
    terminal_altitude_shell_min_time_s: Optional[float] = Field(
        None, ge=0.0, le=1000.0, **audience("expert")
    )

    @model_validator(mode="after")
    def _validate_design_case(self) -> "GncDesignCase":
        if not self.label.strip():
            raise ValueError("design_case.label must not be blank")
        for name, vector, limits in (
            ("target_position_ned", self.target_position_ned, (-2.0e7, 2.0e7)),
            ("wind_ned", self.wind_ned, (-250.0, 250.0)),
        ):
            if vector is None:
                continue
            if len(vector) != 3:
                raise ValueError(f"design_case.{name} must contain exactly 3 values")
            if any(not math.isfinite(value) for value in vector):
                raise ValueError(f"design_case.{name} values must be finite")
            lower, upper = limits
            if any(value < lower or value > upper for value in vector):
                raise ValueError(
                    f"design_case.{name} values must be inside [{lower}, {upper}]"
                )
        scalar_values = (
            self.launch_pitch_deg,
            self.launch_heading_deg,
            self.launch_altitude_m,
            self.terminal_altitude_shell_hae_m,
            self.terminal_altitude_shell_min_time_s,
        )
        if any(value is not None and not math.isfinite(value) for value in scalar_values):
            raise ValueError("design_case scalar overrides must be finite")
        if ((self.terminal_altitude_shell_hae_m is None) !=
                (self.terminal_altitude_shell_min_time_s is None)):
            raise ValueError(
                "design_case terminal altitude shell and minimum time must be provided together"
            )
        if not any(
            value is not None
            for value in (*scalar_values, self.target_position_ned, self.wind_ned)
        ):
            raise ValueError("design_case must contain at least one physical override")
        return self


class RunRequest(BaseModel):
    """Run a full simulation and return the trajectory + final state."""

    # The TypeScript RunRequest intentionally uses Python-style snake_case,
    # while several public API fields also carry historical camelCase aliases.
    # Accept both spellings, but never discard a third/unknown spelling.  The
    # previous BaseModel defaults accepted aliases only and silently ignored
    # the UI's snake_case fault holders, which made an armed fault disappear at
    # the HTTP boundary.
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    # J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding). The wizard
    # opts in by passing its current `useVehicleStore.serverVersion` and
    # `useMissionStore.serverVersion` here so the run response can echo
    # them back in `run_snapshot`. The frontend then compares the echoed
    # versions to the live store versions to render a stale-run banner
    # when the operator has edited the vehicle / mission since the run
    # was POSTed. Optional for backward compat — external API clients
    # and pre-J-R7.RULE73.1 callers omit these and skip the banner.
    vehicle_draft_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Wizard `useVehicleStore.serverVersion` at POST time (Rule "
            "#73 opt-in). Echoed back in `RunResponse.run_snapshot.`"
            "`vehicle_draft_version` so the frontend can detect stale "
            "results when the operator edits the vehicle after the run."
        ),
        **audience("expert"),
    )
    mission_draft_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Wizard `useMissionStore.serverVersion` at POST time (Rule "
            "#73 opt-in). Echoed back in `RunResponse.run_snapshot.`"
            "`mission_draft_version`. J-R7.RULE73.3 wires the mission "
            "store side once vehicle is closed."
        ),
        **audience("expert"),
    )

    # GNC design-envelope provenance.  These fields are deliberately scoped to
    # RunRequest/RunSnapshot only: they are never part of SimulationScenarioDraft
    # or signed flight-package writers. The ordinary launch/target/wind fields
    # remain the sole plant inputs; ``design_case`` proves why they differ from
    # the signed mission and makes the result ineligible for flight workflow.
    run_purpose: RunPurpose = Field(
        "mission_simulation",
        description="Execution purpose; every GNC design purpose is simulation-only.",
        **audience("operator"),
    )
    design_case: Optional[GncDesignCase] = Field(
        None,
        description=(
            "Simulation-only GNC design variation. Values must exactly match "
            "the effective RunRequest physics fields or validation fails."
        ),
        **audience("operator"),
    )

    # J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 founding.
    #
    # Identifies the SIGNED vehicle record that this run should be
    # computed against. When set, the server:
    #
    #   1. Fetches `_STORE[vehicle_id]` (Rule #66 SQLite-backed audit
    #      chain — the same store the /api/vehicles endpoints write to).
    #   2. Rejects HTTP 422 if the record exists but is unsigned (drafts
    #      go through the sandbox overrides path — `geometry_override`,
    #      `mass_override`, `stages_override` — explicitly, never via
    #      this field).
    #   3. Rejects HTTP 404 if the id is unknown.
    #   4. Echoes the id back in `RunResponse.run_snapshot.vehicle_id`
    #      so the frontend can render which signed vehicle the result
    #      actually represents (Rule #36 output provenance + Rule #67
    #      artifact-provenance mirror on the run side).
    #
    # When NOT set, the run uses the legacy preset + overrides path
    # (bit-exact backward compatibility — every pre-J-FIX-WIZARD-BACKEND-
    # IDENTITY caller behaves identically). `preset` continues to drive
    # the catalog rocket selection in that path. The Rule #75 contract
    # is OPT-IN at the wire boundary, ENFORCED at the wizard boundary
    # (useSimStore sends `vehicle_id` whenever the local draft is signed
    # so the wizard never silently runs a different rocket than the one
    # the operator approved).
    #
    # @req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #75 Rule #15 Rule #16
    #      Rule #36 Rule #67
    vehicle_id: Optional[str] = Field(
        None,
        max_length=128,
        description=(
            "Signed vehicle record id (UUID). When set, the run uses "
            "the signed draft as its authoritative source (Rule #75). "
            "422 if the record is unsigned, 404 if unknown. None ⇒ "
            "legacy preset+overrides path (sandbox runs without a "
            "signed vehicle backing them — explicit + auditable)."
        ),
        **audience("operator"),
    )

    preset: str = Field(
        "single_stage_tactical", description="Preset name.",
        **audience("operator"),
    )
    # J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
    # records WHY this run carries the `preset` it does. Pre-plan the
    # server could not distinguish "operator explicitly cloned this
    # rocket from the library" from "operator landed on this rocket
    # via the family-default reset" — both surfaced as the same
    # `preset` string on the wire, and the audit chain could not
    # reconstruct the operator's intent at run time.
    #
    # Post-plan the frontend resolves the preset through
    # `web/src/composers/lineage.ts::resolveLineagePresetIdWithSource()`
    # and tags the result so the run-result identity layer
    # (`RunSnapshot`) preserves the provenance for later forensics:
    #
    #   * ``operator-clone``        — wizard's
    #     `vehicle.draft.physicsLineage.kind === 'library-clone'` AND
    #     `vehicle.draft.cloneSource` was the resolved id; the
    #     operator explicitly picked this rocket from
    #     `RocketLibraryView`.
    #   * ``family-default``        — wizard's
    #     `vehicle.draft.physicsLineage.kind === 'family-default'`;
    #     the operator clicked "Reset physics to family defaults"
    #     and the family representative drives the preset.
    #     `cloneSource` is null on this arm (the §54 fix). Distinct
    #     from `operator-clone` on the wire so a verifier can tell
    #     the two paths apart.
    #   * ``rocket-store-explicit`` — operator made an explicit
    #     selection via `RocketProductPageView` or similar entry
    #     point that drives `useRocketStore.selectedId`; the wizard
    #     draft is on the `scratch` arm but a sibling store carries
    #     the intent.
    #   * ``rocket-store-default``  — catalog default (first
    #     `single_stage` rocket); honours the operator's *implicit*
    #     preference when no explicit selection has been made.
    #   * ``hardcoded-fallback``    — final fallback for callers
    #     that mount `useSimStore` before the catalog has loaded
    #     (e.g. unit tests). Resolves to
    #     ``'single_stage_tactical'`` server-side.
    #
    # ``None`` for pre-plan callers / external API scripts (Rule #14
    # backward compat). The snapshot's `preset_source` echo lets
    # result consumers explain WHY the preset was chosen alongside the
    # catalog id itself, closing the audit-chain
    # blindness the §54 leak created on the run-wire boundary.
    #
    # @req SR-DSN-CLONESOURCE-AUDIT-001 Rule #54 Rule #67 Rule #80
    preset_source: Optional[
        Literal[
            "operator-clone",
            "family-default",
            "rocket-store-explicit",
            "rocket-store-default",
            "hardcoded-fallback",
            "signed-vehicle",
        ]
    ] = Field(
        None,
        description=(
            "Provenance enum for `preset`. None ⇒ legacy caller "
            "(pre-J-CLONESOURCE-SEMANTIC-SPLIT). Otherwise tags the "
            "channel the wizard resolved through "
            "`resolveLineagePresetIdWithSource`, or `signed-vehicle` when "
            "the server resolved it from a verified signed artifact, so the "
            "audit chain can reconstruct WHY this preset was chosen (§54 "
            "closure)."
        ),
        **audience("operator"),
    )
    # J-R7.36.8 — Rule #32 bound-parity closure (Zarchan Ch.1 audit Gap #6):
    # tightened from `gt=0.0` (open upper bound, anti-pattern Rule #32 §1)
    # to `ge=1e-6, le=0.1` (matches `sim-integration-dt` registry entry +
    # the C++ `physical_envelope::assert_sim_integration_dt_s()` helper
    # called from `Simulator` ctor). Pre-fix a direct caller could POST
    # `dt = 0.5` or `dt = 1.0` and reach a 6-DOF integrator running at
    # 1 Hz — RK4 trajectory becomes nonsense within the first tick.
    # See AGENTS.md Rule #32 + docs/system/PHYSICAL_ENVELOPE.yaml.
    dt: float = Field(
        0.01,
        ge=1e-6,
        le=0.1,
        description=(
            "Integrator step (s). Bounded [1e-6, 0.1] per Rule #32 "
            "(sim-integration-dt envelope). Typical values: 0.001 "
            "(1 kHz tactical), 0.01 (100 Hz default), 0.05 (20 Hz "
            "coarse design preview)."
        ),
        **audience("operator"),
    )
    duration: float = Field(
        30.0, gt=0.0, description="Max sim time (s).",
        **audience("operator"),
    )
    # The integrator is system/operator run policy, never rocket-catalog
    # physics.  An omitted choice resolves through DEFAULT_SIM_INTEGRATOR;
    # an explicit UI/API choice remains authoritative.
    integrator: Literal[
        "rk4",
        "rk45",
        "dop853",
        "fixed-euler",
    ] = Field(
        DEFAULT_SIM_INTEGRATOR,
        description=(
            "Integrator selector. rk4, rk45, and fixed-euler "
            "are wired into the 6-DOF Simulator; dop853 remains gated with "
            "HTTP 422. The system default is rk4 and is not "
            "catalog-derived."
        ),
        **audience("operator"),
    )
    history_min_dt: float = Field(
        0.05, ge=0.0,
        description=(
            "Min spacing for history entries (s). Caps the snapshot output rate "
            "to keep RunResponse.history bounded. "
            "Consumer: py_glue/tests/test_sim_runner_history.py + MCAP replay "
            "tooling (output-resolution knob, rarely tuned by operators)."
        ),
        **audience("expert"),
    )
    scheduler_rates: Optional[SchedulerRates] = Field(
        None,
        description=(
            "Optional closed-loop scheduler cadence. When present, /api/runs "
            "constructs the C++ RateConfig from these rates; omitted keeps the "
            "legacy single-rate ClosedLoopRunner path bit-exact."
        ),
        **audience("expert"),
    )
    stop_on_ground_impact: bool = Field(True, **audience("operator"))
    wind_ned: Optional[List[float]] = Field(
        None, description="NED wind vector [N, E, D] in m/s. Null → zero wind.",
        **audience("operator"),
    )
    # Initial conditions (NED)
    # Rule #32 physical envelope — the flat field has a universal attitude
    # envelope here; the conditional validator below enforces ground-launch
    # elevation ∈ [1, 90]° while air/ship modes may be level or descending.
    # Mirrors PHYSICAL_ENVELOPE::run-launch-pitch-deg, the canonical
    # missions.LaunchSetupSpec elevation_deg [1, 90] draft bound, and the
    # Page 2.3 UI clampElevationDeg [1, 90]. A single unconditional [1,90]
    # bound incorrectly rejected valid level air release (carrier pitch 0°).
    # Pre-fix the original ground-only floor was -90, so a
    # direct POST /api/runs could send launch_pitch_deg=-30 (nose into the
    # ground) and bypass the envelope every other layer enforced (ENVELOPE-GAP
    # 1). elevation 0 (perfectly horizontal) is excluded as a degenerate IC —
    # the rocket starts at ground level pointing along the surface and cannot
    # climb (Ariane-501 class: numerically finite, physically impossible).
    launch_pitch_deg: float = Field(
        90.0, ge=-90.0, le=90.0,
        description=(
            "Launch pitch / elevation (deg). Ground requires [1,90]; "
            "air/ship allow [-90,90] because this flat field is ignored or "
            "may mirror a level/descending platform attitude."
        ),
        **audience("operator"))
    # Rule #15/#18 — a launcher with a target AIMS at it. ``None`` (the default)
    # ⇒ when a ``target_pose`` is present, the launch heading is resolved to the
    # target's azimuth (atan2(E, N)) by ``_aim_launch_heading_at_target`` below,
    # so a cross-range engagement is flown TOWARD the target instead of
    # down-range (heading 0) and missed by the cross-range offset — the dominant
    # cross-range-miss root cause (J-R7.SLICE-QABTHAH1.2). An EXPLICIT value
    # (incl. 0.0) always wins (operator / trajectory-solver override). No
    # target ⇒ resolves to 0.0 (down-range, bit-exact legacy).
    launch_heading_deg: Optional[float] = Field(
        None, description="Launch heading (deg). None ⇒ aim at target azimuth.",
        **audience("operator"))
    initial_speed_m_s: float = Field(
        0.0, description="Initial speed along body +X (m/s).",
        **audience("operator"),
    )
    # J-R7.59 — Launch-site MSL altitude (m). Forwarded from the Stage 2.2
    # `launchSite.alt_m` so the atmosphere model is queried at the correct MSL
    # (height above pad + this offset) — a ground launch from a high plateau
    # now sees the correct thinner air density. ONLY shifts the atmosphere
    # reference; the NED origin stays at the pad (reported altitude, ground
    # impact, target_pose anchoring unchanged). 0.0 ⇒ bit-exact sea-level
    # legacy path. Bounds mirror LaunchSiteSpec.alt_m (Rule #14 + Rule #32);
    # the C++ Simulator ctor re-asserts the same envelope (native-caller
    # defense via physical_envelope::assert_sim_launch_altitude_m).
    launch_altitude_m: float = Field(
        0.0, ge=-500.0, le=10000.0,
        description=(
            "Launch-site mean-sea-level altitude (m). Shifts the atmosphere "
            "density query so a ground launch from altitude is modelled "
            "correctly. 0 = sea level (legacy)."
        ),
        **audience("operator"),
    )
    # Resolved ellipsoidal launch height used by the round-earth transform.
    # Atmosphere continues to consume launch_altitude_m (MSL); conflating the
    # two datums was the source of a several-metre ECEF/terrain mismatch.
    launch_altitude_hae_m: Optional[float] = Field(
        None,
        ge=-1000.0,
        le=11000.0,
        description=(
            "Launch height above the WGS84 ellipsoid. Normally derived from "
            "launch_altitude_m (MSL) with the configured geoid grid."
        ),
        **audience("expert"),
    )
    # J-R7.59.6 — Launch-site geodetic latitude (deg). Forwarded from the
    # Stage 2.2 `launchSite.lat_deg` and the path that genuinely makes the
    # absolute launch latitude bend the trajectory (Page 2.2 deep-inspection
    # latitude physics-reach finding, the converse of the launch_altitude_m Finding #2). When set,
    # the EOM gravity model switches from the flat-earth Constant g (9.80665)
    # to WGS84 Somigliana anchored at the pad, so an equator launch (g≈9.780)
    # and a pole launch (g≈9.832) fly measurably different trajectories. It also
    # sets the atmosphere's latitude reference for consistency (that field is
    # not consumed by the 6-DOF EOM, so gravity is what moves the flight). None
    # ⇒ Constant gravity + 24.5° atmosphere reference (bit-exact legacy, Rule
    # #20). Bounds mirror LaunchSiteSpec.lat_deg (Rule #14 cross-boundary bound
    # parity); the AtmosphereModel ctor re-asserts [-pi/2, pi/2] (Rule #32
    # native-caller defense, which also guards the gravity build). NOTE:
    # longitude has no WMM / longitude-dependent gravity consumer today; it
    # anchors relative target NED geometry. Earth-rotation apparent accelerations
    # are controlled by the explicit flags below and require this latitude so the
    # server never silently assumes an equator launch (Rule #36).
    launch_latitude_deg: Optional[float] = Field(
        None, ge=-90.0, le=90.0,
        description=(
            "Launch-site geodetic latitude (deg). Switches the body-force "
            "gravity model to WGS84 Somigliana anchored at the pad (the "
            "trajectory effect). None = Constant gravity legacy (bit-exact)."
        ),
        **audience("operator"),
    )
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3, item 10) — closes the
    # master-plan §498 "longitude missing" gap. DISPLAY-ONLY: longitude anchors
    # the per-sample geodetic readout (SnapshotOut.geodetic_lla) and has NO
    # trajectory consumer — gravity is longitude-invariant (see the
    # launch_latitude_deg note above + presets.origin_lla which hardcodes
    # lon=0), so it is NEVER passed to the EOM. Setting it therefore cannot
    # perturb any flat_ned/ecef baseline (Rule #20). Bounds mirror
    # LaunchSiteSpec.lon_deg / the MDB ±180 (Rule #14 cross-boundary parity).
    launch_longitude_deg: Optional[float] = Field(
        None, ge=-180.0, le=180.0,
        description=(
            "Launch-site geodetic longitude (deg). Display-only: anchors the "
            "per-sample geodetic history (geodetic_lla); NOT consumed by the "
            "6-DOF EOM (gravity is longitude-invariant), so it never changes a "
            "trajectory. None ⇒ geodetic_lla is omitted (no fabricated origin)."
        ),
        **audience("operator"),
    )
    # F-ENV-1 / J-R-ENV-3 — Earth-rotation apparent acceleration flags.
    # The C++ EOM already implements both effects behind default-false flags;
    # these fields are the Pydantic wire that makes the choice real for REST,
    # WS, and the GNC Live Lab settings gate. Coriolis is safe with the current
    # Somigliana path; centrifugal is intentionally guarded in app.py/presets.py
    # until a RunRequest gravity-model selector can choose J2/J2J3J4, because
    # Constant/Somigliana already include the effective centrifugal surface term.
    enable_coriolis_force: bool = Field(
        False,
        description=(
            "Enable Coriolis apparent acceleration in the 6-DOF EOM. Requires "
            "launch_latitude_deg so the launch-fixed NED frame is anchored "
            "explicitly. False = legacy inertial-NED approximation."
        ),
        **audience("operator"),
    )
    enable_centrifugal_force: bool = Field(
        False,
        description=(
            "Enable centrifugal apparent acceleration in the 6-DOF EOM. "
            "Direct use is rejected by /api/runs unless the run selects a "
            "non-effective gravity model (J2/J2J3J4) — which today means "
            "integration_frame='ecef' — to avoid double-counting with the "
            "effective Constant/Somigliana surface gravity."
        ),
        **audience("operator"),
    )
    # System/operator policy, never rocket-catalog physics. ECEF is the
    # authoritative default for every newly-authored run; current clients send
    # it explicitly.  A pre-ECEF wire request that omits this field is accepted
    # here and normalised to flat_ned by the shared run resolver before hashing
    # or physics construction.  This preserves old API compatibility without
    # changing the new-mission default or weakening explicit ECEF validation.
    integration_frame: IntegrationFrameId = Field(
        DEFAULT_INTEGRATION_FRAME,
        description=(
            "Earth model for trajectory integration (Stage 2.5 operator "
            "choice). Newly-authored runs explicitly select the system "
            "default 'ecef' (J2 gravity + Coriolis + centrifugal) and require "
            "a complete launch origin. A legacy wire request that omits/nulls "
            "this field retains its historical flat-NED meaning at the shared "
            "run resolver. Rocket catalogs may not author this policy."
        ),
        **audience("operator"),
    )

    @model_validator(mode="before")
    @classmethod
    def _resolve_null_integration_frame(cls, value: Any) -> Any:
        """Canonicalise explicit null to true omission.

        Pydantic's ``model_fields_set`` is the only lossless signal available
        to the execution resolver after FastAPI has parsed JSON. Removing the
        null key preserves that signal while the field value still receives
        the ECEF authoring default. Current clients send an explicit enum; only
        legacy omitted/null requests take the compatibility lane.
        """

        if isinstance(value, dict) and value.get("integration_frame", ...) is None:
            value = dict(value)
            value.pop("integration_frame", None)
        return value

    # The integration frame and its gravity law are separate operator
    # decisions: ECEF owns round-Earth propagation, while this selector chooses
    # the J2 field used inside that frame. It is system/run policy, never rocket
    # catalog physics. None is accepted only as an omission sentinel and is
    # normalized to the system default on ECEF; flat-NED has no round-Earth law.
    round_earth_gravity_model: Optional[
        Literal["firing_frame_j2", "wgs84_j2"]
    ] = Field(
        None,
        description=(
            "J2 gravity convention for ECEF trajectory integration. "
            "'firing_frame_j2' reproduces the validated source-deck firing-"
            "frame Earth law and automatically pairs it with the recovered "
            "firing-frame atmosphere-altitude conversion. It is the system "
            "default. 'wgs84_j2' selects both the WGS-84 ECEF J2 law and the "
            "canonical WGS-84 geodetic atmosphere-altitude conversion. Valid "
            "only with integration_frame='ecef'; "
            "rocket catalogs may not author this run policy."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _resolve_round_earth_gravity_policy(self) -> "RunRequest":
        if self.integration_frame == "ecef":
            if self.round_earth_gravity_model is None:
                self.round_earth_gravity_model = (
                    DEFAULT_ROUND_EARTH_GRAVITY_MODEL
                )
            return self
        if self.round_earth_gravity_model is not None:
            raise ValueError(
                "round_earth_gravity_model applies only when "
                "integration_frame='ecef'"
            )
        return self
    # R7.PAGE27 — Stage 2.6 Environment surface conditions. Forwarded from the
    # wizard's `draft.environment.{surface_temp_c, surface_pressure_hpa}` so the
    # operator's authored air reaches the 6-DOF run atmosphere (constant ΔT
    # hot/cold day + surface-pressure ratio scale the standard table). Pre-fix
    # these only fed the Page 2.9 solver hash, never any flight physics (F12
    # partial-runtime-reach gap — Rule #16/#31/#36). None ⇒ ISA identity
    # (bit-exact legacy, Rule #20). Bounds (Rule #32) keep the offset profile
    # well above absolute zero at every table row and the pressure positive;
    # presets._apply_surface_conditions re-asserts the floor (native-caller
    # defense for harnesses/tests that bypass this wire validation).
    surface_temperature_c: Optional[float] = Field(
        None, ge=-80.0, le=60.0,
        description=(
            "Stage 2.6 surface temperature (deg C). Applies a constant ΔT "
            "(value − 15 C ISA ref) hot/cold-day offset to the run atmosphere "
            "so a hot day thins the air (higher apogee). None = ISA 15 C "
            "(bit-exact)."
        ),
        **audience("operator"),
    )
    surface_pressure_hpa: Optional[float] = Field(
        None, ge=300.0, le=1100.0,
        description=(
            "Stage 2.6 surface pressure (hPa). Scales the run atmosphere "
            "pressure/density column by value / 1013.25 (ISA ref). None = ISA "
            "1013.25 hPa (bit-exact)."
        ),
        **audience("operator"),
    )
    # R7.PAGE27 follow-up — Stage 2.6 relative humidity (%). Humid air is
    # LIGHTER than dry air (water 18.0 g/mol < dry air 29.0 g/mol), so a higher
    # RH lowers the run atmosphere density by f_h = 1 − 0.378·e/P (Magnus
    # saturation vapour pressure e_s at the surface temperature). The effect is
    # small (≈1.6 % at 30 C / 100 % RH) but real; the US-Standard-1976 baseline
    # is DRY air, so None / 0 ⇒ f_h = 1 (bit-exact, Rule #20). Gated by the
    # Page 2.6 isa/custom toggle at the caller (None in ISA mode). Bounds are
    # the physical [0, 100] % RH range (Rule #32 / Rule #14 — mirror the Vue
    # clamp + the Pydantic SimulationScenarioDraft).
    humidity_pct: Optional[float] = Field(
        None, ge=0.0, le=100.0,
        description=(
            "Stage 2.6 relative humidity (%). Humid air is lighter ⇒ lowers "
            "the run atmosphere density by 1 − 0.378·e/P. None = dry ISA "
            "(bit-exact)."
        ),
        **audience("operator"),
    )
    # J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector. None ⇒ the
    # legacy 7-point ISA table (bit-exact, Rule #20 — the historical default).
    # A profile id (e.g. "midlat_avg_solaravg") reads the frozen, SHA-256-sealed
    # climatology CSV from web/public/data/atmosphere_profiles/ and feeds the
    # SAME AtmosphereModel the ISA path uses (D3 — no analytic MSIS port). The
    # surface conditions above still scale the chosen profile. The RunResponse
    # echoes atmosphere_provenance (model/F10.7/Ap/seal) so the operator never
    # mistakes MSIS output for ISA (Rule #36/#88). Bounded string (Rule #12):
    # the loader further rejects path traversal + verifies the seal (Rule #68).
    atmosphere_profile_id: Optional[str] = Field(
        None, max_length=128,
        description=(
            "Stage 2.6 empirical-atmosphere profile id (e.g. "
            "'midlat_avg_solaravg', 'isa_standard'). None = legacy 7-point ISA "
            "table (bit-exact). Reads a frozen sealed climatology CSV."
        ),
        **audience("operator"),
    )
    # J-ENV-MSIS (Tier-2 MC) — uniform fractional density bias applied to the
    # whole atmosphere column (ρ' = ρ·(1+frac)) inside the C++ AtmosphereModel.
    # 0.0 ⇒ bit-exact (Rule #20). Bounds keep the density multiplier physical
    # (positive): frac > −1 always yields a positive column; the wide ±0.5
    # envelope covers realistic climatology dispersion (Picone 2002 ±10 % up to
    # 100 km, worse above) plus a margin for Tier-2 worst-case sweeps.
    atmosphere_density_offset_frac: float = Field(
        0.0, ge=-0.5, le=0.5,
        description=(
            "Tier-2 MC uniform atmosphere density bias (fraction). 0.0 = "
            "bit-exact. ρ' = ρ·(1+frac) applied across the whole column."
        ),
        **audience("operator"),
    )

    # ---- R3.8.4 + R3.8.5 — Launch mode (Air / Ship / Ground) ------------
    # When ``launch_mode`` is None or ``mode == "ground"``, the server uses
    # the legacy flat ``launch_pitch_deg`` / ``launch_heading_deg`` /
    # ``initial_speed_m_s`` fields above (bit-exact with every pre-R3.8.4
    # run). When ``mode in {"air", "ship"}`` the server delegates to the
    # C++ ``compute_*_launch_initial_state`` family via the pybind exposure
    # in ``m13_py.sim.compute_air_launch_initial_state`` /
    # ``compute_ship_launch_initial_state``.
    #
    # @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
    launch_mode: Optional[LaunchModeSpec] = Field(
        None,
        description=(
            "Launch initial-condition discriminator. None ⇒ legacy "
            "ground-launch path using launch_pitch_deg + launch_heading_deg "
            "+ initial_speed_m_s. mode='air' ⇒ R3.8.4 carrier drop. "
            "mode='ship' ⇒ R3.8.5 vessel + canister eject."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_ground_launch_pitch(self) -> "RunRequest":
        mode = self.launch_mode.mode if self.launch_mode is not None else "ground"
        if mode == "ground" and self.launch_pitch_deg < 1.0:
            raise ValueError(
                "ground launch_pitch_deg must be in [1, 90] degrees; "
                "level/descending attitudes require launch_mode air or ship"
            )
        return self

    # ---- Track B (J-TB.5) — GNC backend selection -----------------------
    # When all four are None the endpoint runs legacy open-loop
    # (``sim.run()``) for backward compatibility with pre-Track-B clients.
    # When at least one is set, the endpoint instantiates a
    # :class:`ClosedLoopRunner` that drives Navigation→Guidance→Autopilot
    # →Allocator each tick. Unset fields default to passthrough/truth.
    # @req SR-CTL-TB-006
    navigation_backend: Optional[str] = Field(
        None, description="Navigation backend id (truth, ekf15, ukf15, ...).",
        **audience("operator"))
    guidance_backend: Optional[str] = Field(
        None, description="Guidance law id (passthrough, pn, apn, ...).",
        **audience("operator"))
    # J-GNC-FP (plan §5.1 + §12) — REMOVED field tombstone. The legacy Stage
    # 3.3 per-phase schedule {boost,coast,terminal: law_id} is no longer a run
    # path. Any non-null value (including {}) is rejected with a clear 422 —
    # NEVER silently converted to a program (that would hide the client's
    # error) and NEVER silently accepted (that would resurrect the parallel
    # decision path the plan removes). The field stays declared (not dropped)
    # so old clients get the canonical message instead of a generic
    # extra-field error.
    guidance_per_phase: Optional[Dict[str, str]] = Field(
        None,
        description=(
            "REMOVED (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §5.1). The legacy "
            "boost/coast/terminal per-phase schedule is gone; any non-null "
            "value is rejected with HTTP 422. Author an explicit "
            "`guidance_program` instead."
        ),
        deprecated=True,
        **audience("deprecated"),
    )
    guidance_program: Optional[List[GuidancePhaseSpec]] = Field(
        None,
        description=(
            "User-authored guidance program (J-GNC-PROGRAM): an ordered list of "
            "{law_id, guard, guard_value} segments forming a guidance state "
            "machine. Each segment runs until its `guard` fires on the live "
            "telemetry, then the sequencer advances. Built into a "
            "GuidanceProgramGuidance that DRIVES the flight (SR-MIS-012). This "
            "is the ONLY sequencing path (plan §3.1); `guidance_backend` is a "
            "single-law fallback used only when no program is present. At "
            f"most {_MAX_GUIDANCE_SEGMENTS} segments; the LAST segment's guard "
            "should be 'immediate' or 'manual' (it runs to end-of-flight)."
        ),
        **audience("operator"),
    )

    @field_validator("guidance_per_phase")
    @classmethod
    def _reject_removed_guidance_per_phase(
        cls, v: "Optional[Dict[str, str]]"
    ) -> "Optional[Dict[str, str]]":
        if v is not None:
            raise ValueError(
                "guidance_per_phase was removed. Use guidance_program with "
                "explicit segments and guards.")
        return v

    @field_validator("guidance_program")
    @classmethod
    def _check_guidance_program(
        cls, v: "Optional[List[GuidancePhaseSpec]]"
    ) -> "Optional[List[GuidancePhaseSpec]]":
        if v is None:
            return v
        if len(v) > _MAX_GUIDANCE_SEGMENTS:
            raise ValueError(
                f"guidance_program has {len(v)} segments "
                f"(max {_MAX_GUIDANCE_SEGMENTS}).")
        from .guidance_reference_contracts import validate_program_guard_structure

        validate_program_guard_structure(v)
        return v

    @model_validator(mode="after")
    def _check_guidance_handoff_domain_contracts(self) -> "RunRequest":
        if self.gnc_mode == "fused_reserve":
            return self
        from .guidance_reference_contracts import validate_program_handoff_contracts

        validate_program_handoff_contracts(self)
        return self

    @model_validator(mode="after")
    def _check_guidance_control_domain_contract(self) -> "RunRequest":
        """Fail before C++ when guidance cannot command the controller.

        The runtime adapter set is imported from the factory that actually
        composes those controllers.  Dynamic Inversion is intentionally not in
        that set: it requires an angular-acceleration command and must never be
        fed an attitude command by an implicit conversion.
        """
        if self.gnc_mode == "fused_reserve":
            return self
        from .gnc_factories import (
            ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS,
        )
        from .guidance_reference_contracts import (
            validate_run_guidance_control_contract,
        )

        control_id = self.control_backend
        validate_run_guidance_control_contract(
            self,
            runtime_uses_possible_contract=(
                control_id in ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS
                if control_id is not None
                else False
            ),
        )
        return self

    @model_validator(mode="after")
    def _check_scheduler_rates_match_dt(self) -> "RunRequest":
        rates = self.scheduler_rates
        if rates is None:
            return self
        tick_rate = 1.0 / float(self.dt)
        for name, rate in (
            ("nav_rate_hz", rates.nav_rate_hz),
            ("guidance_rate_hz", rates.guidance_rate_hz),
            ("control_rate_hz", rates.control_rate_hz),
        ):
            ratio = tick_rate / float(rate)
            if float(rate) > tick_rate + 1e-9 or abs(ratio - round(ratio)) > 1e-9:
                raise ValueError(
                    "scheduler_rates must divide the sim tick rate 1/dt; "
                    f"{name}={rate} Hz is incompatible with dt={self.dt}"
                )
        return self

    control_backend: Optional[str] = Field(
        None, description="Autopilot id (pid-cascade, lqr, three-loop, ...).",
        **audience("operator"))
    # J-FRG (Fused Reserve GNC, PLANS/FUSED_RESERVE_GNC/) — opt-in independent
    # MERGED guidance+control core cloning the legacy v4 Guidance()+PILOT idea.
    # "separated" (default) ⇒ the normal pluggable guidance + autopilot +
    # allocator path, byte-identical when omitted (Rule #20). "fused_reserve" ⇒
    # the FusedGnc core emits direct fin deflections and the runner bypasses the
    # separated autopilot + allocator. The primary path is UNTOUCHED when off.
    gnc_mode: Literal["separated", "fused_reserve"] = Field(
        "separated",
        description=(
            "GNC execution mode. 'separated' (default) = pluggable guidance + "
            "autopilot + allocator. 'fused_reserve' = the merged Fused Reserve "
            "GNC core (v4-clone, direct-fin). See PLANS/FUSED_RESERVE_GNC/."
        ),
        **audience("operator"))
    # J-FRG — Inline control overrides plus the active mission's adopted
    # tetac/psic/zm arrays. Control gains may override frg_gain_schedule, but
    # mission tables have no catalog fallback. Fused mode rejects None.
    frg_params: Optional[FrgParams] = Field(
        None,
        description=(
            "Inline Fused Reserve GNC parameters. Control tuning may override "
            "catalog gains; mission reference tables never fall back to the "
            "catalog."
        ),
        **audience("operator"),
    )
    guidance_reference_package: Optional[GuidanceReferencePackageBinding] = Field(
        None,
        description=(
            "Pinned mission-generated reference identity for fused GNC. The "
            "server verifies this artifact against the transmitted tetac, psic, "
            "and zm arrays before constructing the flight chain."
        ),
        **audience("operator"),
    )
    # J-CTRL-SDRE Phase 7 (Rule #8) — the intended FLIGHT target profile for
    # this control configuration. None ⇒ the Live-Lab sim runs on the server
    # (linux) profile, where the SDRE online SD-DARE re-solve (Path B) is
    # WCET-unbounded but acceptable. When a caller declares an `mcu` target,
    # the SDRE online solve is rejected with 422 (an MCU must fly the tabulated
    # Path A gain table produced by `tools/sdre_design.py`, never re-solve the
    # Riccati equation in the 1 kHz loop — Rule #26). Backward-compatible: every
    # pre-J-CTRL-SDRE caller omits it and behaves identically.
    target_profile: Optional[Literal["mcu", "linux", "accelerated"]] = Field(
        None,
        description=(
            "Intended flight board profile (mcu | linux | accelerated). None ⇒ "
            "server/linux Live-Lab sim. Gates SDRE online_solve on mcu (Rule #8)."
        ),
        **audience("expert"))
    allocation_backend: Optional[str] = Field(
        None, description="Actuator allocator id (fins, tvc, ...).",
        **audience("operator"))
    # J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection on the
    # run wire. Mirrors the persist-side ``AllocationConfig.faults`` (Rule
    # #14); ``useSimStore.runSim`` maps ``gnc.draft.allocation.faults`` →
    # this field. Consumer: ``app.py::_build_full_simulator_from_request``
    # → ``actuator_resolver.build_actuator_fault_config`` →
    # ``Simulator.set_actuator_fault_config``. None ⇒ Rule #20 byte-exact.
    actuator_faults: Optional[ActuatorFaultInjection] = Field(
        None,
        alias="actuatorFaults",
        description=(
            "Actuator fault injection scenarios (Rule #12 adversarial, "
            "Phase 2). Holder for servoStuck (B.1) today. Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``actuator_resolver.build_actuator_fault_config`` → "
            "``Simulator.set_actuator_fault_config`` + "
            "``py_glue/tests/test_actuator_fault_injection.py``."
        ),
        **audience("operator"))
    # J-FAULT.3.4 (Phase 3, taxonomy C.6) — Pogo longitudinal oscillation
    # permanent physics on the run wire. Standalone field (NOT under an
    # EngineFaultInjection holder) because Pogo is permanent flight_essential
    # physics, not a transient injector — sibling pattern of fin_loss (B.5
    # rides on ActuatorFaultInjection for UX grouping, but Pogo is engine-
    # adjacent so it lives on RunRequest directly until the J-FAULT.3.0
    # engine-fault foundation lands an EngineFaultInjection holder).
    # Consumer: ``_build_full_simulator_from_request`` →
    # ``pogo_resolver.apply_pogo_to_simulator`` → ``Simulator.set_pogo_event``
    # → ``PogoModel`` (queried by the per-tick thrust path in
    # ``compute_derivative``) + ``GncFaultInjectionPanel`` (Pogo Physics
    # group with permanent banner) + ``py_glue/tests/test_pogo_fault.py``.
    # None ⇒ Rule #20 byte-exact.
    pogo_fault: Optional[_FaultPogo] = Field(
        None,
        alias="pogoFault",
        description=(
            "Pogo longitudinal oscillation permanent physics (Rule #12 "
            "adversarial, Phase 3 sub-session C.6). PERMANENT structural-"
            "propulsion physics — flight_essential per Rule #6. Routed "
            "through ``Simulator.set_pogo_event`` (NOT ``ActuatorFault"
            "Config``). Consumer: ``_build_full_simulator_from_request`` → "
            "``pogo_resolver.apply_pogo_to_simulator`` → C++ "
            "``Simulator.set_pogo_event`` → ``PogoModel.thrust_multiplier()``"
            " applied to thrust_res.thrust each RK4 stage. Rule #34 "
            "approximation contract: ``decision_class: advisory_only`` "
            "until J-FAULT.3.4.WIDER-SWEEP wires CFD-coupled or Apollo-13 "
            "telemetry parity test — see ``APPROXIMATION_REGISTRY.yaml::"
            "pogo_oscillation_simple_sinusoid``."
        ),
        **audience("operator"))
    # J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — Recontact tracking
    # permanent physics on the run wire. Standalone field (NOT under any
    # SeparationFaultInjection holder — same separation-from-holder
    # pattern as ``pogo_fault``) because recontact tracking is permanent
    # flight_essential physics, not a transient injector. Sibling of
    # ``fin_loss`` (B.5 rides on ActuatorFaultInjection for UX grouping)
    # and ``pogo_fault`` (engine-adjacent, no holder); recontact is
    # separation-adjacent, no holder framework yet (the J-FAULT.5.x
    # sub-sessions land a SeparationFaultInjection holder for the
    # D.4-D.7 transient injectors — when that lands, this field can
    # migrate behind it). Consumer: ``_build_full_simulator_from_request``
    # → ``recontact_resolver.apply_recontact_to_simulator`` →
    # ``Simulator.set_recontact_tracking_event`` →
    # ``SeparatedBodyDynamics`` (queried by the per-tick step body for
    # CPA + recontact warning) + ``GncFaultInjectionPanel`` (Separation
    # Physics group with permanent amber banner) +
    # ``py_glue/tests/test_recontact_fault.py``. None ⇒ Rule #20 byte-
    # exact (Simulator never instantiates SeparatedBodyDynamics).
    recontact_fault: Optional[_FaultRecontactTracking] = Field(
        None,
        alias="recontactFault",
        description=(
            "Recontact tracking permanent physics (Rule #12 adversarial, "
            "Phase 4 sub-session D.1). PERMANENT post-separation physics "
            "— flight_essential per Rule #6. Routed through "
            "``Simulator.set_recontact_tracking_event`` (NOT "
            "``ActuatorFaultConfig`` or ``EngineFaultConfig``). Tracks "
            "the separated lower stage's ballistic trajectory + computes "
            "CPA (Closest Point of Approach) against the upper stage. "
            "Flags ``recontact_warning()`` when CPA drops below the "
            "operator-authored ``recontact_threshold_m``. Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``recontact_resolver.apply_recontact_to_simulator`` → C++ "
            "``Simulator.set_recontact_tracking_event`` → "
            "``SeparatedBodyDynamics.update()`` called each tick. Rule "
            "#34 approximation contract: ``decision_class: advisory_only`` "
            "until J-FAULT.4.1.WIDER-SWEEP wires 6-DOF parity (Falcon 9 "
            "grasshopper / Atlas-V SRB analysis) — see "
            "``APPROXIMATION_REGISTRY.yaml::"
            "recontact_tracking_ballistic_propagation``. Rule #41 "
            "quantity handoff: the Simulator auto-captures the current "
            "upper-stage world position + velocity at schedule time."
        ),
        **audience("operator"))
    # J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — Plume impingement
    # permanent physics on the run wire. Standalone field (NOT under any
    # SeparationFaultInjection holder — same separation-from-holder
    # pattern as ``pogo_fault`` + ``recontact_fault``) because plume
    # impingement is permanent flight_essential physics, not a transient
    # injector. Sibling of fin_loss + Pogo + recontact; separation-
    # adjacent (computes the upper-stage plume's thermal + pressure
    # load on the separated lower-stage booster). D.1 dependency: the
    # Simulator's step body reads ``recontact_tracker_->separated_body_
    # position_m()`` as the separated-body position when D.1 is wired;
    # otherwise a sentinel non-finite vector is passed and the plume
    # model's update short-circuits (Rule #12 NaN-safe) — the model
    # captures intent but produces no flux until D.1 is also armed.
    # Consumer: ``_build_full_simulator_from_request`` →
    # ``plume_resolver.apply_plume_to_simulator`` →
    # ``Simulator.set_plume_impingement_event`` →
    # ``PlumeImpingementModel`` (queried by the per-tick step body for
    # flux + pressure + cumulative heat + thermal limit breach +
    # plume force vector) + ``GncFaultInjectionPanel`` (Separation
    # Physics group, plume sub-section with permanent amber banner +
    # info badge calling out the D.1 dependency) +
    # ``py_glue/tests/test_plume_fault.py``. None ⇒ Rule #20 byte-
    # exact (Simulator never instantiates PlumeImpingementModel).
    plume_impingement_fault: Optional[_FaultPlumeImpingement] = Field(
        None,
        alias="plumeImpingementFault",
        description=(
            "Plume impingement permanent physics (Rule #12 adversarial, "
            "Phase 4 sub-session D.2). PERMANENT post-separation physics "
            "— flight_essential per Rule #6. Routed through "
            "``Simulator.set_plume_impingement_event`` (NOT "
            "``ActuatorFaultConfig`` or ``EngineFaultConfig``). Models "
            "the upper-stage exhaust plume's thermal flux + dynamic "
            "pressure on the separated lower-stage booster via a "
            "closed-form inverse-square law within an operator-authored "
            "cone half-angle. Integrates cumulative heat load + flags "
            "``thermal_limit_exceeded()`` when the instantaneous flux "
            "crosses the booster's declared thermal limit. Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``plume_resolver.apply_plume_to_simulator`` → C++ "
            "``Simulator.set_plume_impingement_event`` → "
            "``PlumeImpingementModel.update()`` called each tick AFTER "
            "the D.1 recontact tracker update. D.1 dependency: the "
            "plume model needs a separated-body position; the "
            "Simulator wires it from ``recontact_tracker_->"
            "separated_body_position_m()`` when D.1 is active, or a "
            "sentinel non-finite vector (which short-circuits the "
            "plume model's update, Rule #12 NaN-safe) when D.1 is "
            "NOT armed. Rule #34 approximation contract: "
            "``decision_class: advisory_only`` until J-FAULT.4.2."
            "WIDER-SWEEP wires Navier-Stokes CFD parity (Saturn V "
            "S-IC retro-rocket plume CFD) — see "
            "``APPROXIMATION_REGISTRY.yaml::"
            "plume_impingement_inverse_square_cone``. Rule #41 "
            "quantity handoff: the upper-stage ignition event "
            "(``t_ignition_s``) is the establisher; per-tick flux + "
            "pressure are the commanded quantities consumed by the "
            "separated body's thermal accumulator + structural FDIR."
        ),
        **audience("operator"))
    # J-FAULT.4.3 (Phase 4 sub-session D.3, 2026-06-07) — Tumble
    # dynamics permanent physics. Lives on RunRequest at the top
    # level (SAME pattern as ``pogo_fault`` + ``recontact_fault`` +
    # ``plume_impingement_fault``) because tumble dynamics are PERMANENT
    # post-separation flight_essential physics (CATEGORY: flight_
    # essential), NOT a transient injector. Sibling of fin_loss + Pogo
    # + recontact + plume; integrates rigid-body angular dynamics with
    # linear damping + Hamilton quaternion kinematics each tick after
    # onset. Consumer: ``_build_full_simulator_from_request`` →
    # ``tumble_resolver.apply_tumble_to_simulator`` → C++
    # ``Simulator.set_tumble_event`` → ``TumbleModel.update()``
    # called each tick AFTER the propulsion advance + sibling permanent
    # physics updates. UI: ``GncFaultInjectionPanel`` (Separation
    # Physics group, tumble dynamics sub-section). Tests:
    # ``py_glue/tests/test_tumble_fault.py``. None ⇒ Rule #20 byte-
    # exact (Simulator never instantiates TumbleModel).
    # J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — separation
    # fault injection. Bundles the 4 separation-event pathology
    # injectors (asymmetric / bolt_failure / fairing_failure /
    # drop_tank_failure). Distinct from the Phase 4 D.1-D.3 PERMANENT
    # physics events above (recontact + plume + tumble): D.4-D.7 are
    # transient design-only injectors that pathologise the existing
    # ``mass_model_->execute_separation`` event chain. Consumer:
    # ``_build_full_simulator_from_request`` → ``separation_resolver.
    # apply_separation_to_simulator`` → C++
    # ``Simulator.set_separation_fault_config`` (attaches a
    # ``SeparationFaultManager`` that hooks the separation event in
    # two places: BEFORE ``execute_separation`` for D.5/D.6/D.7
    # suppression, AFTER it succeeds for D.4 post-separation kick).
    # None ⇒ Rule #20 byte-exact (manager never instantiated).
    separation_fault: Optional[_FaultSeparation] = Field(
        None,
        alias="separationFault",
        description=(
            "Separation fault injection (Phase 5 D.4-D.7, 2026-06-07). "
            "Bundles 4 independent Optional injectors for the pyro-"
            "bolt + stage-separation pathology classes — each can be "
            "armed independently. Only meaningful for multi-stage "
            "vehicles. None ⇒ no manager attached (Rule #20 baseline)."
        ),
        **audience("operator"))
    tumble_fault: Optional[_FaultTumble] = Field(
        None,
        alias="tumbleFault",
        description=(
            "Tumble dynamics permanent physics (Rule #12 adversarial, "
            "Phase 4 sub-session D.3). PERMANENT post-separation "
            "physics — flight_essential per Rule #6. Routed through "
            "``Simulator.set_tumble_event`` (NOT ``ActuatorFaultConfig`` "
            "or ``EngineFaultConfig``). Integrates the residual body-"
            "frame angular dynamics of a separated stage after gimbal "
            "cutoff: linear damping ODE (``ω_dot = -damping·ω``) + "
            "Hamilton quaternion kinematics. Produces a decaying "
            "tumble envelope readable as ``angular_rate_rad_s`` + "
            "``orientation``. Consumer: ``_build_full_simulator_from_"
            "request`` → ``tumble_resolver.apply_tumble_to_simulator`` "
            "→ C++ ``Simulator.set_tumble_event`` → ``TumbleModel."
            "update()`` called each tick AFTER the propulsion advance. "
            "Rule #34 approximation contract: ``decision_class: "
            "advisory_only`` (linear damping + diagonal inertia "
            "assumption) until J-FAULT.4.3.WIDER-SWEEP adds full "
            "Euler's equations with cross-product inertia — see "
            "``APPROXIMATION_REGISTRY.yaml::tumble_dynamics_rigid_"
            "body_decay``. Rule #41 quantity handoff: separation "
            "event (``mass_model_->execute_separation``) → tumble "
            "onset (``t_start_s``) + ``initial_angular_rate_rad_s``."
        ),
        **audience("operator"))
    # J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C) — engine
    # fault injection on the run wire. Mirrors the persist-side
    # ``EngineFaultInjection`` (Rule #14); ``useSimStore.runSim`` maps
    # ``gnc.draft.engine_faults`` → this field. Consumer:
    # ``app.py::_build_full_simulator_from_request`` →
    # ``engine_resolver.build_engine_fault_config`` →
    # ``Simulator.set_engine_fault_config``. None ⇒ Rule #20 byte-exact.
    engine_faults: Optional[EngineFaultInjection] = Field(
        None,
        alias="engineFaults",
        description=(
            "Engine fault injection scenarios (Rule #12 adversarial, "
            "Phase 3 founding). Holder for flameout (C.1) today; "
            "thrust_anomaly / nozzle_burn_through / combustion_"
            "instability land in later sub-sessions. Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``engine_resolver.build_engine_fault_config`` → "
            "``Simulator.set_engine_fault_config`` + "
            "``py_glue/tests/test_engine_fault_injection.py``."
        ),
        **audience("operator"))

    # J-FAULT.9 (Phase 9, 2026-06-07) — FCS computer fault injection
    # (H.1 watchdog_timeout + H.2 math_nan + H.3 stack_overflow + H.4
    # wcet_violation; memory ECC removed 2026-06-19). Wizard surface:
    # ``gnc.draft.fcs_fault`` → this field. Consumer:
    # ``app.py::_build_full_simulator_from_request`` →
    # ``fcs_resolver.build_fcs_fault_config`` →
    # ``Simulator.set_fcs_fault_config``. None ⇒ Rule #20 byte-exact.
    fcs_fault: Optional[_FaultFcs] = Field(
        None,
        alias="fcsFault",
        description=(
            "FCS (Flight Control System) computer fault injection "
            "scenarios (Rule #12 adversarial, Phase 9 founding). "
            "Holder for 4 faults: H.1 watchdog_timeout (forced FCS "
            "reset) + H.2 math_nan (snapshot NaN poisoning) + H.3 "
            "stack_overflow (RTOS task kill) + H.4 wcet_violation "
            "(tick stretch). Memory ECC error was removed permanently "
            "2026-06-19 (host sim cannot model STM32H7 ECC). Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``fcs_resolver.build_fcs_fault_config`` → "
            "``Simulator.set_fcs_fault_config`` + "
            "``py_glue/tests/test_fcs_fault_injection.py``."
        ),
        **audience("operator"))

    # J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault injection
    # (F.1 can_bus_drop + F.2 uart_corruption + F.3 telemetry_loss +
    # F.4 gps_spoofing + F.5 gps_jamming). Wizard surface:
    # ``gnc.draft.comms_fault`` → this field. Consumer:
    # ``app.py::_build_full_simulator_from_request`` →
    # ``comms_resolver.build_comms_fault_config`` →
    # ``Simulator.set_comms_fault_config``. None ⇒ Rule #20 byte-exact.
    comms_fault: Optional[_FaultComms] = Field(
        None,
        alias="commsFault",
        description=(
            "Communications fault injection (Rule #12 adversarial, "
            "Phase 7). Holder for 5 faults: F.1 can_bus_drop + F.2 "
            "uart_corruption + F.3 telemetry_loss + F.4 gps_spoofing "
            "+ F.5 gps_jamming. Callsite wiring (CAN drivers + WS "
            "relay + nav GPS) is wider sweep (MOCK_DEBT::comms-* "
            "entries). Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``comms_resolver.build_comms_fault_config`` → "
            "``Simulator.set_comms_fault_config`` + "
            "``py_glue/tests/test_comms_fault_injection.py``."
        ),
        **audience("operator"))

    # J-FAULT.8 (Phase 8, 2026-06-07) — Power fault injection
    # (G.1 battery_sag + G.2 bus_undervoltage + G.3 power_surge).
    # Wizard surface: ``gnc.draft.power_fault`` → this field. Consumer:
    # ``app.py::_build_full_simulator_from_request`` →
    # ``power_resolver.build_power_fault_config`` →
    # ``Simulator.set_power_fault_config``. None ⇒ Rule #20 byte-exact.
    power_fault: Optional[_FaultPower] = Field(
        None,
        alias="powerFault",
        description=(
            "Power fault injection (Rule #12 adversarial, Phase 8). "
            "Holder for 3 faults: G.1 battery_sag (linear LiPo "
            "discharge, subsumes battery_cell_failure via cellsFailed) "
            "+ G.2 bus_undervoltage (force-to-brownout) + G.3 "
            "power_surge (transient capacitive spike). FCS brownout "
            "monitor wire is wider sweep (MOCK_DEBT::power-fault-fcs-"
            "brownout-wire-pending). Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``power_resolver.build_power_fault_config`` → "
            "``Simulator.set_power_fault_config`` + "
            "``py_glue/tests/test_power_fault_injection.py``."
        ),
        **audience("operator"))

    # J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault injection
    # (I.1 wind_gust + I.2 thermal_layer + I.3 emi_interference + I.4
    # solar_flare). Wizard surface: ``gnc.draft.environment_fault`` →
    # this field. Consumer: ``environment_resolver.build_environment_
    # fault_config`` → ``Simulator.set_environment_fault_config``.
    # None ⇒ Rule #20 byte-exact.
    environment_fault: Optional[_FaultEnvironment] = Field(
        None,
        alias="environmentFault",
        description=(
            "Environment fault injection (Rule #12 adversarial, "
            "Phase 10). Holder for 4 faults: I.1 wind_gust (additive "
            "NED-frame wind step at max-Q) + I.2 thermal_layer "
            "(density step at chosen altitude — atmospheric "
            "inversion model) + I.3 emi_interference (broadband "
            "noise floor on a chosen sensor channel) + I.4 "
            "solar_flare (sustained X-class storm event). Aero + "
            "atmo + sensor noise wire is wider sweep (MOCK_DEBT::"
            "env-fault-* — 6 entries). Consumer: "
            "``_build_full_simulator_from_request`` → "
            "``environment_resolver.build_environment_fault_config`` → "
            "``Simulator.set_environment_fault_config`` + "
            "``py_glue/tests/test_environment_fault_injection.py``."
        ),
        **audience("operator"))

    # J-R7.48 — Stage 2.1 mission type ("Defines the dynamics regime"). The
    # wizard forwards the operator's pick so the 6-DOF run can DERIVE a default
    # GNC chain for guided regimes (intercept / glide / cruise) when the
    # operator hasn't explicitly chosen GNC backends. A guided type WITH an
    # engagement target steers (PN homing → ThreeLoop → fins); ballistic /
    # data-collection (and any guided type without a target) stay open-loop,
    # bit-exact with the legacy path. Closes the Rule #16 F12 runtime-reach gap
    # where the dynamics-regime pick never reached the simulator. Explicit GNC
    # backends always win over the mission-type default (operator intent first).
    # @req SR-GUI-WIRE-001 Rule #16 Rule #18
    mission_type: Optional[MissionType] = Field(
        None,
        description=(
            "Stage 2.1 mission regime (ballistic / glide / cruise / intercept "
            "/ data-collection). When set and no explicit guidance/control/"
            "allocation backend is chosen, a guided regime with a target_pose "
            "derives a homing chain so the flight differs by regime. None ⇒ "
            "legacy open-loop default."
        ),
        **audience("operator"),
    )

    # ---- J-R7.1.2 — Per-backend tuning param overrides -------------------
    # Until R7.1.2 the four backend ids forwarded to the C++ factories
    # carried only the algorithm name; every numeric tuning knob (PN
    # gain, PID gains, LQR Q/R weights, EKF process/measurement noise,
    # sensor noise multipliers, allocation mixer ratios) was silently
    # dropped at the wizard ↔ engine boundary — the slider panels in
    # Stage 3 were UX theatre. These four optional payloads close that
    # gap. Each is None by default so a partially-tuned wizard run
    # falls back to C++ canonical defaults; sending None for all four
    # is bit-exact with every pre-R7.1.2 caller.
    #
    # @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
    #       SR-ALLOC-WIRE-PARAMS-001
    guidance_params: Optional[GuidanceParams] = Field(
        None,
        description=(
            "Optional tuning knobs (PN gain, accel cap, OPN N') forwarded "
            "to the guidance factory. None ⇒ C++ defaults."
        ),
        **audience("operator"),
    )
    control_params: Optional[ControlParams] = Field(
        None,
        description=(
            "Optional tuning knobs (PID gains, LQR Q/R diagonals) "
            "forwarded to the autopilot factory. None ⇒ C++ defaults."
        ),
        **audience("operator"),
    )
    gain_schedule_enabled: Optional[bool] = Field(
        None,
        description=(
            "Operator's Static⟷Schedule mode for the control backend. "
            "**Two runtime modes only** — the historical tri-state \"Auto\" "
            "is RETIRED (J-GNC-GAIN-SCHEDULING-MASTER Session 1, 2026-07-14). "
            "True = SCHEDULED: install the per-(Mach, altitude) schedule; "
            "missing/corrupt/kind-mismatch fails loud (HTTP 422, never silent "
            "static fallback). False = STATIC: fly the static baseline gains; "
            "any on-disk schedule is ignored. None = legacy-client compat "
            "adapter: resolves to STATIC unless the rocket's `gain_table.json` "
            "sidecar EXPLICITLY declares `runtime_default: schedule` (a "
            "per-rocket opt-in written only after a validated schedule "
            "regeneration; the plan removed the sidecar mass-migration on "
            "2026-07-15, so every catalog rocket resolves to STATIC via this "
            "adapter today). The retired \"install if a sidecar exists on "
            "disk\" behaviour is GONE — presence of the file is no longer a "
            "runtime decision. Use `RunRequest.runtime_gain_mode(...)` for "
            "the resolved two-value mode."
        ),
        **audience("operator"),
    )
    gain_schedule_artifact_id: Optional[str] = Field(
        None,
        description=(
            "Optional content-address pin for the operator-selected gain "
            "schedule (plan §10.1 Session 6, 2026-07-15). Format: "
            "``jpid-<32-hex>`` — the deterministic content address emitted "
            "by ``gain_artifact.content_address`` after ``commit_pid_cascade_"
            "bundle`` runs its §9.2 transaction. When set, the runtime "
            "install verifies that the on-disk manifest still resolves to "
            "the same identity (Rule #67 provenance + Rule #13 fail-loud). "
            "Any drift — regenerated schedule, hand-edited JSON that skipped "
            "the transaction, tampered ``gain_table.bin`` — fails the run "
            "with HTTP 422 instead of silently substituting a different "
            "table. Must be set together with ``gain_schedule_jpid_sha256`` "
            "or neither. Absent ⇒ existing pin-less install wire (unchanged "
            "back-compat)."
        ),
        **audience("operator"),
    )
    gain_schedule_jpid_sha256: Optional[str] = Field(
        None,
        description=(
            "Optional binary hash pin for the operator-selected gain "
            "schedule (plan §10.1 Session 6, 2026-07-15). Format: lowercase "
            "hex, exactly 64 chars — the SHA-256 of the packed JPID bytes "
            "recorded in ``gain_table_artifact.json::jpid_sha256`` when the "
            "artifact was committed. The runtime install rehashes the on-"
            "disk ``gain_table.bin`` and compares byte-exact: any drift "
            "(torn write, out-of-transaction edit, silent regeneration) "
            "fails the run with HTTP 422. Must be set together with "
            "``gain_schedule_artifact_id`` or neither. Absent ⇒ existing "
            "pin-less install wire (unchanged back-compat)."
        ),
        **audience("operator"),
    )
    navigation_params: Optional[NavigationParams] = Field(
        None,
        description=(
            "Optional tuning knobs (EKF Q/R diagonals, sensor noise "
            "multipliers) forwarded to the navigation factory. None ⇒ "
            "C++ defaults."
        ),
        **audience("operator"),
    )
    allocation_params: Optional[AllocationParams] = Field(
        None,
        description=(
            "Optional tuning knobs (blender q_low/q_high Pa thresholds) "
            "forwarded to the allocation factory. None ⇒ C++ defaults "
            "(q_low=100 Pa, q_high=1000 Pa)."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_navigation_chain_payload_matches_backend(self) -> "RunRequest":
        chain = (
            self.navigation_params.chain
            if self.navigation_params is not None
            else None
        )
        if self.navigation_backend == "chain" and chain is None:
            raise ValueError(
                "navigation_backend='chain' requires "
                "navigation_params.chain with at least one enabled stage"
            )
        if self.navigation_backend != "chain" and chain is not None:
            raise ValueError(
                "navigation_params.chain is valid only when "
                "navigation_backend='chain'"
            )
        return self

    @model_validator(mode="after")
    def _check_allocation_has_realizable_rcs_plant(self) -> "RunRequest":
        """RCSAllocator has one fixed ± pair per body axis (six commands).

        Accepting a missing or differently-sized plant model makes its emitted
        pulse vector either disappear or fail at the native boundary.  This is
        structural invalidity, not an optional sandbox approximation.
        """
        if self.allocation_backend not in {"rcs", "blended"}:
            return self
        # Missing plant backing is allowed only as an explicitly disclosed
        # sandbox experiment; the realization warning rejects it under strict
        # mode.  A supplied model with the wrong vector shape is structurally
        # invalid in every mode.
        if self.rcs_override is None:
            return self
        count = len(self.rcs_override.thrusters)
        if count != 6:
            raise ValueError(
                f"allocation_backend={self.allocation_backend!r} requires "
                f"exactly 6 RCS thrusters; received {count}"
            )
        return self

    @model_validator(mode="after")
    def _check_gnc_mode_has_single_runtime_authority(self) -> "RunRequest":
        """A fused run must not carry a second, inactive G/C/A stack."""
        if self.gnc_mode != "fused_reserve":
            return self

        separated_fields = (
            "guidance_backend",
            "guidance_per_phase",
            "guidance_program",
            "guidance_params",
            "control_backend",
            "control_params",
            "gain_schedule_enabled",
            "gain_schedule_artifact_id",
            "gain_schedule_jpid_sha256",
            "allocation_backend",
            "allocation_params",
        )
        conflicts = [
            name for name in separated_fields
            if getattr(self, name) is not None
        ]
        if conflicts:
            raise ValueError(
                "gnc_mode='fused_reserve' owns guidance, control, and "
                "direct-fin allocation; remove inactive separated-stack "
                "fields: " + ", ".join(conflicts)
            )
        return self

    # ---- J-R7.20.2 — Sensor suite reaches ClosedLoopRunner IMU path --------
    # Full Stage 3.1 SensorsConfig. When present on a closed-loop request, the
    # server resolves it to NoisyTruthConfig and passes it into the C++ runner,
    # which builds SimulatedImu + identity CalibratedImu and wires
    # NavigationBackend::set_imu().
    sensors: Optional[SensorsConfig] = Field(
        None,
        description=(
            "Optional Stage 3.1 sensor suite. Consumed by ClosedLoopRunner "
            "for SimulatedImu wiring when a closed-loop GNC backend is active."
        ),
        **audience("operator"),
    )

    # ---- R3.8.7 — Hypersonic / real-gas correction toggle ----------------
    # When ``True`` the simulator's aerodynamics model blends the
    # table-extrapolated CA with a modified-Newtonian estimate above
    # Mach 5 (Anderson §3.4 + R3.8.1 ``HighMachAero``). Below Mach 5 the
    # toggle has no effect — the cross-over is smooth (Mach 5 → Mach 7).
    # Default ``True`` is the J-HMA-AUTO safety policy: a run beyond its
    # catalog table ceiling must not silently edge-clamp. Catalogs materialize
    # this value explicitly so a no-edit fork cannot change it (Rule #117).
    #
    # The half-cone angle (degrees) governs the magnitude of the
    # Newtonian correction. 12° is a sensible default for tactical
    # missiles; sharper boost-glide noses use 8°, blunt re-entry shapes
    # 30+°.
    #
    # @req SR-AER-HMA-003
    enable_high_mach_corrections: bool = Field(
        DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
        description=(
            "Apply the modified-Newtonian + real-gas correction to the axial "
            "force coefficient above each rocket's aero-table Mach ceiling "
            "(R3.8.1 / R3.8.7). J-HMA-AUTO (root-cause fix) flipped the "
            "default to True so a vehicle flown past its table no longer "
            "silently edge-clamps the aero coefficients (which made forces "
            "diverge ∝ V² and produced fabricated apogee / max-Q). The "
            "correction is a no-op below the table ceiling, so in-table "
            "flight is unchanged. Set False to force the legacy edge-clamp "
            "behaviour (A/B comparison only)."
        ),
        **audience("operator"),
    )
    high_mach_cone_half_angle_deg: float = Field(
        12.0,
        ge=2.0,
        le=45.0,
        description=(
            "Equivalent Newtonian half-cone angle in degrees. Only "
            "consulted when enable_high_mach_corrections is true."
        ),
        **audience("operator"),
    )

    # ---- R3.8.8 — TPS ablation toggle ------------------------------------
    # When ``True`` the simulator attaches an ``AblationModel`` (R3.8.2)
    # that consumes the Sutton-Graves stagnation flux each tick, computes
    # mass loss + nose-tip recession + CG shift, and propagates the body-X
    # CG shift into the mass model so the next tick's moments respond. The
    # toggle is independent of HighMach corrections — both can be on
    # together for a realistic hypersonic re-entry profile.
    #
    # Below ~Mach 3 the Sutton-Graves flux is too low for carbon to
    # ablate, so this toggle is a no-op in the subsonic regime by
    # construction (no special-case needed).
    #
    # @req SR-AER-ABL-003
    enable_ablation: bool = Field(
        False,
        description=(
            "If true, attach a TPS AblationModel that integrates mass "
            "loss + nose recession + CG shift each tick (R3.8.2 / R3.8.8)."
        ),
        **audience("operator"),
    )
    ablation_material: Literal[
        "carbon-carbon", "pica", "silica-phenolic", "cork"
    ] = Field(
        "carbon-carbon",
        description=(
            "TPS material preset. carbon-carbon = sublimation (graphite, "
            "Q=2e7 J/kg), pica = charring above 870 K (Q=4.5e7), "
            "silica-phenolic = sublimation (Q=8e6, ρ=1600), cork = "
            "low-end sublimation (Q=4e6, ρ=250). Only consulted when "
            "enable_ablation is true."
        ),
        **audience("operator"),
    )
    tps_thickness_mm: float = Field(
        5.0,
        ge=1.0,
        le=50.0,
        description=(
            "Initial TPS thickness (millimetres). Used for the recession "
            "fraction-remaining readout — once recession exceeds this "
            "thickness the wizard surfaces a burn-through warning."
        ),
        **audience("operator"),
    )
    nose_radius_m: float = Field(
        0.05,
        # J-R7.11.14 — Rule #14 + Rule #32 bound-parity closure
        # (Finding #2 of the 2026-05-25 Page 1.8 deep inspection):
        # tightened from `gt=0.0` to `ge=0.001` (1 mm physical floor)
        # to match Page 1.8 `clampNoseRadius` lower bound and the
        # `vehicle-thermal-nose-radius` registry entry. Pre-fix a
        # direct curl/pybind caller could pass `nose_radius_m=1e-9`
        # and reach `simulator.cpp:51 (nose_radius_m <= 0.0)` half-
        # check which only rejects zero/negative — the Sutton-Graves
        # `K * sqrt(rho / R_n) * V^3` formula would have produced a
        # ~31 600× higher stagnation flux than the documented sharp-
        # tip case, silently saturating the AblationModel within ms.
        ge=0.001,
        le=1.0,
        description=(
            "Nose-tip radius for Sutton-Graves heat flux (m). Sharp "
            "noses (0.001 m = 1 mm sharp HGV tip) heat up more "
            "aggressively than blunt re-entry shapes (0.5 m Apollo-"
            "class). Default 0.05 m matches tactical missiles. Bounds "
            "mirror PHYSICAL_ENVELOPE::vehicle-thermal-nose-radius."
        ),
        **audience("operator"),
    )

    # ----- R3.8.9 — Stabilization mode + spin parameters ------------------
    # The stabilization mode picks which mechanism dominates the rocket's
    # attitude dynamics:
    #
    #   fin  — Aerodynamic fins (canard / tail). Default; the legacy path.
    #   spin — Gyroscopic + Magnus stabilisation (artillery shells,
    #          sounding rockets, kick stages). Activates the C++
    #          ``SpinStabilizationModel`` integration.
    #   tvc  — Thrust-vector control via gimbaled engine (FORWARD-DECLARED).
    #          No TVC physics are wired yet — a tvc run flies with the same
    #          fin-only authority as ``fin`` (no nozzle-deflection → moment).
    #   rcs  — Cold-gas reaction-control thrusters (exo-atmospheric / fine-
    #          pointing), forward-declared like ``tvc``: the ColdGasRcs model
    #          is not attached from this picker, so it also flies fin-only.
    #
    # Only ``spin`` consumes the spin-* parameters below + attaches a physics
    # model. ``tvc`` / ``rcs`` ignore them and produce trajectories IDENTICAL
    # to the legacy fin path — tracked in
    # MOCK_DEBT::tvc-rcs-stabilization-physics-gap; every tvc/rcs run emits a
    # ``rule-16-stabilization-physics-gap`` advisory (Rule #13/#16).
    #
    # @req SR-AER-SPIN-005
    stabilization_mode: Literal["fin", "spin", "tvc", "rcs"] = Field(
        "fin",
        description=(
            "Stabilization mechanism. Only 'spin' attaches the C++ "
            "SpinStabilizationModel; 'tvc' / 'rcs' are FORWARD-DECLARED hints "
            "with no gimbal/thruster physics wired yet, so they fly with the "
            "same fin-only authority as 'fin' (MOCK_DEBT::"
            "tvc-rcs-stabilization-physics-gap; a rule-16-stabilization-"
            "physics-gap advisory is emitted per run)."
        ),
        **audience("operator"),
    )
    initial_spin_rate_rad_s: float = Field(
        0.0,
        ge=0.0,
        le=3000.0,
        description=(
            "Initial roll-axis spin rate (rad/s). Typical artillery "
            "shells: 100–1500 rad/s (≈16–240 Hz). Only consumed when "
            "stabilization_mode == 'spin'."
        ),
        **audience("operator"),
    )
    spin_body_diameter_m: float = Field(
        0.127,
        gt=0.0,
        le=2.0,
        description=(
            "Body diameter (m) used by the Magnus + Sg formulas. "
            "127 mm matches a 5-inch artillery shell. Only consumed "
            "when stabilization_mode == 'spin'."
        ),
        **audience("operator"),
    )
    spin_magnus_coefficient: float = Field(
        0.30,
        ge=0.0,
        le=1.0,
        description=(
            "Magnus side-force coefficient C_Yp = C_Zp (per rad of "
            "spin-rate-times-D-over-V). Typical 0.1–0.5 for slender "
            "shells. Used for both body-Y and body-Z components in "
            "this simplified model."
        ),
        **audience("operator"),
    )
    spin_rolling_damping_coefficient: float = Field(
        -0.001,
        ge=-1.0,
        le=0.0,
        description=(
            "Rolling damping coefficient C_lp (negative = damping). "
            "Real shells: -0.001 to -0.005. Determines how quickly the "
            "spin rate decays through aerodynamic friction."
        ),
        **audience("operator"),
    )

    # Rule #18 closure — wizard-authored family for server-side
    # physics-compatibility validation. The wizard sends this from
    # `vehicle.draft.family` so the server can reject combinations like
    # `(family='cruise_missile', stabilization_mode='spin')` with a
    # 422 + `reason: physics_incompatible` instead of building a
    # broken simulator silently. Optional for backwards compat with
    # tests / direct catalog runs that have no wizard family — when
    # `None`, the physics-compatibility guard is skipped (legacy
    # bit-exact path).
    #
    # @req SR-AER-SPIN-005 Rule #18
    vehicle_family: Optional[str] = Field(
        None,
        max_length=64,
        description=(
            "Vehicle family from the wizard's Page 1.0 (e.g. "
            "'cruise_missile', 'artillery_rocket'). Drives server-"
            "side physics-compatibility validation against "
            "`stabilization_mode`. None ⇒ skip validation (legacy "
            "and direct-catalog callers)."
        ),
        **audience("operator"),
    )

    # ---- J-R7.31.23 — Rule #16 secondary closure (silent single-stage
    # downgrade) ----------------------------------------------------------
    # Wizard-authored mission class for server-side stages_override
    # mismatch detection. The Page 1.1 deep-inspection audit (2026-05-24)
    # discovered the F12 silent single-stage-downgrade hazard:
    #
    #   1. operator clones Qabthah1 (single-stage catalog)
    #   2. picks "Two-stage" on Page 1.1 → store appends a fresh stage
    #      with `SOLID_DEFAULTS` propulsion (5000 N / 240 s / 30 s)
    #   3. operator skips Page 1.3 and runs the sim
    #   4. `useSimStore.buildStagesOverride()` returns null because the
    #      unauthored fresh stage's SOLID_DEFAULTS triple fails
    #      `_extractStageOverride`'s "not authored" check
    #   5. wire payload: `stages_override=null` ⇒ server uses catalog
    #      preset (single-stage) ⇒ sim runs single-stage despite the
    #      operator declaring two-stage — SILENTLY
    #
    # With this field, the server detects the mismatch
    # (`mission_class in {two-stage, multi-stage}` AND `stages_override`
    # is null or undermatched) and emits a `rule-16-secondary` warning
    # via `_warnings.collect_mission_class_warnings`. Rule #34 sandbox
    # style — non-blocking; the run proceeds and the warning surfaces
    # in the Stage 4 banner with a "Go to Page 1.3" fix hint.
    #
    # None ⇒ skip the mismatch check (legacy + direct-catalog callers,
    # bit-exact pre-J-R7.31.23 behaviour).
    #
    # @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
    vehicle_mission_class: Optional[MissionClass] = Field(
        None,
        description=(
            "Mission class from the wizard's Page 1.1 (single-stage / "
            "two-stage / multi-stage). Drives server-side detection of "
            "the silent single-stage downgrade when stages_override is "
            "undermatched relative to the declared count. None ⇒ skip "
            "the mismatch check (legacy + direct-catalog callers)."
        ),
        **audience("operator"),
    )

    # ----- R3.x — Variable wind profile (last Rule #1 violation #1) ------
    # The wizard's launch-site form has long surfaced an altitude-vs-wind
    # editor (Page22LaunchSite.vue), but until R3.x the engine threw all
    # rows away and used only ``wind_ned`` (a single steady vector). The
    # field below carries the full profile to ``build_simulator``, which
    # interpolates onto the standard atmosphere altitude grid and seeds
    # the C++ ``AtmosphereModel`` wind table. ``None`` (or empty list)
    # keeps the legacy bit-exact path.
    #
    # The 0–60 km bound matches the standard atmosphere's useful range
    # (the simulator can fly higher, but wind is dominated by
    # ballistic-coast aerodynamics above ~50 km). The 0–150 m/s speed
    # bound is twice the strongest jet stream ever recorded — the
    # wizard surfaces 0–80 m/s, but tests need the headroom.
    #
    #
    # R7.PAGE27-WIND-MAXLEN — node-count cap (Rule #31 finding #3). The wizard's
    # "Add layer" button (Page27Environment.vue) was unbounded, so the wire
    # accepted an arbitrarily long profile. The C++ AtmosphereModel resamples
    # every authored node onto the fixed 7-point _STD_ALTITUDE_M grid
    # (presets._interpolate_wind_profile), so nodes beyond a detailed radiosonde
    # sounding add cost without resolution. 64 is generous headroom over the
    # ≈20-50 mandatory+significant levels of a real sounding; the Vue
    # WIND_MAX_LAYERS cap mirrors it so the operator never authors a profile the
    # wire rejects (Rule #14 + #13).
    #
    # @req SR-AER-WIND-001
    wind_profile: Optional[List[WindProfileNode]] = Field(
        None,
        max_length=64,
        description=(
            "Altitude-vs-wind table (≤ 64 nodes). Interpolated onto the "
            "atmosphere altitude grid; out-of-range altitudes clamp to the "
            "nearest node. None or empty list ⇒ legacy steady wind."
        ),
        **audience("operator"),
    )

    # ----- R3.x — G-load envelope evaluation -----------------------------
    # Page28Constraints.vue surfaces a "Max G-load" field; the engine
    # ignored it until R3.x. The simulator now records a qualification
    # violation when body-frame specific force exceeds this ceiling — matching how
    # engineers read payload data sheets (a 50 g IMU is rated for a
    # *steady* 50 g, not 50.001 g).
    #
    # ``0.0`` (default) disables the check ⇒ legacy bit-exact path.
    # The 200 g upper bound covers tactical-missile pulsed events;
    # commercial cameras are typically rated ≤ 5 g and military IMUs
    # ≤ 50 g.
    #
    # @req SR-CONS-GLOAD-001
    g_load_max: float = Field(
        0.0,
        ge=0.0,
        le=200.0,
        description=(
            "G-load envelope ceiling (multiples of g_earth). 0 disables. "
            "Strict-greater-than: 50 g spec ⇒ 50.0 OK, 50.001 violates."
        ),
        **audience("operator"),
    )

    # ---- Structural-envelope (max-Q) + geofence evaluation -----------------
    # Stage 2.7 authors a geofence + structural envelope. These fields feed
    # SimConfig so the simulator measures and reports strict breaches without
    # changing flight phase or stopping the trajectory. Each ``0.0`` disables
    # that evaluation limit. The
    # cross-track reference heading is derived server-side from
    # ``launch_heading_deg`` (no separate wire field).
    # @req SR-CONS-ENVELOPE-001
    max_q_pa: float = Field(
        0.0,
        ge=0.0,
        le=1.0e7,
        description=(
            "Dynamic-pressure ceiling q-bar (Pa). 0 disables. "
            "Strict-greater-than violation, mirrors g_load_max."
        ),
        **audience("operator"),
    )
    geofence_max_range_m: float = Field(
        0.0,
        ge=0.0,
        le=2.0e7,
        description=(
            "Geofence radial horizontal range from launch (m). 0 disables."
        ),
        **audience("operator"),
    )
    geofence_max_altitude_m: float = Field(
        0.0,
        ge=0.0,
        le=2.0e6,
        description="Geofence altitude ceiling above launch (m). 0 disables.",
        **audience("operator"),
    )
    geofence_lateral_bound_m: float = Field(
        0.0,
        ge=0.0,
        le=2.0e7,
        description=(
            "Geofence |cross-track| corridor half-width from the launch "
            "azimuth (m). 0 disables."
        ),
        **audience("operator"),
    )

    # ---- Wizard geometry override (Page 1.2 Frame) -------------------------
    # Closes Rule #16 gap: the wizard authors frame geometry (length,
    # diameter, wall thickness) on Page 1.2, but until this field the
    # sim used only the catalog preset's on-disk values. When non-null
    # the server replaces ``preset.L_ref``, ``preset.D_body``,
    # ``preset.S_ref``, and ``preset.wall_thickness_m`` before building
    # the aerodynamic, structural, and mass-properties models.
    #
    # @req SR-DSN-GEOMETRY-WIRE-001 Rule #16
    geometry_override: Optional["GeometryOverride"] = Field(
        None,
        description=(
            "Optional wizard-authored frame geometry. When provided, "
            "overrides the catalog preset's L_ref / D_body / S_ref / "
            "wall_thickness_m so the simulation honours Page 1.2 edits."
        ),
        **audience("operator"),
    )

    # ---- Wizard mass override (Page 1.6 single-stage) ----------------------
    # Closes Rule #16 gap: Page 1.6 authors rocket-level wet/dry mass,
    # CG, and inertia for single-stage drafts. Multi-stage rockets wire
    # per-stage mass via stages_override[].mass_properties (J-R7.11.4).
    # When non-null, replaces the catalog preset's mass scalars.
    # @req SR-DSN-MASS-WIRE-001 Rule #16
    mass_override: Optional["MassOverride"] = Field(
        None,
        description=(
            "Optional wizard-authored rocket-level mass (wet + dry anchors). "
            "For single-stage drafts; multi-stage uses stages_override."
        ),
        **audience("operator"),
    )

    # ---- Wizard wing override (Page 1.2 lifting surface) -------------------
    # WING_LIFTING_SURFACE_MODELING_PLAN.md — Page 1.2 authors an optional
    # fixed wing. A WingSetSpec replaces the catalog wing; WingRemovalSpec
    # explicitly removes it. None alone means inherit the catalog value.
    # @req SR-DSN-WING-WIRE-001
    wing_override: Optional[Union["WingSetSpec", "WingRemovalSpec"]] = Field(
        None,
        description=(
            "Wizard-authored fixed lifting-surface command. Geometry replaces "
            "the catalog wing; {remove: true} removes it; absent inherits it."
        ),
        **audience("operator"),
    )

    # ---- J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC) ----
    # The SIM actuator model (`core_cpp/dynamics/actuator.cpp`
    # ActuatorModel) is distinct from the real hardware servo selected in
    # Stage 6.0 Components: the model is the plant the autopilot is designed
    # against, the hardware is procurement (post-sim). Pre-J-ACT-MODEL the
    # sim model was hard-coded generic in `presets.py` (tau=0.025, +/-15deg,
    # 300 deg/s) regardless of the vehicle — a Rule #16 runtime-reach gap on
    # the physics side (rate/deflection limits shape the control response).
    # When non-null, replaces those constants with the operator-authored
    # GNC fin-servo model. None => generic default (bit-exact legacy).
    # The n_actuators count stays hard-clamped to 4 (see presets.py G4
    # honest scope) — this override controls servo DYNAMICS only.
    # @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16 Rule #1
    actuator_override: Optional["ActuatorOverride"] = Field(
        None,
        description=(
            "Optional wizard-authored simulation fin-servo model (Stage 3.5 "
            "GNC). When provided, the simulator's ActuatorModel uses these "
            "first-order dynamics (tau / deflection limits / rate limit) "
            "instead of the generic defaults. Distinct from the Stage 6.0 "
            "hardware servo pick (BOM)."
        ),
        **audience("operator"),
    )

    # ---- IMU calibration override ---------------------------------------
    # Stage 6 projects coefficients from configuration-bound real-HAL
    # evidence; the next /api/runs POST carries them here so the runner's
    # CalibratedImu wrapper applies them to every raw IMU read. None =>
    # CalibratedImu uses identity_accel() + identity_gyro() (bit-exact
    # baseline behaviour).
    #
    # Only takes effect when ``imu_config`` is also present (the runner
    # only constructs a CalibratedImu when the noisy-truth IMU model is
    # enabled).  See closed_loop_runner.cpp ctor.
    #
    # @req SR-CAL-IMU-WIRE-001 Rule #14 Rule #16
    calibration_override: Optional["CalibrationOverride"] = Field(
        None,
        description=(
            "Optional IMU calibration coefficients projected from durable "
            "Stage-6 real-HAL evidence. When present (and imu_config is also "
            "present), the runner's CalibratedImu applies these to every raw "
            "IMU read before the EKF sees it. None ⇒ identity calibration."
        ),
        **audience("operator"),
    )

    # ---- J-AER-OVR — Wizard CSV upload + CA multiplier ----
    # Closing the Page 1.7 vaporware where the "Custom CSV upload" + the
    # advanced "CA multiplier" field were UI-only. Both flow into
    # ``presets.build_simulator_with_aero_report`` and propagate to the
    # C++ ``AerodynamicsModel`` (override via direct grid construction,
    # ca_multiplier via the ``CA_multiplier`` constructor arg).
    #
    # Frame-material was removed entirely on 2026-05-12 (vaporware cleanup,
    # see ``shared/schemas/enums/vehicle.yaml``) — there is therefore no
    # corresponding RunRequest field.
    #
    # @req SR-AER-OVR-001 SR-AER-CAM-001
    aero_override: Optional[AeroOverrideSpec] = Field(
        None,
        description=(
            "Optional user-supplied aero coefficient grid. When None or "
            "absent, the server falls back to the catalog-derived "
            "aero_coeffs.csv (Tier 2) and finally to the analytical "
            "synthetic path (Tier 3). When provided, takes priority over "
            "both — the simulator uses this grid verbatim."
        ),
        **audience("operator"),
    )
    aero_table_overrides: Optional[List[AeroTableOverrideSpec]] = Field(
        None,
        max_length=5,
        description=(
            "Optional user-authored secondary aero CSV tables "
            "(damping, roll, CA-3D motor on/off, fin deflection). "
            "Malformed tables are rejected with 422; absent tables fall "
            "back to catalog/synthetic behavior."
        ),
        **audience("operator"),
    )
    aero_damping_units: Optional[Literal["per_radian", "per_degree"]] = Field(
        None,
        description=(
            "Unit basis for a user-authored damping_coeffs override. Must be "
            "present when the override is authored through Page 1.5; null "
            "keeps the selected catalog stage's declared/default units."
        ),
        **audience("operator"),
    )
    reference_diameter_m: Optional[float] = Field(
        None,
        gt=0.0,
        le=10.0,
        description=(
            "Rocket-level aerodynamic coefficient reference diameter in "
            "metres. This dimensions coefficient moments/damping and is "
            "independent of physical frame diameter. None preserves catalog "
            "authority; stages_override[].reference_diameter_m takes "
            "precedence for an explicitly-authored stage."
        ),
        **audience("operator"),
    )
    reference_area_m2: Optional[float] = Field(
        None,
        gt=0.0,
        le=100.0,
        description=(
            "Rocket-level aerodynamic coefficient reference area S_ref in "
            "square metres. None preserves catalog authority; an explicit "
            "per-stage value takes precedence."
        ),
        **audience("operator"),
    )
    ca_angle_policy: Optional[
        Literal["total_angle", "pitch_plane_alpha"]
    ] = Field(
        None,
        description=(
            "Rocket-level angle used to query CA tables. None preserves "
            "catalog authority; an explicitly-authored per-stage policy "
            "takes precedence for that stage."
        ),
        **audience("operator"),
    )
    ca_multiplier: float = Field(
        1.0,
        ge=0.1,
        le=10.0,
        description=(
            "User-supplied CA multiplier from the Page 1.7 advanced "
            "field. Compounds onto whichever aero path wins (override / "
            "catalog / synthetic). Defaults to 1.0 for bit-exact legacy "
            "behaviour. Bounds match the wizard input clamp."
        ),
        **audience("operator"),
    )
    sideslip_angle_policy: Optional[
        Literal["three_dimensional_velocity", "axial_yaw_plane"]
    ] = Field(
        None,
        description=(
            "Optional operator override for the aerodynamic sideslip beta "
            "reduction model. None preserves catalog authority. "
            "three_dimensional_velocity uses atan2(v,sqrt(u^2+w^2)); "
            "axial_yaw_plane uses atan2(v,u)."
        ),
        **audience("operator"),
    )
    # ── J-MC.15-PHASE16-K (2026-06-07) — CN + CM multipliers ───────────
    # OPTIONAL siblings of ca_multiplier. The C++ AeroConfig already
    # carries CN_multiplier + CM_multiplier (defaults 1.0 in
    # `core_cpp/include/jihad/dynamics/aerodynamics.hpp`); these new
    # RunRequest fields expose them to the wire so the operator can
    # author + the MC can disperse them. Compounds onto whichever
    # aero path wins (override / catalog / synthetic). Default 1.0 ⇒
    # bit-exact pre-J-MC.15-PHASE16-K baseline (Rule #20). Bounds
    # match ca_multiplier's [0.1, 10.0] envelope.
    #
    # The accompanying MC sigmas `cn_alpha_sigma_pct` + `cm_q_sigma_pct`
    # perturb these multipliers per-trial (±15% σ typical for CFD-vs-
    # wind-tunnel uncertainty). Together they close the Phase 16 K aero
    # uncertainty gap (12 dispersions enumerated in
    # `FAULT_INJECTION_MASTER_PLAN.md` Phase 16). The original Tier-1
    # pass wired CN + CM; the Tier-2 C++ fields and builder paths are now
    # closed by J-MC.AERO.TIER2.WIRE.
    cn_multiplier: float = Field(
        1.0,
        ge=0.1,
        le=10.0,
        description=(
            "User-supplied CN multiplier (normal force coefficient). "
            "Compounds onto whichever aero path wins. Default 1.0 ⇒ "
            "bit-exact baseline. Models real-world ±15% uncertainty in "
            "the CN_alpha curve (wind-tunnel vs CFD vs flight-test) plus "
            "the per-trial MC dispersion via `cn_alpha_sigma_pct`."
        ),
        **audience("operator"),
    )
    cm_multiplier: float = Field(
        1.0,
        ge=0.1,
        le=10.0,
        description=(
            "User-supplied CM multiplier (pitching-moment coefficient). "
            "Compounds onto whichever aero path wins. Default 1.0 ⇒ "
            "bit-exact baseline. Models pitch-stiffness uncertainty + "
            "the per-trial MC dispersion via `cm_q_sigma_pct`."
        ),
        **audience("operator"),
    )

    # ── J-MC.AERO.TIER2 (Phase 16 K Tier-2, 2026-06-07) — 10 new aero ──
    # multipliers wired to the C++ AerodynamicsConfig fields added by
    # the same session. Each defaults to its identity value (1.0 for
    # multipliers, 0.0 for the CP shift) ⇒ Rule #20 byte-exact baseline.
    # The matching MC sigmas (`cy_beta_sigma_pct`, `cl_p_sigma_pct`, ...)
    # in MCDispersions perturb these per-trial. Reach the C++ via the
    # `_make_aero` builder kwargs. Magnus takes its authoritative physical
    # path through SpinStabilizationModel; the other nine are consumed by
    # AerodynamicsModel (J-MC.AERO.TIER2.WIRE).
    cy_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description="CY (side-force) multiplier. Default 1.0 ⇒ bit-exact.",
        **audience("operator"),
    )
    clp_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description="Cl_p (roll-damping derivative) multiplier. Default 1.0 ⇒ bit-exact.",
        **audience("operator"),
    )
    cnr_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description="Cnr (yaw-damping derivative) multiplier. Default 1.0 ⇒ bit-exact.",
        **audience("operator"),
    )
    cn_delta_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description="CN_delta (fin normal control authority) multiplier.",
        **audience("operator"),
    )
    cm_delta_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description="CM_delta (fin pitch control authority) multiplier.",
        **audience("operator"),
    )
    cp_shift_m: float = Field(
        0.0, ge=-0.5, le=0.5,
        description=(
            "Longitudinal CP shift (m, additive offset on moment_reference_point). "
            "Default 0.0 ⇒ bit-exact. Models manufacturing CG/CP scatter."
        ),
        **audience("operator"),
    )
    magnus_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description=(
            "Magnus moment multiplier (spinning rockets). "
            "Consumed by jihad::dynamics::SpinStabilizationModel through "
            "SpinStabilizationSpec.magnus_multiplier; the similarly named "
            "AerodynamicsConfig slot is not the physical Magnus path."
        ),
        **audience("operator"),
    )
    base_drag_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description=(
            "Base drag multiplier (motor-off only — base drag dominates motor-off CA "
            "in tactical missiles per Pisacane & Moore §5.4.3). Default 1.0 ⇒ bit-exact."
        ),
        **audience("operator"),
    )
    compressibility_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description=(
            "Compressibility correction multiplier (Mach > 0.8 only — the CA table "
            "handles compressibility natively; this scales the correction). "
            "Default 1.0 ⇒ bit-exact."
        ),
        **audience("operator"),
    )
    fin_effectiveness_multiplier: float = Field(
        1.0, ge=0.1, le=10.0,
        description=(
            "Overall fin effectiveness multiplier (applied uniformly to all 4 fins "
            "+ per-fin drag). Models fin attachment + manufacturing variability."
        ),
        **audience("operator"),
    )

    # ---- J-R3.7.4 — Liquid / hybrid propulsion override -----------------
    # When ``None`` (the common case) the engine rebuilds the legacy
    # solid ``PropulsionModel`` from the preset's CSV thrust curve — bit-
    # exact with every pre-R3.7.4 caller. When populated, the server runs
    # the real C++ ``LiquidEngine`` / ``HybridEngine`` `.step()` loop
    # offline via :mod:`propulsion_factory`, harvests the resulting
    # thrust + mass-flow curve, and feeds it to ``PropulsionModel``. The
    # Simulator main loop is unchanged.
    #
    # @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
    propulsion_override: Optional[PropulsionOverride] = Field(
        None,
        description=(
            "Optional liquid / hybrid propulsion spec. When set, the "
            "simulator's solid thrust curve is replaced by a curve "
            "harvested from the real engine class. None ⇒ legacy "
            "solid path (bit-exact)."
        ),
        **audience("operator"),
    )

    # ---- J-ATH — speed-hold autothrottle (cruise Mach-hold) ------------
    autothrottle: Optional[AutothrottleParams] = Field(
        None,
        description=(
            "Optional speed-hold autothrottle. When set AND the active "
            "propulsion is air-breathing, the runner modulates the engine "
            "throttle each tick to hold target_mach. None ⇒ engine runs at "
            "the simulator default throttle (bit-exact legacy)."
        ),
        **audience("operator"),
    )

    # ---- J-R7.7.5.22 — Wizard-authored per-stage override --------------
    #
    # Closes the Rule #16 / F12 gap for **wizard-authored** multi-stage
    # rockets. Until this field, `/api/runs` accepted only `preset: str`
    # (a catalog id) — so a 2-stage rocket the operator built on Page 1.3
    # by hitting "Add stage" on a blank draft never reached the
    # simulator's multi-stage path; the server fell back to the catalog
    # single-stage default and ran with one stage.
    #
    # When `stages_override` is None (the common path), the server uses
    # `preset.stages` from disk verbatim — bit-exact with every
    # pre-J-R7.7.5.22 caller (catalog clones, single-stage rockets,
    # unaware test fixtures). When set, the server rebuilds
    # `preset.stages` from these entries via
    # `presets._apply_stage_overrides`, fills the inertia + CG fields
    # the wizard does not author yet with slender-cylinder heuristics,
    # and routes the rest of the pipeline (`_mass_properties`,
    # `_build_propulsion`, `FlightPhaseManager`, separation hook in
    # `Simulator::step`) unchanged.
    #
    # @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
    stages_override: Optional[List[StageOverrideSpec]] = Field(
        None,
        max_length=8,
        description=(
            "Wizard-authored per-stage override. When set, replaces the "
            "preset's catalog stages with operator-authored physics. "
            "None ⇒ legacy bit-exact path (catalog stages used)."
        ),
        **audience("operator"),
    )
    gnc_discrete_commands: Optional[GncDiscreteCommandsConfig] = Field(
        None,
        description=(
            "GNC-owned logical commands for each sequential stage boundary. "
            "Applied after Vehicle stage physics; never sourced from the "
            "rocket catalog or used as a hardware-channel binding."
        ),
        **audience("operator"),
    )
    stage_mass_semantics: Literal[
        "component_stack", "configuration_snapshots"
    ] = Field(
        "component_stack",
        description=(
            "Explicit meaning of stages_override records. Never inferred "
            "from their count."
        ),
        **audience("operator"),
    )

    # J-R3.6.6 — Seeker post-run analysis. Closes §1.1 row 11.
    #
    # Pre-R3.6.6: the wizard's Page 1.4 component picker exposed a
    # seeker slot (IR / RFActive / RFSemiActive / Optical /
    # Multispectral), but none of those choices reached `/api/runs`.
    # The C++ ``SeekerModel`` (R3.6.3, 26 GTests + 29 parity) ran in
    # zero production paths.
    #
    # Approach (analogous to J-R3.7.4 propulsion pre-bake): the host
    # ``Simulator`` is unchanged — when ``seeker_override`` is set, the
    # server walks the finished ``sim.history`` offline, calling
    # ``SeekerModel.measure`` once per snapshot and aggregating a
    # ``SeekerReport`` for the wizard. No live attach, no ABI break,
    # no DAL-A reviewer gate (Rule #2 untouched).
    #
    # ``target_pose`` is the single engagement-target source, consumed by
    # TWO independent paths:
    #   1. The closed-loop runner (J-R7.37.3): target-seeking guidance
    #      backends (PN / APN / optimal-PN / ...) build a ``TargetState``
    #      from it and home on it. Without it they idle in Standby and the
    #      vehicle flies ballistically (a `warn` surfaces this — Rule #13).
    #   2. The post-run seeker analyser (J-R3.6.6): mandatory when
    #      ``seeker_override`` is set; the analyser refuses to walk the
    #      trace otherwise (the seeker has nothing to lock onto).
    # ``target_pose=None`` ⇒ legacy bit-exact path (open-loop / Standby
    # guidance, ``RunResponse.seeker is None``).
    #
    # @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
    # @req SR-CTL-TB-001 SR-GUI-WIRE-001 Rule #13 Rule #16
    seeker_override: Optional["SeekerOverride"] = Field(
        None,
        **audience("operator"),
        description=(
            "Optional tactical-seeker spec. When set the post-run "
            "analyser walks sim.history and emits "
            "RunResponse.seeker = SeekerReport(...). When None the "
            "simulator runs identically to a pre-R3.6.6 caller."
        ),
    )
    target_pose: Optional["TargetPose"] = Field(
        None,
        description=(
            "Engagement target pose (NED launch frame). Consumed by BOTH "
            "(1) the closed-loop runner — target-seeking guidance backends "
            "(PN/APN/optimal-PN/...) build a TargetState from it and home on "
            "it; without it they idle in MissionMode::Standby — and (2) the "
            "post-run seeker analyser (required when seeker_override is set)."
        ),
        **audience("operator"),
    )
    target_geodetic: Optional[GeodeticTarget] = Field(
        None,
        description=(
            "Authoritative geographic engagement target. The server resolves "
            "its altitude datum and derives target_pose through the WGS84 "
            "geodesy SSOT. Mutually exclusive with a caller-supplied target_pose."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _separation_devices_require_a_following_stage(self) -> "RunRequest":
        stages = self.stages_override
        if self.stage_mass_semantics == "configuration_snapshots":
            if stages is None or len(stages) < 2:
                raise ValueError(
                    "configuration_snapshots requires at least two "
                    "stages_override records"
                )
            for index, (current, following) in enumerate(
                zip(stages, stages[1:])
            ):
                next_wet = (
                    following.mass_dry_kg
                    + following.mass_propellant_kg
                )
                if current.mass_dry_kg + 1e-9 < next_wet:
                    raise ValueError(
                        f"configuration snapshot {index + 1} dry mass "
                        f"({current.mass_dry_kg:g} kg) is smaller than "
                        f"snapshot {index + 2} wet mass ({next_wet:g} kg); "
                        "separation would increase vehicle mass"
                    )
        if stages is None:
            return self
        if len(stages) < 2 and any(s.separation_device is not None for s in stages):
            raise ValueError(
                "separation_device requires a multi-stage vehicle"
            )
        last_core_index: Optional[int] = None
        for index, stage in enumerate(stages):
            if stage.separation_mode != "parallel":
                last_core_index = index
                continue
            if self.stage_mass_semantics != "component_stack":
                raise ValueError(
                    "parallel strap-on records require component_stack "
                    "stage_mass_semantics"
                )
            if last_core_index is None:
                raise ValueError(
                    "a parallel strap-on must follow a non-parallel core "
                    "record"
                )
            if stage.mass_propellant_kg <= 0.0 or stage.burn_time_s <= 0.0:
                raise ValueError(
                    f"parallel strap-on {index + 1} must have positive "
                    "propellant mass and burn time"
                )
            if stage.ignition_delay_s not in (None, 0.0):
                raise ValueError(
                    f"parallel strap-on {index + 1} starts with its core; "
                    "ignition_delay_s must be 0 or omitted"
                )
            owner = stages[last_core_index]
            if owner.ignition_delay_s not in (None, 0.0):
                raise ValueError(
                    f"parallel strap-on {index + 1} requires owning core "
                    f"{last_core_index + 1} to have zero ignition delay; "
                    "the native mass cursor cannot represent a delayed or "
                    "overlapping owner clock"
                )
            if (
                stage.separation_trigger == "Burnout"
                and owner.separation_trigger == "Burnout"
                and stage.burn_time_s > owner.burn_time_s + 1e-9
            ):
                raise ValueError(
                    f"parallel strap-on {index + 1} would separate after "
                    f"its owning core {last_core_index + 1} burns out"
                )

        for index, stage in enumerate(stages):
            if stage.separation_device is None:
                continue
            if stage.separation_mode == "parallel":
                # The physical boundary is strap-on ↔ owning core, so a
                # trailing parallel record legitimately owns a device.
                continue
            has_following_core = any(
                following.separation_mode != "parallel"
                for following in stages[index + 1 :]
            )
            if not has_following_core:
                raise ValueError(
                    "separation_device is invalid without a following "
                    "sequential stage"
                )
        return self

    def _sealed_internal_launch_hae_override(self) -> Optional[float]:
        """Return an internal-only raw HAE authority, when a subtype has one.

        Public ``RunRequest`` never permits a caller to bypass the MSL/geoid
        invariant. A sealed internal subtype may override this method when it
        owns a separately typed provenance field whose value must become the
        actual ECEF launch origin after the ordinary public request has first
        been validated.
        """

        return None

    @model_validator(mode="after")
    def _resolve_geodetic_target(self) -> "RunRequest":
        """Resolve geographic run inputs once at the schema boundary.

        The browser is not a physics transform.  A geographic target crosses
        the wire unchanged and this validator derives the launch-frame NED pose
        through the same WGS84 implementation used by the engine.  MSL and HAE
        remain separate quantities: atmosphere uses MSL while ECEF/geodesy use
        HAE.  Missing geoid data therefore fails loudly instead of silently
        treating MSL as ellipsoidal height.
        """
        if self.target_geodetic is not None and self.target_pose is not None:
            raise ValueError(
                "target_geodetic and target_pose are mutually exclusive; send "
                "the authoritative geographic target only"
            )

        # A legacy request that omitted/null-ed ``integration_frame`` predates
        # the ECEF selector. It is accepted without a fabricated origin and is
        # normalised to explicit flat_ned by resolve_run_request before any
        # hash/snapshot/simulator construction. Explicit ECEF remains strict.
        legacy_omitted_frame = (
            self.integration_frame == DEFAULT_INTEGRATION_FRAME
            and "integration_frame" not in self.model_fields_set
        )
        requires_complete_origin = (
            (
                self.integration_frame == "ecef"
                and not legacy_omitted_frame
            )
            or self.target_geodetic is not None
        )
        has_complete_origin = (
            self.launch_latitude_deg is not None
            and self.launch_longitude_deg is not None
        )
        if requires_complete_origin and not has_complete_origin:
            raise ValueError(
                "round-earth/geodetic targeting requires both "
                "launch_latitude_deg and launch_longitude_deg"
            )
        # Whenever a complete geographic origin is present, resolve its HAE so
        # the geodetic history cannot label an MSL number as ellipsoidal height.
        if has_complete_origin:
            expected_launch_hae_m = _msl_to_hae_for_validation(
                self.launch_latitude_deg,
                self.launch_longitude_deg,
                self.launch_altitude_m,
            )
            if self.launch_altitude_hae_m is None:
                self.launch_altitude_hae_m = expected_launch_hae_m
            elif not math.isfinite(self.launch_altitude_hae_m):
                raise ValueError("launch_altitude_hae_m must be finite")
            elif abs(self.launch_altitude_hae_m - expected_launch_hae_m) > 1.0e-3:
                sealed_override = self._sealed_internal_launch_hae_override()
                if (
                    sealed_override is None
                    or not math.isfinite(sealed_override)
                    or abs(self.launch_altitude_hae_m - sealed_override) > 1.0e-3
                ):
                    raise ValueError(
                        "launch_altitude_hae_m disagrees with launch_altitude_m "
                        "and the configured geoid model"
                    )

        geo = self.target_geodetic
        if geo is None:
            return self

        if geo.altitude_reference == "hae":
            target_hae_m = geo.altitude_m
        else:
            target_hae_m = _msl_to_hae_for_validation(
                geo.lat_deg, geo.lon_deg, geo.altitude_m
            )
        if (
            geo.resolved_altitude_hae_m is not None
            and abs(geo.resolved_altitude_hae_m - target_hae_m) > 1.0e-3
        ):
            raise ValueError(
                "target_geodetic.resolved_altitude_hae_m disagrees with the "
                "declared altitude datum"
            )
        if not math.isfinite(target_hae_m):
            raise ValueError("target_geodetic resolved HAE must be finite")
        if (
            self.integration_frame == "ecef"
            and geo.is_ground_surface
            and geo.moving
        ):
            raise ValueError(
                "moving ground/ship targets in ECEF require a terrain-following "
                "geodetic target model; constant launch-NED motion is rejected "
                "rather than silently leaving the surface"
            )

        from . import geodesy

        position_ned = geodesy.geodetic_to_ned(
            geo.lat_deg,
            geo.lon_deg,
            target_hae_m,
            self.launch_latitude_deg,
            self.launch_longitude_deg,
            self.launch_altitude_hae_m,
        )
        any_motion = any(abs(v) > 0.0 for v in (
            *geo.velocity_ned,
            *geo.acceleration_ned,
        ))
        self.target_pose = TargetPose(
            position_ned=list(position_ned),
            velocity_ned=list(geo.velocity_ned),
            acceleration_ned=list(geo.acceleration_ned),
            moving=bool(geo.moving or any_motion),
            maneuver_kind=geo.maneuver_kind,
            maneuver_freq_rad_s=geo.maneuver_freq_rad_s,
        )
        self.target_geodetic = geo.model_copy(
            update={"resolved_altitude_hae_m": float(target_hae_m)}
        )
        return self

    @model_validator(mode="after")
    def _validate_gnc_design_case(self) -> "RunRequest":
        """Bind design provenance to the exact plant inputs, fail-loud.

        A design-case object is not allowed to be a decorative label.  It must
        describe the same values the simulator will consume.  Fault injection
        remains a separate axis: composing it with a design case changes the
        purpose to ``gnc_robustness`` instead of silently calling the result a
        nominal design run.
        """
        # Use the same concrete-child iterator as the run report.  Holder
        # objects with all-null children are persisted by the UI and are not
        # armed faults; testing only ``holder is not None`` made a fully
        # disarmed nominal run fail with a false robustness-provenance 422.
        from .fault_reporting import has_armed_faults

        has_faults = has_armed_faults(self)
        design = self.design_case
        if design is None:
            if has_faults:
                if "run_purpose" in self.model_fields_set:
                    raise ValueError(
                        "fault injection requires run_purpose='gnc_robustness' "
                        "and a design_case bound to the effective plant inputs"
                    )
                # Backward-compatible API clients historically omitted both
                # provenance fields.  Classify those runs server-side rather
                # than leaving a sensor/fault run mislabeled as nominal.
                self.run_purpose = "gnc_robustness"
                self.design_case = GncDesignCase(
                    case_id="fault-injection-api",
                    label="Fault injection API run",
                    launch_pitch_deg=self.launch_pitch_deg,
                )
                return self
            if self.run_purpose != "mission_simulation":
                raise ValueError(
                    "run_purpose requires design_case for GNC design/campaign/robustness runs"
                )
            return self
        if self.run_purpose == "mission_simulation":
            if has_faults and "run_purpose" not in self.model_fields_set:
                self.run_purpose = "gnc_robustness"
            else:
                raise ValueError("design_case is forbidden when run_purpose='mission_simulation'")
        if design.campaign_id is not None and self.run_purpose not in (
            "gnc_campaign",
            "gnc_robustness",
        ):
            raise ValueError("design_case.campaign_id requires a campaign or robustness purpose")

        def _same(actual: Optional[float], expected: float, name: str) -> None:
            if actual is None or not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1.0e-9):
                raise ValueError(
                    f"design_case.{name} must match effective RunRequest.{name}"
                )

        if design.launch_pitch_deg is not None:
            _same(self.launch_pitch_deg, design.launch_pitch_deg, "launch_pitch_deg")
        if design.launch_heading_deg is not None:
            _same(self.launch_heading_deg, design.launch_heading_deg, "launch_heading_deg")
        if design.launch_altitude_m is not None:
            _same(self.launch_altitude_m, design.launch_altitude_m, "launch_altitude_m")
        if design.target_position_ned is not None:
            if self.target_pose is None:
                raise ValueError(
                    "design_case.target_position_ned requires effective RunRequest.target_pose"
                )
            for index, expected in enumerate(design.target_position_ned):
                _same(
                    self.target_pose.position_ned[index],
                    expected,
                    f"target_position_ned[{index}]",
                )
        if design.wind_ned is not None:
            if self.wind_ned is None:
                raise ValueError("design_case.wind_ned requires effective RunRequest.wind_ned")
            for index, expected in enumerate(design.wind_ned):
                _same(self.wind_ned[index], expected, f"wind_ned[{index}]")

        if has_faults and self.run_purpose != "gnc_robustness":
            raise ValueError(
                "a design case combined with fault injection must use "
                "run_purpose='gnc_robustness'"
            )
        if not has_faults and self.run_purpose == "gnc_robustness":
            raise ValueError("run_purpose='gnc_robustness' requires an active fault")
        return self

    # MAJOR-4 (Zarchan Ch.3) — intercept-accuracy acceptance threshold.
    # The success radius (m): the achieved closest-approach miss is a PASS
    # when miss <= success_radius_m. Forwarded from the mission success
    # criteria (Stage 2.8 Success). None ⇒ no hit/miss gate is
    # evaluated (the raw miss is still reported via RunResponse.miss).
    success_radius_m: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Intercept-accuracy acceptance threshold (m). When set and the "
            "engagement reaches a closest approach, RunResponse.miss.hit = "
            "(miss_distance_m <= success_radius_m). None ⇒ no gate (miss "
            "still reported)."
        ),
        **audience("operator"),
    )
    # J-R7.MISSION-TARGET-SIM-REACH — physical-footprint hit gate. Stage 2.5's
    # stationary "Target radius" (target.radius_m) is the target's PHYSICAL size
    # (distinct from the accuracy CEP in success_radius_m). When set,
    # RunResponse.miss.physical_hit = (achieved miss <= target_radius_m). None ⇒
    # no physical-hit gate (bit-exact legacy — the miss is still reported).
    # Zero is also a legacy wire sentinel for "no measurable footprint" and
    # is normalized to None by the run result, matching the runner boundary.
    target_radius_m: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Physical-footprint acceptance threshold (m). When set, "
            "RunResponse.miss.physical_hit = (achieved miss <= target_radius_m). "
            "Distinct from success_radius_m (the accuracy/CEP gate). None or "
            "0 ⇒ no physical-hit gate."
        ),
        **audience("operator"),
    )
    # J-R7.MISSION-TARGET-SIM-REACH — time-on-target acceptance gate. Forwarded
    # from the mission success criteria as Stage 2.8 timeOfFlight_s (precedence)
    # else the Stage 2.5 stationary target tot_s — a single value that resolves
    # the Rule #15 tot_s↔Stage-2.9 duplicate. When set, RunResponse.miss.tof_met
    # = (achieved ToF <= success_tof_s). None ⇒ no ToF gate (bit-exact legacy).
    success_tof_s: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Time-on-target acceptance threshold (s). When set, "
            "RunResponse.miss.tof_met = (achieved ToF <= success_tof_s). The "
            "achieved ToF is the intercept CPA time or the ballistic impact "
            "time. None ⇒ no ToF gate."
        ),
        **audience("operator"),
    )

    # R7.PAGE29-REACH (Rule #16 F12 closure) — Stage 2.8 success criterion:
    # minimum terminal (impact / end-of-run) speed. When set, the server
    # reports RunResponse.success.terminal_velocity_met = (achieved terminal
    # speed >= min_terminal_velocity_mps). The achieved speed is ‖vel_ned‖ at
    # the final simulated state (ground impact or end of run) — a real backend
    # value, never fabricated. None / 0 ⇒ no gate (bit-exact legacy, Rule #36).
    # Mirrors success_radius_m / success_tof_s as an informational acceptance
    # KPI: it surfaces a pass/fail flag but does NOT change the run or its
    # signable verdict status.
    min_terminal_velocity_mps: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Minimum terminal (impact / end-of-run) speed acceptance "
            "threshold (m/s). When set, RunResponse.success.terminal_velocity_"
            "met = (‖vel_ned‖ at the final state >= this). None ⇒ no gate."
        ),
        **audience("operator"),
    )

    # J-R3.6.7 — Cold-gas RCS attach. Closes §1.1 row 12.
    #
    # When set, the server constructs a real C++ ``ColdGasRcsModel``
    # from the supplied thruster array + tank config and attaches it
    # to the Simulator via ``attach_rcs_model``. Every simulator tick
    # then calls the model with the active per-thruster firing pulses
    # (latched via the ClosedLoopRunner forwarding ``ActuatorCmd.
    # rcs_pulses``, or directly via ``set_rcs_command`` in unit
    # tests) and aggregates the resulting body-frame force + moment
    # into the rigid-body dynamics.
    #
    # Unlike ``propulsion_override`` (pre-bake) and ``seeker_override``
    # (post-run analysis), RCS is **live-attached** because its forces
    # change the trajectory in real time — a tail-thruster firing
    # rotates the rocket on the next tick.
    #
    # None ⇒ legacy bit-exact path (no RCS forces, no propellant
    # depletion, ``RunResponse.rcs`` stays None and the wizard hides
    # the panel).
    #
    # @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
    rcs_override: Optional["RcsOverride"] = Field(
        None,
        description=(
            "Optional cold-gas RCS spec. When set, the simulator runs "
            "the real C++ ColdGasRcsModel live alongside aero + "
            "propulsion, depletes the tank, and surfaces firing counts "
            "+ impulse + pressure ratio in RunResponse.rcs. When None "
            "the simulator runs identically to a pre-R3.6.7 caller."
        ),
        **audience("operator"),
    )

    # J-R7.34.5 — Sandbox Mode opt-in strict-physics gate.
    #
    # Default (False): Rule #18 (vehicle-controller compatibility) +
    # Rule #32 (physical envelope) violations of severity 'warn' or
    # 'error' are returned in `response.warnings[]` and the run
    # proceeds. The operator sees the physical consequence in Stage 4
    # rather than being blocked at submit.
    #
    # True (opt-in, cert pipeline): violations of severity='error' are
    # escalated to HTTP 422 with `detail.reason='strict_physics_check_failed'`.
    # `warn`/`info` warnings still ship in the response (they never
    # become 422 — only `error` warnings can block, and only under
    # strict mode). This reproduces the pre-J-R7.34 reject-on-incompat
    # behaviour required for certification workflows.
    #
    # Backward compat: omitting this field defaults to False, so a
    # pre-J-R7.34 client that previously got 422 on a Rule #18
    # violation now gets 200 + a populated `warnings[]`. The client's
    # ignore-unknown-fields behaviour means the extra field is silently
    # dropped if unread.
    #
    # @req SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #32
    strict_physics_check: bool = Field(
        False,
        description=(
            "If true, Rule #18 (vehicle-controller compatibility) + "
            "Rule #32 (physical envelope) violations of severity 'error' "
            "return HTTP 422. If false (default), all violations ship in "
            "response.warnings[] and the run proceeds. Set true for "
            "certification/production pipelines."
        ),
        **audience("operator"),
    )

    # MAJOR-A (Zarchan Ch.3 Fig 3.1) — realistic homing-loop seeker LOS-rate
    # noise. When set, proportional-navigation-family guidance backends consume
    # a noisy, two-state fading-memory filtered measured LOS rate (Zarchan Ch.7,
    # NOT a finite difference — J-R7.CH7.1) instead of the ideal geometric rate
    # computed from truth. Requires target_pose (the
    # engagement geometry the seeker measures). None ⇒ ideal geometric LOS
    # (bit-exact legacy path). @req SR-SIM-SEEKER-LOS-001 Rule #16
    seeker_los_noise: Optional["SeekerLosNoise"] = Field(
        None,
        description=(
            "Optional realistic seeker LOS-rate noise (Zarchan Ch.3 homing "
            "loop). When set, the closed-loop runner feeds proportional "
            "navigation a noisy + filtered measured LOS rate instead of the "
            "ideal geometric rate. Requires target_pose. None ⇒ ideal LOS "
            "(legacy)."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _seeker_requires_target(self) -> "RunRequest":
        """The seeker analyser + LOS-noise model both need a target."""
        if self.seeker_override is not None and self.target_pose is None:
            raise ValueError(
                "target_pose must be supplied when seeker_override is set"
            )
        if self.seeker_los_noise is not None and self.target_pose is None:
            raise ValueError(
                "target_pose must be supplied when seeker_los_noise is set"
            )
        return self

    @model_validator(mode="after")
    def _aero_table_override_kinds_unique(self) -> "RunRequest":
        seen: set[str] = set()
        for table in self.aero_table_overrides or []:
            if table.kind in seen:
                raise ValueError(
                    f"aero_table_overrides contains duplicate kind {table.kind!r}"
                )
            seen.add(table.kind)
        has_damping_override = "damping_coeffs" in seen
        if has_damping_override and self.aero_damping_units is None:
            raise ValueError(
                "aero_damping_units is required when a damping_coeffs "
                "override is supplied; refusing to guess whether the "
                "derivatives are per_radian or per_degree"
            )
        if self.aero_damping_units is not None and not has_damping_override:
            raise ValueError(
                "aero_damping_units may only be supplied with a "
                "damping_coeffs override; catalog tables retain their "
                "catalog-declared/default unit basis"
            )
        return self

    @model_validator(mode="after")
    def _reject_non_finite_inputs(self) -> "RunRequest":
        """Rule #12 — reject NaN/Inf in the run-critical numeric inputs with a
        clean 422 at the API boundary, instead of letting them propagate into the
        launch quaternion / 6-DOF state and surface as a 500 (DegenerateQuaternion
        or response-serialisation ValueError). Pydantic's gt/le bounds do NOT
        reject NaN (``nan > 0`` is False but Pydantic admits it), so this explicit
        finiteness gate is required. Runs BEFORE the launch-aim resolver so a NaN
        target never reaches ``atan2``. @req Rule #12 Rule #13
        """
        def _check(value: Optional[float], name: str) -> None:
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be finite (got {value!r})")

        for name in ("dt", "duration", "history_min_dt", "launch_pitch_deg",
                     "launch_heading_deg", "initial_speed_m_s", "launch_altitude_m",
                     "launch_latitude_deg", "success_radius_m"):
            _check(getattr(self, name, None), name)
        if self.wind_ned is not None:
            for i, v in enumerate(self.wind_ned):
                _check(v, f"wind_ned[{i}]")
        if self.target_pose is not None:
            for fld in ("position_ned", "velocity_ned", "acceleration_ned"):
                vec = getattr(self.target_pose, fld, None)
                if vec is not None:
                    for i, v in enumerate(vec):
                        _check(v, f"target_pose.{fld}[{i}]")
        return self

    @model_validator(mode="after")
    def _sdre_online_solve_requires_capable_profile(self) -> "RunRequest":
        """Rule #8 — reject an SDRE online SD-DARE re-solve targeting an `mcu`.

        The online path (Path B) re-solves the discrete Riccati equation at the
        current operating point every few ticks; even with a bounded Kleinman
        cap the fixed-size 6×6 solve + 3×3 inverse is NOT WCET-provable on a
        Cortex-M-class MCU (Rule #26). An `mcu` flight target must consume the
        tabulated Path A gain table (`tools/sdre_design.py` → `load_from_table`)
        instead. `target_profile` is None for the server Live-Lab sim (linux),
        so this gate is inert there; it only fires when a caller explicitly
        declares an `mcu` flight target alongside `sdre_online_solve=True`.

        @req SR-CTL-SDRE-006 Rule #8 Rule #26
        """
        if (self.target_profile == "mcu"
                and (self.control_backend or "").lower() == "sdre"
                and self.control_params is not None
                and self.control_params.sdre_online_solve is True):
            raise ValueError(
                "SDRE online_solve (Path B) is not WCET-bounded on the 'mcu' "
                "profile (Rule #8/#26); an mcu flight target must use the "
                "tabulated Path A gain table (tools/sdre_design.py). Set "
                "sdre_online_solve=false or target a linux/accelerated profile."
            )
        return self

    @model_validator(mode="after")
    def _validate_gain_schedule_pin_pair(self) -> "RunRequest":
        """J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A (plan §10.1) —
        enforce identity+hash pin as one indivisible pair with strict format.

        The pin is a single semantic object: ``artifact_id`` names WHICH
        schedule the operator selected, ``jpid_sha256`` proves the binary
        did not drift since selection. Accepting one without the other
        would allow half-pinned runs where the identity looks bound but
        the bytes are unchecked (or vice versa) — a Rule #67 provenance
        gap that this whole session closes. Format rules:

        * ``artifact_id`` — ``jpid-`` followed by exactly 32 lowercase-hex
          chars (matches :func:`gain_artifact.content_address`, which
          truncates the semantic SHA-256 to 128 bits).
        * ``jpid_sha256`` — exactly 64 lowercase-hex chars (full SHA-256
          of the packed JPID bytes).

        Adversarial hardening (Rule #12): the check runs at construction,
        so a hand-crafted request with ``artifact_id="../etc/passwd"`` or
        ``jpid_sha256="deadbeef"`` (short/uppercase) is rejected at HTTP
        422 before ANY file-system lookup. The regex uses ``fullmatch``
        (no partial match) and rejects Unicode digits/whitespace.
        """
        aid = self.gain_schedule_artifact_id
        sha = self.gain_schedule_jpid_sha256
        if (aid is None) != (sha is None):
            raise ValueError(
                "gain_schedule_artifact_id and gain_schedule_jpid_sha256 "
                "must be set together or neither (a half-set pin cannot "
                "verify schedule identity — plan §10.1 Session 6)"
            )
        if aid is None:
            return self
        # aid + sha both non-None; format-check them.
        if not isinstance(aid, str) or not _ARTIFACT_ID_RE.fullmatch(aid):
            raise ValueError(
                "gain_schedule_artifact_id must match 'jpid-<32 lowercase hex>' "
                f"(gain_artifact.content_address format); got {aid!r}"
            )
        if not isinstance(sha, str) or not _JPID_SHA256_RE.fullmatch(sha):
            raise ValueError(
                "gain_schedule_jpid_sha256 must be exactly 64 lowercase "
                f"hex chars (full SHA-256 of the JPID bytes); got {sha!r}"
            )
        return self

    @model_validator(mode="after")
    def _aim_launch_heading_at_target(self) -> "RunRequest":
        """Rule #15/#18 — aim the launcher at the target (cross-range fix).

        When ``launch_heading_deg`` is left unset (None) and a ``target_pose`` is
        present, resolve the heading to the target's azimuth in the NED-launch
        frame (atan2(E, N)). A guided run is then flown TOWARD the target rather
        than down-range (heading 0), so a cross-range engagement intercepts
        instead of missing by the entire cross-range offset (the dominant
        cross-range-miss root cause — verified: heading-aim drops the cross-range
        miss from ~150 m to <10 m with the default gains). An EXPLICIT heading
        (incl. 0.0, e.g. from the Stage-2.6 trajectory solver) always wins; no
        target ⇒ 0.0 (down-range, bit-exact legacy). The single resolution point
        means every downstream consumer (initial-state quat, MC dispersion,
        geofence reference) reads the aimed float without scattered changes.
        """
        if self.launch_heading_deg is None:
            heading = 0.0
            tp = self.target_pose
            if tp is not None and len(tp.position_ned) >= 2:
                n, e = float(tp.position_ned[0]), float(tp.position_ned[1])
                if math.isfinite(n) and math.isfinite(e) and (n != 0.0 or e != 0.0):
                    heading = math.degrees(math.atan2(e, n))
            self.launch_heading_deg = heading
        return self

    def runtime_gain_mode(
        self,
        catalog_runtime_default: Optional[str] = None,
    ) -> Literal["static", "schedule"]:
        """Resolve the two-value runtime mode for the controller gains.

        J-GNC-GAIN-SCHEDULING-MASTER Session 1 (G1) — the tri-state "Auto"
        is RETIRED. Every runtime decision reduces to STATIC or SCHEDULE
        (plan §3.1: "no third runtime mode; adapter converts to an explicit
        decision before reaching the factory"). This helper IS the API-
        boundary adapter; it captures the resolution rule in one place so
        the factory, the warning collector, telemetry, and tests all speak
        the same language.

        Resolution:

        * ``gain_schedule_enabled = True``  → ``"schedule"`` (explicit).
        * ``gain_schedule_enabled = False`` → ``"static"``   (explicit).
        * ``gain_schedule_enabled = None``  → ``"schedule"`` iff the
          rocket's catalog sidecar EXPLICITLY declares
          ``runtime_default: schedule`` (per-rocket opt-in, only written
          after a validated regeneration under Sessions 4/8); else
          ``"static"``. The historical "file-existence auto-install" is
          GONE.

        ``catalog_runtime_default`` is the string returned by
        :func:`gain_schedule_loader.gain_schedule_runtime_default` (or
        ``None`` when the caller has no preset context — every non-catalog
        path resolves to STATIC). The helper takes the string in, not a
        preset id, so it stays pure + import-free (no circular deps with
        the loader) and so tests can drive both branches without disk I/O.
        """
        if self.gain_schedule_enabled is True:
            return "schedule"
        if self.gain_schedule_enabled is False:
            return "static"
        # gain_schedule_enabled is None — legacy client / catalog-default path.
        if catalog_runtime_default == "schedule":
            return "schedule"
        return "static"

    def resolve_gain_schedule_pin(
        self,
    ) -> Optional[Tuple[str, str]]:
        """Return the operator-supplied ``(artifact_id, jpid_sha256)`` pin.

        J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A (plan §10.1,
        2026-07-15): the runtime install lifts the pin from ``RunRequest``
        via this helper, then compares it against
        ``gain_table_artifact.json`` on disk. The pin is a single semantic
        object (identity + binary hash together), so exposing it as one
        return value keeps the factory site short and prevents a caller
        from checking one half without the other. Returns ``None`` when
        neither field is set (pin-less back-compat wire); the schema
        validator (see :meth:`_validate_gain_schedule_pin_pair`) already
        rejected the half-set case at model construction.
        """
        if self.gain_schedule_artifact_id and self.gain_schedule_jpid_sha256:
            return (
                self.gain_schedule_artifact_id,
                self.gain_schedule_jpid_sha256,
            )
        return None


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------
GroundSurfaceKind = Literal[
    "route_dem_wgs84_hae",
    "constant_hae_compatibility",
    "flat_ned_pad_plane",
]


class SnapshotOut(BaseModel):
    t: float = Field(..., **audience("operator"))
    terminal_interpolated: bool = Field(
        False,
        description=(
            "True when this terminal row was reconstructed at a deterministic "
            "sub-step ground/target crossing instead of a full integrator tick."
        ),
        **audience("operator"),
    )
    terminal_interpolation_fraction: float = Field(
        1.0,
        ge=0.0,
        le=1.0,
        description="Fraction of the final fixed step represented by this row.",
        **audience("operator"),
    )
    pos_ned: List[float] = Field(..., **audience("operator"))
    vel_ned: List[float] = Field(..., **audience("operator"))
    gravity_ned_m_s2: List[float] = Field(
        ...,
        description=(
            "Active plant gravity acceleration for this sample in launch NED "
            "(m/s^2). Forwarded from the native snapshot so diagnostics and "
            "reference authoring never recompute a potentially different law."
        ),
        **audience("expert"),
    )
    quat: List[float] = Field(..., **audience("operator"))
    omega_body: List[float] = Field(..., **audience("operator"))
    mass: float = Field(..., **audience("operator"))
    altitude: float = Field(
        ...,
        description=(
            "Pad-relative height above the launch origin (m). This is NOT an "
            "absolute terrain/geodetic altitude. Use geodetic_altitude_m for "
            "WGS84 HAE and ground_clearance_m for clearance above the "
            "configured constant-HAE fallback collision shell."
        ),
        **audience("operator"),
    )
    geodetic_altitude_m: Optional[float] = Field(
        None,
        description=(
            "WGS84 ellipsoidal height (HAE, m) computed from the live ECEF "
            "state. Null on flat-NED/legacy runs."
        ),
        **audience("operator"),
    )
    altitude_msl_m: Optional[float] = Field(
        None,
        description=(
            "Mean-sea-level altitude (m) used by ECEF atmosphere and GNC. "
            "Derived from live HAE minus the launch-origin geoid offset; null "
            "on flat-NED/legacy runs."
        ),
        **audience("operator"),
    )
    ground_clearance_m: Optional[float] = Field(
        None,
        description=(
            "Integrated vehicle reference-point/CG clearance above the configured "
            "collision surface (m); not finite-body nose/tail/fin clearance. "
            "Inspect `ground_surface_kind` to distinguish route DEM WGS84/HAE "
            "terrain from the constant-HAE compatibility shell. Null on flat-NED/"
            "legacy runs."
        ),
        **audience("operator"),
    )
    ground_surface_kind: Optional[GroundSurfaceKind] = Field(
        None,
        description=(
            "Collision/clearance surface provenance for this row: "
            "`route_dem_wgs84_hae` = installed SRTM terrain converted through "
            "EGM96 to WGS84 HAE; `constant_hae_compatibility` = legacy scalar "
            "HAE shell; `flat_ned_pad_plane` = pad-relative flat-NED ground."
        ),
        **audience("operator"),
    )
    has_geodetic_altitude: bool = Field(False, **audience("operator"))
    has_altitude_msl: bool = Field(False, **audience("operator"))
    mach: float = Field(..., **audience("operator"))
    pressure: float = Field(
        ...,
        description=(
            "Static atmospheric pressure (Pa) consumed by the native "
            "propulsion model at this sample. Forwarded verbatim so recovered "
            "legacy atmosphere profiles are not reconstructed with a "
            "different gas constant."
        ),
        **audience("expert"),
    )
    dynamic_pressure: float = Field(..., **audience("operator"))
    density: float = Field(1.225, **audience("operator"))
    temperature: float = Field(288.15, **audience("operator"))
    speed_of_sound: float = Field(340.29, **audience("operator"))
    thrust: float = Field(..., **audience("operator"))
    mass_flow: float = Field(0.0, **audience("operator"))
    motor_on: bool = Field(..., **audience("operator"))
    alpha: float = Field(0.0, **audience("operator"))
    beta: float = Field(0.0, **audience("operator"))
    CA: float = Field(0.0, **audience("operator"))
    CN: float = Field(0.0, **audience("operator"))
    CM: float = Field(0.0, **audience("operator"))
    CM_static: float = Field(
        0.0,
        description=(
            "Static/base contribution to the native pitching-moment "
            "coefficient. Consumer: longitudinal first-divergence diagnostics "
            "and the GNC aerodynamic-coefficient chart."
        ),
        **audience("expert"),
    )
    CM_damping: float = Field(
        0.0,
        description=(
            "Pitch-rate damping contribution to the native pitching-moment "
            "coefficient. Consumer: longitudinal first-divergence diagnostics "
            "and the GNC aerodynamic-coefficient chart."
        ),
        **audience("expert"),
    )
    CM_control: float = Field(
        0.0,
        description=(
            "Control-surface contribution to the native pitching-moment "
            "coefficient. Consumer: longitudinal first-divergence diagnostics "
            "and the GNC aerodynamic-coefficient chart."
        ),
        **audience("expert"),
    )
    CM_reference_transfer: float = Field(
        0.0,
        description=(
            "Native coefficient transfer from the authored aerodynamic "
            "moment-reference station to the live CG. Consumer: longitudinal "
            "first-divergence diagnostics and the GNC aerodynamic-coefficient "
            "chart."
        ),
        **audience("expert"),
    )
    drag_force_n: float = Field(
        ...,
        description=(
            "Wind-axis aerodynamic drag force (N), forwarded verbatim from "
            "the native SimSnapshot. Required so a missing C++/pybind field "
            "fails loudly instead of being presented to the operator as 0 N."
        ),
        **audience("operator"),
    )
    forces_body: List[float] = Field(default_factory=list, **audience("operator"))
    moments_body: List[float] = Field(default_factory=list, **audience("operator"))
    separation_device_force_body_n: List[float] = Field(
        default_factory=list,
        description=(
            "Dedicated native separation-device force vector in body axes "
            "(N); kept separate from total force so diagnostics never infer "
            "a pulse from aerodynamic residuals."
        ),
        **audience("expert"),
    )
    separation_device_moment_body_nm: List[float] = Field(
        default_factory=list,
        description="Dedicated native separation-device body moment (N*m).",
        **audience("expert"),
    )
    angular_accel_body_rad_s2: List[float] = Field(
        default_factory=list,
        description=(
            "Native three-axis body angular acceleration (rad/s^2) executed "
            "for this integration sample. Expert diagnostic; "
            "SnapshotOut.from_snap requires the native field."
        ),
        **audience("expert"),
    )
    pitch_inertia_kg_m2: float = Field(
        0.0,
        description=(
            "Native plant pitch-axis inertia Iyy (kg*m^2) used for this "
            "integration sample. Expert diagnostic; SnapshotOut.from_snap "
            "requires the native field instead of fabricating a fallback."
        ),
        **audience("expert"),
    )
    pitch_angular_accel_rad_s2: float = Field(
        0.0,
        description=(
            "Native plant pitch angular acceleration qdot (rad/s^2) executed "
            "for this integration sample. Expert diagnostic; "
            "SnapshotOut.from_snap requires the native field."
        ),
        **audience("expert"),
    )
    flight_phase: int = Field(..., **audience("operator"))
    fin_deflections: List[float] = Field(..., **audience("operator"))
    fin_pos_saturated: List[bool] = Field(default_factory=list, **audience("operator"))
    fin_rate_saturated: List[bool] = Field(default_factory=list, **audience("operator"))
    any_saturated: bool = Field(False, **audience("operator"))
    motor_anomaly: bool = Field(False, **audience("operator"))
    structural_enabled: bool = Field(
        False,
        description="True only when the active stage has authored wall geometry.",
        **audience("operator"),
    )
    structural_estimate_kind: Literal[
        "disabled",
        "rigid_body_resultant_advisory",
        "qualified_section_resultants",
    ] = Field(
        "disabled",
        description=(
            "Provenance of structural stress values. Rigid-body resultants "
            "are advisory and cannot support a strength/failure conclusion."
        ),
        **audience("operator"),
    )
    structural_margin_available: bool = Field(False, **audience("operator"))
    structural_envelope_violated: bool = Field(False, **audience("operator"))
    bending_stress_margin: Optional[float] = Field(
        None,
        description=(
            "Qualified allowable/von-Mises ratio; null unless both material "
            "strengths and internal section resultants are qualified."
        ),
        **audience("operator"),
    )
    axial_stress_pa: Optional[float] = Field(None, **audience("expert"))
    bending_stress_pa: Optional[float] = Field(None, **audience("expert"))
    torsional_shear_pa: Optional[float] = Field(None, **audience("expert"))
    combined_von_mises_stress_pa: Optional[float] = Field(
        None, **audience("operator")
    )
    structural_wall_thickness_m: Optional[float] = Field(
        None, **audience("operator")
    )
    structural_outer_radius_m: Optional[float] = Field(
        None, **audience("operator")
    )
    structural_stage_index: Optional[int] = Field(
        None, **audience("operator")
    )
    # J-R7.11.2 Phase C — Per-stage telemetry. Single-stage runs always
    # report current_stage=0, num_stages=1; multi-stage runs surface
    # the live state of the active stage + a one-tick separation flag
    # so the UI can render a per-stage timeline. Optional with sensible
    # defaults so pre-J-R7.11.2 consumers parsing the JSON do not break.
    # @req SR-DSN-MULTISTAGE-TELEMETRY-001
    current_stage: int = Field(0, **audience("operator"))
    num_stages: int = Field(1, **audience("operator"))
    stage_propellant_remaining_kg: float = Field(0.0, **audience("operator"))
    stage_burn_time_remaining_s: float = Field(0.0, **audience("operator"))
    stage_separation_event: bool = Field(False, **audience("operator"))
    total_separated_mass_kg: float = Field(0.0, **audience("operator"))
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §233-234 (Phase 3, item 10) —
    # dual-frame history: the launch-tangent geodetic companion to pos_ned,
    # [lat_deg, lon_deg, alt_m_HAE]. Derived at the RunResponse build site
    # (app.py::_attach_geodetic_history) via geodesy.ned_to_geodetic(pos_ned,
    # lat0, lon0, alt0) when the run carries a complete launch origin
    # (launch_latitude_deg AND launch_longitude_deg; altitude always present).
    # None on legacy / relative / no-launch-site runs (Rule #36 honest
    # unavailable — never a fabricated 0,0,0). Consumer: web mapRunResponse
    # (map/globe rendering + long-range impact truth). This is a DERIVED display
    # value (launch-tangent NED→geodetic), NOT the in-engine round-earth ECEF
    # state the deferred Phase-3 propagator (§239-240) will emit — the wire key
    # is stable so that future swap needs no consumer rewrite. alt is HAE
    # (WGS84 ellipsoidal); MSL/geoid display is deferred (§11.2).
    geodetic_lla: Optional[List[float]] = Field(None, **audience("operator"))
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §239-240 (Phase 3, J-GEO-ECEF.TRUE-
    # INTEGRATOR slice 1b-B) — the in-engine round-earth ECEF state the
    # geodetic_lla comment above anticipated ("future swap needs no consumer
    # rewrite"). [x, y, z] / [vx, vy, vz] in ECEF (m, m/s), emitted ONLY on the
    # `ecef` integration frame (frame_honest_gravity). None on the flat_ned /
    # tactical / no-frame path (Rule #36 honest-unavailable — never a fabricated
    # 0,0,0; ECEF is never near the geocentre so all-zero reliably means "not on
    # the round-earth frame"). Consumers: ECEF/ECI targeting + a future orbital
    # path. Distinct from geodetic_lla (a launch-tangent DISPLAY derivation).
    pos_ecef: Optional[List[float]] = Field(None, **audience("operator"))
    vel_ecef: Optional[List[float]] = Field(None, **audience("operator"))

    @staticmethod
    def from_snap(s) -> "SnapshotOut":
        # ECEF view discriminator: pos_ecef is Zero() on the flat_ned path and
        # always far from the geocentre on the ecef path, so any non-zero
        # component means the round-earth view is live (Rule #36).
        _pe = list(getattr(s, "pos_ecef", (0.0, 0.0, 0.0)))
        _has_ecef = any(abs(x) > 0.0 for x in _pe)
        # Structural provenance is required native truth.  Do not infer an
        # advisory source merely from "enabled": that would hide a stale or
        # internally inconsistent producer at the operator boundary.
        _structural_enabled = bool(s.structural_enabled)
        _structural_advisory = bool(s.structural_estimate_advisory)
        _structural_margin_available = bool(s.structural_margin_available)
        if not _structural_enabled:
            if _structural_advisory or _structural_margin_available:
                raise ValueError(
                    "disabled structural output cannot advertise a source or margin"
                )
            _structural_kind = "disabled"
        else:
            if _structural_advisory == _structural_margin_available:
                raise ValueError(
                    "enabled structural output requires exactly one provenance: "
                    "advisory rigid-body resultants or qualified section resultants"
                )
            _structural_kind = (
                "rigid_body_resultant_advisory"
                if _structural_advisory
                else "qualified_section_resultants"
            )
        return SnapshotOut(
            t=s.t,
            terminal_interpolated=bool(
                getattr(s, "terminal_interpolated", False)
            ),
            terminal_interpolation_fraction=float(
                getattr(s, "terminal_interpolation_fraction", 1.0)
            ),
            pos_ned=list(s.pos_ned),
            vel_ned=list(s.vel_ned),
            # Required active-plant truth. Direct access deliberately makes a
            # stale native binding fail loudly instead of substituting a
            # plausible but potentially wrong gravity law.
            gravity_ned_m_s2=list(s.gravity_ned_m_s2),
            quat=list(s.quat),
            omega_body=list(s.omega_body),
            mass=s.mass,
            altitude=s.altitude,
            geodetic_altitude_m=(
                float(getattr(s, "geodetic_altitude_m", 0.0))
                if bool(getattr(s, "has_geodetic_altitude", False))
                else None
            ),
            altitude_msl_m=(
                float(getattr(s, "altitude_msl_m", 0.0))
                if bool(getattr(s, "has_altitude_msl", False))
                else None
            ),
            ground_clearance_m=(
                float(getattr(s, "ground_clearance_m", 0.0))
                if bool(getattr(s, "has_geodetic_altitude", False))
                else None
            ),
            has_geodetic_altitude=bool(
                getattr(s, "has_geodetic_altitude", False)
            ),
            has_altitude_msl=bool(getattr(s, "has_altitude_msl", False)),
            mach=s.mach,
            # Required native truth: a reconstructed rho*R*T value is not
            # equivalent for historical profiles with a different R*/M.
            pressure=s.pressure,
            dynamic_pressure=s.dynamic_pressure,
            density=getattr(s, "density", 1.225),
            temperature=getattr(s, "temperature", 288.15),
            speed_of_sound=getattr(s, "speed_of_sound", 340.29),
            thrust=s.thrust,
            mass_flow=getattr(s, "mass_flow", 0.0),
            motor_on=s.motor_on,
            alpha=getattr(s, "alpha", 0.0),
            beta=getattr(s, "beta", 0.0),
            CA=getattr(s, "CA", 0.0),
            CN=getattr(s, "CN", 0.0),
            CM=getattr(s, "CM", 0.0),
            # Exact native decomposition. Direct access deliberately turns a
            # stale C++/pybind boundary into a loud contract failure; a zero
            # fallback would falsely attribute the fixed-reference transfer
            # to the source aerodynamic table during parity diagnosis.
            CM_static=s.CM_static,
            CM_damping=s.CM_damping,
            CM_control=s.CM_control,
            CM_reference_transfer=s.CM_reference_transfer,
            # Required native telemetry: never replace a missing pybind field
            # with a physically plausible 0 N (Rules #13/#14/#36/#64).
            drag_force_n=s.drag_force_n,
            forces_body=list(getattr(s, "forces_body", [0.0, 0.0, 0.0])),
            moments_body=list(getattr(s, "moments_body", [0.0, 0.0, 0.0])),
            separation_device_force_body_n=list(
                s.separation_device_force_body_n
            ),
            separation_device_moment_body_nm=list(
                s.separation_device_moment_body_nm
            ),
            # Exact native plant diagnostics for first-divergence analysis.
            # Direct attribute access is intentional: a stale binding is a
            # cross-boundary contract failure, not a valid zero diagnostic.
            angular_accel_body_rad_s2=list(
                s.angular_accel_body_rad_s2
            ),
            pitch_inertia_kg_m2=s.pitch_inertia_kg_m2,
            pitch_angular_accel_rad_s2=s.pitch_angular_accel_rad_s2,
            flight_phase=s.flight_phase,
            fin_deflections=list(s.fin_deflections),
            fin_pos_saturated=list(
                getattr(s, "fin_pos_saturated", [False, False, False, False])
            ),
            fin_rate_saturated=list(
                getattr(s, "fin_rate_saturated", [False, False, False, False])
            ),
            any_saturated=getattr(s, "any_saturated", False),
            motor_anomaly=getattr(s, "motor_anomaly", False),
            structural_enabled=_structural_enabled,
            structural_estimate_kind=_structural_kind,
            structural_margin_available=_structural_margin_available,
            structural_envelope_violated=bool(
                s.structural_envelope_violated
            ),
            bending_stress_margin=(
                float(s.bending_stress_margin)
                if _structural_margin_available
                else None
            ),
            axial_stress_pa=(
                float(s.axial_stress_pa) if _structural_enabled else None
            ),
            bending_stress_pa=(
                float(s.bending_stress_pa) if _structural_enabled else None
            ),
            torsional_shear_pa=(
                float(s.torsional_shear_pa) if _structural_enabled else None
            ),
            combined_von_mises_stress_pa=(
                float(s.combined_von_mises_stress_pa)
                if _structural_enabled
                else None
            ),
            structural_wall_thickness_m=(
                float(s.structural_wall_thickness_m)
                if _structural_enabled
                else None
            ),
            structural_outer_radius_m=(
                float(s.structural_outer_radius_m)
                if _structural_enabled
                else None
            ),
            structural_stage_index=(
                int(s.structural_stage_index)
                if _structural_enabled
                else None
            ),
            # J-R7.11.2 — Per-stage telemetry pass-through. The C++
            # SimSnapshot already populates these fields each tick;
            # `getattr` with defaults keeps pre-rebuild legacy
            # SimSnapshot objects from crashing during the brief
            # build-to-redeploy window.
            current_stage=getattr(s, "current_stage", 0),
            num_stages=getattr(s, "num_stages", 1),
            stage_propellant_remaining_kg=getattr(
                s, "stage_propellant_remaining_kg", 0.0
            ),
            stage_burn_time_remaining_s=getattr(
                s, "stage_burn_time_remaining_s", 0.0
            ),
            stage_separation_event=getattr(s, "stage_separation_event", False),
            total_separated_mass_kg=getattr(s, "total_separated_mass_kg", 0.0),
            pos_ecef=_pe if _has_ecef else None,
            vel_ecef=(
                list(getattr(s, "vel_ecef", (0.0, 0.0, 0.0)))
                if _has_ecef
                else None
            ),
        )


class GncMeasurementDiagnosticsOut(BaseModel):
    supported: bool = Field(False, **audience("expert"))
    attempts: int = Field(0, ge=0, **audience("expert"))
    accepted: int = Field(0, ge=0, **audience("expert"))
    rejected: int = Field(0, ge=0, **audience("expert"))
    last_attempt_time_s: float = Field(-1.0, **audience("expert"))
    last_accepted_time_s: float = Field(-1.0, **audience("expert"))
    last_status: int = Field(0, ge=0, le=5, **audience("expert"))


class GncImuDiagnosticsOut(BaseModel):
    supported: bool = Field(False, **audience("expert"))
    samples: int = Field(0, ge=0, **audience("expert"))
    propagated: int = Field(0, ge=0, **audience("expert"))
    invalid: int = Field(0, ge=0, **audience("expert"))
    last_sample_time_s: float = Field(-1.0, **audience("expert"))
    last_propagated_time_s: float = Field(-1.0, **audience("expert"))
    last_status: int = Field(0, ge=0, le=5, **audience("expert"))


class GncNavTraceOut(BaseModel):
    pos_ned: List[float] = Field(..., **audience("expert"))
    vel_ned: List[float] = Field(..., **audience("expert"))
    quat: List[float] = Field(..., **audience("expert"))
    omega_body: List[float] = Field(..., **audience("expert"))
    accel_body: List[float] = Field(..., **audience("expert"))
    has_accel_body: bool = Field(False, **audience("expert"))
    mass: float = Field(0.0, **audience("expert"))
    thrust: float = Field(0.0, **audience("expert"))
    alt: float = Field(0.0, **audience("expert"))
    actuator_positions: List[float] = Field(default_factory=list, **audience("expert"))
    has_actuator_positions: bool = Field(False, **audience("expert"))
    los_rate_meas_ned: List[float] = Field(default_factory=list, **audience("expert"))
    has_los_rate_meas: bool = Field(False, **audience("expert"))
    seeker_gated: bool = Field(False, **audience("expert"))
    target_accel_est_ned: List[float] = Field(default_factory=list, **audience("expert"))
    has_target_accel_est: bool = Field(False, **audience("expert"))
    has_covariance: bool = Field(False, **audience("expert"))
    covariance_rows: int = Field(0, **audience("expert"))
    covariance_cols: int = Field(0, **audience("expert"))
    covariance_trace: float = Field(0.0, **audience("expert"))
    has_filter_diagnostics: bool = Field(False, **audience("expert"))
    health: int = Field(0, **audience("expert"))
    failure_reason: int = Field(0, **audience("expert"))
    state_valid: bool = Field(False, **audience("expert"))
    reset_count: int = Field(0, ge=0, **audience("expert"))
    innovation_norm: float = Field(0.0, **audience("expert"))
    innovation_chi2: float = Field(0.0, **audience("expert"))
    rejections_total: int = Field(0, **audience("expert"))
    has_position_covariance: bool = Field(False, **audience("expert"))
    position_covariance_ned_m2: List[float] = Field(default_factory=list, **audience("expert"))
    gps: GncMeasurementDiagnosticsOut = Field(default_factory=GncMeasurementDiagnosticsOut, **audience("expert"))
    imu: GncImuDiagnosticsOut = Field(default_factory=GncImuDiagnosticsOut, **audience("expert"))
    baro: GncMeasurementDiagnosticsOut = Field(default_factory=GncMeasurementDiagnosticsOut, **audience("expert"))
    mag: GncMeasurementDiagnosticsOut = Field(default_factory=GncMeasurementDiagnosticsOut, **audience("expert"))
    # J-ATM-UNIFY.6 (plan 3.4, Rule #33/#90) — air-data provenance: the q̄ the
    # scheduler/allocator choke point consumed this tick + its origin
    # (gnc.AirDataSource ordinal; 1 = IsaFallback when the legacy exp
    # derivation ran instead of the physics-atmosphere block).
    q_dynamic_pa_used: float = Field(0.0, **audience("expert"))
    previous_q_dynamic_pa: float = Field(0.0, ge=0.0, **audience("expert"))
    has_previous_q_dynamic_pa: bool = Field(
        False, **audience("expert")
    )
    air_data_source: int = Field(0, **audience("expert"))

    @staticmethod
    def from_sample(s) -> "GncNavTraceOut":
        return GncNavTraceOut(
            pos_ned=list(s.nav_pos_ned),
            vel_ned=list(s.nav_vel_ned),
            quat=list(s.nav_quat),
            omega_body=list(s.nav_omega_body),
            accel_body=list(s.nav_accel_body),
            has_accel_body=bool(s.nav_has_accel_body),
            mass=float(s.nav_mass),
            thrust=float(s.nav_thrust),
            alt=float(s.nav_alt),
            actuator_positions=list(s.nav_actuator_positions),
            has_actuator_positions=bool(s.nav_has_actuator_positions),
            los_rate_meas_ned=list(s.nav_los_rate_meas_ned),
            has_los_rate_meas=bool(s.nav_has_los_rate_meas),
            seeker_gated=bool(s.nav_seeker_gated),
            target_accel_est_ned=list(s.nav_target_accel_est_ned),
            has_target_accel_est=bool(s.nav_has_target_accel_est),
            has_covariance=bool(s.nav_has_covariance),
            covariance_rows=int(s.nav_covariance_rows),
            covariance_cols=int(s.nav_covariance_cols),
            covariance_trace=float(s.nav_covariance_trace),
            has_filter_diagnostics=bool(s.nav_has_filter_diagnostics),
            health=int(s.nav_health),
            failure_reason=int(s.nav_failure_reason),
            state_valid=bool(s.nav_state_valid),
            reset_count=int(s.nav_reset_count),
            innovation_norm=float(s.nav_innovation_norm),
            innovation_chi2=float(s.nav_innovation_chi2),
            rejections_total=int(s.nav_rejections_total),
            has_position_covariance=bool(s.nav_has_position_covariance),
            position_covariance_ned_m2=list(s.nav_position_covariance_ned_m2),
            gps=GncMeasurementDiagnosticsOut(
                supported=bool(s.nav_gps_supported), attempts=int(s.nav_gps_attempts),
                accepted=int(s.nav_gps_accepted), rejected=int(s.nav_gps_rejected),
                last_attempt_time_s=float(s.nav_gps_last_attempt_time_s),
                last_accepted_time_s=float(s.nav_gps_last_accepted_time_s),
                last_status=int(s.nav_gps_last_status),
            ),
            imu=GncImuDiagnosticsOut(
                supported=bool(s.nav_imu_supported), samples=int(s.nav_imu_samples),
                propagated=int(s.nav_imu_propagated), invalid=int(s.nav_imu_invalid),
                last_sample_time_s=float(s.nav_imu_last_sample_time_s),
                last_propagated_time_s=float(s.nav_imu_last_propagated_time_s),
                last_status=int(s.nav_imu_last_status),
            ),
            baro=GncMeasurementDiagnosticsOut(
                supported=bool(s.nav_baro_supported), attempts=int(s.nav_baro_attempts),
                accepted=int(s.nav_baro_accepted), rejected=int(s.nav_baro_rejected),
                last_attempt_time_s=float(s.nav_baro_last_attempt_time_s),
                last_accepted_time_s=float(s.nav_baro_last_accepted_time_s),
                last_status=int(s.nav_baro_last_status),
            ),
            mag=GncMeasurementDiagnosticsOut(
                supported=bool(s.nav_mag_supported), attempts=int(s.nav_mag_attempts),
                accepted=int(s.nav_mag_accepted), rejected=int(s.nav_mag_rejected),
                last_attempt_time_s=float(s.nav_mag_last_attempt_time_s),
                last_accepted_time_s=float(s.nav_mag_last_accepted_time_s),
                last_status=int(s.nav_mag_last_status),
            ),
            q_dynamic_pa_used=float(s.nav_q_dynamic_pa_used),
            previous_q_dynamic_pa=float(s.nav_previous_q_dynamic_pa),
            has_previous_q_dynamic_pa=bool(
                s.nav_has_previous_q_dynamic_pa
            ),
            air_data_source=int(s.nav_air_data_source),
        )


_GUIDANCE_OUTPUT_DOMAIN_BITS = (
    (1 << 0, "acceleration_ned"),
    (1 << 1, "attitude_quaternion"),
    (1 << 2, "body_rate"),
    (1 << 3, "angular_acceleration_body"),
    (1 << 4, "direct_fin"),
    (1 << 5, "altitude_setpoint"),
    (1 << 6, "thrust"),
)
_GUIDANCE_OUTPUT_COMPOSITIONS = {
    0: "none", 1: "single", 2: "alternatives", 3: "compound",
}


def _decode_guidance_output_domains(mask: int) -> List[str]:
    known_mask = sum(bit for bit, _name in _GUIDANCE_OUTPUT_DOMAIN_BITS)
    if mask < 0 or mask & ~known_mask:
        raise ValueError(f"unknown guidance output-domain mask 0x{mask:x}")
    return [name for bit, name in _GUIDANCE_OUTPUT_DOMAIN_BITS if mask & bit]


def _decode_guidance_output_composition(value: int) -> str:
    try:
        return _GUIDANCE_OUTPUT_COMPOSITIONS[value]
    except KeyError as exc:
        raise ValueError(f"unknown guidance output composition ordinal {value}") from exc


class GncFrgReferenceTraceOut(BaseModel):
    phase: int = Field(0, **audience("expert"))
    has_attitude_reference: bool = Field(False, **audience("expert"))
    attitude_lower_index: int = Field(-1, **audience("expert"))
    attitude_upper_index: int = Field(-1, **audience("expert"))
    attitude_alpha: float = Field(0.0, ge=0.0, le=1.0, **audience("expert"))
    pitch_table_rad: float = Field(0.0, **audience("expert"))
    bearing_table_rad: float = Field(0.0, **audience("expert"))
    pitch_trim_rad: float = Field(0.0, **audience("expert"))
    bearing_trim_rad: float = Field(0.0, **audience("expert"))
    pitch_effective_cmd_rad: float = Field(0.0, **audience("expert"))
    bearing_effective_cmd_rad: float = Field(0.0, **audience("expert"))
    pitch_measured_rad: float = Field(0.0, **audience("expert"))
    bearing_measured_rad: float = Field(0.0, **audience("expert"))
    pitch_error_raw_rad: float = Field(0.0, **audience("expert"))
    pitch_error_applied_rad: float = Field(0.0, **audience("expert"))
    bearing_error_rad: float = Field(0.0, **audience("expert"))
    has_lateral_reference: bool = Field(False, **audience("expert"))
    lateral_lower_index: int = Field(-1, **audience("expert"))
    lateral_upper_index: int = Field(-1, **audience("expert"))
    lateral_alpha: float = Field(0.0, ge=0.0, le=1.0, **audience("expert"))
    lateral_pos_cmd_m: float = Field(0.0, **audience("expert"))
    lateral_vel_cmd_mps: float = Field(0.0, **audience("expert"))
    lateral_pos_measured_m: float = Field(0.0, **audience("expert"))
    lateral_vel_measured_mps: float = Field(0.0, **audience("expert"))
    lateral_pos_error_m: float = Field(0.0, **audience("expert"))
    lateral_vel_error_mps: float = Field(0.0, **audience("expert"))
    lateral_vel_error_weighted_m: float = Field(0.0, **audience("expert"))
    lateral_gain: float = Field(0.0, **audience("expert"))
    lateral_limit_g: float = Field(0.0, **audience("expert"))
    lateral_accel_cmd_g: float = Field(0.0, **audience("expert"))
    accel_feedback_pitch_g: float = Field(0.0, **audience("expert"))
    accel_feedback_yaw_g: float = Field(0.0, **audience("expert"))
    terminal_yaw_law: int = Field(0, ge=0, le=1, **audience("operator"))
    terminal_bias_limit_g: float = Field(0.0, ge=0.0, **audience("operator"))
    terminal_pitch_limit_g: float = Field(0.0, ge=0.0, **audience("operator"))
    terminal_yaw_limit_g: float = Field(0.0, ge=0.0, **audience("operator"))
    terminal_pitch_gate_blocked: bool = Field(
        False, **audience("operator")
    )
    terminal_yaw_gate_blocked: bool = Field(
        False, **audience("operator")
    )
    terminal_signed_downrange_m: float = Field(
        0.0, **audience("operator")
    )
    terminal_forward_velocity_mps: float = Field(
        0.0, **audience("operator")
    )
    launch_gate_held: bool = Field(False, **audience("operator"))
    pressure_regime: int = Field(0, ge=0, le=6, **audience("operator"))
    pressure_coordinate_semantics: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    # Both silently change the executed law, so the RESULT must state what it
    # used: 0=physical Mach / 1=recovered v4 Vm/330 for the gain-surface axis,
    # and the per-axis inner-rate gates the active phase actually applied.
    surface_mach_coordinate: int = Field(0, ge=0, le=1, **audience("operator"))
    inner_rate_pitch_enabled: bool = Field(False, **audience("operator"))
    inner_rate_yaw_enabled: bool = Field(False, **audience("operator"))
    rate_axis_convention: int = Field(0, ge=0, le=1, **audience("operator"))
    yaw_command_axis_convention: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    angular_rate_reference: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    roll_attitude_reference: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    control_bank_angle_rad: float = Field(
        0.0, **audience("operator")
    )
    pitch_rate_feedback_mode: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    accel_feedback_output_semantics: int = Field(
        0, ge=0, le=2, **audience("operator")
    )
    pitch_control_sign: float = Field(
        0.0, ge=-1.0, le=1.0, **audience("operator")
    )
    yaw_control_sign: float = Field(
        0.0, ge=-1.0, le=1.0, **audience("operator")
    )
    effective_qbar_pa: float = Field(0.0, ge=0.0, **audience("operator"))
    guidance_qbar_pa: float = Field(0.0, ge=0.0, **audience("operator"))
    has_guidance_qbar_sample: bool = Field(
        False, **audience("operator")
    )
    guidance_qbar_sample_boundary: int = Field(
        0, ge=0, le=1, **audience("operator")
    )
    boost_peak_latched: bool = Field(False, **audience("expert"))
    terminal_falling_latched: bool = Field(False, **audience("expert"))
    control_input_cmd: List[float] = Field(default_factory=list, **audience("expert"))
    active_gains: List[float] = Field(default_factory=list, **audience("expert"))
    virtual_fin_cmd: List[float] = Field(default_factory=list, **audience("expert"))
    pitch_command_applied_rad: float = Field(0.0, **audience("expert"))
    pitch_integrand_applied_rad: float = Field(0.0, **audience("expert"))
    pitch_rate_filter_body_z_rad_s: float = Field(0.0, **audience("expert"))
    pitch_rate_feedback_rad_s: float = Field(0.0, **audience("expert"))
    pitch_outer_integrator_rad: float = Field(0.0, **audience("expert"))
    pitch_attitude_term_rad: float = Field(0.0, **audience("expert"))
    pitch_rate_term_rad: float = Field(0.0, **audience("expert"))
    pitch_inner_integrator_term_rad: float = Field(0.0, **audience("expert"))
    pitch_output_pre_rotation_rad: float = Field(0.0, **audience("expert"))
    pitch_equation_sum_rad: float = Field(0.0, **audience("expert"))
    pitch_equation_residual_rad: float = Field(0.0, **audience("expert"))
    pitch_command_limit_rad: float = Field(0.0, **audience("expert"))
    yaw_command_applied_rad: float = Field(0.0, **audience("expert"))
    yaw_integrand_applied_rad: float = Field(0.0, **audience("expert"))
    yaw_rate_filter_body_y_rad_s: float = Field(0.0, **audience("expert"))
    yaw_rate_feedback_rad_s: float = Field(0.0, **audience("expert"))
    yaw_gain_att: float = Field(0.0, **audience("expert"))
    yaw_gain_rate: float = Field(0.0, **audience("expert"))
    yaw_gain_int: float = Field(0.0, **audience("expert"))
    yaw_outer_integrator_rad: float = Field(0.0, **audience("expert"))
    yaw_attitude_term_rad: float = Field(0.0, **audience("expert"))
    yaw_rate_term_rad: float = Field(0.0, **audience("expert"))
    yaw_inner_integrator_term_rad: float = Field(0.0, **audience("expert"))
    yaw_output_pre_rotation_rad: float = Field(0.0, **audience("expert"))
    yaw_equation_sum_rad: float = Field(0.0, **audience("expert"))
    yaw_equation_residual_rad: float = Field(0.0, **audience("expert"))
    yaw_command_limit_rad: float = Field(0.0, **audience("expert"))


class GncGuidanceTraceOut(BaseModel):
    mode: int = Field(0, **audience("expert"))
    accel_cmd_raw_ned: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    has_accel_cmd_raw: bool = Field(False, **audience("expert"))
    accel_cmd_limited: bool = Field(False, **audience("expert"))
    accel_cmd_ned: List[float] = Field(default_factory=list, **audience("expert"))
    has_accel_cmd: bool = Field(False, **audience("expert"))
    quat_cmd: List[float] = Field(default_factory=list, **audience("expert"))
    has_quat_cmd: bool = Field(False, **audience("expert"))
    omega_cmd: List[float] = Field(default_factory=list, **audience("expert"))
    has_omega_cmd: bool = Field(False, **audience("expert"))
    thrust_cmd: float = Field(0.0, **audience("expert"))
    has_thrust_cmd: bool = Field(False, **audience("expert"))
    los_los_rate: List[float] = Field(default_factory=list, **audience("expert"))
    has_los_los_rate: bool = Field(False, **audience("expert"))
    time_to_go: float = Field(0.0, **audience("expert"))
    has_time_to_go: bool = Field(False, **audience("expert"))
    angular_accel_cmd_raw_body: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    has_angular_accel_cmd_raw: bool = Field(False, **audience("expert"))
    angular_accel_cmd_limited: bool = Field(False, **audience("expert"))
    angular_accel_cmd_body: List[float] = Field(default_factory=list, **audience("expert"))
    has_angular_accel_cmd: bool = Field(False, **audience("expert"))
    fin_cmd_direct: List[float] = Field(default_factory=list, **audience("expert"))
    has_fin_cmd_direct: bool = Field(False, **audience("expert"))
    alt_setpoint_m: float = Field(0.0, **audience("expert"))
    has_alt_setpoint: bool = Field(False, **audience("expert"))
    alt_datum_m: float = Field(0.0, **audience("expert"))
    air_alt_msl_offset_m: float = Field(0.0, **audience("expert"))
    diagnostic_kind: int = Field(0, **audience("expert"))
    is_augmented_pn: bool = Field(False, **audience("expert"))
    los_filter_rejections: int = Field(0, **audience("expert"))
    has_min_range: bool = Field(False, **audience("expert"))
    min_range_m: float = Field(0.0, **audience("expert"))
    has_opn_diagnostics: bool = Field(False, **audience("expert"))
    opn_t_go: float = Field(0.0, **audience("expert"))
    opn_closing_speed: float = Field(0.0, **audience("expert"))
    opn_zem: List[float] = Field(default_factory=list, **audience("expert"))
    has_bang_bang_diagnostics: bool = Field(False, **audience("expert"))
    bang_bang_switching_surface: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    bang_bang_axis_state: List[int] = Field(
        default_factory=list, **audience("expert")
    )
    has_los_rate_diagnostics: bool = Field(False, **audience("expert"))
    los_rate_filter_enabled: bool = Field(False, **audience("expert"))
    los_rate_filter_cutoff_hz: float = Field(0.0, **audience("expert"))
    los_rate_raw_ned: List[float] = Field(default_factory=list, **audience("expert"))
    los_rate_filtered_ned: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    has_impact_angle_diagnostics: bool = Field(False, **audience("expert"))
    impact_gamma_rad: float = Field(0.0, **audience("expert"))
    impact_gamma_desired_rad: float = Field(0.0, **audience("expert"))
    impact_gamma_error_rad: float = Field(0.0, **audience("expert"))
    impact_pn_accel_ned: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    impact_correction_accel_ned: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    has_smc_guidance_diagnostics: bool = Field(False, **audience("expert"))
    smc_sliding_surface: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    smc_boundary_output: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    smc_outside_boundary_layer: bool = Field(False, **audience("expert"))
    has_igc_diagnostics: bool = Field(False, **audience("expert"))
    igc_predicted_miss_ned: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    igc_augmented_state: List[float] = Field(
        default_factory=list, **audience("expert")
    )
    # J-GNC-FP (plan §4.2/§4.4) — guidance-program sequencer step. has_program
    # is True only when the active guidance law is an authored program; the UI
    # uses active_index (+ the echoed guidance_program) to show which AUTHORED
    # step is driving, distinct from flight_phase. active_guard /
    # last_transition_guard are GuidanceGuard ordinals (mirror schemas guard
    # Literal order). NaN guard_value ⇒ a no-threshold guard.
    has_program: bool = Field(False, **audience("expert"))
    program_active_index: int = Field(0, **audience("expert"))
    program_segment_count: int = Field(0, **audience("expert"))
    program_active_guard: int = Field(0, **audience("expert"))
    program_active_guard_value: float = Field(0.0, **audience("expert"))
    program_last_transition_guard: int = Field(-1, **audience("expert"))
    program_last_transition_value: float = Field(0.0, **audience("expert"))
    program_calculating_mask: int = Field(0, ge=0, **audience("expert"))
    program_authority_index: int = Field(0, **audience("expert"))
    program_reference_epoch: int = Field(0, **audience("expert"))
    program_preactivation_policy: int = Field(0, **audience("expert"))
    program_effective_output_domains: Optional[List[GuidanceOutputDomainName]] = Field(
        None, **audience("expert")
    )
    program_effective_output_composition: Optional[
        GuidanceOutputCompositionName
    ] = Field(None, **audience("expert"))
    program_reference_output_domains: Optional[List[GuidanceOutputDomainName]] = Field(
        None, **audience("expert")
    )
    # Exact channel(s) the active controller selected from the effective law
    # contract on this runtime sample. None means a legacy trace whose pybind
    # surface predates the field; [] means the current runtime selected no
    # controller channel (no command, direct-fin bypass, or before the first
    # control update). Between multi-rate control ticks the selected channel is
    # intentionally held with the controller command (zero-order hold).
    controller_selected_output_domains: Optional[
        List[GuidanceOutputDomainName]
    ] = Field(None, **audience("expert"))
    # Design-oracle plant realization, deliberately separate from the
    # configured controller-input selection above. None is a legacy native
    # ABI; [] is an ordinary closed-loop run; one acceleration/attitude domain
    # identifies how the design-only ideal plant was driven.
    oracle_realization_output_domains: Optional[
        List[GuidanceOutputDomainName]
    ] = Field(None, **audience("expert"))
    program_blending: bool = Field(False, **audience("expert"))
    program_blend_from_index: int = Field(-1, **audience("expert"))
    program_blend_to_index: int = Field(-1, **audience("expert"))
    program_blend_alpha: float = Field(0.0, ge=0.0, le=1.0, **audience("expert"))
    program_transition_blocked: bool = Field(False, **audience("expert"))
    frg_reference: Optional[GncFrgReferenceTraceOut] = Field(
        None, **audience("expert")
    )

    @staticmethod
    def from_sample(s) -> "GncGuidanceTraceOut":
        # NaN guard values are sentinels for no-threshold guards; JSON cannot
        # carry NaN, so coerce to 0.0 (the UI keys off the guard ordinal, not
        # the value, to decide whether a threshold is meaningful).
        def _finite(x: float) -> float:
            x = float(x)
            return x if math.isfinite(x) else 0.0
        contract_field_names = (
            "guidance_program_output_domains_mask",
            "guidance_program_output_composition",
            "guidance_program_reference_output_domain_mask",
        )
        contract_field_presence = tuple(
            hasattr(s, name) for name in contract_field_names
        )
        if any(contract_field_presence) and not all(contract_field_presence):
            missing = [
                name
                for name, present in zip(
                    contract_field_names, contract_field_presence
                )
                if not present
            ]
            raise ValueError(
                "partially upgraded C++ guidance trace ABI; missing "
                f"{missing}"
            )
        contract_fields_present = all(contract_field_presence)
        effective_domains = None
        effective_composition = None
        reference_domains = None
        selected_control_domains = None
        oracle_realization_domains = None
        if contract_fields_present:
            effective_domains = _decode_guidance_output_domains(
                int(s.guidance_program_output_domains_mask)
            )
            effective_composition = _decode_guidance_output_composition(
                int(s.guidance_program_output_composition)
            )
            reference_domains = _decode_guidance_output_domains(
                int(s.guidance_program_reference_output_domain_mask)
            )
            count = len(effective_domains)
            valid = (
                (effective_composition == "none" and count == 0)
                or (effective_composition == "single" and count == 1)
                or (
                    effective_composition in ("alternatives", "compound")
                    and count >= 2
                )
            )
            if not valid or not set(reference_domains).issubset(effective_domains):
                raise ValueError(
                    "C++ guidance trace exposed an inconsistent output-domain contract"
                )
        if hasattr(s, "guidance_controller_selected_output_domain_mask"):
            selected_control_domains = _decode_guidance_output_domains(
                int(s.guidance_controller_selected_output_domain_mask)
            )
            if (
                bool(getattr(s, "guidance_has_program", False))
                and bool(getattr(s, "control_fired", False))
                and effective_domains is not None
            ):
                effective_set = set(effective_domains)
                selected_set = set(selected_control_domains)
                command_domains = {
                    domain
                    for domain, present in (
                        ("acceleration_ned", s.guidance_has_accel_cmd),
                        ("attitude_quaternion", s.guidance_has_quat_cmd),
                        ("body_rate", s.guidance_has_omega_cmd),
                        (
                            "angular_acceleration_body",
                            s.guidance_has_angular_accel_cmd,
                        ),
                        (
                            "direct_fin",
                            getattr(s, "guidance_has_fin_cmd_direct", False),
                        ),
                        (
                            "altitude_setpoint",
                            getattr(s, "guidance_has_alt_setpoint", False),
                        ),
                        ("thrust", s.guidance_has_thrust_cmd),
                    )
                    if bool(present)
                }
                control_facing_commands = command_domains - {
                    "direct_fin",
                    "thrust",
                }
                if selected_control_domains:
                    valid_selection = (
                        (
                            effective_composition == "single"
                            and selected_set == effective_set
                            and len(selected_set) == 1
                        )
                        or (
                            effective_composition == "alternatives"
                            and len(selected_set) == 1
                            and selected_set.issubset(effective_set)
                        )
                        or (
                            effective_composition == "compound"
                            and selected_set == effective_set
                        )
                    )
                    valid_selection = (
                        valid_selection
                        and selected_set.issubset(command_domains)
                        and selected_set.isdisjoint({"direct_fin", "thrust"})
                    )
                else:
                    # Empty is meaningful, not missing: it is valid for a law
                    # with no control-facing command, or for the direct-fin
                    # authority bypass. Ideal-oracle rows report
                    # control_fired=False and are intentionally not checked.
                    valid_selection = (
                        effective_composition == "none"
                        or not control_facing_commands
                    )
                if not valid_selection:
                    raise ValueError(
                        "C++ guidance trace exposed a controller selection "
                        "inconsistent with the effective output composition"
                    )
        if hasattr(s, "guidance_oracle_realization_output_domain_mask"):
            oracle_realization_domains = _decode_guidance_output_domains(
                int(s.guidance_oracle_realization_output_domain_mask)
            )
            if len(oracle_realization_domains) > 1 or not set(
                oracle_realization_domains
            ).issubset({"acceleration_ned", "attitude_quaternion"}):
                raise ValueError(
                    "C++ guidance trace exposed an invalid ideal-oracle "
                    "realization domain"
                )
        frg_reference = None
        if bool(getattr(s, "guidance_has_frg_reference_tracking", False)):
            frg_reference = GncFrgReferenceTraceOut(
                phase=int(s.guidance_frg_phase),
                has_attitude_reference=bool(
                    s.guidance_frg_has_attitude_reference
                ),
                attitude_lower_index=int(
                    s.guidance_frg_attitude_lower_index
                ),
                attitude_upper_index=int(
                    s.guidance_frg_attitude_upper_index
                ),
                attitude_alpha=float(s.guidance_frg_attitude_alpha),
                pitch_table_rad=float(s.guidance_frg_pitch_table_rad),
                bearing_table_rad=float(s.guidance_frg_bearing_table_rad),
                pitch_trim_rad=float(s.guidance_frg_pitch_trim_rad),
                bearing_trim_rad=float(s.guidance_frg_bearing_trim_rad),
                pitch_effective_cmd_rad=float(
                    s.guidance_frg_pitch_effective_cmd_rad
                ),
                bearing_effective_cmd_rad=float(
                    s.guidance_frg_bearing_effective_cmd_rad
                ),
                pitch_measured_rad=float(
                    s.guidance_frg_pitch_measured_rad
                ),
                bearing_measured_rad=float(
                    s.guidance_frg_bearing_measured_rad
                ),
                pitch_error_raw_rad=float(
                    s.guidance_frg_pitch_error_raw_rad
                ),
                pitch_error_applied_rad=float(
                    s.guidance_frg_pitch_error_applied_rad
                ),
                bearing_error_rad=float(
                    s.guidance_frg_bearing_error_rad
                ),
                has_lateral_reference=bool(
                    s.guidance_frg_has_lateral_reference
                ),
                lateral_lower_index=int(
                    s.guidance_frg_lateral_lower_index
                ),
                lateral_upper_index=int(
                    s.guidance_frg_lateral_upper_index
                ),
                lateral_alpha=float(s.guidance_frg_lateral_alpha),
                lateral_pos_cmd_m=float(
                    s.guidance_frg_lateral_pos_cmd_m
                ),
                lateral_vel_cmd_mps=float(
                    s.guidance_frg_lateral_vel_cmd_mps
                ),
                lateral_pos_measured_m=float(
                    s.guidance_frg_lateral_pos_measured_m
                ),
                lateral_vel_measured_mps=float(
                    s.guidance_frg_lateral_vel_measured_mps
                ),
                lateral_pos_error_m=float(
                    s.guidance_frg_lateral_pos_error_m
                ),
                lateral_vel_error_mps=float(
                    s.guidance_frg_lateral_vel_error_mps
                ),
                lateral_vel_error_weighted_m=float(
                    s.guidance_frg_lateral_vel_error_weighted_m
                ),
                lateral_gain=float(s.guidance_frg_lateral_gain),
                lateral_limit_g=float(s.guidance_frg_lateral_limit_g),
                lateral_accel_cmd_g=float(
                    s.guidance_frg_lateral_accel_cmd_g
                ),
                accel_feedback_pitch_g=float(
                    s.guidance_frg_accel_feedback_pitch_g
                ),
                accel_feedback_yaw_g=float(
                    s.guidance_frg_accel_feedback_yaw_g
                ),
                terminal_yaw_law=int(
                    s.guidance_frg_terminal_yaw_law
                ),
                terminal_bias_limit_g=float(
                    s.guidance_frg_terminal_bias_limit_g
                ),
                terminal_pitch_limit_g=float(
                    s.guidance_frg_terminal_pitch_limit_g
                ),
                terminal_yaw_limit_g=float(
                    s.guidance_frg_terminal_yaw_limit_g
                ),
                terminal_pitch_gate_blocked=bool(
                    s.guidance_frg_terminal_pitch_gate_blocked
                ),
                terminal_yaw_gate_blocked=bool(
                    s.guidance_frg_terminal_yaw_gate_blocked
                ),
                terminal_signed_downrange_m=float(
                    s.guidance_frg_terminal_signed_downrange_m
                ),
                terminal_forward_velocity_mps=float(
                    s.guidance_frg_terminal_forward_velocity_mps
                ),
                launch_gate_held=bool(s.guidance_frg_launch_gate_held),
                pressure_regime=int(s.guidance_frg_pressure_regime),
                pressure_coordinate_semantics=int(
                    getattr(
                        s,
                        "guidance_frg_pressure_coordinate_semantics",
                        0,
                    )
                ),
                surface_mach_coordinate=int(
                    getattr(s, "guidance_frg_surface_mach_coordinate", 0)
                ),
                inner_rate_pitch_enabled=bool(
                    getattr(s, "guidance_frg_inner_rate_pitch_enabled", False)
                ),
                inner_rate_yaw_enabled=bool(
                    getattr(s, "guidance_frg_inner_rate_yaw_enabled", False)
                ),
                rate_axis_convention=int(
                    s.guidance_frg_rate_axis_convention
                ),
                yaw_command_axis_convention=int(
                    s.guidance_frg_yaw_command_axis_convention
                ),
                angular_rate_reference=int(
                    getattr(s, "guidance_frg_angular_rate_reference", 0)
                ),
                roll_attitude_reference=int(
                    getattr(
                        s,
                        "guidance_frg_roll_attitude_reference",
                        0,
                    )
                ),
                control_bank_angle_rad=float(
                    getattr(
                        s,
                        "guidance_frg_control_bank_angle_rad",
                        0.0,
                    )
                ),
                pitch_rate_feedback_mode=int(
                    s.guidance_frg_pitch_rate_feedback_mode
                ),
                accel_feedback_output_semantics=int(
                    s.guidance_frg_accel_feedback_output_semantics
                ),
                pitch_control_sign=float(
                    s.guidance_frg_pitch_control_sign
                ),
                yaw_control_sign=float(
                    s.guidance_frg_yaw_control_sign
                ),
                effective_qbar_pa=float(s.guidance_frg_effective_qbar_pa),
                guidance_qbar_pa=float(
                    s.guidance_frg_guidance_qbar_pa
                ),
                has_guidance_qbar_sample=bool(
                    s.guidance_frg_has_guidance_qbar_sample
                ),
                guidance_qbar_sample_boundary=int(
                    s.guidance_frg_guidance_qbar_sample_boundary
                ),
                boost_peak_latched=bool(
                    s.guidance_frg_boost_peak_latched
                ),
                terminal_falling_latched=bool(
                    s.guidance_frg_terminal_falling_latched
                ),
                control_input_cmd=list(s.guidance_frg_control_input_cmd),
                active_gains=list(s.guidance_frg_active_gains),
                virtual_fin_cmd=list(s.guidance_frg_virtual_fin_cmd),
                pitch_command_applied_rad=float(
                    getattr(s, "guidance_frg_pitch_command_applied_rad", 0.0)
                ),
                pitch_integrand_applied_rad=float(
                    getattr(s, "guidance_frg_pitch_integrand_applied_rad", 0.0)
                ),
                pitch_rate_filter_body_z_rad_s=float(
                    getattr(
                        s,
                        "guidance_frg_pitch_rate_filter_body_z_rad_s",
                        0.0,
                    )
                ),
                pitch_rate_feedback_rad_s=float(
                    getattr(s, "guidance_frg_pitch_rate_feedback_rad_s", 0.0)
                ),
                pitch_outer_integrator_rad=float(
                    getattr(s, "guidance_frg_pitch_outer_integrator_rad", 0.0)
                ),
                pitch_attitude_term_rad=float(
                    getattr(s, "guidance_frg_pitch_attitude_term_rad", 0.0)
                ),
                pitch_rate_term_rad=float(
                    getattr(s, "guidance_frg_pitch_rate_term_rad", 0.0)
                ),
                pitch_inner_integrator_term_rad=float(
                    getattr(
                        s,
                        "guidance_frg_pitch_inner_integrator_term_rad",
                        0.0,
                    )
                ),
                pitch_output_pre_rotation_rad=float(
                    getattr(s, "guidance_frg_pitch_output_pre_rotation_rad", 0.0)
                ),
                pitch_equation_sum_rad=float(
                    getattr(s, "guidance_frg_pitch_equation_sum_rad", 0.0)
                ),
                pitch_equation_residual_rad=float(
                    getattr(s, "guidance_frg_pitch_equation_residual_rad", 0.0)
                ),
                pitch_command_limit_rad=float(
                    getattr(s, "guidance_frg_pitch_command_limit_rad", 0.0)
                ),
                yaw_command_applied_rad=float(
                    s.guidance_frg_yaw_command_applied_rad
                ),
                yaw_integrand_applied_rad=float(
                    s.guidance_frg_yaw_integrand_applied_rad
                ),
                yaw_rate_filter_body_y_rad_s=float(
                    s.guidance_frg_yaw_rate_filter_body_y_rad_s
                ),
                yaw_rate_feedback_rad_s=float(
                    s.guidance_frg_yaw_rate_feedback_rad_s
                ),
                yaw_gain_att=float(s.guidance_frg_yaw_gain_att),
                yaw_gain_rate=float(s.guidance_frg_yaw_gain_rate),
                yaw_gain_int=float(s.guidance_frg_yaw_gain_int),
                yaw_outer_integrator_rad=float(
                    s.guidance_frg_yaw_outer_integrator_rad
                ),
                yaw_attitude_term_rad=float(
                    s.guidance_frg_yaw_attitude_term_rad
                ),
                yaw_rate_term_rad=float(s.guidance_frg_yaw_rate_term_rad),
                yaw_inner_integrator_term_rad=float(
                    s.guidance_frg_yaw_inner_integrator_term_rad
                ),
                yaw_output_pre_rotation_rad=float(
                    s.guidance_frg_yaw_output_pre_rotation_rad
                ),
                yaw_equation_sum_rad=float(
                    s.guidance_frg_yaw_equation_sum_rad
                ),
                yaw_equation_residual_rad=float(
                    s.guidance_frg_yaw_equation_residual_rad
                ),
                yaw_command_limit_rad=float(
                    s.guidance_frg_yaw_command_limit_rad
                ),
            )
        return GncGuidanceTraceOut(
            mode=int(s.guidance_mode),
            accel_cmd_raw_ned=list(
                getattr(s, "guidance_accel_cmd_raw_ned", (0.0, 0.0, 0.0))
            ),
            has_accel_cmd_raw=bool(
                getattr(s, "guidance_has_accel_cmd_raw", False)
            ),
            accel_cmd_limited=bool(
                getattr(s, "guidance_accel_cmd_limited", False)
            ),
            accel_cmd_ned=list(s.guidance_accel_cmd_ned),
            has_accel_cmd=bool(s.guidance_has_accel_cmd),
            quat_cmd=list(s.guidance_quat_cmd),
            has_quat_cmd=bool(s.guidance_has_quat_cmd),
            omega_cmd=list(s.guidance_omega_cmd),
            has_omega_cmd=bool(s.guidance_has_omega_cmd),
            thrust_cmd=float(s.guidance_thrust_cmd),
            has_thrust_cmd=bool(s.guidance_has_thrust_cmd),
            los_los_rate=list(s.guidance_los_los_rate),
            has_los_los_rate=bool(s.guidance_has_los_los_rate),
            time_to_go=float(s.guidance_time_to_go),
            has_time_to_go=bool(s.guidance_has_time_to_go),
            angular_accel_cmd_raw_body=list(
                getattr(s, "guidance_angular_accel_cmd_raw_body", (0.0, 0.0, 0.0))
            ),
            has_angular_accel_cmd_raw=bool(
                getattr(s, "guidance_has_angular_accel_cmd_raw", False)
            ),
            angular_accel_cmd_limited=bool(
                getattr(s, "guidance_angular_accel_cmd_limited", False)
            ),
            angular_accel_cmd_body=list(s.guidance_angular_accel_cmd_body),
            has_angular_accel_cmd=bool(s.guidance_has_angular_accel_cmd),
            fin_cmd_direct=list(
                getattr(s, "guidance_fin_cmd_direct", (0.0, 0.0, 0.0, 0.0))
            ),
            has_fin_cmd_direct=bool(
                getattr(s, "guidance_has_fin_cmd_direct", False)
            ),
            alt_setpoint_m=float(getattr(s, "guidance_alt_setpoint_m", 0.0)),
            has_alt_setpoint=bool(
                getattr(s, "guidance_has_alt_setpoint", False)
            ),
            alt_datum_m=float(getattr(s, "guidance_alt_datum_m", 0.0)),
            air_alt_msl_offset_m=float(
                getattr(s, "guidance_air_alt_msl_offset_m", 0.0)
            ),
            diagnostic_kind=int(s.guidance_diag_kind),
            is_augmented_pn=bool(s.guidance_is_augmented_pn),
            los_filter_rejections=int(s.guidance_los_filter_rejections),
            has_min_range=bool(s.guidance_has_min_range),
            min_range_m=float(s.guidance_min_range_m),
            has_opn_diagnostics=bool(s.guidance_has_opn_diagnostics),
            opn_t_go=float(s.guidance_opn_t_go),
            opn_closing_speed=float(s.guidance_opn_closing_speed),
            opn_zem=list(s.guidance_opn_zem),
            has_bang_bang_diagnostics=bool(
                getattr(s, "guidance_has_bang_bang_diagnostics", False)
            ),
            bang_bang_switching_surface=list(
                getattr(s, "guidance_bang_bang_switching_surface", (0.0, 0.0, 0.0))
            ),
            bang_bang_axis_state=list(
                getattr(s, "guidance_bang_bang_axis_state", (0, 0, 0))
            ),
            has_los_rate_diagnostics=bool(
                getattr(s, "guidance_has_los_rate_diagnostics", False)
            ),
            los_rate_filter_enabled=bool(
                getattr(s, "guidance_los_rate_filter_enabled", False)
            ),
            los_rate_filter_cutoff_hz=float(
                getattr(s, "guidance_los_rate_filter_cutoff_hz", 0.0)
            ),
            los_rate_raw_ned=list(
                getattr(s, "guidance_los_rate_raw_ned", (0.0, 0.0, 0.0))
            ),
            los_rate_filtered_ned=list(
                getattr(s, "guidance_los_rate_filtered_ned", (0.0, 0.0, 0.0))
            ),
            has_impact_angle_diagnostics=bool(
                getattr(s, "guidance_has_impact_angle_diagnostics", False)
            ),
            impact_gamma_rad=float(getattr(s, "guidance_impact_gamma_rad", 0.0)),
            impact_gamma_desired_rad=float(
                getattr(s, "guidance_impact_gamma_desired_rad", 0.0)
            ),
            impact_gamma_error_rad=float(
                getattr(s, "guidance_impact_gamma_error_rad", 0.0)
            ),
            impact_pn_accel_ned=list(
                getattr(s, "guidance_impact_pn_accel_ned", (0.0, 0.0, 0.0))
            ),
            impact_correction_accel_ned=list(
                getattr(
                    s,
                    "guidance_impact_correction_accel_ned",
                    (0.0, 0.0, 0.0),
                )
            ),
            has_smc_guidance_diagnostics=bool(
                getattr(s, "guidance_has_smc_guidance_diagnostics", False)
            ),
            smc_sliding_surface=list(
                getattr(s, "guidance_smc_sliding_surface", (0.0, 0.0, 0.0))
            ),
            smc_boundary_output=list(
                getattr(s, "guidance_smc_boundary_output", (0.0, 0.0, 0.0))
            ),
            smc_outside_boundary_layer=bool(
                getattr(s, "guidance_smc_outside_boundary_layer", False)
            ),
            has_igc_diagnostics=bool(
                getattr(s, "guidance_has_igc_diagnostics", False)
            ),
            igc_predicted_miss_ned=list(
                getattr(s, "guidance_igc_predicted_miss_ned", (0.0, 0.0, 0.0))
            ),
            igc_augmented_state=list(
                getattr(s, "guidance_igc_augmented_state", (0.0,) * 6)
            ),
            has_program=bool(s.guidance_has_program),
            program_active_index=int(s.guidance_program_active_index),
            program_segment_count=int(s.guidance_program_segment_count),
            program_active_guard=int(s.guidance_program_active_guard),
            program_active_guard_value=_finite(
                s.guidance_program_active_guard_value),
            program_last_transition_guard=int(
                s.guidance_program_last_transition_guard),
            program_last_transition_value=_finite(
                s.guidance_program_last_transition_value),
            program_calculating_mask=int(
                s.guidance_program_calculating_mask),
            program_authority_index=int(s.guidance_program_authority_index),
            program_reference_epoch=int(s.guidance_program_reference_epoch),
            program_preactivation_policy=int(
                s.guidance_program_preactivation_policy),
            program_effective_output_domains=effective_domains,
            program_effective_output_composition=effective_composition,
            program_reference_output_domains=reference_domains,
            controller_selected_output_domains=selected_control_domains,
            oracle_realization_output_domains=oracle_realization_domains,
            program_blending=bool(s.guidance_program_blending),
            program_blend_from_index=int(
                s.guidance_program_blend_from_index),
            program_blend_to_index=int(s.guidance_program_blend_to_index),
            program_blend_alpha=float(s.guidance_program_blend_alpha),
            program_transition_blocked=bool(
                s.guidance_program_transition_blocked),
            frg_reference=frg_reference,
        )


class GncControlTraceOut(BaseModel):
    moment_body: List[float] = Field(default_factory=list, **audience("expert"))
    force_body: List[float] = Field(default_factory=list, **audience("expert"))
    saturated: bool = Field(False, **audience("expert"))
    has_rcs_request: bool = Field(False, **audience("expert"))
    rcs_request_count: int = Field(0, **audience("expert"))
    rcs_request_l1: float = Field(0.0, **audience("expert"))
    diagnostic_kind: int = Field(0, **audience("expert"))
    has_pid_integrators: bool = Field(False, **audience("expert"))
    omega_integrator: List[float] = Field(default_factory=list, **audience("expert"))
    attitude_integrator: List[float] = Field(default_factory=list, **audience("expert"))
    has_lqr_diagnostics: bool = Field(False, **audience("expert"))
    lqr_gain_rows: int = Field(0, **audience("expert"))
    lqr_gain_cols: int = Field(0, **audience("expert"))
    lqr_gain_fro_norm: float = Field(0.0, **audience("expert"))
    lqr_cost_trace: float = Field(0.0, **audience("expert"))
    lqr_dare_iterations: int = Field(0, **audience("expert"))
    has_sliding_diagnostics: bool = Field(False, **audience("expert"))
    sliding_surface: List[float] = Field(default_factory=list, **audience("expert"))
    unsat_moment_body: List[float] = Field(default_factory=list, **audience("expert"))
    has_mpc_diagnostics: bool = Field(False, **audience("expert"))
    mpc_iterations: int = Field(0, **audience("expert"))
    mpc_converged: bool = Field(True, **audience("expert"))
    mpc_primal_residual: float = Field(0.0, **audience("expert"))
    mpc_dual_residual: float = Field(0.0, **audience("expert"))
    mpc_solution_l1: float = Field(0.0, **audience("expert"))
    has_hinf_diagnostics: bool = Field(False, **audience("expert"))
    hinf_controller_order: int = Field(0, **audience("expert"))
    hinf_state_l1: float = Field(0.0, **audience("expert"))
    # J-GNC-GAINTRACE — live individual feedback gains applied this tick. The
    # labels are resolved from `diagnostic_kind` + index on the UI side.
    has_active_gains: bool = Field(False, **audience("expert"))
    active_gain_count: int = Field(0, **audience("expert"))
    active_gains: List[float] = Field(default_factory=list, **audience("expert"))

    @staticmethod
    def from_sample(s) -> "GncControlTraceOut":
        return GncControlTraceOut(
            moment_body=list(s.control_moment_body),
            force_body=list(s.control_force_body),
            saturated=bool(s.control_saturated),
            has_rcs_request=bool(s.control_has_rcs_request),
            rcs_request_count=int(s.control_rcs_request_count),
            rcs_request_l1=float(s.control_rcs_request_l1),
            diagnostic_kind=int(s.control_diag_kind),
            has_pid_integrators=bool(s.control_has_pid_integrators),
            omega_integrator=list(s.control_omega_integrator),
            attitude_integrator=list(s.control_attitude_integrator),
            has_lqr_diagnostics=bool(s.control_has_lqr_diagnostics),
            lqr_gain_rows=int(s.control_lqr_gain_rows),
            lqr_gain_cols=int(s.control_lqr_gain_cols),
            lqr_gain_fro_norm=float(s.control_lqr_gain_fro_norm),
            lqr_cost_trace=float(s.control_lqr_cost_trace),
            lqr_dare_iterations=int(s.control_lqr_dare_iterations),
            has_sliding_diagnostics=bool(s.control_has_sliding_diagnostics),
            sliding_surface=list(s.control_sliding_surface),
            unsat_moment_body=list(s.control_unsat_moment_body),
            has_mpc_diagnostics=bool(s.control_has_mpc_diagnostics),
            mpc_iterations=int(s.control_mpc_iterations),
            mpc_converged=bool(s.control_mpc_converged),
            mpc_primal_residual=float(s.control_mpc_primal_residual),
            mpc_dual_residual=float(s.control_mpc_dual_residual),
            mpc_solution_l1=float(s.control_mpc_solution_l1),
            has_hinf_diagnostics=bool(s.control_has_hinf_diagnostics),
            hinf_controller_order=int(s.control_hinf_controller_order),
            hinf_state_l1=float(s.control_hinf_state_l1),
            has_active_gains=bool(s.control_has_active_gains),
            active_gain_count=int(s.control_active_gain_count),
            active_gains=[
                float(g)
                for g in list(s.control_active_gains)[: int(s.control_active_gain_count)]
            ],
        )


class GncActuatorTraceOut(BaseModel):
    fin_cmd: List[float] = Field(default_factory=list, **audience("expert"))
    tvc_gimbal: List[float] = Field(default_factory=list, **audience("expert"))
    rcs_pulse_count: int = Field(0, **audience("expert"))
    rcs_pulse_l1: float = Field(0.0, **audience("expert"))

    @staticmethod
    def from_sample(s) -> "GncActuatorTraceOut":
        return GncActuatorTraceOut(
            fin_cmd=list(s.actuator_fin_cmd),
            tvc_gimbal=[
                float(s.actuator_tvc_gimbal_pitch),
                float(s.actuator_tvc_gimbal_yaw),
            ],
            rcs_pulse_count=int(s.actuator_rcs_pulse_count),
            rcs_pulse_l1=float(s.actuator_rcs_pulse_l1),
        )


class GncActualTraceOut(BaseModel):
    fin_deflections: List[float] = Field(default_factory=list, **audience("expert"))
    fin_pos_saturated: List[bool] = Field(default_factory=list, **audience("expert"))
    fin_rate_saturated: List[bool] = Field(default_factory=list, **audience("expert"))
    any_saturated: bool = Field(False, **audience("expert"))
    motor_anomaly: bool = Field(False, **audience("expert"))
    mach: float = Field(0.0, **audience("expert"))
    dynamic_pressure: float = Field(0.0, **audience("expert"))
    alpha: float = Field(0.0, **audience("expert"))
    beta: float = Field(0.0, **audience("expert"))
    CA: float = Field(0.0, **audience("expert"))
    CN: float = Field(0.0, **audience("expert"))
    CM: float = Field(0.0, **audience("expert"))
    CM_static: float = Field(0.0, **audience("expert"))
    CM_damping: float = Field(0.0, **audience("expert"))
    CM_control: float = Field(0.0, **audience("expert"))
    CM_reference_transfer: float = Field(0.0, **audience("expert"))
    forces_body: List[float] = Field(default_factory=list, **audience("expert"))
    moments_body: List[float] = Field(default_factory=list, **audience("expert"))
    # J-GNC-HINGE — per-fin hinge moment (N·m) this tick: M_h_i = q̄·coeff·δ_i.
    has_hinge_moment: bool = Field(False, **audience("expert"))
    hinge_moment_per_fin_Nm: List[float] = Field(
        default_factory=list, **audience("expert")
    )

    @staticmethod
    def from_sample(s) -> "GncActualTraceOut":
        return GncActualTraceOut(
            fin_deflections=list(s.actual_fin_deflections),
            fin_pos_saturated=list(s.fin_pos_saturated),
            fin_rate_saturated=list(s.fin_rate_saturated),
            any_saturated=bool(s.any_saturated),
            motor_anomaly=bool(s.motor_anomaly),
            mach=float(s.mach),
            dynamic_pressure=float(s.dynamic_pressure),
            alpha=float(s.alpha),
            beta=float(s.beta),
            CA=float(s.CA),
            CN=float(s.CN),
            CM=float(s.CM),
            CM_static=float(s.CM_static),
            CM_damping=float(s.CM_damping),
            CM_control=float(s.CM_control),
            CM_reference_transfer=float(s.CM_reference_transfer),
            forces_body=list(s.forces_body),
            moments_body=list(s.moments_body),
            has_hinge_moment=bool(s.has_hinge_moment),
            hinge_moment_per_fin_Nm=list(s.hinge_moment_per_fin_Nm)
            if bool(s.has_hinge_moment)
            else [],
        )


class GncTraceSampleOut(BaseModel):
    tick: int = Field(..., **audience("expert"))
    t: float = Field(
        ...,
        description="Plant state time after the simulator step.",
        **audience("expert"),
    )
    gnc_input_time_s: float = Field(
        ...,
        description=(
            "Time stamp of the navigation state consumed by guidance/control "
            "for this row; normally one integration step before plant time."
        ),
        **audience("expert"),
    )
    flight_phase: int = Field(..., **audience("expert"))
    nav_fired: bool = Field(..., **audience("expert"))
    guidance_fired: bool = Field(..., **audience("expert"))
    control_fired: bool = Field(..., **audience("expert"))
    allocation_fired: bool = Field(..., **audience("expert"))
    tick_us: float = Field(..., **audience("expert"))
    keep_running: bool = Field(..., **audience("expert"))
    sat_flag: bool = Field(..., **audience("expert"))
    allocator_saturation_available: bool = Field(False, **audience("expert"))
    allocator_saturated: bool = Field(False, **audience("expert"))
    nav: GncNavTraceOut = Field(..., **audience("expert"))
    guidance: GncGuidanceTraceOut = Field(..., **audience("expert"))
    control: GncControlTraceOut = Field(..., **audience("expert"))
    actuator: GncActuatorTraceOut = Field(..., **audience("expert"))
    actual: GncActualTraceOut = Field(..., **audience("expert"))

    @staticmethod
    def from_sample(s) -> "GncTraceSampleOut":
        return GncTraceSampleOut(
            tick=int(s.tick),
            t=float(s.t),
            gnc_input_time_s=float(s.gnc_input_time_s),
            flight_phase=int(s.flight_phase),
            nav_fired=bool(s.nav_fired),
            guidance_fired=bool(s.guidance_fired),
            control_fired=bool(s.control_fired),
            allocation_fired=bool(s.allocation_fired),
            tick_us=float(s.tick_us),
            keep_running=bool(s.keep_running),
            sat_flag=bool(s.sat_flag),
            allocator_saturation_available=bool(
                getattr(s, "allocator_saturation_available", False)
            ),
            allocator_saturated=bool(
                getattr(s, "allocator_saturated", False)
            ),
            nav=GncNavTraceOut.from_sample(s),
            guidance=GncGuidanceTraceOut.from_sample(s),
            control=GncControlTraceOut.from_sample(s),
            actuator=GncActuatorTraceOut.from_sample(s),
            actual=GncActualTraceOut.from_sample(s),
        )


class GuidanceProgramEffectiveSegment(BaseModel):
    """One segment of the effective guidance program summary (plan §5.5).

    Combines the AUTHORED segment (``law_id`` / ``guard`` / ``guard_value``)
    with the OBSERVED activation window read back from the closed-loop trace:
    when the sequencer activated this step (``activated_at_s`` +
    ``activated_at_flight_phase``) and when it exited (the moment the NEXT
    segment activated). ``exited_*`` is None when the segment ran to
    end-of-flight (still active at the final tick) or never activated — a
    None exit is honest, not a fabricated end (Rule #36).
    """
    index: int = Field(..., ge=0, **audience("operator"))
    law_id: str = Field(..., **audience("operator"))
    possible_output_domains: List[GuidanceOutputDomainName] = Field(
        default_factory=list, **audience("operator")
    )
    effective_output_domains: Optional[List[GuidanceOutputDomainName]] = Field(
        None, **audience("operator")
    )
    effective_output_composition: Optional[
        GuidanceOutputCompositionName
    ] = Field(None, **audience("operator"))
    reference_output_domains: Optional[List[GuidanceOutputDomainName]] = Field(
        None, **audience("operator")
    )
    guard: str = Field(..., **audience("operator"))
    guard_value: Optional[float] = Field(None, **audience("operator"))
    activated_at_s: Optional[float] = Field(None, **audience("operator"))
    activated_at_flight_phase: Optional[int] = Field(None, **audience("operator"))
    exited_at_s: Optional[float] = Field(None, **audience("operator"))
    exited_at_flight_phase: Optional[int] = Field(None, **audience("operator"))


class GuidanceProgramEffective(BaseModel):
    """Plan §5.5 — compact diagnostic summary of the guidance program that
    ACTUALLY drove the run.

    Distinct from the per-tick ``gnc_trace``: this is the per-segment
    activation summary the operator reads to confirm WHICH authored step ran,
    WHEN, and at which flight phase — so the run result can show the real
    flight phase (e.g. ExoatmCoast) separately from the active guidance step
    (plan §4.4/§6.5).

    ``source``:
      - ``authored``           — the run carried an explicit
                                 ``guidance_program`` (UI templates also land
                                 here: the wizard expands a template into an
                                 authored program before sending, so the wire
                                 cannot distinguish them — see plan §3.3).
      - ``single_law_default`` — no program; a single ``guidance_backend``
                                 law (or the regime-derived default chain)
                                 drove the whole flight.
    """
    source: Literal["authored", "template", "single_law_default"] = Field(
        ..., **audience("operator"))
    segments: List[GuidanceProgramEffectiveSegment] = Field(
        default_factory=list, **audience("operator"))


class AblationReport(BaseModel):
    """R3.8.8 — Final TPS state after a run with ablation enabled.

    None only when the final active stage has no ablation model. A per-stage
    model remains reportable even when the legacy rocket-level toggle is off.

    @req SR-AER-ABL-003
    """

    stage_index: int = Field(
        ...,
        ge=0,
        description=(
            "Zero-based active physical stage whose AblationModel produced "
            "this final state."
        ),
        **audience("operator"),
    )
    material: str = Field(
        ...,
        description="Authored TPS material of the active reported stage.",
        **audience("operator"),
    )
    nose_radius_m: float = Field(
        ...,
        ge=0.001,
        le=1.0,
        description=(
            "Active stage nose radius consumed by Sutton-Graves heat flux."
        ),
        **audience("operator"),
    )
    tps_thickness_mm: float = Field(
        ...,
        ge=1.0,
        le=50.0,
        description=(
            "Active stage initial TPS thickness used for fraction remaining."
        ),
        **audience("operator"),
    )
    final_mass_loss_kg: float = Field(..., **audience("operator"))
    final_recession_m: float = Field(..., **audience("operator"))
    final_cg_shift_x_m: float = Field(..., **audience("operator"))
    fraction_remaining: float = Field(
        description=(
            "1.0 = pristine TPS, 0.0 = burned through. "
            "Computed against the active stage tps_thickness_mm."
        ),
        **audience("operator"),
    )
    burn_through: bool = Field(
        description=(
            "True if recession exceeded the active stage TPS thickness "
            "during the run — that stage lost its heat shield."
        ),
        **audience("operator"),
    )


class SpinReport(BaseModel):
    """R3.8.9 — Final spin-stabilization state after a Spin-mode run.

    None on every non-Spin run so the wizard can hide the readout
    panel without an extra request.

    @req SR-AER-SPIN-005
    """

    initial_spin_rate_rad_s: float = Field(
        description="Spin rate at launch (the value seeded into the integrator).",
        **audience("operator"),
    )
    final_spin_rate_rad_s: float = Field(
        description="Spin rate at end-of-run after forward-Euler decay.",
        **audience("operator"),
    )
    final_stability_factor_sg: float = Field(
        description=(
            "Murphy gyroscopic stability factor at end-of-run. "
            "Sg ≥ 2 = stable, 1 ≤ Sg < 2 = marginal, Sg < 1 = unstable."
        ),
        **audience("operator"),
    )
    decay_fraction: float = Field(
        description=(
            "1.0 - final/initial. 0.0 = no decay, 1.0 = collapsed to zero. "
            "Computed as 0.0 when initial_spin_rate_rad_s is zero."
        ),
        **audience("operator"),
    )


class AtmosphereProvenanceReport(BaseModel):
    """J-ENV-MSIS — sealed provenance of the empirical-atmosphere profile used.

    None on legacy runs (``atmosphere_profile_id`` unset ⇒ 7-point ISA table).
    Populated when the run consumed a frozen climatology profile: it names WHICH
    table produced the numbers (model, solar/geomagnetic indices, seal, physical
    validation level) so the operator never mistakes MSIS output for ISA, and so
    a downstream sign-off can pin the exact atmosphere bytes (Rule #36/#67/#88).

    @req SR-ENV-ATM-MSIS-001
    """

    profile_id: str = Field(
        description="The atmosphere profile id consumed by this run.",
        **audience("operator"),
    )
    model: Optional[str] = Field(
        None,
        description="Atmosphere model family (e.g. 'nrlmsise00', 'us_std_1976').",
        **audience("operator"),
    )
    msis_version: Optional[str] = Field(
        None, description="MSIS model version ('2.1', or 'n/a' for ISA).",
        **audience("operator"),
    )
    wind_model: Optional[str] = Field(
        None, description="Wind model ('none' | 'simple' | 'hwm14').",
        **audience("operator"),
    )
    wind_is_estimate: Optional[bool] = Field(
        None,
        description=(
            "True iff the wind column is a heuristic ESTIMATE (simple jet-"
            "stream model), not an empirical HWM14 field (Rule #34/#36)."
        ),
        **audience("operator"),
    )
    date_utc: Optional[str] = Field(
        None, description="UTC datetime the profile was generated for.",
        **audience("operator"),
    )
    lat_deg: Optional[float] = Field(
        None, description="Geodetic latitude (deg) the profile represents.",
        **audience("operator"),
    )
    lon_deg: Optional[float] = Field(
        None, description="Longitude (deg) the profile represents.",
        **audience("operator"),
    )
    ground_altitude_m: Optional[float] = Field(
        None, description="Ground reference altitude (m) of the profile.",
        **audience("operator"),
    )
    f107: Optional[float] = Field(
        None, description="Daily F10.7 solar flux (sfu). None for ISA.",
        **audience("operator"),
    )
    f107a: Optional[float] = Field(
        None, description="81-day averaged F10.7 (sfu). None for ISA.",
        **audience("operator"),
    )
    ap: Optional[float] = Field(
        None, description="Geomagnetic Ap index. None for ISA.",
        **audience("operator"),
    )
    alt_min_m: Optional[float] = Field(
        None, description="Lowest tabulated altitude (m).",
        **audience("operator"),
    )
    alt_max_m: Optional[float] = Field(
        None, description="Highest tabulated altitude (m) — the table ceiling.",
        **audience("operator"),
    )
    row_count: Optional[int] = Field(
        None, description="Number of altitude rows in the table.",
        **audience("operator"),
    )
    physical_validation_level: Optional[str] = Field(
        None,
        description=(
            "Reality-gap ladder (Rule #95): 'climatology_msis' vs "
            "'standard_isa'."
        ),
        **audience("operator"),
    )
    evaluator: Optional[str] = Field(
        None,
        description="Runtime atmosphere evaluator selected by the profile.",
        **audience("operator"),
    )
    bundle_sha256: Optional[str] = Field(
        None,
        description="SHA-256 seal covering every runtime-consumed profile file.",
        **audience("operator"),
    )
    surface_anchor_mode: Optional[Literal["mission_launch"]] = Field(
        None,
        description="Legacy lower-atmosphere temperature anchor policy.",
        **audience("operator"),
    )
    surface_anchor_altitude_m: Optional[float] = Field(
        None,
        description="Actual mission launch altitude used to anchor the evaluator.",
        **audience("operator"),
    )
    surface_anchor_temperature_K: Optional[float] = Field(
        None,
        description="Sealed surface temperature applied at the mission anchor.",
        **audience("operator"),
    )
    sha256: Optional[str] = Field(
        None,
        description="SHA-256 seal of the profile CSV (Rule #67/#68 provenance).",
        **audience("operator"),
    )


class WindReport(BaseModel):
    """R3.x — Wind-profile telemetry surfaced after a run.

    None only when no wind source was supplied. A steady ``wind_ned`` vector is
    a first-class physical input just like a profile; echo it here so a run
    whose trajectory changed under steady wind never reports ``wind=None``.

    @req SR-AER-WIND-001
    """

    source: Literal["steady", "profile", "steady_plus_profile"] = Field(
        description=(
            "Which wind source was consumed: the steady RunRequest.wind_ned "
            "vector, an authored wind_profile, or both."
        ),
        **audience("operator"),
    )
    steady_wind_ned: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "Exact steady RunRequest.wind_ned vector consumed by the run "
            "(N,E,D m/s). Null when only a profile supplied wind."
        ),
        **audience("operator"),
    )
    profile_active: bool = Field(
        description=(
            "True iff the simulator actually consumed the supplied "
            "wind profile during this run (i.e. the profile was non-"
            "empty AND the rocket flew through at least one node)."
        ),
        **audience("operator"),
    )
    nodes_supplied: int = Field(
        ge=0,
        description="Number of altitude nodes in the request profile.",
        **audience("operator"),
    )
    max_wind_speed_m_s: float = Field(
        ge=0.0,
        description=(
            "Peak |wind_ned_total| (m/s) felt during the run. Useful "
            "for telemetry / fault correlation."
        ),
        **audience("operator"),
    )
    max_wind_altitude_m: float = Field(
        description=(
            "Altitude (m) at which the peak wind was felt. Surfaces "
            "where the jet stream actually pushed the trajectory."
        ),
        **audience("operator"),
    )


class GLoadReport(BaseModel):
    """R3.x — G-load envelope telemetry surfaced after every run.

    Populated even when ``g_load_max`` is zero (the envelope check is
    disabled but the peak is still informative). The ``violated`` flag
    records whether the configured envelope was exceeded.

    @req SR-CONS-GLOAD-001
    """

    g_load_max_configured: float = Field(
        ge=0.0,
        description="The ``g_load_max`` echoed back from the request.",
        **audience("operator"),
    )
    peak_g_load: float = Field(
        ge=0.0,
        description="Peak |a_body| / 9.80665 felt at any tick this run.",
        **audience("operator"),
    )
    peak_time_s: float = Field(
        ge=0.0,
        description="Sim time at which the peak g-load was observed.",
        **audience("operator"),
    )
    violated: bool = Field(
        description=(
            "True iff peak g-load strictly exceeded the configured ceiling. "
            "This is an evaluation result, not an in-flight command."
        ),
        **audience("operator"),
    )


class EnvelopeReport(BaseModel):
    """Structural-envelope (max-Q) + geofence telemetry.

    The mirror of :class:`GLoadReport` for the Stage 2.7 geofence +
    structural envelope. Populated on every run (peaks are informative
    even when a limit is disabled). ``violated`` fires when a configured
    limit was strictly breached; ``violation_reason`` names the first breach.

    @req SR-CONS-ENVELOPE-001
    """

    max_q_pa_configured: float = Field(
        ge=0.0, description="The ``max_q_pa`` echoed back from the request.",
        **audience("operator"),
    )
    peak_q_pa: float = Field(
        ge=0.0, description="Peak dynamic pressure q-bar (Pa) this run.",
        **audience("operator"),
    )
    geofence_max_range_m_configured: float = Field(
        ge=0.0, description="The ``geofence_max_range_m`` echoed back.",
        **audience("operator"),
    )
    peak_range_m: float = Field(
        ge=0.0, description="Peak radial horizontal distance from launch (m).",
        **audience("operator"),
    )
    geofence_max_altitude_m_configured: float = Field(
        ge=0.0, description="The ``geofence_max_altitude_m`` echoed back.",
        **audience("operator"),
    )
    peak_altitude_m: float = Field(
        description="Peak altitude above launch (m).",
        **audience("operator"),
    )
    geofence_lateral_bound_m_configured: float = Field(
        ge=0.0, description="The ``geofence_lateral_bound_m`` echoed back.",
        **audience("operator"),
    )
    peak_lateral_m: float = Field(
        ge=0.0, description="Peak |cross-track| from the launch azimuth (m).",
        **audience("operator"),
    )
    violated: bool = Field(
        description=(
            "True iff max-Q or a geofence limit was exceeded. "
            "Always false when all four limits are disabled (<= 0)."
        ),
        **audience("operator"),
    )
    violation_reason: Literal[
        "", "max_q", "geofence_range", "geofence_altitude", "geofence_lateral"
    ] = Field(
        "",
        description=(
            "First breached limit (priority max_q → range → altitude → "
            "lateral). Empty when no configured limit was breached."
        ),
        **audience("operator"),
    )


class AeroReport(BaseModel):
    """J-AER-OVR — Aero consumption telemetry surfaced after every run.

    Echoes which aero path the simulator actually consumed (override /
    catalog CSV / synthetic), the grid dimensions, and the effective
    multiplier applied. The wizard renders this so the operator can
    confirm their CSV upload + CA-multiplier choices were honoured
    (the original Page 1.7 vaporware showed *no* feedback at all).

    @req SR-AER-OVR-001 SR-AER-CAM-001
    """

    source: Literal["override", "catalog_csv", "synthetic"] = Field(
        description=(
            "Which aero path the simulator consumed: ``override`` = wizard "
            "CSV upload, ``catalog_csv`` = rocket's on-disk aero_coeffs.csv, "
            "``synthetic`` = analytical fall-back."
        ),
        **audience("operator"),
    )
    grid_mach_count: int = Field(
        ge=2,
        description="Number of unique Mach points in the consumed grid.",
        **audience("operator"),
    )
    grid_alpha_count: int = Field(
        ge=2,
        description="Number of unique angle-of-attack points.",
        **audience("operator"),
    )
    csv_path: Optional[str] = Field(
        None,
        description=(
            "Absolute path of the catalog CSV consumed (Tier 2 path). "
            "Populated only when source == 'catalog_csv'."
        ),
        **audience("operator"),
    )
    override_filename: Optional[str] = Field(
        None,
        description=(
            "Original filename of the wizard CSV upload. Populated only "
            "when source == 'override'."
        ),
        **audience("operator"),
    )
    user_ca_multiplier: float = Field(
        1.0,
        ge=0.0,
        description=(
            "Effective CA multiplier applied (after clamp). 1.0 means the "
            "operator left the advanced field at its default."
        ),
        **audience("operator"),
    )
    # J-R-AERO-1-WIRE (F-AERO-1 follow-up) — silent-clamp audit trail.
    # The C++ AerodynamicsModel counts every tick where mach_raw > mach_max_
    # AND apply_high_mach_correction == false (i.e. the table edge was hit
    # and the model silently substituted the Mach 5 slice for the operator's
    # Mach 7 cruise). Pre-J-R-AERO-1 the clamp was UNINSTRUMENTED — operators
    # saw AeroState.mach == 5.0 but no aggregate signal. Pre-J-R-AERO-1-WIRE
    # the counter existed on the model but the run loop never harvested it,
    # so the wizard had no surface. This field closes that wire (Rule #16
    # runtime reach + Rule #36 output provenance + Rule #13 fail-loud-able).
    # When > 0 + sandbox mode: `RunResponse.warnings` carries an `error`-
    # severity advisory (`code: aero-envelope-exceeded`). When > 0 + strict
    # mode (`RunRequest.strict_physics_check=True`): the run aborts with
    # HTTP 422 (the existing R7.34 strict-physics pattern; nothing new wire).
    # @req SR-AER-ENV-EXCEEDED-001 Rule #13 Rule #16 Rule #36
    envelope_exceeded_count: int = Field(
        0,
        ge=0,
        description=(
            "Number of integration ticks where the aero table was clamped "
            "silently because mach_raw exceeded the table's Mach max AND "
            "the high-Mach correction layer was disabled. 0 = the run "
            "stayed inside the tabulated envelope (no fidelity loss). "
            ">0 = the simulator returned CN/CM/CA force at table edge "
            "instead of at mach_raw — the result is suspect at hypersonic "
            "speeds. Wizard renders a banner in Stage 4 Verify (Page42); "
            "strict_physics_check escalates to HTTP 422."
        ),
        **audience("operator"),
    )
    grid_mach_max: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Mach upper bound of the consumed aero grid (m/s ratio). "
            "Populated alongside envelope_exceeded_count so the wizard "
            "can show 'clamped at Mach X' without re-querying the catalog. "
            "Null when the aero model is not available (defensive)."
        ),
        **audience("operator"),
    )
    # J-ACCELCAP-MIXMATRIX (2026-07-10) — fin-control-effectiveness echo so
    # the wizard's mixing-matrix card can render the ACTUAL per-radian control
    # slopes the simulator consumed (Rule #36 output provenance — the numbers
    # come from the run's own AeroSourceReport, not a design re-estimate). Pre-
    # J-ACCELCAP-MIXMATRIX the mixing matrix showed NOTHING (no layout, no
    # effectiveness, not even read-only); these fields make the inverse-mixer
    # the operator authored auditable. All ``None``/``False`` when the run used
    # synthetic / 3-D / missing fin tables (Rule #20 bit-exact — the fins were
    # inert anyway) so the card shows an honest "no live fin table" note.
    # @req SR-AER-FINEFF-001 Rule #36 Rule #16
    fin_control_live: bool = Field(
        False,
        description=(
            "True when the run loaded fin_deflection_coeffs.csv into the aero "
            "model so fin deflections produced real control moments. False = "
            "synthetic / 3-D / missing fin table ⇒ fins were inert; the mixing "
            "matrix card shows a 'no live fin table' note."
        ),
        **audience("operator"),
    )
    fin_drag_live: bool = Field(
        False,
        description=(
            "True when the run loaded fin_deflection_drag.csv and the C++ "
            "aero model added per-fin CAD to axial force. False means the "
            "optional table was absent and no deflection drag was added."
        ),
        **audience("operator"),
    )
    fin_hinge_moment_live: bool = Field(
        False,
        description=(
            "True when CH-DEF reached the C++ per-fin hinge-load channel. "
            "The value is actuator-load truth and is not added to the body "
            "moment."
        ),
        **audience("operator"),
    )
    fin_drag_mach_count: int = Field(
        0, ge=0,
        description="Mach-axis size of the consumed CAD table; 0 when absent.",
        **audience("operator"),
    )
    fin_drag_delta_count: int = Field(
        0, ge=0,
        description="Deflection-axis size of the consumed CAD table; 0 when absent.",
        **audience("operator"),
    )
    fin_cm_delta_per_rad: Optional[float] = Field(
        None,
        description=(
            "Pitch control effectiveness ∂Cm/∂δ [1/rad] the FinAllocator "
            "inverse-mixer was matched to (−ve on a tail airframe). Null when "
            "fin_control_live is False."
        ),
        **audience("operator"),
    )
    fin_cn_delta_per_rad: Optional[float] = Field(
        None,
        description=(
            "Source-deck normal-force effectiveness Cnd [1/rad]. This is a "
            "force derivative, not the canonical body-yaw moment derivative. "
            "Null when fin_control_live is False."
        ),
        **audience("operator"),
    )
    fin_yaw_moment_delta_per_rad: Optional[float] = Field(
        None,
        description=(
            "Canonical body-yaw moment effectiveness ∂Cn_body/∂δ_yaw "
            "[1/rad] used by the FinAllocator. Under the canonical source-deck "
            "contract this is -Cmd because body +Z equals source -Y. Null "
            "when fin_control_live is False."
        ),
        **audience("operator"),
    )
    fin_cl_delta_per_rad: Optional[float] = Field(
        None,
        description=(
            "Direct roll control effectiveness ∂Cll/∂δ_roll [1/rad] the "
            "allocator inverts roll with (signed). Null when the airframe has "
            "no usable roll authority (roll leg stays inert)."
        ),
        **audience("operator"),
    )
    s_ref_m2: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Reference area [m²] the moment coefficients are normalised to. "
            "The mixing-matrix loop gain uses the SAME s_ref the aero uses. "
            "Null when fin_control_live is False."
        ),
        **audience("operator"),
    )
    d_ref_m: Optional[float] = Field(
        None,
        ge=0.0,
        description=(
            "Reference length [m] the moment coefficients are normalised to. "
            "Null when fin_control_live is False."
        ),
        **audience("operator"),
    )


class PropulsionReport(BaseModel):
    """J-R3.7.4 — Pre-baked-burn telemetry surfaced after every run.

    Populated only when ``propulsion_override`` was set (i.e. the run
    used a liquid or hybrid engine). On legacy solid runs this is
    ``None`` so the wizard can hide the panel without an extra request.

    @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-THROTTLE-001
    """

    kind: Literal[
        "liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"
    ] = Field(
        description="Engine kind echoed from the request.",
        **audience("operator"),
    )
    burn_time_s: float = Field(
        description=(
            "Effective burn time (s) — span between the first and last "
            "samples where thrust > 1 N. For Liquid this includes the "
            "slewed throttle ramp; for Hybrid it captures regression-rate "
            "acceleration."
        ),
        **audience("operator"),
    )
    total_impulse_Ns: float = Field(
        description=(
            "∫F dt over the bake (N·s). Trapezoidal integration of the "
            "thrust curve the engine actually produced."
        ),
        **audience("operator"),
    )
    avg_thrust_sl_N: float = Field(
        description=(
            "Sea-level average thrust (N). The curve recorded into "
            "PropulsionModel; vacuum thrust is recovered via the nozzle "
            "exit-area altitude correction below."
        ),
        **audience("operator"),
    )
    avg_isp_s: float = Field(
        description=(
            "Burn-averaged specific impulse (s). Computed as "
            "I_total / (Δm · g0); reflects the engine's real Isp(t) "
            "averaged over the burn, not the nominal design point."
        ),
        **audience("operator"),
    )
    nozzle_exit_area_m2: float = Field(
        description=(
            "Effective nozzle exit area (m²) the Simulator uses for "
            "altitude correction. Derived from the SL/vac thrust split "
            "in the spec; matches the textbook "
            "F_alt = F_SL + (P_SL - P_amb)·A_exit convention."
        ),
        **audience("operator"),
    )
    propellant_consumed_kg: float = Field(
        description=(
            "Total propellant mass consumed over the bake (kg). For "
            "Hybrid this is fuel + oxidizer combined."
        ),
        **audience("operator"),
    )
    propellant_initial_kg: float = Field(
        description=(
            "Total propellant mass loaded before ignition (kg). For "
            "Hybrid this is fuel + oxidizer combined."
        ),
        **audience("operator"),
    )
    reached_steady_state: bool = Field(
        description=(
            "Liquid: True once the slewed throttle settles within 5% "
            "of the commanded value. Hybrid: always True (no slew). "
            "False on Liquid only when the engine depleted before the "
            "slew could finish."
        ),
        **audience("operator"),
    )
    burned_to_grain_outer: bool = Field(
        False,
        description=(
            "Hybrid only: True when the grain port reached the outer "
            "radius before oxidizer ran out (i.e. the fuel grain "
            "was the limiting consumable). False on every Liquid run."
        ),
        **audience("operator"),
    )
    # J-R3.7.4-THROTTLE — profile-aware telemetry (Liquid only). On
    # scalar-throttle Liquid runs and on every Hybrid run, these stay
    # at their defaults so the legacy Stage-4 panel does not change.
    used_throttle_profile: bool = Field(
        False,
        description=(
            "Liquid only: True when the run consumed a time-indexed "
            "`throttle_profile` instead of the legacy scalar "
            "`throttle_command`. False on scalar runs and on every "
            "Hybrid run."
        ),
        **audience("operator"),
    )
    profile_waypoints: int = Field(
        0,
        description=(
            "Liquid only: number of profile waypoints consumed (0 on "
            "scalar runs). Useful for the operator to confirm the "
            "wire-shape arrived intact."
        ),
        **audience("operator"),
    )
    min_throttle_commanded: float = Field(
        0.0,
        description=(
            "Liquid + profile only: minimum throttle the profile ever "
            "asked for. Compared against `spec.min_throttle` lets the "
            "operator see whether the engine was ever asked to cut."
        ),
        **audience("operator"),
    )
    max_throttle_commanded: float = Field(
        0.0,
        description=(
            "Liquid + profile only: maximum throttle the profile ever "
            "asked for. Compared against `spec.max_throttle` lets the "
            "operator see whether the profile saturated the engine."
        ),
        **audience("operator"),
    )
    cutoff_below_min_throttle_count: int = Field(
        0,
        description=(
            "Liquid + profile only: number of pre-bake ticks at which "
            "the profile commanded a non-zero throttle below "
            "`spec.min_throttle`. The engine cuts off in those ticks; "
            "a non-zero value flags an unrealisable mission profile."
        ),
        **audience("operator"),
    )


# ---------------------------------------------------------------------------
# J-R3.6.6 — Seeker request / response Pydantic.
#
# Mirror of the C++ ``SeekerSpec`` (``core_cpp/include/jihad/gnc/
# seeker_model.hpp``). Field-level invariants surface as 422 from
# the server before any C++ allocation happens; the same checks
# repeat inside ``seeker_factory.build_seeker_spec`` for callers
# that bypass the Pydantic layer (e.g. unit tests).
#
# @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
# ---------------------------------------------------------------------------
class TargetPose(BaseModel):
    """Target pose in the NED-launch frame.

    The seeker analyser walks ``sim.history`` (which is in NED-launch
    coordinates) and computes the line-of-sight body-frame vector at
    every tick. A static target is the common case for tactical
    fixed-ground engagements; ``velocity_ned`` is honoured by the
    C++ ``SeekerModel`` for moving-target LOS-rate math.
    """

    position_ned: List[float] = Field(
        description=(
            "Target position (NED launch frame, metres). Three "
            "components — N (down-range), E (cross-range), D (depth)."
        ),
        **audience("operator"),
    )
    velocity_ned: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        description=(
            "Target velocity (NED, m/s). Zero ⇒ static target."
        ),
        **audience("operator"),
    )
    acceleration_ned: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        description=(
            "MAJOR-D (Zarchan Ch.3) — target acceleration (NED, m/s²). The "
            "constant target maneuver is the CENTREPIECE disturbance of the "
            "homing-loop analysis (the 3-g step target maneuver). The runner "
            "propagates the target with constant-acceleration kinematics "
            "(pos += v·t + ½·a·t², vel += a·t) via ``target_state_at`` and "
            "APN consumes ``accel_ned`` directly for its feed-forward term. "
            "Zero ⇒ constant-velocity (or static) target."
        ),
        **audience("operator"),
    )
    moving: bool = Field(
        False,
        description=(
            "Hint that the target is moving — passed through to "
            "``TargetState.moving`` for guidance backends that branch "
            "on this. The seeker analyser itself uses ``velocity_ned`` "
            "directly. The server forces this True when velocity OR "
            "acceleration is non-zero (so a maneuver is never silently "
            "treated as static — Rule #16)."
        ),
        **audience("operator"),
    )
    maneuver_kind: Literal["constant", "weave", "vertical_s"] = Field(
        "constant",
        description=(
            "Zarchan Ch.6 'Practical Evasive Maneuvers' — how the "
            "``acceleration_ned`` AMPLITUDE is shaped over time inside "
            "``target_state_at`` (Rule #16 reach). ``constant`` = the Ch.5 "
            "step disturbance (frozen accel, legacy bit-exact). ``weave`` = "
            "barrel-roll A·sin(ω·t) (sweeps ±max-g). ``vertical_s`` = the "
            "square-wave A·sign(sin ω·t) (always at max-g, sign flips each "
            "half-period — Ch.6's worst PRACTICAL evasive maneuver). The "
            "time-varying kinds induce far more miss than ``constant`` — so a "
            "constant-only run is an OPTIMISTIC bound (J-R7.CH6.1). Ramp / "
            "parabolic / optimal roll-reversal stay design-only (binomial "
            "adjoint tools) — Ch.6 classes them as analysis disturbances / "
            "'unrealistic' (the optimal one needs a-priori t_go)."
        ),
        **audience("operator"),
    )
    maneuver_freq_rad_s: float = Field(
        0.0,
        ge=0.0,
        le=10.0,
        description=(
            "Angular frequency ω (rad/s) for ``weave`` / ``vertical_s`` "
            "(ignored for ``constant``). Ch.6's barrel-roll / Vertical-S "
            "example uses ω = 1 rad/s (period ≈ 6.28 s); the upper bound 10 "
            "rad/s keeps the maneuver physiologically plausible (Rule #32). "
            "Required > 0 when ``maneuver_kind`` is periodic."
        ),
        **audience("operator"),
    )

    @field_validator("position_ned", "velocity_ned", "acceleration_ned")
    @classmethod
    def _three_finite(cls, v: List[float]) -> List[float]:
        if len(v) != 3:
            raise ValueError("must be exactly 3 components (N, E, D)")
        for x in v:
            if not math.isfinite(x):
                raise ValueError("must be finite")
        return v

    @model_validator(mode="after")
    def _periodic_needs_frequency(self) -> "TargetPose":
        # Rule #13 (fail-loud) + Rule #32: a periodic maneuver with ω ≤ 0 would
        # silently degrade to a constant disturbance (the C++ guards it, but the
        # operator's intent is then quietly dropped). Reject it at the wire.
        if self.maneuver_kind != "constant" and not (self.maneuver_freq_rad_s > 0.0):
            raise ValueError(
                f"maneuver_kind='{self.maneuver_kind}' requires "
                "maneuver_freq_rad_s > 0 (the barrel-roll / Vertical-S angular "
                "frequency ω)"
            )
        return self


class SeekerLosNoise(BaseModel):
    """Realistic homing-loop seeker LOS-rate noise (Zarchan Ch.7).

    When set, the closed-loop runner replaces the guidance law's IDEAL
    geometric line-of-sight rate (computed from truth) with a noisy seeker
    measurement passed through the Zarchan Ch.7 TWO-STATE fading-memory filter
    (Table 7.1) — the seeker → fading-memory filter → proportional-navigation
    chain of the textbook homing loop. This makes the simulated miss reflect
    real seeker imperfection instead of an optimistic noise-free LOS rate.

    J-R7.CH7.1 — the estimator is the two-state (û, û̇) fading-memory filter
    (memory factor ``filter_beta``), NOT the previous "explicit finite
    difference of the noisy LOS + first-order IIR" pair. The two-state filter
    never differentiates the noisy measurement, so its rate noise is bounded by
    β and a constant LOS rate is tracked with zero steady-state lag.

    Distinct from ``seeker_override`` (the post-run acquisition / SNR / FOV
    analyser): this drives the *guidance command* live, in the tick loop.
    ``None`` ⇒ ideal geometric LOS rate (bit-exact legacy path).

    @req SR-SIM-SEEKER-LOS-001 SR-SIM-SEEKER-LOS-003 Rule #16 Rule #20
    """

    angle_noise_sigma_mrad: float = Field(
        0.0,
        ge=0.0,
        le=100.0,
        description=(
            "Per-sample white-noise one-sigma on the line-of-sight angle "
            "(milliradians). Typical tactical seeker: 0.1-2 mrad. 0 ⇒ no "
            "white noise (the β=0 finite-difference corner still differs "
            "slightly from the analytic ideal — that is discretisation, not "
            "noise)."
        ),
        **audience("operator"),
    )
    angle_bias_sigma_mrad: float = Field(
        0.0,
        ge=0.0,
        le=100.0,
        description=(
            "Per-engagement constant boresight-bias one-sigma (milliradians), "
            "sampled once at the start of the run. 0 ⇒ no bias."
        ),
        **audience("operator"),
    )
    filter_beta: Optional[float] = Field(
        None,
        ge=0.0,
        lt=1.0,
        description=(
            "Zarchan Ch.7 two-state fading-memory factor β ∈ [0, 1) — the "
            "single noise/lag knob (Table 7.1: G=1−β², H=(1−β)²). β≈0.8 is the "
            "Zarchan nominal; β→1 ⇒ sluggish/maximal memory; β=0 ⇒ the "
            "finite-difference corner (NO smoothing) — a deliberate raw-seeker "
            "experiment, NOT a default. None (omitted) ⇒ smart default: the "
            "filter is MANDATORY under noise, so β defaults to 0.8 when "
            "angle_noise_sigma_mrad > 0 and to 0.0 otherwise (server "
            "gnc_factories.resolve_seeker_los_beta). Higher β = less noise + "
            "more lag (Figs 7.2-7.3). Explicit β=0 with white noise is an "
            "error-severity advisory (sandbox red banner; strict 422). "
            "Consumer: py_glue/tests/test_seeker_los_filter.py + Zarchan Ch.7 "
            "homing-loop notebooks (advanced filter tuning — smart default "
            "covers 99% of operator workflows)."
        ),
        **audience("expert"),
    )
    # J-R7.CH7.4 — Zarchan Ch.7 seeker sample rate (Hz). The seeker samples the
    # LOS at this FIXED rate, DECOUPLED from the simulator integration step
    # H (= RunRequest.dt). Zarchan ("Listing 7.1"): the dynamics integrate every
    # H while the filter updates every Ts, and "the ratio Ts/H must be a large
    # integer." The server resolves Ts = 1/rate, snaps it to the nearest integer
    # multiple of dt (resolve_seeker_los_sample_interval_s), and drives the
    # two-state filter at that fixed Ts so β's noise/lag tradeoff is independent
    # of dt. None (omitted) ⇒ the Zarchan nominal 10 Hz (Ts = 0.1 s) when a
    # seeker is active — coherent with the β = 0.8 nominal default. Lower the
    # rate / refine dt if the realized Ts/H is not a large integer.
    sample_rate_hz: Optional[float] = Field(
        None,
        ge=10.0,
        le=2000.0,
        description=(
            "Seeker LOS sample rate Ts⁻¹ (Hz), DECOUPLED from the integration "
            "step H (= dt). Zarchan Ch.7: Ts/H must be a large integer; the "
            "server snaps Ts to the nearest integer multiple of dt and warns if "
            "it differs or if Ts/H = 1 (degenerate). None ⇒ Zarchan nominal "
            "10 Hz (Ts = 0.1 s) when a seeker is active, coherent with β = 0.8. "
            "Consumer: py_glue/tests/test_seeker_los_sample_rate.py + Ch.7 "
            "homing-loop notebooks (advanced sample-rate decoupling)."
        ),
        **audience("expert"),
    )
    # J-R7.CH7.5 — Zarchan Ch.7 "Estimating Target Maneuver" (Listing 7.4).
    # When true, the closed-loop runner runs a three-state target-maneuver
    # estimator alongside the LOS filter (reusing filter_beta) and APN / Optimal
    # PN consume the ESTIMATED target acceleration instead of the truth one. The
    # estimator forms a relative-position pseudo-measurement (range × the noisy
    # LOS) and feeds the known missile acceleration to isolate the target
    # maneuver. Only the Augmented-PN family consumes it; other laws ignore it
    # (the server emits a non-blocking advisory then). Default false ⇒ APN uses
    # the truth target accel (deterministic — Rule #20).
    estimate_target_maneuver: bool = Field(
        False,
        description=(
            "Run the Zarchan Ch.7 three-state target-maneuver estimator "
            "(Listing 7.4) so Augmented PN consumes the ESTIMATED target "
            "acceleration (range × LOS pseudo-measurement + known missile "
            "accel) instead of the truth one. Default false. Only the "
            "Augmented-PN family consumes it. "
            "Consumer: py_glue/tests/test_target_maneuver_estimator.py + "
            "Zarchan Ch.7 Listing 7.4 reproductions (research toggle — "
            "operators typically work with truth-fed APN)."
        ),
        **audience("expert"),
    )
    # DEPRECATED (J-R7.CH7.1): the legacy first-order-IIR cutoff. Retained as a
    # compatibility alias so saved scenarios do not 422; bridged to β at the
    # run boundary via β = exp(−π·f_c·dt) (see app.py + DEPRECATIONS.yaml).
    # Prefer ``filter_beta``.
    filter_cutoff_hz: float = Field(
        0.0,
        ge=0.0,
        le=500.0,
        description=(
            "DEPRECATED — use filter_beta. Legacy first-order-IIR cutoff (Hz); "
            "bridged to the Zarchan Ch.7 β at the run boundary "
            "(β = exp(−π·f_c·dt)). 0 ⇒ unused."
        ),
        deprecated=True,
        **audience("deprecated"),
    )
    seed: Optional[int] = Field(
        None,
        description=(
            "RNG seed for the noise sequence (reproducible runs). None ⇒ a "
            "fixed canonical seed so the run stays deterministic (Rule #20). "
            "Consumer: py_glue/tests/test_seeker_los_noise_seed.py + Monte "
            "Carlo trial drivers (reproducibility seed — Monte Carlo overrides "
            "via base_seed + i)."
        ),
        **audience("expert"),
    )

    @field_validator(
        "angle_noise_sigma_mrad", "angle_bias_sigma_mrad", "filter_beta",
        "sample_rate_hz", "filter_cutoff_hz",
    )
    @classmethod
    def _finite(cls, v: Optional[float]) -> Optional[float]:
        # filter_beta / sample_rate_hz are Optional (None ⇒ smart default in the
        # resolvers).
        if v is not None and not math.isfinite(v):
            raise ValueError("must be finite")
        return v


class SmokeScreenSpec(BaseModel):
    """One deployed smoke-screen countermeasure (J-R7.CH8.5).

    Mirrors the authorable subset of C++ ``jihad::gnc::SmokeInstance`` +
    ``SmokeSpec``. Snake_case keys match the TS ``SmokeScreenSpec`` (Rule #14).
    Deployed smoke attenuates the seeker LOS (Beer-Lambert); below the seeker's
    ``low_transmittance_threshold`` the LOS is opaque and the seeker loses lock.
    """

    kind: Literal["CS", "WhitePhosphorus", "HC", "DieselFog"] = Field(
        "WhitePhosphorus", description="Obscurant taxonomy (visible band).",
        **audience("operator"),
    )
    deploy_position_ned: List[float] = Field(
        ..., min_length=3, max_length=3,
        description="Cloud deploy position in the NED launch frame (m).",
        **audience("operator"),
    )
    deploy_time_s: float = Field(
        0.0, ge=-1.0e4, le=1.0e4,
        description="Deploy time (s, sim t0). Negative = pre-deployed.",
        **audience("operator"),
    )
    initial_density_kg_m3: float = Field(
        0.5, gt=0.0, le=100.0, description="Cloud-centre mass density (kg/m³).",
        **audience("operator"),
    )
    expansion_rate_m_s: float = Field(
        1.5, ge=0.0, le=100.0, description="Radial growth rate (m/s).",
        **audience("operator"),
    )
    max_radius_m: float = Field(
        30.0, gt=0.0, le=10_000.0, description="Maximum cloud radius (m).",
        **audience("operator"),
    )
    density_decay_tau_s: float = Field(
        60.0, gt=0.0, le=1.0e6, description="Density e-folding time (s).",
        **audience("operator"),
    )

    @field_validator("deploy_position_ned")
    @classmethod
    def _finite_position(cls, v: List[float]) -> List[float]:
        if not all(math.isfinite(x) for x in v):
            raise ValueError("deploy_position_ned components must be finite")
        return v


class SeekerOverride(CamelAliasModel):
    """Tactical seeker spec — drives the post-run trace analyser.

    Field semantics + defaults match the C++ ``SeekerSpec``. The
    ``kind`` is the wizard-facing discriminator and the rest is a flat
    spec dictionary (the engine doesn't care about per-kind groupings).
    """

    kind: Literal[
        "IR",
        "RFActive",
        "RFSemiActive",
        "Optical",
        "Multispectral",
    ] = Field(description="Seeker physics class.", **audience("operator"))

    # J-SEEKER-ACTIVATION — seeker "uncage" policy. The seeker stays CAGED
    # (produces no measurement, even when geometrically in FOV/range) until this
    # guard fires once on the live telemetry, then latches armed (one-way).
    # `immediate` (default) = armed from launch (LOBL ⇒ today's behaviour);
    # the conditional guards = LOAL. `range_to_go_below` uncages at slant range
    # to target (valid for the seeker — its tick has range). Built into
    # SeekerLosConfig.activation_guard (ordinal) via gnc_factories.
    activation_guard: _SEEKER_ACTIVATION_GUARD_LITERAL = Field(
        "immediate",
        description="Seeker uncage condition (LOBL='immediate'; LOAL otherwise).",
        **audience("operator"),
    )
    activation_guard_value: Optional[float] = Field(
        None,
        description="Threshold for activation_guard (s / m / m·s⁻¹ / phase-id); "
                    "omit for immediate / manual / burnout.",
        **audience("operator"),
    )

    # Geometry — ±FOV / boresight offsets in radians.
    fov_half_angle_rad: float = Field(
        0.087,
        gt=0.0,
        le=math.pi,
        description="Half-angle FOV gate (rad). 0.087 ≈ ±5°.",
        **audience("operator"),
    )
    boresight_az_rad: float = Field(
        0.0,
        ge=-math.pi,
        le=math.pi,
        description="Boresight azimuth offset (body frame).",
        **audience("operator"),
    )
    boresight_el_rad: float = Field(
        0.0,
        ge=-math.pi / 2,
        le=math.pi / 2,
        description="Boresight elevation offset (body frame).",
        **audience("operator"),
    )

    # Range (active / semi-active seekers use these; passive ignores).
    min_range_m: float = Field(
        50.0, ge=0.0, le=100_000.0,
        description="Minimum effective range (m).",
        **audience("operator"),
    )
    max_range_m: float = Field(
        30_000.0, gt=0.0, le=1_000_000.0,
        description="Maximum effective range (m).",
        **audience("operator"),
    )

    # SNR + lock probability.
    snr_threshold_db: float = Field(
        8.0, ge=-30.0, le=60.0,
        description="Below this SNR (dB), P(lock) = 0.",
        **audience("operator"),
    )
    snr_saturation_db: float = Field(
        25.0, ge=-30.0, le=80.0,
        description="Above this SNR (dB), P(lock) = 1.",
        **audience("operator"),
    )
    reference_range_m: float = Field(
        1000.0, gt=0.0, le=1_000_000.0,
        description="Range at which SNR equals nominal_snr_db.",
        **audience("operator"),
    )
    nominal_snr_db: float = Field(
        20.0, ge=-30.0, le=80.0,
        description="SNR (dB) at reference_range_m.",
        **audience("operator"),
    )
    range_snr_exponent: float = Field(
        4.0, ge=1.0, le=6.0,
        description=(
            "SNR(R) ∝ R^(-exponent). 4 for RF (radar), 2 for IR."
        ),
        **audience("operator"),
    )

    # Noise sigmas (diagnostic — the analyser passes zero samples for
    # deterministic nominal-case runs).
    arw_sigma_rad: float = Field(
        5.0e-4, ge=0.0, le=1.0e-1,
        description=(
            "Angle-random-walk std-dev (rad). "
            "Consumer: py_glue/tests/test_seeker_factory.py + seeker noise "
            "analyser notebooks (diagnostic — analyser passes zero samples "
            "for deterministic nominal-case runs)."
        ),
        **audience("expert"),
    )
    bias_sigma_rad: float = Field(
        1.0e-3, ge=0.0, le=1.0e-1,
        description=(
            "LOS bias std-dev (rad). "
            "Consumer: py_glue/tests/test_seeker_factory.py + seeker noise "
            "analyser notebooks (diagnostic only — analyser uses deterministic "
            "zero samples for nominal runs)."
        ),
        **audience("expert"),
    )

    # Optical-only — daylight gate.
    daylight_zenith_max_rad: float = Field(
        math.pi / 2,
        ge=0.0, le=math.pi,
        description=(
            "Optical seekers only: sun-zenith threshold above which "
            "the seeker fails."
        ),
        **audience("operator"),
    )

    # Environment hints surfaced to the inner analyser. The wizard
    # doesn't expose these knobs yet — defaults match typical
    # nominal-case engagements.
    sun_zenith_rad: float = Field(
        0.0, ge=0.0, le=math.pi,
        description=(
            "Sun zenith for the run (Optical seeker only). "
            "Consumer: py_glue/tests/test_seeker_optical.py + lighting-"
            "condition notebooks (the wizard doesn't expose this knob yet — "
            "defaults match typical nominal-case engagements)."
        ),
        **audience("expert"),
    )
    illuminator_on: bool = Field(
        True,
        description=(
            "RFSemiActive only — illuminator (e.g., parent radar) "
            "active during the engagement."
        ),
        **audience("operator"),
    )
    countermeasure: bool = Field(
        False,
        description="Adversary jamming active.",
        **audience("operator"),
    )

    # J-R7.CH8.4 — gimbal stabilisation. When is_gimballed the strap-down FOV
    # cone is replaced by the gimbal mechanical az/el travel envelope.
    is_gimballed: bool = Field(
        False,
        description=(
            "Gimbal-stabilised seeker: the FOV cone is superseded by the "
            "gimbal az/el travel envelope below."
        ),
        **audience("operator"),
    )
    gimbal_az_limit_rad: float = Field(
        math.pi, gt=0.0, le=math.pi,
        description="Gimbal azimuth travel limit (rad). Read when is_gimballed.",
        **audience("operator"),
    )
    gimbal_el_limit_rad: float = Field(
        math.pi / 2, gt=0.0, le=math.pi / 2,
        description="Gimbal elevation travel limit (rad). Read when is_gimballed.",
        **audience("operator"),
    )

    # J-R7.CH8.5 — deployed smoke-screen countermeasures the seeker must defeat.
    smoke_screens: List[SmokeScreenSpec] = Field(
        default_factory=list,
        description=(
            "Deployed smoke screens (Beer-Lambert LOS obscuration). Empty = "
            "no smoke. Visible-band optical seekers are the most affected."
        ),
        **audience("operator"),
    )
    low_transmittance_threshold: float = Field(
        0.05, gt=0.0, le=1.0,
        description=(
            "LOS transmittance below which the seeker is obscured (no lock). "
            "Read when smoke_screens is non-empty."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_invariants(self) -> "SeekerOverride":
        if self.max_range_m <= self.min_range_m:
            raise ValueError("max_range_m must exceed min_range_m")
        if self.snr_saturation_db <= self.snr_threshold_db:
            raise ValueError(
                "snr_saturation_db must exceed snr_threshold_db"
            )
        # J-SEEKER-ACTIVATION — a threshold-bearing uncage guard needs a value
        # (mirrors GuidancePhaseSpec._value_required_for_threshold_guards).
        if (self.activation_guard in _SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE
                and self.activation_guard_value is None):
            raise ValueError(
                f"seeker activation_guard '{self.activation_guard}' requires an "
                f"activation_guard_value (the uncage threshold)."
            )
        # J-GNC-FP (plan §5.3 + §6.3) — the SAME closed flight-phase list
        # applies everywhere `flight_phase_reached` is used (no free number
        # on any path, seeker uncage included).
        if self.activation_guard == "flight_phase_reached":
            _validate_flight_phase_guard_value(
                self.activation_guard_value, field="seeker activation_guard")
        return self


class SeekerReport(BaseModel):
    """Aggregated per-run seeker performance summary.

    Mirror of ``seeker_factory.SeekerTraceSummary`` — populated only
    when the wizard sent a ``seeker_override`` (and therefore a
    ``target_pose``). On every legacy run this is ``None`` so the
    wizard can hide the panel without an extra request.

    @req SR-SEE-WIRE-003
    """

    kind: Literal[
        "IR",
        "RFActive",
        "RFSemiActive",
        "Optical",
        "Multispectral",
    ] = Field(description="Echoed from the request.", **audience("operator"))
    measurements_total: int = Field(
        ge=0,
        description="Total snapshots walked (= len(sim.history)).",
        **audience("operator"),
    )
    locked_ticks: int = Field(
        ge=0,
        description="Number of snapshots that produced a lock.",
        **audience("operator"),
    )
    lock_acquired_time_s: Optional[float] = Field(
        None,
        description=(
            "First snapshot time (s) at which the seeker locked. "
            "None when lock was never acquired."
        ),
        **audience("operator"),
    )
    lock_lost_time_s: Optional[float] = Field(
        None,
        description=(
            "Last snapshot time (s) at which the seeker was locked. "
            "None when lock was never acquired."
        ),
        **audience("operator"),
    )
    lock_duration_s: float = Field(
        ge=0.0,
        description="Cumulative seconds the seeker held lock.",
        **audience("operator"),
    )
    max_range_during_lock_m: float = Field(
        ge=0.0,
        description=(
            "Largest range while locked (m). 0 when never locked "
            "or when the seeker is passive (no range)."
        ),
        **audience("operator"),
    )
    min_range_during_lock_m: float = Field(
        ge=0.0,
        description=(
            "Smallest range while locked (m). 0 when never locked "
            "or when the seeker is passive."
        ),
        **audience("operator"),
    )
    peak_snr_db: float = Field(
        description="Maximum SNR observed while locked (dB).",
        **audience("operator"),
    )
    final_snr_db: float = Field(
        description="SNR at the last locked tick (dB).",
        **audience("operator"),
    )
    final_los_rate_dps_norm: float = Field(
        ge=0.0,
        description="‖LOS rate‖ at the final locked tick (deg/s).",
        **audience("operator"),
    )
    lost_of_lock_count: int = Field(
        ge=0,
        description="Locked → not-locked transitions over the run.",
        **audience("operator"),
    )
    primary_fail_reason: Literal[
        "None",
        "OutOfFov",
        "OutOfRange",
        "SnrTooLow",
        "IlluminatorOff",
        "Jammed",
        "DaylightFailure",
    ] = Field(
        description=(
            "Most common ``FailReason`` while the seeker was not "
            "locked. ``None`` when the seeker was always locked."
        ),
        **audience("operator"),
    )
    target_position_ned: List[float] = Field(
        description="Echoed from the request.",
        **audience("operator"),
    )
    target_velocity_ned: List[float] = Field(
        description="Echoed from the request.",
        **audience("operator"),
    )

    # ── J-R11.8.2 — Extended physics-based metrics (R11.0..R11.6 cross-poll) ─
    # All fields are Optional with default ``None`` — legacy responses stay
    # bit-exact backward-compatible with the original SeekerReport contract.
    # 1:1 wire mirror of the same-named fields in
    # ``web/src/api/sim.ts::SeekerReport`` and
    # ``seeker_factory.SeekerTraceSummary``.
    #
    # @req SR-SEE-REPORT-EXT-001

    per_band_snr_db: Optional[Dict[str, float]] = Field(
        None,
        description=(
            "Per-band SNR breakdown (R11.1 target signature + R11.2 "
            "atmospheric).  Keys are one of "
            "'visible' | 'nir' | 'swir' | 'mwir' | 'lwir'. "
            "Consumer: py_glue/tests/test_seeker_per_band_snr.py + multi-"
            "spectral signature notebooks (R11.1/R11.2 extended physics)."
        ),
        **audience("expert"),
    )

    psf_fwhm_arcsec: Optional[float] = Field(
        None,
        description=(
            "Image-formation PSF FWHM in arcseconds (R11.0). "
            "Consumer: py_glue/tests/test_seeker_image_formation.py + R11.0 "
            "detector-physics analyser notebooks."
        ),
        **audience("expert"),
    )
    detector_noise_floor_dn: Optional[float] = Field(
        None,
        description=(
            "Detector noise floor in raw DN (R11.0). "
            "Consumer: py_glue/tests/test_seeker_image_formation.py + R11.0 "
            "detector-physics analyser notebooks."
        ),
        **audience("expert"),
    )

    atmospheric_attenuation_db: Optional[float] = Field(
        None,
        description=(
            "Cumulative atmospheric attenuation across the engagement "
            "(dB) (R11.2). "
            "Consumer: py_glue/tests/test_seeker_atmospheric.py + R11.2 "
            "atmospheric model regressions."
        ),
        **audience("expert"),
    )
    weather_condition: Optional[str] = Field(
        None,
        description=(
            "Weather profile fed to the atmospheric model.  Expected: "
            "'clear' | 'haze' | 'rain' | 'fog' | 'cloud_cover' | 'humid'. "
            "Consumer: py_glue/tests/test_seeker_atmospheric.py + weather-"
            "calibration notebooks (R11.2 atmospheric model echo)."
        ),
        **audience("expert"),
    )

    background_snr_mean_db: Optional[float] = Field(
        None,
        description=(
            "Mean background SNR observed across locked snapshots (dB) (R11.2). "
            "Consumer: py_glue/tests/test_seeker_clutter.py + clutter-model "
            "regression notebooks."
        ),
        **audience("expert"),
    )
    scene_type: Optional[str] = Field(
        None,
        description=(
            "Dominant scene type fed to the clutter model.  Expected: "
            "'sky' | 'terrain' | 'sea_calm' | 'sea_storm' | 'urban_hot' | ... "
            "Consumer: py_glue/tests/test_seeker_clutter.py + R11.2 clutter "
            "model regressions (scene profile echo)."
        ),
        **audience("expert"),
    )

    gimbal_settling_time_s: Optional[float] = Field(
        None,
        description=(
            "Gimbal settling time to within tolerance after a step command "
            "(s) (R11.3). "
            "Consumer: py_glue/tests/test_seeker_gimbal.py + R11.3 gimbal-"
            "dynamics regression notebooks."
        ),
        **audience("expert"),
    )
    gimbal_slew_saturation_events: Optional[int] = Field(
        None,
        description=(
            "Number of gimbal slew-rate saturation events (R11.3). "
            "Consumer: py_glue/tests/test_seeker_gimbal.py + gimbal-dynamics "
            "regression notebooks."
        ),
        **audience("expert"),
    )
    gimbal_max_los_rate_dps: Optional[float] = Field(
        None,
        description=(
            "Maximum LOS rate the gimbal had to track (deg/s) (R11.3). "
            "Consumer: py_glue/tests/test_seeker_gimbal.py + R11.3 gimbal-"
            "dynamics analysis."
        ),
        **audience("expert"),
    )

    countermeasure_events: Optional[List[Dict[str, Any]]] = Field(
        None,
        description=(
            "Countermeasure events fired against the seeker (R11.5).  "
            "Each entry: {t: float, kind: str, effect_db: float}. "
            "Consumer: py_glue/tests/test_seeker_countermeasures.py + R11.5 "
            "countermeasure regression notebooks."
        ),
        **audience("expert"),
    )

    dsmac_correlation_peak: Optional[float] = Field(
        None,
        description=(
            "DSMAC scene-match correlation peak (R11.6). "
            "Consumer: py_glue/tests/test_seeker_dsmac.py + R11.6 DSMAC "
            "scene-match regression notebooks."
        ),
        **audience("expert"),
    )
    dsmac_position_fix_m: Optional[float] = Field(
        None,
        description=(
            "DSMAC position-fix error (m) — distance between fix and "
            "ground truth (R11.6). "
            "Consumer: py_glue/tests/test_seeker_dsmac.py + R11.6 DSMAC "
            "scene-match regression notebooks."
        ),
        **audience("expert"),
    )


# ---------------------------------------------------------------------------
# J-R3.6.7 — Cold-gas RCS request / response Pydantic.
#
# Mirror of the C++ ``RcsThrusterSpec`` + ``RcsConfig`` + ``RcsState``
# (core_cpp/include/jihad/dynamics/cold_gas_rcs.hpp). Field-level
# invariants surface as HTTP 422 from the server before any C++
# allocation; the same checks repeat inside ``rcs_factory`` for direct
# Python callers.
#
# @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
# ---------------------------------------------------------------------------
class RcsThrusterSpec(BaseModel):
    """One cold-gas thruster in the array.

    The body-frame direction vector is normalised server-side, so the
    wizard can pass either a unit vector or any non-zero direction;
    the model receives the same vector either way.

    ``position_body`` is the moment arm from CG to the thruster
    nozzle exit (m). The model computes the body-frame moment as
    ``tau = position × force``.
    """

    name: str = Field(
        "thruster",
        min_length=1,
        max_length=32,
        description="Diagnostic label (e.g. 'pitch-up', 'yaw-left').",
        **audience("operator"),
    )
    direction_body: List[float] = Field(
        description=(
            "Thrust direction in body frame, 3 components. The model "
            "normalises internally so non-unit vectors work; magnitude "
            "must be > 1e-9."
        ),
        **audience("operator"),
    )
    position_body: List[float] = Field(
        description=(
            "Body-frame moment arm from CG to nozzle exit (m), 3 "
            "components. Used for tau = arm × F."
        ),
        **audience("operator"),
    )
    nominal_thrust_N: float = Field(
        gt=0.0, le=1000.0,
        description="Thrust at the regulator setpoint pressure (N).",
        **audience("operator"),
    )
    specific_impulse_s: float = Field(
        70.0,
        gt=0.0, le=300.0,
        description=(
            "Specific impulse (s). 60-80 for cold-gas N2; higher for "
            "warm-gas hydrazine."
        ),
        **audience("operator"),
    )
    min_pulse_width_s: float = Field(
        0.020,
        gt=0.0, le=1.0,
        description="Valve-limited minimum continuous-fire pulse width (s).",
        **audience("operator"),
    )
    impulse_bit_Ns: float = Field(
        0.05,
        ge=0.0, le=10.0,
        description="Minimum impulse bit (Ns); diagnostic margin field.",
        **audience("operator"),
    )

    @field_validator("direction_body", "position_body")
    @classmethod
    def _three_finite(cls, v: List[float]) -> List[float]:
        if len(v) != 3:
            raise ValueError("must be exactly 3 components")
        for x in v:
            if not math.isfinite(x):
                raise ValueError("must be finite")
        return v


class RcsConfigSpec(BaseModel):
    """Tank + regulator configuration."""

    tank_volume_m3: float = Field(
        0.003,
        gt=0.0, le=1.0,
        description="Tank geometric volume (m³).",
        **audience("operator"),
    )
    tank_temperature_K: float = Field(
        293.15,
        gt=100.0, le=500.0,
        description="Tank gas temperature (K).",
        **audience("operator"),
    )
    regulator_pressure_Pa: float = Field(
        2.0e6,
        gt=0.0, le=4.0e7,
        description="Regulator setpoint pressure (Pa). Charge pressure.",
        **audience("operator"),
    )
    shutoff_pressure_Pa: float = Field(
        0.5e6,
        ge=0.0, le=4.0e7,
        description="Minimum usable pressure (Pa). Below this thrust = 0.",
        **audience("operator"),
    )
    gamma_adiabatic: float = Field(
        1.0,
        ge=1.0, le=1.67,
        description=(
            "Blowdown thermodynamic exponent. 1.0 = isothermal, "
            "1.4 = adiabatic N2."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _check_invariants(self) -> "RcsConfigSpec":
        if self.regulator_pressure_Pa <= self.shutoff_pressure_Pa:
            raise ValueError(
                "regulator_pressure_Pa must exceed shutoff_pressure_Pa"
            )
        return self


class CalibrationOverride(BaseModel):
    """IMU calibration coefficients delivered to ``CalibratedImu`` in the runner.

    J-R7.CAL-WIRE-1 (2026-06-02) — Carried on
    :class:`RunRequest.calibration_override`. When present, the simulator's
    ``CalibratedImu`` wrapper applies these coefficients to every raw IMU
    read before the EKF sees it (Rule #16 reach closure: pre-J-R7.CAL-WIRE-1
    the runner used ``CalibratedImu::identity_*()`` regardless of what the
    Stage 6.3 wizard reported, so calibration was a Rule #16 orphan).

    Wire format mirrors the typed calibration payload carried by durable
    ``HardwareEvidenceRecord`` rows. The TS-side flow:

       1. Stage 6 captures real-HAL evidence for the exact configuration.
       2. The evidence projection validates and extracts fitted coefficients.
       3. Next ``/api/runs`` POST carries
          ``calibration_override: { accel_bias, accel_matrix, gyro_bias }``
          and the runner constructs ``AccelCalibration{bias, M}`` +
          ``GyroBiasModel`` from it instead of the identity defaults.

    Constant biases only in this first slice (no temperature compensation
    yet — gyro T-comp is a follow-up, tracked in
    MOCK_DEBT::gyro-tcomp-wire-pending).  The g-sensitivity matrix
    defaults to BMI088 typicals (datasheet 0.1 °/s/g) per
    ``GSensitivityMatrix::typical_bmi088()``.

    @req SR-CAL-IMU-WIRE-001 Rule #14 Rule #16
    """

    accel_bias_x_m_s2: float = Field(
        0.0, ge=-5.0, le=5.0,
        description="Accelerometer bias on body-X (m/s²). Subtracted before M is applied.",
        **audience("operator"),
    )
    accel_bias_y_m_s2: float = Field(
        0.0, ge=-5.0, le=5.0,
        description="Accelerometer bias on body-Y (m/s²).",
        **audience("operator"),
    )
    accel_bias_z_m_s2: float = Field(
        0.0, ge=-5.0, le=5.0,
        description="Accelerometer bias on body-Z (m/s²).",
        **audience("operator"),
    )
    # Scale-misalignment matrix M (a_true = M · (a_meas - bias)).
    # Identity = no scale or cross-axis correction.
    accel_matrix: List[List[float]] = Field(
        default_factory=lambda: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        description=(
            "3×3 scale + cross-axis misalignment matrix (row-major). "
            "Identity (default) ⇒ no scale or cross-axis correction; "
            "fit_six_position returns this matrix per AccelCalibration.M."
        ),
        **audience("operator"),
    )

    gyro_bias_x_rad_s: float = Field(
        0.0, ge=-1.0, le=1.0,
        description="Gyro static bias on body-X (rad/s). Constant T-comp only.",
        **audience("operator"),
    )
    gyro_bias_y_rad_s: float = Field(
        0.0, ge=-1.0, le=1.0,
        description="Gyro static bias on body-Y (rad/s).",
        **audience("operator"),
    )
    gyro_bias_z_rad_s: float = Field(
        0.0, ge=-1.0, le=1.0,
        description="Gyro static bias on body-Z (rad/s).",
        **audience("operator"),
    )

    @field_validator("accel_matrix")
    @classmethod
    def _check_matrix_shape(cls, m: List[List[float]]) -> List[List[float]]:
        if len(m) != 3 or any(len(row) != 3 for row in m):
            raise ValueError("accel_matrix must be 3×3 row-major")
        for row in m:
            for v in row:
                if not math.isfinite(v):
                    raise ValueError("accel_matrix entries must be finite")
        return m


class ActuatorOverride(BaseModel):
    """Simulation fin-servo model — first-order ActuatorModel dynamics.

    Carried on :class:`RunRequest.actuator_override`. Mirrors the
    operator-authored GNC fin-servo model (Stage 3.5) and the subset of
    the canonical ``actuator_library.yaml`` :class:`ActuatorSpec` that the
    first-order ``jihad::dynamics::ActuatorModel`` consumes. Degrees on the
    wire (UI-friendly, matches the actuator library); ``presets.py``
    converts to radians.

    The SIM model is NOT the real hardware servo (Stage 6.0 Components):
    it is the plant the autopilot is designed against. ``model_order=2``
    (transport-delay ``SecondOrderActuatorModel``) + ``delay_steps`` are a
    documented follow-up (MOCK_DEBT::actuator-model-second-order-wire);
    this first-order slice carries only what the simulator reads today.

    @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #14 Rule #16
    """

    kind: Literal["first_order", "ideal"] = Field(
        default="first_order",
        description=(
            "Actuator dynamics used by the simulator. 'ideal' applies the "
            "command in the same tick while retaining the authored hard stops; "
            "it is a design/SIL assumption, not a hardware identity."
        ),
        **audience("operator"),
    )

    # The sign bounds (gt=0 on max, lt=0 on min) guarantee the deflection
    # window straddles zero (delta_min < 0 < delta_max), so a separate
    # cross-field max>min validator would be dead code. Symmetric fins
    # (the only kind in the fleet: XQ ±20°, Volz ±35°) satisfy this.
    tau_servo_s: float = Field(
        gt=0.0, le=1.0,
        description="First-order servo time constant (s). XQ-BLS8145C ~0.031.",
        **audience("operator"),
    )
    delta_max_deg: float = Field(
        gt=0.0, le=90.0,
        description="Max fin deflection (deg, positive).",
        **audience("operator"),
    )
    delta_min_deg: float = Field(
        ge=-90.0, lt=0.0,
        description="Min fin deflection (deg, negative).",
        **audience("operator"),
    )
    rate_max_dps: float = Field(
        gt=0.0, le=2000.0,
        description="Max slew rate (deg/s).",
        **audience("operator"),
    )


class RcsOverride(BaseModel):
    """Full RCS spec — thruster array + tank config + initial mass."""

    thrusters: List[RcsThrusterSpec] = Field(
        min_length=1,
        max_length=32,
        description=(
            "1-32 cold-gas thrusters. Typical tactical: 4 (±pitch + "
            "±yaw); typical exo-atmospheric: 12 (6 pitch + 6 yaw + 6 "
            "roll, half-octahedron arrangement)."
        ),
        **audience("operator"),
    )
    config: RcsConfigSpec = Field(
        default_factory=RcsConfigSpec,
        description="Tank + regulator config.",
        **audience("operator"),
    )
    initial_propellant_mass_kg: float = Field(
        gt=0.0, le=100.0,
        description=(
            "Charge mass at attach time (kg). Tank depletes from here."
        ),
        **audience("operator"),
    )

    # The model_validator runs after the per-field validators (incl.
    # the nested ``RcsConfigSpec`` invariant), so by here we know
    # ``config.regulator_pressure_Pa > config.shutoff_pressure_Pa``.


class RcsReport(BaseModel):
    """Aggregated per-run cold-gas RCS performance summary.

    Mirror of ``rcs_factory.RcsRunSummary`` — populated only when the
    wizard sent a ``rcs_override`` (and therefore attached a live
    ColdGasRcsModel). On every legacy run this is ``None`` so the
    wizard hides the panel.

    @req SR-RCS-WIRE-003
    """

    n_thrusters: int = Field(
        ge=1, le=32,
        description="Number of thrusters in the array (echo of request).",
        **audience("operator"),
    )
    firing_counts: List[int] = Field(
        description="Per-thruster total firing-pulse count.",
        **audience("operator"),
    )
    total_firings: int = Field(
        ge=0,
        description="Sum of firing_counts across all thrusters.",
        **audience("operator"),
    )
    initial_propellant_kg: float = Field(
        ge=0.0,
        description="Echoed from the request.",
        **audience("operator"),
    )
    final_propellant_kg: float = Field(
        ge=0.0,
        description="Propellant remaining at end of run (kg).",
        **audience("operator"),
    )
    propellant_consumed_kg: float = Field(
        ge=0.0,
        description="initial - final (kg). Floored at 0.",
        **audience("operator"),
    )
    propellant_fraction_remaining: float = Field(
        ge=0.0, le=1.0,
        description="final / initial. Clamped to [0, 1].",
        **audience("operator"),
    )
    final_tank_pressure_Pa: float = Field(
        ge=0.0,
        description="Tank pressure at end of run (Pa).",
        **audience("operator"),
    )
    initial_tank_pressure_Pa: float = Field(
        ge=0.0,
        description="Initial tank pressure from config (Pa).",
        **audience("operator"),
    )
    tank_pressure_ratio: float = Field(
        ge=0.0, le=1.0,
        description="final / initial pressure. Clamped to [0, 1].",
        **audience("operator"),
    )
    cumulative_impulse_Ns: float = Field(
        ge=0.0,
        description="Total impulse delivered over the run (N·s).",
        **audience("operator"),
    )
    verdict: Literal["Nominal", "Warning", "Depleted"] = Field(
        description=(
            "Tank verdict at run end. Nominal = pressure > 0.8 × "
            "regulator; Warning = between shutoff and 0.8 × regulator; "
            "Depleted = below shutoff (no thrust possible)."
        ),
        **audience("operator"),
    )
    most_active_thruster: int = Field(
        description=(
            "Index of the thruster with the most firings (or -1 if "
            "no thruster fired)."
        ),
        **audience("operator"),
    )
    thruster_utilization: List[float] = Field(
        description=(
            "Per-thruster utilization = firing_counts[i] / max(counts). "
            "Range [0, 1]; useful for spotting imbalanced wear."
        ),
        **audience("operator"),
    )
    final_force_magnitude_N: float = Field(
        ge=0.0,
        description="‖last_force_body_N‖ at run end (diagnostic).",
        **audience("operator"),
    )
    final_moment_magnitude_Nm: float = Field(
        ge=0.0,
        description="‖last_moment_body_Nm‖ at run end (diagnostic).",
        **audience("operator"),
    )


class MissReport(BaseModel):
    """MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-point-of-approach miss distance.

    Populated only when the closed-loop run carried an engagement target
    (``target_pose`` set). On open-loop / no-target runs ``RunResponse.miss``
    is ``None`` and the UI MUST render the metric as unavailable — never a
    fabricated constant (Rule #36 output provenance).

    ``intercepted`` distinguishes a resolved closest approach (analytic
    sub-step CPA at the closing→receding transition — accurate to sub-metre
    over one straight-line step, the Zarchan Ch.3 terminal-accuracy property
    obtained without shrinking the RK4 step) from a run that never reached a
    clean CPA inside the sim duration. In the latter case ``miss_distance_m``
    equals ``min_range_m`` (the running closest approach actually observed),
    while ``intercepted=False`` preserves the lower-fidelity provenance.

    J-R7.71 extends this to the OPEN-LOOP path: a genuinely unguided
    ``ballistic`` mission carrying a fixed aim point now reports the
    ground-impact-vs-aim CEP (``metric_kind='ballistic_impact'``) computed
    from the REAL 6-DOF descent — not the runner CPA — so the operator's
    Stage 2.4 target yields an accuracy KPI instead of a blank. The metric is
    still honest (Rule #36): ``None`` when the trajectory never returns
    through the aim altitude, never a fabricated impact.

    @req SR-CTL-TB-MISS-001 SR-GUI-CPA-001 SR-GUI-BALLISTIC-MISS-001 Rule #36
    """

    metric_kind: Literal[
        "cpa", "target_entry", "running_min_range", "ballistic_impact"
    ] = Field(
        default="cpa",
        description=(
            "Provenance of the miss metric (Rule #36 self-documenting). "
            "'cpa' ⇒ closed-loop closest-point-of-approach from the "
            "ClosedLoopRunner (a guided intercept/glide/cruise homing run). "
            "'target_entry' ⇒ first swept-segment entry into the authored "
            "physical/success radius; 'running_min_range' ⇒ the run ended "
            "without resolving analytic CPA, so the displayed miss is a "
            "diagnostic minimum only and no hit verdict is issued; "
            "'ballistic_impact' ⇒ open-loop "
            "ground-impact-vs-aim horizontal "
            "CEP from the real 6-DOF descent (an unguided ballistic run with "
            "a fixed aim point). Default 'cpa' keeps pre-J-R7.71 serialised "
            "reports + tests bit-exact."
        ),
        **audience("operator"),
    )
    intercepted: bool = Field(
        description=(
            "True when the analytic CPA was captured at the closing-velocity "
            "sign change. False ⇒ engagement never reached a clean closest "
            "approach inside the sim duration. Always False for "
            "``metric_kind='ballistic_impact'`` (an impact, not a homing "
            "intercept)."
        ),
        **audience("operator"),
    )
    miss_distance_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Resolved separation/miss (m). For 'target_entry': the separation "
            "at first entry into the authored radius. For 'cpa': the sub-step analytic CPA "
            "|R + V_rel·t_cpa| when ``intercepted``; otherwise the running "
            "closest approach (identical to ``min_range_m``). For 'ballistic_impact': the horizontal "
            "ground-impact-vs-aim CEP, non-null whenever the descent crossed "
            "the aim altitude. Null ⇒ unavailable (Rule #36 — render '—')."
        ),
        **audience("operator"),
    )
    miss_vertical_m: Optional[float] = Field(
        default=None,
        description=(
            "Signed vertical (altitude) miss at CPA, +up (Zarchan Ch.3 sign "
            "convention: positive ⇒ target above the missile, negative ⇒ "
            "below). Non-null only when ``intercepted``. No ``ge`` bound — the "
            "sign is the payload. Null ⇒ no intercept (Rule #36)."
        ),
        **audience("operator"),
    )
    time_of_cpa_s: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Sim time (s) of analytic closest approach. Null unless CPA was "
            "captured; target-entry time has its own field."
        ),
        **audience("operator"),
    )
    min_range_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Running closest approach actually observed over the run (m). The "
            "honest fallback when ``intercepted`` is False. Null only if no "
            "finite range was ever observed."
        ),
        **audience("operator"),
    )
    target_reached: bool = Field(
        False,
        description=(
            "True only when the ClosedLoopRunner terminated at the first "
            "swept-segment entry into the configured intercept radius."
        ),
        **audience("operator"),
    )
    time_of_target_reach_s: Optional[float] = Field(
        None,
        ge=0.0,
        description="Sim time (s) of first target-radius entry.",
        **audience("operator"),
    )
    range_at_target_reach_m: Optional[float] = Field(
        None,
        ge=0.0,
        description="Vehicle-target separation (m) at first radius entry.",
        **audience("operator"),
    )
    # MAJOR-4 — intercept-accuracy acceptance gate. The first-class miss
    # acceptance metric Ch.3 calls for: was the achieved miss within the
    # required success radius? Null when no threshold was supplied.
    success_radius_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Acceptance threshold echoed from RunRequest.success_radius_m (m). "
            "Null ⇒ no gate was requested."
        ),
        **audience("operator"),
    )
    hit: Optional[bool] = Field(
        default=None,
        description=(
            "Intercept-accuracy PASS/FAIL: True only when a resolved analytic "
            "CPA or swept target-entry distance is <= success_radius_m. Null "
            "when no threshold was supplied, no finite resolved miss exists, "
            "or metric_kind='running_min_range' — never a verdict inferred "
            "from an unfinished engagement (Rule #36)."
        ),
        **audience("operator"),
    )
    # J-R7.MISSION-TARGET-SIM-REACH — the PHYSICAL-footprint hit gate, distinct
    # from the accuracy CEP gate above. Stage 2.5's stationary "Target radius"
    # is the target's physical size; ``physical_hit`` = the achieved miss landed
    # within that footprint. A run can be a physical_hit (struck the structure)
    # yet a CEP miss (outside the tighter accuracy spec) when radius_m > cep_m.
    target_radius_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Physical-footprint threshold echoed from RunRequest.target_radius_m "
            "(m). Null ⇒ no physical-hit gate was requested."
        ),
        **audience("operator"),
    )
    physical_hit: Optional[bool] = Field(
        default=None,
        description=(
            "Physical-footprint PASS/FAIL: True when the achieved miss is "
            "<= target_radius_m (landed within the target's physical size). "
            "Distinct from ``hit`` (the accuracy/CEP gate). Null when no "
            "target_radius_m was supplied or no finite miss was observed — "
            "never a fabricated verdict (Rule #36)."
        ),
        **audience("operator"),
    )
    # J-R7.MISSION-TARGET-SIM-REACH — the TIME-on-target acceptance gate. Stage
    # 2.5's stationary "TOT" / Stage 2.8's "time of flight" required ToF. The
    # achieved ToF is ``time_of_cpa_s`` (intercept CPA time, or ballistic impact
    # time). Resolves the Rule #15 tot_s↔Stage-2.9 duplicate: the wizard sends a
    # single ``success_tof_s`` = Stage 2.8 timeOfFlight (precedence) else tot_s.
    success_tof_s: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Time-on-target acceptance threshold echoed from "
            "RunRequest.success_tof_s (s). Null ⇒ no ToF gate was requested."
        ),
        **audience("operator"),
    )
    tof_met: Optional[bool] = Field(
        default=None,
        description=(
            "Time-on-target PASS/FAIL: True when the achieved ToF "
            "(time_of_cpa_s — intercept CPA time or ballistic impact time) is "
            "<= success_tof_s. Null when no threshold was supplied or no finite "
            "arrival time was observed — never a fabricated verdict (Rule #36)."
        ),
        **audience("operator"),
    )


class SuccessReport(BaseModel):
    """R7.PAGE29-REACH (Rule #16 F12 closure) — Stage 2.8 success-criteria gates.

    Carries the success criteria that are NOT target-relative (so they live
    outside the target-gated ``MissReport``): currently the terminal-speed
    acceptance gate. Populated only when at least one criterion threshold was
    requested; ``None`` otherwise so the wizard renders "—" instead of a
    fabricated verdict (Rule #36). Surfaces a pass/fail flag like
    ``MissReport.hit`` — informational, it does NOT change the run or its
    signable verdict status.
    """

    min_terminal_velocity_mps: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Minimum terminal-speed threshold echoed from "
            "RunRequest.min_terminal_velocity_mps (m/s). Null ⇒ no gate."
        ),
        **audience("operator"),
    )
    terminal_velocity_mps: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Achieved terminal speed = ‖vel_ned‖ at the final simulated "
            "state (ground impact / end of run), m/s. Null when no finite "
            "trajectory state was observed — never fabricated (Rule #36)."
        ),
        **audience("operator"),
    )
    terminal_velocity_met: Optional[bool] = Field(
        default=None,
        description=(
            "Terminal-speed PASS/FAIL: True when the achieved terminal speed "
            ">= min_terminal_velocity_mps. Null when no threshold was supplied "
            "or no finite terminal speed was observed (Rule #36)."
        ),
        **audience("operator"),
    )


class ImpactEvent(BaseModel):
    """Honest impact / end-of-run discriminator (Rule #56 + Rule #36).

    ``failed`` is reserved for a simulation/runtime failure such as numerical
    divergence or invalid navigation. Envelope violations are independent
    evaluation results and never create an end-of-run event.

    @req SR-DSN-IMPACT-EVENT-001 Rule #36 Rule #51 Rule #56
    """

    kind: Literal["ground_impact", "target_intercept", "failed", "horizon"] = Field(
        ...,
        description=(
            "Discriminator: 'target_intercept' (vehicle entered the authored "
            "target radius), 'ground_impact' (FlightPhase::Impact reached, "
            "vehicle touched ground), 'failed' (simulation/runtime failure), "
            "'horizon' (run "
            "duration elapsed without natural termination)."
        ),
        **audience("operator"),
    )
    t_s: float = Field(
        ...,
        ge=0.0,
        description="Sim time at the end-of-run sample (s).",
        **audience("operator"),
    )
    altitude_m: float = Field(
        ...,
        description=(
            "Altitude above launch at the end-of-run sample (m). For "
            "'ground_impact' this is typically ~0; for 'failed' it is the "
            "last trustworthy altitude; for 'horizon' it is the altitude when the run "
            "duration elapsed. NOT clamped to zero — D1-E sea-skim regimes "
            "(below MSL) retain their sign so the Cesium pin can render "
            "below the geoid surface (Rule #36)."
        ),
        **audience("operator"),
    )
    geodetic_altitude_hae_m: Optional[float] = Field(
        None,
        description=(
            "Absolute WGS84 ellipsoidal height (HAE, m) at termination. "
            "Null on flat-NED/legacy runs."
        ),
        **audience("operator"),
    )
    ground_clearance_m: Optional[float] = Field(
        None,
        description=(
            "Height above the configured collision surface (m) at termination. "
            "Inspect `ground_surface_kind` to distinguish route DEM terrain "
            "from the constant-HAE compatibility shell. Null on flat-NED/"
            "legacy runs."
        ),
        **audience("operator"),
    )
    ground_surface_kind: Optional[GroundSurfaceKind] = Field(
        None,
        description=(
            "Collision/clearance surface provenance at termination. Mirrors "
            "SnapshotOut.ground_surface_kind so the impact pin can disclose "
            "whether contact was against installed route DEM terrain, the "
            "legacy constant-HAE shell, or the flat-NED pad plane."
        ),
        **audience("operator"),
    )
    reason: Optional[str] = Field(
        default=None,
        description=(
            "When kind='failed', the simulation/runtime failure reason. Null "
            "for ground_impact + horizon (no breach to report)."
        ),
        **audience("operator"),
    )


# J-GNC-ACTUATOR-REALIZATION — result-bound evidence that distinguishes a
# constructed allocator from plant-consumed actuator channels.
class ActuatorRealizationIdentity(BaseModel):
    """Configured-versus-plant-backed actuator truth for one run."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "not_applicable",
        "passive",
        "fully_realized",
        "partially_realized",
        "unrealized",
    ] = Field(..., **audience("operator"))
    configured_channels: List[str] = Field(default_factory=list, **audience("operator"))
    plant_backed_channels: List[str] = Field(default_factory=list, **audience("operator"))
    unbacked_channels: List[str] = Field(default_factory=list, **audience("operator"))
    reason: Optional[str] = Field(None, **audience("operator"))


# J-GNC-NAV-CHAIN-RESTORE — execution-derived GNC identity.  This is kept
# separate from the generalized operator-choice echo below: the latter says
# what the validated request contained, while this model says what the runner
# actually constructed after mission-regime derivation and runtime defaults.
class GncExecutionIdentity(BaseModel):
    """Exact GNC stack that produced a run result (Rule #73/#89)."""

    model_config = ConfigDict(extra="forbid")

    closed_loop: bool = Field(..., **audience("operator"))
    mode: Literal["open_loop", "separated", "fused_reserve"] = Field(
        ..., **audience("operator")
    )
    derived_from_mission_type: bool = Field(False, **audience("operator"))
    navigation_backend: Optional[str] = Field(None, **audience("operator"))
    navigation_chain_stages: Optional[List[NavigationChainStage]] = Field(
        None,
        description=(
            "Exact ordered estimator-chain stages consumed by the native "
            "runner; null unless navigation_backend='chain'."
        ),
        **audience("operator"),
    )
    guidance_source: Literal["none", "single", "program", "fused_reserve"] = Field(
        ..., **audience("operator")
    )
    guidance_laws: List[str] = Field(
        default_factory=list,
        description="Ordered guidance laws constructed for this run.",
        **audience("operator"),
    )
    control_backend: Optional[str] = Field(None, **audience("operator"))
    allocation_backend: Optional[str] = Field(None, **audience("operator"))
    actuator_realization: ActuatorRealizationIdentity = Field(
        ..., **audience("operator")
    )


# J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding Discipline) — SG-9 closure.
class RunSnapshot(BaseModel):
    """Identity of the request that produced this run.

    Pre-J-R7.RULE73.1 a ``RunResponse`` told the operator everything ABOUT
    the run (kpis, history, sidecars) but nothing about WHICH revision of
    the vehicle / mission draft produced it. The catastrophic SG-9
    scenario: operator hits Run with ``mass=50``, navigates to Page 1.6
    while the sim is in flight, edits to ``mass=60``, returns to Stage 4,
    sees the (mass=50) results next to a UI panel showing (mass=60) — and
    has no way to tell the result is stale. Engineering decisions get
    pinned to numbers that don't match what the operator sees on screen.

    This struct gives the frontend a deterministic key it can compare
    against ``useVehicleStore.serverVersion`` (and any other draft store)
    to detect the divergence and render a workflow-level warning banner.

    ``request_hash`` is SHA-256 over the fully resolved request plus its
    execution authority: signed manifest hash, catalog root, execution mode,
    and resolver version. The separate ``submitted_request_hash`` preserves
    the API-boundary body for audit without confusing it with executed physics.
    """

    request_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 of the canonical execution envelope consumed by the "
            "simulator. It covers the fully resolved RunRequest, signed "
            "manifest hash, catalog root, execution mode, and resolver "
            "version (Rules #20/#67/#73)."
        ),
        **audience("operator"),
    )
    submitted_request_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 of the validated request as submitted at the protocol "
            "boundary, before server-owned signed-vehicle resolution. Audit "
            "input only; request_hash is the execution identity."
        ),
        **audience("operator"),
    )
    run_purpose: RunPurpose = Field(
        "mission_simulation",
        description="Echoed execution purpose; design purposes are simulation-only.",
        **audience("operator"),
    )
    design_case: Optional[GncDesignCase] = Field(
        None,
        description="Exact design-case provenance echoed from the accepted request.",
        **audience("operator"),
    )
    design_case_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description="SHA-256 of canonical design_case JSON; shared comparison identity.",
        **audience("operator"),
    )
    flight_workflow_eligible: bool = Field(
        True,
        description=(
            "False for GNC design/campaign/robustness runs; consumers must not "
            "use such results to unlock Verify/Lock/Burn."
        ),
        **audience("operator"),
    )
    vehicle_draft_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "For signed runs, the server-owned version of the verified "
            "VehicleRecord. For sandbox runs, the optional client draft "
            "version. A mismatched client version on a signed run is rejected."
        ),
        **audience("operator"),
    )
    mission_draft_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Same as `vehicle_draft_version` but for the mission "
            "draft (`useMissionStore.serverVersion`). The wizard wires "
            "vehicle first (J-R7.RULE73.1); mission is the J-R7.RULE73.3 "
            "follow-up sweep."
        ),
        **audience("operator"),
    )
    captured_at: str = Field(
        ...,
        description=(
            "ISO-8601 timestamp of when the snapshot was captured at the "
            "API boundary (server's wall-clock — Rule #20 exception for "
            "audit timestamps, not control flow). Lets the banner render "
            "'Run for vehicle v3, taken 47 seconds ago' so the operator "
            "knows how stale the result is."
        ),
        **audience("operator"),
    )
    ground_surface_kind: GroundSurfaceKind = Field(
        ...,
        description=(
            "Collision surface consumed by this run: route DEM WGS84/HAE "
            "terrain, legacy constant-HAE compatibility shell, or flat-NED "
            "pad plane. This is run-result provenance (Rule #36), not a UI "
            "guess."
        ),
        **audience("operator"),
    )
    operator_choices: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Canonical effective values of every top-level RunRequest field "
            "tagged audience='operator'. Generated from the Pydantic field "
            "metadata so a newly introduced operator choice is pinned "
            "automatically instead of requiring a hand-authored echo."
        ),
        **audience("operator"),
    )
    gnc_execution: GncExecutionIdentity = Field(
        ...,
        description=(
            "Execution-derived GNC identity after mission defaults and "
            "partial-stack runtime defaults are resolved."
        ),
        **audience("operator"),
    )

    # J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 echo.
    # Echoes `RunRequest.vehicle_id` back so the frontend can render
    # WHICH signed vehicle the result actually represents:
    #
    #   * None  → legacy preset+overrides path (no signed-vehicle
    #             backing — sandbox run; operator should sign before
    #             pinning a decision on the KPIs).
    #   * UUID  → run computed against this verified signed record; the result
    #             binds vehicle id + signed hash + effective request hash.
    #
    # Stage-4 result surfaces read this field to label the KPI source so
    # the operator can never silently confuse two rockets again.
    #
    # @req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #75
    vehicle_id: Optional[str] = Field(
        None,
        max_length=128,
        description=(
            "Echoed `RunRequest.vehicle_id`. None ⇒ run used legacy "
            "preset+overrides (no signed-vehicle backing); UUID ⇒ run "
            "computed against this signed record (Rule #75)."
        ),
        **audience("operator"),
    )
    vehicle_execution_mode: Optional[Literal["signed", "sandbox"]] = Field(
        None,
        description=(
            "Signed means immutable verified vehicle physics; sandbox means "
            "no signed vehicle authority. Runtime physics deltas on a signed "
            "vehicle are rejected rather than mislabeled."
        ),
        **audience("operator"),
    )
    signed_vehicle_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description=(
            "Verified manifest hash of the signed vehicle artifact. Null for "
            "sandbox runs."
        ),
        **audience("operator"),
    )
    catalog_snapshot_sha256: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description=(
            "Sign-time catalog root hash verified against live execution "
            "inputs. Null for from-scratch/sandbox vehicles."
        ),
        **audience("operator"),
    )
    resolver_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Version of the deterministic request-resolution contract that "
            "produced request_hash."
        ),
        **audience("operator"),
    )

    # J-G12.LAUNCHER-PROVENANCE (2026-06-05) — Rule #80 expansion to the
    # launcher choice. Pre-G12 the snapshot pinned the VEHICLE identity
    # (Rule #80 vehicle_id) but NOT the LAUNCHER choice — even though
    # `mission.draft.launchMode.launcher_type` rides the run wire and
    # directly drives the initial-condition physics (silo cold-launch vs
    # rail tip-off vs canister VLS hot-launch produce wildly different
    # KPIs). The catastrophic G12 scenario: operator picks `silo`, hits
    # Run, switches to `free_body` in another tab (Rule #71 PATCH bumps
    # `mission_v`; Rule #73 banner fires; operator Re-runs), then signs
    # a Mission Report citing the `silo` they remember picking — while
    # the certification reviewer reads KPIs computed for `free_body`.
    # The Rule #75 vehicle banner stayed silent because the VEHICLE
    # didn't change; the gap was the launcher.
    #
    # Echoing the WHOLE `launch_mode` (rather than just `launcher_type`)
    # captures both the archetype + the per-archetype config (rail length,
    # tube bore, etc.) so the banner can render BOTH the launcher chip
    # AND a "config differs since Run" indicator when the operator tunes
    # `launcher_config` post-Run without changing the archetype.
    #
    # The echo uses the same typed `LaunchModeSpec` as the request. Schema
    # evolution is handled by explicit versioning/migration; an opaque dict
    # here would silently admit misspelled launcher fields (Rule #79).
    #
    # WIDER SCOPE NOTE (Rule #61 + Rule #15): G12 is the FIRST instance
    # of a class — "every operator-tagged choice in SimulationScenarioDraft that
    # rides the run wire needs identity echo". Target pose, launch site,
    # GNC backends, propulsion overrides all have the same gap. The
    # wider sweep is tracked in `MOCK_DEBT.yaml::g12-operator-choice-
    # snapshot-wider-sweep` and will land as Rule #94 (Operator-Choice
    # Snapshot Discipline) once the pattern stabilises. This entry
    # closes the LAUNCHER instance specifically.
    #
    # @req SR-DSN-RUN-LAUNCHER-IDENTITY-001 Rule #80 Rule #73 Rule #15 G12
    launch_mode_at_run: Optional[LaunchModeSpec] = Field(
        None,
        description=(
            "Echoed typed `RunRequest.launch_mode`. None means the caller "
            "did not supply a launcher choice; "
            "object ⇒ run computed against this launcher archetype + "
            "config (Rule #80 expansion to the launcher dimension). "
            "Carries `launcher_type` (10-archetype enum) + "
            "`launcher_config` (per-archetype dimensional bag) + the "
            "mode-driven fields (carrier altitude, vessel state) so "
            "the frontend banner can detect ANY post-Run launcher "
            "edit and surface the mismatch — G12 closure."
        ),
        **audience("operator"),
    )

    # J-PIPELINE.E2E.13.3 — scheduler-rate provenance. Pre-13.3 the run
    # could consume a non-default guidance cadence (13.2) but the KPI
    # surface had no echo of WHICH cadence produced the numbers. This
    # field pins the effective five-rate block at the same run-result
    # identity layer as vehicle_id + launch_mode_at_run, so Review/Cinema
    # can render "Run @ nav/guidance/control/telemetry/health" beside the
    # KPIs (Rule #36 + Rule #88).
    scheduler_rates: Optional[SchedulerRates] = Field(
        None,
        description=(
            "Echoed `RunRequest.scheduler_rates`. None ⇒ legacy/default "
            "scheduler cadence path or a caller that did not provide the "
            "five-rate block; object ⇒ the run consumed these effective "
            "nav/guidance/control/telemetry/health rates."
        ),
        **audience("expert"),
    )
    wind_ned: Optional[List[float]] = Field(
        None,
        min_length=3,
        max_length=3,
        description=(
            "Exact steady `RunRequest.wind_ned` vector captured at the API "
            "boundary. None means the run had no steady wind vector; profile "
            "winds remain represented in RunResponse.wind."
        ),
        **audience("operator"),
    )

    # J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
    # echoes `RunRequest.preset_source` so the run-result identity layer
    # preserves WHY the preset was chosen (operator-clone vs
    # family-default vs rocket-store vs fallback) for later forensics.
    # Result consumers read this to render provenance beside the values;
    # pre-plan callers (None) render an "unknown channel" sentinel (Rule #36 honest output
    # provenance — never silently echo "operator-clone" we did not
    # actually resolve).
    #
    # @req SR-DSN-CLONESOURCE-AUDIT-001 Rule #54 Rule #67 Rule #80
    preset_source: Optional[
        Literal[
            "operator-clone",
            "family-default",
            "rocket-store-explicit",
            "rocket-store-default",
            "hardcoded-fallback",
            "signed-vehicle",
        ]
    ] = Field(
        None,
        description=(
            "Echoed `RunRequest.preset_source`. None ⇒ legacy caller "
            "(pre-J-CLONESOURCE-SEMANTIC-SPLIT); a string ⇒ the wizard "
            "tagged the channel that produced `preset` so the audit "
            "chain can reconstruct intent (§54 closure)."
        ),
        **audience("operator"),
    )


class FaultInjectionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    armed: bool
    triggered: bool = Field(
        ...,
        description=(
            "True only when the native runtime consumer observed an effect; "
            "reaching the authored time window alone is insufficient."
        ),
    )
    window_entered: bool
    fired: bool
    consumed: bool
    state_changed: bool
    trajectory_changed: Optional[bool] = Field(
        None,
        description=(
            "True/false only when a paired baseline or a mathematical identity "
            "proves trajectory influence; None means not evaluated."
        ),
    )
    trajectory_change_basis: Literal[
        "not_evaluated", "identity_proven", "paired_baseline"
    ]
    activation_time_s: float
    effect_status: Literal[
        "not_triggered", "connected", "no_effect", "unknown",
        "suppressed", "overridden",
    ]
    reason: str


class FaultInjectionReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    armed_count: int = Field(..., ge=0)
    triggered_count: int = Field(..., ge=0)
    connected_count: int = Field(..., ge=0)
    no_effect_count: int = Field(..., ge=0)
    unknown_count: int = Field(..., ge=0)
    suppressed_count: int = Field(..., ge=0)
    overridden_count: int = Field(..., ge=0)
    entries: List[FaultInjectionEntry]


# ── J-GNC-UI-05 §5.9 — subsystem health chain ────────────────────────────
# Backend-derived (Rule #3 single source of truth) per-subsystem health,
# computed from the authoritative closed-loop trace + envelope report. Every
# status is grounded in a discrete C++ verdict (nav.health enum, per-sensor
# last_status, saturation booleans, motor_anomaly) or a factual count — never
# an invented threshold. Open-loop runs (no gnc_trace) yield six `unavailable`
# nodes, not a fabricated `ok` (Rule #36 / #13). @req Rule #3 Rule #14 Rule #36
class NavigationMeasurementFreshness(BaseModel):
    """Timestamp evidence behind the operator-facing navigation verdict.

    ``last_accepted_time_s`` means the last propagated sample for IMU and the
    last accepted update for the aiding sensors.  ``age_s`` is measured against
    the navigation input epoch published on the same final trace row; ``None``
    means that the backend has never accepted/propagated such a sample.
    """

    model_config = ConfigDict(extra="forbid")
    sensor: Literal["gps", "imu", "baro", "mag"] = Field(..., **audience("operator"))
    supported: bool = Field(..., **audience("operator"))
    last_accepted_time_s: Optional[float] = Field(..., **audience("operator"))
    age_s: Optional[float] = Field(..., **audience("operator"))
    last_status: int = Field(..., ge=0, le=5, **audience("operator"))


class _SubsystemNodeHealthBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "degraded", "warning", "failed", "inhibited", "unavailable"] = Field(
        ..., **audience("operator")
    )
    reason_code: str = Field(
        ...,
        description="Stable machine reason code; the UI localises it.",
        **audience("operator"),
    )
    reason_text: str = Field(
        ...,
        description="Human-readable evidence (English fallback) with raw counts.",
        **audience("operator"),
    )
    source: str = Field(
        ...,
        description="Provenance of the signal, e.g. 'gnc_trace.nav.health'.",
        **audience("operator"),
    )
    sample_time_s: Optional[float] = Field(
        None,
        description=(
            "Authoritative event time (s): the navigation-input epoch for "
            "GNC decisions/inhibition, or the post-step plant epoch for "
            "physical actuation observations."
        ),
        **audience("operator"),
    )
    causal_role: Literal[
        "symptom", "candidate_cause", "confirmed_cause", "not_isolated"
    ] = Field(
        ...,
        description=(
            "Conservative isolation hint. Upstream integrity faults are "
            "candidate_cause; downstream saturation is symptom. No automatic "
            "upstream/downstream colour propagation (plan §5.9)."
        ),
        **audience("operator"),
    )
    linked_chart_id: Optional[str] = Field(
        None,
        description="Chart id the operator opens for this node's evidence.",
        **audience("operator"),
    )
    inhibited_by: Optional[Literal["navigation"]] = Field(
        None,
        description=(
            "Upstream subsystem that currently prevents this layer from "
            "executing. None means the node is not inhibited."
        ),
        **audience("operator"),
    )


class NavigationSubsystemNodeHealth(_SubsystemNodeHealthBase):
    """Required validity and timestamp evidence for the navigation node.

    Every field is required on the wire even when its value is unavailable.
    This keeps an open-loop ``navigation`` node distinguishable from a producer
    that silently omitted a safety field.
    """

    subsystem: Literal["navigation"] = Field(..., **audience("operator"))
    navigation_usable: Optional[bool] = Field(
        ...,
        description=(
            "Backend-owned downstream-use verdict: state_valid and estimator "
            "health is nominal or degraded; null when no navigation row exists."
        ),
        **audience("operator"),
    )
    navigation_state_valid: Optional[bool] = Field(
        ...,
        description=(
            "Authoritative final navigation state-valid verdict; null only "
            "when no closed-loop navigation row exists."
        ),
        **audience("operator"),
    )
    navigation_failure_reason: Optional[int] = Field(
        ...,
        ge=0,
        description=(
            "Numeric NavigationFailureReason carried by the final trace row; "
            "null only when no navigation row exists."
        ),
        **audience("operator"),
    )
    navigation_failure_reason_name: str = Field(
        ...,
        description=(
            "Stable backend-owned NavigationFailureReason label. Unknown "
            "ordinals are published explicitly as 'unknown'."
        ),
        **audience("operator"),
    )
    first_invalid_time_s: Optional[float] = Field(
        ...,
        description=(
            "First valid GNC input epoch in the final contiguous unusable "
            "navigation episode; null while usable or when the epoch is invalid."
        ),
        **audience("operator"),
    )
    last_valid_time_s: Optional[float] = Field(
        ...,
        description=(
            "Latest finite, nonnegative GNC input epoch whose navigation state "
            "was usable; null when no usable row exists."
        ),
        **audience("operator"),
    )
    measurement_time_reference_s: Optional[float] = Field(
        ...,
        description=(
            "Navigation input epoch used to calculate measurement ages on the final trace row."
        ),
        **audience("operator"),
    )
    measurement_freshness: List[NavigationMeasurementFreshness] = Field(
        ...,
        description=(
            "Last accepted/propagated time, age, and numeric sensor verdict "
            "for GPS, IMU, barometer, and magnetometer."
        ),
        **audience("operator"),
    )


class NonNavigationSubsystemNodeHealth(_SubsystemNodeHealthBase):
    """Health evidence for nodes where navigation validity is contextual only."""

    subsystem: Literal[
        "sensors", "guidance", "control", "allocation", "actuation"
    ] = Field(..., **audience("operator"))
    navigation_state_valid: Optional[bool] = Field(
        None,
        description="Final navigation validity when it explains an inhibition.",
        **audience("operator"),
    )
    navigation_failure_reason: Optional[int] = Field(
        None,
        ge=0,
        description="Navigation failure ordinal when it explains an inhibition.",
        **audience("operator"),
    )


SubsystemNodeHealth = Annotated[
    Union[NavigationSubsystemNodeHealth, NonNavigationSubsystemNodeHealth],
    Field(discriminator="subsystem"),
]


class SubsystemHealthReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(
        ...,
        description=(
            "Derivation provenance: 'derived_from_gnc_trace' or "
            "'no_closed_loop_trace' (open-loop run — every node unavailable)."
        ),
        **audience("operator"),
    )
    nodes: List[SubsystemNodeHealth] = Field(
        ...,
        description=(
            "Ordered Sensors→Navigation→Guidance→Control→Allocation→Actuation "
            "chain. Always six nodes; missing evidence is 'unavailable', "
            "never a fabricated 'ok'."
        ),
        **audience("operator"),
    )


class FrgExecution(BaseModel):
    """J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73 / Rule #89) —
    execution-derived identity binding for a Fused Reserve GNC run.

    Populated ONLY on ``gnc_mode='fused_reserve'`` runs (None otherwise,
    Rule #36 — no reserve mode, no block). The *executed* fields
    (``executed_mode`` / ``topology`` / ``authority_owner`` /
    ``has_fin_cmd_direct`` / ``*_sample_count``) are derived from the real C++
    ``ClosedLoopRunner`` trace, NOT echoed from the request, so a result can
    never claim the reserve mode ran unless the FusedGnc core actually owned
    the fins. The requested mode is kept separately in ``requested_mode``; when
    guidance ran yet the core never produced a direct fin, the run fails
    fail-closed (422, Rule #13) instead of returning a misleading success.
    """

    requested_mode: str = Field(
        ...,
        description="gnc_mode asked for by the request (the intent, not proof).",
        **audience("operator"),
    )
    executed_mode: str = Field(
        ...,
        description=(
            "Mode PROVEN by the runner trace: 'fused_reserve' when the core "
            "owned the fins on >=1 tick, else 'separated' / 'unknown'."
        ),
        **audience("operator"),
    )
    topology: str = Field(
        ...,
        description=(
            "Execution topology derived from fin authority: 'FusedDirectFin' | "
            "'Separated' | 'unknown'."
        ),
        **audience("operator"),
    )
    authority_owner: str = Field(
        ...,
        description=(
            "Who produced the surface command: 'fused_gnc_core' | 'separated_chain' | 'unknown'."
        ),
        **audience("operator"),
    )
    has_fin_cmd_direct: bool = Field(
        ...,
        description=(
            "True when >=1 tick produced a direct-fin command from FusedGnc "
            "(the behavioural proof that the reserve core executed)."
        ),
        **audience("operator"),
    )
    direct_fin_sample_count: int = Field(
        ...,
        ge=0,
        description="Trace ticks that carried a FusedGnc direct-fin command.",
        **audience("expert"),
    )
    gnc_sample_count: int = Field(
        ...,
        ge=0,
        description="Total GNC trace ticks inspected for this run.",
        **audience("expert"),
    )
    verified_from_trace: bool = Field(
        ...,
        description=(
            "True when the executed fields were derived from a real runner "
            "trace; False (with 'unknown' executed fields) when no trace was "
            "available to prove execution."
        ),
        **audience("operator"),
    )
    frg_config_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "SHA-256 of the effective FRG config inputs (preset + frg_params + "
            "launch latitude + adopted reference package). Identity of the "
            "configuration fed to the core (Rule #67)."
        ),
        **audience("operator"),
    )
    reference_package_artifact_sha256: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "Adopted mission reference artifact identity, when a guidance "
            "reference package was bound to this run (else None)."
        ),
        **audience("operator"),
    )
    core_name: Optional[str] = Field(
        None,
        description=(
            "name() read back from the executed C++ guidance instance "
            "('fused-reserve' for the reserve core) — object identity, not the "
            "requested mode (§4.4 execution attestation)."
        ),
        **audience("operator"),
    )
    core_output_domain: Optional[str] = Field(
        None,
        description=(
            "output_domain from the executed instance's execution_contract() "
            "('DirectFin' for the reserve core). Read back from the object that "
            "ran, corroborating the trace-derived executed_mode."
        ),
        **audience("operator"),
    )
    core_output_composition: Optional[str] = Field(
        None,
        description=(
            "output_composition from the executed instance's contract "
            "('Single' for the reserve core)."
        ),
        **audience("expert"),
    )
    core_contract_verified: bool = Field(
        False,
        description=(
            "True when the executed instance declared fused-reserve DirectFin "
            "authority (core_name=='fused-reserve' and "
            "core_output_domain=='DirectFin'); a fused run that fails this is "
            "rejected fail-closed (§4.4)."
        ),
        **audience("operator"),
    )


class RunResponse(BaseModel):
    preset: str = Field(..., **audience("operator"))
    duration: float = Field(..., **audience("operator"))
    steps: int = Field(..., **audience("operator"))
    final_time: float = Field(..., **audience("operator"))
    max_altitude: float = Field(..., **audience("operator"))
    flight_phase_final: int = Field(..., **audience("operator"))
    # J-R7.RULE51.1 — D1-B closure (Rule #51 KPI truth-source). Peak dynamic
    # pressure tracked by the C++ Simulator on every integration tick
    # (Simulator::peak_q_pa_), NOT re-derived from the subsampled
    # history. Pre-fix the frontend computed ``max_q_pa`` from
    # ``samples[].q`` (20 Hz subsampled), so a 0.05 s max-Q transient
    # in the boost-coast handover (a real RH window) could escape with
    # the peak under-reported by 20% — and a structural-limit breach
    # could silently sign as PASS. The C++ accumulator runs every tick
    # so the true peak is always captured.
    #
    # @req SR-CONS-ENVELOPE-001 SR-DSN-KPI-TRUTH-001 Rule #51 Rule #20
    peak_q_pa: float = Field(
        ...,
        ge=0.0,
        description=(
            "Peak dynamic pressure observed across the entire run, computed "
            "by C++ Simulator on integration ticks (full-rate truth, not "
            "subsampled history). Always populated even when "
            "RunRequest.max_q_pa = 0 (informative)."
        ),
        **audience("operator"),
    )
    # J-R7.RULE51.2 — D1-C closure (Rule #51 KPI truth-source). Peak g-load
    # tracked by the C++ Simulator on every integration tick
    # (Simulator::peak_g_load_, computed as ‖a_body‖ / g_earth — the
    # FULL acceleration vector magnitude, NOT a scalar speed derivative).
    # Pre-fix the frontend computed ``maxG`` as ``1 + |dvx/dt| / 9.81``
    # where ``dvx = next.speed - prev.speed`` (scalar speed derivative).
    # That formula loses every lateral-only g (a sustained 5 g turn with
    # constant scalar speed reads 1 g, off by 400%). The C++ vector path
    # captures both lateral and axial load and works on full-rate ticks.
    #
    # @req SR-CONS-GLOAD-001 SR-DSN-KPI-TRUTH-002 Rule #51 Rule #20
    peak_lateral_g: float = Field(
        ...,
        ge=0.0,
        description=(
            "Peak g-load (|acceleration_body| / g_earth) observed across the "
            "entire run, computed by C++ Simulator on integration ticks "
            "from the full acceleration vector (not a scalar speed "
            "derivative). Includes lateral + axial components so a sustained "
            "lateral turn registers the real g, never under-reported. Always "
            "populated even when RunRequest.g_load_max = 0 (informative)."
        ),
        **audience("operator"),
    )
    # J-R7.RULE51.3 — D1-D closure (Rule #51 + Rule #56). Honest end-of-run
    # event so the Cesium "IMPACT" pin can render conditionally instead of
    # always lying with a red ground-impact marker. The frontend used to
    # plant the IMPACT pin at the last sample for EVERY run; a failed run
    # ending aloft then showed IMPACT in mid-air, and a clearance built on that
    # pin would be wrong. See ImpactEvent docstring.
    #
    # @req SR-DSN-IMPACT-EVENT-001 Rule #36 Rule #51 Rule #56
    impact_event: ImpactEvent = Field(
        ...,
        description=(
            "Honest end-of-run discriminator: ground_impact / "
            "target_intercept / failed / horizon (Rule #56). The Cesium pin "
            "renders its label + icon "
            "from this — never from 'last sample == ground'."
        ),
        **audience("operator"),
    )
    target_geodetic_at_run: Optional[GeodeticTarget] = Field(
        None,
        description=(
            "Authoritative geographic target consumed by this run, including "
            "the resolved HAE. Null for legacy direct-NED/no-target callers."
        ),
        **audience("operator"),
    )
    launch_geodetic_at_run: Optional[GeodeticLaunchOrigin] = Field(
        None,
        description=(
            "Authoritative launch origin consumed by this run with MSL and "
            "WGS84 HAE kept separate. Null for legacy/no-origin callers."
        ),
        **audience("operator"),
    )
    target_pose_at_run: Optional["TargetPose"] = Field(
        None,
        description=(
            "Derived/legacy launch-NED target pose consumed by guidance. "
            "Echoed so displays and CPA markers use the run snapshot rather "
            "than mutable live mission state."
        ),
        **audience("operator"),
    )
    history: List[SnapshotOut] = Field(..., **audience("operator"))
    trajectory: Optional[List[SnapshotOut]] = Field(
        default=None,
        description=(
            "Backward-compatible alias for legacy clients that still expect "
            "the old `trajectory` field."
        ),
        **audience("operator"),
    )
    # J-GNC-CORE-OBSERVABILITY-FIX — authoritative closed-loop command trace.
    # None on open-loop/no-runner paths (Rule #36). Populated only from
    # ClosedLoopRunner.trace(), never derived from sim.history.
    gnc_trace: Optional[List[GncTraceSampleOut]] = Field(None, **audience("expert"))
    guidance_reference_package: Optional[GuidanceReferencePackageBinding] = Field(
        None,
        description=(
            "Exact mission-generated reference package accepted by this run. "
            "This is a run-result echo, so charts can prove which artifact and "
            "mission solve produced their runtime table trace."
        ),
        **audience("operator"),
    )
    # J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — execution-
    # derived Fused Reserve identity. None on non-fused_reserve runs (Rule #36).
    # Its executed_mode / has_fin_cmd_direct come from the runner trace, NOT the
    # request, so the result proves the reserve core actually owned the fins.
    frg_execution: Optional[FrgExecution] = Field(None, **audience("operator"))
    # J-GNC-FP (plan §5.5) — compact effective-guidance-program summary: the
    # source (authored / single_law_default) + per-segment activation window
    # (when each authored step activated/exited + at which flight phase). None
    # on open-loop / no-guidance runs (Rule #36 — no program, no summary).
    # Lets the run result show the real flight phase separately from the
    # active guidance step without walking the full per-tick gnc_trace.
    guidance_program_effective: Optional[GuidanceProgramEffective] = Field(
        None, **audience("operator"))
    # R3.8.8 — None on legacy runs; populated only when ablation was on.
    ablation: Optional[AblationReport] = Field(None, **audience("operator"))
    # R3.8.9 — None unless stabilization_mode == 'spin'.
    spin: Optional[SpinReport] = Field(None, **audience("operator"))
    # R3.x — None unless wind_profile was provided + non-empty.
    wind: Optional[WindReport] = Field(None, **audience("operator"))
    # J-ENV-MSIS — None on legacy ISA runs (atmosphere_profile_id unset).
    # Populated when the run consumed a frozen climatology profile: echoes the
    # sealed provenance (model/F10.7/Ap/seal/validation level) so the operator
    # knows exactly which atmosphere produced the KPIs (Rule #36/#88).
    # @req SR-ENV-ATM-MSIS-001
    atmosphere_provenance: Optional[AtmosphereProvenanceReport] = Field(
        None, **audience("operator"))
    # R3.x — Always populated (the engine tracks peak g-load even when
    # ``g_load_max == 0``). Lets the wizard render a sanity-check
    # envelope readout for every run, not just configured ones.
    g_load: Optional[GLoadReport] = Field(None, **audience("operator"))
    # Always populated. Structural-envelope (max-Q) + geofence telemetry so
    # the wizard shows the peaks reached and the first qualification violation
    # (Rule #13 / #36). @req SR-CONS-ENVELOPE-001
    envelope: Optional[EnvelopeReport] = Field(None, **audience("operator"))
    # J-AER-OVR — Always populated. Tells the wizard which aero path the
    # simulator actually consumed (override / catalog / synthetic) so the
    # operator can confirm their CSV upload + multiplier choices took
    # effect.
    aero: Optional[AeroReport] = Field(None, **audience("operator"))
    # J-R3.7.4 — None on legacy solid runs; populated when a liquid or
    # hybrid override drove the propulsion curve.
    propulsion: Optional[PropulsionReport] = Field(None, **audience("operator"))
    # J-R3.6.6 — None on every legacy run; populated when the wizard
    # set ``seeker_override`` (post-run trace analyser walked
    # sim.history through the C++ SeekerModel).
    seeker: Optional[SeekerReport] = Field(None, **audience("operator"))
    # J-R3.6.7 — None on every legacy run; populated when the wizard
    # set ``rcs_override`` (the C++ ColdGasRcsModel was live-attached
    # to the Simulator and consumed firing pulses each tick).
    rcs: Optional[RcsReport] = Field(None, **audience("operator"))
    # J-R7.10.1 — Rule #17 acceptance metrics (8 canonical + 4 launcher).
    # None on legacy runs; populated post-run when the verify pipeline
    # computes step-response metrics + launcher release diagnostics.
    acceptance: Optional["AcceptanceReport"] = Field(None, **audience("operator"))
    # J-R7.62 — Rule #17 launcher release diagnostics (top-level sidecar,
    # beside spin/aero/miss). None unless the run attached a non-free_body
    # launcher AND it released (Rule #36 honest "unavailable", never a
    # fabricated zero-tuple). Controller-INDEPENDENT — populated for any run
    # with a launcher (ballistic from a TEL surfaces tip-off too), unlike the
    # three-loop-gated acceptance report. Closes the Page 2.3 Rule #31 L7 gap
    # where the operator's launcher pick produced metrics the C++ sim computed
    # but no surface ever showed. See acceptance.launcher_release_metrics.
    # @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
    launcher: Optional[LauncherReleaseMetrics] = Field(None, **audience("operator"))
    # R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 success-criteria gates that
    # are not target-relative (terminal speed). None unless a criterion
    # threshold was requested (Rule #36 honest "unavailable"). See SuccessReport.
    success: Optional[SuccessReport] = Field(None, **audience("operator"))
    # MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-point-of-approach miss distance.
    # None on open-loop / no-target runs (the UI renders the KPI as
    # unavailable, never a fabricated constant — Rule #36). Populated only
    # when the closed-loop runner carried an engagement target.
    miss: Optional[MissReport] = Field(None, **audience("operator"))

    # J-R7.34.5 — Sandbox Mode advisory warnings (Rule #18 + Rule #32
    # reframed from HTTP 422 blocks to non-blocking advisories). Empty
    # list on every healthy run + on every legacy run that omitted the
    # `vehicle_family` field (Rule #18 skips when family is None).
    # Pre-J-R7.34 clients that ignore the extra field continue to work
    # (TS `RunResponse` simply lacked this property).
    #
    # @req SR-DSN-SANDBOX-WARN-004 Rule #18 Rule #32
    warnings: List[RunWarning] = Field(
        default_factory=list,
        description=(
            "Rule #18 + Rule #32 advisories collected during the run. "
            "Empty on healthy runs. Severity ∈ {info, warn, error}. "
            "When `RunRequest.strict_physics_check=True`, any error-"
            "severity advisory is escalated to HTTP 422 and the run "
            "does not start; warn/info still ship here."
        ),
        **audience("operator"),
    )
    strict_physics_check: bool = Field(
        False,
        description=(
            "Authoritative echo of RunRequest.strict_physics_check. "
            "Certification approval rejects results where this is false; "
            "the echo prevents a browser from inferring strictness from an "
            "empty warning list."
        ),
        **audience("operator"),
    )
    fault_injection: FaultInjectionReport = Field(
        ...,
        description=(
            "Faults armed by this request and native runtime evidence from "
            "their consumers. A clock/window crossing alone never sets "
            "triggered. 'connected' proves a measurement/state/command effect, "
            "not KPI causality; KPI causality still requires a paired baseline."
        ),
        **audience("operator"),
    )

    # J-GNC-UI-05 §5.9 — backend-derived subsystem health chain. Always
    # populated (six nodes). Open-loop runs report every node 'unavailable'
    # (Rule #36 — no trace, no fabricated 'ok'). Each status is grounded in a
    # C++ verdict/count from gnc_trace + envelope. @req Rule #3 Rule #36
    subsystem_health: Optional[SubsystemHealthReport] = Field(
        None,
        description=(
            "Sensors→Navigation→Guidance→Control→Allocation→Actuation health "
            "derived server-side from the closed-loop trace. None only on "
            "pre-J-GNC-UI-05 clients; the server always populates it."
        ),
        **audience("operator"),
    )

    # J-DIVERGE (root-cause fix) — output-plausibility / numerical-divergence
    # result trust flag. ``False`` when the C++ guard detected a technical
    # physically-impossible OUTPUT (NaN/Inf state, dynamic pressure > 10 MPa,
    # or lateral load > 100 g — the fingerprint of the high-Mach edge-clamp
    # blowup). When ``False`` the apogee / peak-q / peak-lateral-g this
    # response carries are fabricated numerics: the wizard renders them as "—"
    # with an "unreliable result" badge instead of a real-looking number
    # (Rule #13 / #36). Default ``True`` keeps every healthy run unchanged.
    reliable: bool = Field(
        True,
        description=(
            "False when the run failed on a non-physical output (NaN/Inf "
            "state, dynamic pressure > 10 MPa, or lateral load > 100 g). "
            "The KPI fields are then unreliable and the UI blanks them to "
            "'—' with an 'unreliable result' badge."
        ),
        **audience("operator"),
    )
    unreliable_reason: Optional[str] = Field(
        default=None,
        description=(
            "When reliable=False, the divergence cause: 'non_finite', "
            "'max_q', or 'lateral_g'. Null when reliable=True."
        ),
        **audience("operator"),
    )

    # J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
    # The deterministic identity of the request that produced this run:
    # SHA-256 of the canonical-JSON request body + the
    # vehicle/mission draft versions the wizard passed (when it did).
    # The frontend compares the echoed `vehicle_draft_version` against
    # `useVehicleStore.serverVersion` to detect stale results (operator
    # edited the vehicle after the run was POSTed) and render a
    # workflow-level "re-run for current state" banner. Optional for
    # backward compat — pre-J-R7.RULE73.1 clients that ignore the field
    # simply skip the banner; the field is always populated by the
    # server so any future client can opt in retroactively.
    #
    # @req SR-DSN-RUN-PROVENANCE-001 Rule #73 Rule #36
    run_snapshot: Optional["RunSnapshot"] = Field(
        default=None,
        description=(
            "Rule #73 run identity — SHA-256 of the canonical-JSON "
            "request body + echoed vehicle / mission draft versions. "
            "Lets the wizard detect operator edits between POST and "
            "result-display, and prompt a re-run instead of showing "
            "results that don't match the current draft."
        ),
        **audience("operator"),
    )

    # J-CWE-PHASE7-CALIBRATION-ECHO — Rule #36 output provenance: echo
    # the calibration_override that was actually applied to the runner's
    # CalibratedImu so the operator can verify end-to-end that their lab
    # calibration reached the EKF via the run path. None when no
    # calibration_override was supplied (the runner used identity_*()
    # defaults — honest, not fabricated). @req SR-CAL-ECHO-001 Rule #36
    calibration_echo: Optional["CalibrationOverride"] = Field(
        default=None,
        description=(
            "Echo of the calibration_override applied to the runner's "
            "CalibratedImu. None when no override was supplied (identity "
            "defaults used). Lets the operator verify end-to-end that "
            "their lab calibration reached the EKF (Rule #36)."
        ),
        **audience("operator"),
    )


class FlightReportProvenance(BaseModel):
    """J-REPORT-DISP Work C — optional provenance stamp for the flight-report PDF.

    The archival PDF's cover page seals the run's origin (Rule #67 / #88).
    Most of it is already inside :class:`RunResponse` (``preset`` names the
    vehicle, ``run_snapshot.request_hash`` is the run's deterministic
    identity), but the wizard MAY know richer chain context — the signed
    vehicle hash, the catalog snapshot SHA, the atmospheric profile, the
    binary version — that never rides on ``RunResponse``. When the client
    passes it here the cover stamps it; when it doesn't, the cover shows
    only what the run itself carries (Rule #36 — no fabricated provenance).

    Every field is optional. An empty object is valid and simply yields a
    cover page seeded from ``RunResponse`` alone.
    """

    vehicle_id: Optional[str] = Field(
        default=None,
        description="Signed vehicle id (overrides RunResponse.preset on the cover when set).",
        **audience("operator"),
    )
    signed_vehicle_hash: Optional[str] = Field(
        default=None,
        description="SHA-256 of the signed vehicle artifact this run was built from (Rule #80).",
        **audience("operator"),
    )
    catalog_snapshot_sha: Optional[str] = Field(
        default=None,
        description="SHA-256 of the catalog snapshot used at run time (Rule #67 provenance).",
        **audience("operator"),
    )
    atmosphere_profile: Optional[str] = Field(
        default=None,
        description="Atmospheric profile name the run consumed (e.g. 'us_standard_1976').",
        **audience("operator"),
    )
    binary_version: Optional[str] = Field(
        default=None,
        description="Simulator binary version / git SHA that produced the run (Rule #67).",
        **audience("operator"),
    )


class FlightReportRequest(BaseModel):
    """J-REPORT-DISP Work C — request body for ``POST /api/runs/report.pdf``.

    Runs are NOT persisted server-side by id (``POST /api/runs`` returns the
    :class:`RunResponse` synchronously), so the archival PDF endpoint takes
    the full ``RunResponse`` back in the body — the same object the client
    already holds — plus an optional provenance stamp and title. The PDF
    generator is a pure presentation layer over this payload (Rule #36 /
    #51 — no physics recomputed, only what the run reported is drawn).
    """

    run: RunResponse = Field(
        ...,
        description="The RunResponse to render (echoed back from POST /api/runs).",
        **audience("operator"),
    )
    provenance: Optional[FlightReportProvenance] = Field(
        default=None,
        description="Optional chain-provenance stamp for the cover page (Rule #67/#88).",
        **audience("operator"),
    )
    title: Optional[str] = Field(
        default=None,
        description="Optional report title override (defaults to the vehicle id).",
        **audience("operator"),
    )


class MCDispersions(BaseModel):
    """Per-trial PHYSICAL dispersions for the Monte-Carlo run (J-R7.MC-RUN).

    Each sigma defaults to 0 → no physical dispersion → backward-compatible:
    trials then vary only by the seeker-LOS-noise seed (the J-R7.CH7.12
    behaviour). A sigma > 0 perturbs the corresponding RunRequest field per
    trial with a deterministic Gaussian sample (seed = base_seed + i), so the
    dispersion is fully reproducible (Rule #20: same base_seed ⇒ bit-identical).

    Only fields the run pipeline ACTUALLY consumes are perturbed (Rule #16):
      * wind_sigma_mps           → run.wind_ned (3-axis, added to any base wind)
      * launch_pitch_sigma_deg   → ground launch_pitch_deg, or air-launch
        release_pitch_offset_deg (never the carrier flight path)
      * launch_heading_sigma_deg → ground launch_heading_deg, or air-launch
        release_heading_offset_deg (never the carrier flight path)
      * mass_sigma_pct           → run.mass_override wet+dry mass_kg (scaled)
      * cg_sigma_m               → run.mass_override wet+dry cg_x_m (offset)

    Mass / CG dispersion applies ONLY when run.mass_override is supplied — there
    is no per-run nominal mass to scale otherwise, so requesting it without an
    override is disclosed in the response note + dispersions_applied, never
    silently fabricated (Rule #36). Aero / thrust / GPS-dropout / IMU-bias
    dispersion (the remaining DispersionConfig members) need richer override
    surfaces and are the documented follow-up (MOCK_DEBT::mc-physical-dispersion-
    aero-thrust-sensor).

    @req SR-MIS-008 Rule #16 Rule #20 Rule #36
    """

    wind_sigma_mps: float = Field(
        default=0.0, ge=0.0, le=100.0,
        description="3-axis Gaussian σ (m/s) added to run.wind_ned per trial.",
        **audience("operator"),
    )
    launch_pitch_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description=(
            "Gaussian σ (deg) on launch pitch per trial; air launch perturbs "
            "the weapon's release offset, not carrier attitude."
        ),
        **audience("operator"),
    )
    launch_heading_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description="Gaussian σ (deg) on launch heading per trial (wrapped 360).",
        **audience("operator"),
    )
    mass_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (% of mass) scaling run.mass_override wet+dry mass_kg. "
            "Applied only when mass_override is present (else disclosed, not faked)."
        ),
        **audience("operator"),
    )
    cg_sigma_m: float = Field(
        default=0.0, ge=0.0, le=1.0,
        description=(
            "Gaussian σ (m) offset on run.mass_override wet+dry cg_x_m. "
            "Applied only when mass_override is present."
        ),
        **audience("operator"),
    )
    aero_drag_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (% of drag) scaling run.ca_multiplier per trial. CA "
            "(axial-drag) is the universally-consumed aero knob (compounds onto "
            "whichever aero path wins — override / catalog / synthetic), so this "
            "applies to EVERY run, not just override-authored ones. Full Cd/CL/Cm "
            "grid dispersion (aero_override) is the deferred follow-up."
        ),
        **audience("operator"),
    )

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE15 (2026-06-07) — MC dispersion expansion. Adds 15 new
    # sigmas covering Phase 16 (aero K), Phase 17 (mass+IC+thrust L+M+N),
    # and Phase 18 (atmosphere O) from FAULT_INJECTION_MASTER_PLAN.md.
    # All apply via deterministic per-trial Gaussian samples on top of
    # the existing override surfaces (no C++ wiring needed for Tier 1).
    # ────────────────────────────────────────────────────────────────────

    # ── L — Mass + Inertia (Phase 17 partial) ─────────────────────
    inertia_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (% of inertia) scaling Ixx + Iyy + Izz on every "
            "mass_override anchor per trial. The SAME factor applies to all "
            "3 axes (consistent rocket build), reflecting real manufacturing "
            "tolerance ±5-15% of nominal inertia. Skipped (disclosed, not "
            "fabricated — Rule #36) when no mass_override OR stages_override "
            "with mass_properties exists."
        ),
        **audience("operator"),
    )
    propellant_mass_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=20.0,
        description=(
            "Gaussian σ (% of propellant mass) scaling propulsion_override."
            "propellant_mass_kg per trial. Models real fill-volume + density "
            "tolerance ±1-3% typical for tactical SRMs. Skipped when no "
            "propulsion_override is present (the catalog thrust curve has no "
            "modifiable mass field)."
        ),
        **audience("operator"),
    )

    # ── M — Initial Conditions (Phase 17 partial) ─────────────────
    launch_altitude_sigma_m: float = Field(
        default=0.0, ge=0.0, le=500.0,
        description=(
            "Gaussian σ (m) on run.launch_altitude_m per trial. Models launch-"
            "site altitude uncertainty (± a few metres for surveyed sites, ± a "
            "few hundred metres for unsurveyed). Clamped to physical envelope "
            "[-500, 200000] m."
        ),
        **audience("operator"),
    )
    initial_velocity_sigma_mps: float = Field(
        default=0.0, ge=0.0, le=100.0,
        description=(
            "Gaussian σ (m/s) on run.initial_speed_m_s per trial. Air-launch "
            "carriers + rail-launched rockets have initial velocity dispersion "
            "from carrier speed variation, rail friction, launch motor jitter."
        ),
        **audience("operator"),
    )

    # ── N — Thrust Vector (Phase 17 partial — Tier 1) ─────────────
    thrust_magnitude_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=10.0,
        description=(
            "Gaussian σ (% of nominal thrust) scaling propulsion_override "
            "thrust per trial via propellant_mass_kg adjustment. Typical "
            "real-world: ±2-5% for solid rockets, ±1-2% for liquid. Skipped "
            "when no propulsion_override is present (catalog thrust curves "
            "have no modifiable multiplier in Tier 1; full per-tick thrust "
            "multiplier deferred to J-MC.15.WIDER-SWEEP)."
        ),
        **audience("operator"),
    )

    # ── N full (Phase 17 N, J-MC.PROPULSION.1) — ISP + burn duration ──
    # The C++ PropulsionConfig now carries `isp_multiplier` +
    # `burn_duration_multiplier` (default 1.0). These per-trial sigmas
    # perturb `propulsion_override.isp_multiplier` /
    # `.burn_duration_multiplier` via the same channel as the existing
    # `thrust_scale_multiplier`. Skipped when no `propulsion_override`
    # is present (the catalog thrust curve has no modifiable knobs in
    # Tier 1 — full catalog wiring deferred to MOCK_DEBT::mc-dispersion
    # -propulsion-catalog-wire-pending).
    isp_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=20.0,
        description=(
            "Gaussian σ (% of nominal ISP) scaling propulsion_override."
            "isp_multiplier per trial. Models combustion-efficiency uncertainty "
            "(±2-5% typical for solid SRMs, ±1-3% for well-characterised liquids). "
            "Scales thrust proportionally; mass_flow unchanged ⇒ effective Isp "
            "shifts. Skipped when no propulsion_override (Rule #36 honest)."
        ),
        **audience("operator"),
    )
    burn_duration_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=15.0,
        description=(
            "Gaussian σ (% of burn time) scaling propulsion_override."
            "burn_duration_multiplier per trial. Models motor burn-duration "
            "uncertainty (±3-8% typical for solid SRMs from propellant geometry "
            "+ grain regression rate scatter). Shifts thrust-curve t_end; "
            "thrust returns 0 past the scaled gate. Skipped when no "
            "propulsion_override (Rule #36 honest)."
        ),
        **audience("operator"),
    )

    # ── O — Atmospheric (Phase 18) ────────────────────────────────
    surface_temperature_sigma_c: float = Field(
        default=0.0, ge=0.0, le=20.0,
        description=(
            "Gaussian σ (°C) on run.surface_temperature_c per trial. Models "
            "diurnal + seasonal atmospheric variation. Typical ±5°C for "
            "well-characterised range; ±15°C for unknown season. Clamped to "
            "physical envelope [-80, 60] °C."
        ),
        **audience("operator"),
    )
    surface_pressure_sigma_hpa: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (hPa) on run.surface_pressure_hpa per trial. Weather-"
            "front passage ± 30 hPa typical extremes. Clamped to physical "
            "envelope [800, 1100] hPa."
        ),
        **audience("operator"),
    )

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE17-LN (2026-06-07) — Phase 17 L+N: CG asymmetry +
    # thrust misalignment dispersions. These are the #1 + #2 sources of
    # control-loss in small tactical missiles (AIAA-S-120A § 5.2.3/4).
    # ────────────────────────────────────────────────────────────────────

    # ── L — CG lateral / vertical asymmetry ───────────────────────
    cg_offset_lateral_sigma_m: float = Field(
        default=0.0, ge=0.0, le=0.1,
        description=(
            "Gaussian σ (m) on the lateral (body-Y) CG offset per trial. "
            "Applied via MassOverride.cg_y_m offset (additive). Models "
            "build tolerance + payload-mounting asymmetry. Typical real-"
            "world: ±5-20 mm for tactical class, up to ±50 mm worst-case. "
            "Skipped (Rule #36 honest) when no mass_override AND no "
            "stages_override with mass_properties is present."
        ),
        **audience("operator"),
    )
    cg_offset_vertical_sigma_m: float = Field(
        default=0.0, ge=0.0, le=0.1,
        description=(
            "Gaussian σ (m) on the vertical (body-Z) CG offset per trial. "
            "Same envelope + skip semantics as cg_offset_lateral_sigma_m. "
            "Together with the lateral axis covers the full CG asymmetry "
            "envelope — the #1 control-loss path per AIAA-S-120A § 5.2.3."
        ),
        **audience("operator"),
    )

    # ── N — Thrust vector misalignment ────────────────────────────
    thrust_misalignment_pitch_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=1.0,
        description=(
            "Gaussian σ (°) on the thrust pitch misalignment angle per "
            "trial. Applied via PropulsionOverride.thrust_misalignment_"
            "pitch_deg (additive). Models nozzle build tolerance + TVC "
            "alignment bias. Typical: ±0.1-0.5° tactical, ±1° adversarial. "
            "Applies to every run (the Simulator-side angle defaults to "
            "0.0 ⇒ no propulsion_override required for this dim)."
        ),
        **audience("operator"),
    )
    thrust_misalignment_yaw_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=1.0,
        description=(
            "Gaussian σ (°) on the thrust yaw misalignment angle per "
            "trial. Same envelope + always-applies semantics as the "
            "pitch sigma."
        ),
        **audience("operator"),
    )

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE16-K (2026-06-07) — Phase 16 K Tier 1: aero CN + CM
    # uncertainty. Wires through existing C++ AeroConfig multipliers
    # (CN_multiplier + CM_multiplier — both defaults 1.0). MC dispersions
    # perturb the corresponding RunRequest.{cn,cm}_multiplier fields per
    # trial. The Phase 16 Tier-2 sweep (cy_beta + cp_shift + Cl_p / Cm_q
    # / Cn_r as a coupled group + fin_effectiveness + magnus + base_drag)
    # was subsequently closed by J-MC.AERO.TIER2.WIRE.
    # ────────────────────────────────────────────────────────────────────

    cn_alpha_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description=(
            "Gaussian σ (% of nominal CN) scaling run.cn_multiplier per "
            "trial. Models real CFD-vs-wind-tunnel-vs-flight-test "
            "uncertainty: typical ±15% on CN_alpha (the normal-force "
            "slope at small alpha). Applies to EVERY run (the multiplier "
            "is a top-level RunRequest field with default 1.0 — no "
            "override required). Clamped to factor ±50% then to schema "
            "envelope [0.1, 10.0]."
        ),
        **audience("operator"),
    )
    cm_q_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description=(
            "Gaussian σ (% of nominal CM) scaling run.cm_multiplier per "
            "trial. Models pitch-damping uncertainty. CM_q (the pitch-"
            "rate damping derivative) is the dominant component of the "
            "CM coefficient at non-zero pitch rate — perturbing CM_total "
            "is the closest Tier-1 proxy. Applies to EVERY run."
        ),
        **audience("operator"),
    )

    # ── J-MC.AERO.TIER2 (Phase 16 K Tier-2) — 10 NEW aero MC dims ──
    # Each perturbs the matching RunRequest field via a per-trial
    # Gaussian factor (or offset, for cp_shift_m). The C++ AeroConfig
    # has the matching multiplier slots and `_make_aero` builder wiring.
    # The sigmas are operator-tagged and exposed by both the Monte Carlo
    # panel and Phase 19 Sensitivity Tornado chart.
    cy_beta_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of CY) scaling run.cy_multiplier per trial.",
        **audience("operator"),
    )
    cl_p_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of Cl_p) scaling run.clp_multiplier per trial.",
        **audience("operator"),
    )
    cn_r_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of Cnr) scaling run.cnr_multiplier per trial.",
        **audience("operator"),
    )
    cn_delta_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of CN_δ) scaling run.cn_delta_multiplier per trial.",
        **audience("operator"),
    )
    cm_delta_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of CM_δ) scaling run.cm_delta_multiplier per trial.",
        **audience("operator"),
    )
    cp_shift_sigma_m: float = Field(
        default=0.0, ge=0.0, le=0.5,
        description="Gaussian σ (m) offset on run.cp_shift_m per trial.",
        **audience("operator"),
    )
    magnus_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (% of Magnus moment) scaling run.magnus_multiplier per trial. "
            "Physically consumed by SpinStabilizationModel when the current "
            "vehicle has an active spin-stabilization model."
        ),
        **audience("operator"),
    )
    base_drag_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of base drag) scaling run.base_drag_multiplier per trial.",
        **audience("operator"),
    )
    compressibility_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of compressibility correction) scaling run.compressibility_multiplier per trial.",
        **audience("operator"),
    )
    fin_effectiveness_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description="Gaussian σ (% of fin effectiveness) scaling run.fin_effectiveness_multiplier per trial.",
        **audience("operator"),
    )

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE18 (2026-06-07) — Phase 18 atmospheric dispersions
    # Tier 1 (7 sigmas). All apply via deterministic per-trial Gaussian
    # samples on top of existing RunRequest / WindProfileNode surfaces
    # (no new C++ AtmosphereModel knobs required). The Tier-2 sweep
    # (global ISA density offset + per-altitude-band density / temp /
    # pressure / sound-speed dispersions + WMM declination σ) is
    # deferred to MOCK_DEBT::mc-dispersion-atmosphere-phase18-wider-sweep
    # because those need new C++ AtmosphereModel fields.
    #
    # Pattern matches Phase 15 (founding 7 sigmas): per-dim
    # `_mc_sub_rng(trial_seed, dim_name)` for independent draws (Rule
    # #20 D3-A), envelope clamping (Rule #32), applied/skipped tracking
    # (Rule #36 honest skip disclosure when no override surface present).
    # ────────────────────────────────────────────────────────────────────

    # ── O — Wind direction (rotate wind_ned around Z axis) ────────
    wind_direction_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=90.0,
        description=(
            "Gaussian σ (°) on the wind heading per trial. Rotates the "
            "horizontal `wind_ned` components (N + E) around the vertical "
            "Z axis by a per-trial random angle ~ Gauss(0, σ). The vertical "
            "D component is preserved. Distinct from `wind_sigma_mps` "
            "(which adds 3-axis Gaussian noise to each component) — this "
            "rotates the existing vector, modelling realistic wind heading "
            "uncertainty (± few degrees in mature soundings, ± 30° in "
            "convective conditions). Applies to EVERY run (wind_ned "
            "defaults to [0, 0, 0] if not authored — a rotation of zero "
            "stays zero, so the no-wind path is bit-exact)."
        ),
        **audience("operator"),
    )

    # ── O — Vertical wind (separate D-axis sigma) ─────────────────
    wind_vertical_sigma_mps: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description=(
            "Gaussian σ (m/s) on the vertical wind component (`wind_ned[2]`, "
            "down-positive). Distinct from `wind_sigma_mps` (which is "
            "isotropic 3-axis Gaussian noise) — this models a specifically-"
            "vertical perturbation like mountain wave updrafts (typical "
            "± 2-5 m/s) or thunderstorm downdrafts (± 10-20 m/s). Applies "
            "additively on top of the existing wind_ned[2] (so combines "
            "with the isotropic wind_sigma_mps + the wind_direction "
            "rotation independently)."
        ),
        **audience("operator"),
    )

    # ── O — Headwind bias (north component constant offset) ───────
    headwind_bias_sigma_mps: float = Field(
        default=0.0, ge=0.0, le=30.0,
        description=(
            "Gaussian σ (m/s) on the north-component bias (`wind_ned[0]`). "
            "Distinct from `wind_sigma_mps` (3-axis isotropic) + "
            "`wind_direction_sigma_deg` (rotation) — this adds a constant "
            "headwind-or-tailwind bias to the existing N component. "
            "Models a scenario like 'always +5 m/s headwind from north' "
            "(persistent gradient wind) rather than the isotropic noise "
            "of the founding sigma. Applies to EVERY run."
        ),
        **audience("operator"),
    )

    # ── O — Wind profile magnitude (scale every altitude node) ────
    wind_profile_magnitude_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=50.0,
        description=(
            "Gaussian σ (% of profile node magnitude) scaling the "
            "horizontal (N + E) components of every `wind_profile` "
            "altitude-keyed node per trial. Models radiosonde measurement "
            "uncertainty (± 5-15% typical, ± 30% in turbulent layers). "
            "Same factor applied to every node (consistent profile "
            "perturbation, not per-band-independent — matches the wind-"
            "measurement physics where biases dominate over band-to-band "
            "noise). Skipped (Rule #36) when no `wind_profile` is set."
        ),
        **audience("operator"),
    )

    # ── O — Wind profile direction (consistent rotation) ──────────
    wind_profile_direction_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=90.0,
        description=(
            "Gaussian σ (°) on the horizontal wind direction rotation "
            "applied to every `wind_profile` node per trial. Single random "
            "angle ~ Gauss(0, σ) drawn per trial, applied to all nodes "
            "consistently (no per-node random — that would average to "
            "zero). Models the operator's uncertainty about the prevailing "
            "wind heading at the launch site. Skipped (Rule #36) when no "
            "`wind_profile` is set."
        ),
        **audience("operator"),
    )

    # ── O — Wind shear (modulate delta between consecutive nodes) ─
    wind_shear_sigma_pct: float = Field(
        default=0.0, ge=0.0, le=100.0,
        description=(
            "Gaussian σ (% of delta) modulating the horizontal wind shear "
            "(N + E delta between consecutive `wind_profile` nodes) per "
            "trial. Models the radiosonde-vs-actual shear-rate uncertainty "
            "(typical ± 20-50%, dominant source of low-altitude trajectory "
            "scatter for tactical missiles). Per-pair independent sample "
            "(unlike wind_profile_direction_sigma_deg). Skipped (Rule #36) "
            "when `wind_profile` has < 2 nodes."
        ),
        **audience("operator"),
    )

    # ── O — Launch latitude (gravity model anchor) ────────────────
    launch_latitude_sigma_deg: float = Field(
        default=0.0, ge=0.0, le=5.0,
        description=(
            "Gaussian σ (°) on `launch_latitude_deg` per trial. Models "
            "launch-site survey uncertainty (± 0.001° for GPS-surveyed, "
            "± 1° for unsurveyed). The latitude switches the gravity "
            "model from constant g to WGS-84 Somigliana — equator (g ≈ "
            "9.780) vs pole (g ≈ 9.832) is a 0.5% gravity delta that "
            "compounds on long flights. When `launch_latitude_deg` is "
            "None (legacy bit-exact), the dispersion pre-fills 24.5° "
            "(the AtmosphereModel's default reference latitude) so the "
            "σ becomes a meaningful perturbation rather than silently "
            "flipping the field on/off. Clamped to physical envelope "
            "[-90, 90]°."
        ),
        **audience("operator"),
    )

    def any_active(self) -> bool:
        """True when at least one sigma is positive (a real physical dispersion)."""
        return (
            self.wind_sigma_mps > 0.0
            or self.launch_pitch_sigma_deg > 0.0
            or self.launch_heading_sigma_deg > 0.0
            or self.mass_sigma_pct > 0.0
            or self.cg_sigma_m > 0.0
            or self.aero_drag_pct > 0.0
            # J-MC.15-PHASE15 — 7 new sigmas
            or self.inertia_sigma_pct > 0.0
            or self.propellant_mass_sigma_pct > 0.0
            or self.launch_altitude_sigma_m > 0.0
            or self.initial_velocity_sigma_mps > 0.0
            or self.thrust_magnitude_sigma_pct > 0.0
            or self.surface_temperature_sigma_c > 0.0
            or self.surface_pressure_sigma_hpa > 0.0
            # J-MC.15-PHASE17-LN — 4 CG asymmetry + thrust misalignment
            or self.cg_offset_lateral_sigma_m > 0.0
            or self.cg_offset_vertical_sigma_m > 0.0
            or self.thrust_misalignment_pitch_sigma_deg > 0.0
            or self.thrust_misalignment_yaw_sigma_deg > 0.0
            # J-MC.15-PHASE16-K — 2 aero multipliers (CN + CM)
            or self.cn_alpha_sigma_pct > 0.0
            or self.cm_q_sigma_pct > 0.0
            # J-MC.15-PHASE18 — 7 atmospheric Tier-1 sigmas
            or self.wind_direction_sigma_deg > 0.0
            or self.wind_vertical_sigma_mps > 0.0
            or self.headwind_bias_sigma_mps > 0.0
            or self.wind_profile_magnitude_sigma_pct > 0.0
            or self.wind_profile_direction_sigma_deg > 0.0
            or self.wind_shear_sigma_pct > 0.0
            or self.launch_latitude_sigma_deg > 0.0
            # J-MC.AERO.TIER2 — 10 aero Tier-2 sigmas
            or self.cy_beta_sigma_pct > 0.0
            or self.cl_p_sigma_pct > 0.0
            or self.cn_r_sigma_pct > 0.0
            or self.cn_delta_sigma_pct > 0.0
            or self.cm_delta_sigma_pct > 0.0
            or self.cp_shift_sigma_m > 0.0
            or self.magnus_sigma_pct > 0.0
            or self.base_drag_sigma_pct > 0.0
            or self.compressibility_sigma_pct > 0.0
            or self.fin_effectiveness_sigma_pct > 0.0
            # J-MC.15-PHASE17-N — ISP + burn duration
            or self.isp_sigma_pct > 0.0
            or self.burn_duration_sigma_pct > 0.0
        )


class MonteCarloRequest(BaseModel):
    """Single-mission Monte-Carlo miss-dispersion request (Zarchan Ch.7
    Listing 7.2 core).

    Embeds a full ``RunRequest`` (the SAME payload ``POST /api/runs`` accepts)
    plus the trial count + base seed. The endpoint runs the identical
    closed-loop pipeline ``n_runs`` times, each with different navigation-sensor
    and/or seeker-LOS seeds — Zarchan's "different noise stream per flight" —
    and aggregates the
    miss mean (target-maneuver-induced bias) + std-dev (noise-induced dispersion)
    + CEP. A meaningful stochastic dispersion requires at least one configured
    source; otherwise every trial is identical and the response says so honestly.

    @req SR-SIM-MONTECARLO-001 Rule #16 Zarchan Ch.7
    """

    run: RunRequest = Field(
        description="The mission run config (identical to a POST /api/runs body).",
        **audience("operator"),
    )
    # Zarchan Ch.4: n<20 ⇒ large σ errors; 50 sufficient; >100 for ≤5%. Capped
    # at 200 because this is a SYNCHRONOUS endpoint (FastAPI threadpool); a
    # large-N async job is a documented follow-up (J-R7.CH7.12).
    n_runs: int = Field(
        default=50, ge=2, le=200,
        description=(
            "Number of seeded trials. Zarchan Ch.4: >=20 for a reliable sigma, "
            ">=50 recommended. Capped at 200 (synchronous endpoint)."
        ),
        **audience("operator"),
    )
    base_seed: int = Field(
        default=42, ge=0, le=9_007_199_254_740_791,
        description=(
            "Trial i uses base_seed+i for every configured stochastic source "
            "(navigation sensors and seeker LOS). Same base_seed ⇒ bit-identical "
            "dispersion (Rule #20 determinism)."
        ),
        **audience("operator"),
    )
    dispersions: Optional[MCDispersions] = Field(
        default=None,
        description=(
            "Optional per-trial PHYSICAL dispersions (wind / launch angles / "
            "mass / CG). None ⇒ trials vary only by configured navigation/"
            "seeker sensor noise. Set sigmas > 0 for a real physical CEP "
            "(J-R7.MC-RUN)."
        ),
        **audience("operator"),
    )


class MonteCarloResponse(BaseModel):
    """Aggregated single-mission Monte-Carlo miss-dispersion (Zarchan Ch.7).

    All miss fields are radial closest-approach miss (m): per trial,
    ``MissReport.miss_distance_m`` when intercepted, else ``min_range_m``. Stats
    are over the FINITE subset (``n_valid``) — a trial that resolved no miss
    (open-loop / no intercept geometry) contributes ``None`` to
    ``per_run_miss_m`` and is excluded from mean/std/CEP (Rule #36 — never a
    fabricated number).

    @req SR-SIM-MONTECARLO-001 Rule #36 Zarchan Ch.7
    """

    n_runs: int = Field(
        description="Trials requested + executed.",
        **audience("operator"),
    )
    n_valid: int = Field(
        description=(
            "Reliable trials that produced a finite miss (stats denominator). "
            "Unreliable trials remain visible in per_run_miss_m but are excluded."
        ),
        **audience("operator"),
    )
    n_unreliable: int = Field(
        default=0,
        ge=0,
        description="Trials excluded because RunResponse.reliable was false.",
        **audience("operator"),
    )
    base_seed: int = Field(
        description="Echo of the request base_seed.",
        **audience("operator"),
    )
    run_snapshot: Optional[RunSnapshot] = Field(
        None,
        description=(
            "Identity snapshot of the first resolved trial. It binds the "
            "aggregate to the verified vehicle artifact; trial_request_hashes "
            "bind every individual perturbed execution."
        ),
        **audience("operator"),
    )
    trial_request_hashes: List[str] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "Effective request hash for every executed trial, in trial order."
        ),
        **audience("operator"),
    )
    noise_sources_configured: List[
        Literal["navigation_sensors", "seeker_los"]
    ] = Field(
        default_factory=list,
        description=(
            "Stochastic sources whose seed was varied per trial. Closed set: "
            "navigation_sensors, seeker_los. Empty means the batch has no "
            "stochastic source (physical parameter dispersions may still apply)."
        ),
        **audience("operator"),
    )
    miss_mean_m: Optional[float] = Field(
        default=None,
        description=(
            "Mean radial miss over valid trials. Zarchan: the deterministic "
            "target-maneuver-induced bias. None when n_valid==0."
        ),
        **audience("operator"),
    )
    miss_std_m: Optional[float] = Field(
        default=None,
        description=(
            "Sample std-dev (ddof=1) of radial miss. Zarchan: the noise-induced "
            "dispersion. None when n_valid<2 (need >=2 for a sample std)."
        ),
        **audience("operator"),
    )
    miss_cep_m: Optional[float] = Field(
        default=None,
        description=(
            "**LEGACY** — median radial miss. See `miss_radial_p50_m` for "
            "the honest name. KEPT as an alias for backward compatibility "
            "with pre-J-R7.RULE-MC clients that consumed this field. The "
            "value is identical to `miss_radial_p50_m`. None when n_valid==0. "
            "Future deprecation: see DEPRECATIONS.yaml::miss_cep_m-renamed."
        ),
        **audience("operator"),
    )
    # J-R7.RULE-MC — D3-D closure (Rule #54: KPI name = industry formula).
    # The pre-fix field `miss_cep_m` advertised industry-standard CEP but
    # implemented `median(radial distances)` which is NOT the classical CEP
    # definition (RAND R-234 + MIL-STD-1235: CEP = radius containing 50%
    # of 2D impacts under a bivariate-Gaussian fit). The two metrics
    # converge for isotropic distributions but diverge otherwise; an
    # operator who reads "CEP" expects the standard formula. The new field
    # `miss_radial_p50_m` is honest about WHAT is computed (the 50th
    # percentile of the radial distances list); the old name is kept as
    # an alias.
    #
    # J-R7.RULE54.1 (D2 / XZ-202 closure) shipped the parametric bivariate-
    # Gaussian CEP as `miss_cep_bivariate_m` below — pair the two fields
    # to see bias (large p50 + small bivariate) vs dispersion (both large).
    miss_radial_p50_m: Optional[float] = Field(
        default=None,
        description=(
            "50th percentile (median) of the per-trial radial miss "
            "distances (m) — empirical 50-% containment radius around the "
            "AIM POINT (target). No distribution assumption: this IS the "
            "empirical CEP under any underlying distribution. Bias-INCLUSIVE "
            "(captures both systematic offset from aim + random dispersion). "
            "Pair with `miss_cep_bivariate_m` (the parametric Schultz "
            "estimator around the centroid) to separate the two effects. "
            "Equal to `miss_cep_m` (the legacy alias). None when n_valid==0."
        ),
        **audience("operator"),
    )
    # J-R7.RULE-MC — D3-C closure (Rule #36 output provenance — surface the
    # statistical uncertainty so a small-N CEP doesn't sign as a precise number).
    miss_radial_p50_ci_low_m: Optional[float] = Field(
        default=None,
        description=(
            "Lower bound of the 95% bootstrap CI for `miss_radial_p50_m`. "
            "Computed by 1000-resample percentile bootstrap (Efron-Tibshirani "
            "1993) of the per-trial radial distances. With n_valid=10, the "
            "CI half-width is typically ±35% of the median — signing on the "
            "point estimate alone hides this uncertainty (Rule #36). None when "
            "n_valid<2 (need at least 2 distinct samples for bootstrap)."
        ),
        **audience("operator"),
    )
    miss_radial_p50_ci_high_m: Optional[float] = Field(
        default=None,
        description=(
            "Upper bound of the 95% bootstrap CI for `miss_radial_p50_m`. "
            "Paired with `miss_radial_p50_ci_low_m`. None when n_valid<2."
        ),
        **audience("operator"),
    )
    # J-R7.RULE54.1 — D2 / XZ-202 closure (Rule #54: KPI name = industry
    # formula). Parametric bivariate-Gaussian CEP per the classical
    # industry literature: Schultz 1987 simplification of the Pearson 1958
    # chi-squared expansion, equivalent under isotropy to the Rayleigh
    # median (1.178·σ ≈ σ·√(2·ln 2)).
    #
    #     CEP ≈ 0.589 × (σ_1 + σ_2)     [σ_min/σ_max ≥ 0.3 — Pearson bound]
    #
    # σ_1 and σ_2 are the covariance ellipse's principal-axis standard
    # deviations, computed from per-trial (Δnorth, Δeast) impact offsets
    # in the NED launch frame (the same data exposed on `impact_xy_m` below).
    # Pure-dispersion: the centroid offset (bias
    # from aim) is intentionally EXCLUDED so this estimator is
    # translation-invariant — pair with `miss_mean_m` for the bias.
    #
    # Distinguishes from `miss_radial_p50_m` which is the EMPIRICAL
    # bias-inclusive CEP (median radial distance from aim). Together:
    #   * large p50 + small bivariate → biased aim, tight dispersion
    #   * large p50 + large bivariate → wide dispersion
    #   * small p50 + small bivariate → on target + tight dispersion
    # None when fewer than 2 finite impacts OR the Pearson bound is
    # violated (Schultz formula not defined outside σ_min/σ_max ≥ 0.3) —
    # Rule #36 honest "unavailable" instead of a fabricated approximation.
    #
    # @req SR-SIM-MONTECARLO-001 SR-DSN-KPI-TRUTH-003 Rule #54 Rule #36
    miss_cep_bivariate_m: Optional[float] = Field(
        default=None,
        ge=0.0,
        description=(
            "Bivariate-Gaussian CEP per Schultz 1987 (RAND R-234 + MIL-STD-1235): "
            "0.589·(σ_1 + σ_2), where σ_1 and σ_2 are the principal-axis "
            "standard deviations of the per-trial impact covariance ellipse. "
            "Rotation-invariant and bias-excluding — pair with "
            "`miss_mean_m` for the bias-inclusive picture. None when fewer "
            "than 2 finite impacts OR Pearson bound (σ_min/σ_max ≥ 0.3) "
            "violated. See `impact_xy_m` for the raw data."
        ),
        **audience("operator"),
    )
    # J-R7.RULE54.1 — per-trial impact (Δnorth, Δeast) target-centered
    # in the NED launch frame. None entries ⇒ trial had no target_pose
    # (open-loop / no aim point) or no history (degenerate seed) — Rule #36
    # honest "unavailable" instead of fabricated zero. Reviewers consume
    # this to compute any CEP variant of choice (Schultz parametric is
    # already pre-computed on `miss_cep_bivariate_m`).
    impact_xy_m: List[Optional[List[float]]] = Field(
        default_factory=list,
        description=(
            "Per-trial impact offset (Δnorth, Δeast) from the aim point in "
            "the NED launch frame, metres. Same ordering as `per_run_miss_m`. "
            "None entries ⇒ trial had no target (open-loop) or no history "
            "(degenerate seed). Raw 2-D data backing `miss_cep_bivariate_m`."
        ),
        **audience("operator"),
    )
    miss_min_m: Optional[float] = Field(
        default=None, description="Best trial (m).",
        **audience("operator"),
    )
    miss_max_m: Optional[float] = Field(
        default=None, description="Worst trial (m).",
        **audience("operator"),
    )
    per_run_miss_m: List[Optional[float]] = Field(
        default_factory=list,
        description="Per-trial radial miss (None for trials with no resolved miss).",
        **audience("operator"),
    )
    per_run_reliable: List[bool] = Field(
        default_factory=list,
        description=(
            "RunResponse.reliable for each trial, aligned with per_run_miss_m. "
            "False entries are diagnostic only and excluded from statistics."
        ),
        **audience("operator"),
    )
    intercept_rate: Optional[float] = Field(
        default=None,
        description=(
            "Fraction of trials whose intercept gate (MissReport.hit) passed. "
            "None when no trial evaluated a success gate (no success_radius_m)."
        ),
        **audience("operator"),
    )
    noise_configured: bool = Field(
        description=(
            "True when run.seeker_los_noise was set. When False every trial is "
            "deterministic-identical (miss_std_m==0) and the Monte-Carlo adds no "
            "information — see `note`."
        ),
        **audience("operator"),
    )
    note: Optional[str] = Field(
        default=None,
        description=(
            "Honest disclosure when the dispersion is degenerate (no noise "
            "configured ⇒ all trials identical). None on a meaningful run."
        ),
        **audience("operator"),
    )
    sampling_advisory: Optional[str] = Field(
        default=None,
        description=(
            "Non-blocking sampling/distribution advisory: low valid sample "
            "count, excluded unreliable trials, catastrophic tails, or an "
            "unavailable Schultz CEP validity regime."
        ),
        **audience("operator"),
    )
    dispersions_applied: List[str] = Field(
        default_factory=list,
        description=(
            "Physical dispersions actually applied per trial (J-R7.MC-RUN, "
            "Rule #36 honesty): subset of {wind, launch_pitch, launch_heading, "
            "mass, cg}. A requested mass/cg dispersion with no run.mass_override "
            "is omitted here and disclosed in `note`."
        ),
        **audience("operator"),
    )
    # J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE — Phase 5 closure.
    # Rule #98 (Catalog Field Reach) + Rule #34 (Approximation Fidelity)
    # + Rule #19 (Industry-Baseline Anchoring) — surface the measured-vs-
    # reference CEP drift inline with the MC result so the certification
    # reviewer sees the published spec CEP (+ its source citation) next
    # to the measured value. The collector is
    # `_warnings.collect_validation_cep_drift_warnings`; severity escalates
    # by ratio (warn @ 1.5x / error @ 2.5x / error-critical @ 4.0x).
    # Empty on every MC run that has no catalog reference, no aim point,
    # or measured CEP within the 1.5x window (Rule #36 — honest empty,
    # never fabricated). Mirrors the `warnings` field on `RunResponse`
    # — same `RunWarning` shape, so the Vue Page 4.5 Review surface can
    # render both lists with the same component (Rule #88 disclosure
    # proximity — the CEP drift warning displays alongside the CEP KPI,
    # not in a separate banner). Optional for backward compat — pre-J-
    # CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE TS clients that ignore the
    # extra field continue to work (the field defaults to []).
    #
    # @req SR-SIM-MONTECARLO-001 Rule #14 Rule #19 Rule #34 Rule #36 Rule #88 Rule #98
    warnings: List[RunWarning] = Field(
        default_factory=list,
        description=(
            "Catalog-reference CEP drift advisories (J-CATALOG-WIRE.5."
            "VALIDATION-CEP). When the measured CEP exceeds the catalog's "
            "`validation.reference_cep_m` by >1.5x, ONE `RunWarning` per "
            "active rule fires here. Severity escalates by ratio "
            "(warn @ 1.5x / error @ 2.5x / error-critical @ 4.0x). Empty "
            "when the rocket has no catalog reference, the run had no "
            "aim point, or the measured CEP is within spec. Same shape "
            "as `RunResponse.warnings` so the same Vue component renders "
            "both."
        ),
        **audience("operator"),
    )


# ──────────────────────────────────────────────────────────────────────
# Phase 19 — Sensitivity Analysis (J-FAULT.19.x, FAULT_INJECTION_MASTER_PLAN
# v1.25 § Phase 19). Runs N×n_runs_per_dim Monte-Carlo trials, isolating
# each dispersion dimension one-at-a-time, to rank dimensions by their
# contribution to the total miss-distance variance (Sobol-style first-
# order indices). Produces a Tornado chart: the operator sees WHICH
# parameter uncertainty dominates the CEP, enabling data-driven
# engineering prioritization.
#
# Algorithm (per the master plan Phase 19):
#   1. Baseline: 1 deterministic run with all sigmas=0 → baseline_miss
#   2. For each dim with sigma > 0 in the request's dispersions:
#       - Build dispersions_isolated (only this dim's sigma > 0, others=0)
#       - Run n_runs_per_dim trials → isolated_cep
#       - contribution_raw = (isolated_cep - baseline_miss)² (variance)
#   3. Sort dims by contribution_pct = contribution_raw / total × 100
#   4. Return ranking
#
# This is a NEW endpoint /api/runs/sensitivity that reuses the same
# closed-loop pipeline as /api/runs/montecarlo (Rule #23 — one run
# pipeline, no divergence). The C++ side is UNCHANGED — Phase 19 is
# pure Python + Vue work. The 26 MC dimensions already wired (Phases
# 15-18) automatically participate; Phase 16 K Tier-2 + Phase 17 N
# full (when they land) will expand the ranking transparently.
#
# @req SR-SIM-SENSITIVITY-001 Rule #16 Rule #20 Rule #23 Rule #34
# ──────────────────────────────────────────────────────────────────────

class SensitivityRequest(BaseModel):
    """Sensitivity analysis request (Phase 19, J-FAULT.19.x).

    Embeds a full ``RunRequest`` + the dispersions to rank + per-dim
    trial count. The endpoint runs (1 + n_active_dims × n_runs_per_dim)
    trials total — typically 1 + 26 × 30 = 781 trials for the current
    26 MC dimensions; capped via ``max_total_trials``.

    The ranking algorithm is one-at-a-time variance decomposition (a
    first-order Sobol approximation). For each dim with sigma > 0 in
    ``dispersions``, only THAT dim's sigma is active for its trial
    batch — all others are zero. The variance contribution of that dim
    is then ``(cep_isolated - baseline_miss)²``. Summing gives total
    "first-order" variance; each dim's percent is its share.

    Honest scope (Rule #36): this measures FIRST-ORDER sensitivity
    only (per-dim contribution assuming dims are independent). Real
    dispersions can interact (e.g. thrust_misalignment + cg_offset
    combine non-linearly). Second-order Sobol indices (interaction
    terms) need O(N×n_runs_per_dim²) trials and are deferred to
    ``MOCK_DEBT::sensitivity-second-order-sobol-pending``.

    @req SR-SIM-SENSITIVITY-001 Rule #16 Rule #20 Rule #23 Rule #34
    """

    run: RunRequest = Field(
        description="The mission run config (identical to a POST /api/runs body).",
        **audience("operator"),
    )
    dispersions: MCDispersions = Field(
        description=(
            "Which dispersions to rank. Each sigma > 0 will be tested in "
            "isolation. Sigmas at default (0) are excluded from the ranking. "
            "Operator typically passes ALL sigmas they care about at their "
            "nominal/typical magnitude (e.g. cn_alpha_sigma_pct=15 for the "
            "industry-standard ±15% wind-tunnel uncertainty)."
        ),
        **audience("operator"),
    )
    n_runs_per_dim: int = Field(
        default=30, ge=5, le=100,
        description=(
            "Number of seeded trials per isolated dim. Zarchan Ch.4 says "
            "≥20 for a reliable sigma estimate; 30 is the conventional "
            "default for sensitivity (slightly more headroom + sub-30s "
            "runtime per dim on most rockets). Cap at 100 (synchronous "
            "endpoint, total trials capped via max_total_trials)."
        ),
        **audience("operator"),
    )
    base_seed: int = Field(
        default=42, ge=0,
        description=(
            "Per-dim trial i uses seed = base_seed + i + (dim_index × 10000) "
            "so different dims explore distinct noise streams. Same base_seed "
            "⇒ bit-identical ranking (Rule #20)."
        ),
        **audience("operator"),
    )
    max_total_trials: int = Field(
        default=2000, ge=10, le=10_000,
        description=(
            "Hard cap on total trials (baseline + sum-over-active-dims of "
            "n_runs_per_dim). Default 2000 ≈ 5-15 minutes on most rockets. "
            "Endpoint returns 422 if computed total exceeds this cap — the "
            "operator must lower n_runs_per_dim or unset some sigmas. "
            "Prevents accidental multi-hour runs."
        ),
        **audience("operator"),
    )


class SensitivityEntry(BaseModel):
    """Per-dimension contribution to the sensitivity ranking (Phase 19)."""

    dimension_name: str = Field(
        description=(
            "Canonical MCDispersions field name (e.g. 'thrust_misalignment_"
            "pitch_sigma_deg'). The frontend maps these to display labels."
        ),
        **audience("operator"),
    )
    sigma_value: float = Field(
        description=(
            "The σ value the operator requested for this dim in the original "
            "dispersions block (echoed for traceability)."
        ),
        **audience("operator"),
    )
    cep_isolated_m: Optional[float] = Field(
        default=None,
        description=(
            "CEP (median radial miss, m) when ONLY this dim's σ is active. "
            "None if the trial batch produced no valid miss (every trial "
            "open-loop or no intercept geometry — Rule #36 honest)."
        ),
        **audience("operator"),
    )
    cep_delta_m: Optional[float] = Field(
        default=None,
        description=(
            "cep_isolated_m − baseline_miss_m. The 'extra' CEP this dim adds "
            "above the no-dispersion baseline. None when cep_isolated_m is None."
        ),
        **audience("operator"),
    )
    contribution_pct: float = Field(
        description=(
            "Share of total first-order variance attributed to this dim, "
            "in %. Sums to 100 across all active dims (modulo rounding). "
            "Rank #1 is the biggest contributor. Zero when cep_isolated_m "
            "≤ baseline (no measurable contribution)."
        ),
        **audience("operator"),
    )
    n_valid: int = Field(
        description=(
            "Number of trials that produced a finite miss (denominator for "
            "cep_isolated_m). Out of n_runs_per_dim attempted."
        ),
        **audience("operator"),
    )
    rank: int = Field(
        ge=1,
        description=(
            "Position in the tornado chart, 1=highest contribution. Stable "
            "across re-runs with the same base_seed (Rule #20)."
        ),
        **audience("operator"),
    )


class SensitivityReport(BaseModel):
    """Phase 19 sensitivity ranking response (J-FAULT.19.x).

    The Tornado chart consumes ``dimensions`` directly: each entry's
    ``contribution_pct`` becomes a bar length, ``dimension_name`` the
    label, sorted by ``rank``. The operator typically focuses on the
    top-5 (those usually account for 80%+ of the variance).

    @req SR-SIM-SENSITIVITY-001 Rule #36
    """

    baseline_miss_m: Optional[float] = Field(
        default=None,
        description=(
            "Single deterministic run with all sigmas=0. The reference "
            "against which each dim's isolated CEP is compared. None when "
            "the baseline trial produced no valid miss (no target / no "
            "intercept geometry — operator's config has no measurable miss "
            "even nominally, sensitivity is meaningless)."
        ),
        **audience("operator"),
    )
    n_dims_tested: int = Field(
        description="Number of MCDispersions fields with σ > 0 in the request.",
        **audience("operator"),
    )
    n_runs_per_dim: int = Field(
        description="Echo of the request's n_runs_per_dim.",
        **audience("operator"),
    )
    total_trials: int = Field(
        description=(
            "Actual total trials executed = 1 (baseline) + n_dims_tested × "
            "n_runs_per_dim. Useful for the operator to estimate runtime "
            "in advance + cross-check against max_total_trials."
        ),
        **audience("operator"),
    )
    dimensions: List[SensitivityEntry] = Field(
        default_factory=list,
        description=(
            "Per-dimension contribution, sorted by rank (1=highest). "
            "Empty when n_dims_tested=0 (no σ > 0 in request)."
        ),
        **audience("operator"),
    )
    note: Optional[str] = Field(
        default=None,
        description=(
            "Honest disclosure (Rule #36) when the analysis is degenerate: "
            "no active dims, all trials open-loop, baseline miss is None, "
            "or skipped dims (mass/cg/inertia without mass_override). None "
            "on a meaningful report."
        ),
        **audience("operator"),
    )
    base_seed: int = Field(
        description="Echo of the request base_seed.",
        **audience("operator"),
    )


class PresetInfo(BaseModel):
    name: str = Field(..., **audience("operator"))
    description: str = Field(..., **audience("operator"))
    mass_dry: float = Field(..., **audience("operator"))
    mass_propellant: float = Field(..., **audience("operator"))
    burn_time_s: float = Field(..., **audience("operator"))


class HealthResponse(BaseModel):
    status: str = Field(..., **audience("operator"))
    jihad_py_version: str = Field(..., **audience("operator"))
    native_fingerprint: Optional[str] = Field(None, **audience("operator"))
    native_fingerprint_ok: Optional[bool] = Field(None, **audience("operator"))
    presets: List[str] = Field(..., **audience("operator"))
