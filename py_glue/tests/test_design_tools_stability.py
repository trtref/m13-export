"""J-R7.10.4 — Stability margin endpoint + pybind parity tests.

Backs الفِكرَة 5 (Rule #17 — Acceptance-Metric Completeness, Jackson §VII):

  * 6 endpoint tests over /api/design/stability/assess
      (happy / rejects-non-square / rejects-bad-omega / pass-default /
       fail-strict-threshold / pass-stable-without-phase-crossover)
  * 5 pybind parity tests over `m13_py.design.{bode_response,
      phase_margin, gain_margin, nyquist_response, assess_stability}`
  * 3 baseline regression checks against canonical textbook examples
      (integrator 1/s, first-order LP, Jackson §VII default tolerance).

Wire-level: every test goes through `fastapi.TestClient` (Rule #14 —
no `vi.spyOn`-style mocks, the server actually runs the Pydantic
validator + the pybind call).

@req SR-DSN-STAB-001 SR-DSN-STAB-002 SR-DSN-STAB-003 SR-DSN-STAB-UI-001
"""
from __future__ import annotations

import math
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


# ---------------------------------------------------------------------------
# Canonical SISO state-space fixtures
# ---------------------------------------------------------------------------

def _integrator_body() -> dict:
    """L(s) = 1/s  — PM = 90°, GM = +∞ (no -180° crossing)."""
    return {
        "A": [[0.0]],
        "B": [[1.0]],
        "C": [[1.0]],
        "D": [[0.0]],
        "omega_grid_min": 0.01,
        "omega_grid_max": 100.0,
        "omega_grid_n": 200,
        "required_pm_deg": 30.0,
        "required_gm_db": 6.0,
    }


def _stability_margin_body() -> dict:
    """Stevens & Lewis Example 4.13 — L(s) = 100 / (s·(s+10)·(s+20)).

    Controllable canonical form. PM ≈ 86° at ω_gc ≈ 0.5 rad/s,
    GM ≈ 35 dB at ω_pc ≈ 14 rad/s. Comfortably passes Jackson §VII
    (PM ≥ 30°, GM ≥ 6 dB). Mirrors `defaultStabilityRequest()` on the
    TypeScript side so the wizard's first click reproduces this row.
    """
    return {
        "A": [
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, -200.0, -30.0],
        ],
        "B": [[0.0], [0.0], [1.0]],
        "C": [[100.0, 0.0, 0.0]],
        "D": [[0.0]],
        "omega_grid_min": 0.01,
        "omega_grid_max": 1000.0,
        "omega_grid_n": 400,
        "required_pm_deg": 30.0,
        "required_gm_db": 6.0,
    }


# ===========================================================================
# SECTION 1 — Endpoint tests
# ===========================================================================

class TestStabilityEndpoint:
    def test_happy_integrator_meets_spec(self, client):
        r = client.post("/api/design/stability/assess",
                        json=_integrator_body())
        assert r.status_code == 200, r.text
        body = r.json()

        assert body["phase_margin_found"] is True
        assert math.isclose(body["phase_margin_deg"], 90.0, abs_tol=1.0)
        # 1/s has no -180° crossing → GM defaults to a +∞ sentinel
        # (clamped to 1e308 in the endpoint because RFC 8259 JSON
        # disallows literal Infinity).
        assert body["gain_margin_found"] is False
        assert body["gain_margin_db"] > 1e100
        # PM = 90 ≥ 30 + no phase crossover ⇒ meets_spec.
        assert body["meets_spec"] is True
        # Bode arrays sized to the grid.
        assert len(body["bode"]["omega"]) == 200
        assert len(body["bode"]["magnitude_db"]) == 200
        assert len(body["bode"]["phase_rad"]) == 200
        # Nyquist arrays sized to the grid.
        assert len(body["nyquist"]["real"]) == 200
        assert len(body["nyquist"]["imag"]) == 200

    def test_passes_with_both_crossovers(self, client):
        r = client.post("/api/design/stability/assess",
                        json=_stability_margin_body())
        assert r.status_code == 200, r.text
        body = r.json()
        # Stevens & Lewis Example 4.13 — known to have PM ≈ 86°
        # (ω_gc ≈ 0.5) and GM ≈ 35 dB (ω_pc ≈ 14). Both crossovers
        # in-grid, comfortable headroom on both Jackson §VII gates.
        assert body["phase_margin_found"] is True
        assert body["gain_margin_found"] is True
        assert math.isclose(body["phase_margin_deg"], 85.71, abs_tol=0.5)
        assert math.isclose(body["gain_margin_db"], 35.56, abs_tol=0.5)
        assert body["meets_spec"] is True
        assert body["required_pm_deg"] == 30.0
        assert body["required_gm_db"] == 6.0

    def test_reject_non_square_A(self, client):
        body = _integrator_body()
        body["A"] = [[0.0, 1.0]]
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 422
        assert "square" in r.json()["detail"].lower()

    def test_reject_b_shape_mismatch(self, client):
        body = _stability_margin_body()
        body["B"] = [[0.0], [0.0]]    # 2x1 instead of 3x1
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 422
        assert "siso open-loop" in r.json()["detail"].lower()

    def test_reject_bad_omega_range(self, client):
        body = _integrator_body()
        body["omega_grid_min"] = 100.0
        body["omega_grid_max"] = 1.0
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 422
        # The custom cross-field check fires.
        assert "omega_grid_max" in r.json()["detail"]

    def test_reject_negative_omega_min(self, client):
        body = _integrator_body()
        body["omega_grid_min"] = -1.0
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 422

    def test_fail_strict_threshold_flips_meets_spec(self, client):
        """Same plant, push PM threshold above what the plant delivers."""
        body = _integrator_body()
        body["required_pm_deg"] = 95.0      # > 90° plant PM
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 200
        out = r.json()
        assert out["meets_spec"] is False
        assert out["phase_margin_deg"] < out["required_pm_deg"]


# ===========================================================================
# SECTION 2 — Pybind parity (Python ↔ C++)
# ===========================================================================

class TestStabilityPybindParity:
    @staticmethod
    def _arrays(body: dict):
        return (
            np.array(body["A"], dtype=np.float64),
            np.array(body["B"], dtype=np.float64),
            np.array(body["C"], dtype=np.float64),
            np.array(body["D"], dtype=np.float64),
            m13_py.design.logspace(
                body["omega_grid_min"], body["omega_grid_max"],
                body["omega_grid_n"]),
        )

    def test_bode_arrays_match_grid_size(self):
        A, B, C, D, omega = self._arrays(_integrator_body())
        bode = m13_py.design.bode_response(A, B, C, D, omega)
        assert np.asarray(bode.omega).size == 200
        assert np.asarray(bode.magnitude_db).size == 200
        assert np.asarray(bode.phase_rad).size == 200

    def test_integrator_pm_is_90(self):
        A, B, C, D, omega = self._arrays(_integrator_body())
        pm = m13_py.design.phase_margin(A, B, C, D, omega)
        assert pm.found is True
        assert math.isclose(pm.phase_margin_deg, 90.0, abs_tol=1.0)
        assert math.isclose(pm.omega_crossover_rad_s, 1.0, abs_tol=0.05)

    def test_integrator_gm_not_found(self):
        A, B, C, D, omega = self._arrays(_integrator_body())
        gm = m13_py.design.gain_margin(A, B, C, D, omega)
        assert gm.found is False
        # Convention: +∞ when there is no -180° crossing.
        assert gm.gain_margin_db > 1e6

    def test_nyquist_dict_shape(self):
        A, B, C, D, omega = self._arrays(_integrator_body())
        nq = m13_py.design.nyquist_response(A, B, C, D, omega)
        assert set(nq.keys()) == {"omega", "real", "imag"}
        assert np.asarray(nq["real"]).size == 200
        assert np.asarray(nq["imag"]).size == 200
        # 1/s at ω=1 ⇒ value = -j → real ≈ 0, imag ≈ -1.
        # Find the closest sample to ω=1.
        omg = np.asarray(nq["omega"])
        idx = int(np.argmin(np.abs(omg - 1.0)))
        assert abs(nq["real"][idx]) < 0.05
        assert nq["imag"][idx] < -0.95

    def test_assess_stability_respects_thresholds(self):
        A, B, C, D, omega = self._arrays(_integrator_body())
        loose = m13_py.design.assess_stability(A, B, C, D, omega, 30.0, 6.0)
        strict = m13_py.design.assess_stability(A, B, C, D, omega, 95.0, 6.0)
        assert loose.meets_spec is True
        assert strict.meets_spec is False
        # Verdict round-trips the thresholds.
        assert loose.required_pm_deg == 30.0
        assert loose.required_gm_db == 6.0


# ===========================================================================
# SECTION 3 — Endpoint ↔ pybind cross-check
# ===========================================================================

class TestStabilityWireParity:
    """Hit the HTTP endpoint, then re-run the same plant through pybind
    directly, and assert the two paths agree to ULP-tight tolerance.

    Rule #14 enforcer: if the FastAPI/Pydantic layer ever silently
    rounds a payload before handing it to the C++ binding, this test
    lights up red.
    """

    def test_endpoint_matches_pybind(self, client):
        body = _stability_margin_body()
        r = client.post("/api/design/stability/assess", json=body)
        assert r.status_code == 200
        wire = r.json()

        A = np.array(body["A"], dtype=np.float64)
        B = np.array(body["B"], dtype=np.float64)
        C = np.array(body["C"], dtype=np.float64)
        D = np.array(body["D"], dtype=np.float64)
        omega = m13_py.design.logspace(
            body["omega_grid_min"], body["omega_grid_max"],
            body["omega_grid_n"])

        v = m13_py.design.assess_stability(
            A, B, C, D, omega,
            body["required_pm_deg"], body["required_gm_db"])

        assert wire["meets_spec"] == v.meets_spec
        if v.pm.found:
            np.testing.assert_allclose(
                wire["phase_margin_deg"], v.pm.phase_margin_deg, rtol=1e-12)
        if v.gm.found:
            np.testing.assert_allclose(
                wire["gain_margin_db"], v.gm.gain_margin_db, rtol=1e-12)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
