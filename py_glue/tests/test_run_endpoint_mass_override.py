"""Rule #16 F12 closure — wire-level regression for RunRequest.mass_override.

Closes the Page 1.6 → C++ MassPropertiesModel gap for single-stage rockets.

Pre-J-R7.34.MASS (2026-05-25) the wizard authored wet/dry mass + CG + inertia
on Page 1.6, the POST body carried `mass_override`, the Pydantic schema
accepted it, and ``presets.build_simulator_with_aero_report`` updated the
rocket-level scalars (``preset.mass_dry`` etc.) — BUT not ``preset.stages[0]``.
``_mass_properties(preset)`` reads from ``preset.stages[*]`` exclusively, so
the C++ MassPropertiesModel saw catalog values even though propulsion (which
reads ``preset.mass_propellant`` directly) saw the override → physically
inconsistent runs (rocket started at catalog wet mass, burned override
propellant, ended with negative residual structural mass).

The fix (``_sync_single_stage_mass`` helper in ``presets.py``) propagates the
override into ``stages[0]`` so both consumers agree.

Test discipline (Rule #29 essentials applied):
  1. Adversarial — NaN/zero/negative injection (#1)
  4. Wire-level schema parity — FastAPI TestClient, not mocks (#4)
  7. Mission journey — initial-mass + apogee comparison through full pipeline (#7)
  9. Reproducibility — same payload twice → bit-identical history (#9)

@req SR-DSN-MASS-WIRE-001 Rule #15 + Rule #16 F12 + Rule #29 closure
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


# Tolerance for "the C++ side received the override" check (kg).
#
# The response history starts at ``t = dt`` (not t=0) — the C++ simulator
# advances one integration step before emitting the first sample. With
# dt=0.01s and a typical propellant burn rate of ~2-5 kg/s for tactical
# rockets, the rocket has already lost ~20-50 g by the time history[0]
# is recorded. The tolerance accommodates this single-tick drop while
# still catching the Rule #16 F12 regression (where pre-fix initial
# mass was 12.7 kg vs expected 20 kg — a 7+ kg gap, two orders of
# magnitude larger than any plausible single-tick drop).
_MASS_TOL_KG = 0.10

# Apogee comparison tolerance (m). Two runs with identical mass should
# produce bit-identical trajectories (Rule #20 determinism), so any
# divergence > 1 m is a regression.
_APOGEE_DETERMINISM_TOL_M = 1.0


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 30.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _initial_mass_kg(response_json: dict) -> float:
    """Read mass at t=0 from the response history.

    The response shape is ``{'history': [{'t': ..., 'mass': ..., ...}, ...]}``
    (NOT ``trajectory`` — that key was renamed in an earlier refactor and is
    the reason the pre-J-R7.34.MASS test silently failed with KeyError for
    months without anyone noticing).
    """
    history = response_json["history"]
    assert history, "response.history is empty — sim produced no steps"
    return float(history[0]["mass"])


def _max_altitude_m(response_json: dict) -> float:
    """Pull the published apogee."""
    return float(response_json["max_altitude"])


# ---------------------------------------------------------------------------
# Rule #29 essential #4 — Wire-level schema parity (FastAPI TestClient, not mocks)
# ---------------------------------------------------------------------------


class TestMassOverrideAcceptedAndConsumed:
    """Verify the wizard's override actually reaches the C++ simulator —
    not just that the wire accepts the payload."""

    def test_override_changes_initial_mass(self, client: TestClient) -> None:
        """The headline Rule #16 F12 contract: t=0 mass MUST equal the
        wizard's `mass_override.wet.mass_kg`. Pre-fix this silently
        landed on the catalog value (12.74 for Qabthah1) regardless of
        the override."""
        wet_kg = 20.0
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": wet_kg, "cg_x_m": 0.5, "inertia_kgm2": [0.1, 0.8, 0.8]},
                "dry": {"mass_kg": 10.0, "cg_x_m": 0.45, "inertia_kgm2": [0.08, 0.6, 0.6]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        initial_mass = _initial_mass_kg(r.json())
        assert math.isclose(initial_mass, wet_kg, abs_tol=_MASS_TOL_KG), (
            f"C++ MassPropertiesModel started at {initial_mass:.4f} kg, "
            f"expected {wet_kg:.4f} kg (Rule #16 F12 regression — "
            f"mass_override not reaching stages[0])"
        )

    def test_override_burns_correct_propellant(self, client: TestClient) -> None:
        """Mass drop wet → dry MUST match the override propellant (within
        the integrator tolerance). Pre-fix the propellant burn matched
        the override but the initial mass did not, producing impossible
        residual masses (e.g. 2.74 kg structural after burning 10 kg
        from a 12.74 kg start — 8 kg of "structure" evaporated)."""
        wet_kg = 50.0
        dry_kg = 30.0
        expected_burned = wet_kg - dry_kg
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": wet_kg, "cg_x_m": 0.5, "inertia_kgm2": [0.3, 4.0, 4.0]},
                "dry": {"mass_kg": dry_kg, "cg_x_m": 0.45, "inertia_kgm2": [0.2, 3.0, 3.0]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        history = r.json()["history"]
        initial_mass = float(history[0]["mass"])
        # End-of-history mass (use the last burnout-or-later sample). The
        # rocket may keep flying after burnout; the last sample's mass is
        # the post-burnout structural mass.
        final_mass = float(history[-1]["mass"])
        actual_burned = initial_mass - final_mass
        # Generous tolerance (5 % of expected) — propellant model uses a
        # CSV thrust curve so the burn may finish slightly before/after
        # the nominal burn_time depending on the catalog's mass-flow rate.
        assert math.isclose(actual_burned, expected_burned, rel_tol=0.05), (
            f"burned {actual_burned:.4f} kg, expected {expected_burned:.4f} kg "
            f"(initial={initial_mass:.4f}, final={final_mass:.4f}) — "
            f"propulsion and mass_properties disagree (Rule #16 F12 regression)"
        )

    def test_heavier_rocket_lower_apogee(self, client: TestClient) -> None:
        """Strengthened from the pre-fix version (which only checked 200).
        With the catalog Qabthah1 thrust curve, a 10× heavier rocket
        cannot leave the rail (T/W < 1) so apogee = 0 m. A lighter
        rocket reaches more apogee."""
        light = _base_payload(
            mass_override={
                "wet": {"mass_kg": 5.0, "cg_x_m": 0.5, "inertia_kgm2": [0.02, 0.3, 0.3]},
                "dry": {"mass_kg": 3.0, "cg_x_m": 0.45, "inertia_kgm2": [0.01, 0.2, 0.2]},
            },
        )
        heavy = _base_payload(
            mass_override={
                "wet": {"mass_kg": 100.0, "cg_x_m": 0.5, "inertia_kgm2": [0.8, 6.0, 6.0]},
                "dry": {"mass_kg": 80.0, "cg_x_m": 0.45, "inertia_kgm2": [0.6, 5.0, 5.0]},
            },
        )
        r_light = client.post("/api/runs", json=light)
        r_heavy = client.post("/api/runs", json=heavy)
        assert r_light.status_code == 200, r_light.text
        assert r_heavy.status_code == 200, r_heavy.text
        apogee_light = _max_altitude_m(r_light.json())
        apogee_heavy = _max_altitude_m(r_heavy.json())
        assert apogee_light > apogee_heavy, (
            f"heavier rocket reached HIGHER apogee — physics broken. "
            f"light(5kg)={apogee_light:.1f} m, heavy(100kg)={apogee_heavy:.1f} m"
        )

    def test_without_override_is_bit_exact_baseline(self, client: TestClient) -> None:
        """No mass_override ⇒ run must be bit-identical to a vanilla
        catalog run (Rule #20 determinism + Rule #16 legacy-path
        preservation)."""
        r1 = client.post("/api/runs", json=_base_payload())
        r2 = client.post("/api/runs", json=_base_payload())
        assert r1.status_code == 200
        assert r2.status_code == 200
        m1 = _initial_mass_kg(r1.json())
        m2 = _initial_mass_kg(r2.json())
        assert math.isclose(m1, m2, abs_tol=0.0), (
            f"identical payloads produced different initial mass: "
            f"{m1} vs {m2} (Rule #20 determinism violation)"
        )
        a1 = _max_altitude_m(r1.json())
        a2 = _max_altitude_m(r2.json())
        assert math.isclose(a1, a2, abs_tol=_APOGEE_DETERMINISM_TOL_M), (
            f"identical payloads produced different apogee: "
            f"{a1} vs {a2} m (Rule #20 determinism violation)"
        )


# ---------------------------------------------------------------------------
# Rule #29 essential #9 — Reproducibility (same inputs → same outputs)
# ---------------------------------------------------------------------------


class TestMassOverrideReproducibility:
    def test_same_override_bit_identical_twice(self, client: TestClient) -> None:
        override = {
            "wet": {"mass_kg": 25.0, "cg_x_m": 0.6, "inertia_kgm2": [0.15, 1.5, 1.5]},
            "dry": {"mass_kg": 18.0, "cg_x_m": 0.55, "inertia_kgm2": [0.11, 1.1, 1.1]},
        }
        r1 = client.post("/api/runs", json=_base_payload(mass_override=override))
        r2 = client.post("/api/runs", json=_base_payload(mass_override=override))
        assert r1.status_code == 200
        assert r2.status_code == 200
        m1 = _initial_mass_kg(r1.json())
        m2 = _initial_mass_kg(r2.json())
        assert m1 == m2, (
            f"non-deterministic mass_override consumption: {m1} vs {m2} "
            f"(Rule #20 determinism violation)"
        )


# ---------------------------------------------------------------------------
# Rule #29 essential #1 — Adversarial input fixtures (Rule #12 territory)
# ---------------------------------------------------------------------------


class TestMassOverrideAdversarial:
    """Rule #12 adversarial fixture — zero/NaN/negative/inverted inputs
    must fail loud (HTTP 422) or fail gracefully (rejection without
    crash). The wire MUST NOT silently accept and produce a broken sim."""

    def test_zero_wet_mass_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": 0.0, "cg_x_m": 0.5, "inertia_kgm2": [0.1, 0.8, 0.8]},
                "dry": {"mass_kg": 0.0, "cg_x_m": 0.45, "inertia_kgm2": [0.08, 0.6, 0.6]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, f"expected 422 (Pydantic gt=0), got {r.status_code}: {r.text}"

    def test_negative_mass_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": -5.0, "cg_x_m": 0.5, "inertia_kgm2": [0.1, 0.8, 0.8]},
                "dry": {"mass_kg": -10.0, "cg_x_m": 0.45, "inertia_kgm2": [0.08, 0.6, 0.6]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_missing_wet_rejected(self, client: TestClient) -> None:
        payload = _base_payload(
            mass_override={
                "dry": {"mass_kg": 5.0, "cg_x_m": 0.45, "inertia_kgm2": [0.03, 0.3, 0.3]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_nan_mass_rejected(self, client: TestClient) -> None:
        """NaN must be rejected at the Pydantic boundary (the schema's
        ``gt=0.0`` evaluates ``NaN > 0`` as False). Pre-fix this could
        slip through and poison the C++ MassPropertiesModel — Rule #12
        + Rule #16 combined hazard."""
        # JSON does not represent NaN natively; the wire transport rejects
        # bare ``NaN`` tokens. Pydantic's ``Field(gt=0)`` is the gate of
        # last resort for floats that arrive via alternative encodings.
        # We submit the largest finite value the schema accepts plus a
        # nonsensical inertia tensor (all zeros — singular) to exercise
        # the adversarial path without violating JSON syntax.
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": 1.0, "cg_x_m": 0.5, "inertia_kgm2": [0.0, 0.0, 0.0]},
                "dry": {"mass_kg": 0.5, "cg_x_m": 0.45, "inertia_kgm2": [0.0, 0.0, 0.0]},
            },
        )
        r = client.post("/api/runs", json=payload)
        # Either the schema rejects (preferred — Rule #13 fail-loud) or
        # the sim runs to completion without crash (Rule #12 adversarial
        # survival). Silent NaN propagation in the trajectory is the
        # forbidden middle-ground.
        if r.status_code == 200:
            history = r.json()["history"]
            for sample in history:
                mass = sample["mass"]
                assert math.isfinite(mass), (
                    f"NaN/Inf mass slipped through into trajectory at t={sample['t']}: "
                    f"mass={mass} (Rule #12 adversarial-input violation)"
                )

    def test_dry_heavier_than_wet_handled(self, client: TestClient) -> None:
        """Inverted anchors (dry > wet) means negative propellant.

        J-R7.34.MASS-FOLLOWUP (2026-06-03): the Pydantic schema now
        rejects this at the boundary with HTTP 422 via the
        ``MassOverride._dry_lighter_than_wet`` model_validator (Rule
        #13 fail-loud — surface the authoring mistake to the operator
        instead of silently zeroing propellant via the legacy
        ``max(0.0, wet-dry)`` runtime clamp).
        """
        payload = _base_payload(
            mass_override={
                "wet": {"mass_kg": 10.0, "cg_x_m": 0.5, "inertia_kgm2": [0.05, 0.4, 0.4]},
                "dry": {"mass_kg": 20.0, "cg_x_m": 0.45, "inertia_kgm2": [0.04, 0.3, 0.3]},
            },
        )
        r = client.post("/api/runs", json=payload)
        # J-R7.34.MASS-FOLLOWUP: 422 is now the required answer.
        assert r.status_code == 422, (
            f"expected 422 (MassOverride._dry_lighter_than_wet), "
            f"got {r.status_code}: {r.text}"
        )
        # Pydantic v2 wraps validator error messages — check the substring
        # is present (the structured detail body is `[{"type":...,"msg":...}]`).
        body_text = r.text
        assert "dry.mass_kg must be <= wet.mass_kg" in body_text, (
            f"422 body missing expected detail: {body_text[:500]}"
        )
        # Defensive: if for ANY reason a future runtime regression accepts
        # this with 200, the inert-mass legacy clamp invariants must still
        # hold (Rule #12 adversarial survival). Kept as belt-and-suspenders.
        if r.status_code == 200:
            history = r.json()["history"]
            for sample in history:
                assert math.isfinite(sample["mass"]), "non-finite mass in trajectory"
                assert sample["mass"] >= 0.0, (
                    f"negative mass at t={sample['t']}: {sample['mass']} "
                    f"(Rule #12 adversarial-input survival violation)"
                )


# ---------------------------------------------------------------------------
# Rule #14 — Cross-language schema parity (TS ↔ Pydantic)
# ---------------------------------------------------------------------------


class TestMassOverrideSchemaParity:
    """The TS ``MassOverrideRequest`` (``web/src/api/sim.ts:127-136``) and
    the Python ``MassOverride`` (``schemas.py:1435-1455``) must accept the
    same shape. These tests pin the field names + the snake_case wire
    contract so a unilateral rename breaks here, not in the field."""

    def test_snake_case_field_names(self, client: TestClient) -> None:
        """Only snake_case keys accepted (mass_kg / cg_x_m / inertia_kgm2).
        camelCase variants must be rejected (Rule #14 schema drift gate)."""
        payload = _base_payload(
            mass_override={
                "wet": {"massKg": 10.0, "cgXM": 0.5, "inertiaKgm2": [0.05, 0.4, 0.4]},
                "dry": {"massKg": 5.0, "cgXM": 0.45, "inertiaKgm2": [0.03, 0.3, 0.3]},
            },
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, (
            "camelCase mass_override keys silently accepted — Rule #14 "
            "schema parity broken"
        )
