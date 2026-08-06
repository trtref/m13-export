#!/usr/bin/env python3
"""Stage-6 hard-cutover protocol equivalence.

The Pixhawk/ICM-45686 transport truth must stay identical across the canonical
``HardwareCatalogV2`` payload, a durable ``HardwareConfigurationV2`` record,
its topology-derived physical probe plan, and the unified Stage-6 workspace.
The retired component/probe endpoints and the deleted Page 6.2/6.6 surfaces
are asserted absent so this test cannot accidentally preserve split-brain UI.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_PEQ = "eng:epw:engineer|operator|flight_director|approver|viewer"
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_PEQ)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server import hardware_configurations as hc  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Use production routing with isolated durable stores."""

    monkeypatch.setenv("JIHAD_USERS", _JIHAD_USERS_PEQ)
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit-chain.db")
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()

    monkeypatch.setattr(hc, "_DB_PATH", tmp_path / "hardware-configurations.db")
    monkeypatch.setattr(hc, "_DB_INITIALIZED", False)
    monkeypatch.setattr(hc, "_MATERIALIZATION_ROOT", tmp_path / "materialized")
    with hc._LOCK:  # type: ignore[attr-defined]
        hc._STORE.clear()  # type: ignore[attr-defined]

    with TestClient(create_app()) as test_client:
        login = test_client.post(
            "/api/auth/login", json={"username": "eng", "password": "epw"}
        )
        assert login.status_code == 200, login.text
        test_client.headers.update(
            {"Authorization": f"Bearer {login.json()['token']}"}
        )
        yield test_client

    with hc._LOCK:  # type: ignore[attr-defined]
        hc._STORE.clear()  # type: ignore[attr-defined]
    hc._DB_INITIALIZED = False  # type: ignore[attr-defined]


def _configuration_payload(endpoint: dict[str, object]) -> dict[str, object]:
    return {
        "configuration": {
            "schema_version": 2,
            "identity": {
                "vehicle_id": "vehicle-protocol-equivalence",
                "vehicle_signed_hash": "1" * 64,
            },
            "board": {
                "component_id": "board/pixhawk-6x",
                "board_profile": "mcu",
            },
            "components": [
                {
                    "instance_id": "imu-icm45686-primary",
                    "catalog_id": "component/imu-icm45686",
                    "role": "imu",
                    "redundancy_group": "nav-a",
                }
            ],
            "assignments": [
                {
                    "component_instance_id": "imu-icm45686-primary",
                    "board_endpoint_id": endpoint["id"],
                    "transport": str(endpoint["transport"]).lower(),
                    "bus_instance": endpoint["bus_instance"],
                    "driver_id": endpoint["driver_id"],
                    "pin_aliases": endpoint["pin_aliases"],
                }
            ],
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        }
    }


def test_pixhawk_icm45686_spi3_truth_reaches_configuration_probe_plan_and_ui(
    client: TestClient,
) -> None:
    catalog_response = client.get("/api/hardware/catalog")
    assert catalog_response.status_code == 200, catalog_response.text
    catalog = catalog_response.json()
    assert catalog["schema_version"] == 2
    assert len(catalog["snapshot_sha256"]) == 64

    endpoint = next(
        row
        for row in catalog["endpoints"]
        if row["id"] == "endpoint/pixhawk-6x/imu_redundant_1"
    )
    assert "component/imu-icm45686" in endpoint["compatible_item_ids"]
    assert endpoint["transport"] == "spi"
    assert endpoint["bus_instance"] == "SPI3"
    assert endpoint["driver_id"] == "driver/drivers_imu_icm45686"
    assert endpoint["runtime_status"] == "available"
    assert endpoint["source"].endswith("embedded/boards/pixhawk-6x/default.bsp")
    assert endpoint["source_line"] > 0

    created_response = client.post(
        "/api/hardware-configurations",
        json=_configuration_payload(endpoint),
    )
    assert created_response.status_code == 201, created_response.text
    created = created_response.json()
    configuration_id = created["configuration_id"]
    assignment = created["configuration"]["assignments"][0]
    assert assignment["board_endpoint_id"] == endpoint["id"]
    assert assignment["transport"] == endpoint["transport"].lower()
    assert assignment["bus_instance"] == endpoint["bus_instance"]
    assert assignment["driver_id"] == endpoint["driver_id"]
    assert assignment["pin_aliases"] == endpoint["pin_aliases"]

    topology_response = client.get(
        f"/api/hardware-configurations/{configuration_id}/topology"
    )
    probe_response = client.get(
        f"/api/hardware-configurations/{configuration_id}/probe-plan"
    )
    assert topology_response.status_code == 200, topology_response.text
    assert probe_response.status_code == 200, probe_response.text
    topology = topology_response.json()
    probe_plan = probe_response.json()

    topology_edge = next(
        row for row in topology["edges"] if row["endpoint_id"] == endpoint["id"]
    )
    probe_channel = next(
        row for row in probe_plan["channels"] if row["endpoint_id"] == endpoint["id"]
    )
    for row in (topology_edge, probe_channel):
        assert row["transport"] == "spi"
        assert row["bus_instance"] == "SPI3"
        assert row["driver_id"] == "driver/drivers_imu_icm45686"
        assert row["pin_aliases"] == endpoint["pin_aliases"]
    assert probe_channel["channel_id"] == topology_edge["edge_id"]
    assert probe_plan["channel_ids"] == [row["edge_id"] for row in topology["edges"]]
    assert probe_plan["topology_fingerprint"] == created["topology_fingerprint"]

    # Hard cutover: the old split routes are not production contracts.
    assert client.get("/api/components/board-protocols").status_code == 404
    assert client.post("/api/hardware/wiring/probe", json={}).status_code == 404

    api_source = (ROOT / "web/src/api/hardwareConfigurations.ts").read_text(
        encoding="utf-8"
    )
    store_source = (ROOT / "web/src/stores/useHardwareStore.ts").read_text(
        encoding="utf-8"
    )
    workspace_source = (
        ROOT / "web/src/views/stage6/HardwareConfiguratorView.vue"
    ).read_text(encoding="utf-8")
    assert 'const HARDWARE_CATALOG_PATH = "/hardware/catalog"' in api_source
    assert 'const HARDWARE_CONFIGURATIONS_PATH = "/hardware-configurations"' in api_source
    assert "getHardwareProbePlan" in api_source
    assert "fetchHardwareCatalogV2" in store_source
    assert "getHardwareProbePlan" in store_source
    assert "currentProbePlan" in workspace_source
    assert "HardwareTopologyCanvas" in workspace_source
    assert not (ROOT / "web/src/views/stage6/Page62Wiring.vue").exists()
    assert not (ROOT / "web/src/views/stage6/Page66Comms.vue").exists()
