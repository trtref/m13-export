"""Ground-lock persistence rejects stale or non-authoritative elevation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.elevation import lookup_elevation
from m13_py.server.missions import AreaTargetSpec, StationaryTargetSpec

_LAT = 16.8241664
_LON = 41.9783172
_SAMPLE = lookup_elevation(_LAT, _LON)


def _provenance(**updates):
    value = {
        "source": _SAMPLE.source,
        "sourceTile": _SAMPLE.source_tile,
        "sourceSha256": _SAMPLE.source_sha256,
        "datum": "msl",
        "resolutionArcsec": 1.0,
        "resolutionM": 30.9,
        "authoritative": True,
        "sampledLatDeg": _LAT,
        "sampledLonDeg": _LON,
        "sampledHeightM": _SAMPLE.height_m,
    }
    value.update(updates)
    return value


def _target(**updates):
    value = {
        "type": "stationary",
        "lat_deg": _LAT,
        "lon_deg": _LON,
        "alt_m": _SAMPLE.height_m,
        "altitudeMode": "ground",
        "elevationProvenance": _provenance(),
        "facility": "",
        "radius_m": 5.0,
        "cep_m": 5.0,
        "tot_s": None,
    }
    value.update(updates)
    return value


def test_authoritative_ground_sample_is_revalidated_and_accepted() -> None:
    model = StationaryTargetSpec.model_validate(_target())
    assert model.altitude_mode == "ground"


def test_non_authoritative_sample_cannot_be_persisted_as_ground() -> None:
    with pytest.raises(ValidationError, match="must be authoritative"):
        StationaryTargetSpec.model_validate(
            _target(elevationProvenance=_provenance(authoritative=False))
        )


def test_stale_coordinate_or_height_is_rejected() -> None:
    with pytest.raises(ValidationError, match="latitude is stale"):
        StationaryTargetSpec.model_validate(_target(lat_deg=16.9))
    with pytest.raises(ValidationError, match="differs"):
        StationaryTargetSpec.model_validate(_target(alt_m=100.0))


def test_absolute_altitude_cannot_launder_terrain_provenance() -> None:
    with pytest.raises(ValidationError, match="must not carry"):
        StationaryTargetSpec.model_validate(_target(altitudeMode="absolute"))


def test_forged_dem_checksum_is_rejected() -> None:
    with pytest.raises(ValidationError, match="checksum is stale"):
        StationaryTargetSpec.model_validate(
            _target(elevationProvenance=_provenance(sourceSha256="0" * 64))
        )


def test_area_circle_ground_altitude_is_bound_to_same_dem_contract() -> None:
    model = AreaTargetSpec.model_validate(
        {
            "type": "area",
            "shape": "circle",
            "geometry": [_LAT, _LON, 250.0],
            "centerAltM": _SAMPLE.height_m,
            "altitudeMode": "ground",
            "elevationProvenance": _provenance(),
        }
    )
    assert model.center_alt_m == pytest.approx(_SAMPLE.height_m)
