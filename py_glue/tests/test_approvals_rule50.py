"""Rule #50 server-side mirror tests — D5 founding closure.

Each branch of ``_check_simulate_signable`` is exercised twice:

  • a unit-level test that drives the validator directly with a
    synthetic snapshot dict and asserts the (ok, reason) tuple
    matches the spec; and
  • a wire-level test that POSTs to ``/api/approvals`` via
    FastAPI's ``TestClient`` and asserts the right HTTP status
    + the right reason string surfaces in ``detail``.

The branch matrix mirrors the TS validator's
``workflowGateValidator.spec.ts`` so a future drift between the
two sides is immediately visible (Rule #14 cross-language parity
extended to validator outputs).
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Seed users BEFORE importing auth — mirrors `test_approvals.py` pattern.
# Use assignment (not setdefault) so our users always win even if another
# test file already set JIHAD_USERS via setdefault at import time.
os.environ["JIHAD_USERS"] = (
    "fd1:pass1:flight_director|approver|engineer|viewer,"
    "approver1:pass:approver|engineer|viewer"
)
# NOTE: do NOT set JIHAD_AUDIT_SIGNING_KEY at module scope — that bleeds
# into the audit chain tests in test_audit.py which expect either no key
# (UNSIGNED chain) or a properly base64-encoded 32-byte key. The
# `client_and_token` fixture below calls `_load_signing_key(force=True)`
# which re-reads whatever env is currently set without mutating it.

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import approvals as _approvals_mod  # noqa: E402
from m13_py.server import audit as _audit_mod  # noqa: E402
from m13_py.server import auth as _auth_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Direct unit tests against the validator function
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def approvals_module():
    return importlib.import_module("m13_py.server.approvals")


def _verdict(**fields: Any) -> Dict[str, Any]:
    """Build a verdict snapshot with required keys present so the
    backend branches resolve in the expected order."""
    defaults: Dict[str, Any] = {
        "status": "pass",
        "kpis": {},
        "strictPhysicsCheck": True,
    }
    defaults.update(fields)
    return defaults


def _draft(verdict: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Wrap a verdict in a draft-shape snapshot (mirrors the
    frontend ApprovalGate :payload contract)."""
    if verdict is None:
        return {}
    return {"verdict": verdict}


def test_validator_rejects_none_snapshot(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(None)
    assert ok is False
    assert "verdict" in reason.lower()


def test_validator_rejects_non_strict_physics_run(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(strictPhysicsCheck=False)),
    )
    assert ok is False
    assert "strict physics mode" in reason


def test_validator_rejects_empty_snapshot(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable({})
    assert ok is False
    assert "run page 4.1 first" in reason.lower()


def test_validator_rejects_cancelled_request_with_reason(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="cancelled", kpis={"cancellation_reason": "operator_cancelled"})),
    )
    assert ok is False
    assert "cancelled (operator_cancelled)" in reason


def test_validator_rejects_cancelled_request_no_reason(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="cancelled")),
    )
    assert ok is False
    assert reason.startswith("Simulation request was cancelled. ")


def test_validator_rejects_failed_run(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="fail", error="HTTP 503")),
    )
    assert ok is False
    assert "FAILED: HTTP 503" in reason


def test_validator_rejects_mock_preview(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="pass", kpis={"source": 0})),
    )
    assert ok is False
    assert "Mock preview" in reason


def test_validator_rejects_envelope_violation(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                envelope={"violated": True, "violation_reason": "geofence_breach"},
            ),
        ),
    )
    assert ok is False
    assert "geofence_breach" in reason
    assert "Envelope violation recorded" in reason


def test_validator_rejects_gload_violation(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                gLoad={
                    "violated": True,
                    "peak_g_load": 12.4,
                    "g_load_max_configured": 8.0,
                },
            ),
        ),
    )
    assert ok is False
    assert "peak 12.4 g exceeded configured 8.0 g" in reason


def test_validator_rejects_sub_jackson_gain_margin(approvals_module) -> None:
    # The D5 founding scenario — exactly the case the pre-fix
    # ApprovalGate sealed without complaint.
    ok, reason = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                acceptance={"gain_margin_db": 4.2, "phase_margin_deg": 45.0},
            ),
        ),
    )
    assert ok is False
    assert "Gain margin 4.20 dB" in reason
    assert "Jackson §VII threshold 6.0 dB" in reason


def test_validator_rejects_sub_jackson_phase_margin(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                acceptance={"gain_margin_db": 8.5, "phase_margin_deg": 22.0},
            ),
        ),
    )
    assert ok is False
    assert "Phase margin 22.0°" in reason
    assert "Jackson §VII threshold 30.0°" in reason


def test_validator_rejects_los_fidelity_caveat(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="pass", kpis={"los_fidelity": "truth_rate"})),
    )
    assert ok is False
    assert 'LOS fidelity caveat active ("truth_rate")' in reason


def test_validator_rejects_maneuver_fidelity_caveat(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(_verdict(status="pass", kpis={"maneuver_fidelity": "truth_target_accel"})),
    )
    assert ok is False
    assert 'Maneuver fidelity caveat active ("truth_target_accel")' in reason


def test_validator_accepts_clean_pass(approvals_module) -> None:
    ok, reason = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                kpis={"apogee_m": 8400, "max_q_pa": 102000},
                acceptance={"gain_margin_db": 8.5, "phase_margin_deg": 45.0},
            ),
        ),
    )
    assert ok is True
    assert reason == ""


def test_validator_accepts_pass_at_jackson_threshold(approvals_module) -> None:
    # Exactly at the threshold ⇒ NOT a failure (the spec is "below").
    ok, _ = approvals_module._check_simulate_signable(
        _draft(
            _verdict(
                status="pass",
                acceptance={"gain_margin_db": 6.0, "phase_margin_deg": 30.0},
            ),
        ),
    )
    assert ok is True


def test_validator_accepts_bare_verdict_dict(approvals_module) -> None:
    # Programmatic clients may send the verdict directly (without
    # the draft wrapper) — the validator must accept both shapes.
    ok, reason = approvals_module._check_simulate_signable(
        _verdict(
            status="pass",
            acceptance={"gain_margin_db": 8.0, "phase_margin_deg": 35.0},
        ),
    )
    assert ok is True
    assert reason == ""


# ---------------------------------------------------------------------------
# Wire-level integration tests against POST /api/approvals
# ---------------------------------------------------------------------------


@pytest.fixture
def client_and_token():
    """Spin up a TestClient + log in as `fd1` (flight_director |
    approver role) so the approval endpoint is reachable. Resets
    in-memory approvals + audit state between tests."""
    _audit_mod._reset_for_tests()
    _audit_mod._load_signing_key(force=True)
    _approvals_mod._reset_for_tests()
    # Set our users explicitly so cross-file env contamination doesn't break login.
    os.environ["JIHAD_USERS"] = (
        "fd1:pass1:flight_director|approver|engineer|viewer,"
        "approver1:pass:approver|engineer|viewer"
    )
    _auth_mod._USERS, _auth_mod._ROLES = _auth_mod._seed_users()
    client = TestClient(create_app())
    r = client.post("/api/auth/login", json={"username": "fd1", "password": "pass1"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    yield client, token


def _auth_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _open_challenge(
    client: TestClient,
    token: str,
    stage: str = "simulate",
    page: str = "4.5",
) -> str:
    """Helper that mints a challenge so the submit endpoint accepts."""
    r = client.post(
        "/api/approvals/challenge",
        json={"stageId": stage, "pageNumber": page},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    return r.json()["challenge"]


def _build_approval_body(
    *,
    challenge: str,
    verdictSnapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "stageId": "simulate",
        "pageNumber": "4.5",
        "challenge": challenge,
        "assertion": "softsign:0xdeadbeef",
        "artifactHash": "abc123",
        "summary": "Simulate · review (test)",
        "verdictSnapshot": verdictSnapshot,
    }


def test_post_approval_accepts_fused_reserve_without_separated_stack(
    client_and_token,
) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token, stage="gnc", page="3.7")
    body = {
        "stageId": "gnc",
        "pageNumber": "3.7",
        "challenge": challenge,
        "assertion": "softsign:fused-reference",
        "artifactHash": "fused-reference-hash",
        "summary": "Fused Reserve catalog reference",
        "verdictSnapshot": {
            "gncMode": "fused-reserve",
            "navigation": {"backend": "truth"},
            "guidance": None,
            "control": None,
            "allocation": None,
            "visitedPages": [
                "sensors",
                "navigation",
                "guidance",
                "seeker",
                "control",
                "allocation",
            ],
        },
    }
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True


def test_post_approval_rejects_cancelled_request_with_422(client_and_token) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(
        challenge=challenge,
        verdictSnapshot=_draft(
            _verdict(status="cancelled", kpis={"cancellation_reason": "operator_cancelled"}),
        ),
    )
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 422, r.text
    assert "cancelled" in r.json()["detail"]
    assert "operator_cancelled" in r.json()["detail"]


def test_post_approval_rejects_sub_jackson_margins_with_422(client_and_token) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(
        challenge=challenge,
        verdictSnapshot=_draft(
            _verdict(
                status="pass",
                acceptance={"gain_margin_db": 4.2, "phase_margin_deg": 45.0},
            ),
        ),
    )
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 422, r.text
    assert "Gain margin 4.20 dB" in r.json()["detail"]
    assert "Jackson §VII threshold" in r.json()["detail"]


def test_post_approval_rejects_fidelity_caveat_with_422(client_and_token) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(
        challenge=challenge,
        verdictSnapshot=_draft(
            _verdict(status="pass", kpis={"los_fidelity": "truth_rate"}),
        ),
    )
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 422, r.text
    assert "LOS fidelity caveat active" in r.json()["detail"]


def test_post_approval_accepts_clean_pass(client_and_token) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(
        challenge=challenge,
        verdictSnapshot=_draft(
            _verdict(
                status="pass",
                kpis={"apogee_m": 8400},
                acceptance={"gain_margin_db": 8.5, "phase_margin_deg": 45.0},
            ),
        ),
    )
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["auditId"]


def test_post_approval_rejects_when_snapshot_omitted(
    client_and_token,
) -> None:
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(challenge=challenge, verdictSnapshot=None)
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 422, r.text
    assert "verdict evidence is required" in r.text


def test_generic_approval_rejects_vehicle_without_atomic_record_sign(
    client_and_token,
) -> None:
    """A browser snapshot cannot manufacture vehicle approval authority."""
    client, token = client_and_token
    challenge = _open_challenge(client, token, stage="vehicle", page="1.9")
    r = client.post(
        "/api/approvals",
        json={
            "stageId": "vehicle",
            "pageNumber": "1.9",
            "challenge": challenge,
            "assertion": "softsign:vehicle",
            "artifactHash": "veh1",
            "summary": "Vehicle · sign-off",
            "verdictSnapshot": {
                "family": "ballistic_missile",
                "frame": {"length_m": 5.0, "diameter_m": 0.5},
                "stages": [
                    {"index": 1, "name": "Booster", "propulsion": {"kind": "solid"}}
                ],
                "massProperties": {"wet": {"mass_kg": 1000.0}},
            },
        },
        headers=_auth_headers(token),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "vehicle_approval_requires_atomic_sign"
    assert "/api/vehicles/{vehicle_id}/sign" in detail["remediation"]
    audit_rows = client.get(
        "/api/audit?stageId=vehicle",
        headers=_auth_headers(token),
    ).json()
    assert not any(row["action"] == "approve" for row in audit_rows)


def test_post_approval_writes_reject_audit_row_with_reason(client_and_token) -> None:
    """Fail-loud audit (Rule #13) — the rejection lands in the audit log
    so a future investigator can prove the gate did its job."""
    client, token = client_and_token
    challenge = _open_challenge(client, token)
    body = _build_approval_body(
        challenge=challenge,
        verdictSnapshot=_draft(_verdict(status="cancelled", kpis={})),
    )
    r = client.post("/api/approvals", json=body, headers=_auth_headers(token))
    assert r.status_code == 422

    # The reject row must exist in the audit chain.
    r = client.get("/api/audit", headers=_auth_headers(token))
    assert r.status_code == 200, r.text
    payload = r.json()
    # The endpoint may return a bare list or `{entries: [...]}` — handle both.
    if isinstance(payload, dict):
        rows = payload.get("entries", [])
    else:
        rows = payload
    reject_rows = [
        e for e in rows
        if e.get("action") == "reject"
        and e.get("stageId") == "simulate"
        and "Rule #50" in (e.get("summary") or "")
    ]
    assert len(reject_rows) >= 1, f"expected ≥1 Rule #50 reject row, got rows={rows!r}"
