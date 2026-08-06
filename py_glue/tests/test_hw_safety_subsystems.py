#!/usr/bin/env python3
"""JIHAD — Safety subsystems catalog tests (Sprint 7).

Exercises the COTS pyro catalog entry:

  * `featherweight/pyro-computer` (kind: pyro_driver_cots, DAL B + DAL-A inherited)

Per HARDWARE_MASTER_PLAN.md v1.13 (COTS-only): JIHAD code is DAL-B —
DAL-A safety properties are inherited from the vendor's certification
declared in `dal_inherited_from`. Recovery kits are outside this catalog.

The tests pin:
  - The pyro entry appears in `/api/hw/sensors` (catalog-presence)
  - The `dal_inherited_from` field is non-null on DAL-B safety entries
    that claim DAL-A vendor cert (Featherweight)
  - `/api/hw/sensors?kind=pyro_driver_cots` returns exactly the pyro set
  - `/api/hw/sensors?kind=fts_receiver_cots` returns 0 entries (kind
    REMOVED v1.15 — negative regression)
  - Compatibility validator accepts pyro on every Pixhawk-class board
    via the wildcard rules (`board_id: "*"`)

@req SR-HW-IGNITER-001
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

from m13_py.server import hw_catalog, hw_compatibility  # noqa: E402
from m13_py.server.hw_catalog import _clear_caches  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(hw_catalog.router)
    app.include_router(hw_compatibility.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_cache():
    _clear_caches()
    yield
    _clear_caches()


# ─────────────────────── Catalog presence ─────────────────────────

SAFETY_IDS = [
    "featherweight/pyro-computer",
    # nasa/rdc-fts REMOVED 2026-05-12 — fire-and-forget tactical
    # (HARDWARE_MASTER_PLAN.md v1.15).
]


@pytest.mark.parametrize("catalog_id", SAFETY_IDS)
def test_safety_subsystem_present_in_catalog(
    client: TestClient, catalog_id: str
):
    """Every Sprint-7 safety entry surfaces via /api/hw/sensors."""
    r = client.get("/api/hw/sensors")
    assert r.status_code == 200
    ids = {s["catalog_id"] for s in r.json()}
    assert catalog_id in ids, f"Missing catalog_id: {catalog_id}"


def test_pyro_filter_returns_exactly_pyro_set(client: TestClient):
    r = client.get("/api/hw/sensors", params={"kind": "pyro_driver_cots"})
    assert r.status_code == 200
    ids = {s["catalog_id"] for s in r.json()}
    assert ids == {"featherweight/pyro-computer"}


def test_fts_kind_removed_from_catalog(client: TestClient):
    """FTS receiver REMOVED 2026-05-12 — fire-and-forget tactical scope.
    `?kind=fts_receiver_cots` MUST return 0 entries (kind unknown)."""
    r = client.get("/api/hw/sensors", params={"kind": "fts_receiver_cots"})
    assert r.status_code == 200
    assert r.json() == [], (
        "fts_receiver_cots must not produce any catalog entries "
        "— see HARDWARE_MASTER_PLAN.md v1.15 (downlink-only, no RF uplink)."
    )
    # Confirm the former FTS catalog ID is absent.
    all_ids = {s["catalog_id"] for s in client.get("/api/hw/sensors").json()}
    assert "nasa/rdc-fts" not in all_ids


def test_recovery_kind_removed_from_catalog(client: TestClient):
    """Recovery kits REMOVED 2026-05-11 — tactical scope.
    `?kind=recovery_kit_cots` MUST return 0 entries (kind unknown)."""
    r = client.get("/api/hw/sensors", params={"kind": "recovery_kit_cots"})
    assert r.status_code == 200
    assert r.json() == [], (
        "recovery_kit_cots must not produce any catalog entries "
        "— see HARDWARE_MASTER_PLAN.md v1.13."
    )
    # Confirm the two former recovery catalog IDs are absent.
    all_ids = {s["catalog_id"] for s in client.get("/api/hw/sensors").json()}
    assert "perfectflite/stratologger-cf" not in all_ids
    assert "eggtimer/quark" not in all_ids


# ─────────────────────── DAL inheritance contract ─────────────────

DAL_A_INHERITED_IDS = [
    "featherweight/pyro-computer",
    # nasa/rdc-fts REMOVED 2026-05-12 — see module docstring.
]


@pytest.mark.parametrize("catalog_id", DAL_A_INHERITED_IDS)
def test_dal_inherited_from_declared(
    client: TestClient, catalog_id: str
):
    """DAL-B safety entries that claim DAL-A vendor cert MUST declare
    `dal_inherited_from`. Per master plan v1.2: JIHAD's DAL-B code only
    inherits DAL-A *if* the cert source is documented."""
    r = client.get("/api/hw/sensors")
    assert r.status_code == 200
    by_id = {s["catalog_id"]: s for s in r.json()}
    entry = by_id[catalog_id]
    assert entry["dal_target"] == "B"
    assert entry.get("dal_inherited_from"), (
        f"{catalog_id}: dal_inherited_from missing — DAL-A claim not "
        f"backed by vendor cert"
    )
    assert len(entry["dal_inherited_from"]) >= 10  # not a placeholder


# ─────────────────────── Compatibility wildcards ──────────────────

ALL_BOARDS = [
    "px4/fmu-v6x",
    "px4/fmu-v6c",
    "px4/fmu-v6x-rt",
    "cuav/x7-plus",
    "ark/fmu-v6x",
    "micoair/h743",   # v1.16 dual-board policy — SECONDARY flight target
]


@pytest.mark.parametrize("board_id", ALL_BOARDS)
def test_pyro_assignable_to_every_board(client: TestClient, board_id: str):
    """Featherweight pyro on UART must validate cleanly on every
    Pixhawk-class board (wildcard rule in compatibility.yaml)."""
    payload = {
        "board_id": board_id,
        "mission_class": "hobby",
        "sensors": [
            {"sensor_id": "tdk/icm-45686", "bus_kind": "spi", "bus_instance": "SPI1"},
            {"sensor_id": "bosch/bmp388",  "bus_kind": "spi", "bus_instance": "SPI2"},
            {"sensor_id": "featherweight/pyro-computer",
             "bus_kind": "uart", "bus_instance": "TELEM1"},
        ],
        "protocols": ["mavlink-v2"],
    }
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    codes = [v["code"] for v in body["violations"]]
    # The compatibility-matrix rule MUST NOT fire (the wildcard allows it).
    assert "incompatible-board-sensor" not in codes


# ─────────────────────── Tactical config integration ──────────────

def test_tactical_with_full_safety_stack_validates(client: TestClient):
    """A tactical config with triple-IMU + dual-baro + GPS + pyro
    must pass the redundancy + compatibility gates."""
    payload = {
        "board_id": "px4/fmu-v6x",
        "mission_class": "tactical",
        "sensors": [
            {"sensor_id": "tdk/icm-45686",  "bus_kind": "spi",  "bus_instance": "SPI1"},
            {"sensor_id": "tdk/icm-42688p", "bus_kind": "spi",  "bus_instance": "SPI2"},
            {"sensor_id": "bosch/bmi088",   "bus_kind": "spi",  "bus_instance": "SPI3"},
            {"sensor_id": "bosch/bmp388",   "bus_kind": "spi",  "bus_instance": "SPI5"},
            {"sensor_id": "tdk/icp-20100",  "bus_kind": "spi",  "bus_instance": "SPI5"},
            {"sensor_id": "ublox/zed-f9p",  "bus_kind": "uart", "bus_instance": "GPS1"},
            {"sensor_id": "featherweight/pyro-computer",
             "bus_kind": "uart", "bus_instance": "TELEM3"},
        ],
        "protocols": ["mavlink-v2", "ubx", "cyphal-v1"],
    }
    r = client.post("/api/hw/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # No errors — tactical redundancy minima are satisfied.
    assert body["ok"] is True, f"unexpected errors: {body['violations']}"
    assert body["summary"]["imu_count"] == 3
    assert body["summary"]["baro_count"] == 2
    assert body["summary"]["gps_count"] == 1
    # FTS-required warning REMOVED v1.15 — verify it doesn't fire.
    warning_codes = [w["code"] for w in body["warnings"]]
    assert "redundancy-fts-required" not in warning_codes
