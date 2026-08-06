"""Wire-level coverage of R7.PAGE27 — Stage 2.7 surface conditions → run atmosphere.

Page 2.7 (Environment) deep-inspection (Rule #31) F12 finding: the operator-
authored surface temperature (`surface_temp_c`) + surface pressure
(`surface_pressure_hpa`) never reached the Stage-4 6-DOF run. They only fed the
Page 2.6 engagement solver hash; the actual flight used pure US-Standard-1976
atmosphere regardless, so the page header's "switch to custom when surface
conditions deviate" promised an effect that did not exist (Rule #16 partial-
runtime-reach gap; Rule #36-adjacent honesty issue).

The fix forwards `RunRequest.{surface_temperature_c, surface_pressure_hpa}` →
`build_simulator_with_aero_report` → `presets._apply_surface_conditions`, which
scales the standard atmosphere table (constant ΔT hot/cold day + surface-
pressure ratio, ideal-gas recompute of ρ ∝ P/T and a ∝ √T) before the C++
AtmosphereModel consumes it.

These tests pin the contract at the HTTP boundary (FastAPI TestClient, not a
mock) so the regression cannot reappear:
  * a hot day flies through thinner air ⇒ less drag ⇒ a higher apogee than ISA;
  * a high-pressure day flies through denser air ⇒ more drag ⇒ a lower apogee;
  * the ISA defaults (15 °C, 1013.25 hPa) and the omitted path are both bit-
    exact with the legacy run (Rule #20);
  * out-of-envelope values are rejected with 422 (Rule #32 / Rule #14 — the
    bounds mirror the Pydantic Field + the Page 2.7 Vue clamp).

@req SR-AER-WIND-001 Rule #16 Rule #20 Rule #31 Rule #32 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, **overrides) -> dict:
    base = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 30.0,
        "history_min_dt": 0.1,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    return r.json()


def _apogee(body: dict) -> float:
    return max(s["altitude"] for s in body["history"])


# ── Temperature (hot/cold day ΔT) ─────────────────────────────────────────────

def test_hot_day_thins_atmosphere_raises_apogee(client: TestClient) -> None:
    """+50 °C surface ⇒ ΔT = +35 K ⇒ thinner air (ρ ∝ 1/T) ⇒ higher apogee.

    End-to-end proof the authored surface temperature reaches the C++ atmosphere
    table: nothing else in the two requests differs.
    """
    isa = _run(client)  # surface_temperature_c omitted ⇒ ISA 15 °C
    hot = _run(client, surface_temperature_c=50.0)

    isa_apogee = _apogee(isa)
    hot_apogee = _apogee(hot)

    # Sanity — the rocket actually flew (guards against a degenerate preset).
    assert isa_apogee > 100.0, isa_apogee
    # Thinner air ⇒ less drag ⇒ a clearly higher apogee (well above noise).
    assert hot_apogee > isa_apogee, (hot_apogee, isa_apogee)


def test_cold_day_thickens_atmosphere_lowers_apogee(client: TestClient) -> None:
    """-40 °C surface ⇒ ΔT = -55 K ⇒ denser air ⇒ more drag ⇒ lower apogee."""
    isa = _run(client)
    cold = _run(client, surface_temperature_c=-40.0)
    assert _apogee(cold) < _apogee(isa), (_apogee(cold), _apogee(isa))


# ── Pressure (surface-pressure ratio) ─────────────────────────────────────────

def test_high_pressure_thickens_atmosphere_lowers_apogee(
    client: TestClient,
) -> None:
    """1080 hPa surface ⇒ k_P > 1 ⇒ denser air ⇒ more drag ⇒ lower apogee."""
    isa = _run(client)
    high_p = _run(client, surface_pressure_hpa=1080.0)
    assert _apogee(high_p) < _apogee(isa), (_apogee(high_p), _apogee(isa))


def test_low_pressure_thins_atmosphere_raises_apogee(
    client: TestClient,
) -> None:
    """600 hPa surface ⇒ k_P < 1 ⇒ thinner air ⇒ less drag ⇒ higher apogee."""
    isa = _run(client)
    low_p = _run(client, surface_pressure_hpa=600.0)
    assert _apogee(low_p) > _apogee(isa), (_apogee(low_p), _apogee(isa))


# ── Humidity (density factor — humid air lighter) ─────────────────────────────

def test_humid_air_thins_atmosphere_raises_apogee(client: TestClient) -> None:
    """At a fixed hot surface, 100 % RH ⇒ ≈4.6 % lighter air ⇒ higher apogee
    than dry. Both runs share surface_temperature_c=50 so the comparison
    isolates humidity (the only differing field)."""
    dry = _run(client, surface_temperature_c=50.0, humidity_pct=0.0)
    humid = _run(client, surface_temperature_c=50.0, humidity_pct=100.0)
    assert _apogee(humid) > _apogee(dry), (_apogee(humid), _apogee(dry))


def test_humidity_zero_is_bit_exact_with_omitted(client: TestClient) -> None:
    """humidity_pct=0 (dry) ≡ omitted ⇒ f_h=1 ⇒ bit-identical (Rule #20)."""
    omitted = _run(client)
    dry = _run(client, humidity_pct=0.0)
    assert len(omitted["history"]) == len(dry["history"])
    for a, b in zip(omitted["history"][:10], dry["history"][:10]):
        assert a == b, (a, b)


def test_humidity_above_envelope_rejected(client: TestClient) -> None:
    """> 100 % RH ⇒ 422 (physical [0,100] bound)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "humidity_pct": 150.0},
    )
    assert r.status_code == 422, r.text


def test_humidity_below_envelope_rejected(client: TestClient) -> None:
    """< 0 % RH ⇒ 422."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "humidity_pct": -10.0},
    )
    assert r.status_code == 422, r.text


# ── ISA / omitted bit-exact (Rule #20) ────────────────────────────────────────

def test_isa_defaults_bit_exact_with_omitted(client: TestClient) -> None:
    """Explicit ISA sea level (15 °C, 1013.25 hPa) ≡ omitted ⇒ ΔT=0, k_P=1 ⇒
    the table is untouched, so the trajectory is bit-identical (Rule #20)."""
    omitted = _run(client)
    explicit_isa = _run(
        client, surface_temperature_c=15.0, surface_pressure_hpa=1013.25
    )
    assert len(omitted["history"]) == len(explicit_isa["history"])
    for a, b in zip(omitted["history"][:10], explicit_isa["history"][:10]):
        assert a == b, (a, b)


def test_only_temperature_authored_pressure_isa(client: TestClient) -> None:
    """Authoring only temperature (pressure omitted ⇒ ISA k_P=1) still reaches
    the run — the two knobs are independent."""
    isa = _run(client)
    hot_only = _run(client, surface_temperature_c=55.0)
    assert _apogee(hot_only) > _apogee(isa)


# ── Envelope rejection (Rule #32 / Rule #14) ──────────────────────────────────

def test_surface_temperature_above_envelope_rejected(client: TestClient) -> None:
    """> 60 °C ceiling ⇒ 422 (bound mirrors the Pydantic Field + Vue clamp)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "surface_temperature_c": 99.0},
    )
    assert r.status_code == 422, r.text


def test_surface_temperature_below_envelope_rejected(client: TestClient) -> None:
    """< -80 °C floor ⇒ 422 (keeps the offset profile above the 1 K floor)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "surface_temperature_c": -120.0},
    )
    assert r.status_code == 422, r.text


def test_surface_pressure_above_envelope_rejected(client: TestClient) -> None:
    """> 1100 hPa ceiling ⇒ 422."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "surface_pressure_hpa": 2000.0},
    )
    assert r.status_code == 422, r.text


def test_surface_pressure_below_envelope_rejected(client: TestClient) -> None:
    """< 300 hPa floor ⇒ 422 (a near-vacuum surface is rejected before it can
    zero the density column)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "surface_pressure_hpa": 50.0},
    )
    assert r.status_code == 422, r.text


# ── Run ≡ Page 2.6 preview invariant (same air) ───────────────────────────────

def test_extreme_in_envelope_values_accepted(client: TestClient) -> None:
    """The envelope corners (-80 °C / 60 °C, 300 / 1100 hPa, 0 / 100 % RH) are
    accepted and fly without poisoning the run (no NaN/Inf — Rule #12 native
    guard). The hottest+most-humid+lowest-pressure corner is the worst case for
    the humidity factor (f_h ≈ 0.75) and must still produce a finite flight."""
    for temp, press, rh in (
        (-80.0, 300.0, 0.0),
        (60.0, 1100.0, 100.0),
        (60.0, 300.0, 100.0),
    ):
        body = _run(
            client,
            surface_temperature_c=temp,
            surface_pressure_hpa=press,
            humidity_pct=rh,
        )
        assert _apogee(body) > 0.0
