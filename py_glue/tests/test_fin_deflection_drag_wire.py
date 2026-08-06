# SPDX-License-Identifier: Apache-2.0
"""Production Python-factory wire for legacy CAD and CH-DEF tables."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from m13_py.server import presets


ROOT = Path(__file__).resolve().parents[2]
RAJ = ROOT / "web/public/data/rocket_models/rocket_canard_warhead_raj"


def _evaluate(model, deflection_deg: float):
    speed_m_s = 680.0  # Mach 2 at the explicitly supplied 340 m/s sound speed
    return model.compute_state(
        [speed_m_s, 0.0, 0.0],
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0, 0.0],
        100_000.0,
        0.5,
        [math.radians(deflection_deg)] * 4,
        motor_on=True,
        sound_speed=340.0,
    )


def test_raj_catalog_cad_changes_hot_path_axial_coefficient() -> None:
    """Changing fin deflection consumes CAD in C++ rather than dead data."""
    preset = presets.get_preset("rocket_canard_warhead_raj")
    model, report = presets._make_aero(
        preset, catalog_yaml_path=RAJ / "rocket_properties.yaml"
    )

    zero = _evaluate(model, 0.0)
    deflected = _evaluate(model, 8.0)

    assert report.fin_drag_source == "catalog"
    assert report.fin_drag_mach_count == 10
    assert report.fin_drag_delta_count == 7
    assert list(zero.fin_drag) == [0.0] * 4
    assert list(deflected.fin_drag) == pytest.approx([0.0175925] * 4)
    assert deflected.CA - zero.CA == pytest.approx(4.0 * 0.0175925)


def test_raj_warhead_ch_def_reaches_hinge_load_channel() -> None:
    """CH-DEF reaches the diagnostic servo-load output, not body moments."""
    preset = presets.get_preset("rocket_canard_warhead_raj")
    warhead = presets._stage_aero_preset(preset, 1)
    model, report = presets._make_aero(
        warhead,
        catalog_yaml_path=RAJ / "stages/warhead/rocket_properties.yaml",
    )

    state = _evaluate(model, 8.0)
    assert report.fin_ch_d_grid_present is True
    assert list(state.hinge_moment_coeff) == pytest.approx([-0.0379] * 4)


def test_absent_optional_cad_preserves_zero_drag() -> None:
    preset = presets.get_preset("rocket_canard_warhead_raj")
    model, report = presets._make_aero(preset, catalog_yaml_path=None)
    state = _evaluate(model, 8.0)
    assert report.fin_drag_source == "default_none"
    assert list(state.fin_drag) == [0.0] * 4


def test_declared_missing_cad_fails_loud(tmp_path: Path) -> None:
    yml = tmp_path / "rocket_properties.yaml"
    yml.write_text(
        "schema_version:\n  major: 2\n  minor: 0\n"
        "aero:\n  fin_deflection_drag_csv: missing.csv\n",
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError, match="declared fin-deflection drag"):
        presets._resolve_fin_drag_interpolator(yml)
