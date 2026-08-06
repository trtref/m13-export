#!/usr/bin/env python3
"""J-PIPELINE.E2E.12.1 — scheduler-rate source-of-truth gate.

`FlightTasksConfig` is the canonical runtime source for the board task
rates. This gate checks that:

1. `docs/system/SCHEDULER_RATES.yaml` names the canonical header.
2. The header carries the `@canonical_source scheduler_rates` marker.
3. The YAML defaults match the `FlightTasksConfig` default initialisers.
4. The five signed ParameterStore rows exist in MDB with integer Hz types,
   matching defaults, and valid envelopes.
5. Production mirrors in the configured scan paths do not drift from those
   defaults for the canonical rate fields.

J-PIPELINE.E2E.13.2 added a real guidance_step task, so
`guidance_rate_hz` is now a canonical flight-loop rate rather than a deferred
tuning-only orphan.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - environment failure
    print("check_scheduler_rates_truth.py requires PyYAML", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "system" / "SCHEDULER_RATES.yaml"
MDB = ROOT / "docs" / "system" / "MDB.yaml"

_CPP_DEFAULT_RE = re.compile(
    r"\b(?:std::)?uint32_t\s+(?P<field>[A-Za-z_][A-Za-z0-9_]*_rate_hz)"
    r"\s*=\s*(?P<value>[0-9]+)\b"
)
_ASSIGNMENT_RE = re.compile(
    r"\b(?P<field>[A-Za-z_][A-Za-z0-9_]*_rate_hz)\s*=\s*"
    r"(?P<value>[0-9]+(?:\.[0-9]+)?)\b"
)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _parse_cpp_defaults(header: Path) -> dict[str, int]:
    text = header.read_text(encoding="utf-8")
    return {
        match.group("field"): int(match.group("value"))
        for match in _CPP_DEFAULT_RE.finditer(text)
    }


def _registry_rates(registry: dict[str, Any]) -> dict[str, int]:
    rates = registry.get("rates", []) or []
    out: dict[str, int] = {}
    for entry in rates:
        rid = entry.get("id")
        if not isinstance(rid, str):
            continue
        out[rid] = int(entry.get("default_hz"))
    return out


def _scan_literal_drift(paths: list[str], expected: dict[str, int]) -> list[str]:
    issues: list[str] = []
    for raw in paths:
        path = ROOT / raw
        if not path.exists():
            issues.append(f"[literal-scan] configured path missing: {raw}")
            continue
        if path.is_dir():
            files = [p for p in path.rglob("*") if p.suffix in {".cpp", ".hpp", ".h"}]
        else:
            files = [path]
        for file_path in sorted(files):
            try:
                text = file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                for match in _ASSIGNMENT_RE.finditer(line):
                    field = match.group("field")
                    if field not in expected:
                        continue
                    value = float(match.group("value"))
                    if value != float(expected[field]):
                        issues.append(
                            f"[literal-scan] {_rel(file_path)}:{lineno} "
                            f"{field}={match.group('value')} drifts from "
                            f"FlightTasksConfig default {expected[field]}"
                        )
    return issues


def _check_mdb_contract(
    mdb_path: Path,
    registry: dict[str, Any],
    expected: dict[str, int],
) -> tuple[list[str], int]:
    issues: list[str] = []
    try:
        mdb = _load_yaml(mdb_path)
    except FileNotFoundError:
        return [f"MDB missing: {_rel(mdb_path)}"], 0
    parameters = mdb.get("parameters")
    if not isinstance(parameters, dict):
        return ["MDB parameters must be a mapping"], 0

    rate_entries = {
        entry.get("id"): entry
        for entry in (registry.get("rates", []) or [])
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }
    checked = 0
    for field, expected_hz in sorted(expected.items()):
        parameter_id = f"scheduler.{field}"
        spec = parameters.get(parameter_id)
        if not isinstance(spec, dict):
            issues.append(
                f"[{parameter_id}] scheduler registry rate missing from MDB ParameterStore"
            )
            continue
        checked += 1
        for key, expected_value in (
            ("type", "uint32"),
            ("unit", "Hz"),
            ("category", "tuning"),
            ("dal", "B"),
        ):
            if spec.get(key) != expected_value:
                issues.append(
                    f"[{parameter_id}] MDB {key}={spec.get(key)!r}; "
                    f"expected {expected_value!r}"
                )
        if spec.get("default") != expected_hz:
            issues.append(
                f"[{parameter_id}] MDB default {spec.get('default')!r} != "
                f"scheduler registry default {expected_hz} Hz"
            )
        bounds = spec.get("range")
        if (
            not isinstance(bounds, list)
            or len(bounds) != 2
            or not all(isinstance(value, (int, float)) for value in bounds)
        ):
            issues.append(f"[{parameter_id}] MDB range must be [min, max]")
        else:
            if bounds[0] > expected_hz or bounds[1] < expected_hz:
                issues.append(
                    f"[{parameter_id}] MDB range {bounds!r} excludes default "
                    f"{expected_hz} Hz"
                )
            entry = rate_entries.get(field) or {}
            if entry.get("tunability") == "fixed" and bounds != [
                expected_hz,
                expected_hz,
            ]:
                issues.append(
                    f"[{parameter_id}] fixed rate must use MDB range "
                    f"[{expected_hz}, {expected_hz}], got {bounds!r}"
                )

    expected_ids = {f"scheduler.{field}" for field in expected}
    scheduler_ids = {
        parameter_id
        for parameter_id in parameters
        if isinstance(parameter_id, str)
        and parameter_id.startswith("scheduler.")
        and parameter_id.endswith("_rate_hz")
    }
    for parameter_id in sorted(scheduler_ids - expected_ids):
        issues.append(
            f"[{parameter_id}] MDB scheduler rate missing from scheduler registry"
        )
    return issues, checked


def run_checks(
    registry_path: Path = REGISTRY,
    mdb_path: Path = MDB,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "registry": _rel(registry_path),
        "mdb": _rel(mdb_path),
        "canonical_header": None,
        "issues": [],
        "rates_checked": 0,
        "mdb_parameters_checked": 0,
        "deferred_rates": [],
    }
    try:
        registry = _load_yaml(registry_path)
    except FileNotFoundError:
        summary["issues"].append(f"registry missing: {_rel(registry_path)}")
        return summary

    canonical = registry.get("canonical_source") or {}
    header_rel = canonical.get("path")
    marker = canonical.get("marker", "@canonical_source scheduler_rates")
    if not isinstance(header_rel, str):
        summary["issues"].append("canonical_source.path missing or not a string")
        return summary
    header = ROOT / header_rel
    summary["canonical_header"] = header_rel
    if not header.exists():
        summary["issues"].append(f"canonical header missing: {header_rel}")
        return summary

    header_text = header.read_text(encoding="utf-8")
    if marker not in header_text:
        summary["issues"].append(
            f"canonical marker {marker!r} missing from {header_rel}"
        )

    expected = _registry_rates(registry)
    cpp_defaults = _parse_cpp_defaults(header)
    for field, expected_hz in sorted(expected.items()):
        if field not in cpp_defaults:
            summary["issues"].append(
                f"[{field}] listed in registry but missing from FlightTasksConfig"
            )
            continue
        actual_hz = cpp_defaults[field]
        if actual_hz != expected_hz:
            summary["issues"].append(
                f"[{field}] registry default {expected_hz} Hz != "
                f"FlightTasksConfig default {actual_hz} Hz"
            )
        summary["rates_checked"] += 1

    for field in sorted(set(cpp_defaults) - set(expected)):
        summary["issues"].append(
            f"[{field}] FlightTasksConfig field missing from scheduler registry"
        )

    mdb_issues, mdb_checked = _check_mdb_contract(
        mdb_path, registry, expected
    )
    summary["issues"].extend(mdb_issues)
    summary["mdb_parameters_checked"] = mdb_checked

    literal_scan = registry.get("literal_scan") or {}
    paths = literal_scan.get("production_paths", []) or []
    if not isinstance(paths, list):
        summary["issues"].append("literal_scan.production_paths must be a list")
    else:
        summary["issues"].extend(_scan_literal_drift(paths, expected))

    summary["deferred_rates"] = [
        entry.get("id")
        for entry in (registry.get("deferred_rates", []) or [])
        if isinstance(entry, dict)
    ]
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check scheduler-rate canonical source-of-truth drift."
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=REGISTRY,
        help="Path to SCHEDULER_RATES.yaml (default: docs/system).",
    )
    parser.add_argument(
        "--mdb",
        type=Path,
        default=MDB,
        help="Path to MDB.yaml (default: docs/system).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode (default)")
    mode.add_argument("--report", action="store_true", help="advisory mode")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    summary = run_checks(args.registry, args.mdb)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.12.1 — Scheduler Rate Truth")
    print(f"  registry: {summary['registry']}")
    print(f"  header:   {summary['canonical_header']}")
    print(f"  rates:    {summary['rates_checked']} checked")
    print(f"  MDB rows: {summary['mdb_parameters_checked']} checked")
    if summary["deferred_rates"]:
        print(f"  deferred: {', '.join(summary['deferred_rates'])}")
    if summary["issues"]:
        print(f"  FAIL: {len(summary['issues'])} issue(s)")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    else:
        print("  OK: scheduler registry matches FlightTasksConfig.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
