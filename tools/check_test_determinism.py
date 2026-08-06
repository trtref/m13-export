#!/usr/bin/env python3
"""check_test_determinism.py — Rule #20 / J-R7.11.2 CI gate.

Ensures tests themselves are deterministic:

  1. No `std::random_device` in C++ tests — use fixed seed via
     `std::mt19937_64 rng(42)` so failures are reproducible.

  2. No wall-clock assertions in C++ tests — `EXPECT_LT(elapsed, 100ms)`
     measured via `system_clock` flakes under CI load.  Use mocked clock
     or `steady_clock` for *timeout guards only* (not pass/fail criteria).

  3. No `random.random()` / `random.seed(None)` / bare `random.randint`
     in Python tests without explicit seed — use `random.seed(42)` or
     Hypothesis with `@settings(derandomize=True)`.

Scope:
  - core_cpp/tests/          (C++ GoogleTest)
  - embedded/tests/          (C++ embedded tests)
  - py_glue/tests/           (Python pytest)
  - web/tests/               (if present)

Scope exclusions:
  - _deps/, build/, node_modules/, __pycache__
  - *_generated.{cpp,py}

Waiver: `// allow-nondeterministic-test: <reason>` or
        `# allow-nondeterministic-test: <reason>` on the same line.

Exit codes:
    0 — no violations
    1 — violations found (CI blocker)

Usage:
    python3 tools/check_test_determinism.py
    python3 tools/check_test_determinism.py --report
    python3 tools/check_test_determinism.py path/to/dir/

@req SR-DETERMINISM-TEST-001 (J-R7.11.2 — Rule #20 test determinism)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# ── Pattern 1: std::random_device in C++ tests ─────────────────────
CPP_RNG_PATTERNS = [
    (re.compile(r'\bstd::random_device\b'), "std::random_device in test — use std::mt19937_64 rng(42)"),
    (re.compile(r'\bdefault_random_engine\b'), "default_random_engine in test — use std::mt19937_64 rng(seed)"),
    (re.compile(r'\brand\s*\(\s*\)'), "C rand() in test — use seeded mt19937_64"),
    (re.compile(r'\bsrand\s*\(\s*time'), "srand(time(...)) in test — use fixed seed"),
]

# ── Pattern 2: wall-clock assertions in C++ tests ──────────────────
CPP_CLOCK_ASSERT_PATTERNS = [
    (re.compile(r'(EXPECT_|ASSERT_)(LT|GT|LE|GE|EQ|NE)\s*\(.*chrono::system_clock'),
     "wall-clock assertion — use mocked clock or steady_clock timeout guard"),
    (re.compile(r'(EXPECT_|ASSERT_)(LT|GT|LE|GE|EQ|NE)\s*\(.*system_clock::now'),
     "wall-clock assertion — system_clock::now() in test assertion is non-deterministic"),
]

# ── Pattern 3: unseeded random in Python tests ─────────────────────
PY_RNG_PATTERNS = [
    (re.compile(r'\brandom\.random\s*\('), "random.random() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.randint\s*\('), "random.randint() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.uniform\s*\('), "random.uniform() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.choice\s*\('), "random.choice() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.shuffle\s*\('), "random.shuffle() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.sample\s*\('), "random.sample() without seed — add random.seed(42) in setup"),
    (re.compile(r'\brandom\.seed\s*\(\s*None\s*\)'), "random.seed(None) — use explicit seed"),
]

WAIVER_MARKER = "allow-nondeterministic-test:"

TEST_DIRS = [
    'core_cpp/tests',
    'embedded/tests',
    'py_glue/tests',
    'web/tests',
]

CPP_EXTENSIONS = frozenset(['.cpp', '.hpp', '.h', '.cc'])
PY_EXTENSIONS = frozenset(['.py'])

EXCLUDED_PARTS = frozenset([
    '_deps', 'build', 'node_modules', '__pycache__',
    '.git', '.venv', 'venv', 'dist',
])


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
    return False


def _is_generated(path: Path) -> bool:
    return '_generated' in path.name


def _file_has_seed(text: str) -> bool:
    """Check if a Python test file sets random.seed() with a value."""
    return bool(re.search(r'\brandom\.seed\s*\(\s*\d+\s*\)', text))


def scan_cpp_test(path: Path) -> list[dict]:
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    for lineno, line in enumerate(text.splitlines(), 1):
        if WAIVER_MARKER in line.lower():
            continue

        for pat, msg in CPP_RNG_PATTERNS:
            if pat.search(line):
                hits.append({
                    'path': str(path), 'lineno': lineno,
                    'line': line.rstrip(), 'pattern': 'cpp_rng',
                    'issue': msg,
                })
                break

        for pat, msg in CPP_CLOCK_ASSERT_PATTERNS:
            if pat.search(line):
                hits.append({
                    'path': str(path), 'lineno': lineno,
                    'line': line.rstrip(), 'pattern': 'cpp_clock_assert',
                    'issue': msg,
                })
                break

    return hits


def scan_py_test(path: Path) -> list[dict]:
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    # If the file already calls random.seed(N), all random.* calls are seeded
    has_seed = _file_has_seed(text)

    for lineno, line in enumerate(text.splitlines(), 1):
        if WAIVER_MARKER in line.lower():
            continue

        for pat, msg in PY_RNG_PATTERNS:
            if pat.search(line):
                # random.seed(None) is always bad
                if 'seed(None)' in line:
                    hits.append({
                        'path': str(path), 'lineno': lineno,
                        'line': line.rstrip(), 'pattern': 'py_rng',
                        'issue': msg,
                    })
                elif not has_seed:
                    hits.append({
                        'path': str(path), 'lineno': lineno,
                        'line': line.rstrip(), 'pattern': 'py_rng',
                        'issue': msg,
                    })
                break

    return hits


def scan_tree(root: Path) -> list[dict]:
    all_hits: list[dict] = []

    for test_dir in TEST_DIRS:
        d = root / test_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file():
                continue
            if _is_excluded(path):
                continue
            if _is_generated(path):
                continue

            if path.suffix in CPP_EXTENSIONS:
                all_hits.extend(scan_cpp_test(path))
            elif path.suffix in PY_EXTENSIONS:
                all_hits.extend(scan_py_test(path))

    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Rule #20 test determinism checker (J-R7.11.2)',
    )
    parser.add_argument(
        'root', nargs='?', default='.',
        help='Root directory to scan (default: current dir)',
    )
    parser.add_argument(
        '--report', action='store_true',
        help='Print findings but exit 0 (non-blocking mode)',
    )
    parser.add_argument(
        '--json', action='store_true',
        help='Output as JSON instead of human-readable',
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_tree(root)

    if args.json:
        import json
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #20 Test Determinism — {len(hits)} violation(s) found")
        print(f"{'='*70}\n")

        by_file: dict[str, list[dict]] = {}
        for h in hits:
            by_file.setdefault(h['path'], []).append(h)

        for fpath, file_hits in sorted(by_file.items()):
            rel = str(Path(fpath).relative_to(root))
            print(f"  {rel}")
            for h in file_hits:
                print(f"    L{h['lineno']:>4}: [{h['pattern']}] {h['issue']}")
                trimmed = h['line'].strip()
                if len(trimmed) > 100:
                    trimmed = trimmed[:97] + '...'
                print(f"          {trimmed}")
            print()

        print(f"  Total: {len(hits)} violation(s) in {len(by_file)} file(s)")
        print(f"\n  Fix: see AGENTS.md Rule #20 for correct patterns.")
        print(f"  Waiver: add '// allow-nondeterministic-test: <reason>' on the line.")
        print()
    else:
        print("✅ Rule #20 Test Determinism: all tests use fixed seeds / no wall-clock assertions.")

    if hits and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
