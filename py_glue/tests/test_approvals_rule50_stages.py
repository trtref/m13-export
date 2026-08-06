# SPDX-License-Identifier: Apache-2.0
"""Rule #50 backend validators for active authoring stages.

The retired Burn approval path is covered by containment tests; it is not a
content-aware authoring gate anymore.

Unit-level: drives every accept + reject branch of the pure
``_check_*_signable`` functions by passing synthetic snapshot dicts
(camelCase keys — the same shape the frontend ships as ``verdictSnapshot``).
Each function mirrors a TS validator in
``web/src/lib/workflowGateValidator.ts`` 1:1 (Rule #14 cross-language parity).

@req SR-DSN-WORKFLOW-GATE-VALIDATOR-003..008 Rule #50 Rule #14
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest
from fastapi import HTTPException

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from m13_py.server.approvals import (  # noqa: E402
    ApprovalRequest,
    HardwareFindingWaiverRecord,
    HardwareWaiverRecordCorruptError,
    _check_gnc_signable,
    _check_hardware_signable,
    _check_mission_signable,
    _check_validate_signable,
    _check_vehicle_signable,
    _enforce_rule50,
    _evaluate_hardware_signable,
    parse_hardware_waiver_records,
    serialize_hardware_waiver_records,
)
from m13_py.server.hardware_approval_gate_generated import (  # noqa: E402
    HARDWARE_APPROVAL_PARITY_CORPUS,
    validate_hardware_approval_payload,
)
from m13_py.server import reference_trajectory  # noqa: E402


@pytest.fixture(autouse=True)
def _verified_generated_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep pure gate tests independent of the durable artifact store."""
    monkeypatch.setattr(
        reference_trajectory,
        "mission_reference_binding_issue",
        lambda trajectory, **kwargs: None,
    )


# ── valid fixtures (every gate passes) ──────────────────────────────────────
def _valid_vehicle() -> Dict[str, Any]:
    return {
        "name": "Approval contract vehicle",
        "family": "single_stage_tactical",
        "missionClass": "single-stage",
        "frame": {
            "length_m": 5.0,
            "diameter_m": 0.5,
            "fineness_ratio": 10.0,
            "wall_thickness_mm": 3.0,
        },
        "stages": [{
            "index": 1,
            "name": "Booster",
            "finConfig": "X",
            "finCount": 4,
            "propulsion": {
                "name": "Booster",
                "kind": "solid",
                "dry_mass_kg": 600.0,
                "propellant_mass_kg": 400.0,
                "solid": {
                    "nominal_thrust_N": 20_000.0,
                    "isp_s": 250.0,
                    "burn_time_s": 20.0,
                },
            },
        }],
        "massProperties": {
            "wet": {
                "mass_kg": 1000.0,
                "cg_x_m": 2.0,
                "inertia_kgm2": [100.0, 1000.0, 1000.0],
            },
            "dry": {
                "mass_kg": 600.0,
                "cg_x_m": 1.8,
                "inertia_kgm2": [60.0, 600.0, 600.0],
            },
        },
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
    }


def _valid_mission() -> Dict[str, Any]:
    return {
        "missionType": "ballistic",
        "launchSite": {
            "siteName": "Test range",
            "lat_deg": 15.0,
            "lon_deg": 44.0,
            "alt_m": 100.0,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary",
            "lat_deg": 16.0,
            "lon_deg": 45.0,
            "alt_m": 0.0,
            "facility": "Aim point",
            "radius_m": 50.0,
            "cep_m": 10.0,
            "tot_s": None,
        },
        "trajectory": {
            "activeGncReferenceHash": "a" * 64,
            "activeGncReferenceCaseId": "mission_generated_reference",
            "activeGncReferenceMissionSha256": "b" * 64,
            "activeGncReferenceRuntimeAcceptance": {
                "runtimeStatus": "accepted",
                "verificationScope": "software_sil",
                "hardwareValidationStatus": "hil_deferred",
            },
        },
        "success": {},
    }


def _valid_gnc() -> Dict[str, Any]:
    return {
        "navigation": {
            "backend": "ekf15",
            "q": [0.001] * 15,
            "r": [1.0] * 6,
        },
        "guidance": {"program": {"segments": []}},
        "control": {
            "backend": "pid-cascade",
            "gains": {"kp": 1.5, "ki": 0.05, "kd": 0.4},
        },
        "allocation": {"backend": "fins"},
        "discreteCommands": {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [],
        },
    }


def _valid_hardware() -> Dict[str, Any]:
    return {
        "configurationId": "hw-config-1",
        "version": 7,
        "configurationHash": "a" * 64,
        "topologyFingerprint": "b" * 64,
        "signedHash": "c" * 64,
    }


def _signed_hardware_record(**updates: Any) -> SimpleNamespace:
    values = {
        "version": 7,
        "configuration_hash": "a" * 64,
        "topology_fingerprint": "b" * 64,
        "signed_hash": "c" * 64,
        "signed_at": 1_721_600_000.0,
        "signature_b64": "signed",
        "owner_actor": "operator",
        "validation_result": SimpleNamespace(findings=[]),
    }
    values.update(updates)
    return SimpleNamespace(**values)


def _valid_validate() -> Dict[str, Any]:
    return {
        "lastAggregateJobId": "job-1",
        "lastOverallStatus": "pass",
        "suites": {
            "sensor_calibration": {"status": "pass"},
            "actuator_latency": {"status": "pass"},
            "power_budget": {"status": "pass"},
            "telemetry_link": {"status": "pass"},
        },
    }


# ── missing evidence ─────────────────────────────────────────────────────────
def test_none_snapshot_rejects_vehicle_and_hardware_authority() -> None:
    ok, reason = _check_vehicle_signable(None)
    assert ok is False
    assert "existing server vehicle record" in reason
    for fn in (
        _check_mission_signable,
        _check_gnc_signable,
        _check_validate_signable,
    ):
        ok, reason = fn(None)
        assert ok is True and reason == "", fn.__name__
    ok, reason = _check_hardware_signable(None)
    assert ok is False
    assert "signed hardwareconfigurationv2" in reason.lower()


# ── happy paths ─────────────────────────────────────────────────────────────
def test_valid_snapshots_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: _signed_hardware_record(),
    )
    assert _check_vehicle_signable(_valid_vehicle()) == (True, "")
    assert _check_mission_signable(_valid_mission()) == (True, "")
    assert _check_gnc_signable(_valid_gnc()) == (True, "")
    assert _check_hardware_signable(_valid_hardware()) == (True, "")
    assert _check_validate_signable(_valid_validate()) == (True, "")


def test_generated_hardware_contract_matches_canonical_parity_corpus() -> None:
    for case in HARDWARE_APPROVAL_PARITY_CORPUS:
        expected = (
            case["expected"]["ok"],
            case["expected"].get("reason", ""),
        )
        assert validate_hardware_approval_payload(case["payload"]) == expected, case[
            "name"
        ]


def test_hardware_approval_pins_server_hash_owner_and_crypto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _signed_hardware_record()
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: record,
    )
    verified: list[object] = []
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.verify_hardware_configuration_authority",
        lambda candidate: verified.append(candidate),
    )
    assert _check_hardware_signable(
        _valid_hardware(),
        actor="operator",
        artifact_hash="c" * 64,
    ) == (True, "")
    assert verified == [record]

    ok, reason = _check_hardware_signable(
        _valid_hardware(),
        actor="operator",
        artifact_hash="d" * 64,
    )
    assert ok is False
    assert "artifacthash" in reason.lower()

    ok, reason = _check_hardware_signable(
        _valid_hardware(),
        actor="intruder",
        artifact_hash="c" * 64,
    )
    assert ok is False
    assert "another actor" in reason.lower()


# ── vehicle reject branches ─────────────────────────────────────────────────
def test_vehicle_rejects_missing_family() -> None:
    snap = _valid_vehicle()
    snap["family"] = None
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False and "class" in reason.lower()


def test_vehicle_rejects_zero_geometry() -> None:
    snap = _valid_vehicle()
    snap["frame"] = {**snap["frame"], "length_m": 0.0}
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False and "greater than" in reason.lower()


def test_vehicle_rejects_no_stages() -> None:
    snap = _valid_vehicle()
    snap["stages"] = []
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False and "stage" in reason.lower()


def test_vehicle_rejects_unauthored_mass_single_stage() -> None:
    snap = _valid_vehicle()
    snap["massProperties"] = None  # single stage ⇒ mass must be authored
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False and "mass" in reason.lower()


def test_vehicle_rejects_powered_stage_without_propulsion() -> None:
    snap = _valid_vehicle()
    snap["stages"][0]["propulsion"] = None  # powered, not coast
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False and "propulsion" in reason.lower()


def test_vehicle_rejects_coast_stage_without_mass_wire_authority() -> None:
    # The role may be unpowered, but a signed stage still needs a dry-mass
    # source that the runtime wire consumes.
    snap = _valid_vehicle()
    booster = snap["stages"][0]
    booster["massProperties"] = snap["massProperties"]
    snap["stages"] = [
        booster,
        {
            "index": 2,
            "name": "Coast",
            "finConfig": "X",
            "finCount": 2,
            "role": "coast",
            "massProperties": snap["massProperties"],
        },
    ]
    snap["missionClass"] = "two-stage"
    snap["massProperties"] = None  # multi-stage ⇒ mass derived
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False
    assert "mass" in reason.lower()


@pytest.mark.parametrize("role", ["coast", "terminal", "payload_bus", "spacer"])
def test_vehicle_rejects_passive_role_without_mass_wire_authority(role: str) -> None:
    snap = _valid_vehicle()
    booster = snap["stages"][0]
    booster["massProperties"] = snap["massProperties"]
    snap["stages"] = [
        booster,
        {
            "index": 2,
            "name": "Passive stage",
            "finConfig": "X",
            "finCount": 2,
            "role": role,
            "massProperties": snap["massProperties"],
        },
    ]
    snap["missionClass"] = "two-stage"
    snap["massProperties"] = None
    ok, reason = _check_vehicle_signable(snap)
    assert ok is False
    assert "mass" in reason.lower()


def test_vehicle_accepts_explicit_coast_propulsion_even_without_passive_role() -> None:
    snap = _valid_vehicle()
    booster = snap["stages"][0]
    booster["massProperties"] = snap["massProperties"]
    snap["stages"] = [
        booster,
        {
            "index": 2,
            "name": "Warhead",
            "finConfig": "X",
            "finCount": 2,
            "role": "sustain",
            "propulsion": {
                "name": "Warhead",
                "kind": "coast",
                "dry_mass_kg": 107.217,
                "propellant_mass_kg": 0.0,
            },
            "massProperties": snap["massProperties"],
        },
    ]
    snap["missionClass"] = "two-stage"
    snap["massProperties"] = None
    assert _check_vehicle_signable(snap) == (True, "")


# ── mission reject branches ─────────────────────────────────────────────────
def test_mission_rejects_missing_regime() -> None:
    snap = _valid_mission()
    snap["missionType"] = None
    ok, reason = _check_mission_signable(snap)
    assert ok is False and "regime" in reason.lower()


def test_mission_rejects_missing_target_for_non_none_type() -> None:
    snap = _valid_mission()
    snap["target"] = None
    ok, reason = _check_mission_signable(snap)
    assert ok is False and "target" in reason.lower()


def test_mission_accepts_none_target_type_without_target() -> None:
    # data-collection sorties carry targetType='none' and no target spec.
    snap = _valid_mission()
    snap["missionType"] = "data-collection"
    snap["targetType"] = "none"
    snap["target"] = None
    assert _check_mission_signable(snap) == (True, "")


def test_mission_rejects_missing_success() -> None:
    snap = _valid_mission()
    snap["success"] = None
    ok, reason = _check_mission_signable(snap)
    assert ok is False and "success" in reason.lower()


@pytest.mark.parametrize("field", ["radius_m", "cep_m"])
def test_mission_approval_rejects_non_positive_stationary_target_dimension(
    field: str,
) -> None:
    snap = _valid_mission()
    snap["target"][field] = 0.0
    ok, reason = _check_mission_signable(snap)
    assert ok is False
    assert "greater than 0" in reason


def test_rule50_dispatch_rejects_zero_stationary_radius() -> None:
    snap = _valid_mission()
    snap["target"]["radius_m"] = 0.0
    body = ApprovalRequest(
        stageId="mission",
        pageNumber="2.10",
        challenge="challenge",
        assertion="assertion",
        artifactHash="mission-reference-hash",
        summary="must not approve an invalid target",
        verdictSnapshot=snap,
    )

    with pytest.raises(HTTPException) as caught:
        _enforce_rule50("operator", body)

    assert caught.value.status_code == 422
    assert "greater than 0" in str(caught.value.detail)


def test_mission_accepts_optional_reference_opt_out() -> None:
    snap = _valid_mission()
    snap["trajectory"] = None
    assert _check_mission_signable(snap) == (True, "")


def test_mission_accepts_verified_generated_reference() -> None:
    snap = _valid_mission()
    assert _check_mission_signable(snap) == (True, "")


# ── gnc reject branches ─────────────────────────────────────────────────────
def test_gnc_rejects_each_missing_section() -> None:
    for key, token in (
        ("navigation", "navigation"),
        ("guidance", "guidance"),
        ("control", "control"),
        ("allocation", "allocation"),
    ):
        snap = _valid_gnc()
        snap[key] = None
        ok, reason = _check_gnc_signable(snap)
        assert ok is False and token in reason.lower(), key


def test_gnc_rejects_missing_or_malformed_discrete_commands() -> None:
    snap = _valid_gnc()
    snap["discreteCommands"] = None
    ok, reason = _check_gnc_signable(snap)
    assert ok is False and "discrete commands" in reason.lower()

    snap = _valid_gnc()
    snap["discreteCommands"]["transitions"] = [
        {
            "stageNumber": 1,
            "separationTrigger": "condition_set",
            "conditions": None,
            "sequence": {
                "stopControlToBeltS": 0.03,
                "beltToPushS": 0.05,
                "pushToSeparationS": 0.0,
            },
            "ignitionDelayS": 0.0,
        }
    ]
    ok, reason = _check_gnc_signable(snap)
    assert ok is False and "discrete commands are invalid" in reason.lower()


def test_gnc_fused_reserve_accepts_merged_stack_without_separated_sections() -> None:
    snap = _valid_gnc()
    snap.update(
        {
            "gncMode": "fused-reserve",
            "guidance": None,
            "control": None,
            "allocation": None,
        }
    )
    assert _check_gnc_signable(snap) == (True, "")


def test_rule50_dispatch_accepts_fused_reserve_approval_snapshot() -> None:
    snap = _valid_gnc()
    snap.update(
        {
            "gncMode": "fused-reserve",
            "guidance": None,
            "control": None,
            "allocation": None,
        }
    )
    body = ApprovalRequest(
        stageId="gnc",
        pageNumber="3.7",
        challenge="challenge",
        assertion="assertion",
        artifactHash="fused-reference-hash",
        summary="Fused Reserve catalog reference",
        verdictSnapshot=snap,
        acknowledgePartial=True,
    )
    assert _enforce_rule50("operator", body) == ()


def test_gnc_rejects_backend_none() -> None:
    snap = _valid_gnc()
    snap["control"] = {"backend": None}
    ok, reason = _check_gnc_signable(snap)
    assert ok is False and "control" in reason.lower()


def test_gnc_rejects_missing_ekf_dimensions() -> None:
    snap = _valid_gnc()
    snap["navigation"]["q"] = []
    ok, reason = _check_gnc_signable(snap)
    assert ok is False
    assert "design q" in reason.lower()


def test_gnc_rejects_missing_control_gains() -> None:
    snap = _valid_gnc()
    snap["control"] = {"backend": "pid-cascade"}
    ok, reason = _check_gnc_signable(snap)
    assert ok is False
    assert "gains" in reason.lower()


# ── hardware authority branches ─────────────────────────────────────────────
def test_hardware_rejects_legacy_browser_readiness_snapshot() -> None:
    ok, reason = _check_hardware_signable(
        {"inventory": [], "calibrationCompleted": True}
    )
    assert ok is False
    assert "legacy hardware draft" in reason.lower()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", 8),
        ("configurationHash", "d" * 64),
        ("topologyFingerprint", "e" * 64),
        ("signedHash", "f" * 64),
    ],
)
def test_hardware_rejects_stale_or_mismatched_identity(
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: Any,
) -> None:
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: _signed_hardware_record(),
    )
    snapshot = _valid_hardware()
    snapshot[field] = value
    ok, reason = _check_hardware_signable(snapshot)
    assert ok is False
    assert "stale, mismatched, or unsigned" in reason.lower()


@pytest.mark.parametrize(
    "record_update",
    [{"signed_at": None}, {"signature_b64": None}, {"signed_hash": None}],
)
def test_hardware_rejects_unsigned_server_record(
    monkeypatch: pytest.MonkeyPatch,
    record_update: Dict[str, Any],
) -> None:
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: _signed_hardware_record(**record_update),
    )
    ok, reason = _check_hardware_signable(_valid_hardware())
    assert ok is False
    assert "unsigned" in reason.lower()


def _warning_finding() -> SimpleNamespace:
    return SimpleNamespace(
        severity="warning",
        code="power-margin-low",
        field_path="power.rails[0]",
        node_id=None,
        edge_id=None,
    )


def _error_finding() -> SimpleNamespace:
    return SimpleNamespace(
        severity="error",
        code="unknown-board",
        field_path="board.component_id",
        node_id="board/pixhawk",
        edge_id=None,
    )


def test_hardware_server_warning_requires_typed_operator_waiver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _signed_hardware_record(
        validation_result=SimpleNamespace(findings=[_warning_finding()])
    )
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: record,
    )
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.verify_hardware_configuration_authority",
        lambda _record: None,
    )

    ok, reason = _check_hardware_signable(
        _valid_hardware(),
        actor="operator",
        artifact_hash="c" * 64,
    )
    assert ok is False
    assert "requires an operator waiver reason" in reason

    snapshot = {
        **_valid_hardware(),
        "findings": [
            {
                "severity": "warning",
                "code": "power-margin-low",
                "fieldPath": "power.rails[0]",
                "nodeId": None,
                "edgeId": None,
            }
        ],
        "waivers": [
            {
                "findingCode": "power-margin-low",
                "fieldPath": "power.rails[0]",
                "nodeId": None,
                "edgeId": None,
                "reason": "Bench current margin was reviewed for this revision.",
            }
        ],
    }
    stamped_at = datetime(2026, 7, 21, 12, 30, tzinfo=timezone.utc)
    evaluation = _evaluate_hardware_signable(
        snapshot,
        actor="operator",
        artifact_hash="c" * 64,
        waiver_timestamp=stamped_at,
    )
    assert evaluation.ok is True
    assert len(evaluation.waivers) == 1
    waiver = evaluation.waivers[0]
    assert waiver.finding_code == "power-margin-low"
    assert waiver.reason.startswith("Bench current margin")
    assert waiver.actor == "operator"
    assert waiver.timestamp == stamped_at


def test_hardware_server_error_cannot_be_hidden_or_waived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = _signed_hardware_record(
        validation_result=SimpleNamespace(findings=[_error_finding()])
    )
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.read_hardware_configuration",
        lambda _configuration_id: record,
    )
    monkeypatch.setattr(
        "m13_py.server.hardware_configurations.verify_hardware_configuration_authority",
        lambda _record: None,
    )
    ok, reason = _check_hardware_signable(
        _valid_hardware(),
        actor="operator",
        artifact_hash="c" * 64,
    )
    assert ok is False
    assert "cannot be waived or approved" in reason


def test_hardware_waiver_actor_and_timestamp_are_not_client_authorable() -> None:
    snapshot = {
        **_valid_hardware(),
        "findings": [
            {
                "severity": "warning",
                "code": "power-margin-low",
                "fieldPath": "power.rails[0]",
            }
        ],
        "waivers": [
            {
                "findingCode": "power-margin-low",
                "fieldPath": "power.rails[0]",
                "reason": "Attempted forged attribution.",
                "actor": "flight-director",
                "timestamp": "2026-07-21T00:00:00Z",
            }
        ],
    }
    ok, reason = _check_hardware_signable(snapshot)
    assert ok is False
    assert "server-authored" in reason


def test_hardware_waiver_record_round_trips_typed_audit_suffix() -> None:
    record = HardwareFindingWaiverRecord(
        findingCode="power-margin-low",
        fieldPath="power.rails[0]",
        reason="Reviewed measured rail current.",
        actor="operator",
        timestamp=datetime(2026, 7, 21, 12, 30, tzinfo=timezone.utc),
    )
    notes = "assertion_len=64" + serialize_hardware_waiver_records((record,))
    assert parse_hardware_waiver_records(notes) == (record,)


def test_hardware_waiver_record_corruption_fails_loud() -> None:
    with pytest.raises(HardwareWaiverRecordCorruptError):
        parse_hardware_waiver_records(
            'assertion_len=64 hardware_waivers_json=[{"reason":"missing identity"}]'
        )


# ── validate reject branches (mirrors verify) ───────────────────────────────
def test_validate_rejects_no_aggregate_run() -> None:
    snap = _valid_validate()
    snap["lastAggregateJobId"] = None
    ok, reason = _check_validate_signable(snap)
    assert ok is False and "run" in reason.lower()


def test_validate_rejects_aggregate_fail() -> None:
    snap = _valid_validate()
    snap["lastOverallStatus"] = "fail"
    ok, reason = _check_validate_signable(snap)
    assert ok is False and "fail" in reason.lower()


def test_validate_rejects_idle_probe_despite_pass_aggregate() -> None:
    snap = _valid_validate()
    snap["suites"]["power_budget"] = {"status": "idle"}
    ok, reason = _check_validate_signable(snap)
    assert ok is False and "power_budget" in reason


def test_validate_rejects_skipped_probe() -> None:
    snap = _valid_validate()
    snap["suites"]["telemetry_link"] = {"status": "skip"}
    ok, reason = _check_validate_signable(snap)
    assert ok is False and "skip" in reason.lower()
