from __future__ import annotations

import pytest

from m13_py.server.gnc_config import GncDiscreteCommandsConfig
from m13_py.server.presets import (
    RocketPreset,
    StagePreset,
    _apply_gnc_discrete_commands,
    _mass_properties,
    get_preset,
)
from m13_py.server.reference_trajectory import (
    ReferenceTrajectoryGenerateRequest,
    _design_run_request,
    _resolve_generation_gnc_defaults,
)
from m13_py.server.schemas import GuidanceParams, RunRequest


def _two_stage_preset() -> RocketPreset:
    booster = StagePreset(
        name="booster",
        mass_dry=20.0,
        mass_propellant=10.0,
        burn_time_s=23.55,
    )
    sustainer = StagePreset(
        name="sustainer",
        mass_dry=8.0,
        mass_propellant=2.0,
        burn_time_s=4.0,
    )
    return RocketPreset(
        name="test-two-stage",
        description="fixture",
        mass_dry=28.0,
        mass_propellant=12.0,
        burn_time_s=23.55,
        stages=[booster, sustainer],
    )


def _m397_commands() -> dict[str, object]:
    return {
        "schemaVersion": "m13.gnc-discrete-commands.v2",
        "transitions": [
            {
                "stageNumber": 1,
                "separationTrigger": "condition_set",
                "conditions": {
                    "operator": "any",
                    "minimumStageElapsedS": 5.0,
                    "dynamicPressureBelowPa": 3000.0,
                    "elapsedTimeAtLeastS": 80.0,
                    "verticalVelocityBelowMS": 0.0,
                    "burnoutEnabled": False,
                },
                "sequence": {
                    "stopControlToBeltS": 0.03,
                    "beltToPushS": 0.05,
                    "pushToSeparationS": 0.0,
                },
                "ignitionDelayS": 0.226,
            }
        ],
    }


def test_run_request_accepts_typed_gnc_discrete_commands() -> None:
    request = RunRequest.model_validate(
        {"gnc_discrete_commands": _m397_commands()}
    )

    assert isinstance(
        request.gnc_discrete_commands,
        GncDiscreteCommandsConfig,
    )
    assert request.gnc_discrete_commands.transitions[0].stage_number == 1


def test_gnc_commands_overlay_catalog_stage_policy_without_stage_override() -> None:
    base = _two_stage_preset()

    projected = _apply_gnc_discrete_commands(base, _m397_commands())

    # Vehicle/catalog physics is unchanged.
    assert projected.stages[0].burn_time_s == 23.55
    assert projected.stages[0].mass_dry == 20.0
    # GNC owns the logical request and next-stage ignition clock.
    assert projected.stages[0].gnc_separation_logic == {
        "minimum_stage_elapsed_s": 5.0,
        "dynamic_pressure_below_pa": 3000.0,
        "elapsed_time_at_least_s": 80.0,
        "vertical_velocity_below_m_s": 0.0,
        "burnout_enabled": False,
        "stop_control_to_belt_s": 0.03,
        "belt_to_push_s": 0.05,
        "push_to_separation_s": 0.0,
    }
    assert projected.stages[1].ignition_delay_s == 0.226


def test_gnc_commands_fail_loud_on_vehicle_topology_mismatch() -> None:
    single_stage = _two_stage_preset()
    single_stage = RocketPreset(
        **{
            **single_stage.__dict__,
            "stages": [single_stage.stages[0]],
        }
    )

    with pytest.raises(ValueError, match="Vehicle physics contains 1"):
        _apply_gnc_discrete_commands(single_stage, _m397_commands())


def test_reference_generator_forwards_gnc_boundary_authority() -> None:
    request = ReferenceTrajectoryGenerateRequest.model_validate(
        {
            "rocket_id": "rocket_canard_warhead_mex397",
            "gnc_discrete_commands": _m397_commands(),
        }
    )

    run = _design_run_request(
        req=request,
        context={
            "launch": {
                "altitude_m": 0.0,
                "latitude_deg": 0.0,
                "longitude_deg": 0.0,
            },
            "round_earth_gravity_model": "wgs84_j2",
            "enable_high_mach_corrections": False,
            "reference_authoring_cp_shift_m": 0.0,
            "reference_stage_separation_compatibility": None,
            "target": {
                "azimuth_deg": 0.0,
                "altitude_hae_m": 0.0,
            },
            "target_position_ned_m": [1000.0, 0.0, 0.0],
        },
        guidance_params=GuidanceParams(),
        launch_pitch_deg=70.0,
        launch_heading_deg=0.0,
        duration_s=100.0,
        reference_design_phase="choice3_open_plant_authoring",
        direct_open_physics=True,
    )

    assert run.gnc_discrete_commands is not None
    transition = run.gnc_discrete_commands.transitions[0]
    assert transition.conditions is not None
    assert transition.conditions.elapsed_time_at_least_s == 80.0
    assert transition.conditions.burnout_enabled is False


def test_reference_generator_materializes_system_gnc_default_when_omitted() -> None:
    request = ReferenceTrajectoryGenerateRequest.model_validate(
        {"rocket_id": "rocket_canard_warhead_mex397"}
    )

    resolved = _resolve_generation_gnc_defaults(request)

    assert resolved.gnc_discrete_commands is not None
    assert len(resolved.gnc_discrete_commands.transitions) == 1
    transition = resolved.gnc_discrete_commands.transitions[0]
    assert transition.stage_number == 1
    assert transition.conditions is not None
    assert transition.conditions.dynamic_pressure_below_pa == 3000.0
    assert transition.ignition_delay_s == 0.226


def test_reference_generator_preserves_explicit_gnc_commands() -> None:
    request = ReferenceTrajectoryGenerateRequest.model_validate(
        {
            "rocket_id": "rocket_canard_warhead_mex397",
            "gnc_discrete_commands": _m397_commands(),
        }
    )

    assert _resolve_generation_gnc_defaults(request) is request


def test_m397_runtime_does_not_fall_back_to_booster_burnout() -> None:
    preset = _apply_gnc_discrete_commands(
        get_preset("rocket_canard_warhead_mex397"),
        _m397_commands(),
    )
    mass = _mass_properties(preset)

    # Booster burnout alone is not an authored separation condition.
    assert mass.pending_separation_stage_index(23.55, 4000.0, 100.0) == -1
    # The recovered M397 condition latches when qbar drops below 3000 Pa,
    # then preserves the 0.03 + 0.05 s belt/push command sequence.
    assert mass.pending_separation_stage_index(75.57, 2999.0, 100.0) == -1
    assert mass.pending_separation_stage_index(75.649, 2999.0, 100.0) == -1
    assert mass.pending_separation_stage_index(75.65, 2999.0, 100.0) == 0
