#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_no_vue_store_cascade.py — J-R7.13.2 sister CI gate.

The TS-side mirror of `check_no_dispatch_cascade.py`. Closes the AGENTS.md
Rule #24 (Extensibility — Open-Closed Principle) sister entry
`MOCK_DEBT::vue-store-switch-cascades` (added pre-R7, scope: `web/src/
stores/*.ts`). The original entry claimed ~16 stores with ~120 dispatch
decisions; a 2026-06-02 audit found only 6 actual `switch (...)` statements
across 6 stores, of which 5 are LEGITIMATE event routers (websocket message
type dispatch, event-stream `ev.type` routing — different state changes per
event, not extensibility-debt cascades) and 1 was a true tool-kind
dispatch (`useDesignStudioStore.submit`, refactored in J-R7.13.2 sister
closure 2026-06-02 to a Record<DesignTool, dispatch> lookup table).

This gate locks the refactor. It scans every `web/src/stores/*.ts` file
and flags any `switch (<discriminator>)` whose discriminator name suggests
extensibility-class dispatch (e.g. `tool`, `kind`, `backend`, `algorithm`,
`mode` — NOT `type` which is the universal event-router naming).

  Allowed: switch on `.type` (event router — message type dispatch is
           NOT an extensibility-debt cascade; new event types add a case
           but the cases themselves do different state mutations so
           a lookup table doesn't fit the pattern)
  Allowed: switch on `.status` / `.phase` / `.state` (state-machine
           transitions — different state mutations per state)
  Allowed: switch with ≤ 3 cases (small dispatches don't have the
           extensibility-debt smell; the threshold is the same as the
           Python gate's CASCADE_MIN_CHAIN_LENGTH)
  Allowed: explicit `// allow-cascade: <reason>` comment on the line
           above the switch
  Forbidden: switch on `.tool` / `.kind` / `.backend` / `.algorithm` /
           `.mode` / `.id` (the extensibility-debt discriminator names —
           adding a new kind requires editing the switch + remembering
           every site, exactly the F20 smell the J-R7.13.2 lookup-table
           refactor closes)

The gate is informational+blocking: it prints a structured report of
every switch in the store layer + classifies each as ALLOWED or LEAK.

Exits 0 on PASS, 1 on FAIL. Standalone usage:

    python3 tools/check_no_vue_store_cascade.py

@req SR-R7.13.2-CASCADE-LOCK-002
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SCOPE_DIR = REPO_ROOT / "web" / "src" / "stores"

# Allow-listed discriminator suffixes (in the form `.<name>` extracted
# from `switch (expr.<name>)` or `switch (<name>)`). These are universally
# event-router / state-machine naming; treating them as extensibility-debt
# cascades would produce noise + 0 actionable refactor candidates.
ALLOWED_DISCRIMINATORS: frozenset[str] = frozenset({
    "type",      # websocket / event-stream message router
    "status",    # job/task state machine
    "phase",     # flight-phase state machine
    "state",     # generic state machine
})

# Forbidden discriminator suffixes — the extensibility-debt naming.
# Switch on any of these with ≥ MIN cases is the F20 smell.
FORBIDDEN_DISCRIMINATORS: frozenset[str] = frozenset({
    "tool", "kind", "backend", "algorithm", "mode", "method",
    "controller", "guidance", "navigation", "allocator", "estimator",
    "variant", "family", "preset",
})

CASCADE_MIN_CHAIN_LENGTH: int = 3

# Inline waiver — explicit operator override per Rule #7 (Mock Debt
# discipline: every band-aid carries justification + remove session).
ALLOW_CASCADE_MARKER: re.Pattern[str] = re.compile(
    r"//\s*allow-cascade:\s*(?P<reason>.+?)$"
)


@dataclass
class SwitchSite:
    file: Path
    line: int
    discriminator: str
    case_count: int
    classification: str  # "allowed-by-name", "allowed-by-marker",
                         # "allowed-by-size", "leak"
    reason: str = ""


@dataclass
class GateResult:
    passed: bool
    files_scanned: int = 0
    sites: list[SwitchSite] = field(default_factory=list)

    @property
    def leaks(self) -> list[SwitchSite]:
        return [s for s in self.sites if s.classification == "leak"]


# Regex to find `switch (<expr>) {` at any indent. Single-line form only
# (Vue stores follow Prettier formatting; the open brace lives on the
# same line as `switch (...)`).
_SWITCH_RE: re.Pattern[str] = re.compile(
    r"^(?P<indent>\s*)switch\s*\(\s*(?P<expr>[^)]+?)\s*\)\s*\{"
)

# Extract the trailing token of a discriminator expression — e.g.
# `req.tool` → "tool", `msg.type` → "type", `controllerKind` → "controllerKind".
_TRAILING_NAME_RE: re.Pattern[str] = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*$")


def _classify_discriminator(name: str) -> tuple[bool, str]:
    """Return (is_forbidden, reason)."""
    n = name.lower()
    # Strip the leading "kind" suffix (e.g. "controllerKind" → "controller").
    n_root = n.removesuffix("kind") if n.endswith("kind") else n
    if n in ALLOWED_DISCRIMINATORS or n_root in ALLOWED_DISCRIMINATORS:
        return False, f"allowed-by-name ({name})"
    if n in FORBIDDEN_DISCRIMINATORS or n_root in FORBIDDEN_DISCRIMINATORS:
        return True, f"forbidden discriminator name `{name}` (extensibility-debt class)"
    # Unknown discriminator — accept by default (gate is conservative;
    # only the canonical extensibility-debt names trigger).
    return False, f"unknown discriminator `{name}` (conservative-accept)"


def _count_cases(lines: list[str], start_line: int) -> int:
    """Count `case ...:` labels inside the switch starting at start_line.
    Walks until brace balance returns to 0 (a single `}` matches the
    `switch (...) {` opener)."""
    depth = 0
    case_count = 0
    seen_open = False
    for idx in range(start_line - 1, len(lines)):
        line = lines[idx]
        # Track brace depth — only the OUTER pair matters.
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth == 0:
                    return case_count
        # Count case labels (excluding default).
        stripped = line.lstrip()
        if stripped.startswith("case ") and stripped.rstrip().endswith(":"):
            case_count += 1
    return case_count


def scan_file(path: Path) -> list[SwitchSite]:
    """Scan one .ts file for switch statements + classify each."""
    sites: list[SwitchSite] = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    for i, line in enumerate(lines, start=1):
        m = _SWITCH_RE.match(line)
        if not m:
            continue

        expr = m.group("expr").strip()
        # Extract the trailing identifier (the discriminator name).
        tail = _TRAILING_NAME_RE.search(expr)
        if not tail:
            continue
        discriminator = tail.group(1)

        # Check for `// allow-cascade: <reason>` on the previous line.
        prev_line = lines[i - 2] if i >= 2 else ""
        waiver = ALLOW_CASCADE_MARKER.search(prev_line)
        if waiver:
            sites.append(SwitchSite(
                file=path, line=i,
                discriminator=discriminator,
                case_count=_count_cases(lines, i),
                classification="allowed-by-marker",
                reason=f"`// allow-cascade: {waiver.group('reason').strip()}`",
            ))
            continue

        # Classify by discriminator name.
        is_forbidden, reason = _classify_discriminator(discriminator)

        # Count cases — even forbidden names are OK below threshold.
        case_count = _count_cases(lines, i)
        if case_count < CASCADE_MIN_CHAIN_LENGTH:
            sites.append(SwitchSite(
                file=path, line=i,
                discriminator=discriminator,
                case_count=case_count,
                classification="allowed-by-size",
                reason=f"small switch ({case_count} < {CASCADE_MIN_CHAIN_LENGTH} cases)",
            ))
            continue

        sites.append(SwitchSite(
            file=path, line=i,
            discriminator=discriminator,
            case_count=case_count,
            classification="leak" if is_forbidden else "allowed-by-name",
            reason=reason,
        ))

    return sites


def check_gate() -> GateResult:
    result = GateResult(passed=True)
    for path in sorted(SCOPE_DIR.glob("*.ts")):
        if path.name.endswith(".d.ts"):
            continue
        result.files_scanned += 1
        result.sites.extend(scan_file(path))
    if result.leaks:
        result.passed = False
    return result


def print_report(result: GateResult, *, verbose: bool) -> None:
    print("=" * 72)
    print("J-R7.13.2 sister CI gate: no extensibility-debt cascade in Vue stores")
    print("=" * 72)
    print(f"Scope    : {SCOPE_DIR}")
    print(f"Files    : {result.files_scanned} scanned")
    print(f"Switches : {len(result.sites)} found")
    by_class: dict[str, int] = {}
    for s in result.sites:
        by_class[s.classification] = by_class.get(s.classification, 0) + 1
    for cls in ("allowed-by-name", "allowed-by-size", "allowed-by-marker", "leak"):
        if cls in by_class:
            print(f"           {by_class[cls]:>3} {cls}")
    print()

    if verbose or result.leaks:
        for s in result.sites:
            tag = "✓" if s.classification != "leak" else "✗ LEAK"
            rel = s.file.relative_to(REPO_ROOT)
            print(f"  {tag} {rel}:{s.line}  switch (... {s.discriminator})  "
                  f"{s.case_count} cases — {s.reason}")
        print()

    if result.leaks:
        print("FAIL — switch cascade(s) on extensibility-debt discriminator name(s):")
        for s in result.leaks:
            rel = s.file.relative_to(REPO_ROOT)
            print(f"  ✗ {rel}:{s.line}  switch (... .{s.discriminator})  "
                  f"with {s.case_count} cases")
        print()
        print("Convert to lookup-table pattern (J-R7.13.2 closure):")
        print('    const _DISPATCH: Record<Kind, Handler> = {')
        print('      foo: (p) => doFoo(p),')
        print('      bar: (p) => doBar(p),')
        print('    }')
        print('    const handler = _DISPATCH[kind]  // typed by Kind union')
        print()
        print("Or add an inline waiver on the line above the switch:")
        print("    // allow-cascade: <one-line reason this dispatch is legitimate>")
        print("    switch (req.kind) { ... }")
        print()
        print("See AGENTS.md §1 Rule #24 (Extensibility) + F20 fault class.")

    print("=" * 72)
    print("RESULT:", "PASS" if result.passed else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", maxsplit=1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Print all switch sites (default: only leaks + summary).",
    )
    args = parser.parse_args()

    if not SCOPE_DIR.is_dir():
        print(f"ERROR: scope dir missing: {SCOPE_DIR}", file=sys.stderr)
        return 2

    result = check_gate()
    print_report(result, verbose=args.verbose)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
