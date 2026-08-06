"""Qabthah1 catalog scenario AS-WRITTEN, flown through the real C++ core.

Rule #5 (vertical slice) + Rule #14 (wire-level, no mocks) + Rule #36 (honest
KPI). This test deliberately builds NOTHING by hand: it takes the Qabthah1
``rocket_properties.yaml`` EXACTLY as written —

  * ``recommended_gnc``       — nav=ekf15 (+ locked navigation_tuning Q/R),
                                control=pid-cascade (+ roll-off control_tuning,
                                J-CAT-PID-MIGRATION), alloc=fins, guidance
                                program ``boost-alt-hold``(range-to-go>750m) ->
                                authority-entry ``pn-biased`` and
                                locked guidance_tuning scalars plus the
                                fin-servo actuator model.
  * ``recommended_mission``   — launch elevation 20 deg LOFT (from
                                horizontal, J-LAUNCH-ELEVATION-UNIFY),
                                target 3500 m down-range, success radius
                                100 m, catalog-pinned analytic CPA.
  * ``reference_scenario``    — the realistic ``library`` sensor suite
                                (BMI088 IMU / BMP388 baro / BMM150 mag /
                                u-blox ZED-F9P GPS) with the per-phase aiding
                                mask (GPS off in boost, baro/mag off in
                                terminal) and the sim policy (dt, duration,
                                integrator).

and projects it through the PRODUCTION catalog -> scenario -> RunRequest builder
(``catalog_scenarios.build_catalog_scenario`` + ``scenario_run_builder``), then
flies the resulting RunRequest through the C++ 6-DOF runtime via the live
``POST /api/runs`` endpoint.

Because every input is the catalog's own data routed through the production
projection, a FAILURE here is unambiguous: the gap is in the catalog data or
the core/estimator, never in a hand-tuned probe script. The test therefore
pins THREE distinct, honest facts (Rule #36):

  1. ``test_catalog_projection_matches_yaml_as_written`` — the projection
     faithfully reproduces the catalog's engagement (launch pitch from the
     20 deg elevation, the 3500 m target, the boost-alt-hold->pn-biased
     program, the
     library sensor suite, the locked EKF tuning). This guards the
     projection layer.

  2. ``test_qabthah1_catalog_reference_flies_through_core`` — the as-written
     scenario actually flies a real 6-DOF trajectory through the core and
     reports an honest, finite miss. The recorded miss is asserted against the
     catalog's own ``success_radius_m`` AND exactly against the catalog-pinned
     analytic CPA so the test documents — truthfully — that the catalog's
     verified accuracy pass (realistic library
     suite + ekf15 + pid-cascade with the roll channel OFF) reproduces through
     the core. This test is the executable, regenerating record of that fact.

  3. ``test_locked_catalog_reference_is_complete_for_direct_run`` — the LOCKED
     reference is complete under the current catalog manifest and can build a
     direct RunRequest without falling back to an editable/customize bypass.
"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import scenario_run_builder
from m13_py.server.catalog_scenarios import (
    CatalogScenarioCreate,
    build_catalog_scenario,
)
from m13_py.server.control_contract import (
    PID_CASCADE_ALT_HOLD_FIELDS,
    PID_CASCADE_CPP_DEFAULTS,
    PID_CASCADE_EXPERT_FIELDS,
    PID_CASCADE_OPERATOR_FIELDS,
)
from m13_py.server.gnc import validate_config

ROCKET_ID = "Qabthah1"
ROOT = Path(__file__).resolve().parents[2]

# J-QABTHAH1-RADIAL-P90 (2026-08-01) — the full pid-cascade recipe is
# catalog-authored. Symmetric attitude/rate gains 8/8 and 20 N·m pitch/yaw
# authority realize both guidance laws through their attitude alternatives;
# roll stays off (Cll≈0). The legacy pitch-only direct-fin altitude feature is
# explicitly pinned to its canonical OFF values.
_FULL_CATALOG_CONTROL_TUNING = {
    **PID_CASCADE_CPP_DEFAULTS,
    # inner rate loop — pitch/yaw tracking gain + roll-off
    "kp_pitch": 8.0,
    "kp_yaw": 8.0,
    "kp_roll": 0.0,
    "ki_roll": 0.0,
    "kd_pitch": 0.05,
    "kd_yaw": 0.05,
    "kd_roll": 0.0,
    "k_att_pitch": 8.0,
    "k_att_yaw": 8.0,
    "k_att_roll": 0.0,
    "moment_max_pitch": 20.0,
    "moment_max_yaw": 20.0,
}


def _strip_gnc_run_wire_for_validate(draft: dict) -> dict:
    """Mirror the frontend validate body: strip run-wire-only nav tuning."""
    body = deepcopy(draft)
    nav = body.get("navigation")
    if isinstance(nav, dict):
        for key in (
            "ekfQDiag",
            "ekfRDiag",
            "ekf15CovFloorAttRad",
            "ekf15CovFloorGyroBiasRadS",
            "ekf15CovFloorAccelBiasMS2",
            "ekf15VelocityAttitudeAoaTolRad",
            "ekf15VelocityAttitudeMinSpeedMS",
            "ekf15GravityLevelingAccelTolMS2",
            "ekf15GravityLevelingSigmaMS2",
            "ekf15ReacquireAttSigmaRad",
            "ekf15ReacquireGyroBiasSigmaRadS",
            "ekf15ReacquireRejectionAccumThreshold",
            "ekf15ReacquireRejectionDecay",
        ):
            nav.pop(key, None)
    control = body.get("control")
    if isinstance(control, dict):
        control.pop("gainScheduleEnabled", None)
        # J-CAT-PID-MIGRATION — control.params is run-wire-only autopilot tuning
        # (the roll-off recipe), the control analogue of the nav ekfQDiag/RDiag
        # stripped above. The review/sign GncConfig schema forbids it.
        control.pop("params", None)
    return body


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(scope="module")
def reference_scenario():
    """The LOCKED catalog-reference scenario, live-projected from the YAML."""
    return build_catalog_scenario(
        ROCKET_ID, CatalogScenarioCreate(mode="reference")
    )


@pytest.fixture(scope="module")
def run_request():
    """The RunRequest the production builder derives from the catalog YAML.

    Built from the editable ``customize`` projection for the C++ flight test;
    ``test_locked_catalog_reference_is_complete_for_direct_run`` separately
    proves the locked reference path is complete and builds the same catalog
    stack without a 422 completeness gate.
    """
    scenario = build_catalog_scenario(
        ROCKET_ID, CatalogScenarioCreate(mode="customize")
    )
    return scenario_run_builder.build_run_request(scenario)


# ---------------------------------------------------------------------------
# 1. The projection reproduces the catalog engagement as written.
# ---------------------------------------------------------------------------
def test_catalog_projection_matches_yaml_as_written(run_request) -> None:
    req = run_request
    assert req.preset == ROCKET_ID
    # recommended_gnc backends.
    assert req.navigation_backend == "ekf15"
    assert req.control_backend == "pid-cascade"
    assert req.allocation_backend == "fins"
    # Guidance program: boost altitude-hold loft until the physical
    # range-to-go threshold, then pn-biased terminal.
    prog = req.guidance_program
    assert prog is not None and len(prog) == 2
    assert prog[0].law_id == "boost-alt-hold"
    assert prog[1].law_id == "pn-biased"
    assert prog[0].guard == "range_to_go_below"
    assert prog[0].guard_value == pytest.approx(750.0)
    # Lifecycle is part of the executable catalog contract, not UI-only
    # decoration. PN-biased captures and evolves its command-effect state only
    # after the guarded handoff grants authority. The two laws expose different
    # output-domain sets, so blending them would mix unlike physical commands;
    # authority therefore transfers immediately and deterministically.
    assert prog[0].reference_epoch == "law_default"
    assert prog[0].preactivation_policy == "law_default"
    assert prog[0].reset_policy == "law_default"
    assert prog[0].guard_dwell_s == pytest.approx(0.05)
    assert prog[0].handoff_type == "immediate"
    assert prog[1].reference_epoch == "segment_entry"
    assert prog[1].preactivation_policy == "none"
    assert prog[1].reset_policy == "segment_entry"
    assert prog[1].handoff_type == "immediate"
    assert prog[1].handoff_duration_s == pytest.approx(0.0)
    assert prog[1].handoff_slew_rate_mps3 == pytest.approx(0.0)
    # J-CAT-GUIDANCE-TUNING — catalog-pinned guidance scalars reach the run
    # wire, so the locked reference flies the same PN terminal tuning that the
    # UI displays (not mutable defaults).
    assert req.guidance_params is not None
    assert req.guidance_params.pn_gain == pytest.approx(2.7)
    assert req.guidance_params.accel_cmd_max == pytest.approx(200.0)
    assert req.guidance_params.los_rate_filter_cutoff_hz == pytest.approx(5.0)
    assert req.guidance_params.pn_biased_k_att_rad_per_mps2 == pytest.approx(0.04)
    assert req.guidance_params.pn_biased_att_bias_limit_rad == pytest.approx(0.52)
    assert req.guidance_params.boost_alt_hold_kp == pytest.approx(0.15075)
    assert req.guidance_params.boost_alt_hold_ki == pytest.approx(0.034)
    assert req.guidance_params.boost_alt_hold_kd == pytest.approx(0.25)
    assert req.guidance_params.boost_alt_hold_cmd_limit_rad == pytest.approx(
        0.174533
    )
    assert req.guidance_params.boost_alt_hold_k_rate_damp == pytest.approx(0.0)
    assert req.gain_schedule_enabled is False
    # J-CTRL-ALT-HOLD-MIGRATION (2026-07-10, Rule #104) — the catalog builds this
    # reference with the PID cascade controller. The roll-off control_tuning
    # reaches the run wire as control_params.{kp,ki,kd,k_att}_roll = 0.0. The
    # airframe has ZERO roll authority (Cll≡0), so the PID roll loop would wind
    # up against an unrealisable moment and depart; disabling the roll channel
    # is the decisive value that lets the pitch/yaw cascade track the PN accel
    # command through the boost-alt-hold->pn-biased handoff.
    assert req.control_params is not None
    assert req.control_params.kp_roll == pytest.approx(0.0)
    assert req.control_params.ki_roll == pytest.approx(0.0)
    assert req.control_params.kd_roll == pytest.approx(0.0)
    assert req.control_params.k_att_roll == pytest.approx(0.0)
    # J-CAT-CONTROL.2 — the FULL catalog recipe reaches the run wire: every
    # operator + expert pid-cascade field is present with its catalog value
    # (no key silently dropped — Rule #55 wire-helper completeness + Rule #99).
    for field in PID_CASCADE_OPERATOR_FIELDS + PID_CASCADE_EXPERT_FIELDS:
        assert getattr(req.control_params, field) == pytest.approx(
            _FULL_CATALOG_CONTROL_TUNING[field]
        ), f"control_params.{field} lost its catalog value on the wire"
    # J-CTRL-ALT-HOLD-MIGRATION — the relocated altitude-hold PID feature group
    # reaches the wire too (the boost gains that used to live in guidance_tuning
    # now flow through control_params, Rule #99 input-influence).
    for field in PID_CASCADE_ALT_HOLD_FIELDS:
        expected = _FULL_CATALOG_CONTROL_TUNING[field]
        actual = getattr(req.control_params, field)
        if isinstance(expected, bool):
            assert actual == expected, f"control_params.{field} lost its value"
        else:
            assert actual == pytest.approx(expected), (
                f"control_params.{field} lost its catalog value on the wire"
            )
    # J-CAT-ACTUATOR-MODEL — catalog-pinned fin-servo plant reaches
    # RunRequest.actuator_override; the locked reference no longer inherits a
    # hidden generic default from the simulator.
    assert req.actuator_override is not None
    assert req.actuator_override.kind == "first_order"
    assert req.actuator_override.tau_servo_s == pytest.approx(0.025)
    assert req.actuator_override.delta_max_deg == pytest.approx(15.0)
    assert req.actuator_override.delta_min_deg == pytest.approx(-15.0)
    assert req.actuator_override.rate_max_dps == pytest.approx(300.0)
    # launch: 20 deg ELEVATION (from horizontal) → launch_pitch_deg = 20 deg
    # (unified convention, J-LAUNCH-ELEVATION-UNIFY).
    assert req.launch_pitch_deg == pytest.approx(20.0, abs=1e-6)
    # target 3500 m down-range, success radius 100 m.
    assert req.target_pose is not None
    assert req.target_pose.position_ned[0] == pytest.approx(3500.0, abs=1e-6)
    assert req.success_radius_m == pytest.approx(100.0, abs=1e-6)
    # the realistic library sensor suite reaches the run — every sensor the
    # per-phase aiding mask activates names its real chip (Rule #36): the
    # coast phase turns on baro + mag, so the library suite MUST carry
    # BMP388 + BMM150 or the run-time SensorsConfig coherence validator 422s
    # ("mode='library' active sensor 'baro' requires chip_ref").
    assert req.sensors is not None
    assert req.sensors.mode == "library"
    assert req.sensors.imu is not None and req.sensors.imu.chip_ref == "bmi088"
    assert req.sensors.baro is not None and req.sensors.baro.chip_ref == "bmp388"
    assert req.sensors.mag is not None and req.sensors.mag.chip_ref == "bmm150"
    assert req.sensors.gps is not None and req.sensors.gps.chip_ref == "ublox-zed-f9p"
    # J-CAT-NAV-TUNING — the catalog-locked EKF tuning reaches the run wire
    # so the catalog-pinned CPA replays even if C++ defaults shift.
    assert req.navigation_params is not None
    assert req.navigation_params.ekf_q_diag == [0.05, 0.005, 0.0001, 0.001]
    assert req.navigation_params.ekf_r_diag == [4.0, 0.04, 1.0]
    expected_aiding = {
        "ekf15_cov_floor_att_rad": 0.0175,
        "ekf15_cov_floor_gyro_bias_rad_s": 0.02,
        "ekf15_cov_floor_accel_bias_m_s2": 0.1,
        "ekf15_velocity_attitude_aoa_tol_rad": 0.105,
        "ekf15_velocity_attitude_min_speed_m_s": 30.0,
        "ekf15_gravity_leveling_accel_tol_m_s2": 2.0,
        "ekf15_gravity_leveling_sigma_m_s2": 0.5,
        "ekf15_reacquire_att_sigma_rad": 0.5,
        "ekf15_reacquire_gyro_bias_sigma_rad_s": 0.05,
        "ekf15_reacquire_rejection_accum_threshold": 30.0,
        "ekf15_reacquire_rejection_decay": 0.9,
    }
    for field, expected in expected_aiding.items():
        assert getattr(req.navigation_params, field) == pytest.approx(expected)


def test_qabthah1_declares_no_seeker_as_catalog_data(reference_scenario, run_request) -> None:
    raw = yaml.safe_load(
        (
            ROOT
            / "web"
            / "public"
            / "data"
            / "rocket_models"
            / ROCKET_ID
            / "rocket_properties.yaml"
        ).read_text()
    )
    assert raw["seekers"] == []
    assert "seeker" not in reference_scenario.gnc_draft
    assert run_request.seeker_override is None
    assert run_request.seeker_los_noise is None


# ---------------------------------------------------------------------------
# 1b. The projected sensor suite is DENSE — every canonical kind/phase present.
#     J-GNC-SENSOR-DENSIFY (2026-07-01): Qabthah1 authors only
#     ``noise_multipliers: { imu: 1.0 }``; the pre-fix projection copied that
#     verbatim so every GNC Live-Lab compare 422'd on ``SensorsConfig``
#     ("noise_multipliers must list every sensor"). The projection now fills
#     the gaps with the nominal 1.0 + canonical aiding schedule, so the
#     ``SensorsConfig`` the RunRequest carries is valid by construction.
# ---------------------------------------------------------------------------
_CANONICAL_KINDS = ["baro", "gps", "imu", "mag"]
_CANONICAL_PHASES = ["boost", "coast", "terminal"]


def test_projected_sensor_suite_is_dense(run_request) -> None:
    sensors = run_request.sensors
    assert sensors is not None
    # noise_multipliers: every kind present; the authored imu survives, the
    # three unauthored kinds fall back to the nominal identity 1.0 (Rule #36).
    assert sorted(sensors.noise_multipliers.keys()) == _CANONICAL_KINDS
    assert sensors.noise_multipliers["imu"] == pytest.approx(1.0)
    assert sensors.noise_multipliers["gps"] == pytest.approx(1.0)
    assert sensors.noise_multipliers["baro"] == pytest.approx(1.0)
    assert sensors.noise_multipliers["mag"] == pytest.approx(1.0)
    # per_phase: every phase, every kind — matches the authored Qabthah1 mask.
    assert sorted(sensors.per_phase.keys()) == _CANONICAL_PHASES
    for phase in _CANONICAL_PHASES:
        assert sorted(sensors.per_phase[phase].keys()) == _CANONICAL_KINDS


def test_projected_sensor_suite_validates_as_sensorsconfig(run_request) -> None:
    """The projected sensors round-trip through the run-time SensorsConfig
    validator without a 422 — the exact validation the ``/api/gnc/compare``
    and ``/api/runs`` endpoints run. A partial spec (the pre-fix bug) raises
    ``ValidationError`` here; a dense one passes."""
    from m13_py.server.gnc_config import SensorsConfig

    payload = run_request.sensors.model_dump(by_alias=True)
    # Must not raise — the dense projection is a valid SensorsConfig.
    revalidated = SensorsConfig.model_validate(payload)
    assert sorted(revalidated.noise_multipliers.keys()) == _CANONICAL_KINDS


# ---------------------------------------------------------------------------
# 3. The LOCKED catalog reference is now complete and builds a direct run.
# ---------------------------------------------------------------------------
def test_locked_catalog_reference_is_complete_for_direct_run(reference_scenario) -> None:
    completeness = reference_scenario.catalog_completeness
    assert completeness is not None
    assert completeness.ok
    assert completeness.gaps == []

    req = scenario_run_builder.build_run_request(reference_scenario)
    assert req.preset == ROCKET_ID
    assert req.guidance_params is not None
    assert req.guidance_params.accel_cmd_max == pytest.approx(200.0)
    assert req.gain_schedule_enabled is False
    # J-CAT-PID-MIGRATION — the locked reference carries the roll-off tuning too.
    assert req.control_params is not None
    assert req.control_params.kp_roll == pytest.approx(0.0)
    assert req.control_params.k_att_roll == pytest.approx(0.0)
    assert req.actuator_override is not None
    assert req.actuator_override.kind == "first_order"
    assert req.actuator_override.tau_servo_s == pytest.approx(0.025)


def test_locked_catalog_reference_gnc_draft_validates_for_review(
    reference_scenario,
) -> None:
    """The locked catalog GNC draft is review/sign valid, not just run-valid."""
    draft = reference_scenario.gnc_draft
    assert "sourceRocketId" not in draft
    assert "recommendedGncStatus" not in draft
    assert "controlGainTable" not in draft

    nav = draft["navigation"]
    assert nav["backend"] == "ekf15"
    assert len(nav["q"]) == 15
    assert len(nav["r"]) == 6
    assert nav["ekfQDiag"] == [0.05, 0.005, 0.0001, 0.001]
    assert nav["ekfRDiag"] == [4.0, 0.04, 1.0]
    assert nav["ekf15GravityLevelingAccelTolMS2"] == pytest.approx(2.0)
    assert nav["ekf15ReacquireRejectionDecay"] == pytest.approx(0.9)

    control = draft["control"]
    assert control["backend"] == "pid-cascade"
    assert control["gains"] == {"kp": 1.5, "ki": 0.05, "kd": 0.4}
    assert control["gainScheduleEnabled"] is False
    # J-CTRL-ALT-HOLD-MIGRATION — the FULL catalog control_tuning is projected
    # onto control.params (the roll-off zeros + the kp/kd pitch/yaw recipe +
    # pinned expert zeros + the explicitly-disabled alt_hold_* feature). Exact
    # equality guards both dropped keys AND foreign keys.
    assert control["params"] == _FULL_CATALOG_CONTROL_TUNING

    result = validate_config(_strip_gnc_run_wire_for_validate(draft))
    assert result.valid, [e.model_dump() for e in result.errors]
    assert result.readiness.is_ready
    assert result.readiness.gaps == []


# ---------------------------------------------------------------------------
# 2. The as-written scenario flies through the C++ core and reports an
#    honest miss against the catalog's own success radius.
# ---------------------------------------------------------------------------
def test_qabthah1_catalog_reference_flies_through_core(client, run_request) -> None:
    payload = run_request.model_dump(by_alias=True, exclude_none=True)
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()

    # A genuine, multi-second 6-DOF flight (not a 1-tick degenerate run).
    assert body["steps"] > 50
    assert body["max_altitude"] > 100.0
    assert body["reliable"] is True
    assert body["unreliable_reason"] is None
    assert body["impact_event"]["kind"] != "failed"
    assert body["impact_event"].get("reason") is None

    # J-QABTHAH1-RADIAL-P90 — verify the executable handoff from runtime
    # evidence, not from the authored label alone. The accepted boost route
    # uses the attitude realization (preserving target bearing) and hands PN
    # authority over once slant range is below 750 m plus the authored dwell.
    effective = body["guidance_program_effective"]["segments"]
    assert effective[0]["guard"] == "range_to_go_below"
    assert effective[0]["guard_value"] == pytest.approx(750.0)
    exit_s = effective[0]["exited_at_s"]
    assert exit_s == pytest.approx(13.76, abs=0.02)
    exit_sample = min(
        body["history"], key=lambda sample: abs(sample["t"] - exit_s)
    )
    slant_range_m = math.dist(
        exit_sample["pos_ned"], run_request.target_pose.position_ned
    )
    assert slant_range_m <= 750.0
    boost = [sample for sample in body["history"] if sample["t"] <= exit_s]
    assert max(sample["altitude"] for sample in boost) == pytest.approx(
        187.66246552706087, abs=0.01
    )

    miss = body.get("miss")
    assert miss is not None, "closed-loop + target run must report a miss"
    assert miss["min_range_m"] is not None
    assert miss["min_range_m"] >= 0.0

    raw = yaml.safe_load(
        (
            ROOT
            / "web"
            / "public"
            / "data"
            / "rocket_models"
            / ROCKET_ID
            / "rocket_properties.yaml"
        ).read_text()
    )
    catalog_acceptance = raw["recommended_gnc"]["acceptance"]

    # The catalog acceptance record is executable lineage, not prose. It pins
    # the analytic CPA (`miss_distance_m`) emitted by THIS production request.
    # Any future physics/projection change must update the catalog and frozen
    # golden together; a broad "<= 40 m" assertion can no longer hide drift.
    radius = run_request.success_radius_m or 100.0
    assert miss["min_range_m"] <= radius, (
        f"Qabthah1 catalog-as-written closest approach "
        f"{miss['min_range_m']:.1f} m exceeds the catalog success radius "
        f"{radius:.1f} m (hit={miss.get('hit')})."
    )
    assert miss["metric_kind"] == "cpa"
    assert miss["intercepted"] is True  # analytic CPA solver resolved
    assert miss["miss_distance_m"] == pytest.approx(
        catalog_acceptance["miss_m"], abs=5e-7
    )
    assert catalog_acceptance["intercept"] == "pass"
    assert miss.get("hit") is True
    assert miss["success_radius_m"] == pytest.approx(100.0)
    # No physical target footprint was authored. Neither `hit` nor
    # `intercepted` may be promoted to collision truth.
    assert miss["target_radius_m"] is None
    assert miss["physical_hit"] is None
    assert miss["target_reached"] is False


def test_qabthah1_auto_equals_static_and_schedule_installs_pid_cascade(
    client, run_request
) -> None:
    """Production endpoint contract for the three gain-source states.

    J-GNC-GAIN-SCHEDULING-MASTER Session 1 (2026-07-14): the tri-state "Auto"
    mode is RETIRED. Removing the override (None) and explicitly selecting
    Static MUST produce the same deterministic Qabthah1 response (the retired-
    Auto adapter defaults to static). Explicit Schedule (enabled=True) now
    SUCCEEDS (HTTP 200) because the on-disk gain_table.json/bin is pid-cascade
    (matching the catalog's control_backend) — the run flies the flat cap-bound
    schedule (note: this produces a departure because the flat kp≈0.3 is too
    low; that is Session 4's problem, not Session 1's).
    """
    payload = run_request.model_dump(by_alias=True, exclude_none=True)
    auto_payload = dict(payload)
    auto_payload.pop("gain_schedule_enabled", None)
    static_payload = dict(payload)
    static_payload["gain_schedule_enabled"] = False

    auto_response = client.post("/api/runs", json=auto_payload)
    static_response = client.post("/api/runs", json=static_payload)
    assert auto_response.status_code == 200, auto_response.text
    assert static_response.status_code == 200, static_response.text
    auto_body = auto_response.json()
    static_body = static_response.json()
    # The request snapshot hash/timestamp and mode-disclosure warning must
    # differ because one request omitted the override and one authored False.
    # Physics, however, is exactly the same static controller path (the
    # retired-Auto adapter resolves None → static because runtime_default is
    # not "schedule").
    for key in (
        "steps",
        "final_time",
        "max_altitude",
        "peak_q_pa",
        "peak_lateral_g",
        "flight_phase_final",
        "miss",
        "trajectory",
    ):
        assert auto_body[key] == static_body[key], key

    # Explicit Schedule now succeeds (the on-disk pid-cascade sidecar matches).
    schedule_payload = dict(payload)
    schedule_payload["gain_schedule_enabled"] = True
    schedule_response = client.post("/api/runs", json=schedule_payload)
    assert schedule_response.status_code == 200, schedule_response.text
    # The scheduled run diverges from static (flat cap-bound table has different
    # gains than the catalog control_tuning) — we just confirm it ran, not that
    # it intercepted (that's Session 8's pilot job).
    schedule_body = schedule_response.json()
    assert schedule_body["steps"] > 0


# ---------------------------------------------------------------------------
# 1c. Focused unit coverage of the densifier branch in ``_project_sensors``
#     (Rule #59 — test the gate directly, not only end-to-end). Synthetic
#     partial inputs prove the missing-kind / missing-phase / no-authoring
#     branches without depending on any catalog file.
# ---------------------------------------------------------------------------
def test_project_sensors_fills_partial_noise_and_phase() -> None:
    from m13_py.server.catalog_scenarios import _project_sensors

    # Only imu authored in noise + a coast row missing mag + terminal absent.
    ref = {
        "sensors": {
            "mode": "library",
            "imu": {"chip_ref": "bmi088"},
            "noise_multipliers": {"imu": 2.0},
            "per_phase": {
                "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
                "coast": {"imu": True, "gps": True, "baro": True},
            },
        }
    }
    out = _project_sensors(ref)
    assert out is not None
    # noise: authored imu preserved, gaps → nominal 1.0, all four kinds present.
    assert sorted(out["noiseMultipliers"].keys()) == _CANONICAL_KINDS
    assert out["noiseMultipliers"]["imu"] == pytest.approx(2.0)
    assert out["noiseMultipliers"]["gps"] == pytest.approx(1.0)
    # per_phase: every phase present (terminal synthesised), every kind present.
    assert sorted(out["perPhase"].keys()) == _CANONICAL_PHASES
    for phase in _CANONICAL_PHASES:
        assert sorted(out["perPhase"][phase].keys()) == _CANONICAL_KINDS
    # coast row's missing mag filled from the canonical default (mag on).
    assert out["perPhase"]["coast"]["mag"] is True
    # terminal synthesised from canonical default: imu+gps on, baro+mag off.
    assert out["perPhase"]["terminal"] == {
        "imu": True,
        "gps": True,
        "baro": False,
        "mag": False,
    }
    # chip ref + mode pass through.
    assert out["mode"] == "library"
    assert out["imu"] == {"chipRef": "bmi088"}


def test_project_sensors_returns_none_when_no_schedule_authored() -> None:
    from m13_py.server.catalog_scenarios import _project_sensors

    # Only a chip ref + mode — no noise map, no per_phase → project the chip
    # refs but do NOT synthesise a full suite (the frontend seeds defaults on
    # first edit; a valid partial).
    out = _project_sensors({"sensors": {"mode": "ideal", "imu": {"chip_ref": "bmi088"}}})
    assert out is not None
    assert "noiseMultipliers" not in out
    assert "perPhase" not in out
    assert out["imu"] == {"chipRef": "bmi088"}

    # Nothing authored at all → None.
    assert _project_sensors({}) is None
    assert _project_sensors({"sensors": {}}) is None
