"""Guidance no-authority and sustained-control-saturation advisories."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_control_saturation_warnings,
    collect_guidance_limiting_warnings,
    collect_guidance_no_authority_warnings,
    collect_guidance_parameter_scope_runtime_warnings,
    collect_guidance_parameter_scope_warnings,
)
from m13_py.server.app import create_app


def test_passthrough_and_lambert_disclose_no_controller_command():
    warnings = collect_guidance_no_authority_warnings(
        guidance_program=[
            {"law_id": "lambert"},
            {"law_id": "passthrough"},
        ],
        guidance_backend=None,
        guidance_params=None,
    )
    assert [warning.details["law_id"] for warning in warnings] == [
        "lambert",
        "passthrough",
    ]
    assert all(warning.details["effective_output_domains"] == [] for warning in warnings)


def test_command_producing_guidance_has_no_no_authority_warning():
    assert collect_guidance_no_authority_warnings(
        guidance_program=[{"law_id": "pn"}],
        guidance_backend=None,
        guidance_params=None,
    ) == []


def _sample(t: float, saturated: bool, *, fired: bool = True):
    return SimpleNamespace(
        t=t,
        control_fired=fired,
        control=SimpleNamespace(saturated=saturated),
        guidance=SimpleNamespace(
            controller_selected_output_domains=["attitude_quaternion"]
        ),
    )


def test_sustained_saturation_reports_fraction_and_selected_domain():
    trace = [_sample(float(i), i < 7) for i in range(10)]
    warnings = collect_control_saturation_warnings(trace=trace)
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.rule == "rule-17-control-saturation"
    assert warning.details["saturated_samples"] == 7
    assert warning.details["saturated_fraction"] == 0.7
    assert warning.details["controller_selected_output_domains"] == [
        "attitude_quaternion"
    ]


def test_isolated_saturation_does_not_create_sustained_warning():
    assert collect_control_saturation_warnings(
        trace=[_sample(0.0, True), *[_sample(float(i), False) for i in range(1, 20)]]
    ) == []


def _limited_sample(t: float, limited: bool, *, fired: bool = True):
    return SimpleNamespace(
        t=t,
        guidance_fired=fired,
        guidance=SimpleNamespace(accel_cmd_limited=limited),
    )


def test_guidance_limiter_discloses_raw_and_effective_fields():
    warnings = collect_guidance_limiting_warnings(
        trace=[
            _limited_sample(0.0, False),
            _limited_sample(0.1, True),
            _limited_sample(0.2, True),
        ]
    )
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning.rule == "rule-99-guidance-command-limited"
    assert warning.details["limited_fraction"] == 2 / 3
    assert warning.details["first_limited_at_s"] == 0.1
    assert warning.details["raw_field"] == "guidance.accel_cmd_raw_ned"
    assert warning.details["effective_field"] == "guidance.accel_cmd_ned"


def test_guidance_limiter_stays_silent_when_effective_command_is_unclipped():
    assert collect_guidance_limiting_warnings(
        trace=[_limited_sample(0.0, False), _limited_sample(0.1, False)]
    ) == []


def test_run_endpoint_exposes_raw_effective_and_limited_guidance_commands():
    payload = {
        "preset": "patriot_pac3_lite",
        "dt": 0.01,
        "duration": 20.0,
        "strict_physics_check": True,
        "navigation_backend": "truth",
        "control_backend": "three-loop",
        "control_params": {
            "three_loop_k_a": 0.05,
            "three_loop_k_q": 1.0,
            "three_loop_k_d": 0.5,
            "three_loop_moment_max": [1.0, 20.0, 20.0],
        },
        "allocation_backend": "fins",
        "launch_pitch_deg": 6.115,
        "guidance_program": [{
            "law_id": "clos",
            "guard": "manual",
            "force_phase_override": True,
        }],
        "guidance_params": {
            "clos_kp": 0.1,
            "clos_kd": 0.5,
            "accel_cmd_max": 0.05,
        },
        "target_pose": {
            "position_ned": [14000.0, 1000.0, -1500.0],
            "velocity_ned": [0.0, 5.0, 0.0],
        },
        "stop_on_ground_impact": False,
        "history_min_dt": 0.05,
    }
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.post("/api/runs", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    limited_rows = [
        row for row in body["gnc_trace"]
        if row["guidance_fired"]
        and row["guidance"]["has_accel_cmd_raw"]
        and row["guidance"]["accel_cmd_limited"]
    ]
    assert limited_rows
    guidance = limited_rows[0]["guidance"]
    raw_norm_sq = sum(value * value for value in guidance["accel_cmd_raw_ned"])
    effective_norm_sq = sum(value * value for value in guidance["accel_cmd_ned"])
    assert raw_norm_sq > effective_norm_sq
    assert any(
        warning["rule"] == "rule-99-guidance-command-limited"
        for warning in body["warnings"]
    )


def test_pn_biased_discloses_inert_los_filter_but_pn_consumes_it():
    params = SimpleNamespace(los_rate_filter_cutoff_hz=50.0)
    warnings = collect_guidance_parameter_scope_warnings(
        guidance_program=[{"law_id": "pn"}, {"law_id": "pn-biased"}],
        guidance_backend=None,
        guidance_params=params,
    )
    assert len(warnings) == 1
    assert warnings[0].details["ignored_segments"] == [
        {"segment_index": 1, "law_id": "pn-biased"}
    ]
    assert warnings[0].details["consuming_segments"] == [
        {"segment_index": 0, "law_id": "pn"}
    ]
    assert "pn-biased (segment 2)" in warnings[0].message
    assert "Consuming segment(s): pn (segment 1)" in warnings[0].message


def test_los_warning_names_actual_ignored_and_consuming_segments():
    warnings = collect_guidance_parameter_scope_warnings(
        guidance_program=[{"law_id": "boost-alt-hold"}, {"law_id": "pn"}],
        guidance_backend=None,
        guidance_params=SimpleNamespace(los_rate_filter_cutoff_hz=5.0),
    )
    assert len(warnings) == 1
    warning = warnings[0]
    assert "Ignored segment(s): boost-alt-hold (segment 1)" in warning.message
    assert "Consuming segment(s): pn (segment 2)" in warning.message
    assert "pn-biased" not in warning.message


def test_accel_cap_discloses_when_controller_selects_only_attitude():
    warnings = collect_guidance_parameter_scope_runtime_warnings(
        trace=[_sample(float(i), False) for i in range(4)],
        guidance_params=SimpleNamespace(accel_cmd_max=1.0),
    )
    assert len(warnings) == 1
    assert warnings[0].details["runtime_effect"] == (
        "guidance_output_capped_but_not_controller_selected"
    )


def test_accel_cap_scope_warning_clears_when_acceleration_is_selected():
    sample = _sample(0.0, False)
    sample.guidance.controller_selected_output_domains = ["acceleration_ned"]
    assert collect_guidance_parameter_scope_runtime_warnings(
        trace=[sample],
        guidance_params=SimpleNamespace(accel_cmd_max=1.0),
    ) == []


def test_run_endpoint_reports_los_and_unselected_accel_scope_from_real_trace():
    payload = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [1500.0, 400.0, -300.0],
            "velocity_ned": [0.0, 40.0, 0.0],
            "moving": True,
        },
        "guidance_program": [{"law_id": "pn-biased", "guard": "manual"}],
        "guidance_params": {
            "pn_gain": 4.0,
            "accel_cmd_max": 1.0,
            "los_rate_filter_cutoff_hz": 50.0,
        },
    }
    with TestClient(create_app()) as client:
        response = client.post("/api/runs", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    rules = {warning["rule"] for warning in body["warnings"]}
    assert "rule-16-guidance-parameter-scope" in rules
    assert "rule-16-guidance-accel-cap-unselected" in rules
    selected = {
        domain
        for sample in body["gnc_trace"]
        for domain in sample["guidance"]["controller_selected_output_domains"]
    }
    assert selected == {"attitude_quaternion"}
