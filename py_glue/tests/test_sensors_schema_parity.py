"""J-R7.9.1 — Cross-language schema parity test for Sensor Suite (Rule #14).

Sends payloads matching the TypeScript ``SensorSelectionSpec`` shape
(camelCase aliases, exactly as ``web/src/types/gnc.ts`` would serialise)
through the FastAPI test client to prove the Pydantic gateway in
``py_glue/m13_py/server/gnc_config.py`` accepts the same field names and
mode semantics the wizard ships, and rejects the same invalid combos.

This is the wire-level integration check Rule #14 demands — the unit
tests in ``test_sensor_library.py`` already cover the loader + lookup
helpers; this file proves the *contract surface* between the TS
``SensorSelectionSpec`` and the Python ``SensorsConfig`` agrees on:

1. camelCase aliases (``perPhase``, ``noiseMultipliers``, ``chipRef``,
   ``gyroNoiseDensityDpsRtHz`` …) round-trip without a single 422 drop.
2. ``mode == 'ideal'`` rejects any non-empty chip slot.
3. ``mode == 'library'`` accepts ``chipRef`` and rejects ``overrides``.
4. ``mode == 'custom'`` accepts both ``chipRef`` *and* ``overrides``.

The ``/api/gnc-config/validate`` endpoint **always returns 200** by
contract (see :func:`m13_py.server.gnc.validate_config` — Pydantic's
default 422 envelope is replaced with a wizard-friendly body so the
Stage 3 footer can render per-field highlights). The parity check
therefore introspects ``response.json()`` rather than ``status_code``:

* On accept paths we assert ``valid is True`` (or, on a *non-sensor*
  validation failure, that no ``errors[*].loc`` segment starts with
  ``"sensors"``).
* On reject paths we assert ``valid is False`` AND at least one
  ``errors[*].loc`` starts with ``"sensors"``.

@req SR-SEN-WIRE-001 SR-SEN-WIRE-002 SR-SEN-WIRE-003
@req SR-SNS-LIBRARY-001  (chip refs are real library IDs)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures / payload builders (camelCase — the TS-side shape, verbatim)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _phases_all_active() -> Dict[str, Dict[str, bool]]:
    """Mirror the wizard's per-phase matrix on a tactical seeker config.

    Both axes are dense (every phase × every sensor must be present);
    the Pydantic validator rejects sparse matrices to keep the engine
    contract closed (see ``SensorsConfig._per_phase_dense``).
    """
    return {
        "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
        "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
        "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
    }


def _unit_mult() -> Dict[str, float]:
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _full_payload(sensors: Dict[str, Any]) -> Dict[str, Any]:
    """Wrap a Sensors block in a complete (otherwise valid) GncConfig draft.

    Keeps every non-sensor section nominal so any sensor-specific
    rejection lights up unambiguously in ``errors[*].loc``.
    """
    return {
        "sensors": sensors,
        "navigation": {
            "backend": "ekf15",
            "q": [0.01] * 15,
            "r": [1.0] * 6,
        },
        "guidance": {
            "perPhase": {
                "boost": "pitch-program",
                "coast": "lambert",
                "terminal": "apn",
            },
            "pnGain": 4.0,
        },
        "control": {
            "backend": "pid-cascade",
            "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4},
        },
        "allocation": {"backend": "fins", "mixer": None},
    }


def _sensor_errors(body: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return only the validation errors whose ``loc`` starts at ``sensors``."""
    errors = body.get("errors", []) or []
    return [
        err for err in errors
        if isinstance(err.get("loc"), list) and (err["loc"] or [None])[0] == "sensors"
    ]


# ---------------------------------------------------------------------------
# Accept paths — TS shape must round-trip through Pydantic
# ---------------------------------------------------------------------------


def test_ts_payload_ideal_mode_round_trips(client: TestClient) -> None:
    """TS-shaped (camelCase) payload with mode='ideal' must be accepted."""
    payload = _full_payload({
        "mode": "ideal",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Ideal-mode TS payload should validate cleanly; "
        f"body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected in ideal mode; got {_sensor_errors(body)}"
    )


def test_ts_payload_library_mode_with_chip_refs(client: TestClient) -> None:
    """TS-shaped payload with mode='library' + ``chipRef`` aliases.

    Locks the camelCase alias ``chipRef`` → snake ``chip_ref`` parity.
    All 4 sensors are referenced because they all fire in at least one
    phase (see ``_phases_all_active`` — every kind has ``True`` in
    coast).
    """
    payload = _full_payload({
        "mode": "library",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "imu": {"chipRef": "bmi088"},
        "baro": {"chipRef": "bmp388"},
        "mag": {"chipRef": "bmm150"},
        "gps": {"chipRef": "ublox-zed-f9p"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Library-mode TS payload should validate cleanly; body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected; got {_sensor_errors(body)}"
    )


def test_ts_payload_custom_mode_with_overrides(client: TestClient) -> None:
    """TS-shaped payload with mode='custom' + camelCase override fields.

    Locks the camelCase alias parity on the *inner* override block —
    ``gyroNoiseDensityDpsRtHz`` (and friends) must reach the
    ``ImuOverrides`` model via ``populate_by_name``.
    """
    payload = _full_payload({
        "mode": "custom",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "imu": {
            "chipRef": "bmi088",
            "overrides": {
                "gyroNoiseDensityDpsRtHz": 0.030,
                "accelNoiseDensityUgRtHz": 250.0,
                "bandwidthHz": 200.0,
            },
        },
        "baro": {"chipRef": "bmp388"},
        "mag": {"chipRef": "bmm150"},
        "gps": {"chipRef": "ublox-zed-f9p"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Custom-mode TS payload should validate cleanly; body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected; got {_sensor_errors(body)}"
    )


def test_ts_payload_custom_mode_accepts_imu_faithfulness_fields(
    client: TestClient,
) -> None:
    """J-R7.20.3 — new IMU realism aliases must cross the wire unchanged."""
    payload = _full_payload({
        "mode": "custom",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "imu": {
            "chipRef": "bmi088",
            "overrides": {
                "accelScaleFactorX": 0.01,
                "accelScaleFactorY": -0.005,
                "gyroScaleFactorZ": 0.02,
                "accelNonorthoXy": 0.001,
                "gyroNonorthoYz": -0.002,
                "gyroGSensX": 1.7e-4,
                "accelBiasDriftPerC": 0.0005,
                "gyroBiasDriftPerC": 8.7e-4,
            },
        },
        "baro": {"chipRef": "bmp388"},
        "mag": {"chipRef": "bmm150"},
        "gps": {"chipRef": "ublox-zed-f9p"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Custom-mode payload with IMU realism fields should validate; body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected; got {_sensor_errors(body)}"
    )


def test_ts_payload_custom_mode_accepts_calibration_fields(
    client: TestClient,
) -> None:
    """J-SENSOR-CALIB-WIRE — new GPS/Mag calibration aliases cross the wire.

    Locks the camelCase alias parity (Rule #14) on the newly-exposed GPS
    lever-arm / latency and Mag soft-iron / hard-iron override fields — they
    must reach GpsOverrides / MagOverrides via ``populate_by_name``.
    """
    payload = _full_payload({
        "mode": "custom",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "imu": {"chipRef": "bmi088"},
        "baro": {"chipRef": "bmp388"},
        "gps": {
            "chipRef": "ublox-zed-f9p",
            "overrides": {
                "latencyMs": 200.0,
                "leverArmXM": 1.5,
                "leverArmYM": -0.3,
                "leverArmZM": 0.9,
            },
        },
        "mag": {
            "chipRef": "bmm150",
            "overrides": {
                "hardIronXNt": 3000.0,
                "hardIronYNt": -1500.0,
                "hardIronZNt": 800.0,
                "softIronXx": 1.1,
                "softIronXy": 0.02,
                "softIronYx": 0.04,
                "softIronZz": 1.05,
            },
        },
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Custom-mode payload with GPS/Mag calibration fields should validate; "
        f"body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected; got {_sensor_errors(body)}"
    )


# ---------------------------------------------------------------------------
# Reject paths — Rule #16 mode ↔ chip-slot coherence must fire
# ---------------------------------------------------------------------------


def test_ideal_mode_rejects_chip_refs(client: TestClient) -> None:
    """Server-side validation must reject ``chipRef`` when mode='ideal'."""
    payload = _full_payload({
        "mode": "ideal",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        # ↓ forbidden in ideal mode — see SensorsConfig._validate_mode_consistency
        "imu": {"chipRef": "bmi088"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False, (
        f"Ideal mode + chipRef should be rejected; body={body}"
    )
    sensor_errors = _sensor_errors(body)
    assert sensor_errors, (
        f"Expected at least one sensor-scoped validation error; "
        f"got errors={body.get('errors')}"
    )


def test_library_mode_rejects_overrides(client: TestClient) -> None:
    """Library mode must NOT allow ``overrides`` — that is custom mode's job."""
    payload = _full_payload({
        "mode": "library",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "imu": {
            "chipRef": "bmi088",
            # ↓ forbidden in library mode (override = custom-only knob).
            "overrides": {"gyroNoiseDensityDpsRtHz": 0.030},
        },
        "baro": {"chipRef": "bmp388"},
        "mag": {"chipRef": "bmm150"},
        "gps": {"chipRef": "ublox-zed-f9p"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False, (
        f"Library mode + overrides should be rejected; body={body}"
    )
    sensor_errors = _sensor_errors(body)
    assert sensor_errors, (
        f"Expected at least one sensor-scoped validation error; "
        f"got errors={body.get('errors')}"
    )


def test_library_mode_requires_chip_ref_when_sensor_active(client: TestClient) -> None:
    """An active sensor in library mode missing its ``chipRef`` must 422-equivalent.

    Closes the converse drift the spec already covers from the other
    side: a Page 3.1 wizard that ships ``mode='library'`` but forgets to
    write the IMU's chipRef must light up here, not silently fall
    through to ``NoisyTruthConfig`` defaults.
    """
    payload = _full_payload({
        "mode": "library",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        # IMU intentionally omitted — it is active in every phase.
        "baro": {"chipRef": "bmp388"},
        "mag": {"chipRef": "bmm150"},
        "gps": {"chipRef": "ublox-zed-f9p"},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False, (
        f"Library mode w/ missing IMU chipRef should be rejected; body={body}"
    )
    sensor_errors = _sensor_errors(body)
    assert sensor_errors, (
        f"Expected at least one sensor-scoped validation error; "
        f"got errors={body.get('errors')}"
    )


# ---------------------------------------------------------------------------
# Half-camel-case (Rule #14 anti-pattern) MUST fail noisily
# ---------------------------------------------------------------------------


def test_half_camel_case_field_is_rejected(client: TestClient) -> None:
    """Half-camel field names (snake mixed with camel) must NOT pass.

    Rule #14 explicitly bans 'wallThickness_mm'-style hybrids. The
    Sensors gateway uses ``extra='forbid'`` everywhere; sending the
    half-camel ``per_Phase`` (snake-with-camel) should be rejected
    rather than silently dropped (which would corrupt the per-phase
    matrix and trip a downstream divide-by-zero in the simulator).
    """
    payload = _full_payload({
        "mode": "ideal",
        # ↓ Rule #14 anti-pattern — wrong casing must fail.
        "per_Phase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is False, (
        f"Half-camel-case `per_Phase` should be rejected; body={body}"
    )


# ---------------------------------------------------------------------------
# J-H1-FAULT-WIRE — `faults` is now wired end-to-end through the run pipeline
# (build_sensor_faults → ClosedLoopRunner → step() chokepoint → all backends).
# Populated faults are ACCEPTED (valid=True). null / empty {} also valid.
# ---------------------------------------------------------------------------


def test_populated_faults_is_accepted(client: TestClient) -> None:
    """A populated `faults` block (gpsDropout) is now accepted — the run
    wire carries the fault to the C++ ClosedLoopRunner which applies it
    in the step() chokepoint (J-H1-FAULT-WIRE).
    """
    payload = _full_payload({
        "mode": "ideal",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "faults": {"gpsDropout": {"tStartS": 1.0, "tEndS": 2.0}},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, (
        f"Populated faults should be accepted (now wired); body={body}"
    )
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected for populated faults; got {_sensor_errors(body)}"
    )


def test_null_faults_is_accepted(client: TestClient) -> None:
    """Explicit `faults: null` stays valid — the wizard's live path."""
    payload = _full_payload({
        "mode": "ideal",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "faults": None,
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, f"faults:null must validate cleanly; body={body}"
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected for faults:null; got {_sensor_errors(body)}"
    )


def test_empty_faults_block_is_accepted(client: TestClient) -> None:
    """An all-empty `faults: {}` block is a no-op and stays valid."""
    payload = _full_payload({
        "mode": "ideal",
        "perPhase": _phases_all_active(),
        "noiseMultipliers": _unit_mult(),
        "faults": {},
    })
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True, f"Empty faults block must validate; body={body}"
    assert _sensor_errors(body) == [], (
        f"No sensor errors expected for empty faults; got {_sensor_errors(body)}"
    )
