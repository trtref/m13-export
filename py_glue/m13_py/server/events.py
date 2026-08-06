"""R9.1.1 — Flight event extraction engine.

Extracts discrete, timestamped events from telemetry frame logs.
Each extractor scans the frame sequence for a specific physical
phenomenon (burnout, Mach crossing, max-Q, apogee, phase change,
staging separation) and returns zero or more ``FlightEvent`` records.

The public entry point is ``extract_events(frames)`` which runs every
registered extractor and returns a time-sorted list.

@req SR-EVENTS-001
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class FlightEvent:
    kind: str
    t: float
    severity: str
    detail: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _safe(d: Dict[str, Any], key: str, default: float = 0.0) -> float:
    v = d.get(key)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _extract_burnout(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    for i in range(1, len(frames)):
        prev_thrust = _safe(frames[i - 1], "thrust")
        cur_thrust = _safe(frames[i], "thrust")
        if prev_thrust > 50.0 and cur_thrust <= 50.0:
            t = _safe(frames[i], "t")
            speed = _safe(frames[i], "speed")
            return [FlightEvent(
                kind="burnout",
                t=t,
                severity="info",
                detail=f"Burnout at t={t:.2f}s, speed={speed:.1f} m/s",
                metadata={
                    "thrust_before": prev_thrust,
                    "speed_at_burnout": speed,
                },
            )]
    return []


# ISA sea-level speed of sound: a = sqrt(gamma * R * T0)
#   = sqrt(1.4 * 287.053 J/kg/K * 288.15 K) = 340.29 m/s.
# Last-resort fallback ONLY — it runs solely for legacy black-boxes
# recorded before `mach` / `speed_of_sound` were persisted (see
# `flight_state.BlackBoxWriter.HEADERS`). Every current flight carries the
# plant-computed `mach`, so this constant never touches a fresh log. It
# matches `SnapshotOut.speed_of_sound`'s ISA default and replaces the old
# 343.0 constant, which was neither ISA sea-level (340.29) nor
# altitude-aware — a Rule #108 cross-subsystem physical-model divergence
# that made a "Mach 1" event at 10 km fire ~14.5% too late.
_ISA_SEA_LEVEL_SPEED_OF_SOUND_MPS = 340.29


def _frame_mach(frame: Dict[str, Any]) -> float:
    """Mach number for one telemetry frame, preferring the plant's truth.

    Rule #108 (Physical-Truth Single-Source): the simulator's atmosphere
    model already computes Mach authoritatively; this reader consumes that
    value instead of re-deriving it. Priority:

      1. ``mach`` — the plant's own |v_air| / a(h). Persisted for every
         current flight, so this is the normal path.
      2. ``speed`` / ``speed_of_sound`` — the altitude-correct a(h) taken
         from the same plant snapshot; used if only that pair survived.
      3. ``speed`` / ISA sea-level a — declared legacy fallback for old
         black-boxes that carry neither field.
    """
    mach = _safe(frame, "mach", -1.0)
    if mach > 0.0:
        return mach
    speed_of_sound = _safe(frame, "speed_of_sound", 0.0)
    if speed_of_sound <= 0.0:
        speed_of_sound = _ISA_SEA_LEVEL_SPEED_OF_SOUND_MPS
    return _safe(frame, "speed") / speed_of_sound


def _extract_mach_crossings(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    for i in range(1, len(frames)):
        prev_mach = _frame_mach(frames[i - 1])
        cur_mach = _frame_mach(frames[i])
        if prev_mach < 1.0 <= cur_mach:
            t = _safe(frames[i], "t")
            events.append(FlightEvent(
                kind="mach_crossing",
                t=t,
                severity="info",
                detail=f"Mach 1 crossed upward at t={t:.2f}s (M={cur_mach:.2f})",
                metadata={"direction": "up", "mach_number": cur_mach},
            ))
        elif prev_mach >= 1.0 > cur_mach:
            t = _safe(frames[i], "t")
            events.append(FlightEvent(
                kind="mach_crossing",
                t=t,
                severity="info",
                detail=f"Mach 1 crossed downward at t={t:.2f}s (M={cur_mach:.2f})",
                metadata={"direction": "down", "mach_number": cur_mach},
            ))
    return events


def _extract_max_q(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    if not frames:
        return []
    best_idx = 0
    best_q = _safe(frames[0], "q")
    for i in range(1, len(frames)):
        q = _safe(frames[i], "q")
        if q > best_q:
            best_q = q
            best_idx = i
    if best_q <= 0.0:
        return []
    f = frames[best_idx]
    t = _safe(f, "t")
    alt = _safe(f, "alt")
    return [FlightEvent(
        kind="max_q",
        t=t,
        severity="info",
        detail=f"Max-Q {best_q:.0f} Pa at t={t:.2f}s, alt={alt:.0f} m",
        metadata={"q_pa": best_q, "alt_m": alt},
    )]


def _extract_apogee(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    if not frames:
        return []
    best_idx = 0
    best_alt = _safe(frames[0], "alt")
    for i in range(1, len(frames)):
        alt = _safe(frames[i], "alt")
        if alt > best_alt:
            best_alt = alt
            best_idx = i
    if best_alt <= 0.0:
        return []
    f = frames[best_idx]
    t = _safe(f, "t")
    speed = _safe(f, "speed")
    return [FlightEvent(
        kind="apogee",
        t=t,
        severity="info",
        detail=f"Apogee {best_alt:.0f} m at t={t:.2f}s",
        metadata={"alt_m": best_alt, "speed_mps": speed},
    )]


def _extract_phase_transitions(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    for i in range(1, len(frames)):
        prev_phase = frames[i - 1].get("phase", "")
        cur_phase = frames[i].get("phase", "")
        if prev_phase != cur_phase and cur_phase:
            t = _safe(frames[i], "t")
            events.append(FlightEvent(
                kind="phase_transition",
                t=t,
                severity="info",
                detail=f"Phase {prev_phase} → {cur_phase} at t={t:.2f}s",
                metadata={"from_phase": prev_phase, "to_phase": cur_phase},
            ))
    return events


def _extract_separation(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    n = len(frames)
    i = 0
    while i < n:
        g = _safe(frames[i], "g")
        if g > 10.0:
            peak_g = g
            peak_idx = i
            j = i + 1
            while j < n and j - i < 5:
                gj = _safe(frames[j], "g")
                if gj > peak_g:
                    peak_g = gj
                if gj < 2.0:
                    t = _safe(frames[peak_idx], "t")
                    events.append(FlightEvent(
                        kind="separation",
                        t=t,
                        severity="warn",
                        detail=f"Staging separation at t={t:.2f}s, peak {peak_g:.1f} g",
                        metadata={
                            "peak_g": peak_g,
                            "duration_frames": j - i + 1,
                        },
                    ))
                    i = j + 1
                    break
                j += 1
            else:
                i = j
                continue
            continue
        i += 1
    return events


def _extract_fin_saturation(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    streak_start = -1
    streak_count = 0
    peak_dev = 0.0
    for i, f in enumerate(frames):
        if f.get("phase", "") != "boost":
            if streak_count >= 3:
                events.append(FlightEvent(
                    kind="fin_saturation",
                    t=_safe(frames[streak_start], "t"),
                    severity="warn",
                    detail=f"Fin saturation: {streak_count} frames, peak dev {peak_dev:.1f}°",
                    metadata={"duration_frames": streak_count, "peak_pitch_dev_deg": peak_dev},
                ))
            streak_start = -1
            streak_count = 0
            peak_dev = 0.0
            continue
        dev = abs(_safe(f, "pitch") - 90.0)
        if dev > 12.0:
            if streak_count == 0:
                streak_start = i
            streak_count += 1
            peak_dev = max(peak_dev, dev)
        else:
            if streak_count >= 3:
                events.append(FlightEvent(
                    kind="fin_saturation",
                    t=_safe(frames[streak_start], "t"),
                    severity="warn",
                    detail=f"Fin saturation: {streak_count} frames, peak dev {peak_dev:.1f}°",
                    metadata={"duration_frames": streak_count, "peak_pitch_dev_deg": peak_dev},
                ))
            streak_count = 0
            peak_dev = 0.0
    if streak_count >= 3:
        events.append(FlightEvent(
            kind="fin_saturation",
            t=_safe(frames[streak_start], "t"),
            severity="warn",
            detail=f"Fin saturation: {streak_count} frames, peak dev {peak_dev:.1f}°",
            metadata={"duration_frames": streak_count, "peak_pitch_dev_deg": peak_dev},
        ))
    return events


def _extract_gps_loss(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    streak_start = -1
    streak_count = 0
    for i, f in enumerate(frames):
        if _safe(f, "lat") == 0.0 and _safe(f, "lon") == 0.0 and _safe(f, "alt") > 100.0:
            if streak_count == 0:
                streak_start = i
            streak_count += 1
        else:
            if streak_count > 0:
                events.append(FlightEvent(
                    kind="gps_loss",
                    t=_safe(frames[streak_start], "t"),
                    severity="danger",
                    detail=f"GPS loss: {streak_count} frames with zeroed output",
                    metadata={"duration_frames": streak_count},
                ))
            streak_count = 0
    if streak_count > 0:
        events.append(FlightEvent(
            kind="gps_loss",
            t=_safe(frames[streak_start], "t"),
            severity="danger",
            detail=f"GPS loss: {streak_count} frames with zeroed output",
            metadata={"duration_frames": streak_count},
        ))
    return events


def _extract_mpc_infeasible(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    for i in range(1, len(frames)):
        prev_speed = _safe(frames[i - 1], "speed")
        cur_speed = _safe(frames[i], "speed")
        thrust = _safe(frames[i], "thrust")
        if prev_speed > 0.0 and thrust > 0.0:
            drop_pct = (prev_speed - cur_speed) / prev_speed * 100.0
            if drop_pct > 30.0:
                events.append(FlightEvent(
                    kind="mpc_infeasible",
                    t=_safe(frames[i], "t"),
                    severity="danger",
                    detail=f"MPC infeasible: speed drop {drop_pct:.1f}% with thrust active",
                    metadata={"speed_drop_pct": drop_pct},
                ))
    return events


def _extract_envelope_breaches(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    seen: set = set()
    for f in frames:
        q = _safe(f, "q")
        g = _safe(f, "g")
        speed = _safe(f, "speed")
        t = _safe(f, "t")
        if q > 80000.0 and "q" not in seen:
            seen.add("q")
            events.append(FlightEvent(
                kind="envelope_breach",
                t=t,
                severity="danger",
                detail=f"Envelope breach: q={q:.0f} Pa exceeds 80 kPa limit",
                metadata={"breach_type": "q", "value": q},
            ))
        if g > 15.0 and "g" not in seen:
            seen.add("g")
            events.append(FlightEvent(
                kind="envelope_breach",
                t=t,
                severity="danger",
                detail=f"Envelope breach: g={g:.1f} exceeds 15 g limit",
                metadata={"breach_type": "g", "value": g},
            ))
        if speed > 1500.0 and "speed" not in seen:
            seen.add("speed")
            events.append(FlightEvent(
                kind="envelope_breach",
                t=t,
                severity="danger",
                detail=f"Envelope breach: speed={speed:.1f} m/s exceeds 1500 m/s limit",
                metadata={"breach_type": "speed", "value": speed},
            ))
    return events


def _extract_propulsion_loss(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    events: List[FlightEvent] = []
    for i in range(len(frames) - 1):
        f = frames[i]
        f_next = frames[i + 1]
        if (f.get("phase", "") == "boost"
                and _safe(f, "thrust") == 0.0
                and _safe(f_next, "thrust") == 0.0):
            t = _safe(f, "t")
            events.append(FlightEvent(
                kind="propulsion_loss",
                t=t,
                severity="danger",
                detail=f"Propulsion loss during boost at t={t:.2f}s",
                metadata={
                    "alt_m": _safe(f, "alt"),
                    "speed_mps": _safe(f, "speed"),
                },
            ))
            break
    return events


def _extract_impact(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    if not frames:
        return []
    f = frames[-1]
    if _safe(f, "alt") <= 0.0 and f.get("phase", "") == "terminal":
        t = _safe(f, "t")
        speed = _safe(f, "speed")
        alt = _safe(f, "alt")
        return [FlightEvent(
            kind="impact",
            t=t,
            severity="info",
            detail=f"Impact at t={t:.2f}s, speed={speed:.1f} m/s",
            metadata={"speed_mps": speed, "alt_m": alt},
        )]
    return []


_EXTRACTORS = (
    _extract_burnout,
    _extract_mach_crossings,
    _extract_max_q,
    _extract_apogee,
    _extract_phase_transitions,
    _extract_separation,
    _extract_fin_saturation,
    _extract_gps_loss,
    _extract_mpc_infeasible,
    _extract_envelope_breaches,
    _extract_propulsion_loss,
    _extract_impact,
)


def extract_events(frames: List[Dict[str, Any]]) -> List[FlightEvent]:
    """Run all extractors and return events sorted by timestamp."""
    events: List[FlightEvent] = []
    for extractor in _EXTRACTORS:
        events.extend(extractor(frames))
    events.sort(key=lambda e: e.t)
    return events
