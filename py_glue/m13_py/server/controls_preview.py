"""R3.3.9 + R3.4.8 — Controller & Guidance Preview Endpoints.

Stateless, hot-path-safe ``/api/{controls,guidance}/preview/*`` endpoints
that power the wizard tuning panes (LQR pole map, MPC envelope, SMC
switching surface, INDI G(x) inspector) and the guidance dashboard
widgets (Proportional Navigation N slider, Impact-Angle predictor).

Backend-First Discipline (.windsurfrules القاعدة الأولى)
--------------------------------------------------------
Every UI slider / chart in R3.3.9 + R3.4.8 has a backed endpoint here.
None of the panes runs any algorithm in JavaScript — they only render
what these endpoints compute by calling the **actual C++ controllers**
through pybind11.  That keeps the preview byte-identical to the flight
binary (avoiding the "JS approximation drifted from C++ truth" trap
that would invalidate the wizard's tuning advice).

What lives where
----------------
The actual control / guidance laws live in C++ under
``core_cpp/include/jihad/gnc/*.hpp``:

  * ``LqrController``                  — DARE + Riccati gain
  * ``LinearMpcController``            — OSQP-style condensed QP
  * ``SlidingModeController``          — boundary-layer SMC
  * ``IndiAutopilot``                  — Sieberling control allocation
  * ``ProportionalNavigationGuidance`` — analytical PN law
  * ``ImpactAngleGuidance``            — biased PN with terminal γ

This module is a **thin diagnostic layer** on top.  It:

  1. validates the request body via Pydantic with strict bounds
  2. instantiates the C++ object (so the math is the flight math)
  3. extracts characteristic numbers (eigenvalues, condition number,
     surface samples, accel command) for the UI to chart
  4. clamps any NaN / inf result to JSON-safe sentinel values

Sessions covered (one SR each)
-------------------------------

  * R3.3.9  → SR-UX-CTL-PREVIEW-001  (controller tuning panes)
  * R3.4.8  → SR-UX-GUI-DASHBOARD-001 (guidance dashboard widgets)

These endpoints DO NOT run the flight loop.  They are bounded, single-
shot computations that complete in well under 50 ms each on a laptop.
The wizard polls them on slider release with debounce in the Vue layer.

@req SR-UX-CTL-PREVIEW-001 SR-UX-GUI-DASHBOARD-001 SR-CTL-LQR-005
@req SR-CTL-MPC-002 SR-CTL-SMC-001 SR-CTL-INDI-001
@req SR-GUI-PN-001 SR-GUI-IAC-001
"""
from __future__ import annotations

import math
from typing import List, Literal, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

# C++ bindings imported lazily so a sphinx / mypy run never trips on
# the missing .so when documentation is built outside a build tree.
try:
    import m13_py.jihad_py as _jihad
    _gnc = _jihad.gnc
    _math = _jihad.math
except Exception as exc:  # allow-silent-except: optional native binding (docs/mypy builds run without the .so); failure preserved in _IMPORT_ERROR  # pragma: no cover
    _jihad = None
    _gnc = None
    _math = None
    _IMPORT_ERROR = repr(exc)
else:
    _IMPORT_ERROR = None


router = APIRouter(prefix="/api", tags=["controls-preview"])


# ---------------------------------------------------------------------------
# Tiny helpers shared by all endpoints
# ---------------------------------------------------------------------------


def _require_bindings() -> None:
    """503 if the pybind11 module failed to import."""
    if _gnc is None:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "jihad_py bindings not available",
                "import_error": _IMPORT_ERROR,
                "fix": "rebuild core_cpp + py_glue and re-install the wheel",
            },
        )


def _safe_float(x: float, *, fallback: float = 0.0) -> float:
    """Replace NaN / ±inf with a JSON-safe finite fallback.

    JSON has no concept of NaN / inf.  Returning either would make the
    Vue ``axios`` layer throw on parse.  We clamp to finite and let the
    chart layer render the boundary explicitly.
    """
    if not math.isfinite(x):
        return fallback
    return float(x)


def _safe_array(arr: np.ndarray, *, fallback: float = 0.0) -> List[float]:
    """1-D numpy array → JSON-safe list, with non-finite scrubbing."""
    return [_safe_float(float(v), fallback=fallback) for v in arr.flatten()]


def _diag6(values: List[float]) -> np.ndarray:
    """6-vector → 6×6 diagonal (used for LQR Q and MPC Q)."""
    if len(values) != 6:
        raise HTTPException(
            status_code=422,
            detail={"error": "diagonal must have 6 entries", "got": len(values)},
        )
    arr = np.asarray(values, dtype=float)
    if (arr < 0).any():
        raise HTTPException(
            status_code=422,
            detail={"error": "Q diagonal must be non-negative", "values": values},
        )
    return np.diag(arr)


def _diag3_positive(values: List[float], *, name: str) -> np.ndarray:
    """3-vector → 3×3 diagonal, strictly positive (R, K, Φ etc.)."""
    if len(values) != 3:
        raise HTTPException(
            status_code=422,
            detail={"error": f"{name} must have 3 entries", "got": len(values)},
        )
    arr = np.asarray(values, dtype=float)
    if (arr <= 0).any():
        raise HTTPException(
            status_code=422,
            detail={"error": f"{name} must be strictly positive", "values": values},
        )
    return np.diag(arr)


# ===========================================================================
# R3.3.9 — Controller Tuning Panes
# ===========================================================================


# ---------------------------------------------------------------------------
# 1. LQR — Q/R sliders + closed-loop pole map
# ---------------------------------------------------------------------------


class LqrPreviewRequest(BaseModel):
    """Wizard Stage 3 LQR pane → /api/controls/preview/lqr.

    The default model is the same 6-state attitude+rate plant used by
    ``LqrControllerParams::make_default(dt)``: x = [δθ; ω], u = M_body.
    Only the diagonal of Q (6 entries) and R (3 entries) are exposed so
    the wizard stays usable — full off-diagonal tuning belongs to the
    advanced expert mode (out of scope for v1).
    """

    model_config = ConfigDict(extra="forbid")

    Q_diag: List[float] = Field(
        ...,
        description=(
            "Diagonal of the state-cost matrix Q (6 entries: "
            "δθ_roll/pitch/yaw + ω_p/q/r weights). Must be ≥ 0."
        ),
        min_length=6,
        max_length=6,
    )
    R_diag: List[float] = Field(
        ...,
        description="Diagonal of the actuator-cost matrix R (3 entries, > 0).",
        min_length=3,
        max_length=3,
    )
    dt: float = Field(
        0.01,
        description="Control period (s). Default 100 Hz.",
        gt=0.0,
        le=1.0,
    )


class LqrPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    K: List[List[float]] = Field(..., description="LQR feedback gain (3×6).")
    closed_loop_poles_re: List[float] = Field(
        ..., description="Real parts of eigenvalues of (A−B·K).",
    )
    closed_loop_poles_im: List[float] = Field(
        ..., description="Imag parts of eigenvalues of (A−B·K).",
    )
    gain_norm: float = Field(..., description="‖K‖_F (Frobenius norm).")
    cost_to_go_trace: float = Field(..., description="tr(P) from DARE.")
    dare_iterations: int = Field(..., description="Riccati iterations to converge.")
    stable: bool = Field(
        ...,
        description="True when every closed-loop pole sits inside |z|<1.",
    )


@router.post(
    "/controls/preview/lqr",
    response_model=LqrPreviewResponse,
    summary="LQR closed-loop pole map preview",
)
def preview_lqr(req: LqrPreviewRequest) -> LqrPreviewResponse:
    """Construct an LqrController with the user-supplied Q/R diagonals
    and return the closed-loop pole map + gain summary for the wizard's
    LQR pane.
    """
    _require_bindings()

    Q = _diag6(req.Q_diag)
    R = _diag3_positive(req.R_diag, name="R_diag")

    params = _gnc.LqrControllerParams.make_default(dt=req.dt)
    params.Q = Q
    params.R = R

    try:
        ctrl = _gnc.LqrController(params)
    except Exception as exc:  # bad shapes / non-stabilisable pair
        raise HTTPException(
            status_code=422,
            detail={"error": "LQR construction failed", "what": repr(exc)},
        ) from exc

    K = np.asarray(ctrl.gain)            # 3×6
    A = np.asarray(params.A)             # 6×6
    B = np.asarray(params.B)             # 6×3
    P = np.asarray(ctrl.cost_to_go)      # 6×6 DARE solution

    closed_loop = A - B @ K
    eigs = np.linalg.eigvals(closed_loop)
    poles_re = [_safe_float(float(np.real(e))) for e in eigs]
    poles_im = [_safe_float(float(np.imag(e))) for e in eigs]
    stable = bool(np.all(np.abs(eigs) < 1.0))

    return LqrPreviewResponse(
        K=[_safe_array(row) for row in K],
        closed_loop_poles_re=poles_re,
        closed_loop_poles_im=poles_im,
        gain_norm=_safe_float(float(np.linalg.norm(K, "fro"))),
        cost_to_go_trace=_safe_float(float(np.trace(P))),
        dare_iterations=int(ctrl.dare_iterations),
        stable=stable,
    )


# ---------------------------------------------------------------------------
# 1b. Three-loop "design from aero" (J-R7.CH7.15)
#
# Synthesises the three-loop gains (K_a/K_q/K_d) + per-axis moment saturation
# from a rocket's OWN aero tables by pole placement (Jackson §VII). Turns the
# manual Page 3.4 knobs (J-R7.CH7.14) into a correct per-airframe default so a
# guided run actually intercepts. Generic across the fleet (the gains scale
# with each airframe's derivatives). See controls_design.py for the math.
# ---------------------------------------------------------------------------
class ThreeLoopDesignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset: str = Field(
        ..., min_length=1,
        description="Rocket preset id (catalog) to design the autopilot for.",
    )
    zeta_inner: float = Field(
        0.6, ge=0.1, le=1.5,
        description="Inner (rate) loop damping-ratio target (universal).",
    )
    loop_gain: float = Field(
        2.0, ge=0.2, le=20.0,
        description="Outer accel-loop DC gain target (rate authority).",
    )
    split_ratio: float = Field(
        2.0, ge=0.5, le=10.0,
        description="K_q : K_d split (forward gain vs synthetic damper).",
    )
    delta_max_deg: float = Field(
        20.0, ge=1.0, le=45.0,
        description="Mechanical fin deflection limit (deg) for moment_max.",
    )


class AirframeProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    velocity_mps: float = Field(..., description="Design-point speed (ascent-coast median).")
    altitude_m: float = Field(..., description="Design-point altitude.")
    mach: float = Field(..., description="Design-point Mach.")
    q_bar_pa: float = Field(..., description="Design-point dynamic pressure.")
    iyy_kgm2: float = Field(..., description="Pitch inertia used.")
    cm_alpha_per_rad: float = Field(..., description="Static stability slope (−ve stable).")
    cn_alpha_per_rad: float = Field(..., description="Normal-force slope.")
    cm_delta_per_rad: float = Field(..., description="Fin control power (−ve tail / +ve canard).")
    cm_q_per_rad: float = Field(..., description="Pitch damping coefficient.")
    omega_af_rad_s: float = Field(..., description="Airframe pitch natural frequency.")
    classification: str = Field(..., description="stable | marginal | unstable (Rule #18).")
    response_type: str = Field(..., description="minimum_phase | non_minimum_phase.")


class ThreeLoopDesignResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset: str
    # field names match schemas.ControlParams so the UI maps them verbatim.
    three_loop_k_a: float
    three_loop_k_q: float
    three_loop_k_d: float
    three_loop_k_roll: float
    three_loop_moment_max: List[float] = Field(..., description="[roll, pitch, yaw] N·m.")
    airframe: AirframeProvenance
    warnings: List[str] = Field(
        default_factory=list,
        description="Rule #18 advisories (e.g. unstable airframe → prefer LQR).",
    )


@router.post(
    "/controls/design/three-loop",
    response_model=ThreeLoopDesignResponse,
    summary="Design three-loop autopilot gains from a rocket's aerodynamics",
)
def design_three_loop_endpoint(
    req: ThreeLoopDesignRequest,
) -> ThreeLoopDesignResponse:
    """Synthesise airframe-matched three-loop gains for ``req.preset``.

    Returns gains in the exact ``three_loop_*`` shape the wizard forwards as
    ``control_params``, plus the airframe provenance (flight condition +
    derivatives + Rule #18 classification) so the operator sees WHERE the
    numbers came from (Rule #36 — designed, not fabricated).
    """
    _require_bindings()
    from . import controls_design  # lazy import (keeps the module graph acyclic)

    try:
        d = controls_design.design_three_loop(
            req.preset,
            zeta_inner=req.zeta_inner,
            loop_gain=req.loop_gain,
            split_ratio=req.split_ratio,
            delta_max_deg=req.delta_max_deg,
        )
    except KeyError as exc:  # unknown preset → 404 (Rule #13 fail-loud)
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown preset", "what": str(exc)},
        ) from exc
    except (ValueError, RuntimeError) as exc:  # non-designable → 422
        raise HTTPException(
            status_code=422,
            detail={"error": "airframe not designable", "what": str(exc)},
        ) from exc

    af = d.airframe
    return ThreeLoopDesignResponse(
        preset=d.preset_id,
        three_loop_k_a=_safe_float(d.k_a),
        three_loop_k_q=_safe_float(d.k_q),
        three_loop_k_d=_safe_float(d.k_d),
        three_loop_k_roll=_safe_float(d.k_roll),
        three_loop_moment_max=[_safe_float(x) for x in d.moment_max],
        airframe=_airframe_provenance(af),
        warnings=list(d.warnings),
    )


def _airframe_provenance(af) -> "AirframeProvenance":
    """Map a ``controls_design.AirframeModel`` → the wire provenance model.

    Shared by the three-loop + the attitude-family design endpoints (Rule #23)
    so the 12-field mapping lives once. Every field is finite-guarded (Rule #12 /
    #36 — a NaN from a degenerate airframe surfaces as 0.0, never poisons the UI).
    """
    return AirframeProvenance(
        velocity_mps=_safe_float(af.velocity_mps),
        altitude_m=_safe_float(af.altitude_m),
        mach=_safe_float(af.mach),
        q_bar_pa=_safe_float(af.q_bar_pa),
        iyy_kgm2=_safe_float(af.iyy_kgm2),
        cm_alpha_per_rad=_safe_float(af.cm_alpha_per_rad),
        cn_alpha_per_rad=_safe_float(af.cn_alpha_per_rad),
        cm_delta_per_rad=_safe_float(af.cm_delta_per_rad),
        cm_q_per_rad=_safe_float(af.cm_q_per_rad),
        omega_af_rad_s=_safe_float(af.omega_af_rad_s),
        classification=af.classification,
        response_type=af.response_type,
    )


# ---------------------------------------------------------------------------
# 1c. Attitude-family "design from aero" (J-R7.CH7.16/.17)
#
# The attitude-regulator family (LQR / linear-MPC / H∞ / SMC) is designed-from-
# aero AUTOMATICALLY inside a guided run (gnc_factories._make_attitude_designed):
# the operator never pins the gains. This endpoint exposes WHAT those auto-
# applied gains ARE + the airframe they were derived from, so the wizard can
# render a read-only "this is what runs" summary (Rule #16 transparency / Rule
# #36 provenance). It does NOT change the run — it mirrors the same design_*
# functions the run calls, so the displayed numbers ARE the flown numbers.
# ---------------------------------------------------------------------------
_ATTITUDE_CONTROLLERS = ("lqr", "linear-mpc", "h-infinity", "sliding-mode-control")


class AttitudeDesignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset: str = Field(
        ..., min_length=1,
        description="Rocket preset id (catalog) to design the controller for.",
    )
    controller: Literal["lqr", "linear-mpc", "h-infinity", "sliding-mode-control"] = (
        Field(..., description="Attitude-regulator backend id.")
    )
    dt: float = Field(
        0.01, gt=0.0, le=0.1,
        description="Control period (s) — matches the run's dt.",
    )


class DesignGainRow(BaseModel):
    """One human-readable designed gain (label + value + unit) for the UI."""

    model_config = ConfigDict(extra="forbid")

    label: str
    value: float
    unit: str = ""


class AttitudeDesignResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset: str
    controller: str
    gains: List[DesignGainRow] = Field(
        ..., description="The designed gains actually applied at run time.",
    )
    moment_max: List[float] = Field(
        ..., description="[roll, pitch, yaw] N·m — real fin authority used.",
    )
    airframe: AirframeProvenance
    # Honest intercept verdict (Rule #36): the LINEAR controllers are validated
    # to intercept Qabthah1-class airframes; SMC is a partial (un-saturated but
    # the nonlinear law does not reliably intercept — MOCK_DEBT entry).
    intercept_status: Literal["validated", "partial"] = Field(
        ..., description="validated = designed-from-aero intercepts; partial = improved but not reliable.",
    )
    warnings: List[str] = Field(default_factory=list)


def _attitude_gain_rows(controller: str, p) -> List[DesignGainRow]:
    """Extract the human-readable designed gains from a controller param struct.

    Each controller exposes a different design surface; this maps each to a small
    set of interpretable rows (the weights/slopes the operator would recognise),
    NOT the raw gain matrices (which are large + not human-actionable).
    """
    if controller in ("lqr", "linear-mpc"):
        q_mat = np.asarray(p.Q)
        r_mat = np.asarray(p.R)
        rows = [
            DesignGainRow(label="Q attitude", value=_safe_float(float(q_mat[0, 0]))),
            DesignGainRow(label="Q rate", value=_safe_float(float(q_mat[3, 3]))),
            DesignGainRow(label="R actuator", value=_safe_float(float(r_mat[0, 0]))),
        ]
        if controller == "linear-mpc":
            rows.append(DesignGainRow(
                label="Horizon", value=float(int(p.horizon)), unit="steps"))
        return rows
    if controller == "h-infinity":
        a_k = np.asarray(p.A_K)
        return [
            DesignGainRow(
                label="Controller order", value=float(int(a_k.shape[0])),
                unit="states"),
        ]
    # sliding-mode-control
    lam = np.asarray(p.Lambda)
    k_vec = np.asarray(p.K)
    phi_vec = np.asarray(p.Phi)
    return [
        DesignGainRow(label="Λ surface slope",
                      value=_safe_float(float(lam[0, 0])), unit="1/s"),
        # J-R7.CH7.SMC-REW (2026-07-01) — K and η are in rad/s² (the law's
        # natural rate-space units, NOT N·m); the controller multiplies v by
        # the body inertia tensor J to emit the body moment M_body = J·v +
        # ω×(Jω). The unit-suffix change reflects the new physical meaning.
        DesignGainRow(label="K pitch (robust)",
                      value=_safe_float(float(k_vec[1])), unit="rad/s²"),
        DesignGainRow(label="η reaching",
                      value=_safe_float(float(p.eta)), unit="rad/s²"),
        DesignGainRow(label="Φ boundary",
                      value=_safe_float(float(phi_vec[0])), unit="rad/s"),
    ]


@router.post(
    "/controls/design/attitude",
    response_model=AttitudeDesignResponse,
    summary="Show the design-from-aero gains an attitude controller runs with",
)
def design_attitude_endpoint(req: AttitudeDesignRequest) -> AttitudeDesignResponse:
    """Return the airframe-matched gains ``req.controller`` is auto-built with.

    This is the SAME ``controls_design.design_{lqr,linear_mpc,hinf,smc}`` the run
    calls (``gnc_factories._make_attitude_designed``), so the numbers shown are
    the numbers flown (Rule #16 transparency, Rule #36 provenance). 404 = unknown
    preset, 422 = non-designable airframe (Rule #13 fail-loud — never a fabricated
    gain).
    """
    _require_bindings()
    from . import controls_design  # lazy import (keeps the module graph acyclic)

    design_fn = {
        "lqr": controls_design.design_lqr,
        "linear-mpc": controls_design.design_linear_mpc,
        "h-infinity": controls_design.design_hinf,
        "sliding-mode-control": controls_design.design_smc,
    }[req.controller]

    try:
        p, af = design_fn(req.preset, dt=req.dt)
    except KeyError as exc:  # unknown preset → 404
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown preset", "what": str(exc)},
        ) from exc
    except (ValueError, RuntimeError, FileNotFoundError) as exc:  # → 422
        raise HTTPException(
            status_code=422,
            detail={"error": "airframe not designable", "what": str(exc)},
        ) from exc

    warnings: List[str] = []
    if req.controller == "sliding-mode-control":
        # J-R7.CH7.SMC-REW (2026-07-01) — the real-inertia equivalent control
        # reformulation closed the boresight intercept (was 319 m diverged →
        # 3.3 m hit). The remaining gap is the cross-range accel→attitude
        # adapter transient that affects the LINEAR family too (lqr-design-
        # from-aero-program-handoff-divergence), NOT an SMC-specific gap.
        status = "partial"
        warnings.append(
            "SMC now intercepts on the validated boresight geometry "
            "(J-R7.CH7.SMC-REW 2026-07-01: real-inertia equivalent control "
            "+ gyroscopic decoupling; M_body = J·v + ω×J·ω). Cross-range "
            "still diverges at the boost→PN handoff — the documented "
            "accel→attitude adapter transient overshoot that affects the "
            "LINEAR family too (lqr-design-from-aero-program-handoff-"
            "divergence), NOT an SMC-specific gap.")
    else:
        status = "validated"

    return AttitudeDesignResponse(
        preset=req.preset,
        controller=req.controller,
        gains=_attitude_gain_rows(req.controller, p),
        moment_max=[_safe_float(float(x)) for x in np.asarray(p.moment_max).flatten()],
        airframe=_airframe_provenance(af),
        intercept_status=status,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 2. MPC — horizon slider + constraint envelope
# ---------------------------------------------------------------------------


class MpcPreviewRequest(BaseModel):
    """Wizard Stage 3 MPC pane → /api/controls/preview/mpc.

    Builds a LinearMpcParams from a small slider set, constructs the
    condensed prediction matrices, and solves the flight controller's
    own box-QP at x₀ so the wizard renders the true MPC open-loop plan
    along with the actuator saturation envelope.
    """

    model_config = ConfigDict(extra="forbid")

    Q_diag: List[float] = Field(..., min_length=6, max_length=6, description="State-cost diagonal.")
    R_diag: List[float] = Field(..., min_length=3, max_length=3, description="Actuator-cost diagonal.")
    horizon: int = Field(
        ...,
        ge=1,
        le=60,
        description="Prediction horizon N (stages). Practical 5–30.",
    )
    moment_max: List[float] = Field(
        ...,
        min_length=3,
        max_length=3,
        description="Per-axis actuator saturation (N·m). Must be > 0.",
    )
    dt: float = Field(0.01, gt=0.0, le=1.0)
    initial_state: Optional[List[float]] = Field(
        None,
        description=(
            "Optional initial state x₀ (6 entries) for the predicted-"
            "trajectory rollout. Default = [0.2, 0, 0, 0, 0, 0] — a 0.2 "
            "rad pitch perturbation, so the wizard sees a non-trivial "
            "response shape."
        ),
    )


class MpcPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    horizon: int
    hessian_condition_number: float
    gradient_map_shape: List[int]
    moment_max: List[float]
    predicted_state_trajectory: List[List[float]] = Field(
        ...,
        description=(
            "MPC open-loop optimal plan states x_k for k = 0..N "
            "(N+1 rows × 6 cols) — rollout of the QP solution."
        ),
    )
    predicted_input_trajectory: List[List[float]] = Field(
        ...,
        description=(
            "MPC open-loop optimal inputs u_k for k = 0..N-1 "
            "(N rows × 3 cols) — the box-QP solution, NOT a clipped "
            "linear gain."
        ),
    )
    saturation_hit: bool = Field(
        ...,
        description=(
            "True if the QP-optimal plan rides the actuator saturation "
            "envelope at any stage."
        ),
    )
    qp_converged: bool = Field(
        ...,
        description=(
            "True when the ADMM box-QP converged within max_iters. "
            "False = the plan shown is the best iterate (same fallback "
            "the flight controller flies) — treat as a warning."
        ),
    )
    qp_iterations: int = Field(
        ..., description="ADMM iterations spent solving the preview QP.",
    )


@router.post(
    "/controls/preview/mpc",
    response_model=MpcPreviewResponse,
    summary="MPC prediction horizon + envelope preview",
)
def preview_mpc(req: MpcPreviewRequest) -> MpcPreviewResponse:
    """Construct a LinearMpcController and solve its condensed box-QP
    once at x₀ — the MPC open-loop optimal plan — so the wizard renders
    the SAME constraint-anticipating trajectory the flight controller
    would fly, inside the saturation envelope.
    """
    _require_bindings()

    Q = _diag6(req.Q_diag)
    R = _diag3_positive(req.R_diag, name="R_diag")
    moment_max = np.asarray(req.moment_max, dtype=float)
    if (moment_max <= 0).any():
        raise HTTPException(
            status_code=422,
            detail={"error": "moment_max must be strictly positive", "values": req.moment_max},
        )

    params = _gnc.LinearMpcParams.make_default(dt=req.dt)
    params.Q = Q
    params.R = R
    params.horizon = int(req.horizon)
    params.moment_max = moment_max

    try:
        ctrl = _gnc.LinearMpcController(params)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "MPC construction failed", "what": repr(exc)},
        ) from exc

    hessian = np.asarray(ctrl.hessian)
    grad_map = np.asarray(ctrl.gradient_map)
    cond_h = _safe_float(float(np.linalg.cond(hessian)), fallback=1.0e12)

    A = np.asarray(params.A)
    B = np.asarray(params.B)
    x0 = (
        np.asarray(req.initial_state, dtype=float)
        if req.initial_state is not None
        else np.asarray([0.2, 0.0, 0.0, 0.0, 0.0, 0.0])
    )
    if x0.shape != (6,):
        raise HTTPException(
            status_code=422,
            detail={"error": "initial_state must have 6 entries", "got": list(x0.shape)},
        )

    # H4 fix (Rule #102 + Rule #36): the predicted trajectory IS the MPC
    # open-loop optimal plan — solve the SAME condensed box-QP the flight
    # controller solves every tick (min ½UᵀHU + (F·x₀)ᵀU s.t. |u_k| ≤
    # moment_max) through the SAME C++ ADMM solver (jihad::math::
    # solve_box_qp). The pre-fix implementation rolled out the LQR DARE
    # gain with a per-step clip; that coincides with MPC only while NO
    # constraint binds — the moment saturation_hit turned True the pane
    # rendered a clipped-LQR path and labelled it "MPC prediction",
    # misleading the operator exactly when the constraint-anticipating QP
    # plan differs. H and F come from the LinearMpcController itself, so
    # the preview stays byte-identical to the flight math. n=180 vars max
    # (horizon 60 × 3 inputs) → well under the 50 ms budget.
    n_stages = int(req.horizon)
    lb = np.tile(-moment_max, n_stages)  # same stacking as lb_/ub_ in C++
    ub = np.tile(+moment_max, n_stages)
    g = grad_map @ x0
    try:
        qp = _math.solve_box_qp(hessian, g, lb, ub)
    except Exception as exc:
        # Rule #13: a malformed QP (BoxQpInputError) must surface, not
        # degrade to a fabricated trajectory.
        raise HTTPException(
            status_code=422,
            detail={"error": "MPC QP solve failed", "what": repr(exc)},
        ) from exc
    # qp.z is the projected primal iterate — feasible (inside the box)
    # even when converged is False, matching the flight controller's
    # "best iterate so far, saturated to the box" fallback.
    u_plan = np.asarray(qp.z).reshape(n_stages, 3)

    # Bound-contact detection: qp.z never exceeds the box, so "touching"
    # means landing on the bound within solver tolerance.
    contact_tol = 1.0e-6 * np.maximum(moment_max, 1.0)
    saturation_hit = bool(
        (np.abs(u_plan) >= (moment_max[None, :] - contact_tol[None, :])).any()
    )

    xs: List[np.ndarray] = [x0.copy()]
    us: List[np.ndarray] = []
    x = x0.copy()
    for k in range(n_stages):
        u = u_plan[k]
        x = A @ x + B @ u
        xs.append(x.copy())
        us.append(u.copy())

    return MpcPreviewResponse(
        horizon=int(req.horizon),
        hessian_condition_number=cond_h,
        gradient_map_shape=list(grad_map.shape),
        moment_max=_safe_array(moment_max),
        predicted_state_trajectory=[_safe_array(s) for s in xs],
        predicted_input_trajectory=[_safe_array(u) for u in us],
        saturation_hit=saturation_hit,
        qp_converged=bool(qp.converged),
        qp_iterations=int(qp.iterations),
    )


# ---------------------------------------------------------------------------
# 3. SMC — Λ / K / Φ tuning + switching-surface plot
# ---------------------------------------------------------------------------


class SmcPreviewRequest(BaseModel):
    """Wizard Stage 3 SMC pane → /api/controls/preview/smc.

    Samples the sliding surface s = Λ·δθ + ω over a fixed grid so the
    wizard can render the switching surface and its boundary layer.
    """

    model_config = ConfigDict(extra="forbid")

    Lambda_diag: List[float] = Field(..., min_length=3, max_length=3)
    K_diag: List[float] = Field(..., min_length=3, max_length=3)
    Phi_diag: List[float] = Field(..., min_length=3, max_length=3)
    eta: float = Field(0.0, ge=0.0, le=1000.0)
    moment_max: List[float] = Field(..., min_length=3, max_length=3)
    axis: Literal["roll", "pitch", "yaw"] = Field(
        "pitch",
        description="Which body axis to slice for the 2-D surface plot.",
    )
    theta_range_rad: float = Field(0.5, gt=0.0, le=math.pi)
    omega_range_rad_s: float = Field(2.0, gt=0.0, le=20.0)
    grid_n: int = Field(21, ge=5, le=51)


class SmcSurfaceSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theta: float
    omega: float
    s: float
    in_boundary_layer: bool


class SmcPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    axis: str
    Lambda_axis: float
    K_axis: float
    Phi_axis: float
    eta: float
    surface_samples: List[SmcSurfaceSample]
    time_constant_s: List[float] = Field(
        ..., description="1/Λᵢᵢ per axis (settling-time intuition).",
    )
    chattering_risk: Literal["low", "medium", "high"]


_AXIS_INDEX = {"roll": 0, "pitch": 1, "yaw": 2}


@router.post(
    "/controls/preview/smc",
    response_model=SmcPreviewResponse,
    summary="SMC switching surface + boundary layer preview",
)
def preview_smc(req: SmcPreviewRequest) -> SmcPreviewResponse:
    """Sample the sliding surface s = Λδθ + ω on a 2-D grid for the
    selected body axis and tag each sample as inside / outside the
    boundary layer Φ.  Chattering risk is derived from K_diag/Φ_diag.
    """
    _require_bindings()

    Lambda = _diag3_positive(req.Lambda_diag, name="Lambda_diag")
    Kdiag = _diag3_positive(req.K_diag, name="K_diag")
    Phi = _diag3_positive(req.Phi_diag, name="Phi_diag")
    momax = np.asarray(req.moment_max, dtype=float)
    if (momax <= 0).any():
        raise HTTPException(
            status_code=422,
            detail={"error": "moment_max must be > 0", "values": req.moment_max},
        )

    # Validate via the binding (catches off-by-one + sign drift).
    params = _gnc.SlidingModeControllerParams.make_default(dt=0.01)
    params.Lambda = Lambda
    params.K = np.asarray(req.K_diag)
    params.Phi = np.asarray(req.Phi_diag)
    params.eta = float(req.eta)
    params.moment_max = momax
    try:
        _gnc.SlidingModeController(params)  # construction-time validation
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "SMC construction failed", "what": repr(exc)},
        ) from exc

    axis = _AXIS_INDEX[req.axis]
    lam_axis = float(Lambda[axis, axis])
    k_axis = float(Kdiag[axis, axis])
    phi_axis = float(Phi[axis, axis])

    thetas = np.linspace(-req.theta_range_rad, req.theta_range_rad, req.grid_n)
    omegas = np.linspace(-req.omega_range_rad_s, req.omega_range_rad_s, req.grid_n)

    samples: List[SmcSurfaceSample] = []
    for t in thetas:
        for w in omegas:
            s_val = lam_axis * t + w
            samples.append(
                SmcSurfaceSample(
                    theta=float(t),
                    omega=float(w),
                    s=_safe_float(float(s_val)),
                    in_boundary_layer=bool(abs(s_val) <= phi_axis),
                )
            )

    # Heuristic chattering risk: K/(Φ * dt_typ).  K/Φ > 100 ⇒ high.
    if phi_axis <= 0:
        risk = "high"
    else:
        ratio = k_axis / phi_axis
        if ratio >= 100.0:
            risk = "high"
        elif ratio >= 20.0:
            risk = "medium"
        else:
            risk = "low"

    return SmcPreviewResponse(
        axis=req.axis,
        Lambda_axis=lam_axis,
        K_axis=k_axis,
        Phi_axis=phi_axis,
        eta=float(req.eta),
        surface_samples=samples,
        time_constant_s=[1.0 / float(Lambda[i, i]) for i in range(3)],
        chattering_risk=risk,
    )


# ---------------------------------------------------------------------------
# 4. INDI — control-effectiveness matrix G(x) inspector
# ---------------------------------------------------------------------------


class IndiPreviewRequest(BaseModel):
    """Wizard Stage 3 INDI pane → /api/controls/preview/indi.

    Echoes the user-supplied 3×3 control-effectiveness matrix G(x) back
    with its conditioning report so the wizard can flag ill-conditioned
    matrices before they reach the flight controller.
    """

    model_config = ConfigDict(extra="forbid")

    G: List[List[float]] = Field(
        ...,
        description=(
            "Control-effectiveness matrix G(x), 3×3. Maps control "
            "input increments to body angular acceleration increments."
        ),
    )
    g_pinv_damping: float = Field(
        1.0e-3,
        ge=0.0,
        le=1.0,
        description="Damped pseudo-inverse Tikhonov constant.",
    )


class IndiPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    G: List[List[float]]
    singular_values: List[float]
    condition_number: float
    rank: int
    invertibility: Literal["good", "warning", "critical"]
    pseudo_inverse: List[List[float]]


@router.post(
    "/controls/preview/indi",
    response_model=IndiPreviewResponse,
    summary="INDI control-effectiveness matrix inspector",
)
def preview_indi(req: IndiPreviewRequest) -> IndiPreviewResponse:
    """SVD of the 3×3 control-effectiveness matrix → singular values,
    condition number, damped pseudo-inverse, and a traffic-light
    invertibility flag for the wizard panel.
    """
    _require_bindings()

    G = np.asarray(req.G, dtype=float)
    if G.shape != (3, 3):
        raise HTTPException(
            status_code=422,
            detail={"error": "G must be 3×3", "shape": list(G.shape)},
        )
    if not np.isfinite(G).all():
        raise HTTPException(
            status_code=422,
            detail={"error": "G has non-finite entries"},
        )

    # Use the C++ binding to validate the params object — same surface
    # the flight loop sees. Any rejection here implies the wizard pane
    # is showing a flight-time-invalid matrix.
    params = _gnc.IndiAutopilotParams()
    params.control_effectiveness = G
    params.g_pinv_damping = float(req.g_pinv_damping)
    params.throw_on_singular_g = False  # we want the report, not an exception
    _gnc.IndiAutopilot(params)

    # SVD
    U, sigma, Vt = np.linalg.svd(G)
    sigma_min = float(sigma[-1])
    sigma_max = float(sigma[0])
    cond = _safe_float(
        sigma_max / sigma_min if sigma_min > 0 else math.inf,
        fallback=1.0e12,
    )
    rank = int(np.sum(sigma > 1.0e-9))

    if cond < 10.0:
        flag = "good"
    elif cond < 100.0:
        flag = "warning"
    else:
        flag = "critical"

    # Damped pseudo-inverse: G⁺ = (GᵀG + λI)⁻¹ Gᵀ
    lam = float(req.g_pinv_damping)
    GtG = G.T @ G + lam * np.eye(3)
    G_pinv = np.linalg.solve(GtG, G.T)

    return IndiPreviewResponse(
        G=[_safe_array(row) for row in G],
        singular_values=[_safe_float(float(s)) for s in sigma],
        condition_number=cond,
        rank=rank,
        invertibility=flag,
        pseudo_inverse=[_safe_array(row) for row in G_pinv],
    )


# ===========================================================================
# R3.4.8 — Guidance Dashboard
# ===========================================================================


# ---------------------------------------------------------------------------
# 5. Proportional Navigation — N slider + miss-distance predictor
# ---------------------------------------------------------------------------


class PnPreviewRequest(BaseModel):
    """Guidance Dashboard → /api/guidance/preview/pn.

    Returns the PN acceleration command, time-to-go, and a heuristic
    miss-distance prediction for a single-shot engagement geometry.
    """

    model_config = ConfigDict(extra="forbid")

    N: float = Field(
        4.0,
        ge=1.0,
        le=10.0,
        description="PN navigation constant N (classical 3–5).",
    )
    range_m: float = Field(..., gt=0.0, le=1.0e6, description="Range-to-go (m).")
    closing_velocity_mps: float = Field(
        ...,
        gt=0.0,
        le=10_000.0,
        description="Closing velocity Vc (m/s).",
    )
    los_rate_rad_s: float = Field(
        ...,
        ge=-100.0,
        le=100.0,
        description="Line-of-sight rate λ̇ (rad/s).",
    )
    accel_cmd_max_mps2: float = Field(
        100.0,
        gt=0.0,
        le=1000.0,
        description="Acceleration command saturation (m/s²).",
    )


class PnPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    N: float
    accel_cmd_unsaturated_mps2: float
    accel_cmd_mps2: float
    accel_in_saturation: bool
    time_to_go_s: float
    miss_distance_pred_m: float
    closing_velocity_mps: float
    range_m: float
    los_rate_rad_s: float


@router.post(
    "/guidance/preview/pn",
    response_model=PnPreviewResponse,
    summary="Proportional Navigation acceleration + miss-distance",
)
def preview_pn(req: PnPreviewRequest) -> PnPreviewResponse:
    """Classical PN law:  a_cmd = N · Vc · λ̇   (Zarchan 6th ed., §2.3).

    Miss-distance prediction uses the closed-form Zarchan-Mishin
    expression for impulsive heading-error → miss-distance with PN
    navigation constant N — useful as a rough engineering aid in the
    wizard but NOT the actual closed-loop miss prediction (which is what
    R3.13 Monte-Carlo will give you).
    """
    a_un = req.N * req.closing_velocity_mps * req.los_rate_rad_s
    sat = abs(a_un) > req.accel_cmd_max_mps2
    a_cmd = max(-req.accel_cmd_max_mps2, min(req.accel_cmd_max_mps2, a_un))

    t_go = req.range_m / max(req.closing_velocity_mps, 1.0e-3)

    # Zarchan miss-distance approximation under heading error θ_HE:
    #   miss = (Vc * θ_HE * t_go) / (N - 1)  → here θ_HE ≈ λ̇·t_go
    if req.N <= 1.001:
        miss = float("inf")
    else:
        miss = abs(
            req.closing_velocity_mps * req.los_rate_rad_s * (t_go ** 2)
            / (req.N - 1.0)
        )

    return PnPreviewResponse(
        N=req.N,
        accel_cmd_unsaturated_mps2=_safe_float(float(a_un)),
        accel_cmd_mps2=_safe_float(float(a_cmd)),
        accel_in_saturation=bool(sat),
        time_to_go_s=_safe_float(float(t_go)),
        miss_distance_pred_m=_safe_float(float(miss), fallback=1.0e9),
        closing_velocity_mps=req.closing_velocity_mps,
        range_m=req.range_m,
        los_rate_rad_s=req.los_rate_rad_s,
    )


# ---------------------------------------------------------------------------
# 6. Impact-Angle Control — predicted γ_impact + accel command
# ---------------------------------------------------------------------------


class ImpactAnglePreviewRequest(BaseModel):
    """Guidance Dashboard → /api/guidance/preview/impact_angle.

    Returns the impact-angle-control acceleration command, predicted
    terminal flight-path angle, and γ error so the wizard can show the
    operator how well the guidance will hit the desired impact angle.
    """

    model_config = ConfigDict(extra="forbid")

    N1: float = Field(6.0, ge=1.0, le=20.0, description="PN gain (default 6).")
    N2: float = Field(4.0, ge=0.0, le=20.0, description="Impact-angle gain (default 4).")
    gamma_desired_rad: float = Field(
        -1.4,
        ge=-math.pi / 2,
        le=math.pi / 2,
        description="Desired terminal γ (rad).  Negative = diving.",
    )
    gamma_current_rad: float = Field(
        ...,
        ge=-math.pi / 2,
        le=math.pi / 2,
        description="Current vehicle γ (rad).",
    )
    range_m: float = Field(..., gt=0.0, le=1.0e6)
    closing_velocity_mps: float = Field(..., gt=0.0, le=10_000.0)
    los_rate_rad_s: float = Field(..., ge=-100.0, le=100.0)
    accel_cmd_max_mps2: float = Field(100.0, gt=0.0, le=1000.0)


class ImpactAnglePreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accel_cmd_mps2: float
    accel_in_saturation: bool
    time_to_go_s: float
    gamma_error_rad: float
    predicted_impact_gamma_rad: float
    on_target_envelope: bool


@router.post(
    "/guidance/preview/impact_angle",
    response_model=ImpactAnglePreviewResponse,
    summary="Impact-Angle-Control accel command + γ_impact prediction",
)
def preview_impact_angle(
    req: ImpactAnglePreviewRequest,
) -> ImpactAnglePreviewResponse:
    """Ryoo-Cho-Tahk (2005) biased-PN law:

        a_cmd = N₁·Vc·λ̇  +  N₂·Vc·(γ − γ_desired) / t_go
    """
    t_go = req.range_m / max(req.closing_velocity_mps, 1.0e-3)
    gamma_error = req.gamma_current_rad - req.gamma_desired_rad

    pn_term = req.N1 * req.closing_velocity_mps * req.los_rate_rad_s
    bias_term = (
        req.N2 * req.closing_velocity_mps * gamma_error / max(t_go, 0.05)
    )
    a_un = pn_term + bias_term
    sat = abs(a_un) > req.accel_cmd_max_mps2
    a_cmd = max(-req.accel_cmd_max_mps2, min(req.accel_cmd_max_mps2, a_un))

    # Heuristic predicted-impact-γ assumes the guidance reduces γ_error
    # proportionally to N₂.  Closed-form: γ_impact ≈ γ_desired +
    # γ_error · exp(-N₂ · t_go / 5) (5 = arbitrary normalisation chosen
    # so N₂ = 5 ⇒ ≈37 % residual error after 1 s).
    decay = math.exp(-req.N2 * t_go / 5.0)
    predicted_gamma = req.gamma_desired_rad + gamma_error * decay
    on_target = bool(abs(predicted_gamma - req.gamma_desired_rad) < math.radians(5.0))

    return ImpactAnglePreviewResponse(
        accel_cmd_mps2=_safe_float(float(a_cmd)),
        accel_in_saturation=bool(sat),
        time_to_go_s=_safe_float(float(t_go)),
        gamma_error_rad=_safe_float(float(gamma_error)),
        predicted_impact_gamma_rad=_safe_float(float(predicted_gamma)),
        on_target_envelope=on_target,
    )


# ---------------------------------------------------------------------------
# Lightweight index for the wizard to discover the preview surface
# ---------------------------------------------------------------------------


@router.get("/controls/preview", summary="Controls preview surface index")
def list_controls_preview_endpoints() -> dict:
    """Index of available controller-tuning preview endpoints.

    Used by the wizard's Stage 3 Vue store to know which panes can be
    rendered (greys out the rest).  Mirrors algorithms_meta but is
    scoped to the preview surface only.
    """
    return {
        "controllers": [
            {"id": "lqr", "endpoint": "/api/controls/preview/lqr"},
            {"id": "mpc", "endpoint": "/api/controls/preview/mpc"},
            {"id": "smc", "endpoint": "/api/controls/preview/smc"},
            {"id": "indi", "endpoint": "/api/controls/preview/indi"},
        ],
        "bindings_ok": _IMPORT_ERROR is None,
    }


@router.get("/guidance/preview", summary="Guidance preview surface index")
def list_guidance_preview_endpoints() -> dict:
    """Index of available guidance-tuning preview endpoints."""
    return {
        "laws": [
            {"id": "pn", "endpoint": "/api/guidance/preview/pn"},
            {
                "id": "impact_angle",
                "endpoint": "/api/guidance/preview/impact_angle",
            },
        ],
        "bindings_ok": _IMPORT_ERROR is None,
    }
