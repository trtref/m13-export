#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_rocket_ssot.py — Rocket Data SSOT drift gate (Session 3.C).

Enforces the Single-Source-of-Truth contract from
``docs/system/ROCKET_DATA_SSOT_PLAN.md`` § 4 (Bug #3) + §5.3.3:
every rocket spec the codebase consumes must live under

    web/public/data/rocket_models/<id>/

No source file (``.py``, ``.ts``, ``.vue``, ``.cpp``, ``.hpp``, ``.txt``,
``.cmake``, ``.yml``, ``.yaml``) may reference the three legacy roots that
Session 4 of the SSOT migration removed (2026-05-19):

    * ``data/rockets/``                       — duplicate, deleted in Session 4
    * ``data/fleet/``                         — duplicate, deleted in Session 4
    * ``6DOF_v4_pure/data/rocket_models/``    — legacy, deleted in Session 4

The ``ALLOWLIST_FILES`` and ``ALLOWLIST_DIRS`` constants below carry every
documented exception with a rationale. Each entry is a debt item that
shrinks at every subsequent session — when its target file is deleted or
rewritten, remove the corresponding line. The CI gate (see
``.github/workflows/test.yml``) calls this script in ``--check`` mode so
any regression is caught before merge.

Usage
-----

    python3 tools/check_rocket_ssot.py --check        # CI mode (exit 1 on violations)
    python3 tools/check_rocket_ssot.py --report       # verbose report
    python3 tools/check_rocket_ssot.py --allowlist=path/to/extra.txt
    python3 tools/check_rocket_ssot.py --base=/tmp/sandbox   # for tests

Output (CI mode)
----------------

    [check_rocket_ssot.py] === Rocket SSOT Drift Check ===
    [check_rocket_ssot.py] SSOT path: web/public/data/rocket_models/
    [check_rocket_ssot.py] Legacy paths (banned outside allowlist):
    [check_rocket_ssot.py]   - data/rockets/
    [check_rocket_ssot.py]   - data/fleet/
    [check_rocket_ssot.py]   - 6DOF_v4_pure/data/rocket_models/
    ...
    [check_rocket_ssot.py] ✅ No violations found

@req SR-DATA-SSOT-001 — single-source-of-truth enforcement for rocket specs
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# Configuration constants (visible to tests via ``from tools import check_rocket_ssot``)
# ---------------------------------------------------------------------------

# The canonical Single Source of Truth. Source files MAY (and should)
# reference this path; the SSOT path is never flagged as a violation.
SSOT_PATH = "web/public/data/rocket_models/"

# Legacy paths that Session 4 is scheduled to delete. Matched as literal
# substrings — the trailing slash prevents false positives against
# ``data/fleet_v2_reference.yaml`` (still in use) and ``data/golden/fleet/``
# (regenerated in Session 4, not directly read).
LEGACY_PATTERNS: tuple[str, ...] = (
    "data/rockets/",
    "data/fleet/",
    "6DOF_v4_pure/data/rocket_models/",
)

_LEGACY_RE = re.compile("|".join(re.escape(p) for p in LEGACY_PATTERNS))

# File extensions scanned. Matches the list documented in
# ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5.3.3 exactly so any drift
# between this gate and the plan triggers a doc review.
SCANNED_EXTENSIONS: frozenset[str] = frozenset({
    ".py", ".ts", ".vue", ".cpp", ".hpp",
    ".txt", ".cmake", ".yml", ".yaml",
})

# Directories never scanned — build artefacts, VCS bookkeeping, vendored
# third-party trees, language caches. Matching is done component-wise so
# any path with one of these segments anywhere in its ancestry is dropped.
SKIPPED_DIRS: frozenset[str] = frozenset({
    ".git", ".github-cache",
    "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis",
    ".venv", "venv", "env", ".tox",
    "build", "dist", "out", "target",
    ".cache", ".cursor",
})

# Directory-name prefixes that are also skipped (CMake out-of-source trees
# live in ``build-arm/``, ``build-host/``, ``build-cov/``, ``build-wasm/``,
# ``build-nucleo/``, ``build-pixhawk-host/``, ``build-fc-stub/`` — all
# listed in .gitignore under ``build-*/``). Keeping them out of the scan
# matches the gitignore contract and prevents thousands of generated
# CMakeFiles.txt + third-party _deps source files from masking real drift.
SKIPPED_DIR_PREFIXES: tuple[str, ...] = (
    "build-",
    "build_",
    ".cmake-",
)

# ---------------------------------------------------------------------------
# Allowlist — every documented exception with rationale.
#
# Each entry is a debt item. When the upstream session that owns the entry
# closes (deletes the file, rewrites it against the SSOT, etc.) the entry
# here must also be removed. The list is meant to shrink monotonically.
# ---------------------------------------------------------------------------

ALLOWLIST_FILES: dict[str, str] = {
    # --- The SSOT gate itself ---
    "tools/check_rocket_ssot.py":
        "This gate enumerates the banned legacy patterns in its own "
        "docstring + LEGACY_PATTERNS constant + ALLOWLIST entries.",

    # --- Session 2 supersession (replaces tools/yaml_to_json.py) ---
    "tools/regenerate_rocket_json.py":
        "Session 2 replacement for yaml_to_json.py — docstring documents "
        "the legacy origin of the YAML→JSON sidecar pipeline.",

    # --- Production source that retains historical comments ---
    "py_glue/m13_py/server/rockets.py":
        "SSOT loader — module docstring + provenance comments document the "
        "legacy origin. The loader itself targets web/public/data/rocket_models/ "
        "only (no fallback).",

    # --- Tests with documented historical references ---
    "py_glue/tests/test_taxonomy_data_coverage.py":
        "Narrative comments cite the legacy taxonomy origin; the test "
        "itself reads data/fleet_v2_reference.yaml (still in use).",
    "py_glue/tests/test_aero_override_e2e.py":
        "Single comment cites the legacy path for historical context; "
        "loader uses the SSOT.",
    "py_glue/tests/test_web_public_schema.py":
        "Schema gate — multi-stage roster comment cites the historical "
        "data/rockets/ origin of the audit baseline.",
    "py_glue/tests/test_fleet_runner_smoke.py":
        "Single comment cites the legacy data/rockets/ tree as 2026-05-19 "
        "migration provenance; ROCKETS_DIR itself uses the SSOT "
        "web/public/data/rocket_models/ (same case as the sibling fleet tests).",

    # --- Vue intentional backward-compat marker ---
    "web/src/views/stage4/AeroReportPanel.vue":
        "Intentional back-compat marker — older cached / replayed "
        "RunResponses may still embed /data/rockets/ paths and must still "
        "render a friendly label, so the marker array keeps the legacy "
        "prefix as the last fallback.",

    # --- CI workflow itself ---
    ".github/workflows/test.yml":
        "Workflow registers this very gate + the regenerate_rocket_json --check "
        "gate; the comment block lists the legacy patterns being enforced.",

    # --- Reference docs (only those in the scanned extension set: .yaml) ---
    "docs/system/SRS.yaml":
        "SRS narrative — historical SR coverage notes still cite the "
        "legacy data/fleet/ + data/rockets/ paths as migration provenance.",
    "docs/system/standards/aiaa_g077_vv_evidence.yaml":
        "Auto-generated V&V evidence — provenance fields cite the original "
        "data/fleet/<id>.yaml sources that were promoted to the SSOT.",

    # --- The SSOT gate test itself ---
    "py_glue/tests/test_rocket_ssot_gate.py":
        "The gate test fixtures intentionally reference data/rockets/ + "
        "data/fleet/ as banned patterns to verify the gate detects violations; "
        "those strings are test inputs, not real consumers.",
    "tools/tests/test_check_rocket_ssot.py":
        "This gate's own unit tests intentionally use legacy path fixtures "
        "to validate detection coverage; the references are synthetic inputs.",

    # --- Skipped-by-default parity test ---
    "py_glue/tests/test_fleet_loader_parity.py":
        "Requires the jihad_py compiled extension to import — collection "
        "errors out in CI without it, so the data/rockets/ references "
        "never execute. Spec §6.4 of ROCKET_DATA_SSOT_PLAN.md leaves this "
        "test as-is; a follow-up will either retire it or repoint it to "
        "the SSOT once the jihad_py build is wired into CI.",
}

# Directory-level allowlist. Any file whose POSIX path starts with one of
# the prefixes below is skipped wholesale — useful for data trees where
# every file legitimately mentions the legacy origin (provenance notes,
# index manifests, etc.).
ALLOWLIST_DIRS: dict[str, str] = {
    # The SSOT itself — provenance.notes inside the migrated YAMLs document
    # which legacy file each spec was promoted from. Those are data, not
    # source code.
    "web/public/data/rocket_models/":
        "SSOT data tree — provenance fields cite the legacy migration source.",
}


# ---------------------------------------------------------------------------
# Walk + match helpers
# ---------------------------------------------------------------------------

def _is_under_skipped_dir(rel_parts: tuple[str, ...]) -> bool:
    """True if any path component is in ``SKIPPED_DIRS`` or matches a prefix.

    Component matching keeps the check O(1) per path while still catching
    nested cases like ``embedded/build-arm/_deps/gtest/src/...``.
    """
    for part in rel_parts:
        if part in SKIPPED_DIRS:
            return True
        for prefix in SKIPPED_DIR_PREFIXES:
            if part.startswith(prefix):
                return True
    return False


def is_allowlisted(
    rel_path: str,
    files_allow: dict[str, str],
    dirs_allow: dict[str, str],
) -> tuple[bool, str | None]:
    """Resolve the allowlist for one POSIX-style relative path.

    Returns ``(True, reason)`` if the path matches a file entry exactly or
    falls under one of the directory prefixes; otherwise ``(False, None)``.
    """
    if rel_path in files_allow:
        return True, files_allow[rel_path]
    for prefix, reason in dirs_allow.items():
        if rel_path.startswith(prefix):
            return True, f"[dir:{prefix}] {reason}"
    return False, None


def walk_source_files(base: Path) -> Iterable[Path]:
    """Yield every scanned source file under ``base``.

    Honours ``SCANNED_EXTENSIONS`` and ``SKIPPED_DIRS``. Results are sorted
    so the report is deterministic across runs and OSes.
    """
    if not base.is_dir():
        raise FileNotFoundError(f"Scan base directory not found: {base}")

    hits: list[Path] = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(base).parts
        if _is_under_skipped_dir(rel_parts):
            continue
        if path.suffix not in SCANNED_EXTENSIONS:
            continue
        hits.append(path)
    hits.sort()
    yield from hits


def find_violations(
    base: Path,
    files_allow: dict[str, str],
    dirs_allow: dict[str, str],
) -> tuple[list[tuple[str, int, str]], int, int]:
    """Scan every non-allowlisted source file under ``base``.

    Returns ``(violations, scanned_count, skipped_count)`` where:

    * ``violations`` is a list of ``(rel_path, line_no, matched_pattern)``
      tuples — one per violation line (a single file may produce many
      entries when the legacy path appears more than once).
    * ``scanned_count`` is the number of files actually read.
    * ``skipped_count`` is the number of allowlisted files dropped before
      reading. Files filtered by extension or ``SKIPPED_DIRS`` are *not*
      counted in either total — they never reach the candidate set.
    """
    violations: list[tuple[str, int, str]] = []
    scanned = 0
    skipped = 0

    for path in walk_source_files(base):
        rel = path.relative_to(base).as_posix()
        allowed, _reason = is_allowlisted(rel, files_allow, dirs_allow)
        if allowed:
            skipped += 1
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = _LEGACY_RE.search(line)
            if match:
                violations.append((rel, lineno, match.group(0)))
    return violations, scanned, skipped


def _parse_extra_allowlist(path: Path) -> dict[str, str]:
    """Read an optional ``--allowlist=<file>`` plain-text list.

    Format: one entry per non-empty, non-comment line. Lines that end with
    ``/`` register a directory prefix; everything else registers a file
    path. The text after a ``#`` becomes the reason annotation.
    """
    extra: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "#" in line:
            entry, _, comment = line.partition("#")
            entry = entry.strip()
            reason = comment.strip() or "extra allowlist (no reason given)"
        else:
            entry = line
            reason = "extra allowlist (no reason given)"
        if entry:
            extra[entry] = reason
    return extra


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

_PREFIX = "[check_rocket_ssot.py]"


def _emit_header(
    files_allow: dict[str, str],
    dirs_allow: dict[str, str],
    scanned_total: int,
    skipped_total: int,
    report: bool,
) -> None:
    print(f"{_PREFIX} === Rocket SSOT Drift Check ===")
    print(f"{_PREFIX} SSOT path: {SSOT_PATH}")
    print(f"{_PREFIX} Legacy paths (banned outside allowlist):")
    for pat in LEGACY_PATTERNS:
        print(f"{_PREFIX}   - {pat}")
    print(_PREFIX)
    total_entries = len(files_allow) + len(dirs_allow)
    print(
        f"{_PREFIX} Allowlist ({total_entries} entries: "
        f"{len(files_allow)} files + {len(dirs_allow)} dirs)"
    )
    if report:
        for fpath, reason in sorted(files_allow.items()):
            print(f"{_PREFIX}   - {fpath}: {reason}")
        for prefix, reason in sorted(dirs_allow.items()):
            print(f"{_PREFIX}   - {prefix}*: {reason}")
    print(_PREFIX)
    print(
        f"{_PREFIX} Scanning {scanned_total} source files "
        f"({skipped_total} allowlisted, "
        f"extensions={sorted(SCANNED_EXTENSIONS)})..."
    )
    print(_PREFIX)


def _emit_violations(violations: list[tuple[str, int, str]]) -> None:
    print(f"{_PREFIX} \u274c VIOLATIONS DETECTED:")
    for rel, lineno, pat in violations:
        print(f"{_PREFIX}   - {rel}:{lineno} references {pat}")
    print(_PREFIX)
    print(f"{_PREFIX} To fix: replace path with {SSOT_PATH}<id>/")
    print(
        f"{_PREFIX} Or add to ALLOWLIST_FILES / ALLOWLIST_DIRS in "
        f"tools/check_rocket_ssot.py with justification."
    )


def _emit_clean(violations_count: int) -> None:
    if violations_count == 0:
        print(f"{_PREFIX} \u2705 No violations found")
    else:
        print(f"{_PREFIX} \u2705 {violations_count} violation(s) outside CI mode")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_rocket_ssot.py",
        description=(
            "Verify no source file references the legacy rocket-data paths. "
            "See docs/system/ROCKET_DATA_SSOT_PLAN.md §5.3.3."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="CI mode: exit 1 on any violation (default: report only).",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Verbose mode: dump the full allowlist before the scan.",
    )
    parser.add_argument(
        "--allowlist",
        type=Path,
        default=None,
        help=(
            "Optional plain-text file with extra allowlist entries "
            "(one per line; trailing slash = directory prefix; "
            "'#' starts a comment)."
        ),
    )
    parser.add_argument(
        "--base",
        type=Path,
        default=None,
        help=(
            "Override the scan root. Defaults to the repository root "
            "(parent of the tools/ directory). Used by tests."
        ),
    )
    args = parser.parse_args(argv)

    if args.base is not None:
        base = args.base.resolve()
    else:
        base = Path(__file__).resolve().parents[1]

    files_allow: dict[str, str] = dict(ALLOWLIST_FILES)
    dirs_allow: dict[str, str] = dict(ALLOWLIST_DIRS)
    if args.allowlist is not None:
        extras = _parse_extra_allowlist(args.allowlist.resolve())
        for key, reason in extras.items():
            if key.endswith("/"):
                dirs_allow[key] = reason
            else:
                files_allow[key] = reason

    violations, scanned, skipped = find_violations(base, files_allow, dirs_allow)

    _emit_header(files_allow, dirs_allow, scanned, skipped, args.report)

    if violations:
        _emit_violations(violations)
        return 1 if args.check else 0

    _emit_clean(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
