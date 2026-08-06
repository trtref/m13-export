"""Design a three-loop autopilot from a rocket's own aerodynamics.

J-R7.CH7.15 — "design from aero". Builds each airframe's linearised
short-period transfer function from its CATALOG aero tables + a per-airframe
representative flight condition, then synthesises the three-loop gains
(``K_a, K_q, K_d``) by pole placement and the per-axis moment saturation from
the physical control authority. The result fills the Page 3.4 three-loop knobs
with values DESIGNED for that specific missile (Jackson §VII), turning the
manual knobs (J-R7.CH7.14) into a correct per-airframe default.

Generic across the fleet (Rule #23): the gains scale with each airframe's own
derivatives (Cm_α, Cm_q, Cm_δ, CN_α, Iyy, q̄); the design TARGETS (inner
damping ζ, loop gain) are universal engineering choices, not per-missile
constants. Qabthah1 is merely the first validated proof — the same code
designs a 12.7 kg tail ATGM and a 576 kg Mach-3.4 canard from their tables.

Honesty (Rule #36 / #34): every returned gain traces to a derivation step;
nothing is fabricated. The short-period model is a single-point linearisation
(an APPROXIMATION) — the authoritative check is the full 6-DOF intercept,
which the acceptance test exercises. Statically unstable / marginal airframes
(Rule #18) are FLAGGED, since a classical three-loop may not stabilise them
(LQR / INDI recommended instead).

@req SR-CTL-DESIGN-AERO-001
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml
from m13_py.csv_table import read_csv_path
from m13_py.aero_static_stability import (
    origin_slope_per_rad as _origin_slope_per_rad,
    row_at_mach as _row_at_mach,
    static_alpha_slope_per_rad as _static_alpha_slope_per_rad,
)

from . import atmosphere_lookup, gnc_factories, presets
from . import rockets as _rockets_mod
from .presets import (
    _load_aero_coeffs_csv,
    _load_fin_deflection_coeffs_csv,
    _read_aero_block,
    get_preset,
)

try:  # pybind module (real bindings in prod; absent only in pure-doc CI)
    import m13_py  # type: ignore
except ImportError:  # pragma: no cover - optional pybind import; bindings present in test env (Rule #13 narrow)
    m13_py = None  # type: ignore

logger = logging.getLogger(__name__)


# ── design constants ────────────────────────────────────────────────────────
# Universal design targets (airframe-independent — Jackson §VII engineering
# choices). They produce intercept-grade gains for every validated airframe;
# the per-airframe SCALING comes entirely from the aero derivatives.
_DEFAULT_ZETA_INNER = 0.6     # inner (rate) loop damping ratio
_DEFAULT_LOOP_GAIN = 2.0      # outer accel-loop DC gain (rad-rate authority)
_DEFAULT_SPLIT_RATIO = 2.0    # K_q / K_d split (more forward gain than damper)
_DEFAULT_DELTA_MAX_DEG = 20.0  # mechanical fin deflection limit
_ROLL_DAMP_TAU_S = 0.5        # target roll-rate decay time constant

# ── PID-cascade design targets (J-R-CTRL-1-WIRE-pid-cascade) ────────────────
# Universal, airframe-independent cascade-design choices (Stevens & Lewis,
# "Aircraft Control and Simulation" §; Blakelock, "Automatic Control of
# Aircraft and Missiles" §; Franklin-Powell-Emami-Naeini §7.4). The inner
# rate loop is placed a fixed factor above the airframe short-period frequency
# so it stays well-separated across the whole Mach×altitude envelope; the outer
# attitude loop is a fixed factor below the rate loop (classical cascade
# bandwidth separation). The per-airframe SCALING comes entirely from the aero
# derivatives + inertias — these targets do not change per missile (Rule #23).
_DEFAULT_PID_ZETA_RATE = 0.7        # inner rate-loop closed-loop damping ratio
_DEFAULT_PID_RATE_BW_FACTOR = 3.0   # ω_rate = factor · ω_airframe (rate-loop bw)
_DEFAULT_PID_RATE_BW_MIN = 8.0      # rad/s — floor so low-q anchors stay snappy
_DEFAULT_PID_RATE_BW_MAX = 80.0     # rad/s — ceiling vs. actuator/sensor lag
_DEFAULT_PID_LOOP_SEPARATION = 4.0  # ω_rate / ω_attitude (cascade separation)
_DEFAULT_PID_INTEGRAL_SEPARATION = 6.0  # ω_rate / integral-zero (SS without lag)

# ── PID-cascade PHYSICAL envelope caps (J-GAINS-PHYS, 2026-07-03) ───────────
# Rule #18/#37: the designer must obey the SAME physical constraints the
# runtime enforces, or the schedule is incoherent by construction. Founding
# incident: Qabthah1's designed table carried Kp_rate 47.6–130.4 N·m/(rad/s)
# against a runtime moment clamp of 5 N·m and a rate-loop bandwidth ceiling
# (80 rad/s) TWICE the catalog's own servo pole (1/0.025 s = 40 rad/s) —
# guaranteed permanent saturation + integral windup → pitch/yaw limit cycle
# (±33 rad/s) and a crash at t≈9 s, while the flight-verified static gains
# (kp=0.3, ki=0.05, k_att=4.0) that respect these budgets HIT. The caps below
# are derived per-airframe from the catalog SSOT (fin_servo_model +
# control_tuning), never declared.
_DEFAULT_PID_SERVO_BW_MARGIN = 3.0   # rate-loop bw ≤ servo pole / margin
_DEFAULT_PID_MOMENT_BUDGET_FRAC = 0.3  # |Kp·ω_cmd_max| ≤ frac · moment_max
_DEFAULT_PID_ATT_CMD_FRAC = 0.8      # K_att ≤ frac · ω_cmd_max (rad/s per rad)


@dataclass(frozen=True)
class AirframeModel:
    """Linearised short-period airframe at the design flight condition.

    All derivatives are SI per-radian. ``classification`` / ``response_type``
    mirror Rule #18 (static-margin sign + fin location → minimum / non-minimum
    phase). Every field is computed from the rocket's own tables.
    """
    preset_id: str
    # flight condition (per-airframe, sampled from a nominal boost-coast)
    velocity_mps: float
    altitude_m: float
    mach: float
    q_bar_pa: float
    # geometry / mass
    s_ref_m2: float
    d_ref_m: float
    mass_kg: float
    iyy_kgm2: float
    ixx_kgm2: float
    # aero coefficients at the design Mach (per rad)
    cm_alpha_per_rad: float
    cn_alpha_per_rad: float
    cm_delta_per_rad: float
    cn_delta_per_rad: float
    cm_q_per_rad: float
    # short-period derivatives (SI)
    m_alpha: float   # 1/s² — static stiffness (−ve stable)
    m_q: float       # 1/s  — pitch damping (−ve)
    m_delta: float   # 1/s² per rad fin — control power
    l_alpha: float   # m/s² per rad — normal-force slope
    z_alpha: float   # 1/s  — AoA kinematic damping (−ve)
    z_delta: float   # m/s² per rad fin — fin normal force
    omega_af_rad_s: float  # airframe pitch natural frequency
    classification: str    # "stable" | "marginal" | "unstable"
    response_type: str     # "minimum_phase" | "non_minimum_phase"


@dataclass(frozen=True)
class ThreeLoopDesign:
    """Synthesised three-loop gains + provenance for one airframe."""
    preset_id: str
    k_a: float
    k_q: float
    k_d: float
    k_roll: float
    moment_max: tuple[float, float, float]  # [roll, pitch, yaw] N·m
    # design targets used
    zeta_inner: float
    loop_gain: float
    delta_max_deg: float
    # provenance (so the operator/UI can see WHERE the numbers came from)
    airframe: AirframeModel
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PidCascadeDesign:
    """Synthesised PID-cascade gains + provenance for one airframe.

    The 12 gains map 1:1 to the C++ ``PidCascadeGainSet`` the runtime
    scheduler interpolates: 9 inner rate-loop PID gains (Kp/Ki/Kd per axis,
    in the moment / N·m domain) + 3 outer attitude-loop proportional gains
    (rad/s per rad). pitch≡yaw by cruciform symmetry; roll is sized from Ixx
    and the roll-rate decay time constant.
    """
    preset_id: str
    # inner rate-loop PID (N·m domain) — pitch, yaw, roll
    kp_rate_pitch: float
    ki_rate_pitch: float
    kd_rate_pitch: float
    kp_rate_yaw: float
    ki_rate_yaw: float
    kd_rate_yaw: float
    kp_rate_roll: float
    ki_rate_roll: float
    kd_rate_roll: float
    # outer attitude-loop P (rad/s per rad) — pitch, yaw, roll
    k_att_pitch: float
    k_att_yaw: float
    k_att_roll: float
    # design targets used
    zeta_rate: float
    rate_bw_radps: float
    loop_separation: float
    # provenance (so the operator/UI can see WHERE the numbers came from)
    airframe: AirframeModel
    warnings: list[str] = field(default_factory=list)


# ── catalog / table access (reuse the canonical loaders — Rule #23) ──────────
def _catalog_yaml_path(preset_id: str) -> Path:
    """Resolve the catalog manifest path for a preset id.

    Catalog discovery walks every rocket directory and parses inline-stage
    metadata.  This helper sits in the per-run stability-margin hot path, so
    calling the uncached discovery function here made every flight point
    rescan the complete catalog.  Reuse the catalog module's authoritative
    cache; ``rockets._invalidate_cache()`` remains the single invalidation
    seam for tests and catalog refreshes.
    """
    catalog = _rockets_mod._catalog()
    entry = catalog.get(preset_id)
    if entry is None:
        raise KeyError(
            f"unknown preset '{preset_id}' (not in the rocket_models catalog)"
        )
    return Path(entry.booster.yaml_path)


def _nearest_mach_index(mach_axis: list[float], mach: float) -> int:
    return min(range(len(mach_axis)), key=lambda i: abs(mach_axis[i] - mach))


def _load_cm_q_at_mach(csv_path: Path, mach: float) -> float:
    """Read the pitch-damping coefficient Cm_q at the nearest Mach, low alpha,
    from a ``damping_coeffs.csv`` (``Mach,alpha_deg,Cmq,Cnq,Clp``). Returns 0.0
    when the table is absent/malformed (damping is a small correction; a
    missing table degrades gracefully to the un-damped airframe).
    """
    if not csv_path.is_file():
        return 0.0
    rows: list[tuple[float, float, float]] = []
    table = read_csv_path(csv_path)
    header = [h.strip().lower() for h in table.header.cells]
    try:
        i_mach = header.index("mach")
        i_alpha = header.index("alpha_deg")
        i_cmq = header.index("cmq")
    except ValueError:
        return 0.0
    for record in table.rows:
        parts = record.cells
        if len(parts) <= max(i_mach, i_alpha, i_cmq):
            continue
        try:
            rows.append((float(parts[i_mach]), float(parts[i_alpha]),
                         float(parts[i_cmq])))
        except ValueError:
            continue
    if not rows:
        return 0.0
    machs = sorted({m for (m, _a, _c) in rows})
    m_sel = min(machs, key=lambda v: abs(v - mach))
    at_mach = [(a, c) for (m, a, c) in rows if abs(m - m_sel) < 1e-9]
    a_low, cmq = min(at_mach, key=lambda ac: abs(ac[0]))
    return cmq


def _sample_flight_condition(preset_id: str) -> tuple[float, float]:
    """Representative (velocity, altitude) during the guidance-active coast.

    Runs a short nominal ballistic flight (no target, passthrough control) and
    returns the median post-boost speed + its altitude. Deterministic (Rule
    #20) — no RNG, fixed dt. This is why the design adapts to a Mach-0.3 ATGM
    and a Mach-3 SAM alike: each is designed at ITS own dynamic pressure.
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    # Lazy import avoids a circular import (app → controls_design → app).
    from .app import _initial_state_from_request  # noqa: PLC0415
    from .schemas import RunRequest  # noqa: PLC0415

    dur = 40.0
    sim = presets.build_simulator(preset_id, dt=0.02, duration=dur)
    # Controller synthesis samples a local design plant; it does not need a
    # geodetic origin. The system runtime default is ECEF, which requires
    # launch latitude/longitude and made every catalog airframe extraction
    # without an authored site fail into generic/Identity fallback. Pin this
    # intentionally local design-only rollout to flat NED.
    req = RunRequest(
        preset=preset_id,
        dt=0.02,
        duration=dur,
        integration_frame="flat_ned",
    )
    pos, vel, quat, omega = _initial_state_from_request(req)
    sim.initialize(pos, vel, quat, omega)
    nav, guid, ap, alloc = gnc_factories.build_chain_for_request(
        "truth", "passthrough", "passthrough", "ballistic-passthrough", dt=0.02
    )
    # Dummy far target — passthrough guidance ignores it; the runner just
    # needs a TargetState. build_target_state is duck-typed (Rule #23).
    from types import SimpleNamespace  # noqa: PLC0415
    target = gnc_factories.build_target_state(
        SimpleNamespace(position_ned=[1.0, 0.0, -1.0e5],
                        velocity_ned=[0.0, 0.0, 0.0], moving=False)
    )
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guid, autopilot=ap,
        allocator=alloc, target=target,
    )
    samples: list[tuple[float, float]] = []
    n = int(dur / 0.02)
    for _ in range(n):
        cont = runner.step()
        st = runner.last_nav
        v = math.sqrt(sum(c * c for c in st.vel_ned))
        alt = -st.pos_ned[2]
        samples.append((v, alt))
        if not cont:
            break
    if not samples:
        raise RuntimeError(f"nominal flight for '{preset_id}' produced no states")
    # Design point = the ENERGY-RICH ascent-coast (the homing phase): the
    # window from burnout (speed peak) to apogee. The median over the whole
    # flight is too low (the long descent drags it down → q̄ 7× under-estimated
    # → weak gains). Take the median speed in [burnout, apogee] — where most
    # homing manoeuvres happen and the most control authority is available.
    i_burnout = max(range(len(samples)), key=lambda i: samples[i][0])
    i_apogee = max(range(len(samples)), key=lambda i: samples[i][1])
    lo, hi = i_burnout, i_apogee
    if hi - lo < 3:  # degenerate (no clear coast) — fall back to top-third speeds
        lo, hi = 0, len(samples)
    window = samples[lo:hi] or samples
    window_sorted = sorted(window, key=lambda sv: sv[0])
    return window_sorted[len(window_sorted) // 2]


@functools.lru_cache(maxsize=64)
def _resolve_atmosphere_profile(preset_id: str) -> str:
    """Atmosphere profile a design uses for its q̄/Mach (Rule #108).

    Prefers the rocket's own ``mission_envelope.atmosphere_profile_id`` so the
    design-point density + speed-of-sound come from the SAME climatology the
    vehicle flies at runtime; falls back to the densified US-Standard-1976
    ``isa_standard`` table (``atmosphere_lookup.DEFAULT_PROFILE_ID``) when the
    catalog declares none. Reads the TOP-LEVEL composite YAML — the
    rocket-level ``mission_envelope`` lives there, while the per-stage YAMLs
    (``entry.booster.yaml_path`` for a multi-stage vehicle) carry only stage
    physics — so a multi-stage rocket resolves the same profile the run path
    does. Cached per preset — the profile is static catalog metadata (Rule #20
    determinism).
    """
    try:
        entry = _rockets_mod._catalog().get(preset_id)
        if entry is None:
            return atmosphere_lookup.DEFAULT_PROFILE_ID
        rocket_dir = getattr(entry, "rocket_dir", None)
        top_yaml = (
            Path(rocket_dir) / "rocket_properties.yaml" if rocket_dir else None
        )
        if top_yaml is None or not top_yaml.is_file():
            top_yaml = Path(entry.booster.yaml_path)
        with top_yaml.open("r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
    except (KeyError, OSError, yaml.YAMLError, AttributeError):
        return atmosphere_lookup.DEFAULT_PROFILE_ID
    env = doc.get("mission_envelope")
    if isinstance(env, dict):
        profile_id = env.get("atmosphere_profile_id")
        if isinstance(profile_id, str) and profile_id.strip():
            return profile_id.strip()
    return atmosphere_lookup.DEFAULT_PROFILE_ID


# ── airframe extraction ─────────────────────────────────────────────────────
def extract_airframe(preset_id: str) -> AirframeModel:
    """Build the linearised short-period model for a preset from its tables."""
    preset = get_preset(preset_id)
    s_ref = float(preset.S_ref)
    d_ref = float(preset.D_body)
    iyy = float(preset.inertia_full[1])
    ixx = float(preset.inertia_full[0])
    mass = float(preset.mass_dry + preset.mass_propellant)
    if iyy <= 0.0 or mass <= 0.0 or s_ref <= 0.0 or d_ref <= 0.0:
        raise ValueError(
            f"'{preset_id}': non-physical geometry/mass "
            f"(S={s_ref}, d={d_ref}, Iyy={iyy}, m={mass})"
        )

    velocity, altitude = _sample_flight_condition(preset_id)
    if velocity < 1.0:
        raise ValueError(
            f"'{preset_id}': nominal flight speed {velocity:.1f} m/s too low to "
            "design a meaningful autopilot (does the rocket fly?)"
        )
    profile_id = _resolve_atmosphere_profile(preset_id)
    mach = atmosphere_lookup.mach(velocity, altitude, profile_id)
    q_bar = atmosphere_lookup.q_bar(altitude, velocity, profile_id)

    yaml_path = _catalog_yaml_path(preset_id)
    block = _read_aero_block(yaml_path)
    if not block:
        raise ValueError(f"'{preset_id}': no v2 aero block in {yaml_path}")
    base = yaml_path.parent

    # body aero (Cm_α, CN_α)
    aero = _load_aero_coeffs_csv((base / block["aero_coeffs_csv"]).resolve())
    n_alpha = len(aero.alpha_axis)
    im = _nearest_mach_index(aero.mach_axis, mach)
    cm_alpha = _static_alpha_slope_per_rad(
        aero.alpha_axis, _row_at_mach(aero.cm, n_alpha, im))
    cn_alpha = _static_alpha_slope_per_rad(
        aero.alpha_axis, _row_at_mach(aero.cn, n_alpha, im))

    # fin control (Cm_δ, CN_δ)
    fin = _load_fin_deflection_coeffs_csv(
        (base / block["fin_deflection_csv"]).resolve())
    n_delta = len(fin.delta_axis_deg)
    imf = _nearest_mach_index(fin.mach_axis, mach)
    cm_delta = _origin_slope_per_rad(
        fin.delta_axis_deg, _row_at_mach(fin.cmd, n_delta, imf))
    cn_delta = _origin_slope_per_rad(
        fin.delta_axis_deg, _row_at_mach(fin.cnd, n_delta, imf))

    # pitch damping (Cm_q) — parse the damping CSV directly (small correction;
    # degrades to 0 if absent, leaving the un-damped airframe).
    cm_q = 0.0
    damp_name = block.get("damping_coeffs_csv")
    if damp_name:
        cm_q = _load_cm_q_at_mach((base / damp_name).resolve(), mach)

    # short-period derivatives
    m_alpha = q_bar * s_ref * d_ref * cm_alpha / iyy
    m_q = q_bar * s_ref * d_ref * d_ref * cm_q / (2.0 * velocity * iyy)
    m_delta = q_bar * s_ref * d_ref * cm_delta / iyy
    l_alpha = q_bar * s_ref * cn_alpha / mass
    z_alpha = -l_alpha / velocity
    z_delta = q_bar * s_ref * cn_delta / mass
    omega_af = math.sqrt(abs(m_alpha))

    # Rule #18 classification
    if cm_alpha < -0.05:
        classification = "stable"
    elif cm_alpha > 0.05:
        classification = "unstable"
    else:
        classification = "marginal"
    response_type = (
        "non_minimum_phase" if cm_delta < 0.0 else "minimum_phase"
    )

    return AirframeModel(
        preset_id=preset_id,
        velocity_mps=velocity, altitude_m=altitude, mach=mach, q_bar_pa=q_bar,
        s_ref_m2=s_ref, d_ref_m=d_ref, mass_kg=mass, iyy_kgm2=iyy, ixx_kgm2=ixx,
        cm_alpha_per_rad=cm_alpha, cn_alpha_per_rad=cn_alpha,
        cm_delta_per_rad=cm_delta, cn_delta_per_rad=cn_delta,
        cm_q_per_rad=cm_q,
        m_alpha=m_alpha, m_q=m_q, m_delta=m_delta, l_alpha=l_alpha,
        z_alpha=z_alpha, z_delta=z_delta, omega_af_rad_s=omega_af,
        classification=classification, response_type=response_type,
    )


# ── attitude design-from-aero (J-R7.CH7.16/.17 — layer 2 of the attitude-
#    controller interception fix; shared by LQR / linear-MPC / H∞) ──────────
def _attitude_state_space(af: AirframeModel, dt: float,
                          include_aero_stiffness: bool):
    """Discrete-time 6-state ``x = [δθ ; ω]`` attitude plant from the airframe.

    Shared by ``design_lqr`` / ``design_linear_mpc`` / ``design_hinf`` (Rule
    #23). Real inertia in B (so DARE/LQG see each airframe's true control
    power), aero pitch/yaw damping ``M_q`` in A, a stabilising roll-rate decay,
    and OPTIONALLY the aero static stiffness ``M_α`` (off by default — the α≈δθ
    approximation is invalid; see ``design_lqr``). Euler discretisation matches
    the make_default convention (A = I + dt·Ac, B = dt·Bc).
    """
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)
    ixx = af.ixx_kgm2
    iyy = af.iyy_kgm2
    izz = iyy  # symmetric airframe (pitch ≡ yaw)
    if ixx <= 0.0 or iyy <= 0.0:
        raise ValueError(
            f"'{af.preset_id}': non-physical inertia (Ixx={ixx}, Iyy={iyy})")
    ac = np.zeros((6, 6))
    bc = np.zeros((6, 3))
    ac[0:3, 3:6] = np.eye(3)             # δθ̇ = ω (kinematics)
    ac[3, 3] = -1.0 / _ROLL_DAMP_TAU_S   # roll rate decay (no static stiffness)
    ac[4, 4] = af.m_q                    # pitch aero damping (M_q < 0)
    ac[5, 5] = af.m_q                    # yaw aero damping (symmetric)
    if include_aero_stiffness:
        ac[4, 1] = af.m_alpha           # pitch aero stiffness (M_α < 0 stable)
        ac[5, 2] = af.m_alpha           # yaw aero stiffness
    bc[3, 0] = 1.0 / ixx                # real control authority (roll)
    bc[4, 1] = 1.0 / iyy                # real control authority (pitch)
    bc[5, 2] = 1.0 / izz                # real control authority (yaw)
    return np.eye(6) + dt * ac, dt * bc


def _moment_authority(af: AirframeModel, delta_max_deg: float):
    """Per-axis moment saturation (roll, pitch≡yaw) N·m from the physical fin
    control authority ``q̄·S·d·|Cm_δ|·δ_max`` — the SAME value three-loop uses.
    The generic ``moment_max{0.5,5,5}`` default capped every attitude controller
    far below this (~48 N·m for Qabthah1) → they saturated and could not steer.
    """
    pitch_mm = (af.q_bar_pa * af.s_ref_m2 * af.d_ref_m
                * abs(af.cm_delta_per_rad) * math.radians(delta_max_deg))
    if pitch_mm <= 0.0:
        raise ValueError(
            f"'{af.preset_id}': zero control authority (Cm_δ≈0) — fins produce "
            "no moment; cannot design an attitude controller.")
    return max(0.3 * pitch_mm, 1.0), pitch_mm


def design_lqr(
    preset_id: str,
    *,
    dt: float = 0.01,
    q_attitude: float = 2.0,
    q_rate: float = 0.1,
    r_scale: float = 0.1,
    include_aero_stiffness: bool = False,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
):
    """Synthesise an LQR attitude regulator from a preset's OWN dynamics.

    The stock ``LqrControllerParams::make_default`` builds the gains from a
    GENERIC unit-inertia double integrator (``ω̇ = u``), so DARE's "optimal" K
    is optimal for the WRONG plant — it ignores Qabthah1's real inertia tensor
    and aero, which is why raising Q only amplified the model-vs-plant mismatch
    (J-R7.SLICE-QABTHAH1.5). This rebuilds the 6-state model ``x = [δθ ; ω]``
    from the airframe (Rule #23 — reuse ``extract_airframe``):

      * control authority from the REAL inertia: ``ω̇ += u / I`` (so DARE sees
        each airframe's true control power — make_default assumed I = 1; matters
        most for heavy airframes where I ≫ 1).
      * aero pitch/yaw damping ``ω̇ += M_q·ω`` (M_q < 0, real + unambiguous).
      * the REGULATOR→TRACKER weighting (J-R7.CH7.16): a LOW rate penalty
        (``q_rate=0.1`` ≪ ``q_attitude=2``). The stock default penalised the body
        rate as heavily as the attitude error, so the regulator FOUGHT the very
        rotation needed to follow a moving (PN) command → it lagged and missed
        (Qabthah1 34 m). Down-weighting ω turns the regulator into a tracker that
        rotates freely to null the attitude error → it follows the command
        (Qabthah1 8 m HIT). The physical moment authority
        ``M_max = q̄·S·d·|Cm_δ|·δ_max`` (same as three-loop) sets the saturation.
      * roll: a stabilising rate decay (no static roll stiffness).

    NOT modelled: aero static stiffness ``M_α·δθ`` (``include_aero_stiffness``
    defaults False). The α≈δθ approximation is INVALID — the aero restoring
    moment acts on the angle of attack (toward the velocity vector), NOT toward
    the COMMANDED attitude — so feeding M_α into the design model mis-tunes the
    gains (empirically 8 m → 78 m). Kept as an opt-in for ablation only.

    DARE then yields K MATCHED to the real plant. Returns
    ``(LqrControllerParams, AirframeModel)``; the ``LqrController`` ctor runs
    DARE. Raises (Rule #13) on a non-physical airframe — no silent generic K.

    @req SR-CTL-DESIGN-AERO-001 SR-CTL-LQR-001 Rule #18 Rule #23
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)

    if not (0.01 <= q_attitude <= 1.0e4):
        raise ValueError(f"q_attitude {q_attitude} out of (0.01, 1e4]")
    if not (0.01 <= q_rate <= 1.0e4):
        raise ValueError(f"q_rate {q_rate} out of (0.01, 1e4]")
    if not (1.0e-4 <= r_scale <= 1.0e3):
        raise ValueError(f"r_scale {r_scale} out of (1e-4, 1e3]")

    af = extract_airframe(preset_id)
    Ad, Bd = _attitude_state_space(af, dt, include_aero_stiffness)
    roll_mm, pitch_mm = _moment_authority(af, delta_max_deg)

    # Q/R weights — the REGULATOR→TRACKER fix: q_rate (0.1) ≪ q_attitude (2) so
    # the body rate is only lightly penalised and the controller rotates freely
    # to follow the moving PN command instead of regulating ω→0 (which made the
    # stock weights, q_rate==q_attitude, fight their own rotation → 34 m miss).
    # Aggressive Bryson weights are the opposite error (gains ~30× too high →
    # over-control, 74 m): this ratio is the sweet spot (Qabthah1 8 m hit).
    Q = np.diag([q_attitude, q_attitude, q_attitude, q_rate, q_rate, q_rate])
    R = r_scale * np.eye(3)

    p = m13_py.gnc.LqrControllerParams()
    p.A = Ad
    p.B = Bd
    p.Q = Q
    p.R = R
    p.moment_max = [roll_mm, pitch_mm, pitch_mm]
    return p, af


def design_linear_mpc(
    preset_id: str,
    *,
    dt: float = 0.01,
    q_attitude: float = 2.0,
    q_rate: float = 0.1,
    r_scale: float = 0.1,
    horizon: int = 10,
    include_aero_stiffness: bool = False,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
):
    """Constrained linear-MPC via design-from-aero (J-R7.CH7.17).

    Linear-MPC shares LQR's exact 6-state ``[δθ;ω]`` model + cost, so it reuses
    the same airframe-matched ``(A,B)`` and the regulator→tracker ``Q/R`` (Rule
    #23). The terminal cost ``Q_terminal`` is set to ``Q`` (a valid PSD terminal;
    the C++ default falls back to Q when left zero). ``moment_max`` is the real
    fin authority — the generic ``{0.5,5,5}`` cap saturated the QP box bounds far
    below Qabthah1's ~48 N·m, so the MPC could not steer. Returns
    ``(LinearMpcParams, AirframeModel)``. Raises (Rule #13) on a non-designable
    airframe — no silent generic fallback here (the factory handles recovery).
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)
    if horizon < 1:
        raise ValueError(f"horizon {horizon} must be ≥ 1")
    af = extract_airframe(preset_id)
    Ad, Bd = _attitude_state_space(af, dt, include_aero_stiffness)
    roll_mm, pitch_mm = _moment_authority(af, delta_max_deg)
    Q = np.diag([q_attitude, q_attitude, q_attitude, q_rate, q_rate, q_rate])
    R = r_scale * np.eye(3)
    p = m13_py.gnc.LinearMpcParams()
    p.A = Ad
    p.B = Bd
    p.Q = Q
    p.R = R
    p.Q_terminal = Q
    p.horizon = int(horizon)
    p.moment_max = [roll_mm, pitch_mm, pitch_mm]
    return p, af


def design_hinf(
    preset_id: str,
    *,
    dt: float = 0.01,
    q_attitude: float = 2.0,
    q_rate: float = 0.1,
    r_scale: float = 0.05,
    rho: float = 100.0,
    include_aero_stiffness: bool = False,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
):
    """Mixed-sensitivity H∞ (LQG/LTR) via design-from-aero (J-R7.CH7.17).

    Re-runs the SAME Doyle-Stein LQG/LTR synthesis ``make_lqg_default`` uses
    (`jihad::design::design_lqg_ltr`, exposed to Python), but on the airframe-
    matched plant ``(A,B)`` with the regulator→tracker ``Q_lqr/R_lqr`` instead of
    the unit-inertia plant + balanced weights. The synthesised
    ``(A_K,B_K,C_K,D_K)`` LTI controller is therefore matched to the real
    dynamics, and ``moment_max`` is the real fin authority. Returns
    ``(HInfControllerParams, AirframeModel)``.
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)
    af = extract_airframe(preset_id)
    Ad, Bd = _attitude_state_space(af, dt, include_aero_stiffness)
    roll_mm, pitch_mm = _moment_authority(af, delta_max_deg)
    C = np.eye(6)
    spec = m13_py.design.LtrSpec()
    spec.A = Ad
    spec.B = Bd
    spec.C = C
    spec.Q_lqr = np.diag(
        [q_attitude, q_attitude, q_attitude, q_rate, q_rate, q_rate])
    spec.R_lqr = r_scale * np.eye(3)
    spec.Q_w = 0.01 * np.eye(6)   # process-noise intensity (same as make_lqg)
    spec.R_v = 0.1 * np.eye(6)    # measurement-noise intensity
    spec.rho = float(rho)
    res = m13_py.design.design_lqg_ltr(spec)
    K = np.asarray(res.K)
    L = np.asarray(res.L)
    p = m13_py.gnc.HInfControllerParams()
    p.A_K = Ad - Bd @ K - L @ C
    p.B_K = L
    p.C_K = -K
    p.D_K = np.zeros((3, 6))
    p.moment_max = [roll_mm, pitch_mm, pitch_mm]
    return p, af


def design_smc(
    preset_id: str,
    *,
    dt: float = 0.01,
    lambda_surface: float = 5.0,
    k_frac: float = 0.6,
    eta_frac: float = 0.4,
    phi: float = 1.0,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
):
    """Boundary-layer sliding-mode inner loop via design-from-aero
    (J-R7.CH7.17 + J-R7.CH7.SMC-REW 2026-07).

    The C++ law realises the *equivalent control on the nominal plant*
    ω̇ = v with v = −Λ·ω − K·sat(s/Φ) − η·s, then emits the body moment
    M_body = J·v + ω×(J·ω) so the runner's Euler-equation integrator
    (ω̇ = J⁻¹·(M − ω×J·ω)) recovers ω̇ = v on the real plant — Slotine-Li
    §7.5 / Sanner-Slotine 1992. The gains K, η are sized in **rad/s² per
    unit s** (the law's natural rate-space surface), INDEPENDENT of the
    inertia tensor; the design-from-aero authority (``_moment_authority``)
    enters through ``moment_max`` (the per-axis saturation) AND through
    the per-axis inertia the controller multiplies v by.

    Pre-rewire (J-R7.CH7.17) the law was ``u = −Λ·ω − K·sat(s/Φ) − η·s``
    in raw rate space, with K and η sized as fractions of the fin
    *moment* authority N·m — but the controller then fed that to the
    runner as if it were a body moment on a unit-inertia plant. On a small-
    Ixx airframe (Qabthah1 Ixx=0.039) the roll authority ≫ the pitch
    authority, so the bang-bang reaching over-drove the roll axis and
    coupled into yaw (rule-13 divergence: 323 m boresight, 1213 m cross).
    The new law emits M_body = J·v + ω×J·ω so the SAME K, η produce the
    same per-axis rate command regardless of inertia (Qabthah1's small Ixx
    no longer inflates the roll command). Verified boresight+cross
    intercept < 10 m at the 1500 m geometry (see
    test_smc_attitude_airframe_intercept).

    PARTIAL → CLOSED (2026-07): the pre-rewire MOCK_DEBT
    ``smc-nonlinear-law-airframe-mismatch``'s "needs a C++ law rework" is
    satisfied by this equivalent-control reformulation. Returns
    ``(SlidingModeControllerParams, AirframeModel)``.
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)
    if not (0.5 <= lambda_surface <= 100.0):
        raise ValueError(f"lambda_surface {lambda_surface} out of (0.5, 100]")
    if not (0.01 <= k_frac <= 5.0):
        raise ValueError(f"k_frac {k_frac} out of (0.01, 5]")
    af = extract_airframe(preset_id)
    roll_mm, pitch_mm = _moment_authority(af, delta_max_deg)
    p = m13_py.gnc.SlidingModeControllerParams()
    # J-R7.CH7.SMC-REW — body inertia tensor so M_body = J·v + ω×J·ω.
    # Symmetric body (pitch ≡ yaw); the constructor's LDLT guard enforces
    # J ≻ 0.
    p.J = np.diag([af.ixx_kgm2, af.iyy_kgm2, af.iyy_kgm2])
    # Sliding-manifold slope Λ (rad/s per rad of attitude error) — airframe-
    # independent, set from the operator's lambda_surface knob. The on-
    # surface attitude time constant is 1/Λ.
    p.Lambda = lambda_surface * np.eye(3)
    # Robust + reaching gains in rad/s² (universal SMC natural units, NOT
    # scaled by the fin authority): the desired body angular acceleration
    # v = −Λ·ω − K·sat(s/Φ) − η·s must be large enough to dominate the
    # sliding-surface drift |Λ·ω| ≈ Λ·ω̇_typ·(1/Λ) = ω̇_typ on the surface,
    # but not so large it chatter-saturates the fin moment authority at
    # every command step. k_frac scales the LINEAR reach gain below Λ·ω
    # (typical text-book choice: K ∈ [1, 5] rad/s², eta ∈ [1, 10] rad/s²);
    # eta_frac scales the LINEAR part of the reaching law.
    # The fin authority enters ONLY through moment_max — the controller
    # multiplies v by J so the resulting body moment scales correctly with
    # the airframe's inertia.
    p.K = [k_frac * lambda_surface, k_frac * lambda_surface,
           k_frac * lambda_surface]
    p.eta = eta_frac * lambda_surface
    p.Phi = [phi, phi, phi]
    p.moment_max = [roll_mm, pitch_mm, pitch_mm]
    return p, af


# ── gain synthesis (pole placement, Jackson §VII) ───────────────────────────
def design_three_loop(
    preset_id: str,
    *,
    zeta_inner: float = _DEFAULT_ZETA_INNER,
    loop_gain: float = _DEFAULT_LOOP_GAIN,
    split_ratio: float = _DEFAULT_SPLIT_RATIO,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> ThreeLoopDesign:
    """Synthesise three-loop gains for a preset from its aerodynamics.

    Pole-placement on the short-period (α, q) model:
      * ``ω_AF = √|M_α|`` — airframe pitch natural frequency from static
        stiffness.
      * ``k_s = K_q+K_d`` (per inertia) set so the inner-loop damping = ζ:
        ``2ζω_AF = −Z_α − M_q + k_s`` ⇒ ``k_s = 2ζω_AF + Z_α + M_q``.
      * split ``k_s`` into ``K_q : K_d = split : 1`` (forward gain vs damper).
      * ``K_a`` set so the outer accel-loop DC gain = ``loop_gain``:
        ``K_a = loop_gain / G_inner_dc`` where ``G_inner_dc`` is the inner
        loop's a_z-per-q_cmd computed from the same derivatives.
      * ``moment_max = q̄·S·d·|Cm_δ|·δ_max`` — the physical control authority.

    All knobs scale with the airframe; ``zeta_inner`` / ``loop_gain`` are
    universal targets. Raises ``ValueError`` on a non-designable airframe
    (Rule #13 fail-loud — no silent fallback to a generic gain).
    """
    if not (0.1 <= zeta_inner <= 1.5):
        raise ValueError(f"zeta_inner {zeta_inner} out of (0.1, 1.5]")
    if not (0.2 <= loop_gain <= 20.0):
        raise ValueError(f"loop_gain {loop_gain} out of (0.2, 20]")
    if not (0.5 <= split_ratio <= 10.0):
        raise ValueError(f"split_ratio {split_ratio} out of (0.5, 10]")
    if not (1.0 <= delta_max_deg <= 45.0):
        raise ValueError(f"delta_max_deg {delta_max_deg} out of (1, 45]")

    af = extract_airframe(preset_id)
    warnings: list[str] = []

    iyy = af.iyy_kgm2
    omega_af = af.omega_af_rad_s
    if omega_af <= 1.0e-6:
        raise ValueError(
            f"'{preset_id}': airframe frequency ~0 (Cm_α≈0, no static "
            "stiffness) — a three-loop cannot be pole-placed; pick LQR/INDI."
        )

    # inner loop sum gain (per inertia)
    ks = 2.0 * zeta_inner * omega_af + af.z_alpha + af.m_q
    if ks <= 0.0:
        # Heavy natural damping already exceeds the target — floor to a small
        # positive so the split + forward gain stay well-defined.
        warnings.append(
            "airframe damping already exceeds the inner-loop target; "
            "clamping the synthetic rate gain to a small positive value")
        ks = 0.5 * zeta_inner * omega_af
    kd_pi = ks / (1.0 + split_ratio)
    kq_pi = split_ratio * ks / (1.0 + split_ratio)
    k_q = kq_pi * iyy
    k_d = kd_pi * iyy

    # outer accel-loop DC gain (a_z per unit q_cmd)
    denom = af.m_alpha / af.z_alpha - af.m_q + ks
    g_inner_dc = (-af.l_alpha / af.z_alpha) * kq_pi / denom if denom != 0 else 0.0
    if g_inner_dc <= 1.0e-9:
        raise ValueError(
            f"'{preset_id}': degenerate inner-loop DC gain ({g_inner_dc:.3g}) "
            "— airframe not designable with a classical three-loop.")
    k_a = loop_gain / g_inner_dc

    # roll-rate damper: target a τ_roll decay (no static roll stiffness)
    k_roll = af.ixx_kgm2 / _ROLL_DAMP_TAU_S

    # physical control authority → per-axis moment saturation
    delta_max_rad = math.radians(delta_max_deg)
    pitch_mm = af.q_bar_pa * af.s_ref_m2 * af.d_ref_m * abs(
        af.cm_delta_per_rad) * delta_max_rad
    if pitch_mm <= 0.0:
        raise ValueError(
            f"'{preset_id}': zero control authority (Cm_δ≈0) — fins produce no "
            "moment; the airframe cannot be steered with these fins.")
    roll_mm = max(0.3 * pitch_mm, 1.0)
    moment_max = (roll_mm, pitch_mm, pitch_mm)

    # Rule #18 advisory (not a hard block — the operator may still run it)
    if af.classification == "unstable":
        warnings.append(
            "airframe is statically UNSTABLE (Cm_α>0); a classical three-loop "
            "may not stabilise it — consider LQR or INDI (Rule #18).")
    elif af.classification == "marginal":
        warnings.append(
            "airframe is statically MARGINAL (Cm_α≈0); gains are sensitive — "
            "validate the intercept before trusting them (Rule #18).")

    return ThreeLoopDesign(
        preset_id=preset_id,
        k_a=k_a, k_q=k_q, k_d=k_d, k_roll=k_roll, moment_max=moment_max,
        zeta_inner=zeta_inner, loop_gain=loop_gain, delta_max_deg=delta_max_deg,
        airframe=af, warnings=warnings,
    )


# ── J-GS.1.4 batch design wrappers (Mach × altitude gain schedules) ─────────
#
# GAIN_SCHEDULING_PLAN.md §3 J-GS.1.4. For each (Mach, altitude) anchor in a
# 2-D grid, re-derive the airframe at THAT flight condition (NOT the median
# coast point ``extract_airframe`` picks) and run the single-point designer
# (Rule #23 — reuse ``design_lqr`` / ``design_three_loop`` / ``design_hinf``
# math, only the airframe constructor changes). Per-anchor failures are
# RECORDED (``design_error``), not raised, so a partial failure (e.g. DARE
# non-convergent at Mach 0.5 but fine elsewhere) does not destroy the whole
# schedule — Rule #13 (fail-loud through the report) + Rule #38 (honest).
#
# Output is a dense row-major list of anchors matching ``gain_table.hpp``
# layout (`anchors[i_mach * altitude_count + i_alt]`). The CLI tool
# ``tools/build_gain_schedule.py`` serialises this to JSON + (eventually) the
# packed binary the embedded loader reads.
#
# @req SR-CTL-LQR-SCHED-DESIGN-001 (planned — added with the J-GS.2.x SR pass)
# ----------------------------------------------------------------------------

# Schedule format version — bumped on a breaking shape change of
# ``GainScheduleData`` (Rule #24 extensibility). Mirrors the ``schema_version``
# pattern on the rocket catalog. Bumped together with the JSON sidecar
# ``schema_version`` in ``tools/build_gain_schedule.py``.
GAIN_SCHEDULE_FORMAT_VERSION = 1


@dataclass(frozen=True)
class GainScheduleAnchor:
    """One (Mach, altitude) anchor in a gain schedule.

    The fields are ``Optional`` because: (a) per-controller — LQR carries K/P,
    three-loop carries scalar k_*, H∞ carries A_K/B_K/C_K/D_K (Rule #23 — one
    anchor type covers all 3 schedule kinds; the JSON sidecar discriminates on
    ``GainScheduleData.controller_kind``); (b) per-design-status — a failed
    anchor records ``design_error`` (Rule #38) and leaves the gain fields
    ``None``. ``K`` is 3×6 row-major (input × state, matches
    ``GainTableAnchor.K``); ``P`` is 6×6 row-major.
    """

    mach: float
    altitude_m: float
    dynamic_pressure_pa: float
    # LQR fields (3×6 + 6×6, both row-major nested Python lists)
    K: Optional[list[list[float]]] = None
    P: Optional[list[list[float]]] = None
    A: Optional[list[list[float]]] = None
    B: Optional[list[list[float]]] = None
    # Three-loop scalar gains + per-axis moment cap
    k_a: Optional[float] = None
    k_q: Optional[float] = None
    k_d: Optional[float] = None
    k_roll: Optional[float] = None
    moment_max: Optional[tuple[float, float, float]] = None
    # H∞ LTI controller (n_K × n_K, n_K × 6, 3 × n_K, 3 × 6)
    A_K: Optional[list[list[float]]] = None
    B_K: Optional[list[list[float]]] = None
    C_K: Optional[list[list[float]]] = None
    D_K: Optional[list[list[float]]] = None
    # Q-normalised three-loop factors (J-GS.QNORM.B — Rule #24 additive).
    # Populated by ``design_three_loop_schedule_q_normalised``; ``None`` on
    # every other schedule kind (LQR / classical three-loop / H∞).
    #
    # Mathematical contract (round-trip consumer is the C++ POC
    # ``QNormalisedThreeLoopScheduler::params_at`` at
    # ``core_cpp/src/gnc/q_normalised_three_loop_scheduler.cpp:282-286``,
    # which divides ALL FOUR factors by ``max(q_dynamic_pa, kQFloorPa)``
    # at runtime):
    #
    #     k_a_star    = K_a    * q_design   (units: rad·s/(m·s²) · Pa)
    #     k_q_star    = K_q    * q_design   (units: N·m/(rad/s)  · Pa)
    #     k_d_star    = K_d    * q_design   (units: N·m/(rad/s)  · Pa)
    #     k_roll_star = K_roll * q_design   (units: N·m/(rad/s)  · Pa)
    #
    # where ``q_design = ½·ρ(altitude_m)·V(mach)²`` is the dynamic
    # pressure at the anchor's (mach, altitude_m) design point. The
    # round-trip property ``params_at(mach, alt, q_design) → K_*`` is
    # bit-exact-verified by the C++ POC's ``ParamsAtRecoversAnchorWhenQMatches``
    # test at ``core_cpp/tests/test_q_normalised_three_loop_scheduler.cpp``.
    #
    # NB: the brief originally specified ``k_d_star = K_d`` (q-invariant,
    # stored as-is) but the shipping C++ POC contract divides ``k_d_star``
    # by ``q_eff`` at runtime — Phase B follows the C++ POC so Phase D can
    # wire the autopilot without a parity adapter (Rule #15 root-cause).
    k_a_star: Optional[float] = None
    k_q_star: Optional[float] = None
    k_d_star: Optional[float] = None
    k_roll_star: Optional[float] = None
    # Q-invariant moment saturation triple (roll, pitch, yaw) in N·m·Pa.
    # ``moment_max_star = moment_max * q_design`` per axis; the C++ POC
    # recovers the runtime cap by ``/ max(q_dynamic_pa, kQFloorPa)``. Kept
    # separate from the four scalar ``k_*_star`` factors because it maps
    # to the 3-axis ``QNormalisedThreeLoopAnchor::moment_max_star`` field
    # (Rule #14 parity with the C++ struct). ``None`` on every non-
    # q-normalised schedule kind.
    moment_max_star: Optional[tuple[float, float, float]] = None
    # Sliding-mode-control scheduled gains (J-R-CTRL-1-WIRE-smc payload).
    # 7 scalars per anchor: the robust gain ``K`` + boundary-layer ``Phi``
    # (both per-axis roll/pitch/yaw) + the scalar reaching gain ``eta``.
    # The sliding-manifold matrix ``Lambda`` is design-time (static, NOT
    # scheduled) and ``moment_max`` is a saturation policy (Rule #20
    # hidden-knob), so neither is carried per anchor — they stay on the
    # controller's construction-time params. Consumed at runtime by
    # ``SmcScheduler2D::gain_at`` → ``SlidingModeController::compute``.
    smc_K: Optional[tuple[float, float, float]] = None
    smc_Phi: Optional[tuple[float, float, float]] = None
    smc_eta: Optional[float] = None
    # PID-cascade scheduled gains (J-R-CTRL-1-WIRE-pid-cascade payload).
    # 12 scalars per anchor matching ``PidCascadeGainSet`` (the C++ struct the
    # ``PidCascadeScheduler2D`` interpolates and ``PIDCascadeAutopilot::compute``
    # consumes each tick): the 9 inner rate-loop PID gains (Kp/Ki/Kd per axis,
    # N·m-domain) + the 3 outer attitude-loop proportional gains K_att (rad/s
    # per rad). pitch≡yaw by cruciform symmetry; roll is sized from Ixx + the
    # roll-damping time constant (see ``_design_pid_cascade_from_airframe``).
    # The saturation policy ``moment_max`` is NOT scheduled (a construction-time
    # hidden-knob, Rule #20 — same convention as the SMC payload above).
    #
    # q̄-coupling (the reason these are scheduled at all): the inner-loop gains
    # carry the airframe pitch-damping term ``m_q ∝ q̄`` and the integral gain
    # ``∝ Iyy·ω_rate²``; the available control authority (``moment_max ∝ q̄``)
    # stays on the static params. Adjacent-anchor variation is therefore mild
    # vs. the LQR/three-loop families — a future q-normalised JPIDQ sibling
    # (analogous to JTLQ) can flatten it further if the Lipschitz gate trips.
    pid_kp_rate_pitch: Optional[float] = None
    pid_ki_rate_pitch: Optional[float] = None
    pid_kd_rate_pitch: Optional[float] = None
    pid_kp_rate_yaw: Optional[float] = None
    pid_ki_rate_yaw: Optional[float] = None
    pid_kd_rate_yaw: Optional[float] = None
    pid_kp_rate_roll: Optional[float] = None
    pid_ki_rate_roll: Optional[float] = None
    pid_kd_rate_roll: Optional[float] = None
    pid_k_att_pitch: Optional[float] = None
    pid_k_att_yaw: Optional[float] = None
    pid_k_att_roll: Optional[float] = None
    # Per-anchor design metadata (Rule #38 — honest failure reporting)
    design_error: Optional[str] = None


@dataclass(frozen=True)
class GainScheduleData:
    """2-D (Mach × altitude) gain schedule for one preset + one controller.

    Mirrors the on-disk binary header (``gain_table.hpp::GainTableHeader``):
    row-major ordering ``anchors[i_mach * altitude_count + i_alt]`` (Rule
    #23 — the JSON writer keeps the same convention so the binary round-trip
    is a straight memcpy). All sub-state fields use snake_case + unit
    suffixes (Rule #14 / #25).
    """

    preset_id: str
    controller_kind: str  # "lqr" | "three-loop" | "h-infinity"
    mach_axis: list[float]
    altitude_axis_m: list[float]
    anchors: list[GainScheduleAnchor]
    design_params: dict  # Q/R/dt/etc shared across ALL anchors
    mach_count: int
    altitude_count: int
    derived_at_iso: str  # ISO-8601 UTC (Rule #20 — explicit clock, NOT wall)
    derived_from: list[str]  # aero CSV paths used (Rule #18 derive-don't-declare)
    success_count: int  # anchors with non-None design
    failure_count: int  # anchors with design_error set
    design_source_sha256: str = ""
    format_version: int = GAIN_SCHEDULE_FORMAT_VERSION


# ── grid validation (Rule #20 determinism — sorted + no duplicates) ─────────
def _validate_grid(values: list[float], *, label: str) -> list[float]:
    """Reject empty grids + non-finite + non-strictly-ascending values.

    Returns a FRESH list (the caller's grid is preserved; the helper does
    NOT sort silently so duplicates/disorder fail loud — Rule #13).
    """
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError(f"{label}: must be a non-empty list (got {values!r})")
    out: list[float] = []
    for x in values:
        if not isinstance(x, (int, float)) or not math.isfinite(float(x)):
            raise ValueError(f"{label}: non-finite entry {x!r}")
        out.append(float(x))
    for i in range(1, len(out)):
        if out[i] <= out[i - 1]:
            raise ValueError(
                f"{label}: must be STRICTLY ascending "
                f"(out[{i-1}]={out[i-1]} >= out[{i}]={out[i]})"
            )
    return out


# ── airframe at an explicit (Mach, altitude) point (skips _sample_flight_…) ─
def _build_airframe_at_point(
    preset_id: str, mach: float, altitude_m: float
) -> AirframeModel:
    """``extract_airframe`` for an EXPLICIT (Mach, altitude) point.

    Skips the closed-loop sim sampler (``_sample_flight_condition``) — the
    schedule wants the AIRFRAME LINEARISED at each grid anchor, not at the
    median of a nominal coast. Geometry/mass/inertia come from the preset;
    aero derivatives are sliced from the SAME catalog CSVs ``extract_airframe``
    uses (Rule #23). Deterministic by construction (Rule #20 — no sim, no RNG,
    fixed inputs).
    """
    if not math.isfinite(mach) or mach < 0.0:
        raise ValueError(f"mach must be finite and ≥ 0 (got {mach!r})")
    if not math.isfinite(altitude_m):
        raise ValueError(f"altitude_m must be finite (got {altitude_m!r})")

    preset = get_preset(preset_id)
    s_ref = float(preset.S_ref)
    d_ref = float(preset.D_body)
    iyy = float(preset.inertia_full[1])
    ixx = float(preset.inertia_full[0])
    mass = float(preset.mass_dry + preset.mass_propellant)
    if iyy <= 0.0 or mass <= 0.0 or s_ref <= 0.0 or d_ref <= 0.0:
        raise ValueError(
            f"'{preset_id}': non-physical geometry/mass "
            f"(S={s_ref}, d={d_ref}, Iyy={iyy}, m={mass})"
        )

    profile_id = _resolve_atmosphere_profile(preset_id)
    velocity = mach * atmosphere_lookup.speed_of_sound(altitude_m, profile_id)
    if velocity < 1.0:
        raise ValueError(
            f"'{preset_id}': mach {mach:.4f} → v {velocity:.2f} m/s too low "
            "to design a meaningful autopilot (Mach must be > ~0.003)"
        )
    q_bar = atmosphere_lookup.q_bar(altitude_m, velocity, profile_id)

    yaml_path = _catalog_yaml_path(preset_id)
    block = _read_aero_block(yaml_path)
    if not block:
        raise ValueError(f"'{preset_id}': no v2 aero block in {yaml_path}")
    base = yaml_path.parent

    aero = _load_aero_coeffs_csv((base / block["aero_coeffs_csv"]).resolve())
    n_alpha = len(aero.alpha_axis)
    im = _nearest_mach_index(aero.mach_axis, mach)
    cm_alpha = _static_alpha_slope_per_rad(
        aero.alpha_axis, _row_at_mach(aero.cm, n_alpha, im))
    cn_alpha = _static_alpha_slope_per_rad(
        aero.alpha_axis, _row_at_mach(aero.cn, n_alpha, im))

    fin = _load_fin_deflection_coeffs_csv(
        (base / block["fin_deflection_csv"]).resolve())
    n_delta = len(fin.delta_axis_deg)
    imf = _nearest_mach_index(fin.mach_axis, mach)
    cm_delta = _origin_slope_per_rad(
        fin.delta_axis_deg, _row_at_mach(fin.cmd, n_delta, imf))
    cn_delta = _origin_slope_per_rad(
        fin.delta_axis_deg, _row_at_mach(fin.cnd, n_delta, imf))

    cm_q = 0.0
    damp_name = block.get("damping_coeffs_csv")
    if damp_name:
        cm_q = _load_cm_q_at_mach((base / damp_name).resolve(), mach)

    m_alpha = q_bar * s_ref * d_ref * cm_alpha / iyy
    m_q = q_bar * s_ref * d_ref * d_ref * cm_q / (2.0 * velocity * iyy)
    m_delta = q_bar * s_ref * d_ref * cm_delta / iyy
    l_alpha = q_bar * s_ref * cn_alpha / mass
    z_alpha = -l_alpha / velocity
    z_delta = q_bar * s_ref * cn_delta / mass
    omega_af = math.sqrt(abs(m_alpha))

    if cm_alpha < -0.05:
        classification = "stable"
    elif cm_alpha > 0.05:
        classification = "unstable"
    else:
        classification = "marginal"
    response_type = (
        "non_minimum_phase" if cm_delta < 0.0 else "minimum_phase"
    )

    return AirframeModel(
        preset_id=preset_id,
        velocity_mps=velocity, altitude_m=altitude_m, mach=mach, q_bar_pa=q_bar,
        s_ref_m2=s_ref, d_ref_m=d_ref, mass_kg=mass, iyy_kgm2=iyy, ixx_kgm2=ixx,
        cm_alpha_per_rad=cm_alpha, cn_alpha_per_rad=cn_alpha,
        cm_delta_per_rad=cm_delta, cn_delta_per_rad=cn_delta,
        cm_q_per_rad=cm_q,
        m_alpha=m_alpha, m_q=m_q, m_delta=m_delta, l_alpha=l_alpha,
        z_alpha=z_alpha, z_delta=z_delta, omega_af_rad_s=omega_af,
        classification=classification, response_type=response_type,
    )


def _override_flight_condition(
    af: AirframeModel, mach: float, altitude_m: float
) -> AirframeModel:
    """Re-derive ``af``'s preset at a different (Mach, altitude) point.

    Thin wrapper over ``_build_airframe_at_point`` keyed off the airframe's
    ``preset_id``. The new airframe shares the preset's geometry/mass/inertia
    but the aero derivatives + dynamic pressure are recomputed at the requested
    point (Rule #18 — physics is derived from inputs, not declared).
    """
    return _build_airframe_at_point(af.preset_id, mach, altitude_m)


# ── derived_from helper — aero CSV paths actually consulted ─────────────────
def _resolve_aero_csv_paths(preset_id: str) -> list[str]:
    """Repo-relative paths to the aero CSVs the schedule depends on.

    Captured into ``GainScheduleData.derived_from`` so a stale gain table (the
    CSVs changed but the schedule was never regenerated) is detectable by a
    file-mtime / contents-hash check (Rule #18 + the planned
    ``check_gain_table_derived.py``). Only paths that exist on disk are
    returned (the damping CSV is optional).
    """
    yaml_path = _catalog_yaml_path(preset_id)
    block = _read_aero_block(yaml_path)
    if not block:
        return []
    base = yaml_path.parent
    paths: list[str] = []
    for key in ("aero_coeffs_csv", "fin_deflection_csv", "damping_coeffs_csv"):
        rel = block.get(key)
        if not rel:
            continue
        abs_path = (base / rel).resolve()
        if abs_path.is_file():
            try:
                paths.append(str(abs_path.relative_to(Path.cwd())))
            except ValueError:
                paths.append(str(abs_path))
    return paths


def lqr_design_source_sha256(preset_id: str) -> str:
    """Digest the exact catalog inputs that define an LQR schedule.

    This deliberately excludes gain_table.{json,bin} *and* the generated
    ``recommended_gnc.control_gain_table`` registration block from the vehicle
    YAML.  That block contains the artifact SHA-256, so byte-hashing the whole
    YAML creates a cycle where registering a freshly generated artifact makes
    its own design-source digest stale.  All other vehicle fields remain
    covered through a canonical semantic YAML digest.  Aero tables retain
    byte-exact digests, and the sealed atmosphere profile is pinned below.
    """
    vehicle_yaml = _catalog_yaml_path(preset_id).resolve()
    source_paths = [vehicle_yaml]
    repo_root = Path(__file__).resolve().parents[3]
    for raw in _resolve_aero_csv_paths(preset_id):
        p = Path(raw)
        if not p.is_absolute():
            p = (repo_root / p).resolve()
        source_paths.append(p)
    files: list[dict[str, str]] = []
    for p in sorted(set(source_paths), key=lambda item: str(item)):
        if not p.is_file():
            raise FileNotFoundError(f"LQR design source missing: {p}")
        try:
            label = str(p.relative_to(repo_root))
        except ValueError:
            label = str(p)
        if p == vehicle_yaml:
            try:
                vehicle_doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError as exc:
                raise ValueError(
                    f"invalid LQR vehicle source YAML: {p}: {exc}"
                ) from exc
            if not isinstance(vehicle_doc, dict):
                raise ValueError(f"LQR vehicle source must be a mapping: {p}")
            recommended = vehicle_doc.get("recommended_gnc")
            if isinstance(recommended, dict):
                recommended.pop("control_gain_table", None)
            semantic = json.dumps(
                vehicle_doc, sort_keys=True, ensure_ascii=True,
                separators=(",", ":"), default=str,
            ).encode("utf-8")
            digest = hashlib.sha256(semantic).hexdigest()
            digest_mode = (
                "yaml-semantic-without-"
                "recommended_gnc.control_gain_table")
        else:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            digest_mode = "byte-exact"
        files.append({
            "path": label,
            "sha256": digest,
            "digest_mode": digest_mode,
        })
    profile_id = _resolve_atmosphere_profile(preset_id)
    payload = {
        "vehicle_id": preset_id,
        "files": files,
        "atmosphere_profile_id": profile_id,
        "atmosphere_profile_sha256": atmosphere_lookup.profile_sha256(profile_id),
    }
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_pid_physical_limits(preset_id: str) -> dict[str, Optional[float]]:
    """Physical control envelope from the catalog SSOT (Rule #18/#37).

    Reads the rocket's own ``recommended_gnc.actuator_model.fin_servo_model``
    (servo first-order lag → the actuator pole the rate loop must respect)
    and ``recommended_gnc.control_tuning`` (the moment / rate-command clamps
    the C++ ``PIDCascadeAutopilot`` ENFORCES at runtime — designing gains
    that exceed them guarantees saturation + windup). A field the catalog
    does not carry resolves to ``None`` = no cap from that constraint
    (honest absence, Rule #36 — nothing invented).
    """
    absent: dict[str, Optional[float]] = {
        "tau_servo_s": None,
        "moment_max_pitch_nm": None,
        "moment_max_roll_nm": None,
        "omega_cmd_max_radps": None,
    }
    try:
        doc = yaml.safe_load(
            _catalog_yaml_path(preset_id).read_text(encoding="utf-8"))
    except (KeyError, OSError, yaml.YAMLError):
        return absent
    rg = (doc or {}).get("recommended_gnc") or {}
    fsm = ((rg.get("actuator_model") or {}).get("fin_servo_model")) or {}
    ct = rg.get("control_tuning") or {}

    def _pos(v: object) -> Optional[float]:
        try:
            f = float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) and f > 0.0 else None

    return {
        "tau_servo_s": _pos(fsm.get("tau_servo_s")),
        "moment_max_pitch_nm": _pos(ct.get("moment_max_pitch")),
        "moment_max_roll_nm": _pos(ct.get("moment_max_roll")),
        "omega_cmd_max_radps": _pos(ct.get("omega_cmd_max")),
    }


def resolve_alpha_auth_aero(preset_id: str) -> dict[str, Optional[float]]:
    """Alpha-hold authority aero/geometry inputs from the catalog SSOT.

    The C++ ``PIDCascadeParams`` alpha-hold knobs (J-ALPHA-AUTH,
    docs/M130_CRUISE_GAP_REPORT.md §2.1) need four AERODYNAMIC /
    geometric quantities to size the trim feedforward + the q̄-scaled
    clamps: the pitch static-stability slope ``Cm_α``, the yaw slope
    ``Cn_β``, the reference area ``S_ref`` and length ``d_ref``. These
    are DERIVED from the same aero tables the sim flies — the operator
    never hand-authors them (Rule #37 input-derived physics; Rule #18
    physics-architecture coupling).

    ``Cn_β`` for an axisymmetric tactical airframe (all 38 catalog
    rockets today) is the yaw-plane mirror of the pitch stiffness:
    ``Cn_β = −Cm_α`` (a statically-stable body has ``Cm_α < 0`` and a
    restoring ``Cn_β > 0`` of equal magnitude in the FRD body frame).
    The empirical wire test validates the sign end-to-end (a wrong sign
    doubles the weathercock — still stable, just no α-hold — so it
    shows up as a MISS, not a divergence).

    Returns ``None`` for every field on any failure (bad geometry,
    missing aero CSV, non-designable airframe) — honest absence, the
    C++ knobs then stay inert (Rule #36). The 4 values travel together:
    a partial set (some None) also disables the feature, because the
    feedforward moment is meaningless without all of S·d·Cm_α.
    """
    absent: dict[str, Optional[float]] = {
        "cm_alpha_per_rad": None,
        "cn_beta_per_rad": None,
        "ref_area_m2": None,
        "ref_length_m": None,
    }
    try:
        af = extract_airframe(preset_id)
    except (KeyError, ValueError, OSError, yaml.YAMLError):
        return absent

    def _finite(v: float) -> Optional[float]:
        return v if math.isfinite(v) else None

    cm_alpha = _finite(af.cm_alpha_per_rad)
    s_ref = _finite(af.s_ref_m2)
    d_ref = _finite(af.d_ref_m)
    # Require a genuinely stable pitch slope + positive geometry; a
    # marginal/unstable airframe (|Cm_α| ~ 0) has no weathercock to
    # cancel, so the feedforward degrades to a no-op honestly.
    if (cm_alpha is None or cm_alpha >= -1e-3
            or s_ref is None or s_ref <= 0.0
            or d_ref is None or d_ref <= 0.0):
        return absent
    return {
        "cm_alpha_per_rad": cm_alpha,
        "cn_beta_per_rad": -cm_alpha,   # axisymmetric yaw mirror (Cn_β = −Cm_α)
        "ref_area_m2": s_ref,
        "ref_length_m": d_ref,
    }


# ── three-loop pole-placement at a precomputed airframe (Rule #23 reuse) ────
def _design_three_loop_from_airframe(
    af: AirframeModel,
    *,
    zeta_inner: float,
    loop_gain: float,
    split_ratio: float,
    delta_max_deg: float,
) -> ThreeLoopDesign:
    """The per-anchor body of ``design_three_loop`` (no preset lookup).

    Factoring it out lets the schedule designer call it once per (Mach, alt)
    anchor without re-running the closed-loop sampler (Rule #23 — share the
    pole-placement math + the validity gates between single-point + schedule).
    Raises ``ValueError`` on a non-designable airframe (Rule #13).
    """
    warnings: list[str] = []
    iyy = af.iyy_kgm2
    omega_af = af.omega_af_rad_s
    if omega_af <= 1.0e-6:
        raise ValueError(
            f"'{af.preset_id}': airframe frequency ~0 (Cm_α≈0, no static "
            "stiffness) — a three-loop cannot be pole-placed; pick LQR/INDI."
        )

    ks = 2.0 * zeta_inner * omega_af + af.z_alpha + af.m_q
    if ks <= 0.0:
        warnings.append(
            "airframe damping already exceeds the inner-loop target; "
            "clamping the synthetic rate gain to a small positive value")
        ks = 0.5 * zeta_inner * omega_af
    kd_pi = ks / (1.0 + split_ratio)
    kq_pi = split_ratio * ks / (1.0 + split_ratio)
    k_q = kq_pi * iyy
    k_d = kd_pi * iyy

    denom = af.m_alpha / af.z_alpha - af.m_q + ks
    g_inner_dc = (-af.l_alpha / af.z_alpha) * kq_pi / denom if denom != 0 else 0.0
    if g_inner_dc <= 1.0e-9:
        raise ValueError(
            f"'{af.preset_id}': degenerate inner-loop DC gain "
            f"({g_inner_dc:.3g}) — airframe not designable with a classical "
            "three-loop.")
    k_a = loop_gain / g_inner_dc

    k_roll = af.ixx_kgm2 / _ROLL_DAMP_TAU_S

    delta_max_rad = math.radians(delta_max_deg)
    pitch_mm = af.q_bar_pa * af.s_ref_m2 * af.d_ref_m * abs(
        af.cm_delta_per_rad) * delta_max_rad
    if pitch_mm <= 0.0:
        raise ValueError(
            f"'{af.preset_id}': zero control authority (Cm_δ≈0) — fins produce "
            "no moment; the airframe cannot be steered with these fins.")
    roll_mm = max(0.3 * pitch_mm, 1.0)
    moment_max = (roll_mm, pitch_mm, pitch_mm)

    if af.classification == "unstable":
        warnings.append(
            "airframe is statically UNSTABLE (Cm_α>0); a classical three-loop "
            "may not stabilise it — consider LQR or INDI (Rule #18).")
    elif af.classification == "marginal":
        warnings.append(
            "airframe is statically MARGINAL (Cm_α≈0); gains are sensitive — "
            "validate the intercept before trusting them (Rule #18).")

    return ThreeLoopDesign(
        preset_id=af.preset_id,
        k_a=k_a, k_q=k_q, k_d=k_d, k_roll=k_roll, moment_max=moment_max,
        zeta_inner=zeta_inner, loop_gain=loop_gain, delta_max_deg=delta_max_deg,
        airframe=af, warnings=warnings,
    )


def _design_pid_cascade_from_airframe(
    af: AirframeModel,
    *,
    zeta_rate: float,
    rate_bw_factor: float,
    rate_bw_min: float,
    rate_bw_max: float,
    loop_separation: float,
    integral_separation: float,
    tau_servo_s: Optional[float] = None,
    moment_max_pitch_nm: Optional[float] = None,
    moment_max_roll_nm: Optional[float] = None,
    omega_cmd_max_radps: Optional[float] = None,
    moment_budget_frac: float = _DEFAULT_PID_MOMENT_BUDGET_FRAC,
) -> PidCascadeDesign:
    """Synthesise the 12 PID-cascade gains from the linearised airframe.

    Classical two-loop (rate + attitude) cascade design (Stevens & Lewis;
    Blakelock; Franklin-Powell-Emami-Naeini §7.4). The controller emits a
    body MOMENT (N·m); the inner rate loop is a PID on body-rate error and
    the outer attitude loop is a proportional kinematic loop emitting a rate
    command. The actuator/allocator converts the moment to fin deflection
    downstream, so the q̄-scaling of control effectiveness lives there and
    the rate gains stay in the physical N·m domain (Rule #18 — derive every
    gain from the airframe; nothing declared).

    Per-axis pole placement (pitch≡yaw, cruciform symmetry; roll separate):

      Inner rate loop, plant ``Iyy·ω̇ = moment + M_q·ω`` with the P+I action
      giving the closed-loop characteristic polynomial

          s² + (Kp − M_q)/Iyy · s + Ki/Iyy  ≜  s² + 2ζ_rate·ω_rate·s + ω_rate²

      ⇒  Kp_rate = Iyy·2ζ_rate·ω_rate + M_q_torque   (M_q_torque = m_q·Iyy < 0)
         Ki_rate = Iyy·ω_rate² / integral_separation  (zero placed below bw)
         Kd_rate = Iyy / integral_separation          (mild rate-error damping)

      Outer attitude loop (kinematic P): ``ω_cmd = K_att · att_err`` with the
      attitude bandwidth a fixed factor below the rate loop:

          K_att = ω_rate / loop_separation             (rad/s per rad)

    The rate-loop bandwidth tracks the airframe so the loops stay separated
    across the whole envelope: ``ω_rate = clamp(factor·ω_af, min, max)``.

    PHYSICAL envelope caps (J-GAINS-PHYS — Rule #18/#37, derived from the
    catalog's own actuator + runtime clamps, never declared):

      * ``tau_servo_s`` — the fin servo is a first-order lag with pole
        ``1/τ``; placing the rate loop above it is textbook-impossible
        (phase collapse). Ceiling: ``ω_rate ≤ (1/τ) / servo_margin``.
      * ``moment_max_* + omega_cmd_max`` — the runtime CLAMPS the commanded
        moment; a Kp with ``Kp·ω_cmd_max ≫ moment_max`` saturates on any
        full-scale rate error → integral windup → limit cycle (the founding
        Qabthah1 incident: Kp 47.6–130.4 vs a 5 N·m clamp). Cap:
        ``Kp ≤ frac·moment_max/ω_cmd_max``; when it binds, Ki is re-derived
        from the gain-limited bandwidth ``Kp_cap/(2ζ·I)`` — deliberately
        EXCLUDING the aero-damping relief, because windup (not stiffness)
        is the failure mode being prevented.
      * ``K_att ≤ 0.8·ω_cmd_max`` — the outer loop is kinematic and its
        command saturates at ``ω_cmd_max``; its bandwidth is derived from
        the SERVO-capped rate bandwidth (actuator lag is its true limit —
        the statically-stable airframe's own stiffness, not the moment-
        limited inner loop, does the attitude tracking; this reproduces the
        flight-verified static recipe ``kp=0.3 / k_att=4.0``).

    Raises ``ValueError`` on a non-designable airframe (Rule #13).
    """
    warnings: list[str] = []
    iyy = af.iyy_kgm2
    ixx = af.ixx_kgm2
    omega_af = af.omega_af_rad_s
    if iyy <= 0.0 or ixx <= 0.0:
        raise ValueError(
            f"'{af.preset_id}': non-physical inertia (Iyy={iyy}, Ixx={ixx})")
    if omega_af <= 1.0e-6:
        warnings.append(
            "airframe frequency ~0 (Cm_α≈0); rate-loop bandwidth pinned to the "
            "floor — the cascade still designs (unlike three-loop) since the "
            "rate loop commands a moment directly (Rule #18).")

    # ── physical bandwidth ceiling from the fin-servo pole (Rule #18/#37) ──
    bw_cap = rate_bw_max
    if tau_servo_s is not None and tau_servo_s > 0.0:
        servo_cap = (1.0 / tau_servo_s) / _DEFAULT_PID_SERVO_BW_MARGIN
        if servo_cap < bw_cap:
            bw_cap = servo_cap
            warnings.append(
                f"rate-loop bandwidth capped at {servo_cap:.1f} rad/s by the "
                f"fin-servo pole (τ={tau_servo_s:g} s → pole "
                f"{1.0 / tau_servo_s:.0f} rad/s, margin "
                f"{_DEFAULT_PID_SERVO_BW_MARGIN:g}×) — Rule #18/#37.")
    bw_floor = min(rate_bw_min, bw_cap)

    # Inner rate-loop bandwidth — a fixed factor above the airframe frequency,
    # clamped so a low-q (high-altitude / low-speed) anchor still gets a snappy
    # loop and a high-q anchor does not exceed the actuator/sensor lag budget.
    rate_bw = rate_bw_factor * omega_af
    rate_bw = max(bw_floor, min(rate_bw, bw_cap))

    # Pitch/yaw inner rate loop (M_q_torque = m_q · Iyy; m_q is negative, so
    # this REDUCES the proportional gain the airframe already supplies).
    m_q_torque = af.m_q * iyy
    kp_pitch = iyy * 2.0 * zeta_rate * rate_bw + m_q_torque
    if kp_pitch <= 0.0:
        warnings.append(
            "airframe pitch damping already exceeds the rate-loop target; "
            "clamping Kp_rate to a small positive value")
        kp_pitch = 0.25 * iyy * zeta_rate * rate_bw
    # ── moment-budget cap (Rule #18/#37 — the runtime clamps the moment) ──
    rate_bw_eff = rate_bw
    if (omega_cmd_max_radps is not None and omega_cmd_max_radps > 0.0
            and moment_max_pitch_nm is not None and moment_max_pitch_nm > 0.0):
        kp_cap = moment_budget_frac * moment_max_pitch_nm / omega_cmd_max_radps
        if kp_pitch > kp_cap:
            kp_pitch = kp_cap
            rate_bw_eff = max(kp_cap / (iyy * 2.0 * zeta_rate), 1.0e-3)
            warnings.append(
                f"Kp_rate_pitch capped at {kp_cap:.3g} N·m/(rad/s) by the "
                f"runtime moment budget ({moment_budget_frac:g}·"
                f"{moment_max_pitch_nm:g} N·m / {omega_cmd_max_radps:g} "
                "rad/s); Ki re-derived from the gain-limited bandwidth "
                f"{rate_bw_eff:.3g} rad/s — Rule #18/#37 (J-GAINS-PHYS).")
    ki_pitch = iyy * rate_bw_eff * rate_bw_eff / integral_separation
    kd_pitch = iyy / integral_separation
    # ── derivative-lead cap (Rule #18/#37): the D-term's lead time constant
    # T_d = Kd/Kp must not exceed the fin-servo lag — lead beyond the
    # actuator pole cannot be realised and becomes pure out-of-band noise
    # gain at the moment output (founding trace: designed Kd=Iyy/6=0.194 vs
    # the flight-verified 0.005 drove a yaw limit cycle from t≈2.5 s).
    if tau_servo_s is not None and tau_servo_s > 0.0:
        kd_cap = kp_pitch * tau_servo_s
        if kd_pitch > kd_cap:
            kd_pitch = kd_cap
            warnings.append(
                f"Kd_rate_pitch capped at {kd_cap:.3g} (T_d ≤ τ_servo "
                f"{tau_servo_s:g} s) — derivative lead beyond the servo pole "
                "is unrealisable noise gain (J-GAINS-PHYS).")

    # Roll inner rate loop — sized from Ixx and a roll-rate decay target. The
    # roll channel has no static stiffness (no Cm_α analogue), so its loop
    # bandwidth is set directly from the roll time constant, consistent with
    # the three-loop ``k_roll = Ixx / τ_roll`` convention.
    roll_bw = max(bw_floor, min(1.0 / _ROLL_DAMP_TAU_S * rate_bw_factor,
                                bw_cap))
    kp_roll = ixx * 2.0 * zeta_rate * roll_bw
    roll_bw_eff = roll_bw
    if (omega_cmd_max_radps is not None and omega_cmd_max_radps > 0.0
            and moment_max_roll_nm is not None and moment_max_roll_nm > 0.0):
        kp_cap_roll = moment_budget_frac * moment_max_roll_nm / omega_cmd_max_radps
        if kp_roll > kp_cap_roll:
            kp_roll = kp_cap_roll
            roll_bw_eff = max(kp_cap_roll / (ixx * 2.0 * zeta_rate), 1.0e-3)
            warnings.append(
                f"Kp_rate_roll capped at {kp_cap_roll:.3g} N·m/(rad/s) by the "
                "runtime roll moment budget — Rule #18/#37 (J-GAINS-PHYS).")
    ki_roll = ixx * roll_bw_eff * roll_bw_eff / integral_separation
    kd_roll = ixx / integral_separation
    if tau_servo_s is not None and tau_servo_s > 0.0:
        kd_roll = min(kd_roll, kp_roll * tau_servo_s)

    # Outer attitude P loop (kinematic) — a fixed factor below the SERVO-
    # capped rate bandwidth, additionally capped by the rate-command clamp
    # (its output saturates at ω_cmd_max; see the docstring physics note).
    k_att_pitch = rate_bw / loop_separation
    k_att_roll = roll_bw / loop_separation
    if omega_cmd_max_radps is not None and omega_cmd_max_radps > 0.0:
        att_cap = _DEFAULT_PID_ATT_CMD_FRAC * omega_cmd_max_radps
        k_att_pitch = min(k_att_pitch, att_cap)
        k_att_roll = min(k_att_roll, att_cap)

    if af.classification == "unstable":
        warnings.append(
            "airframe is statically UNSTABLE (Cm_α>0); the cascade can hold it "
            "but validate the intercept margin before trusting these gains "
            "(Rule #18 — LQR/INDI may be more robust).")
    elif af.classification == "marginal":
        warnings.append(
            "airframe is statically MARGINAL (Cm_α≈0); gains are sensitive — "
            "validate the intercept before trusting them (Rule #18).")

    for name, val in (
        ("Kp_rate_pitch", kp_pitch), ("Ki_rate_pitch", ki_pitch),
        ("Kd_rate_pitch", kd_pitch), ("Kp_rate_roll", kp_roll),
        ("Ki_rate_roll", ki_roll), ("K_att_pitch", k_att_pitch),
    ):
        if not math.isfinite(val):
            raise ValueError(f"'{af.preset_id}': non-finite {name} ({val})")

    return PidCascadeDesign(
        preset_id=af.preset_id,
        kp_rate_pitch=kp_pitch, ki_rate_pitch=ki_pitch, kd_rate_pitch=kd_pitch,
        kp_rate_yaw=kp_pitch, ki_rate_yaw=ki_pitch, kd_rate_yaw=kd_pitch,
        kp_rate_roll=kp_roll, ki_rate_roll=ki_roll, kd_rate_roll=kd_roll,
        k_att_pitch=k_att_pitch, k_att_yaw=k_att_pitch, k_att_roll=k_att_roll,
        zeta_rate=zeta_rate, rate_bw_radps=rate_bw_eff,
        loop_separation=loop_separation,
        airframe=af, warnings=warnings,
    )


# ── batch designers (one per controller kind) ───────────────────────────────
def _now_iso_utc() -> str:
    """ISO-8601 UTC timestamp via explicit clock (Rule #20 #1 — never wall)."""
    return datetime.now(timezone.utc).isoformat()


def _to_python_list_2d(matrix) -> list[list[float]]:
    """Convert a numpy 2-D array (or nested sequence) to nested Python list of
    floats. Pure helper so ``GainScheduleAnchor`` stays a frozen dataclass
    of plain Python types (the JSON sidecar serialises it directly)."""
    out: list[list[float]] = []
    for row in matrix:
        out.append([float(v) for v in row])
    return out


def design_lqr_schedule(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    dt: float = 0.01,
    q_attitude: float = 2.0,
    q_rate: float = 0.1,
    r_scale: float = 0.1,
    include_aero_stiffness: bool = False,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> GainScheduleData:
    """Build a 2-D (Mach × altitude) LQR gain schedule for ``preset_id``.

    For each (mach, alt) anchor in the Cartesian product of the two grids,
    derive the airframe (``_override_flight_condition``), build the 6-state
    attitude state-space (``_attitude_state_space``), construct
    ``LqrControllerParams`` with the regulator→tracker Q/R, and call the
    NOEXCEPT factory ``LqrController.try_from_params`` so a per-anchor DARE
    failure is recorded — Rule #13 (audit instead of swallow) + Rule #38
    (honest report) — not raised, so the rest of the grid still builds.

    @req SR-CTL-LQR-SCHED-DESIGN-001 (planned)
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)

    if not (0.01 <= q_attitude <= 1.0e4):
        raise ValueError(f"q_attitude {q_attitude} out of (0.01, 1e4]")
    if not (0.01 <= q_rate <= 1.0e4):
        raise ValueError(f"q_rate {q_rate} out of (0.01, 1e4]")
    if not (1.0e-4 <= r_scale <= 1.0e3):
        raise ValueError(f"r_scale {r_scale} out of (1e-4, 1e3]")
    if not (1.0e-6 <= dt <= 1.0):
        raise ValueError(f"dt {dt} out of (1e-6, 1]")

    mach_axis = _validate_grid(mach_grid, label="mach_grid")
    alt_axis = _validate_grid(altitude_grid_m, label="altitude_grid_m")

    Q = np.diag([q_attitude, q_attitude, q_attitude, q_rate, q_rate, q_rate])
    R = r_scale * np.eye(3)
    design_params = {
        "controller_kind": "lqr",
        "dt": float(dt),
        "q_attitude": float(q_attitude),
        "q_rate": float(q_rate),
        "r_scale": float(r_scale),
        "include_aero_stiffness": bool(include_aero_stiffness),
        "delta_max_deg": float(delta_max_deg),
        "state_contract": "attitude_error_rad_then_body_rate_rad_s_body_frd",
        "input_contract": "body_moment_nm_body_frd",
        "discretization": "forward_euler",
        # The fixed-point DARE iteration count grows as the discretisation
        # period shrinks.  Fleet artifacts execute at 250 Hz (dt=0.004), for
        # which the generic 5,000-iteration default can reject a valid plant
        # before convergence. Keep the numerical budget explicit in the
        # inspection sidecar and deterministic across every anchor.
        "dare_max_iterations": 50_000,
    }
    design_source_sha256 = lqr_design_source_sha256(preset_id)

    anchors: list[GainScheduleAnchor] = []
    success = failure = 0
    for mach in mach_axis:
        for alt in alt_axis:
            try:
                af = _build_airframe_at_point(preset_id, mach, alt)
                Ad, Bd = _attitude_state_space(af, dt, include_aero_stiffness)
                _, pitch_mm = _moment_authority(af, delta_max_deg)
                roll_mm = max(0.3 * pitch_mm, 1.0)
                params = m13_py.gnc.LqrControllerParams()
                params.A = Ad
                params.B = Bd
                params.Q = Q
                params.R = R
                params.moment_max = [roll_mm, pitch_mm, pitch_mm]
                dare_opts = m13_py.math.DareOptions()
                dare_opts.max_iterations = int(
                    design_params["dare_max_iterations"])
                params.dare_opts = dare_opts
                err, ctrl = m13_py.gnc.LqrController.try_from_params(params)
            except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in anchor.design_error + failure count, surfaced to the consumer
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=0.0,
                    design_error=f"{type(exc).__name__}: {exc}",
                ))
                failure += 1
                continue
            if ctrl is None or err != m13_py.gnc.LqrError.Ok:
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=float(af.q_bar_pa),
                    design_error=f"LqrError.{err.name}",
                ))
                failure += 1
                continue
            anchors.append(GainScheduleAnchor(
                mach=float(mach), altitude_m=float(alt),
                dynamic_pressure_pa=float(af.q_bar_pa),
                K=_to_python_list_2d(ctrl.gain),
                P=_to_python_list_2d(ctrl.cost_to_go),
                A=_to_python_list_2d(Ad),
                B=_to_python_list_2d(Bd),
                moment_max=(float(roll_mm), float(pitch_mm), float(pitch_mm)),
            ))
            success += 1

    return GainScheduleData(
        preset_id=preset_id,
        controller_kind="lqr",
        mach_axis=mach_axis,
        altitude_axis_m=alt_axis,
        anchors=anchors,
        design_params=design_params,
        mach_count=len(mach_axis),
        altitude_count=len(alt_axis),
        derived_at_iso=_now_iso_utc(),
        derived_from=_resolve_aero_csv_paths(preset_id),
        success_count=success,
        failure_count=failure,
        design_source_sha256=design_source_sha256,
    )


def design_three_loop_schedule(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    zeta_inner: float = _DEFAULT_ZETA_INNER,
    loop_gain: float = _DEFAULT_LOOP_GAIN,
    split_ratio: float = _DEFAULT_SPLIT_RATIO,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> GainScheduleData:
    """Build a 2-D (Mach × altitude) three-loop autopilot schedule.

    Mirrors ``design_three_loop`` per anchor; per-anchor non-designability
    (e.g. ``Cm_α≈0`` at a Mach where the airframe has no static stiffness)
    is RECORDED in ``design_error`` rather than raised so the rest of the
    grid still synthesises (Rule #38).
    """
    if not (0.1 <= zeta_inner <= 1.5):
        raise ValueError(f"zeta_inner {zeta_inner} out of (0.1, 1.5]")
    if not (0.2 <= loop_gain <= 20.0):
        raise ValueError(f"loop_gain {loop_gain} out of (0.2, 20]")
    if not (0.5 <= split_ratio <= 10.0):
        raise ValueError(f"split_ratio {split_ratio} out of (0.5, 10]")
    if not (1.0 <= delta_max_deg <= 45.0):
        raise ValueError(f"delta_max_deg {delta_max_deg} out of (1, 45]")

    mach_axis = _validate_grid(mach_grid, label="mach_grid")
    alt_axis = _validate_grid(altitude_grid_m, label="altitude_grid_m")

    design_params = {
        "controller_kind": "three-loop",
        "zeta_inner": float(zeta_inner),
        "loop_gain": float(loop_gain),
        "split_ratio": float(split_ratio),
        "delta_max_deg": float(delta_max_deg),
    }

    anchors: list[GainScheduleAnchor] = []
    success = failure = 0
    for mach in mach_axis:
        for alt in alt_axis:
            try:
                af = _build_airframe_at_point(preset_id, mach, alt)
                d = _design_three_loop_from_airframe(
                    af,
                    zeta_inner=zeta_inner,
                    loop_gain=loop_gain,
                    split_ratio=split_ratio,
                    delta_max_deg=delta_max_deg,
                )
            except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in anchor.design_error + failure count, surfaced to the consumer
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=0.0,
                    design_error=f"{type(exc).__name__}: {exc}",
                ))
                failure += 1
                continue
            anchors.append(GainScheduleAnchor(
                mach=float(mach), altitude_m=float(alt),
                dynamic_pressure_pa=float(af.q_bar_pa),
                k_a=float(d.k_a), k_q=float(d.k_q),
                k_d=float(d.k_d), k_roll=float(d.k_roll),
                moment_max=tuple(float(m) for m in d.moment_max),
            ))
            success += 1

    return GainScheduleData(
        preset_id=preset_id,
        controller_kind="three-loop",
        mach_axis=mach_axis,
        altitude_axis_m=alt_axis,
        anchors=anchors,
        design_params=design_params,
        mach_count=len(mach_axis),
        altitude_count=len(alt_axis),
        derived_at_iso=_now_iso_utc(),
        derived_from=_resolve_aero_csv_paths(preset_id),
        success_count=success,
        failure_count=failure,
    )


def design_pid_schedule(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    zeta_rate: float = _DEFAULT_PID_ZETA_RATE,
    rate_bw_factor: float = _DEFAULT_PID_RATE_BW_FACTOR,
    rate_bw_min: float = _DEFAULT_PID_RATE_BW_MIN,
    rate_bw_max: float = _DEFAULT_PID_RATE_BW_MAX,
    loop_separation: float = _DEFAULT_PID_LOOP_SEPARATION,
    integral_separation: float = _DEFAULT_PID_INTEGRAL_SEPARATION,
    tau_servo_s: Optional[float] = None,
    moment_max_pitch_nm: Optional[float] = None,
    moment_max_roll_nm: Optional[float] = None,
    omega_cmd_max_radps: Optional[float] = None,
    moment_budget_frac: float = _DEFAULT_PID_MOMENT_BUDGET_FRAC,
) -> GainScheduleData:
    """Build a 2-D (Mach × altitude) PID-cascade autopilot schedule.

    Mirrors ``design_three_loop_schedule`` per anchor: at each (mach, alt)
    point, linearise the airframe (``_build_airframe_at_point``) and place the
    inner rate-loop + outer attitude-loop poles via
    ``_design_pid_cascade_from_airframe`` (classical cascade design — Stevens &
    Lewis; Blakelock). The 12 resulting gains map 1:1 to the C++
    ``PidCascadeGainSet`` the runtime ``PidCascadeScheduler2D`` interpolates.
    Per-anchor non-designability is RECORDED in ``design_error`` rather than
    raised so the rest of the grid still synthesises (Rule #38).

    Physical envelope caps (J-GAINS-PHYS — Rule #18/#37): when
    ``tau_servo_s`` / ``moment_max_*_nm`` / ``omega_cmd_max_radps`` are left
    ``None`` they are AUTO-RESOLVED from the rocket's own catalog
    (``recommended_gnc.actuator_model.fin_servo_model`` + ``control_tuning``)
    so every designed anchor respects the servo pole and the runtime moment /
    rate-command clamps. A catalog that lacks a field yields no cap from that
    constraint (honest absence). Pass an explicit value to override.
    """
    if not (0.1 <= zeta_rate <= 1.5):
        raise ValueError(f"zeta_rate {zeta_rate} out of (0.1, 1.5]")
    if not (0.5 <= rate_bw_factor <= 20.0):
        raise ValueError(f"rate_bw_factor {rate_bw_factor} out of [0.5, 20]")
    if not (0.5 <= rate_bw_min <= 200.0):
        raise ValueError(f"rate_bw_min {rate_bw_min} out of [0.5, 200]")
    if not (rate_bw_min < rate_bw_max <= 500.0):
        raise ValueError(
            f"rate_bw_max {rate_bw_max} must be in (rate_bw_min, 500]")
    if not (1.5 <= loop_separation <= 20.0):
        raise ValueError(f"loop_separation {loop_separation} out of [1.5, 20]")
    if not (1.5 <= integral_separation <= 30.0):
        raise ValueError(
            f"integral_separation {integral_separation} out of [1.5, 30]")
    if not (0.05 <= moment_budget_frac <= 1.0):
        raise ValueError(
            f"moment_budget_frac {moment_budget_frac} out of [0.05, 1]")

    # Auto-resolve the physical caps from the catalog SSOT (Rule #18/#37);
    # explicit kwargs override, catalog absence yields None (no cap).
    limits = _resolve_pid_physical_limits(preset_id)
    if tau_servo_s is None:
        tau_servo_s = limits["tau_servo_s"]
    if moment_max_pitch_nm is None:
        moment_max_pitch_nm = limits["moment_max_pitch_nm"]
    if moment_max_roll_nm is None:
        moment_max_roll_nm = limits["moment_max_roll_nm"]
    if omega_cmd_max_radps is None:
        omega_cmd_max_radps = limits["omega_cmd_max_radps"]
    for _name, _val, _hi in (
        ("tau_servo_s", tau_servo_s, 10.0),
        ("moment_max_pitch_nm", moment_max_pitch_nm, 1.0e9),
        ("moment_max_roll_nm", moment_max_roll_nm, 1.0e9),
        ("omega_cmd_max_radps", omega_cmd_max_radps, 1000.0),
    ):
        if _val is not None and not (0.0 < _val <= _hi):
            raise ValueError(f"{_name} {_val} out of (0, {_hi}]")

    mach_axis = _validate_grid(mach_grid, label="mach_grid")
    alt_axis = _validate_grid(altitude_grid_m, label="altitude_grid_m")

    design_params = {
        "controller_kind": "pid-cascade",
        "zeta_rate": float(zeta_rate),
        "rate_bw_factor": float(rate_bw_factor),
        "rate_bw_min": float(rate_bw_min),
        "rate_bw_max": float(rate_bw_max),
        "loop_separation": float(loop_separation),
        "integral_separation": float(integral_separation),
        # J-GAINS-PHYS provenance (Rule #36): the physical caps the design
        # obeyed. None = the catalog carries no such constraint (no cap).
        "tau_servo_s": None if tau_servo_s is None else float(tau_servo_s),
        "moment_max_pitch_nm": (
            None if moment_max_pitch_nm is None else float(moment_max_pitch_nm)),
        "moment_max_roll_nm": (
            None if moment_max_roll_nm is None else float(moment_max_roll_nm)),
        "omega_cmd_max_radps": (
            None if omega_cmd_max_radps is None else float(omega_cmd_max_radps)),
        "moment_budget_frac": float(moment_budget_frac),
    }

    anchors: list[GainScheduleAnchor] = []
    success = failure = 0
    for mach in mach_axis:
        for alt in alt_axis:
            try:
                af = _build_airframe_at_point(preset_id, mach, alt)
                d = _design_pid_cascade_from_airframe(
                    af,
                    zeta_rate=zeta_rate,
                    rate_bw_factor=rate_bw_factor,
                    rate_bw_min=rate_bw_min,
                    rate_bw_max=rate_bw_max,
                    loop_separation=loop_separation,
                    integral_separation=integral_separation,
                    tau_servo_s=tau_servo_s,
                    moment_max_pitch_nm=moment_max_pitch_nm,
                    moment_max_roll_nm=moment_max_roll_nm,
                    omega_cmd_max_radps=omega_cmd_max_radps,
                    moment_budget_frac=moment_budget_frac,
                )
            except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in anchor.design_error + failure count, surfaced to the consumer
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=0.0,
                    design_error=f"{type(exc).__name__}: {exc}",
                ))
                failure += 1
                continue
            anchors.append(GainScheduleAnchor(
                mach=float(mach), altitude_m=float(alt),
                dynamic_pressure_pa=float(af.q_bar_pa),
                pid_kp_rate_pitch=float(d.kp_rate_pitch),
                pid_ki_rate_pitch=float(d.ki_rate_pitch),
                pid_kd_rate_pitch=float(d.kd_rate_pitch),
                pid_kp_rate_yaw=float(d.kp_rate_yaw),
                pid_ki_rate_yaw=float(d.ki_rate_yaw),
                pid_kd_rate_yaw=float(d.kd_rate_yaw),
                pid_kp_rate_roll=float(d.kp_rate_roll),
                pid_ki_rate_roll=float(d.ki_rate_roll),
                pid_kd_rate_roll=float(d.kd_rate_roll),
                pid_k_att_pitch=float(d.k_att_pitch),
                pid_k_att_yaw=float(d.k_att_yaw),
                pid_k_att_roll=float(d.k_att_roll),
            ))
            success += 1

    return GainScheduleData(
        preset_id=preset_id,
        controller_kind="pid-cascade",
        mach_axis=mach_axis,
        altitude_axis_m=alt_axis,
        anchors=anchors,
        design_params=design_params,
        mach_count=len(mach_axis),
        altitude_count=len(alt_axis),
        derived_at_iso=_now_iso_utc(),
        derived_from=_resolve_aero_csv_paths(preset_id),
        success_count=success,
        failure_count=failure,
    )


def design_three_loop_schedule_q_normalised(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    zeta_inner: float = _DEFAULT_ZETA_INNER,
    loop_gain: float = _DEFAULT_LOOP_GAIN,
    split_ratio: float = _DEFAULT_SPLIT_RATIO,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> GainScheduleData:
    """Build a q-normalised three-loop schedule (Phase B — J-GS.QNORM.B).

    The q-normalised scheduler stores q-INVARIANT gain factors
    (``k_a*``, ``k_q*``, ``k_d*``, ``k_roll*``) per anchor where
    ``k_*_star = K_* · q_design`` and ``q_design = ½·ρ(altitude)·V(mach)²``
    is the dynamic pressure at the anchor's design point. At runtime the
    C++ POC ``QNormalisedThreeLoopScheduler::params_at`` divides ALL FOUR
    factors by ``max(q_dynamic_pa, kQFloorPa = 1 Pa)`` to recover the
    effective ``(K_a, K_q, K_d, K_roll)`` — see the round-trip property
    in ``core_cpp/tests/test_q_normalised_three_loop_scheduler.cpp``
    (``ParamsAtRecoversAnchorWhenQMatches``).

    Why bother (per ``docs/Q_NORMALISED_SCHEDULER_DESIGN.md`` §1 + §3):
    cruise / SAM / SRBM / HGV envelopes see ``q̄`` vary 30×–120× between
    adjacent anchors, so the classical scalar gains drift by the same
    factor — easily 4×–36× the per-anchor Lipschitz bound. Factoring out
    ``q_design`` flattens the stored schedule by ~50× and lets the runtime
    recover the physical gain by a single divide.

    Reuses ``design_three_loop_schedule`` for the pole-placement math
    (Rule #23 — only the post-process is new); failed anchors are
    preserved verbatim (Rule #38 honesty — no fake q-normalisation on a
    non-designable airframe).

    The returned ``GainScheduleData`` carries:

    * ``controller_kind = "three-loop-q-normalised"`` (discriminator on
      ``GainTableRef.controller_kind`` per Rule #14 schema parity)
    * anchors with BOTH classical ``(k_a, k_q, k_d, k_roll, moment_max)``
      AND q-invariant ``(k_a_star, k_q_star, k_d_star, k_roll_star)``
      populated, so JSON consumers can use either representation (Rule
      #38 — nothing hidden); the binary loader the embedded firmware
      will eventually consume reads only ``k_*_star``.

    NB on the brief vs the C++ POC: the prompt's per-anchor recipe wrote
    ``k_d_star = K_d`` (q-invariant, stored as-is) but the shipping C++
    POC at ``core_cpp/src/gnc/q_normalised_three_loop_scheduler.cpp:282-286``
    divides ALL FOUR factors by ``q_eff`` in ``params_at``, and the
    C++ POC's fixture ``mk_anchor`` multiplies ALL FOUR by ``q_design_pa``
    at construction. Phase B follows the C++ POC contract so Phase D can
    wire the autopilot without a parity adapter (Rule #15 root-cause —
    the runtime consumer is the authoritative truth). The discrepancy is
    documented in this docstring + the ``GainScheduleAnchor.k_d_star``
    field comment + the J-GS.QNORM.B closure note.

    @req SR-CTL-Q-NORMALISED-DESIGN-001 (planned — registered with
    Phase D autopilot wire-up alongside the existing
    ``SR-CTL-Q-NORMALISED-SCHED-001`` for the C++ POC)
    """
    import dataclasses  # noqa: PLC0415 (heavy-import locality)

    # 1. Run the classical pole-placement designer (Rule #23 reuse).
    classical = design_three_loop_schedule(
        preset_id,
        mach_grid,
        altitude_grid_m,
        zeta_inner=zeta_inner,
        loop_gain=loop_gain,
        split_ratio=split_ratio,
        delta_max_deg=delta_max_deg,
    )

    # 2. Post-process — multiply each successful anchor's four scalar
    # gains by ``q_design = ½·ρ(altitude)·V(mach)²``. Failed anchors are
    # preserved verbatim (no spurious q-normalisation on missing gains).
    # ρ(h) + a(h) come from the rocket's OWN atmosphere profile (Rule #108)
    # so the design-point q̄ matches the runtime the airframe flies.
    profile_id = _resolve_atmosphere_profile(preset_id)
    q_normalised_anchors: list[GainScheduleAnchor] = []
    for anchor in classical.anchors:
        if anchor.design_error is not None:
            q_normalised_anchors.append(anchor)
            continue

        # ``atmosphere_lookup`` reads ρ(h) + a(h) from the SAME frozen,
        # SHA-256-sealed profile the airframe flies at runtime (Rule #108
        # physical-truth single-source; Rule #23 one shared helper). Rule #18
        # derive-don't-declare — ``q_design`` derives from ``(mach,
        # altitude_m)`` + the profile table, not a literal or a scale-height
        # fit. ``V = mach · a(h)`` uses the table speed-of-sound at altitude,
        # not a fixed 340 m/s.
        v_anchor = anchor.mach * atmosphere_lookup.speed_of_sound(
            anchor.altitude_m, profile_id
        )
        q_design = atmosphere_lookup.q_bar(anchor.altitude_m, v_anchor, profile_id)

        # Rule #12 adversarial guard — sub-floor ``q_design`` (very high
        # altitude, very low Mach) is clamped to the same 1.0 Pa floor
        # the C++ POC enforces at runtime
        # (``q_normalised_three_loop_scheduler.cpp::kQFloorPa = 1 Pa``).
        # The Python design layer mirrors the runtime clamp so the
        # round-trip property holds in the degenerate corner: at
        # ``q_design < 1 Pa`` storing ``K * 1`` and dividing by
        # ``max(q_current, 1)`` still recovers ``K`` when ``q_current
        # = q_design = 1 Pa``.
        q_used = max(q_design, 1.0)

        # Q-normalisation contract (matches C++ POC ``mk_anchor`` helper
        # at ``core_cpp/tests/test_q_normalised_three_loop_scheduler.cpp``):
        # ALL FOUR physical gains are multiplied by ``q_used``. The 3-axis
        # ``moment_max`` (already the aero-derived authority
        # ``moment_max`` is the physical fin authority at this design point
        # (q̄·S·d·|Cm_δ|·δ_max). Unlike the four gains, it is NOT multiplied
        # by q_design because it represents a PHYSICAL LIMIT that scales
        # WITH q, not a controller gain that scales inversely. At runtime
        # it is bilinearly interpolated without q-division (the fins can
        # produce MORE moment at higher q, not less). Storing it directly
        # ensures the saturation clamp reflects the real authority envelope.
        moment_max_star = (
            tuple(float(m) for m in anchor.moment_max)
            if anchor.moment_max is not None
            else None
        )
        q_normalised_anchors.append(
            dataclasses.replace(
                anchor,
                k_a_star=(anchor.k_a or 0.0) * q_used,
                k_q_star=(anchor.k_q or 0.0) * q_used,
                k_d_star=(anchor.k_d or 0.0) * q_used,
                k_roll_star=(anchor.k_roll or 0.0) * q_used,
                moment_max_star=moment_max_star,
            )
        )

    # 3. Re-wrap in a fresh GainScheduleData carrying the new
    # controller_kind discriminator + the q-normalised anchors.
    # ``design_params`` records the q-normalisation context so the JSON
    # sidecar consumer (and the future CLI flag in Phase C) can see how
    # the schedule was built (Rule #38 — provenance preserved).
    design_params = dict(classical.design_params)
    design_params["controller_kind"] = "three-loop-q-normalised"
    design_params["q_floor_pa"] = 1.0  # mirrors C++ POC ``kQFloorPa``

    return dataclasses.replace(
        classical,
        controller_kind="three-loop-q-normalised",
        anchors=q_normalised_anchors,
        design_params=design_params,
    )


def design_hinf_schedule(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    dt: float = 0.01,
    q_attitude: float = 2.0,
    q_rate: float = 0.1,
    r_scale: float = 0.05,
    rho: float = 100.0,
    include_aero_stiffness: bool = False,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> GainScheduleData:
    """Build a 2-D (Mach × altitude) H∞ (LQG/LTR) schedule.

    Mirrors ``design_hinf`` per anchor: runs ``m13_py.design.design_lqg_ltr``
    on each (Ad, Bd) and stores the resulting LTI controller matrices
    (A_K, B_K, C_K, D_K). Per-anchor LQG/LTR convergence failures are
    recorded (Rule #38) — the schedule keeps going.
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)

    if not (0.01 <= q_attitude <= 1.0e4):
        raise ValueError(f"q_attitude {q_attitude} out of (0.01, 1e4]")
    if not (0.01 <= q_rate <= 1.0e4):
        raise ValueError(f"q_rate {q_rate} out of (0.01, 1e4]")
    if not (1.0e-4 <= r_scale <= 1.0e3):
        raise ValueError(f"r_scale {r_scale} out of (1e-4, 1e3]")
    if not (1.0e-3 <= rho <= 1.0e6):
        raise ValueError(f"rho {rho} out of (1e-3, 1e6]")
    if not (1.0e-6 <= dt <= 1.0):
        raise ValueError(f"dt {dt} out of (1e-6, 1]")

    mach_axis = _validate_grid(mach_grid, label="mach_grid")
    alt_axis = _validate_grid(altitude_grid_m, label="altitude_grid_m")

    design_params = {
        "controller_kind": "h-infinity",
        "dt": float(dt),
        "q_attitude": float(q_attitude),
        "q_rate": float(q_rate),
        "r_scale": float(r_scale),
        "rho": float(rho),
        "include_aero_stiffness": bool(include_aero_stiffness),
        "delta_max_deg": float(delta_max_deg),
    }

    C = np.eye(6)
    anchors: list[GainScheduleAnchor] = []
    success = failure = 0
    for mach in mach_axis:
        for alt in alt_axis:
            try:
                af = _build_airframe_at_point(preset_id, mach, alt)
                Ad, Bd = _attitude_state_space(af, dt, include_aero_stiffness)
                spec = m13_py.design.LtrSpec()
                spec.A = Ad
                spec.B = Bd
                spec.C = C
                spec.Q_lqr = np.diag(
                    [q_attitude, q_attitude, q_attitude,
                     q_rate, q_rate, q_rate])
                spec.R_lqr = r_scale * np.eye(3)
                spec.Q_w = 0.01 * np.eye(6)
                spec.R_v = 0.1 * np.eye(6)
                spec.rho = float(rho)
                res = m13_py.design.design_lqg_ltr(spec)
                K = np.asarray(res.K)
                L = np.asarray(res.L)
                A_K = Ad - Bd @ K - L @ C
                B_K = L
                C_K = -K
                D_K = np.zeros((3, 6))
            except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in anchor.design_error + failure count, surfaced to the consumer
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=0.0,
                    design_error=f"{type(exc).__name__}: {exc}",
                ))
                failure += 1
                continue
            anchors.append(GainScheduleAnchor(
                mach=float(mach), altitude_m=float(alt),
                dynamic_pressure_pa=float(af.q_bar_pa),
                A_K=_to_python_list_2d(A_K),
                B_K=_to_python_list_2d(B_K),
                C_K=_to_python_list_2d(C_K),
                D_K=_to_python_list_2d(D_K),
            ))
            success += 1

    return GainScheduleData(
        preset_id=preset_id,
        controller_kind="h-infinity",
        mach_axis=mach_axis,
        altitude_axis_m=alt_axis,
        anchors=anchors,
        design_params=design_params,
        mach_count=len(mach_axis),
        altitude_count=len(alt_axis),
        derived_at_iso=_now_iso_utc(),
        derived_from=_resolve_aero_csv_paths(preset_id),
        success_count=success,
        failure_count=failure,
    )


def design_smc_schedule(
    preset_id: str,
    mach_grid: list[float],
    altitude_grid_m: list[float],
    *,
    dt: float = 0.01,
    lambda_surface: float = 5.0,
    k_frac: float = 0.6,
    eta_frac: float = 0.4,
    phi: float = 1.0,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
) -> GainScheduleData:
    """Build a 2-D (Mach × altitude) sliding-mode-control gain schedule.

    Mirrors ``design_smc`` per anchor: at each (mach, alt) point, derive the
    airframe (``_build_airframe_at_point``), read the real per-axis moment
    authority (``_moment_authority``), and size the robust gain ``K`` and the
    reaching gain ``eta`` as a FRACTION of that authority — the SAME scaling
    ``design_smc`` uses at its single design point. The boundary-layer ``Phi``
    is the operator's chattering knob (constant across the grid). The sliding
    manifold ``Lambda`` and the saturation policy ``moment_max`` are NOT
    scheduled (static construction-time params), so they are not stored per
    anchor. Per-anchor design failures are recorded (Rule #38) — the rest of
    the grid still builds.
    """
    if not (0.5 <= lambda_surface <= 100.0):
        raise ValueError(
            f"lambda_surface {lambda_surface} out of [0.5, 100]")
    if not (0.01 <= k_frac <= 5.0):
        raise ValueError(f"k_frac {k_frac} out of [0.01, 5]")
    if not (0.0 < eta_frac <= 5.0):
        raise ValueError(f"eta_frac {eta_frac} out of (0, 5]")
    if not (0.0 < phi <= 10.0):
        raise ValueError(f"phi {phi} out of (0, 10]")
    if not (1.0e-6 <= dt <= 1.0):
        raise ValueError(f"dt {dt} out of (1e-6, 1]")

    mach_axis = _validate_grid(mach_grid, label="mach_grid")
    alt_axis = _validate_grid(altitude_grid_m, label="altitude_grid_m")

    design_params = {
        "controller_kind": "sliding-mode-control",
        "dt": float(dt),
        "lambda_surface": float(lambda_surface),
        "k_frac": float(k_frac),
        "eta_frac": float(eta_frac),
        "phi": float(phi),
        "delta_max_deg": float(delta_max_deg),
    }

    anchors: list[GainScheduleAnchor] = []
    success = failure = 0
    for mach in mach_axis:
        for alt in alt_axis:
            try:
                af = _build_airframe_at_point(preset_id, mach, alt)
                roll_mm, pitch_mm = _moment_authority(af, delta_max_deg)
                if not (math.isfinite(roll_mm) and math.isfinite(pitch_mm)):
                    raise ValueError("non-finite moment authority")
                if roll_mm <= 0.0 or pitch_mm <= 0.0:
                    raise ValueError(
                        f"non-positive moment authority "
                        f"(roll={roll_mm}, pitch={pitch_mm})")
            except Exception as exc:  # allow-silent-except: Rule #38 honest report — failure recorded in anchor.design_error + failure count, surfaced to the consumer
                anchors.append(GainScheduleAnchor(
                    mach=float(mach), altitude_m=float(alt),
                    dynamic_pressure_pa=0.0,
                    design_error=f"{type(exc).__name__}: {exc}",
                ))
                failure += 1
                continue
            smc_K = (k_frac * lambda_surface,
                     k_frac * lambda_surface,
                     k_frac * lambda_surface)
            smc_Phi = (float(phi), float(phi), float(phi))
            smc_eta = eta_frac * lambda_surface
            anchors.append(GainScheduleAnchor(
                mach=float(mach), altitude_m=float(alt),
                dynamic_pressure_pa=float(af.q_bar_pa),
                smc_K=smc_K,
                smc_Phi=smc_Phi,
                smc_eta=smc_eta,
            ))
            success += 1

    return GainScheduleData(
        preset_id=preset_id,
        controller_kind="sliding-mode-control",
        mach_axis=mach_axis,
        altitude_axis_m=alt_axis,
        anchors=anchors,
        design_params=design_params,
        mach_count=len(mach_axis),
        altitude_count=len(alt_axis),
        derived_at_iso=_now_iso_utc(),
        derived_from=_resolve_aero_csv_paths(preset_id),
        success_count=success,
        failure_count=failure,
    )


# ── JSON sidecar serialisation (consumed by tools/build_gain_schedule.py) ───
def schedule_to_json_dict(schedule: GainScheduleData) -> dict:
    """Convert a ``GainScheduleData`` to a JSON-serialisable dict.

    The shape MUST match the sidecar contract documented in
    ``GAIN_SCHEDULING_PLAN.md`` §3 J-GS.1.5 (snake_case + unit suffixes +
    ``derived: true`` marker + ``derived_from`` + ``derived_at``).
    The ``anchors`` list is row-major (``[i_mach * altitude_count + i_alt]``)
    matching the binary loader's layout (``gain_table.hpp``).
    """
    anchors_json: list[dict] = []
    n_alt = schedule.altitude_count
    for idx, a in enumerate(schedule.anchors):
        i_mach = idx // n_alt
        i_alt = idx % n_alt
        entry: dict = {
            "i_mach": i_mach,
            "i_alt": i_alt,
            "mach": a.mach,
            "altitude_m": a.altitude_m,
            "dynamic_pressure_pa": a.dynamic_pressure_pa,
        }
        if a.K is not None:
            entry["K"] = a.K
        if a.P is not None:
            entry["P"] = a.P
        if a.A is not None:
            entry["A"] = a.A
        if a.B is not None:
            entry["B"] = a.B
        if a.K is not None and a.moment_max is not None:
            entry["moment_max_nm"] = list(a.moment_max)
        if a.k_a is not None:
            entry["k_a"] = a.k_a
            entry["k_q"] = a.k_q
            entry["k_d"] = a.k_d
            entry["k_roll"] = a.k_roll
            entry["moment_max"] = list(a.moment_max) if a.moment_max else None
        # Q-normalised factors (J-GS.QNORM.B). Emitted ALONGSIDE the
        # classical ``k_a``/``k_q``/``k_d``/``k_roll`` on a
        # ``three-loop-q-normalised`` schedule, so the JSON sidecar
        # carries both representations and the binary loader / future
        # firmware path can pick the q-invariant fields without losing
        # the classical reference (Rule #38).
        if a.k_a_star is not None:
            entry["k_a_star"] = a.k_a_star
            entry["k_q_star"] = a.k_q_star
            entry["k_d_star"] = a.k_d_star
            entry["k_roll_star"] = a.k_roll_star
            entry["moment_max_star"] = (
                list(a.moment_max_star) if a.moment_max_star else None
            )
        if a.A_K is not None:
            entry["A_K"] = a.A_K
            entry["B_K"] = a.B_K
            entry["C_K"] = a.C_K
            entry["D_K"] = a.D_K
        # Sliding-mode-control scheduled gains (J-R-CTRL-1-WIRE-smc).
        if a.smc_K is not None:
            entry["smc_K"] = list(a.smc_K)
            entry["smc_Phi"] = list(a.smc_Phi) if a.smc_Phi else None
            entry["smc_eta"] = a.smc_eta
        # PID-cascade scheduled gains (J-R-CTRL-1-WIRE-pid-cascade). The 12
        # scalars round-trip to ``PidCascadeGainSet`` via the loader's
        # ``_build_pid_cascade_scheduler``; ``pid_kp_rate_pitch`` is the
        # discriminator field the JSON consumer keys on.
        if a.pid_kp_rate_pitch is not None:
            entry["pid_kp_rate_pitch"] = a.pid_kp_rate_pitch
            entry["pid_ki_rate_pitch"] = a.pid_ki_rate_pitch
            entry["pid_kd_rate_pitch"] = a.pid_kd_rate_pitch
            entry["pid_kp_rate_yaw"] = a.pid_kp_rate_yaw
            entry["pid_ki_rate_yaw"] = a.pid_ki_rate_yaw
            entry["pid_kd_rate_yaw"] = a.pid_kd_rate_yaw
            entry["pid_kp_rate_roll"] = a.pid_kp_rate_roll
            entry["pid_ki_rate_roll"] = a.pid_ki_rate_roll
            entry["pid_kd_rate_roll"] = a.pid_kd_rate_roll
            entry["pid_k_att_pitch"] = a.pid_k_att_pitch
            entry["pid_k_att_yaw"] = a.pid_k_att_yaw
            entry["pid_k_att_roll"] = a.pid_k_att_roll
        if a.design_error is not None:
            entry["design_error"] = a.design_error
        anchors_json.append(entry)

    # Atmosphere provenance (J-ATM-UNIFY.4.4, Rule #36/#67): stamp the profile
    # the design's q̄/Mach were computed against + its committed SHA-256 seal, so
    # a run can detect a schedule built against a since-changed climatology
    # (Rule #68) and warn on a profile mismatch (J-ATM-UNIFY.4.5). Resolved from
    # the SAME preset the airframe was linearised at — deterministic (Rule #20),
    # and the profile was already seal-verified when the airframe loaded it.
    _profile_id = _resolve_atmosphere_profile(schedule.preset_id)
    return {
        "schema_version": schedule.format_version,
        "preset_id": schedule.preset_id,
        "atmosphere_profile_id": _profile_id,
        "atmosphere_profile_sha256": atmosphere_lookup.profile_sha256(_profile_id),
        "controller_kind": schedule.controller_kind,
        "mach_axis": schedule.mach_axis,
        "altitude_axis_m": schedule.altitude_axis_m,
        "mach_count": schedule.mach_count,
        "altitude_count": schedule.altitude_count,
        "anchor_count": len(schedule.anchors),
        "success_count": schedule.success_count,
        "failure_count": schedule.failure_count,
        "design_params": schedule.design_params,
        "design_source_sha256": schedule.design_source_sha256 or None,
        "derived": True,
        "derived_at": schedule.derived_at_iso,
        "derived_by": "tools/build_gain_schedule.py",
        "derived_from": schedule.derived_from,
        "anchors": anchors_json,
    }


# ═════════════════════════════════════════════════════════════════════════
# J-MARGINS-MIGRATE — Phase A: vehicle stability sweep
# (STABILITY_MARGINS_MIGRATION_PLAN.md §A). GM/PM across a Mach sweep of
# the VEHICLE'S OWN linearised airframe with the OPERATOR'S controller
# gains (Rule #100/#101 — same wire shape as the run request). The open
# loop is broken at the PLANT (pitch-moment) input; the pitch axis is the
# analysed SISO channel (symmetric airframe ⇒ yaw is identical; roll has
# no aero stiffness on these airframes).
# ═════════════════════════════════════════════════════════════════════════

_JACKSON_GM_DB = 6.0    # Jackson §VII gain-margin floor (dB)
_JACKSON_PM_DEG = 30.0  # Jackson §VII phase-margin floor (deg)
_SWEEP_DT_S = 0.01      # runtime autopilot tick (LPF/legacy-alpha conversions)

# Backends whose linearisation is a documented approximation (Rule #34 —
# the note travels on the wire so the UI can label the estimate honestly).
_APPROX_LINEARIZATION_NOTES: dict[str, str] = {
    "linear-mpc": (
        "approximate-linearization: unconstrained receding-horizon MPC "
        "approximated by its infinite-horizon LQR equivalent (same Q/R)."
    ),
    "three-loop": (
        "approximate-linearization: accel-error lead term ε̇ uses the "
        "dominant α-path only (fin direct-lift rate dropped to keep the "
        "loop feedthrough-free)."
    ),
    "sliding-mode-control": (
        "approximate-linearization: boundary-layer equivalent control "
        "(sat(s/Φ)≈s/Φ) — valid inside the boundary layer only."
    ),
}


@dataclass(frozen=True)
class StabilitySweepPoint:
    """GM/PM at one (Mach, altitude) flight point. ``gm_db``/``pm_deg`` are
    ``None`` when no crossover exists (infinite margin — honest absence,
    Rule #36; the wire layer maps None → the 1e308 sentinel)."""
    mach: float
    altitude_m: float
    gm_db: Optional[float]
    pm_deg: Optional[float]
    gm_found: bool
    pm_found: bool
    gm_omega_rad_s: float
    pm_omega_rad_s: float


@dataclass(frozen=True)
class StabilitySweepResult:
    """Full sweep verdict (plan §A.2). ``meets_jackson`` is computed over
    FOUND margins only; a point with no crossover does not fail the gate
    (infinite margin) but ``all_crossovers_found`` reports it."""
    preset_id: str
    control_backend: str
    points: list[StabilitySweepPoint]
    worst_gm_mach: Optional[float]
    worst_gm_db: Optional[float]
    worst_gm_altitude_m: Optional[float]
    worst_pm_mach: Optional[float]
    worst_pm_deg: Optional[float]
    worst_pm_altitude_m: Optional[float]
    meets_jackson: bool
    all_crossovers_found: bool
    notes: list[str]
    mass_kg: float
    iyy_kgm2: float


def linearize_vehicle_sweep(
    preset_id: str,
    *,
    flight_points: Optional[list[tuple[float, float]]] = None,
    altitude_m: float = 5000.0,
) -> list[AirframeModel]:
    """Linearise the vehicle at each (Mach, altitude) point (plan §A.1).

    Thin loop over ``_build_airframe_at_point`` (Rule #23). When
    ``flight_points`` is None the sweep grid defaults to the vehicle's OWN
    aero-CSV Mach axis at the fixed ``altitude_m`` — the Mach stations the
    CFD/catalog data actually covers (Rule #37 input-derived; no invented
    grid). Deterministic (Rule #20): no sim, no RNG.
    """
    if flight_points is None:
        yaml_path = _catalog_yaml_path(preset_id)
        block = _read_aero_block(yaml_path)
        if not block:
            raise ValueError(
                f"'{preset_id}': no v2 aero block in {yaml_path} — cannot "
                "derive the sweep Mach grid from the vehicle's own tables")
        aero = _load_aero_coeffs_csv(
            (yaml_path.parent / block["aero_coeffs_csv"]).resolve())
        _a_h = atmosphere_lookup.speed_of_sound(
            altitude_m, _resolve_atmosphere_profile(preset_id))
        flight_points = [
            (float(m), float(altitude_m))
            for m in aero.mach_axis
            if float(m) * _a_h >= 1.0
        ]
    if not flight_points:
        raise ValueError(
            f"'{preset_id}': empty flight_points — nothing to linearise")
    out: list[AirframeModel] = []
    for pt in flight_points:
        mach, alt = float(pt[0]), float(pt[1])
        out.append(_build_airframe_at_point(preset_id, mach, alt))
    return out


def _pitch_plant(af: AirframeModel, tau_servo_s: Optional[float]):
    """Continuous SISO pitch plant; input u = commanded pitch moment (N·m).

    States ``[α, q, θ]`` (+ delivered-moment servo state ``M`` when the
    catalog carries a fin-servo lag — the actuator pole is part of the
    physical loop, Rule #18). Outputs ``y = [θ, q, α, a_z]`` — everything a
    controller may measure. The fin direct-lift path (``z_δ``) enters via
    δ = M / (m_δ·Iyy) when a servo state exists; without a servo state the
    direct-lift feedthrough is dropped to keep D = 0 (the composite loop
    must be strictly proper for the margin solver).
    """
    import numpy as np  # noqa: PLC0415 (design-time only)
    iyy = af.iyy_kgm2
    vel = af.velocity_mps
    m_delta_dim = af.m_delta * iyy  # N·m of pitch moment per rad of fin
    # direct lift (m/s² of a_z) per N·m of delivered moment
    dl = af.z_delta / m_delta_dim if abs(m_delta_dim) > 1e-12 else 0.0
    with_servo = tau_servo_s is not None and tau_servo_s > 0.0
    n = 4 if with_servo else 3
    A = np.zeros((n, n))
    B = np.zeros((n, 1))
    A[0, 0] = af.z_alpha
    A[0, 1] = 1.0
    A[1, 0] = af.m_alpha
    A[1, 1] = af.m_q
    A[2, 1] = 1.0
    C = np.zeros((4, n))
    C[0, 2] = 1.0            # θ
    C[1, 1] = 1.0            # q
    C[2, 0] = 1.0            # α
    C[3, 0] = af.l_alpha     # a_z ≈ l_α·α (+ direct lift below)
    if with_servo:
        tau = float(tau_servo_s)
        A[0, 3] = dl / vel        # α̇ += (z_δ/V)·δ
        A[1, 3] = 1.0 / iyy       # q̇ += M/Iyy
        A[3, 3] = -1.0 / tau      # Ṁ = (u − M)/τ
        B[3, 0] = 1.0 / tau
        C[3, 3] = dl              # a_z += z_δ·δ
    else:
        B[0, 0] = 0.0             # direct lift dropped (strictly proper)
        B[1, 0] = 1.0 / iyy
    return A, B, C


def _param_f(params, name: str, default: float) -> float:
    """Read an optional float field off a ControlParams-like object."""
    v = getattr(params, name, None)
    if v is None:
        return float(default)
    f = float(v)
    if not math.isfinite(f):
        raise ValueError(f"control_params.{name}: non-finite value {v!r}")
    return f


def _rate_lpf_omega_c(params) -> float:
    """Continuous-equivalent gyro-LPF pole of ``PIDCascadeAutopilot``.

    Runtime (control.cpp): cutoff_hz > 0 ⇒ dt-aware pole 2π·fc; else the
    legacy fixed alpha (default 0.7) whose continuous pole at the runtime
    tick is −ln(1−α)/dt. α ≥ 1 would be an instantaneous filter — clamp to
    a very fast (effectively transparent) pole rather than divide by zero.
    """
    fc = _param_f(params, "omega_lpf_cutoff_hz", 0.0)
    if fc > 0.0:
        return 2.0 * math.pi * fc
    alpha = _param_f(params, "omega_lpf_alpha", 0.7)
    if alpha >= 1.0:
        return 10.0 / _SWEEP_DT_S
    if alpha <= 0.0:
        raise ValueError(
            f"omega_lpf_alpha={alpha} disables the gyro feedback entirely "
            "— margins undefined")
    return -math.log(1.0 - alpha) / _SWEEP_DT_S


def _pid_cascade_controller(af: AirframeModel, params):
    """Linearised ``PIDCascadeAutopilot`` pitch channel (θ_cmd = 0).

    Mirrors control.cpp:280+ exactly in the linear regime: leaky attitude
    integrator, rate LPF on the gyro, rate PI, raw-error derivative.
    Controller states ``[x_a, x_f, x_i]`` (attitude integral, filtered
    rate, rate integral); inputs ``y = [θ, q, α, a]``; output M_cmd.
    """
    import numpy as np  # noqa: PLC0415
    kp = _param_f(params, "kp_pitch", _param_f(params, "pid_kp", 0.30))
    ki = _param_f(params, "ki_pitch", _param_f(params, "pid_ki", 0.05))
    kd = _param_f(params, "kd_pitch", _param_f(params, "pid_kd", 0.005))
    k_att = _param_f(params, "k_att_pitch", 4.0)
    k_att_i = _param_f(params, "k_att_i_pitch", 0.0)
    leak = 2.0 * math.pi * _param_f(params, "att_integrator_leak_hz", 0.0)
    wc = _rate_lpf_omega_c(params)

    # states [x_a, x_f, x_i]; err_att = −θ; ω_cmd = K_att·err + K_att_i·x_a
    # e = ω_cmd − x_f;  ė = −K_att·q + K_att_i·(−θ − λ·x_a)? No:
    # ẋ_a = err − λ·x_a = −θ − λ·x_a  ⇒  ė = −K_att·q + K_att_i·ẋ_a − ẋ_f
    A_c = np.array([
        [-leak, 0.0, 0.0],           # ẋ_a = −θ − λ·x_a  (+B θ term)
        [0.0, -wc, 0.0],             # ẋ_f = ω_c·(q − x_f)  (+B q term)
        [k_att_i, -1.0, 0.0],        # ẋ_i = e = −K_att·θ + K_att_i·x_a − x_f
    ])
    # NOTE row 3: e = −K_att·θ + K_att_i·x_a − x_f (err_att = −θ ⇒ the
    # attitude-integral CONTRIBUTION to ω_cmd is +K_att_i·x_a).
    B_c = np.zeros((3, 4))
    B_c[0, 0] = -1.0                 # ẋ_a ← −θ
    B_c[1, 1] = wc                   # ẋ_f ← ω_c·q
    B_c[2, 0] = -k_att               # ẋ_i ← −K_att·θ
    # ė = −K_att·q + K_att_i·(−θ − λ·x_a) − ω_c·(q − x_f)
    # M = Kp·e + Ki·x_i + Kd·ė
    C_c = np.array([[
        kp * k_att_i - kd * k_att_i * leak,   # x_a
        -kp + kd * wc,                        # x_f
        ki,                                   # x_i
    ]])
    D_c = np.zeros((1, 4))
    D_c[0, 0] = -kp * k_att - kd * k_att_i    # θ
    D_c[0, 1] = kd * (-k_att - wc)            # q
    return A_c, B_c, C_c, D_c


def _three_loop_controller(af: AirframeModel, params):
    """Linearised runtime ``ThreeLoopAutopilot`` pitch channel (a_cmd = 0).

    Mirrors three_loop_autopilot.cpp:193+ in the moment domain:
    q_cmd = −(K_a·ε + K_i_a·x_I + K_a·T_a·ε̇), M = K_q·(q_cmd − q) − K_d·q
    with ε = −a. The lead ε̇ keeps only the dominant α-path
    (ε̇ ≈ −l_α·(z_α·α + q)) — Rule #34 note travels on the result.
    """
    import numpy as np  # noqa: PLC0415
    k_a = _param_f(params, "three_loop_k_a", 1.0)
    k_q = _param_f(params, "three_loop_k_q", 1.0)
    k_d = _param_f(params, "three_loop_k_d", 0.5)
    k_i_a = _param_f(params, "three_loop_k_i_a", 0.0)
    t_a = _param_f(params, "three_loop_t_a", 0.0)

    # state [x_I]: ẋ_I = ε = −a
    A_c = np.zeros((1, 1))
    B_c = np.zeros((1, 4))
    B_c[0, 3] = -1.0
    # M = K_q·q_cmd − (K_q + K_d)·q
    #   q_cmd = K_a·a − K_i_a·x_I − K_a·T_a·ε̇,  ε̇ ≈ −l_α·(z_α·α + q)
    C_c = np.array([[-k_q * k_i_a]])
    D_c = np.zeros((1, 4))
    D_c[0, 3] = k_q * k_a                                  # a
    D_c[0, 1] = -(k_q + k_d) + k_q * k_a * t_a * af.l_alpha  # q (lead)
    D_c[0, 2] = k_q * k_a * t_a * af.l_alpha * af.z_alpha    # α (lead)
    return A_c, B_c, C_c, D_c


def _state_feedback_controller(k_theta: float, k_omega: float):
    """Static full-state-feedback pitch law M = −k_θ·θ − k_ω·q."""
    import numpy as np  # noqa: PLC0415
    A_c = np.zeros((0, 0))
    B_c = np.zeros((0, 4))
    C_c = np.zeros((1, 0))
    D_c = np.zeros((1, 4))
    D_c[0, 0] = -k_theta
    D_c[0, 1] = -k_omega
    return A_c, B_c, C_c, D_c


def _dare_pitch_gains(Ad, Bd, Q, R) -> tuple[float, float]:
    """Pitch-row (k_θ, k_ω) from the discrete DARE on the 6-state plant."""
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    res = m13_py.math.solve_dare(Ad, Bd, Q, R, m13_py.math.DareOptions())
    if not res.converged:
        raise ValueError("DARE failed to converge for the sweep plant")
    import numpy as np  # noqa: PLC0415
    K = np.asarray(res.K)
    # x = [δθ_r, δθ_p, δθ_y, ω_r, ω_p, ω_y]; u pitch row = 1
    return float(K[1, 1]), float(K[1, 4])


def _lqr_family_gains(preset_id: str, params, af_grid_point: AirframeModel,
                      *, backend: str) -> tuple[float, float]:
    """Runtime-faithful LQR/linear-MPC/SDRE pitch gains (gnc_factories parity).

    * PINNED weights (operator lqr_q_diag / lqr_r_diag) → the runtime uses
      ``LqrControllerParams::make_default`` (GENERIC unit-inertia plant)
      with the operator's Q/R — mirror that exactly.
    * UNPINNED → ``design_lqr(preset)`` (airframe 6-state plant, tracker
      weights) — mirror ``gnc_factories._make_attitude_designed``.
    * SDRE re-solves pointwise → DARE on THIS Mach point's plant with the
      operator (or C++ default) weight vectors.
    """
    import numpy as np  # noqa: PLC0415
    if backend == "sdre":
        q_att = getattr(params, "sdre_q_attitude", None) or [10.0, 10.0, 10.0]
        q_rate = getattr(params, "sdre_q_rate", None) or [1.0, 1.0, 1.0]
        r_ctl = getattr(params, "sdre_r_control", None) or [1.0, 1.0, 1.0]
        Ad, Bd = _attitude_state_space(af_grid_point, _SWEEP_DT_S, False)
        Q = np.diag([float(q_att[0]), float(q_att[1]), float(q_att[2]),
                     float(q_rate[0]), float(q_rate[1]), float(q_rate[2])])
        R = np.diag([float(r_ctl[0]), float(r_ctl[1]), float(r_ctl[2])])
        return _dare_pitch_gains(Ad, Bd, Q, R)

    q_diag = getattr(params, "lqr_q_diag", None)
    r_diag = getattr(params, "lqr_r_diag", None)
    if q_diag is not None or r_diag is not None:
        # runtime pinned path: generic unit-inertia plant + operator weights
        dt = _SWEEP_DT_S
        Ad = np.eye(6)
        Ad[0:3, 3:6] = dt * np.eye(3)
        Bd = np.zeros((6, 3))
        Bd[3:6, 0:3] = dt * np.eye(3)
        Q = np.diag([float(x) for x in q_diag]) if q_diag is not None \
            else np.diag([2.0, 2.0, 2.0, 1.0, 1.0, 1.0])
        R = np.diag([float(x) for x in r_diag]) if r_diag is not None \
            else 0.1 * np.eye(3)
        return _dare_pitch_gains(Ad, Bd, Q, R)

    # unpinned: design-from-aero at the vehicle's design point
    p, _af = design_lqr(preset_id, dt=_SWEEP_DT_S)
    return _dare_pitch_gains(np.asarray(p.A), np.asarray(p.B),
                             np.asarray(p.Q), np.asarray(p.R))


def _smc_gains(params) -> tuple[float, float]:
    """Boundary-layer equivalent SMC pitch feedback slopes (per Iyy).

    v = −Λ·ω − (K/Φ + η)·(ω + Λ·θ) ⇒ per-inertia gains
    k_θ' = (K/Φ + η)·Λ, k_ω' = Λ + K/Φ + η;  M = Iyy·v.
    """
    lam = 5.0  # sliding-manifold slope (design_smc default; not on wire)
    k = _param_f(params, "smc_k_pitch", 0.6 * lam)
    phi = _param_f(params, "smc_phi_pitch", 1.0)
    eta = _param_f(params, "smc_eta", 0.4 * lam)
    if phi <= 0.0:
        raise ValueError(f"smc_phi_pitch={phi} must be > 0")
    reach = k / phi + eta
    return reach * lam, lam + reach


def _hinf_pitch_controller(preset_id: str):
    """Pitch slice of the design-point H∞ (LQG/LTR) compensator.

    ``design_hinf`` builds a DISCRETE (Euler) 6-state compensator; the
    pitch channel is the block-decoupled slice at indices [1, 4]
    (δθ_pitch, ω_pitch). Convert back to continuous with the same Euler
    map the synthesis used (A_c = (A_K − I)/dt, B_c = B_K/dt).
    """
    import numpy as np  # noqa: PLC0415
    p, _af = design_hinf(preset_id, dt=_SWEEP_DT_S)
    idx = [1, 4]
    A_K = np.asarray(p.A_K)
    B_K = np.asarray(p.B_K)
    C_K = np.asarray(p.C_K)
    dt = _SWEEP_DT_S
    A2 = (A_K[np.ix_(idx, idx)] - np.eye(2)) / dt
    B2 = B_K[np.ix_(idx, idx)] / dt          # inputs: measured [θ, q]
    C2 = C_K[np.ix_([1], idx)]               # pitch moment row
    # remap inputs to y = [θ, q, α, a]
    B_c = np.zeros((2, 4))
    B_c[:, 0] = B2[:, 0]
    B_c[:, 1] = B2[:, 1]
    D_c = np.zeros((1, 4))
    return A2, B_c, C2, D_c


class _NullParams:
    """getattr-always-None stand-in when control_params is absent."""
    def __getattr__(self, _name):  # noqa: D105
        return None


def _open_loop_for_backend(
    preset_id: str,
    af: AirframeModel,
    control_backend: str,
    params,
    tau_servo_s: Optional[float],
    *,
    _hinf_cache: Optional[dict] = None,
    _sf_cache: Optional[dict] = None,
    scheduled_lqr_gain: Optional[tuple[float, float]] = None,
):
    """Composite open-loop (A, B, C, D) broken at the plant moment input.

    Returns the NEGATIVE return-ratio realisation: L(s) = C·(sI−A)⁻¹·B is
    the classical loop transfer whose GM/PM the C++ margin solver measures
    (the controllers implement negative feedback internally; negating the
    controller output row recovers the standard convention).
    """
    import numpy as np  # noqa: PLC0415
    A_p, B_p, C_p = _pitch_plant(af, tau_servo_s)

    def state_feedback_controller(backend: str, *, use_cache: bool = True):
        if backend == "lqr" and scheduled_lqr_gain is not None:
            return _state_feedback_controller(*scheduled_lqr_gain)
        cache_key = backend
        if use_cache and _sf_cache is not None and cache_key in _sf_cache:
            k_theta, k_omega = _sf_cache[cache_key]
        else:
            k_theta, k_omega = _lqr_family_gains(
                preset_id, params, af, backend=backend)
            if use_cache and _sf_cache is not None:
                _sf_cache[cache_key] = (k_theta, k_omega)
        return _state_feedback_controller(k_theta, k_omega)

    def sliding_mode_controller():
        k_th_per_i, k_om_per_i = _smc_gains(params)
        return _state_feedback_controller(
            af.iyy_kgm2 * k_th_per_i, af.iyy_kgm2 * k_om_per_i)

    def h_infinity_controller():
        if _hinf_cache is not None and "ctl" in _hinf_cache:
            return _hinf_cache["ctl"]
        ctl = _hinf_pitch_controller(preset_id)
        if _hinf_cache is not None:
            _hinf_cache["ctl"] = ctl
        return ctl

    def unavailable_dynamic_inversion():
        # A continuous-time cast of the INDI incremental law (u̇ = (1/dt)·
        # (ν−ω̇_f)) mis-reports the discrete loop as unstable — showing an
        # operator wildly wrong margins is worse than honest absence
        # (Rule #36/#38). A faithful z-domain margin analysis is tracked in
        # MOCK_DEBT::margins-indi-discrete-linearization.
        raise ValueError(
            "dynamic-inversion (INDI) has no faithful continuous-time "
            "linearisation yet — stability margins unavailable "
            "(MOCK_DEBT::margins-indi-discrete-linearization)")

    controller_builders = {
        "pid-cascade": lambda: _pid_cascade_controller(af, params),
        "three-loop": lambda: _three_loop_controller(af, params),
        "lqr": lambda: state_feedback_controller("lqr"),
        "linear-mpc": lambda: state_feedback_controller("linear-mpc"),
        "sdre": lambda: state_feedback_controller("sdre", use_cache=False),
        "sliding-mode-control": sliding_mode_controller,
        "h-infinity": h_infinity_controller,
        "dynamic-inversion": unavailable_dynamic_inversion,
    }
    builder = controller_builders.get(control_backend)
    if builder is None:
        raise ValueError(
            f"control backend '{control_backend}' has no linearisation — "
            "stability margins are undefined for it (passthrough has no "
            "feedback loop at all)")
    ctl = builder()

    A_c, B_c, C_c, D_c = ctl
    n_p = A_p.shape[0]
    n_c = A_c.shape[0]
    A = np.zeros((n_p + n_c, n_p + n_c))
    A[:n_p, :n_p] = A_p
    if n_c:
        A[n_p:, :n_p] = B_c @ C_p
        A[n_p:, n_p:] = A_c
    B = np.zeros((n_p + n_c, 1))
    B[:n_p, 0] = B_p[:, 0]
    C = np.zeros((1, n_p + n_c))
    C[0, :n_p] = (D_c @ C_p)[0, :]
    if n_c:
        C[0, n_p:] = C_c[0, :]
    # Negate → classical positive return-ratio L(s) for the margin solver.
    return A, B, -C


def vehicle_stability_sweep(
    preset_id: str,
    control_backend: str,
    control_params=None,
    *,
    flight_points: Optional[list[tuple[float, float]]] = None,
    altitude_m: float = 5000.0,
    omega_grid: tuple[float, float, int] = (0.05, 5000.0, 600),
    lqr_gain_table_bytes: Optional[bytes] = None,
) -> StabilitySweepResult:
    """GM/PM sweep of the vehicle + operator controller (plan §A.2).

    Deterministic (Rule #20): fixed ω grid, no sim, no RNG; the same
    request always returns bit-identical margins. Fail-loud (Rule #13):
    passthrough / unknown backends raise ValueError.
    """
    if m13_py is None:  # pragma: no cover
        raise RuntimeError("m13_py bindings unavailable")
    import numpy as np  # noqa: PLC0415

    if control_backend not in gnc_factories.RUNNABLE_CONTROL_BACKENDS:
        raise ValueError(
            f"unknown control backend '{control_backend}' — expected one of "
            f"{sorted(gnc_factories.RUNNABLE_CONTROL_BACKENDS)}")
    params = control_params if control_params is not None else _NullParams()

    lqr_scheduler = None
    if lqr_gain_table_bytes is not None:
        if control_backend != "lqr":
            raise ValueError("lqr_gain_table_bytes supplied for a non-LQR backend")
        from . import gain_schedule_loader as _gsl  # noqa: PLC0415
        artifact = _gsl.decode_lqr_artifact(lqr_gain_table_bytes)
        if artifact.vehicle_id != preset_id:
            raise ValueError(
                f"JGTB vehicle_id {artifact.vehicle_id!r} does not match "
                f"lineage preset {preset_id!r}")
        # Do not trust self-declared model/limits merely because their CRC is
        # valid. Re-derive every stamped anchor from the live catalog sources
        # and the explicit v2 synthesis knobs, then compare the matrices and
        # saturation authority that the board will execute.
        delta_max_deg = math.degrees(artifact.design_delta_max_rad)
        for index, anchor in enumerate(artifact.anchors):
            expected_af = _build_airframe_at_point(
                preset_id, anchor.mach, anchor.altitude_m)
            expected_A, expected_B = _attitude_state_space(
                expected_af, artifact.design_dt_s,
                artifact.include_aero_stiffness)
            expected_moment = np.asarray(
                _moment_authority(expected_af, delta_max_deg),
                dtype=np.float64)
            expected_moment = np.asarray(
                [expected_moment[0], expected_moment[1], expected_moment[1]])
            if not np.allclose(anchor.A, expected_A, rtol=1.0e-12, atol=1.0e-14):
                raise ValueError(
                    f"JGTB anchor[{index}] A does not match live vehicle sources")
            if not np.allclose(anchor.B, expected_B, rtol=1.0e-12, atol=1.0e-14):
                raise ValueError(
                    f"JGTB anchor[{index}] B does not match live vehicle sources")
            if not np.allclose(
                    anchor.moment_max_nm, expected_moment,
                    rtol=1.0e-12, atol=1.0e-12):
                raise ValueError(
                    f"JGTB anchor[{index}] moment limits do not match live "
                    "vehicle authority")
        lqr_scheduler = _gsl.build_lqr_scheduler_from_bytes(lqr_gain_table_bytes)
        mach_knots = sorted({a.mach for a in artifact.anchors})
        alt_knots = sorted({a.altitude_m for a in artifact.anchors})
        mach_verify = sorted(set(mach_knots + [
            0.5 * (a + b) for a, b in zip(mach_knots, mach_knots[1:])]))
        alt_verify = sorted(set(alt_knots + [
            0.5 * (a + b) for a, b in zip(alt_knots, alt_knots[1:])]))
        flight_points = [(m, h) for m in mach_verify for h in alt_verify]

    _perf_started_at = time.perf_counter()
    airframes = linearize_vehicle_sweep(
        preset_id, flight_points=flight_points, altitude_m=altitude_m)
    _perf_linearized_at = time.perf_counter()
    tau_servo = _resolve_pid_physical_limits(preset_id)["tau_servo_s"]
    _perf_limits_at = time.perf_counter()

    w_min, w_max, w_n = omega_grid
    if not (0.0 < w_min < w_max) or int(w_n) < 10:
        raise ValueError(f"invalid omega grid {omega_grid!r}")
    omega = m13_py.design.logspace(float(w_min), float(w_max), int(w_n))

    hinf_cache: dict = {}
    sf_cache: dict = {}
    points: list[StabilitySweepPoint] = []
    _point_timings: list[tuple[float, float]] = []
    for af in airframes:
        _point_started_at = time.perf_counter()
        scheduled_gain = None
        if lqr_scheduler is not None:
            K_live = np.asarray(lqr_scheduler.gain_at(af.mach, af.altitude_m))
            scheduled_gain = (float(K_live[1, 1]), float(K_live[1, 4]))
        A, B, C = _open_loop_for_backend(
            preset_id, af, control_backend, params, tau_servo,
            _hinf_cache=hinf_cache, _sf_cache=sf_cache,
            scheduled_lqr_gain=scheduled_gain)
        _loop_ready_at = time.perf_counter()
        D = np.zeros((1, 1))
        gm = m13_py.design.gain_margin(A, B, C, D, omega)
        pm = m13_py.design.phase_margin(A, B, C, D, omega)
        _point_finished_at = time.perf_counter()
        _point_timings.append(
            (
                _loop_ready_at - _point_started_at,
                _point_finished_at - _loop_ready_at,
            )
        )
        points.append(StabilitySweepPoint(
            mach=af.mach,
            altitude_m=af.altitude_m,
            gm_db=float(gm.gain_margin_db) if gm.found else None,
            pm_deg=float(pm.phase_margin_deg) if pm.found else None,
            gm_found=bool(gm.found),
            pm_found=bool(pm.found),
            gm_omega_rad_s=float(gm.omega_crossover_rad_s),
            pm_omega_rad_s=float(pm.omega_crossover_rad_s),
        ))

    gm_found = [p for p in points if p.gm_found and p.gm_db is not None]
    pm_found = [p for p in points if p.pm_found and p.pm_deg is not None]
    worst_gm = min(gm_found, key=lambda p: p.gm_db) if gm_found else None
    worst_pm = min(pm_found, key=lambda p: p.pm_deg) if pm_found else None
    _perf_finished_at = time.perf_counter()
    logger.info(
        "stability sweep timing preset=%s backend=%s linearize=%.3fs "
        "limits=%.3fs point_open_loop=%s point_margins=%s total=%.3fs",
        preset_id,
        control_backend,
        _perf_linearized_at - _perf_started_at,
        _perf_limits_at - _perf_linearized_at,
        [round(item[0], 3) for item in _point_timings],
        [round(item[1], 3) for item in _point_timings],
        _perf_finished_at - _perf_started_at,
    )
    meets = bool(
        (worst_gm is None or worst_gm.gm_db >= _JACKSON_GM_DB)
        and (worst_pm is None or worst_pm.pm_deg >= _JACKSON_PM_DEG)
        # a sweep where NOTHING crossed anywhere is suspicious, not a pass
        and (gm_found or pm_found)
    )
    notes: list[str] = []
    if control_backend in _APPROX_LINEARIZATION_NOTES:
        notes.append(_APPROX_LINEARIZATION_NOTES[control_backend])
    if tau_servo is None:
        notes.append(
            "no fin-servo lag in the catalog (recommended_gnc.actuator_model"
            ".fin_servo_model.tau_servo_s absent) — actuator pole not "
            "modelled; margins are optimistic at high frequency")

    af0 = airframes[0]
    return StabilitySweepResult(
        preset_id=preset_id,
        control_backend=control_backend,
        points=points,
        worst_gm_mach=worst_gm.mach if worst_gm else None,
        worst_gm_db=worst_gm.gm_db if worst_gm else None,
        worst_gm_altitude_m=worst_gm.altitude_m if worst_gm else None,
        worst_pm_mach=worst_pm.mach if worst_pm else None,
        worst_pm_deg=worst_pm.pm_deg if worst_pm else None,
        worst_pm_altitude_m=worst_pm.altitude_m if worst_pm else None,
        meets_jackson=meets,
        all_crossovers_found=all(
            p.gm_found and p.pm_found for p in points),
        notes=notes,
        mass_kg=af0.mass_kg,
        iyy_kgm2=af0.iyy_kgm2,
    )


# ---------------------------------------------------------------------------
# Plan §F.1 (J-MARGINS-MIGRATE) — vehicle-derived control authority
# ---------------------------------------------------------------------------
# Mirrors the composition of the C++ design-time estimator
# `compute_control_authority()` (core_cpp/src/design/control_authority.cpp):
#   n_available = min(n_aero, n_actuator-with-trim-deducted, operational cap)
# but sources the derivatives from the vehicle's OWN aero tables via
# `_build_airframe_at_point` (real CN_δ / Cm_α / Cm_δ from the catalog CSVs)
# instead of the first-order Barrowman geometry estimates the C++ path uses.
# The C++ entry point is WASM-bound only (no pybind) — tracked in
# MOCK_DEBT::saturation-control-authority-binding. Constants below are the
# SAME published values the C++ header pins (Rule #19/#23, not invented).

# Etkin §6.4 slender body + cruciform fins usable-CL upper bound —
# identical to C++ DEFAULT_CL_MAX (control_authority.hpp).
_AUTHORITY_CL_MAX = 1.5
# Siouris §4.2 representative trim α — identical to C++ DEFAULT_ALPHA_TRIM_RAD.
_AUTHORITY_ALPHA_TRIM_RAD = math.radians(5.0)
# Zarchan/Siouris first-cut mechanical fin cap — identical to C++
# DEFAULT_DELTA_MAX_RAD; used only when the catalog carries no fin servo model.
_AUTHORITY_DELTA_MAX_RAD_DEFAULT = math.radians(30.0)
_G0_SI_MPS2 = 9.80665


@dataclass(frozen=True)
class VehicleControlAuthority:
    """Vehicle-derived lateral-acceleration authority at one flight point."""
    preset_id: str
    mach: float
    altitude_m: float
    q_bar_pa: float
    n_aero_g: float
    n_actuator_g: float
    # None = the catalog carries no mission g gate (honest absence, Rule #36).
    mission_g_gate: Optional[float]
    n_available_g: float
    binding_constraint: str        # "aero" | "actuator" | "mission_gate"
    trim_deflection_deg: float
    delta_max_deg: float
    delta_max_source: str          # "catalog_fin_servo" | "default_30deg"
    notes: list


def _read_mission_g_gate(preset_id: str) -> Optional[float]:
    """``reference_scenario.constraints.max_g`` from the catalog, if present.

    The Live-Lab evaluates this as a g-load qualification threshold. It is a
    real design cap on usable acceleration, but does not end the run (the
    catalog carries no StructuralSpec)."""
    try:
        doc = yaml.safe_load(
            _catalog_yaml_path(preset_id).read_text(encoding="utf-8"))
    except (KeyError, OSError, yaml.YAMLError):
        return None
    rs = (doc or {}).get("reference_scenario") or {}
    constraints = rs.get("constraints") or {}
    v = constraints.get("max_g")
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0.0 else None


def _read_fin_delta_max_deg(preset_id: str) -> Optional[float]:
    """``recommended_gnc.actuator_model.fin_servo_model.delta_max_deg``."""
    try:
        doc = yaml.safe_load(
            _catalog_yaml_path(preset_id).read_text(encoding="utf-8"))
    except (KeyError, OSError, yaml.YAMLError):
        return None
    rg = (doc or {}).get("recommended_gnc") or {}
    fsm = ((rg.get("actuator_model") or {}).get("fin_servo_model")) or {}
    v = fsm.get("delta_max_deg")
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0.0 else None


def vehicle_control_authority(
    preset_id: str, mach: float, altitude_m: float = 5000.0
) -> VehicleControlAuthority:
    """n_available for THIS vehicle at (Mach, altitude) — plan §F.1.

    Composition mirrors C++ ``compute_control_authority()``:
      * aero-limited      n = q̄·S·CL_max / (m·g₀)
      * actuator-limited  n = q̄·S·CN_δ·max(0, δ_max − |δ_trim|) / (m·g₀)
        with |δ_trim| = |Cm_α·α_trim / Cm_δ| (steady pitch balance — the
        trim-ratio deduction the naive l_α·δ_max formula ignores)
      * operational cap   mission.constraints.max_g (the Live-Lab g-envelope
        qualification limit) when the catalog declares one
    Derivatives come from the vehicle's own aero tables (Rule #37/#99);
    deterministic by construction (Rule #20 — no sim, no RNG)."""
    af = _build_airframe_at_point(preset_id, mach, altitude_m)
    notes: list = []

    denom = af.mass_kg * _G0_SI_MPS2
    n_aero = af.q_bar_pa * af.s_ref_m2 * _AUTHORITY_CL_MAX / denom

    delta_max_deg = _read_fin_delta_max_deg(preset_id)
    if delta_max_deg is not None:
        delta_max_rad = math.radians(delta_max_deg)
        delta_max_source = "catalog_fin_servo"
    else:
        delta_max_rad = _AUTHORITY_DELTA_MAX_RAD_DEFAULT
        delta_max_deg = math.degrees(delta_max_rad)
        delta_max_source = "default_30deg"
        notes.append(
            "catalog carries no fin_servo_model.delta_max_deg — using the "
            "Zarchan/Siouris 30° first-cut cap (same default as the C++ "
            "estimator)")

    if abs(af.cm_delta_per_rad) < 1e-12:
        raise ValueError(
            f"'{preset_id}': Cm_δ ≈ 0 at Mach {mach:g} — the fins have no "
            "pitch authority at this point; saturation analysis is undefined")
    trim_rad = abs(
        af.cm_alpha_per_rad * _AUTHORITY_ALPHA_TRIM_RAD / af.cm_delta_per_rad)
    delta_avail_rad = max(0.0, delta_max_rad - trim_rad)
    n_actuator = (
        af.q_bar_pa * af.s_ref_m2 * abs(af.cn_delta_per_rad)
        * delta_avail_rad / denom)
    if delta_avail_rad == 0.0:
        notes.append(
            f"trim deflection ({math.degrees(trim_rad):.1f}°) consumes the "
            f"whole ±{delta_max_deg:.1f}° fin stroke — zero maneuvering "
            "authority at this flight point")

    mission_gate = _read_mission_g_gate(preset_id)
    candidates = [("aero", n_aero), ("actuator", n_actuator)]
    if mission_gate is not None:
        candidates.append(("mission_gate", mission_gate))
    else:
        notes.append(
            "catalog declares no mission g gate (reference_scenario."
            "constraints.max_g absent) — no operational cap applied")
    binding, n_available = min(candidates, key=lambda kv: kv[1])

    notes.append(
        "derivatives sliced from the vehicle's own aero tables (CN_δ / Cm_α "
        "/ Cm_δ at the requested Mach); composition mirrors the C++ "
        "compute_control_authority() min(aero, actuator-with-trim, cap) — "
        "the C++ entry point itself is WASM-only "
        "(MOCK_DEBT::saturation-control-authority-binding)")

    return VehicleControlAuthority(
        preset_id=preset_id,
        mach=af.mach,
        altitude_m=af.altitude_m,
        q_bar_pa=af.q_bar_pa,
        n_aero_g=n_aero,
        n_actuator_g=n_actuator,
        mission_g_gate=mission_gate,
        n_available_g=n_available,
        binding_constraint=binding,
        trim_deflection_deg=math.degrees(trim_rad),
        delta_max_deg=delta_max_deg,
        delta_max_source=delta_max_source,
        notes=notes,
    )
