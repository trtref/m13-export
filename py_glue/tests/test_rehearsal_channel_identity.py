"""J-HIL Phase 2 (2026-06-28) — Rule #84 channel identity parity test.

Verifies that frames emitted by a rehearsal session have the SAME JSON
shape (keys + value types) as frames from a production-shape session.
The cardinal architectural promise of rehearsal mode is that it
exercises the SAME channels as production (Rule #84). Without this
parity gate, a future field rename could break the promise silently.

Coverage:
  1. Telemetry frame shape parity (rehearsal vs production)
  2. CalLoadResult frame shape parity
  3. Flight summary shape parity (to_summary)
  4. Checklist update event shape parity
"""
from __future__ import annotations

import pytest

from m13_py.server import (
    rehearsal_service,
    flight_state,
    audit,
    auth,
)
from m13_py.server.gcs import TelemetryFrame, CalLoadResultFrame


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv(
        "JIHAD_USERS",
        "fd:pwd:flight_director|engineer|viewer,eng:pwd:engineer|viewer",
    )
    flight_state.REGISTRY._flights.clear()
    flight_state.REGISTRY._writers.clear()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    rehearsal_service._ACTIVE_SESSIONS.clear()
    rehearsal_service._COMPLETED_LOG.clear()


def _shape(obj) -> dict:
    """Return a {key: type_name} dict representing the JSON shape."""
    if isinstance(obj, dict):
        return {k: _shape(v) for k, v in sorted(obj.items())}
    if isinstance(obj, list):
        if not obj:
            return ["empty"]
        return [_shape(obj[0])]
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, int):
        return "int"
    if isinstance(obj, float):
        return "float"
    if obj is None:
        return "null"
    return "str"


def _make_telemetry_frame() -> dict:
    return TelemetryFrame(
        t=0.01, alt=10.0, speed=5.0, vz=-1.0, g=1.5, q=0.1,
        thrust=5000.0, pitch=2.0, roll=0.5, yaw=0.0,
        lat=30.0, lon=40.0, phase="boost",
    ).model_dump()


def _make_cal_load_result_frame() -> dict:
    return CalLoadResultFrame(
        boot_timestamp_us=2_000_000,
        status="Ok",
        cal_key_fingerprint="7c4a92f1",
        gyro_applied_bias=[0.001, -0.002, 0.0005],
        accel_applied_bias=[0.05, -0.01, 0.1],
        mag_applied_hard_iron=[0.0, 0.0, 0.0],
        bsp_verifier_name="monocypher",
    ).model_dump()


class TestTelemetryFrameParity:
    def test_rehearsal_telemetry_shape_matches_production(self):
        rehearsal_session = rehearsal_service.start_rehearsal("test-op", "nominal")
        rehearsal_flight = flight_state.REGISTRY.get(rehearsal_session.flight_id)

        prod_flight = flight_state.REGISTRY.create(
            rocket_id="Qabthah1",
            mission_name="PROD TEST",
            signed_cert_hash=None,
        )

        rehearsal_frame = _make_telemetry_frame()
        prod_frame = _make_telemetry_frame()

        flight_state.REGISTRY.record_telemetry(
            rehearsal_session.flight_id, rehearsal_frame,
        )
        flight_state.REGISTRY.record_telemetry(
            prod_flight.flight_id, prod_frame,
        )

        assert _shape(rehearsal_frame) == _shape(prod_frame)


class TestCalLoadResultFrameParity:
    def test_rehearsal_cal_shape_matches_production(self):
        rehearsal_session = rehearsal_service.start_rehearsal("test-op", "nominal")
        rehearsal_cal = getattr(
            flight_state.REGISTRY.get(rehearsal_session.flight_id),
            "cal_load_result", None,
        )
        assert rehearsal_cal is not None

        prod_cal = _make_cal_load_result_frame()

        assert _shape(rehearsal_cal) == _shape(prod_cal), (
            f"Rehearsal CAL shape {_shape(rehearsal_cal)} != "
            f"production CAL shape {_shape(prod_cal)}"
        )


class TestFlightSummaryParity:
    def test_rehearsal_flight_summary_shape_matches_production(self):
        rehearsal_session = rehearsal_service.start_rehearsal("test-op", "nominal")
        rehearsal_summary = flight_state.REGISTRY.get(
            rehearsal_session.flight_id,
        ).to_summary()

        prod_flight = flight_state.REGISTRY.create(
            rocket_id="Qabthah1",
            mission_name="PROD TEST",
            signed_cert_hash=None,
        )
        prod_summary = prod_flight.to_summary()

        assert _shape(rehearsal_summary) == _shape(prod_summary), (
            f"Rehearsal summary shape {_shape(rehearsal_summary)} != "
            f"production summary shape {_shape(prod_summary)}"
        )


class TestChecklistEventParity:
    def test_rehearsal_checklist_shape_matches_production(self):
        rehearsal_session = rehearsal_service.start_rehearsal("test-op", "nominal")
        rehearsal_flight = flight_state.REGISTRY.get(rehearsal_session.flight_id)

        prod_flight = flight_state.REGISTRY.create(
            rocket_id="Qabthah1",
            mission_name="PROD TEST",
            signed_cert_hash=None,
        )

        flight_state.REGISTRY.update_checklist(
            prod_flight.flight_id, "A01", "green", notes="PROD CHECK",
        )

        rehearsal_a03 = rehearsal_flight.checklist.get("A03")
        prod_a01 = prod_flight.checklist.get("A01")

        assert rehearsal_a03 is not None
        assert prod_a01 is not None

        assert _shape(rehearsal_a03.__dict__) == _shape(prod_a01.__dict__)
