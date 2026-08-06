"""J-R7.5.1 — Stevens.G2/G3/G4 design tool endpoint + parity tests.

18 server tests (6 per tool: 2 happy, 2 rejection, 2 parity) +
12 pybind parity tests (4 per tool: happy + edge + rejection + property).

@req SR-DSN-STEV-G234-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
import m13_py  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ======================================================================
# Helper: canonical 2-state plant (double integrator)
# ======================================================================
def _double_integrator():
    """Discrete-time double integrator (dt = 0.01s)."""
    dt = 0.01
    A = np.array([[1.0, dt], [0.0, 1.0]])
    B = np.array([[0.5 * dt * dt], [dt]])
    C = np.eye(2)
    return A, B, C


def _ltr_body():
    """Standard LTR request body for the double integrator."""
    A, B, C = _double_integrator()
    return {
        "A": A.tolist(),
        "B": B.tolist(),
        "C": C.tolist(),
        "Q_lqr": np.eye(2).tolist(),
        "R_lqr": [[1.0]],
        "Q_w": (0.01 * np.eye(2)).tolist(),
        "R_v": (0.1 * np.eye(2)).tolist(),
        "rho": 100.0,
    }


def _eig_body_real():
    """Eigenstructure assignment: 2-state plant, real desired poles."""
    A = np.array([[0.0, 1.0], [-2.0, -3.0]])
    B = np.array([[0.0], [1.0]])
    C = np.eye(2)
    return {
        "A": A.tolist(),
        "B": B.tolist(),
        "C": C.tolist(),
        "desired_eigenvalues_real": [-5.0, -6.0],
        "desired_eigenvalues_imag": [0.0, 0.0],
        "desired_eigenvectors_real": [[1.0, 0.0], [0.0, 1.0]],
    }


# ======================================================================
# SECTION 1: H∞ Weight Endpoint Tests (6)
# ======================================================================

class TestHinfEndpoint:
    def test_happy_low_pass(self, client):
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 100.0, "K_inf": 0.01, "omega_c": 10.0,
            "weight_type": "low_pass",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert "state_space" in body
        ss = body["state_space"]
        assert len(ss["A"]) == 1 and len(ss["A"][0]) == 1
        assert body["h_inf_norm"] > 0
        assert body["weight_type"] == "low_pass"

    def test_happy_high_pass(self, client):
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 0.01, "K_inf": 100.0, "omega_c": 10.0,
            "weight_type": "high_pass",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["h_inf_norm"] > 0

    def test_reject_omega_zero(self, client):
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 100.0, "K_inf": 0.01, "omega_c": 0.0,
        })
        assert r.status_code == 422

    def test_reject_omega_negative(self, client):
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 100.0, "K_inf": 0.01, "omega_c": -5.0,
        })
        assert r.status_code == 422

    def test_parity_dc_gain(self, client):
        """H(0) must equal K_dc."""
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 50.0, "K_inf": 0.5, "omega_c": 10.0,
        })
        assert r.status_code == 200
        ss = r.json()["state_space"]
        A = np.array(ss["A"])
        B = np.array(ss["B"])
        C = np.array(ss["C"])
        D = np.array(ss["D"])
        H0 = C @ np.linalg.solve(-A, B) + D
        np.testing.assert_allclose(H0[0, 0], 50.0, rtol=1e-10)

    def test_parity_inf_gain(self, client):
        """H(∞) ≈ D = K_inf."""
        r = client.post("/api/design/hinf/synthesize", json={
            "K_dc": 50.0, "K_inf": 0.5, "omega_c": 10.0,
        })
        assert r.status_code == 200
        ss = r.json()["state_space"]
        D = np.array(ss["D"])
        np.testing.assert_allclose(D[0, 0], 0.5, rtol=1e-10)


# ======================================================================
# SECTION 2: LTR Endpoint Tests (6)
# ======================================================================

class TestLtrEndpoint:
    def test_happy_basic(self, client):
        r = client.post("/api/design/ltr/recover", json=_ltr_body())
        assert r.status_code == 200, r.text
        body = r.json()
        assert "K" in body and "L" in body
        K = np.array(body["K"])
        L = np.array(body["L"])
        assert K.shape == (1, 2)
        assert L.shape == (2, 2)
        assert body["control_dare_iters"] > 0

    def test_happy_rho_sweep(self, client):
        """Higher rho → K unchanged, L adapts."""
        b1 = _ltr_body()
        b1["rho"] = 1.0
        r1 = client.post("/api/design/ltr/recover", json=b1)
        b2 = _ltr_body()
        b2["rho"] = 1000.0
        r2 = client.post("/api/design/ltr/recover", json=b2)
        assert r1.status_code == 200 and r2.status_code == 200
        K1 = np.array(r1.json()["K"])
        K2 = np.array(r2.json()["K"])
        np.testing.assert_allclose(K1, K2, rtol=1e-10,
                                   err_msg="K must not change with rho")
        L1 = np.array(r1.json()["L"])
        L2 = np.array(r2.json()["L"])
        assert not np.allclose(L1, L2), "L must change with rho"

    def test_reject_negative_rho(self, client):
        b = _ltr_body()
        b["rho"] = -1.0
        r = client.post("/api/design/ltr/recover", json=b)
        assert r.status_code == 422

    def test_reject_dimension_mismatch(self, client):
        b = _ltr_body()
        b["Q_lqr"] = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        r = client.post("/api/design/ltr/recover", json=b)
        assert r.status_code == 422

    def test_parity_K_matches_dare(self, client):
        """K from LTR must match K from solve_dare on the same plant."""
        A, B, _ = _double_integrator()
        Q = np.eye(2)
        R = np.array([[1.0]])
        dare_result = m13_py.math.solve_dare(A, B, Q, R)
        K_dare = np.asarray(dare_result.K)

        r = client.post("/api/design/ltr/recover", json=_ltr_body())
        K_ltr = np.array(r.json()["K"])
        np.testing.assert_allclose(K_ltr, K_dare, atol=1e-10)

    def test_parity_Q_w_aug(self, client):
        """Q_w_aug = Q_w + rho * B @ B.T."""
        _, B, _ = _double_integrator()
        b = _ltr_body()
        rho = b["rho"]
        Q_w = np.array(b["Q_w"])
        expected = Q_w + rho * B @ B.T

        r = client.post("/api/design/ltr/recover", json=b)
        actual = np.array(r.json()["Q_w_aug"])
        np.testing.assert_allclose(actual, expected, atol=1e-12)


# ======================================================================
# SECTION 3: Eigenstructure Assignment Endpoint Tests (6)
# ======================================================================

class TestEigEndpoint:
    def test_happy_real_poles(self, client):
        r = client.post("/api/design/eig/assign", json=_eig_body_real())
        assert r.status_code == 200, r.text
        body = r.json()
        assert "K" in body
        K = np.array(body["K"])
        assert K.shape == (1, 2)
        assert isinstance(body["feasible"], bool)

    def test_happy_achieved_eigenvalues(self, client):
        r = client.post("/api/design/eig/assign", json=_eig_body_real())
        body = r.json()
        achieved = sorted([e["real"] for e in body["achieved_eigenvalues"]])
        np.testing.assert_allclose(achieved, [-6.0, -5.0], atol=1e-8)

    def test_reject_wrong_count(self, client):
        b = _eig_body_real()
        b["desired_eigenvalues_real"] = [-5.0]
        b["desired_eigenvalues_imag"] = [0.0]
        r = client.post("/api/design/eig/assign", json=b)
        assert r.status_code == 422

    def test_reject_mismatched_lengths(self, client):
        b = _eig_body_real()
        b["desired_eigenvalues_imag"] = [0.0]
        r = client.post("/api/design/eig/assign", json=b)
        assert r.status_code == 422

    def test_parity_closed_loop_eigenvalues(self, client):
        """Closed-loop A_cl = A - B*K*C must have the desired eigenvalues."""
        b = _eig_body_real()
        A = np.array(b["A"])
        B = np.array(b["B"])
        C = np.array(b["C"])

        r = client.post("/api/design/eig/assign", json=b)
        K = np.array(r.json()["K"])
        A_cl = A - B @ K @ C
        eigs_cl = sorted(np.linalg.eigvals(A_cl).real)
        np.testing.assert_allclose(eigs_cl, [-6.0, -5.0], atol=1e-8)

    def test_parity_projection_quality_in_unit_range(self, client):
        """Projection quality is a cosine — must be in [0, 1]."""
        r = client.post("/api/design/eig/assign", json=_eig_body_real())
        body = r.json()
        assert len(body["projection_quality"]) == 2
        for q in body["projection_quality"]:
            assert 0.0 <= q <= 1.0, f"projection quality {q} out of range"


# ======================================================================
# SECTION 4: Pybind Parity Tests (12 = 4 per tool)
# ======================================================================

class TestHinfPybindParity:
    def test_make_weight_dc_gain(self):
        ss = m13_py.design.make_first_order_weight(
            100.0, 0.01, 10.0, m13_py.design.WeightShape.LowPass)
        A = np.asarray(ss.A)
        B = np.asarray(ss.B)
        C = np.asarray(ss.C)
        D = np.asarray(ss.D)
        H0 = C @ np.linalg.solve(-A, B) + D
        np.testing.assert_allclose(H0[0, 0], 100.0, rtol=1e-10)

    def test_make_weight_inf_gain(self):
        ss = m13_py.design.make_first_order_weight(
            100.0, 0.01, 10.0, m13_py.design.WeightShape.LowPass)
        D = np.asarray(ss.D)
        np.testing.assert_allclose(D[0, 0], 0.01, rtol=1e-10)

    def test_h_inf_norm_ss_peak(self):
        ss = m13_py.design.make_first_order_weight(
            50.0, 1.0, 5.0, m13_py.design.WeightShape.LowPass)
        peak, omega = m13_py.design.h_inf_norm_ss(ss, 0.01, 1000.0, 200)
        np.testing.assert_allclose(peak, 50.0, rtol=0.01)

    def test_logspace_endpoints(self):
        grid = m13_py.design.logspace(0.1, 100.0, 50)
        assert len(grid) == 50
        np.testing.assert_allclose(grid[0], 0.1, rtol=1e-10)
        np.testing.assert_allclose(grid[-1], 100.0, rtol=1e-10)


class TestLtrPybindParity:
    def test_ltr_returns_correct_shapes(self):
        A, B, C = _double_integrator()
        spec = m13_py.design.LtrSpec()
        spec.A = A
        spec.B = B
        spec.C = C
        spec.Q_lqr = np.eye(2)
        spec.R_lqr = np.array([[1.0]])
        spec.Q_w = 0.01 * np.eye(2)
        spec.R_v = 0.1 * np.eye(2)
        spec.rho = 10.0
        r = m13_py.design.design_lqg_ltr(spec)
        assert np.asarray(r.K).shape == (1, 2)
        assert np.asarray(r.L).shape == (2, 2)
        assert np.asarray(r.P).shape == (2, 2)
        assert np.asarray(r.M).shape == (2, 2)

    def test_ltr_K_matches_dare(self):
        A, B, C = _double_integrator()
        Q = np.eye(2)
        R = np.array([[1.0]])
        dare_r = m13_py.math.solve_dare(A, B, Q, R)
        K_dare = np.asarray(dare_r.K)

        spec = m13_py.design.LtrSpec()
        spec.A = A
        spec.B = B
        spec.C = C
        spec.Q_lqr = Q
        spec.R_lqr = R
        spec.Q_w = 0.01 * np.eye(2)
        spec.R_v = 0.1 * np.eye(2)
        spec.rho = 100.0
        r = m13_py.design.design_lqg_ltr(spec)
        K_ltr = np.asarray(r.K)
        np.testing.assert_allclose(K_ltr, K_dare, atol=1e-10)

    def test_ltr_Q_w_aug_formula(self):
        A, B, C = _double_integrator()
        Q_w = 0.01 * np.eye(2)
        rho = 50.0
        spec = m13_py.design.LtrSpec()
        spec.A = A
        spec.B = B
        spec.C = C
        spec.Q_lqr = np.eye(2)
        spec.R_lqr = np.array([[1.0]])
        spec.Q_w = Q_w
        spec.R_v = 0.1 * np.eye(2)
        spec.rho = rho
        r = m13_py.design.design_lqg_ltr(spec)
        expected = Q_w + rho * B @ B.T
        np.testing.assert_allclose(np.asarray(r.Q_w_aug), expected, atol=1e-12)

    def test_ltr_rejects_negative_rho(self):
        A, B, C = _double_integrator()
        spec = m13_py.design.LtrSpec()
        spec.A = A
        spec.B = B
        spec.C = C
        spec.Q_lqr = np.eye(2)
        spec.R_lqr = np.array([[1.0]])
        spec.Q_w = 0.01 * np.eye(2)
        spec.R_v = 0.1 * np.eye(2)
        spec.rho = -1.0
        with pytest.raises(RuntimeError, match="rho"):
            m13_py.design.design_lqg_ltr(spec)


class TestEigPybindParity:
    @staticmethod
    def _setup():
        A = np.array([[0.0, 1.0], [-2.0, -3.0]])
        B = np.array([[0.0], [1.0]])
        C = np.eye(2)
        eig_re = np.array([-5.0, -6.0])
        eig_im = np.array([0.0, 0.0])
        vr = np.eye(2)
        vi = np.zeros((2, 2))
        return A, B, C, eig_re, eig_im, vr, vi

    def test_eig_assigns_desired_poles(self):
        A, B, C, eig_re, eig_im, vr, vi = self._setup()
        r = m13_py.design.assign_eigenstructure_output_feedback(
            A, B, C, eig_re, eig_im, vr, vi)
        K = np.asarray(r["K"])
        A_cl = A - B @ K @ C
        eigs = sorted(np.linalg.eigvals(A_cl).real)
        np.testing.assert_allclose(eigs, [-6.0, -5.0], atol=1e-8)

    def test_eig_returns_achieved_eigenvalues(self):
        A, B, C, eig_re, eig_im, vr, vi = self._setup()
        r = m13_py.design.assign_eigenstructure_output_feedback(
            A, B, C, eig_re, eig_im, vr, vi)
        achieved_re = sorted(r["achieved_eigenvalues_real"])
        np.testing.assert_allclose(achieved_re, [-6.0, -5.0], atol=1e-8)
        for im in r["achieved_eigenvalues_imag"]:
            assert abs(im) < 1e-9

    def test_eig_projection_quality_returned(self):
        A, B, C, eig_re, eig_im, vr, vi = self._setup()
        r = m13_py.design.assign_eigenstructure_output_feedback(
            A, B, C, eig_re, eig_im, vr, vi)
        assert len(r["projection_quality"]) == 2
        for q in r["projection_quality"]:
            assert 0.0 <= q <= 1.0

    def test_eig_rejects_wrong_spec_count(self):
        A, B, C, _, _, vr, vi = self._setup()
        bad_re = np.array([-5.0])
        bad_im = np.array([0.0])
        with pytest.raises(RuntimeError, match="(exactly n|n entries)"):
            m13_py.design.assign_eigenstructure_output_feedback(
                A, B, C, bad_re, bad_im, vr, vi)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
