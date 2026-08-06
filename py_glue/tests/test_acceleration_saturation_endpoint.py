"""J-R7.69 (Zarchan Ch.5) — wire-level: the covariance-analysis
acceleration-saturation margin endpoint.

Closes Ch.5 audit items #3 (no statistical acceleration-saturation / control-
authority analysis) + #5 (no covariance-analysis tool). The endpoint propagates
the single-lag homing-loop covariance (Ẋ=FX+(FX)ᵀ+Q, RK4) and returns σ_miss,
the σ_nL(t) demand profile, and P(saturate) vs the missile's available g.

Rule #19 anchor: reproduces Zarchan Ch.5 (σ_miss = 13.3 ft, peak demand ≈ 5×
the target maneuver, ≈32 % saturation at the 1-σ capability). Proven through the
live FastAPI TestClient (Rule #14 wire-level; Rule #29 essential #4).

@req SR-DSN-COV-001 SR-DSN-COV-002 SR-DSN-COV-003 Rule #14 Rule #19
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_reproduces_published_miss_baseline(client: TestClient) -> None:
    """Default request = Zarchan Ch.5 Listing 5.2 → σ_miss ≈ 13.3 ft, demand ≈ 5×."""
    r = client.post("/api/design/acceleration-saturation", json={"n_available_g": 15.0})
    assert r.status_code == 200, r.text
    b = r.json()
    assert abs(b["sigma_miss"] - 13.3) <= 1.33, b["sigma_miss"]  # ±10%
    # Peak commanded-accel σ is ~5× the target maneuver (Ch.5 insight).
    assert 4.0 <= b["demand_vs_target_ratio"] <= 7.0
    # Profiles cross the boundary (Rule #14) and are non-empty.
    assert len(b["time_s"]) == len(b["sigma_nl_g"]) > 10


def test_saturation_probability_rises_as_capability_drops(client: TestClient) -> None:
    """P(saturate) is monotone-decreasing in available g (more capability →
    less saturation risk)."""

    def p_sat(n_g: float) -> float:
        r = client.post(
            "/api/design/acceleration-saturation", json={"n_available_g": n_g}
        )
        assert r.status_code == 200, r.text
        return r.json()["p_saturate"]

    low, mid, high = p_sat(8.0), p_sat(18.0), p_sat(40.0)
    assert low > mid > high
    assert 0.0 <= high < 0.05  # generous capability → low risk
    assert low > 0.5  # under-capable missile → high saturation risk


def test_rejects_bad_params(client: TestClient) -> None:
    """Non-positive engagement params → 422 (Rule #13 fail-loud, not 500)."""
    r = client.post(
        "/api/design/acceleration-saturation",
        json={"tau_s": 0.0, "n_available_g": 15.0},
    )
    assert r.status_code == 422, r.text


def test_deterministic(client: TestClient) -> None:
    """Same request → identical result (Rule #20)."""
    body = {"n_available_g": 12.0}
    a = client.post("/api/design/acceleration-saturation", json=body).json()
    b = client.post("/api/design/acceleration-saturation", json=body).json()
    assert a == b


# ── Zarchan Ch.6 SYSTEM ORDER honesty (Risk #3) ────────────────────────────────
def test_system_order_surfaces_worst_case_evasive_miss(client: TestClient) -> None:
    """Risk #3 fix — the endpoint surfaces the realistic fifth-order worst-case
    evasive miss so the operator sees the honest Ch.6 number, not only the
    OPTIMISTIC single-lag σ_miss. Ch.6: single/zero-lag seriously under-estimates
    the maneuver-induced miss."""
    # Default Ch.5 baseline: N'=3, τ=1 s, 3-g target (96.6 ft/s²), g0=32.2 ft.
    r = client.post("/api/design/acceleration-saturation", json={"n_available_g": 15.0})
    assert r.status_code == 200, r.text
    b = r.json()
    so = b["system_order"]
    assert so["model"] == "fifth_order_binomial"
    assert so["nav_ratio_used"] == 3
    # Published optimal-evasive coefficient for N'=3 ≈ 82.8 (±3%).
    assert abs(so["optimal_evasive_coeff"] - 82.8) <= 0.03 * 82.8
    # Worst-case miss = C·T²·n_T = 82.8·1²·3 ≈ 248 ft (g0=32.2 ⇒ ft).
    assert so["worst_case_evasive_miss"] == pytest.approx(82.8 * 1.0 * 3.0, rel=0.05)
    # Ch.6 thesis: the single-lag σ_miss is a SERIOUS underestimate.
    assert so["single_lag_sigma_miss"] == pytest.approx(b["sigma_miss"])
    assert so["underestimate_factor"] > 3.0


def test_system_order_nav_ratio_used_tracks_and_clamps(client: TestClient) -> None:
    """N' is reported as used; outside the validated [3,5] band it clamps."""
    r4 = client.post(
        "/api/design/acceleration-saturation",
        json={"nav_ratio": 4.0, "n_available_g": 15.0},
    ).json()
    assert r4["system_order"]["nav_ratio_used"] == 4
    assert abs(r4["system_order"]["optimal_evasive_coeff"] - 97.8) <= 0.03 * 97.8
    # N'=9 → clamp to the validated upper bound 5 (don't extrapolate the curve).
    r9 = client.post(
        "/api/design/acceleration-saturation",
        json={"nav_ratio": 9.0, "n_available_g": 15.0},
    ).json()
    assert r9["system_order"]["nav_ratio_used"] == 5


def test_system_order_scales_to_si_units(client: TestClient) -> None:
    """SI request (g0=9.80665) → worst-case miss in METRES, unit-consistent with
    σ_miss (no ft/m mismatch from the ft-convention optimal-evasive coefficient)."""
    body = {
        "nav_ratio": 3.0,
        "tau_s": 1.0,
        "closing_velocity": 1219.2,  # 4000 ft/s in m/s
        "flight_time_s": 10.0,
        "target_accel": 29.42,       # 3 g in m/s²
        "g0": 9.80665,
        "n_available_g": 15.0,
    }
    r = client.post("/api/design/acceleration-saturation", json=body).json()
    so = r["system_order"]
    # 82.8·1²·3·(9.80665/32.2) ≈ 75.7 m (the ft value 248.4 × 0.3048).
    assert so["worst_case_evasive_miss"] == pytest.approx(82.8 * 3.0 * 0.3048, rel=0.06)
