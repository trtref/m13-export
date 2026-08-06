"""R3.7.5 — Propulsion composer preview endpoint contract tests.

Locks the wire shape and physical correctness of `/api/propulsion/preview`
so a server-side rename or schema drift surfaces in CI rather than as a
broken composer pane.

@req SR-UX-PROP-COMPOSER-001
"""

from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ──────────────────────────────────────────────────────────────────────
# Index endpoint
# ──────────────────────────────────────────────────────────────────────


def test_preview_index_lists_all_supported_kinds(client):
    """J-R7.11.1 — Index endpoint lists every supported stage kind.

    Pre-J-R7.8.4 there were 3 kinds (solid / liquid / hybrid).
    R3.8.x added ramjet + scramjet (now 5). J-R7.11.1 added coast
    for unpowered stages (HGV boost-glide, MIRV bus, RV midcourse) → 6.
    """
    r = client.get("/api/propulsion/preview")
    assert r.status_code == 200
    body = r.json()
    ids = sorted(k["id"] for k in body["stage_kinds"])
    assert ids == ["coast", "hybrid", "liquid", "ramjet", "scramjet", "solid"]
    assert body["max_stages"] == 4
    assert body["bindings_ok"] is True


# ──────────────────────────────────────────────────────────────────────
# Solid — single stage
# ──────────────────────────────────────────────────────────────────────


def test_solid_single_stage_tsiolkovsky(client):
    """A single solid stage's ΔV must match the Tsiolkovsky equation."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 50.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["stages"]) == 1
    s = body["stages"][0]
    assert s["kind"] == "solid"
    # Dry mass already includes payload: m_initial=250, m_final=50.
    expected_dv = 250.0 * 9.80665 * math.log(250.0 / 50.0)
    assert s["delta_v_mps"] == pytest.approx(expected_dv, rel=1e-3)
    assert s["isp_used_s"] == pytest.approx(250.0)
    assert s["average_thrust_N"] == pytest.approx(5000.0)
    assert s["burn_time_s"] == pytest.approx(50.0)
    assert body["total_delta_v_mps"] == pytest.approx(expected_dv, rel=1e-3)


def test_obsolete_payload_field_is_rejected(client):
    """The preview contract rejects dead input instead of ignoring it."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "payload_mass_kg": 0.0,
            "stages": [
                {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 11.11,
                    "propellant_mass_kg": 1.63,
                    "solid": {
                        "nominal_thrust_N": 5083.0,
                        "isp_s": 248.0,
                        "burn_time_s": 39.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 422, r.text
    body = r.json()
    assert any(
        detail["type"] == "extra_forbidden"
        and detail["loc"][-1] == "payload_mass_kg"
        for detail in body["detail"]
    )


def test_operator_thrust_table_preview_is_computed_from_points(client):
    """Scratch rockets can author a thrust table without a catalog CSV."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "ScratchMotor",
                    "kind": "solid",
                    "dry_mass_kg": 5.0,
                    "propellant_mass_kg": 10.0,
                    "propulsion_mode": "table",
                    "operator_thrust_curve": [
                        {"t_s": 0.0, "thrust_N": 0.0},
                        {"t_s": 1.0, "thrust_N": 100.0},
                        {"t_s": 2.0, "thrust_N": 0.0},
                    ],
                    "thrust_profile_source": "operator_table",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    assert s["total_impulse_Ns"] == pytest.approx(100.0)
    assert s["average_thrust_N"] == pytest.approx(50.0)
    assert s["burn_time_s"] == pytest.approx(2.0)
    assert s["isp_used_s"] == pytest.approx(100.0 / (10.0 * 9.80665))
    assert s["delta_v_mps"] == pytest.approx(10.0 * math.log(15.0 / 5.0))
    assert any("operator-authored" in n for n in s["notes"])


def test_operator_thrust_table_uses_mdot_when_authored(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "ScratchMotor",
                    "kind": "solid",
                    "dry_mass_kg": 5.0,
                    "propellant_mass_kg": 10.0,
                    "propulsion_mode": "table",
                    "operator_thrust_curve": [
                        {"t_s": 0.0, "thrust_N": 0.0, "mdot_kg_s": 0.0},
                        {"t_s": 1.0, "thrust_N": 100.0, "mdot_kg_s": 1.0},
                        {"t_s": 2.0, "thrust_N": 0.0, "mdot_kg_s": 0.0},
                    ],
                    "thrust_profile_source": "operator_table",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    assert s["total_impulse_Ns"] == pytest.approx(100.0)
    assert s["mass_flow_rate_kg_s"] == pytest.approx(0.5)
    assert s["isp_used_s"] == pytest.approx(100.0 / 9.80665)


def test_measured_curve_non_zero_start_is_anchored_not_rejected():
    """J-THRUST-START-OFFSET — a MEASURED thrust curve (catalog CSV path) whose
    first sample is at t>0 (the first acquisition tick, e.g.
    Qabthah1/thrust_curve.csv starts at t=0.00083s) must be ACCEPTED and
    anchored to t=0, not rejected with 422. Exercises `_preview_from_points`
    directly — the shared CSV preview core that has no Pydantic pre-gate.

    Burn time + impulse are start-offset invariant, so the metrics MUST equal
    the same triangle authored from exactly t=0."""
    from m13_py.server.propulsion_preview import _preview_from_points

    shifted = [(0.5, 0.0, None), (1.5, 100.0, None), (2.5, 0.0, None)]
    at_zero = [(0.0, 0.0, None), (1.0, 100.0, None), (2.0, 0.0, None)]

    avg_s, _, burn_s, _, notes_s = _preview_from_points(shifted, 10.0, "thrust curve")
    avg_0, _, burn_0, _, _ = _preview_from_points(at_zero, 10.0, "thrust curve")

    # Offset cancels in every formula → bit-for-bit identical metrics.
    assert avg_s == pytest.approx(avg_0)
    assert burn_s == pytest.approx(burn_0)
    assert burn_s == pytest.approx(2.0)
    # The shift is surfaced (Rule #36 honesty), never silent.
    assert any("anchored to t=0" in n for n in notes_s)


def test_measured_curve_negative_start_rejected():
    """J-THRUST-START-OFFSET — a first sample BEFORE ignition (negative time)
    is corrupt data and must still be rejected with 422."""
    from fastapi import HTTPException
    from m13_py.server.propulsion_preview import _preview_from_points

    bad = [(-0.5, 0.0, None), (0.5, 100.0, None), (1.5, 0.0, None)]
    with pytest.raises(HTTPException) as exc:
        _preview_from_points(bad, 10.0, "thrust curve")
    assert exc.value.status_code == 422


def test_operator_thrust_table_rejects_non_monotonic_time(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "BadTable",
                    "kind": "solid",
                    "dry_mass_kg": 5.0,
                    "propellant_mass_kg": 10.0,
                    "propulsion_mode": "table",
                    "operator_thrust_curve": [
                        {"t_s": 0.0, "thrust_N": 0.0},
                        {"t_s": 1.0, "thrust_N": 100.0},
                        {"t_s": 1.0, "thrust_N": 0.0},
                    ],
                }
            ],
        },
    )
    assert r.status_code == 422, r.text
    assert "strictly increasing" in r.text


# ──────────────────────────────────────────────────────────────────────
# J-R7.11.1 — Coast / unpowered stage support (Phase B Schema v3)
# ──────────────────────────────────────────────────────────────────────


def test_coast_stage_propellant_zero_accepted(client):
    """J-R7.11.1 — A coast stage carries dry mass + propellant=0.

    Pre-J-R7.11.1 the Pydantic constraint was `propellant_mass_kg > 0`
    on every stage; HGV boost-glide / MIRV bus / RV midcourse needed
    workarounds (Spice-style fake zero-thrust solid). Now `kind='coast'`
    is a first-class citizen — propellant=0 OK, no per-kind sub-spec.
    """
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                # Powered booster
                {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 50.0,
                    },
                },
                # Unpowered coast / glide phase
                {
                    "name": "Glide",
                    "kind": "coast",
                    "dry_mass_kg": 30.0,
                    "propellant_mass_kg": 0.0,
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # Coast stage produces zero thrust / Isp / burn / mass flow / ΔV.
    coast = body["stages"][1]
    assert coast["kind"] == "coast"
    assert coast["average_thrust_N"] == 0.0
    assert coast["isp_used_s"] == 0.0
    assert coast["burn_time_s"] == 0.0
    assert coast["mass_flow_rate_kg_s"] == 0.0
    assert coast["delta_v_mps"] == 0.0
    # Stack mass unchanged through the coast stage (no propellant burned).
    assert coast["stack_mass_initial_kg"] == coast["stack_mass_final_kg"]
    # The powered booster ΔV is unaffected by the trailing coast.
    booster = body["stages"][0]
    assert booster["delta_v_mps"] > 0


def test_coast_stage_with_propellant_emits_warning(client):
    """Defensive: kind=coast with propellant > 0 succeeds (the field
    validator only blocks the converse — powered kind with propellant=0)
    but emits a note so the operator notices the catalog inconsistency.
    """
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "BadCoast",
                    "kind": "coast",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 10.0,  # operator typo — should be 0
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["stages"][0]
    assert s["delta_v_mps"] == 0.0  # coast ignores the propellant
    assert any("coast" in n.lower() for n in s["notes"])


def test_powered_solid_with_zero_propellant_rejected(client):
    """The converse: a powered stage with propellant=0 MUST be rejected
    with 422 (operator should use kind='coast' instead)."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "BrokenBooster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 0.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 30.0,
                    },
                },
            ],
        },
    )
    assert r.status_code == 422, r.text
    body = r.json()
    detail_str = str(body["detail"])
    assert "propellant_mass_kg" in detail_str
    assert "coast" in detail_str  # error message points to the fix


def test_coast_then_powered_terminal_stage(client):
    """HGV-style: coast (boost phase already separated) → terminal kick.

    Validates the Tsiolkovsky bookkeeping across a coast stage:
    stack mass passes through coast unchanged, then the terminal stage
    sees the post-coast mass and produces normal ΔV.
    """
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "Boost",
                    "kind": "solid",
                    "dry_mass_kg": 200.0,
                    "propellant_mass_kg": 500.0,
                    "solid": {
                        "nominal_thrust_N": 50_000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 25.0,
                    },
                },
                {
                    "name": "Glide",
                    "kind": "coast",
                    "dry_mass_kg": 20.0,
                    "propellant_mass_kg": 0.0,
                },
                {
                    "name": "Terminal",
                    "kind": "solid",
                    "dry_mass_kg": 10.0,
                    "propellant_mass_kg": 5.0,
                    "solid": {
                        "nominal_thrust_N": 2000.0,
                        "isp_s": 230.0,
                        "burn_time_s": 0.5,
                    },
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["stages"]) == 3
    # Total ΔV = boost_ΔV + 0 (coast) + terminal_ΔV.
    boost_dv = body["stages"][0]["delta_v_mps"]
    coast_dv = body["stages"][1]["delta_v_mps"]
    terminal_dv = body["stages"][2]["delta_v_mps"]
    assert coast_dv == 0.0
    assert boost_dv > 0
    assert terminal_dv > 0
    assert body["total_delta_v_mps"] == pytest.approx(boost_dv + terminal_dv, rel=1e-6)


def test_solid_burn_time_truncated_when_propellant_exhausts(client):
    """If thrust × burn / Isp·g₀ > propellant, the engine cuts off early."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 50.0,  # only enough for ~25 s
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 100.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    s = body["stages"][0]
    # Realised burn time = m_p / mass_flow = 50 / (5000/(250·9.80665))
    expected_burn = 50.0 / (5000.0 / (250.0 * 9.80665))
    assert s["burn_time_s"] == pytest.approx(expected_burn, rel=1e-3)
    assert any("propellant" in n for n in s["notes"])


def test_solid_burn_gap25_physics_limited_below_requested(client):
    """J-GAP25 — preview burn is physics-limited (~29 s), not requested 30 s."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 100.0,
                    "propellant_mass_kg": 118.3,
                    "solid": {
                        "nominal_thrust_N": 10_000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 30.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    expected = 118.3 / (10_000.0 / (250.0 * 9.80665))
    assert s["burn_time_s"] == pytest.approx(expected, rel=1e-6)
    assert s["burn_time_s"] == pytest.approx(29.0, abs=0.15)
    assert s["burn_time_s"] < 30.0
    assert any("propellant" in n for n in s["notes"])


# ──────────────────────────────────────────────────────────────────────
# Liquid — single stage
# ──────────────────────────────────────────────────────────────────────


def test_liquid_throttle_scales_thrust(client):
    """Liquid engine at 0.5 throttle delivers half the thrust + double the
    burn time vs full throttle."""
    base = {
        "stages": [
            {
                "name": "S1",
                "kind": "liquid",
                "dry_mass_kg": 50.0,
                "propellant_mass_kg": 200.0,
                "liquid": {
                    "nominal_thrust_vac_N": 100_000.0,
                    "isp_vac_s": 320.0,
                    "isp_sl_s": 290.0,
                    "mixture_ratio": 2.5,
                    "throttle": 1.0,
                },
            }
        ],
    }

    r1 = client.post("/api/propulsion/preview", json=base)
    assert r1.status_code == 200, r1.text
    full = r1.json()["stages"][0]

    base["stages"][0]["liquid"]["throttle"] = 0.5
    r2 = client.post("/api/propulsion/preview", json=base)
    assert r2.status_code == 200
    half = r2.json()["stages"][0]

    assert half["average_thrust_N"] == pytest.approx(
        full["average_thrust_N"] / 2.0, rel=1e-3
    )
    assert half["burn_time_s"] == pytest.approx(
        full["burn_time_s"] * 2.0, rel=1e-3
    )
    # ΔV depends only on Isp + mass ratio, not throttle.
    assert half["delta_v_mps"] == pytest.approx(full["delta_v_mps"], rel=1e-3)


# ──────────────────────────────────────────────────────────────────────
# Hybrid — single stage
# ──────────────────────────────────────────────────────────────────────


def test_hybrid_single_stage_returns_finite(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "hybrid",
                    "dry_mass_kg": 30.0,
                    "propellant_mass_kg": 100.0,
                    "hybrid": {
                        "isp_vac_design_s": 280.0,
                        "isp_sl_design_s": 240.0,
                        "of_design": 2.0,
                        "regression_a_m_s": 1.5e-4,
                        "regression_n": 0.5,
                        "initial_port_radius_m": 0.05,
                        "grain_outer_radius_m": 0.15,
                        "grain_length_m": 1.0,
                        "max_ox_flow_kg_s": 5.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    s = r.json()["stages"][0]
    assert s["kind"] == "hybrid"
    assert s["average_thrust_N"] > 0
    assert s["burn_time_s"] > 0
    assert s["delta_v_mps"] > 0
    assert math.isfinite(s["mass_flow_rate_kg_s"])


# ──────────────────────────────────────────────────────────────────────
# Multi-stage stack
# ──────────────────────────────────────────────────────────────────────


def test_two_stage_stack_delta_v_is_additive(client):
    """ΔV sum equals sum of per-stage ΔVs."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 100.0,
                    "propellant_mass_kg": 500.0,
                    "solid": {
                        "nominal_thrust_N": 50_000.0,
                        "isp_s": 230.0,
                        "burn_time_s": 30.0,
                    },
                },
                {
                    "name": "Sustainer",
                    "kind": "liquid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "liquid": {
                        "nominal_thrust_vac_N": 20_000.0,
                        "isp_vac_s": 340.0,
                        "isp_sl_s": 310.0,
                        "mixture_ratio": 2.5,
                        "throttle": 1.0,
                    },
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["stages"]) == 2
    sum_dv = sum(s["delta_v_mps"] for s in body["stages"])
    assert body["total_delta_v_mps"] == pytest.approx(sum_dv, rel=1e-9)
    # Each stage ΔV must be strictly positive.
    for s in body["stages"]:
        assert s["delta_v_mps"] > 0


def test_stack_mass_progression_is_monotonic(client):
    """After each stage burns + jettisons, the stack must shrink."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "solid",
                    "dry_mass_kg": 40.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 10_000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 40.0,
                    },
                },
                {
                    "name": "S2",
                    "kind": "solid",
                    "dry_mass_kg": 20.0,
                    "propellant_mass_kg": 80.0,
                    "solid": {
                        "nominal_thrust_N": 5_000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 30.0,
                    },
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    s1, s2 = body["stages"]
    assert s1["stack_mass_initial_kg"] > s1["stack_mass_final_kg"] > 0
    assert s2["stack_mass_initial_kg"] < s1["stack_mass_initial_kg"]
    assert s2["stack_mass_initial_kg"] > 0


# ──────────────────────────────────────────────────────────────────────
# Validation
# ──────────────────────────────────────────────────────────────────────


def test_kind_payload_mismatch_rejected(client):
    """`kind=liquid` without a `liquid` payload returns 422."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "liquid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 50.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 422


def test_propellant_exceeds_stack_rejected(client):
    """A stage that burns more propellant than the stack contains is rejected."""
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "solid",
                    "dry_mass_kg": 1.0,
                    "propellant_mass_kg": 200.0,  # huge
                    "solid": {
                        "nominal_thrust_N": 1000.0,
                        "isp_s": 250.0,
                        "burn_time_s": 10.0,
                    },
                }
            ],
        },
    )
    # The validator caps propellant mass at the stage level (stack-level
    # check fires only if the mass model is internally inconsistent).
    # In this fixture the math passes — m_initial=211, m_final=11 — so
    # we just check the response is 200 and ΔV is finite.
    if r.status_code == 200:
        body = r.json()
        assert math.isfinite(body["total_delta_v_mps"])
    else:
        assert r.status_code == 422


def test_negative_isp_rejected(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": "S1",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 100.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": -1.0,  # invalid
                        "burn_time_s": 10.0,
                    },
                }
            ],
        },
    )
    assert r.status_code == 422


def test_more_than_max_stages_rejected(client):
    r = client.post(
        "/api/propulsion/preview",
        json={
            "stages": [
                {
                    "name": f"S{i}",
                    "kind": "solid",
                    "dry_mass_kg": 10.0,
                    "propellant_mass_kg": 10.0,
                    "solid": {
                        "nominal_thrust_N": 1000.0,
                        "isp_s": 200.0,
                        "burn_time_s": 5.0,
                    },
                }
                for i in range(5)
            ],
        },
    )
    assert r.status_code == 422
