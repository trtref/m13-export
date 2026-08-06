"""Shared complete Verify authority evidence for cross-stage tests."""

from __future__ import annotations

import hashlib

from m13_py.server import acceptance, verify


def passing_gnc_acceptance() -> verify.VerifyGncAcceptance:
    metrics = acceptance.AcceptanceReport(
        command_kind="attitude",
        rise_time_s=0.2,
        settling_time_s=0.8,
        overshoot_pct=5.0,
        steady_state_error_pct=1.0,
        cross_coupling_pct=1.0,
        gain_margin_db=10.0,
        phase_margin_deg=45.0,
        command_to_motion_lag_ms=5.0,
        margin_source="vehicle_trajectory",
        margin_points_swept=3,
    )
    thresholds = verify.VerifyAcceptanceThresholds(
        rise_time_max_s=1.0,
        settling_time_max_s=2.0,
        command_to_motion_lag_max_ms=20.0,
    )
    rows = (
        ("rise_time_s", metrics.rise_time_s, "<=", thresholds.rise_time_max_s),
        ("settling_time_s", metrics.settling_time_s, "<=", thresholds.settling_time_max_s),
        ("overshoot_pct", metrics.overshoot_pct, "<=", thresholds.overshoot_max_pct),
        ("steady_state_error_pct", metrics.steady_state_error_pct, "<=", thresholds.steady_state_error_max_pct),
        ("cross_coupling_pct", metrics.cross_coupling_pct, "<=", thresholds.cross_coupling_max_pct),
        ("gain_margin_db", metrics.gain_margin_db, ">=", thresholds.gain_margin_min_db),
        ("phase_margin_deg", metrics.phase_margin_deg, ">=", thresholds.phase_margin_min_deg),
        ("command_to_motion_lag_ms", metrics.command_to_motion_lag_ms, "<=", thresholds.command_to_motion_lag_max_ms),
    )
    return verify.VerifyGncAcceptance(
        evaluation_status="evaluated",
        gnc_id="g-fixture",
        gnc_signed_hash="b" * 64,
        control_backend="pid-cascade",
        metrics=metrics,
        thresholds=thresholds,
        checks=[
            verify.VerifyAcceptanceCheck(
                metric=metric,
                measured=float(measured),
                comparator=comparator,
                limit=float(limit),
                passed=True,
            )
            for metric, measured, comparator, limit in rows
        ],
        overall_pass=True,
        metric_source="test fixture with vehicle-derived margins",
        configuration_basis="test fixture",
    )


def complete_report_identity(
    report: verify.VerifyJobReport,
    request: verify.VerifyRunRequest,
) -> None:
    """Attach the new required authority block to a cross-stage fixture."""
    report.gnc_id = "g-fixture"
    report.request_hash = hashlib.sha256(
        verify.canonical_verify_request_bytes(request)
    ).hexdigest()
    report.gnc_acceptance = passing_gnc_acceptance()


async def prepare_and_sign_job(
    job_id: str,
    *,
    actor: str = "alice",
    summary: str = "cross-stage authority fixture",
) -> verify.VerifyJobReport:
    payload = await verify.prepare_verify_signing_payload(job_id, actor)
    return await verify.sign_verify_report(
        job_id,
        verify.VerifySignRequest(
            preparation_id=payload.preparation_id,
            expected_payload_sha256=payload.payload_sha256,
            summary=summary,
        ),
        actor,
    )
