#!/usr/bin/env python3
"""Convert the M397 HL2T16 legacy ATMOSP.CPP deck into a sealed profile.

The M397 archive uses the same ATMOSP.CPP/ATMO.BIN evaluator shape already
supported for Raj, but the executed launch anchor is different:

* M273N.CPP hard-codes Lat/Lon to 18.09999967 / 45.04999967.
* M273N.CPP then forces Hl = 1500 m immediately before Initat().
* Temp0 is forced to 25 C and Season_flag is read from laun.dat row 23.

The display CSV is only for inspection. Runtime truth is the sealed
legacy_layers.csv + legacy_config.json sidecar consumed by the server.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path
from typing import Iterable, Sequence

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from convert_legacy_atmosphere import (  # noqa: E402
    ATMOSPHERE_HEADER,
    EARTH_EQUATORIAL_RADIUS_M,
    EARTH_POLAR_RADIUS_M,
    EVALUATOR,
    LAYERS_HEADER,
    MAX_GEOMETRIC_ALTITUDE_M,
    MOLECULAR_WEIGHT_COEFFICIENTS,
    ReferenceInitialization,
    _bundle_sha256,
    _csv_text,
    _sha256_bytes,
    evaluate,
    load_adjusted_layers,
    select_table_index,
)


PROFILE_ID = "m397_hl2t16_legacy"
REFERENCE_CASE_NAME = "HL2T16"
LAUNCH_LATITUDE_DEG = 18.09999967
LAUNCH_LONGITUDE_DEG = 45.04999967
LAUNCH_ALTITUDE_M = 1500.0
SURFACE_TEMPERATURE_K = 25.0 + 273.15
EXECUTED_ANCHOR_SOURCE = (
    "M273N.CPP:383-384 launch geodetic override + M273N.CPP:402 Hl assignment"
)


def _read_indexed_values(path: Path) -> dict[int, float]:
    values: dict[int, float] = {}
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        parts = raw.split()
        if not parts:
            continue
        if len(parts) != 2:
            raise ValueError(f"{path}:{line_no}: expected '<index> <value>'")
        index = int(parts[0])
        if index in values:
            raise ValueError(f"{path}:{line_no}: duplicate field index {index}")
        values[index] = float(parts[1])
    return values


def load_m397_reference_initialization(laun_dat: Path) -> ReferenceInitialization:
    values = _read_indexed_values(laun_dat)
    if 23 not in values:
        raise ValueError(f"{laun_dat}: missing season field index 23")
    season_value = values[23]
    season = int(season_value)
    if float(season) != season_value or season not in {1, 2, 3}:
        raise ValueError(f"{laun_dat}: invalid atmosphere season {season_value}")
    return ReferenceInitialization(
        launch_latitude_deg=LAUNCH_LATITUDE_DEG,
        launch_longitude_deg=LAUNCH_LONGITUDE_DEG,
        launch_altitude_m=LAUNCH_ALTITUDE_M,
        surface_temperature_K=SURFACE_TEMPERATURE_K,
        season=season,
        authored_laun_altitude_m=values.get(1, math.nan),
        authored_laun_latitude_deg=values.get(2, math.nan),
        authored_laun_longitude_deg=values.get(3, math.nan),
    )


def build_outputs(source_dir: Path, reference_laun: Path) -> dict[str, bytes]:
    atmo_bin = source_dir / "ATMO.BIN"
    source_cpp = source_dir / "ATMOSP.CPP"
    main_cpp = source_dir / "M273N.CPP"
    if not atmo_bin.is_file() or not source_cpp.is_file() or not main_cpp.is_file():
        raise FileNotFoundError(
            f"expected ATMO.BIN, ATMOSP.CPP, and M273N.CPP under {source_dir}"
        )
    initialization = load_m397_reference_initialization(reference_laun)
    layers, table_index = load_adjusted_layers(atmo_bin, initialization)

    sample_altitudes = sorted(
        set(float(value) for value in range(0, 116001, 1000))
        | {initialization.launch_altitude_m}
    )
    atmosphere_rows = []
    for altitude_m in sample_altitudes:
        temperature_K, pressure_Pa, density, speed = evaluate(
            layers, altitude_m, initialization
        )
        atmosphere_rows.append(
            (altitude_m, pressure_Pa, temperature_K, density, speed, 0.0, 0.0, 0.0)
        )

    atmosphere_text = _csv_text(ATMOSPHERE_HEADER, atmosphere_rows)
    layers_text = _csv_text(LAYERS_HEADER, layers)

    atmo_sha = _sha256_bytes(atmo_bin.read_bytes())
    cpp_sha = _sha256_bytes(source_cpp.read_bytes())
    main_cpp_sha = _sha256_bytes(main_cpp.read_bytes())
    reference_laun_sha = _sha256_bytes(reference_laun.read_bytes())
    config = {
        "schema_version": 1,
        "evaluator": EVALUATOR,
        "molecular_weight_coefficients": list(MOLECULAR_WEIGHT_COEFFICIENTS),
        "earth_equatorial_radius_m": EARTH_EQUATORIAL_RADIUS_M,
        "earth_polar_radius_m": EARTH_POLAR_RADIUS_M,
        "max_geometric_altitude_m": MAX_GEOMETRIC_ALTITUDE_M,
        "reference_initialization": {
            "reference_case": REFERENCE_CASE_NAME,
            "season": initialization.season,
            "selected_table_index": table_index,
            "launch_latitude_deg": initialization.launch_latitude_deg,
            "launch_longitude_deg": initialization.launch_longitude_deg,
            "launch_altitude_m": initialization.launch_altitude_m,
            "surface_temperature_K": initialization.surface_temperature_K,
            "wind_north_m_s": 0.0,
            "wind_east_m_s": 0.0,
            "wind_down_m_s": 0.0,
            "launch_geodetics_source": EXECUTED_ANCHOR_SOURCE,
            "authored_laun_dat": {
                "launch_altitude_m": initialization.authored_laun_altitude_m,
                "launch_latitude_deg": initialization.authored_laun_latitude_deg,
                "launch_longitude_deg": initialization.authored_laun_longitude_deg,
                "note": (
                    "Seed launch table is retained for provenance. M397 HL2T16 "
                    "flies the M273N.CPP override, not these authored rows."
                ),
            },
        },
        "source": {
            "atmo_bin_sha256": atmo_sha,
            "atmosp_cpp_sha256": cpp_sha,
            "m273n_cpp_sha256": main_cpp_sha,
            "reference_laun_sha256": reference_laun_sha,
        },
    }
    config_text = json.dumps(config, indent=2, sort_keys=True) + "\n"

    main_sha = hashlib.sha256(atmosphere_text.encode("utf-8")).hexdigest()
    layers_sha = hashlib.sha256(layers_text.encode("utf-8")).hexdigest()
    config_sha = hashlib.sha256(config_text.encode("utf-8")).hexdigest()
    bundle_sha = _bundle_sha256(
        {
            "atmosphere_table.csv": main_sha,
            "legacy_config.json": config_sha,
            "legacy_layers.csv": layers_sha,
        }
    )
    provenance = {
        "schema_version": 1,
        "profile_id": PROFILE_ID,
        "model": "legacy_m397_atmosp",
        "evaluator": EVALUATOR,
        "wind_model": "none",
        "wind_is_estimate": False,
        "date_utc": "legacy-reference",
        "lat_deg": initialization.launch_latitude_deg,
        "lon_deg": initialization.launch_longitude_deg,
        "ground_altitude_m": initialization.launch_altitude_m,
        "f107": None,
        "f107a": None,
        "ap": None,
        "alt_min_m": 0,
        "alt_max_m": int(MAX_GEOMETRIC_ALTITUDE_M),
        "row_count": len(atmosphere_rows),
        "physical_validation_level": "legacy_software_reference",
        "generator": "tools/legacy_m397_harness/convert_m397_legacy_atmosphere.py",
        "source_atmo_bin_sha256": atmo_sha,
        "source_atmosp_cpp_sha256": cpp_sha,
        "source_m273n_cpp_sha256": main_cpp_sha,
        "source_reference_laun_sha256": reference_laun_sha,
        "legacy_layers_sha256": layers_sha,
        "legacy_config_sha256": config_sha,
        "bundle_sha256": bundle_sha,
        "sha256": main_sha,
        "notes": [
            "Exact software-reference port of M397 ATMOSP.CPP + ATMO.BIN table 0.",
            "The display CSV is sampled; runtime uses the sealed 158-layer sidecar.",
            (
                f"Launch anchor from {EXECUTED_ANCHOR_SOURCE}: "
                f"{initialization.launch_latitude_deg:.8f} deg N, "
                f"{initialization.launch_longitude_deg:.8f} deg E, "
                f"{initialization.launch_altitude_m:.1f} m."
            ),
            (
                f"Season row 23 from {reference_laun.name}: {initialization.season}; "
                "Temp0 is forced by M273N.CPP to 25.000 deg C; zero wind."
            ),
        ],
    }
    provenance_text = yaml.safe_dump(
        provenance,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )
    return {
        "atmosphere_table.csv": atmosphere_text.encode("utf-8"),
        "legacy_layers.csv": layers_text.encode("utf-8"),
        "legacy_config.json": config_text.encode("utf-8"),
        "provenance.yaml": provenance_text.encode("utf-8"),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=ROOT / "simulator_2 - mex 397_v3.1",
    )
    parser.add_argument(
        "--reference-laun",
        type=Path,
        default=ROOT / "data/reference_oracles/raj_v4_reproduced_20260731_v2/inputs/laun.dat",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "web/public/data/atmosphere_profiles" / PROFILE_ID,
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    outputs = build_outputs(args.source_dir.resolve(), args.reference_laun.resolve())
    if args.check:
        drift = [
            name
            for name, expected in outputs.items()
            if not (args.output_dir / name).is_file()
            or (args.output_dir / name).read_bytes() != expected
        ]
        if drift:
            print(f"DRIFT: {PROFILE_ID}: {', '.join(drift)}")
            return 1
        print(f"OK: {PROFILE_ID} matches the M397 source oracle")
        return 0

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (args.output_dir / name).write_bytes(content)
    print(f"OK: wrote {PROFILE_ID} ({len(outputs)} sealed files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
