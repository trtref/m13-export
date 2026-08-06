"""J-R7.RULE81 — Debounced-Flush Drainage Discipline CI gate.

D-MIS-3 closure. Pre-fix `useSimulationScenarioStore.flush()` (and the
identical pattern on `useVehicleStore.flush()`) returned `true`
immediately when an earlier PATCH was still in flight, dropping any
debounced typing on the floor + letting the Sign workflow seal bytes
the operator never saw. The fix tracks the in-flight PATCH as a
Promise + recursively drains any `pendingFlush` that lands mid-await,
with a `MAX_FLUSH_DRAIN_DEPTH` cap to bound the worst case.

This gate enforces the post-fix shape on every Vue/Pinia store that
combines a debounced `flush()` with a side-effect action (sign / lock
/ release). The contract has four code-level signals every compliant
store must carry:

  1. `inFlightPromise: Promise<...> | null` (NOT `inFlight: boolean`).
  2. `MAX_FLUSH_DRAIN_DEPTH` named constant with value `8`.
  3. A `_depth >= MAX_FLUSH_DRAIN_DEPTH` cap check in `flush()`.
  4. The fail-loud message "Too many in-flight edits" (verbatim) in
     the cap branch so the operator sees an actionable error rather
     than a silent stall (Rule #13).

The scan covers `web/src/stores/use*Store.ts`. Stores that don't
combine debounce + side-effect (gnc validation debouncer, scenario
playback, etc.) are exempt via `DEBOUNCED_FLUSH_ALLOW_LIST.yaml`.

Exit codes:
  0 — all in-scope stores honour the Rule #81 contract.
  1 — at least one store has a banned pattern (boolean inFlight, no
      cap, no fail-loud message, missing Promise tracking).
  2 — a referenced file/allow-list path is malformed (operational
      error — `--check` invocation is misconfigured).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Sequence

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
STORE_GLOB = "web/src/stores/use*Store.ts"
ALLOW_LIST_PATH = REPO_ROOT / "docs" / "system" / "DEBOUNCED_FLUSH_ALLOW_LIST.yaml"

# Required tokens per store under Rule #81.
REQUIRED_PROMISE_DECL = re.compile(
    r"\binFlightPromise\s*:\s*Promise<", re.MULTILINE
)
BANNED_BOOLEAN_DECL = re.compile(
    r"^\s*let\s+inFlight\s*=\s*false\b", re.MULTILINE
)
REQUIRED_CAP_CONSTANT = re.compile(
    r"\bMAX_FLUSH_DRAIN_DEPTH\s*=\s*8\b"
)
REQUIRED_CAP_CHECK = re.compile(
    r"_depth\s*>=\s*MAX_FLUSH_DRAIN_DEPTH"
)
REQUIRED_FAILLOUD_MSG = re.compile(
    r"Too many in-flight edits"
)


def _load_allow_list() -> set[str]:
    if not ALLOW_LIST_PATH.exists():
        return set()
    raw = ALLOW_LIST_PATH.read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise SystemExit(f"[Rule #81 gate] malformed allow-list YAML: {exc}")
    if not isinstance(data, dict):
        return set()
    exempt = data.get("exempt", []) or []
    if not isinstance(exempt, list):
        raise SystemExit(
            "[Rule #81 gate] allow-list `exempt:` must be a list of "
            f"objects, got {type(exempt).__name__}"
        )
    paths: set[str] = set()
    for entry in exempt:
        if not isinstance(entry, dict):
            raise SystemExit(
                "[Rule #81 gate] allow-list entry must be an object with "
                f"a `file:` key, got {entry!r}"
            )
        f = entry.get("file")
        if not isinstance(f, str):
            raise SystemExit(
                "[Rule #81 gate] allow-list entry missing `file:` key "
                f"(or non-string): {entry!r}"
            )
        paths.add(f)
    return paths


def _has_side_effect_action(text: str) -> bool:
    """Heuristic: store qualifies for Rule #81 if it carries BOTH a
    debounced flush (`scheduleFlush` + `setTimeout`) AND a side-effect
    action (sign / lock / release / publish — anything that seals
    server state from local).

    A store with just a debouncer + read-only side-effects (e.g.
    `useGncStore` validation) is NOT in scope and falls through to
    the allow-list.
    """
    has_debouncer = (
        "scheduleFlush" in text
        and "setTimeout" in text
        and "flushTimer" in text
    )
    has_sideeffect = bool(
        re.search(
            r"\b(signDraftServer|lockSimulationScenario|signSimulationScenario|releaseDraft|publishDraft)\b",
            text,
        )
    )
    return has_debouncer and has_sideeffect


def _scan_store(path: Path) -> list[str]:
    """Return a list of violation messages for one store file."""
    text = path.read_text(encoding="utf-8")
    if not _has_side_effect_action(text):
        return []  # out of scope — gate doesn't apply

    rel = path.relative_to(REPO_ROOT).as_posix()
    violations: list[str] = []

    if BANNED_BOOLEAN_DECL.search(text):
        violations.append(
            f"{rel}: BANNED `let inFlight = false` — Rule #81 requires "
            "`let inFlightPromise: Promise<boolean> | null = null` so "
            "callers can await the in-flight PATCH instead of getting "
            "a synchronous truthy no-op (D-MIS-3 race window)."
        )
    if not REQUIRED_PROMISE_DECL.search(text):
        violations.append(
            f"{rel}: MISSING `inFlightPromise: Promise<...>` declaration "
            "— Rule #81 part 1 (in-flight wait) cannot work without "
            "Promise-tracking the active PATCH."
        )
    if not REQUIRED_CAP_CONSTANT.search(text):
        violations.append(
            f"{rel}: MISSING `MAX_FLUSH_DRAIN_DEPTH = 8` constant — "
            "Rule #81 part 2 (recursive drain) needs an explicit cap "
            "to avoid livelock when the operator types faster than "
            "the network round-trip."
        )
    if not REQUIRED_CAP_CHECK.search(text):
        violations.append(
            f"{rel}: MISSING `_depth >= MAX_FLUSH_DRAIN_DEPTH` cap "
            "check — without it the recursive drain has no bound and "
            "the Sign workflow can deadlock."
        )
    if not REQUIRED_FAILLOUD_MSG.search(text):
        violations.append(
            f"{rel}: MISSING fail-loud cap message 'Too many in-flight "
            "edits' — Rule #81 + Rule #13 require an actionable "
            "operator-facing error when the cap fires, not a silent "
            "stall."
        )
    return violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "J-R7.RULE81 — Debounced-Flush Drainage Discipline CI gate. "
            "Scans web/src/stores/use*Store.ts for stores that combine "
            "a debounced flush() with a side-effect action and enforces "
            "the post-D-MIS-3 contract."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Blocking mode (default). Exit 1 on any violation.",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help=(
            "Advisory mode. Print violations but exit 0. Used during "
            "the rollout window before the gate goes blocking."
        ),
    )
    args = parser.parse_args(argv)

    blocking = not args.report  # default = blocking; --check is explicit no-op-equivalent
    if args.check and args.report:
        print("[Rule #81 gate] --check and --report are mutually exclusive", file=sys.stderr)
        return 2

    stores = sorted(REPO_ROOT.glob(STORE_GLOB))
    if not stores:
        print(
            f"[Rule #81 gate] no stores matched {STORE_GLOB} — is the "
            "scan root correct?",
            file=sys.stderr,
        )
        return 2

    allow_list = _load_allow_list()
    all_violations: list[str] = []
    in_scope_count = 0
    out_of_scope_count = 0
    allow_listed_count = 0

    for store in stores:
        rel = store.relative_to(REPO_ROOT).as_posix()
        if rel in allow_list:
            allow_listed_count += 1
            continue
        text = store.read_text(encoding="utf-8")
        if not _has_side_effect_action(text):
            out_of_scope_count += 1
            continue
        in_scope_count += 1
        violations = _scan_store(store)
        all_violations.extend(violations)

    if all_violations:
        print(
            f"Rule #81 gate ❌ — {len(all_violations)} violation(s) "
            f"across {in_scope_count} in-scope store(s).",
            file=sys.stderr,
        )
        for v in all_violations:
            print(f"  • {v}", file=sys.stderr)
        print(
            "\n  Remediation: see AGENTS.md §1 Rule #81 — "
            "Debounced-Flush Drainage Discipline + the pattern reference "
            "in `useSimulationScenarioStore.ts::flush` (J-R7.RULE81.MISSIONS) for "
            "the canonical Promise-tracking + recursive drain shape.",
            file=sys.stderr,
        )
        return 1 if blocking else 0

    print(
        f"Rule #81 gate ✅ — debounced-flush drainage contract intact.\n"
        f"  in-scope stores: {in_scope_count}\n"
        f"  out-of-scope stores: {out_of_scope_count}\n"
        f"  allow-listed: {allow_listed_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
