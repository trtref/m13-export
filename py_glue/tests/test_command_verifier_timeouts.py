#!/usr/bin/env python3
"""Automatic command-timeout enforcement across runtime and restart.

These are integration tests: the Python server invokes the native C++
``CommandVerifier.is_timeout_due`` predicate and persists the resulting
terminal transition through the real audit chain.

@req SR-CMD-002 @req SR-CMD-003 @req SR-CMD-004
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")

try:
    import jihad_py  # noqa: F401
    _HAVE_NATIVE = hasattr(jihad_py, "command")
except ImportError:
    _HAVE_NATIVE = False

if not _HAVE_NATIVE:
    pytest.skip(
        "jihad_py.command bindings unavailable — rebuild py_glue/jihad_py",
        allow_module_level=True,
    )

from fastapi import HTTPException  # noqa: E402

from m13_py.server import audit, command_verifier, create_app  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.monotonic_us = 10_000_000
        self.utc = datetime(2026, 7, 31, 12, 0, tzinfo=timezone.utc)

    def now_us(self) -> int:
        return self.monotonic_us

    def now_utc(self) -> datetime:
        return self.utc

    def advance_ms(self, value: int) -> None:
        self.monotonic_us += value * 1_000
        self.utc += timedelta(milliseconds=value)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    command_verifier._reset_for_tests()  # noqa: SLF001
    audit._reset_for_tests()  # noqa: SLF001
    clock = _Clock()
    monkeypatch.setattr(command_verifier, "_now_us", clock.now_us)
    monkeypatch.setattr(command_verifier, "_now_utc", clock.now_utc)
    yield clock
    command_verifier._reset_for_tests()  # noqa: SLF001
    audit._reset_for_tests()  # noqa: SLF001


def _load_and_uplink(clock: _Clock, timeout_ms: int = 10) -> int:
    loaded = command_verifier.load_command(
        command_verifier.CommandLoadRequest(
            kind="arm",
            timeouts_ms=command_verifier.CommandTimeoutsDTO(
                uplink_to_ack_ms=timeout_ms,
                ack_to_executing_ms=timeout_ms,
                executing_to_done_ms=timeout_ms,
            ),
        ),
        actor="fd",
    )
    command_verifier.mark_uplink(
        loaded.seq_id,
        command_verifier.CommandTransitionRequest(
            timestamp_us=clock.monotonic_us,
        ),
        actor="fd",
    )
    return loaded.seq_id


def _stage(seq_id: int) -> str:
    with command_verifier._state.lock:  # noqa: SLF001
        rec = command_verifier._state.records[seq_id]  # noqa: SLF001
        return command_verifier._stage_name(rec.verifier.stage())  # noqa: SLF001


def test_native_strict_boundary_is_enforced_automatically(_clean_state: _Clock) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=10)

    clock.advance_ms(10)
    assert command_verifier._sweep_due_timeouts(  # noqa: SLF001
        now_us=clock.monotonic_us,
        now_utc=clock.utc,
    ) == []
    assert _stage(seq_id) == "Uplinked"

    # C++ uses elapsed_ms > timeout_ms, so 11 ms is the first due instant.
    clock.advance_ms(1)
    expired = command_verifier._sweep_due_timeouts(  # noqa: SLF001
        now_us=clock.monotonic_us,
        now_utc=clock.utc,
    )
    assert [item.seq_id for item in expired] == [seq_id]
    assert expired[0].stage == "Timeout"
    assert expired[0].last_event is not None
    assert expired[0].last_event.reason == "timeout"

    row = audit._ENTRIES[-1]  # noqa: SLF001
    assert row.actor == "system:command-timeout-watchdog"
    assert "automatic timeout" in row.summary
    assert row.action == "reject"


@pytest.mark.parametrize(
    ("advance", "expected_stage", "budget_ms"),
    [
        ((), "Uplinked", 7),
        (("ack",), "AckedByFc", 13),
        (("ack", "executing"), "Executing", 19),
    ],
)
def test_each_timed_stage_uses_its_own_budget(
    _clean_state: _Clock,
    advance: tuple[str, ...],
    expected_stage: str,
    budget_ms: int,
) -> None:
    clock = _clean_state
    loaded = command_verifier.load_command(
        command_verifier.CommandLoadRequest(
            kind="arm",
            timeouts_ms=command_verifier.CommandTimeoutsDTO(
                uplink_to_ack_ms=7,
                ack_to_executing_ms=13,
                executing_to_done_ms=19,
            ),
        ),
        actor="fd",
    )
    seq_id = loaded.seq_id
    command_verifier.mark_uplink(
        seq_id,
        command_verifier.CommandTransitionRequest(
            timestamp_us=clock.monotonic_us,
        ),
        actor="fd",
    )
    for endpoint in advance:
        clock.advance_ms(1)
        if endpoint == "ack":
            command_verifier.mark_ack(
                seq_id,
                command_verifier.CommandTransitionRequest(
                    timestamp_us=clock.monotonic_us,
                ),
                actor="fd",
            )
        else:
            command_verifier.mark_executing(
                seq_id,
                command_verifier.CommandTransitionRequest(
                    timestamp_us=clock.monotonic_us,
                ),
                actor="fd",
            )
    assert _stage(seq_id) == expected_stage

    clock.advance_ms(budget_ms)
    assert command_verifier._sweep_due_timeouts(  # noqa: SLF001
        now_us=clock.monotonic_us,
        now_utc=clock.utc,
    ) == []
    assert _stage(seq_id) == expected_stage

    clock.advance_ms(1)
    command_verifier._sweep_due_timeouts(  # noqa: SLF001
        now_us=clock.monotonic_us,
        now_utc=clock.utc,
    )
    assert _stage(seq_id) == "Timeout"


def test_periodic_watchdog_expires_without_any_read(
    _clean_state: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=5)
    monkeypatch.setattr(command_verifier, "_TIMEOUT_WATCHDOG_INTERVAL_S", 0.001)

    async def scenario() -> None:
        await command_verifier._start_timeout_watchdog()  # noqa: SLF001
        try:
            clock.advance_ms(6)
            for _ in range(100):
                if _stage(seq_id) == "Timeout":
                    return
                await asyncio.sleep(0.002)
            pytest.fail("periodic watchdog did not expire the command")
        finally:
            await command_verifier._stop_timeout_watchdog()  # noqa: SLF001

    asyncio.run(scenario())
    assert _stage(seq_id) == "Timeout"


def test_production_router_wires_watchdog_lifecycle() -> None:
    app = create_app()
    assert command_verifier._start_timeout_watchdog in app.router.on_startup  # noqa: SLF001
    assert command_verifier._stop_timeout_watchdog in app.router.on_shutdown  # noqa: SLF001


def test_read_path_is_a_timeout_recovery_backstop(_clean_state: _Clock) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=5)
    clock.advance_ms(6)

    response = command_verifier.list_commands(_="viewer")
    assert response.commands[0].seq_id == seq_id
    assert response.commands[0].stage == "Timeout"


def test_watchdog_failure_is_exposed_as_service_unavailable() -> None:
    async def scenario() -> None:
        async def fail() -> None:
            raise RuntimeError("simulated watchdog crash")

        task = asyncio.create_task(fail())
        await asyncio.sleep(0)
        command_verifier._watchdog_done(task)  # noqa: SLF001

    asyncio.run(scenario())
    with pytest.raises(HTTPException) as exc:
        command_verifier._raise_if_watchdog_failed()  # noqa: SLF001
    assert exc.value.status_code == 503
    assert "simulated watchdog crash" in str(exc.value.detail)


def test_restart_does_not_grant_a_fresh_timeout_window(_clean_state: _Clock) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=100)
    persisted_deadline = command_verifier._state.records[seq_id].deadline_utc  # noqa: SLF001
    assert persisted_deadline is not None

    command_verifier._simulate_restart_for_tests()  # noqa: SLF001
    # Simulate both process restart and machine reboot: monotonic epoch resets,
    # while durable UTC moves beyond the original deadline.
    clock.monotonic_us = 5_000
    clock.utc += timedelta(milliseconds=102)
    command_verifier._ensure_records_hydrated()  # noqa: SLF001

    rec = command_verifier._state.records[seq_id]  # noqa: SLF001
    assert rec.deadline_utc == persisted_deadline
    assert rec.deadline_monotonic_us is not None
    assert rec.deadline_monotonic_us <= clock.monotonic_us

    command_verifier._sweep_due_timeouts(  # noqa: SLF001
        now_us=clock.monotonic_us,
        now_utc=clock.utc,
    )
    assert _stage(seq_id) == "Timeout"


def test_audit_failure_cannot_publish_a_transition(
    _clean_state: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock)
    before_rows = len(audit._ENTRIES)  # noqa: SLF001

    def fail_audit(**_kwargs: object) -> object:
        raise OSError("simulated durable-store failure")

    monkeypatch.setattr(audit, "append_internal", fail_audit)
    clock.advance_ms(1)
    with pytest.raises(OSError, match="durable-store failure"):
        command_verifier.mark_ack(
            seq_id,
            command_verifier.CommandTransitionRequest(
                timestamp_us=clock.monotonic_us,
            ),
            actor="fd",
        )

    assert _stage(seq_id) == "Uplinked"
    assert len(audit._ENTRIES) == before_rows  # noqa: SLF001


def test_late_ack_cannot_beat_timeout_between_watchdog_ticks(
    _clean_state: _Clock,
) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=5)
    clock.advance_ms(6)

    with pytest.raises(HTTPException) as exc:
        command_verifier.mark_ack(
            seq_id,
            command_verifier.CommandTransitionRequest(
                timestamp_us=clock.monotonic_us,
            ),
            actor="fd",
        )

    assert exc.value.status_code == 409
    assert _stage(seq_id) == "Timeout"
    assert audit._ENTRIES[-1].actor == "system:command-timeout-watchdog"  # noqa: SLF001


def test_ack_timeout_race_commits_exactly_one_transition(_clean_state: _Clock) -> None:
    clock = _clean_state
    seq_id = _load_and_uplink(clock, timeout_ms=5)
    clock.advance_ms(6)
    before_rows = len(audit._ENTRIES)  # noqa: SLF001
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def acknowledge() -> None:
        barrier.wait()
        try:
            command_verifier.mark_ack(
                seq_id,
                command_verifier.CommandTransitionRequest(
                    timestamp_us=clock.monotonic_us,
                ),
                actor="fd",
            )
        except HTTPException as err:
            errors.append(err)

    def expire() -> None:
        barrier.wait()
        command_verifier._sweep_due_timeouts(  # noqa: SLF001
            now_us=clock.monotonic_us,
            now_utc=clock.utc,
        )

    threads = [threading.Thread(target=acknowledge), threading.Thread(target=expire)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()

    assert _stage(seq_id) == "Timeout"
    assert len(audit._ENTRIES) == before_rows + 1  # noqa: SLF001
    assert len(errors) <= 1
