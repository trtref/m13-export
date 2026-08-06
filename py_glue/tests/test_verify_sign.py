"""Wire-level tests for signed verification reports and acceptance evidence.

Coverage matrix:
    canonical_verify_report_bytes (4):
        1. Deterministic — same report → same bytes
        2. Excludes the 4 signing fields (idempotent re-sign)
        3. Sensitive to overall_status changes
        4. Sensitive to vehicle_id / simulation_scenario_id changes

    sign_verify_report endpoint (6):
        5. 404 — unknown job_id
        6. 409 — job has no report (not finished)
        7. 409 — overall_status != 'pass'
        8. 409 — already signed (re-sign prevention)
        9. 409 — partial PASS report is not a four-suite certificate
       10. 200 — signs a complete pass report

"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture(autouse=True)
def _isolate_durable_authority(tmp_path, monkeypatch):
    from m13_py.server import audit as _audit
    from m13_py.server import verify as _verify

    monkeypatch.setenv(
        "JIHAD_AUDIT_SIGNING_KEY",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    )
    monkeypatch.setattr(_audit, "_DB_PATH", tmp_path / "audit.db")
    monkeypatch.setattr(_verify, "_DB_PATH", tmp_path / "verify.db")
    _audit._reset_for_tests()
    _audit._load_signing_key(force=True)
    _verify._reset_for_tests()
    yield


# ─── Helpers ────────────────────────────────────────────────────────────


async def _register_job(rec) -> None:
    from m13_py.server import verify as _verify

    if rec.report is not None:
        rec.report.request_hash = hashlib.sha256(
            _verify.canonical_verify_request_bytes(rec.request)
        ).hexdigest()
    async with _verify._registry._lock:
        _verify._registry._jobs[rec.job_id] = rec


def _make_pass_report(
    job_id: str = "j-001",
    vehicle_id: str = "v-001",
    simulation_scenario_id: str = "m-001",
    vehicle_signed_hash: str = "c" * 64,
):
    from m13_py.server import batch_runs
    from m13_py.server.verify import (
        VerifyAcceptanceCheck,
        VerifyAcceptanceThresholds,
        VerifyFleetAcceptance,
        VerifyGncAcceptance,
        SuiteId,
        SuiteReport,
        SuiteStatus,
        VerifyJobReport,
    )

    from m13_py.server.acceptance import AcceptanceReport

    metrics = AcceptanceReport(
        command_kind="attitude",
        rise_time_s=0.2,
        settling_time_s=0.8,
        overshoot_pct=5.0,
        steady_state_error_pct=1.0,
        cross_coupling_pct=1.0,
        gain_margin_db=10.0,
        phase_margin_deg=45.0,
        command_to_motion_lag_ms=5.0,
    )
    thresholds = VerifyAcceptanceThresholds(
        rise_time_max_s=1.0,
        settling_time_max_s=2.0,
        command_to_motion_lag_max_ms=20.0,
    )
    pairs = (
        ("rise_time_s", metrics.rise_time_s, "<=", thresholds.rise_time_max_s),
        ("settling_time_s", metrics.settling_time_s, "<=", thresholds.settling_time_max_s),
        ("overshoot_pct", metrics.overshoot_pct, "<=", thresholds.overshoot_max_pct),
        ("steady_state_error_pct", metrics.steady_state_error_pct, "<=", thresholds.steady_state_error_max_pct),
        ("cross_coupling_pct", metrics.cross_coupling_pct, "<=", thresholds.cross_coupling_max_pct),
        ("gain_margin_db", metrics.gain_margin_db, ">=", thresholds.gain_margin_min_db),
        ("phase_margin_deg", metrics.phase_margin_deg, ">=", thresholds.phase_margin_min_deg),
        ("command_to_motion_lag_ms", metrics.command_to_motion_lag_ms, "<=", thresholds.command_to_motion_lag_max_ms),
    )
    evidence = VerifyGncAcceptance(
        evaluation_status="evaluated",
        gnc_id="g-001",
        gnc_signed_hash="b" * 64,
        control_backend="pid-cascade",
        metrics=metrics,
        thresholds=thresholds,
        checks=[
            VerifyAcceptanceCheck(
                metric=name, measured=value, comparator=op,
                limit=limit, passed=True,
            )
            for name, value, op, limit in pairs
        ],
        overall_pass=True,
    )
    range_fractions = list(batch_runs.DEFAULT_FLEET_RANGE_FRACTIONS)
    altitude_slices, artifact_hash = (
        batch_runs.load_fleet_launch_altitude_profile("Qabthah1")
    )
    fleet_request = batch_runs.BatchRunRequest(
        rocket_ids=["Qabthah1"],
        modes=["CATALOG_REFERENCE"],
        seeds=50,
        range_matrix_enabled=True,
        altitude_matrix_enabled=True,
        range_fractions=range_fractions,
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
    fleet_cells = [
        {
            "rocket_id": "Qabthah1",
            "mode": "CATALOG_REFERENCE",
            "n_runs": 50,
            "n_success": 50,
            "success_rate": 1.0,
            "cep_50_m": 0.5,
            "cep_90_m": 1.0,
            "cep_99_m": 1.2,
            "miss_max_m": 1.3,
            "miss_mean_m": 0.5,
            "range_bias_m": None,
            "cross_bias_m": None,
            "wall_time_s": 0.1,
            "passed": True,
            "failure_reasons": [],
            "execution_source": "canonical_run_pipeline",
            "request_fingerprint_sha256": "a" * 64,
            "radial_miss_p50_m": 0.5,
            "radial_miss_p90_m": 1.0,
            "radial_miss_p99_m": 1.2,
            "target_range_m": fraction * altitude_slice["max_range_m"],
            "target_cross_m": 0.0,
            "target_altitude_m": 0.0,
            "range_fraction": fraction,
            "envelope_max_range_m": altitude_slice["max_range_m"],
            "launch_altitude_m": altitude_slice["launch_altitude_m"],
            "launch_altitude_kind": altitude_slice["launch_altitude_kind"],
            "launch_ground_reference_altitude_msl_m": (
                altitude_slice["ground_reference_altitude_msl_m"]
            ),
            "altitude_envelope_sha256": artifact_hash,
            "launch_latitude_deg": altitude_slice["latitude_deg"],
            "launch_longitude_deg": altitude_slice["longitude_deg"],
            "atmosphere_profile_id": altitude_slice["atmosphere_profile_id"],
            "launch_site_id": altitude_slice["launch_site_id"],
        }
        for altitude_slice in altitude_slices
        for fraction in range_fractions
    ]
    fleet_report = batch_runs.BatchHarnessReportOut(
        seeds=50,
        base_seed=42,
        target=None,
        gate=fleet_request.gate,
        n_rockets=1,
        n_modes=1,
        range_matrix_enabled=True,
        altitude_matrix_enabled=True,
        n_range_scenarios=len(range_fractions),
        n_launch_altitude_scenarios=len(altitude_slices),
        launch_altitudes_m=list(fleet_request.launch_altitudes_m or []),
        launch_altitudes_by_rocket=dict(
            fleet_request.launch_altitudes_by_rocket or {}
        ),
        altitude_envelope_sha256=artifact_hash,
        n_pass=len(fleet_cells),
        n_fail=0,
        fleet_median_cep_90_m=1.0,
        fleet_worst_cep_90_m=1.0,
        overall_pass=True,
        wall_time_s=0.1,
        evidence_version=5,
        execution_source="canonical_run_pipeline",
        fleet_median_radial_p90_m=1.0,
        fleet_worst_radial_p90_m=1.0,
        cells=fleet_cells,
    )
    from m13_py.server import verify as _verify

    fleet_digest = hashlib.sha256(
        _verify._canonical_fleet_evidence_bytes(fleet_request, fleet_report)
    ).hexdigest()
    return VerifyJobReport(
        job_id=job_id,
        overall_status=SuiteStatus.PASS,
        started_at=1.0,
        finished_at=2.0,
        duration_s=1.0,
        vehicle_id=vehicle_id,
        vehicle_signed_hash=vehicle_signed_hash,
        simulation_scenario_id=simulation_scenario_id,
        rocket_id="Qabthah1",
        gnc_id="g-001",
        request_hash="a" * 64,
        gnc_acceptance=evidence,
        fleet_acceptance=VerifyFleetAcceptance(
            evaluation_status="evaluated",
            fleet_job_id="fleet-test",
            request=fleet_request,
            report=fleet_report,
            evidence_sha256=fleet_digest,
            overall_pass=True,
        ),
        suites=[
            SuiteReport(
                suite=suite,
                status=SuiteStatus.PASS,
                duration_s=0.0,
                cases_total=1,
                cases_passed=1,
            )
            for suite in SuiteId
        ],
    )


# ─── 1-4. canonical_verify_report_bytes ──────────────────────────────────


def test_b3_canonical_bytes_deterministic():
    """Rule #20 — same report → byte-exact output."""
    from m13_py.server.verify import canonical_verify_report_bytes

    r1 = _make_pass_report()
    r2 = _make_pass_report()
    assert canonical_verify_report_bytes(r1) == canonical_verify_report_bytes(r2)


def test_b3_canonical_bytes_bind_signer_metadata():
    """Rule #67 — signer, sign time, and public key are hash inputs."""
    from m13_py.server.verify import canonical_verify_report_bytes

    r_unsigned = _make_pass_report()
    r_signed = _make_pass_report()
    r_signed.signed_at = 999.0
    r_signed.signed_by = "alice"
    r_signed.signed_hash = "a" * 64
    r_signed.signature = "sig"
    r_signed.signing_public_key_b64 = "key"

    assert (
        canonical_verify_report_bytes(r_unsigned)
        != canonical_verify_report_bytes(r_signed)
    )


def test_b3_canonical_bytes_sensitive_to_overall_status():
    from m13_py.server.verify import SuiteStatus, canonical_verify_report_bytes

    r_pass = _make_pass_report()
    r_skip = _make_pass_report()
    r_skip.overall_status = SuiteStatus.SKIP
    h_pass = hashlib.sha256(canonical_verify_report_bytes(r_pass)).hexdigest()
    h_skip = hashlib.sha256(canonical_verify_report_bytes(r_skip)).hexdigest()
    assert h_pass != h_skip


def test_b3_canonical_bytes_sensitive_to_vehicle_mission():
    from m13_py.server.verify import canonical_verify_report_bytes

    r_a = _make_pass_report(vehicle_id="v-1", simulation_scenario_id="m-1")
    r_b = _make_pass_report(vehicle_id="v-2", simulation_scenario_id="m-1")
    r_c = _make_pass_report(vehicle_id="v-1", simulation_scenario_id="m-2")
    assert (
        canonical_verify_report_bytes(r_a)
        != canonical_verify_report_bytes(r_b)
    )
    assert (
        canonical_verify_report_bytes(r_a)
        != canonical_verify_report_bytes(r_c)
    )


def test_verify_authority_binds_signed_vehicle_hash_without_loading_draft():
    from m13_py.server.verify import validate_verify_report_authority

    expected = "c" * 64
    report = _make_pass_report(vehicle_signed_hash=expected)
    matching = validate_verify_report_authority(
        report,
        expected_vehicle_signed_hash=expected,
    )
    assert matching.identity_blockers == ()

    missing = report.model_copy(update={"vehicle_signed_hash": None})
    missing_verdict = validate_verify_report_authority(
        missing,
        expected_vehicle_signed_hash=expected,
    )
    assert any("is missing" in item for item in missing_verdict.identity_blockers)

    mismatched = report.model_copy(update={"vehicle_signed_hash": "d" * 64})
    mismatch_verdict = validate_verify_report_authority(
        mismatched,
        expected_vehicle_signed_hash=expected,
    )
    assert any("does not match" in item for item in mismatch_verdict.identity_blockers)


# ─── 5-9. sign_verify_report endpoint paths (registry-direct) ──────────


def _sign_via_router(job_id: str, actor: str = "alice"):
    """Call the real endpoint function without HTTP/auth plumbing."""
    from m13_py.server import verify as _verify
    async def prepare_and_sign():
        payload = await _verify.prepare_verify_signing_payload(job_id, actor)
        return await _verify.sign_verify_report(
            job_id,
            _verify.VerifySignRequest(
                preparation_id=payload.preparation_id,
                expected_payload_sha256=payload.payload_sha256,
                summary="test sign",
            ),
            actor,
        )
    return asyncio.run(prepare_and_sign())


def _prepare_via_router(job_id: str, actor: str = "alice"):
    from m13_py.server import verify as _verify

    return asyncio.run(
        _verify.prepare_verify_signing_payload(job_id, actor)
    )


def test_b3_sign_unknown_job_404():
    from fastapi import HTTPException

    from m13_py.server import verify as _verify

    _verify._registry.clear_for_tests()
    with pytest.raises(HTTPException) as exc:
        _sign_via_router("nonexistent")
    assert exc.value.status_code == 404
    assert "unknown" in str(exc.value.detail).lower()


def _make_minimal_request():
    """VerifyRunRequest needs ≥1 suite; PROPERTY is the cheapest."""
    from m13_py.server.verify import SuiteId, VerifyRunRequest

    return VerifyRunRequest(
        suites=[SuiteId.PROPERTY],
        rocket_id="Qabthah1",
        fleet_job_id="fleet-test",
    )


def test_b3_sign_unfinished_job_409():
    from fastapi import HTTPException

    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    _verify._registry.clear_for_tests()
    rec = _JobRecord("job-running", _make_minimal_request())
    rec.status = "running"
    asyncio.run(_register_job(rec))

    with pytest.raises(HTTPException) as exc:
        _sign_via_router("job-running")
    assert exc.value.status_code == 409
    assert "not ready" in exc.value.detail["message"]


def test_b3_sign_failed_status_409():
    from fastapi import HTTPException

    from m13_py.server import verify as _verify
    from m13_py.server.verify import (
        SuiteStatus,
        VerifyJobReport,
        _JobRecord,
    )

    _verify._registry.clear_for_tests()
    rec = _JobRecord("job-failed", _make_minimal_request())
    rec.status = "done"
    rec.report = VerifyJobReport(
        job_id="job-failed",
        overall_status=SuiteStatus.FAIL,
        started_at=1.0,
        finished_at=2.0,
        duration_s=1.0,
        suites=[],
    )
    asyncio.run(_register_job(rec))

    with pytest.raises(HTTPException) as exc:
        _sign_via_router("job-failed")
    assert exc.value.status_code == 409
    assert exc.value.detail["reason"] == "verify_evidence_incomplete"


def test_b3_sign_partial_pass_report_409():
    """A local PASS from one suite is not a four-suite certificate."""
    from fastapi import HTTPException

    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    _verify._registry.clear_for_tests()
    rec = _JobRecord("job-partial-pass", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-partial-pass")
    rec.report.suites = rec.report.suites[:1]
    asyncio.run(_register_job(rec))

    with pytest.raises(HTTPException) as exc:
        _sign_via_router("job-partial-pass")
    assert exc.value.status_code == 409
    assert exc.value.detail["reason"] == "verify_evidence_incomplete"
    assert any("missing" in item for item in exc.value.detail["suite_blockers"])


def test_b3_sign_already_signed_409():
    from fastapi import HTTPException

    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    _verify._registry.clear_for_tests()
    rec = _JobRecord("job-already", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-already")
    rec.report.signed_at = 100.0
    rec.report.signed_by = "alice"
    rec.report.signed_hash = "a" * 64
    asyncio.run(_register_job(rec))

    with pytest.raises(HTTPException) as exc:
        _sign_via_router("job-already")
    assert exc.value.status_code == 409
    assert "already signed" in exc.value.detail["message"]


def test_b3_sign_pass_report_succeeds():
    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    _verify._registry.clear_for_tests()
    rec = _JobRecord("job-pass", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-pass")
    asyncio.run(_register_job(rec))

    signed_report = _sign_via_router("job-pass", actor="bob")
    assert signed_report.signed_at is not None
    assert signed_report.signed_by == "bob"
    assert signed_report.signed_hash is not None
    assert len(signed_report.signed_hash) == 64
    assert all(c in "0123456789abcdef" for c in signed_report.signed_hash)
    assert signed_report.signature is not None
    assert signed_report.signing_public_key_b64 is not None
    assert signed_report.sign_audit_id is not None
    assert (
        signed_report.signed_hash_algorithm_version
        == _verify.CURRENT_VERIFY_REPORT_HASH_VERSION
    )
    assert not _verify.verify_report_cryptographic_blockers(signed_report)


def test_signing_payload_is_exact_persisted_canonical_bytes():
    """The reviewed string is byte-for-byte the candidate signature input."""
    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    rec = _JobRecord("job-preview", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-preview")
    rec.report.suites[0].summary = "سلامة البايتات"
    asyncio.run(_register_job(rec))

    payload = _prepare_via_router("job-preview", actor="alice")
    assert (
        payload.signed_hash_algorithm_version
        == _verify.CURRENT_VERIFY_REPORT_HASH_VERSION
    )
    reviewed = payload.canonical_json.encode("utf-8")
    assert len(reviewed) == payload.byte_length
    assert hashlib.sha256(reviewed).hexdigest() == payload.payload_sha256
    stored = _verify.get_job_for_authority("job-preview")
    assert stored is not None and stored.signing_preparation is not None
    assert reviewed == _verify.canonical_verify_report_bytes(
        stored.signing_preparation.candidate
    )

    _verify._simulate_restart_for_tests()
    restored = _prepare_via_router("job-preview", actor="alice")
    assert restored == payload


def test_sign_rejects_hash_other_than_reviewed_payload():
    from fastapi import HTTPException
    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    rec = _JobRecord("job-wrong-hash", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-wrong-hash")
    asyncio.run(_register_job(rec))
    payload = _prepare_via_router("job-wrong-hash")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_verify.sign_verify_report(
            "job-wrong-hash",
            _verify.VerifySignRequest(
                preparation_id=payload.preparation_id,
                expected_payload_sha256="0" * 64,
            ),
            "alice",
        ))
    assert exc.value.status_code == 409
    assert exc.value.detail["reason"] == "signing_payload_hash_mismatch"
    assert rec.report.signed_at is None


def test_acceptance_builds_all_eight_checks_from_signed_gnc(
    monkeypatch: pytest.MonkeyPatch,
):
    from m13_py.server import acceptance as _acceptance
    from m13_py.server import verify as _verify

    draft = {
        "control": {
            "backend": "pid-cascade",
            "gains": {"kp": 7.25, "ki": 0.4, "kd": 0.15},
        }
    }
    margin_gate = {
        "status": "passed", "control_backend": "pid-cascade",
        "vehicle_preset_id": "rocket-test",
        "worst_gm_db": 10.0, "worst_gm_mach": 2.0,
        "worst_pm_deg": 45.0, "worst_pm_mach": 2.0,
        "points_swept": 3,
    }
    canonical = _verify.gnc.canonical_gnc_signature_bytes(draft, margin_gate)
    record = SimpleNamespace(
        draft=draft, signed_at=1.0, signed_by="alice",
        signed_hash=hashlib.sha256(canonical).hexdigest(),
        sign_margin_gate=margin_gate,
    )
    monkeypatch.setattr(_verify.gnc, "get_gnc_draft", lambda _id: record)
    monkeypatch.setattr(
        _verify.controls_design,
        "vehicle_stability_sweep",
        lambda *_args, **_kwargs: SimpleNamespace(
            points=[object(), object(), object()],
            worst_gm_db=10.0, worst_gm_mach=2.0,
            worst_pm_deg=45.0, worst_pm_mach=2.0,
        ),
    )
    seen = {}

    def _configured_acceptance(_backend, **kwargs):
        seen["params"] = kwargs["control_params"]
        return _acceptance.AcceptanceReport(
            command_kind="attitude", rise_time_s=0.2,
            settling_time_s=0.8, overshoot_pct=5.0,
            steady_state_error_pct=1.0, cross_coupling_pct=1.0,
            gain_margin_db=999.0, phase_margin_deg=999.0,
            command_to_motion_lag_ms=5.0,
        )

    monkeypatch.setattr(
        _verify.acceptance,
        "compute_acceptance_report",
        _configured_acceptance,
    )
    request = _verify.VerifyRunRequest(
        suites=[_verify.SuiteId.PROPERTY],
        gnc_id="g-001",
        acceptance_targets=_verify.VerifyAcceptanceTargets(
            rise_time_max_s=1.0,
            settling_time_max_s=2.0,
            command_to_motion_lag_max_ms=20.0,
        ),
    )
    evidence = _verify._compute_verify_gnc_acceptance(request)
    assert evidence.evaluation_status == "evaluated"
    assert len(evidence.checks) == 8
    assert {check.metric for check in evidence.checks} == {
        "rise_time_s", "settling_time_s", "overshoot_pct",
        "steady_state_error_pct", "cross_coupling_pct",
        "gain_margin_db", "phase_margin_deg",
        "command_to_motion_lag_ms",
    }
    assert evidence.overall_pass is True
    assert seen["params"].pid_kp == 7.25
    assert seen["params"].pid_ki == 0.4
    assert seen["params"].pid_kd == 0.15
    assert evidence.metrics is not None
    assert evidence.metrics.gain_margin_db == 10.0
    assert evidence.metrics.phase_margin_deg == 45.0
    assert evidence.metrics.margin_source == "vehicle_trajectory"


def test_acceptance_check_drift_blocks_authority():
    """Signed summary rows cannot contradict the underlying metric block."""
    from m13_py.server import verify as _verify

    report = _make_pass_report("job-drift")
    assert report.gnc_acceptance is not None
    report.gnc_acceptance.checks[0].measured = 0.1
    blockers = _verify.verify_report_acceptance_blockers(report)
    assert any("measured value drifted" in item for item in blockers)


def test_acceptance_waived_vehicle_margin_gate_is_not_evaluable(
    monkeypatch: pytest.MonkeyPatch,
):
    from m13_py.server import verify as _verify

    draft = {"control": {"backend": "pid-cascade"}}
    margin_gate = {
        "status": "waived", "reason": "no-vehicle-lineage",
        "control_backend": "pid-cascade",
    }
    canonical = _verify.gnc.canonical_gnc_signature_bytes(draft, margin_gate)
    monkeypatch.setattr(
        _verify.gnc,
        "get_gnc_draft",
        lambda _id: SimpleNamespace(
            draft=draft, signed_at=1.0, signed_by="alice",
            signed_hash=hashlib.sha256(canonical).hexdigest(),
            sign_margin_gate=margin_gate,
        ),
    )
    evidence = _verify._compute_verify_gnc_acceptance(
        _verify.VerifyRunRequest(
            suites=[_verify.SuiteId.PROPERTY], gnc_id="g-001",
            acceptance_targets=_verify.VerifyAcceptanceTargets(
                rise_time_max_s=1.0, settling_time_max_s=2.0,
                command_to_motion_lag_max_ms=20.0,
            ),
        )
    )
    assert evidence.evaluation_status == "not_evaluable"
    assert evidence.overall_pass is False
    assert any("no passed vehicle" in item for item in evidence.blockers)


def test_acceptance_rejects_margin_gate_drift(
    monkeypatch: pytest.MonkeyPatch,
):
    from m13_py.server import verify as _verify

    draft = {"control": {"backend": "pid-cascade"}}
    margin_gate = {
        "status": "passed", "control_backend": "pid-cascade",
        "vehicle_preset_id": "rocket-test",
        "worst_gm_db": 99.0, "worst_gm_mach": 2.0,
        "worst_pm_deg": 45.0, "worst_pm_mach": 2.0,
        "points_swept": 3,
    }
    canonical = _verify.gnc.canonical_gnc_signature_bytes(draft, margin_gate)
    monkeypatch.setattr(
        _verify.gnc,
        "get_gnc_draft",
        lambda _id: SimpleNamespace(
            draft=draft, signed_at=1.0, signed_by="alice",
            signed_hash=hashlib.sha256(canonical).hexdigest(),
            sign_margin_gate=margin_gate,
        ),
    )
    monkeypatch.setattr(
        _verify.controls_design,
        "vehicle_stability_sweep",
        lambda *_args, **_kwargs: SimpleNamespace(
            points=[object(), object(), object()],
            worst_gm_db=10.0, worst_gm_mach=2.0,
            worst_pm_deg=45.0, worst_pm_mach=2.0,
        ),
    )
    evidence = _verify._compute_verify_gnc_acceptance(
        _verify.VerifyRunRequest(
            suites=[_verify.SuiteId.PROPERTY], gnc_id="g-001",
            acceptance_targets=_verify.VerifyAcceptanceTargets(
                rise_time_max_s=1.0, settling_time_max_s=2.0,
                command_to_motion_lag_max_ms=20.0,
            ),
        )
    )
    assert evidence.evaluation_status == "not_evaluable"
    assert any("does not match" in item for item in evidence.blockers)


def test_acceptance_time_target_failure_blocks_signing(
    monkeypatch: pytest.MonkeyPatch,
):
    from m13_py.server import acceptance as _acceptance
    from m13_py.server import verify as _verify

    draft = {"control": {"backend": "pid-cascade"}}
    margin_gate = {
        "status": "passed", "control_backend": "pid-cascade",
        "vehicle_preset_id": "rocket-test",
        "worst_gm_db": 10.0, "worst_gm_mach": 2.0,
        "worst_pm_deg": 45.0, "worst_pm_mach": 2.0,
        "points_swept": 3,
    }
    canonical = _verify.gnc.canonical_gnc_signature_bytes(draft, margin_gate)
    monkeypatch.setattr(
        _verify.gnc,
        "get_gnc_draft",
        lambda _id: SimpleNamespace(
            draft=draft, signed_at=1.0, signed_by="alice",
            signed_hash=hashlib.sha256(canonical).hexdigest(),
            sign_margin_gate=margin_gate,
        ),
    )
    monkeypatch.setattr(
        _verify.controls_design,
        "vehicle_stability_sweep",
        lambda *_args, **_kwargs: SimpleNamespace(
            points=[object(), object(), object()],
            worst_gm_db=10.0, worst_gm_mach=2.0,
            worst_pm_deg=45.0, worst_pm_mach=2.0,
        ),
    )
    monkeypatch.setattr(
        _verify.acceptance,
        "compute_acceptance_report",
        lambda _backend, **_kwargs: _acceptance.AcceptanceReport(
            command_kind="attitude", rise_time_s=2.0,
            settling_time_s=0.8, overshoot_pct=5.0,
            steady_state_error_pct=1.0, cross_coupling_pct=1.0,
            gain_margin_db=10.0, phase_margin_deg=45.0,
            command_to_motion_lag_ms=5.0,
        ),
    )
    evidence = _verify._compute_verify_gnc_acceptance(
        _verify.VerifyRunRequest(
            suites=[_verify.SuiteId.PROPERTY], gnc_id="g-001",
            acceptance_targets=_verify.VerifyAcceptanceTargets(
                rise_time_max_s=1.0, settling_time_max_s=2.0,
                command_to_motion_lag_max_ms=20.0,
            ),
        )
    )
    assert evidence.overall_pass is False
    assert evidence.checks[0].metric == "rise_time_s"
    assert evidence.checks[0].passed is False
    report = _make_pass_report()
    report.gnc_acceptance = evidence
    assert any(
        "rise_time_s" in item
        for item in _verify.verify_report_acceptance_blockers(report)
    )


def test_b3_concurrent_sign_requests_produce_one_authority_record():
    """Rule #71 — one succeeds; the serialized loser sees already-signed."""
    from fastapi import HTTPException

    from m13_py.server import verify as _verify
    from m13_py.server.verify import _JobRecord

    rec = _JobRecord("job-race", _make_minimal_request())
    rec.status = "done"
    rec.report = _make_pass_report("job-race")
    asyncio.run(_register_job(rec))

    async def invoke(actor: str):
        try:
            payload = await _verify.prepare_verify_signing_payload(
                "job-race", "alice"
            )
            return await _verify.sign_verify_report(
                "job-race",
                _verify.VerifySignRequest(
                    preparation_id=payload.preparation_id,
                    expected_payload_sha256=payload.payload_sha256,
                    summary=f"signed by {actor}",
                ),
                "alice",
            )
        except HTTPException as exc:
            return exc

    async def race():
        return await asyncio.gather(invoke("alice"), invoke("bob"))

    results = asyncio.run(race())
    successes = [item for item in results if not isinstance(item, HTTPException)]
    conflicts = [item for item in results if isinstance(item, HTTPException)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    assert conflicts[0].status_code == 409
    assert "already signed" in conflicts[0].detail["message"]
