#!/usr/bin/env python3
"""check_ui_surface_reach.py — Rule #49 / J-R7.RULE49.1 CI gate.

Founded after the `/stage/gnc` deep-inspection audit (2026-06-04): three
operator-facing functions (`useGncStore.applyRecommended`,
`compileGncConfig`, `fetchGncTemplates`) were exported from
`web/src/stores/` + `web/src/api/`, fully tested in `__tests__/`, fully
schema-parity-checked — but ZERO Vue page or component called them. The
catalog `recommended_gnc` combos + the 3 vetted GNC templates + the
flat compile-to-sim renderer were operationally unreachable: the operator
opened Stage 3.7 and had no button to fire any of them.

Rule #16 (Runtime Reachability) closes the converse — "UI option → runtime
consumer". Rule #47 (UI Exposure) closes the Pydantic-field quadrant —
"operator-tagged field → UI input + UI_RUNTIME_REACH entry". Rule #49 is
the function-level converse of #16: every exported API function or store
method (the operator-facing surface above the field level) must have at
least one caller in `web/src/views/` or `web/src/components/`, otherwise
the function is silently orphan (UI surface gap, NOT a Pydantic field gap).

Distinction from Rule #16 + Rule #47:
  * Rule #16 — Pydantic field has a runtime consumer (data → backend)
  * Rule #47 — Pydantic field tagged operator has a UI input (field → UI)
  * Rule #49 — exported function has a Vue caller (function → UI button)

The three orphans Rule #49 catches that the other gates do not:
  1. `compileGncConfig`        (no Pydantic field — a render endpoint)
  2. `applyRecommended`        (a store method — not a Field at all)
  3. `fetchGncTemplates`       (an endpoint fetch — not a Field)

The gate scans:
  * `web/src/api/*.ts`        for `export async function` + `export function`
  * `web/src/stores/*.ts`     for `defineStore` returns + their public methods
  * `web/src/views/**/*.{ts,vue}` for callers (positive evidence)
  * `web/src/components/**/*.{ts,vue}` for callers (positive evidence)

`__tests__/` callers do NOT count — a test fixture proves the function
works, NOT that the operator can reach it. This is the founding lesson
of the founding incident: all 3 orphans had passing test files but no
UI button.

Allow-list lives in `docs/system/UI_SURFACE_ALLOW_LIST.yaml` (the same
shape as STDLIB_ALLOW_LIST.yaml / INTEGER_OPS_ALLOW_LIST.yaml from
Rules #42/#43). Legitimate non-UI consumers (called only by another
store/api function that DOES have a UI caller, or used only in
infrastructure paths like router guards) belong there.

CI runs in ``--ratchet`` mode while classified legacy orphans remain.
The exact orphan identity set is frozen: additions and same-count identity
substitutions fail, and every resolved orphan requires a reviewed baseline
tightening in the same change. ``--report`` remains a local diagnostic and
``--check`` is the final zero-debt mode.

Exit codes:
    0 — no orphans (--check), or --report
    1 — orphans found (--check, blocking)
    2 — internal error (registry missing, AST parse failure, etc.)

Usage:
    python3 tools/check_ui_surface_reach.py             # --check (blocking)
    python3 tools/check_ui_surface_reach.py --ratchet   # CI legacy-debt blocker
    python3 tools/check_ui_surface_reach.py --report    # advisory (exit 0)
    python3 tools/check_ui_surface_reach.py --orphans   # one orphan per line
    python3 tools/check_ui_surface_reach.py --json      # full JSON report

@req SR-RULE49-GATE-001 (J-R7.RULE49.1 — Rule #49 UI Surface Reach)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None  # type: ignore[assignment]

from advisory_debt_ratchet import enforce as enforce_debt_ratchet
from mock_debt_registry import load_mock_debt

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = REPO_ROOT / "web" / "src"
ALLOW_LIST_REL = "docs/system/UI_SURFACE_ALLOW_LIST.yaml"
MOCK_DEBT_REL = "docs/system/MOCK_DEBT.yaml"

# ---------------------------------------------------------------------------
# Scope — what the gate scans
# ---------------------------------------------------------------------------
# Producer scope: where the exported functions/methods live.
PRODUCER_DIRS: tuple[str, ...] = ("api", "stores")

# Consumer scope: any internal layer that ultimately routes to a Vue page.
# `stores/` is included because a store method that wraps an api function
# IS a legitimate consumer (operator clicks button → page → store → api).
# `composables/` + `composers/` + `lib/` are pure helpers that the same
# pages / components import. The producer file itself is always excluded
# from its own consumer search (see `find_callers`) so a function never
# counts as its own caller.
CONSUMER_DIRS: tuple[str, ...] = (
    "views",
    "components",
    "composables",
    "composers",
    "lib",
    "stores",
)

# Files explicitly excluded from BOTH scopes (test fixtures, type-only
# declarations, generated code, doc files).
EXCLUDED_GLOBS: tuple[str, ...] = (
    "**/__tests__/**",
    "**/*.test.ts",
    "**/*.spec.ts",
    "**/*.d.ts",
    "**/generated/**",
    "**/*.generated.ts",
)


@dataclass(frozen=True)
class ExportedSymbol:
    """One exported function / method that operator-facing UI should call."""
    name: str                # e.g. "compileGncConfig", "applyRecommended"
    file: str                # repo-relative path
    kind: str                # "api_function" | "store_method"
    line: int                # 1-indexed line where the export appears


@dataclass
class Finding:
    severity: str            # "error" | "info"
    code: str                # e.g. "ui-orphan", "in-allow-list"
    symbol: ExportedSymbol
    detail: str
    callers_found: list[str] = dc_field(default_factory=list)


# ---------------------------------------------------------------------------
# Producer extraction — exported functions in api/, exposed methods in stores/
# ---------------------------------------------------------------------------

# `export async function fooBar(...)` or `export function fooBar(...)`.
# Captures the function name; ignores `export const fooBar = ...` (rare in
# our codebase — when used the lhs is exposed via a different mechanism).
_EXPORT_FN_RE = re.compile(
    r"^export\s+(?:async\s+)?function\s+(?P<name>[a-zA-Z_$][\w$]*)\s*[<(]",
    re.MULTILINE,
)

# `export const fooBar = (...)` — also surfaces operator-facing helpers,
# especially in api/ wrappers that bind axios closures.
_EXPORT_CONST_FN_RE = re.compile(
    r"^export\s+const\s+(?P<name>[a-zA-Z_$][\w$]*)\s*=\s*(?:async\s+)?\(",
    re.MULTILINE,
)


def _iter_files(root: Path, patterns: tuple[str, ...]) -> list[Path]:
    """Collect TS/Vue source files, honoring EXCLUDED_GLOBS."""
    found: list[Path] = []
    for sub in patterns:
        base = root / sub
        if not base.is_dir():
            continue
        for ext in (".ts", ".vue"):
            for path in base.rglob(f"*{ext}"):
                rel = path.relative_to(root)
                if any(rel.match(pat) for pat in EXCLUDED_GLOBS):
                    continue
                found.append(path)
    return sorted(found)


def _line_of(src: str, match: re.Match[str]) -> int:
    return src.count("\n", 0, match.start()) + 1


def extract_api_functions(root: Path) -> list[ExportedSymbol]:
    """Every `export (async )?function NAME` and `export const NAME = (` in api/.

    `root` is the repo root; we descend into `root/web/src/api/`.
    """
    out: list[ExportedSymbol] = []
    for path in _iter_files(root / "web" / "src", ("api",)):
        if path.suffix != ".ts":
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        rel = str(path.relative_to(root))
        for m in _EXPORT_FN_RE.finditer(src):
            out.append(ExportedSymbol(
                name=m.group("name"),
                file=rel,
                kind="api_function",
                line=_line_of(src, m),
            ))
        for m in _EXPORT_CONST_FN_RE.finditer(src):
            out.append(ExportedSymbol(
                name=m.group("name"),
                file=rel,
                kind="api_function",
                line=_line_of(src, m),
            ))
    return out


# Pinia `defineStore` returns an object literal — its public methods are
# the keys of that literal. We match the trailing `return { foo, bar, ... }`
# inside the setup factory. This is a syntactic heuristic, not a full TS
# parser; it deliberately accepts both `foo` (shorthand) and `foo: foo`.
_STORE_RETURN_RE = re.compile(
    # Closing `return {` block ahead of a `})` that closes defineStore's
    # setup factory. We capture the LAST return-object before the file end —
    # in our codebase every store has exactly one such block.
    r"return\s*\{(?P<body>[^{}]*(?:\{[^{}]*\}[^{}]*)*)\}\s*\}\s*\)",
    re.MULTILINE | re.DOTALL,
)

# Inside the return body, match identifiers separated by commas. Skip
# comments + nested objects (the body regex above only allows one level
# of nesting, which is enough for `{ foo, bar: bar.value }` patterns).
_STORE_KEY_RE = re.compile(r"^\s*([a-zA-Z_$][\w$]*)\b", re.MULTILINE)


def extract_store_methods(root: Path) -> list[ExportedSymbol]:
    """Public methods of every `defineStore` in stores/ (the setup-factory return).

    `root` is the repo root; we descend into `root/web/src/stores/`.
    """
    out: list[ExportedSymbol] = []
    for path in _iter_files(root / "web" / "src", ("stores",)):
        if path.suffix != ".ts":
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        if "defineStore" not in src:
            continue
        rel = str(path.relative_to(root))
        # The store ID — strictly an inspection convenience; not used downstream.
        # Find the LAST `return { ... }` immediately followed by `})` — this is
        # the setup factory's return (defineStore('foo', () => { ... return { ... } }) ).
        matches = list(_STORE_RETURN_RE.finditer(src))
        if not matches:
            continue
        m = matches[-1]
        body = m.group("body")
        # Strip block + line comments BEFORE we scan keys, so a commented-out
        # `// foo,` line doesn't get treated as a public method.
        body = re.sub(r"/\*[\s\S]*?\*/", "", body)
        body = re.sub(r"//[^\n]*", "", body)
        return_line = _line_of(src, m)
        # Extract identifiers. A `key: value` pair contributes only `key`.
        for keyline in body.split(","):
            km = _STORE_KEY_RE.match(keyline.strip() + " ")
            if not km:
                continue
            name = km.group(1)
            # Common false-positives: "true", "false", "null", "undefined" —
            # never store method names in practice but cheap to guard against.
            if name in {"true", "false", "null", "undefined", "return"}:
                continue
            out.append(ExportedSymbol(
                name=name,
                file=rel,
                kind="store_method",
                line=return_line,
            ))
    return out


# ---------------------------------------------------------------------------
# Consumer scan — does any Vue page / component CALL the symbol?
# ---------------------------------------------------------------------------

# Identifier tokenizer — TS/Vue identifiers are [A-Za-z_$][\w$]*. Pre-compiled
# once at module load so the per-file tokenization is hot-path-friendly.
_IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")


def _store_hook_name(producer_file: str) -> str | None:
    """`web/src/stores/useGncStore.ts` → `useGncStore`. None for non-stores files.

    The store hook name (the value defineStore returns the closure of) is the
    canonical import surface every consumer uses: `import { useGncStore } from
    '@/stores/useGncStore'`. A consumer that DOESN'T import the hook can't
    legitimately call any of its methods, so we use the hook name as the
    disambiguator when a method name collides across two stores
    (e.g. `applyRecommended` exists on BOTH useGncStore + useSimulationScenarioStore).
    """
    stem = Path(producer_file).stem  # 'useGncStore'
    if stem.startswith("use") and stem.endswith("Store"):
        return stem
    return None


def find_callers(
    symbol: ExportedSymbol, consumer_token_sets: dict[str, frozenset[str]]
) -> list[str]:
    """Return repo-relative paths of every consumer file that mentions `symbol.name`.

    Two-tier match keyed on the producer kind:

      * api_function — the symbol name is the import surface
        (`import { compileGncConfig } from '@/api/gnc'`). A simple set
        membership on `symbol.name` is sufficient because api/ function
        names are unique across api/ in practice (and a collision would
        manifest as a false-NEGATIVE — flagging fewer orphans, never more).
      * store_method  — the symbol name COLLIDES across stores (e.g.
        `applyRecommended` lives on both useGncStore + useSimulationScenarioStore).
        Membership on `symbol.name` alone yields false negatives because
        a consumer that imports useSimulationScenarioStore + calls
        `mission.applyRecommended(...)` would shadow the unrelated
        useGncStore method. Require BOTH the store hook name AND the
        method name to appear together; the hook import is the
        operator's explicit channel.

    The producer file itself is always excluded so a function never
    counts as its own caller (defensive — producer files live in api/
    or stores/, never in CONSUMER_DIRS, so this guard is belt-and-
    suspenders for shared file roots).
    """
    callers: list[str] = []
    hook = (
        _store_hook_name(symbol.file) if symbol.kind == "store_method" else None
    )
    for rel, tokens in consumer_token_sets.items():
        if rel == symbol.file:
            continue
        if symbol.name not in tokens:
            continue
        if hook is not None and hook not in tokens:
            # Same-named method on a DIFFERENT store — not a real caller of THIS one.
            continue
        callers.append(rel)
    return callers


def load_consumer_token_sets(root: Path) -> dict[str, frozenset[str]]:
    """Read every consumer file once + tokenize into identifier sets.

    Single I/O sweep + single regex pass per file. The frozenset uses
    interned strings so the steady-state memory footprint is small (the
    union of all distinct identifiers across web/src/, roughly tens of
    thousands of strings). The cost is paid once per CI run; every
    symbol lookup afterwards is a hash test.
    """
    out: dict[str, frozenset[str]] = {}
    for path in _iter_files(root / "web" / "src", CONSUMER_DIRS):
        rel = str(path.relative_to(root))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out[rel] = frozenset(_IDENT_RE.findall(text))
    return out


# ---------------------------------------------------------------------------
# Allow-list — explicit non-UI consumers (justified)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AllowEntry:
    symbol: str
    file: str
    kind: str
    justification: str
    permanent: bool = False
    remove_by_session: str | None = None


def load_allow_list(root: Path) -> dict[tuple[str, str], AllowEntry]:
    """Load `UI_SURFACE_ALLOW_LIST.yaml` → {(file, symbol): AllowEntry}."""
    if yaml is None:
        return {}
    path = root / ALLOW_LIST_REL
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("allow_list", [])
    out: dict[tuple[str, str], AllowEntry] = {}
    for e in entries:
        if not isinstance(e, dict):
            continue
        sym = e.get("symbol")
        fil = e.get("file")
        if not sym or not fil:
            continue
        out[(fil, sym)] = AllowEntry(
            symbol=sym,
            file=fil,
            kind=e.get("kind", ""),
            justification=e.get("justification", ""),
            permanent=bool(e.get("permanent", False)),
            remove_by_session=e.get("remove_by_session"),
        )
    return out


def load_mock_debt_ui_orphans(root: Path) -> set[str]:
    """Return the set of MOCK_DEBT entry ids of kind `ui_orphan` (Rule #49 debt kind)."""
    path = root / MOCK_DEBT_REL
    if not path.is_file():
        return set()
    raw = load_mock_debt(path, include_archive=True)
    entries = raw.get("entries", [])
    out: set[str] = set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        kind = e.get("kind", "")
        if kind == "ui_orphan":
            ident = e.get("id")
            if ident:
                out.add(ident)
    return out


# ---------------------------------------------------------------------------
# Main inspection
# ---------------------------------------------------------------------------

def inspect(root: Path) -> tuple[list[Finding], dict[str, int]]:
    api_syms = extract_api_functions(root)
    store_syms = extract_store_methods(root)
    all_syms = api_syms + store_syms
    allow_list = load_allow_list(root)
    debt_ids = load_mock_debt_ui_orphans(root)

    # Single I/O + tokenization sweep over the consumer surface; every
    # per-symbol caller check below is an O(1) set membership test.
    consumer_token_sets = load_consumer_token_sets(root)

    findings: list[Finding] = []
    by_file_orphans: dict[str, int] = {}

    for sym in all_syms:
        # Allow-list precedence: if the operator explicitly justified the
        # absence of a Vue caller, surface it as info (not error).
        key = (sym.file, sym.name)
        if key in allow_list:
            entry = allow_list[key]
            findings.append(Finding(
                severity="info",
                code="in-allow-list",
                symbol=sym,
                detail=f"allow-listed: {entry.justification[:80]}",
            ))
            continue

        # MOCK_DEBT precedence: explicit ui_orphan debt entry by the canonical
        # `ui-orphan-<file_stem>-<symbol>` id convention.
        canonical_debt_id = f"ui-orphan-{Path(sym.file).stem}-{sym.name}"
        if canonical_debt_id in debt_ids:
            findings.append(Finding(
                severity="info",
                code="in-mock-debt",
                symbol=sym,
                detail=f"tracked: MOCK_DEBT::{canonical_debt_id}",
            ))
            continue

        callers = find_callers(sym, consumer_token_sets)
        if not callers:
            findings.append(Finding(
                severity="error",
                code="ui-orphan",
                symbol=sym,
                detail=(
                    f"exported {sym.kind} has no caller in "
                    f"web/src/{{views,components}}/ (operator unreachable)"
                ),
            ))
            by_file_orphans[sym.file] = by_file_orphans.get(sym.file, 0) + 1
        # else: reachable — no finding emitted (positive evidence is silent).

    return findings, by_file_orphans


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_orphans(findings: list[Finding]) -> None:
    orphans = [f for f in findings if f.code == "ui-orphan"]
    for f in orphans:
        print(f"{f.symbol.file}:{f.symbol.line}  {f.symbol.name} ({f.symbol.kind})")


def ratchet_finding_ids(findings: list[Finding]) -> set[str]:
    """Return stable identities for every blocking Rule #49 orphan."""
    return {
        f"{finding.code}:{finding.symbol.file}::{finding.symbol.name}"
        for finding in findings
        if finding.code == "ui-orphan"
    }


def _print_human(findings: list[Finding], orphan_counts: dict[str, int]) -> int:
    orphans = [f for f in findings if f.code == "ui-orphan"]
    info = [f for f in findings if f.severity == "info"]
    total_producers = sum(
        1 for f in findings if f.code in {"ui-orphan", "in-allow-list", "in-mock-debt"}
    )
    # Symbols not in findings = "reached" (positive evidence). Count via
    # a re-scan of the producer set, since we deliberately don't emit a
    # finding for the green path (silent success keeps the diff small).
    # The summary shows the green count for context.
    reached = max(0, _scan_producer_count() - len(findings))

    if not orphans:
        print(f"Rule #49 UI Surface Reach ✅ — no orphans.")
        print(f"  producers scanned : {_scan_producer_count()}")
        print(f"  reached           : {reached}")
        print(f"  allow-listed      : {sum(1 for f in info if f.code == 'in-allow-list')}")
        print(f"  in mock_debt      : {sum(1 for f in info if f.code == 'in-mock-debt')}")
        return 0

    print(f"Rule #49 UI Surface Reach ⚠ — {len(orphans)} orphan(s):\n")
    by_file: dict[str, list[Finding]] = {}
    for f in orphans:
        by_file.setdefault(f.symbol.file, []).append(f)
    for file in sorted(by_file):
        print(f"  {file}")
        for f in by_file[file]:
            print(f"    line {f.symbol.line:>4}  {f.symbol.name}  ({f.symbol.kind})")
    print()
    print(f"  total producers : {_scan_producer_count()}")
    print(f"  orphans         : {len(orphans)} (≥ 1 = blocker under --check)")
    print(f"  reached         : {reached}")
    print(f"  allow-listed    : {sum(1 for f in info if f.code == 'in-allow-list')}")
    print(f"  in mock_debt    : {sum(1 for f in info if f.code == 'in-mock-debt')}")
    print()
    print("  To clear an orphan: add a Vue caller in web/src/{views,components}/,")
    print("  OR add to docs/system/UI_SURFACE_ALLOW_LIST.yaml with justification,")
    print("  OR add a MOCK_DEBT.yaml entry with kind: ui_orphan + remove_by_session.")
    return 1


# Cache for the producer count — recomputed once per process.
_producer_count_cache: int | None = None


def _scan_producer_count() -> int:
    global _producer_count_cache
    if _producer_count_cache is None:
        _producer_count_cache = len(
            extract_api_functions(REPO_ROOT) + extract_store_methods(REPO_ROOT)
        )
    return _producer_count_cache


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_ui_surface_reach",
        description="Rule #49 — UI Surface Reach (every exported api/store function has a Vue caller).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="blocking (default — exit 1 on any orphan)")
    mode.add_argument("--report", action="store_true",
                      help="advisory (exit 0 even with orphans)")
    mode.add_argument(
        "--ratchet",
        action="store_true",
        help="blocking exact-finding ratchet for acknowledged legacy debt",
    )
    mode.add_argument("--orphans", action="store_true",
                      help="print orphans one per line; exits 0")
    mode.add_argument("--json", action="store_true",
                      help="emit JSON manifest (full inventory)")
    args = parser.parse_args(argv)

    if yaml is None:
        print("check_ui_surface_reach: PyYAML missing; install pyyaml.", file=sys.stderr)
        return 2

    findings, orphan_counts = inspect(REPO_ROOT)

    if args.json:
        payload = {
            "summary": {
                "producers_scanned": _scan_producer_count(),
                "orphans_total": sum(1 for f in findings if f.code == "ui-orphan"),
                "allow_listed_total": sum(1 for f in findings if f.code == "in-allow-list"),
                "in_mock_debt_total": sum(1 for f in findings if f.code == "in-mock-debt"),
            },
            "findings": [
                {
                    "severity": f.severity,
                    "code": f.code,
                    "file": f.symbol.file,
                    "line": f.symbol.line,
                    "symbol": f.symbol.name,
                    "kind": f.symbol.kind,
                    "detail": f.detail,
                }
                for f in findings
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0

    if args.orphans:
        _print_orphans(findings)
        return 0

    if args.ratchet:
        finding_ids = ratchet_finding_ids(findings)
        return enforce_debt_ratchet(
            "tools/check_ui_surface_reach.py",
            finding_ids,
        )

    rc = _print_human(findings, orphan_counts)
    if args.report:
        return 0
    return rc


if __name__ == "__main__":
    sys.exit(main())
