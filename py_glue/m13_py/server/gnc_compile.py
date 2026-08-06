"""Phase 12.6 J-12.6.4 (Track A) — GNC config → run plan adapter.

Translates a fully-validated :class:`GncConfig` into:

  1. A standard :class:`RunRequest` (rocket physics + initial conditions
     + wind) the existing ``/api/runs`` endpoint can consume verbatim.
  2. A :class:`GncRunPlan` audit artefact describing the same GNC stack.

The returned ``RunRequest`` is the executable authority.  Every runnable
backend, ordered guidance segment, tuning block, sensor selection, and chain
stage is projected onto that request; the plan is an audit summary, never a
parallel configuration that the simulator ignores.

Why a separate artefact instead of stuffing GNC fields onto
``RunRequest``?

  * ``RunRequest`` is the contract for the existing ``/api/runs``
    endpoint and a stable touchpoint for many tests; we don't want to
    force-grow it with fields the simulator ignores today.
  * The ``GncRunPlan`` is a self-describing record meant to be
    persisted alongside a sim run (audit / approvals / batch-runs).
    When Track B lands, the C++ side will read GncRunPlan, not the
    raw GncConfig — so the adapter is the single source of truth.

@req SR-GNC-005  GNC config compiles to a runnable plan
@req SR-GNC-006  Compile gaps surface as explicit warnings
@req SR-NAV-CHAIN-002  GncRunPlan surfaces the chain composer + audit warning
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from .gnc_config import GncConfig, GncStageTransitionCommand, GuidanceConfig
from .gnc_factories import (
    RUNNABLE_ALLOCATION_BACKENDS,
    RUNNABLE_CONTROL_BACKENDS,
    RUNNABLE_GUIDANCE_BACKENDS,
    RUNNABLE_NAVIGATION_BACKENDS,
)
from .release_event import (
    LAUNCHER_ARCHETYPES,
    ReleaseEvent,
    derive_expected_release_event,
)
from .schemas import (
    AllocationParams,
    ControlParams,
    GuidanceParams,
    GuidancePhaseSpec,
    NavigationParams,
    RunRequest,
    TargetPose,
)

# Re-exported so Tier-B controller compile callers can import the
# release-event helper from a single module per the J-GLB bridge plan
# (PLANS/LAUNCHER_AND_SYSTEM_GAPS/04_GNC_LAUNCHER_BRIDGE.md §Phase-1).
# The actual derivation lives in `release_event.py` (SSOT, Rule #23).
_derive_expected_release_event = derive_expected_release_event
__all__ = [
    "LAUNCHER_ARCHETYPES",
    "ReleaseEvent",
    "derive_expected_release_event",
    # downstream names retained
    "GncRunPlan",
    "CompiledRunRequest",
    "compile_to_run",
]


# ---------------------------------------------------------------------------
# Output schemas — the compile artefact
# ---------------------------------------------------------------------------


class GncRunPlan(BaseModel):
    """Self-describing record of how a sim run should exercise the GNC stack.

    Every field is **always populated** for a fully-validated GncConfig
    (the adapter resolves defaults rather than emitting nulls). The
    snake_case keys are deliberate — this is the *server-side* artefact,
    not a UI mirror.
    """

    model_config = ConfigDict(extra="forbid")

    navigation_backend: str
    navigation_q_size: int
    navigation_r_size: int
    # J-R3.5.5 — Estimator-chain composer: present when backend == 'chain'.
    # The list mirrors NavigationChainConfig.stages with the boolean
    # `enabled` flag already collapsed into the kept entries, so the
    # audit trail records exactly what the wizard committed.
    navigation_chain_stages: List[str] = Field(default_factory=list)
    navigation_chain_policy: Optional[str] = None
    navigation_chain_wcet_us: Optional[float] = None

    # Per-phase guidance, flattened for easy YAML / log emission.
    guidance_boost: str
    guidance_coast: str
    guidance_terminal: str
    guidance_pn_gain: float

    # M2 fix — full guidance program law ids (preserves ALL segments,
    # not just the lossy 3-bucket projection). None when legacy per_phase
    # is used (the 3 fields above are already lossless for that model).
    guidance_program_laws: Optional[List[str]] = None

    control_backend: str
    control_kp: float
    control_ki: float
    control_kd: float

    allocation_backend: str
    allocation_mixer: Optional[str] = None

    # Per-phase active sensor counts (cheap summary; the full matrix is
    # in the GncConfig itself, persisted alongside).
    sensors_active_boost: int
    sensors_active_coast: int
    sensors_active_terminal: int
    # Logical separation/next-ignition requests. Hardware binding is a
    # separate post-GNC artefact; this plan preserves design authority only.
    discrete_commands: List[GncStageTransitionCommand] = Field(default_factory=list)
    # J-D2.TUNING-DELETE — the six `tuning_*` plan fields were removed with
    # `TuningConfig`: they were "persisted for traceability; not consumed by
    # the engine" and never reached the simulator (compile_to_run drops them).


class CompiledRunRequest(BaseModel):
    """Bundle returned by ``/api/gnc-config/compile-to-run``.

    The UI's Page 3.6 (and any future ``/api/runs/with-gnc`` consumer)
    reads ``run_request`` to drive the simulator and ``gnc_plan`` for
    the audit trail. ``warnings`` lists every GNC choice that the
    current engine cannot honour (e.g. "EKF-22 not yet exposed; will
    fall back to truth nav") so the UI can show them inline rather
    than letting the user wonder why the slider didn't move the KPI.
    """

    run_request: RunRequest
    gnc_plan: GncRunPlan
    warnings: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


# Compile capability view derived from the run-dispatch SSOTs.  This used to
# be a second hand-maintained table and repeatedly drifted: chain, glide,
# cruise, boost-alt-hold, pn-biased and Lambert's explicit planning alias all
# executed while this adapter warned that they would be discarded.
# @req SR-CTL-TB-006
_ENGINE_CAPABILITIES: Dict[str, Dict[str, bool]] = {
    "navigation": {name: True for name in RUNNABLE_NAVIGATION_BACKENDS},
    "guidance": {
        **{name: True for name in RUNNABLE_GUIDANCE_BACKENDS},
        "lambert": True,  # explicit planning-id → passthrough runtime alias
    },
    "control": {name: True for name in RUNNABLE_CONTROL_BACKENDS},
    "allocation": {name: True for name in RUNNABLE_ALLOCATION_BACKENDS},
}


def _count_active_sensors(per_phase: Dict[str, Dict[str, bool]], phase: str) -> int:
    return sum(1 for v in per_phase.get(phase, {}).values() if v)


def _guidance_phase_laws(g: GuidanceConfig) -> Tuple[str, str, str]:
    """Project guidance to the flat (boost, coast, terminal) law-id triple.

    Accepts EITHER the program model (new — ``GuidanceConfig.program`` list) OR
    the legacy dense ``per_phase`` map. The program projection follows the
    shared program→3-bucket wire contract (Rule #14): the first segment's
    law → boost, the last → terminal, the middle segment (only when there are
    ≥3 segments) → coast. Buckets with no mapped segment fall back to
    ``"passthrough"`` — the no-active-guidance encoding the ``_diff_warnings``
    no-control check (``!= "passthrough"``) already expects, so an empty bucket
    reads as "no steering in that phase" rather than crashing.

    Founding fault F-BE-1: ``GuidanceConfig.per_phase`` was made Optional when
    the persist-wire migrated to the program model, but this adapter still
    subscripted ``g.per_phase["boost"]`` directly → ``TypeError`` → HTTP 500 on
    compile-to-sim for every program-model draft. This helper closes that path.
    """
    if g.per_phase is not None:
        return (
            g.per_phase["boost"],
            g.per_phase["coast"],
            g.per_phase["terminal"],
        )
    segs = g.program or []
    if not segs:
        return ("passthrough", "passthrough", "passthrough")
    if len(segs) == 1:
        return ("passthrough", "passthrough", segs[0].law_id)
    boost = segs[0].law_id
    terminal = segs[-1].law_id
    coast = segs[1].law_id if len(segs) >= 3 else "passthrough"
    return (boost, coast, terminal)


def _build_plan(cfg: GncConfig) -> GncRunPlan:
    """Project a fully-validated GncConfig down to the run plan.

    Caller must have already established ``cfg.is_ready()`` — we
    dereference every required section and let the resulting
    ``AttributeError`` surface as a 500 if that contract is broken.
    """
    assert cfg.navigation is not None
    assert cfg.guidance is not None
    assert cfg.control is not None
    assert cfg.allocation is not None
    assert cfg.sensors is not None
    assert cfg.discrete_commands is not None
    assert cfg.discrete_commands is not None

    nav = cfg.navigation
    g = cfg.guidance
    c = cfg.control
    a = cfg.allocation
    s = cfg.sensors

    guidance_boost, guidance_coast, guidance_terminal = _guidance_phase_laws(g)

    # J-D2.TUNING-DELETE — `cfg.tuning` (TuningConfig) removed; no tuning_* to
    # project into the run plan.

    chain_stages: List[str] = []
    chain_policy: Optional[str] = None
    chain_wcet: Optional[float] = None
    if nav.chain is not None:
        chain_stages = [
            stage.backend for stage in nav.chain.stages if stage.enabled
        ]
        chain_policy = nav.chain.policy
        chain_wcet = nav.chain.wcet_budget_us

    # M2 fix — preserve the FULL program law-id sequence so the compile
    # artifact never silently drops mid-segments.  None for legacy per_phase
    # (the 3-bucket fields are already lossless for that model).
    program_segs = g.program or []
    full_program_laws: Optional[List[str]] = (
        [seg.law_id for seg in program_segs] if program_segs else None
    )

    return GncRunPlan(
        navigation_backend=nav.backend,
        navigation_q_size=len(nav.q),
        navigation_r_size=len(nav.r),
        navigation_chain_stages=chain_stages,
        navigation_chain_policy=chain_policy,
        navigation_chain_wcet_us=chain_wcet,
        guidance_boost=guidance_boost,
        guidance_coast=guidance_coast,
        guidance_terminal=guidance_terminal,
        guidance_pn_gain=g.pn_gain,
        guidance_program_laws=full_program_laws,
        control_backend=c.backend,
        control_kp=c.gains.kp,
        control_ki=c.gains.ki,
        control_kd=c.gains.kd,
        allocation_backend=a.backend,
        allocation_mixer=a.mixer,
        sensors_active_boost=_count_active_sensors(s.per_phase, "boost"),
        sensors_active_coast=_count_active_sensors(s.per_phase, "coast"),
        sensors_active_terminal=_count_active_sensors(s.per_phase, "terminal"),
        discrete_commands=list(cfg.discrete_commands.transitions),
    )


def _diff_warnings(plan: GncRunPlan) -> List[str]:
    """Surface every GNC choice the current engine cannot honour.

    These are honest gaps, not failures — the run will execute, but
    with the engine's hard-coded GNC stack rather than the user's
    choices. Track B closes them.
    """
    out: List[str] = []
    if not _ENGINE_CAPABILITIES["navigation"].get(plan.navigation_backend, False):
        out.append(
            f"Navigation backend '{plan.navigation_backend}' not yet wired "
            f"into /api/runs; the simulator will use truth-state navigation."
        )
    # M2 fix — check ALL guidance laws from the full program (not just
    # the lossy 3-bucket projection). Falls back to the 3-bucket set
    # for legacy per_phase configs.
    if plan.guidance_program_laws is not None:
        all_guidance_laws = plan.guidance_program_laws
    else:
        all_guidance_laws = [
            plan.guidance_boost,
            plan.guidance_coast,
            plan.guidance_terminal,
        ]
    unsupported_laws = [
        law for law in all_guidance_laws
        if law != "passthrough"
        and not _ENGINE_CAPABILITIES["guidance"].get(law, False)
    ]
    if unsupported_laws:
        unique = sorted(set(unsupported_laws))
        out.append(
            f"Guidance law(s) {unique} not wired into /api/runs; "
            "the simulator will use passthrough (ballistic) for those "
            "segments. The full program is preserved in gnc_plan for "
            "the audit trail."
        )

    control_unsupported = not _ENGINE_CAPABILITIES["control"].get(
        plan.control_backend, False,
    )
    allocation_unsupported = not _ENGINE_CAPABILITIES["allocation"].get(
        plan.allocation_backend, False,
    )
    if control_unsupported or allocation_unsupported:
        out.append(
            "Selected control/allocation backend is not runnable by "
            "/api/runs; compilation preserves it in gnc_plan but the "
            "returned request must not be executed until the gap is closed."
        )
    return out


def _guidance_program(cfg: GuidanceConfig) -> List[GuidancePhaseSpec]:
    """Project the sole persist-side sequencing model onto the run wire."""

    if cfg.program:
        return [
            GuidancePhaseSpec.model_validate(
                segment.model_dump(mode="python", by_alias=False)
            )
            for segment in cfg.program
        ]
    assert cfg.per_phase is not None
    return [
        GuidancePhaseSpec(
            law_id=cfg.per_phase["boost"],
            guard="burnout",
        ),
        GuidancePhaseSpec(
            law_id=cfg.per_phase["coast"],
            guard="flight_phase_reached",
            guard_value=11,
        ),
        GuidancePhaseSpec(
            law_id=cfg.per_phase["terminal"],
            guard="manual",
        ),
    ]


def _guidance_params(cfg: GuidanceConfig) -> GuidanceParams:
    source = cfg.model_dump(mode="python", by_alias=False, exclude_none=True)
    values = {
        name: source[name]
        for name in GuidanceParams.model_fields
        if name in source
    }
    if cfg.pitch_schedule:
        values["pitch_program_schedule_s"] = [p.time_s for p in cfg.pitch_schedule]
        values["pitch_program_schedule_deg"] = [p.pitch_deg for p in cfg.pitch_schedule]
        bearings = [p.bearing_deg for p in cfg.pitch_schedule]
        if all(value is not None for value in bearings):
            values["pitch_program_bearing_schedule_deg"] = bearings
    return GuidanceParams.model_validate(values)


def _control_params(cfg: GncConfig) -> ControlParams:
    assert cfg.control is not None
    values = dict(cfg.control.params or {})
    unknown = sorted(set(values) - set(ControlParams.model_fields))
    if unknown:
        raise ValueError(
            "control.params contains unsupported runtime fields: "
            + ", ".join(unknown)
        )
    values.update({
        "pid_kp": cfg.control.gains.kp,
        "pid_ki": cfg.control.gains.ki,
        "pid_kd": cfg.control.gains.kd,
    })
    for block_name in (
        "per_axis_gains",
        "attitude_loop",
        "rate_loop",
        "alpha_auth",
        "alt_hold",
    ):
        block = getattr(cfg.control, block_name)
        if block is None:
            continue
        values.update(block.model_dump(mode="python", exclude_none=True))
    if cfg.control.control_start_delay_s is not None:
        values["control_start_delay_s"] = cfg.control.control_start_delay_s
    if cfg.control.three_loop is not None:
        for source_name, target_name in (
            ("k_a", "three_loop_k_a"),
            ("k_q", "three_loop_k_q"),
            ("k_d", "three_loop_k_d"),
            ("k_roll", "three_loop_k_roll"),
            ("moment_max", "three_loop_moment_max"),
        ):
            value = getattr(cfg.control.three_loop, source_name)
            if value is not None:
                values[target_name] = value
    return ControlParams.model_validate(values)


def compile_to_run(
    cfg: GncConfig,
    *,
    rocket_preset: str = "single_stage_tactical",
    duration_s: float = 30.0,
    dt: float = 0.01,
    history_min_dt: float = 0.05,
    launch_pitch_deg: float = 90.0,
    launch_heading_deg: float = 0.0,
    initial_speed_m_s: float = 0.0,
    wind_ned: Optional[List[float]] = None,
    stop_on_ground_impact: bool = True,
    target_pose: Optional[TargetPose] = None,
) -> CompiledRunRequest:
    """Compile a GncConfig into a runnable :class:`RunRequest` + plan.

    Raises
    ------
    ValueError
        If the supplied config is not :meth:`GncConfig.is_ready`. The
        adapter refuses partial drafts so a half-configured Stage 3
        wizard cannot launch a sim run silently.
    """
    if not cfg.is_ready():
        raise ValueError(
            f"GncConfig is not release-ready; missing sections: "
            f"{cfg.readiness_gaps()}"
        )

    plan = _build_plan(cfg)
    warnings = _diff_warnings(plan)

    assert cfg.navigation is not None
    assert cfg.guidance is not None
    assert cfg.control is not None
    assert cfg.allocation is not None
    assert cfg.sensors is not None
    navigation_params = None
    if cfg.navigation.backend == "chain":
        assert cfg.navigation.chain is not None
        navigation_params = NavigationParams(
            chain={
                "stages": [
                    stage.model_dump(mode="python", by_alias=False)
                    for stage in cfg.navigation.chain.stages
                ]
            }
        )
    else:
        navigation_values = {
            name: value
            for name in NavigationParams.model_fields
            if (value := getattr(cfg.navigation, name, None)) is not None
        }
        if navigation_values:
            navigation_params = NavigationParams.model_validate(navigation_values)
    allocation_values = {
        name: value
        for name in AllocationParams.model_fields
        if (value := getattr(cfg.allocation, name, None)) is not None
    }

    run_request = RunRequest(
        preset=rocket_preset,
        dt=dt,
        duration=duration_s,
        # The compile endpoint accepts a launch-frame NED target but no
        # geodetic launch origin. Pin the executable wire to flat-NED instead
        # of serialising RunRequest's new-authoring ECEF default: once emitted
        # as explicit JSON, ECEF correctly requires lat/lon and the compiled
        # request would 422 when posted verbatim to /api/runs.
        integration_frame="flat_ned",
        history_min_dt=history_min_dt,
        stop_on_ground_impact=stop_on_ground_impact,
        wind_ned=wind_ned,
        launch_pitch_deg=launch_pitch_deg,
        launch_heading_deg=launch_heading_deg,
        initial_speed_m_s=initial_speed_m_s,
        target_pose=target_pose,
        navigation_backend=cfg.navigation.backend,
        navigation_params=navigation_params,
        guidance_program=_guidance_program(cfg.guidance),
        guidance_params=_guidance_params(cfg.guidance),
        control_backend=cfg.control.backend,
        control_params=_control_params(cfg),
        gain_schedule_enabled=cfg.control.gain_schedule_enabled,
        allocation_backend=cfg.allocation.backend,
        allocation_params=(
            AllocationParams.model_validate(allocation_values)
            if allocation_values
            else None
        ),
        sensors=cfg.sensors,
        gnc_discrete_commands=cfg.discrete_commands,
    )

    return CompiledRunRequest(
        run_request=run_request,
        gnc_plan=plan,
        warnings=warnings,
    )
