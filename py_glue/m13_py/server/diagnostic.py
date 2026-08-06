"""Closed-loop diagnostic engine (DESIGN_VISION §10.2.4 — failure attribution).

Takes the **real flight log** + an **expected (nominal) trajectory** from the
same simulator and produces:

    1. A KPI-by-KPI diff (peak altitude, apogee time, max-Q, …).
    2. A phase-windowed deviation profile (boost / coast / apogee / terminal).
    3. A list of `Failure` records — each one tied to a likely *root cause*
       (propulsion / aero / gnc / mass / wind) with a confidence score and
       cited evidence.
    4. A list of *suggested actions* expressed as `(param_key, scale)`
       tuples that `tuning.py` can turn into a concrete config patch.

Design notes
------------
The classifier is a small expert system, not an ML model. Each rule answers
one question: "given the way reality differs from the prediction, which
subsystem is most likely off?". This keeps the diagnosis auditable and
fast (sub-millisecond on a 5 k-frame log).

Inputs are the dict-shape telemetry frames produced by `gcs._snapshot_to_frame`
or read back from a black-box CSV.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .analysis import FlightAnalysis, analyse
from .events import extract_events, FlightEvent

logger = logging.getLogger(__name__)


# ── Data classes ──────────────────────────────────────────────────────────
@dataclass
class MetricDelta:
    key: str
    real: Optional[float]
    expected: Optional[float]
    delta: Optional[float]
    delta_pct: Optional[float]


@dataclass
class PhaseDelta:
    phase: str
    real_duration_s: float
    expected_duration_s: float
    real_peak_alt: float
    expected_peak_alt: float
    real_peak_speed: float
    expected_peak_speed: float


@dataclass
class SuggestedAction:
    param_key: str
    direction: float  # signed scale: +1.0 → increase by nominal step, -1.0 → decrease
    rationale: str    # one-line human reason
    confidence: float = 1.0


@dataclass
class Failure:
    code: str               # short token, e.g. "underperformance_propulsion"
    title: str              # human-readable
    detail: str             # full sentence with numbers
    severity: str           # "info" | "advice" | "warn"
    root_cause: str         # "propulsion" | "aero" | "gnc" | "mass" | "wind" | "structure"
    confidence: float       # 0..1
    evidence: List[str] = field(default_factory=list)
    suggested_actions: List[SuggestedAction] = field(default_factory=list)
    recurring: bool = False
    recurring_count: int = 0


@dataclass
class DiagnosticReport:
    sample_count_real: int
    sample_count_expected: int
    metrics: List[MetricDelta]
    phases: List[PhaseDelta]
    failures: List[Failure]
    summary: str
    events: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sampleCountReal": self.sample_count_real,
            "sampleCountExpected": self.sample_count_expected,
            "summary": self.summary,
            "metrics": [
                {
                    "key": m.key,
                    "real": m.real,
                    "expected": m.expected,
                    "delta": m.delta,
                    "deltaPct": m.delta_pct,
                }
                for m in self.metrics
            ],
            "phases": [
                {
                    "phase": p.phase,
                    "realDurationS": p.real_duration_s,
                    "expectedDurationS": p.expected_duration_s,
                    "realPeakAlt": p.real_peak_alt,
                    "expectedPeakAlt": p.expected_peak_alt,
                    "realPeakSpeed": p.real_peak_speed,
                    "expectedPeakSpeed": p.expected_peak_speed,
                }
                for p in self.phases
            ],
            "failures": [
                {
                    "code": f.code,
                    "title": f.title,
                    "detail": f.detail,
                    "severity": f.severity,
                    "rootCause": f.root_cause,
                    "confidence": f.confidence,
                    "evidence": f.evidence,
                    "suggestedActions": [
                        {
                            "paramKey": a.param_key,
                            "direction": a.direction,
                            "rationale": a.rationale,
                            "confidence": a.confidence,
                        }
                        for a in f.suggested_actions
                    ],
                    "recurring": f.recurring,
                    "recurringCount": f.recurring_count,
                }
                for f in self.failures
            ],
            "events": self.events,
        }


# ── Helpers ───────────────────────────────────────────────────────────────
def _safe(d: Dict[str, Any], key: str, default: float = 0.0) -> float:
    v = d.get(key)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _phase_window(frames: List[Dict[str, Any]], phase: str) -> List[Dict[str, Any]]:
    return [f for f in frames if f.get("phase") == phase]


def _phase_stats(frames: List[Dict[str, Any]], phase: str) -> Tuple[float, float, float]:
    """(duration, peak_alt, peak_speed) for the given phase, or zeros."""
    sub = _phase_window(frames, phase)
    if not sub:
        return 0.0, 0.0, 0.0
    duration = _safe(sub[-1], "t") - _safe(sub[0], "t")
    peak_alt = max(_safe(f, "alt") for f in sub)
    peak_speed = max(_safe(f, "speed") for f in sub)
    return duration, peak_alt, peak_speed


def _delta_pct(real: float, expected: float) -> Optional[float]:
    if expected is None or expected == 0:
        return None
    return ((real - expected) / abs(expected)) * 100


# ── Failure classification rules ──────────────────────────────────────────
def _rule_underperformance_propulsion(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Significantly low apogee + matching boost duration → propulsion."""
    if expected.peak_altitude_m <= 0:
        return None
    alt_pct = _delta_pct(real.peak_altitude_m, expected.peak_altitude_m) or 0
    boost_pct = (
        _delta_pct(real.boost_duration_s or 0, expected.boost_duration_s or 1) or 0
    )
    if alt_pct >= -8.0:
        return None  # within tolerance

    # If boost duration is roughly equal but apogee fell, the engine probably
    # produced less impulse than expected (thrust curve underfed, propellant
    # mass off, or oxidiser fraction wrong).
    if abs(boost_pct) < 8.0:
        confidence = min(0.95, abs(alt_pct) / 30.0 + 0.4)
        return Failure(
            code="underperformance_propulsion",
            title="Apogee fell short with nominal burn time",
            detail=(
                f"Real peak {real.peak_altitude_m:.0f} m vs expected "
                f"{expected.peak_altitude_m:.0f} m ({alt_pct:+.1f} %). "
                f"Boost duration matched within ±{abs(boost_pct):.1f} %, "
                "so the most likely cause is an underperforming motor "
                "(thrust curve scaling or propellant mass)."
            ),
            severity="warn",
            root_cause="propulsion",
            confidence=confidence,
            evidence=[
                f"peakAltitudeM Δ {alt_pct:+.1f} %",
                f"boostDurationS Δ {boost_pct:+.1f} %",
                f"impulseProxy Δ "
                f"{_delta_pct(real.impulse_proxy, expected.impulse_proxy) or 0:+.1f} %",
            ],
            suggested_actions=[
                SuggestedAction(
                    param_key="propulsion.thrust_curve_scale",
                    direction=+1.0,
                    rationale="Increase the thrust-curve scale to recover the missing impulse.",
                    confidence=confidence,
                ),
                SuggestedAction(
                    param_key="mass.propellant_kg",
                    direction=+0.5,
                    rationale="Verify wet/dry mass — propellant load may be lower than declared.",
                    confidence=confidence * 0.7,
                ),
            ],
        )
    return None


def _rule_underperformance_aero(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Boost matched, apogee fell, and coast was short → aero drag too high."""
    alt_pct = _delta_pct(real.peak_altitude_m, expected.peak_altitude_m) or 0
    boost_pct = (
        _delta_pct(real.boost_duration_s or 0, expected.boost_duration_s or 1) or 0
    )
    coast_pct = (
        _delta_pct(real.coast_duration_s or 0, expected.coast_duration_s or 1) or 0
    )
    if alt_pct >= -5.0 or abs(boost_pct) > 6.0 or coast_pct >= -10.0:
        return None
    confidence = min(0.92, (abs(coast_pct) / 30.0) + 0.4)
    return Failure(
        code="underperformance_aero",
        title="Coast cut short — drag higher than predicted",
        detail=(
            f"Coast lasted {real.coast_duration_s or 0:.1f} s vs "
            f"expected {expected.coast_duration_s or 0:.1f} s "
            f"({coast_pct:+.1f} %). Boost matched within "
            f"{abs(boost_pct):.1f} %, so energy is being shed in the "
            "transonic / supersonic drag bucket."
        ),
        severity="advice",
        root_cause="aero",
        confidence=confidence,
        evidence=[
            f"coastDurationS Δ {coast_pct:+.1f} %",
            f"peakAltitudeM Δ {alt_pct:+.1f} %",
            f"maxQpa Δ {_delta_pct(real.max_q_pa, expected.max_q_pa) or 0:+.1f} %",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="aero.drag_coeff_mach1_to_1p5",
                direction=-1.0,
                rationale="Lower the transonic drag coefficient — its current value over-predicts losses.",
                confidence=confidence,
            ),
        ],
    )


def _rule_pitch_drift_gnc(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """RMS pitch deviation over the boost phase exceeds nominal by > 4° → GNC."""
    excess = real.rms_pitch_dev_deg - expected.rms_pitch_dev_deg
    if excess < 4.0:
        return None
    severity = "warn" if excess > 10.0 else "advice"
    confidence = min(0.95, 0.4 + excess / 25.0)
    return Failure(
        code="pitch_drift_gnc",
        title="Pitch axis under-damped during boost",
        detail=(
            f"Boost-phase RMS |pitch − 90°| was {real.rms_pitch_dev_deg:.1f}° "
            f"vs expected {expected.rms_pitch_dev_deg:.1f}° (excess "
            f"{excess:.1f}°). The autopilot is reacting too softly to wind / "
            "thrust-misalignment disturbances."
        ),
        severity=severity,
        root_cause="gnc",
        confidence=confidence,
        evidence=[
            f"rmsPitchDevDeg real={real.rms_pitch_dev_deg:.1f} expected={expected.rms_pitch_dev_deg:.1f}",
            f"maxPitchDevDeg real={real.max_pitch_dev_deg:.1f} expected={expected.max_pitch_dev_deg:.1f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="gnc.pitch_rate_kd",
                direction=+1.0,
                rationale="Raise pitch-rate damping to attenuate residual oscillations.",
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="gnc.gain_schedule_mach1_scale",
                direction=+0.5,
                rationale="Stiffen the gain schedule across the transonic window.",
                confidence=confidence * 0.6,
            ),
        ],
    )


def _rule_overspeed_q_overshoot(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Real max-Q significantly above expected → mass too low or pitch too shallow."""
    q_pct = _delta_pct(real.max_q_pa, expected.max_q_pa) or 0
    if q_pct < 12.0:
        return None
    severity = "warn" if q_pct > 25.0 else "advice"
    confidence = min(0.9, 0.4 + q_pct / 40.0)
    return Failure(
        code="q_overshoot",
        title="Dynamic pressure higher than predicted",
        detail=(
            f"Peak dyn-Q was {real.max_q_pa:.0f} Pa vs expected "
            f"{expected.max_q_pa:.0f} Pa ({q_pct:+.1f} %). The vehicle is "
            "spending more time low + fast — likely a mass-schedule miss "
            "or a shallower-than-nominal launch elevation."
        ),
        severity=severity,
        root_cause="mass" if abs(q_pct) > 20 else "structure",
        confidence=confidence,
        evidence=[
            f"maxQpa Δ {q_pct:+.1f} %",
            f"maxSpeedMps Δ {_delta_pct(real.max_speed_mps, expected.max_speed_mps) or 0:+.1f} %",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="mass.dry_mass_kg",
                direction=+0.5,
                rationale="Increase the dry-mass estimate — vehicle accelerated faster than nominal.",
                confidence=confidence * 0.7,
            ),
            SuggestedAction(
                param_key="structure.tvc_throttle_max",
                direction=-1.0,
                rationale="Cap TVC throttle ceiling to bleed off the early-boost speed peak.",
                confidence=confidence * 0.5,
            ),
        ],
    )


def _count_zero_crossings(values: List[float]) -> int:
    """Count sign changes in a series.

    High-frequency activity proxy: turbulent wind gusts make the pitch
    oscillate around its commanded value many times per second, while
    a mistuned autopilot (`_rule_pitch_drift_gnc`) tends to drift in
    one direction monotonically. The difference between the two
    failure modes is encoded entirely in this counter.
    """
    if len(values) < 2:
        return 0
    crossings = 0
    prev_positive = values[0] > 0.0
    for v in values[1:]:
        cur_positive = v > 0.0
        if cur_positive != prev_positive:
            crossings += 1
        prev_positive = cur_positive
    return crossings


def _max_yaw_deviation(frames: List[Dict[str, Any]]) -> float:
    """Maximum |yaw - initial_yaw| in degrees, normalised across the wrap.

    Returns 0.0 for empty frame lists. The initial yaw is the first
    frame's `yaw` field — assumes the operator launched on a stable
    heading, which is true for every preset and every recorded flight.
    """
    if not frames:
        return 0.0
    initial_yaw = _safe(frames[0], "yaw")
    worst = 0.0
    for f in frames:
        # Normalise to [-180, 180) before taking the magnitude so a wrap
        # from 359° → 1° reads as 2° rather than 358°.
        diff = _safe(f, "yaw") - initial_yaw
        while diff > 180.0:
            diff -= 360.0
        while diff < -180.0:
            diff += 360.0
        worst = max(worst, abs(diff))
    return worst


def _rule_wind_disturbance(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """High-frequency pitch oscillation + lateral yaw drift → wind gust.

    Wind signature (vs `_rule_pitch_drift_gnc`):
      * Many sign-changes in (pitch − 90°) per boost second — turbulent
        gusts push the vehicle back and forth, not monotonically.
      * Coupled yaw deviation — wind affects cross-axis motion, a
        mistuned pitch loop does not.

    Both signals must be present above their nominal envelope (drawn
    from the expected trajectory at the same `expected_frames` length),
    so a quiet day still classifies a noisy pitch loop as GNC, not
    weather. The thresholds are conservative — better to mis-blame the
    autopilot than to hand-wave away a structural / mass issue with
    "must have been wind".
    """
    real_boost = [f for f in real_frames if f.get("phase") == "boost"]
    expected_boost = [f for f in expected_frames if f.get("phase") == "boost"]

    # Need enough boost-phase samples for the zero-crossing counter to
    # be statistically meaningful. 10 frames at 100 Hz = 0.1 s — below
    # this we cannot tell oscillation from a single transient.
    if len(real_boost) < 10:
        return None

    real_pitch_devs = [_safe(f, "pitch") - 90.0 for f in real_boost]
    expected_pitch_devs = [_safe(f, "pitch") - 90.0 for f in expected_boost]

    real_crossings = _count_zero_crossings(real_pitch_devs)
    expected_crossings = _count_zero_crossings(expected_pitch_devs)

    real_boost_s = max(real.boost_duration_s or 1e-3, 1e-3)
    expected_boost_s = max(expected.boost_duration_s or 1e-3, 1e-3)
    real_rate_hz = real_crossings / (2.0 * real_boost_s)
    expected_rate_hz = expected_crossings / (2.0 * expected_boost_s)
    oscillation_excess_hz = real_rate_hz - expected_rate_hz

    real_yaw_dev = _max_yaw_deviation(real_boost)
    expected_yaw_dev = _max_yaw_deviation(expected_boost)
    yaw_excess_deg = real_yaw_dev - expected_yaw_dev

    # Both signals required. 0.5 Hz extra crossings ≈ a 1 Hz gust
    # signature (zero-crossings come in pairs); 2° yaw excess is the
    # threshold below which sensor noise can fake the pattern.
    if oscillation_excess_hz < 0.5 or yaw_excess_deg < 2.0:
        return None

    pitch_rms_excess = real.rms_pitch_dev_deg - expected.rms_pitch_dev_deg
    confidence = min(0.92, 0.30 + oscillation_excess_hz / 4.0 + yaw_excess_deg / 20.0)
    severity = "warn" if confidence > 0.70 else "advice"

    return Failure(
        code="wind_disturbance",
        title="Wind disturbance signature detected",
        detail=(
            f"Boost-phase pitch oscillation rate {real_rate_hz:.2f} Hz vs "
            f"nominal {expected_rate_hz:.2f} Hz "
            f"(+{oscillation_excess_hz:.2f} Hz). Yaw deviation "
            f"{real_yaw_dev:.1f}° vs nominal {expected_yaw_dev:.1f}° "
            f"(+{yaw_excess_deg:.1f}°). The combination of transient "
            "pitch motion AND cross-axis yaw drift is the signature of "
            "a real wind gust rather than a mistuned autopilot — the "
            "GNC rule alone would call this a damping miss."
        ),
        severity=severity,
        root_cause="wind",
        confidence=confidence,
        evidence=[
            f"pitchOscillationRateHz Δ +{oscillation_excess_hz:.2f}",
            f"yawDeviationDeg Δ +{yaw_excess_deg:.1f}",
            f"rmsPitchDevDeg Δ {pitch_rms_excess:+.1f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="aero.cross_wind_gain",
                direction=+1.0,
                rationale=(
                    "Raise the cross-wind aerodynamic compensation gain so "
                    "the airframe rejects lateral gusts before the autopilot "
                    "has to chase them."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="gnc.feedforward_wind_compensation",
                direction=+1.0,
                rationale=(
                    "Enable / strengthen feedforward wind compensation in "
                    "the inner loop so the lateral acceleration command is "
                    "anticipated rather than reactively corrected."
                ),
                confidence=confidence * 0.75,
            ),
        ],
    )


def _pitch_monotonic_bias(frames: List[Dict[str, Any]]) -> float:
    """Fraction of the boost where pitch deviation has the same sign.

    A healthy autopilot oscillates around 90°, so the pitch error
    changes sign frequently (fraction ≈ 0.5). A biased IMU drifts the
    reference in one direction monotonically, so the error keeps the
    same sign for most of the boost (fraction → 1.0). The difference
    between the two failure modes is what separates ``sensor`` from
    ``gnc`` in the diagnostic taxonomy.

    Frames where ``pitch == 90.0`` exactly (deviation = 0) are excluded
    from both positive and negative counts — they carry no bias signal.
    A log where every frame is exactly 90° returns 0.0 (no evidence of
    bias), not 1.0 (which would incorrectly mean "perfect bias").
    """
    devs = [_safe(f, "pitch") - 90.0 for f in frames]
    if len(devs) < 2:
        return 0.0
    positive = sum(1 for d in devs if d > 0.0)
    negative = sum(1 for d in devs if d < 0.0)
    non_zero = positive + negative
    if non_zero == 0:
        return 0.0
    return max(positive, negative) / non_zero


def _roll_rms(frames: List[Dict[str, Any]]) -> float:
    """RMS of the roll channel — elevated roll on a fin-stabilised
    vehicle without commanded roll manoeuvres is a hallmark of a
    cross-axis sensor bias (the voter's mid-value picks a biased
    axis, rotating the body-frame reference).
    """
    if not frames:
        return 0.0
    vals = [_safe(f, "roll") for f in frames]
    return (sum(v * v for v in vals) / len(vals)) ** 0.5


def _rule_sensor_disagreement(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Monotonic pitch bias + elevated roll RMS + nominal propulsion → sensor fault.

    Sensor-disagreement signature (vs ``_rule_pitch_drift_gnc``):

      * Pitch deviation is **monotonic** — the error keeps the same
        sign for > 75 % of the boost, whereas a mistuned autopilot
        oscillates (sign changes frequently, covered by ``gnc`` rule).
      * Roll RMS is **elevated** compared to the expected trajectory,
        because a cross-axis gyro bias rotates the body-frame
        reference and the fin allocation compensates on the wrong
        axis.
      * Propulsion KPIs (boost duration, impulse proxy) match the
        expected values — the vehicle has enough energy, it's just
        *pointing wrong*. This distinguishes ``sensor`` from
        ``propulsion`` and ``aero`` rules which require an energy
        deficit.

    All three signals must be present above their nominal thresholds.
    """
    real_boost = [f for f in real_frames if f.get("phase") == "boost"]
    expected_boost = [f for f in expected_frames if f.get("phase") == "boost"]

    if len(real_boost) < 10:
        return None

    # 1. Pitch monotonic bias — same sign > 75 % of boost.
    bias_frac = _pitch_monotonic_bias(real_boost)
    expected_bias_frac = _pitch_monotonic_bias(expected_boost)
    if bias_frac < 0.75 or bias_frac - expected_bias_frac < 0.15:
        return None

    # 2. Roll RMS excess — at least 2° above nominal.
    real_roll_rms = _roll_rms(real_boost)
    expected_roll_rms = _roll_rms(expected_boost)
    roll_excess = real_roll_rms - expected_roll_rms
    if roll_excess < 2.0:
        return None

    # 3. Propulsion roughly matched — boost duration within ±8 %.
    boost_pct = abs(
        _delta_pct(real.boost_duration_s or 0, expected.boost_duration_s or 1) or 0
    )
    if boost_pct > 8.0:
        return None

    pitch_rms_excess = real.rms_pitch_dev_deg - expected.rms_pitch_dev_deg
    bias_delta = bias_frac - expected_bias_frac
    confidence = min(0.90, 0.25 + bias_delta / 4.0 + roll_excess / 20.0)
    severity = "warn" if confidence > 0.65 else "advice"

    return Failure(
        code="sensor_disagreement",
        title="IMU sensor disagreement — silent bias detected",
        detail=(
            f"Boost-phase pitch held the same sign for "
            f"{bias_frac * 100:.0f} % of the phase (nominal "
            f"{expected_bias_frac * 100:.0f} %). Roll RMS "
            f"{real_roll_rms:.1f}° vs nominal {expected_roll_rms:.1f}° "
            f"(+{roll_excess:.1f}°). Propulsion matched within "
            f"±{boost_pct:.1f} %, so the vehicle has enough energy — "
            "it is pointing wrong. The combination of monotonic pitch "
            "bias AND cross-axis roll elevation is the signature of a "
            "single IMU diverging silently from the voter consensus."
        ),
        severity=severity,
        root_cause="sensor",
        confidence=confidence,
        evidence=[
            f"pitchBiasFraction {bias_frac:.2f} vs expected {expected_bias_frac:.2f}",
            f"rollRmsDeg Δ +{roll_excess:.1f}",
            f"rmsPitchDevDeg Δ {pitch_rms_excess:+.1f}",
            f"boostDurationPctDelta ±{boost_pct:.1f} %",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="sensor.imu_cross_validation_threshold",
                direction=-1.0,
                rationale=(
                    "Tighten the cross-validation threshold so the voter "
                    "isolates the drifting IMU earlier — the current "
                    "threshold lets the bias accumulate before exclusion."
                ),
                confidence=confidence,
            ),
        ],
    )


def _rule_actuator_saturation(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Fins near mechanical limit for too long during boost → actuator."""
    real_boost = [f for f in real_frames if f.get("phase") == "boost"]
    expected_boost = [f for f in expected_frames if f.get("phase") == "boost"]

    if len(real_boost) < 10:
        return None

    boost_pct = abs(
        _delta_pct(real.boost_duration_s or 0, expected.boost_duration_s or 1) or 0
    )
    if boost_pct > 8.0:
        return None

    if not expected_boost:
        return None
    delta_max = max(abs(_safe(f, "pitch") - 90.0) for f in expected_boost)
    if delta_max < 1.0:
        delta_max = 1.0

    threshold = delta_max * 0.85
    saturated = sum(1 for f in real_boost if abs(_safe(f, "pitch") - 90.0) > threshold)
    sat_fraction = saturated / len(real_boost)

    if sat_fraction <= 0.10:
        return None

    confidence = min(0.88, 0.30 + sat_fraction * 2.0)
    severity = "warn" if sat_fraction > 0.25 else "advice"

    return Failure(
        code="actuator_saturation",
        title="Fin deflection near mechanical limit during boost",
        detail=(
            f"Fin deflection exceeded {threshold:.1f}\u00b0 (85% of envelope "
            f"{delta_max:.1f}\u00b0) for {sat_fraction * 100:.0f}% of the boost "
            f"phase ({saturated}/{len(real_boost)} frames). The autopilot "
            "ran out of control authority \u2014 commanded corrections are being "
            "clipped at the actuator limit."
        ),
        severity=severity,
        root_cause="actuator",
        confidence=confidence,
        evidence=[
            f"saturationFraction {sat_fraction:.2f}",
            f"envelopeDeg {delta_max:.1f}",
            f"thresholdDeg {threshold:.1f}",
            f"saturatedFrames {saturated}/{len(real_boost)}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="gnc.control_authority_limit",
                direction=-1.0,
                rationale=(
                    "Reduce the commanded control authority so the autopilot "
                    "stays within the fin\u2019s mechanical range."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="allocation.bias",
                direction=+1.0,
                rationale=(
                    "Add fin allocation bias to shift the operating point "
                    "away from the saturation boundary."
                ),
                confidence=confidence * 0.8,
            ),
        ],
    )


def _rule_premature_burnout(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
) -> Optional[Failure]:
    """Boost ended noticeably earlier than expected → propellant/igniter."""
    if expected.boost_duration_s is None or real.boost_duration_s is None:
        return None
    pct = _delta_pct(real.boost_duration_s, expected.boost_duration_s) or 0
    if pct >= -6.0:
        return None
    confidence = min(0.92, 0.4 + abs(pct) / 25.0)
    return Failure(
        code="premature_burnout",
        title="Boost ended earlier than predicted",
        detail=(
            f"Real boost {real.boost_duration_s:.2f} s vs expected "
            f"{expected.boost_duration_s:.2f} s ({pct:+.1f} %). The motor "
            "shut down ahead of schedule — propellant load, igniter timing, "
            "or chamber-pressure cut-off are the prime suspects."
        ),
        severity="warn",
        root_cause="propulsion",
        confidence=confidence,
        evidence=[
            f"boostDurationS real={real.boost_duration_s:.2f} expected={expected.boost_duration_s:.2f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="propulsion.burn_time_s",
                direction=+1.0,
                rationale="Extend the modelled burn time to match observed shut-off.",
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="mass.propellant_kg",
                direction=+0.5,
                rationale="Increase propellant load — actual mass may be lower than declared.",
                confidence=confidence * 0.7,
            ),
        ],
    )


def _rule_software_fault(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    real_boost = [f for f in real_frames if f.get("phase") == "boost"]
    expected_boost = [f for f in expected_frames if f.get("phase") == "boost"]

    if len(real_boost) < 10:
        return None

    def _count_anomalies(boost: List[Dict[str, Any]]) -> Tuple[int, int]:
        glitches = 0
        nonphysical = 0
        for i, frame in enumerate(boost):
            speed = _safe(frame, "speed")
            alt = _safe(frame, "alt")
            if speed <= 0.0 or alt <= 0.0:
                nonphysical += 1
            if i > 0:
                prev_speed = _safe(boost[i - 1], "speed")
                if abs(speed - prev_speed) > 50.0:
                    glitches += 1
        return glitches, nonphysical

    real_glitches, real_nonphys = _count_anomalies(real_boost)
    exp_glitches, exp_nonphys = _count_anomalies(expected_boost)

    real_total = real_glitches + real_nonphys
    exp_total = exp_glitches + exp_nonphys

    if events is not None:
        mpc_events = [e for e in events if e.kind == "mpc_infeasible"]
        real_total += len(mpc_events)

    if real_total == 0 or real_total <= exp_total:
        return None

    confidence = min(0.85, 0.40 + real_glitches * 0.10)

    return Failure(
        code="software_fault",
        title="Non-physical trajectory discontinuity detected",
        detail=(
            f"Boost phase contains {real_glitches} frame(s) with "
            f"|Δspeed| > 50 m/s and {real_nonphys} frame(s) with "
            f"non-positive speed or altitude. A physical rocket cannot "
            f"change speed by more than ~50 m/s per frame at 20 Hz — "
            f"the discontinuities point at a scheduler deadline miss, "
            f"MPC infeasibility (NaN propagation), or a watchdog reset."
        ),
        severity="warn",
        root_cause="software",
        confidence=confidence,
        evidence=[
            f"glitchCount {real_glitches}",
            f"nonPhysicalCount {real_nonphys}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="scheduler.guidance_rate_hz",
                direction=-1.0,
                rationale=(
                    "Reduce the guidance loop rate to give the scheduler "
                    "more CPU headroom per tick."
                ),
                confidence=confidence,
            ),
        ],
    )


def _seeker_engagement_durations(
    frames: List[Dict[str, Any]],
) -> Tuple[float, float, float]:
    """Reduce a frame list to (engagement_s, unlock_s, clutter_dominant_s).

    The seeker state of `frames[i]` is held across the interval to
    `frames[i+1]` via a zero-order hold (the same convention `analysis.py`
    uses for the impulse proxy). Frames that omit the seeker telemetry
    keys are treated as "seeker not active", so any pre-R11 log without
    these fields yields (0, 0, 0) and both seeker rules stay silent —
    the existing wind / sensor / actuator / software test suites are
    therefore unaffected by the new rules.

    Returns
    -------
    engagement_s
        Total time the seeker self-reported `seeker_active==True`.
    unlock_s
        Subset where the seeker was active AND `seeker_locked==False`.
    clutter_dominant_s
        Subset where the seeker was active AND
        `seeker_background_snr_db > seeker_target_snr_db`. Only frames
        that carry BOTH SNR keys explicitly contribute — a missing key
        yields no clutter time, so a log that lacks the SNR channel
        cannot trip the clutter rule by accident.
    """
    if len(frames) < 2:
        return 0.0, 0.0, 0.0

    engagement_s = 0.0
    unlock_s = 0.0
    clutter_s = 0.0
    for prev, nxt in zip(frames, frames[1:]):
        dt = _safe(nxt, "t") - _safe(prev, "t")
        if dt <= 0.0:
            continue
        if not bool(prev.get("seeker_active", False)):
            continue
        engagement_s += dt
        if not bool(prev.get("seeker_locked", True)):
            unlock_s += dt
        if (
            "seeker_background_snr_db" in prev
            and "seeker_target_snr_db" in prev
            and _safe(prev, "seeker_background_snr_db")
            > _safe(prev, "seeker_target_snr_db")
        ):
            clutter_s += dt
    return engagement_s, unlock_s, clutter_s


def _rule_seeker_lock_loss(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Seeker reported loss-of-lock for > 50 % of the active engagement.

    Signature (vs the other seeker rule):
      * Measures a *symptom* — frames where `seeker_active==True` AND
        `seeker_locked==False`. Healthy seekers track > 80 % of active
        time; marginal seekers fall in 50–80 %; failed seekers drop
        below 50 %. The 50 % gate keeps the rule silent on noisy but
        usable tracks.
      * The companion `_rule_clutter_overwhelm` rule measures the
        upstream cause (scene radiance > target radiance). Both can
        fire on the same log; lock-loss alone points at the seeker's
        CentroidExtractor / AGC, lock-loss + clutter points at the
        environment.

    Silent on logs without seeker telemetry — `_seeker_engagement_durations`
    returns 0 active time and the rule short-circuits.

    @req SR-DIAG-SEEKER-LOCK-001 — Detect seeker lock instability
                                   (loss-of-lock > 50 % of engagement)
                                   and surface CentroidExtractor / AGC
                                   tuning suggestions (J-R11.8.4,
                                   R11 ↔ R9 cross-pollination).
    """
    engagement_s, unlock_s, _ = _seeker_engagement_durations(real_frames)
    if engagement_s <= 0.0:
        return None
    ratio = unlock_s / engagement_s
    if ratio <= 0.5:
        return None

    severity = "warn" if ratio > 0.75 else "advice"
    # Map (0.50 → 0.55) to (1.00 → 1.25 → capped at 0.95). Confidence
    # grows linearly with how badly the seeker missed the 50 % gate.
    confidence = min(0.95, 0.55 + (ratio - 0.5) * 1.4)

    return Failure(
        code="seeker_lock_instability",
        title="Seeker lock unstable during engagement",
        detail=(
            f"Seeker was active for {engagement_s:.2f} s but reported "
            f"loss-of-lock for {unlock_s:.2f} s "
            f"({ratio * 100:.0f} %, > 50 % threshold). The CentroidExtractor "
            "may be too sensitive, the AGC may be too slow to adapt to "
            "illumination transients, or background clutter may be "
            "overwhelming the target signature — cross-check the clutter "
            "rule's verdict (`background_clutter_overwhelm`) to disambiguate "
            "an intrinsic seeker fault from an environmental one."
        ),
        severity=severity,
        root_cause="seeker",
        confidence=confidence,
        evidence=[
            f"seekerEngagementS {engagement_s:.2f}",
            f"seekerUnlockS {unlock_s:.2f}",
            f"lockLossRatio {ratio:.2f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="seeker.centroid_threshold",
                direction=-1.0,
                rationale=(
                    "Tighten the centroid extractor's σ threshold so it "
                    "stops chasing low-SNR features that drop in and out "
                    "between frames."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="seeker.agc_response_rate_hz",
                direction=+1.0,
                rationale=(
                    "Raise the AGC response rate so the seeker re-acquires "
                    "the target faster after illumination transients."
                ),
                confidence=confidence * 0.8,
            ),
        ],
    )


def _rule_clutter_overwhelm(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Background SNR exceeded target SNR for > 30 % of the engagement.

    Signature (vs `_rule_seeker_lock_loss`):
      * Measures the *cause* (scene radiance vs target radiance). The
        lock-loss rule measures the symptom. Both can fire on the same
        log; the combination tells the analyst the lock instability is
        environmental, not intrinsic to the seeker.
      * Requires explicit `seeker_background_snr_db` AND
        `seeker_target_snr_db` per frame — missing either key drops the
        interval from the clutter accumulator, so a log without SNR
        telemetry cannot fire the rule even if `seeker_active` is set.

    @req SR-DIAG-SEEKER-CLUTTER-001 — Detect background clutter
                                       overwhelm (background SNR >
                                       target SNR > 30 % of
                                       engagement) and surface DSMAC
                                       fallback / geometry-change
                                       suggestions (J-R11.8.4,
                                       R11 ↔ R9 cross-pollination).
    """
    engagement_s, _, clutter_s = _seeker_engagement_durations(real_frames)
    if engagement_s <= 0.0:
        return None
    ratio = clutter_s / engagement_s
    if ratio <= 0.3:
        return None

    severity = "warn" if ratio > 0.6 else "advice"
    # Map (0.30 → 0.60) to (1.00 → 1.65 → capped at 0.95).
    confidence = min(0.95, 0.60 + (ratio - 0.3) * 1.5)

    return Failure(
        code="background_clutter_overwhelm",
        title="Background clutter dominates seeker scene",
        detail=(
            f"Background SNR exceeded target SNR for {clutter_s:.2f} s of "
            f"{engagement_s:.2f} s engagement "
            f"({ratio * 100:.0f} %, > 30 % threshold). Terrain, sky, or "
            "sea radiance is washing out the target signature — consider a "
            "scene-matching (DSMAC) fallback so the seeker switches to "
            "terrain correlation when IR contrast drops, or change the "
            "engagement geometry (look-down vs look-up) so the target sits "
            "against a cooler, less-textured background."
        ),
        severity=severity,
        root_cause="seeker",
        confidence=confidence,
        evidence=[
            f"seekerEngagementS {engagement_s:.2f}",
            f"clutterDominantS {clutter_s:.2f}",
            f"clutterDominanceRatio {ratio:.2f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="seeker.dsmac_fallback_snr_threshold_db",
                direction=+1.0,
                rationale=(
                    "Raise the SNR threshold at which the seeker switches "
                    "to scene-matching (DSMAC) fallback, so the fallback "
                    "engages earlier when scene clutter rises."
                ),
                confidence=confidence,
            ),
        ],
    )


def _seeker_gimbal_telemetry(
    frames: List[Dict[str, Any]],
) -> Tuple[int, int, int, int, float]:
    """Return (engagement_frames, saturated_frames, locked_sat_frames,
    longest_sat_run, sat_frame_fraction).

    Walks the frame list once and aggregates the seeker-gimbal
    telemetry needed by ``_rule_gimbal_stall``. A frame counts as part
    of the seeker engagement when ``seeker_active`` (or its alias
    ``seeker_active_bool``) is truthy; a saturated frame is one where
    the gimbal reports slew / accel saturation via the boolean
    ``gimbal_slew_saturated`` flag, or via the numeric
    ``gimbal_slew_saturation_events`` counter (≥ 1). Silent (returns
    zeros) on logs without any gimbal field at all — a pre-R11.8.2
    seeker frame schema yields exactly the same result as one with
    every gimbal field set to False, so the rule cannot accidentally
    fire on legacy traces.

    A *saturation run* is a maximal stretch of consecutive engagement
    frames flagged as saturated; ``longest_sat_run`` is the longest
    such stretch in the log. Out-of-engagement frames reset the run
    counter so a sat-burst that spans a brief deactivation does not
    fuse into one giant run.
    """
    engagement = 0
    saturated = 0
    locked_sat = 0
    longest_run = 0
    current_run = 0

    for f in frames:
        is_engaged = bool(f.get("seeker_active") or f.get("seeker_active_bool"))
        if not is_engaged:
            current_run = 0
            continue
        engagement += 1

        sat_flag = f.get("gimbal_slew_saturated")
        sat_count = f.get("gimbal_slew_saturation_events")
        is_sat = bool(sat_flag) or (
            isinstance(sat_count, (int, float)) and sat_count >= 1
        )

        if is_sat:
            saturated += 1
            current_run += 1
            if current_run > longest_run:
                longest_run = current_run
            locked = f.get("seeker_locked")
            if locked is False or locked == 0:
                locked_sat += 1
        else:
            current_run = 0

    sat_fraction = (saturated / engagement) if engagement > 0 else 0.0
    return engagement, saturated, locked_sat, longest_run, sat_fraction


# @req SR-DIAG-GIMBAL-STALL-001
def _rule_gimbal_stall(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect sustained gimbal slew-rate saturation correlated with
    seeker lock loss.

    The R11.3 gimbal physics primitive reports SlewLimited / AccelLimited
    verdicts when the commanded angle change per dt exceeds the
    mechanical envelope. A single isolated saturation event is harmless
    — the gimbal catches up on the next tick. A *sustained* run of
    saturations (≥ 5 frames during a single engagement, or > 20 % of
    the engagement) is the diagnostic signature of a gimbal that
    cannot follow the target maneuver.

    When saturation correlates with lock loss (``seeker_locked == False``
    during > 50 % of the saturated frames), the verdict is ``warn``
    with high confidence — the gimbal is failing its tracking mission.
    When only saturation is present without lock loss, the verdict is
    ``advice`` (informational — the operator may want to widen the
    slew-rate envelope before flying against a faster target class).

    Signature (vs the other two seeker rules):
      * ``_rule_seeker_lock_loss`` measures lock loss as a fraction of
        *time*, with no awareness of gimbal saturation.
      * ``_rule_clutter_overwhelm`` measures *radiance* (scene SNR vs
        target SNR), again with no gimbal coupling.
      * This rule measures *mechanical* saturation correlated with lock
        loss — distinguishing a gimbal that cannot keep up with a
        maneuvering target from a seeker that lost lock for radiometric
        reasons (clutter / range / SNR).

    Silent on logs without gimbal telemetry — every frame's
    ``gimbal_slew_saturated`` / ``gimbal_slew_saturation_events`` keys
    are absent, ``sat_frames`` stays at zero, the rule short-circuits.
    Silent on engagements shorter than 10 frames (too short to assert
    a sustained pattern at any rate).
    """
    engagement, sat_frames, locked_sat, longest_run, sat_fraction = (
        _seeker_gimbal_telemetry(real_frames)
    )

    if engagement < 10:
        return None
    if sat_frames == 0:
        return None

    threshold_a = (sat_frames >= 5) or (sat_fraction > 0.20)
    if not threshold_a:
        return None

    lock_loss_during_sat_ratio = (
        (locked_sat / sat_frames) if sat_frames > 0 else 0.0
    )

    cond_b = lock_loss_during_sat_ratio > 0.50
    severity = "warn" if cond_b else "advice"

    confidence = min(
        0.92,
        max(
            0.30,
            0.50
            + 0.05 * min(sat_frames, 8)
            + 0.10 * max(0.0, (lock_loss_during_sat_ratio - 0.5)) * 4.0,
        ),
    )

    return Failure(
        code="gimbal_stall",
        title="Gimbal slew-rate saturated for sustained period",
        detail=(
            f"Seeker gimbal reported slew/accel saturation on "
            f"{sat_frames} of {engagement} engagement frames "
            f"({sat_fraction * 100:.1f} %), with the longest consecutive "
            f"run lasting {longest_run} frames. Lock was lost during "
            f"{lock_loss_during_sat_ratio * 100:.0f} % of the saturated "
            "frames. The gimbal mechanical envelope (max slew rate or "
            "accel limit) cannot follow the target maneuver — the "
            "operator should widen the gimbal's max_slew_rate_deg_s "
            "(typical step +20 %) and/or lower the damping ratio to "
            "speed the step response. If the rocket flies against a "
            "faster target class than the current gimbal was sized "
            "for, consider switching to a wider-FOV strap-down seeker "
            "that avoids gimbal tracking entirely (Spice / Lancet / "
            "Switchblade pattern)."
        ),
        severity=severity,
        root_cause="seeker",
        confidence=confidence,
        evidence=[
            f"engagementFrames {engagement}",
            f"saturatedFrames {sat_frames}",
            f"saturatedFraction {sat_fraction:.3f}",
            f"lockLossDuringSatRatio {lock_loss_during_sat_ratio:.3f}",
            f"worstConsecutiveSatRun {longest_run}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="gimbal.max_slew_rate_deg_s",
                direction=+1.0,
                rationale=(
                    "Increase the gimbal's maximum slew rate so it "
                    "can follow faster target maneuvers without "
                    "saturating."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="gimbal.damping_ratio",
                direction=-1.0,
                rationale=(
                    "Lower the gimbal damping ratio to speed up the "
                    "step response — current value is likely > 0.6 "
                    "and slowing the tracking loop."
                ),
                confidence=confidence,
            ),
        ],
    )


def _seeker_dsmac_telemetry(
    frames: List[Dict[str, Any]],
) -> Tuple[int, int, float, float, float, float]:
    """Return (engagement_frames, low_correlation_frames,
    low_correlation_fraction, mean_correlation_peak, mean_fix_error_m,
    worst_fix_error_m).

    Walks the frame list once and aggregates the DSMAC scene-matching
    telemetry consumed by ``_rule_dsmac_fix_quality``. A frame counts
    toward the engagement when ``seeker_active`` (or its alias
    ``seeker_active_bool``) is truthy AND ``dsmac_correlation_peak``
    is non-null — the missing-field branch keeps the rule silent on
    pre-R11.8.2 logs and on rockets that do not run DSMAC. A
    low-correlation frame is one with ``dsmac_correlation_peak < 0.65``
    (the SeekerSpec default `dsmac_min_correlation` is 0.6; the 0.65
    floor gives a 0.05 quality margin before the matcher's verdict
    cascade trends toward NoFix). The mean fix-error is reported over
    the low-correlation subset only — it is the magnitude of the
    error *when the matcher is struggling*, not the average across the
    whole engagement (which would dilute the signal). The worst fix
    error is the maximum across the entire DSMAC-active engagement
    (any frame, low- or high-correlation), so the evidence row catches
    a single big excursion even if the average looks tame.

    Returns six zeros when no DSMAC field appears on any frame (silent
    path for non-DSMAC rockets), so the rule short-circuits before
    any further computation.
    """
    engagement = 0
    low_corr = 0
    sum_corr = 0.0
    sum_fix = 0.0
    worst_fix = 0.0

    for f in frames:
        if not bool(f.get("seeker_active") or f.get("seeker_active_bool")):
            continue
        corr = f.get("dsmac_correlation_peak")
        if corr is None:
            continue
        try:
            corr_v = float(corr)
        except (TypeError, ValueError):
            continue
        engagement += 1
        sum_corr += corr_v
        fix = f.get("dsmac_position_fix_m")
        try:
            fix_v = float(fix) if fix is not None else 0.0
        except (TypeError, ValueError):
            fix_v = 0.0
        if fix_v > worst_fix:
            worst_fix = fix_v
        if corr_v < 0.65:
            low_corr += 1
            sum_fix += fix_v

    if engagement == 0:
        return 0, 0, 0.0, 0.0, 0.0, 0.0

    low_fraction = low_corr / engagement
    mean_corr = sum_corr / engagement
    mean_fix = (sum_fix / low_corr) if low_corr > 0 else 0.0
    return engagement, low_corr, low_fraction, mean_corr, mean_fix, worst_fix


def _low_correlation_warmup_concentrated(
    frames: List[Dict[str, Any]],
) -> bool:
    """Return ``True`` iff every low-correlation DSMAC frame falls in
    the first 25 % of the engagement window — the DSMAC matcher needs
    a handful of frames to lock onto its reference template database
    (especially after a cold start or scene transition), so a burst of
    low correlations at the front of the engagement is *expected
    warmup behaviour*, not a fault. The rule consults this carve-out
    after threshold-A fires; a True verdict suppresses the failure.

    The window is anchored on the indices of DSMAC-active frames
    (``seeker_active`` truthy AND ``dsmac_correlation_peak`` non-null),
    not raw frame indices — out-of-engagement frames between the start
    and end of the DSMAC window are correctly ignored when computing
    the 25 % cutoff. Returns ``False`` when there are no active frames
    or no low-correlation frames at all (defensive — the rule never
    reaches this helper in those cases, but the helper still has a
    well-defined contract for unit tests).
    """
    active_indices: List[int] = []
    low_indices: List[int] = []
    for idx, f in enumerate(frames):
        if not bool(f.get("seeker_active") or f.get("seeker_active_bool")):
            continue
        corr = f.get("dsmac_correlation_peak")
        if corr is None:
            continue
        active_indices.append(idx)
        try:
            if float(corr) < 0.65:
                low_indices.append(idx)
        except (TypeError, ValueError):
            pass
    if not active_indices or not low_indices:
        return False
    span = active_indices[-1] - active_indices[0]
    if span <= 0:
        return False
    warmup_cutoff = active_indices[0] + int(0.25 * span)
    return all(idx <= warmup_cutoff for idx in low_indices)


# @req SR-DIAG-DSMAC-QUALITY-001
def _rule_dsmac_fix_quality(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect sustained DSMAC correlation degradation during cruise.

    Tomahawk / Storm Shadow / Spice-class cruise weapons use DSMAC
    (Digital Scene-Matching Area Correlator; Henkel 1982, DMA 1992)
    to correct INS drift via scene matching against pre-stored
    reference templates. When the correlation peak drops below 0.65
    for sustained periods, the missile starts dead-reckoning on INS
    alone — position error accumulates linearly with flight time
    rather than being clamped by each fix. This rule fires when:

      * ≥ 10 DSMAC-active frames (enough to assert a sustained pattern,
        not a single bad correlation transient), AND
      * > 50 % of those active frames carry
        ``dsmac_correlation_peak < 0.65`` (the SeekerSpec default
        ``dsmac_min_correlation`` is 0.6 per seeker_model.hpp:142;
        below 0.65 the quality margin is too thin to trust the fix),
        AND
      * the low-correlation frames are NOT concentrated in the first
        25 % of the engagement window — DSMAC needs a few frames to
        warm up against its reference database, so a front-loaded
        burst is expected behaviour, not a fault.

    Severity is ``warn`` when the mean fix error among low-correlation
    frames exceeds 100 m (Tomahawk DSMAC II target accuracy is
    < 50 m; > 100 m means the matcher's output is no longer useful
    for INS drift correction). Otherwise ``advice`` — correlation is
    soft but the fixes are still tight, which is informational
    preparation for harder scenes ahead.

    Signature (vs the existing seeker-domain rules):

      * ``_rule_seeker_lock_loss`` measures *tracking* lock loss as a
        fraction of time. DSMAC fix quality is orthogonal — DSMAC runs
        as a position-aiding source for INS, not as the primary lock
        signal, so a missile can have a stable seeker lock yet still
        have degraded DSMAC fixes (and vice versa).
      * ``_rule_clutter_overwhelm`` measures *radiance* (scene SNR
        vs target SNR) — relevant for IR / EO seekers, not DSMAC.
      * ``_rule_gimbal_stall`` measures *mechanical* saturation of
        the tracking gimbal; DSMAC has no gimbal at all (it is a
        strap-down nadir-looking template matcher).
      * THIS rule measures *scene-match quality* — a fully orthogonal
        failure channel that all three of the above are blind to.

    Silent on rockets without DSMAC telemetry (no
    ``dsmac_correlation_peak`` field on any frame),
    short engagements (< 10 frames), and pure warmup-window
    degradation. The data path that feeds the consumed telemetry is:
    SeekerModel C++ (DSMAC scene-matcher) → SeekerTraceSummary →
    SeekerReport (schemas.py:1644-1654) → /api/runs response → GCS
    snapshot frame → diagnostic.py — see Rule #1 (backend-first) and
    Rule #10 (consumer-reach) in AGENTS.md.
    """
    engagement, low_corr, low_fraction, mean_corr, mean_fix, worst_fix = (
        _seeker_dsmac_telemetry(real_frames)
    )

    if engagement < 10:
        return None
    if low_corr == 0:
        return None
    if low_fraction <= 0.50:
        return None
    if _low_correlation_warmup_concentrated(real_frames):
        return None

    cond_b = mean_fix > 100.0
    severity = "warn" if cond_b else "advice"

    confidence = min(
        0.92,
        max(
            0.30,
            0.50
            + 0.05 * min(low_corr, 10)
            + 0.10 * max(0.0, (mean_fix / 100.0) - 1.0),
        ),
    )

    return Failure(
        code="dsmac_fix_quality",
        title="DSMAC correlation degraded during cruise",
        detail=(
            f"DSMAC reported correlation peak < 0.65 on {low_corr} of "
            f"{engagement} active fix frames ({low_fraction * 100:.0f} %). "
            f"Mean fix error among the low-correlation frames was "
            f"{mean_fix:.0f} m (worst {worst_fix:.0f} m); the global "
            f"mean correlation across the engagement was "
            f"{mean_corr:.2f}. Below 0.65 the matcher's verdict cascade "
            "trends toward NoFix / MultipleStrongMatches, so the "
            "missile dead-reckons on INS alone and position error "
            "accumulates linearly with flight time. Operator can widen "
            "the search window (more drift absorbed before NoFix), "
            "lower the correlation floor (accept weaker fixes when "
            "alternative is INS dead-reckoning), or — better — verify "
            "the reference scene database matches the actual terrain "
            "(seasonal vegetation change, recent construction, dust "
            "cover are common DSMAC adversaries)."
        ),
        severity=severity,
        root_cause="seeker",
        confidence=confidence,
        evidence=[
            f"engagementFrames {engagement}",
            f"lowCorrelationFrames {low_corr}",
            f"lowFraction {low_fraction:.3f}",
            f"meanCorrelationPeak {mean_corr:.3f}",
            f"meanFixErrorM {mean_fix:.1f}",
            f"worstFixErrorM {worst_fix:.1f}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="seeker.dsmac_search_window_px",
                direction=+1.0,
                rationale=(
                    "Widen the DSMAC search window so the matcher "
                    "absorbs more INS drift before declaring NoFix."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="seeker.dsmac_min_correlation",
                direction=-1.0,
                rationale=(
                    "Lower the DSMAC minimum-correlation threshold to "
                    "accept lower-confidence fixes when the alternative "
                    "is dead-reckoning on INS alone."
                ),
                confidence=confidence,
            ),
        ],
    )


def _sustainer_baseline_thrust(boost_frames: List[Dict[str, Any]]) -> Optional[float]:
    """Median thrust over the late-boost (sustainer) window.

    The sustainer phase of an air-breathing rocket follows a brief
    solid-booster spike (typically the first ~10 % of the powered
    flight).  We take the median thrust over frames 25-90 % of the boost
    so that:

      * The booster spike does not dominate the baseline (we skip the
        first 25 %).
      * The natural burnout tail-off does not collapse the median (we
        stop at 90 %).

    Returns ``None`` when the window has fewer than 5 samples — without
    that many frames the median is not robust enough to anchor a
    dropdown threshold.
    """
    n = len(boost_frames)
    if n < 20:
        return None
    lo = int(0.25 * n)
    hi = int(0.90 * n)
    thrusts = [_safe(boost_frames[i], "thrust") for i in range(lo, hi)]
    thrusts = [t for t in thrusts if t > 0.0]
    if len(thrusts) < 5:
        return None
    thrusts.sort()
    mid = len(thrusts) // 2
    if len(thrusts) % 2 == 1:
        return thrusts[mid]
    return 0.5 * (thrusts[mid - 1] + thrusts[mid])


def _count_thrust_dropouts(
    boost_frames: List[Dict[str, Any]],
    baseline: float,
    fuel_floor_fraction: float = 0.05,
) -> Tuple[int, int, float]:
    """Count frames where thrust collapsed unexpectedly mid-cruise.

    Returns ``(dropout_count, longest_run, fuel_at_first_dropout)``.

    A frame is a *dropout* iff
        thrust < 0.30 × baseline
        AND propellant_remaining > fuel_floor_fraction × max_propellant
        AND the frame is within the late-boost (cruise) window 25-95 %.

    The fuel-floor clause prevents the *natural burnout tail-off* (when
    propellant runs out and thrust drops correctly) from being
    misclassified as an unstart.
    """
    n = len(boost_frames)
    lo = int(0.25 * n)
    hi = int(0.95 * n)
    if hi <= lo:
        return 0, 0, 0.0

    propellant_max = max(
        (_safe(f, "propellant_remaining") for f in boost_frames),
        default=0.0,
    )
    threshold = 0.30 * baseline
    fuel_floor = max(fuel_floor_fraction * propellant_max, 1e-6)

    dropout_count = 0
    longest_run = 0
    current_run = 0
    fuel_at_first = -1.0
    for idx in range(lo, hi):
        frame = boost_frames[idx]
        thrust = _safe(frame, "thrust")
        fuel = _safe(frame, "propellant_remaining")
        if thrust < threshold and fuel > fuel_floor:
            dropout_count += 1
            current_run += 1
            if current_run > longest_run:
                longest_run = current_run
            if fuel_at_first < 0.0:
                fuel_at_first = fuel
        else:
            current_run = 0
    return dropout_count, longest_run, max(fuel_at_first, 0.0)


# @req SR-DIAG-RAMJET-001
def _rule_air_breathing_unstart(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect ramjet / scramjet inlet unstart from a flight log.

    Unstart signature (vs ``_rule_premature_burnout`` /
    ``_rule_underperformance_propulsion``):

      * **Thrust collapses mid-cruise** — sustained run of ≥ 5 frames
        where thrust < 30 % of the cruise baseline.
      * **Fuel still remaining** — propellant_remaining > 5 % of peak,
        ruling out the natural burnout case.
      * **The expected (nominal) log does not show the same pattern** —
        rules out generator-side artefacts.
      * Optionally corroborated by ``envelope_breach`` events from
        ``extract_events`` (R9.1) — they raise confidence but are not
        required.

    The rule deliberately fires only on *air-breathing* rockets because
    a pure solid / liquid rocket has no inlet to unstart.  We detect
    air-breathing by the presence of a sustainer-class thrust plateau:
    the late-boost (25-90 %) median thrust must be at least 10 % of the
    early-boost (0-10 %) peak, otherwise we are looking at a pure
    booster-only profile (no sustainer ⇒ no unstart possible).
    """
    real_boost = [f for f in real_frames if f.get("phase") == "boost"]
    expected_boost = [f for f in expected_frames if f.get("phase") == "boost"]

    # Need enough samples to define a sustainer baseline.
    if len(real_boost) < 30:
        return None

    real_baseline = _sustainer_baseline_thrust(real_boost)
    expected_baseline = _sustainer_baseline_thrust(expected_boost)
    if real_baseline is None or real_baseline <= 0.0:
        return None

    # Air-breathing detection: peak booster thrust vs sustainer baseline.
    # A pure solid rocket has near-zero "late boost" thrust (booster
    # already burnt out).  An air-breathing rocket sustains a
    # comparable thrust through the cruise — the helper returns a
    # finite baseline only when ≥ 5 cruise samples carry positive thrust.
    early_n = max(int(0.10 * len(real_boost)), 1)
    early_peak = max(
        (_safe(f, "thrust") for f in real_boost[:early_n]),
        default=0.0,
    )
    if early_peak > 0.0 and real_baseline < 0.10 * early_peak:
        return None

    # Count cruise-phase dropouts on real vs expected.
    real_dropouts, real_run, fuel_at_first = _count_thrust_dropouts(
        real_boost, real_baseline
    )
    if real_dropouts < 5 or real_run < 5:
        return None

    expected_dropouts = 0
    if expected_baseline is not None and expected_baseline > 0.0:
        expected_dropouts, _, _ = _count_thrust_dropouts(
            expected_boost, expected_baseline
        )

    # Anti-confounding: if the expected log shows the same pattern at
    # comparable scale, the dropouts are a generator artefact, not an
    # unstart in the real flight.
    if real_dropouts <= expected_dropouts + 2:
        return None

    # Optional events corroboration — raise confidence when paired with
    # an envelope_breach signal.
    envelope_breach_events = 0
    if events is not None:
        envelope_breach_events = sum(
            1 for e in events if e.kind == "envelope_breach"
        )

    confidence = min(
        0.92,
        0.45 + 0.04 * min(real_run, 12) + 0.06 * min(envelope_breach_events, 3),
    )
    severity = "warn"

    return Failure(
        code="air_breathing_unstart",
        title="Air-breathing inlet unstart detected",
        detail=(
            f"Cruise-phase thrust collapsed for {real_run} consecutive frames "
            f"(thrust < 30 % of {real_baseline:.0f} N baseline) while "
            f"{fuel_at_first:.2f} kg of propellant remained. The expected "
            f"log shows only {expected_dropouts} comparable dropout frames. "
            "Ramjet / scramjet engines lose thrust catastrophically when the "
            "inlet shock train detaches — recovery requires Mach to re-enter "
            "the operating envelope (typically Mach 2-5 for ramjet, ≥ 5 for "
            "scramjet) or the throttle to be reduced. The corrective action "
            "is to widen the inlet capture margin so the shock train holds "
            "under transient flight-condition drift, and to lower the "
            "envelope warning threshold so the GNC backs off throttle before "
            "the dropout occurs."
        ),
        severity=severity,
        root_cause="propulsion",
        confidence=confidence,
        evidence=[
            f"dropoutCount {real_dropouts}",
            f"longestRun {real_run}",
            f"baselineThrust {real_baseline:.0f}",
            f"fuelAtFirstDropout {fuel_at_first:.3f}",
            f"envelopeBreachEvents {envelope_breach_events}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="propulsion.inlet_capture_margin",
                direction=+1.0,
                rationale=(
                    "Increase the inlet capture-area safety margin so the "
                    "shock train tolerates higher Mach / AoA excursions "
                    "before unstarting."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="gnc.envelope_warning_threshold",
                direction=-1.0,
                rationale=(
                    "Lower the envelope-warning threshold so the GNC "
                    "throttles back earlier as the engine approaches the "
                    "unstart limit, rather than reacting after the dropout."
                ),
                confidence=confidence,
            ),
        ],
    )


# ── Thermal protection (TPS / ablation) rule — J-R9.0-NEW-15 ──────────────
# Material strength ladder used by ``_rule_thermal_overload``. Index 0 is
# the weakest (cork, ablates rapidly), index 3 is the strongest
# (carbon-carbon, survives sustained hypersonic stagnation heating). The
# suggested-action branch promotes one step at a time when the rule
# fires; once the rocket is already on carbon-carbon the only remaining
# lever is to reduce the peak-Mach profile (which lowers the heat-flux
# integral over the flight).
_TPS_MATERIAL_LADDER: Tuple[str, ...] = (
    "cork",
    "silica-phenolic",
    "pica",
    "carbon-carbon",
)


def _extract_ablation_report(
    frames: List[Dict[str, Any]],
    ablation_report: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Return the AblationReport-shaped dict the thermal rule consumes.

    Two acquisition paths, evaluated in order:

      1. **Explicit kwarg** — when the ``/api/runs`` response carries
         a non-null ``RunResponse.ablation`` (schemas.py:1894) the
         ``diagnose()`` caller forwards it via ``ablation_report=...``.
         This is the preferred path: one end-of-run summary, no
         frame-by-frame reconstruction.
      2. **Frame walk** — when no kwarg is provided, walk the frames
         in reverse and return the first frame that carries an
         ``"ablation"`` dict with a ``fraction_remaining`` key. The
         reverse order ensures the last (most recent) ablation snapshot
         wins, which matches the AblationReport semantics: it is the
         *final* TPS state, not an intermediate sample.

    Returns ``None`` on legacy runs (``enable_ablation=False``) so the
    thermal rule short-circuits without firing — the same silent-path
    convention every other R9 rule uses for missing telemetry.
    """
    if ablation_report is not None:
        return ablation_report
    for f in reversed(frames):
        ab = f.get("ablation")
        if isinstance(ab, dict) and "fraction_remaining" in ab:
            return ab
    return None


# @req SR-DIAG-THERMAL-001
def _rule_thermal_overload(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    ablation_report: Optional[Dict[str, Any]] = None,
    rocket_mass_dry_kg: float = 0.0,
    **kwargs,
) -> Optional[Failure]:
    """Detect TPS (thermal protection) overload from an ablation run.

    The R3.8.8 ablation integrator computes the running heat-flux
    integral at the stagnation point (X-43 / X-51 / re-entry vehicle /
    terminal-phase ATGM physics) and produces an ``AblationReport``
    (schemas.py:999-1024) at the end of every run with
    ``enable_ablation=True``. This rule turns that report into a
    diagnostic verdict on whether the heat shield would have survived.

    Consumes either:

      * ``ablation_report`` — preferred, passed as a kwarg by the
        ``diagnose()`` caller when ``/api/runs`` returns a non-null
        ``RunResponse.ablation``.
      * The last frame in ``real_frames`` that carries an
        ``"ablation"`` dict with a ``fraction_remaining`` key — used
        when the report is not threaded through.

    Fires on (severity ordered worst-first; the rule emits **one**
    Failure per call, whichever condition matches first):

      1. ``burn_through == True`` — TPS completely consumed. In a real
         flight the bare structure would be exposed to hypersonic
         stagnation heating and the rocket would not survive. Severity
         ``warn``, confidence ``0.95`` (deterministic — the bool is the
         smoking gun).
      2. ``fraction_remaining < 0.20`` — less than 20 % TPS thickness
         left at end-of-run. Any contingency (unplanned attitude
         excursion, extended cruise) would exhaust the margin. Severity
         ``warn``; confidence scales linearly with how deep the
         engagement crossed the 0.20 floor (capped at 0.92).
      3. ``0.20 ≤ fraction_remaining < 0.40`` — TPS finished in the
         warning band: operational but with no headroom. Severity
         ``advice``; confidence capped at 0.70.
      4. ``final_mass_loss_kg > 0.5 * rocket_mass_dry_kg`` — sanity
         check. Real-world TPS is < 10 % of dry mass; > 50 % loss
         indicates a simulator misconfiguration (TPS thickness sized
         far below the trajectory's heat-flux profile) or an extreme
         over-design. Severity ``warn``; confidence ``0.80``.

    Silent when no ablation telemetry is available (legacy run with
    ``enable_ablation=False``) and when every metric is in the safe
    band (``fraction_remaining >= 0.40`` AND ``burn_through == False``
    AND mass loss within the dry-mass envelope).

    The suggested-action pair branches on the current TPS material —
    if the rocket is already on carbon-carbon (the strongest entry in
    ``_TPS_MATERIAL_LADDER``) the rule recommends reducing the
    peak-Mach profile; otherwise it recommends thickening the TPS and
    upgrading the material one step up the ladder.

    Signature (vs the existing structure-domain rules):
      * ``_rule_premature_burnout`` and ``_rule_underperformance_*``
        measure energetics (apogee, burn time, impulse) — orthogonal
        to thermal state.
      * ``_rule_air_breathing_unstart`` measures inlet flow physics —
        related to high-Mach flight envelope, but a different failure
        channel (shock-train detachment, not heat-shield ablation).
      * THIS rule measures TPS material consumption — a structural
        channel all other R9 rules are blind to.
    """
    report = _extract_ablation_report(real_frames, ablation_report)
    if report is None:
        return None

    fraction = float(report.get("fraction_remaining", 1.0))
    burn_through = bool(report.get("burn_through", False))
    mass_loss = float(report.get("final_mass_loss_kg", 0.0))
    recession_m = float(report.get("final_recession_m", 0.0))
    material = str(report.get("material", "unknown"))

    severity: Optional[str] = None
    confidence = 0.0
    condition_label = ""

    if burn_through:
        severity, confidence, condition_label = "warn", 0.95, "burn_through"
    elif fraction < 0.20:
        severity = "warn"
        confidence = min(0.92, 0.60 + (0.20 - fraction) * 2.0)
        condition_label = "tps_critically_thin"
    elif fraction < 0.40:
        severity = "advice"
        confidence = min(0.70, 0.40 + (0.40 - fraction))
        condition_label = "tps_warning_thin"
    elif rocket_mass_dry_kg > 0 and mass_loss > 0.5 * rocket_mass_dry_kg:
        severity = "warn"
        confidence = 0.80
        condition_label = "mass_loss_disproportionate"
    else:
        return None

    actions: List[SuggestedAction] = [
        SuggestedAction(
            param_key="thermal.tps_thickness_mm",
            direction=+1.0,
            rationale=(
                "Thicken the TPS layer so the heat shield retains more "
                "margin under the observed heat-flux profile."
            ),
            confidence=confidence,
        ),
    ]
    if material == "carbon-carbon":
        actions.append(
            SuggestedAction(
                param_key="aero.peak_mach_limit",
                direction=-1.0,
                rationale=(
                    "Already on the strongest TPS material "
                    "(carbon-carbon); the next lever is reducing peak "
                    "Mach to lower the stagnation-point heat flux."
                ),
                confidence=confidence,
            )
        )
    else:
        actions.append(
            SuggestedAction(
                param_key="thermal.material_choice",
                direction=+1.0,
                rationale=(
                    f"Upgrade TPS material from {material} toward "
                    "carbon-carbon (strongest in the ladder: cork → "
                    "silica-phenolic → pica → carbon-carbon)."
                ),
                confidence=confidence,
            )
        )

    detail = (
        f"TPS material {material!r} ended the run with "
        f"fraction_remaining={fraction:.2f} (burn-through="
        f"{burn_through}). Final mass loss {mass_loss:.2f} kg, "
        f"nose recession {recession_m * 1000:.1f} mm. "
    )
    if condition_label == "burn_through":
        detail += (
            "The heat shield was completely consumed — in a real "
            "flight the bare structure would be exposed to "
            "hypersonic stagnation heating and the rocket would not "
            "survive. Thicken the TPS and/or reduce the peak Mach."
        )
    elif condition_label == "tps_critically_thin":
        detail += (
            "Less than 20 % of the TPS remains; any contingency "
            "(unplanned attitude excursion, extended cruise) would "
            "exhaust the margin. Thicken the TPS at minimum 20 %, "
            "or upgrade to a higher-temperature material."
        )
    elif condition_label == "tps_warning_thin":
        detail += (
            "The TPS finished in the 20-40 % warning band — "
            "operational but with no headroom. Consider a 10-15 % "
            "thickness bump for the next iteration."
        )
    else:
        detail += (
            f"Mass loss exceeds 50 % of the rocket dry mass "
            f"({rocket_mass_dry_kg:.1f} kg) — the simulator likely "
            "ran with a TPS thickness that was too thin for the "
            "trajectory's heat-flux profile."
        )

    return Failure(
        code="thermal_overload",
        title=(
            "Thermal protection (TPS) overload — "
            f"{condition_label.replace('_', ' ')}"
        ),
        detail=detail,
        severity=severity,
        root_cause="structure",
        confidence=confidence,
        evidence=[
            f"material {material}",
            f"finalMassLossKg {mass_loss:.3f}",
            f"finalRecessionM {recession_m:.4f}",
            f"fractionRemaining {fraction:.3f}",
            f"burnThrough {burn_through}",
            f"conditionLabel {condition_label}",
        ],
        suggested_actions=actions,
    )


# ── Pre-launch / initial conditions rule — J-R9.0-NEW-16 ──────────────
def _extract_launch_conditions(
    frames: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Extract launch conditions from frame[0].

    Returns a dict with wind speed, launch pitch, launch mode, and
    carrier parameters (air-launch only).  Returns ``None`` when the
    frame list is empty — the rule short-circuits before doing any
    further work.  Field names follow the GCS snapshot convention:
    ``wind_ned_0/1/2`` (primary) with ``wind_n/e/d`` as fallback for
    older telemetry formats.
    """
    if not frames:
        return None
    f0 = frames[0]
    wind_n = _safe(f0, "wind_ned_0", 0.0) or _safe(f0, "wind_n", 0.0)
    wind_e = _safe(f0, "wind_ned_1", 0.0) or _safe(f0, "wind_e", 0.0)
    wind_d = _safe(f0, "wind_ned_2", 0.0) or _safe(f0, "wind_d", 0.0)
    wind_speed = (wind_n**2 + wind_e**2 + wind_d**2) ** 0.5

    launch_pitch = _safe(f0, "launch_pitch_deg", None)
    launch_mode = f0.get("launch_mode", "ground")
    carrier_speed = _safe(f0, "carrier_speed_mps", None)
    carrier_alt = _safe(f0, "carrier_altitude_m", None)

    return {
        "wind_speed_mps": wind_speed,
        "wind_n": wind_n,
        "wind_e": wind_e,
        "launch_pitch_deg": launch_pitch,
        "launch_mode": launch_mode,
        "carrier_speed_mps": carrier_speed,
        "carrier_altitude_m": carrier_alt,
    }


# @req SR-DIAG-LAUNCH-001
def _rule_launch_conditions(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect pre-launch / initial conditions outside the safe envelope.

    Checks four orthogonal conditions from frame[0]:

      A. **Wind too strong** — ``|wind_ned|`` > 15 m/s (MIL-STD-1797
         "heavy" threshold for tactical missile launch).
      B. **Launch angle out of band** — ground: [55°, 95°]; air:
         [−10°, +30°].  Mild deviation (within 10° of band edge) →
         ``advice``; strong deviation → ``warn``.
      C. **Carrier speed too low** (air-launch only) —
         ``carrier_speed_mps`` < 100 m/s (safe separation + motor
         ignition minimum).
      D. **Low-altitude air-launch** — ``carrier_altitude_m`` < 300 m
         (insufficient time for pitch-over before ground impact).

    All conditions that fire are aggregated into a single ``Failure``
    with the worst severity among them.  Silent when the log has
    fewer than 5 frames, when frame[0] carries no launch telemetry
    fields (legacy run), or when every condition is within the safe
    band.

    @req SR-DIAG-LAUNCH-001 — Pre-launch condition diagnostic
                              (J-R9.0-NEW-16).
    """
    if len(real_frames) < 5:
        return None

    lc = _extract_launch_conditions(real_frames)
    if lc is None:
        return None

    fired: List[str] = []
    action_items: List[SuggestedAction] = []
    max_severity = "advice"
    max_confidence = 0.0
    detail_parts: List[str] = []

    wind_speed = lc["wind_speed_mps"]
    wind_dir = (
        math.degrees(math.atan2(lc["wind_e"], lc["wind_n"])) % 360
        if wind_speed > 0.1
        else 0.0
    )

    # ── Condition A — Wind too strong ──────────────────────────────────
    if wind_speed > 15.0:
        fired.append("wind_too_strong")
        max_severity = "warn"
        max_confidence = max(max_confidence, 0.85)
        detail_parts.append(
            f"wind speed {wind_speed:.1f} m/s exceeds the 15 m/s "
            "safe limit (MIL-STD-1797 'heavy')"
        )
        action_items.append(
            SuggestedAction(
                param_key="launch.max_wind_speed_mps",
                direction=-1.0,
                rationale=(
                    "Wait for calmer conditions or increase the "
                    "wind tolerance threshold."
                ),
                confidence=0.85,
            )
        )

    # ── Condition B — Launch angle out of band ─────────────────────────
    pitch = lc["launch_pitch_deg"]
    mode = lc["launch_mode"]

    if pitch is not None:
        if mode == "air":
            lo_band, hi_band = -10.0, 30.0
        else:
            lo_band, hi_band = 55.0, 95.0

        deviation = 0.0
        direction = 0.0
        label = ""

        if pitch < lo_band:
            deviation = lo_band - pitch
            direction = +1.0
            label = "launch_angle_too_shallow"
        elif pitch > hi_band:
            deviation = pitch - hi_band
            direction = -1.0
            label = "launch_angle_too_steep"

        if label:
            sev = "warn" if deviation > 10.0 else "advice"
            if sev == "warn":
                max_severity = "warn"
            fired.append(label)
            max_confidence = max(max_confidence, 0.80)
            detail_parts.append(
                f"launch pitch {pitch:.1f}\u00b0 is outside the safe "
                f"band [{lo_band:.0f}\u00b0, {hi_band:.0f}\u00b0] "
                f"(deviation {deviation:.1f}\u00b0)"
            )
            action_items.append(
                SuggestedAction(
                    param_key="launch.pitch_deg",
                    direction=direction,
                    rationale=(
                        f"Adjust launch pitch angle to enter the safe "
                        f"band [{lo_band:.0f}\u00b0, {hi_band:.0f}\u00b0]."
                    ),
                    confidence=0.80,
                )
            )

    # ── Condition C — Carrier speed too low (air-launch only) ──────────
    if mode == "air" and lc["carrier_speed_mps"] is not None:
        if lc["carrier_speed_mps"] < 100.0:
            fired.append("carrier_speed_too_low")
            max_severity = "warn"
            max_confidence = max(max_confidence, 0.75)
            detail_parts.append(
                f"carrier speed {lc['carrier_speed_mps']:.0f} m/s is "
                "below the 100 m/s minimum for safe separation"
            )
            action_items.append(
                SuggestedAction(
                    param_key="launch.carrier_speed_mps",
                    direction=+1.0,
                    rationale=(
                        "Accelerate the carrier aircraft to ensure safe "
                        "separation and motor ignition."
                    ),
                    confidence=0.75,
                )
            )

    # ── Condition D — Low altitude air-launch ──────────────────────────
    if mode == "air" and lc["carrier_altitude_m"] is not None:
        if lc["carrier_altitude_m"] < 300.0:
            fired.append("carrier_altitude_too_low")
            max_severity = "warn"
            max_confidence = max(max_confidence, 0.75)
            detail_parts.append(
                f"carrier altitude {lc['carrier_altitude_m']:.0f} m is "
                "below the 300 m minimum for safe pitch-over"
            )
            action_items.append(
                SuggestedAction(
                    param_key="launch.carrier_altitude_m",
                    direction=+1.0,
                    rationale=(
                        "Climb higher before release to allow time for "
                        "pitch-over and motor ignition before ground "
                        "impact."
                    ),
                    confidence=0.75,
                )
            )

    if not fired:
        return None

    detail = (
        f"Pre-launch condition check detected {len(fired)} issue(s): "
        f"{'; '.join(detail_parts)}. These conditions may have "
        "contributed to the flight failure or degraded performance."
    )

    return Failure(
        code="launch_conditions",
        title="Pre-launch conditions outside safe envelope",
        detail=detail,
        severity=max_severity,
        root_cause="launch",
        confidence=max_confidence,
        evidence=[
            f"windSpeedMps {wind_speed:.1f}",
            f"windDirectionDeg {wind_dir:.0f}",
            f"launchPitchDeg {pitch}",
            f"launchMode {mode}",
            f"carrierSpeedMps {lc['carrier_speed_mps']}",
            f"carrierAltitudeM {lc['carrier_altitude_m']}",
            f"conditionLabel {','.join(fired)}",
        ],
        suggested_actions=action_items,
    )


# ── Structural vibration overload rule — J-R9.0-NEW-17 ─────────────────
def _boost_vibration_metrics(
    frames: List[Dict[str, Any]],
) -> Tuple[float, float, int]:
    """RMS body-rate magnitude and mean dynamic pressure during boost.

    Walks frames where ``phase=="boost"`` and computes:

      * **rms_omega_dps** — RMS of ``sqrt(omega_x² + omega_y² + omega_z²)``
        in deg/s.  Each frame's body-rate magnitude is the Euclidean norm
        of the three ``omega_body_{x,y,z}`` channels (rad/s from the EKF,
        converted to deg/s).  Missing channels are treated as zero so
        pre-R11 logs without body-rate telemetry yield ``rms_omega = 0``
        and the rule stays silent.  NOTE: this is a true RMS of a
        non-negative magnitude, NOT a standard deviation σ (RMS = σ only
        for a zero-mean signal — Zarchan Ch.4); read it as "typical
        body-rate level", not "spread about the mean".
      * **mean_q_pa** — arithmetic mean of ``dynamic_pressure`` (Pa) over
        the same window.  Falls back to the ``q`` key when
        ``dynamic_pressure`` is absent (backward compat with earlier
        frame schemas).
      * **boost_frame_count** — number of boost-phase frames considered.

    Returns ``(0.0, 0.0, 0)`` when no boost frames exist — the rule
    short-circuits before doing any further work.
    """
    boost = [f for f in frames if f.get("phase") == "boost"]
    n = len(boost)
    if n == 0:
        return 0.0, 0.0, 0

    sum_omega_sq = 0.0
    sum_q = 0.0
    for f in boost:
        ox = _safe(f, "omega_body_x")
        oy = _safe(f, "omega_body_y")
        oz = _safe(f, "omega_body_z")
        mag_dps = math.degrees(math.sqrt(ox * ox + oy * oy + oz * oz))
        sum_omega_sq += mag_dps * mag_dps

        q = _safe(f, "dynamic_pressure") or _safe(f, "q")
        sum_q += q

    rms_omega = math.sqrt(sum_omega_sq / n)
    mean_q = sum_q / n
    return rms_omega, mean_q, n


# @req SR-DIAG-VIBRATION-001
def _rule_vibration_overload(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect excessive body-rate vibrations correlated with high dynamic
    pressure during the boost phase.

    High body-rate RMS during the max-Q / transonic window is the
    structural-vibration signature: the airframe is flexing under aero
    load. A stiff rocket at the same dynamic pressure shows low omega;
    a floppy rocket at low Q also shows low omega (no excitation source).
    The combination of BOTH high omega AND high Q is required to
    attribute the vibration to structural compliance under aero loading.

    Conditions (evaluated in order, first match wins):

      A. ``rms_omega > 5.0 deg/s AND mean_q > 50 kPa`` → ``warn``
         with confidence ``min(0.90, 0.50 + 0.04 * rms_omega)``.
      B. ``rms_omega > 3.0 deg/s AND mean_q > 30 kPa`` → ``advice``
         with confidence ``min(0.70, 0.40 + 0.03 * rms_omega)``.

    Silent when:
      * Boost phase has fewer than 20 frames (too short for RMS to be
        meaningful — at 20 Hz that's 1 s of data).
      * Body-rate fields (``omega_body_{x,y,z}``) are absent on all
        frames (legacy pre-R11 telemetry).
      * Both omega and Q are within the safe bands.

    Signature (vs the existing structure-domain rules):
      * ``_rule_thermal_overload`` measures TPS ablation — thermal, not
        mechanical.
      * ``_rule_overspeed_q_overshoot`` measures Q overshoot relative to
        expected — energetics, not structural vibration.
      * THIS rule measures body-rate vibration correlated with aero
        loading — a mechanical-structural channel the other rules are
        blind to.

    @req SR-DIAG-VIBRATION-001 — Detect structural vibration overload
                                  during boost (J-R9.0-NEW-17).
    """
    rms_omega, mean_q, n_boost = _boost_vibration_metrics(real_frames)

    if n_boost < 20:
        return None

    severity: Optional[str] = None
    confidence = 0.0
    condition_label = ""

    if rms_omega > 5.0 and mean_q > 50_000.0:
        severity = "warn"
        confidence = min(0.90, 0.50 + 0.04 * rms_omega)
        condition_label = "high_vibration_high_q"
    elif rms_omega > 3.0 and mean_q > 30_000.0:
        severity = "advice"
        confidence = min(0.70, 0.40 + 0.03 * rms_omega)
        condition_label = "moderate_vibration_moderate_q"
    else:
        return None

    return Failure(
        code="vibration_overload",
        title="Structural vibration overload during boost",
        detail=(
            f"Boost-phase body-rate RMS was {rms_omega:.1f} deg/s with "
            f"mean dynamic pressure {mean_q:.0f} Pa "
            f"({mean_q / 1000:.1f} kPa) over {n_boost} frames. "
            "The combination of elevated angular-rate vibration AND "
            "high aero loading is the signature of an airframe flexing "
            "under transonic / max-Q stress. Stiffen the structure "
            "and/or reduce roll-inducing fin cant to lower the "
            "excitation source."
        ),
        severity=severity,
        root_cause="structure",
        confidence=confidence,
        evidence=[
            f"rmsOmegaDps {rms_omega:.2f}",
            f"meanDynamicPressurePa {mean_q:.0f}",
            f"boostFrameCount {n_boost}",
            f"conditionLabel {condition_label}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="structure.stiffness_factor",
                direction=+1.0,
                rationale=(
                    "Increase the airframe stiffness factor to raise the "
                    "first bending-mode frequency above the aero "
                    "excitation band."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="aero.fin_cant_angle_deg",
                direction=-1.0,
                rationale=(
                    "Reduce the fin cant angle to lower roll-rate "
                    "excitation — cant-induced roll couples into "
                    "pitch/yaw vibration via cross-axis inertia."
                ),
                confidence=confidence,
            ),
        ],
    )


def _rule_comms_dropout(
    real: FlightAnalysis,
    expected: FlightAnalysis,
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    events=None,
    **kwargs,
) -> Optional[Failure]:
    """Detect telemetry communication dropout during flight.

    Three complementary signals, any of which can fire the rule:

      A. **Frozen telemetry** — ≥ 5 consecutive boost/coast frames where
         BOTH speed AND altitude are exactly identical to the previous
         frame. A physical rocket cannot hold both channels constant for
         that many frames at any telemetry rate; frozen data means the
         ground station is replaying stale values because no new packets
         arrived.
      B. **Sudden zero / NaN** — speed or altitude jumps to zero or NaN
         mid-flight (not at the start or end of the log, where zero is
         normal). This is the classic link-loss artefact: the GCS fills
         missing fields with zero or the parser leaves NaN.
      C. **High frozen ratio** — even without a single long run, if > 10 %
         of ALL frames are frozen (identical speed+alt to predecessor)
         the link is intermittent enough to warrant a comms advisory.

    Confidence scales with the frozen-frame count: base 0.40, +0.10 per
    5 frozen frames, capped at 0.85.

    @req SR-DIAG-COMMS-001 — Telemetry communication dropout detection
                              (J-R9.0-NEW-18).
    """
    n = len(real_frames)
    if n < 10:
        return None

    frozen_count = 0
    max_frozen_run = 0
    current_run = 0
    sudden_zero_count = 0

    for i in range(1, n):
        prev = real_frames[i - 1]
        cur = real_frames[i]
        phase = cur.get("phase", "")

        prev_speed = _safe(prev, "speed")
        prev_alt = _safe(prev, "alt")
        cur_speed = _safe(cur, "speed")
        cur_alt = _safe(cur, "alt")

        cur_speed_nan = cur.get("speed") is not None and (
            isinstance(cur.get("speed"), float) and math.isnan(cur.get("speed"))
        )
        cur_alt_nan = cur.get("alt") is not None and (
            isinstance(cur.get("alt"), float) and math.isnan(cur.get("alt"))
        )

        if phase in ("boost", "coast"):
            if cur_speed == prev_speed and cur_alt == prev_alt:
                current_run += 1
                if current_run >= 5:
                    frozen_count += 1
                    if current_run > max_frozen_run:
                        max_frozen_run = current_run
            else:
                current_run = 0

        is_mid_flight = 3 <= i <= n - 3
        if is_mid_flight and phase in ("boost", "coast"):
            if (cur_speed == 0.0 and prev_speed > 10.0) or cur_speed_nan:
                sudden_zero_count += 1
            if (cur_alt == 0.0 and prev_alt > 10.0) or cur_alt_nan:
                sudden_zero_count += 1

    frozen_ratio = frozen_count / max(n - 1, 1)

    has_frozen_run = max_frozen_run >= 5
    has_sudden_zero = sudden_zero_count > 0
    has_high_ratio = frozen_ratio > 0.10

    if not (has_frozen_run or has_sudden_zero or has_high_ratio):
        return None

    confidence = min(0.85, 0.40 + 0.10 * (frozen_count / 5.0))
    if has_sudden_zero:
        confidence = min(0.85, confidence + 0.05 * sudden_zero_count)

    severity = "warn" if confidence > 0.60 else "advice"

    detail_parts = []
    if has_frozen_run:
        detail_parts.append(
            f"longest frozen run {max_frozen_run} consecutive frames"
        )
    if has_sudden_zero:
        detail_parts.append(
            f"{sudden_zero_count} sudden zero/NaN event(s) mid-flight"
        )
    if has_high_ratio:
        detail_parts.append(
            f"frozen frame ratio {frozen_ratio * 100:.1f}% (> 10% threshold)"
        )

    return Failure(
        code="comms_dropout",
        title="Telemetry communication dropout detected",
        detail=(
            f"Telemetry shows signs of communication loss: "
            f"{'; '.join(detail_parts)}. Total frozen frames: "
            f"{frozen_count}, total frames: {n}. "
            "Frozen telemetry means the ground station received no new "
            "packets and replayed stale values. Check antenna placement, "
            "telemetry frequency band, RF shielding, and link budget."
        ),
        severity=severity,
        root_cause="comms",
        confidence=confidence,
        evidence=[
            f"frozenFrameCount {frozen_count}",
            f"maxFrozenRun {max_frozen_run}",
            f"frozenRatio {frozen_ratio:.3f}",
            f"suddenZeroCount {sudden_zero_count}",
            f"totalFrames {n}",
        ],
        suggested_actions=[
            SuggestedAction(
                param_key="comms.telemetry_rate_hz",
                direction=+1.0,
                rationale=(
                    "Increase the telemetry transmission rate so the "
                    "ground station receives more packets per second and "
                    "brief dropouts produce fewer frozen frames."
                ),
                confidence=confidence,
            ),
            SuggestedAction(
                param_key="comms.dropout_threshold_frames",
                direction=-1.0,
                rationale=(
                    "Lower the dropout detection threshold so the GCS "
                    "flags communication loss earlier and can trigger "
                    "store-and-forward sooner."
                ),
                confidence=confidence * 0.8,
            ),
        ],
    )


_RULES = (
    _rule_underperformance_propulsion,
    _rule_underperformance_aero,
    _rule_pitch_drift_gnc,
    _rule_overspeed_q_overshoot,
    _rule_premature_burnout,
    _rule_wind_disturbance,        # R9.0.1 — yields root_cause="wind"
    _rule_sensor_disagreement,     # R9.0.2 — yields root_cause="sensor"
    _rule_actuator_saturation,     # R9.0.3 — yields root_cause="actuator"
    _rule_software_fault,          # R9.0.4 — yields root_cause="software"
    _rule_air_breathing_unstart,   # J-R9.0.5 — yields root_cause="propulsion" (code="air_breathing_unstart")
    _rule_seeker_lock_loss,        # J-R11.8.4 — yields root_cause="seeker"
    _rule_clutter_overwhelm,       # J-R11.8.4 — yields root_cause="seeker"
    _rule_gimbal_stall,            # J-R9.0-NEW — yields root_cause="seeker" (code="gimbal_stall")
    _rule_dsmac_fix_quality,       # J-R9.0-NEW-14 — yields root_cause="seeker" (code="dsmac_fix_quality")
    _rule_thermal_overload,        # J-R9.0-NEW-15 — yields root_cause="structure" (code="thermal_overload")
    _rule_launch_conditions,       # J-R9.0-NEW-16 — yields root_cause="launch" (code="launch_conditions")
    _rule_vibration_overload,      # J-R9.0-NEW-17 — yields root_cause="structure" (code="vibration_overload")
    _rule_comms_dropout,           # J-R9.0-NEW-18 — yields root_cause="comms" (code="comms_dropout")
)


# ── J-GS.2.8 — Tuning-state diagnostic rules ──────────────────────────────
# Sibling tuple to ``_RULES``. Unlike a failure rule which takes
# (real_analysis, expected_analysis, real_frames, expected_frames) and
# returns ``Optional[Failure]``, a tuning-state rule takes
# (diagnostic_data, current_tuning) and returns a JSON-friendly dict that
# the UI surfaces alongside the failure list — it explains how the
# operator's tuning choices are CURRENTLY shaping the run, not whether
# the run met its KPIs. Kept in a SEPARATE registry because the
# signatures + return types differ and ``diagnose()`` would otherwise
# silently swallow the dict (Rule #13).
def _rule_gain_schedule_per_cell_effect(
    diagnostic_data: Dict[str, Any],
    current_tuning: Dict[str, Any],
) -> Dict[str, Any]:
    """J-GS.2.8 — Describe how ``gnc.gain_schedule_per_cell_scale`` is
    shaping the active schedule.

    Parameters
    ----------
    diagnostic_data:
        A ``DiagnosticReport.to_dict()``-shaped dict (unused today; kept in
        the signature so future variants can correlate per-cell choices
        with the failure list — e.g. flag a heavily-perturbed cell that
        sits inside the boost-phase window).
    current_tuning:
        The operator's tuning state, e.g. ``{"gnc.gain_schedule_per_cell_scale":
        [1.0, 1.4, 0.9, 1.0], ...}``.

    Returns
    -------
    A dict with at least ``active: bool`` and ``summary: str``. When the
    per-cell knob is active the dict additionally carries
    ``top_modified_cells`` (top-3 by |scale - 1|, Rule #38 honesty —
    surfaces SPECIFIC cells, not just aggregates) and ``anchor_count``.
    Non-list / unset / all-1.0 inputs return ``active: False`` with an
    explanatory summary so the UI knows to label the heatmap "as-designed".
    """
    scale = current_tuning.get("gnc.gain_schedule_per_cell_scale")
    if scale is None:
        return {
            "active": False,
            "summary": "per-cell scale not set (using as-designed gains)",
        }
    if not isinstance(scale, list):
        return {
            "active": False,
            "summary": (
                "per-cell scale present but not a list "
                f"(got {type(scale).__name__}); treated as inactive"
            ),
        }
    if not scale:
        return {
            "active": False,
            "summary": "per-cell scale set to empty list (treated as inactive)",
        }
    if all(abs(float(s) - 1.0) < 1e-9 for s in scale):
        return {
            "active": False,
            "summary": "per-cell scale set but all values = 1.0 (passthrough)",
            "anchor_count": len(scale),
        }
    # Rank cells by absolute deviation from unity — the engineer wants to
    # know which (Mach, altitude) anchors have been perturbed the most.
    floats = [float(s) for s in scale]
    with_delta = [(i, s, abs(s - 1.0)) for i, s in enumerate(floats)]
    with_delta.sort(key=lambda x: -x[2])
    top_3 = [
        {"cell_index": i, "scale": s, "delta_from_1": d}
        for i, s, d in with_delta[:3]
    ]
    return {
        "active": True,
        "summary": (
            f"per-cell scale active: min={min(floats):.3f}, "
            f"max={max(floats):.3f}, "
            f"mean={sum(floats) / len(floats):.3f}"
        ),
        "top_modified_cells": top_3,
        "anchor_count": len(floats),
    }


_TUNING_DIAGNOSTIC_RULES = (
    _rule_gain_schedule_per_cell_effect,  # J-GS.2.8 — per-cell gain-schedule knob
)


# ── Public API ────────────────────────────────────────────────────────────
def diagnose(
    real_frames: List[Dict[str, Any]],
    expected_frames: List[Dict[str, Any]],
    rocket_id: Optional[str] = None,
) -> DiagnosticReport:
    """Compare a real-flight log against an expected (nominal) trajectory.

    Returns a structured report of metric deltas, per-phase deviations,
    and classified failures (with suggested-action tuples ready for the
    `tuning.py` patch generator).

    When *rocket_id* is provided, queries flight history for recurring
    failure patterns — any root_cause that appeared in ≥3 consecutive
    prior flights of the same rocket gets ``recurring=True`` and a +20%
    confidence boost (J-R9.4.3).
    """
    real = analyse(real_frames)
    expected = analyse(expected_frames)
    real_events = extract_events(real_frames)

    metric_keys = (
        ("peakAltitudeM", real.peak_altitude_m, expected.peak_altitude_m),
        ("apogeeT", real.apogee_t_s, expected.apogee_t_s),
        ("maxSpeedMps", real.max_speed_mps, expected.max_speed_mps),
        ("maxG", real.max_g, expected.max_g),
        ("maxQpa", real.max_q_pa, expected.max_q_pa),
        ("maxPitchDevDeg", real.max_pitch_dev_deg, expected.max_pitch_dev_deg),
        ("rmsPitchDevDeg", real.rms_pitch_dev_deg, expected.rms_pitch_dev_deg),
        ("boostDurationS", real.boost_duration_s, expected.boost_duration_s),
        ("coastDurationS", real.coast_duration_s, expected.coast_duration_s),
        ("impulseProxy", real.impulse_proxy, expected.impulse_proxy),
    )
    metrics: List[MetricDelta] = []
    for key, r, e in metric_keys:
        if r is None or e is None:
            metrics.append(MetricDelta(key, r, e, None, None))
            continue
        metrics.append(
            MetricDelta(
                key=key,
                real=r,
                expected=e,
                delta=r - e,
                delta_pct=_delta_pct(r, e),
            )
        )

    phases: List[PhaseDelta] = []
    for ph in ("boost", "coast", "apogee", "terminal"):
        rd, ra, rs = _phase_stats(real_frames, ph)
        ed, ea, es = _phase_stats(expected_frames, ph)
        if rd == 0 and ed == 0:
            continue
        phases.append(
            PhaseDelta(
                phase=ph,
                real_duration_s=rd,
                expected_duration_s=ed,
                real_peak_alt=ra,
                expected_peak_alt=ea,
                real_peak_speed=rs,
                expected_peak_speed=es,
            )
        )

    failures: List[Failure] = []
    for rule in _RULES:
        try:
            f = rule(real, expected, real_frames, expected_frames, events=real_events)
        except TypeError:
            f = rule(real, expected, real_frames, expected_frames)
        if f is not None:
            failures.append(f)

    if rocket_id and failures:
        try:
            from m13_py.server.flight_history import list_flights
            history = list_flights(rocket_id=rocket_id, limit=50)
            if len(history) >= 3:
                history_dicts = [
                    {"root_causes": e.root_causes, "worst_root_cause": e.worst_root_cause,
                     "worst_confidence": e.worst_confidence}
                    for e in history
                ]
                from m13_py.server.cross_flight_analyzer import analyze_flight_history
                report = analyze_flight_history(history_dicts)
                recurring_causes = {
                    p.root_cause: p.consecutive_count
                    for p in report.patterns
                    if p.consecutive_count >= 3
                }
                for f in failures:
                    if f.root_cause in recurring_causes:
                        f.recurring = True
                        f.recurring_count = recurring_causes[f.root_cause]
                        f.confidence = min(1.0, f.confidence + 0.20)
        except Exception:
            logger.exception("diagnostic rule failed")

    if not failures:
        summary = "Real flight matched the expected trajectory within tolerances."
    else:
        worst = max(failures, key=lambda f: f.confidence)
        summary = (
            f"Primary cause: {worst.title} ({worst.root_cause}, "
            f"confidence {worst.confidence * 100:.0f} %)."
        )

    return DiagnosticReport(
        sample_count_real=len(real_frames),
        sample_count_expected=len(expected_frames),
        metrics=metrics,
        phases=phases,
        failures=failures,
        summary=summary,
        events=[{"kind": e.kind, "t": e.t, "severity": e.severity, "detail": e.detail, "metadata": e.metadata} for e in real_events],
    )
