"""J-R7.5.1/2 — Stevens.G2/G3/G4/G6/G9/G10 design tool endpoints.

Exposes six POST endpoints that wrap the C++ design utilities via
pybind11, turning orphan backends into wired consumers.

  POST /api/design/hinf/synthesize        — H∞ mixed-sensitivity weights (G3)
  POST /api/design/ltr/recover            — Doyle-Stein LTR design       (G2)
  POST /api/design/eig/assign             — Eigenstructure assignment    (G4)
  POST /api/design/word-length/analyze    — Fixed-point quantisation     (G6)
  POST /api/design/balanced-trunc/reduce  — Moore balanced truncation    (G10)
  POST /api/design/arx/identify           — ARX system identification    (G9)

@req SR-DSN-STEV-G234-001
@req SR-DSN-STEV-G6910-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

router = APIRouter(prefix="/api/design", tags=["design-tools"])


def _require_bindings():
    try:
        import m13_py  # noqa: F811
        return m13_py
    except ImportError:
        raise HTTPException(
            status_code=503,
            detail="C++ bindings (jihad_py) not available.",
        )


# ---------------------------------------------------------------------------
# Pydantic request / response models
# ---------------------------------------------------------------------------

class HinfSynthesizeRequest(BaseModel):
    K_dc: float
    K_inf: float
    omega_c: float
    weight_type: str = "low_pass"
    omega_grid_min: float = 0.01
    omega_grid_max: float = 1000.0
    omega_grid_n: int = 200

    @field_validator("omega_c")
    @classmethod
    def omega_c_positive(cls, v):
        if v <= 0:
            raise ValueError("omega_c must be > 0")
        return v


class LtrRecoverRequest(BaseModel):
    A: List[List[float]]
    B: List[List[float]]
    C: List[List[float]]
    Q_lqr: List[List[float]]
    R_lqr: List[List[float]]
    Q_w: List[List[float]]
    R_v: List[List[float]]
    rho: float = 1.0

    @field_validator("rho")
    @classmethod
    def rho_non_negative(cls, v):
        if v < 0:
            raise ValueError("rho must be >= 0")
        return v


class EigAssignRequest(BaseModel):
    A: List[List[float]]
    B: List[List[float]]
    C: List[List[float]]
    desired_eigenvalues_real: List[float]
    desired_eigenvalues_imag: List[float]
    desired_eigenvectors_real: List[List[float]]
    desired_eigenvectors_imag: Optional[List[List[float]]] = None
    imag_tolerance: float = 1e-6
    projection_warning_threshold: float = 0.95


# J-R7.5.2 — Stevens.G6/G9/G10 ----------------------------------------------

class WordLengthAnalyzeRequest(BaseModel):
    reference: List[float]
    range: float
    bit_widths: List[int] = [8, 12, 16, 24]
    quantized: Optional[List[float]] = None
    tolerance: Optional[float] = None
    max_bits: int = 32

    @field_validator("range")
    @classmethod
    def range_positive(cls, v):
        if v <= 0:
            raise ValueError("range must be > 0")
        return v

    @field_validator("bit_widths")
    @classmethod
    def bit_widths_valid(cls, v):
        if not v:
            raise ValueError("bit_widths must not be empty")
        for n in v:
            if n < 2:
                raise ValueError(f"each bit_width must be ≥ 2 (got {n})")
        return v

    @field_validator("max_bits")
    @classmethod
    def max_bits_min(cls, v):
        if v < 2:
            raise ValueError("max_bits must be ≥ 2")
        return v


class BalancedTruncReduceRequest(BaseModel):
    A: List[List[float]]
    B: List[List[float]]
    C: List[List[float]]
    target_order: int
    stability_tol: float = 1e-9
    min_hankel_sv: float = 1e-12

    @field_validator("target_order")
    @classmethod
    def target_order_positive(cls, v):
        if v < 1:
            raise ValueError("target_order must be ≥ 1")
        return v


class ArxIdentifyRequest(BaseModel):
    u: List[float]
    y: List[float]
    n_a: int = 2
    n_b: int = 1
    delay: int = 1

    @field_validator("n_a", "n_b")
    @classmethod
    def order_positive(cls, v):
        if v <= 0:
            raise ValueError("n_a, n_b must be > 0")
        return v

    @field_validator("delay")
    @classmethod
    def delay_non_negative(cls, v):
        if v < 0:
            raise ValueError("delay must be ≥ 0")
        return v


# J-R7.10.4 — Stability margin assessment ----------------------------------
class StabilityAssessRequest(BaseModel):
    """SISO open-loop ``L(s)`` state-space + verdict thresholds.

    Defaults match Jackson §VII canonical thresholds (`AGENTS.md` Rule #17):

      * `required_pm_deg = 30.0`  (phase margin floor)
      * `required_gm_db  = 6.0`   (gain margin floor)
    """
    A: List[List[float]]
    B: List[List[float]]
    C: List[List[float]]
    D: List[List[float]]
    omega_grid_min: float = 0.01
    omega_grid_max: float = 1000.0
    omega_grid_n:   int   = 400
    required_pm_deg: float = 30.0   # Jackson §VII default
    required_gm_db:  float = 6.0    # Jackson §VII default

    @field_validator("omega_grid_min")
    @classmethod
    def omega_min_positive(cls, v):
        if v <= 0:
            raise ValueError("omega_grid_min must be > 0 (log grid)")
        return v

    @field_validator("omega_grid_max")
    @classmethod
    def omega_max_positive(cls, v):
        if v <= 0:
            raise ValueError("omega_grid_max must be > 0")
        return v

    @field_validator("omega_grid_n")
    @classmethod
    def omega_grid_n_min(cls, v):
        if v < 2:
            raise ValueError("omega_grid_n must be ≥ 2")
        return v

    @field_validator("required_pm_deg")
    @classmethod
    def required_pm_non_negative(cls, v):
        if v < 0:
            raise ValueError("required_pm_deg must be ≥ 0")
        return v

    @field_validator("required_gm_db")
    @classmethod
    def required_gm_non_negative(cls, v):
        if v < 0:
            raise ValueError("required_gm_db must be ≥ 0")
        return v


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mat(lst: List[List[float]]) -> np.ndarray:
    return np.array(lst, dtype=np.float64)


def _mat_to_list(m) -> List[List[float]]:
    return np.asarray(m, dtype=np.float64).tolist()


# ---------------------------------------------------------------------------
# POST /api/design/hinf/synthesize
# ---------------------------------------------------------------------------
@router.post("/hinf/synthesize")
def hinf_synthesize(body: HinfSynthesizeRequest) -> Dict[str, Any]:
    """Build a first-order H∞ weight and compute its frequency response."""
    m13 = _require_bindings()

    wt = (m13.design.WeightShape.LowPass
          if body.weight_type == "low_pass"
          else m13.design.WeightShape.HighPass)

    try:
        ss = m13.design.make_first_order_weight(
            body.K_dc, body.K_inf, body.omega_c, wt)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    try:
        peak, peak_omega = m13.design.h_inf_norm_ss(
            ss, body.omega_grid_min, body.omega_grid_max, body.omega_grid_n)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    return {
        "state_space": {
            "A": _mat_to_list(ss.A),
            "B": _mat_to_list(ss.B),
            "C": _mat_to_list(ss.C),
            "D": _mat_to_list(ss.D),
        },
        "h_inf_norm": peak,
        "peak_omega": peak_omega,
        "weight_type": body.weight_type,
    }


# ---------------------------------------------------------------------------
# POST /api/design/ltr/recover
# ---------------------------------------------------------------------------
@router.post("/ltr/recover")
def ltr_recover(body: LtrRecoverRequest) -> Dict[str, Any]:
    """Doyle-Stein LTR design — returns K, L, Riccati solutions."""
    m13 = _require_bindings()

    spec = m13.design.LtrSpec()
    spec.A     = _mat(body.A)
    spec.B     = _mat(body.B)
    spec.C     = _mat(body.C)
    spec.Q_lqr = _mat(body.Q_lqr)
    spec.R_lqr = _mat(body.R_lqr)
    spec.Q_w   = _mat(body.Q_w)
    spec.R_v   = _mat(body.R_v)
    spec.rho   = body.rho

    try:
        result = m13.design.design_lqg_ltr(spec)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    return {
        "K": _mat_to_list(result.K),
        "L": _mat_to_list(result.L),
        "P": _mat_to_list(result.P),
        "M": _mat_to_list(result.M),
        "Q_w_aug": _mat_to_list(result.Q_w_aug),
        "control_dare_iters": result.control_dare_iters,
        "filter_dare_iters": result.filter_dare_iters,
        "control_residual": result.control_residual,
        "filter_residual": result.filter_residual,
        "rho": body.rho,
    }


# ---------------------------------------------------------------------------
# POST /api/design/eig/assign
# ---------------------------------------------------------------------------
@router.post("/eig/assign")
def eig_assign(body: EigAssignRequest) -> Dict[str, Any]:
    """Stevens §5.2 eigenstructure assignment — returns gain K."""
    m13 = _require_bindings()

    A = _mat(body.A)
    B = _mat(body.B)
    C = _mat(body.C)
    n = A.shape[0]

    eig_re = np.array(body.desired_eigenvalues_real, dtype=np.float64)
    eig_im = np.array(body.desired_eigenvalues_imag, dtype=np.float64)
    if len(eig_re) != len(eig_im):
        raise HTTPException(
            status_code=422,
            detail="desired_eigenvalues_real and _imag must have equal length",
        )
    if len(eig_re) != n:
        raise HTTPException(
            status_code=422,
            detail=f"need exactly {n} desired eigenvalues (one per state)",
        )

    vecs_re = _mat(body.desired_eigenvectors_real)
    if body.desired_eigenvectors_imag is not None:
        vecs_im = _mat(body.desired_eigenvectors_imag)
    else:
        vecs_im = np.zeros_like(vecs_re)

    if vecs_re.shape != (n, n):
        raise HTTPException(
            status_code=422,
            detail=f"desired_eigenvectors_real must be {n}x{n}",
        )

    try:
        result = m13.design.assign_eigenstructure_output_feedback(
            A, B, C, eig_re, eig_im, vecs_re, vecs_im,
            body.imag_tolerance, body.projection_warning_threshold)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    achieved_eig = [
        {"real": r, "imag": i}
        for r, i in zip(result["achieved_eigenvalues_real"],
                         result["achieved_eigenvalues_imag"])
    ]

    return {
        "K": _mat_to_list(result["K"]),
        "achieved_eigenvalues": achieved_eig,
        "projection_quality": list(result["projection_quality"]),
        "feasible": result["feasible"],
    }


# ---------------------------------------------------------------------------
# J-R7.5.2 — POST /api/design/word-length/analyze  (Stevens.G6)
# ---------------------------------------------------------------------------
@router.post("/word-length/analyze")
def word_length_analyze(body: WordLengthAnalyzeRequest) -> Dict[str, Any]:
    """Sweep bit-widths and report quantisation peak/RMS error + saturation.

    If `quantized` is provided, compares it to `reference` once.  Otherwise
    quantises `reference` to each `bit_widths` entry and reports a per-width
    verdict.  If `tolerance` is set, also returns a `recommended_bits`
    field — the smallest n_bits in [2, max_bits] whose peak error fits the
    tolerance.
    """
    m13 = _require_bindings()
    ref = np.asarray(body.reference, dtype=np.float64)
    if ref.size == 0:
        raise HTTPException(status_code=422, detail="reference must not be empty")

    sweep: List[Dict[str, Any]] = []
    try:
        if body.quantized is not None:
            quant = np.asarray(body.quantized, dtype=np.float64)
            if quant.size != ref.size:
                raise HTTPException(
                    status_code=422,
                    detail=(f"quantized has length {quant.size}, "
                            f"reference has {ref.size}"),
                )
            v = m13.design.analyze_quantization(
                ref, quant, body.bit_widths[0], body.range)
            sweep.append(_word_length_verdict_to_dict(v))
        else:
            for n_bits in body.bit_widths:
                v = m13.design.analyze_self_quantization(
                    ref, n_bits, body.range)
                sweep.append(_word_length_verdict_to_dict(v))
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    out: Dict[str, Any] = {
        "sweep": sweep,
        "range": body.range,
        "sample_count": int(ref.size),
    }

    if body.tolerance is not None:
        if body.tolerance <= 0:
            raise HTTPException(
                status_code=422,
                detail="tolerance must be > 0 when provided")
        try:
            rec = m13.design.recommend_word_length(
                ref, body.range, body.tolerance, body.max_bits)
        except RuntimeError as e:
            raise HTTPException(status_code=422, detail=str(e))
        out["recommended_bits"] = int(rec)
        out["tolerance"] = body.tolerance

    return out


def _word_length_verdict_to_dict(v) -> Dict[str, Any]:
    return {
        "n_bits":           int(v.n_bits),
        "range":            float(v.range),
        "lsb":              float(v.lsb),
        "peak_error_abs":   float(v.peak_error_abs),
        "rms_error":        float(v.rms_error),
        "saturation_count": int(v.saturation_count),
        "sample_count":     int(v.sample_count),
    }


# ---------------------------------------------------------------------------
# J-R7.5.2 — POST /api/design/balanced-trunc/reduce  (Stevens.G10)
# ---------------------------------------------------------------------------
@router.post("/balanced-trunc/reduce")
def balanced_trunc_reduce(body: BalancedTruncReduceRequest) -> Dict[str, Any]:
    """Moore (1981) balanced truncation — returns reduced-order ss + HSVs."""
    m13 = _require_bindings()
    A = _mat(body.A)
    B = _mat(body.B)
    C = _mat(body.C)

    if A.shape[0] != A.shape[1]:
        raise HTTPException(
            status_code=422,
            detail="A must be square")
    if B.shape[0] != A.shape[0]:
        raise HTTPException(
            status_code=422,
            detail="B.rows must equal A.rows")
    if C.shape[1] != A.shape[0]:
        raise HTTPException(
            status_code=422,
            detail="C.cols must equal A.rows")
    if body.target_order > A.shape[0]:
        raise HTTPException(
            status_code=422,
            detail=(f"target_order {body.target_order} > A dim "
                    f"{A.shape[0]}"))

    opts = m13.design.BalancedTruncationOptions()
    opts.stability_tol = body.stability_tol
    opts.min_hankel_sv = body.min_hankel_sv

    try:
        result = m13.design.balanced_truncate(
            A, B, C, body.target_order, opts)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    return {
        "A_r": _mat_to_list(result.A_r),
        "B_r": _mat_to_list(result.B_r),
        "C_r": _mat_to_list(result.C_r),
        "hankel_singular_values": [float(s) for s in
                                     result.hankel_singular_values],
        "approximation_error_h_inf": float(result.approximation_error_h_inf),
        "reduced_order": int(result.reduced_order),
        "original_order": int(A.shape[0]),
    }


# ---------------------------------------------------------------------------
# J-R7.5.2 — POST /api/design/arx/identify  (Stevens.G9)
# ---------------------------------------------------------------------------
@router.post("/arx/identify")
def arx_identify(body: ArxIdentifyRequest) -> Dict[str, Any]:
    """ARX(n_a, n_b, d) least-squares system identification (Ljung §4.2)."""
    m13 = _require_bindings()
    u = np.asarray(body.u, dtype=np.float64)
    y = np.asarray(body.y, dtype=np.float64)
    if u.size != y.size:
        raise HTTPException(
            status_code=422,
            detail=f"u has length {u.size}, y has {y.size}")
    if u.size == 0:
        raise HTTPException(
            status_code=422,
            detail="u and y must not be empty")

    spec = m13.design.ArxSpec()
    spec.n_a   = body.n_a
    spec.n_b   = body.n_b
    spec.delay = body.delay

    try:
        result = m13.design.fit_arx(u, y, spec)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    return {
        "a":                 list(np.asarray(result.a, dtype=np.float64)),
        "b":                 list(np.asarray(result.b, dtype=np.float64)),
        "residual_variance": float(result.residual_variance),
        "r_squared":         float(result.r_squared),
        "condition":         float(result.condition),
        "samples_used":      int(result.samples_used),
        "covariance":        _mat_to_list(result.covariance),
        "spec": {
            "n_a":   spec.n_a,
            "n_b":   spec.n_b,
            "delay": spec.delay,
        },
    }


# ---------------------------------------------------------------------------
# J-R7.10.4 — POST /api/design/stability/assess
#
# Backs the Design Reviewer Studio "Stability Margins" tab (the
# consumer surface for Rule #17 acceptance metrics GM + PM).
#
# Defaults follow Jackson §VII (`AGENTS.md` Rule #17): PM ≥ 30°,
# GM ≥ 6 dB. The verdict is computed entirely server-side; the
# browser receives the badges + Bode + Nyquist arrays ready to plot.
#
# @req SR-DSN-STAB-001 SR-DSN-STAB-002 SR-DSN-STAB-003 SR-DSN-STAB-UI-001
# ---------------------------------------------------------------------------
@router.post("/stability/assess")
def stability_assess(body: StabilityAssessRequest) -> Dict[str, Any]:
    """Jackson §VII canonical gain / phase margin assessment.

    Builds a logarithmically spaced ``omega_grid`` from
    ``omega_grid_min..omega_grid_max`` with ``omega_grid_n`` points, then
    runs the SISO Bode / GM / PM / Nyquist analyser on the supplied
    state-space ``(A, B, C, D)``. Returns:

      * ``gain_margin_db`` + ``omega_phase_crossover_rad_s`` (or +∞ when
        no phase crossover exists in the grid — convention from
        ``stability_analyzer.cpp``);
      * ``phase_margin_deg`` + ``omega_gain_crossover_rad_s``;
      * full ``bode`` (omega/magnitude_db/phase_rad arrays) so the UI
        can render the curves without a second round-trip;
      * full ``nyquist`` (omega/real/imag) for the polar plot;
      * ``meets_spec`` boolean + threshold echoes for the green/red
        badge logic.
    """
    m13 = _require_bindings()

    A = _mat(body.A)
    B = _mat(body.B)
    C = _mat(body.C)
    D = _mat(body.D)

    if A.ndim != 2 or A.shape[0] != A.shape[1]:
        raise HTTPException(status_code=422, detail="A must be a square matrix")
    n = A.shape[0]
    if B.shape != (n, 1):
        raise HTTPException(
            status_code=422,
            detail=f"B must be shape ({n}, 1) — SISO open-loop")
    if C.shape != (1, n):
        raise HTTPException(
            status_code=422,
            detail=f"C must be shape (1, {n}) — SISO open-loop")
    if D.shape != (1, 1):
        raise HTTPException(
            status_code=422,
            detail="D must be shape (1, 1) — SISO open-loop")
    if body.omega_grid_max <= body.omega_grid_min:
        raise HTTPException(
            status_code=422,
            detail=(f"omega_grid_max ({body.omega_grid_max}) must exceed "
                    f"omega_grid_min ({body.omega_grid_min})"))

    try:
        omega = m13.design.logspace(
            body.omega_grid_min, body.omega_grid_max, body.omega_grid_n)
        bode = m13.design.bode_response(A, B, C, D, omega)
        verdict = m13.design.assess_stability(
            A, B, C, D, omega,
            body.required_pm_deg, body.required_gm_db)
        nyq = m13.design.nyquist_response(A, B, C, D, omega)
    except RuntimeError as e:
        # `StabilityError` from the C++ side is mapped to RuntimeError
        # through pybind11. Treat all numerical pre-condition failures
        # as 422 — never 500 (Rule #13 fail-loud, not silent).
        raise HTTPException(status_code=422, detail=str(e))

    gm = verdict.gm
    pm = verdict.pm

    # FastAPI's JSON encoder renders `float("inf")` as `null` on the
    # wire (RFC 8259 forbids inf). The C++ side returns +∞ when there
    # is no -180° phase crossover (stable, infinite GM). Clamp to the
    # largest finite double so consumers can still test the field as a
    # number; `gain_margin_found = False` carries the semantic meaning.
    _GM_INF_SENTINEL = 1e308

    gm_db_raw = float(gm.gain_margin_db)
    if not np.isfinite(gm_db_raw):
        gm_db_wire = _GM_INF_SENTINEL
    else:
        gm_db_wire = gm_db_raw

    return {
        "gain_margin_db":               gm_db_wire,
        "gain_margin_found":            bool(gm.found),
        "omega_phase_crossover_rad_s":  float(gm.omega_crossover_rad_s),
        "phase_margin_deg":             float(pm.phase_margin_deg),
        "phase_margin_found":           bool(pm.found),
        "omega_gain_crossover_rad_s":   float(pm.omega_crossover_rad_s),
        "meets_spec":                   bool(verdict.meets_spec),
        "required_pm_deg":              float(verdict.required_pm_deg),
        "required_gm_db":               float(verdict.required_gm_db),
        "bode": {
            "omega":        [float(x) for x in np.asarray(bode.omega)],
            "magnitude_db": [float(x) for x in np.asarray(bode.magnitude_db)],
            "phase_rad":    [float(x) for x in np.asarray(bode.phase_rad)],
        },
        "nyquist": {
            "omega": [float(x) for x in np.asarray(nyq["omega"])],
            "real":  [float(x) for x in np.asarray(nyq["real"])],
            "imag":  [float(x) for x in np.asarray(nyq["imag"])],
        },
    }


# ---------------------------------------------------------------------------
# J-GNC-SURFACE Work D (part 2) — three-loop frequency response
# ---------------------------------------------------------------------------
# The design-time Bode / Nyquist / pole-map / step-response for the
# three-loop acceleration autopilot. This is the CURVE that produces the
# AcceptanceReport gain/phase margins: it reconstructs the SAME open-loop
# state-space (A, B, C, D) that ``acceptance_metrics.cpp::
# compute_three_loop_acceptance`` builds, then reuses the bound
# ``bode_response`` / ``gain_margin`` / ``phase_margin`` (Rule #23 — no
# new C++). A parity test (``test_design_frequency_response.py``) asserts
# the returned GM/PM match ``compute_three_loop_acceptance`` bit-for-bit
# on the same grid (Rule #59), so the A,B,C,D mirror can never drift
# silently. Design-time only (Rule #6 design_only — no flight binary).
_STANDARD_GRAVITY = 9.80665  # m/s^2


class AcceptanceAirframeSpec(BaseModel):
    """Short-period linear airframe (Rule #34 operating point). When a field
    is omitted the canonical C++ default (Mach-3 / α-10) is used, so the
    default request reproduces the three-loop AcceptanceReport airframe."""

    z_alpha: Optional[float] = None
    m_alpha: Optional[float] = None
    m_q: Optional[float] = None
    z_delta: Optional[float] = None
    m_delta: Optional[float] = None
    velocity_mps: Optional[float] = None


class ThreeLoopGainsSpec(BaseModel):
    """Three-loop PI + rate-damping gains. Omitted fields use the canonical
    C++ ``ThreeLoopGains`` default (Jackson-class design)."""

    ka: Optional[float] = None
    ki: Optional[float] = None
    kr: Optional[float] = None
    actuator_tau_s: Optional[float] = None


class FrequencyResponseRequest(BaseModel):
    """Three-loop accel-autopilot frequency-response request.

    ``airframe`` / ``gains`` default to the canonical acceptance airframe +
    gains (matching ``acceptance.py``'s three-loop path), so an empty body
    yields the exact curve behind the default three-loop AcceptanceReport.
    """

    airframe: Optional[AcceptanceAirframeSpec] = None
    gains: Optional[ThreeLoopGainsSpec] = None
    # ── J-MARGINS-MIGRATE §9.4 — vehicle drill-down (all-or-nothing) ──
    # When ``control_backend`` is set the response is the OPERATOR'S
    # controller against the VEHICLE'S linearised airframe at (mach,
    # altitude_m) — the Stage 3 margins-card Bode drill-down. The legacy
    # canonical three-loop path is untouched when these are omitted
    # (backward compatible, Rule #20 bit-exact).
    control_backend: Optional[str] = None
    control_params: Optional[Dict[str, Any]] = None
    preset_id: Optional[str] = None
    mach: Optional[float] = None
    altitude_m: float = 5000.0
    command_g: float = 10.0
    # Display Bode grid (rad/s). The margins are reported on this grid; the
    # parity test passes the acceptance-metrics grid (0.01..5000, 800) for an
    # exact match to compute_three_loop_acceptance.
    omega_grid_min: float = 0.05
    omega_grid_max: float = 5000.0
    omega_grid_n: int = 600
    # Linearised closed-loop step-response horizon.
    step_duration_s: float = 2.0
    step_dt_s: float = 0.001

    @field_validator("command_g")
    @classmethod
    def command_g_nonzero(cls, v):
        if not np.isfinite(v) or abs(v) < 1e-9:
            raise ValueError("command_g must be finite and non-zero")
        return v

    @field_validator("omega_grid_n")
    @classmethod
    def grid_n_min(cls, v):
        if v < 8:
            raise ValueError("omega_grid_n must be >= 8")
        return v

    @field_validator("step_dt_s", "step_duration_s")
    @classmethod
    def step_positive(cls, v):
        if not (v > 0):
            raise ValueError("step_dt_s / step_duration_s must be > 0")
        return v


def _three_loop_open_loop_ss(af, g):
    """Build the SISO open-loop (A, B, C, D) for the three-loop accel autopilot.

    MIRRORS ``acceptance_metrics.cpp`` (the accel loop broken at the error e,
    state x = [α, q, x_I, δ], input u = ε, output a_z). Guarded by the parity
    test — if the C++ construction changes, the GM/PM parity check fails.
    """
    tau = float(g.actuator_tau_s)
    A = np.zeros((4, 4))
    A[0, 0] = float(af.z_alpha); A[0, 1] = 1.0;             A[0, 3] = float(af.z_delta)
    A[1, 0] = float(af.m_alpha); A[1, 1] = float(af.m_q);   A[1, 3] = float(af.m_delta)
    # ẋ_I row depends only on u (= ε) → all-zero in A.
    A[3, 1] = -float(g.kr) / tau
    A[3, 2] = float(g.ki) / tau
    A[3, 3] = -1.0 / tau
    B = np.zeros((4, 1))
    B[2, 0] = 1.0
    B[3, 0] = float(g.ka) / tau
    C = np.zeros((1, 4))
    C[0, 0] = -float(af.velocity_mps) * float(af.z_alpha)
    C[0, 3] = -float(af.velocity_mps) * float(af.z_delta)
    D = np.zeros((1, 1))
    return A, B, C, D


def _poles(mat: np.ndarray) -> List[Dict[str, float]]:
    return [
        {"re": float(np.real(v)), "im": float(np.imag(v))}
        for v in np.linalg.eigvals(mat)
    ]


def _vehicle_frequency_response(m13, body) -> Dict[str, Any]:
    """§9.4 vehicle drill-down: operator controller × vehicle airframe Bode.

    Reuses the SAME open-loop builders as /vehicle-stability-sweep
    (Rule #23) at a single (Mach, altitude) point. The response mirrors the
    canonical /frequency-response shape; ``gains`` echoes null and ``step``
    is omitted (a step response of the closed vehicle loop with commands
    re-introduced is not modelled — honest absence, Rule #36)."""
    from . import controls_design  # noqa: PLC0415 (heavy import)
    from .schemas import ControlParams  # noqa: PLC0415

    params = None
    if body.control_params is not None:
        try:
            params = ControlParams(**body.control_params)
        except Exception as e:
            raise HTTPException(
                status_code=422, detail=f"control_params invalid: {e}")
    if params is None:
        params = controls_design._NullParams()

    try:
        af = controls_design._build_airframe_at_point(
            body.preset_id, float(body.mach), float(body.altitude_m))
        tau = controls_design._resolve_pid_physical_limits(
            body.preset_id)["tau_servo_s"]
        A, B, C = controls_design._open_loop_for_backend(
            body.preset_id, af, body.control_backend, params, tau)
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    D = np.zeros((1, 1))

    try:
        omega = m13.design.logspace(
            body.omega_grid_min, body.omega_grid_max, body.omega_grid_n)
        bode = m13.design.bode_response(A, B, C, D, omega)
        nyq = m13.design.nyquist_response(A, B, C, D, omega)
        gm = m13.design.gain_margin(A, B, C, D, omega)
        pm = m13.design.phase_margin(A, B, C, D, omega)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    _GM_INF_SENTINEL = 1e308
    gm_db_raw = float(gm.gain_margin_db)
    gm_db_wire = _GM_INF_SENTINEL if not np.isfinite(gm_db_raw) else gm_db_raw

    return {
        "command_kind": "vehicle_open_loop",
        "command_g": float(body.command_g),
        "airframe": {
            "z_alpha": float(af.z_alpha),
            "m_alpha": float(af.m_alpha),
            "m_q": float(af.m_q),
            "z_delta": float(af.z_delta),
            "m_delta": float(af.m_delta),
            "velocity_mps": float(af.velocity_mps),
        },
        "gains": None,
        "vehicle": {
            "preset_id": body.preset_id,
            "control_backend": body.control_backend,
            "mach": float(af.mach),
            "altitude_m": float(af.altitude_m),
            "q_bar_pa": float(af.q_bar_pa),
            "tau_servo_s": tau,
        },
        "gain_margin_db": gm_db_wire,
        "gain_margin_found": bool(gm.found),
        "omega_phase_crossover_rad_s": float(gm.omega_crossover_rad_s),
        "phase_margin_deg": float(pm.phase_margin_deg),
        "phase_margin_found": bool(pm.found),
        "omega_gain_crossover_rad_s": float(pm.omega_crossover_rad_s),
        "bode": {
            "omega": [float(v) for v in np.asarray(bode.omega)],
            "magnitude_db": [float(v) for v in np.asarray(bode.magnitude_db)],
            "phase_rad": [float(v) for v in np.asarray(bode.phase_rad)],
        },
        "nyquist": {
            "omega": [float(v) for v in np.asarray(nyq["omega"])],
            "real": [float(v) for v in np.asarray(nyq["real"])],
            "imag": [float(v) for v in np.asarray(nyq["imag"])],
        },
        "open_loop_poles": _poles(A),
        "closed_loop_poles": _poles(A - B @ C),
        "step": None,
    }


@router.post("/frequency-response")
def frequency_response(body: FrequencyResponseRequest) -> Dict[str, Any]:
    """Design-time Bode / Nyquist / pole-map / step for the three-loop autopilot.

    Reconstructs the acceptance open-loop ``(A, B, C, D)`` from the (optionally
    overridden) canonical airframe + gains and returns:

      * ``bode`` (omega / magnitude_db / phase_rad) + ``nyquist`` (real/imag);
      * ``gain_margin_db`` / ``phase_margin_deg`` (+ crossovers + ``found``) —
        the SAME numbers as the three-loop ``AcceptanceReport`` (parity-tested);
      * ``open_loop_poles`` + ``closed_loop_poles`` for the pole/root map;
      * a linearised closed-loop ``step`` (time / a_z response / command) with
        the derived overshoot for the operator readout;
      * the ``airframe`` / ``gains`` / ``command_g`` operating point echo
        (Rule #34 — the curve is only valid AT this trim point).
    """
    m13 = _require_bindings()

    if body.omega_grid_max <= body.omega_grid_min or body.omega_grid_min <= 0:
        raise HTTPException(
            status_code=422,
            detail="require 0 < omega_grid_min < omega_grid_max",
        )

    # ── J-MARGINS-MIGRATE §9.4 — vehicle drill-down path ─────────────────
    if body.control_backend is not None:
        if body.preset_id is None or body.mach is None:
            raise HTTPException(
                status_code=422,
                detail=("vehicle drill-down requires preset_id + mach "
                        "alongside control_backend"))
        return _vehicle_frequency_response(m13, body)

    # Canonical defaults from C++, then apply operator overrides field-wise so
    # an empty request == the three-loop AcceptanceReport operating point.
    af = m13.design.AcceptanceAirframe()
    if body.airframe is not None:
        for name in ("z_alpha", "m_alpha", "m_q", "z_delta", "m_delta", "velocity_mps"):
            val = getattr(body.airframe, name)
            if val is not None:
                setattr(af, name, float(val))
    gains = m13.design.ThreeLoopGains()
    if body.gains is not None:
        for name in ("ka", "ki", "kr", "actuator_tau_s"):
            val = getattr(body.gains, name)
            if val is not None:
                setattr(gains, name, float(val))

    if not (float(gains.actuator_tau_s) > 0):
        raise HTTPException(status_code=422, detail="actuator_tau_s must be > 0")

    A, B, C, D = _three_loop_open_loop_ss(af, gains)

    try:
        omega = m13.design.logspace(
            body.omega_grid_min, body.omega_grid_max, body.omega_grid_n)
        bode = m13.design.bode_response(A, B, C, D, omega)
        nyq = m13.design.nyquist_response(A, B, C, D, omega)
        gm = m13.design.gain_margin(A, B, C, D, omega)
        pm = m13.design.phase_margin(A, B, C, D, omega)
    except RuntimeError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # Closed-loop step (linear): ẋ = (A − B·C)·x + B·a_cmd, y = C·x = a_z.
    a_cmd = body.command_g * _STANDARD_GRAVITY
    A_cl = A - B @ C
    Bvec = B.reshape(-1)
    Crow = C.reshape(-1)
    n_steps = int(body.step_duration_s / body.step_dt_s)
    dt = body.step_dt_s
    x = np.zeros(4)
    t_series: List[float] = []
    y_series: List[float] = []

    def deriv(xv: np.ndarray) -> np.ndarray:
        return A_cl @ xv + Bvec * a_cmd

    for i in range(n_steps + 1):
        t_series.append(i * dt)
        y_series.append(float(Crow @ x))
        if i == n_steps:
            break
        k1 = deriv(x)
        k2 = deriv(x + 0.5 * dt * k1)
        k3 = deriv(x + 0.5 * dt * k2)
        k4 = deriv(x + dt * k3)
        x = x + (dt / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)

    peak = max(y_series) if y_series else 0.0
    overshoot_pct = (peak - a_cmd) / a_cmd * 100.0 if a_cmd > 0 and peak > a_cmd else 0.0

    _GM_INF_SENTINEL = 1e308
    gm_db_raw = float(gm.gain_margin_db)
    gm_db_wire = _GM_INF_SENTINEL if not np.isfinite(gm_db_raw) else gm_db_raw

    return {
        "command_kind": "normal_accel",
        "command_g": float(body.command_g),
        "airframe": {
            "z_alpha": float(af.z_alpha),
            "m_alpha": float(af.m_alpha),
            "m_q": float(af.m_q),
            "z_delta": float(af.z_delta),
            "m_delta": float(af.m_delta),
            "velocity_mps": float(af.velocity_mps),
        },
        "gains": {
            "ka": float(gains.ka),
            "ki": float(gains.ki),
            "kr": float(gains.kr),
            "actuator_tau_s": float(gains.actuator_tau_s),
        },
        "gain_margin_db": gm_db_wire,
        "gain_margin_found": bool(gm.found),
        "omega_phase_crossover_rad_s": float(gm.omega_crossover_rad_s),
        "phase_margin_deg": float(pm.phase_margin_deg),
        "phase_margin_found": bool(pm.found),
        "omega_gain_crossover_rad_s": float(pm.omega_crossover_rad_s),
        "bode": {
            "omega": [float(v) for v in np.asarray(bode.omega)],
            "magnitude_db": [float(v) for v in np.asarray(bode.magnitude_db)],
            "phase_rad": [float(v) for v in np.asarray(bode.phase_rad)],
        },
        "nyquist": {
            "omega": [float(v) for v in np.asarray(nyq["omega"])],
            "real": [float(v) for v in np.asarray(nyq["real"])],
            "imag": [float(v) for v in np.asarray(nyq["imag"])],
        },
        "open_loop_poles": _poles(A),
        "closed_loop_poles": _poles(A_cl),
        "step": {
            "time_s": t_series,
            "a_z_mps2": y_series,
            "command_mps2": float(a_cmd),
            "overshoot_pct": float(overshoot_pct),
        },
    }


# ---------------------------------------------------------------------------
# Zarchan Ch.5 — covariance-analysis acceleration-saturation margin
# ---------------------------------------------------------------------------
# optimal_evasive_miss() locks g0 = 32.2 ft/s² internally (its coefficient is the
# published ft/(s²·g) convention → 82.8/97.8/124.6). To return the worst-case miss
# in the operator's length unit, scale Miss = C·T²·n_T by (operator g0 / 32.2):
# factor 1 for ft (g0=32.2), 0.3048 for SI (g0=9.80665). See the Ch.6 SYSTEM
# ORDER block in acceleration_saturation() (Risk #3 fix).
_OPTIMAL_EVASIVE_G0_FT = 32.2


class AccelerationSaturationRequest(BaseModel):
    """Single-lag homing-loop engagement + the missile's available lateral g.

    Defaults reproduce the Zarchan Ch.5 baseline (3-g target maneuver, N'=3,
    τ=1 s, V_c=4000 ft/s, t_F=10 s, g0=32.2 ft/s² → σ_miss=13.3 ft). For SI
    vehicles pass V_c/n_T in m/s² and g0=9.80665. ``n_available_g`` is the
    missile's achievable lateral acceleration (e.g.
    ``ControlAuthorityResult.n_max_achievable_g``)."""

    nav_ratio: float = 3.0
    tau_s: float = 1.0
    closing_velocity: float = 4000.0
    flight_time_s: float = 10.0
    target_accel: float = 96.6
    g0: float = 32.2
    n_available_g: float = 15.0

    @field_validator("tau_s", "closing_velocity", "flight_time_s", "g0")
    @classmethod
    def _positive(cls, v):
        if v <= 0:
            raise ValueError("must be > 0")
        return v


@router.post("/acceleration-saturation")
def acceleration_saturation(body: AccelerationSaturationRequest) -> Dict[str, Any]:
    """Zarchan Ch.5 — statistical acceleration-saturation margin.

    Propagates the single-lag homing-loop covariance (Ẋ=FX+(FX)ᵀ+Q, RK4),
    extracts the commanded-acceleration σ_nL(t), and returns the Gaussian-tail
    probability that the random demand exceeds the missile's available g:

        P(saturate) = erfc( (n_available / σ_nL_peak) / √2 )

    (≈0.32 when the 1-σ demand equals the capability — Ch.5's "5× target /
    32 % saturation" insight). Also returns σ_miss and the σ_nL(t) profile so
    the UI can render the growth curve. 422 on non-finite/non-positive params
    (Rule #13 fail-loud, never 500)."""
    m13 = _require_bindings()

    p = m13.design.HomingLoopParams()
    p.nav_ratio = body.nav_ratio
    p.tau_s = body.tau_s
    p.closing_velocity = body.closing_velocity
    p.flight_time_s = body.flight_time_s
    p.target_accel = body.target_accel
    p.g0 = body.g0

    try:
        r = m13.design.analyze_covariance_homing(p)
    except RuntimeError as e:  # CovarianceHomingError → RuntimeError via pybind
        raise HTTPException(status_code=422, detail=str(e))

    p_sat = m13.design.prob_acceleration_saturation(
        r.peak_sigma_nl_g, body.n_available_g)

    g0 = body.g0

    # ── Zarchan Ch.6 SYSTEM ORDER honesty (Risk #3 fix) ─────────────────────
    # The single-lag covariance σ_miss above is OPTIMISTIC: Ch.6 ("Proportional
    # Navigation and Miss Distance") shows a single/zero-lag guidance model
    # SERIOUSLY UNDER-estimates the maneuver-induced miss. Surface the realistic
    # fifth-order (binomial) WORST-CASE optimal-evasive miss so the operator sees
    # the honest higher-order number, not only the optimistic single-lag one.
    # optimal_evasive_miss(N') returns the published bang-bang coefficient C
    # (82.8/97.8/124.6 for N'=3/4/5); Miss = C·T²·n_T (ft convention), scaled by
    # (g0/32.2) into the operator's unit. This is the operator surface that closes
    # APPROXIMATION_REGISTRY::binomial_homing_adjoint's "no operator consumer" gap.
    nav_ratio_used = max(3, min(5, int(round(body.nav_ratio))))
    n_t_g = body.target_accel / g0 if g0 > 0 else 0.0
    optimal_coeff = float(m13.design.optimal_evasive_miss(nav_ratio_used))
    worst_case_evasive_miss = (
        optimal_coeff * body.tau_s * body.tau_s * n_t_g
        * (g0 / _OPTIMAL_EVASIVE_G0_FT)
        if math.isfinite(optimal_coeff) else None
    )
    underestimate_factor = (
        worst_case_evasive_miss / float(r.sigma_miss)
        if (worst_case_evasive_miss is not None and r.sigma_miss > 0)
        else None
    )

    return {
        "sigma_miss": float(r.sigma_miss),
        "peak_sigma_nl_g": float(r.peak_sigma_nl_g),
        "n_available_g": float(body.n_available_g),
        "p_saturate": float(p_sat),
        # The 5× insight: peak demand σ relative to the target maneuver.
        "demand_vs_target_ratio": (
            float(r.peak_sigma_nl / body.target_accel)
            if body.target_accel > 0 else None
        ),
        "time_s": [float(x) for x in r.time_s],
        "sigma_nl_g": [float(x) / g0 for x in r.sigma_nl],
        "sigma_y": [float(x) for x in r.sigma_y],
        # Ch.6 SYSTEM ORDER honesty (Risk #3): the higher-order worst-case miss
        # so the operator never reads the single-lag σ_miss as the full story.
        "system_order": {
            "model": "fifth_order_binomial",
            "nav_ratio_used": nav_ratio_used,
            "optimal_evasive_coeff": optimal_coeff,
            "worst_case_evasive_miss": worst_case_evasive_miss,
            "single_lag_sigma_miss": float(r.sigma_miss),
            "underestimate_factor": underestimate_factor,
        },
    }


# ---------------------------------------------------------------------------
# J-R7.CH2.SATURATION-PREVIEW — POST /api/design/pn-saturation-preview
#
# Zarchan Ch.2 PN acceleration-saturation advisory: given the PN parameters
# (nav_ratio + accel_cap from Page 3.3 Guidance), the engagement geometry
# (missile speed + flight time + heading error), and the disturbances
# (heading_error_deg + target_maneuver_g), predict the peak required PN
# acceleration vs the airframe cap and return a saturates/margin/miss-class
# verdict the Page 3.3 wizard can render PRE-RUN — so the operator catches
# saturation in 1 s instead of after a 2-min run.
#
# Decision class: ADVISORY ONLY (Rule #34, APPROXIMATION_REGISTRY entry
# `pn_saturation_preview`). The 6-DOF run is the truth source; the Page 4.5
# acceptance metrics surface the actual measured peak post-run. This helper
# is the pre-run companion + the post-run cross-check anchor (Rule #36 —
# the measured peak is sanity-checked against the Zarchan linearized bound).
#
# Reach:
#   - UI_RUNTIME_REACH::mission-guidance-pn-saturation-preview (Page 3.3)
#   - UI_RUNTIME_REACH::run-acceptance-pn-saturation-bound (Page 4.5)
# Test: py_glue/tests/test_design_pn_saturation.py (wire-level, Rule #14).
# ---------------------------------------------------------------------------


class PnSaturationRequest(BaseModel):
    """Inputs for the Zarchan Ch.2 PN saturation advisory.

    All angles in degrees / accelerations in g / speeds in m/s — matches the
    operator-facing wizard fields directly. nav_ratio < 2 / non-positive cap /
    non-positive flight time / negative disturbances are rejected at the
    Pydantic gate (defence in depth — the C++ helper rejects them too).
    """

    nav_ratio: float = 4.0
    accel_cap_g: float
    missile_speed_m_s: float
    flight_time_s: float
    heading_error_deg: float = 0.0
    target_maneuver_g: float = 0.0
    g0_m_s2: float = 9.80665

    @field_validator("nav_ratio")
    @classmethod
    def nav_ratio_ge_two(cls, v: float) -> float:
        # Zarchan: PN does not converge for N' ≤ 2 (the maneuver closed-form
        # has a removable singularity at exactly N' = 2 — we keep the gate
        # at ≥ 2 for the operator-facing advisory).
        if not math.isfinite(v) or v < 2.0:
            raise ValueError("nav_ratio must be ≥ 2 and finite (Zarchan Ch.2)")
        return v

    @field_validator("accel_cap_g")
    @classmethod
    def accel_cap_positive(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0:
            raise ValueError("accel_cap_g must be a positive, finite value")
        return v

    @field_validator("missile_speed_m_s")
    @classmethod
    def missile_speed_positive(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0:
            raise ValueError("missile_speed_m_s must be a positive, finite value")
        return v

    @field_validator("flight_time_s")
    @classmethod
    def flight_time_positive(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0:
            raise ValueError("flight_time_s must be a positive, finite value")
        return v

    @field_validator("target_maneuver_g")
    @classmethod
    def target_maneuver_non_negative(cls, v: float) -> float:
        if not math.isfinite(v) or v < 0:
            raise ValueError("target_maneuver_g must be ≥ 0 and finite")
        return v


@router.post("/pn-saturation-preview")
def pn_saturation_preview(body: PnSaturationRequest) -> Dict[str, Any]:
    """Zarchan Ch.2 PN acceleration-saturation pre-run advisory.

    Returns a JSON dictionary matching the C++ `PnSaturationResult` plus a
    constant `advisory: true` marker so the frontend never forgets it is
    looking at an estimate (Rule #34 + #36 output provenance).
    """
    m13 = _require_bindings()

    inp = m13.design.PnSaturationInput()
    inp.nav_ratio = body.nav_ratio
    inp.accel_cap_g = body.accel_cap_g
    inp.missile_speed_m_s = body.missile_speed_m_s
    inp.flight_time_s = body.flight_time_s
    # HE is taken as a magnitude (the helper does abs() internally — sign
    # does not affect the peak per the closed-form n_c(0)=V_M·HE·N'/t_F).
    inp.heading_error_deg = body.heading_error_deg
    inp.target_maneuver_g = body.target_maneuver_g
    inp.g0_m_s2 = body.g0_m_s2

    result = m13.design.compute_pn_saturation(inp)
    if not result.finite:
        raise HTTPException(
            status_code=422,
            detail=(
                "pn-saturation advisory cannot be produced — inputs failed "
                "the C++ finite/range gate (NaN/Inf, nav_ratio < 2, non-positive "
                "cap/flight-time/speed, or negative target maneuver)."
            ),
        )

    return {
        # Zarchan closed-form predictions (g).
        "predicted_initial_peak_g": float(result.predicted_initial_peak_g),
        "predicted_terminal_peak_g": float(result.predicted_terminal_peak_g),
        "predicted_overall_peak_g": float(result.predicted_overall_peak_g),
        # Cap echo + comparator.
        "accel_cap_g": float(result.accel_cap_g),
        "saturation_margin_g": float(result.saturation_margin_g),
        "saturates": bool(result.saturates),
        # Coarse operator-facing miss-class verdict.
        "miss_class": str(result.miss_class),
        # Rule #34/#36 markers.
        "advisory": True,
        "decision_class": "advisory_only",
        "source": (
            "Zarchan, Tactical and Strategic Missile Guidance, "
            "6th ed. (AIAA 2012), Chapter 2 pages 30-32 "
            "(closed-form acceleration solutions)"
        ),
    }


# ---------------------------------------------------------------------------
# J-MARGINS-MIGRATE — POST /api/design/vehicle-stability-sweep
#
# Stage 3 GNC Live-Lab "Stability Margins" card backend
# (STABILITY_MARGINS_MIGRATION_PLAN.md §A.3). GM/PM across a Mach sweep of
# the VEHICLE'S OWN linearised airframe (catalog aero CSVs) with the
# OPERATOR'S controller backend + gains — the same ``control_params`` wire
# shape the run request carries (Rule #100/#101). Deterministic (Rule #20).
# ---------------------------------------------------------------------------

_MARGIN_INF_SENTINEL = 1e308  # wire sentinel for "no crossover = ∞ margin"


class VehicleStabilitySweepRequest(BaseModel):
    """Sweep request. ``control_params`` uses the run-wire ``ControlParams``
    schema so the card can forward exactly what the run would fly
    (Rule #100/#101 — no parallel gain vocabulary)."""

    preset_id: str
    control_backend: str
    control_params: Optional[Dict[str, Any]] = None
    # explicit (mach, altitude_m) pairs; None → the vehicle's own aero-CSV
    # Mach axis at ``altitude_m`` (Rule #37 input-derived grid)
    flight_points: Optional[List[List[float]]] = None
    altitude_m: float = 5000.0
    omega_grid_min: float = 0.05
    omega_grid_max: float = 5000.0
    omega_grid_n: int = 600

    @field_validator("altitude_m")
    @classmethod
    def _alt_finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("altitude_m must be finite")
        return v

    @field_validator("flight_points")
    @classmethod
    def _points_shape(cls, v):
        if v is None:
            return v
        if not v:
            raise ValueError("flight_points must be non-empty when supplied")
        for pt in v:
            if len(pt) != 2 or not all(math.isfinite(float(x)) for x in pt):
                raise ValueError(
                    "each flight point must be a finite [mach, altitude_m] pair")
        return v

    @field_validator("omega_grid_n")
    @classmethod
    def _grid_n(cls, v: int) -> int:
        if v < 10 or v > 5000:
            raise ValueError("omega_grid_n must be in [10, 5000]")
        return v


@router.post("/vehicle-stability-sweep")
def vehicle_stability_sweep_endpoint(
    body: VehicleStabilitySweepRequest,
) -> Dict[str, Any]:
    """Vehicle + operator-controller GM/PM Mach sweep (Jackson §VII gate).

    422 fail-loud (Rule #13) on: passthrough (no feedback loop),
    dynamic-inversion (no faithful linearisation yet), unknown backend /
    preset, invalid grids. ``gm_db``/``pm_deg`` carry the 1e308 sentinel
    when no crossover exists (infinite margin — honest absence)."""
    _require_bindings()
    from . import controls_design  # noqa: PLC0415 (heavy import)
    from .schemas import ControlParams  # noqa: PLC0415

    params = None
    if body.control_params is not None:
        try:
            params = ControlParams(**body.control_params)
        except Exception as e:  # pydantic ValidationError → honest 422
            raise HTTPException(
                status_code=422, detail=f"control_params invalid: {e}")

    flight_points = (
        [(float(p[0]), float(p[1])) for p in body.flight_points]
        if body.flight_points is not None else None
    )
    try:
        result = controls_design.vehicle_stability_sweep(
            body.preset_id,
            body.control_backend,
            params,
            flight_points=flight_points,
            altitude_m=body.altitude_m,
            omega_grid=(
                body.omega_grid_min, body.omega_grid_max, body.omega_grid_n),
        )
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    def _wire(v: Optional[float]) -> float:
        return _MARGIN_INF_SENTINEL if v is None else float(v)

    return {
        "preset_id": result.preset_id,
        "control_backend": result.control_backend,
        "sweep": [
            {
                "mach": p.mach,
                "altitude_m": p.altitude_m,
                "gm_db": _wire(p.gm_db),
                "pm_deg": _wire(p.pm_deg),
                "gm_found": p.gm_found,
                "pm_found": p.pm_found,
                "gm_omega_rad_s": p.gm_omega_rad_s,
                "pm_omega_rad_s": p.pm_omega_rad_s,
            }
            for p in result.points
        ],
        "worst_gm": (
            {"mach": result.worst_gm_mach, "gm_db": result.worst_gm_db}
            if result.worst_gm_db is not None else None
        ),
        "worst_pm": (
            {"mach": result.worst_pm_mach, "pm_deg": result.worst_pm_deg}
            if result.worst_pm_deg is not None else None
        ),
        "meets_jackson": result.meets_jackson,
        "all_crossovers_found": result.all_crossovers_found,
        "required_gm_db": 6.0,
        "required_pm_deg": 30.0,
        "notes": result.notes,
        "vehicle_airframe": {
            "preset_id": result.preset_id,
            "mass_kg": result.mass_kg,
            "iyy_kgm2": result.iyy_kgm2,
        },
        # Rule #34/#36 provenance — fixed-altitude linearised estimate, the
        # 6-DOF run stays authoritative.
        "advisory": True,
        "decision_class": "advisory_only",
        "source": (
            "vehicle catalog aero CSVs, linearised pitch plant + operator "
            "controller gains; Jackson §VII margin floors (GM ≥ 6 dB, "
            "PM ≥ 30°)"
        ),
    }


# ---------------------------------------------------------------------------
# J-MARGINS-MIGRATE — POST /api/design/vehicle-acceleration-saturation
#
# Plan §F.1: Zarchan Ch.5 saturation analysis with the VEHICLE'S OWN
# n_available (aero-table derivatives + trim deduction + mission g gate —
# controls_design.vehicle_control_authority) instead of a hand-typed
# n_available_g. Reuses the existing /acceleration-saturation covariance
# machinery verbatim (Rule #23). ADVISORY ONLY (Rule #34).
# ---------------------------------------------------------------------------

_SI_G0_MPS2 = 9.80665
_ZARCHAN_TAU_BASELINE_S = 1.0        # Ch.5 single-lag baseline
_ZARCHAN_TF_BASELINE_S = 10.0        # Ch.5 baseline flight time


class VehicleSaturationRequest(BaseModel):
    """Vehicle-derived Zarchan Ch.5 saturation request (SI units).

    ``n_available_g`` is NOT accepted — it is derived from the vehicle
    (Rule #37 input-derived physics). Optional engagement fields fall back
    to labelled defaults; the response carries a provenance tag for each."""

    preset_id: str
    # flight point at which the vehicle's authority is evaluated
    mach: float
    altitude_m: float = 5000.0
    # engagement — Zarchan Ch.5 parameters, SI
    target_maneuver_g: float = 3.0
    nav_ratio: float = 3.0
    tau_s: Optional[float] = None             # None → catalog servo-derived
    closing_velocity_mps: Optional[float] = None   # None → mach·a(alt)
    flight_time_s: Optional[float] = None     # None → Zarchan 10 s baseline

    @field_validator("mach")
    @classmethod
    def _mach_ok(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError("mach must be finite and > 0")
        return v

    @field_validator("altitude_m")
    @classmethod
    def _alt_ok(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("altitude_m must be finite")
        return v

    @field_validator("target_maneuver_g", "nav_ratio")
    @classmethod
    def _nonneg(cls, v: float) -> float:
        if not math.isfinite(v) or v < 0.0:
            raise ValueError("must be finite and ≥ 0")
        return v

    @field_validator("tau_s", "closing_velocity_mps", "flight_time_s")
    @classmethod
    def _opt_pos(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return v
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError("must be finite and > 0 when supplied")
        return v


@router.post("/vehicle-acceleration-saturation")
def vehicle_acceleration_saturation(
    body: VehicleSaturationRequest,
) -> Dict[str, Any]:
    """Zarchan Ch.5 saturation margin with vehicle-derived n_available.

    n_available = min(aero-limited, actuator-limited-with-trim, mission
    g gate) from the vehicle's own aero tables + fin servo cap
    (controls_design.vehicle_control_authority — mirrors the C++
    compute_control_authority composition). τ falls back to a guidance
    time constant derived from the catalog fin-servo lag when present,
    else the Zarchan 1 s baseline; V_c falls back to the vehicle's own
    speed at the flight point; t_F to the Ch.5 10 s baseline. Every
    fallback is labelled in ``derived`` (Rule #36 provenance).
    422 fail-loud on unknown preset / degenerate aero (Rule #13)."""
    _require_bindings()
    from . import atmosphere_lookup, controls_design  # noqa: PLC0415 (heavy import)

    try:
        authority = controls_design.vehicle_control_authority(
            body.preset_id, body.mach, body.altitude_m)
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    derived: Dict[str, Any] = {
        "n_available_g": {
            "value": authority.n_available_g,
            "source": "vehicle_authority",
            "binding_constraint": authority.binding_constraint,
        },
    }

    # τ — homing-loop guidance time constant. The catalog fin-servo lag is a
    # LOWER bound on the loop lag; absent a measured closed-loop constant we
    # keep the published Ch.5 baseline and disclose it (Rule #36 — an invented
    # "servo × factor" constant would violate Rule #37).
    if body.tau_s is not None:
        tau_s = body.tau_s
        derived["tau_s"] = {"value": tau_s, "source": "request"}
    else:
        tau_s = _ZARCHAN_TAU_BASELINE_S
        derived["tau_s"] = {
            "value": tau_s,
            "source": "zarchan_ch5_baseline",
        }

    if body.closing_velocity_mps is not None:
        v_c = body.closing_velocity_mps
        derived["closing_velocity_mps"] = {"value": v_c, "source": "request"}
    else:
        # static target ⇒ V_c ≈ the vehicle's own speed at the flight point
        v_c = body.mach * atmosphere_lookup.speed_of_sound(
            body.altitude_m,
            controls_design._resolve_atmosphere_profile(body.preset_id),
        )
        derived["closing_velocity_mps"] = {
            "value": v_c,
            "source": "derived_from_mach",
        }

    if body.flight_time_s is not None:
        t_f = body.flight_time_s
        derived["flight_time_s"] = {"value": t_f, "source": "request"}
    else:
        t_f = _ZARCHAN_TF_BASELINE_S
        derived["flight_time_s"] = {
            "value": t_f,
            "source": "zarchan_ch5_baseline",
        }

    # Reuse the existing covariance endpoint machinery verbatim (Rule #23).
    inner = acceleration_saturation(AccelerationSaturationRequest(
        nav_ratio=body.nav_ratio,
        tau_s=tau_s,
        closing_velocity=v_c,
        flight_time_s=t_f,
        target_accel=body.target_maneuver_g * _SI_G0_MPS2,
        g0=_SI_G0_MPS2,
        n_available_g=authority.n_available_g,
    ))

    return {
        "preset_id": body.preset_id,
        "mach": authority.mach,
        "altitude_m": authority.altitude_m,
        "authority": {
            "n_available_g": authority.n_available_g,
            "n_aero_g": authority.n_aero_g,
            "n_actuator_g": authority.n_actuator_g,
            "mission_g_gate": authority.mission_g_gate,
            "binding_constraint": authority.binding_constraint,
            "trim_deflection_deg": authority.trim_deflection_deg,
            "delta_max_deg": authority.delta_max_deg,
            "delta_max_source": authority.delta_max_source,
            "q_bar_pa": authority.q_bar_pa,
            "notes": authority.notes,
        },
        "derived": derived,
        "saturation": inner,
        # Rule #34/#36 — linear covariance model, the 6-DOF run stays
        # authoritative.
        "advisory": True,
        "decision_class": "advisory_only",
        "source": (
            "Zarchan Ch.5 single-lag covariance; n_available from the "
            "vehicle's own aero tables + fin servo cap + mission g gate "
            "(min of aero / actuator-with-trim / gate)"
        ),
    }
