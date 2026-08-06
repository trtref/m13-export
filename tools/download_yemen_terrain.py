#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build a compact offline Yemen Cesium ``heightmap-1.0`` terrain cache.

The cache covers the conservative whole-degree Yemen envelope
``42..55 E, 12..19 N``. Full-country terrain is built uniformly through z12
(~71-76 m render sampling), retaining enough Mapzen Terrain Tiles detail for
country-scale mission maps without a second city-only resolution tier.

Mapzen Terrain Tiles / Skadi composite sources are cached outside
``web/public``. They combine SRTM, GMTED2010, and ETOPO1; negative bathymetry
is normalized to the EGM96/MSL sea surface before conversion to WGS84/HAE.
Only the small Cesium runtime tiles are published under
``web/public/tiles/terrain/yemen``.  The build is resumable: valid sources and
8,452-byte terrain tiles are skipped, every write is atomic, and ``layer.json``
is published only after the full requested level is present.

The 91 one-degree source files retain native one-arc-second data.  The runtime
mesh intentionally uses the lower country-wide level described above.

Usage::

    python3 tools/download_yemen_terrain.py --dry-run
    python3 tools/download_yemen_terrain.py
    python3 tools/download_yemen_terrain.py --check

The complete runtime cache needs roughly 750 MiB allocated on a 4 KiB-block
filesystem. The reusable source cache remains outside ``web/public``. A
disk-space preflight runs before any network download.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import shutil
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

import numpy as np

from tools.terrain_vertical_datum import (
    GeoidModel,
    convert_msl_grid_to_hae_m,
    load_egm96_model,
)


SKADI_ROOT = "https://s3.amazonaws.com/elevation-tiles-prod/skadi"
USER_AGENT = "JIHAD-yemen-terrain-prefetch/1.0 (offline terrain; local)"

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_ROOT = REPO_ROOT / "web" / "public" / "tiles" / "terrain" / "yemen"
_CACHE_HOME = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
# Keep the historical directory name so already-downloaded Mapzen objects are
# reused; manifests carry the authoritative dataset identity.
SOURCE_ROOT = Path(
    os.environ.get(
        "JIHAD_TERRAIN_SOURCE_CACHE",
        str(_CACHE_HOME / "jihad" / "terrain" / "srtm1" / "yemen"),
    )
)


@dataclass(frozen=True)
class CoverageRectangle:
    name: str
    west_deg: float
    south_deg: float
    east_deg: float
    north_deg: float

    def as_bounds(self) -> list[float]:
        return [self.west_deg, self.south_deg, self.east_deg, self.north_deg]


# Natural Earth 10 m Yemen extent observed 2026-07-11:
#   [42.545746 E, 12.111444 N, 54.540294 E, 18.995638 N]
# The final whole-degree envelope includes the full mainland, Red Sea islands,
# Abd al Kuri and Socotra without requiring N11/N19 source rows.
YEMEN_COVERAGE = (CoverageRectangle("yemen-and-socotra", 42.0, 12.0, 55.0, 19.0),)

DEFAULT_MAX_ZOOM = 12
UNIFORM_RESOLUTION_SUMMARY = "Yemen mesh ~71-76 m through z12"
HEIGHTMAP_SAMPLES = 65
HEIGHT_SCALE_M = 0.2
HEIGHT_OFFSET_M = -1000.0
TERRAIN_TILE_BYTES = HEIGHTMAP_SAMPLES * HEIGHTMAP_SAMPLES * 2 + 2
OUTPUT_HEIGHT_DATUM = "WGS84/HAE"
SOURCE_HEIGHT_DATUM = "EGM96/MSL"
MAPZEN_TERRAIN_SOURCE_DATASET = "Mapzen Terrain Tiles Skadi composite (SRTM, GMTED2010, ETOPO1)"
SEA_SURFACE_MSL_M = 0.0
SEA_SURFACE_NORMALIZATION_POLICY = (
    "Negative Mapzen bathymetry is normalized to 0 m EGM96/MSL before "
    "WGS84/HAE conversion; non-negative elevations are preserved"
)
TERRAIN_BUILD_POLICY_ID = "mapzen-skadi-sea-surface-normalization-v1"
BUILD_MANIFEST_SCHEMA_VERSION = 3

SRTM_SAMPLES = 3601
SRTM_EXPECTED_BYTES = SRTM_SAMPLES * SRTM_SAMPLES * 2
SRTM_VOID = -32768

# Exact sum of Content-Length from successful HEAD requests for all 91 default
# Skadi objects on 2026-07-11.  It is a conservative preflight estimate, not a
# wire-format invariant; every downloaded gzip is validated independently.
DEFAULT_SOURCE_COMPRESSED_ESTIMATE_BYTES = 764_820_381
DEFAULT_MIN_FREE_RESERVE_BYTES = 512 * 1024 * 1024
MANIFEST_NAME = "build-manifest.json"
LAYER_NAME = "layer.json"


@dataclass(frozen=True)
class DiskRequirement:
    path: Path
    device: int
    free_bytes: int
    required_bytes: int

    @property
    def sufficient(self) -> bool:
        return self.free_bytes >= self.required_bytes


@dataclass(frozen=True)
class BuildStats:
    written: int
    skipped: int

    @property
    def completed(self) -> int:
        return self.written + self.skipped


@dataclass(frozen=True)
class CacheResumeState:
    completed_cache_is_current: bool
    trusted_building_prefix_tiles: int


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _atomic_json(path: Path, document: dict) -> None:
    payload = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(path, payload)


def _existing_ancestor(path: Path) -> Path:
    candidate = path.expanduser().resolve()
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            raise FileNotFoundError(f"no existing ancestor for {path}")
        candidate = parent
    return candidate


def _allocated_bytes(path: Path) -> int:
    stat = path.stat()
    # POSIX st_blocks are 512-byte blocks.  Fall back to logical size on a
    # platform that does not expose them.
    return int(getattr(stat, "st_blocks", 0) or math.ceil(stat.st_size / 512)) * 512


def _format_bytes(value: int) -> str:
    return f"{value / 1024 / 1024:.1f} MiB"


def geographic_tile_counts(level: int) -> tuple[int, int]:
    return (2 ** (level + 1), 2**level)


def tile_rectangle_deg(x: int, y_xyz: int, level: int) -> tuple[float, float, float, float]:
    """Return west, south, east, north for Cesium Geographic XYZ indices."""
    count_x, count_y = geographic_tile_counts(level)
    west = -180.0 + x * 360.0 / count_x
    east = -180.0 + (x + 1) * 360.0 / count_x
    north = 90.0 - y_xyz * 180.0 / count_y
    south = 90.0 - (y_xyz + 1) * 180.0 / count_y
    return west, south, east, north


def _coverage_tiles_for_rectangle(level: int, rectangle: CoverageRectangle) -> set[tuple[int, int]]:
    count_x, count_y = geographic_tile_counts(level)
    east_inside = math.nextafter(rectangle.east_deg, rectangle.west_deg)
    south_inside = math.nextafter(rectangle.south_deg, rectangle.north_deg)
    x0 = int((rectangle.west_deg + 180.0) / 360.0 * count_x)
    x1 = int((east_inside + 180.0) / 360.0 * count_x)
    y0 = int((90.0 - rectangle.north_deg) / 180.0 * count_y)
    y1 = int((90.0 - south_inside) / 180.0 * count_y)
    x0, x1 = max(0, x0), min(count_x - 1, x1)
    y0, y1 = max(0, y0), min(count_y - 1, y1)
    return {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


def coverage_tiles_xyz(
    level: int,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> set[tuple[int, int]]:
    tiles: set[tuple[int, int]] = set()
    for rectangle in rectangles:
        tiles.update(_coverage_tiles_for_rectangle(level, rectangle))
    return tiles


def terrain_tiles_by_level(
    max_zoom: int,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> dict[int, set[tuple[int, int]]]:
    if max_zoom < 0:
        raise ValueError("max_zoom must be >= 0")
    levels = {0: {(0, 0), (1, 0)}}
    for level in range(1, max_zoom + 1):
        levels[level] = coverage_tiles_xyz(level, rectangles)
    return levels


def tms_y(y_xyz: int, level: int) -> int:
    return geographic_tile_counts(level)[1] - y_xyz - 1


def terrain_tile_path(out_root: Path, level: int, x: int, y_xyz: int) -> Path:
    return out_root / str(level) / str(x) / f"{tms_y(y_xyz, level)}.terrain"


def iter_expected_tiles(
    levels: dict[int, set[tuple[int, int]]], out_root: Path
) -> Iterator[tuple[int, int, int, Path]]:
    for level in sorted(levels):
        for x, y_xyz in sorted(levels[level]):
            yield level, x, y_xyz, terrain_tile_path(out_root, level, x, y_xyz)


def source_name(lat_south_deg: int, lon_west_deg: int) -> str:
    lat_prefix = "N" if lat_south_deg >= 0 else "S"
    lon_prefix = "E" if lon_west_deg >= 0 else "W"
    return f"{lat_prefix}{abs(lat_south_deg):02d}{lon_prefix}{abs(lon_west_deg):03d}"


def source_tiles_for_rectangles(
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> tuple[tuple[int, int], ...]:
    keys: set[tuple[int, int]] = set()
    for rectangle in rectangles:
        max_lat = math.floor(math.nextafter(rectangle.north_deg, rectangle.south_deg))
        max_lon = math.floor(math.nextafter(rectangle.east_deg, rectangle.west_deg))
        for lat in range(math.floor(rectangle.south_deg), max_lat + 1):
            for lon in range(math.floor(rectangle.west_deg), max_lon + 1):
                keys.add((lat, lon))
    return tuple(sorted(keys))


def source_path(source_root: Path, key: tuple[int, int]) -> Path:
    name = source_name(*key)
    return source_root / name[:3] / f"{name}.hgt.gz"


def source_url(key: tuple[int, int]) -> str:
    name = source_name(*key)
    return f"{SKADI_ROOT}/{name[:3]}/{name}.hgt.gz"


def decode_hgt(payload: bytes, samples: int = SRTM_SAMPLES) -> np.ndarray:
    expected = samples * samples * 2
    if len(payload) != expected:
        raise ValueError(f"HGT byte length {len(payload)} != expected {expected}")
    return np.frombuffer(payload, dtype=">i2").reshape((samples, samples))


def load_hgt_source(path: Path, samples: int = SRTM_SAMPLES) -> np.ndarray:
    try:
        payload = gzip.decompress(path.read_bytes())
    except (OSError, EOFError) as exc:
        raise ValueError(f"invalid gzip source {path}: {exc}") from exc
    return decode_hgt(payload, samples=samples)


def download_source(
    key: tuple[int, int],
    *,
    source_root: Path = SOURCE_ROOT,
    samples: int = SRTM_SAMPLES,
    opener: Callable = urllib.request.urlopen,
) -> tuple[str, int, str]:
    """Download and validate one HGT source; return status, size, SHA-256."""
    path = source_path(source_root, key)
    if path.is_file():
        load_hgt_source(path, samples=samples)
        payload = path.read_bytes()
        return "skip", len(payload), hashlib.sha256(payload).hexdigest()

    request = urllib.request.Request(source_url(key), headers={"User-Agent": USER_AGENT})
    try:
        with opener(request, timeout=60) as response:
            payload = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            f"Mapzen Skadi download failed for {source_name(*key)}: {type(exc).__name__}: {exc}"
        ) from exc
    try:
        decode_hgt(gzip.decompress(payload), samples=samples)
    except (OSError, EOFError, ValueError) as exc:
        raise RuntimeError(
            f"invalid downloaded Mapzen Skadi source {source_name(*key)}: {exc}"
        ) from exc
    _atomic_write(path, payload)
    return "download", len(payload), hashlib.sha256(payload).hexdigest()


def download_sources(
    keys: Sequence[tuple[int, int]],
    *,
    source_root: Path = SOURCE_ROOT,
    workers: int = 6,
    samples: int = SRTM_SAMPLES,
) -> dict[str, dict[str, int | str]]:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    inventory: dict[str, dict[str, int | str]] = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                download_source,
                key,
                source_root=source_root,
                samples=samples,
            ): key
            for key in keys
        }
        for future in as_completed(futures):
            key = futures[future]
            status, size, digest = future.result()
            name = source_name(*key)
            inventory[name] = {
                "bytes": size,
                "sha256": digest,
                "status": status,
            }
            print(f"source {name}: {status} ({_format_bytes(size)})")
    return dict(sorted(inventory.items()))


class SrtmMosaic:
    """Vectorised sampler over bounded Mapzen Skadi composite HGT grids."""

    def __init__(
        self,
        source_root: Path,
        rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
        *,
        samples: int = SRTM_SAMPLES,
        cache_size: int = 8,
    ) -> None:
        if samples < 2:
            raise ValueError("samples must be >= 2")
        if cache_size < 1:
            raise ValueError("cache_size must be >= 1")
        self.source_root = source_root
        self.rectangles = tuple(rectangles)
        self.samples = samples
        self._source_keys = set(source_tiles_for_rectangles(rectangles))
        self._min_lat = min(key[0] for key in self._source_keys)
        self._min_lon = min(key[1] for key in self._source_keys)
        self._load_cached = lru_cache(maxsize=cache_size)(self._load_uncached)

    def _load_uncached(self, lat: int, lon: int) -> np.ndarray:
        key = (lat, lon)
        if key not in self._source_keys:
            raise FileNotFoundError(
                f"coordinate resolved outside Yemen source set: {source_name(*key)}"
            )
        path = source_path(self.source_root, key)
        if not path.is_file():
            raise FileNotFoundError(f"missing Mapzen Skadi source {path}")
        return load_hgt_source(path, samples=self.samples)

    def coverage_mask(self, latitudes_deg: np.ndarray, longitudes_deg: np.ndarray) -> np.ndarray:
        mask = np.zeros(latitudes_deg.shape, dtype=bool)
        for rectangle in self.rectangles:
            mask |= (
                (longitudes_deg >= rectangle.west_deg)
                & (longitudes_deg <= rectangle.east_deg)
                & (latitudes_deg >= rectangle.south_deg)
                & (latitudes_deg <= rectangle.north_deg)
            )
        return mask

    def sample_grid(self, latitudes_deg: np.ndarray, longitudes_deg: np.ndarray) -> np.ndarray:
        if latitudes_deg.shape != longitudes_deg.shape:
            raise ValueError("latitude/longitude grids must have matching shapes")
        latitudes = np.asarray(latitudes_deg, dtype=np.float64)
        longitudes = np.asarray(longitudes_deg, dtype=np.float64)
        output = np.zeros(latitudes.shape, dtype=np.float64)
        coverage = self.coverage_mask(latitudes, longitudes)
        if not bool(np.any(coverage)):
            return output

        # Integer boundaries are shared between adjacent HGT files.  Select
        # the lower/western file except at the minimum cache edge so the exact
        # north=19 and east integer samples never request an unnecessary tile.
        rounded_latitudes = np.rint(latitudes)
        rounded_longitudes = np.rint(longitudes)
        lat_integer = np.isclose(latitudes, rounded_latitudes, atol=1e-12)
        lon_integer = np.isclose(longitudes, rounded_longitudes, atol=1e-12)
        # Geographic tile endpoints can land a few ulps on either side of an
        # integer degree. Snap them before selecting an HGT key so west=42
        # never becomes E041 while north=19 still resolves to N18.
        lat_floor = np.floor(np.where(lat_integer, rounded_latitudes, latitudes)).astype(np.int16)
        lon_floor = np.floor(np.where(lon_integer, rounded_longitudes, longitudes)).astype(np.int16)
        lat_keys = np.where(
            lat_integer & (rounded_latitudes > self._min_lat),
            lat_floor - 1,
            lat_floor,
        )
        lon_keys = np.where(
            lon_integer & (rounded_longitudes > self._min_lon),
            lon_floor - 1,
            lon_floor,
        )

        key_pairs = np.column_stack((lat_keys[coverage], lon_keys[coverage]))
        for lat_key_raw, lon_key_raw in np.unique(key_pairs, axis=0):
            lat_key = int(lat_key_raw)
            lon_key = int(lon_key_raw)
            selected = coverage & (lat_keys == lat_key) & (lon_keys == lon_key)
            grid = self._load_cached(lat_key, lon_key)

            row_f = (lat_key + 1.0 - latitudes[selected]) * (self.samples - 1)
            col_f = (longitudes[selected] - lon_key) * (self.samples - 1)
            row_f = np.clip(row_f, 0.0, self.samples - 1.0)
            col_f = np.clip(col_f, 0.0, self.samples - 1.0)
            row0 = np.floor(row_f).astype(np.int32)
            col0 = np.floor(col_f).astype(np.int32)
            row1 = np.minimum(row0 + 1, self.samples - 1)
            col1 = np.minimum(col0 + 1, self.samples - 1)
            delta_row = row_f - row0
            delta_col = col_f - col0

            values = np.stack(
                (
                    grid[row0, col0],
                    grid[row0, col1],
                    grid[row1, col0],
                    grid[row1, col1],
                )
            ).astype(np.float64)
            weights = np.stack(
                (
                    (1.0 - delta_row) * (1.0 - delta_col),
                    (1.0 - delta_row) * delta_col,
                    delta_row * (1.0 - delta_col),
                    delta_row * delta_col,
                )
            )
            valid = values != SRTM_VOID
            valid_weights = np.where(valid, weights, 0.0)
            weight_sum = np.sum(valid_weights, axis=0)
            weighted = np.sum(np.where(valid, values, 0.0) * valid_weights, axis=0)
            sampled = np.divide(
                weighted,
                weight_sum,
                out=np.zeros_like(weighted),
                where=weight_sum > 0.0,
            )
            output[selected] = sampled
        return output


def child_mask(
    x: int,
    y_xyz: int,
    level: int,
    levels: dict[int, set[tuple[int, int]]],
) -> int:
    children = levels.get(level + 1)
    if not children:
        return 0
    mask = 0
    if (2 * x, 2 * y_xyz + 1) in children:
        mask |= 1  # southwest
    if (2 * x + 1, 2 * y_xyz + 1) in children:
        mask |= 2  # southeast
    if (2 * x, 2 * y_xyz) in children:
        mask |= 4  # northwest
    if (2 * x + 1, 2 * y_xyz) in children:
        mask |= 8  # northeast
    return mask


def encode_height_grid(heights_m: np.ndarray) -> bytes:
    encoded = np.rint((heights_m - HEIGHT_OFFSET_M) / HEIGHT_SCALE_M)
    encoded = np.clip(encoded, 0, 65535).astype("<u2", copy=False)
    return encoded.tobytes(order="C")


def normalize_mapzen_bathymetry_to_sea_surface_msl(
    elevations_msl_m: np.ndarray,
) -> np.ndarray:
    """Apply the declared Mapzen ocean policy without changing land values."""
    elevations = np.asarray(elevations_msl_m)
    return np.where(
        elevations < SEA_SURFACE_MSL_M,
        SEA_SURFACE_MSL_M,
        elevations,
    )


def build_terrain_tile(
    mosaic: SrtmMosaic,
    x: int,
    y_xyz: int,
    level: int,
    levels: dict[int, set[tuple[int, int]]],
    *,
    geoid_model: GeoidModel | None = None,
) -> bytes:
    west, south, east, north = tile_rectangle_deg(x, y_xyz, level)
    latitudes = np.linspace(north, south, HEIGHTMAP_SAMPLES, dtype=np.float64)
    longitudes = np.linspace(west, east, HEIGHTMAP_SAMPLES, dtype=np.float64)
    lon_grid, lat_grid = np.meshgrid(longitudes, latitudes)
    sampled_heights_msl_m = mosaic.sample_grid(lat_grid, lon_grid)
    heights_msl_m = normalize_mapzen_bathymetry_to_sea_surface_msl(sampled_heights_msl_m)
    heights_hae_m = convert_msl_grid_to_hae_m(
        heights_msl_m,
        lat_grid,
        lon_grid,
        mosaic.coverage_mask(lat_grid, lon_grid),
        model=geoid_model,
    )
    # Heightmap-1.0 trailer: child availability + one-byte water mask.  Zero
    # means all land; SRTM voids are already handled by the sampler.
    return encode_height_grid(heights_hae_m) + bytes(
        (child_mask(x, y_xyz, level, levels), 0)
    )


def build_terrain_tiles(
    mosaic: SrtmMosaic,
    levels: dict[int, set[tuple[int, int]]],
    *,
    out_root: Path = OUT_ROOT,
    progress: Callable[[BuildStats], None] | None = None,
    workers: int = 1,
    force_rebuild: bool = False,
    trusted_hae_prefix_tiles: int = 0,
) -> BuildStats:
    if workers < 1:
        raise ValueError("workers must be >= 1")

    expected_count = sum(len(value) for value in levels.values())
    if not 0 <= trusted_hae_prefix_tiles <= expected_count:
        raise ValueError("trusted_hae_prefix_tiles is outside expected tile count")

    written = 0
    # A current-policy building manifest records a deterministic completed prefix.
    # Those files were already atomically rewritten as HAE and may be trusted;
    # all files after the prefix are still force-rebuilt because they may be
    # legacy MSL tiles with the same byte size.
    skipped = trusted_hae_prefix_tiles

    def build_one(item: tuple[int, int, int, Path]) -> str:
        level, x, y_xyz, path = item
        if (
            not force_rebuild
            and path.is_file()
            and path.stat().st_size == TERRAIN_TILE_BYTES
        ):
            return "skip"
        payload = build_terrain_tile(mosaic, x, y_xyz, level, levels)
        if len(payload) != TERRAIN_TILE_BYTES:
            raise RuntimeError(
                f"terrain encoder produced {len(payload)} bytes, expected {TERRAIN_TILE_BYTES}"
            )
        _atomic_write(path, payload)
        return "write"

    def record(result: str) -> None:
        nonlocal written, skipped
        if result == "write":
            written += 1
        else:
            skipped += 1
        completed = written + skipped
        if progress is not None and (completed % 1024 == 0):
            progress(BuildStats(written=written, skipped=skipped))

    items = islice(
        iter_expected_tiles(levels, out_root),
        trusted_hae_prefix_tiles,
        None,
    )
    if workers == 1:
        for item in items:
            record(build_one(item))
    else:
        # Bound submitted work so the full-country build does not retain a
        # Future for every one of its ~253k files. ``executor.map`` preserves
        # input order, keeping counters/manifests deterministic across runs.
        batch_size = workers * 32
        with ThreadPoolExecutor(max_workers=workers) as executor:
            while batch := list(islice(items, batch_size)):
                for result in executor.map(build_one, batch):
                    record(result)

    stats = BuildStats(written=written, skipped=skipped)
    if progress is not None:
        progress(stats)
    return stats


def _contiguous_runs(values: Iterable[int]) -> list[tuple[int, int]]:
    ordered = sorted(set(values))
    if not ordered:
        return []
    runs: list[tuple[int, int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value != previous + 1:
            runs.append((start, previous))
            start = value
        previous = value
    runs.append((start, previous))
    return runs


def available_ranges(tiles_xyz: set[tuple[int, int]], level: int) -> list[dict[str, int]]:
    """Coalesce exact tile availability into deterministic TMS rectangles."""
    rows: dict[int, list[int]] = {}
    for x, y_xyz in tiles_xyz:
        rows.setdefault(tms_y(y_xyz, level), []).append(x)

    active: dict[tuple[int, int], dict[str, int]] = {}
    finished: list[dict[str, int]] = []
    previous_y: int | None = None
    for y in sorted(rows):
        runs = _contiguous_runs(rows[y])
        if previous_y is None or y != previous_y + 1:
            finished.extend(active.values())
            active = {}
        next_active: dict[tuple[int, int], dict[str, int]] = {}
        for start_x, end_x in runs:
            key = (start_x, end_x)
            item = active.pop(
                key,
                {
                    "startX": start_x,
                    "startY": y,
                    "endX": end_x,
                    "endY": y,
                },
            )
            item["endY"] = y
            next_active[key] = item
        finished.extend(active.values())
        active = next_active
        previous_y = y
    finished.extend(active.values())
    return sorted(
        finished,
        key=lambda item: (
            item["startY"],
            item["startX"],
            item["endY"],
            item["endX"],
        ),
    )


def build_layer_document(
    levels: dict[int, set[tuple[int, int]]],
    max_zoom: int,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> dict:
    west = min(rectangle.west_deg for rectangle in rectangles)
    south = min(rectangle.south_deg for rectangle in rectangles)
    east = max(rectangle.east_deg for rectangle in rectangles)
    north = max(rectangle.north_deg for rectangle in rectangles)
    return {
        "attribution": (
            "Terrain: Mapzen Terrain Tiles Skadi composite (SRTM, GMTED2010, "
            "ETOPO1); negative bathymetry normalized to 0 m EGM96/MSL before "
            "WGS84/HAE conversion"
        ),
        "available": [available_ranges(levels[level], level) for level in range(max_zoom + 1)],
        "bounds": [west, south, east, north],
        "format": "heightmap-1.0",
        "buildPolicyId": TERRAIN_BUILD_POLICY_ID,
        "heightDatum": OUTPUT_HEIGHT_DATUM,
        "sourceDataset": MAPZEN_TERRAIN_SOURCE_DATASET,
        "sourceHeightDatum": SOURCE_HEIGHT_DATUM,
        "sourceElevationPolicy": SEA_SURFACE_NORMALIZATION_POLICY,
        "maxzoom": max_zoom,
        "projection": "EPSG:4326",
        "scheme": "tms",
        "tilejson": "2.1.0",
        "tiles": ["{z}/{x}/{y}.terrain?v={version}"],
        "version": "1.1.0",
    }


def build_manifest_document(
    *,
    status: str,
    max_zoom: int,
    levels: dict[int, set[tuple[int, int]]],
    source_root: Path,
    out_root: Path,
    source_inventory: dict[str, dict[str, int | str]] | None = None,
    stats: BuildStats | None = None,
    error: str | None = None,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> dict:
    geoid_model = load_egm96_model()
    document: dict = {
        "coverageRectangles": [
            {"name": rectangle.name, "bounds": rectangle.as_bounds()} for rectangle in rectangles
        ],
        "expectedSourceTiles": len(source_tiles_for_rectangles(rectangles)),
        "expectedTerrainTiles": sum(len(tiles) for tiles in levels.values()),
        "format": "heightmap-1.0",
        "fullYemenMaxZoom": max_zoom,
        "geoidModel": "EGM96 15-minute GTX",
        "geoidModelResolutionArcmin": geoid_model.resolution_arcmin,
        "geoidModelSha256": geoid_model.source_sha256,
        "heightDatum": OUTPUT_HEIGHT_DATUM,
        "maxZoom": max_zoom,
        "outputRoot": str(out_root),
        "schemaVersion": BUILD_MANIFEST_SCHEMA_VERSION,
        "buildPolicyId": TERRAIN_BUILD_POLICY_ID,
        "sourceCache": str(source_root),
        "sourceDataset": MAPZEN_TERRAIN_SOURCE_DATASET,
        "sourceElevationPolicy": SEA_SURFACE_NORMALIZATION_POLICY,
        "sourceHeightDatum": SOURCE_HEIGHT_DATUM,
        "status": status,
        "terrainTileBytes": TERRAIN_TILE_BYTES,
    }
    document["resolutionSummary"] = (
        UNIFORM_RESOLUTION_SUMMARY
        if max_zoom == DEFAULT_MAX_ZOOM
        else f"Yemen mesh through z{max_zoom}"
    )
    if source_inventory is not None:
        document["sources"] = source_inventory
    if stats is not None:
        document["completedTerrainTiles"] = stats.completed
        document["tilesWrittenThisRun"] = stats.written
        document["tilesSkippedThisRun"] = stats.skipped
    if error is not None:
        document["error"] = error
    return document


def _estimated_source_bytes(
    rectangles: Sequence[CoverageRectangle], source_root: Path
) -> tuple[int, int]:
    keys = source_tiles_for_rectangles(rectangles)
    if keys == source_tiles_for_rectangles(YEMEN_COVERAGE):
        total = DEFAULT_SOURCE_COMPRESSED_ESTIMATE_BYTES
    else:
        average = DEFAULT_SOURCE_COMPRESSED_ESTIMATE_BYTES / len(
            source_tiles_for_rectangles(YEMEN_COVERAGE)
        )
        total = math.ceil(average * len(keys))
    existing = sum(
        source_path(source_root, key).stat().st_size
        for key in keys
        if source_path(source_root, key).is_file()
    )
    return total, max(0, total - existing)


def disk_requirements(
    levels: dict[int, set[tuple[int, int]]],
    *,
    source_root: Path = SOURCE_ROOT,
    out_root: Path = OUT_ROOT,
    reserve_bytes: int = DEFAULT_MIN_FREE_RESERVE_BYTES,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> tuple[DiskRequirement, ...]:
    source_ancestor = _existing_ancestor(source_root)
    output_ancestor = _existing_ancestor(out_root)
    source_device = source_ancestor.stat().st_dev
    output_device = output_ancestor.stat().st_dev

    _, remaining_source = _estimated_source_bytes(rectangles, source_root)
    block_size = os.statvfs(output_ancestor).f_frsize
    allocated_per_tile = math.ceil(TERRAIN_TILE_BYTES / block_size) * block_size
    expected_allocated = sum(len(tiles) for tiles in levels.values()) * allocated_per_tile
    existing_allocated = sum(
        _allocated_bytes(path)
        for _, _, _, path in iter_expected_tiles(levels, out_root)
        if path.is_file() and path.stat().st_size == TERRAIN_TILE_BYTES
    )
    remaining_output = max(0, expected_allocated - existing_allocated)

    grouped: dict[int, dict[str, int | Path]] = {}
    for path, device, required in (
        (source_ancestor, source_device, remaining_source),
        (output_ancestor, output_device, remaining_output),
    ):
        entry = grouped.setdefault(
            device,
            {"path": path, "required": 0},
        )
        entry["required"] = int(entry["required"]) + required

    requirements = []
    for device, entry in grouped.items():
        path = Path(entry["path"])
        requirements.append(
            DiskRequirement(
                path=path,
                device=device,
                free_bytes=shutil.disk_usage(path).free,
                required_bytes=int(entry["required"]) + reserve_bytes,
            )
        )
    return tuple(sorted(requirements, key=lambda item: item.device))


def enforce_disk_preflight(requirements: Sequence[DiskRequirement]) -> None:
    failures = [item for item in requirements if not item.sufficient]
    if not failures:
        return
    details = "; ".join(
        f"{item.path}: free={_format_bytes(item.free_bytes)}, "
        f"required={_format_bytes(item.required_bytes)}"
        for item in failures
    )
    raise RuntimeError(f"insufficient disk space for Yemen terrain: {details}")


def cache_resume_state(
    manifest: dict,
    *,
    expected_terrain_tiles: int,
) -> CacheResumeState:
    """Return only resume authority granted by the current terrain policy."""
    current_identity = (
        manifest.get("schemaVersion") == BUILD_MANIFEST_SCHEMA_VERSION
        and manifest.get("buildPolicyId") == TERRAIN_BUILD_POLICY_ID
        and manifest.get("heightDatum") == OUTPUT_HEIGHT_DATUM
    )
    if not current_identity:
        return CacheResumeState(False, 0)
    if manifest.get("status") == "complete":
        return CacheResumeState(True, 0)
    if manifest.get("status") != "building":
        return CacheResumeState(False, 0)

    completed = manifest.get("completedTerrainTiles", 0)
    if type(completed) is not int or not 0 <= completed <= expected_terrain_tiles:
        raise ValueError(
            "current Yemen terrain building manifest has invalid completedTerrainTiles"
        )
    return CacheResumeState(False, completed)


def build(
    max_zoom: int,
    *,
    source_root: Path = SOURCE_ROOT,
    out_root: Path = OUT_ROOT,
    workers: int = 6,
    cache_size: int = 8,
    reserve_bytes: int = DEFAULT_MIN_FREE_RESERVE_BYTES,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> int:
    levels = terrain_tiles_by_level(max_zoom, rectangles)
    requirements = disk_requirements(
        levels,
        source_root=source_root,
        out_root=out_root,
        reserve_bytes=reserve_bytes,
        rectangles=rectangles,
    )
    enforce_disk_preflight(requirements)

    manifest_path = out_root / MANIFEST_NAME
    # A fixed-size legacy tile is structurally valid but may still contain
    # bathymetry. Only the current policy identity authorises resume/skip.
    existing_cache_is_current = False
    trusted_policy_prefix_tiles = 0
    try:
        existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        resume_state = cache_resume_state(
            existing_manifest,
            expected_terrain_tiles=sum(len(tiles) for tiles in levels.values()),
        )
        existing_cache_is_current = resume_state.completed_cache_is_current
        trusted_policy_prefix_tiles = resume_state.trusted_building_prefix_tiles
    except FileNotFoundError:
        existing_cache_is_current = False
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"cannot establish existing Yemen terrain datum from {manifest_path}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    source_inventory: dict[str, dict[str, int | str]] | None = None
    latest_stats = BuildStats(written=0, skipped=0)
    _atomic_json(
        manifest_path,
        build_manifest_document(
            status="building",
            max_zoom=max_zoom,
            levels=levels,
            source_root=source_root,
            out_root=out_root,
            rectangles=rectangles,
        ),
    )
    try:
        source_inventory = download_sources(
            source_tiles_for_rectangles(rectangles),
            source_root=source_root,
            workers=workers,
        )
        mosaic = SrtmMosaic(
            source_root,
            rectangles,
            cache_size=cache_size,
        )

        def publish_progress(stats: BuildStats) -> None:
            nonlocal latest_stats
            latest_stats = stats
            _atomic_json(
                manifest_path,
                build_manifest_document(
                    status="building",
                    max_zoom=max_zoom,
                    levels=levels,
                    source_root=source_root,
                    out_root=out_root,
                    source_inventory=source_inventory,
                    stats=stats,
                    rectangles=rectangles,
                ),
            )
            print(
                f"terrain {stats.completed}/{sum(len(v) for v in levels.values())} "
                f"(written={stats.written}, skipped={stats.skipped})"
            )

        latest_stats = build_terrain_tiles(
            mosaic,
            levels,
            out_root=out_root,
            progress=publish_progress,
            workers=workers,
            force_rebuild=not existing_cache_is_current,
            trusted_hae_prefix_tiles=trusted_policy_prefix_tiles,
        )
        _atomic_json(
            out_root / LAYER_NAME,
            build_layer_document(levels, max_zoom, rectangles),
        )
        _atomic_json(
            manifest_path,
            build_manifest_document(
                status="complete",
                max_zoom=max_zoom,
                levels=levels,
                source_root=source_root,
                out_root=out_root,
                source_inventory=source_inventory,
                stats=latest_stats,
                rectangles=rectangles,
            ),
        )
    except Exception as exc:
        _atomic_json(
            manifest_path,
            build_manifest_document(
                status="failed",
                max_zoom=max_zoom,
                levels=levels,
                source_root=source_root,
                out_root=out_root,
                source_inventory=source_inventory,
                stats=latest_stats,
                error=f"{type(exc).__name__}: {exc}",
                rectangles=rectangles,
            ),
        )
        raise
    return 0


def check_cache(
    max_zoom: int,
    *,
    source_root: Path = SOURCE_ROOT,
    out_root: Path = OUT_ROOT,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
    samples: int = SRTM_SAMPLES,
) -> list[str]:
    errors: list[str] = []
    levels = terrain_tiles_by_level(max_zoom, rectangles)

    for key in source_tiles_for_rectangles(rectangles):
        path = source_path(source_root, key)
        if not path.is_file():
            errors.append(f"missing source {source_name(*key)}")
            continue
        try:
            load_hgt_source(path, samples=samples)
        except ValueError as exc:
            errors.append(str(exc))

    try:
        layer = json.loads((out_root / LAYER_NAME).read_text(encoding="utf-8"))
        if layer.get("format") != "heightmap-1.0":
            errors.append("layer.json format is not heightmap-1.0")
        if layer.get("heightDatum") != OUTPUT_HEIGHT_DATUM:
            errors.append(
                f"layer.json heightDatum {layer.get('heightDatum')!r} != {OUTPUT_HEIGHT_DATUM!r}"
            )
        if layer.get("buildPolicyId") != TERRAIN_BUILD_POLICY_ID:
            errors.append("layer.json terrain build policy is not current")
        if layer.get("sourceDataset") != MAPZEN_TERRAIN_SOURCE_DATASET:
            errors.append("layer.json source dataset is not Mapzen Terrain Tiles")
        if layer.get("sourceElevationPolicy") != SEA_SURFACE_NORMALIZATION_POLICY:
            errors.append("layer.json sea-surface normalization policy is not current")
        if layer.get("maxzoom") != max_zoom:
            errors.append(f"layer.json maxzoom {layer.get('maxzoom')} != {max_zoom}")
        if len(layer.get("available", [])) != max_zoom + 1:
            errors.append("layer.json availability level count is invalid")
        else:
            expected_available = [
                available_ranges(levels[level], level) for level in range(max_zoom + 1)
            ]
            if layer.get("available") != expected_available:
                errors.append("layer.json availability does not match Yemen/Sanaa branches")
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"invalid layer.json: {exc}")

    try:
        manifest = json.loads((out_root / MANIFEST_NAME).read_text(encoding="utf-8"))
        if manifest.get("status") != "complete":
            errors.append(f"manifest status is {manifest.get('status')!r}")
        if manifest.get("heightDatum") != OUTPUT_HEIGHT_DATUM:
            errors.append(
                f"manifest heightDatum {manifest.get('heightDatum')!r} != {OUTPUT_HEIGHT_DATUM!r}"
            )
        if manifest.get("sourceHeightDatum") != SOURCE_HEIGHT_DATUM:
            errors.append("manifest source height datum is not EGM96/MSL")
        if manifest.get("schemaVersion") != BUILD_MANIFEST_SCHEMA_VERSION:
            errors.append(f"manifest schemaVersion is not {BUILD_MANIFEST_SCHEMA_VERSION}")
        if manifest.get("buildPolicyId") != TERRAIN_BUILD_POLICY_ID:
            errors.append("manifest terrain build policy is not current")
        if manifest.get("sourceDataset") != MAPZEN_TERRAIN_SOURCE_DATASET:
            errors.append("manifest source dataset is not Mapzen Terrain Tiles")
        if manifest.get("sourceElevationPolicy") != SEA_SURFACE_NORMALIZATION_POLICY:
            errors.append("manifest sea-surface normalization policy is not current")
        expected_count = sum(len(tiles) for tiles in levels.values())
        if manifest.get("expectedTerrainTiles") != expected_count:
            errors.append("manifest terrain tile count does not match")
        expected_sources = len(source_tiles_for_rectangles(rectangles))
        if manifest.get("expectedSourceTiles") != expected_sources:
            errors.append("manifest source tile count does not match")
        if manifest.get("fullYemenMaxZoom") != max_zoom:
            errors.append("manifest full-Yemen zoom does not match")
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"invalid build manifest: {exc}")

    missing_count = 0
    invalid_size_count = 0
    for _, _, _, path in iter_expected_tiles(levels, out_root):
        if not path.is_file():
            missing_count += 1
        elif path.stat().st_size != TERRAIN_TILE_BYTES:
            invalid_size_count += 1
    if missing_count:
        errors.append(f"missing terrain tiles: {missing_count}")
    if invalid_size_count:
        errors.append(f"invalid terrain tile sizes: {invalid_size_count}")
    return errors


def print_estimate(
    max_zoom: int,
    *,
    source_root: Path = SOURCE_ROOT,
    out_root: Path = OUT_ROOT,
    reserve_bytes: int = DEFAULT_MIN_FREE_RESERVE_BYTES,
    rectangles: Sequence[CoverageRectangle] = YEMEN_COVERAGE,
) -> None:
    levels = terrain_tiles_by_level(max_zoom, rectangles)
    source_total, source_remaining = _estimated_source_bytes(rectangles, source_root)
    total_tiles = sum(len(tiles) for tiles in levels.values())
    print("Yemen Mapzen Terrain Tiles offline terrain estimate")
    for rectangle in rectangles:
        print(f"  {rectangle.name}: {rectangle.as_bounds()}")
    print(
        f"  sources: {len(source_tiles_for_rectangles(rectangles))} HGT gzip "
        f"({_format_bytes(source_total)} estimated; "
        f"{_format_bytes(source_remaining)} remaining)"
    )
    for level in range(max_zoom + 1):
        print(f"  z{level}: {len(levels[level]):,} tiles")
    print(
        f"  terrain: {total_tiles:,} tiles, "
        f"{_format_bytes(total_tiles * TERRAIN_TILE_BYTES)} logical"
    )
    print(
        f"  resolution: {UNIFORM_RESOLUTION_SUMMARY}"
        if max_zoom == DEFAULT_MAX_ZOOM
        else f"  resolution: Yemen mesh through z{max_zoom}"
    )
    print(f"  source cache: {source_root}")
    print(f"  terrain root: {out_root}")
    requirements = disk_requirements(
        levels,
        source_root=source_root,
        out_root=out_root,
        reserve_bytes=reserve_bytes,
        rectangles=rectangles,
    )
    for requirement in requirements:
        verdict = "OK" if requirement.sufficient else "INSUFFICIENT"
        print(
            f"  disk {requirement.path}: free={_format_bytes(requirement.free_bytes)}, "
            f"required+reserve={_format_bytes(requirement.required_bytes)} [{verdict}]"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-zoom", type=int, default=DEFAULT_MAX_ZOOM)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--hgt-cache-size", type=int, default=8)
    parser.add_argument("--source-cache", type=Path, default=SOURCE_ROOT)
    parser.add_argument("--out-root", type=Path, default=OUT_ROOT)
    parser.add_argument(
        "--min-free-reserve-gib",
        type=float,
        default=DEFAULT_MIN_FREE_RESERVE_BYTES / 1024**3,
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.max_zoom <= DEFAULT_MAX_ZOOM:
        parser.error(f"--max-zoom must be in [0, {DEFAULT_MAX_ZOOM}]")
    if args.workers < 1:
        parser.error("--workers must be >= 1")
    if args.hgt_cache_size < 1:
        parser.error("--hgt-cache-size must be >= 1")
    if not math.isfinite(args.min_free_reserve_gib) or args.min_free_reserve_gib < 0:
        parser.error("--min-free-reserve-gib must be finite and >= 0")
    reserve_bytes = int(args.min_free_reserve_gib * 1024**3)

    if args.dry_run:
        print_estimate(
            args.max_zoom,
            source_root=args.source_cache,
            out_root=args.out_root,
            reserve_bytes=reserve_bytes,
        )
        return 0
    if args.check:
        errors = check_cache(
            args.max_zoom,
            source_root=args.source_cache,
            out_root=args.out_root,
        )
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1
        levels = terrain_tiles_by_level(args.max_zoom)
        print(
            f"Yemen terrain cache OK: "
            f"{sum(len(value) for value in levels.values()):,} tiles, "
            f"z0..{args.max_zoom}; "
            + (
                UNIFORM_RESOLUTION_SUMMARY
                if args.max_zoom == DEFAULT_MAX_ZOOM
                else f"Yemen mesh through z{args.max_zoom}"
            )
        )
        return 0

    try:
        return build(
            args.max_zoom,
            source_root=args.source_cache,
            out_root=args.out_root,
            workers=args.workers,
            cache_size=args.hgt_cache_size,
            reserve_bytes=reserve_bytes,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
