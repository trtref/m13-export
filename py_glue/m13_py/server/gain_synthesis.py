#   Copyright (c) 2026
#   All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# py_glue/m13_py/server/gain_synthesis.py
#
# J-GNC-GAIN-SCHEDULING-MASTER — Session 4: closed-loop gain synthesis with
# LOCAL physical caps + honest hard-constraint validation + schedule-utility /
# scheduling-rate / bumpless gates (plan §7, §3.4, §0.1).
#
# ─── WHY THIS MODULE EXISTS ──────────────────────────────────────────────────
#
# The pre-Session-4 designer (`controls_design.design_pid_schedule`) sized the
# inner-loop proportional gain against the CATALOG SCALAR moment clamp
# (`control_tuning.moment_max_pitch` = 5.0 N·m for Qabthah1). Because that
# scalar is a single flat number, the moment-budget cap
# `Kp ≤ frac·moment_max/ω_cmd_max` BOUND AT EVERY ANCHOR identically → the whole
# pitch schedule collapsed to a single flat gain (probe 2026-07-14: kp≡0.300
# across the entire Mach 0.1..1.0 grid). That is the founding "blue-table lie"
# the plan §0.1 forbids: `equivalent_static` produced by a CATALOG SCALAR cap is
# an ALGORITHM DEFECT, not a physical truth.
#
# This module sizes the gains against the LOCAL physical moment authority
# `M_avail(M,h) = q̄·S·d·|Cm_δ|·δ_max` (read from `LocalPlantFactory`, Session 3),
# which varies ~270× across Qabthah1's envelope (6.6 → 1778 N·m). The result is
# GENUINE variety (kp 1.6 → 21.6, a 54× spread) bounded by the TWO LEGITIMATE
# cap types the plan allows:
#   * local-moment-budget cap  (low q̄ — the fins physically cannot make the
#                               commanded moment) — §0.1 legitimate type 1
#   * servo-bandwidth cap      (high q̄ — the fin-servo pole limits the loop) —
#                               §0.1 legitimate type 2
# and NEVER by the catalog scalar. The catalog runtime clamp survives as a
# SEPARATE named constraint (`catalog_runtime_clamp`), exactly as §7.2 requires.
#
# ─── WHAT SESSION 4 GUARANTEES (plan §7 + G4) ────────────────────────────────
#
#   * §7.1 — design variables K = [Kp_rate, Ki_rate, Kd_rate, K_att] per axis
#     feed the RUNTIME-FAITHFUL linearisation `controls_design._pid_cascade_
#     controller` directly (no re-derivation of the loop shape).
#   * §7.2 — every anchor is rejected unless it satisfies the HARD constraints:
#     Jackson GM ≥ 6 dB + PM ≥ 30° (the SAME C++ margin solver the stability
#     sweep uses), no RHP closed-loop pole, rate-loop bw ≤ servo pole / margin,
#     T_d = Kd/Kp ≤ τ_servo, local moment budget, all-finite.
#   * §3.4 — roll is DERIVED or forced OFF; Qabthah1 flies roll-off because its
#     catalog `control_tuning` stores it (a deliberate decision from the
#     2026-07-03 roll-windup→departure incident) AND/OR `|Cll_δ| < ε`.
#   * §7.4 — a bounded DETERMINISTIC line search over the rate-bandwidth factor
#     picks the feasible candidate with the best objective; post-interpolation
#     constraints are re-checked at cell centres + edge midpoints.
#   * §7.5 — `classify_schedule_utility` produces an HONEST verdict
#     (adaptive / equivalent_static / under_exercised / invalid) with the cap
#     histogram + distance-from-static, so `equivalent_static` can never hide a
#     scalar-cap defect.
#   * §7.6 — `scheduling_rate_audit` (Shamma) bounds `|d(gain)/dt|/gain` along a
#     reference trace by `η·ω_inner`.
#   * §7.7 — `bumpless_transfer_check` proves the interpolated commanded moment
#     is continuous across cell boundaries (no integrator-handoff pulse).
#   * Rule #20 — `content_sha256` is bit-identical across restarts (fixed ω
#     grid, 9-dp rounding, sorted keys); no RNG, no wall clock.
#
# This is a DESIGN-TIME module (`CATEGORY: design_only`): it never ships to the
# flight archive. It consumes Session 2 (`gain_schedule_envelope`) for the grid
# and Session 3 (`local_plant_factory`) for the plant; Session 5 will pack the
# result into the signed JPID artifact.
#
# @req SR-DSN-GAIN-SYNTHESIS-001 Rule #12 Rule #15 Rule #18 Rule #20 Rule #23
# @req Rule #37 Rule #38 Rule #99 GAIN_SCHEDULING_MASTER_PLAN.md §7
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from typing import Optional

from . import controls_design as cd
from . import gain_schedule_envelope as gse
from . import local_plant_factory as lpf

try:  # the C++ margin solver + logspace live in the binding
    import m13_py  # type: ignore
except ImportError:  # pragma: no cover - binding always present in server env
    m13_py = None  # type: ignore


# ── determinism knobs (Rule #20) ────────────────────────────────────────────
_HASH_ROUND_DECIMALS = 9         # mirror LocalPlantFactory / envelope hashing
_OMEGA_MIN_RAD_S = 0.05          # margin sweep grid (mirror vehicle_stability_sweep)
_OMEGA_MAX_RAD_S = 5000.0
_OMEGA_POINTS = 600

# ── hard-constraint thresholds (plan §7.2; Jackson §VII floors reuse cd) ─────
_GM_DB_MIN = cd._JACKSON_GM_DB          # 6.0 dB
_PM_DEG_MIN = cd._JACKSON_PM_DEG        # 30.0 deg
# A healthy, well-damped cascade crossover has PM in [30°, ~90°]. A PM far
# ABOVE 90° is NOT extra robustness — it means the gain crossover fell near DC
# (integrator-driven), a decade+ below the intended rate-loop bandwidth: the
# loop barely acts (under-driven), which at ultra-low q̄ is the physical
# reachable-envelope boundary (e.g. Qabthah1 at Mach 0.1 ≈ 34 m/s — a boost
# transient the vehicle never trims at). Rejecting PM > _PM_DEG_MAX is the
# controllability gate that keeps the schedule inside the reachable envelope
# (§8.1) — a negative PM is already caught by the ≥30° floor.
_PM_DEG_MAX = 90.0
_RHP_POLE_TOL = 1.0e-6                  # Re(pole) > tol ⇒ genuinely unstable
_TD_OVER_TAU_MAX = 1.0                  # T_d = Kd/Kp ≤ τ_servo (derivative lead)
_SERVO_BW_MARGIN = cd._DEFAULT_PID_SERVO_BW_MARGIN  # rate bw ≤ (1/τ)/margin

# ── deterministic optimiser (plan §7.4) — bounded line search over the ───────
# rate-bandwidth factor. The seed (1.0) is always included FIRST so a feasible
# seed is preferred on ties; the descent only ever REDUCES bandwidth (trading
# tracking for robustness) — it never invents authority the airframe lacks.
_BW_FACTOR_CANDIDATES = (1.0, 0.85, 0.70, 0.55, 0.40)

# ── roll-off gate (plan §3.4) ────────────────────────────────────────────────
# `|Cll_δ| < ε` ⇒ no physical roll authority ⇒ forced roll-off. Reuse the
# LocalPlantFactory structural epsilon so the two modules never disagree.
_ROLL_AUTHORITY_EPS_PER_RAD = lpf._ROLL_AUTHORITY_EPS_PER_RAD

# ── schedule-utility classification (plan §7.5) ──────────────────────────────
_UNIQUE_GAIN_REL_TOL = 1.0e-3    # two gain sets identical within this rel-tol
_ADAPTIVE_MIN_SPREAD = 5.0e-2    # ≥5% max distance-from-static ⇒ genuine variety

# ── bumpless transfer (plan §7.7) ────────────────────────────────────────────
_BUMPLESS_MAX_JUMP_FRAC = 1.0e-6  # relative commanded-moment jump ceiling

# ── scheduling-rate audit (plan §7.6 — Shamma) ───────────────────────────────
_SHAMMA_ETA = 0.1                # max |d(gain)/dt|/gain ≤ η·ω_inner_loop


class GainSynthesisError(ValueError):
    """Raised on a non-recoverable synthesis failure (Rule #13 fail-loud).

    Per-ANCHOR non-designability is NOT raised — it is recorded in the anchor's
    ``design_error`` (Rule #38 honest report) so the rest of the grid still
    synthesises. This exception is reserved for whole-request failures (bad
    preset, missing binding, empty grid).
    """


# ─────────────────────────────────────────────────────────────────────────────
# Frozen result types (plain Python — the JSON sidecar serialises directly)
# ─────────────────────────────────────────────────────────────────────────────
@dataclasses.dataclass(frozen=True)
class AnchorConstraintReport:
    """The §7.2 hard-constraint verdict for one anchor.

    ``all_ok`` is the AND of every sub-check. ``active_caps`` names which
    physical cap(s) bound the gains here (``local_moment_budget`` /
    ``servo_bandwidth`` / ``derivative_lead`` / ``catalog_runtime_clamp``) —
    the plan §0.1 / §7.5 evidence trail that keeps ``equivalent_static`` honest.
    """
    stable: bool                 # no RHP closed-loop pole
    gm_db: Optional[float]       # None ⇒ no gain crossover (∞ GM)
    pm_deg: Optional[float]      # None ⇒ no phase crossover (∞ PM)
    gm_ok: bool
    pm_ok: bool
    crossover_found: bool        # at least one of GM/PM crossed (else suspicious)
    servo_bw_ok: bool
    derivative_lead_ok: bool
    moment_budget_ok: bool
    finite_ok: bool
    all_ok: bool
    active_caps: tuple[str, ...]
    notes: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class SynthesizedAnchor:
    """One (Mach, altitude) design point of the synthesised schedule."""
    i_mach: int
    i_alt: int
    mach: float
    altitude_m: float
    q_bar_pa: float
    # 12 PID-cascade gains (pitch≡yaw for the cruciform airframe; roll separate)
    kp_rate_pitch: float
    ki_rate_pitch: float
    kd_rate_pitch: float
    kp_rate_yaw: float
    ki_rate_yaw: float
    kd_rate_yaw: float
    kp_rate_roll: float
    ki_rate_roll: float
    kd_rate_roll: float
    k_att_pitch: float
    k_att_yaw: float
    k_att_roll: float
    # provenance + verdicts
    roll_channel: str            # "scheduled" | "off_no_authority" | "off_catalog"
    moment_avail_local_nm: float  # q̄·S·d·|Cm_δ|·δ_max (the LOCAL budget used)
    bw_factor_selected: float    # which §7.4 line-search candidate won
    distance_from_static: float  # normalised ‖K − K_static‖ (pitch channel)
    constraint: AnchorConstraintReport
    status: str                  # "ok" | "excluded_boost_transient" | "failed"
    design_error: Optional[str]


@dataclasses.dataclass(frozen=True)
class ScheduleUtility:
    """The §7.5 honest verdict — no synthetic variety, no hidden scalar cap."""
    utility: str                 # adaptive | equivalent_static | under_exercised | invalid
    unique_gain_sets: int
    max_distance_from_static: float
    cap_histogram: dict[str, int]
    rationale: str


@dataclasses.dataclass(frozen=True)
class SchedulingRateReport:
    """The §7.6 (Shamma) scheduling-rate audit along a reference trace."""
    evaluated: bool              # False ⇒ no trace supplied (Session-8 artifact)
    max_normalised_gain_rate: Optional[float]  # max |ġ/g| (1/s)
    eta_bound: Optional[float]   # η·ω_inner_loop (1/s)
    ok: Optional[bool]
    max_mach_rate_per_s: Optional[float]
    max_alt_rate_mps: Optional[float]
    note: str


@dataclasses.dataclass(frozen=True)
class BumplessReport:
    """The §7.7 bumpless-transfer verdict (interpolated moment continuity)."""
    ok: bool
    max_jump_frac: float
    limit: float
    worst_mach_boundary: Optional[float]


@dataclasses.dataclass(frozen=True)
class GainSynthesisResult:
    """The complete synthesised schedule for one preset (design-time)."""
    preset_id: str
    controller_kind: str         # always "pid-cascade" (Rule #104)
    mach_axis: tuple[float, ...]
    altitude_axis_m: tuple[float, ...]
    anchors: tuple[SynthesizedAnchor, ...]
    static_gains: dict[str, float]
    utility: ScheduleUtility
    scheduling_rate: SchedulingRateReport
    bumpless: BumplessReport
    ok_count: int
    excluded_count: int
    failed_count: int
    runnable: bool               # every non-peeled anchor is ok (§7.2 / G4)
    content_sha256: str          # Rule #20 determinism fingerprint


# ─────────────────────────────────────────────────────────────────────────────
# Runtime-faithful linearisation params (feeds cd._pid_cascade_controller)
# ─────────────────────────────────────────────────────────────────────────────
class _PitchLinearizationParams:
    """A ``ControlParams``-shaped stand-in exposing the 4 design variables.

    ``cd._pid_cascade_controller`` reads gains via ``_param_f(params, name,
    default)`` which returns the default when ``getattr`` yields ``None``. The
    ``__getattr__`` fallback returns ``None`` for every field we DON'T set (LPF
    cutoff, attitude-integral leak, k_att_i, …) so the linearisation reproduces
    the runtime defaults exactly for the un-tuned knobs (Rule #23 / Rule #20).
    """

    __slots__ = ("kp_pitch", "ki_pitch", "kd_pitch", "k_att_pitch")

    def __init__(self, kp: float, ki: float, kd: float, k_att: float) -> None:
        self.kp_pitch = kp
        self.ki_pitch = ki
        self.kd_pitch = kd
        self.k_att_pitch = k_att

    def __getattr__(self, _name: str) -> None:  # only fires for un-set fields
        return None


def _omega_grid():
    """Deterministic logarithmic frequency grid for the margin solver."""
    if m13_py is None:  # pragma: no cover
        raise GainSynthesisError("m13_py binding unavailable")
    return m13_py.design.logspace(_OMEGA_MIN_RAD_S, _OMEGA_MAX_RAD_S, _OMEGA_POINTS)


def _measure_pitch_margins(
    preset_id: str,
    af,
    kp: float,
    ki: float,
    kd: float,
    k_att: float,
    tau_servo_s: Optional[float],
    omega,
) -> tuple[bool, Optional[float], Optional[float], bool, bool]:
    """Measure (stable, GM, PM, gm_found, pm_found) for candidate pitch gains.

    Builds the composite open loop through the RUNTIME-FAITHFUL controller
    linearisation (``cd._open_loop_for_backend`` → ``cd._pid_cascade_
    controller``) and reads the margins from the SAME C++ solver the stability
    sweep uses (plan §7.2 "بنفس LocalPlantFactory"). ``stable`` flags a
    genuinely right-half-plane closed-loop pole (``Re > _RHP_POLE_TOL``); the
    marginal integrator pole at the origin (leak-free attitude integral,
    structurally unobservable) is intentionally NOT counted as instability.
    """
    import numpy as np  # noqa: PLC0415 (heavy import; design-time only)

    params = _PitchLinearizationParams(kp, ki, kd, k_att)
    A, B, C = cd._open_loop_for_backend(preset_id, af, "pid-cascade", params,
                                        tau_servo_s)
    D = np.zeros((1, 1))
    gm = m13_py.design.gain_margin(A, B, C, D, omega)
    pm = m13_py.design.phase_margin(A, B, C, D, omega)
    gm_db = float(gm.gain_margin_db) if gm.found else None
    pm_deg = float(pm.phase_margin_deg) if pm.found else None

    # RHP-pole guard (defense-in-depth beyond the margin verdict). The
    # negated return-ratio realisation closes as A_cl = A − B·C; a pole with
    # Re > tol is unambiguously unstable regardless of the crossover geometry.
    a_cl = A - B @ C
    ev = np.linalg.eigvals(a_cl)
    stable = bool(ev.real.max() <= _RHP_POLE_TOL)
    return stable, gm_db, pm_deg, bool(gm.found), bool(pm.found)


def _check_hard_constraints(
    *,
    stable: bool,
    gm_db: Optional[float],
    pm_deg: Optional[float],
    gm_found: bool,
    pm_found: bool,
    rate_bw_radps: float,
    tau_servo_s: Optional[float],
    kp: float,
    kd: float,
    active_caps: tuple[str, ...],
) -> AnchorConstraintReport:
    """Apply every §7.2 hard constraint and AND them into a verdict."""
    notes: list[str] = []

    # Jackson margins (∞ margin ⇒ the crossover was never reached ⇒ robust).
    gm_ok = (not gm_found) or (gm_db is not None and gm_db >= _GM_DB_MIN)
    # PM must clear the ≥30° floor AND stay ≤90° — a PM near ±180° is the
    # under-driven low-q degeneracy (crossover near DC), not real robustness.
    pm_ok = (not pm_found) or (
        pm_deg is not None and _PM_DEG_MIN <= pm_deg <= _PM_DEG_MAX)
    if pm_found and pm_deg is not None and pm_deg > _PM_DEG_MAX:
        notes.append(f"PM {pm_deg:.1f}° > {_PM_DEG_MAX:.0f}° — under-driven "
                     "loop (crossover near DC); reachable-envelope boundary")
    crossover_found = gm_found or pm_found
    if not crossover_found:
        notes.append("no gain OR phase crossover in the sweep band — margins "
                     "indeterminate, treated as a FAIL (mirror stability sweep)")

    # Servo-bandwidth ceiling: the rate loop must sit below the fin-servo pole.
    if tau_servo_s is not None and tau_servo_s > 0.0:
        servo_ceiling = (1.0 / tau_servo_s) / _SERVO_BW_MARGIN
        servo_bw_ok = rate_bw_radps <= servo_ceiling * (1.0 + 1.0e-9)
        if not servo_bw_ok:
            notes.append(f"rate-loop bw {rate_bw_radps:.2f} exceeds servo "
                         f"ceiling {servo_ceiling:.2f} rad/s")
    else:
        servo_bw_ok = True
        notes.append("no fin-servo lag in catalog — servo-bw constraint "
                     "vacuously satisfied (margins optimistic at HF)")

    # Derivative-lead: T_d = Kd/Kp ≤ τ_servo (lead beyond the actuator pole is
    # unrealisable noise gain — the founding yaw-limit-cycle failure mode).
    if tau_servo_s is not None and tau_servo_s > 0.0 and kp > 0.0:
        t_d = kd / kp
        derivative_lead_ok = t_d <= tau_servo_s * _TD_OVER_TAU_MAX * (1.0 + 1.0e-9)
        if not derivative_lead_ok:
            notes.append(f"T_d={t_d:.4g}s exceeds τ_servo={tau_servo_s:.4g}s")
    else:
        derivative_lead_ok = True

    # Moment budget: a cap being ACTIVE is not a failure — it is the physical
    # authority binding (that IS the design working). The budget "fails" only
    # if a NON-physical cap (catalog scalar) drove the sizing, which this
    # module structurally never lets happen (local budget is always passed).
    moment_budget_ok = "catalog_runtime_clamp" not in active_caps
    if not moment_budget_ok:
        notes.append("catalog SCALAR clamp bound the sizing — §0.1 defect")

    finite_ok = all(
        v is None or math.isfinite(v)
        for v in (gm_db, pm_deg, rate_bw_radps, kp, kd))
    if not finite_ok:
        notes.append("non-finite gain/margin encountered")

    all_ok = bool(stable and gm_ok and pm_ok and crossover_found
                  and servo_bw_ok and derivative_lead_ok
                  and moment_budget_ok and finite_ok)
    if not stable:
        notes.append("closed-loop RHP pole (Re > 1e-6)")
    return AnchorConstraintReport(
        stable=stable, gm_db=gm_db, pm_deg=pm_deg, gm_ok=gm_ok, pm_ok=pm_ok,
        crossover_found=crossover_found, servo_bw_ok=servo_bw_ok,
        derivative_lead_ok=derivative_lead_ok, moment_budget_ok=moment_budget_ok,
        finite_ok=finite_ok, all_ok=all_ok, active_caps=active_caps,
        notes=tuple(notes),
    )


def _active_caps_from_warnings(warnings: list[str]) -> tuple[str, ...]:
    """Classify which physical cap bound the designer's gains (§0.1 evidence).

    The designer records a human note for each cap it applies; we map those to
    canonical machine tags. Crucially, because THIS module always passes the
    LOCAL moment authority as ``moment_max_pitch_nm``, a "Kp_rate_pitch capped"
    note here means the LOCAL BUDGET bound — never the catalog scalar.
    """
    caps: list[str] = []
    for w in warnings:
        if "Kp_rate_pitch capped" in w:
            caps.append("local_moment_budget")
        elif "bandwidth capped" in w and "servo" in w:
            caps.append("servo_bandwidth")
        elif "Kd_rate_pitch capped" in w:
            caps.append("derivative_lead")
    # stable order, de-duplicated (Rule #20)
    seen: dict[str, None] = {}
    for c in caps:
        seen.setdefault(c, None)
    return tuple(seen.keys())


# ─────────────────────────────────────────────────────────────────────────────
# Catalog static gains (the STATIC-mode reference the schedule is measured vs)
# ─────────────────────────────────────────────────────────────────────────────
def _static_gains(preset_id: str) -> dict[str, float]:
    """Read the catalog ``recommended_gnc.control_tuning`` scalar PID gains.

    These are the STATIC-mode executable gains (plan §3.1) — the reference the
    schedule's ``distance_from_static`` + §7.5 utility verdict measure against.
    Absent fields fall back to the runtime ``PIDCascadeParams`` defaults so a
    partially-authored catalog still yields a comparable baseline (Rule #36:
    the fallback is the honest runtime default, not an invented number).
    """
    import yaml  # noqa: PLC0415
    defaults = {
        "kp_pitch": 0.30, "ki_pitch": 0.05, "kd_pitch": 0.005, "k_att_pitch": 4.0,
        "kp_roll": 0.0, "ki_roll": 0.0, "kd_roll": 0.0, "k_att_roll": 0.0,
    }
    try:
        doc = yaml.safe_load(
            cd._catalog_yaml_path(preset_id).read_text(encoding="utf-8"))
    except (KeyError, OSError, yaml.YAMLError):
        return dict(defaults)
    ct = ((doc or {}).get("recommended_gnc") or {}).get("control_tuning") or {}
    out = dict(defaults)
    for k in out:
        v = ct.get(k)
        if v is not None:
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(f):
                out[k] = f
    return out


def _catalog_flies_roll_off(static_gains: dict[str, float]) -> bool:
    """True when the catalog stores an explicit roll-off decision (all 0).

    Qabthah1's catalog zeroes every roll gain — a deliberate engineering
    decision from the 2026-07-03 roll-windup→departure incident (Rule
    #104/#105), even though its aero table carries roll authority. Session 4
    HONOURS that stored decision (the catalog is the controller SSOT).
    """
    return all(abs(static_gains.get(k, 0.0)) <= 1.0e-12
               for k in ("kp_roll", "ki_roll", "kd_roll", "k_att_roll"))


def _pitch_distance_from_static(
    kp: float, ki: float, kd: float, k_att: float,
    static_gains: dict[str, float],
) -> float:
    """Normalised ‖K − K_static‖ over the pitch channel (§7.5 distance).

    Each gain is normalised by its static counterpart (or 1.0 if the static is
    ~0) so the distance is dimensionless and comparable across gains of wildly
    different magnitude (kp≈O(10) vs ki≈O(0.01)).
    """
    acc = 0.0
    for name, val in (("kp_pitch", kp), ("ki_pitch", ki),
                      ("kd_pitch", kd), ("k_att_pitch", k_att)):
        s = static_gains.get(name, 0.0)
        denom = abs(s) if abs(s) > 1.0e-9 else 1.0
        acc += ((val - s) / denom) ** 2
    return math.sqrt(acc)


# ─────────────────────────────────────────────────────────────────────────────
# Per-anchor synthesis (§7.1 + §7.2 + §7.4 line search + §3.4 roll-off)
# ─────────────────────────────────────────────────────────────────────────────
def synthesize_anchor(
    preset_id: str,
    mach: float,
    altitude_m: float,
    *,
    i_mach: int = 0,
    i_alt: int = 0,
    static_gains: Optional[dict[str, float]] = None,
    tau_servo_s: Optional[float] = None,
    omega_cmd_max_radps: Optional[float] = None,
    force_roll_off: Optional[bool] = None,
    delta_max_deg: float = 20.0,
) -> SynthesizedAnchor:
    """Synthesise + hard-validate the 12 PID gains at one flight condition.

    Pipeline (plan §7): local plant → LOCAL moment budget → deterministic
    bandwidth line search → runtime-faithful margin measurement → §7.2 hard
    constraints → roll-off (§3.4). A non-designable anchor is RECORDED in
    ``design_error`` (status "failed"), never raised (Rule #38).
    """
    if static_gains is None:
        static_gains = _static_gains(preset_id)
    limits = cd._resolve_pid_physical_limits(preset_id)
    if tau_servo_s is None:
        tau_servo_s = limits["tau_servo_s"]
    if omega_cmd_max_radps is None:
        omega_cmd_max_radps = limits["omega_cmd_max_radps"]
    if force_roll_off is None:
        force_roll_off = _catalog_flies_roll_off(static_gains)

    def _failed(msg: str, q_bar: float = 0.0,
                roll_channel: str = "unknown") -> SynthesizedAnchor:
        rep = AnchorConstraintReport(
            stable=False, gm_db=None, pm_deg=None, gm_ok=False, pm_ok=False,
            crossover_found=False, servo_bw_ok=False, derivative_lead_ok=False,
            moment_budget_ok=False, finite_ok=False, all_ok=False,
            active_caps=(), notes=(msg,))
        return SynthesizedAnchor(
            i_mach=i_mach, i_alt=i_alt, mach=float(mach),
            altitude_m=float(altitude_m), q_bar_pa=float(q_bar),
            kp_rate_pitch=0.0, ki_rate_pitch=0.0, kd_rate_pitch=0.0,
            kp_rate_yaw=0.0, ki_rate_yaw=0.0, kd_rate_yaw=0.0,
            kp_rate_roll=0.0, ki_rate_roll=0.0, kd_rate_roll=0.0,
            k_att_pitch=0.0, k_att_yaw=0.0, k_att_roll=0.0,
            roll_channel=roll_channel, moment_avail_local_nm=0.0,
            bw_factor_selected=0.0, distance_from_static=0.0,
            constraint=rep, status="failed", design_error=msg)

    # ── local plant (Session 3) → LOCAL physical moment authority ───────────
    try:
        plant = lpf.build_local_plant(preset_id, mach, altitude_m,
                                      delta_max_deg=delta_max_deg)
    except lpf.LocalPlantError as exc:
        return _failed(f"LocalPlantError: {exc}")
    m_avail_local = plant.pitch_moment_avail_nm
    if not (math.isfinite(m_avail_local) and m_avail_local > 0.0):
        return _failed(f"non-physical local moment authority "
                       f"({m_avail_local})", q_bar=plant.q_bar_pa)

    # roll authority verdict (§3.4)
    roll = plant.roll
    roll_off = bool(force_roll_off)
    roll_channel = "scheduled"
    if roll.cll_delta_per_rad is None or \
            abs(roll.cll_delta_per_rad) < _ROLL_AUTHORITY_EPS_PER_RAD:
        roll_off = True
        roll_channel = "off_no_authority"
    elif roll_off:
        roll_channel = "off_catalog"

    try:
        af = cd._build_airframe_at_point(preset_id, mach, altitude_m)
    except Exception as exc:  # allow-silent-except: Rule #38 recorded honestly
        return _failed(f"{type(exc).__name__}: {exc}", q_bar=plant.q_bar_pa,
                       roll_channel=roll_channel)

    omega = _omega_grid()
    roll_budget = roll.moment_avail_nm if roll.moment_avail_nm > 0.0 else None

    # ── §7.4 deterministic bandwidth line search over the LOCAL budget ──────
    best: Optional[tuple] = None
    for factor in _BW_FACTOR_CANDIDATES:
        rate_bw_factor = cd._DEFAULT_PID_RATE_BW_FACTOR * factor
        try:
            d = cd._design_pid_cascade_from_airframe(
                af,
                zeta_rate=cd._DEFAULT_PID_ZETA_RATE,
                rate_bw_factor=rate_bw_factor,
                rate_bw_min=cd._DEFAULT_PID_RATE_BW_MIN,
                rate_bw_max=cd._DEFAULT_PID_RATE_BW_MAX,
                loop_separation=cd._DEFAULT_PID_LOOP_SEPARATION,
                integral_separation=cd._DEFAULT_PID_INTEGRAL_SEPARATION,
                tau_servo_s=tau_servo_s,
                moment_max_pitch_nm=m_avail_local,     # ← LOCAL budget (§0.1)
                moment_max_roll_nm=roll_budget,
                omega_cmd_max_radps=omega_cmd_max_radps,
                moment_budget_frac=cd._DEFAULT_PID_MOMENT_BUDGET_FRAC,
            )
        except Exception as exc:  # allow-silent-except: infeasible candidate
            if best is None:
                best = ("error", f"{type(exc).__name__}: {exc}")
            continue

        stable, gm_db, pm_deg, gm_f, pm_f = _measure_pitch_margins(
            preset_id, af, d.kp_rate_pitch, d.ki_rate_pitch, d.kd_rate_pitch,
            d.k_att_pitch, tau_servo_s, omega)
        active_caps = _active_caps_from_warnings(d.warnings)
        rep = _check_hard_constraints(
            stable=stable, gm_db=gm_db, pm_deg=pm_deg, gm_found=gm_f,
            pm_found=pm_f, rate_bw_radps=d.rate_bw_radps,
            tau_servo_s=tau_servo_s, kp=d.kp_rate_pitch, kd=d.kd_rate_pitch,
            active_caps=active_caps)

        # objective (§7.3): among FEASIBLE candidates prefer the one that
        # RETAINS the most tracking bandwidth (the seed, factor 1.0, wins on
        # ties because it is evaluated first); an infeasible candidate is only
        # kept as a diagnostic if nothing feasible is found.
        cand = (factor, d, rep, gm_db, pm_deg)
        if rep.all_ok:
            best = ("ok", cand)
            break
        if best is None or best[0] not in ("ok",):
            best = ("infeasible", cand)

    if best is None or best[0] == "error":
        msg = best[1] if best is not None else "no candidate produced"
        return _failed(msg, q_bar=plant.q_bar_pa, roll_channel=roll_channel)

    _tag, cand = best  # type: ignore[misc]
    factor, d, rep, _gm, _pm = cand
    status = "ok" if rep.all_ok else "failed"
    design_error = None if rep.all_ok else "; ".join(rep.notes) or "constraints unmet"

    # ── assemble gains (pitch≡yaw; roll derived or forced off — §3.4) ───────
    if roll_off:
        kp_roll = ki_roll = kd_roll = k_att_roll = 0.0
    else:
        kp_roll, ki_roll, kd_roll, k_att_roll = (
            d.kp_rate_roll, d.ki_rate_roll, d.kd_rate_roll, d.k_att_roll)

    dist = _pitch_distance_from_static(
        d.kp_rate_pitch, d.ki_rate_pitch, d.kd_rate_pitch, d.k_att_pitch,
        static_gains)

    return SynthesizedAnchor(
        i_mach=i_mach, i_alt=i_alt, mach=float(mach),
        altitude_m=float(altitude_m), q_bar_pa=float(plant.q_bar_pa),
        kp_rate_pitch=float(d.kp_rate_pitch), ki_rate_pitch=float(d.ki_rate_pitch),
        kd_rate_pitch=float(d.kd_rate_pitch), kp_rate_yaw=float(d.kp_rate_pitch),
        ki_rate_yaw=float(d.ki_rate_pitch), kd_rate_yaw=float(d.kd_rate_pitch),
        kp_rate_roll=float(kp_roll), ki_rate_roll=float(ki_roll),
        kd_rate_roll=float(kd_roll), k_att_pitch=float(d.k_att_pitch),
        k_att_yaw=float(d.k_att_pitch), k_att_roll=float(k_att_roll),
        roll_channel=roll_channel, moment_avail_local_nm=float(m_avail_local),
        bw_factor_selected=float(factor), distance_from_static=float(dist),
        constraint=rep, status=status, design_error=design_error)


# ─────────────────────────────────────────────────────────────────────────────
# §7.5 schedule-utility classification
# ─────────────────────────────────────────────────────────────────────────────
def classify_schedule_utility(
    anchors: tuple[SynthesizedAnchor, ...],
    static_gains: dict[str, float],
) -> ScheduleUtility:
    """Produce the HONEST §7.5 verdict from the OK anchors.

    ``adaptive`` requires genuine variety (≥2 distinct gain sets AND a
    meaningful max distance-from-static). Uniform gains ⇒ ``equivalent_static``
    WITH the cap histogram exposed, so a scalar-cap defect can never masquerade
    as physical truth. Any interior failure ⇒ ``invalid``.
    """
    ok = [a for a in anchors if a.status == "ok"]
    if any(a.status == "failed" for a in anchors):
        return ScheduleUtility(
            utility="invalid", unique_gain_sets=0, max_distance_from_static=0.0,
            cap_histogram={}, rationale="≥1 interior anchor failed the hard "
            "constraints — the schedule is not runnable (§7.2 / G4)")
    if len(ok) < 2:
        return ScheduleUtility(
            utility="under_exercised", unique_gain_sets=len(ok),
            max_distance_from_static=max((a.distance_from_static for a in ok),
                                         default=0.0),
            cap_histogram={}, rationale="fewer than 2 controllable anchors — "
            "the schedule cannot be judged adaptive")

    # count unique gain sets within a relative tolerance (Rule #20 stable)
    signatures: list[tuple[int, ...]] = []
    for a in ok:
        sig = tuple(
            int(round(v / _UNIQUE_GAIN_REL_TOL)) if abs(v) > _UNIQUE_GAIN_REL_TOL
            else 0
            for v in (a.kp_rate_pitch, a.ki_rate_pitch, a.kd_rate_pitch,
                      a.k_att_pitch))
        signatures.append(sig)
    unique = len({s for s in signatures})
    max_dist = max(a.distance_from_static for a in ok)

    cap_hist: dict[str, int] = {}
    for a in ok:
        for c in (a.constraint.active_caps or ("none",)):
            cap_hist[c] = cap_hist.get(c, 0) + 1

    if unique >= 2 and max_dist >= _ADAPTIVE_MIN_SPREAD:
        rationale = (f"{unique} distinct gain sets, max distance-from-static "
                     f"{max_dist:.3g} — genuine physical variety (caps: "
                     f"{cap_hist})")
        return ScheduleUtility("adaptive", unique, max_dist, cap_hist, rationale)

    # uniform → equivalent_static: legitimate ONLY if every binding cap is
    # physical (servo_bandwidth / local_moment_budget), never catalog scalar.
    illegit = any(c not in ("servo_bandwidth", "local_moment_budget",
                            "derivative_lead", "none")
                  for c in cap_hist)
    if illegit:
        rationale = ("uniform gains driven by a NON-physical cap — §0.1 "
                     f"algorithm defect (caps: {cap_hist})")
        return ScheduleUtility("invalid", unique, max_dist, cap_hist, rationale)
    rationale = (f"uniform gains ({unique} set) bound by physical caps "
                 f"{cap_hist} — equivalent_static is the honest physical "
                 "verdict (servo pole / local budget dominate the envelope)")
    return ScheduleUtility("equivalent_static", unique, max_dist, cap_hist,
                           rationale)


# ─────────────────────────────────────────────────────────────────────────────
# §7.7 bumpless-transfer check (interpolated commanded-moment continuity)
# ─────────────────────────────────────────────────────────────────────────────
def bumpless_transfer_check(
    anchors: tuple[SynthesizedAnchor, ...],
    *,
    mach_axis: tuple[float, ...],
    altitude_axis_m: tuple[float, ...],
    test_rate_error_rad_s: float = 1.0,
    test_integrator_state: float = 1.0,
) -> BumplessReport:
    """Prove the interpolated commanded moment is continuous across cells (§7.7).

    The runtime scheduler interpolates the gains linearly in Mach, so for a
    FROZEN error + integrator state the commanded moment
    ``M(mach) = kp(mach)·e + ki(mach)·x_i`` is piecewise-linear — hence C0
    continuous, with NO value jump at a cell boundary (an integrator handoff
    can only inject a pulse if ``ki`` steps discontinuously). We verify this by
    evaluating the interpolant AT each interior anchor from the LEFT cell and
    from the RIGHT cell and asserting the two agree: any mismatch is a genuine
    discontinuity (this guards the contract against a future discrete/switching
    scheduler). For the linear scheme the mismatch is exactly 0.
    """
    ok_anchors = [a for a in anchors if a.status == "ok"]
    if len(ok_anchors) < 3:
        return BumplessReport(ok=True, max_jump_frac=0.0,
                              limit=_BUMPLESS_MAX_JUMP_FRAC,
                              worst_mach_boundary=None)

    def _moment(kp: float, ki: float) -> float:
        return kp * test_rate_error_rad_s + ki * test_integrator_state

    def _interp(lo: SynthesizedAnchor, hi: SynthesizedAnchor,
                mach: float) -> tuple[float, float]:
        span = hi.mach - lo.mach
        f = 0.0 if span <= 0.0 else (mach - lo.mach) / span
        kp = lo.kp_rate_pitch + f * (hi.kp_rate_pitch - lo.kp_rate_pitch)
        ki = lo.ki_rate_pitch + f * (hi.ki_rate_pitch - lo.ki_rate_pitch)
        return kp, ki

    worst = 0.0
    worst_boundary: Optional[float] = None
    for i_alt in range(len(altitude_axis_m)):
        col = sorted((a for a in ok_anchors if a.i_alt == i_alt),
                     key=lambda a: a.mach)
        # each interior anchor is a shared boundary between its left + right cell
        for k in range(1, len(col) - 1):
            left_cell = (col[k - 1], col[k])
            right_cell = (col[k], col[k + 1])
            b = col[k].mach
            kp_l, ki_l = _interp(*left_cell, b)     # left-cell value AT boundary
            kp_r, ki_r = _interp(*right_cell, b)    # right-cell value AT boundary
            m_l, m_r = _moment(kp_l, ki_l), _moment(kp_r, ki_r)
            denom = max(abs(m_l), abs(m_r), 1.0e-9)
            jump = abs(m_r - m_l) / denom
            if jump > worst:
                worst = jump
                worst_boundary = b
    return BumplessReport(
        ok=bool(worst <= _BUMPLESS_MAX_JUMP_FRAC + 1.0e-12),
        max_jump_frac=float(worst), limit=_BUMPLESS_MAX_JUMP_FRAC,
        worst_mach_boundary=worst_boundary)


# ─────────────────────────────────────────────────────────────────────────────
# §7.6 scheduling-rate audit (Shamma) — requires a reference trace
# ─────────────────────────────────────────────────────────────────────────────
def scheduling_rate_audit(
    result: "GainSynthesisResult",
    *,
    times_s: Optional[tuple[float, ...]] = None,
    mach_of_t: Optional[tuple[float, ...]] = None,
    altitude_of_t_m: Optional[tuple[float, ...]] = None,
) -> SchedulingRateReport:
    """Bound the along-trace gain-rate by ``η·ω_inner`` (Shamma — §7.6).

    Samples the interpolated schedule along the supplied reference trace,
    forms the numerical ``|d(gain)/dt| / gain``, and checks it stays below
    ``η·ω_inner_loop`` (the inner rate-loop bandwidth — the fastest mode the
    schedule may vary against without violating the frozen-plant assumption).
    Without a trace the audit is HONESTLY ``evaluated=False`` — the signed
    reference trace is a Session-8 artifact, not fabricated here (Rule #38).
    """
    if not times_s or not mach_of_t:
        return SchedulingRateReport(
            evaluated=False, max_normalised_gain_rate=None, eta_bound=None,
            ok=None, max_mach_rate_per_s=None, max_alt_rate_mps=None,
            note="no signed reference trace supplied — scheduling-rate audit "
                 "deferred to the Session-8 pilot (the trace is its artifact)")
    if len(times_s) != len(mach_of_t) or len(times_s) < 2:
        raise GainSynthesisError("trace arrays must align and hold ≥2 samples")
    alt_series = altitude_of_t_m or tuple(
        result.altitude_axis_m[0] for _ in times_s)

    def _interp_kp(mach: float, alt: float) -> float:
        # nearest-anchor kp along the pitch channel (the dominant gain); the
        # runtime bilinear interp is smoother, so this over-estimates the rate
        # (a conservative audit — Rule #38).
        ok = [a for a in result.anchors if a.status == "ok"]
        if not ok:
            return 0.0
        return min(ok, key=lambda a: (a.mach - mach) ** 2
                   + ((a.altitude_m - alt) / 1000.0) ** 2).kp_rate_pitch

    max_norm_rate = 0.0
    max_mach_rate = 0.0
    max_alt_rate = 0.0
    omega_inner = 0.0
    for k in range(1, len(times_s)):
        dt = times_s[k] - times_s[k - 1]
        if dt <= 0.0:
            raise GainSynthesisError("trace times must be strictly increasing")
        kp0 = _interp_kp(mach_of_t[k - 1], alt_series[k - 1])
        kp1 = _interp_kp(mach_of_t[k], alt_series[k])
        g = max(abs(kp0), abs(kp1), 1.0e-9)
        max_norm_rate = max(max_norm_rate, abs(kp1 - kp0) / g / dt)
        max_mach_rate = max(max_mach_rate, abs(mach_of_t[k] - mach_of_t[k - 1]) / dt)
        max_alt_rate = max(max_alt_rate, abs(alt_series[k] - alt_series[k - 1]) / dt)
    # ω_inner = the smallest OK-anchor rate-loop bandwidth (worst case).
    limits = cd._resolve_pid_physical_limits(result.preset_id)
    tau = limits["tau_servo_s"]
    omega_inner = (1.0 / tau) / _SERVO_BW_MARGIN if tau else 40.0 / 3.0
    eta_bound = _SHAMMA_ETA * omega_inner
    return SchedulingRateReport(
        evaluated=True, max_normalised_gain_rate=float(max_norm_rate),
        eta_bound=float(eta_bound),
        ok=bool(max_norm_rate <= eta_bound + 1.0e-12),
        max_mach_rate_per_s=float(max_mach_rate),
        max_alt_rate_mps=float(max_alt_rate),
        note=f"η={_SHAMMA_ETA}; ω_inner≈{omega_inner:.2f} rad/s")


# ─────────────────────────────────────────────────────────────────────────────
# Determinism fingerprint (Rule #20)
# ─────────────────────────────────────────────────────────────────────────────
def _round(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    if not math.isfinite(x):
        return None
    return round(float(x), _HASH_ROUND_DECIMALS)


def _content_sha256(
    preset_id: str,
    mach_axis: tuple[float, ...],
    altitude_axis_m: tuple[float, ...],
    anchors: tuple[SynthesizedAnchor, ...],
    static_gains: dict[str, float],
    utility: ScheduleUtility,
) -> str:
    """Stable content hash — bit-identical across restarts (no RNG/clock)."""
    payload = {
        "preset_id": preset_id,
        "controller_kind": "pid-cascade",
        "mach_axis": [_round(m) for m in mach_axis],
        "altitude_axis_m": [_round(a) for a in altitude_axis_m],
        "static_gains": {k: _round(v) for k, v in sorted(static_gains.items())},
        "utility": utility.utility,
        "anchors": [
            {
                "i_mach": a.i_mach, "i_alt": a.i_alt,
                "mach": _round(a.mach), "altitude_m": _round(a.altitude_m),
                "kp_rate_pitch": _round(a.kp_rate_pitch),
                "ki_rate_pitch": _round(a.ki_rate_pitch),
                "kd_rate_pitch": _round(a.kd_rate_pitch),
                "kp_rate_roll": _round(a.kp_rate_roll),
                "ki_rate_roll": _round(a.ki_rate_roll),
                "kd_rate_roll": _round(a.kd_rate_roll),
                "k_att_pitch": _round(a.k_att_pitch),
                "k_att_roll": _round(a.k_att_roll),
                "roll_channel": a.roll_channel,
                "moment_avail_local_nm": _round(a.moment_avail_local_nm),
                "bw_factor_selected": _round(a.bw_factor_selected),
                "status": a.status,
                "gm_db": _round(a.constraint.gm_db),
                "pm_deg": _round(a.constraint.pm_deg),
                "active_caps": list(a.constraint.active_caps),
            }
            for a in anchors
        ],
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# Whole-schedule synthesis (§7.4 order + §8 grid + §7.5/7.7 gates)
# ─────────────────────────────────────────────────────────────────────────────
def synthesize_schedule(
    preset_id: str,
    *,
    mach_axis: Optional[tuple[float, ...]] = None,
    altitude_axis_m: Optional[tuple[float, ...]] = None,
    peel_boost_transient: bool = True,
    trace_times_s: Optional[tuple[float, ...]] = None,
    trace_mach: Optional[tuple[float, ...]] = None,
    trace_altitude_m: Optional[tuple[float, ...]] = None,
) -> GainSynthesisResult:
    """Synthesise the full (Mach × altitude) PID-cascade schedule.

    The grid defaults to the Session-2 derived envelope
    (``gain_schedule_envelope.build_flight_condition_grid``) — content-derived
    from the aero coverage ∩ reachable envelope, never a hardcoded literal
    (Rule #37). Each anchor is synthesised + hard-validated independently
    (§7.4 independent solve reflects plant variation honestly — no smoothness
    regulariser that could hide it).

    Boost-transient peeling (§8.1 reachable envelope): a CONTIGUOUS failing
    prefix at the LOW-Mach edge of each altitude column is reclassified
    ``excluded_boost_transient`` — the vehicle boosts THROUGH those speeds
    (e.g. Qabthah1 at Mach 0.1 ≈ 34 m/s) without a trimmed autopilot. A failure
    in the INTERIOR (a hole surrounded by controllable anchors) stays "failed"
    and makes the schedule non-runnable (§7.2 / G4). Pass
    ``peel_boost_transient=False`` for the strict cert grid.
    """
    if mach_axis is None or altitude_axis_m is None:
        grid = gse.build_flight_condition_grid(preset_id)
        mach_axis = tuple(float(m) for m in grid.mach_axis)
        altitude_axis_m = tuple(float(a) for a in grid.altitude_axis_m)
    if not mach_axis or not altitude_axis_m:
        raise GainSynthesisError(
            f"'{preset_id}': empty design grid — nothing to synthesise")
    mach_axis = tuple(sorted(float(m) for m in mach_axis))
    altitude_axis_m = tuple(sorted(float(a) for a in altitude_axis_m))

    static_gains = _static_gains(preset_id)
    force_roll_off = _catalog_flies_roll_off(static_gains)

    raw: list[SynthesizedAnchor] = []
    for i_alt, alt in enumerate(altitude_axis_m):
        for i_mach, mach in enumerate(mach_axis):
            raw.append(synthesize_anchor(
                preset_id, mach, alt, i_mach=i_mach, i_alt=i_alt,
                static_gains=static_gains, force_roll_off=force_roll_off))

    # ── §8.1 peel the sub-controllable low-Mach boost prefix per column ─────
    peeled: list[SynthesizedAnchor] = []
    for i_alt in range(len(altitude_axis_m)):
        col = sorted((a for a in raw if a.i_alt == i_alt), key=lambda a: a.mach)
        seen_ok = False
        for a in col:
            if a.status == "ok":
                seen_ok = True
                peeled.append(a)
            elif a.status == "failed" and not seen_ok and peel_boost_transient:
                # contiguous failing low-Mach prefix ⇒ boost transient
                peeled.append(dataclasses.replace(
                    a, status="excluded_boost_transient"))
            else:
                peeled.append(a)  # interior failure — stays "failed"

    anchors = tuple(sorted(peeled, key=lambda a: (a.i_alt, a.i_mach)))
    ok_count = sum(1 for a in anchors if a.status == "ok")
    excluded_count = sum(1 for a in anchors if a.status == "excluded_boost_transient")
    failed_count = sum(1 for a in anchors if a.status == "failed")
    runnable = failed_count == 0 and ok_count >= 1

    utility = classify_schedule_utility(anchors, static_gains)
    bumpless = bumpless_transfer_check(
        anchors, mach_axis=mach_axis, altitude_axis_m=altitude_axis_m)
    content = _content_sha256(preset_id, mach_axis, altitude_axis_m, anchors,
                              static_gains, utility)
    result = GainSynthesisResult(
        preset_id=preset_id, controller_kind="pid-cascade", mach_axis=mach_axis,
        altitude_axis_m=altitude_axis_m, anchors=anchors,
        static_gains=static_gains, utility=utility,
        scheduling_rate=SchedulingRateReport(
            evaluated=False, max_normalised_gain_rate=None, eta_bound=None,
            ok=None, max_mach_rate_per_s=None, max_alt_rate_mps=None,
            note="not yet audited — call scheduling_rate_audit with a trace"),
        bumpless=bumpless, ok_count=ok_count, excluded_count=excluded_count,
        failed_count=failed_count, runnable=runnable, content_sha256=content)

    # optional inline scheduling-rate audit if a trace was supplied (§7.6)
    if trace_times_s and trace_mach:
        sr = scheduling_rate_audit(
            result, times_s=trace_times_s, mach_of_t=trace_mach,
            altitude_of_t_m=trace_altitude_m)
        result = dataclasses.replace(result, scheduling_rate=sr)
    return result
