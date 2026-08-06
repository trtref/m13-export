"""Cooperative run-cancellation registry contract tests."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from m13_py.server.run_cancellation import (
    InvalidRunOperationId,
    RunCancellationRegistry,
    RunOperationConflict,
)


@dataclass
class _Token:
    cancellation_requested: bool = False

    def request_cancel(self) -> None:
        self.cancellation_requested = True


def _registry(**kwargs: object) -> RunCancellationRegistry:
    return RunCancellationRegistry(_Token, **kwargs)


def test_cancel_active_operation_reaches_its_native_token() -> None:
    registry = _registry()
    started = registry.start("run-1", group_id="live-lab")

    assert registry.cancel("run-1") is True
    assert started.token.cancellation_requested is True
    assert registry.active_count() == 1

    registry.finish("run-1", started.token)
    assert registry.active_count() == 0


def test_cancel_before_start_is_not_lost() -> None:
    registry = _registry()

    assert registry.cancel("run-early") is False
    started = registry.start("run-early")

    assert started.token.cancellation_requested is True


def test_new_group_member_supersedes_prior_active_run() -> None:
    registry = _registry()
    first = registry.start("run-old", group_id="live-lab")
    second = registry.start("run-new", group_id="live-lab")

    assert second.superseded_operation_id == "run-old"
    assert first.token.cancellation_requested is True
    assert second.token.cancellation_requested is False

    # Finishing the superseded operation must not clear the new group owner.
    registry.finish("run-old", first.token)
    third = registry.start("run-newest", group_id="live-lab")
    assert third.superseded_operation_id == "run-new"
    assert second.token.cancellation_requested is True


def test_duplicate_active_operation_id_fails_loudly() -> None:
    registry = _registry()
    registry.start("run-1")

    with pytest.raises(RunOperationConflict, match="already active"):
        registry.start("run-1")


@pytest.mark.parametrize(
    "operation_id",
    ["", " contains-space", "slash/not-allowed", "x" * 129],
)
def test_invalid_operation_ids_are_rejected(operation_id: str) -> None:
    registry = _registry()

    with pytest.raises(InvalidRunOperationId):
        registry.start(operation_id)


def test_cancel_before_start_tombstones_are_bounded_and_expire() -> None:
    now = [10.0]
    registry = _registry(clock=lambda: now[0], tombstone_ttl_s=2.0, max_tombstones=2)

    registry.cancel("old-1")
    registry.cancel("old-2")
    registry.cancel("old-3")
    assert registry.start("old-1").token.cancellation_requested is False
    assert registry.start("old-2").token.cancellation_requested is True

    registry.cancel("expires")
    now[0] = 12.1
    assert registry.start("expires").token.cancellation_requested is False
