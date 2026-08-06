"""Auto-tuning patch generator (DESIGN_VISION §10.2.5).

Closes the loop opened by `diagnostic.py` — turns each failure's
`SuggestedAction` records into a concrete patch against a baseline GNC /
aero / mass / propulsion configuration.

The patch is **proposed**, not applied. The UI surfaces it as a JSON blob
that the engineer reviews, copies, downloads, or pastes into the rocket
library YAML.

Three knobs the operator gets:
    1. `safety_factor ∈ [0, 1]` — multiplied with every `direction × step`
       to dampen aggressive bumps. 1.0 applies the full nominal step.
    2. `min_confidence` — drop suggested actions below this threshold.
    3. `param_blocklist` — params the engineer never wants touched.
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

from m13_py.mdb import PARAMETERS


# ── Anchor / baseline parameter table ─────────────────────────────────────
# Each entry: nominal value + the relative "step size" used by the patch
# generator. A step of 0.10 means each unit of `direction` from a failure
# moves the parameter by 10 % of the baseline.
@dataclass
class ParamSpec:
    value: float
    step: float          # fractional step per unit of direction (e.g. 0.10 → ±10 %)
    label: str
    unit: str
    category: str        # gnc / aero / mass / propulsion / structure
    min_value: float = 0.0
    max_value: float = float("inf")


def _scheduler_param_spec(
    parameter_id: str,
    *,
    step: float,
    label: str,
) -> ParamSpec:
    """Build scheduler tuning metadata from the generated MDB authority."""
    meta = PARAMETERS[parameter_id]
    if meta.default is None or meta.range is None or meta.unit != "Hz":
        raise RuntimeError(f"incomplete MDB scheduler contract: {parameter_id}")
    return ParamSpec(
        value=float(meta.default),
        step=step,
        label=label,
        unit=meta.unit,
        category="gnc",
        min_value=float(meta.range[0]),
        max_value=float(meta.range[1]),
    )


BASELINE: Dict[str, ParamSpec] = {
    # ── GNC ─────────────────────────────────────────────────────────────
    "gnc.pitch_rate_kp": ParamSpec(
        value=4.5, step=0.08,
        label="Pitch-rate Kp", unit="rad·s⁻¹/rad", category="gnc",
        min_value=0.5, max_value=20.0,
    ),
    "gnc.pitch_rate_kd": ParamSpec(
        value=0.85, step=0.12,
        label="Pitch-rate Kd", unit="rad·s⁻¹/(rad·s⁻¹)", category="gnc",
        min_value=0.05, max_value=4.0,
    ),
    "gnc.yaw_rate_kp": ParamSpec(
        value=4.0, step=0.08,
        label="Yaw-rate Kp", unit="rad·s⁻¹/rad", category="gnc",
        min_value=0.5, max_value=20.0,
    ),
    "gnc.gain_schedule_mach1_scale": ParamSpec(
        value=1.0, step=0.06,
        label="Gain-schedule scale @ M1", unit="—", category="gnc",
        min_value=0.5, max_value=2.0,
    ),
    # R9.0.1 — Feedforward wind compensation strength. Consumed by the
    # inner attitude loop: when enabled (> 0), the autopilot anticipates
    # lateral accelerations from the wind estimate rather than purely
    # reacting to body-rate errors after the gust has already pushed.
    "gnc.feedforward_wind_compensation": ParamSpec(
        value=0.0, step=0.20,
        label="Feedforward wind compensation", unit="—", category="gnc",
        min_value=0.0, max_value=1.0,
    ),
    # ── Mass ────────────────────────────────────────────────────────────
    "mass.dry_mass_kg": ParamSpec(
        value=18.0, step=0.04,
        label="Dry mass", unit="kg", category="mass",
        min_value=2.0, max_value=2000.0,
    ),
    "mass.propellant_kg": ParamSpec(
        value=24.0, step=0.06,
        label="Propellant mass", unit="kg", category="mass",
        min_value=0.5, max_value=2000.0,
    ),
    # ── Aero ────────────────────────────────────────────────────────────
    "aero.drag_coeff_mach1_to_1p5": ParamSpec(
        value=0.55, step=0.10,
        label="Drag coefficient (M1.0–M1.5)", unit="—", category="aero",
        min_value=0.10, max_value=1.50,
    ),
    "aero.drag_coeff_subsonic": ParamSpec(
        value=0.42, step=0.08,
        label="Drag coefficient (subsonic)", unit="—", category="aero",
        min_value=0.10, max_value=1.20,
    ),
    # R9.0.1 — Cross-wind aerodynamic compensation gain. Consumed by the
    # outer aero allocation when the airframe detects lateral airflow;
    # higher value rejects gusts faster but stiffens the lateral response.
    "aero.cross_wind_gain": ParamSpec(
        value=0.50, step=0.10,
        label="Cross-wind aero gain", unit="—", category="aero",
        min_value=0.0, max_value=2.0,
    ),
    # ── Sensor ──────────────────────────────────────────────────────────
    # R9.0.2 — IMU cross-validation threshold (σ multiplier). The
    # triple-IMU voter uses this to decide when to exclude an axis from
    # the mid-value selection. Lower = stricter exclusion = earlier
    # detection of a drifting IMU, but also more risk of rejecting a
    # transiently noisy but healthy channel.
    "sensor.imu_cross_validation_threshold": ParamSpec(
        value=3.0, step=0.15,
        label="IMU cross-validation σ", unit="σ", category="sensor",
        min_value=1.0, max_value=6.0,
    ),
    # ── Actuator ────────────────────────────────────────────────────────
    "gnc.control_authority_limit": ParamSpec(
        value=1.0, step=0.10,
        label="Control authority limit", unit="—", category="gnc",
        min_value=0.3, max_value=1.0,
    ),
    "allocation.bias": ParamSpec(
        value=0.0, step=0.05,
        label="Fin allocation bias", unit="deg", category="gnc",
        min_value=-5.0, max_value=5.0,
    ),
    # ── Scheduler ──────────────────────────────────────────────────────
    # J-PIPELINE.E2E.13.2 — scheduler-rate surface. nav/control are
    # engineering-fixed (min=max) because changing them requires IMU ODR /
    # seqlock-budget review; guidance/telemetry/health are operational
    # expert knobs, and guidance_rate_hz now drives guidance_step.
    "scheduler.nav_rate_hz": _scheduler_param_spec(
        "scheduler.nav_rate_hz",
        step=0.0,
        label="Navigation loop rate",
    ),
    "scheduler.control_rate_hz": _scheduler_param_spec(
        "scheduler.control_rate_hz",
        step=0.0,
        label="Control loop rate",
    ),
    "scheduler.guidance_rate_hz": _scheduler_param_spec(
        "scheduler.guidance_rate_hz",
        step=0.10,
        label="Guidance loop rate",
    ),
    "scheduler.telemetry_rate_hz": _scheduler_param_spec(
        "scheduler.telemetry_rate_hz",
        step=0.20,
        label="Flight telemetry task rate",
    ),
    "scheduler.health_rate_hz": _scheduler_param_spec(
        "scheduler.health_rate_hz",
        step=0.20,
        label="Health monitor task rate",
    ),
    # ── Propulsion ──────────────────────────────────────────────────────
    "propulsion.thrust_curve_scale": ParamSpec(
        value=1.0, step=0.08,
        label="Thrust-curve scale", unit="—", category="propulsion",
        min_value=0.5, max_value=2.0,
    ),
    "propulsion.burn_time_s": ParamSpec(
        value=4.5, step=0.06,
        label="Nominal burn time", unit="s", category="propulsion",
        min_value=0.5, max_value=120.0,
    ),
    # J-R9.0.5 — Air-breathing inlet capture-area safety margin. The
    # ramjet / scramjet inlet sizing reference (Heiser & Pratt §3.5)
    # recommends a 10-20% margin between the YAML-declared capture area
    # and the minimum capture-area Mach-3.5-design requires; the
    # `_rule_air_breathing_unstart` rule recommends increasing this when
    # the engine unstarts mid-cruise.  Values < 0.05 are aggressive
    # (paper-thin shock-train hold); values > 0.40 over-size the inlet
    # and drag the air-breathing cycle off its design point.
    "propulsion.inlet_capture_margin": ParamSpec(
        value=0.15, step=0.05,
        label="Inlet capture-area margin", unit="—", category="propulsion",
        min_value=0.05, max_value=0.40,
    ),
    # J-R9.0.5 — GNC envelope-warning threshold.  When the running
    # envelope-score from `OperatingEnvelopeChecker` (R10.0.5) crosses
    # this threshold, the GNC begins backing off throttle to give the
    # inlet shock train recovery margin.  Lower values fire the warning
    # earlier (safer, but reduces achievable range/apogee).
    "gnc.envelope_warning_threshold": ParamSpec(
        value=0.85, step=0.05,
        label="Envelope warning threshold", unit="—", category="gnc",
        min_value=0.50, max_value=0.99,
    ),
    # ── Structure ───────────────────────────────────────────────────────
    "structure.tvc_throttle_max": ParamSpec(
        value=1.0, step=0.05,
        label="TVC throttle ceiling", unit="—", category="structure",
        min_value=0.4, max_value=1.0,
    ),
    # ── Seeker ──────────────────────────────────────────────────────────
    # J-R11.8.4 — CentroidExtractor sensitivity threshold expressed as
    # the σ multiplier above the local background mean. Lowering this
    # tightens the gate so the extractor stops chasing low-SNR features
    # that drop in and out of frame (the lock-instability remediation).
    # Raising it makes the extractor more permissive — useful for very
    # dim targets, but increases lock-loss risk.
    "seeker.centroid_threshold": ParamSpec(
        value=3.0, step=0.10,
        label="Centroid extractor σ threshold", unit="σ", category="gnc",
        min_value=1.0, max_value=8.0,
    ),
    # J-R11.8.4 — Automatic gain control response rate. Higher rate =
    # faster adaptation to illumination transients (sun-glint, target
    # flare), at the cost of more chasing of scintillation noise.
    # Surfaced as a secondary remedy for `seeker_lock_instability`.
    "seeker.agc_response_rate_hz": ParamSpec(
        value=5.0, step=0.20,
        label="AGC response rate", unit="Hz", category="gnc",
        min_value=0.5, max_value=50.0,
    ),
    # J-R11.8.4 — SNR threshold (dB) below which the seeker switches to
    # scene-matching (DSMAC) fallback. Raising this engages the fallback
    # earlier when background clutter rises (the
    # `background_clutter_overwhelm` remediation).
    "seeker.dsmac_fallback_snr_threshold_db": ParamSpec(
        value=6.0, step=0.15,
        label="DSMAC fallback SNR threshold", unit="dB", category="gnc",
        min_value=0.0, max_value=20.0,
    ),
    # J-R9.0-NEW-14 — DSMAC search-window size in pixels. The
    # SeekerSpec default is 32 px (seeker_model.hpp:134). Widening the
    # window lets the scene-matcher absorb more INS drift before the
    # verdict cascade declares NoFix — surfaced by
    # `_rule_dsmac_fix_quality` (direction = +1) when sustained
    # low-correlation frames imply the drift between INS-predicted
    # template position and actual match peak exceeds the current
    # window. A 0.25 step is ~25 % per direction unit
    # (32 → 40 → 50 → 62 ...) so a couple of bumps cover the typical
    # cruise-INS drift range (10-30 m at 100 m/s cruise over 60 s).
    # Bounds reflect the practical range from a tight bench-test
    # window (8 px) up to the SeekerSpec hard cap (128 px above
    # which the false-match rate explodes).
    "seeker.dsmac_search_window_px": ParamSpec(
        value=32.0, step=0.25,
        label="DSMAC search window", unit="px", category="seeker",
        min_value=8.0, max_value=128.0,
    ),
    # J-R9.0-NEW-14 — DSMAC minimum acceptable correlation peak. The
    # SeekerSpec default is 0.6 (seeker_model.hpp:143); anything below
    # this floor is rejected and the missile dead-reckons on INS
    # alone. `_rule_dsmac_fix_quality` lowers the value (direction
    # = −1) when the alternative is INS dead-reckoning — a weak fix
    # is better than no fix when INS drift is the dominant error
    # term. A 0.10 step is ±10 % per direction unit (0.60 → 0.54 /
    # 0.66). Bounds clamp the floor between a permissive
    # cruise-survival mode (0.30 — accept very weak matches when
    # nothing else is available) and a strict approach-phase mode
    # (0.95 — accept only near-perfect matches for terminal accuracy).
    "seeker.dsmac_min_correlation": ParamSpec(
        value=0.6, step=0.10,
        label="DSMAC min correlation", unit="—", category="seeker",
        min_value=0.30, max_value=0.95,
    ),
    # ── Gimbal ─────────────────────────────────────────────────────────
    # J-R9.0-NEW — Maximum slew rate (mechanical envelope) of the
    # seeker's two-axis gimbal in deg/s. Surfaced by `_rule_gimbal_stall`
    # when sustained slew-rate saturation correlates with seeker lock
    # loss; raising it widens the angular-velocity envelope so the
    # gimbal can track faster target maneuvers before saturating. A
    # 0.20 step is ~20 % per direction unit, matching the
    # rule.detail's "typical step +20 %" remediation. Bounds reflect
    # the practical range from a slow homing seeker (20 deg/s) up to a
    # high-performance gyro-stabilised head (~720 deg/s ≈ 2 rev/s).
    "gimbal.max_slew_rate_deg_s": ParamSpec(
        value=120.0, step=0.20,
        label="Gimbal max slew rate", unit="deg/s", category="seeker",
        min_value=20.0, max_value=720.0,
    ),
    # J-R9.0-NEW — Damping ratio ζ of the gimbal's mass-spring-damper
    # tracking loop (Garnell §12.2). Under-damped (ζ < 0.4) chatters on
    # the target; over-damped (ζ > 0.7) lags during step responses and
    # is the more common failure mode behind a saturation-then-lock-loss
    # signature. The `_rule_gimbal_stall` action lowers the value
    # (direction = −1) by ~20 % per unit to speed the step response.
    "gimbal.damping_ratio": ParamSpec(
        value=0.4, step=0.20,
        label="Gimbal damping ratio", unit="—", category="seeker",
        min_value=0.05, max_value=1.5,
    ),
    # ── Thermal protection (TPS / ablation) ─────────────────────────────
    # J-R9.0-NEW-15 — Thickness of the ablative thermal protection
    # system in mm. Surfaced by `_rule_thermal_overload` (direction =
    # +1) whenever the ablation report shows critical or burn-through
    # remaining-fraction; the rocket needs more material between the
    # stagnation point and the underlying structure. The baseline 12 mm
    # matches a typical reentry-vehicle nose-tip (NASA SP-8014). A 0.20
    # step is +20 % per direction unit (12 → 14.4 → 17.3 → 20.7 ...)
    # so a couple of bumps cover the realistic design range; the upper
    # bound (50 mm) matches the schemas.py Field constraint on
    # ``tps_thickness_mm``, beyond which the mass / volume penalty
    # dominates the heat-shield trade.
    "thermal.tps_thickness_mm": ParamSpec(
        value=12.0, step=0.20,
        label="TPS thickness", unit="mm", category="structure",
        min_value=1.0, max_value=50.0,
    ),
    # J-R9.0-NEW-15 — Integer index into ``diagnostic._TPS_MATERIAL_LADDER``
    # (0=cork, 1=silica-phenolic, 2=pica, 3=carbon-carbon). The rule
    # emits direction = +1 to promote the material one step up the
    # strength ladder whenever the current choice is anything other
    # than the strongest entry (carbon-carbon). Step = 1.0 so a single
    # direction unit corresponds to one ladder rung, which matches the
    # discrete material-selection semantics; clamping to [0, 3] keeps
    # the patch generator from running off the end of the ladder.
    "thermal.material_choice": ParamSpec(
        value=1.0, step=1.0,
        label="TPS material strength index", unit="—", category="structure",
        min_value=0.0, max_value=3.0,
    ),
    # J-R9.0-NEW-15 — Peak Mach the trajectory profiler is allowed to
    # reach during cruise. Surfaced by `_rule_thermal_overload` only
    # when the rocket is already on carbon-carbon (no further material
    # upgrade available); direction = −1 reduces the ceiling so the
    # stagnation-point heat-flux integral over the flight drops. The
    # baseline 8.0 covers a generic hypersonic vehicle (X-51 cruise was
    # M5; X-43 demonstrated up to M9.6); the bounds clamp between a
    # transonic-only ceiling (M2) and a hard hypersonic upper bound
    # (M20 — above which any chemical-propellant ascent profile is
    # outside today's flight-test envelope).
    "aero.peak_mach_limit": ParamSpec(
        value=8.0, step=0.10,
        label="Peak Mach limit", unit="Mach", category="aero",
        min_value=2.0, max_value=20.0,
    ),
    # ── Structure (vibration) ─────────────────────────────────────────────
    # J-R9.0-NEW-17 — Airframe stiffness multiplier. Surfaced by
    # ``_rule_vibration_overload`` (direction = +1) when the boost-phase
    # body-rate RMS is elevated under high dynamic pressure. Raising the
    # factor represents stiffening the airframe (thicker skin, stiffer
    # joints, shorter inter-frame spacing) so the first bending-mode
    # frequency rises above the aero excitation band. The baseline 1.0
    # is "as-designed"; the range [0.5, 3.0] covers realistic structural
    # modifications before a full redesign is required.
    "structure.stiffness_factor": ParamSpec(
        value=1.0, step=0.15,
        label="Airframe stiffness factor", unit="—", category="structure",
        min_value=0.5, max_value=3.0,
    ),
    # J-R9.0-NEW-17 — Fin cant angle in degrees. A non-zero cant
    # induces a steady roll rate (spin-stabilisation) but the resulting
    # angular momentum couples into pitch/yaw vibration via cross-axis
    # inertia. ``_rule_vibration_overload`` lowers the value (direction
    # = −1) to reduce the roll-rate excitation source. Baseline 0.0
    # (no cant); range [−5.0, 5.0] covers typical tactical missiles
    # (AIM-9 uses ~1.5° cant, larger rockets up to ~3°).
    "aero.fin_cant_angle_deg": ParamSpec(
        value=0.0, step=0.50,
        label="Fin cant angle", unit="deg", category="aero",
        min_value=-5.0, max_value=5.0,
    ),
    # ── Launch conditions ─────────────────────────────────────────────────
    # J-R9.0-NEW-16 — Pre-launch condition thresholds consumed by
    # ``_rule_launch_conditions``.  Wind and carrier parameters are the
    # knobs the operator adjusts after a launch-condition failure; the
    # pitch angle is the nominal launch elevation so the patch generator
    # can propose a concrete adjustment when the angle falls outside the
    # safe band.
    "launch.max_wind_speed_mps": ParamSpec(
        value=15.0, step=0.20,
        label="Max launch wind", unit="m/s", category="launch",
        min_value=0.0, max_value=50.0,
    ),
    "launch.pitch_deg": ParamSpec(
        value=90.0, step=0.10,
        label="Launch pitch angle", unit="deg", category="launch",
        min_value=-30.0, max_value=120.0,
    ),
    "launch.carrier_speed_mps": ParamSpec(
        value=200.0, step=0.10,
        label="Carrier airspeed", unit="m/s", category="launch",
        min_value=50.0, max_value=500.0,
    ),
    "launch.carrier_altitude_m": ParamSpec(
        value=3000.0, step=0.20,
        label="Carrier altitude", unit="m", category="launch",
        min_value=100.0, max_value=15000.0,
    ),
    # ── Comms ──────────────────────────────────────────────────────────
    # J-R9.0-NEW-18 — Telemetry transmission rate in Hz. Surfaced by
    # ``_rule_comms_dropout`` (direction = +1) when frozen frames
    # indicate the ground station is replaying stale packets; raising
    # the rate gives more redundancy per second so brief link
    # interruptions produce fewer frozen frames.
    "comms.telemetry_rate_hz": ParamSpec(
        value=50.0, step=0.20,
        label="Telemetry TX rate", unit="Hz", category="comms",
        min_value=1.0, max_value=200.0,
    ),
    # J-R9.0-NEW-18 — Dropout detection threshold in frames. The GCS
    # uses this count to decide when to flag a link as "lost" and
    # trigger store-and-forward behaviour.
    # Lowering the threshold makes the system react faster to dropouts.
    "comms.dropout_threshold_frames": ParamSpec(
        value=5.0, step=0.40,
        label="Dropout threshold", unit="frames", category="comms",
        min_value=2.0, max_value=50.0,
    ),
}


# ── J-GS.2.8 — Typed knob metadata registry (additive sibling of BASELINE) ──
# BASELINE above is the authoritative ParamSpec store the patch generator
# (`generate_patch`) reads from. TUNING_KNOBS is a separate, dict-of-dicts
# metadata view that exposes the SAME knobs in a shape suitable for the
# diagnostic / retry / tooling layer (it carries an explicit ``"type"`` tag
# and a JSON-friendly ``"default"`` so list-shaped knobs — which do NOT fit
# the ParamSpec scalar shape — can live alongside the scalar ones).
#
# Backward compat (Rule #24): every BASELINE entry is mirrored here verbatim
# with ``"type": "float"`` so existing knobs are visible from both surfaces.
# The patch generator is UNCHANGED — it still reads BASELINE.
def _baseline_to_knob_dict(spec: "ParamSpec") -> Dict[str, Any]:
    """Render a scalar ParamSpec as a TUNING_KNOBS-style dict (Rule #23)."""
    return {
        "type": "float",
        "default": spec.value,
        "min": spec.min_value,
        "max": spec.max_value,
        "step": spec.step,
        "label": spec.label,
        "unit": spec.unit,
        "category": spec.category,
    }


TUNING_KNOBS: Dict[str, Dict[str, Any]] = {
    key: _baseline_to_knob_dict(spec) for key, spec in BASELINE.items()
}

# J-GS.2.8 — Per-anchor multiplicative scale for the gain schedule. Array
# indexed row-major (i_mach × N_alt + i_alt), MATCHING the row-major
# convention of ``GainScheduleData.anchors`` (controls_design.py:798) +
# ``gain_table.hpp::GainTableHeader``. When ``None`` (default) the scheduler
# uses the as-designed gains — pass-through, zero overhead. When set, length
# MUST equal ``mach_count × altitude_count`` of the active schedule; the
# length check runs at apply-time inside ``apply_per_cell_scale`` because the
# schedule shape is only known once the rocket is loaded.
TUNING_KNOBS["gnc.gain_schedule_per_cell_scale"] = {
    "type": "list[float]",
    "default": None,
    "description": (
        "Per-anchor multiplicative scale for the gain schedule. "
        "Array indexed row-major (i_mach × N_alt + i_alt). "
        "Set to None or omit to use the as-designed gains. "
        "When set, length must match the active gain_table's "
        "anchor_count (mach_count × altitude_count)."
    ),
    "category": "gnc",
}


def apply_per_cell_scale(schedule_data: Any, scale_array: Optional[List[float]]) -> Any:
    """J-GS.2.8 — Multiply each anchor's gain matrix by its per-cell scale.

    Parameters
    ----------
    schedule_data:
        A frozen-dataclass schedule (``controls_design.GainScheduleData``)
        carrying ``mach_count``, ``altitude_count`` and an ``anchors`` list
        whose entries each expose a ``K`` field (3×6 row-major LQR gain).
        Duck-typed so the helper can also accept three-loop / H∞ shapes if
        they ever grow a ``K`` field — failed anchors that carry ``K is None``
        (Rule #38 honest design-error reporting) are passed through unchanged
        rather than being silently zeroed.
    scale_array:
        ``None`` ⇒ pass-through; the SAME instance is returned (Rule #20 —
        identity-preserving when no work is requested).
        A list of floats of length ``mach_count × altitude_count`` ⇒ each
        anchor's ``K`` is element-wise multiplied by the corresponding
        scale.

    Returns
    -------
    A NEW ``GainScheduleData`` with the scaled anchors, or the input
    instance unchanged when ``scale_array is None``.

    Raises
    ------
    ValueError
        - Length mismatch between ``scale_array`` and ``mach_count ×
          altitude_count`` (Rule #13 fail-loud — never silently truncate).
        - Any non-finite (NaN / ±Inf) entry in ``scale_array`` (Rule #12
          adversarial — the gains it scales feed an LQR/3-loop hot path).
    """
    if scale_array is None:
        return schedule_data  # pass-through identity (Rule #20)
    if not isinstance(scale_array, list):
        raise ValueError(
            f"per_cell_scale must be a list (got {type(scale_array).__name__})"
        )
    expected = int(schedule_data.mach_count) * int(schedule_data.altitude_count)
    if len(scale_array) != expected:
        raise ValueError(
            f"per_cell_scale length {len(scale_array)} != expected {expected} "
            f"(mach_count={schedule_data.mach_count} × "
            f"altitude_count={schedule_data.altitude_count})"
        )
    new_anchors: List[Any] = []
    for i, anchor in enumerate(schedule_data.anchors):
        s_raw = scale_array[i]
        try:
            s = float(s_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"per_cell_scale[{i}] is not a number: {s_raw!r}"
            ) from exc
        if not math.isfinite(s):
            raise ValueError(f"per_cell_scale[{i}] is not finite: {s}")
        # Honest pass-through for design-failed anchors (Rule #38) — their
        # K is None because the pole-placement or DARE solve diverged at
        # that (Mach, altitude) cell; scaling None×s is meaningless, so the
        # anchor flows through unchanged with its design_error preserved.
        if anchor.K is None:
            new_anchors.append(anchor)
            continue
        scaled_K = [[float(v) * s for v in row] for row in anchor.K]
        new_anchors.append(dataclasses.replace(anchor, K=scaled_K))
    return dataclasses.replace(schedule_data, anchors=new_anchors)


# ── Patch shape ───────────────────────────────────────────────────────────
@dataclass
class PatchEntry:
    param_key: str
    label: str
    unit: str
    category: str
    before: float
    after: float
    delta: float
    delta_pct: float
    confidence: float
    rationale: str
    source_failures: List[str] = field(default_factory=list)


@dataclass
class TuningPatch:
    safety_factor: float
    min_confidence: float
    entries: List[PatchEntry]
    skipped: List[Dict[str, Any]]      # action keys we couldn't apply (unknown param / blocked / clamped)
    summary: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "safetyFactor": self.safety_factor,
            "minConfidence": self.min_confidence,
            "summary": self.summary,
            "entries": [
                {
                    "paramKey": e.param_key,
                    "label": e.label,
                    "unit": e.unit,
                    "category": e.category,
                    "before": e.before,
                    "after": e.after,
                    "delta": e.delta,
                    "deltaPct": e.delta_pct,
                    "confidence": e.confidence,
                    "rationale": e.rationale,
                    "sourceFailures": e.source_failures,
                }
                for e in self.entries
            ],
            "skipped": self.skipped,
        }


# ── Public API ────────────────────────────────────────────────────────────
def generate_patch(
    diagnostic_report: Dict[str, Any],
    *,
    safety_factor: float = 0.5,
    min_confidence: float = 0.5,
    param_blocklist: Optional[Iterable[str]] = None,
) -> TuningPatch:
    """Build a parameter patch from a `DiagnosticReport.to_dict()` payload.

    Suggested actions from multiple failures targeting the same parameter
    are accumulated (with a soft saturation so the combined step never
    exceeds 2× the per-action step).
    """
    safety_factor = max(0.0, min(1.0, safety_factor))
    min_confidence = max(0.0, min(1.0, min_confidence))
    blocked: Set[str] = set(param_blocklist or ())

    # Aggregate signed direction × confidence across failures.
    accum: Dict[str, Dict[str, Any]] = {}
    skipped: List[Dict[str, Any]] = []

    for fail in diagnostic_report.get("failures", []):
        for action in fail.get("suggestedActions", []):
            key = action.get("paramKey")
            if not key:
                continue
            conf = float(action.get("confidence", 0.0))
            if conf < min_confidence:
                skipped.append({"paramKey": key, "reason": "below min_confidence", "confidence": conf})
                continue
            if key in blocked:
                skipped.append({"paramKey": key, "reason": "in blocklist"})
                continue
            spec = BASELINE.get(key)
            if spec is None:
                skipped.append({"paramKey": key, "reason": "unknown param"})
                continue

            entry = accum.setdefault(key, {
                "spec": spec,
                "direction_sum": 0.0,
                "weight_sum": 0.0,
                "rationales": [],
                "confidences": [],
                "source_failures": [],
            })
            direction = float(action.get("direction", 0.0))
            entry["direction_sum"] += direction * conf
            entry["weight_sum"] += conf
            rationale = action.get("rationale") or ""
            if rationale:
                entry["rationales"].append(rationale)
            entry["confidences"].append(conf)
            if fail.get("code") and fail["code"] not in entry["source_failures"]:
                entry["source_failures"].append(fail["code"])

    entries: List[PatchEntry] = []
    for key, agg in accum.items():
        spec: ParamSpec = agg["spec"]
        weight = agg["weight_sum"]
        if weight == 0:
            continue
        # Confidence-weighted average direction. Saturate to ±2× step so
        # several rules can't hammer a single parameter past sanity.
        direction = max(-2.0, min(2.0, agg["direction_sum"] / weight))
        delta_frac = direction * spec.step * safety_factor
        before = spec.value
        after = before * (1.0 + delta_frac)
        # Clamp to spec bounds.
        clamped = False
        if after < spec.min_value:
            after = spec.min_value
            clamped = True
        elif after > spec.max_value:
            after = spec.max_value
            clamped = True
        delta = after - before
        delta_pct = (delta / abs(before)) * 100 if before != 0 else 0.0
        # Aggregate confidence: max of contributing (avoids dilution).
        final_conf = max(agg["confidences"])
        rationale = " · ".join(agg["rationales"][:2])  # keep tooltip short
        if clamped:
            rationale += " (clamped to spec bounds)"
        entries.append(
            PatchEntry(
                param_key=key,
                label=spec.label,
                unit=spec.unit,
                category=spec.category,
                before=before,
                after=after,
                delta=delta,
                delta_pct=delta_pct,
                confidence=final_conf,
                rationale=rationale,
                source_failures=agg["source_failures"],
            )
        )

    # Sort by confidence then delta magnitude — the most defensible bumps land first.
    entries.sort(key=lambda e: (-e.confidence, -abs(e.delta_pct)))

    if not entries:
        summary = "No tuning patch — no failures cleared the confidence threshold."
    else:
        cats = sorted({e.category for e in entries})
        summary = (
            f"Patch suggests {len(entries)} parameter change(s) across "
            f"{', '.join(cats)} — applied with safety factor "
            f"{safety_factor:.2f}."
        )

    return TuningPatch(
        safety_factor=safety_factor,
        min_confidence=min_confidence,
        entries=entries,
        skipped=skipped,
        summary=summary,
    )


# ── Verification: predict the patch's effect ──────────────────────────────
# Sensitivity coefficients between (parameter, telemetry KPI). Sign convention:
#
#   `+` : the metric *grows* when the parameter grows (e.g. raising the
#         thrust-curve scale lifts the apogee).
#   `-` : the metric *shrinks* when the parameter grows.
#
# Magnitudes are fractions: 0.6 ≈ "a 10 % parameter bump moves this KPI by
# about 6 %". They are deliberately conservative — we'd rather under-predict
# improvement than mis-sell the patch. A future iteration can fit these
# from sweep data.
SENSITIVITY: Dict[str, Dict[str, float]] = {
    "gnc.pitch_rate_kp": {"rmsPitchDevDeg": -0.4, "maxPitchDevDeg": -0.3},
    "gnc.pitch_rate_kd": {"rmsPitchDevDeg": -0.7, "maxPitchDevDeg": -0.6},
    "gnc.yaw_rate_kp": {"rmsPitchDevDeg": -0.15},
    "gnc.gain_schedule_mach1_scale": {"rmsPitchDevDeg": -0.4, "maxPitchDevDeg": -0.3},
    "mass.dry_mass_kg": {"maxQpa": -0.4, "maxSpeedMps": -0.25, "peakAltitudeM": -0.2},
    "mass.propellant_kg": {
        "peakAltitudeM": +0.6, "impulseProxy": +0.7, "boostDurationS": +0.4,
    },
    "aero.drag_coeff_mach1_to_1p5": {
        "coastDurationS": -0.6, "peakAltitudeM": -0.35, "maxQpa": +0.2,
    },
    "aero.drag_coeff_subsonic": {"coastDurationS": -0.4, "peakAltitudeM": -0.2},
    "propulsion.thrust_curve_scale": {
        "peakAltitudeM": +0.75, "impulseProxy": +0.85, "maxSpeedMps": +0.5,
    },
    "propulsion.burn_time_s": {
        "boostDurationS": +1.0, "peakAltitudeM": +0.55, "impulseProxy": +0.6,
    },
    # @req SR-TUN-UNSTART-001
    # J-R9.3.x — Air-breathing inlet capture margin.  When applied as a
    # *recovery* response to an `air_breathing_unstart` finding (direction
    # = +1 ⇒ widen the safety margin), the engine no longer drops out
    # mid-cruise, so the achieved apogee / range / max-speed swing back
    # toward expected.  Coefficients are modest because this is a safety
    # knob, not a primary thrust knob — it cannot help a healthy flight,
    # only prevent catastrophic loss in a marginal one.
    "propulsion.inlet_capture_margin": {
        "peakAltitudeM": +0.20,
        "impulseProxy": +0.30,
        "maxSpeedMps": +0.15,
        "boostDurationS": +0.25,
    },
    # J-R9.3.x — GNC envelope-warning threshold.  Direction = −1 (lower
    # the threshold) ⇒ throttle backs off earlier ⇒ unstart prevented.
    # Sign convention: when delta_pct is *negative* (we lower the value)
    # we want the metric to *improve*, so the coefficient is also
    # negative (negative × negative = positive change).
    "gnc.envelope_warning_threshold": {
        "peakAltitudeM": -0.30,
        "impulseProxy": -0.40,
        "boostDurationS": -0.30,
    },
    "structure.tvc_throttle_max": {"maxQpa": -0.4, "maxSpeedMps": -0.2},
    # J-R9.0-NEW-18 — Comms telemetry rate. Higher rate reduces the
    # window of stale data per dropout event. The effect on flight KPIs
    # is indirect: better telemetry enables tighter GNC reaction, but
    # the coefficients are kept small because the causal chain is long.
    "comms.telemetry_rate_hz": {
        "rmsPitchDevDeg": -0.05,
        "maxPitchDevDeg": -0.05,
    },
    # J-R9.0-NEW-18 — Dropout threshold. Lowering the threshold lets
    # the GCS react earlier; KPI impact is marginal (safety knob).
    "comms.dropout_threshold_frames": {
        "rmsPitchDevDeg": -0.03,
    },
}


@dataclass
class MetricPrediction:
    key: str
    real: Optional[float]
    expected: Optional[float]
    gap_before_pct: Optional[float]    # |real - expected| / |expected| × 100
    predicted_after: Optional[float]
    gap_after_pct: Optional[float]
    improvement_pct: Optional[float]   # (gap_before - gap_after) / gap_before × 100


@dataclass
class VerificationReport:
    overall_improvement_pct: float    # weighted across affected metrics
    overall_gap_before_pct: float
    overall_gap_after_pct: float
    metrics: List[MetricPrediction]
    contributing_params: List[str]
    verdict: str
    note: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overallImprovementPct": self.overall_improvement_pct,
            "overallGapBeforePct": self.overall_gap_before_pct,
            "overallGapAfterPct": self.overall_gap_after_pct,
            "verdict": self.verdict,
            "note": self.note,
            "contributingParams": self.contributing_params,
            "metrics": [
                {
                    "key": m.key,
                    "real": m.real,
                    "expected": m.expected,
                    "gapBeforePct": m.gap_before_pct,
                    "predictedAfter": m.predicted_after,
                    "gapAfterPct": m.gap_after_pct,
                    "improvementPct": m.improvement_pct,
                }
                for m in self.metrics
            ],
        }


def predict_improvement(
    diagnostic_report: Dict[str, Any],
    patch: Dict[str, Any],
) -> VerificationReport:
    """Estimate how the supplied patch shifts every metric closer to expected.

    Method
    ------
    1. For each patch entry, fetch its sensitivity row from `SENSITIVITY`.
    2. For every affected metric, accumulate
       `Δ_metric_pct = sensitivity × (entry.delta_pct / 100)`.
    3. Project the new metric value `predicted_after = real × (1 + Δ_metric)`.
    4. Re-evaluate the gap to expected and report per-metric + overall %.

    The model is intentionally linear-superposition. It captures the *direction*
    of improvement reliably and is good enough for an "is-this-patch-worth-
    flying" sanity check; the real verification still happens in HIL/HITL.
    """
    # Aggregate predicted per-metric relative deltas.
    delta_by_metric: Dict[str, float] = {}
    contributing: List[str] = []
    for entry in patch.get("entries", []):
        sens = SENSITIVITY.get(entry["paramKey"], {})
        if not sens:
            continue
        contributing.append(entry["paramKey"])
        rel = entry["deltaPct"] / 100.0
        for metric, coeff in sens.items():
            delta_by_metric[metric] = delta_by_metric.get(metric, 0.0) + coeff * rel

    # Build per-metric prediction rows from the diagnostic deltas.
    diag_metrics = diagnostic_report.get("metrics", [])
    predictions: List[MetricPrediction] = []
    weighted_before = 0.0
    weighted_after = 0.0
    weight_total = 0.0

    for m in diag_metrics:
        key = m["key"]
        real = m.get("real")
        expected = m.get("expected")
        if real is None or expected is None or expected == 0:
            predictions.append(
                MetricPrediction(key, real, expected, None, None, None, None)
            )
            continue
        gap_before = abs(real - expected) / abs(expected) * 100
        rel_delta = delta_by_metric.get(key, 0.0)
        predicted_after = real * (1.0 + rel_delta)
        gap_after = abs(predicted_after - expected) / abs(expected) * 100
        if gap_before == 0:
            improvement = 0.0
        else:
            improvement = (gap_before - gap_after) / gap_before * 100
        predictions.append(
            MetricPrediction(
                key=key,
                real=real,
                expected=expected,
                gap_before_pct=gap_before,
                predicted_after=predicted_after,
                gap_after_pct=gap_after,
                improvement_pct=improvement,
            )
        )
        # Weight: the bigger the original gap, the more it counts.
        w = gap_before
        weighted_before += gap_before * w
        weighted_after += gap_after * w
        weight_total += w

    if weight_total == 0:
        overall_before = 0.0
        overall_after = 0.0
        overall_improvement = 0.0
    else:
        overall_before = weighted_before / weight_total
        overall_after = weighted_after / weight_total
        overall_improvement = (
            (overall_before - overall_after) / overall_before * 100
            if overall_before > 0 else 0.0
        )

    # Verdict bands.
    if not contributing:
        verdict = "no_change"
        note = "Patch contains no parameters with known KPI sensitivities."
    elif overall_improvement > 25:
        verdict = "strong_improvement"
        note = (
            f"Patch is predicted to close the gap to expected by "
            f"{overall_improvement:.1f} % on average."
        )
    elif overall_improvement > 5:
        verdict = "modest_improvement"
        note = (
            f"Patch should help — predicted gap reduction "
            f"{overall_improvement:.1f} %. Verify on the next live run."
        )
    elif overall_improvement >= -5:
        verdict = "neutral"
        note = (
            "Patch is predicted to be roughly neutral. Lower the "
            "min-confidence threshold or raise the safety factor."
        )
    else:
        verdict = "regression_risk"
        note = (
            f"Patch may worsen the gap by {abs(overall_improvement):.1f} %. "
            "Review parameter blocklist and confidence floor."
        )

    return VerificationReport(
        overall_improvement_pct=overall_improvement,
        overall_gap_before_pct=overall_before,
        overall_gap_after_pct=overall_after,
        metrics=predictions,
        contributing_params=contributing,
        verdict=verdict,
        note=note,
    )


# ── Multi-iteration descent ────────────────────────────────────────────────
@dataclass
class IterationStep:
    iteration: int
    diagnostic: Dict[str, Any]
    patch: Dict[str, Any]
    verification: Dict[str, Any]
    cumulative_params: Dict[str, float]      # name → patched value at this step
    overall_gap_before_pct: float            # gap before THIS iteration's patch
    overall_gap_after_pct: float             # gap after THIS iteration's patch

    def to_dict(self) -> Dict[str, Any]:
        return {
            "iteration": self.iteration,
            "diagnostic": self.diagnostic,
            "patch": self.patch,
            "verification": self.verification,
            "cumulativeParams": self.cumulative_params,
            "overallGapBeforePct": self.overall_gap_before_pct,
            "overallGapAfterPct": self.overall_gap_after_pct,
        }


@dataclass
class IterativeReport:
    converged: bool
    iterations: List[IterationStep]
    final_cumulative_params: Dict[str, float]
    initial_gap_pct: float
    final_gap_pct: float
    total_improvement_pct: float
    note: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "converged": self.converged,
            "iterations": [s.to_dict() for s in self.iterations],
            "finalCumulativeParams": self.final_cumulative_params,
            "initialGapPct": self.initial_gap_pct,
            "finalGapPct": self.final_gap_pct,
            "totalImprovementPct": self.total_improvement_pct,
            "note": self.note,
        }


def _project_real(
    metrics: List[Dict[str, Any]],
    patch: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Apply the predicted KPI shifts to the *real* side of the metrics list.

    The patch represents how the real vehicle would respond. Each iteration
    moves real closer to expected by the predicted delta and keeps expected
    fixed; the next iteration then attributes the *remaining* residual to
    a fresh round of failures.
    """
    delta_by_metric: Dict[str, float] = {}
    for entry in patch.get("entries", []):
        sens = SENSITIVITY.get(entry["paramKey"], {})
        rel = entry["deltaPct"] / 100.0
        for metric, coeff in sens.items():
            delta_by_metric[metric] = delta_by_metric.get(metric, 0.0) + coeff * rel
    out: List[Dict[str, Any]] = []
    for m in metrics:
        r = m.get("real")
        if r is None:
            out.append(dict(m))
            continue
        rel = delta_by_metric.get(m["key"], 0.0)
        new_real = r * (1.0 + rel)
        m_new = dict(m)
        m_new["real"] = new_real
        out.append(m_new)
    return out


def _diagnose_from_metrics(
    real_metrics: List[Dict[str, Any]],
    expected_metrics: List[Dict[str, Any]],
    base_failures: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Rebuild a diagnostic-shaped dict from already-computed metric pairs.

    During iterative descent we don't want to re-run analyse() each time —
    we only need fresh deltas + the same root-cause failure list. This is
    intentionally a simplified view: we keep the original failures (so the
    suggested actions stay stable across iterations) and recompute deltas
    for visualisation.
    """
    recomputed: List[Dict[str, Any]] = []
    expected_by_key = {m["key"]: m for m in expected_metrics}
    for m in real_metrics:
        e_entry = expected_by_key.get(m["key"]) or {}
        real = m.get("real")
        expected = e_entry.get("expected")
        delta = None
        delta_pct = None
        if real is not None and expected is not None and expected != 0:
            delta = real - expected
            delta_pct = (delta / abs(expected)) * 100
        recomputed.append({
            "key": m["key"],
            "real": real,
            "expected": expected,
            "delta": delta,
            "deltaPct": delta_pct,
        })
    return {
        "metrics": recomputed,
        "failures": base_failures,
        "phases": [],
        "sampleCountReal": 0,
        "sampleCountExpected": 0,
        "summary": "iteration",
    }


def run_iterative(
    initial_diagnostic: Dict[str, Any],
    *,
    safety_factor: float = 0.4,
    min_confidence: float = 0.5,
    max_iterations: int = 5,
    gap_tolerance_pct: float = 3.0,
    param_blocklist: Optional[Iterable[str]] = None,
) -> IterativeReport:
    """Walk a synthetic descent: each step generates a patch, projects
    `real` closer to `expected` by the predicted delta, and re-evaluates.

    Convergence: stops when the overall weighted gap drops below
    `gap_tolerance_pct` *or* when an iteration produces no patchable
    parameters.

    The descent uses a diminishing safety factor (`safety / sqrt(i)`) so
    accumulated bumps don't overshoot at the iteration cap.
    """
    iterations: List[IterationStep] = []
    cumulative_params: Dict[str, float] = {}
    # Working copy of metrics; the descent shrinks `real` toward `expected`.
    working_metrics = [dict(m) for m in initial_diagnostic.get("metrics", [])]
    base_failures = list(initial_diagnostic.get("failures", []))

    # Weighted gap helper — bigger gaps weigh more so the final headline
    # reflects the metrics that matter most to the operator.
    def _weighted_gap(metrics: List[Dict[str, Any]]) -> float:
        gaps: List[tuple] = []
        for m in metrics:
            r = m.get("real")
            e = m.get("expected")
            if r is None or e is None or e == 0:
                continue
            gap = abs(r - e) / abs(e) * 100
            gaps.append((gap, gap))
        if not gaps:
            return 0.0
        wtot = sum(w for w, _ in gaps)
        return sum(v * w for w, v in gaps) / wtot if wtot else 0.0

    initial_gap = _weighted_gap(working_metrics)

    converged = False
    for i in range(1, max_iterations + 1):
        # Each iteration diagnoses the *current* gap (real has been moved
        # toward expected by every previous patch).
        diag_snapshot = _diagnose_from_metrics(
            working_metrics, working_metrics, base_failures,
        )
        # Diminishing safety factor stops accumulated bumps from
        # overshooting at the iteration cap.
        step_safety = safety_factor / math.sqrt(i)
        patch_obj = generate_patch(
            diag_snapshot,
            safety_factor=step_safety,
            min_confidence=min_confidence,
            param_blocklist=param_blocklist,
        )
        patch_dict = patch_obj.to_dict()
        if not patch_dict["entries"]:
            break

        verification = predict_improvement(diag_snapshot, patch_dict).to_dict()
        gap_before = verification["overallGapBeforePct"]
        gap_after = verification["overallGapAfterPct"]

        # Reject the iteration entirely if it predicts a regression — the
        # rule set is static (directions don't flip on overshoot), so we
        # stop before polluting the cumulative patch.
        if verification["verdict"] == "regression_risk":
            break
        if i > 1 and gap_after >= iterations[-1].overall_gap_after_pct:
            # No progress vs the last accepted step — bail out.
            break

        # Accept the step.
        for e in patch_dict["entries"]:
            cumulative_params[e["paramKey"]] = e["after"]
        working_metrics = _project_real(working_metrics, patch_dict)

        iterations.append(
            IterationStep(
                iteration=i,
                diagnostic=diag_snapshot,
                patch=patch_dict,
                verification=verification,
                cumulative_params=dict(cumulative_params),
                overall_gap_before_pct=gap_before,
                overall_gap_after_pct=gap_after,
            )
        )

        if gap_after < gap_tolerance_pct:
            converged = True
            break

    final_gap = iterations[-1].overall_gap_after_pct if iterations else initial_gap
    # Use the verification's own gap-before for the headline so the
    # before/after numbers stay on the same scale as each iteration's
    # verdict (otherwise the weighted-gap helper inflates the baseline).
    headline_initial_gap = (
        iterations[0].overall_gap_before_pct if iterations else initial_gap
    )
    if headline_initial_gap > 0:
        total_improvement = (headline_initial_gap - final_gap) / headline_initial_gap * 100
    else:
        total_improvement = 0.0
    initial_gap = headline_initial_gap

    if not iterations:
        note = "No patch could be generated for the supplied diagnosis."
    elif converged:
        note = (
            f"Converged after {len(iterations)} iteration(s) — "
            f"gap reduced from {initial_gap:.1f}% to {final_gap:.1f}%."
        )
    else:
        note = (
            f"Stopped at the iteration cap with gap {final_gap:.1f}%. "
            "Raise safety factor or max iterations for more aggressive descent."
        )

    return IterativeReport(
        converged=converged,
        iterations=iterations,
        final_cumulative_params=cumulative_params,
        initial_gap_pct=initial_gap,
        final_gap_pct=final_gap,
        total_improvement_pct=total_improvement,
        note=note,
    )
