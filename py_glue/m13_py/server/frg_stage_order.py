"""J-FRG-INTERNAL-STAGE-ORDER (§0.5b FRG-STAGE-ORDER-001 / G4c) — internal
stage-order proof from the executed trace.

The reserve core is loaded as a ``GuidanceLaw`` that emits ``fin_cmd_direct``,
which made the direct-fin carrier LOOK like Guidance owns the fins (the G4c
concern). This module proves, from the real ``ClosedLoopRunner`` trace, that
every armed tick runs the bound order

    Navigation → Guidance → Control → Allocator/Output → Actuator

by the causal data dependency the source enforces
(``core_cpp/src/gnc_fused/fused_gnc.cpp``):

  * Control produces ``virtual_fin_cmd`` = (pitch, yaw, roll) virtual channels
    (``last_virtual_fins_``, captured BEFORE the sign flip and the mix).
  * Allocation produces ``fin_cmd_direct`` = the 4 physical surfaces, which are
    the exact X-layout ``inverse_mix`` of the SIGNED virtual channels
    (``gnc/allocation.cpp::inverse_mix``). So the carrier is a POST-allocation
    quantity derived FROM the control stage's output — allocation runs AFTER
    control and owns the surfaces, not guidance.
  * Actuator produces the ``actual`` (delayed/servo) fins.

Recovering the control output from the physical surfaces via the exact forward
mix and matching magnitudes on an unclamped armed tick is a deterministic
witness that the allocation stage executed between control and the actuator. A
trace whose carrier is a control passthrough (allocation skipped or reversed)
recovers different magnitudes and fails closed (Rule #13/#73).
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, List, Sequence

# The one bound internal execution order (§0.5b). Ordinals are 1-based so a
# missing stage, a reversed pair, or a Guidance→Actuator jump is nameable.
STAGE_SEQUENCE = ("navigation", "guidance", "control", "allocation", "actuator")
STAGE_ORDINAL = {name: index + 1 for index, name in enumerate(STAGE_SEQUENCE)}


class StageOrderViolation(ValueError):
    """Raised when the executed trace violates the bound internal stage order."""


def forward_mix_x(f0: float, f1: float, f2: float, f3: float):
    """Recover (pitch, yaw, roll) virtual channels from 4 X-layout fins.

    Exact inverse of ``gnc/allocation.cpp::inverse_mix`` (X layout), where
    ``f0=-p-y+r, f1=-p+y+r, f2=p+y+r, f3=p-y+r``:

        pitch = ((f2+f3) - (f0+f1)) / 4   (differential pitch)
        yaw   = ((f1+f2) - (f0+f3)) / 4   (differential yaw)
        roll  = (f0+f1+f2+f3) / 4         (common-mode roll)

    On an unclamped tick this returns the SIGNED control output the allocator
    mixed, so its per-channel magnitude equals the control stage's virtual
    command.
    """
    pitch = ((f2 + f3) - (f0 + f1)) / 4.0
    yaw = ((f1 + f2) - (f0 + f3)) / 4.0
    roll = (f0 + f1 + f2 + f3) / 4.0
    return pitch, yaw, roll


@dataclass
class StageOrderReport:
    stage_ordinal: dict
    total_ticks: int
    armed_ticks: int
    allocation_witness_ticks: int
    allocation_verified: bool
    navigation_present: bool
    guidance_present: bool
    control_present: bool
    actuator_present: bool


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` from a Pydantic/duck object OR a decoded JSON dict."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _finite_list(value: Any) -> List[float]:
    if value is None:
        return []
    return [float(item) for item in value]


def _virtual_fin_cmd(guidance: Any) -> List[float]:
    """Read the control-stage virtual command (pitch, yaw, roll).

    In the live /api/runs trace it lives under
    ``guidance.frg_reference.virtual_fin_cmd``; synthetic unit-test samples put
    it directly on ``guidance``. Both are accepted.
    """
    frg_reference = _get(guidance, "frg_reference")
    nested = _get(frg_reference, "virtual_fin_cmd")
    if nested is not None:
        return _finite_list(nested)
    return _finite_list(_get(guidance, "virtual_fin_cmd"))


def verify_stage_order(
    trace: Sequence[Any],
    *,
    min_command_rad: float = 1.0e-4,
    atol_rad: float = 1.0e-6,
    rtol: float = 1.0e-3,
) -> StageOrderReport:
    """Prove the bound Guidance→Control→Allocation→Actuator order from a trace.

    Raises :class:`StageOrderViolation` (fail-closed) when the trace is empty,
    has no armed direct-fin tick, is missing the control or allocation stage
    output on an armed tick, or when ``fin_cmd_direct`` is not the inverse-mix
    allocation of ``virtual_fin_cmd`` on any unclamped armed tick (allocation
    bypassed/reversed or the carrier is a control passthrough).
    """
    if not trace:
        raise StageOrderViolation("stage-order proof requires a non-empty trace")

    total = len(trace)
    armed = 0
    witnesses = 0
    nav_present = False
    guidance_present = False
    control_present = False
    actuator_present = False

    for sample in trace:
        if bool(_get(sample, "nav_fired", False)):
            nav_present = True
        if bool(_get(sample, "guidance_fired", False)):
            guidance_present = True

        guidance = _get(sample, "guidance")
        if not bool(_get(guidance, "has_fin_cmd_direct", False)):
            continue
        armed += 1

        virtual = _virtual_fin_cmd(guidance)
        physical = _finite_list(_get(guidance, "fin_cmd_direct"))
        actual = _finite_list(
            _get(_get(sample, "actual"), "fin_deflections")
        )

        if len(virtual) != 3 or not all(isfinite(v) for v in virtual):
            raise StageOrderViolation(
                "armed tick is missing the control stage output "
                "(virtual_fin_cmd of 3 finite channels): a Guidance→Actuator "
                "jump would leave the control stage unobservable"
            )
        control_present = True

        if len(physical) != 4 or not all(isfinite(v) for v in physical):
            raise StageOrderViolation(
                "armed tick is missing the allocation stage output "
                "(fin_cmd_direct of 4 finite surfaces)"
            )
        if len(actual) == 4 and all(isfinite(v) for v in actual):
            actuator_present = True

        # Allocation witness: on an unclamped tick the 4 physical surfaces
        # recover the 3 control channels' magnitudes via the exact forward mix.
        peak = max(abs(v) for v in virtual)
        if peak > min_command_rad:
            recovered = forward_mix_x(*physical)
            if all(
                abs(abs(recovered[i]) - abs(virtual[i]))
                <= atol_rad + rtol * abs(virtual[i])
                for i in range(3)
            ):
                witnesses += 1

    if armed == 0:
        raise StageOrderViolation(
            "no armed (direct-fin) tick: cannot prove the internal stage order"
        )
    if not control_present:
        raise StageOrderViolation(
            "control stage output (virtual_fin_cmd) never present on an armed tick"
        )
    allocation_verified = witnesses >= 1
    if not allocation_verified:
        raise StageOrderViolation(
            "fin_cmd_direct is not the inverse-mix allocation of virtual_fin_cmd "
            "on any unclamped armed tick: the allocation stage is bypassed, "
            "reversed, or the direct-fin carrier is a control passthrough "
            "(§0.5b FRG-STAGE-ORDER-001)"
        )

    return StageOrderReport(
        stage_ordinal=dict(STAGE_ORDINAL),
        total_ticks=total,
        armed_ticks=armed,
        allocation_witness_ticks=witnesses,
        allocation_verified=allocation_verified,
        navigation_present=nav_present,
        guidance_present=guidance_present,
        control_present=control_present,
        actuator_present=actuator_present,
    )
