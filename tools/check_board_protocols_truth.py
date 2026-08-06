#!/usr/bin/env python3
"""J-PIPELINE.E2E.15 -- board wiring protocol truth gate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import extract_board_protocols as extractor

ROOT = Path(__file__).resolve().parent.parent
GENERATED_PATH = ROOT / "data" / "components" / "board_protocols.generated.json"
WORKSPACE_PATH = (
    ROOT / "web" / "src" / "views" / "stage6" / "HardwareConfiguratorView.vue"
)

FORBIDDEN_WIRING_SNIPPETS = {
    "0x110",
    "0x120",
    "0x121",
    "0x122",
    "0x123",
    "0x130",
    "canRow(",
}

def _rel(path: Path, root: Path = ROOT) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _component_slot(board: dict[str, Any], component_id: str) -> dict[str, Any] | None:
    slots = board.get("slots")
    if not isinstance(slots, dict):
        return None
    for raw in slots.values():
        if not isinstance(raw, dict):
            continue
        ids = raw.get("component_ids")
        if isinstance(ids, list) and component_id in ids:
            return raw
    return None


def _check_generated(root: Path, summary: dict[str, Any]) -> dict[str, Any] | None:
    path = root / "data" / "components" / "board_protocols.generated.json"
    if not path.exists():
        summary["issues"].append(f"generated protocol catalog missing: {_rel(path, root)}")
        return None

    try:
        actual_text = path.read_text(encoding="utf-8")
        actual = json.loads(actual_text)
    except json.JSONDecodeError as exc:
        summary["issues"].append(f"generated protocol catalog is invalid JSON: {exc}")
        return None

    try:
        expected_text = extractor.render_catalog(extractor.build_catalog(root))
    except extractor.ProtocolBuildError as exc:
        summary["issues"].append(f"extractor failed: {exc}")
        return actual

    if actual_text != expected_text:
        summary["issues"].append(
            "data/components/board_protocols.generated.json is stale; run "
            "python3 tools/extract_board_protocols.py --write"
        )

    boards = actual.get("boards")
    if not isinstance(boards, dict):
        summary["issues"].append("protocol catalog 'boards' must be an object")
        return actual
    summary["board_count"] = len(boards)

    for board_id in sorted(boards):
        board = boards.get(board_id)
        if not isinstance(board, dict):
            summary["issues"].append(f"board protocol entry {board_id} is not an object")
            continue
        slots = board.get("slots")
        if not isinstance(slots, dict) or not slots:
            summary["issues"].append(f"board {board_id} has no protocol slots")
            continue
        for slot_name, raw in slots.items():
            if not isinstance(raw, dict):
                summary["issues"].append(f"board {board_id} slot {slot_name} is not an object")
                continue
            for field in ("protocol", "bus_name", "pin_alias", "driver_token", "source"):
                if not isinstance(raw.get(field), str) or not raw.get(field):
                    summary["issues"].append(
                        f"board {board_id} slot {slot_name} missing {field}"
                    )
            if not isinstance(raw.get("component_ids"), list):
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} component_ids must be a list"
                )
            bandwidth_hz = raw.get("bandwidth_hz")
            if bandwidth_hz is not None and (
                isinstance(bandwidth_hz, bool)
                or not isinstance(bandwidth_hz, (int, float))
                or float(bandwidth_hz) <= 0.0
            ):
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} bandwidth_hz must be positive or null"
                )
            capacity = raw.get("capacity")
            if capacity is not None and (
                isinstance(capacity, bool)
                or not isinstance(capacity, int)
                or capacity <= 0
            ):
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} capacity must be a positive integer or null"
                )
            if raw.get("data_ready_mode") not in {
                "dedicated",
                "polled",
                "not_applicable",
                "unknown",
            }:
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} has invalid data_ready_mode"
                )
            if not isinstance(raw.get("data_ready_pin_aliases"), list) or not all(
                isinstance(alias, str) and alias
                for alias in raw.get("data_ready_pin_aliases", [])
            ):
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} data_ready_pin_aliases must be strings"
                )
            if (
                raw.get("data_ready_mode") == "dedicated"
                and not raw.get("data_ready_pin_aliases")
            ):
                summary["issues"].append(
                    f"board {board_id} slot {slot_name} dedicated DRDY lacks a pin alias"
                )

    pixhawk = boards.get("pixhawk-6x")
    if not isinstance(pixhawk, dict):
        summary["issues"].append("pixhawk-6x missing from protocol catalog")
        return actual
    bmi088 = _component_slot(pixhawk, "imu-bmi088")
    if bmi088 is None:
        summary["issues"].append("pixhawk-6x has no protocol slot for imu-bmi088")
        return actual
    if bmi088.get("protocol") != "SPI" or bmi088.get("bus_name") != "SPI3":
        summary["issues"].append(
            "pixhawk-6x imu-bmi088 must map to SPI3, not a fabricated CAN id"
        )

    return actual


def _check_workspace(root: Path, summary: dict[str, Any]) -> None:
    path = root / "web" / "src" / "views" / "stage6" / "HardwareConfiguratorView.vue"
    if not path.exists():
        summary["issues"].append(f"canonical hardware workspace missing: {_rel(path, root)}")
        return
    src = path.read_text(encoding="utf-8")
    for snippet in FORBIDDEN_WIRING_SNIPPETS:
        if snippet in src:
            summary["issues"].append(
                f"hardware workspace contains fabricated wiring snippet {snippet!r}"
            )
    for required in (
        "HardwareTopologyCanvas",
        "currentProbePlan",
        "probe_channel_ids",
        "captureEvidence",
        '"comms"',
    ):
        if required not in src:
            summary["issues"].append(
                f"hardware workspace missing topology/evidence contract {required!r}"
            )


def run_checks(root: Path = ROOT) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "catalog": _rel(root / "data" / "components" / "board_protocols.generated.json", root),
        "issues": [],
        "board_count": 0,
    }
    _check_generated(root, summary)
    _check_workspace(root, summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode (default)")
    mode.add_argument("--report", action="store_true", help="advisory mode")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    summary = run_checks(ROOT)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.15 -- Board Protocol Truth")
    print(f"  catalog: {_rel(GENERATED_PATH)}")
    print(f"  boards:  {summary['board_count']}")
    if summary["issues"]:
        print(f"  FAIL: {len(summary['issues'])} issue(s)")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    else:
        print("  OK: board protocol map and canonical topology/evidence UI are truthful.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
