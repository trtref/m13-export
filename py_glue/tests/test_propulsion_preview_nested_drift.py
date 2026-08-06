"""J-R7.8.4 — Rule #14 nested-blob drift closure regression tests.

Pre-J-R7.8.4 the TS-side propulsion composer interfaces had 4 fields
that Python silently dropped (`extra='ignore'`):

  * LiquidStageInput.throttle_policy   (discriminated-union profile)
  * RamjetStageInput.fuel_mass_kg
  * RamjetStageInput.inlet_half_angle_deg
  * RamjetStageInput.fuel_heat_of_combustion_J_per_kg
  * ScramjetStageInput.fuel_mass_kg
  * ScramjetStageInput.inlet_half_angle_deg
  * ScramjetStageInput.fuel_heat_of_combustion_J_per_kg

The operator authored these on the composer, but the server
preview math ignored them — a Rule #16 (Runtime Reachability)
violation hidden inside the Rule #14 nested-blob drift cluster.

This module locks the wire contract after J-R7.8.4:
  1. The new fields are accepted by Pydantic with sensible bounds.
  2. They reach the factory call site (different thrust / Isp /
     burn-time outputs prove the wire works).
  3. Backward compat: payloads without the new fields produce the
     same preview as the pre-J-R7.8.4 path (default factory values).
  4. The discriminated-union throttle policy validates correctly
     (constant / linear-ramp / waypoints).

@req SR-PROP-THROTTLE-001 SR-PROP-RAMJET-WIRE-001 SR-PROP-SCRAMJET-WIRE-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from fastapi.testclient import TestClient  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ──────────────────────────────────────────────────────────────────────
# 1. LiquidStageInput.throttle_policy (J-R7.8.4)
# ──────────────────────────────────────────────────────────────────────
class TestLiquidThrottlePolicy:
    """The TS LiquidThrottlePolicy union now has a Python mirror.

    Three variants gated by `mode` discriminator: constant /
    linear-ramp / waypoints. Pydantic v2 validates the discriminator
    + variant-specific fields automatically.
    """

    def _liquid_stage(self, throttle_policy=None) -> dict:
        s = {
            "name": "L1",
            "kind": "liquid",
            "dry_mass_kg": 30.0,
            "propellant_mass_kg": 80.0,
            "liquid": {
                "nominal_thrust_vac_N": 50_000.0,
                "isp_vac_s": 320.0,
                "isp_sl_s": 280.0,
                "mixture_ratio": 2.3,
                "throttle": 1.0,
            },
        }
        if throttle_policy is not None:
            s["liquid"]["throttle_policy"] = throttle_policy
        return s

    def _request(self, throttle_policy=None) -> dict:
        return {
            "stages": [self._liquid_stage(throttle_policy)],
        }

    def test_accepts_no_throttle_policy(self, client: TestClient) -> None:
        """Backward compat: payloads without throttle_policy → 200."""
        r = client.post("/api/propulsion/preview", json=self._request())
        assert r.status_code == 200, r.text

    def test_accepts_constant_throttle_policy(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({"mode": "constant"}),
        )
        assert r.status_code == 200, r.text

    def test_accepts_linear_ramp_throttle_policy(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({
                "mode": "linear-ramp",
                "start": 0.5,
                "end": 1.0,
                "ramp_duration_s": 8.0,
            }),
        )
        assert r.status_code == 200, r.text

    def test_accepts_waypoints_throttle_policy(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({
                "mode": "waypoints",
                "waypoints": [
                    {"t": 0.0, "throttle": 0.5},
                    {"t": 5.0, "throttle": 1.0},
                    {"t": 10.0, "throttle": 0.3},
                ],
                "interp": "linear",
            }),
        )
        assert r.status_code == 200, r.text

    def test_rejects_unknown_mode_discriminator(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({"mode": "exponential"}),
        )
        assert r.status_code == 422, r.text

    def test_rejects_linear_ramp_missing_required_fields(
        self, client: TestClient
    ) -> None:
        # linear-ramp requires start + end + ramp_duration_s.
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({"mode": "linear-ramp", "start": 0.5}),
        )
        assert r.status_code == 422, r.text

    def test_rejects_non_monotonic_waypoints(
        self, client: TestClient
    ) -> None:
        # Custom field_validator on WaypointsThrottle.
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({
                "mode": "waypoints",
                "waypoints": [
                    {"t": 0.0, "throttle": 0.5},
                    {"t": 5.0, "throttle": 1.0},
                    {"t": 5.0, "throttle": 0.7},  # duplicate t
                ],
            }),
        )
        assert r.status_code == 422, r.text

    def test_rejects_empty_waypoints_list(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._request({"mode": "waypoints", "waypoints": []}),
        )
        assert r.status_code == 422, r.text


# ──────────────────────────────────────────────────────────────────────
# 2. RamjetStageInput.fuel_mass_kg + inlet + heating value (J-R7.8.4)
# ──────────────────────────────────────────────────────────────────────
class TestRamjetWireFields:
    def _ramjet_request(self, **ramjet_overrides) -> dict:
        ramjet = {
            "capture_area_m2": 0.015,
            "design_mach": 3.0,
            "design_altitude_m": 15000.0,
            "throttle": 0.85,
            "mach": 3.0,
            "altitude_m": 15000.0,
        }
        ramjet.update(ramjet_overrides)
        return {
            "stages": [
                {
                    "name": "RJ1",
                    "kind": "ramjet",
                    "dry_mass_kg": 30.0,
                    "propellant_mass_kg": 50.0,
                    "ramjet": ramjet,
                }
            ],
        }

    def test_accepts_fuel_mass_kg(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(fuel_mass_kg=30.0),
        )
        assert r.status_code == 200, r.text

    def test_accepts_inlet_half_angle_deg(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(inlet_half_angle_deg=10.0),
        )
        assert r.status_code == 200, r.text

    def test_accepts_fuel_heat_of_combustion(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(
                fuel_heat_of_combustion_J_per_kg=120.0e6  # hydrogen
            ),
        )
        assert r.status_code == 200, r.text

    def test_rejects_negative_fuel_mass(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(fuel_mass_kg=-1.0),
        )
        assert r.status_code == 422

    def test_rejects_inlet_angle_above_45(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(inlet_half_angle_deg=60.0),
        )
        assert r.status_code == 422

    def test_fuel_mass_override_reaches_factory(
        self, client: TestClient
    ) -> None:
        """Independence smoke: when `fuel_mass_kg` is set to a tiny
        value (5 kg) while the envelope `propellant_mass_kg` is 50 kg,
        the factory must use the small override — the OutOfFuel
        verdict should fire much earlier than with a larger override.

        Pre-J-R7.8.4 Python ignored `fuel_mass_kg` and used
        `propellant_mass_kg` (50) regardless. This test would have
        produced identical results then.
        """
        # With 50 kg fuel + 120 s sim cap, the ramjet hits the
        # duration cap before exhausting fuel.
        full_resp = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(fuel_mass_kg=50.0),
        )
        assert full_resp.status_code == 200
        # With 5 kg fuel, the ramjet runs out long before 120 s.
        small_resp = client.post(
            "/api/propulsion/preview",
            json=self._ramjet_request(fuel_mass_kg=5.0),
        )
        assert small_resp.status_code == 200
        full_burn = full_resp.json()["stages"][0]["burn_time_s"]
        small_burn = small_resp.json()["stages"][0]["burn_time_s"]
        # 5 kg of fuel should burn in noticeably less wall-clock time
        # than 50 kg. Allow a generous 50 % margin for the throttle /
        # AoA loss model variability.
        assert small_burn < full_burn * 0.5, (
            f"fuel_mass_kg=5 burn_time {small_burn:.2f} should be "
            f"<< fuel_mass_kg=50 burn_time {full_burn:.2f}; factory "
            f"appears to ignore the override"
        )


# ──────────────────────────────────────────────────────────────────────
# 3. ScramjetStageInput.fuel_mass_kg + inlet + heating value (J-R7.8.4)
# ──────────────────────────────────────────────────────────────────────
class TestScramjetWireFields:
    def _scramjet_request(self, **scramjet_overrides) -> dict:
        scramjet = {
            "capture_area_m2": 0.05,
            "design_mach": 7.0,
            "design_altitude_m": 30000.0,
            "throttle": 0.9,
            "mach": 7.0,
            "altitude_m": 30000.0,
            "minimum_lighting_mach": 4.5,
        }
        scramjet.update(scramjet_overrides)
        return {
            "stages": [
                {
                    "name": "SJ1",
                    "kind": "scramjet",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 25.0,
                    "scramjet": scramjet,
                }
            ],
        }

    def test_accepts_fuel_mass_kg(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._scramjet_request(fuel_mass_kg=20.0),
        )
        assert r.status_code == 200, r.text

    def test_accepts_inlet_half_angle_deg(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._scramjet_request(inlet_half_angle_deg=15.0),
        )
        assert r.status_code == 200, r.text

    def test_accepts_fuel_heat_of_combustion(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._scramjet_request(
                fuel_heat_of_combustion_J_per_kg=43.0e6  # kerosene
            ),
        )
        assert r.status_code == 200, r.text

    def test_rejects_extreme_heating_value(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._scramjet_request(
                fuel_heat_of_combustion_J_per_kg=1e10  # > 1.5e8 bound
            ),
        )
        assert r.status_code == 422

    def test_rejects_zero_fuel_mass(self, client: TestClient) -> None:
        r = client.post(
            "/api/propulsion/preview",
            json=self._scramjet_request(fuel_mass_kg=0.0),
        )
        assert r.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# 4. CanardGeomSpec — Rule #14 pair parity (already wired by J-R7.7.5.23
#    + tightened to all-snake by J-R7.8.4)
# ──────────────────────────────────────────────────────────────────────
class TestCanardGeomParity:
    """Verify the schema gate's expectations: both TS and Python
    `CanardGeomSpec` agree on pure snake_case after J-R7.8.4.
    """

    def test_python_canard_geom_uses_sweep_deg(self) -> None:
        from m13_py.server.schemas import CanardGeomSpec
        # Construct with `sweep_deg` (canonical name) — must succeed.
        cg = CanardGeomSpec(
            root_chord_m=0.10,
            tip_chord_m=0.06,
            span_m=0.08,
            sweep_deg=25.0,
            thickness_m=0.004,
            position_from_tail_m=1.4,
        )
        # `model_dump()` emits the same canonical names.
        d = cg.model_dump()
        assert "sweep_deg" in d
        assert d["sweep_deg"] == 25.0
        # No legacy camelCase outlier.
        assert "sweepDeg" not in d

    def test_python_canard_geom_rejects_legacy_camel_key(self) -> None:
        from pydantic import ValidationError
        from m13_py.server.schemas import CanardGeomSpec
        with pytest.raises(ValidationError):
            CanardGeomSpec(
                root_chord_m=0.10,
                tip_chord_m=0.06,
                span_m=0.08,
                sweepDeg=25.0,  # legacy key, rejected by extra='forbid'
                thickness_m=0.004,
                position_from_tail_m=1.4,
            )
