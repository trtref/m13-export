#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-SRH Phase 4 — exact-identity ``ui_orphan`` ratchet gate.

Reads ``docs/system/UI_RUNTIME_REACH.yaml`` and compares the complete live
identity set of ``status: ui_orphan`` entries against the append-only exact
baseline in ``docs/system/UI_ORPHAN_BASELINE.yaml``. The plan
``PLANS/LAUNCHER_AND_SYSTEM_GAPS/07_SYSTEM_REACH_HARDENING.md`` Phase 4
establishes the invariant: the count must MONOTONICALLY DECREASE (or
stay equal) across PRs. The pattern is borrowed from
[[dal-a-traceability-ungated-gap]] — "ratchet gate".

Why the gate matters: today nothing prevents a future PR from adding
a wizard field whose runtime consumer doesn't ship in the same change.
The result is an invisible Rule #16 violation: the field looks active
to the operator but the runtime ignores it. The ratchet structurally
catches the regression at PR review.

Usage::

    # Audit + human-readable report.
    tools/check_orphan_ratchet.py

    # Strict CI gate. Exit 1 on additions, substitutions, or stale baseline.
    tools/check_orphan_ratchet.py --check --base-ref <trusted-event-sha>

    # Machine-readable.
    tools/check_orphan_ratchet.py --json

Procedure when a PR CLOSES an orphan:
    1) flip the ``status`` to ``wired`` (or ``removed``) in
       UI_RUNTIME_REACH.yaml,
    2) remove its exact identity from the baseline and append one reviewed
       strictly-decreasing history event in the same change.

Stdlib-only — no PyYAML dependency. The schema is hand-curated; the
parser below is the canonical reader for the baseline file.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import exact_identity_ratchet as exact
from ci_history_baseline import validate_ci_history_contract

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_REACH_PATH = REPO_ROOT / "docs" / "system" / "UI_RUNTIME_REACH.yaml"
BASELINE_PATH = REPO_ROOT / "docs" / "system" / "UI_ORPHAN_BASELINE.yaml"
UI_REACH_REL = UI_REACH_PATH.relative_to(REPO_ROOT)
BASELINE_REL = BASELINE_PATH.relative_to(REPO_ROOT)
RATCHET_ID = "ui_runtime_orphans"
SOURCE = "docs/system/UI_RUNTIME_REACH.yaml::entries[status=ui_orphan]"
V1_CEILING_KEY = "ui_orphan_baseline"


# ---------------------------------------------------------------------------
# UI_RUNTIME_REACH.yaml — count of ui_orphan entries.
# ---------------------------------------------------------------------------

# The status line shape in UI_RUNTIME_REACH.yaml is::
#
#     status: ui_orphan
#     status: wired  # promoted 2026-05-23 by J-R7.AERO-FIX
#
# We accept a trailing ``#`` comment so the parser does not break when
# the registry author leaves an inline note.
_STATUS_RX = re.compile(
    r"^\s*status:\s*([A-Za-z_]+)\s*(?:#.*)?$",
)
_ID_RX = re.compile(r"^\s*-\s*id:\s*([A-Za-z0-9_\-\.]+)\s*$")


@dataclass(frozen=True)
class OrphanEntry:
    entry_id: str
    line: int


def collect_ui_orphans_text(src: str) -> tuple[OrphanEntry, ...]:
    """Return every orphan identity from registry source text.

    Pairs each ``- id: X`` with the FIRST ``status:`` line that follows
    it (the entry-local status). This survives a registry with inline
    YAML comments and trailing notes.
    """
    lines = src.splitlines()
    orphans: list[OrphanEntry] = []
    current_id: str | None = None
    current_id_line: int = -1
    saw_status = False

    for idx, raw in enumerate(lines, start=1):
        m_id = _ID_RX.match(raw)
        if m_id:
            current_id = m_id.group(1)
            current_id_line = idx
            saw_status = False
            continue
        if current_id is None or saw_status:
            continue
        m_status = _STATUS_RX.match(raw)
        if m_status:
            saw_status = True
            if m_status.group(1) == "ui_orphan":
                orphans.append(
                    OrphanEntry(entry_id=current_id, line=current_id_line)
                )
    return tuple(orphans)


def collect_ui_orphans(path: Path = UI_REACH_PATH) -> tuple[OrphanEntry, ...]:
    return collect_ui_orphans_text(path.read_text(encoding="utf-8"))


def load_baseline(path: Path = BASELINE_PATH) -> dict:
    """Load the versioned exact baseline, failing loud on absence/malformed YAML."""
    if not path.exists():
        raise SystemExit(
            f"FATAL: {path} is missing. The ratchet gate cannot run without "
            "an exact baseline. See "
            "PLANS/LAUNCHER_AND_SYSTEM_GAPS/07_SYSTEM_REACH_HARDENING.md "
            "Phase 4 for the migration procedure."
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
    orphans: tuple[OrphanEntry, ...]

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
    reach_path: Path = UI_REACH_PATH,
    baseline_path: Path = BASELINE_PATH,
) -> Verdict:
    orphans = collect_ui_orphans(reach_path)
    baseline = load_baseline(baseline_path)
    exact_verdict = exact.classify(
        (entry.entry_id for entry in orphans),
        baseline,
        ratchet_id=RATCHET_ID,
        source=SOURCE,
    )
    return Verdict(
        exact_verdict=exact_verdict,
        orphans=orphans,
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
                UI_REACH_REL,
            )
            previous_ids = [
                entry.entry_id
                for entry in collect_ui_orphans_text(previous_source)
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
    out.append("# ui_orphan ratchet — UI_RUNTIME_REACH.yaml")
    out.append("")
    out.append(f"- live `ui_orphan` count: {v.live_count}")
    out.append(f"- baseline ceiling:       {v.baseline}")
    if v.regressed:
        out.append(f"- VERDICT: {v.exact_verdict.state.upper()}")
    else:
        out.append("- VERDICT: EXACT IDENTITY SET MATCH")
    out.append(f"- baseline sha256: {v.exact_verdict.baseline_sha256}")
    out.append(f"- current sha256:  {v.exact_verdict.current_sha256}")
    out.append("")
    out.append("## Live ui_orphan entries")
    out.append("")
    if not v.orphans:
        out.append("(none)")
    else:
        for entry in v.orphans:
            out.append(
                f"- `{entry.entry_id}` "
                f"(UI_RUNTIME_REACH.yaml:{entry.line})"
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
            "orphans": [
                {"id": e.entry_id, "line": e.line} for e in v.orphans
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
                f"FAIL: ui_orphan exact ratchet state="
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
            f"OK: exact {verdict.live_count}/{verdict.baseline} ui_orphan "
            "identity set; trusted history unchanged.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
