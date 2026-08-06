"""J-MARGINS-MIGRATE — Phase F.1 tests: vehicle acceleration saturation.

Covers (STABILITY_MARGINS_MIGRATION_PLAN.md §10.6 / §F.1):
  * `POST /api/design/vehicle-acceleration-saturation` derives
    n_available_g from the VEHICLE (aero tables + fin servo cap + mission
    g gate) — the request carries no hand-typed n_available (Rule #37);
  * authority composition honesty — n_available = min(aero, actuator,
    gate) and the binding constraint is named;
  * provenance labels on every derived engagement fallback (Rule #36);
  * determinism (Rule #20) — same request → bit-identical response;
  * input influence (Rule #99) — Mach and target maneuver change results;
  * fail-loud 422s (Rule #13) — unknown preset, bad mach, bad optionals.

NO absolute value assertions on g / σ_miss / P(saturate) — these are
vehicle physics, not test fixtures (Rule #36/#38).
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytest.importorskip("m13_py", reason="C++ bindings required for covariance")

from m13_py.server.design_tools import router  # noqa: E402

PRESET = "Qabthah1"


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _sat(client: TestClient, **overrides):
    body = {"preset_id": PRESET, "mach": 0.8}
    body.update(overrides)
    return client.post(
        "/api/design/vehicle-acceleration-saturation", json=body)


# ── shape + vehicle derivation ──────────────────────────────────────────────

def test_returns_vehicle_derived_authority(client):
    r = _sat(client)
    assert r.status_code == 200
    d = r.json()
    assert d["preset_id"] == PRESET
    auth = d["authority"]
    # composition honesty: n_available = min of the named candidates
    candidates = [auth["n_aero_g"], auth["n_actuator_g"]]
    if auth["mission_g_gate"] is not None:
        candidates.append(auth["mission_g_gate"])
    assert auth["n_available_g"] == pytest.approx(min(candidates))
    assert auth["binding_constraint"] in ("aero", "actuator", "mission_gate")
    assert auth["n_aero_g"] > 0
    assert auth["n_actuator_g"] >= 0
    assert auth["trim_deflection_deg"] >= 0
    assert auth["delta_max_source"] in ("catalog_fin_servo", "default_30deg")


def test_saturation_block_reuses_ch5_machinery(client):
    d = _sat(client).json()
    sat = d["saturation"]
    # same wire shape as /acceleration-saturation (Rule #23 reuse)
    for key in ("sigma_miss", "peak_sigma_nl_g", "n_available_g",
                "p_saturate", "time_s", "sigma_nl_g", "system_order"):
        assert key in sat
    assert 0.0 <= sat["p_saturate"] <= 1.0
    # the inner n_available IS the vehicle-derived one (no divergence)
    assert sat["n_available_g"] == pytest.approx(
        d["authority"]["n_available_g"])


def test_advisory_disclosure(client):
    d = _sat(client).json()
    assert d["advisory"] is True
    assert d["decision_class"] == "advisory_only"
    assert "Zarchan" in d["source"]


# ── provenance labels (Rule #36) ────────────────────────────────────────────

def test_defaults_carry_provenance_labels(client):
    d = _sat(client).json()
    der = d["derived"]
    assert der["n_available_g"]["source"] == "vehicle_authority"
    assert der["tau_s"]["source"] == "zarchan_ch5_baseline"
    assert der["closing_velocity_mps"]["source"] == "derived_from_mach"
    assert der["flight_time_s"]["source"] == "zarchan_ch5_baseline"


def test_explicit_engagement_fields_override_defaults(client):
    d = _sat(client, tau_s=0.5, closing_velocity_mps=600.0,
             flight_time_s=15.0).json()
    der = d["derived"]
    assert der["tau_s"] == {"value": 0.5, "source": "request"}
    assert der["closing_velocity_mps"]["source"] == "request"
    assert der["flight_time_s"]["source"] == "request"


# ── determinism (Rule #20) ──────────────────────────────────────────────────

def test_deterministic_bit_identical(client):
    a = _sat(client).json()
    b = _sat(client).json()
    assert a == b


# ── input influence (Rule #99) ──────────────────────────────────────────────

def test_mach_influences_authority(client):
    lo = _sat(client, mach=0.5).json()
    hi = _sat(client, mach=1.5).json()
    assert (lo["authority"]["n_available_g"]
            != hi["authority"]["n_available_g"])


def test_target_maneuver_influences_saturation(client):
    calm = _sat(client, target_maneuver_g=1.0).json()
    hot = _sat(client, target_maneuver_g=9.0).json()
    assert hot["saturation"]["p_saturate"] > calm["saturation"]["p_saturate"]
    # authority itself is target-independent
    assert (calm["authority"]["n_available_g"]
            == hot["authority"]["n_available_g"])


def test_altitude_influences_authority(client):
    lo = _sat(client, altitude_m=500.0).json()
    hi = _sat(client, altitude_m=10000.0).json()
    # q̄ falls with altitude → aero/actuator-limited authority falls too
    assert (lo["authority"]["q_bar_pa"] > hi["authority"]["q_bar_pa"])


# ── fail-loud 422s (Rule #13) ───────────────────────────────────────────────

def test_unknown_preset_422(client):
    r = _sat(client, preset_id="no-such-vehicle")
    assert r.status_code == 422


@pytest.mark.parametrize("bad", [
    {"mach": -1.0},
    {"mach": 0.0},
    {"tau_s": 0.0},
    {"closing_velocity_mps": -5.0},
    {"flight_time_s": 0.0},
    {"target_maneuver_g": -1.0},
])
def test_bad_inputs_422(client, bad):
    r = _sat(client, **bad)
    assert r.status_code == 422
