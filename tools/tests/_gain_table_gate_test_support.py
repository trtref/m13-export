"""Shared fixtures for the four gain-table Rule #59 suites."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools._gain_table_loader import RocketGainTable


def make_rocket(
    root: Path,
    sidecar: dict[str, Any] | str,
    *,
    binary: bytes | None = None,
    source_text: str = "source",
) -> RocketGainTable:
    rocket_dir = root / "demo"
    rocket_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = rocket_dir / "rocket_properties.yaml"
    yaml_path.write_text("meta:\n  family: tactical\n", encoding="utf-8")
    source_path = rocket_dir / "source.txt"
    source_path.write_text(source_text, encoding="utf-8")
    sidecar_path = rocket_dir / "gain_table.json"
    if isinstance(sidecar, str):
        sidecar_path.write_text(sidecar, encoding="utf-8")
    else:
        sidecar_path.write_text(
            json.dumps(sidecar, sort_keys=True),
            encoding="utf-8",
        )
    binary_path = rocket_dir / "gain_table.bin"
    if binary is not None:
        binary_path.write_bytes(binary)
    return RocketGainTable(
        rocket_id="demo",
        rocket_dir=rocket_dir,
        yaml_path=yaml_path,
        sidecar_path=sidecar_path,
        binary_path=binary_path,
    )


def lqr_sidecar(*, gain0: float = 0.0, gain1: float = 0.1) -> dict[str, Any]:
    return {
        "controller_kind": "lqr",
        "mach_axis": [0.0, 1.0],
        "altitude_axis_m": [0.0],
        "mach_count": 2,
        "altitude_count": 1,
        "anchor_count": 2,
        "anchors": [
            {"i_mach": 0, "i_alt": 0, "K": [[gain0]]},
            {"i_mach": 1, "i_alt": 0, "K": [[gain1]]},
        ],
    }
