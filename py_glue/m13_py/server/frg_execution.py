"""J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — execution-derived identity.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §2.3(11)/§3(G8a)/§4.4/§11.3
(``J-FRG-CLOSED-LOOP-BACKEND-PARITY``). Rule #73 (run-result identity binding),
Rule #89 (run↔display identity), Rule #13 (fail-loud), Rule #36 (honest
provenance).

The reserve mode must never be *claimed* just because it was *requested*. This
module derives a run's Fused Reserve execution identity from the real C++
``ClosedLoopRunner`` trace (which carries ``guidance_has_fin_cmd_direct`` per
tick) rather than echoing ``req.gnc_mode``. When guidance actually ran but the
FusedGnc core never owned the fins, the run fails fail-closed instead of
returning a misleading success.

The pure predicate ``requires_closed_loop`` is the single source both the REST
and WebSocket dispatch sites consult so a mode-only ``fused_reserve`` request
can never silently degrade to an open-loop run.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from fastapi import HTTPException

from .schemas import FrgExecution

# The one reserve-mode discriminator, shared by every dispatch/identity site.
FUSED_RESERVE_MODE = "fused_reserve"


def requires_closed_loop(req: Any) -> bool:
    """Return True when the request MUST build the closed-loop runner.

    Rule #73/#101: a mode-only ``gnc_mode='fused_reserve'`` request has no
    separated backends to key off, so this single predicate — consulted by both
    the REST ``gnc_specified`` and the WebSocket ``_explicit_gnc_ws`` gates —
    guarantees the reserve mode can never be accepted and then flown open-loop.
    """
    return getattr(req, "gnc_mode", None) == FUSED_RESERVE_MODE


def _canonical_sha256(model: dict[str, Any]) -> str:
    """Deterministic content hash (Rule #20/#67) — key-order independent."""
    return hashlib.sha256(
        json.dumps(model, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _model_json(value: Any) -> Any:
    """Dump a pydantic model to its canonical wire form, or None."""
    if value is None:
        return None
    dump = getattr(value, "model_dump", None)
    if dump is None:
        return value
    return dump(mode="json", by_alias=True)


def frg_config_hash(req: Any) -> str:
    """SHA-256 of the effective FRG config inputs fed to the core.

    Covers exactly what ``build_fused_reserve_config`` consumes: the catalog
    preset (its ``frg_gain_schedule``), the operator ``frg_params`` overrides,
    the launch latitude (the reserve law reconstructs body-relative-inertial
    rates from it), and the adopted mission reference package identity.
    """
    return _canonical_sha256(
        {
            "preset": getattr(req, "preset", None),
            "frg_params": _model_json(getattr(req, "frg_params", None)),
            "launch_latitude_deg": getattr(req, "launch_latitude_deg", None),
            "reference_package": _model_json(
                getattr(req, "guidance_reference_package", None)
            ),
        }
    )


def _enum_name(value: Any) -> Optional[str]:
    """pybind enum -> its bare value name ('DirectFin'), else str(value)."""
    if value is None:
        return None
    name = getattr(value, "name", None)
    return str(name) if name is not None else str(value)


def read_core_contract(
    guidance: Any,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """C++ instance read-back (§4.4) — identity from the object that ran.

    Returns ``(name, output_domain, output_composition)`` read directly off the
    executed guidance instance (``guidance.name`` + ``execution_contract()``),
    NOT off the request. For the reserve core this is
    ``('fused-reserve', 'DirectFin', 'Single')``. Missing/opaque instances
    yield ``None`` triplets so the caller can fail-closed.
    """
    if guidance is None:
        return None, None, None
    try:
        name = str(guidance.name)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        # pybind may report an absent/destroyed property as AttributeError or
        # RuntimeError.  Either means the executed core identity is not
        # verifiable; the caller converts this explicit None into a hard
        # authority mismatch for an active reserve run.
        name = None
    output_domain = None
    output_composition = None
    try:
        contract = guidance.execution_contract()
        output_domain = _enum_name(getattr(contract, "output_domain", None))
        output_composition = _enum_name(
            getattr(contract, "output_composition", None)
        )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        # Same fail-closed read-back contract as ``name`` above.  Do not catch
        # arbitrary failures: unexpected native faults must propagate loudly.
        output_domain = None
        output_composition = None
    return name, output_domain, output_composition


def build_frg_execution(
    req: Any, runner: Any, guidance: Any = None
) -> Optional[FrgExecution]:
    """Derive the Fused Reserve execution identity from the runner trace.

    Returns ``None`` on non-reserve runs (Rule #36 — no reserve mode, no
    block). On a reserve run the executed fields are proven from the trace:
    ``guidance_has_fin_cmd_direct`` on any tick means the FusedGnc core owned
    the fins (topology ``FusedDirectFin``). The C++ ``guidance`` instance is
    also read back (§4.4): its ``name`` + ``execution_contract()`` must declare
    fused-reserve DirectFin authority, and guidance that ran yet emitted no
    direct fin fails fail-closed (422, Rule #13/#73) rather than a false pass.
    """
    if not requires_closed_loop(req):
        return None

    trace = getattr(runner, "trace", None) if runner is not None else None
    verified = trace is not None

    direct_fin_count = 0
    guidance_fired_count = 0
    total = 0
    if verified:
        for sample in trace:
            total += 1
            if bool(getattr(sample, "guidance_fired", False)):
                guidance_fired_count += 1
            if bool(getattr(sample, "guidance_has_fin_cmd_direct", False)):
                direct_fin_count += 1

    has_direct = direct_fin_count > 0

    if not verified:
        executed_mode = "unknown"
        topology = "unknown"
        authority_owner = "unknown"
    elif has_direct:
        executed_mode = FUSED_RESERVE_MODE
        topology = "FusedDirectFin"
        authority_owner = "fused_gnc_core"
    else:
        # Verified trace with no direct fin on any tick. The fail-closed check
        # below already rejects the case where guidance actually ran, so this
        # branch is only reached when guidance never fired (a degenerate /
        # zero-length run): the reserve core produced no authority at all.
        executed_mode = "inactive"
        topology = "unknown"
        authority_owner = "none"

    # C++ instance read-back (§4.4): identity from the object that ran.
    core_name, core_output_domain, core_output_composition = read_core_contract(
        guidance
    )
    core_contract_verified = (
        core_name == "fused-reserve" and core_output_domain == "DirectFin"
    )

    # Fail-closed (Rule #73/§4.4): a fused_reserve run whose executed guidance
    # core does NOT declare fused-reserve DirectFin authority is a build /
    # dispatch defect — the wrong core ran. Only enforced when the instance is
    # available to read back (WS open-loop path passes none).
    if guidance is not None and not core_contract_verified:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "frg_execution_core_contract_mismatch",
                "message": (
                    "gnc_mode='fused_reserve' but the executed guidance core "
                    "did not declare fused-reserve DirectFin authority "
                    "(Rule #73/#89, §4.4 execution attestation)."
                ),
                "core_name": core_name,
                "core_output_domain": core_output_domain,
            },
        )

    # Fail-closed (Rule #13/#73/#89): the reserve mode was requested and
    # guidance actually ran, yet the FusedGnc core never produced a direct fin
    # on any tick — the reserve authority did not execute. Never return a
    # response that would let a display claim a reserve run that never happened.
    if verified and guidance_fired_count > 0 and not has_direct:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "frg_execution_authority_absent",
                "message": (
                    "gnc_mode='fused_reserve' was requested and guidance ran, "
                    "but the FusedGnc core never produced a direct-fin command; "
                    "the reserve authority did not execute (Rule #73/#89)."
                ),
                "requested_mode": FUSED_RESERVE_MODE,
                "gnc_sample_count": total,
                "guidance_fired_sample_count": guidance_fired_count,
                "direct_fin_sample_count": direct_fin_count,
            },
        )

    reference_package = getattr(req, "guidance_reference_package", None)
    reference_artifact_sha256 = (
        getattr(reference_package, "artifact_sha256", None)
        if reference_package is not None
        else None
    )

    return FrgExecution(
        requested_mode=getattr(req, "gnc_mode"),
        executed_mode=executed_mode,
        topology=topology,
        authority_owner=authority_owner,
        has_fin_cmd_direct=has_direct,
        direct_fin_sample_count=direct_fin_count,
        gnc_sample_count=total,
        verified_from_trace=verified,
        frg_config_hash=frg_config_hash(req),
        reference_package_artifact_sha256=reference_artifact_sha256,
        core_name=core_name,
        core_output_domain=core_output_domain,
        core_output_composition=core_output_composition,
        core_contract_verified=core_contract_verified,
    )
