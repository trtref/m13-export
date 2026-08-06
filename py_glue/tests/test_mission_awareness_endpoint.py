#!/usr/bin/env python3
"""R5.14 — Tests for the Mission Awareness Cockpit backend.

Covers each rule (R-001 .. R-006) plus the ballistic-with-drag impact
predictor. Each rule has at least one positive (fires) and one negative
(silent) test so regressions are pinned per-rule.

@req SR-AWARE-001 @req SR-AWARE-002 @req SR-AWARE-003 @req SR-AWARE-004
@req SR-AWARE-005
"""
from __future__ import annotations

import base64
import math
import os
import sys
from pathlib import Path
from typing import Dict

import pytest

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import auth, create_app, mission_awareness as ma  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    auth._USERS["engineer"] = auth._hash("engineer")  # noqa: SLF001
    auth._USERS["fd"]       = auth._hash("fd")        # noqa: SLF001
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]       = ["flight_director", "approver", "engineer", "viewer"]
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> Dict[str, str]:
    r = client.post("/api/auth/login",
                    json={"username": "fd", "password": "fd"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _baseline_state(**overrides) -> dict:
    """Return a kwargs-friendly clone of a nominal state snapshot."""
    base = {
        "pos_ned_m":     {"x": 0.0, "y": 0.0, "z": -10000.0},  # 10 km up
        "vel_ned_mps":   {"x": 200.0, "y": 0.0, "z": -50.0},
        "altitude_m":    10000.0,
        "mach":          1.5,
        "speed_mps":     500.0,
        "accel_body_g":  3.0,
        "mass_kg":       50.0,
        "fuel_remaining_pct": 60.0,
    }
    base.update(overrides)
    return base


def _baseline_context(**overrides) -> dict:
    state = overrides.pop("state", None) or _baseline_state()
    base = {
        "state": state,
        "envelope": {},
        "flight_phase": "boost",
        "fdir_active_faults": [],
        "geofence_breach_predicted": False,
        "backup_controller_available": False,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Recommendations engine — positive cases
# ---------------------------------------------------------------------------

class TestRulePositiveCases:
    def test_altitude_envelope_breach(self, client: TestClient) -> None:
        h = _login(client)
        state = _baseline_state(altitude_m=99_000.0)
        ctx = _baseline_context(state=state)
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        recs = r.json()["recommendations"]
        ids = [rec["rule_id"] for rec in recs]
        assert "R-001" in ids
        # Critical recs sorted before warnings/info.
        assert recs[0]["severity"] == "critical"
        assert recs[0]["action"] == "record_violation"

    def test_mach_envelope_breach(self, client: TestClient) -> None:
        h = _login(client)
        state = _baseline_state(mach=10.0)
        ctx = _baseline_context(state=state)
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-002" in ids

    def test_low_fuel_during_boost(self, client: TestClient) -> None:
        h = _login(client)
        state = _baseline_state(fuel_remaining_pct=5.0)
        ctx = _baseline_context(state=state, flight_phase="boost")
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-003" in ids

    def test_controller_fault_with_backup(self, client: TestClient) -> None:
        h = _login(client)
        ctx = _baseline_context(
            fdir_active_faults=["GNC_PRIMARY_DIVERGED"],
            backup_controller_available=True,
        )
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-004" in ids

    def test_geofence_breach_predicted(self, client: TestClient) -> None:
        h = _login(client)
        ctx = _baseline_context(geofence_breach_predicted=True)
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        recs = r.json()["recommendations"]
        ids = [rec["rule_id"] for rec in recs]
        assert "R-005" in ids
        # Critical → record the qualification violation.
        match = [rec for rec in recs if rec["rule_id"] == "R-005"][0]
        assert match["severity"] == "critical"
        assert match["action"] == "record_violation"

    def test_high_g_load(self, client: TestClient) -> None:
        h = _login(client)
        state = _baseline_state(accel_body_g=15.0)
        ctx = _baseline_context(state=state)
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-006" in ids


# ---------------------------------------------------------------------------
# Recommendations engine — negative (silent) cases
# ---------------------------------------------------------------------------

class TestRuleNegativeCases:
    def test_nominal_context_returns_empty(self, client: TestClient) -> None:
        h = _login(client)
        ctx = _baseline_context()
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        assert r.json()["recommendations"] == []

    def test_low_fuel_outside_boost_silent(self, client: TestClient) -> None:
        # Low fuel during coast/descent is normal — no R-003.
        h = _login(client)
        state = _baseline_state(fuel_remaining_pct=3.0)
        ctx = _baseline_context(state=state, flight_phase="coast")
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-003" not in ids

    def test_controller_fault_without_backup_silent(
        self, client: TestClient
    ) -> None:
        # No suggestion to swap if there's no backup to swap to.
        h = _login(client)
        ctx = _baseline_context(
            fdir_active_faults=["GNC_PRIMARY_DIVERGED"],
            backup_controller_available=False,
        )
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        ids = [rec["rule_id"] for rec in r.json()["recommendations"]]
        assert "R-004" not in ids


# ---------------------------------------------------------------------------
# Multi-rule ordering
# ---------------------------------------------------------------------------

class TestOrdering:
    def test_critical_first_then_warning_then_info(
        self, client: TestClient
    ) -> None:
        # Trigger one of each severity simultaneously.
        h = _login(client)
        state = _baseline_state(
            altitude_m=99_000.0,    # critical R-001
            accel_body_g=15.0,      # warning R-006
            fuel_remaining_pct=5.0,  # warning R-003
        )
        ctx = _baseline_context(
            state=state,
            fdir_active_faults=["GNC_PRIMARY_DIVERGED"],  # info R-004
            backup_controller_available=True,
        )
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        recs = r.json()["recommendations"]
        sevs = [rec["severity"] for rec in recs]
        assert sevs[0] == "critical"
        assert "warning" in sevs
        assert "info" in sevs
        # And severity is monotonically non-decreasing in rank order.
        rank = {"critical": 0, "warning": 1, "info": 2}
        assert sevs == sorted(sevs, key=lambda s: rank[s])


# ---------------------------------------------------------------------------
# Impact predictor
# ---------------------------------------------------------------------------

class TestImpactPredictor:
    def _request(self, **overrides) -> dict:
        body = {
            "state": _baseline_state(),
            "drag_coeff": 0.0,           # vacuum case for clean math first
            "ref_area_m2": 0.05,
            "air_density_kgpm3": 1.225,
            "gravity_mps2": 9.80665,
            "max_horizon_s": 200.0,
            "dt_s": 0.05,
        }
        body.update(overrides)
        return body

    def test_vacuum_ballistic_converges(self, client: TestClient) -> None:
        # Vacuum drop from 10 km with horizontal velocity → predictable range.
        h = _login(client)
        body = self._request()
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        assert out["converged"] is True
        # vy=0, ax=0 → impact_y == 0.
        assert out["predicted_impact_pos_ned_m"]["y"] == pytest.approx(0.0)
        # Time to fall ~10 km from rest (initial vz = -50 down) under g.
        # Solve: 0 = z0 + vz0*t + 0.5*g*t^2 with z0=-10000, vz0=-50 (NED up=neg).
        # In NED, vz<0 means upward — so the projectile climbs first, then falls.
        # We just check the predictor returns a positive ETA in a sane range.
        assert 30.0 < out["time_to_impact_s"] < 200.0
        # Horizontal range should be vx * time.
        expected_range = 200.0 * out["time_to_impact_s"]
        assert out["horizontal_range_m"] == pytest.approx(
            expected_range, rel=0.05
        )

    def test_drag_reduces_range(self, client: TestClient) -> None:
        h = _login(client)
        # Run vacuum first.
        vac = client.post("/api/awareness/impact",
                          json=self._request(drag_coeff=0.0), headers=h).json()
        # And with significant drag.
        drag = client.post("/api/awareness/impact",
                           json=self._request(drag_coeff=0.8), headers=h).json()
        assert drag["horizontal_range_m"] < vac["horizontal_range_m"]

    def test_miss_distance_to_target(self, client: TestClient) -> None:
        h = _login(client)
        body = self._request()
        # Place target right where vacuum trajectory should land approximately.
        # We just check miss_distance is computed (non-null).
        body["target_pos_ned_m"] = {"x": 50_000.0, "y": 0.0, "z": 0.0}
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        assert out["miss_distance_m"] is not None
        assert out["miss_distance_m"] >= 0.0

    def test_horizon_truncation_marks_unconverged(
        self, client: TestClient
    ) -> None:
        # Tiny horizon — projectile can't reach ground in 0.5s.
        h = _login(client)
        body = self._request(max_horizon_s=0.5)
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        assert out["converged"] is False
        # Time-to-impact equals the truncated horizon.
        assert out["time_to_impact_s"] == pytest.approx(0.5, abs=0.06)


# ---------------------------------------------------------------------------
# Impact predictor — R5.14.6 Monte-Carlo dispersion (sigma1 / sigma3 ellipses)
# ---------------------------------------------------------------------------

class TestImpactDispersion:
    """Cover the opt-in MC dispersion mode added in R5.14.6.

    Invariants this class pins:

      * dispersion is opt-in — ``sigma1_ellipse == sigma3_ellipse == None``
        when ``dispersion.enabled == false`` (default).
      * same seed + same context → same ellipse (RNG determinism).
      * ``sigma3`` semi-axes are exactly 3× ``sigma1`` semi-axes
        (k-σ scaling, not a fresh covariance recomputation).
      * with zero sigmas the ellipse collapses to ~0 area.
      * shape sanity: ``semi_major >= semi_minor >= 0``, rotation finite.
    """

    def _disp_request(self, **overrides) -> dict:
        body = {
            "state":             _baseline_state(),
            "drag_coeff":        0.3,
            "ref_area_m2":       0.05,
            "air_density_kgpm3": 1.225,
            "gravity_mps2":      9.80665,
            "max_horizon_s":     200.0,
            "dt_s":              0.05,
            "dispersion": {
                "enabled":              True,
                "n_samples":            32,
                "seed":                 42,
                "wind_sigma_mps":       3.0,
                "drag_coeff_sigma_pct": 10.0,
                "mass_sigma_pct":       3.0,
            },
        }
        body.update(overrides)
        return body

    def test_dispersion_disabled_returns_null_ellipses(
        self, client: TestClient,
    ) -> None:
        # Default request (no dispersion block) → ellipse fields null.
        h = _login(client)
        body = self._disp_request()
        body["dispersion"]["enabled"] = False
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        assert out["sigma1_ellipse"] is None
        assert out["sigma3_ellipse"] is None
        assert out["dispersion_samples"] == 0

    def test_dispersion_enabled_populates_both_ellipses(
        self, client: TestClient,
    ) -> None:
        h = _login(client)
        body = self._disp_request()
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        assert out["sigma1_ellipse"] is not None
        assert out["sigma3_ellipse"] is not None
        assert out["dispersion_samples"] > 0
        for key in ("sigma1_ellipse", "sigma3_ellipse"):
            ell = out[key]
            assert "center_north_m" in ell
            assert "center_east_m" in ell
            assert "semi_major_m" in ell
            assert "semi_minor_m" in ell
            assert "rotation_rad" in ell

    def test_dispersion_deterministic_for_same_seed(
        self, client: TestClient,
    ) -> None:
        # Two POSTs with identical body must return identical ellipses.
        h = _login(client)
        body = self._disp_request()
        a = client.post("/api/awareness/impact", json=body, headers=h).json()
        b = client.post("/api/awareness/impact", json=body, headers=h).json()
        assert a["sigma1_ellipse"] == b["sigma1_ellipse"]
        assert a["sigma3_ellipse"] == b["sigma3_ellipse"]
        # The nominal pointwise prediction must also be identical.
        assert (a["predicted_impact_pos_ned_m"]
                == b["predicted_impact_pos_ned_m"])

    def test_dispersion_different_seeds_give_different_ellipses(
        self, client: TestClient,
    ) -> None:
        h = _login(client)
        a = client.post(
            "/api/awareness/impact",
            json=self._disp_request(),
            headers=h,
        ).json()
        body_b = self._disp_request()
        body_b["dispersion"]["seed"] = 13
        b = client.post("/api/awareness/impact", json=body_b, headers=h).json()
        # Different seed → covariance landed differently.
        assert a["sigma1_ellipse"] != b["sigma1_ellipse"]

    def test_sigma3_is_three_times_sigma1(
        self, client: TestClient,
    ) -> None:
        # Both ellipses are computed from the *same* covariance, so the
        # k-σ scaling must be exact (sigma3 = 3 × sigma1 on each axis).
        h = _login(client)
        r = client.post(
            "/api/awareness/impact",
            json=self._disp_request(),
            headers=h,
        )
        out = r.json()
        e1 = out["sigma1_ellipse"]
        e3 = out["sigma3_ellipse"]
        assert e3["semi_major_m"] == pytest.approx(3.0 * e1["semi_major_m"])
        assert e3["semi_minor_m"] == pytest.approx(3.0 * e1["semi_minor_m"])
        # Rotation + centre stay the same — same covariance, same eigenvectors.
        assert e3["rotation_rad"] == pytest.approx(e1["rotation_rad"])
        assert e3["center_north_m"] == pytest.approx(e1["center_north_m"])
        assert e3["center_east_m"] == pytest.approx(e1["center_east_m"])

    def test_zero_sigma_collapses_ellipse(self, client: TestClient) -> None:
        # No perturbations → every MC sample is identical → ellipse ≈ 0.
        h = _login(client)
        body = self._disp_request()
        body["dispersion"]["wind_sigma_mps"]       = 0.0
        body["dispersion"]["drag_coeff_sigma_pct"] = 0.0
        body["dispersion"]["mass_sigma_pct"]       = 0.0
        r = client.post("/api/awareness/impact", json=body, headers=h)
        out = r.json()
        e1 = out["sigma1_ellipse"]
        assert e1 is not None
        # Degenerate (point) ellipse — both semi-axes vanish.
        assert e1["semi_major_m"] == pytest.approx(0.0, abs=1e-6)
        assert e1["semi_minor_m"] == pytest.approx(0.0, abs=1e-6)

    def test_ellipse_shape_invariants(self, client: TestClient) -> None:
        h = _login(client)
        r = client.post(
            "/api/awareness/impact",
            json=self._disp_request(),
            headers=h,
        )
        out = r.json()
        e1 = out["sigma1_ellipse"]
        # semi_major >= semi_minor >= 0 and rotation in (-π, π].
        assert e1["semi_major_m"] >= e1["semi_minor_m"] >= 0.0
        assert -math.pi <= e1["rotation_rad"] <= math.pi

    def test_dispersion_does_not_perturb_nominal(
        self, client: TestClient,
    ) -> None:
        # Enabling dispersion must NOT change the nominal pointwise impact
        # (the nominal pass runs independently with zero wind).
        h = _login(client)
        body_off = self._disp_request()
        body_off["dispersion"]["enabled"] = False
        body_on  = self._disp_request()
        a = client.post("/api/awareness/impact", json=body_off, headers=h).json()
        b = client.post("/api/awareness/impact", json=body_on,  headers=h).json()
        assert a["predicted_impact_pos_ned_m"] == b["predicted_impact_pos_ned_m"]
        assert a["time_to_impact_s"]          == b["time_to_impact_s"]
        assert a["horizontal_range_m"]        == b["horizontal_range_m"]

    def test_sample_count_lower_bound(self, client: TestClient) -> None:
        # ``n_samples`` ge=4 invariant from Pydantic.
        h = _login(client)
        body = self._disp_request()
        body["dispersion"]["n_samples"] = 2
        r = client.post("/api/awareness/impact", json=body, headers=h)
        assert r.status_code == 422

    def test_sample_count_upper_bound(self, client: TestClient) -> None:
        h = _login(client)
        body = self._disp_request()
        body["dispersion"]["n_samples"] = 1000
        r = client.post("/api/awareness/impact", json=body, headers=h)
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# RBAC + bad request smoke
# ---------------------------------------------------------------------------

class TestAccessControl:
    def test_unauthenticated_recommend_returns_401(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/awareness/recommend", json=_baseline_context())
        assert r.status_code == 401

    def test_invalid_state_returns_422(self, client: TestClient) -> None:
        h = _login(client)
        ctx = _baseline_context()
        ctx["state"]["mass_kg"] = -1.0  # negative mass blocked by Pydantic
        r = client.post("/api/awareness/recommend", json=ctx, headers=h)
        assert r.status_code == 422
