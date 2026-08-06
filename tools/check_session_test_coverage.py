#!/usr/bin/env python3
"""Rule #29 advisory gate — warn when DAL ≥ B files change without essential tests.

This is a LIGHTWEIGHT reminder tool, not a hard enforcement gate.  It checks
whether files modified in a changeset fall into DAL ≥ B scope and, if so,
prints warnings about missing test-coverage indicators (adversarial fixtures,
baseline registry entries).

CLI:
    python3 tools/check_session_test_coverage.py          # auto-detect via git
    python3 tools/check_session_test_coverage.py --files core_cpp/src/nav/ekf15.cpp
    python3 tools/check_session_test_coverage.py --report  # always exit 0

@req SR-RULE29-TEST-PRIORITY-001
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    from tools.mock_debt_registry import registry_contains_text
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import registry_contains_text

REPO_ROOT = Path(__file__).resolve().parent.parent

# Paths whose modification implies DAL ≥ B scope.
DAL_B_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"^core_cpp/src/(nav|gnc|dynamics|estimator|sim|fdir|control|math)/"),
    re.compile(r"^embedded/(drivers|runtime|rt|boards)/"),
    re.compile(r"^py_glue/m13_py/server/(burn|missions|audit|security|sim_runner|gnc_factories)\.py$"),
]

# Map from module directory to the adversarial test file convention.
ADVERSARIAL_MAP: dict[str, list[str]] = {
    "nav": ["core_cpp/tests/test_nav_adversarial.cpp"],
    "gnc": ["core_cpp/tests/test_gnc_adversarial.cpp"],
}


def _changed_files_git() -> list[str]:
    """Return files changed in the last commit (relative to repo root)."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", "HEAD~1", "HEAD"],
            cwd=str(REPO_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return [f.strip() for f in out.splitlines() if f.strip()]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []


def _is_dal_b(path: str) -> bool:
    return any(p.search(path) for p in DAL_B_PATTERNS)


def _module_from_path(path: str) -> str | None:
    """Extract the domain module name (nav, gnc, dynamics, ...) from a path."""
    m = re.match(r"^core_cpp/src/(\w+)/", path)
    return m.group(1) if m else None


def _check_adversarial(module: str) -> tuple[bool, str]:
    """Check whether an adversarial test file exists for the given module."""
    candidates = ADVERSARIAL_MAP.get(module, [])
    if not candidates:
        return True, f"no adversarial convention defined for '{module}'"
    for c in candidates:
        if (REPO_ROOT / c).exists():
            return True, c
    return False, f"missing adversarial fixture for '{module}' (expected {candidates})"


def _check_baseline_registry(path: str) -> tuple[bool, str]:
    """Check whether the changed .cpp has an entry in BASELINE_REGISTRY.yaml."""
    registry = REPO_ROOT / "docs" / "system" / "BASELINE_REGISTRY.yaml"
    if not registry.exists():
        return True, "BASELINE_REGISTRY.yaml not found (skipped)"
    content = registry.read_text()
    basename = Path(path).stem
    if basename in content:
        return True, f"'{basename}' found in BASELINE_REGISTRY.yaml"
    mock_debt = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
    if mock_debt.exists() and registry_contains_text(
        basename,
        mock_debt,
        include_archive=True,
    ):
        return True, f"'{basename}' has baseline_missing waiver in MOCK_DEBT.yaml"
    return False, f"'{basename}' has no entry in BASELINE_REGISTRY.yaml or MOCK_DEBT.yaml"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--files", nargs="*", default=None,
        help="Explicit file list (relative to repo root). If omitted, uses git diff.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode — always exit 0 regardless of warnings.",
    )
    parser.add_argument(
        "--repo-root", type=Path, default=None,
        help="Override repo root (defaults to parent of this script's directory).",
    )
    args = parser.parse_args()

    global REPO_ROOT
    if args.repo_root:
        REPO_ROOT = args.repo_root.resolve()

    files = args.files if args.files is not None else _changed_files_git()
    if not files:
        print("ℹ  No files in changeset (or git not available). Nothing to check.")
        return 0

    dal_b_files = [f for f in files if _is_dal_b(f)]
    if not dal_b_files:
        print(f"✅  No DAL ≥ B files in changeset ({len(files)} file(s) checked).")
        return 0

    print(f"🔍  {len(dal_b_files)} DAL ≥ B file(s) in changeset:")
    for f in dal_b_files:
        print(f"     {f}")
    print()

    warnings: list[str] = []
    modules_checked: set[str] = set()

    for f in dal_b_files:
        module = _module_from_path(f)

        if module and module not in modules_checked:
            modules_checked.add(module)
            ok, detail = _check_adversarial(module)
            if ok:
                print(f"  ✅  Adversarial ({module}): {detail}")
            else:
                warnings.append(f"  ⚠   Adversarial: {detail}")
                print(warnings[-1])

        if f.endswith(".cpp") and "core_cpp/src/" in f:
            ok, detail = _check_baseline_registry(f)
            if ok:
                print(f"  ✅  Baseline ({Path(f).stem}): {detail}")
            else:
                warnings.append(f"  ⚠   Baseline: {detail}")
                print(warnings[-1])

    print()
    if warnings:
        print(f"{'─' * 60}")
        print(f"⚠   {len(warnings)} warning(s) — review Rule #29 essential tests:")
        print(f"    See docs/templates/session_closure.md for the full checklist.")
        print(f"{'─' * 60}")
        if not args.report:
            return 1
    else:
        print("✅  All checked indicators present.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
