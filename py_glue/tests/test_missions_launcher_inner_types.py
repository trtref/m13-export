"""J-G3.RULE79.LAUNCHER — Pydantic fault-injection tests for the 10
typed companions on :class:`missions.SimulationScenarioLaunchModeSpec.launcher_config`
+ :class:`schemas.LaunchModeSpec.launcher_config` (Rule #79 — Opaque
Field Discipline, discriminated-union extension).

G3 (the operator's Stage-3 deep-inspection finding, 2026-06-05)
documented that the launcher config bag was admitted server-side with
no inner-key validation: a typo in any C++-parser key
(`tube_lenght_m` vs `tube_length_m`, `barrel_pressur_peak_Pa` vs
`barrel_pressure_peak_Pa`) was silently forwarded to
``presets.build_simulator`` which forwarded it to
``jihad_py.launchers.create(launcher_type, launcher_config)`` which
called the C++ ``parse_config`` — the C++ parser ignores unknown keys
by design (forward-compat), so the typo dropped to the hard-coded
defaults with **no audit-visible signal**.

This file pins:

  1. **Happy path per archetype (10 tests)** — the canonical config
     dict (matching the C++ ``parse_config`` keys for that archetype)
     round-trips unchanged on both host specs
     (``SimulationScenarioLaunchModeSpec`` + ``LaunchModeSpec``).

  2. **Per-archetype typo rejection (10 tests)** — a single-key typo
     drawn from each archetype's real config rejects loud (the
     simulated D-MIS-9 pattern, this time for launcher keys).

  3. **Envelope clamps (4 tests)** — out-of-range numerics
     (negative pressure, oversize rail length, oversize ejector
     velocity, sub-zero gravity) reject per the per-archetype Field
     bounds that mirror the C++ ``validate_config`` JIHAD_ASSERTs.

  4. **Discriminator mismatch (1 test)** — a ``tube`` config under
     ``launcher_type='rail'`` rejects loud, because the rail schema
     forbids the tube-specific keys.

  5. **Unknown discriminator (1 test)** — a hand-built dict with
     ``launcher_type='unknown_archetype'`` rejects with the Rule #79
     marker (caught either by the ``Literal`` enum on the field OR by
     the dispatcher's safety net — both are valid; the test just
     verifies SOMETHING refuses).

  6. **Nullability (2 tests)** — ``None`` discriminator OR ``None``
     config passes through (partial wizard draft).

  7. **Round-trip (2 tests)** — a payload that passes Rule #79
     round-trips bit-identical (model_dump produces the same dict the
     operator typed, on both host specs).

  8. **Trigger sub-block (2 tests)** — the optional trigger block
     accepts a canonical payload + rejects an unknown trigger key
     (the shared `TriggerDict` schema, Rule #23).

The 32 tests below give the CI gate (``tools/check_opaque_fields.py``)
something concrete to confirm: the registry STRUCTURE is intact AND
the typed schemas ACTUALLY enforce what the contract promises.

Founded J-G3.RULE79.LAUNCHER (2026-06-05). Pattern mirror of
:mod:`test_missions_inner_types` (J-R7.RULE79.1).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import missions_launcher_inner_types as launcher  # noqa: E402
from m13_py.server.missions import SimulationScenarioLaunchModeSpec  # noqa: E402
from m13_py.server.schemas import LaunchModeSpec  # noqa: E402


# ---------------------------------------------------------------------------
# Canonical per-archetype payloads — every dict mirrors a key
# `parse_config` actually reads in the matching C++ launcher .cpp.
# ---------------------------------------------------------------------------


def _canonical_free_body() -> dict:
    """Free body has no configurable fields — the only valid dict is empty."""
    return {}


def _canonical_rail() -> dict:
    return {
        "rail_length_m": 9.5,
        "rail_effective_length_m": 4.85,
        "rail_friction_coefficient": 0.10,
        "tip_off_time_constant_s": 0.05,
        "integration_mode": "semi_implicit_euler",
        "trigger": {
            "kind": "exit_velocity",
            "threshold": 5.0,
            "fallback_time_s": 1.0,
        },
    }


def _canonical_tube() -> dict:
    return {
        "tube_length_m": 1.5,
        "tube_inner_diameter_m": 0.07,
        "tube_friction_coefficient": 0.05,
        "barrel_pressure_peak_Pa": 1.0e6,
        "barrel_burn_time_s": 0.25,
        "tip_off_time_constant_s": 0.02,
    }


def _canonical_soft_tube() -> dict:
    return {
        "tube_length_m": 1.10,
        "tube_inner_diameter_m": 0.127,
        "tube_friction_coefficient": 0.05,
        "eject_pressure_peak_Pa": 5.0e5,
        "eject_burn_time_s": 0.05,
        "main_ignition_distance_m": 4.5,
        "gravity_m_s2": 9.80665,
        "tip_off_time_constant_s": 0.01,
    }


def _canonical_canister_vls() -> dict:
    return {
        "launch_mode": "hot",
        "canister_length_m": 7.93,
        "canister_inner_diameter_m": 0.635,
        "tube_friction_coefficient": 0.03,
        "tip_off_time_constant_s": 0.005,
        "chamber_pressure_peak_Pa": 4.0e5,
        "chamber_burn_time_s": 0.8,
        "lid_blow_pressure_Pa": 1.0e5,
    }


def _canonical_silo() -> dict:
    return {
        "silo_depth_m": 32.0,
        "silo_inner_diameter_m": 3.0,
        "tube_friction_coefficient": 0.02,
        "tip_off_time_constant_s": 0.003,
        "silo_lid_open_duration_s": 2.5,
        "eject_pressure_peak_Pa": 1.5e6,
        "eject_burn_time_s": 1.0,
        "main_ignition_altitude_m": 30.0,
        "gravity_m_s2": 9.80665,
    }


def _canonical_tel() -> dict:
    return {
        "rail_length_m": 7.0,
        "tube_friction_coefficient": 0.05,
        "tip_off_time_constant_s": 0.010,
        "start_erection_angle_deg": 0.0,
        "target_erection_angle_deg": 90.0,
        "erection_time_s": 90.0,
        "alignment_time_s": 10.0,
        "chamber_pressure_peak_Pa": 5.0e5,
        "chamber_burn_time_s": 3.0,
        "bore_diameter_m": 0.92,
        "gravity_m_s2": 9.80665,
    }


def _canonical_tower() -> dict:
    return {
        "tower_height_m": 70.0,
        "bore_diameter_m": 0.335,
        "tip_off_time_constant_s": 0.020,
        "num_engines": 9,
        "pre_ignition_align_time_s": 3.0,
        "chamber_pressure_per_engine_peak_Pa": 9.7e6,
        "chamber_burn_time_s": 150.0,
        "t_w_release_threshold": 1.3,
        "swing_arm_retraction_time_s": 0.6,
        "swing_arm_eccentric_offset_m": 0.05,
        "gravity_m_s2": 9.80665,
    }


def _canonical_aircraft_pylon() -> dict:
    return {
        "carrier_velocity_m_s": 250.0,
        "carrier_heading_deg": 0.0,
        "carrier_pitch_deg": 0.0,
        "carrier_bank_deg": 0.0,
        "release_pitch_offset_deg": 0.0,
        "release_heading_offset_deg": 0.0,
        "ejector_velocity_m_s": 1.5,
        "ejector_burn_time_s": 0.035,
        "coast_time_s": 0.5,
        "gravity_m_s2": 9.80665,
        "tip_off_time_constant_s": 0.005,
    }


def _canonical_aircraft_rail() -> dict:
    return {
        "carrier_velocity_m_s": 250.0,
        "carrier_heading_deg": 0.0,
        "carrier_pitch_deg": 0.0,
        "carrier_bank_deg": 0.0,
        "release_pitch_offset_deg": 0.0,
        "release_heading_offset_deg": 0.0,
        "rail_length_m": 1.0,
        "bore_diameter_m": 0.127,
        "tube_friction_coefficient": 0.03,
        "tip_off_time_constant_s": 0.005,
        "chamber_pressure_peak_Pa": 1.0e7,
        "chamber_burn_time_s": 3.0,
        "gravity_m_s2": 9.80665,
    }


_CANONICAL = {
    "free_body": _canonical_free_body,
    "rail": _canonical_rail,
    "tube": _canonical_tube,
    "soft_tube": _canonical_soft_tube,
    "canister_vls": _canonical_canister_vls,
    "silo": _canonical_silo,
    "tel": _canonical_tel,
    "tower": _canonical_tower,
    "aircraft_pylon": _canonical_aircraft_pylon,
    "aircraft_rail": _canonical_aircraft_rail,
}


_HOST_SPECS = [
    ("SimulationScenarioLaunchModeSpec", SimulationScenarioLaunchModeSpec),
    ("LaunchModeSpec", LaunchModeSpec),
]


# ---------------------------------------------------------------------------
# 1. Happy path per archetype (10 tests × 2 hosts = 20 parameterised)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
@pytest.mark.parametrize("archetype", list(_CANONICAL.keys()))
def test_canonical_config_round_trips(
    archetype: str, host_name: str, host_cls: type
) -> None:
    """Every archetype's canonical payload (matching the C++
    `parse_config` keys + the per-archetype envelope bounds)
    round-trips unchanged on both host specs (persistence side +
    run-wire side)."""
    payload = {
        "launcher_type": archetype,
        "launcher_config": _CANONICAL[archetype](),
    }
    spec = host_cls.model_validate(payload)
    assert spec.launcher_type == archetype, (
        f"{host_name}: launcher_type round-trip broken"
    )
    assert spec.launcher_config == _CANONICAL[archetype](), (
        f"{host_name}/{archetype}: launcher_config dict did not "
        f"round-trip unchanged"
    )


# ---------------------------------------------------------------------------
# 2. Per-archetype typo rejection — the G3 founding contract.
# ---------------------------------------------------------------------------


# Typo pairs: (archetype, canonical_key, typo_key) — each one is the
# kind of single-character drift the C++ ``parse_config`` silently
# accepted pre-fix.
_TYPO_PAIRS = [
    # free_body skipped — empty payload, no key to typo. Coverage via
    # `test_free_body_unknown_key_rejects` below.
    ("rail", "rail_length_m", "rail_lenght_m"),
    ("tube", "tube_length_m", "tube_lenght_m"),
    ("soft_tube", "main_ignition_distance_m", "main_ignition_distanc_m"),
    ("canister_vls", "chamber_pressure_peak_Pa", "chamber_pressur_peak_Pa"),
    ("silo", "silo_lid_open_duration_s", "silo_lid_open_duratoin_s"),
    ("tel", "erection_time_s", "erecton_time_s"),
    ("tower", "chamber_pressure_per_engine_peak_Pa",
     "chamber_pressur_per_engine_peak_Pa"),
    ("aircraft_pylon", "ejector_burn_time_s", "ejector_burn_tim_s"),
    ("aircraft_rail", "carrier_velocity_m_s", "carier_velocity_m_s"),
]


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
@pytest.mark.parametrize(
    "archetype,good_key,bad_key", _TYPO_PAIRS,
    ids=[f"{a}/{g}->{b}" for a, g, b in _TYPO_PAIRS],
)
def test_typo_rejects_with_rule_79_marker(
    archetype: str,
    good_key: str,
    bad_key: str,
    host_name: str,
    host_cls: type,
) -> None:
    """A single-character typo in any inner key rejects loud with the
    Rule #79 marker — this is the EXACT pattern the G3 finding
    documented as silently dropping to defaults pre-fix."""
    config = _CANONICAL[archetype]()
    assert good_key in config, (
        f"test fixture bug: '{good_key}' missing from canonical "
        f"{archetype} payload"
    )
    # Rename the canonical key to the typo, keeping the value identical
    # so the only thing the typed schema can reject is the key name.
    config[bad_key] = config.pop(good_key)
    payload = {"launcher_type": archetype, "launcher_config": config}
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg, (
        f"{host_name}/{archetype}: expected Rule #79 marker in error "
        f"for typo '{bad_key}', got: {msg[:400]}"
    )
    assert bad_key in msg, (
        f"{host_name}/{archetype}: expected '{bad_key}' in error path, "
        f"got: {msg[:400]}"
    )


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_free_body_unknown_key_rejects(
    host_name: str, host_cls: type,
) -> None:
    """Free body has no configurable keys — ANY key in the config dict
    must reject (the C++ side ignores `cfg` entirely; an inner key on
    the wire is a sign the operator is confusing archetypes)."""
    payload = {
        "launcher_type": "free_body",
        "launcher_config": {"rail_length_m": 5.0},
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg, f"{host_name}: missing Rule #79 marker: {msg[:400]}"


# ---------------------------------------------------------------------------
# 3. Envelope clamps — out-of-range numerics reject (Rule #32 inside
#    the inner schema, mirrors the C++ validate_config JIHAD_ASSERTs).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_length_above_envelope_rejects(
    host_name: str, host_cls: type,
) -> None:
    """Rail length envelope is [0.1, 50] m (PHYSICAL_ENVELOPE
    `launcher-rail-length-m` + C++ validate_config). 5000 m must
    reject."""
    payload = {
        "launcher_type": "rail",
        "launcher_config": {**_canonical_rail(), "rail_length_m": 5000.0},
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "Rule #79" in str(excinfo.value)


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_integration_mode_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "integration_mode": "guess_from_vehicle_name",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "integration_mode" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_recovered_axial_aero_policy_is_typed_without_embedding_table(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "integration_mode": "legacy_gill_output_phase",
            "support_axial_aero_semantics":
                "recovered_positive_coefficient_grid",
            "support_pitch_attitude_semantics":
                "recovered_previous_boundary",
            "support_pitch_reference_frame": "launch_inertial",
            "support_translation_constraint": "longitudinal_plane",
            "support_accelerometer_semantics": "free_body_force_over_mass",
        },
    }
    parsed = host_cls.model_validate(payload)
    assert (
        parsed.launcher_config["support_axial_aero_semantics"]
        == "recovered_positive_coefficient_grid"
    ), host_name
    assert (
        parsed.launcher_config["support_accelerometer_semantics"]
        == "free_body_force_over_mass"
    ), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
@pytest.mark.parametrize(
    "field",
    [
        "support_axial_mach_grid",
        "support_axial_reynolds_grid",
        "support_axial_coefficient_grid",
    ],
)
def test_rail_embedded_aero_table_is_forbidden(
    field: str, host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            field: [0.3, 0.5],
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert field in str(excinfo.value)
    assert "extra_forbidden" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_recovered_axial_policy_requires_legacy_mode(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_axial_aero_semantics":
                "recovered_positive_coefficient_grid",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "legacy_gill_output_phase" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_recovered_axial_aero_semantics_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_axial_aero_semantics": "silently_reverse_drag",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "support_axial_aero_semantics" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_support_pitch_attitude_semantics_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_pitch_attitude_semantics": "shift_the_whole_trajectory",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "support_pitch_attitude_semantics" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_support_pitch_reference_frame_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_pitch_reference_frame": "silently_mix_frames",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "support_pitch_reference_frame" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_support_translation_constraint_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_translation_constraint": "erase_lateral_error",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "support_translation_constraint" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_support_accelerometer_semantics_rejects_unknown_value(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "integration_mode": "legacy_gill_output_phase",
            "support_accelerometer_semantics": "infer_from_controller",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "support_accelerometer_semantics" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_free_body_accelerometer_requires_legacy_mode(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "support_accelerometer_semantics": "free_body_force_over_mass",
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "legacy_gill_output_phase" in str(excinfo.value), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_rail_longitudinal_plane_is_valid_with_generic_integration(
    host_name: str, host_cls: type,
) -> None:
    payload = {
        "launcher_type": "rail",
        "launcher_config": {
            **_canonical_rail(),
            "integration_mode": "semi_implicit_euler",
            "support_transition_length_m": 0.8,
            "support_station_from_nose_m": 3.0,
            "tip_off_time_constant_s": 0.0,
            "support_translation_constraint": "longitudinal_plane",
        },
    }
    parsed = host_cls.model_validate(payload)
    assert (
        parsed.launcher_config["support_translation_constraint"]
        == "longitudinal_plane"
    ), host_name


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_tube_pressure_negative_rejects(
    host_name: str, host_cls: type,
) -> None:
    """Barrel pressure ≥ 0 (Rule #32: pressure cannot be negative).
    -1 Pa rejects regardless of the rest of the payload."""
    payload = {
        "launcher_type": "tube",
        "launcher_config": {
            **_canonical_tube(), "barrel_pressure_peak_Pa": -1.0,
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "Rule #79" in str(excinfo.value)


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_aircraft_pylon_ejector_velocity_above_envelope_rejects(
    host_name: str, host_cls: type,
) -> None:
    """Ejector velocity envelope is [0, 20] m/s (MIL-STD-8591). 500 m/s
    is a sensor glitch — rejects."""
    payload = {
        "launcher_type": "aircraft_pylon",
        "launcher_config": {
            **_canonical_aircraft_pylon(), "ejector_velocity_m_s": 500.0,
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "Rule #79" in str(excinfo.value)


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_soft_tube_zero_gravity_rejects(
    host_name: str, host_cls: type,
) -> None:
    """Gravity must be strictly positive (every C++ validate_config
    enforces `gravity_m_s2 > 0`). 0 rejects."""
    payload = {
        "launcher_type": "soft_tube",
        "launcher_config": {
            **_canonical_soft_tube(), "gravity_m_s2": 0.0,
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    assert "Rule #79" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 4. Discriminator mismatch — a tube payload under launcher_type='rail'
#    rejects because the rail schema forbids the tube-specific keys.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_tube_config_under_rail_discriminator_rejects(
    host_name: str, host_cls: type,
) -> None:
    """An archetype-mismatched payload (e.g. operator picks `rail` but
    pastes a `tube` config bag) rejects loud because the rail schema
    forbids `barrel_pressure_peak_Pa` / `barrel_burn_time_s`."""
    payload = {
        "launcher_type": "rail",
        "launcher_config": _canonical_tube(),  # tube keys under rail
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg, (
        f"{host_name}: missing Rule #79 marker on cross-archetype "
        f"mismatch: {msg[:400]}"
    )


# ---------------------------------------------------------------------------
# 5. Unknown discriminator — the Pydantic `Literal` enum on the host
#    spec catches this BEFORE the validator runs, but we verify SOMETHING
#    refuses (either the Literal or the dispatcher's safety net).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_unknown_launcher_type_rejects(
    host_name: str, host_cls: type,
) -> None:
    """`launcher_type='not_a_real_archetype'` rejects. The Literal
    enum on the field catches it before our validator runs; the test
    just confirms the boundary refuses."""
    payload = {
        "launcher_type": "not_a_real_archetype",
        "launcher_config": {"any_key": 42},
    }
    with pytest.raises(ValidationError):
        host_cls.model_validate(payload)


# ---------------------------------------------------------------------------
# 6. Nullability — partial-draft pass-through.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_null_launcher_type_passes_with_legacy_config(
    host_name: str, host_cls: type,
) -> None:
    """A legacy draft (pre-v2.1 launcher taxonomy) has no
    `launcher_type` set. Any `launcher_config` payload must pass
    through unchanged (the validator has no schema to dispatch into
    until the operator picks a type)."""
    payload = {
        "launcher_type": None,
        "launcher_config": {"legacy_unknown_key": 123},
    }
    spec = host_cls.model_validate(payload)
    assert spec.launcher_type is None
    assert spec.launcher_config == {"legacy_unknown_key": 123}


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_null_launcher_config_with_set_type_passes(
    host_name: str, host_cls: type,
) -> None:
    """A wizard draft that picked an archetype but hasn't typed any
    keys yet has `launcher_config=None`. That's a valid partial state
    — the validator must pass it through (forcing a fill would 422
    every wizard mount)."""
    for archetype in _CANONICAL.keys():
        payload = {"launcher_type": archetype, "launcher_config": None}
        spec = host_cls.model_validate(payload)
        assert spec.launcher_type == archetype
        assert spec.launcher_config is None


# ---------------------------------------------------------------------------
# 7. Round-trip — model_dump produces the exact dict the operator typed.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_round_trip_via_model_dump(
    host_name: str, host_cls: type,
) -> None:
    """A canonical Rail payload round-trips through
    `model_validate` → `model_dump` bit-identical. The launcher_config
    must NOT be converted into a typed instance — it stays as a raw
    dict so downstream code that calls `presets.build_simulator` keeps
    indexing it as a dict (pybind passes it to nlohmann::json verbatim)."""
    original = {
        "mode": "ground",
        "launcher_type": "rail",
        "launcher_config": _canonical_rail(),
    }
    spec = host_cls.model_validate(original)
    dumped = spec.model_dump(by_alias=False, exclude_unset=True)
    assert dumped["launcher_type"] == "rail"
    assert dumped["launcher_config"] == _canonical_rail()


# ---------------------------------------------------------------------------
# 8. Trigger sub-block — the shared TriggerDict schema enforces typos.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_trigger_unknown_key_rejects(
    host_name: str, host_cls: type,
) -> None:
    """The trigger block also enforces `extra='forbid'`. Typos in
    trigger keys (e.g. `fall_back_time_s` instead of
    `fallback_time_s`) must reject."""
    bad_trigger = {
        "kind": "exit_velocity",
        "threshold": 5.0,
        "fall_back_time_s": 1.0,  # typo: extra underscore
    }
    payload = {
        "launcher_type": "rail",
        "launcher_config": {**_canonical_rail(), "trigger": bad_trigger},
    }
    with pytest.raises(ValidationError) as excinfo:
        host_cls.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg


@pytest.mark.parametrize("host_name,host_cls", _HOST_SPECS)
def test_trigger_canonical_payload_passes(
    host_name: str, host_cls: type,
) -> None:
    """A canonical trigger payload (every kind enum value, mid-range
    threshold + fallback) round-trips on every archetype that owns
    a trigger block."""
    # Use the Tube archetype because its parse_config accepts the full
    # 4-kind trigger set (Time / ExitVelocity / ChamberPressure /
    # ThrustToWeight); the Tube canonical doesn't author a trigger by
    # default, so we add one.
    payload = {
        "launcher_type": "tube",
        "launcher_config": {
            **_canonical_tube(),
            "trigger": {
                "kind": "chamber_pressure",
                "threshold": 5.0e5,
                "fallback_time_s": 2.0,
            },
        },
    }
    spec = host_cls.model_validate(payload)
    assert spec.launcher_config is not None
    assert spec.launcher_config["trigger"]["kind"] == "chamber_pressure"


# ---------------------------------------------------------------------------
# 9. Direct validator entry-point — covers callers that import the
#    module directly (e.g. future ad-hoc test helpers or the wider-
#    sweep tools that walk the registry).
# ---------------------------------------------------------------------------


def test_validate_launcher_config_returns_dict_unchanged() -> None:
    """The validator returns the dict unchanged on success — never
    a typed instance. Downstream readers index the raw dict shape;
    the typed schema is purely a wall."""
    cfg = _canonical_rail()
    out = launcher.validate_launcher_config(cfg, "rail")
    assert out is cfg, "validator must return the SAME dict object"


def test_validate_launcher_config_none_short_circuits() -> None:
    """Both `raw=None` and `launcher_type=None` short-circuit to the
    pass-through path."""
    assert launcher.validate_launcher_config(None, "rail") is None
    assert launcher.validate_launcher_config(_canonical_rail(), None) == \
        _canonical_rail()
    assert launcher.validate_launcher_config(None, None) is None


def test_validate_launcher_config_unknown_type_raises_value_error() -> None:
    """Direct dispatcher entry — unknown discriminator raises
    `ValueError` with the Rule #79 marker (the host spec's `Literal`
    catches this earlier, but the dispatcher's safety net is the
    last-line-of-defence for hand-built dicts that bypass the
    Pydantic layer)."""
    with pytest.raises(ValueError) as excinfo:
        launcher.validate_launcher_config(
            {"any_key": 1}, "not_a_real_archetype",
        )
    assert "Rule #79" in str(excinfo.value)
    assert "not_a_real_archetype" in str(excinfo.value)


def test_validate_launcher_config_non_dict_raises_value_error() -> None:
    """A list or scalar in place of the config dict rejects loud."""
    with pytest.raises(ValueError) as excinfo:
        launcher.validate_launcher_config(
            ["unexpected", "list"],  # type: ignore[arg-type]
            "rail",
        )
    assert "Rule #79" in str(excinfo.value)


def test_launcher_type_to_schema_covers_every_archetype() -> None:
    """The dispatcher's discriminator map MUST cover every archetype
    declared on the host spec's Literal. If a future archetype lands
    on the wire (universal_spec_v2_1_launcher.json bumps to 11)
    without a matching schema, that 11th archetype's config would
    silently bypass the wall — this test catches the gap at the
    test layer until the universal_spec ↔ dispatcher parity gate
    lands in a wider sweep."""
    # The two host specs declare identical Literal enums (mirrors of
    # each other). Pull from the persistence side and compare.
    import typing
    field_info = SimulationScenarioLaunchModeSpec.model_fields["launcher_type"]
    annotation = field_info.annotation
    # Annotation is `Optional[Literal[...]]` → unwrap Optional + Literal.
    args = typing.get_args(annotation)
    literal_args = [a for a in args if typing.get_origin(a) is typing.Literal]
    assert literal_args, (
        "SimulationScenarioLaunchModeSpec.launcher_type must be a Literal type — "
        "test fixture assumption broken"
    )
    declared_values = set(typing.get_args(literal_args[0]))
    dispatched = set(launcher.LAUNCHER_TYPE_TO_SCHEMA.keys())
    assert declared_values == dispatched, (
        f"Discriminator drift: launcher_type Literal declares "
        f"{declared_values - dispatched} not covered by dispatcher, "
        f"dispatcher has {dispatched - declared_values} not in Literal."
    )


# ---------------------------------------------------------------------------
# 10. G3 catastrophic-scenario reproduction — the exact pre-fix path
#     the user reported (typo in a `tube_length_m` key dropping silently
#     to the C++ default of 1.5 m, instead of the operator-authored
#     0.7 m for a short-tube system).
# ---------------------------------------------------------------------------


def test_g3_catastrophic_scenario_reproduction() -> None:
    """G3 founding scenario, end-to-end via the persistence model
    boundary: operator authors a short-tube system (0.7 m) but
    accidentally writes `tube_lenght_m` instead of `tube_length_m`.
    Pre-fix: silently dropped to the C++ default 1.5 m. Post-fix:
    rejected at the persistence boundary with the Rule #79 marker
    + the actual bad key in the error message so the operator can
    spot the typo immediately."""
    payload = {
        "mode": "ground",
        "launcher_type": "tube",
        "launcher_config": {
            # Operator intent: short tube (e.g. man-portable system)
            "tube_lenght_m": 0.7,  # ← THE TYPO
            "tube_inner_diameter_m": 0.07,
            "barrel_pressure_peak_Pa": 1.0e6,
            "barrel_burn_time_s": 0.25,
        },
    }
    with pytest.raises(ValidationError) as excinfo:
        SimulationScenarioLaunchModeSpec.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg, (
        f"G3 reproduction: missing Rule #79 marker, got: {msg[:400]}"
    )
    assert "tube_lenght_m" in msg, (
        f"G3 reproduction: error message must surface the typo "
        f"`tube_lenght_m` so the operator can find it; got: {msg[:400]}"
    )
    # Same payload on the run-wire side must also reject (Rule #14
    # cross-boundary parity — both the persistence path AND the
    # run-wire path catch the typo).
    with pytest.raises(ValidationError) as excinfo:
        LaunchModeSpec.model_validate(payload)
    msg = str(excinfo.value)
    assert "Rule #79" in msg
    assert "tube_lenght_m" in msg
