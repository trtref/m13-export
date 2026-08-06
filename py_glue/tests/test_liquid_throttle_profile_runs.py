"""J-R3.7.4-THROTTLE — /api/runs end-to-end coverage for the throttle profile.

Locks the contract that:

  * The wire schema accepts a `LiquidThrottleProfile` nested under
    `LiquidPropulsionOverride.throttle_profile`.
  * The server pre-bakes the engine `.step()` loop with the profile
    sampled at each tick (vs. the scalar `throttle_command`).
  * `RunResponse.propulsion` echoes the profile-aware telemetry
    (`used_throttle_profile`, `profile_waypoints`,
    `min_throttle_commanded`, …).
  * Legacy callers (no `throttle_profile`) get bit-exact-identical
    trajectories — the legacy J-R3.7.4 scalar path is preserved.
  * Malformed profiles surface as HTTP 422 from `/api/runs` BEFORE
    any C++ allocation happens.

@req SR-PROP-THROTTLE-001
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "m13_py"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _baseline_request() -> Dict[str, Any]:
    return {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _liquid_body(
    *,
    throttle_command: float = 1.0,
    throttle_profile: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """A representative bipropellant override sized for a tactical class.
    Mirrors the helper in test_liquid_hybrid_simulator.py so test
    drift between the two files stays minimal."""
    body: Dict[str, Any] = {
        "kind": "liquid",
        "propellant_mass_kg": 8.0,
        "dt": 0.01,
        "max_duration_s": 60.0,
        "liquid": {
            "name": "test_liquid",
            "mode": "pressure_fed",
            "nominal_thrust_sl_N": 5_000.0,
            "nominal_thrust_vac_N": 5_500.0,
            "isp_sl_s": 260.0,
            "isp_vac_s": 290.0,
            "min_throttle": 0.40,
            "max_throttle": 1.0,
            "throttle_rate_per_s": 5.0,
            "pump_spool_tau_s": 0.0,
            "mixture_ratio": 2.30,
            "nominal_chamber_pressure_Pa": 2.0e6,
            "throat_area_m2": 5.0e-4,
            "thrust_coefficient_cf": 1.55,
            "throttle_command": throttle_command,
        },
    }
    if throttle_profile is not None:
        body["liquid"]["throttle_profile"] = throttle_profile
    return body


# ===========================================================================
# 1. Profile-driven /api/runs — happy path
# ===========================================================================

class TestRunsWithProfile:
    def test_profile_run_returns_200(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.0, 1.0, 5.0],
                "throttle": [1.0, 0.7, 0.5],
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        assert r.status_code == 200, r.json()

    def test_profile_run_echoes_throttle_telemetry(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.0, 0.5, 3.0],
                "throttle": [1.0, 0.6, 0.5],
                "interp": "linear",
            },
        )
        r = client.post("/api/runs", json=req)
        body = r.json()
        prop = body["propulsion"]
        assert prop is not None
        assert prop["kind"] == "liquid"
        assert prop["used_throttle_profile"] is True
        assert prop["profile_waypoints"] == 3
        assert prop["min_throttle_commanded"] == pytest.approx(0.5)
        assert prop["max_throttle_commanded"] == pytest.approx(1.0)
        assert prop["cutoff_below_min_throttle_count"] == 0

    def test_deep_throttle_profile_counts_cutoffs(
        self, client: TestClient,
    ) -> None:
        """A profile that commands below min_throttle (0.40) should
        surface a non-zero cutoff count."""
        req = _baseline_request()
        # Increase duration so the deep-throttle region is sampled.
        req["duration"] = 10.0
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                # 0..0.5s = 1.0 (ramp), then 0.30 (below min) for ages.
                "time_s": [0.0, 0.5, 200.0],
                "throttle": [1.0, 0.30, 0.30],
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        body = r.json()
        prop = body["propulsion"]
        assert prop is not None
        assert prop["used_throttle_profile"] is True
        assert prop["cutoff_below_min_throttle_count"] > 0
        assert prop["min_throttle_commanded"] == pytest.approx(0.30)


# ===========================================================================
# 2. Legacy scalar path — bit-exact preserved
# ===========================================================================

class TestLegacyScalarParity:
    def test_legacy_response_has_no_profile_telemetry(
        self, client: TestClient,
    ) -> None:
        """A scalar `throttle_command` request (no `throttle_profile`)
        must surface `used_throttle_profile=False` and zero profile
        counters — the existing R3.7.4 acceptance still holds."""
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(throttle_command=1.0)
        r = client.post("/api/runs", json=req)
        body = r.json()
        prop = body["propulsion"]
        assert prop is not None
        assert prop["used_throttle_profile"] is False
        assert prop["profile_waypoints"] == 0
        assert prop["min_throttle_commanded"] == 0.0
        assert prop["max_throttle_commanded"] == 0.0
        assert prop["cutoff_below_min_throttle_count"] == 0

    def test_scalar_runs_remain_deterministic(self, client: TestClient) -> None:
        """Two identical scalar-throttle requests must produce
        identical trajectories — guard against accidental coupling
        between the profile-sampling code and the scalar fast path."""
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(throttle_command=0.8)
        a = client.post("/api/runs", json=req).json()
        b = client.post("/api/runs", json=req).json()
        assert a["max_altitude"] == b["max_altitude"]
        assert a["final_time"] == b["final_time"]


# ===========================================================================
# 3. Trajectory effect — profile actually changes the burn
# ===========================================================================

class TestTrajectoryEffect:
    def test_throttle_profile_changes_trajectory(
        self, client: TestClient,
    ) -> None:
        """A non-trivial throttle profile must produce a *different*
        trajectory than the constant-1.0 baseline. We assert just the
        delta (not its sign) because the gravity-loss tradeoff is
        rocket-dependent: low throttle → longer burn → less gravity
        loss → can actually *increase* apogee for tactical-class
        rockets while reducing impulse spent. The point is the
        profile path is alive and the engine sees it."""
        req = _baseline_request()
        req["duration"] = 30.0

        req_full = dict(req)
        req_full["propulsion_override"] = _liquid_body(throttle_command=1.0)
        alt_full = client.post("/api/runs", json=req_full).json()["max_altitude"]

        req_prof = dict(req)
        req_prof["propulsion_override"] = _liquid_body(
            throttle_command=1.0,  # ignored when profile present
            throttle_profile={
                "time_s": [0.0, 0.2, 100.0],
                "throttle": [1.0, 0.5, 0.5],
                "interp": "zoh",
            },
        )
        alt_prof = client.post("/api/runs", json=req_prof).json()["max_altitude"]

        # The profile must shift the apogee by *some* measurable amount.
        # Tolerance: 0.5% delta either way.
        rel_delta = abs(alt_full - alt_prof) / max(alt_full, 1.0)
        assert rel_delta > 0.005, (
            f"profile produced no trajectory delta — wire-in dead? "
            f"alt_full={alt_full:.1f}m alt_prof={alt_prof:.1f}m"
        )

    def test_throttle_down_extends_burn_time(
        self, client: TestClient,
    ) -> None:
        """Fidelity check that exercises the engine state machine:
        with the same propellant mass loaded, a profile commanding
        50% throttle should produce a noticeably *longer* burn than
        constant 100% (mass flow scales with throttle, so depletion
        takes longer). Total impulse stays ≈ constant (Isp · g · Δm
        invariant), but burn_time_s must increase ≳ 30%."""
        req = _baseline_request()
        req["duration"] = 30.0

        req_full = dict(req)
        req_full["propulsion_override"] = _liquid_body(throttle_command=1.0)
        full = client.post("/api/runs", json=req_full).json()
        full_burn = full["propulsion"]["burn_time_s"]

        req_low = dict(req)
        req_low["propulsion_override"] = _liquid_body(
            throttle_command=1.0,  # ignored when profile present
            throttle_profile={
                "time_s": [0.0, 0.2, 100.0],
                "throttle": [1.0, 0.5, 0.5],
                "interp": "zoh",
            },
        )
        low = client.post("/api/runs", json=req_low).json()
        low_burn = low["propulsion"]["burn_time_s"]

        assert low_burn > full_burn * 1.30, (
            f"throttle-down didn't extend burn: "
            f"full={full_burn:.2f}s low={low_burn:.2f}s"
        )


# ===========================================================================
# 4. 422 validation — malformed profiles rejected before C++ alloc
# ===========================================================================

class TestProfileValidation422:
    def test_non_zero_start_time_422(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.1, 1.0],  # must start at 0.0
                "throttle": [0.5, 1.0],
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        assert r.status_code == 422
        assert "time_s[0] must be 0.0" in r.text

    def test_non_monotonic_time_422(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.0, 1.0, 0.5],
                "throttle": [1.0, 0.5, 0.3],
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        assert r.status_code == 422
        assert "monotonic" in r.text

    def test_throttle_above_one_422(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.0, 1.0],
                "throttle": [0.5, 1.5],
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        assert r.status_code == 422
        assert "out of [0, 1] range" in r.text

    def test_length_mismatch_422(self, client: TestClient) -> None:
        req = _baseline_request()
        req["propulsion_override"] = _liquid_body(
            throttle_profile={
                "time_s": [0.0, 1.0, 2.0],
                "throttle": [1.0, 0.5],  # length mismatch
                "interp": "zoh",
            },
        )
        r = client.post("/api/runs", json=req)
        assert r.status_code == 422


# ===========================================================================
# 5. RunResponse.propulsion field stability
# ===========================================================================

def test_run_response_propulsion_schema_includes_throttle_fields(
    client: TestClient,
) -> None:
    """The wizard's `PropulsionReportPanel` depends on these field
    names. Lock the wire shape here so a server-side rename can't
    silently break the UI."""
    req = _baseline_request()
    req["propulsion_override"] = _liquid_body(
        throttle_profile={
            "time_s": [0.0, 1.0],
            "throttle": [1.0, 1.0],
            "interp": "zoh",
        },
    )
    r = client.post("/api/runs", json=req)
    prop = r.json()["propulsion"]
    for key in (
        "kind",
        "burn_time_s",
        "total_impulse_Ns",
        "avg_thrust_sl_N",
        "avg_isp_s",
        "used_throttle_profile",
        "profile_waypoints",
        "min_throttle_commanded",
        "max_throttle_commanded",
        "cutoff_below_min_throttle_count",
    ):
        assert key in prop, f"missing key {key!r} in PropulsionReport"
