#!/usr/bin/env python3
"""Migration template for Rule #78 hash-algorithm version bumps.

WHAT THIS TOOL IS
=================

The DR (Disaster Recovery) hammer for the rare case when the v1 hash
recipe is intentionally retired in favour of a new v2 recipe — for
example because v1 had a contract bug that needs fixing (and the fix
moves the hash), or because a Pydantic default flip needs to land
without breaking every stored signed record.

WHAT THIS TOOL IS NOT
=====================

  * NOT a patch for an accidental schema change. If
    ``tools/check_hash_stability.py`` fails on a PR, the right answer
    is almost always option 1 or 2 from its FAIL message (revert /
    make Optional). Running this migration is option 3 — the heavy
    hammer — and requires a deliberate change to the constant
    ``_hash_stability.CURRENT_*_HASH_VERSION``.

  * NOT a way to "fix" verify failures in production. If verify is
    failing, run the migration BEFORE you flip the constant. Doing
    it the other way round means stored records are temporarily
    unverifiable.

USAGE (intended flow for future bumps)
======================================

  1. Land ``compute_*_hash_v2`` in ``_hash_stability.py`` alongside
     v1. Run ``check_hash_stability.py`` — it should still pass
     (existing fixtures hash via their captured ``algorithm_version``,
     v1, which is unchanged).

  2. Run this migration **in-place** on every deployed environment:

         python3 tools/migrate_hash_schema.py \\
             --from-version 1 --to-version 2 \\
             --kind mission_draft \\
             --commit

     Without ``--commit`` it's a dry run: prints how many records
     would be updated, but writes nothing.

  3. Once every environment is migrated (verified by querying
     ``signed_hash_algorithm_version`` distribution), bump
     ``CURRENT_*_HASH_VERSION`` in ``_hash_stability.py``.

  4. Add a new fixture entry in ``HASH_STABILITY_FIXTURES.yaml`` for
     v2 (and a corresponding migration regression test).

WHAT THIS TEMPLATE DOES TODAY
=============================

At J-R7.RULE78.1 founding, there's only v1 — so this script is a
*template* with the structure in place but no actual migration body.
The ``--from-version`` and ``--to-version`` must currently both be 1
(a no-op) or the script refuses to run.

When the day comes for v1 → v2, a future maintainer fills in the
``_migrate_mission_records`` / ``_migrate_vehicle_records`` bodies
with the SQL needed to walk every record + recompute under v2 + bump
the per-record version field. The skeleton below shows the contract:
read every record, recompute via the dispatcher, update in place,
commit in chunks.

SAFETY
======

  * Always runs in a transaction — failed migrations roll back.
  * Always emits a backup file before mutating (``<db>.pre-vN-bump``).
  * Refuses to run if the same record already has the target version
    (idempotent — re-runs are safe).
  * Refuses to run if the source version isn't installed in this
    server build (prevents half-built deployments from running a
    migration whose source recipe they can't compute).

@req Rule #78 (Hash Stability Under Schema Evolution Discipline)
     + Rule #13 (Fail-Loud — every safety check raises, not warns)
     + Rule #66 (Durable Evidence — migrations write through the
                 same SQLite contract that audit / vehicles / missions
                 use, preserving restart survivability)
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Set

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

from m13_py.server import _hash_stability  # noqa: E402


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class MigrationRefusedError(RuntimeError):
    """Safety check failed — migration refused to run.

    Distinct from a runtime error inside the migration body (which
    would roll back the transaction). A ``MigrationRefusedError``
    means the inputs themselves are bad / unsafe."""


# ---------------------------------------------------------------------------
# Safety checks
# ---------------------------------------------------------------------------


def _validate_versions(
    *,
    from_version: int,
    to_version: int,
    supported: Set[int],
) -> None:
    """Refuse impossible / unsafe version combos.

    Raises :class:`MigrationRefusedError` with an explanation."""
    if from_version not in supported:
        raise MigrationRefusedError(
            f"--from-version {from_version} is not implemented in this "
            f"server build (supported: {sorted(supported)}). A "
            f"deployment that can't compute the source recipe can't "
            f"safely migrate away from it."
        )
    if to_version not in supported:
        raise MigrationRefusedError(
            f"--to-version {to_version} is not implemented in this "
            f"server build (supported: {sorted(supported)}). Land the "
            f"target recipe in `_hash_stability.py` before running "
            f"the migration."
        )
    if to_version < from_version:
        raise MigrationRefusedError(
            f"--to-version ({to_version}) must be >= --from-version "
            f"({from_version}). Downgrades are not supported by this "
            f"tool; restore from a pre-bump backup instead."
        )
    # No-op at founding (from=to=1) is allowed — it's how the template
    # is exercised in the test suite.


def _make_backup(db_path: Path, suffix: str) -> Path:
    """Copy the DB to ``<db_path>.<suffix>`` and return the new path."""
    if not db_path.exists():
        raise MigrationRefusedError(
            f"DB path {db_path} does not exist — refusing to migrate."
        )
    backup = db_path.with_suffix(db_path.suffix + f".{suffix}")
    shutil.copy2(db_path, backup)
    return backup


# ---------------------------------------------------------------------------
# Per-kind migration bodies (skeletons at founding — to be filled when
# the day for v2 comes)
# ---------------------------------------------------------------------------


def _migrate_mission_records(
    conn: sqlite3.Connection,
    *,
    from_version: int,
    to_version: int,
    commit: bool,
) -> dict:
    """Walk every SimulationScenarioRecord and bring it to ``to_version``.

    At J-R7.RULE78.1 founding (from=to=1), this is a no-op — the
    template lays out the SQL contract a future v1→v2 migration
    would use. The actual recompute logic is intentionally omitted:
    it depends on what v2 changes vs v1, and copy-pasting the v1
    body here would silently no-op the migration.

    Future v2 implementation (sketch):

        cursor = conn.execute(
            "SELECT id, data FROM mission_records "
            "WHERE signed_hash IS NOT NULL "
            "AND signed_hash_algorithm_version = ?",
            (from_version,),
        )
        for record_id, raw_json in cursor:
            from m13_py.server.missions import SimulationScenarioRecord, _draft_hash
            from m13_py.server._provenance import manifest_hash
            rec = SimulationScenarioRecord.model_validate_json(raw_json)
            # Recompute draft + manifest hashes under v_to_version
            rec.signed_manifest.draft_hash = _draft_hash(
                rec.draft, version=to_version
            )
            rec.signed_hash = manifest_hash(
                rec.signed_manifest, version=to_version
            )
            rec.signed_hash_algorithm_version = to_version
            new_json = rec.model_dump_json(by_alias=True)
            conn.execute(
                "UPDATE mission_records SET data = ?, signed_hash = ?, "
                "signed_hash_algorithm_version = ? WHERE id = ?",
                (new_json, rec.signed_hash, to_version, record_id),
            )
    """
    if from_version == to_version:
        return {"kind": "mission_draft", "migrated": 0, "skipped": 0, "noop": True}

    # Sentinel for a real bump that hasn't been implemented yet.
    raise MigrationRefusedError(
        f"mission_draft migration v{from_version} → v{to_version} is "
        f"not yet implemented. Fill in the body of "
        f"`_migrate_mission_records()` per the docstring template "
        f"before running."
    )


def _migrate_vehicle_records(
    conn: sqlite3.Connection,
    *,
    from_version: int,
    to_version: int,
    commit: bool,
) -> dict:
    """Mirror of :func:`_migrate_mission_records` for vehicles."""
    if from_version == to_version:
        return {"kind": "vehicle_draft", "migrated": 0, "skipped": 0, "noop": True}

    raise MigrationRefusedError(
        f"vehicle_draft migration v{from_version} → v{to_version} is "
        f"not yet implemented. Fill in the body of "
        f"`_migrate_vehicle_records()` per the docstring template "
        f"before running."
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


_KIND_DISPATCH = {
    "mission_draft": _migrate_mission_records,
    "vehicle_draft": _migrate_vehicle_records,
}


def run_migration(
    *,
    db_path: Path,
    kind: str,
    from_version: int,
    to_version: int,
    commit: bool,
) -> dict:
    """Top-level entrypoint — does safety checks then dispatches.

    Returns the per-kind result dict (or raises
    :class:`MigrationRefusedError` on bad inputs).
    """
    if kind not in _KIND_DISPATCH:
        raise MigrationRefusedError(
            f"unknown kind '{kind}'. Supported: {sorted(_KIND_DISPATCH.keys())}"
        )

    # Decide which supported-set to consult based on kind. Today both
    # kinds route to the same draft-hash + manifest-hash recipes, so
    # we take the intersection — if any version isn't supported in
    # either, refuse.
    supported = (
        _hash_stability.supported_draft_hash_versions()
        & _hash_stability.supported_manifest_hash_versions()
    )
    _validate_versions(
        from_version=from_version, to_version=to_version, supported=supported
    )

    if commit and from_version != to_version:
        backup = _make_backup(
            db_path,
            suffix=f"pre-v{to_version}-bump.{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}",
        )
        print(f"[migrate] backup written: {backup}", file=sys.stderr)

    conn = sqlite3.connect(str(db_path))
    try:
        if commit:
            conn.execute("BEGIN")
        result = _KIND_DISPATCH[kind](
            conn,
            from_version=from_version,
            to_version=to_version,
            commit=commit,
        )
        if commit:
            conn.commit()
        return result
    except Exception:
        if commit:
            conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Migrate signed records between hash-algorithm versions "
            "(Rule #78 — Hash Stability Under Schema Evolution)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="Path to the SQLite database file (one of the JIHAD_*_DB_PATH targets).",
    )
    parser.add_argument(
        "--kind",
        choices=sorted(_KIND_DISPATCH.keys()),
        required=True,
        help="Record kind to migrate.",
    )
    parser.add_argument(
        "--from-version",
        type=int,
        required=True,
        help="Source algorithm version (must be installed in this build).",
    )
    parser.add_argument(
        "--to-version",
        type=int,
        required=True,
        help="Target algorithm version (must be installed in this build).",
    )
    parser.add_argument(
        "--commit",
        action="store_true",
        help="Actually write the migration. Default is a dry run.",
    )
    args = parser.parse_args()

    try:
        result = run_migration(
            db_path=args.db,
            kind=args.kind,
            from_version=args.from_version,
            to_version=args.to_version,
            commit=args.commit,
        )
    except MigrationRefusedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    mode = "COMMITTED" if args.commit else "DRY RUN"
    print(
        f"[migrate] {mode}: kind={result['kind']} "
        f"migrated={result.get('migrated', 0)} "
        f"skipped={result.get('skipped', 0)}"
        + (" (noop — same source + target version)" if result.get("noop") else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
