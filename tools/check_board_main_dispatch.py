#!/usr/bin/env python3
"""J-PIPELINE.E2E.BADR3-MAIN-DISPATCH — board main dispatch gate.

Every board registered under ``embedded/boards/<id>/board.yaml`` must have
an explicit ``JIHAD_BOARD_<ID>`` branch in ``embedded/firmware/main.cpp``.
The fallback ``do_board_init() { return 0; }`` is host-safe, but it must not
silently swallow a real board target.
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
except ImportError:  # pragma: no cover
    print("check_board_main_dispatch.py requires PyYAML", file=sys.stderr)
    sys.exit(2)


ROOT = Path(__file__).resolve().parents[1]


def _macro(board_id: str) -> str:
    return "JIHAD_BOARD_" + board_id.replace("-", "_").upper()


def _namespace(board_id: str) -> str:
    return board_id.replace("-", "_")


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _load_boards(root: Path) -> list[dict[str, Any]]:
    boards: list[dict[str, Any]] = []
    for yaml_path in sorted((root / "embedded" / "boards").glob("*/board.yaml")):
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        board_id = data.get("board_id") or yaml_path.parent.name
        if not isinstance(board_id, str):
            continue
        boards.append(
            {
                "board_id": board_id,
                "status": data.get("status", "unknown"),
                "path": _rel(yaml_path, root),
            }
        )
    return boards


def run_checks(root: Path = ROOT) -> dict[str, Any]:
    root = root.resolve()
    main_path = root / "embedded" / "firmware" / "main.cpp"
    summary: dict[str, Any] = {
        "main": _rel(main_path, root),
        "boards": [],
        "issues": [],
    }

    if not main_path.exists():
        summary["issues"].append(f"main.cpp missing: {_rel(main_path, root)}")
        return summary

    main_text = main_path.read_text(encoding="utf-8")
    for board in _load_boards(root):
        board_id = board["board_id"]
        macro = _macro(board_id)
        namespace = _namespace(board_id)
        has_macro = macro in main_text
        call_re = re.compile(rf"boards::{re.escape(namespace)}::board_init\s*\(")
        has_call = call_re.search(main_text) is not None
        row = {
            **board,
            "macro": macro,
            "namespace": namespace,
            "has_macro": has_macro,
            "has_board_init_call": has_call,
        }
        summary["boards"].append(row)
        if not has_macro:
            summary["issues"].append(
                f"{board_id}: {macro} missing from embedded/firmware/main.cpp"
            )
        if not has_call:
            summary["issues"].append(
                f"{board_id}: boards::{namespace}::board_init dispatch missing"
            )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check firmware main.cpp has explicit dispatch for every board."
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode")
    mode.add_argument("--report", action="store_true", help="print summary")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    summary = run_checks(args.root)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.BADR3-MAIN-DISPATCH — Board Main Dispatch")
    print(f"  main:   {summary['main']}")
    print(f"  boards: {len(summary['boards'])}")
    for row in summary["boards"]:
        status = row.get("status", "unknown")
        ok = row["has_macro"] and row["has_board_init_call"]
        print(
            f"  - {row['board_id']} ({status}): "
            f"{'OK' if ok else 'MISSING'} [{row['macro']}]"
        )

    if summary["issues"]:
        print("Issues:")
        for issue in summary["issues"]:
            print(f"  - {issue}")
        return 0 if args.report else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
