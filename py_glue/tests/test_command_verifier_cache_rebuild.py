#!/usr/bin/env python3
"""R5.12 Gap #7 closure — Command verifier cache rebuild from audit chain.

These tests prove that the live `_RECORDS` cache survives process restart
end-to-end. The setup is:

    1. Drive the live REST surface (TestClient + create_app()) to
       create N commands at various stages (Loaded, Uplinked,
       Executing, Completed, Failed, etc.). Every transition writes
       to the SQLite-backed audit chain (Rule #66 already closed for
       `audit.py` in J-R7.RULE66.1).

    2. Call `command_verifier._simulate_restart_for_tests()` — this
       wipes the in-memory `_RECORDS` + `_NEXT_SEQ_ID` + the
       hydration sentinel, but does NOT touch the audit chain on
       disk. The result is byte-identical to a real process restart
       where the chain DB survives but the module's in-memory state
       does not.

    3. Hit any endpoint (`GET /api/commands`, or any transition).
       The first call lazily rebuilds `_RECORDS` from the audit
       chain via `_ensure_records_hydrated()`. The rebuilt cache
       MUST equal the pre-restart cache for every observable field:
       seq_id, kind, payload, timeouts, stage, created_at,
       created_by, is_terminal*.

    4. Forward-only consistency: a rebuilt non-terminal command MUST
       accept further transitions; a rebuilt terminal command MUST
       reject further transitions with 409.

Rule #66 (durable evidence) — closes the previously-deferred entry
documented in `COMMAND_VERIFICATION.md §12`. Companion fix to
J-R7.RULE66.1 which closed `audit.py` itself.

@req SR-CMD-001 @req SR-CMD-002 @req SR-CMD-005 @req SR-CMD-006
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

try:
    import jihad_py  # noqa: F401
    _HAVE_NATIVE = hasattr(jihad_py, "command")
except ImportError:
    _HAVE_NATIVE = False

if not _HAVE_NATIVE:
    pytest.skip(
        "jihad_py.command bindings unavailable — rebuild py_glue/jihad_py to enable",
        allow_module_level=True,
    )

from m13_py.server import audit, auth, command_verifier, create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    auth._USERS["engineer"]  = auth._hash("engineer")  # noqa: SLF001
    auth._USERS["fd"]        = auth._hash("fd")        # noqa: SLF001
    auth._USERS["viewer"]    = auth._hash("viewer")    # noqa: SLF001
    auth._ROLES["engineer"]  = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]        = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]    = ["viewer"]
    yield


@pytest.fixture(autouse=True)
def _reset_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts from an empty in-memory cache AND an empty audit
    chain DB so that hydration ≡ chain replay (no spillover state).

    `audit._reset_for_tests()` already drops the on-disk chain + flips
    the hydration sentinel so the next append rebuilds the table from
    scratch.
    """
    command_verifier._reset_for_tests()  # noqa: SLF001
    audit._reset_for_tests()  # noqa: SLF001
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "fd", pwd: str = "fd") -> Dict[str, str]:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _load(
    client: TestClient,
    headers: Dict[str, str],
    *,
    kind: str = "arm",
    payload: Dict[str, Any] | None = None,
    timeouts_ms: Dict[str, int] | None = None,
) -> dict:
    body: Dict[str, Any] = {"kind": kind, "payload": payload or {}}
    if timeouts_ms is not None:
        body["timeouts_ms"] = timeouts_ms
    r = client.post("/api/commands", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _step(client: TestClient, headers: Dict[str, str], sid: int, endpoint: str,
          body: Dict[str, Any] | None = None) -> dict:
    r = client.post(f"/api/commands/{sid}/{endpoint}",
                    json=body if body is not None else {}, headers=headers)
    assert r.status_code == 200, (endpoint, r.text)
    return r.json()


def _drive_to_completed(client: TestClient, headers: Dict[str, str], sid: int) -> None:
    for ep in ("uplink", "ack", "executing", "completed"):
        _step(client, headers, sid, ep)


def _drive_to_executing(client: TestClient, headers: Dict[str, str], sid: int) -> None:
    for ep in ("uplink", "ack", "executing"):
        _step(client, headers, sid, ep)


def _comparable(snap: dict) -> dict:
    """Strip volatile fields so pre-restart and post-restart snapshots
    can be compared by structural equality.

    `last_transition_us` is monotonic-clock from *this* process; after a
    simulated restart the value is `_now_us()` at hydration time, which
    is strictly later. The behaviour (it advanced) is asserted
    separately — see `test_restart_advances_last_transition_us`.
    """
    out = dict(snap)
    out.pop("last_transition_us", None)
    if out.get("last_event") is not None:
        ev = dict(out["last_event"])
        ev.pop("timestamp_us", None)
        out["last_event"] = ev
    return out


# ===========================================================================
# Test #1 — Empty chain → empty cache (first-boot guarantee)
# ===========================================================================

class TestEmptyChainFirstBoot:
    def test_list_on_first_boot_returns_empty(self, client: TestClient) -> None:
        """No audit rows → hydration is a no-op → empty list, no error."""
        h = _login(client)
        r = client.get("/api/commands", headers=h)
        assert r.status_code == 200, r.text
        assert r.json() == {"commands": []}
        # Hydration sentinel should now be set (idempotent on subsequent
        # calls) — assert via the private flag for tests only.
        assert command_verifier._REBUILT_FROM_CHAIN[0] is True  # noqa: SLF001


# ===========================================================================
# Test #2 — Single command at Loaded → rebuild to Loaded
# ===========================================================================

class TestRebuildAtLoaded:
    def test_loaded_command_rebuilds_unchanged(self, client: TestClient) -> None:
        h = _login(client)
        pre = _load(client, h, kind="arm",
                    payload={"target": "ALPHA-1", "fudge_factor": 1.5})

        # Snapshot the live state, then simulate restart.
        r = client.get(f"/api/commands/{pre['seq_id']}", headers=h)
        pre_snap = r.json()
        assert pre_snap["stage"] == "Loaded"
        assert pre_snap["payload"] == {"target": "ALPHA-1", "fudge_factor": 1.5}

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001

        # First read after restart triggers lazy hydration.
        r = client.get(f"/api/commands/{pre['seq_id']}", headers=h)
        assert r.status_code == 200, r.text
        post_snap = r.json()
        assert _comparable(post_snap) == _comparable(pre_snap)


# ===========================================================================
# Test #3 — All forward stages survive restart
# ===========================================================================

class TestRebuildAtEveryForwardStage:
    @pytest.mark.parametrize("walk_endpoints,expected_stage", [
        ([],                                       "Loaded"),
        (["uplink"],                               "Uplinked"),
        (["uplink", "ack"],                        "AckedByFc"),
        (["uplink", "ack", "executing"],           "Executing"),
        (["uplink", "ack", "executing", "completed"], "Completed"),
    ])
    def test_each_forward_stage_survives(
        self, client: TestClient,
        walk_endpoints: List[str], expected_stage: str,
    ) -> None:
        h = _login(client)
        pre = _load(client, h, kind="burn", payload={"impulse_kg_s": 250})
        sid = pre["seq_id"]
        for ep in walk_endpoints:
            _step(client, h, sid, ep)

        r = client.get(f"/api/commands/{sid}", headers=h)
        pre_snap = r.json()
        assert pre_snap["stage"] == expected_stage

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        r = client.get(f"/api/commands/{sid}", headers=h)
        assert r.status_code == 200
        post_snap = r.json()
        assert post_snap["stage"] == expected_stage
        assert _comparable(post_snap) == _comparable(pre_snap)


# ===========================================================================
# Test #4 — All failure stages survive restart
# ===========================================================================

class TestRebuildAtEveryFailureStage:
    @pytest.mark.parametrize("walk_endpoints,failure_endpoint,expected_stage", [
        # Each failure can come from a different non-terminal stage.
        ([],                            "rejected", "Rejected"),
        (["uplink"],                    "nack",     "Nack"),
        (["uplink", "ack"],             "timeout",  "Timeout"),
        (["uplink", "ack", "executing"], "failed",   "Failed"),
    ])
    def test_each_failure_stage_survives(
        self, client: TestClient,
        walk_endpoints: List[str], failure_endpoint: str, expected_stage: str,
    ) -> None:
        h = _login(client)
        pre = _load(client, h, kind="arm")
        sid = pre["seq_id"]
        for ep in walk_endpoints:
            _step(client, h, sid, ep)
        if failure_endpoint == "timeout":
            r = client.post(f"/api/commands/{sid}/{failure_endpoint}",
                            json={"reason": "timeout"}, headers=h)
        else:
            r = client.post(f"/api/commands/{sid}/{failure_endpoint}",
                            json={"reason": "for the test"}, headers=h)
        assert r.status_code == 200, r.text
        pre_snap = r.json()
        assert pre_snap["stage"] == expected_stage
        assert pre_snap["is_terminal_failure"] is True

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        r = client.get(f"/api/commands/{sid}", headers=h)
        assert r.status_code == 200
        post_snap = r.json()
        assert post_snap["stage"] == expected_stage
        assert post_snap["is_terminal_failure"] is True
        assert _comparable(post_snap) == _comparable(pre_snap)


# ===========================================================================
# Test #5 — Multiple commands, mixed states, all rebuilt correctly
# ===========================================================================

class TestRebuildMultipleCommandsMixedStates:
    def test_three_commands_mixed_states_round_trip(
        self, client: TestClient,
    ) -> None:
        h = _login(client)
        # Command 1: Loaded → Uplinked (active)
        s1 = _load(client, h, kind="arm")["seq_id"]
        _step(client, h, s1, "uplink")

        # Command 2: full lifecycle to Completed (terminal-success)
        s2 = _load(client, h, kind="burn",
                   payload={"target": "BETA-2"})["seq_id"]
        _drive_to_completed(client, h, s2)

        # Command 3: Loaded → Failed (terminal-failure)
        s3 = _load(client, h, kind="set_param")["seq_id"]
        client.post(f"/api/commands/{s3}/rejected",
                    json={"reason": "range_safety_veto"}, headers=h)

        r = client.get("/api/commands", headers=h)
        pre_list = sorted(r.json()["commands"], key=lambda c: c["seq_id"])

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001

        r = client.get("/api/commands", headers=h)
        assert r.status_code == 200
        post_list = sorted(r.json()["commands"], key=lambda c: c["seq_id"])

        assert len(post_list) == len(pre_list) == 3
        for pre, post in zip(pre_list, post_list):
            assert _comparable(pre) == _comparable(post), (
                f"seq {pre['seq_id']} drift\npre:  {pre}\npost: {post}"
            )

        # Behaviour-level: stages preserved precisely.
        stages = {c["seq_id"]: c["stage"] for c in post_list}
        assert stages == {s1: "Uplinked", s2: "Completed", s3: "Rejected"}


# ===========================================================================
# Test #6 — Payload + timeouts restored from chain (full fidelity)
# ===========================================================================

class TestPayloadAndTimeoutsRestored:
    def test_custom_payload_survives(self, client: TestClient) -> None:
        h = _login(client)
        custom_payload = {
            "target": "OMEGA-9",
            "altitude_m": 12345.6,
            "fudge": [1, 2, 3],
            "nested": {"alpha": True, "beta": None, "gamma": "str"},
        }
        pre = _load(client, h, kind="launch", payload=custom_payload)
        sid = pre["seq_id"]
        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        r = client.get(f"/api/commands/{sid}", headers=h)
        assert r.json()["payload"] == custom_payload

    def test_custom_timeouts_survive(self, client: TestClient) -> None:
        h = _login(client)
        custom_timeouts = {
            "uplink_to_ack_ms":     250,    # tighter — slower FC trips timeout
            "ack_to_executing_ms":  2000,   # looser — FC scheduler slack
            "executing_to_done_ms": 120000, # very long — sustained burn
        }
        pre = _load(client, h, kind="pyro_test", timeouts_ms=custom_timeouts)
        sid = pre["seq_id"]
        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        r = client.get(f"/api/commands/{sid}", headers=h)
        assert r.json()["timeouts_ms"] == custom_timeouts


# ===========================================================================
# Test #7 — Rebuilt non-terminal accepts forward transition;
#           rebuilt terminal rejects further transition (409).
# ===========================================================================

class TestRebuiltCommandsBehaveCorrectly:
    def test_rebuilt_executing_accepts_completed(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load(client, h, kind="burn")["seq_id"]
        _drive_to_executing(client, h, sid)
        command_verifier._simulate_restart_for_tests()  # noqa: SLF001

        # Force hydration via a GET, then complete it.
        client.get("/api/commands", headers=h)
        r = client.post(f"/api/commands/{sid}/completed",
                        json={}, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["stage"] == "Completed"
        assert r.json()["is_terminal_success"] is True

    def test_rebuilt_completed_rejects_further(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load(client, h)["seq_id"]
        _drive_to_completed(client, h, sid)
        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        client.get("/api/commands", headers=h)  # hydrate
        # Any further transition must 409 (state machine refuses).
        r = client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        assert r.status_code == 409, r.text

    def test_rebuilt_failed_rejects_further(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        client.post(f"/api/commands/{sid}/rejected",
                    json={"reason": "test"}, headers=h)
        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        client.get("/api/commands", headers=h)
        r = client.post(f"/api/commands/{sid}/ack", json={}, headers=h)
        assert r.status_code == 409, r.text


# ===========================================================================
# Test #8 — Hydration is idempotent (calling twice is a no-op)
# ===========================================================================

class TestHydrationIdempotent:
    def test_double_hydration_does_not_duplicate(self, client: TestClient) -> None:
        h = _login(client)
        s1 = _load(client, h, kind="arm")["seq_id"]
        s2 = _load(client, h, kind="burn")["seq_id"]

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        # Call the helper directly twice — should not produce duplicates.
        command_verifier._ensure_records_hydrated()  # noqa: SLF001
        first = sorted(command_verifier._state.records.keys())  # noqa: SLF001
        command_verifier._ensure_records_hydrated()  # noqa: SLF001
        second = sorted(command_verifier._state.records.keys())  # noqa: SLF001
        assert first == second == [s1, s2]

    def test_seq_id_allocator_resumes_past_chain_max(
        self, client: TestClient,
    ) -> None:
        h = _login(client)
        # Load 3 commands → seq_ids 1, 2, 3.
        s1 = _load(client, h)["seq_id"]
        s2 = _load(client, h)["seq_id"]
        s3 = _load(client, h)["seq_id"]
        assert (s1, s2, s3) == (1, 2, 3)

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001

        # Next load post-restart MUST allocate 4, not 1 (which would
        # collide with the rebuilt record).
        s4 = _load(client, h)["seq_id"]
        assert s4 == 4


# ===========================================================================
# Test #9 — Corrupt chain raises ChainReplayError (Rule #13 fail-loud)
# ===========================================================================

class TestCorruptChainRaisesLoudly:
    def test_legacy_load_notes_uses_defaults_and_warns(
        self, client: TestClient, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Pre-cache-rebuild audit rows had `notes=None` for Loaded
        transitions. The new code must rebuild them with default
        timeouts + empty payload and emit a WARN so the operator
        can re-issue if the original timeouts mattered.
        """
        # Manually append an audit row that mimics the pre-rebuild
        # format (Loaded transition with notes=None).
        audit.append_internal(
            actor="legacy_actor",
            stageId="system",
            pageNumber="5.12",
            action="edit",
            summary="R5.12 cmd seq=99 kind=arm <absent> -> Loaded",
            notes=None,  # legacy: pre J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD
        )

        import logging
        with caplog.at_level(logging.WARNING, logger="m13_py.server.command_verifier"):
            command_verifier._ensure_records_hydrated()  # noqa: SLF001

        # Record was rebuilt with defaults.
        rec = command_verifier._state.records[99]  # noqa: SLF001
        assert rec.kind == "arm"
        assert rec.created_by == "legacy_actor"
        assert rec.payload == {}
        assert rec.timeouts.uplink_to_ack_ms == 500
        assert rec.timeouts.ack_to_executing_ms == 1000
        assert rec.timeouts.executing_to_done_ms == 30000
        # WARN message was logged (Rule #13 — degradation is visible).
        warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert any("WITHOUT load metadata" in r.getMessage() for r in warned), \
            "expected WARN about missing load metadata"

    def test_impossible_first_row_raises(self) -> None:
        """If the first chain row for a seq_id is not <absent>→Loaded,
        the rebuild surfaces it loudly (Rule #13)."""
        # Forge an audit row that claims a non-existent command jumped
        # straight to Uplinked — chain corruption / out-of-order replay.
        audit.append_internal(
            actor="bug",
            stageId="system",
            pageNumber="5.12",
            action="edit",
            summary="R5.12 cmd seq=42 kind=arm Loaded -> Uplinked",
            notes=None,
        )
        with pytest.raises(command_verifier.ChainReplayError) as exc:
            command_verifier._ensure_records_hydrated()  # noqa: SLF001
        msg = str(exc.value)
        assert "seq_id=42" in msg
        assert "chain corruption" in msg.lower() or "out-of-order" in msg.lower()


# ===========================================================================
# Test #10 — Restart advances `last_transition_us` (provenance trail)
# ===========================================================================

class TestRestartAdvancesLastTransitionUs:
    def test_last_transition_us_resumes_at_hydration_time(
        self, client: TestClient,
    ) -> None:
        """The hydration timestamp marks WHEN the record was rebuilt.
        Operator-facing tools (post-flight analysers) can distinguish
        original transitions from rebuilt ones by comparing
        `last_transition_us` against the process boot epoch.
        """
        h = _login(client)
        sid = _load(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        r = client.get(f"/api/commands/{sid}", headers=h)
        pre_ts_us = r.json()["last_transition_us"]

        command_verifier._simulate_restart_for_tests()  # noqa: SLF001
        # Force re-hydration.
        r = client.get(f"/api/commands/{sid}", headers=h)
        post_ts_us = r.json()["last_transition_us"]

        # Post-restart timestamp is monotonically later (same process,
        # `time.monotonic_ns()` does not reset between hydrations).
        assert post_ts_us > pre_ts_us


# ===========================================================================
# Test #11 — Smoke: documentation freshness — encoder is round-trippable.
# ===========================================================================

class TestEncoderRoundTrip:
    def test_encode_decode_identity(self) -> None:
        from m13_py.server.command_verifier import (
            CommandTimeoutsDTO,
            _decode_load_notes,
            _encode_load_notes,
        )
        payload = {"a": 1, "b": [True, False, None], "c": {"d": "e"}}
        timeouts = CommandTimeoutsDTO(
            uplink_to_ack_ms=750,
            ack_to_executing_ms=1500,
            executing_to_done_ms=45_000,
        )
        encoded = _encode_load_notes(payload, timeouts)
        # Canonical: deterministic serialisation.
        assert encoded == _encode_load_notes(payload, timeouts)
        # Round trip preserves both halves exactly.
        decoded_payload, decoded_timeouts = _decode_load_notes(encoded)
        assert decoded_payload == payload
        assert decoded_timeouts.uplink_to_ack_ms == 750
        assert decoded_timeouts.ack_to_executing_ms == 1500
        assert decoded_timeouts.executing_to_done_ms == 45_000

    def test_decode_handles_malformed_json(self) -> None:
        """Non-JSON or wrong-shape notes fall back to defaults rather
        than crashing the rebuild (Rule #13 fail-loud is satisfied by
        the surrounding WARN log; defaults keep the live cache usable).
        """
        from m13_py.server.command_verifier import _decode_load_notes
        # None / empty / non-JSON / wrong shape — all map to defaults.
        for bad in (None, "", "not json {", json.dumps([1, 2, 3]),
                    json.dumps({"unrelated": "shape"})):
            payload, timeouts = _decode_load_notes(bad)
            assert payload == {}
            assert timeouts.uplink_to_ack_ms == 500
            assert timeouts.ack_to_executing_ms == 1000
            assert timeouts.executing_to_done_ms == 30_000
