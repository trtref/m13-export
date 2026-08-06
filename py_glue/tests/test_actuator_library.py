#!/usr/bin/env python3
"""Tests for the Phase-10 Actuator Library registry + endpoints.

Exercises:
- YAML loader + Pydantic validation
- Direct lookup helpers (``get_actuator`` / ``is_valid_reference``)
- REST endpoints: ``/library``, ``/library/{id}``, ``/validate-reference``
- Schema invariants: unique IDs, deflection range sanity, required fields

@req SR-MIS-011 SR-HW-006
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server.actuator_library import (  # noqa: E402
    ActuatorLibrary,
    ActuatorSpec,
    get_actuator,
    is_valid_reference,
    load_library,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Library loading + schema validation
# ---------------------------------------------------------------------------

def test_library_loads_successfully() -> None:
    """YAML parses cleanly and yields a non-empty catalog."""
    lib = load_library()
    assert isinstance(lib, ActuatorLibrary)
    assert lib.version >= 1
    assert len(lib.actuators) >= 3, "expected at least 3 reference actuators"


def test_library_entries_have_unique_ids() -> None:
    """Schema guarantees no duplicate ids — enforce the guarantee."""
    lib = load_library()
    ids = [a.id for a in lib.actuators]
    assert len(ids) == len(set(ids)), f"duplicate ids: {ids}"


def test_known_actuators_are_present() -> None:
    """XQ-BLS8145C (Qabthah-1 measured) must be in the library."""
    assert is_valid_reference("xq-bls8145c")
    assert is_valid_reference("small-electric-servo")
    assert is_valid_reference("volz-da-15")


def test_unknown_actuator_reference_returns_none() -> None:
    assert not is_valid_reference("nonexistent-servo-9999")
    assert get_actuator("nonexistent-servo-9999") is None


def test_xq_bls8145c_measured_values_preserved() -> None:
    """The measured Qabthah-1 values must survive the round-trip."""
    spec = get_actuator("xq-bls8145c")
    assert spec is not None
    assert spec.tau_servo_s == pytest.approx(0.0314, abs=1e-6)
    assert spec.delta_max_deg == pytest.approx(20.0)
    assert spec.rate_max_dps == pytest.approx(492.0)
    assert spec.delay_steps == 3
    assert spec.encoder_resolution_deg == pytest.approx(0.0556, abs=1e-6)
    assert spec.backlash_deg == pytest.approx(1.117, abs=1e-6)
    assert spec.interface == "CAN"


def test_deflection_range_invariant_rejected(tmp_path: Path) -> None:
    """Entries with delta_max <= delta_min must fail validation."""
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "actuators": [
                    {
                        "id": "bad-servo-1",
                        "name": "Bad Servo",
                        "manufacturer": "test",
                        "interface": "PWM",
                        "protocol": "PWM-50Hz",
                        "mass_g": 50,
                        "dimensions_mm": [10, 20, 30],
                        "voltage_v": 6.0,
                        "torque_max_Nm": 1.0,
                        # Invalid — max <= min
                        "delta_min_deg": 10.0,
                        "delta_max_deg": 5.0,
                        "rate_max_dps": 300.0,
                        "model_order": 2,
                        "tau_servo_s": 0.015,
                        "wn_rad_s": 100.0,
                        "zeta_wn": 100.0,
                        "delay_steps": 2,
                        "delay_buffer_size": 6,
                        "encoder_resolution_deg": 0.1,
                        "backlash_deg": 0.0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    load_library.cache_clear()
    with pytest.raises(Exception):
        load_library(str(bad_yaml))
    load_library.cache_clear()  # restore default


def test_duplicate_ids_rejected(tmp_path: Path) -> None:
    """Two entries with the same id must fail validation."""
    dup_yaml = tmp_path / "dup.yaml"
    entry = {
        "id": "dup-id",
        "name": "Dup",
        "manufacturer": "test",
        "interface": "PWM",
        "protocol": "PWM-50Hz",
        "mass_g": 50,
        "dimensions_mm": [10, 20, 30],
        "voltage_v": 6.0,
        "torque_max_Nm": 1.0,
        "delta_min_deg": -20.0,
        "delta_max_deg": 20.0,
        "rate_max_dps": 300.0,
        "model_order": 2,
        "tau_servo_s": 0.015,
        "wn_rad_s": 100.0,
        "zeta_wn": 100.0,
        "delay_steps": 2,
        "delay_buffer_size": 6,
        "encoder_resolution_deg": 0.1,
        "backlash_deg": 0.0,
    }
    dup_yaml.write_text(
        yaml.safe_dump({"version": 1, "actuators": [entry, dict(entry)]}),
        encoding="utf-8",
    )
    load_library.cache_clear()
    with pytest.raises(Exception):
        load_library(str(dup_yaml))
    load_library.cache_clear()


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

def test_get_library_endpoint(client: TestClient) -> None:
    r = client.get("/api/actuators/library")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] >= 1
    assert body["count"] >= 3
    ids = [a["id"] for a in body["actuators"]]
    assert "xq-bls8145c" in ids


def test_get_single_actuator_endpoint(client: TestClient) -> None:
    r = client.get("/api/actuators/library/xq-bls8145c")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == "xq-bls8145c"
    assert body["tau_servo_s"] == pytest.approx(0.0314, abs=1e-6)


def test_get_single_actuator_not_found(client: TestClient) -> None:
    r = client.get("/api/actuators/library/nonexistent-id-xyz")
    assert r.status_code == 404


def test_validate_reference_valid(client: TestClient) -> None:
    r = client.post(
        "/api/actuators/validate-reference",
        json={"actuator_ref": "xq-bls8145c"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["resolved"]["id"] == "xq-bls8145c"


def test_validate_reference_invalid(client: TestClient) -> None:
    r = client.post(
        "/api/actuators/validate-reference",
        json={"actuator_ref": "unknown-servo-404"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert body["resolved"] is None
    assert "xq-bls8145c" in body["known_ids"]


def test_validate_reference_empty_payload_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/actuators/validate-reference",
        json={"actuator_ref": ""},
    )
    # Pydantic min_length=1 rejection → 422
    assert r.status_code == 422


def test_spec_is_json_serialisable() -> None:
    """Downstream consumers (UI / scenario compiler) rely on clean JSON."""
    spec = get_actuator("xq-bls8145c")
    assert spec is not None
    dumped = spec.model_dump()
    assert dumped["id"] == "xq-bls8145c"
    assert isinstance(dumped["dimensions_mm"], (list, tuple))
    # Round-trip
    rebuilt = ActuatorSpec(**dumped)
    assert rebuilt.tau_servo_s == spec.tau_servo_s
