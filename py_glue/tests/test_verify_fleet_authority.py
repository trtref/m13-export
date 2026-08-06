"""Fleet Acceptance is durable, recomputed, and covered by Verify bytes."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import batch_runs, vehicles, verify  # noqa: E402


def _fleet_evidence(*, passed: bool):
    altitude_slices, artifact_hash = (
        batch_runs.load_fleet_launch_altitude_profile("Qabthah1")
    )
    request = batch_runs.BatchRunRequest(
        rocket_ids=["Qabthah1"],
        modes=["CATALOG_REFERENCE"],
        seeds=50,
        range_matrix_enabled=True,
        altitude_matrix_enabled=True,
        range_fractions=list(batch_runs.DEFAULT_FLEET_RANGE_FRACTIONS),
        launch_altitudes_m=[
            item["launch_altitude_m"] for item in altitude_slices
        ],
        launch_altitudes_by_rocket={
            "Qabthah1": [
                item["launch_altitude_m"] for item in altitude_slices
            ]
        },
        altitude_envelope_sha256=artifact_hash,
        gate={
            "cep_max_m": 15.0,
            "success_rate_min": 0.95,
            "fleet_median_cep_max_m": 15.0,
            "fleet_worst_cep_max_m": 15.0,
        },
    )
    n_success = 50 if passed else 25
    cells = []
    for altitude_slice in altitude_slices:
        launch_altitude_m = altitude_slice["launch_altitude_m"]
        envelope_max_range_m = altitude_slice["max_range_m"]
        for fraction in request.range_fractions or []:
            index = len(cells)
            cells.append({
            "rocket_id": "Qabthah1", "mode": "CATALOG_REFERENCE",
            "n_runs": 50, "n_success": n_success,
            "success_rate": n_success / 50,
            # CEP remains green in both branches. The FAIL branch proves that a
            # success-rate failure cannot be overwritten by the CEP summary.
            "cep_50_m": 0.5, "cep_90_m": 1.0, "cep_99_m": 1.2,
            "miss_max_m": 1.3, "miss_mean_m": 0.5,
            "range_bias_m": None, "cross_bias_m": None,
            "wall_time_s": 0.1, "passed": passed,
            "failure_reasons": [] if passed else ["success_rate 0.500 < 0.950"],
            "execution_source": "canonical_run_pipeline",
            "request_fingerprint_sha256": f"{index + 1:064x}",
            "radial_miss_p50_m": 0.5,
            "radial_miss_p90_m": 1.0,
            "radial_miss_p99_m": 1.2,
            "target_range_m": fraction * envelope_max_range_m,
            "target_cross_m": 0.0,
            "target_altitude_m": 0.0,
            "range_fraction": fraction,
            "envelope_max_range_m": envelope_max_range_m,
            "launch_altitude_m": launch_altitude_m,
            "launch_altitude_kind": altitude_slice["launch_altitude_kind"],
            "launch_ground_reference_altitude_msl_m": (
                altitude_slice["ground_reference_altitude_msl_m"]
            ),
            "altitude_envelope_sha256": artifact_hash,
            "launch_latitude_deg": altitude_slice["latitude_deg"],
            "launch_longitude_deg": altitude_slice["longitude_deg"],
            "atmosphere_profile_id": altitude_slice["atmosphere_profile_id"],
            "launch_site_id": altitude_slice["launch_site_id"],
            })
    report = batch_runs.BatchHarnessReportOut(
        seeds=50,
        base_seed=42,
        target=None,
        gate=request.gate,
        n_rockets=1,
        n_modes=1,
        range_matrix_enabled=True,
        altitude_matrix_enabled=True,
        n_range_scenarios=len(request.range_fractions or []),
        n_launch_altitude_scenarios=len(altitude_slices),
        launch_altitudes_m=list(request.launch_altitudes_m or []),
        launch_altitudes_by_rocket=dict(
            request.launch_altitudes_by_rocket or {}
        ),
        altitude_envelope_sha256=artifact_hash,
        n_pass=len(cells) if passed else 0,
        n_fail=0 if passed else len(cells),
        fleet_median_cep_90_m=1.0,
        fleet_worst_cep_90_m=1.0,
        overall_pass=passed,
        failure_reasons=(
            [] if passed
            else [f"{len(cells)} cell(s) failed CEP and/or success-rate gates"]
        ),
        wall_time_s=0.1,
        cells=cells,
        evidence_version=5,
        execution_source="canonical_run_pipeline",
        fleet_median_radial_p90_m=1.0,
        fleet_worst_radial_p90_m=1.0,
    )
    return request, report


def _persist_fleet(job_id: str, request, report) -> None:
    batch_runs._persist_snapshot(batch_runs._PersistedBatchJob(
        job_id=job_id,
        request=request,
        status="done",
        created_at=1.0,
        started_at=1.0,
        finished_at=2.0,
        report=report,
    ))


def test_completed_fleet_is_embedded_from_durable_server_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(batch_runs, "_DB_PATH", tmp_path / "batch.db")
    request, report = _fleet_evidence(passed=True)
    _persist_fleet("fleet-pass", request, report)

    evidence = verify._compute_verify_fleet_acceptance(
        verify.VerifyRunRequest(
            rocket_id="Qabthah1",
            fleet_job_id="fleet-pass",
        )
    )
    assert evidence.evaluation_status == "evaluated"
    assert evidence.overall_pass is True
    assert evidence.request == request
    assert evidence.report == report
    assert evidence.evidence_sha256
    assert verify._fleet_evidence_consistency_blockers(evidence) == []


def test_success_rate_failure_remains_unified_fleet_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(batch_runs, "_DB_PATH", tmp_path / "batch.db")
    request, report = _fleet_evidence(passed=False)
    assert report.fleet_median_cep_90_m < request.gate.cep_max_m
    assert report.fleet_worst_cep_90_m < request.gate.fleet_worst_cep_max_m
    _persist_fleet("fleet-rate-fail", request, report)

    evidence = verify._compute_verify_fleet_acceptance(
        verify.VerifyRunRequest(
            rocket_id="Qabthah1",
            fleet_job_id="fleet-rate-fail",
        )
    )
    assert evidence.overall_pass is False
    assert any("unified verdict is not PASS" in item for item in evidence.blockers)


def test_other_rocket_pass_cannot_authorize_selected_rocket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(batch_runs, "_DB_PATH", tmp_path / "batch.db")
    request, report = _fleet_evidence(passed=True)
    _persist_fleet("fleet-qabthah-pass", request, report)

    evidence = verify._compute_verify_fleet_acceptance(
        verify.VerifyRunRequest(
            rocket_id="BrahMos",
            fleet_job_id="fleet-qabthah-pass",
        )
    )

    assert evidence.overall_pass is False
    assert any(
        "must contain exactly Verify rocket 'BrahMos'" in blocker
        for blocker in evidence.blockers
    )


def test_multi_rocket_campaign_cannot_authorize_one_selected_rocket() -> None:
    request, report = _fleet_evidence(passed=True)
    request.rocket_ids.append("BrahMos")
    second = report.cells[0].model_copy(
        deep=True,
        update={"rocket_id": "BrahMos"},
    )
    report.cells.append(second)
    report.n_rockets = 2
    report.n_pass = 2
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-campaign",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence,
        expected_rocket_id="Qabthah1",
    )

    assert any("must contain exactly Verify rocket" in item for item in blockers)


def test_operator_relaxed_thresholds_cannot_authorize_selected_rocket() -> None:
    request, report = _fleet_evidence(passed=True)
    request.gate.cep_max_m = 1000.0
    request.gate.fleet_median_cep_max_m = 1000.0
    request.gate.fleet_worst_cep_max_m = 1000.0
    report.gate.cep_max_m = 1000.0
    report.gate.fleet_median_cep_max_m = 1000.0
    report.gate.fleet_worst_cep_max_m = 1000.0
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-relaxed-gates",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence,
        expected_rocket_id="Qabthah1",
    )

    assert any("fixed radial-miss P90 thresholds" in item for item in blockers)


def test_optional_single_range_and_altitude_can_authorize_selected_rocket() -> None:
    request, report = _fleet_evidence(passed=True)
    baseline_cell = report.cells[-1]
    request.range_matrix_enabled = False
    request.altitude_matrix_enabled = False
    request.range_fractions = [batch_runs.DEFAULT_FLEET_SINGLE_RANGE_FRACTION]
    request.launch_altitudes_m = [baseline_cell.launch_altitude_m]
    request.launch_altitudes_by_rocket = {
        "Qabthah1": [baseline_cell.launch_altitude_m]
    }
    report.cells = [report.cells[-1]]
    report.range_matrix_enabled = False
    report.altitude_matrix_enabled = False
    report.n_range_scenarios = 1
    report.n_launch_altitude_scenarios = 1
    report.launch_altitudes_m = list(request.launch_altitudes_m)
    report.launch_altitudes_by_rocket = dict(
        request.launch_altitudes_by_rocket
    )
    report.n_pass = 1
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-optional-single-cell",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence, expected_rocket_id="Qabthah1",
    )

    assert blockers == []


def test_fewer_than_fifty_seeds_per_range_cannot_authorize_selected_rocket() -> None:
    request, report = _fleet_evidence(passed=True)
    request.seeds = 25
    report.seeds = 25
    for cell in report.cells:
        cell.n_runs = 25
        cell.n_success = 25
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-insufficient-seeds",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence, expected_rocket_id="Qabthah1",
    )

    assert any("exactly 50 Monte Carlo seeds" in item for item in blockers)


def test_range_outside_measured_envelope_cannot_pass_verify() -> None:
    request, report = _fleet_evidence(passed=True)
    report.cells[-1].target_range_m = report.cells[-1].envelope_max_range_m + 1.0
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-outside-envelope",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence, expected_rocket_id="Qabthah1",
    )

    assert any("verdict is inconsistent" in item for item in blockers)


def test_randomised_altitude_range_cell_order_cannot_pass_verify() -> None:
    request, report = _fleet_evidence(passed=True)
    report.cells[0], report.cells[1] = report.cells[1], report.cells[0]
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-random-order",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence, expected_rocket_id="Qabthah1",
    )

    assert any("deterministic altitude-then-range order" in item for item in blockers)


def test_non_terrain_profile_launch_site_cannot_pass_verify() -> None:
    request, report = _fleet_evidence(passed=True)
    assert report.cells[0].launch_latitude_deg is not None
    report.cells[0].launch_latitude_deg += 1.0
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-wrong-site",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(
        evidence, expected_rocket_id="Qabthah1",
    )

    assert any("verdict is inconsistent" in item for item in blockers)


def test_verify_report_revalidates_selected_rocket_identity() -> None:
    request, fleet_report = _fleet_evidence(passed=True)
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, fleet_report)
    ).hexdigest()
    report = verify.VerifyJobReport(
        job_id="verify-other-rocket",
        overall_status=verify.SuiteStatus.PASS,
        started_at=1.0,
        finished_at=2.0,
        duration_s=1.0,
        rocket_id="BrahMos",
        fleet_acceptance=verify.VerifyFleetAcceptance(
            evaluation_status="evaluated",
            fleet_job_id="fleet-qabthah-pass",
            request=request,
            report=fleet_report,
            evidence_sha256=digest,
            overall_pass=True,
        ),
        suites=[],
    )

    blockers = verify.verify_report_fleet_blockers(report)

    assert any("must contain exactly Verify rocket 'BrahMos'" in b for b in blockers)


def test_vehicle_catalog_lineage_resolver_covers_clone_family_and_scratch() -> None:
    def record(draft: vehicles.VehicleDraft) -> vehicles.VehicleRecord:
        return vehicles.VehicleRecord(id="vehicle-1", owner_actor="operator", draft=draft)

    clone = vehicles.VehicleDraft(
        source="clone",
        clone_source="Qabthah1",
        physics_lineage={
            "kind": "library-clone",
            "representative_id": "Qabthah1",
        },
    )
    family = vehicles.VehicleDraft(
        source="new",
        physics_lineage={
            "kind": "family-default",
            "representative_id": "BrahMos",
        },
    )
    scratch = vehicles.VehicleDraft()

    assert verify._vehicle_catalog_lineage_id(record(clone)) == "Qabthah1"
    assert verify._vehicle_catalog_lineage_id(record(family)) == "BrahMos"
    assert verify._vehicle_catalog_lineage_id(record(scratch)) is None


def test_legacy_or_synthetic_fleet_evidence_cannot_authorize_verify() -> None:
    request, report = _fleet_evidence(passed=True)
    report.evidence_version = 1
    report.execution_source = "synthetic"
    report.cells[0].execution_source = "synthetic"
    report.cells[0].request_fingerprint_sha256 = ""
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-legacy-synthetic",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )
    blockers = verify._fleet_evidence_consistency_blockers(evidence)
    assert any("predates canonical runtime provenance" in item for item in blockers)
    assert any("execution_source" in item for item in blockers)
    assert any("RunRequest fingerprint" in item for item in blockers)


def test_fleet_counter_or_verdict_tamper_is_recomputed() -> None:
    request, report = _fleet_evidence(passed=True)
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-tamper",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )
    evidence.report.n_pass = 0
    blockers = verify._fleet_evidence_consistency_blockers(evidence)
    assert any("pass/fail counters" in item for item in blockers)
    assert any("evidence_sha256" in item for item in blockers)


def test_fleet_matrix_requires_each_requested_identity_exactly_once() -> None:
    request, report = _fleet_evidence(passed=True)
    request.rocket_ids.append("BrahMos")
    report.n_rockets = 2
    report.cells.append(report.cells[0].model_copy(deep=True))
    report.n_pass = 2
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-duplicate-cell",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(evidence)
    assert any("exactly cover the requested matrix" in item for item in blockers)


def test_fleet_pass_cannot_carry_contradictory_failure_reasons() -> None:
    request, report = _fleet_evidence(passed=True)
    report.cells[0].failure_reasons = ["contradictory reason"]
    report.failure_reasons = ["contradictory aggregate reason"]
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, report)
    ).hexdigest()
    evidence = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-contradictory-reasons",
        request=request,
        report=report,
        evidence_sha256=digest,
        overall_pass=True,
    )

    blockers = verify._fleet_evidence_consistency_blockers(evidence)
    assert any("PASS with failure reasons" in item for item in blockers)
    assert any("PASS with aggregate failure reasons" in item for item in blockers)


def test_hash_recipe_v5_covers_fleet_matrix_and_real_suite_case_counts() -> None:
    request, fleet_report = _fleet_evidence(passed=True)
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, fleet_report)
    ).hexdigest()
    fleet = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated", fleet_job_id="fleet-pass",
        request=request, report=fleet_report, evidence_sha256=digest,
        overall_pass=True,
    )
    suite = verify.SuiteReport(
        suite=verify.SuiteId.PROPERTY,
        status=verify.SuiteStatus.PASS,
        duration_s=0.1,
        cases_total=30,
        cases_passed=30,
    )
    report = verify.VerifyJobReport(
        job_id="verify-1", overall_status=verify.SuiteStatus.PASS,
        started_at=1.0, finished_at=2.0, duration_s=1.0,
        fleet_acceptance=fleet, suites=[suite],
        signed_hash_algorithm_version=verify.CURRENT_VERIFY_REPORT_HASH_VERSION,
    )
    v5 = json.loads(verify.canonical_verify_report_bytes(report))
    assert v5["fleet_acceptance"]["fleet_job_id"] == "fleet-pass"
    assert v5["fleet_acceptance"]["request"]["range_matrix_enabled"] is True
    assert v5["fleet_acceptance"]["request"]["altitude_matrix_enabled"] is True
    assert v5["suites"][0]["cases_passed"] == 30

    report.signed_hash_algorithm_version = 3
    v3 = json.loads(verify.canonical_verify_report_bytes(report))
    assert "fleet_acceptance" not in v3
    assert "cases_passed" not in v3["suites"][0]


def test_hash_recipe_v4_ignores_defaults_added_after_persistence() -> None:
    """Rule #78: loading a pre-matrix v4 row must preserve signed bytes."""
    request, fleet_report = _fleet_evidence(passed=True)
    digest = verify.hashlib.sha256(
        verify._canonical_fleet_evidence_bytes(request, fleet_report)
    ).hexdigest()
    fleet = verify.VerifyFleetAcceptance(
        evaluation_status="evaluated",
        fleet_job_id="fleet-pre-matrix",
        request=request,
        report=fleet_report,
        evidence_sha256=digest,
        overall_pass=True,
    )
    report = verify.VerifyJobReport(
        job_id="verify-pre-matrix",
        overall_status=verify.SuiteStatus.PASS,
        started_at=1.0,
        finished_at=2.0,
        duration_s=1.0,
        fleet_acceptance=fleet,
        suites=[verify.SuiteReport(
            suite=verify.SuiteId.PROPERTY,
            status=verify.SuiteStatus.PASS,
            duration_s=0.1,
            cases_total=30,
            cases_passed=30,
        )],
        signed_at=3.0,
        signed_by="operator",
        signed_hash_algorithm_version=4,
        signing_public_key_b64="legacy-v4-key",
    )

    # This is the exact field footprint that a durable v4 row carried before
    # Fleet added altitude/range matrix metadata.  The allow-lists make the
    # regression fixture immune to future Pydantic defaults.
    full = report.model_dump(mode="json")
    report_keys = (
        "job_id", "overall_status", "started_at", "finished_at",
        "duration_s", "vehicle_id", "simulation_scenario_id", "rocket_id", "gnc_id",
        "request_hash", "gnc_acceptance", "fleet_acceptance", "suites",
        "audit_id", "signed_at", "signed_by", "signed_hash", "signature",
        "signed_hash_algorithm_version", "signing_public_key_b64",
        "sign_audit_id",
    )
    request_keys = (
        "rocket_ids", "modes", "seeds", "base_seed", "duration_s", "dt",
        "workers", "launch_pitch_deg", "target", "gate",
    )
    fleet_report_keys = (
        "seeds", "base_seed", "target", "gate", "n_rockets", "n_modes",
        "n_pass", "n_fail", "fleet_median_cep_90_m",
        "fleet_worst_cep_90_m", "overall_pass", "failure_reasons",
        "wall_time_s", "cells", "evidence_version", "execution_source",
        "fleet_median_radial_p90_m", "fleet_worst_radial_p90_m",
    )
    cell_keys = (
        "rocket_id", "mode", "n_runs", "n_success", "success_rate",
        "cep_50_m", "cep_90_m", "cep_99_m", "miss_max_m", "miss_mean_m",
        "range_bias_m", "cross_bias_m", "wall_time_s", "passed",
        "failure_reasons", "execution_source", "request_fingerprint_sha256",
        "radial_miss_p50_m", "radial_miss_p90_m", "radial_miss_p99_m",
    )
    legacy = {key: full[key] for key in report_keys}
    legacy_fleet = legacy["fleet_acceptance"]
    legacy_fleet["request"] = {
        key: legacy_fleet["request"][key] for key in request_keys
    }
    legacy_fleet["report"] = {
        key: legacy_fleet["report"][key] for key in fleet_report_keys
    }
    legacy_fleet["report"]["cells"] = [
        {key: cell[key] for key in cell_keys}
        for cell in legacy_fleet["report"]["cells"]
    ]

    restored = verify.VerifyJobReport.model_validate(legacy)
    assert restored.fleet_acceptance is not None
    assert restored.fleet_acceptance.request is not None
    assert restored.fleet_acceptance.request.range_matrix_enabled is False
    expected = dict(legacy)
    for key in verify._VERIFY_HASH_EXCLUDE:
        expected.pop(key, None)
    expected_bytes = json.dumps(
        expected,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")

    actual_bytes = verify.canonical_verify_report_bytes(restored)
    assert actual_bytes == expected_bytes
    actual = json.loads(actual_bytes)
    assert "range_matrix_enabled" not in actual["fleet_acceptance"]["request"]
    assert "altitude_matrix_enabled" not in actual["fleet_acceptance"]["report"]
