"""MAJOR-A (Zarchan Ch.3 Fig 3.1) — wire-level regression: the realistic
homing-loop seeker LOS-rate chain reaches the closed-loop runner.

Closes the Ch.3 audit finding MAJOR-A: the closed-loop runner fed proportional
navigation the IDEAL geometric line-of-sight rate (computed from truth), so the
simulated homing loop was geometry-centric — optimistic, noise-free. The fix
adds an opt-in seeker → noise-filter chain (SeekerLosModel) that proportional
navigation consumes via ``NavState.los_rate_meas_ned``:

  * C++ SeekerLosModel: noisy LOS angle → Zarchan Ch.7 two-state fading-memory
    filter (β) → measured LOS rate (J-R7.CH7.1 — no explicit finite difference).
  * pybind exposes ``SeekerLosConfig`` + the ``seeker_los`` ctor arg.
  * ``RunRequest.seeker_los_noise`` (mrad on the wire) → ``app.py`` builds the
    config (mrad → rad) → ClosedLoopRunner.
  * Provenance / fail-loud (Rule #13/#16): ``seeker_los_noise`` requires a
    target (the geometry the seeker measures) — 422 otherwise.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks for
the schema seam).

@req SR-SIM-SEEKER-LOS-001 SR-SIM-SEEKER-LOS-003 Rule #13 Rule #14 Rule #16
     Rule #20
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


class TestSeekerLosWiring:
    def test_seeker_los_noise_run_succeeds(self, client: TestClient) -> None:
        """A closed-loop PN run with seeker LOS noise + target completes and
        still reports a real miss (Rule #16 — the option reaches the loop)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "angle_bias_sigma_mrad": 0.5,
                    "filter_beta": 0.8,
                    "seed": 42,
                }
            ),
        )
        assert r.status_code == 200, r.text
        miss = r.json().get("miss")
        assert miss is not None
        assert miss["min_range_m"] is not None
        assert miss["min_range_m"] >= 0.0

    def test_default_run_unchanged_when_noise_absent(
        self, client: TestClient
    ) -> None:
        """No seeker_los_noise ⇒ ideal geometric LOS (legacy path) still runs."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None

    def test_pn_biased_noise_changes_miss(self, client: TestClient) -> None:
        """The live seeker measurement reaches pn-biased, so sigma changes the
        deterministic miss metric rather than being an inert wire field."""
        import math

        payload = _payload(
            duration=5.0,
            guidance_backend="pn-biased",
            guidance_params={"pn_gain": 4.0, "impact_angle_deg": -45.0},
            seeker_override={
                "kind": "IR",
                "min_range_m": 1.0,
                "snr_threshold_db": 6.0,
                "snr_saturation_db": 40.0,
                "reference_range_m": 1000.0,
                "nominal_snr_db": 30.0,
                "range_snr_exponent": 2.0,
                "fov_half_angle_rad": math.radians(60.0),
                "max_range_m": 5000.0,
            },
        )

        def run(sigma_mrad: float) -> float:
            body = dict(payload)
            body["seeker_los_noise"] = {
                "angle_noise_sigma_mrad": sigma_mrad,
                "filter_beta": 0.8,
                "seed": 42,
            }
            response = client.post("/api/runs", json=body)
            assert response.status_code == 200, response.text
            return response.json()["miss"]["min_range_m"]

        small_sigma_m = run(0.5)
        large_sigma_m = run(10.0)
        assert run(0.5) == small_sigma_m
        assert small_sigma_m != large_sigma_m


class TestSeekerLosFailLoud:
    def test_noise_without_target_rejected(self, client: TestClient) -> None:
        """seeker_los_noise needs the engagement geometry it measures — without
        a target it is a contract violation, not a silent no-op (Rule #13)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                target_pose=None,
                seeker_los_noise={"angle_noise_sigma_mrad": 1.0},
            ),
        )
        assert r.status_code == 422, r.text

    def test_noise_out_of_envelope_rejected(self, client: TestClient) -> None:
        """Sigma beyond the documented envelope (le=100 mrad) is rejected at the
        schema boundary (Rule #32 / Rule #13)."""
        r = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise={"angle_noise_sigma_mrad": 500.0}),
        )
        assert r.status_code == 422, r.text

        # β must be in [0, 1): β = 1 freezes the filter (Zarchan Ch.7 envelope).
        r2 = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise={"filter_beta": 1.0}),
        )
        assert r2.status_code == 422, r2.text

        # The deprecated cutoff alias keeps its ge=0 envelope.
        r3 = client.post(
            "/api/runs",
            json=_payload(seeker_los_noise={"filter_cutoff_hz": -1.0}),
        )
        assert r3.status_code == 422, r3.text


class TestSeekerLosDeprecatedCutoffBridge:
    def test_legacy_cutoff_bridges_to_beta(self, client: TestClient) -> None:
        """A saved scenario sending only the DEPRECATED filter_cutoff_hz must
        still run (bridged to β = exp(−π·f_c·dt) at the boundary, Rule #24)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "filter_cutoff_hz": 10.0,  # deprecated alias
                    "seed": 7,
                }
            ),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None


def _warning_rules(body: Dict[str, Any]) -> list[str]:
    return [w.get("rule") for w in body.get("warnings", [])]


class TestSeekerSampleRate:
    """J-R7.CH7.4 (Zarchan Ch.7) — the seeker sample interval Ts is decoupled
    from the integration step H and snapped to an integer multiple of dt
    (Ts/H must be a large integer). Wire-level proof the option reaches the loop
    and the advisories fire (Rule #14 / #16 / #13)."""

    _DEGENERATE = "rule-13-seeker-sample-rate-degenerate"
    _SNAPPED = "rule-13-seeker-sample-rate-snapped"

    def test_default_rate_honors_nominal_no_degenerate_warning(
        self, client: TestClient
    ) -> None:
        # Omitted sample_rate_hz ⇒ 10 Hz nominal (Zarchan Ch.7) ⇒ Ts = 0.1 s ⇒
        # Ts/H = 10 at dt = 0.01 (a large integer): no degenerate advisory.
        r = client.post(
            "/api/runs",
            json=_payload(
                seeker_los_noise={"angle_noise_sigma_mrad": 1.0, "seed": 42}
            ),
        )
        assert r.status_code == 200, r.text
        assert self._DEGENERATE not in _warning_rules(r.json())

    def test_rate_equal_to_dt_warns_degenerate(self, client: TestClient) -> None:
        # sample_rate_hz = 100 ⇒ Ts = 0.01 s = dt ⇒ Ts/H = 1 (degenerate): the
        # sample-and-hold lag is not modelled — non-blocking advisory (warn).
        r = client.post(
            "/api/runs",
            json=_payload(
                dt=0.01,
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "sample_rate_hz": 100.0,
                    "seed": 42,
                },
            ),
        )
        assert r.status_code == 200, r.text  # warn never escalates to 422
        assert self._DEGENERATE in _warning_rules(r.json())

    def test_rate_snapped_to_dt_multiple_emits_info(
        self, client: TestClient
    ) -> None:
        # sample_rate_hz = 13 ⇒ Ts ≈ 0.0769 s; at dt = 0.01 the nearest integer
        # multiple is Ts = 0.08 s (stride 8) ⇒ the rate is snapped ⇒ info.
        r = client.post(
            "/api/runs",
            json=_payload(
                dt=0.01,
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "sample_rate_hz": 13.0,
                    "seed": 42,
                },
            ),
        )
        assert r.status_code == 200, r.text
        assert self._SNAPPED in _warning_rules(r.json())

    def test_explicit_clean_rate_runs_silently(self, client: TestClient) -> None:
        # sample_rate_hz = 20 ⇒ Ts = 0.05 s = 5·dt (clean integer multiple):
        # neither the degenerate nor the snapped advisory fires.
        r = client.post(
            "/api/runs",
            json=_payload(
                dt=0.01,
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "sample_rate_hz": 20.0,
                    "seed": 42,
                },
            ),
        )
        assert r.status_code == 200, r.text
        rules = _warning_rules(r.json())
        assert self._DEGENERATE not in rules
        assert self._SNAPPED not in rules
        assert r.json().get("miss") is not None

    def test_rate_below_envelope_rejected(self, client: TestClient) -> None:
        # sample_rate_hz < 10 Hz is out of the Pydantic envelope (Ts > 0.1 s
        # exceeds the filter dt bound) ⇒ 422 at the schema boundary.
        r = client.post(
            "/api/runs",
            json=_payload(
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "sample_rate_hz": 5.0,
                }
            ),
        )
        assert r.status_code == 422, r.text

    def test_sample_rate_run_is_deterministic(self, client: TestClient) -> None:
        body = _payload(
            dt=0.01,
            seeker_los_noise={
                "angle_noise_sigma_mrad": 2.0,
                "sample_rate_hz": 20.0,
                "filter_beta": 0.8,
                "seed": 777,
            },
        )
        a = client.post("/api/runs", json=body)
        b = client.post("/api/runs", json=body)
        assert a.status_code == 200 and b.status_code == 200
        assert a.json()["miss"]["miss_distance_m"] == b.json()["miss"]["miss_distance_m"]


class TestTargetManeuverEstimator:
    """J-R7.CH7.5 (Zarchan Ch.7 Listing 7.4) — the opt-in three-state
    target-maneuver estimator reaches the loop and APN consumes it; non-APN laws
    get a non-blocking advisory (Rule #14 / #16)."""

    _UNCONSUMED = "rule-16-target-maneuver-estimator-unconsumed"

    def test_apn_with_estimator_runs_and_is_consumed(
        self, client: TestClient
    ) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="apn",
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "estimate_target_maneuver": True,
                    "seed": 42,
                },
            ),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None
        # APN consumes the estimate ⇒ no unconsumed advisory.
        assert self._UNCONSUMED not in _warning_rules(r.json())

    def test_pn_with_estimator_warns_unconsumed(self, client: TestClient) -> None:
        # Plain PN does not apply the ½·N·a_T augmentation ⇒ the estimate is
        # ignored ⇒ non-blocking advisory (warn, not 422).
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="pn",
                seeker_los_noise={
                    "angle_noise_sigma_mrad": 1.0,
                    "estimate_target_maneuver": True,
                    "seed": 42,
                },
            ),
        )
        assert r.status_code == 200, r.text
        assert self._UNCONSUMED in _warning_rules(r.json())

    def test_estimator_default_off_no_warning(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="apn",
                seeker_los_noise={"angle_noise_sigma_mrad": 1.0, "seed": 42},
            ),
        )
        assert r.status_code == 200, r.text
        assert self._UNCONSUMED not in _warning_rules(r.json())

    def test_estimator_run_is_deterministic(self, client: TestClient) -> None:
        body = _payload(
            guidance_backend="apn",
            seeker_los_noise={
                "angle_noise_sigma_mrad": 2.0,
                "estimate_target_maneuver": True,
                "filter_beta": 0.8,
                "seed": 777,
            },
        )
        a = client.post("/api/runs", json=body)
        b = client.post("/api/runs", json=body)
        assert a.status_code == 200 and b.status_code == 200
        assert a.json()["miss"]["miss_distance_m"] == b.json()["miss"]["miss_distance_m"]


class TestSeekerLosDeterminism:
    def test_fixed_seed_is_deterministic(self, client: TestClient) -> None:
        """Same request + same seed ⇒ bit-identical miss (Rule #20)."""
        body = _payload(
            seeker_los_noise={
                "angle_noise_sigma_mrad": 2.0,
                "filter_beta": 0.85,
                "seed": 777,
            }
        )
        a = client.post("/api/runs", json=body)
        b = client.post("/api/runs", json=body)
        assert a.status_code == 200 and b.status_code == 200
        ma = a.json()["miss"]
        mb = b.json()["miss"]
        assert ma["min_range_m"] == mb["min_range_m"]
        assert ma["miss_distance_m"] == mb["miss_distance_m"]
