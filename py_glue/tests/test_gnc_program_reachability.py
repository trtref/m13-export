"""Predictive guidance-program reachability at the Stage-3 validation boundary."""

from __future__ import annotations

from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.gnc_config import default_gnc_config


def _payload(*, guard: str = "time_since_start", value: float | None = 15.0,
             dwell_s: float = 0.0) -> dict:
    payload = default_gnc_config().model_dump(by_alias=True)
    payload["guidance"]["program"] = [
        {
            "lawId": "boost-alt-hold",
            "guard": guard,
            "guardValue": value,
            "guardDwellS": dwell_s,
        },
        {"lawId": "pn-biased", "guard": "manual", "guardValue": None},
    ]
    payload["guidance"]["perPhase"] = None
    return payload


def _validate(payload: dict, query: str = "") -> dict:
    with TestClient(create_app()) as client:
        response = client.post(f"/api/gnc-config/validate{query}", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_warns_that_time_guard_reachability_was_not_evaluated() -> None:
    body = _validate(_payload())
    assert body["valid"] is True
    assert body["readiness"]["isReady"] is True
    assert body["warnings"] == [
        {
            "loc": ["guidance", "program", "1"],
            "msg": body["warnings"][0]["msg"],
            "type": "reachability.guidance_phase_not_evaluated",
        }
    ]
    assert "no-control diagnostic is not an upper bound" in body["warnings"][0]["msg"]


def test_warns_pn_biased_is_unreachable_before_predicted_termination() -> None:
    body = _validate(
        _payload(value=15.0),
        "?expected_flight_end_s=13.73&"
        "expected_flight_end_source=current%20reference&"
        "expected_flight_end_basis=closed_loop_current",
    )
    assert body["valid"] is True
    assert body["errors"] == []
    warning = body["warnings"][0]
    assert warning["loc"] == ["guidance", "program", "1"]
    assert warning["type"] == "reachability.guidance_phase_predicted_unreachable"
    assert "stage 2 (pn-biased)" in warning["msg"]
    assert "15.00 s" in warning["msg"]
    assert "13.73 s" in warning["msg"]
    assert "current reference" in warning["msg"]


def test_reachable_time_guard_has_no_warning() -> None:
    body = _validate(
        _payload(value=10.0),
        "?expected_flight_end_s=13.73&"
        "expected_flight_end_source=current%20reference&"
        "expected_flight_end_basis=closed_loop_current",
    )
    assert body["warnings"] == []


def test_guard_dwell_is_included_in_earliest_transition_time() -> None:
    body = _validate(
        _payload(value=13.0, dwell_s=1.0),
        "?expected_flight_end_s=13.73&"
        "expected_flight_end_source=mission%20reference&"
        "expected_flight_end_basis=mission_reference",
    )
    assert len(body["warnings"]) == 1
    assert "14.00 s" in body["warnings"][0]["msg"]


def test_runtime_state_guard_is_not_guessed_from_time_horizon() -> None:
    body = _validate(
        _payload(guard="burnout", value=None),
        "?expected_flight_end_s=13.73&"
        "expected_flight_end_source=mission%20reference&"
        "expected_flight_end_basis=mission_reference",
    )
    assert body["warnings"] == []


def test_rejects_no_control_or_unproven_reachability_horizons() -> None:
    with TestClient(create_app()) as client:
        missing_basis = client.post(
            "/api/gnc-config/validate?expected_flight_end_s=4.68",
            json=_payload(),
        )
        no_control = client.post(
            "/api/gnc-config/validate?expected_flight_end_s=4.68&"
            "expected_flight_end_basis=no_control_diagnostic",
            json=_payload(),
        )
    assert missing_basis.status_code == 422
    assert "expected_flight_end_basis is required" in missing_basis.text
    assert no_control.status_code == 422
    assert "closed_loop_current" in no_control.text
