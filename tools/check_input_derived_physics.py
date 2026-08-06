#!/usr/bin/env python3
"""check_input_derived_physics.py — Rule #37 / J-R7.40.1 CI gate.

Founded after `burnout_altitude_m = 50000.0` was caught on the live page:
a physical quantity that is a *function* of the run inputs (rocket /
range / geometry / environment / target) was hardcoded as a literal, so
the result ignored the actual vehicle and range — a "computed result that
is not computed".

This gate flags ASSIGNMENTS of a physical-suffixed lvalue to a numeric
literal in physics-scope code:

    d.burnout_altitude_m = 50000.0;   // ← flagged: derive from inputs
    payload_mass_kg = 100.0;          // ← flagged

The discriminator (AGENTS.md Rule #37): "if I change the rocket / target /
geometry, must this value change? yes → derive". Allowed hardcoded values
(NOT an assignment to a derived quantity):

  * declarations of universal constants / model coefficients / envelope
    limits / numeric tolerances — these are `const`/`constexpr` and carry
    a classifying comment (Rule #25), so they are NOT matched here (the
    gate only looks at run-time *assignments*, not declarations).
  * the trivial literals 0, 1, -1, 2, 0.5.

Heuristic by nature (it cannot prove input-dependence), so it runs in
`--report` (advisory) mode in CI — like the duplication / function-length
gates. A finding is resolved by either deriving the value from the inputs
or registering it in MOCK_DEBT.yaml::hardcoded_physics_debt.

Scope:
  - core_cpp/src/{mission,gnc,dynamics,nav,estimator,sim,design,control}/

Exclusions: _deps/, build*/, generated, tests, bench, 6DOF_v4_pure.
Waiver: `// allow-hardcoded-physics: <reason>` on the line.

Exit codes:
    0 — no findings (or --report)
    1 — findings (only when --strict)

Usage:
    python3 tools/check_input_derived_physics.py --report   # advisory (CI)
    python3 tools/check_input_derived_physics.py --strict    # blocking
    python3 tools/check_input_derived_physics.py --json

@req SR-RULE37-GATE-001 (J-R7.40.1 — Rule #37 input-derived physics)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Physical unit suffixes (lower-cased token tail). Dimensionless ratios
# (gain, ratio, factor, mach, count) are deliberately excluded.
PHYS_SUFFIXES = (
    'm', 'km', 'kg', 'g', 'mps', 'm_s', 'm_s2', 's', 'ms', 'us',
    'pa', 'kpa', 'rad', 'deg', 'rad_s', 'dps', 'n', 'hz', 'k', 'j',
    'w_m2', 'kelvin', 'kn',
)
_SUFFIX_ALT = '|'.join(sorted(PHYS_SUFFIXES, key=len, reverse=True))

# Assignment of a physical-suffixed lvalue to a numeric literal.
#   group(1) = lvalue (e.g. `d.burnout_altitude_m`, `payload_mass_kg`)
#   group(2) = literal
ASSIGN_RE = re.compile(
    r'^\s*([A-Za-z_][\w.\->\[\]]*_(?:' + _SUFFIX_ALT + r'))\s*'
    r'=\s*'
    r'([-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*[fFuUlL]*\s*;'
)

# Literals that are trivially OK regardless of context.
ALLOWED_LITERALS = frozenset({'0', '0.0', '0.', '1', '1.0', '-1', '-1.0',
                              '2', '2.0', '0.5'})

# Declaration keywords — a declaration is NOT a run-time assignment, so
# `constexpr double kFoo_m = 1.5;` (a named constant) is never flagged.
DECL_PREFIX_RE = re.compile(
    r'^\s*(?:const|constexpr|static|inline|double|float|int|auto|'
    r'std::|Scalar|using|typedef|return)\b')

WAIVER_MARKER = "allow-hardcoded-physics:"

SCOPE_DIRS = [
    'core_cpp/src/mission',
    'core_cpp/src/gnc',
    'core_cpp/src/dynamics',
    'core_cpp/src/nav',
    'core_cpp/src/estimator',
    'core_cpp/src/sim',
    'core_cpp/src/design',
    'core_cpp/src/control',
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


def _is_test_or_bench(path: Path) -> bool:
    s = str(path)
    return '/tests/' in s or '/__tests__/' in s or '/bench/' in s \
        or path.name.startswith('test_')


def scan_file(path: Path) -> list[dict]:
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits
    for lineno, raw in enumerate(text.splitlines(), 1):
        if WAIVER_MARKER in raw.lower():
            continue
        code = raw.split('//', 1)[0]
        if DECL_PREFIX_RE.match(code):
            continue
        m = ASSIGN_RE.match(code)
        if not m:
            continue
        literal = m.group(2)
        if literal in ALLOWED_LITERALS:
            continue
        hits.append({
            'path': str(path), 'lineno': lineno,
            'lvalue': m.group(1), 'literal': literal,
            'line': raw.strip(),
        })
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
            if _is_excluded(path) or _is_test_or_bench(path) or '_generated' in path.name:
                continue
            all_hits.extend(scan_file(path))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(description='Rule #37 input-derived-physics checker')
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--report', action='store_true',
                        help='Advisory: print but exit 0 (default CI mode)')
    parser.add_argument('--strict', action='store_true',
                        help='Blocking: exit 1 on any finding')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_tree(root)

    if args.json:
        import json
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #37 Input-Derived Physics — {len(hits)} candidate(s)")
        print(f"{'='*70}\n")
        by_file: dict[str, list[dict]] = {}
        for h in hits:
            by_file.setdefault(h['path'], []).append(h)
        for fpath, file_hits in sorted(by_file.items()):
            try:
                rel = str(Path(fpath).relative_to(root))
            except ValueError:
                rel = fpath
            print(f"  {rel}")
            for h in file_hits:
                print(f"    L{h['lineno']:>4}: {h['lvalue']} = {h['literal']}")
            print()
        print(f"  Summary: {len(hits)} hardcoded physical-quantity assignment(s).")
        print("  Discriminator: 'if I change the rocket/target/geometry, must")
        print("  this value change? yes → derive it from the inputs'.")
        print("  Fix: derive from inputs, or add '// allow-hardcoded-physics:")
        print("  <reason>' + MOCK_DEBT::hardcoded_physics_debt.")
        print()
    else:
        print("✅ Rule #37 Input-Derived Physics: no hardcoded assignments in scope.")

    if hits and args.strict and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
