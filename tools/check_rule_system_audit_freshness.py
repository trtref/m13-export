#!/usr/bin/env python3
"""
tools/check_rule_system_audit_freshness.py — Rule #58 audit freshness gate

Checks that the most recent entry in `RULE_SYSTEM_AUDIT.yaml` is
within the freshness window (default 30 days). Rule #65 (Proactive
Audit Cadence Enforcement) flipped this gate from advisory to blocking
on 2026-06-05 (J-R7.RULE60.FLIP-PHASE1 wired CI to `--check`;
J-R7.RULE58.BLOCKING made the script honour the contract — the prior
implementation had `--check` returning 0 unconditionally, so the
"flip" was cosmetic until this session).

The audit itself remains reviewer-led; this tool cannot authenticate an
author or judge whether the review was insightful. What the gate enforces is
the *cadence* and declarative attribution — a stale registry blocks
the build so the closure-note discipline (Rule #11) is forced to
land a fresh entry before the next release.

Modes:
  --report         Emit findings, exit 0 (advisory — for local nudges).
  --check          Exit 1 when the most-recent audit is stale OR no
                   entries exist; exit 0 when fresh. (CI uses this
                   mode — see `.github/workflows/test.yml`.)
  --release-mode   Stricter gate for pre-release / pre-cert-sign:
                   Rule #58 extension (J-R7.RULE58.RELEASE-QUESTIONS,
                   2026-06-05). In addition to the freshness check,
                   the most-recent entry MUST carry a
                   ``release_questions:`` block with 3 answers
                   (Q1/Q2/Q3) — each ≥ 100 chars and citing a
                   surface (file path or identifier). Used by the
                   release-tag workflow. A future certification producer must
                   call the same decision explicitly when implemented.
  --json           Machine-readable manifest, exit 0 always.
  --max-age-days N Override the freshness window (default 30).

@req SR-RULE58-001 Rule #58 — Rule-System Self-Audit (Meta)
@req SR-RULE58-002 Rule #58 — Release-Mode 3-Question Gate (extension)
@req SR-RULE65-001 Rule #65 — Proactive Audit Cadence Enforcement
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "RULE_SYSTEM_AUDIT.yaml"

DEFAULT_MAX_AGE_DAYS = 30

# ---------------------------------------------------------------------------
# Rule #58 release-questions contract (J-R7.RULE58.RELEASE-QUESTIONS)
# ---------------------------------------------------------------------------

# Minimum length per answer. Empirical: 100 chars forces the reviewer to
# write a real sentence with at least one specific reference. 50 chars
# was too short (lets "we checked the audit log and it looks fine" pass);
# 200 chars is too long (good 1-sentence answers naturally hit ~100).
RELEASE_ANSWER_MIN_CHARS = 100

# Required answer keys in order — same order they appear in AGENTS.md
# §Rule #58 + docs/templates/release_audit_questions.md.
RELEASE_QUESTION_KEYS: tuple[str, ...] = (
    "q1_what_might_lie",
    "q2_what_adversary_exploits",
    "q3_what_inspector_assumes",
)

# Heuristic patterns that, when present, indicate the answer cites a
# specific surface (file path, page identifier, endpoint, store name).
# At least ONE must match per answer. The list is intentionally
# permissive — the gate is structural, not semantic; the reviewer is
# free to cite a paper title, a YAML key, a Vue component, etc.
_SURFACE_CITATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[A-Za-z_]+\.(py|vue|ts|tsx|cpp|hpp|h|cc|yaml|yml|md|json)\b"),  # file ext
    re.compile(r"\bPage\s*\d+\.\d+\b"),                                          # Page X.Y
    re.compile(r"\bStage\s*\d+\b"),                                              # Stage N
    re.compile(r"\bRule\s*#\d+\b"),                                              # Rule #N
    re.compile(r"\bDO-178C\b|\bMIL-STD-\d+\w*\b|\bDO-254\b|\bARP\d+\w*\b"),      # std refs
    re.compile(r"/api/[A-Za-z0-9_\-/]+"),                                         # endpoint
    re.compile(r"::\s*[A-Za-z_][A-Za-z0-9_]+"),                                  # ::symbol
    re.compile(r"`[A-Za-z_][A-Za-z0-9_\-/.]+`"),                                 # `identifier`
)


# Empty/n.a. tokens that explicitly fail Q1/Q2/Q3. "Nothing" answers
# are blockers per Rule #58 §release-questions ("لا شَيء يَكذِب" =
# blocker, Rule #38 audit-itself-failed clause).
_BLANK_ANSWER_TOKENS: frozenset[str] = frozenset({
    "", "n/a", "na", "none", "nothing", "no", "tbd", "todo",
    "لا شيء", "لا شَيء", "لا", "بلا", "?",
})


# ---------------------------------------------------------------------------
# Pure helpers (no I/O, no globals) — testable in isolation per Rule #59
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseQuestionsReport:
    """Pure result of the release-questions content check.

    Per-question outcome lives in ``per_question`` keyed by the canonical
    keys in ``RELEASE_QUESTION_KEYS``. The booleans mirror the 3
    structural gates: presence, length ≥ ``RELEASE_ANSWER_MIN_CHARS``,
    surface-citation match. ``has_block`` is True only when the entry
    has a ``release_questions`` mapping at all (so we can distinguish
    "block missing entirely" from "block present but answers bad").

    The ``answered_by`` field is exposed for diagnostic output. The gate
    refuses known automation actors, but a YAML value is attribution only;
    it is not proof that a human authored the answer.
    """

    has_block: bool
    answered_by: str | None
    answered_at: str | None
    per_question: dict
    all_present: bool
    all_long_enough: bool
    all_cite_surface: bool
    reviewer_attribution_valid: bool
    is_complete: bool


@dataclass(frozen=True)
class FreshnessReport:
    """Pure result of the freshness computation.

    Frozen so tests can compare reports across calls without worrying
    about post-construction mutation. The ``release_questions`` field
    is populated for every report (it inspects the most-recent entry)
    so ``--report``/``--json`` callers can see the status without
    re-running anything; the gate only ENFORCES it in
    ``--release-mode``.
    """

    total_entries: int
    most_recent_audit: date | None
    age_days: int | None
    max_age_days: int
    is_stale: bool
    is_missing: bool
    most_recent_summary: dict | None
    release_questions: ReleaseQuestionsReport | None = None

    def to_dict(self) -> dict:
        rq_dict: dict | None = None
        if self.release_questions is not None:
            rq_dict = {
                "has_block": self.release_questions.has_block,
                "answered_by": self.release_questions.answered_by,
                "answered_at": self.release_questions.answered_at,
                "per_question": self.release_questions.per_question,
                "all_present": self.release_questions.all_present,
                "all_long_enough": self.release_questions.all_long_enough,
                "all_cite_surface": self.release_questions.all_cite_surface,
                "reviewer_attribution_valid": self.release_questions.reviewer_attribution_valid,
                "is_complete": self.release_questions.is_complete,
            }
        return {
            "schema_version": 2,
            "total_entries": self.total_entries,
            "most_recent_audit": str(self.most_recent_audit) if self.most_recent_audit else None,
            "age_days": self.age_days,
            "max_age_days": self.max_age_days,
            "is_stale": self.is_stale,
            "is_missing": self.is_missing,
            "most_recent_summary": self.most_recent_summary,
            "release_questions": rq_dict,
        }


# ---------------------------------------------------------------------------
# Pure helpers — release-questions checks (J-R7.RULE58.RELEASE-QUESTIONS)
# ---------------------------------------------------------------------------


def _strip_for_blank_check(answer: str) -> str:
    """Return the lower-cased trimmed answer for blank-token comparison."""
    return (answer or "").strip().lower()


def _answer_present(answer: Any) -> bool:
    """An answer is "present" when it is a non-blank string.

    A YAML ``key: |`` block with no content parses as ``None`` — that
    counts as missing. A literal ``"n/a"`` or any token in
    ``_BLANK_ANSWER_TOKENS`` counts as missing too (Rule #58 §release-
    questions: "Nothing" = blocker).
    """
    if not isinstance(answer, str):
        return False
    return _strip_for_blank_check(answer) not in _BLANK_ANSWER_TOKENS


def _answer_long_enough(answer: Any, min_chars: int = RELEASE_ANSWER_MIN_CHARS) -> bool:
    """The answer's trimmed length is ≥ ``min_chars``."""
    if not isinstance(answer, str):
        return False
    return len(answer.strip()) >= min_chars


def _answer_cites_surface(answer: Any) -> bool:
    """The answer matches at least one surface-citation pattern."""
    if not isinstance(answer, str):
        return False
    return any(pat.search(answer) for pat in _SURFACE_CITATION_PATTERNS)


def compute_release_questions(entry: dict | None) -> ReleaseQuestionsReport:
    """Pure check of the ``release_questions`` block on one entry.

    Args:
        entry: the most-recent audit entry (or ``None`` if the registry
               is empty).

    Returns:
        A ``ReleaseQuestionsReport`` capturing presence, length, and
        surface-citation status per question. ``is_complete`` collapses
        the booleans into the single value the gate uses for the
        release-mode exit code.
    """
    if not isinstance(entry, dict):
        return ReleaseQuestionsReport(
            has_block=False,
            answered_by=None,
            answered_at=None,
            per_question={k: {"present": False, "long_enough": False, "cites_surface": False} for k in RELEASE_QUESTION_KEYS},
            all_present=False,
            all_long_enough=False,
            all_cite_surface=False,
            reviewer_attribution_valid=False,
            is_complete=False,
        )

    block = entry.get("release_questions")
    if not isinstance(block, dict):
        return ReleaseQuestionsReport(
            has_block=False,
            answered_by=None,
            answered_at=None,
            per_question={k: {"present": False, "long_enough": False, "cites_surface": False} for k in RELEASE_QUESTION_KEYS},
            all_present=False,
            all_long_enough=False,
            all_cite_surface=False,
            reviewer_attribution_valid=False,
            is_complete=False,
        )

    per_question: dict[str, dict] = {}
    for key in RELEASE_QUESTION_KEYS:
        ans = block.get(key)
        per_question[key] = {
            "present": _answer_present(ans),
            "long_enough": _answer_long_enough(ans),
            "cites_surface": _answer_cites_surface(ans),
            "length": len(ans.strip()) if isinstance(ans, str) else 0,
        }

    all_present = all(p["present"] for p in per_question.values())
    all_long_enough = all(p["long_enough"] for p in per_question.values())
    all_cite_surface = all(p["cites_surface"] for p in per_question.values())

    answered_by = block.get("answered_by")
    if not isinstance(answered_by, str):
        answered_by = None
    # Known automation actors and empty attribution are rejected. This does
    # not authenticate the remaining actor string.
    reviewer_attribution_valid = bool(
        answered_by
        and answered_by.strip()
        and answered_by.strip().lower() not in {"system", "auto", "bot", "ci"}
    )

    answered_at = block.get("answered_at")
    # YAML's `T`-separated literal `2026-06-05T17:20:00Z` parses as a
    # native `datetime` object (PyYAML's default). Accept both forms
    # so the UI display below shows the timestamp instead of `(unset)`.
    if isinstance(answered_at, (date, datetime)):
        answered_at = answered_at.isoformat()
    elif not isinstance(answered_at, str):
        answered_at = None

    is_complete = (
        all_present
        and all_long_enough
        and all_cite_surface
        and reviewer_attribution_valid
    )

    return ReleaseQuestionsReport(
        has_block=True,
        answered_by=answered_by,
        answered_at=answered_at,
        per_question=per_question,
        all_present=all_present,
        all_long_enough=all_long_enough,
        all_cite_surface=all_cite_surface,
        reviewer_attribution_valid=reviewer_attribution_valid,
        is_complete=is_complete,
    )


def parse_audit_date(value: Any) -> date | None:
    """The YAML loader returns either a `date` object or a string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def parse_audit_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 audit timestamp and normalize it to UTC.

    ``answered_at`` is the authoritative same-day ordering key. Native
    PyYAML datetimes and string timestamps are both accepted. A timezone-less
    legacy timestamp is treated as UTC so comparisons remain deterministic.
    """
    parsed: datetime
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            return None
        if candidate.endswith("Z"):
            candidate = f"{candidate[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _answered_at(entry: dict) -> datetime | None:
    """Return the normalized ``release_questions.answered_at`` timestamp."""
    block = entry.get("release_questions")
    if not isinstance(block, dict):
        return None
    return parse_audit_timestamp(block.get("answered_at"))


def compute_freshness(
    registry: dict | None,
    today: date,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> FreshnessReport:
    """Pure freshness computation; no I/O.

    Args:
        registry: parsed YAML payload (or `None` / empty if file missing).
        today: date to measure age against (test-injectable).
        max_age_days: window in days; > max ⇒ stale.

    Returns:
        FreshnessReport with the most-recent valid `audit_date`,
        age in days, stale/missing flags, AND a populated
        ``release_questions`` report (always present — the caller
        decides whether to ENFORCE it via ``--release-mode``).
    """
    registry = registry or {}
    entries = registry.get("entries") or []

    most_recent: date | None = None
    most_recent_entry: dict | None = None
    most_recent_answered_at: datetime | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        d = parse_audit_date(entry.get("audit_date"))
        if d is None:
            continue
        answered_at = _answered_at(entry)
        is_newer_day = most_recent is None or d > most_recent
        is_same_day = most_recent is not None and d == most_recent
        has_newer_timestamp = (
            is_same_day
            and answered_at is not None
            and (
                most_recent_answered_at is None
                or answered_at > most_recent_answered_at
            )
        )
        legacy_tie = (
            is_same_day
            and answered_at is None
            and most_recent_answered_at is None
        )
        # Same-day audits are ordered by the explicit ``answered_at``
        # timestamp, independent of file ordering. When both legacy entries
        # omit a timestamp, preserve the historic last-entry-wins fallback.
        if is_newer_day or has_newer_timestamp or legacy_tie:
            most_recent = d
            most_recent_entry = entry
            most_recent_answered_at = answered_at

    age_days = (today - most_recent).days if most_recent else None
    is_stale = (age_days is not None) and (age_days > max_age_days)
    is_missing = most_recent is None

    summary: dict | None = None
    if most_recent_entry is not None:
        summary = {
            "trigger": most_recent_entry.get("trigger"),
            "findings_count": most_recent_entry.get("findings_count"),
            "rules_implemented": most_recent_entry.get("rules_implemented"),
            "next_audit_due": str(most_recent_entry.get("next_audit_due", "")),
        }

    rq_report = compute_release_questions(most_recent_entry)

    return FreshnessReport(
        total_entries=len(entries),
        most_recent_audit=most_recent,
        age_days=age_days,
        max_age_days=max_age_days,
        is_stale=is_stale,
        is_missing=is_missing,
        most_recent_summary=summary,
        release_questions=rq_report,
    )


def load_registry(path: Path = REGISTRY) -> dict:
    """Load the YAML registry; return empty dict when file is absent.

    Absent-file is handled here (and surfaces as `is_missing=True`
    downstream); malformed YAML raises `yaml.YAMLError` so the gate
    fails loud (Rule #13).
    """
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _format_release_questions_status(rq: ReleaseQuestionsReport | None, *, blocking: bool) -> str:
    """Render the release_questions section of the human-readable report.

    Only called by ``_format_text_report``; the parts list there assembles
    the freshness lines first, then appends this. Splitting keeps the
    cyclomatic complexity bounded (Rule #22 Holzmann Rule 4).
    """
    if rq is None:
        return ""
    lines = ["", "  Rule #58 release-questions (J-R7.RULE58.RELEASE-QUESTIONS):"]
    if not rq.has_block:
        verb = "✗ FAIL" if blocking else "⚠"
        lines.append(
            f"    {verb} No `release_questions:` block on the most-recent entry.\n"
            f"      Add Q1/Q2/Q3 answers per docs/templates/release_audit_questions.md\n"
            f"      before tagging a release or signing a cert pack."
        )
        return "\n".join(lines)
    lines.append(f"    Answered by:        {rq.answered_by or '(unset)'}")
    lines.append(f"    Answered at:        {rq.answered_at or '(unset)'}")
    for key in RELEASE_QUESTION_KEYS:
        status = rq.per_question.get(key, {})
        present = "✓" if status.get("present") else "✗"
        long_ok = "✓" if status.get("long_enough") else "✗"
        cite = "✓" if status.get("cites_surface") else "✗"
        length = status.get("length", 0)
        lines.append(
            f"    {key:32s}  present={present}  length≥{RELEASE_ANSWER_MIN_CHARS}={long_ok} ({length})  cites_surface={cite}"
        )
    if rq.is_complete:
        lines.append("    ✓ All 3 release questions answered, long enough, and cite surfaces.")
    else:
        verb = "✗ FAIL" if blocking else "⚠"
        lines.append(
            f"    {verb} Release-mode incomplete. Fix the failing fields above before"
        )
        lines.append("      release-tag / cert_pack release (J-R7.RULE58.RELEASE-QUESTIONS).")
    return "\n".join(lines)


def _format_text_report(
    report: FreshnessReport,
    *,
    blocking: bool,
    release_mode: bool,
) -> str:
    """Render the human-readable status line."""
    if release_mode:
        mode_banner = "--release-mode (BLOCKING — Rule #58 + Rule #65)"
    elif blocking:
        mode_banner = "--check (BLOCKING per Rule #65)"
    else:
        mode_banner = "--report (advisory)"
    parts = [
        "Rule #58 — Rule-System Self-Audit freshness gate",
        f"  Mode:                 {mode_banner}",
        f"  Total audit entries:  {report.total_entries}",
        f"  Most recent audit:    {report.most_recent_audit or '(none)'}",
        f"  Age:                  {report.age_days if report.age_days is not None else '?'} days",
        f"  Freshness window:     {report.max_age_days} days",
    ]
    if report.is_missing:
        verb = "✗ FAIL" if (blocking or release_mode) else "⚠"
        parts.append(
            f"  {verb} No audit entries found. Run a rule-system audit + add an entry\n"
            f"    to docs/system/RULE_SYSTEM_AUDIT.yaml (Rule #58 + Rule #65)."
        )
    elif report.is_stale:
        verb = "✗ FAIL" if (blocking or release_mode) else "⚠"
        parts.append(
            f"  {verb} Audit stale (> {report.max_age_days} days). Schedule a fresh\n"
            f"    review per AGENTS.md §Rule #58 + Rule #65."
        )
    else:
        parts.append("  ✓ Audit fresh.")

    # Release-questions section: always rendered in --release-mode (so
    # the operator sees the per-question status), and rendered in
    # --report when the most-recent entry has a block (so local nudges
    # show progress). Hidden in --check (the legacy mode) to keep the
    # diff with the pre-J-R7.RULE58.RELEASE-QUESTIONS output minimal.
    if release_mode or (
        report.release_questions is not None and report.release_questions.has_block
    ):
        parts.append(_format_release_questions_status(report.release_questions, blocking=release_mode))

    return "\n".join(parts) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--report",
        action="store_true",
        help="Emit findings, exit 0 (advisory — for local nudges).",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 when stale or missing; exit 0 when fresh. Used by CI.",
    )
    mode.add_argument(
        "--release-mode",
        action="store_true",
        help=(
            "Stricter gate (J-R7.RULE58.RELEASE-QUESTIONS): in addition "
            "to --check freshness, the most-recent entry MUST carry a "
            "`release_questions:` block with 3 complete answers (Q1/Q2/Q3 "
            "≥ 100 chars each, citing a surface, with valid reviewer attribution). "
            "Used by the release-tag workflow; future producers must wire it explicitly."
        ),
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable manifest, exit 0 always.",
    )
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help=f"Freshness window in days (default {DEFAULT_MAX_AGE_DAYS}).",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=REGISTRY,
        help="Path to RULE_SYSTEM_AUDIT.yaml (defaults to the canonical location).",
    )
    args = parser.parse_args(argv)
    if not (args.report or args.check or args.json or args.release_mode):
        args.report = True

    if args.max_age_days < 0:
        parser.error("--max-age-days must be non-negative")

    registry = load_registry(args.registry)
    report = compute_freshness(registry, date.today(), args.max_age_days)

    if args.json:
        sys.stdout.write(json.dumps(report.to_dict(), indent=2, default=str) + "\n")
        return 0

    sys.stdout.write(
        _format_text_report(report, blocking=args.check, release_mode=args.release_mode)
    )

    # --check: freshness only.
    if args.check and (report.is_stale or report.is_missing):
        return 1
    # --release-mode: freshness + release-questions completeness.
    if args.release_mode:
        if report.is_stale or report.is_missing:
            return 1
        if report.release_questions is None or not report.release_questions.is_complete:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
