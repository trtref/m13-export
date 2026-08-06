"""Rule #14 + #16 — Wire-level regression for the navigation q/r contract.

Closes the Page 3.2 Navigation → sim P0: the wizard's ``NavigationSpec.q/r``
is the EKF **covariance** diagonal (15-state Q / 6-measurement R) — the
persist/validate representation enforced by ``gnc_config.NavigationConfig``.
The run-wire ``RunRequest.navigation_params`` expects an *incompatible*
representation: process-noise **spectral densities** (``ekf_q_diag``, 4/7
entries) + per-sensor **variances** (``ekf_r_diag``, 3/4 entries), strictly
positive.

Until the fix, ``useSimStore`` routed the covariance diagonal verbatim into the
run-wire densities, so EVERY run 422'd once Page 3.2 was visited — both because
of the length mismatch (15≠4, 6≠3) AND because the seed's zero bias-state
entries violate the strict-positive validator. The frontend now stops routing
q/r; the run uses the estimator's calibrated defaults.

These tests POST through the live FastAPI TestClient (the contract the mocked
``vi.spyOn(api, 'post')`` unit test could never exercise):

* A default ekf15 nav run (no ``navigation_params``) returns 200.
* An ekf15 nav run carrying only sensor noise multipliers returns 200.
* The wizard's covariance diagonal, IF routed as ``ekf_q_diag``/``ekf_r_diag``,
  is rejected with 422 — the proof of *why* the frontend must not route it
  (guards against re-introducing the regression).

@req SR-NAV-WIRE-PARAMS-001 Rule #14 Rule #16 Rule #13
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


# The actual wizard seed (Page 3.2 / NavigationConfig.default_navigation_ekf15):
# 15-state Q covariance diagonal + 6-state R diagonal — the PERSIST/validate
# representation, NOT the run-wire (Rule #83 founding instance). The bias-state
# entries were 0.0 prior to J-D2.RULE83.1 (singular Q if ever consumed); the
# updated seed uses realistic tactical-MEMS bias variances (1e-8 m²/s⁴ for
# accel bias, 1e-12 (rad/s)² for gyro bias). The length-mismatch rejection
# below is the primary regression guard — the run-wire ekf_q_diag expects 4
# entries, not 15.
_WIZARD_Q15 = [1.0e-2, 1.0e-2, 1.0e-2,    # position variance
               1.0e-3, 1.0e-3, 1.0e-3,    # velocity variance
               1.0e-4, 1.0e-4, 1.0e-4,    # attitude variance
               1.0e-8, 1.0e-8, 1.0e-8,    # accel-bias variance (J-D2.RULE83.1)
               1.0e-12, 1.0e-12, 1.0e-12]  # gyro-bias variance (J-D2.RULE83.1)
_WIZARD_R6 = [1.0, 1.0, 1.0, 0.1, 0.1, 0.1]


class TestDefaultNavRunSucceeds:
    """The default ekf15 nav run no longer 422s (the P0 closure)."""

    def test_ekf15_backend_without_nav_params_runs(self, client: TestClient) -> None:
        payload = _base_payload(navigation_backend="ekf15")
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_ekf22_backend_without_nav_params_runs(self, client: TestClient) -> None:
        # ekf22's canonical default carries mag_earth_random_walk = 0.0, which a
        # routed ekf_q_diag could never express (strict-positive). Defaults path
        # must run cleanly.
        payload = _base_payload(navigation_backend="ekf22")
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_ekf15_with_only_sensor_multipliers_runs(self, client: TestClient) -> None:
        payload = _base_payload(
            navigation_backend="ekf15",
            navigation_params={"sensor_noise_multipliers": {"imu_accel": 2.0}},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text


class TestCovarianceDiagonalIsIncompatibleWithRunWire:
    """Why the frontend must NOT route q/r — the run-wire rejects the
    covariance representation. Guards against re-introducing the regression."""

    def test_wizard_q15_routed_as_ekf_q_diag_is_rejected(
        self, client: TestClient
    ) -> None:
        payload = _base_payload(
            navigation_backend="ekf15",
            navigation_params={"ekf_q_diag": _WIZARD_Q15},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text

    def test_wizard_r6_routed_as_ekf_r_diag_is_rejected(
        self, client: TestClient
    ) -> None:
        # All-positive but wrong length (6 ≠ 3) — isolates the length mismatch
        # from the zero-entry rejection above.
        payload = _base_payload(
            navigation_backend="ekf15",
            navigation_params={"ekf_r_diag": _WIZARD_R6},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text

    def test_zero_density_rejected(self, client: TestClient) -> None:
        # Even a correct-length (4) ekf_q_diag with a zero entry — the shape the
        # ekf22 canonical default would need — is rejected (strict-positive).
        payload = _base_payload(
            navigation_backend="ekf15",
            navigation_params={"ekf_q_diag": [0.05, 0.005, 5e-4, 0.0]},
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text
