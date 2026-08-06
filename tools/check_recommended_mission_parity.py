#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_recommended_mission_parity.py — recommended_mission catalog gate (J-MIS.2.5).

The J-MIS campaign (historical context: ``PENDING_PLAN.md::J-MIS`` umbrella
row + ``docs/system/MISSION_STATUS_MAP.md`` per-rocket status) stores the
*proven* rocket-proportionate mission for each rocket as a
``recommended_mission:`` block inside its canonical
``web/public/data/rocket_models/<id>/rocket_properties.yaml`` (mirrored into the
``.json`` sidecar — same derive-cache pattern as the Rule #18 ``stability:``
block and the GNC campaign's ``recommended_gnc:`` block, AGENTS.md §6.2).

This gate is the direct sibling of ``check_recommended_gnc_parity.py``. It
validates every rocket that HAS such a block (skip-when-absent — a rocket with
no block is a PASS, the block lands incrementally in J-MIS.2.4):

  (a) ``status`` is one of {pass, partial, fail} (the campaign's honest 3-state
      grade, Rule #38);
  (b) ``regime`` is a non-empty string;
  (c) ``target.{range_m, cross_m, altitude_m}`` are finite numbers, with
      ``range_m >= 0`` (a horizontal range is never negative — Rule #32);
  (d) ``launch.mode`` is one of {ground, air, ship} and ``launch.attitude_deg``
      is a finite number in [-90, 90] (a launch elevation is bounded — Rule #32);
  (e) ``acceptance.metric`` is one of {intercept, cep}, ``success_radius_m`` is a
      positive number, and ``within_envelope`` is a bool;
  (f) the YAML block equals the ``.json`` sidecar block (Rule #14 cross-format
      parity — the JSON is generated, never hand-edited).

The valid value sets are literal frozensets (the mission schema carries no
runtime backend ids), so — unlike the GNC parity gate — this gate imports
nothing heavy: it reads the catalog by file path and never touches the FastAPI
app or the pybind extension. It runs as a bare ``python3 tools/...`` with no
PYTHONPATH and no compiled build.

Exit status (Rule #13 fail-loud):
  * default / ``--check`` : exit 1 on any violation (CI / blocking mode).
  * ``--report``         : print every violation but always exit 0 (advisory).

Usage::

    python3 tools/check_recommended_mission_parity.py            # blocking
    python3 tools/check_recommended_mission_parity.py --check    # blocking (explicit)
    python3 tools/check_recommended_mission_parity.py --report   # advisory
    python3 tools/check_recommended_mission_parity.py --base /tmp/sandbox   # tests

@req SR-DSN-MIS-CAMPAIGN-001 — recommended_mission catalog ↔ schema ↔ JSON parity
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

_PREFIX = "[check_recommended_mission_parity.py]"

# status enum — the campaign's honest 3-state grade (Rule #38).
STATUS_ENUM: frozenset[str] = frozenset({"pass", "partial", "fail"})

# launch.mode enum — how the vehicle leaves the rail (mirrors LaunchModeSpec).
LAUNCH_MODE_ENUM: frozenset[str] = frozenset({"ground", "air", "ship"})

# acceptance.metric enum — how a saved mission is graded: a homing intercept
# (miss ≤ success radius) or a ballistic CEP about the aim point.
ACCEPTANCE_METRIC_ENUM: frozenset[str] = frozenset({"intercept", "cep"})

# The complete air-release state consumed by SimulationScenarioLaunchModeSpec. These
# fields are required whenever launch.mode == "air" so a catalog block cannot
# be green while Page 2.2 receives blanks/defaults from another source.
AIR_LAUNCH_FIELD_BOUNDS: dict[str, tuple[float, float]] = {
    "carrier_altitude_m": (0.0, 50_000.0),
    "carrier_speed_mps": (0.0, 1_500.0),
    "carrier_heading_deg": (-360.0, 720.0),
    "carrier_pitch_deg": (-90.0, 90.0),
    "carrier_bank_deg": (-90.0, 90.0),
    "release_pitch_offset_deg": (-45.0, 45.0),
    "release_heading_offset_deg": (-45.0, 45.0),
    "release_separation_mps": (0.0, 20.0),
    "drop_delay_s": (0.0, 10.0),
}


# ---------------------------------------------------------------------------
# Repo / rocket discovery
# ---------------------------------------------------------------------------
def repo_root() -> Path:
    """Repository root — the parent of the ``tools/`` directory."""
    return Path(__file__).resolve().parents[1]


def rocket_models_dir(base: Path) -> Path:
    return base / "web" / "public" / "data" / "rocket_models"


def iter_rocket_yamls(base: Path) -> Iterator[tuple[str, Path]]:
    """Yield ``(rocket_id, rocket_properties.yaml path)`` for every rocket.

    Sorted for deterministic output (Rule #20). Yields nothing if the SSOT
    tree is absent (e.g. a ``--base`` sandbox with no rockets).
    """
    root = rocket_models_dir(base)
    if not root.is_dir():
        return
    for yaml_path in sorted(root.glob("*/rocket_properties.yaml")):
        yield yaml_path.parent.name, yaml_path


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def _is_number(value: Any) -> bool:
    """True for a real int/float (bool excluded — ``True`` is not a quantity)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    """True for a finite int/float (no NaN/Inf — Rule #12 / #32)."""
    return _is_number(value) and math.isfinite(value)


# ---------------------------------------------------------------------------
# (a)-(e) schema validation of one block
# ---------------------------------------------------------------------------
def validate_block(rocket_id: str, block: Any) -> list[str]:
    """Validate one ``recommended_mission`` block against (a)-(e).

    Returns a list of human-readable violation strings (empty == OK).
    """
    if not isinstance(block, dict):
        return [
            f"{rocket_id}: recommended_mission must be a mapping, got {type(block).__name__}"
        ]

    errors: list[str] = []

    # (a) status enum
    status = block.get("status")
    if status not in STATUS_ENUM:
        errors.append(f"{rocket_id}: status={status!r} not in {sorted(STATUS_ENUM)}")

    # (b) regime is a non-empty string
    regime = block.get("regime")
    if not (isinstance(regime, str) and regime.strip()):
        errors.append(f"{rocket_id}: regime must be a non-empty string, got {regime!r}")

    # (c) target geometry — finite numbers, range_m >= 0
    target = block.get("target")
    if not isinstance(target, dict):
        errors.append(f"{rocket_id}: target block missing or not a mapping")
    else:
        for field in ("range_m", "cross_m", "altitude_m"):
            value = target.get(field)
            if not _is_finite_number(value):
                errors.append(
                    f"{rocket_id}: target.{field} must be a finite number, got {value!r}"
                )
        range_m = target.get("range_m")
        if _is_finite_number(range_m) and range_m < 0:
            errors.append(
                f"{rocket_id}: target.range_m must be >= 0, got {range_m!r}"
            )

    # (d) launch geometry — mode enum + attitude bounded to [-90, 90]
    launch = block.get("launch")
    if not isinstance(launch, dict):
        errors.append(f"{rocket_id}: launch block missing or not a mapping")
    else:
        mode = launch.get("mode")
        if mode not in LAUNCH_MODE_ENUM:
            errors.append(
                f"{rocket_id}: launch.mode={mode!r} not in {sorted(LAUNCH_MODE_ENUM)}"
            )
        elevation = launch.get("elevation_deg")
        if not (_is_finite_number(elevation) and -90.0 <= elevation <= 90.0):
            errors.append(
                f"{rocket_id}: launch.elevation_deg must be a finite number in "
                f"[-90, 90], got {elevation!r}"
            )
        if mode == "air":
            for field, (minimum, maximum) in AIR_LAUNCH_FIELD_BOUNDS.items():
                value = launch.get(field)
                if not (
                    _is_finite_number(value) and minimum <= value <= maximum
                ):
                    errors.append(
                        f"{rocket_id}: launch.{field} must be a finite number in "
                        f"[{minimum:g}, {maximum:g}] for air launch, got {value!r}"
                    )

    # (e) acceptance — metric enum + positive success radius + bool envelope flag
    acceptance = block.get("acceptance")
    if not isinstance(acceptance, dict):
        errors.append(f"{rocket_id}: acceptance block missing or not a mapping")
    else:
        metric = acceptance.get("metric")
        if metric not in ACCEPTANCE_METRIC_ENUM:
            errors.append(
                f"{rocket_id}: acceptance.metric={metric!r} not in "
                f"{sorted(ACCEPTANCE_METRIC_ENUM)}"
            )
        radius = acceptance.get("success_radius_m")
        if not (_is_finite_number(radius) and radius > 0):
            errors.append(
                f"{rocket_id}: acceptance.success_radius_m must be a positive number, "
                f"got {radius!r}"
            )
        within = acceptance.get("within_envelope")
        if not isinstance(within, bool):
            errors.append(
                f"{rocket_id}: acceptance.within_envelope must be a bool, got {within!r}"
            )

    return errors


# ---------------------------------------------------------------------------
# (f) YAML <-> JSON parity
# ---------------------------------------------------------------------------
def first_diff(yaml_value: Any, json_value: Any, path: str = "recommended_mission") -> str | None:
    """Return a human path to the first YAML/JSON difference, else ``None``.

    ``int``/``float`` compare equal natively (``1500 == 1500.0``), so a writer
    that emits an int where the sidecar holds a float is not flagged.
    """
    if isinstance(yaml_value, dict) and isinstance(json_value, dict):
        for key in sorted(set(yaml_value) | set(json_value)):
            if key not in yaml_value:
                return f"{path}.{key}: present in JSON sidecar, missing in YAML"
            if key not in json_value:
                return f"{path}.{key}: present in YAML, missing in JSON sidecar"
            diff = first_diff(yaml_value[key], json_value[key], f"{path}.{key}")
            if diff:
                return diff
        return None
    if isinstance(yaml_value, list) and isinstance(json_value, list):
        if len(yaml_value) != len(json_value):
            return (
                f"{path}: length {len(yaml_value)} (YAML) != {len(json_value)} (JSON sidecar)"
            )
        for idx, (a, b) in enumerate(zip(yaml_value, json_value)):
            diff = first_diff(a, b, f"{path}[{idx}]")
            if diff:
                return diff
        return None
    if yaml_value != json_value:
        return f"{path}: {yaml_value!r} (YAML) != {json_value!r} (JSON sidecar)"
    return None


def check_parity(rocket_id: str, yaml_block: Any, yaml_path: Path) -> list[str]:
    """(f) — compare the YAML block against the ``.json`` sidecar block."""
    json_path = yaml_path.with_suffix(".json")
    if not json_path.is_file():
        return [f"{rocket_id}: rocket_properties.json sidecar not found at {json_path}"]
    try:
        json_spec = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"{rocket_id}: could not read JSON sidecar: {type(exc).__name__}: {exc}"]
    json_block = json_spec.get("recommended_mission") if isinstance(json_spec, dict) else None
    if json_block is None:
        return [
            f"{rocket_id}: recommended_mission present in YAML but absent in the JSON sidecar "
            f"(run tools/regenerate_rocket_json.py --write)"
        ]
    diff = first_diff(yaml_block, json_block)
    if diff:
        return [
            f"{rocket_id}: YAML \u2194 JSON parity mismatch — {diff} "
            f"(the JSON is generated; re-run tools/regenerate_rocket_json.py)"
        ]
    return []


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def run(base: Path) -> tuple[int, list[str]]:
    """Scan every rocket under ``base``. Returns ``(blocks_checked, violations)``."""
    violations: list[str] = []
    checked = 0
    for rocket_id, yaml_path in iter_rocket_yamls(base):
        try:
            spec = _load_yaml(yaml_path)
        except yaml.YAMLError as exc:
            violations.append(f"{rocket_id}: could not parse YAML: {type(exc).__name__}: {exc}")
            continue
        block = spec.get("recommended_mission")
        if block is None:
            continue  # skip-when-absent (the block lands incrementally)
        checked += 1
        violations.extend(validate_block(rocket_id, block))
        violations.extend(check_parity(rocket_id, block, yaml_path))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_recommended_mission_parity.py",
        description=(
            "Validate every recommended_mission block in the rocket SSOT against "
            "the mission schema + the JSON sidecar (J-MIS.2.5). Skip-when-absent."
        ),
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode (default): exit 1 on any violation.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print violations but always exit 0.",
    )
    parser.add_argument(
        "--base", type=Path, default=None,
        help="Override the scan root (defaults to the repo root). Used by tests.",
    )
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else repo_root()

    checked, violations = run(base)

    print(f"{_PREFIX} === recommended_mission parity gate ===")
    print(f"{_PREFIX} scan root: {rocket_models_dir(base)}")
    print(f"{_PREFIX} recommended_mission blocks checked: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(f"{_PREFIX} \u2705 no recommended_mission blocks yet (skip-when-absent) — PASS")
    else:
        print(f"{_PREFIX} \u2705 all {checked} recommended_mission block(s) valid + JSON-parity OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
