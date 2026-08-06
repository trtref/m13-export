"""End-to-end contract tests for explicit multi-stage mass meaning."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from m13_py.server import presets
from m13_py.server._run_vehicle_binding import apply_signed_vehicle_to_request
from m13_py.server.schemas import RunRequest
from m13_py.server.vehicles import _catalog_rocket_draft_seed


CATALOG = (
    Path(__file__).resolve().parents[2]
    / "web"
    / "public"
    / "data"
    / "rocket_models"
)


def _stage(name: str, dry: float, propellant: float) -> dict:
    return {
        "name": name,
        "mass_dry_kg": dry,
        "mass_propellant_kg": propellant,
        "burn_time_s": 1.0 if propellant > 0.0 else 0.0,
    }


def test_every_multistage_catalog_declares_mass_semantics() -> None:
    for manifest in sorted(CATALOG.glob("*/rocket_properties.yaml")):
        raw = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        if len(raw.get("stages") or []) > 1:
            assert raw.get("stage_mass_semantics") in {
                "component_stack",
                "configuration_snapshots",
            }, manifest


@pytest.mark.parametrize(
    "rocket_id",
    [
        "asmp_lite",
        "exocet_mm40_lite",
        "jeh_2_s",
        "rocket_canard_warhead_raj",
        "x43_lite",
        "dart_lite",
    ],
)
def test_catalog_initial_mass_matches_declared_semantics(rocket_id: str) -> None:
    preset = presets.get_preset(rocket_id)
    model = presets._mass_properties(preset)
    expected = (
        preset.stages[0].mass_dry + preset.stages[0].mass_propellant
        if preset.stage_mass_semantics == "configuration_snapshots"
        else sum(s.mass_dry + s.mass_propellant for s in preset.stages)
    )
    assert model.get_mass(0.0) == pytest.approx(expected)
    assert preset.mass_dry + preset.mass_propellant == pytest.approx(expected)


def test_isolated_aero_configuration_no_longer_claims_snapshot_sequence() -> None:
    preset = presets.get_preset("rocket_canard_warhead_raj")
    assert preset.stage_mass_semantics == "configuration_snapshots"
    assert len(preset.stages) == 2

    warhead = presets._stage_aero_preset(preset, 1)

    assert len(warhead.stages) == 1
    assert warhead.stages[0].name == "warhead"
    assert warhead.stage_mass_semantics == "component_stack"
    # Selecting a stage-local coefficient contract must not mutate the
    # parent vehicle's transition semantics.
    assert preset.stage_mass_semantics == "configuration_snapshots"
    assert len(preset.stages) == 2


def test_no_catalog_separation_can_increase_mass() -> None:
    for manifest in sorted(CATALOG.glob("*/rocket_properties.yaml")):
        raw = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        if len(raw.get("stages") or []) < 2:
            continue
        preset = presets.get_preset(manifest.parent.name)
        model = presets._mass_properties(preset)
        event_time = 0.0
        for stage in preset.stages[:-1]:
            event_time += max(0.0, stage.burn_time_s)
            before = model.get_mass(event_time)
            assert model.execute_separation(event_time), manifest
            after = model.get_mass(event_time)
            assert after <= before + 1e-9, (
                manifest,
                stage.name,
                before,
                after,
            )


def test_two_operator_stages_default_to_additive_components() -> None:
    request = RunRequest(
        stages_override=[
            _stage("booster", 80.0, 220.0),
            _stage("sustainer", 35.0, 50.0),
        ]
    )
    assert request.stage_mass_semantics == "component_stack"
    rebuilt = presets._apply_stage_overrides(
        presets.get_preset("Qabthah1"),
        [stage.model_dump() for stage in request.stages_override or []],
        request.stage_mass_semantics,
    )
    assert presets._mass_properties(rebuilt).get_mass(0.0) == pytest.approx(385.0)


def test_snapshot_sequence_that_creates_mass_is_rejected_at_wire() -> None:
    with pytest.raises(ValidationError, match="would increase vehicle mass"):
        RunRequest(
            stage_mass_semantics="configuration_snapshots",
            stages_override=[
                _stage("intact", 80.0, 20.0),
                _stage("remainder", 75.0, 10.0),
            ],
        )


def test_catalog_fork_displays_same_component_stack_mass_as_runtime() -> None:
    draft = _catalog_rocket_draft_seed("x43_lite", "X-43")
    assert draft.stage_mass_semantics == "component_stack"
    assert draft.mass_properties is not None
    assert draft.mass_properties.wet.mass_kg == pytest.approx(17_300.0)
    assert presets._mass_properties(presets.get_preset("x43_lite")).get_mass(
        0.0
    ) == pytest.approx(draft.mass_properties.wet.mass_kg)


def test_legacy_signed_catalog_draft_resolves_semantics_from_catalog_pin() -> None:
    draft = _catalog_rocket_draft_seed("jeh_2_s", "JEH")
    first = draft.stages[0]
    assert first.propulsion is not None
    edited_propulsion = first.propulsion.model_copy(
        update={"dry_mass_kg": first.propulsion.dry_mass_kg - 1.0}
    )
    edited_first = first.model_copy(update={"propulsion": edited_propulsion})
    legacy = draft.model_copy(
        update={
            "stage_mass_semantics": None,
            "stages": [edited_first, *draft.stages[1:]],
        }
    )

    effective = apply_signed_vehicle_to_request(RunRequest(), legacy)
    assert effective.stages_override is not None
    assert effective.stage_mass_semantics == "configuration_snapshots"
