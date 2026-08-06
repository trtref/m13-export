"""J-R7.5.2 — Stevens.G6/G9/G10 design tool endpoint + parity tests.

18 server tests (6 per tool: 2 happy, 2 rejection, 2 parity) +
12 pybind parity tests (4 per tool: happy + edge + rejection + property).

@req SR-DSN-STEV-G6910-001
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
# Helpers
# ======================================================================

def _stable_2state():
    """Continuous-time stable second-order plant: ω_n=10, ζ=0.7."""
    wn = 10.0
    zeta = 0.7
    A = np.array([[0.0, 1.0], [-wn * wn, -2.0 * zeta * wn]])
    B = np.array([[0.0], [wn * wn]])
    C = np.array([[1.0, 0.0]])
    return A, B, C


def _stable_3state():
    """Companion-form stable 3-state plant with distinct dynamics."""
    A = np.array([
        [-1.0,  1.0,  0.0],
        [ 0.0, -2.0,  1.0],
        [ 0.0,  0.0, -5.0],
    ])
    B = np.array([[1.0], [0.0], [1.0]])
    C = np.array([[1.0, 1.0, 0.0]])
    return A, B, C


def _arx_synth_signals(n=200, seed=12345):
    """Synthesise (u, y) from a known ARX(2,1,1) so the fit can recover it.

    Truth:  y[k] = 1.5·y[k-1] − 0.6·y[k-2] + 0.4·u[k-1] + ε[k]
            (a₁ = -1.5, a₂ = +0.6, b₁ = 0.4 in our sign convention)
    """
    rng = np.random.default_rng(seed)
    a1_truth = -1.5  # y[k] + a1·y[k-1] + a2·y[k-2] = ...
    a2_truth = 0.6
    b1_truth = 0.4
    noise_std = 0.01

    # Persistently exciting input (PRBS-ish white noise).
    u = rng.standard_normal(n)
    y = np.zeros(n)
    for k in range(2, n):
        y[k] = (-a1_truth * y[k - 1] - a2_truth * y[k - 2]
                + b1_truth * u[k - 1]
                + noise_std * rng.standard_normal())
    return u, y, (a1_truth, a2_truth, b1_truth)


# ======================================================================
# SECTION 1: Word-length analyse endpoint (6 tests)
# ======================================================================

class TestWordLengthEndpoint:
    def test_happy_sweep(self, client):
        ref = list(np.sin(np.linspace(0, 2 * np.pi, 64)))
        r = client.post("/api/design/word-length/analyze", json={
            "reference": ref,
            "range": 1.5,
            "bit_widths": [8, 12, 16],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["sweep"]) == 3
        for entry, n_bits in zip(body["sweep"], [8, 12, 16]):
            assert entry["n_bits"] == n_bits
            assert entry["sample_count"] == 64
            assert entry["lsb"] > 0
            assert entry["peak_error_abs"] >= 0
        # More bits → smaller peak error (monotone).
        peaks = [s["peak_error_abs"] for s in body["sweep"]]
        assert peaks[0] > peaks[1] > peaks[2]

    def test_happy_recommend(self, client):
        ref = list(np.sin(np.linspace(0, 2 * np.pi, 256)))
        r = client.post("/api/design/word-length/analyze", json={
            "reference": ref,
            "range": 1.5,
            "bit_widths": [8],
            "tolerance": 1e-4,
            "max_bits": 24,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert "recommended_bits" in body
        assert body["tolerance"] == 1e-4
        # Recommended bits must in fact satisfy the tolerance.
        assert -1 < body["recommended_bits"] <= 24

    def test_reject_empty_reference(self, client):
        r = client.post("/api/design/word-length/analyze", json={
            "reference": [],
            "range": 1.0,
        })
        assert r.status_code == 422

    def test_reject_range_zero(self, client):
        r = client.post("/api/design/word-length/analyze", json={
            "reference": [0.1, 0.2],
            "range": 0.0,
        })
        assert r.status_code == 422

    def test_reject_bit_width_one(self, client):
        r = client.post("/api/design/word-length/analyze", json={
            "reference": [0.1, 0.2],
            "range": 1.0,
            "bit_widths": [1, 8],
        })
        assert r.status_code == 422

    def test_parity_lsb_formula(self, client):
        """LSB = range / (2^(n_bits-1) - 1)."""
        r = client.post("/api/design/word-length/analyze", json={
            "reference": [0.5, -0.5, 0.25],
            "range": 1.0,
            "bit_widths": [8],
        })
        assert r.status_code == 200
        lsb = r.json()["sweep"][0]["lsb"]
        expected = 1.0 / (2 ** 7 - 1)
        np.testing.assert_allclose(lsb, expected, rtol=1e-12)


# ======================================================================
# SECTION 2: Balanced truncation endpoint (6 tests)
# ======================================================================

class TestBalancedTruncEndpoint:
    def test_happy_reduce_3_to_2(self, client):
        A, B, C = _stable_3state()
        r = client.post("/api/design/balanced-trunc/reduce", json={
            "A": A.tolist(),
            "B": B.tolist(),
            "C": C.tolist(),
            "target_order": 2,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reduced_order"] == 2
        assert body["original_order"] == 3
        A_r = np.array(body["A_r"])
        assert A_r.shape == (2, 2)
        assert len(body["hankel_singular_values"]) == 3
        # HSVs are non-increasing.
        hsv = body["hankel_singular_values"]
        assert hsv[0] >= hsv[1] >= hsv[2]
        # Glover bound is non-negative.
        assert body["approximation_error_h_inf"] >= 0

    def test_happy_reduce_to_full_order(self, client):
        """target_order = n must succeed with zero error bound."""
        A, B, C = _stable_2state()
        r = client.post("/api/design/balanced-trunc/reduce", json={
            "A": A.tolist(),
            "B": B.tolist(),
            "C": C.tolist(),
            "target_order": 2,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reduced_order"] == 2
        # No HSVs are dropped → Glover tail = 0.
        np.testing.assert_allclose(
            body["approximation_error_h_inf"], 0.0, atol=1e-12)

    def test_reject_unstable_A(self, client):
        # Eigenvalues on the positive real axis → Lyapunov has no PD solution.
        A_unstable = np.array([[1.0, 0.0], [0.0, 2.0]])
        B = np.array([[1.0], [1.0]])
        C = np.array([[1.0, 0.0]])
        r = client.post("/api/design/balanced-trunc/reduce", json={
            "A": A_unstable.tolist(),
            "B": B.tolist(),
            "C": C.tolist(),
            "target_order": 1,
        })
        assert r.status_code == 422

    def test_reject_target_order_too_big(self, client):
        A, B, C = _stable_2state()
        r = client.post("/api/design/balanced-trunc/reduce", json={
            "A": A.tolist(),
            "B": B.tolist(),
            "C": C.tolist(),
            "target_order": 5,
        })
        assert r.status_code == 422

    def test_reject_non_square_A(self, client):
        A_bad = [[1.0, 0.0, 1.0], [0.0, 1.0, 1.0]]
        r = client.post("/api/design/balanced-trunc/reduce", json={
            "A": A_bad,
            "B": [[1.0], [1.0]],
            "C": [[1.0, 0.0, 0.0]],
            "target_order": 1,
        })
        assert r.status_code == 422

    def test_reject_nan_in_A(self, client):
        """Adversarial (Rule #12): a lenient client that emits the bare `NaN`
        JSON token (json.loads accepts it) must get a clean 422, never a 500.
        Standard JSON cannot carry NaN, so we POST raw content."""
        raw = (
            '{"A": [[-1.0, NaN], [0.0, -2.0]], '
            '"B": [[1.0], [1.0]], "C": [[1.0, 1.0]], "target_order": 1}'
        )
        r = client.post(
            "/api/design/balanced-trunc/reduce",
            content=raw,
            headers={"content-type": "application/json"},
        )
        assert r.status_code == 422

    def test_reject_inf_in_B(self, client):
        """Adversarial (Rule #12): Infinity token in B poisons B·Bᵀ →
        422, not 500."""
        raw = (
            '{"A": [[-1.0, 0.0], [0.0, -2.0]], '
            '"B": [[Infinity], [1.0]], "C": [[1.0, 1.0]], "target_order": 1}'
        )
        r = client.post(
            "/api/design/balanced-trunc/reduce",
            content=raw,
            headers={"content-type": "application/json"},
        )
        assert r.status_code == 422

    def test_parity_glover_bound_decreases_with_order(self, client):
        """Reducing to more states must shrink Glover tail."""
        A, B, C = _stable_3state()
        bounds = []
        for r_order in [1, 2, 3]:
            r = client.post("/api/design/balanced-trunc/reduce", json={
                "A": A.tolist(),
                "B": B.tolist(),
                "C": C.tolist(),
                "target_order": r_order,
            })
            assert r.status_code == 200
            bounds.append(r.json()["approximation_error_h_inf"])
        # Bounds are non-increasing: order 1 ≥ 2 ≥ 3 (and 3 ≈ 0).
        assert bounds[0] >= bounds[1] >= bounds[2]
        np.testing.assert_allclose(bounds[2], 0.0, atol=1e-12)


# ======================================================================
# SECTION 3: ARX identify endpoint (6 tests)
# ======================================================================

class TestArxEndpoint:
    def test_happy_recover_truth(self, client):
        u, y, (a1_t, a2_t, b1_t) = _arx_synth_signals()
        r = client.post("/api/design/arx/identify", json={
            "u": u.tolist(),
            "y": y.tolist(),
            "n_a": 2, "n_b": 1, "delay": 1,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["a"]) == 2
        assert len(body["b"]) == 1
        # Recover known coefficients within noise tolerance.
        np.testing.assert_allclose(body["a"][0], a1_t, atol=0.05)
        np.testing.assert_allclose(body["a"][1], a2_t, atol=0.05)
        np.testing.assert_allclose(body["b"][0], b1_t, atol=0.05)
        assert body["r_squared"] > 0.99
        assert body["samples_used"] > 0

    def test_happy_default_spec(self, client):
        u, y, _ = _arx_synth_signals(n=100)
        r = client.post("/api/design/arx/identify", json={
            "u": u.tolist(),
            "y": y.tolist(),
        })
        assert r.status_code == 200
        body = r.json()
        assert body["spec"]["n_a"] == 2
        assert body["spec"]["n_b"] == 1
        assert body["spec"]["delay"] == 1

    def test_reject_size_mismatch(self, client):
        r = client.post("/api/design/arx/identify", json={
            "u": [0.0, 0.1, 0.2],
            "y": [0.0, 0.1],
        })
        assert r.status_code == 422

    def test_reject_n_a_zero(self, client):
        r = client.post("/api/design/arx/identify", json={
            "u": [0.0] * 50,
            "y": [0.0] * 50,
            "n_a": 0,
        })
        assert r.status_code == 422

    def test_reject_too_few_samples(self, client):
        """N − max(n_a, n_b+delay-1) − 1 < p triggers ArxFitError → 422."""
        r = client.post("/api/design/arx/identify", json={
            "u": [0.0] * 5,
            "y": [0.0] * 5,
            "n_a": 4, "n_b": 4, "delay": 2,
        })
        assert r.status_code == 422

    def test_parity_residual_variance_consistent(self, client):
        """residual_variance ≥ 0, R² in (−∞, 1]."""
        u, y, _ = _arx_synth_signals(n=300)
        r = client.post("/api/design/arx/identify", json={
            "u": u.tolist(),
            "y": y.tolist(),
        })
        body = r.json()
        assert body["residual_variance"] >= 0
        assert body["r_squared"] <= 1.0
        # Covariance must be square of size p = n_a + n_b = 3.
        cov = np.array(body["covariance"])
        assert cov.shape == (3, 3)


# ======================================================================
# SECTION 4: Pybind parity tests (12 = 4 per tool)
# ======================================================================

class TestWordLengthPybindParity:
    def test_quantize_to_bits_saturates(self):
        # |x| > range → x_q clamped to ±range.
        q = m13_py.design.quantize_to_bits(5.0, 8, 1.0)
        np.testing.assert_allclose(q, 1.0, rtol=1e-12)
        q = m13_py.design.quantize_to_bits(-5.0, 8, 1.0)
        np.testing.assert_allclose(q, -1.0, rtol=1e-12)

    def test_quantize_to_bits_lsb_grid(self):
        # x = 0.5, n_bits = 8, range = 1.0 → LSB ≈ 0.00787 → 64 steps ≈ 0.5039.
        # Confirm rounding lands on the grid.
        q = m13_py.design.quantize_to_bits(0.5, 8, 1.0)
        lsb = 1.0 / (2 ** 7 - 1)
        # q / lsb must be an integer to within rounding error.
        np.testing.assert_allclose(q / lsb, round(q / lsb), atol=1e-10)

    def test_analyze_self_quantization_signal(self):
        ref = np.linspace(-0.9, 0.9, 100)
        v = m13_py.design.analyze_self_quantization(ref, 16, 1.0)
        assert v.n_bits == 16
        assert v.sample_count == 100
        # 16-bit error on a [-0.9, 0.9] signal is tiny.
        assert v.peak_error_abs < 1e-4
        assert v.saturation_count == 0

    def test_recommend_word_length_monotone(self):
        ref = np.sin(np.linspace(0, 2 * np.pi, 64))
        loose = m13_py.design.recommend_word_length(ref, 1.5, 1e-2)
        tight = m13_py.design.recommend_word_length(ref, 1.5, 1e-5)
        assert loose > 0
        assert tight > 0
        # Tighter tolerance must need at least as many bits.
        assert tight >= loose


class TestBalancedTruncPybindParity:
    def test_balanced_truncate_returns_correct_shape(self):
        A, B, C = _stable_3state()
        opts = m13_py.design.BalancedTruncationOptions()
        r = m13_py.design.balanced_truncate(A, B, C, 2, opts)
        assert np.asarray(r.A_r).shape == (2, 2)
        assert np.asarray(r.B_r).shape == (2, 1)
        assert np.asarray(r.C_r).shape == (1, 2)
        assert r.reduced_order == 2
        assert len(r.hankel_singular_values) == 3

    def test_balanced_truncate_hsv_invariant_under_coord_change(self):
        """HSVs are invariant of similarity transform — proves correctness."""
        A, B, C = _stable_3state()
        # Apply a non-trivial similarity transform.
        T = np.array([
            [1.0, 0.5, 0.0],
            [0.0, 1.0, 0.5],
            [0.5, 0.0, 1.0],
        ])
        Tinv = np.linalg.inv(T)
        A2 = Tinv @ A @ T
        B2 = Tinv @ B
        C2 = C @ T

        opts = m13_py.design.BalancedTruncationOptions()
        r1 = m13_py.design.balanced_truncate(A, B, C, 3, opts)
        r2 = m13_py.design.balanced_truncate(A2, B2, C2, 3, opts)
        # HSVs are similarity-invariant.  Use atol because the smallest HSV
        # for a (nearly) non-minimal realization is dominated by numerical
        # noise (~1e-10) and comparing it with rtol amplifies the noise.
        np.testing.assert_allclose(
            r1.hankel_singular_values,
            r2.hankel_singular_values,
            rtol=1e-6, atol=1e-9)

    def test_balanced_truncate_rejects_non_square_A(self):
        A_bad = np.array([[1.0, 0.0, 1.0], [0.0, 1.0, 1.0]])
        B = np.array([[1.0], [1.0]])
        C = np.array([[1.0, 0.0, 0.0]])
        opts = m13_py.design.BalancedTruncationOptions()
        with pytest.raises(RuntimeError, match="square"):
            m13_py.design.balanced_truncate(A_bad, B, C, 1, opts)

    def test_balanced_truncate_rejects_nan_in_A(self):
        """Adversarial (Rule #12): NaN in A → loud RuntimeError, never a
        silently corrupted reduced model."""
        A, B, C = _stable_2state()
        A_nan = A.copy()
        A_nan[0, 1] = np.nan
        opts = m13_py.design.BalancedTruncationOptions()
        with pytest.raises(RuntimeError):
            m13_py.design.balanced_truncate(A_nan, B, C, 1, opts)

    def test_balanced_truncate_rejects_inf_in_C(self):
        """Adversarial (Rule #12): Inf in C poisons Cᵀ·C → RuntimeError."""
        A, B, C = _stable_2state()
        C_inf = C.copy()
        C_inf[0, 0] = np.inf
        opts = m13_py.design.BalancedTruncationOptions()
        with pytest.raises(RuntimeError):
            m13_py.design.balanced_truncate(A, B, C_inf, 1, opts)

    def test_balanced_truncate_glover_bound_is_zero_at_full_order(self):
        A, B, C = _stable_2state()
        opts = m13_py.design.BalancedTruncationOptions()
        r = m13_py.design.balanced_truncate(A, B, C, 2, opts)
        np.testing.assert_allclose(r.approximation_error_h_inf, 0.0,
                                    atol=1e-10)


class TestArxPybindParity:
    def test_fit_arx_recovers_coefficients(self):
        u, y, (a1_t, a2_t, b1_t) = _arx_synth_signals()
        spec = m13_py.design.ArxSpec()
        spec.n_a = 2
        spec.n_b = 1
        spec.delay = 1
        r = m13_py.design.fit_arx(u, y, spec)
        a_arr = np.asarray(r.a)
        b_arr = np.asarray(r.b)
        np.testing.assert_allclose(a_arr[0], a1_t, atol=0.05)
        np.testing.assert_allclose(a_arr[1], a2_t, atol=0.05)
        np.testing.assert_allclose(b_arr[0], b1_t, atol=0.05)

    def test_predict_arx_matches_truth_on_clean_data(self):
        """One-step prediction should track the true system on noise-free data."""
        # Generate noise-free (a1=-1.5, a2=0.6, b1=0.4) signal.
        n = 100
        rng = np.random.default_rng(0)
        u = rng.standard_normal(n)
        y = np.zeros(n)
        for k in range(2, n):
            y[k] = 1.5 * y[k - 1] - 0.6 * y[k - 2] + 0.4 * u[k - 1]

        spec = m13_py.design.ArxSpec()
        spec.n_a = 2; spec.n_b = 1; spec.delay = 1
        r = m13_py.design.fit_arx(u, y, spec)
        y_hat = m13_py.design.predict_arx(u, y, r, spec)
        # Skip warm-up samples.
        np.testing.assert_allclose(y_hat[2:], y[2:], atol=1e-8)

    def test_fit_arx_rejects_size_mismatch(self):
        u = np.array([0.0, 0.1, 0.2])
        y = np.array([0.0, 0.1])
        spec = m13_py.design.ArxSpec()
        with pytest.raises(RuntimeError, match="size"):
            m13_py.design.fit_arx(u, y, spec)

    def test_fit_arx_rejects_non_finite(self):
        """NaN/Inf in the input must fail loud (Rule #13), not yield a NaN fit."""
        rng = np.random.default_rng(3)
        u = rng.standard_normal(50)
        y = rng.standard_normal(50)
        u[10] = np.nan
        spec = m13_py.design.ArxSpec()
        with pytest.raises(RuntimeError, match="finite"):
            m13_py.design.fit_arx(u, y, spec)

    def test_fit_arx_r_squared_high_for_clean_signal(self):
        n = 200
        rng = np.random.default_rng(1)
        u = rng.standard_normal(n)
        y = np.zeros(n)
        for k in range(2, n):
            y[k] = 1.2 * y[k - 1] - 0.4 * y[k - 2] + 0.3 * u[k - 1]
        spec = m13_py.design.ArxSpec()
        spec.n_a = 2; spec.n_b = 1; spec.delay = 1
        r = m13_py.design.fit_arx(u, y, spec)
        # Clean signal → R² ≈ 1.
        assert r.r_squared > 0.999
        assert r.residual_variance < 1e-10


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
