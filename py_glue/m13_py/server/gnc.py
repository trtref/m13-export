"""Phase 12.6 J-12.6.2 — GNC config server router.

Surfaces the :mod:`m13_py.server.gnc_config` Pydantic schemas over HTTP so
the Stage 3 wizard can stop being a pure-localStorage feature (the
Backend-First Discipline violation flagged in PROGRESS.md Phase 12.6).

Endpoints (router prefix ``/api/gnc-config``)
---------------------------------------------

``POST /api/gnc-config/validate``
    Body: a raw GNC draft (the UI's ``gnc.draft`` payload, camelCase or
    snake_case both accepted). Always returns 200 with a structured
    ``ValidateResult``:

        {
          "valid":     true|false,
          "config":    GncConfig | null,
          "errors":    [ {"loc": ["nav","q"], "msg": "..."}, ... ],
          "readiness": {"is_ready": true|false, "gaps": ["sensors", ...]}
        }

    We never raise 422 here — Pydantic's default error envelope is
    awkward to render inline in the wizard's per-page footer; the UI
    wants per-section validity directly. The handler runs Pydantic
    manually and re-shapes the failures.

``POST /api/gnc-config/compile-to-sim``
    Body: a *valid* GNC draft. Returns the lightweight ``CompileResult``
    summary the UI shows in Page 3.7 Review (selected backends + a
    flat key/value table the user can audit before signing). The full
    ``GncConfig → SimConfig`` adapter lands in J-12.6.4 with C++ parity
    tests; this endpoint is the contract surface the UI binds to today
    so wiring (J-12.6.3) doesn't have to wait on the parity work.

``GET /api/gnc-config/templates``
    Returns the named, fully-populated templates the wizard offers as
    "load preset" entries on Page 3.0 (single-stage tactical, boost-
    glide, sounding rocket). Each template is a complete ``GncConfig``
    that passes ``is_ready()``.

Notes
-----

* Validation/compile calls are referentially transparent. Draft/sign endpoints
  use a SQLite-backed authority store with a lazily hydrated RAM cache.
* Latency budget: best-effort UX (≤ 100 ms typical). This is the
  ``server/`` zone in JIHAD's real-time taxonomy — not a hard-RT path.

@req SR-GNC-001  schema is the authoritative contract
@req SR-GNC-005  templates are the only sanctioned starting points
@req SR-CTL-LQR-ARTIFACT-PARITY-001
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from . import _record_durability, audit
from .auth import current_user
from ._audience import audience

from .gnc_compile import (
    CompiledRunRequest,
    _guidance_phase_laws,
    compile_to_run,
)
from .gnc_config import (
    GncDiscreteCommandsConfig,
    GncConfig,
    default_gnc_config,
)
from .schemas import TargetPose
# Rule #84 (Endpoint Dispatch Consistency) — the pre-flight `/validate`
# endpoint and the runtime `/runs` endpoint must agree on which enum values
# they accept. The Pydantic ``NavigationBackend`` Literal includes catalogued
# design-only ids; ``chain`` is runnable, while ``factor-graph`` and ``mht``
# raise HTTP 422 at /api/runs. Same shape on the control side: the enum
# accepts ``adaptive`` but ``build_autopilot_backend`` raises ValueError
# because the L1AdaptiveController is a SISO design-time tool, not an
# AutopilotBackend. Without this check, a draft that passes `/validate`
# can fail at run time — the operator signs an artifact the runner cannot
# execute. We import the same SSOTs the runner uses so the two endpoints
# can never drift (Rule #23 single source — the frozensets live next to
# the dispatch tables in ``gnc_factories.py``; the gate
# ``tools/check_endpoint_dispatch_consistency.py`` enforces that this
# import is the actual symbol the runtime dispatches against).
from .gnc_factories import (
    ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS,
    ALLOCATION_NON_RUNNABLE_REASON,
    CONTROL_NON_RUNNABLE_REASON,
    GUIDANCE_NON_RUNNABLE_REASON,
    NAV_NON_RUNNABLE_REASON,
    RUNNABLE_ALLOCATION_BACKENDS,
    RUNNABLE_CONTROL_BACKENDS,
    RUNNABLE_GUIDANCE_BACKENDS,
    RUNNABLE_NAVIGATION_BACKENDS,
    _GUIDANCE_PLANNING_TO_RUNTIME,
)

router = APIRouter(prefix="/api/gnc-config", tags=["gnc-config"])


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class ValidationIssue(BaseModel):
    """One validation error pinned to a (possibly nested) field path.

    ``loc`` is ordered outermost → innermost (``["navigation", "q"]``,
    not ``"navigation.q"``); the UI joins it with `.` for display but
    keeps the structured form for inline highlighting.
    """

    loc: List[str]
    msg: str
    type: str


class ReadinessReport(BaseModel):
    """Stage 3.7 release-gate snapshot."""

    is_ready: bool = Field(alias="isReady")
    gaps: List[str]

    model_config = {"populate_by_name": True}


class ValidateResult(BaseModel):
    valid: bool
    config: Optional[GncConfig] = None
    errors: List[ValidationIssue] = Field(default_factory=list)
    warnings: List[ValidationIssue] = Field(default_factory=list)
    readiness: ReadinessReport


class CompileResult(BaseModel):
    """Lightweight summary returned by ``/compile-to-sim``.

    Mirrors what Page 3.7 Review needs to render the "pipeline summary"
    panel without a second round-trip:

        Nav: ekf15
        Guid: boost=pitch-program / coast=lambert / terminal=apn (PN=4.0)
        Ctrl: pid-cascade [kp=1.5, ki=0.05, kd=0.4]
        Alloc: fins
        Sensors: 5 active in coast, 3 in terminal …

    The ``compiled`` blob is a flat ``Dict[str, str]`` keyed by a stable
    canonical name — the same keys C++ side will use once the full
    adapter ships in J-12.6.4. Everything is a string here so the UI
    can dump it into a YAML preview without per-key formatting logic.
    """

    summary: List[str]
    compiled: Dict[str, str]


class TemplateInfo(BaseModel):
    name: str
    title: str
    description: str
    config: GncConfig


class TemplatesResponse(BaseModel):
    templates: List[TemplateInfo]


# ---------------------------------------------------------------------------
# /validate
# ---------------------------------------------------------------------------


def _flatten_pydantic_errors(exc: ValidationError) -> List[ValidationIssue]:
    """Convert Pydantic's error list to the wizard-friendly shape.

    Pydantic 2 returns each error as ``{"type", "loc", "msg", "input", ...}``
    where ``loc`` is a tuple of strings/ints (deeply nested for nested
    models). We stringify every loc segment so the UI doesn't have to
    care whether a path step is an index or a key.
    """
    out: List[ValidationIssue] = []
    for err in exc.errors():
        loc = [str(x) for x in err.get("loc", ())]
        out.append(
            ValidationIssue(
                loc=loc,
                msg=str(err.get("msg", "validation error")),
                type=str(err.get("type", "value_error")),
            )
        )
    return out


def _readiness_for(cfg: Optional[GncConfig]) -> ReadinessReport:
    if cfg is None:
        return ReadinessReport(
            is_ready=False,
            gaps=[
                "sensors",
                "navigation",
                "guidance",
                "control",
                "allocation",
                "discrete_commands",
            ],
        )
    return ReadinessReport(is_ready=cfg.is_ready(), gaps=cfg.readiness_gaps())


def _check_dispatch_consistency(cfg: GncConfig) -> List[ValidationIssue]:
    """Rule #84 — surface backend ids that pass schema validation but the
    runtime ``build_*`` factory would reject with HTTP 422.

    The Pydantic ``NavigationBackend`` / ``ControlBackend`` Literals are
    *catalog* enums — they list every C++ class that ships, including ones
    that exist but are not a runnable real-time backend in the closed-loop
    pipeline (e.g. ``factor-graph`` is an offline batch smoother;
    ``adaptive`` is a SISO design-time tool). Without this check, a draft
    that picks one of those ids will:

      1. POST /api/gnc-config/validate → ``valid: true`` + ``isReady: true``
      2. operator presents to team review, gets sign-off approval
      3. POST /api/runs → HTTP 422 in production, far from the wizard

    By dispatching against the SAME SSOTs the runner uses
    (``RUNNABLE_NAVIGATION_BACKENDS`` for nav, ``_RUNNABLE_CONTROL_BACKENDS``
    + ``_CONTROL_NON_RUNNABLE_REASON`` for control), the pre-flight check
    can never drift from the runtime — adding a new runnable nav backend
    automatically opens it here; promoting an experimental control backend
    from L1-adaptive-style to a real AutopilotBackend automatically clears
    its non-runnable reason.

    Returned issues use ``type='dispatch_drift.<kind>'`` so the wizard can
    style them differently from a Pydantic schema error (the field is
    structurally fine — the value is just not runnable yet). The endpoint
    keeps its 200 contract (the UX-friendly /validate envelope) and sets
    ``valid=False`` + drops the readiness gap so signing is blocked.

    @req Rule #84  Endpoint Dispatch Consistency (founding instance: D4
                   — chain backend dual-endpoint drift, 2026-06-05)
    @req Rule #16  Runtime reachability — every catalogued option must
                   either be runnable or carry a documented non-runnable
                   reason in the same wire that the runtime uses.
    @req Rule #23  Reusability — same SSOT (RUNNABLE_NAVIGATION_BACKENDS)
                   gates both endpoints; impossible to drift.
    """
    issues: List[ValidationIssue] = []

    # --- Navigation backend ---------------------------------------------
    if cfg.navigation is not None:
        nav_id = cfg.navigation.backend
        if nav_id not in RUNNABLE_NAVIGATION_BACKENDS:
            # Two reason classes: the id is catalogued-but-not-runnable
            # (real C++ class, just not a real-time primary nav backend)
            # vs the id is truly unknown to the runner (which shouldn't
            # happen because the Pydantic Literal already rejected it,
            # but we keep the fallback so a future enum expansion that
            # outruns the runner is caught at /validate, not /runs).
            reason = NAV_NON_RUNNABLE_REASON.get(
                nav_id,
                "Not a runnable real-time navigation backend in the simulator.",
            )
            issues.append(
                ValidationIssue(
                    loc=["navigation", "backend"],
                    msg=(
                        f"backend '{nav_id}' validates structurally but "
                        f"cannot be run by /api/runs: {reason} Runnable "
                        f"backends: {', '.join(sorted(RUNNABLE_NAVIGATION_BACKENDS))}."
                    ),
                    type="dispatch_drift.navigation_backend_not_runnable",
                )
            )

    # --- Control backend ------------------------------------------------
    if cfg.control is not None:
        ctrl_id = cfg.control.backend
        if ctrl_id not in RUNNABLE_CONTROL_BACKENDS:
            reason = CONTROL_NON_RUNNABLE_REASON.get(
                ctrl_id,
                "Not a runnable AutopilotBackend in the closed-loop runner.",
            )
            issues.append(
                ValidationIssue(
                    loc=["control", "backend"],
                    msg=(
                        f"backend '{ctrl_id}' validates structurally but "
                        f"cannot be run by /api/runs: {reason} Runnable "
                        f"controllers: {', '.join(sorted(RUNNABLE_CONTROL_BACKENDS))}."
                    ),
                    type="dispatch_drift.control_backend_not_runnable",
                )
            )

    # --- Guidance laws (F-BE-5, J-GNC-STRUCT.1) -------------------------
    # The persist model carries guidance as a program of {law_id} segments
    # OR a legacy per_phase {bucket: law} map — there is no single flat
    # ``.backend``. Every typed GuidanceBackend Literal value is runnable
    # today (the runnable set is RUNNABLE_GUIDANCE_BACKENDS plus the
    # planning aliases in _GUIDANCE_PLANNING_TO_RUNTIME, e.g. ``lambert``
    # which remaps to passthrough), so GUIDANCE_NON_RUNNABLE_REASON is
    # currently empty. This branch guards FUTURE drift (a new catalog law
    # that is offline-only / not a runtime GuidanceLaw) — Rule #84 + #71
    # universal scope: the pre-flight covers EVERY dispatched leg, not just
    # nav + control.
    if cfg.guidance is not None:
        runnable_guidance = RUNNABLE_GUIDANCE_BACKENDS | frozenset(
            _GUIDANCE_PLANNING_TO_RUNTIME
        )
        law_ids: List[str] = []
        if cfg.guidance.program:
            law_ids.extend(
                seg.law_id for seg in cfg.guidance.program if seg.law_id
            )
        if cfg.guidance.per_phase:
            law_ids.extend(
                v for v in cfg.guidance.per_phase.values() if v
            )
        for law_id in law_ids:
            if law_id in runnable_guidance:
                continue
            reason = GUIDANCE_NON_RUNNABLE_REASON.get(
                law_id,
                "Not a runnable GuidanceLaw in the closed-loop runner.",
            )
            issues.append(
                ValidationIssue(
                    loc=["guidance", "program"],
                    msg=(
                        f"guidance law '{law_id}' validates structurally but "
                        f"cannot be run by /api/runs: {reason} Runnable laws: "
                        f"{', '.join(sorted(runnable_guidance))}."
                    ),
                    type="dispatch_drift.guidance_law_not_runnable",
                )
            )

        # Guidance output ↔ controller input contract.  Structural schema
        # validity is insufficient: e.g. PN emits acceleration_ned while bare
        # INDI consumes angular_acceleration_body.  The C++ registry is the
        # command-domain SSOT; the Python factory's explicit adapter registry
        # resolves the effective LQR/SMC/MPC/H∞/SDRE wrapper contract.  Direct
        # fin guidance is handled as a declared runner bypass by the shared
        # resolver and therefore does not manufacture a controller mismatch.
        # @req SR-GUI-REF-CONTRACT-002 Rule #18 Rule #84
        if (
            cfg.control is not None
            and cfg.control.backend in RUNNABLE_CONTROL_BACKENDS
        ):
            from types import SimpleNamespace

            from .guidance_reference_contracts import (
                control_contract_for,
                effective_output_contract,
                resolve_control_input_domains,
            )

            ctrl_id = cfg.control.backend
            request_view = SimpleNamespace(guidance_params=cfg.guidance)
            uses_runtime_adapter = (
                ctrl_id in ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS
            )
            try:
                control_contract = control_contract_for(ctrl_id)
            except (RuntimeError, ValueError) as exc:
                issues.append(
                    ValidationIssue(
                        loc=["control", "backend"],
                        msg=str(exc),
                        type=(
                            "dispatch_drift."
                            "controller_guidance_contract_unavailable"
                        ),
                    )
                )
                control_contract = None

            law_locations: List[tuple[str, List[str]]] = []
            if cfg.guidance.program:
                law_locations.extend(
                    (
                        segment.law_id,
                        ["guidance", "program", str(index), "lawId"],
                    )
                    for index, segment in enumerate(cfg.guidance.program)
                    if segment.law_id
                )
            if cfg.guidance.per_phase:
                law_locations.extend(
                    (
                        law_id,
                        ["guidance", "perPhase", phase],
                    )
                    for phase, law_id in cfg.guidance.per_phase.items()
                    if law_id
                )
            if control_contract is not None:
                for law_id, location in law_locations:
                    if law_id not in runnable_guidance:
                        continue
                    try:
                        domains, composition, _reference_domains = (
                            effective_output_contract(law_id, request_view)
                        )
                        resolve_control_input_domains(
                            domains,
                            composition,
                            control_contract,
                            runtime_uses_possible_contract=(
                                uses_runtime_adapter
                            ),
                        )
                    except (RuntimeError, ValueError) as exc:
                        issues.append(
                            ValidationIssue(
                                loc=location,
                                msg=(
                                    f"guidance law {law_id!r} is incompatible "
                                    f"with control backend {ctrl_id!r}: {exc}"
                                ),
                                type=(
                                    "dispatch_drift."
                                    "guidance_control_domain_incompatible"
                                ),
                            )
                        )

    # --- Allocation backend (F-BE-5, J-GNC-STRUCT.1) -------------------
    # Flat ``.backend`` like control. AllocationBackend Literal == the
    # runnable set today (ALLOCATION_NON_RUNNABLE_REASON empty), so this
    # branch — like guidance — is a future-drift guard completing Rule #84
    # over all four dispatched legs.
    if cfg.allocation is not None:
        alloc_id = cfg.allocation.backend
        if alloc_id not in RUNNABLE_ALLOCATION_BACKENDS:
            reason = ALLOCATION_NON_RUNNABLE_REASON.get(
                alloc_id,
                "Not a runnable ActuatorAllocator in the closed-loop runner.",
            )
            issues.append(
                ValidationIssue(
                    loc=["allocation", "backend"],
                    msg=(
                        f"backend '{alloc_id}' validates structurally but "
                        f"cannot be run by /api/runs: {reason} Runnable "
                        f"allocators: {', '.join(sorted(RUNNABLE_ALLOCATION_BACKENDS))}."
                    ),
                    type="dispatch_drift.allocation_backend_not_runnable",
                )
            )

    return issues


def _check_guidance_program_reachability(
    cfg: GncConfig,
    *,
    expected_flight_end_s: Optional[float],
    expected_flight_end_source: Optional[str],
    expected_flight_end_basis: Optional[
        Literal["closed_loop_current", "mission_reference"]
    ],
) -> List[ValidationIssue]:
    """Predict time-guard reachability without pretending it is structural truth.

    A ``time_since_start`` guard is an absolute earliest transition time. Only
    a closed-loop run of the current draft or an adopted mission reference is
    admissible evidence. A passive/no-control diagnostic is deliberately not
    part of the basis enum: control authority can extend the flight, so its
    impact time cannot prove a later closed-loop phase unreachable. This
    remains a warning (not a validation error) because even admissible
    reference evidence is decision support rather than structural truth.

    When no horizon is supplied, multi-segment absolute-time programs receive
    an explicit ``not_evaluated`` warning instead of silently looking checked.
    Other guard kinds depend on runtime state and are intentionally not guessed.
    """
    program = cfg.guidance.program if cfg.guidance is not None else None
    if not program or len(program) < 2:
        return []

    absolute_time_transitions = [
        (index, segment)
        for index, segment in enumerate(program[:-1])
        if segment.guard == "time_since_start"
    ]
    if not absolute_time_transitions:
        return []

    if expected_flight_end_s is None:
        first_index, _segment = absolute_time_transitions[0]
        return [
            ValidationIssue(
                loc=["guidance", "program", str(first_index + 1)],
                msg=(
                    "Guidance-phase reachability has not been evaluated: no "
                    "fresh closed-loop result or adopted mission reference is "
                    "available. A no-control diagnostic is not an upper bound "
                    "on controlled flight duration. Run the current design or "
                    "adopt a mission reference to evaluate absolute guards."
                ),
                type="reachability.guidance_phase_not_evaluated",
            )
        ]

    horizon_s = float(expected_flight_end_s)
    source = expected_flight_end_source or "predicted reference"
    basis = expected_flight_end_basis or "legacy_unspecified"
    warnings: List[ValidationIssue] = []
    for source_index, segment in absolute_time_transitions:
        guard_value_s = float(segment.guard_value or 0.0)
        earliest_transition_s = guard_value_s + float(segment.guard_dwell_s)
        if earliest_transition_s < horizon_s:
            continue
        target_index = source_index + 1
        target_law = program[target_index].law_id
        warnings.append(
            ValidationIssue(
                loc=["guidance", "program", str(target_index)],
                msg=(
                    f"Guidance stage {target_index + 1} ({target_law}) is "
                    f"predicted unreachable: its earliest transition is "
                    f"{earliest_transition_s:.2f} s, but {source} predicts "
                    f"the predicted flight end at {horizon_s:.2f} s. Move the guard "
                    "earlier or change the trajectory, then refresh the "
                    f"{basis.replace('_', ' ')} evidence."
                ),
                type="reachability.guidance_phase_predicted_unreachable",
            )
        )
    return warnings


def _drop_section_from_readiness(
    issues: List[ValidationIssue], readiness: ReadinessReport,
) -> ReadinessReport:
    """Add the affected sections to ``readiness.gaps`` so ``isReady`` flips
    to False even though the Pydantic config parsed cleanly.

    A dispatch-drift error in ``navigation.backend`` semantically invalidates
    the navigation section the same way an EKF Q-size mismatch would — the
    operator cannot proceed to sign with this id. We surface the gap so the
    Stage 3.7 release-gate (and the ApprovalGate validator on Page 3.7)
    refuses the sign for the right reason.
    """
    if not issues:
        return readiness
    affected_sections: set[str] = set()
    for issue in issues:
        if issue.loc:
            affected_sections.add(issue.loc[0])
    new_gaps = list(dict.fromkeys(list(readiness.gaps) + sorted(affected_sections)))
    return ReadinessReport(is_ready=False, gaps=new_gaps)


@router.post(
    "/validate",
    response_model=ValidateResult,
    # Emit camelCase so the response payload round-trips back into the
    # UI's localStorage shape verbatim (the UI's TypeScript types are
    # camelCase, mirroring ``web/src/types/gnc.ts``).
    response_model_by_alias=True,
)
def validate_config(
    payload: Dict[str, Any],
    expected_flight_end_s: Optional[float] = Query(default=None, gt=0.0),
    expected_flight_end_source: Optional[str] = Query(
        default=None, min_length=1, max_length=80
    ),
    expected_flight_end_basis: Optional[
        Literal["closed_loop_current", "mission_reference"]
    ] = Query(default=None),
) -> ValidateResult:
    """Validate a raw GNC draft and return a structured verdict.

    Always 200 — validation failures are surfaced inside the body so the
    UI can render per-field highlights without parsing FastAPI's default
    422 envelope.
    """
    if expected_flight_end_s is not None and expected_flight_end_basis is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "expected_flight_end_basis is required when "
                "expected_flight_end_s is supplied; only closed_loop_current "
                "or mission_reference may bound guidance-phase reachability"
            ),
        )
    if expected_flight_end_s is None and expected_flight_end_basis is not None:
        raise HTTPException(
            status_code=422,
            detail=(
                "expected_flight_end_s is required when "
                "expected_flight_end_basis is supplied"
            ),
        )
    try:
        cfg = GncConfig.model_validate(payload)
    except ValidationError as exc:
        # Best-effort: even on failure, partial sub-models that *did*
        # parse should still drive the readiness report so the user sees
        # progress. We re-attempt each section in isolation.
        partial = _best_effort_partial(payload)
        pydantic_errors = _flatten_pydantic_errors(exc)
        # Rule #84 — even on a Pydantic failure, the sections that *did*
        # parse might still carry a dispatch-drift id; surface those too
        # so the operator sees the FULL picture in one round-trip instead
        # of fixing the Pydantic error then discovering the dispatch
        # drift on the next /validate call.
        dispatch_errors = (
            _check_dispatch_consistency(partial) if partial is not None else []
        )
        reachability_warnings = (
            _check_guidance_program_reachability(
                partial,
                expected_flight_end_s=expected_flight_end_s,
                expected_flight_end_source=expected_flight_end_source,
                expected_flight_end_basis=expected_flight_end_basis,
            )
            if partial is not None
            else []
        )
        readiness = _readiness_for(partial)
        if dispatch_errors:
            readiness = _drop_section_from_readiness(dispatch_errors, readiness)
        return ValidateResult(
            valid=False,
            config=partial,
            errors=pydantic_errors + dispatch_errors,
            warnings=reachability_warnings,
            readiness=readiness,
        )
    # Rule #84 (founding instance D4, 2026-06-05) — after the structural
    # validation passes, run the cross-endpoint dispatch consistency check.
    # Pass-list-only (no exception) so the wizard UX stays smooth: any
    # drift becomes a per-field error the operator can act on inline.
    dispatch_errors = _check_dispatch_consistency(cfg)
    reachability_warnings = _check_guidance_program_reachability(
        cfg,
        expected_flight_end_s=expected_flight_end_s,
        expected_flight_end_source=expected_flight_end_source,
        expected_flight_end_basis=expected_flight_end_basis,
    )
    readiness = _readiness_for(cfg)
    if dispatch_errors:
        readiness = _drop_section_from_readiness(dispatch_errors, readiness)
    return ValidateResult(
        valid=not dispatch_errors,  # any drift → valid=False
        config=cfg,
        errors=dispatch_errors,
        warnings=reachability_warnings,
        readiness=readiness,
    )


def _best_effort_partial(payload: Dict[str, Any]) -> Optional[GncConfig]:
    """Validate each top-level section independently; assemble what passes.

    Used purely so the readiness-gaps list reflects the *real* state of
    the draft on a partial failure (e.g. invalid Q-vector size in
    Navigation should NOT zero out the user's already-valid Sensors
    section in the response payload). If the partial assembly itself
    fails (extremely unlikely — every section is optional at the
    top level), we return ``None`` and let the UI show "all gaps".
    """
    if not isinstance(payload, dict):
        return None
    keep: Dict[str, Any] = {}
    # Iterate only the keys we know about; pass-through unknowns to
    # surface as errors during the main validate(), not silently here.
    for key in (
        "sensors", "navigation", "guidanceReferencePackage", "guidance",
        "seeker", "control", "allocation", "actuators", "discreteCommands",
        "tuning",
        "createdAt", "lastEditedAt",
    ):
        if key in payload:
            keep[key] = payload[key]
    # Drop keys whose own model rejects them so the rest can land.
    # seeker/actuators (J-ARCH-SEEKER-MOVE / J-ARCH-TVC-RCS-MOVE) are dropped
    # individually too so a malformed optional section can't poison the
    # readiness-bearing sections in a partial-failure response.
    sub_models = {
        "sensors": "sensors", "navigation": "navigation",
        "guidanceReferencePackage": "guidance_reference_package",
        "guidance": "guidance", "seeker": "seeker", "control": "control",
        "allocation": "allocation", "actuators": "actuators",
        "discreteCommands": "discrete_commands",
        "tuning": "tuning",
    }
    for ui_key, _ in sub_models.items():
        if ui_key not in keep:
            continue
        try:
            GncConfig.model_validate({ui_key: keep[ui_key]})
        except ValidationError:
            keep.pop(ui_key, None)
    try:
        return GncConfig.model_validate(keep)
    except ValidationError:
        return None


# ---------------------------------------------------------------------------
# /compile-to-sim
# ---------------------------------------------------------------------------


def _summarise(cfg: GncConfig) -> CompileResult:
    """Project a fully-validated GncConfig down to the UI's flat summary.

    All values are stringified — the UI renders them verbatim and the
    backend can swap to richer types (when J-12.6.4 lands) without
    breaking the wire format.
    """
    summary: List[str] = []
    compiled: Dict[str, str] = {}

    if cfg.navigation is not None:
        nav = cfg.navigation
        summary.append(f"Nav: {nav.backend} (Q={len(nav.q)}, R={len(nav.r)})")
        compiled["navigation.backend"] = nav.backend
        compiled["navigation.q.size"] = str(len(nav.q))
        compiled["navigation.r.size"] = str(len(nav.r))

    if cfg.guidance is not None:
        g = cfg.guidance
        # M2 fix — show the FULL program in the summary when the program
        # model is used.  The legacy per_phase path (3 buckets) stays
        # lossless since it only ever had 3 phases.
        segs = g.program or []
        if segs:
            # Program model: emit all segment law_ids faithfully.
            laws = [seg.law_id for seg in segs]
            per_seg = " → ".join(laws)
            summary.append(
                f"Guid: [{per_seg}] ({len(segs)} segments, PN gain={g.pn_gain})"
            )
            for idx, law in enumerate(laws):
                compiled[f"guidance.segment.{idx}"] = law
            compiled["guidance.segment_count"] = str(len(laws))
        else:
            # Legacy per_phase model: 3-bucket projection is lossless.
            boost, coast, terminal = _guidance_phase_laws(g)
            phase_laws = {"boost": boost, "coast": coast, "terminal": terminal}
            per_phase = " / ".join(f"{p}={b}" for p, b in phase_laws.items())
            summary.append(f"Guid: {per_phase} (PN gain={g.pn_gain})")
            for phase, backend in phase_laws.items():
                compiled[f"guidance.{phase}"] = backend
        compiled["guidance.pn_gain"] = f"{g.pn_gain:.3f}"

    if cfg.guidance_reference_package is not None:
        reference = cfg.guidance_reference_package
        summary.append(
            "Guid reference: "
            f"{reference.rocket_id}/{reference.case_id} "
            f"({reference.artifact_sha256[:12]})"
        )
        compiled["guidance.reference.rocket_id"] = reference.rocket_id
        compiled["guidance.reference.case_id"] = reference.case_id
        compiled["guidance.reference.artifact_sha256"] = reference.artifact_sha256
        if reference.source_artifact_sha256 is not None:
            compiled["guidance.reference.source_artifact_sha256"] = (
                reference.source_artifact_sha256
            )
        if reference.mission_solve_request_sha256 is not None:
            compiled["guidance.reference.mission_solve_request_sha256"] = (
                reference.mission_solve_request_sha256
            )
        compiled["guidance.reference.replay_ready"] = str(
            reference.ready_for_guidance_replay
        ).lower()
        compiled["guidance.reference.control_tuning_ready"] = str(
            reference.ready_for_control_tuning_reference
        ).lower()

    if cfg.control is not None:
        c = cfg.control
        summary.append(
            f"Ctrl: {c.backend} (kp={c.gains.kp}, ki={c.gains.ki}, kd={c.gains.kd})"
        )
        compiled["control.backend"] = c.backend
        compiled["control.gains.kp"] = f"{c.gains.kp:.3f}"
        compiled["control.gains.ki"] = f"{c.gains.ki:.3f}"
        compiled["control.gains.kd"] = f"{c.gains.kd:.3f}"

    if cfg.allocation is not None:
        a = cfg.allocation
        mixer = f" mixer={a.mixer}" if a.mixer else ""
        summary.append(f"Alloc: {a.backend}{mixer}")
        compiled["allocation.backend"] = a.backend
        if a.mixer is not None:
            compiled["allocation.mixer"] = a.mixer

    if cfg.sensors is not None:
        s = cfg.sensors
        active_per_phase = {
            phase: sum(1 for v in kinds.values() if v)
            for phase, kinds in s.per_phase.items()
        }
        active_str = ", ".join(f"{p}={n}" for p, n in active_per_phase.items())
        summary.append(f"Sensors: active per phase ({active_str})")
        for phase, n in active_per_phase.items():
            compiled[f"sensors.active.{phase}"] = str(n)

    if cfg.discrete_commands is not None:
        commands = cfg.discrete_commands.transitions
        summary.append(f"Discrete commands: {len(commands)} stage boundaries")
        compiled["discrete_commands.schema_version"] = (
            cfg.discrete_commands.schema_version
        )
        compiled["discrete_commands.transition_count"] = str(len(commands))
        for idx, command in enumerate(commands):
            prefix = f"discrete_commands.transition.{idx}"
            compiled[f"{prefix}.stage_number"] = str(command.stage_number)
            compiled[f"{prefix}.separation_trigger"] = (
                command.separation_trigger
            )
            compiled[f"{prefix}.ignition_delay_s"] = (
                f"{command.ignition_delay_s:.9g}"
            )
            conditions = command.conditions
            if conditions is not None:
                compiled[f"{prefix}.conditions.operator"] = conditions.operator
                compiled[f"{prefix}.conditions.minimum_stage_elapsed_s"] = (
                    f"{conditions.minimum_stage_elapsed_s:.9g}"
                )
                for name, value in (
                    ("dynamic_pressure_below_pa", conditions.dynamic_pressure_below_pa),
                    ("elapsed_time_at_least_s", conditions.elapsed_time_at_least_s),
                    (
                        "vertical_velocity_below_m_s",
                        conditions.vertical_velocity_below_m_s,
                    ),
                ):
                    compiled[f"{prefix}.conditions.{name}"] = (
                        "null" if value is None else f"{value:.9g}"
                    )
                compiled[f"{prefix}.conditions.burnout_enabled"] = str(
                    conditions.burnout_enabled
                ).lower()
            sequence = command.sequence
            if sequence is not None:
                compiled[f"{prefix}.sequence.stop_control_to_belt_s"] = (
                    f"{sequence.stop_control_to_belt_s:.9g}"
                )
                compiled[f"{prefix}.sequence.belt_to_push_s"] = (
                    f"{sequence.belt_to_push_s:.9g}"
                )
                compiled[f"{prefix}.sequence.push_to_separation_s"] = (
                    f"{sequence.push_to_separation_s:.9g}"
                )

    # J-D2.TUNING-DELETE — the `cfg.tuning` summary block was removed with
    # `TuningConfig`; autopilot tuning is summarised via the control section.

    return CompileResult(summary=summary, compiled=compiled)


@router.post(
    "/compile-to-sim",
    response_model=CompileResult,
    response_model_by_alias=True,
)
def compile_to_sim(cfg: GncConfig) -> CompileResult:
    """Translate a GNC draft into a flat sim-config summary.

    Unlike ``/validate``, this endpoint relies on FastAPI's automatic
    body validation — invalid drafts are rejected with the standard
    422 envelope. This is the *committed* compile path: a downstream
    sim run can never silently consume a half-validated config.

    Rule #84 (J-D4.RULE84.1, 2026-06-05) — the committed path is the
    right place to be strict about dispatch consistency: if a draft
    reaches ``/compile-to-sim`` with a non-runnable backend id, the
    downstream ``/api/runs`` would 422 too. Failing here keeps the
    error close to the operator's compile action with a single
    aggregated message (vs an HTTPValidationError envelope FastAPI
    would surface). This MIRRORS the policy at ``/validate`` but
    raises hard (committed path) instead of returning soft errors.
    """
    dispatch_errors = _check_dispatch_consistency(cfg)
    if dispatch_errors:
        # Aggregate every drift into a single 422 with a structured
        # detail (same shape /api/runs uses for Rule #76 + Rule #70
        # envelopes) so the caller can render per-field hints.
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    "Cannot compile: one or more backend ids are catalogued "
                    "but not runnable by the closed-loop runner."
                ),
                "rule": "Rule #84 — Endpoint Dispatch Consistency",
                "issues": [issue.model_dump() for issue in dispatch_errors],
            },
        )
    return _summarise(cfg)


# ---------------------------------------------------------------------------
# /compile-to-run — produce a runnable RunRequest + GncRunPlan
# ---------------------------------------------------------------------------


class CompileToRunRequest(BaseModel):
    """Request body for ``/compile-to-run``.

    The GNC draft is required; everything else is an optional override
    on the resulting :class:`RunRequest` (sensible defaults match the
    existing ``/api/runs`` defaults so a minimal request just works).
    """

    model_config = {"populate_by_name": True}

    gnc: GncConfig
    rocket_preset: str = Field(default="single_stage_tactical", alias="rocketPreset")
    duration_s: float = Field(default=30.0, alias="durationS", gt=0.0)
    # J-R7.36.8 — Rule #32 envelope (sim-integration-dt) tightened from
    # `gt=0.0` to `[1e-6, 0.1]`. Matches RunRequest.dt + C++ helper.
    dt: float = Field(default=0.01, ge=1e-6, le=0.1)
    history_min_dt: float = Field(default=0.05, alias="historyMinDt", ge=0.0)
    # Rule #32 envelope (run-launch-pitch-deg) — ground-launch elevation
    # [1, 90]°. Mirrors RunRequest.launch_pitch_deg so the /compile-to-run door
    # enforces the same floor as POST /api/runs (was previously unbounded).
    launch_pitch_deg: float = Field(default=90.0, ge=1.0, le=90.0, alias="launchPitchDeg")
    launch_heading_deg: float = Field(default=0.0, alias="launchHeadingDeg")
    initial_speed_m_s: float = Field(default=0.0, alias="initialSpeedMS")
    wind_ned: Optional[List[float]] = Field(default=None, alias="windNed")
    stop_on_ground_impact: bool = Field(default=True, alias="stopOnGroundImpact")
    target_pose: Optional[TargetPose] = Field(default=None, alias="targetPose")


@router.post(
    "/compile-to-run",
    response_model=CompiledRunRequest,
    response_model_by_alias=True,
)
def compile_to_run_endpoint(req: CompileToRunRequest) -> CompiledRunRequest:
    """Compile a GNC draft into a ``RunRequest`` + ``GncRunPlan``.

    The UI's Page 3.6 (Tuning) and any future "Run with this GNC"
    button hit this endpoint to obtain a runnable simulator
    configuration. ``warnings`` documents every GNC choice the current
    engine cannot honour — Track B (J-12.6.4 (b)) closes them.

    Invalid drafts surface as 422 via FastAPI; not-ready drafts raise a
    ``ValueError`` which FastAPI maps to 500. We translate that to a
    cleaner 400 here so the UI can render a sensible message.
    """
    try:
        return compile_to_run(
            req.gnc,
            rocket_preset=req.rocket_preset,
            duration_s=req.duration_s,
            dt=req.dt,
            history_min_dt=req.history_min_dt,
            launch_pitch_deg=req.launch_pitch_deg,
            launch_heading_deg=req.launch_heading_deg,
            initial_speed_m_s=req.initial_speed_m_s,
            wind_ned=req.wind_ned,
            stop_on_ground_impact=req.stop_on_ground_impact,
            target_pose=req.target_pose,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# /templates
# ---------------------------------------------------------------------------


def _build_templates() -> List[TemplateInfo]:
    """Three sanctioned starting points the Stage 3 wizard offers.

    Each template is intentionally **fully populated** — the wizard's
    "Load template" action overwrites the entire draft. Editing the
    loaded template afterwards is fine; we just guarantee that the
    starting state is releasable (``is_ready() == True``) so the user
    isn't fighting a half-empty draft.

    The three templates mirror the three flight regimes the rocket
    catalog covers (single-stage tactical, boost-glide, sounding); they
    are NOT tied to any particular ``rocket_id``.
    """
    out: List[TemplateInfo] = []

    # --- 1. Single-stage tactical (Qabthah-class, Bahaa-class) ---------
    tactical = default_gnc_config()
    out.append(
        TemplateInfo(
            name="single_stage_tactical",
            title="Single-stage tactical",
            description=(
                "Pitch-program boost → ballistic coast (Lambert transfer "
                "planned design-time, no active mid-course steering) → APN "
                "terminal. PID cascade on fins. EKF-15 with GPS+baro+IMU."
            ),
            config=tactical,
        )
    )

    # --- 2. Boost-glide (ZO_n, canard-warhead variants) --------------
    bg = default_gnc_config()
    assert bg.guidance is not None and bg.allocation is not None
    bg.guidance.per_phase["coast"] = "waypoint-3d"
    bg.guidance.per_phase["terminal"] = "apn"
    bg.allocation.backend = "blended"
    bg.allocation.mixer = "fins:0.7,tvc:0.3"
    out.append(
        TemplateInfo(
            name="boost_glide",
            title="Boost-glide",
            description=(
                "Pitch-program boost → Waypoint-3D coast → APN terminal. "
                "Blended fins + TVC allocation."
            ),
            config=bg,
        )
    )

    # Sounding rocket template REMOVED 2026-05-21 (J-R7.7.5.23) — out of scope.

    return out


@router.get(
    "/templates",
    response_model=TemplatesResponse,
    response_model_by_alias=True,
)
def list_templates() -> TemplatesResponse:
    """Static list of vetted starting-point templates."""
    return TemplatesResponse(templates=_build_templates())


# ---------------------------------------------------------------------------
# Versioned GNC draft store — Rule #71 (Mutation Concurrency) + Rule #70
# (Workflow Atomicity) closure for GNC.
#
# Mirrors the vehicles.py / missions.py pattern: an in-memory store keyed
# by UUID, versioned on every PATCH, frozen on sign. The store holds the
# FULL GncDraft dict (not just the GncConfig subset) so fault holders,
# autothrottle, visitedPages, and other UI-only fields round-trip cleanly.
#
# @req SR-PERSIST-GNC-001 (DAL C) — GNC draft authoring + recovery.
# @req SR-PERSIST-GNC-002 (DAL C) — Sign-off freezes the draft + records
#                                    an auditable hash.
# ---------------------------------------------------------------------------

from ._aliasing import CamelAliasModel as _AliasModel  # noqa: E402


class GncSignRequest(_AliasModel):
    """Body for ``POST /api/gnc-config/drafts/{id}/sign``."""

    summary: str = Field("", max_length=240, **audience("operator"))
    expected_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Rule #70 (Workflow Atomicity) optimistic concurrency guard. "
            "When provided, the server rejects the sign with HTTP 409 if "
            "the stored draft's version no longer matches."
        ),
        **audience("operator"),
    )
    vehicle_preset_id: Optional[str] = Field(
        None,
        description=(
            "Catalog lineage of the vehicle this GNC draft was tuned "
            "against (Rule #80). When provided, the sign runs the "
            "Jackson §VII stability-margin gate (plan §E.2, "
            "J-MARGINS-MIGRATE) server-side (Rule #76): a GM/PM Mach "
            "sweep of the vehicle + the draft's controller must clear "
            "GM ≥ 6 dB / PM ≥ 30° or the sign is refused with a 409 "
            "naming the failing point. When absent (scratch vehicle, "
            "no lineage), the gate is skipped with an explicit "
            "recorded waiver — honest absence, not a silent pass."
        ),
        **audience("operator"),
    )
    vehicle_stage_count: Optional[int] = Field(
        None,
        ge=1,
        le=32,
        description=(
            "Stage count of the exact Vehicle topology reviewed alongside "
            "this GNC draft. The sign gate requires one discrete transition "
            "per sequential boundary. Optional only for legacy API clients."
        ),
        **audience("operator"),
    )


class GncRecord(_AliasModel):
    """Server-side GNC draft record — mirrors ``VehicleRecord``.

    The ``draft`` field is a free-form ``Dict[str, Any]`` (not a typed
    ``GncConfig``) because the UI's ``GncDraft`` carries many fields the
    server-side ``GncConfig`` model does not accept (fault holders,
    autothrottle, visitedPages, etc.). The ``/validate`` endpoint already
    uses ``Dict[str, Any]`` for the same reason — we preserve the same
    boundary contract here.
    """

    id: str = Field(..., **audience("operator"))
    owner_actor: str = Field(..., **audience("operator"))
    draft: Dict[str, Any] = Field(..., **audience("operator"))
    version: int = Field(1, **audience("operator"))

    # Sign-off block (all None until sign succeeds).
    signed_at: Optional[datetime] = Field(None, **audience("operator"))
    signed_by: Optional[str] = Field(None, **audience("operator"))
    signed_hash: Optional[str] = Field(None, **audience("operator"))
    # Plan §E.2 (J-MARGINS-MIGRATE) — outcome of the Jackson §VII
    # stability-margin gate evaluated at sign time. ``None`` for records
    # signed before the gate existed; ``{"status": "passed" | "waived",
    # ...}`` afterwards. Waivers are recorded explicitly (Rule #17
    # precedent: MOCK_DEBT::acceptance-waiver-passthrough-no-control) so
    # a signed record never hides WHY the gate did not run.
    sign_margin_gate: Optional[Dict[str, Any]] = Field(
        None, **audience("operator"))

    # Authoring metadata.
    created_at: Optional[datetime] = Field(None, **audience("operator"))
    last_edited_at: Optional[datetime] = Field(None, **audience("operator"))


_GNC_LOCK = threading.Lock()
_GNC_STORE: Dict[str, GncRecord] = {}

# Rule #66 — signed GNC records are certification evidence, so the module-level
# dict is a cache only.
# Every mutation is committed to SQLite before the cache is updated.  The
# environment override is required for deployment volumes and isolated tests.
_GNC_DB_INIT_LOCK = threading.Lock()
_DB_PATH = Path(
    os.environ.get(
        "JIHAD_GNC_DB_PATH",
        str(Path(__file__).resolve().parent / "gnc.db"),
    )
).expanduser()
_DB_INITIALIZED = False

logger = logging.getLogger(__name__)


def _db_conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gnc_records (
                id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def _persist(record: GncRecord) -> None:
    """Commit one complete GNC record before exposing it in the cache."""
    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO gnc_records "
            "(id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, _gnc_now().isoformat()),
        )


class GncRecordCorruptError(_record_durability.RecordCorruptError):
    """Raised when a persisted GNC authority record cannot be replayed."""


def _load_all_from_db() -> Dict[str, GncRecord]:
    """Load every durable GNC record, refusing partial/corrupt replay."""
    records: Dict[str, GncRecord] = {}
    if not _DB_PATH.exists():
        return records
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT id, data FROM gnc_records ORDER BY id"
        ).fetchall()
    for row_id, data in rows:
        try:
            record = GncRecord.model_validate_json(data)
            if record.id != row_id:
                raise ValueError(
                    f"embedded id {record.id!r} differs from row id {row_id!r}"
                )
        except Exception as exc:  # noqa: BLE001 - wrap with row identity
            raise GncRecordCorruptError(
                f"row {row_id!r} failed JSON validation: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        records[row_id] = record
    return records


def _ensure_db() -> None:
    """Initialise and hydrate the cache once; any I/O failure propagates."""
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with _GNC_DB_INIT_LOCK:
        if _DB_INITIALIZED:
            return
        _init_db()
        loaded = _load_all_from_db()
        with _GNC_LOCK:
            _GNC_STORE.update(loaded)
        _DB_INITIALIZED = True
        if loaded:
            logger.info(
                "gnc: loaded %d record(s) from %s",
                len(loaded),
                _DB_PATH.name,
            )


def _gnc_now() -> datetime:
    return datetime.now(timezone.utc)


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Recursive merge (RFC 7396 JSON Merge Patch subset) — mirrors vehicles.py."""
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def peek_draft_version(draft_id: str) -> Optional[int]:
    """Return the current server-side version of a GNC draft, or ``None``
    if the record does not exist.

    Used by ``approvals.py::_enforce_gnc_occ`` to check Rule #70 (Workflow
    Atomicity) at sign time — the caller passes ``expected_version`` and
    we compare it against the live version here. The helper first hydrates
    the durable store, then takes ``_GNC_LOCK`` for the cache read.
    """
    _ensure_db()
    with _GNC_LOCK:
        rec = _GNC_STORE.get(draft_id)
        return rec.version if rec is not None else None


def _reset_gnc_store_for_tests() -> None:
    """Clear the in-memory cache and durable test table."""
    global _DB_INITIALIZED
    with _GNC_LOCK:
        _GNC_STORE.clear()
    _DB_INITIALIZED = False
    try:
        with _db_conn() as conn:
            conn.execute("DELETE FROM gnc_records")
    except Exception:  # allow-silent-except: test-only teardown before schema
        pass


def _simulate_restart_for_tests() -> None:
    """Drop only RAM state, then replay the durable GNC store."""
    global _DB_INITIALIZED
    with _GNC_LOCK:
        _GNC_STORE.clear()
    _DB_INITIALIZED = False
    _ensure_db()


@router.post(
    "/drafts",
    response_model=GncRecord,
    response_model_by_alias=True,
    status_code=201,
)
def create_gnc_draft(
    payload: Dict[str, Any],
    actor: str = Depends(current_user),
) -> GncRecord:
    """Create a fresh GNC draft record.

    The caller is the owner. ``createdAt`` and ``lastEditedAt`` are
    stamped here so the wire format is always self-consistent.
    """
    _ensure_db()
    now = _gnc_now()
    record = GncRecord(
        id=str(uuid.uuid4()),
        owner_actor=actor,
        draft=payload,
        created_at=now,
        last_edited_at=now,
    )
    with _GNC_LOCK:
        _persist(record)
        _GNC_STORE[record.id] = record
    return record.model_copy(deep=True)


@router.get(
    "/drafts/{draft_id}",
    response_model=GncRecord,
    response_model_by_alias=True,
)
def get_gnc_draft(draft_id: str) -> GncRecord:
    """Fetch a GNC draft record by id."""
    _ensure_db()
    with _GNC_LOCK:
        rec = _GNC_STORE.get(draft_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"gnc draft '{draft_id}' not found"
        )
    return rec.model_copy(deep=True)


@router.patch(
    "/drafts/{draft_id}",
    response_model=GncRecord,
    response_model_by_alias=True,
)
def patch_gnc_draft(
    draft_id: str,
    patch: Dict[str, Any],
    actor: str = Depends(current_user),
    if_match: Optional[str] = Header(
        None,
        alias="If-Match",
        description=(
            "Rule #71 (Mutation Concurrency) optimistic concurrency guard. "
            "When provided, the server rejects the PATCH with HTTP 409 if "
            "the stored draft's version no longer matches — protecting "
            "against concurrent edits from multiple tabs/sessions."
        ),
    ),
) -> GncRecord:
    """Merge a partial draft into the stored record.

    Refuses to touch a signed draft (409). Bumps ``version``.
    """
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(
            status_code=400, detail="patch body must be a non-empty object"
        )

    _ensure_db()
    with _GNC_LOCK:
        rec = _GNC_STORE.get(draft_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"gnc draft '{draft_id}' not found"
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail="gnc draft is signed and frozen; create a new draft instead",
            )

        # Rule #71 (Mutation Concurrency Discipline) — OCC guard.
        if if_match is not None:
            try:
                expected = int(if_match.strip().strip('"'))
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail="If-Match must be an integer version (Rule #71 OCC guard)",
                )
            if expected < 1:
                raise HTTPException(
                    status_code=400,
                    detail="If-Match version must be >= 1",
                )
            if expected < rec.version:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": (
                            "patch blocked: draft version mismatch "
                            "(concurrent edit detected)"
                        ),
                        "reason": (
                            f"client expected version {expected}, server "
                            f"has {rec.version} — refetch the draft to "
                            f"see the latest changes, then re-apply your "
                            f"edits."
                        ),
                        "rule": "Rule #71 — Mutation Concurrency Discipline",
                        "stored_version": rec.version,
                        "expected_version": expected,
                    },
                )

        candidate = rec.model_copy(deep=True)
        base = dict(candidate.draft)
        _deep_merge(base, patch)
        candidate.draft = base
        candidate.version = rec.version + 1
        candidate.last_edited_at = _gnc_now()
        _persist(candidate)
        _GNC_STORE[draft_id] = candidate
        snapshot = candidate.model_copy(deep=True)

    return snapshot


# ---------------------------------------------------------------------------
# Plan §E.2 (J-MARGINS-MIGRATE) — Jackson §VII stability-margin sign gate
# ---------------------------------------------------------------------------

_MARGIN_GATE_GM_FLOOR_DB = 6.0    # Jackson §VII (matches design_tools floors)
_MARGIN_GATE_PM_FLOOR_DEG = 30.0


def control_params_from_draft_control(control: Dict[str, Any]):
    """Map the UI ``GncDraft`` camelCase control spec → the run-wire
    ``schemas.ControlParams`` fields the margin sweep consumes
    (``controls_design._open_loop_for_backend``).

    Only the gain fields that shape the linearised pitch loop are
    mapped — saturations/clamps do not enter a small-signal margin
    analysis. Unknown/absent fields fall through to the C++ canonical
    defaults inside the sweep, exactly like the run wire does
    (Rule #100/#101 — same vocabulary, no parallel gain names).
    """
    from .schemas import ControlParams  # noqa: PLC0415 (heavy import)

    def _blk(name: str) -> Dict[str, Any]:
        v = control.get(name)
        return v if isinstance(v, dict) else {}

    gains = _blk("gains")
    per = _blk("perAxisGains")
    att = _blk("attitudeLoop")
    rate = _blk("rateLoop")
    tl = _blk("threeLoop")
    smc = _blk("smc")
    wire = {
        # broadcast PID triple + pitch-axis overrides
        "pid_kp": gains.get("kp"),
        "pid_ki": gains.get("ki"),
        "pid_kd": gains.get("kd"),
        "kp_pitch": per.get("kpPitch"),
        "ki_pitch": per.get("kiPitch"),
        "kd_pitch": per.get("kdPitch"),
        # cascade outer attitude loop + inner-rate filter
        "k_att_pitch": att.get("kAttPitch"),
        "k_att_i_pitch": att.get("kAttIPitch"),
        "att_integrator_leak_hz": att.get("attIntegratorLeakHz"),
        "omega_lpf_alpha": rate.get("omegaLpfAlpha"),
        "omega_lpf_cutoff_hz": rate.get("omegaLpfCutoffHz"),
        # three-loop autopilot
        "three_loop_k_a": tl.get("kA"),
        "three_loop_k_q": tl.get("kQ"),
        "three_loop_k_d": tl.get("kD"),
        "three_loop_k_i_a": tl.get("kIA"),
        "three_loop_t_a": tl.get("tA"),
        # LQR / linear-MPC / SDRE weights
        "lqr_q_diag": control.get("lqrQDiag"),
        "lqr_r_diag": control.get("lqrRDiag"),
        "sdre_q_attitude": control.get("sdreQAttitude"),
        "sdre_q_rate": control.get("sdreQRate"),
        "sdre_r_control": control.get("sdreRControl"),
        # SMC boundary-layer slopes
        "smc_k_pitch": smc.get("kPitch"),
        "smc_phi_pitch": smc.get("phiPitch"),
        "smc_eta": smc.get("eta"),
    }
    return ControlParams(**{k: v for k, v in wire.items() if v is not None})


def _margin_gate_for_sign(
    draft: Dict[str, Any], vehicle_preset_id: Optional[str]
) -> Dict[str, Any]:
    """Evaluate the Jackson §VII margin gate for a draft about to be signed.

    Returns the gate record to persist on the signed ``GncRecord``
    (``{"status": "passed" | "waived", ...}``) or raises an
    ``HTTPException`` refusing the sign:

    * 409 — margins below the floors, detail names the failing point
      (Mach / altitude / GM / PM — Rule #50 content-awareness).
    * 422 — the lineage preset cannot be linearised / gains invalid
      (Rule #76 existence check at sign time).
    * 503 — design bindings unavailable.
    """
    control = draft.get("control")
    backend = control.get("backend") if isinstance(control, dict) else None

    if draft.get("gncMode") == "fused-reserve":
        # The FRG owns guidance, feedback, and direct-fin allocation as one
        # merged controller. The separated-stack lineariser below cannot
        # represent that loop; record the precise model limitation rather than
        # mislabelling the reference as having no control.
        return {
            "status": "waived",
            "reason": "fused-reserve-merged-controller",
            "control_backend": "fused-reserve",
            "notes": [
                "the Fused Reserve merged controller is outside the "
                "separated-stack Jackson margin lineariser; its catalog "
                "campaign and FRG verification evidence govern this seal",
            ],
        }

    if backend is None:
        # Draft carries no control section at all (legacy / partial
        # drafts are signable free-form) — nothing to linearise.
        return {
            "status": "waived",
            "reason": "no-control-section",
            "control_backend": None,
            "notes": [
                "the draft has no control section — no feedback loop to "
                "evaluate; gate skipped with this recorded waiver",
            ],
        }
    if backend == "passthrough":
        # Ballistic / no-control vehicle: no feedback loop ⇒ GM/PM are
        # mathematically undefined. Waive, never block (Rule #17) —
        # precedent MOCK_DEBT::acceptance-waiver-passthrough-no-control.
        return {
            "status": "waived",
            "reason": "passthrough-no-feedback-loop",
            "control_backend": backend,
            "notes": [
                "stability margins are undefined for an open-loop "
                "(passthrough / no-control) configuration — gate waived "
                "(Rule #17; precedent MOCK_DEBT::"
                "acceptance-waiver-passthrough-no-control)",
            ],
        }
    if backend == "dynamic-inversion":
        # INDI has no faithful continuous-time linearisation yet — a
        # wrong margin number is worse than an honest waiver
        # (Rule #34/#36). Approve with an explicit tag, no silent block.
        return {
            "status": "waived",
            "reason": "approximate-linearization",
            "control_backend": backend,
            "notes": [
                "dynamic-inversion (INDI) has no faithful continuous-"
                "time linearisation — margins not evaluated; signed with "
                "the approximate-linearization tag (Rule #34; MOCK_DEBT::"
                "margins-indi-discrete-linearization)",
            ],
        }
    if not vehicle_preset_id and backend == "lqr":
        raise HTTPException(
            status_code=422,
            detail=(
                "sign margin gate: LQR requires vehiclePresetId so the "
                "sealed JGTB v2 vehicle identity and live design sources "
                "can be verified"),
        )
    if not vehicle_preset_id:
        # No catalog lineage supplied (scratch vehicle / legacy client):
        # the sweep has no airframe to linearise. Record the skip
        # explicitly — honest absence, not a silent pass.
        return {
            "status": "waived",
            "reason": "no-vehicle-lineage",
            "control_backend": backend,
            "notes": [
                "no vehicle catalog lineage supplied with the sign "
                "request — the margin sweep needs a preset airframe to "
                "linearise; gate skipped with this recorded waiver",
            ],
        }

    try:
        params = control_params_from_draft_control(control)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                "sign margin gate: the draft's control gains are not "
                f"valid run-wire ControlParams: {exc}"
            ),
        )

    from . import controls_design  # noqa: PLC0415 (heavy import)

    lqr_blob: Optional[bytes] = None
    lqr_artifact_evidence: Dict[str, Any] = {}
    if backend == "lqr":
        # Flight supports LQR only as a catalog-bound packed schedule.  A
        # static design-point gain cannot be signed and later substituted by
        # a Mach×altitude table on the board.
        schedule_enabled = control.get(
            "gainScheduleEnabled", control.get("gain_schedule_enabled"))
        if schedule_enabled is not True:
            raise HTTPException(
                status_code=422,
                detail=(
                    "sign margin gate: LQR flight configuration requires "
                    "gainScheduleEnabled=true and an exact JGTB v2 artifact; "
                    "a static LQR gain is not a board-executable contract"),
            )
        from . import gain_schedule_loader as _gsl  # noqa: PLC0415
        rocket_dir = _gsl.rocket_directory(vehicle_preset_id)
        table_path = rocket_dir / "gain_table.bin" if rocket_dir else None
        if table_path is None or not table_path.is_file():
            raise HTTPException(
                status_code=422,
                detail=(f"sign margin gate: scheduled LQR for "
                        f"'{vehicle_preset_id}' has no gain_table.bin JGTB v2"),
            )
        try:
            import hashlib  # noqa: PLC0415
            lqr_blob = table_path.read_bytes()
            artifact = _gsl.decode_lqr_artifact(lqr_blob, path=table_path)
            if artifact.vehicle_id != vehicle_preset_id:
                raise ValueError(
                    f"artifact vehicle_id {artifact.vehicle_id!r} != "
                    f"lineage {vehicle_preset_id!r}")
            live_source_sha = controls_design.lqr_design_source_sha256(
                vehicle_preset_id)
            if artifact.design_source_sha256 != live_source_sha:
                raise ValueError(
                    "artifact design_source_sha256 is stale relative to the "
                    "vehicle/aero/atmosphere sources")
            lqr_artifact_evidence = {
                # Canonical FlightGncPackage binding.  These four fields are
                # the complete board-facing identity of the exact table that
                # passed the sign-time sweep; release compilation copies them
                # from this signed evidence and accepts no manual substitute.
                "format": "jgtb",
                "sha256": hashlib.sha256(lqr_blob).hexdigest(),
                "byte_length": len(lqr_blob),
                "design_dt_s": artifact.design_dt_s,
                # The remaining fields are sign-time provenance/evidence and
                # deliberately do not cross into the compact board binding.
                "design_source_sha256": artifact.design_source_sha256,
                "vehicle_id": artifact.vehicle_id,
                "design_delta_max_rad": artifact.design_delta_max_rad,
                "include_aero_stiffness": artifact.include_aero_stiffness,
                "mach_count": artifact.mach_count,
                "altitude_count": artifact.altitude_count,
                "verification_mach_count": 2 * artifact.mach_count - 1,
                "verification_altitude_count": 2 * artifact.altitude_count - 1,
            }
        except (OSError, ValueError, _gsl.GainScheduleLoadError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"sign margin gate: LQR execution artifact rejected: {exc}",
            ) from exc

    try:
        result = controls_design.vehicle_stability_sweep(
            vehicle_preset_id, backend, params,
            lqr_gain_table_bytes=lqr_blob)
    except (KeyError, FileNotFoundError) as exc:
        # Rule #76 — existence check at sign time: the named lineage
        # preset must actually be linearisable.
        raise HTTPException(
            status_code=422,
            detail=(
                f"sign margin gate: vehicle preset '{vehicle_preset_id}' "
                f"cannot be linearised: {exc}"
            ),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"sign margin gate: {exc}",
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"sign margin gate: design bindings unavailable: {exc}"
            ),
        )

    gm_ok = (
        result.worst_gm_db is None
        or result.worst_gm_db >= _MARGIN_GATE_GM_FLOOR_DB
    )
    pm_ok = (
        result.worst_pm_deg is None
        or result.worst_pm_deg >= _MARGIN_GATE_PM_FLOOR_DEG
    )
    if not (gm_ok and pm_ok):
        # Rule #50 — name the failing point, not a generic "margins
        # failed".
        failing: List[str] = []
        if not gm_ok:
            failing.append(
                f"GM {result.worst_gm_db:.2f} dB < "
                f"{_MARGIN_GATE_GM_FLOOR_DB:.1f} dB at Mach "
                f"{result.worst_gm_mach:.2f} / "
                f"{result.worst_gm_altitude_m:.0f} m"
            )
        if not pm_ok:
            failing.append(
                f"PM {result.worst_pm_deg:.2f}° < "
                f"{_MARGIN_GATE_PM_FLOOR_DEG:.1f}° at Mach "
                f"{result.worst_pm_mach:.2f} / "
                f"{result.worst_pm_altitude_m:.0f} m"
            )
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "sign blocked: stability margins below the Jackson "
                    "§VII floors — " + "; ".join(failing)
                ),
                "rule": (
                    "Rule #50 — Workflow Gate Content-Awareness "
                    "(plan §E.2 margin gate, Rule #76 server-side)"
                ),
                "vehicle_preset_id": vehicle_preset_id,
                "control_backend": backend,
                "worst_gm": (
                    {
                        "mach": result.worst_gm_mach,
                        "altitude_m": result.worst_gm_altitude_m,
                        "gm_db": result.worst_gm_db,
                    }
                    if result.worst_gm_db is not None else None
                ),
                "worst_pm": (
                    {
                        "mach": result.worst_pm_mach,
                        "altitude_m": result.worst_pm_altitude_m,
                        "pm_deg": result.worst_pm_deg,
                    }
                    if result.worst_pm_deg is not None else None
                ),
                "required_gm_db": _MARGIN_GATE_GM_FLOOR_DB,
                "required_pm_deg": _MARGIN_GATE_PM_FLOOR_DEG,
                "notes": result.notes,
            },
        )

    return {
        "status": "passed",
        "vehicle_preset_id": vehicle_preset_id,
        "control_backend": backend,
        "worst_gm_db": result.worst_gm_db,
        "worst_gm_mach": result.worst_gm_mach,
        "worst_gm_altitude_m": result.worst_gm_altitude_m,
        "worst_pm_deg": result.worst_pm_deg,
        "worst_pm_mach": result.worst_pm_mach,
        "worst_pm_altitude_m": result.worst_pm_altitude_m,
        "required_gm_db": _MARGIN_GATE_GM_FLOOR_DB,
        "required_pm_deg": _MARGIN_GATE_PM_FLOOR_DEG,
        "points_swept": len(result.points),
        "execution_artifact": lqr_artifact_evidence or None,
        "notes": list(result.notes),
    }


def canonical_gnc_signature_bytes(
    draft: Dict[str, Any], margin_gate: Optional[Dict[str, Any]],
) -> bytes:
    """Canonical sealed GNC payload, including evaluated execution evidence."""
    import json
    return json.dumps(
        {"draft": draft, "sign_margin_gate": margin_gate},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")


def _validate_discrete_commands_for_sign(
    draft: Dict[str, Any], vehicle_stage_count: Optional[int] = None,
) -> None:
    """Seal only a complete, typed logical stage-command design."""
    raw = draft.get("discreteCommands")
    if not isinstance(raw, dict):
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "gnc_discrete_commands_missing",
                "message": (
                    "GNC sign blocked: review logical stage separation and "
                    "next-stage ignition commands first."
                ),
            },
        )
    try:
        commands = GncDiscreteCommandsConfig.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "gnc_discrete_commands_invalid",
                "message": "GNC sign blocked: discrete commands are invalid.",
                "errors": exc.errors(),
            },
        ) from exc
    if vehicle_stage_count is not None:
        expected_boundaries = max(0, vehicle_stage_count - 1)
        if len(commands.transitions) != expected_boundaries:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "gnc_discrete_commands_topology_mismatch",
                    "message": (
                        "GNC sign blocked: the reviewed Vehicle has "
                        f"{vehicle_stage_count} stages but the command design "
                        f"contains {len(commands.transitions)} boundaries; "
                        f"expected {expected_boundaries}. Re-sync topology "
                        "and review the generated boundaries before signing."
                    ),
                    "vehicle_stage_count": vehicle_stage_count,
                    "expected_boundaries": expected_boundaries,
                    "actual_boundaries": len(commands.transitions),
                },
            )


def _flight_package_qualification_from_draft(
    draft: Dict[str, Any],
) -> Dict[str, Any]:
    """Return validated qualification facts already present on the GNC draft.

    ``qualified_envelope`` is a derived qualification result, not an operator
    input and not a compile-screen fallback.  The sign endpoint therefore
    refuses to invent values.  A future qualification/verification authority
    may write ``flightPackageQualification`` onto the draft before sign; this
    gate only seals it after validating the shared FlightGncPackage schema.
    """

    import copy

    raw = draft.get("flightPackageQualification")
    if raw is None:
        raise HTTPException(
            409,
            detail={
                "reason": "gnc_qualification_context_missing",
                "message": (
                    "GNC sign blocked: no derived flight-package "
                    "qualification context is attached to this draft. Run the "
                    "GNC qualification/verification flow first; sign will not "
                    "invent qualified_envelope or derived_runtime_models."
                ),
            },
        )
    try:
        from .flight_packages import SignedGncQualificationContext

        context = SignedGncQualificationContext.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            409,
            detail={
                "reason": "gnc_qualification_context_invalid",
                "message": (
                    "GNC sign blocked: attached flight-package qualification "
                    "context is malformed."
                ),
                "issues": [
                    {
                        "loc": [str(part) for part in issue["loc"]],
                        "msg": issue["msg"],
                    }
                    for issue in exc.errors()
                ],
            },
        ) from exc
    return copy.deepcopy(context.model_dump())


def _draft_with_validated_flight_package_qualification(
    draft: Dict[str, Any],
) -> Dict[str, Any]:
    """Return the exact draft bytes to seal for FlightGncPackage release."""

    import copy

    sealed = copy.deepcopy(draft)
    sealed["flightPackageQualification"] = (
        _flight_package_qualification_from_draft(sealed)
    )
    return sealed


@router.post(
    "/drafts/{draft_id}/sign",
    response_model=GncRecord,
    response_model_by_alias=True,
)
def sign_gnc_draft(
    draft_id: str,
    body: GncSignRequest,
    actor: str = Depends(current_user),
) -> GncRecord:
    """Freeze a GNC draft and compute its canonical hash.

    On success:
      * ``signedAt`` / ``signedBy`` / ``signedHash`` are populated.
      * ``signMarginGate`` records the Jackson §VII gate outcome.
      * Subsequent PATCH calls return 409.

    Rule #70 (Workflow Atomicity) — if ``expected_version`` is provided
    and lower than the stored version, the sign is refused with 409
    (concurrent edit detected). This is the server-side gate that
    prevents a stale snapshot from being sealed.

    Plan §E.2 (J-MARGINS-MIGRATE) — before sealing, the Jackson §VII
    stability-margin gate runs server-side (Rule #76): worst GM < 6 dB
    or worst PM < 30° across the vehicle's Mach sweep refuses the sign
    with a 409 that names the failing point (Rule #50). Passthrough /
    INDI / missing lineage are waived explicitly, never silently.
    """
    import hashlib

    # Phase 1 — validate + snapshot under the lock (cheap).
    _ensure_db()
    with _GNC_LOCK:
        rec = _GNC_STORE.get(draft_id)
        if rec is None:
            raise HTTPException(
                status_code=404,
                detail=f"gnc draft '{draft_id}' not found",
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail="gnc draft is already signed",
            )

        # Rule #70 (Workflow Atomicity Discipline) — OCC guard.
        if (
            body.expected_version is not None
            and body.expected_version < rec.version
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "sign blocked: draft version mismatch "
                        "(concurrent edit detected)"
                    ),
                    "reason": (
                        f"client expected version {body.expected_version}, "
                        f"server has {rec.version} — reload to pick up the "
                        f"latest, review the new state, then sign again."
                    ),
                    "rule": "Rule #70 — Workflow Atomicity Discipline",
                    "stored_version": rec.version,
                    "expected_version": body.expected_version,
                },
            )
        draft_snapshot = dict(rec.draft)
        version_at_gate = rec.version

    # Phase 2 — Jackson §VII margin gate OUTSIDE the lock (the sweep
    # linearises the vehicle across its Mach grid; holding the store
    # lock for that would starve unrelated GNC requests). May raise
    # 409/422/503 — the draft stays unsigned in that case.
    _validate_discrete_commands_for_sign(
        draft_snapshot, body.vehicle_stage_count,
    )
    margin_gate = _margin_gate_for_sign(
        draft_snapshot, body.vehicle_preset_id)

    # Phase 3 — re-verify + seal. If the draft changed while the gate
    # ran, the gate verdict applies to stale bytes → refuse (Rule #70).
    with _GNC_LOCK:
        rec = _GNC_STORE.get(draft_id)
        if rec is None:
            raise HTTPException(
                status_code=404,
                detail=f"gnc draft '{draft_id}' not found",
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail="gnc draft is already signed",
            )
        if rec.version != version_at_gate:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "sign blocked: draft edited while the margin "
                        "gate was evaluating (concurrent edit detected)"
                    ),
                    "reason": (
                        f"gate evaluated version {version_at_gate}, server "
                        f"now has {rec.version} — review the new state, "
                        f"then sign again."
                    ),
                    "rule": "Rule #70 — Workflow Atomicity Discipline",
                    "stored_version": rec.version,
                    "expected_version": version_at_gate,
                },
            )

        # Bind the exact evaluated controller artifact + margin evidence +
        # FlightGncPackage qualification context into the same seal.  Hashing
        # only the authored draft allowed later release compile to find an
        # unqualified signed record with no safe fallback.
        signed_draft = _draft_with_validated_flight_package_qualification(
            rec.draft)
        signed_hash = hashlib.sha256(
            canonical_gnc_signature_bytes(
                signed_draft, margin_gate)).hexdigest()

        candidate = rec.model_copy(deep=True)
        candidate.draft = signed_draft
        candidate.signed_at = _gnc_now()
        candidate.signed_by = actor
        candidate.signed_hash = signed_hash
        candidate.sign_margin_gate = margin_gate
        _persist(candidate)
        _GNC_STORE[draft_id] = candidate
        snapshot = candidate.model_copy(deep=True)

    # Audit row — outside the lock so a slow signer can't stall PATCH/GET
    # (mirrors the vehicle/mission sign flow exactly — Rule #3, Backend =
    # SoT for DAL >= B). Defense-in-depth: the ApprovalGate also submits
    # an `approve` row via POST /api/approvals, but sealing the draft here
    # must leave its OWN durable ledger anchor so a sealed-but-unapproved
    # draft (if the separate approval call fails) is never audit-less.
    audit.append_internal(
        actor=actor,
        stageId="gnc",
        pageNumber="3.7",
        action="approve",
        summary=body.summary or f"GNC draft {draft_id[:8]}\u2026 signed",
        artifactHash=signed_hash,
        notes=f"gnc_draft_id={draft_id} version={version_at_gate}",
    )
    return snapshot
