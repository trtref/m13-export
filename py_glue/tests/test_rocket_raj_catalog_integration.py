"""Raj catalog promotion — source, API, preset, and runtime reach.

@req SR-DATA-001 SR-DSN-MULTISTAGE-WIRE-001
"""
from __future__ import annotations

import csv
from dataclasses import replace
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app
from m13_py.server import presets, rockets, vehicles
from tools.convert_legacy_ca_grid import load_legacy_ca_grid, render_catalog_csv as render_ca_csv
from tools.convert_legacy_roll_aero import (
    load_legacy_roll_grid,
    render_catalog_csv as render_roll_csv,
)
from tools.convert_legacy_secondary_aero import (
    load_sections as load_secondary_sections,
    render_fin_coeffs,
    render_fin_drag,
)
from tools.convert_legacy_sthr import load_legacy_sthr, render_catalog_csv


ROCKET_ID = "rocket_canard_warhead_raj"
ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path("/home/yoga/FULL/data/rocket_canard_warhead_raj")
LEGACY = Path("/home/yoga/FULL/sim/‏‏‏‏‏‏simulator_rajeh_v4")
CATALOG = ROOT / "web/public/data/rocket_models" / ROCKET_ID
LEGACY_CONSUMED_MASS_KG = 416.748


@pytest.fixture(scope="module", autouse=True)
def _fresh_catalog() -> None:
    rockets._invalidate_cache()
    presets._invalidate_cache()
    yield
    rockets._invalidate_cache()
    presets._invalidate_cache()


def test_promoted_csv_assets_are_byte_exact() -> None:
    booster_files = {
        "aero_coeffs.csv",
        "damping_coeffs.csv",
    }
    warhead_files = booster_files - {"thrust_curve.csv"}
    for name in booster_files:
        assert (CATALOG / "stages/booster" / name).read_bytes() == (
            SOURCE / "stage1" / name
        ).read_bytes()
    for name in warhead_files:
        assert (CATALOG / "stages/warhead" / name).read_bytes() == (
            SOURCE / "warhead" / name
        ).read_bytes()

    # The authoritative propulsion source is the v4 runtime's STHR table, not
    # the later high-resolution intermediate conversion under /FULL/data.
    expected_thrust = render_catalog_csv(
        load_legacy_sthr(LEGACY / "RAJEH_STHR_S1.dat"),
        LEGACY_CONSUMED_MASS_KG,
    )
    assert (CATALOG / "stages/booster/thrust_curve.csv").read_bytes() == expected_thrust

    expected_booster_on = render_ca_csv(
        load_legacy_ca_grid(LEGACY / "RAJEH_CA_ON_S1.dat")
    )
    expected_booster_off = render_ca_csv(
        load_legacy_ca_grid(LEGACY / "RAJEH_CA_OFF_S1.dat")
    )
    expected_warhead = render_ca_csv(
        load_legacy_ca_grid(
            LEGACY / "RAJEH_CA_OFF_S2.dat", active_re_count=7
        ),
        active_re_count=7,
    )
    assert (
        CATALOG / "stages/booster/ca_3d_coeffs_motor_on.csv"
    ).read_bytes() == expected_booster_on
    assert (
        CATALOG / "stages/booster/ca_3d_coeffs_motor_off.csv"
    ).read_bytes() == expected_booster_off
    # The v4 loader intentionally reads RAJEH_CA_OFF_S2.dat into both S2
    # arrays (M273N.CPP lines 236-237); preserve that active runtime contract.
    assert (
        CATALOG / "stages/warhead/ca_3d_coeffs_motor_on.csv"
    ).read_bytes() == expected_warhead
    assert (
        CATALOG / "stages/warhead/ca_3d_coeffs_motor_off.csv"
    ).read_bytes() == expected_warhead

    for stage, source_name in (
        ("booster", "RAJEH_CO_ROLL_S1.dat"),
        ("warhead", "RAJEH_CO_ROLL_S2.dat"),
    ):
        expected_roll = render_roll_csv(
            load_legacy_roll_grid(
                LEGACY / source_name,
                normalize_arabic_decimal=(
                    source_name == "RAJEH_CO_ROLL_S2.dat"
                ),
            ),
            minimum_mach=(
                0.8 if source_name == "RAJEH_CO_ROLL_S2.dat" else None
            ),
        )
        assert (
            CATALOG / "stages" / stage / "roll_aero_coeffs.csv"
        ).read_bytes() == expected_roll

    for stage, source_name in (
        ("booster", "RAJEH_AERO_S1.dat"),
        ("warhead", "RAJEH_AERO_S2.dat"),
    ):
        sections = load_secondary_sections(LEGACY / source_name)
        assert (
            CATALOG / "stages" / stage / "fin_deflection_coeffs.csv"
        ).read_bytes() == render_fin_coeffs(sections)
        assert (
            CATALOG / "stages" / stage / "fin_deflection_drag.csv"
        ).read_bytes() == render_fin_drag(sections)


_ALPHA_DEG = (0.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0)
_MACH = (0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0)
_AERO_SECTIONS = ("CMA", "CNA", "CMQ", "CNQ", "CMD", "CND", "CLLP")


def _legacy_aero_sections(path: Path) -> dict[str, tuple[tuple[float, ...], ...]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    sections: dict[str, tuple[tuple[float, ...], ...]] = {}
    for index, line in enumerate(lines):
        name = line.strip()
        if name not in _AERO_SECTIONS:
            continue
        rows: list[tuple[float, ...]] = []
        cursor = index + 1
        while cursor < len(lines) and len(rows) < len(_ALPHA_DEG):
            raw = lines[cursor].strip().replace("\u066b", ".")
            cursor += 1
            if not raw:
                continue
            values = tuple(float(field) for field in raw.split())
            assert len(values) == len(_MACH), (path, name, cursor)
            rows.append(values)
        assert len(rows) == len(_ALPHA_DEG), (path, name)
        sections[name] = tuple(rows)
    assert set(sections) == set(_AERO_SECTIONS)
    return sections


def _catalog_rows(path: Path, keys: tuple[str, ...]) -> dict[tuple[float, ...], dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return {tuple(float(row[key]) for key in keys): row for row in rows}


@pytest.mark.parametrize(
    ("stage", "legacy_name"),
    (("booster", "RAJEH_AERO_S1.dat"), ("warhead", "RAJEH_AERO_S2.dat")),
)
def test_aero_force_moment_damping_and_fin_cells_match_v4(
    stage: str, legacy_name: str
) -> None:
    sections = _legacy_aero_sections(LEGACY / legacy_name)
    base = CATALOG / "stages" / stage
    aero = _catalog_rows(base / "aero_coeffs.csv", ("Mach", "alpha_deg"))
    damping = _catalog_rows(base / "damping_coeffs.csv", ("Mach", "alpha_deg"))
    fins = _catalog_rows(base / "fin_deflection_coeffs.csv", ("Mach", "delta_deg"))

    signed_angles = tuple(-value for value in reversed(_ALPHA_DEG[1:])) + _ALPHA_DEG
    for mach_index, mach in enumerate(_MACH):
        for angle in signed_angles:
            alpha_index = _ALPHA_DEG.index(abs(angle))
            odd_sign = -1.0 if angle < 0.0 else 1.0
            aero_row = aero[(mach, angle)]
            assert float(aero_row["Cn"]) == odd_sign * sections["CNA"][alpha_index][mach_index]
            assert float(aero_row["Cm"]) == odd_sign * sections["CMA"][alpha_index][mach_index]

            damping_row = damping[(mach, angle)]
            assert float(damping_row["Cmq"]) == sections["CMQ"][alpha_index][mach_index]
            assert float(damping_row["Cnq"]) == sections["CNQ"][alpha_index][mach_index]
            assert float(damping_row["Clp"]) == sections["CLLP"][alpha_index][mach_index]

            fin_row = fins[(mach, angle)]
            assert float(fin_row["Cnd"]) == odd_sign * sections["CND"][alpha_index][mach_index]
            assert float(fin_row["Cmd"]) == odd_sign * sections["CMD"][alpha_index][mach_index]


def _legacy_roll_grid(path: Path) -> dict[tuple[float, float, float], float]:
    lines = [
        line.strip().replace("\u066b", ".")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dims = tuple(int(value) for value in lines[0].split())
    assert dims == (7, 10, 4)
    alpha = tuple(float(value) for value in lines[1].split())
    mach = tuple(float(value) for value in lines[2].split())
    deflections = tuple(float(value) for value in lines[3].split())
    out: dict[tuple[float, float, float], float] = {}
    cursor = 4
    for deflection in deflections:
        assert lines[cursor].upper().startswith("ROLL")
        cursor += 1
        for alpha_value in alpha:
            values = tuple(float(value) for value in lines[cursor].split())
            assert len(values) == len(mach)
            cursor += 1
            for mach_value, coefficient in zip(mach, values):
                out[(mach_value, alpha_value, deflection)] = coefficient
    assert cursor == len(lines)
    return out


@pytest.mark.parametrize(
    ("stage", "legacy_name"),
    (("booster", "RAJEH_CO_ROLL_S1.dat"), ("warhead", "RAJEH_CO_ROLL_S2.dat")),
)
def test_roll_aero_cells_match_v4(stage: str, legacy_name: str) -> None:
    source = _legacy_roll_grid(LEGACY / legacy_name)
    # AERO.CPP::interpol3rw holds the separated-stage roll lookup at Mach
    # 0.8 before indexing the source deck.  Preserve all raw source cells in
    # the provenance oracle, but compare the operational catalog against the
    # cells that the legacy runtime can actually consume.
    minimum_consumed_mach = 0.8 if stage == "warhead" else -math.inf
    expected = {
        key: coefficient
        for key, coefficient in source.items()
        if key[0] >= minimum_consumed_mach
    }
    actual = _catalog_rows(
        CATALOG / "stages" / stage / "roll_aero_coeffs.csv",
        ("Mach", "alpha_deg", "def_roll"),
    )
    assert set(actual) == set(expected)
    for key, coefficient in expected.items():
        # The v4 source stores cllda, while the admitted runtime table stores
        # the final body-axis coefficient from cll = -cllda + ...
        assert float(actual[key]["Cll_body"]) == -coefficient


@pytest.mark.parametrize("stage_index", (0, 1))
def test_canonical_roll_body_coefficient_reaches_native_moment(
    stage_index: int,
) -> None:
    """Raj's source negation is completed before the table reaches the plant."""
    preset = presets._registry()[ROCKET_ID]
    stage_preset = presets._stage_aero_preset(preset, stage_index)
    stage_name = ("booster", "warhead")[stage_index]
    catalog_yaml = (
        CATALOG / "stages" / stage_name / "rocket_properties.yaml"
    )
    model, _ = presets._make_aero(
        stage_preset, catalog_yaml_path=catalog_yaml
    )
    fin_rad = math.radians(5.0)
    common = {
        "velocity_ned": np.array([170.0, 0.0, 0.0], dtype=float),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 10000.0,
        "rho": 1.225,
        "control_input": [fin_rad, fin_rad, fin_rad, fin_rad],
        "motor_on": stage_index == 0,
        "sound_speed": 340.0,
    }
    state = model.compute_state(**common)
    assert state.Cl > 0.0
    assert state.M_roll > 0.0


def test_reserve_roll_sign_is_derived_from_effective_physical_slope() -> None:
    slopes = [
        presets.roll_control_effectiveness_slope_from_catalog(
            CATALOG / "stages" / stage / "rocket_properties.yaml"
        )
        for stage in ("booster", "warhead")
    ]
    # sepflg flips pitch/yaw in the source PILOT law, not delac (roll).
    # Both active configurations therefore expose the same positive physical
    # roll command sign after the table's one-time source-equation conversion.
    assert slopes[0] > 0.0
    assert slopes[1] > 0.0


@pytest.mark.parametrize(
    ("stage", "expected_reynolds_count"), (("booster", 9), ("warhead", 7))
)
def test_reynolds_aware_ca_pair_reaches_runtime(
    stage: str, expected_reynolds_count: int
) -> None:
    yml = CATALOG / "stages" / stage / "rocket_properties.yaml"
    resolved = presets._resolve_ca_3d_pair(yml)
    assert resolved.source == "catalog_pair"
    assert resolved.ca_3d is not None
    assert resolved.ca_motor_off is not None
    assert resolved.grid_mach_count == 10
    assert resolved.grid_alpha_count == 13
    assert resolved.grid_reynolds_count == expected_reynolds_count


def test_warhead_hinge_moment_cells_match_v4() -> None:
    expected = load_secondary_sections(LEGACY / "RAJEH_AERO_S2.dat")["CH-DEF"]
    rows = _catalog_rows(
        CATALOG / "stages/warhead/fin_deflection_coeffs.csv",
        ("Mach", "delta_deg"),
    )
    for mach_index, mach in enumerate(_MACH):
        for delta_index, delta in enumerate(_ALPHA_DEG):
            assert float(rows[(mach, delta)]["CH_d"]) == expected[delta_index][mach_index]


def test_catalog_and_rest_expose_passive_warhead() -> None:
    entry = rockets._discover_catalog()[ROCKET_ID]
    assert entry.is_multi_stage
    assert [stage.stage_id for stage in entry.stages] == ["booster", "warhead"]

    client = TestClient(create_app())
    summary = client.get(f"/api/rockets/{ROCKET_ID}")
    assert summary.status_code == 200
    assert summary.json()["stages"] == ["booster", "warhead"]

    coast = client.get(
        f"/api/rockets/{ROCKET_ID}/thrust-curve", params={"stage": "warhead"}
    )
    assert coast.status_code == 200
    assert coast.json() == {
        "id": ROCKET_ID,
        "stage": "warhead",
        "points": [],
        "burn_time_s": 0.0,
        "peak_thrust_n": 0.0,
        "total_impulse_n_s": 0.0,
    }


def test_preset_and_cpp_mass_model_keep_both_stages() -> None:
    preset = presets._registry()[ROCKET_ID]
    assert [stage.name for stage in preset.stages] == ["booster", "warhead"]
    assert preset.stages[0].has_motor is True
    assert preset.stages[1].has_motor is False
    assert preset.stages[1].role == "coast"
    assert preset.stages[0].fin_location == "canard"
    assert preset.stages[1].fin_location == "tail"
    assert preset.stages[0].fin_set_id == "warhead_control_fins"
    assert preset.stages[1].fin_set_id == "warhead_control_fins"
    assert preset.stages[1].thrust_times_s == []
    assert math.isclose(preset.mass_dry, 204.64245, abs_tol=1e-12)
    assert math.isclose(preset.mass_propellant, 416.748, abs_tol=1e-12)
    assert math.isclose(preset.xcg_dry, 1.995907, abs_tol=1e-12)
    assert math.isclose(preset.xcg_full, 2.448802, abs_tol=1e-12)
    assert preset.inertia_dry == (5.450438, 311.273479, 311.273479)
    assert preset.inertia_full == (13.434399, 538.321029, 538.321029)
    assert preset.stages[0].mass_dry == preset.mass_dry
    assert preset.stages[0].mass_propellant == preset.mass_propellant
    assert preset.stages[0].xcg_full == preset.xcg_full

    mass = presets._mass_properties(preset)
    assert mass.is_multi_stage is True
    assert mass.num_stages == 2
    assert (
        mass.stage_mass_semantics
        == presets.m13_py.mass_properties.StageMassSemantics.ConfigurationSnapshots
    )
    assert math.isclose(mass.total_mass_initial, 621.39045, abs_tol=1e-9)
    assert math.isclose(mass.get_mass(0.0), 621.39045, abs_tol=1e-9)
    assert math.isclose(mass.get_cg_location(0.0), 2.448802, abs_tol=1e-12)
    assert math.isclose(mass.get_mass(23.55), 204.64245, abs_tol=1e-9)
    assert math.isclose(mass.get_cg_location(23.55), 1.995907, abs_tol=1e-12)
    assert mass.execute_separation(23.55)
    assert math.isclose(mass.get_mass(23.55), 107.745184, abs_tol=1e-9)
    assert math.isclose(mass.get_cg_location(23.55), 1.060379, abs_tol=1e-12)


def test_reference_authoring_cp_shift_crosses_catalog_properties_wire() -> None:
    """The recovered Choice-3 xbc_er seed is typed and visible to Page 2.9."""

    properties = rockets.get_properties(ROCKET_ID)
    assert properties.reference_authoring_cp_shift_m == pytest.approx(
        0.04219121790
    )
    # It is deliberately not baked into ordinary preset/runtime aero policy.
    assert not hasattr(presets._registry()[ROCKET_ID], "reference_authoring_cp_shift_m")


def test_recovered_fixed_station_reproduces_subsys_cg_transfer() -> None:
    """Raj must reproduce AERO.CPP + SUBSYS.CPP, not AERO.CPP alone."""
    preset = presets._registry()[ROCKET_ID]
    assert preset.moment_reference_semantics == "fixed_reference_station"
    assert preset.moment_reference_point_m == pytest.approx(1.995907)
    booster = preset.stages[0]
    assert booster.moment_reference_semantics == "fixed_reference_station"
    assert booster.moment_reference_point_m == pytest.approx(1.995907)
    # The separated warhead has xbc=0 and constant CG in M_char().
    assert preset.stages[1].moment_reference_semantics == (
        "coefficient_about_live_cg"
    )

    catalog_yaml = CATALOG / "rocket_properties.yaml"
    recovered_model, _ = presets._make_aero(
        preset, catalog_yaml_path=catalog_yaml
    )
    alpha_rad = math.radians(5.0)
    common = {
        "velocity_ned": np.array(
            [170.0 * math.cos(alpha_rad), 0.0, 170.0 * math.sin(alpha_rad)],
            dtype=float,
        ),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 1000.0,
        "rho": 1.225,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": True,
        "sound_speed": 340.0,
    }
    wet_cg_state = recovered_model.compute_state(
        **common, cg_position=preset.xcg_full
    )
    dry_cg_state = recovered_model.compute_state(
        **common, cg_position=preset.xcg_dry
    )
    assert recovered_model.moment_reference_point_m == pytest.approx(
        1.995907
    )
    expected_delta_n_m = (
        -wet_cg_state.CN
        * (preset.xcg_dry - preset.xcg_full)
        * common["q_dyn"]
        * preset.S_ref
    )
    assert dry_cg_state.M_pitch - wet_cg_state.M_pitch == pytest.approx(
        expected_delta_n_m, rel=0.0, abs=1e-10
    )


def test_authored_low_mach_policy_reaches_coefficient_lookup() -> None:
    preset = presets._registry()[ROCKET_ID]
    assert preset.damping_rate_reference == "inertial"
    assert {
        stage.damping_rate_reference for stage in preset.stages
    } == {"inertial"}
    assert preset.low_mach_policy == "linear_extrapolate_first_interval"
    assert preset.stages[0].low_mach_policy == (
        "linear_extrapolate_first_interval"
    )
    assert preset.stages[1].low_mach_policy == "hold_lowest_slice"
    assert preset.static_alpha_policy == "hold_authored_envelope"
    assert preset.stages[0].static_alpha_policy == "hold_authored_envelope"
    assert preset.stages[1].static_alpha_policy == (
        "linear_extrapolate_boundary_intervals"
    )
    assert preset.sideslip_angle_policy == "axial_yaw_plane"
    assert {
        stage.sideslip_angle_policy for stage in preset.stages
    } == {"axial_yaw_plane"}
    assert preset.force_application_policy == "crossflow_energy_guard"
    assert preset.stages[0].force_application_policy == (
        "crossflow_energy_guard"
    )
    assert preset.stages[1].force_application_policy == (
        "direct_body_coefficients"
    )
    assert preset.ca_reynolds_coordinate == "rho_velocity_over_mu_per_m"
    assert {
        stage.ca_reynolds_coordinate for stage in preset.stages
    } == {"rho_velocity_over_mu_per_m"}


def test_authored_ca_reynolds_coordinate_changes_native_lookup() -> None:
    preset = presets._registry()[ROCKET_ID]
    stage_preset = presets._stage_aero_preset(preset, 0)
    catalog_yaml = CATALOG / "stages" / "booster" / "rocket_properties.yaml"
    source_model, _ = presets._make_aero(
        stage_preset, catalog_yaml_path=catalog_yaml
    )
    dimensionless_model, _ = presets._make_aero(
        replace(stage_preset, ca_reynolds_coordinate="dimensionless"),
        catalog_yaml_path=catalog_yaml,
    )
    # Place the source-coordinate lookup between the first two authored
    # Reynolds planes while the dimensionless lookup lands in the next
    # interval.  This proves influence on the actual 3-D stage table rather
    # than merely checking the diagnostic coordinate returned by C++.
    speed_m_s = 10.0
    rho_kg_m3 = 1.225
    dynamic_viscosity_pa_s = 1.8e-5
    common = {
        "velocity_ned": np.array([speed_m_s, 0.0, 0.0], dtype=float),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 0.5 * rho_kg_m3 * speed_m_s**2,
        "rho": rho_kg_m3,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": True,
        "sound_speed": 340.0,
        "dynamic_viscosity": dynamic_viscosity_pa_s,
    }
    source_state = source_model.compute_state(**common)
    dimensionless_state = dimensionless_model.compute_state(**common)

    expected_source_coordinate = (
        rho_kg_m3 * speed_m_s / dynamic_viscosity_pa_s
    )
    assert source_state.reynolds == pytest.approx(
        expected_source_coordinate, rel=1e-12
    )
    assert dimensionless_state.reynolds == pytest.approx(
        expected_source_coordinate * stage_preset.L_ref, rel=1e-12
    )
    assert abs(source_state.CA - dimensionless_state.CA) > 1.0e-6


def test_authored_variable_mass_rotational_model_reaches_native_plant() -> None:
    preset = presets.get_preset(ROCKET_ID)
    assert preset.inertia_interpolation == "linear_tensor"
    assert preset.use_inertia_derivative is False

    mass_model = presets._mass_properties(preset)
    wet_mass = preset.mass_dry + preset.mass_propellant
    midpoint_mass = wet_mass - 0.5 * preset.mass_propellant
    midpoint_iyy = mass_model.get_inertia_matrix_from_mass(midpoint_mass)[1, 1]
    assert midpoint_iyy == pytest.approx(
        0.5 * (preset.inertia_full[1] + preset.inertia_dry[1]),
        abs=1e-12,
    )

    catalog_yaml = CATALOG / "rocket_properties.yaml"
    source_model, _ = presets._make_aero(
        preset, catalog_yaml_path=catalog_yaml
    )
    held_model, _ = presets._make_aero(
        replace(preset, low_mach_policy="hold_lowest_slice"),
        catalog_yaml_path=catalog_yaml,
    )
    alpha_rad = math.radians(5.0)
    speed_m_s = 0.15 * 340.0
    common = {
        "velocity_ned": np.array(
            [
                speed_m_s * math.cos(alpha_rad),
                0.0,
                speed_m_s * math.sin(alpha_rad),
            ],
            dtype=float,
        ),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 1000.0,
        "rho": 1.225,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": True,
        "sound_speed": 340.0,
        "cg_position": preset.xcg_full,
    }
    source_state = source_model.compute_state(**common)
    held_state = held_model.compute_state(**common)

    assert source_model.mach_min == pytest.approx(0.0, abs=0.0)
    assert held_model.mach_min == pytest.approx(0.3, abs=1e-12)
    assert abs(source_state.M_pitch - held_state.M_pitch) > 0.01


def test_warhead_static_alpha_boundary_policy_reaches_native_lookup() -> None:
    preset = presets.get_preset(ROCKET_ID)
    stage = presets._stage_aero_preset(preset, 1)
    catalog_yaml = CATALOG / "stages" / "warhead" / "rocket_properties.yaml"
    source_model, _ = presets._make_aero(stage, catalog_yaml_path=catalog_yaml)
    held_model, _ = presets._make_aero(
        replace(stage, static_alpha_policy="hold_authored_envelope"),
        catalog_yaml_path=catalog_yaml,
    )
    source_again, _ = presets._make_aero(stage, catalog_yaml_path=catalog_yaml)

    alpha_rad = math.radians(30.0)
    speed_m_s = 6.0 * 340.0
    common = {
        "velocity_ned": np.array(
            [
                speed_m_s * math.cos(alpha_rad),
                0.0,
                speed_m_s * math.sin(alpha_rad),
            ],
            dtype=float,
        ),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 1000.0,
        "rho": 1.0,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": False,
        "sound_speed": 340.0,
    }
    source_state = source_model.compute_state(**common)
    held_state = held_model.compute_state(**common)
    source_again_state = source_again.compute_state(**common)

    assert abs(source_state.CM_static - held_state.CM_static) > 1.0e-3
    assert source_again_state.CM_static == source_state.CM_static


def test_warhead_force_application_policy_reaches_native_force() -> None:
    preset = presets.get_preset(ROCKET_ID)
    stage = presets._stage_aero_preset(preset, 1)
    catalog_yaml = CATALOG / "stages" / "warhead" / "rocket_properties.yaml"
    direct_model, _ = presets._make_aero(stage, catalog_yaml_path=catalog_yaml)
    crossflow_model, _ = presets._make_aero(
        replace(stage, force_application_policy="crossflow_energy_guard"),
        catalog_yaml_path=catalog_yaml,
    )
    direct_again, _ = presets._make_aero(stage, catalog_yaml_path=catalog_yaml)

    alpha_rad = math.radians(45.0)
    speed_m_s = 6.0 * 340.0
    common = {
        "velocity_ned": np.array(
            [
                speed_m_s * math.cos(alpha_rad),
                0.0,
                speed_m_s * math.sin(alpha_rad),
            ],
            dtype=float,
        ),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 1000.0,
        "rho": 1.0,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": False,
        "sound_speed": 340.0,
    }
    direct_state = direct_model.compute_state(**common)
    crossflow_state = crossflow_model.compute_state(**common)
    direct_again_state = direct_again.compute_state(**common)

    assert direct_state.CN == crossflow_state.CN
    assert abs(direct_state.forces[2] - crossflow_state.forces[2]) > 1.0
    assert direct_again_state.forces[2] == direct_state.forces[2]


def test_warhead_sideslip_angle_policy_reaches_native_yaw_plane() -> None:
    preset = presets.get_preset(ROCKET_ID)
    stage = presets._stage_aero_preset(preset, 1)
    catalog_yaml = CATALOG / "stages" / "warhead" / "rocket_properties.yaml"
    source_model, _ = presets._make_aero(stage, catalog_yaml_path=catalog_yaml)
    conventional_model, _ = presets._make_aero(
        stage,
        catalog_yaml_path=catalog_yaml,
        sideslip_angle_policy_override="three_dimensional_velocity",
    )
    source_again_model, _ = presets._make_aero(
        stage,
        catalog_yaml_path=catalog_yaml,
        sideslip_angle_policy_override="axial_yaw_plane",
    )
    common = {
        "velocity_ned": np.array([900.0, 195.0, 755.0], dtype=float),
        "angular_velocity_body": np.zeros(3, dtype=float),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0], dtype=float),
        "q_dyn": 1000.0,
        "rho": 1.0,
        "control_input": [0.0, 0.0, 0.0, 0.0],
        "motor_on": False,
        "sound_speed": 340.0,
    }
    source = source_model.compute_state(**common)
    conventional = conventional_model.compute_state(**common)
    source_again = source_again_model.compute_state(**common)
    assert abs(source.CY) > abs(conventional.CY)
    assert abs(source.Cn) > abs(conventional.Cn)
    assert source_again.CY == pytest.approx(source.CY)
    assert source_again.Cn == pytest.approx(source.Cn)
    with pytest.raises(ValueError, match="unsupported sideslip_angle_policy"):
        presets._make_aero(
            stage,
            catalog_yaml_path=catalog_yaml,
            sideslip_angle_policy_override="unknown",
        )


def test_every_two_stage_catalog_uses_declared_mass_semantics() -> None:
    """Record count never overrides the catalog's explicit mass semantics."""
    catalog = rockets._discover_catalog()
    registry = presets._registry()
    checked = []
    snapshot_catalogs = []
    component_catalogs = []
    for rocket_id, entry in catalog.items():
        stage_count = (
            len(entry.inline_stages_metadata)
            if entry.inline_stages_metadata
            else len(entry.stages)
        )
        if stage_count != 2:
            continue
        checked.append(rocket_id)
        preset = registry[rocket_id]
        mass = presets._mass_properties(preset)
        expected_initial_kg = preset.mass_dry + preset.mass_propellant
        assert len(preset.stages) == 2, rocket_id
        if preset.stage_mass_semantics == "configuration_snapshots":
            snapshot_catalogs.append(rocket_id)
            represented_initial_kg = (
                preset.stages[0].mass_dry + preset.stages[0].mass_propellant
            )
            expected_semantics = (
                presets.m13_py.mass_properties.StageMassSemantics.ConfigurationSnapshots
            )
        else:
            component_catalogs.append(rocket_id)
            represented_initial_kg = sum(
                stage.mass_dry + stage.mass_propellant for stage in preset.stages
            )
            expected_semantics = (
                presets.m13_py.mass_properties.StageMassSemantics.ComponentStack
            )
        assert represented_initial_kg == pytest.approx(expected_initial_kg), rocket_id
        assert mass.stage_mass_semantics == expected_semantics, rocket_id
        assert mass.total_mass_initial == pytest.approx(expected_initial_kg), rocket_id
        assert mass.get_mass(0.0) == pytest.approx(expected_initial_kg), rocket_id

    assert ROCKET_ID in checked
    assert ROCKET_ID in snapshot_catalogs
    assert "asmp_lite" in component_catalogs
    assert len(checked) >= 11


def test_catalog_variant_seed_is_valid_and_uses_intact_configuration() -> None:
    draft = vehicles._catalog_rocket_draft_seed(ROCKET_ID, "Raj variant")
    assert draft.aerodynamics is not None
    assert draft.aerodynamics.sideslip_angle_policy == "axial_yaw_plane"
    assert draft.mass_properties is not None
    assert draft.frame is not None
    assert draft.frame.length_m == 4.219
    assert draft.mass_properties.wet.mass_kg == 621.39045
    assert draft.mass_properties.wet.cg_x_m == 2.448802
    assert draft.mass_properties.dry.mass_kg == 204.64245
    assert draft.mass_properties.dry.cg_x_m == 1.995907
    assert len(draft.stages) == 2
    booster, warhead = draft.stages
    assert booster.fin_location == "canard"
    assert warhead.fin_location == "tail"
    # UI-fork regression: the catalog library displays a deterministic
    # canard planform.  The backend fork must carry the exact same six values
    # or Page 1.7 rejects the unchanged Raj fork as incomplete.
    assert booster.canard_geom is not None
    body_length = 4.219 - min(4.219 * 0.25, 0.397 * 5.0)
    root_chord = min(body_length * 0.22, 0.397 * 4.5)
    span = 0.397 * 1.05
    assert booster.canard_geom.root_chord_m == pytest.approx(root_chord)
    assert booster.canard_geom.tip_chord_m == pytest.approx(root_chord * 0.45)
    assert booster.canard_geom.span_m == pytest.approx(span)
    assert booster.canard_geom.sweep_deg == pytest.approx(
        math.degrees(math.atan2(root_chord * 0.25, span))
    )
    assert booster.canard_geom.thickness_m == pytest.approx(0.397 * 0.03)
    assert booster.canard_geom.position_from_tail_m == pytest.approx(
        4.219 - (4.219 * 0.25 + body_length * 0.1)
    )
    assert warhead.canard_geom is None
    assert booster.fin_set_id == "warhead_control_fins"
    assert warhead.fin_set_id == "warhead_control_fins"
    assert not hasattr(booster, "separation_time_s")
    assert booster.mass_properties is not None
    assert booster.mass_properties.wet.mass_kg == 621.39045
    assert booster.mass_properties.wet.cg_x_m == 2.448802
    assert booster.mass_properties.wet.inertia_kgm2 == (13.434399, 538.321029, 538.321029)
    assert booster.mass_properties.dry.mass_kg == 204.64245
    assert warhead.propulsion is not None
    assert warhead.propulsion.kind == "coast"
    assert warhead.propulsion.propellant_mass_kg == 0.0
    assert warhead.mass_properties is not None
    assert warhead.mass_properties.wet.mass_kg == 107.745184
    assert warhead.mass_properties.dry.mass_kg == 107.745184
    assert warhead.mass_properties.wet.cg_x_m == 1.060379
    assert warhead.mass_properties.dry.cg_x_m == 1.060379
    assert warhead.mass_properties.wet.inertia_kgm2 == (1.833941, 13.866809, 13.866809)
    assert warhead.mass_properties.dry.inertia_kgm2 == (1.833941, 13.866809, 13.866809)
    vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": ROCKET_ID,
            "name": "Raj variant",
            "draftPatch": draft.model_dump(by_alias=True),
        }
    )

    # Exact browser-wire regression for the screenshot failure: the passive
    # warhead is an explicit coast stage, never solid-with-zero-propellant.
    browser_patch = draft.model_dump(by_alias=True)
    assert "separationTimeS" not in browser_patch["stages"][0]
    browser_patch["stages"][1]["propulsion"] = {
        "name": "Raj Warhead",
        "kind": "coast",
        "dryMassKg": 107.745184,
        "propellantMassKg": 0.0,
        "propulsionMode": "manual",
        "thrustCurveRef": None,
    }
    vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": ROCKET_ID,
            "name": "Raj browser variant",
            "draftPatch": browser_patch,
        }
    )


def test_cg_migration_direction_is_not_hardcoded_to_tail_propellant() -> None:
    mass = vehicles.MassPropertiesSpec.model_validate(
        {
            "wet": {"massKg": 10.0, "cgXM": 1.0, "inertiaKgm2": [1.0, 2.0, 2.0]},
            "dry": {"massKg": 8.0, "cgXM": 1.2, "inertiaKgm2": [0.8, 1.8, 1.8]},
        }
    )
    assert mass.wet.cg_x_m < mass.dry.cg_x_m


def test_runtime_builds_with_stage_specific_aero() -> None:
    sim = presets.build_simulator(
        ROCKET_ID,
        dt=0.05,
        duration=1.0,
        stop_on_ground_impact=False,
    )
    sim.initialize(
        [0.0, 0.0, -1.0],
        [0.0, 0.0, -0.1],
        presets.vertical_launch_quat(),
        [0.0, 0.0, 0.0],
        -1.0,
    )
    assert sim.step([0.0, 0.0, 0.0, 0.0])
    assert math.isfinite(sim.snapshot.mass)


def test_powered_stage_without_thrust_fails_loud(tmp_path: Path) -> None:
    rocket = tmp_path / "bad"
    stage = rocket / "stages/booster"
    stage.mkdir(parents=True)
    (stage / "rocket_properties.yaml").write_text(
        """schema_version: {major: 2, minor: 0}
meta: {id: booster, display_name: Booster, family: tactical_ballistic_missile}
geometry: {length_m: 1.0, diameter_m: 0.1}
mass:
  mass_dry_kg: 1.0
  mass_propellant_kg: 1.0
  cg_dry_body_m: [0.5, 0.0, 0.0]
  inertia_dry: {Ixx: 1.0, Iyy: 1.0, Izz: 1.0}
  inertia_full: {Ixx: 1.0, Iyy: 1.0, Izz: 1.0}
stages:
  - stage_id: main
    propellant: solid
    solid: {}
    role: boost
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="missing thrust_curve.csv"):
        rockets._discover_catalog(tmp_path)
