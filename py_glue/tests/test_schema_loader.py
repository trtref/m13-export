#!/usr/bin/env python3
"""Tests for ``py_glue/m13_py/server/schema_loader.py`` (J-R3.1.2).

Covers SR-SCHEMA-001..007 with one or more dedicated tests each:

| SR              | Tests                                                |
|-----------------|------------------------------------------------------|
| SR-SCHEMA-001   | schema_version_major_must_be_2                       |
|                 | schema_version_missing_rejected                      |
| SR-SCHEMA-002   | missing_meta_id_rejected                             |
|                 | missing_geometry_length_rejected                     |
|                 | empty_stages_rejected                                |
| SR-SCHEMA-003   | duplicate_stage_id_rejected                          |
|                 | single_stage_must_be_named_main                      |
|                 | root_mass_rollup_from_stages                         |
| SR-SCHEMA-004   | invalid_propellant_kind_rejected                     |
|                 | propellant_discriminator_mismatch_rejected           |
|                 | discriminator_solid_happy_path                       |
|                 | discriminator_liquid_happy_path                      |
| SR-SCHEMA-005   | air_launch_requires_altitude_and_carrier_speed       |
|                 | ship_launch_requires_lat_lon                         |
| SR-SCHEMA-006   | seekers_array_supports_multimode                     |
| SR-SCHEMA-007   | rcs_zero_direction_rejected                          |
|                 | rcs_directions_normalised_after_load                 |

Plus end-to-end happy-path tests using temp YAML files and JSON Schema.

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

import math
import sys
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import schema_loader as sl  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _minimal_solid_v2() -> dict:
    """Smallest valid v2 dict — single solid stage, ground launch."""
    return {
        "schema_version": {"major": 2, "minor": 0},
        "meta": {
            "id": "test_rocket",
            "display_name": "Test Rocket",
            "family": "test",
        },
        "geometry": {"length_m": 5.0, "diameter_m": 0.2},
        "stages": [
            {
                "stage_id": "main",
                "propellant": "solid",
                "mass": {
                    "mass_dry_kg": 50.0,
                    "mass_propellant_kg": 30.0,
                },
                "solid": {
                    "thrust_curve_csv": "thrust_curve.csv",
                    "burn_time_s": 5.0,
                    "isp_vacuum_s": 240.0,
                },
            }
        ],
    }


def _multi_stage_liquid_v2() -> dict:
    """Two-stage rocket: solid booster + liquid sustainer."""
    return {
        "schema_version": {"major": 2, "minor": 0},
        "meta": {
            "id": "two_stage_demo",
            "display_name": "Two-Stage Demo",
            "family": "tactical_ballistic_missile",
        },
        "geometry": {"length_m": 8.0, "diameter_m": 0.35},
        "stages": [
            {
                "stage_id": "booster",
                "propellant": "solid",
                "mass": {"mass_dry_kg": 80.0, "mass_propellant_kg": 60.0},
                "solid": {"burn_time_s": 4.0},
            },
            {
                "stage_id": "sustainer",
                "propellant": "liquid",
                "mass": {"mass_dry_kg": 40.0, "mass_propellant_kg": 25.0},
                "liquid": {
                    "chamber_pressure_bar": 25.0,
                    "of_ratio": 2.5,
                    "thrust_nominal_n": 1500.0,
                    "isp_vacuum_s": 280.0,
                },
            },
        ],
    }


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------

class TestHappyPath:
    def test_minimal_solid_validates(self) -> None:
        result = sl.validate_universal_spec_dict(_minimal_solid_v2())
        assert result["meta"]["id"] == "test_rocket"
        assert len(result["stages"]) == 1

    def test_discriminator_solid_happy_path(self) -> None:
        # SR-SCHEMA-004 — solid stage with only `solid:` populated passes.
        sl.validate_universal_spec_dict(_minimal_solid_v2())

    def test_discriminator_liquid_happy_path(self) -> None:
        # SR-SCHEMA-004 — liquid stage with only `liquid:` populated passes.
        data = _minimal_solid_v2()
        data["stages"][0]["propellant"] = "liquid"
        del data["stages"][0]["solid"]
        data["stages"][0]["liquid"] = {
            "chamber_pressure_bar": 20.0,
            "of_ratio": 2.4,
            "thrust_nominal_n": 1000.0,
            "isp_vacuum_s": 260.0,
        }
        sl.validate_universal_spec_dict(data)

    def test_multi_stage_liquid_validates(self) -> None:
        result = sl.validate_universal_spec_dict(_multi_stage_liquid_v2())
        assert [s["stage_id"] for s in result["stages"]] == ["booster", "sustainer"]
        assert result["stages"][0]["propellant"] == "solid"
        assert result["stages"][1]["propellant"] == "liquid"

    def test_seekers_array_supports_multimode(self) -> None:
        # SR-SCHEMA-006 — vector accepts ≥ 2 entries (e.g. IR + RF dual).
        data = _minimal_solid_v2()
        data["seekers"] = [
            {"kind": "ir", "fov_half_angle_deg": 30.0},
            {"kind": "rf_active", "fov_half_angle_deg": 10.0},
        ]
        result = sl.validate_universal_spec_dict(data)
        assert len(result["seekers"]) == 2
        assert result["seekers"][0]["kind"] == "ir"
        assert result["seekers"][1]["kind"] == "rf_active"


# ---------------------------------------------------------------------------
# SR-SCHEMA-001 — schema version
# ---------------------------------------------------------------------------

class TestSchemaVersion:
    def test_schema_version_major_must_be_2(self) -> None:
        data = _minimal_solid_v2()
        data["schema_version"]["major"] = 1
        with pytest.raises(sl.SchemaVersionError, match="schema_version.major"):
            sl.validate_universal_spec_dict(data)

    def test_schema_version_missing_rejected(self) -> None:
        data = _minimal_solid_v2()
        del data["schema_version"]
        with pytest.raises(sl.SchemaVersionError, match="missing"):
            sl.validate_universal_spec_dict(data)

    def test_schema_version_not_a_mapping_rejected(self) -> None:
        data = _minimal_solid_v2()
        data["schema_version"] = "v2.0"  # wrong type
        with pytest.raises(sl.SchemaVersionError, match="not a mapping"):
            sl.validate_universal_spec_dict(data)


# ---------------------------------------------------------------------------
# SR-SCHEMA-002 — required top-level fields (jsonschema layer)
# ---------------------------------------------------------------------------

class TestRequiredFields:
    def test_missing_meta_id_rejected(self) -> None:
        data = _minimal_solid_v2()
        del data["meta"]["id"]
        with pytest.raises(sl.JsonSchemaError, match="meta"):
            sl.validate_universal_spec_dict(data)

    def test_missing_geometry_length_rejected(self) -> None:
        data = _minimal_solid_v2()
        del data["geometry"]["length_m"]
        with pytest.raises(sl.JsonSchemaError, match="geometry"):
            sl.validate_universal_spec_dict(data)

    def test_geometry_zero_diameter_rejected(self) -> None:
        # JSON Schema enforces exclusiveMinimum=0 for diameter_m.
        data = _minimal_solid_v2()
        data["geometry"]["diameter_m"] = 0.0
        with pytest.raises(sl.JsonSchemaError, match="diameter_m"):
            sl.validate_universal_spec_dict(data)

    def test_empty_stages_rejected(self) -> None:
        data = _minimal_solid_v2()
        data["stages"] = []
        with pytest.raises(sl.JsonSchemaError, match="stages"):
            sl.validate_universal_spec_dict(data)


# ---------------------------------------------------------------------------
# SR-SCHEMA-003 — stages ordering + uniqueness + roll-up
# ---------------------------------------------------------------------------

class TestStages:
    def test_duplicate_stage_id_rejected(self) -> None:
        data = _multi_stage_liquid_v2()
        data["stages"][1]["stage_id"] = data["stages"][0]["stage_id"]
        with pytest.raises(sl.StageError, match="duplicate"):
            sl.validate_universal_spec_dict(data)

    def test_single_stage_must_be_named_main(self) -> None:
        data = _minimal_solid_v2()
        data["stages"][0]["stage_id"] = "booster"
        with pytest.raises(sl.StageError, match="single-stage"):
            sl.validate_universal_spec_dict(data)

    def test_root_mass_rollup_from_stages(self) -> None:
        data = _multi_stage_liquid_v2()
        # No root mass declared — loader rolls up from stages.
        result = sl.validate_universal_spec_dict(data)
        assert result["mass"]["mass_dry_kg"] == pytest.approx(80.0 + 40.0)
        assert result["mass"]["mass_propellant_kg"] == pytest.approx(60.0 + 25.0)

    def test_explicit_root_mass_preserved(self) -> None:
        # If the YAML already has root mass, the loader leaves it alone.
        data = _multi_stage_liquid_v2()
        data["mass"] = {"mass_dry_kg": 999.0, "mass_propellant_kg": 555.0}
        result = sl.validate_universal_spec_dict(data)
        assert result["mass"]["mass_dry_kg"] == pytest.approx(999.0)
        assert result["mass"]["mass_propellant_kg"] == pytest.approx(555.0)


# ---------------------------------------------------------------------------
# SR-SCHEMA-004 — propulsion discriminator
# ---------------------------------------------------------------------------

class TestPropulsionDiscriminator:
    def test_invalid_propellant_kind_rejected(self) -> None:
        data = _minimal_solid_v2()
        data["stages"][0]["propellant"] = "nuclear"
        # JSON Schema's enum validator catches this first.
        with pytest.raises(sl.JsonSchemaError, match="propellant"):
            sl.validate_universal_spec_dict(data)

    def test_propellant_discriminator_mismatch_rejected(self) -> None:
        data = _minimal_solid_v2()
        # Declares solid but populates liquid block as well.
        data["stages"][0]["liquid"] = {
            "chamber_pressure_bar": 20.0,
            "of_ratio": 2.4,
            "thrust_nominal_n": 1000.0,
            "isp_vacuum_s": 260.0,
        }
        with pytest.raises(
            sl.PropulsionDiscriminatorError, match="exactly-one"
        ):
            sl.validate_universal_spec_dict(data)

    def test_zero_propellant_coast_stage_passes_without_engine_block(self) -> None:
        data = _multi_stage_liquid_v2()
        data["stages"].append({
            "stage_id": "glider",
            "propellant": "coast",
            "role": "terminal",
            "mass": {"mass_dry_kg": 25.0, "mass_propellant_kg": 0.0},
        })

        result = sl.validate_universal_spec_dict(data)

        assert result["stages"][-1]["propellant"] == "coast"


# ---------------------------------------------------------------------------
# SR-SCHEMA-005 — launch mode + companions
# ---------------------------------------------------------------------------

class TestLaunchMode:
    def test_air_launch_requires_altitude_and_carrier_speed(self) -> None:
        data = _minimal_solid_v2()
        data["launch"] = {"mode": "air"}  # no altitude_m / carrier_speed_mps
        # JSON Schema's allOf clause catches this at the structural layer.
        with pytest.raises((sl.JsonSchemaError, sl.LaunchModeError)):
            sl.validate_universal_spec_dict(data)

    def test_air_launch_with_required_fields_passes(self) -> None:
        data = _minimal_solid_v2()
        data["launch"] = {
            "mode": "air",
            "altitude_m": 8000.0,
            "carrier_speed_mps": 280.0,
        }
        result = sl.validate_universal_spec_dict(data)
        assert result["launch"]["mode"] == "air"

    def test_ship_launch_requires_lat_lon(self) -> None:
        data = _minimal_solid_v2()
        data["launch"] = {"mode": "ship"}
        with pytest.raises((sl.JsonSchemaError, sl.LaunchModeError)):
            sl.validate_universal_spec_dict(data)


# ---------------------------------------------------------------------------
# SR-SCHEMA-007 — RCS semantics
# ---------------------------------------------------------------------------

class TestRcs:
    def test_rcs_zero_direction_rejected(self) -> None:
        data = _minimal_solid_v2()
        data["rcs"] = {
            "thrusters": [
                {
                    "id": "t1",
                    "position_body_m": [1.0, 0.0, 0.0],
                    "direction_body": [0.0, 0.0, 0.0],  # invalid
                    "thrust_n": 5.0,
                    "min_pulse_width_s": 0.01,
                }
            ],
            "tank": {
                "gas": "N2",
                "pressure_initial_bar": 200.0,
                "volume_liters": 2.0,
                "temperature_initial_k": 293.15,
                "tank_model": "isothermal",
            },
        }
        with pytest.raises(sl.RcsError, match="zero-magnitude"):
            sl.validate_universal_spec_dict(data)

    def test_rcs_directions_normalised_after_load(self) -> None:
        data = _minimal_solid_v2()
        data["rcs"] = {
            "thrusters": [
                {
                    "id": "t1",
                    "position_body_m": [1.0, 0.0, 0.0],
                    "direction_body": [3.0, 4.0, 0.0],  # |v|=5 → unit = [0.6, 0.8, 0]
                    "thrust_n": 5.0,
                    "min_pulse_width_s": 0.01,
                }
            ],
            "tank": {
                "gas": "N2",
                "pressure_initial_bar": 200.0,
                "volume_liters": 2.0,
                "temperature_initial_k": 293.15,
                "tank_model": "isothermal",
            },
        }
        result = sl.validate_universal_spec_dict(data)
        d = result["rcs"]["thrusters"][0]["direction_body"]
        norm = math.sqrt(sum(c * c for c in d))
        assert norm == pytest.approx(1.0, abs=1e-12)
        assert d[0] == pytest.approx(0.6)
        assert d[1] == pytest.approx(0.8)

    def test_rcs_tank_zero_pressure_rejected_with_thrusters(self) -> None:
        # Either layer may catch this — JSON Schema's `exclusiveMinimum: 0`
        # fires first when pressure is exactly 0.0 (structural reject); the
        # semantic check `_check_rcs_semantics` catches negative or
        # zero-with-explicit-thrusters cases that slip past the schema.
        data = _minimal_solid_v2()
        data["rcs"] = {
            "thrusters": [
                {
                    "id": "t1",
                    "position_body_m": [1.0, 0.0, 0.0],
                    "direction_body": [1.0, 0.0, 0.0],
                    "thrust_n": 5.0,
                    "min_pulse_width_s": 0.01,
                }
            ],
            "tank": {
                "gas": "N2",
                "pressure_initial_bar": 0.0,  # invalid when thrusters present
                "volume_liters": 2.0,
                "temperature_initial_k": 293.15,
                "tank_model": "isothermal",
            },
        }
        with pytest.raises(sl.SchemaError, match="pressure_initial_bar"):
            sl.validate_universal_spec_dict(data)


# ---------------------------------------------------------------------------
# Derived field auto-fill
# ---------------------------------------------------------------------------

class TestDerivedFields:
    def test_ref_area_auto_fill_from_diameter(self) -> None:
        data = _minimal_solid_v2()
        # Diameter 0.2 m → ref_area = π·0.01 = 0.031415926...
        result = sl.validate_universal_spec_dict(data)
        assert result["geometry"]["ref_area_m2"] == pytest.approx(
            math.pi * (0.2 / 2) ** 2
        )

    def test_explicit_ref_area_preserved(self) -> None:
        data = _minimal_solid_v2()
        data["geometry"]["ref_area_m2"] = 0.040  # custom, larger than computed
        result = sl.validate_universal_spec_dict(data)
        assert result["geometry"]["ref_area_m2"] == pytest.approx(0.040)


# ---------------------------------------------------------------------------
# YAML round-trip via temp file
# ---------------------------------------------------------------------------

class TestYamlLoading:
    def test_load_minimal_yaml_from_disk(self, tmp_path: Path) -> None:
        path = tmp_path / "rocket_properties.yaml"
        path.write_text(yaml.safe_dump(_minimal_solid_v2()), encoding="utf-8")
        result = sl.load_universal_spec_yaml(path)
        assert result["meta"]["id"] == "test_rocket"

    def test_invalid_yaml_raises_schema_error(self, tmp_path: Path) -> None:
        path = tmp_path / "broken.yaml"
        path.write_text("not: valid: yaml: [unclosed", encoding="utf-8")
        with pytest.raises(sl.SchemaError, match="invalid YAML"):
            sl.load_universal_spec_yaml(path)

    def test_top_level_not_mapping_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "wrong.yaml"
        path.write_text("- just\n- a\n- list\n", encoding="utf-8")
        with pytest.raises(sl.SchemaError, match="mapping at top level"):
            sl.load_universal_spec_yaml(path)


# ---------------------------------------------------------------------------
# JSON Schema accessor
# ---------------------------------------------------------------------------

class TestSchemaAccessor:
    def test_default_schema_loadable(self) -> None:
        schema = sl.load_json_schema()
        assert schema["$id"].endswith("universal_spec_v2_1_launcher.json")
        assert "schema_version" in schema["properties"]

    def test_idempotent_validation(self) -> None:
        # Validating twice yields equivalent results — derived fields
        # already populated should not be re-derived to different values.
        data = _minimal_solid_v2()
        first = sl.validate_universal_spec_dict(deepcopy(data))
        second = sl.validate_universal_spec_dict(deepcopy(first))
        assert first["geometry"]["ref_area_m2"] == pytest.approx(
            second["geometry"]["ref_area_m2"]
        )
        assert first["mass"]["mass_dry_kg"] == pytest.approx(
            second["mass"]["mass_dry_kg"]
        )
