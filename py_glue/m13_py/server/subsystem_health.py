"""J-GNC-UI-05 §5.9 — backend-derived subsystem health chain.

Computes the Sensors→Navigation→Guidance→Control→Allocation→Actuation health
chain from the authoritative closed-loop trace (Rule #3 single source of
truth). Every status is grounded in a discrete C++ verdict (``nav.health``
enum, per-sensor ``last_status``/accept-reject counts, ``control.saturated``,
the allocator-owned ``allocator_saturated`` verdict,
``actual.any_saturated``, ``motor_anomaly``) or a factual count that is echoed
in ``reason_text`` — never an invented threshold. Open-loop
runs (no trace) yield six ``unavailable`` nodes, not a fabricated ``ok``
(Rule #36 / #13).

Pure functions only — no FastAPI/sim imports — so the derivation is trivially
unit-testable (Rule #22 / #23).

Trace rows carry two deliberately distinct clocks: ``gnc_input_time_s`` is
the causal epoch consumed by navigation/guidance/control/allocation, whereas
``t`` is the plant endpoint observed after integration.  Health onsets retain
the clock owned by their evidence; a missing/invalid GNC epoch is never
silently replaced by the later plant time.

@req Rule #3 Rule #13 Rule #14 Rule #36
"""

from __future__ import annotations

import math
from typing import Callable, List, Optional, Sequence

from m13_py.server.schemas import (
    ActuatorRealizationIdentity,
    GncTraceSampleOut,
    NavigationSubsystemNodeHealth,
    NavigationMeasurementFreshness,
    NonNavigationSubsystemNodeHealth,
    SubsystemHealthReport,
    SubsystemNodeHealth,
)

# nav.health ordinal → label. Mirrors the C++ EstimatorHealth enum and the
# frontend NAV_HEALTH_LABELS (GncNavigationCard.vue).
_NAV_HEALTH_LABELS = ("initializing", "nominal", "degraded", "failed")
_NAV_FAILURE_LABELS = (
    "none",
    "non_finite_state_or_covariance",
    "position_envelope_exceeded",
    "velocity_envelope_exceeded",
    "covariance_envelope_exceeded",
    "innovation_rejection_lockout",
    "missing_flight_initialization",
    "unsupported_flight_input",
    "invalid_imu_measurement",
    "invalid_gps_measurement",
    "invalid_barometer_measurement",
    "invalid_magnetometer_measurement",
    "invalid_alignment_measurement",
)


def _enum_label(labels: Sequence[str], value: int) -> str:
    return labels[value] if 0 <= value < len(labels) else "unknown"


def _nav_usable(sample: GncTraceSampleOut) -> bool:
    """True only for a trustworthy nominal or degraded navigation state."""
    return bool(sample.nav.state_valid) and int(sample.nav.health) in (1, 2)


def _nav_blocks(sample: GncTraceSampleOut) -> bool:
    """True when the authoritative row forbids downstream GNC execution."""
    return not _nav_usable(sample)


def _current_run_start(
    trace: Sequence[GncTraceSampleOut],
    predicate: Callable[[GncTraceSampleOut], bool],
) -> int:
    """First index in the final contiguous run satisfying ``predicate``."""
    index = len(trace) - 1
    while index > 0 and predicate(trace[index - 1]):
        index -= 1
    return index


def _finite_nonnegative(value: object) -> Optional[float]:
    numeric = float(value)
    return numeric if math.isfinite(numeric) and numeric >= 0.0 else None


def _gnc_event_time(sample: GncTraceSampleOut) -> Optional[float]:
    """Causal epoch for pre-plant GNC decisions on one trace row."""
    return _finite_nonnegative(sample.gnc_input_time_s)


def _plant_event_time(sample: GncTraceSampleOut) -> Optional[float]:
    """Post-integration epoch for physical observations on one trace row."""
    return _finite_nonnegative(sample.t)


def _measurement_freshness(
    sample: GncTraceSampleOut,
) -> tuple[Optional[float], List[NavigationMeasurementFreshness]]:
    reference = _gnc_event_time(sample)

    nav = sample.nav
    rows: List[NavigationMeasurementFreshness] = []
    for sensor, diag, time_attr in (
        ("gps", nav.gps, "last_accepted_time_s"),
        ("imu", nav.imu, "last_propagated_time_s"),
        ("baro", nav.baro, "last_accepted_time_s"),
        ("mag", nav.mag, "last_accepted_time_s"),
    ):
        last_time = _finite_nonnegative(getattr(diag, time_attr))
        delta = None if last_time is None or reference is None else reference - last_time
        age = None if delta is None else _finite_nonnegative(delta)
        rows.append(
            NavigationMeasurementFreshness(
                sensor=sensor,  # type: ignore[arg-type]
                supported=bool(diag.supported),
                last_accepted_time_s=last_time,
                age_s=age,
                last_status=int(diag.last_status),
            )
        )
    return reference, rows


def _freshness_text(rows: Sequence[NavigationMeasurementFreshness]) -> str:
    values = []
    for row in rows:
        if not row.supported:
            values.append(f"{row.sensor}=unsupported")
        elif row.last_accepted_time_s is None:
            values.append(f"{row.sensor}=never accepted")
        elif row.age_s is None:
            values.append(f"{row.sensor}_age_s=unavailable")
        else:
            values.append(f"{row.sensor}_age_s={row.age_s:.6g}")
    return ", ".join(values)


def _unavailable(
    subsystem: str,
    reason_code: str,
    chart: Optional[str],
    *,
    reason_text: str = "No diagnostic evidence on the trace for this subsystem.",
    source: str = "gnc_trace",
) -> SubsystemNodeHealth:
    common = dict(
        subsystem=subsystem,  # type: ignore[arg-type]
        status="unavailable",
        reason_code=reason_code,
        reason_text=reason_text,
        source=source,
        sample_time_s=None,
        causal_role="not_isolated",
        linked_chart_id=chart,
    )
    if subsystem == "navigation":
        return NavigationSubsystemNodeHealth(
            **common,
            navigation_usable=None,
            navigation_state_valid=None,
            navigation_failure_reason=None,
            navigation_failure_reason_name="unknown",
            first_invalid_time_s=None,
            last_valid_time_s=None,
            measurement_time_reference_s=None,
            measurement_freshness=[],
        )
    return NonNavigationSubsystemNodeHealth(**common)


def _navigation_node(trace: Sequence[GncTraceSampleOut]) -> SubsystemNodeHealth:
    final_sample = trace[-1]
    last = final_sample.nav
    health = int(last.health)
    state_valid = bool(last.state_valid)
    failure_reason = int(last.failure_reason)
    rejections = int(last.rejections_total)
    resets = int(last.reset_count)
    health_label = _enum_label(_NAV_HEALTH_LABELS, health)
    failure_label = _enum_label(_NAV_FAILURE_LABELS, failure_reason)

    # The final row is the health report's current truth. Historical peaks are
    # not allowed to keep a recovered estimator failed, and historical nominal
    # ticks are not allowed to clear a currently invalid state.
    if health >= 3 and not state_valid:
        status, code = "failed", "estimator_failed"
        onset_predicate = _nav_blocks
    elif health >= 3 or (health in (1, 2) and not state_valid) or (health == 0 and state_valid):
        status, code = "failed", "estimator_health_state_conflict"
        onset_predicate = lambda s: (
            int(s.nav.health) >= 3
            or not bool(s.nav.state_valid)
            or (int(s.nav.health) == 0 and bool(s.nav.state_valid))
        )
    elif health == 2:
        status, code = "degraded", "estimator_degraded"
        onset_predicate = lambda s: int(s.nav.health) == 2 and bool(s.nav.state_valid)
    elif health == 1:
        status, code = "ok", "estimator_nominal"
        onset_predicate = lambda _s: False
    else:
        status, code = "warning", "estimator_never_nominal"
        onset_predicate = lambda s: int(s.nav.health) == 0 and not bool(s.nav.state_valid)

    reference_time, freshness = _measurement_freshness(final_sample)
    onset_time: Optional[float] = None
    if status != "ok":
        onset_time = _gnc_event_time(trace[_current_run_start(trace, onset_predicate)])
    freshness_epoch = (
        f"measurement ages at GNC t={reference_time:.6g}s"
        if reference_time is not None
        else "measurement ages unavailable: invalid gnc_input_time_s"
    )
    first_invalid_time: Optional[float] = None
    if not _nav_usable(final_sample):
        first_invalid_time = _gnc_event_time(
            trace[_current_run_start(trace, _nav_blocks)]
        )
    last_valid_time = next(
        (
            event_time
            for sample in reversed(trace)
            if _nav_usable(sample)
            for event_time in [_gnc_event_time(sample)]
            if event_time is not None
        ),
        None,
    )
    return NavigationSubsystemNodeHealth(
        subsystem="navigation",
        status=status,  # type: ignore[arg-type]
        reason_code=code,
        reason_text=(
            f"current health={health_label}; state_valid={str(state_valid).lower()}; "
            f"failure_reason={failure_reason} ({failure_label}); innovation "
            f"rejections={rejections}; resets={resets}; {freshness_epoch}: "
            f"{_freshness_text(freshness)}"
        ),
        source=(
            "gnc_trace.{gnc_input_time_s,nav."
            "{health,state_valid,failure_reason,gps,imu,baro,mag}}"
        ),
        sample_time_s=onset_time,
        causal_role="candidate_cause" if status in ("failed", "degraded") else "not_isolated",
        linked_chart_id="nav-health",
        navigation_usable=_nav_usable(final_sample),
        navigation_state_valid=state_valid,
        navigation_failure_reason=failure_reason,
        navigation_failure_reason_name=failure_label,
        first_invalid_time_s=first_invalid_time,
        last_valid_time_s=last_valid_time,
        measurement_time_reference_s=reference_time,
        measurement_freshness=freshness,
    )


def _sensors_node(trace: Sequence[GncTraceSampleOut]) -> SubsystemNodeHealth:
    last = trace[-1].nav
    failed: List[str] = []
    noisy: List[str] = []
    supported_any = False
    # gps / baro / mag share the accept-reject measurement schema.
    for name, diag in (("gps", last.gps), ("baro", last.baro), ("mag", last.mag)):
        if not bool(diag.supported):
            continue
        supported_any = True
        attempts = int(diag.attempts)
        accepted = int(diag.accepted)
        rejected = int(diag.rejected)
        last_status = int(diag.last_status)
        if last_status in (4, 5):
            failed.append(f"{name} current status={last_status}")
        elif attempts > 0 and accepted == 0:
            failed.append(f"{name} 0/{attempts} accepted")
        elif last_status == 2:
            noisy.append(f"{name} current status=2; {rejected} rejected total")
        elif rejected > 0:
            noisy.append(f"{name} {rejected} rejected total")
    # imu uses samples / propagated / invalid.
    imu = last.imu
    if bool(imu.supported):
        supported_any = True
        samples = int(imu.samples)
        propagated = int(imu.propagated)
        invalid = int(imu.invalid)
        last_status = int(imu.last_status)
        if last_status in (4, 5):
            failed.append(f"imu current status={last_status}")
        elif samples > 0 and propagated == 0:
            failed.append(f"imu 0/{samples} propagated")
        elif invalid > 0:
            noisy.append(f"imu {invalid} invalid total")
    if not supported_any:
        return _unavailable("sensors", "no_sensor_diagnostics", "nav-health")
    if failed:
        status, code = "failed", "sensor_not_accepting"
        detail = "; ".join(failed + noisy)
    elif noisy:
        status, code = "warning", "sensor_rejections"
        detail = "; ".join(noisy)
    else:
        status, code = "ok", "sensors_nominal"
        detail = "all supported sensors accepting"
    return NonNavigationSubsystemNodeHealth(
        subsystem="sensors",
        status=status,  # type: ignore[arg-type]
        reason_code=code,
        reason_text=detail,
        source="gnc_trace.nav.{gps,imu,baro,mag}",
        sample_time_s=None,
        causal_role="candidate_cause" if status in ("failed", "warning") else "not_isolated",
        linked_chart_id="nav-health",
    )


def _guidance_node(trace: Sequence[GncTraceSampleOut]) -> SubsystemNodeHealth:
    if not any(bool(s.guidance_fired) for s in trace):
        return _unavailable("guidance", "no_guidance", "guidance")
    rejections = int(trace[-1].guidance.los_filter_rejections)
    if rejections > 0:
        status, code = "warning", "los_rejections"
        detail = f"LOS-filter rejections={rejections}"
        chart = "los-rejections"
    else:
        status, code = "ok", "guidance_nominal"
        detail = "guidance active with no LOS-filter rejections"
        chart = "guidance"
    return NonNavigationSubsystemNodeHealth(
        subsystem="guidance",
        status=status,  # type: ignore[arg-type]
        reason_code=code,
        reason_text=detail,
        source="gnc_trace.guidance.los_filter_rejections",
        sample_time_s=None,
        causal_role="symptom" if status != "ok" else "not_isolated",
        linked_chart_id=chart,
    )


def _saturation_node(
    trace: Sequence[GncTraceSampleOut],
    *,
    subsystem: str,
    fired_pred,
    saturated_pred,
    source: str,
    chart: str,
    no_activity_code: str,
    event_time: Callable[[GncTraceSampleOut], Optional[float]],
) -> SubsystemNodeHealth:
    if not any(fired_pred(s) for s in trace):
        return _unavailable(subsystem, no_activity_code, chart)
    onset: Optional[float] = None
    onset_seen = False
    count = 0
    for s in trace:
        if saturated_pred(s):
            count += 1
            if not onset_seen:
                onset = event_time(s)
                onset_seen = True
    sustained = saturated_pred(trace[-1])
    total = len(trace)
    if count == 0:
        status, code = "ok", f"{subsystem}_nominal"
        detail = f"no saturation across {total} ticks"
    elif sustained:
        status, code = "degraded", f"{subsystem}_saturation_sustained"
        detail = f"saturated {count}/{total} ticks; still saturated at last tick"
    else:
        status, code = "warning", f"{subsystem}_saturation"
        detail = f"saturated {count}/{total} ticks"
    return NonNavigationSubsystemNodeHealth(
        subsystem=subsystem,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        reason_code=code,
        reason_text=detail,
        source=source,
        sample_time_s=None if status == "ok" else onset,
        causal_role="symptom" if status != "ok" else "not_isolated",
        linked_chart_id=chart,
    )


def _actuation_node(trace: Sequence[GncTraceSampleOut]) -> SubsystemNodeHealth:
    # Motor anomaly is a hard C++ fault verdict → failed, before saturation.
    for s in trace:
        if bool(s.actual.motor_anomaly):
            return NonNavigationSubsystemNodeHealth(
                subsystem="actuation",
                status="failed",
                reason_code="motor_anomaly",
                reason_text="propulsion/actuation anomaly flagged by the plant",
                source="gnc_trace.{t,actual.motor_anomaly}",
                sample_time_s=_plant_event_time(s),
                causal_role="candidate_cause",
                linked_chart_id="fins",
            )
    return _saturation_node(
        trace,
        subsystem="actuation",
        fired_pred=lambda s: bool(s.allocation_fired),
        saturated_pred=lambda s: bool(s.actual.any_saturated),
        source="gnc_trace.{t,actual.any_saturated}",
        chart="fins",
        no_activity_code="no_actuation",
        event_time=_plant_event_time,
    )


def _allocation_node(trace: Sequence[GncTraceSampleOut]) -> SubsystemNodeHealth:
    fired = [s for s in trace if bool(s.allocation_fired)]
    if not fired:
        return _unavailable("allocation", "no_allocation", "actuator-trace")

    # Fail closed across mixed/legacy execution paths.  A controller clipping
    # flag is not an allocator verdict, and a partially instrumented trace
    # cannot honestly clear the allocation layer.
    if any(not bool(getattr(s, "allocator_saturation_available", False)) for s in fired):
        return _unavailable(
            "allocation",
            "allocator_saturation_unavailable",
            "actuator-trace",
            reason_text=(
                "The active allocator did not publish an independent "
                "saturation verdict for every recorded allocation cycle."
            ),
            source="gnc_trace.allocator_saturation_available",
        )

    return _saturation_node(
        fired,
        subsystem="allocation",
        fired_pred=lambda _s: True,
        saturated_pred=lambda s: bool(s.allocator_saturated),
        source="gnc_trace.{gnc_input_time_s,allocator_saturated}",
        chart="actuator-trace",
        no_activity_code="no_allocation",
        event_time=_gnc_event_time,
    )


def _apply_navigation_dependency(
    trace: Sequence[GncTraceSampleOut],
    node: SubsystemNodeHealth,
    *,
    blocking_start: int,
    fired_predicate: Callable[[GncTraceSampleOut], bool],
    fired_source: str,
) -> SubsystemNodeHealth:
    """Replace historical branch health with its current causal state.

    The runner's navigation safety gate records every downstream ``*_fired``
    flag as false on a blocking row.  Therefore a branch that last ran before
    the current invalid-navigation interval is *inhibited*, not OK.  Conversely
    a fired flag inside that interval is a fail-loud execution-contract breach.
    """
    blocked_rows = trace[blocking_start:]
    unsafe = next((sample for sample in blocked_rows if fired_predicate(sample)), None)
    final_nav = trace[-1].nav
    failure_reason = int(final_nav.failure_reason)
    if unsafe is not None:
        unsafe_time = _gnc_event_time(unsafe)
        unsafe_when = (
            f"at GNC t={unsafe_time:.6g}s"
            if unsafe_time is not None
            else "at an invalid/unavailable GNC epoch"
        )
        return NonNavigationSubsystemNodeHealth(
            subsystem=node.subsystem,
            status="failed",
            reason_code=f"{node.subsystem}_executed_with_invalid_navigation",
            reason_text=(
                f"{node.subsystem} executed {unsafe_when} while "
                "navigation state_valid=false or health=failed; "
                f"navigation failure_reason={failure_reason}; prior branch "
                f"verdict={node.reason_code}"
            ),
            source=(
                "gnc_trace.{gnc_input_time_s,nav.health,nav.state_valid,"
                f"nav.failure_reason,{fired_source}}}"
            ),
            sample_time_s=unsafe_time,
            causal_role="symptom",
            linked_chart_id=node.linked_chart_id,
            navigation_state_valid=bool(final_nav.state_valid),
            navigation_failure_reason=failure_reason,
        )

    # A physical motor anomaly remains an independent hard failure. Preserve
    # that stronger verdict while still exposing the current upstream inhibit.
    if node.reason_code == "motor_anomaly":
        return node.model_copy(update={"inhibited_by": "navigation"})

    onset = _gnc_event_time(trace[blocking_start])
    onset_when = (
        f"at GNC t={onset:.6g}s"
        if onset is not None
        else "at an invalid/unavailable GNC epoch"
    )
    return NonNavigationSubsystemNodeHealth(
        subsystem=node.subsystem,
        status="inhibited",
        reason_code=f"{node.subsystem}_inhibited_by_navigation",
        reason_text=(
            f"navigation became blocking {onset_when} with "
            f"failure_reason={failure_reason}; {node.subsystem} did not execute "
            f"during the current blocking interval; historical branch "
            f"verdict={node.reason_code}"
        ),
        source=(
            "gnc_trace.{gnc_input_time_s,nav.health,nav.state_valid,"
            f"nav.failure_reason,{fired_source}}}"
        ),
        sample_time_s=onset,
        causal_role="symptom",
        linked_chart_id=node.linked_chart_id,
        inhibited_by="navigation",
        navigation_state_valid=bool(final_nav.state_valid),
        navigation_failure_reason=failure_reason,
    )


def derive_subsystem_health(
    gnc_trace: Optional[Sequence[GncTraceSampleOut]],
    actuator_realization: Optional[ActuatorRealizationIdentity] = None,
) -> SubsystemHealthReport:
    """Derive the six-node subsystem health chain from the closed-loop trace.

    Returns six ``unavailable`` nodes when there is no trace (open-loop run) —
    an honest gap, never a fabricated ``ok`` (Rule #36).
    """
    order = ("sensors", "navigation", "guidance", "control", "allocation", "actuation")
    charts = {
        "sensors": "nav-health",
        "navigation": "nav-health",
        "guidance": "guidance",
        "control": "control",
        "allocation": "actuator-trace",
        "actuation": "fins",
    }
    if not gnc_trace:
        return SubsystemHealthReport(
            source="no_closed_loop_trace",
            nodes=[_unavailable(name, "no_closed_loop_trace", charts[name]) for name in order],
        )
    sensors = _sensors_node(gnc_trace)
    navigation = _navigation_node(gnc_trace)
    guidance = _guidance_node(gnc_trace)
    control = _saturation_node(
        gnc_trace,
        subsystem="control",
        fired_pred=lambda s: bool(s.control_fired),
        saturated_pred=lambda s: bool(s.control.saturated),
        source="gnc_trace.{gnc_input_time_s,control.saturated}",
        chart="control",
        no_activity_code="no_control",
        event_time=_gnc_event_time,
    )
    allocation = _allocation_node(gnc_trace)
    actuation = _actuation_node(gnc_trace)

    if (
        actuator_realization is not None
        and actuator_realization.status in {"partially_realized", "unrealized"}
    ):
        missing = ", ".join(actuator_realization.unbacked_channels) or "unknown"
        allocation = NonNavigationSubsystemNodeHealth(
            subsystem="allocation",
            status="failed",
            reason_code="allocator_channel_not_plant_backed",
            reason_text=(
                f"allocator emitted/configured unbacked channel(s): {missing}; "
                f"{actuator_realization.reason or 'no plant consumer'}"
            ),
            source="run_snapshot.gnc_execution.actuator_realization",
            sample_time_s=None,
            causal_role="confirmed_cause",
            linked_chart_id="actuator-trace",
            inhibited_by=None,
            navigation_state_valid=None,
            navigation_failure_reason=None,
        )
        actuation = NonNavigationSubsystemNodeHealth(
            subsystem="actuation",
            status="unavailable",
            reason_code="actuator_plant_channel_unavailable",
            reason_text=f"no simulator plant consumer for channel(s): {missing}",
            source="run_snapshot.gnc_execution.actuator_realization",
            sample_time_s=None,
            causal_role="symptom",
            linked_chart_id="fins",
            inhibited_by=None,
            navigation_state_valid=None,
            navigation_failure_reason=None,
        )

    if _nav_blocks(gnc_trace[-1]):
        blocking_start = _current_run_start(gnc_trace, _nav_blocks)
        guidance = _apply_navigation_dependency(
            gnc_trace,
            guidance,
            blocking_start=blocking_start,
            fired_predicate=lambda sample: bool(sample.guidance_fired),
            fired_source="guidance_fired",
        )
        control = _apply_navigation_dependency(
            gnc_trace,
            control,
            blocking_start=blocking_start,
            fired_predicate=lambda sample: bool(sample.control_fired),
            fired_source="control_fired",
        )
        allocation = _apply_navigation_dependency(
            gnc_trace,
            allocation,
            blocking_start=blocking_start,
            fired_predicate=lambda sample: bool(sample.allocation_fired),
            fired_source="allocation_fired",
        )
        actuation = _apply_navigation_dependency(
            gnc_trace,
            actuation,
            blocking_start=blocking_start,
            fired_predicate=lambda sample: bool(sample.allocation_fired),
            fired_source="allocation_fired",
        )

    nodes = [sensors, navigation, guidance, control, allocation, actuation]
    return SubsystemHealthReport(source="derived_from_gnc_trace", nodes=nodes)
