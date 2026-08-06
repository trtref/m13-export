#!/usr/bin/env python3
"""check_ts_hardcoded_physics.py — Rule #37 TS-scope extension / J-RULE-37.TS-SCOPE-EXPANSION.

Extends Rule #37 (no hardcoded physics that ignores inputs) to the
wizard's TypeScript composer layer (`web/src/{composers,lib,components}/**/*.ts`).

The C++/Python gate (`check_input_derived_physics.py`) scopes
`core_cpp/src/{mission,gnc,...}/` + `py_glue/m13_py/server/`. The TS
composer layer was a blind spot — hardcoded physical coefficients
(L/D lookups, Cd multipliers, fin sizing rules) escaped enforcement
entirely. The founding violation (LIFT_TO_DRAG_BY_FAMILY in
familyDesignProfile.ts) was fixed in J-F-G.1 (demoted to fallback
ladder), but no gate prevented the next regression.

Discriminator
-------------
The gate separates legitimate TS UI constants (color palettes, layout
thresholds, animation timings, i18n labels) from physical scalar
lookups keyed by a vehicle taxonomy (family enum, vehicle class,
propulsion kind).

Flagged pattern:
  - A `Record<TaxonomyEnum, number>` (or similar object literal) where
    the values are non-trivial numeric literals (not 0, 1, -1, 2, 0.5)
    AND the variable name contains a physical-suffix token
    (LIFT_TO_DRAG, CD, DRAG, LIFT, CN, CM, CL, THRUST, MASS, AREA,
    SPAN, CHORD, LENGTH, DIAMETER, VELOCITY, MACH, ALTITUDE, RANGE,
    FIN, WING, NOSE, BASE, BODY, AERO, BALLISTIC, TRIM, SLOPE, MOMENT,
    INERTIA, CG, CP, PRESSURE, TEMPERATURE, DENSITY, GRAVITY, ACCEL).

Allowed (not flagged):
  - Variables whose names match UI-only patterns
    (*_COLOR, *_PX, *_MS, *_DURATION, *_DELAY, *_OFFSET, *_EASING,
    *_SCALE, *_OPACITY, *_WIDTH, *_HEIGHT, *_SIZE, *_FONT, *_GAP,
    *_RADIUS, *_BORDER, *_Z_INDEX, *_TIMEOUT, *_RETRY, *_PORT,
    *_LIMIT (non-physical), *_MAX_ITEMS, *_PAGE_SIZE).
  - Trivial literals: 0, 0.0, 1, 1.0, -1, -1.0, 2, 2.0, 0.5.
  - Lines with `// allow-hardcoded-physics:` waiver marker.
  - Test files (*_test.ts, *.spec.ts, __tests__/).
  - i18n message files (messages.ts, *.i18n.ts).

Waiver: `// allow-hardcoded-physics: <reason>` on the line.

Exit codes:
    0 — no findings (or --report)
    1 — findings (only when --strict)

Usage:
    python3 tools/check_ts_hardcoded_physics.py --report   # advisory (CI)
    python3 tools/check_ts_hardcoded_physics.py --strict    # blocking
    python3 tools/check_ts_hardcoded_physics.py --json

@req Rule #37 (input-derived physics — TS scope extension)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Directories to scan for TS hardcoded physics.
TS_SCOPE_DIRS = [
    'web/src/composers',
    'web/src/lib',
    'web/src/components',
]

TS_EXTENSIONS = frozenset(['.ts', '.tsx', '.vue'])

# Files to exclude (i18n, generated, tests).
EXCLUDED_FILE_PATTERNS = frozenset([
    'messages.ts',  # i18n labels — pure UI
])
EXCLUDED_PARTS = frozenset(['node_modules', '__tests__', '.git', 'dist'])

# Physical-suffix tokens — variable names containing these are
# candidates for hardcoded physics lookups.
PHYS_TOKENS = (
    'LIFT_TO_DRAG', 'LIFT_DRAG', 'LD_RATIO',
    'CD', 'DRAG', 'LIFT', 'CN_', 'CM_', 'CL_',
    'THRUST', 'MASS', 'AREA', 'SPAN', 'CHORD', 'LENGTH',
    'DIAMETER', 'VELOCITY', 'MACH', 'ALTITUDE', 'RANGE',
    'FIN', 'WING', 'NOSE', 'BASE', 'BODY', 'AERO',
    'BALLISTIC', 'TRIM', 'SLOPE', 'MOMENT', 'INERTIA',
    'CG_', 'CP_', 'PRESSURE', 'TEMPERATURE', 'DENSITY',
    'GRAVITY', 'ACCEL', 'G_LOAD', 'LOAD_FACTOR',
    'SPECIFIC_IMPULSE', 'ISP', 'BURN_TIME', 'BURN_DURATION',
    'PROPELLANT', 'EMPTY_MASS', 'DRY_MASS', 'WET_MASS',
    'NOSE_RADIUS', 'BASE_AREA', 'REF_AREA', 'PLANFORM',
    'ASPECT_RATIO', 'FINENESS', 'CALIBER',
)

# UI-only variable name patterns — these are NOT physics.
# `_MAX_LENGTH`/`_MIN_LENGTH` (with NO trailing physical unit) are
# string/name validation limits (e.g. NAME_MAX_LENGTH), not a body length —
# a real physical length carries a unit suffix (BODY_LENGTH_M). Excluding the
# unit-less form keeps the gate honest (Rule #38) without masking real physics.
UI_PATTERNS = re.compile(
    r'(?:_COLOR|_PX|_MS|_DURATION|_DELAY|_OFFSET|_EASING|_SCALE'
    r'|_OPACITY|_WIDTH|_HEIGHT|_SIZE|_FONT|_GAP|_RADIUS'
    r'|_BORDER|_Z_INDEX|_ZINDEX|_TIMEOUT|_RETRY|_PORT'
    r'|_MAX_ITEMS|_PAGE_SIZE|_MAX_ROWS|_COLS|_ROWS'
    r'|_MAX_LENGTH|_MIN_LENGTH'
    r'|_TOP|_LEFT|_RIGHT|_BOTTOM|_PADDING|_MARGIN)$',
    re.IGNORECASE,
)

# Trivial literals that are always OK.
ALLOWED_LITERALS = frozenset({
    '0', '0.0', '0.', '1', '1.0', '1.', '-1', '-1.0', '-1.',
    '2', '2.0', '2.', '0.5',
})

# Waiver marker.
WAIVER_MARKER = "allow-hardcoded-physics:"

# Pattern: `const NAME: Record<...> = { ... }` or `const NAME = { ... }`
# We look for object literals with numeric values keyed by enum-like names.
# Simpler approach: find lines with `<key>: <number>` inside a const block
# whose variable name contains a PHYS_TOKEN.

# Match a const/let/var declaration with a physical-sounding name.
CONST_DECL_RE = re.compile(
    r'^\s*(?:export\s+)?(?:const|let|var)\s+'
    r'([A-Z][A-Z0-9_]*)'  # SCREAMING_SNAKE_CASE constant name
    r'\s*(?::[^=]+)?\s*=\s*\{',
)

# Match a key: numeric_literal line inside an object literal.
OBJ_ENTRY_RE = re.compile(
    r"^\s*[\w'\"]+:\s*"
    r"([-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)"
    r"\s*[,}]?\s*$"
)


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
        if part == 'dist' or part.startswith('build'):
            return True
    if path.name in EXCLUDED_FILE_PATTERNS:
        return True
    if path.name.endswith('.spec.ts') or path.name.endswith('.test.ts'):
        return True
    if '_test' in path.name or '.test.' in path.name:
        return True
    if '_generated' in path.name:
        return True
    return False


def _has_phys_token(name: str) -> bool:
    upper = name.upper()
    for token in PHYS_TOKENS:
        if token in upper:
            return True
    return False


def _is_ui_constant(name: str) -> bool:
    return bool(UI_PATTERNS.search(name))


def scan_ts_file(path: Path) -> list[dict]:
    """Scan a single TS file for hardcoded physics lookups."""
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        if WAIVER_MARKER in raw.lower():
            i += 1
            continue

        # Check if this line starts an object-literal const with a physical
        # name (`const NAME ... = {`).
        m = CONST_DECL_RE.match(raw)
        if m:
            var_name = m.group(1)
            if _has_phys_token(var_name) and not _is_ui_constant(var_name):
                # Check if the declaration line (or the line above it)
                # carries a waiver marker — if so, skip the entire block.
                decl_has_waiver = WAIVER_MARKER in raw.lower()
                if not decl_has_waiver and i > 0:
                    prev = lines[i - 1]
                    decl_has_waiver = WAIVER_MARKER in prev.lower()

                # Scan the object literal body for numeric entries.
                j = i + 1
                brace_depth = 1  # We saw the opening { on the decl line.
                while j < len(lines) and brace_depth > 0:
                    obj_line = lines[j]
                    if WAIVER_MARKER in obj_line.lower():
                        j += 1
                        continue
                    # Track braces.
                    brace_depth += obj_line.count('{') - obj_line.count('}')
                    if brace_depth <= 0:
                        break
                    # Check for key: numeric_literal entries.
                    if not decl_has_waiver:
                        om = OBJ_ENTRY_RE.match(obj_line)
                        if om:
                            literal = om.group(1)
                            if literal not in ALLOWED_LITERALS:
                                hits.append({
                                    'path': str(path),
                                    'lineno': j + 1,
                                    'var_name': var_name,
                                    'literal': literal,
                                    'line': obj_line.strip(),
                                })
                    j += 1
                i = j
                continue
            # An object-literal const whose name is not physical (or is a UI
            # constant) — nothing to scan; advance past this line.
            i += 1
            continue

        # Not an object-literal decl. Check for an inline scalar assignment to
        # a physical variable, e.g. `const FIN_EFFICIENCY = 0.85;`. (Same-line
        # waivers are already skipped at the top of the loop.)
        inline_m = re.match(
            r'^\s*(?:export\s+)?(?:const|let|var)\s+'
            r'([A-Z][A-Z0-9_]*)\s*(?::[^=]+)?=\s*'
            r'([-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*;?\s*$',
            raw,
        )
        if inline_m:
            vname = inline_m.group(1)
            literal = inline_m.group(2)
            if _has_phys_token(vname) and not _is_ui_constant(vname) \
                    and literal not in ALLOWED_LITERALS:
                hits.append({
                    'path': str(path),
                    'lineno': i + 1,
                    'var_name': vname,
                    'literal': literal,
                    'line': raw.strip(),
                })
        i += 1

    return hits


def scan_ts_tree(root: Path) -> list[dict]:
    """Scan all TS files in scope for hardcoded physics."""
    all_hits: list[dict] = []
    for scope in TS_SCOPE_DIRS:
        d = root / scope
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or path.suffix not in TS_EXTENSIONS:
                continue
            if _is_excluded(path):
                continue
            all_hits.extend(scan_ts_file(path))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Rule #37 TS-scope hardcoded-physics checker'
    )
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--report', action='store_true',
                        help='Advisory: print but exit 0 (default CI mode)')
    parser.add_argument('--strict', action='store_true',
                        help='Blocking: exit 1 on any finding')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_ts_tree(root)

    if args.json:
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #37 TS-Scope — {len(hits)} hardcoded physics candidate(s)")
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
                print(f"    L{h['lineno']:>4}: {h['var_name']} = {h['literal']}")
            print()
        print(f"  Summary: {len(hits)} hardcoded physical-constant lookup(s).")
        print("  Discriminator: 'if I change the rocket/target/geometry, must")
        print("  this value change? yes → derive it from the inputs'.")
        print("  Fix: derive from inputs, or add '// allow-hardcoded-physics:")
        print("  <reason>' + MOCK_DEBT::hardcoded_physics_debt.")
        print()
    else:
        print("✅ Rule #37 TS-Scope: no hardcoded physics in TS composer layer.")

    if hits and args.strict and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
