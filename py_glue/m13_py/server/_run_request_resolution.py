# SPDX-License-Identifier: Apache-2.0
"""Single run-request authority boundary.

Every execution protocol must resolve a request here before simulator
construction.  The resolver binds and verifies a signed vehicle, rejects
runtime physics deltas on the signed lane, preserves the submitted positive
duration exactly, validates the final model, and only then computes the
effective request hash used by result provenance.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Iterator, Literal, Optional

from fastapi import HTTPException

from . import _provenance
from .earth_model_policy import DEFAULT_INTEGRATION_FRAME
from .schemas import (
    ActuatorRealizationIdentity,
    GncExecutionIdentity,
    GroundSurfaceKind,
    RunRequest,
    RunSnapshot,
)


RUN_RESOLVER_VERSION = 1
VehicleExecutionMode = Literal["signed", "sandbox"]
logger = logging.getLogger(__name__)


def _resolve_legacy_omitted_integration_frame(
    request: RunRequest,
) -> RunRequest:
    """Preserve the pre-ECEF wire meaning of an omitted/null frame.

    New missions and current browser clients explicitly send ``ecef`` through
    the shared UI default. Old direct callers did not have the field at all,
    and therefore historically executed flat NED without a geodetic origin.
    Pydantic retains omission in ``model_fields_set``; normalise it exactly once
    at this common REST/WS/Monte-Carlo authority boundary, before the effective
    request hash, snapshot, duration policy, or simulator is built.
    """

    if (
        request.integration_frame == DEFAULT_INTEGRATION_FRAME
        and "integration_frame" not in request.model_fields_set
    ):
        return request.model_copy(
            update={
                "integration_frame": "flat_ned",
                "round_earth_gravity_model": None,
            }
        )
    return request


def canonical_request_hash(request: RunRequest) -> str:
    """SHA-256 of the complete validated request wire shape."""

    payload = request.model_dump(
        mode="json",
        by_alias=True,
        exclude_none=False,
    )
    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _revalidate_preserving_concrete_request_type(
    request: RunRequest,
) -> RunRequest:
    """Run model validators without erasing internal request subtypes.

    Resolver updates use ``model_copy`` for deterministic, immutable
    transformations. A final validation pass is still required because
    ``model_copy`` deliberately does not rerun Pydantic validators. Recasting
    every request as ``RunRequest`` loses declared fields on internal subtypes
    such as ``ReferenceDesignRunRequest``; serializing first also loses fields
    marked ``exclude=True`` (the reference RK4 qualification seam).

    Reconstruct the concrete model from all of *its* declared fields instead.
    Public requests remain exactly ``RunRequest`` and still reject extras at
    their original API boundary, while sealed internal request contracts keep
    their complete typed payload.
    """

    concrete_type = type(request)
    declared_values = {
        field_name: getattr(request, field_name)
        for field_name in concrete_type.model_fields
    }
    # ``RunRequest._resolve_geodetic_target`` retains the authoritative
    # geodetic target and materialises ``target_pose`` for the simulator.  On
    # revalidation that derived pose must not be presented as a second
    # caller-supplied target: the public wire contract correctly rejects both
    # inputs together.  Remove only the deterministic derivative here; the
    # validator rebuilds it from ``target_geodetic`` and the launch origin.
    if declared_values.get("target_geodetic") is not None:
        declared_values["target_pose"] = None
    return concrete_type.model_validate(declared_values)


def canonical_execution_request_hash(
    request: RunRequest,
    *,
    vehicle_execution_mode: VehicleExecutionMode,
    signed_vehicle_hash: Optional[str],
    catalog_snapshot_sha256: Optional[str],
    resolver_version: int = RUN_RESOLVER_VERSION,
) -> str:
    """Hash the request plus every authority that can change its execution."""

    payload = {
        "request": request.model_dump(
            mode="json",
            by_alias=True,
            exclude_none=False,
        ),
        "execution_authority": {
            "vehicle_execution_mode": vehicle_execution_mode,
            "signed_vehicle_hash": signed_vehicle_hash,
            "catalog_snapshot_sha256": catalog_snapshot_sha256,
            "resolver_version": resolver_version,
        },
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True)
class ResolvedRunRequest:
    """Immutable provenance paired with the exact request sent to physics."""

    request: RunRequest
    submitted_request_hash: str
    effective_request_hash: str
    captured_at: str
    vehicle_execution_mode: VehicleExecutionMode
    vehicle_id: Optional[str]
    vehicle_record_version: Optional[int]
    signed_vehicle_hash: Optional[str]
    catalog_snapshot_sha256: Optional[str]
    catalog_id: Optional[str]
    catalog_archive: tuple[tuple[str, bytes], ...]
    resolver_version: int = RUN_RESOLVER_VERSION


def _raise_vehicle_resolution(
    *,
    status_code: int,
    message: str,
    vehicle_id: str,
    reason: str,
) -> None:
    # Keep authority failures diagnosable without logging the full request,
    # which may contain mission/operator data.  Uvicorn's access log only
    # records the 4xx status and otherwise hides the exact rejected fields.
    logger.warning(
        "vehicle request resolution rejected: vehicle_id=%s message=%s reason=%s",
        vehicle_id,
        message,
        reason,
    )
    raise HTTPException(
        status_code=status_code,
        detail={
            "message": message,
            "reason": reason,
            "vehicle_id": vehicle_id,
            "rule": (
                "Rules #67/#73/#75 and Rule #80 — signed vehicle execution identity and provenance"
            ),
        },
    )


def verify_signed_vehicle_execution_authority(vehicle_id: str):
    """Load one record snapshot and verify every sign-time authority link.

    This is the single authority gate shared by every execution protocol and
    the operator-facing ``execution-authority`` read endpoint.  A caller must
    never infer executable/signable status from UUID, ``signed_at``, or a
    manifest-shaped object alone.
    """

    from . import vehicles

    record = vehicles.vehicle_record_snapshot(vehicle_id)
    if record is None:
        _raise_vehicle_resolution(
            status_code=404,
            message=f"vehicle_id '{vehicle_id}' not found",
            vehicle_id=vehicle_id,
            reason=(
                "The requested vehicle record does not exist. Refresh the "
                "mission pin or select an existing signed vehicle."
            ),
        )
    assert record is not None

    if record.signed_at is None:
        _raise_vehicle_resolution(
            status_code=422,
            message="vehicle_id refers to an unsigned draft",
            vehicle_id=vehicle_id,
            reason=(
                "A signed execution may only use an immutable signed record. "
                "Unsigned work must run with vehicle_id omitted as sandbox."
            ),
        )
    if record.signed_manifest is None:
        _raise_vehicle_resolution(
            status_code=409,
            message="signed vehicle has no reproducible execution manifest",
            vehicle_id=vehicle_id,
            reason=(
                "This is a legacy signature that did not capture complete "
                "draft, catalog, and build provenance. Fork and re-sign it."
            ),
        )

    try:
        current_environment = _provenance.build_environment()
    except _provenance.BuildEnvironmentError as exc:
        _raise_vehicle_resolution(
            status_code=503,
            message="current execution build provenance is unavailable",
            vehicle_id=vehicle_id,
            reason=str(exc),
        )

    issues = vehicles.signed_record_provenance_issues(
        record,
        current_environment=current_environment,
    )
    if issues:
        _raise_vehicle_resolution(
            status_code=409,
            message="signed vehicle provenance verification failed",
            vehicle_id=vehicle_id,
            reason="; ".join(issues),
        )

    captured_catalog = record.signed_manifest.catalog_snapshot
    if captured_catalog is None:
        _raise_vehicle_resolution(
            status_code=409,
            message="signed vehicle has no sealed runtime catalog",
            vehicle_id=vehicle_id,
            reason="Fork and re-sign this legacy record.",
        )
    try:
        archive = vehicles.signed_catalog_archive(
            vehicle_id,
            captured_catalog,
        )
    except vehicles.SignedCatalogArchiveError as exc:
        _raise_vehicle_resolution(
            status_code=409,
            message="signed vehicle runtime catalog artifact is unavailable",
            vehicle_id=vehicle_id,
            reason=str(exc),
        )
    return record, archive


def _validate_sandbox_preset(preset: str) -> None:
    """Reject stale/non-catalog run identities before any physics consumer.

    Several warning collectors read catalog physics before the simulator
    factory's older unknown-preset guard. A stale browser/scenario id could
    therefore escape as an unstructured HTTP 500 from ``get_preset``. Keep
    one cheap identity check at the common REST/WS/Monte-Carlo resolver.
    """

    from .presets import list_preset_names

    if preset in list_preset_names():
        return
    raise HTTPException(
        status_code=404,
        detail={
            "message": f"unknown preset {preset!r}",
            "reason": (
                "The requested rocket id is not present in the runtime "
                "catalog. Select an exact id from /api/presets; variant "
                "display names are not executable catalog identities."
            ),
            "preset": preset,
            "rule": "Rules #13/#35/#68 — catalog identity must exist",
        },
    )


def resolve_run_request(submitted: RunRequest) -> ResolvedRunRequest:
    """Resolve the exact immutable request that physics will consume.

    ``RunRequest`` rejects non-positive durations at validation.  Once that
    boundary accepts a value, the value is operator authority: catalog mission
    horizons may be offered as UI defaults, but this runtime resolver must not
    extend or shorten the submitted duration.
    """

    submitted = _resolve_legacy_omitted_integration_frame(submitted)
    submitted_hash = canonical_request_hash(submitted)
    captured_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    if submitted.vehicle_id is None:
        _validate_sandbox_preset(submitted.preset)
        effective = submitted
        mode: VehicleExecutionMode = "sandbox"
        vehicle_version = submitted.vehicle_draft_version
        signed_hash = None
        catalog_hash = None
        catalog_id = None
        catalog_archive: tuple[tuple[str, bytes], ...] = ()
    else:
        from ._run_vehicle_binding import (
            resolve_immutable_signed_vehicle_request,
        )

        record, catalog_archive = verify_signed_vehicle_execution_authority(
            submitted.vehicle_id
        )
        captured_catalog = record.signed_manifest.catalog_snapshot
        assert captured_catalog is not None
        if (
            submitted.vehicle_draft_version is not None
            and submitted.vehicle_draft_version != record.version
        ):
            _raise_vehicle_resolution(
                status_code=409,
                message="vehicle version at submission is stale",
                vehicle_id=submitted.vehicle_id,
                reason=(
                    f"submitted version={submitted.vehicle_draft_version}; "
                    f"signed record version={record.version}. Reload the pinned "
                    "vehicle before running."
                ),
            )

        with _materialize_catalog_archive(
            captured_catalog.catalog_id,
            catalog_archive,
        ) as signed_catalog_root:
            effective, runtime_deltas = resolve_immutable_signed_vehicle_request(
                submitted,
                record.draft,
                catalog_root_override=signed_catalog_root,
            )
        if runtime_deltas:
            _raise_vehicle_resolution(
                status_code=422,
                message="signed vehicle cannot be modified at run time",
                vehicle_id=submitted.vehicle_id,
                reason=(
                    "Physical request fields differ from the signed artifact: "
                    + ", ".join(runtime_deltas)
                    + ". Omit vehicle_id for an explicitly sandboxed run, or "
                    "fork and sign the modified vehicle."
                ),
            )
        effective = effective.model_copy(
            update={
                "vehicle_id": record.id,
                "vehicle_draft_version": record.version,
                "preset_source": "signed-vehicle",
            }
        )
        mode = "signed"
        vehicle_version = record.version
        signed_hash = record.signed_hash
        catalog_hash = captured_catalog.root_sha256
        catalog_id = captured_catalog.catalog_id

    effective = _revalidate_preserving_concrete_request_type(effective)
    return ResolvedRunRequest(
        request=effective,
        submitted_request_hash=submitted_hash,
        effective_request_hash=canonical_execution_request_hash(
            effective,
            vehicle_execution_mode=mode,
            signed_vehicle_hash=signed_hash,
            catalog_snapshot_sha256=catalog_hash,
        ),
        captured_at=captured_at,
        vehicle_execution_mode=mode,
        vehicle_id=effective.vehicle_id,
        vehicle_record_version=vehicle_version,
        signed_vehicle_hash=signed_hash,
        catalog_snapshot_sha256=catalog_hash,
        catalog_id=catalog_id,
        catalog_archive=catalog_archive,
    )


def derive_resolved_run_request(
    base: ResolvedRunRequest,
    derived_request: RunRequest,
) -> ResolvedRunRequest:
    """Bind a deterministic internally-derived trial to an already verified base.

    Monte-Carlo resolves and verifies the signed artifact once, then derives
    bounded per-trial requests without consulting mutable stores or catalogs
    again.  The effective hash still covers every trial-specific seed and
    dispersion.
    """

    validated = _revalidate_preserving_concrete_request_type(derived_request)
    submitted_hash = canonical_request_hash(validated)
    effective_hash = canonical_execution_request_hash(
        validated,
        vehicle_execution_mode=base.vehicle_execution_mode,
        signed_vehicle_hash=base.signed_vehicle_hash,
        catalog_snapshot_sha256=base.catalog_snapshot_sha256,
        resolver_version=base.resolver_version,
    )
    return replace(
        base,
        request=validated,
        submitted_request_hash=submitted_hash,
        effective_request_hash=effective_hash,
        captured_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    )


@contextmanager
def _materialize_catalog_archive(
    catalog_id: str,
    archive: tuple[tuple[str, bytes], ...],
) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="m13_signed_catalog_") as tmp:
        root = Path(tmp)
        catalog_root = root / catalog_id
        catalog_root.mkdir(parents=True, exist_ok=False)
        for relative, content in archive:
            rel = PurePosixPath(relative)
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                raise RuntimeError(f"unsafe signed catalog artifact path: {relative!r}")
            destination = catalog_root.joinpath(*rel.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        yield root


@contextmanager
def materialized_catalog_root(
    resolved: ResolvedRunRequest,
) -> Iterator[Optional[Path]]:
    """Expose verified sign-time bytes to the legacy path-based loaders."""

    if resolved.vehicle_execution_mode != "signed":
        yield None
        return
    if resolved.catalog_id is None or not resolved.catalog_archive:
        raise RuntimeError("signed request has no materialized catalog archive")
    with _materialize_catalog_archive(
        resolved.catalog_id,
        resolved.catalog_archive,
    ) as root:
        yield root


def build_run_snapshot(
    resolved: ResolvedRunRequest,
    *,
    ground_surface_kind: GroundSurfaceKind,
    gnc_execution: Optional[GncExecutionIdentity] = None,
) -> RunSnapshot:
    """Build the protocol-independent identity record for one execution."""

    request = resolved.request
    design_case_json = (
        request.design_case.model_dump(mode="json", by_alias=False, exclude_none=True)
        if request.design_case is not None
        else None
    )
    design_case_hash = (
        hashlib.sha256(
            json.dumps(
                design_case_json,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        if design_case_json is not None
        else None
    )
    operator_choices: dict[str, Any] = {}
    request_json = request.model_dump(mode="json", by_alias=False, exclude_none=False)
    for field_name, field_info in RunRequest.model_fields.items():
        extra = field_info.json_schema_extra or {}
        if extra.get("audience") == "operator":
            operator_choices[field_name] = request_json[field_name]

    effective_gnc = gnc_execution or GncExecutionIdentity(
        closed_loop=False,
        mode="open_loop",
        derived_from_mission_type=False,
        navigation_backend=None,
        navigation_chain_stages=None,
        guidance_source="none",
        guidance_laws=[],
        control_backend=None,
        allocation_backend=None,
        actuator_realization=ActuatorRealizationIdentity(
            status="not_applicable",
            configured_channels=[],
            plant_backed_channels=[],
            unbacked_channels=[],
            reason="open-loop run has no allocator",
        ),
    )
    return RunSnapshot(
        request_hash=resolved.effective_request_hash,
        submitted_request_hash=resolved.submitted_request_hash,
        run_purpose=request.run_purpose,
        design_case=request.design_case,
        design_case_hash=design_case_hash,
        flight_workflow_eligible=(
            request.run_purpose == "mission_simulation" and request.design_case is None
        ),
        vehicle_draft_version=resolved.vehicle_record_version,
        mission_draft_version=request.mission_draft_version,
        captured_at=resolved.captured_at,
        ground_surface_kind=ground_surface_kind,
        operator_choices=operator_choices,
        gnc_execution=effective_gnc,
        vehicle_id=resolved.vehicle_id,
        vehicle_execution_mode=resolved.vehicle_execution_mode,
        signed_vehicle_hash=resolved.signed_vehicle_hash,
        catalog_snapshot_sha256=resolved.catalog_snapshot_sha256,
        resolver_version=resolved.resolver_version,
        launch_mode_at_run=request.launch_mode,
        scheduler_rates=request.scheduler_rates,
        wind_ned=(list(request.wind_ned) if request.wind_ned is not None else None),
        preset_source=request.preset_source,
    )
