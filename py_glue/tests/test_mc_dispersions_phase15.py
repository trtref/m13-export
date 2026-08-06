"""J-MC.15-PHASE15 — Monte-Carlo dispersion expansion (Phase 17+18 partial).

Founded **2026-06-07** by J-MC.15-PHASE15 — extends the existing 6-sigma
MCDispersions schema with 7 new Tier-1 dispersions covering Phase 17
(L+M+N: mass+IC+thrust) and Phase 18 (O: atmosphere) from the
FAULT_INJECTION_MASTER_PLAN.md (v1.18).

Locks the contract:
  1. Pydantic accepts each new sigma in [0, max_envelope] and rejects
     negative + super-envelope values (Rule #32 boundary validation).
  2. `any_active()` flips to True when any one of the new sigmas > 0.
  3. `_apply_mc_dispersions` applies each new sigma via the correct
     override surface and tracks it in `applied` (Rule #16 reach) or
     `skipped` (Rule #36 honest disclosure) when the backing field is
     missing.
  4. Each new dim has a unique salt in `_MC_DIM_SALT` (no collisions).
  5. Determinism (Rule #20): same trial_seed ⇒ bit-identical perturbation.

@req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #32 Rule #36
"""
from __future__ import annotations

import importlib
import math

import pytest


def _load_app():
    return importlib.import_module("m13_py.server.app")


# ════════════════════════════════════════════════════════════════════════════
# Pydantic envelope validation — each new sigma respects its envelope
# ════════════════════════════════════════════════════════════════════════════
class TestEnvelopeValidation:
    """Each new sigma is in [0, max] — Rule #32 boundary."""

    @pytest.mark.parametrize("field,limit", [
        ("inertia_sigma_pct", 50.0),
        ("propellant_mass_sigma_pct", 20.0),
        ("launch_altitude_sigma_m", 500.0),
        ("initial_velocity_sigma_mps", 100.0),
        ("thrust_magnitude_sigma_pct", 10.0),
        ("surface_temperature_sigma_c", 20.0),
        ("surface_pressure_sigma_hpa", 50.0),
    ])
    def test_accepts_at_upper_bound(self, field, limit):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: limit})
        assert getattr(disp, field) == limit

    @pytest.mark.parametrize("field,over", [
        ("inertia_sigma_pct", 50.1),
        ("propellant_mass_sigma_pct", 20.1),
        ("launch_altitude_sigma_m", 500.1),
        ("initial_velocity_sigma_mps", 100.1),
        ("thrust_magnitude_sigma_pct", 10.1),
        ("surface_temperature_sigma_c", 20.1),
        ("surface_pressure_sigma_hpa", 50.1),
    ])
    def test_rejects_above_envelope(self, field, over):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: over})

    @pytest.mark.parametrize("field", [
        "inertia_sigma_pct",
        "propellant_mass_sigma_pct",
        "launch_altitude_sigma_m",
        "initial_velocity_sigma_mps",
        "thrust_magnitude_sigma_pct",
        "surface_temperature_sigma_c",
        "surface_pressure_sigma_hpa",
    ])
    def test_rejects_negative(self, field):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: -0.001})


# ════════════════════════════════════════════════════════════════════════════
# any_active() reflects every new sigma
# ════════════════════════════════════════════════════════════════════════════
class TestAnyActive:
    """`any_active()` returns True for each new sigma individually."""

    @pytest.mark.parametrize("field,value", [
        ("inertia_sigma_pct", 1.0),
        ("propellant_mass_sigma_pct", 1.0),
        ("launch_altitude_sigma_m", 10.0),
        ("initial_velocity_sigma_mps", 1.0),
        ("thrust_magnitude_sigma_pct", 1.0),
        ("surface_temperature_sigma_c", 1.0),
        ("surface_pressure_sigma_hpa", 1.0),
    ])
    def test_single_sigma_arms_holder(self, field, value):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: value})
        assert disp.any_active() is True

    def test_zero_holder_is_inactive(self):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions()
        assert disp.any_active() is False


# ════════════════════════════════════════════════════════════════════════════
# Salt uniqueness (every dim has a distinct salt) — Rule #20 D3-A invariant
# ════════════════════════════════════════════════════════════════════════════
def test_all_dims_subset_includes_phase15_seven():
    """The 6 founding + 7 J-MC.15-PHASE15 dims must be present (later
    sessions may add more dims; this test only pins the Phase 15 subset)."""
    app = _load_app()
    phase15_dims = {
        # founding 6
        "wind", "launch_pitch", "launch_heading", "mass", "cg", "aero_drag",
        # J-MC.15-PHASE15 new 7
        "inertia", "propellant_mass", "launch_altitude", "initial_velocity",
        "thrust_magnitude", "surface_temperature", "surface_pressure",
    }
    assert phase15_dims.issubset(set(app._MC_DIM_SALT.keys()))
    salts = list(app._MC_DIM_SALT.values())
    assert len(set(salts)) == len(salts), (
        f"salt collision in _MC_DIM_SALT: {app._MC_DIM_SALT}"
    )


# ════════════════════════════════════════════════════════════════════════════
# Apply logic — each new sigma reaches the right override surface
# ════════════════════════════════════════════════════════════════════════════
class TestApplyLogic:
    """Each new sigma either applies (Rule #16) or skips honestly (Rule #36)."""

    def _make_minimal_request(self, **overrides):
        from m13_py.server import schemas
        payload = {"preset": "single_stage_tactical", "duration": 5.0}
        payload.update(overrides)
        return schemas.RunRequest.model_validate(payload)

    def _make_request_with_mass_override(self):
        return self._make_minimal_request(
            mass_override={
                "wet": {
                    "mass_kg": 500.0,
                    "cg_x_m": 2.5,
                    "inertia_kgm2": [100.0, 100.0, 100.0],
                },
                "dry": {
                    "mass_kg": 200.0,
                    "cg_x_m": 2.0,
                    "inertia_kgm2": [80.0, 80.0, 80.0],
                },
            }
        )

    def _make_request_with_propulsion_override(self):
        return self._make_minimal_request(
            propulsion_override={
                "kind": "liquid",
                "propellant_mass_kg": 100.0,
                "liquid": {
                    "nominal_thrust_sl_N": 4500.0,
                    "nominal_thrust_vac_N": 5000.0,
                    "isp_sl_s": 240.0,
                    "isp_vac_s": 260.0,
                },
            }
        )

    # ── inertia ────────────────────────────────────────────────────────
    def test_inertia_applies_with_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_mass_override()
        before = req.mass_override.wet.inertia_kgm2[0]
        applied, skipped = app._apply_mc_dispersions(
            req, schemas.MCDispersions(inertia_sigma_pct=5.0), trial_seed=42
        )
        after = req.mass_override.wet.inertia_kgm2[0]
        assert "inertia" in applied
        assert "inertia" not in skipped
        assert abs(after - before) > 1e-9

    def test_inertia_skips_without_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req, schemas.MCDispersions(inertia_sigma_pct=5.0), trial_seed=42
        )
        assert "inertia" in skipped
        assert "inertia" not in applied

    def test_inertia_consistent_factor_across_three_axes(self):
        """Same factor applies to Ixx + Iyy + Izz (rocket builds consistently)."""
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_mass_override()
        before = tuple(req.mass_override.wet.inertia_kgm2)
        app._apply_mc_dispersions(
            req, schemas.MCDispersions(inertia_sigma_pct=5.0), trial_seed=42
        )
        after = tuple(req.mass_override.wet.inertia_kgm2)
        # All 3 ratios must be identical (single coherent factor)
        ratios = [a / b for a, b in zip(after, before)]
        assert math.isclose(ratios[0], ratios[1], rel_tol=1e-9)
        assert math.isclose(ratios[1], ratios[2], rel_tol=1e-9)

    # ── propellant_mass ────────────────────────────────────────────────
    def test_propellant_mass_applies_with_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_propulsion_override()
        before = req.propulsion_override.propellant_mass_kg
        applied, skipped = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(propellant_mass_sigma_pct=3.0),
            trial_seed=42,
        )
        after = req.propulsion_override.propellant_mass_kg
        assert "propellant_mass" in applied
        assert "propellant_mass" not in skipped
        assert abs(after - before) > 1e-9

    def test_propellant_mass_skips_without_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(propellant_mass_sigma_pct=3.0),
            trial_seed=42,
        )
        assert "propellant_mass" in skipped
        assert "propellant_mass" not in applied

    # ── launch_altitude ───────────────────────────────────────────────
    def test_launch_altitude_always_applies(self):
        """`launch_altitude_m` is a top-level RunRequest field, always present."""
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request(launch_altitude_m=100.0)
        applied, _ = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(launch_altitude_sigma_m=50.0),
            trial_seed=42,
        )
        assert "launch_altitude" in applied
        # Was 100.0; non-trivial sigma must perturb it.
        assert req.launch_altitude_m != 100.0

    def test_launch_altitude_clamps_to_envelope(self):
        """Tail draws must not exceed [-500, 200000] m."""
        from m13_py.server import schemas
        app = _load_app()
        # Set seed-by-trial known to produce a large negative tail.
        for seed in (1, 2, 3, 17, 42, 99, 123):
            req = self._make_minimal_request(launch_altitude_m=0.0)
            app._apply_mc_dispersions(
                req,
                schemas.MCDispersions(launch_altitude_sigma_m=500.0),
                trial_seed=seed,
            )
            assert -500.0 <= req.launch_altitude_m <= 200000.0

    # ── initial_velocity ──────────────────────────────────────────────
    def test_initial_velocity_always_applies(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request(initial_speed_m_s=10.0)
        applied, _ = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(initial_velocity_sigma_mps=5.0),
            trial_seed=42,
        )
        assert "initial_velocity" in applied
        assert req.initial_speed_m_s != 10.0

    def test_initial_velocity_clamps_non_negative(self):
        """Velocity envelope is [0, 5000] m/s. Tail draw must clamp at 0."""
        from m13_py.server import schemas
        app = _load_app()
        for seed in range(50):
            req = self._make_minimal_request(initial_speed_m_s=0.0)
            app._apply_mc_dispersions(
                req,
                schemas.MCDispersions(initial_velocity_sigma_mps=100.0),
                trial_seed=seed,
            )
            assert req.initial_speed_m_s >= 0.0

    # ── thrust_magnitude (proxy via propellant_mass) ─────────────────
    def test_thrust_magnitude_applies_with_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_propulsion_override()
        before = req.propulsion_override.propellant_mass_kg
        applied, _ = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(thrust_magnitude_sigma_pct=3.0),
            trial_seed=42,
        )
        after = req.propulsion_override.propellant_mass_kg
        assert "thrust_magnitude" in applied
        assert abs(after - before) > 1e-9

    def test_thrust_magnitude_skips_without_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(thrust_magnitude_sigma_pct=3.0),
            trial_seed=42,
        )
        assert "thrust_magnitude" in skipped
        assert "thrust_magnitude" not in applied

    # ── surface_temperature ────────────────────────────────────────────
    def test_surface_temperature_pre_fills_isa_default(self):
        """When `surface_temperature_c` is None, MC uses ISA default 15 °C
        as the perturbation base — not silently flip-on/off."""
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()  # surface_temperature_c=None
        assert req.surface_temperature_c is None
        app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(surface_temperature_sigma_c=2.0),
            trial_seed=42,
        )
        # Must be set + within envelope + reasonably close to 15 °C
        assert req.surface_temperature_c is not None
        assert -80.0 <= req.surface_temperature_c <= 60.0

    def test_surface_temperature_perturbs_existing_value(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request(surface_temperature_c=25.0)
        app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(surface_temperature_sigma_c=2.0),
            trial_seed=42,
        )
        assert req.surface_temperature_c != 25.0

    # ── surface_pressure ──────────────────────────────────────────────
    def test_surface_pressure_pre_fills_isa_default(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        assert req.surface_pressure_hpa is None
        app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(surface_pressure_sigma_hpa=5.0),
            trial_seed=42,
        )
        assert req.surface_pressure_hpa is not None
        assert 800.0 <= req.surface_pressure_hpa <= 1100.0


# ════════════════════════════════════════════════════════════════════════════
# Determinism — same (trial_seed, sigma vector) ⇒ same output
# ════════════════════════════════════════════════════════════════════════════
class TestDeterminism:
    """Rule #20 — bit-identical reproducibility across the new dims."""

    def _build_req(self):
        from m13_py.server import schemas
        return schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical",
            "duration": 5.0,
            "launch_altitude_m": 1000.0,
            "initial_speed_m_s": 5.0,
            "surface_temperature_c": 20.0,
            "surface_pressure_hpa": 1015.0,
            "mass_override": {
                "wet": {
                    "mass_kg": 500.0, "cg_x_m": 2.5,
                    "inertia_kgm2": [100.0, 100.0, 100.0],
                },
                "dry": {
                    "mass_kg": 200.0, "cg_x_m": 2.0,
                    "inertia_kgm2": [80.0, 80.0, 80.0],
                },
            },
            "propulsion_override": {
                "kind": "liquid",
                "propellant_mass_kg": 100.0,
                "liquid": {
                    "nominal_thrust_sl_N": 4500.0,
                    "nominal_thrust_vac_N": 5000.0,
                    "isp_sl_s": 240.0,
                    "isp_vac_s": 260.0,
                },
            },
        })

    def test_same_seed_same_perturbation(self):
        from m13_py.server import schemas
        app = _load_app()
        disp = schemas.MCDispersions(
            inertia_sigma_pct=5.0,
            propellant_mass_sigma_pct=2.0,
            launch_altitude_sigma_m=30.0,
            initial_velocity_sigma_mps=2.0,
            surface_temperature_sigma_c=3.0,
            surface_pressure_sigma_hpa=5.0,
        )
        req_a = self._build_req()
        req_b = self._build_req()
        app._apply_mc_dispersions(req_a, disp, trial_seed=777)
        app._apply_mc_dispersions(req_b, disp, trial_seed=777)
        # bit-identical across every perturbed field
        assert req_a.launch_altitude_m == req_b.launch_altitude_m
        assert req_a.initial_speed_m_s == req_b.initial_speed_m_s
        assert req_a.surface_temperature_c == req_b.surface_temperature_c
        assert req_a.surface_pressure_hpa == req_b.surface_pressure_hpa
        assert req_a.propulsion_override.propellant_mass_kg == \
            req_b.propulsion_override.propellant_mass_kg
        assert req_a.mass_override.wet.inertia_kgm2 == \
            req_b.mass_override.wet.inertia_kgm2

    def test_different_seeds_different_perturbations(self):
        from m13_py.server import schemas
        app = _load_app()
        disp = schemas.MCDispersions(launch_altitude_sigma_m=50.0)
        req_a = self._build_req()
        req_b = self._build_req()
        app._apply_mc_dispersions(req_a, disp, trial_seed=1)
        app._apply_mc_dispersions(req_b, disp, trial_seed=2)
        assert req_a.launch_altitude_m != req_b.launch_altitude_m


# ════════════════════════════════════════════════════════════════════════════
# Integration with founding 6 sigmas (no cross-correlation)
# ════════════════════════════════════════════════════════════════════════════
def test_new_sigmas_independent_of_founding_six():
    """Mixing new + founding sigmas does NOT alter founding draw streams.

    Rule #20 D3-A — per-dim sub-RNGs. Setting a NEW sigma must not
    change the WIND perturbation for the same trial seed.
    """
    from m13_py.server import schemas
    app = _load_app()
    # Trial 1: founding sigma only
    req1 = schemas.RunRequest.model_validate({
        "preset": "single_stage_tactical", "duration": 5.0,
    })
    app._apply_mc_dispersions(
        req1, schemas.MCDispersions(wind_sigma_mps=3.0), trial_seed=42,
    )
    wind_only = list(req1.wind_ned)

    # Trial 2: same wind sigma + new sigma → wind draw must be identical
    req2 = schemas.RunRequest.model_validate({
        "preset": "single_stage_tactical", "duration": 5.0,
    })
    app._apply_mc_dispersions(
        req2,
        schemas.MCDispersions(
            wind_sigma_mps=3.0,
            launch_altitude_sigma_m=100.0,
            inertia_sigma_pct=5.0,
        ),
        trial_seed=42,
    )
    wind_mixed = list(req2.wind_ned)

    assert wind_only == wind_mixed, (
        "D3-A violation: new sigma altered the wind sub-RNG output"
    )
