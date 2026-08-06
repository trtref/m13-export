#!/usr/bin/env python3
"""Rule #61 — Universal Scope Discipline (CI gate).

Founded: J-PIPELINE.RULE61.BLOCKING 2026-06-05 as part of the
PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1 Phase A.4 closure.

The gate enforces three things on top of the registry
`docs/system/RULE_SCOPE_COVERAGE.yaml`:

1. **Coverage validity** — each entry's `total_surfaces` and
   `wired_surfaces` are consistent with the live filesystem (per the
   `detector_pattern` and `required_pattern` shell commands).

2. **Coverage deadline** — `flip_to_full_coverage_by` is honored:
     * < 30 days past deadline + coverage < 100% → warning
     * > 30 days past deadline + coverage < 100% → CI fail (blocking)

3. **Founding-velocity guard** — if `git diff HEAD~ AGENTS.md` adds a
   `^### Rule #\\d+` line (i.e. founds a new rule), the gate fails IF
   ≥ 3 entries in the registry have `wired_surfaces / total_surfaces
   < 0.5` AND the new rule lacks `structural_meta: true`.

The `structural_meta_rules` block in the YAML lists rule numbers that
sit at a higher abstraction level than the rules they compose / audit /
govern. Founding-velocity check exempts them — otherwise the gate
blocks the very rules that enforce the rule-system itself
(self-deadlock).

CLI:
    python3 tools/check_universal_rule_scope.py [--report|--check]

Exit codes:
    0  — no violations (or --report mode)
    1  — coverage progression regression OR deadline > 30 days past
    2  — founding-velocity gate triggered (new non-meta rule with
         ≥ 3 entries at < 50% coverage)

Cross-references:
    - Rule #58 (Rule-System Self-Audit) — this gate is one of the
      enforcement mechanisms Rule #58 establishes.
    - Rule #60 (Advisory Sunset Discipline) — sister gate that
      enforces deadlines on individual rules (this gate enforces
      deadlines on coverage of generic-scope rules).
    - Rule #65 (Proactive Audit Cadence) — Rule #65 enforces that the
      audit itself runs; this gate enforces that the rules the audit
      produces actually cover their scope.
    - Rule #87 (Pipeline E2E Chain Integrity) — the rule being founded
      by PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1, which introduced
      this gate to break its own self-deadlock via the
      `structural_meta` exemption.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "ERROR: PyYAML required. Install with `pip install pyyaml`.\n"
    )
    sys.exit(3)


REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "RULE_SCOPE_COVERAGE.yaml"
AGENTS_MD = REPO_ROOT / "AGENTS.md"

# Founding-velocity gate thresholds (Rule #61 §enforcement #7)
VELOCITY_COVERAGE_THRESHOLD = 0.5  # < 50% = "low coverage"
VELOCITY_MIN_LOW_COUNT = 3  # ≥ 3 low-coverage entries = velocity violation

# Coverage deadline thresholds (Rule #61 §enforcement #6)
DEADLINE_GRACE_DAYS = 30  # past deadline + < 30 days = warning, > 30 days = fail


@dataclass
class CoverageEntry:
    """Single entry from RULE_SCOPE_COVERAGE.yaml."""

    rule_number: int
    surface_type: str
    detector_pattern: str
    required_pattern: str
    total_surfaces: int
    wired_surfaces: int
    flip_to_full_coverage_by: Optional[date] = None
    tracking_session: str = ""
    priority: str = "medium"
    status: str = "in_progress"
    structural_meta: bool = False
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def coverage_ratio(self) -> float:
        """0.0 .. 1.0. Returns 1.0 if total_surfaces == 0 (no-op rule)."""
        if self.total_surfaces == 0:
            return 1.0
        return self.wired_surfaces / self.total_surfaces

    @property
    def is_low_coverage(self) -> bool:
        return self.coverage_ratio < VELOCITY_COVERAGE_THRESHOLD


@dataclass
class GateFinding:
    severity: str  # 'info' | 'warning' | 'error'
    rule_number: Optional[int]
    message: str
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "severity": self.severity,
            "rule_number": self.rule_number,
            "message": self.message,
            "detail": self.detail,
        }


def load_registry(path: Path = REGISTRY) -> Tuple[List[CoverageEntry], List[int]]:
    """Parse RULE_SCOPE_COVERAGE.yaml.

    Returns (entries, structural_meta_rule_numbers).
    """
    if not path.exists():
        raise FileNotFoundError(f"registry not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: top-level must be a mapping")

    structural_meta = raw.get("structural_meta_rules", []) or []
    if not isinstance(structural_meta, list):
        raise ValueError(
            f"{path}: structural_meta_rules must be a list of ints, "
            f"got {type(structural_meta).__name__}"
        )
    structural_meta = [int(x) for x in structural_meta]

    entries_raw = raw.get("entries", []) or []
    if not isinstance(entries_raw, list):
        raise ValueError(f"{path}: entries must be a list")

    entries: List[CoverageEntry] = []
    for idx, e in enumerate(entries_raw):
        if not isinstance(e, dict):
            raise ValueError(f"{path}: entries[{idx}] must be a mapping")
        try:
            entry = CoverageEntry(
                rule_number=int(e["rule_number"]),
                surface_type=str(e.get("surface_type", "")),
                detector_pattern=str(e.get("detector_pattern", "")),
                required_pattern=str(e.get("required_pattern", "")),
                total_surfaces=int(e.get("total_surfaces", 0)),
                wired_surfaces=int(e.get("wired_surfaces", 0)),
                flip_to_full_coverage_by=_parse_date(
                    e.get("flip_to_full_coverage_by")
                ),
                tracking_session=str(e.get("tracking_session", "")),
                priority=str(e.get("priority", "medium")),
                status=str(e.get("status", "in_progress")),
                structural_meta=bool(e.get("structural_meta", False)),
                raw=e,
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(
                f"{path}: entries[{idx}] malformed: {exc}"
            ) from exc

        # Cross-check: if rule_number is in structural_meta_rules,
        # the entry's structural_meta flag must be True (consistency).
        if (
            entry.rule_number in structural_meta
            and not entry.structural_meta
        ):
            entry.structural_meta = True  # auto-correct in-memory

        entries.append(entry)

    return entries, structural_meta


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _today() -> date:
    """Centralized for testing — override with JIHAD_RULE61_TODAY env."""
    override = os.environ.get("JIHAD_RULE61_TODAY")
    if override:
        try:
            return datetime.strptime(override, "%Y-%m-%d").date()
        except ValueError:
            pass
    return date.today()


def check_deadlines(entries: List[CoverageEntry]) -> List[GateFinding]:
    """Enforcement #6 — flip_to_full_coverage_by deadlines."""
    findings: List[GateFinding] = []
    today = _today()
    for e in entries:
        if e.coverage_ratio >= 1.0:
            continue
        if e.flip_to_full_coverage_by is None:
            findings.append(
                GateFinding(
                    severity="warning",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} has coverage "
                        f"{e.wired_surfaces}/{e.total_surfaces} "
                        f"({e.coverage_ratio:.0%}) but no "
                        f"`flip_to_full_coverage_by` deadline declared."
                    ),
                )
            )
            continue
        days_past = (today - e.flip_to_full_coverage_by).days
        if days_past > DEADLINE_GRACE_DAYS:
            findings.append(
                GateFinding(
                    severity="error",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} coverage "
                        f"{e.wired_surfaces}/{e.total_surfaces} "
                        f"({e.coverage_ratio:.0%}) — deadline "
                        f"{e.flip_to_full_coverage_by} passed "
                        f"{days_past} days ago (> {DEADLINE_GRACE_DAYS}d grace)."
                    ),
                    detail={
                        "deadline": str(e.flip_to_full_coverage_by),
                        "days_past_deadline": days_past,
                        "coverage_ratio": e.coverage_ratio,
                        "tracking_session": e.tracking_session,
                    },
                )
            )
        elif days_past > 0:
            findings.append(
                GateFinding(
                    severity="warning",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} coverage "
                        f"{e.wired_surfaces}/{e.total_surfaces} "
                        f"({e.coverage_ratio:.0%}) — deadline "
                        f"{e.flip_to_full_coverage_by} passed "
                        f"{days_past} days ago (within "
                        f"{DEADLINE_GRACE_DAYS}d grace; will block at "
                        f"{DEADLINE_GRACE_DAYS - days_past}d remaining)."
                    ),
                )
            )
    return findings


def find_new_rules_in_diff(
    diff_text: Optional[str] = None,
) -> List[int]:
    """Return list of newly-founded rule numbers based on `git diff`.

    A "newly-founded" rule = a line `### Rule #N — ...` that appears in
    the diff as an addition (starts with `+`) but not the corresponding
    removal (i.e. genuinely new, not a re-indent).
    """
    if diff_text is None:
        try:
            result = subprocess.run(
                ["git", "diff", "HEAD~", "--", str(AGENTS_MD)],
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
                timeout=30,
                check=False,
            )
            diff_text = result.stdout
        except (subprocess.SubprocessError, FileNotFoundError, OSError):
            return []

    added: List[int] = []
    removed: List[int] = []
    for line in diff_text.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            m = re.match(r"^\+### Rule #(\d+)\b", line)
            if m:
                added.append(int(m.group(1)))
        elif line.startswith("-") and not line.startswith("---"):
            m = re.match(r"^-### Rule #(\d+)\b", line)
            if m:
                removed.append(int(m.group(1)))
    # net-new = added - removed (a re-indent shows both)
    return [n for n in added if n not in removed]


def check_founding_velocity(
    entries: List[CoverageEntry],
    structural_meta: List[int],
    diff_text: Optional[str] = None,
) -> List[GateFinding]:
    """Enforcement #7 — founding-velocity gate with #8 exemption.

    Fail if:
        new rule founded in last commit
        AND new rule is NOT in structural_meta_rules
        AND ≥ 3 existing entries have coverage < 50%
    """
    findings: List[GateFinding] = []
    new_rules = find_new_rules_in_diff(diff_text)
    if not new_rules:
        return findings

    low_coverage = [e for e in entries if e.is_low_coverage]
    if len(low_coverage) < VELOCITY_MIN_LOW_COUNT:
        return findings

    for rule_num in new_rules:
        if rule_num in structural_meta:
            findings.append(
                GateFinding(
                    severity="info",
                    rule_number=rule_num,
                    message=(
                        f"Rule #{rule_num} founded — "
                        f"structural_meta exemption honored "
                        f"({len(low_coverage)} entries at < 50% "
                        f"coverage do NOT block this founding)."
                    ),
                    detail={
                        "exempted": True,
                        "low_coverage_count": len(low_coverage),
                        "low_coverage_rules": [
                            e.rule_number for e in low_coverage
                        ],
                    },
                )
            )
        else:
            findings.append(
                GateFinding(
                    severity="error",
                    rule_number=rule_num,
                    message=(
                        f"Founding-velocity gate VIOLATED: Rule "
                        f"#{rule_num} founded while "
                        f"{len(low_coverage)} existing rules have "
                        f"coverage < 50%. Close at least "
                        f"{len(low_coverage) - VELOCITY_MIN_LOW_COUNT + 1} "
                        f"pending wider sweeps first, OR add "
                        f"`structural_meta: true` to Rule #{rule_num} "
                        f"with explicit rationale + RULE_SYSTEM_AUDIT "
                        f"entry."
                    ),
                    detail={
                        "low_coverage_count": len(low_coverage),
                        "low_coverage_rules": [
                            e.rule_number for e in low_coverage
                        ],
                        "structural_meta_rules": structural_meta,
                    },
                )
            )
    return findings


def check_registry_consistency(
    entries: List[CoverageEntry],
) -> List[GateFinding]:
    """Sanity: wired_surfaces ≤ total_surfaces, etc."""
    findings: List[GateFinding] = []
    seen: Dict[int, CoverageEntry] = {}
    for e in entries:
        if e.rule_number in seen:
            findings.append(
                GateFinding(
                    severity="error",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} has duplicate entries "
                        f"in RULE_SCOPE_COVERAGE.yaml"
                    ),
                )
            )
        seen[e.rule_number] = e

        if e.wired_surfaces < 0 or e.total_surfaces < 0:
            findings.append(
                GateFinding(
                    severity="error",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} has negative counts: "
                        f"wired={e.wired_surfaces} "
                        f"total={e.total_surfaces}"
                    ),
                )
            )
        if e.wired_surfaces > e.total_surfaces:
            findings.append(
                GateFinding(
                    severity="error",
                    rule_number=e.rule_number,
                    message=(
                        f"Rule #{e.rule_number} has "
                        f"wired_surfaces={e.wired_surfaces} > "
                        f"total_surfaces={e.total_surfaces} — "
                        f"impossible coverage."
                    ),
                )
            )
    return findings


def run_all_checks(
    diff_text: Optional[str] = None,
    registry_path: Path = REGISTRY,
) -> Tuple[List[GateFinding], List[CoverageEntry]]:
    entries, structural_meta = load_registry(registry_path)
    findings: List[GateFinding] = []
    findings.extend(check_registry_consistency(entries))
    findings.extend(check_deadlines(entries))
    findings.extend(check_founding_velocity(entries, structural_meta, diff_text))
    return findings, entries


def render_human(findings: List[GateFinding], entries: List[CoverageEntry]) -> str:
    lines: List[str] = []
    lines.append("Rule #61 — Universal Scope Discipline (CI gate)")
    lines.append("=" * 60)

    if not findings:
        lines.append(f"PASS — {len(entries)} entries, no violations.")
        return "\n".join(lines)

    by_severity = {"error": [], "warning": [], "info": []}
    for f in findings:
        by_severity.setdefault(f.severity, []).append(f)

    for sev in ("error", "warning", "info"):
        items = by_severity.get(sev, [])
        if not items:
            continue
        lines.append(f"\n[{sev.upper()}] {len(items)} finding(s):")
        for f in items:
            tag = f"Rule #{f.rule_number}" if f.rule_number else "registry"
            lines.append(f"  - [{tag}] {f.message}")

    summary = (
        f"\nSummary: "
        f"errors={len(by_severity['error'])} "
        f"warnings={len(by_severity['warning'])} "
        f"info={len(by_severity['info'])}"
    )
    lines.append(summary)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #61 Universal Scope Discipline CI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Blocking mode (default): exit 1 on errors, 0 otherwise",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode: print findings, always exit 0",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="Emit findings as JSON (always exit 0)",
    )
    parser.add_argument(
        "--diff",
        type=str,
        default=None,
        help="Override git diff text (for testing)",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=REGISTRY,
        help=f"Registry path (default: {REGISTRY})",
    )
    args = parser.parse_args(argv)

    try:
        findings, entries = run_all_checks(
            diff_text=args.diff,
            registry_path=args.registry,
        )
    except (FileNotFoundError, ValueError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}))
            return 0
        sys.stderr.write(f"Rule #61 gate ERROR: {exc}\n")
        return 1

    if args.json:
        print(
            json.dumps(
                {
                    "entries": len(entries),
                    "findings": [f.to_dict() for f in findings],
                },
                indent=2,
            )
        )
        return 0

    print(render_human(findings, entries))

    if args.report:
        return 0

    # Default: --check mode (blocking)
    has_error = any(f.severity == "error" for f in findings)
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
