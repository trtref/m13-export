from __future__ import annotations

import math

import tools.gnc_design_campaign as campaign


def test_flew_is_independent_of_history_downsampling() -> None:
    assert campaign._flew({
        "steps": 34,
        "final_time": 16.5,
        "max_altitude": 8_000.0,
        "history": [
            {"pos_ned": [0.0, 0.0, -8_000.0]},
            {"pos_ned": [12_183.0, 0.0, 0.0]},
        ],
    })


def test_air_launch_http_failure_is_preserved(monkeypatch) -> None:
    monkeypatch.setattr(campaign, "_read_mission_envelope", lambda _rid: {
        "status": "derived",
        "launch_modes": ["air"],
        "air_launch_guidance": "glide",
        "release_altitude_m": 8_000.0,
        "release_speed_mps": 280.0,
        "max_range_m": 24_355.9,
    })
    monkeypatch.setattr(campaign, "_read_air_launch_reference", lambda _rid: {})
    monkeypatch.setattr(campaign, "_read_mission_registry_entry", lambda _rid: {})
    monkeypatch.setattr(campaign, "_attach_declared_launcher", lambda body, _rid: body)
    monkeypatch.setattr(
        campaign,
        "_post",
        lambda _client, _body: (None, "http 503: catalog manifest drift"),
    )
    result = campaign._air_launch_gnc_run(
        object(),
        "agm88_lite",
        {
            "archetype": "A1",
            "recommended": {"navigation": "ekf15", "allocation": "fins"},
        },
        quick=False,
    )

    assert result is not None
    assert result["overall"] == "error"
    assert result["error"] == "http 503: catalog manifest drift"
    assert result["request"]["mission_type"] == "glide"
    assert result["request"]["guidance_params"]["lift_drag_ratio"] == 24_355.9 / 8_000.0


def test_air_launch_request_preserves_real_glide_phase(monkeypatch) -> None:
    program = [
        {"law_id": "ballistic", "guard": "burnout"},
        {
            "law_id": "glide",
            "guard": "range_to_go_below",
            "guard_value": 3_000,
        },
        {"law_id": "pn", "guard": "manual"},
    ]
    captured = {}
    monkeypatch.setattr(campaign, "_read_mission_envelope", lambda _rid: {
        "status": "derived",
        "launch_modes": ["air"],
        "air_launch_guidance": "glide",
        "release_altitude_m": 8_000.0,
        "release_speed_mps": 280.0,
        "max_range_m": 24_355.9,
    })
    monkeypatch.setattr(campaign, "_read_air_launch_reference", lambda _rid: {
        "target_range_frac": 0.5,
        "carrier_heading_deg": -0.06,
        "guidance_program": program,
    })
    monkeypatch.setattr(campaign, "_read_mission_registry_entry", lambda _rid: {})
    monkeypatch.setattr(campaign, "_attach_declared_launcher", lambda body, _rid: body)

    def fail_after_capture(_client, body):
        captured.update(body)
        return None, "expected capture"

    monkeypatch.setattr(campaign, "_post", fail_after_capture)
    campaign._air_launch_gnc_run(
        object(),
        "agm88_lite",
        {
            "archetype": "M-A",
            "recommended": {"navigation": "ekf15", "allocation": "fins"},
        },
        quick=False,
    )

    assert captured["mission_type"] == "glide"
    assert captured["guidance_program"] == program
    assert captured["guidance_params"]["lift_drag_ratio"] == 24_355.9 / 8_000.0
    assert captured["target_pose"]["position_ned"] == [
        12_178.0 * math.cos(math.radians(-0.06)),
        12_178.0 * math.sin(math.radians(-0.06)),
        -0.0,
    ]


def test_air_launch_reference_controls_controller_and_radius(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(campaign, "_read_mission_envelope", lambda _rid: {
        "status": "derived",
        "launch_modes": ["air"],
        "air_launch_guidance": "glide",
        "release_altitude_m": 8_000.0,
        "release_speed_mps": 280.0,
        "max_range_m": 24_355.9,
    })
    monkeypatch.setattr(campaign, "_read_air_launch_reference", lambda _rid: {
        "control_backend": "sliding-mode-control",
        "control_params": {"smc_k_pitch": 10.0},
        "success_radius_m": 100.0,
    })
    monkeypatch.setattr(campaign, "_read_mission_registry_entry", lambda _rid: {})
    monkeypatch.setattr(campaign, "_attach_declared_launcher", lambda body, _rid: body)

    def fail_after_capture(_client, body):
        captured.update(body)
        return None, "expected capture"

    monkeypatch.setattr(campaign, "_post", fail_after_capture)
    campaign._air_launch_gnc_run(
        object(),
        "agm88_lite",
        {
            "archetype": "M-A",
            "recommended": {"navigation": "ekf15", "allocation": "fins"},
        },
        quick=False,
    )

    assert captured["control_backend"] == "sliding-mode-control"
    assert captured["control_params"] == {"smc_k_pitch": 10.0}
    assert captured["success_radius_m"] == 100.0


def test_wind_robustness_fails_closed_on_one_outlier() -> None:
    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "n_runs": 3,
                "n_valid": 3,
                "n_unreliable": 0,
                "per_run_miss_m": [40.0, 101.0, 60.0],
                "per_run_reliable": [True, True, True],
                "miss_mean_m": 67.0,
                "miss_radial_p50_m": 60.0,
                "miss_max_m": 101.0,
                "intercept_rate": 2.0 / 3.0,
            }

    class Client:
        @staticmethod
        def post(_path, json):
            assert json["run"]["preset"] == "agm88_lite"
            return Response()

    result, error = campaign._post_monte_carlo(
        Client(),
        {"preset": "agm88_lite"},
        {
            "n_runs": 3,
            "base_seed": 42,
            "max_miss_m": 100.0,
            "dispersions": {"wind_sigma_mps": 5.0},
        },
    )

    assert error is None
    assert result is not None
    assert result["status"] == "fail"
    assert result["miss_max_m"] == 101.0
