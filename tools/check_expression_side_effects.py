#!/usr/bin/env python3
"""check_expression_side_effects.py — Rule #40 / J-R7.42 CI gate.

Bans order-dependent expressions whose value is *undefined* because the
same object is modified more than once between two sequence points
(JSF-AV AV 204.1 / C++ [intro.execution]). The classic shapes:

    f(i++, i++);      // two unsequenced modifications of i  → UB
    x = i++ + i++;    // UB
    a[i++] = i++;     // UB
    n = ++n;          // n modified twice (= and ++)         → UB

These produce DIFFERENT results across compilers (host vs ARM vs WASM),
so they silently break the R2 4-axis parity and masquerade as a "numeric"
bug. GCC `-Wsequence-point` / Clang `-Wunsequenced` are the compiler-level
complement (a build-campaign follow-up); this gate is the fast, toolchain-
independent regression guard for the unambiguous double-modification shape.

Detection (per `;`-delimited statement, comments + string/char literals
stripped so they never false-match): a single statement that applies two
`++`/`--` ops to the SAME identifier, or assigns to an identifier that is
also `++`/`--`'d in the same statement. A `for(init; cond; step)` header
splits on its own `;` so a lone `i++` step never trips.

Scope (DAL ≥ B):
  - core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}
  - embedded/{drivers,runtime,rt}

Exclusions: _deps/, build*/, tests/, generated, 6DOF_v4_pure.
Waiver: `// allow-side-effects: <reason>` on the line.

Exit codes:
    0 — no order-dependent expressions (or --report)
    1 — at least one found

Usage:
    python3 tools/check_expression_side_effects.py
    python3 tools/check_expression_side_effects.py --report
    python3 tools/check_expression_side_effects.py --json

@req SR-EXPR-ORDER-GATE-001 (J-R7.42 — Rule #40 expression-order discipline)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# A `++`/`--` applied to an identifier (pre or post).
_MODIFY_RE = re.compile(r'(?:\+\+|--)\s*([A-Za-z_]\w*)|([A-Za-z_]\w*)\s*(?:\+\+|--)')
# A plain assignment target (`name =`, not ==/<=/>=/!=/+=/etc.). Captures the
# trailing identifier of a possibly-qualified lvalue (`obj.x =` → x).
_ASSIGN_RE = re.compile(r'([A-Za-z_]\w*)\s*=(?![=])')

WAIVER_MARKER = "allow-side-effects:"

SCOPE_DIRS = [
    'core_cpp/src/nav',
    'core_cpp/src/gnc',
    'core_cpp/src/dynamics',
    'core_cpp/src/estimator',
    'core_cpp/src/sim',
    'core_cpp/src/fdir',
    'core_cpp/src/control',
    'core_cpp/src/math',
    'embedded/drivers',
    'embedded/runtime',
    'embedded/rt',
]

CPP_EXTENSIONS = frozenset(['.cpp', '.hpp', '.h', '.cc', '.cxx'])
EXCLUDED_PARTS = frozenset(['_deps', 'node_modules', '6DOF_v4_pure',
                            '__pycache__', '.git'])


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
        if part == 'build' or part.startswith('build-'):
            return True
    return False


def _is_test(path: Path) -> bool:
    s = str(path)
    return '/tests/' in s or '/__tests__/' in s or '/bench/' in s \
        or path.name.startswith('test_')


def strip_comments_and_literals(text: str) -> str:
    """Blank out // + /* */ comments and "..."/'...' literals, preserving
    newlines + the waiver marker (so per-line waiver detection still works)
    and overall length so a stray '++' inside a string never false-matches."""
    out: list[str] = []
    i, n = 0, len(text)
    in_line_comment = False
    in_block_comment = False
    in_str: str | None = None
    while i < n:
        ch = text[i]
        two = text[i:i + 2]
        if in_line_comment:
            if ch == '\n':
                in_line_comment = False
                out.append(ch)
            else:
                out.append(' ')
            i += 1
            continue
        if in_block_comment:
            if two == '*/':
                in_block_comment = False
                out.append('  ')
                i += 2
            else:
                out.append('\n' if ch == '\n' else ' ')
                i += 1
            continue
        if in_str is not None:
            if ch == '\\' and i + 1 < n:
                out.append('  ')
                i += 2
                continue
            if ch == in_str:
                in_str = None
            out.append(' ')
            i += 1
            continue
        if two == '//':
            in_line_comment = True
            out.append('  ')
            i += 2
            continue
        if two == '/*':
            in_block_comment = True
            out.append('  ')
            i += 2
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append(' ')
            i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _statement_is_ub(stmt: str) -> bool:
    """True if *stmt* modifies the same identifier twice (unsequenced UB)."""
    write_counts: dict[str, int] = {}
    for m in _MODIFY_RE.finditer(stmt):
        name = m.group(1) or m.group(2)
        if name:
            write_counts[name] = write_counts.get(name, 0) + 1
    # Two ++/-- of the same identifier in one statement → UB.
    if any(c >= 2 for c in write_counts.values()):
        return True
    # An identifier that is BOTH assigned (=) and ++/--'d → UB (n = ++n).
    incremented = set(write_counts)
    if incremented:
        for a in _ASSIGN_RE.finditer(stmt):
            if a.group(1) in incremented:
                return True
    return False


def scan_file(path: Path) -> list[dict]:
    try:
        raw = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    cleaned = strip_comments_and_literals(raw)
    raw_lines = raw.splitlines()
    cleaned_lines = cleaned.splitlines()
    hits: list[dict] = []

    # Walk statement by statement. A statement may span lines; we accumulate
    # cleaned text until a separator (`;` / `{` / `}` — each closes the current
    # full-expression chunk) and remember the line where the chunk started.
    sep_re = re.compile(r'[;{}]')
    buf = ''
    start_line = 1
    for idx, cline in enumerate(cleaned_lines, 1):
        if not buf.strip():
            start_line = idx
        buf += cline + ' '
        m = sep_re.search(buf)
        while m:
            stmt = buf[:m.start()]
            if _statement_is_ub(stmt):
                # Waiver: honoured if present on any source line of the statement.
                span = raw_lines[start_line - 1:idx]
                if not any(WAIVER_MARKER in s.lower() for s in span):
                    hits.append({
                        'path': str(path), 'lineno': start_line,
                        'stmt': stmt.strip()[:100],
                        'issue': "same object modified twice in one statement "
                                 "(unsequenced — undefined order, Rule #40)",
                    })
            buf = buf[m.end():]
            start_line = idx
            m = sep_re.search(buf)
    return hits


def scan_tree(root: Path) -> list[dict]:
    all_hits: list[dict] = []
    for scope in SCOPE_DIRS:
        d = root / scope
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or path.suffix not in CPP_EXTENSIONS:
                continue
            if _is_excluded(path) or _is_test(path) or '_generated' in path.name:
                continue
            all_hits.extend(scan_file(path))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(description='Rule #40 expression-order checker')
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--report', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_tree(root)

    if args.json:
        import json
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #40 Expression-Order — {len(hits)} unsequenced expression(s)")
        print(f"{'='*70}\n")
        for h in hits:
            try:
                rel = str(Path(h['path']).relative_to(root))
            except ValueError:
                rel = h['path']
            print(f"  {rel}:{h['lineno']}: {h['issue']}")
            print(f"        {h['stmt']}")
        print("\n  Fix: split each side-effect into its own statement (one ++/-- per")
        print("  object per statement). Waiver: `// allow-side-effects: <reason>`.")
        print()
    else:
        print("✅ Rule #40 Expression-Order: no unsequenced double-modifications.")

    if hits and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
