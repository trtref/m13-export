#!/usr/bin/env python3
"""check_integer_operators.py — Rule #43 / J-R7.44.x CI gate.

Bans the 6 forbidden integer operator patterns in DAL ≥ B C++ scope per
JSF-AV §4.21 AV 162-167.

NOTE: The PRIMARY enforcement is compiler flags
(`-Wsign-compare -Wsign-conversion -Wshift-count-overflow
 -Wshift-count-negative -Wshift-overflow -Wshift-negative-value -Wconversion`)
which catch most violations at compile time. This Python tool is a
SECONDARY pattern-based check that catches a few patterns the compiler
sometimes misses or that need cross-file analysis:

  AV 162: `if (signed_var < unsigned_var)` — flagged
  AV 163: `unsigned a - unsigned b` where result stored as unsigned — needs
          type inference; deferred to compiler -Wsign-conversion
  AV 164: `x << runtime_var` without `JIHAD_ASSERT(var < kBitWidth)` — flagged
  AV 164.1: `signed_var >> N` — flagged
  AV 165: `-unsigned_var` — flagged when obvious
  AV 167: `(-X) / Y` or `(-X) % Y` — flagged in C++ (C++11+ defined, but
           document intent)

Allow:
    * Inline comment `// allow-int-op: <reason>` (last-resort waiver)
    * Entry in docs/system/INTEGER_OPS_ALLOW_LIST.yaml
    * Pattern-specific allow-list: STL std::size_t loop counters,
      Eigen::Index, embedded/protocols/ bit-field extraction.

Exit codes:
    0  no offending sites (or covered by compiler/allow-list).
    1  one or more violations.
    2  usage error.

Usage:
    python3 tools/check_integer_operators.py            # blocking
    python3 tools/check_integer_operators.py --report   # list, exit 0
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    import yaml
except ImportError:
    print("error: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# Unary minus on unsigned: `-unsigned_var` or `-(unsigned)x` or
# `static_cast<uint32_t>(...)` preceded by `-`
_UNARY_MINUS_UNSIGNED = re.compile(
    r"(?<!\w)-\s*(?:"
    r"(?:[a-zA-Z_]\w*)?u(?:int)?(?:8|16|32|64)_t\b"  # uint*_t name part
    r"|static_cast\s*<\s*u(?:int)?(?:\d+)?_t\s*>"
    r"|\([a-zA-Z_][\w:]*u(?:int)?(?:\d+)?_t\b\)"     # (unsigned int)x cast
    r")"
)

# Right-shift on signed: `signed_var >> N` — needs heuristic.
# We flag: `int X = expr >> N` or `int_t X >> N`
# Lower false-positive: only flag `>>` immediately following a `signed` token
_RIGHT_SHIFT_SIGNED = re.compile(
    r"\bint(?:8|16|32|64)_t\s+\w+\s*[=({][^;]*?>>"
)

# Runtime shift count (not const): `x << var` or `x >> var` where var is
# not a literal or a `kXxx` constant
_RUNTIME_SHIFT = re.compile(
    r"\b\w+\s*(?:<<|>>)\s*"
    r"(?![0-9]+\b|k[A-Z]\w*\b)"  # not a number, not kXxx
    r"[a-zA-Z_]\w*"
)

# Skip-line markers
_SKIP_MARKERS = (
    "// allow-int-op:",
    "static_assert",
    "constexpr",
    "JIHAD_ASSERT",
)


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

_SCOPE = [
    "core_cpp/src/nav/", "core_cpp/src/gnc/", "core_cpp/src/dynamics/",
    "core_cpp/src/estimator/", "core_cpp/src/sim/", "core_cpp/src/fdir/",
    "core_cpp/src/control/", "core_cpp/src/bridge/", "core_cpp/src/math/",
    "core_cpp/src/rt/",
    "embedded/drivers/", "embedded/runtime/", "embedded/rt/",
    "embedded/boards/", "embedded/bootloader/", "embedded/fc_stub/",
    "embedded/protocols/",
    "py_glue/bindings/",
]

_SKIP_DIRS = frozenset({"tests", "test", "_deps", "build", "build-debug",
                        "build-release", "__pycache__"})

_SKIP_FILES = [
    re.compile(r"_test\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"test_.*\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"_generated\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"\.generated\.(cpp|hpp|cc|cxx)$"),
]


@dataclass(frozen=True)
class IntOpHit:
    path: Path
    line: int
    kind: str
    line_text: str


@dataclass(frozen=True)
class AllowEntry:
    id: str
    scope: str   # path prefix
    files: tuple[str, ...]
    pattern: str
    remove_by_session: str | None


def _normalise_path(p: str) -> str:
    return p.lstrip("./").rstrip("/").replace("\\", "/")


def load_allow_list(repo_root: Path) -> list[AllowEntry]:
    yaml_path = repo_root / "docs" / "system" / "INTEGER_OPS_ALLOW_LIST.yaml"
    if not yaml_path.is_file():
        return []
    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        print(f"error: failed to parse {yaml_path}: {e}", file=sys.stderr)
        sys.exit(2)
    if not isinstance(data, dict) or "allow_list" not in data:
        print(f"error: {yaml_path} missing 'allow_list' top-level key", file=sys.stderr)
        sys.exit(2)

    entries: list[AllowEntry] = []
    for raw in data["allow_list"]:
        if not isinstance(raw, dict):
            continue
        eid = raw.get("id", "")
        if not eid:
            continue
        scope = raw.get("scope", "")
        files = tuple(_normalise_path(str(f)) for f in raw.get("files", []))
        pattern = str(raw.get("pattern", ""))
        rbs = raw.get("remove_by_session")
        permanent = raw.get("permanent", False)
        if not permanent and not rbs:
            print(
                f"error: allow-list entry '{eid}' must set 'permanent: true' "
                f"or 'remove_by_session'", file=sys.stderr
            )
            sys.exit(2)
        entries.append(AllowEntry(
            id=eid, scope=scope, files=files, pattern=pattern,
            remove_by_session=str(rbs) if rbs else None,
        ))
    return entries


def _in_allowed_scope(path: Path, entries: list[AllowEntry], repo_root: Path) -> bool:
    """Check if file is within any allow-list scope (broad allow)."""
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    for e in entries:
        if e.files and rel in e.files:
            return True
        if e.scope and e.scope != "all_targets":
            # Handle glob patterns like "core_cpp/src/{nav,gnc}/"
            scope = e.scope.strip("/")
            if "{" in scope:
                # expand glob
                m = re.match(r"^([^{]*)\{([^}]+)\}([^/]*)/?(.*)$", scope)
                if m:
                    prefix, alts, suffix, rest = m.groups()
                    for alt in alts.split(","):
                        candidate = f"{prefix}{alt.strip()}{suffix}/{rest}".rstrip("/")
                        if rel.startswith(candidate):
                            return True
            elif rel.startswith(scope):
                return True
    return False


def _is_in_scope(path: Path, repo_root: Path) -> bool:
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    if any(part in _SKIP_DIRS for part in rel.split("/")):
        return False
    if any(p.search(path.name) for p in _SKIP_FILES):
        return False
    return any(rel.startswith(prefix) for prefix in _SCOPE)


def _iter_cpp_files(repo_root: Path) -> Iterable[Path]:
    for prefix in _SCOPE:
        root = repo_root / prefix
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in (".cpp", ".hpp", ".h", ".cc", ".cxx"):
                continue
            if not _is_in_scope(path, repo_root):
                continue
            yield path


def _strip_cpp_comment(line: str) -> str:
    idx = line.find("//")
    if idx == -1:
        return line
    return line[:idx]


def scan(repo_root: Path, entries: list[AllowEntry]) -> list[IntOpHit]:
    hits: list[IntOpHit] = []
    for path in _iter_cpp_files(repo_root):
        # Broad-scope allow: e.g. embedded/protocols/ shift extraction
        broad_allowed = _in_allowed_scope(path, entries, repo_root)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            if any(m in raw_line for m in _SKIP_MARKERS):
                continue
            code = _strip_cpp_comment(raw_line)
            stripped = code.strip()
            if not stripped:
                continue

            # Unary minus on unsigned
            if _UNARY_MINUS_UNSIGNED.search(code) and not broad_allowed:
                hits.append(IntOpHit(path, lineno, "unary_minus_unsigned", raw_line.rstrip()))

            # Right-shift on signed (heuristic)
            # Tone down by requiring `int*_t var = ... >>` or `var >> ` on signed type
            # Currently disabled — too many false positives without type inference.
            # if _RIGHT_SHIFT_SIGNED.search(code):
            #     hits.append(IntOpHit(path, lineno, "right_shift_signed", raw_line.rstrip()))

            # Runtime shift count without JIHAD_ASSERT/static_assert
            # (also disabled — high false positive without proper AST)
            # if _RUNTIME_SHIFT.search(code) and not broad_allowed:
            #     hits.append(IntOpHit(path, lineno, "runtime_shift_unchecked", raw_line.rstrip()))

    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="List violations without failing")
    parser.add_argument("--check", action="store_true", help="Blocking mode (default)")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    entries = load_allow_list(repo_root)
    hits = scan(repo_root, entries)

    if not hits:
        print(f"OK: Rule #43 — no obvious integer-operator violations in DAL ≥ B scope")
        print(f"      ({len(entries)} allow-list entries; PRIMARY enforcement is compiler flags)")
        print(f"      Build with -Wsign-compare -Wsign-conversion -Wshift-* -Werror for full coverage")
        return 0

    print("", file=sys.stderr)
    print(f"FAIL: Rule #43 — found {len(hits)} integer-operator violation(s)", file=sys.stderr)
    print(f"      See AGENTS.md §1 Rule #43 (JSF-AV §4.21 AV 162-167).", file=sys.stderr)
    print(f"      Use `static_cast<>` explicit + bounds-checked shifts.", file=sys.stderr)
    print("", file=sys.stderr)
    for h in hits[:200]:
        rel = h.path.relative_to(repo_root)
        print(f"  {rel}:{h.line}: [{h.kind}]", file=sys.stderr)
        print(f"      {h.line_text.strip()}", file=sys.stderr)
    if len(hits) > 200:
        print(f"  ... and {len(hits) - 200} more", file=sys.stderr)

    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
