"""Root-level pytest configuration.

Ensures ``m13_py`` is importable as a top-level package from every test
collection context. ``py_glue/`` is not a Python package (no
``__init__.py``) but it contains ``m13_py/`` which *is* one. Without
this hook, only tests that perform their own ``sys.path`` manipulation
(e.g. ``py_glue/tests/property/conftest.py`` or in-file inserts) can
import ``m13_py`` — full-suite collection fails alphabetically before
those hooks fire.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Iterator

import pytest

# Tests must opt in explicitly to the only mode that provides a predictable
# local fixture account.  Runtime defaults remain fail-closed production.
os.environ.setdefault("JIHAD_AUTH_MODE", "test")
os.environ.setdefault(
    "JIHAD_AUTH_SECRET",
    "test-only-auth-secret-that-is-longer-than-32-bytes",
)
os.environ.setdefault("JIHAD_AUTH_TTL", "3600")
os.environ.setdefault("JIHAD_AUTH_PBKDF2_ITERATIONS", "1000")
_REPO_ROOT = Path(__file__).resolve().parent
_PY_GLUE = _REPO_ROOT / "py_glue"

if str(_PY_GLUE) not in sys.path:
    sys.path.insert(0, str(_PY_GLUE))


@pytest.fixture(autouse=True)
def _isolate_server_durability_and_signing(tmp_path: Path) -> Iterator[None]:
    """Keep pytest away from development SQLite stores and signing state.

    Several server tests call ``*_reset_for_tests()``.  Those helpers are
    intentionally destructive (they clear the configured durable table), so
    relying on every individual test module to remember a ``_DB_PATH``
    monkeypatch is unsafe: one omitted patch can erase signed development
    evidence.  The root fixture establishes a per-test persistence boundary
    before module-local fixtures run.  Tests that exercise durability may
    still replace these paths with their own fixtures.

    Many tests set ``JIHAD_AUDIT_SIGNING_KEY`` using ``setdefault`` at
    module import. In a full-suite run, a later module can leave the
    key in an invalid shape, which makes follow-on tests see unsigned
    audit rows unexpectedly.

    A dedicated autouse fixture pins a valid deterministic 32-byte seed
    before every test and, when the audit module is already imported,
    forces a reload so the in-memory key cache follows the env.
    """
    # This guard MUST NOT borrow pytest's public ``monkeypatch`` fixture.
    # Individual tests are allowed to call ``monkeypatch.undo()`` (the burn
    # mock-vs-real parity test does); sharing that object used to restore every
    # durable path to the repository DB midway through the test.  An owned
    # patcher has an independent undo stack and remains active until this
    # outermost fixture tears down.
    guard = pytest.MonkeyPatch()
    try:
        guard.setenv(
            "JIHAD_AUDIT_SIGNING_KEY",
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        )

        # Import every durable service eagerly, then patch unconditionally.
        # Looking only in ``sys.modules`` left a late-imported service pointing
        # at its hard-coded development database.  These imports are safe: all
        # six cached stores hydrate lazily on first operation, after the path
        # patch. The reference-evidence store has no cache and resolves its
        # environment path on each connection, so isolate it explicitly too.
        guard.setenv("JIHAD_GNC_DB_PATH", str(tmp_path / "gnc.db"))
        guard.setenv(
            "JIHAD_NOMINAL_REFERENCE_DB_PATH",
            str(tmp_path / "nominal_references.db"),
        )
        from m13_py.server import audit, auth, burn, gnc, missions, scenarios, vehicles

        auth._reset_for_tests()  # noqa: SLF001

        durable_modules: tuple[
            tuple[ModuleType, str, str, str], ...
        ] = (
            (audit, "_DB_PATH", "_DB_INITIALIZED", "audit_chain.db"),
            (missions, "_DB_PATH", "_DB_INITIALIZED", "missions.db"),
            (vehicles, "_DB_PATH", "_DB_INITIALIZED", "vehicles.db"),
            (gnc, "_DB_PATH", "_DB_INITIALIZED", "gnc.db"),
            (scenarios, "_DB_PATH", "_DB_INITIALIZED", "scenarios.db"),
            # Burn intentionally uses a different path + sentinel name.
            (burn, "_BURN_DB_PATH", "_BURN_DB_INITIALIZED", "burns.db"),
        )
        for module, path_attr, initialized_attr, filename in durable_modules:
            guard.setattr(module, path_attr, tmp_path / filename)
            guard.setattr(module, initialized_attr, False)

        audit._load_signing_key(force=True)  # noqa: SLF001
        yield
    finally:
        guard.undo()
