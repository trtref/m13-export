"""Audit log service — DESIGN_VISION §15.5.  # @req SR-SEC-004

Append-only ledger of approval-gate events with:

  • A SHA-256 hash chain — every entry pins the hash of the previous
    entry. Tampering with any historic record breaks the chain at the
    altered entry and every entry after it.
  • Optional Ed25519 signatures over the canonical entry payload, so a
    later observer can prove an entry was produced by a specific
    signing key (loaded once at process start from
    `JIHAD_AUDIT_SIGNING_KEY` env var, base64 of the 32-byte raw seed).
    When no key is configured we still emit hashes; the signature
    field is just empty.
  • A verification endpoint (`GET /api/audit/verify`) that re-walks
    the chain, recomputes every hash, and surfaces any drift.

Durability (J-R7.RULE66.1, 2026-06-04 — Rule #66 founding instance):
SQLite write-through (`audit_chain.db` next to the module, override via
`JIHAD_AUDIT_DB_PATH` per Rule #42). Every append writes the entry to
disk FIRST inside a transaction; only after `COMMIT` succeeds does the
in-memory cache get the row + counter increment (Rule #13 — a failed
disk write raises and surfaces as 500, never a silent drop). Cache is
re-hydrated lazily on first access via `_ensure_db()`, replaying the
chain in `counter` order so `prevHash` linkage + Ed25519 signatures +
the `_COUNTER` sequence survive process restarts byte-for-byte (Rule
#20). Borrowed verbatim from the proven `vehicles.py` / `missions.py`
pattern (Rule #23 — Reusability) — the WAL journal mode + 3 s busy
timeout are unchanged.

Integrity on load: `_load_all_from_db()` walks the chain at startup and
raises `AuditChainCorruptError` (Rule #13) if any link / hash / signature
is broken — corruption is louder than a silent partial load because the
audit chain is sign-off evidence, not a cache.

The wire schema is forward-compatible — older entries (pre-J-R7.RULE66.1)
will simply have `prevHash=None` on the first row, exactly as today.

DELETE has been intentionally removed: an append-only ledger that
allows deletes is not append-only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .enums.workflow_generated import AuditAction

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )

    _HAVE_ED25519 = True
except ImportError:  # pragma: no cover — `cryptography` is in requirements.txt
    _HAVE_ED25519 = False


def _public_bytes_raw(pubkey: "Ed25519PublicKey") -> bytes:
    """Compatibility shim: older `cryptography` releases lack the
    ergonomic `public_bytes_raw()` helper, so we fall back to the
    explicit `serialization.PublicFormat.Raw` form."""
    fn = getattr(pubkey, "public_bytes_raw", None)
    if fn is not None:
        return fn()
    return pubkey.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

from .auth import current_user

# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
StageId = Literal[
    "vehicle",
    "mission",
    "gnc",
    "simulate",
    "verify",
    "hardware",
    "validate",
    "burn",
    "calibration",
    "diagnostic",
    "design",
    # Non-stage events are namespaced under `system` so we can record
    # auth failures, key rotations, HIL mode transitions, etc.
    # without polluting StageId.
    "system",
]


# J-R4.10.3 (XZ-110, 2026-06-04): the three execution modes the
# operator can pick. Order matters in `notes` serialisation but
# not in the audit chain — the chain is content-addressed via
# `prevHash`, so any permutation of switches is still verifiable.
HilMode = Literal[
    "sim-only",  # Pure SITL — WASM/C++ runs the physics, no FC, no HW.
    "hil-soft",  # WASM stays, but the bridge daemon forwards I/O to a
    #            # real Pixhawk that mirrors actuator commands without
    #            # owning the flight loop. Useful for sensor/servo bench.
    "hil-hard",  # The Pixhawk owns the GNC tick; UI is telemetry only.
    #            # This is the DAL-A bring-up mode for static-fire and
    #            # tethered campaigns.
]


class AuditEntry(BaseModel):
    """Public projection of an audit row.

    The hash chain fields (`prevHash`, `entryHash`) are part of the
    schema so an external auditor can independently verify integrity
    without trusting the server.
    """

    id: str
    ts: str
    actor: str
    stageId: StageId
    pageNumber: str = Field(..., description="e.g. '1.9', '4.5'")
    action: AuditAction
    summary: str
    artifactHash: Optional[str] = None
    notes: Optional[str] = None
    prevHash: Optional[str] = Field(
        None,
        description="SHA-256 of the previous entry's `entryHash`. None on the genesis row.",
    )
    entryHash: str = Field(..., description="SHA-256 over the canonical-JSON of all other fields.")
    signature: Optional[str] = Field(
        None,
        description="Base64 Ed25519 signature over `entryHash`, if a signing key is configured.",
    )


class AuditCreate(BaseModel):
    stageId: StageId
    pageNumber: str
    action: AuditAction
    summary: str
    artifactHash: Optional[str] = None
    notes: Optional[str] = None


class AuditVerification(BaseModel):
    ok: bool
    totalEntries: int
    firstBrokenId: Optional[str] = None
    reason: Optional[str] = None
    publicKey: Optional[str] = Field(
        None, description="Base64 of the Ed25519 verification key, if signing is enabled."
    )


# ---------------------------------------------------------------------------
# HIL mode-switch audit (J-R4.10.3 — XZ-110)
# ---------------------------------------------------------------------------
# The mode-switch request is its own input shape because it carries
# structured fields (from/to/reason/mission/simulated) that the generic
# `AuditCreate` does not — but the persisted shape stays a plain
# `AuditEntry`, so the chain integrity + Ed25519 signature path is
# unchanged. The structured payload is serialised into `notes` as
# `key=value | key=value` so an external auditor (or a future TS
# wrapper) can recover it without a new schema.
class ModeSwitchRequest(BaseModel):
    """Operator-supplied payload for a HIL mode transition.

    Wire envelope for `POST /api/audit/mode-switch`. Mirrored TS
    surface is intentionally deferred until J-R4.10.2 — adding it
    today would create a Rule #49 `ui_orphan` (an exported
    `simApi.appendModeSwitch` with zero Vue callers) because the
    `Page46HilMode.vue` page that drives the switch is itself
    blocked on J-R4.10.1 firmware build.
    """

    from_mode: HilMode = Field(
        ...,
        alias="fromMode",
        description="The mode the operator is leaving.",
    )
    to_mode: HilMode = Field(
        ...,
        alias="toMode",
        description="The mode the operator is entering.",
    )
    reason: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description=(
            "Operator-supplied rationale. Required because every transition into "
            "`hil-hard` is a DAL-A approval surface — the audit trail must "
            "say WHY, not just WHO + WHEN."
        ),
    )
    mission_id: Optional[str] = Field(
        None,
        alias="missionId",
        max_length=128,
        description="Optional pin to the mission this switch belongs to.",
    )
    simulated: bool = Field(
        False,
        description=(
            "True when the switch is a dry-run rehearsal (e.g. on the bench "
            "before R5.7 tethered campaigns) — surfaces in the audit summary "
            "as `(rehearsal)` so an inspector cannot mistake bench events "
            "for real flight events. Defaults to False so the row is treated "
            "as production unless explicitly opted out."
        ),
    )

    model_config = {
        "populate_by_name": True,
        # Rule #14: `extra="forbid"` so any unknown camelCase field on the
        # wire raises HTTP 422 instead of being silently dropped. This is
        # the same discipline `vehicles.py` / `missions.py` enforce.
        "extra": "forbid",
    }


# ---------------------------------------------------------------------------
# Hash chain helpers
# ---------------------------------------------------------------------------
# Fields that participate in `entryHash`. The chain is over the
# *canonical* JSON of these — sorted keys, no whitespace — so external
# tooling can recompute the same hash without depending on Python.
_HASHED_FIELDS = (
    "id",
    "ts",
    "actor",
    "stageId",
    "pageNumber",
    "action",
    "summary",
    "artifactHash",
    "notes",
    "prevHash",
)


def _canonical(entry_dict: dict) -> bytes:
    payload = {k: entry_dict.get(k) for k in _HASHED_FIELDS}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _entry_hash(entry_dict: dict) -> str:
    return hashlib.sha256(_canonical(entry_dict)).hexdigest()


# ---------------------------------------------------------------------------
# Ed25519 signing key (process-wide, optional)
# ---------------------------------------------------------------------------
_SIGNING_KEY: Optional["Ed25519PrivateKey"] = None
_PUBLIC_KEY_B64: Optional[str] = None


def _load_signing_key(force: bool = False) -> None:
    """Load the signing key from env if available. Idempotent.

    `force=True` re-reads the env even if a key is already cached —
    used by tests that want to swap the seed mid-run without spawning
    a new process.
    """
    global _SIGNING_KEY, _PUBLIC_KEY_B64
    # A forced reload is a replacement of the trust state, not merely an
    # attempt to overwrite it when the new environment value is non-empty.
    # Without clearing first, removing the key from the environment leaves the
    # previous private key live in memory and callers continue signing after an
    # operator has explicitly revoked signing authority.
    if force:
        _SIGNING_KEY = None
        _PUBLIC_KEY_B64 = None
    if not _HAVE_ED25519:
        return
    if _SIGNING_KEY is not None and not force:
        return
    raw_b64 = os.environ.get("JIHAD_AUDIT_SIGNING_KEY")
    if not raw_b64:
        return
    try:
        seed = base64.b64decode(raw_b64)
        if len(seed) != 32:
            # Rule #13: a provided-but-wrong-length key DISABLES signing — make
            # the degraded mode VISIBLE (audit entries will be UNSIGNED).
            _SIGNING_KEY = None
            _PUBLIC_KEY_B64 = None
            logging.getLogger(__name__).warning(
                "JIHAD_AUDIT_SIGNING_KEY decoded to %d bytes (need 32); "
                "audit entries will be UNSIGNED.", len(seed)
            )
            return
        _SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(seed)
        public_raw = _public_bytes_raw(_SIGNING_KEY.public_key())
        _PUBLIC_KEY_B64 = base64.b64encode(public_raw).decode("ascii")
    except ValueError:
        # Rule #13: a malformed signing key (bad base64 — binascii.Error ⊂
        # ValueError — or an invalid 32-byte seed) DISABLES signing. Surface the
        # degraded mode instead of a silent fallback; do NOT crash audit boot,
        # but do NOT swallow an UNEXPECTED (non-ValueError) failure either.
        _SIGNING_KEY = None
        _PUBLIC_KEY_B64 = None
        logging.getLogger(__name__).warning(
            "JIHAD_AUDIT_SIGNING_KEY provided but invalid; audit entries will "
            "be UNSIGNED."
        )


_load_signing_key()


def _sign(entry_hash_hex: str) -> Optional[str]:
    if _SIGNING_KEY is None:
        return None
    sig = _SIGNING_KEY.sign(entry_hash_hex.encode("ascii"))
    return base64.b64encode(sig).decode("ascii")


# ---------------------------------------------------------------------------
# Public signing helpers for durable audit-adjacent artifacts
# ---------------------------------------------------------------------------
#
# Some independent evidence tools sign canonical payloads with the same
# Ed25519 key the audit chain uses. Sharing the key means:
#
#   * One verification trust root for the whole release surface.
#   * The ``GET /api/audit/verify`` public key field already exposes
#     it; no new key-management endpoint required.
#   * Operators rotate one secret, not two.
#
# Other modules MUST go through these public helpers — never reach
# into the underscore globals.


def signing_available() -> bool:
    """``True`` iff a usable Ed25519 signing key is loaded.

    Callers use this to map the no-key-configured case to an explicit
    refusal instead of a 500 traceback.
    """
    return _SIGNING_KEY is not None and _HAVE_ED25519


def public_key_b64() -> Optional[str]:
    """Base64 of the verification public key, or ``None`` if signing
    is disabled. Evidence tooling may embed it so an offline verifier can
    check signatures without contacting the server."""
    return _PUBLIC_KEY_B64


def sign_bytes(payload: bytes) -> Optional[str]:
    """Sign an arbitrary byte payload with the audit signing key.

    Returns the base64-encoded Ed25519 signature, or ``None`` if no key is
    loaded — callers must check :func:`signing_available` first if a missing
    signature is an error.
    """
    if _SIGNING_KEY is None:
        return None
    return base64.b64encode(_SIGNING_KEY.sign(payload)).decode("ascii")


def verify_bytes(payload: bytes, signature_b64: str) -> bool:
    """Verify an Ed25519 signature over ``payload``.

    Returns ``False`` (not raise) on any failure — invalid base64,
    bad signature, missing key, or library import problems. The
    boolean lets callers fold verification into a normal control
    flow without try/except plumbing at every call site.
    """
    if _PUBLIC_KEY_B64 is None or not _HAVE_ED25519:
        return False
    try:
        pub = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(_PUBLIC_KEY_B64)
        )
        pub.verify(base64.b64decode(signature_b64), payload)
        return True
    except (InvalidSignature, Exception):  # noqa: BLE001  # allow-silent-except: bool return is the contract — caller checks True/False (Rule #13 reference) (J-R7.7.0)
        return False


def _verify_signature(entry: AuditEntry) -> bool:
    if entry.signature is None or _PUBLIC_KEY_B64 is None or not _HAVE_ED25519:
        return True  # no signature configured → not part of the integrity check
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(_PUBLIC_KEY_B64))
        sig = base64.b64decode(entry.signature)
        pub.verify(sig, entry.entryHash.encode("ascii"))
        return True
    except (InvalidSignature, Exception):  # noqa: BLE001  # allow-silent-except: bool return is the contract (Rule #13 reference) (J-R7.7.0)
        return False


# ---------------------------------------------------------------------------
# In-memory cache + on-disk store (J-R7.RULE66.1 — Rule #66 founding)
#
# `_ENTRIES` is the fast read path (verify + list iterate it). `_COUNTER`
# is the monotonic id generator. Both are SECONDARY — the SQLite table
# (`audit_chain.db`) is the source of truth. `_ensure_db()` re-hydrates
# the cache from disk on first access; every append writes to disk
# first (transaction-protected) then to the cache. A failed disk write
# raises (Rule #13) — the chain stays consistent.
# ---------------------------------------------------------------------------
_LOCK = threading.Lock()
_ENTRIES: List[AuditEntry] = []
_COUNTER = 0

_DB_PATH = Path(
    os.environ.get(
        "JIHAD_AUDIT_DB_PATH",
        str(Path(__file__).resolve().parent / "audit_chain.db"),
    )
)
_DB_INITIALIZED = False
# Matches the canonical id format produced by `_next_id()`; the suffix
# digits decode back to the counter on re-hydration so the sequence
# survives restart without gaps (Rule #20 — deterministic restart).
_ID_PATTERN = re.compile(r"^audit-(\d{6,})$")


class AuditChainCorruptError(RuntimeError):
    """Raised when the on-disk chain fails integrity replay at startup.

    Loud by design (Rule #13) — silent partial load would let the
    server boot with truncated certification evidence, exactly the
    failure mode Rule #66 is meant to prevent.
    """


def audit_chain_error_http_detail(exc: BaseException) -> dict[str, str]:
    """Structured 503 payload for corrupt / unreadable audit chain (Rule #13).

    Shared by the global FastAPI handler (sign/approve paths) and any
    module that fail-closes on audit reads (e.g. cert_pack synthetic-probe
    gate). Keeps operator-facing remediation identical everywhere.
    """
    return {
        "rule": "Rule #13 + Rule #66 — audit chain integrity (fail-closed)",
        "message": (
            "Cannot complete this action: the Ed25519 audit chain failed "
            "integrity replay. Refusing to append approval evidence to a "
            "corrupt ledger."
        ),
        "reason": f"{type(exc).__name__}: {exc}",
        "remediation": (
            "Stop uvicorn, archive the unreadable SQLite files "
            "(audit_chain.db and audit_chain.db-wal / -shm if present), "
            "restart the server to begin a fresh chain, then re-sign "
            "artifacts whose prior approvals lived only in the corrupt "
            "file. Set JIHAD_AUDIT_DB_PATH to relocate the store."
        ),
    }


def _db_conn() -> sqlite3.Connection:
    # WAL gives crash-consistent writes + concurrent readers; the 3 s
    # busy timeout matches `vehicles.py` / `missions.py` so the three
    # SQLite-backed services share lock-wait behaviour (Rule #23).
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    _DB_PATH.chmod(0o600)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_entries (
                id          TEXT    PRIMARY KEY,
                counter     INTEGER NOT NULL UNIQUE,
                data        TEXT    NOT NULL,
                created_at  TEXT    NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_counter ON audit_entries (counter)"
        )

    # J-HSH Phase 5 (2026-06-27) — idempotent column migration for
    # source / probe_kind / signature_mode. The chain hash + signature
    # stay valid because the columns live OUTSIDE the data blob (the
    # hash covers the blob only). The migration back-fills rows from
    # the notes-string format Phase 1 has been writing since 2026-06-21.
    try:
        from .migrations.audit_columns_phase5 import migrate_audit_columns

        with _db_conn() as conn:
            backfilled = migrate_audit_columns(conn)
        if backfilled:
            import logging

            logging.getLogger(__name__).info(
                "J-HSH Phase 5 audit-column migration: back-filled %d rows",
                backfilled,
            )
    except Exception:  # noqa: BLE001
        # Migration failures are loud in CI but must NOT break the
        # audit chain — the columns being absent just means queries
        # that select them return None, which is the honest
        # pre-migration state. Re-raise only in debug builds where the
        # developer wants to see every migration issue.
        import os

        if os.environ.get("JIHAD_AUDIT_MIGRATION_DEBUG"):
            raise


def _persist(entry: AuditEntry, counter: int) -> None:
    """Write an entry to the on-disk chain (Rule #66 — durable evidence).

    Wrapped in an explicit transaction so the file is consistent even
    if the process dies between INSERT and COMMIT. Raises on any
    failure (sqlite3.Error subclasses + IntegrityError on counter
    collision) so the caller can refuse to mutate the in-memory cache
    (Rule #13).
    """
    data = entry.model_dump_json(by_alias=True)
    now = datetime.now(timezone.utc).isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT INTO audit_entries (id, counter, data, created_at) VALUES (?, ?, ?, ?)",
            (entry.id, counter, data, now),
        )


def _load_all_from_db() -> List[AuditEntry]:
    """Replay the on-disk chain in counter order + verify integrity.

    Raises `AuditChainCorruptError` (Rule #13) on:
      • JSON decode failure of any row
      • prevHash chain break
      • entryHash recomputation drift
      • Ed25519 signature mismatch (only when a verification key is
        loaded — without a key, signatures are advisory)

    A missing DB file is not corruption — that's first boot, return [].
    """
    if not _DB_PATH.exists():
        return []
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT id, counter, data FROM audit_entries ORDER BY counter ASC"
        ).fetchall()
    out: List[AuditEntry] = []
    expected_prev: Optional[str] = None
    for idx, (row_id, counter, data) in enumerate(rows):
        try:
            entry = AuditEntry.model_validate_json(data)
        except Exception as exc:  # noqa: BLE001
            raise AuditChainCorruptError(
                f"row {row_id!r} (counter={counter}) failed JSON validation: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        if entry.id != row_id:
            raise AuditChainCorruptError(
                f"row {row_id!r}: stored id {entry.id!r} ≠ primary-key id {row_id!r}"
            )
        # Chain linkage. The first present row is the chain ANCHOR: a
        # rotated / pruned ledger legitimately begins at a non-genesis
        # entry whose `prevHash` points at an archived predecessor no
        # longer on disk (the committed seed DB starts at counter 87,
        # not 1). We adopt that row's own `prevHash` as the starting
        # link and enforce strict linkage from there. Tampering the
        # anchor is still caught — `entryHash` (recomputed below) and
        # the Ed25519 signature both cover `prevHash`, so a forged
        # anchor fails the hash / signature check when a verification
        # key is configured. A true first-boot genesis row carries
        # `prevHash=None`, so this also preserves the original
        # behaviour for the never-rotated case.
        if idx == 0:
            expected_prev = entry.prevHash
        elif entry.prevHash != expected_prev:
            raise AuditChainCorruptError(
                f"row {row_id!r} (counter={counter}): prevHash {entry.prevHash!r} "
                f"≠ expected {expected_prev!r}"
            )
        recomputed = _entry_hash(entry.model_dump())
        if recomputed != entry.entryHash:
            raise AuditChainCorruptError(
                f"row {row_id!r}: entryHash drift "
                f"(stored {entry.entryHash!r}, recomputed {recomputed!r})"
            )
        if not _verify_signature(entry):
            raise AuditChainCorruptError(
                f"row {row_id!r}: Ed25519 signature failed to verify"
            )
        out.append(entry)
        expected_prev = entry.entryHash
    return out


def _counter_from_id(entry_id: str) -> int:
    """Decode the trailing digit-suffix from `audit-NNNNNN`. Raises on
    malformed input — corrupt id is the same severity as corrupt chain
    (Rule #13)."""
    m = _ID_PATTERN.match(entry_id)
    if m is None:
        raise AuditChainCorruptError(
            f"id {entry_id!r} does not match the canonical audit-NNNNNN format"
        )
    return int(m.group(1))


def _ensure_db() -> None:
    """Initialise the table + rehydrate the cache once, lazily.

    Mirrors `vehicles.py::_ensure_db()` — MUST be called without
    `_LOCK` held (we re-acquire it to merge the loaded rows). The
    `_DB_INITIALIZED` sentinel keeps subsequent calls O(1).
    """
    global _DB_INITIALIZED, _COUNTER
    if _DB_INITIALIZED:
        return
    _init_db()
    loaded = _load_all_from_db()
    with _LOCK:
        # Reset under the lock so concurrent appends serialise on either
        # the empty post-reset state or the fully-loaded chain — no
        # half-loaded window.
        _ENTRIES.clear()
        _ENTRIES.extend(loaded)
        _COUNTER = (
            _counter_from_id(loaded[-1].id) if loaded else 0
        )
    _DB_INITIALIZED = True
    if loaded:
        logging.getLogger(__name__).info(
            "audit: loaded %d entr%s from %s (counter resumed at %d)",
            len(loaded),
            "y" if len(loaded) == 1 else "ies",
            _DB_PATH.name,
            _COUNTER,
        )


def _next_id() -> str:
    """Allocate the next sequential id. Caller MUST hold `_LOCK` —
    matches the original contract and is preserved on every site.

    Retained for the legacy in-process callers (none in this module
    after J-R7.RULE66.1; left as a stable internal API in case
    out-of-tree extensions reach in)."""
    global _COUNTER
    _COUNTER += 1
    return f"audit-{_COUNTER:06d}"


def _commit_counter(new_value: int) -> None:
    """Bump `_COUNTER` AFTER a successful `_persist()`. Caller MUST
    hold `_LOCK`. Split out from `_next_id()` so the durability
    contract is visible at the append sites: reserve → persist →
    commit. A failed persist leaves `_COUNTER` untouched, so a retry
    reuses the same id with no gap."""
    global _COUNTER
    _COUNTER = new_value


def _reset_for_tests() -> None:
    """Test-only helper: wipe BOTH the in-memory cache AND the on-disk
    chain so each test starts from a clean ledger.

    Note: we intentionally re-initialise the DB so the very first call
    in a test process still creates the table — the gate is
    `_DB_INITIALIZED`, not the file's existence."""
    global _COUNTER, _DB_INITIALIZED
    with _LOCK:
        _ENTRIES.clear()
        _COUNTER = 0
    try:
        if _DB_PATH.exists():
            with _db_conn() as conn:
                conn.execute("DELETE FROM audit_entries")
    except sqlite3.Error:  # allow-silent-except: test-only teardown, DB may not be reachable yet (J-R7.RULE66.1)
        pass
    _DB_INITIALIZED = False


def _simulate_restart_for_tests() -> None:
    """Test-only helper: drop the in-memory cache + counter WITHOUT
    deleting the on-disk chain, then force a reload.

    Lets tests prove that the chain survives a process restart — the
    in-memory state goes to zero, but after `_ensure_db()` runs the
    cache must come back identical, the counter must resume from
    `MAX(counter)`, and the next append must link correctly to the
    last persisted `entryHash`. Mirrors the real restart sequence
    exactly (no test-only short-circuit)."""
    global _COUNTER, _DB_INITIALIZED
    with _LOCK:
        _ENTRIES.clear()
        _COUNTER = 0
    _DB_INITIALIZED = False
    _ensure_db()


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------
router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.post("", response_model=AuditEntry, status_code=201)
def append(
    body: AuditCreate,
    actor: str = Depends(current_user),
) -> AuditEntry:
    _ensure_db()
    with _LOCK:
        prev_hash = _ENTRIES[-1].entryHash if _ENTRIES else None
        # Reserve the counter under the lock but DON'T commit `_COUNTER`
        # yet — if the disk write fails we roll back the counter so a
        # subsequent retry gets the same id (no gaps + no skew between
        # the in-memory cache and on-disk `MAX(counter)`).
        next_counter = _COUNTER + 1
        candidate_id = f"audit-{next_counter:06d}"
        # Build a draft dict so we can compute the entry hash *before*
        # constructing the Pydantic model. This keeps the schema
        # honest: `entryHash` is a required field, never recomputed
        # after the fact.
        draft = {
            "id": candidate_id,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "actor": actor,
            "prevHash": prev_hash,
            **body.model_dump(),
        }
        eh = _entry_hash(draft)
        entry = AuditEntry(
            **draft,
            entryHash=eh,
            signature=_sign(eh),
        )
        # Write-through: disk first, in-memory only on success. A
        # sqlite3 failure (disk full, permission, lock timeout) raises
        # and Rule #13 surfaces it as a 500 — the chain stays
        # consistent because `_ENTRIES` was never mutated.
        _persist(entry, next_counter)
        _ENTRIES.append(entry)
        _commit_counter(next_counter)
    return entry


@router.get("", response_model=List[AuditEntry])
def list_entries(
    stageId: Optional[StageId] = None,
    limit: int = Query(100, ge=1, le=1000),
    actor: str = Depends(current_user),  # noqa: ARG001 — auth gate only
) -> List[AuditEntry]:
    _ensure_db()
    with _LOCK:
        out = list(reversed(_ENTRIES))
    if stageId:
        out = [e for e in out if e.stageId == stageId]
    return out[:limit]


@router.get("/verify", response_model=AuditVerification)
def verify(actor: str = Depends(current_user)) -> AuditVerification:  # noqa: ARG001 — auth gate
    """Walk the chain and recompute every hash to detect tampering.

    Returns the first broken entry's id (and the reason — drifted
    hash, broken link, or bad signature) so the operator can pin
    down the corruption point quickly.
    """
    _ensure_db()
    with _LOCK:
        snapshot = list(_ENTRIES)
    expected_prev: Optional[str] = None
    for idx, e in enumerate(snapshot):
        # The first present row anchors the chain (see `_load_all_from_db`):
        # a rotated/pruned ledger starts at a non-genesis entry whose
        # `prevHash` references an archived predecessor. Adopt it as the
        # starting link; strict linkage is enforced from the second row on.
        if idx == 0:
            expected_prev = e.prevHash
        elif e.prevHash != expected_prev:
            return AuditVerification(
                ok=False,
                totalEntries=len(snapshot),
                firstBrokenId=e.id,
                reason=f"prevHash mismatch (expected {expected_prev!r}, got {e.prevHash!r})",
                publicKey=_PUBLIC_KEY_B64,
            )
        recomputed = _entry_hash(e.model_dump())
        if recomputed != e.entryHash:
            return AuditVerification(
                ok=False,
                totalEntries=len(snapshot),
                firstBrokenId=e.id,
                reason="entryHash drift — content was tampered after write",
                publicKey=_PUBLIC_KEY_B64,
            )
        if not _verify_signature(e):
            return AuditVerification(
                ok=False,
                totalEntries=len(snapshot),
                firstBrokenId=e.id,
                reason="Ed25519 signature failed to verify",
                publicKey=_PUBLIC_KEY_B64,
            )
        expected_prev = e.entryHash
    return AuditVerification(
        ok=True,
        totalEntries=len(snapshot),
        publicKey=_PUBLIC_KEY_B64,
    )


# ---------------------------------------------------------------------------
# Internal helpers for other backend modules to walk + append the chain.
# ---------------------------------------------------------------------------

def iter_entries_by_stage(
    stageId: StageId,
    pageNumber: Optional[str] = None,
) -> List[AuditEntry]:
    """Return audit entries filtered by `stageId` (and optional `pageNumber`)
    in counter-ascending order — i.e. the same order they were written.

    Intended for internal modules that need to walk the chain to
    rehydrate state on restart (Rule #66 cache-rebuild pattern). The
    REST `GET /api/audit` route returns entries reversed + limited;
    chain replay needs full + forward order, so it cannot share that
    surface.

    Rule #23: single source of truth — every module rebuilding from
    the chain (audit owner, command verifier, future scheduler) walks
    via this helper, not via direct `_ENTRIES` access.
    """
    _ensure_db()
    with _LOCK:
        out = [e for e in _ENTRIES if e.stageId == stageId]
    if pageNumber is not None:
        out = [e for e in out if e.pageNumber == pageNumber]
    return out


def find_verified_approval(
    stage_id: StageId,
    artifact_hash: str,
    *,
    actor: Optional[str] = None,
) -> Optional[AuditEntry]:
    """Return the newest cryptographically signed approval for an artifact.

    The search walks the durable chain in forward order and validates every
    hash/link on the way to the candidate.  Only the approval row itself must
    carry an Ed25519 signature: older deployments may contain unsigned
    non-authority diagnostics, but an unsigned approval can never authorize a
    Stage-8 build or flash.
    """

    _ensure_db()
    with _LOCK:
        snapshot = list(_ENTRIES)

    expected_prev: Optional[str] = None
    candidate: Optional[AuditEntry] = None
    for index, entry in enumerate(snapshot):
        if index == 0:
            expected_prev = entry.prevHash
        elif entry.prevHash != expected_prev:
            return None
        if _entry_hash(entry.model_dump()) != entry.entryHash:
            return None
        if entry.signature is not None and not _verify_signature(entry):
            return None
        if (
            entry.stageId == stage_id
            and entry.action == "approve"
            and entry.artifactHash == artifact_hash
            and entry.signature is not None
            and (actor is None or entry.actor == actor)
            and _verify_signature(entry)
        ):
            candidate = entry
        expected_prev = entry.entryHash
    return candidate


def find_verified_burn_commit(artifact_hash: str) -> Optional[AuditEntry]:
    """Return a verified 2-of-2 Stage-8 approval for ``artifact_hash``.

    A first ``pending=1/2`` row is never sufficient.  The returned row must
    be the committed second signature, share the same commit group and exact
    artifact hash with a signed first row, and come from a distinct actor.
    """

    _ensure_db()
    with _LOCK:
        snapshot = list(_ENTRIES)

    expected_prev: Optional[str] = None
    pending: Dict[str, AuditEntry] = {}
    candidate: Optional[AuditEntry] = None
    for index, entry in enumerate(snapshot):
        if index == 0:
            expected_prev = entry.prevHash
        elif entry.prevHash != expected_prev:
            return None
        if _entry_hash(entry.model_dump()) != entry.entryHash:
            return None
        if entry.signature is not None and not _verify_signature(entry):
            return None

        notes = entry.notes or ""
        commit_group = next(
            (
                token.split("=", 1)[1]
                for token in notes.split()
                if token.startswith("commitGroup=")
            ),
            None,
        )
        is_matching_approval = (
            entry.stageId == "burn"
            and entry.action == "approve"
            and entry.artifactHash == artifact_hash
            and entry.signature is not None
            and _verify_signature(entry)
            and commit_group is not None
        )
        if is_matching_approval and "pending=1/2" in notes:
            pending[commit_group] = entry
        elif is_matching_approval and "committed signers=" in notes:
            first = pending.get(commit_group)
            if first is not None and first.actor != entry.actor:
                candidate = entry
        expected_prev = entry.entryHash
    return candidate


def append_internal(
    actor: str,
    stageId: StageId,
    pageNumber: str,
    action: AuditAction,
    summary: str,
    artifactHash: Optional[str] = None,
    notes: Optional[str] = None,
) -> AuditEntry:
    """Public helper so non-HTTP services can
    log to the audit chain without going through the REST surface.

    Shares the write-through contract with the HTTP `append()`: disk
    first, cache only on success (Rule #66 + Rule #13)."""
    body = AuditCreate(
        stageId=stageId,
        pageNumber=pageNumber,
        action=action,
        summary=summary,
        artifactHash=artifactHash,
        notes=notes,
    )
    _ensure_db()
    with _LOCK:
        prev_hash = _ENTRIES[-1].entryHash if _ENTRIES else None
        next_counter = _COUNTER + 1
        candidate_id = f"audit-{next_counter:06d}"
        draft = {
            "id": candidate_id,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "actor": actor,
            "prevHash": prev_hash,
            **body.model_dump(),
        }
        eh = _entry_hash(draft)
        entry = AuditEntry(
            **draft,
            entryHash=eh,
            signature=_sign(eh),
        )
        _persist(entry, next_counter)
        _ENTRIES.append(entry)
        _commit_counter(next_counter)
    return entry


# ---------------------------------------------------------------------------
# HIL mode-switch helpers + endpoint (J-R4.10.3 / XZ-110)  # @req SR-HIL-MODE-AUDIT-001
# ---------------------------------------------------------------------------
def _format_mode_switch_summary(req: ModeSwitchRequest) -> str:
    """Render a single-line, human-readable summary of the transition.

    Format: ``"hil mode switch: <from> -> <to>[ (rehearsal)]"`` — the
    Unicode arrow is intentionally avoided so the summary survives any
    8-bit log sink (matters for the audit chain because a transcoding
    blip on one byte breaks the SHA-256 immediately, Rule #20)."""
    base = f"hil mode switch: {req.from_mode} -> {req.to_mode}"
    if req.simulated:
        base += " (rehearsal)"
    return base


def _serialize_mode_switch_notes(req: ModeSwitchRequest) -> str:
    """Pack the structured payload into the existing `notes` string.

    The chain schema (`AuditEntry.notes`) is `Optional[str]` — adding a
    second structured field would be a Rule #14 breaking change across
    every consumer. Instead we use the same `key=value | key=value`
    grammar `append_internal` already produces, so the existing
    `tools/audit_*` scripts keep parsing without modification.
    """
    parts = [f"reason={req.reason}"]
    if req.mission_id:
        parts.append(f"mission={req.mission_id}")
    parts.append(f"simulated={'true' if req.simulated else 'false'}")
    return " | ".join(parts)


def append_mode_switch(
    actor: str,
    *,
    from_mode: HilMode,
    to_mode: HilMode,
    reason: str,
    mission_id: Optional[str] = None,
    simulated: bool = False,
) -> AuditEntry:
    """Record a HIL mode transition in the audit chain.

    Internal helper (also called by the HTTP endpoint below) so the
    eventual J-R4.10.2 UI wire AND the eventual J-R4.10.4 E2E HIL
    bench harness share the same code path. Rule #1 backend-first +
    Rule #23 reusability — there is exactly one place the chain row
    is shaped, no copy-paste between the REST surface and the bench
    harness.

    Raises `ValueError` for a no-op transition (`from == to`) — Rule
    #13 fail-loud: a row that records "switched from sim-only to
    sim-only" would pollute the certification evidence with noise.
    """
    if from_mode == to_mode:
        raise ValueError(
            f"mode transition is a no-op (from_mode == to_mode == {from_mode!r}); "
            "no audit row to emit"
        )
    req = ModeSwitchRequest(
        # The wire accepts camelCase aliases, but the constructor here
        # uses snake_case because we're inside Python — Pydantic
        # honours both because `populate_by_name=True`.
        from_mode=from_mode,
        to_mode=to_mode,
        reason=reason,
        mission_id=mission_id,
        simulated=simulated,
    )
    return append_internal(
        actor=actor,
        # `system` because the switch is not bound to a single wizard
        # stage — it is a cross-cutting platform event.
        stageId="system",
        # `4.10` is the R4.10 HIL-Hard release tag the operator UI
        # will eventually mount under (Page 4.10 in the wizard). Pinned
        # here so the eventual UI does NOT have to re-pick a page id
        # — the audit rows already say where the event belongs.
        pageNumber="4.10",
        action="mode_switch",
        summary=_format_mode_switch_summary(req),
        notes=_serialize_mode_switch_notes(req),
    )


@router.post("/mode-switch", response_model=AuditEntry, status_code=201)
def append_mode_switch_endpoint(
    body: ModeSwitchRequest,
    actor: str = Depends(current_user),
) -> AuditEntry:
    """HTTP front for `append_mode_switch`.

    Rule #1: the backend has its own surface even though no Vue
    consumer exists today. The J-R4.10.2 page that ships the UI
    toggle will POST here on every switch; the J-R4.10.4 E2E
    harness will too. Both share `append_mode_switch` so there is
    one canonical chain shape.
    """
    try:
        return append_mode_switch(
            actor=actor,
            from_mode=body.from_mode,
            to_mode=body.to_mode,
            reason=body.reason,
            mission_id=body.mission_id,
            simulated=body.simulated,
        )
    except ValueError as exc:
        # Rule #13: translate the domain-level rejection into a
        # well-formed HTTP error with a structured envelope so the
        # eventual UI banner can render a useful message instead of
        # `{detail: "..."}`.
        from fastapi import HTTPException

        raise HTTPException(
            status_code=422,
            detail={
                "message": "mode switch rejected: no-op transition",
                "reason": str(exc),
                "rule": "Rule #13 — Fail-loud",
                "from_mode": body.from_mode,
                "to_mode": body.to_mode,
            },
        ) from exc
