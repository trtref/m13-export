"""J-R4.10.3 (XZ-110) — HIL mode-switch audit trail tests.  # @req SR-HIL-MODE-AUDIT-001

Wire-level tests for `append_mode_switch` + `POST /api/audit/mode-switch`.

Scope (Rule #29 essential tests applicable to this session):

  • #4 wire-level schema parity — FastAPI TestClient (NOT a mock), covers
    `populate_by_name=True` (snake + camel) and `extra="forbid"`.
  • #6 fault-injection — no-op transition (`from == to`) MUST raise
    `ValueError` from the helper AND HTTP 422 from the endpoint, with a
    structured envelope that names the rule.
  • #9 reproducibility — chain integrity + Ed25519 signature survive a
    simulated restart (Rule #66 inheritance), counter resumes from
    `MAX(counter)`, prevHash linkage holds across the boundary.

Out of scope (intentionally):

  • #5 mission journey e2e — the UI mode toggle (J-R4.10.2) does not exist
    yet, so there is no "Stage 0 → firmware byte" path to exercise. The
    audit hook is the backend half of the eventual journey.
  • Vue mount test — the TS wrapper is deliberately NOT added (Rule #49
    `ui_orphan` avoidance). The wider J-R4.10 sessions ship the UI.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

import pytest

# Force a deterministic Ed25519 key BEFORE importing `audit` so signing is
# active when the module's startup-time `_load_signing_key()` runs.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    # 32-byte all-zero seed — CI-only, never production.
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures (mirror test_audit_durability.py so the two files share the
# same isolation contract — Rule #23 reusability)
# ---------------------------------------------------------------------------
@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "audit_chain.db"
    monkeypatch.setattr(audit, "_DB_PATH", db_path)
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield db_path
    audit._reset_for_tests()


@pytest.fixture()
def client(isolated_db) -> TestClient:  # noqa: ARG001 — fixture side-effect only
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login", json={"username": "operator", "password": "operator"}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Happy path: a full Sim → HIL-Soft → HIL-Hard ramp emits three linked
#    audit rows. The chain is the operator's certification evidence.
# ---------------------------------------------------------------------------
def test_three_mode_ramp_writes_linked_chain(client: TestClient) -> None:
    token = _login(client)

    # Sim-only → HIL-Soft: typical bench start.
    r1 = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "hil-soft",
            "reason": "starting servo bench warm-up",
        },
        headers=_h(token),
    )
    assert r1.status_code == 201, r1.text
    # HIL-Soft → HIL-Hard: this is the DAL-A approval moment — operator
    # is handing the loop to the real flight controller.
    r2 = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "hil-soft",
            "toMode": "hil-hard",
            "reason": "FC GNC bring-up ready; range cleared by RSO",
            "missionId": "mis-2026-06-04-bench-01",
        },
        headers=_h(token),
    )
    assert r2.status_code == 201, r2.text
    # HIL-Hard → Sim-only: bench shutdown back to safe state.
    r3 = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "hil-hard",
            "toMode": "sim-only",
            "reason": "test campaign complete; powering down FC",
            "simulated": False,
        },
        headers=_h(token),
    )
    assert r3.status_code == 201, r3.text

    rows = [r1.json(), r2.json(), r3.json()]

    # All three rows are `mode_switch` against `system`.
    for row in rows:
        assert row["action"] == "mode_switch"
        assert row["stageId"] == "system"
        assert row["pageNumber"] == "4.10"

    # Chain linkage: each row's prevHash matches the previous row's entryHash.
    assert rows[0]["prevHash"] is None  # genesis (isolated DB)
    assert rows[1]["prevHash"] == rows[0]["entryHash"]
    assert rows[2]["prevHash"] == rows[1]["entryHash"]

    # Summaries are human-readable.
    assert "sim-only -> hil-soft" in rows[0]["summary"]
    assert "hil-soft -> hil-hard" in rows[1]["summary"]
    assert "hil-hard -> sim-only" in rows[2]["summary"]

    # Notes carry the structured payload (Rule #14 — typed wire ↔ flat notes).
    assert "reason=starting servo bench warm-up" in rows[0]["notes"]
    assert "simulated=false" in rows[0]["notes"]
    assert "mission=mis-2026-06-04-bench-01" in rows[1]["notes"]

    # Every row signed (signing key is configured by the fixture).
    for row in rows:
        assert row["entryHash"]
        assert row["signature"]


# ---------------------------------------------------------------------------
# 2. The chain verifies clean end-to-end after a mode-switch run, AND the
#    `mode_switch` rows interleave with regular `approve` rows without
#    breaking integrity. This pins the AuditAction Literal extension —
#    if we ever lost `"mode_switch"` from the union, the AuditEntry
#    revalidation in `_load_all_from_db` would raise here.
# ---------------------------------------------------------------------------
def test_mode_switch_rows_verify_alongside_regular_audit_rows(
    client: TestClient,
) -> None:
    token = _login(client)

    # A regular sign-off row.
    client.post(
        "/api/audit",
        json={
            "stageId": "vehicle",
            "pageNumber": "1.9",
            "action": "approve",
            "summary": "approved vehicle baseline",
        },
        headers=_h(token),
    )
    # A mode-switch row in the middle.
    client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "hil-soft",
            "reason": "begin pre-flight bench",
        },
        headers=_h(token),
    )
    # Another regular row.
    client.post(
        "/api/audit",
        json={
            "stageId": "mission",
            "pageNumber": "2.10",
            "action": "approve",
            "summary": "approved mission file",
        },
        headers=_h(token),
    )

    # The verify endpoint walks the chain + recomputes every hash +
    # verifies every Ed25519 signature. Mixing actions must not break it.
    r = client.get("/api/audit/verify", headers=_h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    assert body["totalEntries"] == 3
    assert body["firstBrokenId"] is None


# ---------------------------------------------------------------------------
# 3. Fault injection: a no-op transition (from == to) MUST be rejected
#    with HTTP 422 and a structured envelope (Rule #13 fail-loud).
# ---------------------------------------------------------------------------
def test_no_op_transition_rejected_with_structured_envelope(
    client: TestClient,
) -> None:
    token = _login(client)
    r = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "hil-hard",
            "toMode": "hil-hard",  # ← no-op
            "reason": "accidental double-tap",
        },
        headers=_h(token),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    # Structured envelope — the eventual UI banner needs these fields.
    assert detail["message"].startswith("mode switch rejected")
    assert "Rule #13" in detail["rule"]
    assert detail["from_mode"] == "hil-hard"
    assert detail["to_mode"] == "hil-hard"


# ---------------------------------------------------------------------------
# 4. Fault injection: invalid mode values rejected by Pydantic Literal
#    validation BEFORE the helper runs.
# ---------------------------------------------------------------------------
def test_invalid_mode_value_rejected_at_schema(client: TestClient) -> None:
    token = _login(client)
    r = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "rocket-on-fire",  # ← not in HilMode Literal
            "reason": "typo in the playbook",
        },
        headers=_h(token),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# 5. Fault injection: `extra="forbid"` on ModeSwitchRequest catches typos
#    on the wire instead of silently dropping them (Rule #14 wire parity).
# ---------------------------------------------------------------------------
def test_unknown_wire_field_rejected_extra_forbid(client: TestClient) -> None:
    token = _login(client)
    r = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "hil-soft",
            "reason": "fine reason",
            "missDistance_m": 6.2,  # ← typo'd / leaked field
        },
        headers=_h(token),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# 6. Reproducibility (Rule #66 inheritance): the chain — including mode
#    switches — survives a simulated process restart. The post-restart
#    counter must resume from MAX(counter), prevHash linkage holds, and
#    the next append links to the LAST persisted row (the second mode
#    switch).
# ---------------------------------------------------------------------------
def test_mode_switch_chain_survives_simulated_restart(client: TestClient) -> None:
    token = _login(client)
    # Two pre-restart rows: a regular approve + a mode switch.
    client.post(
        "/api/audit",
        json={
            "stageId": "vehicle",
            "pageNumber": "1.9",
            "action": "approve",
            "summary": "pre-restart approval",
        },
        headers=_h(token),
    )
    r2 = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "hil-soft",
            "reason": "pre-restart mode switch",
        },
        headers=_h(token),
    )
    assert r2.status_code == 201
    last_hash_before = r2.json()["entryHash"]

    # Force the chain to reload from disk (Rule #66 — durable evidence).
    audit._simulate_restart_for_tests()

    # Post-restart row links to the LAST persisted hash, NOT to None.
    r3 = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "hil-soft",
            "toMode": "hil-hard",
            "reason": "resumed after restart",
        },
        headers=_h(token),
    )
    assert r3.status_code == 201
    assert r3.json()["prevHash"] == last_hash_before
    # Counter resumes — third row's id is audit-000003, not audit-000001.
    assert r3.json()["id"] == "audit-000003"

    # Verify endpoint walks the full restored chain.
    r4 = client.get("/api/audit/verify", headers=_h(token))
    assert r4.status_code == 200
    body = r4.json()
    assert body["ok"] is True
    assert body["totalEntries"] == 3


# ---------------------------------------------------------------------------
# 7. Internal helper sanity: `append_mode_switch` works without going
#    through the HTTP layer (matters for the eventual J-R4.10.4 bench
#    harness + any C++/Python integration that bypasses FastAPI).
# ---------------------------------------------------------------------------
def test_append_mode_switch_internal_helper_emits_chain_row(
    isolated_db: Path,  # noqa: ARG001 — fixture side-effect only
) -> None:
    entry = audit.append_mode_switch(
        actor="bench-harness",
        from_mode="sim-only",
        to_mode="hil-soft",
        reason="harness-driven smoke",
        simulated=True,
    )
    assert entry.action == "mode_switch"
    assert entry.stageId == "system"
    assert entry.pageNumber == "4.10"
    assert "(rehearsal)" in entry.summary  # simulated=True surfaces here
    assert "simulated=true" in entry.notes
    assert entry.entryHash  # signing key from the fixture; signature populated
    assert entry.signature


def test_append_mode_switch_internal_helper_rejects_no_op(
    isolated_db: Path,  # noqa: ARG001 — fixture side-effect only
) -> None:
    with pytest.raises(ValueError, match="no-op"):
        audit.append_mode_switch(
            actor="bench-harness",
            from_mode="hil-hard",
            to_mode="hil-hard",
            reason="should not record",
        )


# ---------------------------------------------------------------------------
# 8. Auth gate: unauthenticated requests get 401, NOT a silent append.
#    Mirrors the audit chain's existing `Depends(current_user)` contract.
# ---------------------------------------------------------------------------
def test_unauthenticated_mode_switch_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/audit/mode-switch",
        json={
            "fromMode": "sim-only",
            "toMode": "hil-soft",
            "reason": "no token",
        },
        # No Authorization header.
    )
    assert r.status_code == 401, r.text
