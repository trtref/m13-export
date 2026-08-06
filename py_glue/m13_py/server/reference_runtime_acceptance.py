"""Typed runtime acceptance for Mission-reference consumption by GNC.

This contract is deliberately scoped to the project's current software/SIL
verification level. Hardware-in-the-loop qualification belongs to the later
whole-system campaign and is recorded as deferred, not as a failure of the
reserve GNC runtime.
"""
from __future__ import annotations

from typing import Any, Dict, Literal

from pydantic import Field

from ._aliasing import StrictModel
from ._audience import audience


class GuidanceReferenceRuntimeAcceptance(StrictModel):
    """Acceptance carried by artifact, Mission, request, and run read-back."""

    schema_id: Literal[
        "jih-m13-guidance-reference-runtime-acceptance.v1"
    ] = Field(
        default="jih-m13-guidance-reference-runtime-acceptance.v1",
        alias="schema",
        **audience("operator"),
    )
    runtime_status: Literal["accepted"] = Field(
        default="accepted",
        alias="runtimeStatus",
        **audience("operator"),
    )
    verification_scope: Literal["software_sil"] = Field(
        default="software_sil",
        alias="verificationScope",
        **audience("operator"),
    )
    hardware_validation_status: Literal["hil_deferred"] = Field(
        default="hil_deferred",
        alias="hardwareValidationStatus",
        **audience("operator"),
    )


def software_sil_runtime_acceptance(
) -> GuidanceReferenceRuntimeAcceptance:
    return GuidanceReferenceRuntimeAcceptance()


def runtime_acceptance_wire(
    acceptance: GuidanceReferenceRuntimeAcceptance,
) -> Dict[str, Any]:
    return acceptance.model_dump(mode="json", by_alias=True)
