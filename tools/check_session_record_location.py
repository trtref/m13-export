#!/usr/bin/env python3
"""Rule #11 gate: keep the active plan bounded and its history verifiable.

``PENDING_PLAN.md`` is the current-state authority, not an ever-growing
chronological log.  It may carry one compact current-session record.  Older
records live in immutable, indexed files under ``docs/system/SESSION_ARCHIVE``.

The gate checks these durable invariants:

1. ``PENDING_PLAN.md`` is present, marked, and at most 10 KiB.
2. Exactly one bounded current-session block exists.
3. The archive index exists and every machine-indexed archive matches its
   recorded byte count and SHA-256.
4. ``AGENTS.md`` and Rule #11 carry the target marker.
5. Concrete session records do not leak into policy files.
"""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent.parent
PENDING_REL = Path("PENDING_PLAN.md")
AGENTS_REL = Path("AGENTS.md")
RULES_REL = Path("docs/system/RULES")
RULE11_REL = RULES_REL / "rule_11_session_closure_discipline_plan_as_code.md"
ARCHIVE_DIR_REL = Path("docs/system/SESSION_ARCHIVE")
ARCHIVE_INDEX_REL = ARCHIVE_DIR_REL / "INDEX.md"

AUTHORITY_MARKER = "<!-- SESSION_LOG_AUTHORITY: PENDING_PLAN.md -->"
TARGET_MARKER = "<!-- SESSION_CLOSURE_TARGET: PENDING_PLAN.md -->"
ARCHIVE_INDEX_MARKER = "<!-- SESSION_ARCHIVE_INDEX -->"
CURRENT_RECORD_BEGIN = "<!-- CURRENT_SESSION_RECORD_BEGIN -->"
CURRENT_RECORD_END = "<!-- CURRENT_SESSION_RECORD_END -->"

MAX_PENDING_BYTES = 10 * 1024
MAX_CURRENT_RECORD_BYTES = 2 * 1024

_ARCHIVE_ENTRY_RE = re.compile(
    r"<!-- SESSION_ARCHIVE_FILE "
    r"path=(?P<path>[A-Za-z0-9._/-]+) "
    r"bytes=(?P<bytes>[0-9]+) "
    r"sha256=(?P<sha256>[0-9a-f]{64}) -->"
)
_SESSION_HEADING_RE = re.compile(
    r"^\s*#{2,6}\s+(?:"
    r"(?:جلسة|Session)\s+"
    r"(?:إغلاق|تنفيذ|فحص|تصحيح|إزالة|نظام|Closure|Execution|Record)"
    r"|"
    r"J-[A-Za-z0-9][A-Za-z0-9._+-]*\s+—\s+"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}\s+—"
    r").*$",
    re.IGNORECASE,
)

_RECORD_PATTERNS = (
    re.compile(
        r"^\s*>\s*\*\*\s*(?:إغلاق جلسة|جلسة إغلاق|جلسة تنفيذ)\s*\*\*\s*:"
    ),
    re.compile(r"^\s*#{1,6}\s+(?:إغلاق جلسة|جلسة إغلاق|جلسة تنفيذ)\b"),
    re.compile(
        r"^\s*(?:>\s*)?(?:#{1,6}\s+)?"
        r"(?:Session Closure Record|Session Execution Record)\b",
        re.IGNORECASE,
    ),
)


def _protected_files(root: Path) -> Iterable[Path]:
    agents = root / AGENTS_REL
    if agents.is_file():
        yield agents
    rules_dir = root / RULES_REL
    if rules_dir.is_dir():
        yield from sorted(rules_dir.rglob("*.md"))


def _current_record_bounds(text: str) -> tuple[int, int] | None:
    if text.count(CURRENT_RECORD_BEGIN) != 1:
        return None
    if text.count(CURRENT_RECORD_END) != 1:
        return None
    begin = text.index(CURRENT_RECORD_BEGIN) + len(CURRENT_RECORD_BEGIN)
    end = text.index(CURRENT_RECORD_END)
    if begin > end:
        return None
    return begin, end


def _audit_archive_index(root: Path, issues: list[str]) -> int:
    index = root / ARCHIVE_INDEX_REL
    if not index.is_file():
        issues.append(f"{ARCHIVE_INDEX_REL}: missing archive index")
        return 0

    index_text = index.read_text(encoding="utf-8")
    marker_count = index_text.count(ARCHIVE_INDEX_MARKER)
    if marker_count != 1:
        issues.append(
            f"{ARCHIVE_INDEX_REL}: expected exactly one archive marker; "
            f"found {marker_count}"
        )

    entries = list(_ARCHIVE_ENTRY_RE.finditer(index_text))
    if not entries:
        issues.append(f"{ARCHIVE_INDEX_REL}: no machine-indexed archive files")
        return 0

    archive_root = (root / ARCHIVE_DIR_REL).resolve()
    for match in entries:
        rel_value = match.group("path")
        candidate = (archive_root / rel_value).resolve()
        try:
            candidate.relative_to(archive_root)
        except ValueError:
            issues.append(
                f"{ARCHIVE_INDEX_REL}: archive path escapes archive directory: "
                f"{rel_value}"
            )
            continue
        if not candidate.is_file():
            issues.append(
                f"{ARCHIVE_INDEX_REL}: indexed archive is missing: {rel_value}"
            )
            continue
        payload = candidate.read_bytes()
        expected_bytes = int(match.group("bytes"))
        if len(payload) != expected_bytes:
            issues.append(
                f"{rel_value}: archive byte count mismatch; "
                f"expected {expected_bytes}, found {len(payload)}"
            )
        actual_sha256 = hashlib.sha256(payload).hexdigest()
        if actual_sha256 != match.group("sha256"):
            issues.append(
                f"{rel_value}: archive SHA-256 mismatch; "
                f"expected {match.group('sha256')}, found {actual_sha256}"
            )
    return len(entries)


def audit(root: Path = ROOT) -> dict[str, object]:
    """Return a structured audit without mutating the repository."""
    issues: list[str] = []
    pending = root / PENDING_REL
    agents = root / AGENTS_REL
    rule11 = root / RULE11_REL
    archive_entries = 0

    if not pending.is_file():
        issues.append(f"{PENDING_REL}: missing current-state authority")
    else:
        pending_bytes = pending.read_bytes()
        pending_text = pending_bytes.decode("utf-8")
        marker_count = pending_text.count(AUTHORITY_MARKER)
        if marker_count != 1:
            issues.append(
                f"{PENDING_REL}: expected exactly one authority marker; "
                f"found {marker_count}"
            )
        if len(pending_bytes) > MAX_PENDING_BYTES:
            issues.append(
                f"{PENDING_REL}: active-plan budget exceeded; "
                f"{len(pending_bytes)} > {MAX_PENDING_BYTES} bytes"
            )

        bounds = _current_record_bounds(pending_text)
        if bounds is None:
            issues.append(
                f"{PENDING_REL}: expected exactly one ordered current-session "
                "record block"
            )
        else:
            begin, end = bounds
            current_record = pending_text[begin:end].strip()
            record_bytes = len(current_record.encode("utf-8"))
            if record_bytes > MAX_CURRENT_RECORD_BYTES:
                issues.append(
                    f"{PENDING_REL}: current-session record budget exceeded; "
                    f"{record_bytes} > {MAX_CURRENT_RECORD_BYTES} bytes"
                )
            headings = [
                line
                for line in current_record.splitlines()
                if _SESSION_HEADING_RE.search(line)
            ]
            if len(headings) > 1:
                issues.append(
                    f"{PENDING_REL}: current-session block contains "
                    f"{len(headings)} session headings; expected at most one"
                )

            outside_record = pending_text[:begin] + pending_text[end:]
            for line_number, line in enumerate(
                outside_record.splitlines(), start=1
            ):
                if _SESSION_HEADING_RE.search(line):
                    issues.append(
                        f"{PENDING_REL}:{line_number}: session history must be "
                        "inside the current-session block or the archive"
                    )

    archive_entries = _audit_archive_index(root, issues)

    for path, label in ((agents, AGENTS_REL), (rule11, RULE11_REL)):
        if not path.is_file():
            issues.append(f"{label}: missing policy file")
            continue
        marker_count = path.read_text(encoding="utf-8").count(TARGET_MARKER)
        if marker_count != 1:
            issues.append(
                f"{label}: expected exactly one closure-target marker; "
                f"found {marker_count}"
            )

    scanned = 0
    for path in _protected_files(root):
        scanned += 1
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if any(pattern.search(line) for pattern in _RECORD_PATTERNS):
                rel = path.relative_to(root)
                issues.append(
                    f"{rel}:{line_number}: session record is forbidden here; "
                    f"move it to {PENDING_REL}"
                )

    return {
        "current_authority": str(PENDING_REL),
        "archive_index": str(ARCHIVE_INDEX_REL),
        "archive_entries": archive_entries,
        "protected_files_scanned": scanned,
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on findings")
    mode.add_argument("--report", action="store_true", help="report only")
    args = parser.parse_args()

    result = audit()
    issues = result["issues"]
    assert isinstance(issues, list)
    print(
        "Rule #11 active-plan/archive hygiene: "
        f"{result['protected_files_scanned']} protected files scanned, "
        f"{result['archive_entries']} archive entries verified, "
        f"{len(issues)} issue(s)"
    )
    for issue in issues:
        print(f"ERROR: {issue}")

    if args.check and issues:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
