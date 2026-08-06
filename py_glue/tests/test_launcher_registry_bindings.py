"""Regression guard for `jihad_py.launchers` pybind submodule (R7.21.3).

Locks the public contract of the launcher pluginization registry exposed
via pybind11. Mirrors the discipline of
``test_algorithm_registry_import_stability.py`` for the GNC algorithm
registry and the analogous wiring tests under ``core_cpp/tests/``.

Cross-store/cross-service wiring (Rule #9): the wizard endpoint
``/api/launchers/list`` (J-R7.21.13) and the Page 2.3 picker (J-R7.21.14)
will both read this surface. A non-default value (here: a known archetype
id and its metadata fields) crosses the C++ ↔ Python boundary so that
silent dead-stripping or stale schema regressions are caught.

@req SR-LAUNCH-REG-001 SR-LAUNCH-FREEBODY-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def jp():
    """Import the C++ extension via the top-level ``jihad_py`` name.

    The path manipulation matches what
    ``test_algorithm_registry_import_stability.py`` enforces: the .so
    lives at ``py_glue/m13_py/jihad_py.<abi>.so`` and the canonical
    import is the top-level name so we don't hit the duplicate-type
    abort path.
    """
    sys.path.insert(0, str(REPO_ROOT / "py_glue" / "m13_py"))
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
    os.environ.setdefault("PYTHONPATH", os.pathsep.join(sys.path))
    import jihad_py  # type: ignore[import-not-found]
    return jihad_py


# ---------------------------------------------------------------------------
# 1. Submodule discovery — registry must be populated by force-link.
# ---------------------------------------------------------------------------

def test_launchers_submodule_present(jp) -> None:
    assert hasattr(jp, "launchers"), (
        "jihad_py.launchers submodule missing — pybind11 binding TU "
        "either failed to compile or the registration TU was dead-stripped."
    )


def test_registry_size_matches_registered_archetypes(jp) -> None:
    # R7.21.3: "free_body".
    # R7.21.4: +1 "rail".
    # R7.21.5: +1 "tube".
    # R7.21.6: +1 "soft_tube".
    # R7.21.7: +1 "canister_vls".
    # R7.21.8: +1 "silo" (first DAL-A launcher).
    # R7.21.9: +1 "tel" (first archetype using all 6 lifecycle states).
    # R7.21.10: +1 "tower" (second DAL-A, first multi-engine).
    # R7.21.11: +1 "aircraft_pylon" (first AIR-launched, first non-zero v0).
    # R7.21.12: +1 "aircraft_rail" (LAST archetype — taxonomy complete at 10).
    assert jp.launchers.registry_size() == 10


def test_registry_lists_free_body(jp) -> None:
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "free_body" in ids


def test_registry_lists_rail(jp) -> None:
    # J-R7.21.4 — RailLauncher is archetype #2 of 10.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "rail" in ids


def test_rail_metadata_dal_b(jp) -> None:
    # Rail is DAL B per LAUNCH_PLATFORM_PLAN.md §3 (tactical rocket safety).
    entries = {e["id"]: e for e in jp.launchers.list()}
    rail = entries["rail"]
    assert rail["dal"] == "B"
    assert rail["display_name"] == "Rail"
    # Schema must expose the tunable Rail params for the wizard form.
    schema = rail["param_schema"]
    assert "properties" in schema
    props = schema["properties"]
    assert "rail_length_m" in props
    assert "rail_effective_length_m" in props
    assert "rail_friction_coefficient" in props
    assert "tip_off_time_constant_s" in props


def test_create_rail_with_custom_config(jp) -> None:
    # Full Rule #9 cross-boundary check: non-default rail config crosses
    # Python → JSON → C++ Config → JIHAD_ASSERT bounds → ILauncherModel handle.
    cfg = {
        "rail_length_m": 4.42,            # M270 MLRS published
        "rail_effective_length_m": 4.42,
        "rail_friction_coefficient": 0.15,
        "tip_off_time_constant_s": 0.05,
    }
    handle = jp.launchers.create("rail", cfg)
    assert handle.archetype_id() == "rail"
    status = handle.status()
    assert status["phase"] == "attached"
    assert status["is_attached"] is True


def test_create_rail_rejects_out_of_envelope(jp) -> None:
    # PHYSICAL_ENVELOPE: rail_length_m ∈ [0.1, 50.0]. 60m exceeds bound →
    # JIHAD_ASSERT throws.
    with pytest.raises(Exception):
        jp.launchers.create("rail", {"rail_length_m": 60.0,
                                     "rail_effective_length_m": 60.0,
                                     "rail_friction_coefficient": 0.1})


def test_registry_lists_tube(jp) -> None:
    # J-R7.21.5 — TubeLauncher is archetype #3 of 10.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "tube" in ids


def test_tube_metadata_dal_b(jp) -> None:
    # Tube is DAL B — chamber-pressure release is a safety surface.
    entries = {e["id"]: e for e in jp.launchers.list()}
    tube = entries["tube"]
    assert tube["dal"] == "B"
    assert tube["display_name"] == "Tube"
    schema = tube["param_schema"]
    assert "properties" in schema
    props = schema["properties"]
    assert "tube_length_m" in props
    assert "tube_inner_diameter_m" in props
    assert "barrel_pressure_peak_Pa" in props
    assert "barrel_burn_time_s" in props


def test_create_tube_with_stinger_config(jp) -> None:
    # Rule #9 cross-boundary: Stinger LAU-26 published config crosses
    # Python → JSON → C++ Config → JIHAD_ASSERT bounds → ILauncherModel handle.
    cfg = {
        "tube_length_m": 1.52,
        "tube_inner_diameter_m": 0.07,
        "tube_friction_coefficient": 0.05,
        "barrel_pressure_peak_Pa": 0.882e6,
        "barrel_burn_time_s": 0.25,
        "tip_off_time_constant_s": 0.02,
    }
    handle = jp.launchers.create("tube", cfg)
    assert handle.archetype_id() == "tube"
    status = handle.status()
    assert status["phase"] == "attached"
    assert status["is_attached"] is True


def test_create_tube_with_rpg7_config(jp) -> None:
    # RPG-7 published 40 mm bore is the smallest tactical system. The
    # PHYSICAL_ENVELOPE bound was lowered from 0.05 → 0.04 in J-R7.21.5
    # to accommodate this anchor.
    cfg = {
        "tube_length_m": 0.99,
        "tube_inner_diameter_m": 0.04,
        "barrel_pressure_peak_Pa": 11.0e6,
    }
    handle = jp.launchers.create("tube", cfg)
    assert handle.archetype_id() == "tube"


def test_create_tube_rejects_out_of_envelope(jp) -> None:
    # PHYSICAL_ENVELOPE: barrel_pressure_peak_Pa ≤ 50 MPa. 100 MPa exceeds
    # bound → JIHAD_ASSERT throws.
    with pytest.raises(Exception):
        jp.launchers.create("tube", {
            "tube_length_m": 1.5,
            "tube_inner_diameter_m": 0.07,
            "barrel_pressure_peak_Pa": 1.0e8,
        })


def test_registry_lists_soft_tube(jp) -> None:
    # J-R7.21.6 — SoftLaunchTubeLauncher is archetype #4 of 10.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "soft_tube" in ids


def test_soft_tube_metadata_dal_b(jp) -> None:
    # SoftTube is DAL B — three-phase lifecycle has safety implications
    # (operator backblast distance for cold launch).
    entries = {e["id"]: e for e in jp.launchers.list()}
    soft = entries["soft_tube"]
    assert soft["dal"] == "B"
    assert soft["display_name"] == "Soft-launch tube"
    schema = soft["param_schema"]
    props = schema["properties"]
    assert "tube_length_m" in props
    assert "eject_pressure_peak_Pa" in props
    assert "main_ignition_distance_m" in props
    assert "gravity_m_s2" in props


def test_create_soft_tube_with_javelin_config(jp) -> None:
    # Rule #9 cross-boundary: full Javelin FGM-148 config crosses
    # Python → JSON → C++ Config → JIHAD_ASSERT bounds → ILauncherModel handle.
    cfg = {
        "tube_length_m": 1.10,
        "tube_inner_diameter_m": 0.127,
        "tube_friction_coefficient": 0.05,
        "eject_pressure_peak_Pa": 1.32e5,
        "eject_burn_time_s": 0.20,
        "main_ignition_distance_m": 4.5,
        "gravity_m_s2": 9.80665,
        "tip_off_time_constant_s": 0.01,
    }
    handle = jp.launchers.create("soft_tube", cfg)
    assert handle.archetype_id() == "soft_tube"
    status = handle.status()
    assert status["phase"] == "attached"
    assert status["is_attached"] is True


def test_create_soft_tube_rejects_excess_eject_pressure(jp) -> None:
    # PHYSICAL_ENVELOPE: eject_pressure_peak_Pa ≤ 10 MPa (lower than tube's
    # 50 MPa — soft launch is BY DEFINITION low pressure). 20 MPa rejected.
    with pytest.raises(Exception):
        jp.launchers.create("soft_tube", {
            "tube_length_m": 1.10,
            "tube_inner_diameter_m": 0.127,
            "eject_pressure_peak_Pa": 2.0e7,
            "main_ignition_distance_m": 4.5,
        })


def test_create_soft_tube_rejects_zero_gravity(jp) -> None:
    # Free-fall integrator requires gravity > 0 to prevent infinite-coast
    # bug. Bound is (1, 20] m/s².
    with pytest.raises(Exception):
        jp.launchers.create("soft_tube", {
            "tube_length_m": 1.10,
            "tube_inner_diameter_m": 0.127,
            "main_ignition_distance_m": 4.5,
            "gravity_m_s2": 0.0,
        })


def test_registry_lists_canister_vls(jp) -> None:
    # J-R7.21.7 — CanisterVlsLauncher is archetype #5 of 10. First archetype
    # with mode dispatch (Hot vs Cold).
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "canister_vls" in ids


def test_canister_vls_metadata_dal_b(jp) -> None:
    # CanisterVLS is DAL B — naval VLS systems require chamber-pressure
    # confirmation + lid blow-out checks.
    entries = {e["id"]: e for e in jp.launchers.list()}
    vls = entries["canister_vls"]
    assert vls["dal"] == "B"
    assert vls["display_name"] == "Canister / VLS"
    schema = vls["param_schema"]
    props = schema["properties"]
    # Mode dispatch is the defining feature.
    assert "launch_mode" in props
    assert props["launch_mode"]["enum"] == ["hot", "cold"]
    # Hot-launch parameters
    assert "chamber_pressure_peak_Pa" in props
    assert "lid_blow_pressure_Pa" in props
    # Cold-launch parameters
    assert "eject_pressure_peak_Pa" in props
    assert "main_ignition_altitude_m" in props
    # Shared parameters
    assert "canister_length_m" in props
    assert "canister_inner_diameter_m" in props


def test_create_canister_vls_hot_mk41_config(jp) -> None:
    # Rule #9 cross-boundary: full Mk 41 VLS published spec from Python →
    # JSON → C++ Config → JIHAD_ASSERT bounds → handle.
    handle = jp.launchers.create("canister_vls", {
        "launch_mode": "hot",
        "canister_length_m": 7.93,
        "canister_inner_diameter_m": 0.635,
        "tube_friction_coefficient": 0.03,
        "chamber_pressure_peak_Pa": 4.0e5,
        "chamber_burn_time_s": 0.8,
        "lid_blow_pressure_Pa": 1.0e5,
        "tip_off_time_constant_s": 0.005,
    })
    assert handle.archetype_id() == "canister_vls"
    status = handle.status()
    assert status["phase"] == "attached"


def test_create_canister_vls_cold_sylver_config(jp) -> None:
    # Sylver A70 cold-launch published spec.
    handle = jp.launchers.create("canister_vls", {
        "launch_mode": "cold",
        "canister_length_m": 7.0,
        "canister_inner_diameter_m": 0.55,
        "tube_friction_coefficient": 0.03,
        "eject_pressure_peak_Pa": 2.0e5,
        "eject_burn_time_s": 0.5,
        "main_ignition_altitude_m": 30.0,
        "gravity_m_s2": 9.80665,
    })
    assert handle.archetype_id() == "canister_vls"


def test_create_canister_vls_rejects_lid_above_chamber_hot(jp) -> None:
    # In Hot mode the lid must blow before chamber peak is reached, else
    # the rocket is permanently held down. Constructor rejects this.
    with pytest.raises(Exception):
        jp.launchers.create("canister_vls", {
            "launch_mode": "hot",
            "canister_length_m": 7.93,
            "canister_inner_diameter_m": 0.635,
            "chamber_pressure_peak_Pa": 1.0e5,
            "lid_blow_pressure_Pa": 5.0e5,  # > peak → never blows
        })


def test_create_canister_vls_rejects_excessive_canister(jp) -> None:
    # PHYSICAL_ENVELOPE: canister_length_m ≤ 15 m. 20 m exceeds bound.
    with pytest.raises(Exception):
        jp.launchers.create("canister_vls", {
            "launch_mode": "hot",
            "canister_length_m": 20.0,
            "canister_inner_diameter_m": 0.635,
        })


def test_registry_lists_silo(jp) -> None:
    # J-R7.21.8 — SiloLauncher is archetype #6 of 10. First DAL-A launcher.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "silo" in ids


def test_silo_metadata_dal_a(jp) -> None:
    # SiloLauncher is the first DAL-A launcher in the registry — strategic /
    # nuclear class requires hardware interlocks (Rule #2).
    entries = {e["id"]: e for e in jp.launchers.list()}
    silo = entries["silo"]
    assert silo["dal"] == "A"
    assert silo["display_name"] == "Strategic Silo"
    schema = silo["param_schema"]
    props = schema["properties"]
    # Erecting phase parameters
    assert "silo_lid_open_duration_s" in props
    # Eject piston parameters
    assert "eject_pressure_peak_Pa" in props
    assert "eject_burn_time_s" in props
    # Releasing phase parameters
    assert "main_ignition_altitude_m" in props
    # Geometry
    assert "silo_depth_m" in props
    assert "silo_inner_diameter_m" in props


def test_create_silo_r36_config(jp) -> None:
    # Rule #9 cross-boundary: R-36 (SS-18 Satan) published spec from
    # Python → JSON → C++ Config → JIHAD_ASSERT bounds → handle.
    handle = jp.launchers.create("silo", {
        "silo_depth_m": 32.0,
        "silo_inner_diameter_m": 3.0,
        "tube_friction_coefficient": 0.02,
        "tip_off_time_constant_s": 0.003,
        "silo_lid_open_duration_s": 2.5,
        "eject_pressure_peak_Pa": 1.5e6,
        "eject_burn_time_s": 1.0,
        "main_ignition_altitude_m": 30.0,
    })
    assert handle.archetype_id() == "silo"
    status = handle.status()
    assert status["phase"] == "attached"


def test_create_silo_rejects_too_shallow(jp) -> None:
    # PHYSICAL_ENVELOPE: silo_depth_m ≥ 10 m (anything shallower is
    # architecturally a Tube/CanisterVLS, not a strategic silo).
    with pytest.raises(Exception):
        jp.launchers.create("silo", {
            "silo_depth_m": 5.0,
            "silo_inner_diameter_m": 3.0,
        })


def test_create_silo_rejects_excessive_lid_duration(jp) -> None:
    # PHYSICAL_ENVELOPE: silo_lid_open_duration_s ≤ 30 s.
    with pytest.raises(Exception):
        jp.launchers.create("silo", {
            "silo_depth_m": 32.0,
            "silo_inner_diameter_m": 3.0,
            "silo_lid_open_duration_s": 60.0,
        })


def test_registry_lists_tel(jp) -> None:
    # J-R7.21.9 — TelLauncher is archetype #7 of 10.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "tel" in ids


def test_tel_metadata_dal_b(jp) -> None:
    # TelLauncher is DAL B. First archetype to use ALL 6 lifecycle states.
    entries = {e["id"]: e for e in jp.launchers.list()}
    tel = entries["tel"]
    assert tel["dal"] == "B"
    assert tel["display_name"] == "Transporter-Erector-Launcher"
    schema = tel["param_schema"]
    props = schema["properties"]
    # Erecting phase parameters
    assert "erection_time_s" in props
    assert "start_erection_angle_deg" in props
    assert "target_erection_angle_deg" in props
    # Aligned phase
    assert "alignment_time_s" in props
    # Ignition phase
    assert "chamber_pressure_peak_Pa" in props
    assert "chamber_burn_time_s" in props
    assert "bore_diameter_m" in props
    # Geometry
    assert "rail_length_m" in props


def test_create_tel_iskander_config(jp) -> None:
    # Rule #9 cross-boundary: Iskander 9P78-1 published spec from Python
    # → JSON → C++ Config → JIHAD_ASSERT bounds → handle.
    handle = jp.launchers.create("tel", {
        "rail_length_m": 7.0,
        "tube_friction_coefficient": 0.05,
        "tip_off_time_constant_s": 0.010,
        "start_erection_angle_deg": 0.0,
        "target_erection_angle_deg": 90.0,
        "erection_time_s": 90.0,
        "alignment_time_s": 10.0,
        "chamber_pressure_peak_Pa": 5.0e5,
        "chamber_burn_time_s": 3.0,
        "bore_diameter_m": 0.92,
    })
    assert handle.archetype_id() == "tel"
    status = handle.status()
    assert status["phase"] == "attached"


def test_create_tel_rejects_too_short_erection(jp) -> None:
    # PHYSICAL_ENVELOPE: erection_time_s ≥ 10 s.
    with pytest.raises(Exception):
        jp.launchers.create("tel", {
            "rail_length_m": 7.0,
            "erection_time_s": 5.0,
        })


def test_create_tel_rejects_target_below_start(jp) -> None:
    # Cross-field invariant: target_erection_angle_deg > start_erection_angle_deg.
    with pytest.raises(Exception):
        jp.launchers.create("tel", {
            "rail_length_m": 7.0,
            "erection_time_s": 90.0,
            "start_erection_angle_deg": 45.0,
            "target_erection_angle_deg": 30.0,
        })


def test_registry_lists_tower(jp) -> None:
    # J-R7.21.10 — TowerLauncher is archetype #8 of 10. Second DAL-A.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "tower" in ids


def test_tower_metadata_dal_a(jp) -> None:
    # TowerLauncher is the SECOND DAL-A launcher (after Silo). First archetype
    # with multi-engine count + first with combined AND-logic trigger.
    entries = {e["id"]: e for e in jp.launchers.list()}
    tower = entries["tower"]
    assert tower["dal"] == "A"
    assert tower["display_name"] == "Launch Tower"
    schema = tower["param_schema"]
    props = schema["properties"]
    # Multi-engine specific
    assert "num_engines" in props
    assert props["num_engines"]["type"] == "integer"
    assert props["num_engines"]["maximum"] == 33
    # Combined trigger
    assert "t_w_release_threshold" in props
    # Tower-specific
    assert "tower_height_m" in props
    assert "swing_arm_retraction_time_s" in props
    assert "swing_arm_eccentric_offset_m" in props


def test_create_tower_falcon9_config(jp) -> None:
    # Rule #9 cross-boundary: Falcon 9 published spec from Python →
    # JSON → C++ Config → JIHAD_ASSERT bounds → handle.
    handle = jp.launchers.create("tower", {
        "tower_height_m": 70.0,
        "bore_diameter_m": 0.335,
        "num_engines": 9,
        "pre_ignition_align_time_s": 3.0,
        "chamber_pressure_per_engine_peak_Pa": 9.7e6,
        "chamber_burn_time_s": 150.0,
        "t_w_release_threshold": 1.2,
        "swing_arm_retraction_time_s": 0.6,
        "swing_arm_eccentric_offset_m": 0.05,
    })
    assert handle.archetype_id() == "tower"
    status = handle.status()
    assert status["phase"] == "attached"


def test_create_tower_starship_super_heavy_33_engines(jp) -> None:
    # Starship Super Heavy: 33 Raptor 2 engines.
    handle = jp.launchers.create("tower", {
        "tower_height_m": 145.0,
        "bore_diameter_m": 1.3,
        "num_engines": 33,
        "chamber_pressure_per_engine_peak_Pa": 3.0e7,
        "t_w_release_threshold": 1.5,
    })
    assert handle.archetype_id() == "tower"


def test_create_tower_rejects_excessive_engines(jp) -> None:
    # PHYSICAL_ENVELOPE: num_engines ≤ 33 (Starship Super Heavy max).
    with pytest.raises(Exception):
        jp.launchers.create("tower", {
            "tower_height_m": 70.0,
            "num_engines": 50,
        })


def test_create_tower_rejects_zero_engines(jp) -> None:
    # PHYSICAL_ENVELOPE: num_engines ≥ 1.
    with pytest.raises(Exception):
        jp.launchers.create("tower", {
            "tower_height_m": 70.0,
            "num_engines": 0,
        })


def test_registry_lists_aircraft_pylon(jp) -> None:
    # J-R7.21.11 — AircraftPylonLauncher is archetype #9 of 10.
    # First AIR-launched archetype.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "aircraft_pylon" in ids


def test_aircraft_pylon_metadata_dal_b(jp) -> None:
    # First archetype with non-zero initial velocity (carrier inheritance).
    entries = {e["id"]: e for e in jp.launchers.list()}
    pylon = entries["aircraft_pylon"]
    assert pylon["dal"] == "B"
    assert pylon["display_name"] == "Aircraft Pylon (Drop)"
    schema = pylon["param_schema"]
    props = schema["properties"]
    # Carrier kinematics
    assert "carrier_velocity_m_s" in props
    assert "carrier_heading_deg" in props
    assert "carrier_pitch_deg" in props
    assert "carrier_bank_deg" in props
    # Pylon cant
    assert "release_pitch_offset_deg" in props
    # Ejector cartridge
    assert "ejector_velocity_m_s" in props
    assert "ejector_burn_time_s" in props
    # Coast
    assert "coast_time_s" in props


def test_create_aircraft_pylon_aim120_config(jp) -> None:
    # Rule #9 cross-boundary: AIM-120 AMRAAM published spec from
    # Python → JSON → C++ Config → JIHAD_ASSERT bounds → handle.
    handle = jp.launchers.create("aircraft_pylon", {
        "carrier_velocity_m_s": 250.0,
        "carrier_heading_deg": 45.0,
        "carrier_pitch_deg": -5.0,
        "carrier_bank_deg": 10.0,
        "ejector_velocity_m_s": 1.5,
        "ejector_burn_time_s": 0.035,
        "coast_time_s": 0.5,
    })
    assert handle.archetype_id() == "aircraft_pylon"
    status = handle.status()
    assert status["phase"] == "attached"


def test_create_aircraft_pylon_rejects_excessive_carrier_velocity(jp) -> None:
    # PHYSICAL_ENVELOPE: carrier_velocity_m_s ≤ 1000 m/s.
    with pytest.raises(Exception):
        jp.launchers.create("aircraft_pylon", {
            "carrier_velocity_m_s": 2000.0,
            "ejector_velocity_m_s": 1.5,
        })


def test_create_aircraft_pylon_rejects_excessive_ejector(jp) -> None:
    # PHYSICAL_ENVELOPE: ejector_velocity_m_s ≤ 20 m/s.
    with pytest.raises(Exception):
        jp.launchers.create("aircraft_pylon", {
            "carrier_velocity_m_s": 250.0,
            "ejector_velocity_m_s": 50.0,
        })


def test_registry_lists_aircraft_rail(jp) -> None:
    # J-R7.21.12 — AircraftRailLauncher is archetype #10 of 10. LAST.
    ids = [entry["id"] for entry in jp.launchers.list()]
    assert "aircraft_rail" in ids


def test_aircraft_rail_metadata_dal_b(jp) -> None:
    # LAST archetype — synthesis of AircraftPylon + RailLauncher patterns.
    entries = {e["id"]: e for e in jp.launchers.list()}
    rail = entries["aircraft_rail"]
    assert rail["dal"] == "B"
    assert rail["display_name"] == "Aircraft Rail (Powered)"
    schema = rail["param_schema"]
    props = schema["properties"]
    # Carrier inheritance
    assert "carrier_velocity_m_s" in props
    assert "carrier_pitch_deg" in props
    # Rail-specific (vs Pylon which has ejector instead of rail)
    assert "rail_length_m" in props
    assert "bore_diameter_m" in props
    assert "chamber_pressure_peak_Pa" in props
    assert "chamber_burn_time_s" in props
    assert "tube_friction_coefficient" in props


def test_create_aircraft_rail_aim9_config(jp) -> None:
    # AIM-9 Sidewinder from F-16 LAU-7.
    handle = jp.launchers.create("aircraft_rail", {
        "carrier_velocity_m_s": 250.0,
        "carrier_heading_deg": 0.0,
        "rail_length_m": 1.0,
        "bore_diameter_m": 0.127,
        "chamber_pressure_peak_Pa": 1.0e7,
        "chamber_burn_time_s": 3.0,
    })
    assert handle.archetype_id() == "aircraft_rail"


def test_create_aircraft_rail_agm65_maverick(jp) -> None:
    # AGM-65 Maverick: larger bore + longer burn.
    handle = jp.launchers.create("aircraft_rail", {
        "carrier_velocity_m_s": 200.0,
        "rail_length_m": 1.5,
        "bore_diameter_m": 0.305,
        "chamber_pressure_peak_Pa": 2.0e7,
        "chamber_burn_time_s": 5.0,
    })
    assert handle.archetype_id() == "aircraft_rail"


def test_create_aircraft_rail_rejects_too_short_rail(jp) -> None:
    # PHYSICAL_ENVELOPE: rail_length_m ≥ 0.3 m.
    with pytest.raises(Exception):
        jp.launchers.create("aircraft_rail", {
            "carrier_velocity_m_s": 250.0,
            "rail_length_m": 0.1,
        })


def test_create_aircraft_rail_rejects_too_low_pressure(jp) -> None:
    # PHYSICAL_ENVELOPE: chamber_pressure_per_engine_peak_Pa ≥ 1.0e6.
    with pytest.raises(Exception):
        jp.launchers.create("aircraft_rail", {
            "carrier_velocity_m_s": 250.0,
            "rail_length_m": 1.0,
            "chamber_pressure_peak_Pa": 5.0e5,
        })


def test_has_returns_true_for_known_id(jp) -> None:
    assert jp.launchers.has("free_body") is True


def test_has_returns_false_for_unknown_id(jp) -> None:
    assert jp.launchers.has("__never_registered__") is False


# ---------------------------------------------------------------------------
# 2. Metadata shape — wizard front-end depends on these exact keys.
# ---------------------------------------------------------------------------

REQUIRED_META_KEYS = {
    "id",
    "display_name",
    "description",
    "reference",
    "dal",
    "availability",
    "required_capabilities",
    "applicable_phases",
    "applicable_launch_modes",
    "param_schema",
}


def test_metadata_shape(jp) -> None:
    entries = jp.launchers.list()
    assert entries, "registry returned no entries"
    for entry in entries:
        missing = REQUIRED_META_KEYS - set(entry.keys())
        assert not missing, f"missing metadata keys: {missing}"


# J-LAUNCH-MODE-SSOT — the per-archetype launch-mode compatibility is the SINGLE
# SOURCE OF TRUTH owned by `launcher_registrations.cpp::applicable_launch_modes`
# and surfaced through the pybind launcher list. The Stage 2.3 mode→archetype
# picker (Page23LaunchSetup.vue) derives its grey-out purely from this, so this
# table pins the contract: a drift in the C++ registry (added/renamed/retyped
# archetype) trips here before it can silently desync the wizard.
EXPECTED_LAUNCH_MODES: dict[str, set[str]] = {
    "free_body": {"ground", "air", "ship"},
    "rail": {"ground"},
    "tube": {"ground"},
    "soft_tube": {"ground"},
    "canister_vls": {"ground", "ship"},
    "silo": {"ground"},
    "tel": {"ground"},
    "tower": {"ground"},
    "aircraft_pylon": {"air"},
    "aircraft_rail": {"air"},
}


def test_applicable_launch_modes_per_archetype(jp) -> None:
    entries = {e["id"]: e for e in jp.launchers.list()}
    # Every registered archetype must appear in the expected table and vice
    # versa (no orphan registration, no stale expectation).
    assert set(entries) == set(EXPECTED_LAUNCH_MODES), (
        f"archetype set drift: registry={set(entries)} "
        f"expected={set(EXPECTED_LAUNCH_MODES)}"
    )
    for archetype_id, expected in EXPECTED_LAUNCH_MODES.items():
        modes = entries[archetype_id]["applicable_launch_modes"]
        assert isinstance(modes, list), f"{archetype_id}: modes not a list"
        assert set(modes) == expected, (
            f"{archetype_id}: applicable_launch_modes={set(modes)} "
            f"!= expected {expected}"
        )
        # Modes must be drawn from the canonical Page 2.2 launch-mode enum.
        assert set(modes) <= {"ground", "air", "ship"}, (
            f"{archetype_id}: non-canonical launch mode in {modes}"
        )


def test_free_body_metadata_values(jp) -> None:
    entries = {e["id"]: e for e in jp.launchers.list()}
    fb = entries["free_body"]
    assert fb["display_name"] == "Free body"
    assert fb["dal"] in {"D", "C", "B", "A"}  # closed-enum guard
    assert isinstance(fb["param_schema"], dict)


# ---------------------------------------------------------------------------
# 3. Schema endpoint — used by /api/launchers/<id>/schema (J-R7.21.13).
# ---------------------------------------------------------------------------

def test_get_schema_returns_dict(jp) -> None:
    schema = jp.launchers.get_schema("free_body")
    assert isinstance(schema, dict)


def test_get_schema_unknown_id_raises(jp) -> None:
    with pytest.raises(Exception):  # std::runtime_error → RuntimeError
        jp.launchers.get_schema("__never_registered__")


# ---------------------------------------------------------------------------
# 4. Factory + handle surface — diagnostic getters used by the wizard
#    preview panel and by integration tests.
# ---------------------------------------------------------------------------

def test_create_returns_handle(jp) -> None:
    handle = jp.launchers.create("free_body", {})
    assert handle is not None
    assert handle.archetype_id() == "free_body"


def test_create_default_cfg(jp) -> None:
    # cfg=None must work the same as cfg={} — saves the wizard a step.
    handle = jp.launchers.create("free_body")
    assert handle.archetype_id() == "free_body"


def test_create_unknown_id_raises(jp) -> None:
    with pytest.raises(Exception):
        jp.launchers.create("__never_registered__", {})


def test_status_initial_phase_is_attached(jp) -> None:
    handle = jp.launchers.create("free_body", {})
    status = handle.status()
    # FreeBodyLauncher is degenerate — initialize() leaves it Attached;
    # the very first step() flips it to Free. Without calling step() in
    # Python, we expect Attached.
    assert status["phase"] == "attached"
    assert status["is_attached"] is True
    assert status["is_releasing"] is False
    assert status["t_in_phase_s"] == 0.0


def test_release_trigger_shape(jp) -> None:
    handle = jp.launchers.create("free_body", {})
    trigger = handle.release_trigger()
    assert trigger["kind"] in {
        "time", "chamber_pressure", "thrust", "rail_exit",
        "umbilical_release", "external_command",
    }
    assert isinstance(trigger["threshold"], float)
    assert isinstance(trigger["fallback_time_s"], float)
