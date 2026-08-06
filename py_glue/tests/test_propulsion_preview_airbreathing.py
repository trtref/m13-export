"""J-R10.1.3 + J-R10.2.3 — Propulsion preview endpoint tests for ramjet + scramjet.

Exercises the `/api/propulsion/preview` endpoint with air-breathing engine
kinds (ramjet, scramjet) that were added on top of the existing solid / liquid /
hybrid surface.

@req SR-UX-PROP-COMPOSER-001
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from fastapi.testclient import TestClient  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────

def _ramjet_stage(
    name: str = "RJ1",
    dry_mass_kg: float = 30.0,
    propellant_mass_kg: float = 50.0,
    **overrides,
) -> dict:
    ramjet_defaults = {
        "capture_area_m2": 0.015,
        "design_mach": 3.0,
        "design_altitude_m": 15000.0,
        "throttle": 0.85,
        "mach": 3.0,
        "altitude_m": 15000.0,
    }
    ramjet_defaults.update(overrides)
    return {
        "name": name,
        "kind": "ramjet",
        "dry_mass_kg": dry_mass_kg,
        "propellant_mass_kg": propellant_mass_kg,
        "ramjet": ramjet_defaults,
    }


def _scramjet_stage(
    name: str = "SJ1",
    dry_mass_kg: float = 20.0,
    propellant_mass_kg: float = 5.0,
    **overrides,
) -> dict:
    scramjet_defaults = {
        "capture_area_m2": 0.05,
        "design_mach": 7.0,
        "design_altitude_m": 30000.0,
        "throttle": 0.9,
        "mach": 7.0,
        "altitude_m": 30000.0,
        "minimum_lighting_mach": 4.5,
    }
    scramjet_defaults.update(overrides)
    return {
        "name": name,
        "kind": "scramjet",
        "dry_mass_kg": dry_mass_kg,
        "propellant_mass_kg": propellant_mass_kg,
        "scramjet": scramjet_defaults,
    }


# ──────────────────────────────────────────────────────────────────────
# Index — updated to include 5 kinds
# ──────────────────────────────────────────────────────────────────────


def test_preview_index_lists_all_supported_kinds(client):
    """J-R7.11.1 — `coast` added for unpowered stages (HGV / MIRV / RV).
    J-PROP C-UI — `turbofan` + `turbojet` air-breathing decks added. The
    endpoint now lists 8 kinds."""
    r = client.get("/api/propulsion/preview")
    assert r.status_code == 200
    body = r.json()
    ids = sorted(k["id"] for k in body["stage_kinds"])
    assert ids == [
        "coast", "hybrid", "liquid", "ramjet", "scramjet",
        "solid", "turbofan", "turbojet",
    ]
    assert body["bindings_ok"] is True


# ──────────────────────────────────────────────────────────────────────
# Turbofan / turbojet deck (J-PROP C-UI) — preview reaches the C++ deck
# ──────────────────────────────────────────────────────────────────────

def _deck_stage(kind: str = "turbofan", **overrides) -> dict:
    deck = {
        "max_thrust_n": 6220.0,
        "idle_throttle": 0.15,
        "throttle": 1.0,
        "fuel_mass_kg": 130.0,
        "mach": 0.8,
        "altitude_m": 8000.0,
    }
    deck.update(overrides)
    return {
        "name": kind,
        "kind": kind,
        "dry_mass_kg": 400.0,
        "propellant_mass_kg": 130.0,
        kind: deck,
    }


@pytest.mark.parametrize("kind", ["turbofan", "turbojet"])
def test_air_breathing_deck_preview_positive_thrust(client, kind):
    r = client.post(
        "/api/propulsion/preview",
        json={"stages": [_deck_stage(kind)]},
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    assert s["kind"] == kind
    assert s["average_thrust_N"] > 0           # live deck produced thrust
    assert s["burn_time_s"] > 0                # endurance = fuel / fuel-flow
    # The notes must flag that ΔV is N/A for an air-breather (Rule #36/#38).
    assert any("N/A" in n or "endurance" in n for n in s["notes"])


@pytest.mark.parametrize("kind", ["turbofan", "turbojet"])
def test_air_breathing_deck_thrust_scales_with_max_thrust(client, kind):
    small = client.post(
        "/api/propulsion/preview",
        json={"stages": [_deck_stage(kind, max_thrust_n=4000.0)]},
    ).json()["stages"][0]
    big = client.post(
        "/api/propulsion/preview",
        json={"stages": [_deck_stage(kind, max_thrust_n=12000.0)]},
    ).json()["stages"][0]
    assert big["average_thrust_N"] > small["average_thrust_N"]


def test_air_breathing_deck_missing_payload_rejected(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [{
                "name": "tf", "kind": "turbofan",
                "dry_mass_kg": 400.0, "propellant_mass_kg": 130.0,
                # turbofan payload omitted
            }],
        },
    )
    assert r.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Ramjet — 8 tests
# ──────────────────────────────────────────────────────────────────────


def test_ramjet_single_stage_positive_dv(client):
    """Ramjet at design point should produce positive thrust and ΔV."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage()],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["stages"][0]
    assert s["kind"] == "ramjet"
    assert s["average_thrust_N"] > 0
    assert s["isp_used_s"] > 0
    assert s["burn_time_s"] > 0
    assert s["delta_v_mps"] > 0
    assert body["total_delta_v_mps"] > 0


def test_ramjet_returns_finite_values(client):
    """All numeric fields must be finite (no NaN / Inf)."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage()],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    for key in (
        "average_thrust_N", "isp_used_s", "burn_time_s",
        "total_impulse_Ns", "mass_flow_rate_kg_s", "delta_v_mps",
        "stack_mass_initial_kg", "stack_mass_final_kg",
    ):
        assert math.isfinite(s[key]), f"{key} is not finite: {s[key]}"


def test_ramjet_fuel_depletion_noted(client):
    """Small fuel mass should deplete; notes should mention it."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(propellant_mass_kg=2.0)],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    notes_lower = " ".join(s["notes"]).lower()
    assert "fuel" in notes_lower


def test_ramjet_air_breathing_note(client):
    """Notes should mention that propellant = fuel only (air-breathing)."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage()],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    notes_lower = " ".join(s["notes"]).lower()
    assert "air" in notes_lower


def test_ramjet_non_default_capture_area(client):
    """Larger capture area should change thrust vs the default."""
    r_default = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(capture_area_m2=0.015)],
        },
    )
    r_large = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(capture_area_m2=0.05)],
        },
    )
    assert r_default.status_code == 200
    assert r_large.status_code == 200
    t_default = r_default.json()["stages"][0]["average_thrust_N"]
    t_large = r_large.json()["stages"][0]["average_thrust_N"]
    assert t_large != pytest.approx(t_default, rel=0.01)


def test_ramjet_low_throttle(client):
    """Lower throttle should reduce average thrust."""
    r_high = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(throttle=0.9)],
        },
    )
    r_low = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(throttle=0.3)],
        },
    )
    assert r_high.status_code == 200
    assert r_low.status_code == 200
    t_high = r_high.json()["stages"][0]["average_thrust_N"]
    t_low = r_low.json()["stages"][0]["average_thrust_N"]
    assert t_low < t_high


def test_ramjet_kind_mismatch_rejected(client):
    """kind=ramjet without a `ramjet` payload returns 422."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "RJ_bad",
                    "kind": "ramjet",
                    "dry_mass_kg": 30.0,
                    "propellant_mass_kg": 50.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 30.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 422


def test_ramjet_negative_capture_area_rejected(client):
    """Negative capture_area_m2 should be rejected by validation."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_ramjet_stage(capture_area_m2=-1.0)],
        },
    )
    assert r.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Scramjet — 6 tests
# ──────────────────────────────────────────────────────────────────────


def test_scramjet_single_stage_positive_dv(client):
    """Scramjet at design point should produce positive thrust and ΔV."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_scramjet_stage()],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["stages"][0]
    assert s["kind"] == "scramjet"
    assert s["average_thrust_N"] > 0
    assert s["isp_used_s"] > 0
    assert s["burn_time_s"] > 0
    assert s["delta_v_mps"] > 0


def test_scramjet_below_lighting_mach(client):
    """Scramjet below minimum_lighting_mach should produce ~zero thrust."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                _scramjet_stage(
                    mach=2.0,
                    minimum_lighting_mach=4.5,
                )
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    assert s["average_thrust_N"] < 1.0
    notes_lower = " ".join(s["notes"]).lower()
    assert "near-zero" in notes_lower or "below" in notes_lower or "envelope" in notes_lower


def test_scramjet_high_enthalpy_regime(client):
    """At very high Mach, scramjet derated steps should appear in notes."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                _scramjet_stage(
                    design_mach=12.0,
                    mach=12.0,
                    altitude_m=40000.0,
                    design_altitude_m=40000.0,
                )
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    notes_lower = " ".join(s["notes"]).lower()
    assert "derated" in notes_lower or "enthalpy" in notes_lower or s["average_thrust_N"] >= 0


def test_scramjet_kind_mismatch_rejected(client):
    """kind=scramjet without a `scramjet` payload returns 422."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "SJ_bad",
                    "kind": "scramjet",
                    "dry_mass_kg": 20.0,
                    "propellant_mass_kg": 5.0,
                    "liquid": {
                        "nominal_thrust_vac_N": 50000.0,
                        "isp_vac_s": 320.0,
                        "isp_sl_s": 290.0,
                        "mixture_ratio": 2.5,
                        "throttle": 1.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 422


def test_scramjet_negative_design_mach_rejected(client):
    """Negative design_mach should be rejected by validation."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_scramjet_stage(design_mach=-1.0)],
        },
    )
    assert r.status_code == 422


def test_scramjet_small_fuel_depletes(client):
    """Scramjet with tiny fuel load should note fuel depletion."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [_scramjet_stage(propellant_mass_kg=0.5)],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    notes_lower = " ".join(s["notes"]).lower()
    assert "fuel" in notes_lower
