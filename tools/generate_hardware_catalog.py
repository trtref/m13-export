#!/usr/bin/env python3
"""Generate the Stage 6 component catalog from hardware truth sources.

Inputs:
  * embedded/boards/*/board.yaml
  * embedded/drivers/<type>/<chip>/metadata.yaml
  * data/components/_non_driver/<category>/*.yaml

Output:
  * data/components/index.generated.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - environment failure
    print("generate_hardware_catalog.py requires PyYAML", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = ROOT / "data" / "components" / "index.generated.json"

DRIVER_CATEGORIES = {
    "imu",
    "baro",
    "mag",
    "gps",
    "pitot",
    "seeker",
    "fin-actuator",
    "bms",
    "power-monitor",
    "storage",
    "pyro",
}
NON_DRIVER_CATEGORIES = {"motor", "battery", "radio"}
CATALOG_ONLY_CATEGORIES = DRIVER_CATEGORIES | {"radio"}
SUPPORTED_CATEGORIES = {"fc", *DRIVER_CATEGORIES, *NON_DRIVER_CATEGORIES}
ALLOWED_INTERFACES = {"SPI", "I2C", "SMBUS", "UART", "CAN", "PWM", "CSI"}
REQUIRED_DRIVER_FIELDS = {
    "id",
    "category",
    "chip_name",
    "manufacturer",
    "mass_g",
    "dimensions_mm",
    "interface",
    "stats",
}
REQUIRED_NON_DRIVER_FIELDS = {
    "id",
    "category",
    "name",
    "mass_g",
    "stats",
}
REQUIRED_CATALOG_ONLY_FIELDS = {
    "id",
    "category",
    "name",
    "mass_g",
    "catalog_status",
    "physical_validation_level",
    "evidence_ref",
    "stats",
}
CATALOG_ONLY_STATUSES = {"draft", "prototyped"}
PHYSICAL_VALIDATION_LEVELS = {
    "catalog_only",
    "cfd_validated",
    "wind_tunnel_validated",
    "pcb_fabricated",
    "hil_bench_tested",
    "sub_scale_flown",
    "full_scale_flown",
}

CATEGORY_ORDER = {
    "fc": 0,
    "imu": 10,
    "baro": 20,
    "mag": 30,
    "gps": 40,
    "pitot": 50,
    "seeker": 60,
    "fin-actuator": 70,
    "battery": 80,
    "bms": 81,
    "power-monitor": 82,
    "storage": 83,
    "radio": 90,
    "pyro": 95,
    "motor": 100,
}

BOARD_MANUFACTURERS = {
    "pixhawk-6x": "Holybro",
    "micoair-h743": "MicoAir Tech",
    "badr3-h753": "JIHAD",
    "mpilot-h753": "mPilot",
}


class CatalogBuildError(RuntimeError):
    pass


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CatalogBuildError(f"{path} must contain a YAML mapping")
    return data


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _require_fields(path: Path, data: dict[str, Any], required: set[str]) -> None:
    missing = sorted(required - set(data))
    if missing:
        raise CatalogBuildError(f"{_rel(path, ROOT)} missing fields: {missing}")


def _scalar_stats(path: Path, stats: Any) -> dict[str, str | int | float]:
    if not isinstance(stats, dict):
        raise CatalogBuildError(f"{_rel(path, ROOT)} stats must be a mapping")
    out: dict[str, str | int | float] = {}
    for key, value in stats.items():
        if not isinstance(key, str):
            raise CatalogBuildError(f"{_rel(path, ROOT)} stats keys must be strings")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise CatalogBuildError(
                f"{_rel(path, ROOT)} stats.{key} must be string/int/float"
            )
        out[key] = value
    return out


def _dimensions(path: Path, raw: Any) -> list[float] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) != 3:
        raise CatalogBuildError(f"{_rel(path, ROOT)} dimensions_mm must have 3 numbers")
    dims: list[float] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CatalogBuildError(
                f"{_rel(path, ROOT)} dimensions_mm values must be numeric"
            )
        dims.append(float(value))
    return dims


def _normalise_component(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if v is not None}


def _durable_evidence_ref(
    path: Path,
    root: Path,
    raw: object,
    *,
    field: str,
) -> str:
    if not isinstance(raw, str) or not raw:
        raise CatalogBuildError(
            f"{_rel(path, root)} {field} must be a non-empty path"
        )
    relative = Path(raw)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or relative.parts[:2] != ("docs", "validation")
    ):
        raise CatalogBuildError(
            f"{_rel(path, root)} {field} must stay below docs/validation/"
        )
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise CatalogBuildError(
            f"{_rel(path, root)} {field} escapes the repository root"
        ) from exc
    if not candidate.is_file():
        raise CatalogBuildError(
            f"{_rel(path, root)} {field} does not exist: {raw}"
        )
    return raw


def _board_entry(path: Path, root: Path) -> dict[str, Any]:
    data = _load_yaml(path)
    board_id = data.get("board_id")
    if not isinstance(board_id, str) or not board_id:
        raise CatalogBuildError(f"{_rel(path, root)} missing board_id")
    mcu = data.get("mcu") if isinstance(data.get("mcu"), dict) else {}
    stats: dict[str, str | int | float] = {
        "profile": str(data.get("profile", "unknown")),
        "status": str(data.get("status", "unknown")),
        "mcu": str(mcu.get("part_number", "unknown")),
        "sysclk_hz": int(mcu.get("sysclk_hz", 0) or 0),
        "driver_coverage_percent": float(data.get("driver_coverage_percent", 0.0) or 0.0),
        "board_manifest": _rel(path, root),
        "mass_source": "not-declared-in-board-yaml",
    }
    physical_validation_level = data.get(
        "physical_validation_level", "catalog_only"
    )
    if physical_validation_level not in PHYSICAL_VALIDATION_LEVELS:
        raise CatalogBuildError(
            f"{_rel(path, root)} physical_validation_level must be one of "
            f"{sorted(PHYSICAL_VALIDATION_LEVELS)}"
        )
    stats["physical_validation_level"] = str(physical_validation_level)
    physical_validation_evidence = data.get("physical_validation_evidence")
    if physical_validation_evidence is not None:
        stats["physical_validation_evidence"] = _durable_evidence_ref(
            path,
            root,
            physical_validation_evidence,
            field="physical_validation_evidence",
        )
    return {
        "id": board_id,
        "category": "fc",
        "name": str(data.get("display_name") or board_id),
        "manufacturer": BOARD_MANUFACTURERS.get(board_id, "JIHAD"),
        "mass_g": 0.0,
        "stats": stats,
        "notes": "Generated from board.yaml; physical mass is not declared in the board manifest.",
    }


def _driver_entry(path: Path, root: Path) -> dict[str, Any]:
    data = _load_yaml(path)
    _require_fields(path, data, REQUIRED_DRIVER_FIELDS)
    category = data["category"]
    if category not in DRIVER_CATEGORIES:
        raise CatalogBuildError(f"{_rel(path, root)} invalid driver category {category!r}")
    interface = data["interface"]
    if interface not in ALLOWED_INTERFACES:
        raise CatalogBuildError(f"{_rel(path, root)} invalid interface {interface!r}")
    stats = _scalar_stats(path, data["stats"])
    stats["interface"] = str(interface)
    nominal_rate_hz = data.get("nominal_rate_hz")
    if nominal_rate_hz is not None:
        if (
            isinstance(nominal_rate_hz, bool)
            or not isinstance(nominal_rate_hz, (int, float))
            or float(nominal_rate_hz) <= 0.0
        ):
            raise CatalogBuildError(
                f"{_rel(path, root)} nominal_rate_hz must be a positive number when declared"
            )
        stats["nominal_rate_hz"] = float(nominal_rate_hz)
    stats["driver_path"] = _rel(path.parent, root)
    return _normalise_component(
        {
            "id": str(data["id"]),
            "category": str(category),
            "name": str(data["chip_name"]),
            "manufacturer": str(data["manufacturer"]),
            "mass_g": float(data["mass_g"]),
            "dimensions_mm": _dimensions(path, data.get("dimensions_mm")),
            "stats": stats,
            "notes": data.get("notes"),
        }
    )


def _non_driver_entry(path: Path, root: Path) -> dict[str, Any]:
    data = _load_yaml(path)
    _require_fields(path, data, REQUIRED_NON_DRIVER_FIELDS)
    category = data["category"]
    if category not in NON_DRIVER_CATEGORIES:
        raise CatalogBuildError(
            f"{_rel(path, root)} invalid non-driver category {category!r}"
        )
    stats = _scalar_stats(path, data["stats"])
    stats["source_path"] = _rel(path, root)
    return _normalise_component(
        {
            "id": str(data["id"]),
            "category": str(category),
            "name": str(data["name"]),
            "manufacturer": data.get("manufacturer"),
            "mass_g": float(data["mass_g"]),
            "dimensions_mm": _dimensions(path, data.get("dimensions_mm")),
            "stats": stats,
            "notes": data.get("notes"),
        }
    )


def _catalog_only_entry(path: Path, root: Path) -> dict[str, Any]:
    """Load a physically observed part without granting driver authority.

    Catalog-only facts are used when a real mPilot part has bench evidence but
    no implementation directory in ``embedded/drivers`` yet.  Keeping these
    rows outside driver metadata prevents a copied or planned driver from
    becoming runtime-selectable merely because the physical part exists.
    """

    data = _load_yaml(path)
    _require_fields(path, data, REQUIRED_CATALOG_ONLY_FIELDS)
    category = data["category"]
    if category not in CATALOG_ONLY_CATEGORIES:
        raise CatalogBuildError(
            f"{_rel(path, root)} invalid catalog-only category {category!r}"
        )
    catalog_status = data["catalog_status"]
    if catalog_status not in CATALOG_ONLY_STATUSES:
        raise CatalogBuildError(
            f"{_rel(path, root)} catalog_status must be one of "
            f"{sorted(CATALOG_ONLY_STATUSES)}"
        )
    physical_validation_level = data["physical_validation_level"]
    if physical_validation_level not in PHYSICAL_VALIDATION_LEVELS:
        raise CatalogBuildError(
            f"{_rel(path, root)} physical_validation_level must be one of "
            f"{sorted(PHYSICAL_VALIDATION_LEVELS)}"
        )
    evidence_ref = _durable_evidence_ref(
        path,
        root,
        data["evidence_ref"],
        field="evidence_ref",
    )

    stats = _scalar_stats(path, data["stats"])
    stats["catalog_status"] = str(catalog_status)
    stats["physical_validation_level"] = str(physical_validation_level)
    stats["evidence_ref"] = evidence_ref
    stats["source_path"] = _rel(path, root)
    stats.setdefault("mass_source", "not-declared")
    return _normalise_component(
        {
            "id": str(data["id"]),
            "category": str(category),
            "name": str(data["name"]),
            "manufacturer": data.get("manufacturer"),
            "mass_g": float(data["mass_g"]),
            "dimensions_mm": _dimensions(path, data.get("dimensions_mm")),
            "stats": stats,
            "notes": data.get("notes"),
        }
    )


def build_catalog(root: Path = ROOT) -> dict[str, Any]:
    board_paths = sorted((root / "embedded" / "boards").glob("*/board.yaml"))
    driver_paths = sorted((root / "embedded" / "drivers").glob("*/*/metadata.yaml"))
    non_driver_paths = sorted(
        (root / "data" / "components" / "_non_driver").glob("*/*.yaml")
    )
    catalog_only_paths = sorted(
        (root / "data" / "components" / "_catalog_only").glob("*/*.yaml")
    )
    components = (
        [_board_entry(path, root) for path in board_paths]
        + [_driver_entry(path, root) for path in driver_paths]
        + [_non_driver_entry(path, root) for path in non_driver_paths]
        + [_catalog_only_entry(path, root) for path in catalog_only_paths]
    )

    seen: set[str] = set()
    for entry in components:
        cid = entry["id"]
        if cid in seen:
            raise CatalogBuildError(f"duplicate component id {cid!r}")
        seen.add(cid)

    components.sort(key=lambda e: (CATEGORY_ORDER.get(str(e["category"]), 999), e["id"]))
    return {
        "version": 2,
        "generated_by": "tools/generate_hardware_catalog.py",
        "sources": {
            "boards": len(board_paths),
            "drivers": len(driver_paths),
            "non_driver": len(non_driver_paths),
            "catalog_only": len(catalog_only_paths),
        },
        "components": components,
    }


def render_catalog(catalog: dict[str, Any]) -> str:
    return json.dumps(catalog, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="write generated catalog")
    mode.add_argument("--check", action="store_true", help="fail if output is stale")
    mode.add_argument("--print", action="store_true", help="print generated catalog")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)

    try:
        text = render_catalog(build_catalog(ROOT))
    except CatalogBuildError as exc:
        print(f"[generate_hardware_catalog.py] FAIL: {exc}", file=sys.stderr)
        return 1

    if args.print:
        print(text, end="")
        return 0

    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"[generate_hardware_catalog.py] wrote {_rel(args.output, ROOT)}")
        return 0

    if args.check or not args.write:
        if not args.output.exists():
            print(
                f"[generate_hardware_catalog.py] FAIL: missing {_rel(args.output, ROOT)}",
                file=sys.stderr,
            )
            return 1
        actual = args.output.read_text(encoding="utf-8")
        if actual != text:
            print(
                f"[generate_hardware_catalog.py] FAIL: {_rel(args.output, ROOT)} is stale",
                file=sys.stderr,
            )
            print("  Resolve: python3 tools/generate_hardware_catalog.py --write", file=sys.stderr)
            return 1
        print("[generate_hardware_catalog.py] OK: generated catalog is in sync.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
