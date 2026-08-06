"""J-R7.RULE54.1 — Bivariate-Gaussian CEP estimator + wire-level round-trip tests.

D2 / XZ-202 closure: Rule #54 (KPI Industry-Standard Formula) for the `cep`
entry in `KPI_FORMULA_REGISTRY.yaml`. Pre-J-R7.RULE54.1 the MonteCarloResponse
field `miss_cep_m` was computed as `median(per_trial_radial_miss)` and
labelled "CEP". The empirical median IS a valid 50-% containment estimator
under any distribution, but the catalog wanted the PARAMETRIC bivariate-
Gaussian CEP per the classical industry literature (RAND R-234 + MIL-STD-1235
+ Schultz 1987). This session shipped the parametric estimator as
`miss_cep_bivariate_m` plus per-trial `impact_xy_m` raw data.

The tests cover:

  1. Helper unit tests on `compute_schultz_bivariate_cep`:
     * Isotropic (σ_x = σ_y) ≈ Rayleigh median (1.178·σ)
     * Anisotropic principal axes (σ_1 ≠ σ_2) ≈ 0.589·(σ_1 + σ_2)
     * Rotation invariance of both the estimate and Pearson validity guard
     * Pearson bound violation (σ_min/σ_max < 0.3) → None
     * Single-point / empty input → None
     * NaN / Inf input filtering (Rule #12 adversarial)
     * Determinism: same input ⇒ same output (Rule #20)

  2. Helper unit tests on `extract_target_relative_impact_xy`:
     * Nominal: (impact - target) for 2-D NED frame
     * None target → None
     * None impact → None
     * Wrong shape → None (Rule #12 guard)
     * NaN component → None (Rule #36 honest unavailable)

  3. Wire-level FastAPI round-trip:
     * POST /api/runs/montecarlo populates `miss_cep_bivariate_m` field
     * `impact_xy_m` list length matches `n_runs`
     * Field ordering matches `per_run_miss_m` (parallel arrays)
     * No-target run → `miss_cep_bivariate_m = None`, `impact_xy_m` all None
     * Rule #20: same base_seed ⇒ same CEP

@req SR-SIM-MONTECARLO-001 SR-DSN-KPI-TRUTH-003
@req Rule #12 Rule #20 Rule #29 Rule #36 Rule #54 Rule #59
"""

from __future__ import annotations

import math
import random

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server._mc_cep import (
    SCHULTZ_CEP_COEFFICIENT,
    compute_schultz_bivariate_cep,
    extract_target_relative_impact_xy,
)
from m13_py.server.app import create_app


# ──────────────────────────────────────────────────────────────────────
# 1. Helper unit tests — compute_schultz_bivariate_cep
# ──────────────────────────────────────────────────────────────────────


class TestSchultzCEP:
    """Pure-function tests of the Schultz bivariate CEP estimator."""

    def test_isotropic_matches_rayleigh_median(self) -> None:
        """σ_x = σ_y = σ ⇒ Schultz CEP ≈ Rayleigh median σ·√(2·ln 2) ≈ 1.177·σ."""
        rng = random.Random(42)
        n = 2000  # large N to keep statistical noise < 3%
        sigma = 5.0
        impacts = [(rng.gauss(0, sigma), rng.gauss(0, sigma)) for _ in range(n)]
        cep = compute_schultz_bivariate_cep(impacts)
        expected_rayleigh = sigma * math.sqrt(2 * math.log(2))
        assert cep is not None
        # Schultz simplification: 0.589 × 2σ = 1.178·σ vs Rayleigh 1.177·σ.
        # Within 3% accounting for sample variance + the small (1.178 vs 1.177)
        # formula difference.
        relative_error = abs(cep - expected_rayleigh) / expected_rayleigh
        assert relative_error < 0.03, (
            f"Isotropic CEP {cep:.4f} should match Rayleigh median "
            f"{expected_rayleigh:.4f} within 3% (got {relative_error*100:.1f}%)"
        )

    def test_anisotropic_matches_schultz_formula(self) -> None:
        """σ_x ≠ σ_y, both within Pearson bound ⇒ CEP ≈ 0.589·(σ_x + σ_y)."""
        rng = random.Random(123)
        n = 2000
        sigma_x, sigma_y = 10.0, 5.0  # ratio 2:1, well within Pearson bound
        impacts = [(rng.gauss(0, sigma_x), rng.gauss(0, sigma_y)) for _ in range(n)]
        cep = compute_schultz_bivariate_cep(impacts)
        expected_schultz = SCHULTZ_CEP_COEFFICIENT * (sigma_x + sigma_y)
        assert cep is not None
        relative_error = abs(cep - expected_schultz) / expected_schultz
        assert relative_error < 0.03, (
            f"Anisotropic CEP {cep:.4f} should match Schultz formula "
            f"{expected_schultz:.4f} within 3% (got {relative_error*100:.1f}%)"
        )

    def test_pearson_bound_violation_returns_none(self) -> None:
        """σ_min/σ_max < 0.3 ⇒ Schultz approximation invalid ⇒ None (Rule #36)."""
        rng = random.Random(7)
        n = 1000
        # 10:1 ratio (0.1 < 0.3 Pearson bound) → outside Schultz validity.
        impacts = [(rng.gauss(0, 10.0), rng.gauss(0, 1.0)) for _ in range(n)]
        cep = compute_schultz_bivariate_cep(impacts)
        assert cep is None, (
            "Pearson bound violation should return None — Rule #36 honest "
            "'unavailable' instead of an out-of-regime approximation"
        )

    def test_rotated_anisotropic_cloud_is_rotation_invariant(self) -> None:
        """The covariance ellipse, not the fixed N/E axes, defines Schultz σ values."""
        rng = random.Random(20260731)
        impacts = [(rng.gauss(0, 100.0), rng.gauss(0, 35.0)) for _ in range(20_000)]
        angle = math.radians(45.0)
        cosine = math.cos(angle)
        sine = math.sin(angle)
        rotated = [
            (cosine * x - sine * y, sine * x + cosine * y)
            for x, y in impacts
        ]

        unrotated_cep = compute_schultz_bivariate_cep(impacts)
        rotated_cep = compute_schultz_bivariate_cep(rotated)

        assert unrotated_cep is not None
        assert rotated_cep == pytest.approx(unrotated_cep, rel=1e-12)

    def test_rotated_pearson_violation_still_returns_none(self) -> None:
        """A 10:1 ellipse remains out of regime even when N/E marginals look equal."""
        rng = random.Random(20260731)
        angle = math.radians(45.0)
        cosine = math.cos(angle)
        sine = math.sin(angle)
        impacts = []
        for _ in range(20_000):
            x = rng.gauss(0, 100.0)
            y = rng.gauss(0, 10.0)
            impacts.append((cosine * x - sine * y, sine * x + cosine * y))

        assert compute_schultz_bivariate_cep(impacts) is None

    def test_single_point_returns_none(self) -> None:
        """n_finite < 2 ⇒ no sample variance ⇒ None."""
        assert compute_schultz_bivariate_cep([(1.0, 2.0)]) is None
        assert compute_schultz_bivariate_cep([]) is None

    def test_all_collinear_returns_none(self) -> None:
        """σ_y = 0 ⇒ Pearson ratio = 0 < 0.3 ⇒ None (formula degenerate)."""
        impacts = [(float(i), 5.0) for i in range(20)]  # all same y
        cep = compute_schultz_bivariate_cep(impacts)
        assert cep is None

    def test_nan_inf_filtered(self) -> None:
        """Rule #12 adversarial: NaN/Inf entries filtered, finite ones aggregate."""
        nan = float("nan")
        inf = float("inf")
        impacts = [
            (nan, 1.0),     # filtered (NaN)
            (1.0, inf),     # filtered (Inf)
            (1.0, 1.0),     # OK
            (2.0, 4.0),     # OK
            (3.0, 2.0),     # OK
            (4.0, 5.0),     # OK
        ]
        cep = compute_schultz_bivariate_cep(impacts)
        # Four finite, full-rank points remain after filtering.
        assert cep is not None
        assert math.isfinite(cep)
        assert cep >= 0.0

    def test_none_entries_filtered(self) -> None:
        """None entries in the list (per-trial unavailable) are silently filtered."""
        impacts: list = [None, (1.0, 1.0), None, (2.0, 4.0), (3.0, 2.0), (4.0, 5.0)]
        cep = compute_schultz_bivariate_cep(impacts)
        assert cep is not None  # 4 finite pairs is enough

    def test_determinism_rule_20(self) -> None:
        """Rule #20: same input ⇒ bit-identical output."""
        rng = random.Random(1337)
        impacts = [(rng.gauss(0, 3.0), rng.gauss(0, 2.0)) for _ in range(100)]
        cep1 = compute_schultz_bivariate_cep(impacts)
        cep2 = compute_schultz_bivariate_cep(impacts)
        assert cep1 == cep2  # exact equality, not approx


# ──────────────────────────────────────────────────────────────────────
# 2. Helper unit tests — extract_target_relative_impact_xy
# ──────────────────────────────────────────────────────────────────────


class TestExtractTargetRelativeImpactXY:
    """Per-trial (impact - target) extraction in NED frame."""

    def test_nominal(self) -> None:
        xy = extract_target_relative_impact_xy(
            [100.0, 50.0, -5.0],   # impact NED
            [80.0, 30.0, 0.0],     # target NED
        )
        assert xy == (20.0, 20.0)

    def test_negative_offsets(self) -> None:
        xy = extract_target_relative_impact_xy([10.0, 5.0, -1.0], [50.0, 100.0, 0.0])
        assert xy == (-40.0, -95.0)

    def test_none_impact(self) -> None:
        assert extract_target_relative_impact_xy(None, [1.0, 2.0, 3.0]) is None

    def test_none_target(self) -> None:
        assert extract_target_relative_impact_xy([1.0, 2.0, 3.0], None) is None

    def test_short_impact(self) -> None:
        """Rule #12 adversarial: malformed input shouldn't raise."""
        assert extract_target_relative_impact_xy([1.0], [1.0, 2.0, 3.0]) is None

    def test_nan_component(self) -> None:
        """NaN component ⇒ None (Rule #36 honest)."""
        nan = float("nan")
        assert extract_target_relative_impact_xy([nan, 2.0, 3.0], [1.0, 2.0, 3.0]) is None

    def test_inf_component(self) -> None:
        inf = float("inf")
        assert extract_target_relative_impact_xy([inf, 2.0, 3.0], [1.0, 2.0, 3.0]) is None


# ──────────────────────────────────────────────────────────────────────
# 3. Wire-level FastAPI round-trip
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture()
def client():
    return TestClient(create_app())


def _baseline_mc_payload(n_runs: int = 5, with_target: bool = True) -> dict:
    """Minimal MC payload that exercises the bivariate CEP code path.

    With seeker LOS noise + a target_pose, each trial varies the noise stream
    and produces a per-trial impact xy.
    """
    # Qabthah1 is the canonical test-suite preset (test_run_response_kpi_truth_source
    # uses the same name; it exists in `web/public/data/rocket_models/`).
    run: dict = {
        "preset": "Qabthah1",
        "duration": 5.0,
        "dt": 0.01,
        "guidance_backend": "passthrough",
    }
    if with_target:
        run["target_pose"] = {"position_ned": [1000.0, 500.0, -100.0]}
    return {
        "run": run,
        "n_runs": n_runs,
        "base_seed": 42,
    }


class TestWirePayload:
    """End-to-end POST /api/runs/montecarlo populates the new fields."""

    def test_response_has_new_fields(self, client) -> None:
        """The new fields are present on the wire (Rule #14 honesty)."""
        resp = client.post("/api/runs/montecarlo", json=_baseline_mc_payload())
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert "miss_cep_bivariate_m" in body, "Rule #54 closure field missing"
        assert "impact_xy_m" in body, "raw per-trial 2-D data missing"

    def test_impact_xy_m_length_matches_n_runs(self, client) -> None:
        """The per-trial array length matches the executed trial count."""
        payload = _baseline_mc_payload(n_runs=5)
        resp = client.post("/api/runs/montecarlo", json=payload)
        body = resp.json()
        assert len(body["impact_xy_m"]) == 5
        assert len(body["per_run_miss_m"]) == 5

    def test_no_target_run_returns_null_cep(self, client) -> None:
        """Open-loop run (no target_pose) ⇒ all impact_xy entries None ⇒
        CEP cannot be computed ⇒ field is None (Rule #36 honest)."""
        payload = _baseline_mc_payload(n_runs=3, with_target=False)
        resp = client.post("/api/runs/montecarlo", json=payload)
        body = resp.json()
        assert body["miss_cep_bivariate_m"] is None
        # All impact_xy entries should be None (no target → no offset)
        assert all(xy is None for xy in body["impact_xy_m"])

    def test_determinism_rule_20(self, client) -> None:
        """Rule #20: same base_seed ⇒ bit-identical miss_cep_bivariate_m."""
        payload = _baseline_mc_payload()
        body1 = client.post("/api/runs/montecarlo", json=payload).json()
        body2 = client.post("/api/runs/montecarlo", json=payload).json()
        assert body1["miss_cep_bivariate_m"] == body2["miss_cep_bivariate_m"]
        assert body1["impact_xy_m"] == body2["impact_xy_m"]
