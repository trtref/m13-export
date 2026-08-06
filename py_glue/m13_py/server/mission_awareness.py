"""R5.14 — Mission Awareness Cockpit backend.

Two cooperating services for the operator HUD:

1. **Recommendations engine** — rule-based scanner that ingests
   ``MissionContext`` (current state + envelope + faults) and emits
   ``Recommendation`` objects. Each rule is a pure function so the
   ground UI gets deterministic suggestions per tick and the test
   suite can pin behaviour exactly.

2. **ImpactPredictor** — ballistic-with-drag forward Euler
   integrator. **R5.14.12 (2026-05-18)**: the integrator + MC
   dispersion path has been promoted to C++ under
   ``jihad::estimator::ImpactPredictor`` so the same bytes run on
   the ground server (via pybind11), in the browser (WASM), and —
   once embedded promotion lands — on the flight FC. This module
   now contains a thin Python shim that forwards to the C++ engine.

   *Dispersion mode (R5.14.6)* — when ``ImpactRequest.dispersion.enabled``
   is true the C++ predictor runs an additional Monte-Carlo pass (N
   deterministic samples) over Gaussian-perturbed wind, drag
   coefficient and mass, then returns the 1σ/3σ covariance ellipse
   of the landing points. The MC pass is opt-in so the existing
   single-shot callers pay zero extra cost. The legacy Python
   implementation is preserved as ``_predict_impact_python_legacy``
   for the parity test that locks the C++ port against drift.

Both services are read-only — no state mutations, no audit rows and no
post-launch command authority. The HUD polls; the engine recomputes and
reports qualification violations for operator awareness.

Endpoints
---------

* ``POST /api/awareness/recommend``  → list of Recommendation
* ``POST /api/awareness/impact``     → ImpactPrediction
* ``WS   /api/awareness/ws``         → live recommendation stream

@req SR-AWARE-001 @req SR-AWARE-002 @req SR-AWARE-003 @req SR-AWARE-004
@req SR-AWARE-005 @req SR-IMP-001 @req SR-IMP-002 @req SR-IMP-003
@req SR-IMP-CPP-003
"""
from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from ._warnings import monte_carlo_sampling_advisory
from .auth import current_user, verify_token
from .integrator_policy import DEFAULT_SIM_DT_S

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Wire format — context the UI sends in
# ---------------------------------------------------------------------------

class Vector3(BaseModel):
    x: float
    y: float
    z: float


class StateSnapshot(BaseModel):
    """Subset of telemetry the awareness engine cares about."""
    pos_ned_m:        Vector3 = Field(..., description="Position NED (m).")
    vel_ned_mps:      Vector3 = Field(..., description="Velocity NED (m/s).")
    altitude_m:       float
    mach:             float = Field(..., ge=0.0)
    speed_mps:        float = Field(..., ge=0.0)
    accel_body_g:     float = Field(default=0.0,
                                     description="Lateral g-load (body frame).")
    mass_kg:          float = Field(..., gt=0.0)
    fuel_remaining_pct: float = Field(default=100.0, ge=0.0, le=100.0)


class EnvelopeLimits(BaseModel):
    """Per-flight published envelope. Above these → recommendations fire."""
    altitude_max_m:   float = Field(default=80_000.0, gt=0.0)
    mach_max:         float = Field(default=8.0, gt=0.0)
    accel_max_g:      float = Field(default=12.0, gt=0.0)
    fuel_warning_pct: float = Field(default=10.0, ge=0.0, le=100.0)


class MissionContext(BaseModel):
    """Body of ``POST /api/awareness/recommend``."""
    state: StateSnapshot
    envelope: EnvelopeLimits = Field(default_factory=EnvelopeLimits)
    flight_phase: str = Field(default="boost")
    geofence_breach_predicted: bool = Field(
        default=False,
        description="Geofence module predicts breach within next horizon.",
    )
    backup_controller_available: bool = Field(default=False)


# ---------------------------------------------------------------------------
# Wire format — outputs
# ---------------------------------------------------------------------------

Severity = str  # "info" | "warning" | "critical"


class Recommendation(BaseModel):
    rule_id: str
    severity: Severity
    title: str
    rationale: str
    action: Optional[str] = Field(
        default=None,
        description=(
            "Suggested diagnostic or configuration action (for example "
            "'record_violation' or 'switch_gnc'). This field never carries "
            "post-launch stop authority."
        ),
    )


class RecommendationsResponse(BaseModel):
    recommendations: List[Recommendation]


# ---------------------------------------------------------------------------
# WS-only response — adds the dominant severity so the cockpit's
# GlanceableStatusBar can update without recomputing from the list.
# Mirrors the TS helper `dominantSeverity()` in web/src/api/awareness.ts.
# ---------------------------------------------------------------------------
class RecommendationsStreamFrame(BaseModel):
    """Per-tick WS payload pushed by ``/api/awareness/ws``.

    ``overall_severity`` is the highest severity in ``recommendations``
    (``critical`` > ``warning`` > ``info``) or ``None`` when the list
    is empty (nominal). The cockpit's GlanceableStatusBar consumes
    this field directly — server-computed so the heatmap colour is
    centralised (no parallel client classifier).
    """
    type: str = Field(default="recommendations",
                      description="Frame discriminator; constant.")
    recommendations: List[Recommendation]
    overall_severity: Optional[Severity] = Field(
        default=None,
        description=(
            "Highest severity across the list, or null if empty. "
            "Maps directly to GlanceableStatusBar.severity."
        ),
    )
    tick: int = Field(
        default=0, ge=0,
        description="Server-side monotonic counter — same connection only.",
    )


class DispersionInputs(BaseModel):
    """Optional Monte-Carlo dispersion knobs for the impact predictor.

    Disabled by default — the impact endpoint stays pointwise unless the
    caller explicitly asks for an ellipse. All sigmas are 1-σ values
    (not 3-σ), matching the convention in ``mc_runner.DispersionConfig``.
    """
    enabled: bool = Field(
        default=False,
        description="Run Monte-Carlo dispersion pass + return ellipse.",
    )
    n_samples: int = Field(
        default=50, ge=4, le=256,
        description=(
            "Monte-Carlo sample count (4..256). Default 50 — Zarchan Ch.4: "
            "the sample-σ scatter is ≈ σ/√(2(n-1)), so n=50 ⇒ ±10.1% on the "
            "ellipse semi-axes (the endorsed 'sufficient' tradeoff). n<20 ⇒ "
            "large errors; >100 ⇒ ≤5%. (Raised from 32 = ±12.7%, J-R7.48.)"
        ),
    )
    seed: int = Field(
        default=42,
        description="RNG seed — same seed + same context → same ellipse.",
    )
    wind_sigma_mps: float = Field(default=3.0, ge=0.0, le=30.0)
    drag_coeff_sigma_pct: float = Field(default=10.0, ge=0.0, le=50.0)
    mass_sigma_pct: float = Field(default=3.0, ge=0.0, le=20.0)


class ImpactRequest(BaseModel):
    state: StateSnapshot
    target_pos_ned_m: Optional[Vector3] = None
    drag_coeff: float = Field(default=0.3, ge=0.0)
    ref_area_m2:  float = Field(default=0.05, gt=0.0)
    air_density_kgpm3: float = Field(
        default=1.225, gt=0.0,
        description=(
            "Sea-level reference density (kg/m³). Anchors the altitude-varying "
            "US-Std-1976 profile — density is scaled by air_density_kgpm3/1.225 "
            "at every altitude (default 1.225 → the canonical profile unscaled). "
            "No longer a constant applied at all altitudes."
        ),
    )
    gravity_mps2: float = Field(default=9.80665, gt=0.0)
    max_horizon_s: float = Field(default=300.0, gt=0.0, le=3600.0)
    dt_s: float = Field(default=DEFAULT_SIM_DT_S, gt=0.0, le=1.0)
    dispersion: DispersionInputs = Field(default_factory=DispersionInputs)


class ImpactEllipse(BaseModel):
    """2-D ground-plane dispersion ellipse expressed in NED.

    Geometry:

      * ``center_north_m`` / ``center_east_m`` — mean landing point
        (= sample mean of the MC pass, NOT the nominal pointwise impact).
      * ``semi_major_m`` / ``semi_minor_m`` — k-σ shell semi-axes,
        with ``k=1`` for sigma1 and ``k=3`` for sigma3.
      * ``rotation_rad`` — angle from +North to semi-major axis,
        CCW positive, in (-π/2, π/2].

    In 2-D, the k=1 shell covers ≈39.3 %, k=3 shell ≈98.9 %
    (NOT the 1-D 68 %/99.7 %). The UI legend reflects this.
    """
    center_north_m: float
    center_east_m: float
    semi_major_m: float = Field(..., ge=0.0)
    semi_minor_m: float = Field(..., ge=0.0)
    rotation_rad: float


class ImpactPrediction(BaseModel):
    predicted_impact_pos_ned_m: Vector3
    time_to_impact_s: float
    horizontal_range_m: float
    miss_distance_m: Optional[float] = None
    integration_steps: int
    converged: bool = Field(
        ...,
        description=(
            "True iff the projectile crossed altitude=0 within max_horizon_s; "
            "false means the prediction was truncated."
        ),
    )
    # ── Dispersion (R5.14.6) — populated only when request.dispersion.enabled
    sigma1_ellipse: Optional[ImpactEllipse] = Field(
        default=None,
        description="1-σ landing ellipse (≈39.3 % in 2-D). Null unless MC ran.",
    )
    sigma3_ellipse: Optional[ImpactEllipse] = Field(
        default=None,
        description="3-σ landing ellipse (≈98.9 % in 2-D). Null unless MC ran.",
    )
    dispersion_samples: int = Field(
        default=0,
        ge=0,
        description="Number of MC samples that converged (0 = no MC run).",
    )
    sampling_advisory: Optional[str] = Field(
        default=None,
        description=(
            "Zarchan Ch.4 advisory when the requested dispersion n_samples is "
            "below 20 (σ/CEP estimate unreliable). Null when n_samples ≥ 20 or "
            "no MC ran. Non-blocking — surfaced so the ellipse is not read as "
            "precise. @req Rule #13 Rule #34"
        ),
    )


# ---------------------------------------------------------------------------
# Recommendations engine
# ---------------------------------------------------------------------------

# Each rule is a pure function: ``(MissionContext) -> List[Recommendation]``.
RuleFn = Callable[[MissionContext], List[Recommendation]]


def rule_altitude_envelope(ctx: MissionContext) -> List[Recommendation]:
    """R-001 — altitude > envelope.altitude_max_m → critical."""
    if ctx.state.altitude_m > ctx.envelope.altitude_max_m:
        return [Recommendation(
            rule_id="R-001",
            severity="critical",
            title="Altitude envelope breach",
            rationale=(
                f"altitude_m = {ctx.state.altitude_m:.1f} > "
                f"envelope_max = {ctx.envelope.altitude_max_m:.1f}"
            ),
            action="record_violation",
        )]
    return []


def rule_mach_envelope(ctx: MissionContext) -> List[Recommendation]:
    """R-002 — mach > envelope.mach_max → critical."""
    if ctx.state.mach > ctx.envelope.mach_max:
        return [Recommendation(
            rule_id="R-002",
            severity="critical",
            title="Mach envelope breach",
            rationale=(
                f"mach = {ctx.state.mach:.2f} > "
                f"envelope_max = {ctx.envelope.mach_max:.2f}"
            ),
            action="record_violation",
        )]
    return []


def rule_low_fuel_during_boost(ctx: MissionContext) -> List[Recommendation]:
    """R-003 — low fuel while still in boost phase → warning."""
    if (ctx.flight_phase == "boost"
            and ctx.state.fuel_remaining_pct < ctx.envelope.fuel_warning_pct):
        return [Recommendation(
            rule_id="R-003",
            severity="warning",
            title="Low fuel during boost",
            rationale=(
                f"fuel_remaining = {ctx.state.fuel_remaining_pct:.1f}% < "
                f"warn_at = {ctx.envelope.fuel_warning_pct:.1f}% "
                f"during phase={ctx.flight_phase!r}"
            ),
            action="prepare_burnout_sequence",
        )]
    return []


def rule_geofence_breach(ctx: MissionContext) -> List[Recommendation]:
    """R-005 — predicted geofence breach → critical violation report."""
    if ctx.geofence_breach_predicted:
        return [Recommendation(
            rule_id="R-005",
            severity="critical",
            title="Geofence breach predicted",
            rationale=(
                "Geofence module forecasts trajectory exits authorised "
                "operating region within prediction horizon."
            ),
            action="record_violation",
        )]
    return []


def rule_high_g_load(ctx: MissionContext) -> List[Recommendation]:
    """R-006 — accel above structural margin → warning."""
    if ctx.state.accel_body_g > ctx.envelope.accel_max_g:
        return [Recommendation(
            rule_id="R-006",
            severity="warning",
            title="High lateral g-load",
            rationale=(
                f"accel_body_g = {ctx.state.accel_body_g:.2f} > "
                f"envelope_max = {ctx.envelope.accel_max_g:.2f}"
            ),
            action="reduce_command_authority",
        )]
    return []


# Registry — order is the evaluation order shown to the operator.
DEFAULT_RULES: List[RuleFn] = [
    rule_altitude_envelope,
    rule_mach_envelope,
    rule_low_fuel_during_boost,
    rule_geofence_breach,
    rule_high_g_load,
]

# Severity ranking — used to sort the response (most critical first).
_SEVERITY_RANK: Dict[Severity, int] = {
    "critical": 0,
    "warning":  1,
    "info":     2,
}


def evaluate(
    ctx: MissionContext,
    rules: Optional[List[RuleFn]] = None,
) -> List[Recommendation]:
    """Run every rule + return recommendations sorted by severity."""
    rules = rules if rules is not None else DEFAULT_RULES
    out: List[Recommendation] = []
    for rule in rules:
        out.extend(rule(ctx))
    out.sort(key=lambda r: (_SEVERITY_RANK.get(r.severity, 99), r.rule_id))
    return out


def dominant_severity(recs: List[Recommendation]) -> Optional[Severity]:
    """Return the highest severity in ``recs``, or None if empty.

    Mirror of the TS helper `dominantSeverity()` in
    `web/src/api/awareness.ts`. Centralised here so the WS payload
    advertises the GlanceableStatusBar colour without the client
    having to re-derive — preserving "backend is single source of
    truth" for visual classification.
    """
    if not recs:
        return None
    # Lower rank = higher severity (critical=0, warning=1, info=2).
    best = min(_SEVERITY_RANK.get(r.severity, 99) for r in recs)
    for sev, rank in _SEVERITY_RANK.items():
        if rank == best:
            return sev
    return None


# ---------------------------------------------------------------------------
# Impact predictor
# ---------------------------------------------------------------------------

@dataclass
class _SimResult:
    """Single forward-Euler integration result (internal)."""
    pos_n: float
    pos_e: float
    pos_d: float
    t: float
    steps: int
    converged: bool


# ---------------------------------------------------------------------------
# US Standard Atmosphere 1976 density profile — canonical 7-point grid.
#
# Byte-identical MIRROR of the C++ table in
# ``core_cpp/src/estimator/impact_predictor.cpp`` (``kUsStdDensityKgpm3``), of
# ``make_default_atmosphere()`` in ``rocket_simulator_factory.hpp``, and of
# ``presets.py::_STD_DENSITY_KG_M3`` — the same profile the 6-DOF Simulator
# (this predictor's declared ``truth_source``) flies through. Kept local so the
# pure-Python legacy path stays self-contained (Rule #29); drift against the
# truth_source is guarded by the Rule #109 budget-validation test
# (``test_mission_awareness_convergence.py::
#   test_density_model_matches_truth_source_atmosphere``). Rule #108 escape.
# ---------------------------------------------------------------------------
_US_STD_ALTITUDE_M: Tuple[float, ...] = (
    0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0,
)
_US_STD_DENSITY_KG_M3: Tuple[float, ...] = (
    1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7,
)
# Sea-level anchor — first row of the profile; the request's
# ``air_density_kgpm3`` scales the whole column relative to this value.
_US_STD_SEA_LEVEL_DENSITY_KG_M3: float = 1.225


def _us_std_1976_density_kgpm3(altitude_m: float) -> float:
    """US Standard Atmosphere 1976 air density at a geometric altitude (m).

    Linear interpolation over the canonical 7-point grid — replicates
    ``AtmosphereModel::linear_interp`` clamp + interpolation semantics
    exactly (only ``+ - * /``, no ``math`` calls) so this pure-Python
    path and the C++ ``us_std_1976_density_kgpm3`` stay bit-exact (the
    ``integration_steps``-exact parity assertion depends on it).

    Below 0 m returns the sea-level value; above 100 km the 100-km
    (near-vacuum) value — matching the C++ clamp semantics.
    """
    alt = _US_STD_ALTITUDE_M
    den = _US_STD_DENSITY_KG_M3
    n = len(alt)
    if altitude_m <= alt[0]:
        return den[0]
    if altitude_m >= alt[n - 1]:
        return den[n - 1]
    # First grid point strictly greater than altitude (std::upper_bound).
    i_upper = 1
    while i_upper < n and alt[i_upper] <= altitude_m:
        i_upper += 1
    i_lower = i_upper - 1
    x0 = alt[i_lower]
    x1 = alt[i_upper]
    y0 = den[i_lower]
    y1 = den[i_upper]
    t = (altitude_m - x0) / (x1 - x0)
    return y0 + t * (y1 - y0)


def _simulate_one(
    *,
    pos0: Tuple[float, float, float],
    vel0: Tuple[float, float, float],
    mass_kg: float,
    drag_coeff: float,
    ref_area_m2: float,
    air_density_kgpm3: float,
    gravity_mps2: float,
    max_horizon_s: float,
    dt_s: float,
    wind_ned_mps: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> _SimResult:
    """Forward-Euler ballistic-with-drag integrator (single trajectory).

    Stops when the projectile crosses ground level (``pos.z >= 0`` in NED)
    or after ``max_horizon_s``. Drag uses *air-relative* velocity:

        v_rel = v - wind
        F_drag = -0.5 * ρ * Cd * A * |v_rel| * v_rel

    Setting ``wind = (0, 0, 0)`` recovers the original deterministic path,
    which lets us reuse the same function for both the nominal pass and
    every Monte-Carlo sample (no behavioural drift between modes).
    """
    pos = [pos0[0], pos0[1], pos0[2]]
    vel = [vel0[0], vel0[1], vel0[2]]

    inv_mass = 1.0 / mass_kg
    # Density is altitude-varying (US-Std-1976 profile), sampled each step.
    # ``air_density_kgpm3`` is the sea-level anchor that scales the whole
    # column (default 1.225 → the profile unscaled; x*1.0 is bit-exact).
    sea_level_scale = air_density_kgpm3 / _US_STD_SEA_LEVEL_DENSITY_KG_M3
    g_down = gravity_mps2
    wn, we, wd = wind_ned_mps

    n_steps_max = max(1, int(max_horizon_s / dt_s))
    dt = dt_s
    t = 0.0
    converged = False
    steps = 0

    for _ in range(n_steps_max):
        # Air-relative velocity (so wind drift accumulates over time).
        vrx = vel[0] - wn
        vry = vel[1] - we
        vrz = vel[2] - wd
        speed_rel = math.sqrt(vrx * vrx + vry * vry + vrz * vrz)
        if speed_rel > 0.0:
            # Altitude = -pos.z in NED (down is +z). Density sampled here so
            # drag thins with altitude (was a sea-level constant → up to
            # ~13.8× over-drag at 20 km).
            altitude_m = -pos[2]
            rho = _us_std_1976_density_kgpm3(altitude_m) * sea_level_scale
            drag_pre = 0.5 * rho * drag_coeff * ref_area_m2
            drag_mag = drag_pre * speed_rel
            drag_x = -drag_mag * vrx * inv_mass
            drag_y = -drag_mag * vry * inv_mass
            drag_z = -drag_mag * vrz * inv_mass
        else:
            drag_x = drag_y = drag_z = 0.0

        ax = drag_x
        ay = drag_y
        az = drag_z + g_down

        vel[0] += ax * dt
        vel[1] += ay * dt
        vel[2] += az * dt

        pos_z_prev = pos[2]
        pos[0] += vel[0] * dt
        pos[1] += vel[1] * dt
        pos[2] += vel[2] * dt

        t += dt
        steps += 1

        if pos_z_prev < 0.0 and pos[2] >= 0.0:
            # Linear-interpolate back to z=0 for sub-step accuracy.
            frac = -pos_z_prev / (pos[2] - pos_z_prev)
            t -= dt * (1.0 - frac)
            pos[0] -= vel[0] * dt * (1.0 - frac)
            pos[1] -= vel[1] * dt * (1.0 - frac)
            pos[2] = 0.0
            converged = True
            break

    return _SimResult(
        pos_n=pos[0], pos_e=pos[1], pos_d=pos[2],
        t=t, steps=steps, converged=converged,
    )


def _covariance_ellipse(
    north: List[float],
    east: List[float],
    k: float,
) -> Optional[ImpactEllipse]:
    """Compute a k-σ landing ellipse from MC sample points (NE plane).

    Returns None when fewer than 2 samples — covariance is undefined.
    Eigenvalues are clamped to >= 0 to swallow tiny numerical negatives
    so the schema's ``ge=0`` invariant never trips.
    """
    n = len(north)
    if n < 2:
        return None
    mean_n = sum(north) / n
    mean_e = sum(east) / n
    # Sample (Bessel-corrected) 2-D covariance: divide by (n-1).
    inv = 1.0 / (n - 1)
    cov_nn = sum((x - mean_n) ** 2 for x in north) * inv
    cov_ee = sum((y - mean_e) ** 2 for y in east) * inv
    cov_ne = sum((north[i] - mean_n) * (east[i] - mean_e)
                 for i in range(n)) * inv

    # Closed-form 2x2 symmetric eigendecomposition.
    tr = cov_nn + cov_ee
    det = cov_nn * cov_ee - cov_ne * cov_ne
    disc = max(0.0, tr * tr * 0.25 - det)
    sqrt_disc = math.sqrt(disc)
    lam_major = max(0.0, tr * 0.5 + sqrt_disc)
    lam_minor = max(0.0, tr * 0.5 - sqrt_disc)

    semi_major = k * math.sqrt(lam_major)
    semi_minor = k * math.sqrt(lam_minor)

    # Rotation: angle from +N to semi-major axis, in (-π/2, π/2].
    # When the covariance is diagonal (cov_ne ≈ 0) we fall back to 0.
    if abs(cov_ne) < 1e-12 and abs(cov_nn - cov_ee) < 1e-12:
        rotation = 0.0
    else:
        rotation = 0.5 * math.atan2(2.0 * cov_ne, cov_nn - cov_ee)

    return ImpactEllipse(
        center_north_m=mean_n,
        center_east_m=mean_e,
        semi_major_m=semi_major,
        semi_minor_m=semi_minor,
        rotation_rad=rotation,
    )


def _predict_impact_python_legacy(req: ImpactRequest) -> ImpactPrediction:
    """Pure-Python reference implementation (pre-R5.14.12).

    Preserved so the parity test can lock the C++ port against drift.
    Production code paths should call :func:`predict_impact` which
    delegates to the C++ engine.

    Forward-Euler ballistic integrator with constant-density drag in
    NED. Coordinate frame: NED (north-east-down) — ``z`` increases
    downward. Down direction is +z; altitude is ``-pos_ned.z``. The
    integrator stops when ``-pos.z <= 0`` (i.e. the projectile
    crosses ground level) or after ``max_horizon_s``.

    Drag: ``F_drag = -0.5 * ρ * Cd * A * |v| * v`` (vector form).

    When ``req.dispersion.enabled`` is true, an additional Monte-Carlo
    pass (N samples, seeded) runs with Gaussian-perturbed wind, drag
    coefficient and mass; the response's ``sigma1_ellipse`` and
    ``sigma3_ellipse`` fields are populated from the resulting covariance.
    The nominal pointwise impact is computed unconditionally so existing
    callers see no behavioural drift.
    """
    state = req.state
    pos0 = (state.pos_ned_m.x, state.pos_ned_m.y, state.pos_ned_m.z)
    vel0 = (state.vel_ned_mps.x, state.vel_ned_mps.y, state.vel_ned_mps.z)

    # ── 1. Nominal pointwise prediction (no wind, no perturbations) ───
    nom = _simulate_one(
        pos0=pos0, vel0=vel0,
        mass_kg=state.mass_kg,
        drag_coeff=req.drag_coeff,
        ref_area_m2=req.ref_area_m2,
        air_density_kgpm3=req.air_density_kgpm3,
        gravity_mps2=req.gravity_mps2,
        max_horizon_s=req.max_horizon_s,
        dt_s=req.dt_s,
        wind_ned_mps=(0.0, 0.0, 0.0),
    )

    miss = None
    if req.target_pos_ned_m is not None:
        dx = nom.pos_n - req.target_pos_ned_m.x
        dy = nom.pos_e - req.target_pos_ned_m.y
        miss = math.sqrt(dx * dx + dy * dy)

    h_range = math.sqrt(
        (nom.pos_n - pos0[0]) ** 2 + (nom.pos_e - pos0[1]) ** 2
    )

    # ── 2. Optional Monte-Carlo dispersion pass ───────────────────────
    sigma1: Optional[ImpactEllipse] = None
    sigma3: Optional[ImpactEllipse] = None
    n_converged = 0

    if req.dispersion.enabled:
        disp = req.dispersion
        rng = random.Random(disp.seed)  # seeded → deterministic
        north_samples: List[float] = []
        east_samples:  List[float] = []
        drag_sigma = req.drag_coeff * (disp.drag_coeff_sigma_pct / 100.0)
        mass_sigma = state.mass_kg  * (disp.mass_sigma_pct      / 100.0)

        for _ in range(disp.n_samples):
            wind = (
                rng.gauss(0.0, disp.wind_sigma_mps),
                rng.gauss(0.0, disp.wind_sigma_mps),
                rng.gauss(0.0, disp.wind_sigma_mps),
            )
            # Truncate at floor 0 so we never feed a non-physical input
            # into the integrator (would amplify numerical error).
            cd = max(0.0, rng.gauss(req.drag_coeff, drag_sigma))
            mk = max(1e-3, rng.gauss(state.mass_kg, mass_sigma))
            res = _simulate_one(
                pos0=pos0, vel0=vel0,
                mass_kg=mk,
                drag_coeff=cd,
                ref_area_m2=req.ref_area_m2,
                air_density_kgpm3=req.air_density_kgpm3,
                gravity_mps2=req.gravity_mps2,
                max_horizon_s=req.max_horizon_s,
                dt_s=req.dt_s,
                wind_ned_mps=wind,
            )
            # Skip non-converged samples so the ellipse only reflects
            # impacts that actually reached the ground (mirrors the
            # ``mc_runner`` convention).
            if res.converged:
                north_samples.append(res.pos_n)
                east_samples.append(res.pos_e)
                n_converged += 1

        if n_converged >= 2:
            sigma1 = _covariance_ellipse(north_samples, east_samples, k=1.0)
            sigma3 = _covariance_ellipse(north_samples, east_samples, k=3.0)

    advisory = (
        monte_carlo_sampling_advisory(
            req.dispersion.n_samples, quantity="dispersion sample")
        if req.dispersion.enabled else None
    )
    return ImpactPrediction(
        predicted_impact_pos_ned_m=Vector3(
            x=nom.pos_n, y=nom.pos_e, z=nom.pos_d,
        ),
        time_to_impact_s=nom.t,
        horizontal_range_m=h_range,
        miss_distance_m=miss,
        integration_steps=nom.steps,
        converged=nom.converged,
        sigma1_ellipse=sigma1,
        sigma3_ellipse=sigma3,
        dispersion_samples=n_converged,
        sampling_advisory=advisory,
    )


# ---------------------------------------------------------------------------
# R5.14.12 — predict_impact() shim delegating to the C++ engine.
#
# The C++ port (`jihad::estimator::ImpactPredictor`) is the single
# source of truth for the integrator + MC dispersion across the JIHAD
# 4-axis parity stack. This shim converts ImpactRequest → C++ POD,
# calls into the bound predictor, and converts ImpactPrediction back.
#
# Why a shim instead of a direct rewrite of `_predict_impact_python_legacy`?
#   * Keeps the legacy function on disk so the parity test can exercise
#     both implementations on the same fixture without dynamic dispatch.
#   * Allows a graceful fallback: if the native module fails to load
#     (e.g. a dev environment without `jihad_py.so` built yet), the
#     server keeps responding via the Python path. Production builds
#     always carry the native module, so the fallback never fires.
#
# @req SR-IMP-CPP-003
# ---------------------------------------------------------------------------
try:  # noqa: SIM105 — explicit guard so we can log + degrade gracefully.
    import m13_py as _m13_py  # noqa: F401 — accessed lazily below
    _NATIVE_ESTIMATOR_AVAILABLE = (
        hasattr(_m13_py, "estimator")
        and hasattr(_m13_py.estimator, "predict")
    )
except Exception:  # noqa: BLE001 — any import failure → degrade.  # allow-silent-except: optional native binding import guard (J-R7.7.0)
    _NATIVE_ESTIMATOR_AVAILABLE = False


def _predict_impact_cpp(req: ImpactRequest) -> ImpactPrediction:
    """Delegate to ``jihad::estimator::ImpactPredictor::predict``.

    Wire conversions are intentionally explicit so the parity test
    can pin them — no implicit Pydantic→pybind11 magic.

    @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003
    """
    import m13_py as native  # local import keeps the module load lazy
    import numpy as _np

    state = req.state
    cpp_state = native.estimator.ImpactState()
    cpp_state.pos_ned_m = _np.array(
        [state.pos_ned_m.x, state.pos_ned_m.y, state.pos_ned_m.z],
        dtype=float,
    )
    cpp_state.vel_ned_mps = _np.array(
        [state.vel_ned_mps.x, state.vel_ned_mps.y, state.vel_ned_mps.z],
        dtype=float,
    )
    cpp_state.mass_kg = float(state.mass_kg)

    cpp_cfg = native.estimator.ImpactConfig()
    cpp_cfg.drag_coeff        = float(req.drag_coeff)
    cpp_cfg.ref_area_m2       = float(req.ref_area_m2)
    cpp_cfg.air_density_kgpm3 = float(req.air_density_kgpm3)
    cpp_cfg.gravity_mps2      = float(req.gravity_mps2)
    cpp_cfg.max_horizon_s     = float(req.max_horizon_s)
    cpp_cfg.dt_s              = float(req.dt_s)

    cpp_disp = native.estimator.DispersionConfig()
    cpp_disp.enabled              = bool(req.dispersion.enabled)
    cpp_disp.n_samples            = int(req.dispersion.n_samples)
    cpp_disp.seed                 = int(req.dispersion.seed)
    cpp_disp.wind_sigma_mps       = float(req.dispersion.wind_sigma_mps)
    cpp_disp.drag_coeff_sigma_pct = float(req.dispersion.drag_coeff_sigma_pct)
    cpp_disp.mass_sigma_pct       = float(req.dispersion.mass_sigma_pct)

    target = None
    if req.target_pos_ned_m is not None:
        target = _np.array(
            [req.target_pos_ned_m.x, req.target_pos_ned_m.y,
             req.target_pos_ned_m.z],
            dtype=float,
        )

    res = native.estimator.predict(cpp_state, cpp_cfg, cpp_disp, target)

    landing = res.predicted_impact_pos_ned_m  # numpy 3-vector
    sigma1: Optional[ImpactEllipse] = None
    sigma3: Optional[ImpactEllipse] = None
    if res.sigma1_ellipse is not None:
        e = res.sigma1_ellipse
        sigma1 = ImpactEllipse(
            center_north_m=float(e.center_north_m),
            center_east_m=float(e.center_east_m),
            semi_major_m=float(e.semi_major_m),
            semi_minor_m=float(e.semi_minor_m),
            rotation_rad=float(e.rotation_rad),
        )
    if res.sigma3_ellipse is not None:
        e = res.sigma3_ellipse
        sigma3 = ImpactEllipse(
            center_north_m=float(e.center_north_m),
            center_east_m=float(e.center_east_m),
            semi_major_m=float(e.semi_major_m),
            semi_minor_m=float(e.semi_minor_m),
            rotation_rad=float(e.rotation_rad),
        )

    return ImpactPrediction(
        predicted_impact_pos_ned_m=Vector3(
            x=float(landing[0]), y=float(landing[1]), z=float(landing[2]),
        ),
        time_to_impact_s=float(res.time_to_impact_s),
        horizontal_range_m=float(res.horizontal_range_m),
        miss_distance_m=(float(res.miss_distance_m)
                         if res.miss_distance_m is not None else None),
        integration_steps=int(res.integration_steps),
        converged=bool(res.converged),
        sigma1_ellipse=sigma1,
        sigma3_ellipse=sigma3,
        dispersion_samples=int(res.dispersion_samples_converged),
        sampling_advisory=(
            monte_carlo_sampling_advisory(
                req.dispersion.n_samples, quantity="dispersion sample")
            if req.dispersion.enabled else None
        ),
    )


def predict_impact(req: ImpactRequest) -> ImpactPrediction:
    """Ballistic-with-drag impact predictor (R5.14 + R5.14.12).

    Delegates to ``jihad::estimator::ImpactPredictor::predict`` via
    pybind11 when the native module is available (production path).
    Falls back to the pure-Python legacy implementation otherwise so
    dev environments without a compiled binding still serve the
    endpoint — the only observable difference is performance.

    The parity test ``test_impact_predictor_cpp_parity.py`` locks the
    pointwise output bit-exactly (ULP ≤ 4) between the two paths and
    the MC dispersion ellipses to statistical bounds.

    @req SR-IMP-001 SR-IMP-002 SR-IMP-003 SR-IMP-CPP-003
    """
    if _NATIVE_ESTIMATOR_AVAILABLE:
        try:
            return _predict_impact_cpp(req)
        except Exception:  # noqa: BLE001 — degrade gracefully to Python.
            # Falling through to the legacy path is preferable to
            # 500-ing the endpoint. The parity test guarantees no
            # silent drift; if the C++ call ever throws in prod the
            # endpoint stays responsive and the operator just gets
            # the slower path until the next deploy.
            logger.exception("impact prediction failed")
    return _predict_impact_python_legacy(req)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/awareness", tags=["awareness"])


@router.post("/recommend", response_model=RecommendationsResponse)
def http_recommend(
    body: MissionContext,
    _: str = Depends(current_user),
) -> RecommendationsResponse:
    return RecommendationsResponse(recommendations=evaluate(body))


@router.post("/impact", response_model=ImpactPrediction)
def http_impact(
    body: ImpactRequest,
    _: str = Depends(current_user),
) -> ImpactPrediction:
    return predict_impact(body)


# ---------------------------------------------------------------------------
# WS endpoint — live recommendation stream (R5.14 / SR-AWARE-WS-001)
# ---------------------------------------------------------------------------
@router.websocket("/ws")
async def awareness_stream(ws: WebSocket) -> None:
    """Bi-directional WS stream of operator recommendations.

    Wire protocol
    -------------

      * **Auth**: bearer token in the ``?token=...`` query string.
        Browsers cannot set ``Authorization`` headers on WebSocket
        connections, so we use the same query-string pattern as
        ``/api/gcs/ws/{flight_id}``. Missing/invalid token → close
        code 4401.

      * **Client → server**: every frame must parse as a
        ``MissionContext`` (same Pydantic schema as the HTTP
        ``POST /api/awareness/recommend`` body). Malformed frames
        are answered with ``{"type": "error", ...}`` but do not
        terminate the connection — the client may correct the next
        payload and continue.

      * **Server → client**: each valid context yields one
        ``RecommendationsStreamFrame`` carrying the sorted rule list,
        the server-computed ``overall_severity`` (drop-in for
        GlanceableStatusBar), and a monotonic ``tick`` counter so
        the cockpit can drop stale frames if the network reorders.

      * **Idle behaviour**: the server does NOT push on its own
        clock — it only emits in response to a client context. This
        keeps the stream cheap during preflight (no flight telemetry
        → no frames) and avoids fan-out concerns the HTTP endpoint
        already side-steps.

    Why a WS endpoint when HTTP /recommend already works?
    -----------------------------------------------------

    HTTP polling at the cockpit's natural rate (10–20 Hz) costs an
    HTTP round-trip per tick. A WS connection eliminates the
    handshake overhead, halves the average wire latency for the
    next-frame case, and survives intermittent network jitter via
    the client-side reconnect logic in ``useAwarenessStore.ts``.
    The HTTP endpoint stays available — both surfaces share the
    same evaluator (``evaluate(ctx)``) so behaviour is identical
    between transports.

    Read-only — no audit rows, no state mutations.

    @req SR-AWARE-WS-001 SR-AWARE-WS-002
    """
    token = ws.query_params.get("token")
    if not token:
        await ws.close(code=4401)
        return
    try:
        verify_token(token)
    except HTTPException:
        await ws.close(code=4401)
        return

    await ws.accept()
    tick = 0
    try:
        # Initial frame — empty list + null severity so the cockpit
        # gets an immediate "nominal" handshake before any context.
        await ws.send_json(RecommendationsStreamFrame(
            type="recommendations",
            recommendations=[],
            overall_severity=None,
            tick=tick,
        ).model_dump())

        while True:
            payload = await ws.receive_json()
            tick += 1
            try:
                ctx = MissionContext.model_validate(payload)
            except ValidationError as exc:
                # Surface the first error to the client without
                # leaking the full Pydantic dump (keeps payload small).
                first = exc.errors()[0] if exc.errors() else {"msg": str(exc)}
                await ws.send_json({
                    "type": "error",
                    "detail": first.get("msg", "invalid context"),
                    "loc": list(first.get("loc", [])),
                    "tick": tick,
                })
                continue
            except (TypeError, ValueError) as exc:
                await ws.send_json({
                    "type": "error",
                    "detail": str(exc),
                    "tick": tick,
                })
                continue

            recs = evaluate(ctx)
            await ws.send_json(RecommendationsStreamFrame(
                type="recommendations",
                recommendations=recs,
                overall_severity=dominant_severity(recs),
                tick=tick,
            ).model_dump())
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001  # allow-silent-except: WebSocket internal-error close (code 1011) is the fail-loud signal to the client — log + close + return is the canonical Starlette WS shutdown sequence; the gate doesn't recognise `ws.close(code=1011)` as a fail-loud signal yet (J-R7.SIGNING-KEY-FAILLOUD)
        logger.exception("awareness stream tick failed")
        try:
            await ws.close(code=1011)
        except Exception:  # noqa: BLE001  # allow-silent-except: best-effort WS close during teardown (J-R7.7.0)
            pass
        return


__all__ = [
    "router",
    "MissionContext",
    "StateSnapshot",
    "EnvelopeLimits",
    "Recommendation",
    "RecommendationsResponse",
    "RecommendationsStreamFrame",
    "ImpactRequest",
    "ImpactPrediction",
    "ImpactEllipse",
    "DispersionInputs",
    "Vector3",
    "DEFAULT_RULES",
    "evaluate",
    "dominant_severity",
    "predict_impact",
]
