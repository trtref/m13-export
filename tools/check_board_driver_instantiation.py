#!/usr/bin/env python3
"""J-PIPELINE.E2E.DRIVER-COVERAGE-AUDIT — board driver coverage gate.

The gate compares three sources of truth:

* ``embedded/boards/<board>/default.bsp`` — declared non-absent driver slots.
* ``docs/system/BOARD_PAYLOAD_INVENTORY.yaml::board_driver_coverage`` —
  audited instantiation status for each slot.
* ``embedded/boards/<board>/board.yaml::driver_coverage_percent`` —
  operator-facing manifest summary.

Default ``--check`` mode blocks drift and silent under-threshold production
claims. A production board below the 80% target may pass only when the gap is
explicitly tracked in ``MOCK_DEBT.yaml``; ``--strict-production-threshold``
turns that tracked warning into a blocker for release gates.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    print("check_board_driver_instantiation.py requires PyYAML", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = ROOT / "docs" / "system" / "BOARD_PAYLOAD_INVENTORY.yaml"
MOCK_DEBT_PATH = ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
ALLOWED_COVERAGE = {"wired", "partial", "pending", "blocked"}


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _load_yaml(path: Path, label: str) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"{label} missing: {path}")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{label} is not valid YAML: {path}: {exc}") from exc


def _load_board_manifests(root: Path) -> dict[str, dict[str, Any]]:
    boards: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "embedded" / "boards").glob("*/board.yaml")):
        data = _load_yaml(path, f"board manifest {_rel(path, root)}")
        if not isinstance(data, dict):
            continue
        board_id = data.get("board_id") or path.parent.name
        if isinstance(board_id, str):
            boards[board_id] = {"path": path, "manifest": data}
    return boards


def _load_bsp_drivers(root: Path, board_id: str) -> dict[str, str]:
    path = root / "embedded" / "boards" / board_id / "default.bsp"
    data = _load_yaml(path, f"default BSP {_rel(path, root)}")
    drivers = data.get("drivers") if isinstance(data, dict) else None
    if not isinstance(drivers, dict):
        raise ValueError(f"{_rel(path, root)}: missing mapping field 'drivers'")
    live: dict[str, str] = {}
    for slot, token in drivers.items():
        if not isinstance(slot, str) or not isinstance(token, str):
            raise ValueError(f"{_rel(path, root)}: drivers entries must be strings")
        if token.strip() != "absent":
            live[slot] = token.strip()
    return live


def _load_mock_debt(path: Path) -> dict[str, dict[str, Any]]:
    data = load_mock_debt(path, include_archive=True)
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"{path}: entries must be a list")
    out: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            out[entry["id"]] = entry
    return out


def _percent(wired: int, total: int) -> float:
    return round((wired / total * 100.0) if total else 0.0, 2)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def run_checks(
    root: Path = ROOT,
    inventory_path: Path = INVENTORY_PATH,
    mock_debt_path: Path = MOCK_DEBT_PATH,
    *,
    strict_production_threshold: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    issues: list[str] = []
    warnings: list[str] = []
    boards_out: dict[str, Any] = {}

    try:
        inventory = _load_yaml(inventory_path, "BOARD_PAYLOAD_INVENTORY")
        mock_debt = _load_mock_debt(mock_debt_path)
        manifests = _load_board_manifests(root)
    except (FileNotFoundError, ValueError) as exc:
        return {
            "ok": False,
            "issues": [str(exc)],
            "warnings": [],
            "boards": {},
            "total_slots": 0,
            "wired_slots": 0,
        }

    section = inventory.get("board_driver_coverage") if isinstance(inventory, dict) else None
    if not isinstance(section, dict):
        return {
            "ok": False,
            "issues": [
                "docs/system/BOARD_PAYLOAD_INVENTORY.yaml lacks "
                "board_driver_coverage mapping"
            ],
            "warnings": [],
            "boards": {},
            "total_slots": 0,
            "wired_slots": 0,
        }

    threshold = _as_float(section.get("threshold_percent"))
    if threshold is None:
        issues.append("board_driver_coverage.threshold_percent must be a number")
        threshold = 80.0

    registry_boards = section.get("boards")
    if not isinstance(registry_boards, dict):
        issues.append("board_driver_coverage.boards must be a mapping")
        registry_boards = {}

    total_slots = 0
    wired_slots = 0

    for board_id in sorted(manifests):
        manifest_info = manifests[board_id]
        manifest = manifest_info["manifest"]
        manifest_path = manifest_info["path"]
        try:
            bsp_slots = _load_bsp_drivers(root, board_id)
        except (FileNotFoundError, ValueError) as exc:
            issues.append(str(exc))
            continue

        board_row = registry_boards.get(board_id)
        if not isinstance(board_row, dict):
            issues.append(f"{board_id}: missing board_driver_coverage.boards entry")
            continue

        slots = board_row.get("slots")
        if not isinstance(slots, dict):
            issues.append(f"{board_id}: board_driver_coverage.slots must be a mapping")
            slots = {}

        bsp_slot_names = set(bsp_slots)
        registry_slot_names = {slot for slot in slots if isinstance(slot, str)}
        missing = sorted(bsp_slot_names - registry_slot_names)
        extra = sorted(registry_slot_names - bsp_slot_names)
        if missing:
            issues.append(f"{board_id}: coverage registry missing BSP slots {missing}")
        if extra:
            issues.append(f"{board_id}: coverage registry has non-live BSP slots {extra}")

        board_total = len(bsp_slots)
        board_wired = 0
        for slot in sorted(bsp_slots):
            token = bsp_slots[slot]
            row = slots.get(slot)
            if not isinstance(row, dict):
                continue
            declared = row.get("declared_driver")
            coverage = row.get("coverage")
            if declared != token:
                issues.append(
                    f"{board_id}.{slot}: declared_driver {declared!r} "
                    f"does not match default.bsp token {token!r}"
                )
            if coverage not in ALLOWED_COVERAGE:
                issues.append(
                    f"{board_id}.{slot}: coverage must be one of "
                    f"{sorted(ALLOWED_COVERAGE)}, got {coverage!r}"
                )
                continue
            if coverage == "wired":
                board_wired += 1
                if not row.get("evidence"):
                    issues.append(f"{board_id}.{slot}: wired coverage needs evidence")
            else:
                debt_id = row.get("mock_debt_id") or board_row.get("mock_debt_id")
                if not isinstance(debt_id, str) or debt_id not in mock_debt:
                    issues.append(
                        f"{board_id}.{slot}: non-wired coverage requires a "
                        f"mock_debt_id resolving to MOCK_DEBT.yaml"
                    )

        board_pct = _percent(board_wired, board_total)
        total_slots += board_total
        wired_slots += board_wired

        declared_total = board_row.get("declared_slots")
        declared_wired = board_row.get("wired_slots")
        declared_pct = _as_float(board_row.get("coverage_percent"))
        if declared_total != board_total:
            issues.append(
                f"{board_id}: declared_slots {declared_total!r} != live BSP {board_total}"
            )
        if declared_wired != board_wired:
            issues.append(
                f"{board_id}: wired_slots {declared_wired!r} != registry count {board_wired}"
            )
        if declared_pct is None or abs(declared_pct - board_pct) > 0.01:
            issues.append(
                f"{board_id}: coverage_percent {declared_pct!r} != computed {board_pct:.2f}"
            )

        manifest_pct = _as_float(manifest.get("driver_coverage_percent"))
        if manifest_pct is None or abs(manifest_pct - board_pct) > 0.01:
            issues.append(
                f"{_rel(manifest_path, root)}: driver_coverage_percent "
                f"{manifest_pct!r} != computed {board_pct:.2f}"
            )

        board_status = manifest.get("status", "unknown")
        below_threshold = board_pct < threshold
        if board_status == "production" and below_threshold:
            debt_id = board_row.get("mock_debt_id")
            debt = mock_debt.get(debt_id) if isinstance(debt_id, str) else None
            tracked = isinstance(debt, dict) and debt.get("status") == "open"
            message = (
                f"{board_id}: status=production but driver coverage is "
                f"{board_pct:.2f}% < {threshold:.2f}%"
            )
            if strict_production_threshold or not tracked:
                suffix = "" if strict_production_threshold else " and no open MOCK_DEBT tracker"
                issues.append(message + suffix)
            else:
                warnings.append(message + f" (tracked: MOCK_DEBT::{debt_id})")

        boards_out[board_id] = {
            "status": board_status,
            "declared_slots": board_total,
            "wired_slots": board_wired,
            "coverage_percent": board_pct,
            "threshold_percent": threshold,
            "threshold_met": not below_threshold,
            "mock_debt_id": board_row.get("mock_debt_id"),
        }

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "boards": boards_out,
        "total_slots": total_slots,
        "wired_slots": wired_slots,
        "coverage_percent": _percent(wired_slots, total_slots),
        "strict_production_threshold": strict_production_threshold,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check board default.bsp driver coverage registry and manifests."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode")
    mode.add_argument("--report", action="store_true", help="print summary, never fail")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--inventory", type=Path, default=INVENTORY_PATH)
    parser.add_argument("--mock-debt", type=Path, default=MOCK_DEBT_PATH)
    parser.add_argument(
        "--strict-production-threshold",
        action="store_true",
        help="fail production boards below threshold even when MOCK_DEBT-tracked",
    )
    args = parser.parse_args(argv)

    summary = run_checks(
        args.root,
        args.inventory,
        args.mock_debt,
        strict_production_threshold=args.strict_production_threshold,
    )

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.DRIVER-COVERAGE-AUDIT — Board Driver Coverage")
    print(f"  slots:  {summary['wired_slots']}/{summary['total_slots']} wired")
    print(f"  global: {summary.get('coverage_percent', 0.0):.2f}%")
    for board_id, row in summary["boards"].items():
        print(
            f"  - {board_id} ({row['status']}): "
            f"{row['wired_slots']}/{row['declared_slots']} wired "
            f"({row['coverage_percent']:.2f}%)"
        )

    if summary["warnings"]:
        print("Warnings:")
        for warning in summary["warnings"]:
            print(f"  - {warning}")

    if summary["issues"]:
        print("Issues:", file=sys.stderr)
        for issue in summary["issues"]:
            print(f"  - {issue}", file=sys.stderr)
        return 0 if args.report else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
