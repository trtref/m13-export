#!/usr/bin/env python3
"""check_wire_format_static_assert.py — Rule #21 / J-R7.11.6 CI gate.

Locks the binary-layout invariant for packed wire/persistence structs: a
struct whose layout is the on-wire / on-flash / register byte contract MUST
carry a `static_assert(sizeof(<Struct>) == N)` so a silent layout drift
(a reordered/added field, a compiler padding change) fails at compile time
instead of corrupting the binary format between the host and the target.

Scope of the BLOCKING check — packed structs only (zero false positives):
a `struct` declared inside a `#pragma pack(push, ...)` / `#pragma pack(pop)`
block, OR with `__attribute__((packed))`, is by definition a binary-layout
contract. Every such struct must have a `static_assert(sizeof(<Name>)` for
its own name somewhere in the same file. Non-packed / parsed/decoded host
structs (e.g. a UBX `Pvt` decode result) are NOT binary contracts and are
left alone — this is why the gate keys on packing, not on "has fixed-width
fields" (which would false-positive on every decode struct).

Scope dirs:
  - embedded/ (drivers, protocols, bootloader, bus, runtime, rt, boards, hal)
  - core_cpp/include/jihad/{control,io,mdb,bridge}
  - shared/protocol

Exclusions: _deps/, build*/, node_modules/, 6DOF_v4_pure/, tests/, generated.
Waiver: `// allow-wire-format: <reason>` on the struct line.

Exit codes:
    0 — every packed struct is size-locked (or --report)
    1 — a packed struct is missing its static_assert(sizeof)

Usage:
    python3 tools/check_wire_format_static_assert.py
    python3 tools/check_wire_format_static_assert.py --report
    python3 tools/check_wire_format_static_assert.py --json

@req SR-PORTABILITY-GATE-003 (J-R7.11.6 — Rule #21 wire-format size lock)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PRAGMA_PUSH_RE = re.compile(r'#\s*pragma\s+pack\s*\(\s*push')
PRAGMA_POP_RE = re.compile(r'#\s*pragma\s+pack\s*\(\s*pop')
# `struct Name {` or `struct __attribute__((packed)) Name {` / `: Base {`
STRUCT_RE = re.compile(
    r'^\s*struct\s+(?:__attribute__\s*\(\(.*?\)\)\s*)?([A-Za-z_]\w*)\b')
ATTR_PACKED_RE = re.compile(r'__attribute__\s*\(\s*\(\s*packed\s*\)\s*\)')
WAIVER_MARKER = "allow-wire-format:"

SCOPE_DIRS = [
    'embedded/drivers',
    'embedded/protocols',
    'embedded/bootloader',
    'embedded/bus',
    'embedded/runtime',
    'embedded/rt',
    'embedded/boards',
    'embedded/hal',
    'core_cpp/include/jihad/control',
    'core_cpp/include/jihad/io',
    'core_cpp/include/jihad/mdb',
    'core_cpp/include/jihad/bridge',
    'shared/protocol',
]

HDR_EXTENSIONS = frozenset(['.hpp', '.h', '.hxx'])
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
    return '/tests/' in s or '/__tests__/' in s or path.name.startswith('test_')


def find_packed_structs(text: str) -> list[tuple[str, int]]:
    """Return (struct_name, lineno) for every packed struct in *text*.

    A struct is "packed" if it is inside an open `#pragma pack(push)` block
    or carries `__attribute__((packed))`.
    """
    out: list[tuple[str, int]] = []
    pack_depth = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        # Pack depth is tracked unconditionally so push/pop always balance,
        # even if a pragma line carries some other gate's waiver comment.
        if PRAGMA_PUSH_RE.search(line):
            pack_depth += 1
            continue
        if PRAGMA_POP_RE.search(line):
            pack_depth = max(0, pack_depth - 1)
            continue
        m = STRUCT_RE.match(line)
        if m:
            # A `// allow-wire-format:` on the struct line exempts that struct.
            if WAIVER_MARKER in line.lower():
                continue
            packed = pack_depth > 0 or ATTR_PACKED_RE.search(line) is not None
            if packed:
                out.append((m.group(1), lineno))
    return out


def has_size_assert(text: str, struct_name: str) -> bool:
    """True if the file static_asserts sizeof(<struct_name>) anywhere."""
    pat = re.compile(
        r'static_assert\s*\(\s*sizeof\s*\(\s*' + re.escape(struct_name) + r'\s*\)')
    return pat.search(text) is not None


def scan_file(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    hits: list[dict] = []
    for name, lineno in find_packed_structs(text):
        if not has_size_assert(text, name):
            hits.append({
                'path': str(path), 'lineno': lineno, 'struct': name,
                'issue': f"packed struct '{name}' has no static_assert(sizeof({name}))",
            })
    return hits


def scan_tree(root: Path) -> list[dict]:
    all_hits: list[dict] = []
    for scope in SCOPE_DIRS:
        d = root / scope
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or path.suffix not in HDR_EXTENSIONS:
                continue
            if _is_excluded(path) or _is_test(path) or '_generated' in path.name:
                continue
            all_hits.extend(scan_file(path))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(description='Rule #21 wire-format size-lock checker')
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
        print(f"  Rule #21 Wire-Format Size Lock — {len(hits)} packed struct(s) unlocked")
        print(f"{'='*70}\n")
        for h in hits:
            try:
                rel = str(Path(h['path']).relative_to(root))
            except ValueError:
                rel = h['path']
            print(f"  {rel}:{h['lineno']}: {h['issue']}")
        print("\n  Fix: add `static_assert(sizeof(<Struct>) == N, \"...\");` after the")
        print("  struct (the binary-layout contract). See gain_table.hpp / "
              "ubx_messages.hpp.")
        print("  Waiver: `// allow-wire-format: <reason>` on the struct line.")
        print()
    else:
        print("✅ Rule #21 Wire-Format: every packed struct is size-locked.")

    if hits and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
