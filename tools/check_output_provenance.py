#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #36 — Output Provenance gate (the mirror of Rule #16 for outputs).

Every value shown to the operator (a KPI / metric / verdict number) must be in
one of three honest states:
  1. REAL      — its value traces to a backend computation (a `data.*` / `api.*`
                 / `run.*` / `props.*` / store-getter member access, a function
                 call over one, or a `?:` ternary / variable).
  2. LABELLED  — `null` / `undefined` (the UI renders "unavailable" / "—").
  3. REGISTERED— a bare numeric literal carrying an inline `// MOCK:` comment AND
                 an entry in docs/system/MOCK_DEBT.yaml (a tracked placeholder).

The fault this guards is F30 (fabricated output): a constant numeric literal that
masquerades as a measured value among siblings that ARE bound to the backend —
the founding instance was `miss_distance_m: 6.2` sitting next to
`apogee_m: Math.round(data.meta.apogee_m)` in useSimStore (Zarchan Ch.3 audit,
2026-05-30).

Heuristic (low false-positive by construction): inside an object literal that is
the value of a `kpis` / `metrics` / `verdict` key (`kpis: { ... }` or
`kpis = { ... }`), flag a property whose value is a BARE numeric literal other
than 0 / 1 / -1, *only when* at least one sibling property in the same literal is
source-bound (a member access). A pure constant config object (no source-bound
sibling) is not a provenance hazard and is not flagged.

Allowed (never flagged):
  * value is `null` / `undefined`
  * value is a member access / call / ternary / identifier (REAL)
  * the property line carries an inline `// MOCK:` comment (REGISTERED — pair
    with a MOCK_DEBT entry)
  * the literal `0`, `1`, `-1` (flags / booleans-as-number like `source: ... ? 1 : 0`)

Scope: web/src/**/*.{ts,vue}. Out of scope: tests (__tests__), generated code.

Usage:  python3 tools/check_output_provenance.py [--report]
Exit 0 = clean, 1 = violations (unless --report, which always exits 0).

@req Rule #36
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB_SRC = REPO / "web" / "src"

# The operator-facing aggregate objects whose members reach the UI.
TARGET_KEYS = ("kpis", "metrics", "verdict")
BLOCK_RE = re.compile(r"\b(" + "|".join(TARGET_KEYS) + r")\s*[:=]\s*\{")

# A bare numeric literal value: integer or float, optional sign, nothing else.
BARE_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")

# A source-bound value: contains a member access `ident.member` (data.meta.x,
# run.miss.min_range_m, props.foo, Math.round(data...), Number(x.toFixed())).
SOURCE_ACCESS_RE = re.compile(r"[A-Za-z_$][\w$]*\.[A-Za-z_$]")

ALLOWED_LITERALS = {"0", "1", "-1", "+1", "0.0", "1.0", "-1.0"}


def extract_balanced(text: str, open_idx: int) -> tuple[str, int]:
    """Return the substring inside the {...} that starts at text[open_idx]=='{'
    and the index just past the closing brace. String/comment aware."""
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            quote = c
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i + 1
        i += 1
    return text[open_idx + 1 :], n


def split_top_level(body: str) -> list[str]:
    """Split an object-literal body into top-level `key: value` entries,
    respecting nested braces / brackets / parens and strings."""
    entries: list[str] = []
    depth = 0
    start = 0
    i = 0
    n = len(body)
    while i < n:
        c = body[i]
        if c in "\"'`":
            quote = c
            i += 1
            while i < n and body[i] != quote:
                if body[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        elif c == "," and depth == 0:
            entries.append(body[start:i])
            start = i + 1
        i += 1
    if start < n:
        entries.append(body[start:])
    return entries


def value_of(entry: str) -> str | None:
    """Return the trimmed value of a `key: value` entry, or None if no colon."""
    # Strip a trailing line comment from the entry for value parsing.
    m = re.match(r"\s*[A-Za-z_$][\w$]*\s*:\s*(.*)", entry, re.DOTALL)
    if not m:
        return None
    val = m.group(1)
    # Drop trailing // comment (best-effort; values here are single tokens).
    val = re.split(r"//", val)[0]
    return val.strip()


def scan_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    findings: list[str] = []
    for bm in BLOCK_RE.finditer(text):
        brace_idx = text.index("{", bm.start())
        body, _ = extract_balanced(text, brace_idx)
        entries = split_top_level(body)
        parsed: list[tuple[str, str, str]] = []  # (raw_entry, value, raw_lower)
        for e in entries:
            v = value_of(e)
            if v is None or v == "":
                continue
            parsed.append((e, v, e))
        has_source_sibling = any(SOURCE_ACCESS_RE.search(v) for _, v, _ in parsed)
        if not has_source_sibling:
            continue  # pure-constant object — not a provenance hazard
        for raw, v, _ in parsed:
            if v in ALLOWED_LITERALS:
                continue
            if BARE_NUMBER_RE.match(v):
                # Locate the property in the source to compute the line number
                # AND check the FULL physical line for a `// MOCK:` escape. The
                # escape must be line-based (not comma-fragment-based): the
                # standard idiom `value, // MOCK: ...` puts the comment AFTER the
                # comma, so split_top_level hands it to the *next* fragment —
                # checking `raw` alone silently broke the documented escape
                # hatch (Rule #36 registered-placeholder state). Fixed by
                # scanning the physical line that carries the value.
                # Index on the STRIPPED fragment: `raw` keeps the leading
                # newline/indent from the comma split, so indexing it lands on
                # the previous line's terminator (off-by-one). The stripped form
                # starts at the property key, giving the correct physical line.
                needle = raw.strip()
                pos = text.index(needle, brace_idx) if needle and needle in text[brace_idx:] else -1
                if pos >= 0:
                    line_start = text.rfind("\n", 0, pos) + 1
                    line_end = text.find("\n", pos)
                    if line_end == -1:
                        line_end = len(text)
                    physical_line = text[line_start:line_end]
                    line_no = text.count("\n", 0, pos) + 1
                else:
                    physical_line = raw
                    line_no = 0
                if "MOCK:" in physical_line:  # registered placeholder (MOCK_DEBT)
                    continue
                key = re.match(r"\s*([A-Za-z_$][\w$]*)", raw)
                findings.append(
                    f"{path.relative_to(REPO)}:{line_no}: "
                    f"`{key.group(1) if key else '?'}: {v}` is a fabricated "
                    f"literal among backend-bound siblings (Rule #36 / F30). "
                    f"Bind it to the backend, use null/undefined, or add "
                    f"`// MOCK:` + a MOCK_DEBT entry."
                )
    return findings


def main() -> int:
    report = "--report" in sys.argv
    findings: list[str] = []
    for path in sorted(WEB_SRC.rglob("*")):
        if path.suffix not in (".ts", ".vue"):
            continue
        if "__tests__" in path.parts or path.name.endswith(".spec.ts"):
            continue
        if "generated" in path.name:
            continue
        findings.extend(scan_file(path))

    if findings:
        print("Rule #36 (Output Provenance) — fabricated output literals:")
        for f in findings:
            print(f"  {f}")
        print(f"\n{len(findings)} violation(s).")
        return 0 if report else 1
    print("Rule #36 (Output Provenance): clean — no fabricated KPI/metric/verdict literals.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
