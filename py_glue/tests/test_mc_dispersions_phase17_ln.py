"""J-MC.15-PHASE17-LN — CG asymmetry + thrust misalignment dispersions.

Founded **2026-06-07** by J-MC.15-PHASE17-LN — extends MCDispersions with 4
new sigmas covering the #1 + #2 sources of control-loss in tactical missiles
(AIAA-S-120A §5.2.3 CG asymmetry + §5.2.4 thrust misalignment):
  * cg_offset_lateral_sigma_m       → MassOverride.{wet,dry}.cg_y_m
  * cg_offset_vertical_sigma_m      → MassOverride.{wet,dry}.cg_z_m
  * thrust_misalignment_pitch_sigma_deg → PropulsionOverride.thrust_misalignment_pitch_deg
  * thrust_misalignment_yaw_sigma_deg   → PropulsionOverride.thrust_misalignment_yaw_deg

Locks: envelope (Rule #32), any_active() arming, apply logic with override
guards (Rule #16 reach + Rule #36 honest skip), salt uniqueness (Rule #20
D3-A invariant), and Pydantic acceptance of the new MassOverride.cg_y_m /
cg_z_m + PropulsionOverride.thrust_misalignment_* fields.

@req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #32 Rule #36
"""
from __future__ import annotations

import importlib

import pytest


def _load_app():
    return importlib.import_module("m13_py.server.app")


# ════════════════════════════════════════════════════════════════════════════
# MassOverride.cg_y_m / cg_z_m + PropulsionOverride.thrust_misalignment_* —
# new optional fields, default 0.0, backward-compat with every pre-fix payload
# ════════════════════════════════════════════════════════════════════════════
class TestNewOverrideFields:
    """The 4 new optional fields accept default 0.0 + clamp to envelope."""

    def test_mass_anchor_accepts_cg_y_z_default_zero(self):
        from m13_py.server.schemas import _MassAnchorOverride
        a = _MassAnchorOverride(
            mass_kg=500.0,
            cg_x_m=2.5,
            inertia_kgm2=(100.0, 100.0, 100.0),
        )
        assert a.cg_y_m == 0.0
        assert a.cg_z_m == 0.0

    def test_mass_anchor_accepts_cg_y_z_explicit(self):
        from m13_py.server.schemas import _MassAnchorOverride
        a = _MassAnchorOverride(
            mass_kg=500.0,
            cg_x_m=2.5,
            cg_y_m=0.02,
            cg_z_m=-0.01,
            inertia_kgm2=(100.0, 100.0, 100.0),
        )
        assert a.cg_y_m == 0.02
        assert a.cg_z_m == -0.01

    @pytest.mark.parametrize("field,over", [
        ("cg_y_m", 0.51),
        ("cg_y_m", -0.51),
        ("cg_z_m", 0.51),
        ("cg_z_m", -0.51),
    ])
    def test_mass_anchor_rejects_out_of_envelope(self, field, over):
        from m13_py.server.schemas import _MassAnchorOverride
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            _MassAnchorOverride(
                mass_kg=500.0,
                cg_x_m=2.5,
                inertia_kgm2=(100.0, 100.0, 100.0),
                **{field: over},
            )

    def test_propulsion_override_accepts_misalignment_default_zero(self):
        from m13_py.server.schemas import PropulsionOverride
        po = PropulsionOverride(
            kind="liquid",
            propellant_mass_kg=100.0,
            liquid={
                "nominal_thrust_sl_N": 4500.0,
                "nominal_thrust_vac_N": 5000.0,
                "isp_sl_s": 240.0,
                "isp_vac_s": 260.0,
            },
        )
        assert po.thrust_misalignment_pitch_deg == 0.0
        assert po.thrust_misalignment_yaw_deg == 0.0

    def test_propulsion_override_accepts_misalignment_explicit(self):
        from m13_py.server.schemas import PropulsionOverride
        po = PropulsionOverride(
            kind="liquid",
            propellant_mass_kg=100.0,
            thrust_misalignment_pitch_deg=0.5,
            thrust_misalignment_yaw_deg=-0.3,
            liquid={
                "nominal_thrust_sl_N": 4500.0,
                "nominal_thrust_vac_N": 5000.0,
                "isp_sl_s": 240.0,
                "isp_vac_s": 260.0,
            },
        )
        assert po.thrust_misalignment_pitch_deg == 0.5
        assert po.thrust_misalignment_yaw_deg == -0.3

    @pytest.mark.parametrize("field,over", [
        ("thrust_misalignment_pitch_deg", 2.1),
        ("thrust_misalignment_pitch_deg", -2.1),
        ("thrust_misalignment_yaw_deg", 2.1),
        ("thrust_misalignment_yaw_deg", -2.1),
    ])
    def test_propulsion_override_rejects_out_of_envelope(self, field, over):
        from m13_py.server.schemas import PropulsionOverride
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            PropulsionOverride(
                kind="liquid",
                propellant_mass_kg=100.0,
                liquid={
                    "nominal_thrust_sl_N": 4500.0,
                    "nominal_thrust_vac_N": 5000.0,
                    "isp_sl_s": 240.0,
                    "isp_vac_s": 260.0,
                },
                **{field: over},
            )


# ════════════════════════════════════════════════════════════════════════════
# MCDispersions — 4 new sigmas — envelope + any_active() + salt uniqueness
# ════════════════════════════════════════════════════════════════════════════
class TestEnvelopeValidation:
    @pytest.mark.parametrize("field,limit", [
        ("cg_offset_lateral_sigma_m", 0.1),
        ("cg_offset_vertical_sigma_m", 0.1),
        ("thrust_misalignment_pitch_sigma_deg", 1.0),
        ("thrust_misalignment_yaw_sigma_deg", 1.0),
    ])
    def test_accepts_at_upper_bound(self, field, limit):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: limit})
        assert getattr(disp, field) == limit

    @pytest.mark.parametrize("field,over", [
        ("cg_offset_lateral_sigma_m", 0.11),
        ("cg_offset_vertical_sigma_m", 0.11),
        ("thrust_misalignment_pitch_sigma_deg", 1.01),
        ("thrust_misalignment_yaw_sigma_deg", 1.01),
    ])
    def test_rejects_above_envelope(self, field, over):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: over})

    @pytest.mark.parametrize("field", [
        "cg_offset_lateral_sigma_m",
        "cg_offset_vertical_sigma_m",
        "thrust_misalignment_pitch_sigma_deg",
        "thrust_misalignment_yaw_sigma_deg",
    ])
    def test_rejects_negative(self, field):
        from m13_py.server.schemas import MCDispersions
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            MCDispersions(**{field: -0.001})

    @pytest.mark.parametrize("field,value", [
        ("cg_offset_lateral_sigma_m", 0.01),
        ("cg_offset_vertical_sigma_m", 0.01),
        ("thrust_misalignment_pitch_sigma_deg", 0.1),
        ("thrust_misalignment_yaw_sigma_deg", 0.1),
    ])
    def test_any_active_arms_holder(self, field, value):
        from m13_py.server.schemas import MCDispersions
        disp = MCDispersions(**{field: value})
        assert disp.any_active() is True


def test_phase17_ln_dims_present_and_salts_unique():
    """13 founding (6 + 7) + 4 LN dims must all be present + uniquely salted.
    Later sessions may add more dims; this test only pins the LN subset."""
    app = _load_app()
    ln_dims = {
        # founding 6
        "wind", "launch_pitch", "launch_heading", "mass", "cg", "aero_drag",
        # J-MC.15-PHASE15 (7)
        "inertia", "propellant_mass", "launch_altitude", "initial_velocity",
        "thrust_magnitude", "surface_temperature", "surface_pressure",
        # J-MC.15-PHASE17-LN (4)
        "cg_offset_lateral", "cg_offset_vertical",
        "thrust_misalignment_pitch", "thrust_misalignment_yaw",
    }
    assert ln_dims.issubset(set(app._MC_DIM_SALT.keys()))
    salts = list(app._MC_DIM_SALT.values())
    assert len(set(salts)) == len(salts), (
        f"salt collision in _MC_DIM_SALT: {app._MC_DIM_SALT}"
    )


# ════════════════════════════════════════════════════════════════════════════
# Apply logic — CG sigmas reach mass_override anchors, thrust sigmas reach
# propulsion_override, both honestly skipped when the override is absent
# ════════════════════════════════════════════════════════════════════════════
class TestApplyLogic:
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
                    "cg_y_m": 0.0,
                    "cg_z_m": 0.0,
                    "inertia_kgm2": [100.0, 100.0, 100.0],
                },
                "dry": {
                    "mass_kg": 200.0,
                    "cg_x_m": 2.0,
                    "cg_y_m": 0.0,
                    "cg_z_m": 0.0,
                    "inertia_kgm2": [80.0, 80.0, 80.0],
                },
            }
        )

    def _make_request_with_propulsion_override(self):
        return self._make_minimal_request(
            propulsion_override={
                "kind": "liquid",
                "propellant_mass_kg": 100.0,
                "thrust_misalignment_pitch_deg": 0.0,
                "thrust_misalignment_yaw_deg": 0.0,
                "liquid": {
                    "nominal_thrust_sl_N": 4500.0,
                    "nominal_thrust_vac_N": 5000.0,
                    "isp_sl_s": 240.0,
                    "isp_vac_s": 260.0,
                },
            }
        )

    # ── CG lateral / vertical apply ────────────────────────────────────
    def test_cg_lateral_applies_with_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_mass_override()
        before = req.mass_override.wet.cg_y_m
        applied, _ = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cg_offset_lateral_sigma_m=0.02), trial_seed=42
        )
        after = req.mass_override.wet.cg_y_m
        assert "cg_offset_lateral" in applied
        assert abs(after - before) > 1e-12

    def test_cg_vertical_applies_with_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_mass_override()
        before = req.mass_override.wet.cg_z_m
        applied, _ = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cg_offset_vertical_sigma_m=0.02), trial_seed=42
        )
        after = req.mass_override.wet.cg_z_m
        assert "cg_offset_vertical" in applied
        assert abs(after - before) > 1e-12

    def test_cg_lateral_skips_without_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cg_offset_lateral_sigma_m=0.02), trial_seed=42
        )
        assert "cg_offset_lateral" in skipped
        assert "cg_offset_lateral" not in applied

    def test_cg_vertical_skips_without_mass_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req, schemas.MCDispersions(cg_offset_vertical_sigma_m=0.02), trial_seed=42
        )
        assert "cg_offset_vertical" in skipped

    def test_cg_dispersion_clamps_to_envelope(self):
        from m13_py.server import schemas
        app = _load_app()
        for seed in range(30):
            req = self._make_request_with_mass_override()
            app._apply_mc_dispersions(
                req,
                schemas.MCDispersions(cg_offset_lateral_sigma_m=0.1),
                trial_seed=seed,
            )
            assert -0.5 <= req.mass_override.wet.cg_y_m <= 0.5

    # ── Thrust misalignment apply ──────────────────────────────────────
    def test_thrust_misalign_pitch_applies_with_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_propulsion_override()
        before = req.propulsion_override.thrust_misalignment_pitch_deg
        applied, _ = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(thrust_misalignment_pitch_sigma_deg=0.3),
            trial_seed=42,
        )
        after = req.propulsion_override.thrust_misalignment_pitch_deg
        assert "thrust_misalignment_pitch" in applied
        assert abs(after - before) > 1e-12

    def test_thrust_misalign_yaw_applies_with_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_request_with_propulsion_override()
        before = req.propulsion_override.thrust_misalignment_yaw_deg
        applied, _ = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(thrust_misalignment_yaw_sigma_deg=0.3),
            trial_seed=42,
        )
        after = req.propulsion_override.thrust_misalignment_yaw_deg
        assert "thrust_misalignment_yaw" in applied
        assert abs(after - before) > 1e-12

    def test_thrust_misalign_skips_without_propulsion_override(self):
        from m13_py.server import schemas
        app = _load_app()
        req = self._make_minimal_request()
        applied, skipped = app._apply_mc_dispersions(
            req,
            schemas.MCDispersions(
                thrust_misalignment_pitch_sigma_deg=0.3,
                thrust_misalignment_yaw_sigma_deg=0.3,
            ),
            trial_seed=42,
        )
        assert "thrust_misalignment_pitch" in skipped
        assert "thrust_misalignment_yaw" in skipped

    def test_thrust_misalignment_clamps_to_two_degrees(self):
        from m13_py.server import schemas
        app = _load_app()
        for seed in range(30):
            req = self._make_request_with_propulsion_override()
            app._apply_mc_dispersions(
                req,
                schemas.MCDispersions(thrust_misalignment_pitch_sigma_deg=1.0),
                trial_seed=seed,
            )
            assert -2.0 <= req.propulsion_override.thrust_misalignment_pitch_deg <= 2.0


# ════════════════════════════════════════════════════════════════════════════
# Determinism + cross-correlation independence (Rule #20 D3-A)
# ════════════════════════════════════════════════════════════════════════════
class TestDeterminism:
    def test_same_seed_same_perturbation(self):
        from m13_py.server import schemas
        app = _load_app()
        disp = schemas.MCDispersions(
            cg_offset_lateral_sigma_m=0.02,
            cg_offset_vertical_sigma_m=0.02,
            thrust_misalignment_pitch_sigma_deg=0.3,
            thrust_misalignment_yaw_sigma_deg=0.3,
        )
        def _build():
            return schemas.RunRequest.model_validate({
                "preset": "single_stage_tactical",
                "duration": 5.0,
                "mass_override": {
                    "wet": {
                        "mass_kg": 500.0, "cg_x_m": 2.5, "cg_y_m": 0.0, "cg_z_m": 0.0,
                        "inertia_kgm2": [100.0, 100.0, 100.0],
                    },
                    "dry": {
                        "mass_kg": 200.0, "cg_x_m": 2.0, "cg_y_m": 0.0, "cg_z_m": 0.0,
                        "inertia_kgm2": [80.0, 80.0, 80.0],
                    },
                },
                "propulsion_override": {
                    "kind": "liquid",
                    "propellant_mass_kg": 100.0,
                    "thrust_misalignment_pitch_deg": 0.0,
                    "thrust_misalignment_yaw_deg": 0.0,
                    "liquid": {
                        "nominal_thrust_sl_N": 4500.0,
                        "nominal_thrust_vac_N": 5000.0,
                        "isp_sl_s": 240.0,
                        "isp_vac_s": 260.0,
                    },
                },
            })
        a, b = _build(), _build()
        app._apply_mc_dispersions(a, disp, trial_seed=777)
        app._apply_mc_dispersions(b, disp, trial_seed=777)
        assert a.mass_override.wet.cg_y_m == b.mass_override.wet.cg_y_m
        assert a.mass_override.wet.cg_z_m == b.mass_override.wet.cg_z_m
        assert (a.propulsion_override.thrust_misalignment_pitch_deg
                == b.propulsion_override.thrust_misalignment_pitch_deg)
        assert (a.propulsion_override.thrust_misalignment_yaw_deg
                == b.propulsion_override.thrust_misalignment_yaw_deg)

    def test_new_sigmas_independent_of_founding_six(self):
        """Adding a Phase 17 LN sigma must NOT alter wind sub-RNG output."""
        from m13_py.server import schemas
        app = _load_app()
        # Trial 1: founding wind only
        req1 = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical", "duration": 5.0,
        })
        app._apply_mc_dispersions(
            req1, schemas.MCDispersions(wind_sigma_mps=3.0), trial_seed=42,
        )
        wind_only = list(req1.wind_ned)

        # Trial 2: wind + Phase 17 LN sigmas
        req2 = schemas.RunRequest.model_validate({
            "preset": "single_stage_tactical", "duration": 5.0,
        })
        app._apply_mc_dispersions(
            req2,
            schemas.MCDispersions(
                wind_sigma_mps=3.0,
                cg_offset_lateral_sigma_m=0.02,
                thrust_misalignment_pitch_sigma_deg=0.3,
            ),
            trial_seed=42,
        )
        assert wind_only == list(req2.wind_ned)


# ════════════════════════════════════════════════════════════════════════════
# pybind smoke test — set_thrust_misalignment exists + accepts angles
# ════════════════════════════════════════════════════════════════════════════
def test_simulator_has_set_thrust_misalignment_binding():
    import m13_py
    sim_cls = m13_py.sim.Simulator
    assert hasattr(sim_cls, "set_thrust_misalignment")
    assert hasattr(sim_cls, "thrust_misalignment_pitch_rad")
    assert hasattr(sim_cls, "thrust_misalignment_yaw_rad")


# J-MC.15.THRUST-MOMENT-ARM — pybind smoke test for nozzle station setter
# ════════════════════════════════════════════════════════════════════════════
def test_simulator_has_set_nozzle_station_m_binding():
    import m13_py
    sim_cls = m13_py.sim.Simulator
    assert hasattr(sim_cls, "set_nozzle_station_m")
    assert hasattr(sim_cls, "nozzle_station_m")
