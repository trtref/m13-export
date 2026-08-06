#!/usr/bin/env python3
"""JIHAD — Hardware compatibility validator tests (Sprint 3 Part B).

Exercises every rule family in `py_glue/m13_py/server/hw_compatibility.py`:

* Reference resolution (unknown-board / sensor / protocol)
* Board↔sensor and board↔protocol matrix
* Bus compatibility (bus on board, bus supported by sensor)
* I2C address collision (per bus_instance)
* DRDY warning on shared I2C
* Power budget (margin-aware)
* DAL mixing on the same bus
* Redundancy minima per mission class

Per User Rule #3 (Backend = Single Source of Truth, DAL ≥ B):
the validator MUST return structured `code` tokens — no free-form
strings — so the UI can render i18n messages.

@req SR-HW-VAL-001, SR-HW-VAL-002
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import hw_compatibility  # noqa: E402
from m13_py.server.hw_catalog import _clear_caches  # noqa: E402
from m13_py.server.hw_compatibility import (  # noqa: E402
    SensorAssignment,
    ValidateRequest,
    validate_hardware_config,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(hw_compatibility.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_cache():
    _clear_caches()
    yield
    _clear_caches()


# ─────────────────────── Helpers ─────────────────────────

def _pixhawk_minimal_tactical() -> ValidateRequest:
    """A valid tactical config: triple-IMU + dual-baro + GPS + power."""
    return ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="tactical",
        sensors=[
            SensorAssignment(sensor_id="tdk/icm-45686",  bus_kind="spi", bus_instance="SPI1"),
            SensorAssignment(sensor_id="tdk/icm-42688p", bus_kind="spi", bus_instance="SPI2"),
            SensorAssignment(sensor_id="bosch/bmi088",   bus_kind="spi", bus_instance="SPI3"),
            SensorAssignment(sensor_id="bosch/bmp388",   bus_kind="spi", bus_instance="SPI5"),
            SensorAssignment(sensor_id="tdk/icp-20100",  bus_kind="spi", bus_instance="SPI5"),
            SensorAssignment(sensor_id="ublox/zed-f9p",  bus_kind="uart", bus_instance="GPS1"),
            SensorAssignment(sensor_id="ti/ina226",      bus_kind="i2c", bus_instance="I2C1"),
        ],
        protocols=["mavlink-v2", "ubx", "cyphal-v1"],
    )


def _codes(violations: List[Dict[str, Any]]) -> List[str]:
    """Extract the `code` field from violations / warnings."""
    return [v.code if hasattr(v, "code") else v["code"] for v in violations]


# ─────────────────────── Happy path ─────────────────────────

def test_pixhawk_tactical_config_validates_clean():
    """A well-formed Pixhawk 6X tactical config has zero errors."""
    resp = validate_hardware_config(_pixhawk_minimal_tactical())
    assert resp.ok is True, f"unexpected violations: {_codes(resp.violations)}"
    assert resp.violations == []
    # Warnings are expected (signed bootloader / brownout warnings for
    # tactical missions; FTS warning REMOVED v1.15 — fire-and-forget).
    assert len(resp.warnings) >= 1
    assert resp.summary["board_id"] == "px4/fmu-v6x"
    assert resp.summary["imu_count"] == 3
    assert resp.summary["baro_count"] == 2
    assert resp.summary["gps_count"] == 1


def test_summary_includes_power_metrics():
    """Power summary block must be populated with usable metrics."""
    resp = validate_hardware_config(_pixhawk_minimal_tactical())
    assert "power_draw_w" in resp.summary
    assert "power_budget_w" in resp.summary
    assert "power_usable_w" in resp.summary
    assert resp.summary["power_draw_w"] >= 0


# ─────────────────────── Reference resolution ───────────────

def test_unknown_board_emits_error():
    req = ValidateRequest(
        board_id="ghost/nope-v9",
        mission_class="hobby",
        sensors=[],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "unknown-board" in _codes(resp.violations)


def test_unknown_sensor_emits_error():
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="hobby",
        sensors=[
            SensorAssignment(sensor_id="ghost/nope", bus_kind="spi"),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "unknown-sensor" in _codes(resp.violations)


def test_unknown_protocol_emits_error():
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="hobby",
        sensors=[],
        protocols=["ghost-protocol"],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "unknown-protocol" in _codes(resp.violations)


# ─────────────────────── Bus compatibility ─────────────────

def test_bus_not_on_board():
    """Pixhawk 6X has no analog bus → bus-not-on-board error."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="hobby",
        sensors=[
            SensorAssignment(sensor_id="tdk/icm-45686", bus_kind="analog"),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "bus-not-on-board" in _codes(resp.violations)


def test_bus_not_supported_by_sensor():
    """ICM-45686 is SPI/I2C only — assigning to UART must fail."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="hobby",
        sensors=[
            SensorAssignment(
                sensor_id="tdk/icm-45686",
                bus_kind="uart",
                bus_instance="TELEM1",
            ),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "bus-not-supported-by-sensor" in _codes(resp.violations)


# ─────────────────────── I2C address collision ─────────────

def test_i2c_address_collision_same_bus():
    """Two sensors on I2C1 with the same address → collision."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=[
            SensorAssignment(
                sensor_id="ti/ina226", bus_kind="i2c",
                bus_instance="I2C1", i2c_address="0x40",
            ),
            SensorAssignment(
                sensor_id="ti/ina226", bus_kind="i2c",
                bus_instance="I2C1", i2c_address="0x40",
            ),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "i2c-address-collision" in _codes(resp.violations)


def test_i2c_same_addr_different_bus_no_collision():
    """Same address on different bus_instance is fine."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=[
            SensorAssignment(
                sensor_id="ti/ina226", bus_kind="i2c",
                bus_instance="I2C1", i2c_address="0x40",
            ),
            SensorAssignment(
                sensor_id="ti/ina226", bus_kind="i2c",
                bus_instance="I2C2", i2c_address="0x40",
            ),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert "i2c-address-collision" not in _codes(resp.violations)


# ─────────────────────── DRDY warning ───────────────────────

def test_drdy_required_on_i2c_emits_warning():
    """ICM-45686 has drdy_required=true on I2C → warning at L2."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=[
            SensorAssignment(
                sensor_id="tdk/icm-45686", bus_kind="i2c",
                bus_instance="I2C1",
            ),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    # Warning, not error — L1 pin check is deferred to Sprint 5
    assert "drdy-required-no-bus-support" in _codes(resp.warnings)


# ─────────────────────── Power budget ───────────────────────

def test_power_budget_overrun():
    """Many ZED-F9P (each ~430 mW) overflow Pixhawk's 15 W usable budget."""
    # 50 × ZED-F9P × 430 mW ≈ 21.5 W > 12 W usable (15 W − 20% margin)
    sensors = [
        SensorAssignment(
            sensor_id="ublox/zed-f9p", bus_kind="uart",
            bus_instance=f"GPS{i}",
        )
        for i in range(50)
    ]
    # bus_instance won't actually exist on the board — but the validator
    # still computes the power total. The bus check is a separate error
    # we accept here.
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=sensors,
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert "power-budget-exceeded" in _codes(resp.violations)


def test_power_budget_within_margin():
    """A modest config (3 IMUs) draws far below the 15 W budget."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=[
            SensorAssignment(
                sensor_id="tdk/icm-45686", bus_kind="spi",
                bus_instance="SPI1",
            ),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert "power-budget-exceeded" not in _codes(resp.violations)
    assert resp.summary["power_draw_w"] < resp.summary["power_usable_w"]


# ─────────────────────── DAL mixing ────────────────────────

def test_dal_mixing_clean_when_all_b():
    """All Pixhawk-supplied sensors at DAL B/C — no DAL mixing flag."""
    req = _pixhawk_minimal_tactical()
    resp = validate_hardware_config(req)
    assert "dal-mixing-violation" not in _codes(resp.violations)


# ─────────────────────── Redundancy ─────────────────────────

def test_tactical_requires_three_imu():
    """Tactical with 2 IMUs → redundancy-min-imu error."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="tactical",
        sensors=[
            SensorAssignment(sensor_id="tdk/icm-45686",  bus_kind="spi", bus_instance="SPI1"),
            SensorAssignment(sensor_id="tdk/icm-42688p", bus_kind="spi", bus_instance="SPI2"),
            SensorAssignment(sensor_id="bosch/bmp388",   bus_kind="spi", bus_instance="SPI5"),
            SensorAssignment(sensor_id="tdk/icp-20100",  bus_kind="spi", bus_instance="SPI5"),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert not resp.ok
    assert "redundancy-min-imu" in _codes(resp.violations)


# test_sounding_requires_two_baro REMOVED J-R7.7.5.23 — sounding out of scope.


def test_hobby_minima_relaxed():
    """Hobby with 1 IMU + 1 baro is fine (FTS warning gone v1.15)."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="hobby",
        sensors=[
            SensorAssignment(sensor_id="tdk/icm-45686", bus_kind="spi", bus_instance="SPI1"),
            SensorAssignment(sensor_id="bosch/bmp388",  bus_kind="spi", bus_instance="SPI5"),
        ],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert resp.ok, f"unexpected violations: {_codes(resp.violations)}"
    # FTS-required warning REMOVED v1.15 — fire-and-forget tactical scope.
    # Negative regression: code must never appear regardless of class.
    assert "redundancy-fts-required" not in _codes(resp.warnings)


def test_sitl_no_minima():
    """SITL accepts an empty sensor list."""
    req = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="sitl",
        sensors=[],
        protocols=[],
    )
    resp = validate_hardware_config(req)
    assert resp.ok


def test_tactical_emits_dal_a_warnings():
    """Tactical config still gets signed-bootloader + brownout warnings.

    FTS-required warning REMOVED 2026-05-12 — fire-and-forget tactical
    scope (HARDWARE_MASTER_PLAN.md v1.15). Negative regression: the
    code must not appear in the warning list.
    """
    resp = validate_hardware_config(_pixhawk_minimal_tactical())
    codes = _codes(resp.warnings)
    assert "redundancy-fts-required" not in codes, (
        "FTS-required warning was removed in v1.15; its presence indicates "
        "a regression (compatibility.yaml or hw_compatibility.py)."
    )
    assert "redundancy-brownout-failsafe-required" in codes


# ─────────────────────── HTTP layer ─────────────────────────

def test_endpoint_happy_path(client: TestClient):
    payload = _pixhawk_minimal_tactical().model_dump()
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["violations"] == []


def test_endpoint_returns_structured_violations(client: TestClient):
    """Errors must be JSON-structured (code + message + offending_field)."""
    payload = ValidateRequest(
        board_id="px4/fmu-v6x",
        mission_class="tactical",
        sensors=[
            SensorAssignment(sensor_id="ghost/nope", bus_kind="spi"),
        ],
        protocols=[],
    ).model_dump()
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert any(v["code"] == "unknown-sensor" for v in body["violations"])
    # Every violation has the four required fields
    for v in body["violations"]:
        assert "severity" in v
        assert "code" in v
        assert "message" in v
        # offending_field may be None — but the key must be present
        assert "offending_field" in v


def test_endpoint_rejects_unknown_mission_class(client: TestClient):
    """Pydantic enforces Literal — bad mission_class → 422."""
    bad = {
        "board_id": "px4/fmu-v6x",
        "mission_class": "interplanetary",
        "sensors": [],
        "protocols": [],
    }
    r = client.post("/api/hw/validate", json=bad)
    assert r.status_code == 422


def test_endpoint_rejects_missing_fields(client: TestClient):
    """Missing required field → 422."""
    bad = {"sensors": [], "protocols": []}
    r = client.post("/api/hw/validate", json=bad)
    assert r.status_code == 422


# ─────────────────────── Sprint 5: derivative boards ──────────────
#
# All 4 Pixhawk-class derivatives (6C / 6X-RT / CUAV X7+ / ARK V6X)
# share the Pixhawk 6X sensor + protocol superset via wildcard rules
# in compatibility.yaml. The tests below pin that contract: a hobby
# config (1 IMU + 1 baro + MAVLink) MUST validate cleanly on every
# derivative board, and a tactical config that lacks a GPS MUST fail
# the redundancy gate identically across all 5 boards.
#
# Per User Rule #1 (Backend-First): the catalog is the single source
# of truth. Adding a 6th board must NOT require code changes — only
# a new entry in boards.yaml + the wildcard rules already in place.
#
# @req SR-HW-VAL-001, SR-HW-VAL-002

ALL_BOARDS = [
    "px4/fmu-v6x",
    "px4/fmu-v6c",
    "px4/fmu-v6x-rt",
    "cuav/x7-plus",
    "ark/fmu-v6x",
]


@pytest.mark.parametrize("board_id", ALL_BOARDS)
def test_hobby_minimal_config_validates_for_every_board(
    client: TestClient, board_id: str
):
    """Every catalog board accepts the universal hobby minimum:
    1 IMU + 1 baro + MAVLink + UBX, mission_class=hobby.
    """
    payload = {
        "board_id": board_id,
        "mission_class": "hobby",
        "sensors": [
            {"sensor_id": "tdk/icm-45686", "bus_kind": "spi", "bus_instance": "SPI1"},
            {"sensor_id": "bosch/bmp388",  "bus_kind": "spi", "bus_instance": "SPI2"},
        ],
        "protocols": ["mavlink-v2", "ubx"],
    }
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, (
        f"Board '{board_id}' rejected hobby minimum: {body['violations']}"
    )


@pytest.mark.parametrize("board_id", ALL_BOARDS)
def test_tactical_without_gps_fails_redundancy_for_every_board(
    client: TestClient, board_id: str
):
    """The redundancy rule (`requires.min_gps_count >= 1` for tactical)
    must fire on every board — proving the rule is board-independent."""
    payload = {
        "board_id": board_id,
        "mission_class": "tactical",
        "sensors": [
            {"sensor_id": "tdk/icm-45686",  "bus_kind": "spi", "bus_instance": "SPI1"},
            {"sensor_id": "tdk/icm-42688p", "bus_kind": "spi", "bus_instance": "SPI2"},
            {"sensor_id": "bosch/bmi088",   "bus_kind": "spi", "bus_instance": "SPI3"},
            {"sensor_id": "bosch/bmp388",   "bus_kind": "spi", "bus_instance": "SPI5"},
            # NO GPS — this is the violation we want.
        ],
        "protocols": ["mavlink-v2"],
    }
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    codes = [v["code"] for v in body["violations"]]
    assert "redundancy-min-gps" in codes


@pytest.mark.parametrize("board_id", ALL_BOARDS)
def test_unsupported_bus_rejected_for_every_board(
    client: TestClient, board_id: str
):
    """No board in the catalog has an `analog` bus → rejection is
    universal."""
    payload = {
        "board_id": board_id,
        "mission_class": "sitl",
        "sensors": [
            {"sensor_id": "tdk/icm-45686", "bus_kind": "analog"},
        ],
        "protocols": [],
    }
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200
    body = r.json()
    codes = [v["code"] for v in body["violations"]]
    assert "bus-not-on-board" in codes


def test_pixhawk_6c_smaller_psu_budget_is_enforced(client: TestClient):
    """Pixhawk 6C declares psu_budget_w=10 (vs 6X's 15). A power-heavy
    config that fits 6X budget but exceeds 6C must be rejected on 6C
    only — proving the validator reads per-board power data."""
    # 30 × ZED-F9P @ ~430 mW each = ~12.9 W
    # 6C usable = 10 × (1 - 0.20) = 8 W → REJECT
    # 6X usable = 15 × (1 - 0.20) = 12 W → REJECT (also)
    # Use a tighter sensor count that is selectively rejected.
    # 22 × ZED-F9P ≈ 9.46 W; 6C usable 8 W → REJECT, 6X usable 12 W → OK
    sensors = [
        {"sensor_id": "ublox/zed-f9p", "bus_kind": "uart",
         "bus_instance": f"GPS{i}"}
        for i in range(22)
    ]
    base = {"sensors": sensors, "protocols": [], "mission_class": "sitl"}

    r6x = client.post("/api/hw/validate", json={**base, "board_id": "px4/fmu-v6x"})
    body6x = r6x.json()
    assert "power-budget-exceeded" not in [v["code"] for v in body6x["violations"]]

    r6c = client.post("/api/hw/validate", json={**base, "board_id": "px4/fmu-v6c"})
    body6c = r6c.json()
    assert "power-budget-exceeded" in [v["code"] for v in body6c["violations"]]
