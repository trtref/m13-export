"""Wire-level coverage for 6-DOF Earth-rotation apparent acceleration flags.

The C++ EOM already had Coriolis / centrifugal switches, and pybind exposed
them, but the server builder and GNC entry gate did not provide a real operator
path. These tests pin the corrected REST contract:

* Coriolis reaches ``RocketDynamics`` and measurably changes the trajectory;
* Coriolis requires an explicit launch latitude (no silent equator frame);
* centrifugal remains fail-loud until a non-effective J2/J2J3J4 gravity model is
  selectable, avoiding double-counting with Constant/Somigliana gravity.

@req F-ENV-1 J-R-ENV-3 Rule #10 Rule #16 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides) -> dict:
    body = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 20.0,
        "history_min_dt": 0.5,
        "launch_pitch_deg": 80.0,
        "launch_heading_deg": 90.0,
        "launch_latitude_deg": 45.0,
        "stop_on_ground_impact": True,
    }
    body.update(overrides)
    return body


def _run(client: TestClient, **overrides) -> dict:
    r = client.post("/api/runs", json=_payload(**overrides))
    assert r.status_code == 200, r.text
    return r.json()


def test_coriolis_flag_reaches_rocket_dynamics(client: TestClient) -> None:
    """Same request except ``enable_coriolis_force`` must not be bit-identical.

    At 45° latitude, a pitched eastbound launch accumulates a visible NED-north
    offset from the Coriolis term. This proves the REST field reaches the C++
    6-DOF EOM instead of dying in the Python builder.
    """
    inertial_ned = _run(client, enable_coriolis_force=False)
    coriolis = _run(client, enable_coriolis_force=True)

    off_hist = inertial_ned["history"]
    on_hist = coriolis["history"]
    assert len(off_hist) == len(on_hist)
    assert any(a != b for a, b in zip(off_hist, on_hist))

    off_final_north = off_hist[-1]["pos_ned"][0]
    on_final_north = on_hist[-1]["pos_ned"][0]
    assert abs(on_final_north - off_final_north) > 0.1, (
        off_final_north,
        on_final_north,
    )


def test_coriolis_requires_launch_latitude(client: TestClient) -> None:
    r = client.post(
        "/api/runs",
        json=_payload(launch_latitude_deg=None, enable_coriolis_force=True),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "earth_rotation_requires_launch_latitude"
    assert "launch_latitude_deg" in detail["message"]


def test_centrifugal_is_fail_loud_until_j2_gravity_selector(client: TestClient) -> None:
    r = client.post(
        "/api/runs",
        json=_payload(enable_centrifugal_force=True),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "centrifugal_requires_j2_gravity"
    assert "J2/J2J3J4" in detail["message"]

