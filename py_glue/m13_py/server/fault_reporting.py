"""Runtime-evidence report for operator-authored fault injection.

The report exposes the fault lifecycle instead of collapsing every stage into
``connected``: authored/armed, window entered, injector fired, consumer read,
internal state changed, and (only when proven) trajectory changed.  The legacy
``triggered`` field remains the native-consumer-effect summary.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Iterable, Sequence


_CONTAINER_ROOTS = (
    "actuator_faults", "engine_faults", "fcs_fault", "comms_fault",
    "power_fault", "environment_fault", "separation_fault",
)
_DIRECT_ROOTS = (
    "pogo_fault", "recontact_fault", "plume_impingement_fault",
    "tumble_fault",
)


def _children(model: Any) -> Iterable[tuple[str, Any]]:
    fields = getattr(type(model), "model_fields", {})
    for name in fields:
        value = getattr(model, name, None)
        if value is not None:
            yield name, value


def iter_armed_faults(req: Any) -> Iterable[tuple[str, Any]]:
    """Yield concrete fault blocks, never all-null holder models."""
    sensor_holder = getattr(getattr(req, "sensors", None), "faults", None)
    if sensor_holder is not None:
        for child_name, fault in _children(sensor_holder):
            yield f"sensors.faults.{child_name}", fault

    for root_name in _CONTAINER_ROOTS:
        holder = getattr(req, root_name, None)
        if holder is None:
            continue
        for child_name, fault in _children(holder):
            yield f"{root_name}.{child_name}", fault

    for root_name in _DIRECT_ROOTS:
        fault = getattr(req, root_name, None)
        if fault is not None:
            yield root_name, fault


def has_armed_faults(req: Any) -> bool:
    return next(iter(iter_armed_faults(req)), None) is not None


def _activation_time_s(model: Any) -> float:
    for name in (
        "t_start_s", "t_onset_s", "t_loss_s", "t_separation_s",
        "t_ignition_s", "t_trigger_s", "start_time_s",
    ):
        value = getattr(model, name, None)
        if value is not None:
            return float(value)
    return 0.0


def _entry(
    path: str,
    start_s: float,
    *,
    triggered: bool,
    effect_status: str,
    reason: str,
    window_entered: bool | None = None,
    fired: bool | None = None,
    consumed: bool | None = None,
    state_changed: bool | None = None,
    trajectory_changed: bool | None = None,
    trajectory_change_basis: str = "not_evaluated",
) -> dict[str, Any]:
    if window_entered is None:
        window_entered = effect_status != "not_triggered"
    if fired is None:
        fired = triggered
    if consumed is None:
        consumed = effect_status == "connected"
    if state_changed is None:
        state_changed = triggered
    return {
        "path": path,
        "armed": True,
        "triggered": bool(triggered),
        "window_entered": bool(window_entered),
        "fired": bool(fired),
        "consumed": bool(consumed),
        "state_changed": bool(state_changed),
        "trajectory_changed": trajectory_changed,
        "trajectory_change_basis": trajectory_change_basis,
        "activation_time_s": float(start_s),
        "effect_status": effect_status,
        "reason": reason,
    }


def _fault_window_end_s(fault: Any) -> float:
    for name in ("t_end_s", "end_time_s"):
        value = getattr(fault, name, None)
        if value is not None and float(value) > 0.0:
            return float(value)
    return math.inf


def _engine_fault_evidence(
    path: str,
    req: Any,
    fault: Any,
    history: Sequence[Any],
    final_time_s: float,
) -> dict[str, Any]:
    """Report whether an engine fault reached *live* propulsion.

    Engine managers may install an override after a flameout, but
    PropulsionModel returns motor_off before evaluating it.  That is a fired
    command with changed manager state, not a consumed physical disturbance.
    """
    start_s = _activation_time_s(fault)
    if final_time_s < start_s:
        return _entry(
            path, start_s, triggered=False, effect_status="not_triggered",
            reason=f"activation time {start_s:g}s was not reached",
            window_entered=False, fired=False, consumed=False,
            state_changed=False,
        )

    end_s = _fault_window_end_s(fault)
    live_samples = [
        sample for sample in history
        if start_s <= float(_history_value(sample, "t", 0.0)) <= end_s
        and bool(_history_value(sample, "motor_on", False))
    ]
    identity = path == "engine_faults.thrust_scale" and float(
        getattr(fault, "scale", 1.0)
    ) == 1.0
    if identity:
        return _entry(
            path, start_s, triggered=False, effect_status="no_effect",
            reason="thrust scale is 1.0, the exact propulsion identity",
            window_entered=True, fired=True, consumed=bool(live_samples),
            state_changed=False, trajectory_changed=False,
            trajectory_change_basis="identity_proven",
        )
    if live_samples:
        first_live_s = float(_history_value(live_samples[0], "t", start_s))
        return _entry(
            path, start_s, triggered=True, effect_status="connected",
            reason=(
                f"fault reached live propulsion at {first_live_s:g}s; "
                f"{len(live_samples)} motor-on history sample(s) overlap its window"
            ),
            window_entered=True, fired=True, consumed=True,
            state_changed=True,
        )

    flameout = getattr(getattr(req, "engine_faults", None), "flameout", None)
    flameout_s = _activation_time_s(flameout) if flameout is not None else math.inf
    status = "suppressed" if flameout_s <= start_s else "no_effect"
    why = (
        f"suppressed by flameout at {flameout_s:g}s; no motor-on sample "
        "overlapped this later fault"
        if status == "suppressed"
        else "the authored window occurred with propulsion already off"
    )
    return _entry(
        path, start_s, triggered=False, effect_status=status, reason=why,
        window_entered=True, fired=True, consumed=False, state_changed=True,
        trajectory_changed=False, trajectory_change_basis="identity_proven",
    )


def _history_value(sample: Any, name: str, default: Any = None) -> Any:
    return getattr(sample, name, default)


def _flameout_evidence(
    path: str,
    fault: Any,
    history: Sequence[Any],
    propulsion_burn_time_s: float | None,
) -> dict[str, Any]:
    start_s = _activation_time_s(fault)
    if (
        propulsion_burn_time_s is not None
        and math.isfinite(propulsion_burn_time_s)
        and start_s >= propulsion_burn_time_s
    ):
        return _entry(
            path, start_s, triggered=False, effect_status="no_effect",
            reason=(
                f"flameout command occurred after natural burn end "
                f"({start_s:g}s >= {propulsion_burn_time_s:g}s); propulsion "
                "was already off"
            ),
            window_entered=True, fired=True, consumed=False,
            state_changed=False, trajectory_changed=False,
            trajectory_change_basis="identity_proven",
        )

    on_times = [
        float(_history_value(s, "t", 0.0))
        for s in history
        if bool(_history_value(s, "motor_on", False))
    ]
    if not on_times:
        return _entry(
            path, start_s, triggered=False, effect_status="no_effect",
            reason="propulsion was never observed on; flameout changed no live engine state",
            fired=True, consumed=False, state_changed=False,
            trajectory_changed=False, trajectory_change_basis="identity_proven",
        )
    last_on_s = max(on_times)
    times = sorted(float(_history_value(s, "t", 0.0)) for s in history)
    cadence_s = min(
        (b - a for a, b in zip(times, times[1:]) if b > a),
        default=0.05,
    )
    if last_on_s + max(2.0 * cadence_s, 0.02) < start_s:
        return _entry(
            path, start_s, triggered=False, effect_status="no_effect",
            reason=(
                f"engine-off evidence predates the command: last motor_on at "
                f"{last_on_s:g}s, requested flameout at {start_s:g}s"
            ),
            fired=True, consumed=False, state_changed=False,
            trajectory_changed=False, trajectory_change_basis="identity_proven",
        )
    return _entry(
        path, start_s, triggered=True, effect_status="connected",
        reason=(
            f"live propulsion was observed through {last_on_s:g}s immediately "
            "before the flameout command, then motor_on cleared"
        ),
        fired=True, consumed=True, state_changed=True,
    )


@dataclass(frozen=True)
class _EvidenceContext:
    path: str
    req: Any
    fault: Any
    sim: Any
    runner: Any
    history: Sequence[Any]
    final_time_s: float
    propulsion_burn_time_s: float | None

    @property
    def start_s(self) -> float:
        return _activation_time_s(self.fault)


def _flameout_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    return _flameout_evidence(
        ctx.path,
        ctx.fault,
        ctx.history,
        ctx.propulsion_burn_time_s,
    )


def _engine_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    return _engine_fault_evidence(
        ctx.path,
        ctx.req,
        ctx.fault,
        ctx.history,
        ctx.final_time_s,
    )


def _wcet_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    runner = ctx.runner
    affected = int(getattr(runner, "wcet_affected_ticks", 0)) if runner else 0
    skipped = int(getattr(runner, "wcet_skip_ticks", 0)) if runner else 0
    time_offset_s = (
        float(getattr(runner, "wcet_nav_time_offset_s", 0.0)) if runner else 0.0
    )
    if affected > 0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"runner consumed {affected} perturbed tick(s); navigation "
                f"time offset={time_offset_s:g}s; neutralized skip ticks={skipped}"
            ),
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "not_triggered" if ctx.final_time_s < ctx.start_s else "no_effect"
        ),
        reason=(
            "no perturbed tick reached the closed-loop runner"
            if ctx.final_time_s >= ctx.start_s
            else f"activation time {ctx.start_s:g}s was not reached"
        ),
        window_entered=ctx.final_time_s >= ctx.start_s, fired=False,
        consumed=False, state_changed=False,
    )


def _imu_bias_walk_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    runner = ctx.runner
    windows = int(getattr(runner, "imu_bias_walk_window_samples", 0)) if runner else 0
    changed = int(getattr(runner, "imu_bias_walk_changed_samples", 0)) if runner else 0
    max_offset = (
        float(getattr(runner, "imu_bias_walk_max_abs_offset", 0.0))
        if runner else 0.0
    )
    if changed > 0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"IMU consumer changed {changed}/{windows} active sample(s); "
                f"maximum injected absolute bias={max_offset:g} SI"
            ),
        )
    status = (
        "not_triggered"
        if windows == 0 and ctx.final_time_s < ctx.start_s
        else "no_effect"
    )
    return _entry(
        ctx.path, ctx.start_s, triggered=False, effect_status=status,
        reason=(
            f"bias window samples={windows}, changed samples=0; no IMU "
            "measurement mutation reached navigation"
        ),
        window_entered=windows > 0, fired=windows > 0,
        consumed=windows > 0, state_changed=False,
    )


def _imu_saturate_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    runner = ctx.runner
    windows = int(getattr(runner, "imu_saturate_window_samples", 0)) if runner else 0
    clipped = int(getattr(runner, "imu_saturate_clipped_samples", 0)) if runner else 0
    components = (
        int(getattr(runner, "imu_saturate_clipped_components", 0))
        if runner else 0
    )
    max_delta = (
        float(getattr(runner, "imu_saturate_max_clip_delta", 0.0))
        if runner else 0.0
    )
    if clipped > 0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"actual rail clipping on {clipped}/{windows} active sample(s), "
                f"{components} component event(s), max clip delta={max_delta:g} SI"
            ),
        )
    status = (
        "not_triggered"
        if windows == 0 and ctx.final_time_s < ctx.start_s
        else "no_effect"
    )
    return _entry(
        ctx.path, ctx.start_s, triggered=False, effect_status=status,
        reason=(
            f"saturation window samples={windows}, clipped samples=0; "
            "the window opened but no configured rail was crossed"
        ),
        window_entered=windows > 0, fired=windows > 0,
        consumed=windows > 0, state_changed=False,
    )


def _gps_dropout_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    runner = ctx.runner
    windows = int(getattr(runner, "gps_dropout_window_ticks", 0)) if runner else 0
    changed = int(getattr(runner, "gps_dropout_changed_ticks", 0)) if runner else 0
    consumed_updates = (
        int(getattr(runner, "gps_dropout_consumed_nav_updates", 0))
        if runner else 0
    )
    if consumed_updates > 0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"GPS publication was suppressed on {changed}/{windows} "
                f"active tick(s); navigation consumed {consumed_updates} "
                "dropout-gated update(s)"
            ),
            window_entered=True, fired=True, consumed=True,
            state_changed=True,
        )
    if windows > 0:
        status = "overridden" if changed == 0 else "no_effect"
        reason = (
            "GPS was already disabled by the active phase mask on every "
            "dropout tick"
            if changed == 0
            else "the dropout changed GPS availability, but no GPS-aiding "
            "navigation update consumed it"
        )
        return _entry(
            ctx.path, ctx.start_s, triggered=False, effect_status=status,
            reason=reason, window_entered=True, fired=True,
            consumed=False, state_changed=changed > 0,
            trajectory_changed=False,
            trajectory_change_basis="identity_proven",
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "not_triggered" if ctx.final_time_s < ctx.start_s else "unknown"
        ),
        reason=(
            f"activation time {ctx.start_s:g}s was not reached"
            if ctx.final_time_s < ctx.start_s
            else "dropout window was reached but the runner exported no active tick"
        ),
        window_entered=False, fired=False, consumed=False,
        state_changed=False,
    )


def _wind_gust_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    manager = getattr(ctx.sim, "environment_fault_manager", None)
    applications = (
        int(getattr(manager, "wind_gust_application_count", 0))
        if manager is not None else 0
    )
    gust = (
        float(getattr(ctx.fault, "gust_north_mps", 0.0)),
        float(getattr(ctx.fault, "gust_east_mps", 0.0)),
        float(getattr(ctx.fault, "gust_down_mps", 0.0)),
    )
    identity = all(component == 0.0 for component in gust)
    if applications > 0 and not identity:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                "Simulator aerodynamic relative-wind consumer applied "
                f"gust NED={gust} on {applications} consumer call(s)"
            ),
            window_entered=True, fired=True, consumed=True,
            state_changed=True,
        )
    if applications > 0 and identity:
        return _entry(
            ctx.path, ctx.start_s, triggered=False, effect_status="no_effect",
            reason=(
                f"relative-wind consumer was reached {applications} time(s), "
                "but the authored gust vector is exactly zero"
            ),
            window_entered=True, fired=True, consumed=True,
            state_changed=False, trajectory_changed=False,
            trajectory_change_basis="identity_proven",
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "not_triggered" if ctx.final_time_s < ctx.start_s else "unknown"
        ),
        reason=(
            f"activation time {ctx.start_s:g}s was not reached"
            if ctx.final_time_s < ctx.start_s
            else "wind window was reached but no aerodynamic relative-wind "
            "consumer application was exported"
        ),
        window_entered=False, fired=False, consumed=False,
        state_changed=False,
    )


def _pogo_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    model = getattr(ctx.sim, "pogo_model", None)
    active = bool(model is not None and model.is_active())
    amplitude = float(getattr(ctx.fault, "amplitude_fraction", 0.0))
    if active and amplitude > 0.0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                "native PogoModel crossed onset and its non-identity thrust "
                "multiplier was consumed"
            ),
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "no_effect" if ctx.final_time_s >= ctx.start_s else "not_triggered"
        ),
        reason=(
            "Pogo amplitude is zero (identity multiplier)"
            if amplitude == 0.0
            else f"native PogoModel did not activate before final time "
            f"{ctx.final_time_s:g}s"
        ),
    )


def _recontact_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    tracker = getattr(ctx.sim, "recontact_tracker", None)
    initialized = bool(tracker is not None and tracker.initialized)
    if initialized:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"SeparatedBodyDynamics initialized; native CPA="
                f"{float(tracker.cpa_distance_m):g}m"
            ),
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "not_triggered" if ctx.final_time_s < ctx.start_s else "no_effect"
        ),
        reason="separated-body tracker never initialized",
    )


def _plume_runtime_evidence(ctx: _EvidenceContext) -> dict[str, Any]:
    model = getattr(ctx.sim, "plume_impingement_model", None)
    heat = (
        float(getattr(model, "cumulative_heat_load_J_m2", 0.0))
        if model else 0.0
    )
    pressure = (
        float(getattr(model, "current_dynamic_pressure_Pa", 0.0))
        if model else 0.0
    )
    if heat > 0.0 or pressure > 0.0:
        return _entry(
            ctx.path, ctx.start_s, triggered=True, effect_status="connected",
            reason=(
                f"native plume load reached the separated body: cumulative "
                f"heat={heat:g}J/m², current pressure={pressure:g}Pa"
            ),
        )
    return _entry(
        ctx.path, ctx.start_s, triggered=False,
        effect_status=(
            "not_triggered" if ctx.final_time_s < ctx.start_s else "no_effect"
        ),
        reason="plume produced no thermal or pressure load on the separated body",
    )


_RUNTIME_EVIDENCE_HANDLERS = {
    "engine_faults.flameout": _flameout_runtime_evidence,
    "engine_faults.combustion_instability": _engine_runtime_evidence,
    "engine_faults.thrust_scale": _engine_runtime_evidence,
    "engine_faults.thrust_asymmetry": _engine_runtime_evidence,
    "engine_faults.nozzle_burn_through": _engine_runtime_evidence,
    "fcs_fault.wcet_violation": _wcet_runtime_evidence,
    "sensors.faults.imu_bias_walk": _imu_bias_walk_runtime_evidence,
    "sensors.faults.imu_saturate": _imu_saturate_runtime_evidence,
    "sensors.faults.gps_dropout": _gps_dropout_runtime_evidence,
    "environment_fault.wind_gust": _wind_gust_runtime_evidence,
    "pogo_fault": _pogo_runtime_evidence,
    "recontact_fault": _recontact_runtime_evidence,
    "plume_impingement_fault": _plume_runtime_evidence,
}


def _runtime_evidence(
    path: str,
    req: Any,
    fault: Any,
    *,
    sim: Any,
    runner: Any,
    history: Sequence[Any],
    final_time_s: float,
    propulsion_burn_time_s: float | None,
) -> dict[str, Any]:
    ctx = _EvidenceContext(
        path=path,
        req=req,
        fault=fault,
        sim=sim,
        runner=runner,
        history=history,
        final_time_s=final_time_s,
        propulsion_burn_time_s=propulsion_burn_time_s,
    )
    handler = _RUNTIME_EVIDENCE_HANDLERS.get(path)
    if handler is not None:
        return handler(ctx)

    # Conservative fallback. Until a manager exports consumer evidence, do
    # not turn a clock comparison into a fictional trigger/connection claim.
    window_reached = final_time_s >= ctx.start_s
    return _entry(
        path, ctx.start_s, triggered=False,
        effect_status="unknown" if window_reached else "not_triggered",
        reason=(
            "activation window was reached, but this fault has no exported "
            "consumer-effect evidence; trigger is intentionally unclaimed"
            if window_reached
            else f"activation time {ctx.start_s:g}s was not reached"
        ),
    )


def build_fault_injection_report(
    req: Any,
    *,
    sim: Any,
    runner: Any,
    history: Sequence[Any],
    propulsion_burn_time_s: float | None = None,
) -> dict[str, Any]:
    final_time_s = float(sim.time)
    entries = [
        _runtime_evidence(
            path, req, fault,
            sim=sim,
            runner=runner,
            history=history,
            final_time_s=final_time_s,
            propulsion_burn_time_s=propulsion_burn_time_s,
        )
        for path, fault in iter_armed_faults(req)
    ]
    return {
        "armed_count": len(entries),
        "triggered_count": sum(bool(e["triggered"]) for e in entries),
        "connected_count": sum(e["effect_status"] == "connected" for e in entries),
        "no_effect_count": sum(e["effect_status"] == "no_effect" for e in entries),
        "unknown_count": sum(e["effect_status"] == "unknown" for e in entries),
        "suppressed_count": sum(e["effect_status"] == "suppressed" for e in entries),
        "overridden_count": sum(e["effect_status"] == "overridden" for e in entries),
        "entries": entries,
    }
