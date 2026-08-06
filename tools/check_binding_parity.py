#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-WEP — pybind ⇄ embind binding-parity audit + drift gate.

The browser-side WASM Simulator (``core_cpp/src/wasm/wasm_sim_bindings.cpp``)
must expose the same surface as the server-side pybind Simulator
(``py_glue/bindings/jihad_py_module.cpp``) so an in-browser preview has
the same physical knowledge as the server-side run. The historical drift
(pattern P7 in [[seven-systemic-gap-patterns]]) lets a server-side
``Simulator::set_X`` method ship without a WASM mirror, and the browser
preview silently lies about the parameter the operator just edited.

This tool addresses both pieces:

  * **Audit (default mode).** Diff the two binding files and emit a
    human-readable report (``--report PATH``) listing every server-side
    method, presence/absence in embind, and any explicit ignore-list
    entry.

  * **Strict (--check).** Exit non-zero if any pybind ``Simulator``
    method is missing from embind without an entry in
    ``docs/system/BINDING_PARITY_IGNORE.yaml``. Suitable for ``local_ci``
    and CI.

Usage::

    # Audit to stdout
    tools/check_binding_parity.py

    # Strict gate (CI). Exit 1 on any unjustified diff.
    tools/check_binding_parity.py --check

The "ignore list" is the explicit escape hatch for server-only methods
(dataset writers, large-result returners, debug accessors). Every entry
must carry a one-sentence ``rationale`` so the next reader understands
WHY the asymmetry is intentional. Schema lives in
``docs/system/BINDING_PARITY_IGNORE.yaml``.

This file uses ONLY the Python standard library — no PyYAML dependency
— so it runs from a fresh checkout. The ignore file is loaded by a
tiny hand-rolled flat-list parser (we control the schema).
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
PYBIND_PATH = REPO_ROOT / "py_glue" / "bindings" / "jihad_py_module.cpp"
EMBIND_PATH = REPO_ROOT / "core_cpp" / "src" / "wasm" / "wasm_sim_bindings.cpp"
IGNORE_PATH = REPO_ROOT / "docs" / "system" / "BINDING_PARITY_IGNORE.yaml"

# ---------------------------------------------------------------------------
# Pybind extraction — Simulator class block + method names
# ---------------------------------------------------------------------------

# Multi-line aware match: ``.def("name"`` or ``.def(\n   "name"``.
# We deliberately accept multi-line whitespace between ``.def(`` and the
# opening quote of the method name. The body of the call is ignored.
_PY_DEF_RX = re.compile(
    r"""\.\s*def\s*           # .def
        \(\s*                  # opening paren
        "([A-Za-z_][A-Za-z0-9_]*)"   # the quoted method name
    """,
    re.VERBOSE | re.DOTALL,
)

# ``.def_property_readonly("name", ...)`` is treated the same as ``.def`` —
# both surface a Python attribute that callers depend on.
_PY_PROP_RX = re.compile(
    r"""\.\s*def_property_readonly\s*
        \(\s*
        "([A-Za-z_][A-Za-z0-9_]*)"
    """,
    re.VERBOSE | re.DOTALL,
)

# Match the Simulator class opening line (start anchor for the block) and
# the terminating semicolon (end anchor). The block is a chain of `.def`
# calls bracketed by these two anchors.
_PY_SIM_OPEN_RX = re.compile(
    r"(?:py::)?class_\s*<\s*jihad::sim::Simulator\s*>\s*\([^)]*\)\s*"
)


def _strip_line_comments(line: str) -> str:
    """Drop everything from the first ``//`` not inside a string."""
    out = []
    in_str = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_str:
            if ch == "\\" and i + 1 < len(line):
                out.append(ch)
                out.append(line[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            out.append(ch)
        else:
            if ch == '"':
                in_str = True
                out.append(ch)
            elif ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def _find_chain_end(src: str, start: int) -> int:
    """Return the index of the chain-terminating ``;`` for a class block.

    Walks char-by-char from ``start`` tracking paren depth (ignoring
    chars inside string literals and ``//`` line comments). The chain
    semicolon is the first ``;`` at paren depth 0 after we have re-entered
    depth 0 at least once (i.e. after the opening class ``(...)`` closes
    and at least one ``.def(...)`` chained call has opened and closed).
    """
    depth = 0
    in_str = False
    in_line_comment = False
    seen_open = False
    i = start
    n = len(src)
    while i < n:
        ch = src[i]
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            depth += 1
            seen_open = True
        elif ch == ")":
            depth -= 1
        elif ch == ";" and depth == 0 and seen_open:
            return i + 1
        i += 1
    return n


def _extract_simulator_block(src: str) -> str:
    """Return the substring covering ``py::class_<jihad::sim::Simulator>``."""
    m = _PY_SIM_OPEN_RX.search(src)
    if not m:
        raise SystemExit(
            f"FATAL: could not find py::class_<jihad::sim::Simulator>(...) in {PYBIND_PATH}"
        )
    end = _find_chain_end(src, m.start())
    return src[m.start() : end]


def extract_pybind_simulator_methods(path: Path = PYBIND_PATH) -> set[str]:
    src = path.read_text(encoding="utf-8")
    block = _extract_simulator_block(src)
    names = set()
    for rx in (_PY_DEF_RX, _PY_PROP_RX):
        for m in rx.finditer(block):
            names.add(m.group(1))
    return names


# ---------------------------------------------------------------------------
# Embind extraction — SimulatorJs class
# ---------------------------------------------------------------------------

_EM_FUNCTION_RX = re.compile(
    r"""\.\s*function\s*
        \(\s*
        "([A-Za-z_][A-Za-z0-9_]*)"
    """,
    re.VERBOSE | re.DOTALL,
)

_EM_PROPERTY_RX = re.compile(
    r"""\.\s*property\s*
        \(\s*
        "([A-Za-z_][A-Za-z0-9_]*)"
    """,
    re.VERBOSE | re.DOTALL,
)

_EM_SIM_OPEN_RX = re.compile(
    r"class_\s*<\s*SimulatorJs\s*>\s*\(\s*\"Simulator\"\s*\)"
)


def _extract_simulator_js_block(src: str) -> str:
    m = _EM_SIM_OPEN_RX.search(src)
    if not m:
        raise SystemExit(
            f"FATAL: could not find class_<SimulatorJs>(\"Simulator\") in {EMBIND_PATH}"
        )
    end = _find_chain_end(src, m.start())
    return src[m.start() : end]


def extract_embind_simulator_methods(path: Path = EMBIND_PATH) -> set[str]:
    src = path.read_text(encoding="utf-8")
    block = _extract_simulator_js_block(src)
    names = set()
    for rx in (_EM_FUNCTION_RX, _EM_PROPERTY_RX):
        for m in rx.finditer(block):
            names.add(m.group(1))
    return names


# ---------------------------------------------------------------------------
# Name normalization — pybind uses snake_case, embind camelCase.
# Map embind→pybind so the diff compares like for like.
# ---------------------------------------------------------------------------

def camel_to_snake(name: str) -> str:
    """Convert ``camelCase`` → ``snake_case``. Idempotent on snake input."""
    out = []
    for i, ch in enumerate(name):
        if ch.isupper() and i > 0 and not name[i - 1].isupper():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


# ---------------------------------------------------------------------------
# Ignore list — hand-rolled minimal YAML reader for our flat schema.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IgnoreEntry:
    method_name: str
    rationale: str
    owner: str
    added_in: str


def load_ignore_list(path: Path = IGNORE_PATH) -> dict[str, IgnoreEntry]:
    """Parse the flat-list YAML. Schema::

        entries:
          - method_name: foo_bar
            rationale: server-only dataset writer; consumes pandas
            owner: J-WEP
            added_in: 2026-06-20
    """
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    entries: dict[str, IgnoreEntry] = {}
    current: dict[str, str] = {}

    def flush() -> None:
        if not current:
            return
        required = {"method_name", "rationale", "owner", "added_in"}
        missing = required - current.keys()
        if missing:
            raise SystemExit(
                f"BINDING_PARITY_IGNORE.yaml: entry missing required fields {missing}: {current}"
            )
        entry = IgnoreEntry(**{k: current[k] for k in required})
        entries[entry.method_name] = entry

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if line.startswith("entries:"):
            continue
        if line.lstrip().startswith("- "):
            flush()
            current = {}
            tail = line.lstrip()[2:]
            if ":" in tail:
                k, _, v = tail.partition(":")
                current[k.strip()] = v.strip().strip('"').strip("'")
            continue
        if ":" in line:
            k, _, v = line.partition(":")
            current[k.strip()] = v.strip().strip('"').strip("'")
    flush()
    return entries


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Diff:
    pybind_only: tuple[str, ...]      # methods in pybind, NOT in embind, NOT ignored
    ignored: tuple[str, ...]           # methods in pybind, NOT in embind, ignored
    embind_only: tuple[str, ...]      # methods in embind, NOT in pybind
    common: tuple[str, ...]            # methods present in both


def compute_diff(
    pybind: set[str],
    embind: set[str],
    ignore: dict[str, IgnoreEntry],
) -> Diff:
    embind_as_snake = {camel_to_snake(n) for n in embind}
    pybind_only_raw = pybind - embind_as_snake
    pybind_only = tuple(sorted(n for n in pybind_only_raw if n not in ignore))
    ignored = tuple(sorted(n for n in pybind_only_raw if n in ignore))
    embind_only = tuple(sorted(n for n in embind if camel_to_snake(n) not in pybind))
    common = tuple(sorted(pybind & embind_as_snake))
    return Diff(pybind_only=pybind_only, ignored=ignored, embind_only=embind_only, common=common)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def render_report(diff: Diff, ignore: dict[str, IgnoreEntry]) -> str:
    lines: list[str] = []
    lines.append("# Binding parity report — Simulator surface")
    lines.append("")
    lines.append("Generated by `tools/check_binding_parity.py`. Compares the")
    lines.append(
        "pybind ``py::class_<jihad::sim::Simulator>`` surface against the embind")
    lines.append("``class_<SimulatorJs>(\"Simulator\")`` surface; name comparison is")
    lines.append("snake_case-normalized (embind uses camelCase).")
    lines.append("")
    lines.append(f"- pybind methods: {len(diff.common) + len(diff.pybind_only) + len(diff.ignored)}")
    lines.append(f"- embind methods (incl. embind-only): {len(diff.common) + len(diff.embind_only)}")
    lines.append(f"- common to both: {len(diff.common)}")
    lines.append(f"- pybind-only (UNJUSTIFIED diff — fail the gate): {len(diff.pybind_only)}")
    lines.append(f"- pybind-only (justified by ignore list): {len(diff.ignored)}")
    lines.append(f"- embind-only: {len(diff.embind_only)}")
    lines.append("")
    if diff.pybind_only:
        lines.append("## Pybind methods MISSING from embind (no ignore entry)")
        lines.append("")
        lines.append("These break parity (pattern P7). Either mirror them in")
        lines.append("`core_cpp/src/wasm/wasm_sim_bindings.cpp` OR add an entry to")
        lines.append("`docs/system/BINDING_PARITY_IGNORE.yaml` with a rationale.")
        lines.append("")
        for n in diff.pybind_only:
            lines.append(f"- `{n}`")
        lines.append("")
    if diff.ignored:
        lines.append("## Pybind methods intentionally NOT mirrored (ignore list)")
        lines.append("")
        for n in diff.ignored:
            e = ignore[n]
            lines.append(f"- `{n}` — {e.rationale} ({e.owner}, added {e.added_in})")
        lines.append("")
    if diff.embind_only:
        lines.append("## Embind-only methods (no pybind counterpart)")
        lines.append("")
        lines.append("Rare. Check whether the server side should also expose it.")
        lines.append("")
        for n in diff.embind_only:
            lines.append(f"- `{n}`")
        lines.append("")
    lines.append("## Common surface")
    lines.append("")
    for n in diff.common:
        lines.append(f"- `{n}`")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--check",
        action="store_true",
        help="strict mode: exit non-zero on any unjustified diff",
    )
    p.add_argument(
        "--report",
        type=Path,
        default=None,
        help="write the human-readable report to PATH (default: stdout)",
    )
    args = p.parse_args(list(argv) if argv is not None else None)

    pybind = extract_pybind_simulator_methods()
    embind = extract_embind_simulator_methods()
    ignore = load_ignore_list()
    diff = compute_diff(pybind, embind, ignore)
    report = render_report(diff, ignore)

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
        print(f"wrote {args.report}", file=sys.stderr)
    elif not args.check:
        print(report)

    if args.check:
        if diff.pybind_only:
            print(
                f"FAIL: {len(diff.pybind_only)} pybind methods missing from embind "
                "without ignore-list rationale:",
                file=sys.stderr,
            )
            for n in diff.pybind_only:
                print(f"  - {n}", file=sys.stderr)
            print(
                "fix: mirror in core_cpp/src/wasm/wasm_sim_bindings.cpp OR add an "
                "entry to docs/system/BINDING_PARITY_IGNORE.yaml.",
                file=sys.stderr,
            )
            return 1
        print(
            f"OK: {len(diff.common)} methods parity, {len(diff.ignored)} ignored.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
