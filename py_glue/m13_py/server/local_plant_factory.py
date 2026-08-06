"""LocalPlantFactory — the single shared linear-plant model for GNC design.

Session 3 of ``GAIN_SCHEDULING_MASTER_PLAN.md`` (§6). This module is the ONE
place that turns a catalog rocket + a flight condition ``(Mach, altitude)`` into
a *linear plant model* — per-axis state-space + transfer functions + local
control authority — that every downstream design consumer reads from:

* the gain-schedule synthesiser (Session 4) linearises HERE, not from its own
  re-derivation;
* the margin/verify path (:func:`controls_design._open_loop_for_backend`) uses
  the SAME pitch state-space primitive (:func:`controls_design._pitch_plant`),
  so "design plant" and "margin plant" are byte-identical by construction
  (Rule #23 — one source; §11 G3 gate "single design/margin plant hash").

Why a shared factory (the founding gap):
    Before this module the pitch plant was built ad-hoc inside the margin sweep
    and the (Mach-nearest) airframe extractor, while a Session-4 synthesiser
    would have had to re-derive the derivatives a THIRD time — three models of
    the same physical truth drifting silently (Rule #108). The factory makes the
    linear plant a first-class, hashable, provenance-carrying artifact.

Determinism (Rule #20): no sim, no RNG, no wall-clock — pure aero-table slices +
closed-form derivatives. Same ``(preset, Mach, alt, aero_interp)`` ⇒ same
``content_sha256`` across restarts.

Aero interpolation (Rule #37 — input-derived, no literals):
    * ``aero_interp="nearest"`` delegates to the LEGACY
      :func:`controls_design._build_airframe_at_point` (Mach-nearest row) — the
      bit-exact bridge to the existing golden/margin behaviour.
    * ``aero_interp="monotone"`` interpolates the aero coefficient ROWS across
      Mach with the Session-2 :func:`gain_schedule_envelope.interp_coeff_row_at_mach`
      (``monotone_linear_v1``) BEFORE fitting the small-angle slope — the honest
      off-knot linearisation the schedule anchors want. At an exact Mach knot the
      two paths agree byte-for-byte (the interp returns the knot row verbatim).

Roll axis (§6 — "roll from the derivatives or off; never a generic tau"):
    Roll damping ``Lp`` comes from the tabulated ``Clp`` (damping CSV); roll
    control authority ``Lδ`` from the tabulated ``∂Cll/∂δroll`` (roll-aero CSV).
    When the airframe carries no usable roll authority (``|Cll_δ| < 1e-3``) the
    roll channel verdict is ``off_no_authority`` — no roll gains are scheduled,
    and NO synthetic first-order roll time constant is invented.

@req SR-DSN-GAIN-SCHED-PLANT-001 Rule #23 Rule #37 Rule #20 Rule #108 Rule #99
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Optional, Tuple

# Round-trip-stable hashing precision (mirrors gain_schedule_envelope so the two
# Session-2/3 artifacts share one determinism contract — Rule #20).
_HASH_ROUND_DECIMALS = 9

# Small-signal linearisation window for the roll-control slope (mirrors the
# pitch/yaw fit window in controls_design — Rule #23 by convention).
_ROLL_AUTHORITY_EPS_PER_RAD = 1.0e-3  # below this |∂Cll/∂δ| ⇒ no roll authority

# Default fin-deflection authority envelope (mirrors
# controls_design._DEFAULT_DELTA_MAX_DEG — a saturated fin can only deliver the
# moment its geometry allows; Rule #37 authority budget).
_DEFAULT_DELTA_MAX_DEG = 20.0


class LocalPlantError(ValueError):
    """Raised (by name — Rule #13) when a linear plant cannot be built:
    out-of-domain Mach, non-physical geometry, or a degenerate flight
    condition. A ``ValueError`` subclass so existing 422 handlers surface it."""


# ── transfer function ────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TransferFunction:
    """A SISO continuous transfer function ``num(s)/den(s)`` (descending powers).

    ``poles``/``zeros`` are the roots (sorted deterministically). ``num``/``den``
    are the polynomial coefficient tuples. Built from a state-space triple via
    the Faddeev–LeVerrier recursion (numpy-only, deterministic — Rule #20)."""

    output: str                    # what the numerator measures (e.g. "q", "theta")
    num: Tuple[float, ...]
    den: Tuple[float, ...]
    poles: Tuple[Tuple[float, float], ...]  # (re, im) pairs
    zeros: Tuple[Tuple[float, float], ...]  # (re, im) pairs

    @property
    def is_finite(self) -> bool:
        return all(math.isfinite(c) for c in self.num) and all(
            math.isfinite(c) for c in self.den
        )


# ── roll channel ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class RollChannel:
    """First-order roll-rate dynamics ``ṗ = Lp·p + M_roll/Ixx``; ``φ̇ = p``.

    ``verdict``:
      * ``scheduled``       — real roll authority; roll gains SHOULD be scheduled.
      * ``off_no_authority``— ``|Cll_δ| < 1e-3`` ⇒ damping-only, no roll gains.
      * ``absent_table``    — no ``roll_aero_coeffs.csv`` ⇒ no roll model.
    """

    verdict: str
    ixx_kgm2: float
    clp_per_rad: float               # roll-damping coefficient (tabulated)
    cll_delta_per_rad: Optional[float]  # roll-control effectiveness (tabulated)
    lp_per_s: float                  # aerodynamic roll-damping eigenvalue
    l_delta_per_s2_per_rad: float    # roll ang-accel per rad of fin
    moment_avail_nm: float           # q̄·S·d·|Cll_δ|·δ_max (local roll authority)
    rate_over_moment: Optional[TransferFunction]      # p(s)/M_roll(s)
    attitude_over_moment: Optional[TransferFunction]  # φ(s)/M_roll(s)


# ── the plant ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class LocalLinearPlant:
    """The shared linear plant at one flight condition — the Session-3 artifact.

    ``pitch_a/b/c`` are the SAME state-space :func:`controls_design._pitch_plant`
    hands the margin solver (single source — §11 G3). The per-axis transfer
    functions + poles are derived from that triple. ``content_sha256`` binds the
    whole thing for provenance (Rule #36) + drift detection (Rule #20)."""

    preset_id: str
    mach: float
    altitude_m: float
    aero_interp: str                 # "nearest" | "monotone"
    tau_servo_s: Optional[float]
    delta_max_deg: float

    # Source derivatives (the physical truth this plant linearises — Rule #99
    # every one of these MUST move the plant when the operator changes it).
    q_bar_pa: float
    velocity_mps: float
    m_alpha: float
    m_q: float
    m_delta: float
    z_alpha: float
    z_delta: float
    l_alpha: float
    omega_af_rad_s: float
    classification: str              # "stable" | "marginal" | "unstable"
    response_type: str               # "minimum_phase" | "non_minimum_phase"

    # Local pitch control authority (§7.2 — M_avail = q̄·S·d·Cmδ·δ_max).
    pitch_moment_avail_nm: float

    # Pitch state-space (from _pitch_plant — the single source).
    pitch_a: Tuple[Tuple[float, ...], ...]
    pitch_b: Tuple[Tuple[float, ...], ...]
    pitch_c: Tuple[Tuple[float, ...], ...]

    # Pitch SISO transfer functions (moment input → measured output).
    rate_over_moment: TransferFunction       # q(s)/M(s)
    attitude_over_moment: TransferFunction   # θ(s)/M(s)
    accel_over_moment: TransferFunction      # a_z(s)/M(s)

    roll: RollChannel

    @property
    def content_sha256(self) -> str:
        payload = {
            "preset_id": self.preset_id,
            "mach": _r(self.mach),
            "altitude_m": _r(self.altitude_m),
            "aero_interp": self.aero_interp,
            "tau_servo_s": _r(self.tau_servo_s) if self.tau_servo_s is not None else None,
            "delta_max_deg": _r(self.delta_max_deg),
            "q_bar_pa": _r(self.q_bar_pa),
            "velocity_mps": _r(self.velocity_mps),
            "m_alpha": _r(self.m_alpha),
            "m_q": _r(self.m_q),
            "m_delta": _r(self.m_delta),
            "z_alpha": _r(self.z_alpha),
            "z_delta": _r(self.z_delta),
            "l_alpha": _r(self.l_alpha),
            "omega_af_rad_s": _r(self.omega_af_rad_s),
            "classification": self.classification,
            "response_type": self.response_type,
            "pitch_moment_avail_nm": _r(self.pitch_moment_avail_nm),
            "pitch_a": _r_mat(self.pitch_a),
            "pitch_b": _r_mat(self.pitch_b),
            "pitch_c": _r_mat(self.pitch_c),
            "rate_tf": _tf_digest(self.rate_over_moment),
            "attitude_tf": _tf_digest(self.attitude_over_moment),
            "accel_tf": _tf_digest(self.accel_over_moment),
            "roll": {
                "verdict": self.roll.verdict,
                "lp_per_s": _r(self.roll.lp_per_s),
                "l_delta": _r(self.roll.l_delta_per_s2_per_rad),
                "moment_avail_nm": _r(self.roll.moment_avail_nm),
                "clp": _r(self.roll.clp_per_rad),
                "cll_delta": (
                    _r(self.roll.cll_delta_per_rad)
                    if self.roll.cll_delta_per_rad is not None else None
                ),
                "rate_tf": (
                    _tf_digest(self.roll.rate_over_moment)
                    if self.roll.rate_over_moment is not None else None
                ),
                "attitude_tf": (
                    _tf_digest(self.roll.attitude_over_moment)
                    if self.roll.attitude_over_moment is not None else None
                ),
            },
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ── hashing helpers ──────────────────────────────────────────────────────────
def _r(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    return round(float(x), _HASH_ROUND_DECIMALS)


def _r_mat(mat: Tuple[Tuple[float, ...], ...]) -> list:
    return [[_r(v) for v in row] for row in mat]


def _tf_digest(tf: TransferFunction) -> dict:
    return {
        "output": tf.output,
        "num": [_r(c) for c in tf.num],
        "den": [_r(c) for c in tf.den],
        "poles": [[_r(re), _r(im)] for (re, im) in tf.poles],
        "zeros": [[_r(re), _r(im)] for (re, im) in tf.zeros],
    }


# ── state-space → transfer function (Faddeev–LeVerrier) ──────────────────────
def _ss_to_tf_siso(A, B_col, C_row, output: str) -> TransferFunction:
    """SISO ``C_row·(sI−A)^{-1}·B_col`` via the Faddeev–LeVerrier recursion.

    Deterministic + numpy-only (Rule #20): no ``scipy``. Returns descending-power
    coefficient tuples. ``den`` is the characteristic polynomial (poles = eig A);
    ``num`` has degree ``n-1`` (num[k] = C·M_k·B). Handles the degenerate
    ``n == 0`` (pure feedthrough) case defensively even though every plant here
    has ≥ 1 state.
    """
    import numpy as np  # noqa: PLC0415 (design-time only)

    A = np.asarray(A, dtype=float)
    b = np.asarray(B_col, dtype=float).reshape(-1)
    c = np.asarray(C_row, dtype=float).reshape(-1)
    n = A.shape[0]
    if n == 0:  # pragma: no cover - defensive; plants always have states
        return TransferFunction(output=output, num=(0.0,), den=(1.0,),
                                poles=(), zeros=())

    eye = np.eye(n)
    M = eye.copy()                 # M_0 = I
    num_mats = [M.copy()]          # M_0 .. M_{n-1}
    den = [1.0]                    # 1, c_1, .., c_n
    for k in range(1, n + 1):
        AM = A @ M
        ck = -np.trace(AM) / k
        M = AM + ck * eye          # M_k
        den.append(float(ck))
        if k < n:
            num_mats.append(M.copy())

    num = [float(c @ (Mk @ b)) for Mk in num_mats]  # degree n-1 → n coeffs

    poles = _roots_as_pairs(np.linalg.eigvals(A))
    # Trim leading numerator zeros so np.roots sees the true zero set.
    num_trim = _strip_leading_zeros(num)
    zeros = _roots_as_pairs(np.roots(num_trim)) if len(num_trim) > 1 else ()
    return TransferFunction(
        output=output, num=tuple(num), den=tuple(den), poles=poles, zeros=zeros
    )


def _strip_leading_zeros(coeffs: list) -> list:
    out = list(coeffs)
    while len(out) > 1 and abs(out[0]) < 1e-15:
        out.pop(0)
    return out


def _roots_as_pairs(roots) -> Tuple[Tuple[float, float], ...]:
    """Deterministically sorted (re, im) pairs (Rule #20 — stable hashing)."""
    pairs = [
        (round(float(z.real), _HASH_ROUND_DECIMALS),
         round(float(z.imag), _HASH_ROUND_DECIMALS))
        for z in roots
    ]
    pairs.sort()
    return tuple(pairs)


# ── monotone airframe (off-knot linearisation) ───────────────────────────────
def _build_airframe_monotone(preset_id: str, mach: float, altitude_m: float):
    """``_build_airframe_at_point`` with monotone-linear Mach interpolation.

    A parallel builder (NOT a refactor of the golden-path
    :func:`controls_design._build_airframe_at_point`) so the legacy Mach-nearest
    behaviour stays bit-exact for the golden fixtures (Rule #20). The ONLY
    difference is the row selection: instead of ``_row_at_mach(nearest)`` this
    interpolates the coefficient row across Mach with ``interp_coeff_row_at_mach``
    (``monotone_linear_v1``) before the small-angle slope fit. Everything else
    (geometry, dynamic pressure, derivative formulas, classification) is
    reproduced identically so the two builders agree at an exact Mach knot.
    """
    from . import atmosphere_lookup  # noqa: PLC0415
    from . import controls_design as cd  # noqa: PLC0415
    from . import presets as pr  # noqa: PLC0415
    from .gain_schedule_envelope import interp_coeff_row_at_mach  # noqa: PLC0415

    if not math.isfinite(mach) or mach < 0.0:
        raise LocalPlantError(f"mach must be finite and ≥ 0 (got {mach!r})")
    if not math.isfinite(altitude_m):
        raise LocalPlantError(f"altitude_m must be finite (got {altitude_m!r})")

    preset = pr.get_preset(preset_id)
    s_ref = float(preset.S_ref)
    d_ref = float(preset.D_body)
    iyy = float(preset.inertia_full[1])
    ixx = float(preset.inertia_full[0])
    mass = float(preset.mass_dry + preset.mass_propellant)
    if iyy <= 0.0 or mass <= 0.0 or s_ref <= 0.0 or d_ref <= 0.0:
        raise LocalPlantError(
            f"'{preset_id}': non-physical geometry/mass "
            f"(S={s_ref}, d={d_ref}, Iyy={iyy}, m={mass})"
        )

    profile_id = cd._resolve_atmosphere_profile(preset_id)
    velocity = mach * atmosphere_lookup.speed_of_sound(altitude_m, profile_id)
    if velocity < 1.0:
        raise LocalPlantError(
            f"'{preset_id}': mach {mach:.4f} → v {velocity:.2f} m/s too low "
            "to design a meaningful autopilot (Mach must be > ~0.003)"
        )
    q_bar = atmosphere_lookup.q_bar(altitude_m, velocity, profile_id)

    yaml_path = cd._catalog_yaml_path(preset_id)
    block = pr._read_aero_block(yaml_path)
    if not block:
        raise LocalPlantError(f"'{preset_id}': no v2 aero block in {yaml_path}")
    base = yaml_path.parent

    aero = pr._load_aero_coeffs_csv((base / block["aero_coeffs_csv"]).resolve())
    n_alpha = len(aero.alpha_axis)
    cm_row = interp_coeff_row_at_mach(
        aero.mach_axis, aero.cm, n_alpha, mach, table_name="aero_cm")
    cn_row = interp_coeff_row_at_mach(
        aero.mach_axis, aero.cn, n_alpha, mach, table_name="aero_cn")
    cm_alpha = cd._static_alpha_slope_per_rad(aero.alpha_axis, cm_row)
    cn_alpha = cd._static_alpha_slope_per_rad(aero.alpha_axis, cn_row)

    fin = pr._load_fin_deflection_coeffs_csv(
        (base / block["fin_deflection_csv"]).resolve())
    n_delta = len(fin.delta_axis_deg)
    cmd_row = interp_coeff_row_at_mach(
        fin.mach_axis, fin.cmd, n_delta, mach, table_name="fin_cmd")
    cnd_row = interp_coeff_row_at_mach(
        fin.mach_axis, fin.cnd, n_delta, mach, table_name="fin_cnd")
    cm_delta = cd._origin_slope_per_rad(fin.delta_axis_deg, cmd_row)
    cn_delta = cd._origin_slope_per_rad(fin.delta_axis_deg, cnd_row)

    cm_q = _cm_q_monotone(block, base, mach)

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
    response_type = "non_minimum_phase" if cm_delta < 0.0 else "minimum_phase"

    return cd.AirframeModel(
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


def _cm_q_monotone(block: dict, base, mach: float) -> float:
    """Monotone-interpolated pitch damping ``Cm_q`` at ``mach``, low alpha.

    Reuses the canonical damping loader (Rule #23) + the Session-2 interp. Degrades
    to ``0.0`` (the un-damped airframe) when the table is absent/malformed — same
    graceful contract as ``controls_design._load_cm_q_at_mach`` (damping is a
    small correction; Rule #13's fail-loud is reserved for the flight path)."""
    from . import presets as pr  # noqa: PLC0415
    from .gain_schedule_envelope import interp_coeff_row_at_mach  # noqa: PLC0415

    damp_name = block.get("damping_coeffs_csv")
    if not damp_name:
        return 0.0
    path = (base / damp_name).resolve()
    try:
        grid = pr._load_damping_coeffs_csv(path)
    except (FileNotFoundError, ValueError):
        return 0.0
    n_alpha = len(grid.alpha_axis)
    cmq_row = interp_coeff_row_at_mach(
        grid.mach_axis, grid.cmq, n_alpha, mach, table_name="damping_cmq")
    j_low = min(range(n_alpha), key=lambda j: abs(grid.alpha_axis[j]))
    return float(cmq_row[j_low])


# ── roll derivatives ─────────────────────────────────────────────────────────
def _clp_monotone(block: dict, base, mach: float) -> float:
    """Monotone-interpolated roll damping ``Clp`` at ``mach``, low alpha
    (0.0 when the damping table is absent — the roll-damping-free airframe)."""
    from . import presets as pr  # noqa: PLC0415
    from .gain_schedule_envelope import interp_coeff_row_at_mach  # noqa: PLC0415

    damp_name = block.get("damping_coeffs_csv")
    if not damp_name:
        return 0.0
    path = (base / damp_name).resolve()
    try:
        grid = pr._load_damping_coeffs_csv(path)
    except (FileNotFoundError, ValueError):
        return 0.0
    n_alpha = len(grid.alpha_axis)
    clp_row = interp_coeff_row_at_mach(
        grid.mach_axis, grid.clp, n_alpha, mach, table_name="damping_clp")
    j_low = min(range(n_alpha), key=lambda j: abs(grid.alpha_axis[j]))
    return float(clp_row[j_low])


def _roll_ctrl_slope_at_mach(block: dict, base, mach: float) -> Optional[float]:
    """Mach-local roll-control effectiveness ``∂Cll/∂δroll`` [1/rad] at low alpha.

    Interpolates the per-Mach-station δ>0 least-squares slopes across Mach with
    ``monotone_linear_v1`` (so changing ``Cll_δ`` at the query Mach moves the
    plant — Rule #99). Returns ``None`` when there is no roll table OR the local
    authority is below ``_ROLL_AUTHORITY_EPS_PER_RAD`` (⇒ the roll channel is
    ``off_no_authority``; no synthetic roll tau is invented — §6).
    """
    from . import presets as pr  # noqa: PLC0415
    from .gain_schedule_envelope import interp_coeff_row_at_mach  # noqa: PLC0415

    roll_name = block.get("roll_aero_csv") or block.get("roll_aero_coeffs_csv")
    if not roll_name:
        return None
    path = (base / roll_name).resolve()
    # A missing roll table is optional; a declared table is authoritative.
    # Malformed or non-canonical data must reject the plant rather than
    # silently disabling roll authority.
    grid = pr._load_roll_aero_csv(path)
    n_alpha = len(grid.alpha_axis_deg)
    n_def = len(grid.def_roll_axis_deg)
    j_low = min(range(n_alpha), key=lambda j: abs(grid.alpha_axis_deg[j]))
    station_slopes: list[float] = []
    for i in range(len(grid.mach_axis)):
        sdd = 0.0
        sdc = 0.0
        for k, d_deg in enumerate(grid.def_roll_axis_deg):
            if d_deg <= 0.0:
                continue  # plant uses |δ|·sign(δ) ⇒ δ>0 branch defines slope
            d_rad = math.radians(d_deg)
            idx = (i * n_alpha + j_low) * n_def + k
            sdd += d_rad * d_rad
            sdc += d_rad * grid.cll[idx]
        station_slopes.append(sdc / sdd if sdd > 0.0 else 0.0)

    slope_row = interp_coeff_row_at_mach(
        grid.mach_axis, station_slopes, 1, mach, table_name="roll_ctrl_slope")
    slope = float(slope_row[0])
    if abs(slope) < _ROLL_AUTHORITY_EPS_PER_RAD:
        return None
    return slope


def _build_roll_channel(
    af, block: dict, base, mach: float, delta_max_deg: float
) -> RollChannel:
    """Assemble the first-order roll channel from the tabulated derivatives."""
    ixx = af.ixx_kgm2
    q_bar = af.q_bar_pa
    s_ref = af.s_ref_m2
    d_ref = af.d_ref_m
    vel = af.velocity_mps

    clp = _clp_monotone(block, base, mach)
    lp = q_bar * s_ref * d_ref * d_ref * clp / (2.0 * vel * ixx)

    cll_delta = _roll_ctrl_slope_at_mach(block, base, mach)
    roll_name = block.get("roll_aero_csv") or block.get("roll_aero_coeffs_csv")

    if cll_delta is None:
        verdict = "off_no_authority" if roll_name else "absent_table"
        l_delta = 0.0
        moment_avail = 0.0
    else:
        verdict = "scheduled"
        # roll ang-accel per rad of fin: q̄·S·d·Cll_δ / Ixx
        l_delta = q_bar * s_ref * d_ref * cll_delta / ixx
        moment_avail = q_bar * s_ref * d_ref * abs(cll_delta) * math.radians(
            delta_max_deg)

    # State-space (moment input): states [p, φ]; ṗ = Lp·p + M/Ixx, φ̇ = p.
    A = ((lp, 0.0), (1.0, 0.0))
    B = ((1.0 / ixx,), (0.0,))
    rate_tf = _ss_to_tf_siso(A, B, (1.0, 0.0), "p")        # p/M
    att_tf = _ss_to_tf_siso(A, B, (0.0, 1.0), "phi")       # φ/M
    return RollChannel(
        verdict=verdict, ixx_kgm2=ixx, clp_per_rad=clp,
        cll_delta_per_rad=cll_delta, lp_per_s=lp,
        l_delta_per_s2_per_rad=l_delta, moment_avail_nm=moment_avail,
        rate_over_moment=rate_tf, attitude_over_moment=att_tf,
    )


def _assert_mach_in_aero_domain(preset_id: str, mach: float) -> None:
    """Reject a Mach query outside the tabulated aero envelope for BOTH interp
    modes (Rule #13/#99).

    The monotone path rejects out-of-domain Mach implicitly (its
    ``interp_coeff_row_at_mach`` calls raise ``AeroDomainError``), but the legacy
    nearest bridge would snap an out-of-domain Mach to an edge row silently. This
    explicit guard closes that gap so the factory NEVER returns a plant built on
    aero it does not actually cover — regardless of ``aero_interp`` or
    ``include_roll``.
    """
    from . import controls_design as cd  # noqa: PLC0415
    from . import presets as pr  # noqa: PLC0415

    yaml_path = cd._catalog_yaml_path(preset_id)
    block = pr._read_aero_block(yaml_path)
    if not block or "aero_coeffs_csv" not in block:
        # No v2 aero block — let the airframe builder raise its own by-name error.
        return
    aero = pr._load_aero_coeffs_csv((yaml_path.parent / block["aero_coeffs_csv"]).resolve())
    axis = aero.mach_axis
    if not axis:
        return
    lo, hi = axis[0], axis[-1]
    tol = 1e-9 * max(1.0, abs(hi))
    if mach < lo - tol or mach > hi + tol:
        raise LocalPlantError(
            f"'{preset_id}': Mach {mach:.4f} is outside the tabulated aero domain "
            f"[{lo:.4f}, {hi:.4f}] — no silent nearest-Mach reuse; extend the CSV "
            f"or clip the design grid to the aero envelope."
        )


# ── the factory entry point ──────────────────────────────────────────────────
def build_local_plant(
    preset_id: str,
    mach: float,
    altitude_m: float,
    *,
    aero_interp: str = "monotone",
    tau_servo_s: Optional[float] = None,
    delta_max_deg: float = _DEFAULT_DELTA_MAX_DEG,
    include_roll: bool = True,
) -> LocalLinearPlant:
    """Build the shared linear plant at ``(mach, altitude_m)`` for ``preset_id``.

    * ``aero_interp="nearest"`` — bit-exact bridge to the legacy
      :func:`controls_design._build_airframe_at_point` (golden/margin behaviour).
    * ``aero_interp="monotone"`` — off-knot ``monotone_linear_v1`` linearisation.

    ``tau_servo_s`` defaults to the catalog fin-servo lag
    (:func:`controls_design._resolve_pid_physical_limits`) so the pitch plant
    matches the one the margin solver builds (single source — §11 G3). When the
    catalog has no servo lag, the plant is the strictly-proper (servo-less) form.

    Raises :class:`LocalPlantError` (a ``ValueError``) on out-of-domain Mach,
    non-physical geometry, or a degenerate flight condition (Rule #13 by name).
    """
    from . import controls_design as cd  # noqa: PLC0415
    from . import presets as pr  # noqa: PLC0415

    if aero_interp not in ("nearest", "monotone"):
        raise LocalPlantError(
            f"aero_interp must be 'nearest' or 'monotone' (got {aero_interp!r})"
        )
    if not (math.isfinite(delta_max_deg) and 0.0 < delta_max_deg <= 90.0):
        raise LocalPlantError(
            f"delta_max_deg must be in (0, 90] (got {delta_max_deg!r})"
        )
    if not math.isfinite(mach) or mach < 0.0:
        raise LocalPlantError(f"mach must be finite and ≥ 0 (got {mach!r})")
    if not math.isfinite(altitude_m):
        raise LocalPlantError(f"altitude_m must be finite (got {altitude_m!r})")

    # Everything below (airframe build, pitch state-space, roll channel) may
    # raise a domain/geometry ValueError — including the Session-2 AeroDomainError
    # from interp_coeff_row_at_mach when the flight condition is outside the
    # tabulated aero envelope. Normalise them ALL to the by-name LocalPlantError
    # (Rule #13) so the factory presents ONE exception contract regardless of
    # interp mode or include_roll. The explicit up-front domain guard makes the
    # legacy nearest bridge reject out-of-domain Mach too (the legacy
    # _build_airframe_at_point would otherwise snap it to an edge row silently).
    try:
        _assert_mach_in_aero_domain(preset_id, mach)

        if aero_interp == "nearest":
            af = cd._build_airframe_at_point(preset_id, mach, altitude_m)
        else:
            af = _build_airframe_monotone(preset_id, mach, altitude_m)

        # Resolve the servo lag exactly as the margin path does (single source).
        resolved_tau = tau_servo_s
        if resolved_tau is None:
            limits = cd._resolve_pid_physical_limits(preset_id)
            if limits is not None:
                resolved_tau = limits.get("tau_servo_s")

        # Pitch state-space — the SAME primitive the margin solver consumes.
        A_p, B_p, C_p = cd._pitch_plant(af, resolved_tau)

        b_col = [row[0] for row in B_p.tolist()]
        rate_tf = _ss_to_tf_siso(A_p, b_col, C_p[1].tolist(), "q")      # q/M
        att_tf = _ss_to_tf_siso(A_p, b_col, C_p[0].tolist(), "theta")   # θ/M
        accel_tf = _ss_to_tf_siso(A_p, b_col, C_p[3].tolist(), "a_z")   # a_z/M

        # Local pitch control authority (§7.2 — M_avail = q̄·S·d·|Cmδ|·δ_max).
        pitch_moment_avail = (
            af.q_bar_pa * af.s_ref_m2 * af.d_ref_m
            * abs(af.cm_delta_per_rad) * math.radians(delta_max_deg)
        )

        # Roll channel (from derivatives or off — §6).
        if include_roll:
            yaml_path = cd._catalog_yaml_path(preset_id)
            block = pr._read_aero_block(yaml_path) or {}
            roll = _build_roll_channel(
                af, block, yaml_path.parent, mach, delta_max_deg)
        else:
            roll = RollChannel(
                verdict="absent_table", ixx_kgm2=af.ixx_kgm2, clp_per_rad=0.0,
                cll_delta_per_rad=None, lp_per_s=0.0, l_delta_per_s2_per_rad=0.0,
                moment_avail_nm=0.0, rate_over_moment=None,
                attitude_over_moment=None,
            )
    except LocalPlantError:
        raise
    except ValueError as exc:
        raise LocalPlantError(str(exc)) from exc

    return LocalLinearPlant(
        preset_id=preset_id, mach=float(mach), altitude_m=float(altitude_m),
        aero_interp=aero_interp,
        tau_servo_s=(float(resolved_tau) if resolved_tau is not None else None),
        delta_max_deg=float(delta_max_deg),
        q_bar_pa=af.q_bar_pa, velocity_mps=af.velocity_mps,
        m_alpha=af.m_alpha, m_q=af.m_q, m_delta=af.m_delta,
        z_alpha=af.z_alpha, z_delta=af.z_delta, l_alpha=af.l_alpha,
        omega_af_rad_s=af.omega_af_rad_s,
        classification=af.classification, response_type=af.response_type,
        pitch_moment_avail_nm=pitch_moment_avail,
        pitch_a=tuple(tuple(float(v) for v in row) for row in A_p.tolist()),
        pitch_b=tuple(tuple(float(v) for v in row) for row in B_p.tolist()),
        pitch_c=tuple(tuple(float(v) for v in row) for row in C_p.tolist()),
        rate_over_moment=rate_tf, attitude_over_moment=att_tf,
        accel_over_moment=accel_tf, roll=roll,
    )


def airframe_short_period_tau_s(
    preset_id: str, mach: float, altitude_m: float, *, aero_interp: str = "monotone"
) -> Optional[float]:
    """Design-time airframe short-period time constant ``τ = 1/ω_AF`` [s].

    The fast airframe mode the RK4 integration-step guard folds in alongside the
    servo + LOS-filter lags (§11.5 — ``collect_integration_step_warnings``). This
    is the DESIGN-TIME estimate at an explicit flight condition (the run path
    already folds the ACTUAL max-Q ω_af via the C++ Simulator getter — closed in
    J-R7.72.1). Returns ``None`` when ω_AF is 0 (no restoring moment ⇒ no fast
    airframe mode to resolve)."""
    plant = build_local_plant(
        preset_id, mach, altitude_m, aero_interp=aero_interp, include_roll=False
    )
    if plant.omega_af_rad_s <= 0.0:
        return None
    return 1.0 / plant.omega_af_rad_s
