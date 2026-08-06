#!/usr/bin/env python3
"""Compare a modern FRG result with the adopted reconstructed legacy reference."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCE = ROOT / "data/reference_baselines/frg_reconstructed_legacy_v1.json"


class ComparisonError(ValueError):
    """The candidate or reference does not satisfy the comparison contract."""


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ComparisonError(f"{field} must be numeric")
    converted = float(value)
    if not math.isfinite(converted):
        raise ComparisonError(f"{field} must be finite")
    return converted


def _vector3(value: Any, field: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ComparisonError(f"{field} must contain exactly three values")
    return tuple(_finite_number(item, f"{field}[{index}]") for index, item in enumerate(value))


def load_json(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ComparisonError(f"{path} must contain a JSON object")
    return loaded


def compare(candidate: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any]:
    identity = candidate.get("case_identity")
    if not isinstance(identity, dict):
        raise ComparisonError("candidate.case_identity is required")
    expected_identity = reference["case_identity"]
    for field in ("launch_index", "target_index"):
        if identity.get(field) != expected_identity[field]:
            raise ComparisonError(
                f"candidate {field}={identity.get(field)!r} does not match reference {expected_identity[field]!r}"
            )

    result = candidate.get("result")
    if not isinstance(result, dict):
        raise ComparisonError("candidate.result is required")
    expected = reference["reference_result"]
    limits = reference["modern_comparison_limits"]
    candidate_position = _vector3(result.get("terminal_position_m"), "candidate.result.terminal_position_m")
    expected_position = _vector3(expected["terminal_position_m"], "reference.terminal_position_m")
    axis_deltas = [abs(actual - wanted) for actual, wanted in zip(candidate_position, expected_position, strict=True)]
    candidate_error = _finite_number(result.get("terminal_error_3d_m"), "candidate.result.terminal_error_3d_m")
    candidate_time = _finite_number(result.get("simulated_impact_time_s"), "candidate.result.simulated_impact_time_s")
    error_delta = abs(candidate_error - float(expected["terminal_error_3d_m"]))
    time_delta = abs(candidate_time - float(expected["simulated_impact_time_s"]))
    checks = {
        "terminal_position_axes": all(
            delta <= float(limits["terminal_position_axis_absolute_m"])
            for delta in axis_deltas
        ),
        "terminal_error_3d": error_delta <= float(limits["terminal_error_3d_absolute_m"]),
        "simulated_impact_time": time_delta <= float(limits["simulated_impact_time_absolute_s"]),
    }
    return {
        "schema_version": 1,
        "reference_id": reference["reference_id"],
        "status": "pass" if all(checks.values()) else "fail",
        "checks": checks,
        "deltas": {
            "terminal_position_axis_m": axis_deltas,
            "terminal_error_3d_m": error_delta,
            "simulated_impact_time_s": time_delta,
        },
        "limits": limits,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    args = parser.parse_args(argv)
    try:
        report = compare(load_json(args.candidate), load_json(args.reference))
    except (OSError, json.JSONDecodeError, KeyError, ComparisonError) as exc:
        print(f"FRG replacement reference comparison: FAIL: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
