"""Post-flight analysis (DESIGN_VISION §10.2 — intelligent log mining).

Stateless module that turns a finished flight's black-box CSV into:

  • **KPIs**     — peak altitude, max speed, apogee time, total impulse, etc.
  • **Phases**   — start/end timestamps for boost / coast / apogee / terminal.
  • **Deviations** — windows where the vehicle drifted from its ideal vertical
    trajectory or exceeded comfort bands on |g|, dynamic pressure, etc.
  • **Recommendations** — natural-language tuning suggestions keyed to the
    deviations (gain bumps, schedule shifts, fin-trim hints).

The recommendations engine is intentionally rule-based for now — no ML model
or LLM call. Each rule is auditable, can be unit-tested, and runs in a few
milliseconds even on multi-thousand-frame logs. We can layer a learned model
on top later (Phase 6) without changing the API surface.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Recommendation:
    severity: str   # "info" | "advice" | "warn"
    title: str
    detail: str
    action: Optional[str] = None  # e.g. "increase pitch_rate gain by 8 %"
    tags: List[str] = field(default_factory=list)


@dataclass
class FlightAnalysis:
    sample_count: int
    duration_s: float
    peak_altitude_m: float
    apogee_t_s: Optional[float]
    max_speed_mps: float
    max_g: float
    max_q_pa: float
    max_pitch_dev_deg: float       # max |pitch − 90°| during boost
    boost_duration_s: Optional[float]
    coast_duration_s: Optional[float]
    impulse_proxy: float           # ∫|v| · phase=boost dt — proxies total impulse
    # RMS of the |pitch − 90°| DEVIATION over boost — i.e. √(mean(dev²)).
    # This is a true RMS, NOT a standard deviation σ: the deviation is a
    # non-zero-mean magnitude, so RMS = √(σ² + mean²) ≥ σ (they coincide only
    # for a zero-mean signal — Zarchan Ch.4). Read it as "typical pitch error",
    # not "spread about the mean pitch error".
    rms_pitch_dev_deg: float
    phase_timeline: List[Dict[str, Any]]
    recommendations: List[Recommendation]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sampleCount": self.sample_count,
            "durationS": self.duration_s,
            "peakAltitudeM": self.peak_altitude_m,
            "apogeeT": self.apogee_t_s,
            "maxSpeedMps": self.max_speed_mps,
            "maxG": self.max_g,
            "maxQpa": self.max_q_pa,
            "maxPitchDevDeg": self.max_pitch_dev_deg,
            "boostDurationS": self.boost_duration_s,
            "coastDurationS": self.coast_duration_s,
            "impulseProxy": self.impulse_proxy,
            "rmsPitchDevDeg": self.rms_pitch_dev_deg,
            "phaseTimeline": self.phase_timeline,
            "recommendations": [
                {
                    "severity": r.severity,
                    "title": r.title,
                    "detail": r.detail,
                    "action": r.action,
                    "tags": r.tags,
                }
                for r in self.recommendations
            ],
        }


# ── Helpers ────────────────────────────────────────────────────────────────
def _safe(d: Dict[str, Any], key: str, default: float = 0.0) -> float:
    v = d.get(key)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _phase_windows(frames: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compress the per-frame phase column into [{phase, t0, t1}, ...]."""
    if not frames:
        return []
    out: List[Dict[str, Any]] = []
    cur = frames[0].get("phase", "pre_launch")
    t0 = _safe(frames[0], "t")
    for f in frames[1:]:
        p = f.get("phase", cur)
        if p != cur:
            out.append({"phase": cur, "t0": t0, "t1": _safe(f, "t")})
            cur = p
            t0 = _safe(f, "t")
    out.append({"phase": cur, "t0": t0, "t1": _safe(frames[-1], "t")})
    return out


# ── Recommendation rules ───────────────────────────────────────────────────
def _rule_pitch_deviation(an: FlightAnalysis) -> Optional[Recommendation]:
    """Excessive pitch deviation during boost suggests under-damped GNC."""
    if an.max_pitch_dev_deg < 5.0:
        return None
    if an.max_pitch_dev_deg > 15.0:
        return Recommendation(
            severity="warn",
            title="Large pitch excursion during boost",
            detail=(
                f"Peak |pitch − 90°| = {an.max_pitch_dev_deg:.1f}°, RMS "
                f"{an.rms_pitch_dev_deg:.1f}°. The autopilot is under-"
                "damped or the wind disturbance exceeded the gain schedule's "
                "design envelope."
            ),
            action="Increase pitch-rate damping by 12–20 % and re-run a Monte-Carlo with σ_wind = 6 m/s.",
            tags=["gnc", "tuning", "boost"],
        )
    return Recommendation(
        severity="advice",
        title="Mild pitch oscillation",
        detail=(
            f"Peak |pitch − 90°| = {an.max_pitch_dev_deg:.1f}°. Within "
            "tolerance but worth a Bode-margin check next iteration."
        ),
        action="Add 3–5 % rate damping if the trend persists across runs.",
        tags=["gnc", "tuning"],
    )


def _rule_max_q_overshoot(an: FlightAnalysis) -> Optional[Recommendation]:
    if an.max_q_pa < 30_000.0:
        return None
    if an.max_q_pa > 80_000.0:
        return Recommendation(
            severity="warn",
            title="Dynamic pressure exceeds vehicle envelope",
            detail=(
                f"Peak dyn-Q = {an.max_q_pa:.0f} Pa above the 80 kPa hull "
                "spec. Structural margin is at risk."
            ),
            action="Throttle the boost phase (TVC + 8 % drag-shape) or reduce launch elevation by 2°.",
            tags=["aero", "structural"],
        )
    return Recommendation(
        severity="info",
        title="Dynamic pressure within envelope",
        detail=f"Peak dyn-Q = {an.max_q_pa:.0f} Pa. Comfortable margin.",
        tags=["aero"],
    )


def _rule_apogee_consistency(an: FlightAnalysis) -> Optional[Recommendation]:
    if an.apogee_t_s is None or an.peak_altitude_m < 100.0:
        return None
    # Heuristic: tactical preset ought to clear ~12 km. If peak < 60 % of that
    # while burn duration looks normal, propellant load or thrust-curve scaling
    # may be off.
    if an.peak_altitude_m < 6_000.0 and (an.boost_duration_s or 0) > 4.0:
        return Recommendation(
            severity="advice",
            title="Apogee well below preset target",
            detail=(
                f"Peak altitude {an.peak_altitude_m:.0f} m vs the "
                "single-stage tactical preset's nominal 12–14 km."
            ),
            action="Verify mass-schedule.json wet/dry masses and the thrust-curve burn time.",
            tags=["propulsion"],
        )
    return None


def _rule_g_overload(an: FlightAnalysis) -> Optional[Recommendation]:
    if an.max_g < 8.0:
        return None
    if an.max_g > 16.0:
        return Recommendation(
            severity="warn",
            title="g-load exceeded comfort band",
            detail=f"Peak |g| = {an.max_g:.1f}. Avionics / payload limits may be at risk.",
            action="Raise the launch initial-pitch by 1° to soften the boost rotation.",
            tags=["loads"],
        )
    return None


def _rule_short_coast(an: FlightAnalysis) -> Optional[Recommendation]:
    if an.coast_duration_s is None or an.boost_duration_s is None:
        return None
    if an.coast_duration_s < 0.4 * (an.boost_duration_s or 1):
        return Recommendation(
            severity="advice",
            title="Coast phase short",
            detail=(
                f"Coast = {an.coast_duration_s:.1f} s vs boost = "
                f"{an.boost_duration_s:.1f} s. Energy is being shed before apogee."
            ),
            action="Inspect drag-coefficient table around Mach 1.0–1.6 for over-prediction.",
            tags=["aero"],
        )
    return None


_RULES = (
    _rule_pitch_deviation,
    _rule_max_q_overshoot,
    _rule_apogee_consistency,
    _rule_g_overload,
    _rule_short_coast,
)


# ── Public API ─────────────────────────────────────────────────────────────
def analyse(frames: List[Dict[str, Any]]) -> FlightAnalysis:
    """Compute the analysis report from a list of telemetry frames.

    Frames are expected to follow the GCS TelemetryFrame schema (see
    `gcs.TelemetryFrame`). Missing keys default to 0.0.
    """
    if not frames:
        return FlightAnalysis(
            sample_count=0,
            duration_s=0.0,
            peak_altitude_m=0.0,
            apogee_t_s=None,
            max_speed_mps=0.0,
            max_g=0.0,
            max_q_pa=0.0,
            max_pitch_dev_deg=0.0,
            boost_duration_s=None,
            coast_duration_s=None,
            impulse_proxy=0.0,
            rms_pitch_dev_deg=0.0,
            phase_timeline=[],
            recommendations=[],
        )

    duration = _safe(frames[-1], "t") - _safe(frames[0], "t")
    peak_alt = max(_safe(f, "alt") for f in frames)
    apogee_t: Optional[float] = next(
        (_safe(f, "t") for f in frames if _safe(f, "alt") == peak_alt), None,
    )
    max_speed = max(_safe(f, "speed") for f in frames)
    max_g = max(abs(_safe(f, "g", 1.0)) for f in frames)
    max_q = max(_safe(f, "q") for f in frames)

    # Pitch deviation only meaningful during boost (vehicle is actively
    # commanded). The default body-axis pitch is 90° vertical.
    boost_frames = [f for f in frames if f.get("phase") == "boost"]
    pitch_devs = [abs(_safe(f, "pitch") - 90.0) for f in boost_frames]
    max_pitch_dev = max(pitch_devs) if pitch_devs else 0.0
    rms_pitch_dev = (
        (sum(d * d for d in pitch_devs) / len(pitch_devs)) ** 0.5
        if pitch_devs
        else 0.0
    )

    timeline = _phase_windows(frames)
    boost = next((p for p in timeline if p["phase"] == "boost"), None)
    coast = next((p for p in timeline if p["phase"] == "coast"), None)

    boost_dur = (boost["t1"] - boost["t0"]) if boost else None
    coast_dur = (coast["t1"] - coast["t0"]) if coast else None

    # Impulse proxy: ∫speed dt over boost (units m, monotonic with total impulse
    # for a fixed mass schedule — useful for run-to-run comparison).
    impulse = 0.0
    last_t = None
    for f in boost_frames:
        t = _safe(f, "t")
        v = _safe(f, "speed")
        if last_t is not None:
            impulse += v * (t - last_t)
        last_t = t

    an = FlightAnalysis(
        sample_count=len(frames),
        duration_s=duration,
        peak_altitude_m=peak_alt,
        apogee_t_s=apogee_t,
        max_speed_mps=max_speed,
        max_g=max_g,
        max_q_pa=max_q,
        max_pitch_dev_deg=max_pitch_dev,
        boost_duration_s=boost_dur,
        coast_duration_s=coast_dur,
        impulse_proxy=impulse,
        rms_pitch_dev_deg=rms_pitch_dev,
        phase_timeline=timeline,
        recommendations=[],
    )

    # Run rules and collect non-None recommendations.
    for rule in _RULES:
        rec = rule(an)
        if rec is not None:
            an.recommendations.append(rec)

    return an
