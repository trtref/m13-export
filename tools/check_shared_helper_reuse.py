#!/usr/bin/env python3
"""Blocking Rule #23 ratchet for shared-helper reuse.

The repository has substantial historical exact duplication.  Treating that
debt as zero would be false; allowing an advisory scanner would be toothless.
This gate therefore records the complete finding set in
``docs/system/REUSABILITY_BASELINE.json`` and blocks:

* every new duplicate fingerprint,
* every expansion of an existing duplicate to another file,
* every stale baseline after duplication is removed, and
* every scanner/read/parse failure.

Updating the baseline is an explicit reviewed action and must name the
tracking session.  Similar-but-not-exact code and abstraction quality remain
engineering guidance, not mechanically enforced claims.

@req SR-MAINTAINABILITY-DUP-001
@req SR-MAINTAINABILITY-DUP-002
@req SR-MAINTAINABILITY-DUP-003
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from tools.mock_debt_registry import load_mock_debt as load_registry
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt as load_registry

from _duplication_gate import (
    ALGORITHM_ID,
    DEFAULT_MIN_FILES,
    DEFAULT_MIN_LINES,
    DEFAULT_MIN_TOKENS,
    DOMAIN_CONFIGS,
    PROJECT_ROOT,
    ScanSummary,
    render_summary,
    scan_domain,
)

BASELINE_PATH = PROJECT_ROOT / "docs" / "system" / "REUSABILITY_BASELINE.json"
MOCK_DEBT_PATH = PROJECT_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
SCHEMA_VERSION = 1
DEBT_IDS = {
    "ts_vue": "rule23-ts-vue-exact-duplication-baseline",
    "python": "rule23-python-exact-duplication-baseline",
    "cpp": "rule23-cpp-exact-duplication-baseline",
}


def scan_repository(
    *,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, ScanSummary]:
    return {
        key: scan_domain(config, project_root=project_root)
        for key, config in DOMAIN_CONFIGS.items()
    }


def build_baseline_payload(
    summaries: Mapping[str, ScanSummary],
    *,
    tracking_session: str,
    baseline_date: str,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "algorithm": ALGORITHM_ID,
        "policy": {
            "min_lines": DEFAULT_MIN_LINES,
            "min_tokens": DEFAULT_MIN_TOKENS,
            "min_files": DEFAULT_MIN_FILES,
            "new_findings": "blocking",
            "removed_findings": "baseline_update_required",
            "semantic_similarity": "guidance",
        },
        "tracking_session": tracking_session,
        "baseline_date": baseline_date,
        "domains": {
            key: {
                "finding_count": len(summary.findings),
                "fingerprint_root_sha256": summary.fingerprint_root_sha256,
                "fingerprints": [
                    finding.fingerprint for finding in summary.findings
                ],
            }
            for key, summary in sorted(summaries.items())
        },
    }


def _validate_fingerprint(value: Any, context: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError(f"{context} must be a lowercase SHA-256 hex string")
    return value


def validate_baseline(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("baseline root must be an object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"baseline schema_version must be {SCHEMA_VERSION}"
        )
    if data.get("algorithm") != ALGORITHM_ID:
        raise ValueError(f"baseline algorithm must be {ALGORITHM_ID!r}")

    policy = data.get("policy")
    expected_policy = {
        "min_lines": DEFAULT_MIN_LINES,
        "min_tokens": DEFAULT_MIN_TOKENS,
        "min_files": DEFAULT_MIN_FILES,
    }
    if not isinstance(policy, dict):
        raise ValueError("baseline policy must be an object")
    for key, expected in expected_policy.items():
        if policy.get(key) != expected:
            raise ValueError(f"baseline policy.{key} must be {expected}")

    tracking_session = data.get("tracking_session")
    if not isinstance(tracking_session, str) or not tracking_session.strip():
        raise ValueError("baseline tracking_session must be non-empty")
    baseline_date = data.get("baseline_date")
    try:
        date.fromisoformat(str(baseline_date))
    except ValueError as exc:
        raise ValueError("baseline_date must be ISO YYYY-MM-DD") from exc

    domains = data.get("domains")
    if not isinstance(domains, dict):
        raise ValueError("baseline domains must be an object")
    if set(domains) != set(DOMAIN_CONFIGS):
        raise ValueError(
            "baseline domains must exactly match "
            f"{sorted(DOMAIN_CONFIGS)}"
        )

    for key, raw_domain in domains.items():
        if not isinstance(raw_domain, dict):
            raise ValueError(f"baseline domains.{key} must be an object")
        fingerprints = raw_domain.get("fingerprints")
        if not isinstance(fingerprints, list):
            raise ValueError(
                f"baseline domains.{key}.fingerprints must be a list"
            )
        validated = [
            _validate_fingerprint(value, f"domains.{key}.fingerprints")
            for value in fingerprints
        ]
        if validated != sorted(set(validated)):
            raise ValueError(
                f"baseline domains.{key}.fingerprints must be sorted and unique"
            )
        if raw_domain.get("finding_count") != len(validated):
            raise ValueError(
                f"baseline domains.{key}.finding_count does not match fingerprints"
            )
        declared_root = _validate_fingerprint(
            raw_domain.get("fingerprint_root_sha256"),
            f"domains.{key}.fingerprint_root_sha256",
        )
        computed_root = hashlib.sha256(
            "\n".join(validated).encode("ascii")
        ).hexdigest()
        if declared_root != computed_root:
            raise ValueError(
                f"baseline domains.{key}.fingerprint_root_sha256 "
                "does not match fingerprints"
            )
    return data


def load_baseline(path: Path = BASELINE_PATH) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Rule #23 baseline is missing: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Rule #23 baseline cannot be read: {exc}") from exc
    return validate_baseline(raw)


def load_mock_debt(path: Path = MOCK_DEBT_PATH) -> dict[str, Any]:
    try:
        return load_registry(path, include_archive=True)
    except (OSError, ValueError) as exc:
        raise ValueError(f"Rule #23 MOCK_DEBT cannot be read: {exc}") from exc


def compare_debt_bindings(
    baseline: Mapping[str, Any],
    debt_registry: Mapping[str, Any],
) -> list[str]:
    """Bind every aggregate legacy baseline to one explicit open debt row."""

    entries = debt_registry.get("entries")
    if not isinstance(entries, list):
        return ["MOCK_DEBT entries must be a list"]
    by_id = {
        entry.get("id"): entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }
    issues: list[str] = []
    for domain, debt_id in DEBT_IDS.items():
        entry = by_id.get(debt_id)
        if entry is None:
            issues.append(f"{domain}: missing MOCK_DEBT::{debt_id}")
            continue
        expected = baseline["domains"][domain]
        if str(entry.get("status", "")).lower() != "open":
            issues.append(f"{domain}: MOCK_DEBT::{debt_id} must remain open")
        if entry.get("pattern") != ALGORITHM_ID:
            issues.append(
                f"{domain}: MOCK_DEBT::{debt_id} pattern must be {ALGORITHM_ID}"
            )
        if entry.get("finding_count") != expected["finding_count"]:
            issues.append(
                f"{domain}: MOCK_DEBT::{debt_id} finding_count "
                f"{entry.get('finding_count')} != {expected['finding_count']}"
            )
        if (
            entry.get("fingerprint_root_sha256")
            != expected["fingerprint_root_sha256"]
        ):
            issues.append(
                f"{domain}: MOCK_DEBT::{debt_id} fingerprint root "
                "does not match baseline"
            )
        remove_by = entry.get("remove_by_session")
        if not isinstance(remove_by, str) or not remove_by.strip():
            issues.append(
                f"{domain}: MOCK_DEBT::{debt_id} needs remove_by_session"
            )
    return issues


def compare_with_baseline(
    baseline: Mapping[str, Any],
    summaries: Mapping[str, ScanSummary],
) -> tuple[list[str], dict[str, tuple[str, ...]]]:
    issues: list[str] = []
    added_by_domain: dict[str, tuple[str, ...]] = {}
    domains = baseline["domains"]

    for key in DOMAIN_CONFIGS:
        summary = summaries[key]
        if summary.errors:
            issues.extend(
                f"{key}: scanner error: {error}" for error in summary.errors
            )
            continue

        expected = domains[key]
        expected_fingerprints = set(expected["fingerprints"])
        current_by_fingerprint = {
            finding.fingerprint: finding for finding in summary.findings
        }
        current_fingerprints = set(current_by_fingerprint)
        added = tuple(sorted(current_fingerprints - expected_fingerprints))
        removed = tuple(sorted(expected_fingerprints - current_fingerprints))
        added_by_domain[key] = added

        if added:
            issues.append(
                f"{key}: {len(added)} new/expanded duplicate fingerprint(s)"
            )
        if removed:
            issues.append(
                f"{key}: {len(removed)} resolved/moved fingerprint(s) require "
                "a reviewed baseline + MOCK_DEBT update"
            )
        if expected["finding_count"] != len(summary.findings):
            issues.append(
                f"{key}: finding_count changed "
                f"{expected['finding_count']} -> {len(summary.findings)}"
            )
        if (
            expected["fingerprint_root_sha256"]
            != summary.fingerprint_root_sha256
        ):
            issues.append(
                f"{key}: fingerprint root changed "
                f"{expected['fingerprint_root_sha256'][:12]}… -> "
                f"{summary.fingerprint_root_sha256[:12]}…"
            )

    return issues, added_by_domain


def _write_baseline(
    path: Path,
    payload: Mapping[str, Any],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #23 blocking shared-helper reuse ratchet"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Blocking check (default)")
    mode.add_argument(
        "--print-baseline",
        action="store_true",
        help="Print the current candidate baseline without writing",
    )
    mode.add_argument(
        "--write-baseline",
        action="store_true",
        help="Write a reviewed baseline; requires --tracking-session",
    )
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument("--tracking-session")
    parser.add_argument("--baseline-date", default=date.today().isoformat())
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args(argv)

    summaries = scan_repository()
    if any(summary.errors for summary in summaries.values()):
        for summary in summaries.values():
            render_summary(summary, top=args.top)
        return 2

    if args.print_baseline or args.write_baseline:
        if not args.tracking_session:
            parser.error(
                "--print-baseline/--write-baseline requires --tracking-session"
            )
        try:
            date.fromisoformat(args.baseline_date)
        except ValueError:
            parser.error("--baseline-date must be ISO YYYY-MM-DD")
        payload = build_baseline_payload(
            summaries,
            tracking_session=args.tracking_session,
            baseline_date=args.baseline_date,
        )
        if args.print_baseline:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            _write_baseline(args.baseline, payload)
            print(f"Wrote Rule #23 baseline: {args.baseline}")
        return 0

    try:
        baseline = load_baseline(args.baseline)
        debt_registry = load_mock_debt()
    except ValueError as exc:
        print(f"Rule #23 baseline error: {exc}", file=sys.stderr)
        return 2

    issues, added_by_domain = compare_with_baseline(baseline, summaries)
    issues = compare_debt_bindings(baseline, debt_registry) + issues
    if not issues:
        counts = ", ".join(
            f"{key}={len(summary.findings)}"
            for key, summary in summaries.items()
        )
        print(f"OK: Rule #23 shared-helper ratchet matches baseline ({counts})")
        return 0

    print("Rule #23 shared-helper reuse gate FAILED:", file=sys.stderr)
    for issue in issues:
        print(f"  - {issue}", file=sys.stderr)
    for key, fingerprints in added_by_domain.items():
        if not fingerprints:
            continue
        current = {
            finding.fingerprint: finding
            for finding in summaries[key].findings
        }
        print(f"  New {key} findings:", file=sys.stderr)
        for fingerprint in fingerprints[: args.top]:
            print(
                f"    - {current[fingerprint].diagnostic()}",
                file=sys.stderr,
            )
    print(
        "Extract shared helpers. If findings were intentionally removed, "
        "review the diff, update MOCK_DEBT, then regenerate the baseline "
        "with an explicit tracking session.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
