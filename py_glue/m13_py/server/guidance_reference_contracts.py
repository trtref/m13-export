"""Guidance-law reference semantics (Reference Contract v2).

The flight algorithm registry is the authoritative source for each law's
command domain and reference meaning.  A closed Python mirror exists only for
explicitly opted-in import/test environments; production never silently falls
back when its loaded extension predates the contract metadata.  Both paths are
checked exhaustively against the generated
``GUIDANCE_BACKENDS`` taxonomy so adding a law without a meaning contract
fails loudly instead of silently drawing it as a pointwise trajectory.

This module is design-only.  It describes how a law's output may be used by
the GNC design/reference workflow; it is never imported by flight code.

@req SR-GUI-REF-CONTRACT-001
@req SR-GUI-REF-CONTRACT-002
@req SR-GUI-REF-CONTRACT-003
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable, Dict, FrozenSet, Literal, Mapping, Tuple, cast

from .enums.gnc_generated import (
    CONTROL_BACKENDS,
    GUIDANCE_BACKENDS,
    GUIDANCE_NORMATIVE_QUANTITIES,
    GUIDANCE_OUTPUT_COMPOSITIONS,
    GUIDANCE_OUTPUT_DOMAINS,
    GUIDANCE_REFERENCE_ROLES,
    GuidanceNormativeQuantity,
    GuidanceOutputComposition,
    GuidanceOutputDomain,
    GuidanceReferenceRole,
)


REFERENCE_ROLES: FrozenSet[str] = frozenset(GUIDANCE_REFERENCE_ROLES)
OUTPUT_DOMAINS: FrozenSet[str] = frozenset(GUIDANCE_OUTPUT_DOMAINS)
OUTPUT_COMPOSITIONS: FrozenSet[str] = frozenset(GUIDANCE_OUTPUT_COMPOSITIONS)
# Channels consumed directly by the runner/actuator path, not by an
# AutopilotBackend.  Today the closed-loop runner has one explicit bypass:
# guidance-owned direct fin deflection.  Keeping it distinct prevents the GNC
# preflight from falsely requiring a controller to consume a channel the
# runtime intentionally routes around it.
CONTROL_BYPASS_OUTPUT_DOMAINS: FrozenSet[str] = frozenset({"direct_fin"})
NORMATIVE_QUANTITY_ONTOLOGY: FrozenSet[str] = frozenset(
    GUIDANCE_NORMATIVE_QUANTITIES
)
GuidanceReferenceEpoch = Literal["mission_start", "launch", "segment_entry"]
GuidancePreactivationPolicy = Literal[
    "none", "initialize_only", "full_state_evolution"
]
GuidanceResetPolicy = Literal["mission_start", "segment_entry"]
GuidanceRequiredInput = Literal["navigation", "target", "seeker_los_rate"]
REFERENCE_EPOCHS: FrozenSet[str] = frozenset(
    {"mission_start", "launch", "segment_entry"}
)
PREACTIVATION_POLICIES: FrozenSet[str] = frozenset(
    {"none", "initialize_only", "full_state_evolution"}
)
RESET_POLICIES: FrozenSet[str] = frozenset({"mission_start", "segment_entry"})
REQUIRED_INPUTS: FrozenSet[str] = frozenset(
    {"navigation", "target", "seeker_los_rate"}
)
_NONNEGATIVE_GUARD_THRESHOLDS: FrozenSet[str] = frozenset(
    {
        "time_since_start", "time_since_ignition", "velocity_above",
        "velocity_below", "range_to_go_below",
    }
)


def validate_guard_threshold_contract(
    guard: str, value: Any, *, location: str
) -> None:
    """Validate the physical domain of an authored transition threshold.

    Altitude thresholds remain signed because a pad-relative trajectory may
    legitimately cross below the launch datum. Time, speed, and range cannot
    be negative. Every threshold is finite so NaN/Inf cannot become a
    deterministic but permanently false/true guard in C++.
    """
    if value is None:
        return
    try:
        threshold = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{location} guard threshold must be numeric") from exc
    if not math.isfinite(threshold):
        raise ValueError(f"{location} guard threshold must be finite")
    if guard in _NONNEGATIVE_GUARD_THRESHOLDS and threshold < 0.0:
        raise ValueError(
            f"{location} guard {guard!r} requires a non-negative threshold; "
            f"got {threshold!r}"
        )


@dataclass(frozen=True)
class GuidanceReferenceContract:
    law_id: str
    reference_role: GuidanceReferenceRole
    possible_output_domains: Tuple[GuidanceOutputDomain, ...]
    possible_output_composition: GuidanceOutputComposition
    default_output_domains: Tuple[GuidanceOutputDomain, ...]
    default_output_composition: GuidanceOutputComposition
    default_reference_output_domains: Tuple[GuidanceOutputDomain, ...]
    normative_quantities: Tuple[GuidanceNormativeQuantity, ...]
    reference_epoch: GuidanceReferenceEpoch
    preactivation_policy: GuidancePreactivationPolicy
    reset_policy: GuidanceResetPolicy
    required_inputs: Tuple[GuidanceRequiredInput, ...]


@dataclass(frozen=True)
class ControlGuidanceInputContract:
    """Controller-side command-domain contract from C++ AlgorithmMetadata.

    ``possible_input_domains`` documents the union across supported
    configurations.  ``default_input_domains`` is the exact accepted union of
    the default-constructed runtime instance used by the current persist/run
    wire.  Compound masks are separate because accepting three independent
    alternatives is not equivalent to accepting one atomic three-channel
    command.
    """

    control_id: str
    possible_input_domains: Tuple[GuidanceOutputDomain, ...]
    input_priority: Tuple[GuidanceOutputDomain, ...]
    default_input_domains: Tuple[GuidanceOutputDomain, ...]
    possible_compound_input_domains: Tuple[GuidanceOutputDomain, ...]
    default_compound_input_domains: Tuple[GuidanceOutputDomain, ...]


def _c(
    law_id: str,
    role: GuidanceReferenceRole,
    domains: GuidanceOutputDomain | Tuple[GuidanceOutputDomain, ...],
    *quantities: GuidanceNormativeQuantity,
    composition: GuidanceOutputComposition | None = None,
    reference_domains: Tuple[GuidanceOutputDomain, ...] | None = None,
    default_domains: Tuple[GuidanceOutputDomain, ...] | None = None,
    default_composition: GuidanceOutputComposition | None = None,
    default_reference_domains: Tuple[GuidanceOutputDomain, ...] | None = None,
    reference_epoch: GuidanceReferenceEpoch = "segment_entry",
    preactivation_policy: GuidancePreactivationPolicy = "none",
    reset_policy: GuidanceResetPolicy = "mission_start",
    required_inputs: Tuple[GuidanceRequiredInput, ...] = ("navigation",),
) -> GuidanceReferenceContract:
    possible_domains = domains if isinstance(domains, tuple) else (domains,)
    possible_composition: GuidanceOutputComposition = composition or (
        "none" if not possible_domains else "single"
    )
    resolved_default_domains = (
        possible_domains if default_domains is None else default_domains
    )
    resolved_default_composition: GuidanceOutputComposition = (
        default_composition or possible_composition
    )
    resolved_default_reference = (
        resolved_default_domains
        if reference_domains is None and default_reference_domains is None
        else (
            reference_domains
            if default_reference_domains is None
            else default_reference_domains
        )
    )
    return GuidanceReferenceContract(
        law_id,
        role,
        possible_domains,
        possible_composition,
        resolved_default_domains,
        resolved_default_composition,
        resolved_default_reference,
        tuple(quantities),
        reference_epoch,
        preactivation_policy,
        reset_policy,
        required_inputs,
    )


# Compatibility mirror for extension modules built before Reference Contract
# v2.  This is deliberately complete and closed.  It is NOT a second runtime
# registry: once every C++ row exposes the three v2 fields, ``contracts()``
# exclusively consumes those rows and verifies exact taxonomy coverage.
_STATIC_FALLBACK: Mapping[str, GuidanceReferenceContract] = {
    "passthrough": _c(
        "passthrough", "none", (), composition="none", reference_domains=()
    ),
    "ballistic": _c(
        "ballistic", "stabilization_objective", "attitude_quaternion",
        "body_x_velocity_alignment",
    ),
    "pitch-program": _c(
        "pitch-program", "setpoint_profile", "attitude_quaternion",
        "pitch_angle_profile_deg",
    ),
    "waypoint-3d": _c(
        "waypoint-3d", "prescribed_geometric_path", "acceleration_ned",
        "waypoint_position_ned_m",
        required_inputs=("navigation", "target"),
    ),
    "pn": _c(
        "pn", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        required_inputs=("navigation", "target"),
    ),
    "apn": _c(
        "apn", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        required_inputs=("navigation", "target"),
    ),
    "optimal-pn": _c(
        "optimal-pn", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        required_inputs=("navigation", "target"),
    ),
    "pure-pursuit": _c(
        "pure-pursuit", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m",
        required_inputs=("navigation", "target"),
    ),
    "lead-collision": _c(
        "lead-collision", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m",
        required_inputs=("navigation", "target"),
    ),
    "clos": _c(
        "clos", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        required_inputs=("navigation", "target"),
    ),
    # IGC computes equivalent translational and angular-acceleration forms for
    # compatibility with two controller families.  They are alternative
    # realizations of one command, never two mandatory simultaneous channels.
    "igc": _c(
        "igc", "terminal_constraint_set",
        ("acceleration_ned", "angular_acceleration_body"),
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        composition="alternatives", reference_domains=("acceleration_ned",),
        required_inputs=("navigation", "target"),
    ),
    "bang-bang": _c(
        "bang-bang", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m",
        required_inputs=("navigation", "target"),
    ),
    "sliding-mode-guidance": _c(
        "sliding-mode-guidance", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "line_of_sight_rate_rad_s",
        required_inputs=("navigation", "target"),
    ),
    "impact-angle": _c(
        "impact-angle", "terminal_constraint_set", "acceleration_ned",
        "terminal_position_ned_m", "impact_angle_rad",
        required_inputs=("navigation", "target"),
    ),
    # Lambert is a planning artifact.  Its runtime alias is passthrough, but
    # the design result itself is a time-parameterised state trajectory.
    "lambert": _c(
        "lambert", "prescribed_state_trajectory", (),
        "planned_position_ned_m", "planned_velocity_ned_m",
        composition="none", reference_domains=(),
    ),
    "glide": _c(
        "glide", "setpoint_profile",
        ("acceleration_ned", "attitude_quaternion"),
        "flight_path_angle_rad", "bearing_rad",
        composition="alternatives", reference_domains=("attitude_quaternion",),
    ),
    "cruise": _c(
        "cruise", "setpoint_profile",
        ("acceleration_ned", "attitude_quaternion"),
        "altitude_agl_m", "bearing_rad",
        composition="alternatives", reference_domains=("attitude_quaternion",),
    ),
    "boost-alt-hold": _c(
        "boost-alt-hold", "setpoint_profile",
        (
            "acceleration_ned", "attitude_quaternion", "direct_fin",
            "altitude_setpoint",
        ),
        "altitude_agl_m",
        composition="alternatives",
        reference_domains=("altitude_setpoint",),
        default_domains=(
            "acceleration_ned", "attitude_quaternion", "altitude_setpoint",
        ),
    ),
    "pn-biased": _c(
        "pn-biased", "terminal_constraint_set",
        ("acceleration_ned", "attitude_quaternion"),
        "terminal_position_ned_m", "impact_angle_rad",
        composition="alternatives", reference_domains=("acceleration_ned",),
        reference_epoch="segment_entry",
        preactivation_policy="none",
        reset_policy="segment_entry",
        required_inputs=("navigation", "target"),
    ),
}


def _validate_complete(
    values: Mapping[str, GuidanceReferenceContract], *, source: str
) -> Dict[str, GuidanceReferenceContract]:
    expected = set(GUIDANCE_BACKENDS)
    actual = set(values)
    if actual != expected:
        raise RuntimeError(
            "guidance reference-contract registry coverage mismatch "
            f"({source}): missing={sorted(expected - actual)} "
            f"extra={sorted(actual - expected)}"
        )
    result: Dict[str, GuidanceReferenceContract] = {}
    for law_id in GUIDANCE_BACKENDS:
        contract = values[law_id]
        if contract.law_id != law_id:
            raise RuntimeError(
                f"guidance-law contract key/id mismatch: {law_id!r} != "
                f"{contract.law_id!r} ({source})"
            )
        if contract.reference_role not in REFERENCE_ROLES:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown reference role "
                f"{contract.reference_role!r} ({source})"
            )
        unknown_domains = set(contract.possible_output_domains) - OUTPUT_DOMAINS
        if unknown_domains:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown output domains "
                f"{sorted(unknown_domains)} ({source})"
            )
        if contract.possible_output_composition not in OUTPUT_COMPOSITIONS:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown output composition "
                f"{contract.possible_output_composition!r} ({source})"
            )
        if "dynamic" in contract.possible_output_domains:
            raise RuntimeError(
                f"guidance law {law_id!r} uses legacy 'dynamic' inside the v2 "
                f"output-domain list ({source})"
            )
        if (
            contract.possible_output_composition == "none"
            and contract.possible_output_domains
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} uses composition='none' with "
                f"non-empty domains ({source})"
            )
        if (
            contract.possible_output_composition == "single"
            and len(contract.possible_output_domains) != 1
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} uses composition='single' with "
                f"{len(contract.possible_output_domains)} domains ({source})"
            )
        if (
            contract.possible_output_composition in ("alternatives", "compound")
            and len(contract.possible_output_domains) < 2
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} uses composition="
                f"{contract.possible_output_composition!r} with fewer than two domains ({source})"
            )
        unknown_default_domains = set(contract.default_output_domains) - OUTPUT_DOMAINS
        if unknown_default_domains or "dynamic" in contract.default_output_domains:
            raise RuntimeError(
                f"guidance law {law_id!r} has invalid default output domains "
                f"{sorted(unknown_default_domains)} ({source})"
            )
        if not set(contract.default_output_domains).issubset(
            contract.possible_output_domains
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} default output domains are not a subset "
                f"of its possible domains ({source})"
            )
        _validate_composition(
            law_id,
            contract.default_output_domains,
            contract.default_output_composition,
            source=f"{source} default",
        )
        unknown_reference_domains = (
            set(contract.default_reference_output_domains) - OUTPUT_DOMAINS
        )
        if (
            unknown_reference_domains
            or "dynamic" in contract.default_reference_output_domains
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} has invalid reference output domains "
                f"{sorted(unknown_reference_domains)} ({source})"
            )
        if not set(contract.default_reference_output_domains).issubset(
            contract.default_output_domains
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} default reference output domains are "
                f"not a subset of its default effective domains ({source})"
            )
        if len(set(contract.normative_quantities)) != len(
            contract.normative_quantities
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} repeats a normative quantity ({source})"
            )
        unknown_quantities = (
            set(contract.normative_quantities) - NORMATIVE_QUANTITY_ONTOLOGY
        )
        if unknown_quantities:
            raise RuntimeError(
                f"guidance law {law_id!r} has quantities outside the closed "
                f"reference ontology: {sorted(unknown_quantities)} ({source})"
            )
        if contract.reference_role != "none" and not contract.normative_quantities:
            raise RuntimeError(
                f"guidance law {law_id!r} has role {contract.reference_role!r} "
                f"but no normative quantities ({source})"
            )
        if contract.reference_role == "none" and (
            contract.normative_quantities
            or contract.default_reference_output_domains
        ):
            raise RuntimeError(
                f"guidance law {law_id!r} uses role='none' but still declares "
                f"normative/reference outputs ({source})"
            )
        if contract.reference_epoch not in REFERENCE_EPOCHS:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown reference epoch "
                f"{contract.reference_epoch!r} ({source})"
            )
        if contract.preactivation_policy not in PREACTIVATION_POLICIES:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown preactivation policy "
                f"{contract.preactivation_policy!r} ({source})"
            )
        if contract.reset_policy not in RESET_POLICIES:
            raise RuntimeError(
                f"guidance law {law_id!r} has unknown reset policy "
                f"{contract.reset_policy!r} ({source})"
            )
        unknown_inputs = set(contract.required_inputs) - REQUIRED_INPUTS
        if unknown_inputs or "navigation" not in contract.required_inputs:
            raise RuntimeError(
                f"guidance law {law_id!r} has invalid required inputs "
                f"{sorted(unknown_inputs)} ({source})"
            )
        if len(set(contract.required_inputs)) != len(contract.required_inputs):
            raise RuntimeError(
                f"guidance law {law_id!r} repeats a required input ({source})"
            )
        result[law_id] = contract
    return result


def _validate_composition(
    law_id: str,
    domains: Tuple[GuidanceOutputDomain, ...],
    composition: GuidanceOutputComposition,
    *,
    source: str,
) -> None:
    if composition not in OUTPUT_COMPOSITIONS:
        raise RuntimeError(
            f"guidance law {law_id!r} has unknown output composition "
            f"{composition!r} ({source})"
        )
    count = len(domains)
    valid = (
        (composition == "none" and count == 0)
        or (composition == "single" and count == 1)
        or (composition in ("alternatives", "compound") and count >= 2)
    )
    if not valid:
        raise RuntimeError(
            f"guidance law {law_id!r} has invalid {composition!r} composition "
            f"for {count} output domains ({source})"
        )


def _contracts_from_cpp() -> Dict[str, GuidanceReferenceContract] | None:
    """Read v2 metadata from the live C++ registry when available.

    Returning ``None`` means the loaded extension predates the v2 fields.  A
    partially upgraded registry is an error, never a reason to mix C++ and
    Python rows.
    """
    try:
        # The extension is installed inside ``m13_py``.  Importing a top-level
        # ``jihad_py`` happens to work in a few developer build trees but not in
        # the production wheel, and would silently force the Python fallback.
        # Reading the package-owned module keeps AlgorithmMetadata authoritative
        # in every supported deployment shape.
        from m13_py import jihad_py  # type: ignore[attr-defined]
    except ImportError:
        return None
    algorithms = getattr(jihad_py, "algorithms", None)
    if algorithms is None or not hasattr(algorithms, "list_guidance"):
        return None
    rows = list(algorithms.list_guidance())
    if not rows:
        return None
    fields = (
        "guidance_reference_role",
        "guidance_possible_output_domains",
        "guidance_output_composition",
        "guidance_default_output_domains",
        "guidance_default_output_composition",
        "guidance_reference_epoch",
        "guidance_preactivation_policy",
        "guidance_reset_policy",
        "guidance_required_inputs",
        "normative_quantities",
    )
    presence = [
        all(field in row for field in fields)
        and (
            "guidance_default_reference_output_domains" in row
            or "guidance_default_reference_output_domain" in row
        )
        for row in rows
    ]
    if not any(presence):
        if any(any(field in row for field in fields) for row in rows):
            raise RuntimeError(
                "loaded C++ extension exposes an incomplete guidance "
                "reference-contract ABI; rebuild the extension"
            )
        return None
    if not all(presence):
        incomplete = [row.get("id", "<missing-id>") for row, ok in zip(rows, presence) if not ok]
        raise RuntimeError(
            "partially upgraded C++ guidance reference metadata; missing v2 "
            f"fields for {incomplete}"
        )
    parsed: Dict[str, GuidanceReferenceContract] = {}
    for row in rows:
        law_id = str(row["id"])
        reference_raw = row.get("guidance_default_reference_output_domains")
        if reference_raw is None:
            singular = str(row.get("guidance_default_reference_output_domain", ""))
            reference_raw = [] if singular in ("", "none", "dynamic") else [singular]
        parsed[law_id] = GuidanceReferenceContract(
            law_id=law_id,
            reference_role=cast(GuidanceReferenceRole, str(row["guidance_reference_role"])),
            possible_output_domains=tuple(
                cast(GuidanceOutputDomain, str(domain))
                for domain in row["guidance_possible_output_domains"]
            ),
            possible_output_composition=cast(
                GuidanceOutputComposition,
                str(row["guidance_output_composition"]),
            ),
            default_output_domains=tuple(
                cast(GuidanceOutputDomain, str(domain))
                for domain in row["guidance_default_output_domains"]
            ),
            default_output_composition=cast(
                GuidanceOutputComposition,
                str(row["guidance_default_output_composition"]),
            ),
            default_reference_output_domains=tuple(
                cast(GuidanceOutputDomain, str(domain))
                for domain in reference_raw
            ),
            normative_quantities=tuple(
                cast(GuidanceNormativeQuantity, str(q))
                for q in row["normative_quantities"]
            ),
            reference_epoch=cast(
                GuidanceReferenceEpoch, str(row["guidance_reference_epoch"])
            ),
            preactivation_policy=cast(
                GuidancePreactivationPolicy,
                str(row["guidance_preactivation_policy"]),
            ),
            reset_policy=cast(
                GuidanceResetPolicy, str(row["guidance_reset_policy"])
            ),
            required_inputs=tuple(
                cast(GuidanceRequiredInput, str(value))
                for value in row["guidance_required_inputs"]
            ),
        )
    return _validate_complete(parsed, source="C++ AlgorithmMetadata")


def contracts() -> Dict[str, GuidanceReferenceContract]:
    dynamic = _contracts_from_cpp()
    if dynamic is not None:
        return dynamic
    if os.environ.get("JIHAD_ALLOW_STATIC_GUIDANCE_CONTRACT_FALLBACK") == "1":
        return _validate_complete(
            _STATIC_FALLBACK, source="explicit test/import fallback"
        )
    raise RuntimeError(
        "C++ guidance reference-contract metadata is unavailable. Rebuild/load "
        "the current m13_py.jihad_py extension. The static mirror is test-only "
        "and requires JIHAD_ALLOW_STATIC_GUIDANCE_CONTRACT_FALLBACK=1."
    )


def contract_for(law_id: str) -> GuidanceReferenceContract:
    try:
        return contracts()[law_id]
    except KeyError as exc:
        raise ValueError(
            f"guidance law {law_id!r} has no reference contract; register it "
            "in AlgorithmMetadata before it can be authored or signed"
        ) from exc


def _control_contracts_from_cpp() -> Dict[str, ControlGuidanceInputContract] | None:
    """Read controller input contracts from the live C++ registry.

    Unlike the temporary guidance fallback, there is deliberately no Python
    controller mirror: the accepted domains depend on the actual C++
    autopilot implementation (including wrappers).  An old or partially
    upgraded extension therefore fails loudly rather than approving a GNC
    program with guessed compatibility.
    """
    try:
        from m13_py import jihad_py  # type: ignore[attr-defined]
    except ImportError:
        return None
    algorithms = getattr(jihad_py, "algorithms", None)
    if algorithms is None or not hasattr(algorithms, "list_control"):
        return None
    rows = list(algorithms.list_control())
    if not rows:
        return None
    fields = (
        "control_guidance_input_domains",
        "control_guidance_input_priority",
        "control_default_guidance_input_domains",
        "control_guidance_compound_input_domains",
        "control_default_guidance_compound_input_domains",
    )
    presence = [all(field in row for field in fields) for row in rows]
    if not any(presence):
        return None
    if not all(presence):
        incomplete = [
            row.get("id", "<missing-id>")
            for row, complete in zip(rows, presence)
            if not complete
        ]
        raise RuntimeError(
            "partially upgraded C++ controller input metadata; missing "
            f"guidance-law contract fields for {incomplete}"
        )

    parsed: Dict[str, ControlGuidanceInputContract] = {}
    for row in rows:
        control_id = str(row["id"])

        def domains(field: str) -> Tuple[GuidanceOutputDomain, ...]:
            return tuple(
                cast(GuidanceOutputDomain, str(domain))
                for domain in row[field]
            )

        parsed[control_id] = ControlGuidanceInputContract(
            control_id=control_id,
            possible_input_domains=domains("control_guidance_input_domains"),
            input_priority=domains("control_guidance_input_priority"),
            default_input_domains=domains(
                "control_default_guidance_input_domains"
            ),
            possible_compound_input_domains=domains(
                "control_guidance_compound_input_domains"
            ),
            default_compound_input_domains=domains(
                "control_default_guidance_compound_input_domains"
            ),
        )
    return _validate_control_contracts(parsed, source="C++ AlgorithmMetadata")


def _validate_control_contracts(
    values: Mapping[str, ControlGuidanceInputContract], *, source: str
) -> Dict[str, ControlGuidanceInputContract]:
    expected = set(CONTROL_BACKENDS)
    actual = set(values)
    if actual != expected:
        raise RuntimeError(
            "controller guidance-input registry coverage mismatch "
            f"({source}): missing={sorted(expected - actual)} "
            f"extra={sorted(actual - expected)}"
        )
    validated: Dict[str, ControlGuidanceInputContract] = {}
    for control_id in CONTROL_BACKENDS:
        contract = values[control_id]
        if contract.control_id != control_id:
            raise RuntimeError(
                f"controller input contract key/id mismatch: {control_id!r} "
                f"!= {contract.control_id!r} ({source})"
            )
        sequences = {
            "possible inputs": contract.possible_input_domains,
            "priority": contract.input_priority,
            "default inputs": contract.default_input_domains,
            "possible compound": contract.possible_compound_input_domains,
            "default compound": contract.default_compound_input_domains,
        }
        for label, sequence in sequences.items():
            unknown = set(sequence) - OUTPUT_DOMAINS
            if unknown or "dynamic" in sequence:
                raise RuntimeError(
                    f"controller {control_id!r} has invalid {label} domains "
                    f"{sorted(unknown)} ({source})"
                )
            if len(set(sequence)) != len(sequence):
                raise RuntimeError(
                    f"controller {control_id!r} repeats a {label} domain "
                    f"({source})"
                )
        possible = set(contract.possible_input_domains)
        default = set(contract.default_input_domains)
        possible_compound = set(contract.possible_compound_input_domains)
        default_compound = set(contract.default_compound_input_domains)
        if set(contract.input_priority) != possible:
            raise RuntimeError(
                f"controller {control_id!r} priority does not cover each "
                f"possible single input exactly once ({source})"
            )
        if not default.issubset(possible):
            raise RuntimeError(
                f"controller {control_id!r} default inputs are not a subset "
                f"of possible inputs ({source})"
            )
        if possible_compound and (
            len(possible_compound) < 2 or not possible_compound.issubset(possible)
        ):
            raise RuntimeError(
                f"controller {control_id!r} has an invalid possible compound "
                f"mask ({source})"
            )
        if default_compound and (
            len(default_compound) < 2
            or not default_compound.issubset(default)
            or not default_compound.issubset(possible_compound)
        ):
            raise RuntimeError(
                f"controller {control_id!r} has an invalid default compound "
                f"mask ({source})"
            )
        validated[control_id] = contract
    return validated


def control_contracts() -> Dict[str, ControlGuidanceInputContract]:
    contracts_from_cpp = _control_contracts_from_cpp()
    if contracts_from_cpp is None:
        raise RuntimeError(
            "the loaded C++ extension does not expose controller guidance-input "
            "contracts; rebuild the extension before validating or signing GNC"
        )
    return contracts_from_cpp


def control_contract_for(control_id: str) -> ControlGuidanceInputContract:
    try:
        return control_contracts()[control_id]
    except KeyError as exc:
        raise ValueError(
            f"control backend {control_id!r} has no guidance-input contract"
        ) from exc


def resolve_control_input_domains(
    guidance_domains: Tuple[GuidanceOutputDomain, ...],
    guidance_composition: GuidanceOutputComposition,
    control_contract: ControlGuidanceInputContract,
    *,
    runtime_uses_possible_contract: bool = False,
) -> Tuple[GuidanceOutputDomain, ...]:
    """Resolve the exact command channel(s) a default controller will consume.

    This is the server preflight mirror of
    ``select_autopilot_guidance_input_domain``.  It selects one channel only
    for an explicitly declared ``alternatives`` contract; a ``compound`` must
    match the controller's separately declared atomic mask exactly.
    """
    _validate_composition(
        "<effective>", guidance_domains, guidance_composition,
        source="GNC guidance/control preflight",
    )
    accepted_domains = (
        control_contract.possible_input_domains
        if runtime_uses_possible_contract
        else control_contract.default_input_domains
    )
    compound_input_domains = (
        control_contract.possible_compound_input_domains
        if runtime_uses_possible_contract
        else control_contract.default_compound_input_domains
    )
    accepted = set(accepted_domains)
    offered = set(guidance_domains)
    if guidance_composition == "none":
        return ()
    if guidance_composition == "single":
        domain = guidance_domains[0]
        if domain in CONTROL_BYPASS_OUTPUT_DOMAINS:
            return ()
        if domain in accepted:
            return (domain,)
    elif guidance_composition == "alternatives":
        for candidate in control_contract.input_priority:
            if candidate in accepted and candidate in offered:
                return (candidate,)
    elif guidance_composition == "compound":
        if offered == set(compound_input_domains):
            return guidance_domains
    raise ValueError(
        "incompatible guidance/control command domains: guidance offers "
        f"{list(guidance_domains)} as {guidance_composition}; controller "
        f"{control_contract.control_id!r} accepts effective single/alternative "
        f"domains {list(accepted_domains)} with priority "
        f"{list(control_contract.input_priority)} and compound mask "
        f"{list(compound_input_domains)}"
    )


def resolve_guidance_control_contract(
    law_id: str,
    req: Any,
    control_id: str,
    *,
    runtime_uses_possible_contract: bool = False,
) -> Tuple[GuidanceOutputDomain, ...]:
    domains, composition, _reference_domains = effective_output_contract(
        law_id, req
    )
    return resolve_control_input_domains(
        domains,
        composition,
        control_contract_for(control_id),
        runtime_uses_possible_contract=runtime_uses_possible_contract,
    )


def validate_run_guidance_control_contract(
    req: Any,
    *,
    runtime_uses_possible_contract: bool = False,
) -> None:
    """Reject a run whose authored guidance cannot command its controller.

    This is the committed-run sibling of the Stage-3 ``/validate`` check.  It
    deliberately consumes the same executable C++ metadata and the same
    selection resolver as ``ClosedLoopRunner``; it does not invent an adapter
    or silently substitute a different guidance law.  Keeping this at the
    typed request boundary prevents a command-domain mismatch from surviving
    until the first C++ control tick and leaking as HTTP 500.
    """
    control_id = _field(req, "control_backend", "controlBackend")
    if not control_id:
        return

    program = list(_field(req, "guidance_program", "guidanceProgram") or [])
    selected: list[tuple[str, str]] = []
    if program:
        for index, segment in enumerate(program):
            law_id = _field(segment, "law_id", "lawId")
            if law_id:
                selected.append((str(law_id), f"guidance_program[{index}].law_id"))
    else:
        law_id = _field(req, "guidance_backend", "guidanceBackend")
        if law_id:
            selected.append((str(law_id), "guidance_backend"))

    for law_id, location in selected:
        try:
            resolve_guidance_control_contract(
                law_id,
                req,
                str(control_id),
                runtime_uses_possible_contract=runtime_uses_possible_contract,
            )
        except (RuntimeError, ValueError) as exc:
            raise ValueError(
                f"{location}: guidance law {law_id!r} is incompatible with "
                f"control backend {control_id!r}: {exc}"
            ) from exc


def _value(
    quantity: str,
    value: Any,
    unit: str,
    source_path: str,
    *,
    datum: str | None = None,
    source_kind: str = "authored",
    status: str = "available",
) -> dict[str, Any]:
    return {
        "quantity": quantity,
        "value": value,
        "unit": unit,
        "datum": datum,
        "source_path": source_path,
        "source_kind": source_kind,
        "status": status,
    }


def _field(value: Any, *names: str, default: Any = None) -> Any:
    """Read a schema field from either a Pydantic object or wire mapping.

    Reference-contract validation is shared by the typed RunRequest boundary
    and the persisted GNC composer.  Treating a mapping as an object made all
    mapping-authored handoff/output selections look like defaults, exactly the
    kind of shape-dependent semantic drift Rules #14/#64 forbid.
    """
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _params(req: Any) -> Any:
    return _field(req, "guidance_params", "guidanceParams")


def _target_position(req: Any) -> list[float] | None:
    target = getattr(req, "target_pose", None)
    position = getattr(target, "position_ned", None) if target is not None else None
    if position is None or len(position) != 3:
        return None
    return [float(component) for component in position]


def _target_motion_rule(req: Any, *, derived_quantity: str) -> dict[str, Any] | None:
    target = getattr(req, "target_pose", None)
    if target is None:
        return None
    position = _target_position(req)
    velocity = [float(v) for v in (getattr(target, "velocity_ned", None) or [])]
    acceleration = [
        float(v) for v in (getattr(target, "acceleration_ned", None) or [])
    ]
    if position is None or len(velocity) != 3 or len(acceleration) != 3:
        return None
    moving = bool(getattr(target, "moving", False)) or any(
        component != 0.0 for component in (*velocity, *acceleration)
    )
    maneuver_kind = str(getattr(target, "maneuver_kind", "constant"))
    if not moving and maneuver_kind == "constant":
        return None
    return {
        "kind": "procedural_rule",
        "profile_rule": "target_state_at_time",
        "derived_quantity": derived_quantity,
        "initial_position_ned_m": position,
        "initial_velocity_ned_mps": velocity,
        "acceleration_ned_mps2": acceleration,
        "maneuver_kind": maneuver_kind,
        "maneuver_frequency_rad_s": float(
            getattr(target, "maneuver_freq_rad_s", 0.0)
        ),
        "time_epoch": "mission_start",
    }


def _pitch_profile(req: Any, law_id: str) -> dict[str, Any]:
    params = _params(req)
    mode = getattr(params, "pitch_program_mode", None) or "gravity-turn"
    schedule_s = getattr(params, "pitch_program_schedule_s", None)
    schedule_deg = getattr(params, "pitch_program_schedule_deg", None)
    burnout_deg = getattr(params, "pitch_program_burnout_pitch_deg", None)
    value: dict[str, Any] = {
        "mode": str(mode),
        "launch_pitch_deg": float(getattr(req, "launch_pitch_deg", 90.0)),
    }
    source_path = "run_request.launch_pitch_deg"
    source_kind = "authored"
    if mode == "tabulated" and schedule_s is not None and schedule_deg is not None:
        value["points"] = [
            {"time_since_segment_start_s": float(t_s), "pitch_deg": float(pitch)}
            for t_s, pitch in zip(schedule_s, schedule_deg)
        ]
        source_path = (
            "run_request.guidance_params."
            "pitch_program_schedule_s+pitch_program_schedule_deg"
        )
    elif mode == "programmed":
        value["burnout_pitch_deg"] = (
            float(burnout_deg) if burnout_deg is not None else None
        )
        if burnout_deg is None:
            value["burnout_pitch_rule"] = "derived_by_guidance_factory_from_vehicle_burn"
            source_kind = "derived"
        source_path = "run_request.guidance_params.pitch_program_burnout_pitch_deg"
    else:
        value["kind"] = "procedural_rule"
        value["profile_rule"] = "gravity_turn_from_launch_geometry_and_live_physics"
        source_kind = "derived"
    return _value(
        "pitch_angle_profile_deg", value, "deg", source_path,
        datum="above_horizon", source_kind=source_kind,
    )


def _altitude_agl(req: Any, law_id: str) -> dict[str, Any]:
    params = _params(req)
    if law_id == "boost-alt-hold":
        configured = getattr(params, "boost_alt_hold_altitude_m", None)
        return _value(
            "altitude_agl_m",
            float(configured) if configured is not None else 120.0,
            "m",
            (
                "run_request.guidance_params.boost_alt_hold_altitude_m"
                if configured is not None
                else "BoostAltHoldConfig.hold_altitude_m"
            ),
            datum="above_launch_site",
            source_kind="authored" if configured is not None else "algorithm_default",
        )
    if law_id == "cruise":
        skim = getattr(params, "sea_skim_altitude_m", None)
        cruise = getattr(params, "cruise_altitude_m", None)
        if skim is not None:
            return _value(
                "altitude_agl_m", float(skim), "m",
                "run_request.guidance_params.sea_skim_altitude_m",
                datum="above_local_surface",
            )
        if cruise is not None:
            return _value(
                "altitude_agl_m", float(cruise), "m",
                "run_request.guidance_params.cruise_altitude_m",
                datum="above_launch_site",
            )
        return _value(
            "altitude_agl_m",
            {
                "kind": "procedural_rule",
                "capture": "segment_entry.altitude_agl_m",
            },
            "m",
            "CruiseGuidance.segment_entry_capture",
            datum="above_launch_site",
            source_kind="captured_at_segment_entry",
        )
    return _value(
        "altitude_agl_m", None, "m", "unresolved",
        datum="above_launch_site", source_kind="unavailable", status="unavailable",
    )


def _flight_path_angle(req: Any, law_id: str) -> dict[str, Any]:
    params = _params(req)
    ratio = getattr(params, "lift_drag_ratio", None)
    effective_ratio = float(ratio) if ratio is not None else 3.0
    return _value(
        "flight_path_angle_rad",
        -math.atan(1.0 / effective_ratio),
        "rad",
        (
            "run_request.guidance_params.lift_drag_ratio"
            if ratio is not None
            else "GlideConfig.lift_drag_ratio"
        ),
        datum="local_horizon_up_positive",
        source_kind="derived" if ratio is not None else "algorithm_default_derived",
    )


def _bearing(req: Any, law_id: str) -> dict[str, Any]:
    position = _target_position(req)
    if position is None:
        return _value(
            "bearing_rad", None, "rad", "run_request.target_pose.position_ned",
            datum="launch_ned_clockwise_from_north",
            source_kind="unavailable", status="unavailable",
        )
    motion_rule = _target_motion_rule(req, derived_quantity="bearing_rad")
    if motion_rule is not None:
        return _value(
            "bearing_rad", motion_rule, "rad", "run_request.target_pose",
            datum="launch_ned_clockwise_from_north", source_kind="derived",
        )
    return _value(
        "bearing_rad", math.atan2(position[1], position[0]), "rad",
        "run_request.target_pose.position_ned",
        datum="launch_ned_clockwise_from_north", source_kind="derived",
    )


def _position_value(quantity: str, req: Any, source_path: str) -> dict[str, Any]:
    position = _target_position(req)
    motion_rule = _target_motion_rule(req, derived_quantity=quantity)
    if motion_rule is not None:
        return _value(
            quantity,
            motion_rule,
            "m",
            "run_request.target_pose",
            datum="launch_ned",
            source_kind="derived",
        )
    return _value(
        quantity,
        position,
        "m",
        source_path,
        datum="launch_ned",
        source_kind="authored" if position is not None else "unavailable",
        status="available" if position is not None else "unavailable",
    )


def _waypoint(req: Any, law_id: str) -> dict[str, Any]:
    return _position_value(
        "waypoint_position_ned_m", req, "run_request.target_pose.position_ned"
    )


def _terminal_position(req: Any, law_id: str) -> dict[str, Any]:
    return _position_value(
        "terminal_position_ned_m", req, "run_request.target_pose.position_ned"
    )


def _impact_angle(req: Any, law_id: str) -> dict[str, Any]:
    params = _params(req)
    if law_id == "impact-angle":
        degrees = getattr(params, "impact_angle_gamma_deg", None)
        effective = float(degrees) if degrees is not None else math.degrees(-1.4)
        path = "run_request.guidance_params.impact_angle_gamma_deg"
    elif law_id == "pn-biased":
        degrees = getattr(params, "impact_angle_deg", None)
        effective = float(degrees) if degrees is not None else -60.0
        path = "run_request.guidance_params.impact_angle_deg"
    else:
        degrees = None
        effective = 0.0
        path = "unresolved"
    return _value(
        "impact_angle_rad", math.radians(effective), "rad", path,
        datum="local_horizon_up_positive",
        source_kind="authored" if degrees is not None else "algorithm_default",
    )


def _los_rate(req: Any, law_id: str) -> dict[str, Any]:
    return _value(
        "line_of_sight_rate_rad_s", 0.0, "rad/s",
        f"{law_id}.terminal_convergence_definition",
        source_kind="law_definition",
    )


def _body_x_alignment(req: Any, law_id: str) -> dict[str, Any]:
    return _value(
        "body_x_velocity_alignment",
        {"body_axis": "+X", "align_with": "velocity_vector"},
        "dimensionless",
        "BallisticGuidance.execution_contract",
        source_kind="law_definition",
    )


def _planner_required(quantity: str, unit: str, datum: str | None):
    def provider(req: Any, law_id: str) -> dict[str, Any]:
        return _value(
            quantity, None, unit, "trajectory_planner_artifact",
            datum=datum, source_kind="planner_required", status="unavailable",
        )
    return provider


def _unsupported(quantity: str, unit: str = "unknown"):
    def provider(req: Any, law_id: str) -> dict[str, Any]:
        return _value(
            quantity, None, unit, "unresolved",
            source_kind="unavailable", status="unavailable",
        )
    return provider


_NORMATIVE_PROVIDERS: Mapping[str, Callable[[Any, str], dict[str, Any]]] = {
    "pitch_angle_profile_deg": _pitch_profile,
    "altitude_agl_m": _altitude_agl,
    "flight_path_angle_rad": _flight_path_angle,
    "airspeed_mps": _unsupported("airspeed_mps", "m/s"),
    "bearing_rad": _bearing,
    "waypoint_position_ned_m": _waypoint,
    "planned_position_ned_m": _planner_required(
        "planned_position_ned_m", "m", "launch_ned"
    ),
    "planned_velocity_ned_m": _planner_required(
        "planned_velocity_ned_m", "m/s", "launch_ned"
    ),
    "terminal_position_ned_m": _terminal_position,
    "impact_angle_rad": _impact_angle,
    "line_of_sight_rate_rad_s": _los_rate,
    "body_x_velocity_alignment": _body_x_alignment,
}


def extract_normative_quantities(law_id: str, req: Any) -> list[dict[str, Any]]:
    contract = contract_for(law_id)
    values: list[dict[str, Any]] = []
    for quantity in contract.normative_quantities:
        provider = _NORMATIVE_PROVIDERS.get(quantity)
        if provider is None:
            raise RuntimeError(
                f"guidance reference quantity {quantity!r} has no provider; "
                "the algorithm contract cannot be accepted"
            )
        values.append(provider(req, law_id))
    return values


def effective_output_contract(
    law_id: str, req: Any
) -> tuple[
    Tuple[GuidanceOutputDomain, ...],
    GuidanceOutputComposition,
    Tuple[GuidanceOutputDomain, ...],
]:
    """Resolve law-level possible channels to this authored segment's channels.

    AlgorithmMetadata describes everything a law can emit.  Configuration may
    select a strict subset; the artifact must record that effective subset,
    otherwise a direct-fin boost segment can be mistaken for an altitude
    setpoint/attitude command.  New config-dependent laws add one resolver here
    and a differential test; unknown laws retain their metadata contract.
    """
    contract = contract_for(law_id)
    if law_id == "boost-alt-hold":
        params = _params(req)
        if bool(
            _field(
                params,
                "boost_alt_hold_direct_fin_output",
                "boostAltHoldDirectFinOutput",
                default=False,
            )
        ):
            return (("direct_fin",), "single", ("direct_fin",))
        return (
            ("altitude_setpoint", "attitude_quaternion", "acceleration_ned"),
            "alternatives",
            ("altitude_setpoint",),
        )
    return (
        contract.default_output_domains,
        contract.default_output_composition,
        contract.default_reference_output_domains,
    )


def validate_program_handoff_contracts(req: Any) -> None:
    """Reject authored handoffs whose units/channels cannot be composed.

    This mirrors the flight-runtime checks in ``GuidanceProgramGuidance`` so an
    invalid UI-authored program fails at the request boundary instead of much
    later while the simulator factory is building it.
    """
    program = list(getattr(req, "guidance_program", None) or [])
    validate_handoff_sequence(program, getattr(req, "guidance_params", None))
    selected = program or [
        SimpleNamespace(
            # ``RunRequest.guidance_backend`` is optional because the preset
            # factory resolves its catalog default after schema validation.
            # Treat an absent/None authored override as passthrough at this
            # structural boundary; never stringify it into a fake law
            # identifier named ``"None"``.
            law_id=str(
                getattr(req, "guidance_backend", None) or "passthrough"
            )
        )
    ]
    available_inputs = {"navigation"}
    if (
        getattr(req, "target_pose", None) is not None
        or getattr(req, "target_geodetic", None) is not None
    ):
        available_inputs.add("target")
    # No current law requires seeker_los_rate.  Keeping availability explicit
    # makes a future law fail preflight until its run-wire sensor contract is
    # represented instead of silently assuming truth data exists.
    if bool(
        _field(
            req,
            "seeker_los_rate_available",
            "seekerLosRateAvailable",
            default=False,
        )
    ):
        available_inputs.add("seeker_los_rate")
    for index, segment in enumerate(selected):
        law_id = str(_field(segment, "law_id", "lawId"))
        missing = set(contract_for(law_id).required_inputs) - available_inputs
        if missing:
            raise ValueError(
                f"guidance_program[{index}] law {law_id!r} requires unavailable "
                f"runtime inputs {sorted(missing)}"
            )


def validate_segment_lifecycle_contract(
    segment: Any, *, index: int | None = None
) -> None:
    """Enforce the law-owned lifecycle on every authored segment.

    ``law_default`` is an explicit request to accept the C++ contract.  Any
    spelled-out value is provenance only and therefore must equal that same
    contract; authoring cannot redefine a law's mathematics.
    """
    law_id_raw = _field(segment, "law_id", "lawId")
    if not isinstance(law_id_raw, str) or not law_id_raw.strip():
        location = "guidance segment" if index is None else f"guidance_program[{index}]"
        raise ValueError(f"{location} requires a non-blank law_id/lawId")
    law_id = law_id_raw.strip().lower()
    contract = contract_for(law_id)
    fields = (
        (
            "reference_epoch",
            "referenceEpoch",
            contract.reference_epoch,
        ),
        (
            "preactivation_policy",
            "preactivationPolicy",
            contract.preactivation_policy,
        ),
        ("reset_policy", "resetPolicy", contract.reset_policy),
    )
    location = f"guidance law {law_id!r}"
    if index is not None:
        location = f"guidance_program[{index}] law {law_id!r}"
    for snake_name, camel_name, required in fields:
        actual = str(
            _field(
                segment,
                snake_name,
                camel_name,
                default="law_default",
            )
        ).lower()
        if actual not in {"law_default", required}:
            raise ValueError(
                f"{location} requires {snake_name}={required!r} (or "
                f"'law_default'); got {actual!r}"
            )


def validate_handoff_sequence(program: Any, guidance_params: Any) -> None:
    """Shared validator for run-wire and persisted GNC authoring models."""
    program = list(program or [])
    if not program:
        return
    req = SimpleNamespace(guidance_params=guidance_params)
    effective = []
    for index, segment in enumerate(program):
        validate_segment_lifecycle_contract(segment, index=index)
        law_id = _field(segment, "law_id", "lawId")
        if not isinstance(law_id, str) or not law_id.strip():
            raise ValueError(
                f"guidance_program[{index}] requires a non-blank law_id/lawId"
            )
        effective.append(effective_output_contract(law_id, req))
    for index, segment in enumerate(program):
        domains, composition, _reference = effective[index]
        handoff_type = str(
            _field(
                segment,
                "handoff_type",
                "handoffType",
                default="immediate",
            )
        )
        if handoff_type == "crossfade":
            if index == 0:
                raise ValueError(
                    "guidance_program[0] cannot crossfade: there is no previous "
                    "authority segment"
                )
            previous_domains, previous_composition, _ = effective[index - 1]
            compatible = (
                composition in ("single", "compound")
                and previous_composition == composition
                and set(previous_domains) == set(domains)
            )
            if not compatible:
                raise ValueError(
                    f"guidance_program[{index}] crossfade is incompatible: "
                    "source and destination must expose identical single or "
                    "compound effective output-domain contracts"
                )
        slew = float(
            _field(
                segment,
                "handoff_slew_rate_mps3",
                "handoffSlewRateMps3",
                default=0.0,
            )
            or 0.0
        )
        if slew > 0.0:
            if index == 0:
                raise ValueError(
                    "guidance_program[0] cannot apply "
                    "handoff_slew_rate_mps3: there is no previous authority "
                    "segment"
                )
            previous_domains, previous_composition, _ = effective[index - 1]
            compatible = (
                domains == ("acceleration_ned",)
                and composition == "single"
                and previous_domains == ("acceleration_ned",)
                and previous_composition == "single"
            )
            if not compatible:
                raise ValueError(
                    f"guidance_program[{index}] handoff_slew_rate_mps3 is "
                    "only valid when both source and destination expose one "
                    "acceleration_ned authority channel"
                )


def validate_program_guard_structure(program: Any) -> None:
    """Reject terminal sentinels before the final authored segment.

    ``immediate`` and ``manual`` describe the final segment, not a physical
    transition to another law.  The shared C++ guard evaluator returns false
    for both non-conditional sentinels, so neither can autonomously advance at
    the guidance compute site.
    """
    segments = list(program or [])
    if not segments:
        return
    terminal_guards = {"immediate", "manual"}
    for index, segment in enumerate(segments[:-1]):
        guard = str(_field(segment, "guard", "guard", default="immediate"))
        if guard in terminal_guards:
            raise ValueError(
                f"guidance_program[{index}] uses terminal guard {guard!r} "
                "before the final segment and cannot autonomously advance to "
                "the next segment. Author an explicit "
                "physical exit condition (burnout, time, altitude, velocity, "
                "or flight phase)."
            )
    last_guard = str(
        _field(segments[-1], "guard", "guard", default="immediate")
    )
    if last_guard not in terminal_guards:
        raise ValueError(
            "the last guidance_program segment's guard must be 'immediate' "
            "or 'manual' because no later segment exists; got "
            f"{last_guard!r}."
        )


# Import-time fail-loud coverage for the compatibility path.  This catches a
# generated enum extension even in CI jobs that do not load the C++ module.
_validate_complete(_STATIC_FALLBACK, source="pre-v2 import fallback")


__all__ = [
    "ControlGuidanceInputContract",
    "CONTROL_BYPASS_OUTPUT_DOMAINS",
    "GuidanceOutputDomain",
    "GuidanceOutputComposition",
    "GuidanceNormativeQuantity",
    "GuidanceReferenceContract",
    "GuidanceReferenceRole",
    "OUTPUT_DOMAINS",
    "OUTPUT_COMPOSITIONS",
    "NORMATIVE_QUANTITY_ONTOLOGY",
    "REFERENCE_ROLES",
    "contract_for",
    "contracts",
    "control_contract_for",
    "control_contracts",
    "extract_normative_quantities",
    "effective_output_contract",
    "resolve_control_input_domains",
    "resolve_guidance_control_contract",
    "validate_run_guidance_control_contract",
    "validate_handoff_sequence",
    "validate_program_guard_structure",
    "validate_program_handoff_contracts",
    "validate_segment_lifecycle_contract",
]
