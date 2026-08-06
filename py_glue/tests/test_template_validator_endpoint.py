#!/usr/bin/env python3
"""Tests for /api/template/validate — Phase 10 C++ binding round-trip.

Exercises the full path UI → FastAPI → DTO → C++ ``validate_template``
→ DTO → JSON. Schema and clause-level correctness are tested separately
(see ``core_cpp/tests/test_template_validator.cpp`` — 24 cases).

@req SR-MIS-011 SR-DES-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server.template_validator import TemplateInputDTO  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _good_payload() -> dict:
    """Same template as the C++ test's ``good_template()`` — should pass."""
    return TemplateInputDTO(
        name="Qabthah-test",
        family="single_stage_tactical",  # sounding_rocket REMOVED J-R7.7.5.23
        stages=1,
        mass_dry=80.0,
        mass_propellant=50.0,
        Ixx_full=5.0, Iyy_full=60.0, Izz_full=60.0,
        Ixx_empty=3.5, Iyy_empty=35.0, Izz_empty=35.0,
        xcg_full=1.5, xcg_empty=1.4,  # delta < L_ref to silence C12 warn
        S_ref=0.0314, L_ref=0.20, D_body=0.20,
        xcp_full=1.8, xcp_empty=1.7,  # positive static margin
        thrust_times_s=[0.0, 0.1, 1.0, 4.0, 5.5, 6.0],
        thrust_newton=[0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0],
        burn_time_s=6.0,
        fin_count=4,
        actuator_count=4,
        loop_rate_hz=100.0,
        dt_sim_s=0.01,
        duration_s=30.0,
    ).model_dump()


def test_validate_endpoint_good_template_passes(client: TestClient) -> None:
    r = client.post("/api/template/validate", json=_good_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] is True
    assert body["error_count"] == 0
    assert len(body["results"]) == 14


def test_validate_endpoint_returns_severity_strings(client: TestClient) -> None:
    """Severity must come out as 'info'/'warning'/'error', never as enum int."""
    r = client.post("/api/template/validate", json=_good_payload())
    assert r.status_code == 200
    body = r.json()
    severities = {res["severity"] for res in body["results"]}
    assert severities <= {"info", "warning", "error"}


def test_validate_endpoint_catches_inertia_violation(client: TestClient) -> None:
    payload = _good_payload()
    payload["Ixx_full"] = -1.0  # violates C3
    r = client.post("/api/template/validate", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    codes = [res["code"] for res in body["results"] if res["severity"] == "error"]
    assert any(c.startswith("C3_") for c in codes)


def test_validate_endpoint_catches_negative_thrust(client: TestClient) -> None:
    payload = _good_payload()
    payload["thrust_newton"][2] = -100.0  # violates C6
    r = client.post("/api/template/validate", json=payload)
    body = r.json()
    assert body["valid"] is False
    assert any(res["code"] == "C6_THRUST_NEGATIVE" for res in body["results"])


def test_validate_endpoint_catches_loop_faster_than_dt(client: TestClient) -> None:
    payload = _good_payload()
    payload["loop_rate_hz"] = 5000.0
    payload["dt_sim_s"] = 0.01  # period 2 ms < dt 10 ms — violates C14
    r = client.post("/api/template/validate", json=payload)
    body = r.json()
    assert body["valid"] is False
    assert any(res["code"] == "C14_LOOP_FASTER_THAN_DT" for res in body["results"])


def test_validate_endpoint_minimal_empty_template(client: TestClient) -> None:
    """Even a totally-empty payload must round-trip without crashing."""
    r = client.post("/api/template/validate", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False  # missing name + zero masses + empty thrust
    assert body["error_count"] >= 3
