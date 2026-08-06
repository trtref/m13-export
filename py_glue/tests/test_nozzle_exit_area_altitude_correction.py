"""J-PROP.NOZZLE-EXIT — explicit nozzle exit area drives thrust altitude correction.

Closes the gap where the solid-propulsion path hard-coded
``nozzle_exit_area_m2 = 0.0`` and ignored the authored
``stages[].solid.nozzle_exit_area_m2``, leaving every solid rocket's
thrust altitude-independent (constant from pad to apogee) while the value
on disk only ever reached the 3D viewer.

The fix makes the value an authored, first-class number that flows
end-to-end into the simulator's textbook correction

    F_alt = F_SL + (P_SL - P_amb) · A_exit

via three independent authoring paths:

  1. Catalog (``_build_stage_preset`` reads the on-disk ``solid`` block).
  2. Wizard run request (``StageOverrideSpec.nozzle_exit_area_m2`` →
     ``_apply_stage_overrides``).
  3. A direct ``StagePreset`` default of ``0.0`` so every hand-built
     fixture and any catalog rocket that omits the field stays
     byte-for-byte identical to the pre-fix constant-thrust path.

@req SR-PROP-WIRE-001 SR-PROP-WIRE-002
"""
from __future__ import annotations

import math

import pytest

from m13_py.server import presets
from m13_py.server.schemas import StageOverrideSpec

P_SL = 101325.0


def _thrust(prop, t: float, ambient_pressure: float) -> float:
    return prop.get_thrust(t, ambient_pressure).thrust


def test_catalog_solid_exit_area_drives_altitude_correction() -> None:
    """aim120 authors ``solid.nozzle_exit_area_m2 = 0.008`` ⇒ thrust gains
    exactly ``(P_SL - P_amb)·A_exit`` from sea level to vacuum."""
    preset = presets.get_preset("aim120_amraam_lite")
    assert preset.stages[0].nozzle_exit_area_m2 > 0.0

    prop, report = presets._build_propulsion(preset, None)
    a_exit = preset.stages[0].nozzle_exit_area_m2
    assert report.nozzle_exit_area_m2 == a_exit

    # Sample mid-burn (t=2 s sits in the flat region of the curve).
    f_sl = _thrust(prop, 2.0, P_SL)
    f_vac = _thrust(prop, 2.0, 0.0)
    assert f_vac > f_sl
    assert math.isclose(f_vac - f_sl, P_SL * a_exit, rel_tol=1e-6)


def test_zero_exit_area_is_bit_exact_constant_thrust() -> None:
    """A StagePreset that omits the field (default 0.0) ⇒ altitude
    correction stays DISABLED: thrust is identical at every ambient
    pressure (the pre-fix legacy behaviour)."""
    preset = presets.RocketPreset(
        name="fieldless",
        description="no authored exit area",
        mass_dry=10.0,
        mass_propellant=5.0,
        burn_time_s=4.0,
        thrust_times_s=[0.0, 0.2, 3.8, 4.0],
        thrust_profile_n=[0.0, 2000.0, 2000.0, 0.0],
    )
    assert preset.stages[0].nozzle_exit_area_m2 == 0.0

    prop, report = presets._build_propulsion(preset, None)
    assert report.nozzle_exit_area_m2 == 0.0
    # No pressure term ⇒ thrust is ambient-independent.
    assert _thrust(prop, 1.0, P_SL) == _thrust(prop, 1.0, 0.0)


def test_stage_override_exit_area_reaches_physics() -> None:
    """The wizard's Propulsion-composer value (on
    ``StageOverrideSpec.nozzle_exit_area_m2``) overrides the catalog and
    drives the correction."""
    base = presets.get_preset("aim120_amraam_lite")
    override = [
        {
            "name": "Booster",
            "mass_dry_kg": base.stages[0].mass_dry,
            "mass_propellant_kg": base.stages[0].mass_propellant,
            "burn_time_s": base.stages[0].burn_time_s,
            "nozzle_exit_area_m2": 0.02,
        }
    ]
    preset = presets._apply_stage_overrides(base, override)
    assert math.isclose(preset.stages[0].nozzle_exit_area_m2, 0.02)

    prop, _ = presets._build_propulsion(preset, None)
    f_sl = _thrust(prop, 2.0, P_SL)
    f_vac = _thrust(prop, 2.0, 0.0)
    assert math.isclose(f_vac - f_sl, P_SL * 0.02, rel_tol=1e-6)


def test_stage_override_inherits_catalog_when_omitted() -> None:
    """A partial override that omits the field inherits the catalog
    stage's authored value (changing only mass must not silently disable
    altitude correction)."""
    base = presets.get_preset("aim120_amraam_lite")
    catalog_area = base.stages[0].nozzle_exit_area_m2
    assert catalog_area > 0.0

    override = [
        {
            "name": "Booster",
            "mass_dry_kg": base.stages[0].mass_dry * 1.05,  # mass-only tweak
            "mass_propellant_kg": base.stages[0].mass_propellant,
            "burn_time_s": base.stages[0].burn_time_s,
            # nozzle_exit_area_m2 intentionally absent
        }
    ]
    preset = presets._apply_stage_overrides(base, override)
    assert preset.stages[0].nozzle_exit_area_m2 == catalog_area


def test_fork_authored_exit_pressure_reaches_pressure_thrust_term() -> None:
    """A fork-authored pressure is not display-only: it changes the same
    ``A_exit * (P_exit - P_ambient)`` term used by the solid runtime."""
    base = presets.get_preset("aim120_amraam_lite")
    common = {
        "name": "Booster",
        "mass_dry_kg": base.stages[0].mass_dry,
        "mass_propellant_kg": base.stages[0].mass_propellant,
        "burn_time_s": base.stages[0].burn_time_s,
        "nozzle_exit_area_m2": 0.02,
    }
    low_pressure = presets._apply_stage_overrides(
        base,
        [{**common, "nozzle_exit_pressure_pa": 70_000.0}],
    )
    high_pressure = presets._apply_stage_overrides(
        base,
        [{**common, "nozzle_exit_pressure_pa": 90_000.0}],
    )

    low_prop, _ = presets._build_propulsion(low_pressure, None)
    high_prop, _ = presets._build_propulsion(high_pressure, None)
    low_thrust = _thrust(low_prop, 2.0, 0.0)
    high_thrust = _thrust(high_prop, 2.0, 0.0)

    assert low_pressure.stages[0].nozzle_exit_pressure_pa == 70_000.0
    assert high_pressure.stages[0].nozzle_exit_pressure_pa == 90_000.0
    assert math.isclose(
        high_thrust - low_thrust,
        (90_000.0 - 70_000.0) * 0.02,
        rel_tol=1e-6,
    )


def test_fork_authored_nozzle_station_reaches_native_moment_arm() -> None:
    """The fork-authored station survives StageOverride reconstruction and is
    installed on the native simulator as the thrust-vector moment arm."""
    base = presets.get_preset("aim120_amraam_lite")
    override = [
        {
            "name": "Booster",
            "mass_dry_kg": base.stages[0].mass_dry,
            "mass_propellant_kg": base.stages[0].mass_propellant,
            "burn_time_s": base.stages[0].burn_time_s,
            "nozzle_exit_station_from_nose_m": 2.75,
        }
    ]

    rebuilt = presets._apply_stage_overrides(base, override)
    assert rebuilt.stages[0].nozzle_station_from_nose_m == 2.75

    sim, _, _ = presets.build_simulator_with_aero_report(
        "aim120_amraam_lite",
        stages_override=override,
    )
    assert math.isclose(sim.nozzle_station_m, 2.75)


def test_nozzle_authoring_fields_survive_real_stage_override_schema_payload() -> None:
    """Rule #14: the actual Pydantic run-wire model accepts and preserves the
    same two snake_case fields emitted by ``buildStagesOverride.ts``."""
    payload = {
        "name": "Booster",
        "mass_dry_kg": 10.0,
        "mass_propellant_kg": 5.0,
        "burn_time_s": 4.0,
        "nozzle_exit_pressure_pa": 81_234.0,
        "nozzle_exit_station_from_nose_m": 2.75,
    }

    parsed = StageOverrideSpec.model_validate(payload).model_dump()
    assert parsed["nozzle_exit_pressure_pa"] == 81_234.0
    assert parsed["nozzle_exit_station_from_nose_m"] == 2.75


def _solid_stage_override_payload() -> dict:
    return {
        "name": "Booster",
        "mass_dry_kg": 10.0,
        "mass_propellant_kg": 5.0,
        "burn_time_s": 4.0,
        "propulsion_spec": {
            "name": "Booster",
            "kind": "solid",
            "dry_mass_kg": 10.0,
            "propellant_mass_kg": 5.0,
            "solid": {
                "nominal_thrust_N": 12_000.0,
                "isp_s": 230.0,
                "burn_time_s": 4.0,
                "nozzle_exit_area_m2": 0.015,
                "nozzle_exit_pressure_pa": 81_234.0,
                "nozzle_exit_station_from_nose_m": 2.75,
            },
            "propulsion_mode": "manual",
        },
    }


def test_stage_override_promotes_inner_solid_nozzle_values() -> None:
    """Inner-only legacy/direct payloads reach the flattened runtime fields."""
    parsed = StageOverrideSpec.model_validate(_solid_stage_override_payload())

    assert parsed.nozzle_exit_area_m2 == pytest.approx(0.015)
    assert parsed.nozzle_exit_pressure_pa == pytest.approx(81_234.0)
    assert parsed.nozzle_exit_station_from_nose_m == pytest.approx(2.75)


@pytest.mark.parametrize(
    ("field", "conflicting_value"),
    [
        ("nozzle_exit_area_m2", 0.020),
        ("nozzle_exit_pressure_pa", 90_000.0),
        ("nozzle_exit_station_from_nose_m", 3.0),
    ],
)
def test_stage_override_rejects_conflicting_nozzle_sources(
    field: str,
    conflicting_value: float,
) -> None:
    """Two spellings of one physical value may never disagree silently."""
    payload = _solid_stage_override_payload()
    payload[field] = conflicting_value

    with pytest.raises(ValueError, match=rf"conflicting solid-nozzle value for {field}"):
        StageOverrideSpec.model_validate(payload)


def test_stage_override_accepts_equal_nozzle_duplicates() -> None:
    """The current UI shape intentionally carries equal authoring/runtime values."""
    payload = _solid_stage_override_payload()
    payload.update(
        {
            "nozzle_exit_area_m2": 0.015,
            "nozzle_exit_pressure_pa": 81_234.0,
            "nozzle_exit_station_from_nose_m": 2.75,
        }
    )

    parsed = StageOverrideSpec.model_validate(payload)

    assert parsed.nozzle_exit_area_m2 == pytest.approx(0.015)
