from __future__ import annotations

import pytest

from m13_py.server import catalog_scenarios, scenario_run_builder
from m13_py.server import controls_design


def test_agm88_catalog_glide_tuning_reaches_live_run_request() -> None:
    scenario = catalog_scenarios.build_catalog_scenario(
        "agm88_lite",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )

    guidance = scenario.gnc_draft["guidance"]
    assert guidance["liftDragRatio"] == pytest.approx(24_355.9 / 8_000.0)
    assert [segment["lawId"] for segment in guidance["program"]] == [
        "ballistic",
        "glide",
        "clos",
    ]
    assert guidance["program"][1]["guardValue"] == pytest.approx(8_000.0)

    request = scenario_run_builder.build_run_request(scenario)
    assert request.mission_type == "glide"
    assert request.control_backend == "sliding-mode-control"
    assert request.control_params is not None
    assert request.control_params.smc_k_pitch == pytest.approx(10.0)
    assert request.control_params.smc_k_yaw == pytest.approx(10.0)
    assert request.guidance_params is not None
    assert request.guidance_params.lift_drag_ratio == pytest.approx(
        24_355.9 / 8_000.0
    )


def test_agm88_control_airframe_extracts_without_geodetic_fallback() -> None:
    airframe = controls_design.extract_airframe("agm88_lite")

    assert airframe.ixx_kgm2 > 0.0
    assert airframe.iyy_kgm2 > 0.0
