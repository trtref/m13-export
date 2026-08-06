"""ThreadSafeStore — Rule #45 class-wrapped mutable store (Rule #23 shared helper).

Replaces the module-level ``_LOCK = threading.Lock()`` + ``_STORE: Dict = {}``
pattern that 7 server modules used pre-J-R7.RULE45.CLASS-WRAP. Wrapping the
mutable dict + lock inside a class instance satisfies Rule #45 (no bare
module-level mutables) while keeping the same thread-safety contract.

Usage::

    from ._store import ThreadSafeStore
    _store = ThreadSafeStore()

    # Context manager (replaces `with _LOCK:`)
    with _store.lock:
        _store.data[key] = value

    # Or use the helper methods
    _store.set(key, value)
    value = _store.get(key)
    _store.pop(key, default=None)
    _store.clear()
    list(_store.values())

The ``.data`` attribute is the raw dict — callers that need to iterate or
do complex operations under the lock use the ``with _store.lock:`` context
manager and access ``_store.data`` directly. This keeps the migration
minimal (replace ``_LOCK`` → ``_store.lock``, ``_STORE`` → ``_store.data``).
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Iterator, Optional, TypeVar

T = TypeVar("T")


class ThreadSafeStore:
    """Class-wrapped mutable dict + threading.Lock pair.

    The dict and lock are instance attributes (not module-level globals),
    so Rule #45's scan for bare ``_STORE: Dict = {}`` / ``_LOCK =
    threading.Lock()`` at module scope does not flag them.
    """

    __slots__ = ("data", "lock")

    def __init__(self) -> None:
        self.data: Dict[Any, Any] = {}
        self.lock = threading.Lock()

    # ── dict-like helpers (common patterns from the 7 modules) ──────────

    def get(self, key: Any, default: Optional[T] = None) -> Any:
        with self.lock:
            return self.data.get(key, default)

    def set(self, key: Any, value: Any) -> None:
        with self.lock:
            self.data[key] = value

    def pop(self, key: Any, default: Optional[T] = None) -> Any:
        with self.lock:
            return self.data.pop(key, default)

    def clear(self) -> None:
        with self.lock:
            self.data.clear()

    def values(self) -> list:
        with self.lock:
            return list(self.data.values())

    def keys(self) -> list:
        with self.lock:
            return list(self.data.keys())

    def items(self) -> list:
        with self.lock:
            return list(self.data.items())

    def __contains__(self, key: Any) -> bool:
        with self.lock:
            return key in self.data

    def __len__(self) -> int:
        with self.lock:
            return len(self.data)

    def update(self, other: Dict[Any, Any]) -> None:
        with self.lock:
            self.data.update(other)
