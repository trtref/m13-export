"""Shared durability primitives (Rule #66 Durable Evidence Discipline).

J-R7.RULE66.WIDER-SWEEP founding promotion (Rule #23 Reusability) — the
audit chain (Rule #66 founding instance, J-R7.RULE66.1) proved that
silent skipping of corrupt rows at startup is a certification killer:
the server boots with truncated evidence, the operator never sees the
warning, the original signed records are gone with no trace.

The audit-side fix lived inside ``audit.py::AuditChainCorruptError`` +
``_load_all_from_db`` (raise on corruption, never skip). The wider sweep
applies the exact same contract to every certification-record store
(missions, vehicles, and any future store that holds Ed25519-signed
artefacts) so the contract is enforced by construction, not by per-file
discipline.

This module exposes ONE primitive — the ``RecordCorruptError`` base
class. Each store subclasses it (``SimulationScenarioRecordCorruptError``,
``VehicleRecordCorruptError``, ...) so the caller can disambiguate at
the boundary, but the contract is uniform: a single corrupt row MUST
raise this exception (or a subclass) at load time. A failed DB read
MUST propagate the underlying ``sqlite3.Error`` without wrapping it in
a silent fallback — corruption at the I/O layer is the same severity
as corruption at the row layer.

The contract in 4 rules:

  1. **Per-row corruption** → raise ``<Store>RecordCorruptError`` with
     the row id + the underlying exception type/message. Never log +
     continue.

  2. **DB-wide failure** (file unreadable, locked, schema mismatch) →
     let the ``sqlite3.Error`` propagate. The caller's ``_ensure_db()``
     is the first non-test code path that touches the DB; a failure
     there must surface as a 500 from the very first request, not a
     silent empty store.

  3. **First-boot** (no DB file yet) → return ``{}``. This is a
     deployment baseline, not corruption. Mirrors ``audit.py``'s
     ``if not _DB_PATH.exists(): return []`` early-out.

  4. **Test parity** — every store provides ``_simulate_restart_for_tests()``
     so the test suite can prove "the cache + counter survive a real
     restart sequence". Mirrors ``audit.py::_simulate_restart_for_tests``.

@req Rule #66 (Durable Evidence Discipline) + Rule #13 (Fail-Loud) +
     Rule #23 (Reusability) + Rule #20 (Determinism — counter resume
     across restart) + Rule #11 (Session closure parity — every wider-
     sweep instance updates this docstring with its closure session id).
"""
from __future__ import annotations


class RecordCorruptError(RuntimeError):
    """Raised when an on-disk certification record fails integrity
    replay at startup. Loud by design (Rule #13) — a silent partial
    load would let the server boot with truncated certification
    evidence (the exact failure mode Rule #66 prevents).

    Each durable store subclasses this with a store-specific name
    (``SimulationScenarioRecordCorruptError``, ``VehicleRecordCorruptError``)
    so callers can disambiguate, but the contract is uniform: catch
    this base class (or a subclass) to trap any certification
    record corruption at the boundary.

    Convention: the exception message should always include the
    primary key of the offending row + the underlying exception
    type + a short reason, so an operator reading the server log
    knows exactly which record to investigate.
    """


__all__ = ["RecordCorruptError"]
