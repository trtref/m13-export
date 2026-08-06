"""R3.2.4 — Algorithm Registry endpoints (dynamic, from C++ registry).

Replaces the static ``algorithms_meta.py`` catalog with live queries
to the C++ ``AlgorithmRegistry<T>`` singletons via pybind11 bindings.

The UI discovers algorithms dynamically:
  GET /api/algorithms/list?kind=guidance
  GET /api/algorithms/list?kind=guidance&capabilities=seeker,tvc
  GET /api/algorithms/schema/{kind}/{id}
  GET /api/algorithms/sizes

Rule #3 (Pluginization): NO hardcoded if-else. All discovery flows
through the C++ registry → pybind11 → this endpoint → UI.

@req SR-GNC-007 Backends advertised in the UI must be backed by C++ classes
@req SR-UX-100  Every backend entry surfaces an explicit availability_status
@req SR-GUI-REF-CONTRACT-001 Guidance semantics come from the live law registry
@req SR-GUI-REF-CONTRACT-002 Guidance/controller domain compatibility is explicit
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .actuator_realization import allocation_realization_spec
from .gnc_config import CHAIN_CHILD_BACKENDS
from .gnc_factories import (
    CONTROL_NON_RUNNABLE_REASON,
    FLIGHT_RUNNABLE_NAVIGATION_BACKENDS,
    NAV_NON_RUNNABLE_REASON,
    RUNNABLE_CONTROL_BACKENDS,
    RUNNABLE_NAVIGATION_BACKENDS,
)

# Import the C++ binding.
#
# NOTE: use ``import jihad_py`` (top-level extension module), not
# ``from m13_py import jihad_py``. The latter may trigger a *second* load
# attempt of the same pybind extension under ``m13_py.jihad_py``, which
# leads to duplicate type registration ("type X is already registered") and
# teardown-time ``free(): invalid pointer`` aborts.
try:
    import jihad_py
    _HAS_REGISTRY = hasattr(jihad_py, "algorithms")
except ImportError:
    _HAS_REGISTRY = False


router = APIRouter(prefix="/api/algorithms", tags=["algorithms-registry"])


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class AlgorithmEntry(BaseModel):
    """One registered algorithm with full metadata."""
    model_config = ConfigDict(extra="forbid")

    id: str
    display_name: str
    description: str
    reference: str
    dal: str
    availability: str
    required_capabilities: List[str]
    applicable_phases: List[str]
    param_schema: Dict[str, Any]
    runnable: bool = True
    reason: Optional[str] = None
    flight_runnable: Optional[bool] = None
    chain_child: bool = False
    guidance_possible_output_domains: List[str] = Field(default_factory=list)
    guidance_output_composition: Optional[str] = None
    guidance_default_output_domains: List[str] = Field(default_factory=list)
    guidance_default_output_composition: Optional[str] = None
    guidance_reference_output_domains: List[str] = Field(default_factory=list)
    guidance_default_reference_output_domains: List[str] = Field(default_factory=list)
    guidance_reference_role: Optional[str] = None
    guidance_reference_epoch: Optional[str] = None
    guidance_preactivation_policy: Optional[str] = None
    guidance_reset_policy: Optional[str] = None
    guidance_required_inputs: List[str] = Field(default_factory=list)
    normative_quantities: List[str] = Field(default_factory=list)
    # Controller-side half of the guidance-law I/O contract. These are
    # intentionally separate from the guidance-law fields above: a law says
    # what it can emit, while a controller says what it can consume.  The
    # ordered priority is used only to resolve an ``alternatives`` output; it
    # must never silently reinterpret a ``compound`` output as an alternative.
    control_guidance_input_domains: List[str] = Field(default_factory=list)
    control_guidance_input_priority: List[str] = Field(default_factory=list)
    control_default_guidance_input_domains: List[str] = Field(default_factory=list)
    control_guidance_compound_input_domains: List[str] = Field(
        default_factory=list
    )
    control_default_guidance_compound_input_domains: List[str] = Field(
        default_factory=list
    )
    # Allocation-only plant realization contract.  The legacy C++ registry
    # fallback must expose the same truth as /api/gnc/backends; otherwise the
    # UI changes safety semantics merely because the primary endpoint failed.
    allocation_configured_channels: List[str] = Field(default_factory=list)
    allocation_requires_rcs_model: bool = False
    allocation_passive: bool = False
    allocation_unavailable_reason: Optional[str] = None


class RegistrySizes(BaseModel):
    guidance: int
    control: int
    navigation: int
    allocation: int


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_VALID_KINDS = {"guidance", "control", "navigation", "allocation"}


# IMPORTANT — do *not* capture ``jihad_py.algorithms.<fn>`` references at
# module load time. Storing pybind callables in a module-level dict (or
# in a closure / lambda) makes the Python interpreter retain refs to the
# C++ extension's algorithm table for the entire process lifetime; at
# shutdown, the static destruction order of pybind11 modules vs the
# Python interpreter's module cleanup is non-deterministic and
# occasionally produces a ``free(): invalid pointer`` abort. The fix is
# to resolve a short-lived callable by name at call time.
def _list_for_kind(kind: str) -> list:
    method_names = {
        "guidance": "list_guidance",
        "control": "list_control",
        "navigation": "list_navigation",
        "allocation": "list_allocation",
    }
    method_name = method_names.get(kind)
    if method_name is None:
        raise ValueError(f"unknown kind: {kind}")
    return getattr(jihad_py.algorithms, method_name)()


def _filter_for_kind(kind: str, caps: list) -> list:
    if kind == "guidance":
        return jihad_py.algorithms.filter_guidance(caps)
    if kind == "control":
        return jihad_py.algorithms.filter_control(caps)
    if kind == "allocation":
        return jihad_py.algorithms.filter_allocation(caps)
    raise ValueError(f"filter not supported for kind: {kind}")


_FILTERABLE_KINDS = {"guidance", "control", "allocation"}


def _runtime_reach(kind: str, algorithm_id: str) -> tuple[bool, Optional[str]]:
    if kind == "navigation" and algorithm_id not in RUNNABLE_NAVIGATION_BACKENDS:
        return False, NAV_NON_RUNNABLE_REASON.get(
            algorithm_id,
            "Not a runnable real-time navigation backend in the simulator.",
        )
    if kind == "control" and algorithm_id not in RUNNABLE_CONTROL_BACKENDS:
        return False, CONTROL_NON_RUNNABLE_REASON.get(
            algorithm_id,
            "Not a runnable real-time control backend in the simulator.",
        )
    return True, None


def _raw_to_entries(kind: str, raw_list: list) -> List[AlgorithmEntry]:
    """Convert C++ binding dicts to Pydantic models."""
    entries: List[AlgorithmEntry] = []
    for r in raw_list:
        runnable, reason = _runtime_reach(kind, r["id"])
        allocation_spec = (
            allocation_realization_spec(r["id"])
            if kind == "allocation"
            else None
        )
        entries.append(AlgorithmEntry(
            id=r["id"],
            display_name=r["display_name"],
            description=r["description"],
            reference=r["reference"],
            dal=r["dal"],
            availability=r["availability"],
            required_capabilities=list(r["required_capabilities"]),
            applicable_phases=list(r["applicable_phases"]),
            param_schema=dict(r["param_schema"]) if r["param_schema"] else {},
            runnable=runnable,
            reason=reason,
            flight_runnable=(
                r["id"] in FLIGHT_RUNNABLE_NAVIGATION_BACKENDS
                if kind == "navigation"
                else None
            ),
            chain_child=(
                kind == "navigation" and r["id"] in CHAIN_CHILD_BACKENDS
            ),
            guidance_possible_output_domains=list(
                r.get("guidance_possible_output_domains", [])
            ),
            guidance_output_composition=r.get("guidance_output_composition"),
            guidance_default_output_domains=list(
                r.get("guidance_default_output_domains", [])
            ),
            guidance_default_output_composition=r.get(
                "guidance_default_output_composition"
            ),
            guidance_reference_output_domains=list(
                r.get("guidance_reference_output_domains", [])
            ),
            guidance_default_reference_output_domains=list(
                r.get("guidance_default_reference_output_domains", [])
            ),
            guidance_reference_role=r.get("guidance_reference_role"),
            guidance_reference_epoch=r.get("guidance_reference_epoch"),
            guidance_preactivation_policy=r.get(
                "guidance_preactivation_policy"
            ),
            guidance_reset_policy=r.get("guidance_reset_policy"),
            guidance_required_inputs=list(
                r.get("guidance_required_inputs", [])
            ),
            normative_quantities=list(r.get("normative_quantities", [])),
            control_guidance_input_domains=list(
                r.get("control_guidance_input_domains", [])
            ),
            control_guidance_input_priority=list(
                r.get("control_guidance_input_priority", [])
            ),
            control_default_guidance_input_domains=list(
                r.get("control_default_guidance_input_domains", [])
            ),
            control_guidance_compound_input_domains=list(
                r.get("control_guidance_compound_input_domains", [])
            ),
            control_default_guidance_compound_input_domains=list(
                r.get("control_default_guidance_compound_input_domains", [])
            ),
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
                allocation_spec.passive
                if allocation_spec is not None
                else False
            ),
            allocation_unavailable_reason=(
                allocation_spec.unavailable_reason
                if allocation_spec is not None
                else None
            ),
        ))
    return entries


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/list", response_model=List[AlgorithmEntry])
def list_algorithms(
    kind: str = Query(..., description="One of: guidance, control, navigation, allocation"),
    capabilities: Optional[str] = Query(
        None, description="Comma-separated capabilities to filter by (e.g. 'seeker,tvc')"
    ),
) -> List[AlgorithmEntry]:
    """List registered algorithms for a GNC kind.

    When ``capabilities`` is provided, only algorithms whose
    ``required_capabilities`` are a subset of the given set are returned.
    """
    if not _HAS_REGISTRY:
        raise HTTPException(status_code=503, detail="C++ algorithm registry not available")
    if kind not in _VALID_KINDS:
        raise HTTPException(status_code=422, detail=f"unknown kind: {kind}")

    if capabilities and kind in _FILTERABLE_KINDS:
        caps = [c.strip() for c in capabilities.split(",") if c.strip()]
        raw = _filter_for_kind(kind, caps)
    else:
        raw = _list_for_kind(kind)

    return _raw_to_entries(kind, raw)


@router.get("/schema/{kind}/{algorithm_id}")
def get_algorithm_schema(kind: str, algorithm_id: str) -> Dict[str, Any]:
    """Return the JSON Schema for a specific algorithm's config parameters."""
    if not _HAS_REGISTRY:
        raise HTTPException(status_code=503, detail="C++ algorithm registry not available")
    if kind not in _VALID_KINDS:
        raise HTTPException(status_code=422, detail=f"unknown kind: {kind}")
    try:
        return jihad_py.algorithms.get_schema(kind, algorithm_id)
    except RuntimeError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/sizes", response_model=RegistrySizes)
def registry_sizes() -> RegistrySizes:
    """Return the number of registered algorithms per kind."""
    if not _HAS_REGISTRY:
        raise HTTPException(status_code=503, detail="C++ algorithm registry not available")
    sizes = jihad_py.algorithms.registry_sizes()
    return RegistrySizes(
        guidance=sizes["guidance"],
        control=sizes["control"],
        navigation=sizes["navigation"],
        allocation=sizes["allocation"],
    )
