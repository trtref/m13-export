#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_catalog_integrity.py — Rule #68 CI gate.

Verifies that ``web/public/data/rocket_models/catalog_manifest.json``
matches the SHA-256 fingerprint of every catalog file on disk. Any
mismatch — file modified, added, or removed since the manifest was
last regenerated — fails the build.

This is the public CI surface; the actual logic lives in
``py_glue/m13_py/server/catalog_integrity.py`` so the runtime
verifier in ``vehicles.py`` + the manifest builder in
``tools/build_catalog_manifest.py`` use the same algorithm
(Rule #23 Reusability — one byte-for-byte truth, three call sites).

Usage
-----

    python3 tools/check_catalog_integrity.py --check
        Exit 1 on any drift (CI mode).

    python3 tools/check_catalog_integrity.py --report
        Print drift details without an exit code (advisory).

Failure modes
-------------

  * **manifest missing** — exit 2 with the resolve hint
    (``--write`` the manifest first). Distinct from drift so CI logs
    surface "set up your repo" vs "you tampered" differently.
  * **drift detected** — exit 1 with per-file diff (≤ 20 entries shown,
    rest summarised). Each row carries the rocket id, file path,
    change kind, and the first 16 hex chars of expected + actual SHA.

The gate is BLOCKING — Rule #68 enforces tampering detection at the
PR boundary so a malicious / accidental edit between CI runs cannot
reach a deployed catalog without a matching manifest regeneration
(which carries its own diff for human review).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

from m13_py.server.catalog_integrity import (  # noqa: E402
    CatalogManifestMissingError,
    catalog_manifest_path,
    catalog_root,
    load_manifest,
    verify_catalog_against_manifest,
)


def _format_drift_line(d) -> str:
    e = (d.expected_sha256 or "—")[:16]
    a = (d.actual_sha256 or "—")[:16]
    return (
        f"  [{d.change_kind:>8s}] {d.rocket_id}/{d.path}  "
        f"expected={e}…  actual={a}…"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="CI mode: exit 1 on drift")
    g.add_argument("--report", action="store_true", help="print drift without failing")
    args = parser.parse_args(argv)

    try:
        manifest = load_manifest()
    except CatalogManifestMissingError as exc:
        msg = (
            f"[check_catalog_integrity.py] FAIL: {exc}\n"
            f"  Resolve: `python3 tools/build_catalog_manifest.py --write`\n"
            f"  Rule #68 (Source-of-Truth Integrity) requires a sealed "
            f"manifest at {catalog_manifest_path()}."
        )
        print(msg, file=sys.stderr)
        return 2

    root = catalog_root()
    if not root.is_dir():
        print(
            f"[check_catalog_integrity.py] FAIL: catalog root not found at {root}",
            file=sys.stderr,
        )
        return 2

    drift = verify_catalog_against_manifest(manifest, root)
    if not drift:
        print(
            f"[check_catalog_integrity.py] OK — catalog matches manifest "
            f"({len(manifest.rockets)} rockets, "
            f"catalog_root_sha256={manifest.catalog_root_sha256[:16]}…)"
        )
        return 0

    out = sys.stderr if args.check else sys.stdout
    print(
        f"[check_catalog_integrity.py] {len(drift)} file(s) drifted from manifest:",
        file=out,
    )
    for d in drift[:20]:
        print(_format_drift_line(d), file=out)
    if len(drift) > 20:
        print(f"  … +{len(drift) - 20} more", file=out)

    if args.report:
        return 0

    # --check mode
    print(
        "\n  Rule #68 (Source-of-Truth Integrity) blocks: a catalog change "
        "that bypassed the manifest regenerator.\n"
        "  Resolve with `python3 tools/build_catalog_manifest.py --write` "
        "AFTER reviewing the diff above (and reverting any unintended edits).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
