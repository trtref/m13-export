#!/usr/bin/env python3
"""check_portability.py — Rule #21 / J-R7.11.4 CI gate.

Enforces spatial portability for JIHAD C++: the same source must compile
on GCC + Clang + arm-none-eabi + Emscripten without change. Compiler
extensions that silently bind the code to one toolchain (or break the
binary layout across targets) are banned.

**Banned compiler-extension patterns** (blocking, in source scope):

  1. `__builtin_<x>` for the non-portable arithmetic/branch builtins:
     bswap / clz / ctz / popcount / expect / prefetch / unreachable.
     → use `<bit>` C++20 (`std::byteswap`, `std::countl_zero`),
       `[[likely]]`/`[[unlikely]]`, shift-and-or byte swaps, or
       `std::unreachable()` (C++23).
     NOTE: `__builtin_trap()` is *not* banned — it is the sanctioned
     freestanding fail-stop for `-fno-exceptions` ARM (Rule #12 + the
     JIHAD_THROW_OR_TRAP macro); it is portable across GCC/Clang/ARM.

  2. `__attribute__((packed))` — GCC/Clang-only, breaks MSVC + causes
     unaligned-access faults on Cortex-M.
     → `static_assert(sizeof + alignof)` + explicit padding.

  3. `#pragma pack` — MSVC-specific dialect, silently ignored elsewhere.
     → same explicit-padding + static_assert alternative.

  4. `__forceinline` / `__declspec` — MSVC-only.
     → `[[gnu::always_inline]]` only when justified, or plain `inline`.

  5. `-fpermissive` in CMakeLists / *.cmake — accepts non-ISO code,
     hiding portability bugs that only surface on a stricter compiler.

A separate **advisory** scan (`--raw-int`, never blocking) flags raw
`int`/`long`/`short`/`unsigned` numeric storage in DAL ≥ B hot paths
(use `std::int32_t` etc.). It is opt-in because loop counters make it
noisy; the allow-list is a future hardening (AGENTS.md Rule #21).

Scope (C++ source — NOT build dirs):
  - core_cpp/src, core_cpp/include
  - embedded/{drivers,runtime,rt,boards,protocols,bootloader,bus,hal,
    adapter,fc_stub,mock}
  - CMakeLists.txt / *.cmake under core_cpp/ + embedded/ (for -fpermissive)

Scope exclusions:
  - _deps/, build*/, node_modules/, 6DOF_v4_pure/, __pycache__, .git
  - *_generated.{cpp,hpp}
  - tests/, __tests__/, bench/

Comments are skipped: a `//` line, a `/* ... */` block, and a `` `...` ``
backtick span never trigger a hit. A `// allow-portability: <reason>`
marker on the same line waives it (register in
MOCK_DEBT.yaml::portability_waiver).

Exit codes:
    0 — no blocking violations (or all waived / --report)
    1 — blocking violations found

Usage:
    python3 tools/check_portability.py                # blocking scan
    python3 tools/check_portability.py --report        # print but exit 0
    python3 tools/check_portability.py --raw-int       # + advisory raw-int
    python3 tools/check_portability.py --json
    python3 tools/check_portability.py path/to/dir/    # custom scope

@req SR-PORTABILITY-GATE-001 (J-R7.11.4 — Rule #21 portability enforcement)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# ── Banned compiler extensions (blocking) ───────────────────────────
BUILTIN_RE = re.compile(
    r'\b__builtin_(?:bswap\w*|clz\w*|ctz\w*|popcount\w*|'
    r'expect|prefetch|unreachable)\b'
)
BUILTIN_MSG = (
    "non-portable __builtin — use <bit> (std::byteswap/countl_zero), "
    "[[likely]]/[[unlikely]], shift-and-or, or std::unreachable() (C++23)"
)

PACKED_RE = re.compile(r'__attribute__\s*\(\s*\(\s*packed\s*\)\s*\)')
PACKED_MSG = (
    "__attribute__((packed)) — breaks MSVC + unaligned faults on Cortex-M; "
    "use explicit padding + static_assert(sizeof + alignof)"
)

# Flag only the packing directive (push / numeric n) — `#pragma pack(pop)`
# merely restores the default alignment and is benign.
PRAGMA_PACK_RE = re.compile(r'#\s*pragma\s+pack\s*\(\s*(?:push|\d)')
PRAGMA_PACK_MSG = (
    "#pragma pack — MSVC dialect, silently ignored elsewhere; "
    "use explicit padding + static_assert(sizeof + alignof)"
)

MSVC_EXT_RE = re.compile(r'\b(?:__forceinline|__declspec)\b')
MSVC_EXT_MSG = (
    "__forceinline / __declspec — MSVC-only; use [[gnu::always_inline]] "
    "(when justified) or plain inline"
)

# ── CMake -fpermissive (blocking) ───────────────────────────────────
FPERMISSIVE_RE = re.compile(r'-fpermissive\b')
FPERMISSIVE_MSG = "-fpermissive accepts non-ISO code — hides portability bugs"

# ── Advisory raw-int (never blocking) ───────────────────────────────
# A declaration whose storage type is a raw native integer. Excludes the
# common false positives (loop counters / casts / template params) only
# crudely — this is why it is advisory, not blocking.
RAW_INT_RE = re.compile(
    r'^\s*(?:const\s+|static\s+|inline\s+|constexpr\s+)*'
    r'(?:unsigned\s+)?(?:int|long|short)\b'
    r'(?!\s*\w*_t\b)'              # not a *_t alias on this token
    r'\s+\w+\s*[=;]'              # a plain declaration `int foo = ...;`
)
RAW_INT_MSG = "raw native integer storage — use std::int32_t / std::uint64_t etc."

WAIVER_MARKER = "allow-portability:"

# ── Scope ───────────────────────────────────────────────────────────
CPP_SOURCE_DIRS = [
    'core_cpp/src',
    'core_cpp/include',
    'embedded/drivers',
    'embedded/runtime',
    'embedded/rt',
    'embedded/boards',
    'embedded/protocols',
    'embedded/bootloader',
    'embedded/bus',
    'embedded/hal',
    'embedded/adapter',
    'embedded/fc_stub',
    'embedded/mock',
    'shared/protocol',
]

# DAL ≥ B hot-path dirs (advisory raw-int scope only)
HOT_DIRS = (
    'core_cpp/src/nav',
    'core_cpp/src/gnc',
    'core_cpp/src/dynamics',
    'core_cpp/src/estimator',
    'embedded/drivers',
    'embedded/runtime',
    'embedded/rt',
)

CMAKE_DIRS = ['core_cpp', 'embedded']

CPP_EXTENSIONS = frozenset(['.cpp', '.hpp', '.h', '.cc', '.cxx'])
CMAKE_EXTENSIONS = frozenset(['.cmake'])
CMAKE_NAMES = frozenset(['CMakeLists.txt'])

EXCLUDED_PARTS = frozenset([
    '_deps', 'node_modules', '6DOF_v4_pure',
    '__pycache__', '.git', '.venv', 'venv', 'dist',
])


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
        if part == 'build' or part.startswith('build-') or part.startswith('cmake-build'):
            return True
    return False


def _is_test_or_bench(path: Path) -> bool:
    s = str(path)
    return (
        '/tests/' in s
        or '/__tests__/' in s
        or '/bench/' in s
        or path.name.startswith('test_')
    )


def _is_generated(path: Path) -> bool:
    return '_generated' in path.name


def _strip_backticks(line: str) -> str:
    """Blank out `...` spans so doc-comment examples don't trigger."""
    return re.sub(r'`[^`]*`', '``', line)


def scan_cpp_file(path: Path) -> list[dict]:
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    in_block_comment = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw

        # ── block-comment state machine (handles /* ... */) ──
        work = line
        if in_block_comment:
            end = work.find('*/')
            if end == -1:
                continue            # whole line still in comment
            work = work[end + 2:]
            in_block_comment = False
        # strip inline /* ... */ and detect an unterminated opener
        while True:
            start = work.find('/*')
            if start == -1:
                break
            end = work.find('*/', start + 2)
            if end == -1:
                work = work[:start]
                in_block_comment = True
                break
            work = work[:start] + ' ' + work[end + 2:]

        # a waiver marker anywhere on the raw line suppresses it
        if WAIVER_MARKER in line.lower():
            continue

        # drop a // line-comment tail so comment prose never triggers a hit
        code = work
        slash = code.find('//')
        if slash != -1:
            code = code[:slash]

        code = _strip_backticks(code)

        checks = (
            (BUILTIN_RE, 'builtin', BUILTIN_MSG),
            (PACKED_RE, 'packed', PACKED_MSG),
            (PRAGMA_PACK_RE, 'pragma_pack', PRAGMA_PACK_MSG),
            (MSVC_EXT_RE, 'msvc_ext', MSVC_EXT_MSG),
        )
        for pat, kind, msg in checks:
            if pat.search(code):
                hits.append({
                    'path': str(path), 'lineno': lineno,
                    'line': raw.rstrip(), 'pattern': kind, 'issue': msg,
                })

    return hits


def scan_cmake_file(path: Path) -> list[dict]:
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw
        stripped = line.lstrip()
        if stripped.startswith('#'):
            continue
        if WAIVER_MARKER in line.lower():
            continue
        if FPERMISSIVE_RE.search(line):
            hits.append({
                'path': str(path), 'lineno': lineno,
                'line': raw.rstrip(), 'pattern': 'fpermissive',
                'issue': FPERMISSIVE_MSG,
            })
    return hits


def scan_raw_int(path: Path) -> list[dict]:
    """Advisory only — raw native integer storage in hot-path files."""
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits
    for lineno, raw in enumerate(text.splitlines(), 1):
        code = raw.split('//', 1)[0]
        if WAIVER_MARKER in raw.lower():
            continue
        if RAW_INT_RE.match(code):
            hits.append({
                'path': str(path), 'lineno': lineno,
                'line': raw.rstrip(), 'pattern': 'raw_int', 'issue': RAW_INT_MSG,
            })
    return hits


def _iter_cpp(root: Path):
    for src_dir in CPP_SOURCE_DIRS:
        d = root / src_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or path.suffix not in CPP_EXTENSIONS:
                continue
            if _is_excluded(path) or _is_test_or_bench(path) or _is_generated(path):
                continue
            yield path


def scan_tree(root: Path, raw_int: bool = False) -> list[dict]:
    all_hits: list[dict] = []

    for path in _iter_cpp(root):
        all_hits.extend(scan_cpp_file(path))
        if raw_int:
            rel = str(path)
            if any(h in rel for h in HOT_DIRS):
                all_hits.extend(scan_raw_int(path))

    for cmake_dir in CMAKE_DIRS:
        d = root / cmake_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or _is_excluded(path):
                continue
            if path.suffix in CMAKE_EXTENSIONS or path.name in CMAKE_NAMES:
                all_hits.extend(scan_cmake_file(path))

    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(description='Rule #21 portability checker')
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--report', action='store_true',
                        help='Print findings but exit 0')
    parser.add_argument('--raw-int', action='store_true',
                        help='Also run the advisory raw-int scan (never blocking)')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_tree(root, raw_int=args.raw_int)

    # raw-int is advisory: it never causes a blocking failure.
    blocking = [h for h in hits if h['pattern'] != 'raw_int']

    if args.json:
        import json
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #21 Portability Checker — {len(hits)} finding(s)")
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
                tag = '[advisory]' if h['pattern'] == 'raw_int' else ''
                print(f"    L{h['lineno']:>4}: [{h['pattern']}]{tag} {h['issue']}")
            print()
        print(f"  Summary: {len(blocking)} blocking, "
              f"{len(hits) - len(blocking)} advisory")
        print("  Fix: see AGENTS.md Rule #21. Waiver: "
              "'// allow-portability: <reason>' + MOCK_DEBT::portability_waiver.")
        print()
    else:
        print("✅ Rule #21 Portability: no violations in source scope.")

    if blocking and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
