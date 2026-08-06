#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_silent_fallback_annotated.py — MOCK_DEBT silent_fallback hygiene gate.

J-R7.SILENT-FALLBACK-CLEANUP (2026-06-02). Locks the AGENTS.md §1 Rule #13
(Fail-Loud Discipline) + Rule #7 (Mock Debt Register) contract on the
silent_fallback class: every OPEN silent_fallback entry MUST carry an
explicit `remove_by_session` pointer (the specific future session that will
close it, OR `permanent` / `never` for by-design entries). Orphan entries
with `remove_by_session: ?` / empty / undefined fail this gate.

Why this matters: silent_fallback is the most dangerous MOCK_DEBT kind
because each one is a place where the code fails QUIETLY instead of
loudly. Per Rule #13: "every error exits via one of two paths only —
raise upward OR audit row + status=FAILED. Silent swallow is forbidden."
Each silent_fallback entry MUST therefore be either:

  (A) Closed as `permanent: true` (by-design graceful degradation with
      explicit `# allow-silent-except: <reason>` marker in the source,
      per the Rule #13 allow-list convention), OR
  (B) Open with a SPECIFIC remove_by_session pointer (e.g. `J-R7.10.6`,
      `J-R8.x`, `J-R4.9.x — review with real bridge HIL`) so the future
      session that closes it can be tracked.

What this gate REJECTS:
  * `remove_by_session: ?` — orphan, no owner / no plan
  * Missing `remove_by_session` field entirely
  * `remove_by_session: TBD` / `remove_by_session: <empty string>`
  * OPEN entries with no recognisable session id format

What this gate ACCEPTS:
  * `remove_by_session: J-RX.Y.Z` (standard session id)
  * `remove_by_session: J-RX.x` (cluster placeholder — accepts deferred work)
  * `remove_by_session: permanent — ...` / `remove_by_session: never — ...`
    (paired with status: closed + permanent: true via the sister gate
    `check_permanent_entries_closed.py`)
  * Closed entries (status: closed) — out of scope

Exits 0 on PASS, 1 on FAIL.

Usage:
    python3 tools/check_silent_fallback_annotated.py

@req SR-R7.13-SILENT-FALLBACK-HYGIENE-001
"""
from __future__ import annotations

import argparse
import re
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

# Recognise a session id at the START of remove_by_session value (the rest
# can be free-form "— review when X" prose). Matches J-RX.Y.Z, J-RX.x,
# J-GS.X.Y, J-AERO.CFD.x etc. Also accepts the by-design markers
# (permanent / never / by design) which delegate ownership to the sister
# hygiene gate (check_permanent_entries_closed.py).
_SESSION_ID_RE = re.compile(
    r"^\s*(?:"
    r"J-[A-Z0-9]+(?:[._-][A-Za-z0-9]+)*"   # standard session id format
    r"|permanent\b"                          # by-design marker — sister gate enforces
    r"|never\b"                              # same
    r"|by\s+design\b"                        # same
    r")",
    re.IGNORECASE,
)


@dataclass
class GateResult:
    passed: bool
    total_silent_fallback: int = 0
    closed_count: int = 0
    open_count: int = 0
    leaks: list[str] = field(default_factory=list)


def is_silent_fallback(entry: dict) -> bool:
    return entry.get("kind") == "silent_fallback"


def has_valid_remove_session(entry: dict) -> tuple[bool, str]:
    """Return (is_valid, reason). Valid = remove_by_session starts with a
    recognised session-id format OR a by-design marker."""
    rs = entry.get("remove_by_session", None)
    if rs is None:
        return False, "missing `remove_by_session` field entirely"
    rs_str = str(rs).strip()
    if not rs_str:
        return False, "`remove_by_session` is empty"
    if rs_str.lower() in ("?", "tbd", "todo", "unknown"):
        return False, f"`remove_by_session: {rs_str}` is an orphan placeholder"
    if _SESSION_ID_RE.match(rs_str):
        return True, f"valid session id / by-design marker: {rs_str[:50]!r}"
    return False, (
        f"`remove_by_session: {rs_str[:50]!r}` doesn't start with a "
        f"recognisable session id (J-X.Y.Z) or by-design marker "
        f"(permanent / never / by design)"
    )


def check_gate() -> GateResult:
    data = load_mock_debt(MOCK_DEBT, include_archive=True)
    entries = data.get("entries", [])

    result = GateResult(passed=True)

    for e in entries:
        if not isinstance(e, dict):
            continue
        if not is_silent_fallback(e):
            continue

        result.total_silent_fallback += 1

        status = str(e.get("status", "open")).lower()
        if status == "closed":
            result.closed_count += 1
            continue

        result.open_count += 1

        valid, reason = has_valid_remove_session(e)
        if not valid:
            result.leaks.append(
                f"{e.get('id', '?')}: {reason}"
            )
            result.passed = False

    return result


def print_report(result: GateResult) -> None:
    print("=" * 72)
    print("J-R7.SILENT-FALLBACK-CLEANUP gate: every OPEN silent_fallback has owner")
    print("=" * 72)
    print(f"MOCK_DEBT.yaml      : {MOCK_DEBT.relative_to(REPO_ROOT)}")
    print(f"silent_fallback     : {result.total_silent_fallback} total")
    print(f"  closed            : {result.closed_count}")
    print(f"  open              : {result.open_count}")
    print(f"Leaks               : {len(result.leaks)}")
    print()

    if result.leaks:
        print("FAIL — OPEN silent_fallback entries with invalid remove_by_session:")
        print()
        for leak in result.leaks:
            print(f"  ✗ {leak}")
        print()
        print("Fix each entry by setting an explicit `remove_by_session:` value:")
        print("    remove_by_session: J-RX.Y.Z (the specific future session)")
        print("  OR")
        print("    remove_by_session: J-RX.x (cluster placeholder — deferred work)")
        print("  OR (for by-design entries — also set status: closed + permanent: true)")
        print("    remove_by_session: permanent — <one-line reason this is by-design>")
        print()
        print("Rule #13 contract: every silent_fallback entry MUST have a clear")
        print("ownership path. Orphan entries (`?` / empty / TBD) leave Rule #13")
        print("violations untracked + the audit pipeline cannot route ownership.")

    print("=" * 72)
    print("RESULT:", "PASS" if result.passed else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "J-R7.SILENT-FALLBACK-CLEANUP — MOCK_DEBT silent_fallback hygiene gate. "
            "Enforces AGENTS.md Rule #13 + Rule #7: every OPEN silent_fallback "
            "entry MUST have an explicit `remove_by_session` pointer (session id "
            "or by-design marker) so the audit pipeline can route ownership."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args()

    if not MOCK_DEBT.is_file():
        print(f"ERROR: MOCK_DEBT.yaml missing at {MOCK_DEBT}", file=sys.stderr)
        return 2

    try:
        result = check_gate()
    except yaml.YAMLError as exc:
        print(f"ERROR: YAML parse failed: {exc}", file=sys.stderr)
        return 2

    print_report(result)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
