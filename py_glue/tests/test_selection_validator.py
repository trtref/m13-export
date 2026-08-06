"""R7.4.4 — Selection Validator API tests.

Validates that ``POST /api/design/simulation-scenarios/validate`` correctly checks
(rocket + board + algorithms) profile compatibility.

@req SR-SELECTION-VALIDATOR-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.selection_validator import (
    _reset_for_tests,
    validate_selection,
)


@pytest.fixture(autouse=True)
def _reset():
    _reset_for_tests()
    yield
    _reset_for_tests()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# 1. LQR + EKF15 on Pixhawk 6X (mcu) — both support mcu → valid
# ---------------------------------------------------------------------------
def test_validate_lqr_ekf15_pixhawk_valid(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {"control_id": "lqr", "nav_id": "ekf15"},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# 2. UKF15 on Pixhawk 6X (mcu) — excluded from mcu → invalid
# ---------------------------------------------------------------------------
def test_validate_ukf15_pixhawk_invalid(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {"nav_id": "ukf15"},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert len(body["errors"]) >= 1
    assert any("ukf15" in e["message"] for e in body["errors"])
    assert any("mcu" in e["message"] for e in body["errors"])


# ---------------------------------------------------------------------------
# 3. UKF15 on a linux board — valid (test via validate_selection with
#    board_profile_override so no real board.yaml is needed)
# ---------------------------------------------------------------------------
def test_validate_ukf15_on_linux_board() -> None:
    resp = validate_selection(
        rocket_id="qabthah1",
        board_id="virtual-linux",
        algorithms={"nav_id": "ukf15"},
        board_profile_override="linux",
    )
    assert resp.valid is True
    assert resp.errors == []


# ---------------------------------------------------------------------------
# 4. Unknown board → error with "board not found"
# ---------------------------------------------------------------------------
def test_validate_unknown_board_returns_error(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "ghost",
        "algorithms": {"nav_id": "ekf15"},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert any("board not found" in e["message"] for e in body["errors"])


# ---------------------------------------------------------------------------
# 5. errors and warnings are always lists
# ---------------------------------------------------------------------------
def test_validate_returns_errors_list(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {"nav_id": "ekf15"},
    })
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["errors"], list)
    assert isinstance(body["warnings"], list)


# ---------------------------------------------------------------------------
# 6. All mcu-compatible algorithms on Pixhawk → valid
# ---------------------------------------------------------------------------
def test_validate_all_mcu_algorithms_pass(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {
            "control_id": "lqr",
            "nav_id": "ekf15",
            "guidance_id": "optimal_pn",
            "alt_control_id": "three_loop",
        },
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# 7. Empty algorithms dict → valid (nothing to check)
# ---------------------------------------------------------------------------
def test_validate_empty_algorithms_valid(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# 8. Endpoint exists — POST /api/design/simulation-scenarios/validate returns 200 or 422,
#    never 404 (i.e. the route is registered)
# ---------------------------------------------------------------------------
def test_validate_endpoint_exists(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {},
    })
    assert r.status_code in (200, 422), f"expected 200 or 422, got {r.status_code}"
    assert r.status_code != 404


# ---------------------------------------------------------------------------
# 9. Unknown algorithm produces a warning (not an error)
# ---------------------------------------------------------------------------
def test_validate_unknown_algorithm_warns(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {"allocation_id": "nonexistent_algo"},
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert len(body["warnings"]) >= 1
    assert any("manifest not found" in w["message"] for w in body["warnings"])


# ---------------------------------------------------------------------------
# 10. Mixed valid + invalid algorithms — errors only for incompatible
# ---------------------------------------------------------------------------
def test_validate_mixed_valid_and_invalid(client: TestClient) -> None:
    r = client.post("/api/design/simulation-scenarios/validate", json={
        "rocket_id": "qabthah1",
        "board_id": "pixhawk-6x",
        "algorithms": {
            "control_id": "lqr",
            "nav_id": "ukf15",
        },
    })
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert len(body["errors"]) == 1
    assert body["errors"][0]["field"] == "nav_id"
