"""J-GNC-UI-05 §5.9 — unit tests for the backend subsystem-health derivation.

The derivation is duck-typed over the trace sample shape, so these tests build
lightweight ``SimpleNamespace`` samples (no native sim / no FastAPI needed) and
assert that every status is grounded in a discrete verdict/count — never an
invented threshold — and that a missing trace yields honest ``unavailable``
nodes (Rule #36).

@req Rule #3 Rule #13 Rule #36
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import NavigationMeasurementFreshness, SubsystemHealthReport
from m13_py.server.subsystem_health import derive_subsystem_health


def _meas(
    supported=True,
    attempts=10,
    accepted=10,
    rejected=0,
    last_attempt_time_s=0.0,
    last_accepted_time_s=0.0,
    last_status=1,
):
    return SimpleNamespace(
        supported=supported,
        attempts=attempts,
        accepted=accepted,
        rejected=rejected,
        last_attempt_time_s=last_attempt_time_s,
        last_accepted_time_s=last_accepted_time_s,
        last_status=last_status,
    )


def _imu(
    supported=True,
    samples=100,
    propagated=100,
    invalid=0,
    last_sample_time_s=0.0,
    last_propagated_time_s=0.0,
    last_status=3,
):
    return SimpleNamespace(
        supported=supported,
        samples=samples,
        propagated=propagated,
        invalid=invalid,
        last_sample_time_s=last_sample_time_s,
        last_propagated_time_s=last_propagated_time_s,
        last_status=last_status,
    )


def _nav(
    health=1,
    rejections_total=0,
    reset_count=0,
    state_valid=None,
    failure_reason=None,
    **sensors,
):
    if state_valid is None:
        state_valid = health in (1, 2)
    if failure_reason is None:
        failure_reason = 1 if health >= 3 else 0
    return SimpleNamespace(
        health=health,
        state_valid=state_valid,
        failure_reason=failure_reason,
        rejections_total=rejections_total,
        reset_count=reset_count,
        gps=sensors.get("gps", _meas()),
        imu=sensors.get("imu", _imu()),
        baro=sensors.get("baro", _meas()),
        mag=sensors.get("mag", _meas()),
    )


def _sample(
    *,
    t=0.0,
    gnc_input_time_s=None,
    nav_health=1,
    rejections_total=0,
    reset_count=0,
    guidance_fired=True,
    los_filter_rejections=0,
    control_fired=True,
    control_saturated=False,
    allocation_fired=True,
    sat_flag=False,
    allocator_saturation_available=True,
    allocator_saturated=False,
    any_saturated=False,
    motor_anomaly=False,
    nav=None,
):
    return SimpleNamespace(
        t=t,
        gnc_input_time_s=t if gnc_input_time_s is None else gnc_input_time_s,
        nav_fired=True,
        guidance_fired=guidance_fired,
        control_fired=control_fired,
        allocation_fired=allocation_fired,
        sat_flag=sat_flag,
        allocator_saturation_available=allocator_saturation_available,
        allocator_saturated=allocator_saturated,
        nav=nav
        or _nav(health=nav_health, rejections_total=rejections_total, reset_count=reset_count),
        guidance=SimpleNamespace(los_filter_rejections=los_filter_rejections),
        control=SimpleNamespace(saturated=control_saturated),
        actual=SimpleNamespace(any_saturated=any_saturated, motor_anomaly=motor_anomaly),
    )


def _by_name(report):
    return {n.subsystem: n for n in report.nodes}


def test_open_loop_none_is_six_unavailable_nodes():
    report = derive_subsystem_health(None)
    assert report.source == "no_closed_loop_trace"
    assert [n.subsystem for n in report.nodes] == [
        "sensors",
        "navigation",
        "guidance",
        "control",
        "allocation",
        "actuation",
    ]
    assert all(n.status == "unavailable" for n in report.nodes)
    assert all(n.reason_code == "no_closed_loop_trace" for n in report.nodes)
    navigation = _by_name(report)["navigation"]
    assert navigation.navigation_usable is None
    assert navigation.navigation_state_valid is None
    assert navigation.navigation_failure_reason is None
    assert navigation.navigation_failure_reason_name == "unknown"
    assert navigation.first_invalid_time_s is None
    assert navigation.last_valid_time_s is None
    assert navigation.measurement_freshness == []


def test_navigation_contract_rejects_missing_required_evidence_keys():
    common = {
        "subsystem": "navigation",
        "status": "failed",
        "reason_code": "estimator_failed",
        "reason_text": "failed",
        "source": "gnc_trace.nav",
        "causal_role": "candidate_cause",
        "navigation_usable": False,
        "navigation_state_valid": False,
        "navigation_failure_reason": 9,
        "navigation_failure_reason_name": "invalid_gps_measurement",
        "first_invalid_time_s": 1.0,
        "last_valid_time_s": 0.5,
        "measurement_time_reference_s": 1.0,
    }

    with pytest.raises(ValidationError, match="measurement_freshness"):
        SubsystemHealthReport(
            source="derived_from_gnc_trace",
            nodes=[common],
        )

    with pytest.raises(ValidationError, match="age_s"):
        NavigationMeasurementFreshness(
            sensor="gps",
            supported=True,
            last_accepted_time_s=0.5,
            last_status=1,
        )


def test_empty_trace_is_unavailable_not_ok():
    report = derive_subsystem_health([])
    assert report.source == "no_closed_loop_trace"
    assert all(n.status == "unavailable" for n in report.nodes)


def test_nominal_run_all_ok():
    trace = [_sample(t=float(i)) for i in range(5)]
    nodes = _by_name(derive_subsystem_health(trace))
    assert all(nodes[k].status == "ok" for k in nodes)
    # ok nodes carry no onset time and no fabricated cause.
    assert all(nodes[k].sample_time_s is None for k in nodes)
    assert all(nodes[k].causal_role == "not_isolated" for k in nodes)


def test_navigation_failed_is_candidate_cause_with_onset():
    trace = [
        _sample(t=0.0, nav_health=1),
        _sample(t=1.0, nav_health=2),
        _sample(t=2.0, gnc_input_time_s=1.75, nav_health=3, rejections_total=7),
        _sample(t=3.0, nav_health=3, rejections_total=9),
    ]
    nav = _by_name(derive_subsystem_health(trace))["navigation"]
    assert nav.status == "failed"
    assert nav.reason_code == "estimator_failed"
    assert nav.sample_time_s == 1.75  # causal GNC epoch, not plant endpoint 2.0
    assert nav.causal_role == "candidate_cause"
    assert "rejections=9" in nav.reason_text
    assert nav.linked_chart_id == "nav-health"


def test_navigation_failure_inhibits_every_downstream_branch_after_prior_success():
    """Regression: a historical fire must not remain a current OK verdict."""
    trace = [
        _sample(t=0.0),
        _sample(
            t=1.0,
            gnc_input_time_s=0.75,
            nav=_nav(health=3, state_valid=False, failure_reason=9),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
    ]
    nodes = _by_name(derive_subsystem_health(trace))

    assert nodes["navigation"].status == "failed"
    for subsystem in ("guidance", "control", "allocation", "actuation"):
        node = nodes[subsystem]
        assert node.status == "inhibited"
        assert node.reason_code == f"{subsystem}_inhibited_by_navigation"
        assert node.inhibited_by == "navigation"
        assert node.navigation_failure_reason == 9
        assert node.sample_time_s == 0.75


def test_downstream_execution_during_invalid_navigation_fails_loud():
    trace = [
        _sample(t=0.0),
        _sample(
            t=1.0,
            gnc_input_time_s=0.625,
            nav=_nav(health=3, state_valid=False, failure_reason=8),
            guidance_fired=True,
            control_fired=True,
            allocation_fired=True,
        ),
    ]
    nodes = _by_name(derive_subsystem_health(trace))
    for subsystem in ("guidance", "control", "allocation", "actuation"):
        node = nodes[subsystem]
        assert node.status == "failed"
        assert node.reason_code == f"{subsystem}_executed_with_invalid_navigation"
        assert node.inhibited_by is None
        assert node.sample_time_s == 0.625


def test_navigation_health_cannot_clear_an_invalid_state():
    trace = [
        _sample(
            t=4.0,
            nav=_nav(health=1, state_valid=False, failure_reason=7),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        )
    ]
    nav = _by_name(derive_subsystem_health(trace))["navigation"]
    assert nav.status == "failed"
    assert nav.reason_code == "estimator_health_state_conflict"
    assert nav.navigation_state_valid is False
    assert nav.navigation_failure_reason == 7


def test_navigation_exposes_numbered_failure_and_measurement_ages():
    nav_state = _nav(
        health=3,
        state_valid=False,
        failure_reason=10,
        gps=_meas(last_accepted_time_s=8.5, last_status=1),
        imu=_imu(last_propagated_time_s=9.75, last_status=3),
        baro=_meas(last_accepted_time_s=-1.0, last_status=2),
        mag=_meas(supported=False, last_accepted_time_s=-1.0, last_status=5),
    )
    trace = [
        _sample(
            t=10.0,
            gnc_input_time_s=9.8,
            nav=nav_state,
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        )
    ]
    node = _by_name(derive_subsystem_health(trace))["navigation"]
    freshness = {entry.sensor: entry for entry in node.measurement_freshness}

    assert node.navigation_failure_reason == 10
    assert "failure_reason=10 (invalid_barometer_measurement)" in node.reason_text
    assert node.measurement_time_reference_s == 9.8
    assert freshness["gps"].last_accepted_time_s == 8.5
    assert freshness["gps"].age_s == pytest.approx(1.3)
    assert freshness["imu"].last_accepted_time_s == 9.75
    assert freshness["imu"].age_s == pytest.approx(0.05)
    assert freshness["baro"].last_accepted_time_s is None
    assert freshness["baro"].age_s is None
    assert freshness["mag"].supported is False


def test_navigation_publishes_current_invalid_interval_and_last_usable_epoch():
    trace = [
        _sample(t=0.0, gnc_input_time_s=0.0),
        _sample(t=1.0, gnc_input_time_s=0.8),
        _sample(
            t=2.0,
            gnc_input_time_s=1.6,
            nav=_nav(health=3, state_valid=False, failure_reason=9),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
        _sample(
            t=3.0,
            gnc_input_time_s=2.6,
            nav=_nav(health=3, state_valid=False, failure_reason=9),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
    ]
    node = _by_name(derive_subsystem_health(trace))["navigation"]

    assert node.first_invalid_time_s == 1.6
    assert node.last_valid_time_s == 0.8
    assert node.navigation_usable is False
    assert node.navigation_failure_reason == 9
    assert node.navigation_failure_reason_name == "invalid_gps_measurement"


def test_navigation_recovery_then_second_failure_resets_invalid_interval():
    trace = [
        _sample(t=0.0, gnc_input_time_s=0.0),
        _sample(
            t=1.0,
            gnc_input_time_s=0.8,
            nav=_nav(health=3, state_valid=False, failure_reason=8),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
        _sample(t=2.0, gnc_input_time_s=1.8),
        _sample(
            t=3.0,
            gnc_input_time_s=2.8,
            nav=_nav(health=3, state_valid=False, failure_reason=10),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
    ]
    node = _by_name(derive_subsystem_health(trace))["navigation"]

    assert node.first_invalid_time_s == 2.8
    assert node.last_valid_time_s == 1.8


def test_navigation_never_valid_and_currently_valid_boundaries_are_explicit():
    never_valid = [
        _sample(
            t=0.0,
            gnc_input_time_s=0.0,
            nav=_nav(health=0, state_valid=False, failure_reason=0),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
        _sample(
            t=1.0,
            gnc_input_time_s=0.9,
            nav=_nav(health=0, state_valid=False, failure_reason=0),
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        ),
    ]
    never_node = _by_name(derive_subsystem_health(never_valid))["navigation"]
    assert never_node.first_invalid_time_s == 0.0
    assert never_node.last_valid_time_s is None

    valid_node = _by_name(
        derive_subsystem_health(
            [
                _sample(t=0.0, gnc_input_time_s=0.0),
                _sample(t=1.0, gnc_input_time_s=0.9, nav_health=2),
            ]
        )
    )["navigation"]
    assert valid_node.first_invalid_time_s is None
    assert valid_node.last_valid_time_s == 0.9
    assert valid_node.navigation_usable is True


def test_navigation_future_sensor_timestamp_has_unavailable_age():
    node = _by_name(
        derive_subsystem_health(
            [
                _sample(
                    t=10.0,
                    gnc_input_time_s=9.0,
                    nav=_nav(gps=_meas(last_accepted_time_s=9.5)),
                )
            ]
        )
    )["navigation"]
    gps = next(row for row in node.measurement_freshness if row.sensor == "gps")

    assert gps.last_accepted_time_s == 9.5
    assert gps.age_s is None


def test_unknown_navigation_failure_ordinal_stays_explicit():
    node = _by_name(
        derive_subsystem_health(
            [
                _sample(
                    t=1.0,
                    nav=_nav(health=3, state_valid=False, failure_reason=99),
                    guidance_fired=False,
                    control_fired=False,
                    allocation_fired=False,
                )
            ]
        )
    )["navigation"]

    assert node.navigation_failure_reason == 99
    assert node.navigation_failure_reason_name == "unknown"


def test_navigation_degraded():
    trace = [_sample(t=float(i), nav_health=2) for i in range(3)]
    nav = _by_name(derive_subsystem_health(trace))["navigation"]
    assert nav.status == "degraded"
    assert nav.causal_role == "candidate_cause"


def test_control_saturation_sustained_is_degraded():
    trace = [
        _sample(t=0.0, control_saturated=False),
        _sample(t=1.0, gnc_input_time_s=0.8, control_saturated=True),
        _sample(t=2.0, control_saturated=True),
    ]
    control = _by_name(derive_subsystem_health(trace))["control"]
    assert control.status == "degraded"
    assert control.sample_time_s == 0.8
    assert "2/3" in control.reason_text
    assert control.causal_role == "symptom"


def test_control_transient_saturation_is_warning():
    trace = [
        _sample(t=0.0, control_saturated=True),
        _sample(t=1.0, control_saturated=False),
    ]
    control = _by_name(derive_subsystem_health(trace))["control"]
    assert control.status == "warning"


def test_actuation_motor_anomaly_is_failed():
    trace = [
        _sample(t=0.0),
        _sample(t=1.0, gnc_input_time_s=0.8, motor_anomaly=True),
    ]
    act = _by_name(derive_subsystem_health(trace))["actuation"]
    assert act.status == "failed"
    assert act.reason_code == "motor_anomaly"
    assert act.sample_time_s == 1.0


def test_allocation_onset_uses_gnc_clock_but_physical_actuation_uses_plant_clock():
    trace = [
        _sample(t=0.0),
        _sample(
            t=1.0,
            gnc_input_time_s=0.8,
            allocator_saturated=True,
            any_saturated=True,
        ),
        _sample(
            t=2.0,
            gnc_input_time_s=1.8,
            allocator_saturated=False,
            any_saturated=False,
        ),
    ]
    nodes = _by_name(derive_subsystem_health(trace))

    assert nodes["allocation"].sample_time_s == 0.8
    assert nodes["actuation"].sample_time_s == 1.0


@pytest.mark.parametrize("invalid_gnc_time", [float("nan"), -1.0])
def test_invalid_gnc_clock_is_not_relabelled_with_plant_endpoint(invalid_gnc_time):
    nav_state = _nav(
        health=3,
        state_valid=False,
        failure_reason=9,
        gps=_meas(last_accepted_time_s=7.5),
    )
    trace = [
        _sample(
            t=8.0,
            gnc_input_time_s=invalid_gnc_time,
            nav=nav_state,
            guidance_fired=False,
            control_fired=False,
            allocation_fired=False,
        )
    ]
    nodes = _by_name(derive_subsystem_health(trace))
    nav = nodes["navigation"]
    gps = next(row for row in nav.measurement_freshness if row.sensor == "gps")

    assert nav.sample_time_s is None
    assert nav.first_invalid_time_s is None
    assert nav.last_valid_time_s is None
    assert nav.measurement_time_reference_s is None
    assert gps.last_accepted_time_s == 7.5
    assert gps.age_s is None
    assert "invalid gnc_input_time_s" in nav.reason_text
    for subsystem in ("guidance", "control", "allocation", "actuation"):
        assert nodes[subsystem].sample_time_s is None


def test_sensor_rejections_are_warning():
    trace = [
        _sample(t=0.0, nav=_nav(gps=_meas(attempts=10, accepted=8, rejected=2))),
    ]
    sensors = _by_name(derive_subsystem_health(trace))["sensors"]
    assert sensors.status == "warning"
    assert sensors.reason_code == "sensor_rejections"
    assert "gps 2 rejected" in sensors.reason_text


def test_sensor_never_accepting_is_failed():
    trace = [
        _sample(t=0.0, nav=_nav(baro=_meas(attempts=10, accepted=0, rejected=10))),
    ]
    sensors = _by_name(derive_subsystem_health(trace))["sensors"]
    assert sensors.status == "failed"
    assert sensors.reason_code == "sensor_not_accepting"


def test_current_invalid_sensor_verdict_is_failed_despite_prior_accepts():
    trace = [
        _sample(
            t=0.0,
            nav=_nav(gps=_meas(attempts=10, accepted=9, rejected=1, last_status=4)),
        )
    ]
    sensors = _by_name(derive_subsystem_health(trace))["sensors"]
    assert sensors.status == "failed"
    assert sensors.reason_code == "sensor_not_accepting"
    assert "gps current status=4" in sensors.reason_text


def test_no_supported_sensors_is_unavailable():
    trace = [
        _sample(
            t=0.0,
            nav=_nav(
                gps=_meas(supported=False),
                imu=_imu(supported=False),
                baro=_meas(supported=False),
                mag=_meas(supported=False),
            ),
        )
    ]
    sensors = _by_name(derive_subsystem_health(trace))["sensors"]
    assert sensors.status == "unavailable"
    assert sensors.reason_code == "no_sensor_diagnostics"


def test_guidance_never_fired_is_unavailable():
    trace = [_sample(t=0.0, guidance_fired=False)]
    guidance = _by_name(derive_subsystem_health(trace))["guidance"]
    assert guidance.status == "unavailable"
    assert guidance.reason_code == "no_guidance"


def test_guidance_los_rejections_is_warning():
    trace = [_sample(t=0.0, los_filter_rejections=3)]
    guidance = _by_name(derive_subsystem_health(trace))["guidance"]
    assert guidance.status == "warning"
    assert guidance.linked_chart_id == "los-rejections"


def test_allocation_saturation_uses_allocator_owned_verdict():
    trace = [
        _sample(t=0.0, allocator_saturated=True),
        _sample(t=1.0, allocator_saturated=False),
    ]
    allocation = _by_name(derive_subsystem_health(trace))["allocation"]
    assert allocation.status == "warning"
    assert allocation.source == "gnc_trace.{gnc_input_time_s,allocator_saturated}"
    assert allocation.linked_chart_id == "actuator-trace"


def test_controller_and_allocator_saturation_are_independent():
    trace = [
        _sample(t=0.0, control_saturated=True, sat_flag=True),
        _sample(t=1.0, control_saturated=False, sat_flag=False),
    ]
    nodes = _by_name(derive_subsystem_health(trace))
    assert nodes["control"].status == "warning"
    assert nodes["allocation"].status == "ok"


def test_allocator_and_physical_actuator_verdicts_can_disagree():
    allocator_only = _by_name(
        derive_subsystem_health(
            [
                _sample(t=0.0, allocator_saturated=True),
                _sample(t=1.0, allocator_saturated=False),
            ]
        )
    )
    assert allocator_only["control"].status == "ok"
    assert allocator_only["allocation"].status == "warning"
    assert allocator_only["actuation"].status == "ok"

    physical_only = _by_name(
        derive_subsystem_health(
            [
                _sample(t=0.0, any_saturated=True),
                _sample(t=1.0, any_saturated=False),
            ]
        )
    )
    assert physical_only["control"].status == "ok"
    assert physical_only["allocation"].status == "ok"
    assert physical_only["actuation"].status == "warning"


def test_allocator_without_independent_verdict_is_unavailable_not_clear():
    trace = [
        _sample(
            t=0.0,
            sat_flag=True,
            allocator_saturation_available=False,
            allocator_saturated=False,
        )
    ]
    allocation = _by_name(derive_subsystem_health(trace))["allocation"]
    assert allocation.status == "unavailable"
    assert allocation.reason_code == "allocator_saturation_unavailable"
    assert allocation.source == "gnc_trace.allocator_saturation_available"


def test_partially_instrumented_allocator_trace_fails_closed():
    trace = [
        _sample(t=0.0, allocator_saturation_available=True),
        _sample(t=1.0, allocator_saturation_available=False),
    ]
    allocation = _by_name(derive_subsystem_health(trace))["allocation"]
    assert allocation.status == "unavailable"
