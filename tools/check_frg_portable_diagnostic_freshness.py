#!/usr/bin/env python3
"""Rebuild the FRG portable diagnostic and reject stale durable evidence."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from run_frg_portable_diagnostic import DiagnosticError, execute  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = Path("docs/system/FRG_PORTABLE_DIAGNOSTIC_REPORT.json")
EXPECTED_STATUS = "run_blocked"
REPRODUCIBILITY_RUNS = 2


class FreshnessError(ValueError):
    """Malformed durable report or unsupported report schema."""


def load_report(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FreshnessError(f"cannot load {path}: {type(exc).__name__}: {exc}") from exc
    if not isinstance(value, dict):
        raise FreshnessError(f"{path} must contain a JSON object")
    return value


def canonical_report(report: dict[str, Any]) -> dict[str, Any]:
    """Remove only fields expected to vary across otherwise valid toolchains."""
    try:
        canonical = copy.deepcopy(report)
        compiler = canonical["compiler"]
        build = canonical["build"]
        if not isinstance(compiler, dict) or not isinstance(build, dict):
            raise TypeError("compiler/build must be objects")
        for field in ("path", "version"):
            if field not in compiler:
                raise KeyError(f"compiler.{field}")
        compiler.pop("path", None)
        compiler.pop("version", None)
        for field in ("binary_sha256", "stdout_sha256", "stderr_sha256"):
            build.pop(field, None)
    except (KeyError, TypeError) as exc:
        raise FreshnessError(f"malformed diagnostic report: {exc}") from exc
    return canonical


def _diff_paths(expected: Any, actual: Any, prefix: str = "$") -> list[str]:
    if type(expected) is not type(actual):
        return [f"{prefix}: type {type(expected).__name__} != {type(actual).__name__}"]
    if isinstance(expected, dict):
        findings: list[str] = []
        for key in sorted(set(expected) | set(actual)):
            child = f"{prefix}.{key}"
            if key not in expected:
                findings.append(f"{child}: unexpected live field")
            elif key not in actual:
                findings.append(f"{child}: missing live field")
            else:
                findings.extend(_diff_paths(expected[key], actual[key], child))
        return findings
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return [f"{prefix}: length {len(expected)} != {len(actual)}"]
        findings = []
        for index, (expected_item, actual_item) in enumerate(zip(expected, actual, strict=True)):
            findings.extend(_diff_paths(expected_item, actual_item, f"{prefix}[{index}]"))
        return findings
    return [] if expected == actual else [f"{prefix}: durable={expected!r} live={actual!r}"]


def check_reports(expected: dict[str, Any], first: dict[str, Any], second: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    if first != second:
        findings.append("same-environment build-probe is not byte-deterministic")
        findings.extend(f"reproducibility {item}" for item in _diff_paths(first, second))
    build = first.get("build")
    if not isinstance(build, dict) or build.get("attempted") is not True or build.get("returncode") != 0:
        findings.append("live build-probe did not compile successfully")
    compiler = first.get("compiler")
    if not isinstance(compiler, dict) or not isinstance(compiler.get("path"), str) or not compiler.get("path"):
        findings.append("live compiler path is missing")
    if not isinstance(compiler, dict) or not isinstance(compiler.get("version"), str) or not compiler.get("version"):
        findings.append("live compiler version is missing")
    if first.get("status") != EXPECTED_STATUS:
        findings.append(f"live status must remain {EXPECTED_STATUS}")
    run = first.get("run")
    if not isinstance(run, dict) or run.get("attempted") is not False:
        findings.append("freshness probe must not execute legacy main1")
    try:
        expected_canonical = canonical_report(expected)
        live_canonical = canonical_report(first)
    except FreshnessError as exc:
        findings.append(str(exc))
        return findings
    semantic_drift = _diff_paths(expected_canonical, live_canonical)
    findings.extend(f"semantic freshness {item}" for item in semantic_drift)
    return findings


def run_checks(root: Path = ROOT, report_path: Path = DEFAULT_REPORT) -> list[str]:
    root = root.resolve()
    expected = load_report(root / report_path)
    first = execute(root, "build-probe", 5, 1)
    second = execute(root, "build-probe", 5, 1)
    return check_reports(expected, first, second)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--check", action="store_true", help="CI mode (default behavior)")
    args = parser.parse_args(argv)
    try:
        findings = run_checks(args.root, args.report)
    except (FreshnessError, DiagnosticError, OSError) as exc:
        print(f"FRG portable diagnostic freshness: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if findings:
        print(f"FRG portable diagnostic freshness: FAIL ({len(findings)} issue(s))", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        return 1
    print(
        "FRG portable diagnostic freshness: PASS "
        f"(status={EXPECTED_STATUS}; reproducibility_runs={REPRODUCIBILITY_RUNS}; "
        "cross_environment=semantic)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
