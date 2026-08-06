#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Vectorised EGM96 geoid sampling for Cesium terrain builders.

NASA SRTM HGT samples are orthometric heights (EGM96/MSL), while Cesium's
``heightmap-1.0`` vertices are positioned above the WGS84 ellipsoid.  Terrain
builders must therefore encode ``h_HAE = H_MSL + N``.  This module owns the
shared, deterministic GTX reader used by both the Sanaa and Yemen builders.

Missing, corrupt, non-global, or non-finite geoid data raises immediately;
silently treating ``N`` as zero would recreate a several-metre visual/physics
separation at ground contact.
"""

from __future__ import annotations

import hashlib
import math
import os
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np


DEFAULT_EGM96_GTX_PATH = Path(
    os.environ.get("JIHAD_EGM96_GTX", "/usr/share/proj/egm96_15.gtx")
)


@dataclass(frozen=True)
class GeoidModel:
    lat_origin_deg: float
    lon_origin_deg: float
    lat_step_deg: float
    lon_step_deg: float
    rows: int
    cols: int
    grid_m: np.ndarray
    source_path: Path
    source_sha256: str

    @property
    def resolution_arcmin(self) -> float:
        return self.lat_step_deg * 60.0


@lru_cache(maxsize=2)
def _load_cached(path_text: str, mtime_ns: int, size_bytes: int) -> GeoidModel:
    del mtime_ns, size_bytes
    path = Path(path_text)
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(
            f"EGM96 GTX model unavailable at {path}: {type(exc).__name__}: {exc}"
        ) from exc
    if len(payload) < 40:
        raise RuntimeError(f"EGM96 GTX {path} is truncated ({len(payload)} bytes)")
    try:
        lat0, lon0, dlat, dlon = struct.unpack(">4d", payload[:32])
        rows, cols = struct.unpack(">2i", payload[32:40])
    except struct.error as exc:
        raise RuntimeError(f"invalid EGM96 GTX header in {path}: {exc}") from exc
    if not all(math.isfinite(value) for value in (lat0, lon0, dlat, dlon)):
        raise RuntimeError(f"non-finite EGM96 GTX header in {path}")
    if dlat <= 0.0 or dlon <= 0.0 or rows < 2 or cols < 2:
        raise RuntimeError(
            f"invalid EGM96 GTX geometry in {path}: "
            f"origin=({lat0},{lon0}) step=({dlat},{dlon}) shape=({rows},{cols})"
        )
    if not math.isclose(dlat * (rows - 1), 180.0, abs_tol=1e-9):
        raise RuntimeError(f"EGM96 GTX {path} does not span global latitude")
    if not math.isclose(dlon * cols, 360.0, abs_tol=1e-9):
        raise RuntimeError(f"EGM96 GTX {path} does not span global longitude")
    expected_bytes = 40 + rows * cols * 4
    if len(payload) != expected_bytes:
        raise RuntimeError(
            f"invalid EGM96 GTX byte length {len(payload)}; expected {expected_bytes}"
        )
    grid = np.frombuffer(payload, dtype=">f4", offset=40).reshape((rows, cols))
    if not bool(np.isfinite(grid).all()):
        raise RuntimeError(f"EGM96 GTX {path} contains non-finite samples")
    return GeoidModel(
        lat_origin_deg=lat0,
        lon_origin_deg=lon0,
        lat_step_deg=dlat,
        lon_step_deg=dlon,
        rows=rows,
        cols=cols,
        grid_m=grid,
        source_path=path,
        source_sha256=hashlib.sha256(payload).hexdigest(),
    )


def load_egm96_model(path: Path = DEFAULT_EGM96_GTX_PATH) -> GeoidModel:
    expanded = path.expanduser()
    if not expanded.is_file():
        raise RuntimeError(
            f"EGM96 GTX model is not installed at {expanded}; "
            "set JIHAD_EGM96_GTX to a valid local egm96_15.gtx"
        )
    stat = expanded.stat()
    return _load_cached(str(expanded), stat.st_mtime_ns, stat.st_size)


def sample_geoid_undulation_grid_m(
    latitudes_deg: np.ndarray,
    longitudes_deg: np.ndarray,
    *,
    model: GeoidModel | None = None,
) -> np.ndarray:
    """Bilinearly sample EGM96 ``N`` for matching latitude/longitude grids."""

    latitudes = np.asarray(latitudes_deg, dtype=np.float64)
    longitudes = np.asarray(longitudes_deg, dtype=np.float64)
    if latitudes.shape != longitudes.shape:
        raise ValueError("latitude/longitude geoid grids must have matching shapes")
    if not bool(np.isfinite(latitudes).all() and np.isfinite(longitudes).all()):
        raise ValueError("latitude/longitude geoid grids must be finite")
    if bool(np.any((latitudes < -90.0) | (latitudes > 90.0))):
        raise ValueError("geoid latitude must lie within [-90, 90] degrees")
    if bool(np.any((longitudes < -180.0) | (longitudes > 180.0))):
        raise ValueError("geoid longitude must lie within [-180, 180] degrees")

    active = model or load_egm96_model()
    row_f = (latitudes - active.lat_origin_deg) / active.lat_step_deg
    row0 = np.floor(row_f).astype(np.int32)
    row0 = np.clip(row0, 0, active.rows - 1)
    row1 = np.minimum(row0 + 1, active.rows - 1)
    delta_row = row_f - row0

    width_deg = active.lon_step_deg * active.cols
    lon_offset = np.mod(longitudes - active.lon_origin_deg, width_deg)
    col_f = lon_offset / active.lon_step_deg
    col_floor = np.floor(col_f)
    col0 = col_floor.astype(np.int32) % active.cols
    col1 = (col0 + 1) % active.cols
    delta_col = col_f - col_floor

    v00 = active.grid_m[row0, col0].astype(np.float64, copy=False)
    v01 = active.grid_m[row0, col1].astype(np.float64, copy=False)
    v10 = active.grid_m[row1, col0].astype(np.float64, copy=False)
    v11 = active.grid_m[row1, col1].astype(np.float64, copy=False)
    result = (
        v00 * (1.0 - delta_row) * (1.0 - delta_col)
        + v01 * (1.0 - delta_row) * delta_col
        + v10 * delta_row * (1.0 - delta_col)
        + v11 * delta_row * delta_col
    )
    if not bool(np.isfinite(result).all()):
        raise RuntimeError("EGM96 interpolation produced a non-finite undulation")
    return result


def convert_msl_grid_to_hae_m(
    heights_msl_m: np.ndarray,
    latitudes_deg: np.ndarray,
    longitudes_deg: np.ndarray,
    coverage_mask: np.ndarray,
    *,
    model: GeoidModel | None = None,
) -> np.ndarray:
    """Convert real SRTM samples to HAE while preserving ellipsoid fill pixels."""

    heights = np.asarray(heights_msl_m, dtype=np.float64)
    mask = np.asarray(coverage_mask, dtype=bool)
    if heights.shape != latitudes_deg.shape or heights.shape != longitudes_deg.shape:
        raise ValueError("height/latitude/longitude grids must have matching shapes")
    if mask.shape != heights.shape:
        raise ValueError("terrain coverage mask must match the height grid")
    if not bool(np.isfinite(heights).all()):
        raise ValueError("MSL terrain grid must be finite")
    undulation = sample_geoid_undulation_grid_m(
        latitudes_deg, longitudes_deg, model=model
    )
    return heights + np.where(mask, undulation, 0.0)

