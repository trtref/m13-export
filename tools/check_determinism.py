#!/usr/bin/env python3
"""check_determinism.py — Rule #20 / J-R7.11.1 CI gate.

Enforces determinism discipline for DAL ≥ B flight code: same inputs +
same seeds → same outputs bit-identical across runs, builds, devices.

**4 banned patterns** (in hot-path scope):

  1. `std::random_device` / `default_random_engine` / `rand()` / `srand`
     → use `std::mt19937_64& rng` passed by reference (caller owns seed)

  2. `chrono::system_clock` / `.time_since_epoch()` / `time(NULL)` /
     `gettimeofday` (clock-as-seed or wall-clock in control flow)
     → use sim-time (`sim_.time()`), a fixed canonical seed
       (`seed.value_or(0x...)`), or `chrono::steady_clock` DURATIONS for
       diagnostics only (never `.time_since_epoch()` as a value / seed)

  3. `-Ofast` / `-ffast-math` / `-funsafe-math-optimizations`
     in CMakeLists.txt or .cmake files (FORBIDDEN flags)
     → use the 4 AGENTS.md §2 flags

  4. Mutable `static` variables in hot-path C++ (hidden global state)
     → use instance members (caller-owned state)
     Excludes: `static constexpr`, `static const`, `static inline`
       pure functions, `static_assert`, `static_cast`

  5. INCOMPLETE FP determinism set (J-FIX-AUDIT-2026-06-29, Finding #16) —
     any build invocation that sets `-ffp-contract=off` MUST carry all 4
     AGENTS.md §2 flags: `-ffp-contract=off -fno-fast-math
     -fno-associative-math -frounding-math`. Pattern 3 only catches FORBIDDEN
     flags; this catches a config that ships 2-of-4 (silently breaking R2
     4-axis parity). Invocation-scoped (balanced-paren body).

Scope (DAL ≥ B hot paths):
  - core_cpp/src/{nav,gnc,dynamics,estimator,sim,math,control,fdir,calibration}/
  - embedded/{drivers,runtime,rt,boards}/
  - CMakeLists.txt / *.cmake in core_cpp/, embedded/, py_glue/, web/
    (py_glue + web added J-FIX-AUDIT-2026-06-29 so the FP-presence check
     covers the pybind + WASM axes — both must build with the same 4 flags
     as the x86 ground-truth for ULP ≤ 4 parity)

Scope exclusions:
  - _deps/, build/, node_modules/, 6DOF_v4_pure/, __pycache__
  - *_generated.{cpp,hpp}
  - tests/, __tests__/, bench/

Waiver: add `// allow-nondeterminism: <reason>` on the same line.
Waivers should be registered in MOCK_DEBT.yaml::nondeterminism_waiver.

Exit codes:
    0 — no violations found (or all waived)
    1 — violations found (CI blocker)

Usage:
    python3 tools/check_determinism.py                # default scope
    python3 tools/check_determinism.py --report        # print but exit 0
    python3 tools/check_determinism.py path/to/dir/    # custom scope

@req SR-DETERMINISM-GATE-001 (J-R7.11.1 — Rule #20 determinism enforcement)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# ── Pattern 1: hidden RNG seed ──────────────────────────────────────
RNG_PATTERNS = [
    re.compile(r'\bstd::random_device\b'),
    re.compile(r'\bdefault_random_engine\b'),
    re.compile(r'\brand\s*\('),        # C rand()
    re.compile(r'\bsrand\s*\('),       # C srand()
]
RNG_MSG = "hidden RNG seed — use std::mt19937_64& passed by reference"

# ── Pattern 2: wall-clock in control flow ───────────────────────────
# `time_since_epoch()` converts ANY clock (system_clock, steady_clock,
# high_resolution_clock) into a raw absolute count. The only reason to do
# that in flight code is as an entropy source for seeding — which is exactly
# the non-deterministic anti-pattern (J-R7.49: navigation.cpp/truth_navigation.cpp
# defaulted an omitted RNG seed to `high_resolution_clock::now().time_since_epoch()`,
# slipping past the system_clock-only check). Legitimate diagnostic timing
# computes DURATIONS (`now() - t0`), never an epoch count, so banning
# `time_since_epoch()` in the hot path has no false positives (verified: 0 uses
# in core_cpp/src + embedded/{drivers,runtime,rt,boards} after J-R7.49).
CLOCK_PATTERNS = [
    re.compile(r'chrono::system_clock'),
    re.compile(r'\.time_since_epoch\s*\('),
    re.compile(r'\btime\s*\(\s*NULL\s*\)'),
    re.compile(r'\bgettimeofday\s*\('),
    re.compile(r'\bclock_gettime\s*\('),
]
CLOCK_MSG = (
    "wall-clock / clock-as-seed in control flow — use sim-time, a fixed "
    "canonical seed (seed.value_or(0x...)), or steady_clock DURATIONS for "
    "diagnostics only (never .time_since_epoch() as a value)"
)

# ── Pattern 3: fast-math flags ──────────────────────────────────────
FASTMATH_PATTERNS = [
    re.compile(r'-Ofast\b'),
    re.compile(r'-ffast-math\b'),
    re.compile(r'-funsafe-math-optimizations\b'),
]
FASTMATH_MSG = "non-deterministic FP flag — use the 4 AGENTS.md §2 flags"

# ── Pattern 5: FP determinism flag PRESENCE (J-FIX-AUDIT-2026-06-29) ─────
# Pattern 3 above only catches FORBIDDEN flags. It cannot catch a build config
# that carries an INCOMPLETE determinism set — e.g. `-ffp-contract=off
# -fno-fast-math` (2 of 4) instead of the full AGENTS.md §2 quartet. Finding #16:
# 5/6 targets shipped only 2 of 4 flags (only aarch64-linux + firmware_build.py
# linux toolchain were complete). The 2 missing flags:
#   -fno-associative-math  — no operand reassociation (already off under
#                            -fno-fast-math, but stated explicitly so a parent
#                            flag can never silently re-enable it)
#   -frounding-math        — no compile-time FP folding that assumes a fixed
#                            rounding mode (R2 4-axis parity needs identical
#                            code-gen across x86 / aarch64 / ARM / WASM / pybind)
#
# Rule: any build invocation (add_compile_options / target_compile_options /
# set(...CFLAGS...)) that sets the canonical anchor `-ffp-contract=off` MUST
# carry all 4. The presence check is invocation-scoped (balanced-paren body)
# so a file with two targets is checked target-by-target, not file-wide.
FP_ANCHOR = '-ffp-contract=off'
REQUIRED_FP_FLAGS = [
    '-ffp-contract=off',
    '-fno-fast-math',
    '-fno-associative-math',
    '-frounding-math',
]
FP_PRESENCE_MSG = (
    "incomplete FP determinism set — an invocation that sets -ffp-contract=off "
    "must carry all 4 AGENTS.md §2 flags (-ffp-contract=off -fno-fast-math "
    "-fno-associative-math -frounding-math), missing: {missing}"
)
_FP_INVOCATION_RE = re.compile(
    r'\b(?:add_compile_options|target_compile_options|set)\s*\('
)

# ── Pattern 4: mutable static in hot path ───────────────────────────
# Match `static <type> <name>` but exclude const/constexpr/inline/assert/cast
STATIC_MUTABLE_RE = re.compile(
    r'^\s*static\s+'
    r'(?!constexpr\b|const\b|inline\b|_assert\b|_cast\b|void\b)'
    r'(\w[\w:<>*&\s]*?)\s+(\w+)\s*[=;({]'
)
STATIC_MUTABLE_MSG = "mutable static variable — use instance member (caller-owned state)"

# Legitimate static-mutable patterns that are NOT hot-path state:
#  - board_init.cpp / sensor_buses_init.cpp: boot-phase driver instantiation
#    (allocated once before the verified scheduler/task activation boundary — Rule #26 allows)
#  - registry.cpp: singleton registries (static-init self-registration)
#  - freertos_host_stub.cpp: host-only test stubs (not flight code)
#  - std::atomic<>: typically lock-free hardware binding, not hidden state
STATIC_MUTABLE_EXCLUDED_FILES = frozenset([
    'board_init.cpp',
    'sensor_buses_init.cpp',
    'freertos_host_stub.cpp',
])

STATIC_MUTABLE_EXCLUDED_LINE_PATTERNS = [
    re.compile(r'static\s+AlgorithmRegistry\b'),   # singleton registry
    re.compile(r'static\s+std::atomic\b'),          # lock-free binding
    re.compile(r'static\s+std::mutex\b'),           # sync primitive (checked by Rule #26 separately)
]

WAIVER_MARKER = "allow-nondeterminism:"

# ── Scope ───────────────────────────────────────────────────────────

# C++ hot-path directories (relative to repo root)
CPP_HOT_DIRS = [
    'core_cpp/src/nav',
    'core_cpp/src/gnc',
    'core_cpp/src/dynamics',
    'core_cpp/src/estimator',
    'core_cpp/src/sim',
    'core_cpp/src/math',
    'core_cpp/src/control',
    'core_cpp/src/fdir',
    'core_cpp/src/calibration',
    'embedded/drivers',
    'embedded/runtime',
    'embedded/rt',
    'embedded/boards',
]

# CMake scope (for fast-math flags + FP-presence check).
# J-FIX-AUDIT-2026-06-29 (Finding #16): py_glue (pybind axis) + web (WASM
# orchestration) added so the presence check covers ALL 4-axis-parity build
# configs, not just core_cpp + embedded. The pybind module
# (py_glue/CMakeLists.txt) compiles the same C++ as the host ground-truth and
# MUST carry the same 4 FP flags for ULP ≤ 4 Python parity.
CMAKE_DIRS = [
    'core_cpp',
    'embedded',
    'py_glue',
    'web',
]

CPP_EXTENSIONS = frozenset(['.cpp', '.hpp', '.h', '.cc', '.cxx'])
CMAKE_EXTENSIONS = frozenset(['.cmake'])
CMAKE_NAMES = frozenset(['CMakeLists.txt'])

EXCLUDED_PARTS = frozenset([
    '_deps', 'build', 'node_modules', '6DOF_v4_pure',
    '__pycache__', '.git', '.venv', 'venv', 'dist',
])


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
    return False


def _is_test_or_bench(path: Path) -> bool:
    s = str(path)
    return (
        '/tests/' in s
        or '/__tests__/' in s
        or '/bench/' in s
        or '/test_' in path.name
        or path.name.startswith('test_')
    )


def _is_generated(path: Path) -> bool:
    return '_generated' in path.name


def _is_static_pure_function(line: str) -> bool:
    """Detect `static double foo(...)` — pure function, not mutable state."""
    stripped = line.strip()
    # If it has parentheses after the identifier, it's a function
    if re.search(r'static\s+\w[\w:<>*&\s]*\w+\s*\(', stripped):
        return True
    return False


def _is_static_assert_or_cast(line: str) -> bool:
    stripped = line.strip()
    return ('static_assert' in stripped or 'static_cast' in stripped)


def scan_cpp_file(path: Path) -> list[dict]:
    """Scan a C++ file for RNG / clock / mutable-static violations."""
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    for lineno, line in enumerate(text.splitlines(), 1):
        if WAIVER_MARKER in line.lower():
            continue

        # Pattern 1: RNG
        for pat in RNG_PATTERNS:
            if pat.search(line):
                hits.append({
                    'path': str(path),
                    'lineno': lineno,
                    'line': line.rstrip(),
                    'pattern': 'rng',
                    'issue': RNG_MSG,
                })
                break

        # Pattern 2: wall-clock
        for pat in CLOCK_PATTERNS:
            if pat.search(line):
                hits.append({
                    'path': str(path),
                    'lineno': lineno,
                    'line': line.rstrip(),
                    'pattern': 'clock',
                    'issue': CLOCK_MSG,
                })
                break

        # Pattern 4: mutable static
        if STATIC_MUTABLE_RE.search(line):
            if _is_static_assert_or_cast(line):
                continue
            if _is_static_pure_function(line):
                continue
            if path.name in STATIC_MUTABLE_EXCLUDED_FILES:
                continue
            if any(p.search(line) for p in STATIC_MUTABLE_EXCLUDED_LINE_PATTERNS):
                continue
            hits.append({
                'path': str(path),
                'lineno': lineno,
                'line': line.rstrip(),
                'pattern': 'static_mutable',
                'issue': STATIC_MUTABLE_MSG,
            })

    return hits


def _extract_fp_invocations(text: str) -> list[tuple[int, str]]:
    """Extract balanced-paren add_compile_options / target_compile_options /
    set(...) invocations.

    Returns (start_lineno, raw_span) pairs where raw_span runs from the
    invocation keyword through the END OF THE LINE containing the matching
    ``)`` — so a trailing ``# allow-nondeterminism:`` waiver on the closing
    line is visible to the waiver check. Handles multi-line invocations and
    nested parens (generator expressions). Comment stripping for the flag
    check is done by the caller on raw_span.
    """
    spans: list[tuple[int, str]] = []
    n = len(text)
    for m in _FP_INVOCATION_RE.finditer(text):
        open_idx = m.end() - 1  # index of the '('
        depth = 0
        i = open_idx
        while i < n:
            c = text[i]
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    break
            i += 1
        # Extend the span to the end of the line holding the closing ')' so a
        # trailing waiver comment is captured.
        eol = text.find('\n', i)
        if eol == -1:
            eol = n
        raw_span = text[m.start():eol]
        start_lineno = text.count('\n', 0, m.start()) + 1
        spans.append((start_lineno, raw_span))
    return spans


def scan_cmake_file(path: Path) -> list[dict]:
    """Scan a CMake file for fast-math flags (Pattern 3) + incomplete FP
    determinism sets (Pattern 5 — J-FIX-AUDIT-2026-06-29)."""
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    # Pattern 3: forbidden fast-math flags (line-scoped).
    for lineno, line in enumerate(text.splitlines(), 1):
        if WAIVER_MARKER in line.lower():
            continue
        for pat in FASTMATH_PATTERNS:
            if pat.search(line):
                hits.append({
                    'path': str(path),
                    'lineno': lineno,
                    'line': line.rstrip(),
                    'pattern': 'fastmath',
                    'issue': FASTMATH_MSG,
                })
                break

    # Pattern 5: incomplete FP determinism set (invocation-scoped).
    for start_lineno, raw_span in _extract_fp_invocations(text):
        # Waiver: a trailing `# allow-nondeterminism:` anywhere in the
        # invocation span (incl. the closing-paren line) suppresses the check.
        if WAIVER_MARKER in raw_span.lower():
            continue
        # Strip CMake `#` comments so a commented-out flag never satisfies the
        # anchor or the presence requirement.
        body = '\n'.join(ln.split('#', 1)[0] for ln in raw_span.splitlines())
        if FP_ANCHOR not in body:
            continue
        missing = [f for f in REQUIRED_FP_FLAGS if f not in body]
        if missing:
            hits.append({
                'path': str(path),
                'lineno': start_lineno,
                'line': f"(invocation setting {FP_ANCHOR})",
                'pattern': 'fp_presence',
                'issue': FP_PRESENCE_MSG.format(missing=', '.join(missing)),
            })

    return hits


def scan_tree(root: Path) -> list[dict]:
    all_hits: list[dict] = []

    # Scan C++ hot-path files
    for hot_dir in CPP_HOT_DIRS:
        d = root / hot_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file():
                continue
            if path.suffix not in CPP_EXTENSIONS:
                continue
            if _is_excluded(path):
                continue
            if _is_test_or_bench(path):
                continue
            if _is_generated(path):
                continue
            all_hits.extend(scan_cpp_file(path))

    # Scan CMake files for fast-math
    for cmake_dir in CMAKE_DIRS:
        d = root / cmake_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file():
                continue
            if _is_excluded(path):
                continue
            is_cmake = (
                path.suffix in CMAKE_EXTENSIONS
                or path.name in CMAKE_NAMES
            )
            if not is_cmake:
                continue
            all_hits.extend(scan_cmake_file(path))

    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Rule #20 determinism checker (J-R7.11.1)',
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
        print(f"  Rule #20 Determinism Checker — {len(hits)} violation(s) found")
        print(f"{'='*70}\n")

        by_pattern: dict[str, int] = {}
        by_file: dict[str, list[dict]] = {}
        for h in hits:
            by_pattern[h['pattern']] = by_pattern.get(h['pattern'], 0) + 1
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

        print(f"  Summary: {len(hits)} violation(s) in {len(by_file)} file(s)")
        for pat, count in sorted(by_pattern.items()):
            print(f"    {pat}: {count}")
        print(f"\n  Fix: see AGENTS.md Rule #20 for correct patterns.")
        print(f"  Waiver: add '// allow-nondeterminism: <reason>' on the line.")
        print()
    else:
        print("✅ Rule #20 Determinism: no violations in hot-path scope.")

    if hits and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
