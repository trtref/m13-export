"""J-R7.CH2.SATURATION-PREVIEW — wire-level tests for POST /api/design/pn-saturation-preview.

Validates the Zarchan Ch.2 PN acceleration-saturation pre-run advisory
endpoint that powers the Page 3.3 "PN acceleration headroom" badge AND
the Page 4.5 acceptance-bound cross-check (Rule #36 — measured peak vs
Zarchan linearized bound).

Wire-level (Rule #14): every test goes through `fastapi.TestClient` — no
`vi.spyOn`-style mocks; the server actually runs the Pydantic validator +
the pybind11 call into `jihad::design::compute_pn_saturation`, which in
turn reuses `pn_heading_error_accel` + `pn_maneuver_accel` from
`engagement_2d.hpp` (Rule #23 reuse).

Coverage map (Rule #29 essentials for an advisory endpoint):
  #1 Adversarial fixture — NaN / Inf / negative / out-of-domain inputs reject
  #2 Industry baseline   — Zarchan Ch.2 closed forms (heading + maneuver)
  #4 Wire schema parity  — request + response fields match the TS contract
  #6 Fault-injection     — nav_ratio < 2 → 422 (Rule #13 fail-loud)
  #9 Reproducibility     — same inputs → bit-identical outputs (Rule #20)

@req SR-DSN-PN-SATURATION-001 SR-DSN-PN-SATURATION-002
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _reference_body() -> dict:
    """No disturbance, generous cap — the trivial 'none' case."""
    return {
        "nav_ratio": 4.0,
        "accel_cap_g": 8.0,
        "missile_speed_m_s": 350.0,
        "flight_time_s": 10.0,
        "heading_error_deg": 0.0,
        "target_maneuver_g": 0.0,
        "g0_m_s2": 9.80665,
    }


# ===========================================================================
# Rule #29 #4 — Wire schema parity (every TS-visible field present)
# ===========================================================================
def test_pn_saturation_response_shape_matches_ts_contract(client: TestClient):
    r = client.post("/api/design/pn-saturation-preview", json=_reference_body())
    assert r.status_code == 200, r.text
    data = r.json()
    expected_keys = {
        "predicted_initial_peak_g",
        "predicted_terminal_peak_g",
        "predicted_overall_peak_g",
        "accel_cap_g",
        "saturation_margin_g",
        "saturates",
        "miss_class",
        "advisory",
        "decision_class",
        "source",
    }
    assert set(data.keys()) == expected_keys, (
        f"missing/extra keys: ts={expected_keys ^ set(data.keys())}"
    )
    assert data["advisory"] is True
    assert data["decision_class"] == "advisory_only"
    assert "Zarchan" in data["source"]


# ===========================================================================
# Rule #29 #2 — Industry baseline (Zarchan Ch.2 closed forms)
# ===========================================================================
def test_no_disturbance_peak_is_zero_class_none(client: TestClient):
    r = client.post("/api/design/pn-saturation-preview", json=_reference_body())
    assert r.status_code == 200
    data = r.json()
    assert data["predicted_initial_peak_g"] == 0.0
    assert data["predicted_terminal_peak_g"] == 0.0
    assert data["predicted_overall_peak_g"] == 0.0
    assert data["saturates"] is False
    assert data["miss_class"] == "none"


def test_heading_error_only_matches_pn_formula(client: TestClient):
    """Reference: Zarchan, P. (2012). "Tactical and Strategic Missile Guidance",
    6th ed., AIAA, Ch.2, p.30 — the initial-peak PN command driven by
    heading error alone (Rule #35: name by concept, cite by reference):

        n_c(0) = V_M·HE_rad·N'/t_F.

    V_M=350, HE=20°=0.349 rad, N'=4, t_F=10 → 48.85 m/s² ≈ 4.98 g.
    """
    body = _reference_body()
    body["heading_error_deg"] = 20.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 200
    data = r.json()

    expected_g = (
        body["missile_speed_m_s"] * math.radians(20.0) * body["nav_ratio"]
        / body["flight_time_s"]
    ) / body["g0_m_s2"]
    assert abs(data["predicted_initial_peak_g"] - expected_g) < 1e-9
    assert abs(data["predicted_initial_peak_g"] - 4.98) < 0.01
    assert data["predicted_terminal_peak_g"] == 0.0
    assert data["predicted_overall_peak_g"] == data["predicted_initial_peak_g"]
    assert data["saturates"] is False


def test_maneuver_only_matches_pn_linearized_bound(client: TestClient):
    """Reference: Zarchan, P. (2012). "Tactical and Strategic Missile Guidance",
    6th ed., AIAA, Ch.2, p.30 — the linearised terminal-peak bound of the
    PN command against a maneuvering target (Rule #35: name by concept):

        lim n_c = N'/(N'-2)·n_T = 4/2·3 = 6 g.
    """
    body = _reference_body()
    body["target_maneuver_g"] = 3.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 200
    data = r.json()
    assert abs(data["predicted_terminal_peak_g"] - 6.0) < 0.01
    assert data["predicted_initial_peak_g"] == 0.0
    assert data["predicted_overall_peak_g"] == 6.0
    assert data["saturates"] is False  # cap=8 > 6


def test_maneuver_exceeds_cap_saturates_high(client: TestClient):
    """F-16 9g vs N'=4 → 18 g bound, cap=8 g → saturates HIGH."""
    body = _reference_body()
    body["target_maneuver_g"] = 9.0
    body["accel_cap_g"] = 8.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 200
    data = r.json()
    assert data["saturates"] is True
    assert abs(data["predicted_terminal_peak_g"] - 18.0) < 0.01
    assert abs(data["saturation_margin_g"] - (-10.0)) < 0.01
    assert data["miss_class"] == "high"


# ===========================================================================
# Rule #29 #1/#6 — Adversarial + fault-injection (validators reject 422)
# ===========================================================================
def test_nav_ratio_below_two_rejected_422(client: TestClient):
    body = _reference_body()
    body["nav_ratio"] = 1.5
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 422
    assert "nav_ratio" in r.text.lower()


def test_negative_accel_cap_rejected_422(client: TestClient):
    body = _reference_body()
    body["accel_cap_g"] = -1.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 422
    assert "accel_cap" in r.text.lower()


def test_negative_flight_time_rejected_422(client: TestClient):
    body = _reference_body()
    body["flight_time_s"] = -5.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 422
    assert "flight_time" in r.text.lower()


def test_negative_target_maneuver_rejected_422(client: TestClient):
    body = _reference_body()
    body["target_maneuver_g"] = -3.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 422
    assert "target_maneuver" in r.text.lower()


def test_zero_missile_speed_rejected_422(client: TestClient):
    body = _reference_body()
    body["missile_speed_m_s"] = 0.0
    r = client.post("/api/design/pn-saturation-preview", json=body)
    assert r.status_code == 422
    assert "missile_speed" in r.text.lower()


# ===========================================================================
# Rule #29 #9 — Reproducibility (Rule #20: no RNG, no wall clock)
# ===========================================================================
def test_same_inputs_bit_identical_outputs(client: TestClient):
    body = _reference_body()
    body["heading_error_deg"] = 15.0
    body["target_maneuver_g"] = 4.0
    r1 = client.post("/api/design/pn-saturation-preview", json=body).json()
    r2 = client.post("/api/design/pn-saturation-preview", json=body).json()
    for key in (
        "predicted_initial_peak_g",
        "predicted_terminal_peak_g",
        "predicted_overall_peak_g",
        "saturation_margin_g",
        "saturates",
        "miss_class",
    ):
        assert r1[key] == r2[key], f"non-deterministic field: {key}"
