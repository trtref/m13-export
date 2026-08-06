import pytest

from m13_py.server import missions
from m13_py.server.launch_azimuth import physical_launch_heading_deg
from m13_py.server.scenario_run_builder import _apply_mission_draft


def test_draft_schema_preserves_explicit_mode_and_unset_draft_value():
    explicit = missions.LaunchSetupSpec(
        elevation_deg=60, azimuth_mode="target", azimuth_deg=231
    )
    unset = missions.LaunchSetupSpec(elevation_deg=60, azimuth_deg=231)
    assert explicit.azimuth_mode == "target"
    assert unset.azimuth_mode is None
    assert "azimuth_mode" not in unset.model_dump(exclude_none=True)


def test_sign_readiness_rejects_target_mode_without_distinct_target_bearing():
    draft = missions.SimulationScenarioDraft(
        launch_site=missions.LaunchSiteSpec(
            site_name="A", lat_deg=10, lon_deg=20, alt_m=0
        ),
        launch_setup=missions.LaunchSetupSpec(
            elevation_deg=60, azimuth_mode="target", azimuth_deg=222
        ),
        target_type="stationary",
        target={"type": "stationary", "lat_deg": 10, "lon_deg": 20, "alt_m": 0,
                "radius_m": 10, "cep_m": 10, "altitude_mode": "absolute"},
    )
    assert "unique bearing" in (missions._target_azimuth_unavailable_reason(draft) or "")
    draft.target = {"type": "stationary", "lat_deg": 10, "lon_deg": 21,
                    "alt_m": 0, "radius_m": 10, "cep_m": 10,
                    "altitude_mode": "absolute"}
    assert missions._target_azimuth_unavailable_reason(draft) is None


def test_scenario_compiler_applies_aiming_offset_to_manual_firing_azimuth():
    payload: dict[str, object] = {}
    _apply_mission_draft(
        payload,
        {
            "launchSetup": {
                "elevationDeg": 70,
                "azimuthMode": "manual",
                "azimuthDeg": 67.29016577,
                "aimingAzimuthOffsetDeg": 0.202296,
            }
        },
    )
    assert payload["launch_pitch_deg"] == pytest.approx(70.0)
    assert payload["launch_heading_deg"] == pytest.approx(67.08786977)


def test_scenario_compiler_derives_target_bearing_before_aiming_offset():
    payload: dict[str, object] = {}
    _apply_mission_draft(
        payload,
        {
            "launchSite": {"latDeg": 0, "lonDeg": 0, "altM": 0},
            "launchSetup": {
                "elevationDeg": 60,
                "azimuthMode": "target",
                "azimuthDeg": 231,
                "aimingAzimuthOffsetDeg": 2,
            },
            "target": {
                "type": "stationary",
                "latDeg": 0,
                "lonDeg": 1,
                "altM": 0,
                "altitudeMode": "absolute",
            },
        },
    )
    assert payload["launch_heading_deg"] == pytest.approx(88.0)


def test_physical_heading_wraps_after_offset():
    assert physical_launch_heading_deg(1.0, 2.0) == pytest.approx(359.0)


def test_sign_readiness_rejects_target_mode_without_target():
    draft = missions.SimulationScenarioDraft(
        launch_site=missions.LaunchSiteSpec(
            site_name="A", lat_deg=10, lon_deg=20, alt_m=0
        ),
        launch_setup=missions.LaunchSetupSpec(
            elevation_deg=60, azimuth_mode="target", azimuth_deg=222
        ),
        target_type="none",
        target=None,
    )
    assert "requires a mission target" in (
        missions._target_azimuth_unavailable_reason(draft) or ""
    )
