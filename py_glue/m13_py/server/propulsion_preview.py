"""R3.7.5 — Propulsion composer preview endpoint.

Stateless `/api/propulsion/preview` surface that powers the Stage 1.3
multi-stage propulsion composer pane. Operators pick per-stage
propulsion (solid / liquid / hybrid) plus per-kind tuning, and the
backend constructs the real C++ engine objects (`LiquidEngine`,
`HybridEngine`) or applies the textbook constant-thrust solid model,
then rolls up the stack via Tsiolkovsky to a total mission ΔV.

The endpoint is read-only and stateless — every call is independent;
no engines are persisted across requests.

Backend-First (Rule #1): every preview field MUST come from a real
C++ binding (`m13_py.liquid_engine` / `m13_py.hybrid_engine`) or from
explicit Tsiolkovsky math computed here; the Vue layer is forbidden
from re-implementing any of this.

@req SR-UX-PROP-COMPOSER-001
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import List, Literal, Optional, Union

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ._audience import audience
from typing_extensions import Annotated

import m13_py
from m13_py.csv_table import CsvTableFormatError, read_csv_path

_ROCKET_DATA_ROOT = Path(__file__).resolve().parents[3] / "web" / "public" / "data" / "rocket_models"

from .propulsion_factory import (
    build_ramjet_spec,
    simulate_ramjet_burn,
    build_scramjet_spec,
    simulate_scramjet_burn,
)
from ._propulsion_consistency import realized_solid_burn_time_s
from . import atmosphere_lookup

router = APIRouter(prefix="/api/propulsion", tags=["propulsion"])

# ──────────────────────────────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────────────────────────────
G0 = 9.80665  # standard gravity, m/s²


# ──────────────────────────────────────────────────────────────────────
# Per-kind input schemas
# ──────────────────────────────────────────────────────────────────────


class SolidStageInput(BaseModel):
    """Constant-thrust solid motor (textbook approximation).

    The legacy `PropulsionModel` reads thrust curves from CSV; for a
    composer preview we expose the four scalars the operator typically
    adjusts. This is enough for first-order ΔV planning.

    J-R7.11.12 Phase F.12 — Dual-thrust extension.

    AIM-9 / AIM-120 / Sparrow tactical SRMs run a high-thrust BOOST
    phase (~1s, ~30-50 kN) followed by a lower-thrust SUSTAIN phase
    (~5-15s, ~3-8 kN). Pre-Phase-F.12 the operator could only express
    this via the rocket's pre-uploaded CSV; the wizard's scalar inputs
    rendered a single-phase trapezoid. Phase F.12 adds an opt-in dual
    mode: `dual_thrust=True` activates the boost+sustain fields and
    `_preview_solid` returns a 6-point dual-trapezoidal mean curve
    that approximates the tactical SRM signature.

    Default `dual_thrust=False` keeps every legacy run bit-exact.

    @req SR-DSN-MULTISTAGE-DUAL-THRUST-001
    """

    nominal_thrust_N: float = Field(..., gt=0, description="Average thrust (N)")
    isp_s: float = Field(..., gt=0, le=400, description="Specific impulse (s)")
    burn_time_s: float = Field(..., gt=0, le=600, description="Burn time (s)")
    nozzle_exit_area_m2: Optional[float] = Field(
        None,
        ge=0,
        description=(
            "Explicit nozzle exit area (m²) for thrust altitude correction "
            "(F_alt = F_SL + (P_SL - P_amb)·A_exit). None ⇒ inherit the "
            "catalog stage's value; 0 ⇒ altitude correction disabled."
        ),
    )
    nozzle_exit_pressure_pa: Optional[float] = Field(
        None,
        gt=0,
        le=20_000_000,
        description=(
            "Nozzle exit static pressure (Pa). Accepted by the preview "
            "contract so the same authored solid-stage payload can flow to "
            "preview and simulation; the altitude-correction runtime consumes "
            "it together with nozzle_exit_area_m2."
        ),
    )
    nozzle_exit_station_from_nose_m: Optional[float] = Field(
        None,
        ge=0,
        le=50,
        description=(
            "Nozzle exit-plane axial station from the nose (m). Accepted by "
            "the preview contract; the 6-DOF runtime consumes it as the thrust "
            "moment arm."
        ),
    )
    dual_thrust: bool = Field(
        False,
        description=(
            "When True, the boost_thrust_N / boost_duration_s / "
            "sustain_thrust_N / sustain_duration_s fields define a "
            "two-phase trapezoidal profile. nominal_thrust_N + "
            "burn_time_s are then derived (impulse-averaged)."
        ),
    )
    boost_thrust_N: Optional[float] = Field(
        None,
        gt=0,
        description="High-phase thrust (N). Honored only when dual_thrust=True.",
    )
    boost_duration_s: Optional[float] = Field(
        None,
        gt=0,
        le=10,
        description="High-phase duration (s, typically 0.5-2s).",
    )
    sustain_thrust_N: Optional[float] = Field(
        None,
        gt=0,
        description="Sustain-phase thrust (N).",
    )
    sustain_duration_s: Optional[float] = Field(
        None,
        gt=0,
        le=600,
        description="Sustain-phase duration (s).",
    )

    @model_validator(mode="after")
    def _dual_thrust_requires_all_fields(self) -> "SolidStageInput":
        if not self.dual_thrust:
            return self
        missing = [
            n for n, v in (
                ("boost_thrust_N", self.boost_thrust_N),
                ("boost_duration_s", self.boost_duration_s),
                ("sustain_thrust_N", self.sustain_thrust_N),
                ("sustain_duration_s", self.sustain_duration_s),
            ) if v is None
        ]
        if missing:
            raise ValueError(
                "SolidStageInput: dual_thrust=True requires all four "
                f"boost/sustain fields; missing: {', '.join(missing)}"
            )
        return self


# ──────────────────────────────────────────────────────────────────────
# J-R7.8.4 — Liquid throttle profile (operator-facing mental model).
#
# Pre-J-R7.8.4 the TS `LiquidStageInput.throttle_policy` field had no
# Python mirror — the wizard's composer let the operator pick
# "constant", "linear-ramp", or "waypoints", and the payload silently
# dropped it on the way to `/api/propulsion/preview` (Python's default
# `extra='ignore'`). The operator saw their picked policy in the UI
# but the preview math always ran the scalar `throttle`.
#
# Now the field is part of the wire contract. The three variants
# mirror `web/src/api/propulsionPreview.ts::LiquidThrottlePolicy`
# 1:1 with field name `mode` as the discriminator. Pydantic's
# discriminated-union validation gives clear 422s for malformed shapes
# (e.g. `linear-ramp` without `ramp_duration_s`).
#
# Preview semantics: the preview endpoint roll-up still uses the
# constant scalar `throttle` for the ΔV estimate (the Tsiolkovsky
# stack is closed-form on Isp + propellant mass, not on the throttle
# waveform). The profile is validated + acknowledged on the response
# so the wizard can echo it back, but the actual `LiquidEngine.step()`
# loop with the throttle profile is the `/api/runs` path (already
# wired via `propulsionOverride.ts::composerStageToOverride` →
# `LiquidThrottleProfileRequest`).
#
# @req SR-PROP-THROTTLE-001
# ──────────────────────────────────────────────────────────────────────
class ConstantThrottle(BaseModel):
    mode: Literal["constant"] = "constant"


class LinearRampThrottle(BaseModel):
    mode: Literal["linear-ramp"] = "linear-ramp"
    start: float = Field(
        ..., ge=0.0, le=1.0,
        description="Throttle at t=0 (0..1).",
    )
    end: float = Field(
        ..., ge=0.0, le=1.0,
        description="Throttle at t=ramp_duration_s (0..1).",
    )
    ramp_duration_s: float = Field(
        ..., gt=0.0, le=600.0,
        description="Time over which throttle ramps from start to end.",
    )


class WaypointEntry(BaseModel):
    t: float = Field(..., ge=0.0, le=600.0)
    throttle: float = Field(..., ge=0.0, le=1.0)


class WaypointsThrottle(BaseModel):
    mode: Literal["waypoints"] = "waypoints"
    waypoints: List[WaypointEntry] = Field(
        ..., min_length=1, max_length=64,
        description="Ordered [t, throttle] table.",
    )
    interp: Literal["zoh", "linear"] = "zoh"

    @field_validator("waypoints", mode="after")
    @classmethod
    def _strictly_monotonic_time(
        cls, v: List[WaypointEntry]
    ) -> List[WaypointEntry]:
        for i in range(1, len(v)):
            if v[i].t <= v[i - 1].t:
                raise ValueError(
                    f"WaypointsThrottle: waypoints must be strictly "
                    f"monotonic in t — got {v[i - 1].t} then {v[i].t} "
                    f"at index {i}."
                )
        return v


LiquidThrottlePolicy = Annotated[
    Union[ConstantThrottle, LinearRampThrottle, WaypointsThrottle],
    Field(discriminator="mode"),
]


class LiquidStageInput(BaseModel):
    """Liquid-engine spec — drives `m13_py.liquid_engine.LiquidEngine`."""

    nominal_thrust_vac_N: float = Field(..., gt=0, le=10_000_000)
    isp_vac_s: float = Field(..., gt=0, le=480)
    isp_sl_s: float = Field(..., gt=0, le=480)
    mixture_ratio: float = Field(..., gt=0, le=10, description="O/F ratio")
    throttle: float = Field(1.0, ge=0.2, le=1.0)
    # J-R7.8.4 — Optional throttle policy. Validated on the wire so the
    # wizard can't ship a malformed profile; preview math still uses
    # the scalar `throttle` (closed-form Tsiolkovsky), profile feeds
    # the LiquidEngine.step() loop on `/api/runs`.
    throttle_policy: Optional[LiquidThrottlePolicy] = Field(
        None,
        description=(
            "Optional operator-facing throttle profile. None ⇒ "
            "scalar `throttle` (legacy bit-exact). Validated here for "
            "wire-level Rule #14 parity; profile-driven step loop is on "
            "the /api/runs path via composerStageToOverride."
        ),
    )


class HybridStageInput(BaseModel):
    """Hybrid-engine spec — drives `m13_py.hybrid_engine.HybridEngine`."""

    isp_vac_design_s: float = Field(..., gt=0, le=380)
    isp_sl_design_s: float = Field(..., gt=0, le=380)
    of_design: float = Field(..., gt=0, le=10)
    regression_a_m_s: float = Field(..., gt=0, le=1.0e-2)
    regression_n: float = Field(..., gt=0, le=1.0)
    initial_port_radius_m: float = Field(..., gt=0, le=1.0)
    grain_outer_radius_m: float = Field(..., gt=0, le=2.0)
    grain_length_m: float = Field(..., gt=0, le=20.0)
    max_ox_flow_kg_s: float = Field(..., gt=0, le=1000.0)


class RamjetStageInput(BaseModel):
    """Ramjet-engine preview — drives `build_ramjet_spec` + `simulate_ramjet_burn`.

    Defaults reproduce a Meteor-class BVRAAM reference: Mach 3 cruise at
    15 km altitude with a small kerosene fuel load.

    J-R7.8.4 — Added `fuel_mass_kg`, `inlet_half_angle_deg`,
    `fuel_heat_of_combustion_J_per_kg` to match the TS interface
    (previously dropped silently by `extra='ignore'`). When the
    operator authors these, they reach `build_ramjet_spec` directly;
    when None, the previous behaviour (fall back to envelope
    `propellant_mass_kg` + factory defaults) is preserved bit-exact.

    @req SR-PROP-RAMJET-WIRE-001
    """

    capture_area_m2: float = Field(0.015, gt=0, le=10.0)
    design_mach: float = Field(3.0, gt=0, le=10.0)
    design_altitude_m: float = Field(15000.0, ge=0, le=100_000)
    throttle: float = Field(0.85, ge=0.0, le=1.0)
    mach: float = Field(3.0, gt=0, le=10.0, description="Flight Mach for preview")
    altitude_m: float = Field(15000.0, ge=0, le=100_000, description="Flight altitude for preview")
    # J-R7.8.4 — Operator-authored fuel + inlet + combustion fields.
    fuel_mass_kg: Optional[float] = Field(
        None, gt=0.0, le=10_000.0,
        description=(
            "Total on-board fuel mass (kg). When provided, overrides "
            "the envelope `propellant_mass_kg` as `fuel_mass_total_kg`. "
            "None ⇒ legacy behaviour (use envelope propellant)."
        ),
    )
    inlet_half_angle_deg: Optional[float] = Field(
        None, gt=0.0, le=45.0,
        description=(
            "Two-shock cone inlet half-angle (deg). Mapped to "
            "`cone_half_angle_deg` on the factory. None ⇒ factory "
            "default 12°."
        ),
    )
    fuel_heat_of_combustion_J_per_kg: Optional[float] = Field(
        None, gt=1e6, le=1.5e8,
        description=(
            "Lower heating value of the fuel (J/kg). Mapped to "
            "`fuel_heating_value_J_per_kg`. None ⇒ factory default "
            "(kerosene ≈ 43e6)."
        ),
    )


class ScramjetStageInput(BaseModel):
    """Scramjet-engine preview — drives `build_scramjet_spec` + `simulate_scramjet_burn`.

    Defaults reproduce an X-43A Hyper-X class reference: Mach 7 cruise at
    30 km altitude with hydrogen fuel.

    J-R7.8.4 — Mirror Ramjet additions (`fuel_mass_kg`,
    `inlet_half_angle_deg`, `fuel_heat_of_combustion_J_per_kg`).

    @req SR-PROP-SCRAMJET-WIRE-001
    """

    capture_area_m2: float = Field(0.05, gt=0, le=10.0)
    design_mach: float = Field(7.0, gt=0, le=25.0)
    design_altitude_m: float = Field(30000.0, ge=0, le=100_000)
    throttle: float = Field(0.9, ge=0.0, le=1.0)
    mach: float = Field(7.0, gt=0, le=25.0, description="Flight Mach for preview")
    altitude_m: float = Field(30000.0, ge=0, le=100_000, description="Flight altitude for preview")
    minimum_lighting_mach: float = Field(4.5, gt=0, le=15.0)
    fuel_mass_kg: Optional[float] = Field(
        None, gt=0.0, le=10_000.0,
        description=(
            "Total on-board fuel mass (kg). None ⇒ use envelope "
            "`propellant_mass_kg`."
        ),
    )
    inlet_half_angle_deg: Optional[float] = Field(
        None, gt=0.0, le=45.0,
        description=(
            "2-D ramp inlet half-angle (deg). Converted to rad as "
            "`ramp_angle_rad` on the factory. None ⇒ factory default."
        ),
    )
    fuel_heat_of_combustion_J_per_kg: Optional[float] = Field(
        None, gt=1e6, le=1.5e8,
        description=(
            "Lower heating value of the fuel (J/kg). Mapped to "
            "`combustor_fuel_heating_value_J_per_kg`. None ⇒ factory "
            "default (H₂ ≈ 120e6)."
        ),
    )


# ──────────────────────────────────────────────────────────────────────
# Air-breathing deck (turbofan / turbojet) — J-PROP C-UI
# ──────────────────────────────────────────────────────────────────────


class AirBreathingDeckStageInput(BaseModel):
    """Turbofan / turbojet performance-deck preview input (J-PROP C-UI).

    Drives the C++ ``AirBreathingDeckEngine`` directly (Rule #23) at a nominal
    cruise condition. Unlike a rocket, ΔV (Tsiolkovsky) is NOT the figure of
    merit for an air-breather — the preview reports static thrust + endurance
    (fuel / fuel-flow at the chosen throttle) and notes that ΔV is N/A.
    """

    max_thrust_n: float = Field(..., gt=0.0, le=1.0e6)
    idle_throttle: float = Field(0.15, ge=0.0, le=1.0)
    throttle: float = Field(1.0, ge=0.0, le=1.0)
    fuel_mass_kg: float = Field(..., gt=0.0, le=5.0e5)
    # Cruise condition the preview evaluates the deck at (subsonic for a fan).
    mach: float = Field(0.8, ge=0.0, le=10.0)
    altitude_m: float = Field(8000.0, ge=-500.0, le=100_000.0)


# ──────────────────────────────────────────────────────────────────────
# Stage envelope
# ──────────────────────────────────────────────────────────────────────


class OperatorThrustCurvePoint(BaseModel):
    """Operator-authored thrust sample for scratch rockets.

    Distinct from ``thrust_curve_ref``: catalog clones point at immutable
    on-disk CSVs, while scratch drafts carry their table inline so the
    preview and run payload can consume the exact same samples.
    """

    t_s: float = Field(..., ge=0.0, le=1800.0, **audience("operator"))
    thrust_N: float = Field(
        ...,
        ge=0.0,
        le=10_000_000.0,
        description="Instantaneous thrust at t_s (N).",
        **audience("operator"),
    )
    mdot_kg_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=100_000.0,
        description="Propellant mass-flow rate at t_s (kg/s), optional.",
        **audience("operator"),
    )


class StagePreviewInput(BaseModel):
    """One stage in the propulsion composer stack.

    J-R7.11.1 — `kind` literal extended with `'coast'` (unpowered
    stage: boost-glide HGV, Pershing RV midcourse coast, MIRV bus).
    `propellant_mass_kg` floor lowered from `gt=0` to `ge=0` so coast
    stages (`kind='coast'`, `propellant_mass_kg=0`) round-trip cleanly
    through the preview endpoint. Powered stages still REQUIRE
    `propellant_mass_kg > 0` — enforced by the `_powered_stage_has_propellant`
    model validator below, not by the field constraint (which must
    allow zero for coast).

    @req SR-DSN-MULTISTAGE-COAST-001 SR-PROP-WIRE-001
    """

    name: str = Field(..., max_length=64, **audience("operator"))
    kind: Literal[
        "solid", "liquid", "hybrid", "turbofan", "turbojet",
        "ramjet", "scramjet", "coast",
    ] = Field(..., **audience("operator"))
    dry_mass_kg: float = Field(..., gt=0, le=100_000, **audience("operator"))
    propellant_mass_kg: float = Field(..., ge=0, le=500_000, **audience("operator"))

    # exactly one of these must be populated, matching `kind`
    # (coast carries no per-kind sub-spec)
    solid: Optional[SolidStageInput] = Field(None, **audience("operator"))
    liquid: Optional[LiquidStageInput] = Field(None, **audience("operator"))
    hybrid: Optional[HybridStageInput] = Field(None, **audience("operator"))
    turbofan: Optional[AirBreathingDeckStageInput] = Field(None, **audience("operator"))
    turbojet: Optional[AirBreathingDeckStageInput] = Field(None, **audience("operator"))
    ramjet: Optional[RamjetStageInput] = Field(None, **audience("operator"))
    scramjet: Optional[ScramjetStageInput] = Field(None, **audience("operator"))

    propulsion_mode: Optional[Literal["curve", "manual", "table"]] = Field(
        None,
        description=(
            "'curve' = compute from thrust_curve_ref CSV; 'table' = compute "
            "from operator_thrust_curve; 'manual' = use scalar inputs."
        ),
        **audience("operator"),
    )
    thrust_curve_ref: Optional[str] = Field(
        None,
        max_length=256,
        description="Relative CSV path under web/public/data/rocket_models/ (e.g. 'Qabthah1/thrust_curve.csv').",
        **audience("operator"),
    )
    operator_thrust_curve: Optional[List[OperatorThrustCurvePoint]] = Field(
        None,
        min_length=2,
        max_length=256,
        description="Inline scratch thrust profile samples [{t_s, thrust_N}].",
        **audience("operator"),
    )
    thrust_profile_source: Optional[Literal["operator_table", "uploaded_csv"]] = Field(
        None,
        description="Operator-facing provenance for operator_thrust_curve.",
        **audience("operator"),
    )
    thrust_profile_filename: Optional[str] = Field(
        None,
        max_length=160,
        description="Uploaded CSV filename when thrust_profile_source='uploaded_csv'.",
        **audience("operator"),
    )

    @field_validator("operator_thrust_curve", mode="after")
    @classmethod
    def _operator_thrust_curve_is_physical(
        cls, v: Optional[List[OperatorThrustCurvePoint]]
    ) -> Optional[List[OperatorThrustCurvePoint]]:
        if v is None:
            return v
        if len(v) < 2:
            raise ValueError("operator_thrust_curve requires at least 2 samples")
        if abs(v[0].t_s) > 1e-9:
            raise ValueError("operator_thrust_curve must start at t_s=0")
        prev_t = v[0].t_s
        has_positive = v[0].thrust_N > 0.0
        for idx, point in enumerate(v):
            if not math.isfinite(point.t_s) or not math.isfinite(point.thrust_N):
                raise ValueError("operator_thrust_curve contains non-finite values")
            if idx > 0:
                if point.t_s <= prev_t:
                    raise ValueError(
                        "operator_thrust_curve times must be strictly increasing"
                    )
                prev_t = point.t_s
            if point.thrust_N > 0.0:
                has_positive = True
        if v[-1].t_s <= 0.0:
            raise ValueError("operator_thrust_curve burn duration must be > 0")
        if not has_positive:
            raise ValueError("operator_thrust_curve must contain positive thrust")
        return v

    @field_validator("solid", "liquid", "hybrid", "ramjet", "scramjet", mode="after")
    @classmethod
    def _no_negative_zero(cls, v):  # noqa: D401
        return v

    @field_validator("propellant_mass_kg", mode="after")
    @classmethod
    def _powered_stage_has_propellant(cls, v: float, info) -> float:
        """Powered stages (solid/liquid/hybrid/ramjet/scramjet) require
        propellant_mass_kg > 0. Coast stages allow 0."""
        kind = info.data.get("kind")
        if kind in (
            "solid", "liquid", "hybrid", "turbofan", "turbojet",
            "ramjet", "scramjet",
        ) and v <= 0:
            raise ValueError(
                f"powered stage (kind='{kind}') requires propellant_mass_kg > 0; "
                f"got {v}. For an unpowered stage use kind='coast'."
            )
        return v


class PropulsionPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stages: List[StagePreviewInput] = Field(..., min_length=1, max_length=4)


# ──────────────────────────────────────────────────────────────────────
# Per-kind preview
# ──────────────────────────────────────────────────────────────────────


class StagePreviewResult(BaseModel):
    name: str
    kind: str
    dry_mass_kg: float
    propellant_mass_kg: float
    average_thrust_N: float
    isp_used_s: float
    burn_time_s: float
    total_impulse_Ns: float
    mass_flow_rate_kg_s: float
    delta_v_mps: float
    stack_mass_initial_kg: float
    stack_mass_final_kg: float
    notes: List[str]


class PropulsionPreviewResponse(BaseModel):
    stages: List[StagePreviewResult]
    total_delta_v_mps: float
    total_burn_time_s: float
    total_propellant_kg: float
    total_initial_mass_kg: float
    bindings_ok: bool


# ──────────────────────────────────────────────────────────────────────
# Helpers — sanitize for JSON-safe finite floats
# ──────────────────────────────────────────────────────────────────────


def _safe_float(x: float) -> float:
    return x if math.isfinite(x) else 0.0


# ──────────────────────────────────────────────────────────────────────
# Per-kind compute
# ──────────────────────────────────────────────────────────────────────


def _preview_coast(
    propellant_mass_kg: float,
) -> tuple[float, float, float, float, List[str]]:
    """Coast stage: zero thrust, zero burn, zero ΔV.

    J-R7.11.1 — Unpowered stage handler. The coast stage carries dry
    mass + structural mass forward; the propulsion preview returns
    all-zero values so the Tsiolkovsky roll-up sees `m_initial ==
    m_final` for this stage (ln(1) = 0 → 0 ΔV contribution). Neighboring
    powered stages see the coast stage's dry mass in their stack mass
    (subtracted on coast-stage separation, like any other stage).

    A note is emitted when the operator submits propellant > 0 with
    kind='coast' (defensive — the field validator should have caught
    it, but the model validator could be bypassed by a forged payload).

    @req SR-DSN-MULTISTAGE-COAST-001
    """
    notes: List[str] = []
    if propellant_mass_kg > 0:
        notes.append(
            f"warning: kind=coast with propellant_mass_kg={propellant_mass_kg:.1f}; "
            "coast stages carry no propellant. Set kind=solid (or other powered "
            "kind) if this stage burns propellant."
        )
    return (0.0, 0.0, 0.0, 0.0, notes)


def _preview_from_points(
    points: List[tuple[float, float, Optional[float]]],
    propellant_mass_kg: float,
    source_label: str,
) -> tuple[float, float, float, float, List[str]]:
    """Compute preview from time/thrust samples via trapezoidal integration."""
    notes: List[str] = []
    if len(points) < 2:
        raise HTTPException(status_code=422, detail=f"{source_label} has < 2 data points")

    times = [p[0] for p in points]
    thrusts = [p[1] for p in points]
    mdots = [p[2] for p in points]
    # J-THRUST-START-OFFSET — a MEASURED motor curve logs its first sample at
    # the first acquisition tick (e.g. Qabthah1/thrust_curve.csv starts at
    # t=0.00083s), not at a mathematically exact t=0. The hard rejection below
    # blocked legitimate catalog data WITHOUT protecting any downstream math:
    #   * burn_time = times[-1] - times[0]            (offset-INVARIANT)
    #   * total_impulse / consumed_mass use Δt only   (offset-INVARIANT)
    # and the actual runtime loaders (rockets.py::_load_thrust_curve and
    # core_cpp/src/fleet/thrust_curve.cpp) already TOLERATE a non-zero start —
    # so the strict preview-only guard was both over-strict and inconsistent
    # with the simulator it previews (Rule #15 root-cause, Rule #20 parity).
    # Anchor the curve to t=0 by shifting the time axis. This preserves every
    # reported metric bit-for-bit (the shift cancels in every formula above)
    # and is surfaced as a note so it is never silent (Rule #36 honesty). A
    # negative first sample (time before ignition) is still corrupt and stays
    # rejected by `require`-style finiteness + the strictly-increasing check.
    t_start = times[0]
    if t_start < -1e-9:
        raise HTTPException(
            status_code=422,
            detail=f"{source_label} first sample has negative time t={t_start:.5f}s",
        )
    if t_start > 1e-9:
        times = [t - t_start for t in times]
        notes.append(
            f"note: {source_label} first sample at t={t_start:.5f}s anchored to t=0 "
            "(burn time + impulse are start-offset invariant)"
        )
    if any(
        (not math.isfinite(t)) or (not math.isfinite(th))
        for t, th, _ in points
    ):
        raise HTTPException(status_code=422, detail=f"{source_label} contains non-finite values")
    if any(th < 0.0 for th in thrusts):
        raise HTTPException(status_code=422, detail=f"{source_label} contains negative thrust")
    has_mdot = any(m is not None for m in mdots)
    if has_mdot:
        if any(m is None for m in mdots):
            raise HTTPException(
                status_code=422,
                detail=f"{source_label} mdot_kg_s must be present on every row or omitted entirely",
            )
        if any((not math.isfinite(float(m))) or float(m) < 0.0 for m in mdots if m is not None):
            raise HTTPException(
                status_code=422,
                detail=f"{source_label} contains invalid mdot_kg_s values",
            )

    total_impulse = 0.0
    consumed_mass = 0.0
    for i in range(len(times) - 1):
        dt = times[i + 1] - times[i]
        if dt <= 0.0:
            raise HTTPException(
                status_code=422,
                detail=f"{source_label} times must be strictly increasing",
            )
        total_impulse += 0.5 * (thrusts[i] + thrusts[i + 1]) * dt
        if has_mdot:
            consumed_mass += 0.5 * (float(mdots[i]) + float(mdots[i + 1])) * dt

    burn_time = times[-1] - times[0]
    if burn_time <= 0.0 or total_impulse <= 0.0:
        raise HTTPException(
            status_code=422,
            detail=f"{source_label} must have positive burn time and impulse",
        )
    avg_thrust = total_impulse / burn_time if burn_time > 0 else 0.0
    if has_mdot:
        if consumed_mass <= 0.0:
            raise HTTPException(
                status_code=422,
                detail=f"{source_label} mdot_kg_s integrates to zero consumed mass",
            )
        isp = total_impulse / (consumed_mass * G0)
        mass_flow = consumed_mass / burn_time
    else:
        isp = total_impulse / (propellant_mass_kg * G0) if propellant_mass_kg > 0 else 0.0
        mass_flow = propellant_mass_kg / burn_time if burn_time > 0 else 0.0

    notes.append(
        f"from {source_label} ({len(times)} pts, {burn_time:.2f}s): "
        f"peak {max(thrusts):.0f}N, avg {avg_thrust:.0f}N, "
        f"impulse {total_impulse:.0f} N·s"
    )
    if has_mdot and propellant_mass_kg > 0.0:
        mismatch = abs(consumed_mass - propellant_mass_kg) / propellant_mass_kg
        if mismatch > 0.05:
            notes.append(
                f"warning: mdot integrates to {consumed_mass:.2f} kg while "
                f"stage propellant_mass_kg is {propellant_mass_kg:.2f} kg"
            )
    return (avg_thrust, isp, burn_time, mass_flow, notes)


def _preview_from_curve(
    thrust_curve_ref: str, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    """Compute preview from actual CSV thrust curve via trapezoidal integration."""
    csv_path = _ROCKET_DATA_ROOT / thrust_curve_ref
    if not csv_path.is_file():
        raise HTTPException(
            status_code=422,
            detail=f"thrust curve CSV not found: {thrust_curve_ref}",
        )
    try:
        table = read_csv_path(csv_path)
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    header = [cell.strip().lower() for cell in table.header.cells]
    time_idx = next(
        (i for i, cell in enumerate(header) if cell.startswith("time") or cell == "t_s"),
        -1,
    )
    thrust_idx = next(
        (
            i
            for i, cell in enumerate(header)
            if cell.startswith("thrust") or cell == "thrust_n"
        ),
        -1,
    )
    mdot_idx = next(
        (i for i, cell in enumerate(header) if cell.startswith("mdot")),
        -1,
    )
    if time_idx < 0 or thrust_idx < 0:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{csv_path}:{table.header.line_number}: "
                "thrust curve header is missing time/thrust columns"
            ),
        )
    points: list[tuple[float, float, Optional[float]]] = []
    for record in table.rows:
        row = record.cells
        try:
            t = float(row[time_idx])
            thrust = float(row[thrust_idx])
            mdot = (
                float(row[mdot_idx])
                if mdot_idx >= 0
                and len(row) > mdot_idx
                and row[mdot_idx] != ""
                else None
            )
        except (ValueError, IndexError):
            continue
        points.append((t, thrust, mdot))
    return _preview_from_points(points, propellant_mass_kg, "thrust curve")


def _preview_solid(
    s: SolidStageInput, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    """Returns (thrust_N, isp_s, burn_time_s, mass_flow, notes).

    J-R7.11.12 Phase F.12 — Dual-thrust support.

    When `s.dual_thrust=True`, the preview reports the
    IMPULSE-WEIGHTED average thrust + total burn duration so the
    Tsiolkovsky ΔV calculation stays honest. Internally:

      total_impulse = boost_thrust * boost_duration + sustain_thrust * sustain_duration
      total_burn    = boost_duration + sustain_duration
      avg_thrust    = total_impulse / total_burn

    The Isp stays as authored (the operator should set the volumetric-
    weighted average; AIM-9-class SRMs typically run Isp ≈ 240s for
    both phases).
    """
    notes: List[str] = []

    if s.dual_thrust and all(v is not None for v in (
        s.boost_thrust_N, s.boost_duration_s,
        s.sustain_thrust_N, s.sustain_duration_s,
    )):
        bt = s.boost_thrust_N
        bd = s.boost_duration_s
        st = s.sustain_thrust_N
        sd = s.sustain_duration_s
        assert bt is not None and bd is not None and st is not None and sd is not None
        total_impulse = bt * bd + st * sd
        total_burn = bd + sd
        avg_thrust = total_impulse / total_burn if total_burn > 0 else 0.0
        mass_flow = avg_thrust / (s.isp_s * G0)
        consumed = mass_flow * total_burn
        notes.append(
            f"dual-thrust: boost {bt:.0f}N×{bd:.1f}s + sustain {st:.0f}N×{sd:.1f}s = "
            f"impulse-avg thrust {avg_thrust:.0f}N over {total_burn:.1f}s"
        )
        if consumed > propellant_mass_kg * 1.01:
            notes.append(
                f"warning: dual-thrust requested burn ({consumed:.1f} kg) exceeds "
                f"propellant mass ({propellant_mass_kg:.1f} kg); engine deplete early"
            )
            actual_burn = propellant_mass_kg / mass_flow if mass_flow > 0 else 0.0
            return (avg_thrust, s.isp_s, actual_burn, mass_flow, notes)
        return (avg_thrust, s.isp_s, total_burn, mass_flow, notes)

    # Constant-thrust assumption — average over the burn.
    mass_flow = s.nominal_thrust_N / (s.isp_s * G0)
    consumed = mass_flow * s.burn_time_s
    # Propellant-consistency clip via the shared helper — the SAME function
    # the run path (`presets._apply_stage_overrides`) now uses, so the
    # "physics-limited to X s" the operator reads here is bit-identical to the
    # burn the simulator flies
    # (J-GAP25, Rule #84 pre-flight↔runtime + Rule #100 sim-path convergence +
    # Rule #23 shared helper). Value is unchanged from the pre-refactor inline
    # `propellant_mass_kg / mass_flow` clip.
    realized_burn = realized_solid_burn_time_s(
        s.nominal_thrust_N, s.isp_s, s.burn_time_s, propellant_mass_kg
    )
    if consumed > propellant_mass_kg * 1.01:
        notes.append(
            f"warning: requested burn ({consumed:.1f} kg) exceeds "
            f"propellant mass ({propellant_mass_kg:.1f} kg); the engine "
            f"will deplete early."
        )
        return (s.nominal_thrust_N, s.isp_s, realized_burn, mass_flow, notes)
    if consumed < propellant_mass_kg * 0.99:
        notes.append(
            f"warning: only {consumed:.1f} of {propellant_mass_kg:.1f} kg "
            f"propellant consumed; engine cuts off before depletion."
        )
    return (s.nominal_thrust_N, s.isp_s, realized_burn, mass_flow, notes)


def _preview_liquid(
    s: LiquidStageInput, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    notes: List[str] = []
    spec = m13_py.liquid_engine.LiquidEngineSpec()
    spec.name = "preview"
    spec.nominal_thrust_vac_N = s.nominal_thrust_vac_N
    spec.nominal_thrust_sl_N = s.nominal_thrust_vac_N * (s.isp_sl_s / s.isp_vac_s)
    spec.isp_vac_s = s.isp_vac_s
    spec.isp_sl_s = s.isp_sl_s
    spec.mixture_ratio = s.mixture_ratio
    spec.min_throttle = 0.2
    spec.max_throttle = 1.0
    eng = m13_py.liquid_engine.LiquidEngine(spec)
    eng.load_propellant(propellant_mass_kg)
    eng.arm()

    # Use vacuum thrust + Isp at the chosen throttle as the steady-state
    # preview; we are not stepping the engine through atmospheric ascent
    # here (that's the job of the Simulator main loop, blocked on R3.7.4).
    thrust_N = s.nominal_thrust_vac_N * s.throttle
    isp_used = s.isp_vac_s
    mass_flow = thrust_N / (isp_used * G0)
    burn_time = propellant_mass_kg / mass_flow
    if s.throttle < 0.5:
        notes.append(
            f"deep throttling ({s.throttle:.2f}): real engines see Isp "
            f"penalty; preview uses vacuum-design Isp."
        )
    return (thrust_N, isp_used, burn_time, mass_flow, notes)


def _preview_hybrid(
    s: HybridStageInput, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    notes: List[str] = []
    spec = m13_py.hybrid_engine.HybridEngineSpec()
    spec.name = "preview"
    spec.isp_vac_design_s = s.isp_vac_design_s
    spec.isp_vac_lean_s = s.isp_vac_design_s * 0.95
    spec.isp_vac_rich_s = s.isp_vac_design_s * 0.95
    spec.isp_sl_design_s = s.isp_sl_design_s
    spec.isp_sl_lean_s = s.isp_sl_design_s * 0.95
    spec.isp_sl_rich_s = s.isp_sl_design_s * 0.95
    spec.of_design = s.of_design
    spec.of_lean = s.of_design * 0.7
    spec.of_rich = s.of_design * 1.3
    # of_high_factor > of_low_factor > 0 (HybridEngineSpec validator).
    spec.of_low_factor = 0.90
    spec.of_high_factor = 0.95
    spec.regression_a_m_s = s.regression_a_m_s
    spec.regression_n = s.regression_n
    spec.regression_m = 0.0
    spec.initial_port_radius_m = s.initial_port_radius_m
    spec.grain_outer_radius_m = s.grain_outer_radius_m
    spec.grain_length_m = s.grain_length_m
    spec.fuel_density_kg_m3 = 920.0  # HTPB
    spec.max_ox_flow_kg_s = s.max_ox_flow_kg_s

    try:
        m13_py.hybrid_engine.HybridEngine(spec)
    except Exception as e:  # pragma: no cover — caught here so we
        # can surface as 422 below.
        raise HTTPException(
            status_code=422,
            detail=f"hybrid engine spec rejected by backend: {e}",
        ) from e

    # Steady-state at design O/F, using vacuum Isp.
    isp_used = s.isp_vac_design_s
    # Approximate steady-state regression-rate-driven mass flow.
    # ṁ_fuel = ρ · A_burn · ṙ; with ṙ = a · G_ox^n at the initial port radius,
    # A_burn = 2π r₀ L. The total mass flow is ṁ_fuel · (1 + O/F).
    A_burn = 2.0 * math.pi * s.initial_port_radius_m * s.grain_length_m
    G_ox = s.max_ox_flow_kg_s / (math.pi * s.initial_port_radius_m**2 + 1e-9)
    rdot = s.regression_a_m_s * G_ox**s.regression_n
    mdot_fuel = spec.fuel_density_kg_m3 * A_burn * rdot
    mass_flow_total = mdot_fuel * (1.0 + s.of_design)
    mass_flow_total = max(mass_flow_total, 1e-3)
    thrust_N = mass_flow_total * isp_used * G0
    burn_time = propellant_mass_kg / mass_flow_total
    notes.append(
        "hybrid: regression-rate model uses initial-port geometry; real "
        "engines accelerate as port grows."
    )
    return (thrust_N, isp_used, burn_time, mass_flow_total, notes)


def _preview_air_breathing_deck(
    s: AirBreathingDeckStageInput, kind: str, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    """Turbofan/turbojet deck preview — drives the C++ AirBreathingDeckEngine.

    Returns (thrust_N, isp_s, endurance_s, mass_flow, notes). ΔV is N/A for an
    air-breather; the dispatch still computes a Tsiolkovsky number from isp+fuel
    for table consistency, but the notes flag it as non-physical here.
    """
    notes: List[str] = []
    fuel = s.fuel_mass_kg if s.fuel_mass_kg is not None else propellant_mass_kg
    if kind == "turbofan":
        spec = m13_py.propulsion.turbofan_deck_spec(
            max_thrust_n=s.max_thrust_n, fuel_mass_kg=fuel)
    else:
        spec = m13_py.propulsion.turbojet_deck_spec(
            max_thrust_n=s.max_thrust_n, fuel_mass_kg=fuel)
    spec.idle_throttle = s.idle_throttle
    eng = m13_py.propulsion.AirBreathingDeckEngine(spec)
    # Evaluate at the chosen cruise condition (ISA-ish at altitude).
    atm = m13_py.atmosphere
    # Use a simple ISA sample via the standard atmosphere helper if present;
    # otherwise fall back to sea-level density scaled by a rough lapse.
    inp = m13_py.propulsion.PropulsionInputs()
    inp.throttle_0_1 = s.throttle
    inp.mach = s.mach
    inp.altitude_m = s.altitude_m
    inp.ambient_pressure_Pa = 101325.0
    inp.ambient_temperature_K = 288.15
    # Preview density from the shared atmosphere table (Rule #108, #23, #64) —
    # the same densified US-Standard-1976 ``isa_standard`` table the run path
    # reads, replacing the crude exponential-atmosphere fit. The preview is a
    # stateless per-stage surface with no rocket-level envelope, so it uses the
    # default profile; a guided RUN still reads the vehicle's own profile.
    inp.density_kg_m3 = atmosphere_lookup.density(
        s.altitude_m, atmosphere_lookup.DEFAULT_PROFILE_ID)
    del atm  # not needed for the deck preview (density from the table above)
    r = eng.evaluate(inp)
    thrust_N = _safe_float(r.thrust)
    isp_s = _safe_float(r.specific_impulse)
    mass_flow = _safe_float(r.mass_flow)
    endurance_s = fuel / mass_flow if mass_flow > 0 else 0.0
    notes.append(
        f"{kind}: air-breathing; propellant_mass_kg = fuel only (air is free)."
    )
    notes.append(
        f"{kind}: ΔV (Tsiolkovsky) is N/A for an air-breather — endurance "
        f"≈ {endurance_s:.0f} s at {int(s.throttle * 100)}% throttle is the "
        f"figure of merit; thrust responds to throttle each tick at run time."
    )
    if thrust_N < 1.0:
        notes.append(
            f"{kind}: near-zero thrust at Mach {s.mach:.2f}, alt "
            f"{s.altitude_m:.0f} m (check density/throttle)."
        )
    return (thrust_N, isp_s, endurance_s, mass_flow, notes)


def _preview_ramjet(
    s: RamjetStageInput, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    """Returns (thrust_N, isp_s, burn_time_s, mass_flow, notes)."""
    notes: List[str] = []
    # J-R7.8.4 — Use operator-authored fields when provided (Rule #16
    # closure: pre-J-R7.8.4 the TS interface had these but Python
    # silently dropped them; operators saw a fuel mass on screen but
    # the preview used `propellant_mass_kg` only).
    fuel_mass = s.fuel_mass_kg if s.fuel_mass_kg is not None else propellant_mass_kg
    factory_kwargs = {
        "capture_area_m2": s.capture_area_m2,
        "design_mach": s.design_mach,
        "design_altitude_m": s.design_altitude_m,
        "fuel_mass_total_kg": fuel_mass,
    }
    if s.inlet_half_angle_deg is not None:
        factory_kwargs["cone_half_angle_deg"] = s.inlet_half_angle_deg
    if s.fuel_heat_of_combustion_J_per_kg is not None:
        factory_kwargs["fuel_heating_value_J_per_kg"] = (
            s.fuel_heat_of_combustion_J_per_kg
        )
    spec = build_ramjet_spec(**factory_kwargs)

    try:
        _time, _thrust, _fflow, summary = simulate_ramjet_burn(
            spec,
            mach=s.mach,
            altitude_m=s.altitude_m,
            throttle=s.throttle,
            dt=0.1,
            max_duration_s=120.0,
        )
    except Exception as e:
        raise HTTPException(
            status_code=422,
            detail=f"ramjet simulation rejected by backend: {e}",
        ) from e

    thrust_N = summary.avg_thrust_N
    isp_s = summary.avg_isp_fuel_s
    burn_time = summary.burn_time_s
    mass_flow = (
        summary.fuel_consumed_kg / burn_time if burn_time > 0 else 0.0
    )

    notes.append(
        "ramjet: air-breathing; propellant_mass_kg = fuel only (air is free)."
    )
    if summary.final_verdict == "OutOfFuel":
        notes.append("ramjet: fuel depleted during simulation.")
    elif thrust_N < 1.0:
        notes.append(
            f"ramjet: near-zero thrust at Mach {s.mach:.1f}, "
            f"alt {s.altitude_m:.0f} m — engine may be outside envelope."
        )

    return (thrust_N, isp_s, burn_time, mass_flow, notes)


def _preview_scramjet(
    s: ScramjetStageInput, propellant_mass_kg: float
) -> tuple[float, float, float, float, List[str]]:
    """Returns (thrust_N, isp_s, burn_time_s, mass_flow, notes)."""
    notes: List[str] = []
    # J-R7.8.4 — Same wire-through pattern as `_preview_ramjet` (Rule
    # #16 closure: operator-authored fields now reach the factory
    # instead of being silently dropped).
    fuel_mass = s.fuel_mass_kg if s.fuel_mass_kg is not None else propellant_mass_kg
    factory_kwargs = {
        "capture_area_m2": s.capture_area_m2,
        "design_mach": s.design_mach,
        "design_altitude_m": s.design_altitude_m,
        "fuel_mass_total_kg": fuel_mass,
        "minimum_lighting_mach": s.minimum_lighting_mach,
    }
    if s.fuel_heat_of_combustion_J_per_kg is not None:
        factory_kwargs["combustor_fuel_heating_value_J_per_kg"] = (
            s.fuel_heat_of_combustion_J_per_kg
        )
    spec = build_scramjet_spec(**factory_kwargs)
    # Scramjet factory hardcodes `inlet.ramp_angle_rad = 0.2618`
    # (~15°); override after construction when the operator authored
    # a value. Conversion: deg → rad.
    if s.inlet_half_angle_deg is not None:
        spec.inlet.ramp_angle_rad = math.radians(s.inlet_half_angle_deg)

    try:
        summary = simulate_scramjet_burn(
            spec,
            mach=s.mach,
            altitude_m=s.altitude_m,
            throttle=s.throttle,
            dt=0.1,
            max_duration_s=120.0,
        )
    except Exception as e:
        raise HTTPException(
            status_code=422,
            detail=f"scramjet simulation rejected by backend: {e}",
        ) from e

    thrust_N = summary.avg_thrust_N
    isp_s = summary.avg_isp_s
    burn_time = summary.burn_time_s
    mass_flow = (
        summary.fuel_consumed_kg / burn_time if burn_time > 0 else 0.0
    )

    notes.append(
        "scramjet: air-breathing; propellant_mass_kg = fuel only (air is free)."
    )
    if summary.final_verdict == "OutOfFuel":
        notes.append("scramjet: fuel depleted during simulation.")
    elif thrust_N < 1.0:
        notes.append(
            f"scramjet: near-zero thrust at Mach {s.mach:.1f}, "
            f"alt {s.altitude_m:.0f} m — engine may be below lighting Mach "
            f"({s.minimum_lighting_mach:.1f}) or outside envelope."
        )
    if summary.steps_derated > 0:
        notes.append(
            f"scramjet: {summary.steps_derated} steps derated due to "
            f"high enthalpy."
        )

    return (thrust_N, isp_s, burn_time, mass_flow, notes)


_STAGE_KIND_PREVIEWERS = {
    "solid": (
        "solid",
        lambda st, payload: _preview_solid(payload, st.propellant_mass_kg),
    ),
    "liquid": (
        "liquid",
        lambda st, payload: _preview_liquid(payload, st.propellant_mass_kg),
    ),
    "hybrid": (
        "hybrid",
        lambda st, payload: _preview_hybrid(payload, st.propellant_mass_kg),
    ),
    "turbofan": (
        "turbofan",
        lambda st, payload: _preview_air_breathing_deck(
            payload, st.kind, st.propellant_mass_kg
        ),
    ),
    "turbojet": (
        "turbojet",
        lambda st, payload: _preview_air_breathing_deck(
            payload, st.kind, st.propellant_mass_kg
        ),
    ),
    "ramjet": (
        "ramjet",
        lambda st, payload: _preview_ramjet(payload, st.propellant_mass_kg),
    ),
    "scramjet": (
        "scramjet",
        lambda st, payload: _preview_scramjet(payload, st.propellant_mass_kg),
    ),
    "coast": (
        None,
        lambda st, _payload: _preview_coast(st.propellant_mass_kg),
    ),
}


def _preview_stage_kind(st: StagePreviewInput):
    preview_spec = _STAGE_KIND_PREVIEWERS.get(st.kind)
    if preview_spec is None:
        raise HTTPException(
            status_code=422,
            detail=f"stage '{st.name}': unsupported kind '{st.kind}'",
        )
    payload_name, previewer = preview_spec
    payload = getattr(st, payload_name) if payload_name is not None else None
    if payload_name is not None and payload is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"stage '{st.name}': kind={st.kind} requires "
                f"`{payload_name}` payload"
            ),
        )
    return previewer(st, payload)


# ──────────────────────────────────────────────────────────────────────
# Endpoint
# ──────────────────────────────────────────────────────────────────────


@router.post("/preview", response_model=PropulsionPreviewResponse)
def preview_propulsion(req: PropulsionPreviewRequest) -> PropulsionPreviewResponse:
    """Roll-up a multi-stage stack into per-stage + cumulative ΔV."""

    # Walk stages bottom-up (ground side burns first).
    upper_mass = 0.0
    for st in reversed(req.stages):
        upper_mass += st.dry_mass_kg + st.propellant_mass_kg

    results: List[StagePreviewResult] = []
    cumulative_dv = 0.0
    cumulative_burn = 0.0
    total_propellant = 0.0

    # Recompute the running stack mass top-down (stage 1 burns first).
    stack_mass = upper_mass
    initial_total_mass = upper_mass

    for st in req.stages:
        # Curve mode: compute from real CSV (bypasses kind-specific scalars).
        if st.propulsion_mode == "curve" and st.thrust_curve_ref:
            thrust, isp, burn, mflow, notes = _preview_from_curve(
                st.thrust_curve_ref, st.propellant_mass_kg
            )
        elif st.propulsion_mode == "table":
            if not st.operator_thrust_curve:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"stage '{st.name}': propulsion_mode='table' requires "
                        "operator_thrust_curve"
                    ),
                )
            source = (
                "uploaded thrust CSV"
                if st.thrust_profile_source == "uploaded_csv"
                else "operator-authored thrust profile"
            )
            thrust, isp, burn, mflow, notes = _preview_from_points(
                [
                    (p.t_s, p.thrust_N, p.mdot_kg_s)
                    for p in st.operator_thrust_curve
                ],
                st.propellant_mass_kg,
                source,
            )
        else:
            thrust, isp, burn, mflow, notes = _preview_stage_kind(st)

        # Tsiolkovsky on the current stack: m_initial → m_final.
        # J-R7.11.1 — For coast stages (propellant=0) the rocket equation
        # collapses to ln(m_initial / m_initial) = 0 → 0 ΔV. We short-
        # circuit instead of dividing to avoid log(1) numerical noise
        # and to keep the contract `delta_v == 0` exact (rather than
        # ±1e-16). Powered stages keep the standard form.
        m_initial = stack_mass
        m_final = m_initial - st.propellant_mass_kg
        if st.kind == "coast" or st.propellant_mass_kg == 0:
            delta_v = 0.0
        else:
            if m_final <= 0:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"stage '{st.name}': propellant mass exceeds remaining "
                        f"stack mass ({m_initial:.1f} kg)."
                    ),
                )
            delta_v = isp * G0 * math.log(m_initial / m_final)

        results.append(
            StagePreviewResult(
                name=st.name,
                kind=st.kind,
                dry_mass_kg=st.dry_mass_kg,
                propellant_mass_kg=st.propellant_mass_kg,
                average_thrust_N=_safe_float(thrust),
                isp_used_s=_safe_float(isp),
                burn_time_s=_safe_float(burn),
                total_impulse_Ns=_safe_float(thrust * burn),
                mass_flow_rate_kg_s=_safe_float(mflow),
                delta_v_mps=_safe_float(delta_v),
                stack_mass_initial_kg=_safe_float(m_initial),
                stack_mass_final_kg=_safe_float(m_final),
                notes=notes,
            )
        )

        cumulative_dv += delta_v
        cumulative_burn += burn
        total_propellant += st.propellant_mass_kg

        # After this stage burns out + jettisons (dry mass jettisoned with it).
        stack_mass = m_final - st.dry_mass_kg
        if stack_mass <= 0:
            # Edge case: no further stages remain.
            stack_mass = 0.0

    return PropulsionPreviewResponse(
        stages=results,
        total_delta_v_mps=_safe_float(cumulative_dv),
        total_burn_time_s=_safe_float(cumulative_burn),
        total_propellant_kg=_safe_float(total_propellant),
        total_initial_mass_kg=_safe_float(initial_total_mass),
        bindings_ok=True,
    )


@router.get("/preview")
def preview_index() -> dict:
    """Index endpoint — lists supported stage kinds.

    J-R7.11.1 — `coast` added to the list of supported kinds.
    """
    return {
        "stage_kinds": [
            {"id": "solid", "endpoint": "/api/propulsion/preview"},
            {"id": "liquid", "endpoint": "/api/propulsion/preview"},
            {"id": "hybrid", "endpoint": "/api/propulsion/preview"},
            {"id": "turbofan", "endpoint": "/api/propulsion/preview"},
            {"id": "turbojet", "endpoint": "/api/propulsion/preview"},
            {"id": "ramjet", "endpoint": "/api/propulsion/preview"},
            {"id": "scramjet", "endpoint": "/api/propulsion/preview"},
            {"id": "coast", "endpoint": "/api/propulsion/preview"},
        ],
        "max_stages": 4,
        "bindings_ok": True,
    }
