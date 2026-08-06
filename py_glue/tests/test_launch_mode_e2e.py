"""End-to-end coverage of R3.8.4 + R3.8.5 launch-mode plumbing.

Locks the contract that ``RunRequest.launch_mode`` flows from the
schema → ``_initial_state_from_request`` → C++
``compute_*_launch_initial_state`` → ``Simulator.initialize`` and
produces the trajectory the user expects:

  - Air launch (R3.8.4): rocket starts at the carrier altitude with the
    carrier inertial velocity, NOT at the pad with zero speed.
  - Ship launch (R3.8.5): rocket starts on the deck with a vertical
    canister-eject impulse, NOT at the pad with zero speed.
  - Ground launch (legacy, default): every pre-R3.8.4 run is bit-exact
    with the new path when ``launch_mode`` is None or
    ``launch_mode.mode == "ground"``.

Plus the C++ pure-function unit cases reachable via pybind so the
trilogy gets coverage all the way down without spinning the full sim.

@req SR-AER-AIR-LAUNCH-001
@req SR-AER-SHIP-LAUNCH-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py import sim as cpp_sim
from m13_py.server import create_app
from m13_py.server.app import _initial_state_from_request
from m13_py.server.schemas import RunRequest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _ground_request(**overrides) -> dict:
    base = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.5,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 0.0,
        "stop_on_ground_impact": False,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# C++ pybind surface — direct calls (no server)
# ---------------------------------------------------------------------------
class TestLaunchModePybindSurface:
    def test_enum_values_match_schema(self) -> None:
        assert int(cpp_sim.LaunchMode.Ground) == 0
        assert int(cpp_sim.LaunchMode.Air)    == 1
        assert int(cpp_sim.LaunchMode.Ship)   == 2

    def test_air_launch_level_carrier_inherits_velocity(self) -> None:
        p = cpp_sim.AirLaunchParams()
        p.carrier_altitude_m = 6000.0
        p.carrier_speed_mps  = 250.0
        p.carrier_pitch_deg  = 0.0
        p.carrier_heading_deg = 0.0
        ic = cpp_sim.compute_air_launch_initial_state(p)

        assert pytest.approx(list(ic.pos_ned), abs=1e-9) == [0.0, 0.0, -6000.0]
        # Level carrier flying due north → velocity entirely on +N.
        assert pytest.approx(ic.vel_ned[0], abs=1e-9) == 250.0
        assert pytest.approx(ic.vel_ned[1], abs=1e-9) == 0.0
        assert pytest.approx(ic.vel_ned[2], abs=1e-9) == 0.0

    def test_air_launch_dive_yields_downward_component(self) -> None:
        p = cpp_sim.AirLaunchParams()
        p.carrier_altitude_m = 5000.0
        p.carrier_speed_mps  = 200.0
        p.carrier_pitch_deg  = -30.0
        ic = cpp_sim.compute_air_launch_initial_state(p)
        # 30° dive → 100 m/s downward (NED +D = down).
        assert ic.vel_ned[2] == pytest.approx(200.0 * math.sin(math.radians(30.0)),
                                              abs=1e-9)

    def test_ship_launch_vertical_canister_at_rest(self) -> None:
        p = cpp_sim.ShipLaunchParams()
        p.deck_altitude_m = 20.0
        p.canister_eject_velocity_mps = 30.0
        p.launcher_elevation_deg = 90.0
        ic = cpp_sim.compute_ship_launch_initial_state(p)

        assert pytest.approx(list(ic.pos_ned), abs=1e-9) == [0.0, 0.0, -20.0]
        # Vertical canister, vessel at rest → eject straight up (NED -D).
        assert ic.vel_ned[2] == pytest.approx(-30.0, abs=1e-9)

    def test_ship_heading_rotates_forward_velocity(self) -> None:
        p = cpp_sim.ShipLaunchParams()
        p.vessel_heading_deg = 45.0
        p.vessel_speed_mps = 10.0
        p.canister_eject_velocity_mps = 0.0  # isolate the forward term
        p.launcher_elevation_deg = 90.0
        ic = cpp_sim.compute_ship_launch_initial_state(p)

        s = 10.0 / math.sqrt(2.0)
        assert ic.vel_ned[0] == pytest.approx(s, abs=1e-9)
        assert ic.vel_ned[1] == pytest.approx(s, abs=1e-9)


# ---------------------------------------------------------------------------
# Server contract — RunRequest.launch_mode is honoured
# ---------------------------------------------------------------------------
class TestLaunchModeRunsEndpoint:
    def test_ecef_ground_initial_state_uses_zero_launch_relative_rate(
        self,
    ) -> None:
        req = RunRequest(
            preset="single_stage_tactical",
            integration_frame="ecef",
            launch_latitude_deg=15.333333,
            launch_longitude_deg=44.2,
            launch_pitch_deg=66.789558,
            launch_heading_deg=67.077423,
        )
        _, _, _, omega_body = _initial_state_from_request(req)

        assert list(omega_body) == [0.0, 0.0, 0.0]

    def test_flat_ground_initial_state_remains_inertially_zero(self) -> None:
        req = RunRequest(
            preset="single_stage_tactical",
            integration_frame="flat_ned",
            launch_latitude_deg=15.333333,
            launch_pitch_deg=66.789558,
            launch_heading_deg=67.077423,
        )
        _, _, _, omega_body = _initial_state_from_request(req)
        assert list(omega_body) == [0.0, 0.0, 0.0]

    def test_omitting_launch_mode_runs_legacy_ground_path(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_ground_request())
        assert r.status_code == 200, r.text
        body = r.json()
        # Pad is at altitude 0 (ground), and a vertical launch with
        # initial_speed=0 means the very first snapshot must have an
        # altitude very close to 0 — no carrier-altitude smuggling.
        first = body["history"][0]
        assert abs(first["altitude"]) < 1.0

    def test_air_launch_starts_at_carrier_altitude(
        self, client: TestClient
    ) -> None:
        req = _ground_request()
        req["launch_mode"] = {
            "mode": "air",
            "carrier_altitude_m": 6000.0,
            "carrier_speed_mps":  250.0,
            "carrier_heading_deg": 0.0,
            "carrier_pitch_deg":  0.0,
        }
        r = client.post("/api/runs", json=req)
        assert r.status_code == 200, r.text
        body = r.json()

        first = body["history"][0]
        # The first history sample lands one RK4 step after initialize() so
        # gravity has already pulled the rocket down by ½·g·dt² ≈ 5e-4 m at
        # dt = 0.01. Anything within the carrier altitude ± 1 m is within
        # the bound of "the IC honoured the carrier altitude" (vs. -6000 m
        # vs. 0 m at the pad — a 6 km signal we cannot miss).
        assert first["pos_ned"][2] == pytest.approx(-6000.0, abs=1.0)
        # Inherited carrier velocity along +N. The motor is on at t=0 in
        # the default preset so the body +X gets a small thrust push within
        # one dt (≈ 0.5 m/s @ 50 kg for tactical-missile thrust); allow ±2
        # m/s on top of the 250 m/s baseline.
        assert first["vel_ned"][0] == pytest.approx(250.0, abs=2.0)
        assert abs(first["vel_ned"][1]) < 1e-6

    def test_aircraft_pylon_preserves_authored_carrier_velocity(
        self, client: TestClient
    ) -> None:
        """The attached launcher must not overwrite the air-launch IC with
        its canonical 250 m/s default. Plant trajectory and NavState start from
        the same operator-authored carrier speed (Rule #41/#84)."""
        req = _ground_request(duration=1.0, history_min_dt=0.01)
        req["launch_mode"] = {
            "mode": "air",
            "launcher_type": "aircraft_pylon",
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 280.0,
            "carrier_heading_deg": 0.0,
            "carrier_pitch_deg": 0.0,
            "release_separation_mps": 0.0,
        }
        req["navigation_backend"] = "truth"
        req["guidance_backend"] = "passthrough"
        req["control_backend"] = "passthrough"
        req["allocation_backend"] = "ballistic-passthrough"
        response = client.post("/api/runs", json=req)
        assert response.status_code == 200, response.text
        body = response.json()
        plant_speed = body["history"][0]["vel_ned"][0]
        nav_speed = body["gnc_trace"][0]["nav"]["vel_ned"][0]
        assert plant_speed == pytest.approx(280.0, abs=0.5)
        assert nav_speed == pytest.approx(280.0, abs=0.5)
        assert plant_speed == pytest.approx(nav_speed, abs=0.5)

    def test_air_launch_release_pitch_offset_tilts_attitude_and_climbs(
        self, client: TestClient
    ) -> None:
        """J-R7.59.2 — the release pitch offset (now exposed on Page 2.2)
        reaches the run: ``compute_air_launch_initial_state`` adds it to the
        carrier pitch so the rocket's nose starts tilted. A +30° pop-up offset
        must (a) change the initial body attitude vs a flat drop, and (b) make
        the rocket climb higher (thrust along the nose now points up).
        """
        base = _ground_request(duration=3.0, history_min_dt=0.05)
        flat = {
            **base,
            "launch_mode": {
                "mode": "air", "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 250.0, "carrier_pitch_deg": 0.0,
                "release_pitch_offset_deg": 0.0,
            },
        }
        popup = {
            **base,
            "launch_mode": {
                "mode": "air", "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 250.0, "carrier_pitch_deg": 0.0,
                "release_pitch_offset_deg": 30.0,  # nose-up pop-up launch
            },
        }
        r_flat = client.post("/api/runs", json=flat)
        r_pop = client.post("/api/runs", json=popup)
        assert r_flat.status_code == 200, r_flat.text
        assert r_pop.status_code == 200, r_pop.text
        flat_hist = r_flat.json()["history"]
        pop_hist = r_pop.json()["history"]

        # (a) The initial body attitude differs — direct proof the IC consumed
        #     release_pitch_offset_deg (a flat drop ≠ a 30° nose-up drop).
        assert flat_hist[0]["quat"] != pop_hist[0]["quat"]

        # (b) The pop-up launch climbs higher: thrust along the nose (+30°)
        #     points partly up, vs the flat drop where it points along the
        #     horizontal carrier velocity. Both start at 6000 m.
        flat_peak = max(s["altitude"] for s in flat_hist)
        pop_peak = max(s["altitude"] for s in pop_hist)
        assert pop_peak > flat_peak, (pop_peak, flat_peak)

    def test_ship_launch_starts_with_canister_eject(
        self, client: TestClient
    ) -> None:
        req = _ground_request(duration=0.5)
        req["launch_mode"] = {
            "mode": "ship",
            "deck_altitude_m": 20.0,
            "canister_eject_velocity_mps": 30.0,
            "launcher_elevation_deg": 90.0,
        }
        r = client.post("/api/runs", json=req)
        assert r.status_code == 200, r.text
        body = r.json()

        first = body["history"][0]
        # First sample lands one RK4 step after initialize(); the rocket
        # has already moved up by ~30·dt = 0.3 m in that step (canister
        # eject + thrust both push up). Tolerance ±0.5 m covers the
        # additional thrust contribution within 1 dt.
        assert first["pos_ned"][2] == pytest.approx(-20.3, abs=0.5)
        # Velocity remains around -30 m/s in NED-D. The motor is on at
        # t=0 so thrust adds ~0.5 m/s upward (NED -D), giving roughly
        # -30.5 m/s after 1 dt; tolerance ±2 m/s accommodates the thrust.
        assert first["vel_ned"][2] == pytest.approx(-30.0, abs=2.0)
        # Most importantly: vel_ned[2] is genuinely *negative* (going up),
        # not +X·something (which would be the legacy ground-launch path
        # ignoring the canister eject).
        assert first["vel_ned"][2] < -25.0
        # Horizontal velocity is zero (ship at rest, vertical canister).
        assert abs(first["vel_ned"][0]) < 1e-6
        assert abs(first["vel_ned"][1]) < 1e-6

    def test_ground_explicit_mode_matches_legacy_path(
        self, client: TestClient
    ) -> None:
        """``launch_mode = {"mode": "ground"}`` ≡ omitting launch_mode."""
        legacy = client.post("/api/runs", json=_ground_request()).json()
        explicit = client.post(
            "/api/runs",
            json={**_ground_request(), "launch_mode": {"mode": "ground"}},
        ).json()
        # Compare the first 5 snapshots field-by-field — bit-exact.
        for i in range(min(5, len(legacy["history"]))):
            a = legacy["history"][i]
            b = explicit["history"][i]
            assert a == b, f"snapshot {i} drift: {a} vs {b}"

    def test_air_launch_rejects_speed_above_max(
        self, client: TestClient
    ) -> None:
        req = _ground_request()
        req["launch_mode"] = {
            "mode": "air",
            "carrier_altitude_m": 6000.0,
            "carrier_speed_mps":  9999.0,  # > 1500 m/s ceiling in schema
        }
        r = client.post("/api/runs", json=req)
        assert r.status_code == 422  # pydantic validation error
