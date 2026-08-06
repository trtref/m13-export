# SPDX-License-Identifier: Apache-2.0
"""Deterministic tests for SRTM MSL -> Cesium WGS84 HAE conversion."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from tools.terrain_vertical_datum import (
    GeoidModel,
    convert_msl_grid_to_hae_m,
    sample_geoid_undulation_grid_m,
)


def _model() -> GeoidModel:
    # Global 2x2 fixture: west column N=-10 m, east column N=+10 m.
    return GeoidModel(
        lat_origin_deg=-90.0,
        lon_origin_deg=-180.0,
        lat_step_deg=180.0,
        lon_step_deg=180.0,
        rows=2,
        cols=2,
        grid_m=np.array([[-10.0, 10.0], [-10.0, 10.0]]),
        source_path=Path("/fixture/egm96.gtx"),
        source_sha256="c" * 64,
    )


def test_vectorised_geoid_sampling_and_msl_to_hae_conversion() -> None:
    lat = np.array([[0.0, 0.0]])
    lon = np.array([[-180.0, -90.0]])
    undulation = sample_geoid_undulation_grid_m(lat, lon, model=_model())
    assert np.allclose(undulation, np.array([[-10.0, 0.0]]))

    converted = convert_msl_grid_to_hae_m(
        np.array([[2250.0, 2250.0]]),
        lat,
        lon,
        np.array([[True, False]]),
        model=_model(),
    )
    # The second sample is an ellipsoid fill pixel outside SRTM coverage; it
    # must remain exactly zero-datum rather than acquiring a geoid surface.
    assert np.allclose(converted, np.array([[2240.0, 2250.0]]))


def test_geoid_grid_rejects_nonfinite_coordinates() -> None:
    with pytest.raises(ValueError, match="must be finite"):
        sample_geoid_undulation_grid_m(
            np.array([[float("nan")]]), np.array([[44.0]]), model=_model()
        )
