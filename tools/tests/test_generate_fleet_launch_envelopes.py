from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

import tools.generate_fleet_launch_envelopes as generator
from m13_py import fleet_envelope_provenance as provenance


def _request_at(latitude_deg: float, longitude_deg: float) -> SimpleNamespace:
    return SimpleNamespace(
        launch_latitude_deg=latitude_deg,
        launch_longitude_deg=longitude_deg,
    )


def test_ground_conditions_preserve_catalog_site_and_add_independent_axis() -> None:
    assert generator._ground_condition_ids(_request_at(15.333333, 44.183333)) == (
        "vandenberg_ground",
        "bl5_ground",
    )
    assert generator._ground_condition_ids(_request_at(15.3694, 44.191)) == (
        "vandenberg_ground",
        "sanaa_ground",
    )
    assert generator._ground_condition_ids(_request_at(34.57611, -120.63222)) == (
        "vandenberg_ground",
        "sanaa_ground",
    )


def test_unknown_ground_site_fails_instead_of_fabricating_condition() -> None:
    with pytest.raises(ValueError, match="no declared Fleet measurement"):
        generator._ground_condition_ids(_request_at(1.0, 2.0))


def test_measured_slice_caps_ninety_percent_cell_to_catalog_scope() -> None:
    limited_by_catalog = generator._measured_slice("site", 100.0, 5000.0, 9, 3600.0)
    limited_by_physics = generator._measured_slice("site", 100.0, 3000.0, 9, 3600.0)

    assert limited_by_catalog["max_range_m"] == pytest.approx(4000.0)
    assert limited_by_physics["max_range_m"] == pytest.approx(3000.0)
    assert 0.90 * limited_by_catalog["max_range_m"] == pytest.approx(3600.0)


def test_air_axis_is_exactly_seventy_five_and_one_hundred_percent() -> None:
    request = SimpleNamespace(launch_mode=SimpleNamespace(mode="air", carrier_altitude_m=8000.0))
    assert generator._air_release_altitudes(request) == (6000.0, 8000.0)


def test_source_provenance_includes_generator_itself() -> None:
    _digest, hashes = provenance.measurement_inputs_sha256("ground")
    relative_path = "tools/generate_fleet_launch_envelopes.py"

    assert (
        hashes[relative_path]
        == hashlib.sha256((generator.ROOT / relative_path).read_bytes()).hexdigest()
    )


def test_ground_provenance_excludes_closed_loop_gnc_sources() -> None:
    _digest, ground = provenance.measurement_inputs_sha256("ground")
    _digest, air = provenance.measurement_inputs_sha256("air")

    assert "core_cpp/src/dynamics/flight_phase.cpp" in ground
    assert "core_cpp/src/gnc/lqr_controller.cpp" not in ground
    assert "core_cpp/src/gnc/lqr_controller.cpp" in air


def test_selective_update_preserves_sibling_profile_bytes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "fleet.json"
    sibling = {
        "profile_schema_version": 1,
        "generated_at": "before",
        "launch_mode": "ground",
        "slices": [],
    }
    output.write_text(json.dumps({
        "schema_version": 3,
        "generated_at": "before",
        "generated_by": "test",
        "rockets": {"sibling": sibling},
    }), encoding="utf-8")
    refreshed = {
        "profile_schema_version": 1,
        "generated_at": "after",
        "launch_mode": "ground",
        "slices": [],
    }
    monkeypatch.setattr(generator, "OUTPUT_PATH", output)
    monkeypatch.setattr(
        generator,
        "build_profiles",
        lambda rocket_ids: {rocket_ids[0]: refreshed},
    )

    artifact = generator.build_artifact(["selected"])

    assert artifact["rockets"]["selected"] == refreshed
    assert artifact["rockets"]["sibling"] == sibling


def test_v2_migration_does_not_relabel_legacy_measurement_as_fresh() -> None:
    migrated = generator._migrate_v2_for_selective_update({
        "schema_version": 2,
        "generated_at": "legacy",
        "native_build_fingerprint": "a" * 64,
        "source_inputs_sha256": {"old": "b" * 64},
        "launch_conditions": {"site": {"launch_site_id": "site"}},
        "rockets": {
            "Qabthah1": {
                "launch_mode": "ground",
                "slices": [{"launch_condition_id": "site"}],
            }
        },
    })
    profile = migrated["rockets"]["Qabthah1"]

    assert migrated["schema_version"] == 3
    assert profile["profile_schema_version"] == 0
    assert "measurement_inputs_sha256" not in profile
