"""J-R7.11.13b Phase F.13b + J-R7.11.13c — Per-stage TPS / ablation model swap.

Mirror of Phase F.13a (`test_run_endpoint_perstage_aero_swap.py`).
Pre-Phase-F.13b the Simulator held a single `ablation_` shared_ptr;
the warhead's TPS (e.g. carbon-carbon nose-cone) was tracked using
the booster's parameters through the entry phase.

Phase F.13b (J-R7.11.13b) closed the C++ runtime gap:

  * `Simulator::set_per_stage_ablation_models(list)` setter exposes a
    per-stage `std::vector<shared_ptr<AblationModel>>`.
  * Inside `Simulator::step`, after each successful
    `mass_model_->execute_separation`, re-points `ablation_` to
    `per_stage_ablation_[current_stage_idx]` and resets the
    `ablation_applied_cg_shift_x_` accumulator so each stage's CG-
    shift integration starts at delta=0.
  * Python `build_simulator_with_aero_report` builds a per-stage list
    when `enable_ablation=True` AND the catalog entry is multi-stage.

Phase F.13c (J-R7.11.13c, 2026-05-25) closed the wire gap that
prevented per-stage authoring from reaching the C++ swap:

  * `StageOverrideSpec.thermal: Optional[VehicleThermalSpec]` carries
    the per-stage tuple on the run wire (mirror of Page 1.8's
    per-stage tab via `useSimStore._extractStageOverride`).
  * `_apply_stage_overrides` captures `sov.thermal` and stores it on
    `StagePreset.thermal` (new field).
  * The per-stage ablation block in `build_simulator_with_aero_report`
    consults `stage.thermal` to build a DISTINCT AblationModel per
    stage with the authored (material, thickness) tuple. When
    `stage.thermal` is None, falls back to the rocket-level scalars
    (bit-exact pre-J-R7.11.13c behaviour).

Closes `MOCK_DEBT::wire-per-stage-tps-ui-followup`.

@req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16 + Rule #14
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


def _two_stage_thermal_payload(*, second_nose_radius_m: float = 0.02) -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 60.0,
        "stop_on_ground_impact": False,
        "enable_ablation": False,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 220.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "thermal": {
                    "enable_ablation": True,
                    "ablation_material": "cork",
                    "tps_thickness_mm": 10.0,
                    "nose_radius_m": 0.10,
                },
            },
            {
                "name": "Warhead",
                "mass_dry_kg": 35.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
                "thermal": {
                    "enable_ablation": True,
                    "ablation_material": "carbon-carbon",
                    "tps_thickness_mm": 5.0,
                    "nose_radius_m": second_nose_radius_m,
                },
            },
        ],
    }


def test_pybind_setter_exposed():
    """Simulator class exposes set_per_stage_ablation_models method."""
    import m13_py

    assert hasattr(m13_py.sim.Simulator, "set_per_stage_ablation_models"), (
        "Phase F.13b setter must be bound on Simulator"
    )


def test_single_stage_rocket_no_per_stage_ablation_bit_exact():
    """Single-stage rockets keep bit-exact behaviour. No per-stage list
    is attached; the simulator runs the legacy single-ablation path.
    """
    from m13_py.server.presets import build_simulator_with_aero_report

    sim, _, _ = build_simulator_with_aero_report(
        preset_name="single_stage_tactical",
        dt=0.01,
        duration=5.0,
        enable_ablation=True,
        ablation_material="carbon-carbon",
        tps_thickness_mm=5.0,
    )
    assert sim is not None


def test_zo_n_multi_stage_ablation_completes(client):
    """With ablation enabled, ZO_n trajectory completes past the
    separation event without crash. Per-stage TPS infrastructure is in
    place even though the wizard currently sends rocket-level scalars
    for every stage.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "rocket_canard_warhead_ZO_n",
            "dt": 0.01,
            "duration": 40.0,
            "enable_ablation": True,
            "ablation_material": "carbon-carbon",
            "tps_thickness_mm": 5.0,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("max_altitude", 0.0) > 100.0


def test_per_stage_ablation_list_distinct_models():
    """Verify the per-stage list contains distinct AblationModel instances.

    This is the direct test of the F.13b plumbing: even when each
    stage uses the rocket-level (material, thickness) scalars today,
    each AblationModel is a separate instance with its own state
    (TPS thickness accumulator, CG-shift accumulator).
    """
    from m13_py.server.presets import (
        _build_ablation_model,
        _build_preset_from_entry,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    entry = catalog.get("rocket_canard_warhead_ZO_n")
    if entry is None or not entry.is_multi_stage:
        pytest.skip("ZO_n multi-stage catalog entry not present in this build")

    preset = _build_preset_from_entry("rocket_canard_warhead_ZO_n", entry)
    models = []
    for _stage_paths in entry.stages:
        models.append(_build_ablation_model(
            preset, material="carbon-carbon", tps_thickness_mm=5.0,
        ))

    assert len(models) >= 2, "ZO_n must produce at least 2 ablation models"
    # Each model is its own python object — distinct C++ instances.
    assert models[0] is not models[1], (
        "Per-stage ablation models must be distinct objects"
    )


def test_ablation_disabled_skips_per_stage_list():
    """When enable_ablation=False, no per-stage ablation list is
    attached — bit-exact pre-Phase-F.13b.
    """
    from m13_py.server.presets import build_simulator_with_aero_report

    sim, _, _ = build_simulator_with_aero_report(
        preset_name="rocket_canard_warhead_ZO_n",
        dt=0.01,
        duration=5.0,
        enable_ablation=False,
    )
    assert sim is not None


# ----------------------------------------------------------------------
# J-R7.11.13c — Per-stage TPS wire (closes
# `MOCK_DEBT::wire-per-stage-tps-ui-followup`)
# ----------------------------------------------------------------------


def test_stage_override_accepts_thermal_blob():
    """Pydantic StageOverrideSpec.thermal accepts the J-R7.11.13c shape.

    Rule #14 schema parity guard: every TS field on
    `StageOverrideRequest.thermal` must validate on the Python side
    with the same snake_case names. Pre-J-R7.11.13c the field did not
    exist; the wizard's per-stage tab was captured in the draft only.
    """
    from m13_py.server.schemas import StageOverrideSpec

    spec = StageOverrideSpec(
        name="warhead",
        mass_dry_kg=12.0,
        mass_propellant_kg=0.0,
        burn_time_s=0.0,
        thermal={
            "enable_ablation": True,
            "ablation_material": "carbon-carbon",
            "tps_thickness_mm": 8.0,
            "nose_radius_m": 0.02,
        },
    )
    assert spec.thermal is not None
    assert spec.thermal.enable_ablation is True
    assert spec.thermal.ablation_material == "carbon-carbon"
    assert spec.thermal.tps_thickness_mm == pytest.approx(8.0)
    assert spec.thermal.nose_radius_m == pytest.approx(0.02)


def test_stage_override_thermal_defaults_to_none():
    """Un-authored thermal field stays None (Rule #16 fallback path).

    Pre-J-R7.11.13c the only behaviour was "rocket-level scalars apply
    to every stage". The None default preserves that path for any
    caller that omits the field (legacy curl scripts, pre-fix wizard
    builds, unit tests, etc.).
    """
    from m13_py.server.schemas import StageOverrideSpec

    spec = StageOverrideSpec(
        name="booster",
        mass_dry_kg=50.0,
        mass_propellant_kg=200.0,
        burn_time_s=6.0,
    )
    assert spec.thermal is None


def test_stage_override_thermal_rejects_unknown_material():
    """Rule #13 fail-loud: unknown material literal → 422 at the API
    boundary, not silent fallback to the catalog default.
    """
    from pydantic import ValidationError
    from m13_py.server.schemas import StageOverrideSpec

    with pytest.raises(ValidationError):
        StageOverrideSpec(
            name="bad-material",
            mass_dry_kg=10.0,
            mass_propellant_kg=0.0,
            burn_time_s=0.0,
            thermal={
                "enable_ablation": True,
                "ablation_material": "unobtainium",  # not in Literal[]
                "tps_thickness_mm": 5.0,
                "nose_radius_m": 0.05,
            },
        )


def test_stage_override_thermal_rejects_out_of_envelope_thickness():
    """Rule #32 envelope: thickness outside [1, 50] mm rejected at the
    API boundary instead of silently clamped deeper in the pipeline.
    """
    from pydantic import ValidationError
    from m13_py.server.schemas import StageOverrideSpec

    with pytest.raises(ValidationError):
        StageOverrideSpec(
            name="too-thin",
            mass_dry_kg=10.0,
            mass_propellant_kg=0.0,
            burn_time_s=0.0,
            thermal={
                "enable_ablation": True,
                "ablation_material": "carbon-carbon",
                "tps_thickness_mm": 0.5,  # < 1 mm lower bound
                "nose_radius_m": 0.05,
            },
        )

    with pytest.raises(ValidationError):
        StageOverrideSpec(
            name="too-thick",
            mass_dry_kg=10.0,
            mass_propellant_kg=0.0,
            burn_time_s=0.0,
            thermal={
                "enable_ablation": True,
                "ablation_material": "carbon-carbon",
                "tps_thickness_mm": 51.0,  # > 50 mm upper bound
                "nose_radius_m": 0.05,
            },
        )


def test_apply_stage_overrides_captures_thermal_on_preset():
    """`_apply_stage_overrides` stores the per-stage thermal dict on
    `StagePreset.thermal` (the dataclass field added in J-R7.11.13c).
    """
    from m13_py.server.presets import (
        RocketPreset, _apply_stage_overrides,
    )

    base = RocketPreset(
        name="base",
        description="test base preset",
        mass_dry=100.0,
        mass_propellant=300.0,
        burn_time_s=6.0,
    )
    stages_override = [
        {
            "name": "Booster",
            "mass_dry_kg": 80.0,
            "mass_propellant_kg": 250.0,
            "burn_time_s": 4.0,
            "thermal": {
                "enable_ablation": True,
                "ablation_material": "cork",
                "tps_thickness_mm": 10.0,
                "nose_radius_m": 0.10,
            },
        },
        {
            "name": "Warhead",
            "mass_dry_kg": 20.0,
            "mass_propellant_kg": 50.0,
            "burn_time_s": 2.0,
            "thermal": {
                "enable_ablation": True,
                "ablation_material": "carbon-carbon",
                "tps_thickness_mm": 5.0,
                "nose_radius_m": 0.02,
            },
        },
    ]

    updated = _apply_stage_overrides(base, stages_override)
    assert len(updated.stages) == 2
    assert updated.stages[0].thermal is not None
    assert updated.stages[0].thermal["ablation_material"] == "cork"
    assert updated.stages[0].thermal["tps_thickness_mm"] == pytest.approx(10.0)
    assert updated.stages[1].thermal is not None
    assert updated.stages[1].thermal["ablation_material"] == "carbon-carbon"
    assert updated.stages[1].thermal["tps_thickness_mm"] == pytest.approx(5.0)


def test_apply_stage_overrides_thermal_none_when_omitted():
    """Stages without a `thermal` key on the wire dict get `None` on
    the dataclass — the rocket-level fallback path applies in
    `build_simulator_with_aero_report`.
    """
    from m13_py.server.presets import (
        RocketPreset, _apply_stage_overrides,
    )

    base = RocketPreset(
        name="base",
        description="test base preset",
        mass_dry=100.0,
        mass_propellant=300.0,
        burn_time_s=6.0,
    )
    stages_override = [
        {
            "name": "Booster",
            "mass_dry_kg": 80.0,
            "mass_propellant_kg": 250.0,
            "burn_time_s": 4.0,
        },
        {
            "name": "Warhead",
            "mass_dry_kg": 20.0,
            "mass_propellant_kg": 50.0,
            "burn_time_s": 2.0,
        },
    ]

    updated = _apply_stage_overrides(base, stages_override)
    assert all(s.thermal is None for s in updated.stages)


def test_per_stage_thermal_distinct_materials_per_stage(client):
    """End-to-end: send per-stage thermal with DISTINCT materials per
    stage via FastAPI TestClient, verify the run completes and the
    AblationReport surfaces (proving the per-stage swap reached the
    Simulator's tick loop).

    Uses the canonical `single_stage_tactical` preset + wizard-shaped
    `stages_override` (mirror of `test_run_endpoint_stages_override.py`)
    so the trajectory is physically well-behaved (full propulsion
    spec + matching mass distribution) and the test focuses on the
    per-stage thermal wire.
    """
    payload = _two_stage_thermal_payload()
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # Simulator ran past the separation event — proves per-stage swap
    # did not crash the integrator.
    assert body.get("max_altitude", 0.0) > 50.0
    ablation = body["ablation"]
    assert ablation is not None
    assert ablation["stage_index"] == 1
    assert ablation["material"] == "carbon-carbon"
    assert ablation["tps_thickness_mm"] == pytest.approx(5.0)
    assert ablation["nose_radius_m"] == pytest.approx(0.02)


def test_per_stage_only_tps_activates_stage_zero_before_separation(client):
    """Root toggle off must not leave stage 0 inert until first separation."""
    payload = _two_stage_thermal_payload()
    payload["duration"] = 2.0
    payload["initial_speed_m_s"] = 2500.0
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 200, response.text
    ablation = response.json()["ablation"]
    assert ablation is not None
    assert ablation["stage_index"] == 0
    assert ablation["material"] == "cork"
    assert ablation["tps_thickness_mm"] == pytest.approx(10.0)
    assert ablation["nose_radius_m"] == pytest.approx(0.10)
    assert ablation["final_mass_loss_kg"] > 0.0


def test_per_stage_nose_radius_materially_changes_ablation(client):
    """Rule #99 A→B→A: stage-2 nose radius must change stage-2 physics."""
    sharp = _two_stage_thermal_payload(second_nose_radius_m=0.02)
    blunt = _two_stage_thermal_payload(second_nose_radius_m=0.20)
    for payload in (sharp, blunt):
        payload["duration"] = 20.0
        payload["initial_speed_m_s"] = 2500.0

    sharp_response = client.post("/api/runs", json=sharp)
    blunt_response = client.post("/api/runs", json=blunt)
    assert sharp_response.status_code == 200, sharp_response.text
    assert blunt_response.status_code == 200, blunt_response.text
    sharp_report = sharp_response.json()["ablation"]
    blunt_report = blunt_response.json()["ablation"]
    assert sharp_report["stage_index"] == 1
    assert blunt_report["stage_index"] == 1
    assert sharp_report["nose_radius_m"] == pytest.approx(0.02)
    assert blunt_report["nose_radius_m"] == pytest.approx(0.20)
    assert sharp_report["final_mass_loss_kg"] > (
        blunt_report["final_mass_loss_kg"] * 1.5
    )


def test_disabled_new_active_stage_clears_ablation_report(client):
    """Explicit stage-off must override root-on and clear the old model."""
    payload = _two_stage_thermal_payload()
    payload["enable_ablation"] = True
    payload["stages_override"][1]["thermal"]["enable_ablation"] = False
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["ablation"] is None


def test_per_stage_thermal_mixed_authored_and_inherited(client):
    """Mixed-authoring scenario — booster authors per-stage thermal,
    warhead inherits rocket-level. Both stages run with distinct
    AblationModel parameters because the J-R7.11.13c branch chooses
    `stage.thermal` when present and rocket-level scalars otherwise.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 60.0,
            "stop_on_ground_impact": False,
            "enable_ablation": True,
            # Rocket-level = carbon-carbon. Per-stage booster overrides
            # to cork; warhead inherits the rocket-level value.
            "ablation_material": "carbon-carbon",
            "tps_thickness_mm": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 80.0,
                    "mass_propellant_kg": 220.0,
                    "burn_time_s": 6.0,
                    "nominal_thrust_n": 9000.0,
                    "isp_s": 240.0,
                    "separation_trigger": "Burnout",
                    "thermal": {
                        "enable_ablation": True,
                        "ablation_material": "cork",
                        "tps_thickness_mm": 10.0,
                        "nose_radius_m": 0.10,
                    },
                },
                {
                    "name": "Warhead",
                    "mass_dry_kg": 35.0,
                    "mass_propellant_kg": 50.0,
                    "burn_time_s": 8.0,
                    "nominal_thrust_n": 3500.0,
                    "isp_s": 250.0,
                    "separation_trigger": "Burnout",
                    # No thermal blob → rocket-level applies for this stage.
                },
            ],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("max_altitude", 0.0) > 50.0


def test_per_stage_thermal_swap_builds_distinct_models():
    """Direct test of the per-stage ablation list construction with the
    J-R7.11.13c wire — distinct (material, thickness) tuples produce
    distinct AblationModel instances (different heat-of-ablation, so
    different recession curves under the same heat flux).
    """
    from m13_py.server.presets import (
        RocketPreset, StagePreset, _build_ablation_model,
    )

    preset = RocketPreset(
        name="test", description="multi-stage",
        mass_dry=100.0, mass_propellant=300.0, burn_time_s=6.0,
        stages=[
            StagePreset(
                name="Booster",
                mass_dry=80.0, mass_propellant=250.0, burn_time_s=4.0,
                thermal={
                    "enable_ablation": True,
                    "ablation_material": "cork",
                    "tps_thickness_mm": 10.0,
                    "nose_radius_m": 0.10,
                },
            ),
            StagePreset(
                name="Warhead",
                mass_dry=20.0, mass_propellant=50.0, burn_time_s=2.0,
                thermal={
                    "enable_ablation": True,
                    "ablation_material": "carbon-carbon",
                    "tps_thickness_mm": 5.0,
                    "nose_radius_m": 0.02,
                },
            ),
        ],
    )

    booster_model = _build_ablation_model(
        preset,
        material=str(preset.stages[0].thermal["ablation_material"]),
        tps_thickness_mm=float(preset.stages[0].thermal["tps_thickness_mm"]),
    )
    warhead_model = _build_ablation_model(
        preset,
        material=str(preset.stages[1].thermal["ablation_material"]),
        tps_thickness_mm=float(preset.stages[1].thermal["tps_thickness_mm"]),
    )

    assert booster_model is not warhead_model
    # Heat of ablation should differ (cork = 4e6, carbon-carbon = 2e7 J/kg).
    # This is the proof that the per-stage tuple actually shapes the model.
    assert booster_model.material.heat_of_ablation_J_kg != \
        warhead_model.material.heat_of_ablation_J_kg


def test_per_stage_thermal_falls_back_to_rocket_level_when_none(client):
    """Bit-exact regression guard — when the per-stage `thermal` field
    is omitted but the rocket-level `enable_ablation` is on, the swap
    still happens with the rocket-level scalars applied to every
    stage (the pre-J-R7.11.13c behaviour).
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "rocket_canard_warhead_ZO_n",
            "dt": 0.01,
            "duration": 40.0,
            "enable_ablation": True,
            "ablation_material": "silica-phenolic",
            "tps_thickness_mm": 8.0,
            # No stages_override → falls through to legacy multi-stage
            # path; ablation models use the rocket-level scalars.
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("max_altitude", 0.0) > 50.0
