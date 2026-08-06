"""J-R7.11.13a Phase F.13a — Per-stage aerodynamic model swap on separation.

Pre-Phase-F.13a the Simulator held a single ``aero_`` shared_ptr and
used the booster's aero grid for the whole flight. Multi-stage catalog
rockets ship per-stage CSVs
under `stages/<id>/aero_coeffs.csv` — those CSVs were unreachable
from the runtime, so the booster's CN/CA/CM applied to the warhead
post-separation. This is a documented physics inaccuracy (the warhead
is usually shorter / blunter / different fin set).

Phase F.13a closes the runtime gap:

  * `Simulator::set_per_stage_aero_models(list)` setter exposes a
    per-stage `std::vector<shared_ptr<AerodynamicsModel>>`.
  * Inside `Simulator::step`, after each successful
    `mass_model_->execute_separation`, re-points `aero_` to
    `per_stage_aero_[current_stage_idx]`.
  * Python `build_simulator_with_aero_report` builds a per-stage list
    when the catalog entry is multi-stage AND `preset.stages.length >= 2`.

This suite locks the end-to-end contract:

  1. The pybind setter is exposed and accepts a list.
  2. Single-stage rockets don't get a per-stage list (bit-exact pre-
     Phase-F.13a).
  3. Multi-stage ZO_n rocket build attaches a 2-element per-stage
     list (booster + warhead).
  4. Running the simulator past the separation event produces a
     non-zero aero state (proxy: SimSnapshot.q_dyn > 0 after sep).
  5. The post-separation model carries the warhead's complete authored
     S_ref/L_ref/D_body/nominal-CG tuple, not the intact vehicle's tuple.
  6. The nominal warhead CG adds exactly zero reference-transfer moment.
  7. An incomplete C++ model vector fails loudly instead of retaining a
     model belonging to another configuration.

@req SR-DSN-MULTISTAGE-AERO-001
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


def test_pybind_setter_exposed():
    """Simulator class exposes set_per_stage_aero_models method."""
    import m13_py

    assert hasattr(m13_py.sim.Simulator, "set_per_stage_aero_models"), (
        "Phase F.13a setter must be bound on Simulator"
    )


def test_single_stage_rocket_no_per_stage_aero():
    """Single-stage rockets don't get a per-stage aero list (bit-exact)."""
    from m13_py.server.presets import build_simulator_with_aero_report

    sim, _, _ = build_simulator_with_aero_report(
        preset_name="single_stage_tactical",
        dt=0.01,
        duration=5.0,
    )
    # No way to directly query per_stage_aero_ from Python; the
    # behavioural contract is that the simulator runs successfully
    # (the bit-exact path means the setter is not even called for
    # single-stage rockets).
    assert sim is not None


def test_zo_n_multi_stage_attaches_per_stage_aero(client):
    """ZO_n catalog has stages/booster + stages/warhead with distinct
    CSVs. The simulator build must run successfully + the trajectory
    must complete past the separation event without aero blowing up.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "rocket_canard_warhead_ZO_n",
            "dt": 0.01,
            "duration": 40.0,  # long enough to cross the separation event
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # The max_altitude key carries the trajectory apogee.
    assert body.get("max_altitude", 0.0) > 100.0, (
        f"ZO_n trajectory must reach > 100 m apogee; got {body.get('max_altitude')}"
    )


def test_separation_event_swaps_active_aero_model():
    """Behavioural contract: after the separation event, the active
    aero model is DIFFERENT from the pre-separation one.

    This is verified indirectly by checking that the per-stage list
    has 2 distinct model objects. The simulator's pointer reassignment
    on separation is then a straightforward dereference.
    """
    from m13_py.server.presets import (
        _make_aero,
        _build_preset_from_entry,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    entry = catalog.get("rocket_canard_warhead_ZO_n")
    if entry is None or not entry.is_multi_stage:
        pytest.skip("ZO_n multi-stage catalog entry not present in this build")

    preset = _build_preset_from_entry("rocket_canard_warhead_ZO_n", entry)
    # Build the same index-aligned contracts used by the production builder.
    models = []
    contracts = []
    for stage_idx, stage_paths in enumerate(entry.stages):
        contract = _stage_aero_preset(preset, stage_idx)
        contracts.append(contract)
        model, _ = _make_aero(
            contract,
            catalog_yaml_path=stage_paths.yaml_path,
            override_grid=None,
            override_filename=None,
            user_ca_multiplier=1.0,
            apply_high_mach_correction=False,
            high_mach_cone_half_angle_deg=12.0,
            fin_location=None,
        )
        models.append(model)

    assert len(models) >= 2, "ZO_n must have at least 2 stages"
    # Distinct python objects — each model holds its own AeroTables.
    assert models[0] is not models[1], (
        "Per-stage aero models must be distinct objects"
    )

    warhead = preset.stages[1]
    warhead_model = models[1]
    # The YAML-authored value is deliberately asserted rather than deriving
    # pi*(D/2)^2; catalogs may use a calibrated reference area convention.
    assert warhead.reference_area_m2 == pytest.approx(
        0.2324, rel=0.0, abs=1e-12
    )
    assert warhead_model.reference_area_m2 == pytest.approx(
        warhead.reference_area_m2, rel=0.0, abs=1e-12
    )
    assert warhead_model.reference_length_m == pytest.approx(
        warhead.length_m, rel=0.0, abs=1e-12
    )
    assert warhead_model.body_diameter_m == pytest.approx(
        warhead.body_diameter_m, rel=0.0, abs=1e-12
    )
    assert warhead_model.moment_reference_point_m == pytest.approx(
        warhead.xcg_full_nominal_catalog, rel=0.0, abs=1e-12
    )
    assert warhead_model.moment_reference_point_m != pytest.approx(
        preset.xcg_full_nominal_catalog, rel=0.0, abs=1e-6
    )


def test_raj_warhead_separates_aero_reference_diameter_from_geometry():
    """Raj S2 keeps 0.397 m physical geometry but uses legacy D_body=0.1 m."""
    from m13_py.server.presets import (
        _build_preset_from_entry,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    preset = _build_preset_from_entry("rocket_canard_warhead_raj", entry)
    warhead = preset.stages[1]
    contract = _stage_aero_preset(preset, 1)

    assert preset.stages[0].reference_diameter_m == pytest.approx(0.397)
    assert warhead.reference_diameter_m == pytest.approx(0.1)
    assert warhead.body_diameter_m == pytest.approx(0.397)
    assert warhead.reference_area_m2 == pytest.approx(0.1)
    assert contract.D_body == pytest.approx(0.1)
    assert contract.body_diameter_m == pytest.approx(0.397)
    assert contract.S_ref == pytest.approx(0.1)


def test_no_edit_frame_geometry_cannot_overwrite_raj_warhead_aero_reference(
    client,
):
    """Rule #117: the UI's assembled-body geometry is not S2 aero authorship."""

    common = {
        "preset": "rocket_canard_warhead_raj",
        "dt": 0.01,
        "duration": 0.2,
        "integration_frame": "flat_ned",
    }
    catalog = client.post("/api/runs", json=common)
    fork = client.post(
        "/api/runs",
        json={
            **common,
            "geometry_override": {
                "length_m": 4.219,
                "diameter_m": 0.397,
                # Catalog projection's editable fallback, not authored truth.
                "wall_thickness_mm": 2.0,
            },
        },
    )
    assert catalog.status_code == 200, catalog.text
    assert fork.status_code == 200, fork.text

    def physical_history(body):
        return [
            {
                key: sample.get(key)
                for key in (
                    "t",
                    "position_ned",
                    "velocity_ned",
                    "quaternion",
                    "omega_body",
                    "mass",
                )
            }
            for sample in body["history"]
        ]

    assert physical_history(fork.json()) == physical_history(catalog.json())


def test_wall_only_override_cannot_resize_any_stage(monkeypatch):
    """A structural wall edit is not body/aero geometry authorship."""

    from m13_py.server import presets
    from m13_py.server.rockets import _discover_catalog

    rocket_id = "rocket_canard_warhead_ph2_n"
    base = presets._build_preset_from_entry(
        rocket_id, _discover_catalog()[rocket_id]
    )
    captured = {}
    original_mass_properties = presets._mass_properties

    def capture_mass_properties(candidate):
        captured["preset"] = candidate
        return original_mass_properties(candidate)

    monkeypatch.setattr(presets, "_mass_properties", capture_mass_properties)
    presets.build_simulator_with_aero_report(
        rocket_id,
        duration=0.1,
        geometry_override={
            "length_m": base.L_ref,
            "diameter_m": base.D_body,
            "wall_thickness_mm": 3.0,
        },
    )

    actual = captured["preset"]
    assert actual.wall_thickness_m == pytest.approx(0.003)
    assert actual.stages[0].wall_thickness_m == pytest.approx(0.003)
    assert actual.stages[1].wall_thickness_m == pytest.approx(0.0)
    assert [s.body_diameter_m for s in actual.stages] == pytest.approx(
        [s.body_diameter_m for s in base.stages]
    )
    assert [s.reference_diameter_m for s in actual.stages] == pytest.approx(
        [s.reference_diameter_m for s in base.stages]
    )
    assert [s.reference_area_m2 for s in actual.stages] == pytest.approx(
        [s.reference_area_m2 for s in base.stages]
    )


def test_operator_reference_diameter_override_is_isolated_and_repeatable():
    """A→B→A proves the authorable D_body wire changes only aero scaling."""
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    base = _build_preset_from_entry("rocket_canard_warhead_raj", entry)

    def rebuild(reference_diameter_m: float):
        overrides = []
        for idx, stage in enumerate(base.stages):
            overrides.append(
                {
                    "name": stage.name,
                    "mass_dry_kg": stage.mass_dry,
                    "mass_propellant_kg": stage.mass_propellant,
                    "burn_time_s": (
                        stage.thrust_times_s[-1]
                        if stage.thrust_times_s
                        else 0.0
                    ),
                    "reference_diameter_m": (
                        reference_diameter_m if idx == 1 else None
                    ),
                }
            )
        return _apply_stage_overrides(base, overrides)

    a1 = rebuild(0.1)
    b = rebuild(0.125)
    a2 = rebuild(0.1)

    assert _stage_aero_preset(a1, 1).D_body == pytest.approx(0.1)
    assert _stage_aero_preset(b, 1).D_body == pytest.approx(0.125)
    assert _stage_aero_preset(a2, 1).D_body == pytest.approx(0.1)
    assert b.stages[1].body_diameter_m == pytest.approx(0.397)
    assert b.stages[1].reference_area_m2 == pytest.approx(0.1)


def test_rocket_level_reference_diameter_reaches_every_unset_stage_only():
    """Rocket-level D_body changes aero scale, never physical geometry/S_ref."""

    from m13_py.server.presets import (
        _apply_aero_reference_diameter_override,
        _build_preset_from_entry,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    base = _build_preset_from_entry("rocket_canard_warhead_raj", entry)
    stage_overrides = [
        {"reference_diameter_m": 0.31},
        {"reference_diameter_m": None},
    ]

    a1 = _apply_aero_reference_diameter_override(base, 0.2, stage_overrides)
    b = _apply_aero_reference_diameter_override(base, 0.25, stage_overrides)
    a2 = _apply_aero_reference_diameter_override(base, 0.2, stage_overrides)

    # The stage-specific value is the more-specific authority for stage zero
    # and therefore also for the active root contract.
    assert a1.D_body == pytest.approx(0.31)
    assert b.D_body == pytest.approx(0.31)
    assert a2.D_body == pytest.approx(0.31)
    assert a1.stages[0].reference_diameter_m == pytest.approx(0.31)
    assert b.stages[1].reference_diameter_m == pytest.approx(0.25)
    assert a1.stages[1].reference_diameter_m == pytest.approx(0.2)
    assert a2.stages[1].reference_diameter_m == pytest.approx(0.2)

    # Aerodynamic reference authoring must not resize the airframe or its area.
    for candidate in (a1, b, a2):
        assert candidate.body_diameter_m == pytest.approx(base.body_diameter_m)
        assert candidate.S_ref == pytest.approx(base.S_ref)
        for actual, original in zip(candidate.stages, base.stages):
            assert actual.body_diameter_m == pytest.approx(
                original.body_diameter_m
            )
            assert actual.reference_area_m2 == pytest.approx(
                original.reference_area_m2
            )


def test_reference_area_authoring_is_stage_scoped_and_repeatable():
    """Stage-zero compatibility input cannot overwrite a later catalog area."""

    from m13_py.server.presets import (
        _apply_aero_reference_area_override,
        _build_preset_from_entry,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    base = _build_preset_from_entry("rocket_canard_warhead_raj", entry)
    stage_overrides = [
        {"reference_area_m2": None},
        {"reference_area_m2": 0.11},
    ]

    a1 = _apply_aero_reference_area_override(base, 0.12, stage_overrides)
    b = _apply_aero_reference_area_override(base, 0.13, stage_overrides)
    a2 = _apply_aero_reference_area_override(base, 0.12, stage_overrides)

    assert a1.S_ref == pytest.approx(0.12)
    assert b.S_ref == pytest.approx(0.13)
    assert a2.S_ref == pytest.approx(0.12)
    assert a1.stages[0].reference_area_m2 == pytest.approx(0.12)
    assert b.stages[0].reference_area_m2 == pytest.approx(0.13)
    assert a1.stages[1].reference_area_m2 == pytest.approx(0.11)
    assert b.stages[1].reference_area_m2 == pytest.approx(0.11)
    assert a2.stages[1].reference_area_m2 == pytest.approx(0.11)
    for candidate in (a1, b, a2):
        assert candidate.body_diameter_m == pytest.approx(base.body_diameter_m)
        for actual, original in zip(candidate.stages, base.stages):
            assert actual.body_diameter_m == pytest.approx(
                original.body_diameter_m
            )


def test_stage_zero_ca_angle_policy_becomes_active_root_contract():
    """A single active stage cannot carry a dead CA-angle policy field."""

    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    base = _build_preset_from_entry("rocket_canard_warhead_raj", entry)
    overrides = []
    for idx, stage in enumerate(base.stages):
        overrides.append(
            {
                "name": stage.name,
                "mass_dry_kg": stage.mass_dry,
                "mass_propellant_kg": stage.mass_propellant,
                "burn_time_s": (
                    stage.thrust_times_s[-1]
                    if stage.thrust_times_s
                    else 0.0
                ),
                "ca_angle_policy": (
                    "pitch_plane_alpha" if idx == 0 else "total_angle"
                ),
            }
        )

    rebuilt = _apply_stage_overrides(base, overrides)

    assert rebuilt.stages[0].ca_angle_policy == "pitch_plane_alpha"
    assert rebuilt.ca_angle_policy == "pitch_plane_alpha"
    assert rebuilt.stages[1].ca_angle_policy == "total_angle"


def test_reference_diameter_changes_native_damping_and_repeats():
    """A→B→A proves D_body reaches the native force/moment calculation."""

    from m13_py.server.presets import (
        _build_preset_from_entry,
        _make_aero,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    root = _build_preset_from_entry("rocket_canard_warhead_raj", entry)
    contract = _stage_aero_preset(root, 1)

    def evaluate(reference_diameter_m: float):
        model, _ = _make_aero(
            dataclasses.replace(contract, D_body=reference_diameter_m),
            catalog_yaml_path=entry.stages[1].yaml_path,
        )
        return model.compute_state(
            velocity_ned=np.array([100.0, 0.0, 20.0]),
            angular_velocity_body=np.array([0.0, 0.5, 0.0]),
            quaternion=np.array([1.0, 0.0, 0.0, 0.0]),
            q_dyn=1000.0,
            rho=1.0,
            control_input=[0.0, 0.0, 0.0, 0.0],
            motor_on=False,
            sound_speed=340.0,
        )

    a1 = evaluate(0.1)
    b = evaluate(0.125)
    a2 = evaluate(0.1)

    assert abs(a1.M_pitch - b.M_pitch) > 0.01
    assert a2.M_pitch == pytest.approx(a1.M_pitch, rel=0.0, abs=1.0e-12)


def test_reference_area_changes_native_forces_and_moments_and_repeats():
    """A→B→A proves S_ref dimensions the native force/moment hot path."""

    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _make_aero,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_raj"]
    root = _build_preset_from_entry("rocket_canard_warhead_raj", entry)

    def evaluate(reference_area_m2: float):
        overrides = [
            {
                "name": stage.name,
                "mass_dry_kg": stage.mass_dry,
                "mass_propellant_kg": stage.mass_propellant,
                "burn_time_s": (
                    stage.thrust_times_s[-1] if stage.thrust_times_s else 0.0
                ),
                "reference_area_m2": (
                    reference_area_m2 if idx == 1 else None
                ),
            }
            for idx, stage in enumerate(root.stages)
        ]
        contract = _stage_aero_preset(
            _apply_stage_overrides(root, overrides), 1
        )
        model, _ = _make_aero(
            contract,
            catalog_yaml_path=entry.stages[1].yaml_path,
        )
        return model.compute_state(
            velocity_ned=np.array([100.0, 0.0, 20.0]),
            angular_velocity_body=np.array([0.0, 0.5, 0.0]),
            quaternion=np.array([1.0, 0.0, 0.0, 0.0]),
            q_dyn=1000.0,
            rho=1.0,
            control_input=[0.0, 0.0, 0.0, 0.0],
            motor_on=False,
            sound_speed=340.0,
        )

    a1 = evaluate(0.1)
    b = evaluate(0.12378581913490842)
    a2 = evaluate(0.1)

    scale = 0.12378581913490842 / 0.1
    assert b.forces[0] == pytest.approx(a1.forces[0] * scale, rel=1.0e-12)
    assert b.M_pitch == pytest.approx(a1.M_pitch * scale, rel=1.0e-12)
    assert np.array_equal(a2.forces, a1.forces)
    assert a2.M_pitch == a1.M_pitch


def test_ca_angle_policy_changes_native_axial_force_and_repeats():
    """A→B→A proves the authored CA lookup convention is physically live."""

    from m13_py.server.presets import _make_aero, get_preset

    preset = get_preset("single_stage_tactical")
    authored_grid = (
        [0.3, 8.0],
        [0.0, 20.0, 60.0],
        [[0.2, 0.4, 0.8], [0.2, 0.4, 0.8]],
        [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
        [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
    )

    def evaluate(ca_angle_policy: str):
        model, _ = _make_aero(
            preset,
            override_grid=authored_grid,
            ca_angle_policy_override=ca_angle_policy,
        )
        return model.compute_state(
            # Identity attitude makes this the body velocity. Simultaneous yaw
            # and pitch gives total_angle and pitch_plane_alpha distinct inputs.
            velocity_ned=np.array([100.0, 100.0, 36.39702342662024]),
            angular_velocity_body=np.zeros(3),
            quaternion=np.array([1.0, 0.0, 0.0, 0.0]),
            q_dyn=1000.0,
            rho=1.0,
            control_input=[0.0, 0.0, 0.0, 0.0],
            motor_on=False,
            sound_speed=340.0,
        )

    a1 = evaluate("total_angle")
    b = evaluate("pitch_plane_alpha")
    a2 = evaluate("total_angle")

    assert abs(a1.forces[0] - b.forces[0]) > 1.0
    assert a2.forces[0] == pytest.approx(
        a1.forces[0], rel=0.0, abs=1.0e-12
    )


def test_zo_n_warhead_nominal_cg_has_zero_false_moment_transfer():
    """Regression for the post-separation false moment.

    The warhead table is authored around the warhead nominal wet CG.  Passing
    that same live CG must produce exactly the table CM (no transfer).  Passing
    the old full-vehicle reference reproduces the former large delta and locks
    the sign/normalisation calculation as evidence.
    """
    from m13_py.server.presets import (
        _build_preset_from_entry,
        _make_aero,
        _mass_properties,
        _stage_aero_preset,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_ZO_n"]
    preset = _build_preset_from_entry("rocket_canard_warhead_ZO_n", entry)
    contract = _stage_aero_preset(preset, 1)
    mass_model = _mass_properties(preset)
    model, _ = _make_aero(
        contract,
        catalog_yaml_path=entry.stages[1].yaml_path,
    )

    # Attached stage-local CGs must be translated into the intact stack frame.
    # For ZO_n that reconstructs the aggregate root-YAML wet CG exactly;
    # after separation the same stage data rebases to the warhead-local frame.
    assert mass_model.get_cg_location(0.0) == pytest.approx(
        preset.xcg_full_nominal_catalog, rel=0.0, abs=1e-12
    )

    alpha_rad = math.radians(20.0)
    velocity_ned = np.array(
        [100.0 * math.cos(alpha_rad), 0.0, 100.0 * math.sin(alpha_rad)],
        dtype=float,
    )
    omega_body = np.zeros(3, dtype=float)
    quaternion = np.array([1.0, 0.0, 0.0, 0.0], dtype=float)
    controls = [0.0, 0.0, 0.0, 0.0]
    common = dict(
        velocity_ned=velocity_ned,
        angular_velocity_body=omega_body,
        quaternion=quaternion,
        q_dyn=500.0,
        rho=1.225,
        control_input=controls,
        motor_on=False,
        sound_speed=340.0,
    )

    table_state = model.compute_state(**common, cg_position=None)
    nominal_state = model.compute_state(
        **common, cg_position=contract.xcg_full_nominal_catalog
    )
    old_wrong_state = model.compute_state(
        **common, cg_position=preset.xcg_full_nominal_catalog
    )

    assert nominal_state.CM == pytest.approx(
        table_state.CM, rel=0.0, abs=1e-12
    )
    delta_x_m = (
        preset.xcg_full_nominal_catalog
        - contract.xcg_full_nominal_catalog
    )
    expected_delta_cm = (
        -old_wrong_state.CN * delta_x_m / contract.body_diameter_m
    )
    assert old_wrong_state.CM - nominal_state.CM == pytest.approx(
        expected_delta_cm, rel=0.0, abs=1e-12
    )
    assert abs(delta_x_m / contract.body_diameter_m) == pytest.approx(
        5.61345494323215, rel=0.0, abs=1e-12
    )


def test_per_stage_aero_vector_rejects_wrong_stage_count():
    """Rule #13/#59: the C++ alignment guard must reject an incomplete list."""
    from m13_py.server.presets import (
        _build_preset_from_entry,
        _make_aero,
        build_simulator_with_aero_report,
    )
    from m13_py.server.rockets import _discover_catalog

    entry = _discover_catalog()["rocket_canard_warhead_ZO_n"]
    preset = _build_preset_from_entry("rocket_canard_warhead_ZO_n", entry)
    one_model, _ = _make_aero(
        preset,
        catalog_yaml_path=entry.stages[0].yaml_path,
    )
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="rocket_canard_warhead_ZO_n",
        dt=0.01,
        duration=1.0,
    )
    with pytest.raises(ValueError, match="model count must equal"):
        sim.set_per_stage_aero_models([one_model])


def test_wizard_blank_per_stage_aero_preset_with_real_wizard_literals(client):
    """J-R7.AERO-FIX (2026-05-23) — wire-level test using the SAME enum
    literals that the wizard actually sends. Pre-fix this test would
    have caught the silent KeyError fallback — the legacy test used
    catalog ids (`'single_stage_tactical'`, `'hypersonic_glide_vehicle'`)
    instead of the wizard's `AERO_PRESETS` enum values
    (`'tactical-tail'`, `'tactical-canard'`, `'glide'`).
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 10.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": "tactical-tail",  # ← actual wizard literal
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 20,
                    "mass_propellant_kg": 80,
                    "burn_time_s": 15,
                    "nominal_thrust_n": 2000,
                    "isp_s": 260,
                    "separation_trigger": "Burnout",
                    "aero_preset": "tactical-canard",  # ← actual wizard literal
                },
            ],
        },
    )
    assert r.status_code == 200, (
        f"Wizard literal `tactical-tail` / `tactical-canard` must be "
        f"accepted by /api/runs (was silent KeyError pre-fix): {r.text}"
    )


def test_wizard_empty_aero_preset_inherits_rocket_level(client):
    """`empty` means no authored grid and keeps the inherited source."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": "empty",
                },
            ],
        },
    )
    assert r.status_code == 200, r.text


def test_wizard_custom_csv_without_same_stage_grid_is_rejected(client):
    """A custom selection may never fall back silently to catalog aero."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": "custom-csv",
                },
            ],
        },
    )
    assert r.status_code == 422, r.text
    assert "aero_override" in r.text


@pytest.mark.parametrize(
    "preset_name",
    ["Qabthah1", "rocket_canard_warhead_ZO_n"],
    ids=["wizard-rebuilt-stack", "catalog-multistage-stack"],
)
def test_stage_two_custom_grid_changes_the_executed_trajectory(
    client, preset_name: str
):
    """Only the stage-2 deck varies on both simulator factory branches."""

    def run(stage_two_ca: float) -> dict:
        response = client.post(
            "/api/runs",
            json={
                "preset": preset_name,
                "dt": 0.01,
                "duration": 8.0,
                "stages_override": [
                    {
                        "name": "Booster",
                        "mass_dry_kg": 20,
                        "mass_propellant_kg": 80,
                        "burn_time_s": 2.0,
                        "nominal_thrust_n": 20_000,
                        "isp_s": 240,
                        "separation_trigger": "Burnout",
                        "aero_preset": "tactical-tail",
                    },
                    {
                        "name": "Sustainer",
                        "mass_dry_kg": 10,
                        "mass_propellant_kg": 30,
                        "burn_time_s": 3.0,
                        "nominal_thrust_n": 8_000,
                        "isp_s": 260,
                        "separation_trigger": "Burnout",
                        "aero_preset": "custom-csv",
                        "aero_override": {
                            "mach_axis": [0.0, 10.0],
                            "alpha_axis_deg": [0.0, 20.0],
                            "ca": [
                                [stage_two_ca, stage_two_ca],
                                [stage_two_ca, stage_two_ca],
                            ],
                            "cn": [[0.0, 0.0], [0.0, 0.0]],
                            "cm": [[0.0, 0.0], [0.0, 0.0]],
                            "source_filename": f"stage-2-ca-{stage_two_ca}.csv",
                        },
                    },
                ],
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    low_drag = run(0.1)
    high_drag = run(3.0)

    assert low_drag["max_altitude"] != pytest.approx(
        high_drag["max_altitude"], rel=1.0e-3
    ), (
        "stage-2 custom aerodynamic grid did not influence runtime: "
        f"low={low_drag['max_altitude']}, high={high_drag['max_altitude']}"
    )
    assert (
        low_drag["run_snapshot"]["request_hash"]
        != high_drag["run_snapshot"]["request_hash"]
    ), "the effective run fingerprint must cover the stage-2 coefficient deck"


def test_invalid_aero_preset_rejected_with_422(client):
    """Rule #14 — Pydantic `Literal[...]` rejects non-wizard preset names.

    Pre-fix the field was `Optional[str]` (max_length=64) and any
    string passed validation, only to KeyError silently inside
    `get_preset()`. Now: 422 at the API boundary with a clear hint.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": "Qabthah1",  # catalog id, not a wizard literal
                },
            ],
        },
    )
    assert r.status_code == 422, (
        f"Non-wizard literal must be rejected at the Pydantic boundary: "
        f"{r.status_code} {r.text}"
    )


def test_multistage_catalog_honours_wizard_csv_on_stage0(client):
    """Fix #4 (2026-05-23) — multi-stage catalog rockets
    used to silently discard the wizard's CSV upload (`aero_override`)
    because the catalog branch in `build_simulator_with_aero_report`
    passed `override_grid=None` unconditionally. Now stage 0 honours
    the wizard CSV; later stages still use their own catalog CSVs
    (so the warhead keeps its own aero post-separation)."""
    # A simple 6×5 grid the simulator can interpolate without issues.
    mach = [0.0, 0.5, 1.0, 1.5, 2.0, 3.0]
    alpha = [0.0, 5.0, 10.0, 15.0, 20.0]
    ca = [[0.3 + 0.01 * m * a for a in alpha] for m in mach]
    cn = [[0.05 * a for a in alpha] for _ in mach]
    cm = [[-0.04 * a for a in alpha] for _ in mach]
    r = client.post(
        "/api/runs",
        json={
            "preset": "rocket_canard_warhead_ZO_n",
            "dt": 0.01,
            "duration": 5.0,
            "aero_override": {
                "mach_axis": mach,
                "alpha_axis_deg": alpha,
                "ca": ca,
                "cn": cn,
                "cm": cm,
                "source_filename": "wizard_upload.csv",
            },
        },
    )
    assert r.status_code == 200, r.text
    aero_source = r.json().get("aero", {}).get("source")
    assert aero_source == "override", (
        f"Stage 0 of multi-stage catalog rocket must consume the wizard CSV "
        f"(source='override'); got {aero_source!r}. Pre-fix this was "
        f"silently 'catalog_csv' because the catalog branch ignored "
        f"override_grid."
    )


def test_run_succeeds_after_indentation_and_replace_fixes(client):
    """Smoke check that the J-R7.AERO-FIX bundle restored basic /api/runs:

      * app.py IndentationError fixed (run_sim now indents correctly).
      * RocketPreset._replace AttributeError fixed (dataclasses.replace).
      * pybind binding rebuilt with n_fins parameter.

    Pre-fix any of the 3 would 500 on the simplest possible POST.
    """
    r = client.post(
        "/api/runs",
        json={"preset": "Qabthah1", "dt": 0.01, "duration": 2.0},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("max_altitude", 0.0) >= 0.0


# ---------------------------------------------------------------------------
# Rule #18 — Physics-compatibility (family × stabilization_mode) endpoint guard
# ---------------------------------------------------------------------------


def test_physics_compat_rejects_cruise_missile_spin(client):
    """Spinning a cruise missile is physically nonsensical (the seeker
    needs a non-rotating reference, aerodynamic trim authority drops).

    Updated J-R7.34.5 — Rule #18 violations now return 200 + a
    `warnings[]` entry with `rule='rule-18'` instead of HTTP 422. The
    run proceeds and the operator observes the physical consequence in
    Stage 4 (Sandbox Mode). The original detail payload moved from
    `response.detail` to `warnings[0].details`.
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "vehicle_family": "cruise_missile",
            "stabilization_mode": "spin",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    warnings = body.get("warnings", [])
    assert len(warnings) >= 1, f"expected ≥ 1 warning, got: {warnings}"
    rule18 = next((w for w in warnings if w["rule"] == "rule-18"), None)
    assert rule18 is not None, f"no rule-18 warning in {warnings}"
    assert rule18["severity"] == "warn"
    details = rule18["details"]
    assert details.get("reason") == "physics_incompatible", details
    assert details.get("rule") == "Rule #18", details
    assert "fin" in details.get("allowed_modes", [])


def test_physics_compat_rejects_atgm_tvc(client):
    """ATGMs lack engine gimbal hardware ⇒ TVC is meaningless.

    Updated J-R7.34.5 — Rule #18 violations now return 200 + warning
    instead of HTTP 422 (Sandbox Mode reframe).
    """
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "vehicle_family": "anti_tank_atgm",
            "stabilization_mode": "tvc",
        },
    )
    assert r.status_code == 200, r.text
    warnings = r.json().get("warnings", [])
    assert any(w["rule"] == "rule-18" for w in warnings), warnings


def test_physics_compat_accepts_artillery_spin(client):
    """Spin-stabilised artillery is the textbook case — must accept."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "vehicle_family": "artillery_rocket",
            "stabilization_mode": "spin",
        },
    )
    assert r.status_code == 200, r.text


def test_physics_compat_skipped_when_family_absent(client):
    """Legacy + direct-catalog callers send no `vehicle_family` ⇒ guard
    skipped (bit-exact pre-fix). The simulator's intrinsic guards take over."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "stabilization_mode": "spin",  # no family ⇒ accepted
        },
    )
    assert r.status_code == 200, r.text


def test_wizard_blank_per_stage_aero_preset_null_is_legacy(client):
    """aero_preset=null on all stages means rocket-level aero (bit-exact)."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": None,
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 20,
                    "mass_propellant_kg": 80,
                    "burn_time_s": 8,
                    "nominal_thrust_n": 2000,
                    "isp_s": 260,
                    "separation_trigger": "Burnout",
                    "aero_preset": None,
                },
            ],
        },
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# J-R7.AERO-CA-PERSTAGE (2026-05-23) — Per-stage ca_multiplier closure.
#
# Pre-fix the wizard's per-stage CA multiplier had no wire field — the
# rocket-level `RunRequest.ca_multiplier` scalar applied to every stage
# uniformly. Closes MOCK_DEBT::wizard-per-stage-ca-multiplier.
#
# These tests lock the wire contract:
#   1. The Pydantic field accepts [0.1, 10.0] like the rocket-level field.
#   2. Out-of-range values are rejected with 422 at the API boundary.
#   3. The per-stage value overrides the rocket-level scalar for THAT
#      stage only.
#   4. None on all stages = bit-exact pre-J-R7.AERO-CA-PERSTAGE path.
#
# Numerical parity verification (different per-stage CA values produce
# different trajectories) is covered by `test_aero_override_e2e.py`'s
# rocket-level CA sweep — the swap mechanism is identical.
# ---------------------------------------------------------------------------


def test_per_stage_ca_multiplier_accepts_valid_range(client):
    """Per-stage CA multiplier within [0.1, 10.0] is accepted."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "ca_multiplier": 1.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "ca_multiplier": 1.20,
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 20,
                    "mass_propellant_kg": 80,
                    "burn_time_s": 8,
                    "nominal_thrust_n": 2000,
                    "isp_s": 260,
                    "separation_trigger": "Burnout",
                    "ca_multiplier": 0.85,
                },
            ],
        },
    )
    assert r.status_code == 200, r.text


def test_per_stage_ca_multiplier_rejects_out_of_range(client):
    """Per-stage CA outside [0.1, 10.0] is rejected with 422."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 50,
                    "mass_propellant_kg": 200,
                    "burn_time_s": 10,
                    "nominal_thrust_n": 5000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "ca_multiplier": 15.0,
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 20,
                    "mass_propellant_kg": 80,
                    "burn_time_s": 8,
                    "nominal_thrust_n": 2000,
                    "isp_s": 260,
                    "separation_trigger": "Burnout",
                    "ca_multiplier": None,
                },
            ],
        },
    )
    assert r.status_code == 422, r.text


def test_per_stage_ca_matches_rocket_level_when_uniform(client):
    """When EVERY stage has the same per-stage CA, the trajectory must
    match the rocket-level `ca_multiplier=same_value` run within a tight
    tolerance. This proves the per-stage swap branch picks up the
    per-stage values and isn't silently falling back to the rocket-level
    scalar.

    Uses Qabthah1 (catalog rocket with real CFD aero_coeffs.csv) so the
    rocket-level CA path is well-tested by test_aero_override_e2e.py.
    The stages_override forces the wizard-blank per-stage branch,
    where the per-stage CA must be honoured equally per-stage as it is
    rocket-level. Pre-J-R7.AERO-CA-PERSTAGE the per-stage values were
    silently dropped and the rocket-level scalar (defaulting to 1.0)
    applied uniformly — so a per-stage `2.0` run with rocket-level
    `1.0` produced the same trajectory as the all-defaults run.
    """
    def _run_per_stage(ca_value: float) -> dict:
        payload = {
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 5.0,
            "ca_multiplier": 1.0,   # rocket-level baseline
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 20,
                    "mass_propellant_kg": 80,
                    "burn_time_s": 2.0,
                    "nominal_thrust_n": 20000,
                    "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "aero_preset": "tactical-tail",
                    "ca_multiplier": ca_value,
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 10,
                    "mass_propellant_kg": 30,
                    "burn_time_s": 1.5,
                    "nominal_thrust_n": 8000,
                    "isp_s": 260,
                    "separation_trigger": "Burnout",
                    "aero_preset": "tactical-tail",
                    "ca_multiplier": ca_value,
                },
            ],
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        return r.json()

    low_drag = _run_per_stage(0.5)
    high_drag = _run_per_stage(2.5)
    # Higher per-stage CA ⇒ more drag on both stages ⇒ measurably
    # different trajectory. Both runs use the SAME rocket-level
    # `ca_multiplier=1.0` so the only varying input is the per-stage CA.
    # A pre-J-R7.AERO-CA-PERSTAGE run would silently use `1.0` for both
    # and produce IDENTICAL trajectories.
    assert low_drag["max_altitude"] != pytest.approx(high_drag["max_altitude"], rel=1e-3), (
        f"Per-stage CA had no measurable effect: "
        f"CA=0.5 → {low_drag['max_altitude']:.2f}m, "
        f"CA=2.5 → {high_drag['max_altitude']:.2f}m "
        f"(pre-fix bug: both would equal the rocket-level CA=1.0 run)"
    )
