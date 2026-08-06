#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Convert Raj-v4 ``ATMO.BIN`` into a sealed modern atmosphere profile.

The ordinary ``atmosphere_table.csv`` is retained for browser inspection and
cross-language schema parity. Runtime truth comes from the additional sealed
158-row layer sidecar because ATMOSP.CPP evaluates pressure exponentially
inside each layer; a linearly interpolated sample table cannot reproduce it.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
import struct
import sys
from pathlib import Path
from typing import Iterable, Sequence

import yaml


PROFILE_ID = "raj_v4_bl5t1_legacy"
LAYER_COUNT = 158
TABLE_COUNT = 8
FLOATS_PER_LAYER = 3
REFERENCE_CASE_NAME = "BL5T1"
EARTH_EQUATORIAL_RADIUS_M = 6378178.0
EARTH_POLAR_RADIUS_M = 6356798.0
MAX_GEOMETRIC_ALTITUDE_M = 116000.0
MOLECULAR_WEIGHT_COEFFICIENTS = (
    -8.6518e2,
    3.3809e1,
    -4.7567e-1,
    2.9541e-3,
    -6.8485e-6,
)
EVALUATOR = "legacy_layered_raj_v4"

# The executed reference binary unconditionally overrides the laun.dat launch
# geodetics before initialising the atmosphere (M273N.CPP::main1, the "//t4"
# block: Hlf=2200, Latlf=15.333333*d2r, Longlf=44.183333*d2r).  The laun.dat
# run artifact therefore does NOT hold the anchor the oracle actually flew.
# J-FRG-PLANT-ISOLATION proved the 1807 m anchor diverges from the oracle
# (dT(0)=3.64 K, drho(0)=1.17%, open-loop burnout dV=-31.8 vs -3.8 m/s).
EXECUTED_MAIN1_LAUNCH_OVERRIDE = {
    "altitude_m": 2200.0,
    "latitude_deg": 15.333333,
    "longitude_deg": 44.183333,
}
EXECUTED_MAIN1_OVERRIDE_SOURCE = "M273N.CPP::main1 //t4 block (unconditional assignment)"

ATMOSPHERE_HEADER = (
    "altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,"
    "wind_north_m_s,wind_east_m_s,wind_down_m_s"
)
LAYERS_HEADER = "geopotential_base_altitude_m,base_temperature_K,base_pressure_Pa"


@dataclass(frozen=True)
class ReferenceInitialization:
    """Atmosphere inputs recorded by one legacy reference trajectory run."""

    launch_latitude_deg: float
    launch_longitude_deg: float
    launch_altitude_m: float
    surface_temperature_K: float
    season: int
    # laun.dat rows 1-3 as authored — recorded for transparency only; the
    # executed binary overrode them (see EXECUTED_MAIN1_LAUNCH_OVERRIDE).
    authored_laun_altitude_m: float
    authored_laun_latitude_deg: float
    authored_laun_longitude_deg: float


def load_reference_initialization(laun_dat: Path) -> ReferenceInitialization:
    """Read the atmosphere inputs of the executed legacy reference run.

    ``laun.dat`` supplies season + surface temperature, but the executed
    binary overrides the launch geodetics unconditionally in ``main1`` (the
    ``//t4`` block), so those three fields come from
    ``EXECUTED_MAIN1_LAUNCH_OVERRIDE`` — the values the oracle actually flew.
    """
    indexed_values: dict[int, float] = {}
    for line_number, raw_line in enumerate(laun_dat.read_text(encoding="utf-8").splitlines(), 1):
        fields = raw_line.split()
        if not fields:
            continue
        if len(fields) != 2:
            raise ValueError(f"{laun_dat}:{line_number}: expected '<index> <value>'")
        index = int(fields[0])
        if index in indexed_values:
            raise ValueError(f"{laun_dat}:{line_number}: duplicate field index {index}")
        indexed_values[index] = float(fields[1])

    required_indices = {1, 2, 3, 22, 23}
    missing = sorted(required_indices - indexed_values.keys())
    if missing:
        raise ValueError(f"{laun_dat}: missing required field indices {missing}")
    season_value = indexed_values[23]
    season = int(season_value)
    if float(season) != season_value or season not in {1, 2, 3}:
        raise ValueError(f"{laun_dat}: invalid atmosphere season {season_value}")
    return ReferenceInitialization(
        launch_altitude_m=EXECUTED_MAIN1_LAUNCH_OVERRIDE["altitude_m"],
        launch_latitude_deg=EXECUTED_MAIN1_LAUNCH_OVERRIDE["latitude_deg"],
        launch_longitude_deg=EXECUTED_MAIN1_LAUNCH_OVERRIDE["longitude_deg"],
        surface_temperature_K=indexed_values[22] + 273.15,
        season=season,
        authored_laun_altitude_m=indexed_values[1],
        authored_laun_latitude_deg=indexed_values[2],
        authored_laun_longitude_deg=indexed_values[3],
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _bundle_sha256(component_seals: dict[str, str]) -> str:
    payload = json.dumps(
        dict(sorted(component_seals.items())),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return _sha256_bytes(payload)


def select_table_index(season: int, latitude_rad: float) -> int:
    if season == 1:
        table = (
            2
            if latitude_rad < math.radians(37.5)
            else (4 if latitude_rad < math.radians(52.5) else 7)
        )
    elif season == 2:
        table = 5
    elif season == 3:
        table = (
            1
            if latitude_rad < math.radians(37.5)
            else (3 if latitude_rad < math.radians(52.5) else 6)
        )
    else:
        raise ValueError(f"unsupported Raj atmosphere season {season}")
    return 0 if latitude_rad < math.radians(22.5) else table


def load_adjusted_layers(
    atmo_bin: Path, initialization: ReferenceInitialization
) -> tuple[list[tuple[float, float, float]], int]:
    raw = atmo_bin.read_bytes()
    expected_size = TABLE_COUNT * LAYER_COUNT * FLOATS_PER_LAYER * 4
    if len(raw) != expected_size:
        raise ValueError(f"ATMO.BIN must be exactly {expected_size} bytes, got {len(raw)}")
    values = struct.unpack(f"<{len(raw) // 4}f", raw)
    table_index = select_table_index(
        initialization.season, math.radians(initialization.launch_latitude_deg)
    )
    offset = table_index * LAYER_COUNT * FLOATS_PER_LAYER
    layers = [tuple(values[offset + i * 3 : offset + i * 3 + 3]) for i in range(LAYER_COUNT)]
    slope = (layers[44][1] - initialization.surface_temperature_K) / (
        layers[44][0] - initialization.launch_altitude_m
    )
    adjusted: list[tuple[float, float, float]] = []
    for index, (hb_m, tb_K, pb_Pa) in enumerate(layers):
        if index < 45:
            tb_K = _f32(
                initialization.surface_temperature_K
                + slope * (hb_m - initialization.launch_altitude_m)
            )
        adjusted.append((hb_m, tb_K, pb_Pa))
    return adjusted, table_index


def evaluate(
    layers: Sequence[tuple[float, float, float]],
    altitude_m: float,
    initialization: ReferenceInitialization,
) -> tuple[float, float, float, float]:
    """Independent source-port used only to generate the inspection table."""
    altitude_m = min(MAX_GEOMETRIC_ALTITUDE_M, max(0.0, altitude_m))
    latitude_rad = math.radians(initialization.launch_latitude_deg)
    sin_lat_f = _f32(math.sin(latitude_rad))
    earth_radius_m = math.sqrt(
        1.0
        / (
            (math.cos(latitude_rad) / EARTH_EQUATORIAL_RADIUS_M) ** 2
            + (sin_lat_f / EARTH_POLAR_RADIUS_M) ** 2
        )
    )
    sin_lat_sq = sin_lat_f * sin_lat_f
    gravity_m_s2 = 9.780327 * (1.0 + (0.005279 + 0.000023 * sin_lat_sq) * sin_lat_sq)
    geopotential_m = (gravity_m_s2 / 9.80665) * (
        earth_radius_m * altitude_m / (earth_radius_m + altitude_m)
    )

    if geopotential_m < 11000.0:
        layer_index = int(geopotential_m / 250.0)
    elif geopotential_m < 32000.0:
        layer_index = int((geopotential_m - 11000.0) / 500.0 + 44.0)
    elif geopotential_m < 90000.0:
        layer_index = int((geopotential_m - 32000.0) / 1000.0 + 86.0)
    elif geopotential_m < 116000.0:
        layer_index = int((geopotential_m - 90000.0) / 2000.0 + 144.0)
    else:
        layer_index = 156

    molecular_weight = 28.9644
    if altitude_m >= 90000.0:
        altitude_km = altitude_m / 1000.0
        molecular_weight = sum(
            coefficient * altitude_km**power
            for power, coefficient in enumerate(MOLECULAR_WEIGHT_COEFFICIENTS)
        )

    hb0, tb0, pb0 = layers[layer_index]
    hb1, tb1, _ = layers[layer_index + 1]
    # ATMOSP.CPP stores layer anchors as float; both subtraction and division
    # therefore occur in float before the result is promoted into ``slipe``.
    # A double division here made the sealed browser CSV disagree with the
    # shared C++ evaluator from the first non-zero altitude sample.
    slope = _f32(_f32(tb1 - tb0) / _f32(hb1 - hb0))
    temperature_K = tb0 + slope * (geopotential_m - hb0)
    gas_constant = 8.31432e3
    if abs(slope) > 1.0e-3:
        exponent_f = _f32(gravity_m_s2 * molecular_weight / (gas_constant * slope))
        pressure_Pa = pb0 * (tb0 / temperature_K) ** exponent_f
    else:
        pressure_Pa = pb0 * math.exp(
            -gravity_m_s2 * molecular_weight * (geopotential_m - hb0) / (gas_constant * tb0)
        )
    density_kg_m3 = molecular_weight * pressure_Pa / (gas_constant * temperature_K)
    speed_of_sound_m_s = math.sqrt(1.4 * gas_constant * temperature_K / molecular_weight)
    return temperature_K, pressure_Pa, density_kg_m3, speed_of_sound_m_s


def _csv_text(header: str, rows: Iterable[Sequence[float]], *, precision: int = 17) -> str:
    lines = [header]
    lines.extend(",".join(format(float(value), f".{precision}g") for value in row) for row in rows)
    return "\n".join(lines) + "\n"


def build_outputs(source_dir: Path, reference_laun: Path) -> dict[str, bytes]:
    atmo_bin = source_dir / "ATMO.BIN"
    source_cpp = source_dir / "ATMOSP.CPP"
    main_cpp = source_dir / "M273N.CPP"
    if not atmo_bin.is_file() or not source_cpp.is_file():
        raise FileNotFoundError(f"expected ATMO.BIN + ATMOSP.CPP under {source_dir}")
    if not main_cpp.is_file():
        raise FileNotFoundError(
            f"expected M273N.CPP under {source_dir} — it is the citation source of "
            "EXECUTED_MAIN1_LAUNCH_OVERRIDE and must be sealed"
        )
    initialization = load_reference_initialization(reference_laun)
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
            (
                altitude_m,
                pressure_Pa,
                temperature_K,
                density,
                speed,
                0.0,
                0.0,
                0.0,
            )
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
            "launch_geodetics_source": EXECUTED_MAIN1_OVERRIDE_SOURCE,
            "authored_laun_dat": {
                "launch_altitude_m": initialization.authored_laun_altitude_m,
                "launch_latitude_deg": initialization.authored_laun_latitude_deg,
                "launch_longitude_deg": initialization.authored_laun_longitude_deg,
                "note": (
                    "laun.dat rows 1-3 as authored; NOT flown — main1 overrides "
                    "them unconditionally before atmosphere initialisation "
                    "(J-FRG-PLANT-ISOLATION)"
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

    main_sha = _sha256_bytes(atmosphere_text.encode("utf-8"))
    layers_sha = _sha256_bytes(layers_text.encode("utf-8"))
    config_sha = _sha256_bytes(config_text.encode("utf-8"))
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
        "model": "legacy_raj_atmosp",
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
        "generator": "tools/convert_legacy_atmosphere.py",
        "source_atmo_bin_sha256": atmo_sha,
        "source_atmosp_cpp_sha256": cpp_sha,
        "source_m273n_cpp_sha256": main_cpp_sha,
        "source_reference_laun_sha256": reference_laun_sha,
        "legacy_layers_sha256": layers_sha,
        "legacy_config_sha256": config_sha,
        "bundle_sha256": bundle_sha,
        "sha256": main_sha,
        "notes": [
            "Exact software-reference port of Raj-v4 ATMOSP.CPP + ATMO.BIN table 0.",
            "The display CSV is sampled; runtime uses the sealed 158-layer sidecar.",
            (
                "Launch geodetics come from the executed-binary override "
                f"({EXECUTED_MAIN1_OVERRIDE_SOURCE}): "
                f"{initialization.launch_latitude_deg:.6f} deg N, "
                f"{initialization.launch_longitude_deg:.6f} deg E, "
                f"{initialization.launch_altitude_m:.1f} m. The laun.dat rows 1-3 "
                f"({initialization.authored_laun_latitude_deg:.6f} deg N, "
                f"{initialization.authored_laun_altitude_m:.1f} m) were authored but "
                "never flown (J-FRG-PLANT-ISOLATION)."
            ),
            (
                f"Season + surface temperature from {REFERENCE_CASE_NAME}/laun.dat: "
                f"season {initialization.season}, "
                f"{initialization.surface_temperature_K - 273.15:.3f} deg C, zero wind."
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
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument(
        "--reference-laun",
        type=Path,
        help=f"legacy run artifact (default: <source-dir>/{REFERENCE_CASE_NAME}/laun.dat)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=(
            Path(__file__).resolve().parents[1] / "web/public/data/atmosphere_profiles" / PROFILE_ID
        ),
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    source_dir = args.source_dir.resolve()
    reference_laun = (
        args.reference_laun.resolve()
        if args.reference_laun is not None
        else source_dir / REFERENCE_CASE_NAME / "laun.dat"
    )
    outputs = build_outputs(source_dir, reference_laun)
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
        print(f"OK: {PROFILE_ID} matches the Raj-v4 source oracle")
        return 0

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (args.output_dir / name).write_bytes(content)
    print(f"OK: wrote {PROFILE_ID} ({len(outputs)} sealed files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
