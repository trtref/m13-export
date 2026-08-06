#!/usr/bin/env python3
"""J-R5.13.12 — Replay determinism audit CLI.

Round-trip a finalised MCAP archive through ``replay_archive(...)`` and
verify the destination bytes are SHA-256 identical to the source.

Exit codes
----------
* ``0``  success — replay produced byte-identical bytes
* ``1``  audit failure — the SHA mismatched (regression)
* ``2``  invocation error (missing path, source not finalised, …)

Usage
-----

    # Audit a single archive (uses default JIHAD_MCAP_ARCHIVE_ROOT):
    python3 tools/mcap_replay_audit.py <archive_id>

    # Audit every finalised archive under a custom root:
    python3 tools/mcap_replay_audit.py \\
        --archive-root tmp/mcap_archives --all

    # Audit + clean up the replay artefact afterwards (CI-friendly):
    python3 tools/mcap_replay_audit.py <archive_id> --cleanup

@req SR-MCAP-REPLAY-001
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List

# Make ``m13_py`` importable when running from a fresh checkout.
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "py_glue"))

from fastapi import HTTPException  # noqa: E402

from m13_py.server import mcap_archive  # noqa: E402


def _audit_one(archive_id: str, *, cleanup: bool) -> tuple[bool, dict]:
    """Replay ``archive_id`` and return ``(ok, report_dict)``.

    On HTTP-level failure the report carries ``error`` + ``status_code``
    keys so the caller can surface them with exit code 2.
    """
    try:
        result = mcap_archive.replay_archive(archive_id)
    except HTTPException as exc:
        return False, {
            "archive_id": archive_id,
            "ok": False,
            "error": str(exc.detail),
            "status_code": exc.status_code,
        }

    report = {
        "archive_id": archive_id,
        "dest_archive_id": result.dest_archive_id,
        "ok": result.byte_identical,
        "source_sha256": result.source_sha256,
        "dest_sha256": result.dest_sha256,
        "bytes_compared": result.bytes_compared,
        "record_count": result.record_count,
    }

    if cleanup:
        # Delete the replay artefact — useful in CI where we only
        # care about the boolean outcome and do not want to litter
        # the archive root with one duplicate per run.
        dest_path = mcap_archive._archive_path(result.dest_archive_id)
        try:
            dest_path.chmod(0o644)
        except OSError:
            pass
        try:
            dest_path.unlink(missing_ok=True)
        except OSError:
            # Best-effort: do not fail the audit on cleanup error.
            pass

    return result.byte_identical, report


def _list_finalised_archive_ids() -> List[str]:
    """Enumerate every finalised (i.e. non-open) archive under the
    archive root. We rely on ``list_archives()`` which already
    distinguishes open vs. closed via the in-memory ``_OPEN`` map.
    """
    return [a.archive_id for a in mcap_archive.list_archives() if not a.is_open]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audit MCAP archive replay determinism — round-trip a "
            "finalised archive and verify byte identity."
        ),
    )
    parser.add_argument(
        "archive_id",
        nargs="?",
        help="Archive ID to audit (omit when using --all).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Audit every finalised archive under the archive root.",
    )
    parser.add_argument(
        "--archive-root",
        type=Path,
        default=None,
        help=(
            "Override $JIHAD_MCAP_ARCHIVE_ROOT for this run "
            "(useful in CI / tests)."
        ),
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Delete the replay destination archive after audit.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable JSON report to stdout.",
    )
    args = parser.parse_args(argv)

    if args.archive_root is not None:
        os.environ[mcap_archive._ENV_ROOT] = str(args.archive_root.resolve())

    if args.all:
        if args.archive_id is not None:
            parser.error("--all is incompatible with a positional archive_id")
        ids = _list_finalised_archive_ids()
        if not ids:
            print(
                "[mcap-replay-audit] no finalised archives found",
                file=sys.stderr,
            )
            return 2
    else:
        if args.archive_id is None:
            parser.error("archive_id is required (or use --all)")
        ids = [args.archive_id]

    reports: List[dict] = []
    invocation_error = False
    audit_failure = False
    for aid in ids:
        ok, report = _audit_one(aid, cleanup=args.cleanup)
        reports.append(report)
        if "error" in report:
            invocation_error = True
        elif not ok:
            audit_failure = True

    if args.json:
        json.dump(
            {
                "audit": "mcap_replay_determinism",
                "checked": len(reports),
                "ok": all(r.get("ok", False) for r in reports),
                "reports": reports,
            },
            sys.stdout,
            indent=2,
            sort_keys=True,
        )
        sys.stdout.write("\n")
    else:
        for r in reports:
            if "error" in r:
                print(
                    f"[mcap-replay-audit] {r['archive_id']}: "
                    f"ERROR {r['status_code']} — {r['error']}",
                    file=sys.stderr,
                )
                continue
            tag = "OK" if r["ok"] else "MISMATCH"
            print(
                f"[mcap-replay-audit] {r['archive_id']} -> "
                f"{r['dest_archive_id']}: {tag} "
                f"(sha {r['source_sha256'][:12]}…, "
                f"{r['record_count']} records, "
                f"{r['bytes_compared']} bytes)"
            )

    if invocation_error:
        return 2
    if audit_failure:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
