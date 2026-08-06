#!/usr/bin/env python3
"""Tests for the J-R7.9.1 Sensor Library registry + endpoints.

Exercises:
- YAML loader + Pydantic validation
- Direct lookup helpers (``get_imu`` / ``get_baro`` / ``get_mag`` /
  ``get_gps`` / ``get_chip``)
- REST endpoints: ``/library``, ``/library/{kind}/{id}``,
  ``/validate-reference``
- Schema invariants: unique IDs per kind, kind-tag consistency,
  required-fields, datasheet sanity ranges

@req SR-SNS-LIBRARY-001 (DAL B)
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
from m13_py.server.sensor_library import (  # noqa: E402
    BaroSpec,
    GpsSpec,
    ImuSpec,
    MagSpec,
    SensorLibrary,
    VALID_KINDS,
    get_baro,
    get_chip,
    get_gps,
    get_imu,
    get_mag,
    is_valid_reference,
    load_library,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Library loading + schema validation
# ---------------------------------------------------------------------------


def test_library_loads_without_error() -> None:
    """YAML parses cleanly and yields a fully-populated catalog."""
    lib = load_library()
    assert isinstance(lib, SensorLibrary)
    assert lib.version >= 1
    # All sensor kinds must be present.
    for kind in VALID_KINDS:
        assert kind in lib.sensors, f"missing kind: {kind}"
    # IMU has ≥ 2 entries (bmi088 + icm-45686).
    assert len(lib.sensors["imu"]) >= 2
    ids = {c.id for c in lib.sensors["imu"]}
    assert "bmi088" in ids
    assert "icm-45686" in ids


def test_unique_ids_per_kind() -> None:
    """Schema guarantees no duplicate ids within a kind."""
    lib = load_library()
    for kind, specs in lib.sensors.items():
        ids = [s.id for s in specs]
        assert len(ids) == len(set(ids)), f"duplicate IDs in {kind!r}: {ids}"


def test_kind_tag_matches_group() -> None:
    """Every entry's ``kind`` field must agree with its group key."""
    lib = load_library()
    for kind, specs in lib.sensors.items():
        for spec in specs:
            assert spec.kind == kind, (
                f"spec id={spec.id!r} declared kind={spec.kind!r} "
                f"but lives under group {kind!r}"
            )


# ---------------------------------------------------------------------------
# Datasheet sanity checks (sigma values in plausible ranges)
# ---------------------------------------------------------------------------


def test_bmi088_datasheet_values() -> None:
    """BMI088 sigmas must lie within Bosch's published spec window."""
    spec = get_imu("bmi088")
    assert spec is not None
    assert isinstance(spec, ImuSpec)
    assert 0.005 <= spec.gyro_noise_density_dps_rthz <= 0.030
    # Bosch publishes 230 ug/sqrt(Hz) at the configured +/-24 g range. The
    # lower 160/190 figures are conditioned on +/-3 g.
    assert spec.accel_dynamic_range_g == pytest.approx(24.0)
    assert spec.accel_noise_density_ug_rthz == pytest.approx(230.0)
    # Bosch publishes BMI088 bias stability in degree/hour, not degree/second.
    # The unit-bearing schema name is a regression guard against the historical
    # 3600x simulation error.
    assert spec.gyro_bias_stability_dph == pytest.approx(2.0)
    assert spec.gyro_dynamic_range_dps >= 2000.0
    assert spec.accel_dynamic_range_g >= 24.0
    assert spec.bandwidth_hz > 0
    assert spec.update_rate_hz >= 1000.0


def test_icm_45686_is_lower_noise_than_bmi088() -> None:
    """ICM-45686 is the high-performance alternative — should have lower
    noise density on both gyro and accel."""
    bmi = get_imu("bmi088")
    icm = get_imu("icm-45686")
    assert bmi is not None and icm is not None
    assert icm.gyro_noise_density_dps_rthz < bmi.gyro_noise_density_dps_rthz
    assert icm.accel_noise_density_ug_rthz < bmi.accel_noise_density_ug_rthz


def test_bmp388_and_dps310_present() -> None:
    bmp = get_baro("bmp388")
    dps = get_baro("dps310")
    assert bmp is not None
    assert dps is not None
    assert isinstance(bmp, BaroSpec)
    assert bmp.noise_rms_pa > 0
    assert dps.noise_rms_pa > 0
    assert bmp.update_rate_hz >= 50.0


def test_bmm150_mag_present() -> None:
    spec = get_mag("bmm150")
    assert spec is not None
    assert isinstance(spec, MagSpec)
    assert spec.noise_rms_nt > 0
    assert spec.update_rate_hz > 0


def test_zed_f9p_present() -> None:
    """The official JIHAD BOM GPS must be in the library."""
    spec = get_gps("ublox-zed-f9p")
    assert spec is not None
    assert isinstance(spec, GpsSpec)
    assert spec.pos_noise_m > 0
    assert spec.vel_noise_mps > 0
    assert spec.update_rate_hz >= 5.0
    assert spec.latency_ms >= 0


# ---------------------------------------------------------------------------
# Lookup helpers + dispatch
# ---------------------------------------------------------------------------


def test_unknown_chip_returns_none() -> None:
    assert get_imu("does-not-exist") is None
    assert get_baro("does-not-exist") is None
    assert get_mag("does-not-exist") is None
    assert get_gps("does-not-exist") is None


def test_get_chip_dispatch() -> None:
    assert get_chip("imu", "bmi088") is not None
    assert get_chip("gps", "ublox-zed-f9p") is not None
    # Unknown kind safely returns None.
    assert get_chip("not-a-kind", "anything") is None
    # Known kind, unknown id.
    assert get_chip("imu", "no-such-chip") is None


def test_is_valid_reference() -> None:
    assert is_valid_reference("imu", "bmi088") is True
    assert is_valid_reference("imu", "no-such") is False
    assert is_valid_reference("not-a-kind", "bmi088") is False


# ---------------------------------------------------------------------------
# Schema invariants — duplicate id rejection
# ---------------------------------------------------------------------------


def test_duplicate_ids_in_same_kind_rejected(tmp_path: Path) -> None:
    """Two IMU entries with the same id must fail validation."""
    entry = {
        "id": "dup-imu",
        "name": "Dup IMU",
        "manufacturer": "test",
        "kind": "imu",
        "gyro_noise_density_dps_rthz": 0.01,
        "accel_noise_density_ug_rthz": 100.0,
        "gyro_bias_stability_dph": 1.0,
        "accel_bias_stability_mg": 0.1,
        "gyro_dynamic_range_dps": 2000.0,
        "accel_dynamic_range_g": 16.0,
        "bandwidth_hz": 200.0,
        "update_rate_hz": 1000.0,
    }
    dup_yaml = tmp_path / "dup.yaml"
    dup_yaml.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sensors": {
                    "imu": [entry, dict(entry)],
                    "baro": [],
                    "mag": [],
                    "gps": [],
                },
            }
        ),
        encoding="utf-8",
    )
    load_library.cache_clear()
    with pytest.raises(Exception):
        load_library(str(dup_yaml))
    load_library.cache_clear()


def test_kind_tag_mismatch_rejected(tmp_path: Path) -> None:
    """An IMU spec listed under the ``baro`` group must be rejected."""
    imu_entry_in_baro_slot = {
        "id": "misplaced",
        "name": "Misplaced",
        "manufacturer": "test",
        "kind": "imu",  # ← but listed under 'baro' below
        "gyro_noise_density_dps_rthz": 0.01,
        "accel_noise_density_ug_rthz": 100.0,
        "gyro_bias_stability_dph": 1.0,
        "accel_bias_stability_mg": 0.1,
        "gyro_dynamic_range_dps": 2000.0,
        "accel_dynamic_range_g": 16.0,
        "bandwidth_hz": 200.0,
        "update_rate_hz": 1000.0,
    }
    bad_yaml = tmp_path / "bad_kind.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "sensors": {
                    "imu": [],
                    "baro": [imu_entry_in_baro_slot],
                    "mag": [],
                    "gps": [],
                },
            }
        ),
        encoding="utf-8",
    )
    load_library.cache_clear()
    with pytest.raises(Exception):
        load_library(str(bad_yaml))
    load_library.cache_clear()


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------


def test_endpoint_library_returns_all(client: TestClient) -> None:
    r = client.get("/api/sensors/library")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] >= 1
    assert body["count"] >= 6
    for kind in VALID_KINDS:
        assert kind in body["sensors"]
    imu_ids = [c["id"] for c in body["sensors"]["imu"]]
    assert "bmi088" in imu_ids
    assert "icm-45686" in imu_ids


def test_endpoint_single_chip(client: TestClient) -> None:
    r = client.get("/api/sensors/library/imu/bmi088")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == "bmi088"
    assert body["kind"] == "imu"


def test_endpoint_single_chip_404_unknown_id(client: TestClient) -> None:
    r = client.get("/api/sensors/library/imu/no-such-chip")
    assert r.status_code == 404


def test_endpoint_single_chip_404_unknown_kind(client: TestClient) -> None:
    r = client.get("/api/sensors/library/not-a-kind/bmi088")
    assert r.status_code == 404


def test_endpoint_validate_reference_valid(client: TestClient) -> None:
    r = client.post(
        "/api/sensors/validate-reference",
        json={"kind": "imu", "chip_ref": "bmi088"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True
    assert body["resolved"]["id"] == "bmi088"
    assert body["kind"] == "imu"


def test_endpoint_validate_reference_invalid(client: TestClient) -> None:
    r = client.post(
        "/api/sensors/validate-reference",
        json={"kind": "imu", "chip_ref": "no-such"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert body["resolved"] is None
    assert "bmi088" in body["known_ids"]


def test_endpoint_validate_reference_unknown_kind(client: TestClient) -> None:
    r = client.post(
        "/api/sensors/validate-reference",
        json={"kind": "not-a-kind", "chip_ref": "bmi088"},
    )
    # Pydantic Literal rejection → 422.
    assert r.status_code == 422


def test_endpoint_validate_reference_empty_ref(client: TestClient) -> None:
    r = client.post(
        "/api/sensors/validate-reference",
        json={"kind": "imu", "chip_ref": ""},
    )
    assert r.status_code == 422


def test_spec_is_json_serialisable() -> None:
    """Downstream consumers (UI / scenario compiler) rely on clean JSON."""
    spec = get_imu("bmi088")
    assert spec is not None
    dumped = spec.model_dump()
    assert dumped["id"] == "bmi088"
    assert dumped["kind"] == "imu"
    rebuilt = ImuSpec(**dumped)
    assert rebuilt.gyro_noise_density_dps_rthz == spec.gyro_noise_density_dps_rthz
