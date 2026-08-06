"""Phase R3.0.2 — Algorithm metadata endpoint.

Surfaces the per-algorithm shipping status to the wizard so the UI
dropdowns can grey-out anything that has no live backend.

R3.15.6 migration (2026-05-10)
------------------------------
The catalog data **moved into** ``docs/system/MDB.yaml`` under the
``algorithms:`` section. This module is now a thin adapter that:

  * imports the codegen-frozen ``ALGORITHMS`` dict from ``m13_py.mdb``
  * exposes the same Pydantic ``BackendEntry`` shape via the same
    ``GET /api/gnc/backends/{kind}`` endpoint (zero behaviour change)

The previous static dict (``_GUIDANCE``, ``_CONTROL``, ...) is gone — to
add a new algorithm or change its availability, edit ``MDB.yaml`` and
re-run ``tools/mdb_codegen.py``. Both Python and C++ catalogs update
automatically.

Schema fields (subset of MDB AlgorithmMeta surfaced to the wizard):

  * ``value`` — engine-stable id (matches ``GuidanceBackend`` literal)
  * ``label`` — human-readable short name
  * ``availability`` — ``available | beta | experimental | deprecated``
  * ``phases`` — flight-phase whitelist (guidance only; empty for others)

Vaporware policy (.windsurfrules Rule #1)
-----------------------------------------
The MDB schema validator BANS ``availability == 'unavailable'`` — any
attempt to ship a grey-out placeholder fails ``mdb_codegen.py --check``.
This guarantee replaces the previous prose policy with a CI gate.

@req SR-UX-100   Every backend entry surfaces an explicit availability
@req SR-GNC-007  Backends advertised in the UI must be backed by C++
@req SR-MDB-007  Algorithm catalog moved to MDB.yaml (single source of truth)
"""
from __future__ import annotations

from typing import Dict, List, Literal, Mapping, Optional, Tuple

from fastapi import APIRouter, HTTPException
from pydantic import Field

from ._aliasing import StrictModel

from m13_py.mdb import ALGORITHMS, AlgorithmMeta
from .gnc_factories import (
    CONTROL_NON_RUNNABLE_REASON,
    FLIGHT_RUNNABLE_NAVIGATION_BACKENDS,
    NAV_NON_RUNNABLE_REASON,
    RUNNABLE_CONTROL_BACKENDS,
    RUNNABLE_NAVIGATION_BACKENDS,
    # Rule #16 transparency (J-R7.GUID-PLAN-ALIAS) — the SSOT for guidance ids
    # that are DESIGN-TIME PLANNERS remapped to a different runtime law (today
    # "lambert" → "passthrough": a Lambert transfer is solved offline in Stage
    # 2.6, so at runtime the unpowered ballistic coast applies NO active
    # steering). Surfacing it lets the Stage 3.3 picker show the remap INLINE,
    # not only in the tooltip — without a second copy of the map (Rule #23).
    _GUIDANCE_PLANNING_TO_RUNTIME,
    # J-APE design-regime SSOT — the {boost,midcourse,terminal} phases each law
    # was DESIGNED for (Zarchan/Bryson), consumed by the run-time advisory
    # `collect_misapplied_guidance_warnings`. This is DISTINCT from the MDB
    # `phases` field (the wizard-bucket {boost,coast,terminal} placement rule,
    # GUIDANCE_PHASE_COMPAT). Surfacing it as `design_phases` lets the Stage 3.3
    # per-segment misapplied-guidance advisory consume the EXACT same SSOT the
    # server warns on (Rule #14 parity / Rule #23) — the UI previously mixed the
    # two vocabularies (MDB coast ≠ law midcourse) and mis-flagged valid programs.
    LAW_APPLICABLE_PHASES,
)
from .gnc_config import CHAIN_CHILD_BACKENDS
# Rule #18 (actuator dimension) SSOT — the SAME gated dict the run-time
# guidance↔actuator warning uses (`collect_guidance_actuator_compatibility_
# warnings`), kept in sync with MDB.yaml::applicable_actuators by
# `tools/check_actuator_applicability.py`. Surfacing it here lets the Stage 3.3
# picker show the requirement BEFORE the run (closing the "only known after the
# run" gap) WITHOUT introducing a third copy of the requirement (Rule #23/#14).
from ._warnings import _GUIDANCE_REQUIRED_ACTUATOR
from .guidance_reference_contracts import (
    ControlGuidanceInputContract,
    GuidanceReferenceContract,
    control_contracts,
    contracts as guidance_reference_contracts,
)


router = APIRouter(prefix="/api/gnc/backends", tags=["gnc-backends"])


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


AvailabilityLiteral = Literal[
    "available",
    "beta",
    "experimental",
    "deprecated",
    "unavailable",
]

# Kinds the wizard asks about. Mirrors the four picker pages 3.2-3.5.
BackendKindLiteral = Literal["guidance", "control", "navigation", "allocation"]


class BackendEntry(StrictModel):
    """One row in the algorithm catalog.

    The shape is stable across kinds — guidance entries simply populate
    ``phases`` while control/nav/allocation leave it empty.
    """

    value: str
    label: str
    availability: AvailabilityLiteral
    # Per-phase whitelist; empty list ⇒ kind has no phase concept
    # (control / nav / allocation are global to the GNC stack). This is the
    # WIZARD-BUCKET placement vocabulary {boost,coast,terminal}
    # (gnc_config.GUIDANCE_PHASE_COMPAT) — where a law MAY be placed in a
    # per_phase map. NOT the design-regime advisory (see `design_phases`).
    phases: List[str] = Field(default_factory=list)
    # J-APE design-regime phases {boost,midcourse,terminal} — the phases each
    # guidance law was DESIGNED for (gnc_factories.LAW_APPLICABLE_PHASES, per
    # Zarchan/Bryson). Empty for non-guidance kinds AND for guidance laws with
    # no design-regime entry (e.g. the `lambert` planning alias, which remaps to
    # passthrough). This is the SSOT the run-time advisory
    # `collect_misapplied_guidance_warnings` consumes; surfacing it lets the
    # Stage 3.3 per-segment "misapplied guidance" warning use the EXACT same
    # data + vocabulary as the server (Rule #14 parity / Rule #23), instead of
    # the wizard-bucket `phases` (whose {coast} vocabulary can never match the
    # law-phase {midcourse}, which caused false positives on valid programs).
    design_phases: List[str] = Field(default_factory=list)
    # Runtime-reach (Rule #16 / GAP-1): ``availability`` answers "does a C++
    # class exist?" (vaporware policy). ``runnable`` answers the DIFFERENT
    # question "can this be the PRIMARY backend in the closed-loop run
    # pipeline?". A backend can be ``available`` (real class) yet ``runnable``
    # False (e.g. an offline smoother or a target tracker mis-listed as a nav
    # backend) — the wizard greys those out with ``reason`` so the operator
    # never picks something that 422s at /api/runs. Defaults to True so kinds
    # with no known reach-gap (and the legacy fallback path) behave as before.
    runnable: bool = True
    reason: Optional[str] = None
    # Execution-domain truth for navigation choices. ``None`` means the
    # concept does not apply to this algorithm kind. A simulation-runnable
    # estimator may still be rejected by the board/flight bake boundary.
    flight_runnable: Optional[bool] = None
    # Whether this navigation estimator is a legal child of the bounded
    # EstimatorChain composer (Rule #86). False for every non-navigation row.
    chain_child: bool = False
    # Rule #16 transparency (J-R7.GUID-PLAN-ALIAS) — the runtime law this entry
    # ACTUALLY runs as when it is a DESIGN-TIME PLANNING ALIAS (today only
    # "lambert" → "passthrough": the transfer is solved offline in Stage 2.9, so
    # the runtime coast applies no active steering). ``None`` when the law runs
    # as itself (the common case). The picker shows an inline "runs as X (plan)"
    # marker so the operator sees it on the page, not only in the tooltip.
    runtime_backend: Optional[str] = None
    # Rule #18 (actuator dimension) — guidance laws that REQUIRE a specific
    # actuator to physically realize their command (e.g. Bang-Bang RCS needs an
    # rcs/blended allocator for discrete thrusters). Empty ⇒ actuator-agnostic
    # (the common case: PN/APN/pursuit/pitch-program output a continuous command
    # any allocator realizes). Sourced from the gated `_GUIDANCE_REQUIRED_ACTUATOR`
    # so the Stage 3.3 picker can surface the requirement reactively against the
    # chosen allocator — the run still proceeds (sandbox), this is a visible HINT
    # before the run, not a hard block.
    applicable_actuators: List[str] = Field(default_factory=list)
    # Guidance command/reference contract, sourced from the executable C++
    # AlgorithmMetadata through guidance_reference_contracts.  The Stage 3
    # authoring surface uses the DEFAULT contract to decide whether a handoff
    # can crossfade or slew before it lets the operator select it.  Keeping the
    # fields on the primary MDB endpoint prevents the UI from silently falling
    # back to "unknown means compatible" while the run validator rejects the
    # same program (Rule #14 / Rule #23 / Rule #84).
    guidance_possible_output_domains: List[str] = Field(default_factory=list)
    guidance_output_composition: Optional[str] = None
    guidance_default_output_domains: List[str] = Field(default_factory=list)
    guidance_default_output_composition: Optional[str] = None
    guidance_reference_output_domains: List[str] = Field(default_factory=list)
    guidance_default_reference_output_domains: List[str] = Field(
        default_factory=list
    )
    guidance_reference_role: Optional[str] = None
    guidance_reference_epoch: Optional[str] = None
    guidance_preactivation_policy: Optional[str] = None
    guidance_reset_policy: Optional[str] = None
    guidance_required_inputs: List[str] = Field(default_factory=list)
    normative_quantities: List[str] = Field(default_factory=list)
    # Controller input contract from the same executable C++ metadata used by
    # RunRequest preflight.  The MDB endpoint is the UI's primary source, so
    # omitting these fields here makes its richer fallback more truthful than
    # the normal path and hides combinations such as PN-biased + INDI.
    control_guidance_input_domains: List[str] = Field(default_factory=list)
    control_guidance_input_priority: List[str] = Field(default_factory=list)
    control_default_guidance_input_domains: List[str] = Field(
        default_factory=list
    )
    control_guidance_compound_input_domains: List[str] = Field(
        default_factory=list
    )
    control_default_guidance_compound_input_domains: List[str] = Field(
        default_factory=list
    )
    # Allocation-only plant realization metadata.  A runnable allocator class
    # is not necessarily a physically consumed simulator channel (notably TVC).
    allocation_configured_channels: List[str] = Field(default_factory=list)
    allocation_requires_rcs_model: bool = False
    allocation_passive: bool = False
    allocation_unavailable_reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Catalog — derived from MDB.yaml (R3.15.6).
# ---------------------------------------------------------------------------
#
# The catalog is built once at import time from ``m13_py.mdb.ALGORITHMS``,
# which itself is generated from ``docs/system/MDB.yaml`` by
# ``tools/mdb_codegen.py``. Both:
#
#   * the Vue wizard's per-page ``backendOptions`` array, and
#   * the server's ``GuidanceBackend`` Literal in ``gnc_config.py``,
#
# stay in sync with this dict via ``test_algorithms_meta.py`` plus the
# enum-codegen test ``test_taxonomy_codegen_idempotent.py``.
#
# Entries here MUST refer to a real C++ class (enforced by
# ``test_no_vaporware_in_ui.py`` plus ``mdb_codegen.py --check``).


def _runnable_for(kind: str, algo_id: str) -> Tuple[bool, Optional[str]]:
    """Whether ``algo_id`` can run as the PRIMARY backend for ``kind`` in the
    closed-loop run pipeline (Rule #16 runtime-reach).

    Navigation and control consume the exact runnable-set + reason maps owned
    by the runtime factory.  A catalogued design-time implementation can exist
    without being a primary ClosedLoopRunner backend; the UI must receive that
    distinction before the operator can select it (Rule #16 / Rule #84).
    """
    if kind == "navigation" and algo_id not in RUNNABLE_NAVIGATION_BACKENDS:
        return False, NAV_NON_RUNNABLE_REASON.get(
            algo_id,
            "Not a runnable real-time navigation backend in the simulator.",
        )
    if kind == "control" and algo_id not in RUNNABLE_CONTROL_BACKENDS:
        return False, CONTROL_NON_RUNNABLE_REASON.get(
            algo_id,
            "Not a runnable real-time control backend in the simulator.",
        )
    return True, None


def _algorithm_to_backend_entry(
    algo: AlgorithmMeta,
    guidance_contracts: Mapping[str, GuidanceReferenceContract],
    controller_contracts: Mapping[str, ControlGuidanceInputContract],
) -> BackendEntry:
    """Project an MDB ``AlgorithmMeta`` onto the wizard-facing schema."""
    runnable, reason = _runnable_for(algo.kind, algo.id)
    # Only guidance laws carry an actuator requirement today (the run-time map is
    # guidance-only). sorted() keeps the response deterministic (Rule #20).
    required_actuators = (
        sorted(_GUIDANCE_REQUIRED_ACTUATOR.get(algo.id, ()))
        if algo.kind == "guidance"
        else []
    )
    # Rule #16 transparency — a design-time planning alias's runtime law (e.g.
    # lambert → passthrough). None when the id runs as itself.
    runtime_backend = (
        _GUIDANCE_PLANNING_TO_RUNTIME.get(algo.id)
        if algo.kind == "guidance"
        else None
    )
    # J-APE design-regime phases (SSOT: LAW_APPLICABLE_PHASES). Guidance-only;
    # sorted() keeps the response deterministic (Rule #20). A law absent from the
    # registry (e.g. the `lambert` planning alias) ⇒ empty ⇒ the UI advisory does
    # not pre-judge it (mirrors the server's `.get(law_id) is None` skip).
    design_phases = (
        sorted(LAW_APPLICABLE_PHASES.get(algo.id, ()))
        if algo.kind == "guidance"
        else []
    )
    guidance_contract = (
        guidance_contracts.get(algo.id) if algo.kind == "guidance" else None
    )
    if algo.kind == "guidance" and guidance_contract is None:
        # Adding an MDB guidance law without executable command semantics must
        # make the catalog fail loudly.  Returning empty metadata here would
        # re-open the exact fail-open UI/runtime split this adapter guards.
        raise RuntimeError(
            f"MDB guidance algorithm {algo.id!r} has no executable "
            "guidance reference/output contract"
        )
    controller_contract = (
        controller_contracts.get(algo.id) if algo.kind == "control" else None
    )
    if algo.kind == "control" and controller_contract is None:
        raise RuntimeError(
            f"MDB control algorithm {algo.id!r} has no executable "
            "guidance-input contract"
        )

    possible_domains = (
        list(guidance_contract.possible_output_domains)
        if guidance_contract is not None
        else []
    )
    default_domains = (
        list(guidance_contract.default_output_domains)
        if guidance_contract is not None
        else []
    )
    reference_domains = (
        list(guidance_contract.default_reference_output_domains)
        if guidance_contract is not None
        else []
    )
    allocation_spec = None
    if algo.kind == "allocation":
        from .actuator_realization import allocation_realization_spec

        allocation_spec = allocation_realization_spec(algo.id)
    return BackendEntry(
        value=algo.id,
        label=algo.label,
        availability=algo.availability,  # type: ignore[arg-type]  # MDB validator banned 'unavailable'
        phases=list(algo.phases),
        design_phases=design_phases,
        runnable=runnable,
        reason=reason,
        flight_runnable=(
            algo.id in FLIGHT_RUNNABLE_NAVIGATION_BACKENDS
            if algo.kind == "navigation"
            else None
        ),
        chain_child=(
            algo.kind == "navigation" and algo.id in CHAIN_CHILD_BACKENDS
        ),
        runtime_backend=runtime_backend,
        applicable_actuators=required_actuators,
        allocation_configured_channels=(
            list(allocation_spec.configured_channels)
            if allocation_spec is not None
            else []
        ),
        allocation_requires_rcs_model=(
            allocation_spec.requires_rcs_model
            if allocation_spec is not None
            else False
        ),
        allocation_passive=(
            allocation_spec.passive if allocation_spec is not None else False
        ),
        allocation_unavailable_reason=(
            allocation_spec.unavailable_reason
            if allocation_spec is not None
            else None
        ),
        guidance_possible_output_domains=possible_domains,
        guidance_output_composition=(
            guidance_contract.possible_output_composition
            if guidance_contract is not None
            else None
        ),
        guidance_default_output_domains=default_domains,
        guidance_default_output_composition=(
            guidance_contract.default_output_composition
            if guidance_contract is not None
            else None
        ),
        guidance_reference_output_domains=reference_domains,
        guidance_default_reference_output_domains=reference_domains,
        guidance_reference_role=(
            guidance_contract.reference_role
            if guidance_contract is not None
            else None
        ),
        guidance_reference_epoch=(
            guidance_contract.reference_epoch
            if guidance_contract is not None
            else None
        ),
        guidance_preactivation_policy=(
            guidance_contract.preactivation_policy
            if guidance_contract is not None
            else None
        ),
        guidance_reset_policy=(
            guidance_contract.reset_policy
            if guidance_contract is not None
            else None
        ),
        guidance_required_inputs=(
            list(guidance_contract.required_inputs)
            if guidance_contract is not None
            else []
        ),
        normative_quantities=(
            list(guidance_contract.normative_quantities)
            if guidance_contract is not None
            else []
        ),
        control_guidance_input_domains=(
            list(controller_contract.possible_input_domains)
            if controller_contract is not None
            else []
        ),
        control_guidance_input_priority=(
            list(controller_contract.input_priority)
            if controller_contract is not None
            else []
        ),
        control_default_guidance_input_domains=(
            list(controller_contract.default_input_domains)
            if controller_contract is not None
            else []
        ),
        control_guidance_compound_input_domains=(
            list(controller_contract.possible_compound_input_domains)
            if controller_contract is not None
            else []
        ),
        control_default_guidance_compound_input_domains=(
            list(controller_contract.default_compound_input_domains)
            if controller_contract is not None
            else []
        ),
    )


def _build_catalog() -> Dict[str, List[BackendEntry]]:
    """Build the kind → [BackendEntry] map from MDB.

    Algorithms are emitted by codegen sorted by id; we group by kind here
    and preserve that order so test snapshots stay deterministic.
    """
    catalog: Dict[str, List[BackendEntry]] = {
        "guidance": [],
        "control": [],
        "navigation": [],
        "allocation": [],
    }
    # Resolve the executable registry once.  Re-reading it once per law would
    # duplicate validation work and could observe a mixed registry during an
    # extension upgrade.  One immutable snapshot keeps the endpoint atomic.
    guidance_contract_map = guidance_reference_contracts()
    controller_contract_map = control_contracts()
    # ``ALGORITHMS`` keys are sorted; iterating gives a stable order.
    for algo_id, algo in ALGORITHMS.items():
        kind = algo.kind
        if kind not in catalog:
            # Defensive: codegen schema validator already enforces this.
            raise RuntimeError(
                f"MDB algorithm {algo_id!r} has unknown kind {kind!r}"
            )
        catalog[kind].append(
            _algorithm_to_backend_entry(
                algo,
                guidance_contract_map,
                controller_contract_map,
            )
        )
    return catalog


_CATALOG: Dict[str, List[BackendEntry]] = _build_catalog()


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.get(
    "/{kind}",
    response_model=List[BackendEntry],
    response_model_by_alias=True,
)
def list_backends(kind: BackendKindLiteral) -> List[BackendEntry]:
    """Return the static catalog for ``kind``.

    The list is referentially transparent and contains no
    ``unavailable`` entries — those are removed from the source per the
    vaporware policy rather than shipped as grey-outs.

    The UI is allowed to cache this response for the wizard's lifetime;
    contents only change with a server deploy.
    """
    if kind not in _CATALOG:
        # FastAPI already validates the path Literal but we guard
        # explicitly so a future direct caller (without OpenAPI typing)
        # gets a clear 404 rather than a cryptic key-error 500.
        raise HTTPException(status_code=404, detail=f"unknown backend kind: {kind}")
    return list(_CATALOG[kind])


# ---------------------------------------------------------------------------
# Public helpers (used by tests + future R3.2 registry migration)
# ---------------------------------------------------------------------------


def get_catalog(kind: str) -> List[BackendEntry]:
    """Return a defensive copy of the catalog for ``kind``.

    Tests that need to assert the catalog contents call this helper
    rather than reaching into the private ``_CATALOG`` symbol.
    """
    if kind not in _CATALOG:
        raise KeyError(f"unknown backend kind: {kind}")
    return list(_CATALOG[kind])


def all_kinds() -> List[str]:
    """Catalog kinds — kept in sync with ``BackendKindLiteral``."""
    return list(_CATALOG.keys())
