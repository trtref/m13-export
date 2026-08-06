"""J-UI-REACH-PH1.1 (Rule #16 F12 closure + Rule #13 fail-loud) — wire-level
proof that the Page 4.1 ``integrator`` dropdown actually reaches ``/api/runs``
and that any not-yet-wired option returns HTTP 422 with a structured
``detail.reason='integrator_not_supported'`` body instead of silently running
RK4 under a different label.

Pre-fix (verified by audit before this session): ``schemas.RunRequest`` did NOT
carry an ``integrator`` field at all, and ``web/src/api/sim.ts`` did not forward
it. The Page 4.1 dropdown wrote to a local ``RunConfigSpec.integrator`` that
went nowhere — pure UI vaporware.

Post-fix:
  • ``schemas.RunRequest.integrator`` includes RK4, fixed Euler and RKM4(5).
  • ``app.py::_build_full_simulator_from_request`` accepts those methods and
    raises
    HTTPException 422 with a structured detail for DOP853.
  • ``buildRunRequestPayload`` uses the shared RK4 system default.
  • ``useSimStore`` reads ``cfg.integrator`` from the Page 4.1 store.
  • The GNC dropdown exposes all three live methods and disables DOP853.

Proven via FastAPI TestClient — no mock for the schema/HTTP seam (Rule #14
wire-level + Rule #29 essential #4).

@req SR-CTL-WIRE-001 Rule #13 Rule #16 Rule #29 Rule #38 Rule #47
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(
    integrator: str | None = None,
) -> Dict[str, Any]:
    """Minimal RunRequest body. Stays away from launcher / target / closed-loop
    machinery so the test isolates the integrator gate."""
    body: Dict[str, Any] = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 2.0,
        "stop_on_ground_impact": True,
        # This test isolates numerical policy and intentionally avoids the
        # geodetic-origin requirements owned by the ECEF system default.
        "integration_frame": "flat_ned",
    }
    if integrator is not None:
        body["integrator"] = integrator
    return body


# ---------------------------------------------------------------------------
# Happy path — RK4 default + explicit RK4
# ---------------------------------------------------------------------------


def test_default_integrator_is_rk4_and_run_succeeds(client: TestClient) -> None:
    """No ``integrator`` field resolves to the system-owned RK4 default."""
    resp = client.post("/api/runs", json=_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # RunResponse top-level keys (Rule #36 — operator-visible KPIs).
    assert "preset" in body and "duration" in body and "history" in body, (
        f"unexpected response shape: {sorted(body)[:10]}..."
    )
    assert body["preset"] == "single_stage_tactical"


def test_explicit_rk4_run_succeeds(client: TestClient) -> None:
    resp = client.post("/api/runs", json=_payload(integrator="rk4"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Same shape — run reached the sim and produced telemetry.
    assert "history" in body and len(body["history"]) > 0


# ---------------------------------------------------------------------------
# J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — fixed-euler is now LIVE
# end-to-end (C++ SimConfig.integrator_kind = IntegratorKind::FixedEuler).
# DOP853 alone remains gated behind 422.
# ---------------------------------------------------------------------------


def test_fixed_euler_run_succeeds(client: TestClient) -> None:
    """J-SIM-INTEGRATOR-FIXED-EULER: fixed-euler is now LIVE in the
    C++ Simulator (debug-only Forward Euler step). The endpoint accepts
    it + the run produces telemetry."""
    resp = client.post("/api/runs", json=_payload(integrator="fixed-euler"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "history" in body and len(body["history"]) > 0


# ---------------------------------------------------------------------------
# J-SIM-INTEGRATOR-RK45 (2026-06-28) — rk45 is now LIVE end-to-end
# (C++ SimConfig.integrator_kind = IntegratorKind::Rk45, adaptive RKM4(5)).
# Only dop853 still gates behind 422.
# ---------------------------------------------------------------------------


def test_rk45_run_succeeds(client: TestClient) -> None:
    """J-SIM-INTEGRATOR-RK45: rk45 is now LIVE in the C++ Simulator
    (adaptive RKM4(5) for offline/design preview). The endpoint accepts
    it + the run produces telemetry."""
    resp = client.post("/api/runs", json=_payload(integrator="rk45"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "history" in body and len(body["history"]) > 0


def test_removed_gill_integrator_is_rejected_by_schema(
    client: TestClient,
) -> None:
    resp = client.post(
        "/api/runs",
        json=_payload(integrator="runge-kutta-gill-4"),
    )
    assert resp.status_code == 422
    assert "integrator" in resp.text


# ---------------------------------------------------------------------------
# Fail-loud — dop853 still 422 (Rule #13)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("requested", ["dop853"])
def test_unsupported_integrator_returns_422_with_structured_detail(
    client: TestClient, requested: str,
) -> None:
    """The remaining adaptive integrator (dop853) returns HTTP 422 (NOT a
    silent RK4 run, NOT a 500). The body MUST carry ``detail.reason`` so
    the UI/client can branch on it deterministically."""
    resp = client.post("/api/runs", json=_payload(integrator=requested))
    assert resp.status_code == 422, (
        f"integrator={requested!r}: expected 422 (Rule #13 fail-loud), "
        f"got {resp.status_code}; body={resp.text}"
    )
    body = resp.json()
    detail = body.get("detail")
    assert isinstance(detail, dict), f"detail should be a dict, got {type(detail).__name__}"
    assert detail.get("reason") == "integrator_not_supported"
    assert detail.get("requested") == requested
    # J-SIM-INTEGRATOR-RK45 (2026-06-28): supported now includes 'rk45'.
    assert detail.get("supported") == [
        "rk4",
        "fixed-euler",
        "rk45",
    ]
    # Operator-readable message + MOCK_DEBT pointer for the fix session.
    msg = detail.get("message", "")
    assert "rk4" in msg
    assert "MOCK_DEBT" in msg
    assert requested in msg


def test_invalid_integrator_value_rejected_by_pydantic_422(
    client: TestClient,
) -> None:
    """A value outside the closed enum (e.g. 'verlet') is rejected by
    Pydantic itself BEFORE the endpoint runs — proves the enum is closed
    (Rule #24 extensibility — closed enum + deprecation lane policy)."""
    resp = client.post("/api/runs", json=_payload(integrator="verlet"))
    assert resp.status_code == 422
    # Pydantic raises its own structured error; the integrator name MUST
    # appear in the response so the operator sees what to fix.
    assert "integrator" in resp.text


# ---------------------------------------------------------------------------
# Audience + schema wiring sanity (Rule #47)
# ---------------------------------------------------------------------------


def test_integrator_field_carries_operator_audience_tag() -> None:
    """The Phase R sweep tagged this field ``audience: operator`` — confirm
    the json_schema reflects that so the Rule #47 gate counts it correctly."""
    from m13_py.server import schemas

    schema = schemas.RunRequest.model_json_schema()
    prop = schema["properties"]["integrator"]
    assert prop.get("audience") == "operator", (
        f"integrator field should carry audience=operator per Rule #47; "
        f"got {prop.get('audience')!r}"
    )
    assert prop.get("enum") == [
        "rk4",
        "rk45",
        "dop853",
        "fixed-euler",
    ]
    assert prop.get("default") == "rk4"
    assert "launcher_handoff_policy" not in schema["properties"]
