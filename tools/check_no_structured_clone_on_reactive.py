#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #31 — `structuredClone` on reactive state gate (F33).

`structuredClone` throws `DataCloneError` ("could not be cloned") on a Vue
reactive Proxy — V8 refuses to clone Proxy exotic objects (verified:
`structuredClone(new Proxy({}, {}))` throws). In `web/src` every value worth
cloning is a Pinia store draft (`store.draft.*`) or a slice of one — i.e. a
reactive Proxy — so `structuredClone(...)` there is a latent runtime crash on
the first user click. It is invisible to the source-text component tests
because the component is never mounted (Rule #31 L1 handler-execution blind
spot); the founding instance was `structuredClone(sensors.value)` in
Page31Sensors.vue (`setMode`), with twin latent crashes in Page11MissionClass
(`vehicle.draft.stages.map(structuredClone)`) and Page13Stages
(`structuredClone(stage.propulsion)`), 2026-05-31.

Convention: never call `structuredClone` in `web/src`; deep-clone reactive
drafts through `@/lib/deepClone` (a proxy-safe JSON round-trip; the wizard
drafts are pure data, so it is lossless).

Scope: web/src/**/*.{ts,vue}. Out of scope: tests (__tests__ / *.spec.ts),
generated code, and `web/src/lib/deepClone.ts` (the sanctioned replacement,
whose docstring names the banned API).

Usage:  python3 tools/check_no_structured_clone_on_reactive.py [--report]
Exit 0 = clean, 1 = violations (unless --report, which always exits 0).

@req Rule #31 (L1 handler execution) F33
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB_SRC = REPO / "web" / "src"

# The banned call. Steer every clone of reactive state to `@/lib/deepClone`.
BANNED_RE = re.compile(r"\bstructuredClone\s*\(")

# The one file allowed to name the API (its docstring explains why it's banned).
ALLOW_FILES = {"deepClone.ts"}


def strip_comments(text: str) -> str:
    """Blank out // line comments and /* */ block comments (preserving newline
    count so reported line numbers stay accurate), so a `structuredClone`
    mention inside a comment is never flagged."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            quote = c
            out.append(c)
            i += 1
            while i < n and text[i] != quote:
                if text[i] == "\\" and i + 1 < n:
                    out.append(text[i])
                    i += 1
                out.append(text[i])
                i += 1
            if i < n:
                out.append(text[i])
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def scan_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    code = strip_comments(text)
    findings: list[str] = []
    for m in BANNED_RE.finditer(code):
        line_no = code.count("\n", 0, m.start()) + 1
        findings.append(
            f"{path.relative_to(REPO)}:{line_no}: `structuredClone(` on reactive "
            f"state throws DataCloneError on a Vue Proxy (Rule #31 / F33). "
            f"Use `deepClone` from `@/lib/deepClone` instead."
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
        if "generated" in path.name or path.name in ALLOW_FILES:
            continue
        findings.extend(scan_file(path))

    if findings:
        print("Rule #31 (no structuredClone on reactive state) — violations:")
        for f in findings:
            print(f"  {f}")
        print(f"\n{len(findings)} violation(s).")
        return 0 if report else 1
    print(
        "Rule #31 (no structuredClone on reactive): clean — "
        "every web/src clone goes through @/lib/deepClone."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
