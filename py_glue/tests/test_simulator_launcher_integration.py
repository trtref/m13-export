"""J-R7.21.21 — Launcher → Simulator runtime-reach integration (Rule #16).

Closes the F12 gap tracked by ``MOCK_DEBT.yaml::launcher-model-missing-port``:
Page 2.3's ``LauncherTypePicker`` writes ``launchMode.launcher_type``, the
schema layers carry it, but pre-fix the run pipeline ignored it — the C++
``Simulator`` went straight from initial conditions to free 6-DOF with NO
launcher constraint. This wires the chosen ``ILauncherModel`` into the
simulator so the early flight phase is actually constrained, and the
operator's archetype pick reaches the trajectory.

Coverage maps to the Rule #29 essential test set for a DAL ≥ B change:

* essential #2 (industry baseline)   — rail tip-off ≈ g0·sin(θ)·τ
                                       (Carlucci & Jacobson "Ballistics" §10.4)
* essential #9 (reproducibility)     — same inputs → bit-identical run (Rule #20)
* essential #1 (adversarial)         — constrained state stays finite (Rule #12)
* essential #4 (wire-level schema)   — POST /api/runs through FastAPI TestClient
                                       (not mocked) with launch_mode.launcher_type
* essential #6 (fault injection)     — bad launcher_config → 422 (Rule #13)
* SR-LAUNCH-FREEBODY-001             — free_body is bit-exact with no-launcher

@req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 SR-LAUNCH-METRICS-001 Rule #16
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server import presets
from m13_py.server.acceptance import launcher_release_metrics

# aim9_lite is a rail-launched tactical missile — the canonical rail preset.
_PRESET = "aim9_lite"
# 10° off vertical so the rail carries a perpendicular gravity component and
# the Carlucci tip-off model produces a non-zero ω_pitch at exit.
_LAUNCH_PITCH_DEG = 80.0
_LAUNCH_HEADING_DEG = 90.0
_G0 = 9.80665
_RAIL_TIP_OFF_TAU_S = 0.05  # RailLauncher::Config default (AIM-9 LAU-7)
_D2R = math.pi / 180.0


def _launch_quat(pitch_deg: float, heading_deg: float) -> np.ndarray:
    """Body→NED launch quaternion (ground IC).

    Mirrors ``app._quat_from_launch_angles`` (ZYX Hamilton; pitch = elevation,
    heading = azimuth). Replicated locally so the unit tests depend only on
    ``m13_py`` + ``presets`` — the FastAPI ``app`` is imported lazily in the
    wire fixture, matching the codebase's working split between presets-sim
    test files and endpoint-POST test files (avoids a collection-time
    duplicate-module import of ``app`` alongside ``presets``).
    """
    return m13_py.math.euler_to_quaternion(
        0.0, pitch_deg * _D2R, heading_deg * _D2R
    )


def _final_state(sim) -> np.ndarray:
    snap = sim.snapshot
    return np.concatenate(
        [
            np.asarray(snap.pos_ned, dtype=float),
            np.asarray(snap.vel_ned, dtype=float),
            np.asarray(snap.quat, dtype=float),
            np.asarray(snap.omega_body, dtype=float),
            [snap.mass],
        ]
    )


def _run(launcher_type, *, dt=0.005, duration=2.0):
    sim = presets.build_simulator(
        _PRESET,
        dt=dt,
        duration=duration,
        stop_on_ground_impact=False,
        launcher_type=launcher_type,
    )
    quat = _launch_quat(_LAUNCH_PITCH_DEG, _LAUNCH_HEADING_DEG)
    sim.initialize(np.zeros(3), np.zeros(3), quat, np.zeros(3))
    sim.run()
    return sim


# ---------------------------------------------------------------------------
# Unit — Simulator seam (presets + jihad_py, no HTTP layer)
# ---------------------------------------------------------------------------
class TestLauncherSeam:
    def test_rail_attaches_and_releases(self) -> None:
        sim = presets.build_simulator(
            _PRESET, dt=0.005, duration=2.0,
            stop_on_ground_impact=False, launcher_type="rail",
        )
        assert sim.has_launcher() is True
        quat = _launch_quat(_LAUNCH_PITCH_DEG, _LAUNCH_HEADING_DEG)
        sim.initialize(np.zeros(3), np.zeros(3), quat, np.zeros(3))
        assert sim.launcher_released() is False  # armed by initialize(), not yet released
        sim.run()
        assert sim.launcher_released() is True

    def test_rail_tip_off_matches_carlucci_baseline(self) -> None:
        """essential #2 — tip-off ω ≈ g0·sin(θ)·τ (Carlucci §10.4)."""
        sim = _run("rail")
        metrics = sim.launcher_release_metrics()
        theta_rad = math.radians(90.0 - _LAUNCH_PITCH_DEG)  # angle from vertical
        expected = _G0 * math.sin(theta_rad) * _RAIL_TIP_OFF_TAU_S
        assert metrics["tip_off_omega_rad_s"] == pytest.approx(expected, abs=1e-3)
        # Rail default CEP contribution (NAVAIR LAU-7) reaches the metrics.
        assert metrics["initial_dispersion_cep_m"] == pytest.approx(0.5, abs=1e-9)
        assert metrics["release_time_s"] > 0.0

    def test_free_body_is_bit_exact_with_no_launcher(self) -> None:
        """SR-LAUNCH-FREEBODY-001 — free_body == legacy no-launcher (Rule #20)."""
        sim_fb = _run("free_body")
        sim_none = _run(None)
        assert sim_fb.has_launcher() is False  # free_body detached on attach
        np.testing.assert_array_equal(_final_state(sim_fb), _final_state(sim_none))

    def test_rail_changes_trajectory_vs_no_launcher(self) -> None:
        """F12 closed — the launcher pick actually moves the run."""
        sim_rail = _run("rail")
        sim_none = _run(None)
        assert not np.allclose(_final_state(sim_rail), _final_state(sim_none))

    def test_run_is_reproducible_bit_exact(self) -> None:
        """essential #9 — same seed/inputs → identical run (Rule #20)."""
        a = _final_state(_run("rail"))
        b = _final_state(_run("rail"))
        np.testing.assert_array_equal(a, b)

    def test_constrained_state_stays_finite(self) -> None:
        """essential #1 — no NaN/Inf leaks from the constraint phase (Rule #12)."""
        sim = _run("rail")
        assert np.all(np.isfinite(_final_state(sim)))
        for snap in sim.history:
            assert np.all(np.isfinite(np.asarray(snap.omega_body, dtype=float)))
            assert np.all(np.isfinite(np.asarray(snap.pos_ned, dtype=float)))

    def test_tower_launcher_attaches(self) -> None:
        """A second archetype reaches the sim via the same polymorphic seam."""
        sim = presets.build_simulator(
            _PRESET, dt=0.005, duration=2.0,
            stop_on_ground_impact=False, launcher_type="tower",
        )
        assert sim.has_launcher() is True

    # ── J-R7.62 — launcher_release_metrics(sim) helper (L7 closure) ──────────
    def test_release_metrics_helper_populates_for_rail(self) -> None:
        """L7 — the helper reads the C++ metrics off a released-launcher run."""
        sim = _run("rail")
        report = launcher_release_metrics(sim)
        assert report is not None, "released rail run must surface launcher metrics"
        # Matches the raw pybind dict (the helper only validates the envelope).
        raw = sim.launcher_release_metrics()
        assert report.exit_velocity_mps == pytest.approx(raw["exit_velocity_mps"])
        assert report.tip_off_omega_rad_s == pytest.approx(raw["tip_off_omega_rad_s"])
        assert report.initial_dispersion_cep_m == pytest.approx(
            raw["initial_dispersion_cep_m"]
        )
        assert report.release_time_s == pytest.approx(raw["release_time_s"])
        assert report.exit_velocity_mps > 0.0

    def test_release_metrics_helper_none_for_free_body(self) -> None:
        """L7 / Rule #36 — no launcher ⇒ honest None, never a zero-tuple."""
        assert launcher_release_metrics(_run("free_body")) is None
        assert launcher_release_metrics(_run(None)) is None


# ---------------------------------------------------------------------------
# Wire-level — full stack through the live FastAPI endpoint (Rule #14)
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    # Lazy import: keep the FastAPI app off the unit-test collection path so
    # the presets-sim tests above and these endpoint tests don't co-import
    # ``app`` + ``presets`` at module load (duplicate-module fragility).
    from m13_py.server.app import create_app

    return TestClient(create_app())


def _run_payload(launcher_type, **extra):
    payload = {
        "preset": _PRESET,
        "dt": 0.005,
        "duration": 2.0,
        "stop_on_ground_impact": False,
        # This launcher regression predates the system-wide ECEF default and
        # intentionally exercises the historical local launch-frame baseline.
        "integration_frame": "flat_ned",
        # 10° off vertical so the rail tip-off bends the trajectory observably.
        "launch_pitch_deg": _LAUNCH_PITCH_DEG,
        "launch_heading_deg": _LAUNCH_HEADING_DEG,
    }
    if launcher_type is not None:
        lm = {"mode": "ground", "launcher_type": launcher_type}
        lm.update(extra)
        payload["launch_mode"] = lm
    return payload


class TestLauncherWire:
    def test_rail_run_returns_200(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_run_payload("rail"))
        assert r.status_code == 200, r.text

    def test_longitudinal_plane_platform_property_reaches_rail_run(
        self, client: TestClient,
    ) -> None:
        """General lateral-guide policy crosses the real REST/run boundary."""
        payload = _run_payload(
            "rail",
            launcher_config={
                "rail_length_m": 5.0,
                "rail_effective_length_m": 5.0,
                "support_transition_length_m": 0.8,
                "support_station_from_nose_m": 3.0,
                "tip_off_time_constant_s": 0.0,
                "support_translation_constraint": "longitudinal_plane",
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        assert r.json()["launcher"] is not None

    def test_rail_changes_run_vs_no_launcher(self, client: TestClient) -> None:
        """essential #4 — launcher_type reaches the operator-facing run."""
        r_rail = client.post("/api/runs", json=_run_payload("rail"))
        r_none = client.post("/api/runs", json=_run_payload(None))
        assert r_rail.status_code == 200, r_rail.text
        assert r_none.status_code == 200, r_none.text
        last_rail = r_rail.json()["history"][-1]
        last_none = r_none.json()["history"][-1]
        # The rail tip-off perturbs body pitch rate → final omega + position
        # differ from the unconstrained launch.
        assert last_rail["omega_body"] != last_none["omega_body"]
        assert last_rail["pos_ned"] != last_none["pos_ned"]

    def test_free_body_run_bit_exact_vs_no_launcher(self, client: TestClient) -> None:
        """SR-LAUNCH-FREEBODY-001 over the wire — free_body == no-launcher."""
        r_fb = client.post("/api/runs", json=_run_payload("free_body"))
        r_none = client.post("/api/runs", json=_run_payload(None))
        assert r_fb.status_code == 200, r_fb.text
        assert r_none.status_code == 200, r_none.text
        assert r_fb.json()["history"] == r_none.json()["history"]

    def test_bad_launcher_config_rejected_422(self, client: TestClient) -> None:
        """essential #6 — invalid config fails loud (Rule #13), not silently."""
        payload = _run_payload("rail", launcher_config={"rail_length_m": -5.0})
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text

    # ── J-R7.62 — RunResponse.launcher sidecar reaches the operator (L7) ─────
    def test_rail_run_surfaces_launcher_sidecar(self, client: TestClient) -> None:
        """L7 closure — the launcher pick's metrics reach the run response.

        Pre-J-R7.62 the C++ sim computed exit velocity + tip-off but the run
        handler dropped them (acceptance.launcher hard-coded None), so no
        operator surface ever saw them — a Rule #16 converse orphan output.
        """
        r = client.post("/api/runs", json=_run_payload("rail"))
        assert r.status_code == 200, r.text
        launcher = r.json()["launcher"]
        assert launcher is not None, "rail run must surface a launcher sidecar"
        assert set(launcher.keys()) == {
            "exit_velocity_mps",
            "tip_off_omega_rad_s",
            "initial_dispersion_cep_m",
            "release_time_s",
        }
        # Tip-off is the launch-phase signature — non-zero for an off-vertical
        # rail (Carlucci §10.4), confirming a real value (not a fabricated 0).
        assert launcher["tip_off_omega_rad_s"] > 0.0
        assert math.isfinite(launcher["exit_velocity_mps"])

    def test_free_body_run_launcher_sidecar_null(self, client: TestClient) -> None:
        """Rule #36 — free_body / no-launcher runs surface launcher: null."""
        r_fb = client.post("/api/runs", json=_run_payload("free_body"))
        r_none = client.post("/api/runs", json=_run_payload(None))
        assert r_fb.status_code == 200, r_fb.text
        assert r_none.status_code == 200, r_none.text
        assert r_fb.json()["launcher"] is None
        assert r_none.json()["launcher"] is None
