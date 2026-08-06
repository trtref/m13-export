"""Phase-0B gates: v2 is archive-only and old producers do not exist."""
from __future__ import annotations

import asyncio
import base64
import inspect
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from m13_py.server import (
    _flight_package_wire as package_wire,
    approvals,
    burn,
    cert_pack,
    flight_packages,
    gcs,
    operational_missions,
)
from m13_py.server._flight_execution_containment import (
    FLIGHT_EXECUTION_CONTAINMENT_REASON,
    FlightExecutionV2ContainedError,
)
from m13_py.server._package_crypto import sha256_hex, sign_hash
from m13_py.server.firmware_upload import FirmwareUploader


def _seed(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode("ascii")


def _execution_record(
    monkeypatch: pytest.MonkeyPatch,
    *,
    signed: bool = False,
) -> flight_packages.FlightExecutionPackageRecord:
    package = flight_packages.FlightExecutionPackage(
        package_id="execution-v2",
        created_at=datetime(2026, 8, 5, tzinfo=timezone.utc),
        compiler_version="m13-flight-exec-1.0.0",
        flight_gnc_package_hash="a" * 64,
        hardware_configuration_hash="b" * 64,
        board_profiles=["pixhawk-6x"],
        compatible_firmware_hashes=["c" * 64],
        flight_phase_policy=flight_packages.FlightPhasePolicy(
            stage_burnout_times_s=[5.0],
            stage_ignition_delays_s=[0.0],
            burnout_accel_g=1.0,
            burnout_hold_s=0.2,
            burnout_detection_ratio=1.0,
            start_in_free_flight=False,
        ),
        lifecycle=[],
        capabilities=[],
        event_profiles=[],
    )
    digest = sha256_hex(package)
    if not signed:
        return flight_packages.FlightExecutionPackageRecord(
            package=package,
            payload_sha256=digest,
            compiled_by="engineer",
        )
    monkeypatch.setenv("JIHAD_EXECUTION_RELEASE_SIGNING_KEY", _seed(7))
    signature, public_key = sign_hash(
        digest, env_name="JIHAD_EXECUTION_RELEASE_SIGNING_KEY"
    )
    return flight_packages.FlightExecutionPackageRecord(
        package=package,
        payload_sha256=digest,
        status="signed",
        compiled_by="engineer",
        signed_at=datetime.now(timezone.utc),
        signed_by="operator",
        signer_role="flight_software_release_authority",
        signature_b64=signature,
        public_key_b64=public_key,
    )


def _assert_contained(exc: HTTPException, operation: str) -> None:
    assert exc.status_code == 409
    assert exc.detail["reason"] == FLIGHT_EXECUTION_CONTAINMENT_REASON
    assert exc.detail["operation"] == operation
    assert exc.detail["schema_version"] == "m13.flight-execution-package.v2"
    assert exc.detail["replacement_artifact"] == "FlightEventPlan"


def test_status_is_fail_closed_but_history_remains_enabled() -> None:
    status = flight_packages.read_flight_execution_authoring_status()
    assert status.reason == FLIGHT_EXECUTION_CONTAINMENT_REASON
    assert not status.authoring_enabled
    assert not status.signing_enabled
    assert not status.build_enabled
    assert not status.release_enabled
    assert not status.upload_enabled
    assert not status.operational_mission_enabled
    assert not status.certificate_signing_enabled
    assert status.history_read_enabled
    assert status.integrity_verification_enabled
    assert status.revocation_enabled


def test_old_request_dtos_workers_and_toolchain_producers_are_absent() -> None:
    for module, names in (
        (
            burn,
            (
                "BuildRequest", "SignRequest", "UploadRequest", "BurnManifest",
                "_BuildJob", "_BuildRegistry", "_run_build", "_run_real_build",
            ),
        ),
        (
            operational_missions,
            (
                "CreateOperationalMissionRequest", "UpdateOperationalMissionRequest",
                "ExpectedVersionRequest", "_release_context", "_build_package",
                "_wire", "mark_operational_mission_launched",
            ),
        ),
        (gcs, ("CreateFlightRequest", "ArmRequest", "ChecklistUpdate")),
        (cert_pack, ("GenerateRequest", "GenerateResponse", "SectionInfo")),
        (flight_packages, ("CreateFlightReleaseRequest",)),
        (
            approvals,
            (
                "BurnState",
                "CertificateRequest",
                "CertificateResponse",
                "_check_burn_signable",
                "_reset_burn",
            ),
        ),
    ):
        for name in names:
            assert not hasattr(module, name), f"retired symbol remains: {module.__name__}.{name}"


def test_all_containment_tombstones_have_no_request_body() -> None:
    app = FastAPI()
    for router in (
        flight_packages.router,
        burn.router,
        operational_missions.router,
        gcs.router,
        cert_pack.router,
        approvals.router,
    ):
        app.include_router(router)
    schema = app.openapi()["paths"]
    operations = (
        ("/api/flight-packages/execution/compile", "post"),
        ("/api/flight-packages/releases", "post"),
        ("/api/burn/build", "post"),
        ("/api/burn/sign", "post"),
        ("/api/burn/upload", "post"),
        ("/api/gcs/operational-missions", "post"),
        ("/api/gcs/flights", "post"),
        ("/api/gcs/flights/{flight_id}/checklist", "post"),
        ("/api/gcs/flights/{flight_id}/arm", "post"),
        ("/api/gcs/flights/{flight_id}/launch", "post"),
        ("/api/cert_pack/generate", "post"),
        ("/api/approvals/burn", "post"),
        ("/api/approvals/certificate", "post"),
    )
    for path, method in operations:
        assert "requestBody" not in schema[path][method], path


def test_compile_sign_and_release_tombstones_do_not_mutate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(HTTPException) as compile_refusal:
        flight_packages.compile_flight_execution(actor="operator")
    _assert_contained(compile_refusal.value, "compile")

    record = _execution_record(monkeypatch)
    monkeypatch.setattr(
        flight_packages, "get_flight_execution_record", lambda _package_id: record
    )
    monkeypatch.setattr(
        flight_packages,
        "_put",
        lambda *_args, **_kwargs: pytest.fail("contained path mutated storage"),
    )
    with pytest.raises(HTTPException) as sign_refusal:
        flight_packages.sign_flight_execution("execution-v2", actor="operator")
    _assert_contained(sign_refusal.value, "sign")
    with pytest.raises(HTTPException) as create_refusal:
        asyncio.run(flight_packages.create_flight_release(actor="operator"))
    _assert_contained(create_refusal.value, "release_create")
    with pytest.raises(HTTPException) as approve_refusal:
        flight_packages.approve_flight_release("release-v2", actor="operator")
    _assert_contained(approve_refusal.value, "release_approve")
    with pytest.raises(HTTPException) as release_sign_refusal:
        flight_packages.sign_flight_release("release-v2", actor="operator")
    _assert_contained(release_sign_refusal.value, "release_sign")


def test_unknown_historical_execution_stays_404_before_sign_tombstone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(_package_id: str):
        raise HTTPException(404, "unknown FlightExecutionPackage 'missing'")

    monkeypatch.setattr(flight_packages, "get_flight_execution_record", missing)
    with pytest.raises(HTTPException) as refusal:
        flight_packages.sign_flight_execution("missing", actor="operator")
    assert refusal.value.status_code == 404


def test_historical_execution_verify_read_list_and_revoke_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _execution_record(monkeypatch, signed=True)
    assert flight_packages.verify_flight_execution_record(record)
    monkeypatch.setattr(
        flight_packages, "get_flight_execution_record", lambda _package_id: record
    )
    assert flight_packages.read_flight_execution("execution-v2") is record
    monkeypatch.setattr(
        flight_packages,
        "_list",
        lambda kind, _model: [record.model_dump(mode="json")]
        if kind == "flight_execution"
        else [],
    )
    assert len(flight_packages.list_flight_execution()) == 1
    saved = []
    monkeypatch.setattr(
        flight_packages,
        "_put",
        lambda _kind, _package_id, value, **_kwargs: saved.append(value),
    )
    revoked = flight_packages.revoke_flight_execution(
        "execution-v2",
        flight_packages.RevokeRequest(reason="contained historical authority"),
        actor="operator",
    )
    assert revoked.status == "revoked"
    assert saved[0].revocation_reason == "contained historical authority"


@pytest.mark.parametrize(
    ("call", "operation"),
    [
        (lambda: asyncio.run(burn.post_build(actor="operator")), "build"),
        (lambda: asyncio.run(burn.post_sign(actor="operator")), "burn_sign"),
        (lambda: asyncio.run(burn.post_upload(actor="operator")), "upload"),
        (lambda: cert_pack.generate(actor="operator"), "cert_pack_generate"),
        (lambda: gcs.create_flight("operator"), "gcs_create_flight"),
        (lambda: asyncio.run(gcs.arm_flight("f", actor="operator")), "gcs_arm"),
        (lambda: asyncio.run(gcs.launch_flight("f", actor="operator")), "gcs_launch"),
    ],
)
def test_forward_boundaries_are_stable_tombstones(call, operation: str) -> None:
    with pytest.raises(HTTPException) as refusal:
        call()
    _assert_contained(refusal.value, operation)


@pytest.mark.parametrize(
    ("function", "args", "operation"),
    [
        (operational_missions.create_operational_mission, (), "operational_mission_create"),
        (
            operational_missions.create_operational_mission_revision,
            ("m",),
            "operational_mission_revision",
        ),
        (operational_missions.update_operational_mission, ("m",), "operational_mission_update"),
        (
            operational_missions.validate_operational_mission,
            ("m",),
            "operational_mission_validate",
        ),
        (
            operational_missions.approve_operational_mission,
            ("m",),
            "operational_mission_approve",
        ),
        (operational_missions.sign_operational_mission, ("m",), "operational_mission_sign"),
        (operational_missions.stage_operational_mission, ("m",), "operational_mission_stage"),
        (
            operational_missions.verify_staged_operational_mission,
            ("m",),
            "operational_mission_verify",
        ),
        (
            operational_missions.commit_operational_mission,
            ("m",),
            "operational_mission_commit",
        ),
        (operational_missions.abort_operational_mission, ("m",), "operational_mission_abort"),
    ],
)
def test_operational_forward_lifecycle_is_tombstoned(
    function, args: tuple[str, ...], operation: str
) -> None:
    with pytest.raises(HTTPException) as refusal:
        function(*args, actor="operator")
    _assert_contained(refusal.value, operation)


def test_burn_archive_is_durable_read_only(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(burn, "_BURN_DB_PATH", tmp_path / "burns.sqlite3")
    burn._reset_for_tests()
    burn._seed_historical_record_for_tests(
        {"id": "historical-build", "status": "success", "binary_hash": "sha256:abc"}
    )
    assert asyncio.run(burn.get_build("historical-build", actor="operator"))["status"] == "success"
    burn._simulate_restart_for_tests()
    listed = asyncio.run(burn.list_builds(actor="operator"))
    assert [row["id"] for row in listed["builds"]] == ["historical-build"]


def test_burn_archive_corruption_is_loud(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(burn, "_BURN_DB_PATH", tmp_path / "burns.sqlite3")
    burn._reset_for_tests()
    with burn._db_conn() as conn:
        conn.execute(
            "INSERT INTO burns(id,data,updated_at) VALUES(?,?,?)",
            ("broken", "[]", datetime.now(timezone.utc).isoformat()),
        )
    with pytest.raises(burn.BurnRecordCorruptError):
        burn._load_all_burn_records()


def test_burn_approval_and_certificate_are_tombstoned() -> None:
    with pytest.raises(HTTPException) as burn_refusal:
        approvals.submit_burn("operator")
    _assert_contained(burn_refusal.value, "burn_approve")

    with pytest.raises(HTTPException) as cert_refusal:
        approvals.issue_certificate("operator")
    _assert_contained(cert_refusal.value, "certificate_issue")

    with pytest.raises(HTTPException) as state_refusal:
        approvals.burn_state("operator")
    _assert_contained(state_refusal.value, "burn_state")


def test_direct_burn_clients_are_contained_before_challenge_mutation() -> None:
    approvals._reset_for_tests()
    challenge = approvals.ChallengeRequest(
        stageId="burn",
        pageNumber="8.4",
        artifactHash="a" * 64,
        summary="approve burn",
    )
    with pytest.raises(HTTPException) as challenge_refusal:
        approvals.challenge(challenge, actor="operator")
    _assert_contained(challenge_refusal.value, "burn_approve")
    assert approvals._CHALLENGES == {}

    approval = approvals.ApprovalRequest(
        stageId="burn",
        pageNumber="8.4",
        challenge="challenge",
        assertion="assertion",
        artifactHash="a" * 64,
        summary="approve burn",
    )
    with pytest.raises(HTTPException) as submit_refusal:
        approvals.submit(approval, actor="operator")
    _assert_contained(submit_refusal.value, "burn_approve")
    assert approvals._CHALLENGES == {}


class _WirePayload(BaseModel):
    schema_version: str


def test_jexe_serializers_are_unconditionally_tombstoned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _WirePayload(schema_version="m13.some-future-schema.v1")
    with pytest.raises(FlightExecutionV2ContainedError):
        package_wire.serialize_signed_package(
            kind="flight_execution",
            payload=payload,
            payload_sha256=sha256_hex(payload),
            signature_b64=None,
            public_key_b64=None,
        )
    with pytest.raises(FlightExecutionV2ContainedError):
        flight_packages.package_canonical_bytes(
            _execution_record(monkeypatch, signed=True)
        )


def test_hardware_preflight_uploader_has_no_runtime_package_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signature = inspect.signature(FirmwareUploader.upload_payload_set)
    assert "flight_gnc" not in signature.parameters
    assert "flight_execution" not in signature.parameters
    uploader = FirmwareUploader()
    monkeypatch.setattr(
        uploader,
        "_upload_section",
        lambda *_args, **_kwargs: pytest.fail("unexpected board write"),
    )
    with pytest.raises(TypeError):
        uploader.upload_payload_set(
            "swd",
            "pixhawk-6x",
            firmware=b"firmware",
            flight_execution=b"JEXE",
        )
