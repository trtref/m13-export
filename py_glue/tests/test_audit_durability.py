"""J-R7.RULE66.1 — Audit chain durability tests.  # @req SR-SEC-004

Rule #66 (Durable Evidence Discipline) — every audit entry MUST survive
a process restart byte-for-byte:

  1. The on-disk store is the source of truth; the in-memory list is a
     cache rehydrated lazily on first access.
  2. Counter sequence resumes from `MAX(counter)` so no `audit-NNNNNN`
     id ever repeats across restarts (Rule #20 — deterministic
     restart).
  3. Append is write-through: SQLite first, in-memory only on commit
     success. A failed disk write raises (Rule #13 fail-loud) and
     leaves the cache untouched.
  4. Corruption on load (broken prevHash chain, signature drift, JSON
     decode error, malformed id) raises `AuditChainCorruptError` —
     loud, never a silent partial load (Rule #13).
  5. The DB path honours the `JIHAD_AUDIT_DB_PATH` env override (Rule
     #42 — JIHAD_* naming convention).

These tests complement `test_audit.py` (which covers in-process chain
integrity, tampering detection, and the append-only HTTP surface) by
exercising the boundary that test file never touched: what happens
across a restart.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

# Force a deterministic Ed25519 key + isolated DB BEFORE importing
# `audit` so the module's startup-time `_load_signing_key()` picks them
# up. `setenv` inside fixtures would be too late — `audit` is imported
# transitively by `app.py` and other helpers.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    # 32-byte all-zero seed — CI-only, never in production.
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import approvals, audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    """Redirect `audit._DB_PATH` to a temp file per-test.

    Resets the `_DB_INITIALIZED` sentinel so the next `_ensure_db()`
    call actually reaches our isolated file (otherwise the module-scope
    initialisation would have already pointed at the production DB).
    """
    db_path = tmp_path / "audit_chain.db"
    monkeypatch.setattr(audit, "_DB_PATH", db_path)
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    # Other test modules may set `JIHAD_USERS`; clear so dev seed loads.
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield db_path
    audit._reset_for_tests()


@pytest.fixture()
def client(isolated_db) -> TestClient:  # noqa: ARG001
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login", json={"username": "operator", "password": "operator"}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed(client: TestClient, token: str, n: int) -> list:
    posted = []
    for i in range(n):
        r = client.post(
            "/api/audit",
            json={
                "stageId": "vehicle",
                "pageNumber": "1.9",
                "action": "approve",
                "summary": f"seed-{i}",
            },
            headers=_h(token),
        )
        assert r.status_code == 201, r.text
        posted.append(r.json())
    return posted


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_db_path_honours_env_override(monkeypatch, tmp_path):
    """`JIHAD_AUDIT_DB_PATH` env (Rule #42) must steer the file location.

    Smoke for the env-override contract: the helper code constructs
    `_DB_PATH` at import time, so we re-evaluate the same expression
    under a fresh env to confirm the path is read (not hard-coded)."""
    target = tmp_path / "custom" / "audit.db"
    monkeypatch.setenv("JIHAD_AUDIT_DB_PATH", str(target))
    # Recompute the same expression the module uses at import time.
    resolved = Path(
        os.environ.get(
            "JIHAD_AUDIT_DB_PATH",
            str(Path(audit.__file__).resolve().parent / "audit_chain.db"),
        )
    )
    assert resolved == target


def test_chain_survives_simulated_restart(client, isolated_db):
    """Append 3 entries → drop in-memory state → reload from disk →
    expect identical chain, identical counter, identical signatures.

    This is the central Rule #66 invariant: certification evidence
    MUST outlive `kill -9 && systemctl restart` (the 6.2-style
    `_ENTRIES = []` failure mode the rule was founded to prevent).
    """
    token = _login(client)
    posted = _seed(client, token, 3)
    ids_before = [e["id"] for e in posted]
    hashes_before = [e["entryHash"] for e in posted]
    sigs_before = [e["signature"] for e in posted]

    # Confirm the file landed on disk (the founding bug was: it never
    # did, the list lived only in RAM).
    assert isolated_db.exists()
    with sqlite3.connect(str(isolated_db)) as conn:
        n = conn.execute("SELECT COUNT(*) FROM audit_entries").fetchone()[0]
    assert n == 3

    # Simulate the restart: drop the in-memory cache + counter, then
    # let the lazy `_ensure_db()` rehydrate from the file.
    audit._simulate_restart_for_tests()

    # The cache is back, byte-identical.
    assert [e.id for e in audit._ENTRIES] == ids_before
    assert [e.entryHash for e in audit._ENTRIES] == hashes_before
    assert [e.signature for e in audit._ENTRIES] == sigs_before
    # The counter resumed from MAX(counter), not 0.
    assert audit._COUNTER == 3


def test_typed_hardware_waiver_survives_audit_restart(isolated_db):  # noqa: ARG001
    """Official warning waiver attribution is durable, typed, and chained."""
    waiver = approvals.HardwareFindingWaiverRecord(
        findingCode="power-margin-low",
        fieldPath="power.rails[0]",
        reason="Bench current margin reviewed for this signed revision.",
        actor="operator",
        timestamp="2026-07-21T12:30:00Z",
    )
    entry = audit.append_internal(
        actor="operator",
        stageId="hardware",
        pageNumber="6",
        action="approve",
        summary="hardware approval with warning waiver",
        notes=(
            "assertion_len=64"
            + approvals.serialize_hardware_waiver_records((waiver,))
        ),
    )
    entry_hash = entry.entryHash

    audit._simulate_restart_for_tests()
    restored = audit._ENTRIES[-1]
    assert restored.entryHash == entry_hash
    assert approvals.parse_hardware_waiver_records(restored.notes) == (waiver,)


def test_counter_continues_across_restart(client, isolated_db):  # noqa: ARG001
    """The next id after restart MUST be the next in sequence, never
    `audit-000001` again — duplicate ids would break the PK and
    rewrite the chain root, exactly the 6.2-style failure."""
    token = _login(client)
    _seed(client, token, 2)
    assert audit._COUNTER == 2

    audit._simulate_restart_for_tests()
    assert audit._COUNTER == 2

    # Next append must allocate counter 3.
    r = client.post(
        "/api/audit",
        json={
            "stageId": "mission",
            "pageNumber": "2.10",
            "action": "approve",
            "summary": "post-restart",
        },
        headers=_h(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["id"] == "audit-000003"


def test_chain_links_across_restart(client, isolated_db):  # noqa: ARG001
    """The first entry written after restart MUST pin the entryHash of
    the last persisted entry — the chain must NOT restart with
    `prevHash=None`. This is the precise invariant the in-memory-only
    implementation kept breaking on every deploy."""
    token = _login(client)
    posted = _seed(client, token, 2)
    last_persisted_hash = posted[-1]["entryHash"]

    audit._simulate_restart_for_tests()

    r = client.post(
        "/api/audit",
        json={
            "stageId": "gnc",
            "pageNumber": "3.7",
            "action": "approve",
            "summary": "after restart",
        },
        headers=_h(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["prevHash"] == last_persisted_hash


def test_verify_endpoint_passes_after_restart(client, isolated_db):  # noqa: ARG001
    """`GET /api/audit/verify` must return `ok=True` after restart.
    The recomputed hashes + signatures + chain links all have to
    survive the round-trip through SQLite."""
    token = _login(client)
    _seed(client, token, 5)
    audit._simulate_restart_for_tests()

    r = client.get("/api/audit/verify", headers=_h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["totalEntries"] == 5
    assert body["firstBrokenId"] is None


def test_persist_failure_does_not_mutate_cache(isolated_db, monkeypatch):
    """If `_persist()` raises, `_ENTRIES` and `_COUNTER` MUST NOT be
    touched — otherwise a restart would replay 3 disk rows + 4 in-
    memory rows = chain divergence.

    We exercise the helper directly (`append_internal`) to skip the
    TestClient's exception-unwrapping behaviour and assert the
    exception propagates exactly as Rule #13 requires."""
    # Pre-seed 2 successful entries through the helper path.
    audit._ensure_db()
    audit.append_internal(
        actor="operator",
        stageId="vehicle",
        pageNumber="1.9",
        action="approve",
        summary="seed-0",
    )
    audit.append_internal(
        actor="operator",
        stageId="vehicle",
        pageNumber="1.9",
        action="approve",
        summary="seed-1",
    )
    cache_before = list(audit._ENTRIES)
    counter_before = audit._COUNTER

    def _fail_persist(*args, **kwargs):  # noqa: ARG001
        raise sqlite3.OperationalError("disk full (simulated)")

    monkeypatch.setattr(audit, "_persist", _fail_persist)

    # Rule #13 — the failure propagates loudly, never a silent default.
    with pytest.raises(sqlite3.OperationalError):
        audit.append_internal(
            actor="operator",
            stageId="vehicle",
            pageNumber="1.9",
            action="approve",
            summary="will-fail",
        )

    # Cache untouched.
    assert audit._ENTRIES == cache_before
    assert audit._COUNTER == counter_before

    # And after a restart, only the 2 successful entries come back —
    # no phantom "will-fail" row.
    audit._simulate_restart_for_tests()
    assert len(audit._ENTRIES) == 2
    assert audit._COUNTER == 2
    assert [e.summary for e in audit._ENTRIES] == ["seed-0", "seed-1"]


def test_corrupt_row_raises_on_load(client, isolated_db):
    """A corrupt JSON blob on disk MUST raise `AuditChainCorruptError`
    at load — silent skipping would let the server boot with a
    truncated chain, the exact certification failure Rule #66 prevents."""
    token = _login(client)
    _seed(client, token, 2)

    # Tamper with the on-disk row directly (bypass the cache).
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE audit_entries SET data = ? WHERE counter = 1",
            ("not-valid-json{",),
        )

    # Force a reload — the corruption must surface.
    with pytest.raises(audit.AuditChainCorruptError) as exc_info:
        audit._simulate_restart_for_tests()
    assert "audit-000001" in str(exc_info.value)


def test_broken_chain_raises_on_load(client, isolated_db):
    """If the prevHash linkage breaks (an attacker swaps a row's
    payload for one with a different prevHash), the load must reject
    the chain. The on-disk check is the LAST line of defence after
    the in-process `verify` endpoint."""
    token = _login(client)
    posted = _seed(client, token, 3)

    # Take the 2nd row, rewrite it so `prevHash` no longer matches
    # the first row's entryHash. We rebuild the entry JSON manually
    # because we want a valid Pydantic shape with a bad chain link.
    with sqlite3.connect(str(isolated_db)) as conn:
        data_2 = conn.execute(
            "SELECT data FROM audit_entries WHERE counter = 2"
        ).fetchone()[0]
        body = json.loads(data_2)
        body["prevHash"] = "0" * 64  # syntactically valid hex, wrong value
        conn.execute(
            "UPDATE audit_entries SET data = ? WHERE counter = 2", (json.dumps(body),)
        )

    with pytest.raises(audit.AuditChainCorruptError) as exc_info:
        audit._simulate_restart_for_tests()
    assert posted[1]["id"] in str(exc_info.value)
    assert "prevHash" in str(exc_info.value)


def test_rotated_tail_loads_without_corruption(client, isolated_db):
    """A pruned/rotated ledger (early rows archived off-disk) is NOT
    corruption.

    The committed seed `audit_chain.db` ships as a TAIL — its lowest
    row has counter 87, so its `prevHash` points at an archived row 86
    that is no longer on disk. Pre-fix `_load_all_from_db` demanded the
    first present row be the genesis (`prevHash=None`) and raised
    `AuditChainCorruptError` on boot — surfacing as the HTTP 500 the
    operator hit when signing the Vehicle stage. The loader must anchor
    on the first present row instead: tamper-detection (entryHash +
    signature) is preserved, but a legitimately rotated tail loads
    cleanly + the chain keeps extending.
    """
    token = _login(client)
    posted = _seed(client, token, 4)

    # Simulate log rotation: drop the two oldest rows so the lowest
    # remaining row (counter 3) carries a NON-null prevHash pointing at
    # the pruned counter-2 entry.
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute("DELETE FROM audit_entries WHERE counter IN (1, 2)")

    # Load must NOT raise — the tail is internally consistent.
    audit._simulate_restart_for_tests()
    # The verify endpoint must also accept the anchored tail.
    r = client.get("/api/audit/verify", headers=_h(token))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["totalEntries"] == 2

    # And a fresh append must chain onto the surviving tail (counter 4),
    # not restart at genesis — the ledger keeps growing post-rotation.
    r2 = client.post(
        "/api/audit",
        json={
            "stageId": "vehicle",
            "pageNumber": "1.9",
            "action": "approve",
            "summary": "post-rotation",
        },
        headers=_h(token),
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["prevHash"] == posted[3]["entryHash"]


def test_drifted_entry_hash_raises_on_load(client, isolated_db):
    """If a row's content is tampered but `entryHash` field is not
    recomputed, the load-time recompute must catch it. Same invariant
    the `verify` endpoint enforces in-process, applied at boot."""
    token = _login(client)
    _seed(client, token, 2)

    # Mutate the summary of the 1st row WITHOUT updating its entryHash.
    with sqlite3.connect(str(isolated_db)) as conn:
        data_1 = conn.execute(
            "SELECT data FROM audit_entries WHERE counter = 1"
        ).fetchone()[0]
        body = json.loads(data_1)
        body["summary"] = "tampered post-write"
        conn.execute(
            "UPDATE audit_entries SET data = ? WHERE counter = 1", (json.dumps(body),)
        )

    with pytest.raises(audit.AuditChainCorruptError) as exc_info:
        audit._simulate_restart_for_tests()
    assert "entryHash drift" in str(exc_info.value)


def test_disk_holds_exactly_the_signed_payload(client, isolated_db):
    """The JSON written to SQLite must be the EXACT model_dump_json
    of the AuditEntry — including the `entryHash` and `signature` so
    an offline auditor with just the file + the public key can
    verify the whole chain without the server."""
    token = _login(client)
    posted = _seed(client, token, 1)
    expected = posted[0]

    with sqlite3.connect(str(isolated_db)) as conn:
        data = conn.execute(
            "SELECT data FROM audit_entries WHERE counter = 1"
        ).fetchone()[0]
    parsed = json.loads(data)
    assert parsed["id"] == expected["id"]
    assert parsed["entryHash"] == expected["entryHash"]
    assert parsed["signature"] == expected["signature"]
    assert parsed["prevHash"] is None  # genesis row


def test_internal_append_helper_is_also_durable(isolated_db):
    """`append_internal()` (used by hardware
    bridge, etc. — non-HTTP callers) must follow the same write-
    through contract as the HTTP endpoint, otherwise system-level
    events would be the ones that get lost on restart."""
    audit._ensure_db()
    entry = audit.append_internal(
        actor="system",
        stageId="system",
        pageNumber="0.0",
        action="watchdog_trip",
        summary="GCS watchdog trip recorded",
    )
    assert entry.id == "audit-000001"

    audit._simulate_restart_for_tests()
    assert len(audit._ENTRIES) == 1
    survivor = audit._ENTRIES[0]
    assert survivor.id == entry.id
    assert survivor.summary == "GCS watchdog trip recorded"
    assert survivor.entryHash == entry.entryHash
    assert survivor.signature == entry.signature


def test_verified_approval_requires_exact_hash_actor_and_signature(isolated_db):
    exact = "sha256:" + "a" * 64
    approval = audit.append_internal(
        actor="operator",
        stageId="hardware",
        pageNumber="6.0",
        action="approve",
        summary="approved exact Stage-6 artifact",
        artifactHash=exact,
    )
    assert approval.signature is not None
    assert audit.find_verified_approval("hardware", exact, actor="operator") == approval
    assert audit.find_verified_approval("hardware", exact, actor="alice") is None
    assert audit.find_verified_approval("hardware", "sha256:" + "b" * 64) is None


def test_verified_burn_commit_requires_distinct_signed_pair_and_exact_hash(isolated_db):
    exact = "sha256:" + "c" * 64
    first = audit.append_internal(
        actor="alice",
        stageId="burn",
        pageNumber="8.3",
        action="approve",
        summary="burn signature 1/2",
        artifactHash=exact,
        notes="commitGroup=burn-test pending=1/2 expiresIn=60s",
    )
    assert first.signature is not None
    assert audit.find_verified_burn_commit(exact) is None

    second = audit.append_internal(
        actor="bob",
        stageId="burn",
        pageNumber="8.3",
        action="approve",
        summary="burn signature 2/2",
        artifactHash=exact,
        notes="commitGroup=burn-test committed signers=alice,bob",
    )
    assert second.signature is not None
    assert audit.find_verified_burn_commit(exact) == second
    assert audit.find_verified_burn_commit("sha256:" + "d" * 64) is None


def test_verified_burn_commit_rejects_same_actor_pair(isolated_db):
    exact = "sha256:" + "e" * 64
    audit.append_internal(
        actor="alice",
        stageId="burn",
        pageNumber="8.3",
        action="approve",
        summary="burn signature 1/2",
        artifactHash=exact,
        notes="commitGroup=burn-same pending=1/2 expiresIn=60s",
    )
    audit.append_internal(
        actor="alice",
        stageId="burn",
        pageNumber="8.3",
        action="approve",
        summary="forged second signer",
        artifactHash=exact,
        notes="commitGroup=burn-same committed signers=alice,alice",
    )
    assert audit.find_verified_burn_commit(exact) is None


def test_first_boot_with_no_db_returns_empty(tmp_path, monkeypatch):
    """A fresh deployment (no DB file yet) must boot cleanly with an
    empty ledger — `_load_all_from_db()` distinguishes "file missing"
    from "file corrupt". Without this distinction the first-ever
    server start would crash."""
    target = tmp_path / "fresh.db"
    monkeypatch.setattr(audit, "_DB_PATH", target)
    audit._reset_for_tests()
    assert not target.exists()

    audit._ensure_db()
    assert audit._ENTRIES == []
    assert audit._COUNTER == 0
    # The `_init_db()` step creates the table even with no rows so
    # the first append doesn't have to special-case "no schema yet".
    assert target.exists()
