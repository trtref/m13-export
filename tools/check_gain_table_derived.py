#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_gain_table_derived.py — J-GS.2.5 / Rule #18 derive-cache-verify gate.

Rule #18 forbids a hand-edited cached value masquerading as a derived one.
For the gain-table sidecar that means every block MUST be the output of an
approved generator AND must be at least as fresh as the aero CSVs / mass file
/ control-design tools it was derived from. Otherwise an aero update silently
leaves the gain table stale (Ariane-501-style data drift on the GNC side).

For every rocket under ``web/public/data/rocket_models/<id>/`` that carries a
``gain_table.json`` sidecar, this gate verifies:

  1. ``sidecar["derived"] is True`` — the block is explicitly machine-written
     (anything else means a hand-edit or a pre-J-GS.2.4 migration leftover).
  2. ``sidecar["derived_at"]`` is a non-empty ISO-8601 timestamp (UTC ``Z``
     or explicit offset) — without it freshness checks are impossible.
  3. ``sidecar["derived_by"]`` is one of the approved generators::

         tools/build_gain_schedule.py    (J-GS.1.5 batch builder)
         tools/gnc_design_campaign.py    (J-GS.4.x campaign harness)

     The two scripts are the only paths to the catalog. A new entry needs
     ``ALLOWED_DERIVED_BY`` updated AND a session note (no silent
     widening — Rule #11 + #15).
  4. ``sidecar["derived_from"]`` is a non-empty list of relative paths
     (resolved against the rocket folder) that all exist on disk.
  5. ``derived_at`` is *strictly newer* than the newest mtime in
     ``derived_from`` — i.e. no aero CSV was edited after the gain table
     was regenerated. (A tied timestamp is treated as fresh: the writer may
     ``touch`` the source then write the sidecar in the same second.)

This is the same derive-cache-verify pattern as ``stability:`` (Rule #18 founding
instance, see ``tools/check_stability_parity.py``): a marker + a freshness
proof rather than a re-derivation, which would otherwise require a full
``build_gain_schedule`` round-trip in CI (~ minutes per rocket).

Skip-when-absent (Rule #38): a clean tree → exit 0 + "0 rockets to check".

Exit codes (Rule #13 fail-loud):
  * default / ``--check`` : 1 on any violation, 2 on CLI usage error
  * ``--report``         : 0 always; violations printed for triage

Usage::

    python3 tools/check_gain_table_derived.py
    python3 tools/check_gain_table_derived.py --check
    python3 tools/check_gain_table_derived.py --report
    python3 tools/check_gain_table_derived.py --catalog-root /tmp/sandbox

@req SR-DSN-GAIN-SCHEDULE-DERIVED-001 — gain_table cached block marker + freshness
"""
from __future__ import annotations

import argparse
import datetime as _dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gain_table_loader import (  # noqa: E402
    DEFAULT_CATALOG_ROOT,
    REPO_ROOT,
    RocketGainTable,
    iter_rockets_with_gain_table,
    load_sidecar,
)

_PREFIX = "[check_gain_table_derived.py]"

ALLOWED_DERIVED_BY: frozenset[str] = frozenset({
    "tools/build_gain_schedule.py",
    "tools/gnc_design_campaign.py",
})


def _parse_iso8601(value: str) -> _dt.datetime | None:
    """Parse an ISO-8601 timestamp. Accepts ``Z`` suffix.

    Returns ``None`` on failure so the caller can surface the rocket id.
    Always returns a TZ-aware datetime so comparisons against mtimes (which
    we treat as UTC) are unambiguous.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    # Python's fromisoformat accepted ``Z`` only from 3.11. Be defensive.
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = _dt.datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # Treat naive timestamps as UTC — same convention as the writers.
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed


def check_rocket(rocket: RocketGainTable) -> list[str]:
    """Return Rule #18 violations for ``rocket`` (empty == OK)."""
    errors: list[str] = []
    sidecar = load_sidecar(rocket.sidecar_path)
    if sidecar is None:
        return [
            f"{rocket.rocket_id}: could not parse sidecar JSON at {rocket.sidecar_path}"
        ]

    # 1. derived == True (literal — `truthy` is not enough; the marker is intentional).
    if sidecar.get("derived") is not True:
        errors.append(
            f"{rocket.rocket_id}: sidecar.derived must be `true` (got "
            f"{sidecar.get('derived')!r}). Hand-edited blocks are forbidden — "
            f"re-run the generator and re-write the cached block."
        )

    # 2. derived_at — ISO-8601, non-empty.
    derived_at_str = sidecar.get("derived_at")
    derived_at = _parse_iso8601(derived_at_str) if isinstance(derived_at_str, str) else None
    if derived_at is None:
        errors.append(
            f"{rocket.rocket_id}: sidecar.derived_at must be a non-empty "
            f"ISO-8601 timestamp (got {derived_at_str!r}). The freshness "
            f"check needs it."
        )

    # 3. derived_by — known generator (no silent widening).
    derived_by = sidecar.get("derived_by")
    if not isinstance(derived_by, str) or derived_by not in ALLOWED_DERIVED_BY:
        errors.append(
            f"{rocket.rocket_id}: sidecar.derived_by must be one of "
            f"{sorted(ALLOWED_DERIVED_BY)} (got {derived_by!r}). A new "
            f"generator needs ALLOWED_DERIVED_BY updated + a session note "
            f"(Rule #11 + #15)."
        )

    # 4. derived_from — non-empty list of paths that resolve to an existing
    #    file via one of three strategies (J-GS.VERIFY.F3 — both rocket-relative
    #    and repo-root-relative writers are supported; the gate must accept
    #    either form rather than guess which generator wrote the sidecar).
    derived_from = sidecar.get("derived_from")
    derived_from_paths: list[Path] = []
    if not isinstance(derived_from, list) or not derived_from:
        errors.append(
            f"{rocket.rocket_id}: sidecar.derived_from must be a non-empty "
            f"list of paths (got {derived_from!r})"
        )
    else:
        for entry in derived_from:
            if not isinstance(entry, str) or not entry.strip():
                errors.append(
                    f"{rocket.rocket_id}: sidecar.derived_from entry must be "
                    f"a non-empty string (got {entry!r})"
                )
                continue
            # Try three resolution strategies, in the order most likely to win:
            #   1. Rocket-relative  — `aero_coeffs.csv` next to the sidecar.
            #      This is the canonical form the J-GS.1.5 batch builder writes.
            #   2. Repo-root-relative — `web/public/data/rocket_models/<id>/aero_coeffs.csv`
            #      written by tools/gnc_design_campaign.py or any caller using
            #      `path.relative_to(REPO_ROOT)`.
            #   3. Absolute or CWD-relative — the entry already names the file
            #      directly (rare; mostly for sandbox-test sidecars).
            # Surfaces ALL tried paths in the diagnostic so the operator can
            # see the resolution attempts (Rule #13 fail-loud).
            stripped = entry.strip()
            candidates = [
                (rocket.rocket_dir / stripped),
                (REPO_ROOT / stripped),
                Path(stripped),
            ]
            resolved = next(
                (c.resolve() for c in candidates if c.is_file()),
                None,
            )
            if resolved is None:
                tried = ", ".join(str(c) for c in candidates)
                errors.append(
                    f"{rocket.rocket_id}: sidecar.derived_from path "
                    f"{entry!r} could not be resolved to an existing file "
                    f"(tried: {tried})"
                )
                continue
            derived_from_paths.append(resolved)

    # 5. Freshness — derived_at >= max(mtime of derived_from).
    # Skipped if any of (1)/(2)/(4) failed: the rocket already has a violation
    # and the freshness diagnostic would just add noise.
    if derived_at is not None and derived_from_paths and not errors:
        latest_src_mtime_s = max(p.stat().st_mtime for p in derived_from_paths)
        latest_src = _dt.datetime.fromtimestamp(latest_src_mtime_s, tz=_dt.timezone.utc)
        if derived_at < latest_src:
            stalest = max(
                derived_from_paths,
                key=lambda p: p.stat().st_mtime,
            )
            try:
                rel_stalest = stalest.relative_to(rocket.rocket_dir)
            except ValueError:
                rel_stalest = stalest
            errors.append(
                f"{rocket.rocket_id}: gain_table is STALE — derived_at="
                f"{derived_at.isoformat()} is older than newest derived_from "
                f"file ({rel_stalest} @ {latest_src.isoformat()}). Re-run the "
                f"generator: an aero / mass / config source has been edited "
                f"after the schedule was cached."
            )

    return errors


def run(catalog_root: Path) -> tuple[int, list[str]]:
    violations: list[str] = []
    checked = 0
    for rocket in iter_rockets_with_gain_table(catalog_root):
        checked += 1
        violations.extend(check_rocket(rocket))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_gain_table_derived.py",
        description=(
            "Verify every gain_table.json sidecar carries the Rule #18 "
            "derive-cache markers (derived=true + ISO derived_at + approved "
            "derived_by + non-empty existing derived_from) AND is not stale "
            "vs its derived_from sources. J-GS.2.5."
        ),
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode (default): exit 1 on any violation.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print violations but always exit 0.",
    )
    parser.add_argument(
        "--catalog-root", type=Path, default=None,
        help="Override the rocket catalog root. Used by tests.",
    )
    args = parser.parse_args(argv)

    catalog_root = (
        args.catalog_root.resolve()
        if args.catalog_root is not None
        else DEFAULT_CATALOG_ROOT
    )

    print(f"{_PREFIX} === gain_table derived gate (J-GS.2.5 / Rule #18) ===")
    print(f"{_PREFIX} catalog root: {catalog_root}")
    print(
        f"{_PREFIX} allowed derived_by: {sorted(ALLOWED_DERIVED_BY)}"
    )

    checked, violations = run(catalog_root)
    print(f"{_PREFIX} rockets with gain_table.json: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(
            f"{_PREFIX} \u2705 0 rockets to check (no gain_table.json sidecars "
            f"yet) — vacuous PASS (Rule #38 honest emptiness)"
        )
    else:
        print(
            f"{_PREFIX} \u2705 all {checked} rocket(s) carry valid derive-cache "
            f"markers + are fresh vs sources"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
