# SPDX-License-Identifier: Apache-2.0
"""The elevation endpoint and Cesium terrain must sample one SRTM truth."""

from __future__ import annotations

import gzip
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "py_glue" / "m13_py" / "server" / "elevation.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("elevation_srtm_under_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


elevation = _load_module()


def _install_small_hgt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, values) -> Path:
    path = tmp_path / "N00E000.hgt.gz"
    payload = np.asarray(values, dtype=">i2").reshape((3, 3)).tobytes()
    path.write_bytes(gzip.compress(payload, mtime=0))
    monkeypatch.setattr(elevation, "_LOCAL_SRTM_FILE", path)
    monkeypatch.setattr(elevation, "_SRTM_SAMPLES", 3)
    monkeypatch.setattr(elevation, "_SRTM_EXPECTED_BYTES", 18)
    monkeypatch.setattr(elevation, "_SRTM_SOUTH_DEG", 0.0)
    monkeypatch.setattr(elevation, "_SRTM_NORTH_DEG", 1.0)
    monkeypatch.setattr(elevation, "_SRTM_WEST_DEG", 0.0)
    monkeypatch.setattr(elevation, "_SRTM_EAST_DEG", 1.0)
    monkeypatch.setattr(elevation, "_local_srtm", None)
    return path


def _install_small_yemen_hgt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    values,
    *,
    name: str = "N15E044",
) -> Path:
    root = tmp_path / "yemen"
    path = root / name[:3] / f"{name}.hgt.gz"
    path.parent.mkdir(parents=True)
    payload = np.asarray(values, dtype=">i2").reshape((3, 3)).tobytes()
    path.write_bytes(gzip.compress(payload, mtime=0))
    monkeypatch.setattr(elevation, "_YEMEN_SRTM_ROOT", root)
    monkeypatch.setattr(elevation, "_SRTM_SAMPLES", 3)
    monkeypatch.setattr(elevation, "_SRTM_EXPECTED_BYTES", 18)
    elevation._load_yemen_hgt_cached.cache_clear()
    return path


def test_local_srtm_orientation_interpolation_and_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_small_hgt(
        monkeypatch,
        tmp_path,
        [100, 101, 102, 200, 201, 202, 300, 301, 302],
    )

    assert elevation._sample_local_srtm(1.0, 0.0) == 100.0
    assert elevation._sample_local_srtm(0.0, 1.0) == 302.0
    assert elevation._sample_local_srtm(0.5, 0.5) == 201.0
    assert elevation.get_elevation_with_source(0.5, 0.5) == (
        201.0,
        "nasa_srtm1_legacy_sanaa_n00e000",
    )


def test_local_srtm_voids_are_renormalised(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_small_hgt(
        monkeypatch,
        tmp_path,
        [elevation._SRTM_VOID, 20, 0, 30, 40, 0, 0, 0, 0],
    )
    assert elevation._sample_local_srtm(0.75, 0.25) == 30.0


def test_corrupt_installed_srtm_fails_loudly_on_every_lookup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = _install_small_hgt(monkeypatch, tmp_path, range(9))
    path.write_bytes(gzip.compress(b"bad", mtime=0))

    for _ in range(2):
        with pytest.raises(
            elevation.TerrainSourceCorruptError,
            match="invalid SRTM HGT byte length",
        ):
            elevation._sample_local_srtm(0.5, 0.5)


def test_yemen_mosaic_orientation_boundary_and_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_small_yemen_hgt(
        monkeypatch,
        tmp_path,
        [100, 101, 102, 200, 201, 202, 300, 301, 302],
    )

    assert elevation._sample_yemen_srtm(15.5, 44.5) == (
        201.0,
        "nasa_srtm1_yemen_n15e044",
    )
    # Exact north/east shared edges resolve to the lower/western installed tile.
    assert elevation._sample_yemen_srtm(16.0, 45.0) == (
        102.0,
        "nasa_srtm1_yemen_n15e044",
    )
    assert elevation.get_elevation_with_source(15.5, 44.5) == (
        201.0,
        "nasa_srtm1_yemen_cache_n15e044",
    )


def test_missing_yemen_source_is_not_negatively_cached(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "late-yemen"
    monkeypatch.setattr(elevation, "_YEMEN_SRTM_ROOT", root)
    monkeypatch.setattr(elevation, "_SRTM_SAMPLES", 3)
    monkeypatch.setattr(elevation, "_SRTM_EXPECTED_BYTES", 18)
    elevation._load_yemen_hgt_cached.cache_clear()

    assert elevation._sample_yemen_srtm(15.5, 44.5) is None
    _install_small_yemen_hgt(
        monkeypatch,
        tmp_path,
        [10, 10, 10, 10, 321, 10, 10, 10, 10],
    )
    assert elevation._sample_yemen_srtm(15.5, 44.5) == (
        321.0,
        "nasa_srtm1_yemen_n15e044",
    )


def test_corrupt_yemen_source_fails_loudly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = _install_small_yemen_hgt(monkeypatch, tmp_path, range(9))
    path.write_bytes(gzip.compress(b"bad", mtime=0))
    elevation._load_yemen_hgt_cached.cache_clear()

    with pytest.raises(
        elevation.TerrainSourceCorruptError,
        match="invalid SRTM HGT byte length",
    ):
        elevation._sample_yemen_srtm(15.5, 44.5)
