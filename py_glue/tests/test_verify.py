"""Tests for ``verify.py`` — Phase 13 J-13.1 orchestrator.

Covers the orchestrator contract that Stage 5's UI depends on:

  * Lifecycle: ``POST /run`` → poll ``GET /jobs/{id}`` → fetch
    ``/jobs/{id}/report`` once status flips to ``done``.
  * Aggregation: any ``fail`` → overall ``fail``; any ``skip`` → ``skip``;
    incomplete evidence never becomes PASS, and a runner that raises is
    captured as ``error`` without aborting later suites.
  * Audit chain: every finished job writes one ``approve``/``reject``
    row with the suites + identifiers preserved in ``notes``.
  * WebSocket: late subscribers replay the buffered events.
  * Sentinel realism: unsigned vehicle / missing rocket id surface as
    issues, not silent passes.

@req SR-VER-001 @req SR-VER-004
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_VERIFY = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_VERIFY)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, vehicles, verify  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.verify import (  # noqa: E402
    SuiteId,
    SuiteIssue,
    SuiteReport,
    SuiteStatus,
    VerifyContext,
    _resolve_suite_preset,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_VERIFY
    # Orchestrator unit tests do not launch the native sanitizer campaign on
    # every fixture. Dedicated tests below explicitly remove this override and
    # inject bounded project-runner evidence.
    monkeypatch.setenv("JIHAD_SANITIZER_CMD", "")
    monkeypatch.delenv("JIHAD_SANITIZER_KIND", raising=False)
    monkeypatch.delenv("JIHAD_SANITIZER_TIMEOUT_S", raising=False)
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    monkeypatch.setattr(verify, "_DB_PATH", tmp_path / "verify_jobs.db")
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    vehicles._reset_for_tests()
    missions._reset_for_tests()
    verify._reset_for_tests()
    # These orchestrator tests isolate suite/audit behaviour. Supply a
    # deterministic complete Rule #17 block; dedicated acceptance tests below
    # exercise real GNC identity resolution and threshold failures.
    from m13_py.server.acceptance import AcceptanceReport

    def _passing_acceptance(request):
        # The production evaluator binds this identity from request.gnc_id.
        # Keep the orchestrator-only fixture internally coherent as well.
        request.gnc_id = "g-test"
        metrics = AcceptanceReport(
            command_kind="attitude", rise_time_s=0.2,
            settling_time_s=0.8, overshoot_pct=5.0,
            steady_state_error_pct=1.0, cross_coupling_pct=1.0,
            gain_margin_db=10.0, phase_margin_deg=45.0,
            command_to_motion_lag_ms=5.0,
        )
        thresholds = verify.VerifyAcceptanceThresholds(
            rise_time_max_s=1.0, settling_time_max_s=2.0,
            command_to_motion_lag_max_ms=20.0,
        )
        limits = (
            ("rise_time_s", 0.2, "<=", 1.0),
            ("settling_time_s", 0.8, "<=", 2.0),
            ("overshoot_pct", 5.0, "<=", 30.0),
            ("steady_state_error_pct", 1.0, "<=", 5.0),
            ("cross_coupling_pct", 1.0, "<=", 10.0),
            ("gain_margin_db", 10.0, ">=", 6.0),
            ("phase_margin_deg", 45.0, ">=", 30.0),
            ("command_to_motion_lag_ms", 5.0, "<=", 20.0),
        )
        return verify.VerifyGncAcceptance(
            evaluation_status="evaluated", gnc_id="g-test",
            gnc_signed_hash="b" * 64, control_backend="pid-cascade",
            metrics=metrics, thresholds=thresholds,
            checks=[
                verify.VerifyAcceptanceCheck(
                    metric=name, measured=value, comparator=op,
                    limit=limit, passed=True,
                )
                for name, value, op, limit in limits
            ],
            overall_pass=True,
        )

    monkeypatch.setattr(verify, "_compute_verify_gnc_acceptance", _passing_acceptance)

    def _passing_fleet(request):
        request.fleet_job_id = "fleet-test"
        selected_rocket_id = request.rocket_id or "Qabthah1"
        range_fractions = list(verify.batch_runs.DEFAULT_FLEET_RANGE_FRACTIONS)
        altitude_slices, artifact_hash = (
            verify.batch_runs.load_fleet_launch_altitude_profile(
                selected_rocket_id
            )
        )
        fleet_request = verify.batch_runs.BatchRunRequest(
            rocket_ids=[selected_rocket_id],
            modes=["CATALOG_REFERENCE"],
            seeds=50,
            range_matrix_enabled=True,
            altitude_matrix_enabled=True,
            range_fractions=range_fractions,
            launch_altitudes_m=[
                item["launch_altitude_m"] for item in altitude_slices
            ],
            launch_altitudes_by_rocket={
                selected_rocket_id: [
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
                "rocket_id": selected_rocket_id,
                "mode": "CATALOG_REFERENCE",
                "n_runs": 50, "n_success": 50, "success_rate": 1.0,
                "cep_50_m": 0.5, "cep_90_m": 1.0, "cep_99_m": 1.2,
                "miss_max_m": 1.3, "miss_mean_m": 0.5,
                "range_bias_m": None, "cross_bias_m": None,
                "wall_time_s": 0.1, "passed": True,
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
        fleet_report = verify.batch_runs.BatchHarnessReportOut(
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
        digest = verify.hashlib.sha256(
            verify._canonical_fleet_evidence_bytes(fleet_request, fleet_report)
        ).hexdigest()
        return verify.VerifyFleetAcceptance(
            evaluation_status="evaluated",
            fleet_job_id="fleet-test",
            request=fleet_request,
            report=fleet_report,
            evidence_sha256=digest,
            overall_pass=True,
        )

    monkeypatch.setattr(verify, "_compute_verify_fleet_acceptance", _passing_fleet)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    client = TestClient(create_app())
    token = _login(client, "alice", "passa")
    client.headers.update(_h(token))
    return client


def _login(client: TestClient, user: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _prepare_and_sign(
    client: TestClient, job_id: str, token: str, summary: str,
):
    prepared = client.post(
        f"/api/verify/jobs/{job_id}/signing-payload", headers=_h(token)
    )
    assert prepared.status_code == 200, prepared.text
    payload = prepared.json()
    return client.post(
        f"/api/verify/jobs/{job_id}/sign",
        json={
            "preparation_id": payload["preparation_id"],
            "expected_payload_sha256": payload["payload_sha256"],
            "summary": summary,
        },
        headers=_h(token),
    )


def _wait_for_done(
    client: TestClient,
    job_id: str,
    timeout_s: float = 5.0,
    *,
    headers: dict[str, str] | None = None,
) -> dict:
    """Poll ``GET /jobs/{id}`` until status leaves ``queued``/``running``."""
    import time as _t

    deadline = _t.time() + timeout_s
    while _t.time() < deadline:
        r = client.get(f"/api/verify/jobs/{job_id}", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        if body["status"] in ("done", "failed"):
            return body
        _t.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish in {timeout_s}s")


def _create_signed_verify_identity(client: TestClient) -> dict[str, str]:
    """Create the complete rocket↔vehicle↔mission identity real suites require."""
    tok = _login(client, "alice", "passa")
    vehicle_payload = {
        "name": "VerifyVehicle",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": "Qabthah1",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5, "diameterM": 0.13, "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [{
            "index": 1, "name": "Booster",
            "finConfig": "X", "finCount": 4,
        }],
    }
    vehicle = client.post(
        "/api/vehicles", json=vehicle_payload, headers=_h(tok)
    )
    assert vehicle.status_code == 201, vehicle.text
    vehicle_id = vehicle.json()["id"]
    signed_vehicle = client.post(
        f"/api/vehicles/{vehicle_id}/sign",
        json={"acknowledgePartial": True}, headers=_h(tok),
    )
    assert signed_vehicle.status_code == 200, signed_vehicle.text

    mission = client.post("/api/design/simulation-scenarios", json={
        "missionType": "ballistic",
        "vehicleId": vehicle_id,
        "launchSite": {
            "country": "US", "siteName": "Range", "latDeg": 32.0,
            "lonDeg": -106.0, "altM": 1200.0,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary", "latDeg": 32.5, "lonDeg": -106.2,
            "altM": 1000.0, "facility": "X", "radiusM": 100.0,
            "cepM": 5.0, "totS": None,
        },
    }, headers=_h(tok))
    assert mission.status_code == 201, mission.text
    simulation_scenario_id = mission.json()["id"]
    signed_mission = client.post(
        f"/api/design/simulation-scenarios/{simulation_scenario_id}/sign",
        json={"acknowledgePartial": True}, headers=_h(tok),
    )
    assert signed_mission.status_code == 200, signed_mission.text
    return {
        "rocket_id": "Qabthah1",
        "vehicle_id": vehicle_id,
        "simulation_scenario_id": simulation_scenario_id,
    }


# Stub runners — let tests force PASS/FAIL/ERROR/SKIP without exercising
# the real suites (the real ones are also fast, but we need determinism
# for aggregation + audit assertions).


def _stub_pass(suite: SuiteId) -> verify.SuiteRunner:
    def _run(ctx: VerifyContext) -> SuiteReport:
        return SuiteReport(suite=suite, status=SuiteStatus.PASS, duration_s=0.001,
                           cases_total=1, cases_passed=1,
                           summary=f"{suite.value} stub pass")
    return _run


def _stub_fail(suite: SuiteId) -> verify.SuiteRunner:
    def _run(ctx: VerifyContext) -> SuiteReport:
        return SuiteReport(
            suite=suite, status=SuiteStatus.FAIL, duration_s=0.001,
            cases_total=1, cases_failed=1,
            issues=[SuiteIssue(severity="error", code="STUB", message="stub fail")],
            summary=f"{suite.value} stub fail",
        )
    return _run


def _stub_skip(suite: SuiteId) -> verify.SuiteRunner:
    def _run(ctx: VerifyContext) -> SuiteReport:
        return SuiteReport(suite=suite, status=SuiteStatus.SKIP, duration_s=0.0,
                           cases_total=1, cases_skipped=1,
                           summary=f"{suite.value} stub skip")
    return _run


def _stub_raise(suite: SuiteId) -> verify.SuiteRunner:
    def _run(ctx: VerifyContext) -> SuiteReport:
        raise RuntimeError(f"{suite.value} runner crashed")
    return _run


# ---------------------------------------------------------------------------
# 1. Lifecycle: submit → poll → report
# ---------------------------------------------------------------------------


def test_post_run_returns_job_id_and_queued(client: TestClient) -> None:
    # All four suites stubbed to pass so the job finishes deterministically.
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))

    r = client.post(
        "/api/verify/run",
        json={"suites": [s.value for s in SuiteId]},
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["job_id"]
    assert body["status"] in ("queued", "running")
    assert body["suites_total"] == 4
    _wait_for_done(client, body["job_id"])


def test_verify_rest_endpoints_require_authentication() -> None:
    raw = TestClient(create_app())
    assert raw.post("/api/verify/run", json={"suites": ["property"]}).status_code == 401
    assert raw.get("/api/verify/jobs").status_code == 401
    assert raw.post("/api/verify/jobs/archive-completed").status_code == 401
    assert raw.get("/api/verify/jobs/unknown").status_code == 401
    assert raw.get("/api/verify/jobs/unknown/report").status_code == 401
    assert raw.post(
        "/api/verify/jobs/unknown/signing-payload", json={}
    ).status_code == 401
    assert raw.post(
        "/api/verify/jobs/unknown/sign",
        json={
            "preparation_id": "unknown",
            "expected_payload_sha256": "0" * 64,
        },
    ).status_code == 401
    assert raw.post(
        "/api/verify/jobs/unknown/stream-ticket", json={}
    ).status_code == 401


def test_verify_run_requires_engineering_role(client: TestClient) -> None:
    auth._ROLES["read-only"] = ["viewer"]
    token = auth.issue_token("read-only")
    response = client.post(
        "/api/verify/run",
        json={"suites": ["property"]},
        headers=_h(token),
    )
    assert response.status_code == 403
    assert client.post(
        "/api/verify/jobs/archive-completed",
        headers=_h(token),
    ).status_code == 403


def test_full_pass_run_yields_report_and_audit_row(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))

    r = client.post(
        "/api/verify/run",
        json={"suites": [s.value for s in SuiteId]},
        headers=_h(tok),
    )
    job_id = r.json()["job_id"]
    status_body = _wait_for_done(client, job_id)
    assert status_body["status"] == "done"

    r2 = client.get(f"/api/verify/jobs/{job_id}/report")
    assert r2.status_code == 200, r2.text
    report = r2.json()
    assert report["overall_status"] == "pass"
    assert len(report["suites"]) == 4
    assert {s["suite"] for s in report["suites"]} == {s.value for s in SuiteId}
    assert report["audit_id"]

    # Audit chain has one approve row anchored on the job.
    a = client.get("/api/audit?stageId=verify", headers=_h(tok))
    assert a.status_code == 200
    rows = a.json()
    assert any(r["action"] == "approve" and r["id"] == report["audit_id"] for r in rows)


def test_sign_pass_report_writes_verify_audit_row(client: TestClient) -> None:
    """Signing a passing verify report writes a central audit row.

    Rule #3 (Backend = SoT for DAL >= B) + Rule #59 — exercises the REAL
    ``POST /jobs/{id}/sign`` endpoint (not the router-internal re-impl in
    ``test_verify_sign.py`` that silently omits the audit call). Pins the
    fix where ``audit.append_internal`` was invoked with invalid kwargs
    (``page=`` / ``tag=`` / ``passed=``), raising a ``TypeError`` that the
    bare ``except`` swallowed — leaving every signed certification report
    without its tamper-evident ledger row.
    """
    tok = _login(client, "bob", "passb")
    client.headers.update(_h(tok))
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))

    r = client.post("/api/verify/run", json={
        "suites": [s.value for s in SuiteId],
        "rocket_id": "Qabthah1",
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    s = _prepare_and_sign(client, job_id, tok, "cert sign-off")
    assert s.status_code == 200, s.text
    signed_hash = s.json()["signed_hash"]
    assert signed_hash

    a = client.get("/api/audit?stageId=verify", headers=_h(tok))
    assert a.status_code == 200
    sign_rows = [
        row
        for row in a.json()
        if row["action"] == "approve"
        and row.get("artifactHash") == signed_hash
        and f"verify_job_id={job_id}" in (row.get("notes") or "")
    ]
    assert sign_rows, (
        "verify sign must write a central audit row (Rule #3); none found "
        f"for job {job_id}"
    )


def test_sign_without_ed25519_key_fails_closed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No key means no signed state — never signed_at with signature=null."""
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    run = client.post(
        "/api/verify/run",
        json={
            "suites": [s.value for s in SuiteId],
            "rocket_id": "Qabthah1",
        },
    )
    job_id = run.json()["job_id"]
    _wait_for_done(client, job_id)

    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    audit._load_signing_key(force=True)
    response = client.post(
        f"/api/verify/jobs/{job_id}/signing-payload",
        headers=_h(_login(client, "alice", "passa")),
    )
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["reason"] == "signing_key_unavailable"
    rec = verify.get_job_for_authority(job_id)
    assert rec is not None and rec.report is not None
    assert rec.report.signed_at is None
    assert rec.report.signed_hash is None
    assert rec.report.signature is None


def test_signed_report_survives_process_restart_byte_exact(
    client: TestClient,
) -> None:
    """Rule #66 — signed Verify evidence is restored from SQLite."""
    tok = _login(client, "bob", "passb")
    client.headers.update(_h(tok))
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    run = client.post(
        "/api/verify/run",
        json={
            "suites": [s.value for s in SuiteId],
            "rocket_id": "Qabthah1",
        },
        headers=_h(tok),
    )
    job_id = run.json()["job_id"]
    _wait_for_done(client, job_id)
    signed = _prepare_and_sign(client, job_id, tok, "restart evidence")
    assert signed.status_code == 200, signed.text
    before = signed.json()

    verify._simulate_restart_for_tests()
    restored = client.get(
        f"/api/verify/jobs/{job_id}/report", headers=_h(tok)
    )
    assert restored.status_code == 200, restored.text
    assert restored.json() == before
    assert not verify.verify_report_cryptographic_blockers(
        verify.get_job_for_authority(job_id).report  # type: ignore[union-attr]
    )


def test_signed_report_rejects_untrusted_key_after_rotation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An embedded key is evidence, not a self-authorizing trust root."""
    tok = _login(client, "alice", "passa")
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    run = client.post(
        "/api/verify/run",
        json={
            "suites": [s.value for s in SuiteId],
            "rocket_id": "Qabthah1",
        },
    )
    job_id = run.json()["job_id"]
    _wait_for_done(client, job_id)
    signed = _prepare_and_sign(client, job_id, tok, "trusted key")
    assert signed.status_code == 200, signed.text

    monkeypatch.setenv(
        "JIHAD_AUDIT_SIGNING_KEY",
        "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
    )
    audit._load_signing_key(force=True)
    response = client.get(f"/api/verify/jobs/{job_id}/report")
    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["reason"] == "verify_signature_invalid"
    assert any("trust root" in item for item in detail["blockers"])


def test_corrupt_verify_row_fails_loud(client: TestClient) -> None:
    """A malformed durable row cannot be skipped as an empty registry."""
    import sqlite3

    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    created = client.post(
        "/api/verify/run",
        json={"suites": [SuiteId.PROPERTY.value]},
    )
    job_id = created.json()["job_id"]
    _wait_for_done(client, job_id)
    with sqlite3.connect(str(verify._DB_PATH)) as conn:
        conn.execute(
            "UPDATE verify_jobs SET data=? WHERE job_id=?",
            ("{not-json", job_id),
        )
    verify._registry.clear_for_tests()
    verify._DB_INITIALIZED = False
    with pytest.raises(verify.VerifyRecordCorruptError, match=job_id):
        verify._ensure_db()


def test_verify_write_failure_never_enters_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rule #66 write-through: failed COMMIT leaves no cache-only job."""
    import asyncio
    import sqlite3

    before = set(verify.get_registry()._jobs)

    def fail_write(_snapshot) -> None:
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(verify, "_persist_snapshot", fail_write)
    request = verify.VerifyRunRequest(suites=[verify.SuiteId.PROPERTY])
    with pytest.raises(sqlite3.OperationalError, match="disk unavailable"):
        asyncio.run(verify.get_registry().create(request))
    assert set(verify.get_registry()._jobs) == before


def test_persisted_job_size_is_hard_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = verify.VerifyRunRequest(suites=[verify.SuiteId.PROPERTY])
    record = verify._JobRecord("oversized", request, "alice")
    record.suite_reports = [
        verify.SuiteReport(
            suite=verify.SuiteId.PROPERTY,
            status=verify.SuiteStatus.PASS,
            duration_s=0.0,
            summary="x" * 4096,
        )
    ]
    monkeypatch.setattr(verify, "_MAX_PERSISTED_JOB_BYTES", 1024)
    with pytest.raises(verify.VerifyCapacityError, match="configured maximum"):
        verify._persist_snapshot(record.to_persisted())


def test_existing_db_with_missing_table_fails_loud(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An existing wrong DB is corruption, not a fresh empty store."""
    import sqlite3

    wrong_db = tmp_path / "wrong-schema.db"
    with sqlite3.connect(str(wrong_db)) as conn:
        conn.execute("CREATE TABLE unrelated (id TEXT PRIMARY KEY)")
    monkeypatch.setattr(verify, "_DB_PATH", wrong_db)
    verify._registry.clear_for_tests()
    verify._DB_INITIALIZED = False
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        verify._ensure_db()


def test_get_report_returns_409_until_finished(client: TestClient) -> None:
    # Stub one suite to a slow-ish loop so the report isn't ready instantly.
    def _slow(ctx: VerifyContext) -> SuiteReport:
        import time as _t

        _t.sleep(0.15)
        return SuiteReport(suite=SuiteId.PROPERTY, status=SuiteStatus.PASS,
                           duration_s=0.15)

    verify.set_suite_runner(SuiteId.PROPERTY, _slow)
    r = client.post("/api/verify/run", json={"suites": ["property"]})
    job_id = r.json()["job_id"]

    # Race: the report endpoint must return 409 if we hit it before done.
    immediate = client.get(f"/api/verify/jobs/{job_id}/report")
    # Either 409 (still running) or 200 (already done) — both are valid
    # depending on scheduling. The 404 case would be a regression.
    assert immediate.status_code in (200, 409)
    _wait_for_done(client, job_id)


def test_get_unknown_job_returns_404(client: TestClient) -> None:
    r = client.get("/api/verify/jobs/no-such-job")
    assert r.status_code == 404
    r2 = client.get("/api/verify/jobs/no-such-job/report")
    assert r2.status_code == 404


# ---------------------------------------------------------------------------
# 2. Aggregation rules
# ---------------------------------------------------------------------------


def test_any_fail_yields_overall_fail(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    verify.set_suite_runner(SuiteId.DIFFERENTIAL, _stub_fail(SuiteId.DIFFERENTIAL))
    verify.set_suite_runner(SuiteId.SENTINEL, _stub_pass(SuiteId.SENTINEL))
    verify.set_suite_runner(SuiteId.SANITIZER, _stub_pass(SuiteId.SANITIZER))

    r = client.post("/api/verify/run", json={"suites": [s.value for s in SuiteId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "fail"

    # Audit row is "reject" not "approve".
    a = client.get("/api/audit?stageId=verify", headers=_h(tok)).json()
    assert any(r["action"] == "reject" and r["id"] == report["audit_id"] for r in a)


def test_all_skip_yields_overall_skip(client: TestClient) -> None:
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_skip(sid))
    r = client.post("/api/verify/run", json={"suites": [s.value for s in SuiteId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "skip"


def test_one_skip_with_three_passes_yields_overall_skip(
    client: TestClient,
) -> None:
    """Rule #50 regression: 3 PASS + sanitizer SKIP is not certifiable."""
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    verify.set_suite_runner(
        SuiteId.SANITIZER,
        _stub_skip(SuiteId.SANITIZER),
    )
    r = client.post("/api/verify/run", json={"suites": [s.value for s in SuiteId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "skip"
    assert {s["status"] for s in report["suites"]} == {"pass", "skip"}


def test_mixed_skip_report_cannot_be_signed(client: TestClient) -> None:
    """The real sign endpoint rejects 3 PASS + 1 SKIP fail-closed."""
    tok = _login(client, "alice", "passa")
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    verify.set_suite_runner(
        SuiteId.SANITIZER,
        _stub_skip(SuiteId.SANITIZER),
    )
    r = client.post("/api/verify/run", json={"suites": [s.value for s in SuiteId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    signed = client.post(
        f"/api/verify/jobs/{job_id}/signing-payload", headers=_h(tok)
    )
    assert signed.status_code == 409, signed.text
    assert signed.json()["detail"]["reason"] == "verify_evidence_incomplete"


def test_partial_pass_report_cannot_be_signed(client: TestClient) -> None:
    """A PASS from one requested suite is diagnostic, not certifiable."""
    tok = _login(client, "alice", "passa")
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    r = client.post("/api/verify/run", json={"suites": ["property"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "pass"
    signed = client.post(
        f"/api/verify/jobs/{job_id}/signing-payload", headers=_h(tok)
    )
    assert signed.status_code == 409, signed.text
    detail = signed.json()["detail"]
    assert detail["reason"] == "verify_evidence_incomplete"
    assert any("required suite" in item for item in detail["suite_blockers"])


def test_runner_crash_is_captured_as_error_status(client: TestClient) -> None:
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_raise(SuiteId.PROPERTY))
    verify.set_suite_runner(SuiteId.SENTINEL, _stub_pass(SuiteId.SENTINEL))

    r = client.post("/api/verify/run", json={"suites": ["property", "sentinel"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "error"
    suites = {s["suite"]: s for s in report["suites"]}
    assert suites["property"]["status"] == "error"
    assert suites["property"]["issues"][0]["code"] == "SUITE_CRASH"
    # Sentinel still ran — orchestrator does not abort on a single crash.
    assert suites["sentinel"]["status"] == "pass"


def test_suites_de_duplicated_preserving_order(client: TestClient) -> None:
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    r = client.post(
        "/api/verify/run",
        json={"suites": ["sentinel", "property", "property", "sentinel"]},
    )
    assert r.json()["suites_total"] == 2
    _wait_for_done(client, r.json()["job_id"])


# ---------------------------------------------------------------------------
# 3. Sentinel suite — real logic exercised
# ---------------------------------------------------------------------------


def test_sentinel_fails_when_all_required_identities_are_missing(
    client: TestClient,
) -> None:
    r = client.post("/api/verify/run", json={"suites": ["sentinel"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    suite = client.get(f"/api/verify/jobs/{job_id}/report").json()["suites"][0]
    assert suite["status"] == "fail"
    assert {issue["code"] for issue in suite["issues"]} >= {
        "MISSING_ROCKET_ID", "MISSING_VEHICLE_ID", "MISSING_SIMULATION_SCENARIO_ID",
    }
    assert suite["metrics"]["provided_identity_count"] == 0
    assert suite["metrics"]["required_identity_count"] == 3
    assert suite["cases_total"] == 3
    assert suite["cases_passed"] == 0
    assert suite["cases_failed"] == 3


def test_sentinel_catalog_load_failure_is_blocking_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import rockets

    monkeypatch.setattr(
        rockets, "_discover_catalog",
        lambda: (_ for _ in ()).throw(OSError("catalog offline")),
    )
    report = verify._suite_sentinel(VerifyContext(None, None, None, None, None))
    issue = next(i for i in report.issues if i.code == "ROCKET_CATALOG_UNAVAILABLE")
    assert report.status == SuiteStatus.FAIL
    assert issue.severity == "error"


def test_property_missing_vehicle_never_runs_default_simulator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        verify,
        "_build_property_sim",
        lambda *args, **kwargs: pytest.fail("default simulator must not run"),
    )
    report = verify._suite_property(VerifyContext(
        rocket_id="Qabthah1",
        vehicle_id="missing-vehicle",
        simulation_scenario_id="missing-mission",
        vehicle_record=None,
        simulation_scenario_record=None,
    ))
    assert report.status == SuiteStatus.FAIL
    assert {issue.code for issue in report.issues} >= {
        "VEHICLE_NOT_FOUND", "SIMULATION_SCENARIO_NOT_FOUND",
    }
    assert report.metrics["scenario_count"] == 0


def test_sentinel_flags_unsigned_vehicle(client: TestClient) -> None:
    """A vehicle that exists but isn't signed must surface as an error."""
    tok = _login(client, "alice", "passa")
    veh_id = client.post(
        "/api/vehicles", json={"name": "DraftOnly"}, headers=_h(tok)
    ).json()["id"]

    # Run *only* sentinel — other suites stay on stubs from `_reset`.
    r = client.post("/api/verify/run", json={
        "suites": ["sentinel"],
        "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "fail"
    issues = report["suites"][0]["issues"]
    codes = {i["code"] for i in issues}
    assert "VEHICLE_NOT_SIGNED" in codes


def test_sentinel_flags_unknown_vehicle_id(client: TestClient) -> None:
    r = client.post("/api/verify/run", json={
        "suites": ["sentinel"],
        "vehicle_id": "ghost-vehicle-id",
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    codes = {i["code"] for i in report["suites"][0]["issues"]}
    assert "VEHICLE_NOT_FOUND" in codes


def test_sentinel_passes_for_signed_vehicle_and_mission(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")

    veh_payload = {
        "name": "OkVehicle",
        "family": "single_stage_tactical",
        "source": "clone",
        "cloneSource": "Qabthah1",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5, "diameterM": 0.13, "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [{
            "index": 1, "name": "Booster",
            "finConfig": "X", "finCount": 4,
        }],
    }
    veh_id = client.post("/api/vehicles", json=veh_payload, headers=_h(tok)).json()["id"]
    client.post(f"/api/vehicles/{veh_id}/sign", json={"acknowledgePartial": True}, headers=_h(tok))

    msn_payload = {
        "missionType": "ballistic",
        "vehicleId": veh_id,
        "launchSite": {
            "country": "US", "siteName": "Range", "latDeg": 32.0,
            "lonDeg": -106.0, "altM": 1200.0,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary", "latDeg": 32.5, "lonDeg": -106.2,
            "altM": 1000.0, "facility": "X", "radiusM": 100.0,
            "cepM": 5.0, "totS": None,
        },
    }
    msn_id = client.post("/api/design/simulation-scenarios", json=msn_payload, headers=_h(tok)).json()["id"]
    client.post(f"/api/design/simulation-scenarios/{msn_id}/sign", json={"acknowledgePartial": True}, headers=_h(tok))

    r = client.post("/api/verify/run", json={
        "suites": ["sentinel"],
        "rocket_id": "Qabthah1",
        "vehicle_id": veh_id,
        "simulation_scenario_id": msn_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "pass"
    assert report["suites"][0]["status"] == "pass"
    assert report["suites"][0]["cases_total"] == 5
    assert report["suites"][0]["cases_passed"] == 5


# ---------------------------------------------------------------------------
# 4. Listing
# ---------------------------------------------------------------------------


def test_list_jobs_returns_recent_set(client: TestClient) -> None:
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    ids = []
    for _ in range(3):
        response = client.post(
            "/api/verify/run", json={"suites": ["property"]}
        )
        assert response.status_code == 202, response.text
        jid = response.json()["job_id"]
        ids.append(jid)
        _wait_for_done(client, jid)

    listing = client.get("/api/verify/jobs").json()
    assert {j["job_id"] for j in listing["jobs"]} >= set(ids)


def test_job_results_are_isolated_by_authenticated_owner(client: TestClient) -> None:
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    created = client.post(
        "/api/verify/run", json={"suites": ["property"]}
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    _wait_for_done(client, job_id)

    bob = _login(client, "bob", "passb")
    assert client.get(
        f"/api/verify/jobs/{job_id}", headers=_h(bob)
    ).status_code == 404
    assert client.get(
        f"/api/verify/jobs/{job_id}/report", headers=_h(bob)
    ).status_code == 404
    assert client.post(
        f"/api/verify/jobs/{job_id}/stream-ticket",
        json={},
        headers=_h(bob),
    ).status_code == 404
    listed = client.get("/api/verify/jobs", headers=_h(bob))
    assert listed.status_code == 200
    assert job_id not in {item["job_id"] for item in listed.json()["jobs"]}


def test_run_rate_limit_returns_429_with_retry_after(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_RUNS_PER_MINUTE", 1)
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    first = client.post("/api/verify/run", json={"suites": ["property"]})
    assert first.status_code == 202, first.text
    second = client.post("/api/verify/run", json={"suites": ["property"]})
    assert second.status_code == 429
    assert second.json()["detail"]["reason"] == "verify_rate_limit"
    assert int(second.headers["retry-after"]) >= 1
    _wait_for_done(client, first.json()["job_id"])


def test_rate_limiter_identity_memory_is_globally_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_MAX_RATE_ACTOR_BUCKETS", 1)
    verify._enforce_run_rate("actor-a")
    with pytest.raises(verify.HTTPException) as caught:
        verify._enforce_run_rate("actor-b")
    assert caught.value.status_code == 429
    assert caught.value.detail["reason"] == "verify_rate_limiter_capacity"
    assert len(verify._RUN_RATE_BUCKETS) == 1


def test_active_job_capacity_is_bounded_per_actor(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    release = threading.Event()

    def _blocked(ctx: VerifyContext) -> SuiteReport:
        release.wait(timeout=2.0)
        return _stub_pass(SuiteId.PROPERTY)(ctx)

    monkeypatch.setattr(verify, "_MAX_ACTIVE_JOBS_PER_ACTOR", 1)
    verify.set_suite_runner(SuiteId.PROPERTY, _blocked)
    first = client.post("/api/verify/run", json={"suites": ["property"]})
    assert first.status_code == 202, first.text
    second = client.post("/api/verify/run", json={"suites": ["property"]})
    assert second.status_code == 429
    assert second.json()["detail"]["reason"] == "verify_capacity_limit"
    release.set()
    _wait_for_done(client, first.json()["job_id"])


def test_retained_job_capacity_is_bounded_per_actor(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_MAX_STORED_JOBS_PER_ACTOR", 1)
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    first = client.post("/api/verify/run", json={"suites": ["property"]})
    assert first.status_code == 202, first.text
    _wait_for_done(client, first.json()["job_id"])

    second = client.post("/api/verify/run", json={"suites": ["property"]})
    assert second.status_code == 429
    assert second.json()["detail"]["reason"] == "verify_retained_capacity_limit"


def test_archive_completed_frees_quota_without_deleting_evidence(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_MAX_STORED_JOBS_PER_ACTOR", 1)
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    first = client.post("/api/verify/run", json={"suites": ["property"]})
    assert first.status_code == 202, first.text
    first_job_id = first.json()["job_id"]
    _wait_for_done(client, first_job_id)
    first_report = client.get(
        f"/api/verify/jobs/{first_job_id}/report"
    ).json()

    archived = client.post("/api/verify/jobs/archive-completed")
    assert archived.status_code == 200, archived.text
    assert archived.json()["jobs"] == []
    assert client.get(f"/api/verify/jobs/{first_job_id}").status_code == 200
    assert client.get(
        f"/api/verify/jobs/{first_job_id}/report"
    ).json() == first_report
    archived_listing = client.get(
        "/api/verify/jobs?include_archived=true"
    ).json()
    assert {job["job_id"] for job in archived_listing["jobs"]} == {
        first_job_id
    }

    second = client.post("/api/verify/run", json={"suites": ["property"]})
    assert second.status_code == 202, second.text
    _wait_for_done(client, second.json()["job_id"])

    verify._simulate_restart_for_tests()
    assert client.get(
        f"/api/verify/jobs/{first_job_id}/report"
    ).json() == first_report


def test_archive_preserves_signed_evidence_across_restart(
    client: TestClient,
) -> None:
    tok = _login(client, "bob", "passb")
    client.headers.update(_h(tok))
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))

    run = client.post(
        "/api/verify/run",
        json={
            "suites": [suite.value for suite in SuiteId],
            "rocket_id": "Qabthah1",
        },
    )
    assert run.status_code == 202, run.text
    job_id = run.json()["job_id"]
    _wait_for_done(client, job_id)
    signed = _prepare_and_sign(client, job_id, tok, "archived evidence")
    assert signed.status_code == 200, signed.text
    signed_report = signed.json()

    archived = client.post("/api/verify/jobs/archive-completed")
    assert archived.status_code == 200, archived.text
    assert job_id not in {
        job["job_id"] for job in archived.json()["jobs"]
    }
    assert client.get(
        f"/api/verify/jobs/{job_id}/report"
    ).json() == signed_report

    verify._simulate_restart_for_tests()
    assert client.get("/api/verify/jobs").json()["jobs"] == []
    archived_listing = client.get(
        "/api/verify/jobs?include_archived=true"
    ).json()["jobs"]
    assert {job["job_id"] for job in archived_listing} == {job_id}
    restored = client.get(f"/api/verify/jobs/{job_id}/report")
    assert restored.status_code == 200, restored.text
    assert restored.json() == signed_report


def test_archive_encoding_preserves_historical_signed_field_footprint() -> None:
    """Metadata-only persistence cannot materialise post-sign defaults."""
    historical_report = verify.VerifyJobReport.model_validate({
        "job_id": "historical-v4",
        "overall_status": "pass",
        "started_at": 1.0,
        "finished_at": 2.0,
        "duration_s": 1.0,
        "simulation_scenario_id": "scenario-renamed-from-mission",
        "suites": [],
        "signed_hash_algorithm_version": 4,
    })
    historical_report._legacy_mission_id_present = True
    historical_report._legacy_mission_id = "scenario-renamed-from-mission"
    canonical_before = verify.canonical_verify_report_bytes(historical_report)
    snapshot = verify._PersistedVerifyJob(
        job_id=historical_report.job_id,
        owner_actor="operator",
        request=verify.VerifyRunRequest(suites=[verify.SuiteId.PROPERTY]),
        status="done",
        created_at=1.0,
        finished_at=2.0,
        report=historical_report,
    )
    snapshot.archived_at = 4.0

    encoded = verify._encode_persisted_snapshot(snapshot)
    assert '"archived_at":4.0' in encoded
    assert '"vehicle_id"' not in encoded
    assert '"mission_id":"scenario-renamed-from-mission"' in encoded
    assert '"simulation_scenario_id"' not in encoded
    reloaded = verify._decode_persisted_job(historical_report.job_id, encoded)

    assert reloaded.report is not None
    assert verify.canonical_verify_report_bytes(reloaded.report) == canonical_before


def test_archive_completed_never_archives_an_active_job(
    client: TestClient,
) -> None:
    import threading

    release = threading.Event()

    def _blocked(ctx: VerifyContext) -> SuiteReport:
        release.wait(timeout=2.0)
        return _stub_pass(SuiteId.PROPERTY)(ctx)

    verify.set_suite_runner(SuiteId.PROPERTY, _blocked)
    created = client.post("/api/verify/run", json={"suites": ["property"]})
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]

    archived = client.post("/api/verify/jobs/archive-completed")
    assert archived.status_code == 200, archived.text
    assert {job["job_id"] for job in archived.json()["jobs"]} == {job_id}

    release.set()
    _wait_for_done(client, job_id)


def test_archive_completed_is_owner_scoped(client: TestClient) -> None:
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    alice = client.post("/api/verify/run", json={"suites": ["property"]})
    assert alice.status_code == 202, alice.text
    alice_job_id = alice.json()["job_id"]
    _wait_for_done(client, alice_job_id)

    bob_token = _login(client, "bob", "passb")
    bob = client.post(
        "/api/verify/run",
        json={"suites": ["property"]},
        headers=_h(bob_token),
    )
    assert bob.status_code == 202, bob.text
    bob_job_id = bob.json()["job_id"]
    _wait_for_done(client, bob_job_id, headers=_h(bob_token))

    archived = client.post("/api/verify/jobs/archive-completed")
    assert archived.status_code == 200, archived.text
    bob_listing = client.get(
        "/api/verify/jobs", headers=_h(bob_token)
    ).json()
    assert {job["job_id"] for job in bob_listing["jobs"]} == {bob_job_id}


def test_archive_capacity_failure_is_atomic(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verify, "_MAX_ARCHIVED_JOBS", 0)
    verify.set_suite_runner(SuiteId.PROPERTY, _stub_pass(SuiteId.PROPERTY))
    created = client.post("/api/verify/run", json={"suites": ["property"]})
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    _wait_for_done(client, job_id)

    archived = client.post("/api/verify/jobs/archive-completed")
    assert archived.status_code == 429
    assert archived.json()["detail"]["reason"] == "verify_archive_capacity_limit"
    retained = client.get("/api/verify/jobs").json()["jobs"]
    assert {job["job_id"] for job in retained} == {job_id}


# ---------------------------------------------------------------------------
# 5. WebSocket — replay for late subscribers
# ---------------------------------------------------------------------------


def test_websocket_replays_buffered_events(client: TestClient) -> None:
    """Connect *after* the job finishes — replay must include everything."""
    for sid in SuiteId:
        verify.set_suite_runner(sid, _stub_pass(sid))
    r = client.post("/api/verify/run", json={"suites": ["property", "sentinel"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    with pytest.raises(Exception):
        with client.websocket_connect(
            f"/api/verify/jobs/{job_id}/stream"
        ) as ws:
            ws.receive_json()

    ticket_response = client.post(
        f"/api/verify/jobs/{job_id}/stream-ticket",
        json={},
    )
    assert ticket_response.status_code == 200, ticket_response.text
    ticket = ticket_response.json()["ticket"]

    events = []
    with client.websocket_connect(
        f"/api/verify/jobs/{job_id}/stream?ticket={ticket}"
    ) as ws:
        try:
            while True:
                events.append(ws.receive_json())
        except Exception:
            pass

    types = [e["type"] for e in events]
    assert "started" in types
    assert types.count("suite") == 2
    assert types[-1] == "done"

    # Tickets are one-use and cannot replay a second connection.
    with pytest.raises(Exception):
        with client.websocket_connect(
            f"/api/verify/jobs/{job_id}/stream?ticket={ticket}"
        ) as ws:
            ws.receive_json()


def test_websocket_unknown_job_closes(client: TestClient) -> None:
    with pytest.raises(Exception):
        with client.websocket_connect("/api/verify/jobs/ghost/stream") as ws:
            ws.receive_json()


# ---------------------------------------------------------------------------
# 6. Real Property + Differential suites (J-13.2)
# ---------------------------------------------------------------------------
#
# These tests deliberately do NOT override the runners — they exercise
# the real C++-backed simulator. Slower than the stub-based tests but
# still <2s each on the existing build.


def test_real_property_suite_passes_for_signed_identity(client: TestClient) -> None:
    """The deterministic trajectory scan requires and uses signed identity."""
    identity = _create_signed_verify_identity(client)
    r = client.post(
        "/api/verify/run", json={"suites": ["property"], **identity}
    )
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "pass", report
    suite = report["suites"][0]
    assert suite["suite"] == "property"
    assert suite["status"] == "pass"
    metrics = suite["metrics"]
    assert metrics["method"] == "single_reference_trajectory_invariant_scan"
    assert metrics["runtime"] == "cpp_simulator_via_pybind11"
    assert metrics["scenario_count"] == 1
    assert metrics["checks"] == [
        "quaternion_norm", "mass_monotonicity", "finite_state",
    ]
    assert metrics["sample_count"] > 0
    assert metrics["nan_inf_samples"] == 0
    # Quaternion drift over a 6-second run with RK4 + dt=0.01 is
    # essentially noise; well under our 1e-3 canary.
    assert metrics["max_quat_norm_dev"] < 1e-3
    assert metrics["max_mass_increase"] < 1e-6


def test_vehicle_override_conversion_failure_is_not_silently_fallbacked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rule #13: invalid operator physics must propagate, never use preset."""
    from m13_py.server import _run_vehicle_binding

    def _raise(_stage: object) -> object:
        raise RuntimeError("injected stage conversion failure")

    monkeypatch.setattr(_run_vehicle_binding, "_stage_to_override", _raise)
    ctx = VerifyContext(
        rocket_id=None,
        vehicle_id="vehicle-under-test",
        simulation_scenario_id=None,
        vehicle_record=SimpleNamespace(
            draft=SimpleNamespace(stages=[object()]),
        ),
        simulation_scenario_record=None,
    )
    with pytest.raises(RuntimeError, match="injected stage conversion failure"):
        verify._extract_vehicle_overrides(ctx)


def test_real_differential_suite_passes_when_engine_is_deterministic(
    client: TestClient,
) -> None:
    """Selected vehicle, native/WASM and firmware replay must all agree."""
    identity = _create_signed_verify_identity(client)
    r = client.post(
        "/api/verify/run", json={"suites": ["differential"], **identity}
    )
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "pass", report
    suite = report["suites"][0]
    assert suite["status"] == "pass"
    metrics = suite["metrics"]
    assert metrics["method"] == "executable_runtime_parity"
    assert metrics["runtime_axes"] == [
        "selected_vehicle_cpp_via_python_pybind",
        "native_cpp_reference",
        "python_pybind_reference",
        "wasm_reference",
        "firmware_instrumented_host_replay",
    ]
    assert metrics["run_count"] == 2
    assert metrics["comparison"] == (
        "selected_vehicle_exact_repeatability_plus_cross_runtime_tolerance"
    )
    assert metrics["sample_count_a"] == metrics["sample_count_b"]
    assert metrics["sample_count_a"] > 0
    assert metrics["divergent_samples"] == 0
    assert metrics["max_pos_dev_m"] == 0.0
    assert metrics["max_vel_dev_m_s"] == 0.0
    assert metrics["max_quat_dev"] == 0.0
    assert metrics["max_omega_dev_rad_s"] == 0.0
    assert metrics["max_mass_dev_kg"] == 0.0
    assert metrics["max_altitude_dev_m"] == 0.0
    assert metrics["max_mach_dev"] == 0.0
    assert metrics["max_dynamic_pressure_dev_pa"] == 0.0
    assert metrics["max_thrust_dev_n"] == 0.0
    assert metrics["max_fin_deflection_dev_rad"] == 0.0
    assert metrics["flight_phase_mismatch_count"] == 0
    assert metrics["cross_runtime_divergent_samples"] == 0
    assert metrics["python_binding_divergent_samples"] == 0
    assert metrics["wasm_artifact"] == "web/public/wasm/jihad_core.js"
    assert re.fullmatch(r"[0-9a-f]{64}", metrics["wasm_source_fingerprint"])
    assert metrics["firmware_replay_deterministic"] is True
    assert metrics["firmware_replay_nonzero_fin_count"] > 0


def test_differential_fails_closed_when_published_wasm_is_stale(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runtime parity must never compare against unproven build-directory bytes."""
    def _reject_stale_wasm() -> str:
        raise verify._WasmRuntimeFreshnessError("injected stale WASM fingerprint")

    monkeypatch.setattr(verify, "_require_fresh_published_wasm", _reject_stale_wasm)
    identity = _create_signed_verify_identity(client)
    response = client.post(
        "/api/verify/run", json={"suites": ["differential"], **identity}
    )
    job_id = response.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    assert report["overall_status"] == "fail"
    suite = report["suites"][0]
    assert suite["status"] == "fail"
    stale_issue = next(
        issue for issue in suite["issues"]
        if issue["code"] == "WASM_PARITY_RUNTIME_STALE"
    )
    assert stale_issue["artifact"].endswith("web/public/wasm/jihad_core.js")
    assert suite["cases_failed"] >= 1
    assert suite["metrics"]["wasm_artifact"] == "web/public/wasm/jihad_core.js"


def test_property_suite_metrics_are_dumped_in_report(client: TestClient) -> None:
    """The Stage 5 UI surfaces ``metrics`` directly — they must be present
    on the wire even when everything passes (otherwise the UI panels
    render as 'no data')."""
    identity = _create_signed_verify_identity(client)
    r = client.post(
        "/api/verify/run",
        json={"suites": ["property", "differential"], **identity},
    )
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)
    report = client.get(f"/api/verify/jobs/{job_id}/report").json()

    by_suite = {s["suite"]: s for s in report["suites"]}
    expected_property_keys = {
        "method", "runtime", "scenario_count", "checks",
        "preset", "dt", "duration_s", "sample_count",
        "max_quat_norm_dev", "max_mass_increase", "nan_inf_samples",
    }
    assert expected_property_keys <= set(by_suite["property"]["metrics"].keys())
    expected_diff_keys = {
        "method", "runtime_axes", "run_count", "comparison",
        "comparison_fields", "preset", "dt", "duration_s", "sample_count_a",
        "sample_count_b", "divergent_samples", "max_pos_dev_m",
        "max_vel_dev_m_s", "max_quat_dev", "max_omega_dev_rad_s",
        "max_mass_dev_kg", "max_altitude_dev_m", "max_mach_dev",
        "max_dynamic_pressure_dev_pa", "max_thrust_dev_n",
        "max_fin_deflection_dev_rad", "flight_phase_mismatch_count",
        "cross_runtime_sample_count", "cross_runtime_divergent_samples",
        "cross_runtime_max_abs_by_field", "firmware_replay_sample_count",
        "python_binding_divergent_samples", "python_binding_max_abs_by_field",
        "wasm_artifact", "wasm_source_fingerprint",
        "firmware_replay_deterministic", "firmware_replay_nonzero_fin_count",
        "firmware_algorithm_ids",
    }
    assert expected_diff_keys <= set(by_suite["differential"]["metrics"].keys())


# ---------------------------------------------------------------------------
# 7. Real Sanitizer suite (J-13.3) — config-driven harness
# ---------------------------------------------------------------------------


def test_sanitizer_skips_when_explicitly_disabled(client: TestClient) -> None:
    """An explicit empty override is SKIP and cannot certify."""
    os.environ["JIHAD_SANITIZER_CMD"] = ""
    r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    suite = report["suites"][0]
    assert suite["status"] == "skip"
    assert report["overall_status"] == "skip"
    assert any(i["code"] == "SANITIZER_EXPLICITLY_DISABLED" for i in suite["issues"])


def test_clean_smoke_command_is_diagnostic_only(client: TestClient) -> None:
    """A zero-exit external command can never authorize signing."""
    os.environ["JIHAD_SANITIZER_CMD"] = "/bin/true"
    os.environ["JIHAD_SANITIZER_KIND"] = "smoke"
    try:
        r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
        job_id = r.json()["job_id"]
        _wait_for_done(client, job_id)
        report = client.get(f"/api/verify/jobs/{job_id}/report").json()
        suite = report["suites"][0]
        assert suite["status"] == "skip", suite
        assert suite["metrics"]["exit_code"] == 0
        assert suite["metrics"]["marker_count"] == 0
        assert suite["metrics"]["instrumentation_verified"] is False
        assert any(
            issue["code"] == "SANITIZER_EXTERNAL_COMMAND_DIAGNOSTIC_ONLY"
            for issue in suite["issues"]
        )
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)


def _valid_project_sanitizer_stderr() -> str:
    evidence = {
        "schema_version": 1,
        "runner_version": 1,
        "instrumentation_verified": True,
        "host_only": True,
        "physical_validation": False,
        "source_fingerprint": "a" * 64,
        "binary_count": 2,
        "profiles": [
            {
                "name": "asan-ubsan",
                "required_runtimes": ["libasan.so", "libubsan.so"],
                "required_symbols": [],
                "binaries": [{
                    "target": "sim",
                    "sha256": "b" * 64,
                    "needed_sanitizer_runtimes": [
                        "libasan.so.6",
                        "libubsan.so.1",
                    ],
                    "defined_sanitizer_symbols": [],
                }],
            },
            {
                "name": "tsan",
                "required_runtimes": [],
                "required_symbols": ["__tsan_init"],
                "binaries": [{
                    "target": "concurrency",
                    "sha256": "c" * 64,
                    "needed_sanitizer_runtimes": [],
                    "defined_sanitizer_symbols": ["__tsan_init"],
                }],
            },
        ],
    }
    import json

    return verify._SANITIZER_EVIDENCE_PREFIX + json.dumps(evidence)


def test_project_runner_pass_requires_verified_dual_profile_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JIHAD_SANITIZER_CMD", raising=False)
    monkeypatch.setattr(verify, "_project_sanitizer_argv", lambda: ["owned"])
    monkeypatch.setattr(
        verify,
        "_run_sanitizer_bounded",
        lambda _argv, timeout_s: (0, _valid_project_sanitizer_stderr(), False),
    )
    report = verify._suite_sanitizer(VerifyContext(None, None, None, None, None))
    assert report.status == SuiteStatus.PASS
    assert report.cases_total == 2
    assert report.cases_passed == 2
    assert report.metrics["instrumentation_verified"] is True
    assert report.metrics["evidence"]["physical_validation"] is False


def test_project_runner_rejects_zero_exit_without_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JIHAD_SANITIZER_CMD", raising=False)
    monkeypatch.setattr(verify, "_project_sanitizer_argv", lambda: ["owned"])
    monkeypatch.setattr(
        verify,
        "_run_sanitizer_bounded",
        lambda _argv, timeout_s: (0, "", False),
    )
    report = verify._suite_sanitizer(VerifyContext(None, None, None, None, None))
    assert report.status == SuiteStatus.ERROR
    assert report.issues[0].code == "SANITIZER_EVIDENCE_INVALID"


def test_project_runner_surfaces_missing_build_as_infrastructure_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JIHAD_SANITIZER_CMD", raising=False)
    monkeypatch.setattr(verify, "_project_sanitizer_argv", lambda: ["owned"])
    monkeypatch.setattr(
        verify,
        "_run_sanitizer_bounded",
        lambda _argv, timeout_s: (
            verify._SANITIZER_INFRA_EXIT,
            "JIHAD_SANITIZER_INFRA_ERROR: build missing",
            False,
        ),
    )
    report = verify._suite_sanitizer(VerifyContext(None, None, None, None, None))
    assert report.status == SuiteStatus.ERROR
    assert report.issues[-1].code == "SANITIZER_INFRASTRUCTURE_ERROR"


def test_sanitizer_output_retention_is_memory_bounded() -> None:
    rc, stderr, truncated = verify._run_sanitizer_bounded(
        [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('x' * 200000)",
        ],
        timeout_s=5.0,
    )
    assert rc == 0
    assert truncated is True
    assert len(stderr.encode("utf-8")) <= verify._SANITIZER_OUTPUT_MAX_BYTES


def test_sanitizer_timeout_kills_the_process_group() -> None:
    import subprocess
    import time

    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        verify._run_sanitizer_bounded(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            timeout_s=0.1,
        )
    assert time.monotonic() - started < 1.0


def test_sanitizer_never_blocks_the_event_loop() -> None:
    async def _probe() -> None:
        request = verify.VerifyRunRequest(suites=[SuiteId.SANITIZER])
        rec = verify._JobRecord("event-loop-probe", request, "alice")
        task = asyncio.create_task(verify._run_job(rec))
        started = time.perf_counter()
        await asyncio.sleep(0.02)
        heartbeat_delay = time.perf_counter() - started
        assert heartbeat_delay < 0.15
        await task

    import asyncio
    import time

    os.environ["JIHAD_SANITIZER_CMD"] = (
        f"{sys.executable} -c 'import time; time.sleep(0.25)'"
    )
    os.environ["JIHAD_SANITIZER_KIND"] = "smoke"
    try:
        asyncio.run(_probe())
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)


def test_sanitizer_rejects_timeout_above_hard_budget() -> None:
    os.environ["JIHAD_SANITIZER_CMD"] = "/bin/true"
    os.environ["JIHAD_SANITIZER_KIND"] = "smoke"
    os.environ["JIHAD_SANITIZER_TIMEOUT_S"] = "121"
    try:
        report = verify._suite_sanitizer(
            VerifyContext(None, None, None, None, None)
        )
        assert report.status == SuiteStatus.ERROR
        assert report.issues[0].code == "SANITIZER_TIMEOUT_CONFIG_INVALID"
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)
        os.environ.pop("JIHAD_SANITIZER_TIMEOUT_S", None)


def test_sanitizer_fails_on_non_zero_exit(client: TestClient) -> None:
    """``/bin/false`` exits 1 with no stderr → smoke FAIL with one
    ``NON_ZERO_EXIT`` issue."""
    os.environ["JIHAD_SANITIZER_CMD"] = "/bin/false"
    os.environ["JIHAD_SANITIZER_KIND"] = "smoke"
    try:
        r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
        job_id = r.json()["job_id"]
        _wait_for_done(client, job_id)
        report = client.get(f"/api/verify/jobs/{job_id}/report").json()
        suite = report["suites"][0]
        assert suite["status"] == "fail"
        assert suite["metrics"]["exit_code"] != 0
        assert any(i["code"] == "NON_ZERO_EXIT" for i in suite["issues"])
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)


def test_sanitizer_parses_tsan_data_race_marker(client: TestClient) -> None:
    """A faked TSan-formatted stderr with a ``data race`` marker must
    surface as one ``TSAN_DATA_RACE`` issue."""
    # ``sh -c`` emits the marker on stderr and exits 0 — we verify that
    # parsing alone, not the exit code, drives the FAIL.
    os.environ["JIHAD_SANITIZER_CMD"] = (
        "sh -c 'echo \"WARNING: ThreadSanitizer: data race in foo()\" >&2'"
    )
    os.environ["JIHAD_SANITIZER_KIND"] = "tsan"
    try:
        r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
        job_id = r.json()["job_id"]
        _wait_for_done(client, job_id)
        report = client.get(f"/api/verify/jobs/{job_id}/report").json()
        suite = report["suites"][0]
        assert suite["status"] == "fail", suite
        codes = {i["code"] for i in suite["issues"]}
        assert "TSAN_DATA_RACE" in codes
        assert suite["metrics"]["exit_code"] == 0  # marker, not exit code
        assert suite["metrics"]["marker_count"] >= 1
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)


def test_sanitizer_errors_on_unknown_kind(client: TestClient) -> None:
    os.environ["JIHAD_SANITIZER_CMD"] = "/bin/true"
    os.environ["JIHAD_SANITIZER_KIND"] = "nonsense"
    try:
        r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
        job_id = r.json()["job_id"]
        _wait_for_done(client, job_id)
        report = client.get(f"/api/verify/jobs/{job_id}/report").json()
        suite = report["suites"][0]
        assert suite["status"] == "error"
        assert any(i["code"] == "SANITIZER_KIND_INVALID" for i in suite["issues"])
        # An ``error`` suite still gets the overall_status flagged.
        assert report["overall_status"] == "error"
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""
        os.environ.pop("JIHAD_SANITIZER_KIND", None)


def test_sanitizer_errors_on_missing_binary(client: TestClient) -> None:
    os.environ["JIHAD_SANITIZER_CMD"] = "/no/such/binary/anywhere"
    try:
        r = client.post("/api/verify/run", json={"suites": ["sanitizer"]})
        job_id = r.json()["job_id"]
        _wait_for_done(client, job_id)
        report = client.get(f"/api/verify/jobs/{job_id}/report").json()
        suite = report["suites"][0]
        assert suite["status"] == "error"
        assert any(i["code"] == "SANITIZER_CMD_NOT_FOUND" for i in suite["issues"])
    finally:
        os.environ["JIHAD_SANITIZER_CMD"] = ""


# ---------------------------------------------------------------------------
# 8. Sentinel hardening (J-13.3)
# ---------------------------------------------------------------------------


def test_sentinel_flags_vehicle_with_zero_stages(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    veh = client.post("/api/vehicles", json={
        "name": "EmptyStages",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5, "diameterM": 0.13, "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [],
    }, headers=_h(tok)).json()
    veh_id = veh["id"]
    client.post(f"/api/vehicles/{veh_id}/sign", json={"acknowledgePartial": True}, headers=_h(tok))

    r = client.post("/api/verify/run", json={
        "suites": ["sentinel"],
        "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    codes = {i["code"] for i in report["suites"][0]["issues"]}
    assert "VEHICLE_NO_STAGES" in codes


# ---------------------------------------------------------------------------
# 8. C6 (G3) — property/differential verify the OPERATOR'S rocket
# ---------------------------------------------------------------------------
#
# Pre-fix both suites hard-coded `_PROPERTY_PRESET` (Qabthah1), so Verify
# silently certified the default rocket regardless of the operator's
# design. These tests pin the resolution (`_resolve_suite_preset`) +
# the end-to-end influence (Rule #99: a different `rocket_id` changes the
# preset recorded in `SuiteReport.metrics`) + the honesty of the
# `preset_source` disclosure (Rule #38 — never claim to have verified the
# operator's design when running the fallback).


class _FakeDraft:
    """Minimal stand-in for a `VehicleDraft` carrying only `clone_source`,
    which is all `_resolve_suite_preset` reads off the record."""

    def __init__(self, clone_source: object) -> None:
        self.clone_source = clone_source


class _FakeVehicleRecord:
    def __init__(self, clone_source: object) -> None:
        self.draft = _FakeDraft(clone_source)


def _ctx(
    *,
    rocket_id: object = None,
    vehicle_id: object = None,
    clone_source: object = "__unset__",
) -> VerifyContext:
    """Build a VerifyContext for the resolver unit tests. A
    ``clone_source`` of ``"__unset__"`` means 'no vehicle record at all';
    any other value (incl. None) attaches a fake record carrying it."""
    record = (
        None
        if clone_source == "__unset__"
        else _FakeVehicleRecord(clone_source)
    )
    return VerifyContext(
        rocket_id=rocket_id,  # type: ignore[arg-type]
        vehicle_id=vehicle_id,  # type: ignore[arg-type]
        simulation_scenario_id=None,
        vehicle_record=record,  # type: ignore[arg-type]
        simulation_scenario_record=None,
    )


def test_resolve_preset_rejects_missing_rocket_identity() -> None:
    with pytest.raises(ValueError, match="rocket_id is required"):
        _resolve_suite_preset(_ctx())


def test_resolve_preset_uses_catalog_rocket_id() -> None:
    """A valid catalog id wins and is reported as the resolution source."""
    preset, source = _resolve_suite_preset(_ctx(rocket_id="Qabthah1"))
    assert preset == "Qabthah1"
    assert source == "rocket_id"


def test_resolve_preset_unknown_rocket_id_fails_closed() -> None:
    with pytest.raises(ValueError, match="not simulator-buildable"):
        _resolve_suite_preset(_ctx(rocket_id="ghost_rocket_zzz"))


def test_resolve_preset_does_not_substitute_vehicle_clone_source() -> None:
    with pytest.raises(ValueError, match="rocket_id is required"):
        _resolve_suite_preset(_ctx(vehicle_id="veh-1", clone_source="Qabthah1"))


def test_resolve_preset_custom_no_ancestor_fails_closed() -> None:
    with pytest.raises(ValueError, match="rocket_id is required"):
        _resolve_suite_preset(_ctx(vehicle_id="veh-1", clone_source=None))


def test_resolve_preset_unresolvable_clone_source_fails_closed() -> None:
    with pytest.raises(ValueError, match="rocket_id is required"):
        _resolve_suite_preset(
            _ctx(vehicle_id="veh-1", clone_source="ghost_rocket_zzz")
        )


def test_property_suite_records_rocket_id_preset_end_to_end(
    client: TestClient,
) -> None:
    """Wire-level: passing ``rocket_id`` flows through the orchestrator
    into the real property suite and is recorded in the report metrics
    (the surface the Stage 5 UI + audit consume)."""
    identity = _create_signed_verify_identity(client)
    r = client.post(
        "/api/verify/run", json={"suites": ["property"], **identity}
    )
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)

    report = client.get(f"/api/verify/jobs/{job_id}/report").json()
    metrics = report["suites"][0]["metrics"]
    assert metrics["preset"] == "Qabthah1"
    assert metrics["preset_source"] == "rocket_id"


def test_property_without_identity_fails_instead_of_using_default(
    client: TestClient,
) -> None:
    default_job = client.post(
        "/api/verify/run", json={"suites": ["property"]}
    ).json()["job_id"]
    _wait_for_done(client, default_job, timeout_s=30.0)
    default_metrics = (
        client.get(f"/api/verify/jobs/{default_job}/report")
        .json()["suites"][0]["metrics"]
    )

    report = client.get(f"/api/verify/jobs/{default_job}/report").json()
    assert report["overall_status"] == "fail"
    assert default_metrics["identity_gate"] == "failed"
    assert default_metrics["scenario_count"] == 0


def test_differential_suite_records_preset_source(client: TestClient) -> None:
    """The determinism suite must also disclose which rocket it proved
    reproducible (otherwise a green 'byte-equal' badge could be Qabthah1
    masquerading as the operator's design)."""
    identity = _create_signed_verify_identity(client)
    r = client.post(
        "/api/verify/run", json={"suites": ["differential"], **identity}
    )
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id, timeout_s=30.0)
    metrics = client.get(
        f"/api/verify/jobs/{job_id}/report"
    ).json()["suites"][0]["metrics"]
    assert metrics["preset"] == "Qabthah1"
    assert metrics["preset_source"] == "rocket_id"
