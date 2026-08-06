#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/build_catalog_manifest.py — Rule #68 manifest generator.

Walks ``web/public/data/rocket_models/`` and writes
``catalog_manifest.json`` with a SHA-256 fingerprint for every regular
file under every rocket folder. The output is deterministic
(``sort_keys=True`` + ``indent=2``) so a re-run on an unchanged
catalog gives a byte-identical file — the contract the CI gate
``tools/check_catalog_integrity.py`` leans on.

Usage
-----

    python3 tools/build_catalog_manifest.py --write
        Regenerate the on-disk manifest.

    python3 tools/build_catalog_manifest.py --report
        Print the computed manifest without writing — useful for diff
        previews before regeneration.

    python3 tools/build_catalog_manifest.py --check
        Compute + compare against the on-disk manifest. Exit 1 on any
        drift (mirrors ``check_catalog_integrity.py`` for CI symmetry).

Provenance fields (Rule #42 envs, optional)
-------------------------------------------

  * ``JIHAD_GIT_SHA`` — stamped into ``generated_from_git_sha`` so an
    auditor can correlate a deployed manifest with a specific commit.
  * ``JIHAD_CATALOG_PATH`` — point the walker at an alternative catalog
    root (test isolation).
  * ``JIHAD_CATALOG_MANIFEST_PATH`` — override the on-disk manifest
    location (test isolation).

The hashing primitive lives in
``py_glue/m13_py/server/catalog_integrity.py`` — this tool is a
deliberately thin wrapper so the runtime verifier + CI gate + this
builder are byte-identical (Rule #23 Reusability).
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Load the hashing SSOT directly. Importing ``m13_py.server`` executes the
# FastAPI package initializer and therefore loads the native flight module,
# which violates this tool's documented pre-deploy/no-app dependency contract.
# A catalog manifest must remain buildable even when the native ABI is absent
# or a flight registry is intentionally fail-loud during development.
_INTEGRITY_PATH = REPO_ROOT / "py_glue/m13_py/server/catalog_integrity.py"
_INTEGRITY_SPEC = importlib.util.spec_from_file_location(
    "_catalog_integrity_standalone", _INTEGRITY_PATH
)
if _INTEGRITY_SPEC is None or _INTEGRITY_SPEC.loader is None:
    raise RuntimeError(f"cannot load catalog integrity module: {_INTEGRITY_PATH}")
_integrity = importlib.util.module_from_spec(_INTEGRITY_SPEC)
sys.modules[_INTEGRITY_SPEC.name] = _integrity
_INTEGRITY_SPEC.loader.exec_module(_integrity)

CatalogManifest = _integrity.CatalogManifest
catalog_manifest_path = _integrity.catalog_manifest_path
catalog_root = _integrity.catalog_root
compute_catalog_manifest = _integrity.compute_catalog_manifest
load_manifest = _integrity.load_manifest
verify_catalog_against_manifest = _integrity.verify_catalog_against_manifest
write_manifest = _integrity.write_manifest


def _stamp_provenance(m: CatalogManifest) -> CatalogManifest:
    """Add `generated_at` + `generated_from_git_sha` to the manifest.

    Wall-clock timestamp is intentional here (NOT a Rule #20 violation):
    the manifest is a CI artefact, not flight code. The git SHA pulls
    from `JIHAD_GIT_SHA` when set; absent in dev shells, populated by
    `git rev-parse HEAD` in CI."""
    return CatalogManifest(
        schema_version=m.schema_version,
        rockets=m.rockets,
        catalog_root_sha256=m.catalog_root_sha256,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        generated_from_git_sha=os.environ.get("JIHAD_GIT_SHA"),
    )


def _print_report(m: CatalogManifest) -> None:
    print(f"[build_catalog_manifest.py] catalog root: {catalog_root()}")
    print(f"[build_catalog_manifest.py] manifest path: {catalog_manifest_path()}")
    print(f"[build_catalog_manifest.py] schema_version: {m.schema_version}")
    print(f"[build_catalog_manifest.py] rockets: {len(m.rockets)}")
    print(f"[build_catalog_manifest.py] catalog_root_sha256: {m.catalog_root_sha256}")
    total_files = sum(r.file_count for r in m.rockets.values())
    total_bytes = sum(r.total_bytes for r in m.rockets.values())
    print(
        f"[build_catalog_manifest.py] total files: {total_files} "
        f"({total_bytes:,} bytes)"
    )
    print(f"[build_catalog_manifest.py] per-rocket fingerprints:")
    for rid, r in sorted(m.rockets.items()):
        print(
            f"  {rid:40s} {r.root_sha256}  "
            f"({r.file_count} file(s), {r.total_bytes:,} bytes)"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true", help="regenerate the manifest on disk")
    g.add_argument("--report", action="store_true", help="print without writing")
    g.add_argument("--check", action="store_true", help="exit 1 on drift")
    args = parser.parse_args(argv)

    root = catalog_root()
    if not root.is_dir():
        print(
            f"[build_catalog_manifest.py] FAIL: catalog root not found at {root}",
            file=sys.stderr,
        )
        return 2

    fresh = _stamp_provenance(compute_catalog_manifest(root))

    if args.report:
        _print_report(fresh)
        return 0

    if args.write:
        out = write_manifest(fresh)
        print(f"[build_catalog_manifest.py] wrote {out}")
        print(f"[build_catalog_manifest.py] catalog_root_sha256: {fresh.catalog_root_sha256}")
        print(f"[build_catalog_manifest.py] rockets: {len(fresh.rockets)}")
        return 0

    # --check: compare against on-disk manifest
    try:
        existing = load_manifest()
    except FileNotFoundError as exc:
        print(
            f"[build_catalog_manifest.py] FAIL: {exc}\n"
            f"  Run `python3 tools/build_catalog_manifest.py --write` to seed.",
            file=sys.stderr,
        )
        return 1
    drift = verify_catalog_against_manifest(existing, root)
    if not drift:
        print(
            f"[build_catalog_manifest.py] OK — catalog matches manifest "
            f"({len(existing.rockets)} rockets, "
            f"catalog_root_sha256={existing.catalog_root_sha256[:16]}…)"
        )
        return 0
    print(
        f"[build_catalog_manifest.py] FAIL — {len(drift)} file(s) drifted:",
        file=sys.stderr,
    )
    for d in drift[:20]:
        e = (d.expected_sha256 or "—")[:16]
        a = (d.actual_sha256 or "—")[:16]
        print(
            f"  [{d.change_kind:>8s}] {d.rocket_id}/{d.path}  "
            f"expected={e}…  actual={a}…",
            file=sys.stderr,
        )
    if len(drift) > 20:
        print(f"  … +{len(drift) - 20} more", file=sys.stderr)
    print(
        "\n  Resolve with `python3 tools/build_catalog_manifest.py --write` "
        "AFTER reviewing the diff (Rule #68 — tampering must be intentional).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
