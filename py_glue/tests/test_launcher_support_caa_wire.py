"""Optional launcher-support CAA catalog wire.

The source table is aerodynamic data.  It is parsed by the aero layer,
interpolated by ``AerodynamicsModel``, and never accepted inside
``launcher_config``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.presets import (  # noqa: E402
    _load_launcher_support_caa_csv,
    _make_aero,
    _mass_properties,
    _resolve_launcher_support_caa,
    _stage_aero_preset,
    get_preset,
)
from m13_py.server import reference_trajectory as reference_mod  # noqa: E402


RAJ_STAGE = (
    ROOT
    / "web/public/data/rocket_models/rocket_canard_warhead_raj"
    / "stages/booster"
)
M397_STAGE = (
    ROOT
    / "web/public/data/rocket_models/rocket_canard_warhead_mex397"
    / "stages/booster"
)
LEGACY = next(
    path
    for base in (ROOT, ROOT.parent, ROOT.parent / "sim")
    if base.is_dir()
    for path in base.iterdir()
    if path.is_dir() and path.name.endswith("simulator_rajeh_v4")
)


def _legacy_caa_rows() -> list[list[float]]:
    lines = (
        LEGACY / "RAJEH_AERO_S1.dat"
    ).read_text(encoding="utf-8").splitlines()
    section = next(
        index for index, line in enumerate(lines) if line.strip() == "CAA"
    )
    rows = [
        [float(value) for value in lines[section + offset].split()]
        for offset in range(1, 6)
    ]
    assert all(len(row) == 10 for row in rows)
    return rows


def _raj_aero_model():
    preset = get_preset("rocket_canard_warhead_raj")
    stage = _stage_aero_preset(preset, 0)
    model, report = _make_aero(
        stage,
        catalog_yaml_path=RAJ_STAGE / "rocket_properties.yaml",
    )
    return model, report


def test_raj_launcher_support_caa_is_exact_catalog_grid() -> None:
    grid = _load_launcher_support_caa_csv(
        RAJ_STAGE / "launcher_support_caa.csv"
    )
    assert grid.mach_axis == [
        0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0,
    ]
    assert grid.reynolds_axis_per_m == [
        1.0e5, 5.0e5, 1.0e6, 1.0e7, 6.0e7,
    ]
    assert len(grid.caa) == 50
    # Runtime layout is [Mach][Re], while these probes map back to the
    # source deck's [Re][Mach] endpoints.
    assert grid.caa[0] == pytest.approx(0.436)
    assert grid.caa[4] == pytest.approx(0.302)
    assert grid.caa[5 * 5 + 4] == pytest.approx(0.456)
    assert grid.caa[-1] == pytest.approx(0.182)


def test_m397_catalog_has_aero_support_but_no_authored_separation_time() -> None:
    grid = _load_launcher_support_caa_csv(
        M397_STAGE / "launcher_support_caa.csv"
    )
    assert grid.mach_axis == [
        0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0,
    ]
    assert grid.reynolds_axis_per_m == [
        1.0e5, 5.0e5, 1.0e6, 3.0e6, 5.0e6,
    ]
    assert len(grid.caa) == 50

    preset = get_preset("rocket_canard_warhead_mex397")
    stage0 = _stage_aero_preset(preset, 0)
    model, report = _make_aero(
        stage0,
        catalog_yaml_path=M397_STAGE / "rocket_properties.yaml",
    )
    assert report.launcher_support_caa_source == "catalog"
    assert model.has_launcher_support_axial_table()

    assert preset.stages[0].separation_trigger == "Burnout"
    assert preset.stages[0].gnc_separation_logic is None
    mass = _mass_properties(preset)
    # The raw, unsigned physical fixture has no authored 75.57 s command.
    # Its only fallback is the motor's real burnout boundary. A compiled GNC
    # command replaces this fallback; that precedence is covered by
    # test_gnc_discrete_command_run_wire.py.
    assert mass.pending_separation_stage_index(23.54, 0.0, 0.0) == -1
    assert mass.pending_separation_stage_index(23.55, 0.0, 0.0) == 0


def test_m397_guidance_correction_reference_reaches_frg_runtime(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(
        reference_mod,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "reference_trajectories.db",
    )
    generated = reference_mod.create_engineering_source_compatibility_reference(
        rocket_id="rocket_canard_warhead_mex397",
        case_id="m397_hl2t16",
        mission_solve_request={
            "rocket_model_id": "rocket_canard_warhead_mex397",
            "reference_case_id": "m397_hl2t16",
            "purpose": "m397_source_compatibility_replay",
        },
        lateral_velocity_error_weight=20.0,
        lateral_cross_track_sign=1.0,
    )
    frg = reference_mod._authoritative_frg_reference_projection(  # noqa: SLF001
        generated,
        {
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
            "guidance_correction",
            "burnout_reference",
        },
    )
    gama = frg["gama_correction"]
    assert gama["L_x"] == pytest.approx(1.070329)
    assert gama["L_y"] == pytest.approx(1.861939)
    assert gama["L_v"] == pytest.approx(225.611699)
    assert gama["L_gama"] == pytest.approx(252673.564691)
    assert gama["reference"]["time_s"][0] == pytest.approx(30.03)
    assert len(gama["reference"]["time_s"]) == 438

    binding = {
        "rocket_id": "rocket_canard_warhead_mex397",
        "case_id": "m397_hl2t16",
        "artifact_sha256": generated.generation["generation_artifact_sha256"],
        "source_artifact_sha256": generated.generation["source_artifact_sha256"],
        "mission_solve_request_sha256": generated.generation[
            "mission_solve_request_sha256"
        ],
        "runtime_acceptance": generated.generation[
            "guidance_reference_runtime_acceptance"
        ],
        "ready_for_guidance_replay": True,
        "applied_components": [
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
            "guidance_correction",
            "burnout_reference",
        ],
    }
    reference_mod.validate_fused_runtime_reference(
        preset="rocket_canard_warhead_mex397",
        binding=binding,
        frg_params=frg,
        run_purpose="gnc_design",
    )
    drifted = dict(frg)
    drifted["gama_correction"] = dict(gama)
    drifted["gama_correction"]["L_v"] = gama["L_v"] + 1.0
    with pytest.raises(ValueError, match="gama_correction"):
        reference_mod.validate_fused_runtime_reference(
            preset="rocket_canard_warhead_mex397",
            binding=binding,
            frg_params=drifted,
            run_purpose="gnc_design",
        )


def test_all_50_catalog_cells_match_executed_legacy_source_deck() -> None:
    grid = _load_launcher_support_caa_csv(
        RAJ_STAGE / "launcher_support_caa.csv"
    )
    legacy_rows = _legacy_caa_rows()  # legacy layout: [Re][Mach]
    for reynolds_index, legacy_row in enumerate(legacy_rows):
        for mach_index, expected in enumerate(legacy_row):
            actual = grid.caa[
                mach_index * len(grid.reynolds_axis_per_m) + reynolds_index
            ]
            assert actual == pytest.approx(expected, abs=0.0)


def test_raj_launcher_support_caa_reaches_aero_interpolator() -> None:
    resolved = _resolve_launcher_support_caa(
        RAJ_STAGE / "rocket_properties.yaml"
    )
    assert resolved.source == "catalog"
    assert resolved.mach_count == 10
    assert resolved.reynolds_count == 5
    assert resolved.interpolator is not None
    model, report = _raj_aero_model()
    assert model.has_launcher_support_axial_table()
    assert report.launcher_support_caa_source == "catalog"
    assert report.launcher_support_caa_mach_count == 10
    assert report.launcher_support_caa_reynolds_count == 5
    assert model.launcher_support_axial_coefficient(
        3.0, 6.0e7
    ) == pytest.approx(float(np.float32(0.456)), rel=0.0, abs=0.0)


@pytest.mark.parametrize(
    ("mach", "reynolds_per_m"),
    [
        (0.1, 1.0e3),
        (0.4, 3.0e5),
        (2.5, 5.0e6),
        (6.5, 3.5e7),
        (9.0, 1.0e8),
    ],
)
def test_runtime_interpolation_matches_legacy_interpolm(
    mach: float,
    reynolds_per_m: float,
) -> None:
    f32 = np.float32
    mach_axis = [
        f32(value)
        for value in (0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0, 6.0, 7.0, 8.0)
    ]
    reynolds_axis = [
        f32(value)
        for value in (1.0e5, 5.0e5, 1.0e6, 1.0e7, 6.0e7)
    ]
    values = [
        [f32(value) for value in row]
        for row in _legacy_caa_rows()
    ]

    def interval(
        axis: list[np.float32],
        query: float,
    ) -> tuple[int, np.float32]:
        bounded = f32(max(axis[0], min(axis[-1], f32(query))))
        upper = next(
            (index for index in range(1, len(axis)) if bounded <= axis[index]),
            len(axis) - 1,
        )
        lower = upper - 1
        fraction = f32(
            f32(bounded - axis[lower])
            / f32(axis[upper] - axis[lower])
        )
        return lower, fraction

    mach_index, mach_fraction = interval(mach_axis, mach)
    reynolds_index, reynolds_fraction = interval(
        reynolds_axis,
        reynolds_per_m,
    )
    low = f32(
        values[reynolds_index][mach_index]
        + f32(
            f32(
                values[reynolds_index][mach_index + 1]
                - values[reynolds_index][mach_index]
            )
            * mach_fraction
        )
    )
    high = f32(
        values[reynolds_index + 1][mach_index]
        + f32(
            f32(
                values[reynolds_index + 1][mach_index + 1]
                - values[reynolds_index + 1][mach_index]
            )
            * mach_fraction
        )
    )
    expected = f32(low + f32(f32(high - low) * reynolds_fraction))

    model, _report = _raj_aero_model()
    assert model.launcher_support_axial_coefficient(
        mach,
        reynolds_per_m,
    ) == pytest.approx(
        float(expected),
        rel=0.0,
        abs=0.0,
    )


def test_missing_optional_table_is_valid_for_other_rockets(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "rocket_properties.yaml"
    manifest.write_text(
        "schema_version: {major: 2, minor: 0}\n"
        "aero: {aero_coeffs_csv: aero_coeffs.csv}\n",
        encoding="utf-8",
    )
    resolved = _resolve_launcher_support_caa(manifest)
    assert resolved.source == "default_none"
    assert resolved.interpolator is None


def test_declared_but_missing_table_fails_loud(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "rocket_properties.yaml"
    manifest.write_text(
        "schema_version: {major: 2, minor: 0}\n"
        "aero:\n"
        "  aero_coeffs_csv: aero_coeffs.csv\n"
        "  launcher_support_caa_csv: absent.csv\n",
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match="launcher-support CAA"):
        _resolve_launcher_support_caa(manifest)
