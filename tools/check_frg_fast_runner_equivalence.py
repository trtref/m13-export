#!/usr/bin/env python3
"""Seal the FRG fast native runner against the full generated-reference report."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = ROOT / "data/reference_baselines/frg_generated_reference_equivalence_v2.json"
DEFAULT_FAST = ROOT / "data/reference_baselines/frg_generated_reference_fast_v1.json"
DEFAULT_OUTPUT = ROOT / "data/reference_baselines/frg_fast_runner_equivalence_v1.json"
DEFAULT_MAX_ABS_DIFF = 1.0e-6
DEFAULT_MIN_SPEEDUP = 10.0


def _load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
    except FileNotFoundError as exc:
        raise SystemExit(f"missing required report: {path}") from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"report is not a JSON object: {path}")
    return payload


def _walk_diffs(
    baseline: Any,
    fast: Any,
    *,
    path: tuple[str, ...] = (),
    diffs: list[dict[str, Any]],
    missing: list[dict[str, Any]],
) -> None:
    if path and path[0] in {"execution", "fast_native_runner"}:
        return

    if isinstance(baseline, dict) and isinstance(fast, dict):
        for key in sorted(set(baseline) | set(fast)):
            if key in {"execution", "fast_native_runner"}:
                continue
            if key not in baseline or key not in fast:
                missing.append(
                    {
                        "path": ".".join(path + (str(key),)),
                        "in_baseline": key in baseline,
                        "in_fast": key in fast,
                    }
                )
                continue
            _walk_diffs(
                baseline[key],
                fast[key],
                path=path + (str(key),),
                diffs=diffs,
                missing=missing,
            )
        return

    if isinstance(baseline, list) and isinstance(fast, list):
        if len(baseline) != len(fast):
            missing.append(
                {
                    "path": ".".join(path + ("len",)),
                    "baseline": len(baseline),
                    "fast": len(fast),
                }
            )
            return
        for index, (base_item, fast_item) in enumerate(zip(baseline, fast)):
            _walk_diffs(
                base_item,
                fast_item,
                path=path + (str(index),),
                diffs=diffs,
                missing=missing,
            )
        return

    if (
        isinstance(baseline, (int, float))
        and isinstance(fast, (int, float))
        and not isinstance(baseline, bool)
        and not isinstance(fast, bool)
    ):
        abs_diff = abs(float(baseline) - float(fast))
        if abs_diff > 0.0:
            diffs.append(
                {
                    "path": ".".join(path),
                    "baseline": baseline,
                    "fast": fast,
                    "abs_diff": abs_diff,
                }
            )
        return

    if baseline != fast:
        diffs.append(
            {
                "path": ".".join(path),
                "baseline": baseline,
                "fast": fast,
                "abs_diff": math.inf,
            }
        )


def build_equivalence_report(
    baseline: dict[str, Any],
    fast: dict[str, Any],
    *,
    max_abs_diff: float,
    min_speedup: float,
) -> dict[str, Any]:
    diffs: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    _walk_diffs(baseline, fast, diffs=diffs, missing=missing)

    baseline_wall_s = float(baseline.get("execution", {}).get("wall_time_s", math.nan))
    fast_wall_s = float(fast.get("execution", {}).get("wall_time_s", math.nan))
    speedup = baseline_wall_s / fast_wall_s if fast_wall_s > 0.0 else math.nan

    finite_diffs = [d for d in diffs if math.isfinite(float(d["abs_diff"]))]
    non_numeric_diffs = [d for d in diffs if not math.isfinite(float(d["abs_diff"]))]
    max_diff = max((float(d["abs_diff"]) for d in finite_diffs), default=0.0)
    max_diff_record = max(finite_diffs, key=lambda d: float(d["abs_diff"]), default=None)

    fast_boundary = fast.get("fast_native_runner", {})
    checks = {
        "same_schema_excluding_execution_and_runner": not missing and not non_numeric_diffs,
        "numeric_equivalence": max_diff <= max_abs_diff,
        "speedup": speedup >= min_speedup,
        "fast_native_runner_boundary": fast_boundary.get("status") == "pass",
        "same_generation_status": baseline.get("generation_status") == fast.get("generation_status"),
        "same_gate_status": baseline.get("status") == fast.get("status"),
    }

    return {
        "schema_version": 1,
        "gate_id": "J-FRG-GENERATED-REFERENCE-FAST-RUNNER-EQUIVALENCE",
        "status": "pass" if all(checks.values()) else "fail",
        "checks": checks,
        "thresholds": {
            "max_abs_diff": max_abs_diff,
            "min_speedup": min_speedup,
        },
        "execution": {
            "baseline_wall_time_s": baseline_wall_s,
            "fast_wall_time_s": fast_wall_s,
            "speedup": speedup,
        },
        "equivalence": {
            "numeric_diff_count": len(finite_diffs),
            "non_numeric_diff_count": len(non_numeric_diffs),
            "missing_count": len(missing),
            "max_abs_diff": max_diff,
            "max_abs_diff_record": max_diff_record,
            "largest_diffs": sorted(
                finite_diffs,
                key=lambda d: float(d["abs_diff"]),
                reverse=True,
            )[:20],
            "non_numeric_diffs": non_numeric_diffs[:20],
            "missing": missing[:20],
        },
        "fast_native_runner": fast_boundary,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--fast", type=Path, default=DEFAULT_FAST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--max-abs-diff", type=float, default=DEFAULT_MAX_ABS_DIFF)
    parser.add_argument("--min-speedup", type=float, default=DEFAULT_MIN_SPEEDUP)
    args = parser.parse_args()

    report = build_equivalence_report(
        _load_json(args.baseline),
        _load_json(args.fast),
        max_abs_diff=args.max_abs_diff,
        min_speedup=args.min_speedup,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
