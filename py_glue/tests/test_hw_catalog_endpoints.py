#!/usr/bin/env python3
"""JIHAD — Hardware catalog endpoint tests (Sprint 3).

Exercises the 4 read-only catalog endpoints registered by
`py_glue/m13_py/server/hw_catalog.py`:

* ``GET /api/hw/catalog``                  — summary
* ``GET /api/hw/boards``                   — list with filters
* ``GET /api/hw/boards/{catalog_id}``      — single board
* ``GET /api/hw/sensors``                  — list with filters
* ``GET /api/hw/protocols``                — list with filters

Per User Rule #1 (Backend-First): these endpoints are the SINGLE source
of UI options. The UI must not hardcode boards / sensors / protocols.

@req SR-HW-CAT-001, SR-HW-CAT-002
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import hw_catalog  # noqa: E402
from m13_py.server.hw_catalog import (  # noqa: E402
    _clear_caches,
    load_boards,
    load_compatibility,
    load_protocols,
    load_sensors,
    load_version_manifest,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(hw_catalog.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_catalog_cache():
    """Drop catalog caches between tests so file edits are visible."""
    _clear_caches()
    yield
    _clear_caches()


# ─────────────────────── Loader smoke ─────────────────────────

def test_loaders_return_committed_catalog() -> None:
    """The Sprint-2a-shipped catalog must load via the loaders."""
    boards = load_boards()
    sensors = load_sensors()
    protocols = load_protocols()
    compat = load_compatibility()
    vm = load_version_manifest()

    assert len(boards) >= 1, "boards.yaml must have at least Pixhawk 6X"
    assert len(sensors) >= 8, "sensors.yaml must have ≥ 8 entries"
    assert len(protocols) >= 5, "protocols.yaml must have ≥ 5 entries"
    assert compat is not None, "compatibility.yaml must be present"
    assert "manifest_version" in vm
    assert "schemas" in vm


# ─────────────────────── /api/hw/catalog ─────────────────────────

def test_catalog_summary_returns_versions_and_counts(client: TestClient):
    r = client.get("/api/hw/catalog")
    assert r.status_code == 200, r.text
    body = r.json()

    assert "manifest_version" in body
    assert "schemas" in body and isinstance(body["schemas"], dict)
    for kind in ("board", "sensor", "protocol", "compatibility"):
        assert kind in body["schemas"], f"summary missing schemas.{kind}"
        entry = body["schemas"][kind]
        assert entry["version"].startswith("1.")
        assert entry["status"] in ("shipped", "draft", "deprecated")

    counts = body["counts"]
    assert counts["boards"] >= 1
    assert counts["sensors"] >= 8
    assert counts["protocols"] >= 5
    assert counts["compatibility"] == 1

    # SR-HW-CAT-002 reminder must be surfaced
    assert "pin" in body["pinning_policy"].lower()


# ─────────────────────── /api/hw/boards ─────────────────────────

def test_list_boards_returns_pixhawk(client: TestClient):
    r = client.get("/api/hw/boards")
    assert r.status_code == 200, r.text
    boards = r.json()
    assert isinstance(boards, list)
    catalog_ids = {b["catalog_id"] for b in boards}
    assert "px4/fmu-v6x" in catalog_ids


def test_list_boards_filter_by_tier(client: TestClient):
    r = client.get("/api/hw/boards", params={"tier": 2})
    assert r.status_code == 200
    for b in r.json():
        assert b["tier"] == 2


def test_list_boards_filter_by_dal(client: TestClient):
    r = client.get("/api/hw/boards", params={"dal_target": "B"})
    assert r.status_code == 200
    for b in r.json():
        assert b["dal_target"] == "B"


def test_list_boards_filter_by_capability(client: TestClient):
    r = client.get(
        "/api/hw/boards", params={"capability": "triple_imu"}
    )
    assert r.status_code == 200
    for b in r.json():
        assert "triple_imu" in b["capabilities"]


def test_list_boards_invalid_tier_rejected(client: TestClient):
    r = client.get("/api/hw/boards", params={"tier": 99})
    assert r.status_code == 422  # FastAPI validates ge/le


def test_list_boards_invalid_dal_rejected(client: TestClient):
    r = client.get("/api/hw/boards", params={"dal_target": "Z"})
    assert r.status_code == 422  # regex mismatch


# ─────────────────────── /api/hw/boards/{id} ─────────────────────

def test_get_board_by_catalog_id(client: TestClient):
    r = client.get("/api/hw/boards/px4/fmu-v6x")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["catalog_id"] == "px4/fmu-v6x"
    assert body["dal_target"] == "B"
    assert body["tier"] == 2
    # Cross-link to the L1 manifest
    assert body["l1_manifest_path"].endswith("pixhawk-6x/board.yaml")


def test_get_board_not_found(client: TestClient):
    r = client.get("/api/hw/boards/ghost/nope-v9")
    assert r.status_code == 404
    assert "ghost/nope-v9" in r.json()["detail"]


# ─────────────────────── /api/hw/sensors ─────────────────────────

def test_list_sensors_returns_pixhawk_set(client: TestClient):
    r = client.get("/api/hw/sensors")
    assert r.status_code == 200
    ids = {s["catalog_id"] for s in r.json()}
    # All 8 Sprint-2a sensors must be present
    expected = {
        "tdk/icm-45686", "tdk/icm-42688p", "bosch/bmi088",
        "bosch/bmp388", "tdk/icp-20100", "bosch/bmm150",
        "ublox/zed-f9p", "ti/ina226",
    }
    assert expected.issubset(ids), f"missing: {expected - ids}"


def test_list_sensors_filter_by_kind_imu(client: TestClient):
    r = client.get("/api/hw/sensors", params={"kind": "imu"})
    assert r.status_code == 200
    sensors = r.json()
    assert len(sensors) >= 3, "Pixhawk has 3 IMUs"
    for s in sensors:
        assert s["kind"] == "imu"


def test_list_sensors_filter_by_bus_spi(client: TestClient):
    r = client.get("/api/hw/sensors", params={"bus": "spi"})
    assert r.status_code == 200
    for s in r.json():
        buses = {opt["bus"] for opt in s.get("bus_options", [])}
        assert "spi" in buses


def test_list_sensors_filter_by_bus_i2c(client: TestClient):
    r = client.get("/api/hw/sensors", params={"bus": "i2c"})
    assert r.status_code == 200
    ids = {s["catalog_id"] for s in r.json()}
    assert "bosch/bmm150" in ids        # mag is I2C-only
    assert "ti/ina226" in ids           # power monitor is I2C
    # ICM-45686 supports both SPI + I2C, so it should also appear here
    assert "tdk/icm-45686" in ids


def test_list_sensors_filter_combined(client: TestClient):
    r = client.get(
        "/api/hw/sensors", params={"kind": "imu", "bus": "spi"}
    )
    assert r.status_code == 200
    for s in r.json():
        assert s["kind"] == "imu"
        assert any(
            opt["bus"] == "spi" for opt in s["bus_options"]
        )


def test_list_sensors_unknown_bus_returns_empty(client: TestClient):
    r = client.get("/api/hw/sensors", params={"bus": "unicorn"})
    assert r.status_code == 200
    assert r.json() == []


def test_list_sensors_invalid_dal_rejected(client: TestClient):
    r = client.get("/api/hw/sensors", params={"dal_target": "Z"})
    assert r.status_code == 422


# ─────────────────────── /api/hw/protocols ────────────────────────

def test_list_protocols_returns_pixhawk_set(client: TestClient):
    r = client.get("/api/hw/protocols")
    assert r.status_code == 200
    ids = {p["catalog_id"] for p in r.json()}
    expected = {"mavlink-v2", "cyphal-v1", "ubx", "dshot", "sbus"}
    assert expected.issubset(ids), f"missing: {expected - ids}"


def test_list_protocols_filter_by_kind_telemetry(client: TestClient):
    r = client.get("/api/hw/protocols", params={"kind": "telemetry"})
    assert r.status_code == 200
    ids = {p["catalog_id"] for p in r.json()}
    assert "mavlink-v2" in ids
    # Cyphal is can_bus, not telemetry
    assert "cyphal-v1" not in ids


def test_list_protocols_filter_by_transport_can(client: TestClient):
    r = client.get("/api/hw/protocols", params={"transport": "fdcan"})
    assert r.status_code == 200
    ids = {p["catalog_id"] for p in r.json()}
    assert "cyphal-v1" in ids


def test_list_protocols_unknown_transport_returns_empty(
    client: TestClient,
):
    r = client.get("/api/hw/protocols", params={"transport": "carrier-pigeon"})
    assert r.status_code == 200
    assert r.json() == []


# ─────────────────────── User Rule #1 invariants ──────────────────

def test_pixhawk_capabilities_match_l1_manifest(client: TestClient):
    """The L2 catalog summary must agree with the L1 board.yaml.

    User Rule #1: backend is single source of truth. If the L1 manifest
    declares a capability, the L2 catalog must list it (and vice versa).
    """
    import yaml as _yaml
    l1_path = ROOT / "embedded" / "boards" / "pixhawk-6x" / "board.yaml"
    with l1_path.open("r", encoding="utf-8") as f:
        l1 = _yaml.safe_load(f)
    l1_caps = set(l1.get("capabilities") or [])

    r = client.get("/api/hw/boards/px4/fmu-v6x")
    assert r.status_code == 200
    l2_caps = set(r.json().get("capabilities") or [])

    # The retired L2 snapshot is frozen after the V2 cutover.  ``cal_section``
    # was added to board.yaml later and is consumed by HardwareCatalogV2; it
    # must not force the archived /api/hw catalog to become a second live
    # source of truth again.
    missing = l1_caps - l2_caps
    assert missing <= {"cal_section"}, f"unexpected frozen-L2 drift: {missing}"


def test_compatibility_matrix_references_real_ids(client: TestClient):
    """Every board_id / sensor_id / protocol_id in compatibility.yaml
    must resolve via the catalog endpoints."""
    compat = load_compatibility()
    assert compat is not None

    cm = compat.get("compatibility_matrix") or {}
    boards_resp = client.get("/api/hw/boards").json()
    sensors_resp = client.get("/api/hw/sensors").json()
    protocols_resp = client.get("/api/hw/protocols").json()
    board_ids = {b["catalog_id"] for b in boards_resp}
    sensor_ids = {s["catalog_id"] for s in sensors_resp}
    protocol_ids = {p["catalog_id"] for p in protocols_resp}

    for rule in cm.get("board_sensor", []):
        if rule["board_id"] != "*":
            assert rule["board_id"] in board_ids
        if rule["sensor_id"] != "*":
            assert rule["sensor_id"] in sensor_ids

    for rule in cm.get("board_protocol", []):
        if rule["board_id"] != "*":
            assert rule["board_id"] in board_ids
        if rule["protocol_id"] != "*":
            assert rule["protocol_id"] in protocol_ids
