# SPDX-License-Identifier: Apache-2.0
"""Authoritative elevation contract, global SRTM routing, and EGM96 datum tests."""

from __future__ import annotations

import gzip
import importlib.util
import struct
import sys
from pathlib import Path

import numpy as np
import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "py_glue" / "m13_py" / "server" / "elevation.py"
TARGET_LAT_DEG = 16.824166418974475
TARGET_LON_DEG = 41.97831717640871


def _load_module():
    spec = importlib.util.spec_from_file_location("elevation_datum_under_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


elevation = _load_module()


def _install_small_srtm(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    values,
    *,
    tile_name: str = "N16E041",
) -> Path:
    root = tmp_path / "global-srtm"
    path = root / tile_name[:3] / f"{tile_name}.hgt.gz"
    path.parent.mkdir(parents=True)
    raw = np.asarray(values, dtype=">i2").reshape((3, 3)).tobytes()
    path.write_bytes(gzip.compress(raw, mtime=0))
    monkeypatch.setattr(elevation, "_GLOBAL_SRTM_ROOT", root)
    monkeypatch.setattr(elevation, "_YEMEN_SRTM_ROOT", tmp_path / "no-yemen")
    monkeypatch.setattr(elevation, "_LOCAL_SRTM_FILE", tmp_path / "no-sanaa.hgt.gz")
    monkeypatch.setattr(elevation, "_SRTM_SAMPLES", 3)
    monkeypatch.setattr(elevation, "_SRTM_EXPECTED_BYTES", 18)
    monkeypatch.delenv("JIHAD_SRTM_ROOTS", raising=False)
    elevation._load_srtm_tile_cached.cache_clear()
    return path


def _write_gtx(
    path: Path,
    values,
    *,
    lat_origin_deg: float = -90.0,
    lon_origin_deg: float = -180.0,
    lat_step_deg: float = 90.0,
    lon_step_deg: float = 90.0,
) -> Path:
    grid = np.asarray(values, dtype=">f4")
    rows, cols = grid.shape
    header = struct.pack(
        ">4d2i",
        lat_origin_deg,
        lon_origin_deg,
        lat_step_deg,
        lon_step_deg,
        rows,
        cols,
    )
    path.write_bytes(header + grid.tobytes())
    return path


def _install_constant_geoid(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    undulation_m: float,
) -> Path:
    path = _write_gtx(
        tmp_path / "egm96_fixture.gtx",
        np.full((3, 4), undulation_m, dtype=np.float32),
    )
    monkeypatch.setattr(elevation, "_EGM96_GTX_FILE", path)
    elevation._load_gtx_cached.cache_clear()
    return path


def test_reported_target_routes_to_global_n16e041_and_preserves_negative_height(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The reported point is west of Yemen cache; it must use N16E041, not synthetic."""

    _install_small_srtm(monkeypatch, tmp_path, [-2] * 9)

    result = elevation.lookup_elevation(TARGET_LAT_DEG, TARGET_LON_DEG)

    assert elevation.srtm_tile_name(TARGET_LAT_DEG, TARGET_LON_DEG) == "N16E041"
    assert result.height_m == pytest.approx(-2.0)
    assert result.datum == elevation.VerticalDatum.EGM96_MSL
    assert result.source == "nasa_srtm1_global_cache"
    assert result.source_tile == "N16E041"
    assert result.resolution_arcsec == pytest.approx(1800.0)
    assert result.resolution_m > 0.0
    assert result.authoritative is True
    assert len(result.source_sha256) == 64
    assert result.source_uri.endswith("/N16/N16E041.hgt.gz")
    assert result.to_dict()["datum"] == "egm96_msl"


def test_missing_tile_fails_loud_without_synthetic_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(elevation, "_GLOBAL_SRTM_ROOT", tmp_path / "no-global")
    monkeypatch.setattr(elevation, "_YEMEN_SRTM_ROOT", tmp_path / "no-yemen")
    monkeypatch.setattr(elevation, "_LOCAL_SRTM_FILE", tmp_path / "no-sanaa.hgt.gz")
    monkeypatch.delenv("JIHAD_SRTM_ROOTS", raising=False)

    with pytest.raises(elevation.ElevationUnavailableError) as exc_info:
        elevation.lookup_elevation(TARGET_LAT_DEG, TARGET_LON_DEG)

    exc = exc_info.value
    assert exc.tile_name == "N16E041"
    assert exc.searched_paths
    assert "Synthetic terrain is never substituted" in str(exc)


def test_all_void_neighbourhood_fails_loud(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_small_srtm(monkeypatch, tmp_path, [elevation._SRTM_VOID] * 9)

    with pytest.raises(elevation.ElevationUnavailableError, match="only void samples"):
        elevation.lookup_elevation(TARGET_LAT_DEG, TARGET_LON_DEG)


def test_msl_hae_conversion_uses_gtx_and_round_trips(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_constant_geoid(monkeypatch, tmp_path, undulation_m=-4.0)

    geoid = elevation.sample_geoid_undulation(TARGET_LAT_DEG, TARGET_LON_DEG)
    assert geoid.undulation_m == pytest.approx(-4.0)
    assert geoid.source == "egm96_15min_gtx"
    assert geoid.resolution_arcmin == pytest.approx(5400.0)
    assert geoid.authoritative is True
    assert len(geoid.source_sha256) == 64

    hae = elevation.msl_to_hae_m(TARGET_LAT_DEG, TARGET_LON_DEG, 100.0)
    assert hae == pytest.approx(96.0)
    assert elevation.hae_to_msl_m(TARGET_LAT_DEG, TARGET_LON_DEG, hae) == pytest.approx(100.0)

    conversion = elevation.convert_vertical_datum(
        TARGET_LAT_DEG,
        TARGET_LON_DEG,
        100.0,
        input_datum=elevation.VerticalDatum.EGM96_MSL,
        output_datum=elevation.VerticalDatum.WGS84_HAE,
    )
    assert conversion.geoid_undulation_m == pytest.approx(-4.0)
    assert conversion.to_dict()["input_datum"] == "egm96_msl"
    assert conversion.to_dict()["output_datum"] == "wgs84_hae"


def test_structured_hae_elevation_carries_both_terrain_and_geoid_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_small_srtm(monkeypatch, tmp_path, [-2] * 9)
    _install_constant_geoid(monkeypatch, tmp_path, undulation_m=-4.0)

    result = elevation.lookup_elevation(
        TARGET_LAT_DEG,
        TARGET_LON_DEG,
        datum=elevation.VerticalDatum.WGS84_HAE,
    )

    assert result.height_m == pytest.approx(-6.0)
    assert result.datum == elevation.VerticalDatum.WGS84_HAE
    assert result.geoid_undulation_m == pytest.approx(-4.0)
    assert result.geoid_source == "egm96_15min_gtx"
    assert result.geoid_source_sha256 is not None
    assert len(result.geoid_source_sha256) == 64


def test_missing_and_corrupt_gtx_fail_loud(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.gtx"
    monkeypatch.setattr(elevation, "_EGM96_GTX_FILE", missing)
    elevation._load_gtx_cached.cache_clear()
    with pytest.raises(elevation.GeoidModelUnavailableError, match="not installed"):
        elevation.geoid_undulation_m(TARGET_LAT_DEG, TARGET_LON_DEG)

    corrupt = tmp_path / "corrupt.gtx"
    corrupt.write_bytes(b"short")
    monkeypatch.setattr(elevation, "_EGM96_GTX_FILE", corrupt)
    elevation._load_gtx_cached.cache_clear()
    with pytest.raises(elevation.GeoidModelCorruptError, match="truncated"):
        elevation.geoid_undulation_m(TARGET_LAT_DEG, TARGET_LON_DEG)


def test_installed_proj_egm96_reference_at_reported_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Frozen cross-check against the local PROJ 8.2.1 egm96_15.gtx asset."""

    path = Path("/usr/share/proj/egm96_15.gtx")
    if not path.is_file():
        pytest.skip("system PROJ egm96_15.gtx is not installed")
    monkeypatch.setattr(elevation, "_EGM96_GTX_FILE", path)
    elevation._load_gtx_cached.cache_clear()

    sample = elevation.sample_geoid_undulation(TARGET_LAT_DEG, TARGET_LON_DEG)

    assert sample.undulation_m == pytest.approx(-3.9441473351504985, abs=1e-9)
    assert sample.resolution_arcmin == pytest.approx(15.0)
    assert sample.source_sha256 == (
        "c02a6eb70a7a78efebe5adf3ade626eb75390e170bb8b3f36136a2c28f5326a0"
    )


def test_installed_nasa_srtm_reference_at_reported_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline integration check for the explicitly prefetched Skadi N16E041 tile."""

    path = (
        elevation._GLOBAL_SRTM_ROOT
        / "N16"
        / "N16E041.hgt.gz"
    )
    if not path.is_file():
        pytest.skip("N16E041 has not been prefetched into the global SRTM cache")
    monkeypatch.delenv("JIHAD_SRTM_ROOTS", raising=False)
    elevation._load_srtm_tile_cached.cache_clear()

    result = elevation.lookup_elevation(TARGET_LAT_DEG, TARGET_LON_DEG)

    assert result.height_m == pytest.approx(-1.9418350713513064, abs=1e-9)
    assert result.source_tile == "N16E041"
    assert result.resolution_arcsec == pytest.approx(1.0)
    assert result.source_sha256 == (
        "61c51015ef22095d1853e23c2d1e68ace8205a711e8a98700b303907bbc73308"
    )


def test_prefetch_places_required_tile_in_global_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    raw = np.asarray([-2] * 9, dtype=">i2").reshape((3, 3)).tobytes()
    compressed = gzip.compress(raw, mtime=0)

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self):
            return compressed

    requested_urls: list[str] = []

    def _urlopen(request, timeout):
        requested_urls.append(request.full_url)
        assert timeout == pytest.approx(5.0)
        return _Response()

    monkeypatch.setattr(elevation.urllib.request, "urlopen", _urlopen)
    monkeypatch.setattr(elevation, "_SRTM_SAMPLES", 3)
    monkeypatch.setattr(elevation, "_SRTM_EXPECTED_BYTES", 18)
    elevation._load_srtm_tile_cached.cache_clear()
    root = tmp_path / "download-cache"

    path = elevation.cache_srtm_tile(
        TARGET_LAT_DEG,
        TARGET_LON_DEG,
        destination_root=root,
        timeout_s=5.0,
    )

    assert path == root / "N16" / "N16E041.hgt.gz"
    assert path.is_file()
    assert requested_urls == [
        "https://s3.amazonaws.com/elevation-tiles-prod/skadi/N16/N16E041.hgt.gz"
    ]
    assert gzip.decompress(path.read_bytes()) == raw

    monkeypatch.setattr(elevation, "_GLOBAL_SRTM_ROOT", root)
    monkeypatch.setattr(elevation, "_YEMEN_SRTM_ROOT", tmp_path / "no-yemen")
    monkeypatch.setattr(elevation, "_LOCAL_SRTM_FILE", tmp_path / "no-sanaa.hgt.gz")
    result = elevation.lookup_elevation(TARGET_LAT_DEG, TARGET_LON_DEG)
    assert result.height_m == pytest.approx(-2.0)
    assert result.source == "nasa_srtm1_global_cache"
    assert result.authoritative is True
