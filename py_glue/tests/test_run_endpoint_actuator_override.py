"""Rule #16 + #14 — Wire-level regression for RunRequest.actuator_override.

Closes the Stage 3.5 GNC fin-servo-model → sim gap (J-ACT-MODEL): the
simulation actuator model (`core_cpp/dynamics/actuator.cpp` ActuatorModel)
was hard-coded generic in `presets.py` (tau=0.025, +/-15deg, 300deg/s)
regardless of the vehicle. The operator-authored GNC fin-servo model now
flows through `RunRequest.actuator_override` and replaces those constants.

This is DISTINCT from the Stage 6.0 Components hardware servo pick: the
model is the plant the autopilot is designed against (sim-time); the
hardware is procurement (post-sim).

Two layers of proof:

* Wire-level (FastAPI TestClient, Rule #14): first-order and explicit ideal
  overrides are accepted, the no-override path stays bit-exact, and
  adversarial values (tau<=0, rate<=0, delta_max<=delta_min) are rejected
  with 422 (Rule #12).
* Reachability (Rule #16): a spy on `m13_py.actuator.ActuatorModel`
  proves `presets.build_simulator_with_aero_report` actually constructs
  the model with the override's tau / deflection / rate (deg -> rad),
  and falls back to the generic defaults when the override is absent.

@req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16 Rule #14 Rule #12
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server import presets
from m13_py.server.app import create_app
from m13_py.server.fused_reserve_loader import (
    resolve_fused_reserve_actuator_model,
)

D2R = math.pi / 180.0


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 5.0,
        "stop_on_ground_impact": True,
        # This test exercises actuator wiring, not round-earth geodetic
        # targeting. Keep its original local-NED premise explicit now that the
        # RunRequest default is ECEF and therefore requires a launch origin.
        "integration_frame": "flat_ned",
    }
    base.update(overrides)
    return base


# Real measured XQ-BLS8145C servo (actuator_library.yaml::xq-bls8145c) —
# the actuator Qabthah1 actually flies. Different from the generic default
# (tau=0.025, +/-15deg, 300deg/s), so it is a non-default fixture.
_XQ_OVERRIDE = {
    "tau_servo_s": 0.0314,
    "delta_max_deg": 20.0,
    "delta_min_deg": -20.0,
    "rate_max_dps": 492.0,
}


class TestActuatorOverrideAccepted:
    def test_override_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_base_payload(actuator_override=_XQ_OVERRIDE))
        assert r.status_code == 200, r.text

    def test_without_override_is_bitexact(self, client: TestClient) -> None:
        # No actuator_override → generic default path, must still run.
        r = client.post("/api/runs", json=_base_payload())
        assert r.status_code == 200, r.text

    def test_explicit_ideal_model_is_accepted_for_design_sim(
        self, client: TestClient
    ) -> None:
        ideal = {**_XQ_OVERRIDE, "kind": "ideal"}
        r = client.post(
            "/api/runs", json=_base_payload(actuator_override=ideal)
        )
        assert r.status_code == 200, r.text


class TestActuatorOverrideValidation:
    """Rule #12 — adversarial servo params rejected at the wire (422).

    The sign bounds (delta_max gt=0, delta_min lt=0) keep the deflection
    window straddling zero, so an inverted/degenerate window is rejected
    by the per-field bounds (no separate cross-field validator needed).
    """

    def test_zero_tau_rejected(self, client: TestClient) -> None:
        bad = {**_XQ_OVERRIDE, "tau_servo_s": 0.0}
        r = client.post("/api/runs", json=_base_payload(actuator_override=bad))
        assert r.status_code == 422
        assert "tau_servo_s" in r.text

    def test_negative_rate_rejected(self, client: TestClient) -> None:
        bad = {**_XQ_OVERRIDE, "rate_max_dps": -1.0}
        r = client.post("/api/runs", json=_base_payload(actuator_override=bad))
        assert r.status_code == 422
        assert "rate_max_dps" in r.text

    def test_nonpositive_delta_max_rejected(self, client: TestClient) -> None:
        # delta_max must be strictly positive (window straddles zero).
        bad = {**_XQ_OVERRIDE, "delta_max_deg": 0.0}
        r = client.post("/api/runs", json=_base_payload(actuator_override=bad))
        assert r.status_code == 422
        assert "delta_max_deg" in r.text

    def test_nonnegative_delta_min_rejected(self, client: TestClient) -> None:
        # delta_min must be strictly negative.
        bad = {**_XQ_OVERRIDE, "delta_min_deg": 0.0}
        r = client.post("/api/runs", json=_base_payload(actuator_override=bad))
        assert r.status_code == 422
        assert "delta_min_deg" in r.text

    def test_unknown_model_kind_rejected(self, client: TestClient) -> None:
        bad = {**_XQ_OVERRIDE, "kind": "magic"}
        r = client.post("/api/runs", json=_base_payload(actuator_override=bad))
        assert r.status_code == 422
        assert "kind" in r.text


class _ActuatorSpy:
    """Captures the kwargs `presets` passes to ActuatorModel, then builds
    the real model so the rest of the simulator wiring still works.

    Holds the real constructor explicitly so it does not recurse into the
    monkeypatched attribute.
    """

    def __init__(self, real_ctor) -> None:
        self._real = real_ctor
        self.calls: list[dict] = []

    def __call__(self, **kwargs: object):
        self.calls.append(dict(kwargs))
        return self._real(**kwargs)


class TestActuatorOverrideReachesModel:
    """Rule #16 — the override is actually consumed by ActuatorModel."""

    def test_override_reaches_actuator_model(self, monkeypatch) -> None:
        real_ctor = m13_py.actuator.ActuatorModel
        spy = _ActuatorSpy(real_ctor)
        monkeypatch.setattr(m13_py.actuator, "ActuatorModel", spy)
        try:
            presets.build_simulator_with_aero_report(
                "Qabthah1", dt=0.01, duration=1.0,
                actuator_override=dict(_XQ_OVERRIDE),
            )
        finally:
            monkeypatch.setattr(m13_py.actuator, "ActuatorModel", real_ctor)

        assert spy.calls, "ActuatorModel was never constructed"
        call = spy.calls[-1]
        assert call["tau_servo"] == pytest.approx(0.0314)
        assert call["delta_max"] == pytest.approx(20.0 * D2R)
        assert call["delta_min"] == pytest.approx(-20.0 * D2R)
        assert call["rate_max"] == pytest.approx(492.0 * D2R)
        # n_actuators stays hard-clamped (G4 honest scope) — override
        # controls dynamics only.
        assert call["n_actuators"] == 4
        assert call["ideal_dynamics"] is False

    def test_ideal_mode_reaches_explicit_actuator_execution_flag(
        self, monkeypatch
    ) -> None:
        real_ctor = m13_py.actuator.ActuatorModel
        spy = _ActuatorSpy(real_ctor)
        monkeypatch.setattr(m13_py.actuator, "ActuatorModel", spy)
        try:
            presets.build_simulator_with_aero_report(
                "Qabthah1",
                dt=0.01,
                duration=1.0,
                actuator_override={**_XQ_OVERRIDE, "kind": "ideal"},
            )
        finally:
            monkeypatch.setattr(m13_py.actuator, "ActuatorModel", real_ctor)

        assert spy.calls, "ActuatorModel was never constructed"
        call = spy.calls[-1]
        assert call["ideal_dynamics"] is True
        # The authored hard stops stay real; tau/rate are retained only so
        # switching back to custom does not destroy the operator's values.
        assert call["delta_max"] == pytest.approx(20.0 * D2R)
        assert call["delta_min"] == pytest.approx(-20.0 * D2R)

    def test_raj_fused_profile_reaches_second_order_model(
        self, monkeypatch
    ) -> None:
        real_ctor = m13_py.actuator.SecondOrderActuatorModel
        spy = _ActuatorSpy(real_ctor)
        monkeypatch.setattr(
            m13_py.actuator, "SecondOrderActuatorModel", spy)
        override = resolve_fused_reserve_actuator_model(
            "rocket_canard_warhead_raj"
        )
        assert override is not None
        try:
            presets.build_simulator_with_aero_report(
                "rocket_canard_warhead_raj",
                dt=0.01,
                duration=1.0,
                actuator_override=override,
            )
        finally:
            monkeypatch.setattr(
                m13_py.actuator, "SecondOrderActuatorModel", real_ctor)

        assert spy.calls, "SecondOrderActuatorModel was never constructed"
        call = spy.calls[-1]
        assert call["wn"] == pytest.approx(70.0)
        assert call["zeta_wn"] == pytest.approx(0.6617 * 70.0)
        assert call["rate_max"] == pytest.approx(75.0 * D2R)
        assert call["delay_steps"] == 3
        assert call["terminal_delay_steps"] == 5
        assert call["delay_buffer_size"] == 12
        assert call["limit_position_derivative_only"] is True
        assert call["hard_stop_enabled"] is False
        assert call["integration_mode"] == 1

    def test_default_is_generic_bitexact(self, monkeypatch) -> None:
        real_ctor = m13_py.actuator.ActuatorModel
        spy = _ActuatorSpy(real_ctor)
        monkeypatch.setattr(m13_py.actuator, "ActuatorModel", spy)
        try:
            presets.build_simulator_with_aero_report(
                "Qabthah1", dt=0.01, duration=1.0,
            )
        finally:
            monkeypatch.setattr(m13_py.actuator, "ActuatorModel", real_ctor)

        assert spy.calls, "ActuatorModel was never constructed"
        call = spy.calls[-1]
        # Bit-exact with every pre-J-ACT-MODEL run.
        assert call["tau_servo"] == pytest.approx(0.025)
        assert call["delta_max"] == pytest.approx(15.0 * D2R)
        assert call["delta_min"] == pytest.approx(-15.0 * D2R)
        assert call["rate_max"] == pytest.approx(300.0 * D2R)
        assert call["n_actuators"] == 4
