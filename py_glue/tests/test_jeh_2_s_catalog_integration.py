"""JEH 2 S catalog promotion: provenance, API, preset, and runtime reach."""
from __future__ import annotations

import csv
import hashlib
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app
from m13_py.server import presets, rockets
from tools.import_ansys_fin_drag import runtime_text as fin_drag_runtime_text
from tools.import_datcom_ca_workbook import runtime_text


ROCKET_ID = "jeh_2_s"
ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "web/public/data/rocket_models" / ROCKET_ID


@pytest.fixture(scope="module", autouse=True)
def _fresh_catalog() -> None:
    rockets._invalidate_cache()
    presets._invalidate_cache()
    yield
    rockets._invalidate_cache()
    presets._invalidate_cache()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_source_exact_runtime_assets_keep_declared_hashes() -> None:
    expected = {
        "stages/booster/aero_coeffs.csv": "c792f9a980a8c457cefb23774238fc922310aa1cbcf450c9d16bbe675397d7a8",
        "stages/booster/damping_coeffs.csv": "0c3c02d93b7e21a8db518f6038665d14d1bc72657693a9767d48de0ae030f6a3",
        "stages/booster/fin_deflection_coeffs.csv": "f5af3070c9dda40aa6594d47ecebb5928b1deb9af44aa3f262dd4fcc523b77c6",
        "stages/booster/fin_deflection_drag.csv": "c6b9a71eb222627bdb1e366b01f6d356a1efb1f9dd338129d90cafabdea81477",
        "stages/booster/launcher_support_caa.csv": "fef7bcbdc171951111ae2385c1d51256b920a6a1931f5dc2b4f5255c8762af80",
        "stages/booster/roll_aero_coeffs.csv": "1410901dbf3dcf6eed703f94517e59170d19a08fbb6eff6911be7be1da8068b4",
        "stages/booster/thrust_curve.csv": "92154629fab0afa214cc5925ac41dd8d6129e8afffdb9c65b69d38638536445e",
        "stages/warhead/aero_coeffs.csv": "64a700f23799be8a79f1dfb0969958384977dc0c9867c8ca227ad1c76a7cf170",
        "stages/warhead/damping_coeffs.csv": "4eb4cc59058cc15d470c54d5dac668920933b82e10c2119988fbe0edc786801f",
        "stages/warhead/fin_deflection_coeffs.csv": "c56e78caf46c856189049bb0df99dd0750c820ff1d23f1dec3d00b91f7d965e0",
        "stages/warhead/fin_deflection_drag.csv": "72d48f68f302cfb2ec7eb855260376152aefca04469eeab54319049e11b00287",
        "stages/warhead/roll_aero_coeffs.csv": "d1a9fed158a19ee736411e07794b4255ec1c10d150be782453fd6fef18f9f402",
        "stages/warhead/thrust_curve.csv": "83618ebe3f22219f1630042fe55887390f4e1ed5fddc84b2a935fb7f7931a1db",
        "provenance/booster_ca_motor_on_source.csv": "17e98318378023d8b9f6739a67fd53737d03fbad38da9a96ac5c7703f38c464e",
        "provenance/booster_ca_motor_off_source.csv": "125707758f3615db9a2fe6d3f4cd02ec3680f348726b83f46443aec40f6f8fcd",
        "provenance/warhead_ca_motor_on_source.csv": "c9f365938dfb5a1cef07c483cd3ff51485bb26c307c64e7a520e4dcce7d310b5",
        "provenance/warhead_ca_motor_off_source.csv": "ac313211f80c6f273190bfc407def11d84490d3e8b99a24fb3132a38b7113859",
        "provenance/booster_fin_deflection_drag_total_source.csv": "4be5eaa30d1169e465a8f52aec8d36b8bde97bb2405088b5fec4cd17c853e143",
        "provenance/warhead_fin_deflection_drag_total_source.csv": "e4eab7b4a064b615c18b7a5ca90bd36b8023bfaeb03114012c736a395e48e097",
    }
    assert {name: _sha256(CATALOG / name) for name in expected} == expected


def test_runtime_ca_tables_are_reproducible_from_full_datcom_grids() -> None:
    booster = CATALOG / "stages/booster"
    warhead = CATALOG / "stages/warhead"
    provenance = CATALOG / "provenance"
    for stage_dir, source_name, runtime_name in [
        (booster, "booster_ca_motor_on_source.csv", "ca_3d_coeffs_motor_on.csv"),
        (booster, "booster_ca_motor_off_source.csv", "ca_3d_coeffs_motor_off.csv"),
        (warhead, "warhead_ca_motor_on_source.csv", "ca_3d_coeffs_motor_on.csv"),
        (warhead, "warhead_ca_motor_off_source.csv", "ca_3d_coeffs_motor_off.csv"),
    ]:
        assert (stage_dir / runtime_name).read_text() == runtime_text(
            provenance / source_name
        )


def test_datcom_ca_preserves_authored_reynolds_dependence() -> None:
    source = CATALOG / "provenance/booster_ca_motor_on_source.csv"
    rows = list(csv.DictReader(source.open()))
    values = {
        float(row["Reynolds"]): float(row["CA"])
        for row in rows
        if float(row["Mach"]) == 0.3 and float(row["alpha_deg"]) == 0.0
    }
    assert len(values) == 7
    assert len(set(values.values())) > 1


@pytest.mark.parametrize(
    ("stage", "source_name", "counts"),
    [
        ("booster", "booster_fin_deflection_drag_total_source.csv", (10, 7)),
        ("warhead", "warhead_fin_deflection_drag_total_source.csv", (12, 7)),
    ],
)
def test_each_stage_fin_drag_is_reproducible_and_runtime_loaded(
    stage: str, source_name: str, counts: tuple[int, int]
) -> None:
    stage_dir = CATALOG / "stages" / stage
    runtime = stage_dir / "fin_deflection_drag.csv"
    source = CATALOG / "provenance" / source_name
    assert runtime.read_text() == fin_drag_runtime_text(source)

    resolved = presets._resolve_fin_drag_interpolator(
        stage_dir / "rocket_properties.yaml"
    )
    assert resolved.source == "catalog"
    assert (resolved.grid_mach_count, resolved.grid_delta_count) == counts
    assert resolved.cd_interp is not None
    assert resolved.cd_interp([0.3, 0.0]) == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("stage_index", "stage", "expected_per_fin"),
    [(0, "booster", 0.005125), (1, "warhead", 0.081175)],
)
def test_each_stage_fin_drag_reaches_cpp_axial_channel(
    stage_index: int, stage: str, expected_per_fin: float
) -> None:
    preset = presets.get_preset(ROCKET_ID)
    stage_preset = presets._stage_aero_preset(preset, stage_index)
    model, report = presets._make_aero(
        stage_preset,
        catalog_yaml_path=CATALOG / f"stages/{stage}/rocket_properties.yaml",
    )

    def evaluate(deflection_deg: float):
        return model.compute_state(
            [680.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0, 0.0],
            100_000.0,
            0.5,
            [math.radians(deflection_deg)] * 4,
            motor_on=True,
            sound_speed=340.0,
        )

    zero = evaluate(0.0)
    deflected = evaluate(8.0)
    assert report.fin_drag_source == "catalog"
    assert list(zero.fin_drag) == [0.0] * 4
    assert list(deflected.fin_drag) == pytest.approx([expected_per_fin] * 4)
    assert deflected.CA - zero.CA == pytest.approx(4.0 * expected_per_fin)


def test_booster_inherits_raj_launcher_caa_and_reaches_cpp() -> None:
    raj_caa = (
        ROOT
        / "web/public/data/rocket_models/rocket_canard_warhead_raj"
        / "stages/booster/launcher_support_caa.csv"
    )
    jeh_caa = CATALOG / "stages/booster/launcher_support_caa.csv"
    assert jeh_caa.read_bytes() == raj_caa.read_bytes()

    booster_yaml = CATALOG / "stages/booster/rocket_properties.yaml"
    resolved = presets._resolve_launcher_support_caa(booster_yaml)
    assert resolved.source == "catalog"
    assert (resolved.mach_count, resolved.reynolds_count) == (10, 5)

    preset = presets.get_preset(ROCKET_ID)
    stage_preset = presets._stage_aero_preset(preset, 0)
    model, report = presets._make_aero(
        stage_preset,
        catalog_yaml_path=booster_yaml,
    )
    assert model.has_launcher_support_axial_table()
    assert report.launcher_support_caa_source == "catalog"
    assert model.launcher_support_axial_coefficient(
        3.0, 6.0e7
    ) == pytest.approx(0.456, abs=1.0e-7)

    warhead = presets._resolve_launcher_support_caa(
        CATALOG / "stages/warhead/rocket_properties.yaml"
    )
    assert warhead.source == "default_none"
    assert warhead.interpolator is None


def test_catalog_and_rest_expose_both_powered_stages() -> None:
    entry = rockets._discover_catalog()[ROCKET_ID]
    assert entry.is_multi_stage
    assert [stage.stage_id for stage in entry.stages] == ["booster", "warhead"]

    client = TestClient(create_app())
    summary = client.get(f"/api/rockets/{ROCKET_ID}")
    assert summary.status_code == 200
    assert summary.json()["stages"] == ["booster", "warhead"]

    booster = client.get(
        f"/api/rockets/{ROCKET_ID}/thrust-curve", params={"stage": "booster"}
    )
    warhead = client.get(
        f"/api/rockets/{ROCKET_ID}/thrust-curve", params={"stage": "warhead"}
    )
    assert booster.status_code == warhead.status_code == 200
    assert len(booster.json()["points"]) == 24734
    assert len(warhead.json()["points"]) == 18342
    assert math.isclose(booster.json()["burn_time_s"], 37.04990006257584)
    assert math.isclose(warhead.json()["burn_time_s"], 15.228987499994268)
    assert math.isclose(booster.json()["points"][-1]["t_s"], 37.1086334356407)
    assert math.isclose(warhead.json()["points"][0]["t_s"], 0.0008333333333333334)
    assert math.isclose(warhead.json()["points"][-1]["t_s"], 15.284999999994218)

    for stage_index, expected_rows in [(0, 70), (1, 84)]:
        status = client.get(
            f"/api/rockets/{ROCKET_ID}/aero-status",
            params={"stage_index": stage_index},
        )
        assert status.status_code == 200
        fin_drag = next(
            row
            for row in status.json()["files"]
            if row["kind"] == "fin_deflection_drag"
        )
        assert fin_drag["status"] == "loaded"
        assert fin_drag["rows"] == expected_rows
        capability = next(
            row
            for row in status.json()["capabilities"]
            if row["kind"] == "fin_drag"
        )
        assert capability["state"] == "runtime_live"
        launcher_caa = next(
            row
            for row in status.json()["files"]
            if row["kind"] == "launcher_support_caa"
        )
        if stage_index == 0:
            assert launcher_caa["status"] == "loaded"
            assert launcher_caa["rows"] == 50
            assert launcher_caa["grid_dims"] == "10 Mach × 5 Re/m = 50 cells"
        else:
            assert launcher_caa["status"] == "missing"
            assert launcher_caa["filename"] is None


def test_preset_and_cpp_mass_model_keep_both_stage_masses() -> None:
    preset = presets._registry()[ROCKET_ID]
    assert [stage.name for stage in preset.stages] == ["booster", "warhead"]
    assert all(stage.has_motor for stage in preset.stages)
    assert preset.stages[0].fin_location == "canard"
    assert preset.stages[1].fin_location == "tail"
    assert preset.stages[0].fin_set_id == "warhead_control_fins"
    assert preset.stages[1].fin_set_id == "warhead_control_fins"
    assert math.isclose(preset.xcg_dry, 3.269, abs_tol=1e-12)
    assert math.isclose(preset.xcg_full, 4.318, abs_tol=1e-12)

    mass = presets._mass_properties(preset)
    assert mass.is_multi_stage is True
    assert mass.num_stages == 2
    assert math.isclose(mass.total_mass_initial, 2663.053, abs_tol=1e-9)
    assert math.isclose(preset.stages[1].mass_dry, 242.623, abs_tol=1e-12)
    assert math.isclose(preset.stages[1].mass_propellant, 99.340, abs_tol=1e-12)


@pytest.mark.parametrize(
    ("stage", "counts"),
    [("booster", (10, 13, 7)), ("warhead", (10, 13, 7))],
)
def test_each_stage_uses_distinct_motor_state_ca_tables(
    stage: str, counts: tuple[int, int, int]
) -> None:
    result = presets._resolve_ca_3d_pair(
        CATALOG / f"stages/{stage}/rocket_properties.yaml"
    )
    assert result.source == "catalog_pair"
    assert result.ca_3d is not None
    assert result.ca_motor_off is not None
    assert (
        result.grid_mach_count,
        result.grid_alpha_count,
        result.grid_reynolds_count,
    ) == counts
    query = [0.3, 4.0, 1.0e6]
    assert abs(result.ca_3d(query) - result.ca_motor_off(query)) > 1.0e-12


def test_runtime_builds_and_steps_with_catalog_physics() -> None:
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
