#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_permanent_entries_closed.py — MOCK_DEBT.yaml hygiene gate.

J-R7.13.2-HYGIENE (2026-06-02). Locks the AGENTS.md §1 Rule #7 (Mock Debt
Register) contract that says the register tracks OPEN debt — entries that
are by-design (their `remove_by_session` literally says `permanent ...` or
`never ...` or `by design`) MUST carry `status: closed` + `permanent: true`
so the audit counter doesn't inflate the OPEN count with non-debt items.

Before this gate landed, 24 by-design entries had `remove_by_session: permanent
...` / `never ...` but no `status: closed` annotation, so the audit pipeline
reported them as OPEN debt — overstating the OPEN count by 24 and burying
the actually-actionable entries.

The gate scans `docs/system/MOCK_DEBT.yaml` + fails if:
  * An entry's `remove_by_session` contains `permanent` / `never` / `by design`
    (case-insensitive substring match), AND
  * The entry does NOT carry `status: closed`, OR
  * The entry does NOT carry `permanent: true`

Exits 0 on PASS, 1 on FAIL. PASS prints a one-line summary. FAIL prints the
leaked entry ids + a pointer to the canonical pattern.

Usage:
    python3 tools/check_permanent_entries_closed.py

@req SR-R7.13.2-HYGIENE-001
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed; run `pip install pyyaml`.",
          file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parent.parent
MOCK_DEBT = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

# Sentinel substrings (case-insensitive) that mark an entry as by-design.
# Match by substring — operators commonly write things like "permanent —
# bool-return is the verified contract" or "never (by design)".
BY_DESIGN_MARKERS: tuple[str, ...] = (
    "permanent",
    "never",
    "by design",
)


@dataclass
class GateResult:
    passed: bool
    total_entries: int = 0
    permanent_count: int = 0
    leaks: list[str] = field(default_factory=list)


def is_by_design(entry: dict) -> bool:
    rs = str(entry.get("remove_by_session", "")).lower()
    return any(marker in rs for marker in BY_DESIGN_MARKERS)


def check_gate() -> GateResult:
    if not MOCK_DEBT.is_file():
        raise FileNotFoundError(f"MOCK_DEBT.yaml missing at {MOCK_DEBT}")

    data = load_mock_debt(MOCK_DEBT, include_archive=True)
    entries = data.get("entries", [])

    result = GateResult(passed=True, total_entries=len(entries))

    for e in entries:
        if not isinstance(e, dict):
            continue
        if not is_by_design(e):
            continue

        result.permanent_count += 1

        status = str(e.get("status", "open")).lower()
        permanent = e.get("permanent", False) is True

        if status != "closed":
            result.leaks.append(
                f"{e.get('id', '?')}: remove_by_session contains by-design "
                f"marker ({e.get('remove_by_session', '?')[:50]!r}) but "
                f"status={e.get('status', 'open')!r} (expected 'closed')"
            )
            result.passed = False
            continue

        if not permanent:
            result.leaks.append(
                f"{e.get('id', '?')}: status=closed but missing "
                f"`permanent: true` annotation (audit-tool drift hazard)"
            )
            result.passed = False

    return result


def print_report(result: GateResult) -> None:
    print("=" * 72)
    print("J-R7.13.2-HYGIENE gate: by-design MOCK_DEBT entries are properly closed")
    print("=" * 72)
    print(f"MOCK_DEBT.yaml : {MOCK_DEBT.relative_to(REPO_ROOT)}")
    print(f"Total entries  : {result.total_entries}")
    print(f"Permanent      : {result.permanent_count} entries flagged by-design")
    print(f"Leaks          : {len(result.leaks)}")
    print()

    if result.leaks:
        print("FAIL — by-design entries are missing the canonical closed+permanent annotation:")
        print()
        for leak in result.leaks:
            print(f"  ✗ {leak}")
        print()
        print("Fix each entry by adding (preserving the existing remove_by_session line):")
        print("    status: closed")
        print("    permanent: true")
        print("    closed_at: <YYYY-MM-DD>")
        print("    closed_by_session: <session-id> (<one-line reason>)")
        print()
        print("AGENTS.md §1 Rule #7: the register tracks OPEN debt. By-design")
        print("entries with `remove_by_session: permanent ...` / `never ...` /")
        print("`... by design` are NOT actual debt — they MUST carry status:")
        print("closed + permanent: true so the audit counter is accurate.")

    print("=" * 72)
    print("RESULT:", "PASS" if result.passed else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "J-R7.13.2-HYGIENE — MOCK_DEBT.yaml by-design entries hygiene gate. "
            "Locks the AGENTS.md Rule #7 contract that entries flagged "
            "`remove_by_session: permanent ...` / `never ...` / `... by design` "
            "carry `status: closed` + `permanent: true` so the audit counter "
            "doesn't inflate the OPEN-debt count with non-debt items."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args()

    try:
        result = check_gate()
    except (FileNotFoundError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print_report(result)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
