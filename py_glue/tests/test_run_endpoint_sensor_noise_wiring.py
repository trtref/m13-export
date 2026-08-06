"""C2 (J-R7.51) — wire-level: the Stage 3.1 sensor-chip selection reaches the
LIVE ``nav="noisy"`` closed-loop run (Rule #16).

Closes audit finding C2 (Zarchan Ch.4 *Noise Analysis* deep-inspection): the
resolved chip sigmas reached only the unused ``SimulatedImu`` wire
(``imu_config``); ``NoisyTruthNavigation`` ran on the generic C++ defaults, so a
wizard run that selected a BMI088 + u-blox ZED-F9P (or cranked the per-sensor
noise) flew the SAME noise as a bare run. The fix threads ``req.sensors`` into
``build_chain_for_request`` so the noisy backend's base noise is resolved from
the selected chips/overrides.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks for
the schema seam). The closed-loop closest-approach (``miss.min_range_m``) is the
non-flaky observable: with a fixed canonical noise seed the run is deterministic
(Rule #20), so ideal-nav vs huge-noise-nav must produce a DIFFERENT closest
approach — the noisy GPS/IMU corrupts the proportional-navigation input and the
airframe steers differently.

@req SR-SNS-RESOLVER-001 Rule #14 Rule #16 Rule #20
"""
from __future__ import annotations

import math
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.gnc_config import (
    GpsConfig,
    GpsOverrides,
    ImuConfig,
    ImuOverrides,
    SensorsConfig,
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Static target down-range on the boost path so the missile closes within the
# short sim window (mirrors test_run_endpoint_miss_distance).
_TARGET: Dict[str, Any] = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}

_C10_TARGET: Dict[str, Any] = {
    "position_ned": [1000.0, 250.0, -300.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


def _all_phases() -> Dict[str, Dict[str, bool]]:
    row = {"imu": True, "gps": True, "baro": False, "mag": False}
    return {"boost": dict(row), "coast": dict(row), "terminal": dict(row)}


def _unit_mult() -> Dict[str, float]:
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _ideal_sensors() -> Dict[str, Any]:
    """Perfect sensors → zero noise → noisy backend == truth passthrough."""
    return SensorsConfig(
        mode="ideal",
        per_phase=_all_phases(),
        noise_multipliers=_unit_mult(),
    ).model_dump(by_alias=True)


def _huge_noise_sensors() -> Dict[str, Any]:
    """Custom overrides with large GPS + IMU noise so the noisy nav badly
    corrupts the PN guidance input (clearly distinguishable from ideal)."""
    return SensorsConfig(
        mode="custom",
        per_phase=_all_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            overrides=ImuOverrides(
                gyro_noise_density_dps_rthz=5.0,
                accel_noise_density_ug_rthz=50000.0,
            )
        ),
        gps=GpsConfig(
            overrides=GpsOverrides(pos_noise_m=100.0, vel_noise_mps=20.0)
        ),
    ).model_dump(by_alias=True)


def _payload(**overrides: Any) -> Dict[str, Any]:
    # Full guided chain so the airframe actually MANEUVERS on the nav estimate
    # (pn → three-loop → fins, the J-R7.48 proven steering stack). With only
    # guidance=pn + the default ballistic-passthrough allocator the fins are
    # inert, the flight is ballistic, and the nav noise cannot reach the
    # trajectory — so the chain must be complete for a noise-sensitivity test.
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        "navigation_backend": "noisy",
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": dict(_TARGET),
    }
    base.update(overrides)
    return base


def _payload_for_c10() -> Dict[str, Any]:
    """Guidance-sensitive baseline for Rule #99:
    - cross-range target (not just down-range),
    - non-vertical launch angle to keep lateral authority,
    - a PN-only guidance program keeps every segment in the acceleration-NED
      domain accepted by the three-loop autopilot."""
    return _payload(
        launch_pitch_deg=75.0,
        duration=8.0,
        stop_on_ground_impact=False,
        target_pose=dict(_C10_TARGET),
        guidance_program=[{"law_id": "pn", "guard": "manual"}],
    )


def _library_imu_gps_sensors() -> Dict[str, Any]:
    """Library IMU+GPS path with explicit chips (realistic-noise path)."""
    return SensorsConfig(
        mode="library",
        per_phase=_all_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    ).model_dump(by_alias=True)


def _run_min_range_m(client: TestClient, payload: Dict[str, Any]) -> float:
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    miss = r.json().get("miss")
    assert miss is not None
    assert "min_range_m" in miss
    return float(miss["min_range_m"])


def _run_json(client: TestClient, payload: Dict[str, Any]) -> Dict[str, Any]:
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    return r.json()


class TestC2NoisyRunReachesSensors:
    def test_noisy_run_with_sensors_succeeds(self, client: TestClient) -> None:
        """The new app.py path (sensors → build_chain_for_request → noisy
        backend) executes end-to-end without error."""
        r = client.post("/api/runs", json=_payload(sensors=_huge_noise_sensors()))
        assert r.status_code == 200, r.text

    def test_sensor_noise_changes_closed_loop_closest_approach(
        self, client: TestClient
    ) -> None:
        """C2 closure proof: ideal vs huge-noise sensors produce a DIFFERENT
        closest approach on a deterministic noisy closed-loop run — the chip
        noise reaches the live guidance input (not the unused SimulatedImu)."""
        r_ideal = client.post("/api/runs", json=_payload(sensors=_ideal_sensors()))
        r_noisy = client.post("/api/runs", json=_payload(sensors=_huge_noise_sensors()))
        assert r_ideal.status_code == 200, r_ideal.text
        assert r_noisy.status_code == 200, r_noisy.text
        miss_ideal = r_ideal.json().get("miss")
        miss_noisy = r_noisy.json().get("miss")
        assert miss_ideal is not None, "closed-loop + target must report miss"
        assert miss_noisy is not None
        # The running closest approach must differ — pre-fix BOTH ran the same
        # default noise so this would have been (near-)equal.
        assert miss_ideal["min_range_m"] != pytest.approx(
            miss_noisy["min_range_m"], abs=1e-6
        )

    def test_noisy_run_deterministic_same_sensors(self, client: TestClient) -> None:
        """Rule #20: identical sensors + canonical seed ⇒ bit-identical closest
        approach across two runs (the noise is reproducible, not wall-clock)."""
        p = _payload(sensors=_huge_noise_sensors())
        a = client.post("/api/runs", json=p).json().get("miss")
        b = client.post("/api/runs", json=p).json().get("miss")
        assert a is not None and b is not None
        assert a["min_range_m"] == pytest.approx(b["min_range_m"], rel=1e-9)

    def test_no_sensors_still_runs_noisy(self, client: TestClient) -> None:
        """Backward-compat: omitting sensors ⇒ legacy default-noise noisy run
        still succeeds (the C2 wire is additive, None ⇒ legacy path)."""
        r = client.post("/api/runs", json=_payload())  # no sensors key
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None


class TestSensorWiringDifferential:
    """Behavioral gate for C10: flipping source and multipliers must change
    observable trajectory outcomes on EKF-family runs."""

    @pytest.mark.parametrize("backend", ("ekf15", "ekf22", "ukf15", "ckf15"))
    def test_ideal_library_and_multiplier_changes_navigation_outcome(
        self, client: TestClient, backend: str
    ) -> None:
        library_sensors = _library_imu_gps_sensors()
        base_payload = _payload_for_c10()

        miss_ideal = _run_min_range_m(
            client,
            {**base_payload, "navigation_backend": backend, "sensors": _ideal_sensors()},
        )
        miss_library = _run_min_range_m(
            client,
            {**base_payload, "navigation_backend": backend, "sensors": library_sensors},
        )
        miss_library_muted = _run_min_range_m(
            client,
            {
                **base_payload,
                "navigation_backend": backend,
                "sensors": library_sensors,
                "navigation_params": {
                    "sensor_noise_multipliers": {
                        "imu_accel": 20.0,
                        "imu_gyro": 20.0,
                        "gps_pos": 10.0,
                        "gps_vel": 10.0,
                    }
                },
            },
        )

        # Rule #99 differential proof:
        #  - ideal vs library must differ (library noise path reaches EKF).
        #  - multiplier change must alter outcome (no hidden sink/inert path).
        # The BMI088 catalog now uses the datasheet's 2 deg/hour bias
        # stability (rad/s after resolution), not the former erroneous 2
        # deg/second value.  EKF15 correctly attenuates that much smaller
        # perturbation, so a millimetre-scale outcome floor is not a valid
        # reachability oracle.  Fixed seed + strict FP make a deterministic
        # non-zero differential above numerical roundoff the right contract.
        assert miss_ideal != pytest.approx(miss_library, abs=1e-3)
        assert not math.isclose(
            miss_library,
            miss_library_muted,
            rel_tol=1e-12,
            abs_tol=1e-8,
        )

    @pytest.mark.parametrize("backend", ("ekf15", "ekf22", "ukf15", "ckf15"))
    def test_library_sensor_nav_backend_trace_stays_bounded(
        self, client: TestClient, backend: str
    ) -> None:
        body = _run_json(
            client,
            {
                **_payload_for_c10(),
                "navigation_backend": backend,
                "sensors": _library_imu_gps_sensors(),
            },
        )
        trace = body.get("gnc_trace")
        assert isinstance(trace, list) and trace
        miss = body.get("miss")
        assert miss is not None
        assert math.isfinite(float(miss["min_range_m"]))

        last_rejections = 0
        for sample in trace:
            nav = sample["nav"]
            pos = [float(v) for v in nav["pos_ned"]]
            assert all(math.isfinite(v) for v in pos)
            assert max(abs(v) for v in pos) < 1.0e7
            assert math.isfinite(float(nav["covariance_trace"]))
            assert float(nav["covariance_trace"]) < 1.0e12
            assert math.isfinite(float(nav["innovation_chi2"]))
            last_rejections = int(nav["rejections_total"])

        assert last_rejections < len(trace)


class TestSensorFaultsAcceptedOnRunWire:
    """J-H1-FAULT-WIRE — a populated ``sensors.faults`` block is now wired
    end-to-end through build_sensor_faults() → ClosedLoopRunner(faults=…) →
    step() chokepoint → all navigation backends. The run must succeed (200)
    instead of being rejected (422). The old blind gate (Rule #99) is removed.
    """

    @staticmethod
    def _sensors_with_faults() -> Dict[str, Any]:
        base = SensorsConfig(
            mode="ideal",
            per_phase=_all_phases(),
            noise_multipliers=_unit_mult(),
        ).model_dump(by_alias=True)
        base["faults"] = {"gpsDropout": {"tStartS": 1.0, "tEndS": 2.0}}
        return base

    def test_populated_faults_runs_successfully(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(sensors=self._sensors_with_faults()))
        assert r.status_code == 200, (
            f"populated faults should be accepted (now wired end-to-end), got "
            f"{r.status_code}: {r.text}"
        )

    def test_null_faults_still_runs(self, client: TestClient) -> None:
        """Bit-exact guard: the wizard's faults:null live path is unaffected."""
        sensors = SensorsConfig(
            mode="ideal",
            per_phase=_all_phases(),
            noise_multipliers=_unit_mult(),
        ).model_dump(by_alias=True)
        assert sensors["faults"] is None  # default — the only live value
        r = client.post("/api/runs", json=_payload(sensors=sensors))
        assert r.status_code == 200, r.text
