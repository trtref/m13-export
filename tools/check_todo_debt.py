#!/usr/bin/env python3
"""check_todo_debt.py — Rule #22 / J-R7.11.11 CI gate.

Every TODO / FIXME / XXX / HACK in JIHAD production code must carry:
  1. An owner in parentheses:  TODO(carlos)  or  FIXME(team)
  2. A tracker reference:      J-RX.Y.Z  or  MOCK_DEBT::<id>

Bare TODOs without owner + tracker = silent debt that grows unnoticed.

Detection (regex-based, fast, no AST needed):

  PASS:  // TODO(carlos): J-R8.3 — refactor ablation model
  PASS:  # FIXME(team): see MOCK_DEBT::burn-ablation-pending
  PASS:  // allow-todo: sentinel value for unimplemented wizard pages
  FAIL:  // TODO: fix later
  FAIL:  # FIXME: handle edge case
  FAIL:  // HACK
  FAIL:  /* XXX */

Waiver:  add '# allow-todo: <reason>' or '// allow-todo: <reason>'
on the same line to suppress. Waivers should be registered in
MOCK_DEBT.yaml::maintainability_debt with remove_by_session.

Scope exclusions (not scanned):
  - _deps/, node_modules/, 6DOF_v4_pure/, web/dist/, __pycache__
  - *_generated.{py,cpp,hpp,ts}
  - tests/, __tests__/, conftest.py  (test TODOs are lower priority)
  - AGENTS.md, PENDING_PLAN.md, COMPLETED_PLAN.md, PROGRESS.md (docs)
  - tools/check_todo_debt.py itself
  - tools/check_baseline_anchor.py (references "TODO" as banned citation)
  - tools/build_traceability_matrix.py, tools/req_scanner.py (SR-XXX patterns)

Exit codes (same contract as check_no_silent_except.py):
    0  — all TODOs have owner + tracker (or are waived/excluded)
    1  — bare TODOs found (CI blocker)

Usage:
    python3 tools/check_todo_debt.py                  # default scope
    python3 tools/check_todo_debt.py --report          # print but exit 0
    python3 tools/check_todo_debt.py path/to/dir/      # custom scope

@req SR-MAINTAINABILITY-TODO-001 (J-R7.11.11 — Rule #22 TODO debt enforcement)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# XXX is intentionally CASE-SENSITIVE: the all-caps form is the Knuth
# convention for a debt marker; lowercase `xxx` is invariably a format
# placeholder (e.g. `"x.xxx m"`) or a synthetic identifier (`xxx-y-zzz`),
# never a real TODO. TODO/FIXME/HACK remain case-insensitive because
# lowercase forms (`todo:`) do appear in real code comments.
# The `(?i:...)` inline flag scopes case insensitivity to the first
# alternative only (without it, the module-level IGNORECASE flag would
# leak into `\bXXX\b` and re-introduce the format-placeholder false
# positive that Rule #15 demands we kill at the root).
TODO_PATTERN = re.compile(
    r'(?i:\b(?:TODO|FIXME|HACK)\b)|\bXXX\b',
)

OWNER_PATTERN = re.compile(
    r'(?i:\b(?:TODO|FIXME|HACK)\s*\(\s*\w+)|\bXXX\s*\(\s*\w+',
)

# Accept the J-R7.X.Y session-ID family AND the broader J-<PHASE>.<X>(.<Y>)
# family used by GAIN_SCHEDULING (`J-GS.QNORM.F`), Air-launch (`J-AIR.5.1`),
# Mission (`J-MIS.1.1`), GNC follow-ups (`J-GNC.FOLLOWUP`), single-token
# umbrellas (`J-WING`), and RULE-named sessions (`J-R7.RULE18-ENF`). The
# MOCK_DEBT:: form remains a universal escape hatch.
TRACKER_PATTERN = re.compile(
    r'J-[A-Z0-9]+(?:[.\-][A-Z0-9]+)*|MOCK_DEBT::',
)

WAIVER_MARKER = "allow-todo:"

EXCLUDED_DIRS = frozenset([
    '_deps', 'node_modules', '6DOF_v4_pure', 'dist',
    '__pycache__', '.git', 'build', '.venv', 'venv',
    # CI workflow YAML configures the gate itself + carries describing
    # text that mentions "TODO debt" by its very job name — not
    # production code (Rule #15: don't gate the gate's own ladder).
    '.github',
])

EXCLUDED_FILENAMES = frozenset([
    'AGENTS.md', 'PENDING_PLAN.md', 'COMPLETED_PLAN.md', 'PROGRESS.md',
    # MOCK_DEBT.yaml IS the tracker registry — it cannot be expected to
    # also be a tracker reference for itself. Narrative text inside debt
    # entries that mentions "TODO"/"HACK"/"FIXME" is documenting other
    # debt, not introducing new bare TODO debt (Rule #15 — don't gate
    # the registry on the registry's own vocabulary).
    'MOCK_DEBT.yaml',
    'check_todo_debt.py', 'check_baseline_anchor.py',
    'build_traceability_matrix.py', 'req_scanner.py',
    'SRS.yaml', 'traceability_matrix.yaml',
])

SCANNED_EXTENSIONS = frozenset([
    '.py', '.cpp', '.hpp', '.h', '.ts', '.vue', '.yaml', '.yml',
])

FALSE_POSITIVE_PATTERNS = [
    re.compile(r'SR-XXX', re.IGNORECASE),
    re.compile(r'0x[0-9A-Fa-f]*XXX'),
    re.compile(r'R-XXX'),
    re.compile(r"'#\s*TODO:"),
    re.compile(r'"#\s*TODO:'),
]


def _is_excluded_dir(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_DIRS:
            return True
    return False


def _is_test_file(path: Path) -> bool:
    parts_str = str(path)
    return (
        '/tests/' in parts_str
        or '/__tests__/' in parts_str
        or '/test_' in path.name
        or path.name.startswith('test_')
        or path.name == 'conftest.py'
        or '.spec.' in path.name
    )


def _is_false_positive(line: str) -> bool:
    """Detect lines where TODO/XXX/HACK appear as data, not as markers."""
    stripped = line.strip()
    if stripped.startswith(("'# TODO:", '"# TODO:')):
        return True
    for pat in FALSE_POSITIVE_PATTERNS:
        if pat.search(line) and not re.search(r'\bTODO\b.*\bTODO\b', line):
            clean = pat.sub('', line)
            if not TODO_PATTERN.search(clean):
                return True
    return False


def _has_yaml_sentinel(line: str) -> bool:
    """YAML-export TODO sentinels: '# TODO: from Page X.Y' are design-
    intentional placeholders (wizard fields not yet captured)."""
    return bool(re.search(r"'#\s*TODO:\s*from Page", line))


def scan_file(path: Path) -> list[dict]:
    """Return list of {path, line, lineno, issue} for bare TODOs."""
    hits: list[dict] = []
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return hits

    for lineno, line in enumerate(text.splitlines(), 1):
        if not TODO_PATTERN.search(line):
            continue

        if WAIVER_MARKER in line.lower():
            continue

        if _is_false_positive(line):
            continue

        if _has_yaml_sentinel(line):
            continue

        has_owner = bool(OWNER_PATTERN.search(line))
        has_tracker = bool(TRACKER_PATTERN.search(line))

        issues: list[str] = []
        if not has_owner:
            issues.append("missing owner — add TODO(name)")
        if not has_tracker:
            issues.append("missing tracker — add J-RX.Y.Z or MOCK_DEBT::<id>")

        if issues:
            hits.append({
                'path': str(path),
                'lineno': lineno,
                'line': line.rstrip(),
                'issues': issues,
            })

    return hits


def scan_tree(root: Path) -> list[dict]:
    all_hits: list[dict] = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        if path.suffix not in SCANNED_EXTENSIONS:
            continue
        if _is_excluded_dir(path):
            continue
        if path.name in EXCLUDED_FILENAMES:
            continue
        if '_generated' in path.name:
            continue
        if _is_test_file(path):
            continue
        all_hits.extend(scan_file(path))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Rule #22 TODO debt checker (J-R7.11.11)',
    )
    parser.add_argument(
        'root', nargs='?', default='.',
        help='Root directory to scan (default: current dir)',
    )
    parser.add_argument(
        '--report', action='store_true',
        help='Print findings but exit 0 (non-blocking mode)',
    )
    parser.add_argument(
        '--json', action='store_true',
        help='Output as JSON instead of human-readable',
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    hits = scan_tree(root)

    if args.json:
        import json
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif hits:
        print(f"\n{'='*70}")
        print(f"  Rule #22 TODO Debt Checker — {len(hits)} bare TODO(s) found")
        print(f"{'='*70}\n")

        by_file: dict[str, list[dict]] = {}
        for h in hits:
            by_file.setdefault(h['path'], []).append(h)

        for fpath, file_hits in sorted(by_file.items()):
            rel = str(Path(fpath).relative_to(root))
            print(f"  {rel}")
            for h in file_hits:
                issue_str = '; '.join(h['issues'])
                print(f"    L{h['lineno']:>4}: {issue_str}")
                trimmed = h['line'].strip()
                if len(trimmed) > 100:
                    trimmed = trimmed[:97] + '...'
                print(f"          {trimmed}")
            print()

        print(f"  Total: {len(hits)} bare TODO(s) in {len(by_file)} file(s)")
        print(f"  Fix: add (owner) + tracker ref, or waive with 'allow-todo: <reason>'")
        print()
    else:
        print("✅ Rule #22 TODO debt: all TODOs have owner + tracker (or waived).")

    if hits and not args.report:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
