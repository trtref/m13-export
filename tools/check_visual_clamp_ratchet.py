#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-LPL Phase 5 STATIC HALF — exact-identity visual ``clamp(...)`` ratchet.

Freezes every ``clamp(cfg.*)`` / ``clamp(spec.*)`` operand identity inside
``web/src/composers/buildLauncher.ts`` against the append-only baseline in
``docs/system/VISUAL_CLAMP_BASELINE.yaml``.

Why the gate matters: [[launcher-preview-visual-clamp]] documents that
the launcher composer silently truncates operator-authored geometric
extremes (a 50 m rail in schema only renders 5 m on screen). The full
Rule #85 visual gate (Playwright + headless three sweep) is owed by
J-LPL Phase 5 — but the STATIC half is buildable today and prevents
NEW clamps from being added to the composer at PR review time.

Pattern follows ``check_orphan_ratchet.py`` (ratchet gate precedent).

Usage::

    # Audit + human-readable report.
    tools/check_visual_clamp_ratchet.py

    # Strict CI gate. Exit 1 on additions, substitutions, or stale baseline.
    tools/check_visual_clamp_ratchet.py --check --base-ref <trusted-event-sha>

    # Machine-readable.
    tools/check_visual_clamp_ratchet.py --json

Procedure when a PR REMOVES a clamp:
    1) delete the ``clamp(cfg.*)`` line,
    2) remove its exact identity from the baseline and append one reviewed
       strictly-decreasing history event in the same change.

Stdlib-only — no PyYAML / no TypeScript parser. The regex below
counts call sites; this is intentional and accepted (the alternative
is a full ts-morph parse for a 5-line tool).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import exact_identity_ratchet as exact
from ci_history_baseline import validate_ci_history_contract

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER_COMPOSER_PATH = (
    REPO_ROOT / "web" / "src" / "composers" / "buildLauncher.ts"
)
BASELINE_PATH = REPO_ROOT / "docs" / "system" / "VISUAL_CLAMP_BASELINE.yaml"
LAUNCHER_COMPOSER_REL = LAUNCHER_COMPOSER_PATH.relative_to(REPO_ROOT)
BASELINE_REL = BASELINE_PATH.relative_to(REPO_ROOT)
RATCHET_ID = "launcher_visual_clamps"
SOURCE = "web/src/composers/buildLauncher.ts::clamp(cfg|spec operand)"
V1_CEILING_KEY = "clamp_baseline"


# ---------------------------------------------------------------------------
# buildLauncher.ts — count clamp(cfg.*) / clamp(spec.*) sites.
# ---------------------------------------------------------------------------

# Match: clamp(cfg.foo, ...), clamp(spec.bar, ...). We intentionally do NOT
# match clamp() against local variables, derived values, or non-cfg/spec
# args — those are not silent visual clamps of operator-authored fields;
# they are intermediate viewport-fit math.
_CLAMP_CFG_RX = re.compile(
    r"\bclamp\(\s*((?:cfg|spec)\.[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*)"
)


@dataclass(frozen=True)
class ClampSite:
    line: int
    snippet: str
    operand: str
    identity: str


def collect_clamp_sites_text(src: str) -> tuple[ClampSite, ...]:
    """Return stable identities for every operator-input clamp site.

    Identity is the operand plus its occurrence ordinal. It is independent of
    line movement and whitespace, but a duplicated clamp cannot hide behind
    set de-duplication.
    """
    sites: list[ClampSite] = []
    occurrences: Counter[str] = Counter()
    lines = src.splitlines()
    for match in _CLAMP_CFG_RX.finditer(src):
        operand = match.group(1)
        occurrences[operand] += 1
        ordinal = occurrences[operand]
        line = src.count("\n", 0, match.start()) + 1
        snippet = lines[line - 1].strip() if line <= len(lines) else operand
        sites.append(
            ClampSite(
                line=line,
                snippet=snippet,
                operand=operand,
                identity=f"{operand}#{ordinal}",
            )
        )
    return tuple(sites)


def collect_clamp_sites(
    path: Path = LAUNCHER_COMPOSER_PATH,
) -> tuple[ClampSite, ...]:
    return collect_clamp_sites_text(path.read_text(encoding="utf-8"))


def load_baseline(path: Path = BASELINE_PATH) -> dict:
    """Load the versioned exact baseline, failing loud on absence/malformed YAML."""
    if not path.exists():
        raise SystemExit(
            f"FATAL: {path} is missing. The visual-clamp ratchet gate "
            "cannot run without an exact baseline. See "
            "PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md "
            "Phase 5 for the migration procedure."
        )
    try:
        document = exact.load_document(path)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"FATAL: {exc}") from exc
    issues = exact.validate_document(
        document,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    if issues:
        raise SystemExit(f"FATAL: {path}: {'; '.join(issues)}")
    return document


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Verdict:
    exact_verdict: exact.Verdict
    sites: tuple[ClampSite, ...]

    @property
    def live_count(self) -> int:
        return self.exact_verdict.current_count

    @property
    def baseline(self) -> int:
        return self.exact_verdict.baseline_count

    @property
    def regressed(self) -> bool:
        return not self.exact_verdict.ok

    @property
    def slack(self) -> int:
        return self.baseline - self.live_count


def compute_verdict(
    composer_path: Path = LAUNCHER_COMPOSER_PATH,
    baseline_path: Path = BASELINE_PATH,
) -> Verdict:
    sites = collect_clamp_sites(composer_path)
    baseline = load_baseline(baseline_path)
    exact_verdict = exact.classify(
        (site.identity for site in sites),
        baseline,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    return Verdict(
        exact_verdict=exact_verdict,
        sites=sites,
    )


def compare_git_history(base_ref: str) -> list[str]:
    """Compare the baseline with the complete trusted PR/push boundary."""
    try:
        previous = exact.load_document_at_ref(
            REPO_ROOT,
            base_ref,
            BASELINE_REL,
        )
        current = load_baseline()
        if previous.get("schema_version") == 1:
            previous_source = exact.load_text_at_ref(
                REPO_ROOT,
                base_ref,
                LAUNCHER_COMPOSER_REL,
            )
            previous_ids = [
                site.identity
                for site in collect_clamp_sites_text(previous_source)
            ]
            return exact.validate_v1_migration(
                previous,
                current,
                previous_ids,
                previous_ceiling_key=V1_CEILING_KEY,
                ratchet_id=RATCHET_ID,
                source=SOURCE,
            )
        return exact.compare_history(
            previous,
            current,
            ratchet_id=RATCHET_ID,
            source=SOURCE,
        )
    except (OSError, ValueError) as exc:
        return [f"history comparison failed: {exc}"]


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def render_text(v: Verdict) -> str:
    out: list[str] = []
    out.append("# visual-clamp ratchet — web/src/composers/buildLauncher.ts")
    out.append("")
    out.append(f"- live clamp(cfg.*/spec.*) count: {v.live_count}")
    out.append(f"- baseline ceiling:               {v.baseline}")
    if v.regressed:
        out.append(f"- VERDICT: {v.exact_verdict.state.upper()}")
    else:
        out.append("- VERDICT: EXACT IDENTITY SET MATCH")
    out.append(f"- baseline sha256: {v.exact_verdict.baseline_sha256}")
    out.append(f"- current sha256:  {v.exact_verdict.current_sha256}")
    out.append("")
    out.append("## Live clamp sites")
    out.append("")
    if not v.sites:
        out.append("(none)")
    else:
        for s in v.sites:
            out.append(
                f"- `{s.identity}` — buildLauncher.ts:{s.line}: `{s.snippet}`"
            )
    out.append("")
    return "\n".join(out)


def render_json(v: Verdict) -> str:
    return json.dumps(
        {
            "live_count": v.live_count,
            "baseline": v.baseline,
            "regressed": v.regressed,
            "slack": v.slack,
            "state": v.exact_verdict.state,
            "baseline_sha256": v.exact_verdict.baseline_sha256,
            "current_sha256": v.exact_verdict.current_sha256,
            "added": list(v.exact_verdict.added),
            "removed": list(v.exact_verdict.removed),
            "sites": [
                {
                    "line": s.line,
                    "snippet": s.snippet,
                    "operand": s.operand,
                    "identity": s.identity,
                }
                for s in v.sites
            ],
        },
        indent=2,
        sort_keys=True,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--check",
        action="store_true",
        help="strict mode: exit non-zero if live count > baseline",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON instead of text report",
    )
    p.add_argument(
        "--base-ref",
        help="trusted GitHub event baseline for append-only history comparison",
    )
    args = p.parse_args(list(argv) if argv is not None else None)

    verdict = compute_verdict()
    history_issues = validate_ci_history_contract(
        REPO_ROOT,
        args.base_ref,
    )
    if args.base_ref:
        history_issues.extend(compare_git_history(args.base_ref))

    if args.json:
        payload = json.loads(render_json(verdict))
        payload["history_issues"] = history_issues
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif not args.check:
        print(render_text(verdict))
        for issue in history_issues:
            print(f"HISTORY ERROR: {issue}")

    if args.check:
        if verdict.regressed or history_issues:
            print(
                f"FAIL: visual-clamp exact ratchet state="
                f"{verdict.exact_verdict.state}.",
                file=sys.stderr,
            )
            for identity in verdict.exact_verdict.added:
                print(f"  added: {identity}", file=sys.stderr)
            for identity in verdict.exact_verdict.removed:
                print(f"  resolved; tighten baseline: {identity}", file=sys.stderr)
            for issue in verdict.exact_verdict.issues:
                print(f"  baseline: {issue}", file=sys.stderr)
            for issue in history_issues:
                print(f"  history: {issue}", file=sys.stderr)
            return 1
        print(
            f"OK: exact {verdict.live_count}/{verdict.baseline} visual-clamp "
            "identity set; trusted history unchanged.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
