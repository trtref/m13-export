# SPDX-License-Identifier: Apache-2.0
"""Coverage, format, resume and safety tests for Yemen terrain prefetch."""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "download_yemen_terrain.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("download_yemen_terrain", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


terrain = _load_tool()


def _write_source(
    root: Path,
    key: tuple[int, int],
    grid: np.ndarray,
) -> Path:
    path = terrain.source_path(root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = np.asarray(grid, dtype=">i2").tobytes(order="C")
    path.write_bytes(gzip.compress(payload, mtime=0))
    return path


class _ConstantMosaic:
    def __init__(self, value_m: float) -> None:
        self.value_m = value_m

    def sample_grid(self, latitudes_deg: np.ndarray, longitudes_deg: np.ndarray) -> np.ndarray:
        assert latitudes_deg.shape == longitudes_deg.shape
        return np.full(latitudes_deg.shape, self.value_m, dtype=np.float64)

    def coverage_mask(
        self, latitudes_deg: np.ndarray, longitudes_deg: np.ndarray
    ) -> np.ndarray:
        assert latitudes_deg.shape == longitudes_deg.shape
        return np.ones(latitudes_deg.shape, dtype=bool)


def _constant_geoid_model(undulation_m: float):
    return terrain.GeoidModel(
        lat_origin_deg=-90.0,
        lon_origin_deg=-180.0,
        lat_step_deg=180.0,
        lon_step_deg=180.0,
        rows=2,
        cols=2,
        grid_m=np.full((2, 2), undulation_m, dtype=np.float64),
        source_path=Path("/fixture/egm96.gtx"),
        source_sha256="a" * 64,
    )


def test_default_coverage_is_uniform_full_yemen_through_z12() -> None:
    sources = terrain.source_tiles_for_rectangles()
    assert len(sources) == 91
    assert sources[0] == (12, 42)
    assert sources[-1] == (18, 54)
    assert (15, 44) in sources

    levels = terrain.terrain_tiles_by_level(terrain.DEFAULT_MAX_ZOOM)
    assert len(levels[12]) == 47_520
    assert sum(len(tiles) for tiles in levels.values()) == 63_781
    assert levels[12] == terrain.coverage_tiles_xyz(12, terrain.YEMEN_COVERAGE)

    detail_x, detail_y = next(iter(levels[12]))
    assert terrain.child_mask(detail_x // 2, detail_y // 2, 11, levels) != 0

    layer = terrain.build_layer_document(levels, 12)
    assert layer["bounds"] == [42.0, 12.0, 55.0, 19.0]
    assert layer["format"] == "heightmap-1.0"
    assert layer["heightDatum"] == "WGS84/HAE"
    assert layer["sourceHeightDatum"] == "EGM96/MSL"
    assert layer["sourceDataset"] == terrain.MAPZEN_TERRAIN_SOURCE_DATASET
    assert layer["sourceElevationPolicy"] == terrain.SEA_SURFACE_NORMALIZATION_POLICY
    assert layer["buildPolicyId"] == terrain.TERRAIN_BUILD_POLICY_ID
    assert "Mapzen Terrain Tiles" in layer["attribution"]
    assert "normalized to 0 m EGM96/MSL" in layer["attribution"]
    assert layer["scheme"] == "tms"
    assert len(layer["available"]) == 13
    assert layer["available"][12] == terrain.available_ranges(levels[12], 12)


def test_manifest_discloses_uniform_country_resolution(tmp_path: Path) -> None:
    levels = terrain.terrain_tiles_by_level(12)
    manifest = terrain.build_manifest_document(
        status="complete",
        max_zoom=12,
        levels=levels,
        source_root=tmp_path / "sources",
        out_root=tmp_path / "output",
    )
    assert manifest["expectedSourceTiles"] == 91
    assert manifest["expectedTerrainTiles"] == 63_781
    assert manifest["fullYemenMaxZoom"] == 12
    assert manifest["schemaVersion"] == terrain.BUILD_MANIFEST_SCHEMA_VERSION
    assert manifest["buildPolicyId"] == terrain.TERRAIN_BUILD_POLICY_ID
    assert manifest["sourceDataset"] == terrain.MAPZEN_TERRAIN_SOURCE_DATASET
    assert manifest["sourceElevationPolicy"] == terrain.SEA_SURFACE_NORMALIZATION_POLICY
    assert manifest["resolutionSummary"] == terrain.UNIFORM_RESOLUTION_SUMMARY
    assert "detailCoverageRectangles" not in manifest


def test_decode_and_vectorised_sampling_preserve_hgt_orientation(
    tmp_path: Path,
) -> None:
    grid = np.array(
        [[100, 101, 102], [200, 201, 202], [300, 301, 302]],
        dtype=np.int16,
    )
    rectangle = terrain.CoverageRectangle("unit", 0.0, 0.0, 1.0, 1.0)
    _write_source(tmp_path, (0, 0), grid)
    mosaic = terrain.SrtmMosaic(tmp_path, (rectangle,), samples=3, cache_size=1)

    latitudes = np.array([[1.0, 0.5], [0.0, 0.75]])
    longitudes = np.array([[0.0, 0.5], [1.0, 0.25]])
    sampled = mosaic.sample_grid(latitudes, longitudes)

    assert sampled[0, 0] == pytest.approx(100.0)
    assert sampled[0, 1] == 201
    assert sampled[1, 0] == 302
    assert sampled[1, 1] == pytest.approx(150.5)
    assert mosaic._load_cached.cache_info().misses == 1
    mosaic.sample_grid(latitudes, longitudes)
    assert mosaic._load_cached.cache_info().hits == 1


def test_vectorised_sampling_renormalises_void_corners(tmp_path: Path) -> None:
    grid = np.array(
        [
            [terrain.SRTM_VOID, 20, 0],
            [30, 40, 0],
            [0, 0, 0],
        ],
        dtype=np.int16,
    )
    rectangle = terrain.CoverageRectangle("unit", 0.0, 0.0, 1.0, 1.0)
    _write_source(tmp_path, (0, 0), grid)
    mosaic = terrain.SrtmMosaic(tmp_path, (rectangle,), samples=3)
    sampled = mosaic.sample_grid(np.array([[0.75]]), np.array([[0.25]]))
    assert sampled[0, 0] == pytest.approx(30.0)


def test_mapzen_negative_bathymetry_is_normalized_before_hae_conversion() -> None:
    sampled_msl_m = np.array([[-1639.0, -0.2, 0.0, 127.25]], dtype=np.float64)
    normalized_msl_m = terrain.normalize_mapzen_bathymetry_to_sea_surface_msl(sampled_msl_m)

    assert normalized_msl_m.tolist() == [[0.0, 0.0, 0.0, 127.25]]
    converted_hae_m = terrain.convert_msl_grid_to_hae_m(
        normalized_msl_m,
        np.full(sampled_msl_m.shape, 13.0),
        np.full(sampled_msl_m.shape, 47.0),
        np.ones(sampled_msl_m.shape, dtype=bool),
        model=_constant_geoid_model(-24.0),
    )
    assert converted_hae_m == pytest.approx(np.array([[-24.0, -24.0, -24.0, 103.25]]))


def test_mapzen_normalization_preserves_non_negative_land_bytes() -> None:
    land_msl_m = np.array(
        [[0.0, 0.2, 127.25, 2250.0, 32767.0]],
        dtype=np.float64,
    )
    normalized_msl_m = terrain.normalize_mapzen_bathymetry_to_sea_surface_msl(land_msl_m)

    assert normalized_msl_m.dtype == land_msl_m.dtype
    assert normalized_msl_m.tobytes(order="C") == land_msl_m.tobytes(order="C")


def test_sampling_snaps_floating_degree_edges_to_installed_sources(
    tmp_path: Path,
) -> None:
    grid = np.array(
        [[100, 101, 102], [200, 201, 202], [300, 301, 302]],
        dtype=np.int16,
    )
    rectangle = terrain.CoverageRectangle("edge", 42.0, 18.0, 43.0, 19.0)
    _write_source(tmp_path, (18, 42), grid)
    mosaic = terrain.SrtmMosaic(tmp_path, (rectangle,), samples=3)

    # Tile rectangle math may place the west endpoint just above and the north
    # endpoint just below their integers. It must still select N18E042.
    sampled = mosaic.sample_grid(
        np.array([[19.0 - 1e-14]]),
        np.array([[42.0 + 1e-14]]),
    )
    assert sampled[0, 0] == pytest.approx(100.0)


def test_heightmap_tile_encoding_is_little_endian_and_fixed_size() -> None:
    level = 13
    count_x, count_y = terrain.geographic_tile_counts(level)
    x = int((44.5 + 180.0) / 360.0 * count_x)
    y_xyz = int((90.0 - 15.5) / 180.0 * count_y)
    levels = {level: {(x, y_xyz)}}

    tile = terrain.build_terrain_tile(
        _ConstantMosaic(2250.0),
        x,
        y_xyz,
        level,
        levels,
        geoid_model=_constant_geoid_model(-5.0),
    )

    assert len(tile) == terrain.TERRAIN_TILE_BYTES
    heights = np.frombuffer(tile[:-2], dtype="<u2")
    centre = int(heights[(terrain.HEIGHTMAP_SAMPLES**2) // 2])
    assert centre * terrain.HEIGHT_SCALE_M + terrain.HEIGHT_OFFSET_M == 2245.0
    assert tile[-2] == 0
    assert tile[-1] == 0


def test_encoded_ocean_is_geoid_relative_hae_not_negative_offset_clip() -> None:
    levels = {0: {(0, 0)}}
    tile = terrain.build_terrain_tile(
        _ConstantMosaic(-1639.0),
        0,
        0,
        0,
        levels,
        geoid_model=_constant_geoid_model(-24.0),
    )

    encoded_heights = np.frombuffer(tile[:-2], dtype="<u2")
    decoded_heights_hae_m = (
        encoded_heights.astype(np.float64) * terrain.HEIGHT_SCALE_M + terrain.HEIGHT_OFFSET_M
    )
    assert np.all(decoded_heights_hae_m == -24.0)
    assert np.all(decoded_heights_hae_m > terrain.HEIGHT_OFFSET_M)


class _Response:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


def test_source_download_is_validated_atomic_and_resumable(tmp_path: Path) -> None:
    grid = np.arange(9, dtype=">i2").reshape((3, 3))
    payload = gzip.compress(grid.tobytes(order="C"), mtime=0)
    calls = 0

    def opener(_request, timeout: int):
        nonlocal calls
        calls += 1
        assert timeout == 60
        return _Response(payload)

    status, size, digest = terrain.download_source(
        (15, 44), source_root=tmp_path, samples=3, opener=opener
    )
    path = terrain.source_path(tmp_path, (15, 44))
    assert status == "download"
    assert size == len(payload)
    assert len(digest) == 64
    assert calls == 1
    assert path.is_file()
    assert not path.with_suffix(path.suffix + ".part").exists()

    status, _, digest_again = terrain.download_source(
        (15, 44),
        source_root=tmp_path,
        samples=3,
        opener=lambda *_args, **_kwargs: pytest.fail("resume performed network I/O"),
    )
    assert status == "skip"
    assert digest_again == digest

    path.write_bytes(b"broken")
    with pytest.raises(ValueError, match="invalid gzip source"):
        terrain.download_source((15, 44), source_root=tmp_path, samples=3, opener=opener)
    assert calls == 1


def test_terrain_build_skips_valid_tiles_and_rewrites_bad_tiles(
    tmp_path: Path,
) -> None:
    levels = {0: {(0, 0), (1, 0)}}
    first = terrain.terrain_tile_path(tmp_path, 0, 0, 0)
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_bytes(bytes(terrain.TERRAIN_TILE_BYTES))
    second = terrain.terrain_tile_path(tmp_path, 0, 1, 0)
    second.parent.mkdir(parents=True, exist_ok=True)
    second.write_bytes(b"partial")

    stats = terrain.build_terrain_tiles(
        _ConstantMosaic(100.0), levels, out_root=tmp_path, workers=2
    )
    assert stats == terrain.BuildStats(written=1, skipped=1)
    assert second.stat().st_size == terrain.TERRAIN_TILE_BYTES
    assert not second.with_suffix(second.suffix + ".part").exists()

    stats = terrain.build_terrain_tiles(_ConstantMosaic(100.0), levels, out_root=tmp_path)
    assert stats == terrain.BuildStats(written=0, skipped=2)


def test_interrupted_hae_build_resumes_from_deterministic_manifest_prefix(
    tmp_path: Path,
) -> None:
    levels = {1: {(0, 0), (1, 0), (2, 0)}}
    ordered = list(terrain.iter_expected_tiles(levels, tmp_path))
    prefix_payloads = [bytes([17]) * terrain.TERRAIN_TILE_BYTES,
                       bytes([23]) * terrain.TERRAIN_TILE_BYTES]
    for item, payload in zip(ordered[:2], prefix_payloads):
        path = item[3]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    legacy_path = ordered[2][3]
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_bytes(bytes(terrain.TERRAIN_TILE_BYTES))

    stats = terrain.build_terrain_tiles(
        _ConstantMosaic(100.0),
        levels,
        out_root=tmp_path,
        workers=2,
        force_rebuild=True,
        trusted_hae_prefix_tiles=2,
    )

    assert stats == terrain.BuildStats(written=1, skipped=2)
    assert ordered[0][3].read_bytes() == prefix_payloads[0]
    assert ordered[1][3].read_bytes() == prefix_payloads[1]
    assert legacy_path.read_bytes() != bytes(terrain.TERRAIN_TILE_BYTES)


def test_legacy_manifest_identity_cannot_authorize_tile_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rectangle = terrain.CoverageRectangle("unit", 0.0, 0.0, 1.0, 1.0)
    levels = terrain.terrain_tiles_by_level(0, (rectangle,))
    out_root = tmp_path / "output"
    source_root = tmp_path / "sources"
    legacy_payload = bytes(terrain.TERRAIN_TILE_BYTES)
    for _, _, _, path in terrain.iter_expected_tiles(levels, out_root):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(legacy_payload)
    legacy_manifest = terrain.build_manifest_document(
        status="complete",
        max_zoom=0,
        levels=levels,
        source_root=source_root,
        out_root=out_root,
        rectangles=(rectangle,),
    )
    legacy_manifest["schemaVersion"] = terrain.BUILD_MANIFEST_SCHEMA_VERSION - 1
    legacy_manifest.pop("buildPolicyId")
    terrain._atomic_json(out_root / terrain.MANIFEST_NAME, legacy_manifest)

    resume_state = terrain.cache_resume_state(
        legacy_manifest,
        expected_terrain_tiles=2,
    )
    assert resume_state == terrain.CacheResumeState(False, 0)

    monkeypatch.setattr(terrain, "disk_requirements", lambda *_args, **_kwargs: ())
    monkeypatch.setattr(terrain, "download_sources", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        terrain,
        "SrtmMosaic",
        lambda *_args, **_kwargs: _ConstantMosaic(100.0),
    )
    assert (
        terrain.build(
            0,
            source_root=source_root,
            out_root=out_root,
            workers=1,
            reserve_bytes=0,
            rectangles=(rectangle,),
        )
        == 0
    )

    rebuilt_payloads = [
        path.read_bytes() for _, _, _, path in terrain.iter_expected_tiles(levels, out_root)
    ]
    assert all(payload != legacy_payload for payload in rebuilt_payloads)
    rebuilt_manifest = json.loads((out_root / terrain.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert rebuilt_manifest["tilesWrittenThisRun"] == 2
    assert rebuilt_manifest["tilesSkippedThisRun"] == 0
    assert rebuilt_manifest["schemaVersion"] == terrain.BUILD_MANIFEST_SCHEMA_VERSION
    assert rebuilt_manifest["buildPolicyId"] == terrain.TERRAIN_BUILD_POLICY_ID


def test_complete_fixture_passes_check_and_corruption_fails(
    tmp_path: Path,
) -> None:
    rectangle = terrain.CoverageRectangle("unit", 0.0, 0.0, 1.0, 1.0)
    source_root = tmp_path / "sources"
    out_root = tmp_path / "output"
    _write_source(source_root, (0, 0), np.full((3, 3), 50, dtype=np.int16))
    levels = terrain.terrain_tiles_by_level(0, (rectangle,))
    stats = terrain.build_terrain_tiles(_ConstantMosaic(50.0), levels, out_root=out_root)
    terrain._atomic_json(
        out_root / terrain.LAYER_NAME,
        terrain.build_layer_document(levels, 0, (rectangle,)),
    )
    terrain._atomic_json(
        out_root / terrain.MANIFEST_NAME,
        terrain.build_manifest_document(
            status="complete",
            max_zoom=0,
            levels=levels,
            source_root=source_root,
            out_root=out_root,
            stats=stats,
            rectangles=(rectangle,),
        ),
    )

    assert (
        terrain.check_cache(
            0,
            source_root=source_root,
            out_root=out_root,
            rectangles=(rectangle,),
            samples=3,
        )
        == []
    )

    terrain.terrain_tile_path(out_root, 0, 1, 0).write_bytes(b"bad")
    assert terrain.check_cache(
        0,
        source_root=source_root,
        out_root=out_root,
        rectangles=(rectangle,),
        samples=3,
    ) == ["invalid terrain tile sizes: 1"]


def test_disk_preflight_fails_loudly() -> None:
    requirement = terrain.DiskRequirement(
        path=Path("/tmp"), device=1, free_bytes=99, required_bytes=100
    )
    with pytest.raises(RuntimeError, match="insufficient disk space"):
        terrain.enforce_disk_preflight((requirement,))


def test_dry_run_estimate_does_not_create_cache(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source_root = tmp_path / "missing-sources"
    out_root = tmp_path / "missing-output"
    terrain.print_estimate(
        0,
        source_root=source_root,
        out_root=out_root,
        reserve_bytes=0,
    )
    output = capsys.readouterr().out
    assert "91 HGT gzip" in output
    assert "z0: 2 tiles" in output
    assert not source_root.exists()
    assert not out_root.exists()


def test_manifest_and_layer_json_writes_leave_no_partial_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "layer.json"
    terrain._atomic_json(path, {"format": "heightmap-1.0"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"format": "heightmap-1.0"}
    assert not path.with_suffix(".json.part").exists()
