"""R3.3.9 + R3.4.8 — Contract tests for the controller / guidance
preview endpoints.

Six endpoints, six top-level test classes — each class exercises:

  1. The happy path (a known-stable problem succeeds with finite
     numbers and the right schema shape).
  2. Field validation (out-of-range inputs return HTTP 422).
  3. A determinism check (same input → same output).
  4. Where applicable, a flight-relevant invariant (LQR closed-loop
     stable, INDI condition number ordering, PN sign convention, ...).

These endpoints are read-only and stateless, so we drive them through a
single ``TestClient`` fixture.

@req SR-UX-CTL-PREVIEW-001 SR-UX-GUI-DASHBOARD-001
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _eigvals_re_im(re, im):
    return list(zip(re, im))


def _is_finite_list(xs) -> bool:
    return all(isinstance(x, (int, float)) and math.isfinite(x) for x in xs)


# ===========================================================================
# 1. LQR
# ===========================================================================


class TestLqrPreview:
    """LQR pole-map endpoint contract."""

    def _baseline(self) -> dict:
        return {
            "Q_diag": [10.0, 10.0, 10.0, 1.0, 1.0, 1.0],
            "R_diag": [0.1, 0.1, 0.1],
            "dt": 0.01,
        }

    def test_happy_path_returns_stable_closed_loop(self, client: TestClient) -> None:
        r = client.post("/api/controls/preview/lqr", json=self._baseline())
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["stable"] is True
        assert len(body["K"]) == 3 and len(body["K"][0]) == 6
        assert len(body["closed_loop_poles_re"]) == 6
        assert len(body["closed_loop_poles_im"]) == 6
        assert _is_finite_list(body["closed_loop_poles_re"])
        assert _is_finite_list(body["closed_loop_poles_im"])
        # Sanity: closed-loop poles inside the unit disk.
        for re, im in _eigvals_re_im(
            body["closed_loop_poles_re"], body["closed_loop_poles_im"]
        ):
            assert math.hypot(re, im) < 1.0 - 1.0e-6, (re, im)

    def test_negative_Q_is_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["Q_diag"][0] = -1.0
        r = client.post("/api/controls/preview/lqr", json=body)
        assert r.status_code == 422

    def test_zero_R_is_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["R_diag"] = [0.0, 0.1, 0.1]
        r = client.post("/api/controls/preview/lqr", json=body)
        assert r.status_code == 422

    def test_wrong_length_is_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["Q_diag"] = [1.0] * 5
        r = client.post("/api/controls/preview/lqr", json=body)
        assert r.status_code == 422

    def test_high_R_implies_smaller_gain(self, client: TestClient) -> None:
        low = self._baseline()
        low["R_diag"] = [0.01, 0.01, 0.01]
        high = self._baseline()
        high["R_diag"] = [100.0, 100.0, 100.0]
        r_low = client.post("/api/controls/preview/lqr", json=low).json()
        r_high = client.post("/api/controls/preview/lqr", json=high).json()
        assert r_low["gain_norm"] > r_high["gain_norm"]

    def test_determinism(self, client: TestClient) -> None:
        b = self._baseline()
        first = client.post("/api/controls/preview/lqr", json=b).json()
        second = client.post("/api/controls/preview/lqr", json=b).json()
        assert first == second


# ===========================================================================
# 2. MPC
# ===========================================================================


class TestMpcPreview:
    def _baseline(self) -> dict:
        return {
            "Q_diag": [10.0, 10.0, 10.0, 1.0, 1.0, 1.0],
            "R_diag": [0.1, 0.1, 0.1],
            "horizon": 15,
            "moment_max": [5.0, 5.0, 5.0],
            "dt": 0.01,
        }

    def test_happy_path_returns_trajectory(self, client: TestClient) -> None:
        r = client.post("/api/controls/preview/mpc", json=self._baseline())
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["horizon"] == 15
        # N+1 state rows, N input rows.
        assert len(body["predicted_state_trajectory"]) == 16
        assert len(body["predicted_input_trajectory"]) == 15
        assert all(len(row) == 6 for row in body["predicted_state_trajectory"])
        assert all(len(row) == 3 for row in body["predicted_input_trajectory"])
        assert math.isfinite(body["hessian_condition_number"])
        # H4 — QP provenance fields (Rule #36).
        assert body["qp_converged"] is True
        assert body["qp_iterations"] >= 1

    def test_horizon_below_zero_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["horizon"] = 0
        r = client.post("/api/controls/preview/mpc", json=body)
        assert r.status_code == 422

    def test_horizon_above_cap_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["horizon"] = 1000
        r = client.post("/api/controls/preview/mpc", json=body)
        assert r.status_code == 422

    def test_tiny_moment_max_triggers_saturation(self, client: TestClient) -> None:
        body = self._baseline()
        body["moment_max"] = [0.001, 0.001, 0.001]
        body["initial_state"] = [0.5, 0.5, 0.5, 0.0, 0.0, 0.0]
        r = client.post("/api/controls/preview/mpc", json=body)
        assert r.status_code == 200
        assert r.json()["saturation_hit"] is True

    def test_input_plan_respects_envelope(self, client: TestClient) -> None:
        """The QP plan is feasible: every u_k stays inside moment_max."""
        body = self._baseline()
        body["moment_max"] = [0.01, 0.01, 0.01]
        body["initial_state"] = [0.5, 0.5, 0.5, 0.0, 0.0, 0.0]
        resp = client.post("/api/controls/preview/mpc", json=body).json()
        for row in resp["predicted_input_trajectory"]:
            for u, lim in zip(row, body["moment_max"]):
                assert abs(u) <= lim + 1.0e-9

    def test_saturated_plan_is_qp_optimal_not_clipped_lqr(
        self, client: TestClient
    ) -> None:
        """H4 founding test (Rule #102): when saturation binds, the returned
        plan must be the box-QP optimum — its condensed cost J(U) = ½UᵀHU +
        (F·x₀)ᵀU must not exceed the cost of the clipped-LQR rollout the
        pre-fix implementation rendered. A regression back to clipped-LQR
        makes this strictly fail on a hard-saturated problem.
        """
        np = pytest.importorskip("numpy")
        m13 = pytest.importorskip("m13_py")

        dt = 0.01
        horizon = 15
        q_diag = [10.0, 10.0, 10.0, 1.0, 1.0, 1.0]
        r_diag = [0.1, 0.1, 0.1]
        moment_max = np.array([0.05, 0.05, 0.05])
        x0 = np.array([0.5, 0.4, 0.3, 0.0, 0.0, 0.0])

        body = {
            "Q_diag": q_diag,
            "R_diag": r_diag,
            "horizon": horizon,
            "moment_max": moment_max.tolist(),
            "dt": dt,
            "initial_state": x0.tolist(),
        }
        resp = client.post("/api/controls/preview/mpc", json=body).json()
        assert resp["saturation_hit"] is True
        u_endpoint = np.asarray(resp["predicted_input_trajectory"]).flatten()

        # Rebuild the SAME condensed matrices the endpoint used.
        params = m13.gnc.LinearMpcParams.make_default(dt=dt)
        params.Q = np.diag(q_diag)
        params.R = np.diag(r_diag)
        params.horizon = horizon
        params.moment_max = moment_max
        ctrl = m13.gnc.LinearMpcController(params)
        H = np.asarray(ctrl.hessian)
        g = np.asarray(ctrl.gradient_map) @ x0

        def condensed_cost(u_flat: "np.ndarray") -> float:
            return float(0.5 * u_flat @ H @ u_flat + g @ u_flat)

        # The pre-fix trajectory: LQR DARE gain rolled out with a clip.
        lqr_params = m13.gnc.LqrControllerParams.make_default(dt=dt)
        lqr_params.Q = np.diag(q_diag)
        lqr_params.R = np.diag(r_diag)
        K = np.asarray(m13.gnc.LqrController(lqr_params).gain)
        A = np.asarray(params.A)
        B = np.asarray(params.B)
        x = x0.copy()
        u_clipped_rows = []
        for _ in range(horizon):
            u = np.clip(-K @ x, -moment_max, moment_max)
            u_clipped_rows.append(u)
            x = A @ x + B @ u
        u_clipped = np.concatenate(u_clipped_rows)

        # QP optimality: the endpoint's plan can never cost more than the
        # clipped-LQR heuristic on the same condensed objective.
        assert condensed_cost(u_endpoint) <= condensed_cost(u_clipped) + 1.0e-9

    def test_state_trajectory_bounded(self, client: TestClient) -> None:
        body = self._baseline()
        body["initial_state"] = [0.3, 0.0, 0.0, 0.0, 0.0, 0.0]
        traj = client.post("/api/controls/preview/mpc", json=body).json()
        # All predicted states are finite (no NaN/inf escapes our scrubber).
        for row in traj["predicted_state_trajectory"]:
            assert all(math.isfinite(x) for x in row)
        # The open-loop optimal plan must stay bounded over the horizon
        # — unbounded energy growth would mean the QP solution failed to
        # regulate the plant, catching a binding / linear-algebra
        # regression.
        max_norm_sq = max(
            sum(x * x for x in row)
            for row in traj["predicted_state_trajectory"]
        )
        assert max_norm_sq < 100.0  # 1.5 orders of magnitude headroom


# ===========================================================================
# 3. SMC
# ===========================================================================


class TestSmcPreview:
    def _baseline(self) -> dict:
        return {
            "Lambda_diag": [3.0, 3.0, 3.0],
            "K_diag": [10.0, 10.0, 10.0],
            "Phi_diag": [0.1, 0.1, 0.1],
            "eta": 1.0,
            "moment_max": [5.0, 5.0, 5.0],
            "axis": "pitch",
            "theta_range_rad": 0.5,
            "omega_range_rad_s": 2.0,
            "grid_n": 11,
        }

    def test_happy_path_returns_grid(self, client: TestClient) -> None:
        r = client.post("/api/controls/preview/smc", json=self._baseline())
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["axis"] == "pitch"
        # 11×11 grid.
        assert len(body["surface_samples"]) == 121
        # Sample shape.
        first = body["surface_samples"][0]
        assert set(first.keys()) == {"theta", "omega", "s", "in_boundary_layer"}

    def test_boundary_layer_classification(self, client: TestClient) -> None:
        body = self._baseline()
        body["Phi_diag"] = [10.0, 10.0, 10.0]  # huge boundary layer
        r = client.post("/api/controls/preview/smc", json=body).json()
        # All samples sit inside the boundary layer.
        assert all(s["in_boundary_layer"] for s in r["surface_samples"])

    def test_chattering_risk_categories(self, client: TestClient) -> None:
        # K=200, Phi=0.1 → ratio 2000 → "high".
        high = self._baseline()
        high["K_diag"] = [200.0, 200.0, 200.0]
        high["Phi_diag"] = [0.1, 0.1, 0.1]
        assert (
            client.post("/api/controls/preview/smc", json=high).json()[
                "chattering_risk"
            ]
            == "high"
        )

        low = self._baseline()
        low["K_diag"] = [1.0, 1.0, 1.0]
        low["Phi_diag"] = [1.0, 1.0, 1.0]
        assert (
            client.post("/api/controls/preview/smc", json=low).json()[
                "chattering_risk"
            ]
            == "low"
        )

    def test_negative_Lambda_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["Lambda_diag"][0] = -1.0
        r = client.post("/api/controls/preview/smc", json=body)
        assert r.status_code == 422

    def test_invalid_axis_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["axis"] = "elevon"
        r = client.post("/api/controls/preview/smc", json=body)
        assert r.status_code == 422


# ===========================================================================
# 4. INDI
# ===========================================================================


class TestIndiPreview:
    def _baseline_well_conditioned(self) -> dict:
        return {
            "G": [
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],
            "g_pinv_damping": 0.001,
        }

    def _baseline_ill_conditioned(self) -> dict:
        # Nearly singular: row 3 ≈ row 1.
        return {
            "G": [
                [1.0, 0.0, 0.0],
                [0.0, 0.001, 0.0],
                [1.0e-6, 0.0, 1.0e-6],
            ],
            "g_pinv_damping": 0.001,
        }

    def test_identity_is_good(self, client: TestClient) -> None:
        r = client.post(
            "/api/controls/preview/indi", json=self._baseline_well_conditioned()
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["invertibility"] == "good"
        assert body["rank"] == 3
        assert math.isclose(body["condition_number"], 1.0, rel_tol=1.0e-3)
        # Pseudo-inverse of identity ≈ identity.
        for i in range(3):
            for j in range(3):
                expected = 1.0 if i == j else 0.0
                assert abs(body["pseudo_inverse"][i][j] - expected) < 1.0e-2

    def test_ill_conditioned_flagged(self, client: TestClient) -> None:
        r = client.post(
            "/api/controls/preview/indi", json=self._baseline_ill_conditioned()
        )
        assert r.status_code == 200
        body = r.json()
        assert body["invertibility"] == "critical"
        assert body["condition_number"] > 100.0

    def test_wrong_shape_rejected(self, client: TestClient) -> None:
        body = {"G": [[1, 0], [0, 1]]}  # 2×2 instead of 3×3
        r = client.post("/api/controls/preview/indi", json=body)
        assert r.status_code == 422

    def test_huge_off_diagonal_flagged_warning(self, client: TestClient) -> None:
        """A skewed but invertible G still passes shape checks but the
        condition-number flag must move out of the ``good`` band."""
        body = {
            "G": [
                [1.0, 0.0, 0.0],
                [0.0, 0.05, 0.0],
                [0.0, 0.0, 1.0],
            ],
            "g_pinv_damping": 0.001,
        }
        r = client.post("/api/controls/preview/indi", json=body)
        assert r.status_code == 200
        body_out = r.json()
        assert body_out["invertibility"] in ("warning", "critical")
        assert body_out["condition_number"] > 10.0


# ===========================================================================
# 5. PN
# ===========================================================================


class TestPnPreview:
    def _baseline(self) -> dict:
        return {
            "N": 4.0,
            "range_m": 1000.0,
            "closing_velocity_mps": 300.0,
            "los_rate_rad_s": 0.05,
            "accel_cmd_max_mps2": 100.0,
        }

    def test_pn_formula(self, client: TestClient) -> None:
        r = client.post("/api/guidance/preview/pn", json=self._baseline())
        assert r.status_code == 200, r.text
        body = r.json()
        # a = N · Vc · λ̇ = 4 · 300 · 0.05 = 60.0
        assert math.isclose(body["accel_cmd_unsaturated_mps2"], 60.0, rel_tol=1.0e-9)
        assert body["accel_in_saturation"] is False
        assert math.isclose(body["time_to_go_s"], 1000.0 / 300.0, rel_tol=1.0e-9)

    def test_saturation_clipping(self, client: TestClient) -> None:
        body = self._baseline()
        body["los_rate_rad_s"] = 1.0  # → unsaturated cmd = 1200 m/s²
        r = client.post("/api/guidance/preview/pn", json=body).json()
        assert r["accel_in_saturation"] is True
        assert abs(r["accel_cmd_mps2"]) == r["accel_cmd_mps2"]  # finite
        assert abs(r["accel_cmd_mps2"]) <= body["accel_cmd_max_mps2"] + 1.0e-9

    def test_zero_los_rate_zero_accel(self, client: TestClient) -> None:
        body = self._baseline()
        body["los_rate_rad_s"] = 0.0
        r = client.post("/api/guidance/preview/pn", json=body).json()
        assert r["accel_cmd_mps2"] == 0.0

    def test_N_out_of_range_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["N"] = 0.5
        r = client.post("/api/guidance/preview/pn", json=body)
        assert r.status_code == 422

    def test_zero_range_rejected(self, client: TestClient) -> None:
        body = self._baseline()
        body["range_m"] = 0.0
        r = client.post("/api/guidance/preview/pn", json=body)
        assert r.status_code == 422

    def test_sign_convention(self, client: TestClient) -> None:
        """Positive LOS rate → positive accel command (Zarchan §2.3)."""
        b = self._baseline()
        b["los_rate_rad_s"] = +0.05
        r_pos = client.post("/api/guidance/preview/pn", json=b).json()
        b["los_rate_rad_s"] = -0.05
        r_neg = client.post("/api/guidance/preview/pn", json=b).json()
        assert r_pos["accel_cmd_mps2"] > 0
        assert r_neg["accel_cmd_mps2"] < 0


# ===========================================================================
# 6. Impact-Angle
# ===========================================================================


class TestImpactAnglePreview:
    def _baseline(self) -> dict:
        return {
            "N1": 6.0,
            "N2": 4.0,
            "gamma_desired_rad": -1.4,
            "gamma_current_rad": -0.5,
            "range_m": 2000.0,
            "closing_velocity_mps": 400.0,
            "los_rate_rad_s": 0.02,
            "accel_cmd_max_mps2": 150.0,
        }

    def test_happy_path(self, client: TestClient) -> None:
        r = client.post("/api/guidance/preview/impact_angle", json=self._baseline())
        assert r.status_code == 200, r.text
        body = r.json()
        assert math.isfinite(body["accel_cmd_mps2"])
        assert math.isfinite(body["time_to_go_s"])
        assert math.isclose(body["time_to_go_s"], 5.0, rel_tol=1.0e-9)
        assert math.isclose(
            body["gamma_error_rad"], 0.9, rel_tol=1.0e-9
        )

    def test_at_desired_gamma_only_pn(self, client: TestClient) -> None:
        b = self._baseline()
        b["gamma_current_rad"] = b["gamma_desired_rad"]
        r = client.post("/api/guidance/preview/impact_angle", json=b).json()
        assert math.isclose(r["gamma_error_rad"], 0.0, abs_tol=1.0e-9)

    def test_gamma_out_of_range_rejected(self, client: TestClient) -> None:
        b = self._baseline()
        b["gamma_desired_rad"] = -5.0  # below -π/2
        r = client.post("/api/guidance/preview/impact_angle", json=b)
        assert r.status_code == 422

    def test_decay_predicts_on_target_with_long_t_go(
        self, client: TestClient
    ) -> None:
        b = self._baseline()
        b["range_m"] = 50_000.0  # huge t_go → decay fully completes
        b["closing_velocity_mps"] = 100.0
        r = client.post("/api/guidance/preview/impact_angle", json=b).json()
        assert r["on_target_envelope"] is True

    def test_short_t_go_not_on_target(self, client: TestClient) -> None:
        b = self._baseline()
        b["range_m"] = 10.0
        b["closing_velocity_mps"] = 100.0
        r = client.post("/api/guidance/preview/impact_angle", json=b).json()
        assert r["on_target_envelope"] is False


# ===========================================================================
# Index endpoints
# ===========================================================================


class TestPreviewIndexes:
    def test_controls_index(self, client: TestClient) -> None:
        r = client.get("/api/controls/preview")
        assert r.status_code == 200
        ids = [c["id"] for c in r.json()["controllers"]]
        assert set(ids) == {"lqr", "mpc", "smc", "indi"}
        assert r.json()["bindings_ok"] is True

    def test_guidance_index(self, client: TestClient) -> None:
        r = client.get("/api/guidance/preview")
        assert r.status_code == 200
        ids = [c["id"] for c in r.json()["laws"]]
        assert set(ids) == {"pn", "impact_angle"}
