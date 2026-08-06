from __future__ import annotations

import math

import pytest

import tools.mission_design_campaign as campaign
import tools.write_recommended_mission as mission_writer


def test_recommended_air_launch_canonicalises_compass_azimuth() -> None:
    launch = mission_writer._build_launch(
        {
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 8_000.0,
                "carrier_speed_mps": 280.0,
                "carrier_heading_deg": -0.06,
                "carrier_pitch_deg": -26.4,
            }
        }
    )

    assert launch["azimuth_deg"] == pytest.approx(359.94)
    # The carrier input is allowed to retain its signed representation.
    assert launch["carrier_heading_deg"] == pytest.approx(-0.06)


def test_launch_site_is_a_campaign_run_input() -> None:
    body = {"preset": "sample"}
    result = campaign._apply_launch_site(
        body,
        {"siteName": "Sanaa", "country": "YE", "lat_deg": 15.3694,
         "lon_deg": 44.191, "alt_m": 2250.0},
    )

    assert result is body
    assert result["launch_latitude_deg"] == pytest.approx(15.3694)
    assert result["launch_longitude_deg"] == pytest.approx(44.191)
    assert result["launch_altitude_m"] == pytest.approx(2250.0)


def test_malformed_launch_site_fails_loud() -> None:
    with pytest.raises(ValueError, match="lat_deg/lon_deg/alt_m"):
        campaign._apply_launch_site({}, {"lat_deg": 15.0})


def test_per_rocket_override_changes_metric_without_changing_archetype(monkeypatch) -> None:
    reg = {
        "archetypes": {
            "M-D": {"primary_regime": "glide", "success_metric": "cep"},
        },
        "rockets": {
            "sample": {
                "archetype": "M-D",
                "override": {"success_metric": "intercept"},
            },
        },
    }
    monkeypatch.setattr(campaign, "_catalog", lambda _rid: {
        "mission_envelope": {"status": "derived", "max_range_m": 1000.0},
        "recommended_gnc": {},
    })
    captured = {}

    def build(_client, _rid, arch, _env, _gnc):
        captured.update(arch)
        return {"preset": "sample"}

    monkeypatch.setattr(campaign, "build_mission", build)

    class Response:
        status_code = 500
        text = "expected stop after recipe capture"

    class Client:
        @staticmethod
        def post(_url, json):
            return Response()

    result = campaign.run_one(Client(), "sample", reg)
    assert result["archetype"] == "M-D"
    assert captured["success_metric"] == "intercept"


def test_air_launch_flight_gate_is_independent_of_history_downsampling() -> None:
    body = {
        "dt": 0.01,
        "launch_mode": {"mode": "air"},
        "target_pose": {"position_ned": [12_178.0, 0.0, 0.0]},
        "success_radius_m": 100.0,
    }
    # 34 retained points represent a real 16.5 s / 1,650-integration-step
    # trajectory when history_min_dt=0.5.  The former steps>50 check confused
    # retained samples with integration steps and falsely failed this flight.
    data = {
        "steps": 34,
        "final_time": 16.5,
        "max_altitude": 8_000.0,
        "miss": {"min_range_m": 12.9, "hit": True},
        "history": [
            {"pos_ned": [0.0, 0.0, -8_000.0]},
            {"pos_ned": [12_183.0, 0.0, 0.0]},
        ],
    }
    result = campaign.grade(
        "agm88_lite",
        {"success_metric": "cep", "primary_regime": "glide", "_id": "M-A"},
        {"archetype": "M-A", "air_launch_regime": "glide",
         "air_launch_guidance": "glide", "max_range_m": 24_355.9},
        body,
        data,
    )

    assert result["overall"] == "pass"
    assert result["M4_flew"]["status"] == "pass"


def test_air_launch_mission_replays_gnc_tuning_and_rotates_target(monkeypatch) -> None:
    monkeypatch.setattr(campaign, "_apply_declared_launcher", lambda body, _rid: body)
    body = campaign.build_mission(
        None,
        "agm88_lite",
        {
            "success_metric": "cep",
            "target_range_frac": 0.5,
            "_air_launch_reference": {
                "target_range_frac": 0.5,
                "carrier_pitch_deg": -26.4,
                "carrier_heading_deg": -0.06,
                "success_radius_m": 100.0,
                "control_backend": "sliding-mode-control",
                "control_params": {"smc_k_pitch": 10.0},
                "guidance_program": [
                    {"law_id": "ballistic", "guard": "burnout"},
                    {
                        "law_id": "glide",
                        "guard": "range_to_go_below",
                        "guard_value": 8_000.0,
                    },
                    {"law_id": "clos", "guard": "manual"},
                ],
            },
        },
        {
            "max_range_m": 24_356.0,
            "launch_modes": ["air"],
            "release_altitude_m": 8_000.0,
            "release_speed_mps": 280.0,
            "air_launch_guidance": "glide",
            "ballistic_tof_s": 53.6,
        },
        {
            "navigation": "ekf15",
            "control": "pid-cascade",
            "allocation": "fins",
            "guidance_tuning": {"lift_drag_ratio": 3.0445},
        },
    )

    assert body["mission_type"] == "glide"
    assert body["control_backend"] == "sliding-mode-control"
    assert body["control_params"] == {"smc_k_pitch": 10.0}
    assert body["guidance_params"] == {"lift_drag_ratio": 3.0445}
    assert body["success_radius_m"] == 100.0
    assert body["target_pose"]["position_ned"] == [
        12_178.0 * math.cos(math.radians(-0.06)),
        12_178.0 * math.sin(math.radians(-0.06)),
        -0.0,
    ]


def test_mission_writer_preserves_firing_frame_and_exact_ned_target() -> None:
    heading_deg = -0.06
    ned = [
        12_178.0 * math.cos(math.radians(heading_deg)),
        12_178.0 * math.sin(math.radians(heading_deg)),
        -0.0,
    ]
    block = mission_writer._build_block(
        {
            "rocket": "sample",
            "overall": "pass",
            "archetype": "M-A",
            "regime": "glide",
            "metric": "air_launch_glide",
            "M1_reach": {
                "min_range_m": 76.0,
                "success_radius_m": 100.0,
            },
            "M5_within_envelope": True,
            "request": {
                "dt": 0.01,
                "duration": 107.2,
                "history_min_dt": 0.5,
                "launch_mode": {
                    "mode": "air",
                    "carrier_altitude_m": 8_000.0,
                    "carrier_speed_mps": 280.0,
                    "carrier_heading_deg": heading_deg,
                    "carrier_pitch_deg": -26.4,
                },
                "target_pose": {"position_ned": ned},
            },
        },
        "2026-07-25T00:00:00Z",
    )

    assert block["target"]["range_m"] == pytest.approx(12_178.0)
    assert block["target"]["cross_m"] == pytest.approx(0.0, abs=1e-12)
    assert block["target"]["position_ned_m"] == ned
