#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The approximate mission-solver HTTP surface is permanently retired."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402
from m13_py.server.app import app  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    (
        "/api/mission/solve",
        "/api/mission/lambert",
        "/api/mission/lambert/triplet",
        "/api/mission/footprint",
        "/api/mission/pip",
        "/api/mission/cutoff",
        "/api/mission/disposal",
    ),
)
def test_retired_approximate_mission_routes_are_absent(
    client: TestClient,
    path: str,
) -> None:
    response = client.post(path, json={})
    assert response.status_code == 404


def test_reference_generator_route_remains_available(client: TestClient) -> None:
    response = client.post("/api/reference-trajectories/generate", json={})
    assert response.status_code == 422


def test_native_mission_solver_binding_is_absent() -> None:
    assert not hasattr(m13_py, "mission")
    assert not hasattr(m13_py.jihad_py, "mission")
