#!/usr/bin/env python3
"""R7.3.4.X — Source Category Enforcement Tool (AGENTS.md Rule #6).

Scans every ``.cpp`` source file under ``core_cpp/src/`` and validates
that each file declares its category via a ``// CATEGORY: <label>``
header comment within the first ``MAX_HEADER_LINES`` lines.

Why this exists
---------------

AGENTS.md Rule #6 mandates source-set classification: every ``.cpp`` in
the flight binary must carry an explicit tag so the build can prove
that no ``design_only`` symbol leaks into the ARM ``.a`` library. This
is hidden fault class **F2** in the AGENTS.md taxonomy ("source-set
leak — design_only ships in flight"). Without an automated guard a
single inadvertent ``#include`` or constructor side-effect can drag a
design-time class into the cross-compiled image — exactly the
``dare.cpp`` bug that blocked the R7.3 chain for over a week.

The R7.3.3c session uncovered the live state:

  * **145** ``.cpp`` files exist under ``core_cpp/src/``
  * **0/145** carry a ``// CATEGORY:`` header today
  * The flight canary (``jihad_core_flight_pilot``) holds **6** of
    them — only that subset is currently audited on ARM via
    ``tools/check_arm_canary.sh``
  * ``design_only`` files (``covariance_homing.cpp``,
    ``stability_analyzer.cpp``, ``wasm_bindings.cpp``, …) **must
    not** ever appear in the flight image

Categories
----------

Three labels, each carrying a hard contract:

  ``flight_essential``
      Ships in every flight binary regardless of which controller /
      estimator / guidance the operator picks. Examples: quaternion
      math, pyro arming, EKF / WMM / lever-arm primitives, FDIR
      voting.

  ``flight_optional``
      Ships **only** when the mission selects the algorithm this TU
      implements. Examples: ``lqr_controller.cpp`` (active only when
      LQR is the chosen attitude controller), ``ekf15.cpp`` (active
      only when EKF15 is the chosen estimator), ``optimal_pn_guidance``.

  ``design_only``
      Never reaches the flight image. Examples: Monte-Carlo studio,
      stability analyzers, WASM bindings, the *legacy throwing*
      DARE wrapper (R7.3.4b will split ``dare.cpp`` so the noexcept
      kernel is ``flight_optional`` and the throwing wrapper is
      ``design_only``).

Header format
-------------

A category header is a line — anywhere in the first
``MAX_HEADER_LINES`` lines — matching::

    // CATEGORY: <flight_essential|flight_optional|design_only>

Whitespace around the marker is tolerated. The label is
case-sensitive and must be one of the three values above. Any other
label triggers an ``InvalidCategory`` failure (the tool prints the
exact bad value).

Three modes
-----------

  ``--check``    Exit non-zero if any source file is missing a valid
                 category. CI gate. Failing prints every offending
                 path so the developer knows exactly what to tag.

  ``--report``   Emit a JSON manifest of every file + its category to
                 stdout (or ``--output`` path). Useful for downstream
                 tools (R7.3.4b library split, ``<algo>.deps.yaml``
                 manifests).

  ``--missing``  Print only the paths that lack a category, one per
                 line. Useful for incremental migration scripts.

Exit codes
----------

  ``0`` — all scanned files carry a valid category (``--check`` /
          ``--report``) or no missing files found (``--missing``).
  ``1`` — at least one file is missing or carries an invalid
          category, OR the scan root does not exist.
  ``2`` — usage error (parse failure, contradictory flags, …).

Cross-references
----------------

  * ``AGENTS.md`` §1 Rule #6 — source-set classification mandate.
  * ``docs/system/SOURCE_CATEGORIES.md`` — the human-readable policy
    that this tool enforces mechanically.
  * ``tools/check_arm_canary.sh`` — companion CI gate that proves no
    forbidden host-only symbols leak into the canary ``.a``.
  * ``PENDING_PLAN.md`` §P1c → J-R7.3.4.X — the session that ships
    this tool.

@req SR-RULE6-001
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

# ---------------------------------------------------------------------------
# Constants — the public contract this tool enforces.
# ---------------------------------------------------------------------------

#: Inspect at most this many lines from the top of each source/header.
#: 60 leaves comfortable room for the existing SPDX + copyright + file
#: docstring blocks. The 2026-06-06 audit on ``core_cpp/include/jihad/``
#: found that the richest flight headers have multi-paragraph design
#: rationale blocks reaching ~40 lines before ``#pragma once``
#: (``nav/mhe.hpp`` is the canonical example at ~34 lines, ``nav/imm.hpp``
#: at ~38 lines, ``sim/closed_loop_runner.hpp`` at ~50 lines). The
#: original ``30`` budget (sized for the 2026-03 ``.cpp``-only scope)
#: would force the CATEGORY tag to sit ABOVE the rationale block, which
#: pushes it OUTSIDE the SPDX → @req → path canonical order the headers
#: already follow. Raising the budget keeps the CATEGORY tag inside the
#: header block where readers and reviewers expect it.
MAX_HEADER_LINES: int = 60

#: The three legal category tokens. Order is significant for
#: deterministic JSON output (insertion-ordered dict in --report).
VALID_CATEGORIES: tuple[str, ...] = (
    "flight_essential",
    "flight_optional",
    "design_only",
)

#: Anchors of the scan. We scan every ``.cpp`` under the first and every
#: ``.hpp`` / ``.h`` under the second. Two anchors instead of one closes
#: the AGENTS.md Rule #61 "founding-instance-only scope" gap discovered
#: in the 2026-06-06 ``core_cpp/include/jihad`` deep inspection:
#:
#:   * Rule #6 (Source-Set Classification) was originally founded on
#:     ``.cpp`` files in R7.3.4.X because the canary use-case ("does
#:     ``design_only`` symbol leak into the ARM ``.a``?") only needs
#:     the ``.cpp`` translation units to be tagged.
#:   * Rule #22 (Maintainability Discipline) explicitly extends the
#:     contract to ``.hpp`` files in DAL ≥ B (header-comment block:
#:     SPDX + path + ``// @req SR-`` + ``// CATEGORY:``).
#:   * The 2026-06-06 audit found 170/257 headers under
#:     ``core_cpp/include/jihad/`` without a CATEGORY tag — every
#:     header consumed by the flight binary was an implicit
#:     ``flight_essential`` but the gate never enforced it.
#:
#: Adding ``include/`` to the scan turns the implicit contract into a
#: machine-checked one without breaking any existing ``.cpp`` callers
#: (legacy single-anchor invocations are still supported via the
#: ``DEFAULT_SCAN_ROOT`` alias).
DEFAULT_SCAN_ROOT: str = "core_cpp/src"
DEFAULT_SCAN_ROOTS: tuple[str, ...] = (
    "core_cpp/src",
    "core_cpp/include/jihad",
    # J-AUDIT-GREEN (2026-07-04): the founding audit found 9/421 embedded
    # files tagged — Rule #61 scope gap (Rule #6 was enforced on core_cpp
    # only while the flight binary is BUILT from embedded/). embedded/ is
    # a MIXED root: chip drivers ship .hpp next to .cpp, so both
    # extensions are scanned (see _extensions_for). Vendored trees
    # (_deps/) are pruned in discover_sources.
    "embedded",
)

#: Roots that carry BOTH sources and headers side-by-side (no /include/
#: split). Scanned with the union of the extension sets.
_MIXED_ROOTS: tuple[str, ...] = ("embedded",)

#: Directory names pruned from every scan (vendored / generated trees).
_PRUNED_DIR_NAMES: tuple[str, ...] = ("_deps",)

#: File-extensions to scan per anchor. ``.cpp`` for source roots,
#: ``.hpp`` / ``.h`` for header roots. The discriminator is a simple
#: prefix match — any path whose POSIX form contains ``/include/`` is
#: treated as a header anchor.
_HEADER_EXTENSIONS: tuple[str, ...] = (".hpp", ".h")
_SOURCE_EXTENSIONS: tuple[str, ...] = (".cpp",)

#: Pattern that matches a category header line. Anchored to the start
#: of the line (after optional whitespace) so ``// foo CATEGORY: bar``
#: in a middle-of-file comment is correctly ignored.
_CATEGORY_RE = re.compile(
    r"^\s*//\s*CATEGORY\s*:\s*([A-Za-z_]+)\s*$",
    re.IGNORECASE,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _display_path(path: Path, scan_root: Path) -> str:
    """Render ``path`` for human + JSON output.

    Prefers repo-relative POSIX (so CI logs and JSON reports stay
    portable across machines), and falls back to scan-root-relative
    when the file lives outside the repo (the case in unit tests,
    where ``scan_root`` is a ``tmp_path``). Absolute paths leak the
    runner's filesystem layout into report artifacts and are a last
    resort.
    """
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        try:
            return path.relative_to(scan_root).as_posix()
        except ValueError:
            return path.as_posix()


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ScanRecord:
    """Outcome of inspecting a single source file."""

    path: Path
    category: Optional[str]  # one of VALID_CATEGORIES, or None
    invalid_token: Optional[str]  # the bad value if it parsed but isn't legal
    line_no: Optional[int]  # 1-indexed line where the header was found

    @property
    def has_valid_category(self) -> bool:
        return self.category is not None and self.invalid_token is None

    @property
    def is_missing(self) -> bool:
        return self.category is None and self.invalid_token is None


@dataclass
class ScanResult:
    """Aggregate outcome of scanning a directory tree."""

    records: list[ScanRecord] = field(default_factory=list)
    scan_root: Path = field(default_factory=Path)

    @property
    def missing(self) -> list[ScanRecord]:
        return [r for r in self.records if r.is_missing]

    @property
    def invalid(self) -> list[ScanRecord]:
        return [r for r in self.records if r.invalid_token is not None]

    @property
    def valid(self) -> list[ScanRecord]:
        return [r for r in self.records if r.has_valid_category]

    @property
    def total(self) -> int:
        return len(self.records)


# ---------------------------------------------------------------------------
# Core scanner
# ---------------------------------------------------------------------------
def parse_category_header(text: str) -> tuple[Optional[str], Optional[str], Optional[int]]:
    """Inspect ``text`` for a category header line.

    Returns ``(category, invalid_token, line_no)``:

      * On a valid header: ``("flight_essential", None, 7)`` etc.
      * On a malformed but parsed token: ``(None, "flight_unknown", 7)``.
      * On no header at all: ``(None, None, None)``.

    Only the first ``MAX_HEADER_LINES`` lines are scanned — a category
    declaration buried 200 lines into a file is not a contract.
    """
    for line_no, line in enumerate(text.splitlines()[:MAX_HEADER_LINES], start=1):
        match = _CATEGORY_RE.match(line)
        if not match:
            continue
        token = match.group(1)
        if token in VALID_CATEGORIES:
            return token, None, line_no
        return None, token, line_no
    return None, None, None


def scan_file(path: Path) -> ScanRecord:
    """Inspect a single ``.cpp`` file and produce a :class:`ScanRecord`.

    Read errors (permission, encoding, …) are surfaced as missing
    categories — the operator should fix the file regardless.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ScanRecord(path=path, category=None, invalid_token=None, line_no=None)
    category, invalid, line_no = parse_category_header(text)
    return ScanRecord(
        path=path,
        category=category,
        invalid_token=invalid,
        line_no=line_no,
    )


def _extensions_for(scan_root: Path) -> tuple[str, ...]:
    """Return the file extensions to scan for the given anchor.

    Anchors that contain ``/include/`` in their POSIX form are header
    roots and we scan ``.hpp`` + ``.h``. Mixed roots (``embedded`` — chip
    drivers keep .hpp next to .cpp) scan the union. Everything else is
    treated as a source root and we scan ``.cpp``. The decision is
    intentional and aligned with the AGENTS.md scope split (Rule #6 for
    ``.cpp``, Rule #22 for ``.hpp``).
    """
    posix = scan_root.as_posix()
    if posix.rstrip("/").endswith(tuple(_MIXED_ROOTS)):
        return _SOURCE_EXTENSIONS + _HEADER_EXTENSIONS
    if "/include/" in posix or posix.endswith("/include"):
        return _HEADER_EXTENSIONS
    return _SOURCE_EXTENSIONS


def discover_sources(scan_root: Path) -> list[Path]:
    """Return every source/header file under ``scan_root``.

    Sorted by repo-relative POSIX path so JSON reports and CI failure
    messages stay byte-stable across machines / filesystems. The set of
    extensions depends on the anchor (see :func:`_extensions_for`).
    """
    if not scan_root.is_dir():
        return []
    extensions = _extensions_for(scan_root)
    matches: list[Path] = []
    for ext in extensions:
        matches.extend(scan_root.rglob(f"*{ext}"))
    # Prune vendored / generated trees (e.g. embedded/_deps — FetchContent
    # checkouts — and any build*/ output dir with CMake compiler-id junk).
    matches = [
        p for p in matches
        if not any(
            part in _PRUNED_DIR_NAMES or part.startswith("build")
            for part in p.parts
        )
    ]
    return sorted(matches, key=lambda p: p.as_posix())


def scan_tree(scan_root: Path) -> ScanResult:
    """Inspect every source/header under ``scan_root`` and aggregate."""
    sources = discover_sources(scan_root)
    records = [scan_file(p) for p in sources]
    return ScanResult(records=records, scan_root=scan_root)


def scan_trees(scan_roots: list[Path]) -> ScanResult:
    """Inspect multiple anchors and merge into a single ScanResult.

    The merged ``scan_root`` is the first anchor (used for the human-
    readable error header); per-record paths stay absolute so the
    display helper resolves each against the correct anchor.
    """
    if not scan_roots:
        return ScanResult(records=[], scan_root=Path())
    records: list[ScanRecord] = []
    seen: set[Path] = set()
    for root in scan_roots:
        for rec in scan_tree(root).records:
            if rec.path in seen:
                continue
            seen.add(rec.path)
            records.append(rec)
    records.sort(key=lambda r: r.path.as_posix())
    return ScanResult(records=records, scan_root=scan_roots[0])


# ---------------------------------------------------------------------------
# Reporters
# ---------------------------------------------------------------------------
def format_missing_report(result: ScanResult) -> str:
    """Human-readable error message for ``--check`` failures."""
    lines: list[str] = []
    scan_root = result.scan_root
    scan_root_display = _display_path(scan_root, scan_root) or scan_root.as_posix()
    if result.missing:
        lines.append(
            f"❌ {len(result.missing)} file(s) missing `// CATEGORY:` header "
            f"(scan root: {scan_root_display}):"
        )
        for record in result.missing:
            lines.append(f"  - {_display_path(record.path, scan_root)}")
    if result.invalid:
        if lines:
            lines.append("")
        lines.append(
            f"❌ {len(result.invalid)} file(s) carry an invalid category "
            f"(must be one of {VALID_CATEGORIES}):"
        )
        for record in result.invalid:
            rel = _display_path(record.path, scan_root)
            lines.append(
                f"  - {rel}:{record.line_no} → "
                f"`// CATEGORY: {record.invalid_token}` (unknown token)"
            )
    if lines:
        lines.append("")
        lines.append(
            "Fix by adding (or correcting) a header comment in the first "
            f"{MAX_HEADER_LINES} lines of each file:"
        )
        lines.append("    // CATEGORY: flight_essential   (always ships)")
        lines.append("    // CATEGORY: flight_optional    (ships when its algorithm is selected)")
        lines.append("    // CATEGORY: design_only        (never ships to flight)")
        lines.append("")
        lines.append("See docs/system/SOURCE_CATEGORIES.md for the policy.")
    return "\n".join(lines)


def build_report_payload(result: ScanResult) -> dict:
    """Build the JSON document emitted by ``--report``.

    Schema (v1)::

        {
          "schema_version": 1,
          "scan_root": "core_cpp/src",
          "total": 145,
          "by_category": {
            "flight_essential": 19,
            "flight_optional":  5,
            "design_only":      3,
            "missing":         118
          },
          "files": [
            {
              "path": "core_cpp/src/gnc/types.cpp",
              "category": "flight_essential",
              "line": 4
            },
            ...
          ]
        }
    """
    by_category: dict[str, int] = {label: 0 for label in VALID_CATEGORIES}
    by_category["missing"] = 0
    by_category["invalid"] = 0

    scan_root = result.scan_root
    files: list[dict] = []
    for record in result.records:
        rel = _display_path(record.path, scan_root)
        if record.has_valid_category:
            assert record.category is not None  # for the type checker
            by_category[record.category] += 1
            files.append(
                {
                    "path": rel,
                    "category": record.category,
                    "line": record.line_no,
                }
            )
        elif record.invalid_token is not None:
            by_category["invalid"] += 1
            files.append(
                {
                    "path": rel,
                    "category": None,
                    "invalid_token": record.invalid_token,
                    "line": record.line_no,
                }
            )
        else:
            by_category["missing"] += 1
            files.append(
                {
                    "path": rel,
                    "category": None,
                }
            )

    return {
        "schema_version": 1,
        "scan_root": _display_path(scan_root, scan_root) or scan_root.as_posix(),
        "total": result.total,
        "by_category": by_category,
        "files": files,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _resolve_scan_root(raw: Optional[str]) -> Path:
    """Resolve a single ``--scan-root`` against repo root (or absolute path).

    Preserved for backward compat with existing single-root invocations.
    New CLI uses :func:`_resolve_scan_roots` to support a list of anchors.
    """
    if raw is None:
        return (REPO_ROOT / DEFAULT_SCAN_ROOT).resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (REPO_ROOT / candidate).resolve()
    return candidate


def _resolve_scan_roots(raw_list: Optional[Sequence[str]]) -> list[Path]:
    """Resolve one-or-more ``--scan-root`` arguments against repo root.

    When ``raw_list`` is empty / None we expand to the two default
    anchors (sources + headers) so the gate enforces the full Rule
    #6 + Rule #22 scope by default. Explicit ``--scan-root`` arguments
    (each one a separate flag) override the defaults.
    """
    if not raw_list:
        return [(REPO_ROOT / r).resolve() for r in DEFAULT_SCAN_ROOTS]
    out: list[Path] = []
    for raw in raw_list:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = (REPO_ROOT / candidate).resolve()
        out.append(candidate)
    return out


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="source_category_check",
        description=(
            "Enforce AGENTS.md Rule #6 (sources) + Rule #22 (headers) — "
            "every .cpp under core_cpp/src/ AND every .hpp/.h under "
            "core_cpp/include/jihad/ must carry a `// CATEGORY:` header."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if any source/header is missing a category (CI gate).",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="Emit a JSON manifest of every file + its category.",
    )
    mode.add_argument(
        "--missing",
        action="store_true",
        help="Print only the paths missing a category, one per line.",
    )
    parser.add_argument(
        "--scan-root",
        action="append",
        default=None,
        help=(
            f"Directory to scan recursively. May be passed multiple times. "
            f"Defaults: {', '.join(DEFAULT_SCAN_ROOTS)}"
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Write --report JSON to this path instead of stdout.",
    )
    return parser.parse_args(argv)


def _emit_report(result: ScanResult, output_path: Optional[str]) -> None:
    payload = build_report_payload(result)
    serialised = json.dumps(payload, indent=2, sort_keys=False) + "\n"
    if output_path is None:
        sys.stdout.write(serialised)
        return
    target = Path(output_path)
    if not target.is_absolute():
        target = REPO_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(serialised, encoding="utf-8")


def _emit_missing(result: ScanResult) -> None:
    for record in result.missing:
        sys.stdout.write(_display_path(record.path, result.scan_root) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    scan_roots = _resolve_scan_roots(args.scan_root)
    for root in scan_roots:
        if not root.is_dir():
            sys.stderr.write(
                f"error: scan root does not exist or is not a directory: "
                f"{root}\n"
            )
            return 1

    result = scan_trees(scan_roots)

    if args.check:
        if result.missing or result.invalid:
            sys.stderr.write(format_missing_report(result) + "\n")
            return 1
        roots_display = ", ".join(_display_path(r, r) or r.as_posix() for r in scan_roots)
        sys.stdout.write(
            f"✅ All {result.total} file(s) under "
            f"{roots_display} carry a valid category.\n"
        )
        return 0

    if args.report:
        _emit_report(result, args.output)
        return 0

    if args.missing:
        _emit_missing(result)
        return 0

    # argparse `required=True` on the mode group makes this unreachable.
    return 2


if __name__ == "__main__":  # pragma: no cover — exercised via subprocess in tests
    raise SystemExit(main())
