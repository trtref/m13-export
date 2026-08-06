"""Phase-0B containment for the retired FlightExecution v2 authority path.

``m13.flight-execution-package.v2`` is retained only so historical records
can be inspected and revoked.  It is not a releasable authority: every
forward operation must fail with one stable reason until ``FlightEventPlan``
replaces it.  Keeping the decision in this leaf module prevents a new build,
release, upload, GCS, or certification entry point from inventing a weaker
local check.
"""
from __future__ import annotations

from typing import NoReturn

CONTAINED_FLIGHT_EXECUTION_SCHEMA = "m13.flight-execution-package.v2"
FLIGHT_EXECUTION_CONTAINMENT_REASON = "flight_execution_v2_contained"
FLIGHT_EXECUTION_REPLACEMENT_ARTIFACT = "FlightEventPlan"
FLIGHT_EXECUTION_CONTAINMENT_MESSAGE = (
    "FlightExecutionPackage v2 is historical and non-releasable. "
    "Read and revoke remain available; compile, sign, build, release, upload, "
    "operations, and certification are blocked until FlightEventPlan replaces it."
)


class FlightExecutionV2ContainedError(ValueError):
    """A contained v2 package was presented to a non-HTTP forward path."""

    reason = FLIGHT_EXECUTION_CONTAINMENT_REASON
    schema_version = CONTAINED_FLIGHT_EXECUTION_SCHEMA
    replacement_artifact = FLIGHT_EXECUTION_REPLACEMENT_ARTIFACT


def containment_detail(operation: str) -> dict[str, str]:
    """Return the stable operator/audit envelope used by every blocker."""

    return {
        "reason": FLIGHT_EXECUTION_CONTAINMENT_REASON,
        "operation": operation,
        "schema_version": CONTAINED_FLIGHT_EXECUTION_SCHEMA,
        "replacement_artifact": FLIGHT_EXECUTION_REPLACEMENT_ARTIFACT,
        "message": FLIGHT_EXECUTION_CONTAINMENT_MESSAGE,
    }


def reject_flight_execution_v2(operation: str) -> NoReturn:
    """Reject an authoring endpoint whose contract itself is v2-only."""

    from fastapi import HTTPException

    raise HTTPException(status_code=409, detail=containment_detail(operation))


def reject_flight_execution_v2_wire(*, operation: str) -> NoReturn:
    """Reject a v2 board-wire serialization without returning JEXE bytes."""

    detail = containment_detail(operation)
    raise FlightExecutionV2ContainedError(
        f"{detail['reason']}: {detail['message']}"
    )
