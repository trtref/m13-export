"""Bounded cooperative-cancellation registry for expensive simulation runs.

The HTTP client owns an operation id.  Aborting the transport sends that id to
the cancellation endpoint; the registry maps it to the native atomic token
sampled by the C++ loop.  A group id provides server-authoritative single-flight
semantics (the newest operation cancels the older member of the same group).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import re
import threading
import time
from typing import Callable, Optional, Protocol


_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class CancellationToken(Protocol):
    def request_cancel(self) -> None: ...

    @property
    def cancellation_requested(self) -> bool: ...


class InvalidRunOperationId(ValueError):
    """Raised when an operation/group id cannot be safely registered."""


class RunOperationConflict(RuntimeError):
    """Raised when a caller reuses an id that is still active."""


def validate_run_identifier(value: str, *, field: str) -> str:
    if not _IDENTIFIER_RE.fullmatch(value):
        raise InvalidRunOperationId(f"{field} must match {_IDENTIFIER_RE.pattern!r}")
    return value


@dataclass(frozen=True)
class RunCancellationStart:
    token: CancellationToken
    superseded_operation_id: Optional[str]


@dataclass
class _ActiveRun:
    token: CancellationToken
    group_id: Optional[str]


class RunCancellationRegistry:
    """Thread-safe, bounded registry with cancel-before-start protection."""

    def __init__(
        self,
        token_factory: Callable[[], CancellationToken],
        *,
        tombstone_ttl_s: float = 30.0,
        max_tombstones: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if tombstone_ttl_s <= 0.0:
            raise ValueError("tombstone_ttl_s must be positive")
        if max_tombstones <= 0:
            raise ValueError("max_tombstones must be positive")
        self._token_factory = token_factory
        self._tombstone_ttl_s = tombstone_ttl_s
        self._max_tombstones = max_tombstones
        self._clock = clock
        self._lock = threading.RLock()
        self._active: dict[str, _ActiveRun] = {}
        self._group_owner: dict[str, str] = {}
        self._cancel_before_start: OrderedDict[str, float] = OrderedDict()

    def _purge_tombstones(self, now: float) -> None:
        cutoff = now - self._tombstone_ttl_s
        while self._cancel_before_start:
            _operation_id, created = next(iter(self._cancel_before_start.items()))
            if created > cutoff:
                break
            self._cancel_before_start.popitem(last=False)

    def start(self, operation_id: str, *, group_id: Optional[str] = None) -> RunCancellationStart:
        operation_id = validate_run_identifier(operation_id, field="operation_id")
        if group_id is not None:
            group_id = validate_run_identifier(group_id, field="group_id")

        with self._lock:
            now = self._clock()
            self._purge_tombstones(now)
            if operation_id in self._active:
                raise RunOperationConflict(f"run operation {operation_id!r} is already active")

            token = self._token_factory()
            if operation_id in self._cancel_before_start:
                self._cancel_before_start.pop(operation_id, None)
                token.request_cancel()

            superseded: Optional[str] = None
            if group_id is not None:
                prior_id = self._group_owner.get(group_id)
                prior = self._active.get(prior_id) if prior_id else None
                if prior is not None:
                    prior.token.request_cancel()
                    superseded = prior_id
                self._group_owner[group_id] = operation_id

            self._active[operation_id] = _ActiveRun(token=token, group_id=group_id)
            return RunCancellationStart(token=token, superseded_operation_id=superseded)

    def cancel(self, operation_id: str) -> bool:
        operation_id = validate_run_identifier(operation_id, field="operation_id")
        with self._lock:
            now = self._clock()
            self._purge_tombstones(now)
            active = self._active.get(operation_id)
            if active is not None:
                active.token.request_cancel()
                return True

            # The abort request can beat the original POST through the proxy.
            self._cancel_before_start[operation_id] = now
            self._cancel_before_start.move_to_end(operation_id)
            while len(self._cancel_before_start) > self._max_tombstones:
                self._cancel_before_start.popitem(last=False)
            return False

    def finish(self, operation_id: str, token: CancellationToken) -> None:
        with self._lock:
            active = self._active.get(operation_id)
            if active is None or active.token is not token:
                return
            self._active.pop(operation_id, None)
            if (
                active.group_id is not None
                and self._group_owner.get(active.group_id) == operation_id
            ):
                self._group_owner.pop(active.group_id, None)

    def active_count(self) -> int:
        with self._lock:
            return len(self._active)
