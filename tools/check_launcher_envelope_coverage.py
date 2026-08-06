#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 5 VISUAL HALF (coverage measurement) — envelope coverage gate.

The Rule #85 visual-physics coupling acceptance for the launcher
composer (see PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md
§Phase 5) is that the rendered launcher dimension MUST equal the
operator-authored value at every point of the schema envelope.

Today (post-Phase 5 STATIC), ``buildLauncher.ts`` still narrows that
envelope via 27 ``clamp(cfg.*, lo, hi, default)`` calls (see
``check_visual_clamp_ratchet.py``); the ratchet pins the COUNT so
nothing widens the truncation, but it doesn't say HOW MUCH of the
schema envelope each clamp lets through. This tool answers that:

  * For every ``clamp(cfg.<field>, lo, hi, default)`` in the composer,
    pair it with its matching Pydantic ``Field(ge, le)`` envelope in
    ``missions_launcher_inner_types.py``.
  * Coverage = (clamp_hi - clamp_lo) / (schema_le - schema_ge).
  * Whitelisted clamps (physical-constraint, NOT visual truncation)
    are skipped — listed in ``LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml``
    with a per-entry rationale.
  * Coverage per field is MONOTONIC NON-DECREASING vs the baseline
    (mirrors ``check_visual_clamp_ratchet.py`` monotonic-decrease
    ratchet). A PR that widens a clamp must update the baseline in the
    same commit.

The "deletion" half of Phase 5 (literally removing all visual clamps)
remains the long-term target, but per-field widening to the schema
envelope is a research task per field (some clamps encode real
physical limits — e.g. ``cells_per_row [1, 8]`` — and must stay).
This gate is what tracks the trajectory honestly.

Usage::

    # Audit + report.
    tools/check_launcher_envelope_coverage.py

    # Strict CI gate. Exit 1 if any field coverage dropped vs baseline.
    tools/check_launcher_envelope_coverage.py --check

    # Machine-readable.
    tools/check_launcher_envelope_coverage.py --json

Stdlib-only. The clamp + Field parsers use the same regex shape as
``check_visual_clamp_ratchet.py``; this is intentional (a 5-line tool
shouldn't grow a TypeScript / Python AST dependency).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSER = os.path.join(REPO, "web", "src", "composers", "buildLauncher.ts")
SCHEMA = os.path.join(
    REPO, "py_glue", "m13_py", "server", "missions_launcher_inner_types.py"
)
BASELINE = os.path.join(
    REPO, "docs", "system", "LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml"
)

# ---------------------------------------------------------------------------
# Parsers — stdlib regex, no PyYAML / ts-morph
# ---------------------------------------------------------------------------

# Match `clamp(cfg.<field>, <lo>, <hi>, <default>)` — both numeric and
# expression defaults. We only need lo/hi for coverage.
_CLAMP_RE = re.compile(
    r"clamp\(\s*cfg\.(\w+)\s*,\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*,",
)

# Match a Pydantic ``Field(... ge=<lo>, ... le=<hi>, ...)`` block. The
# ``ge``/``le`` keywords may appear in any order across multiple lines,
# so we scan kwarg blobs rather than insisting on a single regex.
_FIELD_NAME_RE = re.compile(
    r"^\s*(\w+)\s*:\s*Optional\[float\]\s*=\s*Field\(",
)
_GE_RE = re.compile(r"\bge\s*=\s*([-\d.eE]+)")
_LE_RE = re.compile(r"\ble\s*=\s*([-\d.eE]+)")


@dataclass(frozen=True)
class ClampSite:
    line: int
    field: str
    lo: float
    hi: float


@dataclass(frozen=True)
class SchemaEnv:
    field: str
    ge: float
    le: float


def parse_clamps(text: str) -> list[ClampSite]:
    """Find every ``clamp(cfg.<field>, lo, hi, …)`` site in the composer."""
    sites: list[ClampSite] = []
    for i, line in enumerate(text.splitlines(), start=1):
        m = _CLAMP_RE.search(line)
        if m:
            field, lo, hi = m.group(1), float(m.group(2)), float(m.group(3))
            sites.append(ClampSite(line=i, field=field, lo=lo, hi=hi))
    return sites


def parse_schema(text: str) -> dict[str, list[SchemaEnv]]:
    """Find every `<field>: Optional[float] = Field(ge=..., le=...)` block.

    Returns the FIRST occurrence per field name (the inner-types
    module re-declares some fields per archetype with identical bounds;
    we only need one entry to drive coverage). The returned dict maps
    field name → list of one or more SchemaEnv entries (kept as a list
    so the caller can see if a field has multiple distinct envelopes,
    which would be a schema bug worth surfacing).
    """
    lines = text.splitlines()
    envs: dict[str, list[SchemaEnv]] = {}
    i = 0
    while i < len(lines):
        name_match = _FIELD_NAME_RE.match(lines[i])
        if not name_match:
            i += 1
            continue
        field = name_match.group(1)
        # Collect the Field(...) blob spanning up to ~12 lines.
        blob = "\n".join(lines[i : i + 12])
        ge_match = _GE_RE.search(blob)
        le_match = _LE_RE.search(blob)
        if ge_match and le_match:
            env = SchemaEnv(field=field, ge=float(ge_match.group(1)), le=float(le_match.group(1)))
            envs.setdefault(field, []).append(env)
        i += 1
    return envs


# ---------------------------------------------------------------------------
# Baseline reader / writer (stdlib YAML walker — same idiom as ratchet tool)
# ---------------------------------------------------------------------------


def _load_baseline() -> dict:
    """Parse ``LAUNCHER_ENVELOPE_COVERAGE_BASELINE.yaml`` (line-walker)."""
    if not os.path.exists(BASELINE):
        return {"coverage_baseline": {}, "whitelist_physical": [], "history": []}
    with open(BASELINE, encoding="utf-8") as fh:
        text = fh.read()

    baseline: dict = {"coverage_baseline": {}, "whitelist_physical": [], "history": []}
    section = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("coverage_baseline:"):
            section = "coverage_baseline"
            continue
        if line.startswith("whitelist_physical:"):
            section = "whitelist_physical"
            continue
        if line.startswith("history:"):
            section = "history"
            continue
        if section == "coverage_baseline" and line.startswith("  ") and ":" in line:
            k, v = line.strip().split(":", 1)
            try:
                baseline["coverage_baseline"][k.strip()] = float(v.strip())
            except ValueError:
                pass
        elif section == "whitelist_physical" and line.lstrip().startswith("- "):
            baseline["whitelist_physical"].append(line.lstrip()[2:].strip().strip('"').strip("'"))
        elif section == "history" and line.lstrip().startswith("- "):
            baseline["history"].append(line.lstrip()[2:].strip())
    return baseline


# ---------------------------------------------------------------------------
# Coverage computation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CoverageRow:
    field: str
    clamp_lo: float
    clamp_hi: float
    schema_ge: Optional[float]
    schema_le: Optional[float]
    coverage: Optional[float]  # 0..1 or None when schema env missing
    line: int


def compute_coverage(
    clamps: list[ClampSite],
    envs: dict[str, list[SchemaEnv]],
    whitelist: list[str],
) -> list[CoverageRow]:
    rows: list[CoverageRow] = []
    for c in clamps:
        if c.field in whitelist:
            continue
        env_list = envs.get(c.field)
        if not env_list:
            rows.append(
                CoverageRow(
                    field=c.field,
                    clamp_lo=c.lo,
                    clamp_hi=c.hi,
                    schema_ge=None,
                    schema_le=None,
                    coverage=None,
                    line=c.line,
                )
            )
            continue
        env = env_list[0]
        denom = env.le - env.ge
        coverage = (c.hi - c.lo) / denom if denom > 0 else None
        rows.append(
            CoverageRow(
                field=c.field,
                clamp_lo=c.lo,
                clamp_hi=c.hi,
                schema_ge=env.ge,
                schema_le=env.le,
                coverage=coverage,
                line=c.line,
            )
        )
    return rows


def aggregate_per_field(rows: list[CoverageRow]) -> dict[str, float]:
    """Reduce multiple clamp sites for the same field to the BEST coverage.

    Some fields are clamped at different ranges in different archetypes
    (e.g. ``rail_length_m`` is clamped to [0.3, 5.0] for the standalone
    rail and [0.6, 2.5] for the aircraft_rail). The "best" — widest
    coverage — is what we ratchet on; narrower archetypes are
    documented in the report but don't drive the gate.
    """
    best: dict[str, float] = {}
    for r in rows:
        if r.coverage is None:
            continue
        cur = best.get(r.field)
        if cur is None or r.coverage > cur:
            best[r.field] = r.coverage
    return best


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="strict CI gate mode")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if not os.path.exists(COMPOSER):
        print(f"FATAL: composer not found at {COMPOSER}", file=sys.stderr)
        return 2
    if not os.path.exists(SCHEMA):
        print(f"FATAL: schema not found at {SCHEMA}", file=sys.stderr)
        return 2

    clamps = parse_clamps(_read(COMPOSER))
    envs = parse_schema(_read(SCHEMA))
    baseline = _load_baseline()

    rows = compute_coverage(clamps, envs, baseline.get("whitelist_physical", []))
    live = aggregate_per_field(rows)
    pinned = baseline.get("coverage_baseline", {})

    # A field that regressed (live < pinned by > 1e-3) is a failure.
    # Tolerance is ~3 decimal places — the YAML baseline rounds the
    # bootstrap float to that precision (live computation produces a
    # full float that the YAML can't round-trip), so 1e-3 is the
    # smallest gap that survives a baseline rewrite. PRs widening a
    # clamp must produce a coverage gain ≥ 1e-3 to register.
    regressions: list[tuple[str, float, float]] = []
    for field, pin in pinned.items():
        cur = live.get(field, 0.0)
        if cur < pin - 1e-3:
            regressions.append((field, pin, cur))

    # New unpinned fields appearing in live coverage — track but not fail.
    new_fields = sorted(set(live.keys()) - set(pinned.keys()))

    if args.json:
        out = {
            "live_coverage": live,
            "pinned_baseline": pinned,
            "regressions": [
                {"field": f, "pinned": p, "live": c} for (f, p, c) in regressions
            ],
            "new_fields": new_fields,
            "details": [
                {
                    "field": r.field,
                    "line": r.line,
                    "clamp": [r.clamp_lo, r.clamp_hi],
                    "schema": (
                        [r.schema_ge, r.schema_le]
                        if r.schema_ge is not None
                        else None
                    ),
                    "coverage": r.coverage,
                }
                for r in rows
            ],
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 1 if regressions and args.check else 0

    print("J-LPL Phase 5 — launcher envelope coverage report")
    print(f"  composer : {os.path.relpath(COMPOSER, REPO)}")
    print(f"  schema   : {os.path.relpath(SCHEMA, REPO)}")
    print(f"  baseline : {os.path.relpath(BASELINE, REPO)}")
    print()
    print(f"  {len(rows)} clamp sites with schema-matched fields")
    print(f"  {len(live)} unique fields measured")
    print(f"  {len(regressions)} REGRESSIONS vs baseline")
    print(f"  {len(new_fields)} new fields (not in baseline)")
    print()

    if regressions:
        print("REGRESSIONS:")
        for f, p, c in regressions:
            print(f"  ✗ {f:30s} live {c:.3f} < pinned {p:.3f}")
        print()

    if new_fields:
        print("NEW fields (consider pinning in baseline):")
        for f in new_fields:
            print(f"  + {f:30s} live coverage {live[f]:.3f}")
        print()

    if not regressions and not args.check:
        print("All pinned fields satisfy the coverage floor.")

    return 1 if regressions and args.check else 0


if __name__ == "__main__":
    sys.exit(main())
