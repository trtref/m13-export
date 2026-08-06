"""R9.1.1 — Flight event extractor tests.

Verifies all six extractors registered in ``events._EXTRACTORS``:
burnout, mach_crossings, max_q, apogee, phase_transitions, separation.

Frame fabricators build synthetic telemetry by hand — no simulator
dependency — so the tests stay fast and deterministic.

@req SR-EVENTS-001
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server.events import (
    FlightEvent,
    _EXTRACTORS,
    _ISA_SEA_LEVEL_SPEED_OF_SOUND_MPS,
    _extract_propulsion_loss,
    _extract_apogee,
    _extract_burnout,
    _extract_envelope_breaches,
    _extract_fin_saturation,
    _extract_gps_loss,
    _extract_impact,
    _extract_mach_crossings,
    _extract_max_q,
    _extract_mpc_infeasible,
    _extract_phase_transitions,
    _extract_separation,
    _frame_mach,
    extract_events,
)


# ── Frame fabricators ────────────────────────────────────────────


def _build_nominal_flight(
    n_boost: int = 100,
    n_coast: int = 80,
) -> List[Dict[str, Any]]:
    """Synthetic trajectory with boost → coast → apogee → terminal."""
    frames: List[Dict[str, Any]] = []
    dt = 0.1
    idx = 0

    for i in range(n_boost):
        frac = i / max(n_boost - 1, 1)
        t = idx * dt
        speed = 400.0 * frac
        alt = 5000.0 * frac
        q = 50000.0 * math.sin(math.pi * frac)
        frames.append({
            "t": t,
            "alt": alt,
            "speed": speed,
            "vz": speed * 0.9,
            "g": 3.0 + 2.0 * frac,
            "q": q,
            "thrust": 2000.0,
            "pitch": 85.0 - 10.0 * frac,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 28.5,
            "lon": -80.5,
            "phase": "boost",
        })
        idx += 1

    for i in range(n_coast):
        frac = i / max(n_coast - 1, 1)
        t = idx * dt
        speed = 400.0 - 150.0 * frac
        alt = 5000.0 + 3000.0 * math.sin(math.pi * frac * 0.5)
        frames.append({
            "t": t,
            "alt": alt,
            "speed": speed,
            "vz": -speed * 0.1 * frac,
            "g": 1.0,
            "q": 10000.0 * (1.0 - frac),
            "thrust": 0.0,
            "pitch": 75.0 - 30.0 * frac,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 28.5,
            "lon": -80.5,
            "phase": "coast" if frac < 0.5 else "apogee",
        })
        idx += 1

    n_terminal = 40
    for i in range(n_terminal):
        frac = i / max(n_terminal - 1, 1)
        t = idx * dt
        frames.append({
            "t": t,
            "alt": 8000.0 * (1.0 - frac),
            "speed": 50.0 + 200.0 * frac,
            "vz": -100.0 * frac,
            "g": 1.0 + 0.5 * frac,
            "q": 5000.0 * frac,
            "thrust": 0.0,
            "pitch": 45.0 - 45.0 * frac,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 28.5,
            "lon": -80.5,
            "phase": "terminal",
        })
        idx += 1

    return frames


def _inject_g_spike(
    frames: List[Dict[str, Any]],
    at_index: int,
    peak_g: float = 15.0,
) -> List[Dict[str, Any]]:
    """Insert a staging-shock g profile: spike then rapid drop."""
    frames = [dict(f) for f in frames]
    frames[at_index]["g"] = peak_g
    frames[at_index + 1]["g"] = peak_g * 0.6
    frames[at_index + 2]["g"] = 1.5
    return frames


# ── Burnout ──────────────────────────────────────────────────────


class TestBurnout:
    def test_burnout_detected_at_thrust_cutoff(self):
        frames = _build_nominal_flight()
        events = _extract_burnout(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "burnout"
        assert ev.severity == "info"
        assert ev.metadata["thrust_before"] == 2000.0
        assert ev.t == frames[100]["t"]

    def test_no_burnout_on_constant_thrust(self):
        frames = [{"t": i * 0.1, "thrust": 2000.0} for i in range(20)]
        assert _extract_burnout(frames) == []


# ── Mach crossings ──────────────────────────────────────────────


class TestMachCrossings:
    def test_mach_crossing_up_detected(self):
        frames = _build_nominal_flight()
        events = _extract_mach_crossings(frames)
        ups = [e for e in events if e.metadata["direction"] == "up"]
        assert len(ups) >= 1
        assert ups[0].kind == "mach_crossing"
        assert ups[0].metadata["mach_number"] >= 1.0

    def test_mach_crossing_both_directions(self):
        frames = [
            {"t": 0.0, "speed": 300.0},
            {"t": 1.0, "speed": 350.0},
            {"t": 2.0, "speed": 340.0},
        ]
        events = _extract_mach_crossings(frames)
        dirs = [e.metadata["direction"] for e in events]
        assert "up" in dirs
        assert "down" in dirs

    def test_mach_crossing_uses_plant_mach_not_speed_constant(self):
        """Rule #108 — the crossing follows the plant's own ``mach`` field.

        At 10 km the true speed of sound is ~299.5 m/s, so ground speed
        ~300 m/s is already supersonic. The old ``speed / 343`` derivation
        (300/343 ≈ 0.87) would MISS the crossing; reading the plant ``mach``
        catches it and reports the true value.
        """
        frames = [
            {"t": 0.0, "alt": 10000.0, "speed": 298.0, "mach": 0.995},
            {"t": 1.0, "alt": 10000.0, "speed": 300.0, "mach": 1.005},
        ]
        events = _extract_mach_crossings(frames)
        ups = [e for e in events if e.metadata["direction"] == "up"]
        assert len(ups) == 1
        # Reported Mach is the plant truth, NOT speed / 343 (≈ 0.87).
        assert ups[0].metadata["mach_number"] == pytest.approx(1.005)

    def test_mach_crossing_prefers_altitude_speed_of_sound_over_constant(self):
        """Fallback path stays altitude-aware when only ``speed_of_sound`` survives."""
        a_10km = 299.5  # ISA speed of sound at 10 km
        frames = [
            {"t": 0.0, "speed": 298.0, "speed_of_sound": a_10km},
            {"t": 1.0, "speed": 300.0, "speed_of_sound": a_10km},
        ]
        events = _extract_mach_crossings(frames)
        ups = [e for e in events if e.metadata["direction"] == "up"]
        assert len(ups) == 1
        assert ups[0].metadata["mach_number"] == pytest.approx(300.0 / a_10km)

    def test_frame_mach_priority_and_legacy_fallback(self):
        # 1. Plant truth wins over any derivation.
        assert _frame_mach({"speed": 300.0, "speed_of_sound": 299.5, "mach": 1.2}) == 1.2
        # 2. Altitude-correct a(h) used when mach absent.
        assert _frame_mach({"speed": 300.0, "speed_of_sound": 299.5}) == pytest.approx(300.0 / 299.5)
        # 3. Legacy log (neither field) → declared ISA sea-level fallback (340.29, not 343).
        assert _frame_mach({"speed": 340.29}) == pytest.approx(1.0)
        assert _ISA_SEA_LEVEL_SPEED_OF_SOUND_MPS == 340.29


# ── Plant-truth persistence contract (Rule #108) ─────────────────


class TestBlackBoxCarriesMachTruth:
    """The Mach event fix is only complete if the plant's ``mach`` actually
    reaches ``events.py``. These lock the producer + persistence schema so a
    future edit cannot silently drop it and reactivate the 343-constant bug.
    """

    def test_black_box_schema_persists_mach_truth(self):
        from m13_py.server.flight_state import BlackBoxWriter
        assert "mach" in BlackBoxWriter.HEADERS
        assert "speed_of_sound" in BlackBoxWriter.HEADERS

    def test_telemetry_frame_carries_mach_truth(self):
        from m13_py.server.gcs import TelemetryFrame
        assert "mach" in TelemetryFrame.model_fields
        assert "speed_of_sound" in TelemetryFrame.model_fields


# ── Max-Q ────────────────────────────────────────────────────────


class TestMaxQ:
    def test_max_q_is_single_event(self):
        frames = _build_nominal_flight()
        events = _extract_max_q(frames)
        assert len(events) == 1
        assert events[0].kind == "max_q"
        assert events[0].metadata["q_pa"] > 0.0

    def test_max_q_empty(self):
        assert _extract_max_q([]) == []


# ── Apogee ───────────────────────────────────────────────────────


class TestApogee:
    def test_apogee_is_single_event(self):
        frames = _build_nominal_flight()
        events = _extract_apogee(frames)
        assert len(events) == 1
        assert events[0].kind == "apogee"
        assert events[0].metadata["alt_m"] > 0.0

    def test_apogee_after_burnout(self):
        frames = _build_nominal_flight()
        burnout = _extract_burnout(frames)
        apogee = _extract_apogee(frames)
        assert len(burnout) == 1 and len(apogee) == 1
        assert apogee[0].t > burnout[0].t


# ── Phase transitions ───────────────────────────────────────────


class TestPhaseTransitions:
    def test_phase_transitions_detected(self):
        frames = _build_nominal_flight()
        events = _extract_phase_transitions(frames)
        assert len(events) >= 2
        kinds = {e.metadata["to_phase"] for e in events}
        assert "coast" in kinds

    def test_no_transitions_single_phase(self):
        frames = [{"t": i, "phase": "boost"} for i in range(10)]
        assert _extract_phase_transitions(frames) == []


# ── Separation ───────────────────────────────────────────────────


class TestSeparation:
    def test_separation_not_detected_in_single_stage(self):
        frames = _build_nominal_flight()
        events = _extract_separation(frames)
        assert len(events) == 0

    def test_separation_detected_on_g_spike(self):
        frames = _build_nominal_flight()
        frames = _inject_g_spike(frames, at_index=95, peak_g=15.0)
        events = _extract_separation(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "separation"
        assert ev.severity == "warn"
        assert ev.metadata["peak_g"] >= 15.0


# ── Integration / public API ─────────────────────────────────────


class TestExtractEvents:
    def test_extract_events_returns_sorted_by_time(self):
        frames = _build_nominal_flight()
        events = extract_events(frames)
        timestamps = [e.t for e in events]
        assert timestamps == sorted(timestamps)

    def test_extract_events_on_empty_log(self):
        events = extract_events([])
        assert events == []

    def test_all_extractors_registered(self):
        assert len(_EXTRACTORS) == 12

    def test_flight_event_serialises_to_dict(self):
        ev = FlightEvent(
            kind="burnout",
            t=10.0,
            severity="info",
            detail="test",
            metadata={"thrust_before": 2000.0},
        )
        d = ev.to_dict()
        assert d["kind"] == "burnout"
        assert d["t"] == 10.0
        json.dumps(d)


# ── Fin saturation ──────────────────────────────────────────────


class TestFinSaturation:
    def test_fin_saturation_detected_on_large_pitch_dev(self):
        frames = [
            {"t": i * 0.1, "pitch": 105.0, "phase": "boost", "thrust": 2000.0,
             "alt": 1000.0, "speed": 200.0, "vz": 100.0, "g": 3.0, "q": 30000.0,
             "roll": 0.0, "yaw": 0.0, "lat": 28.5, "lon": -80.5}
            for i in range(5)
        ]
        events = _extract_fin_saturation(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "fin_saturation"
        assert ev.severity == "warn"
        assert ev.metadata["duration_frames"] == 5
        assert ev.metadata["peak_pitch_dev_deg"] == pytest.approx(15.0)

    def test_fin_saturation_not_triggered_on_mild_pitch(self):
        frames = [
            {"t": i * 0.1, "pitch": 95.0, "phase": "boost", "thrust": 2000.0,
             "alt": 1000.0, "speed": 200.0, "vz": 100.0, "g": 3.0, "q": 30000.0,
             "roll": 0.0, "yaw": 0.0, "lat": 28.5, "lon": -80.5}
            for i in range(10)
        ]
        events = _extract_fin_saturation(frames)
        assert len(events) == 0


# ── GPS loss ────────────────────────────────────────────────────


class TestGpsLoss:
    def test_gps_loss_detected_when_lat_lon_zero_airborne(self):
        frames = [
            {"t": i * 0.1, "lat": 0.0, "lon": 0.0, "alt": 500.0,
             "speed": 200.0, "vz": 50.0, "g": 1.0, "q": 10000.0,
             "thrust": 0.0, "pitch": 80.0, "roll": 0.0, "yaw": 0.0,
             "phase": "coast"}
            for i in range(4)
        ]
        events = _extract_gps_loss(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "gps_loss"
        assert ev.severity == "danger"
        assert ev.metadata["duration_frames"] == 4


# ── Envelope breaches ──────────────────────────────────────────


class TestEnvelopeBreaches:
    def test_envelope_breach_on_high_q(self):
        frames = [
            {"t": 5.0, "q": 90000.0, "g": 3.0, "speed": 400.0,
             "alt": 3000.0, "thrust": 2000.0, "pitch": 85.0, "roll": 0.0,
             "yaw": 0.0, "vz": 100.0, "lat": 28.5, "lon": -80.5, "phase": "boost"},
        ]
        events = _extract_envelope_breaches(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "envelope_breach"
        assert ev.metadata["breach_type"] == "q"
        assert ev.metadata["value"] == 90000.0

    def test_envelope_breach_on_high_g(self):
        frames = [
            {"t": 7.0, "q": 50000.0, "g": 18.0, "speed": 400.0,
             "alt": 3000.0, "thrust": 2000.0, "pitch": 85.0, "roll": 0.0,
             "yaw": 0.0, "vz": 100.0, "lat": 28.5, "lon": -80.5, "phase": "boost"},
        ]
        events = _extract_envelope_breaches(frames)
        assert len(events) == 1
        assert events[0].metadata["breach_type"] == "g"
        assert events[0].metadata["value"] == 18.0


# ── Impact ──────────────────────────────────────────────────────


class TestImpact:
    def test_impact_detected_at_terminal_ground(self):
        frames = [
            {"t": 20.0, "alt": 100.0, "speed": 200.0, "vz": -50.0, "g": 1.0,
             "q": 5000.0, "thrust": 0.0, "pitch": 10.0, "roll": 0.0, "yaw": 0.0,
             "lat": 28.5, "lon": -80.5, "phase": "terminal"},
            {"t": 21.0, "alt": 0.0, "speed": 250.0, "vz": -100.0, "g": 1.0,
             "q": 8000.0, "thrust": 0.0, "pitch": 5.0, "roll": 0.0, "yaw": 0.0,
             "lat": 28.5, "lon": -80.5, "phase": "terminal"},
        ]
        events = _extract_impact(frames)
        assert len(events) == 1
        ev = events[0]
        assert ev.kind == "impact"
        assert ev.severity == "info"
        assert ev.metadata["speed_mps"] == 250.0

    def test_impact_not_detected_mid_flight(self):
        frames = [
            {"t": 10.0, "alt": 5000.0, "speed": 300.0, "vz": 50.0, "g": 1.0,
             "q": 20000.0, "thrust": 0.0, "pitch": 70.0, "roll": 0.0, "yaw": 0.0,
             "lat": 28.5, "lon": -80.5, "phase": "coast"},
        ]
        events = _extract_impact(frames)
        assert len(events) == 0


# ── Full registry count ────────────────────────────────────────


def test_all_12_extractors_registered():
    assert len(_EXTRACTORS) == 12
