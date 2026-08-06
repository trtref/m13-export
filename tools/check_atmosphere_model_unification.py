#!/usr/bin/env python3
"""J-ATM-UNIFY Phase 6.6 — atmosphere-model unification grep gate.

Rule #108 single-source enforcement + Rule #15 root-cause guard: after the
atmosphere unification, NO flight controller, gain-scheduler, allocator or
design-time gain/q-bar computation may re-derive air density from the legacy
``1.225·exp(−h/8500)`` scale-height fit. The airframe flies against the
sealed ``AtmosphereModel`` profile table; every consumer must schedule
against the SAME density via ``derive_scheduler_air_data`` (C++) /
``atmosphere_lookup`` (Python).

This gate scans the scoped source directories for the scale-height scale
constant ``8500`` and fails on any occurrence that is NOT one of the three
DECLARED exceptions the plan explicitly retains (each with a registry
entry + honest regime declaration):

  1. ``core_cpp/include/jihad/gnc/scheduler_air_data.hpp`` — the ``valid==false``
     FALLBACK path for non-runner callers (offline tools, unit tests that
     hand-build a NavState). Registered as ``scheduler-air-data-isa``.
  2. ``core_cpp/src/gnc/scheduler_deprecation.cpp`` — the advisory
     recommendation gate (a 5× sanity bound, NOT a flight path — plan §4.7).
  3. ``core_cpp/src/design/ballistic_estimator.cpp`` — a design_only Rule #34
     estimate (NOT operator truth — plan §4.8).

Any NEW ``8500`` in the scoped scope means someone re-introduced a
controller-local atmosphere fit — the exact F108 divergence this gate
exists to prevent (Rule #59: the gate has its own test in
``py_glue/tests/test_check_atmosphere_model_unification.py``).

Usage:
    python3 tools/check_atmosphere_model_unification.py [--check] [--list]

Exit 0 = clean (only the declared exceptions present).
Exit 1 = an undeclared scale-height fit was found, OR a declared exception
         has disappeared (the allowlist is stale — update this gate).

@req SR-ATM-SSOT-001
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# The scale-height scale constant of the legacy exponential density fit.
# 8500 m is the effective barometric scale height the pre-unification
# controllers used; its presence in the scoped scope is the fingerprint of
# a controller-local atmosphere model (Rule #108 violation).
_SCALE_HEIGHT_TOKEN = re.compile(r"(?<![0-9.])8500(?:\.0+)?(?![0-9.])")

# Directories + files where a scale-height fit would mean a flight/design
# consumer re-modelling density instead of reading the sealed profile.
_SCOPED_PATHS = (
    "core_cpp/src/gnc",
    "core_cpp/include/jihad/gnc",
    "core_cpp/src/design",
    "py_glue/m13_py/server/controls_design.py",
    "py_glue/m13_py/server/propulsion_preview.py",
    "tools/dare_offline_runner.py",
    "tools/sdre_design.py",
    "tools/build_gain_schedule.py",
)

_SCANNED_SUFFIXES = {".cpp", ".hpp", ".h", ".cc", ".py"}

# Line-comment prefixes to strip before matching. The gate fires on ACTIVE
# code only: a comment that merely DESCRIBES the legacy exp(-h/8500) fit (as
# the deprecation header and the types.hpp docstring do) is documentation,
# not a controller-local atmosphere model. A numeric constant must appear in
# real code to be used, so stripping the comment tail is the correct
# semantics (a commented-out `= 8500;` is inert).
_COMMENT_PREFIXES = ("//", "#")


def _strip_comment(line: str) -> str:
    """Return the code portion of a line, dropping a // or # comment tail.

    Deliberately simple (no string-literal awareness): the only token this
    gate matches is a bare numeric constant, which never legitimately lives
    inside a string in the scoped sources. A block-comment ``/* ... */`` that
    opens and closes on one line is also neutralised by cutting at ``/*``.
    """
    cut = len(line)
    for marker in ("//", "/*", "#"):
        idx = line.find(marker)
        if idx != -1:
            cut = min(cut, idx)
    return line[:cut]

# The three DECLARED exceptions the plan retains. Keyed by repo-relative
# path; each carries the reason it is legitimate. Every entry MUST still
# contain the token (a vanished entry ⇒ stale gate ⇒ fail loudly, Rule #13).
_ALLOWLIST: dict[str, str] = {
    "core_cpp/include/jihad/gnc/scheduler_air_data.hpp": (
        "valid==false FALLBACK for non-runner callers "
        "(registry: scheduler-air-data-isa)"
    ),
    "core_cpp/src/gnc/scheduler_deprecation.cpp": (
        "advisory recommendation gate — 5x sanity bound, not a flight path "
        "(plan §4.7)"
    ),
    "core_cpp/src/design/ballistic_estimator.cpp": (
        "design_only Rule #34 estimate — not operator truth (plan §4.8)"
    ),
}


def _iter_scanned_files():
    for rel in _SCOPED_PATHS:
        p = REPO_ROOT / rel
        if p.is_file():
            if p.suffix in _SCANNED_SUFFIXES:
                yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix in _SCANNED_SUFFIXES:
                    yield f


def scan() -> tuple[list[tuple[str, int, str]], set[str]]:
    """Return (violations, seen_allowlisted_paths).

    A violation is a (rel_path, line_no, line_text) where the scale-height
    token appears in a file NOT on the allowlist.
    """
    violations: list[tuple[str, int, str]] = []
    seen_allowlisted: set[str] = set()
    for f in _iter_scanned_files():
        rel = f.relative_to(REPO_ROOT).as_posix()
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            if _SCALE_HEIGHT_TOKEN.search(_strip_comment(line)):
                if rel in _ALLOWLIST:
                    seen_allowlisted.add(rel)
                else:
                    violations.append((rel, i, line.strip()))
    return violations, seen_allowlisted


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--check", action="store_true",
        help="exit non-zero on any violation or stale allowlist (CI mode)",
    )
    ap.add_argument(
        "--list", action="store_true",
        help="print the declared exceptions and exit",
    )
    args = ap.parse_args()

    if args.list:
        print("Declared scale-height exceptions (Rule #108 allowlist):")
        for path, reason in _ALLOWLIST.items():
            print(f"  {path}\n      {reason}")
        return 0

    violations, seen = scan()

    # Stale-allowlist guard (Rule #13): a declared exception that no longer
    # contains the token means the code moved — the gate must be updated,
    # not silently pass.
    missing = sorted(set(_ALLOWLIST) - seen)

    if not violations and not missing:
        print(
            "atmosphere-model unification gate: clean — only the "
            f"{len(_ALLOWLIST)} declared scale-height exceptions present."
        )
        return 0

    if violations:
        print(
            "atmosphere-model unification gate: FAILED — undeclared "
            "scale-height density fit(s) found (Rule #108 F108):",
            file=sys.stderr,
        )
        for rel, line_no, text in violations:
            print(f"  {rel}:{line_no}: {text}", file=sys.stderr)
        print(
            "\nA flight/design consumer must read density from the sealed "
            "AtmosphereModel profile (derive_scheduler_air_data / "
            "atmosphere_lookup), NOT a controller-local exp(-h/8500) fit.\n"
            "If this is a legitimate new fallback, add it to _ALLOWLIST with "
            "a registry entry + honest regime declaration.",
            file=sys.stderr,
        )

    if missing:
        print(
            "atmosphere-model unification gate: FAILED — declared exception(s) "
            "no longer contain the scale-height token (stale allowlist):",
            file=sys.stderr,
        )
        for rel in missing:
            print(f"  {rel}", file=sys.stderr)
        print(
            "\nThe code moved — update _ALLOWLIST in this gate to match.",
            file=sys.stderr,
        )

    # Without --check the tool is still informative but non-fatal so it can
    # be run interactively; --check makes it a blocking CI gate.
    return 1 if args.check else 0


if __name__ == "__main__":
    raise SystemExit(main())
