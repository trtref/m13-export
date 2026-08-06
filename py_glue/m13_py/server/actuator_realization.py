"""Physical realization contract for closed-loop actuator allocators.

The allocator registry answers which command object can be constructed.  This
module answers the separate, safety-relevant question: which of those command
channels are actually consumed by the simulator plant.  It is intentionally
shared by catalog metadata, request preflight, and result provenance so those
three surfaces cannot disagree (Rules #16, #36, #84, #111).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional


RealizationStatus = Literal[
    "not_applicable",
    "passive",
    "fully_realized",
    "partially_realized",
    "unrealized",
]


@dataclass(frozen=True)
class AllocationRealizationSpec:
    configured_channels: tuple[str, ...]
    requires_rcs_model: bool = False
    passive: bool = False
    unavailable_reason: Optional[str] = None


@dataclass(frozen=True)
class AllocationRealization:
    status: RealizationStatus
    configured_channels: tuple[str, ...]
    plant_backed_channels: tuple[str, ...]
    unbacked_channels: tuple[str, ...]
    reason: Optional[str] = None


ALLOCATION_REALIZATION_SPECS: dict[str, AllocationRealizationSpec] = {
    "ballistic-passthrough": AllocationRealizationSpec((), passive=True),
    "fins": AllocationRealizationSpec(("fins",)),
    # TVCAllocator emits a gimbal command, but Simulator does not currently
    # apply that command to thrust direction/moment.  Advertising it as a
    # realizable plant channel would make a strict run silently ballistic.
    "tvc": AllocationRealizationSpec(
        ("tvc",),
        unavailable_reason=(
            "TVC gimbal commands are observable in the GNC trace but are not "
            "consumed by the simulator thrust plant"
        ),
    ),
    "rcs": AllocationRealizationSpec(("rcs",), requires_rcs_model=True),
    # The production blended factory is fins + RCS.  TVC is deliberately not
    # part of this contract until a thrust-vector plant consumer exists.
    "blended": AllocationRealizationSpec(
        ("fins", "rcs"), requires_rcs_model=True
    ),
    "fused-reserve-direct-fin": AllocationRealizationSpec(("fins",)),
}


def allocation_realization_spec(backend: str) -> AllocationRealizationSpec:
    try:
        return ALLOCATION_REALIZATION_SPECS[backend]
    except KeyError as exc:
        raise ValueError(f"unknown allocation backend {backend!r}") from exc


def assess_allocation_realization(
    backend: Optional[str], *, rcs_model_attached: bool = False
) -> AllocationRealization:
    """Return deterministic plant-backing truth for one effective allocator."""

    if backend is None:
        return AllocationRealization(
            "not_applicable", (), (), (), "open-loop run has no allocator"
        )

    spec = allocation_realization_spec(backend)
    if spec.passive:
        return AllocationRealization(
            "passive",
            spec.configured_channels,
            (),
            (),
            "allocator intentionally emits no actuator command",
        )
    if spec.unavailable_reason is not None:
        return AllocationRealization(
            "unrealized",
            spec.configured_channels,
            (),
            spec.configured_channels,
            spec.unavailable_reason,
        )

    backed = list(spec.configured_channels)
    unbacked: list[str] = []
    if spec.requires_rcs_model and not rcs_model_attached:
        backed = [channel for channel in backed if channel != "rcs"]
        unbacked = ["rcs"]

    if not unbacked:
        status: RealizationStatus = "fully_realized"
        reason = None
    elif backed:
        status = "partially_realized"
        reason = "RCS allocator channel has no attached six-thruster plant model"
    else:
        status = "unrealized"
        reason = "RCS allocator has no attached six-thruster plant model"
    return AllocationRealization(
        status,
        spec.configured_channels,
        tuple(backed),
        tuple(unbacked),
        reason,
    )
