"""Cross-surface regression guards for the UI → FastAPI fault wire."""
from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from m13_py.server.app import create_app
from m13_py.server.gnc_config import default_sensors
from m13_py.server.schemas import RunRequest


_DESIGN = {
    "run_purpose": "gnc_robustness",
    "design_case": {
        "case_id": "fault-wire",
        "label": "fault wire",
        "launch_pitch_deg": 90.0,
    },
}


@pytest.mark.parametrize(
    ("snake", "camel"),
    [
        ("actuator_faults", "actuatorFaults"),
        ("engine_faults", "engineFaults"),
        ("fcs_fault", "fcsFault"),
        ("comms_fault", "commsFault"),
        ("power_fault", "powerFault"),
        ("environment_fault", "environmentFault"),
        ("separation_fault", "separationFault"),
    ],
)
def test_fault_holders_accept_ui_snake_and_public_camel_without_dropping(
    snake: str, camel: str
) -> None:
    # Empty holders are sufficient for this boundary test: the important
    # invariant is that the top-level object is retained rather than ignored.
    # An empty holder is deliberately nominal, so do not label it robustness.
    for spelling in (snake, camel):
        req = RunRequest.model_validate({
            spelling: {},
            "run_purpose": "mission_simulation",
        })
        assert getattr(req, snake) is not None


def test_unknown_fault_spelling_fails_loud() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RunRequest.model_validate({"communications_fault": {}})


def test_sensor_only_fault_requires_and_accepts_robustness_provenance() -> None:
    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {
        "imuBiasWalk": {
            "tStartS": 1.0,
            "gyroDriftXRadSPerS": 0.001,
        }
    }
    auto = RunRequest.model_validate({"sensors": sensors})
    assert auto.run_purpose == "gnc_robustness"
    assert auto.design_case is not None
    req = RunRequest.model_validate({"sensors": sensors, **_DESIGN})
    assert req.sensors is not None
    assert req.sensors.faults is not None
    assert req.sensors.faults.imu_bias_walk is not None


def test_all_null_fault_holders_remain_a_nominal_run() -> None:
    """UI-persisted holder objects are not armed faults by themselves."""
    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {
        "gyroStuck": None,
        "gpsDropout": None,
        "gpsPositionJump": None,
        "baroDrift": None,
        "pitotBlocked": None,
        "magAnomaly": None,
        "imuSaturate": None,
        "imuBiasWalk": None,
    }
    req = RunRequest.model_validate({
        "run_purpose": "mission_simulation",
        "design_case": None,
        "sensors": sensors,
        "actuator_faults": {},
        "engine_faults": {},
        "fcs_fault": {},
        "comms_fault": {},
        "power_fault": {},
        "environment_fault": {},
        "separation_fault": {},
        "pogo_fault": None,
        "recontact_fault": None,
        "plume_impingement_fault": None,
        "tumble_fault": None,
    })
    assert req.run_purpose == "mission_simulation"
    assert req.design_case is None


def test_all_null_fault_holders_run_through_api_as_nominal() -> None:
    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {}
    response = TestClient(create_app()).post(
        "/api/runs",
        json={
            "duration": 0.1,
            "dt": 0.01,
            "run_purpose": "mission_simulation",
            "design_case": None,
            "sensors": sensors,
            "actuator_faults": {},
            "engine_faults": {},
            "fcs_fault": {},
            "comms_fault": {},
            "power_fault": {},
            "environment_fault": {},
            "separation_fault": {},
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()["fault_injection"]
    assert report == {
        "armed_count": 0,
        "triggered_count": 0,
        "connected_count": 0,
        "no_effect_count": 0,
        "unknown_count": 0,
        "suppressed_count": 0,
        "overridden_count": 0,
        "entries": [],
    }


def test_openapi_includes_fault_contract_and_never_500s() -> None:
    response = TestClient(create_app()).get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    run_request = schema["components"]["schemas"]["RunRequest-Input"]
    properties = run_request["properties"]
    assert "actuatorFaults" in properties
    assert "pogoFault" in properties
    assert run_request["additionalProperties"] is False


def test_pogo_frontend_payload_reaches_binding_and_reports_activation() -> None:
    response = TestClient(create_app()).post(
        "/api/runs",
        json={
            "duration": 0.1,
            "dt": 0.01,
            "pogo_fault": {
                "tOnsetS": 0.01,
                "frequencyHz": 15.0,
                "amplitudeFraction": 0.05,
                "dampingRatio": 0.1,
            },
            **_DESIGN,
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()["fault_injection"]
    assert report["armed_count"] == 1
    assert report["triggered_count"] == 1
    assert report["connected_count"] == 1
    assert report["entries"][0]["path"] == "pogo_fault"


def test_pogo_inert_schedules_preserve_the_full_trajectory() -> None:
    """The model returns an absolute multiplier; 1.0 must stay identity."""
    client = TestClient(create_app())
    common = {"duration": 0.2, "dt": 0.01}
    baseline_response = client.post("/api/runs", json=common)
    assert baseline_response.status_code == 200, baseline_response.text
    baseline = baseline_response.json()

    variants = (
        {
            "tOnsetS": 50.0,
            "frequencyHz": 15.0,
            "amplitudeFraction": 0.05,
            "dampingRatio": 0.1,
        },
        {
            "tOnsetS": 0.0,
            "frequencyHz": 15.0,
            "amplitudeFraction": 0.0,
            "dampingRatio": 0.1,
        },
    )
    for pogo_fault in variants:
        response = client.post(
            "/api/runs",
            json={**common, **_DESIGN, "pogo_fault": pogo_fault},
        )
        assert response.status_code == 200, response.text
        actual = response.json()
        for field in (
            "final_time",
            "max_altitude",
            "peak_q_pa",
            "peak_lateral_g",
            "history",
            "trajectory",
        ):
            assert actual[field] == baseline[field], (
                f"inert Pogo schedule changed {field}: {pogo_fault}"
            )
        entry = actual["fault_injection"]["entries"][0]
        if pogo_fault["amplitudeFraction"] == 0.0:
            assert entry["effect_status"] == "no_effect"
        else:
            assert entry["effect_status"] == "not_triggered"


def test_active_nonzero_pogo_still_changes_the_trajectory() -> None:
    client = TestClient(create_app())
    common = {"duration": 0.2, "dt": 0.01}
    baseline = client.post("/api/runs", json=common)
    active = client.post(
        "/api/runs",
        json={
            **common,
            **_DESIGN,
            "pogo_fault": {
                "tOnsetS": 0.0,
                "frequencyHz": 5.0,
                "amplitudeFraction": 0.1,
                "dampingRatio": 0.0,
            },
        },
    )
    assert baseline.status_code == active.status_code == 200
    assert active.json()["history"] != baseline.json()["history"]


def test_plume_without_recontact_is_rejected_before_simulation() -> None:
    response = TestClient(create_app()).post("/api/runs", json={
        "plume_impingement_fault": {
            "tIgnitionS": 1.0,
            "tEndS": 0.0,
            "plumeHalfAngleDeg": 15.0,
            "plumeOriginOffsetM": 0.0,
            "thermalFluxAt1mWM2": 100000.0,
            "dynamicPressureAt1mPa": 500.0,
            "boosterExposedAreaM2": 0.1,
            "boosterThermalLimitWM2": 500000.0,
        },
        **_DESIGN,
    })
    assert response.status_code == 422
    assert "requires recontact_fault" in response.text


@pytest.mark.parametrize(
    "payload, path",
    [
        (
            {"sensors": {**default_sensors().model_dump(by_alias=True), "faults": {
                "pitotBlocked": {"tStartS": 0.0, "blockedPressurePa": 0.0},
            }}},
            "sensors.faults.pitot_blocked",
        ),
        (
            {"actuator_faults": {"tvcStuck": {
                "tStartS": 0.0, "jamAnglePitchRad": 0.1,
                "jamAngleYawRad": 0.0,
            }}},
            "actuator_faults.tvc_stuck",
        ),
        (
            {"comms_fault": {"uartCorruption": {
                "tStartS": 0.0, "tEndS": 1.0, "uartId": 0,
                "corruptionProb": 1.0,
            }}},
            "comms_fault.uart_corruption",
        ),
        (
            {"comms_fault": {"gpsSpoofing": {
                "tStartS": 0.0, "tEndS": 1.0,
                "deltaLatDeg": 0.001,
            }}},
            "comms_fault.gps_spoofing",
        ),
        (
            {"comms_fault": {"gpsJamming": {
                "tStartS": 0.0, "tEndS": 1.0,
                "jammingStrength": 1.0,
            }}},
            "comms_fault.gps_jamming",
        ),
    ],
)
def test_faults_without_live_consumers_fail_loud(payload: dict, path: str) -> None:
    response = TestClient(create_app()).post(
        "/api/runs", json={**payload, **_DESIGN},
    )
    assert response.status_code == 422, response.text
    assert path in response.text


def test_same_fin_servo_states_and_gps_publish_drop_conflicts_fail_loud() -> None:
    client = TestClient(create_app())
    servo = client.post("/api/runs", json={
        **_DESIGN,
        "actuator_faults": {
            "servoStuck": {"tStartS": 0.0, "finIdx": 1, "jamAngleRad": 0.1},
            "servoRunaway": {"tStartS": 0.0, "finIdx": 1, "direction": 1},
        },
    })
    assert servo.status_code == 422
    assert "servo state precedence would be ambiguous" in servo.text

    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {
        "gpsDropout": {"tStartS": 0.0, "tEndS": 1.0},
        "gpsPositionJump": {
            "tStartS": 0.0, "deltaNM": 10.0,
            "deltaEM": 0.0, "deltaDM": 0.0,
        },
    }
    gps = client.post("/api/runs", json={**_DESIGN, "sensors": sensors})
    assert gps.status_code == 422
    assert "filter input is unambiguous" in gps.text


def test_flameout_suppresses_later_thrust_scale_in_lifecycle_report() -> None:
    response = TestClient(create_app()).post("/api/runs", json={
        **_DESIGN,
        "preset": "Qabthah1",
        "duration": 3.0,
        "dt": 0.01,
        "engine_faults": {
            "flameout": {"tStartS": 1.0},
            "thrustScale": {"tStartS": 2.0, "tEndS": 0.0, "scale": 0.5},
        },
    })
    assert response.status_code == 200, response.text
    report = response.json()["fault_injection"]
    scale = next(e for e in report["entries"] if e["path"] == "engine_faults.thrust_scale")
    assert scale["effect_status"] == "suppressed"
    assert scale["window_entered"] is True
    assert scale["fired"] is True
    assert scale["consumed"] is False
    assert scale["state_changed"] is True
    assert scale["trajectory_changed"] is False
    assert scale["trajectory_change_basis"] == "identity_proven"
    assert report["suppressed_count"] == 1


def test_recontact_and_plume_reject_single_stage_qabthah() -> None:
    recontact = {
        "tSeparationS": 1.0,
        "initialDeltaVBodyXMS": -1.0,
        "initialDeltaVBodyYMS": 0.0,
        "initialDeltaVBodyZMS": 0.0,
        "massKg": 10.0,
        "cdAM2": 0.1,
        "recontactThresholdM": 5.0,
        "maxTrackDurationS": 10.0,
    }
    response = TestClient(create_app()).post(
        "/api/runs",
        json={"preset": "Qabthah1", "recontact_fault": recontact, **_DESIGN},
    )
    assert response.status_code == 422, response.text
    assert "requires a multi-stage vehicle" in response.text


@pytest.mark.parametrize("navigation_backend", [None, "truth"])
def test_imu_fault_rejects_navigation_without_an_imu_consumer(
    navigation_backend: str | None,
) -> None:
    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {
        "imuBiasWalk": {
            "tStartS": 0.0,
            "gyroDriftXRadSPerS": 0.5,
        }
    }
    payload = {"sensors": sensors, **_DESIGN}
    if navigation_backend is not None:
        payload["navigation_backend"] = navigation_backend
    response = TestClient(create_app()).post("/api/runs", json=payload)
    assert response.status_code == 422, response.text
    assert "requires a live IMU-consuming navigation backend" in response.text


def test_websocket_uses_the_same_imu_consumer_gate_as_rest() -> None:
    sensors = default_sensors().model_dump(by_alias=True)
    sensors["faults"] = {
        "imuSaturate": {"tStartS": 0.0, "tEndS": 1.0},
    }
    with TestClient(create_app()).websocket_connect("/ws/telemetry") as ws:
        ws.send_json({"type": "start", "sensors": sensors, **_DESIGN})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert "requires a live IMU-consuming navigation backend" in str(frame["detail"])


def test_post_burn_flameout_is_no_effect_and_preserves_baseline() -> None:
    """A command after natural burnout must never be called triggered."""
    client = TestClient(create_app())
    common = {"preset": "Qabthah1", "duration": 6.0, "dt": 0.01}
    baseline = client.post("/api/runs", json=common)
    faulted = client.post(
        "/api/runs",
        json={
            **common,
            **_DESIGN,
            "engine_faults": {"flameout": {"tStartS": 5.0}},
        },
    )
    assert baseline.status_code == faulted.status_code == 200
    baseline_json = baseline.json()
    faulted_json = faulted.json()
    for field in (
        "final_time", "max_altitude", "peak_q_pa", "peak_lateral_g",
        "history", "trajectory",
    ):
        assert faulted_json[field] == baseline_json[field]
    entry = faulted_json["fault_injection"]["entries"][0]
    assert entry["path"] == "engine_faults.flameout"
    assert entry["triggered"] is False
    assert entry["effect_status"] == "no_effect"
    assert "after natural burn end" in entry["reason"]


def test_live_imu_and_wcet_faults_have_semantic_runtime_evidence() -> None:
    """Exercise the three formerly clock-only reports through the full wire.

    Bias walk must alter the closed-loop flight, a saturation window that
    crosses no rail must preserve it exactly, and WCET skip must be visible in
    both the runner evidence and the per-subsystem firing trace.
    """
    client = TestClient(create_app())
    robustness_design = {
        "run_purpose": "gnc_robustness",
        "design_case": {
            "case_id": "fault-runtime-evidence",
            "label": "fault runtime evidence",
            "launch_pitch_deg": 75.0,
        },
    }
    base = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.01,
        "launch_pitch_deg": 75.0,
        "initial_speed_m_s": 30.0,
        "stop_on_ground_impact": False,
        "navigation_backend": "noisy",
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [300.0, 80.0, -200.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "sensors": default_sensors().model_dump(by_alias=True),
    }

    baseline_response = client.post("/api/runs", json=base)
    assert baseline_response.status_code == 200, baseline_response.text
    baseline = baseline_response.json()

    bias_payload = deepcopy(base)
    bias_payload.update(robustness_design)
    bias_payload["sensors"]["faults"] = {
        "imuBiasWalk": {
            "tStartS": 0.0,
            "gyroDriftXRadSPerS": 0.5,
        },
    }
    bias_response = client.post("/api/runs", json=bias_payload)
    assert bias_response.status_code == 200, bias_response.text
    bias = bias_response.json()
    bias_entry = bias["fault_injection"]["entries"][0]
    assert bias_entry["triggered"] is True
    assert bias_entry["effect_status"] == "connected"
    assert "changed" in bias_entry["reason"]
    assert bias["history"] != baseline["history"]
    assert bias["trajectory"] != baseline["trajectory"]

    saturation_payload = deepcopy(base)
    saturation_payload.update(robustness_design)
    saturation_payload["sensors"]["faults"] = {
        "imuSaturate": {"tStartS": 0.0, "tEndS": 1.0},
    }
    saturation_response = client.post("/api/runs", json=saturation_payload)
    assert saturation_response.status_code == 200, saturation_response.text
    saturation = saturation_response.json()
    saturation_entry = saturation["fault_injection"]["entries"][0]
    assert saturation_entry["triggered"] is False
    assert saturation_entry["effect_status"] == "no_effect"
    assert "clipped samples=0" in saturation_entry["reason"]
    assert saturation["history"] == baseline["history"]
    assert saturation["trajectory"] == baseline["trajectory"]

    wcet_payload = deepcopy(base)
    wcet_payload.update(robustness_design)
    wcet_payload["fcs_fault"] = {
        "wcetViolation": {
            "tStartS": 0.0,
            "delayFactor": 10.0,
            "affectedTicks": 100,
            "mode": "skip",
        },
    }
    wcet_response = client.post("/api/runs", json=wcet_payload)
    assert wcet_response.status_code == 200, wcet_response.text
    wcet = wcet_response.json()
    wcet_entry = wcet["fault_injection"]["entries"][0]
    assert wcet_entry["triggered"] is True
    assert wcet_entry["effect_status"] == "connected"
    assert "100 perturbed tick(s)" in wcet_entry["reason"]
    assert "navigation time offset=9s" in wcet_entry["reason"]
    trace = wcet["gnc_trace"]
    assert sum(not row["guidance_fired"] for row in trace) == 100
    assert sum(not row["control_fired"] for row in trace) == 100
    assert sum(not row["allocation_fired"] for row in trace) == 100
    assert wcet["history"] != baseline["history"]


def _gps_wind_runtime_base() -> dict:
    sensors = default_sensors().model_dump(by_alias=True)
    # The canonical boost mask disables GPS. This campaign explicitly enables
    # it so a 0.1-0.8 s dropout reaches the estimator rather than correctly
    # reporting that the phase mask overrode the fault.
    sensors["perPhase"]["boost"]["gps"] = True
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.2,
        "history_min_dt": 0.01,
        "launch_pitch_deg": 75.0,
        "initial_speed_m_s": 30.0,
        "stop_on_ground_impact": False,
        "navigation_backend": "ekf15",
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [300.0, 80.0, -200.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "sensors": sensors,
    }


def _gps_wind_design_case() -> dict:
    return {
        "run_purpose": "gnc_robustness",
        "design_case": {
            "case_id": "gps-wind-runtime-evidence",
            "label": "GPS and wind runtime evidence",
            "launch_pitch_deg": 75.0,
        },
    }


def test_gps_dropout_and_wind_export_real_consumer_evidence() -> None:
    """Each fault must be observable alone and in the mixed run.

    This catches the original deep gap: a changed physical trajectory paired
    with a clock-derived ``unknown/fired=false/consumed=false`` report.
    """
    client = TestClient(create_app())
    base = _gps_wind_runtime_base()
    baseline_response = client.post("/api/runs", json=base)
    assert baseline_response.status_code == 200, baseline_response.text
    baseline = baseline_response.json()

    gps_fault = {
        "gpsDropout": {"tStartS": 0.1, "tEndS": 0.8},
    }
    wind_fault = {
        "windGust": {
            "tStartS": 0.1,
            "durationS": 0.7,
            "gustNorthMps": 25.0,
            "gustEastMps": -12.0,
            "gustDownMps": 3.0,
        },
    }

    variants: dict[str, dict] = {}
    for name in ("gps", "wind", "mixed"):
        payload = deepcopy(base)
        payload.update(_gps_wind_design_case())
        if name in {"gps", "mixed"}:
            payload["sensors"]["faults"] = deepcopy(gps_fault)
        if name in {"wind", "mixed"}:
            payload["environment_fault"] = deepcopy(wind_fault)
        response = client.post("/api/runs", json=payload)
        assert response.status_code == 200, response.text
        variants[name] = response.json()

    # Consumer reach and trajectory influence are different claims. With this
    # ideal deterministic EKF setup, suppressing GPS fixes is consumed but the
    # inertial solution remains baseline-identical. Wind is the causal source
    # of the mixed run's physical delta; never attribute that delta to both.
    assert variants["gps"]["history"] == baseline["history"]
    assert variants["gps"]["trajectory"] == baseline["trajectory"]
    for name in ("wind", "mixed"):
        assert variants[name]["history"] != baseline["history"], name
        assert variants[name]["trajectory"] != baseline["trajectory"], name

    gps_only = variants["gps"]["fault_injection"]
    gps_entry = next(
        entry for entry in gps_only["entries"]
        if entry["path"] == "sensors.faults.gps_dropout"
    )
    assert gps_entry["effect_status"] == "connected"
    assert gps_entry["triggered"] is True
    assert gps_entry["fired"] is True
    assert gps_entry["consumed"] is True
    assert gps_entry["state_changed"] is True
    assert "navigation consumed" in gps_entry["reason"]

    wind_only = variants["wind"]["fault_injection"]
    wind_entry = next(
        entry for entry in wind_only["entries"]
        if entry["path"] == "environment_fault.wind_gust"
    )
    assert wind_entry["effect_status"] == "connected"
    assert wind_entry["triggered"] is True
    assert wind_entry["fired"] is True
    assert wind_entry["consumed"] is True
    assert wind_entry["state_changed"] is True
    assert "relative-wind consumer applied" in wind_entry["reason"]

    mixed_entries = {
        entry["path"]: entry
        for entry in variants["mixed"]["fault_injection"]["entries"]
    }
    for path in (
        "sensors.faults.gps_dropout",
        "environment_fault.wind_gust",
    ):
        assert mixed_entries[path]["effect_status"] == "connected"
        assert mixed_entries[path]["fired"] is True
        assert mixed_entries[path]["consumed"] is True


@pytest.mark.parametrize("navigation_backend", [None, "truth", "noisy"])
def test_gps_dropout_rejects_navigation_without_availability_consumer(
    navigation_backend: str | None,
) -> None:
    payload = _gps_wind_runtime_base()
    payload.update(_gps_wind_design_case())
    payload["sensors"]["faults"] = {
        "gpsDropout": {"tStartS": 0.1, "tEndS": 0.8},
    }
    if navigation_backend is None:
        payload.pop("navigation_backend")
    else:
        payload["navigation_backend"] = navigation_backend

    response = TestClient(create_app()).post("/api/runs", json=payload)
    assert response.status_code == 422, response.text
    assert "consumes GPS aiding availability" in response.text
