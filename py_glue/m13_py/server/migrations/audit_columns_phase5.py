"""
J-HSH Phase 5 — audit-row source / probe_kind / signature_mode column migration.

Closes HARDWARE_STAGE6_AUDIT.md §22–§32 + §38–§41 + J-HSH Phase 5.

The audit chain stores its full payload in the ``data`` JSON blob; the
SHA-256 ``entryHash`` (covered by the Ed25519 signature) is computed
over that blob only. Adding new SQL columns for ``source`` /
``probe_kind`` / ``signature_mode`` therefore does NOT invalidate the
chain — the blob is byte-identical before and after migration.

The migration extracts these fields from the JSON blob into typed
columns so they can be indexed + queried without a full table scan.
Pre-migration rows back-fill the columns from the blob's ``notes``
string (where Phase 1 has been writing them since 2026-06-21); rows
written before Phase 1 carry ``None`` and are honestly marked
``legacy_pre_J_HSH`` on read.

Idempotent: re-running on a migrated DB is a no-op. Runs at boot inside
``audit._init_db()`` after the table-create step.

J-HSH Phase 5 also ships a one-shot workspace back-fill for the
``hw_status.yaml`` files in operator workspaces; that lives in
``tools/migrate_hw_status_yaml.py`` (separate tool, separate cadence).
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Optional

# These are the only columns the migration adds. Extending the set is
# a schema bump — add a new entry here + an ALTER TABLE branch below.
_SOURCE_COL = "source"
_PROBE_KIND_COL = "probe_kind"
_SIGNATURE_MODE_COL = "signature_mode"

_TARGET_COLUMNS = (_SOURCE_COL, _PROBE_KIND_COL, _SIGNATURE_MODE_COL)


# Regexes for back-filling from the ``notes`` string (J-HSH Phase 1
# format: ``source=<value> probe_kind=<value> signature_mode=<value>``).
# Tolerant of multi-token notes (the notes string carries actor + ip +
# source + probe_kind + signature_mode + arbitrary context).
# Value class is [a-zA-Z0-9_]+ because signature_mode values like
# ``ed25519`` carry digits + source/probe_kind use word chars only.
_SOURCE_RE = re.compile(r"\bsource\s*=\s*([a-zA-Z0-9_]+)\b")
_PROBE_KIND_RE = re.compile(r"\bprobe_kind\s*=\s*([a-zA-Z0-9_]+)\b")
_SIGNATURE_MODE_RE = re.compile(r"\bsignature_mode\s*=\s*([a-zA-Z0-9_]+)\b")


def _has_columns(conn: sqlite3.Connection, table: str, cols: tuple[str, ...]) -> bool:
    """True iff ``table`` already has every column in ``cols``."""
    cur = conn.execute(f"PRAGMA table_info({table})")
    present = {row[1] for row in cur.fetchall()}
    return all(c in present for c in cols)


def _extract_from_notes(notes: Any) -> dict[str, Optional[str]]:
    """Pull source/probe_kind/signature_mode out of a Phase-1 notes string.

    Returns a dict keyed by column name with the captured value or
    ``None`` when the field is absent (the row predates Phase 1, or
    the entry's audit kind doesn't carry these fields — e.g. flight
    events vs hardware probes).
    """
    if not isinstance(notes, str):
        return {_SOURCE_COL: None, _PROBE_KIND_COL: None, _SIGNATURE_MODE_COL: None}
    out: dict[str, Optional[str]] = {
        _SOURCE_COL: None,
        _PROBE_KIND_COL: None,
        _SIGNATURE_MODE_COL: None,
    }
    m = _SOURCE_RE.search(notes)
    if m:
        out[_SOURCE_COL] = m.group(1)
    m = _PROBE_KIND_RE.search(notes)
    if m:
        out[_PROBE_KIND_COL] = m.group(1)
    m = _SIGNATURE_MODE_RE.search(notes)
    if m:
        out[_SIGNATURE_MODE_COL] = m.group(1)
    return out


def _extract_from_blob(blob: str) -> dict[str, Optional[str]]:
    """Decode the JSON blob + back-fill source/probe_kind/signature_mode.

    Priority:
      1. Top-level JSON fields (future shape — Phase 1 writes today
         embed the values only in the notes string).
      2. Regex on the notes string (today's shape).
    """
    try:
        data = json.loads(blob)
    except (json.JSONDecodeError, TypeError):
        # A corrupt row here would have been caught by _load_all_from_db
        # already. Be defensive anyway and surface None — the
        # migration must NEVER raise on read.
        return {_SOURCE_COL: None, _PROBE_KIND_COL: None, _SIGNATURE_MODE_COL: None}

    notes = data.get("notes") if isinstance(data, dict) else None
    backfill = _extract_from_notes(notes)
    # Top-level fields override the notes-string backfill if present.
    if isinstance(data, dict):
        for col in _TARGET_COLUMNS:
            if col in data and isinstance(data[col], str):
                backfill[col] = data[col]
    return backfill


def migrate_audit_columns(conn: sqlite3.Connection) -> int:
    """Idempotent migration. Returns the count of rows back-filled.

    The migration is safe to run on:
      * Fresh first-boot DB (table just created, no rows).
      * Pre-Phase-1 DB (rows exist with no source/signature_mode).
      * Partially-migrated DB (some rows already carry values).
      * Fully-migrated DB (no-op).

    Each invocation:
      1. Adds the 3 target columns via ``ALTER TABLE`` if missing.
      2. For every row whose column is NULL, parses the JSON blob +
         back-fills the column. Existing non-NULL values are
         preserved (the row was written by post-Phase-1 code that
         populated the column at INSERT time).
    """
    # Step 1: add the columns if missing. SQLite ALTER TABLE ADD
    # COLUMN is safe + idempotent when guarded by PRAGMA table_info.
    if not _has_columns(conn, "audit_entries", _TARGET_COLUMNS):
        for col in _TARGET_COLUMNS:
            if col not in {
                row[1] for row in conn.execute("PRAGMA table_info(audit_entries)")
            }:
                # All three columns are nullable so the migration does
                # NOT need a DEFAULT — NULL is the honest "unknown /
                # pre-Phase-1" value.
                conn.execute(f"ALTER TABLE audit_entries ADD COLUMN {col} TEXT")

    # Step 2: back-fill rows that have NULL columns.
    cur = conn.execute(
        "SELECT id, data, source, probe_kind, signature_mode FROM audit_entries"
    )
    rows = cur.fetchall()
    backfilled = 0
    for row_id, blob, src, pkind, smode in rows:
        backfill = _extract_from_blob(blob)
        new_src = src if src is not None else backfill[_SOURCE_COL]
        new_pkind = pkind if pkind is not None else backfill[_PROBE_KIND_COL]
        new_smode = smode if smode is not None else backfill[_SIGNATURE_MODE_COL]
        # Only UPDATE + count when an actual change happens. Going
        # from NULL→NULL is a no-op (no WAL write, no count) — the
        # row's notes string simply doesn't carry the value and the
        # column stays honestly NULL.
        if (new_src, new_pkind, new_smode) != (src, pkind, smode):
            conn.execute(
                "UPDATE audit_entries SET source = ?, probe_kind = ?, signature_mode = ? "
                "WHERE id = ?",
                (new_src, new_pkind, new_smode, row_id),
            )
            backfilled += 1
    return backfilled


# Self-test for the regex extractor — runs at import time as a
# defensive sanity check. Failure here means the Phase-1 notes format
# has drifted; the migration will still be safe (returns None instead
# of crashing) but back-fill will produce NULLs that should be
# investigated.
_NOTES_TEST_CASES = [
    (
        "components=imu,bmi088 source=hardware probe_kind=inventory ip=127.0.0.1",
        {_SOURCE_COL: "hardware", _PROBE_KIND_COL: "inventory", _SIGNATURE_MODE_COL: None},
    ),
    (
        "duration=4.5s source=synthetic signature_mode=ed25519 actor=operator",
        {_SOURCE_COL: "synthetic", _PROBE_KIND_COL: None, _SIGNATURE_MODE_COL: "ed25519"},
    ),
    (
        "flight launched",
        {_SOURCE_COL: None, _PROBE_KIND_COL: None, _SIGNATURE_MODE_COL: None},
    ),
    (
        None,
        {_SOURCE_COL: None, _PROBE_KIND_COL: None, _SIGNATURE_MODE_COL: None},
    ),
]


def _self_test() -> None:
    for notes, expected in _NOTES_TEST_CASES:
        got = _extract_from_notes(notes)
        assert got == expected, (
            f"audit migration notes extractor regression: notes={notes!r} "
            f"expected={expected!r} got={got!r}"
        )


# Run on import — the cost is microseconds and the defensive value is
# high (catches drift in the notes format before the migration ships
# bad data into the columns).
_self_test()
